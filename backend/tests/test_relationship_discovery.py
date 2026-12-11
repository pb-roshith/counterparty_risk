import copy
import json
import re
import unittest
from unittest.mock import MagicMock

from sqlalchemy import create_engine

from app.configuration.registry import taxonomy
from app.entity_resolution.providers import SenzingEntityResolutionProvider
from app.graph.repository import MemoryGraphRepository
from app.main import Services, manufactured_network
from app.manufacture_data.manufacturing import finalize_counterparty, generate_counterparties, plan_counterparties
from app.manufacture_data.organization import senzing_records
from app.manufacture_data.relationships import SHARED_ACCOUNTS, SHARED_IDENTIFIER
from app.metadata.store import MetadataStore
from app.models import CanonicalEntity, Relationship
from app.relationship_discovery.discovery import ancillary_codes, discover_relationships, shared_feature_links
from app.relationship_discovery.rules import classify, rules

LABELS = {item["ID"]: item["Evidence / Key Attributes"].split("; ")
          for item in taxonomy()["relationships"] if item.get("Level") in {"Level 1", "Level 2"}}
LINK = {"match_level": "POSSIBLY_RELATED", "match_key": "+OTHER_ID", "errule_code": "SFF"}


def planned(count=1):
    _, plans = plan_counterparties(count)
    return plans


def senzing_links(plan):
    return shared_feature_links({payload["RECORD_ID"]: payload for _, payload in senzing_records(plan)})


def first_fact(plan, code):
    return next(fact for fact in plan["source_facts"] if list(fact["attributes"]) == LABELS[code])


class RuleTests(unittest.TestCase):
    def test_every_workbook_type_has_a_distinct_rule(self):
        self.assertEqual(len(rules()), 25)
        self.assertEqual(len({rule.labels for rule in rules()}), 25)
        self.assertEqual(len({(rule.role_a, rule.role_b) for rule in rules()}), 25)

    def test_types_come_from_evidence_not_from_the_generator(self):
        for record in generate_counterparties(2)[1]:
            facts = {fact["relationship_id"]: fact for fact in record["source_facts"]}
            for edge in [record["relationship"], *record["graph_relationships"]]:
                self.assertEqual(LABELS[edge["relationship_code"]], list(facts[edge["relationship_id"]]["attributes"]))
                self.assertEqual(edge["discovery"]["method"], "SENZING_RULES")
                self.assertTrue(edge["discovery"]["senzing_match_key"])
            codes = {edge["relationship_code"] for edge in record["graph_relationships"]} | {"L2-01"}
            self.assertLessEqual(codes, set(LABELS))
            self.assertTrue({code for code in LABELS if code.startswith("L2-")} <= codes)

    def test_source_facts_carry_no_relationship_type(self):
        for fact in planned(2)[0]["source_facts"]:
            self.assertFalse({"relationship_code", "relationship_type", "taxonomyId", "level_type"} & set(fact))
            self.assertIsNone(re.search(r"\bL[12]-\d\d\b|\bA-\d\d\b", json.dumps(fact)))

    def test_direction_follows_roles_and_checks_adjust_confidence(self):
        plan = planned()[0]
        entities = {entity["canonical_entity_id"]: entity for entity in [plan["entity"], *plan["related_entities"]]}
        fact = first_fact(plan, "L1-01")
        forward = classify(fact, entities, LINK)
        flipped = copy.deepcopy(fact)
        flipped["parties"].reverse()
        reversed_result = classify(flipped, entities, LINK)
        self.assertEqual(forward.relationship_code, "L1-01")
        self.assertEqual((forward.source_entity_id, forward.target_entity_id),
                         (reversed_result.source_entity_id, reversed_result.target_entity_id))
        minority = copy.deepcopy(fact)
        minority["attributes"]["ownership %"] = "30%"
        weaker = classify(minority, entities, LINK)
        self.assertEqual(weaker.relationship_code, "L1-01")
        self.assertLess(weaker.confidence, forward.confidence)
        self.assertIn("checks failed: ownership above 50%", weaker.explanation)

    def test_no_evidence_means_no_relationship_type(self):
        plan = planned()[0]
        entities = {entity["canonical_entity_id"]: entity for entity in [plan["entity"], *plan["related_entities"]]}
        fact = copy.deepcopy(first_fact(plan, "L1-06"))
        fact["attributes"] = {"note": "shared office"}
        self.assertIsNone(classify(fact, entities, LINK))
        fact["attributes"] = {label: value for label, value in list(first_fact(plan, "L1-06")["attributes"].items())[:2]}
        self.assertIsNone(classify(fact, entities, LINK))

    def test_a_person_cannot_hold_a_corporate_relationship(self):
        plan = planned()[0]
        entities = {entity["canonical_entity_id"]: entity for entity in [plan["entity"], *plan["related_entities"]]}
        fact = first_fact(plan, "L1-01")
        person = next(entity["canonical_entity_id"] for entity in plan["related_entities"] if entity["entity_type"] == "Person")
        swapped = copy.deepcopy(fact)
        swapped["parties"][0]["entity_id"] = person
        result = classify(swapped, entities, LINK)
        self.assertIn("both parties are organisations", result.explanation)
        self.assertLess(result.confidence, classify(fact, entities, LINK).confidence)


class DiscoveryTests(unittest.TestCase):
    def test_only_pairs_senzing_related_become_relationships(self):
        plan = planned()[0]
        links = senzing_links(plan)
        fact = first_fact(plan, "L1-06")
        pair = {party["entity_id"] for party in fact["parties"]}
        kept = [link for link in links if {link["a"], link["b"]} != pair]
        result = discover_relationships(plan, kept)
        self.assertEqual([item["fact_id"] for item in result["unconfirmed"]], [fact["fact_id"]])
        self.assertNotIn(fact["relationship_id"], {item["fact"]["relationship_id"] for item in result["relationships"]})
        record = finalize_counterparty(copy.deepcopy(plan), kept)
        self.assertNotIn(fact["relationship_id"], {edge["relationship_id"] for edge in record["graph_relationships"]})
        self.assertNotIn(fact["relationship_id"], {edge["relationshipId"] for edge in record["graph_data"]["edges"]})
        self.assertEqual(len(record["graph_relationships"]), len(plan["source_facts"]) - 2)

    def test_no_senzing_links_means_no_relationships(self):
        record = finalize_counterparty(planned()[0], [])
        self.assertEqual(record["relationships"], [])
        self.assertEqual(record["graph_data"]["edges"], [])
        self.assertIsNone(record["relationship"])
        self.assertEqual(len(record["discovery"]["unconfirmed"]), len(record["source_facts"]))

    def test_shared_attributes_without_evidence_are_ancillary_clusters_not_edges(self):
        plan = planned()[0]
        payloads = {payload["RECORD_ID"]: payload for _, payload in senzing_records(plan)}
        evidenced = {frozenset(party["entity_id"] for party in fact["parties"]) for fact in plan["source_facts"]}
        # Two entities nothing connects, which happen to hold the same office address.
        linked = {frozenset((link["a"], link["b"])) for link in shared_feature_links(payloads)}
        left, right = next((a, b) for a in payloads for b in payloads
                           if a < b and frozenset((a, b)) not in evidenced | linked and a != plan["company"]["id"] != b)
        address = next(feature for feature in payloads[left]["FEATURES"] if "ADDR_LINE1" in feature)
        payloads[right]["FEATURES"].append(dict(address))
        result = discover_relationships(plan, shared_feature_links(payloads))
        # Entities that already share the address with others join those entities' cluster.
        self.assertTrue(any(item["code"] == "A-01" and {left, right} <= set(item["entities"]) for item in result["ancillary"]))
        edge_pairs = {frozenset(party["entity_id"] for party in item["fact"]["parties"]) for item in result["relationships"]}
        self.assertNotIn(frozenset((left, right)), edge_pairs)
        self.assertEqual(len(result["relationships"]), len(plan["source_facts"]))
        self.assertEqual(ancillary_codes("+ADDRESS+OTHER_ID+PHONE-RECORD_TYPE"), ["A-01", "A-03"])
        self.assertEqual(ancillary_codes("+OTHER_ID"), [])

    def test_nodes_without_a_discovered_edge_are_not_drawn(self):
        plan = planned()[0]
        # A UBO is a person with no other relationships, so without this edge it has nothing left to connect to.
        fact = first_fact(plan, "L1-02")
        member = next(party["entity_id"] for party in fact["parties"] if party["entity_id"] != plan["company"]["id"])
        pair = {party["entity_id"] for party in fact["parties"]}
        record = finalize_counterparty(plan, [link for link in senzing_links(plan) if {link["a"], link["b"]} != pair])
        self.assertNotIn(member, {node["id"] for node in record["graph_data"]["nodes"]})


class AttributeLinkTests(unittest.TestCase):
    def test_shared_attribute_labels_exist_in_the_workbook(self):
        for code, (_, label) in SHARED_IDENTIFIER.items():
            self.assertIn(label, LABELS[code])
        for code, labels in SHARED_ACCOUNTS.items():
            self.assertTrue(set(labels) <= set(LABELS[code]))

    def test_every_entity_is_sent_with_its_own_identity_attributes(self):
        plan = planned()[0]
        for entity, payload in senzing_records(plan):
            kinds = {key for feature in payload["FEATURES"] for key in feature}
            if entity["entity_type"] == "Person":
                self.assertLessEqual({"NAME_FULL", "ADDR_LINE1", "PHONE_NUMBER", "EMAIL_ADDRESS", "DATE_OF_BIRTH"}, kinds)
            elif not entity.get("sanctions_record_id"):
                self.assertLessEqual({"NAME_ORG", "NATIONAL_ID_NUMBER", "TAX_ID_NUMBER", "LEI_NUMBER", "DUNS_NUMBER",
                                      "ADDR_LINE1", "PHONE_NUMBER", "EMAIL_ADDRESS", "WEBSITE_ADDRESS", "LINKEDIN"}, kinds)

    def test_entities_are_related_through_the_attribute_they_share(self):
        plan = planned()[0]
        links = {frozenset((link["a"], link["b"])): link for link in senzing_links(plan)}
        guarantee = first_fact(plan, "L1-06")
        pair = frozenset(party["entity_id"] for party in guarantee["parties"])
        self.assertIn("+OTHER_ID", links[pair]["match_key"])
        branch = first_fact(plan, "L1-11")
        key = links[frozenset(party["entity_id"] for party in branch["parties"])]["match_key"]
        self.assertTrue({"+LEI_NUMBER", "+NATIONAL_ID", "+TAX_ID", "+ADDRESS"} <= set(key.replace("+", " +").split()))
        payment = first_fact(plan, "L2-06")
        self.assertIn("+ACCT_NUM", links[frozenset(party["entity_id"] for party in payment["parties"])]["match_key"])

    def test_removing_the_shared_attribute_removes_the_relationship(self):
        plan = planned()[0]
        fact = first_fact(plan, "L1-06")
        child, parent = (party["entity_id"] for party in fact["parties"])
        payloads = {payload["RECORD_ID"]: payload for _, payload in senzing_records(plan)}
        # Whatever the child holds in common with the parent, however closely its identity matches, is removed.
        payloads[child]["FEATURES"] = [feature for feature in payloads[child]["FEATURES"]
                                       if feature not in payloads[parent]["FEATURES"]]
        result = discover_relationships(plan, shared_feature_links(payloads))
        self.assertIn(fact["fact_id"], [item["fact_id"] for item in result["unconfirmed"]])


class MatchLevelSpreadTests(unittest.TestCase):
    def test_relationships_spread_over_all_three_senzing_match_levels(self):
        counts = {"RESOLVED": 0, "POSSIBLY_SAME": 0, "POSSIBLY_RELATED": 0}
        for plan in planned():
            by_pair = {frozenset((link["a"], link["b"])): link["match_level"] for link in senzing_links(plan)}
            for fact in plan["source_facts"]:
                counts[by_pair[frozenset(party["entity_id"] for party in fact["parties"])]] += 1
        total = sum(counts.values())
        for level, count in counts.items():
            self.assertGreater(count / total, .15, f"{level} is under-represented: {counts}")


class SenzingAdapterTests(unittest.TestCase):
    def test_links_cover_merged_records_and_possible_matches_but_not_ambiguous_or_foreign_ones(self):
        root = "MFG-0000000000000001"
        engine = MagicMock()
        engine.find_network_by_record_id.return_value = json.dumps({
            "ENTITY_PATHS": [],
            "ENTITY_NETWORK_LINKS": [
                {"MIN_ENTITY_ID": 1, "MAX_ENTITY_ID": 2, "MATCH_LEVEL_CODE": "POSSIBLY_RELATED",
                 "MATCH_KEY": "+ADDRESS+OTHER_ID", "ERRULE_CODE": "MFF", "IS_AMBIGUOUS": 0},
                {"MIN_ENTITY_ID": 1, "MAX_ENTITY_ID": 3, "MATCH_LEVEL_CODE": "POSSIBLY_RELATED",
                 "MATCH_KEY": "+PHONE", "ERRULE_CODE": "SFF", "IS_AMBIGUOUS": 1},
                {"MIN_ENTITY_ID": 1, "MAX_ENTITY_ID": 4, "MATCH_LEVEL_CODE": "POSSIBLY_SAME",
                 "MATCH_KEY": "+NAME", "ERRULE_CODE": "SNAME", "IS_AMBIGUOUS": 0}],
            "ENTITIES": [
                {"RESOLVED_ENTITY": {"ENTITY_ID": 1, "RECORDS": [
                    {"DATA_SOURCE": "MFG_COUNTERPARTIES", "RECORD_ID": root, "MATCH_KEY": ""},
                    {"DATA_SOURCE": "MFG_COUNTERPARTIES", "RECORD_ID": f"LINK-{root}-11",
                     "MATCH_KEY": "+NAME+ADDRESS", "ERRULE_CODE": "MFF_LNAME_CEXCL"},
                    {"DATA_SOURCE": "OPEN-SANCTIONS", "RECORD_ID": "NK-1"}]}},
                {"RESOLVED_ENTITY": {"ENTITY_ID": 2, "RECORDS": [{"DATA_SOURCE": "MFG_COUNTERPARTIES", "RECORD_ID": f"LINK-{root}-1"}]}},
                {"RESOLVED_ENTITY": {"ENTITY_ID": 3, "RECORDS": [{"DATA_SOURCE": "MFG_COUNTERPARTIES", "RECORD_ID": f"LINK-{root}-2"}]}},
                {"RESOLVED_ENTITY": {"ENTITY_ID": 4, "RECORDS": [{"DATA_SOURCE": "MFG_COUNTERPARTIES", "RECORD_ID": "MFG-FFFFFFFFFFFFFFFF"}]}}],
        })
        links = SenzingEntityResolutionProvider(engine).manufactured_links(root, 2)
        self.assertEqual({(link["a"], link["b"], link["match_level"], link["match_key"]) for link in links}, {
            (root, f"LINK-{root}-11", "RESOLVED", "+NAME+ADDRESS"),
            (root, f"LINK-{root}-1", "POSSIBLY_RELATED", "+ADDRESS+OTHER_ID"),
            (f"LINK-{root}-11", f"LINK-{root}-1", "POSSIBLY_RELATED", "+ADDRESS+OTHER_ID")})
        args = engine.find_network_by_record_id.call_args.args
        self.assertEqual((args[0], args[1], args[2], args[3]), ([("MFG_COUNTERPARTIES", root)], 2, 2, 500))


class NetworkTraversalTests(unittest.TestCase):
    def test_depth_follows_graph_edges_that_senzing_also_relates(self):
        graph = MemoryGraphRepository()
        for entity_id in "ABCD":
            graph.upsert_entity(CanonicalEntity(canonical_entity_id=entity_id, legal_name=entity_id))
        for source, target in (("A", "B"), ("B", "C"), ("C", "D")):
            graph.upsert_relationship(Relationship(
                relationship_id=f"{source}{target}", relationship_code="L1-01", level_type="LEVEL_1",
                source_entity_id=source, target_entity_id=target))
        resolver = MagicMock(spec=SenzingEntityResolutionProvider)
        # Senzing also relates A and D (for example a shared address) but no relationship backs that pair.
        resolver.manufactured_links.return_value = [
            {"a": "A", "b": "B", "match_level": "POSSIBLY_RELATED", "match_key": "+OTHER_ID", "errule_code": "SFF"},
            {"a": "B", "b": "C", "match_level": "POSSIBLY_RELATED", "match_key": "+OTHER_ID", "errule_code": "SFF"},
            {"a": "A", "b": "D", "match_level": "POSSIBLY_RELATED", "match_key": "+ADDRESS", "errule_code": "SFF"}]
        services = Services(graph, None, resolver, MagicMock(), [], {})
        reached, links = manufactured_network(services, "A", 1)
        self.assertEqual((reached, links), ({"A", "B"}, {frozenset(("A", "B"))}))
        reached, links = manufactured_network(services, "A", 2)
        self.assertEqual(reached, {"A", "B", "C"})
        self.assertEqual(links, {frozenset(("A", "B")), frozenset(("B", "C"))})


class StorageTests(unittest.TestCase):
    def test_source_facts_and_discovery_are_stored_in_postgres_tables_and_deleted(self):
        batch, records = generate_counterparties(1)
        engine = create_engine("sqlite://")
        store = MetadataStore(engine)
        entity_id = records[0]["company"]["id"]
        store.save_manufactured_batch(batch, records)
        self.assertEqual(store.manufactured_source_facts(entity_id), sorted(records[0]["source_facts"], key=lambda fact: fact["fact_id"]))
        self.assertEqual(store.manufactured_discovery(entity_id)["relationship_count"], len(records[0]["source_facts"]))
        self.assertNotIn("source_facts", store.manufactured_counterparties()[0])
        store.delete_counterparty(entity_id)
        self.assertEqual(store.manufactured_source_facts(entity_id), [])
        self.assertIsNone(store.manufactured_discovery(entity_id))
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
