from datetime import date, timedelta
from unittest import TestCase

from src.domain.demand_planning import plan_demand
from src.domain.display_reserve import choose_display_reserve, display_reserve_dish


class DisplayReserveTests(TestCase):
    days = [date(2026, 12, 9), date(2026, 12, 10)]
    history = {day - timedelta(weeks=week): 5 for day in days for week in range(1, 4)}

    def dishes(self, count, guest_quantity=9):
        return [display_reserve_dish(str(index), self.history, self.days, self.days[0],
                                     [1, 1], guest_quantity, 200, 80) for index in range(count)]

    def test_counts_follow_the_demand_and_availability_scores(self):
        for candidates, quantity in ((6, 18), (10, 20), (12, 24), (15, 25)):
            with self.subTest(candidates=candidates):
                dishes = self.dishes(candidates)
                counts, result = choose_display_reserve(dishes, self.days[0])
                self.assertEqual(sum(counts.values()), quantity)
                self.assertEqual(result['quantity'], quantity)
                self.assertTrue(all(1 <= count <= 3 for count in counts.values()))
                self.assertEqual(choose_display_reserve(dishes, self.days[0]), (counts, result))

    def test_december_reduction_caps_midweek_and_weekend_reserves(self):
        counts, result = choose_display_reserve(self.dishes(12), date(2026, 12, 16))
        self.assertEqual((result['minimum'], result['maximum'], sum(counts.values())), (8, 12, 12))
        counts, result = choose_display_reserve(self.dishes(12), date(2026, 12, 18))
        self.assertEqual((result['minimum'], result['maximum'], sum(counts.values())), (0, 5, 5))

    def test_weekend_adds_nothing_if_the_model_expects_the_entire_reserve_to_remain(self):
        counts, result = choose_display_reserve(self.dishes(12, guest_quantity=10), date(2026, 12, 18))
        self.assertEqual(counts, {})
        self.assertEqual(result['quantity'], 0)

    def test_extra_sales_and_one_remaining_portion_have_distinct_effects(self):
        dish = self.dishes(1)[0]
        self.assertAlmostEqual(dish.options[1].profit_change, 120)
        self.assertAlmostEqual(dish.options[1].available_extra, 0)
        self.assertAlmostEqual(dish.options[2].profit_change, 40)
        self.assertAlmostEqual(dish.options[2].available_extra, 1)
        self.assertAlmostEqual(dish.options[2].remaining_extra, 1)

    def test_demand_without_three_complete_windows_does_not_get_a_reserve(self):
        partial_history = {day: 5 for day in self.history if day.weekday() == 2}
        self.assertIsNone(display_reserve_dish('суп', partial_history, self.days, self.days[0],
                                              [1, 1], 9, 200, 80))
        self.assertEqual(choose_display_reserve([], self.days[0])[1]['quantity'], 0)

    def test_reserve_flows_into_the_final_day_and_planned_profit(self):
        base = plan_demand(self.history, self.days, self.days[0], [1, 2], [1, 1], 200, 80)
        plan = plan_demand(self.history, self.days, self.days[0], [1, 2], [1, 1], 200, 80,
                           guest_limit=base['guest_quantity'], display_extra=2)
        self.assertEqual(plan['daily'][0], base['daily'][0])
        self.assertEqual(plan['daily'][1]['quantity'], base['daily'][1]['quantity'] + 2)
        self.assertEqual(plan['daily'][1]['staff_quantity'], 2)
        self.assertEqual(plan['quantity'], base['quantity'] + 2)
        self.assertAlmostEqual(plan['expected_profit'], base['expected_profit'] - 160)
        self.assertEqual(plan['category_reserve_removed'], base['category_reserve_removed'])
