"""Распределение общего бюджета потерь между товарными группами."""

GROUPS = ('culinary', 'snacks', 'bakery', 'desserts', 'bread')
GROUP_LABELS = dict(zip(GROUPS, ('Кулинария и ТТ', 'Снеки', 'Выпечка', 'Кондитерка', 'Хлеб')))


def loss_group(category: str) -> str | None:
    key = category.casefold().replace('ё', 'е').strip()
    if 'кулинар' in key or 'ретрит' in key:
        return 'culinary'
    if any(tag in key for tag in ('снэк', 'снек', 'сэндвич', 'сандвич', 'фокач', 'тортиль')):
        return 'snacks'
    if 'хлеб' in key:
        return 'bread'
    if any(tag in key for tag in ('кондитер', 'торт', 'песоч', 'мелкоштуч', 'пирожн')):
        return 'desserts'
    if any(tag in key for tag in ('слоен', 'слойк', 'сдоб', 'выпеч', 'пироги')):
        return 'bakery'
    return None


def historical_loss_rates(groups: dict) -> dict[str, float] | None:
    if any(groups[g]['revenue'] <= 0 or not groups[g]['waste_days'] for g in GROUPS):
        return None
    return {g: max(0, groups[g]['waste_cost']) / groups[g]['revenue'] for g in GROUPS}


def allocate_loss_budget(total_revenue: float, group_revenues: dict[str, float], target_percent: float = 2.0,
                         *, rates: dict[str, float] | None = None) -> dict:
    eligible_revenue = sum(max(0, group_revenues.get(group, 0)) for group in GROUPS)
    total_budget = round(max(0, total_revenue) * target_percent / 100, 2)
    weights = {g: max(0, group_revenues.get(g, 0)) * (rates[g] if rates is not None else 1) for g in GROUPS}
    weight_total = sum(weights.values())
    rows = []
    allocated = 0.
    for group in GROUPS:
        revenue = max(0, group_revenues.get(group, 0))
        budget = round(total_budget * weights[group] / weight_total, 2) if weight_total > 0 and total_budget > 0 else None
        if budget is not None:
            allocated += budget
        rows.append({'group': group, 'label': GROUP_LABELS[group], 'revenue': round(revenue, 2),
                     'target_cost': budget, 'weight': weights[group],
                     'budget_share_percent': weights[group] / weight_total * 100 if weight_total else None,
                     'benchmark_percent': rates[group] * 100 if rates is not None else None})
    # Сохраняем общий бюджет с точностью до копейки после независимого округления долей.
    if weight_total > 0 and total_budget > 0:
        largest = max(rows, key=lambda row: row['weight'])
        largest['target_cost'] = round(largest['target_cost'] + round(total_budget - allocated, 2), 2)
    for row in rows:
        budget, revenue = row['target_cost'], row['revenue']
        row['target_on_group_revenue_percent'] = (
            round(budget / revenue * 100, 3) if budget is not None and revenue > 0 else None)
        row['target_contribution_percent'] = (
            round(budget / total_revenue * 100, 3) if budget is not None and total_revenue > 0 else None)
    method = (
        'Вес группы равен её выручке за выбранный период, умноженной на историческую долю списаний. '
        'Бюджет 2% распределяется пропорционально этим весам.'
        if rates is not None else 'Предварительное распределение пропорционально выручке пяти групп. '
        'Для расчёта по истории нужны продажи и акты каждой группы.'
    )
    return {'target_percent': target_percent, 'total_budget': round(total_budget, 2),
            'eligible_revenue': round(eligible_revenue, 2), 'rows': rows, 'weight_total': weight_total,
            'method': method}
