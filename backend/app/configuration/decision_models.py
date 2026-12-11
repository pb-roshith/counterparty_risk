"""Load and run the GoRules models bundled with the application."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import zen

_DIRECTORY = Path(__file__).with_name("models")
_MODELS = {
    "turnover-decline": _DIRECTORY.parent.parent / "early_warning" / "turnover_decline.json",
    **{name: _DIRECTORY / f"{name}.json" for name in (
        "risk-scoring", "category-scores", "exposure", "early-warning", "custom-expression", "synthetic-inputs", "bands", "sponsor-rating",
    )},
}


@lru_cache
def model_json(name: str) -> str:
    return _MODELS[name].read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def model_revision() -> str:
    sources = {name: model_json(name) for name in _MODELS}
    return hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()


@lru_cache
def _decision(name: str) -> zen.ZenDecision:
    decision = zen.ZenEngine().create_decision(model_json(name))
    decision.validate()
    return decision


class DecisionModelError(RuntimeError):
    """A decision model could not be evaluated."""


def run_model(name: str, **inputs):
    # JSON text bypasses the engine's decimal conversion. The JDM Function node
    # computes with the same binary floats as the previous Python formulas.
    try:
        result = _decision(name).evaluate({"payload": json.dumps(inputs, allow_nan=False)})["result"]
        return json.loads(result["payload"])
    except ValueError:
        raise
    except Exception as error:
        operation = inputs.get("operation")
        raise DecisionModelError(f"Decision model '{name}'{f' operation {operation!r}' if operation else ''} failed: {error}") from error


def lookup_band(score: float, bands: list):
    """Value of the highest band floor the score reaches, from the `bands` decision table; None below every floor."""
    if not 1 <= len(bands) <= 5:
        raise ValueError("A band table needs 1 to 5 rows")
    result = _decision("bands").evaluate({"score": score, "bands": [list(row) for row in bands]})["result"]
    return result.get("value")


def evaluate_turnover(inputs: dict) -> dict:
    return _decision("turnover-decline").evaluate(inputs)["result"]


def sponsor_rating(ownership: float) -> int:
    """Rating 1 to 5 for a sponsor's ownership %, from the `sponsor-rating` decision table."""
    return int(_decision("sponsor-rating").evaluate({"ownership": ownership})["result"]["rating"])
