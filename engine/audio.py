# -*- coding: utf-8 -*-
'''Аудио: потоковое кодирование WAV -> MP3, паузы, ускорение, ID3-теги, ffmpeg.'''
from __future__ import annotations

import io
import subprocess

import lameenc
import numpy as np

MP3_RATES = {8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000}


def pick_mp3_rate(sr: int) -> int:
    if sr in MP3_RATES:
        return sr
    for r in (24000, 22050, 32000, 44100):
        if abs(sr - r) < 4000:
            return r
    return 24000


def to_pcm16(wav: np.ndarray) -> bytes:
    a = np.clip(np.asarray(wav, dtype=np.float32), -1.0, 1.0)
    return (a * 32767.0).astype('<i2').tobytes()


def resample_factor(wav: np.ndarray, factor: float) -> np.ndarray:
    '''Ускорение/замедление ресемплингом (меняет и высоту тона). factor>1 — быстрее.'''
    if abs(factor - 1.0) < 1e-3 or len(wav) < 2:
        return wav
    n = max(1, int(len(wav) / factor))
    xp = np.linspace(0.0, float(len(wav) - 1), n)
    return np.interp(xp, np.arange(len(wav), dtype=np.float64), np.asarray(wav, dtype=np.float32)).astype(np.float32)


def resample_to(wav: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    if sr_from == sr_to:
        return wav
    return resample_factor(wav, sr_from / float(sr_to))


def silence(ms: int, sr: int) -> np.ndarray:
    n = max(0, int(sr * ms / 1000.0))
    return np.zeros(n, dtype=np.float32)


class Mp3Writer:
    '''Пишет MP3 потоково: write(wav) + silence(ms) + close(). Подходит и для файла, и для BytesIO.'''

    def __init__(self, target, sample_rate: int, bitrate: int = 96, quality: int = 3):
        self.sample_rate = int(sample_rate)
        self.enc = lameenc.Encoder()
        self.enc.set_bit_rate(int(bitrate))
        self.enc.set_in_sample_rate(int(sample_rate))
        self.enc.set_channels(1)
        self.enc.set_quality(int(quality))
        self._own = False
        if isinstance(target, (str, bytes)):
            self.f = open(target, 'wb')
            self._own = True
        else:
            self.f = target
        self.closed = False

    def write(self, wav: np.ndarray):
        if wav is None or len(wav) == 0:
            return
        data = self.enc.encode(to_pcm16(wav))
        if data:
            self.f.write(bytes(data))

    def silence(self, ms: int):
        if ms and ms > 0:
            self.write(silence(ms, self.sample_rate))

    def close(self):
        if self.closed:
            return
        self.f.write(bytes(self.enc.flush()))
        if self._own:
            self.f.close()
        self.closed = True


def encode_mp3_bytes(wav: np.ndarray, sr: int, bitrate: int = 96) -> bytes:
    buf = io.BytesIO()
    w = Mp3Writer(buf, sr, bitrate)
    w.write(wav)
    w.close()
    return buf.getvalue()


def write_id3(path: str, title: str = '', album: str = '', artist: str = '',
              track: int = None, total: int = None, genre: str = '',
              cover: bytes = None, cover_mime: str = 'image/jpeg'):
    try:
        from mutagen.id3 import ID3, TIT2, TALB, TPE1, TPE2, TRCK, TCON, APIC
        try:
            tags = ID3(path)
        except Exception:
            tags = ID3()
        if title:
            tags.add(TIT2(encoding=3, text=title))
        if album:
            tags.add(TALB(encoding=3, text=album))
        if artist:
            tags.add(TPE1(encoding=3, text=artist))
            tags.add(TPE2(encoding=3, text=artist))
        if track:
            tags.add(TRCK(encoding=3, text=(str(track) + '/' + str(total)) if total else str(track)))
        if genre:
            tags.add(TCON(encoding=3, text=genre))
        if cover:
            tags.add(APIC(encoding=3, mime=cover_mime or 'image/jpeg', type=3, desc='Cover', data=cover))
        tags.save(path, v2_version=3)
        return True
    except Exception:
        return False


def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return 'ffmpeg'


def convert_to_wav(src: str, dst: str, sr: int = 24000, channels: int = 1) -> bool:
    cmd = [ffmpeg_exe(), '-y', '-hide_banner', '-loglevel', 'error', '-i', src, '-vn',
           '-ac', str(channels), '-ar', str(sr), '-c:a', 'pcm_s16le', dst]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=300)
        return r.returncode == 0
    except Exception:
        return False


def audio_duration(path: str) -> float:
    try:
        import soundfile as sf
        info = sf.info(path)
        return float(info.duration)
    except Exception:
        return 0.0
