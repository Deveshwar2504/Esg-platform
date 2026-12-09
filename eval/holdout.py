"""Harder cases written after the extractor, and NOT used to tune it. Reports what breaks."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import extraction, questionnaire  # noqa: E402

DOC = """Annual environment note for the year 2024-25.

We drew 9,400 kilolitres of water from municipal supply during FY25.

Our factories used 3.2 GWh of purchased electricity in FY 2024-25.

HSD burnt in generator sets: 12,000 litres (FY2024-25).

The headcount stood at 412 at the close of FY2024-25.

In FY2024-25 we sent 18 MT of hazardous waste to authorised recyclers.

Scope 1 emissions were 1,240 tCO2e in FY2024-25, against 1,310 tCO2e in FY2023-24.

There were 0 fatalities in FY2024-25.

Electricity from rooftop solar panels came to 450 MWh in FY2024-25.

Turnover for FY2024-25 rose to Rs. 215 crore.
"""
FACTS = [("water_withdrawal", 9400), ("electricity_consumption", 3200), ("diesel_consumption", 12000),
         ("total_employees", 412), ("hazardous_waste", 18), ("scope1_emissions", 1240), ("fatalities", 0),
         ("renewable_electricity", 450), ("revenue", 215)]
QUESTIONS = [("Quantum of freshwater abstracted", "water_withdrawal"),
             ("Energy purchased from the electricity grid", "electricity_consumption"),
             ("Fuel consumption: high speed diesel", "diesel_consumption"),
             ("Strength of the permanent and contractual staff", "total_employees"),
             ("Mass of dangerous waste produced", "hazardous_waste"),
             ("Direct greenhouse gas footprint", "scope1_emissions"),
             ("Count of fatal accidents", "fatalities"),
             ("Clean power sourced from renewables", "renewable_electricity"),
             ("Annual sales value", "revenue"),
             ("Number of lady directors", "women_on_board"),
             ("Frequency of injuries causing lost time", "ltifr"),
             ("Hours spent upskilling the workforce", "training_hours")]


def evaluate():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "note.txt"
        path.write_text(DOC)
        _, facts, _ = extraction.extract(path)
    got = [(f["metric"], f["value"]) for f in facts if f["year"] == "FY2024-25"]
    missed = [x for x in FACTS if x not in got]
    mapper = questionnaire.Mapper()
    wrong = [(q, want, mapper.map(q)[0]) for q, want in QUESTIONS if mapper.map(q)[0] != want]
    return {"extraction": f"{len(FACTS) - len(missed)}/{len(FACTS)}", "missed": missed,
            "spurious": [x for x in got if x not in FACTS],
            "mapping": f"{len(QUESTIONS) - len(wrong)}/{len(QUESTIONS)}", "mapping_errors": wrong}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
