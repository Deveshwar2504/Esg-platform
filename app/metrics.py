"""Metric catalogue. Add a metric here and extraction, mapping and answering all pick it up."""
import re

# id: (title, canonical unit, kind, synonyms)   kind: sum = facilities add up, ratio = they do not
METRICS = {
    "electricity_consumption": ("Total electricity consumption", "MWh", "sum",
        ["electricity consumption", "electricity consumed", "total electricity", "grid electricity",
         "purchased electricity", "power consumption", "electricity purchased", "electricity use"]),
    "renewable_electricity": ("Renewable electricity consumption", "MWh", "sum",
        ["renewable electricity", "renewable energy", "solar electricity", "green power", "renewable power",
         "solar power", "rooftop solar", "solar panels", "clean power"]),
    "nonrenewable_electricity": ("Non-renewable electricity consumption", "MWh", "sum", ["non renewable electricity"]),
    "diesel_consumption": ("Diesel consumption", "litre", "sum", ["diesel", "high speed diesel", "hsd"]),
    "petrol_consumption": ("Petrol consumption", "litre", "sum", ["petrol", "gasoline"]),
    "natural_gas_consumption": ("Natural gas consumption", "m3", "sum", ["natural gas", "png"]),
    "lpg_consumption": ("LPG consumption", "litre", "sum", ["lpg", "liquefied petroleum gas"]),
    "water_withdrawal": ("Total water withdrawal", "m3", "sum",
        ["water withdrawal", "water withdrawn", "total water", "water intake", "freshwater drawn",
         "freshwater abstracted", "water abstracted", "water drawn", "municipal water"]),
    "wastewater_discharge": ("Wastewater discharged", "m3", "sum",
        ["wastewater", "waste water", "effluent discharged", "water discharge", "water discharged",
         "total water discharged"]),
    "hazardous_waste": ("Hazardous waste generated", "tonne", "sum", ["hazardous waste"]),
    "non_hazardous_waste": ("Non-hazardous waste generated", "tonne", "sum", ["non hazardous waste"]),
    "total_waste": ("Total waste generated", "tonne", "sum", ["total waste", "waste generated"]),
    "scope1_emissions": ("Scope 1 GHG emissions", "tCO2e", "sum", ["scope 1", "direct ghg emissions", "direct emissions"]),
    "scope2_location_emissions": ("Scope 2 emissions (location-based)", "tCO2e", "sum",
        ["scope 2 location based", "scope 2", "indirect emissions from purchased electricity"]),
    "scope2_market_emissions": ("Scope 2 emissions (market-based)", "tCO2e", "sum", ["scope 2 market based"]),
    "scope3_emissions": ("Scope 3 GHG emissions", "tCO2e", "sum", ["scope 3", "value chain emissions"]),
    "revenue": ("Revenue from operations", "INR crore", "sum", ["revenue from operations", "revenue", "turnover"]),
    "total_employees": ("Total employees", "count", "sum",
        ["total employees", "headcount", "number of employees", "total workforce", "employee strength"]),
    "women_employees": ("Women employees", "count", "sum",
        ["women employees", "female employees", "number of women", "female headcount", "women in workforce"]),
    "women_on_board": ("Women directors on the board", "count", "ratio",
        ["women directors", "women on board", "female directors", "women on the board",
         "lady directors", "female board members", "women board members", "gender diversity on the board"]),
    "board_size": ("Board size", "count", "ratio", ["total directors", "board size", "number of directors", "total number of directors"]),
    "fatalities": ("Work-related fatalities", "count", "sum", ["fatalities", "fatality", "work related deaths"]),
    "ltifr": ("Lost time injury frequency rate", "rate", "ratio",
        ["ltifr", "lost time injury frequency rate", "lost time injury frequency"]),
    "training_hours": ("Total training hours", "hours", "sum", ["training hours", "hours of training"]),
    "corruption_incidents": ("Confirmed corruption incidents", "count", "sum",
        ["corruption incidents", "incidents of corruption", "bribery cases", "corruption cases"]),
}


def normalise(text):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text).lower()).split())


def match_metric(label):
    """Return (metric_id, score) for a row label, or (None, 0). Longest synonym wins."""
    text = f" {normalise(label)} "
    # ratios such as 'water intensity per rupee' or '(Total water consumption / Revenue)' are not the total itself
    if "/" in str(label) or any(w in text for w in (" intensity ", " per ", " percentage ", " share ", " target ", " ratio ", " adjusted for ")):
        return None, 0
    best, size = None, 0
    for mid, (_, _, _, synonyms) in METRICS.items():
        for syn in synonyms:
            if f" {syn} " in text and len(syn) > size:
                best, size = mid, len(syn)
    if not best:
        if " water " in text and any(w in text for w in (" drew ", " drawn ", " abstracted ", " municipal supply ")):
            return "water_withdrawal", 0.8
        return None, 0
    if best == "hazardous_waste" and " non hazardous " in text:
        best = "non_hazardous_waste"
    return best, min(1.0, 0.7 + 0.3 * size / max(len(text.strip()), 1))
