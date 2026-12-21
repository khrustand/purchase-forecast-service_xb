"""Чтение почасовых отчётов iiko."""

import csv
from collections import defaultdict
from decimal import Decimal

from src.infrastructure.report_analytics import product_key
from src.infrastructure.report_formats import decimal_value


def read_hourly_sales(path):
    results = {}
    with path.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle, delimiter=';')
        for row in reader:
            name = row['Блюдо']
            key = product_key(name)
            if not key:
                continue
            product = results.setdefault(key, {'name': name, 'total': Decimal(0),
                                               'hourly': defaultdict(Decimal), 'unplaced': Decimal(0)})
            quantity = decimal_value(row['Количество'])
            product['total'] += quantity
            raw_hour = row['Час закрытия чека'] or ''
            if raw_hour.isascii() and raw_hour.isdecimal() and 0 <= int(raw_hour) <= 23:
                product['hourly'][int(raw_hour)] += quantity
            else:
                product['unplaced'] += abs(quantity)
    return results


def load_hourly_history(hourly_path, closed_days):
    history = {}
    for day in sorted(closed_days):
        try:
            history[day] = read_hourly_sales(hourly_path(day))
        except (OSError, UnicodeError, csv.Error, KeyError, ValueError, ArithmeticError):
            continue
    return history
