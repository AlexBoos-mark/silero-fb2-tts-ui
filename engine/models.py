# -*- coding: utf-8 -*-
'''Каталог моделей Silero TTS: URL, голоса, возможности.

Модели скачиваются по прямым ссылкам с models.silero.ai и грузятся
через torch.package (standalone) или torch.jit — без torch.hub.
'''
from __future__ import annotations

BASE = 'https://models.silero.ai/models/tts'


class ModelSpec:
    def __init__(self, key, label, lang, url, speakers, auto_stress=False,
                 sample_rates=(8000, 24000, 48000), size_mb=0, note=''):
        self.key = key
        self.label = label
        self.lang = lang            # 'ru' | 'en'
        self.url = url
        self.speakers = speakers    # список имён голосов
        self.auto_stress = auto_stress
        self.sample_rates = list(sample_rates)
        self.size_mb = size_mb
        self.note = note

    @property
    def filename(self) -> str:
        return self.url.rsplit('/', 1)[-1]

    def to_dict(self) -> dict:
        return {
            'key': self.key, 'label': self.label, 'lang': self.lang,
            'speakers': list(self.speakers), 'auto_stress': self.auto_stress,
            'sample_rates': list(self.sample_rates), 'size_mb': self.size_mb,
            'note': self.note, 'url': self.url,
        }


RU_SPEAKERS = [
    ('aidar', 'Айдар (мужской)'),
    ('baya', 'Бая (женский)'),
    ('kseniya', 'Ксения (женский)'),
    ('xenia', 'Ксения-2 (женский)'),
    ('eugene', 'Евгений (мужской)'),
]

EN_SPEAKERS = [('en_' + str(i), 'Голос ' + str(i)) for i in range(118)]


MODELS = [
    ModelSpec(
        key='v5_6_ru',
        label='Silero v5.6 RU — ударения, гомографы, вопросы',
        lang='ru',
        url=BASE + '/ru/v5_6_ru.pt',
        speakers=RU_SPEAKERS,
        auto_stress=True,
        size_mb=141,
        note='Лучшая русская модель: автоматические ударения и гомографы',
    ),
    ModelSpec(
        key='v5_ru',
        label='Silero v5 RU — ударения, гомографы',
        lang='ru',
        url=BASE + '/ru/v5_ru.pt',
        speakers=RU_SPEAKERS,
        auto_stress=True,
        size_mb=139,
        note='Базовая v5 без поддержки вопросов',
    ),
    ModelSpec(
        key='v4_ru',
        label='Silero v4 RU — лёгкая, ударения',
        lang='ru',
        url=BASE + '/ru/v4_ru.pt',
        speakers=RU_SPEAKERS + [('random', 'Случайный')],
        auto_stress=True,
        sample_rates=(8000, 24000, 48000),
        size_mb=38,
        note='Лёгкая и быстрая, меньше голосов',
    ),
    ModelSpec(
        key='v3_en',
        label='Silero v3 EN — 118 английских голосов',
        lang='en',
        url=BASE + '/en/v3_en.pt',
        speakers=EN_SPEAKERS,
        auto_stress=False,
        size_mb=55,
        note='Английский: 118 голосов en_0..en_117',
    ),
]

MODEL_MAP = {m.key: m for m in MODELS}


def get_model(key: str) -> ModelSpec:
    m = MODEL_MAP.get(key)
    if m is None:
        raise KeyError('Неизвестная модель: ' + str(key))
    return m


def model_list() -> list:
    return [m.to_dict() for m in MODELS]
