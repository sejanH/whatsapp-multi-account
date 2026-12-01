# WhatsApp Multi-Account Client

A PyQt6-based desktop application that allows you to run multiple WhatsApp Web accounts simultaneously in a single window using tabs. Each account maintains its own separate profile and storage, enabling you to use personal and business accounts simultaneously.

## Features

- **Multi-Account Support**: Run multiple WhatsApp accounts simultaneously
- **Tabbed Interface**: Easy switching between different accounts; add, rename and remove accounts at runtime
- **Persistent Sessions**: Each account maintains its own login session and cookies
- **Separate Storage**: Unique storage path for each account profile
- **Desktop Notifications**: Per-account notifications with unread badges on tabs and in the tray
- **Background Mode**: Minimize to tray, start at login, and start hidden
- **Shortcuts**: `Ctrl+1`–`Ctrl+9` switch accounts, `Ctrl+Q` quits, `Esc` hides to tray
- **Custom User-Agent**: Optimized user agent to avoid "Browser not supported" messages

## Requirements

- Python 3.8 or higher
- PyQt6
- PyQt6-WebEngine
- PyInstaller (for building the executable)

## Required Python Scripts

- `main.py` — application entry point (multi-account UI and web views).

## Installation

### Prerequisites

**Install system dependencies**:
```bash
# Ubuntu/Debian
sudo apt-get install python3-pyqt6 python3-pyqt6.qtwebengine
```
```bash
# Fedora/RHEL
sudo dnf install python3-qt6 python3-qt6-webengine
```

**Install Python dependencies**:
```bash
pip install -r requirements.txt
```

## Running

```bash
python3 main.py
```

## Accounts

Use the **+** button in the top-right corner to add an account, or right-click a tab to rename/remove it. The ⚙ menu has the same actions. Removing an account can optionally delete its stored session data. The account list is stored in `~/.config/whatsapp-pyqt/settings.json`; each account's profile stays in `~/.config/whatsapp-pyqt/<account-id>/`.

Only one instance can run at a time — launching a second copy simply brings the existing window to the front.

## Notifications & Background Mode

Options are in the ⚙ menu (and the tray icon menu):

- **Allow Notifications** — grants notification permission to WhatsApp Web and forwards messages to the system tray. Enabled by default.
- **Allow Camera / Microphone** — opt-in permission for WhatsApp calls. Disabled by default.
- **Check Updates on Startup** — disable to skip the GitHub check; manual checks still work.
- **Run in Background** — clicking the window's × hides it to the tray instead of quitting. Use the tray icon to show the window or quit. Enabled by default. Tabs are never suspended in this mode, so both accounts keep receiving notifications.
- **Run at Startup** — registers a per-user login item: a LaunchAgent on macOS, a `Run` registry value on Windows, or an XDG autostart entry on Linux.
- **Start Minimized** — launch directly into the tray (useful together with Run at Startup).

Unread counts appear on each tab and as a badge on the tray icon. Clicking a notification switches to the account that received it.

Settings are stored in `~/.config/whatsapp-pyqt/settings.json`.

## AppImage (Linux)

1. Install build tools (PyInstaller and `libfuse2` — `appimagetool` needs it to run):
   ```bash
   sudo apt-get install libfuse2
   pip install -r requirements.txt
   ```
2. Build the AppImage:
   ```bash
   bash scripts/build_appimage.sh
   ```

The resulting `WhatsAppClient-x86_64.AppImage` will be created in the project root when `appimagetool` is available.

## macOS (.app)

1. Create a virtual environment and install dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Build the app bundle:
   ```bash
   bash scripts/build_mac.sh
   ```

The resulting `WhatsAppClient.app` will be created in `dist/`.

## Windows (.zip)

```powershell
pip install -r requirements.txt
./scripts/build_windows.ps1
```

This produces `dist/WhatsAppClient-windows-x86_64.zip`.

## Releases

`.github/workflows/release.yml` builds all three platforms and publishes a GitHub release. It runs on a `v*` tag push (or manually via `workflow_dispatch`) and:

1. Verifies the tag matches `APP_VERSION` in `main.py`.
2. Builds the Linux AppImage, macOS DMG and Windows ZIP in parallel.
3. Generates a `.sha256` sidecar for each artifact.
4. Creates the GitHub release with generated release notes.

To cut a release: bump `APP_VERSION`, commit, tag `vX.Y.Z`, and push the tag. Make sure the tag points at the commit containing the fix — an old tag will run the old workflow.

Manual fallback (same scripts the workflow calls):

```bash
# Linux
bash scripts/build_appimage.sh
python3 scripts/generate_checksums.py WhatsAppClient-x86_64.AppImage

# macOS
bash scripts/build_mac.sh && bash scripts/build_dmg.sh
python3 scripts/generate_checksums.py dist/WhatsAppClient.dmg

# Windows (PowerShell)
./scripts/build_windows.ps1

# Publish
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin main && git push origin vX.Y.Z
gh release create vX.Y.Z /path/to/artifacts/* --title "vX.Y.Z" --generate-notes
```

### macOS signing and notarization

The macOS job signs and notarizes the app when these repository secrets are set; otherwise it produces an unsigned DMG that Gatekeeper will warn about:

- `MACOS_CERT_P12` — your **Developer ID Application** certificate exported as `.p12`, then base64-encoded (`base64 cert.p12`).
- `MACOS_CERT_PASSWORD` — the `.p12` import password.
- `MACOS_SIGNING_IDENTITY` — the full certificate name, e.g. `Developer ID Application: Your Name (TEAMID)`.
- `APPLE_ID`, `APPLE_APP_PASSWORD`, `APPLE_TEAM_ID` — Apple ID, an app-specific password, and Developer Team ID for notarization.

Requires a paid Apple Developer Program membership. The entitlements used for QtWebEngine's JIT are in `packaging/entitlements.plist`.

## Using the AppImage

1. Make it executable:
   ```bash
   chmod +x WhatsAppClient-x86_64.AppImage
   ```
2. Run it:
   ```bash
   ./WhatsAppClient-x86_64.AppImage
   ```

If you hit a FUSE error, run:

```bash
./WhatsAppClient-x86_64.AppImage --appimage-extract-and-run
```

## Desktop Entry (Linux)

Copy the AppImage, icon, and desktop file to standard per-user locations.
Replace `USER` in `whatsapp.desktop` with your actual username (or edit paths).

```bash
mkdir -p ~/Apps ~/.local/share/icons/hicolor/256x256/apps ~/.local/share/applications
cp WhatsAppClient-x86_64.AppImage ~/Apps/
cp whatsapp_icon.png ~/.local/share/icons/hicolor/256x256/apps/whatsapp.png
cp whatsapp.desktop ~/.local/share/applications/
chmod +x ~/Apps/WhatsAppClient-x86_64.AppImage
```
