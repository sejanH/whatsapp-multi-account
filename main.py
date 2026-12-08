import sys
import os
import shutil
import getpass
import platform
import json
import re
import plistlib
import ssl
import subprocess
import threading
from urllib.request import urlopen, Request

from PyQt6.QtCore import QUrl, QObject, pyqtSignal, Qt, QTimer, QEvent
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QTabWidget,
    QMessageBox,
    QInputDialog,
    QMenu,
    QToolButton,
    QWidget,
    QHBoxLayout,
    QPushButton,
    QSystemTrayIcon,
)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEnginePermission
from PyQt6.QtGui import (
    QIcon,
    QDesktopServices,
    QAction,
    QShortcut,
    QKeySequence,
    QPixmap,
    QPainter,
    QColor,
    QFont,
)

APP_VERSION = "1.0.2"
GITHUB_REPO = "sejanH/whatsapp-multi-account"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
WHATSAPP_WEB_URL = "https://web.whatsapp.com"
INACTIVE_UNLOAD_MS = 3 * 60 * 1000
TOP_BAR_HEIGHT = 32
ENABLE_LIFECYCLE_FREEZE = False
SETTINGS_PATH = os.path.expanduser("~/.config/whatsapp-pyqt/settings.json")
AUTOSTART_LABEL = "com.sejan.whatsapp-multi-account"

DEFAULT_ACCOUNTS = [
    {"id": "account_1", "name": "Personal"},
    {"id": "account_2", "name": "Work / Business"},
]

DEFAULT_SETTINGS = {
    "allow_notifications": True,
    "allow_camera_microphone": False,
    "check_updates_on_startup": True,
    "run_in_background": True,
    "run_at_startup": False,
    "start_minimized": False,
    "accounts": DEFAULT_ACCOUNTS,
}


def resource_path(name):
    """Locate a bundled data file in source runs and PyInstaller builds."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


ICON_PATH = resource_path("whatsapp_icon.png")

# Frozen Python carries the CA paths of the machine it was built on, which do not
# exist on users' machines (always the case on macOS, and on non-Debian distros
# for the AppImage). Fall back to the well-known system bundles.
_CA_BUNDLE_CANDIDATES = (
    "/etc/ssl/cert.pem",  # macOS, Alpine, Arch (symlink)
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch, Gentoo
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL, CentOS
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",  # openSUSE
    "/usr/local/etc/openssl/cert.pem",
    "/opt/homebrew/etc/openssl@3/cert.pem",
)


def make_ssl_context():
    context = ssl.create_default_context()
    if context.cert_store_stats().get("x509_ca", 0):
        return context
    for path in _CA_BUNDLE_CANDIDATES:
        if os.path.isfile(path):
            try:
                context.load_verify_locations(cafile=path)
                break
            except (OSError, ssl.SSLError):
                continue
    return context


def clean_child_env():
    """Environment for launching system programs (browser, file manager).

    PyInstaller and the AppImage point LD_LIBRARY_PATH and Qt variables at the
    bundled libraries; passing those on makes xdg-open's browser crash or open
    nothing at all.
    """
    env = dict(os.environ)
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        env["LD_LIBRARY_PATH"] = original
    else:
        env.pop("LD_LIBRARY_PATH", None)
    for key in list(env):
        if key.startswith(("QT_", "QTWEBENGINE_", "PYTHON")) or key in {
            "APPDIR",
            "APPIMAGE",
            "ARGV0",
            "OWD",
            "QML2_IMPORT_PATH",
            "QTWEBENGINEPROCESS_PATH",
        }:
            env.pop(key, None)
    return env


def open_external(url):
    """Open a URL or local folder with the system handler."""
    if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
        opener = shutil.which("xdg-open")
        if opener:
            try:
                subprocess.Popen(
                    [opener, url.toString()],
                    env=clean_child_env(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return
            except OSError:
                pass
    QDesktopServices.openUrl(url)


def _normalize_accounts(value):
    accounts = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            account_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(item.get("id", "")))
            name = str(item.get("name", "")).strip()
            if account_id and name:
                accounts.append({"id": account_id, "name": name})
    return accounts or [dict(item) for item in DEFAULT_ACCOUNTS]


def load_settings():
    settings = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if isinstance(saved, dict):
            settings.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    settings["accounts"] = _normalize_accounts(settings.get("accounts"))
    return settings


def save_settings(settings):
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as fh:
            json.dump(settings, fh, indent=2)
    except OSError:
        pass


def next_account_id(accounts):
    used = {item.get("id") for item in accounts}
    number = 1
    while f"account_{number}" in used:
        number += 1
    return f"account_{number}"


def single_instance_key():
    try:
        user = getpass.getuser()
    except (OSError, KeyError):
        user = "user"
    return f"whatsapp-multi-account-{re.sub(r'[^A-Za-z0-9_-]', '_', user)}"


def activate_existing_instance():
    """Ask an already-running instance to show itself. Returns True if one exists."""
    socket = QLocalSocket()
    socket.connectToServer(single_instance_key())
    if socket.waitForConnected(400):
        socket.write(b"show")
        socket.flush()
        socket.waitForBytesWritten(400)
        socket.disconnectFromServer()
        return True
    return False


def launch_arguments():
    """Command used to (re)start the app, for source runs and packaged builds."""
    if getattr(sys, "frozen", False):
        # Inside an AppImage sys.executable lives in a temporary mount that is
        # gone after exit; the AppImage file itself is the stable entry point.
        appimage = os.environ.get("APPIMAGE")
        if appimage and os.path.isfile(appimage):
            return [appimage]
        executable = sys.executable
        if platform.system() == "Darwin" and ".app/Contents/MacOS/" in executable:
            app_bundle = executable.split(".app/Contents/MacOS/", 1)[0] + ".app"
            return ["/usr/bin/open", "-a", app_bundle]
        return [executable]
    return [sys.executable, os.path.abspath(__file__)]


def _quote_exec_arg(value):
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def set_autostart_enabled(enabled):
    """Register or remove a per-user login item on macOS, Windows and Linux."""
    system = platform.system()
    args = launch_arguments()

    if system == "Darwin":
        path = os.path.expanduser(f"~/Library/LaunchAgents/{AUTOSTART_LABEL}.plist")
        if not enabled:
            if os.path.exists(path):
                os.remove(path)
            return True
        payload = {
            "Label": AUTOSTART_LABEL,
            "ProgramArguments": args,
            "RunAtLoad": True,
        }
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                plistlib.dump(payload, fh)
            return True
        except OSError:
            return False

    if system == "Windows":
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            )
            try:
                if enabled:
                    command = " ".join(_quote_exec_arg(arg) for arg in args)
                    winreg.SetValueEx(key, "WhatsAppMultiAccount", 0, winreg.REG_SZ, command)
                else:
                    try:
                        winreg.DeleteValue(key, "WhatsAppMultiAccount")
                    except FileNotFoundError:
                        pass
                return True
            finally:
                winreg.CloseKey(key)
        except (ImportError, OSError):
            return False

    path = os.path.expanduser("~/.config/autostart/whatsapp-multi-account.desktop")
    if not enabled:
        if os.path.exists(path):
            os.remove(path)
        return True
    command = " ".join(_quote_exec_arg(arg) for arg in args)
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=WhatsApp Multi-Account\n"
        f"Exec={command}\n"
        "Hidden=false\n"
        "NoDisplay=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return True
    except OSError:
        return False


class WhatsAppWebPage(QWebEnginePage):
    external_url_requested = pyqtSignal(QUrl)

    def __init__(self, profile, parent=None):
        super().__init__(profile, parent)
        # List of WhatsApp domains allowed in-app
        self.allowed_domains = [
            'web.whatsapp.com',
            'whatsapp.com',
            'faq.whatsapp.com',
            'status.whatsapp.com',
            'whatsapp.net'
        ]
    
    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        # Allow internal non-http(s) schemes used by WebEngine
        if self._is_internal_scheme(url):
            return True

        # Open external links in system browser (only on user link clicks)
        if not self._is_whatsapp_domain(url):
            if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                self.external_url_requested.emit(url)
                return False

        # Allow navigation for WhatsApp pages
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)
    
    def _is_whatsapp_domain(self, url):
        """Check if URL belongs to WhatsApp domain."""
        domain = url.host()
        return any(
            domain == domain_item
            or domain.endswith(f".{domain_item}")
            for domain_item in self.allowed_domains
        )

    def _is_internal_scheme(self, url):
        scheme = url.scheme().lower()
        return scheme in {"about", "blob", "data"}

    def createWindow(self, _type):
        page = QWebEnginePage(self.profile(), self)
        page.urlChanged.connect(lambda url, p=page: self._handle_new_window_url(p, url))
        return page

    def _handle_new_window_url(self, page, url):
        if self._is_internal_scheme(url):
            return
        if not self._is_whatsapp_domain(url):
            self.external_url_requested.emit(url)
            page.deleteLater()
            return
        # If WhatsApp tries to open a new window, keep it in the same view.
        self.setUrl(url)
        page.deleteLater()

def _version_tuple(value):
    match = re.findall(r"\d+", value)
    return tuple(int(x) for x in match) if match else (0,)


class UpdateChecker(QObject):
    update_available = pyqtSignal(str, str)
    no_update = pyqtSignal()
    check_failed = pyqtSignal(str)

    def run(self):
        # Runs on a worker thread: every exit path must emit exactly one signal,
        # otherwise the window keeps thinking a check is still in progress.
        try:
            req = Request(
                GITHUB_API_URL,
                headers={
                    "User-Agent": f"WhatsAppClient/{APP_VERSION}",
                    "Accept": "application/vnd.github+json",
                },
            )
            with urlopen(req, timeout=10, context=make_ssl_context()) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not isinstance(data, dict) or data.get("prerelease") or data.get("draft"):
                self.no_update.emit()
                return

            latest_tag = str(data.get("tag_name") or "").strip()
            if not latest_tag:
                self.no_update.emit()
                return
            if _version_tuple(latest_tag) > _version_tuple(APP_VERSION):
                url = data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest"
                self.update_available.emit(latest_tag, str(url))
                return

            self.no_update.emit()
        except Exception as exc:  # noqa: BLE001 - report any failure to the UI
            self.check_failed.emit(str(getattr(exc, "reason", None) or exc))

class WhatsAppAccount(QWebEngineView):
    unread_changed = pyqtSignal(str, int)

    def __init__(self, profile_name, display_name=None, settings=None, tray=None):
        super().__init__()
        self.account_id = profile_name
        self.display_name = display_name or profile_name
        self._settings = settings if settings is not None else load_settings()
        self._tray = tray
        self._notifications = set()
        self._unread = 0
        # 1. Create a unique profile for each account
        storage_path = os.path.expanduser(f"~/.config/whatsapp-pyqt/{profile_name}")
        if not os.path.exists(storage_path):
            os.makedirs(storage_path)

        # Create the profile and set storage
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))
        
        self.profile = QWebEngineProfile(profile_name, self)
        self.profile.setPersistentStoragePath(storage_path)
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        self.profile.setHttpCacheMaximumSize(64 * 1024 * 1024)
        self.profile.setPersistentPermissionsPolicy(
            QWebEngineProfile.PersistentPermissionsPolicy.StoreOnDisk
        )
        self.profile.setNotificationPresenter(self._present_notification)
        self.profile.downloadRequested.connect(self._on_download_requested)
        
        # Set User-Agent to modern Chrome
        user_agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
        if platform.system() == "Darwin":
            user_agent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
        self.profile.setHttpUserAgent(user_agent)

        # 2. Assign the profile to the page
        page = WhatsAppWebPage(self.profile, self)
        page.external_url_requested.connect(self._open_external_url)
        page.permissionRequested.connect(self._on_permission_requested)
        page.titleChanged.connect(self._on_title_changed)
        self.setPage(page)
        
        self.setUrl(QUrl(WHATSAPP_WEB_URL))

    def _open_external_url(self, url):
        open_external(url)

    def _on_download_requested(self, download):
        downloads_path = os.path.expanduser("~/Downloads/WhatsApp")
        os.makedirs(downloads_path, exist_ok=True)

        filename = download.downloadFileName() or "whatsapp-download"
        download.setDownloadDirectory(downloads_path)
        download.setDownloadFileName(filename)
        download.accept()

    def _on_title_changed(self, title):
        # WhatsApp Web reports unread messages as "(3) WhatsApp" in the title.
        match = re.match(r"^\((\d+)\)", title or "")
        count = int(match.group(1)) if match else 0
        if count != self._unread:
            self._unread = count
            self.unread_changed.emit(self.account_id, count)

    def _on_permission_requested(self, request):
        """Chrome-style permission handling for the site."""
        permission_type = request.permissionType()
        if permission_type == QWebEnginePermission.PermissionType.Notifications:
            if self._settings.get("allow_notifications", True):
                request.grant()
            else:
                request.deny()
            return
        media_permissions = {
            QWebEnginePermission.PermissionType.MediaAudioCapture,
            QWebEnginePermission.PermissionType.MediaVideoCapture,
            QWebEnginePermission.PermissionType.MediaAudioVideoCapture,
            QWebEnginePermission.PermissionType.DesktopVideoCapture,
            QWebEnginePermission.PermissionType.DesktopAudioVideoCapture,
        }
        if permission_type in media_permissions:
            if self._settings.get("allow_camera_microphone", False):
                request.grant()
            else:
                request.deny()
            return
        # WhatsApp needs clipboard read/write to paste from the desktop.
        if permission_type == QWebEnginePermission.PermissionType.ClipboardReadWrite:
            request.grant()
            return
        # Location and other capabilities stay denied by default.
        request.deny()

    def _present_notification(self, notification):
        self._notifications.add(notification)
        notification.closed.connect(lambda n=notification: self._notifications.discard(n))
        notification.clicked.connect(lambda n=notification: self._on_notification_clicked(n))
        if self._tray is not None:
            title = notification.title() or "WhatsApp"
            self._tray.showMessage(
                f"{self.display_name}: {title}",
                notification.message(),
                QSystemTrayIcon.MessageIcon.Information,
                5000,
            )

    def _on_notification_clicked(self, notification):
        window = self.window()
        if window is not None:
            # Bring the account that sent the notification to the front first,
            # otherwise the click would navigate a hidden tab.
            tabs = getattr(window, "tabs", None)
            if tabs is not None:
                index = tabs.indexOf(self)
                if index >= 0 and tabs.currentIndex() != index:
                    tabs.setCurrentIndex(index)
            window.show()
            window.raise_()
            window.activateWindow()
        notification.click()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowTitle("WhatsApp Multi-Account")
        self.resize(1200, 900)

        self._update_checker = None
        self._manual_update_check = False
        self._update_check_in_progress = False
        self._inactive_timers = {}
        self._suspended_tabs = set()
        self._drag_active = False
        self._drag_offset = None
        self._quitting = False

        self.settings = load_settings()
        self._unread = {}
        self._base_icon = QIcon(ICON_PATH)
        self.setWindowIcon(self._base_icon)
        self._badged_icons = {}
        self._setup_tray()

        # Create one tab per configured account
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        for account_info in self.settings["accounts"]:
            self._create_account_tab(account_info)

        self._setup_actions_menu()
        self._setup_top_bar_controls()
        self._setup_shortcuts()
        self._setup_tab_context_menu()
        self._balance_tab_resources()
        self._schedule_inactive_unload()
        self._update_tray_badge()
        self._check_for_updates()

    def _create_account_tab(self, account_info):
        account = WhatsAppAccount(
            account_info["id"], account_info["name"], self.settings, self.tray_icon
        )
        account.unread_changed.connect(self._on_unread_changed)
        self.tabs.addTab(account, account.display_name)
        self._unread[account.account_id] = 0
        return account

    def _account_at(self, index):
        widget = self.tabs.widget(index)
        return widget if isinstance(widget, WhatsAppAccount) else None

    def _find_account(self, account_id):
        for index in range(self.tabs.count()):
            account = self._account_at(index)
            if account is not None and account.account_id == account_id:
                return account
        return None

    def _save_accounts(self):
        self.settings["accounts"] = []
        for index in range(self.tabs.count()):
            account = self._account_at(index)
            if account is not None:
                self.settings["accounts"].append(
                    {"id": account.account_id, "name": account.display_name}
                )
        save_settings(self.settings)

    def _prompt_text(self, title, label, default):
        value, ok = QInputDialog.getText(self, title, label, text=default)
        return value.strip() if ok else ""

    def _add_account(self):
        name = self._prompt_text(
            "Add Account", "Account name:", f"Account {self.tabs.count() + 1}"
        )
        if not name:
            return
        account_id = next_account_id(self.settings["accounts"])
        account_info = {"id": account_id, "name": name}
        account = self._create_account_tab(account_info)
        self._save_accounts()
        self.tabs.setCurrentWidget(account)
        self._schedule_inactive_unload()

    def _rename_account(self, index=None):
        if index is None:
            index = self.tabs.currentIndex()
        account = self._account_at(index)
        if account is None:
            return
        name = self._prompt_text("Rename Account", "Account name:", account.display_name)
        if not name:
            return
        account.display_name = name
        self.tabs.setTabText(index, name)
        self._save_accounts()
        self._update_tray_badge()

    def _remove_account(self, index=None):
        if index is None:
            index = self.tabs.currentIndex()
        account = self._account_at(index)
        if account is None:
            return
        if self.tabs.count() <= 1:
            QMessageBox.information(self, "Remove Account", "Keep at least one account.")
            return

        choice = self._confirm_remove(account)
        if not choice:
            return

        timer = self._inactive_timers.pop(account.account_id, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._suspended_tabs.discard(account.account_id)
        self._unread.pop(account.account_id, None)
        self.tabs.removeTab(index)
        account.deleteLater()
        if choice == "wipe":
            storage_path = os.path.expanduser(
                f"~/.config/whatsapp-pyqt/{account.account_id}"
            )
            try:
                shutil.rmtree(storage_path)
            except OSError:
                pass
        self._save_accounts()
        self._schedule_inactive_unload()
        self._update_tray_badge()

    def _confirm_remove(self, account):
        box = QMessageBox(self)
        box.setWindowTitle("Remove Account")
        box.setText(f"Remove '{account.display_name}'?")
        keep = box.addButton("Remove (keep data)", QMessageBox.ButtonRole.AcceptRole)
        wipe = box.addButton("Remove & delete data", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is keep:
            return "keep"
        if clicked is wipe:
            return "wipe"
        return None

    def _on_unread_changed(self, account_id, count):
        self._unread[account_id] = count
        for index in range(self.tabs.count()):
            account = self._account_at(index)
            if account is not None and account.account_id == account_id:
                label = account.display_name
                self.tabs.setTabText(index, f"({count}) {label}" if count else label)
                break
        self._update_tray_badge()

    def _badged_icon(self, count):
        if count in self._badged_icons:
            return self._badged_icons[count]
        pixmap = self._base_icon.pixmap(32, 32)
        painter = QPainter(pixmap)
        radius = 11
        painter.setBrush(QColor("#e02b20"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(21, 0, radius * 2, radius * 2)
        painter.setPen(QColor("white"))
        font = QFont()
        font.setBold(True)
        font.setPointSize(9 if count < 10 else 8)
        painter.setFont(font)
        painter.drawText(21, 0, radius * 2, radius * 2, Qt.AlignmentFlag.AlignCenter, str(count))
        painter.end()
        icon = QIcon(pixmap)
        self._badged_icons[count] = icon
        return icon

    def _update_tray_badge(self):
        total = sum(self._unread.values())
        self.tray_icon.setIcon(self._badged_icon(total) if total else self._base_icon)
        parts = []
        for index in range(self.tabs.count()):
            account = self._account_at(index)
            if account is None:
                continue
            count = self._unread.get(account.account_id, 0)
            parts.append(f"{account.display_name}: {count}")
        tooltip = "WhatsApp Multi-Account"
        if parts:
            tooltip += " — " + ", ".join(parts)
        self.tray_icon.setToolTip(tooltip)

    def _setup_shortcuts(self):
        for number in range(1, 10):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{number}"), self)
            shortcut.activated.connect(
                lambda n=number - 1: self.tabs.setCurrentIndex(n)
                if n < self.tabs.count()
                else None
            )
        quit_shortcut = QShortcut(QKeySequence("Ctrl+Q"), self)
        quit_shortcut.activated.connect(self._quit_app)
        hide_shortcut = QShortcut(QKeySequence("Esc"), self)
        hide_shortcut.activated.connect(
            lambda: self.hide() if self.settings.get("run_in_background", True) else None
        )

    def _setup_tab_context_menu(self):
        self.tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabs.tabBar().customContextMenuRequested.connect(self._on_tab_context_menu)

    def _on_tab_context_menu(self, position):
        bar = self.tabs.tabBar()
        index = bar.tabAt(position)
        if index < 0:
            return
        menu = QMenu(self)
        rename = menu.addAction("Rename account")
        remove = menu.addAction("Remove account")
        rename.triggered.connect(lambda: self._rename_account(index))
        remove.triggered.connect(lambda: self._remove_account(index))
        menu.exec(bar.mapToGlobal(position))

    def _on_new_instance(self):
        socket = self._single_instance_server.nextPendingConnection()
        if socket is not None:
            socket.readAll()
            socket.disconnectFromServer()
        if self.isVisible():
            self.raise_()
            self.activateWindow()
        else:
            self._toggle_window()

    def _setup_tray(self):
        self.tray_icon = QSystemTrayIcon(self)
        # A tray icon without an image is never shown (macOS) and its
        # notifications are dropped, so always give it the base icon.
        self.tray_icon.setIcon(self._base_icon)
        self.tray_icon.setToolTip("WhatsApp Multi-Account")

        tray_menu = QMenu(self)
        show_hide = tray_menu.addAction("Show / Hide")
        show_hide.triggered.connect(self._toggle_window)
        startup = tray_menu.addAction("Run at startup")
        startup.setCheckable(True)
        startup.setChecked(self.settings.get("run_at_startup", False))
        startup.triggered.connect(self._toggle_startup_action)
        tray_menu.addSeparator()
        quit_action = tray_menu.addAction("Quit")
        quit_action.triggered.connect(self._quit_app)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()

    def _set_setting(self, key, checked):
        self.settings[key] = checked
        save_settings(self.settings)
        if key == "run_at_startup":
            self._apply_autostart(checked)
            # Keep the tray checkmark in sync when toggled from another menu.
            for action in self.tray_icon.contextMenu().actions():
                if action.text() == "Run at startup":
                    action.setChecked(checked)
        elif key == "run_in_background":
            if checked:
                # Background mode needs every tab alive to keep notifications
                # coming from both accounts.
                for timer in self._inactive_timers.values():
                    timer.stop()
                for account_id in list(self._suspended_tabs):
                    self._resume_tab_if_suspended(account_id)
            else:
                self._schedule_inactive_unload()

    def _add_toggle(self, menu, text, key):
        action = menu.addAction(text)
        action.setCheckable(True)
        action.setChecked(bool(self.settings.get(key, False)))
        action.triggered.connect(lambda checked, k=key: self._set_setting(k, checked))
        return action

    def _apply_autostart(self, enabled):
        if not set_autostart_enabled(enabled):
            QMessageBox.warning(
                self,
                "Startup Setting",
                "Could not update the login item. Check permissions for the config folder.",
            )

    def _toggle_startup_action(self, checked):
        self._set_setting("run_at_startup", checked)

    def _toggle_window(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    def _on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._toggle_window()

    def _quit_app(self):
        self._quitting = True
        self.tray_icon.hide()
        QApplication.quit()

    def closeEvent(self, event):
        if not self._quitting and self.settings.get("run_in_background", True):
            event.ignore()
            if not QSystemTrayIcon.isSystemTrayAvailable():
                # No tray (e.g. stock GNOME): hiding would leave no way back
                # to the window, so keep it reachable from the taskbar/dock.
                self.showMinimized()
                return
            self.hide()
            self.tray_icon.showMessage(
                "WhatsApp Multi-Account",
                "Still running in the background. Use the tray icon to show or quit.",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
            return
        # With background mode off, closing the window must actually exit;
        # quitOnLastWindowClosed is disabled globally for tray behavior.
        event.accept()
        if not self._quitting:
            QApplication.quit()

    def _setup_actions_menu(self):
        self._actions_menu = QMenu(self)

        add_account = QAction("Add Account...", self)
        add_account.triggered.connect(self._add_account)
        self._actions_menu.addAction(add_account)

        rename_account = QAction("Rename Current Account...", self)
        rename_account.triggered.connect(lambda: self._rename_account())
        self._actions_menu.addAction(rename_account)

        remove_account = QAction("Remove Current Account...", self)
        remove_account.triggered.connect(lambda: self._remove_account())
        self._actions_menu.addAction(remove_account)

        self._actions_menu.addSeparator()

        clear_cache = QAction("Clear Cache (Current Tab)", self)
        clear_cache.triggered.connect(self._clear_current_cache)
        self._actions_menu.addAction(clear_cache)

        open_downloads = QAction("Open Downloads Folder", self)
        open_downloads.triggered.connect(self._open_downloads)
        self._actions_menu.addAction(open_downloads)

        check_updates = QAction("Check for Updates", self)
        check_updates.triggered.connect(lambda: self._check_for_updates(manual=True))
        self._actions_menu.addAction(check_updates)

        self._actions_menu.addSeparator()
        self._add_toggle(self._actions_menu, "Allow Notifications", "allow_notifications")
        self._add_toggle(
            self._actions_menu, "Allow Camera / Microphone", "allow_camera_microphone"
        )
        self._add_toggle(
            self._actions_menu, "Check Updates on Startup", "check_updates_on_startup"
        )
        self._add_toggle(self._actions_menu, "Run in Background", "run_in_background")
        self._add_toggle(self._actions_menu, "Run at Startup", "run_at_startup")
        self._add_toggle(self._actions_menu, "Start Minimized", "start_minimized")

    def _setup_top_bar_controls(self):
        self.tabs.setDocumentMode(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().installEventFilter(self)
        tab_height = TOP_BAR_HEIGHT
        button_height = tab_height
        self.tabs.tabBar().setFixedHeight(tab_height)

        self._corner_controls = QWidget(self.tabs)
        self._corner_controls.setObjectName("corner_controls")
        layout = QHBoxLayout(self._corner_controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._corner_controls.installEventFilter(self)
        self._corner_controls.setFixedHeight(tab_height)

        layout.addStretch()

        add_btn = QToolButton(self._corner_controls)
        add_btn.setText("+")
        add_btn.setToolTip("Add Account")
        add_btn.setFixedSize(32, button_height)
        add_btn.setObjectName("title_control")
        add_btn.clicked.connect(self._add_account)
        layout.addWidget(add_btn)

        settings_btn = QToolButton(self._corner_controls)
        settings_btn.setText("⚙")
        settings_btn.setToolTip("Actions")
        settings_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        settings_btn.setMenu(self._actions_menu)
        settings_btn.setFixedSize(32, button_height)
        settings_btn.setObjectName("title_control")
        layout.addWidget(settings_btn)

        min_btn = QPushButton("−", self._corner_controls)
        min_btn.setToolTip("Minimize")
        min_btn.setFixedSize(32, button_height)
        min_btn.setAutoDefault(False)
        min_btn.setDefault(False)
        min_btn.setObjectName("title_control")
        min_btn.clicked.connect(self.showMinimized)
        layout.addWidget(min_btn)

        self._max_btn = QPushButton("□", self._corner_controls)
        self._max_btn.setToolTip("Maximize")
        self._max_btn.setFixedSize(32, button_height)
        self._max_btn.setAutoDefault(False)
        self._max_btn.setDefault(False)
        self._max_btn.setObjectName("title_control")
        self._max_btn.clicked.connect(self._toggle_maximize)
        layout.addWidget(self._max_btn)

        close_btn = QPushButton("×", self._corner_controls)
        close_btn.setToolTip("Close")
        close_btn.setFixedSize(32, button_height)
        close_btn.setAutoDefault(False)
        close_btn.setDefault(False)
        close_btn.setObjectName("title_control")
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn)

        self.tabs.setCornerWidget(self._corner_controls, Qt.Corner.TopRightCorner)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setStyleSheet(
            f"""
            QTabWidget::pane {{ border: none; }}
            QTabBar::tab {{
                min-height: {tab_height}px;
                max-height: {tab_height}px;
                padding: 0px 12px;
                background: #2b2f36;
                color: #c0c5cc;
                border: none;
            }}
            QTabBar::tab:selected {{
                background: #1f6feb;
                color: #ffffff;
            }}
            QTabBar::tab:hover:!selected {{
                background: #363b44;
                color: #ffffff;
            }}
            """
        )
        self._corner_controls.setStyleSheet(
            """
            QWidget#corner_controls {
                border: none;
                background: transparent;
            }
            QToolButton, QPushButton {
                border: none;
                padding: 0px;
                border-radius: 0px;
                color: #c0c5cc;
                font-weight: 600;
                font-size:15px;
                outline: none;
            }
            QToolButton:hover, QPushButton:hover { background: #363b44; color: #ffffff; }
            QToolButton:pressed, QPushButton:pressed { background: #1f6feb; color: #ffffff; }
            QToolButton::menu-indicator { image: none; width: 0px; }
            """
        )

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
            self._max_btn.setText("□")
            self._max_btn.setToolTip("Maximize")
            return
        self.showMaximized()
        self._max_btn.setText("❐")
        self._max_btn.setToolTip("Restore")

    def eventFilter(self, obj, event):
        tab_bar = self.tabs.tabBar()
        draggable_sources = {
            tab_bar,
            getattr(self, "_corner_controls", None),
        }
        if obj in draggable_sources:
            child = None
            clicked_on_tab = False
            if hasattr(event, "position"):
                pos = event.position().toPoint()
                child = obj.childAt(pos)
                if obj is tab_bar and tab_bar.tabAt(pos) >= 0:
                    clicked_on_tab = True

            if event.type() == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                if clicked_on_tab:
                    return super().eventFilter(obj, event)
                if child and child.objectName() == "title_control":
                    return super().eventFilter(obj, event)
                self._toggle_maximize()
                return True

            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if clicked_on_tab:
                    return super().eventFilter(obj, event)
                if child and child.objectName() == "title_control":
                    return super().eventFilter(obj, event)

                # Prefer native WM drag so behavior matches standard title bars.
                handle = self.windowHandle()
                if handle is not None and handle.startSystemMove():
                    self._drag_active = False
                    self._drag_offset = None
                    return True

                self._drag_active = True
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True

            if event.type() == QEvent.Type.MouseMove and self._drag_active and self._drag_offset is not None:
                if not self.isMaximized():
                    self.move(event.globalPosition().toPoint() - self._drag_offset)
                return True

            if event.type() == QEvent.Type.MouseButtonRelease:
                if not self._drag_active:
                    return super().eventFilter(obj, event)
                self._drag_active = False
                self._drag_offset = None
                return True

        return super().eventFilter(obj, event)

    def _current_account(self):
        return self._account_at(self.tabs.currentIndex())

    def _confirm_clear_cache(self, account):
        answer = QMessageBox.question(
            self,
            "Clear Cache",
            f"Clear cache, cookies and visited links for '{account.display_name}'?\n"
            "You will be signed out of this account.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _clear_current_cache(self):
        account = self._current_account()
        if not account:
            return
        if not self._confirm_clear_cache(account):
            return
        profile = account.page().profile()
        profile.clearHttpCache()
        profile.cookieStore().deleteAllCookies()
        profile.clearAllVisitedLinks()
        QMessageBox.information(self, "Cache Cleared", "Cleared cache and cookies for current tab.")

    def _open_downloads(self):
        downloads_path = os.path.expanduser("~/Downloads/WhatsApp")
        if not os.path.isdir(downloads_path):
            downloads_path = os.path.expanduser("~/Downloads")
        if not os.path.isdir(downloads_path):
            downloads_path = os.path.expanduser("~")
        open_external(QUrl.fromLocalFile(downloads_path))

    def _on_tab_changed(self, index):
        account = self._account_at(index)
        if account is not None:
            self._resume_tab_if_suspended(account.account_id)
        self._schedule_inactive_unload()
        self._balance_tab_resources()
        if account is not None:
            account.setFocus(Qt.FocusReason.TabFocusReason)

    def _schedule_inactive_unload(self):
        # Suspending a tab to about:blank kills notifications for that account,
        # so never do it while background mode is enabled.
        background_mode = self.settings.get("run_in_background", True)
        current = self._current_account()
        active_id = current.account_id if current is not None else None
        for index in range(self.tabs.count()):
            account = self._account_at(index)
            if account is None:
                continue

            timer = self._inactive_timers.get(account.account_id)
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(
                    lambda checked=False, aid=account.account_id: self._suspend_tab(aid)
                )
                self._inactive_timers[account.account_id] = timer

            if background_mode or account.account_id == active_id:
                timer.stop()
            else:
                timer.start(INACTIVE_UNLOAD_MS)

    def _suspend_tab(self, account_id):
        current = self._current_account()
        if current is not None and current.account_id == account_id:
            return
        account = self._find_account(account_id)
        if account is None or account_id in self._suspended_tabs:
            return
        account.stop()
        account.setUrl(QUrl("about:blank"))
        self._suspended_tabs.add(account_id)

    def _resume_tab_if_suspended(self, account_id):
        if account_id not in self._suspended_tabs:
            return
        account = self._find_account(account_id)
        self._suspended_tabs.discard(account_id)
        if account is not None:
            account.setUrl(QUrl(WHATSAPP_WEB_URL))

    def _balance_tab_resources(self):
        if not ENABLE_LIFECYCLE_FREEZE:
            return

        lifecycle_enum = getattr(QWebEnginePage, "LifecycleState", None)
        if lifecycle_enum is None:
            return

        active_state = getattr(lifecycle_enum, "Active", None)
        frozen_state = getattr(lifecycle_enum, "Frozen", None)
        if active_state is None or frozen_state is None:
            return

        current = self._current_account()
        active_id = current.account_id if current is not None else None
        for index in range(self.tabs.count()):
            account = self._account_at(index)
            if account is None:
                continue
            page = account.page()
            target_state = active_state if account.account_id == active_id else frozen_state
            if page.lifecycleState() != target_state:
                page.setLifecycleState(target_state)

    def _check_for_updates(self, manual=False):
        if not manual and not self.settings.get("check_updates_on_startup", True):
            return
        if self._update_check_in_progress:
            if manual:
                QMessageBox.information(self, "Update Check", "An update check is already in progress.")
            return

        self._manual_update_check = manual
        self._update_check_in_progress = True
        self._update_checker = UpdateChecker()
        self._update_checker.update_available.connect(self._on_update_available)
        self._update_checker.no_update.connect(self._on_no_update_available)
        self._update_checker.check_failed.connect(self._on_update_check_failed)
        thread = threading.Thread(target=self._update_checker.run, daemon=True)
        thread.start()

    def _on_update_available(self, latest_tag, releases_url):
        self._update_check_in_progress = False
        msg = QMessageBox(self)
        msg.setWindowTitle("Update Available")
        msg.setText(
            (
                f"A new version is available: {latest_tag}\n"
                f"Current version: {APP_VERSION}\n\n"
                "Open releases page?"
            )
        )
        open_btn = msg.addButton("Open releases page", QMessageBox.ButtonRole.AcceptRole)
        msg.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        msg.exec()
        if msg.clickedButton() is open_btn:
            open_external(QUrl(releases_url))

    def _on_no_update_available(self):
        self._update_check_in_progress = False
        if self._manual_update_check:
            QMessageBox.information(self, "No Updates", f"You are up to date ({APP_VERSION}).")

    def _on_update_check_failed(self, reason):
        self._update_check_in_progress = False
        if self._manual_update_check:
            QMessageBox.warning(
                self,
                "Update Check Failed",
                f"Could not check for updates right now.\n\n{reason}",
            )


if __name__ == "__main__":
    app = QApplication(sys.argv)
    # Closing the window hides it to the tray instead of ending the process.
    app.setQuitOnLastWindowClosed(False)

    # Only one instance may own the profile storage at a time.
    if activate_existing_instance():
        sys.exit(0)
    single_server = QLocalServer()
    QLocalServer.removeServer(single_instance_key())
    single_server.listen(single_instance_key())

    window = MainWindow()
    window._single_instance_server = single_server
    single_server.newConnection.connect(window._on_new_instance)
    if not window.settings.get("start_minimized", False):
        window.show()

    sys.exit(app.exec())
