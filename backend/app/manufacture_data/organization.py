"""Senzing records for locally manufactured counterparties."""
from datetime import datetime
import re


DATA_SOURCE = "MFG_COUNTERPARTIES"


def with_relationships(payload: dict, targets: list[tuple[str, str]]) -> dict:
    """Attach one anchor and one disclosed pointer per outgoing edge."""
    features = [
        feature for feature in payload["FEATURES"]
        if "REL_ANCHOR_DOMAIN" not in feature and "REL_POINTER_DOMAIN" not in feature
    ]
    features.append({"REL_ANCHOR_DOMAIN": DATA_SOURCE, "REL_ANCHOR_KEY": payload["RECORD_ID"]})
    features.extend(
        {"REL_POINTER_DOMAIN": DATA_SOURCE, "REL_POINTER_KEY": target, "REL_POINTER_ROLE": role}
        for target, role in sorted(set(targets))
    )
    return {**payload, "FEATURES": features}


COUNTRY_CODES = {
    "India": "IN", "Singapore": "SG", "United Kingdom": "GB", "United Arab Emirates": "AE",
}
OFFICES = {
    "IN": ("Pune", "Maharashtra", "411045", "Tamarind Grove Road"),
    "SG": ("Singapore", None, "018956", "Meridian Quay"),
    "GB": ("London", None, "EC2A 4BX", "Alder Wharf Lane"),
    "AE": ("Dubai", "Dubai", None, "Crescent Harbour Avenue"),
}


def registration_number(country: str, incorporation: datetime, digits: int) -> str:
    year = incorporation.year
    return {
        "India": f"U74999MH{year}PTC{digits % 1_000_000:06d}",
        "Singapore": f"{year}{digits % 100_000:05d}{'ABCDEFGHJKLMNPQRSTUVWXYZ'[digits % 23]}",
        "United Kingdom": f"{digits % 100_000_000:08d}",
        "United Arab Emirates": f"{digits % 10_000_000:07d}",
    }[country]


def synthetic_lei(digits: int) -> str:
    body = f"000000{digits % 10**12:012d}"
    return f"{body}{98 - int(body + '00') % 97:02d}"


def related_entity_record(entity: dict) -> dict:
    """Build a Senzing source record for an individual graph entity."""
    record_id = entity["canonical_entity_id"]
    is_person = entity["entity_type"] == "Person"
    name_field = "NAME_FULL" if is_person else "NAME_ORG"
    return {
        "DATA_SOURCE": DATA_SOURCE,
        "RECORD_ID": record_id,
        "SYNTHETIC_DATA": True,
        "FEATURES": [
            {"RECORD_TYPE": "PERSON" if is_person else "ORGANIZATION"},
            {name_field: entity["legal_name"], "NAME_TYPE": "PRIMARY"},
            {"ACCOUNT_DOMAIN": DATA_SOURCE, "ACCOUNT_NUMBER": record_id},
        ],
    }


def organization_record(company: dict) -> dict:
    identity = company["identity"]
    record_id = company["id"]
    token = record_id.removeprefix("MFG-")
    country = COUNTRY_CODES[identity["country"]]
    digits = int(token, 16)
    slug = "-".join(re.findall(r"[a-z0-9]+", identity["legalName"].lower()))
    domain = f"{slug}-{token[-6:].lower()}.example"
    city, region, postal, street = OFFICES[country]
    address = {"ADDR_TYPE": "BUSINESS", "ADDR_LINE1": f"{digits % 180 + 20} {street}",
               "ADDR_LINE2": f"Suite {digits % 500 + 100}", "ADDR_CITY": city, "ADDR_COUNTRY": country}
    if region:
        address["ADDR_STATE"] = region
    if postal:
        address["ADDR_POSTAL_CODE"] = postal
    tax_type = {"IN": "GSTIN", "SG": "UEN", "GB": "VAT", "AE": "TRN"}[country]
    # Reserved or deliberately non-dialable numbers for test records.
    phone = {
        "IN": f"+91 20 0000 {digits % 10_000:04d}",
        "SG": f"+65 0000 {digits % 10_000:04d}",
        "GB": f"+44 20 7946 {digits % 1000:04d}",
        "AE": f"+971 4 000 {digits % 10_000:04d}",
    }[country]
    return {
        "DATA_SOURCE": DATA_SOURCE,
        "RECORD_ID": record_id,
        "SYNTHETIC_DATA": True,
        "FEATURES": [
            {"RECORD_TYPE": "ORGANIZATION"},
            {"NAME_ORG": identity["legalName"], "NAME_TYPE": "PRIMARY"},
            {"NATIONAL_ID_NUMBER": identity["registrationNumber"], "NATIONAL_ID_COUNTRY": country,
             "NATIONAL_ID_TYPE": "COMPANY_REGISTRATION"},
            {"LEI_NUMBER": identity["lei"]},
            {"REGISTRATION_DATE": datetime.strptime(identity["incorporationDate"], "%d %b %Y").date().isoformat()},
            {"REGISTRATION_COUNTRY": country},
            address,
            {"TAX_ID_TYPE": tax_type, "TAX_ID_NUMBER": f"{country}{digits % 10**12:012d}", "TAX_ID_COUNTRY": country},
            {"DUNS_NUMBER": f"{digits % 1_000_000_000:09d}"},
            {"PHONE_NUMBER": phone},
            {"EMAIL_ADDRESS": f"enquiries@{domain}"},
            {"WEBSITE_ADDRESS": domain},
            {"LINKEDIN": f"company/{slug}-{token[-10:].lower()}"},
            {"ACCOUNT_DOMAIN": DATA_SOURCE, "ACCOUNT_NUMBER": f"{digits % 10**14:014d}"},
            {"OTHER_ID_TYPE": "CUSTOMER_REFERENCE", "OTHER_ID_NUMBER": company["customerId"]},
        ],
    }
