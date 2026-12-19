"""Print the shared report Markdown subset using embedded local Chinese fonts."""

import os
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    LongTable,
    PageTemplate,
    Paragraph,
)

from .data import settings
from .documents import (
    HEADINGS,
    INDIGO,
    INK,
    MUTED,
    NAVY,
    RULE,
    STRIPE,
    TableBlock,
    inline,
    parse_report,
    plain,
    report_title,
)
from .pdf_symbols import ReportFont

_lock = Lock()


def _register(path):
    name = 'OfficeCJK-' + path.stem
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(ReportFont(name, str(path), subfontIndex=0, shapable=False))
    return name


def _fonts():
    override = os.getenv('OFFICE_CJK_FONT')
    paths = [override] if override else settings()['pdf']['font_paths']
    for path in map(Path, paths):
        if path.is_file():
            regular = _register(path)
            companion = {'deng': 'Dengb.ttf', 'msyh': 'msyhbd.ttc'}.get(
                path.stem.lower(), path.stem.removesuffix('-Regular') + '-Bold' + path.suffix)
            bold_path = path.with_name(companion)
            bold = _register(bold_path) if bold_path.is_file() else regular
            pdfmetrics.registerFontFamily(regular, normal=regular, bold=bold)
            return regular, bold
    raise FileNotFoundError('缺少中文字体，请安装 fonts-wqy-zenhei 或指定 OFFICE_CJK_FONT')


def _markup(text):
    # Escape each fragment before adding the only trusted ReportLab tags. Color also
    # distinguishes emphasis on machines with only a regular CJK face installed.
    return ''.join(f'<font color="#{INDIGO}"><b>{escape(value)}</b></font>' if bold else escape(value)
                   for value, bold in inline(text))


def _styles(font, bold):
    body = ParagraphStyle('Normal', fontName=font, fontSize=11, leading=17, wordWrap='CJK',
                          textColor=HexColor('#' + INK), spaceAfter=5)
    styles = {'Normal': body}
    for name, (size, color) in HEADINGS.items():
        title = name == 'Title'
        styles[name] = ParagraphStyle(name, parent=body, fontName=bold, fontSize=size,
                                      leading=size * 1.45, textColor=HexColor('#' + color),
                                      alignment=TA_CENTER if title else TA_LEFT, keepWithNext=True,
                                      spaceBefore=0 if title else 11, spaceAfter=12 if title else 5)
    for name, indent in (('List Bullet', 19), ('List Number', 28)):
        styles[name] = ParagraphStyle(name, parent=body, leftIndent=indent, bulletIndent=5,
                                      spaceAfter=3, bulletFontName=bold, bulletFontSize=10,
                                      bulletColor=HexColor('#' + INDIGO))
    return styles


def _table(block, doc, font, bold):
    size = 10 if len(block.align) <= 7 else 9
    alignments = {'left': TA_LEFT, 'center': TA_CENTER, 'right': TA_RIGHT}
    styles = {}
    for header in (False, True):
        for key, alignment in alignments.items():
            styles[header, key] = ParagraphStyle(
                key, fontName=bold if header else font, fontSize=size, leading=size * 1.45,
                wordWrap='CJK', alignment=alignment, textColor=HexColor('#FFFFFF' if header else '#' + INK),
                allowOrphans=True, allowWidows=True)
    rows = [[Paragraph(_markup(cell) if i else escape(plain(cell)), styles[i == 0, align])
             for cell, align in zip(row, block.align)] for i, row in enumerate(block.rows)]
    widths = block.widths(doc.width)
    # A header taller than the frame cannot be repeated. Let it flow across pages instead.
    repeat = all(cell.wrap(w - 12, doc.height)[1] + 40 <= doc.height for cell, w in zip(rows[0], widths))
    return LongTable(rows, colWidths=widths, repeatRows=int(repeat), splitInRow=20,
                     hAlign='LEFT', spaceBefore=4, spaceAfter=9, style=[
                         ('BACKGROUND', (0, 0), (-1, 0), HexColor('#' + NAVY)),
                         ('ROWBACKGROUNDS', (0, 1), (-1, -1), [None, HexColor('#' + STRIPE)]),
                         ('GRID', (0, 0), (-1, -1), 0.45, HexColor('#' + RULE)),
                         ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                         ('TOPPADDING', (0, 0), (-1, -1), 5),
                         ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
                     ])


def export_pdf(markdown: str, path: Path, *, sections=None) -> dict:
    blocks = parse_report(markdown)
    with _lock:  # ReportLab maintains process-wide font state shared by concurrent requests.
        font, bold = _fonts()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = BaseDocTemplate(str(path), pagesize=A4, leftMargin=22*mm, rightMargin=22*mm,
                              topMargin=23*mm, bottomMargin=22*mm,
                              title=report_title(blocks), author='Office Agents')
        styles = _styles(font, bold)

        def decorate(canvas, doc):
            left, right = doc.leftMargin, A4[0] - doc.rightMargin
            canvas.saveState()
            canvas.setStrokeColor(HexColor('#' + INDIGO))
            canvas.setLineWidth(1.6)
            canvas.line(left, A4[1]-18*mm, right, A4[1]-18*mm)
            canvas.setStrokeColor(HexColor('#' + RULE))
            canvas.setLineWidth(0.6)
            canvas.line(left, 18*mm, right, 18*mm)
            canvas.setFont(font, 9)
            canvas.setFillColor(HexColor('#' + MUTED))
            canvas.drawRightString(right, 12*mm, f'第 {canvas.getPageNumber()} 页')
            canvas.restoreState()

        frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        doc.addPageTemplates(PageTemplate('report', frames=[frame], onPage=decorate))
        story = []
        # Track only the section headings emitted by the report builder. User-written
        # subheadings must not shift the correspondence between sections and pages.
        starts = []
        mapped = {index: label for index, label in enumerate(sections or [])}
        def remember(flowable):
            index = getattr(flowable, '_office_index', None)
            if index in mapped and index == len(starts):
                starts.append(doc.page)
        doc.afterFlowable = remember
        heading_index = 0
        for i, block in enumerate(blocks):
            if isinstance(block, TableBlock):
                # Keep a section's short statistical lead and its compact table on the same page.
                # Large tables still flow normally with repeated headers.
                if (i >= 2 and getattr(blocks[i-2], 'style', None) in HEADINGS
                        and getattr(blocks[i-1], 'style', None) == 'Normal'
                        and len(blocks[i-1].text) <= 150 and len(block.rows) <= 13
                        and all(len(cell) <= 24 for row in block.rows for cell in row)):
                    story[-1].keepWithNext = True
                story.append(_table(block, doc, font, bold))
                continue
            bullet = None
            if block.style == 'List Bullet':
                bullet = '•'
            elif block.number is not None:
                bullet = f'{block.number}.'
            text = escape(plain(block.text)) if block.style in HEADINGS else _markup(block.text)
            paragraph = Paragraph(text, styles[block.style], bulletText=bullet)
            if block.style == 'Heading 1' and heading_index in mapped:
                if block.text != mapped[heading_index]:
                    mapped.clear()  # Ambiguous headings must never point to a guessed page.
                else:
                    paragraph._office_index = heading_index
                    heading_index += 1
            story.append(paragraph)
        doc.build(story)
        return {'pages': doc.page, 'starts': starts if len(starts) == len(sections or []) else []}
