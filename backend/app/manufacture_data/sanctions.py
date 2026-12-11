"""Read the bundled OpenSanctions snapshot as data."""
import json
from functools import lru_cache
from pathlib import Path


DATA_SOURCE = "OPEN-SANCTIONS"
DATASET = Path(__file__).resolve().parents[2] / "datasets" / "open_sanctions-london.jsonl"


@lru_cache(maxsize=1)
def dataset_records() -> tuple[dict, ...]:
    with DATASET.open(encoding="utf-8-sig") as stream:
        return tuple(json.loads(line) for line in stream if line.strip())


def sanctioned_candidates(record_type: str) -> list[dict]:
    return [
        row for row in dataset_records()
        if row["RECORD_TYPE"] == record_type and row.get("NAMES") and row.get("ADDRESSES")
        and any(risk["TOPIC"] == "sanction" for risk in row.get("RISKS", []))
    ]


def primary_name(row: dict) -> str:
    names = row["NAMES"]
    name = next((name for name in names if name.get("NAME_TYPE") == "PRIMARY"), names[0])
    return name.get("NAME_ORG") or name.get("NAME_FULL") or " ".join(
        name[field] for field in ("NAME_FIRST", "NAME_MIDDLE", "NAME_LAST") if name.get(field)
    )
