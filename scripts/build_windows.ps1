$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
$AppName = 'WhatsAppClient'
$DistDir = Join-Path $Root 'dist'
$Zip = Join-Path $DistDir "$AppName-windows-x86_64.zip"

if (Get-Command pyinstaller -ErrorAction SilentlyContinue) {
    $PyInstaller = 'pyinstaller'
} elseif (Test-Path (Join-Path $Root '.venv\Scripts\pyinstaller.exe')) {
    $PyInstaller = Join-Path $Root '.venv\Scripts\pyinstaller.exe'
} else {
    throw 'PyInstaller not found. Install it with: pip install -r requirements.txt'
}

New-Item -ItemType Directory -Force -Path $DistDir | Out-Null

& $PyInstaller --clean `
  --name $AppName `
  --windowed `
  --noconfirm `
  --optimize 2 `
  --exclude-module tkinter `
  --exclude-module unittest `
  --exclude-module pydoc `
  --exclude-module doctest `
  --exclude-module test `
  --exclude-module distutils `
  --exclude-module setuptools `
  --exclude-module pip `
  --exclude-module wheel `
  --exclude-module numpy `
  --exclude-module pandas `
  --exclude-module matplotlib `
  --exclude-module scipy `
  --exclude-module IPython `
  --exclude-module jupyter `
  --exclude-module pytest `
  --icon (Join-Path $Root 'whatsapp_icon.png') `
  --add-data "$(Join-Path $Root 'whatsapp_icon.png');." `
  (Join-Path $Root 'main.py')

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

$AppDir = Join-Path $DistDir $AppName
if (-not (Test-Path $AppDir)) {
    throw "Expected build output missing: $AppDir"
}

Compress-Archive -Path $AppDir -DestinationPath $Zip -Force
python (Join-Path $Root 'scripts\generate_checksums.py') $Zip
Write-Host "Windows archive: $Zip"
