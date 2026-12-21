"""Календарь спроса для Санкт-Петербурга и оценка по истории точки."""

from collections import defaultdict
from datetime import date
from functools import lru_cache
from statistics import median


_HOLIDAYS = {(2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4)}
_EXTRA_DAYS_OFF = {
    2025: {(5, 2), (5, 8), (6, 13), (11, 3), (12, 31)},
    2026: {(1, 9), (3, 9), (5, 11), (12, 31)},
    2027: {(2, 22), (5, 3), (5, 10), (6, 14), (11, 5), (12, 31)},
}
_WORKING_WEEKENDS = {date(2025, 11, 1), date(2027, 2, 20)}
_NEW_YEAR = {
    2025: (date(2025, 1, 1), date(2025, 1, 8)),
    2026: (date(2025, 12, 31), date(2026, 1, 11)),
    2027: (date(2026, 12, 31), date(2027, 1, 10)),
}
_SCHOOL_BREAKS = tuple(
    (date.fromisoformat(start), date.fromisoformat(end), kind)
    for start, end, kind in (
        ('2025-03-22', '2025-03-30', 'school_break'),
        ('2025-05-27', '2025-08-31', 'summer'),
        ('2025-10-25', '2025-11-02', 'school_break'),
        ('2025-12-31', '2026-01-11', 'school_break'),
        ('2026-03-28', '2026-04-05', 'school_break'),
        ('2026-05-27', '2026-08-31', 'summer'),
        ('2026-10-26', '2026-11-03', 'school_break'),
        ('2026-12-31', '2027-01-10', 'school_break'),
        ('2027-03-27', '2027-04-04', 'school_break'),
        ('2027-05-27', '2027-08-31', 'summer'),
    )
)
CALENDAR_LABELS = {
    'new_year': 'Новогодние выходные', 'new_year_eve': 'Предновогодний день',
    'holiday': 'Государственный праздник или перенесённый выходной',
    'working_weekend': 'Рабочая суббота', 'school_break': 'Школьные каникулы',
    'summer': 'Летние школьные каникулы',
}


@lru_cache(maxsize=4096)
def calendar_kind(day: date) -> str:
    if (day.month, day.day) == (12, 31):
        return 'new_year_eve'
    if (day.month == 1 and day.day <= 8) or any(start <= day <= end for start, end in _NEW_YEAR.values()):
        return 'new_year'
    if (day.month, day.day) in _HOLIDAYS | _EXTRA_DAYS_OFF.get(day.year, set()):
        return 'holiday'
    if day in _WORKING_WEEKENDS:
        return 'working_weekend'
    return next((kind for start, end, kind in _SCHOOL_BREAKS if start <= day <= end), '')


def calendar_effects(values, before: date) -> dict[str, tuple[float, int]]:
    """Медиана отношения к обычным сопоставимым дням с поправкой на объём выборки."""
    normal = defaultdict(list)
    special = []
    for day, value in values.items():
        if day >= before or value <= 0:
            continue
        kind = calendar_kind(day)
        if kind:
            special.append((day, kind, value))
        else:
            normal[day.weekday()].append((day, value))
    samples = defaultdict(list)
    for day, kind, value in special:
        peers = [(abs((day - other).days), amount) for other, amount in normal[day.weekday()]
                 if abs((day - other).days) <= 84]
        if len(peers) >= 3:
            baseline = median(amount for _, amount in sorted(peers)[:6])
            samples[kind].append(value / baseline)
    return {kind: (max(.7, min(1.3, 1 + (median(rows) - 1) * len(rows) / (len(rows) + 5)))
                   if len(rows) >= 3 or kind == 'new_year_eve' else 1., len(rows))
            for kind, rows in samples.items()}


def calendar_factor(day: date, effects: dict) -> float:
    return effects.get(calendar_kind(day), (1., 0))[0]
