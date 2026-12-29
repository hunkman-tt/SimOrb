<#
.SYNOPSIS
    Build a standalone zero-console Windows executable (SimOrb.exe) via PyInstaller.

.DESCRIPTION
    Generates the Frost Porcelain ICO dynamically, runs the zero-leak audit gate,
    and packages SimOrb into dist\SimOrb.exe (plus an optional portable zip archive).
    Proprietary font binaries (fonts\*.ttf) are NOT bundled by default.

.EXAMPLE
    .\scripts\build_exe.ps1
    .\scripts\build_exe.ps1 -MakePortableZip
#>

[CmdletBinding()]
param(
    [switch]$OneDir,
    [switch]$MakePortableZip,
    [switch]$LocalPreview,
    [string]$PythonExe = "python"
)

$ErrorActionPreference = "Stop"
if ($OneDir -and $MakePortableZip) { throw "Portable ZIP requires one-file mode" }
$OldPythonPath = $env:PYTHONPATH
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $RepoRoot

try {
    Write-Host "[SimOrb Build] Repository root: $RepoRoot" -ForegroundColor Cyan

    $AuditArgs = @("scripts/audit_leaks.py")
    if ($LocalPreview) { $AuditArgs += "--workspace-only" }
    & $PythonExe @AuditArgs
    if ($LASTEXITCODE -ne 0) { throw "Leak audit failed" }

    Write-Host "[2/4] Verifying PyInstaller..." -ForegroundColor Cyan
    & $PythonExe -c "import PyInstaller; print('PyInstaller', PyInstaller.__version__)"
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller is not installed. Run: pip install pyinstaller"
    }

    Write-Host "[3/4] Generating build\app.ico..." -ForegroundColor Cyan
    $BuildDir = Join-Path $RepoRoot "build"
    $DistDir = Join-Path $RepoRoot "dist"
    if ($LocalPreview) { $DistDir = Join-Path $BuildDir "local_preview" }
    & $PythonExe scripts/release_materials.py
    if ($LASTEXITCODE -ne 0) { throw "License or source verification failed" }
    New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null
    $IconPath = Join-Path $BuildDir "app.ico"

    $env:PYTHONPATH = Join-Path $RepoRoot "src"
    & $PythonExe -c "import sys; from pathlib import Path; from simorb.icons import ensure_app_icon; ensure_app_icon(Path(sys.argv[1]), force=True)" $IconPath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $IconPath)) {
        throw "Failed to generate app.ico"
    }

    Write-Host "[4/4] Packaging SimOrb.exe with PyInstaller..." -ForegroundColor Cyan
    $PyArgs = @(
        "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath", $DistDir,
        "--specpath", $BuildDir,
        "--add-data", "${BuildDir}\materials\licenses;licenses",
        "--windowed",
        "--name", "SimOrb",
        "--icon", $IconPath,
        "--paths", (Join-Path $RepoRoot "src"),
        "--collect-submodules", "simorb",
        "--add-data", "$(Join-Path $RepoRoot 'src/simorb/spectre_parser.py');simorb",
        "--hidden-import", "paramiko",
        "--hidden-import", "PIL._tkinter_finder"
    )

    if ($OneDir) {
        $PyArgs += "--onedir"
    } else {
        $PyArgs += "--onefile"
    }

    $PyArgs += (Join-Path $RepoRoot "src\simorb\__main__.py")
    & $PythonExe @PyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }

    $ExePath = if ($OneDir) {
        Join-Path $DistDir "SimOrb\SimOrb.exe"
    } else {
        Join-Path $DistDir "SimOrb.exe"
    }
    if (-not (Test-Path $ExePath)) {
        throw "Expected output executable not found: $ExePath"
    }
    $SizeMB = [Math]::Round((Get-Item $ExePath).Length / 1MB, 2)
    Write-Host "[OK] Built executable: $ExePath ($SizeMB MB)" -ForegroundColor Green

    if ($MakePortableZip) {
        $ZipPath = Join-Path $DistDir "SimOrb-windows-x64-portable.zip"
        & $PythonExe scripts/release_materials.py --pack $ZipPath
        if ($LASTEXITCODE -ne 0) { throw "Archive creation failed" }
        & $PythonExe scripts/release_materials.py --verify $ZipPath
        if ($LASTEXITCODE -ne 0) { throw "Artifact verification failed" }
        Write-Host "[OK] Portable archive created: $ZipPath" -ForegroundColor Green
    }
}
finally {
    $env:PYTHONPATH = $OldPythonPath
    Pop-Location
}
