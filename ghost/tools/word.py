"""Word layout and independent DOCX readback."""

from io import BytesIO

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Cm, Pt, RGBColor

from ghost.tools.documents import DocumentRequest

HEADER = "GHOST     /     REPORT"
FOOTER = "GHOST     •     Page "


def render(data: DocumentRequest) -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.2)
    section.top_margin = section.bottom_margin = Cm(2.4)
    section.header.paragraphs[0].text = HEADER
    footer = section.footer.paragraphs[0]
    footer.text = FOOTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    for name, size, color in [
        ("Normal", 11, "21374A"), ("Title", 30, "143452"),
        ("Heading 1", 17, "006C72"), ("Heading 2", 13, "143452"),
        ("Subtitle", 14, "47647B"), ("Header", 9, "006C72"), ("Footer", 9, "47647B"),
    ]:
        font = doc.styles[name].font
        font.name, font.size, font.color.rgb = "Calibri", Pt(size), RGBColor.from_string(color)
    for kind, value in data.blocks():
        if kind == "Table":
            table = doc.add_table(rows=0, cols=len(value[0]))
            table.style = "Light Shading Accent 1"
            for index, row in enumerate(value):
                tr = table.add_row()
                if not index:
                    tr._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
                for cell, text in zip(tr.cells, row):
                    cell.text = text
            doc.add_paragraph()
        elif kind == "Break":
            doc.add_page_break()
        elif kind == "Link":
            label, url = value
            p = doc.add_paragraph()
            link = OxmlElement("w:hyperlink")
            link.set(qn("r:id"), p.part.relate_to(url, RT.HYPERLINK, is_external=True))
            run = p.add_run(label)
            run.font.color.rgb = RGBColor.from_string("006C90")
            run.underline = True
            link.append(run._r)
            p._p.append(link)
        else:
            doc.add_paragraph(value, style="List Continue" if kind == "Number" else kind)
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def verify(data: DocumentRequest, payload: bytes) -> None:
    doc = Document(BytesIO(payload))
    expected, grids, links = [], [], []
    breaks = 0
    for kind, value in data.blocks():
        if kind == "Table":
            grids.append(value)
        elif kind == "Break":
            breaks += 1
        elif kind == "Link":
            links.append(value)
        else:
            expected.append(("List Continue" if kind == "Number" else kind, value))
    paragraphs = [(p.style.name, p.text) for p in doc.paragraphs if p.text and not p.hyperlinks]
    actual = [[list(c.text for c in r.cells) for r in t.rows] for t in doc.tables]
    targets = [(h.text, h.url) for p in doc.paragraphs for h in p.hyperlinks]
    section = doc.sections[0]
    if (expected != paragraphs or grids != actual or links != targets
            or len(doc.element.xpath('.//w:br[@w:type="page"]')) != breaks
            or section.header.paragraphs[0].text != HEADER
            or not section.footer.paragraphs[0].text.startswith(FOOTER)):
        raise ValueError("DOCX verification failed.")
