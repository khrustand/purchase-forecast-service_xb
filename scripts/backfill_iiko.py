"""Восстановление ежедневных отчётов порциями до семи дней."""
import argparse
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
import json

from src.domain.order_policy import moscow_now
from src.infrastructure.app_config import appdata_env_path, load_env_file
from src.infrastructure.iiko_import import ACCOUNTS, GENERAL_LOSS_ACCOUNTS, act_rows, import_day, _xlsx
from src.infrastructure.iiko_reader import IikoError, session
from src.infrastructure.report_analytics import load_receipt_series


class DailyRows:
    def __init__(self, sales, receipts, hourly, losses):
        self.by_kind = []
        for rows, key in ((sales, 'OpenDate.Typed'), (receipts, 'OpenDate.Typed'),
                          (hourly, 'OpenDate.Typed'), (losses, 'day')):
            days = defaultdict(list)
            for row in rows:
                days[date.fromisoformat(row[key][:10].replace('.', '-'))].append(row)
            self.by_kind.append(days)

    def sales(self, day, *, receipts=False, hourly=False):
        return self.by_kind[2 if hourly else 1 if receipts else 0][day]

    def loss_items(self, day, accounts, *, extra_accounts=None):
        return self.by_kind[3][day]


def backfill(start, end, ledger, *, general_only=False):
    load_env_file(appdata_env_path(), override=True)
    from src.app import web_server as web
    from src.app.iiko_sync import process_lock

    sync = web.IIKO_SYNC
    failures = 0
    with process_lock(sync.path.with_suffix('.lock')) as acquired:
        if not acquired:
            raise IikoError('Подождите завершения текущей загрузки iiko')
        state = sync.state()
        department = state.get('department')
        storage = sync.storage()
        archive = storage.list()
        if general_only:
            return backfill_general(start, end, storage, archive)
        receipt_days = set(load_receipt_series(storage.paths('receipts'))[0])
        menu = sync.menu()
        while start <= end:
            last = min(end, start + timedelta(days=6))
            with session() as reader:
                batch = DailyRows(reader.sales_period(start, last),
                                  reader.sales_period(start, last, receipts=True),
                                  reader.sales_period(start, last, hourly=True),
                                  reader.loss_period(start, last, ACCOUNTS)
                                  + reader.loss_period(start, last, GENERAL_LOSS_ACCOUNTS, by_product_category=True))
                while start <= last:
                    try:
                        summary = import_day(batch, storage, start, menu, department,
                                             save_hourly=sync._save_hourly, archive=archive,
                                             known_receipt_days=receipt_days)
                    except (IikoError, ValueError, KeyError, TypeError, ArithmeticError) as error:
                        message = str(error) if isinstance(error, IikoError) else 'Не удалось прочитать данные дня'
                        summary = {'error': message}
                        failures += 1
                    else:
                        department = summary.pop('department')
                        summary['accounts'] = dict(sorted({row['account']: sum(
                            float(line['cost']) for line in batch.loss_items(start, ACCOUNTS)
                            if line['account'] == row['account']) for row in batch.loss_items(start, ACCOUNTS)}.items()))
                    if ledger:
                        with ledger.open('a', encoding='utf-8') as output:
                            output.write(json.dumps({'day': str(start), **summary}, ensure_ascii=False) + '\n')
                    print(start, summary.get('error', f'новых файлов {summary.get("saved")}'), flush=True)
                    start += timedelta(days=1)
    return int(bool(failures))


def backfill_general(start, end, storage, archive):
    from src.infrastructure.report_storage import same_report

    local = getattr(storage, 'supplements', None) or storage
    skipped = []
    saved = 0
    while start <= end:
        last = min(end, date(start.year + (start.month == 12), start.month % 12 + 1, 1) - timedelta(days=1))
        with session() as reader:
            rows = reader.loss_period(start, last, GENERAL_LOSS_ACCOUNTS, by_product_category=True)
        documents = defaultdict(list)
        for row in rows:
            documents[row['day'], row['document']].append(row)
        for (day, number), lines in documents.items():
            if any(same_report(vars(report), 'waste', day, day, number) for report in archive):
                continue
            if not all(str(r['code']).isdigit() and r['name'] and r['unit'] for r in lines):
                skipped.append((day, number))
                continue
            local.save('waste', f'iiko-waste-{day}-{number}.xlsx', _xlsx(act_rows(date.fromisoformat(day), number, lines)))
            saved += 1
        start = last + timedelta(days=1)
    print('Дополнительных актов:', saved, 'пропущены:', skipped, flush=True)
    return int(bool(skipped))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('start', type=date.fromisoformat)
    parser.add_argument('end', type=date.fromisoformat)
    parser.add_argument('--ledger', type=Path)
    parser.add_argument('--general-loss-only', action='store_true', help='Только акты по общим счетам порчи')
    args = parser.parse_args()
    if not args.start <= args.end < moscow_now().date():
        parser.error('Укажите диапазон завершённых дней')
    return backfill(args.start, args.end, args.ledger, general_only=args.general_loss_only)


if __name__ == '__main__':
    raise SystemExit(main())
