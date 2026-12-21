"""Анализ ходовых позиций по часу закрытия чека."""
from html import escape

from scripts.analyze_culinary_strategy import read_xlsx
from src.domain.loss_budget import GROUPS, GROUP_LABELS, loss_group
from src.infrastructure.hourly_sales import read_hourly_sales
from src.infrastructure.report_analytics import product_key
from src.infrastructure.report_storage import preferred_reports
from src.app.monthly_position_view import render_overview_tabs


def closing_sales(storage, hourly_path, day):
    groups = {}
    for report in preferred_reports(storage.list(), 'sales'):
        if (report.period_start, report.period_end) != (str(day), str(day)):
            continue
        resolved = storage.resolve_record(report)
        if not resolved:
            continue
        for row in read_xlsx(resolved[1])[4:]:
            if len(row) > 1 and row[1]:
                key = product_key(str(row[1]))
                group = loss_group(str(row[0] or ''))
                if group:
                    groups[key] = group
        break

    results = [dict(product, group=groups[key]) for key, product in read_hourly_sales(hourly_path).items()
               if key in groups]
    return sorted(results, key=lambda p: (-p['total'], p['name']))


def render_closing_workspace(day, products, error=''):
    nav = render_overview_tabs('closing')
    headings = '<tr><th>Товар</th><th>Продано за день</th><th>С 18:00</th><th>Последний час с продажей</th></tr>'
    sections = []
    for group in GROUPS:
        rows = []
        for p in (item for item in products if item['group'] == group and item['total'] > 0):
            if len(rows) == 5:
                break
            after18 = sum(q for h, q in p['hourly'].items() if h >= 18)
            hours = [h for h, q in p['hourly'].items() if q > 0]
            hour = f'{max(hours):02d}:00–{max(hours):02d}:59' if hours else '—'
            evening = f'{after18:g}' if not p['unplaced'] else '—'
            rows.append(f'<tr><th scope="row">{escape(p["name"])}</th><td>{p["total"]:g}</td>'
                        f'<td>{evening}</td><td>{hour}</td></tr>')
        if rows:
            sections.append(f'<section><h2>{GROUP_LABELS[group]}</h2><div class="table-wrap"><table>'
                            f'<thead>{headings}</thead><tbody>{"".join(rows)}</tbody></table></div></section>')
    message = f'<p class="signal-box">{escape(error)}</p>' if error else ''
    return f'''{nav}<section><h2>Ходовые товары к закрытию</h2>
    <form method="get" action="/overview/closing"><label>Дата <input type="date" name="day" value="{day}" required></label>
    <button type="submit">Показать</button></form>
    <p>Пять позиций каждой группы с наибольшим объёмом продаж. Время определяется по закрытию чека.
    Отсутствие вечерних продаж не позволяет установить остаток на витрине.</p>{message}
    </section>{"".join(sections)}'''
