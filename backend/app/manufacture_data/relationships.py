"""Synthetic two-hop relationship networks for manufactured counterparties.

The generator plans entities and neutral source facts only. Relationships are not created here:
Senzing finds which entities are related from the attributes they hold, and the rules in
`app.relationship_discovery` type them.
"""
from __future__ import annotations

import math
import random
from hashlib import sha256
from datetime import date, datetime, timedelta

from app.configuration.registry import relationship_definition, taxonomy
from app.models import CanonicalEntity, Evidence, Exposure, Relationship, ScoreInputs
from app.scoring.engine import calculate_counterparty
from app.scoring.graph_risk import address_counts, relationship_screening
from app.manufacture_data.relationship_evidence import LEGAL_SUFFIXES, related_name, relationship_attributes
from app.manufacture_data.organization import IDENTITY_KINDS, effective_attributes, organization_record, own_attributes
from app.manufacture_data.sanctions import primary_name, sanctioned_candidates
from app.manufacture_data.synthetic_model import level


# Entities directly connected to a counterparty. Guarantees, the UBO name and the sanctioned director depend on these types.
DIRECT_ENTITIES = (10, 12)
REQUIRED_DIRECT_TYPES = {"L1-01", "L1-02", "L1-04", "L1-06", "L1-07"}


# Entities that are related hold some attributes in common, as they would in real source data. Types backed by
# a business identifier share that identifier (the evidence field named here). Every other type shares contact
# details. Nothing here tells Senzing which entities are related.
SHARED_IDENTIFIER = {
    "L1-05": ("GROUP_ID", "Group ID"), "L1-06": ("FACILITY_ID", "facility ID"),
    "L1-08": ("COLLATERAL_ID", "Collateral ID"), "L1-09": ("JV_AGREEMENT", "JV agreement"),
    "L1-10": ("FACILITY_ID", "Facility ID"), "L2-01": ("VENDOR_ID", "Supplier / buyer ID"),
    "L2-02": ("CUSTOMER_ID", "Customer ID"), "L2-04": ("FACILITY_ID", "facility/security ID"),
    "L2-08": ("VENDOR_ID", "Vendor ID"), "L2-09": ("POLICY_ID", "policy ID"),
    "L2-12": ("BILL_OF_LADING", "bill of lading"), "L2-14": ("PROJECT_ID", "Project ID"),
}
SHARED_ACCOUNTS = {"L2-06": ("Account ID", "counterparty account")}


# Group, ownership and equity relationships also share a website. Other contact-based types share an office and phone.
SHARED_WEBSITE = {"L1-01", "L1-03", "L2-05"}


# How strongly a related company's identity overlaps its parent's. The spread is deliberate, so Senzing reports all
# three outcomes: RESOLVED shares the name and every identifier (one legal entity), POSSIBLY_SAME shares a similar
# name, the office and the phone but keeps its own registration (a likely duplicate), POSSIBLY_RELATED shares only
# what its relationship type implies. Which outcome Senzing reports is still its own decision from these attributes.
TIERS = ("RESOLVED", "POSSIBLY_SAME", "POSSIBLY_RELATED")
MAX_PER_PARENT = 3


def match_tier(ordinal: int, code: str, is_person: bool, listed: bool, taken: dict[str, int], parent_id: str) -> str:
    if code == "L1-11":
        return "RESOLVED"
    tier = "POSSIBLY_RELATED" if is_person or listed else TIERS[ordinal % len(TIERS)]
    if tier != "POSSIBLY_RELATED" and taken.get(f"{parent_id}|{tier}", 0) >= MAX_PER_PARENT:
        return "POSSIBLY_RELATED"
    return tier


def tiered_name(anchor: str, tier: str, country: str, used: set[str]) -> str:
    """A name that reads as the anchor's: a branch of it, or the same business under another legal form."""
    suffix = LEGAL_SUFFIXES[country]
    base = anchor.removesuffix(suffix).rstrip()
    options = ([f"{anchor} (Branch {n})" for n in range(1, 99)] if tier == "RESOLVED"
               else [f"{base} {word} {suffix}" for word in ("Holdings", "Group", "International", "Services", "Trading")])
    name = next((option for option in options if option not in used), f"{anchor} ({len(used)})")
    used.add(name)
    return name


def share_identity(tier: str, child: dict, parent: dict, parent_office: dict, parent_features: list[dict]) -> None:
    if tier == "POSSIBLY_RELATED":
        return
    child["addresses"].append(parent_office)
    child["identifiers"] += (parent_features if tier == "RESOLVED"
                             else [feature for feature in parent_features if "PHONE_NUMBER" in feature])


def share_attributes(code: str, child: dict, parent: dict, attributes: dict, seed: str,
                     parent_office: dict, parent_features: list[dict]) -> None:
    """Give two related entities the attributes that type of relationship has in common.

    Each pair holds its own value (a dedicated office, phone line or mailbox), so no attribute value is
    shared by more than two records. Senzing links a value reliably only when few records hold it.
    """
    if code in SHARED_IDENTIFIER:
        id_type, label = SHARED_IDENTIFIER[code]
        for entity in (child, parent):
            entity["identifiers"].append({"OTHER_ID_TYPE": id_type, "OTHER_ID_NUMBER": attributes[label]})
    elif code in SHARED_ACCOUNTS:
        for label in SHARED_ACCOUNTS[code]:
            for entity in (child, parent):
                entity["identifiers"].append({"ACCOUNT_DOMAIN": "PAYMENTS", "ACCOUNT_NUMBER": attributes[label]})
    elif code == "L1-11":
        # A branch is the head office's own legal entity: same registration, identifiers, office and contacts.
        child["addresses"].append(parent_office)
        child["identifiers"] += parent_features
    else:
        pair = own_attributes(f"shared {seed}", parent.get("country") or child.get("country") or "United Kingdom",
                              int(sha256(seed.encode()).hexdigest()[:16], 16))
        listed = bool(child.get("sanctions_record_id"))
        # A listed entity keeps its sanctions addresses, so it is reached through a phone line only.
        kinds = ["PHONE"] if listed else ["ADDRESS", "PHONE", *(["WEBSITE"] if code in SHARED_WEBSITE else [])]
        for kind in kinds:
            for entity in (child, parent):
                entity["addresses" if kind == "ADDRESS" else "identifiers"].append(pair[kind])


def supplier_fact(record: dict) -> dict:
    """Source fact for the supplier dependency that scoring already uses. It is not drawn in the graph view."""
    relationship, evidence = record["relationship"], record["evidence_record"]
    item = next(entry for entry in taxonomy()["relationships"] if entry["ID"] == relationship["relationship_code"])
    return {"fact_id": f"FACT-{record['company']['id']}-0",
            "relationship_id": relationship["relationship_id"], "evidence_id": evidence["evidence_id"],
            "source_system": evidence["source_system"], "observed_at": evidence["observed_at"],
            "in_graph_view": False,
            "parties": [{"entity_id": relationship["source_entity_id"], "role": item["Entity A"]},
                        {"entity_id": relationship["target_entity_id"], "role": item["Entity B"]}],
            "attributes": dict(evidence["key_attributes"]),
            "measures": {"strength": evidence["confidence"] / 100,
                         "dependency": record["metrics"]["supplier_share"] / 100,
                         "exposure": record["related_exposure"]["ead"], "effective_date": None,
                         "as_of": record["generated_at"][:10]}}


def plan_relationship_network(record: dict, rng: random.Random, *, use_sanctions: bool = False) -> dict:
    """Plan the entities, graph layout and neutral source facts around a counterparty.

    Each fact records what a source system would hold about a pair of entities: the parties and their
    roles, the evidence attributes and the measures. It carries no relationship code or type.
    """
    center = record["company"]["id"]
    name = record["company"]["name"]
    country = record["company"]["country"]
    as_of = date.fromisoformat(record["generated_at"][:10])
    incorporated = datetime.strptime(record["company"]["identity"]["incorporationDate"], "%d %b %Y").date()
    used_names = {name}
    catalog = taxonomy()["relationships"]
    direct_types = [item for item in catalog if item.get("Level") == "Level 1"]
    indirect_types = [item for item in catalog if item.get("Level") == "Level 2"]
    rng.shuffle(direct_types)
    rng.shuffle(indirect_types)
    entities: list[dict] = []
    facts: list[dict] = [supplier_fact(record)]
    nodes = [{"id": center, "label": name, "entityType": "COMPANY", "nodeRole": "Counterparty",
              "riskLevel": record["company"]["riskLevel"], "weight": 1, "level": "LEVEL_1", "x": .5, "y": .5}]
    direct_count = rng.randint(DIRECT_ENTITIES[0], DIRECT_ENTITIES[1])
    guarantee_types = [item for item in direct_types if item["ID"] in {"L1-06", "L1-07"}]
    other_direct_types = [item for item in direct_types if item["ID"] not in {"L1-01", "L1-02", "L1-06", "L1-07", "L1-11"}]
    # There are 11 Level 1 types. With fewer direct entities than that, drop types nothing else needs.
    for item in [item for item in direct_types if item["ID"] not in REQUIRED_DIRECT_TYPES][:max(0, len(direct_types) - direct_count)]:
        direct_types.remove(item)
    extra_count = direct_count - len(direct_types)
    extra_guarantees = min(rng.randint(0, 2), extra_count)
    direct_types += guarantee_types[:extra_guarantees] + (other_direct_types * 2)[:extra_count - extra_guarantees]
    features = organization_record(record["company"])["FEATURES"]
    office = next(feature for feature in features if "ADDR_LINE1" in feature)
    contact = {field: feature[field] for feature in features for field in ("PHONE_NUMBER", "WEBSITE_ADDRESS", "EMAIL_ADDRESS")
               if field in feature}
    # What a branch of the counterparty holds in common with it: its registration, identifiers and contacts.
    parent_features = [feature for feature in features
                       if any(key in IDENTITY_KINDS or key in contact for key in feature)]
    record["entity"].update(addresses=[office])
    by_id = {center: record["entity"]}
    share_attributes("L2-01", record["related_entity"], record["entity"], facts[0]["attributes"], f"{center}-0",
                     office, parent_features)
    sanctioned_person = rng.choice(sanctioned_candidates("PERSON")) if use_sanctions else None
    sanctioned_company = rng.choice(sanctioned_candidates("ORGANIZATION")) if use_sanctions else None
    sanctioned_person_index = next(i for i, item in enumerate(direct_types) if item["ID"] == "L1-04")

    def add_entity(entity_id: str, label: str, is_person: bool, *, sanctions_row: dict | None) -> str:
        if sanctions_row:
            label = primary_name(sanctions_row)
        entity = CanonicalEntity(
            canonical_entity_id=entity_id, legal_name=label,
            entity_type="Person" if is_person else "LegalEntity",
            country=None if sanctions_row else country, provenance="DEMO", data_classification="PUBLIC",
            addresses=sanctions_row["ADDRESSES"] if sanctions_row else [],
            sanctions_record_id=sanctions_row["RECORD_ID"] if sanctions_row else None,
        ).model_dump(mode="json")
        entities.append(entity)
        by_id[entity_id] = entity
        return label

    tiers: dict[str, str] = {}
    taken: dict[str, int] = {}

    def choose_tier(child_id: str, parent_id: str, anchor: str, label: str, item: dict, is_person: bool,
                    listed: bool, ordinal: int) -> str:
        """Pick how closely a new entity matches its parent and, for the close ones, rename it after the parent."""
        tier = match_tier(ordinal, item["ID"], is_person, listed, taken, parent_id)
        tiers[child_id] = tier
        taken[f"{parent_id}|{tier}"] = taken.get(f"{parent_id}|{tier}", 0) + 1
        return label if tier == "POSSIBLY_RELATED" or item["ID"] == "L1-11" else tiered_name(anchor, tier, country, used_names)

    def parent_identity(parent_id: str) -> tuple[dict, list[dict]]:
        if parent_id == center:
            return office, parent_features
        kinds = effective_attributes(by_id[parent_id])
        return kinds["ADDRESS"], [kinds[kind] for kind in (*IDENTITY_KINDS.values(), "PHONE", "WEBSITE", "EMAIL") if kind in kinds]

    def add_fact(source: str, target: str, item: dict, source_name: str,
                 target_name: str, ordinal: int) -> None:
        child_id, parent_id = source, target
        if item["ID"] == "L2-02":
            source, target = target, source
            source_name, target_name = target_name, source_name
        graph_level = item["Level"].upper().replace(" ", "_")
        rel_id = f"REL-{center}-{ordinal}"
        strength = round(rng.uniform(.42, .93), 4)
        dependency = round(rng.uniform(.05, .35) if graph_level == "LEVEL_2"
                           else rng.uniform(.15, .65), 4)
        exposure = round(record["exposure"]["ead"] * dependency, 2)
        effective = max(incorporated, as_of - timedelta(days=rng.randint(90, 2400)))
        reference = f"{center.removeprefix('MFG-')[-8:]}-{ordinal:03d}"
        attributes = relationship_attributes(item, record, source, target, source_name, target_name,
                                             reference, dependency, exposure, effective, rng)
        share_attributes(item["ID"], by_id[child_id], by_id[parent_id], attributes, f"{center}-{ordinal}",
                         office, parent_features)
        if item["ID"] != "L1-11":
            share_identity(tiers[child_id], by_id[child_id], by_id[parent_id], *parent_identity(parent_id))
        facts.append({"fact_id": f"FACT-{center}-{ordinal}",
                      "relationship_id": rel_id, "evidence_id": f"EV-{center}-{ordinal}",
                      "source_system": "SYNTHETIC_GENERATOR", "observed_at": record["generated_at"],
                      "parties": [{"entity_id": source, "role": item["Entity A"]},
                                  {"entity_id": target, "role": item["Entity B"]}],
                      "attributes": attributes,
                      "measures": {"strength": strength, "dependency": dependency, "exposure": exposure,
                                   "effective_date": effective.isoformat(), "as_of": as_of.isoformat()}})

    def unique_name(code: str, anchor_name: str) -> str:
        label = related_name(code, country, anchor_name, rng)
        while label in used_names:
            label = related_name(code, country, anchor_name, rng)
        used_names.add(label)
        return label

    ordinal = 0
    indirect_index = 0
    for i, item in enumerate(direct_types):
        direct_id = f"LINK-{center}-{i + 1}"
        is_person = item["ID"] in {"L1-02", "L1-04"}
        # Repeated corporate roles can belong to different organizations.
        direct_name = unique_name(item["ID"], name)
        sanctions_row = sanctioned_person if i == sanctioned_person_index else None
        direct_name = choose_tier(direct_id, center, name, direct_name, item, is_person, bool(sanctions_row), ordinal + 1)
        direct_name = add_entity(direct_id, direct_name, is_person, sanctions_row=sanctions_row)
        angle = 2 * math.pi * i / direct_count
        nodes.append({"id": direct_id, "label": direct_name,
                      "entityType": "PERSON" if is_person else "COMPANY", "nodeRole": item["Entity A"],
                      "riskLevel": "CRITICAL" if sanctions_row else "MODERATE", "weight": .65, "level": "LEVEL_1",
                      "x": round(.5 + .29 * math.cos(angle), 4),
                      "y": round(.5 + .29 * math.sin(angle), 4)})
        ordinal += 1
        add_fact(direct_id, center, item, direct_name, name, ordinal)
        # Commercial dependencies are generated around company nodes.
        if is_person:
            continue
        second_count = rng.randint(5, 7)
        for j in range(second_count):
            item = indirect_types[indirect_index % len(indirect_types)]
            indirect_index += 1
            second_id = f"LINK-{center}-{i + 1}-{j + 1}"
            second_name = unique_name(item["ID"], direct_name)
            sanctions_row = sanctioned_company if indirect_index == 1 else None
            second_name = choose_tier(second_id, direct_id, direct_name, second_name, item, False, bool(sanctions_row), ordinal + 1)
            second_name = add_entity(second_id, second_name, False, sanctions_row=sanctions_row)
            spoke = angle + (j - (second_count - 1) / 2) * .07
            nodes.append({"id": second_id, "label": second_name,
                          "entityType": "COMPANY",
                          "nodeRole": item["Entity B"] if item["ID"] == "L2-02" else item["Entity A"],
                          "riskLevel": "CRITICAL" if sanctions_row else "MODERATE", "weight": .4, "level": "LEVEL_2",
                          "x": round(.5 + .46 * math.cos(spoke), 4),
                          "y": round(.5 + .46 * math.sin(spoke), 4)})
            ordinal += 1
            add_fact(second_id, direct_id, item, second_name, direct_name, ordinal)

    record.update({"related_entities": entities, "source_facts": facts, "evidence_records": [],
                   "graph_relationships": [], "relationships": [], "related_exposures": [],
                   "graph_data": {"centerId": center, "nodes": nodes, "edges": []}})
    return record


def build_relationship_network(record: dict, discovery: dict, counts: dict[str, int] | None = None) -> dict:
    """Build evidence, relationships, register rows and graph edges from what discovery found."""
    center = record["company"]["id"]
    as_of = date.fromisoformat(record["generated_at"][:10])
    catalog = {item["ID"]: item for item in taxonomy()["relationships"]}
    profiles = {entity["canonical_entity_id"]: entity for entity in
                [record["entity"], *record["related_entities"], *([record["related_entity"]] if record.get("related_entity") else [])]}
    if counts is None:
        counts = address_counts(profiles.values())
    evidence: list[dict] = []
    relationships: list[dict] = []
    register: list[dict] = []
    edges: list[dict] = []
    scored_edges: list[Relationship] = []
    related_exposures: list[dict] = []
    legacy = None
    ubo_name = None

    def provenance(found: dict) -> dict:
        result, link = found["classification"], found["link"]
        return {"method": "SENZING_RULES", "senzing_match_level": link["match_level"],
                "senzing_match_key": link["match_key"], "senzing_errule_code": link.get("errule_code"),
                "rule_version": result.rule_version, "rule_confidence": result.confidence,
                "rule_score": result.score, "label_coverage": result.label_coverage,
                "explanation": result.explanation}

    for found in discovery["relationships"]:
        fact, result = found["fact"], found["classification"]
        item = catalog[result.relationship_code]
        source, target = result.source_entity_id, result.target_entity_id
        source_name, target_name = profiles[source]["legal_name"], profiles[target]["legal_name"]
        kind = item["Relationship Type"]
        graph_level = item["Level"].upper().replace(" ", "_")
        if result.relationship_code == "L1-02":
            ubo_name = source_name
        if not fact.get("in_graph_view", True):
            legacy = found
            continue
        measures = fact["measures"]
        risk_score, risk_factors, risk_workout = relationship_screening(
            profiles[source], profiles[target], counts, result.relationship_code, fact["attributes"], as_of
        )
        evidence.append(Evidence(evidence_id=fact["evidence_id"], source_system=fact["source_system"],
                                 source_record_id=fact["relationship_id"], observed_at=fact["observed_at"],
                                 description=f"{kind}: {source_name} / {target_name} (synthetic).",
                                 key_attributes=fact["attributes"],
                                 confidence=round(measures["strength"] * 100, 2)).model_dump(mode="json"))
        rating = 5 if record.get("risk_profile") == "CRITICAL" and graph_level == "LEVEL_1" and result.relationship_code not in {"L1-01", "L1-02"} else None
        ratings = ({parameter["name"]: rating for parameter in relationship_definition(result.relationship_code)["parameters"]}
                   if rating else {})
        relationship = Relationship(relationship_id=fact["relationship_id"], relationship_code=result.relationship_code,
                                    relationship_category=item["Relationship Category"],
                                    relationship_type=kind, source_entity_id=source,
                                    target_entity_id=target, level_type=graph_level,
                                    parameter_ratings=ratings, relationship_risk_score=risk_score,
                                    evidence_ids=[fact["evidence_id"]], data_sources=[fact["source_system"]],
                                    source_quality=75, data_freshness=100, verification_status=70,
                                    review_status="DEMO", provenance="DEMO", discovery=provenance(found))
        relationships.append(relationship.model_dump(mode="json"))
        if rating:
            connected_id = target if source == center else source
            scored_edges.append(relationship.model_copy(update={"source_entity_id": center, "target_entity_id": connected_id}))
            related_exposures.append(Exposure(exposure_id=f"EXP-{connected_id}", entity_id=connected_id,
                                              ead=record["risk_inputs"]["applicable_limit"],
                                              pd=record["exposure"]["pd"], lgd=record["exposure"]["lgd"],
                                              synthetic=True).model_dump(mode="json"))
        register.append({"relationshipId": fact["relationship_id"], "taxonomyId": f"TX-{result.relationship_code}",
                         "level": graph_level, "category": item["Relationship Category"], "type": kind,
                         "entityA": source, "entityB": target,
                         "definition": item["Relationship Definition / Rule"],
                         "strength": measures["strength"], "riskScore": risk_score, "dependency": measures["dependency"],
                         "exposure": {"amount": measures["exposure"], "currency": "INR", "unit": "Cr"},
                         "riskRelevance": item["Regulatory / Risk Relevance"],
                         "confidence": "HIGH" if measures["strength"] >= .75 else "MEDIUM",
                         "sourceIds": [fact["evidence_id"]], "effectiveDate": measures["effective_date"],
                         "lastRefreshed": as_of.isoformat(), "provenance": "DEMO",
                         "keyAttributes": fact["attributes"], "riskFactors": risk_factors, "riskWorkout": risk_workout,
                         "senzing": {"matchLevel": found["link"]["match_level"], "matchKey": found["link"]["match_key"]},
                         "ruleConfidence": result.confidence})
        edges.append({"id": f"EDGE-{fact['relationship_id']}", "relationshipId": fact["relationship_id"],
                      "from": source, "to": target, "type": kind,
                      "riskLevel": level(risk_score), "riskScore": risk_score})

    if ubo_name:
        record["company"]["identity"]["uboName"] = ubo_name
    else:
        record["company"]["identity"].pop("uboName", None)

    # The supplier dependency that scoring uses is persisted only when Senzing and the rules confirmed it.
    supplier = None
    if legacy:
        fact, result = legacy["fact"], legacy["classification"]
        item = catalog[result.relationship_code]
        provisional = record["relationship"]
        if (provisional and provisional["relationship_code"] == result.relationship_code
                and provisional["source_entity_id"] == result.source_entity_id):
            supplier = Relationship.model_validate(provisional)
        else:
            supplier = Relationship(relationship_id=fact["relationship_id"], relationship_code=result.relationship_code,
                                    relationship_category=item["Relationship Category"],
                                    relationship_type=item["Relationship Type"],
                                    source_entity_id=result.source_entity_id, target_entity_id=result.target_entity_id,
                                    level_type=item["Level"].upper().replace(" ", "_"),
                                    evidence_ids=[fact["evidence_id"]], data_sources=[fact["source_system"]],
                                    source_quality=80, data_freshness=100, verification_status=80,
                                    review_status="DEMO", provenance="DEMO")
        legacy_score, legacy_factors, _ = relationship_screening(
            record["entity"], record["related_entity"], counts, result.relationship_code, fact["attributes"], as_of
        )
        supplier = supplier.model_copy(update={"relationship_risk_score": legacy_score, "discovery": provenance(legacy)})
        record["relationship"] = supplier.model_dump(mode="json")
        record["evidence_record"]["key_attributes"].update(legacy_factors)
    else:
        record["relationship"] = None
        record["evidence_record"] = None

    connected = {center, *(edge["from"] for edge in edges), *(edge["to"] for edge in edges)}
    nodes = [node for node in record["graph_data"]["nodes"] if node["id"] in connected]
    summary = {key: discovery[key] for key in ("unconfirmed", "unclassified", "ancillary", "rule_version")}
    summary["relationship_count"] = len(discovery["relationships"])
    record.update({"evidence_records": evidence, "graph_relationships": relationships, "relationships": register,
                   "related_exposures": related_exposures, "discovery": summary,
                   "graph_data": {"centerId": center, "nodes": nodes, "edges": edges}})
    if scored_edges:
        inputs = ScoreInputs.model_validate(record["risk_inputs"])
        inputs.connected_stress.update({edge.target_entity_id: (98, 98, 98) for edge in scored_edges})
        eads = {exposure["entity_id"]: exposure["ead"] for exposure in related_exposures}
        edges_scored = list(scored_edges)
        if supplier:
            edges_scored.insert(0, supplier)
            eads[record["related_entity"]["canonical_entity_id"]] = record["related_exposure"]["ead"]
        assessment = calculate_counterparty(inputs, edges_scored, eads)
        risk = assessment["final_risk"]
        record["risk_inputs"] = inputs.model_dump(mode="json")
        record["risk"] = risk
        record["network_risk_score"] = assessment["network_risk_score"]
        record["company"]["riskScore"] = risk["score"]
        record["company"]["riskLevel"] = level(risk["score"])
        nodes[0]["riskLevel"] = record["company"]["riskLevel"]
    return record
