"""Bounded PDF layout with literal text and independent pypdf readback."""

from io import BytesIO
from xml.sax.saxutils import escape, quoteattr

from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer

from ghost.tools.documents import DocumentRequest

NAVY, TEAL, INK = "#143452", "#006C72", "#21374A"
HEADER = "GHOST    /    REPORT"


def _frame(canvas, doc):
    if doc.page > 100:
        raise ValueError("Page limit exceeded.")
    width, height = A4
    canvas.setFont("Helvetica-Bold", 9)
    canvas.setFillColor(HexColor(TEAL))
    canvas.drawString(54, height-43, HEADER)
    canvas.drawRightString(width-54, 35, f"Page {doc.page}")
    canvas.setStrokeColor(HexColor("#ACD2D5"))
    for y in (height-54, 53):
        canvas.line(54, y, width-54, y)


def _style(size=11, color=INK, bold=False, **options):
    return ParagraphStyle("report", fontName="Helvetica-Bold" if bold else "Helvetica",
                          fontSize=size, leading=size*1.35, textColor=HexColor(color),
                          **options)


def render(data: DocumentRequest) -> bytes:
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, title=data.content.title,
                            leftMargin=48, rightMargin=48, topMargin=67, bottomMargin=65)
    styles = {
        "Title": _style(27, NAVY, True, spaceAfter=8),
        "Subtitle": _style(14, TEAL, spaceAfter=15),
        "Heading 1": _style(16, TEAL, True, spaceBefore=12, spaceAfter=7, keepWithNext=True),
        "Heading 2": _style(12, NAVY, True, spaceAfter=6, keepWithNext=True),
        "Normal": _style(spaceAfter=8),
        "List Bullet": _style(leftIndent=17, bulletIndent=3, spaceAfter=5),
        "Number": _style(leftIndent=12, spaceAfter=5),
    }
    story = []
    for kind, value in data.blocks():
        if kind == "Break":
            story.append(PageBreak())
        elif kind == "Table":
            head, body = _style(9, "#FFFFFF", True), _style(9)
            rows = [[Paragraph(escape(text), body if i else head) for text in row]
                    for i, row in enumerate(value)]
            story.append(LongTable(rows, repeatRows=1, splitInRow=1,
                                   colWidths=[(doc.width-12)/len(rows[0])] * len(rows[0]),
                                   style=[
                ("BACKGROUND", (0, 0), (-1, 0), HexColor(NAVY)),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [HexColor("#EAF4F5"), HexColor("#FFFFFF")]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]))
            story.append(Spacer(1, 9))
        elif kind == "Link":
            label, url = value
            story.append(Paragraph(f'<link href={quoteattr(url)}><u>{escape(label)}</u></link>',
                                   _style(10, TEAL, spaceAfter=7)))
        else:
            story.append(Paragraph(escape(value), styles[kind],
                                   bulletText="•" if kind == "List Bullet" else None))
    doc.build(story, onFirstPage=_frame, onLaterPages=_frame)
    return buffer.getvalue()


def compact(text: str) -> str:
    return "".join(text.split())


def verify(data: DocumentRequest, payload: bytes) -> int:
    reader = PdfReader(BytesIO(payload), strict=True)
    count = len(reader.pages)
    if not 1 <= count <= 100:
        raise ValueError("Invalid PDF page count.")
    text, links = [], set()
    for i, page in enumerate(reader.pages, 1):
        content = page.extract_text()
        lines = content.splitlines()
        if len(lines) < 3 or lines[0] != HEADER or lines[1] != f"Page {i}":
            raise ValueError("Missing PDF header, footer or body.")
        text.append("\n".join(lines[2:]))
        for ref in page.get("/Annots", []):
            action = ref.get_object()["/A"]
            if action["/S"] != "/URI":
                raise ValueError("Unexpected PDF action.")
            links.add(str(action["/URI"]))
    expected, targets = [], set()
    for kind, value in data.blocks():
        if kind == "Table":
            expected.extend(v for row in value for v in row)
        elif kind == "Link":
            expected.append(value[0])
            targets.add(value[1])
        elif kind != "Break":
            expected.append(value)
    actual = compact("".join(text))
    start = 0
    for value in expected:
        token = compact(value)
        pos = actual.find(token, start)
        if pos < 0:
            raise ValueError("PDF content mismatch.")
        start = pos + len(token)
    if links != targets:
        raise ValueError("PDF citation mismatch.")
    return count
