"""
Wolfex Assistant - File Creation Toolkit
Gives Wolfex the ability to actually create real files: text/code, Word docs,
PowerPoint presentations, and Excel spreadsheets. All files are saved to a
'wolfex_files' folder inside your Wolfex directory, easy to find and open.
"""

import os
import re
from datetime import datetime

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "wolfex_files")
os.makedirs(OUTPUT_DIR, exist_ok=True)


def _safe_filename(name: str, extension: str) -> str:
    """Cleans a filename and ensures it has the right extension, avoiding overwrites."""
    name = re.sub(r'[^\w\-. ]', '', name).strip().replace(' ', '_')
    if not name:
        name = f"wolfex_file_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    if not name.lower().endswith(extension.lower()):
        name += extension

    path = os.path.join(OUTPUT_DIR, name)
    base, ext = os.path.splitext(path)
    counter = 1
    while os.path.exists(path):
        path = f"{base}_{counter}{ext}"
        counter += 1
    return path


def create_text_file(filename: str, content: str, extension: str = ".txt") -> str:
    """Creates a plain text or code file (.txt, .py, .js, .md, .html, etc). Returns the saved path."""
    path = _safe_filename(filename, extension)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def create_word_doc(filename: str, content: str, title: str = None) -> str:
    """Creates a .docx file. content can include newlines for paragraphs."""
    from docx import Document
    doc = Document()
    if title:
        doc.add_heading(title, level=1)
    for paragraph in content.split("\n"):
        if paragraph.strip():
            doc.add_paragraph(paragraph.strip())
    path = _safe_filename(filename, ".docx")
    doc.save(path)
    return path


def create_powerpoint(filename: str, title: str, slides: list) -> str:
    """
    Creates a .pptx file.
    slides: list of dicts like {"heading": "...", "bullets": ["...", "..."]}
    """
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()

    title_slide = prs.slides.add_slide(prs.slide_layouts[0])
    title_slide.shapes.title.text = title
    if slides:
        title_slide.placeholders[1].text = slides[0].get("subtitle", "")

    bullet_layout = prs.slide_layouts[1]
    for slide_data in slides:
        slide = prs.slides.add_slide(bullet_layout)
        slide.shapes.title.text = slide_data.get("heading", "")
        body = slide.placeholders[1].text_frame
        bullets = slide_data.get("bullets", [])
        for i, bullet in enumerate(bullets):
            if i == 0:
                body.text = bullet
            else:
                p = body.add_paragraph()
                p.text = bullet

    path = _safe_filename(filename, ".pptx")
    prs.save(path)
    return path


def create_excel(filename: str, headers: list, rows: list) -> str:
    """Creates a .xlsx file. headers: list of column names. rows: list of lists (row values)."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    path = _safe_filename(filename, ".xlsx")
    wb.save(path)
    return path


def list_created_files() -> list:
    """Returns all files Wolfex has created so far, most recent first."""
    files = [f for f in os.listdir(OUTPUT_DIR) if os.path.isfile(os.path.join(OUTPUT_DIR, f))]
    files.sort(key=lambda f: os.path.getmtime(os.path.join(OUTPUT_DIR, f)), reverse=True)
    return files
