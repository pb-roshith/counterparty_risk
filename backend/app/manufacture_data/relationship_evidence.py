"""Fictional evidence values for the workbook's relationship taxonomy."""
from datetime import date, timedelta
from random import Random

from app.manufacture_data.organization import OFFICES, COUNTRY_CODES, synthetic_lei


LEGAL_SUFFIXES = {"India": "Private Limited", "Singapore": "Pte. Ltd.",
                  "United Kingdom": "Ltd", "United Arab Emirates": "LLC"}
PERSON_NAMES = {
    "India": ("Aditi Rao", "Nikhil Shah", "Kavya Menon", "Arjun Mehta"),
    "Singapore": ("Mei Lin Tan", "Daniel Lim", "Rachel Teo", "Adrian Ong"),
    "United Kingdom": ("Imogen Clarke", "Oliver Bennett", "Amelia Brooks", "Thomas Reed"),
    "United Arab Emirates": ("Mariam Al Nuaimi", "Omar Al Marri", "Layla Al Mansoori", "Khalid Al Mazrouei"),
}
BRAND_PREFIXES = ("Alder", "Cedar", "Copper", "Elm", "Fern", "Flint", "Jade", "Maple", "Pine", "Silver")
BRAND_ENDINGS = ("bourne", "brook", "field", "ford", "gate", "haven", "mere", "ridge", "vale", "wick")
SECTOR_PRODUCTS = {
    "Infrastructure & Construction": ("Structural steel", "Construction aggregates", "Precast concrete"),
    "Energy & Utilities": ("Power transformers", "Natural gas", "Industrial switchgear"),
    "Transport & Logistics": ("Container handling services", "Diesel fuel", "Vehicle spare parts"),
    "Healthcare": ("Active pharmaceutical ingredients", "Medical packaging", "Sterile consumables"),
    "Manufacturing": ("Precision bearings", "Industrial motors", "Machined components"),
    "Consumer Staples": ("Food-grade packaging", "Wheat flour", "Edible oils"),
}
RELATED_BUSINESSES = {
    "L1-01": "Holdings", "L1-03": "Investments", "L1-05": "Group Holdings",
    "L1-06": "Corporate Finance", "L1-07": "Capital", "L1-08": "Asset Holdings",
    "L1-09": "Ventures", "L1-10": "Commercial Bank",
    "L2-01": "Industrial Supply", "L2-02": "Distribution", "L2-03": "Materials",
    "L2-04": "Commercial Bank", "L2-05": "Equity Partners", "L2-06": "Trading",
    "L2-07": "Treasury Markets", "L2-08": "Managed Services",
    "L2-09": "Insurance", "L2-10": "Industries", "L2-11": "Regional Trading",
    "L2-12": "Freight Lines", "L2-13": "Resources", "L2-14": "Projects",
}
PORT_ROUTES = {
    "India": ("JNPA (Nhava Sheva)", "Jebel Ali"),
    "Singapore": ("Port of Singapore", "Port Klang"),
    "United Kingdom": ("Felixstowe", "Rotterdam"),
    "United Arab Emirates": ("Jebel Ali", "JNPA (Nhava Sheva)"),
}


def related_name(code: str, country: str, counterparty_name: str, rng: Random) -> str:
    if code in {"L1-02", "L1-04"}:
        return rng.choice(PERSON_NAMES[country])
    if code == "L1-11":
        city = OFFICES[COUNTRY_CODES[country]][0]
        return f"{counterparty_name} ({city} Head Office)"
    brand = (counterparty_name.split()[0] if code == "L1-01"
             else f"{rng.choice(BRAND_PREFIXES)}{rng.choice(BRAND_ENDINGS)}")
    return f"{brand} {RELATED_BUSINESSES[code]} {LEGAL_SUFFIXES[country]}"


def relationship_attributes(
    item: dict, record: dict, source: str, target: str, source_name: str, target_name: str,
    reference: str, dependency: float, exposure: float, effective: date, rng: Random,
) -> dict[str, str]:
    """Generate one value for each evidence field in workbook order."""
    code = item["ID"]
    company = record["company"]
    country = company["country"]
    as_of = date.fromisoformat(record["generated_at"][:10])
    expiry = as_of + timedelta(days=rng.randint(180, 1460))
    revenue = record["metrics"]["revenue"]
    share = f"{dependency:.1%}"
    money = lambda amount: f"INR {amount:,.2f} Cr"
    product = rng.choice(SECTOR_PRODUCTS[company["identity"]["sector"]])
    city, region, *_ = OFFICES[COUNTRY_CODES[country]]
    port, destination = PORT_ROUTES[country]
    location = f"{city}, {country}" if city != country else country
    start = effective.isoformat()
    end = expiry.isoformat()
    facility = f"FAC-{reference}"
    collateral = min(record["metrics"]["collateral_market_value"], exposure * 1.45)
    ownership = rng.randint(51, 100) if code == "L1-01" else rng.randint(25, 49)
    annual_value = revenue * dependency
    sales_or_purchase_volume = (f"{annual_value:,.2f} Cr in service orders" if product.endswith("services")
                                else f"{annual_value * 16:,.0f} tonnes/year")
    effective_to_expiry = f"{start} to {end}"
    if code == "L2-12":
        imo_body = f"00{rng.randrange(100_000):05d}"
        imo_check = sum(int(digit) * weight for digit, weight in zip(imo_body, range(7, 0, -1))) % 10
        imo = f"IMO {imo_body}{imo_check} (test ID)"
    else:
        imo = ""
    match code:
        case "L1-01":
            values = (source, synthetic_lei(int(reference.split("-")[0], 16) + int(reference.split("-")[1])), f"{ownership}%",
                      f"{ownership}% of ordinary votes", f"{start} onward", "Direct majority control")
        case "L1-02":
            values = (source, f"{ownership}%", f"{ownership}% of ordinary votes", "Direct beneficial ownership",
                      f"{source_name} -> {target_name}", start)
        case "L1-03":
            values = (source, share, share, "Ordinary voting shares", start)
        case "L1-04":
            values = (source, "Non-executive director", f"Appointed {start}. Active as of {as_of}", "Board of directors")
        case "L1-05":
            values = (f"GRP-{source}", "Borrower group", f"{target_name} consolidated under {source_name} for credit limits",
                      "Credit committee approved", start, "Group Credit Risk")
        case "L1-06":
            values = (source, f"Lending bank for {target_name}", facility, money(exposure), "INR", share, end)
        case "L1-07":
            values = (f"{source_name} and {target_name} guarantee each other's facility obligations",
                      money(exposure), "Senior unsecured", share, start)
        case "L1-08":
            values = (f"COL-{reference}", source_name, source_name, facility, money(collateral), "First ranking", country)
        case "L1-09":
            values = (f"{ownership}%", "Reserved matters require both partners' approval", f"JV-{reference}", "Equity method")
        case "L1-10":
            values = (facility, "Mandated lead arranger", target_name, source_name, money(exposure * 1.25),
                      money(exposure), source_name, end)
        case "L1-11":
            values = (target, source, country, "Registered branch of head office", start)
        case "L2-01":
            values = (f"{source} / {target}", money(annual_value / 12), f"{money(annual_value)} per year",
                      share, product, country, effective_to_expiry)
        case "L2-02":
            values = (target, share, money(annual_value / 8), share, effective_to_expiry)
        case "L2-03":
            values = ("Tier 2", product, sales_or_purchase_volume, share, f"{location} via {port}")
        case "L2-04":
            refinancing = expiry - timedelta(days=90)
            values = (source, facility, money(exposure * 1.25), end, refinancing.isoformat(), money(exposure))
        case "L2-05":
            values = (source, f"{ownership}%", f"{source_name.split()[0]} Growth Fund II", start, "One board seat", "Active investment")
        case "L2-06":
            values = (f"ACCT-{source}", f"ACCT-{target}", money(annual_value / 4), "Quarterly settlements",
                      "Trade settlement", country, f"{as_of - timedelta(days=365)} to {as_of}")
        case "L2-07":
            values = (source, "FX forward", money(exposure * 12), money(exposure), money(min(exposure, collateral)), end)
        case "L2-08":
            values = (source, "Hosted finance and payments platform", "Critical to finance operations", f"{money(annual_value * .05)} per year",
                      location, effective_to_expiry, f"{source_name.split()[0]} Cloud Operations")
        case "L2-09":
            values = (source, f"POL-{reference}", "Business interruption", f"{share} of insured loss", money(exposure), end)
        case "L2-10":
            industry_code = {"Civil Engineering": "42", "Power Generation": "35", "Freight Transport": "49",
                             "Pharmaceuticals": "21", "Industrial Equipment": "28", "Food Processing": "10"}
            subsector = company["identity"]["industry"]
            values = (f"ISIC Rev. 4 division {industry_code[subsector]}", subsector, product, "Business-to-business operations", share)
        case "L2-11":
            values = (country, region or location, share, f"{dependency * .8:.1%}", f"{dependency * .65:.1%}", share,
                      f"{country} booked / {country} risk")
        case "L2-12":
            values = (port, f"{port} to {destination}", imo, source_name, f"BL-{reference}", sales_or_purchase_volume, product)
        case "L2-13":
            values = (product, sales_or_purchase_volume, f"{share} of annual input costs", source_name, location,
                      "Multi-year supply agreement")
        case "L2-14":
            values = (f"PRJ-{reference}", "Consortium member", money(annual_value), effective_to_expiry, target_name,
                      f"Performance guarantee of {money(annual_value * .1)}")
        case _:
            raise ValueError(f"Unknown manufactured relationship type {code}")
    labels = item["Evidence / Key Attributes"].split("; ")
    return dict(zip(labels, values, strict=True))
