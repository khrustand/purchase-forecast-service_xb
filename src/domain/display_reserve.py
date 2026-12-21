"""Подбор запаса блюд к концу периода поставки."""

from dataclasses import dataclass
from datetime import date
from statistics import median

from src.domain.demand_planning import COMPARABLE_WINDOWS, adjusted_demand_scenarios


DISPLAY_RESERVE_START = date(2026, 12, 7)
REDUCED_RESERVE_START = date(2026, 12, 16)
MAX_PER_DISH = 3


@dataclass(frozen=True)
class ReserveOption:
    profit_change: float
    available_extra: float
    remaining_extra: float


@dataclass(frozen=True)
class ReserveDish:
    key: str
    price: float
    options: tuple[ReserveOption, ...]


def display_reserve_dish(
    key: str, history: dict[date, float], days: list[date], cutoff: date,
    factors: list[float], guest_quantity: int, price: float, cost: float,
) -> ReserveDish | None:
    samples, weights, basis = adjusted_demand_scenarios(history, days, cutoff, factors)
    if basis != COMPARABLE_WINDOWS:
        return None

    totals = [sum(sample) for sample in samples]
    options = []
    for extra in range(MAX_PER_DISH + 1):
        quantity = guest_quantity + extra
        sales_extra = sum(weight * (min(quantity, demand) - min(guest_quantity, demand))
                          for demand, weight in zip(totals, weights))
        available_extra = sum(weight for demand, weight in zip(totals, weights)
                              if guest_quantity < demand + 1 <= quantity)
        options.append(ReserveOption(sales_extra * price - extra * cost, available_extra, extra - sales_extra))
    return ReserveDish(key, price, tuple(options))


def conservative_weekend(delivery: date) -> bool:
    return delivery >= REDUCED_RESERVE_START and delivery.weekday() == 4


def choose_display_reserve(dishes: list[ReserveDish], delivery: date) -> tuple[dict[str, int], dict]:
    weekend = conservative_weekend(delivery)
    if delivery < REDUCED_RESERVE_START:
        minimum, maximum = 20, 25
    elif weekend:
        minimum, maximum = 0, 5
    else:
        minimum, maximum = 8, 12
    # Медианная цена порции служит единым ориентиром ценности блюда в выборе гостя.
    # Выручку за наличие она не начисляет.
    value_per_dish = median(dish.price for dish in dishes) if dishes else 0
    best: dict[int, tuple[float, tuple[int, ...]]] = {0: (0.0, ())}
    for dish in dishes:
        next_best: dict[int, tuple[float, tuple[int, ...]]] = {}
        for count, (score, distribution) in best.items():
            for extra, option in enumerate(dish.options):
                total = count + extra
                if total > maximum:
                    break
                if weekend and option.remaining_extra > extra / 2 + 1e-8:
                    continue
                candidate_score = score + option.profit_change + value_per_dish * option.available_extra
                if total not in next_best or round(candidate_score, 8) > round(next_best[total][0], 8):
                    next_best[total] = (candidate_score, (*distribution, extra))
        best = next_best

    possible = [count for count in best if count >= minimum]
    selected_count = (max(possible, key=lambda count: (round(best[count][0], 8), -count))
                      if possible else max(best))
    _, distribution = best[selected_count]
    selected = [(dish, extra) for dish, extra in zip(dishes, distribution) if extra]
    quantities = {dish.key: extra for dish, extra in selected}
    options = [dish.options[extra] for dish, extra in selected]
    return quantities, {
        'quantity': selected_count,
        'minimum': minimum,
        'maximum': maximum,
        'weekend_sell_through_minimum': 0.5 if weekend else None,
        'value_per_dish': round(value_per_dish, 2),
        'profit_change': round(sum(option.profit_change for option in options), 2),
        'available_extra': round(sum(option.available_extra for option in options), 2),
        'remaining_extra': round(sum(option.remaining_extra for option in options), 2),
    }
