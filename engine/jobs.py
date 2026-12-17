# -*- coding: utf-8 -*-
'''Задания озвучки: разбор книги, части, прогресс, отмена, докачка.'''
from __future__ import annotations

import json
import queue
import re
import threading
import time
import traceback
import uuid
from pathlib import Path

import numpy as np

from . import audio, fb2, textproc
from .models import get_model
from .stress import apply_stress, stress_count

_BAD_FS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str, max_len: int = 80) -> str:
    s = _BAD_FS.sub('_', name or '').strip().strip('.')
    s = re.sub(r'\s+', ' ', s)
    return (s[:max_len].rstrip() or 'book')


def _load_json(p: Path):
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _save_json(p: Path, data):
    try:
        tmp = p.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
        tmp.replace(p)
    except Exception:
        pass


class Job:
    def __init__(self, jid: str, req: dict, settings: dict):
        self.id = jid
        self.book_path = req.get('book_path', '')
        self.model_key = req.get('model_key', '')
        self.speaker = req.get('speaker', '')
        self.speaker_name = req.get('speaker_name', '')
        self.parts_wanted = req.get('parts')
        self.status = 'queued'
        self.created = time.time()
        self.started = None
        self.finished = None
        self.book_title = ''
        self.book_author = ''
        self.lang = ''
        self.total_chars = 0
        self.done_chars = 0
        self.current_part = None
        self.parts = []
        self.log = []
        self.error = ''
        self.message = 'В очереди'
        self.out_dir = ''
        self.cancel_requested = False
        self.settings_snapshot = dict(settings)
        self._samples = []
        self._lock = threading.Lock()

    def add_log(self, s: str):
        with self._lock:
            self.log.append(time.strftime('%H:%M:%S') + '  ' + str(s))
            if len(self.log) > 400:
                del self.log[:100]

    def sample(self):
        now = time.time()
        self._samples.append((now, self.done_chars))
        while len(self._samples) > 2 and now - self._samples[1][0] > 30:
            self._samples.pop(0)

    def speed(self) -> float:
        if not self._samples or not self.started:
            return 0.0
        t0, d0 = self._samples[0]
        t1, d1 = self._samples[-1]
        dt = t1 - t0
        if dt < 1.0 or d1 <= d0:
            el = time.time() - self.started
            return (self.done_chars / el) if el > 1 else 0.0
        return (d1 - d0) / dt

    def to_dict(self) -> dict:
        now = time.time()
        prog = (self.done_chars / self.total_chars) if self.total_chars else 0.0
        if self.status == 'done':
            prog = 1.0
        sp = self.speed()
        eta = None
        if self.status == 'running' and sp > 0 and self.total_chars > self.done_chars:
            eta = int((self.total_chars - self.done_chars) / sp)
        elapsed = int((self.finished or now) - self.started) if self.started else 0
        with self._lock:
            log = list(self.log)
        return {
            'id': self.id, 'status': self.status, 'message': self.message, 'error': self.error,
            'book_path': self.book_path, 'book_title': self.book_title, 'book_author': self.book_author,
            'lang': self.lang, 'model_key': self.model_key,
            'speaker': self.speaker, 'speaker_name': self.speaker_name,
            'total_chars': self.total_chars, 'done_chars': self.done_chars,
            'progress': round(min(1.0, max(0.0, prog)), 4), 'speed_cps': round(sp, 1),
            'eta_s': eta, 'elapsed_s': elapsed, 'current_part': self.current_part,
            'parts': self.parts, 'log': log, 'out_dir': self.out_dir,
            'created': self.created, 'started': self.started, 'finished': self.finished,
        }


class JobManager:
    def __init__(self, runtime):
        self.rt = runtime
        self.jobs = {}
        self._q = queue.Queue()
        self._t = threading.Thread(target=self._worker, name='job-worker', daemon=True)
        self._t.start()

    def submit(self, req: dict) -> Job:
        jid = uuid.uuid4().hex[:8]
        job = Job(jid, req, self.rt.settings)
        self.jobs[jid] = job
        self._q.put(jid)
        return job

    def get(self, jid: str):
        return self.jobs.get(jid)

    def list(self) -> list:
        items = [j.to_dict() for j in self.jobs.values()]
        pos = 0
        for d in items:
            if d.get('status') == 'queued':
                pos += 1
                d['queue_pos'] = pos
        return items

    def remove(self, jid: str):
        j = self.jobs.get(jid)
        if j is None:
            return False, 'Задание не найдено'
        if j.status == 'running':
            return False, 'Идёт озвучка — сначала остановите задание'
        if j.status == 'queued':
            j.cancel_requested = True
        self.jobs.pop(jid, None)
        return True, ''

    def cancel(self, jid: str) -> bool:
        j = self.jobs.get(jid)
        if not j or j.status not in ('queued', 'running'):
            return False
        j.cancel_requested = True
        j.message = 'Останавливаю...'
        return True

    def _worker(self):
        while True:
            jid = self._q.get()
            job = self.jobs.get(jid)
            if job is None or job.cancel_requested:
                if job is not None:
                    job.status = 'cancelled'
                    job.message = 'Отменено'
                    job.finished = time.time()
                continue
            try:
                self._run(job)
            except Exception as e:
                job.status = 'error'
                job.error = str(e)
                job.message = 'Ошибка'
                job.finished = time.time()
                job.add_log('ОШИБКА: ' + str(e))
                job.add_log(traceback.format_exc()[-1500:])

    def _run(self, job: Job):
        rt = self.rt
        s = job.settings_snapshot
        job.status = 'running'
        job.started = time.time()
        job.message = 'Разбор книги...'
        job.add_log('Книга: ' + str(job.book_path))

        book = fb2.parse_fb2(job.book_path)
        job.book_title = book.title
        job.book_author = book.author
        job.lang = book.lang
        job.add_log('Книга: ' + book.title + ' / ' + (book.author or 'автор не указан') + ' / язык: ' + book.lang)

        try:
            spec = get_model(job.model_key)
        except KeyError as e:
            raise RuntimeError(str(e))
        if spec.lang != book.lang:
            raise RuntimeError('Модель ' + spec.key + ' (' + spec.lang + ') не подходит для книги на языке ' + book.lang)
        if job.speaker not in [sp[0] for sp in spec.speakers]:
            raise RuntimeError('Голос не найден в модели: ' + str(job.speaker))

        parts = fb2.split_parts(book, int(s.get('max_part_chars', 15000)))
        if job.parts_wanted is not None:
            wanted = set(int(i) for i in job.parts_wanted)
            parts = [p for p in parts if p.index in wanted]
        if not parts:
            raise RuntimeError('Нет частей для озвучки')

        out_dir = Path(s.get('workdir', '.')) / safe_name(book.title)
        out_dir.mkdir(parents=True, exist_ok=True)
        job.out_dir = str(out_dir)
        state_path = out_dir / 'state.json'
        state = _load_json(state_path)
        if state.get('model_key') != job.model_key or state.get('speaker') != job.speaker:
            state = {'model_key': job.model_key, 'speaker': job.speaker, 'parts': {}}
        state['model_key'] = job.model_key
        state['speaker'] = job.speaker
        state['speaker_name'] = job.speaker_name
        state['book'] = book.title
        state.setdefault('parts', {})

        cps = float(s.get('chars_per_sec', 250.0))
        job.parts = []
        for p in parts:
            fname = 'part_%03d.mp3' % p.index
            done = False
            st = state['parts'].get(str(p.index)) or {}
            if (not s.get('overwrite')) and st.get('status') == 'done' and (out_dir / fname).exists():
                done = True
            job.parts.append({
                'index': p.index, 'title': p.title, 'chars': p.chars,
                'duration_est': int(p.chars / cps),
                'status': 'done' if done else 'pending',
                'file': fname, 'done_chars': p.chars if done else 0,
            })
            if done:
                job.done_chars += p.chars
        job.total_chars = sum(p.chars for p in parts)
        job.add_log('Частей: ' + str(len(parts)) + ', знаков: ' + str(job.total_chars) +
                    ', оценка звучания: ' + str(max(1, round(job.total_chars / cps / 60))) + ' мин')

        use_dict = bool(s.get('use_stress_dict', True)) and book.lang == 'ru'
        if spec.auto_stress:
            if use_dict:
                job.add_log('Ударения: авто (модель) + словарь (' + str(stress_count()) + ' слов)')
            else:
                job.add_log('Ударения: автоматические (модель)')
        elif use_dict:
            job.add_log('Ударения: словарь (' + str(stress_count()) + ' слов) — модель без авто-ударений')

        sr_model = int(s.get('sample_rate', 24000))
        speed = float(s.get('speed', 1.0))

        for i, part in enumerate(parts):
            jp = job.parts[i]
            if jp['status'] == 'done':
                continue
            if job.cancel_requested:
                break
            job.current_part = part.index
            job.message = 'Часть ' + str(part.index) + ' из ' + str(len(parts)) + ': ' + part.title
            jp['status'] = 'running'
            job.add_log('Часть ' + str(part.index) + ': ' + part.title + ' (' + str(part.chars) + ' зн.)')

            chunks = textproc.build_chunks(
                part, book.notes,
                max_chars=int(s.get('chunk_chars', 500)),
                pause_sentence_ms=int(s.get('pause_sentence_ms', 220)),
                pause_paragraph_ms=int(s.get('pause_paragraph_ms', 650)),
                pause_verse_ms=int(s.get('pause_verse_ms', 500)),
                read_titles=bool(s.get('read_titles', True)),
                notes_enabled=bool(s.get('notes_enabled', True)),
                notes_rate=1.0,
                notes_prefix=str(s.get('notes_prefix', 'Примечание!')),
                stress=use_dict,
            )
            fname = jp['file']
            final_path = out_dir / fname
            tmp_path = out_dir / (fname + '.tmp')
            writer = None
            sr_out = audio.pick_mp3_rate(sr_model)
            try:
                for c in chunks:
                    if job.cancel_requested:
                        break
                    # чанк без единой буквы (напр. '— ???') модель роняет
                    # пустым ValueError — пропускаем
                    if not any(ch.isalpha() for ch in c.text):
                        continue
                    try:
                        wav, sr = rt.engine.synthesize(
                            job.model_key, c.text, job.speaker,
                            sample_rate=sr_model,
                            put_accent=bool(s.get('put_accent', True)),
                            put_yo=bool(s.get('put_yo', True)),
                            put_stress_homo=bool(s.get('put_stress_homo', True)),
                            put_yo_homo=bool(s.get('put_yo_homo', True)),
                        )
                    except ValueError as ve:
                        # пустой ValueError — модель не смогла очистить текст
                        # чанка (только @-ники, пунктуация). Пропускаем чанк
                        # и продолжаем книгу — одна строка не должна ронять
                        # всё задание.
                        if not str(ve).strip():
                            job.add_log('Пропущен чанк, который модель не смогла '
                                        'прочитать: ' + c.text[:60])
                            continue
                        raise
                    if writer is None:
                        sr_out = audio.pick_mp3_rate(sr)
                        writer = audio.Mp3Writer(str(tmp_path), sr_out, int(s.get('mp3_bitrate', 96)))
                    w = np.asarray(wav, dtype=np.float32)
                    if sr != sr_out:
                        w = audio.resample_to(w, sr, sr_out)
                    if abs(speed - 1.0) > 1e-3:
                        w = audio.resample_factor(w, speed)
                    writer.write(w)
                    writer.silence(int(c.pause_ms))
                    jp['done_chars'] = jp.get('done_chars', 0) + len(c.text)
                    job.done_chars += len(c.text)
                    job.sample()
                if writer is not None:
                    writer.close()
                    writer = None
                if job.cancel_requested:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                    jp['status'] = 'pending'
                    jp['done_chars'] = 0
                    break
                tmp_path.replace(final_path)
                audio.write_id3(
                    str(final_path), title=part.title, album=book.title,
                    artist=book.author or job.speaker_name, track=part.index, total=len(parts),
                    genre='Audiobook', cover=book.cover, cover_mime=book.cover_mime or 'image/jpeg')
                dur = audio.audio_duration(str(final_path))
                jp['status'] = 'done'
                jp['duration'] = round(dur, 1)
                state['parts'][str(part.index)] = {
                    'file': fname, 'title': part.title, 'chars': part.chars,
                    'duration_s': round(dur, 1), 'status': 'done',
                    'model_key': job.model_key, 'speaker': job.speaker,
                }
                _save_json(state_path, state)
                job.add_log('Готово: ' + fname + ' (' + str(round(dur / 60, 1)) + ' мин)')
            finally:
                if writer is not None:
                    try:
                        writer.close()
                    except Exception:
                        pass
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except Exception:
                        pass

        job.current_part = None
        job.finished = time.time()
        if job.cancel_requested:
            job.status = 'cancelled'
            job.message = 'Остановлено'
            job.add_log('Остановлено пользователем')
        else:
            job.status = 'done'
            job.message = 'Готово'
            job.add_log('Все части готовы')
