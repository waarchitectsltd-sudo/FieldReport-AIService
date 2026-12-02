"""
Report builder: reviewed walk -> branded PDF, in pure Python (ReportLab).

No system libraries, no GTK — runs on Windows and any host with just `pip install reportlab`.
The public surface is unchanged: build_pdf(req) -> bytes, so nothing else in the service
touches this swap.

Layout matches the proven design: masthead, project facts, conditions & attendance,
severity-flagged observation cards, and recommendations.
"""

from __future__ import annotations

import base64
import binascii
import io

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle,
    KeepTogether, HRFlowable, Image,
)
from reportlab.lib.utils import ImageReader

from .report_schemas import ReportRequest

INK = colors.HexColor("#1d1d1f")
INK2 = colors.HexColor("#5c6360")
INK3 = colors.HexColor("#8a8a8a")
LINE = colors.HexColor("#d8d8d4")
PANEL = colors.HexColor("#f6f6f4")

SEV = {
    "Urgent": colors.HexColor("#c0392b"),
    "High": colors.HexColor("#b06a00"),
    "Normal": colors.HexColor("#2f6ab0"),
    "Informational": colors.HexColor("#8a8a8a"),
}
SEV_SOFT = {
    "Urgent": colors.HexColor("#fbe9e7"),
    "High": colors.HexColor("#fbf0dc"),
    "Normal": colors.HexColor("#e7f0fa"),
    "Informational": colors.HexColor("#efefed"),
}


def _styles():
    ss = getSampleStyleSheet()
    s = {}
    s["firm"] = ParagraphStyle("firm", fontName="Helvetica-Bold", fontSize=16, textColor=INK, leading=18)
    s["firmsub"] = ParagraphStyle("firmsub", fontName="Helvetica", fontSize=7, textColor=INK3, leading=9, spaceBefore=2)
    s["doctitle"] = ParagraphStyle("doctitle", fontName="Helvetica-Bold", fontSize=12, textColor=INK, alignment=TA_RIGHT, leading=14)
    s["docn"] = ParagraphStyle("docn", fontName="Helvetica", fontSize=8, textColor=INK3, alignment=TA_RIGHT, leading=10)
    s["summary"] = ParagraphStyle("summary", fontName="Helvetica", fontSize=8, textColor=INK3, alignment=TA_RIGHT, leading=10, spaceBefore=4)
    s["h2"] = ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=8.5, textColor=INK, leading=11,
                             spaceBefore=16, spaceAfter=6, tracking=1)
    s["factk"] = ParagraphStyle("factk", fontName="Helvetica", fontSize=6.5, textColor=INK3, leading=9)
    s["factv"] = ParagraphStyle("factv", fontName="Helvetica", fontSize=9.5, textColor=INK, leading=12)
    s["meta"] = ParagraphStyle("meta", fontName="Helvetica", fontSize=9, textColor=INK, leading=13)
    s["metalbl"] = ParagraphStyle("metalbl", fontName="Helvetica", fontSize=9, textColor=INK3, leading=13)
    s["prose"] = ParagraphStyle("prose", fontName="Helvetica", fontSize=9.5, textColor=INK, leading=14, spaceAfter=2)
    s["muted"] = ParagraphStyle("muted", fontName="Helvetica", fontSize=9, textColor=INK3, leading=12)
    s["loc"] = ParagraphStyle("loc", fontName="Helvetica-Bold", fontSize=10, textColor=INK, leading=12)
    s["desc"] = ParagraphStyle("desc", fontName="Helvetica", fontSize=9, textColor=INK, leading=12.5)
    s["action"] = ParagraphStyle("action", fontName="Helvetica", fontSize=8.5, textColor=INK2, leading=11, spaceBefore=4)
    s["footer"] = ParagraphStyle("footer", fontName="Helvetica", fontSize=7.5, textColor=INK3, leading=11)
    s["sig"] = ParagraphStyle("sig", fontName="Helvetica", fontSize=7.5, textColor=INK3, leading=10)
    s["badge"] = ParagraphStyle("badge", fontName="Helvetica-Bold", fontSize=6.8, leading=8)
    return s


def _esc(x) -> str:
    return ("" if x is None else str(x)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _badge(text, fg, bg, S):
    """A small colored pill, rendered as a one-cell table so it hugs its text."""
    p = Paragraph(f'<font color="#{fg.hexval()[2:]}">{_esc(text).upper()}</font>', S["badge"])
    t = Table([[p]], colWidths=[None])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("ROUNDEDCORNERS", [4, 4, 4, 4]),
    ]))
    return t


def _decode_photo(data_url):
    """Turn a 'data:image/...;base64,xxxx' string into (BytesIO, width, height), or None if bad."""
    try:
        s = data_url.split(",", 1)[1] if "," in data_url else data_url
        raw = base64.b64decode(s, validate=False)
        buf = io.BytesIO(raw)
        iw, ih = ImageReader(buf).getSize()
        buf.seek(0)
        if iw > 0 and ih > 0:
            return buf, iw, ih
    except Exception:
        pass
    return None


def _sized_image(decoded, box_w, box_h):
    """Make a ReportLab Image from a decoded (buf, iw, ih), fitted inside box_w x box_h."""
    buf, iw, ih = decoded
    w = box_w
    h = w * ih / iw
    if h > box_h:
        h = box_h
        w = h * iw / ih
    img = Image(buf, width=w, height=h)
    img.hAlign = "LEFT"
    return img


def _issue_flowable(it, S, content_width):
    sev = it.severity if it.severity in SEV else "Normal"
    pad = 11  # card inner padding, both sides
    inner_w = content_width - 2 * pad

    # decode photos once; first one goes in the right column, the rest below the text
    decoded = [d for d in (_decode_photo(p) for p in (getattr(it, "photos", None) or [])[:3]) if d is not None]
    has_photo = len(decoded) > 0

    PHOTO_COL = 46 * mm          # width of the right photo column
    GUTTER = 8
    text_w = (inner_w - PHOTO_COL - GUTTER) if has_photo else inner_w

    # --- text content (right side, or full width when no photo) ---
    inner = []
    if it.location:
        inner.append(Paragraph(_esc(it.location), S["loc"]))
        inner.append(Spacer(1, 3))

    specs = [(it.category, colors.HexColor("#3a3a3a"), colors.HexColor("#ecece8")),
             (sev, SEV[sev], SEV_SOFT[sev])]
    if it.compliant is not None:
        specs.append(("Compliant" if it.compliant else "Non-compliant",
                      colors.HexColor("#2f8a4e") if it.compliant else colors.HexColor("#c0392b"),
                      colors.HexColor("#e5f3e9") if it.compliant else colors.HexColor("#fbe9e7")))
    badges, widths = [], []
    for text, fg, bg in specs:
        badges.append(_badge(text, fg, bg, S))
        widths.append(len(text) * 5.6 + 18)
    badges.append(""); widths.append(None)
    brow = Table([badges], colWidths=widths, hAlign="LEFT")
    brow.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                              ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                              ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    inner.append(brow)
    inner.append(Spacer(1, 6))
    inner.append(Paragraph(_esc(it.description), S["desc"]))
    if it.action:
        inner.append(Paragraph(f'<font color="#8a8a8a">Action:</font> {_esc(it.action)}', S["action"]))

    # extra photos (2nd, 3rd) go in a small row under the description text
    extra = decoded[1:]
    if extra:
        gap = 6
        cell_w = min(30 * mm, (text_w - gap * (len(extra) - 1)) / len(extra))
        thumbs = [_sized_image(d, cell_w, 24 * mm) for d in extra]
        trow = Table([thumbs], colWidths=[cell_w + gap] * len(thumbs), hAlign="LEFT")
        trow.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), gap),
                                  ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                                  ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        inner.append(Spacer(1, 8))
        inner.append(trow)

    # --- assemble: text column + photo column on the far right, or just text ---
    if has_photo:
        right = _sized_image(decoded[0], PHOTO_COL, 46 * mm)
        right.hAlign = "RIGHT"
        body = Table([[inner, right]], colWidths=[text_w + GUTTER, PHOTO_COL])
        body.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (0, 0), GUTTER),
            ("LEFTPADDING", (1, 0), (1, 0), 0), ("RIGHTPADDING", (1, 0), (1, 0), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        content = [body]
    else:
        content = inner

    # wrap in a bordered card with a colored left stripe
    card = Table([[content]], colWidths=[content_width])
    card.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("LINEBEFORE", (0, 0), (0, -1), 3, SEV[sev]),
        ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad),
        ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
    ]))
    return KeepTogether([card, Spacer(1, 8)])


def _build_story(req: ReportRequest, S, content_width):
    h = req.header
    story = []

    # masthead: firm (left) + title/summary (right)
    urgent = sum(1 for it in req.issues if it.severity == "Urgent")
    summary = f"{len(req.issues)} issue{'s' if len(req.issues) != 1 else ''} recorded"
    if urgent:
        summary += f", {urgent} urgent"
    left = [Paragraph(_esc(h.firm), S["firm"]), Paragraph("ARCHITECTURE", S["firmsub"])]
    right = [Paragraph("Field Review Report", S["doctitle"]),
             Paragraph(_esc(h.visit_type), S["docn"]),
             Paragraph(_esc(summary), S["summary"])]
    mast = Table([[left, right]], colWidths=[content_width * 0.5, content_width * 0.5])
    mast.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(mast)
    story.append(Spacer(1, 8))
    story.append(HRFlowable(width="100%", thickness=2, color=INK, spaceAfter=0))

    # facts grid (3 columns x 2 rows)
    facts = [("Project", h.project_name), ("Project No.", h.project_number), ("Visit Date", h.visit_date),
             ("Location", h.location), ("Client", h.client), ("Reviewed By", h.report_author)]
    cells = []
    for k, v in facts:
        cells.append([Paragraph(_esc(k).upper(), S["factk"]), Paragraph(_esc(v) or "—", S["factv"])])
    rows = [[_fact_cell(cells[0]), _fact_cell(cells[1]), _fact_cell(cells[2])],
            [_fact_cell(cells[3]), _fact_cell(cells[4]), _fact_cell(cells[5])]]
    cw = content_width / 3.0
    ft = Table(rows, colWidths=[cw, cw, cw])
    ft.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PANEL),
        ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, 0), 12), ("TOPPADDING", (0, 1), (-1, 1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6), ("BOTTOMPADDING", (0, 1), (-1, 1), 12),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(Spacer(1, 14))
    story.append(ft)

    # conditions & attendance
    story.append(Paragraph("CONDITIONS &amp; ATTENDANCE", S["h2"]))
    story.append(_meta_line("Weather", h.weather or "—", S, content_width))
    story.append(_meta_line("Site Conditions", h.site_conditions or "—", S, content_width))
    story.append(Paragraph('<font color="#8a8a8a">Present on Site</font>', S["meta"]))
    if h.personnel:
        for p in h.personnel:
            story.append(Paragraph("•&nbsp;&nbsp;" + _esc(p), S["meta"]))
    else:
        story.append(Paragraph("Not recorded.", S["muted"]))

    # narrative
    if req.narrative.strip():
        story.append(Paragraph("OBSERVATIONS &amp; NOTES", S["h2"]))
        story.append(Paragraph(_esc(req.narrative), S["prose"]))

    # observations
    story.append(Paragraph("OBSERVATIONS", S["h2"]))
    if req.issues:
        for it in req.issues:
            story.append(_issue_flowable(it, S, content_width))
    else:
        story.append(Paragraph("No issues recorded.", S["muted"]))

    # recommendations
    if req.recommendations.strip():
        story.append(Paragraph("RECOMMENDATIONS", S["h2"]))
        story.append(Paragraph(_esc(req.recommendations), S["prose"]))

    # signature + footer
    story.append(Spacer(1, 20))
    sigtab = Table([[""]], colWidths=[content_width * 0.4])
    sigtab.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.75, INK)]))
    story.append(sigtab)
    story.append(Paragraph(f"{_esc(h.report_author)}, {_esc(h.firm)}", S["sig"]))
    story.append(Spacer(1, 16))
    story.append(HRFlowable(width="100%", thickness=0.5, color=LINE, spaceAfter=8))
    story.append(Paragraph(
        "This report reflects observations made during a periodic site review and does not constitute "
        "exhaustive or continuous inspection. Observations are limited to work visible and accessible at the "
        "time of the visit. Generated from field notes and reviewed by the architect prior to issue.",
        S["footer"]))
    return story


def _fact_cell(pair):
    t = Table([[pair[0]], [pair[1]]], colWidths=[None])
    t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (0, 0), 1),
                           ("BOTTOMPADDING", (0, 1), (0, 1), 0)]))
    return t


def _meta_line(label, value, S, content_width):
    t = Table([[Paragraph(_esc(label), S["metalbl"]), Paragraph(_esc(value), S["meta"])]],
              colWidths=[34 * mm, content_width - 34 * mm])
    t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def _footer(canvas, doc, firm, project):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(INK3)
    text = f"{firm}  ·  {project}  ·  Page {doc.page}"
    canvas.drawCentredString(letter[0] / 2.0, 12 * mm, text)
    canvas.restoreState()


def build_pdf(req: ReportRequest) -> bytes:
    """Render the reviewed walk to PDF bytes. Pure Python; no system libraries."""
    buf = io.BytesIO()
    margin_x, margin_top, margin_bottom = 16 * mm, 18 * mm, 20 * mm
    content_width = letter[0] - 2 * margin_x

    doc = BaseDocTemplate(
        buf, pagesize=letter,
        leftMargin=margin_x, rightMargin=margin_x, topMargin=margin_top, bottomMargin=margin_bottom,
        title=f"Field Review Report — {req.header.project_name}",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, content_width,
                  letter[1] - margin_top - margin_bottom, id="main", showBoundary=0)
    firm, project = req.header.firm, req.header.project_name
    doc.addPageTemplates([PageTemplate(id="main", frames=[frame],
                                       onPage=lambda c, d: _footer(c, d, firm, project))])

    S = _styles()
    doc.build(_build_story(req, S, content_width))
    return buf.getvalue()
