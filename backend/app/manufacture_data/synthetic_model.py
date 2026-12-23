"""Transparent, illustrative 0–100 formulas for manufactured data.

These weights are product assumptions, not part of the approved connected
counterparty methodology. They must be calibrated before use with bank data.
"""
from __future__ import annotations

from app.configuration.decision_models import lookup_band, run_model
from app.configuration.formulas import add_context, custom_expression, rule_value, definitions, evaluate, expression_env, param as P, replaced_terms, resolve as R, text as T, use_context, values as formula_values


MODEL_VERSION = "synthetic-category-2.0"
CATEGORIES = ("Credit", "Default", "Exposure", "Contagion", "Recovery", "Country", "Sector",
              "Operational", "Liquidity", "Ownership", "Supplier", "Customer", "Funding", "Legal", "Collateral")
# Overall-risk components that are plain averages of category scores (network risk is scored from relationships).
COMPONENT_CATEGORIES = {"standalone": ("Credit", "Default", "Liquidity"),
                        "concentration": ("Exposure", "Supplier", "Customer"),
                        "event": ("Operational", "Legal")}


_SLOT_PREFIX = {"Credit": "credit.", "Contagion": "contagion_cat.", "Operational": "operational.",
                "Liquidity": "liquidity.", "Ownership": "ownership.", "Supplier": "supplier.", "Customer": "customer.",
                "Funding": "funding.", "Legal": "legal.", "Collateral": "collateral."}


def build_context(metrics: dict, categories: dict | None = None, **components: float) -> dict:
    """Values a formula term can be pointed at, for one counterparty."""
    context = {f"var:{key}": value for key, value in metrics.items() if isinstance(value, (int, float))}
    context.update({f"cat:{name}": row["score"] for name, row in (categories or {}).items()})
    context.update({f"comp:{key}": value for key, value in components.items()})
    return context


def cap(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 2)


def level(score: float) -> str:
    return lookup_band(score, _card_bands()) or "LOW"


def _card_bands() -> list[tuple[float, str]]:
    return [
        (0, "LOW"), (P("band.level.moderate"), "MODERATE"),
        (P("band.level.high"), "HIGH"), (P("band.level.critical"), "CRITICAL"),
    ]


def fmt(value: float, digits: int = 2) -> str:
    """Display a workout number without trailing zeros or exponent notation."""
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


class Workout:
    """Records each intermediate value of a formula so the card can show its arithmetic."""

    def __init__(self) -> None:
        self.steps: list[dict[str, str]] = []

    def step(self, label: str, work: str, value: float, digits: int = 2, inputs: list[dict] | None = None) -> float:
        row: dict = {"label": label, "work": work, "result": fmt(value, digits)}
        if inputs:
            row["children"] = inputs
        self.steps.append(row)
        return value

    def note(self, label: str, work: str, result: str) -> None:
        """A non-numeric conclusion, such as a trend or a threshold status."""
        self.steps.append({"label": label, "work": work, "result": result})


VARIABLES = {
    "ead": "Exposure at default (EAD)", "revenue": "Annual revenue", "debt": "Total debt", "cash": "Cash and equivalents",
    "ebitda": "EBITDA (earnings before interest, tax, depreciation, amortisation)", "limit": "Approved credit limit",
    "interest_cover": "Interest cover (EBITDA ÷ interest expense)", "covenant_headroom": "Covenant headroom (share of covenant limit unused)",
    "pd": "Probability of default (PD)", "short_term_debt": "Short-term debt", "current_ratio": "Current ratio (current assets ÷ current liabilities)",
    "connected_exposure": "Exposure to connected counterparties", "dependency_score": "Dependency score",
    "path_risk_score": "Path risk score (exposure-weighted edge risk along counterparty → Level 1 → Level 2 paths)",
    "estimated_recovery": "Estimated recovery", "country_risk_index": "Country risk index", "sector_stress_index": "Sector stress index",
    "incident_rate": "Incident rate score", "critical_dependency": "Critical dependency score", "owner_share": "Largest owner share score",
    "ownership_complexity": "Ownership complexity score", "supplier_share": "Supplier concentration share",
    "replacement_months": "Months to replace key supplier", "customer_revenue_share": "Customer revenue concentration share",
    "overdue_receivables_share": "Overdue receivables share", "legal_claims": "Legal claims amount", "open_case_index": "Open case index",
    "collateral": "Eligible collateral", "collateral_haircut": "Collateral haircut",
    "assets": "Total assets", "liabilities": "Total liabilities", "lgd": "Loss given default (LGD)",
    "collateral_market_value": "Collateral market value", "outstanding": "Facility outstanding balance",
    "undrawn": "Facility undrawn amount", "ccf": "Credit conversion factor (CCF)",
    "connected_ead": "EAD of connected counterparties", "applicable_limit": "Applicable credit limit",
}


def _workout_formulas(v: dict[str, float]) -> dict[str, tuple[str, Workout, float]]:
    """Each category's formula, its step-by-step workout, and the raw (pre-clip) score."""
    ead, revenue, debt, cash, ebitda = v["ead"], v["revenue"], v["debt"], v["cash"], v["ebitda"]
    formulas = {}
    current = formula_values()
    prefixes = (*_SLOT_PREFIX.values(), "default.")
    parameters = {key: value for key, value in current.items() if key.startswith(prefixes)}
    sources = {key[4:]: R(key[4:], None) for key, source in current.items()
               if key.startswith("src.") and source != "default" and key[4:] in parameters}
    results = run_model("category-scores", metrics=v, parameters=parameters, sources=sources)
    scores = results["scores"]

    def var(*keys: str) -> list[dict]:
        """Leaf drill-down rows: the stored demo value behind each named input."""
        return [{"label": T(f"text.var.{key}") if f"text.var.{key}" in definitions() else key, "work": f"input {key}", "result": fmt(v[key], 4)}
                for key in keys if key in v]

    def category(name: str, formula: str, build) -> None:
        workout = Workout()
        raw = build(workout, scores[name])
        for term, source in replaced_terms(_SLOT_PREFIX.get(name, "~")):
            workout.note("Replaced input", f"{term} is taken from {source} instead of its default", source)
        group, custom = f"cat.{name.lower()}", custom_expression(f"cat.{name.lower()}")
        if custom:
            try:
                raw = evaluate(custom, expression_env({}), group)
                workout = Workout()
                workout.step(f"{name} risk (custom formula)", custom, cap(raw))
                formula = custom
            except ValueError as error:
                workout.note("Custom formula not used", f"{error}; the default formula was used for this counterparty", "default")
        formulas[name] = (formula, workout, raw)

    def credit(w: Workout, raw: float) -> float:
        net_debt = w.step("Net debt", f"max(0, debt − cash) = max(0, {fmt(debt)} − {fmt(cash)})", results["netDebt"],
                          inputs=var("debt", "cash"))
        leverage = w.step("Net debt / EBITDA", f"{fmt(net_debt)} ÷ {fmt(ebitda)}" + (" (EBITDA ≤ 0, so 0)" if ebitda <= 0 else ""),
                          results["leverage"], 4,
                          inputs=[{"label": "Net debt", "work": "from step 1", "result": fmt(net_debt)}, *var("ebitda")])
        lev_cap, cover_floor, cov_ref = P("credit.leverage_cap"), P("credit.cover_floor"), P("credit.covenant_ref")
        w1, w2, w3 = P("credit.w_leverage"), P("credit.w_cover"), P("credit.w_covenant")
        t1 = w.step("Leverage term", f"clip(100 × {fmt(leverage, 4)} ÷ {fmt(lev_cap)})", results["creditLeverage"])
        t2 = w.step("Interest cover term", f"clip(100 × (1 − {fmt(v['interest_cover'], 4)} ÷ {fmt(cover_floor)}))", results["creditCover"],
                    inputs=var("interest_cover"))
        t3 = w.step("Covenant headroom term", f"clip(100 × (1 − {fmt(v['covenant_headroom'], 4)} ÷ {fmt(cov_ref)}))", results["covenant"],
                    inputs=var("covenant_headroom"))
        t1, t2, t3 = R("credit.w_leverage", t1), R("credit.w_cover", t2), R("credit.w_covenant", t3)
        w.step("Credit risk", f"clip({fmt(w1)} × {fmt(t1)} + {fmt(w2)} × {fmt(t2)} + {fmt(w3)} × {fmt(t3)})", cap(raw))
        return raw

    def single(label: str, work: str, inputs: list[dict] | None = None):
        def build(w: Workout, raw: float) -> float:
            w.step(label, work, cap(raw), inputs=inputs)
            return raw
        return build

    def ratio_then(label: str, numerator: float, num_label: str, denominator: float, den_label: str,
                   result_label: str, result_work, value: float, inputs: list[dict] | None = None):
        def build(w: Workout, raw: float) -> float:
            w.step(label, f"{num_label} ÷ {den_label} = {fmt(numerator)} ÷ {fmt(denominator)}", value, 4, inputs=inputs)
            w.step(result_label, result_work(fmt(value, 4)), cap(raw))
            return raw
        return build

    def weighted(result_label: str, terms: list[tuple[float, str, float]], keys: tuple[str, ...] = ()):
        """Weighted sum of already-scored terms: (weight, label, value)."""
        def build(w: Workout, raw: float) -> float:
            work = " + ".join(f"{fmt(weight)} × {label} {fmt(value)}" for weight, label, value in terms)
            w.step(result_label, f"clip({work})", cap(raw), inputs=var(*keys))
            return raw
        return build

    category("Credit", f"{fmt(P('credit.w_leverage'))}*clip(100*net_debt/EBITDA/{fmt(P('credit.leverage_cap'))}) + {fmt(P('credit.w_cover'))}*clip(100*(1-interest_cover/{fmt(P('credit.cover_floor'))})) + {fmt(P('credit.w_covenant'))}*clip(100*(1-covenant_headroom/{fmt(P('credit.covenant_ref'))}))",
             credit)
    pd_cap = P("default.pd_cap")
    category("Default", f"PD / {fmt(pd_cap)} * 100", single("Default risk", f"clip({fmt(v['pd'], 4)} ÷ {fmt(pd_cap)} × 100)", inputs=var("pd")))
    category("Exposure", "EAD / approved_limit * 100", ratio_then(
        "EAD / approved limit", ead, "EAD", v["limit"], "approved limit",
        "Exposure risk", lambda r: f"clip({r} × 100)", results["utilization"], var("ead", "limit")))

    def contagion(w: Workout, raw: float) -> float:
        share = w.step("Connected exposure / EAD", f"{fmt(v['connected_exposure'])} ÷ {fmt(ead)}", results["connectedShare"], 4,
                      inputs=var("connected_exposure", "ead"))
        term = w.step("Connected exposure term", f"clip(100 × {fmt(share, 4)})", results["connectedTerm"])
        w1, w2, w3 = P("contagion_cat.w_connected"), P("contagion_cat.w_dependency"), P("contagion_cat.w_path")
        path_score = v.get("path_risk_score", v["dependency_score"])
        term, dependency = R("contagion_cat.w_connected", term), R("contagion_cat.w_dependency", v["dependency_score"])
        path_term = R("contagion_cat.w_path", path_score)
        w.step("Contagion risk", f"clip({fmt(w1)} × {fmt(term)} + {fmt(w2)} × dependency score {fmt(dependency)}"
                                 f" + {fmt(w3)} × path risk score {fmt(path_term)})", cap(raw), inputs=var("dependency_score", "path_risk_score"))
        return raw

    category("Contagion", f"{fmt(P('contagion_cat.w_connected'))}*clip(100*connected_exposure/EAD) + {fmt(P('contagion_cat.w_dependency'))}*dependency_score + {fmt(P('contagion_cat.w_path'))}*path_risk_score", contagion)
    category("Recovery", "(EAD - estimated_recovery) / EAD * 100", ratio_then(
        "Estimated recovery / EAD", v["estimated_recovery"], "estimated recovery", ead, "EAD",
        "Recovery risk", lambda r: f"clip(100 × (1 − {r}))", results["recoveryShare"], var("estimated_recovery", "ead")))
    category("Country", "country_risk_index", single("Country risk", f"country risk index = {fmt(v['country_risk_index'])}", var("country_risk_index")))
    category("Sector", "sector_stress_index", single("Sector risk", f"sector stress index = {fmt(v['sector_stress_index'])}", var("sector_stress_index")))
    category("Operational", f"{fmt(P('operational.w_incident'))}*incident_rate + {fmt(P('operational.w_critical'))}*critical_dependency", weighted(
        "Operational risk", [(P("operational.w_incident"), "incident rate", R("operational.w_incident", v["incident_rate"])), (P("operational.w_critical"), "critical dependency", R("operational.w_critical", v["critical_dependency"]))],
        ("incident_rate", "critical_dependency")))

    def liquidity(w: Workout, raw: float) -> float:
        cover = w.step("Cash / short-term debt", f"{fmt(cash)} ÷ {fmt(v['short_term_debt'])}", results["cashCover"], 4,
                       inputs=var("cash", "short_term_debt"))
        t1 = w.step("Cash cover term", f"clip(100 × (1 − {fmt(cover, 4)}))", results["cashTerm"])
        ref, w1, w2 = P("liquidity.current_ratio_ref"), P("liquidity.w_cash"), P("liquidity.w_current")
        t2 = w.step("Current ratio term", f"clip(100 × (1 − {fmt(v['current_ratio'], 4)} ÷ {fmt(ref)}))", results["currentTerm"],
                    inputs=var("current_ratio"))
        t1, t2 = R("liquidity.w_cash", t1), R("liquidity.w_current", t2)
        w.step("Liquidity risk", f"clip({fmt(w1)} × {fmt(t1)} + {fmt(w2)} × {fmt(t2)})", cap(raw))
        return raw

    category("Liquidity", f"{fmt(P('liquidity.w_cash'))}*clip(100*(1-cash/short_term_debt)) + {fmt(P('liquidity.w_current'))}*clip(100*(1-current_ratio/{fmt(P('liquidity.current_ratio_ref'))}))", liquidity)
    category("Ownership", f"{fmt(P('ownership.w_share'))}*owner_share + {fmt(P('ownership.w_complexity'))}*ownership_complexity", weighted(
        "Ownership risk", [(P("ownership.w_share"), "owner share", R("ownership.w_share", v["owner_share"])), (P("ownership.w_complexity"), "ownership complexity", R("ownership.w_complexity", v["ownership_complexity"]))],
        ("owner_share", "ownership_complexity")))

    def supplier(w: Workout, raw: float) -> float:
        months, w1, w2 = P("supplier.replacement_months"), P("supplier.w_share"), P("supplier.w_replacement")
        term = w.step("Replacement time term", f"clip({fmt(v['replacement_months'])} months ÷ {fmt(months)} × 100)", results["replacement"],
                      inputs=var("replacement_months"))
        share, term = R("supplier.w_share", v["supplier_share"]), R("supplier.w_replacement", term)
        w.step("Supplier risk", f"clip({fmt(w1)} × supplier share {fmt(share)} + {fmt(w2)} × {fmt(term)})", cap(raw), inputs=var("supplier_share"))
        return raw

    category("Supplier", f"{fmt(P('supplier.w_share'))}*supplier_share + {fmt(P('supplier.w_replacement'))}*clip(100*replacement_months/{fmt(P('supplier.replacement_months'))})", supplier)
    category("Customer", f"{fmt(P('customer.w_revenue'))}*customer_revenue_share + {fmt(P('customer.w_overdue'))}*overdue_receivables_share", weighted(
        "Customer risk", [(P("customer.w_revenue"), "customer revenue share", R("customer.w_revenue", v["customer_revenue_share"])),
                          (P("customer.w_overdue"), "overdue receivables share", R("customer.w_overdue", v["overdue_receivables_share"]))],
                          ("customer_revenue_share", "overdue_receivables_share")))

    def funding(w: Workout, raw: float) -> float:
        share = w.step("Short-term debt / debt", f"{fmt(v['short_term_debt'])} ÷ {fmt(debt)}", results["shortShare"], 4, inputs=var("short_term_debt", "debt"))
        t1 = w.step("Short-term debt term", f"clip(100 × {fmt(share, 4)})", results["shortTerm"])
        cover = w.step("Cash / short-term debt", f"{fmt(cash)} ÷ {fmt(v['short_term_debt'])}", results["cashCover"], 4,
                       inputs=var("cash", "short_term_debt"))
        t2 = w.step("Cash cover term", f"clip(100 × (1 − {fmt(cover, 4)}))", results["cashTerm"])
        w1, w2 = P("funding.w_short_term"), P("funding.w_cash")
        t1, t2 = R("funding.w_short_term", t1), R("funding.w_cash", t2)
        w.step("Funding risk", f"clip({fmt(w1)} × {fmt(t1)} + {fmt(w2)} × {fmt(t2)})", cap(raw))
        return raw

    category("Funding", f"{fmt(P('funding.w_short_term'))}*clip(100*short_term_debt/debt) + {fmt(P('funding.w_cash'))}*clip(100*(1-cash/short_term_debt))", funding)

    def legal(w: Workout, raw: float) -> float:
        share = w.step("Legal claims / revenue", f"{fmt(v['legal_claims'])} ÷ {fmt(revenue)}", results["claimsShare"], 4, inputs=var("legal_claims", "revenue"))
        term = w.step("Claims term", f"clip(100 × {fmt(share, 4)})", results["claimsTerm"])
        w1, w2 = P("legal.w_claims"), P("legal.w_cases")
        term, cases = R("legal.w_claims", term), R("legal.w_cases", v["open_case_index"])
        w.step("Legal risk", f"clip({fmt(w1)} × {fmt(term)} + {fmt(w2)} × open case index {fmt(cases)})", cap(raw), inputs=var("open_case_index"))
        return raw

    category("Legal", f"{fmt(P('legal.w_claims'))}*clip(100*claims/revenue) + {fmt(P('legal.w_cases'))}*open_case_index", legal)

    def collateral(w: Workout, raw: float) -> float:
        cover = w.step("Eligible collateral / EAD", f"{fmt(v['collateral'])} ÷ {fmt(ead)}", results["collateralShare"], 4, inputs=var("collateral", "ead"))
        term = w.step("Uncovered term", f"clip(100 × (1 − {fmt(cover, 4)}))", results["uncovered"])
        haircut = w.step("Haircut term", f"100 × {fmt(v['collateral_haircut'], 4)}", results["haircut"], inputs=var("collateral_haircut"))
        w1, w2 = P("collateral.w_uncovered"), P("collateral.w_haircut")
        term = R("collateral.w_uncovered", term)
        haircut = R("collateral.w_haircut", haircut)
        w.step("Collateral risk", f"clip({fmt(w1)} × {fmt(term)} + {fmt(w2)} × {fmt(haircut)})", cap(raw))
        return raw

    category("Collateral", f"{fmt(P('collateral.w_uncovered'))}*clip(100*(1-eligible_collateral/EAD)) + {fmt(P('collateral.w_haircut'))}*100*haircut", collateral)
    return formulas


def score_categories(values: dict[str, float]) -> dict[str, dict]:
    """All inputs are source facts or explicit synthetic assumptions, never card scores."""
    with use_context(build_context(values)):
        scored = _workout_formulas(values)
    scores = {category: cap(raw) for category, (_, _, raw) in scored.items()}
    bands = _card_bands()
    levels = {category: lookup_band(score, bands) for category, score in scores.items()}
    return {category: {"score": scores[category], "level": levels[category], "formula": formula, "workout": workout.steps,
                       "model_version": MODEL_VERSION, "provenance": "DEMO"}
            for category, (formula, workout, _) in scored.items()}


def path_risk_score(record: dict) -> float | None:
    """Exposure-weighted mean risk of the counterparty → Level 1 → Level 2 contagion paths.

    A path scores the mean of its two edge risk scores; records stored before paths carried a score
    take it from the matching relationships. None when the record has no scored paths.
    """
    relations = {row["relationshipId"]: row for row in record.get("relationships") or []}
    center = (record.get("company") or {}).get("id")
    first = {(row["entityA"] if row["entityB"] == center else row["entityB"]): row
             for row in relations.values() if row.get("level") == "LEVEL_1"}
    scored = []
    for path in record.get("contagion_paths") or []:
        edges = (first.get(path["hops"][1]["entityId"]), relations.get(path["id"]))
        score = path.get("riskScore")
        if score is None and all(edges):
            score = (edges[0]["riskScore"] + edges[1]["riskScore"]) / 2
        if score is not None:
            scored.append((score, path["exposure"]["amount"]))
    weight = sum(amount for _, amount in scored)
    return round(sum(score * amount for score, amount in scored) / weight, 2) if weight else None


def estimate_recovery(ead: float, collateral_market_value: float, haircut: float, lgd: float) -> dict:
    recovery = run_model("exposure", operation="recovery", ead=ead, market_value=collateral_market_value,
                         haircut=haircut, lgd=lgd)
    eligible = rule_value("rule.eligible_collateral", recovery["eligible_collateral"], 0, None, market_value=collateral_market_value, haircut=haircut)
    recovered = rule_value("rule.recovery", recovery["estimated_recovery"], 0, None, ead=ead, eligible_collateral=eligible, lgd=lgd)
    recovery = {**recovery, "eligible_collateral": eligible, "estimated_recovery": recovered}
    return {**{key: round(value, 2) for key, value in recovery.items()},
            "formula": custom_expression("rule.recovery") or "min(EAD, collateral_market_value*(1-haircut) + max(0,EAD-eligible_collateral)*(1-LGD))",
            "model_version": MODEL_VERSION}


def category_components(categories: dict) -> dict:
    groups = {name: [categories[key]["score"] for key in keys] for name, keys in COMPONENT_CATEGORIES.items()}
    components = run_model("risk-scoring", operation="components", groups=groups)
    components = {key: rule_value(f"rule.{key}", value, 0, 100, **{name.lower(): categories[name]["score"] for name in COMPONENT_CATEGORIES[key]})
                  for key, value in components.items()}
    return {key: round(value, 2) for key, value in components.items()}


def systemic_importance(categories: dict) -> float:
    exposure, sector, operational = (categories[name]["score"] for name in ("Exposure", "Sector", "Operational"))
    return rule_value("rule.systemic", run_model("risk-scoring", operation="systemic-importance", exposure=exposure, sector=sector, operational=operational),
                      0, 100, exposure=exposure, sector=sector, operational=operational)


def net_exposure(ead: float, collateral: float) -> float:
    return rule_value("rule.net_exposure", run_model("exposure", operation="net", ead=ead, collateral=collateral), 0, None, ead=ead, collateral=collateral)


def calculate_all_scores(metrics: dict[str, float], relationship=None, connected_ead: float = 0) -> dict:
    """Single calculation entry point for all 15 cards, recovery, and overall risk.

    The 15 category formulas are illustrative. Overall and network scoring use
    the published connected-counterparty methodology functions.
    """
    from app.models import ScoreInputs
    from app.scoring.engine import calculate_counterparty, final_risk

    ead = metrics["ead"]
    haircut = metrics["collateral_haircut"]
    market_value = metrics["collateral_market_value"]
    lgd = metrics["lgd"]
    if ead <= 0 or market_value < 0 or not 0 <= haircut <= 1 or not 0 <= lgd <= 1:
        raise ValueError("EAD, collateral market value, haircut, or LGD is invalid")
    recovery = estimate_recovery(ead, market_value, haircut, lgd)
    prepared = {**metrics, "collateral": recovery["eligible_collateral"],
                "estimated_recovery": recovery["estimated_recovery"]}
    categories = score_categories(prepared)
    components = category_components(categories)
    standalone, concentration, event = (components[key] for key in COMPONENT_CATEGORIES)
    connected_stress = {}
    if relationship is not None:
        connected_stress[relationship.target_entity_id] = (
            prepared["sector_stress_index"], prepared["incident_rate"], prepared["critical_dependency"])
    inputs = ScoreInputs(provenance="DEMO", standalone=standalone, concentration=concentration,
                         event=event, connected_stress=connected_stress,
                         no_connections_verified=relationship is None, applicable_limit=prepared["limit"])
    with use_context(build_context(prepared, categories, standalone=standalone, concentration=concentration, event=event)):
        if relationship is None:
            add_context(network=0.0)
            overall = final_risk(standalone, 0, concentration, event)
            network = 0.0
        else:
            calculated = calculate_counterparty(inputs, [relationship], {relationship.target_entity_id: connected_ead})
            overall = calculated["final_risk"]
            network = calculated["network_risk_score"]
    return {"metrics": prepared, "category_scores": categories, "risk_inputs": inputs,
            "overall_risk": overall, "network_risk_score": network,
            "recovery": recovery, "net_exposure": round(net_exposure(ead, recovery["eligible_collateral"]), 2)}


def make_risk_cards(category_scores: dict[str, dict], as_of: str) -> list[dict]:
    return [{"id": f"RSK-{category.upper()}", "category": category, "label": f"{category} Risk",
             "score": {"score": result["score"], "level": result["level"], "trend": "FLAT",
                       "provenance": "DEMO", "asOf": as_of},
             "materiality": round(result["score"] / 100, 2),
             "reasons": [result["formula"]],
             "workout": result.get("workout", []),
             "potentialImpact": result["level"], "sourceIds": [],
             "summary": ""}
            for category, result in category_scores.items()]


def attach_workouts(record: dict) -> dict:
    """Add workouts to stored risk cards, recomputed from the stored metrics.

    Records saved before workouts existed only hold the formula text. A workout is
    attached only when recomputing reproduces the stored score exactly.
    """
    try:
        fresh = score_categories(record["metrics"])
    except (KeyError, TypeError):
        return record
    for card in record.get("risks") or []:
        result = fresh.get(card.get("category"))
        if result and result["score"] == (card.get("score") or {}).get("score"):
            card["workout"] = result["workout"]
    return record


def overall_workout(summary: dict, category_scores: dict, names: dict[str, str],
                    metrics: dict | None = None) -> list[dict[str, str]]:
    """Workout for the final risk score returned by calculate_counterparty."""
    if metrics:
        try:  # stored sections may predate workouts; recompute from metrics when scores still match
            fresh = score_categories(metrics)
            category_scores = {name: (fresh[name] if name in fresh and fresh[name]["score"] == (row or {}).get("score") else row)
                               for name, row in category_scores.items()}
        except (KeyError, TypeError):
            pass
    final = summary["final_risk"]
    inputs, weights = final["inputs"], final["weights"]
    w = Workout()

    def component(key: str, label: str) -> None:
        keys = COMPONENT_CATEGORIES[key]
        scores = [(category_scores.get(name) or {}).get("score") for name in keys]
        if None not in scores and round(sum(scores) / len(keys), 2) == inputs[key]:
            w.step(label, "(" + " + ".join(f"{name} {fmt(score)}" for name, score in zip(keys, scores)) + f") ÷ {len(keys)}", inputs[key])
            # Drill-down: each category's own formula and workout, expandable in the card.
            w.steps[-1]["children"] = [
                {"label": f"{name} risk", "work": category_scores[name]["formula"], "result": fmt(score),
                 "children": category_scores[name].get("workout") or []}
                for name, score in zip(keys, scores)]
        else:
            w.step(label, "supplied input", inputs[key])

    component("standalone", "Standalone risk")
    contributions = summary.get("contributions") or []
    for row in contributions:
        w.step(f"Contribution from {names.get(row['entity_id'], row['entity_id'])}",
               f"relationship score {fmt(row['relationship_score'])} × stress {fmt(row['stress_score'])} ÷ 100"
               f" × direction {fmt(row['direction_factor'])} × confidence {fmt(row['confidence_score'])} ÷ 100"
               f" × exposure factor {fmt(row['exposure_factor'])}", row["contribution"], 4)
    if contributions:
        product = " × ".join(f"(1 − {fmt(row['contribution'], 4)} ÷ 100)" for row in contributions)
        w.step("Network risk", f"100 × (1 − {product})", inputs["network"], 4)
    else:
        w.step("Network risk", "no scored relationships", inputs["network"], 4)
    component("concentration", "Concentration risk")
    component("event", "Event risk")
    keys = ("standalone", "network", "concentration", "event")
    w.step("Overall risk", " + ".join(f"{fmt(weights[key])} × {fmt(inputs[key], 4 if key == 'network' else 2)}" for key in keys),
           final["score"])
    return w.steps


def make_risk_drivers(category_scores: dict[str, dict]) -> list[dict]:
    return [{"id": f"DRV-{category.upper()}", "title": f"{category} risk input",
             "riskCategory": category, "severity": category_scores[category]["level"],
             "explanation": f"Illustrative score {category_scores[category]['score']} from {category_scores[category]['formula']}.",
             "impact": "",
             "sourceIds": []}
            for category in sorted(category_scores, key=lambda key: category_scores[key]["score"], reverse=True)[:4]]


def assess_demo_profile(profile: dict) -> dict:
    """Calculate legacy demo cards from supplied demo facts and labeled assumptions."""
    ead = profile["ead"]
    debt = profile["debt"]
    ebitda = profile["ebitda"]
    assets = profile["assets"]
    cash = profile["cash"]
    collateral = profile["collateral"]
    haircut = profile.get("collateral_haircut", .25)
    pd = profile.get("pd", .04)
    lgd = profile.get("lgd", .45)
    assumptions = run_model("synthetic-inputs", operation="demo-profile", profile=profile, haircut=haircut)
    collateral_market = assumptions.pop("collateral_market_value")
    assumptions["covenant_headroom"] = cap(assumptions.pop("covenant_headroom_percent")) / 100
    recovery = estimate_recovery(ead, collateral_market, haircut, lgd)
    country_index = {"India": 38, "Singapore": 18, "United Kingdom": 24, "United Arab Emirates": 33}
    sector_index = {"Infrastructure & Construction": 62, "Energy & Utilities": 43,
                    "Transport & Logistics": 52, "Healthcare": 28, "Manufacturing": 47,
                    "Consumer Staples": 31, "Wholesale Trade": 55}
    values = {"ead": ead, "revenue": profile["revenue"], "assets": assets, "debt": debt,
              "cash": cash, "ebitda": ebitda, "collateral": collateral,
              "estimated_recovery": recovery["estimated_recovery"], "pd": pd, **assumptions,
              "connected_exposure": profile["connected_exposure"],
              "dependency_score": profile["dependency_score"],
              "country_risk_index": country_index.get(profile["country"], 50),
              "sector_stress_index": sector_index.get(profile["sector"], 50),
              "critical_dependency": profile["dependency_score"],
              "current_ratio": 1.3, "owner_share": profile["owner_share"],
              "supplier_share": profile["supplier_share"], "replacement_months": 6,
              "customer_revenue_share": profile["customer_share"], "overdue_receivables_share": 20,
              "legal_claims": 0,
              "collateral_haircut": haircut}
    scored = score_categories(values)
    values["collateral_market_value"] = collateral_market
    return {"risks": make_risk_cards(scored, profile["as_of"]), "risk_drivers": make_risk_drivers(scored),
            "category_scores": scored, "metrics": values, "recovery": recovery,
            "estimated_recovery": recovery["estimated_recovery"],
            "net_exposure": round(net_exposure(ead, collateral), 2),
            "recovery_pct": round(run_model("exposure", operation="recovery-percent", ead=ead,
                                            recovery=recovery["estimated_recovery"])),
            "assumptions": {"pd": pd, "lgd": lgd, "collateral_haircut": haircut,
                            "approved_limit": values["limit"], "short_term_debt_share": .35,
                            "current_ratio": 1.3},
            "model_version": MODEL_VERSION, "provenance": "DEMO"}
