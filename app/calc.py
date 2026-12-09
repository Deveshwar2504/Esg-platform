"""Deterministic calculations. No language model is involved anywhere in this file."""
import json
from pathlib import Path

FACTOR_FILE = Path(__file__).resolve().parent.parent / "data" / "emission_factors.json"
FUELS = ["diesel_consumption", "petrol_consumption", "natural_gas_consumption", "lpg_consumption"]
SCOPE3 = ["water_withdrawal", "wastewater_discharge"]


def factors():
    return json.loads(FACTOR_FILE.read_text())


def find_factor(activity, year):
    rows = [f for f in factors()["factors"] if f["activity"] == activity]
    return next((f for f in rows if f["year"] == year), None) or next((f for f in rows if f["year"] == "*"), None)


def emissions(activities, year, values):
    """values: {metric: (value, [fact ids])}. Returns (tCO2e, formula, inputs) or None."""
    total, terms, inputs = 0.0, [], []
    for metric, activity in activities:
        if metric not in values:
            continue
        value, fact_ids = values[metric]
        factor = find_factor(activity, year)
        if factor is None:
            return None            # refuse to substitute a factor from another year
        tonnes = value * factor["kgco2e_per_unit"] / 1000
        total += tonnes
        terms.append(f"{value:g} {factor['unit']} x {factor['kgco2e_per_unit']} kgCO2e/{factor['unit']} / 1000")
        inputs.append({"metric": metric, "value": value, "factor_id": factor["id"],
                       "factor_source": factor["source"], "fact_ids": fact_ids})
    if not inputs:
        return None
    return round(total, 3), " + ".join(terms), inputs


def calculate(year, values):
    """Return the list of calculations that the available activity data supports."""
    version, out = factors()["version"], []

    def add(metric, result, unit="tCO2e", note=""):
        if result:
            value, formula, inputs = result
            out.append({"metric": metric, "value": value, "unit": unit, "formula": formula + note,
                        "inputs": inputs, "factor_version": version})

    add("scope1_emissions", emissions([(f, f) for f in FUELS], year, values),
        note="  [only the fuels listed; refrigerants and process emissions are not included]")
    grid = [("electricity_consumption", "grid_electricity")]
    add("scope2_location_emissions", emissions(grid, year, values))
    if "electricity_consumption" in values and "renewable_electricity" in values:
        total, ids = values["electricity_consumption"]
        renewable, rids = values["renewable_electricity"]
        if renewable <= total:
            adjusted = {"electricity_consumption": (total - renewable, ids + rids)}
            add("scope2_market_emissions", emissions(grid, year, adjusted),
                note=f"  [assumes {renewable:g} MWh renewable is backed by certificates at zero; "
                     "the rest uses the grid average because no supplier factor was given]")
    add("scope3_emissions", emissions([(m, m) for m in SCOPE3], year, values),
        note="  [partial: water supply (cat 1) and wastewater (cat 5) only]")

    # intensity KPIs
    by_metric = {c["metric"]: c for c in out}
    scope1 = values.get("scope1_emissions", (by_metric.get("scope1_emissions", {}).get("value"),))[0]
    scope2 = values.get("scope2_location_emissions", (by_metric.get("scope2_location_emissions", {}).get("value"),))[0]

    def fact_ids_for(metric):
        if metric in values:
            return values[metric][1]
        if metric in by_metric:
            return [fid for inp in by_metric[metric]["inputs"] for fid in inp.get("fact_ids", [])]
        return []

    for denominator, name, unit in (("revenue", "ghg_intensity_revenue", "tCO2e per INR crore"),
                                    ("total_employees", "ghg_intensity_employee", "tCO2e per employee")):
        base = values.get(denominator, (0,))[0]
        if scope1 is not None and scope2 is not None and base:
            intensity_inputs = [
                {"metric": "scope1_emissions", "value": scope1, "fact_ids": fact_ids_for("scope1_emissions")},
                {"metric": "scope2_location_emissions", "value": scope2, "fact_ids": fact_ids_for("scope2_location_emissions")},
                {"metric": denominator, "value": base, "fact_ids": values[denominator][1]},
            ]
            add(name, (round((scope1 + scope2) / base, 6), f"({scope1:g} + {scope2:g}) / {base:g}",
                       intensity_inputs), unit)
    if values.get("total_employees", (0,))[0] and "women_employees" in values:
        women, total = values["women_employees"][0], values["total_employees"][0]
        add("women_percentage", (round(100 * women / total, 2), f"100 x {women:g} / {total:g}",
                                 [{"metric": "women_employees", "value": women,
                                   "fact_ids": values["women_employees"][1] + values["total_employees"][1]}]), "%")
    return out
