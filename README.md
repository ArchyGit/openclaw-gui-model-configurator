# OpenClaw GUI Model Configurator

A small desktop GUI (Python + Tkinter) to connect over SSH to **any OpenClaw
server** and manage its model configuration. Ther is no option to add model with new provider for now. Made mainly for my personal use to manage local LLM models.

Works on **Windows and Linux**.

## Features

1. **Add models** — id, display name, API dialect, context window, max tokens, type, reasoning flag.
2. **Delete models** — one click, with confirmation.
3. **Set default model** — writes `agents.defaults.model.primary`.
4. **Change context window** — free entry + common presets.
5. **Change model type** — `text` / `image` (the `input` array), plus reasoning toggle.

Everything is written directly to the server's `openclaw.json`:

- A timestamped backup (`openclaw.json.bak-modelconfigurator-<UTC>`) is created **before** every save.
- Optional one-click **gateway restart** (`openclaw gateway restart`) after save.
- The remote config path is auto-detected, honoring `OPENCLAW_CONFIG_PATH` if set
  (default: `~/.openclaw/openclaw.json`).

## Requirements

- Python 3.9+ (Windows: from [python.org](https://www.python.org/downloads/) — Tkinter is included)
- `paramiko` — `pip install -r requirements.txt` (Windows: `py -m pip install -r requirements.txt`)
- SSH access to the OpenClaw server (password or key). Host keys are verified
  against `~/.ssh/known_hosts`; unknown hosts are accepted with a warning dialog
  handled by paramiko's auto policy.

## Run

```bash
python openclaw_model_configurator.py
```

1. Enter **Host**, **Port** (default 22), **User**, and either **Password** or an **SSH key** path.
2. Click **Connect**. (Host/port/user start empty on first run; after the first
   successful connect they are remembered in `~/.openclaw-gui-model-configurator.json`
   — never the password.)
3. Pick a provider, select a model, edit the details pane, then:
   - **Add model…** / **Delete model** / **Set as default** / **Apply changes**
4. Tick **Restart OpenClaw gateway after save** if the running gateway should pick the changes up immediately.

## Download prebuilt binaries (Releases)

Every `v*` tag automatically builds and publishes:

- **Windows:** `openclaw-gui-model-configurator-windows.zip` → contains `OpenClawGUIModelConfigurator.exe` — unzip anywhere, double-click. No Python needed.
- **Linux:** `openclaw-gui-model-configurator-linux.tar.gz` → contains the `openclaw-gui-model-configurator` binary.

### Launch instructions

**Windows**
1. Unzip the archive (e.g. to `C:\Tools\OpenClawGUIModelConfigurator`).
2. Double-click `OpenClawGUIModelConfigurator.exe`.
3. If SmartScreen appears: *More info → Run anyway* (the exe is unsigned).

**Linux**
```bash
tar -xzf openclaw-gui-model-configurator-linux.tar.gz -C ~/.local/opt/ocgmc   # or any dir
chmod +x ~/.local/opt/ocgmc/openclaw-gui-model-configurator
~/.local/opt/ocgmc/openclaw-gui-model-configurator
```

**Using the app (both OS)**
1. Enter Host / Port / User of the OpenClaw server, plus password or SSH key path.
2. Click **Connect**.
3. Select a provider → select a model → edit fields → **Apply changes**.
   Buttons: **Add model…**, **Delete model**, **Set as default**.
4. Optionally tick **Restart OpenClaw gateway after save**.
5. Every save creates a timestamped backup next to `openclaw.json` on the server.

## Build standalone executables (optional)

PyInstaller produces a single binary — end users then need no Python install.
Build on each OS you want to support (PyInstaller cannot cross-compile).

```bash
pip install pyinstaller

# Windows (run in cmd/PowerShell)
pyinstaller --onefile --windowed --name OpenClawGUIModelConfigurator openclaw_model_configurator.py

# Linux
pyinstaller --onefile --windowed --name openclaw-gui-model-configurator openclaw_model_configurator.py
```

Output lands in `dist/`. See `build/` helpers for the exact commands.

## Project layout

```
openclaw_model_configurator.py   # the whole app (GUI + SSH config editor)
requirements.txt             # paramiko
build/build-windows.bat      # PyInstaller helper for Windows
build/build-linux.sh         # PyInstaller helper for Linux
tests/test_helpers.py        # unit tests for the pure config logic
```

## Safety notes

- The app never deletes the config file: it writes a temp file and renames it
  into place, preserving permissions, after backing up the original.
- Only JSON fields the GUI manages are touched; unknown fields are preserved.
- Review the backup file if anything looks off; restore by copying it back
  over `openclaw.json` and restarting the gateway.

## License

MIT — see `LICENSE`.
