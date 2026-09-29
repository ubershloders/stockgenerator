# stockmaker

macOS desktop app ("StockTAGMaker by ubersholder") that generates optimized CSV metadata
for stock-image platforms. Drag images in, a local Ollama vision model generates
keywords/title/description, categories are inferred by keyword matching, and it writes
`adobe_stock_upload.csv` + `shutterstock_upload.csv` into the image folder.

## Stack

- Python 3 (venv currently on 3.14), PyQt6 for the GUI, `requests` to talk to a local
  Ollama server (`http://localhost:11434`, model `qwen3-vl:4b`).
- No cloud APIs — everything runs against local Ollama.
- `py2app` is listed in requirements.txt but unused; the "app bundle" is hand-built by
  `create_app.sh` as a shell-script wrapper, not a real py2app build.
- No tests, no linter/formatter config, no CI/CD, no Docker.

## Layout

- `main.py` — backend logic: Ollama health check, keyword/description generation,
  Shutterstock category inference (static keyword dict), CSV writing. Also runnable
  standalone as a CLI: `python3 main.py [image_dir]`.
- `app_qt.py` — PyQt6 GUI (`DropZone`, `StockMakerApp`), Gruvbox-dark theme, imports
  functions directly from `main.py`. Background processing via raw `threading.Thread` +
  `pyqtSignal`, no `QThread` subclassing.
- `run_stockmaker.py` — real entry point: starts `ollama serve` if not running, then
  launches the GUI via `app_qt.main()`.
- `create_app.sh` — generates `StockMaker.app/` (shell launcher + `Info.plist`).
- `launch.sh` — `open StockMaker.app` convenience wrapper.
- `requirements.txt` — `PyQt6==6.6.1`, `requests==2.31.0`, `py2app==0.28` (unused).

## Running

- Setup: `pip install -r requirements.txt`; requires Ollama installed locally with
  `ollama pull qwen3-vl:4b`.
- GUI (auto-starts Ollama): `python3 run_stockmaker.py`
- GUI only: `python3 app_qt.py`
- CLI batch mode: `python3 main.py [image_dir]`
- App bundle: `./create_app.sh` then `open StockMaker.app` or `./launch.sh`
- No test suite. Manual checks: `curl http://localhost:11434/api/tags`,
  `python3 -c "from main import generate_image_keywords; print(generate_image_keywords('test.jpg'))"`.

## Conventions actually used in this repo

- snake_case functions/vars, PascalCase classes. One-line docstrings only.
- Config as UPPER_SNAKE constants near the top of `main.py` (`OLLAMA_URL`, `MODEL`,
  `ADOBE_CSV_OUTPUT`, `SHUTTERSTOCK_CSV_OUTPUT`).
- Type hints used in `main.py`, not in `app_qt.py` — match whichever file you're editing.
- Emoji in user-facing log/print strings (`✓`, `❌`, `🚀`, `📁`, ...) is the house style —
  keep it consistent when adding logging.
- Gruvbox hex colors are hardcoded inline in `app_qt.py` widget stylesheets (not
  centralized) — match existing hardcoded values rather than introducing a theme module.
- Broad `except Exception`/bare `except` that logs and continues is the norm for this
  admin/hobby tool — don't upgrade to strict validation unless asked (also matches
  Ivan's global Python defaults in `~/.claude/CLAUDE.md`).
- Flat single-directory layout, no packages — keep new code in existing top-level files
  unless asked to split things out.

## Known gaps

- README references a `BUILD_GUIDE.md` that doesn't exist in the repo.
- `venv/` is a full virtualenv sitting in the working tree (gitignored).
