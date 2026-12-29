# SimOrb redistribution notices

SimOrb source is MIT licensed. See LICENSE. Third-party components retain their
own licenses. The supported Windows distribution is the complete portable ZIP.
Keep the accompanying licenses, inventory and sources together. The executable
also displays the bundled texts with `SimOrb.exe --licenses`.

## Runtime and build components

- [Paramiko](https://www.paramiko.org/) provides SSH. Paramiko and its use here
  are covered by GNU LGPL version 2.1. The archive includes the full license
  under `licenses/paramiko/`, the corresponding unmodified source in
  `paramiko-source.tar.gz` and the application source in `SimOrb-source.zip`.
  Recipients may modify the application for their own use and reverse engineer
  it to debug those modifications. They may rebuild with a modified library.
- [Pillow](https://python-pillow.org/) renders the interface. The locked wheel
  declares MIT-CMU. Its complete license and bundled notices are in
  `licenses/pillow/`. Earlier installations may have different metadata.
- CPython is distributed under the PSF license and included notices. See
  `licenses/Python.txt`, `Tcl.txt` and `Tk.txt` for the runtime and GUI.
- The build environment also contains bcrypt, cryptography, cffi, pycparser,
  Invoke and PyNaCl (including libsodium notices). See their individual
  directories under `licenses/`. The inventory includes build and test tools
  even when they are absent from the executable.
- [PyInstaller](https://pyinstaller.org/en/stable/license.html) uses GPL v2
  with a distribution exception for the bootloader and Apache 2.0 for certain
  files. See `licenses/pyinstaller/`. The exception does not change the
  licenses of bundled libraries.

## Linux portable build

Keep the full directory, including `source/`, `inventory.json`, the Paramiko
source archive and `licenses/`. Linux uses Noto Sans CJK SC under SIL OFL
1.1 (OFL.txt). Portions of this software are copyright © The FreeType
Project. All rights reserved. See FTL.TXT. The JPEG implementation is based
in part on the work of the Independent JPEG Group (README, README-turbo.txt).
See zlib.txt for zlib and COPYING3 and COPYING.RUNTIME for the GCC runtime
and its runtime library exception.

For a modified Paramiko build, prepare the offline environment described
in `source/scripts/linux/README.md`. Modify the installed library using the
matching source as in step 3 below, retain its version metadata and run
the Linux build script. Supply matching sources for any redistributed changes.

## Rebuilding with a modified Paramiko on Windows

1. Extract the application source, including scripts and the dependency lock.
   Use Windows x64 with CPython 3.11.9 and Tcl/Tk. Create and activate a fresh
   virtual environment in the extracted source directory.
2. Run `python -m pip install --require-hashes --only-binary=:all: -r requirements.lock`.
3. Extract the supplied Paramiko source into a separate directory. Modify its
   Python modules as desired. Copy the modified `paramiko` package over the
   environment's installed package, keeping its distribution metadata.
4. Run `python -m pytest -q` and `.\scripts\build_exe.ps1 -LocalPreview -MakePortableZip`.
   The executable is under `build/local_preview/`. This rebuild uses the
   installed modules. Network access is used to retrieve verified upstream
   materials. The generated upstream source archive remains unmodified.
   Anyone redistributing a modified library must supply the matching modified
   source, change notices and all applicable license materials.

## Optional HarmonyOS Sans SC

Copyright Huawei Technologies Co., Ltd. Use is subject to the HarmonyOS Sans
Fonts License Agreement available through [Huawei](https://developer.huawei.com/consumer/cn/design/resource/).
The repository and portable archives exclude HarmonyOS font binaries.
The optional downloader verifies a specific official archive and installs
locally. Screenshots are raster previews. Do not infer redistribution rights
for font files from SimOrb's MIT license.
