"""
Render data/fictional/schedule_of_benefits.md to a PDF (PLAN.md M6 step 2).

The Markdown file is the source of truth; the PDF is committed so the
two-document demo index can be rebuilt without this script. Every page
carries a FICTIONAL TEST DOCUMENT header and footer.

Usage (from the repo root; needs reportlab from requirements-dev.txt):
    python scripts/make_fictional_schedule_pdf.py
Supports the Markdown used in that file only: #/##/### headings,
paragraphs, "- " bullets and pipe tables.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE = REPO_ROOT / "data" / "fictional" / "schedule_of_benefits.md"
TARGET = SOURCE.with_suffix(".pdf")
LABEL = "FICTIONAL TEST DOCUMENT - not issued by any insurer - all amounts invented"


def blocks(text: str):
    """(kind, payload) blocks: h1/h2/h3/p/table."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line:
            i += 1
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            yield f"h{level}", line.lstrip("#").strip()
            i += 1
        elif line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(set(c) <= set("-: ") for c in cells):
                    rows.append(cells)
                i += 1
            yield "table", rows
        else:
            para = []
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "|")):
                para.append(lines[i].strip())
                i += 1
            yield "p", " ".join(para)


def build(source: Path = SOURCE, target: Path = TARGET) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    style = {"h1": styles["Title"], "h2": styles["Heading2"], "h3": styles["Heading3"],
             "p": styles["BodyText"]}
    story = []
    for kind, payload in blocks(source.read_text(encoding="utf-8")):
        if kind == "table":
            data = [[Paragraph(c, styles["BodyText"]) for c in row] for row in payload]
            table = Table(data, hAlign="LEFT")
            table.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            story += [table, Spacer(1, 8)]
        else:
            story.append(Paragraph(payload, style[kind]))

    def label(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 8)
        canvas.drawCentredString(LETTER[0] / 2, LETTER[1] - 0.45 * inch, LABEL)
        canvas.drawCentredString(LETTER[0] / 2, 0.45 * inch, f"{LABEL} - page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(target), pagesize=LETTER, title="Fictional Schedule of Benefits",
                            author="Insurance-Policy-RAG (fictional test document)",
                            invariant=1)
    doc.build(story, onFirstPage=label, onLaterPages=label)
    return target


if __name__ == "__main__":
    print(f"Wrote {build()}")
    sys.exit(0)
