from __future__ import annotations

from app.configuration.decision_models import run_model
from app.configuration.formulas import weighted_score
from app.scoring.engine import cap, classify_band
from app.configuration.registry import methodology


def connectivity_score(direct: float, indirect: float, diversity: float) -> float:
    weights = methodology()["connectivity_weights"]
    return cap(weighted_score("connectivity", {"direct": direct, "indirect": indirect, "diversity": diversity}, weights))


def contagion_score(exposure_concentration: float, connectivity: float, connected_stress: float) -> float:
    weights = methodology()["contagion_weights"]
    return cap(weighted_score("contagion", {"exposure_concentration": exposure_concentration, "connectivity": connectivity, "connected_stress": connected_stress}, weights))


def scenario_severity(trigger_stress: float, connectivity: float, contagion: float) -> float:
    terms = {"trigger_stress": trigger_stress, "connectivity": connectivity, "contagion": contagion}
    weights = methodology()["scenario_severity_weights"]
    return run_model("risk-scoring", operation="scenario-severity",
                     terms=[(value, weights[key]) for key, value in terms.items()])


def committee_score(final: float, contagion: float, concentration: float, event: float) -> dict:
    weights = methodology()["committee_weights"]
    score = cap(weighted_score("committee", {"final": final, "contagion": contagion, "concentration": concentration, "event": event}, weights))
    labels = methodology()["committee_bands"]
    return {"score": round(score, 4), "recommendation": classify_band(score, labels)}
