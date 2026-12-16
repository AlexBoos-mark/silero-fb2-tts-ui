# -*- coding: utf-8 -*-
'''Очистка текста, предложения, чанки, батчи.'''
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .fb2 import NOTE_CLOSE, NOTE_OPEN, Part
from .stress import apply_stress

_NOTE_RE = re.compile(NOTE_OPEN + '([^' + NOTE_CLOSE + ']+)' + NOTE_CLOSE)
_SPACE_RE = re.compile(r'\s+')

_ABBR = set('''т е к д п н ч г гг в вв см ср напр др им проф акад доц кв ул стр рис табл гл ст руб коп тыс млн млрд сек мин мм км кг шт обл респ гор пгт ж р англ нем франц лат греч тт оо ао зао нии оао'''.split())

_RU_NORM = [
    (re.compile(r'(?<![А-Яа-яA-Za-z])т\.\s?е\.'), 'то есть'),
    (re.compile(r'(?<![А-Яа-яA-Za-z])т\.\s?к\.'), 'так как'),
    (re.compile(r'(?<![А-Яа-яA-Za-z])т\.\s?д\.'), 'так далее'),
    (re.compile(r'(?<![А-Яа-яA-Za-z])т\.\s?п\.'), 'тому подобное'),
    (re.compile(r'(?<![А-Яа-яA-Za-z])т\.\s?ч\.'), 'так что'),
    (re.compile(r'(?<![А-Яа-яA-Za-z])н\.\s?э\.'), 'нашей эры'),
]

_PUNCT_END = re.compile(r'[.!?…]+[»”"\')]\]]*')

_EST_CPS = 250.0  # знаков в секунду (оценка длительности, Silero)


def estimate_seconds(chars: int, cps: float = _EST_CPS) -> float:
    return chars / max(1.0, cps)


def clean(s: str) -> str:
    if not s:
        return ''
    s = s.replace('\u00a0', ' ').replace('\u202f', ' ').replace('\u2009', ' ')
    s = s.replace('\u00ad', '')
    # Silero трактует **...** как разметку эмфазы и падает на нестандартной;
    # одиночные * и | в её алфавите тоже отсутствуют. Из FB2 разметка нам
    # не нужна — убираем все звёздочки и палки, читаем обычным тоном.
    if '*' in s or '|' in s:
        s = s.replace('*', '').replace('|', '')
    s = _SPACE_RE.sub(' ', s)
    return s.strip()


def normalize(s: str) -> str:
    for rx, rep in _RU_NORM:
        s = rx.sub(rep, s)
    return s


def split_sentences(text: str) -> list:
    res = []
    start = 0
    n = len(text)
    for m in _PUNCT_END.finditer(text):
        end = m.end()
        if end < n and not text[end].isspace():
            continue
        before = text[start:m.start()]
        tm = re.search(r'([A-Za-zА-Яа-яЁё0-9]+)$', before)
        tok = tm.group(1).lower() if tm else ''
        punct = m.group(0)
        is_abbr = (tok in _ABBR) or (len(tok) == 1 and tok.isalpha()) or (tok.isdigit() and len(tok) <= 4)
        if '.' in punct and is_abbr and end < n:
            continue
        seg = text[start:end].strip()
        if seg:
            res.append(seg)
        start = end
        while start < n and text[start].isspace():
            start += 1
    tail = text[start:].strip()
    if tail:
        res.append(tail)
    return res


def split_long(s: str, max_chars: int) -> list:
    if len(s) <= max_chars:
        return [s]
    parts = []
    rest = s
    delims = ('; ', ': ', ', ', ' — ', ' - ', ' ')
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = -1
        for d in delims:
            i = window.rfind(d)
            if i > max_chars * 0.4:
                cut = i + len(d)
                break
        if cut <= 0:
            cut = window.rfind(' ')
            if cut <= 0:
                cut = max_chars
        parts.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        parts.append(rest)
    return [p for p in parts if p]


def chunk_sentences(text: str, max_chars: int) -> list:
    chunks = []
    buf = ''
    for sent in split_sentences(text):
        for piece in split_long(sent, max_chars):
            if not buf:
                buf = piece
            elif len(buf) + 1 + len(piece) <= max_chars:
                buf = buf + ' ' + piece
            else:
                chunks.append(buf)
                buf = piece
    if buf:
        chunks.append(buf)
    return chunks


@dataclass
class Chunk:
    text: str
    pause_ms: int = 220
    rate: float = 1.0
    kind: str = 'text'


def build_chunks(part: Part, notes: dict, max_chars: int = 300, pause_sentence_ms: int = 220,
                 pause_paragraph_ms: int = 650, pause_verse_ms: int = 500,
                 read_titles: bool = True, notes_enabled: bool = True,
                 notes_rate: float = 1.1, notes_prefix: str = 'Примечание!',
                 stress: bool = False) -> list:
    out: list = []
    if read_titles and part.sub in (0, 1) and part.chapter_title:
        t = normalize(clean(part.chapter_title))
        if stress:
            t = apply_stress(t)
        if t:
            out.append(Chunk(t, pause_paragraph_ms, 1.0, 'title'))
    for b in part.blocks:
        if b.kind == 'empty':
            if out:
                out[-1].pause_ms += pause_paragraph_ms
            continue
        raw = clean(b.text)
        if not raw:
            continue
        base_pause = pause_paragraph_ms if b.kind in ('p', 'subtitle', 'table') else pause_verse_ms
        segs = []
        pos = 0
        for m in _NOTE_RE.finditer(raw):
            if m.start() > pos:
                segs.append(('text', raw[pos:m.start()]))
            segs.append(('note', m.group(1)))
            pos = m.end()
        if pos < len(raw):
            segs.append(('text', raw[pos:]))
        if not segs:
            continue
        block_chunks = []
        for kind, val in segs:
            if kind == 'text':
                txt = normalize(val.strip())
                if stress:
                    txt = apply_stress(txt)
                if not txt:
                    continue
                for ch in chunk_sentences(txt, max_chars):
                    block_chunks.append(Chunk(ch, pause_sentence_ms, 1.0, 'text'))
            else:
                if not notes_enabled:
                    continue
                ntext = clean(notes.get(val, ''))
                if not ntext:
                    continue
                ntxt = normalize((notes_prefix + ' ' + ntext).strip())
                if stress:
                    ntxt = apply_stress(ntxt)
                for ch in chunk_sentences(ntxt, max_chars):
                    block_chunks.append(Chunk(ch, pause_sentence_ms, notes_rate, 'note'))
        if block_chunks:
            block_chunks[-1].pause_ms = base_pause
            out.extend(block_chunks)
    return out


def make_batches(chunks: list, batch_size: int = 4) -> list:
    bs = max(1, int(batch_size))
    return [chunks[i:i + bs] for i in range(0, len(chunks), bs)]
