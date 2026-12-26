"""Builders for small real documents used in tests."""
import io
import zipfile

LOREM = (
    "Photosynthesis is the process by which green plants convert light energy into chemical energy. "
    "Chlorophyll absorbs sunlight in the chloroplasts. The light reactions produce ATP and NADPH. "
    "The Calvin cycle uses these molecules to fix carbon dioxide into glucose. "
)


def make_docx(text: str = LOREM * 3) -> bytes:
    import docx

    d = docx.Document()
    d.add_heading("Biology Notes", 1)
    for para in text.split(". "):
        d.add_paragraph(para)
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text = "Term"
    t.rows[0].cells[1].text = "Stroma"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_pptx(text: str = LOREM) -> bytes:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Cell Biology"
    slide.placeholders[1].text = text
    slide.notes_slide.notes_text_frame.text = "Speaker note: mitochondria are the powerhouse."
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def make_pdf(text: str = LOREM * 2, pages: int = 1) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for p in range(pages):
        y = 800
        for line in [text[i : i + 90] for i in range(0, len(text), 90)]:
            c.drawString(40, y, line)
            y -= 14
        c.showPage()
    c.save()
    return buf.getvalue()


def make_png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(buf, "PNG")
    return buf.getvalue()


def make_zip_bomb_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<x/>")
        z.writestr("big.bin", b"\x00" * 250_000_000)
    return buf.getvalue()
