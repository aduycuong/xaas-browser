# XAAS Browser

A small app that keeps a **real Google Chrome** on this computer (your fingerprint, your IP, your logins, in a
profile of its own) and lets **XAAS** use it: XAAS sees whether it is online, and you can control it from XAAS
(Remote control) to sign in to sites or do something by hand. Workflow nodes that run tasks in it come later
(XAAS milestone 38).

The app **opens no port**. It connects out to XAAS:

- it **reads** XAAS's Firebase Realtime Database over REST streaming (Server-Sent Events, no sign-in: it reads only
  paths under keys it was given when pairing) to get commands and the viewer's answer;
- it **writes** through `https://<xaas>/api/browser-agent/*` with its device token (heartbeat, ack, its WebRTC offer).

## Use

1. In XAAS: **Connections → New → Browser → Create pairing code**. It looks like `K7P2-9QXM@xaas.example.com`.
2. Start the app (the XAAS logo in the tray), choose **Pair with XAAS…** and paste the code. One code, once, for 10 minutes.
3. The card in XAAS turns **Online**. **Remote control** shows this Chrome; sign in to your sites there.

The app sends a heartbeat every 30 s; XAAS shows it offline after 90 s without one. It reconnects by itself after a
network drop or a sleep. If the connection is removed or paired again in XAAS, the app gets a 401 and goes back to
**Not paired**.

Chrome runs **headless by default** (no window); untick **Headless (no window)** in the tray to see it. It starts when
XAAS needs it (Remote control). If you close its window (its last tab), it stays closed until XAAS needs it again.

Tray menu: status, **Pair with XAAS…**, **Headless (no window)**, **Restart Chrome**, **Open data folder**,
**Open logs**, **Unpair**, **Quit**. Remote control works in headless mode too (the picture comes from Chrome's
screencast).

## Browser tasks

A workflow node **Browser task** (`browser.task`) has the app do a task in words on this Chrome, with browser-use.
The app runs one task at a time (others wait), and the tray shows **Running task: …**. It holds no API key: the
model is called through XAAS (`/api/browser-agent/llm/<task>/v1/…`) with a token of that task only, and XAAS counts
the tokens. Each step is shown live in XAAS (Run detail → Browser task), where **Stop** ends the task at its next step
and **Remote control** shows what the agent does (sign in for it there when a page asks; the agent never types
passwords). At the end the app sends the answer (text, and JSON when the node gave an `output_schema`), the pages
visited and a last screenshot.

## Files

| What | Where |
| --- | --- |
| Device token | OS keyring (Windows Credential Manager: `xaas-browser` / `device-token`) |
| Pairing (XAAS address, channel, database URL) | `%LOCALAPPDATA%\XaasBrowser\pairing.json` |
| Settings (`headless`, `chrome_path`) | `%LOCALAPPDATA%\XaasBrowser\settings.json` |
| Chrome profile | `%LOCALAPPDATA%\XaasBrowser\chrome-profile` |
| Logs | `%LOCALAPPDATA%\XaasBrowser\logs\agent.log` |

`XAAS_BROWSER_HOME` moves all of it (tests, or two agents on one machine; the keyring entry is shared).

## Develop

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m xaas_browser --console              # no tray, logs to the console
.\.venv\Scripts\python.exe -m xaas_browser --console --pair K7P2-9QXM@localhost:3000
```

`--unpair` forgets the pairing and exits. A code whose host is `localhost` or `127.0.0.1` uses http, any other https.

## Build

PyInstaller builds only for the system it runs on:

```powershell
.\.venv\Scripts\python.exe build.py   # Windows: dist\XaasBrowser\XaasBrowser.exe + dist\XaasBrowser-<version>-windows-x64.zip
```

```sh
.venv/bin/python build.py              # macOS: dist/XaasBrowser.app (menu bar only) + dist/XaasBrowser-<version>-macos-arm64.zip
```

GitHub Actions (`.github/workflows/build.yml`) tests and builds both on every push to `master` and pull request (the
zips are artifacts of the run); a tag `v*` also makes a release with them.

macOS signing (repository secrets; `build.py` reads the same from the environment for a local build):

| Secret | |
| --- | --- |
| `MACOS_CERT_P12`, `MACOS_CERT_PASSWORD` | the "Developer ID Application" certificate with its key, as base64 of a .p12, and its password |
| `MACOS_SIGN_IDENTITY` | its name, `Developer ID Application: <name> (<team id>)` |
| `ASC_KEY_P8`, `ASC_KEY_ID`, `ASC_ISSUER_ID` | an App Store Connect API key (Developer) to notarize, or instead: |
| `APPLE_ID`, `APPLE_APP_PASSWORD`, `APPLE_TEAM_ID` | an Apple ID with an app-specific password |

With them the app is signed with the hardened runtime, notarized and stapled. Without them it is signed ad hoc: the
first time, open it with right click > Open (or `xattr -dr com.apple.quarantine XaasBrowser.app`).

The pair window runs in a process of its own (`multiprocessing`, spawn): Tk, and on macOS every window, needs the main
thread, which the tray holds.

## Layout

| Module | Does |
| --- | --- |
| `agent.py` | Life of the agent: pairing, heartbeats, the command stream, reconnects (backoff with jitter), 401 → unpaired |
| `pairing.py`, `api_client.py` | Pairing code, calls to `/api/browser-agent/*` |
| `rtdb_stream.py` | Realtime Database REST streaming (SSE) and the command list it keeps |
| `chrome.py` | Finds Google Chrome, starts / stops / restarts it (browser-use, `keep_alive`, no extensions) |
| `tasks/` | Browser tasks: the queue and browser-use's agent (`runner.py`), the node's `output_schema` as a pydantic model (`schema_model.py`) |
| `remote/` | Remote control: CDP screencast → aiortc video track (shared by viewers), data channel `control` → CDP input (ported from `boxx-browser-use`) |
| `ui/` | Tray (pystray) and the pairing window (tkinter) |

Commands (`browserChannels/{key}/commands`): `remote.start { sessionKey, iceServers, url? }`, `remote.stop { sessionKey }`,
`browser.restart { headless }`, `browser.task { taskKey }`, `browser.task.stop { taskKey }`. Unknown types are acked and
ignored; commands older than 5 minutes are acked without running, except task commands (XAAS answers 410 for a task
that ended).
