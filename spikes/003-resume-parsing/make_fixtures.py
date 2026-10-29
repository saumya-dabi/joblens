"""Write resumes/*.txt|pdf|docx and gold/*.json from fixtures_src.py. Idempotent.

Run: .venv/bin/python spikes/003-resume-parsing/make_fixtures.py
"""
from __future__ import annotations

import json
from pathlib import Path

import fixtures_holdout as H
from fixtures_src import BANNER, FORMATS, GOLD, RESUMES, TWO_COLUMN

RESUMES = {**RESUMES, **H.RESUMES}
GOLD = {**{k: {"split": "dev", **v} for k, v in GOLD.items()}, **H.GOLD}
FORMATS = {**FORMATS, **H.FORMATS}

HERE = Path(__file__).resolve().parent
RES = HERE / "resumes"
GOLD_DIR = HERE / "gold"
FONT = "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"


def write_pdf(name: str, text: str, path: Path) -> None:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_font("dv", "", FONT)
    pdf.add_font("dv", "B", FONT_B)
    pdf.set_auto_page_break(True, margin=12)
    pdf.add_page()
    if name in TWO_COLUMN:
        # Real two-column layout: header across the top, then left sidebar and right main column.
        left, right = TWO_COLUMN[name]
        head = text.split("\n\n")[:2]
        pdf.set_font("dv", "", 8)
        pdf.multi_cell(0, 5, head[0])
        pdf.set_font("dv", "B", 16)
        for ln in head[1].splitlines():
            pdf.cell(0, 8, ln, new_x="LMARGIN", new_y="NEXT")
        y0 = pdf.get_y() + 4
        for col_x, lines, w in ((10, left, 60), (80, right, 120)):
            y = y0
            for ln in lines:
                bold = ln.isupper() and ln.strip() != ""
                pdf.set_font("dv", "B" if bold else "", 10)
                pdf.set_xy(col_x, y)
                pdf.cell(w, 5, ln)
                y += 5
        pdf.output(str(path))
        return
    for ln in text.splitlines():
        s = ln.rstrip()
        bold = bool(s) and (s.isupper() or s in {"Clinical Experience", "Skills", "Education",
                                                    "Licenses & Certifications", "Work experience",
                                                    "Education and training", "Digital skills",
                                                    "Personal information"})
        pdf.set_font("dv", "B" if bold else "", 12 if bold else 10)
        if not s:
            pdf.ln(3)
        else:
            pdf.multi_cell(0, 5, s, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(path))


def write_docx(text: str, path: Path) -> None:
    import docx

    d = docx.Document()
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.isupper() or s in {"Professional Experience", "Core Competencies", "Education", "Profile"}:
            d.add_heading(s, level=2)
        elif s.startswith(("•", "*", "-")):
            d.add_paragraph(s.lstrip("•*- ").strip(), style="List Bullet")
        else:
            d.add_paragraph(s)
    d.save(str(path))


def write_docx_table(text: str, rows: list[tuple[str, str, str]], path: Path) -> None:
    """Experience lines 'dates | role | company' become one 3-column Word table (common template style)."""
    import docx

    d = docx.Document()
    table = None
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        hit = next((r for r in rows if s == " | ".join(r)), None)
        if hit:
            if table is None:
                table = d.add_table(rows=0, cols=3)
            cells = table.add_row().cells
            for c, v in zip(cells, hit):
                c.text = v
            continue
        table = None if not s.startswith("-") else table
        if s in {"Summary", "Experience", "Skills", "Education"}:
            d.add_heading(s, level=2)
        else:
            d.add_paragraph(s.lstrip("- ").strip() if s.startswith("-") else s)
    d.save(str(path))


def main() -> None:
    RES.mkdir(exist_ok=True)
    GOLD_DIR.mkdir(exist_ok=True)
    for name, text in RESUMES.items():
        assert BANNER in text, name
        (RES / f"{name}.txt").write_text(text, encoding="utf-8")
        g = {"id": name, "fictional": True, **GOLD[name]}
        (GOLD_DIR / f"{name}.json").write_text(json.dumps(g, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for fmt in FORMATS.get(name, []):
            if fmt == "docx_table":
                write_docx_table(text, H.R09_TABLE, RES / f"{name}.docx")
                continue
            p = RES / f"{name}.{fmt}"
            write_pdf(name, text, p) if fmt == "pdf" else write_docx(text, p)
    print(f"wrote {len(RESUMES)} resumes -> {RES}")


if __name__ == "__main__":
    main()
