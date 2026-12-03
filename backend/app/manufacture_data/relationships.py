"""Synthetic two-hop relationship networks for manufactured counterparties."""
from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta

from app.configuration.registry import relationship_definition, taxonomy
from app.models import CanonicalEntity, Evidence, Exposure, Relationship, ScoreInputs
from app.scoring.engine import calculate_counterparty
from app.manufacture_data.relationship_evidence import related_name, relationship_attributes
from app.manufacture_data.synthetic_model import level


def attach_relationship_network(record: dict, rng: random.Random) -> dict:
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
    evidence: list[dict] = []
    relationships: list[dict] = []
    register: list[dict] = []
    nodes = [{"id": center, "label": name, "entityType": "COMPANY", "nodeRole": "Counterparty",
              "riskLevel": record["company"]["riskLevel"], "weight": 1, "level": "LEVEL_1", "x": .5, "y": .5}]
    edges: list[dict] = []
    scored_edges: list[Relationship] = []
    related_exposures: list[dict] = []
    direct_count = rng.randint(15, 20)
    extra_guarantees = rng.randint(0, 2)
    guarantee_types = [item for item in direct_types if item["ID"] in {"L1-06", "L1-07"}]
    other_direct_types = [item for item in direct_types if item["ID"] not in {"L1-01", "L1-02", "L1-06", "L1-07", "L1-11"}]
    extra_direct_count = direct_count - len(direct_types) - extra_guarantees
    direct_types += guarantee_types[:extra_guarantees] + (other_direct_types * 2)[:extra_direct_count]

    def add_link(source: str, target: str, item: dict, source_name: str,
                 target_name: str, ordinal: int) -> None:
        code = item["ID"]
        kind = item["Relationship Type"]
        graph_level = item["Level"].upper().replace(" ", "_")
        if code == "L2-02":
            source, target = target, source
            source_name, target_name = target_name, source_name
        description = f"{kind}: {source_name} / {target_name} (synthetic)."
        rel_id = f"REL-{center}-{ordinal}"
        evidence_id = f"EV-{center}-{ordinal}"
        strength = round(rng.uniform(.42, .93), 4)
        dependency = round(rng.uniform(.05, .35) if graph_level == "LEVEL_2"
                           else rng.uniform(.15, .65), 4)
        exposure = round(record["exposure"]["ead"] * dependency, 2)
        effective = max(incorporated, as_of - timedelta(days=rng.randint(90, 2400)))
        reference = f"{center.removeprefix('MFG-')[-8:]}-{ordinal:03d}"
        attributes = relationship_attributes(item, record, source, target, source_name, target_name,
                                             reference, dependency, exposure, effective, rng)
        evidence.append(Evidence(evidence_id=evidence_id, source_system="SYNTHETIC_GENERATOR",
                                 source_record_id=rel_id, observed_at=record["generated_at"],
                                 description=description, key_attributes=attributes,
                                 confidence=round(strength * 100, 2)).model_dump(mode="json"))
        rating = 5 if record.get("risk_profile") == "CRITICAL" and graph_level == "LEVEL_1" and code not in {"L1-01", "L1-02"} else None
        ratings = ({parameter["name"]: rating for parameter in relationship_definition(code)["parameters"]}
                   if rating else {})
        relationship = Relationship(relationship_id=rel_id, relationship_code=code,
                                           relationship_category=item["Relationship Category"],
                                           relationship_type=kind, source_entity_id=source,
                                           target_entity_id=target, level_type=graph_level,
                                           parameter_ratings=ratings,
                                           evidence_ids=[evidence_id], data_sources=["SYNTHETIC_GENERATOR"],
                                           source_quality=75, data_freshness=100, verification_status=70,
                                           review_status="DEMO", provenance="DEMO")
        relationships.append(relationship.model_dump(mode="json"))
        if rating:
            connected_id = target if source == center else source
            scored_edges.append(relationship.model_copy(update={"source_entity_id": center, "target_entity_id": connected_id}))
            related_exposures.append(Exposure(exposure_id=f"EXP-{connected_id}", entity_id=connected_id,
                                             ead=record["risk_inputs"]["applicable_limit"],
                                             pd=record["exposure"]["pd"], lgd=record["exposure"]["lgd"],
                                             synthetic=True).model_dump(mode="json"))
        register.append({"relationshipId": rel_id, "taxonomyId": f"TX-{code}", "level": graph_level,
                         "category": item["Relationship Category"], "type": kind,
                         "entityA": source, "entityB": target,
                         "definition": item["Relationship Definition / Rule"],
                         "strength": strength, "dependency": dependency,
                         "exposure": {"amount": exposure,
                                      "currency": "INR", "unit": "Cr"},
                         "riskRelevance": item["Regulatory / Risk Relevance"],
                         "confidence": "HIGH" if strength >= .75 else "MEDIUM",
                         "sourceIds": [evidence_id], "effectiveDate": effective.isoformat(),
                         "lastRefreshed": as_of.isoformat(), "provenance": "DEMO",
                         "keyAttributes": attributes})
        edges.append({"id": f"EDGE-{rel_id}", "relationshipId": rel_id,
                      "from": source, "to": target, "type": kind,
                      "riskLevel": "MODERATE", "strength": strength})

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
        if item["ID"] == "L1-02":
            record["company"]["identity"]["uboName"] = direct_name
        entities.append(CanonicalEntity(canonical_entity_id=direct_id, legal_name=direct_name,
                                        entity_type="Person" if is_person else "LegalEntity",
                                        country=country, provenance="DEMO",
                                        data_classification="PUBLIC").model_dump(mode="json"))
        angle = 2 * math.pi * i / direct_count
        nodes.append({"id": direct_id, "label": direct_name,
                      "entityType": "PERSON" if is_person else "COMPANY", "nodeRole": item["Entity A"],
                      "riskLevel": "MODERATE", "weight": .65, "level": "LEVEL_1",
                      "x": round(.5 + .29 * math.cos(angle), 4),
                      "y": round(.5 + .29 * math.sin(angle), 4)})
        ordinal += 1
        add_link(direct_id, center, item, direct_name, name, ordinal)
        # Commercial dependencies are generated around company nodes.
        if is_person:
            continue
        second_count = rng.randint(5, 7)
        for j in range(second_count):
            item = indirect_types[indirect_index % len(indirect_types)]
            indirect_index += 1
            second_id = f"LINK-{center}-{i + 1}-{j + 1}"
            second_name = unique_name(item["ID"], direct_name)
            entities.append(CanonicalEntity(canonical_entity_id=second_id, legal_name=second_name,
                                            entity_type="LegalEntity", country=country, provenance="DEMO",
                                            data_classification="PUBLIC").model_dump(mode="json"))
            spoke = angle + (j - (second_count - 1) / 2) * .07
            nodes.append({"id": second_id, "label": second_name,
                          "entityType": "COMPANY",
                          "nodeRole": item["Entity B"] if item["ID"] == "L2-02" else item["Entity A"],
                          "riskLevel": "MODERATE", "weight": .4, "level": "LEVEL_2",
                          "x": round(.5 + .46 * math.cos(spoke), 4),
                          "y": round(.5 + .46 * math.sin(spoke), 4)})
            ordinal += 1
            add_link(second_id, direct_id, item, second_name, direct_name, ordinal)

    record.update({"related_entities": entities, "evidence_records": evidence,
                   "graph_relationships": relationships, "relationships": register,
                   "related_exposures": related_exposures,
                   "graph_data": {"centerId": center, "nodes": nodes, "edges": edges}})
    if scored_edges:
        inputs = ScoreInputs.model_validate(record["risk_inputs"])
        inputs.connected_stress.update({edge.target_entity_id: (98, 98, 98) for edge in scored_edges})
        legacy = Relationship.model_validate(record["relationship"])
        eads = {record["related_entity"]["canonical_entity_id"]: record["related_exposure"]["ead"]}
        eads.update({exposure["entity_id"]: exposure["ead"] for exposure in related_exposures})
        assessment = calculate_counterparty(inputs, [legacy, *scored_edges], eads)
        risk = assessment["final_risk"]
        record["risk_inputs"] = inputs.model_dump(mode="json")
        record["risk"] = risk
        record["network_risk_score"] = assessment["network_risk_score"]
        record["company"]["riskScore"] = risk["score"]
        record["company"]["riskLevel"] = level(risk["score"])
        nodes[0]["riskLevel"] = record["company"]["riskLevel"]
    return record
