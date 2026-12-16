# -*- coding: utf-8 -*-
'''Настройки приложения (settings.json в корне проекта).'''
from __future__ import annotations

import json
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
SETTINGS_FILE = Path(os.environ.get('SF_TTS_SETTINGS') or (APP_DIR / 'settings.json'))

DEFAULTS = {
    'workdir': str(APP_DIR / 'output'),
    'models_dir': str(APP_DIR / 'models'),
    'books_dir': str(APP_DIR / 'books'),
    'max_part_chars': 15000,
    'chunk_chars': 500,
    'pause_sentence_ms': 220,
    'pause_paragraph_ms': 650,
    'pause_verse_ms': 500,
    'mp3_bitrate': 96,
    'sample_rate': 24000,
    'speed': 1.0,
    'chars_per_sec': 250.0,
    'read_titles': True,
    'notes_enabled': True,
    'notes_prefix': 'Примечание!',
    'overwrite': False,
    'device': 'auto',
    'threads': 0,
    'put_accent': True,
    'put_yo': True,
    'put_stress_homo': True,
    'put_yo_homo': True,
    'use_stress_dict': True,
    'ui_lang': 'ru',
}


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        if SETTINGS_FILE.exists():
            saved = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
            if isinstance(saved, dict):
                for k, v in saved.items():
                    if k in DEFAULTS:
                        data[k] = v
    except Exception:
        pass
    return data


def save(data: dict) -> dict:
    cur = load()
    for k, v in (data or {}).items():
        if k in DEFAULTS:
            cur[k] = v
    SETTINGS_FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding='utf-8')
    return cur
