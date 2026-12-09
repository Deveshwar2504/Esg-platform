"""Agent 12: Report Generation Agent — compiles verified answers, calculations, compliance, and conflicts."""
import io
import json

from .. import db
from .registry import agent


def build_report_pdf(run_id):
    """Render a structured ESG report PDF from stored database records for the given run."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    answers = db.query("SELECT * FROM answers WHERE run_id=? ORDER BY id", (run_id,))
    calcs = db.query("SELECT * FROM calculations WHERE run_id=? ORDER BY id", (run_id,))
    comp = db.query("SELECT * FROM compliance WHERE run_id=? ORDER BY id", (run_id,))
    open_conflicts = db.query("SELECT * FROM conflicts WHERE run_id=? AND status='open' ORDER BY id", (run_id,))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=32, rightMargin=32, topMargin=32, bottomMargin=32)
    styles = getSampleStyleSheet()
    cell_style = styles["BodyText"]
    cell_style.fontSize = 8
    cell_style.leading = 10

    def p(text):
        safe = str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return Paragraph(safe, cell_style)

    def make_table(headers, rows, widths):
        data = [[Paragraph(f"<b>{h}</b>", cell_style) for h in headers]] + [[p(c) for c in r] for r in rows]
        tbl = Table(data, colWidths=widths, repeatRows=1)
        tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f6f4a")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5cf")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f7f5")]),
                ]
            )
        )
        return tbl

    story = [
        Paragraph(f"ESG Sustainability Intelligence Report - Run {run_id}", styles["Title"]),
        Paragraph(f"Objective: {run['objective'] if run else ''}", styles["Normal"]),
        Paragraph(f"Generated: {db.now()} | Unresolved conflicts: {len(open_conflicts)}", styles["Normal"]),
        Spacer(1, 12),
    ]
    if answers:
        story.append(Paragraph("Questionnaire Answers", styles["Heading2"]))
        rows = [
            [
                a["qid"],
                a["question"][:120],
                a["status"],
                f"{a['value']} {a['unit']}".strip() if a["status"] == "answered" else "-",
                "; ".join(f"{e['document']} ({e['locator']})" for e in json.loads(a["evidence"])[:2]) or "-",
            ]
            for a in answers
        ]
        story.append(make_table(["ID", "Question", "Status", "Answer", "Sources"], rows, [36, 175, 68, 95, 155]))
        story.append(Spacer(1, 12))
    if calcs:
        story.append(Paragraph("Deterministic Calculations", styles["Heading2"]))
        rows = [
            [c["metric"], c["year"], c["facility"] or "company", f"{c['value']} {c['unit']}", c["formula"], c["factor_version"]]
            for c in calcs
        ]
        story.append(make_table(["Metric", "Year", "Facility", "Value", "Formula", "Factor"], rows, [88, 52, 55, 78, 196, 60]))
        story.append(Spacer(1, 12))
    if comp:
        story.append(Paragraph("Compliance Assessment", styles["Heading2"]))
        rows = [[c["framework"], c["code"], c["title"], c["status"], c["reason"]] for c in comp]
        story.append(make_table(["Framework", "Code", "Requirement", "Status", "Reason"], rows, [65, 48, 120, 82, 214]))
        story.append(Spacer(1, 12))
    if open_conflicts:
        story.append(Paragraph("Open Evidence Requests / Conflicts", styles["Heading2"]))
        for c in open_conflicts:
            story.append(Paragraph(f"- {c['request']} ({c['reason']})", styles["Normal"]))
    doc.build(story)
    return buf.getvalue()


@agent(
    "report_generation",
    "Writes the report from stored, verified results only",
    {},
    {"markdown": "str"},
    ["database"],
)
def report_generation(ctx):
    """Generate a structured Markdown ESG report from verified database outputs."""
    def table(header, rows):
        esc = lambda v: str(v).replace("|", "/").replace("\n", " ")
        lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        return lines + ["| " + " | ".join(esc(v) for v in r) + " |" for r in rows] + [""]

    run = ctx.run_id
    answers = db.query("SELECT * FROM answers WHERE run_id=?", (run,))
    calcs = db.query("SELECT * FROM calculations WHERE run_id=?", (run,))
    comp = db.query("SELECT * FROM compliance WHERE run_id=?", (run,))
    open_conflicts = db.query("SELECT * FROM conflicts WHERE run_id=? AND status='open'", (run,))
    out = [
        f"# ESG report - run {run}",
        "",
        f"Objective: {ctx.params['objective']}",
        f"Generated: {db.now()}",
        "",
        f"Unresolved conflicts: {len(open_conflicts)}. Conflicted figures are left out, not chosen.",
        "",
    ]
    if answers:
        out += ["## Questionnaire", ""] + table(
            ["ID", "Question", "Status", "Answer", "Source"],
            [
                [
                    a["qid"],
                    a["question"],
                    a["status"],
                    f"{a['value']} {a['unit']}" if a["status"] == "answered" else "-",
                    "; ".join(f"{e['document']} ({e['locator']})" for e in json.loads(a["evidence"])[:2]) or "-",
                ]
                for a in answers
            ],
        )
    if calcs:
        out += ["## Calculations", ""] + table(
            ["Metric", "Year", "Facility", "Value", "Formula", "Factor version"],
            [
                [c["metric"], c["year"], c["facility"] or "company", f"{c['value']} {c['unit']}", c["formula"], c["factor_version"]]
                for c in calcs
            ],
        )
    if comp:
        out += ["## Compliance", ""] + table(
            ["Framework", "Code", "Requirement", "Status", "Reason"],
            [[c["framework"], c["code"], c["title"], c["status"], c["reason"]] for c in comp],
        )
    if open_conflicts:
        out += ["## Evidence requests", ""] + [f"- {c['request']} Reason: {c['reason']}." for c in open_conflicts]
    return {"markdown": "\n".join(out)}
