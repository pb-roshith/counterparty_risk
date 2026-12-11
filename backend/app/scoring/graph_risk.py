"""Screening and evidence scores for displayed relationship graph edges."""

from collections import defaultdict
from datetime import date
import re
import unicodedata

from app.configuration.decision_models import run_model, sponsor_rating
from app.scoring.engine import normalize_rating, suggest_parameter_rating

ADDRESS_VULNERABILITY_MIN_ENTITIES = 4
ADDRESS_POINTS = 10
SANCTIONS_POINTS = 30
EVIDENCE_WEIGHT = 0.60


def normalized_addresses(entity: dict) -> set[str]:
    addresses = set()
    for address in entity.get("addresses", []):
        text = address.get("ADDR_FULL") or " ".join(
            address.get(field, "") for field in ("ADDR_LINE1", "ADDR_LINE2", "ADDR_CITY",
                                                 "ADDR_STATE", "ADDR_POSTAL_CODE", "ADDR_COUNTRY")
        )
        normalized = "".join(char for char in unicodedata.normalize("NFKC", text).casefold() if char.isalnum())
        if normalized:
            addresses.add(normalized)
    return addresses


def address_counts(entities) -> dict[str, int]:
    occupants = defaultdict(set)
    for entity in entities:
        resolved_id = entity.get("senzing_entity_id")
        identity = ("resolved", resolved_id) if resolved_id else ("canonical", entity["canonical_entity_id"])
        for address in normalized_addresses(entity):
            occupants[address].add(identity)
    return {address: len(identities) for address, identities in occupants.items()}


def percentage(value: str) -> float | None:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%(?: of (?:ordinary votes|annual input costs))?\s*", value)
    if not match:
        return None
    number = float(match[1])
    return number if number <= 100 else None


# Each entry uses a field already present in the relationship evidence.
PERCENTAGE_PARAMETERS = {
    "L1-06": ("Guarantee coverage", "coverage"),
    "L1-07": ("Cross-guarantee coverage", "coverage"),
    "L2-01": ("Purchase dependency", "purchase share"),
    "L2-02": ("Revenue concentration", "revenue share"),
    "L2-13": ("Commodity dependency", "cost/revenue share"),
}
DATE_PARAMETERS = {
    "L1-10": ("Refinancing proximity", "maturity"),
    "L2-04": ("Refinancing proximity", "refinancing date"),
    "L2-09": ("Policy-expiry proximity", "expiry"),
}


def evidence_rating(code: str, attributes: dict[str, str], as_of: date) -> tuple[str, str, int] | None:
    attrs = {key.casefold(): value for key, value in attributes.items() if isinstance(value, str)}
    if code in PERCENTAGE_PARAMETERS:
        parameter, label = PERCENTAGE_PARAMETERS[code]
        raw = attrs.get(label, "")
        value = percentage(raw)
    elif code in DATE_PARAMETERS:
        parameter, label = DATE_PARAMETERS[code]
        raw = attrs.get(label, "")
        try:
            end = date.fromisoformat(raw)
        except ValueError:
            return None
        if end < as_of:
            return None
        months = (end.year - as_of.year) * 12 + end.month - as_of.month
        # Preserve the distinction between exactly 36 months and more than 36 months.
        value = months + (end.day - as_of.day) / 31
    elif code == "L1-01":
        parameter = "Ownership and control"
        observations = [(percentage(attrs.get(key, "")), attrs.get(key, "")) for key in ("ownership %", "voting rights")]
        value, raw = max(((value, raw) for value, raw in observations if value is not None), default=(None, ""))
    elif code == "L1-02" and attrs.get("control type", "").casefold() == "direct beneficial ownership":
        parameter = "Effective ultimate ownership"
        raw = attrs.get("ownership %", "")
        value = percentage(raw)
    elif code == "L1-05" and attrs.get("approval", "").casefold() == "credit committee approved":
        group = attrs.get("group type", "")
        rating = {"borrower group": 3, "economic group": 4, "regulatory connected group": 5}.get(group.casefold())
        return ("Formal group classification", group, rating) if rating is not None else None
    elif code == "L1-09" and attrs.get("control rights", "").casefold() == "reserved matters require both partners' approval":
        return "Ownership and control", attrs["control rights"], 4
    elif code == "L1-11" and attrs.get("legal status", "").casefold() == "registered branch of head office":
        return "Head-office funding dependency", attrs["legal status"], 5
    elif code == "L2-05":
        raw = attrs.get("ownership %", "")
        ownership = percentage(raw)
        if ownership is None:
            return None
        rating = sponsor_rating(ownership)
        return "Sponsor ownership", raw, rating
    elif code == "L2-11":
        parameter = "Geographic concentration"
        shares = [percentage(attrs.get(key, "")) for key in ("revenue %", "assets %", "supplier %")]
        if any(share is None for share in shares):
            return None
        revenue, assets, supplier = shares
        value = round(.4 * revenue + .3 * assets + .3 * supplier, 8)
        raw = f"{value:.2f}% (revenue {revenue:g}%, assets {assets:g}%, supplier {supplier:g}%)"
    else:
        return None
    if value is None:
        return None
    return parameter, raw, suggest_parameter_rating(code, parameter, value)["rating"]


def relationship_screening(source: dict, target: dict, counts: dict[str, int],
                           code: str, attributes: dict[str, str], as_of: date) -> tuple[float, dict[str, str], dict]:
    shared = normalized_addresses(source) & normalized_addresses(target)
    count = max((counts.get(address, 0) for address in shared), default=0)
    sanctioned = [entity for entity in (source, target) if entity.get("sanctions_record_id")]
    sanctions = sorted({entity["sanctions_record_id"] for entity in sanctioned})
    evidence = evidence_rating(code, attributes, as_of)
    evidence_score = normalize_rating(evidence[2]) if evidence else 0
    points = run_model("risk-scoring", operation="screening", count=count, minimum=ADDRESS_VULNERABILITY_MIN_ENTITIES,
                       sanctions_match=bool(sanctions), address_points=ADDRESS_POINTS, sanctions_points=SANCTIONS_POINTS,
                       evidence_score=evidence_score, evidence_weight=EVIDENCE_WEIGHT)
    address_points, sanctions_points, evidence_points = points["address"], points["sanctions"], points["evidence"]
    total, score = points["total"], points["score"]
    factors = {
        "Shared address": "Yes" if shared else "No",
        "Address vulnerability": "Yes" if address_points else "No",
        "Shared address entity count": str(count) if shared else "0",
        "OpenSanctions record IDs": ", ".join(sanctions) or "None",
        "Evidence contribution": (f"{evidence[0]}: {evidence[1]} → rating {evidence[2]}/5 "
                                  f"→ {evidence_points:g} points") if evidence else "Evidence unavailable",
        "Score calculation": f"{address_points} address + {sanctions_points} sanctions + {evidence_points:g} evidence"
                             + (" (capped at 100)" if total > 100 else ""),
    }
    if sanctioned:
        factors["Sanctioned entities"] = ", ".join(entity["legal_name"] for entity in sanctioned)
    evidence_children = []
    if evidence:
        parameter, observation, rating = evidence
        evidence_children = [{
            "label": "Evidence score", "work": f"({rating} − 1) ÷ 4 × 100", "result": f"{evidence_score:g}",
            "children": [{"label": parameter, "work": observation, "result": f"Rating {rating}/5"}],
        }]
    workout = {
        "label": "Relationship graph risk score",
        "work": f"{evidence_points:g} + {sanctions_points} + {address_points}",
        "result": f"{score:g} / 100",
        "children": [
            {"label": "Evidence points",
             "work": f"{EVIDENCE_WEIGHT:.2f} × {evidence_score:g}" if evidence else "Evidence unavailable",
             "result": f"{evidence_points:g} points", "children": evidence_children},
            {"label": "Sanctions points",
             "work": f"OpenSanctions match ({', '.join(sanctions)})" if sanctions else "No sanctions match",
             "result": f"{sanctions_points} points"},
            {"label": "Shared address points",
             "work": f"{count} distinct entities at the shared address ({ADDRESS_VULNERABILITY_MIN_ENTITIES} required)"
                     if shared else "No shared address",
             "result": f"{address_points} points"},
        ],
    }
    return score, factors, workout
