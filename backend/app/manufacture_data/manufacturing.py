"""Synthetic counterparty fixtures for local demonstrations only."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.configuration.decision_models import run_model
from app.configuration.formulas import param
from app.configuration.registry import methodology, taxonomy
from app.exposure.service import expected_loss
from app.models import CanonicalEntity, Evidence, Exposure, Relationship, ScoreInputs
from app.scoring.engine import suggest_parameter_rating
from app.scoring.graph_risk import address_counts
from app.manufacture_data.synthetic_model import MODEL_VERSION, calculate_all_scores, level, make_risk_cards, make_risk_drivers, net_exposure, path_risk_score, score_categories, systemic_importance
from app.manufacture_data.relationship_evidence import LEGAL_SUFFIXES, related_name, relationship_attributes
from app.manufacture_data.relationships import build_relationship_network, plan_relationship_network
from app.manufacture_data.exposure_assets import enrich_record
from app.manufacture_data.indicators import generate_indicators, generate_previous_inputs
from app.manufacture_data.organization import registration_number, senzing_records, synthetic_lei
from app.relationship_discovery.discovery import discover_relationships, shared_feature_links

PREFIXES = ("Aster", "Banyan", "Cedar", "Delta", "Evergreen", "Falcon", "Granite", "Harbor", "Indigo", "Juniper")
NAME_MODIFIERS = ("Bridge", "Crest", "Field", "Gate", "Hill", "Point", "Quay", "Ridge", "Vale", "West")
SECTORS = (("Infrastructure & Construction", "Civil Engineering"), ("Energy & Utilities", "Power Generation"),
           ("Transport & Logistics", "Freight Transport"), ("Healthcare", "Pharmaceuticals"),
           ("Manufacturing", "Industrial Equipment"), ("Consumer Staples", "Food Processing"))
COUNTRIES = ("India", "Singapore", "United Kingdom", "United Arab Emirates")
SECTOR_SUFFIX = {"Infrastructure & Construction": "Infrastructure", "Energy & Utilities": "Energy",
                 "Transport & Logistics": "Logistics", "Healthcare": "Pharma",
                 "Manufacturing": "Industries", "Consumer Staples": "Foods"}


# Indicative annual revenue per employee in INR crore, by business model.
REVENUE_PER_EMPLOYEE = {
    "Infrastructure & Construction": (.45, 1.4), "Energy & Utilities": (2, 6),
    "Transport & Logistics": (.35, 1.2), "Healthcare": (.65, 2),
    "Manufacturing": (.55, 1.8), "Consumer Staples": (.7, 2.5),
}


def plan_counterparties(count: int) -> tuple[str, list[dict]]:
    """Generate counterparties with their entities and neutral source facts, but no relationships yet.

    Relationships come from Senzing links and the rules in `app.relationship_discovery`, then
    `finalize_counterparty` completes each record.
    """
    if not 1 <= count <= 1000:
        raise ValueError("Count must be between 1 and 1000")
    batch_id = uuid4().hex
    rng = random.SystemRandom()
    profile_offset = rng.randrange(3)
    now = datetime.now(timezone.utc)
    records = []
    company_names = set()
    for index in range(count):
        risk_profile = ("LOW", "MODERATE", "CRITICAL")[(index + profile_offset) % 3]
        entity_id = f"MFG-{uuid4().hex[:16].upper()}"
        sector, industry = rng.choice(SECTORS)
        country = rng.choice(COUNTRIES)
        while True:
            brand = f"{rng.choice(PREFIXES)}{rng.choice(NAME_MODIFIERS).lower()}"
            name = f"{brand} {SECTOR_SUFFIX[sector]} {LEGAL_SUFFIXES[country]}"
            if name not in company_names:
                company_names.add(name)
                break
        incorporated = datetime(rng.randint(1995, 2022), rng.randint(1, 12), rng.randint(1, 28))
        identity_digits = int(entity_id.removeprefix("MFG-"), 16)
        key = risk_profile.lower()
        by_profile = lambda var: param(f"gen.{var}.{key}")
        revenue = rng.randint(int(param("gen.revenue.min")), int(param("gen.revenue.max")))
        def scale(value: float, factor: float) -> float:
            return run_model("synthetic-inputs", operation="scale", value=value, factor=factor)

        assets = round(scale(revenue, rng.uniform(param("gen.assets.min"), param("gen.assets.max"))), 2)
        liabilities = round(scale(assets, rng.uniform(param("gen.liabilities.min"), param("gen.liabilities.max"))), 2)
        sizing_debt = scale(liabilities, rng.uniform(param("gen.debt_sizing.min"), param("gen.debt_sizing.max")))
        ead_upper = run_model("synthetic-inputs", operation="ead-upper-bound", maximum=param("gen.ead.max"),
                              sizing_debt=sizing_debt)
        ead = round(rng.uniform(param("gen.ead.min"), ead_upper), 2)
        debt = round(scale(liabilities, by_profile("debt")), 2)
        factors = {name: by_profile(name) for name in ("cash", "ebitda", "short_term_debt", "collateral_market_value",
                                                       "limit", "legal_claims")}
        generated = run_model("synthetic-inputs", operation="profile", revenue=revenue, assets=assets, liabilities=liabilities,
                              ead=ead, debt=debt, moderate=key == "moderate", factors=factors,
                              leverage_floor=param("gen.ebitda.leverage_floor"))
        generated = {name: round(value, 2) for name, value in generated.items()}
        collateral_market_value = generated["collateral_market_value"]
        collateral_haircut = by_profile("collateral_haircut")
        eligible = run_model("exposure", operation="eligible-collateral",
                             market_value=collateral_market_value, haircut=collateral_haircut)
        collateral = round(eligible, 2)
        pd, lgd = by_profile("pd"), by_profile("lgd")
        direct = ("interest_cover", "covenant_headroom", "current_ratio", "incident_rate", "critical_dependency",
                  "owner_share", "ownership_complexity", "supplier_share", "replacement_months", "customer_revenue_share",
                  "overdue_receivables_share", "open_case_index", "country_risk_index", "sector_stress_index")
        metrics = {
            "ead": ead, "revenue": revenue, "assets": assets, "debt": debt,
            **generated, "collateral": collateral, "pd": pd, "lgd": lgd,
            **{name: by_profile(name) for name in direct},
            "connected_exposure": 0, "dependency_score": 0,
            "collateral_haircut": collateral_haircut,
        }
        cash, ebitda = generated["cash"], generated["ebitda"]
        money = lambda amount: {"amount": round(amount, 2), "currency": "INR", "unit": "Cr"}
        company = {
            "id": entity_id, "entityType": "COMPANY", "name": name, "country": country,
            "riskLevel": "UNKNOWN", "riskScore": 0, "provenance": "DEMO",
            "customerId": f"CP-{identity_digits % 10**12:012d}", "isBankClient": True,
            "bankRelationship": rng.choice(("Borrower", "Borrower and Depositor", "Borrower and Treasury Client")),
            "lastUpdated": now.date().isoformat(),
            "identity": {"legalName": name, "registrationNumber": registration_number(country, incorporated, identity_digits),
                         "lei": synthetic_lei(identity_digits), "country": country, "industry": industry,
                         "sector": sector, "incorporationDate": incorporated.strftime("%d %b %Y"),
                         "listing": "PRIVATE"},
            "businessProfile": {"revenue": money(revenue), "ebitda": money(ebitda), "totalAssets": money(assets),
                                "totalLiabilities": money(liabilities), "debt": money(debt), "cash": money(cash),
                                "employees": round(revenue / rng.uniform(*REVENUE_PER_EMPLOYEE[sector])), "fiscalYear": str(now.year)},
            "criticality": {"bankRelationshipCriticality": "UNKNOWN", "sectorCriticality": "UNKNOWN",
                            "operationalCriticality": "UNKNOWN", "systemicImportance": "UNKNOWN", "substitutability": "UNKNOWN"},
        }
        entity = CanonicalEntity(canonical_entity_id=entity_id, legal_name=name, country=country,
                                 industry=industry, registration_number=company["identity"]["registrationNumber"],
                                 provenance="DEMO", data_classification="PUBLIC", source_record_ids=[f"SYN-{batch_id}-{index}"])
        exposure = Exposure(exposure_id=f"EXP-{entity_id}", entity_id=entity_id, ead=ead, pd=pd, lgd=lgd,
                            synthetic=True, source_record_id=f"SYN-{batch_id}-{index}")
        record = {"batch_id": batch_id, "risk_profile": risk_profile,
                        "entity": entity.model_dump(mode="json"), "company": company,
                        "exposure": exposure.model_dump(mode="json"), "risk_inputs": {},
                        "risk": {}, "category_scores": {}, "risks": [], "risk_drivers": [],
                        "category_model_version": MODEL_VERSION, "metrics": metrics,
                        "collateral": money(collateral), "net_exposure": money(net_exposure(ead, collateral)),
                        "collateral_market_value": money(collateral_market_value), "collateral_haircut": collateral_haircut,
                        "recovery": {}, "estimated_recovery": money(0),
                        "expected_credit_loss": round(expected_loss(exposure), 4),
                        "relationships": [], "evidence": [], "actions": [], "early_warnings": [],
                        "methodology_version": methodology()["version"], "generated_at": now.isoformat(),
                        "provenance": "DEMO", "synthetic_data": True}
        records.append(plan_relationship_network(
            _attach_synthetic_dependency(record, rng), rng, use_sanctions=index < count // 2
        ))
    return batch_id, records


def finalize_counterparty(record: dict, links: list[dict], rng: random.Random | None = None,
                          *, counts: dict[str, int] | None = None) -> dict:
    """Complete a planned record from the Senzing links found for it.

    Relationships, evidence, graph edges and everything derived from them are built only from pairs
    Senzing related and the rules could type.
    """
    rng = rng or random.SystemRandom()
    generated = enrich_record(build_relationship_network(record, discover_relationships(record, links), counts), rng)
    _apply_path_risk(generated)
    generated["early_warning_previous_inputs"] = generate_previous_inputs(generated, rng)
    generated["early_warning_indicators"] = generate_indicators(generated, rng)
    return generated


def _apply_path_risk(record: dict) -> None:
    """Feed the edge risk scores into the Contagion category.

    Each counterparty → Level 1 → Level 2 path scores the mean of its two edge scores. The exposure-weighted
    average over all paths is the `path_risk_score` input of the Contagion formula.
    """
    score = path_risk_score(record)
    if score is None:
        return
    metrics = record["metrics"]
    metrics["path_risk_score"] = score
    categories = score_categories(metrics)
    record.update(category_scores=categories, risks=make_risk_cards(categories, record["generated_at"]),
                  risk_drivers=make_risk_drivers(categories))


def generate_counterparties(count: int) -> tuple[str, list[dict]]:
    """Plan and complete counterparties without a Senzing engine.

    Candidate links come from `shared_feature_links`, a stand-in that relates records sharing an
    indexed attribute. The API uses Senzing for this step instead.
    """
    batch_id, plans = plan_counterparties(count)
    entries = [senzing_records(plan) for plan in plans]
    counts = address_counts(entity for network in entries for entity, _ in network)
    records = [finalize_counterparty(plan, shared_feature_links({payload["RECORD_ID"]: payload
                                                                for _, payload in network}), counts=counts)
               for plan, network in zip(plans, entries, strict=True)]
    return batch_id, records


def _attach_synthetic_dependency(record: dict, rng: random.Random) -> dict:
    """Create a visible synthetic supplier link and recalculate all derived scores."""
    company = record["company"]
    entity_id = company["id"]
    related_id = f"LINK-{entity_id}"
    metrics = record["metrics"]
    ead = record["exposure"]["ead"]
    profile = str(record.get("risk_profile") or "MODERATE").lower()
    metrics["connected_exposure"] = round(run_model("synthetic-inputs", operation="scale", value=ead,
                                                       factor=param(f"gen.connected_exposure.{profile}")), 2)
    metrics["dependency_score"] = param(f"gen.dependency_score.{profile}")
    if metrics.get("incident_rate", 0) == 0:
        metrics["incident_rate"] = round(rng.uniform(5, 75), 2)
    if metrics.get("critical_dependency", 0) == 0:
        metrics["critical_dependency"] = round(rng.uniform(10, 85), 2)
    if metrics.get("owner_share", 0) == 0:
        metrics["owner_share"] = round(rng.uniform(15, 80), 2)
    if metrics.get("ownership_complexity", 0) == 0:
        metrics["ownership_complexity"] = round(rng.uniform(5, 70), 2)
    if metrics.get("legal_claims", 0) == 0:
        metrics["legal_claims"] = round(metrics["revenue"] * rng.uniform(.01, .20), 2)
    if metrics.get("open_case_index", 0) == 0:
        metrics["open_case_index"] = round(rng.uniform(5, 70), 2)
    if metrics.get("supplier_share", 0) == 0:
        metrics["supplier_share"] = round(rng.uniform(15, 75), 2)
    name = related_name("L2-01", company["country"], company["name"], rng)
    related_entity = CanonicalEntity(canonical_entity_id=related_id, legal_name=name, entity_type="Supplier",
                                      country=company["country"], provenance="DEMO", data_classification="PUBLIC")
    related_exposure = Exposure(exposure_id=f"EXP-{related_id}", entity_id=related_id,
                                ead=metrics["connected_exposure"], pd=record["exposure"]["pd"],
                                lgd=record["exposure"]["lgd"], synthetic=True)
    supplier_type = next(item for item in taxonomy()["relationships"] if item["ID"] == "L2-01")
    as_of = datetime.fromisoformat(record["generated_at"]).date()
    incorporated = datetime.strptime(company["identity"]["incorporationDate"], "%d %b %Y").date()
    effective = max(incorporated, as_of - timedelta(days=rng.randint(90, 1460)))
    attributes = relationship_attributes(
        supplier_type, record, related_id, entity_id, name, company["name"],
        f"{entity_id[-8:]}-000", metrics["supplier_share"] / 100, related_exposure.ead, effective, rng,
    )
    evidence_id = f"EV-{entity_id}"
    evidence = Evidence(evidence_id=evidence_id, source_system="SYNTHETIC_GENERATOR",
                        source_record_id=entity_id, observed_at=record["generated_at"],
                        description=f"{name} supplies {company['name']} (synthetic).",
                        key_attributes=attributes, confidence=80)
    ratings = {
        "Purchase dependency": suggest_parameter_rating("L2-01", "Purchase dependency", metrics["supplier_share"])["rating"],
        "Supplier replacement time": suggest_parameter_rating("L2-01", "Supplier replacement time", metrics["replacement_months"])["rating"],
        "Production dependency": suggest_parameter_rating("L2-01", "Production dependency", metrics["dependency_score"])["rating"],
    }
    relationship = Relationship(relationship_id=f"REL-{entity_id}", relationship_code=supplier_type["ID"],
                                relationship_category=supplier_type["Relationship Category"],
                                relationship_type=supplier_type["Relationship Type"],
                                source_entity_id=entity_id, target_entity_id=related_id, level_type="LEVEL_2",
                                parameter_ratings=ratings, evidence_ids=[evidence_id],
                                data_sources=["SYNTHETIC_GENERATOR"], source_quality=80, data_freshness=100,
                                verification_status=80, review_status="DEMO", provenance="DEMO",
                                dependency_key=related_id)
    assessment = calculate_all_scores(metrics, relationship, related_exposure.ead)
    metrics = assessment["metrics"]
    category_scores = assessment["category_scores"]
    inputs = assessment["risk_inputs"]
    risk = assessment["overall_risk"]
    company["riskScore"] = risk["score"]
    company["riskLevel"] = level(risk["score"])
    systemic_score = systemic_importance(category_scores)
    company["criticality"] = {"bankRelationshipCriticality": level(category_scores["Exposure"]["score"]),
                              "sectorCriticality": level(category_scores["Sector"]["score"]),
                              "operationalCriticality": level(category_scores["Operational"]["score"]),
                              "systemicImportance": level(systemic_score),
                              "substitutability": level(category_scores["Supplier"]["score"])}
    risk_cards = make_risk_cards(category_scores, record["generated_at"])
    money = lambda amount: {"amount": round(amount, 2), "currency": "INR", "unit": "Cr"}
    record.update({"company": company, "metrics": metrics, "category_scores": category_scores,
                   "risks": risk_cards, "risk_drivers": make_risk_drivers(category_scores),
                   "category_model_version": MODEL_VERSION, "risk_inputs": inputs.model_dump(mode="json"),
                   "risk": risk, "network_risk_score": assessment["network_risk_score"],
                   "collateral": money(assessment["recovery"]["eligible_collateral"]),
                   "net_exposure": money(assessment["net_exposure"]),
                   "recovery": assessment["recovery"],
                   "estimated_recovery": money(assessment["recovery"]["estimated_recovery"]),
                   "related_entity": related_entity.model_dump(mode="json"),
                   "related_exposure": related_exposure.model_dump(mode="json"),
                   "relationship": relationship.model_dump(mode="json"), "evidence_record": evidence.model_dump(mode="json")})
    return record
