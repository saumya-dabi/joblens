"""Write the two P3 hold-out resumes (r11, r12) and their gold labels. Idempotent.

Both resumes are FICTIONAL. They were written, with their gold labels, before the production rules parser
(joblens/profile/rules.py) was ported from the spike, and they were not used to tune it before the first run that
REPORT.md records as "frozen".

- r11: a German CV (Lebenslauf) for a finance team lead in Hamburg, as DOCX: German section headers and titles
  (compound nouns), "seit 04/2021", vocational training listed under education.
- r12: an unusual layout, as PDF: a timeline with dates in a left column and arrows ("2021/06 -> now"),
  letter-spaced section headers, a career break that must not count as experience, a contract role, two titles on
  one line, and "▪"-separated skills.

The other ten resumes (r01..r10) and their gold labels are copied unchanged from spikes/003-resume-parsing/.

Run: .venv/bin/python evals/profile/make_holdouts.py
"""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "resumes"
GOLD_DIR = HERE / "gold"
FONT = "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"
BANNER = "FICTIONAL — synthetic test resume (JobLens P3 hold-out). Not a real person."

R11 = f"""{BANNER}

LEBENSLAUF

Katrin Beispiel
Teamleiterin Finanzbuchhaltung
Hamburg, Deutschland · katrin.beispiel@example.com · xing.com/profile/Katrin_Beispiel_Example

PROFIL
Bilanzbuchhalterin (IHK) mit über zehn Jahren Erfahrung in Abschlüssen nach HGB und IFRS für Logistik- und Handelsunternehmen.

BERUFSERFAHRUNG
seit 04/2021 | Teamleiterin Finanzbuchhaltung | Beispiel Logistik GmbH, Hamburg
• Führung eines Teams von 6 Mitarbeitenden; Monats- und Jahresabschluss nach HGB und IFRS
• Einführung von SAP S/4HANA FI; Automatisierung des Rechnungseingangs
10/2016 – 03/2021 | Bilanzbuchhalterin | Musterhandel AG, Bremen
• Umsatzsteuervoranmeldungen, Anlagenbuchhaltung, Intercompany-Abstimmung
• Reporting mit Excel (SVERWEIS, Pivot) und DATEV
08/2013 – 09/2016 | Finanzbuchhalterin | Fiktiv Spedition GmbH & Co. KG, Hamburg
• Kreditoren- und Debitorenbuchhaltung, Zahlungsverkehr, Mahnwesen

AUSBILDUNG
2014 – 2016 | Weiterbildung zur Bilanzbuchhalterin (IHK) | Handelskammer Hamburg
2010 – 2013 | Ausbildung zur Industriekauffrau | Beispiel Werke GmbH, Lübeck

KENNTNISSE
HGB, IFRS, SAP FI, SAP S/4HANA, DATEV, Excel, Monatsabschluss, Jahresabschluss, Umsatzsteuer, Anlagenbuchhaltung, Kreditorenbuchhaltung, Debitorenbuchhaltung, Konzernabschluss

SPRACHEN
Deutsch (Muttersprache), Englisch (verhandlungssicher)
"""

GOLD_R11 = {
    "split": "p3_holdout",
    "titles": ["Teamleiterin Finanzbuchhaltung", "Bilanzbuchhalterin", "Finanzbuchhalterin"],
    # Apr2021-Oct2026 67m + Oct2016-Mar2021 54m + Aug2013-Sep2016 38m = 159m (training under AUSBILDUNG excluded)
    "total_years_experience": 13.2,
    "seniority": "lead",
    "skills": [
        "HGB",
        "IFRS",
        "SAP FI",
        "SAP S/4HANA",
        "DATEV",
        "Excel",
        "Monatsabschluss",
        "Jahresabschluss",
        "Umsatzsteuer",
        "Anlagenbuchhaltung",
        "Kreditorenbuchhaltung",
        "Debitorenbuchhaltung",
        "Konzernabschluss",
        "Zahlungsverkehr",
        "Mahnwesen",
    ],
    "industries": ["Logistics", "Accounting"],
    "education": [
        {"degree": "Bilanzbuchhalterin (IHK)", "institution": "Handelskammer Hamburg"},
        {"degree": "Industriekauffrau", "institution": "Beispiel Werke GmbH"},
    ],
    "locations": ["Hamburg, Germany", "Bremen, Germany"],
    "links": ["xing.com/profile/Katrin_Beispiel_Example"],
    "email": "katrin.beispiel@example.com",
    "language": "de",
}

R12 = f"""{BANNER}

J O R D A N   S A M P L E
Construction Project Manager · PE (Civil)
Denver, CO · jordan.sample@example.com · linkedin.com/in/jordan-sample-example

▌ W O R K
2021/06 → now    Construction Project Manager (contract)
    Example Builders LLC · Denver, CO
    ▸ Delivered a $40M mixed-use build on schedule; owned the budget, RFIs, submittals and change orders.
    ▸ Scheduling in Primavera P6; daily coordination with subcontractors; OSHA 30 site safety.
2020/03 → 2021/05    Career break — family caregiving
2014/09 → 2020/02    Site Engineer, then Project Engineer
    Fictional Infrastructure Group · Boulder, CO
    ▸ Bridge and roadway projects up to $25M; quantity takeoffs, cost estimating, AutoCAD Civil 3D.
    ▸ Quality control inspections; concrete and asphalt testing; stormwater (SWPPP) compliance.
2013/05 → 2013/08    Engineering Intern · Example County Public Works

▌ T O O L K I T
Primavera P6 ▪ Procore ▪ AutoCAD Civil 3D ▪ Bluebeam ▪ MS Project ▪ Cost Estimating ▪ Quantity Takeoff ▪ Contract Administration ▪ OSHA 30 ▪ Scheduling

▌ S C H O O L
B.S. Civil Engineering — Example State University, 2014
"""

GOLD_R12 = {
    "split": "p3_holdout",
    "titles": ["Construction Project Manager", "Project Engineer", "Site Engineer", "Engineering Intern"],
    # Jun2021-Oct2026 65m + Sep2014-Feb2020 66m + May-Aug2013 4m = 135m; the career break is not experience
    "total_years_experience": 11.2,
    "seniority": "senior",
    "skills": [
        "Primavera P6",
        "Procore",
        "AutoCAD Civil 3D",
        "Bluebeam",
        "MS Project",
        "Cost Estimating",
        "Quantity Takeoff",
        "Contract Administration",
        "OSHA 30",
        "Scheduling",
        "Change Orders",
        "Submittals",
        "Quality Control",
        "SWPPP",
    ],
    "industries": ["Construction"],
    "education": [{"degree": "B.S. Civil Engineering", "institution": "Example State University"}],
    "locations": ["Denver, CO, USA", "Boulder, CO, USA"],
    "links": ["linkedin.com/in/jordan-sample-example"],
    "email": "jordan.sample@example.com",
}


def write_docx(text: str, path: Path) -> None:
    """German CV as a Word document: headings for upper-case lines, the experience rows as a 3-column table."""
    import docx

    d = docx.Document()
    table = None
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.count(" | ") == 2:
            if table is None:
                table = d.add_table(rows=0, cols=3)
            for cell, value in zip(table.add_row().cells, s.split(" | "), strict=True):
                cell.text = value
            continue
        if not s.startswith("•"):
            table = None
        if s.isupper() and len(s) < 30:
            d.add_heading(s.title(), level=2)
        elif s.startswith("•"):
            d.add_paragraph(s.lstrip("• ").strip(), style="List Bullet")
        else:
            d.add_paragraph(s)
    d.save(str(path))


def write_timeline_pdf(text: str, path: Path) -> None:
    """Timeline layout: dates in a narrow left column, content in a right column, letter-spaced headings."""
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_font("dv", "", FONT)
    pdf.add_font("dv", "B", FONT_B)
    pdf.set_auto_page_break(True, margin=12)
    pdf.add_page()
    for ln in text.splitlines():
        s = ln.rstrip()
        if not s:
            pdf.ln(3)
            continue
        m = re.match(r"^(\d{4}/\d{2} → \S+)\s{3,}(.*)$", s)
        if m:
            y = pdf.get_y()
            pdf.set_font("dv", "", 9)
            pdf.set_xy(10, y)
            pdf.cell(38, 5, m.group(1))
            pdf.set_font("dv", "B", 10)
            pdf.set_xy(50, y)
            pdf.multi_cell(150, 5, m.group(2), new_x="LMARGIN", new_y="NEXT")
        elif s.startswith("    "):
            pdf.set_font("dv", "", 10)
            pdf.set_x(50)
            pdf.multi_cell(150, 5, s.strip(), new_x="LMARGIN", new_y="NEXT")
        else:
            bold = s.startswith("▌") or s.startswith("J O R")
            pdf.set_font("dv", "B" if bold else "", 13 if bold else 10)
            pdf.multi_cell(0, 6 if bold else 5, s, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(path))


def main() -> None:
    RES.mkdir(exist_ok=True)
    GOLD_DIR.mkdir(exist_ok=True)
    for rid, text, gold, writer, ext in (
        ("r11_finance_teamlead_de", R11, GOLD_R11, write_docx, "docx"),
        ("r12_construction_pm_timeline", R12, GOLD_R12, write_timeline_pdf, "pdf"),
    ):
        assert BANNER in text
        (RES / f"{rid}.txt").write_text(text, encoding="utf-8")
        writer(text, RES / f"{rid}.{ext}")
        g = {"id": rid, "fictional": True, **gold}
        (GOLD_DIR / f"{rid}.json").write_text(
            json.dumps(g, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(f"wrote r11, r12 -> {RES}")


if __name__ == "__main__":
    main()
