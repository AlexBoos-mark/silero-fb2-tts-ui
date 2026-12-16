# -*- coding: utf-8 -*-
'''Движок синтеза Silero: загрузка .pt/.jit моделей, кэш, GPU/CPU, mock.

Модели Silero грузятся двумя способами:
  - torch.package.PackageImporter(...).load_pickle('tts_models', 'model')  — v3/v4/v5 .pt
  - torch.jit.load(...)                                                     — .jit
Оба варианта работают полностью локально (standalone), без torch.hub.
'''
from __future__ import annotations

import gc
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

from .models import get_model


class MockEngine:
    '''Заглушка для тестов пайплайна без моделей: тона вместо речи.'''

    sr = 24000
    is_mock = True

    def __init__(self, log=None):
        self._log = log or (lambda s: None)
        self.loaded = 'mock'

    def synthesize(self, text, lang='ru', speaker='xenia', sample_rate=24000,
                   put_accent=False, put_yo=False, put_stress_homo=False, put_yo_homo=False):
        dur = max(0.3, len(text) / 14.0)
        n = max(1, int(dur * self.sr))
        tt = np.arange(n, dtype=np.float32) / self.sr
        freq = 110.0 + (sum(map(ord, str(text))) % 120)
        env = 0.55 + 0.45 * np.sin(2 * np.pi * 3.0 * tt)
        wav = (0.22 * np.sin(2 * np.pi * freq * tt) * env).astype(np.float32)
        return wav, self.sr

    def unload(self):
        self.loaded = 'mock'


class SileroEngine:
    def __init__(self, models_dir: str, device: str = 'auto', threads: int = 0,
                 log=None, progress_cb=None):
        self.models_dir = Path(models_dir)
        self.device_pref = (device or 'auto').lower()
        self.threads = int(threads or 0)
        self._log = log or (lambda s: None)
        self._progress = progress_cb or (lambda k, done, total: None)
        self.lock = threading.RLock()
        self._models = {}      # key -> загруженная модель
        self._torch = None
        self._dev = None
        self.loaded = None     # ключ последней загруженной модели
        self.is_mock = False

    # ------------------------------------------------------------- внутреннее
    def _import_torch(self):
        if self._torch is None:
            import torch
            torch.set_grad_enabled(False)
            self._torch = torch
        return self._torch

    def _resolve_device(self) -> str:
        torch = self._import_torch()
        pref = self.device_pref
        if pref.startswith('cuda'):
            if torch.cuda.is_available():
                return pref if ':' in pref else 'cuda:0'
            self._log('CUDA запрошена, но недоступна — переключаюсь на CPU')
            return 'cpu'
        if pref == 'auto':
            if torch.cuda.is_available():
                d = 'cuda:0'
                try:
                    self._log('Устройство: ' + d + ' (' + torch.cuda.get_device_name(0) + ')')
                except Exception:
                    pass
                return d
            return 'cpu'
        return 'cpu'

    def _ensure_device(self):
        if self._dev is None:
            self._dev = self._resolve_device()
            torch = self._torch
            if self._dev == 'cpu' and self.threads > 0:
                try:
                    torch.set_num_threads(self.threads)
                    self._log('Потоки CPU: ' + str(self.threads))
                except Exception:
                    pass
        return self._dev

    def model_path(self, key: str) -> Path:
        spec = get_model(key)
        return self.models_dir / spec.filename

    def is_ready(self, key: str) -> bool:
        return self.model_path(key).exists()

    def _download(self, key: str):
        spec = get_model(key)
        dst = self.model_path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + '.part')
        self._log('Скачиваю модель ' + spec.filename + ' (' + str(spec.size_mb) + ' МБ)...')

        def hook(blocks, bsize, total):
            self._progress(key, min(blocks * bsize, total), total)

        urllib.request.urlretrieve(spec.url, str(tmp), reporthook=hook)
        tmp.replace(dst)
        self._log('Модель скачана: ' + spec.filename)

    def _load(self, key: str):
        '''Загрузить модель на устройство (скачивает при необходимости).'''
        if key in self._models:
            return self._models[key]
        spec = get_model(key)
        torch = self._import_torch()
        dev = self._ensure_device()
        path = self.model_path(key)
        if not path.exists():
            self._download(key)
        self._log('Загружаю ' + spec.label + ' на ' + dev + ' ...')
        t0 = time.time()
        if path.suffix == '.jit':
            model = torch.jit.load(str(path), map_location=dev)
        else:
            model = torch.package.PackageImporter(str(path)).load_pickle('tts_models', 'model')
        model.to(torch.device(dev))
        # У v5.6 обёртка TTSModelMultiAcc_v3 — не nn.Module, метода eval() нет;
        # внутренние jit-модели уже в eval-режиме. Вызываем только если есть.
        if hasattr(model, 'eval'):
            model.eval()
        self._models[key] = model
        self.loaded = key
        self._log('Модель загружена за ' + str(round(time.time() - t0, 1)) + ' с')
        return model

    # ---------------------------------------------------------------- публичное
    def synthesize(self, key: str, text, speaker, sample_rate=24000,
                   put_accent=False, put_yo=False,
                   put_stress_homo=False, put_yo_homo=False):
        '''Синтез одного куска текста. Возвращает (wav float32, sample_rate).'''
        with self.lock:
            model = self._load(key)
            kwargs = {}
            spec = get_model(key)
            if spec.auto_stress:
                kwargs = {
                    'put_accent': bool(put_accent),
                    'put_yo': bool(put_yo),
                    'put_stress_homo': bool(put_stress_homo),
                    'put_yo_homo': bool(put_yo_homo),
                }
            # У разных моделей разный набор аргументов apply_tts (у v4 нет
            # put_stress_homo/put_yo_homo) — передаём только поддерживаемые.
            try:
                import inspect
                params = inspect.signature(model.apply_tts).parameters
                kwargs = {k: v for k, v in kwargs.items() if k in params}
            except (TypeError, ValueError):
                pass
            if sample_rate not in spec.sample_rates:
                sample_rate = spec.sample_rates[-1]
            audio = model.apply_tts(text=text, speaker=speaker,
                                    sample_rate=int(sample_rate), **kwargs)
            wav = np.asarray(audio, dtype=np.float32)
            if wav.ndim > 1:
                wav = wav.reshape(-1)
            return wav, int(sample_rate)

    def unload(self):
        with self.lock:
            self._models = {}
            self.loaded = None
            gc.collect()
            try:
                if self._torch is not None and self._torch.cuda.is_available():
                    self._torch.cuda.empty_cache()
            except Exception:
                pass


def create_engine(mock: bool, models_dir: str, device: str = 'auto',
                  threads: int = 0, log=None, progress_cb=None):
    if mock:
        return MockEngine(log)
    return SileroEngine(models_dir, device=device, threads=threads,
                        log=log, progress_cb=progress_cb)
