"""Builds the app with PyInstaller (one folder, no console window), on the system it runs on (no cross builds):

- Windows: dist/XaasBrowser/XaasBrowser.exe, zipped as dist/XaasBrowser-<version>-windows-<arch>.zip
- macOS: dist/XaasBrowser.app (menu bar only, no Dock icon), zipped as dist/XaasBrowser-<version>-macos-<arch>.zip

Run with the venv's Python: `python build.py`. On macOS, signing and notarizing come from the environment:

- MACOS_SIGN_IDENTITY: a "Developer ID Application: ..." certificate in the keychain. The app is signed with it, with
  the hardened runtime and ENTITLEMENTS. Without it the app is signed ad hoc, and a downloaded copy has to be opened
  with right click > Open the first time.
- Notarizing (only with an identity), either an App Store Connect API key (NOTARY_KEY_PATH to the .p8, NOTARY_KEY_ID,
  NOTARY_ISSUER_ID) or an Apple ID (NOTARY_APPLE_ID, NOTARY_PASSWORD: an app-specific password, NOTARY_TEAM_ID). The
  ticket is stapled to the app before it is zipped, so it opens offline too.
"""

import json
import os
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
#: The hardened runtime with what Python needs: ctypes and cffi make executable memory, and the bundled libraries load
#: one another.
ENTITLEMENTS = {
    "com.apple.security.cs.allow-jit": True,
    "com.apple.security.cs.allow-unsigned-executable-memory": True,
    "com.apple.security.cs.disable-library-validation": True,
}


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
    identity = os.environ.get("MACOS_SIGN_IDENTITY", "").strip() if mac else ""
    entitlements = ROOT / "build" / "entitlements.plist"
    if mac:
        args += ["--osx-bundle-identifier", BUNDLE_ID]
        if identity:
            entitlements.write_bytes(plistlib.dumps(ENTITLEMENTS))
            # PyInstaller signs each library and the bundle with the hardened runtime and a timestamp.
            args += ["--codesign-identity", identity, "--osx-entitlements-file", entitlements]
    run(*args, ROOT / "src" / "xaas_browser" / "__main__.py")

    if mac:
        app = DIST / f"{NAME}.app"
        info_path = app / "Contents" / "Info.plist"
        info = plistlib.loads(info_path.read_bytes())
        # A menu bar app: no Dock icon, no app menu.
        info.update({"LSUIElement": True, "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__, "CFBundleDisplayName": "XAAS Browser"})
        info_path.write_bytes(plistlib.dumps(info))
        archive = DIST / f"{NAME}-{__version__}-macos-{arch}.zip"
        archive.unlink(missing_ok=True)
        # Info.plist changed after PyInstaller signed the bundle: sign the bundle again, or macOS calls it damaged.
        if identity:
            run("codesign", "--force", "--options", "runtime", "--timestamp", "--entitlements", entitlements, "--sign", identity, app)
            run("codesign", "--verify", "--deep", "--strict", "--verbose=2", app)
            notarize(app, archive)
        else:
            run("codesign", "--force", "--deep", "--sign", "-", app)
        run("ditto", "-c", "-k", "--keepParent", app, archive)
    else:
        archive = DIST / f"{NAME}-{__version__}-windows-{arch}.zip"
        archive.unlink(missing_ok=True)
        shutil.make_archive(str(archive.with_suffix("")), "zip", DIST, NAME)
    print(f"Built {archive}", flush=True)


def notary_credentials() -> list[str] | None:
    env = os.environ
    if env.get("NOTARY_KEY_PATH") and env.get("NOTARY_KEY_ID") and env.get("NOTARY_ISSUER_ID"):
        return ["--key", env["NOTARY_KEY_PATH"], "--key-id", env["NOTARY_KEY_ID"], "--issuer", env["NOTARY_ISSUER_ID"]]
    if env.get("NOTARY_APPLE_ID") and env.get("NOTARY_PASSWORD") and env.get("NOTARY_TEAM_ID"):
        return ["--apple-id", env["NOTARY_APPLE_ID"], "--password", env["NOTARY_PASSWORD"], "--team-id", env["NOTARY_TEAM_ID"]]
    return None


def notarize(app: Path, archive: Path) -> None:
    """Sends the app to Apple's notary service, waits for it, and staples the ticket. Skipped without credentials."""
    credentials = notary_credentials()
    if credentials is None:
        print("Not notarized: no notary credentials in the environment.", flush=True)
        return
    run("ditto", "-c", "-k", "--keepParent", app, archive)
    print("+ xcrun notarytool submit", archive.name, "--wait", flush=True)
    submitted = subprocess.run(["xcrun", "notarytool", "submit", str(archive), *credentials, "--wait", "--output-format", "json"], cwd=ROOT, capture_output=True, text=True)
    print(submitted.stdout, submitted.stderr, flush=True)
    result: dict[str, str] = {}
    try:
        result = json.loads(submitted.stdout)
    except ValueError:
        pass
    if submitted.returncode != 0 or result.get("status") != "Accepted":
        if result.get("id"):
            # Apple's log says which file was refused and why.
            subprocess.run(["xcrun", "notarytool", "log", result["id"], *credentials], cwd=ROOT)
        sys.exit(f"Notarization failed: {result.get('status') or submitted.returncode}")
    archive.unlink()
    run("xcrun", "stapler", "staple", app)
    run("xcrun", "stapler", "validate", app)


if __name__ == "__main__":
    main()
