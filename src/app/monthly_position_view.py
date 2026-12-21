"""Страница плановых лимитов, факта, прогноза и проверки по архиву."""
from datetime import date, timedelta
from html import escape

from src.domain.loss_budget import GROUPS, GROUP_LABELS
from src.domain.monthly_position import ALL, backtest, build_position
from src.infrastructure.loss_plans import load_loss_plans, loss_plan_path
from src.infrastructure.report_analytics import daily_group_metrics, load_receipt_series
from src.infrastructure.report_storage import ReportValidationError, preferred_reports


HISTORY_START = date(2026, 4, 20)


def build_position_workspace(storage, month, clock, sync_state=None):
    records = storage.list()
    missing = 0

    def files(kind, since=None, until=None):
        nonlocal missing
        paths = []
        for record in preferred_reports(records, kind):
            if since and record.period_end < str(since) or until and record.period_start > str(until):
                continue
            try:
                resolved = storage.resolve_record(record)
            except (OSError, ReportValidationError):
                resolved = None
            if resolved:
                paths.append(resolved[1])
            else:
                missing += 1
        return paths

    cutoff = clock.date() - timedelta(days=1)
    sales, losses, covered = daily_group_metrics(files('sales', HISTORY_START, cutoff),
                                                 files('waste', HISTORY_START, cutoff), HISTORY_START, cutoff)
    # Успешная сверка iiko подтверждает покрытие, даже если актов за день не было.
    for day, state in (sync_state or {}).get('days', {}).items():
        if isinstance(state, dict) and 'documents' in state:
            covered.add(date.fromisoformat(day))
    receipt_days, conflicts = load_receipt_series(files('receipts'))
    totals = {day: float(r.revenue) for day, r in receipt_days.items() if day <= cutoff}
    sales = {day: {g: float(v) for g, v in row.items()} for day, row in sales.items()}
    losses = {day: {g: float(v) for g, v in row.items()} for day, row in losses.items()}
    plan = load_loss_plans(loss_plan_path()).get(month.isoformat()[:7], {})
    result = build_position(month, cutoff, sales, totals, losses, covered, bdr=plan.get('revenue'),
                            revenue_override=plan.get('revenue_override'))
    result['remaining_override'] = plan.get('remaining')
    tests = backtest(sales, totals, losses, covered, before=clock.date())
    return {'culinary_strategy': {'position': result, 'position_tests': tests, 'position_missing': missing,
                                  'position_receipt_conflicts': conflicts}}


def _money(value):
    return '—' if value is None else f'{value:,.0f} ₽'.replace(',', ' ')


def _percent(value):
    return '—' if value is None else f'{value:.2f}%'.replace('.', ',')


def _ratio(loss, revenue):
    return _percent(loss / revenue * 100 if loss is not None and revenue else None)


def render_overview_tabs(selected, month=''):
    query = '?loss_month=' + escape(month, quote=True) if month else ''
    return ('<nav class="section-nav" aria-label="Общая аналитика">'
            f'<a href="/overview{query}"{_active(selected == "summary")}>Обзор</a>'
            f'<a href="/overview/plan{query}"{_active(selected == "position")}>План / Факт / Прогноз</a>'
            f'<a href="/overview/closing"{_active(selected == "closing")}>Ходовые к закрытию</a></nav>')


def _active(value):
    return ' class="active" aria-current="page"' if value else ''


def _backtest(reports):
    if not reports:
        return '<section><h2>Проверка на архиве</h2><p>Для сравнения нужны полные месяцы с продажами и актами.</p></section>'
    def error(kind, key, *, relative=True):
        absolute = sum(abs(r[kind][key] - r['actual_' + kind][key]) for r in reports)
        actual = sum(r['actual_' + kind][key] for r in reports)
        return _percent(absolute / actual * 100 if actual else None) if relative else _money(absolute / len(reports))

    rows = ''.join(f'<tr><th scope="row">{GROUP_LABELS.get(g, "Вся пекарня")}</th>'
                   f'<td>{error("sales", g)}</td><td>{error("loss", g)}</td>'
                   f'<td>{error("loss", g, relative=False)}</td></tr>' for g in (*GROUPS, ALL))
    months = []
    for r in reports:
        sales = r['sales'][ALL] - r['actual_sales'][ALL]
        loss = r['loss'][ALL] - r['actual_loss'][ALL]
        months.append(f'<tr><th scope="row">{r["month"]}</th><td>{_money(r["sales"][ALL])}</td><td>{_money(r["actual_sales"][ALL])}</td>'
                      f'<td>{_money(sales)}</td><td>{_money(r["loss"][ALL])}</td><td>{_money(r["actual_loss"][ALL])}</td><td>{_money(loss)}</td></tr>')
    return f'''<section><h2>Проверка на архиве</h2>
    <p>Прогноз на 13-е число сравнили с итогом каждого закрытого месяца. Ошибка в процентах — сумма абсолютных
    отклонений, делённая на сумму факта по этим месяцам.</p>
    <div class="table-wrap"><table><thead><tr><th>Направление</th><th>Ошибка выручки</th><th>Ошибка списаний</th>
    <th>Средняя ошибка списаний, ₽</th></tr></thead><tbody>{rows}</tbody></table></div>
    <details><summary>Прогноз и факт по месяцам · {len(reports)}</summary>
    <div class="table-wrap"><table><thead><tr><th>Месяц</th><th>Прогноз выручки</th><th>Факт выручки</th><th>Разница</th>
    <th>Прогноз списаний</th><th>Факт списаний</th><th>Разница</th></tr></thead><tbody>{''.join(months)}</tbody></table></div></details>
    </section>'''


def render_position_workspace(strategy):
    if not strategy or 'position' not in strategy:
        return render_overview_tabs('position') + '<section><p>Данные для расчёта пока недоступны.</p></section>'
    data = strategy['position']
    month = data['month']
    plan = {row['group']: row for row in (data['plan_limits'] or {}).get('rows', [])}
    forecast = {row['group']: row for row in (data['forecast_limits'] or {}).get('rows', [])}
    plan_sales, fact_sales = data['plan_sales'] or {}, data['fact_sales']
    forecast_sales, forecast_loss = data['forecast_sales'] or {}, data['forecast_loss'] or {}
    fact_loss = data['fact_loss']
    elapsed = data['elapsed']
    rows = []
    for g in (*GROUPS, ALL):
        group = GROUP_LABELS.get(g, 'Вся пекарня')
        plan_limit = (data['plan_limits'] or {}).get('total_budget') if g == ALL else plan.get(g, {}).get('target_cost')
        allowed = (data['forecast_limits'] or {}).get('total_budget') if g == ALL else forecast.get(g, {}).get('target_cost')
        share = 100 if g == ALL and data['forecast_limits'] else forecast.get(g, {}).get('budget_share_percent')
        f_loss = forecast_loss.get(g)
        variance = f_loss - allowed if f_loss is not None and allowed is not None else None
        history_percent = plan.get(g, {}).get('benchmark_percent', forecast.get(g, {}).get('benchmark_percent'))
        fact_r = fact_sales[g] if elapsed else None
        fact_w = fact_loss[g] if elapsed else None
        rows.append(f'''<tr><th scope="row">{group}<br><small>История {_percent(history_percent)}</small></th>
        <td>{_money(plan_sales.get(g))}</td><td>{_money(plan_limit)}</td>
        <td>{_money(fact_r)}</td><td>{_money(fact_w)}<br><small>{_ratio(fact_w, fact_r)} выручки</small><br>
        <small>{_ratio(fact_w, fact_loss[ALL])} всех списаний</small></td>
        <td>{_money(forecast_sales.get(g))}</td><td>{_money(f_loss)}<br><small>{_ratio(f_loss, forecast_sales.get(g))}</small></td>
        <td>{_money(allowed)}<br><small>{_ratio(allowed, forecast_sales.get(g))} выручки</small></td>
        <td>{_percent(share)}</td><td>{_money(variance)}</td></tr>''')

    history = data['reference_days']
    reference = (f'История с {history[0]:%d.%m.%Y} по {history[-1]:%d.%m.%Y} · {len(history)} дней с данными.'
                 if history else 'Исторических данных для лимитов пока недостаточно.')
    incomplete = ''
    if data['sales_gaps'] or data['loss_gaps'] or strategy.get('position_missing'):
        incomplete = (f'<p class="signal-box">Пропуски до даты расчёта · продажи или чеки {len(data["sales_gaps"])} дн., '
                      f'списания {len(data["loss_gaps"])} дн. По затронутым показателям прогноз скрыт.</p>')
    cutoff = date.fromisoformat(data['cutoff']).strftime('%d.%m.%Y')
    value = escape(str(data['bdr'] or ''))
    remaining = data.get('remaining_override')
    remaining = escape(str(remaining)) if remaining is not None else ''
    pace = data['pace']
    trend = (f'Темп выручки изменил оценку оставшихся дней на {(pace[ALL] - 1) * 100:+.1f}%.'
             if pace else 'Поправка по темпу выручки рассчитывается после семи полных дней с отчётами.')
    calendar_rows = ''.join(f'<tr><td>{day:%d.%m.%Y}</td><td>{escape(label)}</td><td>×{factor:.3g}</td>'
                            f'<td>{samples}</td></tr>' for day, label, factor, samples in data['calendar'])
    calendar = (f'<details><summary>Календарь СПб в прогнозе</summary><div class="table-wrap"><table><thead>'
                f'<tr><th>Дата</th><th>Событие</th><th>Поправка выручки</th><th>Дней в истории</th></tr>'
                f'</thead><tbody>{calendar_rows}</tbody></table></div></details>' if calendar_rows else '')
    view = f'''{render_overview_tabs('position', month)}
    <section><h2>План / Факт / Прогноз</h2>
    <form method="get" action="/overview/plan"><label>Месяц <input type="month" name="loss_month" value="{month}" required></label>
    <button type="submit">Показать</button></form>
    <form method="post" action="/analytics/loss-plan"><input type="hidden" name="month" value="{month}">
    <input type="hidden" name="view" value="position">
    <input type="hidden" name="remaining" value="{remaining}">
    <label>Выручка по БДР, ₽ <input name="revenue" value="{value}" inputmode="decimal" required></label>
    <button type="submit">Сохранить БДР</button></form>
    <p>Рабочий прогноз выручки — {_money(data['automatic_revenue'])}. {trend}</p>
    {calendar}
    <p>Факт по {cutoff} · {elapsed} из {data["days"]} дней месяца. {reference}</p>{incomplete}
    <div class="table-wrap"><table><thead>
    <tr><th rowspan="2">Направление</th><th colspan="2">План</th><th colspan="2">Факт</th><th colspan="5">Прогноз на месяц</th></tr>
    <tr><th>Выручка</th><th>Лимит</th><th>Выручка</th><th>Списания</th><th>Выручка</th><th>Списания</th>
    <th>Лимит при прогнозе</th><th>Доля бюджета 2%</th><th>Отклонение от текущего лимита</th></tr>
    </thead><tbody>{''.join(rows)}</tbody></table></div>
    <p>Вне пяти направлений в загруженных актах — {_money(fact_loss['unassigned'])}. В итог пяти групп эта сумма не входит.
    Питание сотрудников исключено.</p>
    <details><summary>Как посчитано</summary>
    <p>Историческая ставка группы равна сумме её списаний, делённой на выручку за все сопоставленные дни до начала месяца.
    Категорийные данные доступны с 20.04.2026. Сезонность более ранних периодов оценивается по общей дневной выручке.</p>
    <p>План строится по данным до начала месяца. При введённом БДР разбивка по группам масштабируется к этой выручке.
    Прогноз объединяет факт с оценкой оставшихся дней по сопоставимым дням недели и календарю СПб.
    После первой полной недели оценка оставшихся дней корректируется по темпу фактических продаж каждой группы.
    Суммарный лимит составляет 2% прогнозной выручки всей пекарни и распределяется по ожидаемой выручке и историческим ставкам групп.
    Сумма будущих списаний рассчитывается по истории потерь.</p></details></section>'''
    return view + _backtest(strategy.get('position_tests', []))
