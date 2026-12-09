"""Universal extraction: PDF (digital and scanned), Excel, Word, CSV, images, HTML and text.

Every document becomes a list of Blocks. A block is either a table (rows of (text, cell_ref)) or a
line of text. Facts are then read from blocks with the same two functions, whatever the file type.
"""
import csv
import io
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import units
from .metrics import METRICS, match_metric, normalise

MAX_ROWS, MAX_PAGES = 5000, 400


@dataclass
class Block:
    locator: str                     # "page 3", "sheet Energy" ...
    text: str = ""                   # used for text blocks and retrieval
    rows: list = field(default_factory=list)  # tables: [[(value, ref), ...], ...]
    context: str = ""                # sheet title / heading, used to find year and facility
    ocr: bool = False


YEAR_RE = re.compile(r"\b(?:FY\s*)?(20\d\d)\s*[-–/]\s*(\d\d(?:\d\d)?)\b|\b(FY|CY)\s*(20\d\d|\d\d)\b|\b(20[12]\d)\b", re.I)


def parse_year(text):
    """FY2023-24, FY24 and 2023-24 -> 'FY2023-24'. A bare 2024 or CY2024 -> 'CY2024'."""
    m = YEAR_RE.search(str(text or ""))
    if not m:
        return None
    if m.group(1):
        start, end = int(m.group(1)), int(m.group(2)) % 100
        return f"FY{start}-{end:02d}" if (start + 1) % 100 == end else None
    if m.group(3):
        year = int(m.group(4))
        year += 2000 if year < 100 else 0
        return f"FY{year - 1}-{year % 100:02d}" if m.group(3).upper() == "FY" else f"CY{year}"
    return f"CY{m.group(5)}"


def parse_number(text):
    s = str(text).strip()
    if not re.fullmatch(r"\(?-?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?\)?", s):
        return None
    value = float(s.strip("()").replace(",", ""))
    return -value if s.startswith("(") else value


def facility_in(text):
    m = re.search(r"\b(?:facility|plant|site|location|unit name)\s*[:\-]\s*([A-Za-z][A-Za-z &]{1,40})", str(text), re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"\b([A-Z][a-z]+) (?:Plant|Facility|Campus|Works)\b", str(text))
    return m.group(1) if m and m.group(1).lower() not in ("the", "our", "each", "every") else ""


def basis_of(text):
    return "estimated" if re.search(r"\b(estimat\w*|approx\w*|provisional)\b", str(text), re.I) else "actual"


# ---------------------------------------------------------------- facts
def make_fact(metric, number, raw_unit, year, facility, basis, locator, confidence, source_text):
    target = METRICS[metric][1]
    unit = units.clean(raw_unit)
    if target in ("count", "rate", "hours"):
        value = number
    elif not unit:
        return None                 # a physical quantity without a unit is unusable
    else:
        value = units.convert(number, unit, target)
    if value is None:
        return None
    if not year:
        confidence -= 0.25
    return dict(metric=metric, value=round(value, 6), unit=target, raw_value=str(number), raw_unit=raw_unit or "",
                year=year or "", facility=facility or "", basis=basis,
                boundary="facility" if facility else "company", locator=locator,
                confidence=round(max(confidence, 0.1), 2), source_text=source_text)


def unit_from_label(label):
    for part in re.findall(r"\(([^)]*)\)|\[([^\]]*)\]|\bin ([A-Za-z0-9³ ]+)$", label):
        for candidate in part:
            if candidate and units.clean(candidate) in units.UNITS:
                return candidate
    return ""


def table_facts(block):
    rows = block.rows
    header_at, columns = None, {}
    for i, row in enumerate(rows[:15]):
        if len({str(v).strip() for v, _ in row if str(v).strip()}) < 2:
            continue                 # a (merged) title row, not a header
        names = [normalise(v) for v, _ in row]
        years = {j: parse_year(v) for j, (v, _) in enumerate(row) if parse_year(v) and len(str(v)) < 30}
        value_cols = [j for j, n in enumerate(names) if n in ("value", "quantity", "amount", "consumption", "total")]
        if years or value_cols:
            header_at = i
            columns["values"] = years or {value_cols[0]: None}
            for j, n in enumerate(names):
                if n in ("unit", "units", "uom", "please specify unit"):
                    columns["unit"] = j
                elif n in ("facility", "plant", "site", "location"):
                    columns["facility"] = j
                elif n in ("year", "period", "financial year", "reporting year"):
                    columns["year"] = j
                    columns["values"].pop(j, None)
                elif n in ("basis", "data type", "actual estimated", "remarks"):
                    columns["basis"] = j
            if columns["values"]:
                break
            header_at = None
    if header_at is None:
        return []
    facts = []
    context_year = parse_year(block.context)
    context_facility = facility_in(block.context)
    section = ""
    for row in rows[header_at + 1:]:
        row_text = " ".join(str(v) for v, _ in row).lower()
        if re.search(r"\bfrom (non[- ]?)?renewable sources\b", row_text):
            section = "nonrenewable" if "non" in row_text else "renewable"
        get = lambda key: str(row[columns[key]][0]).strip() if key in columns and columns[key] < len(row) else ""
        label_col, metric, score = None, None, 0
        for j, (v, _) in enumerate(row):
            if j not in columns["values"] and j != columns.get("facility") and parse_number(v) is None:
                found, s = match_metric(str(v))
                if found:
                    label_col, metric, score = j, found, s
                    break
        if metric is None:
            continue
        if metric == "electricity_consumption" and section:
            metric = "renewable_electricity" if section == "renewable" else "nonrenewable_electricity"
        label = str(row[label_col][0])
        raw_unit = get("unit") or unit_from_label(label) or unit_from_label(" ".join(str(v) for v, _ in rows[header_at]))
        for j, year in columns["values"].items():
            if j >= len(row):
                continue
            cell_raw = str(row[j][0]).strip()
            number = parse_number(cell_raw)
            cell_unit = raw_unit
            if number is None:
                m_cell = re.fullmatch(rf"([\d,]*\d(?:\.\d+)?)\s*[-–]?\s*({units.UNIT_PATTERN})", cell_raw, re.I)
                if m_cell:
                    number = parse_number(m_cell.group(1))
                    cell_unit = m_cell.group(2)
            if number is None:
                continue
            ref = row[j][1]
            snippet = " | ".join(str(v) for v, _ in row if str(v).strip())
            fact = make_fact(metric, number, cell_unit,
                             year or parse_year(get("year")) or context_year,
                             get("facility") or context_facility,
                             basis_of(f"{label} {get('basis')}"),
                             f"{block.locator}, {ref}", (0.8 if block.ocr else 0.92) + 0.05 * (score - 0.7), snippet)
            if fact:
                facts.append(fact)
    return facts


def line_facts(block, doc_year, doc_facility):
    """Read sentences such as 'Total water withdrawal in FY2023-24 was 12,500 KL.'"""
    facts = []

    def extract_clause(clause, fallback_metric=None, fallback_year=None):
        year = parse_year(clause) or fallback_year
        without_years = YEAR_RE.sub(" ", clause)
        without_scope = re.sub(r"\bscope\s*[123]\b", lambda m: m.group().replace(" ", ""), without_years, flags=re.I)
        label = re.sub(r"scope([123])", r"scope \1", without_scope, flags=re.I)
        metric, _ = match_metric(label)
        metric = metric or fallback_metric
        if not metric:
            return []
        target = METRICS[metric][1]
        if target in ("count", "rate", "hours"):
            found = re.findall(r"(?:\bwas\b|\bwere\b|\bis\b|\bof\b|:|=|\bat\b|\bstood at\b)\s*([\d,]+(?:\.\d+)?)(?![\d%])", without_scope)
            pairs = [(n, "") for n in found]
        else:
            pairs = re.findall(rf"([\d,]*\d(?:\.\d+)?)\s*({units.UNIT_PATTERN})(?![A-Za-z0-9])", without_scope, re.I)
        if len(pairs) != 1:
            return []
        number = parse_number(pairs[0][0].strip(","))
        if number is None:
            return []
        fact = make_fact(metric, number, pairs[0][1], year, facility_in(clause) or doc_facility,
                         basis_of(clause), block.locator, 0.6 if block.ocr else 0.78, clause.strip())
        return [fact] if fact else []

    normalized_text = re.sub(r"\bRs\.?\s+", "INR ", block.text)
    for sentence in re.split(r"(?<=[.;])\s+|\n", normalized_text):
        found = extract_clause(sentence, fallback_year=parse_year(block.context) or doc_year)
        if found:
            facts.extend(found)
            continue
        # Handle comparative sentences where each clause states its own period and single value
        clauses = re.split(r",\s*(?:against|compared\s+to|versus|vs\.?|while)\s+", sentence, flags=re.I)
        if len(clauses) > 1:
            without_years = YEAR_RE.sub(" ", sentence)
            label = re.sub(r"\bscope\s*([123])\b", r"scope \1", without_years, flags=re.I)
            shared_metric, _ = match_metric(label)
            if shared_metric and all(parse_year(c) for c in clauses):
                for c in clauses:
                    facts.extend(extract_clause(c, fallback_metric=shared_metric))
    return facts


NUMBER_TOKEN = re.compile(r"^\(?-?[\d,]*\d(?:\.\d+)?\)?\*?$|^(?:nil|-)$", re.I)


def column_facts(block, state):
    """Unruled text tables (typical of BRSR): a header line with several years, then 'label ... n1 n2' rows.

    state carries the column years, leadership/essential section, and 'renewable / non-renewable' across pages.
    """
    def split_row(line_text):
        inline_u = re.findall(rf"(?:[-–]\s*)?({units.UNIT_PATTERN})\b", line_text, re.I)
        cleaned = re.sub(rf"(?:\s*[-–]\s*|\s+)({units.UNIT_PATTERN})(?=\s|$)", "", line_text, flags=re.I)
        # Handle split '5,87,01,326.4 – Mega' when 'Joules' wrapped to the next line
        if re.search(r"[-–]\s*Mega\s*$", cleaned, re.I):
            cleaned = re.sub(r"\s*[-–]\s*Mega\s*$", "", cleaned, flags=re.I)
            inline_u = inline_u + ["MJ"]
        cleaned = re.sub(r"\bnot\s+calculated\b", "NA", cleaned, flags=re.I)
        toks = cleaned.split()
        nums = []
        while toks and (NUMBER_TOKEN.match(toks[-1]) or toks[-1].upper() == "NA"):
            nums.insert(0, toks.pop())
        return " ".join(toks), nums, inline_u

    facts, heading, section_heading = [], "", ""
    lines = [ln.strip() for ln in block.text.split("\n") if ln.strip()]
    i = 0
    while i < len(lines):
        text = lines[i]
        i += 1
        years = [parse_year(t) for t in re.findall(r"FY\s*20\d\d\s*[-–/]\s*\d\d(?:\d\d)?", text)]
        if len(years) >= 2 and len(re.sub(r"[A-Za-z0-9\s\-–/*]", "", text)) < 3:
            state["years"], state["section"] = [y for y in years if y], ""
            if re.search(r"waste generated|representation of women|metric tonnes|kilolitres|joules", text, re.I):
                section_heading = text
            continue
        low = text.lower()
        if re.match(r"leadership indicators\b", low):
            state["leadership"] = True
            continue
        if re.match(r"(?:essential indicators|principle\s+\d+)\b", low):
            state["leadership"] = False
            continue
        if re.match(r"from (non[- ])?renewable sources", low):
            state["section"] = "nonrenewable" if "non" in low[:14] else "renewable"
            continue

        label, numbers, inline_units = split_row(text)
        # Wrapped cell Case 1: label on line i, standalone values on line i+1 (e.g. BRSR Scope 1/2)
        if not numbers and label and i < len(lines):
            nxt_label, nxt_nums, nxt_units = split_row(lines[i])
            if nxt_nums and not nxt_label and match_metric(re.sub(r"\([A-Za-z]\)", " ", label))[0]:
                numbers, inline_units = nxt_nums, inline_units + nxt_units
                text = f"{text} {lines[i]}"
                i += 1
        # Wrapped cell Case 2: first year's number wrapped to line i before 'label ... second_number' on line i+1
        elif numbers and not label and i < len(lines) and state.get("years"):
            nxt_label, nxt_nums, nxt_units = split_row(lines[i])
            if nxt_label and nxt_nums and len(numbers) + len(nxt_nums) == len(state["years"]):
                label = nxt_label
                numbers = numbers + nxt_nums
                inline_units = inline_units + nxt_units
                text = f"{lines[i]} ({text})"
                i += 1

        if not numbers or not label:
            if not numbers:
                heading = text
                if re.search(r"waste generated|representation of women|metric tonnes|kilolitres|joules", text, re.I):
                    section_heading = text
            continue
        if re.search(r"\bby (?:source|destination)\b", label, re.I):
            continue
        values = []
        for n in numbers:
            if n.upper() == "NA" or n == "-":
                values.append(("SKIP", False))
            elif n.lower() == "nil":
                values.append((0.0, True))
            else:
                values.append((parse_number(n.rstrip("*")), False))
        if any(v is None for v, _ in values):
            continue
        base = dict(locator=f"{block.locator}, row '{label[:60]}'", source_text=text)
        pairs = []
        if "total employees" in label.lower() and len(values) == 5 and state.get("doc_year"):
            pairs = [("total_employees", values[0][0], values[0][1], state["doc_year"], ""),
                     ("women_employees", values[3][0], values[3][1], state["doc_year"], "")]
        elif ("board of directors" in label.lower() and "representation of women" in section_heading.lower()
              and len(values) == 3 and state.get("doc_year")
              and isinstance(values[0][0], float) and values[0][0] > 0
              and abs(values[2][0] - 100 * values[1][0] / values[0][0]) <= 2):
            pairs = [("board_size", values[0][0], values[0][1], state["doc_year"], ""),
                     ("women_on_board", values[1][0], values[1][1], state["doc_year"], "")]
        elif (len(values) == len(state.get("years", [])) and not re.match(r"(?i)other\b|\(i+v?\)", label)
              and "%" not in label and not re.search(r"(?i)scope 1 and scope 2|scope 1 & 2", label)):
            metric, _ = match_metric(re.sub(r"\([A-Za-z]\)", " ", label))
            if metric is None and re.match(r"(?i)total \(", label) and "waste generated" in (heading + " " + section_heading).lower():
                metric = "total_waste"
            if metric == "electricity_consumption" and state.get("section"):
                metric = "renewable_electricity" if state["section"] == "renewable" else "nonrenewable_electricity"
            if metric:
                pairs = [(metric, v, is_nil, y, "") for (v, is_nil), y in zip(values, state["years"])]
        for metric, value, is_nil, year, facility in pairs:
            if value == "SKIP":
                continue
            # Leadership Indicators repeat Essential rows for subset areas (e.g. water-stressed); skip Nil subsets
            if state.get("leadership") and is_nil and metric in (
                    "water_withdrawal", "wastewater_discharge", "electricity_consumption",
                    "renewable_electricity", "nonrenewable_electricity"):
                continue
            target = METRICS[metric][1]
            inferred_unit = (
                unit_from_label(label)
                or ("tCO2e" if target == "tCO2e" and ("co2" in low or "tonnes" in low) else "")
                or (inline_units[-1] if inline_units else "")
                or (m.group() if (m := re.search(units.UNIT_PATTERN, f"{heading} {section_heading}", re.I)) else "")
                or ("INR crore" if target == "INR crore" else "")
                or (target if is_nil else "")
            )
            raw_unit = "" if target in ("count", "rate", "hours") else inferred_unit
            fact = make_fact(metric, value, raw_unit, year, facility, "actual", base["locator"], 0.85, text)
            if fact:
                facts.append(fact)
    return facts


def derive_totals(facts):
    """Total electricity = renewable + non-renewable electricity, when a report splits them (BRSR does)."""
    out = []
    by = {(f["metric"], f["year"], f["facility"]): f for f in facts}
    for (metric, year, facility), a in by.items():
        b = by.get(("nonrenewable_electricity", year, facility))
        if metric == "renewable_electricity" and b and ("electricity_consumption", year, facility) not in by:
            out.append(dict(a, metric="electricity_consumption", value=round(a["value"] + b["value"], 6),
                            locator=f"{a['locator']} + {b['locator']} (derived: renewable + non-renewable)",
                            confidence=round(min(a["confidence"], b["confidence"]) - 0.05, 2),
                            source_text=a["source_text"] + " || " + b["source_text"], raw_value=f"{a['raw_value']}+{b['raw_value']}"))
    return out


# ---------------------------------------------------------------- readers
def _find_tesseract():
    for candidate in (
        os.getenv("TESSERACT_CMD"),
        shutil.which("tesseract"),
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        str(Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR" / "tesseract.exe"),
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def ocr_image(image):
    import pytesseract
    cmd = _find_tesseract()
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    return pytesseract.image_to_string(image)


def read_pdf(path, warnings):
    import pdfplumber
    blocks = []
    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            warnings.append(f"only the first {MAX_PAGES} pages were read")
        for n, page in enumerate(pdf.pages[:MAX_PAGES], 1):
            try:
                text = page.extract_text() or ""
                if len(text.strip()) < 20:
                    try:
                        img = page.to_image(resolution=200)
                        text = ocr_image(img.original)
                        img.original.close()
                        warnings.append(f"page {n} was scanned; read with OCR")
                        blocks.append(Block(f"page {n}", text, ocr=True))
                    except Exception as exc:
                        warnings.append(f"page {n}: OCR failed ({exc})")
                    continue
                has_grid = len(page.rects) >= 4 or (
                    sum(abs(l["top"] - l["bottom"]) < 2 for l in page.lines) >= 2
                    and sum(abs(l["x0"] - l["x1"]) < 2 for l in page.lines) >= 2
                )
                tables = page.find_tables() if has_grid else []
                for t, table in enumerate(tables, 1):
                    rows = [[((c or "").replace("\n", " "), f"table {t} row {r} col {k}") for k, c in enumerate(row, 1)]
                            for r, row in enumerate(table.extract(), 1)]
                    blocks.append(Block(f"page {n}", "\n".join(" | ".join(v for v, _ in r) for r in rows), rows, context=text[:300]))
                # the whole page is read as text too (tables without ruling are not always detected whole);
                # identical facts found twice are merged later
                blocks.append(Block(f"page {n}", text))
            finally:
                page.flush_cache()
    return blocks


def read_excel(path, warnings):
    import openpyxl
    from openpyxl.formula.translate import Translator  # noqa: F401  (ensures formula support is installed)
    values = openpyxl.load_workbook(path, data_only=True)
    formulas = openpyxl.load_workbook(path, data_only=False)
    blocks = []
    for ws in formulas.worksheets:
        cached = values[ws.title]
        if ws.sheet_state != "visible":
            warnings.append(f"sheet '{ws.title}' is hidden; it was read and is marked in citations")
        merged = {}
        for rng in ws.merged_cells.ranges:
            top = ws.cell(rng.min_row, rng.min_col).coordinate
            for row in range(rng.min_row, rng.max_row + 1):
                for col in range(rng.min_col, rng.max_col + 1):
                    merged[(row, col)] = top
        rows = []
        for r in range(1, min(ws.max_row, MAX_ROWS) + 1):
            out = []
            for c in range(1, ws.max_column + 1):
                ref = merged.get((r, c), ws.cell(r, c).coordinate)
                value = cached[ref].value
                if value is None and str(ws[ref].value).startswith("="):
                    value = evaluate(ws, cached, ref)
                    if value is None:
                        warnings.append(f"{ws.title}!{ref}: formula has no stored result and could not be computed")
                if isinstance(value, float):
                    value = int(value) if value.is_integer() else round(value, 6)
                out.append(("" if value is None else str(value), f"cell {ref}"))
            if any(v for v, _ in out):
                rows.append(out)
        hidden = " (hidden)" if ws.sheet_state != "visible" else ""
        title = " ".join(v for row in rows[:3] for v, _ in row[:2])
        blocks.append(Block(f"sheet {ws.title}{hidden}", "\n".join(" | ".join(v for v, _ in r if v) for r in rows),
                            rows, context=f"{ws.title} {title}"))
    return blocks


def evaluate(ws, cached, ref, depth=0):
    """Minimal formula evaluator for + - * / and SUM/AVERAGE/MIN/MAX. Anything else returns None (never guessed)."""
    formula = str(ws[ref].value)
    if not formula.startswith("=") or depth > 8:
        return None

    def cell(name):
        clean_name = name.replace("$", "")
        raw = cached[clean_name].value
        if raw is None:
            raw = ws[clean_name].value
            if str(raw).startswith("="):
                raw = evaluate(ws, cached, clean_name, depth + 1)
        return 0 if raw is None else float(raw)

    try:
        expr = re.sub(r"\$([A-Z]+)\$(\d+)|\$([A-Z]+)(\d+)|([A-Z]+)\$(\d+)",
                      lambda m: "".join(g for g in m.groups() if g), formula[1:])

        def agg(fn):
            def _replace(match):
                vals = [cell(c.coordinate) for row in ws[match.group(1)] for c in row]
                if not vals:
                    return "0"
                return str(fn(vals))
            return _replace

        expr = re.sub(r"SUM\(([A-Z]+\d+:[A-Z]+\d+)\)", agg(sum), expr, flags=re.I)
        expr = re.sub(r"AVERAGE\(([A-Z]+\d+:[A-Z]+\d+)\)", agg(lambda v: sum(v) / len(v)), expr, flags=re.I)
        expr = re.sub(r"MIN\(([A-Z]+\d+:[A-Z]+\d+)\)", agg(min), expr, flags=re.I)
        expr = re.sub(r"MAX\(([A-Z]+\d+:[A-Z]+\d+)\)", agg(max), expr, flags=re.I)
        expr = re.sub(r"\b[A-Z]+\d+\b", lambda m: str(cell(m.group())), expr)
        if not re.fullmatch(r"[\d.+\-*/() e]+", expr) or "**" in expr:
            return None
        return float(eval(expr, {"__builtins__": {}}, {}))  # only digits and operators reach here
    except Exception:
        return None


def read_docx(path, warnings):
    import docx
    d = docx.Document(path)
    paragraphs = [p.text for p in d.paragraphs if p.text.strip()]
    blocks = [Block(f"paragraph {i}", t) for i, t in enumerate(paragraphs, 1)]
    for t, table in enumerate(d.tables, 1):
        rows = [[(c.text.strip(), f"row {r} col {k}") for k, c in enumerate(row.cells, 1)]
                for r, row in enumerate(table.rows, 1)]
        blocks.append(Block(f"table {t}", "\n".join(" | ".join(v for v, _ in r) for r in rows), rows,
                            context=" ".join(paragraphs[:3])))
    return blocks


def read_csv(path, warnings):
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    rows = [[(v, f"row {r} col {k}") for k, v in enumerate(row, 1)]
            for r, row in enumerate(csv.reader(io.StringIO(text)), 1) if r <= MAX_ROWS]
    return [Block("csv", text, rows, context=Path(path).stem)]


def read_image(path, warnings):
    from PIL import Image
    warnings.append("image read with OCR")
    return [Block("image", ocr_image(Image.open(path)), ocr=True)]


def read_text(path, warnings):
    text = Path(path).read_text(errors="replace")
    if Path(path).suffix.lower() in (".html", ".htm"):
        from bs4 import BeautifulSoup
        text = BeautifulSoup(text, "html.parser").get_text("\n")
    parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return [Block(f"paragraph {i}", p) for i, p in enumerate(parts, 1)]


READERS = {".pdf": read_pdf, ".xlsx": read_excel, ".xlsm": read_excel, ".docx": read_docx, ".csv": read_csv,
           ".png": read_image, ".jpg": read_image, ".jpeg": read_image, ".tif": read_image,
           ".txt": read_text, ".md": read_text, ".html": read_text, ".htm": read_text}


def extract(path):
    """Return (blocks, facts, warnings). facts carry the index of the block they came from."""
    suffix = Path(path).suffix.lower()
    if suffix not in READERS:
        raise ValueError(f"unsupported file type: {suffix}")
    warnings = []
    blocks = READERS[suffix](path, warnings)
    head = "\n".join(b.text for b in blocks[:5])[:1500]
    first_lines = "\n".join(head.strip().split("\n")[:4])
    first_line = head.strip().split("\n")[0] if head.strip() else ""
    years = {parse_year(m.group()) for m in YEAR_RE.finditer(head)} - {None}
    fy_years = {y for y in years if y.startswith("FY")}
    doc_year = parse_year(first_lines) or (fy_years.pop() if len(fy_years) == 1 else (years.pop() if len(years) == 1 else None))
    doc_facility = facility_in(first_line)
    period = re.search(r"April\s+1,?\s+(20\d\d)\s+to\s+March\s+31,?\s+(20\d\d)", "\n".join(b.text for b in blocks[:6]), re.I)
    if period and int(period.group(2)) == int(period.group(1)) + 1:
        doc_year = f"FY{period.group(1)}-{int(period.group(2)) % 100:02d}"
    facts, state = [], {"doc_year": doc_year}
    for index, block in enumerate(blocks):
        block.context = block.context or first_line
        if block.rows:
            found = table_facts(block)
        else:
            found = column_facts(block, state) + line_facts(block, doc_year, doc_facility)
        for fact in found:
            if not fact["year"] and doc_year:
                fact["year"] = doc_year
            if not fact["facility"] and doc_facility:
                fact["facility"], fact["boundary"] = doc_facility, "facility"
            fact["block"] = index
            facts.append(fact)
    seen, unique = set(), []
    for f in facts + [dict(d, block=0) for d in derive_totals(facts)]:     # same value read twice is one fact
        key = (f["metric"], f["year"], f["facility"], f["value"], f["locator"].split(",")[0])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return blocks, unique, list(dict.fromkeys(warnings))
