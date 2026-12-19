"""A4 meeting reports with native Word content and paginated PDF navigation."""

import re
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml.ns import qn
from docx.shared import Emu, Mm, Pt, RGBColor
from PIL import Image as PillowImage
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Frame,
    Image,
    PageBreak,
    PageTemplate,
    Paragraph,
)

from . import documents as word
from . import pdf
from .documents import INK, MUTED, NAVY, RULE, ParagraphBlock, TableBlock


@dataclass
class _Figure:
    png: bytes
    caption: str
    alt: str
    width: float
    height: float


@dataclass
class _Section:
    index: int
    number: str
    heading: str
    new_page: bool
    blocks: list[ParagraphBlock | TableBlock | _Figure]

    @property
    def anchor(self):
        return f'section_{self.index}'


@dataclass
class _Display:
    text: str
    size: int
    color: str
    before: int = 0
    after: int = 6
    bold: bool = True
    keep: bool = False
    title: bool = False


def _clean(text):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', text).strip()


def _blocks(parts):
    for part in parts:
        if 'image' in part:
            data = part['image']
            with PillowImage.open(BytesIO(data), formats=['PNG']) as image:
                scale = min(164 * mm / image.width, 125 * mm / image.height)
                yield _Figure(
                    data,
                    _clean(part['caption']),
                    _clean(part['alt']),
                    image.width * scale,
                    image.height * scale,
                )
            continue
        text = _clean(part['text'].lstrip('\ufeff'))
        if not text:
            continue
        for block in word.parse_report(text):
            if isinstance(block, ParagraphBlock):
                if block.style in word.HEADINGS:
                    # Reserve Heading 1 for the book's navigation targets.
                    level = 0 if block.style == 'Title' else int(block.style[-1])
                    block.style = f'Heading {min(5, max(2, level + 1))}'
                elif block.style == 'Normal' and block.text.startswith('> '):
                    block.style, block.text = 'Quote', block.text[2:].lstrip()
            yield block


def _prepare(source):
    book = dict(source)
    if not re.fullmatch('[0-9a-fA-F]{6}', book['accent']):
        raise ValueError('报告强调色必须为六位十六进制色值')
    for key in ('department', 'edition', 'period', 'title'):
        book[key] = ' '.join(_clean(book[key]).split())
    book['summary'] = [s.strip() for s in _clean(book['summary']).splitlines() if s.strip()]
    book['toc'] = bool(book['toc'] and source['sections'])
    book['sections'] = []
    for i, section in enumerate(source['sections'], 1):
        # Merge a requested break with the end of the cover / contents. A compact
        # masthead alone should never be stranded on its own page.
        new_page = (
            i == 1
            and (book['cover'] or book['toc'])
            or section['break_before']
            and (i > 1 or bool(book['summary']))
        )
        heading = ' '.join(_clean(section['heading']).split()) or f'第 {i} 节'
        book['sections'].append(
            _Section(
                i, f'{i:02d}' if book['numbered'] else '', heading, new_page, list(_blocks(section['parts']))
            )
        )
    return book


def _front(book):
    accent, cover = book['accent'], book['cover']
    if cover:
        yield _Display(book['edition'], 17, accent, before=52, after=18, keep=True)
        size = 31 if len(book['title']) <= 14 else 26 if len(book['title']) <= 50 else 21
        yield _Display(book['title'], size, NAVY, after=20, title=True)
        yield _Display(book['period'] + '　/　' + book['department'], 15, MUTED, bold=False)
    else:
        yield _Display(book['edition'], 13, accent, after=2, keep=True)
        yield _Display(book['period'], 19, accent, after=7, keep=True)
        yield _Display(book['title'], 22, NAVY, title=True)
    if book['summary']:
        yield _Display('摘要', 15, NAVY, before=45 if cover else 14, after=8, keep=True)
        for line in book['summary']:
            yield _Display(line, 12 if cover else 11, INK, bold=False)


def _word_border(p, edge, color, weight=5):
    border = word._element('pBdr')
    border.append(word._element(edge, val='single', sz=weight, color=color, space=6))
    p._p.get_or_add_pPr().insert_element_before(border, 'w:tabs', 'w:spacing', 'w:ind', 'w:jc')


def _word_page(doc, book):
    word._styles(doc)
    props = doc.core_properties
    props.title, props.author = book['title'][:255], book['department'][:255]
    props.comments = props.last_modified_by = ''
    page = doc.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    page.left_margin = page.right_margin = Mm(23)
    page.top_margin = page.bottom_margin = Mm(25)
    page.header_distance = page.footer_distance = Mm(12)
    width = Emu(page.page_width - page.left_margin - page.right_margin)
    title = doc.styles['Title'].element.pPr
    title.remove(title.find(qn('w:pBdr')))
    h1 = doc.styles['Heading 1']
    h1.font.size, h1.font.color.rgb = Pt(16), RGBColor.from_string(NAVY)
    h1.paragraph_format.space_before = Pt(16)
    for name in ('Header', 'Footer'):
        style = doc.styles[name]
        style.font.size, style.font.color.rgb = Pt(9), RGBColor.from_string(MUTED)
        tabs = style.paragraph_format.tab_stops
        tabs.clear_all()
        tabs.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
    header = page.header.paragraphs[0]
    header.add_run(book['department']).bold = True
    header.add_run('\t' + book['period'])
    _word_border(header, 'bottom', book['accent'], 9)
    footer = page.footer.paragraphs[0]
    _word_border(footer, 'top', RULE)
    footer.add_run(book['edition'] + '\t第 ')
    footer._p.append(word._element('fldSimple', instr='PAGE', dirty='true'))
    footer.add_run(' 页')
    doc.settings.element.insert_element_before(word._element('updateFields', val='true'), 'w:compat')
    return width


def _word_contents(doc, book, width):
    title = doc.add_paragraph('目录', 'TOC Heading')
    title.paragraph_format.page_break_before = book['cover']
    title.paragraph_format.space_after = Pt(12)
    for section in book['sections']:
        p = doc.add_paragraph()
        fmt = p.paragraph_format
        fmt.space_before, fmt.space_after = Pt(4), Pt(5)
        fmt.keep_together = True
        fmt.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        link = word._element('hyperlink', anchor=section.anchor)
        if section.number:
            run = p.add_run(section.number + '\u3000')
            run.bold, run.font.color.rgb = True, RGBColor.from_string(book['accent'])
            link.append(run._r)
        link.append(p.add_run(section.heading)._r)
        p._p.append(link)
        p.add_run('\t')
        p._p.append(word._element('fldSimple', instr=f'PAGEREF {section.anchor} \\h', dirty='true'))


def _word_figure(doc, figure):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = bool(figure.caption)
    p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(7), Pt(3)
    p.paragraph_format.line_spacing = 1.0
    shape = p.add_run().add_picture(BytesIO(figure.png), width=Pt(figure.width), height=Pt(figure.height))
    shape._inline.docPr.set('descr', figure.alt or figure.caption)
    shape._inline.docPr.set('title', figure.caption)
    if figure.caption:
        label = doc.add_paragraph(figure.caption, 'Caption')
        label.alignment = WD_ALIGN_PARAGRAPH.CENTER
        label.paragraph_format.keep_with_next = False
        label.paragraph_format.keep_together = True
        label.paragraph_format.space_after = Pt(9)
        run = label.runs[0]
        run.font.size, run.font.color.rgb, run.italic = Pt(10), RGBColor.from_string(MUTED), False


def _word_body(doc, section, width, accent):
    p = doc.add_paragraph(style='Heading 1')
    p.paragraph_format.page_break_before = section.new_page
    p.paragraph_format.keep_with_next = bool(section.blocks)
    p._p.append(word._element('bookmarkStart', id=section.index, name=section.anchor))
    if section.number:
        p.add_run(section.number + '\u2002').font.color.rgb = RGBColor.from_string(accent)
    p.add_run(section.heading)
    p._p.append(word._element('bookmarkEnd', id=section.index))
    number_id = None
    for i, block in enumerate(section.blocks):
        if not isinstance(block, ParagraphBlock) or block.number is None:
            number_id = None
        if isinstance(block, _Figure):
            _word_figure(doc, block)
        elif isinstance(block, TableBlock):
            if i and isinstance(section.blocks[i - 1], TableBlock):
                doc.add_paragraph().paragraph_format.line_spacing = Pt(4)
            word._table(doc, block, width)
        else:
            quote = block.style == 'Quote'
            p = doc.add_paragraph(style='Normal' if quote else block.style)
            if quote:
                p.paragraph_format.left_indent = Pt(15)
                _word_border(p, 'left', accent, 12)
            if block.number is not None:
                if number_id is None:
                    number_id = word._numbering(doc, block.number)
                num = p._p.get_or_add_pPr().get_or_add_numPr()
                num.get_or_add_ilvl().val = 0
                num.get_or_add_numId().val = number_id
            word._runs(p, block.text)


def _word_keep_closing(doc, sections):
    """Keep a short closing note and adjacent actions together in the Word client."""
    # Actual line breaks depend on the installed fonts. Use a conservative line
    # budget and Word's native pagination rather than forcing a page number.
    lines = count = 0
    for section in reversed(sections[-2:]):
        if not section.blocks or not all(isinstance(b, ParagraphBlock) for b in section.blocks):
            break
        content = [section.heading, *(word.plain(b.text) for b in section.blocks)]
        lines += 1 + sum(1 + (max(1, len(s)) - 1) // 36 for s in content)
        if lines > 14:
            break
        count += len(content)
        if section.new_page:
            break
    if count:
        for i, paragraph in enumerate(doc.paragraphs[-count:]):
            fmt = paragraph.paragraph_format
            fmt.keep_together = True
            fmt.keep_with_next = i < count - 1


def _docx(book, path):
    doc = Document()
    width = _word_page(doc, book)
    for line in _front(book):
        p = doc.add_paragraph(style='Title' if line.title else 'Normal')
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        fmt = p.paragraph_format
        fmt.space_before, fmt.space_after = Pt(line.before), Pt(line.after)
        fmt.keep_with_next, fmt.keep_together = line.keep, line.bold
        fmt.line_spacing = 1.15 if line.bold else 1.35
        run = p.add_run(line.text)
        run.font.size, run.font.color.rgb, run.bold = (
            Pt(line.size),
            RGBColor.from_string(line.color),
            line.bold,
        )
    if book['toc']:
        _word_contents(doc, book, width)
    for section in book['sections']:
        _word_body(doc, section, width, book['accent'])
    _word_keep_closing(doc, book['sections'])
    doc.save(path)
    return {}


def _color(hex_value):
    return HexColor('#' + hex_value)


class _Heading(Paragraph):
    def draw(self):
        # A paragraph may be split. Only its first fragment owns the destination.
        section = self.style.section
        starts = self._doctemplateAttr('starts')
        if len(starts) < section.index:
            starts.append(self.canv.getPageNumber())
            top = self.canv.absolutePosition(0, self.height + 10)[1]
            self.canv.bookmarkPage(section.anchor, fit='FitH', top=top)
            self.canv.addOutlineEntry(section.heading, section.anchor)
        super().draw()


class _ContentsLine(Paragraph):
    def draw(self):
        super().draw()
        style = self.style
        self.canv.setFont(style.bulletFontName, 11)
        self.canv.setFillColor(_color(NAVY))
        self.canv.drawRightString(self.width, self.height - style.fontSize, str(style.page))
        self.canv.setStrokeColor(_color(RULE))
        self.canv.setLineWidth(0.4)
        self.canv.line(0, -3, self.width, -3)
        self.canv.linkRect(style.section.heading, style.section.anchor, (0, -3, self.width, self.height))


class _ChartImage(Image):
    def draw(self):
        # UTF-16 hex keeps arbitrary alternative text out of the PDF operators.
        value = 'FEFF' + self.alt.encode('utf-16-be').hex()
        self.canv.addLiteral(f'/Figure << /Alt <{value}> /ActualText <{value}> >> BDC')
        super().draw()
        self.canv.addLiteral('EMC')


def _page_marks(canvas, doc, *, book, font, bold):
    left, right = doc.leftMargin, A4[0] - doc.rightMargin
    top, bottom = A4[1] - 15 * mm, 13 * mm
    canvas.saveState()
    canvas.setStrokeColor(_color(book['accent']))
    canvas.setLineWidth(1.1)
    canvas.line(left, top - 8, right, top - 8)
    canvas.setStrokeColor(_color(RULE))
    canvas.setLineWidth(0.55)
    canvas.line(left, bottom + 15, right, bottom + 15)
    canvas.setFillColor(_color(MUTED))
    canvas.setFont(bold, 9)
    department = book['department']
    available = right - left - canvas.stringWidth(book['period'], font, 9) - 18
    while len(department) > 1 and canvas.stringWidth(department, bold, 9) > available:
        department = department[:-2] + '…'
    canvas.drawString(left, top, department)
    canvas.setFont(font, 9)
    canvas.drawRightString(right, top, book['period'])
    canvas.drawString(left, bottom, book['edition'])
    canvas.drawRightString(right, bottom, f'第 {canvas.getPageNumber()} 页')
    canvas.restoreState()


def _pdf_body(blocks, doc, styles, font, bold):
    for block in blocks:
        if isinstance(block, _Figure):
            image = _ChartImage(BytesIO(block.png), width=block.width, height=block.height, hAlign='CENTER')
            image.alt = block.alt or block.caption
            image.spaceBefore, image.spaceAfter = 8, 4
            image.keepWithNext = bool(block.caption)
            yield image
            if block.caption:
                yield Paragraph(escape(block.caption), styles['Caption'])
        elif isinstance(block, TableBlock):
            yield pdf._table(block, doc, font, bold)
        else:
            bullet = '•' if block.style == 'List Bullet' else None
            if block.number is not None:
                bullet = f'{block.number}.'
            text = escape(word.plain(block.text)) if block.style in word.HEADINGS else pdf._markup(block.text)
            yield Paragraph(text, styles[block.style], bulletText=bullet)


def _opening_groups(items, doc):
    """Keep compact groups intact, but let a long final block start under its headings."""
    items[-1].keepWithNext = False
    start = 0
    for i, last in enumerate(items):
        if last.getKeepWithNext():
            continue
        if i > start and last.wrap(doc.width, doc.height)[1] > doc.height / 2:
            # KeepWithNext otherwise moves a whole table (or a long paragraph)
            # to a new page, even if it cannot fit on that page either.
            needed = 85  # room for the table header and first two rows
            for item in items[start:i]:
                item.keepWithNext = False
                needed += item.wrap(doc.width, doc.height)[1] + item.getSpaceBefore() + item.getSpaceAfter()
            yield CondPageBreak(min(doc.height - 1, needed))
        yield from items[start : i + 1]
        start = i + 1


def _keep_closing(previous, last, doc):
    """Keep a short appendix with its sources, without moving a long section or a table."""
    for group in (previous + last, last):
        if len(group) > 12 or not all(isinstance(item, Paragraph) for item in group):
            continue
        height = sum(
            item.wrap(doc.width, doc.height)[1] + item.getSpaceBefore() + item.getSpaceAfter()
            for item in group
        )
        if height <= doc.height * 0.4:
            for item in group[:-1]:
                item.keepWithNext = True
            break


def _pdf_pass(book, target, font, bold, pages):
    doc = BaseDocTemplate(
        target,
        pagesize=A4,
        leftMargin=23 * mm,
        rightMargin=23 * mm,
        topMargin=25 * mm,
        bottomMargin=25 * mm,
        lang='zh-CN',
        title=book['title'],
        author=book['department'],
        subject=book['edition'],
        creator=book['department'],
        producer=book['department'],
        initialFontName=font,
    )
    doc.starts = []
    marks = partial(_page_marks, book=book, font=font, bold=bold)
    # Give the first page extra top padding without placing a standalone spacer
    # that could be stranded on a page when an oversized title has to split.
    for name in ('cover', 'report') if book['cover'] else ('report',):
        frame = Frame(
            doc.leftMargin,
            doc.bottomMargin,
            doc.width,
            doc.height,
            leftPadding=0,
            rightPadding=0,
            topPadding=52 if name == 'cover' else 0,
            bottomPadding=0,
        )
        doc.addPageTemplates(PageTemplate(name, frames=[frame], onPage=marks, autoNextPageTemplate='report'))
    styles = pdf._styles(font, bold)
    body = styles['Normal']
    body.leading, body.spaceAfter = 17, 5
    accent = _color(book['accent'])
    styles['Caption'] = ParagraphStyle(
        'Caption',
        parent=body,
        alignment=TA_CENTER,
        fontSize=10,
        textColor=_color(MUTED),
        leading=15,
        spaceAfter=10,
    )
    styles['Quote'] = ParagraphStyle(
        'Quote',
        parent=body,
        leftIndent=16,
        rightIndent=12,
        textColor=_color(MUTED),
        borderPadding=5,
        backColor=_color(word.STRIPE),
        spaceBefore=8,
        spaceAfter=10,
    )
    story = []
    for line in _front(book):
        style = ParagraphStyle(
            'Front',
            parent=body,
            fontName=bold if line.bold else font,
            fontSize=line.size,
            textColor=_color(line.color),
            keepWithNext=line.keep,
            leading=line.size * (1.32 if line.bold else 1.65),
            spaceBefore=line.before,
            spaceAfter=line.after,
        )
        story.append(Paragraph(escape(line.text), style))
    section_style = ParagraphStyle(
        'Section',
        parent=body,
        fontSize=16,
        leading=24,
        fontName=bold,
        textColor=_color(NAVY),
        bulletColor=accent,
        bulletFontName=bold,
        bulletFontSize=16,
        spaceBefore=16,
        spaceAfter=8,
    )
    if book['toc']:
        if book['cover']:
            story.append(PageBreak())
        title = Paragraph('目录', section_style)
        title.keepWithNext = True
        story.append(title)
        for section in book['sections']:
            style = ParagraphStyle(
                'Contents',
                parent=body,
                section=section,
                page=pages[section.index - 1],
                bulletFontName=bold,
                bulletColor=accent,
                bulletFontSize=11,
                leftIndent=26 if section.number else 0,
                rightIndent=38,
                spaceAfter=10,
            )
            story.append(_ContentsLine(escape(section.heading), style, bulletText=section.number or None))
    previous_tail = []
    for section in book['sections']:
        if section.new_page:
            story.append(PageBreak())
        style = ParagraphStyle(
            'Heading', parent=section_style, section=section, leftIndent=32 if section.number else 0
        )
        heading = _Heading(escape(section.heading), style, bulletText=section.number or None)
        heading.keepWithNext = True
        items = [heading, *_pdf_body(section.blocks, doc, styles, font, bold)]
        story.extend(_opening_groups(items, doc))
        if section.index == len(book['sections']) - 1:
            previous_tail = items
        elif section.index == len(book['sections']):
            _keep_closing([] if section.new_page else previous_tail, items, doc)
    doc.build(story, canvasmaker=partial(Canvas, pdfVersion=(1, 5)))
    return {'pages': doc.page, 'starts': doc.starts}


def render(book: dict, path: Path) -> dict:
    """Render a structured report. PDF starts are physical, one-based page numbers."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in ('.docx', '.pdf'):
        raise ValueError('报告仅支持 .docx 或 .pdf')
    book = _prepare(book)
    path.parent.mkdir(parents=True, exist_ok=True)
    if suffix == '.docx':
        return _docx(book, path)
    with pdf._lock:
        font, bold = pdf._fonts()
        pages = [0] * len(book['sections'])
        if book['toc']:
            # The right-hand page numbers have a fixed gutter and cannot affect
            # line wrapping, so the measured pass and final pass paginate alike.
            pages = _pdf_pass(book, BytesIO(), font, bold, pages)['starts']
        return _pdf_pass(book, str(path), font, bold, pages)
