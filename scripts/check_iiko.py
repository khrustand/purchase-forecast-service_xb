"""Проверка суточных итогов без записи в базу."""
import argparse
from datetime import date

from src.app.web_server import load_current_menu_catalog
from src.infrastructure.iiko_reader import IikoError, session
from src.infrastructure.report_analytics import product_key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('day', type=date.fromisoformat, help='Дата ГГГГ-ММ-ДД')
    day = parser.parse_args().day
    menu = {product_key(row.name) for row in load_current_menu_catalog() if row.enabled and not row.own_production}
    try:
        with session() as reader:
            totals = reader.sales(day, receipts=True)
            if len(totals) != 1:
                raise IikoError('Нужно однозначно определить подразделение')
            sales = reader.sales(day)
            if any(row['Department'] != totals[0]['Department'] for row in sales):
                raise IikoError('Обнаружено другое подразделение')
            revenue = sum(row['DishDiscountSumInt'] for row in sales)
            if abs(revenue - totals[0]['DishDiscountSumInt']) > 0.01:
                raise IikoError('Итоги отчётов расходятся')
            losses = reader.retreat_items(day)
    except (IikoError, OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, (str(exc) if isinstance(exc, IikoError) else 'Проверьте настройки и формат ответа iiko') + '\n')
    print(f"{day} · чеков {totals[0]['UniqOrderId']} · выручка {revenue:.2f} руб.")
    if menu:
        sold = sum(row['DishAmountInt'] for row in sales if product_key(row['DishName']) in menu)
        print(f'Продажи по названиям из активного меню поставки — {sold} порций')
    if not losses:
        print('Проведённых актов «Списание ретрит» не найдено')
        return
    print(f"Списание ретрит — {len(losses)} строк, {sum(x['quantity'] for x in losses)} ед., "
          f"{sum(x['cost'] for x in losses):.2f} руб.")
    print('Строк без названия из проводок —', sum(not x['name'] for x in losses))


if __name__ == '__main__':
    main()
