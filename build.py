"""Builds the app with PyInstaller (one folder, no console window), on the system it runs on (no cross builds):

- Windows: dist/XaasBrowser/XaasBrowser.exe, and the installer dist/XaasBrowser-Setup.exe (Inno Setup 6:
  installer/windows.iss; its compiler ISCC.exe from INNO_SETUP_COMPILER, the PATH or where it installs)
- macOS: dist/XaasBrowser.app (menu bar only, no Dock icon), and dist/XaasBrowser.dmg (the app and a link to
  Applications, to drag it there)
- Linux (Ubuntu 24.04 and later, x64): dist/XaasBrowser/XaasBrowser, and the package dist/XaasBrowser-linux-amd64.deb
  (/opt/xaas-browser, `xaas-browser` on the PATH, an entry in the applications menu). The tray icon needs PyGObject
  and the Ayatana AppIndicator library at build time (see the workflow).

Run with the venv's Python: `python build.py`. On macOS, signing and notarizing come from the environment:

- MACOS_SIGN_IDENTITY: a "Developer ID Application: ..." certificate in the keychain. The app is signed with it, with
  the hardened runtime and ENTITLEMENTS. Without it the app is signed ad hoc, and a downloaded copy has to be opened
  with right click > Open the first time.
- Notarizing (only with an identity), either an App Store Connect API key (NOTARY_KEY_PATH to the .p8, NOTARY_KEY_ID,
  NOTARY_ISSUER_ID) or an Apple ID (NOTARY_APPLE_ID, NOTARY_PASSWORD: an app-specific password, NOTARY_TEAM_ID). The
  app and the disk image are both notarized and stapled, so they open offline too.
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
    if system not in ("Windows", "Darwin", "Linux"):
        sys.exit(f"Builds are made on Windows, macOS or Linux, not {system}.")
    mac = system == "Darwin"
    linux = system == "Linux"

    icon = ROOT / "build" / ("xaas-browser.icns" if mac else "xaas-browser.png" if linux else "xaas-browser.ico")
    icon.parent.mkdir(parents=True, exist_ok=True)
    write_icon(icon)

    hidden = {
        "Darwin": ["pystray._darwin", "keyring.backends.macOS"],
        "Windows": ["pystray._win32", "keyring.backends.Windows"],
        # The tray: AppIndicator (Ubuntu's dock shows it, with its menu), GTK or X11 when it is missing.
        "Linux": ["pystray._appindicator", "pystray._gtk", "pystray._xorg", "keyring.backends.SecretService", "keyring.backends.kwallet", "gi.repository.AyatanaAppIndicator3", "gi.repository.Gtk"],
    }[system]
    args: list[str | Path] = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME]
    if not linux:
        args += ["--icon", icon]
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
        # Info.plist changed after PyInstaller signed the bundle: sign the bundle again, or macOS calls it damaged.
        if identity:
            run("codesign", "--force", "--options", "runtime", "--timestamp", "--entitlements", entitlements, "--sign", identity, app)
            run("codesign", "--verify", "--deep", "--strict", "--verbose=2", app)
            notarize(app)
        else:
            run("codesign", "--force", "--deep", "--sign", "-", app)
        output = disk_image(app, identity)
    elif linux:
        output = debian_package(__version__, icon)
    else:
        output = installer(__version__)
    print(f"Built {output}", flush=True)


def disk_image(app: Path, identity: str) -> Path:
    """dist/XaasBrowser.dmg: the app beside a link to Applications. Signed and notarized when the app is."""
    staging = ROOT / "build" / "dmg"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    run("ditto", app, staging / app.name)
    (staging / "Applications").symlink_to("/Applications")
    image = DIST / f"{NAME}.dmg"
    image.unlink(missing_ok=True)
    run("hdiutil", "create", "-volname", "XAAS Browser", "-srcfolder", staging, "-ov", "-format", "UDZO", image)
    if identity:
        run("codesign", "--force", "--timestamp", "--sign", identity, image)
        notarize(image)
    return image


def debian_package(version: str, icon: Path) -> Path:
    """dist/XaasBrowser-linux-amd64.deb: the app in /opt/xaas-browser, `xaas-browser` on the PATH and an entry in the
    applications menu."""
    root = ROOT / "build" / "deb"
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree(DIST / NAME, root / "opt" / "xaas-browser", symlinks=True)
    (root / "usr" / "bin").mkdir(parents=True)
    (root / "usr" / "bin" / "xaas-browser").symlink_to(f"/opt/xaas-browser/{NAME}")
    icons = root / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps"
    icons.mkdir(parents=True)
    shutil.copyfile(icon, icons / "xaas-browser.png")
    applications = root / "usr" / "share" / "applications"
    applications.mkdir(parents=True)
    (applications / "xaas-browser.desktop").write_text(
        f"[Desktop Entry]\n"
        f"Type=Application\n"
        f"Name=XAAS Browser\n"
        f"Comment=Lets your xaas.im workflows use Google Chrome on this computer\n"
        f"Exec=/opt/xaas-browser/{NAME}\n"
        f"Icon=xaas-browser\n"
        f"Terminal=false\n"
        f"Categories=Network;\n"
        f"StartupNotify=false\n",
        encoding="utf-8",
    )
    size_kb = sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink()) // 1024
    (root / "DEBIAN").mkdir()
    # Depends: the tray icon with its menu (Ubuntu's dock shows AppIndicator icons).
    (root / "DEBIAN" / "control").write_text(
        f"Package: xaas-browser\n"
        f"Version: {version}\n"
        f"Architecture: amd64\n"
        f"Maintainer: XAAS <noreply@xaas.im>\n"
        f"Installed-Size: {size_kb}\n"
        f"Depends: libgtk-3-0t64 | libgtk-3-0, libayatana-appindicator3-1, gir1.2-ayatanaappindicator3-0.1\n"
        f"Recommends: google-chrome-stable\n"
        f"Section: web\n"
        f"Priority: optional\n"
        f"Homepage: https://github.com/aduycuong/xaas-browser\n"
        f"Description: XAAS Browser\n"
        f" Lets your workflows on xaas.im use Google Chrome on this computer: Remote control and Browser tasks.\n",
        encoding="utf-8",
    )
    for path in [root, *root.rglob("*")]:
        if path.is_dir() and not path.is_symlink():
            path.chmod(0o755)
    package = DIST / f"{NAME}-linux-amd64.deb"
    package.unlink(missing_ok=True)
    run("dpkg-deb", "--build", "--root-owner-group", root, package)
    run("dpkg-deb", "--info", package)
    return package


def installer(version: str) -> Path:
    """dist/XaasBrowser-Setup.exe from dist/XaasBrowser, with Inno Setup's compiler."""
    candidates = [os.environ.get("INNO_SETUP_COMPILER", ""), shutil.which("iscc") or ""]
    candidates += [str(Path(os.environ.get(root, "")) / "Inno Setup 6" / "ISCC.exe") for root in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    compiler = next((path for path in candidates if path and Path(path).is_file()), None)
    if compiler is None:
        sys.exit("Inno Setup 6 is not installed (https://jrsoftware.org/isinfo.php), or set INNO_SETUP_COMPILER to its ISCC.exe.")
    setup = DIST / f"{NAME}-Setup.exe"
    setup.unlink(missing_ok=True)
    run(compiler, f"/DAppVersion={version}", f"/DSourceDir={DIST / NAME}", f"/DOutputDir={DIST}", ROOT / "installer" / "windows.iss")
    return setup


def notary_credentials() -> list[str] | None:
    env = os.environ
    if env.get("NOTARY_KEY_PATH") and env.get("NOTARY_KEY_ID") and env.get("NOTARY_ISSUER_ID"):
        return ["--key", env["NOTARY_KEY_PATH"], "--key-id", env["NOTARY_KEY_ID"], "--issuer", env["NOTARY_ISSUER_ID"]]
    if env.get("NOTARY_APPLE_ID") and env.get("NOTARY_PASSWORD") and env.get("NOTARY_TEAM_ID"):
        return ["--apple-id", env["NOTARY_APPLE_ID"], "--password", env["NOTARY_PASSWORD"], "--team-id", env["NOTARY_TEAM_ID"]]
    return None


def notarize(path: Path) -> None:
    """Sends the app or the disk image to Apple's notary service, waits for it, and staples the ticket. Skipped without
    credentials."""
    credentials = notary_credentials()
    if credentials is None:
        print("Not notarized: no notary credentials in the environment.", flush=True)
        return
    upload = path
    if path.suffix == ".app":
        # The notary service takes a zip, a disk image or a package, not a folder.
        upload = ROOT / "build" / f"{path.stem}-notarize.zip"
        upload.unlink(missing_ok=True)
        run("ditto", "-c", "-k", "--keepParent", path, upload)
    print("+ xcrun notarytool submit", upload.name, "--wait", flush=True)
    submitted = subprocess.run(["xcrun", "notarytool", "submit", str(upload), *credentials, "--wait", "--output-format", "json"], cwd=ROOT, capture_output=True, text=True)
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
    if upload != path:
        upload.unlink()
    run("xcrun", "stapler", "staple", path)
    run("xcrun", "stapler", "validate", path)


if __name__ == "__main__":
    main()
