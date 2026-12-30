<div align="center">

# SimOrb

**Keep an eye on Spectre progress, estimated time remaining and server load from Windows or Linux.**

[![CI](https://github.com/hunkman-tt/SimOrb/actions/workflows/ci.yml/badge.svg)](https://github.com/hunkman-tt/SimOrb/actions/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/License-MIT-2563EB.svg)](LICENSE)
[![Windows and Linux](https://img.shields.io/badge/Windows%20%7C%20Linux-x86__64-0F766E.svg)](#downloads)

[简体中文](README.md) · **English** · [Releases](https://github.com/hunkman-tt/SimOrb/releases)

![Orb, simulation details and general workloads using synthetic data](docs/images/demo_hero.png)

</div>

Start a simulation, switch back to your schematic and check progress without reopening the log. SimOrb displays CPU use in a 56-pixel floating orb. Click it to see free cores, your share of the load, active jobs and the current simulation stage.

## Downloads

**v1.1.2** recognizes Spectre’s compact dot markers, fixing a display issue that left those jobs at 0% with no time estimate. The panel can show up to nine jobs at once. The Windows and Linux portable builds run as an ordinary user without installing Python. The interface is in Chinese.

| Where you work | Package | How it connects |
| --- | --- | --- |
| On the Linux server or its VNC desktop | [Linux x86-64](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SimOrb-1.1.2-linux-x86_64.tar.gz) | Local by default. Works fully offline with no SSH connection. |
| On a Linux desktop with jobs on another node | [Linux x86-64](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SimOrb-1.1.2-linux-x86_64.tar.gz) | Configure SSH to the actual compute node. |
| On Windows 10 or 11 x64 | [Windows x64](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SimOrb-1.1.2-windows-x86_64.zip) | Monitor a Linux host over SSH. |

Download [SHA256SUMS.txt](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SHA256SUMS.txt) alongside your package. Follow local policy when transferring the files to an isolated network. SSH needs a reachable host with Python 3, and works on an intranet without internet access. VNC, license servers and shared storage have their own requirements.

## Linux and VNC

Run these commands from the download folder in the target desktop session. Use a fresh directory on a filesystem that permits execution. Keep the extracted tree intact.

```sh
pkg=SimOrb-1.1.2-linux-x86_64.tar.gz
awk -v name="$pkg" '$2 == name' SHA256SUMS.txt | sha256sum -c - &&
  tar -xzf "$pkg" &&
  cd SimOrb &&
  ./SimOrb --check &&
  ./SimOrb
```

- Requires an ordinary user, X11 with XKEYBOARD (XKB), readable procfs and desktop libraries. Tested on CentOS 7.9 with glibc 2.17 and TigerVNC 1.8.0. Compatibility with an older OS does not imply ongoing security support.
- Compositing enables soft transparency. Without it, X Shape clips the orb where available. XEmbed trays can hide and restore the orb. A tray is optional. Drag between displays to save a new position.
- A terminal alone, native Wayland and legacy VNC servers without XKB are unsupported. If Tk cannot open, check `DISPLAY` and the XKEYBOARD extension in `xdpyinfo` inside the desktop session. Keep X11 access controls enabled.
- Launching without arguments always starts local monitoring. If your jobs run on another host, use `./SimOrb --config` to configure SSH and `./SimOrb --ssh` to reuse the selected profile. No scheduler integration is required or provided.

## Windows

In PowerShell, compare the hash against the matching ZIP entry before extracting.

```powershell
Get-FileHash .\SimOrb-1.1.2-windows-x86_64.zip -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
```

Open `SimOrb.exe`. The first launch opens connection settings. Use the tray to restore the window or enable optional startup at sign-in. To upgrade, exit the previous version and extract the new archive into a fresh directory.

## Connecting over SSH

1. Verify the host fingerprint with your administrator and add the trusted key to `known_hosts`. A custom host key file is an independent trust store.
2. Right-click the orb and open connection settings. Enter the hostname, port and username or import supported fields from `~/.ssh/config`. Choose a private key, passphrase-protected key, SSH agent or session password.
3. Test, then save and connect. Monitor one host at a time. Network failures trigger retries after 1, 2, 4, 8, 16 and then 30 seconds. Authentication errors, host key changes and invalid frames require manual review.

<img src="docs/images/demo_settings.png" width="720" alt="Connection settings with synthetic data">

## Reading the orb

![CPU usage thresholds](docs/images/demo_orb_states.png)

- The orb shows total CPU utilization. Blue marks your share and orange marks other load. Click to expand or collapse, drag to snap to an edge, or enable hover and pin the card.
- The card shows core usage, memory, load, recent trends and up to nine jobs when space permits. SimOrb reads Spectre’s `tran: time = …`, `current / stop (progress%)` and compact `......9......8` progress formats, including SI-prefixed percentages. It uses `time left` from the latest progress record when available. If the field is missing or invalid, SimOrb estimates remaining time from progress and elapsed time. Compact progress appears with ≈ after the first complete marker. Sparse markers do not trigger slow-step warnings. Some stages such as PSS may show only a stage label.
- With no relevant EDA jobs, the card shows your active processes, PIDs, threads, CPU and memory. Digital regression pass/fail parsing is outside this release.

<p align="center">
  <img src="docs/images/demo_eda_panel.png" width="46%" alt="Simulation progress">
  <img src="docs/images/demo_general_panel.png" width="46%" alt="General processes">
</p>

## Command line

Use `./SimOrb` on Linux, `.\SimOrb.exe` on Windows or `python -m simorb` from an installed source checkout.

| Arguments | Purpose |
| --- | --- |
| `--demo` or `--demo --demo-mode general` | Offline synthetic workloads without SSH |
| `--config` or `--profile "Lab"` | Open settings or select a saved profile |
| `--local`, `--ssh` or `--check` | Linux only. Local, selected SSH host or diagnostic check |
| `--export-demo-shots shots` or `--version` | Export demo screenshots or report the version |
| `--licenses` | View the embedded notices on Windows |

## Privacy and security

The read-only probe uses system counters and processes belonging to the current Unix UID. Shared Unix accounts cannot distinguish individual people. The probe reads up to the last 10 KiB of a discovered `spectre.out`. General process names do not include command-line arguments. Use demo mode before sharing screenshots.

SSH uses a single persistent connection. The remote host needs Python 3.6 or later, preferably a maintained release. The probe arrives over standard input, installs no service and exits on EOF, a quit request or 25 seconds of inactivity.

Passwords and passphrases stay in the current process. Configuration includes hostnames, usernames and paths. Keep it private. Settings live under `%APPDATA%\SimOrb` on Windows or `$XDG_CONFIG_HOME/simorb` on Linux, defaulting to `~/.config/simorb`.

## Development and packaging

Use a virtual environment with Tk and Python 3.10 or later. Portable builds need none of these setup commands.

```sh
python -m pip install --require-hashes --only-binary=:all: -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m simorb --demo
python -m pytest -q
python scripts/audit_leaks.py
```

Build on Windows with `.\scripts\build_exe.ps1 -MakePortableZip`. On an x86-64 Linux build host with Python 3.11+, pip, curl, Docker, Xvfb and xauth, run `bash scripts/linux/ci.sh "$HOME/simorb-build-1.1.2"` with a new path. The script fetches verified inputs, builds in an offline EL7 container, then tests the extracted archive under Xvfb. Outputs are under `work/out/`. CI builds and checks both archives on main and release tags.

Windows uses system fonts by default. An optional local font installer is available via `python scripts/download_fonts.py`. The Linux package includes Noto Sans CJK SC.

SimOrb is [MIT licensed](LICENSE). Retain the full archive, notices and source materials when redistributing. See [third-party notices](THIRD_PARTY_NOTICES.md).
