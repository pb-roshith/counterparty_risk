"""Re-derive stored scores after an analyst edits the formulas."""
from __future__ import annotations

from app.manufacture_data.indicators import generate_indicators
from app.manufacture_data.synthetic_model import (COMPONENT_CATEGORIES, level, make_risk_cards, make_risk_drivers,
                                                  score_categories)


def recalculate_all(services, risk_summary) -> int:
    """Recompute category cards, indicators and overall scores for every stored counterparty.

    `risk_summary(entity_id, services)` is the live network/overall calculation.
    """
    count = 0
    for record in services.metadata.manufactured_counterparties():
        entity_id = record["entity"]["canonical_entity_id"]
        metrics = record.get("metrics")
        if not metrics or entity_id not in services.risk_inputs:
            continue
        categories = score_categories(metrics)
        components = {name: round(sum(categories[key]["score"] for key in keys) / len(keys), 2)
                      for name, keys in COMPONENT_CATEGORIES.items()}
        inputs = services.risk_inputs[entity_id].model_copy(update=components)
        services.risk_inputs[entity_id] = inputs
        indicators = generate_indicators(record)
        # Store the new category scores first: the overall score may point a term at one of them.
        services.metadata.update_derived(entity_id, record["company"], {
            "risk_inputs": inputs.model_dump(mode="json"), "category_scores": categories,
            "risks": make_risk_cards(categories, record["generated_at"]), "risk_drivers": make_risk_drivers(categories)}, indicators)
        summary = risk_summary(entity_id, services)
        final = summary["final_risk"]
        company = {**record["company"], "riskScore": final["score"], "riskLevel": level(final["score"])}
        systemic = .5 * categories["Exposure"]["score"] + .3 * categories["Sector"]["score"] + .2 * categories["Operational"]["score"]
        company["criticality"] = {**company.get("criticality", {}),
                                  "bankRelationshipCriticality": level(categories["Exposure"]["score"]),
                                  "sectorCriticality": level(categories["Sector"]["score"]),
                                  "operationalCriticality": level(categories["Operational"]["score"]),
                                  "systemicImportance": level(systemic),
                                  "substitutability": level(categories["Supplier"]["score"])}
        risk = {"risk": final, "risk_inputs": inputs.model_dump(mode="json"), "category_scores": categories,
                "risks": make_risk_cards(categories, record["generated_at"]), "risk_drivers": make_risk_drivers(categories),
                "network_risk_score": summary["network_risk_score"]}
        services.metadata.update_derived(entity_id, company, risk, indicators)
        count += 1
    return count
