"""Create the ground-truth test set: a FICTIONAL company ("Kaveri Components") in six file formats.

This is synthetic test data, not a real company. Because the same people wrote the data and the
extractor, scores on it are optimistic; evaluate real filings separately.
"""
import csv
import json
import sys
from pathlib import Path

import docx
import openpyxl
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

OUT = Path(__file__).parent / "dataset"
Y, P = "FY2024-25", "FY2023-24"


def font(size):
    for name in ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def build(out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    style = getSampleStyleSheet()
    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)])

    # 1. digital PDF: sustainability report with a table and narrative
    story = [Paragraph("Kaveri Components Ltd - Sustainability Report FY2024-25 (FICTIONAL TEST DATA)", style["Title"]),
             Table([["Indicator", "Unit", Y, P],
                    ["Total electricity consumption", "MWh", "12,500", "11,800"],
                    ["Renewable electricity", "MWh", "2,500", "1,900"],
                    ["Total water withdrawal", "KL", "48,200", "51,000"],
                    ["Hazardous waste generated", "tonnes", "36.5", "40.2"],
                    ["Total waste generated", "tonnes", "420", "455"],
                    ["Total employees", "count", "850", "790"],
                    ["Women employees", "count", "221", "190"]], style=grid),
             Spacer(1, 12),
             Paragraph("Revenue from operations in FY2024-25 was INR 640 crore.", style["Normal"]),
             Paragraph("The board has an anti-bribery policy approved by the Audit Committee and reviewed every year.", style["Normal"]),
             Paragraph("Climate risk oversight rests with the Risk Management Committee, which meets quarterly.", style["Normal"])]
    SimpleDocTemplate(str(out / "sustainability_report.pdf")).build(story)

    # 2. Excel: merged title, hidden sheet, formulas
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fuel"
    ws["A1"] = "Fuel register FY2024-25"
    ws.merge_cells("A1:D1")
    ws.append(["Fuel", "Unit", "Quantity", "Remarks"])
    ws.append(["Diesel", "litres", "=60000+24000", "metered"])
    ws.append(["Petrol", "litres", 6200, "invoices"])
    ws.append(["LPG", "litres", 3100, "invoices"])
    safety = wb.create_sheet("Safety")
    safety.append(["Metric", Y])
    safety.append(["Work-related fatalities", 1])
    safety.append(["LTIFR", 0.42])
    safety.append(["Training hours", 14300])
    hidden = wb.create_sheet("Governance FY2024-25")
    hidden.append(["Metric", "Value"])
    hidden.append(["Women directors", 2])
    hidden.append(["Board size", 9])
    hidden.append(["Confirmed corruption incidents", 0])
    hidden.sheet_state = "hidden"
    wb.save(out / "operations_register.xlsx")

    # 3. Word memo that disagrees on water, so a conflict must be raised
    d = docx.Document()
    d.add_heading("Environment team memo FY2024-25", 1)
    d.add_paragraph("Total water withdrawal in FY2024-25 was estimated at 53,000 KL.")
    d.add_paragraph("Natural gas consumption in FY2024-25 was 15,000 SCM.")
    d.save(out / "environment_memo.docx")

    # 4. scanned invoice (image only PDF)
    image = Image.new("RGB", (1650, 700), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(["Effluent treatment statement FY2024-25", "",
                              "Wastewater discharged: 18,400 KL", "", "Non-hazardous waste: 383.5 tonnes"]):
        draw.text((80, 70 + i * 90), line, fill="black", font=font(48))
    image.save(out / "scanned_effluent_statement.pdf", resolution=200)

    truth = {  # metric: value in canonical units for FY2024-25
        "electricity_consumption": 12500, "renewable_electricity": 2500, "hazardous_waste": 36.5, "total_waste": 420,
        "total_employees": 850, "women_employees": 221, "revenue": 640, "diesel_consumption": 84000,
        "petrol_consumption": 6200, "lpg_consumption": 3100, "fatalities": 1, "ltifr": 0.42, "training_hours": 14300,
        "women_on_board": 2, "board_size": 9, "corruption_incidents": 0, "natural_gas_consumption": 15000,
        "wastewater_discharge": 18400, "non_hazardous_waste": 383.5}
    previous = {"electricity_consumption": 11800, "water_withdrawal": 51000, "total_employees": 790}
    # expected calculations, worked out by hand from the factor table
    s1 = (84000 * 2.66155 + 6200 * 2.075 + 3100 * 1.55713 + 15000 * 2.02633) / 1000
    s2 = 12500 * 710 / 1000
    s2m = 10000 * 710 / 1000

    # questionnaire: wording deliberately differs from the document labels
    q = [  # id, question, expected status, expected value
        ("Q1", "How much electrical power did we use in FY2024-25?", "answered", 12500),
        ("Q2", "Report the renewable energy consumed during FY2024-25.", "answered", 2500),
        ("Q3", "What volume of water was withdrawn in FY2024-25?", "conflict", None),
        ("Q4", "Quantity of hazardous waste generated in FY2024-25", "answered", 36.5),
        ("Q5", "State the total waste generated.", "answered", 420),
        ("Q6", "How many people were employed at year end?", "answered", 850),
        ("Q7", "Number of female employees", "answered", 221),
        ("Q8", "What percentage of the workforce are women?", "answered", 26.0),
        ("Q9", "What was the company turnover?", "answered", 640),
        ("Q10", "Diesel used in FY2024-25", "answered", 84000),
        ("Q11", "Please disclose Scope 1 GHG emissions.", "answered", round(s1, 3)),
        ("Q12", "Scope 2 emissions, location-based", "answered", s2),
        ("Q13", "Scope 2 emissions using the market-based method", "answered", s2m),
        ("Q14", "How many workers died at work during the year?", "answered", 1),
        ("Q15", "Lost time injury frequency rate", "answered", 0.42),
        ("Q16", "How many women sit on the board?", "answered", 2),
        ("Q17", "How many bribery cases were confirmed?", "answered", 0),
        ("Q18", "Volume of effluent discharged", "answered", 18400),
        ("Q19", "Electricity consumption in FY2023-24", "answered", 11800),
        ("Q20", "Describe your anti-bribery policy.", "needs_review", None),
        ("Q21", "Who has oversight of climate risk?", "needs_review", None),
        ("Q22", "Describe the biodiversity restoration programme.", "missing", None),
        ("Q23", "Tonnes of ozone depleting substances released", "missing", None),
        ("Q24", "What is the gender pay gap?", "missing", None),
    ]
    with open(out / "questionnaire.csv", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Ref", "Disclosure request"])
        writer.writerows([[i, text] for i, text, _, _ in q])
    (out / "ground_truth.json").write_text(json.dumps({
        "year": Y, "facts": truth, "previous_year": previous, "conflicts": ["water_withdrawal"],
        "questions": {i: {"status": s, "value": v} for i, _, s, v in q}}, indent=1))
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT))
