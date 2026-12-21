"""Вход в архив по году и месяцу с постраничным списком файлов."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from src.infrastructure.report_storage import ALLOWED_REPORT_TYPES


MONTHS = ('Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
          'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь')
PAGE_SIZE = 30


@dataclass(frozen=True)
class ArchiveFile:
    title: str
    kind: str
    start: str
    end: str
    href: str


def hourly_files(directory: Path):
    for path in directory.glob('iiko-hourly-*.csv'):
        value = path.stem.removeprefix('iiko-hourly-')
        try:
            if date.fromisoformat(value).isoformat() != value or not path.is_file():
                continue
        except ValueError:
            continue
        yield ArchiveFile(path.name, 'Продажи по часам', value, value, f'/reports/iiko/hourly/{value}')


def _month_name(month):
    return f'{MONTHS[int(month[5:7]) - 1]} {month[:4]}'


def render_report_archive(reports, hourly, month='', page=1):
    by_month = defaultdict(list)
    for row in reports:
        if row.report_type in ALLOWED_REPORT_TYPES:
            item = ArchiveFile(row.original_name, ALLOWED_REPORT_TYPES[row.report_type], row.period_start,
                               row.period_end, f'/reports/files/{row.id}')
            by_month[item.end[:7]].append(item)
    for item in hourly:
        by_month[item.end[:7]].append(item)
    if not by_month:
        return '<section id="archive"><h2>Архив файлов</h2><p>Загруженных отчётов пока нет.</p></section>'

    by_year = defaultdict(list)
    for key in sorted(by_month, reverse=True):
        by_year[key[:4]].append(key)

    def archive_link(key, index=1):
        params = dict(month=key)
        if index != 1:
            params['page'] = index
        return '/reports?' + escape(urlencode(params), quote=True) + '#archive'

    groups = []
    newest = next(iter(by_year))
    for year, keys in by_year.items():
        links = []
        for key in keys:
            current = ' aria-current="page"' if month == key else ''
            links.append(f'<li><a href="{archive_link(key)}"{current}>{escape(_month_name(key))}</a>'
                         f' <span class="muted">· {len(by_month[key])}</span></li>')
        opened = ' open' if year == (month[:4] if month in by_month else newest) else ''
        count = sum(len(by_month[key]) for key in keys)
        groups.append(f'<details{opened}><summary>{year} · {count} файлов</summary>'
                      f'<ul class="archive-months">{"".join(links)}</ul></details>')

    table = ''
    if month in by_month:
        items = sorted(by_month[month], key=lambda item: (item.end, item.kind, item.title), reverse=True)
        last = (len(items) + PAGE_SIZE - 1) // PAGE_SIZE
        page = max(1, min(last, page))
        offset = (page - 1) * PAGE_SIZE
        rows = ''.join(f'<tr><td>{escape(item.kind)}</td><td>{escape(item.start)}'
                       f'{(" — " + escape(item.end)) if item.start != item.end else ""}</td>'
                       f'<td><a href="{escape(item.href, quote=True)}">{escape(item.title)}</a></td></tr>'
                       for item in items[offset:offset + PAGE_SIZE])
        prev_link = f'<a href="{archive_link(month, page - 1)}">← Назад</a>' if page > 1 else ''
        next_link = f'<a href="{archive_link(month, page + 1)}">Далее →</a>' if page < last else ''
        table = f'''<h3>{escape(_month_name(month))}</h3>
        <div class="archive-table"><table><thead><tr><th>Отчёт</th><th>Период</th><th>Файл для скачивания</th></tr></thead>
        <tbody>{rows}</tbody></table></div>
        <nav class="archive-pages" aria-label="Страницы архива">{prev_link}
        <span>{offset + 1}–{min(offset + PAGE_SIZE, len(items))} из {len(items)}</span>{next_link}</nav>'''
    return (f'<section id="archive"><h2>Архив файлов</h2><p class="muted">Выберите месяц. '
            f'Отчёт за несколько месяцев хранится в месяце окончания периода.</p>{"".join(groups)}{table}</section>')
