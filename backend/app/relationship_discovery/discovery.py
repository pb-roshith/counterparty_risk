"""Turn Senzing's related-record links plus stored source facts into typed relationships."""
from __future__ import annotations

import re
from itertools import combinations

from app.relationship_discovery.rules import RULE_VERSION, classify

# Match-key tokens that Senzing reports for shared attributes, mapped to the workbook's ancillary types.
ANCILLARY_CODES = {"ADDRESS": "A-01", "PHONE": "A-03", "WEBSITE": "A-04", "EMAIL": "A-05",
                   "TAX_ID": "A-06", "LEI_NUMBER": "A-07", "ACCT_NUM": "A-08"}
LEVEL_RANK = {"RESOLVED": 0, "POSSIBLY_SAME": 1, "POSSIBLY_RELATED": 2}


def ancillary_codes(match_key: str) -> list[str]:
    return [ANCILLARY_CODES[token] for token in re.findall(r"\+([A-Z_]+)", match_key) if token in ANCILLARY_CODES]


def _entities(record: dict) -> dict[str, dict]:
    people = [record["entity"], *record.get("related_entities", [])]
    if record.get("related_entity"):
        people.append(record["related_entity"])
    return {entity["canonical_entity_id"]: entity for entity in people}


def discover_relationships(record: dict, links: list[dict]) -> dict:
    """Type every Senzing-confirmed pair that has source evidence.

    `links` are Senzing record pairs: {"a", "b", "match_level", "match_key", "errule_code"}. A fact whose
    parties Senzing did not relate is not turned into a relationship. A Senzing link without evidence is
    kept only as an ancillary candidate (shared address, phone and so on) for analyst review.
    """
    entities = _entities(record)
    by_pair: dict[frozenset, dict] = {}
    for link in sorted(links, key=lambda item: LEVEL_RANK.get(item["match_level"], 3)):
        by_pair.setdefault(frozenset((link["a"], link["b"])), link)
    found, unconfirmed, unclassified = [], [], []
    for fact in record.get("source_facts", []):
        pair = frozenset(party["entity_id"] for party in fact["parties"])
        link = by_pair.get(pair)
        if link is None:
            unconfirmed.append({"fact_id": fact["fact_id"], "reason": "Senzing did not relate these entities"})
            continue
        result = classify(fact, entities, link)
        if result is None:
            unclassified.append({"fact_id": fact["fact_id"], "reason": "The evidence does not support any relationship type",
                                 "senzing_match_key": link["match_key"]})
            continue
        found.append({"fact": fact, "classification": result, "link": link})
    evidenced = {frozenset(party["entity_id"] for party in fact["parties"]) for fact in record.get("source_facts", [])}
    pairs_by_code: dict[str, list[frozenset]] = {}
    for pair, link in by_pair.items():
        if pair not in evidenced and pair <= entities.keys() and len(pair) == 2:
            for code in ancillary_codes(link["match_key"]):
                pairs_by_code.setdefault(code, []).append(pair)
    return {"relationships": found, "unconfirmed": unconfirmed, "unclassified": unclassified,
            "ancillary": [{"code": code, "entities": members}
                          for code in sorted(pairs_by_code) for members in _clusters(pairs_by_code[code])],
            "rule_version": RULE_VERSION}


def _clusters(pairs: list[frozenset]) -> list[list[str]]:
    """Entities that share one attribute form a cluster, so store the cluster, not every pair."""
    parent: dict[str, str] = {}

    def find(item: str) -> str:
        parent.setdefault(item, item)
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for pair in pairs:
        left, right = sorted(pair)
        parent[find(left)] = find(right)
    groups: dict[str, list[str]] = {}
    for item in parent:
        groups.setdefault(find(item), []).append(item)
    return sorted(sorted(members) for members in groups.values() if len(members) > 1)


IDENTITY_TOKENS = {"NATIONAL_ID", "TAX_ID", "LEI_NUMBER", "DUNS_NUMBER"}


def _name_stem(payload: dict) -> list[str]:
    name = next((feature.get("NAME_ORG") or feature.get("NAME_FULL") for feature in payload["FEATURES"]
                 if feature.get("NAME_ORG") or feature.get("NAME_FULL")), "")
    return name.casefold().split()[:2]


def offline_match_level(shared: list[str], similar_names: bool) -> str:
    if IDENTITY_TOKENS <= set(shared) and similar_names:
        return "RESOLVED"
    if similar_names and (IDENTITY_TOKENS & set(shared) or {"ADDRESS", "PHONE"} <= set(shared)):
        return "POSSIBLY_SAME"
    return "POSSIBLY_RELATED"


def shared_feature_links(payloads: dict[str, dict]) -> list[dict]:
    """Offline stand-in for Senzing candidate generation, used by tests and local demos.

    Production calls Senzing. This links two records exactly when they hold the same value of an indexed
    attribute, reporting the same kind of match key Senzing does. Sharing every identity attribute (registration
    number, tax ID, LEI, DUNS) under a similar name is a resolved match, sharing some of them, or an office and a
    phone, under a similar name a possible match, and anything else a possible relation.
    """
    def keys(payload: dict) -> dict[str, set]:
        indexed: dict[str, set] = {}

        def add(token: str, value) -> None:
            indexed.setdefault(token, set()).add(value)

        for feature in payload["FEATURES"]:
            if "ADDR_LINE1" in feature:
                add("ADDRESS", "".join(char for char in " ".join(str(feature.get(field, "")) for field in (
                    "ADDR_LINE1", "ADDR_LINE2", "ADDR_CITY", "ADDR_POSTAL_CODE", "ADDR_COUNTRY")).casefold() if char.isalnum()))
            elif "ADDR_FULL" in feature:
                add("ADDRESS", "".join(char for char in feature["ADDR_FULL"].casefold() if char.isalnum()))
            elif "OTHER_ID_NUMBER" in feature and feature.get("OTHER_ID_TYPE") != "OPEN-SANCTIONS":
                add("OTHER_ID", (feature.get("OTHER_ID_TYPE"), feature["OTHER_ID_NUMBER"]))
            elif "ACCOUNT_NUMBER" in feature:
                add("ACCT_NUM", (feature.get("ACCOUNT_DOMAIN"), feature["ACCOUNT_NUMBER"]))
            elif "NATIONAL_ID_NUMBER" in feature:
                add("NATIONAL_ID", (feature["NATIONAL_ID_NUMBER"], feature.get("NATIONAL_ID_COUNTRY")))
            elif "TAX_ID_NUMBER" in feature:
                add("TAX_ID", (feature["TAX_ID_NUMBER"], feature.get("TAX_ID_COUNTRY")))
            for field, token in (("PHONE_NUMBER", "PHONE"), ("WEBSITE_ADDRESS", "WEBSITE"), ("EMAIL_ADDRESS", "EMAIL"),
                                 ("LINKEDIN", "LINKEDIN"), ("LEI_NUMBER", "LEI_NUMBER"), ("DUNS_NUMBER", "DUNS_NUMBER")):
                if field in feature:
                    add(token, feature[field])
        return indexed

    indexed = {record_id: keys(payload) for record_id, payload in payloads.items()}
    links = []
    for left, right in combinations(sorted(indexed), 2):
        shared = sorted(token for token in indexed[left] if indexed[left][token] & indexed[right].get(token, set()))
        if shared:
            links.append({"a": left, "b": right,
                          "match_level": offline_match_level(shared, _name_stem(payloads[left]) == _name_stem(payloads[right])),
                          "match_key": "".join(f"+{token}" for token in shared), "errule_code": "OFFLINE"})
    return links
