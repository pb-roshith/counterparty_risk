from __future__ import annotations

import os
import configparser
import hashlib
import json
import logging
import re
from collections import defaultdict
from threading import Lock
import httpx
from mistralai.client.errors.sdkerror import SDKError
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.configuration import formulas
from app.configuration.decision_models import model_json
from app.manufacture_data.synthetic_model import build_context, level
from app.configuration.registry import methodology, relationship_definition, taxonomy
from app.recalculate import recalculate_all
from app.ai_provider import ai_configured, ai_provider
from app.copilot.providers import GeminiProvider, MistralProvider, MockLLMProvider, grounded_answer
from app.copilot.rag import resolve_entity
from app.copilot.agent import answer_with_tools
from app.early_warning.service import sector_stress, turnover_drop
from app.entity_resolution.providers import EntityResolutionProvider, MockEntityResolutionProvider, SenzingEntityResolutionProvider
from app.exposure.service import aggregate, facility_ead, utilization
from app.graph.repository import MemoryGraphRepository, Neo4jGraphRepository
from app.ingestion.pipeline import ingest
from app.metadata.store import MetadataStore
from app.manufacture_data.indicators import attach_indicator_workouts
from app.manufacture_data.manufacturing import finalize_counterparty, plan_counterparties
from app.manufacture_data.sanctions import DATA_SOURCE as SANCTIONS_DATA_SOURCE, dataset_records
from app.manufacture_data.organization import DATA_SOURCE as MANUFACTURED_DATA_SOURCE, senzing_records
from app.models import CanonicalEntity, Evidence, Exposure, Facility, Relationship, ScoreInputs, SourceRecord
from app.relationship_discovery.detectors import DetectionContext, detector_registry
from app.scoring.engine import calculate_counterparty, confidence_score, parent_subsidiary_measures, relationship_score, suggest_parameter_rating
from app.scoring.graph_risk import ADDRESS_VULNERABILITY_MIN_ENTITIES, address_counts, normalized_addresses, relationship_screening
from app.scoring.insights import committee_score, connectivity_score, contagion_score, scenario_severity
from app.security.access import require_write_access
from app.manufacture_data.synthetic_model import assess_demo_profile, attach_workouts, overall_workout
from app.reports import AGENTS, SECTION_FIELDS, render_pdf

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

manufactured_write_lock = Lock()
logger = logging.getLogger(__name__)


@dataclass
class Services:
    graph: MemoryGraphRepository
    neo4j: Neo4jGraphRepository | None
    resolver: EntityResolutionProvider
    metadata: MetadataStore
    exposures: list[Exposure]
    risk_inputs: dict[str, ScoreInputs]


def load_manufactured_record(graph: MemoryGraphRepository, exposures: list[Exposure],
                             risk_inputs: dict[str, ScoreInputs], record: dict) -> None:
    if record["entity"].get("legal_name"):
        graph.upsert_entity(CanonicalEntity.model_validate(record["entity"]))
    if record.get("related_entity"):
        graph.upsert_entity(CanonicalEntity.model_validate(record["related_entity"]))
    for payload in record.get("related_entities", []):
        graph.upsert_entity(CanonicalEntity.model_validate(payload))
    if record.get("evidence_record"):
        graph.upsert_evidence(Evidence.model_validate(record["evidence_record"]))
    for payload in record.get("evidence_records", []):
        graph.upsert_evidence(Evidence.model_validate(payload))
    if record.get("relationship"):
        graph.upsert_relationship(Relationship.model_validate(record["relationship"]))
    for payload in record.get("graph_relationships", []):
        graph.upsert_relationship(Relationship.model_validate(payload))
    for payload in (record["exposure"], record.get("related_exposure"), *record.get("related_exposures", [])):
        if payload:
            exposure = Exposure.model_validate(payload)
            if not any(item.exposure_id == exposure.exposure_id for item in exposures):
                exposures.append(exposure)
    risk_inputs[record["entity"]["canonical_entity_id"]] = ScoreInputs.model_validate(record["risk_inputs"])


def persist_manufactured_graph(neo4j: Neo4jGraphRepository, record: dict) -> None:
    for entity_data in [record["entity"], *([record["related_entity"]] if record.get("related_entity") else []),
                        *record.get("related_entities", [])]:
        neo4j.upsert_entity(CanonicalEntity.model_validate(entity_data))
    for evidence_data in [*([record["evidence_record"]] if record.get("evidence_record") else []),
                          *record.get("evidence_records", [])]:
        neo4j.upsert_evidence(Evidence.model_validate(evidence_data))
    for relationship_data in [*([record["relationship"]] if record.get("relationship") else []),
                              *record.get("graph_relationships", [])]:
        neo4j.upsert_relationship(Relationship.model_validate(relationship_data))
    neo4j.save_manufactured_view(record)


@asynccontextmanager
async def lifespan(app: FastAPI):
    metadata = MetadataStore()
    neo4j = None
    if os.getenv("NEO4J_URI"):
        neo4j = Neo4jGraphRepository(os.environ["NEO4J_URI"], os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"])
        neo4j.health_check()
        neo4j.bootstrap()
        graph = neo4j.load_graph()
        exposures, risk_inputs = [], {}
    else:
        graph = MemoryGraphRepository()
        exposures, risk_inputs = [], {}
    # Rebuild the in-memory graph from the current manufactured rows at startup.
    manufactured = metadata.manufactured_counterparties()
    for record in manufactured:
        load_manufactured_record(graph, exposures, risk_inputs, record)
    factory = None
    try:
        if os.getenv("SENZING_PROVIDER", "mock") == "senzing":
            from senzing import SzError
            from senzing_core import SzAbstractFactoryCore

            config_json = os.getenv("SENZING_ENGINE_CONFIGURATION_JSON")
            if not config_json:
                ini_path = os.getenv("SENZING_INI")
                ini = configparser.ConfigParser(interpolation=None)
                ini.optionxform = str
                if not ini_path or not ini.read(ini_path, encoding="utf-8-sig"):
                    raise RuntimeError("Set SENZING_ENGINE_CONFIGURATION_JSON or point SENZING_INI to a readable file.")
                config_json = json.dumps({section: dict(ini.items(section)) for section in ini.sections()})
            mappings = json.loads(os.getenv("SENZING_SOURCE_MAPPINGS_JSON", "{}"))
            factory = SzAbstractFactoryCore("CounterpartyRisk", config_json)
            manager = factory.create_configmanager()
            config_id = manager.get_default_config_id()
            config = manager.create_config_from_config_id(config_id)
            registry = json.loads(config.get_data_source_registry())
            sources = {row["DSRC_CODE"] for row in registry["DATA_SOURCES"]}
            missing_sources = {MANUFACTURED_DATA_SOURCE, SANCTIONS_DATA_SOURCE} - sources
            if missing_sources:
                for source in sorted(missing_sources):
                    config.register_data_source(source)
                manager.set_default_config(config.export(), "Register counterparty data sources")
            resolver = SenzingEntityResolutionProvider(factory.create_engine(), mappings)
            try:
                sanctions = dataset_records()
                resolver.load_sanctions_dataset(sanctions)
                logger.info("OpenSanctions snapshot available in Senzing (%d records).", len(sanctions))
            except SzError as exc:
                logger.warning("OpenSanctions import incomplete. Manufacturing can still use the local snapshot. %s", exc)
        else:
            resolver = MockEntityResolutionProvider()
        stored_exposures = metadata.exposures()
        exposure_by_id = {item.exposure_id: item for item in [*exposures, *stored_exposures]}
        app.state.services = Services(graph, neo4j, resolver, metadata,
                                      list(exposure_by_id.values()), {**risk_inputs, **metadata.risk_inputs()})
        # Records generated before a formula change keep its old text; re-derive them once.
        if any("path_risk_score" not in (record.get("category_scores", {}).get("Contagion") or {}).get("formula", "path_risk_score")
               for record in manufactured):
            logger.info("Recalculated %d stored counterparties for the current formulas.",
                        recalculate_all(app.state.services, _risk_summary))
        yield
    finally:
        try:
            if factory:
                factory.destroy()
        finally:
            if neo4j:
                neo4j.driver.close()


app = FastAPI(title="Connected Counterparty Risk API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://127.0.0.1:8080,http://localhost:8080").split(","), allow_credentials=False, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["X-API-Key", "Content-Type"])


def services():
    return app.state.services


def not_found(error: KeyError):
    raise HTTPException(404, f"Unknown identifier: {error.args[0]}") from error


@app.get("/api/health")
def health(s: Services = Depends(services)):
    return {"status": "ok", "mode": "manufactured" if s.graph.entities else "empty", "entity_resolution": s.resolver.health_check(),
            "methodology_version": methodology()["version"]}


@app.get("/api/methodology")
def get_methodology():
    return methodology()


def _require_local_or_key(request: Request) -> None:
    if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
        require_write_access(request.headers.get("X-API-Key"))


class FormulaUpdate(BaseModel):
    values: dict[str, float | str]
    formula_id: str | None = None
    formula_name: str | None = None


class VariableCreate(BaseModel):
    name: str
    label: str
    value: float


class VariableUpdate(BaseModel):
    label: str | None = None
    value: float | None = None


def _apply_formulas(s: Services, request: Request, action: str, change) -> dict:
    _require_local_or_key(request)
    try:
        change()
        recalculated = recalculate_all(s, _risk_summary)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    s.metadata.audit("local-user", action, formulas.version(), {"overrides": formulas.overrides()})
    return {**formulas.catalog(), "recalculated": recalculated}


@app.get("/api/formulas")
def get_formulas():
    return formulas.catalog()


@app.get("/api/formulas/models/{name}.json")
def download_formula_model(name: str):
    try:
        if name.startswith("custom-") and name != "custom-expression":
            model = formulas.custom_model_json(name.removeprefix("custom-"))
        else:
            model = model_json(name)
    except KeyError as error:
        raise HTTPException(404, "Unknown decision model") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return Response(model, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}.json"'})


@app.put("/api/formulas")
def update_formulas(payload: FormulaUpdate, request: Request, s: Services = Depends(services)):
    def change() -> None:
        formulas.save(payload.values)
        if payload.formula_id:
            formulas.record_history(payload.formula_id, payload.formula_name or payload.formula_id, payload.values)
    return _apply_formulas(s, request, "update_formulas", change)


@app.post("/api/formulas/variables")
def add_static_variable(payload: VariableCreate, request: Request, s: Services = Depends(services)):
    return _apply_formulas(s, request, "add_static_variable", lambda: formulas.add_variable(payload.name, payload.label, payload.value))


@app.put("/api/formulas/variables/{name}")
def update_static_variable(name: str, payload: VariableUpdate, request: Request, s: Services = Depends(services)):
    return _apply_formulas(s, request, "update_static_variable", lambda: formulas.update_variable(name, payload.label, payload.value))


@app.delete("/api/formulas/variables/{name}")
def delete_static_variable(name: str, request: Request, s: Services = Depends(services)):
    return _apply_formulas(s, request, "delete_static_variable", lambda: formulas.delete_variable(name))


@app.get("/api/formulas/history")
def formula_history(formula_id: str):
    return {"entries": formulas.history(formula_id)}


@app.post("/api/formulas/reset")
def reset_formulas(request: Request, s: Services = Depends(services)):
    return _apply_formulas(s, request, "reset_formulas", formulas.reset)


@app.get("/api/taxonomy")
def get_taxonomy():
    return taxonomy()


@app.get("/api/methodology/relationships/{code}")
def get_relationship_definition(code: str):
    try:
        return relationship_definition(code)
    except KeyError as error:
        not_found(error)


@app.get("/api/counterparties")
def counterparties(s: Services = Depends(services)):
    return [entity.model_dump(mode="json") for entity in s.graph.entities.values()]


class SenzingSearch(BaseModel):
    field: Literal["name", "lei"]
    query: str = Field(min_length=1, max_length=200)


def normalized_company_name(value: str) -> str:
    words = re.findall(r"[^\W_]+", value.casefold())
    return " ".join(word.lstrip("0") or "0" if word.isdecimal() else word for word in words)


@app.post("/api/senzing/search")
def search_senzing(payload: SenzingSearch, request: Request, s: Services = Depends(services)):
    _require_local_or_key(request)
    query = payload.query.strip()
    if not query:
        raise HTTPException(422, "Enter a company name or LEI.")
    if not isinstance(s.resolver, SenzingEntityResolutionProvider):
        raise HTTPException(503, "Senzing is unavailable. Start the platform with Senzing enabled.")
    from senzing import SzError

    attribute = "NAME_ORG" if payload.field == "name" else "LEI_NUMBER"
    try:
        matches = s.resolver.search_organizations({attribute: query})
    except SzError as exc:
        raise HTTPException(503, "Senzing could not complete the search.") from exc
    results = {}
    for match in matches:
        resolved = match["ENTITY"]["RESOLVED_ENTITY"]
        senzing_id = str(resolved["ENTITY_ID"])
        counterparty_ids = [row["RECORD_ID"] for row in resolved.get("RECORDS", [])
                            if row["DATA_SOURCE"] == MANUFACTURED_DATA_SOURCE]
        counterparty_ids.append(f"SZ-{senzing_id}")
        for counterparty_id in counterparty_ids:
            if counterparty_id.startswith("LINK-MFG-"):
                continue
            entity = s.graph.entities.get(counterparty_id)
            if entity and entity.entity_type.casefold() != "person":
                results.setdefault(counterparty_id, {
                    "counterparty_id": counterparty_id,
                    "name": entity.legal_name,
                    "country": entity.country,
                    "senzing_entity_id": senzing_id,
                    "match_type": match["MATCH_INFO"]["MATCH_LEVEL_CODE"],
                })
    if not results and payload.field == "name":
        normalized_query = normalized_company_name(query)
        if normalized_query:
            for entity in s.graph.entities.values():
                counterparty_id = entity.canonical_entity_id
                if not counterparty_id.startswith("MFG-") or not entity.senzing_entity_id:
                    continue
                if f" {normalized_query}" not in f" {normalized_company_name(entity.legal_name)}":
                    continue
                try:
                    senzing_id = s.resolver.manufactured_organization_id(counterparty_id)
                except SzError as exc:
                    raise HTTPException(503, "Senzing could not complete the search.") from exc
                if senzing_id:
                    results[counterparty_id] = {
                        "counterparty_id": counterparty_id,
                        "name": entity.legal_name,
                        "country": entity.country,
                        "senzing_entity_id": senzing_id,
                        "match_type": "NAME_LOOKUP",
                    }
                    if len(results) == 50:
                        break
    return list(results.values())[:50]


def manufactured_network(s: Services, entity_id: str, depth: int) -> tuple[set[str], set[frozenset[str]]]:
    """Entities within `depth` of a record along relationships that Senzing also relates."""
    if not isinstance(s.resolver, SenzingEntityResolutionProvider):
        raise HTTPException(503, "Senzing is required to traverse manufactured relationships.")
    from senzing import SzError

    try:
        senzing_links = s.resolver.manufactured_links(entity_id, depth)
    except SzError as exc:
        raise HTTPException(503, "Senzing could not traverse this relationship network.") from exc
    related = {frozenset((link["a"], link["b"])) for link in senzing_links}
    links = {frozenset((edge.source_entity_id, edge.target_entity_id)) for edge in s.graph.relationships.values()} & related
    reached = {entity_id}
    frontier = reached
    for _ in range(depth):
        frontier = set().union(*(link for link in links if link & frontier)) - reached
        if not frontier:
            break
        reached |= frontier
    return reached, {link for link in links if link <= reached}


def graph_scoring_profiles(graph: MemoryGraphRepository) -> dict[str, dict]:
    fields = {"canonical_entity_id", "senzing_entity_id", "addresses", "sanctions_record_id", "legal_name"}
    return {key: entity.model_dump(include=fields) for key, entity in graph.entities.copy().items()}


def graph_view_with_senzing(s: Services, entity_id: str, view: dict, *,
                            profiles: dict[str, dict] | None = None,
                            counts: dict[str, int] | None = None) -> dict:
    graph = view.get("graph_data")
    if not graph:
        return view
    _, links = manufactured_network(s, entity_id, 2)
    if profiles is None:
        profiles = graph_scoring_profiles(s.graph)
    if counts is None:
        counts = address_counts(profiles.values())
    edges = [edge for edge in graph["edges"] if frozenset((edge["from"], edge["to"])) in links]
    ids = {edge["relationshipId"] for edge in edges}
    rows = []
    scores = {}
    as_of = date.today()
    for row in view.get("relationships", []):
        if row["relationshipId"] not in ids:
            continue
        source, target = profiles.get(row["entityA"]), profiles.get(row["entityB"])
        if source and target:
            score, factors, workout = relationship_screening(
                source, target, counts, row.get("taxonomyId", "").removeprefix("TX-"),
                row.get("keyAttributes") or {}, as_of,
            )
            row = {**row, "riskScore": score, "riskFactors": factors, "riskWorkout": workout}
            scores[row["relationshipId"]] = score
        rows.append(row)
    edges = [{**edge, "riskScore": scores[edge["relationshipId"]], "riskLevel": level(scores[edge["relationshipId"]])}
             if edge["relationshipId"] in scores else edge for edge in edges]
    node_ids = {entity_id, *(node for edge in edges for node in (edge["from"], edge["to"]))}
    nodes = []
    for node in graph["nodes"]:
        if node["id"] in node_ids:
            entity = profiles.get(node["id"])
            if entity:
                count = max((counts.get(address, 0) for address in normalized_addresses(entity)), default=0)
                node = {**node, "sanctionsRecordId": entity["sanctions_record_id"],
                        "addressVulnerabilityCount": count if count >= ADDRESS_VULNERABILITY_MIN_ENTITIES else None}
            nodes.append(node)
    return {
        **view,
        "graph_data": {**graph, "edges": edges, "nodes": nodes},
        "relationships": rows,
        "contagion_paths": [path for path in view.get("contagion_paths", []) if path["id"] in ids],
    }


def traversal_graph(s: Services, entity_id: str, depth: int) -> MemoryGraphRepository:
    if entity_id not in s.graph.entities:
        raise KeyError(entity_id)
    if not entity_id.startswith(("MFG-", "LINK-MFG-")):
        return s.graph
    nodes, links = manufactured_network(s, entity_id, depth)
    graph = MemoryGraphRepository()
    graph.entities = {key: s.graph.entities[key] for key in nodes | {entity_id} if key in s.graph.entities}
    graph.relationships = {
        key: edge for key, edge in s.graph.relationships.items()
        if edge.source_entity_id in graph.entities and edge.target_entity_id in graph.entities
        and frozenset((edge.source_entity_id, edge.target_entity_id)) in links
    }
    return graph


@app.get("/api/manufactured-counterparties")
def manufactured_counterparties(s: Services = Depends(services)):
    rows = s.metadata.manufactured_counterparties()
    if s.neo4j:
        profiles = graph_scoring_profiles(s.graph)
        counts = address_counts(profiles.values())
        for row in rows:
            entity_id = row["entity"]["canonical_entity_id"]
            row.update(graph_view_with_senzing(s, entity_id, s.neo4j.manufactured_view(entity_id),
                                              profiles=profiles, counts=counts))
    return [attach_indicator_workouts(attach_workouts(row)) for row in rows]


class ReportRequest(BaseModel):
    dossier: dict


@app.post("/api/reports/{section}/pdf")
def generate_report(section: str, payload: ReportRequest):
    if section not in AGENTS:
        raise HTTPException(404, "Unknown report section")
    dossier = payload.dossier
    company = dossier.get("company")
    if not isinstance(company, dict) or not company.get("id") or not company.get("name"):
        raise HTTPException(422, "A counterparty dossier is required")
    facts = {"company": company, **{field: dossier.get(field) for field in SECTION_FIELDS[section]}}
    try:
        narrative = AGENTS[section].generate(facts)
        pdf = render_pdf(section, dossier, narrative)
    except (RuntimeError, httpx.HTTPError, SDKError) as error:
        raise HTTPException(503, f"Report generation unavailable: {error}") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    filename = f"{section}-{str(company['id']).replace('/', '_')}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


class DemoProfileRequest(BaseModel):
    ead: float = Field(ge=0)
    collateral: float = Field(ge=0)
    revenue: float = Field(gt=0)
    ebitda: float = Field(gt=0)
    assets: float = Field(gt=0)
    liabilities: float = Field(ge=0)
    debt: float = Field(ge=0)
    cash: float = Field(ge=0)
    country: str
    sector: str
    connected_exposure: float = Field(default=0, ge=0)
    dependency_score: float = Field(default=0, ge=0, le=100)
    owner_share: float = Field(default=0, ge=0, le=100)
    supplier_share: float = Field(default=0, ge=0, le=100)
    customer_share: float = Field(default=0, ge=0, le=100)
    relationship_count: int = Field(default=0, ge=0)
    operational_event_count: int = Field(default=0, ge=0)
    legal_event_count: int = Field(default=0, ge=0)
    as_of: str


@app.post("/api/demo/category-assessment")
def demo_category_assessment(payload: DemoProfileRequest):
    return assess_demo_profile(payload.model_dump())


class ManufactureRequest(BaseModel):
    count: int = Field(ge=1, le=1000)


@app.post("/api/manufactured-counterparties/generate")
def manufacture_counterparties(payload: ManufactureRequest, request: Request, s: Services = Depends(services)):
    if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(403, "Synthetic data generation is limited to local access")
    if s.metadata.engine.dialect.name != "postgresql":
        raise HTTPException(503, "Configure PostgreSQL DATABASE_URL before generating records")
    if not s.neo4j:
        raise HTTPException(503, "Configure Neo4j before generating graph-backed records")
    if not isinstance(s.resolver, SenzingEntityResolutionProvider):
        raise HTTPException(503, "Enable Senzing before generating counterparties")
    from senzing import SzError

    with manufactured_write_lock:
        batch_id, planned = plan_counterparties(payload.count)
        records = []
        senzing_ids = []
        graph_ids = set()
        try:
            entries = [senzing_records(plan) for plan in planned]
            for network in entries:
                # Senzing receives attributes only. It is never told which entities are related or how.
                for entity, source_record in network:
                    senzing_ids.append(source_record["RECORD_ID"])
                    entity["senzing_entity_id"] = s.resolver.save_manufactured_organization(source_record)
            profiles = graph_scoring_profiles(s.graph)
            profiles.update((entity["canonical_entity_id"], entity) for network in entries for entity, _ in network)
            counts = address_counts(profiles.values())
            for plan in planned:
                entity_id = plan["entity"]["canonical_entity_id"]
                try:
                    links = s.resolver.manufactured_links(entity_id, 2)
                except SzError as exc:
                    raise HTTPException(503, "Senzing could not find related entities.") from exc
                record = finalize_counterparty(plan, links, counts=counts)
                records.append(record)
                graph_ids.add(entity_id)
                persist_manufactured_graph(s.neo4j, record)
            s.metadata.save_manufactured_batch(batch_id, records)
        except Exception:
            try:
                if graph_ids:
                    s.neo4j.delete_counterparties(graph_ids)
            finally:
                for entity_id in senzing_ids:
                    s.resolver.delete_manufactured_organization(entity_id)
            raise
        for record in records:
            load_manufactured_record(s.graph, s.exposures, s.risk_inputs, record)
        s.metadata.audit("local-user", "manufacture_counterparties", batch_id, {"count": payload.count})
    return {"batch_id": batch_id, "created_count": len(records), "entity_ids": [row["entity"]["canonical_entity_id"] for row in records]}


@app.delete("/api/counterparties/{entity_id}", status_code=204)
def delete_counterparty(entity_id: str, request: Request, s: Services = Depends(services)):
    if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
        require_write_access(request.headers.get("X-API-Key"))
    with manufactured_write_lock:
        if not any(row["entity_id"] == entity_id for row in s.metadata.manufactured_index()):
            raise HTTPException(404, "Counterparty not found")
        delete_manufactured({entity_id}, s)
        s.metadata.audit("local-user", "delete_counterparty", entity_id, {})
    return Response(status_code=204)


def delete_manufactured(entity_ids: set[str], s: Services) -> None:
    related_ids = {key for key, entity in s.graph.entities.items()
                   if entity.provenance == "DEMO" and key.startswith("LINK-MFG-")
                   and key[5:25] in entity_ids}
    removed = entity_ids | related_ids
    if isinstance(s.resolver, SenzingEntityResolutionProvider):
        for entity_id in related_ids:
            s.resolver.delete_manufactured_organization(entity_id)
        for entity_id in entity_ids:
            s.resolver.delete_manufactured_organization(entity_id)
    elif any(s.graph.entities.get(key) and s.graph.entities[key].senzing_entity_id for key in removed):
        raise HTTPException(503, "Enable Senzing before deleting counterparties with Senzing records")
    if len(entity_ids) == 1:
        entity_id = next(iter(entity_ids))
        if s.neo4j:
            s.neo4j.delete_counterparty(entity_id)
        s.metadata.delete_counterparty(entity_id)
    else:
        if s.neo4j:
            s.neo4j.delete_counterparties(entity_ids)
        s.metadata.delete_counterparties(entity_ids)
    for key in removed:
        s.graph.entities.pop(key, None)
        s.risk_inputs.pop(key, None)
    s.graph.relationships = {key: edge for key, edge in s.graph.relationships.items()
                            if edge.source_entity_id not in removed and edge.target_entity_id not in removed}
    s.graph.evidence = {key: evidence for key, evidence in s.graph.evidence.items()
                        if evidence.source_system != "SYNTHETIC_GENERATOR"
                        or (evidence.source_record_id not in entity_ids
                            and evidence.source_record_id[4:24] not in entity_ids)}
    s.graph.record_links = {key: value for key, value in s.graph.record_links.items() if value not in removed}
    s.exposures[:] = [item for item in s.exposures if item.entity_id not in removed]


@app.delete("/api/manufactured-counterparties")
def delete_manufactured_counterparties(request: Request, s: Services = Depends(services)):
    _require_local_or_key(request)
    with manufactured_write_lock:
        entity_ids = {row["entity_id"] for row in s.metadata.manufactured_index()}
        graph_roots = {key[5:25] if key.startswith("LINK-MFG-") else key
                       for key, entity in s.graph.entities.items()
                       if entity.provenance == "DEMO" and key.startswith(("MFG-", "LINK-MFG-"))}
        graph_roots.update(evidence.source_record_id.removeprefix("REL-")[:20]
                           for evidence in s.graph.evidence.values()
                           if evidence.source_system == "SYNTHETIC_GENERATOR"
                           and evidence.source_record_id.startswith(("MFG-", "REL-MFG-")))
        if entity_ids or graph_roots:
            delete_manufactured(entity_ids | graph_roots, s)
            s.metadata.audit("local-user", "delete_manufactured_counterparties", "batch", {"count": len(entity_ids)})
        return {"deleted_count": len(entity_ids)}


@app.get("/api/counterparties/{entity_id}/senzing")
def counterparty_senzing(entity_id: str, request: Request, s: Services = Depends(services)):
    _require_local_or_key(request)
    entity = s.graph.entities.get(entity_id)
    if not entity or not entity_id.startswith(("MFG-", "LINK-MFG-")) or entity.provenance != "DEMO":
        raise HTTPException(404, "No Senzing record is available for this entity.")
    if not isinstance(s.resolver, SenzingEntityResolutionProvider):
        raise HTTPException(503, "Senzing is currently unavailable.")
    from senzing import SzError, SzNotFoundError

    try:
        record = s.resolver.manufactured_organization_record(entity_id)
        resolved_id = s.resolver.manufactured_organization_id(entity_id)
    except SzNotFoundError:
        raise HTTPException(404, "No Senzing record is available for this entity.") from None
    except SzError as exc:
        raise HTTPException(503, "Senzing could not load this record.") from exc
    if resolved_id is None:
        raise HTTPException(404, "No Senzing record is available for this entity.")
    return {"senzing_entity_id": resolved_id, "record": record}


def _senzing_explanation(request: Request, s: Services, entity_ids: tuple[str, ...], explain):
    _require_local_or_key(request)
    if any(not (e in s.graph.entities and e.startswith(("MFG-", "LINK-MFG-"))) for e in entity_ids):
        raise HTTPException(404, "No Senzing record is available for this entity.")
    if not isinstance(s.resolver, SenzingEntityResolutionProvider):
        raise HTTPException(503, "Senzing is currently unavailable.")
    from senzing import SzNotFoundError

    try:
        return explain(s.resolver)
    except SzNotFoundError:
        raise HTTPException(404, "No Senzing record is available for this entity.") from None
    except Exception as exc:  # an unhandled 500 carries no CORS headers, so the browser would only report "Failed to fetch"
        logging.getLogger(__name__).exception("Senzing explanation failed")
        raise HTTPException(503, f"Senzing could not explain this match: {type(exc).__name__}: {exc}") from exc


@app.get("/api/senzing/why")
def senzing_why(a: str, b: str, request: Request, s: Services = Depends(services)):
    return _senzing_explanation(request, s, (a, b), lambda resolver: resolver.why_entities(a, b))


@app.get("/api/counterparties/{entity_id}")
def counterparty(entity_id: str, s: Services = Depends(services)):
    try:
        return s.graph.entities[entity_id]
    except KeyError as error:
        not_found(error)


@app.get("/api/counterparties/{entity_id}/relationships")
def connections(entity_id: str, depth: int = Query(default=2, ge=1, le=4), as_of: date | None = None, s: Services = Depends(services)):
    try:
        return traversal_graph(s, entity_id, depth).connections(entity_id, depth, as_of)
    except KeyError as error:
        not_found(error)


@app.get("/api/paths/{source_id}/{target_id}")
def paths(source_id: str, target_id: str, depth: int = Query(default=2, ge=1, le=4), as_of: date | None = None,
          alternatives: bool = False, s: Services = Depends(services)):
    try:
        if target_id not in s.graph.entities:
            raise KeyError(target_id)
        graph = traversal_graph(s, source_id, depth)
        if target_id not in graph.entities:
            return []
        return graph.paths(source_id, target_id, depth, as_of, alternatives)
    except KeyError as error:
        not_found(error)


@app.get("/api/graph/hubs")
def hubs(s: Services = Depends(services)):
    return s.graph.hubs()


@app.get("/api/relationships")
def list_relationships(code: str | None = None, level_type: str | None = None, source: str | None = None,
                       as_of: date | None = None, min_score: float = Query(default=0, ge=0, le=100),
                       min_confidence: float = Query(default=0, ge=0, le=100),
                       limit: int = Query(default=100, ge=1, le=500), s: Services = Depends(services)):
    result = []
    for edge in s.graph.relationships.values():
        if code and edge.relationship_code != code:
            continue
        if level_type and edge.level_type != level_type:
            continue
        if source and source not in edge.data_sources:
            continue
        if as_of and ((edge.effective_from and as_of < edge.effective_from) or (edge.effective_to and as_of > edge.effective_to)):
            continue
        confidence = confidence_score(edge.source_quality, edge.data_freshness, edge.verification_status)
        if confidence < min_confidence:
            continue
        try:
            scored = relationship_score(edge) if edge.parameter_ratings and edge.level_type != "ANCILLARY" else None
        except (ValueError, KeyError):
            scored = None
        if min_score and (scored is None or scored["score"] < min_score):
            continue
        result.append({"relationship": edge.model_dump(mode="json"), "score": scored,
                       "confidence_score": confidence})
        if len(result) >= limit:
            break
    return result


@app.get("/api/graph/cycles")
def cycles(s: Services = Depends(services)):
    return {"ownership": s.graph.cycles({"L1-01", "L1-02", "L1-03"}),
            "guarantees": s.graph.cycles({"L1-06", "L1-07"})}


@app.get("/api/counterparties/{entity_id}/exposure")
def exposure_summary(entity_id: str, s: Services = Depends(services)):
    if entity_id not in s.graph.entities:
        raise HTTPException(404, "Unknown entity")
    return aggregate(s.exposures, {entity_id})


@app.get("/api/groups/{group_id}/exposure")
def group_exposure(group_id: str, s: Services = Depends(services)):
    grouped = [item for item in s.exposures if item.group_id == group_id]
    if not grouped:
        raise HTTPException(404, "Unknown group or no approved exposures")
    return aggregate(grouped)


@app.post("/api/calculate/facility-ead")
def calculate_facility_ead(facility: Facility, actor: str = Depends(require_write_access)):
    ead = facility_ead(facility)
    return {"facility_id": facility.facility_id, "ead": ead,
            "utilization_percent": utilization(facility.outstanding, facility.approved_limit) if facility.approved_limit else None,
            "synthetic": facility.synthetic,
            "limitations": ["CCF missing; unfunded EAD not calculated"] if ead is None else []}


class TurnoverRequest(BaseModel):
    previous_quarter: float
    current_quarter: float


@app.post("/api/early-warning/turnover")
def turnover(request: TurnoverRequest, actor: str = Depends(require_write_access)):
    try:
        return turnover_drop(request.previous_quarter, request.current_quarter)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


class SectorStressRequest(BaseModel):
    industry_default_rate_score: float
    rating_downgrades_score: float
    market_indicator_score: float


class ScenarioSeverityRequest(BaseModel):
    trigger_stress: float = Field(ge=0, le=100)
    connectivity: float = Field(ge=0, le=100)
    contagion: float = Field(ge=0, le=100)


@app.post("/api/calculate/scenario-severity")
def calculate_scenario_severity(payload: ScenarioSeverityRequest, actor: str = Depends(require_write_access)):
    return {"score": round(scenario_severity(**payload.model_dump()), 4)}


@app.post("/api/early-warning/sector")
def sector_warning(request: SectorStressRequest, actor: str = Depends(require_write_access)):
    try:
        return sector_stress(request.industry_default_rate_score, request.rating_downgrades_score, request.market_indicator_score)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/counterparties/{entity_id}/risk")
def risk_summary(entity_id: str, s: Services = Depends(services)):
    try:
        summary = _risk_summary(entity_id, s)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    section = s.metadata.manufactured_section(entity_id, "risk") or {}
    category_scores = section.get("category_scores") or {}
    names = {key: entity.legal_name for key, entity in s.graph.entities.items()}
    return {**summary, "workout": overall_workout(summary, category_scores, names, section.get("metrics"))}


def _entity_context(s: Services, entity_id: str, **components: float) -> dict:
    """Variables and formula results of one counterparty, for formula terms pointed at another source."""
    section = s.metadata.manufactured_section(entity_id, "risk") or {}
    inputs = s.risk_inputs.get(entity_id)
    if inputs is not None:
        components = {"standalone": inputs.standalone, "concentration": inputs.concentration, "event": inputs.event, **components}
    return build_context(section.get("metrics") or {}, section.get("category_scores"), **components)


@app.get("/api/counterparties/{entity_id}/variables")
def counterparty_variables(entity_id: str, s: Services = Depends(services)):
    """Current value of every counterparty-specific variable, keyed like the formula source ids."""
    components = {}
    try:
        summary = _risk_summary(entity_id, s)
        components = {"network": summary["network_risk_score"], "final": summary["final_risk"]["score"]}
    except (HTTPException, ValueError):
        pass
    return _entity_context(s, entity_id, **components)


def _risk_summary(entity_id: str, s: Services):
    if entity_id not in s.risk_inputs:
        raise HTTPException(422, "No approved standalone, concentration and event inputs for this entity")
    edges = []
    for edge in s.graph.relationships.values():
        if entity_id in (edge.source_entity_id, edge.target_entity_id) and edge.parameter_ratings:
            other = edge.target_entity_id if edge.source_entity_id == entity_id else edge.source_entity_id
            edges.append(edge.model_copy(update={"source_entity_id": entity_id, "target_entity_id": other}))
    if not edges and not s.risk_inputs[entity_id].no_connections_verified:
        raise HTTPException(422, "No reviewed network evidence or verified no-connection assertion")
    targets = {edge.target_entity_id for edge in edges if edge.target_entity_id in s.graph.entities}
    eads = {other: aggregate(s.exposures, {other})["ead"] for other in targets}
    fingerprint = hashlib.sha256(json.dumps({"entity_id": entity_id, "inputs": s.risk_inputs[entity_id].model_dump(mode="json"),
                                     "relationships": [edge.model_dump(mode="json") for edge in edges],
                                     "eads": eads, "methodology_version": methodology()["version"],
                                     "formula_version": formulas.version()}, sort_keys=True).encode()).hexdigest()
    cached = s.metadata.get_risk_run(fingerprint)
    if cached:
        return cached
    with formulas.use_context(_entity_context(s, entity_id)):
        result = calculate_counterparty(s.risk_inputs[entity_id], edges, eads)
    output = {**result, "counterparty_id": entity_id, "provenance": s.risk_inputs[entity_id].provenance,
              "synthetic_data": s.risk_inputs[entity_id].provenance == "DEMO"}
    return s.metadata.save_risk_run(fingerprint, entity_id, output)


@app.get("/api/counterparties/{entity_id}/insights")
def insights(entity_id: str, s: Services = Depends(services)):
    inputs = s.risk_inputs.get(entity_id)
    if inputs is None:
        raise HTTPException(422, "Approved insight inputs are unavailable")
    values = (inputs.direct_relationship_score, inputs.indirect_relationship_score,
              inputs.relationship_diversity_score, inputs.exposure_concentration_score,
              inputs.connected_entity_stress_score)
    if any(value is None for value in values):
        raise HTTPException(422, "Connectivity or contagion input is missing")
    final = _risk_summary(entity_id, s)["final_risk"]["score"]
    with formulas.use_context(_entity_context(s, entity_id, final=final)):
        connectivity = connectivity_score(values[0], values[1], values[2])
        contagion = contagion_score(values[3], connectivity, values[4])
        committee = committee_score(final, contagion, inputs.concentration, inputs.event)
    levels = s.graph.connections(entity_id, 2)
    level_1 = {row["entity"]["canonical_entity_id"] for row in levels if row["level"] == 1}
    level_2 = {row["entity"]["canonical_entity_id"] for row in levels if row["level"] == 2}
    entity = s.graph.entities[entity_id]
    group_ids = set(entity.group_ids)
    if entity.primary_group_id:
        group_ids.add(entity.primary_group_id)
    group_members = {member_id for member_id, member in s.graph.entities.items()
                     if group_ids.intersection({*member.group_ids, *([member.primary_group_id] if member.primary_group_id else [])})}
    product_ead = {}
    for exposure in s.exposures:
        if exposure.entity_id in group_members:
            product = exposure.product or "Unclassified"
            product_ead[product] = product_ead.get(product, 0) + exposure.ead
    group_ead = aggregate(s.exposures, group_members)["ead"] if group_ids else None
    product_mix = {product: {"ead": round(ead, 4), "share_percent": round(ead / group_ead * 100, 4)}
                   for product, ead in sorted(product_ead.items())} if group_ead else {}
    network_nodes = {entity_id, *level_1, *level_2}
    network_links = sum(1 for edge in s.graph.relationships.values()
                        if edge.source_entity_id in network_nodes and edge.target_entity_id in network_nodes)
    return {"connectivity_score": round(connectivity, 4), "contagion_score": round(contagion, 4),
            "committee": committee,
            "direct_exposure": aggregate(s.exposures, {entity_id}),
            "level_1_exposure": aggregate(s.exposures, level_1),
            "level_2_exposure": aggregate(s.exposures, level_2),
            "indirect_ead": round(aggregate(s.exposures, level_1 | level_2)["ead"], 4),
            "group_ead": round(group_ead, 4) if group_ead is not None else None,
            "product_exposure_mix": product_mix,
            "network_link_count": network_links,
            "level_1_entities": len(level_1), "level_2_entities": len(level_2),
            "methodology_version": methodology()["version"]}


@app.get("/api/evidence/{evidence_id}")
def evidence(evidence_id: str, s: Services = Depends(services)):
    try:
        return s.graph.evidence[evidence_id]
    except KeyError as error:
        not_found(error)


class WorkflowActionPayload(BaseModel):
    action_id: str
    entity_id: str
    title: str
    owner_id: str | None = None
    status: str = "Open"
    due_date: date | None = None
    evidence_ids: list[str] = Field(default_factory=list)


@app.get("/api/actions")
def actions(entity_id: str | None = None, s: Services = Depends(services)):
    return s.metadata.actions(entity_id)


@app.post("/api/actions")
def save_action(action: WorkflowActionPayload, actor: str = Depends(require_write_access), s: Services = Depends(services)):
    if action.entity_id not in s.graph.entities:
        raise HTTPException(422, "Unknown entity")
    if action.status not in {"Open", "In Progress", "Pending Review", "Completed", "Escalated"}:
        raise HTTPException(422, "Invalid action status")
    payload = action.model_dump(mode="json")
    s.metadata.save_action(payload)
    s.metadata.audit(actor, "save_action", action.action_id, payload)
    return payload


@app.get("/api/audit")
def audit_records(limit: int = Query(default=100, ge=1, le=500), actor: str = Depends(require_write_access), s: Services = Depends(services)):
    return s.metadata.audit_records(limit)


class RelationshipScoreRequest(BaseModel):
    relationship: Relationship


class RatingSuggestionRequest(BaseModel):
    relationship_code: str
    parameter_name: str
    observed_value: float


@app.post("/api/methodology/ratings/suggest")
def suggest_rating(request: RatingSuggestionRequest, actor: str = Depends(require_write_access)):
    try:
        return suggest_parameter_rating(request.relationship_code, request.parameter_name, request.observed_value)
    except (KeyError, ValueError) as error:
        raise HTTPException(422, str(error)) from error


@app.post("/api/calculate/relationship")
def score_relationship(request: RelationshipScoreRequest, actor: str = Depends(require_write_access), s: Services = Depends(services)):
    try:
        result = relationship_score(request.relationship)
    except (ValueError, KeyError) as error:
        raise HTTPException(422, str(error)) from error
    s.metadata.audit(actor, "relationship_score", request.relationship.relationship_id, result)
    return result


@app.post("/api/calculate/parent-subsidiary-measures")
def parent_measures(values: dict[str, float], actor: str = Depends(require_write_access)):
    try:
        return parent_subsidiary_measures(values)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.post("/api/ingestion/records")
def ingest_records(records: list[SourceRecord], actor: str = Depends(require_write_access), s: Services = Depends(services)):
    outcomes = ingest(records, s.resolver, s.graph)
    if s.neo4j:
        for outcome in outcomes:
            if outcome.get("canonical_entity_id"):
                s.neo4j.upsert_entity(s.graph.entities[outcome["canonical_entity_id"]])
                s.neo4j.link_source_record(outcome["source_system"], outcome["source_record_id"], outcome["canonical_entity_id"])
    s.metadata.audit(actor, "ingestion", "batch", {"outcomes": outcomes})
    return outcomes


@app.post("/api/graph/entities")
def upsert_entity(entity: CanonicalEntity, actor: str = Depends(require_write_access), s: Services = Depends(services)):
    s.graph.upsert_entity(entity)
    if s.neo4j:
        s.neo4j.upsert_entity(entity)
    s.metadata.audit(actor, "upsert_entity", entity.canonical_entity_id, {"provenance": entity.provenance})
    return entity


@app.post("/api/graph/relationships")
def upsert_relationship(relationship: Relationship, actor: str = Depends(require_write_access), s: Services = Depends(services)):
    if relationship.relationship_code not in {entry["ID"] for entry in taxonomy()["relationships"]}:
        raise HTTPException(422, "Unknown relationship code")
    expected_level = "ANCILLARY" if relationship.relationship_code.startswith("A-") else "LEVEL_1" if relationship.relationship_code.startswith("L1-") else "LEVEL_2"
    if relationship.level_type != expected_level:
        raise HTTPException(422, f"{relationship.relationship_code} must have level_type {expected_level}")
    taxon = next(item for item in taxonomy()["relationships"] if item["ID"] == relationship.relationship_code)
    relationship = relationship.model_copy(update={
        "relationship_category": taxon.get("Relationship Category"),
        "relationship_type": taxon.get("Relationship Type"),
    })
    if relationship.review_status == "APPROVED":
        if not relationship.evidence_ids:
            raise HTTPException(422, "Approved relationships require evidence")
        if not {"source_quality", "data_freshness", "verification_status"}.issubset(relationship.model_fields_set):
            raise HTTPException(422, "Approved relationships require explicit confidence components")
        if relationship.level_type != "ANCILLARY":
            try:
                relationship_score(relationship)
            except (KeyError, ValueError) as error:
                raise HTTPException(422, str(error)) from error
    try:
        s.graph.upsert_relationship(relationship)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if s.neo4j:
        s.neo4j.upsert_relationship(relationship)
    s.metadata.audit(actor, "upsert_relationship", relationship.relationship_id, relationship.model_dump(mode="json"))
    return relationship


@app.post("/api/exposures")
def upsert_exposure(exposure: Exposure, actor: str = Depends(require_write_access), s: Services = Depends(services)):
    if exposure.entity_id not in s.graph.entities:
        raise HTTPException(422, "Unknown entity")
    s.exposures = [item for item in s.exposures if item.exposure_id != exposure.exposure_id] + [exposure]
    s.metadata.save_exposure(exposure)
    s.metadata.audit(actor, "upsert_exposure", exposure.exposure_id, exposure.model_dump(mode="json"))
    return exposure


@app.post("/api/counterparties/{entity_id}/risk-inputs")
def upsert_risk_inputs(entity_id: str, inputs: ScoreInputs, actor: str = Depends(require_write_access), s: Services = Depends(services)):
    if entity_id not in s.graph.entities:
        raise HTTPException(422, "Unknown entity")
    s.risk_inputs[entity_id] = inputs
    s.metadata.save_risk_inputs(entity_id, inputs)
    s.metadata.audit(actor, "upsert_risk_inputs", entity_id, inputs.model_dump(mode="json"))
    return inputs


class DiscoveryRequest(BaseModel):
    assertions: list[dict]
    enabled: dict[str, bool] = Field(default_factory=dict)


@app.post("/api/relationships/discover")
def discover(request: DiscoveryRequest, actor: str = Depends(require_write_access)):
    registry = detector_registry(request.enabled)
    context = DetectionContext(request.assertions)
    return [candidate.__dict__ for detector in registry.values() for candidate in detector.detect(context)]


class CopilotRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    entity_id: str


class RiskCopilotRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    entity_id: str | None = None


@app.post("/api/risk-copilot/ask")
def risk_copilot_ask(request: RiskCopilotRequest, s: Services = Depends(services)):
    entity_id = resolve_entity(request.question, request.entity_id, s.metadata)
    if entity_id is None:
        return {"answer": "I could not find a matching manufactured counterparty.",
                "sources": [], "limitations": ["No matching counterparty found."], "tools_used": []}
    return answer_with_tools(request.question, entity_id, s.metadata, s.neo4j)


@app.post("/api/copilot/ask")
def ask(request: CopilotRequest, actor: str = Depends(require_write_access), s: Services = Depends(services)):
    if request.entity_id not in s.graph.entities:
        raise HTTPException(404, "Unknown entity")
    facts = {"related_entities": [row["entity"]["legal_name"] for row in s.graph.connections(request.entity_id, 2)],
             "supporting_metrics": {"ead": aggregate(s.exposures, {request.entity_id})["ead"]},
             "methodology_version": methodology()["version"], "data_as_of": methodology()["effective_date"],
             "limitations": ["Synthetic demo data"]}
    provider = (GeminiProvider() if ai_provider() == "gemini" else MistralProvider()) if ai_configured() else MockLLMProvider()
    s.metadata.audit(actor, "copilot_query", request.entity_id, {"question": request.question})
    try:
        return grounded_answer(request.question, facts, provider)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(422, str(error)) from error
