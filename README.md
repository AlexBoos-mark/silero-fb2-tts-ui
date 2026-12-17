# Silero FB2 TTS UI

English · **Русский: [README.ru.md](README.ru.md)**

Turn FB2 books into MP3 audiobooks using lightweight Silero TTS neural networks.  
Local server + web UI (opens in your default browser).

## Quick start

1. Run **`install.bat`** — if `python\` is missing, it first downloads a portable Python 3.12 (~47 MB, python-build-standalone), then installs the environment into that same folder (the system Python is not used). PyTorch CPU is installed by default; for CUDA support follow the hint in the console.
2. Run **`run.bat`** — the app opens in your browser at `http://127.0.0.1:53830/`.
3. Choose a model (v5.6 RU, v5 RU, v4 RU or v3 EN) → pick a voice → click ▶ to preview → **Download** the whole book.

> **Tip:** on the very first run the model is downloaded automatically when you preview or start a job.

Launch options: `run.bat --mock` (synthesis stub, no GPU), `--port 8777`.

## Screenshots

**Main window — narration tab:** book info, chapter list, model & voice selection with preview, progress and job queue.

![Narration tab](docs/silero-fb2-tts-ui-1.jpg)

**Models & voices:** model download status and voice cards with ▶ preview.

![Models and voices](docs/silero-fb2-tts-ui-2.jpg)

**Settings:** synthesis parameters and the stress dictionary editor.

![Settings](docs/silero-fb2-tts-ui-3.jpg)

## NVIDIA GPU (CUDA) — optional, recommended for heavy use

By default `install.bat` installs the **CPU build of PyTorch**, and the app runs on CPU (~300 chars/sec — still several times faster than real time). If you have an NVIDIA GPU and narrate books daily, the CUDA build gives a big speedup:

1. In the project folder run:

   ```
   python\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu128 --force-reinstall --no-deps
   ```

   (this replaces the CPU build; ~2.5 GB download).  
   **Important:** `--force-reinstall` is required — CPU and CUDA builds of PyTorch share the same version number (e.g. `2.16.0`), so plain `pip install` sees the CPU build as "already satisfied" and silently does nothing.
2. Verify the switch: `python\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"` should print a `+cu128` version and `True`.
3. Restart `run.bat`. With **Device = auto** in Settings the GPU is picked up automatically.
4. Verify in the app: the chip in the top-right corner shows `cuda` and the GPU name, and the log prints `Устройство: cuda:0 (...)` / `Загружаю … на cuda:0 …` at model load.

Notes:

- `auto` = CUDA if available, otherwise CPU. You can also force `cuda`, `cuda:1` (second GPU) or `cpu` in Settings.
- The app uses `cuda:0` with `auto`. If your GPU is not the first one, set the device explicitly (e.g. `cuda:1`).
- Changing the device requires a restart (Settings will remind you).
- No NVIDIA GPU? Nothing to do — CPU mode works fine, just slower.

## How it works

1. The FB2 file is parsed into chapters (by `<section>`); chapters longer than **Part size** are split into equal parts.
2. Text is cleaned up and cut into sentence chunks; chunks are fed to the Silero model one by one.
3. Audio is streamed into MP3 (24 kHz mono, 96 kbps by default) and joined with pauses.
4. Files go to `<output folder>/<Book title>/part_001.mp3, part_002.mp3 …` with ID3 tags (chapter title, book, author, track number, cover from the FB2).
5. Progress can be interrupted and resumed later: finished parts are skipped (see `state.json` in the book folder).

## Job queue

Several books can be queued — jobs run one at a time, in FIFO order. The **Jobs** panel lists all jobs: queued jobs have a **Remove** button, the running one has **Stop**, finished ones have **Dismiss**. Click a row to open that job's progress, log and parts. You can add another book at any time — the new job joins the queue without interrupting the current one.

## Voices

| Model | Size | Voices | Language | Stress |
|-------|------|--------|----------|--------|
| **v5.6 RU** — auto stress, homographs, questions | 141 MB | 5 (aidar, baya, kseniya, xenia, eugene) | Russian | ✓ auto + dictionary |
| **v5 RU** — auto stress, homographs | 139 MB | 5 (same) | Russian | ✓ auto + dictionary |
| **v4 RU** — light, fast | 38 MB | 6 (5 + random) | Russian | ✓ auto + dictionary |
| **v3 EN** — 118 English voices | 55 MB | 118 (en_0 … en_117) | English | dictionary only |

Every voice has a ▶ **Preview** button — type your own text or use the default sample.

## Stress dictionary (Russian)

The `stress.txt` file (edited in **Settings → Stress dictionary**) contains lines like:

```
слово=сло́во
```

The stress mark is the combining acute accent U+0301 placed right after the stressed vowel. Dictionary words are substituted into the text before synthesis; case is preserved. The starter dictionary has ~30 commonly mispronounced words.

For models with `auto_stress=True` (v5.6 RU, v5 RU, v4 RU) the dictionary is applied on top of the model's own stress marking — useful for words the model gets wrong.

## Interface

- **Language switcher** RU/EN in the top-right corner — only the interface is translated; job log messages and voice names stay in Russian.
- **Model & voice selection** with language filtering (Russian models for Russian books, English for English).
- **Preview** — type any text and hear it with the selected voice.
- **Download** — start a full book narration with progress tracking.
- **Settings** — sample rate (8k/24k/48k), speed, device (auto/cuda/cpu), CPU threads, stress options, dictionary editor.

## Folder structure

```
app.py            entry point (FastAPI server)
install.bat       environment installation
run.bat           launcher
python\           portable Python 3.12 (Windows x64)
engine/           tts.py, fb2.py, textproc.py, audio.py, jobs.py, models.py, stress.py
server/           api.py (FastAPI), settings.py
web/              index.html, app.js, i18n.js, style.css
books/            books (.fb2)
models/           downloaded Silero models (.pt)
output/           finished MP3s (one folder per book)
stress.txt        stress dictionary
settings.json     settings (created on first save)
```

## Settings

- **Output folder** — where MP3 files go (default `output/`).
- **Part size** — 15000 characters (~17–18 minutes of audio); 0 — don't split chapters.
- **Chunk size** — synthesis granularity (500 characters).
- **Pauses** — between sentences / paragraphs / verse lines.
- **Sample rate** — 8 kHz (small files), 24 kHz (good quality), 48 kHz (max quality).
- **Speed** — 0.5× to 2.0× (resampling, changes pitch).
- **Device** — `auto` (CUDA if available, else CPU), `cuda`, `cuda:1`, `cpu`.
- **CPU threads** — 0 = let PyTorch decide.
- **Stress options** — `put_accent`, `put_yo`, resolve homographs, use dictionary.
- **Interface language** — RU/EN selector in the top-right corner.

Changes to `models_dir`, `device`, `threads` apply after a restart.

## Models

Models are downloaded from [models.silero.ai](https://models.silero.ai/models/tts/) on first use. Status and download buttons are in the UI. Models are stored in `models/` folder.

## Development & testing

- Environment variable `SF_TTS_SETTINGS` — path to an alternative settings file (for tests, so the working `settings.json` is not touched).
- Mock mode (no real models, sine-wave audio): `python\python.exe app.py --mock --port 8777`, then open `http://127.0.0.1:8777/`.
- Not in git: `python/`, `models/`, `output/`, `books/`, `settings.json`, `stress.txt` (see `.gitignore`).

## License

This project is licensed under **CC BY-NC 4.0** (non-commercial use only).  
See [LICENSE](LICENSE) for details.

### Third-party components

- **Silero TTS models** — by Silero Team, licensed under [CC BY-NC 4.0](https://github.com/snakers4/silero-models?tab=CC-BY-NC-4.0-1-ov-file).  
  Repository: [github.com/snakers4/silero-models](https://github.com/snakers4/silero-models)
- **PyTorch** — BSD-style license.
- **Other Python packages** — see `requirements.txt`.

## Acknowledgements

- [Silero Team](https://github.com/snakers4/silero-models) for the excellent TTS models
- [python-build-standalone](https://github.com/astral-sh/python-build-standalone) for portable Python builds
- All open-source package authors
