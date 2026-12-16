# -*- coding: utf-8 -*-
'''Словарь ударений (RU): файл stress.txt, редактор, применение к тексту.

Формат словаря (как в Qwen Book TTS):
    слово=сло́во      # знак ударения U+0301 после гласной
    # строки с # — комментарии

Модели Silero v5 расставляют ударения автоматически, поэтому словарь
используется как ПЕРЕКРЫТИЕ: слова из словаря помечаются явным знаком
ударения (U+0301), а остальные слова отдаётся авто-ударению модели.
Флаг «+» после гласной (внутренний формат Silero) добавляется только
к словам, которых нет в словаре, если модель не трогает их сама —
это не нужно: авто-ударение работает само. Словарь просто подменяет
ударение в спорных словах.
'''
from __future__ import annotations

import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
STRESS_PATH = APP_DIR / 'stress.txt'

_WORD_RE = re.compile('[А-Яа-яЁё]+')
_CACHE = {'mtime': None, 'map': {}}


def parse_stress_text(text: str) -> dict:
    '''Разбор словаря: строки вида слово=сло́во, # — комментарий.'''
    out = {}
    for line in (text or '').splitlines():
        line = line.split('#', 1)[0].strip()
        if not line or '=' not in line:
            continue
        w, s = line.split('=', 1)
        w = w.strip().lower()
        s = s.strip()
        if w and s:
            out[w] = s
    return out


def stress_file_text() -> str:
    try:
        return STRESS_PATH.read_text(encoding='utf-8')
    except Exception:
        return ''


def _stress_map() -> dict:
    try:
        mt = STRESS_PATH.stat().st_mtime
    except OSError:
        _CACHE['mtime'] = None
        _CACHE['map'] = {}
        return _CACHE['map']
    if _CACHE['mtime'] != mt:
        try:
            _CACHE['map'] = parse_stress_text(STRESS_PATH.read_text(encoding='utf-8'))
        except Exception:
            _CACHE['map'] = {}
        _CACHE['mtime'] = mt
    return _CACHE['map']


def stress_count() -> int:
    return len(_stress_map())


def apply_stress(text: str) -> str:
    '''Заменить слова из словаря на формы с ударением (U+0301), сохраняя регистр.'''
    m = _stress_map()
    if not m or not text:
        return text

    def repl(mo):
        w = mo.group(0)
        v = m.get(w.lower())
        if not v:
            return w
        if len(w) > 1 and w.isupper():
            return v.upper()
        if w[:1].isupper() and v[:1].islower():
            return v[0].upper() + v[1:]
        return v

    return _WORD_RE.sub(repl, text)


def save_stress_text(text: str) -> int:
    '''Сохранить словарь; возвращает число записей.'''
    cnt = len(parse_stress_text(text))
    STRESS_PATH.write_text(text or '', encoding='utf-8')
    return cnt
