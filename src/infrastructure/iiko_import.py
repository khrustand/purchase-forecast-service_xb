"""Перенос закрытых дней iiko в существующий архив отчётов."""
from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from src.infrastructure.iiko_reader import IikoError
from src.infrastructure.report_analytics import product_key
from src.infrastructure.report_storage import same_report

ACCOUNTS = {
    'списание ретрит', 'списание кулинарии', 'списание кулинария развесная',
    'списание сэндвичи и снэки', 'списание слойка', 'списание пироги', 'списание хлеб',
    'списание кондитерка/десерты', 'списание мелкоштучка', 'списание кексы/песочка',
    'бесплатная еда сотрудников',
}
GENERAL_LOSS_ACCOUNTS = {'порча продукции', 'порча сырых продуктов и п/ф', 'списание потеря товарного вида'}
PREFIX = 'iiko-'
SHEET_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'


def _xlsx(rows):
    sheet = ET.Element('worksheet', xmlns=SHEET_NS)
    body = ET.SubElement(sheet, 'sheetData')
    for index, row in enumerate(rows, 1):
        output = ET.SubElement(body, 'row', r=str(index))
        for column, value in zip('ABCDEFGHIJK', row):
            if value is not None:
                cell = ET.SubElement(output, 'c', r=f'{column}{index}', t='inlineStr')
                ET.SubElement(ET.SubElement(cell, 'is'), 't').text = str(value)
    output = BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as book:
        book.writestr('xl/worksheets/sheet1.xml', ET.tostring(sheet, encoding='utf-8'))
        book.writestr('xl/workbook.xml', f'<workbook xmlns="{SHEET_NS}" xmlns:r="{REL_NS}">'
                      '<sheets><sheet name="Отчёт" sheetId="1" r:id="rId1"/></sheets></workbook>')
        package = 'http://schemas.openxmlformats.org/package/2006'
        book.writestr('xl/_rels/workbook.xml.rels', f'<Relationships xmlns="{package}/relationships">'
                      f'<Relationship Id="rId1" Type="{REL_NS}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        book.writestr('_rels/.rels', f'<Relationships xmlns="{package}/relationships">'
                      f'<Relationship Id="rId1" Type="{REL_NS}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr('[Content_Types].xml', f'<Types xmlns="{package}/content-types">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                      '</Types>')
    return output.getvalue()


def import_day(reader, storage, day: date, menu, department=None, *, save_hourly=None, archive=None,
               known_receipt_days=None):
    """Сначала проверяем весь ответ. Незавершённое сохранение можно повторить."""
    receipts = reader.sales(day, receipts=True)
    sales = reader.sales(day)
    if not receipts and not sales:
        receipts = [{'Department': department, 'DishDiscountSumInt': 0, 'UniqOrderId': 0}]
    elif len(receipts) != 1 or not receipts[0]['Department']:
        raise IikoError('Не удалось однозначно определить подразделение по чекам')
    total = receipts[0]
    if department and department != total['Department'] or any(r['Department'] != total['Department'] for r in sales):
        raise IikoError('В отчёте обнаружено другое подразделение')
    revenue = sum(Decimal(r['DishDiscountSumInt']) for r in sales)
    if abs(revenue - Decimal(total['DishDiscountSumInt'])) > Decimal('0.01'):
        raise IikoError('Выручка в чеках и продажах расходится')
    hourly = reader.sales(day, hourly=True) if save_hourly else []
    if save_hourly:
        if (any(r['Department'] != total['Department'] for r in hourly)
                or abs(sum(Decimal(r['DishDiscountSumInt']) for r in hourly) - revenue) > Decimal('0.01')
                or sum(Decimal(r['DishAmountInt']) for r in hourly) !=
                sum(Decimal(r['DishAmountInt']) for r in sales)):
            raise IikoError('Почасовые данные расходятся с суточными итогами')
    losses = reader.loss_items(day, ACCOUNTS, extra_accounts=GENERAL_LOSS_ACCOUNTS)
    documents = defaultdict(list)
    for row in losses:
        if not (str(row['document']).isdigit() and str(row['code']).isdigit() and row['name'] and row['unit']):
            raise IikoError('В акте есть строка без номера, товара или единицы измерения')
        documents[row['document']].append(row)

    known = {product_key(row.name): row for row in menu}
    datestr = day.strftime('%d.%m.%Y')
    sales_rows = [['Продажи iiko'], [f'За период: с {datestr} по {datestr}'], [],
                  ['Категория', 'Элемент номенклатуры', None, None, 'Количество']]
    for row in sales:
        name = row['DishName'] or ''
        dish = known.get(product_key(name))
        category = row['DishCategory'] or 'Без категории'
        if dish and category in ('Без категории', 'Товар'):
            category = 'Кулинария. Готовка на ТТ' if dish.own_production else 'Кулинария производство'
        amount = Decimal(row['DishDiscountSumInt'])
        cost = row['ProductCostBase.ProductCost']
        sales_rows.append([category, dish.name if dish else name, None, None, row['DishAmountInt'],
                           None, amount, None, amount - Decimal(cost) if cost is not None else None])
    if archive is None:
        archive = storage.list()
    local = getattr(storage, 'supplements', None) or storage
    saved = 0

    def save(kind, rows, document=''):
        nonlocal saved
        period = str(day)
        if kind == 'receipts' and known_receipt_days is not None and day in known_receipt_days:
            return
        for report in archive:
            if kind == 'receipts' and known_receipt_days is not None:
                continue
            if kind in ('sales', 'receipts') and report.report_type == kind:
                if report.period_start <= period <= report.period_end:
                    return
            elif same_report(vars(report), kind, period, period, document):
                return
        suffix = f'-{document}' if document else ''
        local.save(kind, f'{PREFIX}{kind}-{day}{suffix}.xlsx', _xlsx(rows))
        saved += 1

    save('sales', sales_rows)
    save('receipts', [['Период', 'Чеков', 'Продажи'], [datestr, total['UniqOrderId'], revenue]])
    for number, lines in documents.items():
        save('waste', act_rows(day, number, lines), number)
    if save_hourly:
        save_hourly(day, hourly_csv(day, hourly))
    return {'department': total['Department'], 'saved': saved, 'documents': len(documents), 'checks': total['UniqOrderId'],
            'retreat': sum(lines[0]['account'].casefold() == 'списание ретрит' for lines in documents.values()),
            'staff': sum('сотрудник' in lines[0]['account'].casefold() for lines in documents.values())}


def act_rows(day, number, lines):
    categorized = any(r.get('category') is not None for r in lines)
    header = ['№', 'Код товара', 'Товар', 'Тип тары', 'Количество, в ед. изм.', 'Себестоимость всего, р.']
    if categorized:
        header.append('Категория iiko')
    return ([[f'Акт списания №{number}'], [f'Дата и время: {day:%d.%m.%Y}'],
             [f'На счет: {lines[0]["account"]}'], header]
            + [[n, r['code'], r['name'], r['unit'], r['quantity'], r['cost']]
               + ([r.get('category') or 'Без категории'] if categorized else [])
               for n, r in enumerate(lines, 1)])


def hourly_csv(day: date, rows):
    output = StringIO(newline='')
    writer = csv.writer(output, delimiter=';')
    writer.writerow(['Учётная дата', 'Час закрытия чека', 'Код iiko', 'Блюдо', 'Количество', 'Выручка, руб.'])
    for row in sorted(rows, key=lambda r: (str(r['HourClose']), r['DishName'] or '')):
        fields = [str(row[key] or '').strip() for key in ('HourClose', 'DishCode', 'DishName')]
        fields = ["'" + value if value.startswith(('=', '+', '-', '@')) else value for value in fields]
        # Числовые ячейки формируются только из чисел отчёта.
        writer.writerow([day, *fields, Decimal(row['DishAmountInt']),
                         str(Decimal(row['DishDiscountSumInt'])).replace('.', ',')])
    return output.getvalue().encode('utf-8-sig')
