from __future__ import annotations

from app.configuration import formulas
from app.configuration.decision_models import run_model
from app.models import Exposure, Facility


def facility_ead(facility: Facility) -> float | None:
    return run_model("exposure", operation="facility", funded=facility.funded, outstanding=facility.outstanding,
                     undrawn=facility.undrawn, ccf=facility.ccf)


def utilization(outstanding: float, approved_limit: float) -> float:
    if approved_limit <= 0:
        raise ValueError("Approved limit must be positive")
    return formulas.rule_value("rule.utilisation", run_model("exposure", operation="utilization", outstanding=outstanding, limit=approved_limit),
                               outstanding=outstanding, limit=approved_limit)


def expected_loss(exposure: Exposure, pd: float | None = None, lgd: float | None = None) -> float | None:
    probability = pd if pd is not None else exposure.pd
    loss_given_default = lgd if lgd is not None else exposure.lgd
    if probability is None or loss_given_default is None:
        return None
    if not 0 <= probability <= 1 or not 0 <= loss_given_default <= 1:
        raise ValueError("PD and LGD must be fractions from 0 to 1")
    return run_model("exposure", operation="loss", ead=exposure.ead, pd=probability, lgd=loss_given_default)


def aggregate(exposures: list[Exposure], entity_ids: set[str] | None = None) -> dict:
    unique = {item.exposure_id: item for item in exposures if entity_ids is None or item.entity_id in entity_ids}
    values = list(unique.values())
    rows = []
    for item in values:
        if item.pd is not None and item.lgd is not None and not (0 <= item.pd <= 1 and 0 <= item.lgd <= 1):
            raise ValueError("PD and LGD must be fractions from 0 to 1")
        rows.append({"ead": item.ead, "pd": item.pd, "lgd": item.lgd})
    totals = run_model("exposure", operation="aggregate", exposures=rows) if rows else {"ead": 0, "ecl": 0}
    return {"ead": round(totals["ead"], 4),
            "ecl": round(totals["ecl"], 4) if totals["ecl"] is not None else None,
            "exposure_count": len(values), "synthetic": all(item.synthetic for item in values) if values else False,
            "missing_pd_lgd": [item.exposure_id for item in values if item.pd is None or item.lgd is None]}
