"""Backward-compatible re-export of the 12 modular ESG agents and helpers."""
from .calculation import calculation  # noqa: F401
from .compliance import compliance_agent  # noqa: F401
from .document_extraction import document_extraction  # noqa: F401
from .esg_mapping import esg_mapping  # noqa: F401
from .helpers import (  # noqa: F401
    FUEL_AND_GRID,
    INPUTS,
    PIPELINE,
    decisions,
    evidence_of,
    latest_year,
    load_facts,
    stored_conflicts,
    verify_answer,
)
from .orchestrator import orchestrator  # noqa: F401
from .planner import planner  # noqa: F401
from .rag import rag  # noqa: F401
from .report_generation import build_report_pdf, report_generation  # noqa: F401
from .research import research  # noqa: F401
from .verification import verification  # noqa: F401
from .web_scraping import web_scraping  # noqa: F401
from .web_search import web_search  # noqa: F401
