"""Editable formula parameters.

Every weight, divisor and threshold the application uses is listed here with its
default. Analyst edits are stored as overrides and applied on top of the
published defaults, so the approved methodology file itself is never modified.
"""
from __future__ import annotations

import ast
import contextlib
import contextvars
import hashlib
from datetime import datetime, timezone
import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path

from app.configuration.decision_models import model_json, model_revision, run_model

ROOT = Path(__file__).parent
_BASE = ROOT / "methodology_v1.json"

# Methodology weight groups: sum-to-one groups stored in methodology_v1.json.
_WEIGHT_GROUPS = {"final": "final_weights", "stress": "stress_weights", "confidence": "confidence_weights",
                  "connectivity": "connectivity_weights", "contagion": "contagion_weights",
                  "committee": "committee_weights", "scenario": "scenario_severity_weights"}

# (key, default, min, max, sum-group). Categories and indicators are product assumptions.
_LOCAL = [
    ("credit.w_leverage", .45, 0, 1, "credit"), ("credit.w_cover", .35, 0, 1, "credit"), ("credit.w_covenant", .20, 0, 1, "credit"),
    ("credit.leverage_cap", 8, .01, 100, None), ("credit.cover_floor", 4, .01, 100, None), ("credit.covenant_ref", .30, .01, 1, None),
    ("default.pd_cap", .20, .001, 1, None),
    ("contagion_cat.w_connected", .50, 0, 1, "contagion_cat"), ("contagion_cat.w_dependency", .25, 0, 1, "contagion_cat"),
    ("contagion_cat.w_path", .25, 0, 1, "contagion_cat"),
    ("operational.w_incident", .60, 0, 1, "operational"), ("operational.w_critical", .40, 0, 1, "operational"),
    ("liquidity.w_cash", .60, 0, 1, "liquidity"), ("liquidity.w_current", .40, 0, 1, "liquidity"),
    ("liquidity.current_ratio_ref", 2, .01, 20, None),
    ("ownership.w_share", .70, 0, 1, "ownership"), ("ownership.w_complexity", .30, 0, 1, "ownership"),
    ("supplier.w_share", .65, 0, 1, "supplier"), ("supplier.w_replacement", .35, 0, 1, "supplier"),
    ("supplier.replacement_months", 12, 1, 120, None),
    ("customer.w_revenue", .65, 0, 1, "customer"), ("customer.w_overdue", .35, 0, 1, "customer"),
    ("funding.w_short_term", .70, 0, 1, "funding"), ("funding.w_cash", .30, 0, 1, "funding"),
    ("legal.w_claims", .70, 0, 1, "legal"), ("legal.w_cases", .30, 0, 1, "legal"),
    ("collateral.w_uncovered", .70, 0, 1, "collateral"), ("collateral.w_haircut", .30, 0, 1, "collateral"),
    ("band.rel.moderate", 20, 0, 100, None), ("band.rel.material", 40, 0, 100, None),
    ("band.rel.strong", 60, 0, 100, None), ("band.rel.critical", 80, 0, 100, None),
    ("band.final.moderate", 20, 0, 100, None), ("band.final.elevated", 40, 0, 100, None),
    ("band.final.high", 60, 0, 100, None), ("band.final.critical", 80, 0, 100, None),
    ("band.conf.medium", 50, 0, 100, None), ("band.conf.high", 75, 0, 100, None), ("band.conf.very_high", 90, 0, 100, None),
    ("band.level.moderate", 20, 0, 100, None), ("band.level.high", 60, 0, 100, None), ("band.level.critical", 80, 0, 100, None),
    ("band.committee.periodic", 20, 0, 100, None), ("band.committee.enhanced", 40, 0, 100, None),
    ("band.committee.credit_review", 60, 0, 100, None), ("band.committee.escalation", 80, 0, 100, None),
    ("exposure.floor.t1", 10, 0, 1000, None), ("exposure.floor.t2", 25, 0, 1000, None),
    ("exposure.floor.t3", 50, 0, 1000, None), ("exposure.floor.t4", 75, 0, 1000, None),
    ("exposure.factor.t0", .75, 0, 5, None), ("exposure.factor.t1", .9, 0, 5, None), ("exposure.factor.t2", 1.0, 0, 5, None),
    ("exposure.factor.t3", 1.1, 0, 5, None), ("exposure.factor.t4", 1.25, 0, 5, None),
    ("indicator.leverage", 5.5, 0, 100, None), ("indicator.covenant", 10, 0, 100, None),
    ("indicator.utilization", 90, 0, 500, None), ("indicator.supplier", 30, 0, 100, None),
    ("indicator.customer", 40, 0, 100, None), ("indicator.country", 40, 0, 100, None),
    ("indicator.sector", 60, 0, 100, None), ("indicator.watch_buffer", .20, 0, 1, None),
]


# Generation rules for the manufactured counterparty variables:
# variable -> (basis, Low, Moderate, Critical, max). Basis is what the value is multiplied by.
_GEN_PROFILE = {
    "debt": ("total liabilities", .15, .55, .9, 1), "cash": ("total assets", .25, .08, .005, 1),
    "ebitda": ("revenue", .35, .08, .025, 1), "pd": ("", .005, .08, .19, 1), "lgd": ("", .2, .45, .8, 1),
    "short_term_debt": ("total liabilities (Low, Critical) or total debt (Moderate)", .015, .4, .765, 1),
    "interest_cover": ("", 8, 2.5, .2, 100), "covenant_headroom": ("", .6, .15, 0, 1),
    "current_ratio": ("", 3.5, 1.5, .4, 100), "limit": ("EAD", 6, 1.8, 1.02, 100),
    "incident_rate": ("", 3, 35, 98, 100), "critical_dependency": ("", 5, 40, 98, 100),
    "owner_share": ("", 8, 35, 90, 100), "ownership_complexity": ("", 5, 35, 95, 100),
    "supplier_share": ("", 5, 35, 95, 100), "replacement_months": ("", .5, 5, 18, 120),
    "customer_revenue_share": ("", 5, 35, 95, 100), "overdue_receivables_share": ("", 2, 30, 95, 100),
    "legal_claims": ("revenue", 0, .08, .4, 10), "open_case_index": ("", 0, 30, 95, 100),
    "country_risk_index": ("", 10, 35, 85, 100), "sector_stress_index": ("", 10, 40, 90, 100),
    "collateral_market_value": ("EAD", 1.4, .75, .05, 10), "collateral_haircut": ("", .05, .2, .6, 1),
    "connected_exposure": ("EAD", .02, .4, .98, 10), "dependency_score": ("", 5, 40, 98, 100),
}
# Random ranges: key -> (min, max, upper bound)
_GEN_RANGE = {"revenue": (150, 15000, 1e7), "assets": (.8, 2.4, 100), "liabilities": (.3, .8, 1),
              "debt_sizing": (.35, .8, 1), "ead": (10, 1500, 1e7)}
_GEN_RULES = {
    "revenue": "Annual revenue = random between {gen.revenue.min} and {gen.revenue.max}",
    "assets": "Total assets = revenue × random between {gen.assets.min} and {gen.assets.max}",
    "liabilities": "Total liabilities = total assets × random between {gen.liabilities.min} and {gen.liabilities.max}",
    "ead": "EAD = random between {gen.ead.min} and {gen.ead.max}, capped at sizing debt (liabilities × random {gen.debt_sizing.min} to {gen.debt_sizing.max})",
    "ebitda": "EBITDA = revenue × {gen.ebitda.low} (Low), {gen.ebitda.moderate} (Moderate), {gen.ebitda.critical} (Critical); Moderate is at least total debt ÷ {gen.ebitda.leverage_floor}",
    "collateral": "Eligible collateral = collateral market value × (1 − haircut)",
    "estimated_recovery": "min(EAD, eligible collateral + max(0, EAD − eligible collateral) × (1 − LGD))",
    "applicable_limit": "Same as the approved credit limit",
}


@lru_cache
def _base() -> dict:
    return json.loads(_BASE.read_text(encoding="utf-8"))


@lru_cache
def definitions() -> dict[str, dict]:
    base, defs = _base(), {}

    def add(key: str, default: float, low: float, high: float, group: str | None = None, label: str | None = None) -> None:
        label = label or key.split(".", 1)[1].replace("_", " ")
        if not label.startswith("w ") and key.split(".", 1)[1].startswith("w_"):
            label = key.split(".", 1)[1][2:].replace("_", " ") + " weight"
        elif label.startswith("w "):
            label = label[2:] + " weight"
        if group and not label.endswith(" weight"):
            label += " weight"
        defs[key] = {"key": key, "label": label[0].upper() + label[1:], "default": default,
                     "min": low, "max": high, "group": group}

    for group, source in _WEIGHT_GROUPS.items():
        for name, value in base[source].items():
            add(f"{group}.{name}", value, 0, 1, group)
    ew = base["early_warning"]
    for name, value in zip(("low", "medium", "high"), ew["turnover_decline_thresholds"]):
        add(f"turnover.{name}", value, 0, 100)
    for name, value in ew["sector_stress_weights"].items():
        add(f"sector.{name}", value, 0, 1, "sector")
    for name, value in zip(("low", "medium", "high"), ew["sector_stress_thresholds"]):
        add(f"sector_thr.{name}", value, 0, 100)
    for name, value in base["direction_factors"].items():
        add(f"direction.{name}", value, 0, 2)
    for entry in _LOCAL:
        add(*entry)
    for item in base["relationships"]:
        for index, parameter in enumerate(item["parameters"]):
            add(f"rel.{item['code']}.{index}", parameter["weight"], 0, 1, f"rel.{item['code']}",
                f"{item['code']} {parameter['name']} weight")
    for item in base["relationships"]:
        for index, parameter in enumerate(item["parameters"]):
            for kind, field in (("formula", "formula_text"), ("rating", "rating_thresholds_text")):
                defs[f"text.{kind}.{item['code']}.{index}"] = {
                    "key": f"text.{kind}.{item['code']}.{index}", "kind": "text", "default": parameter[field],
                    "label": f"{item['code']} {parameter['name']} {'formula' if kind == 'formula' else 'rating scale'}", "group": None}
    from app.manufacture_data.synthetic_model import VARIABLES
    for name, (basis, *levels, upper) in _GEN_PROFILE.items():
        for profile, value in zip(("low", "moderate", "critical"), levels):
            add(f"gen.{name}.{profile}", value, 0, upper, None, f"{VARIABLES.get(name, name)}, {profile} risk profile")
    for name, (low, high, upper) in _GEN_RANGE.items():
        add(f"gen.{name}.min", low, 0, upper, None, f"{VARIABLES.get(name, name)} range minimum")
        add(f"gen.{name}.max", high, 0, upper, None, f"{VARIABLES.get(name, name)} range maximum")
    add("gen.ebitda.leverage_floor", 3.5, .1, 100, None, "EBITDA floor for Moderate profile (debt ÷ this)")
    for key, item in list(defs.items()):
        if _is_slot(item):
            defs[f"src.{key}"] = {"key": f"src.{key}", "kind": "source", "default": "default",
                                  "label": f"Source for {item['label']}", "group": None}
    for key, (name, _terms) in _EXPRESSIONS.items():
        defs[f"expr.{key}"] = {"key": f"expr.{key}", "kind": "expression", "default": "", "label": f"{name} formula", "group": None}
        defs[f"mode.{key}"] = {"key": f"mode.{key}", "kind": "mode", "default": "custom", "label": f"{name} expression in use", "group": None}
    for name, label in VARIABLES.items():
        defs[f"text.var.{name}"] = {"key": f"text.var.{name}", "kind": "text", "default": label, "label": name, "group": None}
    return defs


# Weighted formulas the user can rewrite: id -> (formula name, the terms it combines, named as in the formula).
_EXPRESSIONS = {
    "final": ("Overall risk score", ("standalone", "network", "concentration", "event")),
    "stress": ("Connected stress", ("financial_liquidity", "credit_market", "operational_legal_reputation")),
    "confidence": ("Confidence", ("source_quality", "data_freshness", "verification_status")),
    "connectivity": ("Connectivity score", ("direct", "indirect", "diversity")),
    "contagion": ("Contagion score", ("exposure_concentration", "connectivity", "connected_stress")),
    "committee": ("Committee score", ("final", "contagion", "concentration", "event")),
    "sector": ("Sector stress score", ("industry_default_rate", "rating_downgrades", "market_indicators")),
    # Not a weighted sum: the terms are aggregates of every dependency's contribution (see network_score).
    "network": ("Network risk", ("survival", "strongest", "total", "count")),
    # Survival is the product of (1 - contribution / 100) over every dependency; its expression can combine that product with the other aggregates.
    "survival": ("Survival", ("product", "strongest", "total", "count")),
    # One dependency's contribution to the network score; confidence_factor is the confidence score divided by 100.
    "relationship_contribution": ("Relationship contribution", ("relationship_score", "connected_stress", "direction_factor", "confidence_factor", "exposure_factor")),
}
_SURVIVAL_DEFAULT = "product"
_CONTRIBUTION_DEFAULT = "clip(relationship_score * connected_stress / 100 * direction_factor * confidence_factor * exposure_factor)"
_NETWORK_DEFAULT = "100 * (1 - survival)"
# Fixed rules the user can rewrite: id -> (rule name, the inputs it combines, built-in expression). Each rule is calculated at one place
# in the code, which uses its own expression through rule_value when one is saved.
_RULES = {
    "rule.normalise": ("Normalise rating", ("rating",), "(rating - 1) / 4 * 100"),
    "rule.utilisation": ("Utilisation", ("outstanding", "limit"), "outstanding / limit * 100"),
    "rule.eligible_collateral": ("Eligible collateral", ("market_value", "haircut"), "market_value * (1 - haircut)"),
    "rule.recovery": ("Estimated recovery", ("ead", "eligible_collateral", "lgd"), "min(ead, eligible_collateral + max(0, ead - eligible_collateral) * (1 - lgd))"),
    "rule.net_exposure": ("Net exposure", ("ead", "collateral"), "max(0, ead - collateral)"),
    "rule.systemic": ("Systemic importance", ("exposure", "sector", "operational"), "0.5 * exposure + 0.3 * sector + 0.2 * operational"),
    "rule.standalone": ("Standalone component", ("credit", "default", "liquidity"), "(credit + default + liquidity) / 3"),
    "rule.concentration": ("Concentration component", ("exposure", "supplier", "customer"), "(exposure + supplier + customer) / 3"),
    "rule.event": ("Event component", ("operational", "legal"), "(operational + legal) / 2"),
}
_EXPRESSIONS.update({group: (name, terms) for group, (name, terms, _default) in _RULES.items()})
_NETWORK_DETAILS = ("Expression over the relationship contributions: survival is the product of (1 − contribution ÷ 100) across dependencies, "
                    "strongest the largest contribution, total their sum and count how many there are. The result is limited to 0–100.")


# Category score formulas written over the counterparty's variables; ratio(a, b) is 0 when b is not positive.
_CATEGORY_DEFAULTS = {
    "Credit": "{credit.w_leverage} * clip(100 * ratio(max(0, debt - cash), ebitda) / {credit.leverage_cap}) + {credit.w_cover} * clip(100 * (1 - interest_cover / {credit.cover_floor})) + {credit.w_covenant} * clip(100 * (1 - covenant_headroom / {credit.covenant_ref}))",
    "Default": "pd / {default.pd_cap} * 100",
    "Exposure": "ratio(ead, limit) * 100",
    "Contagion": "{contagion_cat.w_connected} * clip(100 * ratio(connected_exposure, ead)) + {contagion_cat.w_dependency} * dependency_score + {contagion_cat.w_path} * path_risk_score",
    "Recovery": "100 * (1 - ratio(estimated_recovery, ead))",
    "Country": "country_risk_index",
    "Sector": "sector_stress_index",
    "Operational": "{operational.w_incident} * incident_rate + {operational.w_critical} * critical_dependency",
    "Liquidity": "{liquidity.w_cash} * clip(100 * (1 - ratio(cash, short_term_debt))) + {liquidity.w_current} * clip(100 * (1 - current_ratio / {liquidity.current_ratio_ref}))",
    "Ownership": "{ownership.w_share} * owner_share + {ownership.w_complexity} * ownership_complexity",
    "Supplier": "{supplier.w_share} * supplier_share + {supplier.w_replacement} * clip(100 * replacement_months / {supplier.replacement_months})",
    "Customer": "{customer.w_revenue} * customer_revenue_share + {customer.w_overdue} * overdue_receivables_share",
    "Funding": "{funding.w_short_term} * clip(100 * ratio(short_term_debt, debt)) + {funding.w_cash} * clip(100 * (1 - ratio(cash, short_term_debt)))",
    "Legal": "{legal.w_claims} * clip(100 * ratio(legal_claims, revenue)) + {legal.w_cases} * open_case_index",
    "Collateral": "{collateral.w_uncovered} * clip(100 * (1 - ratio(collateral, ead))) + {collateral.w_haircut} * 100 * collateral_haircut",
}
_EXPRESSIONS.update({f"cat.{name.lower()}": (name, ()) for name in _CATEGORY_DEFAULTS})


def _is_slot(item: dict) -> bool:
    """Weighted terms whose input can be swapped for another variable or formula result."""
    group = item.get("group")
    return bool(group) and not group.startswith("rel.") and group != "scenario" and item.get("kind") is None


_SCORE_VARIABLES = {"incident_rate", "critical_dependency", "owner_share", "ownership_complexity", "supplier_share",
                    "customer_revenue_share", "overdue_receivables_share", "open_case_index", "country_risk_index",
                    "sector_stress_index", "dependency_score", "path_risk_score"}
_COMPONENTS = {"standalone": "Standalone risk", "concentration": "Concentration risk", "event": "Event risk",
               "network": "Network risk", "final": "Overall risk"}


@lru_cache
def sources() -> list[dict]:
    """Everything a weighted term can be pointed at."""
    from app.manufacture_data.synthetic_model import CATEGORIES, VARIABLES
    rows = [{"id": f"cat:{name}", "label": f"{name} risk score", "group": "Formula results", "scale": "0–100"}
            for name in CATEGORIES]
    rows += [{"id": f"comp:{key}", "label": label, "group": "Formula results", "scale": "0–100"}
             for key, label in _COMPONENTS.items()]
    rows += [{"id": f"var:{key}", "label": label, "group": "Variables",
              "scale": "0–100" if key in _SCORE_VARIABLES else "raw value, limited to 0–100"}
             for key, label in VARIABLES.items()]
    return rows


_context: contextvars.ContextVar = contextvars.ContextVar("formula_context", default=None)


@contextlib.contextmanager
def use_context(data: dict):
    """Values of the counterparty being scored, keyed like the ids in `sources()`."""
    token = _context.set(dict(data))
    try:
        yield
    finally:
        _context.reset(token)


def add_context(**items: float) -> None:
    current = _context.get()
    if current is not None:
        current.update({f"comp:{key}": value for key, value in items.items()})


def resolve(key: str, default: float) -> float:
    """The term's value: the default, or the chosen source when one is set and available."""
    chosen = values().get(f"src.{key}", "default")
    current = _context.get()
    if chosen == "default" or not current or chosen not in current:
        return default
    return max(0.0, min(100.0, float(current[chosen])))


def replaced_terms(prefix: str) -> list[tuple[str, str]]:
    """(term label, chosen source label) for each swapped term under a key prefix."""
    names = {row["id"]: row["label"] for row in sources()}
    current, defs = values(), definitions()
    return [(defs[key]["label"].removesuffix(" weight"), names.get(current[f"src.{key}"], current[f"src.{key}"]))
            for key in defs if key.startswith(prefix) and f"src.{key}" in defs and current[f"src.{key}"] != "default"]


# --- Custom expressions -----------------------------------------------------

_FUNCTION_ARITY = {"sqrt": (1, 1), "abs": (1, 1), "min": (2, None), "max": (2, None), "square": (1, 1),
                   "clip": (1, 3), "ratio": (2, 2), "log": (1, 2), "exp": (1, 1), "pow": (2, 2)}
_BINARY = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod)


def expression_names() -> list[dict]:
    """Names usable inside an expression, with the id each one reads from the scoring context."""
    names = []
    for row in sources():
        kind, key = row["id"].split(":", 1)
        if key == "final":
            continue
        names.append({"name": f"{key}_score".lower() if kind == "cat" else key.lower(), "id": row["id"], "label": row["label"], "group": row["group"]})
    names += [{"name": name, "id": f"uservar:{name}", "label": item["label"], "group": "Custom variables"} for name, item in user_variables().items()]
    return names


def local_names(group: str) -> list[dict]:
    """The terms a formula combines, usable by name inside its own expression."""
    return [{"name": term, "id": f"{group}.{term}", "label": term.replace("_", " ").capitalize() + " (input of this formula)",
             "group": "Inputs of this formula"} for term in _EXPRESSIONS[group][1]]


@lru_cache(maxsize=256)
def _compile(expression: str, group: str = "final") -> ast.Expression:
    try:
        tree = ast.parse(expression.strip().replace("^", "**"), mode="eval")
    except SyntaxError as error:
        raise ValueError("The formula is incomplete or has a syntax error") from error
    known = {item["name"] for item in expression_names()} | {item["name"] for item in local_names(group)}

    def check(node: ast.AST) -> None:
        if isinstance(node, ast.Expression):
            check(node.body)
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            check(node.left), check(node.right)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            check(node.operand)
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return
        elif isinstance(node, ast.Name):
            if node.id not in known:
                raise ValueError(f"Unknown name '{node.id}' in the formula")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTION_ARITY and not node.keywords:
            minimum, maximum = _FUNCTION_ARITY[node.func.id]
            if len(node.args) < minimum or (maximum is not None and len(node.args) > maximum):
                raise ValueError(f"Invalid number of arguments for {node.func.id}")
            for arg in node.args:
                check(arg)
        else:
            raise ValueError("Only numbers, names, + - * / ^ %, brackets and the functions sqrt, square, abs, min, max, clip, ratio, log, exp are allowed")
    check(tree)
    return tree


def _expression_data(node: ast.AST):
    if isinstance(node, ast.Expression):
        return _expression_data(node.body)
    if isinstance(node, ast.BinOp):
        return [type(node.op).__name__, _expression_data(node.left), _expression_data(node.right)]
    if isinstance(node, ast.UnaryOp):
        return [type(node.op).__name__, _expression_data(node.operand)]
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return node.id
    return [node.func.id, *(_expression_data(arg) for arg in node.args)]


def evaluate(expression: str, env: dict[str, float], group: str = "final") -> float:
    tree = _compile(expression, group)
    try:
        result = run_model("custom-expression", expression=_expression_data(tree), inputs=env)
    except (OverflowError, ValueError) as error:
        raise ValueError(f"The formula cannot be calculated: {error}") from error
    if "error" in result:
        raise ValueError(result["error"])
    return float(result["value"])


def custom_model_json(group: str) -> str:
    if group not in _EXPRESSIONS or not (expression := custom_expression(group)):
        raise KeyError(group)
    graph = json.loads(model_json("custom-expression"))
    node = next(node for node in graph["nodes"] if node["type"] == "functionNode")
    node["name"] = _EXPRESSIONS[group][0]
    data = json.dumps(_expression_data(_compile(expression, group)), allow_nan=False)
    node["content"]["source"] = node["content"]["source"].replace(
        "const savedExpression = null;", f"const savedExpression = {data};"
    )
    return json.dumps(graph, indent=2)


def check_expression(expression: str, group: str = "final") -> None:
    """Reject formulas that do not parse or cannot be calculated for sample inputs."""
    env = {item["name"]: 50.0 for item in [*expression_names(), *local_names(group)]}
    evaluate(expression, env, group)


def expression_env(inputs: dict[str, float]) -> dict[str, float]:
    """Expression names bound to the current counterparty; unavailable names are 0."""
    current = _context.get() or {}
    env = {item["name"]: float(current.get(item["id"], 0.0)) for item in expression_names()}
    env.update({name: item["value"] for name, item in user_variables().items()})
    env.update(inputs)
    return env


def saved_expression(key: str) -> str:
    """The custom expression the user has saved for a formula, whether or not it is the one in use."""
    return str(values().get(f"expr.{key}", "")).strip()


def custom_expression(key: str) -> str:
    """The custom expression in use: the saved one, unless the user chose the default expression."""
    return "" if values().get(f"mode.{key}", "custom") == "default" else saved_expression(key)


def weighted_score(group: str, terms: dict[str, float], weights: dict[str, float]) -> float:
    """Weighted sum of a formula's terms, or the user's own expression for it when one is saved."""
    inputs = {term: resolve(f"{group}.{term}", value) for term, value in terms.items()}
    custom = custom_expression(group)
    if not custom:
        return weighted_terms([(inputs[term], weights[term]) for term in inputs])
    return max(0.0, min(100.0, evaluate(custom, expression_env(inputs), group)))


def network_score(contributions: list[float], default: float) -> float:
    """Network risk: the built-in combination, or the user's own expression over the contributions when one is saved."""
    product = math.prod(1 - value / 100 for value in contributions)
    aggregates = {"strongest": max(contributions, default=0.0), "total": float(sum(contributions)), "count": float(len(contributions))}
    # Survival is itself a rule the user can rewrite; the network expression then reads the rewritten value.
    survival = rule_value("survival", product, 0, 1, product=product, **aggregates)
    custom = custom_expression("network")
    if not custom and not custom_expression("survival"):
        return default
    env = expression_env({"survival": survival, **aggregates})
    return max(0.0, min(100.0, evaluate(custom or _NETWORK_DEFAULT, env, "network")))


def rule_value(group: str, default: float, lower: float | None = None, upper: float | None = None, /, **inputs: float) -> float:
    """A fixed rule's value: the built-in result, or the user's own expression over the rule's inputs when one is saved."""
    custom = custom_expression(group)
    if not custom:
        return default
    value = evaluate(custom, expression_env({name: float(item) for name, item in inputs.items()}), group)
    return max(lower if lower is not None else value, min(upper if upper is not None else value, value))


def weighted_terms(terms: list[tuple[float, float]]) -> float:
    return run_model("risk-scoring", operation="weighted", terms=terms)


def text(key: str) -> str:
    return str(values()[key])


def _path() -> Path:
    return Path(os.getenv("FORMULA_OVERRIDES_PATH") or ROOT.parents[1] / "data" / "formula_overrides.json")


# Generated counterparty data: shown for transparency, not editable.
_READ_ONLY_PREFIXES = ("gen.", "text.var.")
_RATING_CLAUSE = re.compile(r"([1-5]):\s*(.*?)(?=\s+[1-5]:|$)")
_ASCENDING = [
    ("Turnover severity thresholds", [f"turnover.{n}" for n in ("low", "medium", "high")]),
    ("Sector stress thresholds", [f"sector_thr.{n}" for n in ("low", "medium", "high")]),
    ("Relationship bands", [f"band.rel.{n}" for n in ("moderate", "material", "strong", "critical")]),
    ("Final risk bands", [f"band.final.{n}" for n in ("moderate", "elevated", "high", "critical")]),
    ("Confidence bands", [f"band.conf.{n}" for n in ("medium", "high", "very_high")]),
    ("Card risk levels", [f"band.level.{n}" for n in ("moderate", "high", "critical")]),
    ("Committee recommendation bands", [f"band.committee.{n}" for n in ("periodic", "enhanced", "credit_review", "escalation")]),
    *[(f"{n.replace('_', ' ').capitalize()} range", [f"gen.{n}.min", f"gen.{n}.max"]) for n in _GEN_RANGE],
    ("Exposure factor tiers", [f"exposure.floor.t{i}" for i in range(1, 5)]),
]

_cache: dict = {"stamp": None, "data": {}}


def overrides() -> dict[str, float]:
    path = _path()
    try:
        stat = path.stat()
        stamp = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = None
    if stamp != _cache["stamp"] or stamp is None:
        data: dict[str, float] = {}
        if stamp is not None:
            try:
                stored = json.loads(path.read_text(encoding="utf-8"))
                defs = definitions()
                data = {key: (value if defs[key].get("kind") else float(value)) for key, value in stored.items()
                        if key in defs and isinstance(value, (str if defs[key].get("kind") else (int, float)))}
            except (OSError, ValueError, AttributeError):
                data = {}
        _cache.update(stamp=stamp, data=data)
    return dict(_cache["data"])


def values() -> dict[str, float]:
    return {**{key: item["default"] for key, item in definitions().items()}, **overrides()}


def param(key: str) -> float:
    return values()[key]


def version() -> str:
    """Fingerprint of the decision models and active parameters for cached results."""
    data = {"models": model_revision(), "parameters": values(), "variables": user_variables()}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]


def validate(candidate: dict[str, float]) -> dict[str, float]:
    defs = definitions()
    full_before = values()
    full = {**full_before, **candidate}
    for key, value in candidate.items():
        if key not in defs:
            raise ValueError(f"Unknown parameter: {key}")
        if key.startswith(_READ_ONLY_PREFIXES) and value != full_before.get(key):
            raise ValueError(f"{defs[key]['label']} is generated data and cannot be edited")
        if defs[key].get("kind") == "source":
            if value != "default" and value not in {row["id"] for row in sources()}:
                raise ValueError(f"Unknown source for {defs[key]['label']}")
            continue
        if defs[key].get("kind") == "expression":
            if not isinstance(value, str) or len(value) > 500:
                raise ValueError(f"{defs[key]['label']} must be text of up to 500 characters")
            if value.strip():
                check_expression(value, key.removeprefix("expr."))
            continue
        if defs[key].get("kind") == "mode":
            if value not in ("custom", "default"):
                raise ValueError(f"{defs[key]['label']} must be 'custom' or 'default'")
            if value == "custom" and not str(full.get(f"expr.{key.removeprefix('mode.')}", "")).strip():
                raise ValueError("Save a custom expression before choosing to use it")
            continue
        if defs[key].get("kind") == "text":
            if not isinstance(value, str) or not value.strip() or len(value) > 2000:
                raise ValueError(f"{defs[key]['label']} must be text of up to 2000 characters")
            if key.startswith("text.rating.") and len(_RATING_CLAUSE.findall(value)) != 5:
                raise ValueError(f"{defs[key]['label']} must define ratings 1 to 5 as '1: … 2: … 3: … 4: … 5: …'")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            raise ValueError(f"{defs[key]['label']} must be a number")
        if not defs[key]["min"] <= value <= defs[key]["max"]:
            raise ValueError(f"{defs[key]['label']} must be between {defs[key]['min']} and {defs[key]['max']}")
    groups: dict[str, list[str]] = {}
    for item in defs.values():
        if item["group"] and not item.get("kind"):
            groups.setdefault(item["group"], []).append(item["key"])
    for group, keys in groups.items():
        if abs(sum(full[key] for key in keys) - 1) > 1e-6:
            raise ValueError(f"Weights in '{_group_title(group)}' must add up to 1 (currently {sum(full[key] for key in keys):.4g})")
    for title, keys in _ASCENDING:
        row = [full[key] for key in keys]
        if row != sorted(row):
            raise ValueError(f"{title} must be in ascending order")
    return full


def save(candidate: dict[str, float]) -> None:
    candidate = {**{f"mode.{key.removeprefix('expr.')}": "custom" if str(value).strip() else "default"
                    for key, value in candidate.items() if key.startswith("expr.") and f"mode.{key.removeprefix('expr.')}" not in candidate}, **candidate}
    full = validate(candidate)
    defs = definitions()
    changed = {key: value for key, value in full.items() if value != defs[key]["default"]}
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(changed, indent=2, sort_keys=True), encoding="utf-8")
    _refresh()


# --- User-defined static variables -------------------------------------------

_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_LIMIT = 1_000_000


def _variables_path() -> Path:
    return _path().with_name("user_variables.json")


def user_variables() -> dict[str, dict]:
    """Variables added by users: name -> {label, value}. Usable by name in custom expressions."""
    try:
        stored = json.loads(_variables_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {name: {"label": str(item.get("label") or name), "value": float(item["value"])} for name, item in stored.items()
            if isinstance(item, dict) and isinstance(item.get("value"), (int, float))}


def _write_variables(items: dict[str, dict]) -> None:
    path = _variables_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, indent=2, sort_keys=True), encoding="utf-8")


def _check_variable_value(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) > _LIMIT:
        raise ValueError(f"The value must be a number between -{_LIMIT:,} and {_LIMIT:,}")
    return float(value)


def _referenced(name: str) -> list[str]:
    pattern = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])")
    return [item[0] for key, item in _EXPRESSIONS.items() if pattern.search(saved_expression(key))]


def add_variable(name: str, label: str, value: float) -> None:
    name = name.strip().lower()
    if not _NAME.fullmatch(name):
        raise ValueError("The name must start with a letter and use only lowercase letters, digits and underscores (up to 40 characters)")
    taken = {item["name"] for item in expression_names()} | set(_FUNCTION_ARITY) | {term for _name, terms in _EXPRESSIONS.values() for term in terms}
    items = user_variables()
    if name in taken or name in items:
        raise ValueError(f"The name '{name}' is already used by a variable, formula result or function")
    if not label.strip() or len(label) > 80:
        raise ValueError("The label must be 1 to 80 characters")
    _write_variables({**items, name: {"label": label.strip(), "value": _check_variable_value(value)}})


def update_variable(name: str, label: str | None, value: float | None) -> None:
    items = user_variables()
    if name not in items:
        raise ValueError(f"Unknown variable: {name}")
    if label is not None:
        if not label.strip() or len(label) > 80:
            raise ValueError("The label must be 1 to 80 characters")
        items[name]["label"] = label.strip()
    if value is not None:
        items[name]["value"] = _check_variable_value(value)
    _write_variables(items)


def delete_variable(name: str) -> None:
    items = user_variables()
    if name not in items:
        raise ValueError(f"Unknown variable: {name}")
    if used := _referenced(name):
        raise ValueError(f"'{name}' is used by {', '.join(used)}; remove it from the formula first")
    del items[name]
    _write_variables(items)


def _user_static_variables() -> list[dict]:
    return [{"key": f"uservar.{name}", "name": name, "label": item["label"], "default": item["value"], "value": item["value"], "min": -_LIMIT, "max": _LIMIT,
             "group": None, "groupTitle": None, "edited": False, "category": "Custom variables", "custom": True,
             "usedIn": _referenced(name)} for name, item in user_variables().items()]


def _history_path() -> Path:
    return _path().with_name("formula_history.json")


def _history_all() -> dict[str, list[dict]]:
    try:
        return json.loads(_history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def history(formula_id: str) -> list[dict]:
    """Saved versions of one formula, newest first."""
    return list(reversed(_history_all().get(formula_id, [])))


def record_history(formula_id: str, name: str, saved: dict) -> None:
    """Remember the values a formula was saved with so an analyst can return to them later."""
    defs = definitions()
    snapshot = {key: value for key, value in saved.items() if key in defs}
    if not snapshot:
        return
    data = _history_all()
    entries = data.setdefault(formula_id, [])
    if entries and entries[-1]["values"] == snapshot:
        return
    entries.append({"id": len(entries) and entries[-1]["id"] + 1, "name": name, "values": snapshot,
                    "saved_at": datetime.now(timezone.utc).isoformat(),
                    "labels": {key: defs[key]["label"] for key in snapshot}})
    data[formula_id] = entries[-50:]
    path = _history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def reset() -> None:
    _path().unlink(missing_ok=True)
    _refresh()


def _refresh() -> None:
    from app.configuration.registry import methodology
    methodology.cache_clear()


def apply_to_methodology(data: dict) -> dict:
    """Overlay the active parameters on a freshly loaded methodology document."""
    current = values()
    for group, source in _WEIGHT_GROUPS.items():
        data[source] = {name: current[f"{group}.{name}"] for name in data[source]}
    ew = data["early_warning"]
    ew["turnover_decline_thresholds"] = [current[f"turnover.{n}"] for n in ("low", "medium", "high")]
    ew["sector_stress_weights"] = {name: current[f"sector.{name}"] for name in ew["sector_stress_weights"]}
    ew["sector_stress_thresholds"] = [current[f"sector_thr.{n}"] for n in ("low", "medium", "high")]
    for item in data["relationships"]:
        for index, parameter in enumerate(item["parameters"]):
            parameter["weight"] = current[f"rel.{item['code']}.{index}"]
    for item in data["relationships"]:
        for index, parameter in enumerate(item["parameters"]):
            parameter["formula_text"] = current[f"text.formula.{item['code']}.{index}"]
            parameter["rating_thresholds_text"] = current[f"text.rating.{item['code']}.{index}"]
    data["relationship_bands"] = [[0 if i == 0 else current[f"band.rel.{n}"], label] for i, (n, label) in enumerate(zip(
        ("", "moderate", "material", "strong", "critical"), [row[1] for row in data["relationship_bands"]]))]
    data["final_bands"] = [[0 if i == 0 else current[f"band.final.{n}"], label] for i, (n, label) in enumerate(zip(
        ("", "moderate", "elevated", "high", "critical"), [row[1] for row in data["final_bands"]]))]
    data["confidence_bands"] = [[0, "Low"], [current["band.conf.medium"], "Medium"], [current["band.conf.high"], "High"],
                                [current["band.conf.very_high"], "Very High"]]
    data["committee_bands"] = [[0, "Standard Monitoring"], [current["band.committee.periodic"], "Periodic Review"],
                               [current["band.committee.enhanced"], "Enhanced Monitoring"],
                               [current["band.committee.credit_review"], "Credit Review Required"],
                               [current["band.committee.escalation"], "Immediate Committee Escalation"]]
    data["exposure_factors"] = [[0 if i == 0 else current[f"exposure.floor.t{i}"], current[f"exposure.factor.t{i}"]] for i in range(5)]
    data["direction_factors"] = {name: current[f"direction.{name}"] for name in data["direction_factors"]}
    weights = data["final_weights"]
    data["final_formula"] = custom_expression("final") or " + ".join(
        f"{weights[key]:g} * {key}" for key in ("standalone", "network", "concentration", "event"))
    return data


# --- Presentation -----------------------------------------------------------

_GROUP_TITLES = {"final": "Overall risk weights", "stress": "Connected stress weights", "confidence": "Confidence weights",
                 "connectivity": "Connectivity weights", "contagion": "Contagion score weights",
                 "committee": "Committee score weights", "scenario": "Scenario severity weights", "sector": "Sector stress weights",
                 "credit": "Credit risk weights", "contagion_cat": "Contagion risk weights",
                 "operational": "Operational risk weights", "liquidity": "Liquidity risk weights",
                 "ownership": "Ownership risk weights", "supplier": "Supplier risk weights",
                 "customer": "Customer risk weights", "funding": "Funding risk weights",
                 "legal": "Legal risk weights", "collateral": "Collateral risk weights"}


def _group_title(group: str) -> str:
    if group.startswith("rel."):
        return f"Relationship {group[4:]} parameter weights"
    return _GROUP_TITLES.get(group, group)


# (section, name, template). {key} placeholders are editable parameters.
_FORMULAS = [
    ("Overall risk", "Overall risk score",
     "{final.standalone} × Standalone + {final.network} × Network + {final.concentration} × Concentration + {final.event} × Event"),
    ("Overall risk", "Network risk", "100 × (1 − survival)"),
    ("Overall risk", "Survival", "Π(1 − contribution ÷ 100), multiplied over every dependency of the counterparty"),
    ("Overall risk", "Relationship contribution",
     "relationship score × connected stress ÷ 100 × direction factor × confidence ÷ 100 × exposure factor"),
    ("Overall risk", "Direction factors",
     "direct {direction.direct}, strong indirect {direction.strong_indirect}, moderate indirect {direction.moderate_indirect}, weak ancillary {direction.weak_ancillary}"),
    ("Overall risk", "Connected stress",
     "{stress.financial_liquidity} × Financial & liquidity + {stress.credit_market} × Credit & market + {stress.operational_legal_reputation} × Operational, legal & reputation"),
    ("Overall risk", "Confidence",
     "{confidence.source_quality} × Source quality + {confidence.data_freshness} × Data freshness + {confidence.verification_status} × Verification status"),
    ("Contagion", "Connectivity score",
     "{connectivity.direct} × Direct + {connectivity.indirect} × Indirect + {connectivity.diversity} × Diversity"),
    ("Contagion", "Contagion score",
     "{contagion.exposure_concentration} × Exposure concentration + {contagion.connectivity} × Connectivity + {contagion.connected_stress} × Connected stress"),
    ("Contagion", "Scenario severity",
     "{scenario.trigger_stress} × Trigger stress + {scenario.connectivity} × Connectivity + {scenario.contagion} × Contagion"),
    ("Contagion", "Committee score",
     "{committee.final} × Final + {committee.contagion} × Contagion + {committee.concentration} × Concentration + {committee.event} × Event"),
    ("Early warning", "Sector stress score",
     "{sector.industry_default_rate} × Sector stress index + {sector.rating_downgrades} × Country risk index + {sector.market_indicators} × Incident rate"),
    ("Early warning", "Sector stress severity",
     "LOW below {sector_thr.low}, MEDIUM below {sector_thr.medium}, HIGH up to {sector_thr.high}, otherwise CRITICAL"),
    ("Early warning", "Turnover decline severity",
     "Decline % = max(0, −(current − previous) ÷ previous × 100). LOW below {turnover.low}, MEDIUM below {turnover.medium}, HIGH up to {turnover.high}, otherwise CRITICAL"),
    ("Early warning", "Indicator thresholds",
     "Net debt / EBITDA ≥ {indicator.leverage}; Covenant headroom ≤ {indicator.covenant}%; Exposure utilisation ≥ {indicator.utilization}%; "
     "Top supplier ≥ {indicator.supplier}%; Top customer ≥ {indicator.customer}%; Country risk ≥ {indicator.country}; Sector stress ≥ {indicator.sector}"),
    ("Early warning", "Watch buffer",
     "Status is Watch within {indicator.watch_buffer} (as a share) of the threshold, e.g. 0.2 means 20%"),
    ("Category scores", "Credit",
     "{credit.w_leverage} × clip(100 × net debt ÷ EBITDA ÷ {credit.leverage_cap}) + {credit.w_cover} × clip(100 × (1 − interest cover ÷ {credit.cover_floor})) + {credit.w_covenant} × clip(100 × (1 − covenant headroom ÷ {credit.covenant_ref}))"),
    ("Category scores", "Default", "clip(PD ÷ {default.pd_cap} × 100)"),
    ("Category scores", "Exposure", "clip(EAD ÷ approved limit × 100)"),
    ("Category scores", "Contagion",
     "{contagion_cat.w_connected} × clip(100 × connected exposure ÷ EAD) + {contagion_cat.w_dependency} × dependency score + {contagion_cat.w_path} × path risk score"),
    ("Category scores", "Recovery", "clip(100 × (1 − estimated recovery ÷ EAD))"),
    ("Category scores", "Country", "Country risk index"),
    ("Category scores", "Sector", "Sector stress index"),
    ("Category scores", "Operational",
     "{operational.w_incident} × incident rate + {operational.w_critical} × critical dependency"),
    ("Category scores", "Liquidity",
     "{liquidity.w_cash} × clip(100 × (1 − cash ÷ short-term debt)) + {liquidity.w_current} × clip(100 × (1 − current ratio ÷ {liquidity.current_ratio_ref}))"),
    ("Category scores", "Ownership",
     "{ownership.w_share} × owner share + {ownership.w_complexity} × ownership complexity"),
    ("Category scores", "Supplier",
     "{supplier.w_share} × supplier share + {supplier.w_replacement} × clip(100 × replacement months ÷ {supplier.replacement_months})"),
    ("Category scores", "Customer",
     "{customer.w_revenue} × customer revenue share + {customer.w_overdue} × overdue receivables share"),
    ("Category scores", "Funding",
     "{funding.w_short_term} × clip(100 × short-term debt ÷ debt) + {funding.w_cash} × clip(100 × (1 − cash ÷ short-term debt))"),
    ("Category scores", "Legal",
     "{legal.w_claims} × clip(100 × legal claims ÷ revenue) + {legal.w_cases} × open case index"),
    ("Category scores", "Collateral",
     "{collateral.w_uncovered} × clip(100 × (1 − eligible collateral ÷ EAD)) + {collateral.w_haircut} × 100 × haircut"),
]
_PLACEHOLDER = re.compile(r"\{([\w.\-]+)\}")

_FORMULA_MODELS = {
    "Turnover decline severity": "turnover-decline",
    "Sector stress severity": "early-warning",
    "Indicator thresholds": "early-warning",
    "Watch buffer": "early-warning",
}

_FIXED_MODELS = {
    **dict.fromkeys(("Relationship bands", "Final risk bands", "Confidence bands", "Card risk level",
                     "Exposure factor", "Committee recommendation"), "bands"),
    **dict.fromkeys(("Facility EAD", "Utilisation", "Expected credit loss", "Aggregate exposure",
                     "Eligible collateral", "Estimated recovery", "Net exposure"), "exposure"),
    **dict.fromkeys(("Net debt", "Indicator status", "Indicator trend"), "early-warning"),
    "Turnover change": "turnover-decline",
}


_FIXED_RULES = [
    ("Normalise rating", "(rating − 1) ÷ 4 × 100, rating is an integer 1 to 5"),
    ("Cap", "clip(x) = min(100, max(0, x))"),
    ("Ratio", "numerator ÷ denominator × 100, denominator must be positive"),
    ("Relationship score", "clip(Σ normalised rating × parameter weight)"),
    ("Relationship bands", "Weak below {band.rel.moderate}, Moderate below {band.rel.material}, Material below {band.rel.strong}, Strong below {band.rel.critical}, Critical from {band.rel.critical}"),
    ("Final risk bands", "Low below {band.final.moderate}, Moderate below {band.final.elevated}, Elevated below {band.final.high}, High below {band.final.critical}, Critical from {band.final.critical}"),
    ("Confidence bands", "Low below {band.conf.medium}, Medium below {band.conf.high}, High below {band.conf.very_high}, Very High from {band.conf.very_high}"),
    ("Card risk level", "LOW below {band.level.moderate}, MODERATE below {band.level.high}, HIGH below {band.level.critical}, CRITICAL from {band.level.critical}"),
    ("Exposure factor", "Connected EAD ÷ applicable limit × 100: below {exposure.floor.t1}% → {exposure.factor.t0}, up to {exposure.floor.t2}% → {exposure.factor.t1}, up to {exposure.floor.t3}% → {exposure.factor.t2}, up to {exposure.floor.t4}% → {exposure.factor.t3}, above → {exposure.factor.t4}; no limit → 1.0"),
    ("Network risk (de-duplicated)", "Each dependency keeps only its strongest relationship contribution before combining"),
    ("Committee recommendation", "Standard Monitoring below {band.committee.periodic}, Periodic Review below {band.committee.enhanced}, Enhanced Monitoring below {band.committee.credit_review}, Credit Review Required below {band.committee.escalation}, Immediate Committee Escalation from {band.committee.escalation}"),
    ("Facility EAD", "Funded: outstanding. Unfunded: outstanding + undrawn × CCF (not calculated without CCF)"),
    ("Utilisation", "outstanding ÷ approved limit × 100"),
    ("Expected credit loss", "EAD × PD × LGD"),
    ("Aggregate exposure", "Sum of EAD over unique exposure records; ECL only when every PD and LGD is known"),
    ("Turnover change", "(current quarter − previous quarter) ÷ previous quarter × 100"),
    ("Eligible collateral", "collateral market value × (1 − haircut)"),
    ("Estimated recovery", "min(EAD, eligible collateral + max(0, EAD − eligible collateral) × (1 − LGD))"),
    ("Net exposure", "max(0, EAD − eligible collateral)"),
    ("Standalone component", "Average of Credit, Default and Liquidity category scores"),
    ("Concentration component", "Average of Exposure, Supplier and Customer category scores"),
    ("Event component", "Average of Operational and Legal category scores"),
    ("Systemic importance", "0.5 × Exposure + 0.3 × Sector + 0.2 × Operational category scores"),
    ("Net debt", "max(0, debt − cash)"),
    ("Parent / subsidiary ownership", "max(parent shares ÷ subsidiary shares, parent votes ÷ total votes) × 100"),
    ("Parent / subsidiary materiality", "0.4 × revenue share + 0.3 × asset share + 0.3 × EBITDA share"),
    ("Parent exposure and support", "(equity + intercompany loans + receivables + guarantees + undrawn support + expected recapitalisation) ÷ parent adjusted capital × 100"),
    ("Indicator status", "Breached at the threshold; Watch within the watch buffer of the threshold; otherwise Within Threshold"),
    ("Indicator trend", "UP if current > previous, DOWN if lower, otherwise FLAT; adverse when it moves toward the threshold"),
]


def _texts(keys: list[str], current: dict) -> list[dict]:
    defs = definitions()
    return [{"key": key, "label": defs[key]["label"], "value": current[key], "default": defs[key]["default"],
             "edited": current[key] != defs[key]["default"]} for key in keys]


def _graph_risk_formulas() -> dict[str, str]:
    from app.scoring.graph_risk import ADDRESS_POINTS, ADDRESS_VULNERABILITY_MIN_ENTITIES, EVIDENCE_WEIGHT, SANCTIONS_POINTS

    return {
        "Relationship graph risk score": "Evidence points + Sanctions points + Shared address points",
        "Evidence points": f"{EVIDENCE_WEIGHT:.2f} × Evidence score",
        "Evidence score": "(Attribute rating − 1) ÷ 4 × 100. Use 0 points if no supported evidence is available.",
        "Sanctions points": f"{SANCTIONS_POINTS} if either endpoint has a sanctions-list match, otherwise 0.",
        "Shared address points": (
            f"{ADDRESS_POINTS} if both endpoints share a normalized address with a distinct entity count "
            f"of at least {ADDRESS_VULNERABILITY_MIN_ENTITIES}, otherwise 0."
        ),
    }


def _relationship_score_expression(item: dict, current: dict) -> str:
    code = item["code"]
    return " + ".join(f"{current[f'rel.{code}.{index}']:g} × {row['name']}"
                      for index, row in enumerate(item["parameters"]))


def _extra_sections(current: dict) -> list[dict]:
    from app.manufacture_data.synthetic_model import VARIABLES
    defs = definitions()
    scores, parameters = [], []
    for item in _base()["relationships"]:
        code, rows = item["code"], item["parameters"]
        keys = [f"rel.{code}.{i}" for i in range(len(rows))]
        scores.append({"id": f"relationship-score:{code}", "name": f"{code} relationship score",
                       "model": "risk-scoring",
                       "expression": _relationship_score_expression(item, current),
                       "details": None, "texts": [],
                       "parameters": [{**defs[key], "value": current[key], "edited": current[key] != defs[key]["default"],
                                       "groupTitle": _group_title(f"rel.{code}")} for key in keys]})
        parameters.extend({"id": f"relationship-parameter:{code}:{i}", "name": f"{code} · {row['name']}",
                           "expression": current[f"text.formula.{code}.{i}"],
                           "details": f"Rating scale: {current[f'text.rating.{code}.{i}']}", "parameters": [],
                           "texts": _texts([f"text.formula.{code}.{i}", f"text.rating.{code}.{i}"], current)}
                          for i, row in enumerate(rows))
    def variable_rule(key: str) -> str:
        if key in _GEN_RULES:
            return _GEN_RULES[key]
        if key in _GEN_RANGE and key not in _GEN_PROFILE:
            return f"{current[f'text.var.{key}']} = random between {{gen.{key}.min}} and {{gen.{key}.max}}"
        if key in _GEN_PROFILE:
            basis = _GEN_PROFILE[key][0]
            by = f"{basis} × " if basis else ""
            return (f"{current[f'text.var.{key}']} = {by}{{gen.{key}.low}} (Low risk profile), "
                    f"{{gen.{key}.moderate}} (Moderate), {{gen.{key}.critical}} (Critical)")
        return "Supplied with the counterparty's facility or source data; no generation rule"

    variables = []
    for key in VARIABLES:
        if key not in _GEN_RULES and key not in _GEN_PROFILE and key not in _GEN_RANGE:
            continue
        template = variable_rule(key)
        pkeys = list(dict.fromkeys(_PLACEHOLDER.findall(template)))
        variables.append({"id": f"variable:{key}", "name": current[f"text.var.{key}"], "details": f"Variable name: {key}",
                          "model": "exposure" if key in {"collateral", "estimated_recovery"} else "synthetic-inputs",
                          "expression": _PLACEHOLDER.sub(lambda m: f"{current[m.group(1)]:g}", template),
                          "parameters": [{**defs[k], "value": current[k], "edited": current[k] != defs[k]["default"],
                                          "groupTitle": None} for k in pkeys],
                          "texts": _texts([f"text.var.{key}"], current)})
    rules = []
    for name, template in _FIXED_RULES:
        keys = list(dict.fromkeys(_PLACEHOLDER.findall(template)))
        rules.append({"id": f"rule:{name.lower()}", "name": name, "details": None, "texts": [],
                      "model": _FIXED_MODELS.get(name, "risk-scoring"),
                      "expression": _PLACEHOLDER.sub(lambda m: f"{current[m.group(1)]:g}", template),
                      "parameters": [{**defs[key], "value": current[key], "edited": current[key] != defs[key]["default"],
                                      "groupTitle": None} for key in keys]})
    graph_risk = [{"id": f"relationship-graph:{name.lower().replace(' ', '-')}", "name": name,
                   "model": "risk-scoring",
                   "expression": expression, "details": None, "parameters": [], "texts": []}
                  for name, expression in _graph_risk_formulas().items()]
    return [{"title": "Relationship graph scoring", "formulas": graph_risk},
            {"title": "Relationship scores (editable weights)", "formulas": scores},
            {"title": "Relationship parameter formulas and rating scales", "formulas": parameters},
            {"title": "Fixed rules and bands", "formulas": rules},
            {"title": "Manufactured inputs", "formulas": variables}]


_INPUT_NAMES = {
    "financial_liquidity": "Financial & liquidity", "credit_market": "Credit & market",
    "operational_legal_reputation": "Operational, legal & reputation", "source_quality": "Source quality",
    "data_freshness": "Data freshness", "verification_status": "Verification status", "direct": "Direct",
    "indirect": "Indirect", "diversity": "Diversity", "exposure_concentration": "Exposure concentration",
    "trigger_stress": "Trigger stress", "graph_attribute_rating": "Attribute rating (1–5)",
    "graph_sanctions_match": "Sanctions-list match", "graph_address_count": "Distinct entity count"}

# Drill-down: formula name -> {term as written in its text: the formula or "var:<variable>" behind that term}.
_LINKS = {
    "Relationship graph risk score": {"Evidence points": "Evidence points", "Sanctions points": "Sanctions points",
                                      "Shared address points": "Shared address points"},
    "Evidence points": {"Evidence score": "Evidence score"},
    "Evidence score": {"Attribute rating": "var:graph_attribute_rating"},
    "Sanctions points": {"sanctions-list match": "var:graph_sanctions_match"},
    "Shared address points": {"distinct entity count": "var:graph_address_count"},
    "Overall risk score": {"Standalone": "Standalone component", "Network": "Network risk",
                           "Concentration": "Concentration component", "Event": "Event component"},
    "Network risk": {"survival": "Survival"},
    "Survival": {"contribution": "Relationship contribution"},
    "Relationship contribution": {"relationship score": "Relationship score", "connected stress": "Connected stress",
                                  "direction factor": "Direction factors", "confidence": "Confidence", "exposure factor": "Exposure factor"},
    "Connected stress": {"Financial & liquidity": "var:financial_liquidity", "Credit & market": "var:credit_market",
                         "Operational, legal & reputation": "var:operational_legal_reputation"},
    "Confidence": {"Source quality": "var:source_quality", "Data freshness": "var:data_freshness",
                   "Verification status": "var:verification_status"},
    "Connectivity score": {"Direct": "var:direct", "Indirect": "var:indirect", "Diversity": "var:diversity"},
    "Contagion score": {"Exposure concentration": "var:exposure_concentration", "Connectivity": "Connectivity score",
                        "Connected stress": "Connected stress"},
    "Scenario severity": {"Trigger stress": "var:trigger_stress", "Connectivity": "Connectivity score", "Contagion": "Contagion score"},
    "Committee score": {"Final": "Overall risk score", "Contagion": "Contagion score",
                        "Concentration": "Concentration component", "Event": "Event component"},
    "Sector stress score": {"Sector stress index": "var:sector_stress_index", "Country risk index": "var:country_risk_index",
                            "Incident rate": "var:incident_rate"},
    "Credit": {"net debt": "Net debt", "EBITDA": "var:ebitda", "interest cover": "var:interest_cover",
               "covenant headroom": "var:covenant_headroom"},
    "Default": {"PD": "var:pd"},
    "Exposure": {"EAD": "var:ead", "approved limit": "var:limit"},
    "Contagion": {"connected exposure": "var:connected_exposure", "EAD": "var:ead", "dependency score": "var:dependency_score",
                  "path risk score": "var:path_risk_score"},
    "Recovery": {"estimated recovery": "Estimated recovery", "EAD": "var:ead"},
    "Country": {"Country risk index": "var:country_risk_index"},
    "Sector": {"Sector stress index": "var:sector_stress_index"},
    "Operational": {"incident rate": "var:incident_rate", "critical dependency": "var:critical_dependency"},
    "Liquidity": {"cash": "var:cash", "short-term debt": "var:short_term_debt", "current ratio": "var:current_ratio"},
    "Ownership": {"owner share": "var:owner_share", "ownership complexity": "var:ownership_complexity"},
    "Supplier": {"supplier share": "var:supplier_share", "replacement months": "var:replacement_months"},
    "Customer": {"customer revenue share": "var:customer_revenue_share", "overdue receivables share": "var:overdue_receivables_share"},
    "Funding": {"short-term debt": "var:short_term_debt", "debt": "var:debt", "cash": "var:cash"},
    "Legal": {"legal claims": "var:legal_claims", "revenue": "var:revenue", "open case index": "var:open_case_index"},
    "Collateral": {"eligible collateral": "Eligible collateral", "EAD": "var:ead", "haircut": "var:collateral_haircut"},
    "Standalone component": {"Credit": "Credit", "Default": "Default", "Liquidity": "Liquidity"},
    "Concentration component": {"Exposure": "Exposure", "Supplier": "Supplier", "Customer": "Customer"},
    "Event component": {"Operational": "Operational", "Legal": "Legal"},
    "Systemic importance": {"Exposure": "Exposure", "Sector": "Sector", "Operational": "Operational"},
    "Net debt": {"debt": "var:debt", "cash": "var:cash"},
    "Eligible collateral": {"collateral market value": "var:collateral_market_value", "haircut": "var:collateral_haircut"},
    "Estimated recovery": {"EAD": "var:ead", "eligible collateral": "Eligible collateral", "LGD": "var:lgd"},
    "Net exposure": {"EAD": "var:ead", "eligible collateral": "Eligible collateral"},
    "Expected credit loss": {"EAD": "var:ead", "PD": "var:pd", "LGD": "var:lgd"},
    "Facility EAD": {"outstanding": "var:outstanding", "undrawn": "var:undrawn", "CCF": "var:ccf"},
    "Utilisation": {"outstanding": "var:outstanding", "approved limit": "var:limit"},
}
# Where a formula's result for one counterparty is found in the scoring context.
_NODE_SOURCE = {"Overall risk score": "comp:final", "Standalone component": "comp:standalone", "Network risk": "comp:network",
                "Concentration component": "comp:concentration", "Event component": "comp:event",
                "Eligible collateral": "var:collateral", "Estimated recovery": "var:estimated_recovery"}


_OPERATOR = re.compile(r"\s+[+\-−÷×]\s+")


def _text_links(key: str, text: str, nodes: dict[str, dict]) -> dict[str, str]:
    """Break a written formula ("A = B + C ÷ D × 100. ...") into links: each defined name becomes a formula node
    under it, each operand a known formula/variable or a new dynamic variable."""
    known = {n["name"].lower(): k for k, n in nodes.items() if k.startswith("var:")}
    known.update({n["name"].lower(): k for k, n in nodes.items() if not k.startswith("var:")})
    defined = []
    for sentence in re.split(r"\.\s+|\.$", re.sub(r"\(.*", "", text)):
        lhs, _, rhs = sentence.partition(" = ")
        lhs = re.sub(r"^(Also calculate|Use)\s+", "", lhs.strip())
        if rhs and not re.search(r"\d", lhs) and "=" not in rhs:
            defined.append((lhs, rhs.strip()))
    sub = {lhs.lower(): f"{key}::{lhs}" for lhs, _ in defined}
    links: dict[str, str] = {}
    for lhs, rhs in defined:
        operands = {}
        for part in _OPERATOR.split(rhs):
            term = re.sub(r"^\d+(\.\d+)?%?\s*", "", part.strip()).strip(" ,;")
            if term and not re.fullmatch(r"[\d.%\s]+", term) and term.lower() != lhs.lower():
                operands[term] = sub.get(term.lower()) or known.get(term.lower()) or f"var:{re.sub(r'[^a-z0-9]+', '_', term.lower()).strip('_')}"
        for term, target in operands.items():
            if target.startswith("var:"):
                nodes.setdefault(target, {"name": term, "expression": None, "source": None, "links": {}})
        links.update(operands)
        nodes[sub[lhs.lower()]] = {"name": lhs, "expression": rhs, "source": None, "links": operands}
    return links


def _hierarchy(current: dict) -> dict[str, dict]:
    """Every formula and variable a formula term can be opened into, keyed by formula name or variable id."""
    from app.manufacture_data.synthetic_model import VARIABLES
    nodes = {}
    for section, name, template in [*_FORMULAS, *[("", *rule) for rule in _FIXED_RULES]]:
        category = section == "Category scores"
        nodes[name] = {"name": f"{name} risk score" if category else name,
                       "expression": _PLACEHOLDER.sub(lambda m: f"{current[m.group(1)]:g}", template),
                       "source": f"cat:{name}" if category else _NODE_SOURCE.get(name), "links": _LINKS.get(name, {})}
    for name, expression in _graph_risk_formulas().items():
        nodes[name] = {"name": name, "expression": expression, "source": None, "links": _LINKS.get(name, {})}
    for group, (name, _terms) in _EXPRESSIONS.items():
        if custom_expression(group):
            nodes[name]["expression"] = custom_expression(group)
    for key in VARIABLES:
        nodes[f"var:{key}"] = {"name": current[f"text.var.{key}"], "expression": None, "source": f"var:{key}", "links": {}}
    # Inputs of the weighted formulas that are supplied per relationship or per counterparty rather than generated.
    for key, label in _INPUT_NAMES.items():
        nodes.setdefault(f"var:{key}", {"name": label, "expression": None, "source": None, "links": {}})
    for item in _base()["relationships"]:
        code = item["code"]
        links = {}
        for index, row in enumerate(item["parameters"]):
            key = f"{code} · {row['name']}"
            links[row["name"]] = key
            text = current[f"text.formula.{code}.{index}"]
            nodes[key] = {"name": key, "expression": text, "source": None, "links": _text_links(key, text, nodes)}
        nodes[f"{code} relationship score"] = {
            "name": f"{code} relationship score", "expression": _relationship_score_expression(item, current),
            "source": None, "links": links,
        }
    return nodes


_VARIABLE_CATEGORIES = {
    "direction": "Overall risk", **dict.fromkeys(("turnover", "sector_thr", "indicator"), "Early warning"),
    "band": "Bands", "exposure": "Exposure factors"}


def _static_variables(current: dict) -> list[dict]:
    """Every non-weight number that is the same for all counterparties, with the formulas that use it."""
    defs = definitions()
    used: dict[str, list[str]] = {}
    for name, template in [row[1:] for row in _FORMULAS] + _FIXED_RULES:
        for key in dict.fromkeys(_PLACEHOLDER.findall(template)):
            used.setdefault(key, []).append(name)
    rows = []
    for key, item in defs.items():
        # Weights are edited with their formula, and generation rules only shape new demo data: neither is listed.
        if item.get("kind") or item["group"] or key.startswith(_READ_ONLY_PREFIXES):
            continue
        rows.append({**item, "value": current[key], "edited": current[key] != item["default"], "groupTitle": None,
                     "category": _VARIABLE_CATEGORIES.get(key.split(".", 1)[0], "Category scores"),
                     "usedIn": used.get(key, [])})
    return rows


def _default_expression(group: str, current: dict) -> str:
    if group == "network":
        return _NETWORK_DEFAULT
    if group == "survival":
        return _SURVIVAL_DEFAULT
    if group == "relationship_contribution":
        return _CONTRIBUTION_DEFAULT
    if group in _RULES:
        return _RULES[group][2]
    if group.startswith("cat."):
        return _PLACEHOLDER.sub(lambda m: f"{current[m.group(1)]:g}", _CATEGORY_DEFAULTS[_EXPRESSIONS[group][0]])
    return " + ".join(f"{current[f'{group}.{key}']:g} * {key}" for key in _EXPRESSIONS[group][1])


def _input_variables(hierarchy: dict[str, dict]) -> list[dict]:
    """Dynamic variables used by the formula hierarchy that are not among the generated counterparty variables."""
    listed = {row["id"] for row in sources()}
    return [{"id": key, "label": node["name"], "usedIn": sorted({n["name"] for n in hierarchy.values() if key in n["links"].values() and "::" not in n["name"]})}
            for key, node in hierarchy.items() if key.startswith("var:") and key not in listed]


def catalog() -> dict:
    defs, current = definitions(), values()
    hierarchy = _hierarchy(current)
    sections: dict[str, list[dict]] = {}
    for section, name, template in _FORMULAS:
        keys = list(dict.fromkeys(_PLACEHOLDER.findall(template)))
        sections.setdefault(section, []).append({
            "id": f"{section}:{name}".lower().replace(" ", "-"), "name": name,
            "expression": _PLACEHOLDER.sub(lambda m: f"{current[m.group(1)]:g}", template),
            "model": _FORMULA_MODELS.get(name, "category-scores" if section == "Category scores" else "risk-scoring"),
            "parameters": [{**defs[key], "value": current[key], "edited": current[key] != defs[key]["default"],
                            "groupTitle": _group_title(defs[key]["group"]) if defs[key]["group"] else None,
                            "slot": f"src.{key}" in defs, "source": current.get(f"src.{key}", "default")}
                           for key in keys]})
    result = [{"title": title, "formulas": [{"details": None, "texts": [], **item} for item in items]} for title, items in sections.items()]
    result.extend(_extra_sections(current))
    for group, (name, _terms) in _EXPRESSIONS.items():
        if custom_expression(group):
            for section in result:
                for item in section["formulas"]:
                    if item["name"] == name and (item["id"] == f"rule:{name.lower()}" or group not in _RULES):
                        item["expression"] = custom_expression(group)
                        item["model"] = f"custom-{group}"
    for section in result:
        for item in section["formulas"]:
            if item["name"] == "Network risk":
                item["details"] = _NETWORK_DETAILS
            for group, (name, terms, _default) in _RULES.items():
                if item["id"] == f"rule:{name.lower()}":
                    item["details"] = f"Names you can use: {', '.join(terms)}."
    return {"version": version(), "edited": bool(overrides()), "sources": sources(), "names": expression_names(),
            "custom": [{"id": group, "key": f"expr.{group}", "name": name, "value": custom_expression(group), "saved": saved_expression(group), "active": bool(custom_expression(group)),
                        "default": _default_expression(group, current), "names": local_names(group),
                        "description": (f"Calculated from {', '.join(terms)}" if group in _RULES else "Combines the relationship contributions into a 0–100 network score" if group == "network"
                                        else "Combines the relationship contributions into a survival value between 0 and 1" if group == "survival"
                                        else "Calculates one relationship's 0–100 contribution to the network score" if group == "relationship_contribution"
                                        else f"Combines {', '.join(t.replace('_', ' ') for t in terms)} into a 0–100 score" if terms
                                        else "Calculates the 0–100 score from the counterparty's variables")}
                       for group, (name, terms) in _EXPRESSIONS.items()],
            "total": sum(len(s["formulas"]) for s in result),
            "variables": {"static": [*_static_variables(current), *_user_static_variables()], "inputs": _input_variables(hierarchy)},
            "hierarchy": hierarchy, "sections": result}
