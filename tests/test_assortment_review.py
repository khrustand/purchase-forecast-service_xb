from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

from src.domain.assortment_review import ReportedWindow, review_assortment, start_assortment, test_review_thursday
from src.infrastructure.assortment_reports import load_assortment_reports, load_review_windows
from src.infrastructure.assortment_store import update_assortment
from src.infrastructure.report_analytics import product_key


def candidate(sku, role=None, category='Супы'):
    return {'sku': sku, 'name': f'Блюдо {sku}', 'key': sku, 'category': category, 'role': role}


ORIGINAL = [candidate('10', 'core'), candidate('20', 'rotation'), candidate('30', 'experiment')]
CANDIDATES = ORIGINAL + [candidate('40'), candidate('50', category='Горячее')]
FIRST_REVIEW = date(2026, 12, 9)
SUPPLIES = [date(2026, 11, day) for day in (23, 25, 27, 30)] + [date(2026, 12, day) for day in (2, 4)]


def observed(sku, day, profit, waste=0):
    return ReportedWindow(day, 3 if day.weekday() == 4 else 2, sku, Decimal(3 - waste), Decimal(waste),
                          Decimal(profit + 50 * waste), Decimal(50 * waste), Decimal(0), True)


class AssortmentReviewTests(TestCase):
    def setUp(self):
        self.plan = start_assortment(ORIGINAL, SUPPLIES[0], FIRST_REVIEW)
        # Ротационное блюдо поступило за неделю до начала теста.
        self.plan['slots'][1]['since'] = '2026-11-16'

    def review(self, facts, *, day=FIRST_REVIEW, today=date(2026, 12, 7), candidates=CANDIDATES, plan=None, economics=()):
        return review_assortment(plan or self.plan, candidates, economics, facts, day, today, 3)

    def test_sale_updates_economics_without_removing_test_or_rotation(self):
        sales = [{'key': '30', 'name': 'Блюдо 30', 'sold': 1, 'revenue': 341,
                  'gross_profit': 100, 'profit_after_known_costs': 100}]
        saved, page = self.review([], economics=sales)
        self.assertEqual(self.plan, saved)
        self.assertEqual(page['trial_progress'][0]['windows'], 0)
        self.assertEqual([(item['sku'], item['role']) for item in page['rows']],
                         [('10', 'core'), ('20', 'rotation'), ('30', 'experiment')])
        self.assertEqual({item['sku'] for item in page['deprioritized']}, {'40', '50'})

    def test_schedule_and_confirmed_windows_gate_promotion(self):
        facts = [observed(sku, day, gain) for day in SUPPLIES[:4] for sku, gain in (('20', 5), ('30', 30))]
        before, _ = self.review(facts, day=date(2026, 12, 7))
        self.assertEqual(before['changes'], [])
        partial, _ = self.review(facts[:-2])
        self.assertEqual(partial['changes'], [])
        frozen = {**self.plan, 'review_from': '2026-12-11', 'review_note': 'Решение на 09.12 принято.'}
        advance_order, preview = self.review(facts, plan=frozen)
        self.assertEqual(advance_order, frozen)
        self.assertEqual(preview['review_note'], frozen['review_note'])
        saved, result = self.review(facts)
        self.assertEqual([(item['sku'], item['role']) for item in result['rows']],
                         [('10', 'core'), ('30', 'rotation'), ('40', 'experiment')])
        self.assertEqual(saved['changes'][0]['delivery'], '2026-12-09')
        self.assertIn('25.00', saved['changes'][0]['reason'])
        better_reserve = [observed('20', day, 60) for day in SUPPLIES[:4]]
        repeat, _ = self.review(facts + better_reserve, day=date(2026, 12, 11), today=date(2026, 12, 9), plan=saved)
        self.assertEqual(repeat, saved)

    def test_weak_test_needs_repeat_losses_and_waste_prevents_promotion(self):
        facts = [fact for day in SUPPLIES for fact in (observed('20', day, 30), observed('30', day, -20, waste=1))]
        before, _ = self.review(facts[:-2])
        self.assertEqual(before['changes'], [])
        saved, result = self.review(facts)
        self.assertEqual(saved['changes'][0]['kind'], 'trial_replaced')
        self.assertEqual(result['trial_progress'][0]['sku'], '40')
        more_waste = [observed('30', day, 50, waste=1) for day in SUPPLIES]
        kept, _ = self.review([row for row in facts if row.sku == '20'] + more_waste)
        self.assertEqual(kept['changes'], [])
        without_recorded_losses = [observed('30', day, -20) for day in SUPPLIES]
        kept, matrix = self.review([row for row in facts if row.sku == '20'] + without_recorded_losses)
        self.assertEqual(kept['changes'], [])
        self.assertIn('Без повторных списаний', matrix['trial_progress'][0]['status'])

    def test_catch_up_before_deadline_across_groups_and_keep_group_sizes(self):
        rows = [candidate('10', 'core'), candidate('20', 'rotation', 'Салаты'), candidate('30', 'experiment')]
        plan = start_assortment(rows, SUPPLIES[0], FIRST_REVIEW)
        candidates = rows + [candidate('40', category='Салаты'),
                             dict(candidate('41', category='Салаты'), added_to_menu=True),
                             dict(candidate('39', category='Салаты'), added_to_menu=True, active=False)]
        facts = [observed(sku, day, gain) for day in SUPPLIES
                 for sku, gain in (('10', 10), ('20', 15), ('30', 20))]
        def run(day, observations, saved=plan):
            return self.review(observations, day=date(2026, 12, 21), today=day, candidates=candidates, plan=saved)
        early, _ = run(date(2026, 12, 13), facts)
        self.assertEqual(early, plan)
        without_benchmark, _ = run(date(2026, 12, 18), [f for f in facts if f.sku != '10'])
        self.assertEqual(without_benchmark, plan)
        saved, page = run(date(2026, 12, 18), facts)
        self.assertEqual(saved['changes'][0]['test_sku'], '41')
        self.assertEqual([(r['sku'], r['role']) for r in page['rows']],
                         [('10', 'core'), ('30', 'rotation'), ('41', 'experiment')])
        self.assertEqual(page['rotation_progress'][0]['windows'], 0)
        again, _ = run(date(2026, 12, 18), facts, saved)
        self.assertEqual(again, saved)

    def test_promotion_cannot_displace_a_new_rotation_dish_early(self):
        plan = start_assortment(ORIGINAL, SUPPLIES[0], FIRST_REVIEW)
        facts = [observed(sku, day, gain) for day in SUPPLIES for sku, gain in (('20', 5), ('30', 30))]
        before, _ = self.review(facts, day=date(2026, 12, 16), today=date(2026, 12, 13), plan=plan)
        self.assertEqual(before, plan)
        after, _ = self.review(facts, day=date(2026, 12, 16), today=date(2026, 12, 14), plan=plan)
        self.assertEqual(after['changes'][0]['kind'], 'promoted')

    def test_rotation_to_core_after_three_weeks_changes_roles_only(self):
        facts = [observed(sku, day, gain) for day in SUPPLIES for sku, gain in (('10', 5), ('20', 30))]
        before, _ = self.review(facts, day=date(2026, 12, 16), today=date(2026, 12, 13))
        self.assertEqual(before, self.plan)
        saved, page = self.review(facts, day=date(2026, 12, 16), today=date(2026, 12, 14))
        self.assertEqual([event['kind'] for event in saved['changes']], ['core_swap'])
        self.assertEqual([(row['sku'], row['role']) for row in page['rows']],
                         [('10', 'rotation'), ('20', 'core'), ('30', 'experiment')])
        self.assertIn('06.01.2027', page['rotation_progress'][0]['status'])
        same, _ = self.review(facts, day=date(2026, 12, 18), today=date(2026, 12, 16), plan=saved)
        self.assertEqual(same, saved)

    def test_weak_trial_can_use_another_group_but_not_disabled_or_retired(self):
        facts = [fact for day in SUPPLIES for fact in (observed('20', day, 30), observed('30', day, -20, waste=1))]
        plan = {**self.plan, 'changes': [{'kind': 'trial_scheduled', 'out': '40', 'in': '30',
                                         'delivery': '2026-11-23'}]}
        candidates = CANDIDATES + [dict(candidate('42'), active=False), dict(candidate('43'), own_production=True)]
        saved, _ = self.review(facts, plan=plan, candidates=candidates)
        self.assertEqual(saved['changes'][-1]['in'], '50')

    def test_store_updates_results_without_losing_live_numbers_or_repeating_swap(self):
        from src.app.analytics_views import render_order_tests
        from src.infrastructure.assortment_reports import AssortmentReports
        facts = [observed(sku, day, gain) for day in SUPPLIES for sku, gain in (('20', 5), ('30', 30))]
        proposal = {'rows': ORIGINAL, 'vacancies': 0, 'capacity': 3}
        clock = datetime(2026, 12, 11, 12)
        reports = AssortmentReports(clock.date(), {date(2026, 12, 10)}, set(), {}, set(), facts)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'plan.json'
            path.write_text(json.dumps(self.plan), encoding='utf-8')
            def recompute():
                return update_assortment(path, proposal, CANDIDATES, [], clock, facts, reports=reports)['test_review']
            stale = recompute()
            self.assertFalse(stale['fresh'])
            self.assertEqual(stale['changes'], [])
            reports.waste_days.add(date(2026, 12, 10))
            review = recompute()
            self.assertEqual(review['last']['decision']['delivery'], '2026-12-14')
            self.assertEqual(review['last']['report']['rows'][0]['sku'], '30')
            self.assertEqual(review['current']['rows'][0]['sku'], '40')
            self.assertEqual(recompute()['changes'], review['changes'])
            html = render_order_tests(review)
            self.assertLess(html.index('Текущие тесты'), html.index('Предыдущая оценка'))
            self.assertIn('14.12.2026', html)
            self.assertIn('Тесты и ротация', html)

    def test_category_comparison_uses_same_dates_and_excludes_other_groups(self):
        from src.infrastructure.assortment_reports import AssortmentReports
        start = date(2026, 12, 9)
        amounts = {
            (date(2026, 12, 8), '10'): {'sold': Decimal(99)},
            (start, '10'): {'sold': Decimal(4), 'gross_profit': Decimal(340)},
            (start, '30'): {'sold': Decimal(3), 'gross_profit': Decimal(300),
                            'waste': Decimal(1), 'waste_cost': Decimal(40), 'staff_cost': Decimal(20)},
        }
        reports = AssortmentReports(date(2026, 12, 10), {start}, {start}, amounts, set(), [])
        result = reports.category_results([{'sku': '30', 'since': str(start)}], ORIGINAL + [CANDIDATES[-1]])
        test = result['rows'][0]
        self.assertEqual((test['profit'], test['profit_per_sale'], test['waste_cost']), (240, 80, 40))
        self.assertEqual([peer['sku'] for peer in test['peers']], ['10', '20'])
        self.assertEqual(test['peers'][0]['sold'], 4)
        self.assertFalse(test['peers'][1]['observed'])
        self.assertIsNone(test['peers'][1]['profit_per_sale'])

    def test_comparison_explains_actual_decision_and_reports_recent_improvement(self):
        facts = [fact for i, day in enumerate(SUPPLIES)
                 for fact in (observed('20', day, 30), observed('30', day, 10, waste=int(i < 2)))]
        _, page = self.review(facts, day=date(2026, 12, 7))
        test = page['trial_progress'][0]
        self.assertEqual(test['loss_windows'], 2)
        self.assertEqual(test['recent']['sold'], 12)
        self.assertEqual(test['recent']['waste'], 0)
        self.assertEqual([(row['name'], row['delta'], row['windows'], row['wins']) for row in test['matches']],
                         [('Блюдо 20', -20, 6, 0)])

    def test_removed_menu_item_can_be_replaced_before_first_review(self):
        active = [row for row in CANDIDATES if row['sku'] != '30']
        saved, result = self.review([], candidates=active, day=date(2026, 11, 30))
        self.assertEqual(result['trial_progress'][0]['sku'], '40')
        self.assertEqual(saved['changes'][0]['kind'], 'unavailable')

    def test_reports_require_entire_window_and_do_not_invent_exposure(self):
        def sales(day, count):
            return [[f'За период: с {day:%d.%m.%Y} по {day:%d.%m.%Y}'], [], [],
                    ['Категория', 'Элемент номенклатуры', None, None, 'Количество'],
                    ['Кулинария производство', 'Блюдо 30', None, None, str(count), None, '341', None, '100']]

        candidates = [{**row, 'key': row['name'].casefold()} for row in CANDIDATES]
        reports = {'mon': sales(SUPPLIES[0], 1), 'tue': sales(date(2026, 11, 24), 0),
                   'wed': sales(SUPPLIES[1], 2)}
        with patch('src.infrastructure.assortment_reports.read_xlsx', side_effect=reports.__getitem__):
            result = load_review_windows(candidates, list(reports), [], date(2026, 11, 27))
        self.assertEqual([(row.start, row.sku, row.sold, row.waste_report) for row in result],
                         [(SUPPLIES[0], '30', 1, False)])

    def test_ham_pancakes_match_across_menu_and_iiko_exports(self):
        canonical = product_key('Блины ветчина/сыр 0,160')
        self.assertEqual(product_key('Блины с ветчина/сыр 0,160'), canonical)
        self.assertEqual(product_key('Блины с ветчиной и сыром 0,160'), canonical)
        self.assertNotEqual(product_key('Блины с курицей и слив. сыром 0,160'), canonical)

    def test_trial_totals_include_isolated_sales_days_and_show_report_coverage(self):
        def sales(day, count):
            return [[f'За период: с {day:%d.%m.%Y} по {day:%d.%m.%Y}'], [], [],
                    ['Категория', 'Элемент номенклатуры', None, None, 'Количество'],
                    ['Кулинария производство', 'Блюдо 30', None, None, str(count), None, '341', None, '100']]

        candidates = [{**row, 'key': row['name'].casefold()} for row in CANDIDATES]
        reports = {'mon': sales(SUPPLIES[0], 1), 'tue': sales(date(2026, 11, 24), 1),
                   'thu': sales(date(2026, 11, 26), 2)}
        with patch('src.infrastructure.assortment_reports.read_xlsx', side_effect=reports.__getitem__):
            review = load_assortment_reports(candidates, list(reports), [], date(2026, 12, 3))
        _, matrix = self.review(review.windows, today=date(2026, 12, 3))
        snapshot = review.trial_results(matrix['trial_progress'])
        row = snapshot['rows'][0]
        self.assertEqual((row['sold'], row['sales_days'], row['expected_days'], row['windows']), (4, 3, 10, 1))
        self.assertEqual(snapshot['review_day'], '2026-12-03')
        self.assertEqual(test_review_thursday(SUPPLIES[1]), date(2026, 12, 10))

    def test_early_decision_locks_once_and_applies_only_on_target_date(self):
        proposal = {'rows': ORIGINAL, 'vacancies': 0, 'capacity': 3}
        scheduled = {**self.plan, 'review_from': '2026-12-11', 'early_review': {
            'delivery': '2026-12-09', 'decide_at': '2026-12-03T18:00:00+03:00',
            'fallback': {'out': '30', 'in': '40'},
        }}
        facts = [observed(sku, day, gain) for day in SUPPLIES[:4] for sku, gain in (('20', 5), ('30', 30))]
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'plan.json'
            path.write_text(json.dumps(scheduled), encoding='utf-8')
            before = update_assortment(path, proposal, CANDIDATES, [], datetime(2026, 12, 3, 17, 59), facts)
            self.assertIn('30', {row['sku'] for row in before['rows']})
            self.assertEqual(before['early_review']['change']['kind'], 'promoted')
            self.assertFalse(before['early_review']['locked'])
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), scheduled)

            locked = update_assortment(path, proposal, CANDIDATES, [], datetime(2026, 12, 3, 18), [])
            self.assertTrue(locked['early_review']['locked'])
            self.assertEqual(locked['early_review']['change']['kind'], 'trial_scheduled')
            self.assertEqual({row['sku'] for row in locked['scheduled_assortment']['matrix']['rows']},
                             {'10', '20', '40'})
            later = update_assortment(path, proposal, CANDIDATES, [], datetime(2026, 12, 4, 12), facts)
            self.assertEqual(later['early_review']['change'], locked['early_review']['change'])
            active = update_assortment(path, proposal, CANDIDATES, [], datetime(2026, 12, 7, 12), facts)
            self.assertEqual({row['sku'] for row in active['rows']}, {'10', '20', '40'})
            self.assertNotIn('early_review', json.loads(path.read_text(encoding='utf-8')))

    def test_store_survives_reload_and_recalculates_progress(self):
        proposal = {'rows': ORIGINAL, 'vacancies': 0, 'capacity': 3}
        ranked = [{'key': '10', 'name': 'Блюдо 10', 'sold': 1, 'revenue': 100,
                   'gross_profit': 30, 'profit_after_known_costs': 30}]
        with TemporaryDirectory() as directory:
            plan = Path(directory) / 'plan.json'
            first = update_assortment(plan, proposal, CANDIDATES, ranked, datetime(2026, 11, 21, 16), [])
            self.assertTrue(first['managed'])
            later = update_assortment(plan, proposal, CANDIDATES, ranked, datetime(2026, 11, 27, 16),
                                      [observed('30', SUPPLIES[0], 100)])
            self.assertEqual(later['trial_progress'][0]['windows'], 1)
            self.assertEqual(later['rows'], first['rows'])
