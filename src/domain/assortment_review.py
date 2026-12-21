"""Стабильные места витрины и решения по сопоставимым отчётам."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from src.domain.assortment import rank_profit_rows


MIN_TEST_WINDOWS = 4
MAX_TEST_WINDOWS = 6
ROTATION_PERIOD = timedelta(weeks=3)


def test_review_thursday(first_day: date) -> date:
    day_eleven = first_day + timedelta(days=10)
    return day_eleven + timedelta(days=(3 - day_eleven.weekday()) % 7)


@dataclass(frozen=True)
class ReportedWindow:
    start: date
    days: int
    sku: str
    sold: Decimal
    waste: Decimal
    gross_profit: Decimal
    waste_cost: Decimal
    staff_cost: Decimal
    waste_report: bool
    profit_known: bool = True

    @property
    def profit(self) -> Decimal:
        return self.gross_profit - self.waste_cost - self.staff_cost


@dataclass(frozen=True)
class Comparison:
    profit_gain: Decimal
    waste_increase: Decimal
    windows: int
    wins: int


def start_assortment(rows: list[dict], delivery: date, review_from: date) -> dict:
    return {
        'review_from': str(review_from),
        'slots': [{'sku': row['sku'], 'role': row['role'], 'since': str(delivery), 'category': row['category']}
                  for row in rows],
        'changes': [],
    }


def _wins(result: Comparison) -> bool:
    return result.profit_gain > 0 and result.waste_increase <= 0 and result.wins >= 2


def _compare(candidate: dict, incumbent: dict, history: dict, *, across_groups: bool = False) -> Comparison | None:
    if not across_groups and candidate['category'] != incumbent['category']:
        return None
    left = history.get(candidate['sku'], {})
    right = history.get(incumbent['sku'], {})
    common = [day for day in sorted(left.keys() & right.keys())
              if left[day].days == right[day].days and left[day].waste_report and right[day].waste_report
              and left[day].profit_known and right[day].profit_known]
    common = common[-MAX_TEST_WINDOWS:]
    weekdays = Counter(day.weekday() for day in common)
    comparable = [day for day in common if weekdays[day.weekday()] >= 2]
    if not comparable:
        return None
    profit_deltas = [left[day].profit - right[day].profit for day in comparable]
    waste_delta = sum((left[day].waste_cost - right[day].waste_cost for day in comparable), Decimal(0))
    return Comparison(sum(profit_deltas) / len(comparable), waste_delta, len(comparable),
                      sum(delta > 0 for delta in profit_deltas))


def review_assortment(plan: dict, candidates: list[dict], economics: list[dict], facts: list[ReportedWindow],
                      delivery: date, today: date, capacity: int, *, early_test_review: bool = False,
                      allow_changes: bool = True) -> tuple[dict, dict]:
    active = {row['sku']: row for row in candidates
              if row['sku'] and row.get('active', True) and not row.get('own_production', False)}
    active_keys = {row['key'] for row in active.values()}
    stats = {row['key']: row for row in economics if row['key'] in active_keys}
    ranked = {row['key']: row for row in rank_profit_rows(list(stats.values()))}
    options = sorted(active.values(), key=lambda row: (-ranked.get(row['key'], {}).get('matrix_score', -1), row['sku']))
    slots = {row['sku']: dict(row) for row in plan['slots']}
    changes = list(plan['changes'])
    retired = {row['out'] for row in changes if row['kind'] in ('trial_replaced', 'trial_scheduled')}

    def change(kind: str, outgoing: str, incoming: str, reason: str) -> None:
        changes.append({'delivery': str(delivery), 'kind': kind, 'out': outgoing, 'in': incoming, 'reason': reason})

    observed = {fact.sku for fact in facts if fact.start < today}

    def test_candidate(category: str | None = None) -> dict | None:
        pool = [row for sku, row in active.items() if sku not in slots and sku not in retired and sku not in observed
                and (category is None or row['category'] == category)
                and stats.get(row['key'], {}).get('sold', 0) == 0
                and stats.get(row['key'], {}).get('waste_cost', 0) == 0]
        return min(pool, key=lambda row: (not row.get('added_to_menu'), row.get('test_priority', 100), row['name']), default=None)

    for sku in list(slots):
        if sku in active:
            continue
        slot = slots.pop(sku)
        replacement = test_candidate(slot.get('category')) if slot['role'] == 'experiment' else next(
            (row for row in options if row['sku'] not in slots and row['key'] in ranked
             and row['category'] == slot.get('category')), None)
        if replacement is None and slot['role'] != 'experiment':
            replacement = next((row for row in options if row['sku'] not in slots and row['key'] in ranked), None)
        if replacement is None and slot['role'] == 'experiment':
            replacement = test_candidate()
        incoming = replacement['sku'] if replacement else ''
        if replacement:
            slots[incoming] = {'sku': incoming, 'role': slot['role'], 'since': str(delivery), 'category': replacement['category']}
        change('unavailable', sku, incoming, 'Позиция исключена из доступного меню поставки.')

    for sku, slot in slots.items():
        slot['category'] = active[sku]['category']

    history: dict[str, dict[date, ReportedWindow]] = {}
    for fact in facts:
        if fact.sku not in active or fact.start + timedelta(days=fact.days) > today:
            continue
        since = slots.get(fact.sku, {}).get('since')
        if since and str(fact.start) < since:
            continue
        history.setdefault(fact.sku, {})[fact.start] = fact

    tests = [sku for sku, slot in slots.items() if slot['role'] == 'experiment']
    rotation = [sku for sku, slot in slots.items() if slot['role'] == 'rotation']
    core = [sku for sku, slot in slots.items() if slot['role'] == 'core']
    week = delivery.isocalendar()[:2]
    schedule_open = allow_changes and delivery >= date.fromisoformat(plan['review_from'])
    week_events = {row['kind'] for row in changes
                   if date.fromisoformat(row['delivery']).isocalendar()[:2] == week}
    changed_this_week = bool(week_events - {'unavailable', 'core_swap'})

    def mature(sku: str) -> bool:
        return today >= date.fromisoformat(slots[sku]['since']) + ROTATION_PERIOD

    def comparisons(sku: str, group: list[str], *, across: bool = False) -> list[tuple[str, Comparison]]:
        return [(peer, result) for peer in group
                if (result := _compare(active[sku], active[peer], history, across_groups=across))]

    def alternate_slot(sku: str) -> tuple[str, Comparison, dict] | None:
        # Собственная группа проверена. Новым тестом восстанавливаем место в группе выбывшего блюда.
        options = []
        for peer, match in comparisons(sku, rotation, across=True):
            if not mature(peer) or not _wins(match) or match.windows < MIN_TEST_WINDOWS:
                continue
            successor = test_candidate(active[peer]['category'])
            if successor:
                options.append((peer, match, successor))
        return max(options, key=lambda x: (bool(x[2].get('added_to_menu')), x[1].profit_gain, x[0]), default=None)

    progress = []
    wins = []
    weak_tests = []
    weak_threshold = MIN_TEST_WINDOWS if early_test_review else MAX_TEST_WINDOWS
    for sku in tests:
        deliveries = history.get(sku, {})
        count = len(deliveries)
        documented_losses = sum(fact.waste > 0 for fact in deliveries.values())
        same_group = [peer for peer in rotation if active[peer]['category'] == active[sku]['category']]
        peers = comparisons(sku, same_group or core)
        new_test = test_candidate(active[sku]['category']) or test_candidate()
        review_day = test_review_thursday(date.fromisoformat(slots[sku]['since']))
        ready = early_test_review or today >= review_day
        winning_peers = [(peer, result) for peer, result in peers if _wins(result)]
        if not ready:
            status = f'Первая оценка {review_day:%d.%m.%Y}.'
        elif count < MIN_TEST_WINDOWS:
            status = f'Есть данные за {count} из 4 необходимых периодов поставки.'
        elif not peers:
            status = 'Ждём повтор сопоставимого периода в своей группе с продажами и актами.'
        elif winning_peers:
            if same_group:
                eligible = [(peer, match) for peer, match in winning_peers if early_test_review or mature(peer)]
                best = max(eligible, key=lambda pair: (pair[1].profit_gain, pair[1].windows, pair[0]), default=None)
                promotion = (*best, new_test) if best and new_test else None
            else:
                promotion = (alternate_slot(sku) if any(match.windows >= MIN_TEST_WINDOWS
                                                        for _, match in winning_peers) else None)
            if promotion:
                peer, match, successor = promotion
                wins.append((match.profit_gain, sku, peer, successor, match.windows))
                status = 'Готов к переводу в ротацию.'
            else:
                status = 'Есть преимущество. Ждём свободное место после трёх недель ротации и доступную новинку.'
        elif count >= weak_threshold and all(result.profit_gain <= 0 for _, result in peers):
            if documented_losses < 2:
                status = 'Без повторных списаний нельзя отличить слабый спрос от нехватки на витрине.'
            elif new_test:
                weak_tests.append((max(result.profit_gain for _, result in peers), sku, new_test))
                status = 'Готов к замене по результатам продаж и повторных списаний.'
            else:
                status = 'Ждём доступное блюдо для нового теста.'
        else:
            status = 'Пока нет устойчивого преимущества по прибыли и списаниям. Проверим при обновлении отчётов.'
        recent = sorted(deliveries.values(), key=lambda fact: fact.start)[-4:]
        progress.append({'sku': sku, 'name': active[sku]['name'], 'since': slots[sku]['since'], 'windows': count, 'status': status,
                         'loss_windows': documented_losses,
                         'recent': {'windows': len(recent), 'sold': float(sum(f.sold for f in recent)),
                                    'waste': float(sum(f.waste for f in recent)),
                                    'with_acts': sum(f.waste_report for f in recent)},
                         'matches': [{'name': active[other]['name'], 'windows': match.windows,
                                      'wins': match.wins, 'delta': float(match.profit_gain),
                                      'waste_delta': float(match.waste_increase)}
                                     for other, match in peers],
                         'sold': float(sum(fact.sold for fact in deliveries.values())),
                         'waste': float(sum(fact.waste for fact in deliveries.values()))})

    can_replace = schedule_open and not changed_this_week
    if can_replace:
        if wins:
            gain, sku, peer, new_test, paired = max(wins, key=lambda row: (row[0], row[4], row[1]))
            slots.pop(peer)
            slots[sku] = {**slots[sku], 'role': 'rotation', 'since': str(delivery)}
            slots[new_test['sku']] = {'sku': new_test['sku'], 'role': 'experiment', 'since': str(delivery),
                                      'category': new_test['category']}
            reason = (f'В ротацию переходит {active[sku]["name"]}. За {paired} сопоставимых периодов '
                      f'преимущество в среднем {gain:.2f} ₽ за период при равных или меньших списаниях. '
                      f'Новый тест — {new_test["name"]}.')
            if active[sku]['category'] != active[peer]['category']:
                reason += ' Тест также превзошёл блюдо основного меню своей группы. Число мест по группам сохранено.'
            change('promoted', peer, sku, reason)
            changes[-1]['test_sku'] = new_test['sku']
        elif weak_tests:
            _, sku, new_test = min(weak_tests, key=lambda row: (row[0], row[1]))
            slots.pop(sku)
            slots[new_test['sku']] = {'sku': new_test['sku'], 'role': 'experiment', 'since': str(delivery),
                                      'category': new_test['category']}
            change('trial_replaced', sku, new_test['sku'], f'После {weak_threshold} или более периодов с повторными списаниями тест не показал преимущества в своей группе.')
        elif not early_test_review:
            alternatives = [
                (result.profit_gain, row, peer, result.windows)
                for row in options
                if row['sku'] not in slots and row['sku'] not in retired
                and row['key'] in ranked
                and len(history.get(row['sku'], {})) >= MIN_TEST_WINDOWS
                for peer in rotation if mature(peer)
                if (result := _compare(row, active[peer], history))
                and _wins(result)
            ]
            if alternatives:
                gain, row, peer, paired = max(alternatives, key=lambda item: (item[0], item[3], item[1]['sku']))
                slots.pop(peer)
                slots[row['sku']] = {'sku': row['sku'], 'role': 'rotation', 'since': str(delivery), 'category': row['category']}
                change('rotated', peer, row['sku'], f'Результат кандидата из резерва выше на {gain:.2f} ₽ за окно в {paired} сопоставимых окнах при равной или меньшей сумме зафиксированных списаний.')

    # Обмен ролями не меняет набор блюд. Не используем заново освободившееся место.
    if schedule_open and not early_test_review and 'core_swap' not in week_events:
        upgrades = [(match.profit_gain, sku, peer, match.windows)
                    for sku in rotation if sku in slots and mature(sku)
                    for peer, match in comparisons(sku, core)
                    if mature(peer) and match.windows >= MIN_TEST_WINDOWS and _wins(match)]
        if upgrades:
            gain, sku, peer, paired = max(upgrades)
            slots[sku].update(role='core', since=str(delivery))
            slots[peer].update(role='rotation', since=str(delivery))
            change('core_swap', peer, sku, f'Обмен ролями в группе «{active[sku]["category"]}». '
                   f'За {paired} периодов преимущество в среднем {gain:.2f} ₽ при равных или меньших списаниях.')

    if changed_this_week or (can_replace and (wins or weak_tests)):
        pending = {entry[1] for entry in wins + weak_tests}
        for item in progress:
            if item['sku'] in pending and item['sku'] in slots and slots[item['sku']]['role'] == 'experiment':
                item['status'] += ' Замена на эту неделю уже выбрана. В очереди на следующую неделю.'

    rotation_progress = []
    for sku, slot in slots.items():
        if slot['role'] != 'rotation':
            continue
        due = date.fromisoformat(slot['since']) + ROTATION_PERIOD
        status = f'Проверка с {due:%d.%m.%Y}.'
        if today >= due:
            matches = [result for peer, result in comparisons(sku, core)
                       if peer in slots and slots[peer]['role'] == 'core' and mature(peer)
                       and result.windows >= MIN_TEST_WINDOWS]
            if not matches:
                status = 'Для сравнения с основным меню нужны четыре сопоставимых периода.'
            elif any(_wins(match) for match in matches):
                status = 'Есть преимущество. В очереди на обмен ролями.'
            else:
                status = 'Остаётся в ротации. Преимущество для перевода в основное меню не подтверждено.'
        rotation_progress.append({'sku': sku, 'name': active[sku]['name'], 'since': slot['since'],
                                  'windows': len(history.get(sku, {})) if sku in rotation else 0,
                                  'status': status})

    rows = [{**stats.get(active[sku]['key'], {}), **active[sku], 'role': slot['role']}
            for sku, slot in slots.items()]
    reserve = [{**stats.get(row['key'], {}), **row} for row in options if row['sku'] not in slots]
    names = {row['sku']: row['name'] for row in candidates}
    recent = [{**row, 'out_name': names.get(row['out'], row['out']), 'in_name': names.get(row['in'], row['in'])}
              for row in changes[-12:]]
    result = {
        'reviewed_trials': progress,
        'capacity': capacity, 'rows': rows, 'vacancies': capacity - len(rows),
        'core_count': sum(row['role'] == 'core' for row in rows),
        'rotation_count': sum(row['role'] == 'rotation' for row in rows),
        'experiment_count': sum(row['role'] == 'experiment' for row in rows),
        'deprioritized': reserve, 'managed': True, 'review_from': plan['review_from'],
        'trial_progress': [row for row in progress if slots.get(row['sku'], {}).get('role') == 'experiment'],
        'recent_changes': recent, 'rotation_progress': rotation_progress,
        'review_delivery': str(delivery),
        'review_note': plan.get('review_note', ''),
        'notice': 'Состав сохраняется между пересчётами. Решения опираются на суточные продажи и известные списания и питание.',
    }
    for row in rows:
        if row['role'] == 'experiment' and row['sku'] not in tests:
            result['trial_progress'].append({'sku': row['sku'], 'name': row['name'], 'windows': 0, 'sold': 0, 'waste': 0,
                                             'since': slots[row['sku']]['since'],
                                             'status': f'Первая оценка {test_review_thursday(delivery):%d.%m.%Y}.'})
    return {**plan, 'slots': list(slots.values()), 'changes': changes}, result


def plan_early_review(plan: dict, candidates: list[dict], economics: list[dict], windows: list[ReportedWindow],
                      delivery: date, as_of: date, capacity: int) -> dict:
    reviewed, _ = review_assortment({**plan, 'review_from': str(delivery)}, candidates, economics, windows,
                                    delivery, as_of, capacity, early_test_review=True)
    if any(row['delivery'] == str(delivery) and row['kind'] in ('promoted', 'trial_replaced')
           for row in reviewed['changes']):
        return reviewed

    fallback = plan['early_review']['fallback']
    outgoing, incoming = fallback['out'], fallback['in']
    slots = {slot['sku']: slot for slot in reviewed['slots']}
    active = {row['sku']: row for row in candidates if row.get('active', True) and not row.get('own_production', False)}
    if (outgoing in slots and slots[outgoing]['role'] == 'experiment' and incoming in active
            and incoming not in slots and slots[outgoing]['category'] == active[incoming]['category']):
        slots.pop(outgoing)
        slots[incoming] = {'sku': incoming, 'role': 'experiment', 'since': str(delivery),
                           'category': active[incoming]['category']}
        event = {'delivery': str(delivery), 'kind': 'trial_scheduled', 'out': outgoing, 'in': incoming,
                 'reason': 'Плановое обновление теста при ограниченной истории. Новая позиция проверяется по 3 порции.'}
        return {**reviewed, 'slots': list(slots.values()), 'changes': [*reviewed['changes'], event]}
    return reviewed
