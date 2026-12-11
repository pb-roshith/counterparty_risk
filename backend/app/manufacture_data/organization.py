"""Senzing records for locally manufactured counterparties.

Every entity is sent with all the attributes it has: names, address, phone, email, website, LinkedIn,
registration number, country tax ID, LEI, DUNS and account. Nothing tells Senzing which entities are
related. It relates the ones that hold the same attribute value.
"""
from datetime import datetime
from hashlib import sha256
import re


DATA_SOURCE = "MFG_COUNTERPARTIES"
IDENTITY_KINDS = {"NATIONAL_ID_NUMBER": "NATIONAL_ID", "LEI_NUMBER": "LEI", "TAX_ID_NUMBER": "TAX_ID",
                  "DUNS_NUMBER": "DUNS"}
CONTACT_KINDS = {"PHONE_NUMBER": "PHONE", "WEBSITE_ADDRESS": "WEBSITE", "EMAIL_ADDRESS": "EMAIL"}


def senzing_records(record: dict) -> list[tuple[dict, dict]]:
    """One (entity, Senzing payload) per manufactured entity."""
    root = organization_record(record["company"])
    own_addresses = [feature for feature in root["FEATURES"] if "ADDR_LINE1" in feature]
    root["FEATURES"] += [address for address in record["entity"].get("addresses", []) if address not in own_addresses]
    root["FEATURES"] += record["entity"].get("identifiers", [])
    entries = [(record["entity"], root),
               *((entity, related_entity_record(entity)) for entity in record.get("related_entities", []))]
    if record.get("related_entity"):
        entries.append((record["related_entity"], related_entity_record(record["related_entity"])))
    return entries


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


def entity_digits(entity_id: str) -> int:
    """Stable number an entity's own attribute values are derived from."""
    if entity_id.startswith("MFG-"):
        return int(entity_id.removeprefix("MFG-"), 16)
    return int(sha256(entity_id.encode()).hexdigest()[:16], 16)


def own_attributes(name: str, country_name: str, digits: int, *, is_person: bool = False,
                   registration: str | None = None, lei: str | None = None) -> dict[str, dict]:
    """Every attribute an entity holds of its own, by kind, so related entities can share single kinds."""
    country = COUNTRY_CODES[country_name]
    token = f"{digits:016X}"
    slug = "-".join(re.findall(r"[a-z0-9]+", name.lower()))
    domain = f"{slug}-{token[-6:].lower()}.example"
    city, region, postal, street = OFFICES[country]
    address = {"ADDR_TYPE": "BUSINESS", "ADDR_LINE1": f"{digits % 180 + 20} {street}",
               "ADDR_LINE2": f"Suite {digits % 500 + 100}", "ADDR_CITY": city, "ADDR_COUNTRY": country}
    if region:
        address["ADDR_STATE"] = region
    if postal:
        address["ADDR_POSTAL_CODE"] = postal
    # Reserved or deliberately non-dialable numbers for test records.
    phone = {
        "IN": f"+91 20 0000 {digits % 10_000:04d}",
        "SG": f"+65 0000 {digits % 10_000:04d}",
        "GB": f"+44 20 7946 {digits % 1000:04d}",
        "AE": f"+971 4 000 {digits % 10_000:04d}",
    }[country]
    if is_person:
        first, last = (name.split()[0].lower(), name.split()[-1].lower())
        return {"ADDRESS": address, "PHONE": {"PHONE_NUMBER": phone},
                "EMAIL": {"EMAIL_ADDRESS": f"{first}.{last}.{token[-4:].lower()}@personal.example"},
                "DATE_OF_BIRTH": {"DATE_OF_BIRTH": f"{1955 + digits % 40}-{digits % 12 + 1:02d}-{digits % 28 + 1:02d}"},
                "NATIONALITY": {"NATIONALITY": country}}
    tax_type = {"IN": "GSTIN", "SG": "UEN", "GB": "VAT", "AE": "TRN"}[country]
    incorporated = datetime(1995 + digits % 28, digits % 12 + 1, 1)
    return {
        "NATIONAL_ID": {"NATIONAL_ID_NUMBER": registration or registration_number(country_name, incorporated, digits),
                        "NATIONAL_ID_COUNTRY": country, "NATIONAL_ID_TYPE": "COMPANY_REGISTRATION"},
        "LEI": {"LEI_NUMBER": lei or synthetic_lei(digits)},
        "REGISTRATION_DATE": {"REGISTRATION_DATE": incorporated.date().isoformat()},
        "REGISTRATION_COUNTRY": {"REGISTRATION_COUNTRY": country},
        "ADDRESS": address,
        "TAX_ID": {"TAX_ID_TYPE": tax_type, "TAX_ID_NUMBER": f"{country}{digits % 10**12:012d}", "TAX_ID_COUNTRY": country},
        "DUNS": {"DUNS_NUMBER": f"{digits % 1_000_000_000:09d}"},
        "PHONE": {"PHONE_NUMBER": phone},
        "EMAIL": {"EMAIL_ADDRESS": f"enquiries@{domain}"},
        "WEBSITE": {"WEBSITE_ADDRESS": domain},
        "LINKEDIN": {"LINKEDIN": f"company/{slug}-{token[-10:].lower()}"},
    }


def effective_attributes(entity: dict) -> dict[str, dict]:
    """An entity's own attributes by kind. An identity attribute it holds as another entity's replaces its own."""
    kinds = own_attributes(entity["legal_name"], entity.get("country") or "United Kingdom",
                           entity_digits(entity["canonical_entity_id"]), is_person=entity["entity_type"] == "Person")
    for feature in entity.get("identifiers", []):
        kind = next((IDENTITY_KINDS[key] for key in feature if key in IDENTITY_KINDS), None)
        if kind:
            kinds[kind] = feature
    return kinds


def related_entity_record(entity: dict) -> dict:
    """Build a Senzing source record for an individual graph entity."""
    record_id = entity["canonical_entity_id"]
    is_person = entity["entity_type"] == "Person"
    name_field = "NAME_FULL" if is_person else "NAME_ORG"
    # A listed entity has only its sanctions record's addresses, so Senzing can resolve it to that record.
    attributes = [] if entity.get("sanctions_record_id") else list(effective_attributes(entity).values())
    attributes += [*entity.get("addresses", []),
                   *({field: value} for field, value in entity.get("shared_contact", {}).items())]
    additive = [feature for feature in entity.get("identifiers", [])
                if not any(key in IDENTITY_KINDS for key in feature)]
    return {
        "DATA_SOURCE": DATA_SOURCE,
        "RECORD_ID": record_id,
        "SYNTHETIC_DATA": True,
        "FEATURES": [
            {"RECORD_TYPE": "PERSON" if is_person else "ORGANIZATION"},
            {name_field: entity["legal_name"], "NAME_TYPE": "PRIMARY"},
            *attributes,
            *additive,
            *([{"OTHER_ID_TYPE": "OPEN-SANCTIONS", "OTHER_ID_NUMBER": entity["sanctions_record_id"]}]
              if entity.get("sanctions_record_id") else []),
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
