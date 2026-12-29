<div align="center">

# SimOrb

**Frost Porcelain Windows Floating Orb for Read-Only SSH Linux Monitoring & Live Cadence Spectre / Maestro ETA**

[![License: MIT](https://img.shields.io/badge/License-MIT-2563EB.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-059669.svg)](pyproject.toml)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0F172A.svg)](#quick-start)
[![Zero Remote Agent](https://img.shields.io/badge/Remote-Zero%20Agent%20%7C%20Read--Only-7C3AED.svg)](#security--read-only-architecture)

[简体中文](README.md) | **English**

<br/>

![SimOrb Showcase](docs/images/demo_hero.png)

*Rendered offline via `python -m simorb --demo`: 56×56 Frost Porcelain Floating Orb (left), Cadence Spectre/Maestro Live ETA mode (center), and General Linux / AI / HPC Top-Process fallback mode (right).*

</div>

---

## Why SimOrb?

Working on shared high-core Linux servers (IC simulation clusters, HPC nodes, AI workstations) comes with recurring friction:
- Checking **how many cores are actually free** without switching windows to run `htop`;
- Seeing **your own core usage vs. other users' load** at a glance on shared multi-tenant servers;
- Monitoring long **Cadence Spectre / APS / Maestro** transient runs—**live progress bar, smoothed ETA, and slow-timestep stall warnings**—without touching Virtuoso or installing anything on the server;
- Operating strictly with **zero root privileges and zero remote agents**.

**SimOrb** solves this over a **single persistent, strictly read-only SSH connection**: collapsed into a crisp **56 × 56 px ceramic floating orb** showing only CPU% and a dual-tone progress ring, expanding on click into a **2× supersampled Frost Porcelain telemetry card**.

| Feature | Web Dashboards | Terminal Monitors (`htop`/`btop`) | **SimOrb** |
| :--- | :--- | :--- | :--- |
| Remote setup | Server agent / root required | Keeps terminal window open | **Zero agent, zero root, only standard `python3`** |
| Desktop footprint | Full browser tab / window | Large console window | **56×56 true circular floating orb (per-pixel alpha)** |
| Shared-server clarity | Machine-wide focus | Manual per-user filtering | **4-quadrant split: Total / Mine / Others / Idle cores** |
| Cadence EDA plugin | None | None | **Non-invasive `spectre.out` SI-prefix (`u%/m%/n%`) progress, Maestro `TB#point` naming, hybrid ETA & slow-step alert** |
| General Linux support | General | General | **Automatic fallback to current user's Top active processes (Python, PyTorch, MATLAB, compilers, etc.)** |

---

## Highlights

### 1. Frost Porcelain Floating Orb (Win32 `UpdateLayeredWindow` Per-Pixel Alpha)

<p align="center">
  <img src="docs/images/demo_orb_states.png" alt="SimOrb Load Tiers" width="420"/>
</p>

- **Zero clutter when collapsed**: Displays only total CPU% (Emerald `<40%`, Amber `40–75%`, Orange `75–90%`, Red `>=90%`) framed by a slim dual-tone perimeter ring (**Cobalt = your cores**, **Amber = other load**, Slate = idle).
- **2× full-canvas supersampling**: Typography and vector rings are rendered at 2× resolution and Lanczos-downsampled for razor-sharp output across DPI scales.
- **Snap-to-edge & native Win32 system tray**: Drag anywhere with magnetic edge snapping and remembered coordinates; lives quietly in the tray with zero taskbar clutter and full light-mode context menu (multi-server switching, refresh interval, opacity, topmost, hover-expand, Windows autostart).

### 2. Dual Workload Modes: Cadence EDA Plugin + General Process Fallback

- **Cadence Spectre / APS / Maestro Plugin**:
  - Full Spectre 23.1+ SI-prefix percentage parsing (`569 u%`, `5.0 m%`, `31.1 n%`, `27.1 %`);
  - Automatic Maestro `TB#point` extraction (e.g. `TB_LDO_TRAN#1`) and batch run folder naming;
  - **Hybrid smoothed ETA**: blends overall average rate with a 90s sliding window (`0.45 / 0.55`) plus EMA smoothing, triggering an **amber slow-step warning pill** if progress stalls `>=25s` while actively burning CPU;
  - Header batch ETA rollup (`~18m`) plus `PSS / HB / DC / AC` stage indicators and `Virtuoso / Calibre` counts.
- **General Linux / AI / HPC Fallback**:
  - Live jobs show the kernel process name (comm) without reading command arguments. Offline examples use fictional labels.

### 3. Light-Mode Connection Settings GUI & Offline `--demo` Mode

- Automatically opens on first run (and anytime via right-click → **Connection Settings** or the card footer):
  - One-click import from local **`~/.ssh/config`**;
  - **Multi-server Profile** management & instant right-click switching;
  - **SSH private keys (with optional in-memory passphrase)**, **SSH Agent**, and **in-memory password login**;
  - Host-key verification is mandatory. Unknown and changed keys stop the connection.
  - Test SSH, Linux, Python and round-trip latency.
- Built-in **`--demo` mode**: experience live animations offline without any server, switching freely between `eda` and `general` presets.

---

## Quick Start

### Option 1: Windows Portable Executable (Recommended)

1. Download and extract the full `SimOrb-windows-x64-portable.zip` from Releases and retain its licenses and sources.
2. Double-click `SimOrb.exe` (zero console window; first run opens Connection Settings automatically);
3. Try the offline demo immediately:
   ```powershell
   .\SimOrb.exe --demo
   ```

### Option 2: Run from Source (Python 3.10+)

```powershell
# Download and extract this repository before entering its directory.
cd SimOrb
pip install -r requirements.txt

# Offline Demo Mode (use --demo-mode general for Linux/AI process view)
$env:PYTHONPATH = "src"
python -m simorb --demo

# Launch normally (opens Connection Settings on first run)
python -m simorb
```

Or install in editable mode:

```powershell
pip install -e .
simorb --demo
```

### Optional: HarmonyOS Sans SC Typography

Proprietary `.ttf` font files are **never** committed to this repository. SimOrb gracefully falls back to Windows system fonts (`Noto Sans SC`, `Microsoft YaHei`, `Segoe UI`).

To optionally download official **HarmonyOS Sans SC** fonts into `%APPDATA%\SimOrb\fonts\` for unified tabular-digit rendering:

```powershell
python scripts/download_fonts.py
```

---

## CLI Options

| Flag | Description |
| :--- | :--- |
| `simorb` | Launch normally (single-instance guard brings existing orb to front) |
| `simorb --demo` | Launch offline dynamic Demo Mode (isolated single-instance mutex) |
| `simorb --demo --demo-mode general` | Launch Demo Mode with general Linux / AI workloads (`eda` by default) |
| `simorb --config` | Open the Connection Settings GUI immediately on startup |
| `simorb --profile "<name>"` | Start with a specific saved server profile |
| `simorb --export-demo-shots <dir>` | Headlessly export high-DPI sanitized PNG showcase screenshots |
| `simorb --version` | Print SimOrb version |

---

## Security & Read-Only Architecture

1. Isolated Python disables bytecode writes. The probe reads system metrics and same-UID process data. EDA discovery checks open files and working directories and reads up to 10 KiB from log tails. Custom log names may be missed.
2. EOF and quit requests stop the probe. A 25-second watchdog covers waits and sampling. Uninterruptible kernel I/O can delay exit.
3. Passwords and passphrases stay out of application settings and logs. Enter them again after changing the target or authentication method.
4. Verify server keys through a trusted channel and provision `~/.ssh/known_hosts` before connecting. A custom file replaces this trust store. Legacy permissive settings migrate to strict mode. Import reads declarative fields and skips Match blocks, Include and executable directives.

---

## Development, Testing & Building Portable EXE

```powershell
python -m pip install --require-hashes --only-binary=:all: -r requirements.lock

# 1. Pre-release zero-leak sanitization audit
python scripts/audit_leaks.py

# 2. Full unit test suite
pytest -v

# 3. Build standalone Windows SimOrb.exe + portable zip
.\scripts\build_exe.ps1 -MakePortableZip
```

---

## License & Third-Party Notices

- Source code is licensed under the **[MIT License](LICENSE)**.
- Third-party dependencies and optional font notices are listed in **[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)**.
