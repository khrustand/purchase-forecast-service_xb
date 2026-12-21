"""Чтение справочника и суточных отчётов iikoServer без сохранения ответов."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha1
from http.client import HTTPSConnection, HTTPException
import json
import re
from urllib.parse import urlencode, urlsplit

from src.infrastructure.app_config import appdata_env_path


class IikoError(Exception):
    """Сообщение без учётных данных и тела ответа."""


def _request(host, path, token=None, body=None, mime='application/json'):
    headers = {'Content-Type': mime}
    if token:
        headers['Cookie'] = 'key=' + token
    conn = HTTPSConnection(host, timeout=30)
    try:
        conn.request('GET' if body is None else 'POST', '/resto/api/' + path, body, headers)
        response = conn.getresponse()
        if response.status not in (200, 204):
            raise IikoError(f'{path.split("?")[0]} — HTTP {response.status}')
        data = response.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise IikoError('Ответ превышает 16 МБ')
        return data
    except (OSError, HTTPException) as exc:
        raise IikoError(f'{path.split("?")[0]} — {type(exc).__name__}') from None
    finally:
        conn.close()


class Reader:
    def __init__(self, host, token):
        self._host = host
        self._token = token

    def _json(self, path, body=None):
        data = _request(self._host, path, self._token, body)
        try:
            return json.loads(data, parse_float=Decimal)
        except ValueError:
            raise IikoError('Сервер вернул неожиданный формат отчёта') from None

    def products(self, skus):
        if not skus:
            raise IikoError('Не выбраны артикулы')
        return self._json('v2/entities/products/list?' + urlencode({'nums': sorted(skus)}, doseq=True))

    def writeoffs(self, day: date):
        return self.writeoffs_period(day, day)

    def writeoffs_period(self, start: date, end: date):
        params = urlencode(dict(dateFrom=start, dateTo=end, status='PROCESSED'))
        result = self._json('v2/documents/writeoff?' + params)
        if result.get('result') != 'SUCCESS':
            raise IikoError('Не удалось получить акты')
        return [r for r in result['response'] if str(start) <= r['dateIncoming'][:10] <= str(end)
                and r['status'] == 'PROCESSED']

    def retreat_items(self, day: date):
        return self.loss_items(day, {'списание ретрит'})

    def loss_items(self, day: date, account_names, *, extra_accounts=None):
        losses = self.loss_period(day, day, account_names)
        if extra_accounts:
            losses += self.loss_period(day, day, extra_accounts, by_product_category=True)
        return losses

    def loss_period(self, start: date, end: date, account_names, *, by_product_category=False):
        if not hasattr(self, '_accounts'):
            self._accounts = self._json('v2/entities/list?rootType=Account&includeDeleted=false')
        accounts = self._accounts
        selected = {row['id']: row['name'].strip() for row in accounts
                    if row['name'].strip().casefold() in account_names}
        if len(selected) != len(account_names) or {n.casefold() for n in selected.values()} != account_names:
            raise IikoError('Не удалось однозначно определить счета списания и питания')
        documents = self.writeoffs(start) if start == end else self.writeoffs_period(start, end)
        documents = [row for row in documents if row['accountId'] in selected]
        if not documents:
            return []
        query = {
            'reportType': 'TRANSACTIONS', 'buildSummary': False,
            'groupByRowFields': ['Product.Id', 'Product.Name', 'Product.Num', 'Product.MeasureUnit']
                                + (['Product.Category'] if by_product_category else []),
            'aggregateFields': ['Amount'],
            'filters': {'Account.Id': {'filterType': 'IncludeValues', 'values': list(selected)},
                        'DateTime.DateTyped': _day_range(start, end)},
        }
        rows = self._json('v2/reports/olap', json.dumps(query).encode())['data']
        products = {r['Product.Id']: r for r in rows}
        return [{'document': doc['documentNumber'], 'day': doc.get('dateIncoming', str(start))[:10], 'id': item['productId'],
                 'account': selected[doc['accountId']],
                 'name': products.get(item['productId'], {}).get('Product.Name'),
                 'unit': products.get(item['productId'], {}).get('Product.MeasureUnit'),
                 'code': str(products.get(item['productId'], {}).get('Product.Num') or '').strip(),
                 'category': ((products.get(item['productId'], {}).get('Product.Category') or 'Без категории')
                              if by_product_category else None),
                 'quantity': item['amount'], 'cost': item['cost']}
                for doc in documents for item in doc['items']]

    def sales(self, day: date, *, receipts=False, hourly=False):
        return self._sales(day, day, receipts=receipts, hourly=hourly, dates=False)

    def sales_period(self, start: date, end: date, *, receipts=False, hourly=False):
        return self._sales(start, end, receipts=receipts, hourly=hourly, dates=True)

    def _sales(self, start, end, *, receipts, hourly, dates):
        groups = ['Department', 'UniqOrderId.Id'] if receipts else [
            'Department', 'DishCategory', 'DishCode', 'DishName']
        if hourly:
            groups = ['Department', 'HourClose', 'DishCode', 'DishName']
        if dates:
            groups.append('OpenDate.Typed')
        query = {
            'reportType': 'SALES', 'buildSummary': False,
            'groupByRowFields': groups,
            'aggregateFields': (['DishDiscountSumInt'] if receipts else
                                ['DishAmountInt', 'DishDiscountSumInt', 'ProductCostBase.ProductCost']),
            'filters': {
                'OpenDate.Typed': _day_range(start, end),
                'NonCashPaymentType.DocumentType': {'filterType': 'ExcludeValues', 'values': ['WRITEOFF_DOCUMENT']},
                'DeletedWithWriteoff': {'filterType': 'ExcludeValues',
                                         'values': ['DELETED_WITH_WRITEOFF', 'DELETED_WITHOUT_WRITEOFF']},
                'OrderDeleted': {'filterType': 'IncludeValues', 'values': ['NOT_DELETED']},
            },
        }
        rows = self._json('v2/reports/olap', json.dumps(query).encode())['data']
        if not receipts:
            return rows
        by_department = defaultdict(lambda: {'UniqOrderId': 0, 'DishDiscountSumInt': Decimal(0)})
        for row in rows:
            key = row['Department'], row.get('OpenDate.Typed')
            totals = by_department[key]
            amount = Decimal(row['DishDiscountSumInt'])
            totals['UniqOrderId'] += amount > 0
            totals['DishDiscountSumInt'] += amount
        return [{'Department': name, **({'OpenDate.Typed': day} if dates else {}), **totals}
                for (name, day), totals in by_department.items()]


def _day_range(day, end=None):
    return {'filterType': 'DateRange', 'periodType': 'CUSTOM',
            'from': str(day), 'to': str((end or day) + timedelta(days=1))}


def settings():
    values = {}
    for line in appdata_env_path().read_text(encoding='utf-8-sig').splitlines():
        key, _, value = line.partition('=')
        if key.startswith('IIKO_'):
            values[key] = value.strip()
    return values


@contextmanager
def session():
    values = settings()
    base = urlsplit(values.get('IIKO_BASE_URL', ''))
    login, password = values.get('IIKO_LOGIN'), values.get('IIKO_PASSWORD')
    if not (base.scheme == 'https' and base.hostname and base.hostname.endswith('.iiko.it')
            and base.netloc == base.hostname and base.path.rstrip('/') == '/resto' and login and password):
        raise IikoError('Проверьте параметры iiko в профиле')
    form = urlencode({'login': login, 'pass': sha1(password.encode()).hexdigest()})
    raw = _request(base.hostname, 'auth', body=form, mime='application/x-www-form-urlencoded').strip()
    if not re.fullmatch(rb'[a-zA-Z0-9._-]{16,256}', raw):
        raise IikoError('Неожиданный формат ответа авторизации')
    token = raw.decode('ascii')
    try:
        yield Reader(base.hostname, token)
    finally:
        _request(base.hostname, 'logout', token, b'', 'application/x-www-form-urlencoded')
