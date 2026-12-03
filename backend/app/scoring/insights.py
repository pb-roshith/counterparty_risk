from __future__ import annotations

from app.configuration.formulas import weighted_score
from app.scoring.engine import cap
from app.configuration.registry import methodology


def connectivity_score(direct: float, indirect: float, diversity: float) -> float:
    weights = methodology()["connectivity_weights"]
    return cap(weighted_score("connectivity", {"direct": direct, "indirect": indirect, "diversity": diversity}, weights))


def contagion_score(exposure_concentration: float, connectivity: float, connected_stress: float) -> float:
    weights = methodology()["contagion_weights"]
    return cap(weighted_score("contagion", {"exposure_concentration": exposure_concentration, "connectivity": connectivity, "connected_stress": connected_stress}, weights))


def committee_score(final: float, contagion: float, concentration: float, event: float) -> dict:
    weights = methodology()["committee_weights"]
    score = cap(weighted_score("committee", {"final": final, "contagion": contagion, "concentration": concentration, "event": event}, weights))
    labels = methodology()["committee_bands"]
    return {"score": round(score, 4), "recommendation": next(label for floor, label in reversed(labels) if score >= floor)}
