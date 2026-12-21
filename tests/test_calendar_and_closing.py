from datetime import date, timedelta
from unittest import TestCase

from src.domain.closing_demand import closing_adjustment, observed_shop_evening
from src.domain.spb_calendar import calendar_effects, calendar_kind
from src.domain.traffic import traffic_adjustment


class CalendarAndClosingTests(TestCase):
    def test_petersburg_calendar_distinguishes_holidays_and_school_breaks(self):
        self.assertEqual(calendar_kind(date(2026, 10, 26)), 'school_break')
        self.assertEqual(calendar_kind(date(2026, 11, 4)), 'holiday')
        self.assertEqual(calendar_kind(date(2026, 12, 31)), 'new_year_eve')
        self.assertEqual(calendar_kind(date(2027, 1, 10)), 'new_year')
        self.assertEqual(calendar_kind(date(2027, 1, 11)), '')
        self.assertEqual(calendar_kind(date(2027, 2, 20)), 'working_weekend')
        self.assertEqual(calendar_kind(date(2027, 2, 22)), 'holiday')
        self.assertEqual(calendar_kind(date(2027, 4, 4)), 'school_break')

    def test_calendar_adjustment_is_learned_and_applied_once(self):
        start = date(2026, 9, 1)
        target = date(2026, 11, 3)
        checks = {}
        for offset in range((target - start).days):
            day = start + timedelta(days=offset)
            checks[day] = 80 if calendar_kind(day) else 100
        coefficients = calendar_effects({**checks, target: 99999}, target)
        adjustment = traffic_adjustment(checks, checks, target, target, calendar=coefficients)
        self.assertLess(adjustment['calendar_factor'], 1)
        self.assertEqual(adjustment['calendar_samples'], 8)
        self.assertGreater(adjustment['expected_checks'], 80)
        self.assertLess(adjustment['expected_checks'], 100)

    def test_closing_signal_needs_repeat_evening_demand_and_no_writeoffs(self):
        target = date(2026, 12, 14)
        earlier = [target - timedelta(weeks=i) for i in range(1, 5)]
        history = dict.fromkeys(earlier, 4)
        records = {day: {'dish': {'total': 4, 'unplaced': 0, 'hourly': {16: 4} if index < 2 else {17: 3, 19: 1}},
                         'other': {'hourly': {18: 1, 20: 2}}}
                   for index, day in enumerate(earlier)}
        self.assertTrue(all(observed_shop_evening(batch) for batch in records.values()))
        self.assertEqual(closing_adjustment(history, records, 'dish', [target], set()), sorted(earlier[:2]))
        self.assertEqual(closing_adjustment(history, records, 'dish', [target], {earlier[0]}), [])
        self.assertEqual(closing_adjustment(history, records, 'dish', [target + timedelta(days=1)], set()), [])
        self.assertEqual(closing_adjustment({**history, earlier[0]: 5}, records, 'dish', [target], set()), [])
