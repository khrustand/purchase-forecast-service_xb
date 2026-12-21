"""Осторожная оценка вечернего спроса по сопоставимым дням."""

from collections import defaultdict
from statistics import median

from src.domain.spb_calendar import calendar_kind


def closing_adjustment(history, hourly_history, key, target_days, waste_days):
    """Вернуть даты, где спрос мог быть на одну порцию больше продаж."""
    peers = defaultdict(list)
    schedules = {(day.weekday(), calendar_kind(day)) for day in target_days}
    for day, quantity in history.items():
        schedule = (day.weekday(), calendar_kind(day))
        if schedule not in schedules or day in waste_days or day not in hourly_history:
            continue
        product = hourly_history[day].get(key)
        if not product or product['unplaced'] or abs(float(product['total']) - quantity) > 0.01:
            continue
        late = sum(max(0, q) for hour, q in product['hourly'].items() if hour >= 18)
        peers[schedule].append((day, quantity, late))
    corrected = []
    for observations in peers.values():
        if sum(late >= 1 for _, _, late in observations) < 2:
            continue
        threshold = max(3, median(quantity for _, quantity, _ in observations))
        candidates = [day for day, quantity, late in observations if late == 0 and quantity >= threshold]
        if len(candidates) >= 2:
            corrected.extend(candidates)
    return sorted(corrected)


def observed_shop_evening(products):
    """Выгрузка должна показывать торговлю после 18:00 минимум в двух часах."""
    hours = {hour for product in products.values()
             for hour, quantity in product['hourly'].items() if hour >= 18 and quantity > 0}
    return len(hours) >= 2
