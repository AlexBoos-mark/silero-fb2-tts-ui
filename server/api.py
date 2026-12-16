# -*- coding: utf-8 -*-
'''FastAPI-приложение: REST API для интерфейса Silero FB2 TTS UI.'''
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from engine import audio, fb2, textproc
from engine.jobs import JobManager
from engine.models import model_list
from engine.stress import save_stress_text, stress_count, stress_file_text
from engine.tts import create_engine
from server import settings as st

APP_DIR = st.APP_DIR
WEB_DIR = APP_DIR / 'web'

RU_PREVIEW = 'Зимний вечер опустился на город. Снег тихо падал на крыши домов, и в окнах зажигались тёплые огни.'
EN_PREVIEW = 'The winter evening fell over the city. Snow fell softly on the rooftops, and warm lights appeared in the windows.'


class Runtime:
    def __init__(self, mock: bool = False):
        self.mock = mock
        self.settings = st.load()
        self.logs = []
        self._log_lock = threading.Lock()
        for k in ('workdir', 'models_dir', 'books_dir'):
            Path(self.settings[k]).mkdir(parents=True, exist_ok=True)
        self._dl_lock = threading.Lock()
        self.downloads = {}   # key -> {'running': bool, 'done': int, 'total': int, 'error': str}
        self.engine = create_engine(
            mock, self.settings['models_dir'],
            device=self.settings.get('device', 'auto'),
            threads=int(self.settings.get('threads', 0)),
            log=self.log,
            progress_cb=self._dl_progress,
        )
        self.jobs = JobManager(self)

    def log(self, s):
        line = time.strftime('%H:%M:%S') + '  ' + str(s)
        with self._log_lock:
            self.logs.append(line)
            if len(self.logs) > 300:
                del self.logs[:100]
        print('[engine] ' + str(s), flush=True)
        # Дублируем в файл, чтобы лог можно было открыть и прислать
        try:
            with open(APP_DIR / 'app.log', 'a', encoding='utf-8') as f:
                f.write(line + chr(10))
        except Exception:
            pass

    def write_log_file(self) -> str:
        '''Сохранить текущий журнал в workdir и вернуть путь к файлу.'''
        with self._log_lock:
            lines = list(self.logs)
        path = Path(self.settings['workdir']) / 'tts_log.txt'
        path.write_text(chr(10).join(lines), encoding='utf-8')
        return str(path)

    def _dl_progress(self, key: str, done: int, total: int):
        with self._dl_lock:
            d = self.downloads.setdefault(key, {'running': True, 'done': 0, 'total': 0, 'error': ''})
            d['done'] = done
            d['total'] = total


def _dir_size(p: Path) -> int:
    total = 0
    try:
        for f in p.rglob('*'):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                pass
    except Exception:
        pass
    return total


def model_status_list(rt: Runtime) -> list:
    out = []
    for spec in model_list():
        d = Path(rt.settings['models_dir']) / spec['url'].rsplit('/', 1)[-1]
        ready = d.exists()
        with rt._dl_lock:
            dl = dict(rt.downloads.get(spec['key']) or {})
        running = bool(dl.get('running'))
        total = dl.get('total') or 0
        done = dl.get('done') or 0
        pct = 100 if ready else (int(100.0 * done / total) if total else 0)
        out.append({
            'key': spec['key'], 'label': spec['label'], 'lang': spec['lang'],
            'size_mb': spec['size_mb'], 'note': spec['note'],
            'status': 'ready' if ready else ('downloading' if running else 'missing'),
            'progress': pct, 'error': dl.get('error', ''),
        })
    return out


def start_download(rt: Runtime, key: str):
    spec = next((s for s in model_list() if s['key'] == key), None)
    if spec is None:
        raise HTTPException(404, 'Неизвестная модель: ' + str(key))
    with rt._dl_lock:
        if (rt.downloads.get(key) or {}).get('running'):
            return
        rt.downloads[key] = {'running': True, 'done': 0, 'total': 0, 'error': ''}

    def work():
        try:
            rt.engine._download(key)
            with rt._dl_lock:
                rt.downloads[key] = {'running': False, 'done': 0, 'total': 0, 'error': ''}
        except Exception as e:
            with rt._dl_lock:
                rt.downloads[key] = {'running': False, 'done': 0, 'total': 0, 'error': str(e)}
            rt.log('Ошибка скачивания ' + key + ': ' + str(e))

    threading.Thread(target=work, daemon=True).start()


def list_books(rt: Runtime) -> list:
    out = []
    d = Path(rt.settings['books_dir'])
    if d.exists():
        for f in sorted(d.glob('*.fb2'), key=lambda x: -x.stat().st_mtime):
            out.append({'name': f.name, 'path': str(f), 'size': f.stat().st_size})
    return out


def engine_info(rt: Runtime) -> dict:
    e = rt.engine
    loaded = getattr(e, 'loaded', None)
    vram = None
    if not getattr(e, 'is_mock', True):
        try:
            import torch
            dev = getattr(e, '_dev', None)
            if dev and dev.startswith('cuda'):
                vram = round(torch.cuda.memory_allocated() / 1e9, 2)
        except Exception:
            vram = None
    busy = any(j.status in ('running', 'queued') for j in rt.jobs.jobs.values())
    return {'mock': bool(getattr(e, 'is_mock', False)), 'loaded': loaded,
            'device': getattr(e, '_dev', None), 'vram_gb': vram,
            'busy': busy, 'cuda': _cuda_info()}


def _cuda_info() -> dict:
    try:
        import torch
        if torch.cuda.is_available():
            return {'available': True, 'name': torch.cuda.get_device_name(0),
                    'vram_gb': round(torch.cuda.get_device_properties(0).total_memory / 1e9, 1),
                    'torch': torch.__version__}
        return {'available': False, 'torch': torch.__version__}
    except Exception as e:
        return {'available': False, 'error': str(e)}


def create_app(mock: bool = False) -> FastAPI:
    rt = Runtime(mock=mock)
    app = FastAPI(title='Silero FB2 TTS UI', docs_url=None, redoc_url=None)
    app.state.rt = rt

    @app.get('/')
    def index():
        return FileResponse(str(WEB_DIR / 'index.html'))

    @app.get('/api/bootstrap')
    def bootstrap():
        return {
            'settings': rt.settings, 'models': model_status_list(rt),
            'books': list_books(rt), 'jobs': rt.jobs.list(),
            'engine': engine_info(rt), 'stress_count': stress_count(),
            'app_dir': str(APP_DIR),
        }

    @app.get('/api/engine')
    def get_engine():
        return engine_info(rt)

    @app.get('/api/stress')
    def get_stress():
        return {'text': stress_file_text(), 'count': stress_count()}

    @app.put('/api/stress')
    def put_stress(body: dict):
        text = (body or {}).get('text') or ''
        try:
            cnt = save_stress_text(text)
        except Exception as e:
            raise HTTPException(500, 'Не удалось сохранить словарь: ' + str(e))
        return {'ok': True, 'count': cnt}

    @app.put('/api/settings')
    def put_settings(body: dict):
        old = dict(rt.settings)
        cur = st.save(body or {})
        rt.settings.update(cur)
        for k in ('workdir', 'books_dir'):
            try:
                Path(cur[k]).mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        need_restart = any(old.get(k) != cur.get(k) for k in ('models_dir', 'device', 'threads'))
        return {'settings': cur, 'need_restart': need_restart}

    # ----------------------------------------------------------------- книги
    @app.get('/api/books')
    def books():
        return list_books(rt)

    @app.post('/api/books/parse')
    def book_parse(body: dict):
        path = (body or {}).get('path') or ''
        if not path or not Path(path).exists():
            raise HTTPException(400, 'Файл не найден: ' + str(path))
        try:
            book = fb2.parse_fb2(path)
        except Exception as e:
            raise HTTPException(400, 'Не удалось разобрать FB2: ' + str(e))
        parts = fb2.split_parts(book, int(rt.settings.get('max_part_chars', 15000)))
        cps = float(rt.settings.get('chars_per_sec', 250.0))
        return {
            'path': path, 'title': book.title, 'author': book.author, 'lang': book.lang,
            'annotation': (book.annotation or '')[:400],
            'notes': len(book.notes), 'total_chars': book.chars,
            'chapters': [{'index': i + 1, 'title': c.title, 'chars': c.chars} for i, c in enumerate(book.chapters)],
            'parts': [{'index': p.index, 'title': p.title, 'chars': p.chars,
                       'duration_est': int(p.chars / cps)} for p in parts],
            'duration_est': int(book.chars / cps),
        }

    @app.post('/api/books/upload')
    async def book_upload(file: UploadFile = File(...)):
        name = os.path.basename(file.filename or 'book.fb2')
        if not name.lower().endswith('.fb2'):
            name = name + '.fb2'
        dst = Path(rt.settings['books_dir']) / name
        with open(dst, 'wb') as f:
            while True:
                chunk = await file.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        return {'path': str(dst), 'name': name}

    # ----------------------------------------------------------------- синтез
    @app.get('/api/models')
    def models():
        return model_status_list(rt)

    @app.get('/api/model-catalog')
    def model_catalog():
        return model_list()

    @app.post('/api/models/download')
    def models_download(body: dict):
        key = (body or {}).get('key')
        start_download(rt, key)
        return {'ok': True, 'models': model_status_list(rt)}

    @app.post('/api/preview')
    def preview(body: dict):
        model_key = (body or {}).get('model_key') or ''
        speaker = (body or {}).get('speaker') or ''
        text = (body or {}).get('text') or ''
        from engine.models import get_model
        try:
            spec = get_model(model_key)
        except KeyError:
            raise HTTPException(404, 'Модель не найдена: ' + str(model_key))
        if not speaker:
            speaker = spec.speakers[0][0]
        if not text:
            text = EN_PREVIEW if spec.lang == 'en' else RU_PREVIEW
        if spec.lang == 'ru' and rt.settings.get('use_stress_dict', True):
            from engine.stress import apply_stress
            text = apply_stress(text)
        if not rt.engine.is_ready(model_key):
            raise HTTPException(409, 'Модель ещё не скачана: ' + model_key)
        try:
            wav, sr = rt.engine.synthesize(
                model_key, text, speaker,
                sample_rate=int(rt.settings.get('sample_rate', 24000)),
                put_accent=bool(rt.settings.get('put_accent', True)),
                put_yo=bool(rt.settings.get('put_yo', True)),
                put_stress_homo=bool(rt.settings.get('put_stress_homo', True)),
                put_yo_homo=bool(rt.settings.get('put_yo_homo', True)),
            )
        except Exception as e:
            raise HTTPException(500, 'Ошибка синтеза: ' + str(e))
        mp3 = audio.encode_mp3_bytes(np.asarray(wav, dtype=np.float32), int(sr),
                                     int(rt.settings.get('mp3_bitrate', 96)))
        return Response(content=mp3, media_type='audio/mpeg')

    # ---------------------------------------------------------------- задания
    @app.post('/api/jobs')
    def job_create(body: dict):
        body = body or {}
        book_path = body.get('book_path')
        model_key = body.get('model_key')
        speaker = body.get('speaker')
        if not book_path or not Path(book_path).exists():
            raise HTTPException(400, 'Книга не найдена')
        from engine.models import get_model
        try:
            spec = get_model(model_key)
        except KeyError:
            raise HTTPException(400, 'Модель не найдена: ' + str(model_key))
        if not speaker or speaker not in [sp[0] for sp in spec.speakers]:
            raise HTTPException(400, 'Голос не найден в модели')
        if not rt.engine.is_ready(model_key):
            raise HTTPException(409, 'Модель ещё не скачана: ' + model_key)
        try:
            book = fb2.parse_fb2(book_path)
            title = book.title
            # Проверка языка сразу, не дожидаясь падения в воркере задания
            if spec.lang != book.lang:
                raise HTTPException(400, 'Модель ' + spec.key + ' (' + spec.lang + ') '
                                    'не подходит для книги на языке ' + book.lang)
        except HTTPException:
            raise
        except Exception:
            title = Path(book_path).stem
        speaker_name = dict(spec.speakers).get(speaker, speaker)
        job = rt.jobs.submit({'book_path': book_path, 'model_key': model_key,
                              'speaker': speaker, 'speaker_name': speaker_name,
                              'parts': body.get('parts')})
        job.book_title = title
        if 'overwrite' in body:
            job.settings_snapshot['overwrite'] = bool(body.get('overwrite'))
        return job.to_dict()

    @app.get('/api/jobs')
    def job_list():
        return rt.jobs.list()

    @app.get('/api/jobs/{jid}')
    def job_get(jid: str):
        j = rt.jobs.get(jid)
        if j is None:
            raise HTTPException(404, 'Задание не найдено')
        return j.to_dict()

    @app.delete('/api/jobs/{jid}')
    def job_delete(jid: str):
        ok, msg = rt.jobs.remove(jid)
        if not ok:
            raise HTTPException(404 if msg == 'Задание не найдено' else 409, msg)
        return {'ok': True}

    @app.post('/api/jobs/{jid}/cancel')
    def job_cancel(jid: str):
        ok = rt.jobs.cancel(jid)
        j = rt.jobs.get(jid)
        if j is None:
            raise HTTPException(404, 'Задание не найдено')
        return {'ok': ok, 'job': j.to_dict()}

    @app.get('/api/jobs/{jid}/audio/{index}')
    def job_audio(jid: str, index: int):
        j = rt.jobs.get(jid)
        if j is None:
            raise HTTPException(404, 'Задание не найдено')
        p = next((x for x in j.parts if int(x['index']) == int(index)), None)
        if not p:
            raise HTTPException(404, 'Часть не найдена')
        fp = Path(j.out_dir) / p['file']
        if not fp.exists():
            raise HTTPException(404, 'Файл ещё не готов')
        return FileResponse(str(fp), media_type='audio/mpeg', filename=p['file'])

    @app.post('/api/engine/unload')
    def engine_unload():
        busy = any(j.status in ('running', 'queued') for j in rt.jobs.jobs.values())
        if busy:
            raise HTTPException(409, 'Идёт озвучка — нельзя выгрузить модель')
        rt.engine.unload()
        return {'ok': True, 'engine': engine_info(rt)}

    # ----------------------------------------------------------------- прочее
    @app.post('/api/open')
    def open_path(body: dict):
        path = (body or {}).get('path') or ''
        p = Path(path)
        if not p.exists():
            raise HTTPException(404, 'Не найдено: ' + str(path))
        try:
            if os.name == 'nt':
                os.startfile(str(p))  # type: ignore
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', str(p)])
            else:
                subprocess.Popen(['xdg-open', str(p)])
        except Exception as e:
            raise HTTPException(500, str(e))
        return {'ok': True}

    @app.get('/api/log')
    def get_log():
        with rt._log_lock:
            return {'log': list(rt.logs)}

    @app.post('/api/log/open')
    def log_open():
        try:
            path = rt.write_log_file()
        except Exception as e:
            raise HTTPException(500, 'Не удалось сохранить журнал: ' + str(e))
        try:
            if os.name == 'nt':
                os.startfile(path)  # type: ignore
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', path])
            else:
                subprocess.Popen(['xdg-open', path])
        except Exception as e:
            raise HTTPException(500, str(e))
        return {'ok': True, 'path': path}

    if WEB_DIR.exists():
        app.mount('/static', StaticFiles(directory=str(WEB_DIR)), name='static')
    return app
