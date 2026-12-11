"""Early-warning readings supported by manufactured financial and risk inputs."""
from __future__ import annotations

import random
from datetime import datetime, timedelta

from app.configuration.decision_models import run_model
from app.configuration.formulas import param as P, use_context
from app.early_warning.service import sector_stress
from app.manufacture_data.synthetic_model import Workout, fmt


def generate_previous_inputs(record: dict, rng: random.Random) -> dict:
    """Store a coherent prior synthetic snapshot when a counterparty is made."""
    m, exposure = record["metrics"], record["exposure"]
    change = lambda value, low, high: round(max(0, value * rng.uniform(low, high)), 4)
    return {
        "as_of": (datetime.fromisoformat(record["generated_at"]) - timedelta(days=90)).date().isoformat(),
        "debt": change(m["debt"], .85, 1.15),
        "cash": change(m["cash"], .8, 1.2),
        "ebitda": change(m["ebitda"], .8, 1.2),
        "covenant_headroom": min(1, change(m["covenant_headroom"], .7, 1.3)),
        "ead": change(exposure["ead"], .75, 1.15),
        "limit": change(m["limit"], .9, 1.1),
        "supplier_share": min(100, change(m["supplier_share"], .8, 1.2)),
        "customer_revenue_share": min(100, change(m["customer_revenue_share"], .8, 1.2)),
        "country_risk_index": min(100, change(m["country_risk_index"], .85, 1.15)),
        "sector_stress_index": min(100, change(m["sector_stress_index"], .85, 1.15)),
        "incident_rate": min(100, change(m["incident_rate"], .75, 1.25)),
    }


def generate_indicators(record: dict, rng: random.Random | None = None) -> list[dict]:
    m, exposure, company = record["metrics"], record["exposure"], record["company"]
    periods = (("Current", {**m, "ead": exposure["ead"]}), ("Previous", record["early_warning_previous_inputs"]))
    date = record["generated_at"][:10]
    measure_keys = ("debt", "cash", "ebitda", "covenant_headroom", "ead", "limit")
    measures = {period: run_model("early-warning", operation="measures", **{key: inputs[key] for key in measure_keys})
                for period, inputs in periods}

    def row(code: str, name: str, category: str, measure, threshold: float, lower_bad: bool,
            formula: str, unit: str = "", decimals: int = 1) -> dict:
        """`measure(workout, period, inputs)` records its own steps and returns the period's value."""
        w = Workout()
        current, previous = (measure(w, period, inputs) for period, inputs in periods)
        buffer = P("indicator.watch_buffer")
        decision = run_model("early-warning", operation="thresholds", current=current, previous=previous,
                             threshold=threshold, lower_bad=lower_bad, buffer=buffer)
        breached, watch = decision["breached"], decision["watch"]
        status, trend, adverse = decision["status"], decision["trend"], decision["adverse"]
        c, p = fmt(current, 4), fmt(previous, 4)
        w.note("Trend", f"current {c} vs previous {p}" + (" (lower is worse)" if lower_bad else " (higher is worse)"),
               f"{trend}, {'adverse' if adverse else 'not adverse'}")
        sign, factor, safe_side, worse_side = ("≤", round(1 + buffer, 6), "above", "at or below") if lower_bad else ("≥", round(1 - buffer, 6), "below", "at or above")
        watch_level = f"watch level {fmt(threshold * factor, 4)} (threshold × {factor})"
        if breached:
            work = f"{c} {sign} threshold {fmt(threshold)}"
        elif watch:
            work = f"{c} is {safe_side} threshold {fmt(threshold)} but {worse_side} {watch_level}"
        else:
            work = f"{c} is {safe_side} {watch_level}"
        w.note("Status", work, status)
        return {"id": f"EWI-{company['id']}-{code}", "indicator": name, "category": category,
                "current": f"{current:,.{decimals}f}{unit}", "previous": f"{previous:,.{decimals}f}{unit}",
                "trend": trend, "adverse": adverse,
                "threshold": f"{sign} {threshold:,.{decimals}f}{unit}",
                "status": status, "riskLevel": decision["risk_level"],
                "date": date, "formula": formula, "workout": w.steps, "provenance": "DEMO"}

    def leverage(w: Workout, period: str, p: dict) -> float:
        net_debt = w.step(f"{period} net debt", f"max(0, debt − cash) = max(0, {fmt(p['debt'])} − {fmt(p['cash'])})",
                          measures[period]["net_debt"])
        return w.step(f"{period} net debt / EBITDA", f"{fmt(net_debt)} ÷ max(EBITDA {fmt(p['ebitda'])}, 0.01)",
                      measures[period]["leverage"], 4)

    def covenant(w: Workout, period: str, p: dict) -> float:
        return w.step(f"{period} covenant headroom (%)", f"{fmt(p['covenant_headroom'], 4)} × 100", measures[period]["covenant"], 4)

    def utilization(w: Workout, period: str, p: dict) -> float:
        return w.step(f"{period} utilisation (%)", f"EAD {fmt(p['ead'])} ÷ max(limit {fmt(p['limit'])}, 0.01) × 100",
                      measures[period]["utilization"], 4)

    def stored(key: str, label: str):
        def measure(w: Workout, period: str, p: dict) -> float:
            return w.step(f"{period} {label}", "stored value", p[key], 4)
        return measure

    def sector(w: Workout, period: str, p: dict) -> float:
        with use_context({f"var:{key}": value for key, value in p.items() if isinstance(value, (int, float))}):
            result = sector_stress(p["sector_stress_index"], p["country_risk_index"], p["incident_rate"])
        weights = result["weights"]
        return w.step(f"{period} sector stress", f"{fmt(weights['industry_default_rate'])} × sector stress index {fmt(p['sector_stress_index'])}"
                      f" + {fmt(weights['rating_downgrades'])} × country risk index {fmt(p['country_risk_index'])}"
                      f" + {fmt(weights['market_indicators'])} × incident rate {fmt(p['incident_rate'])}", result["score"], 4)

    return [
        row("LEVERAGE", "Net debt / EBITDA", "Leverage", leverage, P("indicator.leverage"), False,
            "(Debt − cash) ÷ EBITDA; both periods use stored manufactured inputs.", "x"),
        row("COVENANT", "Covenant headroom", "Credit", covenant, P("indicator.covenant"), True, "Stored covenant headroom × 100 for each period.", "%"),
        row("UTILIZATION", "Bank exposure utilisation", "Exposure", utilization, P("indicator.utilization"), False,
            "Stored exposure at default ÷ stored applicable limit × 100 for each period.", "%"),
        row("SUPPLIER", "Top supplier concentration", "Supplier", stored("supplier_share", "top supplier share"), P("indicator.supplier"), False,
            "Stored largest-supplier share for each manufactured period.", "%"),
        row("CUSTOMER", "Top customer concentration", "Customer", stored("customer_revenue_share", "top customer revenue share"), P("indicator.customer"), False,
            "Stored largest-customer revenue share for each manufactured period.", "%"),
        row("COUNTRY", "Country risk score", "Country", stored("country_risk_index", "country risk index"), P("indicator.country"), False,
            "Stored normalized country risk index for each period; methodology requires an approved source for live use.", decimals=0),
        row("SECTOR", "Sector stress index", "Sector", sector, P("indicator.sector"), False,
            f"{P('sector.industry_default_rate'):.0%} sector stress index + {P('sector.rating_downgrades'):.0%} country risk index + {P('sector.market_indicators'):.0%} incident rate, calculated from each period's stored inputs.", decimals=0),
    ]


def attach_indicator_workouts(record: dict) -> dict:
    """Add workouts to stored indicators, recomputed from stored current and previous inputs.

    A workout is attached only when recomputing reproduces the stored reading exactly.
    """
    try:
        fresh = {row["id"]: row for row in generate_indicators(record)}
    except (KeyError, TypeError, ValueError):
        return record
    for item in record.get("early_warning_indicators") or []:
        row = fresh.get(item.get("id"))
        if row and all(row[key] == item.get(key) for key in ("current", "previous", "status", "trend")):
            item["workout"] = row["workout"]
    return record
