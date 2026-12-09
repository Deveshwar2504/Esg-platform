"""Unit conversion to the canonical unit of each metric. Unknown units are rejected, never guessed."""
import re

# unit -> (dimension, multiplier to base)
UNITS = {
    "mj": ("energy", 0.001 / 3.6), "megajoule": ("energy", 0.001 / 3.6), "megajoules": ("energy", 0.001 / 3.6),
    "kwh": ("energy", 0.001), "mwh": ("energy", 1), "gwh": ("energy", 1000), "gj": ("energy", 1 / 3.6),
    "tj": ("energy", 1000 / 3.6),
    "l": ("volume", 1), "litre": ("volume", 1), "litres": ("volume", 1), "liter": ("volume", 1),
    "liters": ("volume", 1), "kl": ("volume", 1000), "kilolitre": ("volume", 1000), "kilolitres": ("volume", 1000),
    "m3": ("volume", 1000), "cum": ("volume", 1000), "scm": ("volume", 1000), "ml": ("volume", 1_000_000),
    "kg": ("mass", 0.001), "t": ("mass", 1), "mt": ("mass", 1), "tonne": ("mass", 1), "tonnes": ("mass", 1),
    "ton": ("mass", 1), "tons": ("mass", 1),
    "tco2e": ("ghg", 1), "tco2": ("ghg", 1), "mtco2e": ("ghg", 1), "kgco2e": ("ghg", 0.001), "ktco2e": ("ghg", 1000),
    "inr crore": ("money", 1), "crore": ("money", 1), "cr": ("money", 1), "inr lakh": ("money", 0.01),
    "lakh": ("money", 0.01), "inr million": ("money", 0.1),
    "count": ("count", 1), "nos": ("count", 1), "no": ("count", 1), "number": ("count", 1),
    "employees": ("count", 1), "hours": ("hours", 1), "hrs": ("hours", 1), "rate": ("rate", 1),
}
# Note: in Indian BRSR filings "MT" means metric tonne and "ML" is rare; "ml" is read as megalitre.
UNIT_PATTERN = (r"(?:ktCO2e|kgCO2e|MtCO2e|tCO2e|tCO2|INR crore|INR lakh|INR million|crore|lakh|kWh|MWh|GWh|GJ|TJ|MJ|Mega\s*Joules?|"
                r"kilolitres?|litres?|liters?|KL|m3|m³|cubic met(?:re|er)s?|SCM|ML|tonnes?|tons?|MT|kg|hours|hrs)")


def clean(unit):
    u = str(unit or "").strip().lower().replace("³", "3").replace("₹", "inr ")
    u = u.replace("mega joules", "mj").replace("mega joule", "mj")
    u = re.sub(r"(?:metric\s+)?tonnes?\s+of\s+co2\s*(?:equivalent|e)\b", "tco2e", u)
    u = u.replace("cubic metres", "m3").replace("cubic meters", "m3").replace("cubic metre", "m3").replace("cubic meter", "m3")
    u = re.sub(r"^rs\.? ", "inr ", u)
    u = " ".join(u.strip("().[] ").split())
    u = re.sub(r"^in ", "", u).replace("metric tonnes", "tonne").replace("metric tonne", "tonne")
    return u


def convert(value, unit, target):
    """Convert value from unit to target. Returns None when the units are unknown or incompatible."""
    source, dest = UNITS.get(clean(unit)), UNITS.get(clean(target))
    if clean(target) == "m3" and clean(unit) == "m3":
        return value
    if not source or not dest or source[0] != dest[0]:
        return None
    return value * source[1] / dest[1]
