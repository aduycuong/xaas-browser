"""Builds the app with PyInstaller (one folder, no console window), on the system it runs on (no cross builds):

- Windows: dist/XaasBrowser/XaasBrowser.exe, zipped as dist/XaasBrowser-<version>-windows-<arch>.zip
- macOS: dist/XaasBrowser.app (menu bar only, no Dock icon), zipped as dist/XaasBrowser-<version>-macos-<arch>.zip

Run with the venv's Python: `python build.py`. The macOS app is signed ad hoc only (not with a Developer ID, not
notarized): a downloaded copy has to be opened with right click > Open the first time.
"""

import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
NAME = "XaasBrowser"
BUNDLE_ID = "im.xaas.browser"


def run(*args: str | Path) -> None:
    print("+", " ".join(str(arg) for arg in args), flush=True)
    subprocess.run([str(arg) for arg in args], check=True, cwd=ROOT)


def main() -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from xaas_browser import __version__
    from xaas_browser.ui.logo import write_icon

    system = platform.system()
    if system not in ("Windows", "Darwin"):
        sys.exit(f"Builds are made on Windows or macOS, not {system}.")
    mac = system == "Darwin"
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())

    icon = ROOT / "build" / ("xaas-browser.icns" if mac else "xaas-browser.ico")
    icon.parent.mkdir(parents=True, exist_ok=True)
    write_icon(icon)

    hidden = ["pystray._darwin", "keyring.backends.macOS"] if mac else ["pystray._win32", "keyring.backends.Windows"]
    args: list[str | Path] = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME, "--icon", icon]
    args += ["--collect-all", "browser_use", "--collect-all", "aiortc", "--collect-all", "av", "--collect-data", "cdp_use"]
    for module in hidden:
        args += ["--hidden-import", module]
    if mac:
        args += ["--osx-bundle-identifier", BUNDLE_ID]
    run(*args, ROOT / "src" / "xaas_browser" / "__main__.py")

    if mac:
        app = DIST / f"{NAME}.app"
        info_path = app / "Contents" / "Info.plist"
        info = plistlib.loads(info_path.read_bytes())
        # A menu bar app: no Dock icon, no app menu.
        info.update({"LSUIElement": True, "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__, "CFBundleDisplayName": "XAAS Browser"})
        info_path.write_bytes(plistlib.dumps(info))
        # Info.plist changed after PyInstaller signed the bundle: sign it again (ad hoc), or macOS calls it damaged.
        run("codesign", "--force", "--deep", "--sign", "-", app)
        archive = DIST / f"{NAME}-{__version__}-macos-{arch}.zip"
        archive.unlink(missing_ok=True)
        run("ditto", "-c", "-k", "--keepParent", app, archive)
    else:
        archive = DIST / f"{NAME}-{__version__}-windows-{arch}.zip"
        archive.unlink(missing_ok=True)
        shutil.make_archive(str(archive.with_suffix("")), "zip", DIST, NAME)
    print(f"Built {archive}", flush=True)


if __name__ == "__main__":
    main()
