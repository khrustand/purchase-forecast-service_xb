"""План, факт и прогноз выручки и списаний по данным на выбранную дату."""
from calendar import monthrange
from datetime import date, timedelta
from statistics import median

from src.domain.loss_budget import GROUPS, allocate_loss_budget
from src.domain.spb_calendar import CALENDAR_LABELS, calendar_effects, calendar_factor, calendar_kind


ALL = 'all'
REVENUE_KEYS = (ALL, *GROUPS)


def month_days(month):
    return [month.replace(day=i) for i in range(1, monthrange(month.year, month.month)[1] + 1)]


def weekday_history(values, day, cutoff):
    return sorted((d for d in values if d <= cutoff and d.weekday() == day.weekday()), reverse=True)[:8]


def seasonal_factor(period, cutoff, revenue):
    """Данные год назад меняют уровень общей выручки. Долей категорий в них нет."""
    if cutoff.year < 2:
        return 1.
    try:
        prior_days = [day.replace(year=day.year - 1) for day in period]
        prior_cutoff = cutoff.replace(year=cutoff.year - 1)
    except ValueError:
        return 1.
    if not prior_days or any(day not in revenue for day in prior_days):
        return 1.
    samples = [weekday_history(revenue, day, prior_cutoff) for day in prior_days]
    if any(len(days) < 4 for days in samples):
        return 1.
    typical = sum(median(revenue[d] for d in days) for days in samples)
    return max(.7, min(1.3, sum(revenue[day] for day in prior_days) / typical)) if typical > 0 else 1.


def historical_rates(sales, losses, covered, cutoff):
    days = sorted(d for d in sales if d in covered and d <= cutoff)
    if len(days) < 14:
        return None, days
    by_group = {}
    for g in GROUPS:
        revenue = sum(sales[d][g] for d in days)
        if revenue <= 0:
            return None, days
        by_group[g] = max(0, sum(losses.get(d, {}).get(g, 0) for d in days) / revenue)
    return by_group, days


def _expected_revenue(period, cutoff, sales, totals, calendar):
    normalized_totals = {d: value / calendar_factor(d, calendar) for d, value in totals.items()}
    factor = seasonal_factor(period, cutoff, normalized_totals)
    result = dict.fromkeys(REVENUE_KEYS, 0.)
    for day in period:
        for g in REVENUE_KEYS:
            series = totals if g == ALL else sales
            observed = weekday_history(series, day, cutoff)
            if len(observed) < 4:
                return None, factor
            values = [normalized_totals[d] if g == ALL else series[d][g] / calendar_factor(d, calendar)
                      for d in observed]
            result[g] += max(0., median(values)) * factor * calendar_factor(day, calendar)
    return result, factor


def build_position(month, cutoff, sales, totals, losses, covered, *, bdr=None, revenue_override=None):
    period = month_days(month)
    before = period[0] - timedelta(days=1)
    # План использует историю до первого числа. Факт выбранного месяца не влияет на этот расчёт.
    plan_cutoff = min(before, cutoff)
    plan_calendar = calendar_effects(totals, plan_cutoff + timedelta(days=1))
    rates, reference_days = historical_rates(sales, losses, covered, plan_cutoff)
    plan_sales, _ = _expected_revenue(period, plan_cutoff, sales, totals, plan_calendar)
    if plan_sales and bdr and plan_sales[ALL] > 0:
        scale = bdr / plan_sales[ALL]
        plan_sales = {g: v * scale for g, v in plan_sales.items()}
        plan_sales[ALL] = bdr
    plan_limits = allocate_loss_budget(plan_sales[ALL], plan_sales, rates=rates) if plan_sales and rates else None

    actual_days = [d for d in period if d <= cutoff]
    remaining = [d for d in period if d > cutoff]
    sales_gaps = [d for d in actual_days if d not in sales or d not in totals]
    loss_gaps = [d for d in actual_days if d not in covered]
    fact_sales = {g: sum(totals.get(d, 0.) if g == ALL else sales.get(d, {}).get(g, 0.)
                         for d in actual_days) for g in REVENUE_KEYS}
    fact_loss = {g: sum(losses.get(d, {}).get(g, 0.) for d in actual_days) for g in (*GROUPS, 'unassigned')}
    fact_loss[ALL] = sum(fact_loss[g] for g in GROUPS)

    forecast_calendar = calendar_effects(totals, cutoff + timedelta(days=1))
    future_sales, factor = _expected_revenue(remaining, plan_cutoff, sales, totals, forecast_calendar)
    pace = {}
    if remaining and future_sales and not sales_gaps and len(actual_days) >= 7:
        expected_to_date, _ = _expected_revenue(actual_days, plan_cutoff, sales, totals, forecast_calendar)
        if expected_to_date and expected_to_date[ALL] > 0:
            days = len(actual_days)
            for g in REVENUE_KEYS:
                ratio = fact_sales[g] / expected_to_date[g] if expected_to_date[g] > 0 else 1.
                # Сглаживание первой недели и ограничение реакции на разовый скачок.
                pace[g] = 1 + (max(.7, min(1.3, ratio)) - 1) * days / (days + 7)
                future_sales[g] *= pace[g]
    projected_sales = ({g: fact_sales[g] + future_sales[g] for g in REVENUE_KEYS}
                       if future_sales is not None and not sales_gaps else None)
    automatic_revenue = projected_sales[ALL] if projected_sales is not None else None
    projected_losses = None
    if projected_sales is not None and not loss_gaps:
        projected_losses = {g: fact_loss[g] for g in GROUPS}
        for day in remaining:
            reference = weekday_history({d: v for d, v in sales.items() if d in covered}, day, cutoff)
            if len(reference) < 4:
                projected_losses = None
                break
            for g in GROUPS:
                denominator = sum(sales[d][g] for d in reference)
                if denominator > 0:
                    rate = sum(losses.get(d, {}).get(g, 0.) for d in reference) / denominator
                    normal = median(sales[d][g] / calendar_factor(d, forecast_calendar) for d in reference)
                    projected_losses[g] += max(0, rate) * max(0, normal) * factor * calendar_factor(day, forecast_calendar)
        if projected_losses is not None:
            projected_losses[ALL] = sum(projected_losses.values())
    revision_status = ''
    scenario_sales = scenario_limits = None
    if revenue_override is not None:
        if not remaining:
            revision_status = 'Месяц закрыт, лимит считается по фактической выручке.'
        elif projected_sales is None or future_sales[ALL] <= 0:
            revision_status = 'Для уточнения выручки не хватает данных по закрытым или оставшимся дням.'
        elif revenue_override < round(fact_sales[ALL], 2):
            revision_status = 'Уточнённая выручка ниже уже полученной. Применён автоматический прогноз.'
        else:
            scale = max(0., revenue_override - fact_sales[ALL]) / future_sales[ALL]
            scenario_sales = {g: fact_sales[g] + future_sales[g] * scale for g in REVENUE_KEYS}
            scenario_sales[ALL] = revenue_override
            scenario_limits = allocate_loss_budget(revenue_override, scenario_sales, rates=rates) if rates else None
            revision_status = 'Ручной сценарий сохранён для сравнения. Рабочий прогноз обновляется по новым отчётам.'
    dynamic = allocate_loss_budget(projected_sales[ALL], projected_sales, rates=rates) if projected_sales and rates else None
    return {'month': month.isoformat()[:7], 'cutoff': str(min(cutoff, period[-1])), 'days': len(period),
            'elapsed': len(actual_days), 'sales_gaps': sales_gaps, 'loss_gaps': loss_gaps,
            'reference_days': reference_days, 'seasonal_factor': factor, 'bdr': bdr,
            'plan_sales': plan_sales, 'plan_limits': plan_limits, 'fact_sales': fact_sales, 'fact_loss': fact_loss,
            'forecast_sales': projected_sales, 'forecast_loss': projected_losses, 'forecast_limits': dynamic,
            'automatic_revenue': automatic_revenue, 'revenue_override': revenue_override, 'revision_status': revision_status,
            'scenario_sales': scenario_sales, 'scenario_limits': scenario_limits, 'pace': pace,
            'calendar': [(day, CALENDAR_LABELS[kind], *forecast_calendar.get(kind, (1., 0)))
                         for day in remaining if (kind := calendar_kind(day))]}


def backtest(sales, totals, losses, covered, *, before):
    """Прогноз на 13-е число сравнивается только с полными, уже закрытыми месяцами."""
    reports = []
    months = sorted({d.replace(day=1) for d in sales})
    for month in months:
        end = month_days(month)[-1]
        if end >= before:
            continue
        past = build_position(month, month.replace(day=13), sales, totals, losses, covered)
        final = build_position(month, end, sales, totals, losses, covered)
        if not past['forecast_sales'] or not past['forecast_loss'] or final['sales_gaps'] or final['loss_gaps']:
            continue
        reports.append({'month': past['month'], 'sales': past['forecast_sales'], 'actual_sales': final['fact_sales'],
                        'loss': past['forecast_loss'], 'actual_loss': final['fact_loss']})
    return reports
