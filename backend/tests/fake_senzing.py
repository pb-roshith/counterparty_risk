"""A Senzing engine stand-in for tests. It keeps loaded records and relates the ones that share an attribute."""
import json

from app.relationship_discovery.discovery import shared_feature_links


class FakeSenzingEngine:
    def __init__(self):
        self.payloads: dict[str, dict] = {}
        self.entity_ids: dict[str, int] = {}

    def add_record(self, data_source, record_id, payload, flags=None):
        self.payloads[record_id] = json.loads(payload)
        self.entity_ids.setdefault(record_id, 1000 + len(self.entity_ids))
        return "{}"

    def get_entity_by_record_id(self, data_source, record_id, flags=None):
        return json.dumps({"RESOLVED_ENTITY": {"ENTITY_ID": self.entity_ids[record_id]}})

    def delete_record(self, data_source, record_id, flags=None):
        self.payloads.pop(record_id, None)
        return "{}"

    def find_network_by_record_id(self, records, max_degrees, build_out_degrees, max_entities, flags=None):
        links = shared_feature_links(self.payloads)
        return json.dumps({
            "ENTITY_PATHS": [],
            "ENTITY_NETWORK_LINKS": [
                {"MIN_ENTITY_ID": min(self.entity_ids[link["a"]], self.entity_ids[link["b"]]),
                 "MAX_ENTITY_ID": max(self.entity_ids[link["a"]], self.entity_ids[link["b"]]),
                 "MATCH_LEVEL_CODE": link["match_level"], "MATCH_KEY": link["match_key"],
                 "ERRULE_CODE": link["errule_code"], "IS_DISCLOSED": 0, "IS_AMBIGUOUS": 0}
                for link in links],
            "ENTITIES": [{"RESOLVED_ENTITY": {"ENTITY_ID": self.entity_ids[record_id], "RECORDS": [
                {"DATA_SOURCE": "MFG_COUNTERPARTIES", "RECORD_ID": record_id}]}} for record_id in self.payloads],
        })
