# Builds the app into dist\EasyFit Pricing\ and, when Inno Setup 6 is installed,
# the installer dist\EasyFit Pricing Setup <version>.exe.
#
#     powershell -ExecutionPolicy Bypass -File packaging\build.ps1
#     powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -SkipTests

param([switch]$SkipTests)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    throw "No .venv found. Create it first: python -m venv .venv, then .venv\Scripts\pip install -r requirements.txt -r requirements-build.txt"
}
if (-not (Test-Path (Join-Path $root ".venv\Lib\site-packages\PyInstaller"))) {
    throw "PyInstaller is not installed. Run: .venv\Scripts\pip install -r requirements-build.txt"
}

Push-Location $root
try {
    if (-not $SkipTests) {
        & $python -m pytest -q
        if ($LASTEXITCODE -ne 0) { throw "Tests failed, so nothing was built." }
    }

    if (-not (Test-Path "packaging\easyfit.ico")) {
        & $python packaging\make_icon.py
        if ($LASTEXITCODE -ne 0) { throw "Could not draw the icon." }
    }

    $version = (Select-String -Path "main.py" -Pattern '^APP_VERSION = "([\d.]+)"').Matches[0].Groups[1].Value
    Write-Host "Building EasyFit Pricing $version"

    & $python -m PyInstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build packaging\easyfit.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    Write-Host "App folder: dist\EasyFit Pricing\"

    $iscc = @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1

    if ($iscc) {
        & $iscc /Q "/DAppVersion=$version" packaging\installer.iss
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }
        Write-Host "Installer: dist\EasyFit Pricing Setup $version.exe"
    } else {
        Write-Host "Inno Setup 6 was not found, so no installer was made (the app folder is ready)."
    }
} finally {
    Pop-Location
}
