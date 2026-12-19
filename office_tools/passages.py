"""Bounded, in-memory extraction of citable text in document order."""

import io
import re
import struct
import zipfile
import zlib
from xml.etree import ElementTree as ET

from pypdf import PdfReader, apply_configuration
from pypdf.errors import LimitReachedError

_MAX_INPUT = 5 * 1024 * 1024
_MAX_STREAM = 8 * 1024 * 1024
_MAX_EXPANDED = 24 * 1024 * 1024
_MAX_PAGES, _MAX_CHARS, _MAX_PASSAGES, _MAX_LENGTH = 100, 200_000, 2000, 480
_CHAR_LIMIT = '文档文字不能超过 20 万个字符，请拆分后重试。'
_CONTROLS = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]')
_VISIBLE = re.compile(r'[^\s\u200b-\u200f\u2060\ufeff]')
_TRAILING = '''。！？!?；;…，、：,.”’」』》）】"')]'''
_BREAKS = (re.compile(r'''(?:[。！？!?；;…]+|\.(?=\s)|[\r\n])[”’」』》）】"')\]]*'''),
           re.compile(r'[，、：,]'), re.compile(r'\s+'))
_WORD_NAMESPACES = ('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}',
                    '{http://purl.oclc.org/ooxml/wordprocessingml/main}')


class _Invalid(Exception):
    """Only fixed, user-safe messages may cross the parser boundary."""


def _chunks(text):
    start = 0
    while len(text) - start > _MAX_LENGTH:
        window = text[start:start + _MAX_LENGTH]
        cut = 0
        for pattern in _BREAKS:
            for match in pattern.finditer(window):
                cut = match.end()
            if cut:
                break
        cut = cut or _MAX_LENGTH
        # Keep closing punctuation with at least one preceding character.
        while cut > _MAX_LENGTH // 2 and text[start + cut] in _TRAILING:
            cut -= 1
        yield window[:cut]
        start += cut
    yield text[start:]


class _Passages:
    def __init__(self):
        self.items = []
        self.characters = 0

    def add(self, locator, text):
        self.characters += len(text)
        if self.characters > _MAX_CHARS:
            raise _Invalid(_CHAR_LIMIT)
        if _CONTROLS.search(text):
            raise _Invalid('文档中含有二进制数据或异常控制字符，请检查文件格式和编码。')
        text = text.strip()
        if not text:
            return
        chunks = (chunk for chunk in _chunks(text) if _VISIBLE.search(chunk))
        for number, chunk in enumerate(chunks, 1):
            if len(self.items) >= _MAX_PASSAGES:
                raise _Invalid('文档拆分后不能超过 2000 段，请拆分文件后重试。')
            suffix = f'（分段 {number}）' if len(text) > _MAX_LENGTH else ''
            self.items.append({'locator': locator + suffix, 'text': chunk})

    def lines(self, text, page=None):
        if self.characters + len(text) > _MAX_CHARS:
            raise _Invalid(_CHAR_LIMIT)
        paragraph = 0
        for number, line in enumerate(io.StringIO(text, newline=''), 1):
            if page is None:
                locator = f'第 {number} 行'
            else:
                if _VISIBLE.search(line):
                    paragraph += 1
                locator = f'第 {page} 页第 {paragraph} 段'
            self.add(locator, line)


def _plain(content):
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError:
        if content.startswith(b'\xef\xbb\xbf'):
            raise _Invalid('请检查 UTF-8 文本的编码。') from None
        try:
            text = content.decode('gb18030')
        except UnicodeDecodeError:
            raise _Invalid('文件编码无法识别，请另存为 UTF-8 或 GB18030。') from None
    if text.lstrip().startswith(('%PDF-', '{\\rtf', 'GIF87a', 'GIF89a', '%!PS-')):
        raise _Invalid('文件内容与纯文本格式不符，请检查文件类型。')
    return text


def _document_xml(content):
    """Inspect the ZIP directory, then inflate only the fixed main document part."""
    if not content.startswith(b'PK\x03\x04'):
        raise _Invalid('请提供未加密的标准 DOCX 文件。')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if len(archive.infolist()) > 256:
            raise _Invalid('DOCX 内部文件过多，请精简文档后重试。')
        names = set()
        remaining = _MAX_EXPANDED
        for entry in archive.infolist():
            name = entry.filename
            if (not name or name != entry.orig_filename or name in names or name.startswith('/')
                    or '..' in name.split('/') or '\\' in name or entry.flag_bits & 1
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise _Invalid('DOCX 封装异常，请另存为未加密的标准 DOCX。')
            names.add(name)
            remaining -= entry.file_size
            if remaining < 0 or entry.file_size > 200 * entry.compress_size:
                raise _Invalid('DOCX 解压大小或压缩比超限，请精简文档。')
        info = archive.getinfo('word/document.xml')
        if info.file_size > _MAX_STREAM:
            raise _Invalid('DOCX 正文 XML 过大，请拆分文档。')
        # open() checks local names and overlaps. ZipExtFile.read() clips data to
        # file_size, so validate the actual deflate end as well as size and CRC.
        with archive.open(info):
            offset = info.header_offset
            flags, method = struct.unpack_from('<HH', content, offset + 6)
            if flags & 1 or method != info.compress_type:
                raise _Invalid('DOCX 正文压缩异常或已加密。')
            start = offset + 30 + sum(struct.unpack_from('<HH', content, offset + 26))
            data = content[start:start + info.compress_size]
            if method == zipfile.ZIP_DEFLATED:
                stream = zlib.decompressobj(-15)
                data = stream.decompress(data, info.file_size + 1)
                if not stream.eof or stream.unused_data:
                    raise _Invalid('DOCX 正文压缩数据异常，请重新导出。')
            if len(data) != info.file_size or zlib.crc32(data) != info.CRC:
                raise _Invalid('DOCX 正文校验失败，请重新导出。')
            return data


class _WordTree(ET.TreeBuilder):
    depth = nodes = 0

    def doctype(self, name, pubid, system):
        # Parser callback catches UTF-16 as well as UTF-8 before entity expansion.
        raise _Invalid('DOCX 正文不允许包含 XML DTD 或实体声明。')

    def start_ns(self, prefix, uri):
        # ElementTree expands the namespace into each distinct tag and attribute.
        if len(uri) > 1024:
            raise _Invalid('DOCX 正文 XML 命名空间过长。')

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 64 or self.nodes > 100_000:
            raise _Invalid('DOCX 正文 XML 结构过于复杂，请精简文档。')
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _children(node, ns):
    # Unwrap visible content only. Never follow relationships or field instructions.
    for child in node:
        if child.tag in (ns + 'sdt', ns + 'sdtContent', ns + 'customXml', ns + 'ins',
                         ns + 'moveTo', ns + 'hyperlink', ns + 'smartTag', ns + 'fldSimple'):
            yield from _children(child, ns)
        else:
            yield child


def _blocks(node, ns):
    separators = {ns + 'tab': '\t', ns + 'br': '\n', ns + 'cr': '\n', ns + 'noBreakHyphen': '‑'}
    paragraph = table = 0
    for block in _children(node, ns):
        if block.tag == ns + 'p':
            paragraph += 1
            text = ''.join((part.text or '') if part.tag == ns + 't' else separators.get(part.tag, '')
                           for run in _children(block, ns) if run.tag == ns + 'r' for part in run)
            yield f'正文第 {paragraph} 段', text
        elif block.tag == ns + 'tbl':
            table += 1
            rows = (row for row in _children(block, ns) if row.tag == ns + 'tr')
            for number, row in enumerate(rows, 1):
                cells = ('\n'.join(text for _, text in _blocks(cell, ns))
                         for cell in _children(row, ns) if cell.tag == ns + 'tc')
                yield f'表格 {table} 第 {number} 行', '\t'.join(cells)


def _docx(content, result):
    root = ET.fromstring(_document_xml(content), parser=ET.XMLParser(target=_WordTree()))
    ns = next((ns for ns in _WORD_NAMESPACES if root.tag == ns + 'document'), None)
    if not ns or len(bodies := root.findall(ns + 'body')) != 1:
        raise _Invalid('未找到有效的 DOCX 正文，请检查文档格式。')
    for locator, text in _blocks(bodies[0], ns):
        result.add(locator, text)


def _pdf(content, result):
    if not content.startswith(b'%PDF-') or not content.rstrip().endswith(b'%%EOF'):
        raise _Invalid('PDF 文件格式不正确或不完整，请重新导出。')
    # A form may be drawn repeatedly from a single small content stream. Stop
    # excessive output while pypdf is still assembling the page string.
    visited = 0

    def check_text(text, *_):
        nonlocal visited
        visited += len(text)
        if visited > _MAX_CHARS:
            raise _Invalid(_CHAR_LIMIT)

    # pypdf 7.4 config is context-local. Disable external JBIG2 decoding even if
    # a binary is installed, and cap expansion before invoking text extraction.
    with apply_configuration(
        disable_legacy_handling=True, jbig2dec_binary=None, page_tree_maximum_entries=512,
        maximum_declared_stream_length=_MAX_INPUT, array_based_stream_maximum_output_length=_MAX_STREAM,
        zlib_maximum_output_length=_MAX_STREAM, lzw_maximum_output_length=_MAX_STREAM,
        run_length_maximum_output_length=_MAX_STREAM, brotli_maximum_output_length=_MAX_STREAM,
        ascii85_maximum_output_length=_MAX_STREAM, stream_decoding_work_maximum_length=_MAX_EXPANDED,
        stream_parsing_work_maximum_count=300_000, xform_maximum_invocations_per_extraction=500,
    ), PdfReader(io.BytesIO(content), strict=True, xref_stream_maximum_entries=100_000) as reader:
        if reader.is_encrypted:
            raise _Invalid('不支持加密 PDF，请先解密后重试。')
        if len(reader.pages) > _MAX_PAGES:
            raise _Invalid('PDF 最多支持 100 页，请拆分后重试。')
        remaining = _MAX_EXPANDED
        for number, page in enumerate(reader.pages, 1):
            stream = page.get_contents()
            if stream is None:
                continue
            remaining -= len(stream.get_data())
            if remaining < 0:
                raise _Invalid('PDF 页面解压大小超限，请精简文档。')
            text = page.extract_text(visitor_text=check_text)
            # pypdf may catch visitor errors inside a form and return partial text.
            if visited > _MAX_CHARS:
                raise _Invalid(_CHAR_LIMIT)
            result.lines(text, page=number)


def extract(filename: str, content: bytes) -> list[dict]:
    """Return unique one-based locators and text, or raise a safe Chinese ValueError."""
    if not isinstance(content, bytes) or not content or len(content) > _MAX_INPUT:
        raise ValueError('请选择非空文件，文件大小不能超过 5 MiB。')
    ext = filename.rpartition('.')[2].lower() if isinstance(filename, str) and '.' in filename else ''
    if ext not in ('txt', 'md', 'docx', 'pdf'):
        raise ValueError('仅支持 TXT、Markdown（.md）、DOCX 和 PDF 文件。')
    result = _Passages()
    try:
        if ext == 'pdf':
            _pdf(content, result)
        elif ext == 'docx':
            _docx(content, result)
        else:
            result.lines(_plain(content))
    except _Invalid as exc:
        raise ValueError(str(exc)) from None
    except LimitReachedError:
        raise ValueError('PDF 解压大小或内部结构超限，请精简文档。') from None
    except Exception:  # noqa: BLE001 - redact third-party parser errors at the file boundary
        # Malformed files can trigger many parser-specific exceptions containing input bytes.
        raise ValueError(f'无法读取 {ext.upper()} 文件，请检查文件格式或重新导出。') from None
    if not result.items:
        raise ValueError('文档中没有可提取的文字。纯扫描件请先进行文字识别（OCR）。')
    return result.items
