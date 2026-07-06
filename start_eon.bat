@echo off
REM ── EON launcher (SIM mode) ─────────────────────────────────────────────
REM Uses the Python 3.12 venv built for THIS machine (.venv312).
REM Run this AFTER rebooting once (so Smart App Control is fully off).
cd /d "%~dp0"
echo Starting EON on http://localhost:8000  (Ctrl+C to stop)...
start "" http://localhost:8000
".venv312\Scripts\python.exe" -m uvicorn eon.api.server:app --host 127.0.0.1 --port 8000 --app-dir backend
pause
