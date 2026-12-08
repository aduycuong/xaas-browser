# Builds dist\XaasBrowser\XaasBrowser.exe with PyInstaller (one folder, no console window).
$ErrorActionPreference = "Stop"
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Create the venv first: py -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e "".[dev]""" }
& $python -m PyInstaller --noconfirm --clean --windowed --name XaasBrowser `
  --collect-all browser_use --collect-all aiortc --collect-all av --collect-data cdp_use `
  --hidden-import keyring.backends.Windows --hidden-import pystray._win32 `
  (Join-Path $PSScriptRoot "src\xaas_browser\__main__.py")
