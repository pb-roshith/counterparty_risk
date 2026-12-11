"""Rule-based relationship typing.

Senzing says that two entities are related and why (shared attributes). It cannot say what the
relationship is. These rules read the source evidence recorded for a Senzing-confirmed pair and
decide which workbook relationship type it supports, in which direction, and how confidently.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from app.configuration.registry import taxonomy

RULE_VERSION = "1.0.0"
MIN_LABEL_COVERAGE = 0.6
MIN_SCORE = 0.7
# A confirmed identity match is stronger support than a possible one.
SENZING_FACTOR = {"RESOLVED": 1.0, "POSSIBLY_SAME": 0.95, "POSSIBLY_RELATED": 0.9}
PERSON_ALLOWED = {"L1-02", "L1-03", "L1-04", "L2-05"}


@dataclass(frozen=True)
class Rule:
    code: str
    kind: str
    labels: tuple[str, ...]
    role_a: str
    role_b: str


@dataclass(frozen=True)
class Classification:
    relationship_code: str
    source_entity_id: str
    target_entity_id: str
    confidence: float
    score: float
    label_coverage: float
    checks: tuple[tuple[str, bool], ...]
    explanation: str
    rule_version: str = RULE_VERSION

    def as_dict(self) -> dict:
        return {"relationship_code": self.relationship_code, "source_entity_id": self.source_entity_id,
                "target_entity_id": self.target_entity_id, "confidence": self.confidence, "score": self.score,
                "label_coverage": self.label_coverage, "checks": [{"rule": name, "passed": passed} for name, passed in self.checks],
                "explanation": self.explanation, "rule_version": self.rule_version}


@lru_cache(maxsize=1)
def rules() -> tuple[Rule, ...]:
    return tuple(
        Rule(item["ID"], item["Relationship Type"], tuple(item["Evidence / Key Attributes"].split("; ")),
             item["Entity A"], item["Entity B"])
        for item in taxonomy()["relationships"] if item.get("Level") in {"Level 1", "Level 2"}
    )


def _percent(value) -> float | None:
    text = str(value or "")
    match = re.search(r"\d+(?:\.\d+)?", text)
    return float(match.group()) if match and "%" in text else None


def _amount(value) -> float | None:
    match = re.search(r"[\d,]+(?:\.\d+)?", str(value or ""))
    return float(match.group().replace(",", "")) if match else None


def _share(attributes: dict) -> float:
    return _percent(attributes.get("ownership %", attributes.get("holding %"))) or 0.0


def _has_person(parties: list[dict]) -> bool:
    return any(party["type"] == "Person" for party in parties)


CHECKS = {
    "L1-01": (("ownership above 50%", lambda a, p: _share(a) > 50),),
    "L1-02": (("ownership at least 25%", lambda a, p: _share(a) >= 25),),
    "L1-03": (("holding is a positive share", lambda a, p: _share(a) > 0),),
    "L1-04": (("a natural person holds the office", lambda a, p: _has_person(p)),),
    "L1-06": (("guarantee amount is positive", lambda a, p: (_amount(a.get("guarantee amount")) or 0) > 0),),
    "L1-09": (("ownership 50% or less", lambda a, p: 0 < _share(a) <= 50),),
    "L2-05": (("ownership 50% or less", lambda a, p: 0 < _share(a) <= 50),),
}


def _checks(rule: Rule, attributes: dict, parties: list[dict]) -> list[tuple[str, bool]]:
    checks = [(name, bool(test(attributes, parties))) for name, test in CHECKS.get(rule.code, ())]
    if rule.code not in PERSON_ALLOWED:
        checks.append(("both parties are organisations", not _has_person(parties)))
    return checks


def _orientation(rule: Rule, parties: list[dict]) -> tuple[float, bool]:
    """Role agreement with the workbook's Entity A / Entity B, and whether the parties are reversed."""
    first, second = parties[0]["role"], parties[1]["role"]
    if (first, second) == (rule.role_a, rule.role_b):
        return 1.0, False
    if (second, first) == (rule.role_a, rule.role_b):
        return 1.0, True
    if {first, second} & {rule.role_a, rule.role_b}:
        return 0.5, rule.role_a == second or rule.role_b == first
    return 0.0, False


def classify(fact: dict, entities: dict[str, dict], link: dict) -> Classification | None:
    """Pick the relationship type that the fact's evidence best supports, or None."""
    parties = [{"entity_id": party["entity_id"], "role": party["role"],
                "type": entities.get(party["entity_id"], {}).get("entity_type", "")} for party in fact["parties"]]
    attributes = fact["attributes"]
    best = None
    for rule in rules():
        coverage = len(set(rule.labels) & set(attributes)) / len(rule.labels)
        if coverage < MIN_LABEL_COVERAGE:
            continue
        foreign = len(set(attributes) - set(rule.labels)) / max(len(attributes), 1)
        role_score, reversed_ = _orientation(rule, parties)
        checks = _checks(rule, attributes, parties)
        check_score = sum(passed for _, passed in checks) / len(checks) if checks else 1.0
        score = 0.6 * coverage * (1 - 0.5 * foreign) + 0.2 * role_score + 0.2 * check_score
        if best is None or score > best[0]:
            best = (score, coverage, rule, reversed_, checks, role_score)
    if best is None or best[0] < MIN_SCORE:
        return None
    score, coverage, rule, reversed_, checks, role_score = best
    source, target = (parties[1], parties[0]) if reversed_ else (parties[0], parties[1])
    failed = [name for name, passed in checks if not passed]
    confidence = round(score * SENZING_FACTOR.get(link["match_level"], 0.85) * 100, 1)
    explanation = (
        f"{rule.kind}: {coverage:.0%} of the evidence fields ({', '.join(sorted(set(rule.labels) & set(attributes)))}) "
        f"match; roles '{source['role']}' -> '{target['role']}' agree {role_score:.0%} with the workbook; "
        + ("checks passed; " if not failed else f"checks failed: {', '.join(failed)}; ")
        + f"Senzing {link['match_level']} {link['match_key']}."
    )
    return Classification(rule.code, source["entity_id"], target["entity_id"], confidence, round(score, 4),
                          round(coverage, 4), tuple(checks), explanation)
