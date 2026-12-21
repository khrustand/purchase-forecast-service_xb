"""Локальное хранение состава и журнала решений."""

from datetime import date, datetime, timedelta
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from src.domain.assortment_review import ReportedWindow, plan_early_review, review_assortment, start_assortment
from src.domain.order_policy import MOSCOW, earliest_delivery
from src.infrastructure.assortment_reports import AssortmentReports


_LOCK = Lock()


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        file.write(encoded)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _scheduled_matrix(plan: dict, candidates: list[dict], economics: list[dict], windows: list[ReportedWindow],
                      clock: datetime, delivery: date, capacity: int,
                      reports: AssortmentReports | None) -> tuple[dict, dict | None]:
    scheduled = plan.get('early_review')
    if not scheduled:
        return plan, None

    target = date.fromisoformat(scheduled['delivery'])
    deadline = datetime.fromisoformat(scheduled['decide_at']).astimezone(MOSCOW)
    as_of = min(clock.date(), deadline.date())
    decision = scheduled.get('decision')
    locked = decision is not None or clock >= deadline
    if decision is None:
        preview = plan_early_review(plan, candidates, economics, windows, target, as_of, capacity)
        decision = {'slots': preview['slots'], 'changes': preview['changes']}
        if locked:
            if reports is not None:
                _, baseline = review_assortment(plan, candidates, economics, windows, target, as_of, capacity)
                decision['test_results'] = reports.trial_results(baseline['trial_progress'], as_of=as_of)
            plan = {**plan, 'early_review': {**scheduled, 'decision': decision}}

    future = {**plan, 'slots': decision['slots'], 'changes': decision['changes']}
    _, matrix = review_assortment(future, candidates, economics, windows, target, clock.date(), capacity,
                                  allow_changes=False)
    events = [row for row in matrix['recent_changes']
              if row['delivery'] == str(target) and row['kind'] in ('trial_scheduled', 'trial_replaced', 'promoted')]
    info = {'delivery': str(target), 'decide_at': deadline.isoformat(), 'locked': locked,
            'change': events[-1] if events else None}
    final_results = {'report': decision['test_results'], 'decision': info} if 'test_results' in decision else None
    if locked and delivery >= target:
        future.pop('early_review')
        if final_results:
            future['last_test_review'] = final_results
        return future, None
    matrix['early_review'] = info
    return plan, {'delivery': str(target), 'matrix': matrix, 'info': info, 'results': final_results}


def update_assortment(plan_path: Path, proposal: dict, candidates: list[dict],
                      economics: list[dict], clock: datetime, windows: list[ReportedWindow], *,
                      reports: AssortmentReports | None = None) -> dict:
    clock = clock.replace(tzinfo=MOSCOW) if clock.tzinfo is None else clock.astimezone(MOSCOW)
    delivery = earliest_delivery(clock)
    with _LOCK:
        try:
            existing = json.loads(plan_path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            existing = None
        if existing is None:
            if proposal['vacancies'] or not economics:
                return proposal
            plan = start_assortment(proposal['rows'], delivery, delivery + timedelta(days=7))
        else:
            plan = existing
        plan, scheduled = _scheduled_matrix(plan, candidates, economics, windows, clock, delivery, proposal['capacity'],
                                            reports)
        # До запланированной поставки не перезаписываем уже зафиксированное решение.
        recent = clock.date() - timedelta(days=7)
        fresh = reports is None or (any(day >= recent for day in reports.sales_days)
                                    and any(day >= recent for day in reports.waste_days))
        resolved, matrix = review_assortment(plan, candidates, economics, windows, delivery,
                                             clock.date(), proposal['capacity'],
                                             allow_changes=not scheduled and fresh)
        reviewed = matrix.pop('reviewed_trials')
        if scheduled:
            matrix['early_review'] = scheduled['info']
            matrix['scheduled_assortment'] = scheduled
        if reports is not None:
            new_events = resolved['changes'][len(plan['changes']):]
            for event in new_events:
                if event['kind'] not in ('promoted', 'trial_replaced'):
                    continue
                change = next(row for row in matrix['recent_changes']
                              if row['delivery'] == str(delivery) and row['kind'] == event['kind'])
                resolved['last_test_review'] = {
                    'report': reports.trial_results(reviewed),
                    'decision': {'delivery': str(delivery), 'locked': True,
                                 'decide_at': clock.isoformat(), 'change': change},
                }
            matrix['test_review'] = {
                'fresh': fresh,
                'delivery': str(delivery),
                'changes': matrix['recent_changes'],
                'rotation': matrix['rotation_progress'],
                'current': reports.category_results(matrix['trial_progress'], matrix['rows']),
                'decision': matrix.get('early_review'),
                'last': (scheduled and scheduled['results']) or resolved.get('last_test_review'),
            }
        if existing != resolved:
            _write_json(plan_path, resolved)
        return matrix
