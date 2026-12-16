# -*- coding: utf-8 -*-
'''Silero FB2 TTS UI — точка входа: локальный сервер + окно приложения.'''
from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))


def find_free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def find_browser():
    cands = []
    if os.name == 'nt':
        pf = os.environ.get('ProgramFiles', r'C:\Program Files')
        pf86 = os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')
        local = os.environ.get('LocalAppData', '')
        cands = [
            Path(pf86) / 'Microsoft/Edge/Application/msedge.exe',
            Path(pf) / 'Microsoft/Edge/Application/msedge.exe',
            Path(pf) / 'Google/Chrome/Application/chrome.exe',
            Path(pf86) / 'Google/Chrome/Application/chrome.exe',
            Path(local) / 'Google/Chrome/Application/chrome.exe',
        ]
    for c in cands:
        try:
            if Path(c).exists():
                return str(c)
        except Exception:
            pass
    for n in ('msedge', 'chrome', 'chromium', 'google-chrome'):
        w = shutil.which(n)
        if w:
            return w
    return None


def wait_port(port: int, timeout: float = 40.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            s = socket.create_connection(('127.0.0.1', port), timeout=0.5)
            s.close()
            return True
        except OSError:
            time.sleep(0.15)
    return False


def open_window(url: str) -> str:
    '''Открывает окно приложения. Возвращает способ: pywebview | browser-app | browser.'''
    try:
        import webview
        webview.create_window('Silero FB2 TTS', url, width=1320, height=900, min_size=(1024, 680))
        webview.start()
        return 'pywebview'
    except Exception as e:
        print('pywebview недоступен:', e)
    exe = find_browser()
    if exe:
        try:
            proc = subprocess.Popen([exe, '--app=' + url, '--window-size=1320,900', '--disable-features=Translate'])
            proc.wait()
            return 'browser-app'
        except Exception as e:
            print('Не удалось открыть окно браузера:', e)
    webbrowser.open(url)
    return 'browser'


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

    ap = argparse.ArgumentParser(description='Silero FB2 TTS UI')
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('--no-window', action='store_true', help='только сервер, без окна')
    ap.add_argument('--browser', action='store_true', help='открыть в обычном браузере')
    ap.add_argument('--mock', action='store_true', help='заглушка синтеза (для тестов)')
    args = ap.parse_args(argv)

    import uvicorn
    from server.api import create_app

    app = create_app(mock=args.mock)
    port = args.port or find_free_port()
    url = 'http://127.0.0.1:%d/' % port

    config = uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning', access_log=False)
    server = uvicorn.Server(config)
    th = threading.Thread(target=server.run, daemon=True, name='uvicorn')
    th.start()
    if not wait_port(port, 40):
        print('Сервер не запустился на порту', port)
        return 1
    print('Silero FB2 TTS: ' + url + ('  (mock)' if args.mock else ''))

    if args.no_window:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        return 0

    try:
        if args.browser:
            webbrowser.open(url)
            while True:
                time.sleep(1)
        else:
            how = open_window(url)
            print('Окно закрыто (' + how + ')')
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        time.sleep(0.3)
    return 0


if __name__ == '__main__':
    sys.exit(main())
