"""Shared report Markdown subset and native Word export. All source text is inert."""

import re
from dataclasses import dataclass
from pathlib import Path
from unicodedata import east_asian_width

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Emu, Mm, Pt, RGBColor, Twips

NAVY = '1B3159'
INDIGO = '394AA1'
INK = '263852'
MUTED = '586884'
RULE = 'CBD5E7'
STRIPE = 'F1F4FB'
HEADINGS = {
    'Title': (21, NAVY), 'Heading 1': (15, INDIGO), 'Heading 2': (13, NAVY),
    'Heading 3': (12, INDIGO), 'Heading 4': (11, NAVY), 'Heading 5': (11, INDIGO),
}


@dataclass
class ParagraphBlock:
    style: str
    text: str
    number: int | None = None


@dataclass
class TableBlock:
    rows: list[list[str]]
    align: list[str]

    def widths(self, available):
        # Reserve room for short identifiers. Cap the influence of long free-text cells.
        weights = []
        for column in zip(*self.rows):
            lengths = (sum(2 if east_asian_width(c) in 'WF' else 1 for c in plain(cell)[:36])
                       for cell in column)
            weights.append(min(36, max(4, max(lengths))))
        minimum = min(42, available * 0.65 / len(weights))
        unit = (available - minimum * len(weights)) / sum(weights)
        return [minimum + unit * weight for weight in weights]


def inline(text):
    """Yield literal text and emphasis flags, leaving unmatched delimiters visible."""
    parts = re.split(r'(?<!\\)\*\*', text)
    if len(parts) % 2 == 0:
        parts[-2:] = ['**'.join(parts[-2:])]
    for i, part in enumerate(parts):
        if part:
            yield part.replace(r'\*', '*'), bool(i % 2)


def plain(text):
    return ''.join(value for value, _ in inline(text))


def _cells(line):
    # Consume escaped pairs first, so an even number of backslashes still permits a divider.
    cells = []
    start = 0
    for match in re.finditer(r'\\.|\|', line):
        if match[0] == '|':
            if match.start():
                cells.append(line[start:match.start()])
            start = match.end()
    if not start:
        return []
    if start < len(line):
        cells.append(line[start:])
    return [re.sub(r'\\([\\|])', r'\1', cell.strip()) for cell in cells]


def parse_report(markdown: str) -> list[ParagraphBlock | TableBlock]:
    # Exclude characters illegal in XML before passing text to either library.
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', markdown)
    lines = [line.strip() for line in text.lstrip('\ufeff').splitlines()]
    blocks = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line:
            continue
        if '|' in line and i < len(lines) and '|' in lines[i]:
            header, markers = _cells(line), _cells(lines[i])
            if header and len(header) == len(markers) and all(
                re.fullmatch(r':?-+:?', marker) for marker in markers
            ):
                align = ['center' if m.startswith(':') and m.endswith(':') else
                         'right' if m.endswith(':') else 'left' for m in markers]
                rows = [header]
                i += 1
                while i < len(lines) and len(row := _cells(lines[i])) == len(header):
                    rows.append(row)
                    i += 1
                # Keep a readable A4 column width and repeat the row label on wide tables.
                if len(align) <= 12:
                    blocks.append(TableBlock(rows, align))
                else:
                    for col in range(1, len(align), 11):
                        subset = [[row[0], *row[col:col + 11]] for row in rows]
                        blocks.append(TableBlock(subset, [align[0], *align[col:col + 11]]))
                continue
        if match := re.fullmatch(r'(#{1,6})\s+(.+)', line):
            level = len(match[1]) - 1
            blocks.append(ParagraphBlock(f'Heading {level}' if level else 'Title', match[2]))
        elif match := re.fullmatch(r'[-+*]\s+(.+)', line):
            blocks.append(ParagraphBlock('List Bullet', match[1]))
        elif match := re.fullmatch(r'([0-9]{1,9})[.)、]\s+(.+)', line):
            previous = blocks[-1] if blocks else None
            start = int(match[1])
            if isinstance(previous, ParagraphBlock) and previous.number is not None:
                start = previous.number + 1
            blocks.append(ParagraphBlock('List Number', match[2], start))
        else:
            blocks.append(ParagraphBlock('Normal', line))
    if not blocks:
        raise ValueError('报告为空')
    return blocks


def report_title(blocks):
    first = blocks[0]
    return plain(first.text)[:255] if isinstance(first, ParagraphBlock) else '工作报告'


def _element(tag, **attrs):
    node = OxmlElement(f'w:{tag}')
    for key, value in attrs.items():
        node.set(qn(f'w:{key}'), str(value))
    return node


def _styles(doc):
    styles = {'Normal': (11, INK), 'Footer': (9, MUTED), **HEADINGS}
    for name, (size, color) in styles.items():
        style = doc.styles[name]
        style.font.name = 'Calibri'
        fonts = style.element.rPr.rFonts
        for key in ('asciiTheme', 'hAnsiTheme', 'eastAsiaTheme'):
            fonts.attrib.pop(qn(f'w:{key}'), None)
        fonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        style.font.bold = name in HEADINGS
        style.font.italic = False
        fmt = style.paragraph_format
        fmt.line_spacing = 1.35
        fmt.space_before = Pt(11 if name.startswith('Heading') else 0)
        fmt.space_after = Pt(12 if name == 'Title' else 5)
        fmt.keep_with_next = name in HEADINGS
        fmt.widow_control = True
    doc.styles['Title'].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    border = doc.styles['Title'].element.find('.//' + qn('w:bottom'))
    border.attrib.pop(qn('w:themeColor'), None)
    border.set(qn('w:color'), INDIGO)


def _runs(paragraph, text, *, header=False, size=None):
    for value, bold in inline(text):
        run = paragraph.add_run(value)
        if header or bold:
            run.bold = True
        if header:
            run.font.color.rgb = RGBColor.from_string('FFFFFF')
        if size:
            run.font.size = Pt(size)


def _table(doc, block, width):
    widths = [round(w * 20) for w in block.widths(width.pt)]
    widths[-1] += width.twips - sum(widths)
    table = doc.add_table(rows=0, cols=len(widths))
    table.autofit = False
    props = table._tbl.tblPr
    props.replace(props.find(qn('w:tblW')), _element('tblW', w=width.twips, type='dxa'))
    borders = _element('tblBorders')
    for edge in ('left', 'right', 'bottom', 'insideH', 'insideV'):
        borders.append(_element(edge, val='single', sz=4, color=RULE))
    props.insert_element_before(borders, 'w:tblLayout')
    margins = _element('tblCellMar')
    for edge in ('top', 'left', 'bottom', 'right'):
        margins.append(_element(edge, w=80 if edge in ('top', 'bottom') else 100, type='dxa'))
    props.insert_element_before(margins, 'w:tblLook')
    for column, twips in zip(table.columns, widths):
        column.width = Twips(twips)
    for index, values in enumerate(block.rows):
        row = table.add_row()
        if not index:
            row._tr.get_or_add_trPr().append(_element('tblHeader'))
        for cell, value, align in zip(row.cells, values, block.align):
            if index % 2 == 0:
                cell._tc.get_or_add_tcPr().append(_element('shd', val='clear', fill=NAVY if not index else STRIPE))
            paragraph = cell.paragraphs[0]
            paragraph._p.get_or_add_pPr().append(_element('wordWrap', val=0))
            paragraph.alignment = WD_ALIGN_PARAGRAPH[align.upper()]
            fmt = paragraph.paragraph_format
            fmt.line_spacing = 1.2
            fmt.space_after = Pt(0)
            fmt.widow_control = False
            _runs(paragraph, value, header=not index, size=10 if len(widths) <= 7 else 9)


def _numbering(doc, start):
    # Use a separate instance of Word's decimal list per group so numbering restarts.
    numbering = doc.part.numbering_part.element
    base = doc.styles['List Number'].element.pPr.numPr.numId.val
    abstract = numbering.num_having_numId(base).abstractNumId.val
    instance = numbering.add_num(abstract)
    instance.add_lvlOverride(ilvl=0).add_startOverride(start)
    return instance.numId


def export_docx(markdown: str, path: Path) -> None:
    blocks = parse_report(markdown)
    doc = Document()
    doc.core_properties.title = report_title(blocks)
    doc.core_properties.author = 'Office Agents'
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Mm(22)
    section.top_margin = section.bottom_margin = Mm(22)
    section.footer_distance = Mm(12)
    _styles(doc)
    footer = section.footer.paragraphs[0]
    border = _element('pBdr')
    border.append(_element('top', val='single', sz=5, color=RULE, space=5))
    footer._p.get_or_add_pPr().append(border)
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run('第 ')
    footer._p.append(_element('fldSimple', instr='PAGE', dirty='true'))
    footer.add_run(' 页')
    width = Emu(section.page_width - section.left_margin - section.right_margin)
    number_id = None
    for i, block in enumerate(blocks):
        if isinstance(block, TableBlock):
            if i and isinstance(blocks[i - 1], TableBlock):
                # Word merges adjacent tables unless separated by a paragraph.
                doc.add_paragraph().paragraph_format.line_spacing = Pt(4)
            _table(doc, block, width)
            number_id = None
            continue
        paragraph = doc.add_paragraph(style=block.style)
        if block.number is not None:
            if number_id is None:
                number_id = _numbering(doc, block.number)
            num = paragraph._p.get_or_add_pPr().get_or_add_numPr()
            num.get_or_add_ilvl().val = 0
            num.get_or_add_numId().val = number_id
        else:
            number_id = None
        _runs(paragraph, block.text)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
