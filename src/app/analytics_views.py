"""Представление экономики ассортимента и истории покупательского потока."""

from datetime import date, datetime
from html import escape


def render_loss_kpi(kpi: dict) -> str:
    if not kpi:
        return ''
    percent = f"{kpi['known_percent']:.2f}%" if kpi.get('known_percent') is not None else 'нет выручки'
    total_loss = kpi.get('known_all_groups_waste')
    revenue = kpi['total_revenue']
    all_groups = (f'<p>Подтверждённые списания пяти групп <strong>{total_loss:,.2f} ₽</strong> '
                  f'· <strong>{total_loss / revenue:.2%}</strong> общей выручки.</p>'
                  if total_loss is not None and revenue > 0 else '')
    budget = kpi.get('budget', {})
    rows = ''.join(f"<tr><td>{row['label']}</td><td>{row['revenue']:.2f}</td>"
                   f"<td>{row['target_cost'] if row['target_cost'] is not None else '—'}</td>"
                   f"<td>{row['target_on_group_revenue_percent'] if row['target_on_group_revenue_percent'] is not None else '—'}</td>"
                   f"<td>{row['known_waste_cost'] if row['waste_days'] else 'нет актов'}</td>"
                   f"<td>{row['known_loss_on_group_revenue_percent'] if row.get('known_loss_on_group_revenue_percent') is not None else '—'}</td>"
                   f"<td>{row['waste_days']}</td></tr>" for row in budget.get('rows', []))
    return f'''<section class="calculation-box" id="losses"><h3>Общий таргет — 2% выручки пекарни</h3>
    <p>Кулинария + снеки + выпечка + кондитерка + хлеб, без питания сотрудников.
    Общий бюджет потерь за {kpi['start']}—{kpi['end']}: <strong>{budget.get('total_budget', 0):,.2f} ₽</strong>.</p>
    {all_groups}<p>Известная себестоимость списанной кулинарии
    <strong>{kpi['known_waste_cost']:,.2f} ₽</strong> / общая выручка пекарни
    <strong>{kpi['total_revenue']:,.2f} ₽</strong> = <strong>{percent}</strong> вклада кулинарии.
    Это не общий результат пекарни и не сравнение с отдельным лимитом кулинарии 2%.</p>
    <p>Предварительный показатель: подробные акты за {kpi['waste_days']} из {kpi['expected_days']} дней периода,
    выручка за {kpi['revenue_days']} дней. Цель оценивается за полный месяц после сверки всех актов.
    {escape(kpi['notice'])}</p>
    <h3>Предварительный бюджет по группам</h3><p>{escape(budget.get('method', 'Недостаточно данных для распределения.'))}
    В выручке кондитерки учтены торты, песочка и мелкоштучка; распродажи отнесены к своей группе.
    Напитки и упаковка участвуют в общей выручке, но не получают долю бюджета пяти групп.</p>
    <div class="table-wrap"><table><thead><tr><th>Группа</th><th>Выручка группы, ₽</th><th>Ориентир потерь, ₽</th>
    <th>Ориентир, % выручки группы</th><th>Известные потери, ₽</th><th>Факт, % выручки группы</th>
    <th>Дней актов</th></tr></thead><tbody>{rows}</tbody></table></div>
    <p>Отсутствие актов остальных групп не означает нулевые потери. Остаточный бюджет кулинарии после фактических
    потерь остальных групп можно вычислить только с их полными актами.</p></section>'''


def render_matrix(proposal: dict) -> str:
    if not proposal:
        return ''
    labels = {'core': 'Постоянное ядро', 'rotation': 'Ротация', 'experiment': 'Тест'}
    rows = []
    for row in proposal['rows']:
        profit = row.get('profit_after_known_costs')
        margin = row.get('margin_after_known_costs')
        rows.append(f"<tr><td>{escape(str(row.get('sku', '')))}</td><td>{escape(row['name'])}</td>"
                    f"<td>{labels[row['role']]}</td><td>{row['sold'] if row.get('sold') is not None else 'нет истории'}</td>"
                    f"<td>{f'{profit:.2f}' if profit is not None else 'нужна себестоимость'}</td>"
                    f"<td>{f'{margin:.2f}' if margin is not None else '—'}</td></tr>")
    reserve_rows = proposal.get('deprioritized', [])
    reserve = ''.join(f"<tr><td>{escape(row['name'])}</td><td>{_matrix_number(row.get('sold'))}</td>"
                      f"<td>{_matrix_number(row.get('waste_quantity'))}</td>"
                      f"<td>{_matrix_number(row.get('profit_after_known_costs'), '.2f')}</td></tr>" for row in reserve_rows)
    applied = 'Этот состав используется в текущем расчёте заказа.' if proposal.get('applied_to_order') else 'Предложение для выбора матрицы.'
    review = '<p><a href="/trials">Сравнение тестов и журнал ротации →</a></p>' if proposal.get('managed') else ''
    return f'''<section id="matrix"><h2>Матрица: {proposal['capacity']} поставляемых блюд</h2>
    <p>Кулинария ТТ стоит отдельно и не занимает эти места. Ядро {proposal['core_count']} / ротация {proposal['rotation_count']}
    / тест {proposal['experiment_count']}. Для полной матрицы 32 это 68,75% / 21,875% / 9,375% мест.
    Незанятых мест: {proposal['vacancies']}.</p><p>{applied}</p><p>Рейтинг: 50% вклад в прибыль после известных затрат,
    30% прибыль на проданную порцию, 20% количество продаж. Неполные акты ограничивают точность маржи.</p>
    <p>Прибыль здесь — валовая прибыль из продаж минус себестоимость найденных актов порчи и питания по конкретному блюду.
    Аренда, зарплата и прочие расходы не вычтены. Снятые блюда и снеки не включены. Строки с нулевой себестоимостью не получают преимущество.</p>
    <div class="table-wrap"><table><thead><tr><th>Артикул</th><th>Блюдо</th><th>Роль</th><th>Продано</th>
    <th>После известных затрат, ₽</th><th>Маржа, %</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
    {review}
    <details><summary>Резерв — {len(reserve_rows)} поз.</summary><table><thead><tr><th>Блюдо</th><th>Продано</th>
    <th>Списано порций</th><th>После известных затрат, ₽</th></tr></thead><tbody>{reserve}</tbody></table></details></section>'''


def _matrix_number(value: int | float | None, format_spec: str = 'g') -> str:
    return '—' if value is None else format(value, format_spec)


def render_early_review(review: dict | None, *, delivery: str | None = None) -> str:
    if not review or (delivery is not None and delivery != review['delivery']):
        return ''
    day = date.fromisoformat(review['delivery'])
    cutoff = datetime.fromisoformat(review['decide_at'])
    change = review['change']
    if change:
        prefix = 'Замена утверждена' if review['locked'] else 'Предварительная замена'
        summary = f'{prefix} на {day:%d.%m.%Y}. {change["out_name"]} → {change["in_name"]}.'
    else:
        summary = f'Замена на {day:%d.%m.%Y} пока без доступной пары.'
    if not review['locked']:
        summary += f' Решение фиксируется {cutoff:%d.%m.%Y} в {cutoff:%H:%M} МСК.'
    return f'<p class="signal-box">{escape(summary)}</p>'


def _rubles(amount: float | None) -> str:
    return '—' if amount is None else f'{amount:,.2f}'.replace(',', ' ').replace('.', ',')


def _trial_card(test: dict) -> str:
    roles = {'core': 'Основное меню', 'rotation': 'Ротация', 'experiment': 'Тест'}
    def dish_row(row: dict, selected: bool) -> str:
        role = 'experiment' if selected else row['role']
        badge = 'trial' if role == 'experiment' else role
        values = [_matrix_number(row['sold']), _matrix_number(row['waste']), _rubles(row['waste_cost']),
                  _rubles(row['profit']), _rubles(row['profit_per_sale'])]
        if not row['observed']:
            values = ['—'] * len(values)
        cells = ''.join(f'<td>{value}</td>' for value in values)
        style = ' class="tested"' if selected else ''
        return (f'<tr{style}><th scope="row">{escape(row["name"])}</th>'
                f'<td><span class="menu-status {badge}">{roles[role]}</span></td>{cells}</tr>')

    start = date.fromisoformat(test['since'])
    review = date.fromisoformat(test['review_day'])
    heading = (f'<span class="eyebrow">{escape(test["category"])} · старт {start:%d.%m.%Y}</span>'
               f'<h2>{escape(test["name"])}</h2>')
    status = escape(test['status'])
    if not test['expected_days']:
        return f'<section>{heading}<p>Стартовая поставка — 3 порции. {status}</p></section>'
    rows = dish_row(test, True) + ''.join(dish_row(row, False) for row in test['peers'])
    comparisons = []
    for match in test.get('matches', []):
        delta = match['delta']
        direction = 'больше' if delta > 0 else 'меньше'
        diff = f'на {_rubles(abs(delta))} ₽ {direction}' if delta else 'столько же'
        comparisons.append(f"<li>В сравнении с «{escape(match['name'])}» тест принёс {diff} в среднем за период. "
                           f"По прибыли тест выиграл {match['wins']} из {match['windows']}.</li>")
    explanation = ('<ul>' + ''.join(comparisons) + '</ul>' if comparisons else
                   '<p>Для попарного сравнения пока нет повторяющихся периодов с полными данными.</p>')
    recent = test.get('recent', {})
    trend = ''
    if recent.get('windows'):
        loss = _matrix_number(recent['waste']) if recent['with_acts'] else '—'
        period = 'последний полный период' if recent['windows'] == 1 else f'последние {recent["windows"]} полных периода'
        trend = (f'<p>За {period} продано <b>{recent["sold"]:g}</b>, списано по актам <b>{loss}</b>. '
                 f'Периодов со списаниями за время наблюдения — {test["loss_windows"]} из {test["windows"]}.</p>')
    coverage = f'Дней с отчётами продаж — {test["sales_days"]} из {test["expected_days"]}'
    if test['expected_days'] > 42:
        coverage = f'За последние 6 недель доступны отчёты продаж за {test["sales_days"]} дн.'
    return f'''<section>{heading}
    <p class="trial-decision">{status}</p>
    <div class="table-wrap"><table class="comparison"><thead><tr>
    <th>Блюдо</th><th>Роль</th><th>Продано</th><th>Списано</th><th>Потери, ₽</th>
    <th>Прибыль, ₽</th><th>На продажу, ₽</th></tr></thead><tbody>{rows}</tbody></table></div>
    <p class="muted">{coverage}{f' · Первая оценка {review:%d.%m.%Y}' if 'Первая оценка' not in status else ''}</p>
    {trend}{explanation}</section>'''


def render_order_tests(test_review: dict | None) -> str:
    if not test_review:
        return ('<section class="workspace"><h2>Тесты и ротация</h2>'
                '<p>Для сравнения нужен действующий состав блюд. Проверьте <a href="/menu">меню</a> '
                'и <a href="/reports">отчёты продаж и списаний</a>.</p></section>')
    latest = test_review.get('last')
    decision = test_review.get('decision')
    current = test_review['current']

    def table(report: dict, result: dict | None) -> str:
        change = result.get('change') if result and result['locked'] else None
        outgoing = change['out'] if change else None
        promoted = change['in'] if change and change['kind'] == 'promoted' else None
        rows = ''.join(
            f"<tr><th scope='row'>{escape(row['name'])}</th>"
            f"<td>{date.fromisoformat(row['since']):%d.%m.%Y}</td><td>{date.fromisoformat(row['review_day']):%d.%m.%Y}</td>"
            f"<td>{_matrix_number(row['sold'])}</td><td>{_matrix_number(row['waste'])}</td>"
            f"<td>{_matrix_number(row['profit'], '.2f')}</td><td>{row['sales_days']} из {row['expected_days']}</td>"
            f"<td>{row['windows']}</td><td>{'Заменить' if row['sku'] == outgoing else 'В ротацию' if row['sku'] == promoted else 'Продолжить тест' if change else escape(row['status'])}</td></tr>"
            for row in report['rows']
        )
        return (f'<div class="table-wrap"><table><thead><tr><th>Блюдо</th><th>Старт теста</th><th>Первая оценка</th><th>Продано</th>'
                f'<th>Списано по актам</th><th>Прибыль после известных затрат, ₽</th>'
                f'<th>Дней с отчётом продаж</th><th>Полных окон с фактом</th>'
                f'<th>Решение</th></tr></thead><tbody>{rows}</tbody></table></div>')

    def coverage(report: dict) -> str:
        def fmt(field: str) -> str:
            return date.fromisoformat(report[field]).strftime('%d.%m.%Y') if report.get(field) else '—'
        return f"Продажи по {fmt('sales_end')}, детальные акты по {fmt('waste_end')}."

    archive = ''
    if latest:
        previous = latest['report']
        when = datetime.fromisoformat(latest['decision']['decide_at'])
        archive = (f'<details><summary>Предыдущая оценка тестов от {when:%d.%m.%Y}</summary>'
                   f'<p>{coverage(previous)}</p>{table(previous, latest["decision"])}</details>')
    rotation = ''.join(
        f"<tr><th scope='row'>{escape(row['name'])}</th><td>{date.fromisoformat(row['since']):%d.%m.%Y}</td>"
        f"<td>{row['windows']}</td><td>{escape(row['status'])}</td></tr>"
        for row in test_review.get('rotation', [])
    )
    changes = test_review.get('changes', [])
    log = ''.join(f'<li><b>{date.fromisoformat(event["delivery"]):%d.%m.%Y}</b> · {_change_text(event)}</li>'
                  for event in reversed(changes))
    warning = '' if test_review.get('fresh', True) else (
        '<p class="signal-box">Плановые замены приостановлены. Нужны продажи и детальные акты за последние 7 дней.</p>')
    cards = ''.join(_trial_card(row) for row in current['rows']) or '<section>Сейчас нет активных тестов.</section>'
    return f'''<div class="trial-workspace" id="trials">
    <div class="trial-heading"><h2>Текущие тесты · {len(current['rows'])}</h2>
    <span class="muted">{coverage(current)}</span></div>
    {render_early_review(decision)}{warning}
    <details><summary>Как читать сравнение</summary>
    <p>Для каждого теста сравниваем блюда той же группы в текущем заказе за одни даты с начала теста,
    максимум за шесть недель. Прибыль равна валовой прибыли за вычетом известных списаний и питания.
    «На продажу» — эта сумма, делённая на проданные порции. Прочерк означает нехватку данных.
    Ноль списаний означает, что в доступных актах потерь по блюду не найдено.</p>
    <p>Период поставки длится до следующего привоза, для блюд с коротким сроком — до двух дней.
    Для решения берём до шести общих полных периодов поставки одинаковой длины с актами и повторяющимся
    днём поставки. Сравниваем с ротацией своей группы, а при её отсутствии — с основным меню.
    После шести наблюдаемых периодов без преимущества и со списаниями хотя бы в двух возможна замена.
    Тестовые три порции ограничивают продажи, поэтому итоговая прибыль не показывает весь возможный спрос.</p></details>
    {cards}
    <section id="rotation"><h2>Ротация · {len(test_review.get('rotation', []))}</h2>
    <p>Через 21 день сравниваем с основным меню. В неделю возможны одна замена блюда и один обмен ролями.</p>
    <div class="table-wrap"><table><thead><tr><th>Блюдо</th><th>В ротации с</th>
    <th>Полных периодов</th><th>Решение</th></tr></thead><tbody>{rotation}</tbody></table></div></section>
    <section id="trial-history"><h2>Тесты и ротация · история</h2>
    <ul>{log}</ul>{archive}</section></div>'''


def _change_text(event: dict) -> str:
    old = escape(event['out_name'])
    new = escape(event['in_name'] or 'место свободно')
    if event['kind'] == 'core_swap':
        action = f'{new} — в основное меню, {old} — в ротацию.'
    elif event['kind'] == 'promoted':
        action = f'{old} — в резерв.'
    else:
        action = f'{old} → {new}.'
    return f"{action} {escape(event['reason'])}"


def render_traffic(history: dict, forecast: list[dict]) -> str:
    if not history:
        return ''
    monthly = ''.join(f"<tr><td>{history['year']}-{row['month']:02d}</td><td>{row['paired_days']}</td>"
                      f"<td>{row['last_year_checks']}</td><td>{row['current_checks']}</td>"
                      f"<td>{row['change_percent'] if row['change_percent'] is not None else '—'}%</td></tr>"
                      for row in history['months'])
    daily = ''.join(f"<tr><td>{row['date']}</td><td>{row['checks']}</td><td>{row['revenue']:.2f}</td></tr>"
                    for row in history['previous_daily'])
    upcoming = ''.join(f"<tr><td>{row['date']}</td><td>{row['last_year_date']}</td>"
                       f"<td>{row['last_year_checks'] if row['last_year_checks'] is not None else '—'}</td>"
                       f"<td>{row['recent_expected_checks'] if row['recent_expected_checks'] is not None else '—'}</td>"
                       f"<td>{row['yoy_scale'] if row['yoy_scale'] is not None else '—'}</td>"
                       f"<td>{row['expected_checks'] if row['expected_checks'] is not None else '—'}</td>"
                       f"<td>{'учтена' if row['seasonality_applied'] else 'нет пар данных'}</td></tr>"
                       for row in forecast)
    return f'''<section id="traffic"><h2>Чеки: история {history['previous_year']} года и прогноз потока</h2>
    <p>История не суммируется повторно при перекрывающихся файлах. Таблица месяцев сравнивает только одинаковые календарные даты,
    имеющиеся в обоих годах. Для прогноза используется одинаковый день недели: дата минус 364 дня.</p>
    <p>Берем последние 4 одинаковых дня недели, оцениваем изменение к их парам прошлого года (минимум 3 пары).
    Прогноз = 50% недавний поток + 50% поток будущего аналогичного дня прошлого года × текущее изменение.
    При нехватке годовых пар остается недавний поток. Поправка к истории продаж блюда ограничена ×0,7…1,3,
    применяется один раз, только к гостевому спросу. Фактор по каждой позиции виден в заказе.</p>
    <div class="table-wrap"><table><thead><tr><th>Месяц</th><th>Парных дней</th><th>Чеки год назад</th><th>Чеки сейчас</th>
    <th>Изменение</th></tr></thead><tbody>{monthly}</tbody></table></div>
    <h3>Что учтено для следующих дней</h3><div class="table-wrap"><table><thead><tr><th>Дата</th><th>Аналог прошлого года</th>
    <th>Чеков год назад</th><th>Недавний поток</th><th>Изменение год к году, ×</th><th>Прогноз чеков</th><th>Сезонность</th>
    </tr></thead><tbody>{upcoming}</tbody></table></div>
    <details><summary>Посмотреть все загруженные дни {history['previous_year']} года</summary><div class="table-wrap"><table>
    <thead><tr><th>Дата</th><th>Чеков</th><th>Выручка всей пекарни, ₽</th></tr></thead><tbody>{daily}</tbody></table></div></details></section>'''
