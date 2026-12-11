import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.configuration.registry import methodology, taxonomy
from app.entity_resolution.providers import MockEntityResolutionProvider, SenzingEntityResolutionProvider
from app.exposure.service import aggregate, expected_loss
from app.exposure.service import facility_ead
from app.early_warning.service import sector_stress, turnover_drop
from app.graph.repository import MemoryGraphRepository
from app.manufacture_data.manufacturing import generate_counterparties
from app.metadata.store import MetadataStore
from sqlalchemy import create_engine
from app.models import CanonicalEntity, Exposure, Facility, Relationship, SourceRecord
from app.relationship_discovery.detectors import DetectionContext, detector_registry
from app.scoring.engine import (calculate_counterparty, confidence_score, final_risk,
                                network_risk, normalize_rating, parent_subsidiary_measures,
                                relationship_score, suggest_parameter_rating)
from app.manufacture_data.synthetic_model import CATEGORIES, estimate_recovery, score_categories


class MethodologyTests(unittest.TestCase):
    def test_complete_reference_and_weights(self):
        self.assertEqual(len(methodology()["relationships"]), 25)
        self.assertEqual(len(taxonomy()["relationships"]), 45)
        for item in methodology()["relationships"]:
            self.assertAlmostEqual(sum(p["weight"] for p in item["parameters"]), 1)
            self.assertTrue(all(p["formula_text"] and p["rating_thresholds_text"] for p in item["parameters"]))

    def test_normalization_and_final_score(self):
        self.assertEqual([normalize_rating(i) for i in range(1, 6)], [0, 25, 50, 75, 100])
        self.assertAlmostEqual(network_risk([20, 30]), 44)
        self.assertAlmostEqual(final_risk(60, 50, 40, 30)["score"], 51.5)
        self.assertEqual(confidence_score(80, 70, 90), 79)

    def test_relationship_graph_formula_hierarchy(self):
        from app.configuration.formulas import catalog

        data = catalog()
        section = next(section for section in data["sections"] if section["title"] == "Relationship graph scoring")
        formulas = {formula["name"]: formula["expression"] for formula in section["formulas"]}
        self.assertIn("0.60", formulas["Evidence points"])
        self.assertIn("30", formulas["Sanctions points"])
        self.assertIn("10", formulas["Shared address points"])
        for name, expression in formulas.items():
            for term, target in data["hierarchy"][name]["links"].items():
                self.assertIn(term.lower(), expression.lower())
                self.assertIn(target, data["hierarchy"])

    def test_parent_subsidiary_exact_measures_and_guard(self):
        values = {"parent_shares": 80, "subsidiary_shares": 100, "parent_votes": 60,
                  "total_votes": 100, "subsidiary_revenue": 40, "group_revenue": 100,
                  "subsidiary_assets": 30, "group_assets": 100, "subsidiary_ebitda": 9,
                  "group_ebitda": 20, "equity_investment": 300, "intercompany_loans": 100,
                  "intercompany_receivables": 50, "guarantees": 150, "undrawn_support": 0,
                  "expected_recapitalization": 50, "parent_adjusted_capital": 10000}
        result = parent_subsidiary_measures(values)
        self.assertEqual(result["Ownership and control"], 80)
        self.assertEqual(result["Subsidiary financial materiality"], 38.5)
        self.assertEqual(result["Parent exposure and support"], 6.5)
        values["subsidiary_ebitda"] = -1
        with self.assertRaises(ValueError):
            parent_subsidiary_measures(values)

    def test_relationship_score_and_dedup(self):
        edge = Relationship(relationship_id="r1", relationship_code="L1-01", source_entity_id="a", target_entity_id="b",
                            level_type="LEVEL_1", parameter_ratings={"Ownership and control": 5,
                            "Subsidiary financial materiality": 4, "Parent exposure and support": 3},
                            dependency_key="same-support", review_status="DEMO")
        self.assertEqual(relationship_score(edge)["score"], 76.25)
        from app.models import ScoreInputs
        inputs = ScoreInputs(provenance="DEMO", standalone=50, concentration=50, event=50, connected_stress={"b": (50, 50, 50)})
        result = calculate_counterparty(inputs, [edge, edge.model_copy(update={"relationship_id": "r2"})])
        self.assertEqual(len(result["contributions"]), 1)

    def test_methodology_specific_thresholds(self):
        self.assertEqual(suggest_parameter_rating("L1-01", "Ownership and control", 75)["rating"], 5)
        self.assertEqual(suggest_parameter_rating("L1-08", "Collateral utilisation", 110)["rating"], 4)
        self.assertEqual(suggest_parameter_rating("L1-08", "Collateral utilisation", 110.1)["rating"], 5)
        self.assertEqual(suggest_parameter_rating("L2-04", "Alternative funding coverage", 150)["rating"], 1)
        self.assertEqual(suggest_parameter_rating("L2-04", "Alternative funding coverage", 74)["rating"], 5)
        self.assertEqual(suggest_parameter_rating("L2-01", "Supplier replacement time", 6)["rating"], 4)
        with self.assertRaisesRegex(ValueError, "Qualitative"):
            suggest_parameter_rating("L1-02", "Voting and control rights", 50)

    def test_every_parameter_is_ratable_or_explicitly_manual(self):
        manual = []
        for relationship in methodology()["relationships"]:
            for parameter in relationship["parameters"]:
                try:
                    for value in (0, 0.5, 2, 5, 10, 20, 25, 35, 50, 75, 100, 150, 200):
                        result = suggest_parameter_rating(relationship["code"], parameter["name"], value)
                        self.assertIn(result["rating"], range(1, 6))
                except ValueError:
                    manual.append((relationship["code"], parameter["name"]))
        self.assertEqual(set(manual), {
            ("L1-02", "Voting and control rights"),
            ("L1-05", "Formal group classification"),
            ("L1-07", "Guarantee-chain complexity"),
            ("L1-09", "Ownership and control"),
            ("L2-05", "Sponsor ownership and control"),
        })


class GraphAndExposureTests(unittest.TestCase):
    def test_shortest_path_and_cycle(self):
        graph = MemoryGraphRepository()
        for name in "ABC":
            graph.upsert_entity(CanonicalEntity(canonical_entity_id=name, legal_name=name))
        ratings = {"Ownership and control": 3, "Subsidiary financial materiality": 3, "Parent exposure and support": 3}
        for source, target, key in (("A", "B", "ab"), ("B", "C", "bc"), ("C", "A", "ca")):
            graph.upsert_relationship(Relationship(relationship_id=key, relationship_code="L1-01",
                source_entity_id=source, target_entity_id=target, level_type="LEVEL_1", parameter_ratings=ratings))
        self.assertEqual(graph.connections("A", 2)[0]["level"], 1)
        self.assertEqual(graph.paths("A", "C", 2)[0]["relationship_ids"], ["ca"])
        self.assertIn(["A", "B", "C"], graph.cycles({"L1-01"}))

    def test_missing_loss_inputs_are_not_fabricated(self):
        exposures = [Exposure(exposure_id="e", entity_id="a", ead=100, synthetic=True)]
        self.assertIsNone(expected_loss(exposures[0]))
        self.assertIsNone(aggregate(exposures)["ecl"])
        self.assertEqual(expected_loss(exposures[0], 0.1, 0.4), 4)

    def test_facility_and_early_warning_formulas(self):
        facility = Facility(facility_id="f", entity_id="a", product="Guarantee", outstanding=100,
                            undrawn=200, ccf=0.5, funded=False)
        self.assertEqual(facility_ead(facility), 200)
        self.assertEqual(turnover_drop(100, 70)["severity"], "HIGH")
        self.assertEqual(sector_stress(80, 60, 50)["score"], 68)


class ResolutionTests(unittest.TestCase):
    def test_mock_identifier_matching(self):
        provider = MockEntityResolutionProvider()
        first = provider.add_or_update_record(SourceRecord(source_system="CRM", source_record_id="1", legal_name="Example", lei="LEI-1"))
        second = provider.add_or_update_record(SourceRecord(source_system="KYC", source_record_id="2", legal_name="Example Ltd", lei="LEI-1"))
        self.assertEqual(first["canonical_entity_id"], second["canonical_entity_id"])
        self.assertIsNone(first["provider_confidence"])

    def test_senzing_contract_fixture(self):
        class FixtureEngine:
            def add_record(self, source, record_id, payload):
                self.last_payload = json.loads(payload)
            def get_entity_by_record_id(self, source, record_id):
                return json.dumps({"RESOLVED_ENTITY": {"ENTITY_ID": 400011, "RECORDS": [
                    {"DATA_SOURCE": source, "RECORD_ID": record_id, "MATCH_KEY": "+NAME+LEI",
                     "MATCH_LEVEL_CODE": "RESOLVED", "ERRULE_CODE": "FIXTURE"}]}, "RELATED_ENTITIES": []})
            def get_entity_by_entity_id(self, entity_id):
                return json.dumps({"RESOLVED_ENTITY": {"ENTITY_ID": entity_id, "RECORDS": []}, "RELATED_ENTITIES": []})
        engine = FixtureEngine()
        provider = SenzingEntityResolutionProvider(engine)
        result = provider.add_or_update_record(SourceRecord(source_system="CRM", source_record_id="1", legal_name="Example", lei="LEI-1"))
        self.assertEqual(result["canonical_entity_id"], "SZ-400011")
        self.assertEqual(result["provider_evidence"]["match_key"], "+NAME+LEI")
        self.assertIsNone(result["provider_confidence"])
        self.assertEqual(engine.last_payload["DATA_SOURCE"], "CRM")

    def test_all_detectors_and_ancillary_evidence(self):
        registry = detector_registry({"L1-01": False})
        self.assertEqual(len(registry), 45)
        context = DetectionContext([{"relationship_code": "A-01", "source_entity_id": "a", "target_entity_id": "b", "evidence_ids": ["ev-1"]},
                                    {"relationship_code": "L1-01", "source_entity_id": "a", "target_entity_id": "b", "evidence_ids": ["ev-2"]}])
        self.assertTrue(registry["A-01"].detect(context)[0].evidence_only)
        self.assertEqual(registry["L1-01"].detect(context), [])


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.neo4j_uri = os.environ.get("NEO4J_URI")
        cls.mistral_api_key = os.environ.get("MISTRAL_API_KEY")
        os.environ["NEO4J_URI"] = ""
        os.environ["MISTRAL_API_KEY"] = ""
        os.environ["DATABASE_URL"] = "sqlite:///" + cls.temp.name.replace("\\", "/") + "/test.db"
        os.environ["API_WRITE_KEY"] = "test-key"
        os.environ["FORMULA_OVERRIDES_PATH"] = cls.temp.name.replace("\\", "/") + "/formula_overrides.json"
        from app.main import app
        cls.client = TestClient(app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        cls.client.app.state.services.metadata.engine.dispose()
        cls.temp.cleanup()
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("API_WRITE_KEY", None)
        os.environ.pop("FORMULA_OVERRIDES_PATH", None)
        if cls.neo4j_uri is None:
            os.environ.pop("NEO4J_URI", None)
        else:
            os.environ["NEO4J_URI"] = cls.neo4j_uri
        if cls.mistral_api_key is None:
            os.environ.pop("MISTRAL_API_KEY", None)
        else:
            os.environ["MISTRAL_API_KEY"] = cls.mistral_api_key

    def test_read_endpoints_and_authorization(self):
        self.assertEqual(self.client.get("/api/health").json()["mode"], "empty")
        self.assertEqual(self.client.get("/api/manufactured-counterparties").json(), [])
        self.assertNotEqual(self.client.get("/api/counterparties/E-ABC/risk").status_code, 200)
        self.assertEqual(self.client.post("/api/graph/entities", json={}).status_code, 403)

    def test_user_static_variables(self):
        url = "/api/formulas/variables"
        created = self.client.post(url, json={"name": "my_cap", "label": "My cap", "value": 42})
        self.assertEqual(created.status_code, 200)
        listed = [v for v in created.json()["variables"]["static"] if v.get("custom")]
        self.assertEqual([(v["key"], v["value"], v["category"]) for v in listed], [("uservar.my_cap", 42, "Custom variables")])
        self.assertEqual(self.client.post(url, json={"name": "my_cap", "label": "x", "value": 1}).status_code, 422)
        self.assertEqual(self.client.post(url, json={"name": "Bad Name", "label": "x", "value": 1}).status_code, 422)
        self.assertEqual(self.client.put(url + "/my_cap", json={"value": 7}).status_code, 200)
        saved = self.client.put("/api/formulas", json={"values": {"expr.final": "min(my_cap, incident_rate)"}})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.client.delete(url + "/my_cap").status_code, 422)  # still used by the Overall risk formula
        self.client.put("/api/formulas", json={"values": {"expr.final": ""}})
        deleted = self.client.delete(url + "/my_cap")
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse([v for v in deleted.json()["variables"]["static"] if v.get("custom")])

    def test_custom_expression_in_use_or_default(self):
        def custom():
            return next(c for c in self.client.get("/api/formulas").json()["custom"] if c["id"] == "final")
        put = lambda values: self.client.put("/api/formulas", json={"values": values})
        self.assertFalse(custom()["active"])
        self.assertEqual(put({"mode.final": "custom"}).status_code, 422)  # nothing saved yet
        # saved but not in use
        self.assertEqual(put({"expr.final": "min(100, standalone)", "mode.final": "default"}).status_code, 200)
        self.assertEqual((custom()["saved"], custom()["value"], custom()["active"]), ("min(100, standalone)", "", False))
        # in use
        self.assertEqual(put({"mode.final": "custom"}).status_code, 200)
        self.assertEqual((custom()["value"], custom()["active"]), ("min(100, standalone)", True))
        # back to the default; the text stays saved
        self.assertEqual(put({"mode.final": "default"}).status_code, 200)
        self.assertEqual((custom()["saved"], custom()["active"]), ("min(100, standalone)", False))
        # saving an expression without a choice puts it in use, as before
        self.assertEqual(put({"expr.final": "max(0, standalone)"}).status_code, 200)
        self.assertTrue(custom()["active"])
        self.assertEqual(self.client.post("/api/formulas/reset").status_code, 200)

    def test_turnover_jdm_thresholds_and_download(self):
        def evaluate(previous, current):
            return self.client.post("/api/early-warning/turnover", headers={"X-API-Key": "test-key"},
                                    json={"previous_quarter": previous, "current_quarter": current})

        for previous, current, decline, severity in (
            (100, 110, 0, "LOW"),
            (1, 0.9, 10, "LOW"),  # The unrounded decline is just below 10.
            (100, 90, 10, "MEDIUM"),
            (100, 80, 20, "HIGH"),
            (100, 65, 35, "HIGH"),
            (100, 64, 36, "CRITICAL"),
        ):
            with self.subTest(previous=previous, current=current):
                response = evaluate(previous, current)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["decline_percent"], decline)
                self.assertEqual(response.json()["severity"], severity)
        self.assertEqual(evaluate(0, 90).status_code, 422)

        catalog = self.client.get("/api/formulas").json()
        entry = next(item for section in catalog["sections"] for item in section["formulas"]
                     if item["name"] == "Turnover decline severity")
        download = self.client.get(f"/api/formulas/models/{entry['model']}.json")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.headers["Content-Disposition"], 'attachment; filename="turnover-decline.json"')
        self.assertIn("decisionTableNode", {node["type"] for node in download.json()["nodes"]})

        try:
            edited = self.client.put("/api/formulas", json={"values": {"turnover.low": 15}})
            self.assertEqual(edited.status_code, 200)
            self.assertEqual(evaluate(100, 90).json()["severity"], "LOW")
        finally:
            self.assertEqual(self.client.post("/api/formulas/reset").status_code, 200)
        self.assertEqual(evaluate(100, 90).json()["severity"], "MEDIUM")

    def test_scoring_jdm_download_and_custom_formula(self):
        import zen
        from app.scoring.engine import final_risk

        catalog = self.client.get("/api/formulas").json()
        entries = [item for section in catalog["sections"] for item in section["formulas"]]
        models = {item["model"] for item in entries if "model" in item}
        self.assertTrue({"category-scores", "early-warning", "exposure", "risk-scoring", "synthetic-inputs"} <= models)
        for name in models:
            response = self.client.get(f"/api/formulas/models/{name}.json")
            self.assertEqual(response.status_code, 200)
            zen.ZenEngine().create_decision(response.text).validate()
        self.assertEqual(self.client.get("/api/formulas/models/missing.json").status_code, 404)

        try:
            saved = self.client.put("/api/formulas", json={"values": {"expr.final": "clip(standalone * 2 + -7 % 3)"}})
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(final_risk(10, 0, 0, 0)["score"], 22)
            catalog = saved.json()
            entry = next(item for section in catalog["sections"] for item in section["formulas"]
                         if item["name"] == "Overall risk score")
            download = self.client.get(f"/api/formulas/models/{entry['model']}.json")
            self.assertEqual(download.status_code, 200)
            model = zen.ZenEngine().create_decision(download.text)
            self.assertEqual(model.evaluate({"inputs": {"standalone": 10}})["result"]["result"]["value"], 22)
            invalid = self.client.put("/api/formulas", json={"values": {"expr.final": "standalone / 0"}})
            self.assertEqual(invalid.status_code, 422)
            self.assertEqual(final_risk(10, 0, 0, 0)["score"], 22)
        finally:
            self.assertEqual(self.client.post("/api/formulas/reset").status_code, 200)

        scenario = self.client.post("/api/calculate/scenario-severity", headers={"X-API-Key": "test-key"},
                                    json={"trigger_stress": 80, "connectivity": 80, "contagion": 80})
        self.assertEqual(scenario.json(), {"score": 80})

    def test_network_risk_custom_expression(self):
        from app.scoring.engine import network_risk

        catalog = self.client.get("/api/formulas").json()
        custom = next(item for item in catalog["custom"] if item["id"] == "network")
        self.assertEqual(custom["default"], "100 * (1 - survival)")
        try:
            saved = self.client.put("/api/formulas", json={"values": {"expr.network": "max(strongest, total / 2)"}})
            self.assertEqual(saved.status_code, 200)
            self.assertAlmostEqual(network_risk([20, 30]), 30)
            self.assertAlmostEqual(network_risk([]), 0)
            self.assertEqual(self.client.put("/api/formulas", json={"values": {"expr.network": "foo * 2"}}).status_code, 422)
            self.assertAlmostEqual(network_risk([20, 30]), 30)
        finally:
            self.assertEqual(self.client.post("/api/formulas/reset").status_code, 200)
        self.assertAlmostEqual(network_risk([20, 30]), 44)

    def test_fixed_rule_custom_expressions(self):
        from app.exposure.service import utilization
        from app.manufacture_data.synthetic_model import estimate_recovery, net_exposure, systemic_importance
        from app.scoring.engine import normalize_rating

        categories = {"Exposure": {"score": 40}, "Sector": {"score": 50}, "Operational": {"score": 60}}
        before = (normalize_rating(3), utilization(50, 200), net_exposure(100, 30), systemic_importance(categories), estimate_recovery(100, 80, .25, .5))
        try:
            values = {"expr.rule.normalise": "rating * 10", "expr.rule.utilisation": "outstanding / limit", "expr.rule.net_exposure": "ead - collateral * 2",
                      "expr.rule.systemic": "max(exposure, sector, operational)", "expr.rule.eligible_collateral": "market_value / 2"}
            self.assertEqual(self.client.put("/api/formulas", json={"values": values}).status_code, 200)
            self.assertEqual(normalize_rating(3), 30)
            self.assertAlmostEqual(utilization(50, 200), .25)
            self.assertEqual(net_exposure(100, 30), 40)
            self.assertEqual(systemic_importance(categories), 60)
            self.assertEqual(estimate_recovery(100, 80, .25, .5)["eligible_collateral"], 40)
            self.assertEqual(self.client.put("/api/formulas", json={"values": {"expr.rule.normalise": "rating *"}}).status_code, 422)
            entry = next(item for section in self.client.get("/api/formulas").json()["sections"] for item in section["formulas"] if item["id"] == "rule:net exposure")
            self.assertEqual(entry["expression"], "ead - collateral * 2")
        finally:
            self.assertEqual(self.client.post("/api/formulas/reset").status_code, 200)
        self.assertEqual((normalize_rating(3), utilization(50, 200), net_exposure(100, 30), systemic_importance(categories), estimate_recovery(100, 80, .25, .5)), before)

    def test_edited_formulas_reach_stored_scores_and_reset(self):
        from app.main import load_manufactured_record
        batch_id, records = generate_counterparties(1)
        services = self.client.app.state.services
        before = (dict(services.graph.entities), dict(services.graph.relationships), list(services.exposures))

        def restore():
            self.client.delete(f"/api/counterparties/{records[0]['entity']['canonical_entity_id']}")
            services.graph.entities, services.graph.relationships = before[0], before[1]
            services.exposures[:] = before[2]
        self.addCleanup(restore)
        services.metadata.save_manufactured_batch(batch_id, records)
        load_manufactured_record(services.graph, services.exposures, services.risk_inputs, records[0])
        catalog = self.client.get("/api/formulas").json()
        self.assertFalse(catalog["edited"])
        self.assertIn("Early warning", [section["title"] for section in catalog["sections"]])
        static = {item["key"]: item for item in catalog["variables"]["static"]}
        self.assertEqual(static["credit.leverage_cap"]["usedIn"], ["Credit"])
        self.assertNotIn("credit.w_leverage", static)
        for name, node in catalog["hierarchy"].items():
            for term, target in node["links"].items():
                self.assertIn(target, catalog["hierarchy"], f"{name}: {term}")
                self.assertIn(term.lower(), node["expression"].lower(), name)
        self.assertNotIn("gen.pd.low", static)
        self.assertIn("band.final.high", static)
        dynamic = self.client.get(f"/api/counterparties/{records[0]['entity']['canonical_entity_id']}/variables").json()
        self.assertEqual(dynamic["var:ead"], records[0]["metrics"]["ead"])
        self.assertIn("comp:final", dynamic)
        self.assertIn("cat:Credit", dynamic)
        bad = self.client.put("/api/formulas", json={"values": {"final.standalone": .9}})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("add up to 1", bad.json()["detail"])
        edited = self.client.put("/api/formulas", json={"values": {
            "final.standalone": .55, "final.network": .25, "indicator.leverage": 0.5, "credit.w_leverage": .25, "credit.w_cover": .55}})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["recalculated"], 1)
        record = self.client.get("/api/manufactured-counterparties").json()[0]
        leverage = next(item for item in record["early_warning_indicators"] if item["indicator"] == "Net debt / EBITDA")
        self.assertTrue(leverage["threshold"].startswith("≥ 0.5"))
        self.assertTrue(record["category_scores"]["Credit"]["formula"].startswith("0.25*"))
        risk = self.client.get(f"/api/counterparties/{record['company']['id']}/risk").json()
        self.assertEqual(risk["final_risk"]["weights"]["standalone"], .55)
        self.assertEqual(risk["final_risk"]["score"], record["risk"]["score"])
        read_only = self.client.put("/api/formulas", json={"values": {"text.var.ead": "Bank exposure"}})
        self.assertEqual(read_only.status_code, 422)
        more = self.client.put("/api/formulas", json={"values": {"band.level.moderate": 30, "band.final.moderate": 25}})
        self.assertEqual(more.status_code, 200, more.text)
        self.assertEqual(self.client.get("/api/methodology").json()["final_bands"][1][0], 25)
        self.assertEqual(self.client.put("/api/formulas", json={"values": {"text.rating.L1-01.0": "nope"}}).status_code, 422)
        self.assertEqual(self.client.put("/api/formulas", json={"values": {"band.final.moderate": 90}}).status_code, 422)
        swapped = self.client.put("/api/formulas", json={"values": {"src.final.standalone": "cat:Legal"}})
        self.assertEqual(swapped.status_code, 200, swapped.text)
        record = self.client.get("/api/manufactured-counterparties").json()[0]
        risk = self.client.get(f"/api/counterparties/{record['company']['id']}/risk").json()
        self.assertEqual(risk["final_risk"]["inputs"]["standalone"], record["category_scores"]["Legal"]["score"])
        self.assertEqual(self.client.put("/api/formulas", json={"values": {"src.final.event": "var:missing"}}).status_code, 422)
        self.assertEqual(self.client.post("/api/formulas/reset").json()["edited"], False)
        restored = self.client.get("/api/manufactured-counterparties").json()[0]
        self.assertEqual(restored["category_scores"]["Credit"]["score"], records[0]["category_scores"]["Credit"]["score"])

    def test_risk_copilot_retrieves_record_and_graph(self):
        from app.main import load_manufactured_record
        batch_id, records = generate_counterparties(1)
        services = self.client.app.state.services
        services.metadata.save_manufactured_batch(batch_id, records)
        load_manufactured_record(services.graph, services.exposures, services.risk_inputs, records[0])
        entity_id = records[0]["entity"]["canonical_entity_id"]
        with patch("app.copilot.agent.ai_configured", return_value=False):
            response = self.client.post("/api/risk-copilot/ask", json={
                "question": "Which entities are connected?", "entity_id": entity_id})
        self.assertEqual(response.status_code, 200, response.text)
        answer = response.json()
        self.assertIn(records[0]["company"]["name"], answer["answer"])
        self.assertEqual(answer["sources"][0]["store"], "PostgreSQL")
        self.assertNotIn("Neo4j", [source["store"] for source in answer["sources"]])

    def test_generate_with_neo4j_audits_request_count(self):
        from fastapi import Request
        from app.main import ManufactureRequest, Services, manufacture_counterparties
        from fake_senzing import FakeSenzingEngine
        metadata = MagicMock()
        metadata.engine.dialect.name = "postgresql"
        neo4j = MagicMock()
        engine = FakeSenzingEngine()
        services = Services(MemoryGraphRepository(), neo4j, SenzingEntityResolutionProvider(engine), metadata, [], {})
        request = Request({"type": "http", "client": ("testclient", 1234)})
        result = manufacture_counterparties(ManufactureRequest(count=1), request, services)
        self.assertEqual(result["created_count"], 1)
        metadata.audit.assert_called_once_with("local-user", "manufacture_counterparties",
                                               result["batch_id"], {"count": 1})
        record = metadata.save_manufactured_batch.call_args.args[1][0]
        # Senzing is given attributes only: no relationship pointers, roles or types.
        for payload in engine.payloads.values():
            self.assertFalse([feature for feature in payload["FEATURES"]
                              if any(key.startswith("REL_") or key == "RELATIONSHIP_TYPE" for key in feature)])
        # No made-up pairing code. Each pair is related only because the two records hold the same attribute value.
        self.assertNotIn("LINK_REFERENCE", json.dumps(list(engine.payloads.values())))
        held = {record_id: {tuple(sorted(feature.items())) for feature in payload["FEATURES"]}
                for record_id, payload in engine.payloads.items()}
        for edge in [record["relationship"], *record["graph_relationships"]]:
            self.assertTrue(held[edge["source_entity_id"]] & held[edge["target_entity_id"]] - {
                (("RECORD_TYPE", "ORGANIZATION"),), (("RECORD_TYPE", "PERSON"),)})
        # Every record carries its own identity attributes, not only a name.
        for payload in engine.payloads.values():
            kinds = {key for feature in payload["FEATURES"] for key in feature}
            self.assertLessEqual({"ADDR_LINE1", "PHONE_NUMBER", "EMAIL_ADDRESS"}, kinds)
        # Every edge Neo4j receives was found through Senzing and typed by the rules.
        upserted = [call.args[0] for call in neo4j.upsert_relationship.call_args_list]
        self.assertGreater(len(upserted), 15)
        self.assertTrue(all(edge.discovery["method"] == "SENZING_RULES" and edge.discovery["senzing_match_key"]
                            and edge.discovery["rule_confidence"] > 0 for edge in upserted))
        self.assertEqual({edge.relationship_id for edge in upserted},
                         {edge["relationship_id"] for edge in [record["relationship"], *record["graph_relationships"]]})
        neo4j.save_manufactured_view.assert_called_once()
        node_ids = {node["id"] for node in record["graph_data"]["nodes"]}
        self.assertLessEqual(node_ids, set(engine.payloads))
        for node in record["graph_data"]["nodes"]:
            expected_type = "PERSON" if node["entityType"] == "PERSON" else "ORGANIZATION"
            self.assertEqual(engine.payloads[node["id"]]["FEATURES"][0]["RECORD_TYPE"], expected_type)
            self.assertEqual(services.graph.entities[node["id"]].senzing_entity_id, str(engine.entity_ids[node["id"]]))

    def test_manufactured_relationship_screening(self):
        from datetime import date
        from unittest.mock import patch
        from app.main import Services, graph_view_with_senzing, load_manufactured_record
        from app.scoring.graph_risk import address_counts, relationship_screening

        _, records = generate_counterparties(2)
        counts = address_counts(entity for record in records
                                for entity in [record["entity"], record["related_entity"], *record["related_entities"]])
        for index, record in enumerate(records):
            entities = {entity["canonical_entity_id"]: entity
                        for entity in [record["entity"], *record["related_entities"]]}
            nodes = {node["id"]: node for node in record["graph_data"]["nodes"]}
            self.assertEqual(
                sorted(nodes[key]["level"] for key, entity in entities.items() if entity["sanctions_record_id"]),
                ["LEVEL_1", "LEVEL_2"] if index == 0 else [],
            )
            scores = {edge["relationshipId"]: edge["riskScore"] for edge in record["graph_data"]["edges"]}
            self.assertEqual(any(row["riskFactors"]["OpenSanctions record IDs"] != "None"
                                 for row in record["relationships"]), index == 0)
            self.assertTrue(any(row["riskFactors"]["Evidence contribution"] != "Evidence unavailable"
                                for row in record["relationships"]))
            for row in record["relationships"]:
                score, factors, workout = relationship_screening(
                    entities[row["entityA"]], entities[row["entityB"]], counts,
                    row["taxonomyId"].removeprefix("TX-"), row["keyAttributes"],
                    date.fromisoformat(row["lastRefreshed"]),
                )
                self.assertEqual(scores[row["relationshipId"]], score)
                self.assertEqual(row["riskScore"], score)
                self.assertEqual(row["riskFactors"], factors)
                self.assertEqual(row["riskWorkout"], workout)

        record = records[0]
        graph = MemoryGraphRepository()
        load_manufactured_record(graph, [], {}, record)
        root = record["entity"]["canonical_entity_id"]
        links = {frozenset((edge["from"], edge["to"])) for edge in record["graph_data"]["edges"]}
        row = record["relationships"][0]
        shared_address = {"ADDR_FULL": "1 Network Test Road"}
        for key in (row["entityA"], row["entityB"]):
            graph.entities[key].addresses = [shared_address]
        for index in range(4):
            graph.upsert_entity(CanonicalEntity(canonical_entity_id=f"OUTSIDE-{index}", legal_name=f"Occupant {index}",
                                                addresses=[shared_address]))
        row["riskScore"] = -1  # Emulate a stale score in the persisted view.
        services = Services(graph, None, MagicMock(), MagicMock(), [], {})
        with patch("app.main.manufactured_network", return_value=(set(graph.entities), links)):
            view = graph_view_with_senzing(services, root, record)
        rescored = next(item for item in view["relationships"] if item["relationshipId"] == row["relationshipId"])
        edge = next(item for item in view["graph_data"]["edges"] if item["relationshipId"] == row["relationshipId"])
        self.assertEqual(rescored["riskFactors"]["Shared address entity count"], "6")
        self.assertEqual(rescored["riskFactors"]["Address vulnerability"], "Yes")
        self.assertGreaterEqual(rescored["riskScore"], 10)
        self.assertEqual(edge["riskScore"], rescored["riskScore"])
        self.assertEqual(rescored["riskWorkout"]["result"], f"{edge['riskScore']:g} / 100")
        sanctions_by_node = {node["id"]: node["sanctionsRecordId"] for node in view["graph_data"]["nodes"]}
        self.assertIsNone(sanctions_by_node[root])
        self.assertEqual({key: value for key, value in sanctions_by_node.items() if value},
                         {key: entity.sanctions_record_id for key, entity in graph.entities.items()
                          if entity.sanctions_record_id})

        address = {"ADDR_FULL": "10 High St., London"}
        occupants = [{"canonical_entity_id": str(index), "addresses": [address, address]}
                     for index in range(6)]
        occupants[1]["addresses"] = [{"ADDR_FULL": "10 high st london"}]
        occupants[0]["senzing_entity_id"] = "1"
        duplicate = {**occupants[0], "canonical_entity_id": "duplicate"}
        attrs = {"purchase share": "25%"}
        score, factors, _ = relationship_screening(
            *occupants[:2], address_counts([*occupants[:3], duplicate]), "L2-01", attrs, date.today(),
        )
        self.assertEqual(score, 45)
        self.assertEqual(factors["Shared address entity count"], "3")
        self.assertEqual(factors["Address vulnerability"], "No")
        score, factors, _ = relationship_screening(
            *occupants[:2], address_counts(occupants), "L2-01", attrs, date.today(),
        )
        self.assertEqual(score, 55)
        self.assertEqual(factors["Score calculation"], "10 address + 0 sanctions + 45 evidence")
        self.assertEqual(relationship_screening(*occupants[:2], address_counts(occupants[:2]),
                                                 "L2-01", {}, date.today())[0], 0)
        listed = {**occupants[0], "sanctions_record_id": "example", "legal_name": "Listed entity"}
        score, factors, _ = relationship_screening(
            listed, occupants[1], address_counts(occupants[:2]), "L2-01", attrs, date.today(),
        )
        self.assertEqual(score, 75)
        self.assertEqual(factors["Sanctioned entities"], "Listed entity")
        self.assertEqual(factors["Score calculation"], "0 address + 30 sanctions + 45 evidence")
        score, factors, workout = relationship_screening(
            listed, occupants[1], address_counts(occupants), "L2-01", {"purchase share": "35%"}, date.today(),
        )
        self.assertEqual(score, 100)
        self.assertEqual(factors["Score calculation"], "10 address + 30 sanctions + 60 evidence")
        self.assertEqual(workout["work"], "60 + 30 + 10")
        self.assertEqual(workout["result"], "100 / 100")
        self.assertEqual([item["result"] for item in workout["children"]], ["60 points", "30 points", "10 points"])
        self.assertEqual(workout["children"][0]["children"][0]["children"][0]["work"], "35%")

    def test_manufactured_records_are_complete_and_persisted(self):
        batch_id, records = generate_counterparties(3)
        self.assertEqual(len({record["entity"]["canonical_entity_id"] for record in records}), 3)
        self.assertEqual({record["company"]["riskLevel"] for record in records},
                         {"LOW", "MODERATE", "CRITICAL"})
        for record in records:
            self.assertTrue(record["synthetic_data"])
            self.assertEqual(record["provenance"], "DEMO")
            self.assertEqual(record["expected_credit_loss"], round(record["exposure"]["ead"] * record["exposure"]["pd"] * record["exposure"]["lgd"], 4))
            from app.models import ScoreInputs
            scored = [Relationship.model_validate(record["relationship"])]
            for payload in record["graph_relationships"]:
                edge = Relationship.model_validate(payload)
                if edge.parameter_ratings:
                    other = edge.target_entity_id if edge.source_entity_id == record["company"]["id"] else edge.source_entity_id
                    scored.append(edge.model_copy(update={"source_entity_id": record["company"]["id"], "target_entity_id": other}))
            eads = {record["related_entity"]["canonical_entity_id"]: record["related_exposure"]["ead"]}
            eads.update({row["entity_id"]: row["ead"] for row in record.get("related_exposures", [])})
            self.assertEqual(record["risk"]["score"], calculate_counterparty(
                ScoreInputs.model_validate(record["risk_inputs"]), scored, eads)["final_risk"]["score"])
            self.assertEqual(set(record["category_scores"]), set(CATEGORIES))
            self.assertEqual(len(record["risks"]), 15)
            direct = [row for row in record["relationships"] if row["level"] == "LEVEL_1"]
            self.assertGreaterEqual(len(direct), 10)
            self.assertLessEqual(len(direct), 12)
            catalog = {f'TX-{item["ID"]}': item for item in taxonomy()["relationships"]
                       if item.get("Level") in {"Level 1", "Level 2"}}
            found = {row["taxonomyId"] for row in record["relationships"]}
            # Ten direct entities cannot cover all 11 Level 1 types, so one optional type may be missing.
            self.assertLessEqual(found, set(catalog))
            self.assertGreaterEqual(len(found & {key for key in catalog if "L1-" in key}), 10)
            self.assertEqual({key for key in catalog if "L2-" in key}, found & {key for key in catalog if "L2-" in key})
            self.assertEqual(len(record["graph_data"]["edges"]), len(record["relationships"]))
            graph_edges = {edge["relationship_id"]: edge for edge in record["graph_relationships"]}
            evidence_by_id = {item["evidence_id"]: item for item in record["evidence_records"]}
            labels = {node["id"]: node["label"] for node in record["graph_data"]["nodes"]}
            self.assertEqual(len(labels), len(set(labels.values())))
            display_edges = {edge["relationshipId"]: edge for edge in record["graph_data"]["edges"]}
            for row in record["relationships"]:
                item = catalog[row["taxonomyId"]]
                edge = graph_edges[row["relationshipId"]]
                self.assertEqual(row["level"], item["Level"].upper().replace(" ", "_"))
                self.assertEqual(row["level"], edge["level_type"])
                self.assertEqual(row["category"], item["Relationship Category"])
                self.assertEqual(row["type"], item["Relationship Type"])
                self.assertEqual(row["type"], edge["relationship_type"])
                self.assertEqual(row["type"], display_edges[row["relationshipId"]]["type"])
                self.assertEqual(list(row["keyAttributes"]), item["Evidence / Key Attributes"].split("; "))
                self.assertTrue(all(row["keyAttributes"].values()))
                self.assertEqual(row["keyAttributes"], evidence_by_id[row["sourceIds"][0]]["key_attributes"])
                if item["ID"] == "L1-02":
                    self.assertEqual(labels[row["entityA"]], record["company"]["identity"]["uboName"])
                if item["ID"] == "L1-06":
                    self.assertEqual(row["keyAttributes"]["guarantee amount"], f'INR {row["exposure"]["amount"]:,.2f} Cr')
            for row in direct:
                self.assertEqual(row["entityB"], record["company"]["id"])
                children = [child for child in record["relationships"]
                            if child["level"] == "LEVEL_2" and row["entityA"] in (child["entityA"], child["entityB"])]
                if row["taxonomyId"] in {"TX-L1-02", "TX-L1-04"}:
                    self.assertEqual(len(children), 0)
                else:
                    self.assertIn(len(children), range(5, 8))
            self.assertGreater(record["network_risk_score"], 0)
            for category in ("Contagion", "Operational", "Ownership", "Legal"):
                self.assertGreaterEqual(record["category_scores"][category]["score"], 0)
            self.assertEqual(record["net_exposure"]["amount"], round(max(0, record["exposure"]["ead"] - record["collateral"]["amount"]), 2))
            self.assertEqual(record["estimated_recovery"]["amount"], record["recovery"]["estimated_recovery"])
            self.assertEqual(score_categories(record["metrics"]), record["category_scores"])
            for card in record["risks"]:
                # The workout's last line is the card's score, so the shown arithmetic cannot drift from it.
                self.assertEqual(float(card["workout"][-1]["result"]), card["score"]["score"])
            for indicator in record["early_warning_indicators"]:
                self.assertEqual(indicator["workout"][-1]["result"], indicator["status"])
            self.assertTrue(record["company"]["identity"]["legalName"])
            self.assertGreater(record["company"]["businessProfile"]["revenue"]["amount"], 0)
            products = [item for item in record["exposure_breakdown"] if item["dimension"] == "PRODUCT"]
            self.assertEqual([item["label"] for item in products], ["Term Loan", "Working Capital", "Bank Guarantees", "Letters of Credit", "Derivatives (PFE)"])
            self.assertAlmostEqual(sum(item["amount"] for item in products), record["exposure"]["ead"])
            self.assertAlmostEqual(record["funded_exposure"]["amount"] + record["unfunded_exposure"]["amount"], record["exposure"]["ead"])
            self.assertEqual(record["potential_future_exposure"]["amount"], products[-1]["amount"])
            self.assertTrue(5 <= len(record["assets"]) <= 8)
            self.assertTrue(2 <= len(record["guarantees"]) <= 4)
            self.assertEqual(len(record["contagion_paths"]), len([row for row in record["relationships"] if row["level"] == "LEVEL_2"]))
            self.assertTrue(all(len(path["hops"]) == 3 for path in record["contagion_paths"]))
            self.assertEqual(len(record["early_warning_indicators"]), 7)
            prior = record["early_warning_previous_inputs"]
            self.assertLess(prior["as_of"], record["generated_at"][:10])
            by_name = {item["indicator"]: item for item in record["early_warning_indicators"]}
            self.assertEqual(by_name["Bank exposure utilisation"]["previous"],
                             f"{prior['ead'] / prior['limit'] * 100:,.1f}%")
            self.assertEqual(by_name["Top supplier concentration"]["previous"],
                             f"{prior['supplier_share']:,.1f}%")
            self.assertTrue(all(item["status"] in ("Breached", "Watch", "Within Threshold")
                                for item in record["early_warning_indicators"]))
            self.assertTrue(all(item["formula"] and item["provenance"] == "DEMO"
                                for item in record["early_warning_indicators"]))
        with tempfile.TemporaryDirectory() as directory:
            engine = create_engine("sqlite:///" + directory.replace("\\", "/") + "/manufactured.db")
            store = MetadataStore(engine)
            store.save_manufactured_batch(batch_id, records)
            self.assertEqual(len(MetadataStore(engine).manufactured_counterparties()), 3)
            engine.dispose()
        with self.assertRaises(ValueError):
            generate_counterparties(1001)

    def test_recovery_formula_caps_at_ead(self):
        result = estimate_recovery(ead=100, collateral_market_value=200, haircut=.1, lgd=.5)
        self.assertEqual(result["estimated_recovery"], 100)

    def test_demo_profile_assessment_calculates_all_cards(self):
        profile = {"ead": 250, "collateral": 100, "revenue": 1000, "ebitda": 150,
                   "assets": 1400, "liabilities": 700, "debt": 500, "cash": 80,
                   "country": "India", "sector": "Manufacturing", "connected_exposure": 50,
                   "dependency_score": 40, "owner_share": 65, "supplier_share": 30,
                   "customer_share": 20, "relationship_count": 3,
                   "operational_event_count": 1, "legal_event_count": 0, "as_of": "2026-09-28"}
        response = self.client.post("/api/demo/category-assessment", json=profile)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual({row["category"] for row in result["risks"]}, set(CATEGORIES))
        self.assertEqual(result["net_exposure"], 150)
        self.assertGreater(result["estimated_recovery"], 100)
        self.assertEqual(result["provenance"], "DEMO")

    def test_manufactured_sections_are_stored_without_graph_payload(self):
        batch_id, records = generate_counterparties(1)
        original = records[0]
        with tempfile.TemporaryDirectory() as directory:
            engine = create_engine("sqlite:///" + directory.replace("\\", "/") + "/legacy.db")
            store = MetadataStore(engine)
            try:
                store.save_manufactured_batch(batch_id, [original])
                stored = store.manufactured_counterparties()[0]
                self.assertEqual(stored["company"]["id"], original["company"]["id"])
                self.assertEqual(len(stored["assets"]), len(original["assets"]))
                self.assertNotIn("graph_data", stored)
                self.assertNotIn("relationships", stored)
                entity_id = original["entity"]["canonical_entity_id"]
                self.assertEqual(store.manufactured_section(entity_id, "exposure")["exposure"]["ead"], original["exposure"]["ead"])
                self.assertEqual(len(store.manufactured_section(entity_id, "assets_recovery")["assets"]), len(original["assets"]))
                self.assertEqual(len(store.manufactured_section(entity_id, "early_warning")["early_warning_indicators"]), len(original["early_warning_indicators"]))
                self.assertEqual(store.manufactured_section(entity_id, "contagion")["network_risk_score"], original["network_risk_score"])
                from app.copilot.rag import run_tool
                graph = MagicMock()
                graph.manufactured_view.return_value = {"graph_data": original["graph_data"],
                                                        "relationships": original["relationships"]}
                graph.connections.return_value = [{"id": "NODE-1", "level": 1}]
                graph_result = run_tool("get_relationship_graph", entity_id, store, graph)
                self.assertEqual(graph_result["sources"][0]["store"], "Neo4j")
                self.assertEqual(graph_result["data"]["connections"][0]["id"], "NODE-1")
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
