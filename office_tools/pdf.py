"""Render the heading, paragraph and list subset used by the report template."""

import os
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from .data import settings

_lock = Lock()


def _font():
    override = os.getenv('OFFICE_CJK_FONT')
    paths = [override] if override else settings()['pdf']['font_paths']
    for raw in paths:
        if Path(raw).is_file():
            name = 'OfficeCJK-' + Path(raw).stem
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, raw, subfontIndex=0))
            return name
    raise FileNotFoundError('缺少中文字体，请安装 fonts-wqy-zenhei 或指定 OFFICE_CJK_FONT')


def export_pdf(markdown: str, path: Path) -> None:
    if not markdown.strip():
        raise ValueError('报告为空')
    with _lock:  # ReportLab maintains process-wide font state shared by concurrent requests.
        font = _font()
        title = markdown.splitlines()[0].lstrip('# ')
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=22*mm, rightMargin=22*mm,
                                topMargin=23*mm, bottomMargin=22*mm, title=title, author='Office Agents')
        styles = {}
        for prefix, size, color in [('# ', 20, '#12344F'), ('## ', 14, '#096763'),
                                    ('- ', 11, '#33465A'), ('', 11, '#213B50')]:
            heading = prefix.startswith('#')
            styles[prefix] = ParagraphStyle(prefix or 'body', fontName=font, fontSize=size,
                                            leading=size*1.55, wordWrap='CJK', textColor=HexColor(color),
                                            spaceBefore=8 if heading else 0, spaceAfter=5,
                                            leftIndent=12 if prefix == '- ' else 0, keepWithNext=heading)

        def decorate(canvas, _doc):
            canvas.saveState()
            canvas.setStrokeColor(HexColor('#0A8579'))
            canvas.setLineWidth(2)
            canvas.line(22*mm, A4[1]-19*mm, A4[0]-22*mm, A4[1]-19*mm)
            canvas.setFont(font, 9)
            canvas.setFillColor(HexColor('#546977'))
            canvas.drawString(22*mm, 14*mm, '部门工作汇报  /  模拟数据')
            canvas.drawRightString(A4[0]-22*mm, 14*mm, f'第 {canvas.getPageNumber()} 页')
            canvas.restoreState()

        story = []
        for line in markdown.splitlines():
            line = line.strip()
            if line:
                prefix = next(key for key in styles if line.startswith(key))
                text = ('- ' if prefix == '- ' else '') + line[len(prefix):]
                story.append(Paragraph(escape(text), styles[prefix]))
        doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
