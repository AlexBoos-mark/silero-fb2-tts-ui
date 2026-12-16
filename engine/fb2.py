# -*- coding: utf-8 -*-
'''Разбор FB2 в структуру книги: главы -> блоки (абзацы), примечания, метаданные.'''
from __future__ import annotations

import base64
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

NOTE_OPEN = '\ue000'
NOTE_CLOSE = '\ue001'

SUPPORTED_LANGS = {'ru', 'en'}


@dataclass
class Block:
    text: str
    kind: str = 'p'


@dataclass
class Chapter:
    title: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def chars(self) -> int:
        return sum(len(b.text) for b in self.blocks)


@dataclass
class Part:
    index: int
    title: str
    chapter_title: str
    blocks: list[Block]
    chars: int
    sub: int = 0
    subs: int = 0


@dataclass
class Book:
    path: str
    title: str
    author: str
    lang: str
    annotation: str
    cover: bytes | None
    cover_mime: str
    chapters: list[Chapter] = field(default_factory=list)
    notes: dict[str, str] = field(default_factory=dict)

    @property
    def chars(self) -> int:
        return sum(ch.chars for ch in self.chapters)


def _tag(el) -> str:
    t = el.tag
    return t.split('}', 1)[-1] if '}' in t else t


def _children(el, name: str):
    return [c for c in el if _tag(c) == name]


def _child(el, name: str):
    for c in el:
        if _tag(c) == name:
            return c
    return None


def _load_root(path: str) -> ET.Element:
    data = Path(path).read_bytes()
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        pass
    m = re.search(rb'encoding=[\'"]([\w\-]+)[\'"]', data[:300])
    enc = m.group(1).decode('ascii', 'ignore') if m else 'utf-8'
    txt = data.decode(enc, errors='replace')
    txt = re.sub(r'<\?xml[^>]*\?>', '', txt, count=1)
    txt = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', txt)
    txt = re.sub(r'&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)', '&amp;', txt)
    return ET.fromstring(txt)


def _inline_text(el) -> str:
    out = []
    if el.text:
        out.append(el.text)
    for ch in el:
        t = _tag(ch)
        if t == 'image':
            pass
        elif t == 'a' and (ch.get('type') or '') == 'note':
            href = (ch.get('href') or '').lstrip('#')
            if href:
                out.append(NOTE_OPEN + href + NOTE_CLOSE)
        else:
            out.append(_inline_text(ch))
        if ch.tail:
            out.append(ch.tail)
    return ''.join(out)


def _blocks_from(el) -> list:
    blocks = []
    for ch in el:
        t = _tag(ch)
        if t == 'p':
            blocks.append(Block(_inline_text(ch), 'p'))
        elif t == 'subtitle':
            blocks.append(Block(_inline_text(ch), 'subtitle'))
        elif t == 'empty-line':
            blocks.append(Block('', 'empty'))
        elif t in ('epigraph', 'cite'):
            blocks.extend(_blocks_from(ch))
        elif t == 'poem':
            for sub in ch:
                st = _tag(sub)
                if st == 'stanza':
                    for v in sub:
                        vt = _tag(v)
                        if vt == 'v':
                            blocks.append(Block(_inline_text(v), 'verse'))
                        elif vt == 'empty-line':
                            blocks.append(Block('', 'empty'))
                elif st == 'title':
                    blocks.append(Block(_inline_text(sub), 'subtitle'))
                elif st == 'epigraph':
                    blocks.extend(_blocks_from(sub))
                elif st == 'text-author':
                    blocks.append(Block(_inline_text(sub), 'subtitle'))
        elif t == 'text-author':
            blocks.append(Block(_inline_text(ch), 'p'))
        elif t == 'table':
            for tr in ch:
                cells = []
                for td in tr:
                    if _tag(td) in ('td', 'th'):
                        s = _inline_text(td).strip()
                        if s:
                            cells.append(s)
                if cells:
                    blocks.append(Block('. '.join(cells) + '.', 'table'))
        elif t in ('title', 'section', 'annotation', 'image'):
            continue
        else:
            s = _inline_text(ch).strip()
            if s:
                blocks.append(Block(s, 'p'))
    return blocks


def _title_text(el) -> str:
    tt = _child(el, 'title')
    if tt is None:
        return ''
    parts = []
    for ch in tt:
        if _tag(ch) == 'p':
            s = _inline_text(ch).strip()
            if s:
                parts.append(s)
        elif ch.text and ch.text.strip():
            parts.append(ch.text.strip())
    return re.sub(r'\s+', ' ', ' '.join(parts)).strip()


def _collect_sections(section, path_titles: list, pending: list, out: list):
    title = _title_text(section)
    cur_path = path_titles + ([title] if title else [])
    own = pending + _blocks_from(section)
    has_text = any(b.kind != 'empty' and b.text.strip() for b in own)
    children = _children(section, 'section')
    if children:
        for i, c in enumerate(children):
            _collect_sections(c, cur_path, own if (i == 0 and has_text) else [], out)
    else:
        out.append(Chapter(' · '.join(cur_path), own))


def _walk_main_body(body, book_title: str, out: list):
    body_title = _title_text(body)
    prefix = [body_title] if (body_title and body_title != book_title) else []
    own = _blocks_from(body)
    pending = own if any(b.kind != 'empty' and b.text.strip() for b in own) else []
    sections = _children(body, 'section')
    if sections:
        for i, sec in enumerate(sections):
            _collect_sections(sec, prefix, pending if i == 0 else [], out)
    elif pending:
        out.append(Chapter(body_title or book_title, pending))


def _collect_notes(body, notes: dict):
    for sec in body.iter():
        if _tag(sec) != 'section':
            continue
        nid = sec.get('id') or ''
        blocks = _blocks_from(sec)
        text = ' '.join(b.text for b in blocks if b.text.strip())
        text = re.sub(r'\s+', ' ', text).strip()
        if nid and text:
            notes[nid] = text


def _detect_lang(text: str) -> str:
    cyr = len(re.findall(r'[А-Яа-яЁё]', text))
    lat = len(re.findall(r'[A-Za-z]', text))
    return 'ru' if cyr >= lat else 'en'


def _norm_lang(raw: str) -> str:
    raw = (raw or '').strip().lower().replace('_', '-')
    base = raw.split('-')[0]
    return base if base in SUPPORTED_LANGS else ''


def parse_fb2(path: str) -> Book:
    p = Path(path)
    root = _load_root(str(p))

    desc = _child(root, 'description')
    ti = _child(desc, 'title-info') if desc is not None else None

    title = ''
    author = ''
    lang_raw = ''
    annotation = ''
    cover_id = ''
    if ti is not None:
        bt = _child(ti, 'book-title')
        if bt is not None and bt.text:
            title = bt.text.strip()
        authors = []
        for a in _children(ti, 'author'):
            nm = []
            for k in ('first-name', 'middle-name', 'last-name'):
                e = _child(a, k)
                if e is not None and e.text and e.text.strip():
                    nm.append(e.text.strip())
            if nm:
                authors.append(' '.join(nm))
        author = ', '.join(authors)
        lg = _child(ti, 'lang')
        if lg is not None and lg.text:
            lang_raw = lg.text
        ann = _child(ti, 'annotation')
        if ann is not None:
            annotation = ' '.join(b.text.strip() for b in _blocks_from(ann) if b.text.strip())
        cp = _child(ti, 'coverpage')
        if cp is not None:
            im = _child(cp, 'image')
            if im is not None:
                href = ''
                for k, v in im.attrib.items():
                    if k.endswith('}href') or k == 'href':
                        href = v
                cover_id = href.lstrip('#')

    cover, cover_mime = None, ''
    binary = {}
    for el in root:
        if _tag(el) == 'binary':
            binary[(el.get('id') or '').strip()] = (el.text or '', el.get('content-type') or '')
    if cover_id and cover_id in binary:
        b64, mime = binary[cover_id]
        try:
            cover = base64.b64decode(re.sub(r'\s+', '', b64))
            cover_mime = mime or 'image/jpeg'
        except Exception:
            cover, cover_mime = None, ''

    bodies = _children(root, 'body')
    main_bodies = [b for b in bodies if (b.get('name') or '') in ('', 'main')]
    notes_bodies = [b for b in bodies if (b.get('name') or '') == 'notes']

    notes = {}
    for nb in notes_bodies:
        _collect_notes(nb, notes)

    if not title:
        title = p.stem

    chapters = []
    for mb in main_bodies:
        _walk_main_body(mb, title, chapters)

    cleaned = []
    for ch in chapters:
        if ch.chars == 0 and not ch.title:
            continue
        if not ch.title:
            ch.title = 'Раздел ' + str(len(cleaned) + 1)
        cleaned.append(ch)
    if not cleaned:
        cleaned = [Chapter(title, [Block(annotation or title, 'p')])]

    probe = ' '.join(b.text for c in cleaned[:2] for b in c.blocks[:200])
    lang = _norm_lang(lang_raw) or _detect_lang(probe)

    return Book(
        path=str(p), title=title, author=author, lang=lang, annotation=annotation,
        cover=cover, cover_mime=cover_mime, chapters=cleaned, notes=notes,
    )


def split_parts(book: Book, max_chars: int = 15000) -> list:
    '''Одна глава = одна часть, если не длиннее max_chars; иначе делится по абзацам.'''
    parts = []
    idx = 0
    for ch in book.chapters:
        blocks = [b for b in ch.blocks if b.kind == 'empty' or b.text.strip()]
        norm = []
        for b in blocks:
            if b.kind == 'empty' and (not norm or norm[-1].kind == 'empty'):
                continue
            norm.append(b)
        while norm and norm[-1].kind == 'empty':
            norm.pop()
        blocks = norm
        total = sum(len(b.text) for b in blocks)
        ctitle = ch.title or 'Раздел'
        if max_chars <= 0 or total <= max_chars:
            idx += 1
            parts.append(Part(idx, ctitle, ctitle, blocks, total))
            continue
        n = math.ceil(total / max_chars)
        chunks = []
        for _try in range(10):
            target = math.ceil(total / n)
            chunks = []
            cur = []
            cur_len = 0
            for b in blocks:
                cur.append(b)
                cur_len += len(b.text)
                if cur_len >= target and len(chunks) < n - 1:
                    chunks.append(cur)
                    cur, cur_len = [], 0
            if cur:
                chunks.append(cur)
            if len(chunks) <= n:
                break
            n = len(chunks)
        for i, cbl in enumerate(chunks, 1):
            idx += 1
            parts.append(Part(
                idx, ctitle + ' (' + str(i) + ' из ' + str(len(chunks)) + ')', ctitle, cbl,
                sum(len(b.text) for b in cbl), sub=i, subs=len(chunks),
            ))
    return parts
