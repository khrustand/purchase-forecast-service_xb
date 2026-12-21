"""Экран месячного бюджета и факта по загруженным отчетам."""

from calendar import monthrange
from datetime import date, timedelta
from html import escape

from src.domain.loss_budget import GROUP_LABELS, allocate_loss_budget, historical_loss_rates
from src.domain.order_policy import earliest_delivery
from src.domain.traffic import traffic_adjustment
from src.infrastructure.loss_plans import load_loss_plans, loss_plan_path
from src.infrastructure.report_analytics import load_receipt_series, loss_group_totals, traffic_history
from src.infrastructure.report_storage import ReportValidationError, preferred_reports


BENCHMARK_START = date(2026, 4, 20)


def monthly_loss_plan(month: date, sales_paths: list, waste_paths: list, receipts: dict, *, benchmark=None) -> dict:
    key = month.strftime('%Y-%m')
    end = month.replace(day=monthrange(month.year, month.month)[1])
    plan = load_loss_plans(loss_plan_path()).get(key, {})
    groups = loss_group_totals(sales_paths, waste_paths, month, end)
    known = round(sum(row['waste_cost'] for row in groups.values()), 2)
    records = [row for day, row in receipts.items() if month <= day <= end]
    revenue = float(sum(row.revenue for row in records))
    budget = round(plan['revenue'] * .02, 2) if 'revenue' in plan else None
    remaining = plan.get('remaining')
    rates = historical_loss_rates(benchmark) if benchmark is not None else None
    group_revenues = {g: groups[g]['revenue'] for g in GROUP_LABELS}
    actual_limit = allocate_loss_budget(revenue, group_revenues, rates=rates)
    if budget is not None and not any(amount > 0 for amount in group_revenues.values()) and rates:
        group_revenues = {g: benchmark[g]['revenue'] for g in GROUP_LABELS}
    plan_limit = allocate_loss_budget(plan['revenue'], group_revenues, rates=rates) if budget is not None else None
    return {'month': key, 'plan': plan, 'budget': budget, 'groups': groups, 'limits': actual_limit,
            'planned_limits': plan_limit, 'benchmark': rates is not None,
            'known': known, 'revenue': revenue, 'revenue_days': len(records), 'month_days': end.day,
            'budget_left': round(budget - known, 2) if budget is not None else None,
            'projected_loss': round(known + remaining, 2) if remaining is not None else None}


def build_monthly_overview(storage, month, clock):
    reports = storage.list()
    unavailable = set()

    def files(kind, start=None, end=None):
        paths = []
        for item in preferred_reports(reports, kind):
            if start and (item.period_end < str(start) or item.period_start > str(end)):
                continue
            try:
                resolved = storage.resolve_record(item)
            except (OSError, ReportValidationError):
                resolved = None
            if resolved:
                paths.append(resolved[1])
            else:
                unavailable.add(item.id)
        return paths

    end = month.replace(day=monthrange(month.year, month.month)[1])
    baseline_end = min(month - timedelta(days=1), clock.date() - timedelta(days=1))
    baseline = (loss_group_totals(files('sales', BENCHMARK_START, baseline_end),
                                  files('waste', BENCHMARK_START, baseline_end), BENCHMARK_START, baseline_end)
                if baseline_end >= BENCHMARK_START else None)
    receipts, _ = load_receipt_series(files('receipts'))
    plan = monthly_loss_plan(month, files('sales', month, end), files('waste', month, end), receipts, benchmark=baseline)
    available_sales_days = {date.fromisoformat(r.period_end) for r in preferred_reports(reports, 'sales')
                            if r.period_start == r.period_end and r.id not in unavailable}
    start = earliest_delivery(clock)
    checks = {day: row.checks for day, row in receipts.items()}
    upcoming = [start + timedelta(days=i) for i in range(9)]
    return {'culinary_strategy': {
        'monthly_loss_plan': plan,
        'traffic_history': traffic_history(receipts, max(receipts, default=clock.date())) if receipts else {},
        'traffic_forecast': [dict(date=str(day), **traffic_adjustment(checks, available_sales_days or checks,
                                                                    day, clock.date())) for day in upcoming],
        'unavailable_reports': len(unavailable),
    }}


def render_monthly_loss_plan(result: dict) -> str:
    month, plan = result['month'], result['plan']

    def money(value):
        return '—' if value is None else f'{value:,.2f} ₽'.replace(',', ' ').replace('.', ',')

    def percent(value):
        return '—' if value is None else f'{value:.2f}%'.replace('.', ',')

    groups = []
    limits = result['limits']
    planned = result['planned_limits']
    planned_column = '<th>Лимит по БДР</th>' if planned is not None else ''
    for index, limit in enumerate(limits['rows']):
        row = result['groups'][limit['group']]
        share = f"{row['waste_cost'] / row['revenue']:.2%}" if row['revenue'] > 0 and row['waste_days'] else '—'
        fact = money(row['waste_cost']) if row['waste_days'] else 'нет актов'
        planned_cell = f"<td>{money(planned['rows'][index]['target_cost'])}</td>" if planned is not None else ''
        groups.append(f"<tr><th scope='row'>{limit['label']}</th><td>{money(row['revenue'])}</td>"
                      f"<td>{percent(limit['benchmark_percent'])}</td><td>{percent(limit['budget_share_percent'])}</td>"
                      f"<td>{money(limit['target_cost'])}</td>{planned_cell}"
                      f"<td>{percent(limit['target_on_group_revenue_percent'])}</td><td>{fact}<br><small>{share}</small></td></tr>")
    actual = f"{result['known'] / result['revenue']:.2%}" if result['revenue'] > 0 else '—'
    base = ('В базе вся доступная история с 20.04.2026 до начала выбранного месяца. Сумму списаний группы '
            'делим на её выручку за тот же период.' if result['benchmark'] else '')
    note = ('<p class="muted">Лимиты по БДР используют доли из фактической структуры продаж. '
            'Если выбранный месяц без продаж, доли по БДР берутся из исторических пропорций.</p>'
            if planned is not None else '')
    first = next((r for r in limits['rows'] if r['target_cost'] is not None and r['benchmark_percent'] is not None), None)
    example = (f"<p>Пример для группы «{first['label']}». Вес {money(first['weight'])} из "
               f"{money(limits['weight_total'])} общего веса даёт {percent(first['budget_share_percent'])} бюджета. "
               f"От {money(limits['total_budget'])} это {money(first['target_cost'])}.</p>" if first else '')
    return f'''<section class="calculation-box" id="loss-plan">
    <h2 id="losses">Бюджет списаний на месяц</h2>
    <form method="get" action="/overview#loss-plan"><label>Месяц <input type="month" name="loss_month"
    value="{month}" required></label> <button type="submit">Показать</button></form>
    <form method="post" action="/analytics/loss-plan"><input type="hidden" name="month" value="{month}">
    <label>План выручки по БДР, ₽ <input inputmode="decimal" name="revenue"
    value="{escape(str(plan.get('revenue', '')))}" required></label>
    <label>Оценка еще не отраженных потерь, ₽ <input inputmode="decimal" name="remaining"
    value="{escape(str(plan['remaining'] if plan.get('remaining') is not None else ''))}"></label>
    <button type="submit">Сохранить план месяца</button></form>
    <p>Выручка по чекам за {result['revenue_days']} из {result['month_days']} дней — <strong>{money(result['revenue'])}</strong>.
    Бюджет 2% за этот период — <strong>{money(limits['total_budget'])}</strong>.
    Известные списания — <strong>{money(result['known'])}</strong> ({actual} общей выручки).</p>
    <p>Бюджет по БДР — {money(result['budget'])}. Остаток по БДР — {money(result['budget_left'])}.
    Оценка потерь к закрытию — {money(result['projected_loss'])}.</p>
    <div class="table-wrap"><table><thead><tr><th>Группа</th><th>Выручка группы</th><th>Потери в базовом периоде, % группы</th>
    <th>Доля общего бюджета</th><th>Лимит за период</th>{planned_column}<th>Лимит, % выручки группы</th>
    <th>Факт списаний и % группы</th></tr></thead><tbody>{''.join(groups)}</tbody></table></div>
    {note}<details><summary>Как рассчитаны доли и лимиты</summary>
    <p>{base} {limits['method']} При изменении структуры продаж меняются доли групп. При изменении общей выручки меняется бюджет в рублях.</p>
    {example}<p>Процент выручки группы равен её лимиту, делённому на её выручку. Общий бюджет считается от выручки всей пекарни.
    Питание сотрудников исключено. Лимиты служат ориентиром для аналитики.</p></details>
    </section>'''
