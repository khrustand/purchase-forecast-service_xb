from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.infrastructure.iiko_import import import_day
from src.infrastructure.iiko_reader import IikoError, Reader
from src.infrastructure.report_analytics import load_receipt_series, read_detailed_waste
from src.infrastructure.report_storage import MonthlyReportStorage


class ImportTests(TestCase):
    def setUp(self):
        self.day = date(2026, 12, 13)
        self.reader = Mock()
        self.reader.sales.side_effect = lambda day, receipts=False: (
            [{'Department': 'Точка', 'UniqOrderId': 2, 'DishDiscountSumInt': 300}] if receipts else
            [{'Department': 'Точка', 'DishCategory': 'Кулинария производство', 'DishName': 'Суп',
              'DishAmountInt': 2, 'DishDiscountSumInt': 300, 'ProductCostBase.ProductCost': 110}])
        self.reader.loss_items.return_value = [
            {'document': number, 'account': account, 'name': 'Суп', 'code': '280012',
             'unit': 'порц', 'quantity': 1, 'cost': 55}
            for number, account in [('100', 'Списание ретрит'), ('101', 'Бесплатная еда сотрудников')]]

    def test_roundtrip_keeps_staff_separate_and_retry_adds_nothing(self):
        with TemporaryDirectory() as directory:
            storage = MonthlyReportStorage(Path(directory))
            first = import_day(self.reader, storage, self.day, [])
            self.assertEqual((first['saved'], first['retreat'], first['staff']), (4, 1, 1))
            self.assertEqual(import_day(self.reader, storage, self.day, [], 'Точка')['saved'], 0)
            receipts = load_receipt_series(storage.paths('receipts'))[0]
            self.assertEqual((receipts[self.day].checks, receipts[self.day].revenue), (2, 300))
            items = read_detailed_waste(storage.paths('waste'))
            self.assertEqual(sorted((r.staff, r.cost) for r in items), [(False, 55), (True, 55)])

    def test_no_acts_creates_no_placeholder_and_department_mismatch_is_rejected(self):
        self.reader.loss_items.return_value = []
        with TemporaryDirectory() as directory:
            storage = MonthlyReportStorage(Path(directory))
            with self.assertRaises(IikoError):
                import_day(self.reader, storage, self.day, [], 'Другая точка')
            self.assertFalse(storage.list())
            first = import_day(self.reader, storage, self.day, [])
            self.assertEqual((first['saved'], first['documents']), (2, 0))
            self.assertFalse(storage.paths('waste'))

    def test_checks_count_only_positive_orders_and_revenue_includes_refunds(self):
        rows = [{'Department': 'Точка', 'DishDiscountSumInt': x} for x in (100, 0, -30)]
        with patch.object(Reader, '_json', return_value={'data': rows}):
            self.assertEqual(Reader('host', 'token').sales(self.day, receipts=True),
                             [{'Department': 'Точка', 'UniqOrderId': 1, 'DishDiscountSumInt': Decimal(70)}])

    def test_catch_up_after_four_days_and_manual_dates_dont_replace_checkpoint(self):
        from src.app.iiko_sync import pending_days
        today = date(2026, 12, 14)
        expected = [date(2026, 12, d) for d in (10, 11, 12, 13)]
        self.assertEqual(pending_days(today, '2026-12-09', [], {}), expected)
        self.assertEqual(pending_days(today, '2026-12-09', [], {}, self.day), [self.day])
        self.assertEqual(pending_days(today, '2026-12-13', [], {}), [])

    def test_hourly_file_is_written_only_after_reconciling_daily_totals(self):
        with TemporaryDirectory() as directory:
            storage = MonthlyReportStorage(Path(directory))
            summary, dish = self.reader.sales(self.day, receipts=True), self.reader.sales(self.day)
            hour = {**dish[0], 'HourClose': '12', 'DishCode': '100'}
            self.reader.sales.side_effect = [summary, dish, [{**hour, 'DishAmountInt': 3}]]
            sink = Mock()
            with self.assertRaises(IikoError):
                import_day(self.reader, storage, self.day, [], save_hourly=sink)
            self.assertFalse(storage.list())
            sink.assert_not_called()
            self.reader.sales.side_effect = [summary, dish, [hour]]
            import_day(self.reader, storage, self.day, [], save_hourly=sink)
            self.assertIn('2026-12-13;12;100;Суп;2;300', sink.call_args.args[1].decode('utf-8-sig'))
