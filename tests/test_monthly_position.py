from datetime import date, timedelta
from unittest import TestCase

from src.app.monthly_position_view import render_position_workspace
from src.domain.loss_budget import GROUPS
from src.domain.monthly_position import ALL, backtest, build_position, historical_rates


class MonthlyPositionTests(TestCase):
    def setUp(self):
        start = date(2026, 4, 20)
        days = [start + timedelta(days=i) for i in range(160)]
        self.sales = {day: {g: 100. for g in GROUPS} for day in days}
        self.totals = {day: 750. for day in days}
        self.losses = {day: {g: 2. for g in GROUPS} for day in days}
        self.covered = set(days)
        self.month = date(2026, 8, 1)
        self.cutoff = self.month.replace(day=13)

    def test_plan_is_independent_of_current_month_and_reconciles_to_bdr(self):
        first = build_position(self.month, self.cutoff, self.sales, self.totals, self.losses,
                               self.covered, bdr=30000)
        self.sales[self.cutoff]['culinary'] = 300.
        self.totals[self.cutoff] = 1000.
        self.losses[self.cutoff]['culinary'] = 70.
        second = build_position(self.month, self.cutoff, self.sales, self.totals, self.losses,
                                self.covered, bdr=30000)
        self.assertEqual(second['plan_sales'], first['plan_sales'])
        self.assertEqual(second['plan_limits'], first['plan_limits'])
        self.assertEqual(second['plan_limits']['total_budget'], 600)
        self.assertNotEqual(second['forecast_loss'][ALL], first['forecast_loss'][ALL])
        self.assertEqual(second['fact_sales']['culinary'], 1500)

    def test_earlier_months_contribute_and_a_missing_loss_day_is_not_zero(self):
        older = date(2026, 5, 1)
        rates, days = historical_rates(self.sales, self.losses, self.covered, self.month - timedelta(days=1))
        self.assertIn(older, days)
        self.assertAlmostEqual(rates['bread'], .02)
        self.covered.remove(self.cutoff)
        result = build_position(self.month, self.cutoff, self.sales, self.totals, self.losses, self.covered)
        self.assertEqual(result['loss_gaps'], [self.cutoff])
        self.assertIsNone(result['forecast_loss'])
        self.assertIsNotNone(result['forecast_sales'])

    def test_revision_scales_only_remaining_revenue_and_resets_budget(self):
        baseline = build_position(self.month, self.cutoff, self.sales, self.totals,
                                  self.losses, self.covered, bdr=30000)
        revised = build_position(self.month, self.cutoff, self.sales, self.totals,
                                 self.losses, self.covered, bdr=30000, revenue_override=18000)
        self.assertEqual(revised['plan_sales'], baseline['plan_sales'])
        self.assertEqual(revised['fact_sales'], baseline['fact_sales'])
        self.assertEqual(revised['forecast_loss'], baseline['forecast_loss'])
        self.assertEqual(revised['forecast_sales'], baseline['forecast_sales'])
        self.assertEqual(revised['forecast_limits'], baseline['forecast_limits'])
        self.assertEqual(revised['scenario_limits']['total_budget'], 360)
        self.assertAlmostEqual(revised['scenario_sales']['culinary'], 1300 + (18000 - 9750) / 7.5)
        invalid = build_position(self.month, self.cutoff, self.sales, self.totals,
                                 self.losses, self.covered, revenue_override=1000)
        self.assertEqual(invalid['forecast_sales'], baseline['forecast_sales'])
        self.assertIn('ниже уже полученной', invalid['revision_status'])

    def test_completed_first_week_changes_remaining_forecast_and_limit(self):
        for day in range(1, 8):
            self.totals[self.month.replace(day=day)] *= 1.2
        early = build_position(self.month, self.month.replace(day=6), self.sales, self.totals,
                               self.losses, self.covered, bdr=30000)
        week = build_position(self.month, self.month.replace(day=7), self.sales, self.totals,
                              self.losses, self.covered, bdr=30000, revenue_override=28000)
        self.assertFalse(early['pace'])
        self.assertAlmostEqual(week['pace'][ALL], 1.1)
        self.assertAlmostEqual(week['forecast_sales'][ALL], 7 * 900 + 24 * 750 * 1.1)
        self.assertEqual(week['forecast_limits']['total_budget'], 522.)
        self.assertEqual(week['plan_sales'][ALL], 30000)
        self.assertEqual(week['scenario_limits']['total_budget'], 560.)

    def test_workspace_shows_automatic_forecast_with_old_saved_scenario(self):
        position = build_position(self.month, self.cutoff, self.sales, self.totals,
                                  self.losses, self.covered, bdr=30000, revenue_override=18000)
        page = render_position_workspace({'position': position})
        self.assertIn('Выручка по БДР', page)
        self.assertIn('Рабочий прогноз выручки — 23 250 ₽', page)
        self.assertIn('465 ₽', page)
        self.assertNotIn('/analytics/loss-forecast', page)
        self.assertNotIn('сценари', page.casefold())
        self.assertNotIn('18 000 ₽', page)

    def test_backtest_uses_observations_only_through_the_thirteenth_day(self):
        cutoff = self.month.replace(day=13)
        later = self.month.replace(day=25)
        self.sales[later]['bakery'] = 10000.
        self.totals[later] = 10650.
        self.losses[later]['bakery'] = 500.
        reports = backtest(self.sales, self.totals, self.losses, self.covered, before=date(2026, 9, 1))
        aug = next(r for r in reports if r['month'] == '2026-08')
        self.assertEqual(aug['sales']['bakery'], 3100.)
        self.assertEqual(aug['actual_sales']['bakery'], 13000.)
        self.assertEqual(aug['loss']['bakery'], 62.)
        self.assertEqual(aug['actual_loss']['bakery'], 560.)
