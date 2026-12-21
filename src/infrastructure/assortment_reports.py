"""Окна наблюдений из суточных продаж и детальных актов iiko."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from scripts.analyze_culinary_strategy import daily_sales_period, read_xlsx
from src.domain.assortment_review import ReportedWindow, test_review_thursday
from src.domain.culinary import is_culinary_category
from src.domain.order_policy import DELIVERY_WEEKDAYS
from src.infrastructure.report_analytics import product_key, read_detailed_waste
from src.infrastructure.report_formats import decimal_value


@dataclass(frozen=True)
class AssortmentReports:
    as_of: date
    sales_days: set[date]
    waste_days: set[date]
    amounts: dict[tuple[date, str], dict[str, Decimal]]
    margin_missing: set[tuple[date, str]]
    windows: list[ReportedWindow]

    def category_results(self, progress: list[dict], selection: list[dict]) -> dict:
        """Сравниваем текущие блюда на одних календарных датах с начала каждого теста."""
        result = self.trial_results(progress)
        by_sku = {row['sku']: row for row in selection}
        for test in result['rows']:
            category = by_sku[test['sku']]['category']
            test['category'] = category
            peers = [{'name': row['name'], 'sku': row['sku'], 'role': row['role'], 'since': test['since']}
                     for row in selection if row['category'] == category and row['sku'] != test['sku']]
            others = self.trial_results(peers)['rows']
            test['peers'] = sorted(others, key=lambda row: (row['profit'] is None, -(row['profit'] or 0), row['name']))
        return result

    def trial_results(self, progress: list[dict], *, as_of: date | None = None) -> dict:
        cutoff = min(as_of or self.as_of, self.as_of)
        rows = []
        for item in progress:
            start = date.fromisoformat(item['since'])
            sku = item['sku']
            totals = defaultdict(Decimal)
            for (day, key), amounts in self.amounts.items():
                if key == sku and start <= day < cutoff:
                    for field, amount in amounts.items():
                        totals[field] += amount
            sales_days = {day for day in self.sales_days if start <= day < cutoff}
            has_waste = any(start <= day < cutoff for day in self.waste_days)
            known = bool(sales_days) and not any(
                (day, sku) in self.margin_missing for day in sales_days)
            observed = any(totals[key] > 0 for key in ('sold', 'waste', 'staff'))
            profit = totals['gross_profit'] - totals['waste_cost'] - totals['staff_cost']
            rows.append({**item, 'review_day': str(test_review_thursday(start)),
                         'observed': observed, 'waste_cost': float(totals['waste_cost']) if has_waste else None,
                         'profit_per_sale': float(profit / totals['sold']) if known and totals['sold'] > 0 else None,
                         'sales_days': len(sales_days), 'expected_days': max(0, (cutoff - start).days),
                         'sold': float(totals['sold']) if sales_days else None,
                         'waste': float(totals['waste']) if has_waste else None,
                         'profit': float(profit) if known and observed else None})
        first = min((date.fromisoformat(row['since']) for row in rows), default=None)
        sales_end = max((day for day in self.sales_days if day < cutoff), default=None)
        waste_end = max((day for day in self.waste_days if day < cutoff), default=None)
        return {'rows': rows, 'start': str(first) if first else None,
                'review_day': str(test_review_thursday(first)) if first else None,
                'sales_end': str(sales_end) if sales_end else None,
                'waste_end': str(waste_end) if waste_end else None}


def load_assortment_reports(candidates: list[dict], sales_paths: list[Path], waste_paths: list[Path],
                            as_of: date) -> AssortmentReports:
    active = {row['sku']: row for row in candidates if row['sku'] and row.get('active', True)
              and not row.get('own_production', False)}
    sku_by_key = {row['key']: sku for sku, row in active.items()}
    first_day = as_of - timedelta(weeks=6)
    sales_days = set()
    sales = defaultdict(lambda: defaultdict(Decimal))
    margin_missing = set()
    for path in sales_paths:
        rows = read_xlsx(path)
        period = daily_sales_period(rows)
        if not period or not first_day <= period[0] < as_of or period[0] in sales_days:
            continue
        day = period[0]
        sales_days.add(day)
        for row in rows[4:]:
            if len(row) < 9 or not row[1] or not is_culinary_category(str(row[0] or '')):
                continue
            sku = sku_by_key.get(product_key(str(row[1])))
            if not sku:
                continue
            entry = sales[day, sku]
            sold = decimal_value(row[4])
            entry['sold'] += sold
            entry['gross_profit'] += decimal_value(row[8])
            if sold > 0 and (row[8] is None or row[8] == ''):
                margin_missing.add((day, sku))

    waste_days = set()
    for line in read_detailed_waste(waste_paths):
        if not first_day <= line.day < as_of or line.unit.strip() not in ('порц', 'шт'):
            continue
        name_sku = sku_by_key.get(product_key(line.name))
        if line.code in active and name_sku and line.code != name_sku:
            continue
        sku = line.code if line.code in active else name_sku
        if not sku:
            continue
        waste_days.add(line.day)
        entry = sales[line.day, sku]
        if line.staff:
            entry['staff'] += line.quantity
            entry['staff_cost'] += line.cost
        else:
            entry['waste'] += line.quantity
            entry['waste_cost'] += line.cost

    result = []
    for start in sorted(day for day in sales_days if day.weekday() in DELIVERY_WEEKDAYS):
        order_days = 3 if start.weekday() == 4 else 2
        for sku, row in active.items():
            short_shelf = row['key'].startswith(('блины ', 'темаки ', 'онигири '))
            days = tuple(start + timedelta(days=offset) for offset in range(2 if short_shelf else order_days))
            if not set(days) <= sales_days:
                continue
            totals = defaultdict(Decimal)
            for day in days:
                for key, value in sales.get((day, sku), {}).items():
                    totals[key] += value
            if max(totals['sold'], totals['waste'], totals['staff']) <= 0:
                continue
            result.append(ReportedWindow(start, len(days), sku, totals['sold'], totals['waste'], totals['gross_profit'],
                                         totals['waste_cost'], totals['staff_cost'], bool(waste_days.intersection(days)),
                                         not any((day, sku) in margin_missing for day in days)))
    return AssortmentReports(as_of, sales_days, waste_days, sales, margin_missing, result)


def load_review_windows(candidates: list[dict], sales_paths: list[Path], waste_paths: list[Path],
                        as_of: date) -> list[ReportedWindow]:
    return load_assortment_reports(candidates, sales_paths, waste_paths, as_of).windows
