# Builds dist\XaasBrowser\XaasBrowser.exe with PyInstaller (one folder, no console window).
$ErrorActionPreference = "Stop"
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Create the venv first: py -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e "".[dev]""" }
# The exe's icon: the globe of the tray, written as a multi-size .ico into build\.
$icon = Join-Path $PSScriptRoot "build\xaas-browser.ico"
New-Item -ItemType Directory -Force (Split-Path $icon) | Out-Null
& $python -c "import sys, pathlib; from xaas_browser.ui.logo import write_icon; write_icon(pathlib.Path(sys.argv[1]))" $icon
if ($LASTEXITCODE -ne 0) { throw "Writing the icon failed" }
& $python -m PyInstaller --noconfirm --clean --windowed --name XaasBrowser --icon $icon `
  --collect-all browser_use --collect-all aiortc --collect-all av --collect-data cdp_use `
  --hidden-import keyring.backends.Windows --hidden-import pystray._win32 `
  (Join-Path $PSScriptRoot "src\xaas_browser\__main__.py")
