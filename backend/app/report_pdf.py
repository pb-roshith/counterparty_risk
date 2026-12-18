"""Layout for the two-page counterparty summary PDF."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph


PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 54
BODY_WIDTH = PAGE_WIDTH - 2 * MARGIN
BODY_BOTTOM = 72
NAVY = HexColor("#14283F")
INK = HexColor("#24364A")
TEAL = HexColor("#007C78")
MUTED = HexColor("#51667B")
RULE = HexColor("#D7E3EA")
PALE = HexColor("#EDF4F7")


def _inline(text: str) -> str:
    """Allow basic inline emphasis while treating model output as plain text."""
    return re.sub(r"\*\*([^*]+)\*\*|__([^_]+)__|(?<!\w)\*([^*]+)\*(?!\w)|`([^`]+)`",
                  lambda match: f"<b>{match[1] or match[2]}</b>" if match[1] or match[2]
                  else f"<i>{match[3]}</i>" if match[3] else match[4],
                  escape(text))


def _blocks(narrative: str):
    paragraph = []
    for raw_line in narrative.splitlines() + [""]:
        line = raw_line.strip()
        heading = re.fullmatch(r"#{1,6}\s+(.+?)\s*#*", line)
        bold_heading = re.fullmatch(r"\*\*([^*]+)\*\*|__([^_]+)__", line)
        item = re.fullmatch(r"([-*+•]|\d+[.)])\s+(.+)", line)
        divider = re.fullmatch(r"-{3,}|\*{3,}|_{3,}", line)
        if line and not (heading or bold_heading or item or divider):
            paragraph.append(line)
            continue
        if paragraph:
            yield "body", " ".join(paragraph), None
            paragraph.clear()
        if heading:
            yield "heading", heading[1], None
        elif bold_heading:
            yield "heading", bold_heading[1] or bold_heading[2], None
        elif item:
            marker = item[1] if item[1][0].isdigit() else "•"
            yield "list", item[2], marker


def _paragraphs(blocks, scale: float) -> list[Paragraph]:
    body = ParagraphStyle("Body", fontName="Helvetica", fontSize=11 * scale,
                          leading=16 * scale, textColor=INK, spaceAfter=9 * scale,
                          allowOrphans=0, allowWidows=0)
    heading = ParagraphStyle("Heading", parent=body, fontName="Helvetica-Bold",
                             fontSize=13 * scale, leading=17 * scale, textColor=TEAL,
                             spaceBefore=10 * scale, spaceAfter=5 * scale)
    bullet = ParagraphStyle("List", parent=body, leftIndent=34, bulletIndent=4,
                            bulletFontSize=10 * scale, spaceAfter=4 * scale)
    styles = {"body": body, "heading": heading, "list": bullet}
    return [Paragraph(_inline(content), styles[kind], bulletText=marker)
            for kind, content, marker in blocks]


def _take_page(paragraphs: list[Paragraph], capacity: float):
    positioned = []
    used = 0.0
    for index, paragraph in enumerate(paragraphs):
        gap = positioned[-1][0].style.spaceAfter + paragraph.style.spaceBefore if positioned else 0
        available = capacity - used - gap
        if available <= 0:
            return positioned, paragraphs[index:]
        _, height = paragraph.wrap(BODY_WIDTH, available)
        if paragraph.style.name == "Heading" and index + 1 < len(paragraphs):
            following = paragraphs[index + 1]
            next_available = available - height - paragraph.style.spaceAfter - following.style.spaceBefore
            _, next_height = following.wrap(BODY_WIDTH, next_available)
            if next_height > next_available and (
                next_available <= 0 or not following.split(BODY_WIDTH, next_available)
            ):
                return positioned, paragraphs[index:]
        if height > available:
            parts = paragraph.split(BODY_WIDTH, available)
            if not parts:
                return positioned, paragraphs[index:]
            _, first_height = parts[0].wrap(BODY_WIDTH, available)
            positioned.append((parts[0], used + gap + first_height))
            return positioned, parts[1:] + paragraphs[index + 1:]
        used += gap + height
        positioned.append((paragraph, used))
    return positioned, []


def _company_label(company: str) -> Paragraph:
    size = 13.0
    while True:
        style = ParagraphStyle("Company", fontName="Helvetica-Bold", fontSize=size,
                               leading=size * 1.2, textColor=NAVY)
        label = Paragraph(escape(company), style)
        if label.wrap(BODY_WIDTH - 32, 34)[1] <= 34:
            return label
        size *= 0.9


def render_summary_pdf(section_title: str, company: str, narrative: str) -> bytes:
    output = BytesIO()
    pdf = Canvas(output, pagesize=A4, pageCompression=1)
    title = f"{section_title} Summary Report"
    pdf.setTitle(title)
    timestamp = datetime.now(timezone.utc).strftime("%d %b %Y  |  %H:%M UTC")
    company_label = _company_label(company)
    blocks = list(_blocks(narrative))
    first_top, second_top = PAGE_HEIGHT - 211, PAGE_HEIGHT - 120
    first_capacity, second_capacity = first_top - BODY_BOTTOM, second_top - BODY_BOTTOM
    scale = 1.0
    while True:
        paragraphs = _paragraphs(blocks, scale)
        full, remainder = _take_page(paragraphs, first_capacity)
        second, overflow = _take_page(remainder, second_capacity)
        if not overflow:
            total_height = (full[-1][1] if full else 0) + (second[-1][1] if second else 0)
            # Balance the occupied proportion of each page's available body area.
            target = total_height * first_capacity / (first_capacity + second_capacity)
            # Prefer starting page two at a section heading when the pages stay balanced.
            section_breaks = [
                (index, offset) for index, (paragraph, offset) in enumerate(full, start=1)
                if index < len(paragraphs)
                and paragraph is paragraphs[index - 1]
                and paragraphs[index].style.name == "Heading"
                and abs(offset - target) <= 80 * scale
            ]
            for index, _ in sorted(section_breaks, key=lambda entry: abs(entry[1] - target)):
                section_page, overflow = _take_page(paragraphs[index:], second_capacity)
                if not overflow:
                    full, second = full[:index], section_page
                    break
            else:
                balanced_first, remainder = _take_page(paragraphs, min(first_capacity, target + 16 * scale))
                balanced_second, overflow = _take_page(remainder, second_capacity)
                if balanced_first and balanced_second and not overflow:
                    full, second = balanced_first, balanced_second
            break
        scale *= 0.94

    for page, (top, content) in enumerate(((first_top, full), (second_top, second)), start=1):
        header_height = 113 if page == 1 else 92
        pdf.setFillColor(NAVY)
        pdf.rect(0, PAGE_HEIGHT - header_height, PAGE_WIDTH, header_height, fill=1, stroke=0)
        pdf.setFillColor(TEAL)
        pdf.rect(0, PAGE_HEIGHT - header_height, PAGE_WIDTH, 4, fill=1, stroke=0)
        pdf.setFillColor(HexColor("#C6E2E6"))
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(MARGIN, PAGE_HEIGHT - 35, "COUNTERPARTY RISK")
        pdf.setFillColor(white)
        pdf.setFont("Helvetica-Bold", 27 if page == 1 else 17)
        pdf.drawString(MARGIN, PAGE_HEIGHT - (80 if page == 1 else 62), title)
        if page == 1:
            pdf.setFillColor(PALE)
            pdf.roundRect(MARGIN, PAGE_HEIGHT - 186, BODY_WIDTH, 60, 6, fill=1, stroke=0)
            pdf.setFillColor(MUTED)
            pdf.setFont("Helvetica-Bold", 8)
            pdf.drawString(MARGIN + 16, PAGE_HEIGHT - 144, "COUNTERPARTY")
            company_label.drawOn(pdf, MARGIN + 16, PAGE_HEIGHT - 149 - company_label.height)
        for paragraph, offset in content:
            paragraph.drawOn(pdf, MARGIN, top - offset)
        pdf.setStrokeColor(RULE)
        pdf.line(MARGIN, 55, PAGE_WIDTH - MARGIN, 55)
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 9)
        pdf.drawString(MARGIN, 37, f"Generated {timestamp}")
        pdf.drawRightString(PAGE_WIDTH - MARGIN, 37, f"{page} / 2")
        pdf.showPage()
    pdf.save()
    return output.getvalue()
