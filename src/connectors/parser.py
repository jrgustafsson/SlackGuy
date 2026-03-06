"""Parse document bytes into plain text based on file type."""

import io
import logging

logger = logging.getLogger(__name__)


def parse_document(content: bytes, extension: str) -> str:
    """Extract text from a document based on its file extension."""
    ext = extension.lower()
    try:
        if ext in (".txt", ".md", ".csv", ".log", ".json"):
            text = content.decode("utf-8", errors="replace")
        elif ext == ".docx":
            text = _parse_docx(content)
        elif ext == ".pdf":
            text = _parse_pdf(content)
        elif ext == ".xlsx":
            text = _parse_xlsx(content)
        elif ext == ".pptx":
            text = _parse_pptx(content)
        else:
            logger.warning("Unsupported file extension: %s — attempting plain text", ext)
            text = content.decode("utf-8", errors="replace")
        logger.info(
            "Parsed %s document: %d bytes -> %d chars of text",
            ext, len(content), len(text),
        )
        return text
    except Exception:
        logger.exception("Failed to parse document with extension %s (%d bytes)", ext, len(content))
        return ""


def _parse_docx(content: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(content))
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]

    # Also extract text from tables
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                paragraphs.append(" | ".join(cells))

    return "\n\n".join(paragraphs)


def _parse_pdf(content: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    pages = []
    for page in reader.pages:
        text = page.extract_text()
        if text and text.strip():
            pages.append(text.strip())
    return "\n\n".join(pages)


def _parse_xlsx(content: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    sections = []
    for sheet in wb.worksheets:
        rows = []
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c) for c in row if c is not None]
            if cells:
                rows.append(" | ".join(cells))
        if rows:
            sections.append(f"Sheet: {sheet.title}\n" + "\n".join(rows))
    wb.close()
    return "\n\n".join(sections)


def _parse_pptx(content: bytes) -> str:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(content))
    slides = []
    for i, slide in enumerate(prs.slides, 1):
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    text = paragraph.text.strip()
                    if text:
                        texts.append(text)
        if texts:
            slides.append(f"Slide {i}:\n" + "\n".join(texts))
    return "\n\n".join(slides)
