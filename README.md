# XAAS Browser

A small app for Windows, macOS and Ubuntu that lets your workflows on [xaas.im](https://xaas.im) use a **real Google Chrome
on your own computer**: your IP, your sign-ins, a normal browser fingerprint. You can watch and control that Chrome
from xaas.im (Remote control), and workflows can have it do tasks described in words (the Browser task node).

This repository holds the app's full source, so that anyone can check what it does before installing it.

## Download

| System | File |
| --- | --- |
| macOS (Apple silicon) | [XaasBrowser.dmg](https://github.com/aduycuong/xaas-browser/releases/latest/download/XaasBrowser.dmg) |
| Windows 10 / 11 (64-bit) | [XaasBrowser-Setup.exe](https://github.com/aduycuong/xaas-browser/releases/latest/download/XaasBrowser-Setup.exe) |
| Ubuntu 24.04 or later (64-bit) | [XaasBrowser-linux-amd64.deb](https://github.com/aduycuong/xaas-browser/releases/latest/download/XaasBrowser-linux-amd64.deb) |

All versions are on the [Releases](https://github.com/aduycuong/xaas-browser/releases) page. Google Chrome must be
installed.

- **macOS**: open the `.dmg` and drag **XaasBrowser** to Applications, then open it. The app is signed with an Apple
  Developer ID and notarized by Apple. It lives in the menu bar (no Dock icon).
- **Windows**: run `XaasBrowser-Setup.exe`. It installs for your user only (no administrator rights needed), adds XAAS
  Browser to the Start menu and, if you keep the option, starts it with Windows. The installer is not signed yet, so
  SmartScreen may say "Windows protected your PC": choose **More info → Run anyway**. The app lives in the system tray
  (next to the clock).
- **Ubuntu**: install the package with `sudo apt install ./XaasBrowser-linux-amd64.deb` (or open it with App
  Center), then open **XAAS Browser** from the applications. Its icon shows in the top bar. On other desktops
  (Fedora, Debian with plain GNOME) the icon needs the AppIndicator extension.

## Connect it to xaas.im

1. On xaas.im: **Connections → New → Browser → Create pairing code**. The code looks like `K7P2-9QXM@xaas.im` and works
   once, for 10 minutes.
2. In the app's tray / menu bar icon, choose **Pair with XAAS…** and paste the code.
3. The connection on xaas.im turns **Online**. Open **Remote control** to see this Chrome and sign in to your sites.

Menu: version and status, **Pair with XAAS…**, **Headless (no window)**, **Restart Chrome**, **Open data folder**, **Open logs**,
**Unpair**, **Quit**.

Pages in this Chrome are 1440 × 900 by default (portrait sizes such as 1080 × 1920 suit long social posts), whatever the size of your screen: Remote control stays sharp and the
agent sees the same page on every computer. Change it on xaas.im in the connection's **Device** section (**Page size**).
On a screen smaller than the page, the Chrome window shows part of it; Remote control still shows all of it.

## What the app can and cannot do

**Its own Chrome profile.** The app starts Google Chrome with a separate profile of its own. It does not open,
read or change your everyday Chrome profile, its passwords, cookies or history. Sites you sign in to through Remote
control stay signed in in the app's profile only. No extension is added to that Chrome.

**No open port.** Nothing on the internet can connect to your computer through the app. The app only connects out:

| To | For |
| --- | --- |
| `https://xaas.im/api/browser-agent/*` | pairing, a heartbeat every 30 seconds (online, Chrome running, viewers), the steps and results of tasks |
| xaas.im's Firebase Realtime Database (Google) | reading the commands for this computer (start / stop Remote control, start / stop a task) |
| WebRTC, peer to peer or through xaas.im's relay servers | the Remote control picture and your clicks and keys, only while someone views it |
| The websites Chrome opens | like any browser |

**Only commands it knows.** xaas.im can ask the app to: start or stop Remote control, restart Chrome, run or stop a
Browser task. Nothing else: it cannot run programs, read your files or reach other apps. Commands it does not know are
ignored.

**Remote control** shows the app's Chrome (not your screen or other windows) to people in your xaas.im workspace who
open it, and passes their clicks and keys to that Chrome only.

**Browser tasks.** When a workflow runs a Browser task, an AI model reads the pages of the app's Chrome (text and
screenshots) and decides what to click or type, step by step, until the task is done. While a task runs:

- the pages it sees go through xaas.im to the AI model chosen in the node (Browser Use, Anthropic or OpenAI);
- the app holds no AI key: each task gets a token valid for that task only, and xaas.im counts and bills its use;
- every step is shown live on xaas.im, where **Stop** ends the task; the menu shows **Running task: …**;
- one task runs at a time;
- screenshots are kept only when the task asks for them and the node chose a folder, in that workspace's Files.

Sign in to sites yourself through Remote control: xaas.im does not send your passwords to the app.

**Analytics.** The app sends no analytics; the anonymous telemetry of browser-use (the library that drives Chrome) is
turned off.

## What it keeps on your computer

| What | Windows | macOS and Ubuntu |
| --- | --- | --- |
| Device token (proves it is your paired computer) | Credential Manager, `xaas-browser` | Keychain (macOS) or the desktop's keyring (Ubuntu), `xaas-browser` |
| Pairing (xaas.im address, connection) | `%LOCALAPPDATA%\XaasBrowser\pairing.json` | `~/.xaas-browser/pairing.json` |
| Settings (headless, Chrome path, page size) | `%LOCALAPPDATA%\XaasBrowser\settings.json` | `~/.xaas-browser/settings.json` |
| The app's Chrome profile | `%LOCALAPPDATA%\XaasBrowser\chrome-profile` | `~/.xaas-browser/chrome-profile` |
| Logs | `%LOCALAPPDATA%\XaasBrowser\logs` | `~/.xaas-browser/logs` |

On a Linux computer without a keyring (a server), the device token is kept in `~/.xaas-browser/device-token`, readable
by your user only.

When pairing, the app tells xaas.im your computer's name and operating system, shown on the connection.

## Disconnect or remove

- **Unpair** in the menu, or delete the connection on xaas.im: the device token stops working, and the app shows
  **Not paired** at its next heartbeat.
- To remove the app: on Windows, **Settings → Apps → XAAS Browser → Uninstall**; on macOS, **Quit** and move
  `XaasBrowser.app` to the Trash; on Ubuntu, `sudo apt remove xaas-browser`. Your data stays until you delete its
  folder above and the `xaas-browser` entry in Credential Manager, Keychain or the keyring.

## Where to look in the source

| Concern | File |
| --- | --- |
| Pairing, heartbeat, the commands it accepts | `src/xaas_browser/agent.py`, `src/xaas_browser/api_client.py` |
| Starting Chrome and its profile | `src/xaas_browser/chrome.py`, `src/xaas_browser/config.py` |
| Remote control (picture out, clicks and keys in) | `src/xaas_browser/remote/` |
| Browser tasks and the screenshots they keep | `src/xaas_browser/tasks/` |
| Device token storage | `src/xaas_browser/credentials.py` |
