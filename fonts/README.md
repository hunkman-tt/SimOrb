# Optional Fonts Directory

SimOrb does **not** bundle or redistribute proprietary `.ttf` font binaries in this repository (all `fonts/*.ttf` files are ignored by `.gitignore`).

Without any extra fonts installed, SimOrb renders cleanly using your Windows system fonts (`Noto Sans SC`, `Microsoft YaHei`, `Segoe UI`) with 2× full-canvas supersampling.

## Optional: HarmonyOS Sans SC

If you want the unified tabular-digit HarmonyOS Sans SC typography locally:

```bash
python scripts/download_fonts.py
```

This downloads the official `HarmonyOS Sans SC` (`Regular`, `Medium`, `Bold`) font files directly into your user configuration directory:

```text
%APPDATA%\SimOrb\fonts\
```

Please review Huawei's **HarmonyOS Sans Fonts License Agreement** before redistributing any packaged binary that includes font files. See `THIRD_PARTY_NOTICES.md` for details.
