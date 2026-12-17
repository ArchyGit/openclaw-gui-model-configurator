# Changelog

## v1.1.0 — 2026-12-17

### Added
- **Log tab** next to Config: timestamped log of all actions (connect, save,
  backup path, gateway restart output incl. server warnings such as the
  node.js security-patch notice). "Clear log" button included.
- **Restart gateway** button (bottom bar): confirms, then runs
  `openclaw gateway restart` and streams all output to the Log tab.

### Changed
- Gateway restart output no longer pops alert dialogs — it goes to the Log tab.
- Release workflow builds the Linux binary with system Python (baseline
  x86-64) so it runs on older CPUs; release job only runs on tags.

### Fixed
- Linux binary built by CI crashed with SIGILL on CPUs without the runner's
  instruction set — release asset replaced with a compatible build.

## v1.0.0 — 2026-12-17

### Added
- First release: SSH GUI to manage OpenClaw server models.
  - Add models (id, display name, API, context window, max tokens, type)
  - Delete models (with confirmation)
  - Set default model (`agents.defaults.model.primary`)
  - Change context window and model type (text / image), reasoning toggle
  - Optional gateway restart after save; timestamped config backup before
    every save; remote config path auto-detect (`OPENCLAW_CONFIG_PATH`).
- Windows (.exe) and Linux binaries; host/port/user remembered after first
  successful connect (never the password).
