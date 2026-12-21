from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.app.loss_planning import monthly_loss_plan
from src.domain.loss_budget import GROUPS, allocate_loss_budget, historical_loss_rates
from src.infrastructure.loss_plans import load_loss_plans, save_loss_plan, save_revenue_revision
from src.infrastructure.report_analytics import loss_group_totals


class MonthlyLossPlanningTests(TestCase):
    def test_historical_rates_follow_mix_and_split_two_percent_of_all_sales(self):
        baseline = {group: {'revenue': 5000, 'waste_cost': 50, 'waste_days': 5} for group in GROUPS}
        baseline['culinary']['waste_cost'] = 250
        rates = historical_loss_rates(baseline)
        mix = {'culinary': 10000, 'snacks': 10000}
        first = allocate_loss_budget(100000, mix, rates=rates)
        self.assertEqual(sum(r['target_cost'] for r in first['rows']), 2000)
        self.assertAlmostEqual(first['rows'][0]['budget_share_percent'], 500 / 6)
        same_mix = allocate_loss_budget(200000, {g: 2 * a for g, a in mix.items()}, rates=rates)
        self.assertAlmostEqual(same_mix['rows'][0]['budget_share_percent'], first['rows'][0]['budget_share_percent'])
        self.assertAlmostEqual(same_mix['rows'][0]['target_cost'], 2 * first['rows'][0]['target_cost'], places=1)
        different = allocate_loss_budget(100000, {'culinary': 10000, 'snacks': 30000}, rates=rates)
        self.assertEqual(different['rows'][0]['budget_share_percent'], 62.5)
        self.assertEqual(different['rows'][0]['target_cost'], 1250)
        self.assertEqual(sum(r['target_cost'] for r in different['rows']), 2000)

    def test_saved_budget_is_month_specific_and_uses_known_loss(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'plan.json'
            save_loss_plan(path, '2026-12', '5 000 000', '1800,50')
            save_loss_plan(path, '2027-01', '6 000 000')
            with self.assertRaises(ValueError):
                save_loss_plan(path, '2026-12', 'NaN')
            self.assertEqual(len(load_loss_plans(path)), 2)
            with patch('src.app.loss_planning.loss_plan_path', return_value=path):
                plan = monthly_loss_plan(date(2026, 12, 1), [], [], {})
            self.assertEqual(plan['budget_left'], 100_000)
            self.assertEqual(plan['projected_loss'], 1800.50)

    def test_summary_accounts_deduplicate_and_exclude_food_for_staff(self):
        rows = [
            ['Дата', '№  документа', 'Сумма, р.', 'Счет списания', 'Проведен'],
            ['01.10.2026', '1', '42', 'Списание слойка', 'Да'],
            ['01.10.2026', '2', '11', 'Кулинария сотрудникам', 'Да'],
            ['01.10.2026', '3', '20', 'Списание хлеб', 'Нет'],
        ]
        with patch('src.infrastructure.report_analytics.read_xlsx', return_value=rows):
            results = loss_group_totals([], [Path('a.xlsx'), Path('b.xlsx')], date(2026, 10, 1), date(2026, 10, 31))
        self.assertEqual(sum(row['waste_cost'] for row in results.values()), 42)
        self.assertEqual(results['bakery']['waste_days'], 1)

    def test_monthly_revision_and_bdr_are_independent(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'plan.json'
            save_revenue_revision(path, '2026-12', '4 500 000')
            save_loss_plan(path, '2026-12', '4 760 000')
            self.assertEqual(load_loss_plans(path)['2026-12']['revenue_override'], 4500000)
            save_revenue_revision(path, '2026-12', '')
            self.assertEqual(load_loss_plans(path)['2026-12']['revenue'], 4760000)
            self.assertIsNone(load_loss_plans(path)['2026-12']['revenue_override'])
