"""Small monochrome office marks for PDF, independent of platform emoji fonts."""

import re

from reportlab.pdfbase.pdfdoc import PDFArray, PDFDictionary, PDFStream
from reportlab.pdfbase.ttfonts import TTFont

# Original outlines in a 1000-unit em. Type 3 glyphs inherit the surrounding ink.
_LENS = (
    '90 w 1 J 710 490 m 710 650 580 780 420 780 c 260 780 130 650 130 490 c '
    '130 330 260 200 420 200 c 580 200 710 330 710 490 c h S 125 w 634 276 m 868 42 l S'
)
_CHECK = '105 w 1 J 1 j 135 392 m 395 112 l 872 710 l S'
_CROSS = '105 w 1 J 190 710 m 810 90 l 810 710 m 190 90 l S'
_OUTLINES = {
    '🔍': _LENS,
    '🔎': 'q -1 0 0 1 1000 0 cm ' + _LENS + ' Q',
    '✓': _CHECK,
    '✔': _CHECK,
    '✅': _CHECK,
    '✗': _CROSS,
    '✘': _CROSS,
    '❌': _CROSS,
    '⚠': '72 w 1 J 1 j 500 792 m 930 34 l 70 34 l h S 500 516 m 500 308 l S 500 188 m 500 186 l S',
    # The Linux service's WenQuanYi face lacks U+2022, including for ReportLab bulletText.
    '•': '280 w 1 J 500 350 m 500 351 l S',
}
_CODES = {char: code for code, char in enumerate(_OUTLINES, 65)}
_MARKS = re.compile('([' + ''.join(_CODES) + ']+)')
_RESOURCE = 'OfficeMarks'


def _register_marks(doc):
    fonts = doc.idToObject['BasicFonts'].dict
    if _RESOURCE in fonts:
        return
    # PDF ToUnicode destinations are UTF-16BE, including surrogate pairs for non-BMP marks.
    pairs = '\n'.join(f'<{code:02X}> <{char.encode("utf-16-be").hex()}>' for char, code in _CODES.items())
    cmap = f"""/CIDInit /ProcSet findresource begin
12 dict begin begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /OfficeMarks def /CMapType 2 def
1 begincodespacerange
<00> <FF>
endcodespacerange
{len(_CODES)} beginbfchar
{pairs}
endbfchar
endcmap CMapName currentdict /CMap defineresource pop end end"""
    glyphs = {
        f'm{code}': doc.Reference(PDFStream(content='1000 0 0 -100 1000 900 d1 ' + _OUTLINES[char]))
        for char, code in _CODES.items()
    }
    font = PDFDictionary(
        {
            'Type': '/Font',
            'Subtype': '/Type3',
            'FontBBox': PDFArray([0, -100, 1000, 900]),
            'FontMatrix': PDFArray([0.001, 0, 0, 0.001, 0, 0]),
            'CharProcs': PDFDictionary(glyphs),
            'Encoding': PDFDictionary(
                {'Type': '/Encoding', 'Differences': PDFArray([65, *('/' + k for k in glyphs)])}
            ),
            'FirstChar': min(_CODES.values()),
            'LastChar': max(_CODES.values()),
            'Widths': PDFArray([1000] * len(glyphs)),
            'Resources': PDFDictionary(),
            'ToUnicode': doc.Reference(PDFStream(content=cmap)),
        }
    )
    fonts[_RESOURCE] = doc.Reference(font)


class ReportFont(TTFont):
    """Use the same fallback for line measurement, Paragraphs, tables and canvas page marks."""

    def _runs(self, text, encoding):
        if isinstance(text, bytes):
            text = text.decode(encoding or 'utf8')
        glyphs = self.face.charToGlyph
        # ReportLab's TrueType CMap writes one 16-bit number per character. Avoid both
        # missing-glyph NULs and malformed supplementary mappings. Ignore emoji styling.
        for i, run in enumerate(_MARKS.split(text)):
            if not run:
                continue
            if i % 2:
                yield True, run
            else:
                yield (
                    False,
                    ''.join(
                        c if ord(c) <= 0xFFFF and glyphs.get(ord(c)) else f'[U+{ord(c):04X}]'
                        for c in run
                        if c not in '\ufe0e\ufe0f'
                    ),
                )

    def stringWidth(self, text, size, encoding='utf8'):
        width = 0
        for marks, run in self._runs(text, encoding):
            width += len(run) * size if marks else super().stringWidth(run, size)
        return width

    def splitString(self, text, doc, encoding='utf8'):
        for marks, run in self._runs(text, encoding):
            if marks:
                yield _RESOURCE, bytes(_CODES[c] for c in run)
            else:
                yield from super().splitString(run, doc)

    def getSubsetInternalName(self, subset, doc):
        if subset == _RESOURCE:
            _register_marks(doc)
            return '/' + _RESOURCE
        return super().getSubsetInternalName(subset, doc)
