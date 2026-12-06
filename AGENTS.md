# AGENTS.md — AI Agent Guide for TalkTalk

This file gives AI coding agents everything needed to set up, run, test, build, and troubleshoot **TalkTalk** on Windows.

---

## Project Overview

TalkTalk is a CPU-only Windows clipboard & selection TTS reader powered by **Kokoro v1.0 (`kokoro-onnx`)** and **`sounddevice`**. It copies highlighted text (or falls back to existing clipboard text), chunks it into sentences, and streams audio in memory with zero temporary audio files on disk.

### Key Files

| File | Purpose |
| :--- | :--- |
| `app.py` | CLI / script entry point (`--speed`, `--voice`, `--read-hotkey`, `--stop-hotkey`, `--no-copy`) and `copy_selection_to_clipboard()` |
| `talktalk_tray.py` | Windowless system-tray entry point used for `TalkTalk.exe` (Hotkey & Speed menus, Start with Windows, singleton mutex, log rotation) |
| `audio_player.py` | `StreamingTTSPlayer` using `sounddevice.OutputStream`, 220ms `-80 dBFS` wake-up buffer, 80ms tail silence, and non-blocking `stop()` |
| `tts_engines.py` | `KokoroTTSEngine` (downloads `kokoro-v1.0.onnx` and `voices-v1.0.bin` via `.part` temp files, adds inter-chunk pauses) |
| `text_chunker.py` | Text normalization, abbreviation/list-aware sentence splitting, clause fallback, and non-alphanumeric line filtering |
| `test_text_chunker.py` | Unit tests for `text_chunker` and `audio_player` helpers |
| `start_talktalk.ps1` | PowerShell launcher for the script version (`app.py`) |
| `build_exe.ps1` | Builds `dist\TalkTalk\TalkTalk.exe` (PyInstaller `--onedir --windowed`) and `installer\TalkTalk-Setup.exe` (Inno Setup) |
| `talktalk.iss` | Inno Setup 6 installer script (per-user install, no admin required) |
| `requirements.txt` | Core runtime dependencies for the script version |

---

## Environment Setup (Windows)

1. **Python:** Python 3.12 (64-bit) on Windows.
2. **Create `.venv` and install runtime dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. **Run unit tests to verify setup:**
   ```powershell
   .\.venv\Scripts\python.exe -m unittest test_text_chunker.py -v
   ```
4. **Run the script version:**
   ```powershell
   .\start_talktalk.ps1
   ```
   - On first run, Kokoro models (~350 MB total) auto-download into `.\models\kokoro\`.
   - Default script hotkey: `Ctrl+Shift+Space` (toggle start/stop). Default speed: `1.3x`.

---

## Building the Windows `.exe` and Installer

### Prerequisites
- Build packages (installed automatically by `build_exe.ps1`): `pyinstaller`, `pystray`, `pillow`.
- Optional for the installer: **Inno Setup 6** (`winget install JRSoftware.InnoSetup -e --scope user`).

### Build Command
Stop any running `TalkTalk.exe` first so files in `dist\TalkTalk\` are not locked, then run:

```powershell
Get-Process TalkTalk -ErrorAction SilentlyContinue | Stop-Process -Force
.\build_exe.ps1
```

### Build Outputs
- **Portable folder app:** `dist\TalkTalk\TalkTalk.exe` (keep the entire `dist\TalkTalk\` directory together; it is a `--onedir` build).
- **Windows installer (if Inno Setup 6 is present):** `installer\TalkTalk-Setup.exe` (per-user install to `{autopf}\TalkTalk` with `PrivilegesRequired=lowest`, optional `Start with Windows` and desktop shortcut tasks).

---

## Runtime Paths & Tray App Behavior (`TalkTalk.exe`)

- **Data directory:** `%LOCALAPPDATA%\TalkTalk\`
  - Models: `%LOCALAPPDATA%\TalkTalk\models\kokoro\` (downloaded on first launch)
  - Settings: `%LOCALAPPDATA%\TalkTalk\settings.json` (`hotkey` and `speed`)
  - Logs: `%LOCALAPPDATA%\TalkTalk\talktalk.log` (rotated to `talktalk.log.old` above 512 KB)
- **Defaults:** `Keypad 0` hotkey, `1.3x` speed (`1x`, `1.1x`, `1.2x`, `1.3x`, `1.4x`, `1.5x`, `2x` selectable in tray).
- **Autostart registry key:** `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` value `TalkTalk` (only shown in the tray menu when running frozen as `TalkTalk.exe`).
- **Single-instance guard:** `Local\TalkTalkTraySingletonMutex` in `talktalk_tray.py` prevents duplicate tray instances.

---

## Agent Rules & Gotchas

1. **Do not break `build_exe.ps1` icon generation:** `build_exe.ps1` runs `from talktalk_tray import build_icon_image` at build time. Never acquire the single-instance mutex or start listeners/logging at module import time in `talktalk_tray.py`—keep them inside `main()`.
2. **Always bundle `espeak-ng-data`:** PyInstaller's `--collect-all espeakng_loader` has dropped `espeak-ng-data` in some runs. `build_exe.ps1` explicitly passes `--add-data "${espeakData};espeakng_loader/espeak-ng-data"` and fails if `dist\TalkTalk\_internal\espeakng_loader\espeak-ng-data` is missing. Keep this check.
3. **Never block the Windows keyboard hook (`WH_KEYBOARD_LL`):** In `talktalk_tray.py`, `win32_filter` and `GlobalHotKeys` callbacks must dispatch work on a daemon thread and return immediately. Blocking the hook thread causes Windows to stall input or silently unhook `Keypad 0`.
4. **`BabelVoxTTSEngine` in `tts_engines.py`:** Kept only for optional script-mode compatibility; `babelvox` and `openvino` are intentionally not in `requirements.txt` and are excluded from PyInstaller (`--exclude-module babelvox --exclude-module openvino`).
5. **Verification after edits:**
   - Always run `.\.venv\Scripts\python.exe -m unittest test_text_chunker.py -v`.
   - If `talktalk_tray.py`, `app.py`, `audio_player.py`, `tts_engines.py`, or `text_chunker.py` changed, rebuild with `.\build_exe.ps1` and smoke-test `dist\TalkTalk\TalkTalk.exe` startup + `%LOCALAPPDATA%\TalkTalk\talktalk.log`.
