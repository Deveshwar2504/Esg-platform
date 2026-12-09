"""Read any questionnaire and map each question to a metric, without fixed column names."""
import csv
import re
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from .extraction import parse_year
from .metrics import METRICS, match_metric, normalise

QUESTION_WORDS = re.compile(r"\?|^(what|how|please|provide|report|disclose|state|describe|does|do|is|are|has|have|total|number|give|list)\b", re.I)


def load_rows(path):
    suffix = Path(path).suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        return [(ws.title, [["" if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True)])
                for ws in wb.worksheets]
    if suffix == ".csv":
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
            return [("csv", list(csv.reader(fh)))]
    if suffix == ".docx":
        import docx
        d = docx.Document(path)
        rows = [[p.text] for p in d.paragraphs if p.text.strip()]
        rows += [[c.text for c in r.cells] for t in d.tables for r in t.rows]
        return [("docx", rows)]
    if suffix == ".pdf":
        import pdfplumber
        rows = []
        with pdfplumber.open(path) as pdf:
            for p_idx, page in enumerate(pdf.pages, 1):
                tables = page.extract_tables() or []
                for tbl in tables:
                    for row in tbl:
                        cleaned = [("" if c is None else str(c).replace("\n", " ").strip()) for c in row]
                        if any(cleaned):
                            rows.append(cleaned)
                if not tables:
                    for line in (page.extract_text() or "").splitlines():
                        if line.strip():
                            rows.append([line.strip()])
        return [("pdf", rows)]
    return [("text", [[line] for line in Path(path).read_text(errors="replace").splitlines()])]


def load_questions(path):
    """Pick the column whose cells look most like questions, in each sheet."""
    questions = []
    for sheet, rows in load_rows(path):
        width = max((len(r) for r in rows), default=0)

        def score(col):
            cells = [r[col].strip() for r in rows if col < len(r) and r[col].strip()]
            return sum(bool(QUESTION_WORDS.search(c)) * 3 + (len(c.split()) > 3) for c in cells)

        if not width:
            continue
        col = max(range(width), key=score)
        for n, row in enumerate(rows, 1):
            text = row[col].strip() if col < len(row) else ""
            if len(text.split()) < 3 and not QUESTION_WORDS.search(text):
                continue
            if n == 1 and len(text.split()) <= 3 and not text.endswith("?"):
                continue
            first = row[0].strip() if col != 0 and row else ""
            qid = first if first and len(first) <= 20 else f"{sheet}!{n}"
            questions.append({"qid": qid, "question": text})
    return questions


# phrasing that people use in questions but that rarely appears as a row label
EXTRA = {
    "electricity_consumption": "how much power electrical energy drawn from the grid used",
    "renewable_electricity": "clean power solar wind renewable energy sourced",
    "water_withdrawal": "volume of water drawn abstracted consumed by operations",
    "hazardous_waste": "dangerous toxic chemical waste produced generated",
    "women_employees": "how many women female staff work",
    "total_employees": "how many people staff permanent contractual workforce are employed",
    "fatalities": "how many workers died deaths fatal accidents at work",
    "women_on_board": "lady female women directors board members gender diversity on the board",
    "scope1_emissions": "greenhouse gas from sources owned or controlled direct footprint fuel combustion",
    "scope2_location_emissions": "greenhouse gas from bought electricity",
    "corruption_incidents": "bribery anti corruption cases confirmed",
    "revenue": "annual sales income turnover value",
    "training_hours": "learning upskilling and development hours delivered",
}
DERIVED = {"ghg_intensity_revenue": r"intensity.*(revenue|turnover|crore)|(revenue|turnover).*intensity",
           "ghg_intensity_employee": r"intensity.*employee|emissions? per employee",
           "women_percentage": r"(percentage|percent|share|proportion|ratio|%).*(women|female)|(women|female).*(percentage|share|ratio|%)"}
NARRATIVE = re.compile(r"\b(policy|policies|describe|process|mechanism|governance|oversight|committee|strategy|"
                       r"commitment|approach|initiative|certif\w+|assurance|risk)\b", re.I)


class Mapper:
    def __init__(self):
        self.ids = list(METRICS)
        corpus = [" ".join([METRICS[m][0], *METRICS[m][3], EXTRA.get(m, "")]) for m in self.ids]
        self.word = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        self.char = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5))
        self.wm = self.word.fit_transform(corpus)
        self.cm = self.char.fit_transform(corpus)

    def map(self, question):
        """Return (metric or None, method, score)."""
        text = normalise(question)
        for metric, pattern in DERIVED.items():
            if re.search(pattern, question, re.I):
                return metric, "rule", 0.95
        if re.search(r"scope 2", text) and "market" in text:
            return "scope2_market_emissions", "rule", 0.98
        scope = re.search(r"scope ([123])", text)
        if scope:
            return {"1": "scope1_emissions", "2": "scope2_location_emissions", "3": "scope3_emissions"}[scope.group(1)], "rule", 0.97
        if NARRATIVE.search(question) and not re.search(r"\b(how many|how much|number of|total|volume|quantity)\b", question, re.I):
            return None, "narrative", 0.0
        if (re.search(r"\b(women|woman|female|lady|ladies|gender)\b", text)
                and re.search(r"\b(board|director|directors)\b", text)
                and not re.search(r"\b(percentage|percent|share|proportion|ratio)\b", text)):
            return "women_on_board", "rule", 0.94
        metric, score = match_metric(question.replace(" per ", " for each "))
        if metric:
            return metric, "synonym", max(score, 0.85)
        sims = 0.5 * (self.wm @ self.word.transform([text]).T).toarray().ravel() + \
            0.5 * (self.cm @ self.char.transform([text]).T).toarray().ravel()
        order = np.argsort(-sims)
        if sims[order[0]] >= 0.2 and sims[order[0]] - sims[order[1]] >= 0.03:
            return self.ids[order[0]], "similarity", round(float(min(0.8, 0.4 + sims[order[0]])), 2)
        return None, "unmapped", round(float(sims[order[0]]), 2)


def question_scope(question, facilities):
    facility = next((f for f in facilities if f and re.search(rf"\b{re.escape(f)}\b", question, re.I)), "")
    return parse_year(question), facility
