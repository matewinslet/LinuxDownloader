#!/usr/bin/env python3
# Ferospark LDM
# Copyright (c) 2026 Tanjim — tpodbcs@gmail.com
# Licensed under the MIT License. See LICENSE.txt for details.

import sys, time, os, threading, queue, subprocess, re, shutil, json, glob, hashlib

# curl_cffi gives Firefox TLS fingerprinting — required for Lulu CDN
try:
    from curl_cffi import requests
    _CURL_CFFI = True
except ImportError:
    import requests
    _CURL_CFFI = False

# AES-128 decryption for encrypted HLS segments
try:
    from Crypto.Cipher import AES as _AES
    _HAS_AES = True
except ImportError:
    _HAS_AES = False
# Packaged builds can't pip-upgrade their bundled yt-dlp, so "Update yt-dlp"
# (and the once-a-day background check) downloads the newest wheels next to the
# config instead; a wheel is a zip and imports straight off sys.path, ahead of
# the bundled copy. yt-dlp-ejs (YouTube's JS challenge solver scripts) is pinned
# to the yt-dlp release, so the two are always updated together.
_YTDLP_OVERRIDE = os.path.join(
    (os.environ.get("LOCALAPPDATA") if sys.platform == "win32" else None)
    or os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"),
    "ldm", "yt-dlp-latest.whl")
_EJS_OVERRIDE = os.path.join(os.path.dirname(_YTDLP_OVERRIDE), "yt-dlp-ejs-latest.whl")
_YTDLP_OVERRIDE_USED = False


def _ver_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def _override_is_newer():
    """Use the downloaded yt-dlp only while it is newer than the one bundled in
    this build (a freshly installed LDM may ship a newer one); a stale override
    is deleted. The build writes its bundled version to ytdlp_bundled.txt."""
    try:
        import zipfile
        with zipfile.ZipFile(_YTDLP_OVERRIDE) as z:
            m = re.search(r"__version__\s*=\s*'([^']+)'", z.read("yt_dlp/version.py").decode())
        over = m.group(1)
    except Exception:
        over = None
    try:
        with open(os.path.join(getattr(sys, "_MEIPASS", ""), "ytdlp_bundled.txt")) as f:
            bundled = f.read().strip()
    except OSError:
        bundled = None
    if over and (not bundled or _ver_tuple(over) > _ver_tuple(bundled)):
        return True
    for _whl in (_YTDLP_OVERRIDE, _EJS_OVERRIDE):
        try:
            os.remove(_whl)
        except OSError:
            pass
    return False


if getattr(sys, "frozen", False) and os.path.isfile(_YTDLP_OVERRIDE) and _override_is_newer():
    for _whl in (_EJS_OVERRIDE, _YTDLP_OVERRIDE):
        if os.path.isfile(_whl):
            sys.path.insert(0, _whl)
    try:
        import yt_dlp
        _YTDLP_OVERRIDE_USED = True
    except Exception:
        # A broken download must never stop LDM from starting: drop the
        # override and fall back to the bundled yt-dlp.
        sys.path[:] = [x for x in sys.path if x not in (_YTDLP_OVERRIDE, _EJS_OVERRIDE)]
        for _m in [m for m in sys.modules if m == "yt_dlp" or m.startswith(("yt_dlp.", "yt_dlp_ejs"))]:
            del sys.modules[_m]
        for _whl in (_YTDLP_OVERRIDE, _EJS_OVERRIDE):
            try:
                os.remove(_whl)
            except OSError:
                pass
import yt_dlp
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse, unquote
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QMenu,
    QMessageBox, QListWidget, QListWidgetItem, QLabel, QAbstractItemView,
    QStyledItemDelegate, QStyle, QStyleOptionViewItem, QMenuBar, QMainWindow,
    QDialog, QComboBox, QRadioButton, QGroupBox,
    QProgressBar, QTextEdit, QSizePolicy, QCheckBox, QFileDialog, QFrame,
    QGraphicsOpacityEffect, QGraphicsDropShadowEffect, QStackedWidget,
    QSystemTrayIcon
)
from PyQt6.QtCore import QThread, pyqtSignal, QTimer, Qt, QSize, QRect, QPoint, QPointF, QRectF, QEvent, QObject
from PyQt6.QtGui import (
    QIcon, QColor, QFont, QPainter, QAction, QPixmap, QPen,
    QLinearGradient, QRadialGradient, QPalette, QPainterPath, QBrush,
    QFontDatabase, QFontMetrics, QShortcut, QKeySequence, QRegion
)

HOME = os.path.expanduser("~")
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
_FROZEN = getattr(sys, "frozen", False)
# Opens a file/folder/URL with the desktop's default handler.
_OPENER = "open" if IS_MAC else "xdg-open"


def open_path(path):
    """Open a file, folder or URL with the desktop's default handler."""
    if IS_WIN:
        os.startfile(path)
        return None
    return subprocess.Popen([_OPENER, path],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Where the log file lives on platforms that keep one (None = terminal only).
LOG_FILE = None
if IS_WIN:
    # A windowed (no-console) build has no stdout/stderr at all; yt-dlp and our
    # own prints would raise on them. Send both to a log file instead.
    if sys.stdout is None or sys.stderr is None:
        try:
            _logdir = os.path.join(os.environ.get("LOCALAPPDATA") or HOME, "ldm")
            os.makedirs(_logdir, exist_ok=True)
            LOG_FILE = os.path.join(_logdir, "ldm.log")
            _log = open(LOG_FILE, "w",
                        encoding="utf-8", errors="replace", buffering=1)
        except OSError:
            LOG_FILE = None
            _log = open(os.devnull, "w")
        if sys.stdout is None:
            sys.stdout = _log
        if sys.stderr is None:
            sys.stderr = _log
    # Native crashes (and, with LDM_HANG_DUMP=<seconds>, a stuck start-up)
    # leave every thread's Python stack in ldm.log.
    try:
        import faulthandler
        faulthandler.enable(file=sys.stderr)
        if os.environ.get("LDM_HANG_DUMP"):
            faulthandler.dump_traceback_later(int(os.environ["LDM_HANG_DUMP"]),
                                              repeat=True, file=sys.stderr)
    except Exception:
        pass
    # Every ffmpeg/curl/deno child would otherwise flash a console window over
    # the desktop. This covers yt-dlp's own ffmpeg calls too.
    _NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
    _PopenInit = subprocess.Popen.__init__

    def _popen_no_window(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | _NO_WINDOW
        _PopenInit(self, *args, **kwargs)
    subprocess.Popen.__init__ = _popen_no_window
    # Tools shipped next to LDM.exe (ffmpeg, ffprobe, deno) and the usual
    # per-user install spots.
    _wextra = [os.path.join(os.path.dirname(sys.executable), "bin"),
               os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin"),
               os.path.join(HOME, ".deno", "bin")]
    os.environ["PATH"] = os.pathsep.join(
        [d for d in _wextra if os.path.isdir(d)] + [os.environ.get("PATH", "")])

class _TeeStream:
    """Writes to the log file and, when there is one, the original stream."""
    def __init__(self, orig, log):
        self._orig, self._log = orig, log

    def write(self, data):
        for f in (self._orig, self._log):
            if f is not None:
                try:
                    f.write(data)
                except Exception:
                    pass
        return len(data)

    def flush(self):
        for f in (self._orig, self._log):
            if f is not None:
                try:
                    f.flush()
                except Exception:
                    pass

    def fileno(self):
        return self._log.fileno()

    def isatty(self):
        return False

    @property
    def encoding(self):
        return "utf-8"


if IS_MAC:
    # A Finder-launched .app has no visible console, so everything LDM and
    # yt-dlp print goes to ~/Library/Logs/Ferospark LDM/ldm.log (the previous
    # run is kept as ldm.prev.log). Help > Show Log File reveals it in Finder,
    # so a user can send it when something fails.
    try:
        _logdir = os.path.join(HOME, "Library", "Logs", "Ferospark LDM")
        os.makedirs(_logdir, exist_ok=True)
        LOG_FILE = os.path.join(_logdir, "ldm.log")
        if os.path.exists(LOG_FILE):
            os.replace(LOG_FILE, os.path.join(_logdir, "ldm.prev.log"))
        _log = open(LOG_FILE, "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout = _TeeStream(sys.stdout, _log)
        sys.stderr = _TeeStream(sys.stderr, _log)
        import faulthandler
        faulthandler.enable(file=_log)
    except Exception:
        LOG_FILE = None


def log_line(msg):
    """Timestamped line for the log (stdout; the log file on Mac/Windows)."""
    try:
        print(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg), flush=True)
    except Exception:
        pass


class _YtDlpLogger:
    """Routes yt-dlp's own messages (version header, extractor steps, warnings,
    full errors) into the log. The dialogs only ever show a one-line summary."""
    def debug(self, msg):
        if msg.startswith("[download]") and "%" in msg:
            return                       # per-chunk progress; far too chatty
        log_line(f"[yt-dlp] {msg}")

    def info(self, msg):
        self.debug(msg)

    def warning(self, msg):
        log_line(f"[yt-dlp] WARNING: {msg}")

    def error(self, msg):
        log_line(f"[yt-dlp] {msg}")


def ytdlp_log_opts():
    """yt-dlp options that send its verbose output to the log file. Only where
    a log file exists (packaged Mac/Windows) or LDM_YTDLP_LOG=1 is set; the
    Linux terminal build stays quiet as before."""
    if LOG_FILE is None and not os.environ.get("LDM_YTDLP_LOG"):
        return {}
    return {"logger": _YtDlpLogger(), "verbose": True, "noprogress": True}


def ytdlp_fallback_opts():
    """If YouTube's challenge-solver scripts (the yt-dlp-ejs package) are
    missing or don't match the running yt-dlp, let yt-dlp fetch the right ones
    from its GitHub. (_ensure_ytdlp_config's config-file flag only reaches the
    yt-dlp *command*; LDM calls yt-dlp as a library, which ignores it.)"""
    return {"remote_components": ["ejs:github"]}


# Firefox's profile root on macOS (profiles live under Profiles/<name>).
_MAC_FF_ROOT = os.path.join(HOME, "Library", "Application Support", "Firefox")
if IS_MAC:
    # Apps launched from Finder get a bare PATH (/usr/bin:/bin:...), so tools the
    # user installed (Homebrew deno/node/ffmpeg) and the ones bundled inside the
    # .app (Contents/Resources/bin) would be invisible to subprocess calls.
    _extra = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin"),
              os.path.join(os.path.dirname(sys.executable), "..", "Resources", "bin"),
              "/opt/homebrew/bin", "/usr/local/bin", os.path.join(HOME, ".deno", "bin")]
    os.environ["PATH"] = os.pathsep.join(
        [os.path.normpath(d) for d in _extra if os.path.isdir(d)]
        + [os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")])

# Firefox's profile root on Windows (profiles live under Profiles\<name>).
_WIN_FF_ROOT = os.path.join(os.environ.get("APPDATA") or HOME, "Mozilla", "Firefox")

def get_firefox_profile():
    """Auto-detect Firefox profile directory across different Linux setups."""
    candidates = [
        _MAC_FF_ROOT,
        _WIN_FF_ROOT,
        # Firefox 150+ moved the profile root to the XDG path; check it first.
        os.path.join(HOME, '.config', 'mozilla', 'firefox'),
        os.path.join(HOME, '.mozilla', 'firefox'),
        os.path.join(HOME, '.var', 'app', 'org.mozilla.firefox', 'config', 'mozilla', 'firefox'),
        os.path.join(HOME, '.var', 'app', 'org.mozilla.firefox', '.mozilla', 'firefox'),
        os.path.join(HOME, 'snap', 'firefox', 'common', '.mozilla', 'firefox'),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return os.path.join(HOME, '.mozilla', 'firefox')  # fallback
# Honor XDG base dirs so we write to writable locations inside the Flatpak
# sandbox (where $HOME/.config and $HOME/.cache are not accessible). Falls back
# to the usual ~/.config and ~/.cache on a normal install.
if IS_WIN:
    # Windows: %APPDATA%\ldm for settings/history, %LOCALAPPDATA%\ldm for cache.
    _XDG_CONFIG_HOME = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming")
    _XDG_CACHE_HOME = os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local")
else:
    _XDG_CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config")
    _XDG_CACHE_HOME = os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache")
CONFIG_DIR = os.path.join(_XDG_CONFIG_HOME, "ldm")
HISTORY_FILE = os.path.join(CONFIG_DIR, "history.json")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
# yt-dlp writes fragment + .part files here instead of the user's Downloads
# folder, so file managers don't flicker through dozens of throwaway files.
YT_DLP_TEMP_DIR = os.path.join(_XDG_CACHE_HOME, "ldm", "ytdlp-tmp")
# Browser cookies pushed from the companion extension over the bridge, kept in
# Netscape format for yt-dlp / requests. Used instead of reading the browser
# profile from disk directly, which the Flatpak sandbox forbids.
COOKIES_FILE = os.path.join(_XDG_CACHE_HOME, "ldm", "cookies.txt")

os.makedirs(CONFIG_DIR, exist_ok=True)
os.makedirs(YT_DLP_TEMP_DIR, exist_ok=True)



# ── Theme definitions ────────────────────────────────────────────────────────
THEMES = {
    "light": {
        "bg":                "#f8fafc",
        "sidebar":           "#ffffff",
        "border":            "#e2e8f0",
        "text":              "#1e293b",
        "muted":             "#64748b",
        "faint":             "#94a3b8",
        "alt_row":           "#f8fafc",
        "selected":          "#eff6ff",
        "selected_text":     "#2563eb",
        "header":            "#f8fafc",
        "menu_bg":           "#ffffff",
        "menu_hover":        "#eff6ff",
        "menu_hover_text":   "#2563eb",
        "input_bg":          "#ffffff",
        "input_focus":       "#ffffff",
        "progress_track":    "#f1f5f9",
        "scrollbar":         "#f8fafc",
        "scrollbar_handle":  "#cbd5e1",
        "grid":              "#f1f5f9",
        "status_bar":        "#ffffff",
        "category_hover":    "#f1f5f9",
        "category_hover_text": "#334155",
        "category_sel":      "#eff6ff",
        "category_sel_text": "#2563eb",
        "toolbar_bg":        "#ffffff",
        "surface":           "#ffffff",
        "accent":            "#2563eb",
    },
    "dark": {
        "bg":                "#0f172a",
        "sidebar":           "#1e293b",
        "border":            "#334155",
        "text":              "#e2e8f0",
        "muted":             "#94a3b8",
        "faint":             "#64748b",
        "alt_row":           "#0f172a",
        "selected":          "rgba(59,130,246,0.15)",
        "selected_text":     "#60a5fa",
        "header":            "#1e293b",
        "menu_bg":           "#1e293b",
        "menu_hover":        "rgba(59,130,246,0.15)",
        "menu_hover_text":   "#60a5fa",
        "input_bg":          "#1e293b",
        "input_focus":       "#1e293b",
        "progress_track":    "rgba(255,255,255,0.06)",
        "scrollbar":         "#0f172a",
        "scrollbar_handle":  "#475569",
        "grid":              "#1e293b",
        "status_bar":        "#1e293b",
        "category_hover":    "rgba(59,130,246,0.08)",
        "category_hover_text": "#cbd5e1",
        "category_sel":      "rgba(59,130,246,0.15)",
        "category_sel_text": "#60a5fa",
        "toolbar_bg":        "#1e293b",
        "surface":           "#1e293b",
        "accent":            "#3b82f6",
    }
}

file_types = {
    "Videos":     ["mp4", "mkv", "avi", "mov", "webm", "ts", "mpeg", "mpg", "m4v", "flv"],
    "Music":      ["mp3", "flac", "aac", "wav", "ogg", "m4a"],
    "Documents":  ["pdf", "doc", "docx", "txt", "ppt", "pptx"],
    "Compressed": ["zip", "rar", "7z", "tar", "gz"],
    "Programs":   ["exe", "bin", "appimage", "deb", "rpm", "iso"]
}

STATUS_COLORS = {
    "Downloading":  "#2563eb",
    "Finished":     "#16a34a",
    "Paused":       "#d97706",
    "Queued":       "#64748b",
    "Cancelled":    "#dc2626",
    "Error":        "#dc2626",
    "File Missing": "#dc2626",
}

CATEGORIES = [
    ("All Downloads", "⬇", "#2563eb"),
    ("Videos",        "🎬", "#dc2626"),
    ("Music",         "🎵", "#7c3aed"),
    ("Documents",     "📄", "#db2777"),
    ("Compressed",    "🗜", "#0891b2"),
    ("Programs",      "⚙",  "#4f46e5"),
]

# Squircle icon file (in assets/category_icons/) for each sidebar category.
CATEGORY_ICON_FILE = {
    "All Downloads": "all.svg",
    "Videos":        "videos_film.svg",     # classic film strip (10/23); old squircle = videos.svg
    "Music":         "music.svg",
    "Documents":     "documents.svg",
    "Compressed":    "compressed_zip.svg",    # zipped folder (11/15); old = compressed_books.svg (WinRAR-style books), compressed.svg
    "Programs":      "programs.svg",
    "Others":        "others.svg",
}

# Visual tokens for the file-list redesign (LDM_file_list_v1/README.md).
# Each app status maps to dot/text/bg/bar/accent colors used by the row
# delegates. Aliases below collapse non-canonical states onto Error tokens.
FL_STATUS_TOKENS = {
    "Downloading":  {"key": "active", "dot": "#3b82f6", "text": "#1d4ed8", "bg": "#dbeafe",
                     "bar": ("#60a5fa", "#2563eb"), "accent": "#2563eb"},
    "Paused":       {"key": "paused", "dot": "#d97706", "text": "#92400e", "bg": "#fef3c7",
                     "bar": ("#fbbf24", "#d97706"), "accent": "#d97706"},
    "Queued":       {"key": "queued", "dot": "#64748b", "text": "#475569", "bg": "#e2e8f0",
                     "bar": None,                      "accent": "#94a3b8"},
    "Finished":     {"key": "done",   "dot": "#16a34a", "text": "#166534", "bg": "#dcfce7",
                     "bar": ("#4ade80", "#16a34a"), "accent": "#16a34a"},
    "Error":        {"key": "error",  "dot": "#dc2626", "text": "#991b1b", "bg": "#fee2e2",
                     "bar": ("#f87171", "#dc2626"), "accent": "#dc2626"},
}
_FL_STATUS_ALIASES = {
    "Cancelled":    "Error",
    "File Missing": "Error",
    "Interrupted":  "Error",
    "Failed":       "Error",
}

def fl_status_token(status):
    if status in FL_STATUS_TOKENS:
        return FL_STATUS_TOKENS[status]
    return FL_STATUS_TOKENS[_FL_STATUS_ALIASES.get(status, "Error")]

# App-folder label → cat id used by category_icons.jsx
CATEGORY_ID_FOR_FOLDER = {
    "All Downloads": "all", "Videos": "vid", "Music": "mus",
    "Documents": "doc", "Compressed": "zip", "Programs": "pgm", "Others": "oth",
}

_CATEGORY_PIXMAP_CACHE = {}

def get_category_pixmap(category, size=28):
    """Return the cached squircle pixmap for an app folder category."""
    key = (category, size)
    cached = _CATEGORY_PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached
    fname = CATEGORY_ICON_FILE.get(category) or CATEGORY_ICON_FILE.get("Others")
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "assets", "category_icons", fname)
    if not os.path.exists(icon_path):
        return None
    try:
        pix = _render_svg_pixmap(icon_path, size)
    except Exception:
        return None
    _CATEGORY_PIXMAP_CACHE[key] = pix
    return pix


def get_file_icon_pixmap(category, size=18):
    """Download-list icon: the same per-category icon the sidebar uses (videos = film strip)."""
    return get_category_pixmap(category, size)


# Extra data roles used by the file-list delegates.
FL_ROLE_CATEGORY = Qt.ItemDataRole.UserRole + 4   # set on column 0
FL_ROLE_TOTAL    = Qt.ItemDataRole.UserRole + 5   # set on column 0 (sub-meta)

# Row metrics
# Single source of truth for the download-table row height. Must match the
# value _apply_table_style() pushes into the vertical header — otherwise rows
# inserted at runtime (setRowHeight in _insert_row_items) end up taller than
# the rows already laid out at the header's default section size.
FL_ROW_HEIGHT     = 24      # IDM-style compact rows (was 40 for the card layout)
FL_ROW_LEFT_PAD   = 14

# IDM-style list: header order (logical column indices) and default widths.
IDM_COLUMN_ORDER  = [0, 2, 5, 7, 3, 6, 4, 1]
IDM_COLUMN_WIDTHS = {0: 300, 2: 85, 5: 90, 7: 190, 3: 95, 6: 135, 4: 75}
FL_ROW_RIGHT_PAD  = 18

_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL",
                 *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def fs_safe_name(name):
    """Make a server-supplied filename legal on this OS. Linux/macOS only
    forbid '/' (and NUL); Windows also rejects <>:"\\|?* and control chars, a
    trailing dot/space, and device names like CON or NUL.txt — and a ':' would
    silently write into an NTFS alternate data stream instead."""
    if not name:
        return name
    if not IS_WIN:
        return name.replace("/", "_").replace("\0", "")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(" .")
    stem = name.split(".", 1)[0].strip().upper()
    if stem in _WIN_RESERVED:
        name = "_" + name
    return name or "download"


def choose_folder(filename):
    ext = filename.split(".")[-1].lower() if "." in filename else ""
    for folder, extensions in file_types.items():
        if ext in extensions:
            path = os.path.join(HOME, "Downloads", folder)
            os.makedirs(path, exist_ok=True)
            return path
    path = os.path.join(HOME, "Downloads", "Others")
    os.makedirs(path, exist_ok=True)
    return path

def get_category(filename):
    ext = filename.split(".")[-1].lower() if "." in filename else ""
    for folder, extensions in file_types.items():
        if ext in extensions:
            return folder
    return "Others"

def get_file_icon(filename):
    ext = filename.split(".")[-1].lower() if "." in filename else ""
    icon_map = {
        "mp4": "video-x-generic", "mkv": "video-x-generic",
        "avi": "video-x-generic", "mov": "video-x-generic",
        "webm": "video-x-generic", "ts": "video-x-generic",
        "mpeg": "video-x-generic", "mpg": "video-x-generic",
        "m4v": "video-x-generic", "flv": "video-x-generic",
        "mp3": "audio-x-generic", "flac": "audio-x-generic",
        "aac": "audio-x-generic", "wav": "audio-x-generic",
        "ogg": "audio-x-generic", "m4a": "audio-x-generic",
        "pdf": "application-pdf",
        "doc": "application-msword", "docx": "application-msword",
        "txt": "text-x-generic",
        "ppt": "application-vnd.ms-powerpoint",
        "pptx": "application-vnd.ms-powerpoint",
        "zip": "application-zip", "rar": "application-zip",
        "7z": "application-zip", "tar": "application-zip",
        "gz": "application-zip",
        "exe": "application-x-executable",
        "deb": "application-x-deb",
        "rpm": "application-x-rpm",
        "appimage": "application-x-executable",
    }
    theme_name = icon_map.get(ext, "text-x-generic")
    icon = QIcon.fromTheme(theme_name)
    if icon.isNull():
        icon = QIcon.fromTheme("text-x-generic")
    return icon

def is_youtube_url(url):
    lower = url.lower()
    return any(x in lower for x in ["youtube.com/watch", "youtu.be/", "youtube.com/shorts"])

# Music sites: a link to one of these means "give me the song", so it opens
# the Stream Downloader already set to Audio (MP3), named after the track.
_AUDIO_SITES = ("soundcloud.com", "bandcamp.com", "mixcloud.com",
                "audiomack.com", "hearthis.at")


def is_audio_site_url(url):
    """A track / set / album page on a music site (not its CDN or home page)."""
    try:
        p = urlparse(url or "")
    except Exception:
        return False
    host = (p.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in _AUDIO_SITES):
        return False
    if host.startswith(("api", "cf-", "cdn")) or "sndcdn" in host:
        return False
    segs = [x for x in p.path.split("/") if x]
    if host.endswith("bandcamp.com"):
        return len(segs) >= 2 and segs[0] in ("track", "album")
    if segs and segs[0].lower() in ("you", "discover", "search", "stream", "feed", "charts",
                                    "upload", "settings", "messages", "notifications",
                                    "pages", "jobs", "mobile", "imprint", "terms-of-use"):
        return False
    return len(segs) >= 2          # /artist/track, /artist/sets/name, …


def is_audio_playlist_url(url):
    """Several tracks behind one link: SoundCloud sets, Bandcamp albums,
    Mixcloud/Audiomack playlists."""
    path = (urlparse(url or "").path or "").lower()
    return is_audio_site_url(url) and any(
        k in path for k in ("/sets/", "/album/", "/playlist/", "/playlists/"))


def audio_site_clean_url(url):
    """Drop tracking query junk (?si=…, utm_*) but keep SoundCloud private-link
    secret tokens, which live in the path."""
    return (url or "").split("#", 1)[0].split("?", 1)[0]


def audio_site_name(url):
    """Placeholder name until the real title arrives: 'artist - track.mp3'."""
    segs = [unquote(x).replace("-", " ").replace("_", " ")
            for x in urlparse(url).path.split("/") if x]
    segs = [x for x in segs if x not in ("track", "album", "sets", "song", "playlist")]
    name = " - ".join(segs[:2]) if segs else "audio"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1F]', "", name)
    return re.sub(r"\s+", " ", name).strip()[:80] + ".mp3"


def format_eta(seconds):
    if seconds <= 0 or seconds > 86400:
        return "—"
    elif seconds < 60:
        return f"{int(seconds)}s"
    elif seconds < 3600:
        return f"{int(seconds//60)}m {int(seconds%60)}s"
    else:
        return f"{int(seconds//3600)}h {int((seconds%3600)//60)}m"

def load_history():
    try:
        if os.path.exists(HISTORY_FILE):
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []

def save_history(history):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=2)
    except Exception:
        pass

def load_settings():
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {
        "dark_mode": False,
        "notifications": True,
    }

def save_settings(settings):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except Exception:
        pass



url_queue = queue.Queue()
# A second launch (clicking the launcher while LDM sits hidden in the tray)
# hands off to the running instance through the bridge; check_queue drains
# this on the GUI thread, where showing a window is legal.
show_queue = queue.Queue()



def open_and_select(path):
    """
    Open the file manager with `path` highlighted.
    Uses DBus FileManager1 ShowItems (GNOME/KDE/XFCE — Nautilus/Dolphin/Thunar).
    Falls back to xdg-open on the containing folder when that call fails.

    The DBus round-trip runs on a worker thread: `dbus-send --print-reply`
    blocks until the file manager answers (seconds, if it has to cold-start),
    and we need its exit status to know whether the fallback is required.
    """
    if not path:
        return
    path   = os.path.abspath(path)
    folder = os.path.dirname(path)

    def _open_folder_only():
        if folder and os.path.isdir(folder):
            open_path(folder)

    # ShowItems can only highlight a file that is actually there.
    if not os.path.exists(path):
        _open_folder_only()
        return

    if IS_WIN:
        # Explorer: open the folder with the file selected. The comma form must
        # be one argument with no space after the comma.
        subprocess.Popen(f'explorer /select,"{path}"')
        return

    if IS_MAC:
        # Finder: open the folder with the file selected.
        subprocess.Popen(['open', '-R', path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return

    # Must be a real file:// URI — percent-encoded. Building it by hand as
    # 'file://' + path breaks on spaces, '#', '?' and non-ASCII names, which
    # is most of what lands in Downloads; the manager then silently ignores
    # the request and nothing gets selected.
    try:
        from pathlib import Path as _Path
        file_uri = _Path(path).as_uri()
    except Exception:
        _open_folder_only()
        return

    def _show():
        try:
            r = subprocess.run([
                'dbus-send', '--session',
                '--print-reply', '--reply-timeout=5000',
                '--dest=org.freedesktop.FileManager1',
                '--type=method_call',
                '/org/freedesktop/FileManager1',
                'org.freedesktop.FileManager1.ShowItems',
                f'array:string:{file_uri}',
                'string:'
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
            if r.returncode == 0:
                return
        except Exception:
            pass
        # No FileManager1 on the bus (or it errored) — at least open the folder.
        _open_folder_only()

    threading.Thread(target=_show, daemon=True).start()

# KVS (Kernel Video Sharing) sites hand the player a time-stamped
# /get_file/<server>/<hash>/<dir>/<id>/<id>.mp4/ link that the server answers
# with 410 Gone (kvs-errno 3) once it expires — minutes after the page loaded.
_KVS_GET_FILE_RE = re.compile(r'^https?://[^/]+/get_file/\d+/[0-9a-f]{20,}/', re.I)


def kvs_page_for(url, referer):
    """For an expiring KVS get_file link captured on its video page, return
    that page so yt-dlp mints a fresh link when the download starts (and again
    on any later retry). None when url isn't a KVS link or no usable page."""
    if not referer or not _KVS_GET_FILE_RE.match(url or ""):
        return None
    try:
        u, r = urlparse(url), urlparse(referer)
    except Exception:
        return None
    if r.scheme not in ("http", "https") or "/get_file/" in r.path:
        return None
    site = lambda h: ".".join((h or "").lower().split(".")[-2:])
    return referer if site(u.hostname) == site(r.hostname) else None


def normalize_stream_url(url):
    """
    Strip embed path prefixes (/e/, /embed/) that iframe players add.
    e.g. https://luluvdo.com/e/abc123 → https://luluvdo.com/abc123
    Also rewrite Dailymotion geo-player URLs to the canonical video URL
    that yt-dlp's extractor recognizes.
    """
    try:
        from urllib.parse import urlparse, urlunparse
        p = urlparse(url)
        host = p.netloc.lower()
        # Dailymotion geo player:
        #   https://geo.dailymotion.com/player/<player_skin>.html?video=<vid>
        # → https://www.dailymotion.com/video/<vid>
        # The path basename is the player skin ID, NOT the video ID — two
        # different videos sharing one skin would dedup against each other,
        # so only rewrite when the real video ID is present in the query.
        if "geo.dailymotion.com" in host:
            qs = parse_qs(p.query)
            video_id = (qs.get("video") or [None])[0]
            if video_id:
                return f"https://www.dailymotion.com/video/{video_id}"
        # Replace /e/ID or /embed/ID with /ID
        clean = re.sub(r'^/e/', '/', p.path)
        clean = re.sub(r'^/embed/', '/', clean)
        if clean != p.path:
            return urlunparse(p._replace(path=clean))
    except Exception:
        pass
    return url


def is_twimg_dash_segment(url):
    """video.twimg.com serves DASH .m4s media segments — they advertise
    content-type: video/mp4 and look downloadable, but contain only
    styp/moof/mdat boxes (no ftyp/moov), so they're not playable on
    their own. Detect them so we can route to the tweet status URL
    (which yt-dlp's TwitterIE can extract properly) instead."""
    try:
        from urllib.parse import urlparse
        p = urlparse(url)
        return (
            'video.twimg.com' in p.netloc.lower()
            and p.path.lower().endswith('.m4s')
        )
    except Exception:
        return False


def _unpack_packed_js(packed_args_str):
    """Decode a Dean-Edwards p,a,c,k,e,d packed JavaScript payload.
    Input is everything between the outer `(` and `)` of the packer call."""
    m = re.match(
        r"\s*'((?:[^'\\]|\\.)*)'\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*"
        r"'((?:[^'\\]|\\.)*)'\.split\('\|'\)",
        packed_args_str,
        re.DOTALL,
    )
    if not m:
        return None
    p_raw, a_str, c_str, k_str = m.groups()
    a, c = int(a_str), int(c_str)
    p = re.sub(r"\\(.)", lambda mo: mo.group(1), p_raw)
    k = k_str.split('|')
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    def encode(n):
        s = ""
        if n == 0:
            return digits[0]
        while n > 0:
            s = digits[n % a] + s
            n //= a
        return s
    for i in range(c - 1, -1, -1):
        if i < len(k) and k[i]:
            token = encode(i)
            p = re.sub(rf"\b{re.escape(token)}\b", lambda _m, v=k[i]: v, p)
    return p


# Lulu keeps moving its player domain (luluvdo → luluvid → luluvido → lplaygo…),
# so match any lulu*.<tld> host except lulucdn (thumbnails), plus the known
# non-lulu mirrors, with optional subdomain. Mirrors nobody has listed yet are
# caught at runtime: a yt-dlp "Unsupported URL" on a page that turns out to be
# the Lulu player teaches LDM the host (saved in LULU_HOSTS_FILE).
LULU_HOST_RE = r'(?:[\w-]+\.)?(?:lulu(?!cdn)[a-z]*|lplay[a-z]*)\.[a-z]+'
LULU_HOSTS_FILE = os.path.join(CONFIG_DIR, "lulu_hosts.json")


def _load_lulu_hosts():
    try:
        with open(LULU_HOSTS_FILE) as f:
            return {h.lower() for h in json.load(f) if isinstance(h, str)}
    except Exception:
        return set()


_LULU_LEARNED = _load_lulu_hosts()


def lulu_page_match(url):
    """Match a Lulu player page URL -> re.Match with groups (base, video_id),
    or None. Covers the lulu*/lplay* pattern and hosts learned at runtime."""
    if not url:
        return None
    m = re.match(r'(https?://' + LULU_HOST_RE + r')/(?:e/)?([A-Za-z0-9]+)', url)
    if m:
        return m
    try:
        host = (urlparse(url).hostname or '').lower()
    except Exception:
        return None
    if host and host in _LULU_LEARNED:
        return re.match(r'(https?://[^/?#]+)/(?:e/)?([A-Za-z0-9]+)', url)
    return None


def probe_lulu_page(url, timeout=15):
    """One GET of an unrecognised page: is it the Lulu player (packed JS that
    points at the tnmr.org HLS CDN)? Used only after yt-dlp has already failed."""
    m = re.match(r'(https?://[^/?#]+)/(?:e/)?([A-Za-z0-9]+)/?$', url or '')
    if not m:
        return False
    base, vid = m.groups()
    try:
        kw = {'impersonate': 'firefox'} if _CURL_CFFI else {}
        r = requests.get(f"{base}/e/{vid}", timeout=timeout,
                         headers={'Referer': base + '/'}, **kw)
        html = r.text if r.status_code == 200 else ''
    except Exception:
        return False
    return ('p,a,c,k,e,d' in html and 'tnmr' in html
            and ('lulustream' in html or 'lulucdn' in html or vid in html))


def learn_lulu_host(url):
    host = (urlparse(url).hostname or '').lower()
    if not host or host in _LULU_LEARNED:
        return
    _LULU_LEARNED.add(host)
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LULU_HOSTS_FILE, 'w') as f:
            json.dump(sorted(_LULU_LEARNED), f, indent=1)
    except Exception:
        pass


def resolve_luluvdo_url(url):
    """Luluvdo / Lulustream pages hide the m3u8 inside packed JS — yt-dlp
    has no extractor for them. Fetch the embed page, decode the packer,
    and return (direct_m3u8_url, page_origin) so the caller can hand the
    HLS stream to yt-dlp's generic extractor with the right Referer."""
    m = lulu_page_match(url)
    if not m:
        return None
    base, vid = m.groups()
    embed_url = f"{base}/e/{vid}"
    headers = {
        'User-Agent': HEADERS['User-Agent'],
        'Referer': base + '/',
    }
    try:
        resp = requests.get(embed_url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return None
        html = resp.text
    except Exception:
        return None
    pm = re.search(
        r"function\(p,a,c,k,e,d\)\{.*?\}\((.+\.split\('\|'\)\))\)",
        html,
        re.DOTALL,
    )
    if not pm:
        return None
    unpacked = _unpack_packed_js(pm.group(1))
    if not unpacked:
        return None
    sm = re.search(r'(https?://[^\s"\']+\.m3u8[^\s"\']*)', unpacked)
    if not sm:
        return None
    # The CDN expects the bare origin as Referer (verified against Firefox traffic).
    return sm.group(1), base + '/'


def luluvdo_page_from_url(url):
    """Map any Luluvdo/Lulustream URL to its canonical /e/<id> page URL.
    Accepts the page URL itself OR a raw lulu CDN (*.tnmr.org) HLS URL — the CDN
    path carries the video id, e.g. .../hls2/03/03894/<id>_h/index-v1-a1.m3u8.
    Returns the page URL (so LuluHLSDownloadThread can mint a FRESH token) or
    None if it isn't a lulu URL. Pasting the raw CDN m3u8 fails on its own because
    that token is short-lived and session-bound; rerouting to the page fixes it."""
    if not url:
        return None
    m = lulu_page_match(url)
    if m:
        # Keep the domain the browser used: the CDN token must be minted and
        # fetched under the same origin (all lulu mirrors serve /e/<id>).
        return f"{m.group(1)}/e/{m.group(2)}"
    try:
        host = (urlparse(url).hostname or '').lower()
        path = urlparse(url).path or ''
    except Exception:
        return None
    if 'tnmr.org' in host or 'lulu' in host:
        pm = (re.search(r'/([A-Za-z0-9]+)_[A-Za-z0-9]+/[^/]+\.m3u8$', path)
              or re.search(r'/([A-Za-z0-9]+)/[^/]+\.m3u8$', path))
        if pm:
            return f"https://luluvid.com/e/{pm.group(1)}"
    return None


_PNG_SIG = b'\x89PNG\r\n\x1a\n'


def _strip_png_disguised_segments(path):
    """Some adult-stream CDNs (wishonly.site → tiktokcdn.com via qooglecdn.com)
    serve every HLS segment with Content-Type: image/png and a 70-byte 1x1 PNG
    prepended to the TS bytes — an ad-block evasion trick. yt-dlp downloads the
    bytes verbatim and concatenates, so the final .mp4 is N tiny PNGs interleaved
    with TS chunks. VLC sniffs the leading PNG, treats the file as a 1x1 image,
    and reports a ~10s duration.

    If the output starts with a PNG signature, walk the file: at each PNG, parse
    chunks until IEND and discard them; keep the TS bytes between. Then remux
    the cleaned .ts to .mp4 with ffmpeg -c copy. Replace the original on success.

    Returns True if the file was rewritten, False if no PNG prefix was present.
    """
    try:
        with open(path, 'rb') as f:
            head = f.read(8)
        if head != _PNG_SIG:
            return False
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return False
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        if data[i:i+8] == _PNG_SIG:
            j = i + 8
            while j + 8 <= n:
                clen = int.from_bytes(data[j:j+4], 'big')
                ctype = data[j+4:j+8]
                j += 8 + clen + 4
                if ctype == b'IEND':
                    break
            i = j
            continue
        k = data.find(_PNG_SIG, i)
        if k < 0:
            out.extend(data[i:])
            break
        out.extend(data[i:k])
        i = k
    if not out or out[0] != 0x47:
        return False  # not MPEG-TS — leave the file alone
    ts_path = path + '.clean.ts'
    mp4_path = path + '.clean.mp4'
    try:
        with open(ts_path, 'wb') as f:
            f.write(bytes(out))
        res = subprocess.run(
            ['ffmpeg', '-y', '-fflags', '+genpts', '-i', ts_path,
             '-c', 'copy', '-bsf:a', 'aac_adtstoasc', mp4_path],
            capture_output=True,
        )
        if res.returncode != 0 or not os.path.exists(mp4_path):
            return False
        os.replace(mp4_path, path)
        return True
    finally:
        for p in (ts_path, mp4_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass


# Hosts whose downloads must never be routed through LDM. Matched against the
# URL's hostname (exact or any subdomain). Mirrors the same list in the
# Firefox/Chrome extensions — defense in depth in case an older extension
# build forwards a URL anyway.
BRIDGE_BLOCKED_HOSTS = ("claude.ai", "anthropic.com", "figma.com")


def _is_blocked_bridge_host(url):
    if not url:
        return False
    # blob:/filesystem: wrap an inner origin; urlparse().hostname is None for
    # them, so peel the wrapper before parsing.
    u = url
    low = u.lower()
    if low.startswith("blob:") or low.startswith("filesystem:"):
        u = u[u.find(":") + 1:]
    try:
        host = (urlparse(u).hostname or "").lower()
    except Exception:
        return False
    for h in BRIDGE_BLOCKED_HOSTS:
        if host == h or host.endswith("." + h):
            return True
    return False


_COOKIES_LOCK = threading.Lock()

def _firefox_cookies_for(host_substrings):
    """Best-effort {name: value} of Firefox cookies whose host matches any of
    host_substrings (e.g. 'tnmr.org', 'luluvdo'). Some token CDNs gate behind a
    bot-challenge cookie the browser holds; replaying it lets LDM through where a
    cold session gets 403. cookies.sqlite is locked while Firefox runs, so copy
    it first. Returns {} on any failure (caller proceeds without cookies)."""
    import sqlite3, tempfile, shutil, glob
    bases = [
        os.path.join(_MAC_FF_ROOT, 'Profiles'),
        os.path.join(_WIN_FF_ROOT, 'Profiles'),
        os.path.join(HOME, '.config', 'mozilla', 'firefox'),
        os.path.join(HOME, '.mozilla', 'firefox'),
        os.path.join(HOME, '.var', 'app', 'org.mozilla.firefox', '.mozilla', 'firefox'),
        os.path.join(HOME, 'snap', 'firefox', 'common', '.mozilla', 'firefox'),
    ]
    dbs = []
    for b in bases:
        dbs += glob.glob(os.path.join(b, '*', 'cookies.sqlite'))
    # Merge ALL profiles (a user may browse the site in only one of several,
    # e.g. Dev Edition vs default-release). Apply oldest→newest so the most
    # recently active profile's cookie wins on a name clash — that way a live
    # cf_clearance is never masked by a stale one or dropped by picking the
    # wrong single profile.
    dbs.sort(key=lambda p: os.path.getmtime(p))
    out = {}
    for db in dbs:
        tmp = None
        try:
            tmp = tempfile.mktemp(suffix='.sqlite')
            shutil.copy2(db, tmp)
            con = sqlite3.connect(tmp)
            for host, name, value in con.execute("SELECT host, name, value FROM moz_cookies"):
                if any(s in (host or '') for s in host_substrings):
                    out[name] = value
            con.close()
        except Exception:
            pass
        finally:
            if tmp:
                try: os.remove(tmp)
                except Exception: pass
    return out

def _read_netscape_cookies(path):
    """Parse an existing Netscape cookie file into a dict keyed by
    (domain, path, name) so new cookies can be merged in-place."""
    jar = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.rstrip("\n")
                httponly = False
                if s.startswith("#HttpOnly_"):
                    httponly = True
                    s = s[len("#HttpOnly_"):]
                if not s or s.startswith("#"):
                    continue
                parts = s.split("\t")
                if len(parts) != 7:
                    continue
                dom, incl, p, secure, expiry, name, value = parts
                jar[(dom, p, name)] = (dom, incl, p, secure, expiry, name, value, httponly)
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return jar

def write_browser_cookies(cookies):
    """Merge cookies pushed from the browser extension into COOKIES_FILE
    (Netscape format). `cookies` is a list of WebExtension cookie objects
    (domain/name/value/path/secure/httpOnly/hostOnly/expirationDate)."""
    if not cookies:
        return
    with _COOKIES_LOCK:
        try:
            os.makedirs(os.path.dirname(COOKIES_FILE), exist_ok=True)
        except Exception:
            return
        jar = _read_netscape_cookies(COOKIES_FILE)
        for c in cookies:
            try:
                name = c.get("name")
                domain = c.get("domain") or ""
                if not name or not domain:
                    continue
                host_only = c.get("hostOnly", not domain.startswith("."))
                if host_only:
                    incl, dom = "FALSE", domain.lstrip(".")
                else:
                    incl, dom = "TRUE", (domain if domain.startswith(".") else "." + domain)
                path = c.get("path") or "/"
                secure = "TRUE" if c.get("secure") else "FALSE"
                exp = c.get("expirationDate")
                expiry = str(int(exp)) if exp else "0"
                value = c.get("value", "") or ""
                httponly = bool(c.get("httpOnly"))
                jar[(dom, path, name)] = (dom, incl, path, secure, expiry, name, value, httponly)
            except Exception:
                continue
        lines = ["# Netscape HTTP Cookie File",
                 "# Generated by Ferospark LDM from companion-extension cookies.",
                 ""]
        for (dom, incl, path, secure, expiry, name, value, httponly) in jar.values():
            prefix = "#HttpOnly_" if httponly else ""
            lines.append(f"{prefix}{dom}\t{incl}\t{path}\t{secure}\t{expiry}\t{name}\t{value}")
        try:
            tmp = COOKIES_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.replace(tmp, COOKIES_FILE)
        except Exception:
            pass

def cookie_opts():
    """yt-dlp cookie options: prefer the extension-provided cookies.txt; fall
    back to reading the Firefox profile directly on non-sandboxed installs."""
    try:
        if os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0:
            return {"cookiefile": COOKIES_FILE}
    except Exception:
        pass
    prof = get_firefox_profile()
    if prof and os.path.exists(prof):
        return {"cookiesfrombrowser": ("firefox", prof)}
    return {}


# Hosts that block yt-dlp's default urllib TLS fingerprint (HTTP 410 Gone /
# TLS handshake timeouts) while serving a real browser fine. Some media hosts
# began fingerprinting JA3 in 2026; the only reliable fix is routing the request
# through curl_cffi so the TLS/HTTP2 fingerprint looks like a real browser.
_IMPERSONATE_HOSTS = (
    "pornhub.com", "pornhubpremium.com", "pornhub.org", "pornhub.net",
    "youporn.com", "redtube.com", "tube8.com", "thumbzilla.com",
)

_impersonate_supported = None  # cached one-time probe for curl_cffi availability


def _can_impersonate():
    global _impersonate_supported
    if _impersonate_supported is None:
        try:
            from yt_dlp.networking._curlcffi import CurlCFFIRH  # noqa: F401
            _impersonate_supported = True
        except Exception:
            _impersonate_supported = False
    return _impersonate_supported


def impersonate_opts(url=""):
    """yt-dlp options that route requests through a browser-impersonating
    client for hosts known to block the default TLS fingerprint. Returns {}
    for every other host (no behaviour change) and when curl_cffi is missing,
    so it degrades gracefully to the plain urllib path."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return {}
    if not any(host == h or host.endswith("." + h) for h in _IMPERSONATE_HOSTS):
        return {}
    if not _can_impersonate():
        return {}
    from yt_dlp.networking.impersonate import ImpersonateTarget
    # These hosts tarpit flagged IPs (TCP accepted, no response → 20s timeout)
    # when hit too fast. Give the request a longer socket window and several
    # automatic retries so a transient throttle recovers instead of failing
    # the whole download outright.
    return {
        "impersonate":      ImpersonateTarget("chrome"),
        "socket_timeout":   30,
        "retries":          5,
        "fragment_retries": 10,
        "extractor_retries": 3,
    }


class BridgeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            # A second instance asking the running one to come back from the
            # tray. Answered with a distinctive body so the caller can tell LDM
            # apart from whatever else might hold the port.
            # Liveness check for the extension popup's Active indicator.
            if self.path == '/ping':
                self.send_response(200); self.end_headers()
                self.wfile.write(b"LDM-OK")
                return
            if self.path == '/show':
                show_queue.put(True)
                self.send_response(200); self.end_headers()
                self.wfile.write(b"LDM-SHOWN")
                return
            # Serve PAC file for Firefox proxy auto-config
            if self.path == '/proxy.pac' or self.path.startswith('/proxy.pac?'):
                try:
                    with open(PAC_FILE, 'rb') as f:
                        pac_data = f.read()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/x-ns-proxy-autoconfig')
                    self.send_header('Content-Length', str(len(pac_data)))
                    self.end_headers()
                    self.wfile.write(pac_data)
                except Exception:
                    self.send_response(404); self.end_headers()
                return
            q = parse_qs(urlparse(self.path).query)
            url = q.get("url", [None])[0]
            filename = q.get("filename", [None])[0]
            msg_type = q.get("type", ["file"])[0]
            referer = q.get("referer", [""])[0]
            if url and _is_blocked_bridge_host(url):
                # Silently drop — the extension shouldn't have forwarded this.
                self.send_response(200); self.end_headers()
                self.wfile.write(b"BLOCKED")
                return
            if url:
                url_queue.put((url, filename, msg_type, referer))
                self.send_response(200); self.end_headers()
                self.wfile.write(b"OK")
        except Exception:
            self.send_response(500); self.end_headers()

    def do_POST(self):
        # JSON-body variant of the bridge: carries browser cookies (too large
        # for a GET query string) so authenticated downloads work without the
        # app reading the browser profile from disk (forbidden in the sandbox).
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            body = self.rfile.read(length) if length else b""
            data = json.loads(body.decode("utf-8")) if body else {}
            url = data.get("url")
            filename = data.get("filename")
            msg_type = data.get("type", "file")
            referer = data.get("referer", "") or ""
            cookies = data.get("cookies")
            if cookies:
                try:
                    write_browser_cookies(cookies)
                except Exception:
                    pass
            if url and _is_blocked_bridge_host(url):
                self.send_response(200); self.end_headers()
                self.wfile.write(b"BLOCKED")
                return
            if url:
                url_queue.put((url, filename, msg_type, referer))
            self.send_response(200); self.end_headers()
            self.wfile.write(b"OK")
        except Exception:
            self.send_response(500); self.end_headers()

    def log_message(self, *args): pass

def start_bridge_server(port=9999):
    # A busy port must not abort startup — without this the whole app dies in
    # __init__ and the window never appears.
    try:
        server = HTTPServer(("127.0.0.1", port), BridgeHandler)
    except OSError as e:
        print(f"[bridge] port {port} unavailable ({e}); "
              "browser capture disabled for this instance", file=sys.stderr)
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server

def format_size(bytes_count):
    if not bytes_count or bytes_count <= 0:
        return "—"
    elif bytes_count < 1024:
        return f"{bytes_count} B"
    elif bytes_count < 1024 ** 2:
        return f"{bytes_count / 1024:.1f} KB"
    elif bytes_count < 1024 ** 3:
        return f"{bytes_count / (1024 ** 2):.1f} MB"
    else:
        return f"{bytes_count / (1024 ** 3):.2f} GB"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "identity",
    "Connection": "keep-alive",
}

CURL_DOMAINS = [
    "claude.ai", "anthropic.com",
    "chat.openai.com", "chatgpt.com",
    "drive.google.com", "docs.google.com",
    "dropbox.com", "sharepoint.com",
    "onedrive.live.com",
]

def needs_curl(url):
    lower = url.lower()
    return any(d in lower for d in CURL_DOMAINS)


# ── Gofile.io: guest-token auth ──────────────────────────────────────────────
# Gofile's CDN rejects requests without an `accountToken` cookie — without
# auth it serves an HTML landing page that the downloader would save as
# `.mp4`. Three steps are required (mirrors yt-dlp's gofile extractor):
#   1. POST /accounts → mint a guest token
#   2. Sign the request: Gofile's /js/wt.obf.js defines generateWT(token), a
#      sha256 over (token, User-Agent, navigator.language, 4-hour time window,
#      rotating secret). It replaced the static `appdata.wt` in 2026-09.
#   3. GET /contents/{contentId} with Authorization: Bearer {token} and
#      X-Website-Token: <signature> — this AUTHORIZES the token for that content.
# Skipping step 3 was an earlier bug: the CDN served the landing page.
_GOFILE_TOKEN = None
_GOFILE_AUTHED_CONTENT = set()
_GOFILE_LAST_ERR = ""
_GOFILE_LOCK = threading.Lock()
_GOFILE_WT_JS = None          # (fetched_at, source) of /js/wt.obf.js
_GOFILE_LANG = "en-US"        # navigator.language fed to the signer; sent as X-BL too

# ── Bunkr ────────────────────────────────────────────────────────────────────
# Bunkr download pages (dl.bunkr.<tld>/file/<id>) no longer expose the file in
# their URL — the path is just a numeric id and the page is HTML. The real file
# sits behind a 2-step JS flow the app has to replay:
#   1) POST {"id": <id>} to /api/_001_v2  → {mediafiles, path, original}
#   2) GET  <sign-service>/sign?path=<path>  → {token, ex}  (short-lived)
#   final = mediafiles + path + ?n=<name>&token=<token>&ex=<ex>
# yt-dlp's generic extractor can't do this, so the bare id URL used to be handed
# to the stream dialog and silently fail.
BUNKR_SIGN_SERVICE_URL = "https://glb-apisign.cdn.cr/sign"


def bunkr_file_id(url):
    try:
        m = re.search(r"/file/(\w+)", urlparse(url).path or "")
    except Exception:
        return None
    return m.group(1) if m else None


def is_bunkr_url(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return "bunkr" in host and bool(bunkr_file_id(url))


def resolve_bunkr_url(url):
    """Resolve a Bunkr download page to its direct, signed CDN URL.
    Returns (direct_url, filename) on success or (None, None) on any failure,
    so callers can fall back to the original behaviour."""
    fid = bunkr_file_id(url)
    if not fid:
        return None, None
    try:
        from urllib.parse import urlencode
        parts = urlparse(url)
        base = f"{parts.scheme}://{parts.netloc}"
        s = requests.Session()
        s.headers.update({"User-Agent": HEADERS["User-Agent"], "Referer": url})
        meta = s.post(f"{base}/api/_001_v2", json={"id": fid},
                      timeout=20).json()
        raw = meta["mediafiles"] + meta["path"]
        name = meta.get("original") or ""
        sign = s.get(BUNKR_SIGN_SERVICE_URL,
                     params={"path": unquote(urlparse(raw).path)},
                     timeout=20).json()
        q = {"token": sign["token"], "ex": sign["ex"]}
        if name:
            q["n"] = name
        direct = raw + ("&" if "?" in raw else "?") + urlencode(q)
        return direct, name
    except Exception:
        return None, None


# ── MixDrop ───────────────────────────────────────────────────────────────────
# MixDrop hides the real .mp4 behind a Dean-Edwards-packed JS blob on the embed
# (/e/<id>) page that assigns `MDCore.wurl` at runtime. yt-dlp has no extractor
# for it, so we replay the flow: fetch the embed page, unpack the packer, read
# the protocol-relative wurl, and hand the direct URL (with a MixDrop Referer,
# which its CDN requires) to the downloader. MixDrop rotates TLDs
# (mixdrop.ag/.co/.to/.club/.vc/...), so match on the host stem. MixDrop has
# since migrated to the double-i domain miixdrop.net (mixdrop.ag/.to now 301 to
# it), so accept both the single- and double-i spelling.
_MIXDROP_HOST_RE = re.compile(r"^(?:www\.)?mii?xdrop\.", re.I)


def mixdrop_file_id(url):
    # Accept the embed/file forms (/e/<id>, /f/<id>) and the bare share form
    # (mixdrop.net/<id>) that the capture button sometimes hands us without the
    # /e/ segment. resolve_mixdrop_url() always rebuilds the /e/<id> embed URL,
    # so a bare id resolves the same as a full one.
    try:
        path = urlparse(url).path or ""
    except Exception:
        return None
    m = re.search(r"/[ef]/(\w+)", path)
    if m:
        return m.group(1)
    m = re.fullmatch(r"/(\w{6,})/?", path)
    return m.group(1) if m else None


def is_mixdrop_url(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return bool(_MIXDROP_HOST_RE.match(host)) and bool(mixdrop_file_id(url))


def _unpack_packed_js_block(packed):
    """Decode a Dean-Edwards p.a.c.k.e.r payload back to its original source.
    Takes the FULL `...}('payload',a,c,'k'.split('|'))` block (anchored on the
    `}(`). Distinct from the module's other unpacker `_unpack_packed_js`, which
    takes only the args between the outer parens — do NOT merge their names again
    (a prior collision silently shadowed the luluvdo one and broke it)."""
    m = re.search(r"\}\('(.*)',\s*(\d+),\s*(\d+),\s*'(.*)'\.split\('\|'\)",
                  packed, re.DOTALL)
    if not m:
        return ""
    payload, radix, count = m.group(1), int(m.group(2)), int(m.group(3))
    symtab = m.group(4).split("|")
    payload = payload.encode("latin-1", "backslashreplace").decode("unicode_escape")
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"

    def base(n):
        return (("" if n < radix else base(n // radix)) +
                (chr(n % radix + 29) if n % radix > 35 else alphabet[n % radix]))

    lookup = {}
    for i in range(count):
        key = base(i)
        lookup[key] = symtab[i] if i < len(symtab) and symtab[i] else key
    return re.sub(r"\b\w+\b", lambda t: lookup.get(t.group(0), t.group(0)), payload)


def resolve_mixdrop_url(url):
    """Resolve a MixDrop embed/file URL to its direct CDN URL.
    Returns (direct_url, filename, referer) on success or (None, None, None) on
    any failure, so callers can fall back to the original behaviour."""
    fid = mixdrop_file_id(url)
    if not fid:
        return None, None, None
    try:
        parts = urlparse(url)
        netloc = parts.netloc or "mixdrop.ag"
        base_url = f"{parts.scheme or 'https'}://{netloc}"
        embed = f"{base_url}/e/{fid}"
        s = requests.Session()
        s.headers.update({"User-Agent": HEADERS["User-Agent"],
                          "Referer": base_url + "/"})
        html = s.get(embed, timeout=20).text
        blk = re.search(r"eval\(function\(p,a,c,k,e,d\).*?\.split\('\|'\)[^<]*?\)\)",
                        html, re.DOTALL)
        src = _unpack_packed_js_block(blk.group(0)) if blk else html
        m = re.search(r"MDCore\.wurl\s*=\s*[\"']([^\"']+)", src)
        if not m:
            return None, None, None
        wurl = m.group(1)
        if wurl.startswith("//"):
            wurl = "https:" + wurl
        elif wurl.startswith("/"):
            wurl = base_url + wurl
        tm = re.search(r"MDCore\.title\s*=\s*[\"']([^\"']+)", src)
        title = (tm.group(1).strip() if tm else "") or f"mixdrop_{fid}"
        name = title if title.lower().endswith(".mp4") else title + ".mp4"
        return wurl, name, embed
    except Exception:
        return None, None, None


# Streamtape: the player page builds its get_video link in JS (the plain-HTML
# copies carry decoy tokens), and the link is bound to the IP that loaded the
# page (ip=…). A link captured in the browser fails from LDM whenever the
# browser is on a different IP (Firefox VPN) — and Streamtape answers with
# HTTP 200 + {"status":403,"msg":"Access Denied"}, so it "downloads" as a
# 36-byte file. Re-load the page from LDM's own IP and decode the JS instead.
_STREAMTAPE_HOST_RE = re.compile(
    r"^(?:www\.)?(?:streamtape\.[a-z]+|streamta\.pe|strtape\.[a-z]+|strtpe\.link"
    r"|stape\.fun|strcloud\.[a-z]+|shavetape\.cash|tapeadvertisement\.com"
    r"|tapeblocker\.com|streamadblocker\.[a-z]+|adblockstrtape\.link)$", re.I)


def streamtape_file_id(url):
    try:
        p = urlparse(url)
    except Exception:
        return None
    if not _STREAMTAPE_HOST_RE.match((p.hostname or "").lower()):
        return None
    m = re.match(r"/[ve]/([A-Za-z0-9]{8,})", p.path or "")
    if m:
        return m.group(1)
    if (p.path or "").startswith("/get_video"):
        vid = (parse_qs(p.query).get("id") or [None])[0]
        if vid and re.fullmatch(r"[A-Za-z0-9]{8,}", vid):
            return vid
    return None


def is_streamtape_url(url):
    return bool(streamtape_file_id(url))


def _eval_streamtape_link_js(expr):
    """Evaluate the page's `'a' + ('xyz…').substring(n).substring(m)` link
    expression. Only string literals, '+' and .substring(n[, m]) occur."""
    out, pos = [], 0
    term = re.compile(r"""\s*\(?\s*(['"])(.*?)\1\s*\)?((?:\s*\.substring\(\s*\d+\s*(?:,\s*\d+\s*)?\))*)\s*(\+|$)""", re.S)
    while pos < len(expr):
        m = term.match(expr, pos)
        if not m or m.end() == pos:
            return None
        s = m.group(2)
        for a, b in re.findall(r"\.substring\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)", m.group(3)):
            s = s[int(a):int(b)] if b else s[int(a):]
        out.append(s)
        pos = m.end()
    return "".join(out)


def resolve_streamtape_url(url):
    """Resolve a Streamtape page or captured get_video link to a get_video link
    issued for LDM's own IP. Returns (direct_url, filename, page_url) or
    (None, None, None) so callers can fall back."""
    fid = streamtape_file_id(url)
    if not fid:
        return None, None, None
    try:
        host = (urlparse(url).hostname or "streamtape.com").lower()
        page = f"https://{host}/v/{fid}"
        s = requests.Session()
        s.headers.update({"User-Agent": HEADERS["User-Agent"]})
        html = s.get(page, timeout=20).text
        links = {}
        for name, expr in re.findall(
                r"document\.getElementById\(\s*'(\w*link)'\s*\)\.innerHTML\s*=\s*([^;]+);",
                html):
            val = _eval_streamtape_link_js(expr)
            if val and "get_video?" in val:
                links[name] = val
        # Only norobotlink/robotlink carry the real link; the page also writes
        # decoys (ideoooolink, captchalink) that decode to broken hosts/tokens.
        link = links.get("norobotlink") or links.get("robotlink")
        if not link:
            return None, None, None
        link = "https://" + link.lstrip("/")
        lp = urlparse(link)
        if (not _STREAMTAPE_HOST_RE.match((lp.hostname or "").lower())
                or (parse_qs(lp.query).get("id") or [None])[0] != fid):
            return None, None, None
        tm = re.search(r"<meta\s+name=\"og:title\"\s+content=\"([^\"]+)\"", html) or \
             re.search(r"<title>\s*(.*?)\s+at\s+Streamtape", html, re.I | re.S)
        title = (tm.group(1).strip() if tm else "") or f"streamtape_{fid}"
        name = re.sub(r'[\\/:*?"<>|]+', "_", title)
        if not re.search(r"\.(mp4|mkv|webm|mov|avi|m4v)$", name, re.I):
            name += ".mp4"
        return link, name, page
    except Exception:
        return None, None, None


def is_pixeldrain_captcha_url(url):
    """pixeldrain /api/file/<id>?download&recaptcha_response=… — the token is
    single-use, so the first request that reaches the server spends it."""
    try:
        u = urlparse(url)
    except Exception:
        return False
    host = (u.hostname or "").lower()
    return (host in ("pixeldrain.com", "pixeldrain.net", "pixeldra.in")
            and u.path.startswith("/api/file/")
            and "recaptcha_response=" in u.query)


def is_gofile_url(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host == "gofile.io" or host.endswith(".gofile.io")

def gofile_content_id(url):
    """Extract the content ID from a Gofile URL. Handles both the CDN
    download form `/download/web/{id}/{name}` and the landing form `/d/{id}`."""
    try:
        path = urlparse(url).path
    except Exception:
        return None
    m = re.search(r"/download/web/([\w-]+)/", path)
    if m:
        return m.group(1)
    m = re.match(r"^/d/([\w-]+)", path)
    if m:
        return m.group(1)
    return None

def _firefox_gofile_token():
    """Pull the user's gofile accountToken from Firefox's localStorage.
    The browser-stored token has already been associated with content the
    user visited (the page's own /contents/ call did that), so it works
    where a freshly-minted guest token gets 401-notPremium — especially
    when Gofile is rate-limiting our IP. Returns None if not found."""
    import glob, sqlite3, shutil, tempfile
    # Firefox 150+ uses XDG paths (~/.config/mozilla/firefox); the legacy
    # ~/.mozilla path is only present on older installs. Glob both, plus
    # snap/flatpak variants, then pick the most-recently-modified match so
    # an active session's profile beats a stale one (e.g. leftover Flatpak
    # data after switching to apt).
    patterns = [
        os.path.join(_MAC_FF_ROOT, "Profiles", "*", "storage", "default", "https+++gofile.io", "ls", "data.sqlite"),
        os.path.join(_WIN_FF_ROOT, "Profiles", "*", "storage", "default", "https+++gofile.io", "ls", "data.sqlite"),
        os.path.expanduser("~/.config/mozilla/firefox/*/storage/default/https+++gofile.io/ls/data.sqlite"),
        os.path.expanduser("~/.mozilla/firefox/*/storage/default/https+++gofile.io/ls/data.sqlite"),
        os.path.expanduser("~/snap/firefox/common/.mozilla/firefox/*/storage/default/https+++gofile.io/ls/data.sqlite"),
        os.path.expanduser("~/.var/app/org.mozilla.firefox/config/mozilla/firefox/*/storage/default/https+++gofile.io/ls/data.sqlite"),
    ]
    candidates = []
    for pat in patterns:
        for path in glob.glob(pat):
            try:
                candidates.append((os.path.getmtime(path), path))
            except OSError:
                pass
    candidates.sort(reverse=True)
    for _, path in candidates:
        tmp = None
        try:
            # Copy out — Firefox holds a write lock while running.
            tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False).name
            shutil.copy2(path, tmp)
            con = sqlite3.connect(tmp)
            row = con.execute(
                "SELECT value FROM data WHERE key='appdataAccount'"
            ).fetchone()
            con.close()
            if not row:
                continue
            raw = row[0]
            blob = raw if isinstance(raw, (bytes, bytearray)) else raw.encode("latin-1", "replace")
            # Firefox stores localStorage values in Snappy-compressed
            # form. Rather than depend on a snappy lib, scan for the
            # literal `…token":"<value>"` — the value is unique and is
            # nearly always emitted as a literal run, not a back-ref.
            m = re.search(rb'oken"\s*:\s*"([A-Za-z0-9]{20,})"', blob)
            if m:
                return m.group(1).decode("ascii")
        except Exception:
            pass
        finally:
            if tmp:
                try: os.unlink(tmp)
                except Exception: pass
    return None

_GOFILE_WT_RUNNER = """import vm from "node:vm";
const quiet = { log() {}, warn() {}, error() {}, info() {} };
const ctx = { navigator: { userAgent: UA, language: LANG }, TextEncoder,
              crypto: globalThis.crypto, atob, btoa, console: quiet };
ctx.window = ctx; ctx.self = ctx;
vm.createContext(ctx);
vm.runInContext(CODE, ctx, { timeout: 5000 });
console.log(String(await ctx.generateWT(TOKEN)));
"""


def _gofile_sign(token, ua):
    """Return Gofile's X-Website-Token for `token`, or raise with the reason.

    Runs Gofile's own /js/wt.obf.js in Deno (Node as fallback) inside a bare
    vm context, like the browser does. Gofile instantly bans the IP for an hour
    on an invalid signature, so every doubt here raises instead of sending:
    the script is re-fetched every 30 min (its secret rotates; retired ones
    are what get banned), the local clock must agree with Gofile's (a
    future-window signature is invalid), and the output must look like a
    sha256 hex digest."""
    global _GOFILE_WT_JS
    from email.utils import parsedate_to_datetime
    if not _GOFILE_WT_JS or time.time() - _GOFILE_WT_JS[0] > 30 * 60:
        r = requests.get("https://gofile.io/js/wt.obf.js",
                         headers={"User-Agent": ua}, timeout=15)
        if r.status_code != 200 or "generateWT" not in r.text:
            raise RuntimeError(f"signer script: HTTP {r.status_code}")
        try:
            skew = time.time() - parsedate_to_datetime(r.headers["Date"]).timestamp()
        except Exception:
            skew = 0
        if abs(skew) > 300:
            raise RuntimeError(f"system clock is off by {int(skew)}s; "
                               "not signing (Gofile bans bad signatures)")
        _GOFILE_WT_JS = (time.time(), r.text)

    src = (f"const CODE = {json.dumps(_GOFILE_WT_JS[1])};\n"
           f"const TOKEN = {json.dumps(token)}, UA = {json.dumps(ua)}, "
           f"LANG = {json.dumps(_GOFILE_LANG)};\n" + _GOFILE_WT_RUNNER)
    deno = shutil.which("deno") or os.path.join(HOME, ".deno", "bin",
                                                "deno.exe" if IS_WIN else "deno")
    node = shutil.which("node")
    if os.path.exists(deno):
        cmd = [deno, "run", "--quiet", "--no-prompt", "--no-config", "-"]
    elif node:
        cmd = [node, "--input-type=module", "-"]
    else:
        raise RuntimeError("signer needs deno or node, neither found")
    p = subprocess.run(cmd, input=src, capture_output=True, text=True, timeout=30)
    wt = p.stdout.strip()
    if p.returncode != 0 or not re.fullmatch(r"[0-9a-f]{64}", wt):
        raise RuntimeError(f"signer failed: {(p.stderr or wt).strip()[:80]}")
    return wt


def _gofile_mint_guest(ua):
    """POST /accounts for a new guest token; None (and _GOFILE_LAST_ERR) on failure."""
    global _GOFILE_LAST_ERR
    try:
        r = requests.post("https://api.gofile.io/accounts",
                          headers={"User-Agent": ua}, timeout=15)
        data = r.json()
        if data.get("status") != "ok":
            _GOFILE_LAST_ERR = f"accounts API: status={data.get('status')!r}"
            return None
        token = (data.get("data") or {}).get("token")
        if not token:
            _GOFILE_LAST_ERR = "accounts API: no token in response"
        return token
    except Exception as e:
        _GOFILE_LAST_ERR = f"accounts API: {type(e).__name__}: {str(e)[:80]}"
        return None


def get_gofile_token(content_id=None):
    """Return a Gofile guest token, pre-authorizing it for `content_id` so
    the CDN serves the actual file rather than the landing page.

    On failure, sets `_GOFILE_LAST_ERR` so the caller can surface the
    specific step that broke (accounts API / signing / contents API)."""
    global _GOFILE_TOKEN, _GOFILE_LAST_ERR
    ua = HEADERS["User-Agent"]
    with _GOFILE_LOCK:
        # Reset so a stale error from a prior content doesn't leak into the
        # current attempt's "server returned HTML" detail.
        _GOFILE_LAST_ERR = ""
        token_from_browser = False
        if not _GOFILE_TOKEN:
            # 1) Prefer the user's Firefox-resident token — it works even
            # when Gofile is rate-limiting fresh /accounts mints from this
            # IP. Falls back to minting if no browser token found.
            ff = _firefox_gofile_token()
            if ff:
                _GOFILE_TOKEN = ff
                token_from_browser = True
        if not _GOFILE_TOKEN:
            _GOFILE_TOKEN = _gofile_mint_guest(ua)
        if not _GOFILE_TOKEN:
            return None
        if content_id and content_id not in _GOFILE_AUTHED_CONTENT:
            for attempt in (1, 2):
                try:
                    wt = _gofile_sign(_GOFILE_TOKEN, ua)
                except Exception as e:
                    _GOFILE_LAST_ERR = f"signing: {str(e)[:120]}"
                    return _GOFILE_TOKEN
                try:
                    r = requests.get(
                        f"https://api.gofile.io/contents/{content_id}",
                        headers={
                            "User-Agent": ua,
                            "Authorization": f"Bearer {_GOFILE_TOKEN}",
                            "X-Website-Token": wt,
                            "X-BL": _GOFILE_LANG,
                        },
                        timeout=15,
                    )
                    jd = r.json()
                except Exception as e:
                    _GOFILE_LAST_ERR = f"contents API: {type(e).__name__}: {str(e)[:80]}"
                    break
                status = jd.get("status")
                if status in ("error-token", "error-wrongToken") and attempt == 1:
                    # The account token itself was rejected — e.g. the Firefox
                    # `appdataAccount` entry, which Gofile's 2026-09 redesign
                    # left behind when it moved accounts to `gofile.accounts`.
                    # Do what the site does: drop it and use a fresh guest.
                    _GOFILE_TOKEN = _gofile_mint_guest(ua)
                    token_from_browser = False
                    if not _GOFILE_TOKEN:
                        return None
                    continue
                if status == "ok":
                    pwd = (jd.get("data") or {}).get("passwordStatus")
                    if pwd and pwd != "passwordOk":
                        _GOFILE_LAST_ERR = f"content needs password ({pwd})"
                    else:
                        _GOFILE_AUTHED_CONTENT.add(content_id)
                elif status == "error-notPremium" and token_from_browser:
                    # /contents/ returns notPremium for files marked
                    # premium-only — but the Firefox-resident token's
                    # cookie often still downloads them via the CDN
                    # (auth was established when the user loaded the d/
                    # page). Trust the cookie and let HEAD/GET decide.
                    _GOFILE_AUTHED_CONTENT.add(content_id)
                elif status == "error-notPremium":
                    _GOFILE_LAST_ERR = (
                        "Premium-only file (guests can stream-preview "
                        "but not download)"
                    )
                else:
                    _GOFILE_LAST_ERR = f"contents API: status={status!r}"
                break
        return _GOFILE_TOKEN


# ── Gradient text label (wordmark) ───────────────────────────────────────────
class GradientTextLabel(QLabel):
    """QLabel that paints its text with a vertical gradient derived from an accent
    color, plus a soft drop-shadow effect. Theme-aware — call set_accent() on
    dark/light toggle to re-sample stops."""

    def __init__(self, text="", family="Sans", size=18, weight=QFont.Weight.ExtraBold,
                 letter_spacing=4, parent=None):
        super().__init__(text, parent)
        self._accent = QColor("#3b82f6")
        self._stops = None          # explicit [(pos, "#hex"), …] overrides the accent-derived gradient
        self._family = family
        self._size = size
        self._weight = weight
        self._letter_spacing = letter_spacing
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(8)
        shadow.setOffset(0, 1)
        shadow.setColor(QColor(0, 0, 0, 70))
        self.setGraphicsEffect(shadow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._refresh_size()

    def set_accent(self, color_hex):
        self._accent = QColor(color_hex)
        self.update()

    def set_stops(self, stops):
        self._stops = stops
        self.update()

    def set_family(self, family):
        self._family = family
        self._refresh_size()
        self.update()

    def _make_font(self):
        font = QFont(self._family)
        font.setPixelSize(self._size)
        font.setWeight(self._weight)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self._letter_spacing)
        return font

    def _refresh_size(self):
        # Use tight glyph bounds (no descent waste) for accurate visual sizing.
        font = self._make_font()
        path = QPainterPath()
        path.addText(QPointF(0, 0), font, self.text())
        br = path.boundingRect()
        # Width: glyph ink + trailing letter-spacing + a small right pad for the
        # shadow halo. No LEFT pad — the wordmark's left edge must sit at
        # widget x=0 so a sibling FlatBearingLabel below aligns to the same
        # gridline.
        w = int(br.width() + self._letter_spacing * max(0, len(self.text()) - 1) + 6)
        h = int(br.height() + 10)  # small vertical padding for shadow halo
        self.setFixedSize(w, h)

    @staticmethod
    def _shift_lightness(color, amt):
        h, s, l, a = color.getHslF()
        return QColor.fromHslF(h, s, max(0.0, min(1.0, l + amt)), a)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        font = self._make_font()
        path = QPainterPath()
        path.addText(QPointF(0, 0), font, self.text())
        br = path.boundingRect()
        # Vertically center the glyph bounds; horizontally, cancel the left
        # side bearing so the first ink pixel sits at widget x=0 — the
        # sibling FlatBearingLabel below uses the same trick to stay aligned.
        offset_y = (self.height() - br.height()) / 2.0 - br.top()
        p.translate(-br.left(), offset_y)
        grad = QLinearGradient(0, br.top(), 0, br.bottom())
        if self._stops:
            for pos, hex_ in self._stops:
                grad.setColorAt(pos, QColor(hex_))
        else:
            grad.setColorAt(0.0, self._shift_lightness(self._accent,  0.08))
            grad.setColorAt(1.0, self._shift_lightness(self._accent, -0.10))
        p.fillPath(path, QBrush(grad))


class FlatBearingLabel(QLabel):
    """Plain-text label that paints with the left side bearing cancelled, so
    it lines up flush with a GradientTextLabel above it. Used for the
    DOWNLOAD MANAGER subtitle in the sidebar."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._color = QColor("#94a3b8")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def setColor(self, color_hex):
        self._color = QColor(color_hex)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        path = QPainterPath()
        path.addText(QPointF(0, 0), self.font(), self.text())
        br = path.boundingRect()
        offset_y = (self.height() - br.height()) / 2.0 - br.top()
        p.translate(-br.left(), offset_y)
        p.fillPath(path, QBrush(self._color))


# ── File-list redesign delegates (LDM_file_list_v1/README.md) ────────────────
#
# Each row column gets its own painter so the table can render the card-style
# layout — accent bar, two-line filename with squircle icon, striped progress
# bar, mono numeric cells, status pill — without leaving QTableWidget land.
# A shared 25 fps timer drives the stripe and pulse animations.


class _FlBaseDelegate(QStyledItemDelegate):
    """Common helpers + shared animation timer used by every column delegate."""

    _shared_timer = None
    _shared_views = set()

    def __init__(self, parent=None, sans_family="IBM Plex Sans",
                 mono_family="IBM Plex Mono"):
        super().__init__(parent)
        self._sans = sans_family
        self._mono = mono_family
        # Theme flag — flipped by _apply_table_style() so the row painters pick
        # dark vs light colors. Defaults light so first paint before theming is
        # correct on a light install.
        self.dark = False
        self._start_anim(parent)

    def _c(self, light, dark):
        """Pick a QColor for the current theme."""
        return QColor(dark if self.dark else light)

    @classmethod
    def _start_anim(cls, view):
        if view is None or not hasattr(view, "viewport"):
            return
        # Keep ONE timer on the base class. `cls._shared_timer = t` on a column
        # subclass made every column delegate start its own 25 fps timer
        # (~200 ticks/s, each scanning every row) — LDM idled at ~20% CPU (11/6/26).
        base = _FlBaseDelegate
        base._shared_views.add(view)
        if base._shared_timer is None:
            t = QTimer()
            t.timeout.connect(base._tick)
            t.start(40)
            base._shared_timer = t

    @classmethod
    def _tick(cls):
        dead = []
        for v in list(cls._shared_views):
            try:
                vp = v.viewport()
                if vp is None:
                    dead.append(v)
                    continue
                # Nothing to animate while the window is hidden in the tray or minimized.
                win = v.window()
                if not v.isVisible() or (win is not None and win.isMinimized()):
                    continue
                if cls._any_row_animating(v):
                    vp.update()
            except RuntimeError:
                dead.append(v)
        for v in dead:
            cls._shared_views.discard(v)

    @staticmethod
    def _any_row_animating(view):
        try:
            model = view.model()
        except Exception:
            return False
        if model is None:
            return False
        # The stripes live in the progress column (1); the IDM-style main list
        # hides it, so there is nothing visible to animate there.
        try:
            if view.isColumnHidden(1):
                return False
        except Exception:
            pass
        for r in range(model.rowCount()):
            s = model.index(r, 5).data(Qt.ItemDataRole.DisplayRole)
            if s == "Downloading":
                return True
        return False

    @staticmethod
    def _status_from(index):
        return index.siblingAtColumn(5).data(Qt.ItemDataRole.DisplayRole) or "Finished"

    @staticmethod
    def _pct_from(index):
        v = index.siblingAtColumn(1).data(Qt.ItemDataRole.UserRole + 1)
        try:
            return max(0, min(100, int(v)))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _font(family, px, weight=QFont.Weight.Normal, letter_spacing=None):
        f = QFont(family)
        f.setPixelSize(px)
        f.setWeight(weight)
        if letter_spacing is not None:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
        return f

    def _paint_cell_chrome(self, painter, option, draw_bottom_border=True):
        # Card-style row: surface bg, soft blue tint when selected, hairline
        # bottom divider. Theme-aware so the row interior matches the rest of the
        # dark-mode chrome instead of staying white.
        if self.dark:
            selected, base, divider = QColor(59, 130, 246, 40), QColor("#1e293b"), QColor("#334155")
        else:
            selected, base, divider = QColor("#eff6ff"), QColor("#ffffff"), QColor("#f1f5f9")
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, selected)
        else:
            painter.fillRect(option.rect, base)
        if draw_bottom_border:
            painter.setPen(QPen(divider, 1))
            y = option.rect.bottom()
            painter.drawLine(option.rect.left(), y, option.rect.right(), y)


class FlNameDelegate(_FlBaseDelegate):
    """Column 0 — 28px squircle icon, filename, EXT · TOTAL_SIZE sub-meta,
    plus the row's left accent bar painted on the leading edge."""

    _fallbacks_cached = None

    @classmethod
    def _fallbacks(cls):
        if cls._fallbacks_cached is not None:
            return cls._fallbacks_cached
        try:
            WS = QFontDatabase.WritingSystem
            skip = {WS.Any, WS.Latin, WS.Symbol}
            seen, ordered = set(), []
            for f in QFontDatabase.families(WS.Bengali) or []:
                if 'Noto Sans Bengali UI' in f and f not in seen:
                    seen.add(f); ordered.append(f)
            for ws in WS:
                if ws in skip:
                    continue
                for f in QFontDatabase.families(ws) or []:
                    if f not in seen:
                        seen.add(f); ordered.append(f)
            cls._fallbacks_cached = ordered
        except Exception:
            cls._fallbacks_cached = []
        return cls._fallbacks_cached

    @classmethod
    def _bengali_fallbacks(cls):
        # Short list for hot paint paths: only the preferred Bengali UI faces.
        # Every other script still renders through Qt's own fontconfig
        # fallback; the full list (~1,900 families) makes drawText crawl.
        return [f for f in cls._fallbacks() if 'Noto Sans Bengali UI' in f]

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self._paint_cell_chrome(painter, option)

        status = self._status_from(index)
        token = fl_status_token(status)

        # Left status accent bar — 3px wide, inset 8px top/bottom, hidden on Finished.
        if status != "Finished":
            bar_rect = QRectF(
                option.rect.left() + 0.0,
                option.rect.top() + 8.0,
                3.0,
                max(0.0, option.rect.height() - 16.0),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(token["accent"]))
            painter.drawRoundedRect(bar_rect, 2.0, 2.0)

        category = index.data(FL_ROLE_CATEGORY) or "Others"
        filename = (index.data(Qt.ItemDataRole.DisplayRole) or "").strip()
        total    = index.data(FL_ROLE_TOTAL) or ""

        # Icon at 28px.
        icon_size = 28
        icon_x = option.rect.left() + FL_ROW_LEFT_PAD
        icon_y = option.rect.top() + (option.rect.height() - icon_size) // 2
        pix = get_category_pixmap(category, icon_size)
        if pix is not None:
            painter.drawPixmap(icon_x, icon_y, pix)

        text_x = icon_x + icon_size + 11
        text_right = option.rect.right() - 8
        text_width = max(0, text_right - text_x)

        ext = ""
        if "." in filename:
            ext = filename.rsplit(".", 1)[-1].upper()
        sub_meta = " · ".join([p for p in (ext, str(total)) if p])

        # Layout the two text lines centred vertically within the row.
        primary_font = self._font(self._sans, 13, QFont.Weight.DemiBold)
        primary_font.setFamilies([self._sans] + self._fallbacks())
        secondary_font = self._font(self._mono, 10, QFont.Weight.Medium, letter_spacing=0.2)
        fm_p = QFontMetrics(primary_font)
        fm_s = QFontMetrics(secondary_font)

        line_gap = 1
        total_h = fm_p.height() + line_gap + fm_s.height()
        top = option.rect.top() + (option.rect.height() - total_h) // 2

        # Primary line — filename.
        painter.setFont(primary_font)
        painter.setPen(self._c("#0f172a", "#e2e8f0"))
        elided = fm_p.elidedText(filename, Qt.TextElideMode.ElideRight, text_width)
        painter.drawText(text_x, top + fm_p.ascent(), elided)

        # Secondary line — EXT · TOTAL_SIZE.
        if sub_meta:
            painter.setFont(secondary_font)
            painter.setPen(self._c("#94a3b8", "#64748b"))
            sub_y = top + fm_p.height() + line_gap + fm_s.ascent()
            elided_sub = fm_s.elidedText(sub_meta, Qt.TextElideMode.ElideRight, text_width)
            painter.drawText(text_x, sub_y, elided_sub)
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), FL_ROW_HEIGHT)


class FlProgressDelegate(_FlBaseDelegate):
    """Column 1 — striped/gradient/dashed progress bar + mono percent label."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_cell_chrome(painter, option)

        status = self._status_from(index)
        token = fl_status_token(status)
        pct = self._pct_from(index)

        cell_left = option.rect.left() + 6
        cell_right = option.rect.right() - 12
        bar_w = max(0, cell_right - cell_left)
        bar_h = 6
        pct_font = self._font(self._mono, 10, QFont.Weight.DemiBold, letter_spacing=0.2)
        fm = QFontMetrics(pct_font)

        stack_h = bar_h + 4 + fm.height()
        bar_top = option.rect.top() + (option.rect.height() - stack_h) // 2
        bar_rect = QRectF(cell_left, bar_top, bar_w, bar_h)

        is_queued = (status == "Queued")
        is_error  = (token["key"] == "error")

        if is_queued:
            # Empty 6px box with 1px dashed border, no fill.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen = QPen(self._c("#cbd5e1", "#475569"), 1, Qt.PenStyle.DashLine)
            pen.setDashPattern([4, 3])
            painter.setPen(pen)
            painter.drawRoundedRect(bar_rect, 3.0, 3.0)
        else:
            # Track.
            if is_error:
                track = QColor("#fee2e2") if not self.dark else QColor(248, 113, 113, 45)
            else:
                track = self._c("#e2e8f0", "#334155")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track)
            painter.drawRoundedRect(bar_rect, 3.0, 3.0)

            # Fill.
            if pct > 0 and token["bar"] is not None:
                fill_w = bar_rect.width() * (pct / 100.0)
                fill_rect = QRectF(bar_rect.left(), bar_rect.top(), fill_w, bar_rect.height())
                grad = QLinearGradient(fill_rect.left(), 0, fill_rect.right(), 0)
                grad.setColorAt(0.0, QColor(token["bar"][0]))
                grad.setColorAt(1.0, QColor(token["bar"][1]))
                painter.save()
                clip = QPainterPath()
                clip.addRoundedRect(bar_rect, 3.0, 3.0)
                painter.setClipPath(clip)
                if is_error:
                    painter.setOpacity(0.55)
                painter.setBrush(grad)
                painter.drawRect(fill_rect)

                # Inset highlight (1px white-ish line along the top edge).
                if not is_error and fill_w > 1:
                    painter.setOpacity(0.45)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(255, 255, 255, 115))
                    painter.drawRect(QRectF(fill_rect.left(), fill_rect.top(),
                                            fill_rect.width(), 1.0))
                    painter.setOpacity(1.0)

                # Animated diagonal stripes for active downloads.
                if status == "Downloading" and fill_w > 0:
                    offset = (time.time() / 1.2) * 24.0
                    painter.setOpacity(1.0)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(255, 255, 255, 64))
                    stripe_w = 6
                    spacing = 12
                    # Cover the full fill with 45° stripes, shifted by offset.
                    y0 = fill_rect.top() - bar_rect.height()
                    y1 = fill_rect.bottom() + bar_rect.height()
                    x_start = int(fill_rect.left() - bar_rect.height() - (offset % spacing) - spacing)
                    x_end = int(fill_rect.right() + bar_rect.height() + spacing)
                    for x in range(x_start, x_end, spacing):
                        poly = QPainterPath()
                        poly.moveTo(x, y1)
                        poly.lineTo(x + bar_rect.height(), y0)
                        poly.lineTo(x + bar_rect.height() + stripe_w, y0)
                        poly.lineTo(x + stripe_w, y1)
                        poly.closeSubpath()
                        painter.drawPath(poly)
                painter.restore()

        # Percent label.
        painter.setFont(pct_font)
        if status == "Finished":
            painter.setPen(self._c("#16a34a", "#4ade80"))
        else:
            painter.setPen(self._c("#64748b", "#94a3b8"))
        pct_text = f"{pct}%"
        painter.drawText(int(cell_left),
                         int(bar_top + bar_h + 4 + fm.ascent()),
                         pct_text)
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(180, FL_ROW_HEIGHT)


class FlDownloadedDelegate(_FlBaseDelegate):
    """Column 2 — `done` (bold, dark) ` / total` (muted), or just total when done."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_cell_chrome(painter, option)

        text = (index.data(Qt.ItemDataRole.DisplayRole) or "").strip()
        status = self._status_from(index)
        font = self._font(self._mono, 11, QFont.Weight.Medium)
        fm = QFontMetrics(font)
        avail = option.rect.width() - 8
        y = option.rect.top() + (option.rect.height() + fm.ascent() - fm.descent()) // 2

        def _center_x(w):
            # Center content under the centered "DOWNLOADED" header, matching
            # the Status/Date columns.
            return option.rect.left() + (option.rect.width() - w) // 2

        if status == "Finished":
            # Spec: finished rows show only the total size, not "size / size".
            if " / " in text:
                a, b = text.split(" / ", 1)
                if a.strip() == b.strip():
                    text = a.strip()
            shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, avail)
            painter.setFont(font)
            painter.setPen(self._c("#334155", "#cbd5e1"))
            painter.drawText(_center_x(fm.horizontalAdvance(shown)), y, shown)
        else:
            # Try to split "done / total". Falls back to plain rendering.
            if " / " in text:
                done, total = text.split(" / ", 1)
                bold = self._font(self._mono, 11, QFont.Weight.DemiBold)
                fm_b = QFontMetrics(bold)
                rest = f" / {total}"
                group_w = fm_b.horizontalAdvance(done) + fm.horizontalAdvance(rest)
                x = _center_x(group_w)
                painter.setFont(bold)
                painter.setPen(self._c("#0f172a", "#e2e8f0"))
                painter.drawText(x, y, done)
                painter.setFont(font)
                painter.setPen(self._c("#94a3b8", "#64748b"))
                painter.drawText(x + fm_b.horizontalAdvance(done), y, rest)
            else:
                shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, avail)
                painter.setFont(font)
                painter.setPen(self._c("#334155", "#cbd5e1"))
                painter.drawText(_center_x(fm.horizontalAdvance(shown)), y, shown)
        painter.restore()


class FlSpeedDelegate(_FlBaseDelegate):
    """Column 3 — mono. Active rows show ↓ green/bold; otherwise muted dash."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_cell_chrome(painter, option)

        text = (index.data(Qt.ItemDataRole.DisplayRole) or "—").strip() or "—"
        status = self._status_from(index)
        active = (status == "Downloading") and text not in ("—", "")
        if active:
            font = self._font(self._mono, 11, QFont.Weight.Bold)
            painter.setPen(self._c("#16a34a", "#4ade80"))
            shown = f"↓ {text}" if not text.startswith("↓") else text
        else:
            font = self._font(self._mono, 11, QFont.Weight.Medium)
            painter.setPen(self._c("#94a3b8", "#64748b"))
            shown = "—" if text in ("—", "") else text
        painter.setFont(font)
        fm = QFontMetrics(font)
        x = option.rect.left() + 4
        y = option.rect.top() + (option.rect.height() + fm.ascent() - fm.descent()) // 2
        painter.drawText(x, y, fm.elidedText(shown, Qt.TextElideMode.ElideRight,
                                              option.rect.width() - 8))
        painter.restore()


class FlEtaDelegate(_FlBaseDelegate):
    """Column 4 — mono ETA. Slate for active, muted dash otherwise."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_cell_chrome(painter, option)

        text = (index.data(Qt.ItemDataRole.DisplayRole) or "—").strip() or "—"
        status = self._status_from(index)
        font = self._font(self._mono, 11, QFont.Weight.Medium)
        if status == "Downloading" and text != "—":
            painter.setPen(self._c("#475569", "#cbd5e1"))
        else:
            painter.setPen(self._c("#94a3b8", "#64748b"))
            text = "—" if text in ("—", "") else text
        painter.setFont(font)
        fm = QFontMetrics(font)
        x = option.rect.left() + 4
        y = option.rect.top() + (option.rect.height() + fm.ascent() - fm.descent()) // 2
        painter.drawText(x, y, fm.elidedText(text, Qt.TextElideMode.ElideRight,
                                              option.rect.width() - 8))
        painter.restore()


class FlStatusDelegate(_FlBaseDelegate):
    """Column 5 — rounded pill with leading colored dot + status label.
    Active rows get a pulsing halo around the dot."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_cell_chrome(painter, option)

        raw_status = (index.data(Qt.ItemDataRole.DisplayRole) or "Finished").strip()
        # Verbose error messages ("Error: ERROR: [generic] HTTP 503 …") would
        # blow out the pill — collapse them to the canonical "Error" token while
        # still resolving the right color tokens.
        if raw_status.lower().startswith("error"):
            status, label = "Error", "Error"
        else:
            status, label = raw_status, raw_status
        token = fl_status_token(status)

        font = self._font(self._sans, 11, QFont.Weight.Bold, letter_spacing=0.2)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(label)
        # Uniform pill width: size for the widest status label so every pill
        # matches regardless of text length.
        widest = max(
            fm.horizontalAdvance(s)
            for s in ("Downloading", "File Missing", "Finished", "Error",
                      "Cancelled", "Paused", "Queued")
        )

        pad_left, pad_right = 8, 9
        dot_d = 6
        gap = 6
        pill_h = max(fm.height() + 2, 18)
        pill_w = pad_left + dot_d + gap + widest + pad_right

        pill_x = option.rect.left() + (option.rect.width() - pill_w) / 2.0
        pill_y = option.rect.top() + (option.rect.height() - pill_h) // 2
        pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)

        # Pill body.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(token["bg"]))
        painter.drawRoundedRect(pill_rect, pill_h / 2.0, pill_h / 2.0)

        # Center dot+label as a group inside the fixed-width pill.
        content_w = dot_d + gap + text_w
        content_x = pill_x + (pill_w - content_w) / 2.0
        dot_cx = content_x + dot_d / 2.0
        dot_cy = pill_y + pill_h / 2.0

        # Pulsing halo for active downloads.
        if status == "Downloading":
            phase = (time.time() / 1.6) % 1.0
            halo_r = (dot_d / 2.0) + (phase * 6.0)
            halo_alpha = int(140 * (1.0 - phase))
            painter.setBrush(QColor(token["dot"]))
            painter.setOpacity(halo_alpha / 255.0)
            painter.drawEllipse(QPointF(dot_cx, dot_cy), halo_r, halo_r)
            painter.setOpacity(1.0)

        # Dot.
        painter.setBrush(QColor(token["dot"]))
        painter.drawEllipse(QPointF(dot_cx, dot_cy), dot_d / 2.0, dot_d / 2.0)

        # Label.
        painter.setFont(font)
        painter.setPen(QColor(token["text"]))
        text_x = content_x + dot_d + gap
        text_y = pill_y + (pill_h + fm.ascent() - fm.descent()) // 2 - 1
        painter.drawText(int(text_x), int(text_y), label)
        painter.restore()


class FlDateDelegate(_FlBaseDelegate):
    """Column 6 — mono date string in muted slate."""

    @staticmethod
    def _humanize(text):
        # Convert app-stored "YYYY-MM-DD HH:MM" to "Today, HH:MM" / "Yesterday"
        # / "MMM DD" per the spec; leave other formats untouched.
        if not text:
            return ""
        try:
            import datetime as _dt
            parts = text.split(" ")
            d = _dt.datetime.strptime(parts[0], "%Y-%m-%d").date()
            today = _dt.date.today()
            delta = (today - d).days
            if delta == 0:
                return "Today"
            if delta == 1:
                return "Yesterday"
            if 0 <= delta < 365 and d.year == today.year:
                return d.strftime("%b %d").replace(" 0", " ")
            return d.strftime("%b %d, %Y")
        except Exception:
            return text

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_cell_chrome(painter, option)
        text = self._humanize((index.data(Qt.ItemDataRole.DisplayRole) or "").strip())
        font = self._font(self._mono, 11, QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(self._c("#64748b", "#94a3b8"))
        fm = QFontMetrics(font)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight,
                               option.rect.width() - 8)
        text_w = fm.horizontalAdvance(elided)
        x = option.rect.left() + (option.rect.width() - text_w) // 2
        y = option.rect.top() + (option.rect.height() + fm.ascent() - fm.descent()) // 2
        painter.drawText(x, y, elided)
        painter.restore()


# ── IDM-style download list (Internet Download Manager look) ────────────────
#
# Flat single-line rows, small file icon, plain Segoe UI text, classic blue
# selection (grey when the window isn't focused), no dividers. Logical columns
# are unchanged (0 name, 1 progress [hidden], 2 size, 3 rate, 4 time left,
# 5 status, 6 date, 7 description); the header shows them in IDM's order.

IDM_FONT_FAMILY = "Segoe UI"


class _IdmBaseDelegate(_FlBaseDelegate):
    # One shared font (+ metrics) per pixel size. Building a QFont with the
    # full fallback-family list for every cell made each scroll repaint ~95 ms.
    _font_cache = {}

    def _font_px(self, px=12):
        key = (px, self._sans)
        cached = _IdmBaseDelegate._font_cache.get(key)
        if cached is None:
            f = QFont(IDM_FONT_FAMILY)
            f.setFamilies([IDM_FONT_FAMILY, self._sans] + FlNameDelegate._bengali_fallbacks())
            f.setPixelSize(px)
            cached = _IdmBaseDelegate._font_cache[key] = (f, QFontMetrics(f))
        return cached[0]

    def _metrics_px(self, px=12):
        self._font_px(px)
        return _IdmBaseDelegate._font_cache[(px, self._sans)][1]

    def _paint_bg(self, painter, option):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        active = bool(option.state & QStyle.StateFlag.State_Active)
        if selected:
            if active:
                bg = self._c("#0078d7", "#2b5b9c")
            else:
                bg = self._c("#d9d9d9", "#3a4252")
        else:
            bg = self._c("#ffffff", "#1e293b")
        painter.fillRect(option.rect, bg)
        return selected and active

    def _text_color(self, highlighted, muted=False):
        if highlighted:
            return QColor("#ffffff")
        if muted:
            return self._c("#6b6b6b", "#94a3b8")
        return self._c("#000000", "#e2e8f0")

    def _cell_text(self, index):
        return (index.data(Qt.ItemDataRole.DisplayRole) or "").strip()

    def _draw_text(self, painter, option, text, highlighted, color=None, x_pad=6):
        painter.setFont(self._font_px())
        painter.setPen(color if (color is not None and not highlighted) else self._text_color(highlighted))
        fm = self._metrics_px()
        r = option.rect.adjusted(x_pad, 0, -4, 0)
        painter.drawText(r, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         fm.elidedText(text, Qt.TextElideMode.ElideRight, r.width()))

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        hl = self._paint_bg(painter, option)
        text, color = self.display(index)
        self._draw_text(painter, option, text, hl, color)
        painter.restore()

    def display(self, index):
        return self._cell_text(index), None

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), FL_ROW_HEIGHT)


class IdmNameDelegate(_IdmBaseDelegate):
    """Column 0 — file icon (film strip for videos) + file name."""
    ICON = 18

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        hl = self._paint_bg(painter, option)
        pix = get_file_icon_pixmap(index.data(FL_ROLE_CATEGORY) or "Others", self.ICON)
        x = option.rect.left() + 5
        if pix is not None:
            painter.drawPixmap(x, option.rect.top() + (option.rect.height() - self.ICON) // 2, pix)
        name_opt = QStyleOptionViewItem(option)
        name_opt.rect = option.rect.adjusted(self.ICON + 7, 0, 0, 0)
        self._draw_text(painter, name_opt, self._cell_text(index), hl)
        painter.restore()


class IdmSizeDelegate(_IdmBaseDelegate):
    """Column 2 — the file's total size, like IDM (not "done / total")."""
    def display(self, index):
        text = self._cell_text(index)
        if " / " in text:
            done, total = (t.strip() for t in text.split(" / ", 1))
            text = total if total and total not in ("—", "?", "0 B") else done
        return ("" if text == "—" else text), None


class IdmStatusDelegate(_IdmBaseDelegate):
    """Column 5 — Complete / 45% / Paused / Error … in IDM wording."""
    def display(self, index):
        raw = self._cell_text(index) or "Finished"
        if raw == "Finished":
            return "Complete", None
        if raw == "Downloading":
            return f"{self._pct_from(index)}%", None
        if raw.lower().startswith("error") or raw in ("File Missing", "Failed"):
            return ("Error" if raw.lower().startswith("error") else raw), self._c("#c00000", "#f87171")
        return raw, None


class IdmDescriptionDelegate(_IdmBaseDelegate):
    """Column 7 — what went wrong for failed rows, otherwise file type + source site."""
    _TYPE = {"Videos": "video", "Music": "audio", "Documents": "document",
             "Compressed": "archive", "Programs": "program"}

    def display(self, index):
        name_ix = index.siblingAtColumn(0)
        status = (index.siblingAtColumn(5).data(Qt.ItemDataRole.DisplayRole) or "").strip()
        if status.lower().startswith("error"):
            detail = re.sub(r"^(error:?\s*)+", "", status, flags=re.I).strip()
            return (detail or "Download failed"), self._c("#c00000", "#f87171")
        if status == "File Missing":
            return "File was moved or deleted", self._c("#c00000", "#f87171")
        filename = (name_ix.data(Qt.ItemDataRole.DisplayRole) or "").strip()
        ext = filename.rsplit(".", 1)[-1].upper() if "." in filename else ""
        kind = self._TYPE.get(name_ix.data(FL_ROLE_CATEGORY) or "", "file")
        url = name_ix.data(Qt.ItemDataRole.UserRole + 2) or ""
        host = ""
        try:
            host = urlparse(url).hostname or ""
        except Exception:
            pass
        labels = host.split(".")
        # site name only: file-eu-ldn-1.gofile.io -> gofile.io, x.bbc.co.uk -> bbc.co.uk
        keep = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in ("co", "com", "net", "org", "ac", "gov") else 2
        host = ".".join(labels[-keep:])
        parts = [f"{ext} {kind}".strip() if ext else kind.capitalize()]
        if host:
            parts.append(host)
        return " · ".join(parts), None


class IdmRateDelegate(_IdmBaseDelegate):
    """Column 3 — transfer rate while downloading, blank otherwise (as in IDM)."""
    def display(self, index):
        text = self._cell_text(index)
        if self._status_from(index) != "Downloading" or text in ("", "—"):
            return "", None
        return text.lstrip("↓ ").strip(), None


class IdmTimeLeftDelegate(_IdmBaseDelegate):
    """Column 4 — time left while downloading, blank otherwise."""
    def display(self, index):
        text = self._cell_text(index)
        if self._status_from(index) != "Downloading" or text in ("", "—"):
            return "", None
        return text, None


class IdmDateDelegate(_IdmBaseDelegate):
    """Column 6 — "Oct 17 14:05 2026" (IDM's Date Added format, no seconds stored)."""
    def display(self, index):
        text = self._cell_text(index)
        try:
            import datetime as _dt
            d = _dt.datetime.strptime(text[:16], "%Y-%m-%d %H:%M")
            return d.strftime("%b %d %H:%M %Y"), None
        except Exception:
            return text, None


# Back-compat aliases — older code references the original class names.
class NumericFontDelegate(_FlBaseDelegate):
    def __init__(self, family="Sans", weight=QFont.Weight.Medium, parent=None):
        super().__init__(parent)
        self._family = family
        self._weight = weight

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        f = QFont(option.font)
        f.setFamily(self._family)
        f.setWeight(self._weight)
        option.font = f


# Legacy filename delegate — superseded by FlNameDelegate but kept so any
# stray reference still resolves.
class FilenameFontDelegate(FlNameDelegate):
    pass


# Legacy progress delegate — superseded by FlProgressDelegate.
class ProgressDelegate(FlProgressDelegate):
    pass


# ── Combo hover delegate (Linux Qt6 workaround) ─────────────────────────────
class ComboHoverDelegate(QStyledItemDelegate):
    """Paints hover/selection highlight directly, bypassing platform style."""
    def __init__(self, accent_color="#2f81f7", parent=None):
        super().__init__(parent)
        self._accent = QColor(accent_color)

    def paint(self, painter, option, index):
        painter.save()
        is_hover = option.state & QStyle.StateFlag.State_MouseOver
        is_selected = option.state & QStyle.StateFlag.State_Selected
        if is_hover or is_selected:
            painter.fillRect(option.rect, self._accent)
            painter.setPen(QColor("#ffffff"))
        else:
            painter.setPen(option.palette.color(QPalette.ColorRole.Text))
        text = index.data(Qt.ItemDataRole.DisplayRole)
        text_rect = option.rect.adjusted(12, 0, -12, 0)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.restore()

    def sizeHint(self, option, index):
        sh = super().sizeHint(option, index)
        sh.setHeight(max(sh.height(), 32))
        return sh


# ── Fetch formats thread ─────────────────────────────────────────────────────
class FetchFormatsThread(QThread):
    formats_ready = pyqtSignal(str)
    info_ready    = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, url):
        super().__init__()
        self.url = url

    def run(self):
        try:
            self._run()
            return
        except Exception as e:
            err = str(e)
        if cookie_opts():
            # Browser cookies can be the problem themselves (unreadable Firefox
            # profile, a flagged session): try once without them.
            log_line(f"[YT-FETCH] failed with cookies: {err} — retrying without cookies")
            try:
                self._run(use_cookies=False)
                return
            except Exception as e2:
                log_line(f"[YT-FETCH] without cookies also failed: {e2}")
        log_line(f"[YT-FETCH ERROR] {err}")
        self.error.emit(err[:200])

    def _run(self, use_cookies=True):
        log_line(f"[YT-FETCH] URL: {self.url}  yt-dlp {yt_dlp.version.__version__}"
                 f"{' (updated copy)' if _YTDLP_OVERRIDE_USED else ''}"
                 f"  cookies={'yes' if use_cookies and cookie_opts() else 'no'}")
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True,
            'http_headers': {'User-Agent': HEADERS['User-Agent']},
            **(cookie_opts() if use_cookies else {}),
            **impersonate_opts(self.url),
            **ytdlp_fallback_opts(),
            **ytdlp_log_opts(),
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(self.url, download=False)
            if info is None:
                raise Exception("Could not fetch video info")
            title = info.get('title', 'video')
            log_line(f"[YT-FETCH] Success: {title}")
            duration = info.get('duration') or 0
            formats = info.get('formats') or []

            def _fmt_bytes(f):
                sz = f.get('filesize') or f.get('filesize_approx')
                if sz:
                    return int(sz)
                tbr = f.get('tbr')  # kbps (total bitrate)
                if tbr and duration:
                    return int(tbr * 1000 * duration / 8)
                return None

            # Best audio (we always merge an audio track for non-progressive video)
            audio_only = [
                f for f in formats
                if (f.get('vcodec') in (None, 'none'))
                and (f.get('acodec') and f.get('acodec') != 'none')
            ]
            audio_bytes = 0
            audio_kbps  = 0
            if audio_only:
                best_aud = max(audio_only, key=lambda f: f.get('abr') or 0)
                audio_bytes = _fmt_bytes(best_aud) or 0
                abr = best_aud.get('abr') or best_aud.get('tbr')
                if abr:
                    audio_kbps = int(round(abr))
                elif audio_bytes and duration:
                    audio_kbps = int(round(audio_bytes * 8 / duration / 1000))

            # Per-height best video format size
            heights = set()
            size_by_height = {}
            video_fmts = [
                f for f in formats
                if f.get('vcodec') and f.get('vcodec') != 'none'
            ]
            grouped = {}
            for f in video_fmts:
                h = f.get('height')
                if isinstance(h, int) and h > 0:
                    heights.add(h)
                    grouped.setdefault(h, []).append(f)
            for h, fmts in grouped.items():
                best = max(fmts, key=lambda f: f.get('tbr') or 0)
                vsize = _fmt_bytes(best)
                if not vsize:
                    continue
                is_progressive = (
                    best.get('acodec') and best.get('acodec') != 'none'
                )
                size_by_height[h] = (
                    vsize if is_progressive else vsize + audio_bytes
                )

            # What yt-dlp will really download for each quality card —
            # its default sort prefers AV1/VP9 over the fatter H.264 stream,
            # so "biggest bitrate at this height" overstated sizes (~2.4x).
            picks = {}
            for _qid, _sub, _sz, cap in YouTubeDialog.QUALITIES:
                try:
                    sel = ydl.build_format_selector(yt_video_format_spec(cap))
                    chosen = next(iter(ydl._select_formats(formats, sel)), None)
                except Exception as e:
                    print(f"[YT-FETCH] selector for {cap}p failed: {e}", flush=True)
                    chosen = None
                if not chosen:
                    continue
                parts = chosen.get('requested_formats') or [chosen]
                sizes = [_fmt_bytes(f) for f in parts]
                vpart = next((f for f in parts
                              if f.get('vcodec') not in (None, 'none')), chosen)
                picks[cap] = {
                    'bytes':  sum(sizes) if all(sizes) else None,
                    'height': vpart.get('height') or chosen.get('height'),
                    'fps':    vpart.get('fps') or chosen.get('fps'),
                    'codec':  _yt_codec_name(vpart.get('vcodec')),
                }

            payload = {
                'picks':         picks,
                'title':         title,
                'channel':       info.get('uploader') or info.get('channel') or '',
                'duration':      duration,
                'view_count':    info.get('view_count') or 0,
                'upload_date':   info.get('upload_date') or '',
                'thumbnail':     info.get('thumbnail') or '',
                'video_id':      info.get('id') or '',
                'heights':       sorted(heights, reverse=True),
                'size_by_height': size_by_height,
                'audio_bytes':   audio_bytes,
                'audio_kbps':    audio_kbps,
                'has_subs':      bool(info.get('subtitles') or info.get('automatic_captions')),
                'categories':    info.get('categories') or [],
            }
            self.info_ready.emit(payload)
            self.formats_ready.emit(title)


def yt_video_format_spec(height=None):
    """yt-dlp format spec for a video+audio download capped at ``height``.
    Used for the download AND for the size/codec shown on the quality cards,
    so the dialog always describes exactly the streams that get downloaded."""
    if not height:
        return "bestvideo+bestaudio/best"
    return (f"bestvideo[height<={height}]+bestaudio/"
            f"bestvideo[height<={height}]/best")


def _yt_codec_name(vcodec):
    v = (vcodec or "").lower()
    for prefix, name in (("av01", "AV1"), ("vp09", "VP9"), ("vp9", "VP9"),
                         ("avc", "H.264"), ("h264", "H.264"), ("hev", "HEVC"),
                         ("hvc", "HEVC"), ("h265", "HEVC")):
        if v.startswith(prefix):
            return name
    return v.split(".")[0].upper() if v and v != "none" else ""


# ── YouTube download thread ──────────────────────────────────────────────────
class _YTCancelled(Exception):
    """Raised inside the yt-dlp progress hook when the user clicks Stop.
    Caught in ``YouTubeDownloadThread.run`` and reported as a clean
    cancellation instead of an error."""
    pass


class YouTubeDownloadThread(QThread):
    progress  = pyqtSignal(int)
    speed     = pyqtSignal(str)
    size_info = pyqtSignal(str)
    eta       = pyqtSignal(str)
    log       = pyqtSignal(str)
    finished  = pyqtSignal(str)

    def __init__(self, url, ydl_opts):
        super().__init__()
        self.url = url
        self.ydl_opts = ydl_opts
        self.running = True
        # Video + audio come down as separate streams; the size label sums them.
        self._done_bytes = 0

    def _attempt(self, use_cookies):
        opts = dict(self.ydl_opts)
        opts['progress_hooks'] = [self.hook]
        opts['noplaylist'] = True
        if use_cookies:
            opts.update(cookie_opts())
        else:
            opts.pop('cookiefile', None)
            opts.pop('cookiesfrombrowser', None)
        opts.update(impersonate_opts(self.url))
        opts.update(ytdlp_fallback_opts())
        opts.update(ytdlp_log_opts())
        log_line(f"[YT-DL] {self.url}  format={opts.get('format')}  "
                 f"yt-dlp {yt_dlp.version.__version__}"
                 f"{' (updated copy)' if _YTDLP_OVERRIDE_USED else ''}  "
                 f"cookies={'yes' if use_cookies and cookie_opts() else 'no'}")
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(self.url, download=True)
            if info is None:
                raise Exception("Could not download video")

    def run(self):
        try:
            try:
                self._attempt(use_cookies=True)
            except _YTCancelled:
                raise
            except Exception as e:
                if not self.running or not cookie_opts() or not is_youtube_url(self.url):
                    raise
                # Stale/unreadable browser cookies break some downloads that
                # work fine signed-out: retry once without them.
                log_line(f"[YT-DL] failed with cookies: {e} — retrying without cookies")
                self.log.emit("Retrying without browser cookies\u2026")
                self._done_bytes = 0
                self._attempt(use_cookies=False)
            if self._done_bytes:
                total = format_size(self._done_bytes)
                self.size_info.emit(f"{total} / {total}")
            log_line(f"[YT-DL] finished: {self.url}")
            self.finished.emit("Finished")
        except _YTCancelled:
            self.finished.emit("Cancelled")
        except Exception as e:
            # yt-dlp wraps the cancellation in its own DownloadError; detect it
            # by checking self.running rather than the exception type.
            if not self.running:
                self.finished.emit("Cancelled")
            else:
                log_line(f"[YT-DL ERROR] {self.url}: {e}")
                self.finished.emit(f"Error: {str(e)[:80]}")

    def hook(self, d):
        if not self.running:
            raise _YTCancelled()
        ansi_escape = re.compile(r'\x1b\[[0-9;]*m|\[[0-9;]*m')
        def clean(s): return ansi_escape.sub('', s).strip()
        if d['status'] == 'downloading':
            p = clean(d.get('_percent_str', '0%')).replace('%', '').strip()
            info = d.get('info_dict') or {}
            idx, n = info.get('playlist_index'), info.get('n_entries') or info.get('playlist_count')
            try:
                pct = float(p)
                if idx and n and n > 1:
                    # A set/album: one bar for the whole thing, not per track.
                    pct = ((idx - 1) + pct / 100.0) * 100.0 / n
                    p = f"{pct:.1f}% (track {idx}/{n})"
                self.progress.emit(int(pct))
            except Exception:
                pass
            speed_str = clean(d.get('_speed_str', '—'))
            self.speed.emit(speed_str)
            dl = d.get('downloaded_bytes') or 0
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            if total:
                done = self._done_bytes + dl
                expected = max(self._expected_bytes(d), self._done_bytes + total)
                self.size_info.emit(f"{format_size(done)} / {format_size(expected)}")
                eta_secs = d.get('eta') or 0
                self.eta.emit(format_eta(eta_secs))
            else:
                self.size_info.emit(format_size(dl))
                self.eta.emit("—")
            self.log.emit(f"Downloading... {p}% at {speed_str}")
        elif d['status'] == 'finished':
            self._done_bytes += d.get('total_bytes') or d.get('downloaded_bytes') or 0
            info = d.get('info_dict') or {}
            idx, n = info.get('playlist_index'), info.get('n_entries') or info.get('playlist_count')
            self.progress.emit(int(idx * 100 / n) if idx and n and n > 1 else 100)
            self.eta.emit("—")
            self.log.emit("Processing / merging...")

    @staticmethod
    def _expected_bytes(d):
        """Combined size of all requested streams (video + audio), 0 if unknown."""
        fmts = (d.get('info_dict') or {}).get('requested_formats') or []
        sizes = [f.get('filesize') or f.get('filesize_approx') for f in fmts]
        return sum(sizes) if sizes and all(sizes) else 0


# ── Dialog style ─────────────────────────────────────────────────────────────
def make_dialog_style(dark=True):
    if dark:
        bg        = "#161b22"
        surface   = "#0d1117"
        border    = "#30363d"
        text      = "#e6edf3"
        muted     = "#8b949e"
        accent    = "#2f81f7"
        sel_bg    = "#1c2b3a"
        sel_text  = "#58a6ff"
        prog_track = "#21262d"
        prog_fill  = "#3fb950"
        input_bg  = "#010409"
        input_focus = "#0d1117"
    else:
        bg        = "#ffffff"
        surface   = "#f6f8fa"
        border    = "#d0d7de"
        text      = "#1f2328"
        muted     = "#656d76"
        accent    = "#0969da"
        sel_bg    = "#ddf4ff"
        sel_text  = "#0969da"
        prog_track = "#e5e7eb"
        prog_fill  = "#1a7f37"
        input_bg  = "#ffffff"
        input_focus = "#ffffff"

    return f"""
    QDialog {{
        background-color: {bg};
        color: {text};
    }}
    QDialog QWidget {{
        background-color: {bg};
        color: {text};
    }}
    QLabel {{
        color: {text};
        font-size: 13px;
        background-color: transparent;
    }}
    QLineEdit {{
        background-color: {input_bg};
        color: {text};
        border: 1px solid {border};
        border-radius: 8px;
        padding: 8px 12px;
        font-size: 13px;
    }}
    QLineEdit:focus {{
        border: 1px solid {accent};
        background-color: {input_focus};
    }}
    QPushButton {{
        border-radius: 8px;
        font-size: 13px;
        font-weight: 600;
        padding: 8px 18px;
        border: none;
    }}
    QComboBox {{
        background-color: {input_bg};
        color: {text};
        border: 1px solid {border};
        border-radius: 8px;
        padding: 7px 12px;
        font-size: 13px;
        min-height: 34px;
    }}
    QComboBox::drop-down {{ border: none; }}
    QComboBox QAbstractItemView {{
        background-color: {bg};
        color: {text};
        border: 1px solid {border};
        outline: none;
        selection-background-color: {accent};
        selection-color: #ffffff;
    }}
    QComboBox QAbstractItemView::item {{
        padding: 6px 12px;
        min-height: 28px;
    }}
    QComboBox QAbstractItemView::item:hover {{
        background-color: {accent};
        color: #ffffff;
    }}
    QGroupBox {{
        border: 1px solid {border};
        border-radius: 8px;
        margin-top: 18px;
        padding: 12px 10px 8px 10px;
        font-size: 12px;
        color: {muted};
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        subcontrol-position: top left;
        left: 1px;
        top: -1px;
        padding: 0 6px;
        background-color: {bg};
    }}
    QRadioButton {{ color: {text}; font-size: 13px; spacing: 6px; }}
    QTextEdit {{
        background-color: {surface};
        color: {muted};
        border: 1px solid {border};
        border-radius: 8px;
        font-size: 12px;
        font-family: 'JetBrains Mono', 'Cascadia Code', monospace;
        padding: 8px;
    }}
    QProgressBar {{
        background-color: {prog_track};
        border-radius: 5px;
        height: 8px;
        text-align: center;
        font-size: 11px;
        color: {text};
        border: none;
    }}
    QProgressBar::chunk {{
        background-color: {prog_fill};
        border-radius: 5px;
    }}
    QScrollBar:vertical {{
        background: transparent; width: 6px; margin: 4px 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {border}; border-radius: 3px; min-height: 24px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px; border: none; background: none;
    }}
"""

# Legacy alias — used by any code that still references DIALOG_STYLE directly
DIALOG_STYLE = make_dialog_style(dark=True)


def make_close_btn_style(dark=True):
    if dark:
        return (
            "QPushButton { background-color: #21262d; color: #e6edf3; border: 1px solid #30363d; }"
            "QPushButton:hover { background-color: #30363d; }"
        )
    return (
        "QPushButton { background-color: #f1f5f9; color: #475569; border: 1px solid #e2e8f0; }"
        "QPushButton:hover { background-color: #e2e8f0; }"
    )


# ── Main download thread ─────────────────────────────────────────────────────

# ── Redesigned downloader-dialog shared infrastructure ──────────────────────
# DIALOG_THEMES are scoped to the three redesigned downloader dialogs (Core,
# Stream, YouTube). They intentionally stay separate from the main app's THEMES
# so the dialogs can evolve their visual language without touching the rest.
DIALOG_THEMES = {
    "light": {
        "bg":        "#f1f5f9",
        "surface":   "#ffffff",
        "surface2":  "#f8fafc",
        "title_bg":  "#eef2f5",
        "card":      "#f8fafc",
        "input_bg":  "#ffffff",
        "border":    "#e2e8f0",
        "text":      "#0f172a",
        "muted":     "#64748b",
        "subtle":    "#94a3b8",
        "close_btn": "#e2e8f0",
        "bar_track": "#e2e8f0",
    },
    "dark": {
        "bg":        "#020617",
        "surface":   "#0f172a",
        "surface2":  "#020617",
        "title_bg":  "#0a121f",
        # Cards are LIGHTER than the surface in dark mode, so they pop forward.
        "card":      "#1e293b",
        "input_bg":  "#1e293b",
        "border":    "#334155",
        "text":      "#f1f5f9",
        "muted":     "#94a3b8",
        "subtle":    "#64748b",
        "close_btn": "#334155",
        "bar_track": "#0b1220",
    },
}

PLEX_SANS = '"IBM Plex Sans", "Segoe UI", system-ui, sans-serif'
PLEX_MONO = '"IBM Plex Mono", "SF Mono", "DejaVu Sans Mono", Menlo, monospace'


def _svg_rgba_to_qt(path):
    """Rewrite rgba() colors in an SVG to rgb() + matching *-opacity attrs so
    Qt's QSvgRenderer (which can't parse rgba()) renders them correctly.
    Returns a QByteArray ready to pass to QSvgRenderer."""
    from PyQt6.QtCore import QByteArray
    with open(path, "rb") as f:
        svg = f.read().decode("utf-8")
    rgba_re = re.compile(
        r'\b(fill|stroke|stop-color)\s*=\s*"\s*rgba\(\s*'
        r'(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)\s*"'
    )

    def repl(m):
        attr, r, g, b, a = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        opacity_attr = "stop-opacity" if attr == "stop-color" else f"{attr}-opacity"
        return f'{attr}="rgb({r},{g},{b})" {opacity_attr}="{a}"'

    return QByteArray(rgba_re.sub(repl, svg).encode("utf-8"))


# ── Inline SVG tile glyphs (replace OS-dependent emoji in dialog tiles) ──────
# Each SVG uses `currentColor` placeholders that get substituted with the
# active tone color at render time.  Kept tiny so QSvgRenderer can parse them
# without any external dependency.
_TILE_SVG_LINK = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2.2" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0 -5.7 -5.7l-1.2 1.2"/>'
    '<path d="M14 10a4 4 0 0 0 -5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.2 -1.2"/>'
    '</svg>'
)
_TILE_SVG_FOLDER = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2.0" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2v9a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2z"/>'
    '</svg>'
)
_TILE_SVG_CATEGORY = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2.0" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<rect x="3.5"  y="3.5"  width="7" height="7" rx="1.6"/>'
    '<rect x="13.5" y="3.5"  width="7" height="7" rx="1.6"/>'
    '<rect x="3.5"  y="13.5" width="7" height="7" rx="1.6"/>'
    '<rect x="13.5" y="13.5" width="7" height="7" rx="1.6"/>'
    '</svg>'
)
_TILE_SVG_CHEVRON_DOWN = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2.6" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<polyline points="6 9 12 15 18 9"/>'
    '</svg>'
)
_TILE_SVG_HDD = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round">'
    # Trapezoid roof + chassis as one continuous outline.
    '<path d="M21 13 L17.6 7.1 C17.2 6.4 16.5 6 15.7 6 H8.3 '
    'C7.5 6 6.8 6.4 6.4 7.1 L3 13 V17 C3 18.1 3.9 19 5 19 '
    'H19 C20.1 19 21 18.1 21 17 Z"/>'
    # Shelf where the sloped roof meets the chassis.
    '<line x1="3" y1="13" x2="21" y2="13"/>'
    # Two LED dots on the chassis (filled, no stroke).
    '<circle cx="7" cy="16" r="0.9" fill="currentColor" stroke="none"/>'
    '<circle cx="10" cy="16" r="0.9" fill="currentColor" stroke="none"/>'
    '</svg>'
)


def _render_svg_str_pixmap(svg_str, color_hex, size=18):
    """Render an inline SVG string into a transparent QPixmap, substituting
    ``currentColor`` placeholders with ``color_hex`` first. Used by dialog
    tiles so we don't depend on the user's emoji font."""
    from PyQt6.QtCore import QByteArray
    from PyQt6.QtSvg import QSvgRenderer
    svg = svg_str.replace("currentColor", color_hex)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    render_size = max(size * 4, 96)
    pix = QPixmap(render_size, render_size)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(p)
    p.end()
    return pix.scaled(size, size,
                      Qt.AspectRatioMode.KeepAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)


def _make_glyph_tile(svg_str, tone_color, dark, size=28, glyph_size=18):
    """Build a small rounded tile QLabel with a tinted SVG glyph centered
    inside. Used as the leading icon for URL / folder / category fields."""
    tile = QLabel()
    tile.setFixedSize(size, size)
    r, g, b = int(tone_color[1:3], 16), int(tone_color[3:5], 16), int(tone_color[5:7], 16)
    bg_alpha = 0.20 if dark else 0.12
    tile.setStyleSheet(
        f"background: rgba({r},{g},{b},{bg_alpha}); border-radius: 8px;"
    )
    tile.setPixmap(_render_svg_str_pixmap(svg_str, tone_color, size=glyph_size))
    tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return tile


def _render_svg_pixmap(icon_path, size):
    """Render an SVG file to a transparent QPixmap at the requested square size.
    Uses 4× super-sampling for crisp edges at typical UI sizes."""
    from PyQt6.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(_svg_rgba_to_qt(icon_path))
    render_size = max(size * 4, 192)
    pix = QPixmap(render_size, render_size)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(p)
    p.end()
    return pix.scaled(size, size,
                      Qt.AspectRatioMode.KeepAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)


class DownloaderDialogBase(QDialog):
    """Frameless, draggable chrome shared by the Core / Stream / YouTube
    downloader dialogs. Subclasses fill ``self.body`` with their content and
    set the footer via ``self._set_footer(widgets)``.
    """

    def __init__(self, parent=None, dark=False, window_title="LDM Downloader"):
        super().__init__(parent)
        self.dark = dark
        self.theme = DIALOG_THEMES["dark" if dark else "light"]
        self.setWindowTitle(window_title)
        # QDialog hides min/max by default — opt into the full system menu so
        # the OS title bar shows Minimize / Maximize / Close.
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self._build_chrome()

    def _build_chrome(self):
        t = self.theme

        self.setStyleSheet(
            f"QDialog {{ background-color: {t['surface']}; }}"
        )

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # Body region — subclasses populate this via body_layout.
        self.body = QWidget()
        self.body.setStyleSheet(f"background: {t['surface']};")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(0)
        outer_layout.addWidget(self.body, 1)

        # Footer — populated by subclasses via footer_layout.
        self.footer = QWidget()
        # Scoped to the footer itself — unscoped, the border-top cascaded onto
        # the summary label and drew a short line above "Will download …".
        self.footer.setObjectName("dlgFooter")
        self.footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.footer.setStyleSheet(
            f"#dlgFooter {{ background: {t['surface2']}; "
            f"border-top: 1px solid {t['border']}; }}"
        )
        self.footer_layout = QHBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(22, 14, 22, 14)
        self.footer_layout.setSpacing(10)
        outer_layout.addWidget(self.footer)

    # ── Background mode ──────────────────────────────────────────────────────
    # A hidden dialog keeps downloading (only close() cancels); its progress
    # still reaches the main list through the download_* signals.
    _backgrounded = False
    _bg_btn = None

    def send_to_background(self):
        if not self.isVisible():
            return
        self._backgrounded = True
        self.hide()

    def bring_back(self):
        """Show a backgrounded dialog again (from the list, or on an error)."""
        self._backgrounded = False
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _bg_needs_attention(self):
        """The download stopped on something only the user can resolve (paste
        a link, force an odd extension, update yt-dlp): never leave it hidden."""
        if self._bg_btn is not None:
            self._bg_btn.setVisible(False)
        if self._backgrounded:
            self.bring_back()


def _make_hero_band(parent, dark, icon_path, title, subtitle="", chip_label="",
                    accent_color="#3b82f6", accent_soft="rgba(0,0,0,0)"):
    """Engine-coloured band at the top of each downloader dialog: 56px squircle
    icon on the left, title (+ optional chip + subtitle) on the right, tinted
    gradient bg. When both ``subtitle`` and ``chip_label`` are empty, the title
    is vertically centred against the icon for a clean header-only look."""
    t = DIALOG_THEMES["dark" if dark else "light"]
    band = QWidget(parent)
    # ID selector: an unscoped border-bottom cascades to every child QLabel and
    # drew a stray underline beneath the title.
    band.setObjectName("heroBand")
    band.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    band.setStyleSheet(f"""
        #heroBand {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {accent_soft}, stop:0.75 transparent);
            border-bottom: 1px solid {t['border']};
        }}
    """)
    layout = QHBoxLayout(band)
    layout.setContentsMargins(22, 18, 22, 18)
    layout.setSpacing(16)

    icon_lbl = QLabel()
    icon_lbl.setFixedSize(56, 56)
    icon_lbl.setStyleSheet("background: transparent;")
    if icon_path and os.path.exists(icon_path):
        icon_lbl.setPixmap(_render_svg_pixmap(icon_path, 56))
    layout.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

    title_lbl = QLabel(title)
    title_lbl.setStyleSheet(
        f"font-family: {PLEX_SANS}; font-size: 19px; font-weight: 800; "
        f"color: {t['text']}; letter-spacing: -0.2px; background: transparent;"
    )

    if not subtitle and not chip_label:
        # Title-only header — center it vertically alongside the icon.
        layout.addWidget(title_lbl, 1, Qt.AlignmentFlag.AlignVCenter)
        return band

    text_col = QVBoxLayout()
    text_col.setSpacing(3)

    header_row = QHBoxLayout()
    header_row.setSpacing(10)
    header_row.addWidget(title_lbl)

    if chip_label:
        chip = QLabel(chip_label)
        chip.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 10px; font-weight: 700; "
            f"letter-spacing: 0.8px; padding: 3px 8px; border-radius: 10px; "
            f"background: rgba(148,163,184,0.18); color: {accent_color};"
        )
        chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_row.addWidget(chip)
    header_row.addStretch()
    text_col.addLayout(header_row)

    if subtitle:
        sub_lbl = QLabel(subtitle)
        sub_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: {t['muted']}; "
            f"background: transparent;"
        )
        sub_lbl.setWordWrap(True)
        text_col.addWidget(sub_lbl)

    layout.addLayout(text_col, 1)
    return band


class StripedProgressBar(QWidget):
    """Thick progress bar with a diagonal-stripe overlay.

    Replaces QProgressBar so we can: (a) guarantee the fill renders even at
    very small percentages, (b) draw the slanted highlight pattern that the
    design handoff calls for, and (c) keep the corners crisp via clipping
    instead of relying on QSS border-radius math.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0
        self._color_a = QColor("#22c55e")
        self._color_b = QColor("#16a34a")
        self._track   = QColor("#e2e8f0")
        self._border  = QColor("#cbd5e1")
        self._stripe  = QColor(255, 255, 255, 70)
        self.setFixedHeight(14)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)

    def set_colors(self, a, b, track, border, stripe_alpha=70):
        self._color_a = QColor(a)
        self._color_b = QColor(b)
        self._track   = QColor(track)
        self._border  = QColor(border)
        self._stripe  = QColor(255, 255, 255, stripe_alpha)
        self.update()

    def setValue(self, pct):
        self._value = max(0, min(100, int(pct)))
        self.update()

    def value(self):
        return self._value

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rf = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = rf.height() / 2.0

        # Track
        track_path = QPainterPath()
        track_path.addRoundedRect(rf, radius, radius)
        p.setClipPath(track_path)
        p.fillRect(rf, self._track)

        # Fill
        fw = rf.width() * (self._value / 100.0)
        if fw > 0.5:
            fill = QRectF(rf.left(), rf.top(), fw, rf.height())
            grad = QLinearGradient(0, rf.top(), 0, rf.bottom())
            grad.setColorAt(0, self._color_a)
            grad.setColorAt(1, self._color_b)
            p.fillRect(fill, grad)

            # Diagonal stripes inside the fill
            p.save()
            p.setClipRect(fill)
            p.setPen(QPen(self._stripe, 6))
            step = 14
            h = rf.height()
            x = rf.left() - h
            end = rf.left() + fw + h
            while x < end:
                p.drawLine(QPointF(x, rf.bottom()),
                           QPointF(x + h, rf.top()))
                x += step
            p.restore()

        # Border (drawn on top so it stays crisp at any fill level)
        p.setClipping(False)
        p.setPen(QPen(self._border, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rf, radius, radius)
        p.end()


class ProgressSection(QWidget):
    """Shared progress card at the bottom of every downloader dialog.

    States:
      - idle:        0% with the bar shown but flat
      - downloading: green bar, percentage + size + speed + ETA
      - complete:    blue bar, "✓ Complete" label, speed/ETA hidden
      - error:       red bar with an error message in place of size

    Sizes are flexible — callers pass either a human-readable string via
    ``set_size_text`` or numeric (downloaded, total) via ``update_progress``.
    """

    def __init__(self, parent=None, dark=False):
        super().__init__(parent)
        self.dark = dark
        self.theme = DIALOG_THEMES["dark" if dark else "light"]
        self._state = "idle"
        self._build_ui()
        # Ensure the parent layout can't squish us below the room needed for
        # 22px-bold pct label + bar + 12px speed/eta row + margins + spacing.
        self.setMinimumHeight(90)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Minimum)

    def _build_ui(self):
        t = self.theme
        # Plain strip (no card chrome) so the bar's edges line up with the
        # controls above it in the dialog body.
        self.setStyleSheet("background: transparent;")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 6, 0, 6)
        outer.setSpacing(8)

        top = QHBoxLayout()
        # 3px left inset on the text row only (bar stays flush) — guards
        # against bold-italic glyph negative LSB clipping the leading digit.
        top.setContentsMargins(3, 0, 0, 0)
        top.setSpacing(8)

        self.pct_lbl = QLabel("0%")
        _pct_font = QFont("IBM Plex Sans")
        _pct_font.setPixelSize(22)
        _pct_font.setWeight(QFont.Weight.Bold)
        self.pct_lbl.setFont(_pct_font)
        self.pct_lbl.setStyleSheet(
            f"color: {t['text']}; background: transparent;"
        )
        # Force the full 22px-bold line box. Parent's QVBoxLayout was
        # squishing the row to 15px, hiding the glyphs under the bar.
        _fm = self.pct_lbl.fontMetrics()
        self.pct_lbl.setFixedHeight(_fm.height() + 4)
        # Reserve the width of the widest value ("100%") up front. A label
        # that sizes to its text re-lays-out on every percentage change —
        # which shoves the status word beside it sideways as digits come and
        # go, and clips the label for one frame when it grows (2 digits → 3
        # at 100%, where it reads "10(" until the layout catches up).
        self.pct_lbl.setMinimumWidth(_fm.horizontalAdvance("100%") + 2)
        top.addWidget(self.pct_lbl)

        self.label_lbl = QLabel("ready")
        self.label_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: {t['muted']}; "
            f"background: transparent;"
        )
        top.addWidget(self.label_lbl)
        top.addStretch()

        self.size_lbl = QLabel("")
        self.size_lbl.setStyleSheet(
            f"font-family: {PLEX_MONO}; font-size: 12px; color: {t['muted']}; "
            f"background: transparent;"
        )
        top.addWidget(self.size_lbl)
        outer.addLayout(top)

        self.bar = StripedProgressBar()
        self.bar.setValue(0)
        outer.addWidget(self.bar)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        self.speed_lbl = QLabel("")
        self.eta_lbl = QLabel("")
        for lbl in (self.speed_lbl, self.eta_lbl):
            lbl.setStyleSheet(
                f"font-family: {PLEX_MONO}; font-size: 11.5px; color: {t['muted']}; "
                f"background: transparent;"
            )
        # Keep the speed/ETA row's height when it is hidden (complete/error),
        # so the % row and bar don't jump down when the download finishes.
        for lbl in (self.speed_lbl, self.eta_lbl):
            sp = lbl.sizePolicy(); sp.setRetainSizeWhenHidden(True); lbl.setSizePolicy(sp)
        bottom.addWidget(self.speed_lbl)
        bottom.addStretch()
        bottom.addWidget(self.eta_lbl)
        outer.addLayout(bottom)

        self._apply_bar_style("idle")

    def _apply_bar_style(self, state):
        t = self.theme
        if state == "error":
            grad_from, grad_to, border = "#ef4444", "#b91c1c", "#dc2626"
        elif state in ("downloading", "complete"):
            grad_from, grad_to, border = "#22c55e", "#16a34a", t['border']
        else:  # idle
            grad_from, grad_to, border = t['bar_track'], t['bar_track'], t['border']
        self.bar.set_colors(grad_from, grad_to, t['bar_track'], border)

    def set_pct(self, pct):
        pct = max(0, min(100, int(pct)))
        self.bar.setValue(pct)
        self.pct_lbl.setText(f"{pct}%")
        if pct >= 100 and self._state != "complete":
            self.mark_complete()
        elif 0 < pct < 100 and self._state not in ("downloading", "error"):
            self.mark_active()

    def set_size_text(self, text):
        self.size_lbl.setText(text or "")

    def set_speed_text(self, text):
        self.speed_lbl.setText(f"\u2193 {text}" if text else "")

    def set_eta_text(self, text):
        self.eta_lbl.setText(f"{text} remaining" if text else "")

    def set_stage(self, text):
        """Show a transient activity line (e.g. 'Requesting file size…',
        'Resuming from 1.2 GB…') next to the percentage, without changing the
        bar state. Overwritten by mark_active's 'downloaded' once bytes flow."""
        if not text:
            return
        self.label_lbl.setText(text)
        self.label_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: {self.theme['muted']}; "
            f"background: transparent;"
        )

    def mark_idle(self):
        self._state = "idle"
        self._apply_bar_style("idle")
        self.label_lbl.setText("ready")
        self.label_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: {self.theme['muted']}; "
            f"background: transparent;"
        )
        self.speed_lbl.show(); self.eta_lbl.show()

    def mark_active(self):
        self._state = "downloading"
        self._apply_bar_style("downloading")
        self.label_lbl.setText("downloaded")
        self.label_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: {self.theme['muted']}; "
            f"background: transparent;"
        )
        self.speed_lbl.show(); self.eta_lbl.show()

    def mark_complete(self):
        self._state = "complete"
        self._apply_bar_style("complete")
        self.pct_lbl.setText("100%")
        self.bar.setValue(100)
        self.label_lbl.setText("Complete")
        self.label_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: #16a34a; "
            f"font-weight: 700; background: transparent;"
        )
        self.speed_lbl.hide(); self.eta_lbl.hide()

    def mark_error(self, msg=""):
        self._state = "error"
        self._apply_bar_style("error")
        self.label_lbl.setText(msg or "Error")
        self.label_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: #dc2626; "
            f"font-weight: 700; background: transparent;"
        )
        self.speed_lbl.hide(); self.eta_lbl.hide()


def _dialog_btn_qss(theme, kind="secondary"):
    """Return a QSS string for one of the five primary button variants. Apply
    with btn.setStyleSheet(_dialog_btn_qss(self.theme, 'primaryGreen'))."""
    t = theme
    base = (
        f"QPushButton {{"
        f" padding: 9px 18px; border-radius: 10px;"
        f" font-family: {PLEX_SANS}; font-size: 13px; font-weight: 600;"
        f" border: none; outline: none;"
        f"}}"
    )
    variants = {
        "secondary":
            f" QPushButton {{ background: {t['surface']}; color: {t['text']};"
            f"   border: 1px solid {t['border']}; }}"
            f" QPushButton:hover {{ background: {t['card']}; }}"
            f" QPushButton:disabled {{ color: {t['subtle']}; background: {t['surface2']}; }}",
        "primaryGreen":
            " QPushButton { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "   stop:0 #22c55e, stop:1 #16a34a); color: white; }"
            " QPushButton:hover { background: #16a34a; }"
            " QPushButton:disabled { background: #94a3b8; color: #f1f5f9; }",
        "primaryRed":
            " QPushButton { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "   stop:0 #ef4444, stop:1 #dc2626); color: white; }"
            " QPushButton:hover { background: #dc2626; }"
            " QPushButton:disabled { background: #94a3b8; color: #f1f5f9; }",
        "primaryViolet":
            " QPushButton { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "   stop:0 #8b5cf6, stop:1 #6d28d9); color: white; }"
            " QPushButton:hover { background: #6d28d9; }"
            " QPushButton:disabled { background: #94a3b8; color: #f1f5f9; }",
        "primaryBlue":
            " QPushButton { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "   stop:0 #3b82f6, stop:1 #1d4ed8); color: white; }"
            " QPushButton:hover { background: #1d4ed8; }"
            " QPushButton:disabled { background: #94a3b8; color: #f1f5f9; }",
        "destructive":
            " QPushButton { background: rgba(239,68,68,0.08); color: #dc2626;"
            "   border: 1px solid rgba(239,68,68,0.30); }"
            " QPushButton:hover { background: rgba(239,68,68,0.16); }",
    }
    return base + variants.get(kind, variants["secondary"])


def _dialog_combo_inline_qss(theme, accent="#3b82f6", hide_arrow=False):
    """Style for a QComboBox sitting inside a tile-styled wrapper (no border
    of its own, transparent background). When ``hide_arrow`` is True the
    native chevron is fully suppressed so the wrapper can draw its own."""
    t = theme
    arrow_block = (
        " QComboBox::drop-down { width: 0; border: none; background: transparent; }"
        " QComboBox::down-arrow { image: none; width: 0; height: 0; }"
        if hide_arrow else
        f" QComboBox::drop-down {{"
        f"  subcontrol-origin: padding; subcontrol-position: center right;"
        f"  width: 22px; border: none; background: transparent;"
        f" }}"
        f" QComboBox::down-arrow {{"
        f"  image: none; width: 0; height: 0;"
        f"  border-left: 4px solid transparent; border-right: 4px solid transparent;"
        f"  border-top: 5px solid {accent}; margin-right: 8px;"
        f" }}"
    )
    return (
        f"QComboBox {{"
        f"  background: transparent; border: none; color: {t['text']};"
        f"  padding: 6px 4px 6px 4px; font-family: {PLEX_SANS}; font-size: 13.5px;"
        f"}}"
        f" QComboBox:hover {{ color: {t['text']}; }}"
        + arrow_block
    )


def _style_combo_popup(combo, theme, accent):
    """Style the QComboBox popup so hover/selection highlights work reliably.
    Sets stylesheet on the *view* directly (Qt's QStyleSheetStyle sometimes
    skips item :hover when set via the combo's parent stylesheet) and forces
    mouse-tracking + a vanilla QStyledItemDelegate so QSS wins over the
    native item painter."""
    t = theme
    r, g, b = int(accent[1:3], 16), int(accent[3:5], 16), int(accent[5:7], 16)
    hover_bg = f"rgba({r},{g},{b},0.12)"
    sel_bg   = f"rgba({r},{g},{b},0.20)"
    view = combo.view()
    view.setMouseTracking(True)
    view.setCursor(Qt.CursorShape.PointingHandCursor)
    view.setSpacing(2)
    # A plain QStyledItemDelegate forces QSS to take effect on item rendering
    # (without this, Qt's QComboBoxDelegate uses native styling on some
    # platforms and ignores :hover / :selected backgrounds).
    view.setItemDelegate(QStyledItemDelegate(view))
    view.setStyleSheet(
        f"QAbstractItemView, QListView {{"
        f"  background: {t['surface']}; color: {t['text']};"
        f"  border: 1px solid {t['border']}; border-radius: 10px;"
        f"  padding: 6px; outline: none;"
        f"  selection-background-color: {sel_bg}; selection-color: {accent};"
        f"  font-family: {PLEX_SANS}; font-size: 13.5px;"
        f"}}"
        f" QAbstractItemView::item, QListView::item {{"
        f"  min-height: 30px; padding: 6px 10px; border-radius: 6px;"
        f"  color: {t['text']}; background: transparent;"
        f"}}"
        f" QAbstractItemView::item:hover, QListView::item:hover {{"
        f"  background: {hover_bg}; color: {t['text']};"
        f"}}"
        f" QAbstractItemView::item:selected, QListView::item:selected {{"
        f"  background: {sel_bg}; color: {accent}; font-weight: 600;"
        f"}}"
    )
    # The popup window itself wraps the view in a QFrame container ("PopupFrame"
    # on most Qt builds). Without explicit styling, that frame paints with the
    # default window palette — visible as black/dark bars above and below the
    # rounded view. Paint it to match the surface and drop its border so only
    # the inner QListView's rounded rect shows.
    container = view.parent()
    if container is not None:
        container.setStyleSheet(
            f"background: {t['surface']}; border: 1px solid {t['border']}; "
            f"border-radius: 10px;"
        )


def _dialog_input_qss(theme):
    t = theme
    return (
        f"QLineEdit, QComboBox {{"
        f" background: {t['input_bg']}; color: {t['text']};"
        f" border: 1px solid {t['border']}; border-radius: 10px;"
        f" padding: 10px 12px; font-family: {PLEX_SANS}; font-size: 13.5px;"
        f"}}"
        f" QLineEdit:focus, QComboBox:focus {{"
        f" border: 1px solid #3b82f6;"
        f"}}"
        f" QLineEdit:read-only {{ color: {t['text']}; }}"
        f" QComboBox::drop-down {{ border: none; width: 22px; }}"
        f" QComboBox::down-arrow {{ image: none; width: 0; height: 0;"
        f"   border-left: 4px solid transparent; border-right: 4px solid transparent;"
        f"   border-top: 5px solid {t['muted']}; margin-right: 8px; }}"
        f" QComboBox QAbstractItemView {{"
        f"   background: {t['surface']}; color: {t['text']};"
        f"   border: 1px solid {t['border']}; selection-background-color: rgba(59,130,246,0.16);"
        f"   selection-color: {t['text']}; padding: 4px; outline: none;"
        f" }}"
    )


# ── Stream dialog ─────────────────────────────────────────────────────────────
# Extensions swapped for .mp3 when a stream is saved as audio (anything else,
# e.g. "Song.Title", is part of the name and kept).
VIDEO_EXTS_FOR_NAME = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".ts", ".flv",
                       ".avi", ".m3u8", ".m4a", ".aac", ".opus", ".ogg", ".wav"}
# Output paths of stream downloads currently running. Captured streams often
# share a generic name (Watch_VID_<date>.mp4), and a name that's only *in
# progress* isn't on disk yet, so the exists() check alone let two downloads
# pick the same name and overwrite each other.
_ACTIVE_STREAM_PATHS = set()


# Phone-camera default names carrying nothing but a date — VID_20261017,
# IMG-20261017, PXL_20261017, optionally "Watch ": not unique per video.
_GENERIC_MEDIA_NAME = re.compile(
    r'^(?:watch[ _-]+)?(?:vid|img|video|mov|pxl|dsc|mvimg)[ _-]*\d{8}$', re.I)


def _page_slug(url):
    """Last path segment of a page URL when it looks like an ID
    (streamfile.net/9j2grtbtyu6m -> 9j2grtbtyu6m)."""
    seg = urlparse(url or '').path.rstrip('/').rsplit('/', 1)[-1]
    seg = os.path.splitext(seg)[0]
    return seg if re.fullmatch(r'[A-Za-z0-9_-]{6,40}', seg) else ''


def _stream_temp_dir(url):
    """Per-URL yt-dlp temp dir: fragments of different streams can never mix,
    even under the same output name, while a resume of the same URL still
    finds its own fragments."""
    d = os.path.join(YT_DLP_TEMP_DIR, hashlib.sha1(url.encode()).hexdigest()[:16])
    os.makedirs(d, exist_ok=True)
    return d


class StreamDialog(DownloaderDialogBase):
    download_started  = pyqtSignal(str, str, str)
    download_progress = pyqtSignal(str, int, str, str, str)
    download_finished = pyqtSignal(str, str)
    download_name_updated = pyqtSignal(str, str, str)  # url, new_filename, new_path
    _lulu_probed      = pyqtSignal(bool, str)           # is_lulu, original error msg
    _title_ready      = pyqtSignal(str)                 # music-site track/set title

    def __init__(self, parent=None, url="", filename="", page_referer="", dark=True,
                 resume=False, save_dir=None):
        super().__init__(parent, dark=dark, window_title="LDM Stream Downloader")
        self._url          = url
        self._filename     = filename
        self._page_referer = page_referer
        self._resume          = resume
        self._resume_save_dir = save_dir
        self._last_size    = ""
        self._last_speed   = ""
        self._last_eta     = ""
        self._dl_path      = ""
        self.dl_thread     = None
        self._retried      = False
        self._force_retry  = False
        self._lulu_probe_done = False
        self._lulu_probed.connect(self._on_lulu_probed)
        self._title_ready.connect(self._on_title_ready)
        self._started = False
        self._finished_reported = False   # guards closeEvent from stomping Finished with Cancelled
        self._elapsed_start = None
        self._elapsed_timer = None

        self.resize(740, 480)
        self.setMinimumSize(620, 420)
        # Pre-resolve the display name so the user sees the final filename
        # before clicking Download.
        try:
            self._resolved_name = self._resolve_display_name(self._url, self._filename)
        except Exception:
            self._resolved_name = self._filename
        self._build_body()
        self._wire_footer()
        # The stats card makes this body taller than Core's; at the old fixed
        # 480px the progress section was squeezed into the footer (speed/ETA
        # row clipped while downloading, bar touching the buttons when done).
        # Size to the real content, with the same breathing room Core has.
        _need = self.minimumSizeHint().height()
        self.setMinimumHeight(_need)
        self.resize(self.width(), max(self.height(), _need + 28))
        if resume:
            # Resume: lock to the existing file's exact name + folder so yt-dlp's
            # outtmpl matches the fragments it already wrote to YT_DLP_TEMP_DIR
            # and continues instead of starting over.
            if filename:
                self.filename_edit.setText(filename)
            if save_dir:
                self.save_dir_edit.setText(save_dir)

    # ── UI ────────────────────────────────────────────────────────────────────
    def _build_body(self):
        t = self.theme

        icon_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "toolbar_icons", "stream.svg",
        )
        hero = _make_hero_band(
            self.body, self.dark, icon_path,
            title="Stream Downloader",
            subtitle="Captured video / HLS streams via yt-dlp.",
            chip_label="HLS",
            accent_color="#7c3aed",
            accent_soft=("rgba(139,92,246,0.16)" if self.dark else "rgba(139,92,246,0.10)"),
        )
        self.body_layout.addWidget(hero)

        content = QWidget()
        content.setStyleSheet(f"background: {t['surface']};")
        cl = QVBoxLayout(content)
        cl.setContentsMargins(22, 16, 22, 16)
        cl.setSpacing(10)

        cl.addLayout(self._field_label("URL"))
        cl.addWidget(self._url_field(self._url, tone="violet"))

        # Save as + Save in (two columns). Filename is editable so the user
        # can rename before yt-dlp starts; Save-In has a folder tile + Browse.
        save_row = QHBoxLayout()
        save_row.setSpacing(12)

        as_col = QVBoxLayout(); as_col.setSpacing(6)
        as_col.addLayout(self._field_label("Save as"))
        self.filename_edit = QLineEdit(self._resolved_name or self._filename)
        self.filename_edit.setStyleSheet(_dialog_input_qss(t))
        self.filename_edit.setPlaceholderText("Filename")
        as_col.addWidget(self.filename_edit)
        save_row.addLayout(as_col, 16)

        # Format: keep the video, or save just the audio as an MP3.
        fmt_col = QVBoxLayout(); fmt_col.setSpacing(6)
        fmt_col.addLayout(self._field_label("Format"))
        self.format_combo = QComboBox()
        self.format_combo.addItem("Video (MP4)", "video")
        self.format_combo.addItem("Audio (MP3)", "mp3")
        self.format_combo.setToolTip("Audio (MP3) saves only the sound, as a 320 kbps MP3")
        fmt_col.addWidget(self._combo_tile(self.format_combo, "#8b5cf6"))
        save_row.addLayout(fmt_col, 7)

        dir_col = QVBoxLayout(); dir_col.setSpacing(6)
        dir_col.addLayout(self._field_label("Save in"))
        self.save_dir_edit = QLineEdit(os.path.join(HOME, "Downloads", "Videos"))
        self.save_dir_edit.setStyleSheet(_dialog_input_qss(t))
        self.save_dir_edit.setCursorPosition(0)
        dir_col.addWidget(self._dir_field(self.save_dir_edit, tone="violet"))
        save_row.addLayout(dir_col, 12)
        cl.addLayout(save_row)
        if os.path.splitext(self.filename_edit.text())[1].lower() == ".mp3":
            self.format_combo.setCurrentIndex(1)       # music site, or resuming an MP3
            self._swap_format_paths(audio=True)
        self.format_combo.currentIndexChanged.connect(
            lambda _i: self._swap_format_paths(self._audio_mode()))
        self._title_pending = False
        self._waiting_for_title = False
        if is_audio_site_url(self._url) and not self._resume:
            self._placeholder_name = self.filename_edit.text()
            self._title_pending = True
            threading.Thread(target=self._fetch_title, daemon=True).start()

        # Live stats strip — colored dot + status label on the left, elapsed
        # clock on the right. Matches the design handoff (Stream window).
        stats = QFrame()
        stats.setObjectName("statsCard")
        stats.setStyleSheet(
            f"QFrame#statsCard {{ background: {t['card']}; "
            f"border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        sl = QHBoxLayout(stats)
        sl.setContentsMargins(16, 11, 16, 11)
        sl.setSpacing(12)

        self.status_dot = QLabel()
        self.status_dot.setFixedSize(12, 12)
        self.status_dot.setStyleSheet(
            "background: #22c55e; border-radius: 6px; border: 1px solid rgba(0,0,0,0.10);"
        )
        sl.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self.status_text = QLabel("READY")
        sl.addWidget(self.status_text, 0, Qt.AlignmentFlag.AlignVCenter)
        sl.addStretch()

        elapsed_col = QVBoxLayout()
        elapsed_col.setSpacing(2)
        elapsed_col.setContentsMargins(0, 0, 0, 0)
        elapsed_cap = QLabel("ELAPSED")
        elapsed_cap.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 10px; font-weight: 700; "
            f"letter-spacing: 0.8px; color: {t['subtle']}; background: transparent;"
        )
        elapsed_cap.setAlignment(Qt.AlignmentFlag.AlignRight)
        elapsed_col.addWidget(elapsed_cap)
        self.elapsed_lbl = QLabel("00:00")
        self.elapsed_lbl.setStyleSheet(
            f"font-family: {PLEX_MONO}; font-size: 13px; font-weight: 700; "
            f"color: {t['text']}; background: transparent;"
        )
        self.elapsed_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        elapsed_col.addWidget(self.elapsed_lbl)
        sl.addLayout(elapsed_col)
        cl.addWidget(stats)
        self._set_status("READY", "idle")

        # Recovery row — hidden until a Facebook URL needs manual paste.
        self.paste_row = QWidget()
        pl = QVBoxLayout(self.paste_row)
        pl.setContentsMargins(0, 0, 0, 0); pl.setSpacing(6)
        self.paste_hint = QLabel()
        self.paste_hint.setWordWrap(True)
        self.paste_hint.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: #f59e0b; "
            f"background: transparent;"
        )
        pl.addWidget(self.paste_hint)
        paste_inner = QHBoxLayout(); paste_inner.setSpacing(8)
        self.paste_input = QLineEdit()
        self.paste_input.setPlaceholderText("Paste the copied link here\u2026")
        self.paste_input.setStyleSheet(_dialog_input_qss(t))
        self.paste_input.returnPressed.connect(self._on_paste_submit)
        paste_inner.addWidget(self.paste_input, 1)
        self.paste_go_btn = QPushButton("Download")
        self.paste_go_btn.setStyleSheet(_dialog_btn_qss(t, "primaryViolet"))
        self.paste_go_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.paste_go_btn.clicked.connect(self._on_paste_submit)
        paste_inner.addWidget(self.paste_go_btn)
        pl.addLayout(paste_inner)
        self.paste_row.setVisible(False)
        cl.addWidget(self.paste_row)

        # Hidden log buffer — keeps existing log_box.append() calls valid
        # without rendering a console panel (the user prefers a clean UI).
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.hide()

        self.progress = ProgressSection(content, dark=self.dark)
        self.progress.mark_idle()
        cl.addWidget(self.progress)
        cl.addStretch(1)

        self.body_layout.addWidget(content, 1)

    def _wire_footer(self):
        t = self.theme
        # Force Download — shown only when yt-dlp bails on unusual extensions.
        self.force_dl_btn = QPushButton("Force Download")
        self.force_dl_btn.setStyleSheet(_dialog_btn_qss(t, "primaryViolet"))
        self.force_dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.force_dl_btn.clicked.connect(self._start_force_download)
        self.force_dl_btn.setVisible(False)
        self.footer_layout.addWidget(self.force_dl_btn)

        # Update yt-dlp — shown when YouTube/Facebook break a stale bundled yt-dlp.
        # Targets the env LDM actually imports from (the bundled venv), which a
        # system `pip install -U` would not touch.
        self.update_ytdlp_btn = QPushButton("Update yt-dlp")
        self.update_ytdlp_btn.setStyleSheet(_dialog_btn_qss(t, "primaryViolet"))
        self.update_ytdlp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_ytdlp_btn.clicked.connect(self._start_ytdlp_update)
        self.update_ytdlp_btn.setVisible(False)
        self.footer_layout.addWidget(self.update_ytdlp_btn)

        self.open_file_btn = QPushButton("Open File")
        self.open_file_btn.setStyleSheet(_dialog_btn_qss(t, "primaryBlue"))
        self.open_file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_file_btn.clicked.connect(self._open_downloaded_file)
        self.open_file_btn.setVisible(False)
        self.footer_layout.addWidget(self.open_file_btn)

        self.open_folder_btn = QPushButton("Open Folder")
        self.open_folder_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.open_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_btn.clicked.connect(self._open_downloaded_folder)
        self.open_folder_btn.setVisible(False)
        self.footer_layout.addWidget(self.open_folder_btn)

        self.footer_layout.addStretch(1)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setStyleSheet(_dialog_btn_qss(t, "destructive"))
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(self._cancel)
        self.stop_btn.setVisible(False)
        self.footer_layout.addWidget(self.stop_btn)

        self.close_btn = QPushButton("Close")
        self.close_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close)
        self.footer_layout.addWidget(self.close_btn)

        self.download_btn = QPushButton("Download")
        self.download_btn.setStyleSheet(_dialog_btn_qss(t, "primaryViolet"))
        self.download_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_btn.clicked.connect(self._start_download)
        self.download_btn.setDefault(True)
        self.footer_layout.addWidget(self.download_btn)

    def _field_label(self, text):
        t = self.theme
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(0)
        lbl = QLabel(text.upper())
        lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 11px; font-weight: 700; "
            f"letter-spacing: 0.8px; color: {t['muted']}; background: transparent;"
        )
        layout.addWidget(lbl); layout.addStretch()
        return layout

    def _fetch_title(self):
        """Music sites: look up the real track (or set/album) title so the file
        isn't named after the URL slug. Cheap: no formats are resolved."""
        try:
            opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                    "extract_flat": "in_playlist", **ytdlp_log_opts()}
            with yt_dlp.YoutubeDL(opts) as y:
                info = y.extract_info(self._url, download=False, process=False) or {}
            title = (info.get("title") or "").strip()
            artist = (info.get("uploader") or info.get("artist") or "").strip()
            if title and artist and artist.lower() not in title.lower():
                title = f"{artist} - {title}"
        except Exception as e:
            title = ""
            log_line(f"[audio-site] title lookup failed for {self._url}: {e}")
        try:
            self._title_ready.emit(title)       # "" = lookup failed, keep the slug name
        except RuntimeError:
            pass                                # dialog already closed

    def _on_title_ready(self, title):
        self._title_pending = False
        # Only replace our own placeholder: never a name the user typed, and
        # never once the download has started.
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1F]', "", title or "")[:120].strip()
        if safe and not self._started and \
                self.filename_edit.text() == getattr(self, "_placeholder_name", None):
            self._placeholder_name = f"{safe}.mp3" if self._audio_mode() else f"{safe}.mp4"
            self.filename_edit.setText(self._placeholder_name)
            self.filename_edit.setCursorPosition(0)
        if self._waiting_for_title:
            self._waiting_for_title = False
            self._start_download()

    def _title_wait_timeout(self):
        if self._waiting_for_title:             # lookup is slow: go with the slug name
            self._waiting_for_title = False
            self._title_pending = False
            self._start_download()

    def _combo_tile(self, combo, tone_color):
        """Tile-styled frame (same as Save in) around a transparent combo, with
        a real SVG chevron (Qt's CSS-triangle arrow renders as a smudge)."""
        t = self.theme
        frame = QFrame()
        frame.setStyleSheet(
            f"background: {t['input_bg']}; border: 1px solid {t['border']}; "
            f"border-radius: 10px;"
        )
        h = QHBoxLayout(frame)
        h.setContentsMargins(10, 6, 6, 6)
        h.setSpacing(4)
        combo.setStyleSheet(_dialog_combo_inline_qss(t, tone_color, hide_arrow=True))
        combo.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_combo_popup(combo, t, tone_color)
        h.addWidget(combo, 1)
        chevron = QPushButton()
        chevron.setCursor(Qt.CursorShape.PointingHandCursor)
        chevron.setFlat(True)
        chevron.setFixedSize(28, 28)
        chevron.setIcon(QIcon(_render_svg_str_pixmap(_TILE_SVG_CHEVRON_DOWN, tone_color, size=18)))
        chevron.setIconSize(QSize(18, 18))
        chevron.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0; }"
            " QPushButton:hover { background: rgba(139,92,246,0.12); border-radius: 6px; }")
        chevron.clicked.connect(combo.showPopup)
        h.addWidget(chevron)
        return frame

    def _audio_mode(self):
        return getattr(self, "format_combo", None) is not None and \
            self.format_combo.currentData() == "mp3"

    def _swap_format_paths(self, audio):
        """Follow the Format choice: .mp3 <-> .mp4 on the name, and Music <->
        Videos for the folder while it is still the default one."""
        name = self.filename_edit.text().strip()
        base, ext = os.path.splitext(name)
        if audio and ext.lower() != ".mp3":
            if ext.lower() not in VIDEO_EXTS_FOR_NAME:
                base = name
            self.filename_edit.setText(f"{base or 'audio'}.mp3")
        elif not audio and ext.lower() == ".mp3":
            self.filename_edit.setText(f"{base}.mp4")
        videos = os.path.join(HOME, "Downloads", "Videos")
        music = os.path.join(HOME, "Downloads", "Music")
        cur = os.path.normpath(self.save_dir_edit.text().strip() or videos)
        if audio and cur == os.path.normpath(videos):
            self.save_dir_edit.setText(music)
        elif not audio and cur == os.path.normpath(music):
            self.save_dir_edit.setText(videos)
        self.save_dir_edit.setCursorPosition(0)

    def _url_field(self, value, tone="violet"):
        t = self.theme
        tone_color = {"blue": "#3b82f6", "violet": "#8b5cf6", "red": "#ef4444"}[tone]
        sel_rgb = (
            "rgba(59,130,246,0.35)"  if tone == "blue"  else
            "rgba(139,92,246,0.35)"  if tone == "violet" else
            "rgba(239,68,68,0.35)"
        )
        frame = QFrame()
        frame.setStyleSheet(
            f"background: {t['input_bg']}; border: 1px solid {t['border']}; "
            f"border-radius: 10px;"
        )
        h = QHBoxLayout(frame)
        h.setContentsMargins(10, 8, 12, 8); h.setSpacing(12)
        h.addWidget(_make_glyph_tile(_TILE_SVG_LINK, tone_color, self.dark))
        self.url_edit = QLineEdit(value)
        self.url_edit.setReadOnly(True)
        self.url_edit.setCursorPosition(0)
        self.url_edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: {t['text']}; "
            f"font-family: {PLEX_SANS}; font-size: 13.5px; "
            f"selection-background-color: {sel_rgb}; "
            f"selection-color: {t['text']}; }}"
        )
        h.addWidget(self.url_edit, 1)
        return frame

    def _dir_field(self, line_edit, tone="violet", browse_label="Browse"):
        """Wrap a directory QLineEdit in a tile-styled frame: folder glyph on
        the left, the editable path in the middle, a small Browse button on
        the right that pops QFileDialog.getExistingDirectory."""
        t = self.theme
        tone_color = {"blue": "#3b82f6", "violet": "#8b5cf6", "red": "#ef4444"}[tone]
        hover_bg = (
            "rgba(59,130,246,0.10)"  if tone == "blue"  else
            "rgba(139,92,246,0.10)"  if tone == "violet" else
            "rgba(239,68,68,0.10)"
        )
        sel_rgb = (
            "rgba(59,130,246,0.35)"  if tone == "blue"  else
            "rgba(139,92,246,0.35)"  if tone == "violet" else
            "rgba(239,68,68,0.35)"
        )
        frame = QFrame()
        frame.setStyleSheet(
            f"background: {t['input_bg']}; border: 1px solid {t['border']}; "
            f"border-radius: 10px;"
        )
        h = QHBoxLayout(frame)
        h.setContentsMargins(10, 8, 8, 8); h.setSpacing(10)
        h.addWidget(_make_glyph_tile(_TILE_SVG_FOLDER, tone_color, self.dark))

        line_edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: {t['text']}; "
            f"font-family: {PLEX_SANS}; font-size: 13.5px; "
            f"selection-background-color: {sel_rgb}; "
            f"selection-color: {t['text']}; }}"
        )
        h.addWidget(line_edit, 1)

        browse = QPushButton(browse_label)
        browse.setCursor(Qt.CursorShape.PointingHandCursor)
        browse.setStyleSheet(
            f"QPushButton {{ background: {t['card']}; color: {t['text']}; "
            f"border: 1px solid {t['border']}; border-radius: 7px; "
            f"padding: 4px 10px; font-family: {PLEX_SANS}; font-size: 12px; "
            f"font-weight: 600; }} "
            f"QPushButton:hover {{ background: {hover_bg}; "
            f"border-color: {tone_color}; color: {tone_color}; }}"
        )
        browse.clicked.connect(lambda: self._pick_dir(line_edit))
        h.addWidget(browse)
        return frame

    def _pick_dir(self, line_edit):
        start = line_edit.text().strip() or os.path.join(HOME, "Downloads", "Videos")
        chosen = QFileDialog.getExistingDirectory(self, "Select folder", start)
        if chosen:
            line_edit.setText(chosen)

    # ── Status / elapsed helpers ──────────────────────────────────────────────
    def _set_status(self, text, accent="active"):
        t = self.theme
        colors = {
            "active": "#22c55e",
            "retry":  "#f59e0b",
            "error":  "#ef4444",
            "idle":   t['muted'],
            "done":   "#3b82f6",
        }
        c = colors.get(accent, t['muted'])
        self.status_dot.setStyleSheet(
            f"background: {c}; border-radius: 6px; "
            f"border: 1px solid rgba(0,0,0,0.10);"
        )
        self.status_text.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 11px; font-weight: 700; "
            f"letter-spacing: 0.8px; color: {c}; background: transparent;"
        )
        self.status_text.setText(text.upper())

    def _start_elapsed(self):
        if self._elapsed_timer is not None:
            return
        self._elapsed_start = time.monotonic()
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.timeout.connect(self._tick_elapsed)
        self._elapsed_timer.start(1000)
        self._tick_elapsed()

    def _stop_elapsed(self):
        if self._elapsed_timer is not None:
            self._elapsed_timer.stop()
            self._elapsed_timer = None

    def _tick_elapsed(self):
        if not self._elapsed_start:
            return
        secs = int(time.monotonic() - self._elapsed_start)
        mm, ss = divmod(secs, 60)
        hh, mm = divmod(mm, 60)
        self.elapsed_lbl.setText(f"{hh:02d}:{mm:02d}:{ss:02d}" if hh else f"{mm:02d}:{ss:02d}")

    # ── Behaviour (preserves legacy logic verbatim) ──────────────────────────
    def _start_force_download(self):
        """Bypass yt-dlp and download directly via HTTP (curl/requests).
        Used when yt-dlp refuses due to an unusual extension (e.g. .php redirect
        that actually serves video/mp4 content)."""
        self._force_retry = True
        self.force_dl_btn.setVisible(False)
        self.update_ytdlp_btn.setVisible(False)
        self.download_btn.setVisible(False)
        self.stop_btn.setVisible(True)
        self.stop_btn.setEnabled(True)
        self.progress.mark_active()
        self.log_box.append("Bypassing yt-dlp \u2014 downloading directly via HTTP\u2026")
        self._set_status("DOWNLOADING (FORCE)", "active")

        folder = self.save_dir_edit.text().strip() or os.path.join(HOME, "Downloads", "Videos")
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            folder = os.path.join(HOME, "Downloads", "Videos")
            os.makedirs(folder, exist_ok=True)
            self.save_dir_edit.setText(folder)
        user_name = self.filename_edit.text().strip()
        display_name = user_name or self._resolve_display_name(self._url, self._filename)
        base, _ = os.path.splitext(display_name)
        display_name = f"{base}.mp4"
        self.filename_edit.setText(display_name)
        self._dl_path = os.path.join(folder, display_name)
        self.open_file_btn.setVisible(False)
        self.open_folder_btn.setVisible(False)
        # Update the existing table row instead of creating a second one
        self.download_name_updated.emit(self._url, display_name, self._dl_path)
        # is_video=False → uses curl/requests (bypasses yt-dlp entirely)
        self.dl_thread = DownloadThread(
            self._url, display_name, is_video=False,
            referer=self._page_referer or ""
        )
        self.dl_thread.progress.connect(self._on_progress)
        self.dl_thread.speed.connect(self._on_speed)
        self.dl_thread.downloaded.connect(self._on_size)
        self.dl_thread.eta.connect(self._on_eta)
        self.dl_thread.name_finalized.connect(self._on_name_finalized)
        self.dl_thread.finished.connect(self._on_finished)
        self.dl_thread.start()

    def _on_name_finalized(self, filename, path):
        """Same sync as CoreDownloaderDialog: the worker writes to the
        category folder under its own final name, so _dl_path has to follow it
        or Open File / Open Folder act on a path that doesn't exist."""
        self._dl_path = path
        if filename != self.filename_edit.text().strip():
            self.filename_edit.setText(filename)
        folder = os.path.dirname(path)
        if folder and folder != self.save_dir_edit.text().strip():
            self.save_dir_edit.setText(folder)
            self.save_dir_edit.setCursorPosition(0)
        self.download_name_updated.emit(self._url, filename, path)

    def _start_ytdlp_update(self):
        """Update the yt-dlp that LDM actually imports (the bundled venv for
        packaged installs) via `sys.executable -m pip`, so the fix sticks
        without the user hunting for the right Python."""
        self.update_ytdlp_btn.setEnabled(False)
        self.update_ytdlp_btn.setText("Updating…")
        self.download_btn.setVisible(False)
        self._set_status("UPDATING YT-DLP…", "active")
        self.log_box.append("Updating yt-dlp — this can take a minute…")
        self._ytdlp_update_thread = _YtDlpUpdateThread()
        self._ytdlp_update_thread.log.connect(self.log_box.append)
        self._ytdlp_update_thread.done.connect(self._on_ytdlp_update_done)
        self._ytdlp_update_thread.start()

    def _on_ytdlp_update_done(self, ok):
        self.update_ytdlp_btn.setEnabled(True)
        self.update_ytdlp_btn.setText("Update yt-dlp")
        if ok:
            self.update_ytdlp_btn.setVisible(False)
            self.log_box.append(
                "yt-dlp updated. Please fully restart LDM, then try the download again."
            )
            self._set_status("RESTART LDM TO APPLY", "retry")
            self.progress.mark_error("Restart LDM to apply update")
        else:
            self.log_box.append(
                "Automatic update failed. Open a terminal and run:\n"
                f"  {sys.executable} -m pip install -U yt-dlp"
            )
            self._set_status("UPDATE FAILED", "error")

    def _on_paste_submit(self):
        pasted = self.paste_input.text().strip()
        if not pasted:
            return
        self._url = pasted
        self._page_referer = pasted
        self.paste_row.setVisible(False)
        self.url_edit.setText(pasted)
        self.url_edit.setCursorPosition(0)
        # Reset for a fresh attempt
        self._retried = False
        self._force_retry = False
        self.progress.mark_idle()
        self._set_status("STARTING\u2026", "active")
        self._start_download()

    def _resolve_display_name(self, url, filename):
        """
        Generate a meaningful filename for social/stream downloads.
        Handles both CDN URLs (fbcdn.net, twimg.com) and page URLs.
        Priority: social ID from URL/referer -> efg decode -> timestamp.
        """
        import base64, json as _json
        try:
            from urllib.parse import urlparse, parse_qs
            p    = urlparse(url)
            host = p.netloc.lower()
            ref  = self._page_referer or ''
            ts   = time.strftime('%Y-%m-%d_%H-%M-%S')

            # Twitter/X
            is_twitter = any(d in host for d in ('twimg.com', 'twitter.com', 'x.com'))
            is_twitter_ref = any(d in ref for d in ('twitter.com', 'x.com'))
            if is_twitter or is_twitter_ref:
                for src in (url, ref):
                    m = re.search(r'/status/(\d+)', src)
                    if m: return f'twitter_{m.group(1)}.mp4'
                return f'twitter_{ts}.mp4'

            # Instagram
            is_insta_host = 'instagram.com' in host or 'cdninstagram.com' in host
            is_insta_cdn  = 'fbcdn.net' in host and 'instagram' in ref
            if is_insta_host or is_insta_cdn:
                for src in (url, ref):
                    m = re.search(r'/(?:reels?|p|tv)/([A-Za-z0-9_\-]+)', src)
                    if m and len(m.group(1)) > 4:
                        return f'instagram_{m.group(1)}.mp4'
                if 'fbcdn.net' in host:
                    qs  = parse_qs(p.query)
                    efg = qs.get('efg', [None])[0]
                    if efg:
                        try:
                            meta = _json.loads(base64.b64decode(efg + '==').decode())
                            vid  = meta.get('video_id')
                            if vid: return f'instagram_{vid}.mp4'
                        except Exception:
                            pass
                return f'instagram_{ts}.mp4'

            # Facebook
            is_fb_host = any(d in host for d in ('facebook.com', 'fb.watch', 'fbcdn.net'))
            is_fb_ref  = any(d in ref for d in ('facebook.com', 'fb.watch'))
            if is_fb_host or is_fb_ref:
                for src in (url, ref):
                    m = re.search(r'/(?:reel|videos)/([\d]+)', src)
                    if not m: m = re.search(r'[?&]v=([\d]+)', src)
                    if not m: m = re.search(r'/share/[vr]/([A-Za-z0-9_\-]+)', src)
                    if m: return f'facebook_{m.group(1)}.mp4'
                if 'fbcdn.net' in host:
                    qs  = parse_qs(p.query)
                    efg = qs.get('efg', [None])[0]
                    if efg:
                        try:
                            meta = _json.loads(base64.b64decode(efg + '==').decode())
                            vid  = meta.get('video_id')
                            if vid: return f'facebook_{vid}.mp4'
                        except Exception:
                            pass
                return f'facebook_{ts}.mp4'

            # pvvstream / pvvstream CDN  —  URL pattern:
            #   /videos/{VIDEO_ID}/{RES_ID}/vid_{quality}.mp4
            # Extract both IDs + quality so every video gets a unique name,
            # e.g.  pvv_-174844737_456240335_480p.mp4
            _pv = re.search(
                r'/videos/([^/]+)/([^/]+)/vid_(\w+)\.mp4', url, re.I
            )
            if _pv:
                vid_id, res_id, quality = _pv.group(1), _pv.group(2), _pv.group(3)
                return f'pvv_{vid_id}_{res_id}_{quality}.mp4'

            # Generic — strip only filesystem-unsafe chars. A whitelist on
            # \w would drop Unicode combining marks (Bengali vowel signs,
            # candrabindu, halant etc. are category M, not L).
            safe = re.sub(r'[<>:"/\\|?*\x00-\x1F]', '', filename)[:80].strip()
            blocked = {'stream', 'download', 'video', 'instagram',
                       'facebook', 'twitter', 'index', 'media'}
            if safe and safe.lower().split('.')[0] not in blocked:
                base, ext = os.path.splitext(safe)
                # Hosts like streamfile.net title every upload with the phone's
                # default name ("Watch VID 20261017"), so different videos came
                # out with the same filename. Tag such names with the page ID.
                if _GENERIC_MEDIA_NAME.match(base):
                    slug = _page_slug(ref) or _page_slug(url)
                    if slug:
                        base = f'{base} ({slug})'
                return f'{base}{ext or ".mp4"}'
            return f'video_{ts}.mp4'
        except Exception:
            ts = time.strftime('%Y-%m-%d_%H-%M-%S')
            return f'video_{ts}.mp4'

    def _start_download(self):
        folder = self.save_dir_edit.text().strip() or os.path.join(HOME, "Downloads", "Videos")
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            folder = os.path.join(HOME, "Downloads", "Videos")
            os.makedirs(folder, exist_ok=True)
            self.save_dir_edit.setText(folder)
        # Luluvdo / Lulustream: handled by a dedicated downloader (see
        # LuluHLSDownloadThread). yt-dlp/ffmpeg both 403 against this CDN.
        # Accept the page URL OR a raw lulu CDN m3u8 (reverse-mapped to the page
        # URL) — pasting the CDN m3u8 alone fails on its short-lived session token.
        if self._title_pending and not self._started and \
                self.filename_edit.text() == getattr(self, "_placeholder_name", None):
            # Download clicked before the track title arrived: wait a moment
            # (at most 10 s) so the file gets its real name.
            if not self._waiting_for_title:
                self._waiting_for_title = True
                self.download_btn.setEnabled(False)
                self._set_status("LOOKING UP TITLE\u2026", "retry")
                QTimer.singleShot(10000, self._title_wait_timeout)
            return
        self.download_btn.setEnabled(True)
        self._started = True
        _lulu_page = luluvdo_page_from_url(self._url)
        _audio = self._audio_mode()
        if _audio and _lulu_page:
            # The Lulu downloader muxes its own HLS; it has no audio-only path.
            self.log_box.append("MP3 isn't available for this site \u2014 saving the video.")
            self.format_combo.setCurrentIndex(0)
            _audio = False
        self.format_combo.setEnabled(False)
        user_name = self.filename_edit.text().strip()
        display_name = user_name or self._resolve_display_name(self._url, self._filename)
        base, ext = os.path.splitext(display_name)
        if _audio:
            if ext.lower() != ".mp3" and ext.lower() not in VIDEO_EXTS_FOR_NAME:
                base = display_name
            ext = ".mp3"
            display_name = f"{base}{ext}"
        elif not ext:
            ext = ".mp4"
            display_name = f"{base}{ext}"
        # If a file with this name already exists on disk it almost certainly
        # contains a *different* video (CDNs like pvvstream reuse generic names
        # such as vid_480p.mp4 for every video).  Increment (1), (2), … until
        # we find a free slot so we never silently overwrite existing content.
        # Also skip names another running stream download is writing to.
        # On resume keep the exact name — incrementing it would point yt-dlp at a
        # fresh outtmpl and discard the fragments it already downloaded. The
        # exception is a resume whose name is now taken: a failed download
        # never produced a finished file, so one at that path is a *different*
        # video, and yt-dlp would call it "already downloaded" and report a
        # false Finished. Restart under a free name instead.
        def _taken(name):
            p = os.path.join(folder, name)
            return os.path.exists(p) or p in _ACTIVE_STREAM_PATHS
        if not self._resume or _taken(display_name):
            if self._resume:
                self.log_box.append(
                    f"{display_name} now belongs to another download \u2014 "
                    "restarting under a new name.")
            _base, _ext = os.path.splitext(display_name)
            _counter = 1
            while _taken(display_name):
                display_name = f"{_base} ({_counter}){_ext}"
                _counter += 1
        display_name = fs_safe_name(display_name)
        base = os.path.splitext(display_name)[0]   # keep base in sync for outtmpl below
        # SoundCloud set / Bandcamp album: one folder, one file per track.
        _playlist = is_audio_playlist_url(self._url) and not _lulu_page
        if _playlist:
            display_name = base
        self.filename_edit.setText(display_name)
        http_hdrs = {'User-Agent': HEADERS['User-Agent']}
        # TikTok CDN requires Referer header to avoid 403
        if 'tiktok.com' in self._url:
            http_hdrs['Referer'] = 'https://www.tiktok.com/'
        if self._page_referer:
            http_hdrs['Referer'] = self._page_referer
        # media.redgifs.com 403s video fetches referred from other sites (e.g.
        # a reddit.com feed the embed was captured from) — always refer from
        # RedGifs itself.
        if re.match(r'https?://(?:[\w-]+\.)?redgifs\.com/', self._url, re.I):
            http_hdrs['Referer'] = 'https://www.redgifs.com/'
        # Lulustream/Luluvdo CDNs (e.g. *.tnmr.org) reject requests without
        # an Origin and Sec-Fetch-* set — match what Firefox sends.
        _is_lulu = bool(re.search(
            LULU_HOST_RE + r'|\btnmr\.org',
            self._url + ' ' + (self._page_referer or ''),
            re.I,
        )) or bool(lulu_page_match(self._url))
        if _is_lulu:
            http_hdrs.update({
                'User-Agent': ('Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:152.0) '
                               'Gecko/20100101 Firefox/152.0'),
                'Referer':         'https://luluvid.com/',
                'Origin':          'https://luluvid.com',
                'Accept':          '*/*',
                'Accept-Language': 'en-US,en;q=0.9',
                'Sec-Fetch-Dest':  'empty',
                'Sec-Fetch-Mode':  'cors',
                'Sec-Fetch-Site':  'cross-site',
            })
        self._dl_path = os.path.join(folder, display_name)
        _ACTIVE_STREAM_PATHS.add(self._dl_path)
        self.open_file_btn.setVisible(False)
        self.open_folder_btn.setVisible(False)
        self.download_btn.setVisible(False)
        self.stop_btn.setVisible(True)
        self.stop_btn.setEnabled(True)
        self.progress.mark_active()
        self._set_status("RESUMING" if self._resume else "DOWNLOADING", "active")
        self._start_elapsed()
        self.download_started.emit(self._url, display_name, folder)
        # Lulustream / Luluvdo page URL: dedicated downloader fetches the
        # whole HLS via Python requests and muxes locally.
        if _lulu_page:
            self._retried = True  # don't auto-retry through page-URL fallback
            print(f"[lulu] page={_lulu_page}  src_url={self._url}", flush=True)
            self.dl_thread = LuluHLSDownloadThread(_lulu_page, self._dl_path)
            self.dl_thread.progress.connect(self._on_progress)
            self.dl_thread.speed.connect(self._on_speed)
            self.dl_thread.size_info.connect(self._on_size)
            self.dl_thread.eta.connect(self._on_eta)
            # Mirror the dedicated downloader's log to stdout too (the in-app
            # log box is hidden), so running LDM from a terminal shows the
            # resolve/segment/403 play-by-play for diagnosis.
            self.dl_thread.log.connect(
                lambda msg: (self.log_box.append(msg), print(f"[lulu] {msg}", flush=True)))
            self.dl_thread.finished.connect(self._on_finished)
            self.dl_thread.start()
            return
        ydl_opts = {
            'format':              'bestvideo+bestaudio/best',
            'outtmpl':             os.path.join(folder, f"{base}.%(ext)s"),
            'paths':               {'temp': _stream_temp_dir(self._url)},
            # Continue partially-downloaded fragments from the temp dir on resume.
            'continuedl':          True,
            'merge_output_format': 'mp4',
            'quiet':               True,
            'no_warnings':         True,
            **cookie_opts(),
            'http_headers':        http_hdrs,
            # Survive transient packet drops (BD ISP-level SNI/DPI filtering on
            # adult/social CDNs occasionally kills mid-segment fetches).
            'retries':             10,
            'fragment_retries':    10,
            'socket_timeout':      30,
            # CDNs commonly ship a leaf cert without the intermediate chain
            # (e.g. masahub.cc serves a valid Sectigo cert but omits the
            # intermediate, breaking strict verification). Our requests path
            # already uses verify=False — match that here so yt-dlp doesn't
            # bail on the same servers we'd otherwise download from fine.
            'nocheckcertificate':  True,
        }
        if _playlist:
            ydl_opts['outtmpl'] = os.path.join(
                folder, base, "%(playlist_index)02d - %(title)s.%(ext)s")
        if _audio:
            # Audio only: take the best audio (or the whole file when the site
            # only has muxed streams) and let ffmpeg turn it into an MP3.
            ydl_opts['format'] = 'bestaudio/best'
            ydl_opts.pop('merge_output_format', None)
            ydl_opts['postprocessors'] = [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '320',
            }]
        self.dl_thread = YouTubeDownloadThread(self._url, ydl_opts)
        self.dl_thread.progress.connect(self._on_progress)
        self.dl_thread.speed.connect(self._on_speed)
        self.dl_thread.size_info.connect(self._on_size)
        self.dl_thread.eta.connect(self._on_eta)
        self.dl_thread.log.connect(lambda msg: self.log_box.append(msg))
        self.dl_thread.finished.connect(self._on_finished)
        self.dl_thread.start()
        self.log_box.append(
            "Resuming stream download \u2014 continuing existing fragments\u2026"
            if self._resume else "Starting stream download\u2026"
        )

    def _on_progress(self, pct):
        self.progress.set_pct(pct)
        self.download_progress.emit(
            self._url, pct, self._last_size, self._last_speed, self._last_eta,
        )

    def _on_speed(self, spd):
        self._last_speed = spd
        self.progress.set_speed_text(spd)

    def _on_size(self, sz):
        self._last_size = sz
        self.progress.set_size_text(sz)

    def _on_eta(self, eta):
        self._last_eta = eta
        self.progress.set_eta_text(eta if eta != "\u2014" else "")

    def closeEvent(self, event):
        """Handle window X button — cancel thread and save to history."""
        self._stop_elapsed()
        if self.dl_thread and self.dl_thread.isRunning() and not self._finished_reported:
            # Cooperative cancel — workers check self.running and exit on
            # their own. QThread.terminate() can deadlock the GIL when the
            # worker is mid-call inside a C extension.
            self.dl_thread.running = False
            try:
                self.dl_thread.blockSignals(True)
            except Exception:
                pass
            self.download_finished.emit(self._url, "Cancelled")
        event.accept()

    def _cancel(self):
        if not self.dl_thread or not self.dl_thread.isRunning():
            return
        # Cooperative cancel — the worker's own loop polls ``running``;
        # the UI finalizes in _on_finished("Cancelled") when run() exits.
        self.dl_thread.running = False
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("Cancelling\u2026")
        self.log_box.append("Cancelling download\u2026")
        self._set_status("CANCELLING", "retry")

    def _on_lulu_probed(self, is_lulu, orig_msg):
        if not is_lulu:
            self._on_finished(orig_msg)        # normal error path (probe won't rerun)
            return
        learn_lulu_host(self._url)
        print(f"[lulu] learned mirror host from {self._url}", flush=True)
        self.log_box.append("Lulustream player found \u2014 retrying with the Lulu downloader\u2026")
        self._set_status("RETRYING\u2026", "retry")
        self.progress.mark_idle()
        self.stop_btn.setEnabled(True)
        self._start_download()

    def _friendly_error(self, msg):
        """Translate raw yt-dlp error strings into clean user-facing messages."""
        m = msg.lower()
        # Unusual extension safety block (e.g. .php) — offer force download
        if "unusual" in m and "extension" in m and "skipped" in m:
            return (
                "yt-dlp skipped this URL because the file extension looks unusual "
                "(e.g. .php instead of .mp4).\n\n"
                "Click \"Force Download\" to ignore the extension check and "
                "download anyway."
            ), "__force_ext__"
        # Facebook feed URL (bare facebook.com) -- needs manual paste
        if "unsupported url" in m and self._url and (
            'facebook.com' in self._url or 'fb.watch' in self._url
        ):
            is_reel = '/reel/' in self._url
            if is_reel:
                return (
                    "Facebook Reels — cannot download automatically on first entry.\n\n"
                    "On the reel, click Share \u2192 Copy link\n"
                    "(or \u22ef (3 dots) \u2192 Copy link),\n"
                    "then paste the link in the box below and click Start Download."
                ), "Paste the reel link below to download"
            return (
                "Facebook feed video — cannot download automatically.\n\n"
                "On the video, click \u22ef (3 dots) \u2192 Copy link,\n"
                "then paste the link in the box below and click Start Download."
            ), "Paste the video link below to download"
        # Outdated yt-dlp on a major host — extractor returns "no formats" when
        # YouTube/Facebook change their delivery flow. Press-Play won't fix this.
        if (
            "no video formats" in m
            or "requested format is not available" in m
        ) and self._url and any(
            h in self._url for h in ('youtube.com', 'youtu.be', 'facebook.com', 'fb.watch')
        ):
            return (
                "yt-dlp is out of date and can no longer read this site.\n\n"
                "Click \"Update yt-dlp\" below to update the copy LDM uses, "
                "then try the download again."
            ), "__update_ytdlp__"
        # Play-first errors — yt-dlp couldn't extract because stream not loaded yet
        if "unsupported url" in m or "no video formats" in m or "no suitable" in m:
            return (
                "Could not download automatically.\n\n"
                "Press Play on the video first, then click Capture again —\n"
                "this lets LDM grab the stream directly from the player."
            ), "Press Play first, then Capture again"
        # Auth / access errors
        if "403" in msg or "forbidden" in m:
            return (
                "Access denied (403).\n\n"
                "Press Play on the video first, then click Capture again —\n"
                "a fresh stream URL will be used instead."
            ), "Access denied — press Play first, then Capture"
        if "401" in msg or "unauthorized" in m:
            return "Not authorised to download this video.", "Not authorised (401)"
        if "404" in msg or "not found" in m:
            return "Video not found or the link has expired.", "Video not found (404)"
        if "429" in msg or "too many" in m:
            return "Too many requests — wait a moment and try again.", "Rate limited (429)"
        # Network errors
        if "ssl" in m:
            return "SSL error — could not establish a secure connection.", "SSL error"
        if "connection" in m or "network" in m:
            return "Connection error — check your internet and try again.", "Connection error"
        if "timeout" in m:
            return "Connection timed out — try again.", "Timeout"
        # Generic fallback — show a shortened version, never the full raw dump
        short = msg.replace("ERROR:", "").strip()
        short = short.split("\n")[0][:120]
        return short, short

    def _open_downloaded_file(self):
        path = getattr(self, '_dl_path', '')
        if path and os.path.exists(path):
            open_path(path)
        elif path:
            open_and_select(path)
        self.close()

    def _open_downloaded_folder(self):
        path = getattr(self, '_dl_path', '')
        if path:
            open_and_select(path)
        self.close()

    def _on_finished(self, msg):
        _ACTIVE_STREAM_PATHS.discard(self._dl_path)
        self.stop_btn.setEnabled(False)
        # Cancellation arrives here as either "Cancelled" (curl path) or
        # "Error: Cancelled" (yt-dlp hook path). Treat both the same.
        if msg == "Cancelled" or msg.startswith("Error: Cancelled"):
            self._stop_elapsed()
            self.log_box.append("Download cancelled.")
            self.progress.mark_error("Cancelled")
            self._set_status("CANCELLED", "error")
            self.stop_btn.setVisible(False)
            self.stop_btn.setEnabled(True)
            self.stop_btn.setText("Stop")
            self.download_btn.setVisible(True)
            self.format_combo.setEnabled(True)
            self._finished_reported = True
            self.download_finished.emit(self._url, "Cancelled")
            return
        if msg == "Finished":
            self._stop_elapsed()
            self.progress.mark_complete()
            self._set_status("DONE", "done")
            self.log_box.append("Download complete!")
            self.stop_btn.setVisible(False)
            self.force_dl_btn.setVisible(False)
            self.update_ytdlp_btn.setVisible(False)
            self.open_file_btn.setVisible(True)
            self.open_folder_btn.setVisible(True)
            # If force-downloaded via DownloadThread, the thread may have resolved
            # a better filename from Content-Disposition — sync _dl_path and label.
            if self._force_retry and self.dl_thread and hasattr(self.dl_thread, 'filename'):
                resolved = self.dl_thread.filename
                folder   = choose_folder(resolved)
                self._dl_path = os.path.join(folder, resolved)
                self.filename_edit.setText(resolved)
                self.download_name_updated.emit(self._url, resolved, self._dl_path)
            try:
                if _strip_png_disguised_segments(self._dl_path):
                    self.log_box.append("Stripped PNG-disguised HLS segments and remuxed.")
            except Exception as _e:
                self.log_box.append(f"PNG-strip post-process failed: {_e}")
            self._finished_reported = True
            self.download_finished.emit(self._url, msg)
            return
        # yt-dlp has no extractor for a Lulu mirror it has never seen (e.g.
        # lplaygo.com): check the page once, and if it is the Lulu player,
        # remember the host and rerun through LuluHLSDownloadThread.
        if ("unsupported url" in msg.lower() and not self._lulu_probe_done
                and not luluvdo_page_from_url(self._url)):
            self._lulu_probe_done = True
            self._set_status("CHECKING PLAYER\u2026", "retry")
            self.log_box.append("yt-dlp does not know this site \u2014 checking for a Lulustream player\u2026")
            _u = self._url
            def _probe(sig=self._lulu_probed):
                try:
                    ok = probe_lulu_page(_u)
                except Exception:
                    ok = False
                try:
                    sig.emit(ok, msg)
                except RuntimeError:
                    pass   # dialog closed meanwhile
            threading.Thread(target=_probe, daemon=True).start()
            return
        # Auto-retry with page URL on 403 — needed when direct m3u8 requires
        # page-level cookie context (intercepted stream URL has expired).
        _is_403    = "403" in msg or "Forbidden" in msg.lower()
        # A bare site root (e.g. https://www.reddit.com/ when capturing from a
        # feed) names no video — retrying with it only swaps the real error for
        # a misleading one about the home page.
        _ref_path = urlparse(self._page_referer or "").path
        _can_retry = (
            not self._retried and _is_403
            and self._page_referer and self._page_referer != self._url
            and _ref_path not in ("", "/")
        )
        if _can_retry:
            self._retried = True
            self.log_box.append("Stream URL expired (403) \u2014 retrying with page URL\u2026")
            self._set_status("RETRYING\u2026", "retry")
            self._url = self._page_referer
            self.url_edit.setText(self._url)
            self.url_edit.setCursorPosition(0)
            self.progress.mark_idle()
            self.stop_btn.setEnabled(True)
            self._start_download()
            return
        # Show clean error message
        self._stop_elapsed()
        log_msg, label_msg = self._friendly_error(msg)
        self.log_box.append(log_msg)
        # Unusual extension — offer force download button
        if label_msg == "__force_ext__" and not self._force_retry:
            self.progress.mark_error("Unusual extension")
            self._set_status("UNUSUAL EXTENSION", "error")
            self.force_dl_btn.setVisible(True)
            self.stop_btn.setVisible(False)
            self.download_btn.setVisible(False)
            self._bg_needs_attention()
        # Stale yt-dlp on YouTube/Facebook — offer in-app update button
        elif label_msg == "__update_ytdlp__":
            self.progress.mark_error("yt-dlp out of date")
            self._set_status("YT-DLP OUT OF DATE", "error")
            self.update_ytdlp_btn.setVisible(True)
            self.stop_btn.setVisible(False)
            self.download_btn.setVisible(True)
            self._bg_needs_attention()
        # Facebook paste hint -- show input row so user can paste link
        elif 'Paste the video link' in label_msg or 'Paste the reel link' in label_msg:
            self.progress.mark_error(label_msg)
            self._set_status("PASTE LINK BELOW", "retry")
            if 'reel link' in label_msg:
                self.paste_hint.setText(
                    "Share \u2192 Copy link (or \u22ef \u2192 Copy link) on the reel \u2192 paste below:"
                )
            else:
                self.paste_hint.setText(
                    "\u22ef (3 dots) on video \u2192 Copy link \u2192 paste below:"
                )
            self.paste_row.setVisible(True)
            self.paste_input.setFocus()
            self.stop_btn.setVisible(False)
            self.download_btn.setVisible(False)
            self._bg_needs_attention()
        else:
            self.progress.mark_error(label_msg)
            self._set_status("ERROR", "error")
            self.stop_btn.setVisible(False)
            self.download_btn.setVisible(True)
            self.download_finished.emit(self._url, msg)


class _ThumbnailFetchThread(QThread):
    """Tiny worker that downloads a video thumbnail and emits the bytes.

    yt-dlp gives us the canonical thumbnail URL in info_dict; loading it here
    keeps the main UI thread responsive even on slow links."""
    loaded = pyqtSignal(bytes)
    failed = pyqtSignal()

    def __init__(self, url):
        super().__init__()
        self._url = url

    def run(self):
        try:
            r = requests.get(self._url, timeout=8, verify=False)
            if r.status_code == 200 and r.content:
                self.loaded.emit(r.content)
                return
        except Exception:
            pass
        self.failed.emit()


class _YtDlpUpdateThread(QThread):
    """Upgrades yt-dlp in the same Python environment LDM runs in.

    Packaged installs (.deb/.rpm/Flatpak) bundle yt-dlp inside their own venv,
    so a system-wide ``pip install -U`` never reaches the copy LDM imports.
    Using ``sys.executable -m pip`` always targets the right environment."""
    log  = pyqtSignal(str)
    done = pyqtSignal(bool)

    def run(self):
        if _FROZEN:
            self._update_frozen()
            return
        cmd = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"]
        # System Python (PEP 668) refuses without this flag; venvs don't need it.
        in_venv = sys.base_prefix != sys.prefix or hasattr(sys, "real_prefix")
        if not in_venv:
            cmd.append("--break-system-packages")
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=300
            )
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            for line in out.splitlines()[-6:]:
                self.log.emit(line)
            self.done.emit(proc.returncode == 0)
        except Exception as e:
            self.log.emit(f"Update failed: {e}")
            self.done.emit(False)

    def _update_frozen(self):
        try:
            self.done.emit(_ytdlp_update_frozen(self.log.emit))
        except Exception as e:
            self.log.emit(f"Update failed: {e}")
            self.done.emit(False)


def _pypi_wheel(name, version=None):
    """(version, url, sha256) of a package's pure-Python wheel on PyPI."""
    path = f"{name}/{version}" if version else name
    r = requests.get(f"https://pypi.org/pypi/{path}/json", timeout=30)
    r.raise_for_status()
    meta = r.json()
    wheel = next(u for u in meta["urls"]
                 if u["packagetype"] == "bdist_wheel" and u["filename"].endswith("-py3-none-any.whl"))
    return meta["info"]["version"], wheel["url"], wheel["digests"]["sha256"], meta["info"]


def _fetch_wheel(url, sha256, dest):
    r = requests.get(url, timeout=180)
    r.raise_for_status()
    data = r.content
    if hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError("download was corrupted (checksum mismatch)")
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    return tmp


def _ytdlp_update_frozen(log):
    """Packaged build (no pip): fetch the newest yt-dlp wheel — plus the
    yt-dlp-ejs version it pins (YouTube's challenge solver) — from PyPI into
    _YTDLP_OVERRIDE / _EJS_OVERRIDE, which the next launch imports ahead of the
    bundled copies. Returns True when up to date or updated."""
    ver, url, sha, info = _pypi_wheel("yt-dlp")
    if getattr(yt_dlp.version, "__version__", "") == ver:
        log(f"yt-dlp {ver} is already the newest version.")
        return True
    pending = _pending_ytdlp_version()
    if pending == ver:
        log(f"yt-dlp {ver} is already downloaded — quit and reopen LDM to use it.")
        return True
    log(f"Downloading yt-dlp {ver}…")
    os.makedirs(os.path.dirname(_YTDLP_OVERRIDE), exist_ok=True)
    parts = [(_fetch_wheel(url, sha, _YTDLP_OVERRIDE), _YTDLP_OVERRIDE)]
    ejs_pin = None
    for req in info.get("requires_dist") or []:
        m = re.match(r'yt-dlp-ejs\s*==\s*([\w.]+)', req)
        if m:
            ejs_pin = m.group(1)
            break
    if ejs_pin:
        try:
            import yt_dlp_ejs
            have = getattr(yt_dlp_ejs, "version", None) or getattr(
                getattr(yt_dlp_ejs, "_version", None), "version", None)
        except Exception:
            have = None
        if have != ejs_pin:
            log(f"Downloading yt-dlp-ejs {ejs_pin} (YouTube challenge solver)…")
            e_ver, e_url, e_sha, _ = _pypi_wheel("yt-dlp-ejs", ejs_pin)
            parts.append((_fetch_wheel(e_url, e_sha, _EJS_OVERRIDE), _EJS_OVERRIDE))
    for tmp, dest in parts:
        os.replace(tmp, dest)
    log(f"Installed yt-dlp {ver}. Quit and reopen LDM to use it.")
    return True


def _pending_ytdlp_version():
    """Version of a downloaded-but-not-yet-loaded yt-dlp wheel, or None."""
    try:
        import zipfile
        with zipfile.ZipFile(_YTDLP_OVERRIDE) as z:
            m = re.search(r"__version__\s*=\s*'([^']+)'", z.read("yt_dlp/version.py").decode())
            return m.group(1) if m else None
    except Exception:
        return None


_YTDLP_CHECK_STAMP = os.path.join(os.path.dirname(_YTDLP_OVERRIDE), "yt-dlp-check.stamp")


def ytdlp_background_update(notify=None):
    """Packaged builds: once a day, quietly fetch a newer yt-dlp (YouTube breaks
    old versions every few weeks). Runs on a daemon thread; nothing happens on
    the Linux script install, which updates through pip."""
    if not _FROZEN:
        return
    try:
        if time.time() - os.path.getmtime(_YTDLP_CHECK_STAMP) < 20 * 3600:
            return
    except OSError:
        pass

    def _run():
        time.sleep(15)                      # let start-up finish first
        before = _pending_ytdlp_version()
        try:
            ok = _ytdlp_update_frozen(lambda m: log_line(f"[yt-dlp update] {m}"))
        except Exception as e:
            log_line(f"[yt-dlp update] check failed: {type(e).__name__}: {e}")
            return
        try:
            os.makedirs(os.path.dirname(_YTDLP_CHECK_STAMP), exist_ok=True)
            open(_YTDLP_CHECK_STAMP, "w").close()
        except OSError:
            pass
        after = _pending_ytdlp_version()
        if ok and after and after != before and notify:
            try:
                notify(after)
            except Exception:
                pass
    threading.Thread(target=_run, daemon=True, name="ytdlp-update").start()


class _ClickableFrame(QFrame):
    """QFrame variant that emits ``clicked`` on left mouse release.
    Used for the format/quality picker cards in the YouTube dialog."""
    clicked = pyqtSignal()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and getattr(self, "_pressed", False):
            self._pressed = False
            if self.rect().contains(e.pos()):
                self.clicked.emit()
        super().mouseReleaseEvent(e)


class _RadioGlyph(QWidget):
    """16x16 radio button glyph. Unchecked: ring outline. Checked: ring +
    inner dot, both in the accent colour."""

    def __init__(self, parent=None, accent="#dc2626", border="#cbd5e1"):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self._checked = False
        self._accent = QColor(accent)
        self._border = QColor(border)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def set_checked(self, checked: bool):
        self._checked = checked
        self.update()

    def set_colors(self, accent: str, border: str):
        self._accent = QColor(accent)
        self._border = QColor(border)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        ring = self._accent if self._checked else self._border
        pen = QPen(ring)
        pen.setWidthF(1.6)
        p.setPen(pen)
        p.drawEllipse(1, 1, 14, 14)
        if self._checked:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._accent)
            p.drawEllipse(5, 5, 6, 6)
        p.end()


class YouTubeDialog(DownloaderDialogBase):
    download_started     = pyqtSignal(str, str, str)
    download_progress    = pyqtSignal(str, int, str, str, str)
    download_finished    = pyqtSignal(str, str)
    yt_settings_captured = pyqtSignal(str, dict)  # url, {mode, quality, audio_fmt, ...}

    # (id, sub-label, est-size placeholder, yt-dlp height filter)
    QUALITIES = [
        ('2160p',   '4K \u00b7 VP9',    '~1.8 GB', 2160),
        ('1440p',   'QHD \u00b7 VP9',   '~920 MB', 1440),
        ('1080p60', 'FHD \u00b7 h264',  '~480 MB', 1080),
        ('720p',    'HD \u00b7 h264',   '~210 MB', 720),
        ('480p',    'SD \u00b7 h264',   '~92 MB',  480),
        ('360p',    'mobile',           '~54 MB',  360),
    ]

    # (id, title, sub-label, codec, kbps — None for m4a "original")
    AUDIO_CHOICES = [
        ('mp3_320', 'MP3 320',  'high quality',    'mp3', 320),
        ('mp3_256', 'MP3 256',  'standard',        'mp3', 256),
        ('mp3_128', 'MP3 128',  'smaller file',    'mp3', 128),
        ('m4a',     'M4A',      'AAC \u00b7 original', 'm4a', None),
    ]

    def __init__(self, parent=None, prefill_url="", dark=True, skip_fetch=False):
        super().__init__(parent, dark=dark, window_title="LDM YouTube Downloader")
        self.video_title  = ""
        self.fetch_thread = None
        self.thumb_thread = None
        self.dl_thread    = None
        self._last_size   = ""
        self._last_speed  = ""
        self._last_eta    = ""
        self._current_url = ""
        self._dl_folder   = ""
        self._dl_base     = ""
        self._mode        = "video"     # "video" | "audio"
        self._quality_id  = "1080p60"
        self._audio_id    = "mp3_320"
        self._info        = None        # populated by FetchFormatsThread
        self._format_cards  = {}
        self._quality_cards = {}
        self._audio_cards   = {}

        self.resize(720 + 48, 760 + 48)
        self.setMinimumSize(640 + 48, 700 + 48)

        self._build_body()
        self._wire_footer()
        # YouTube Music links almost always mean "give me the song".
        self._select_format("audio" if "music.youtube.com" in (prefill_url or "").lower()
                            else "video")
        self._select_quality("1080p60")
        self._select_audio("mp3_320")
        self._refresh_summary()

        if prefill_url:
            self.url_input.setText(prefill_url)
            if not skip_fetch:
                self.fetch_formats()

    # ── Layout ────────────────────────────────────────────────────────────────
    def _build_body(self):
        t = self.theme
        icon_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "toolbar_icons", "youtube.svg",
        )
        hero = _make_hero_band(
            self.body, self.dark, icon_path,
            title="YouTube Downloader",
            accent_color="#dc2626",
            accent_soft=("rgba(239,68,68,0.16)" if self.dark else "rgba(239,68,68,0.08)"),
        )
        self.body_layout.addWidget(hero)

        content = QWidget()
        content.setStyleSheet(f"background: {t['surface']};")
        cl = QVBoxLayout(content)
        cl.setContentsMargins(22, 16, 22, 16)
        cl.setSpacing(12)

        # URL row
        cl.addLayout(self._field_label("Video URL"))
        url_row = QHBoxLayout(); url_row.setSpacing(8)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Paste YouTube URL here\u2026")
        self.url_input.setStyleSheet(_dialog_input_qss(t))
        self.url_input.returnPressed.connect(self._on_paste_or_fetch)
        url_row.addWidget(self.url_input, 1)
        self.fetch_btn = QPushButton("Paste")
        self.fetch_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fetch_btn.clicked.connect(self._on_paste_or_fetch)
        url_row.addWidget(self.fetch_btn)
        cl.addLayout(url_row)

        # Fetched video card (skeleton until fetch_formats completes)
        cl.addWidget(self._build_video_card())

        # Format picker (Video + audio | Audio only)
        cl.addLayout(self._field_label("Format"))
        fmt_row = QHBoxLayout(); fmt_row.setSpacing(8)
        for fid, label, sub in (
            ("video", "Video + audio", "mp4 \u00b7 combined"),
            ("audio", "Audio only",    "MP3 / M4A"),
        ):
            card = self._make_format_card(fid, label, sub)
            self._format_cards[fid] = card
            fmt_row.addWidget(card, 1)
        cl.addLayout(fmt_row)

        # Quality grid — only shown when format = video
        self.quality_label_layout = self._field_label("Quality")
        cl.addLayout(self.quality_label_layout)
        self.quality_grid = QWidget()
        qg = QHBoxLayout(self.quality_grid)
        qg.setContentsMargins(0, 0, 0, 0); qg.setSpacing(6)
        for qid, sub, size, _h in self.QUALITIES:
            card = self._make_quality_card(qid, sub, size)
            self._quality_cards[qid] = card
            qg.addWidget(card, 1)
        cl.addWidget(self.quality_grid)

        # Audio grid — only shown when format = audio
        self.audio_grid = QWidget()
        ag = QHBoxLayout(self.audio_grid)
        ag.setContentsMargins(0, 0, 0, 0); ag.setSpacing(6)
        for aid, title_, sub, _codec, _kbps in self.AUDIO_CHOICES:
            card = self._make_audio_card(aid, title_, sub)
            self._audio_cards[aid] = card
            ag.addWidget(card, 1)
        cl.addWidget(self.audio_grid)
        self.audio_grid.setVisible(False)

        # Extras row — checkboxes
        extras = QHBoxLayout(); extras.setSpacing(22)
        tick_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "check_tick.svg",
        ).replace("\\", "/")
        chk_qss = (
            f"QCheckBox {{ font-family: {PLEX_SANS}; font-size: 13px; "
            f"color: {t['text']}; spacing: 8px; background: transparent; }}"
            f" QCheckBox::indicator {{ width: 17px; height: 17px; "
            f"border-radius: 5px; border: 1.5px solid {t['border']}; "
            f"background: {t['input_bg']}; }}"
            f" QCheckBox::indicator:checked {{ "
            f"background: #dc2626; border: 1.5px solid #dc2626; "
            f"image: url({tick_path}); }}"
        )
        self.subs_chk = QCheckBox("Embed subtitles")
        self.subs_chk.setStyleSheet(chk_qss)
        self.subs_chk.setChecked(False)
        self.thumb_chk = QCheckBox("Embed thumbnail")
        self.thumb_chk.setStyleSheet(chk_qss)
        self.thumb_chk.setChecked(True)
        extras.addWidget(self.subs_chk)
        extras.addWidget(self.thumb_chk)
        extras.addStretch()
        cl.addLayout(extras)

        # Hidden log buffer — preserves legacy log_box.append calls.
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.hide()

        self.progress = ProgressSection(content, dark=self.dark)
        self.progress.mark_idle()
        cl.addWidget(self.progress)

        # Back-compat aliases (older code paths reference these directly).
        self.progress_bar = self.progress.bar
        self.info_label   = self.progress.label_lbl

        self.body_layout.addWidget(content, 1)

    def _wire_footer(self):
        t = self.theme

        # Summary string — "Will download ~480 MB to ~/Downloads/Videos/"
        self.summary_lbl = QLabel("")
        self.summary_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 12px; color: {t['muted']}; "
            f"background: transparent;"
        )
        self.summary_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.footer_layout.addWidget(self.summary_lbl, 1)

        self.open_file_btn = QPushButton("Open File")
        self.open_file_btn.setStyleSheet(_dialog_btn_qss(t, "primaryBlue"))
        self.open_file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_file_btn.clicked.connect(self._open_downloaded_file)
        self.open_file_btn.setVisible(False)
        self.footer_layout.addWidget(self.open_file_btn)

        self.open_folder_btn = QPushButton("Open Folder")
        self.open_folder_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.open_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_btn.clicked.connect(self._open_downloaded_folder)
        self.open_folder_btn.setVisible(False)
        self.footer_layout.addWidget(self.open_folder_btn)

        # Update yt-dlp — shown when a stale bundled yt-dlp can no longer read
        # YouTube. Updates the env LDM imports from (the bundled venv).
        self.update_ytdlp_btn = QPushButton("Update yt-dlp")
        self.update_ytdlp_btn.setStyleSheet(_dialog_btn_qss(t, "primaryViolet"))
        self.update_ytdlp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_ytdlp_btn.clicked.connect(self._start_ytdlp_update)
        self.update_ytdlp_btn.setVisible(False)
        self.footer_layout.addWidget(self.update_ytdlp_btn)

        self.cancel_dl_btn = QPushButton("Stop")
        self.cancel_dl_btn.setStyleSheet(_dialog_btn_qss(t, "destructive"))
        self.cancel_dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_dl_btn.clicked.connect(self.cancel_download)
        self.cancel_dl_btn.setVisible(False)
        self.footer_layout.addWidget(self.cancel_dl_btn)

        self.close_btn = QPushButton("Cancel")
        self.close_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close)
        self.footer_layout.addWidget(self.close_btn)

        self.download_btn = QPushButton("Download")
        self.download_btn.setStyleSheet(_dialog_btn_qss(t, "primaryRed"))
        self.download_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_btn.clicked.connect(self.start_download)
        self.download_btn.setDefault(True)
        self.footer_layout.addWidget(self.download_btn)

    def _field_label(self, text):
        t = self.theme
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(0)
        lbl = QLabel(text.upper())
        lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 11px; font-weight: 700; "
            f"letter-spacing: 0.8px; color: {t['muted']}; background: transparent;"
        )
        layout.addWidget(lbl); layout.addStretch()
        return layout

    def _build_video_card(self):
        t = self.theme
        card = QFrame()
        card.setObjectName("ytVideoCard")
        card.setStyleSheet(
            f"QFrame#ytVideoCard {{ background: {t['card']}; "
            f"border: 1px solid {t['border']}; border-radius: 12px; }}"
        )
        h = QHBoxLayout(card)
        h.setContentsMargins(12, 12, 12, 12); h.setSpacing(14)

        # Thumbnail tile (gradient placeholder until a real thumb loads)
        self.thumb_lbl = QLabel()
        self.thumb_lbl.setFixedSize(132, 74)
        self.thumb_lbl.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 #4338ca, stop:0.6 #ec4899, stop:1 #f59e0b); "
            "border-radius: 8px;"
        )
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setText("\u25B6")
        self.thumb_lbl.setStyleSheet(self.thumb_lbl.styleSheet() + (
            f" color: rgba(255,255,255,0.85); font-size: 22px;"
        ))
        h.addWidget(self.thumb_lbl)

        info_col = QVBoxLayout(); info_col.setSpacing(4)
        self.video_title_lbl = QLabel("Paste a YouTube URL above to fetch video info\u2026")
        self.video_title_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 14px; font-weight: 700; "
            f"color: {t['text']}; background: transparent;"
        )
        self.video_title_lbl.setWordWrap(False)
        info_col.addWidget(self.video_title_lbl)

        self.video_meta_lbl = QLabel("")
        self.video_meta_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 11.5px; color: {t['muted']}; "
            f"background: transparent;"
        )
        info_col.addWidget(self.video_meta_lbl)

        self.tag_row = QHBoxLayout()
        self.tag_row.setContentsMargins(0, 4, 0, 0); self.tag_row.setSpacing(6)
        self.tag_row.addStretch()
        tag_wrap = QWidget()
        tag_wrap.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        tag_wrap.setStyleSheet("background: transparent;")
        tag_wrap.setLayout(self.tag_row)
        info_col.addWidget(tag_wrap)

        h.addLayout(info_col, 1)

        # Back-compat: external code reads title_label.text() in some paths.
        self.title_label = self.video_title_lbl
        return card

    def _set_tags(self, tags):
        t = self.theme
        # Clear out any existing tag chips, then re-add.
        while self.tag_row.count() > 0:
            item = self.tag_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for tag in tags:
            chip = QLabel(tag)
            chip.setStyleSheet(
                f"font-family: {PLEX_SANS}; font-size: 10px; font-weight: 600; "
                f"padding: 3px 7px; border-radius: 999px; "
                f"background: rgba(148,163,184,0.18); color: {t['muted']};"
            )
            self.tag_row.addWidget(chip)
        self.tag_row.addStretch()

    def _make_format_card(self, fid, label, sub):
        t = self.theme
        card = _ClickableFrame()
        card.setObjectName(f"ytFmt_{fid}")
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        h = QHBoxLayout(card)
        h.setContentsMargins(12, 10, 12, 10); h.setSpacing(10)

        radio = _RadioGlyph(accent="#dc2626", border=t['border'])
        card._radio = radio  # keep handle for selection refresh
        h.addWidget(radio, 0, Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout(); text_col.setSpacing(1)
        title = QLabel(label)
        title.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 13.5px; font-weight: 700; "
            f"color: {t['text']}; background: transparent;"
        )
        text_col.addWidget(title)
        sub_lbl = QLabel(sub)
        sub_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 11px; color: {t['muted']}; "
            f"background: transparent;"
        )
        text_col.addWidget(sub_lbl)
        h.addLayout(text_col, 1)

        card.clicked.connect(lambda fid=fid: self._select_format(fid))
        return card

    def _make_quality_card(self, qid, sub, size):
        t = self.theme
        card = _ClickableFrame()
        card.setObjectName(f"ytQ_{qid}")
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(card)
        v.setContentsMargins(8, 8, 8, 8); v.setSpacing(2)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title = QLabel(qid); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setObjectName(f"ytQTitle_{qid}")
        v.addWidget(title)
        sub_lbl = QLabel(sub); sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 9.5px; color: {t['muted']}; "
            f"background: transparent;"
        )
        v.addWidget(sub_lbl)
        size_lbl = QLabel(size); size_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size_lbl.setStyleSheet(
            f"font-family: {PLEX_MONO}; font-size: 10px; font-weight: 700; "
            f"color: {t['subtle']}; background: transparent;"
        )
        v.addWidget(size_lbl)

        card._title_lbl = title
        card._sub_lbl   = sub_lbl
        card._size_lbl  = size_lbl
        card.clicked.connect(lambda qid=qid: self._select_quality(qid))
        return card

    def _make_audio_card(self, aid, title_text, sub_text):
        t = self.theme
        card = _ClickableFrame()
        card.setObjectName(f"ytA_{aid}")
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(card)
        v.setContentsMargins(8, 8, 8, 8); v.setSpacing(2)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title = QLabel(title_text); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setObjectName(f"ytATitle_{aid}")
        v.addWidget(title)
        sub_lbl = QLabel(sub_text); sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 9.5px; color: {t['muted']}; "
            f"background: transparent;"
        )
        v.addWidget(sub_lbl)
        size_lbl = QLabel(""); size_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size_lbl.setStyleSheet(
            f"font-family: {PLEX_MONO}; font-size: 10px; font-weight: 700; "
            f"color: {t['subtle']}; background: transparent;"
        )
        v.addWidget(size_lbl)

        card._title_lbl = title
        card._sub_lbl   = sub_lbl
        card._size_lbl  = size_lbl
        card.clicked.connect(lambda aid=aid: self._select_audio(aid))
        return card

    @staticmethod
    def _humanize_size(n):
        if not n or n < 0:
            return ""
        if n >= 1024**3:
            return f"~{n / 1024**3:.1f} GB"
        if n >= 1024**2:
            return f"~{int(round(n / 1024**2))} MB"
        if n >= 1024:
            return f"~{int(round(n / 1024))} KB"
        return f"~{n} B"

    # ── Selection helpers ─────────────────────────────────────────────────────
    def _select_format(self, fid):
        self._mode = fid
        t = self.theme
        for cid, card in self._format_cards.items():
            active = (cid == fid)
            bg = (
                ("rgba(220,38,38,0.16)" if self.dark else "rgba(220,38,38,0.08)")
                if active else t['input_bg']
            )
            border = "#dc2626" if active else t['border']
            card.setStyleSheet(
                f"QFrame#{card.objectName()} {{ background: {bg}; "
                f"border: 1.5px solid {border}; border-radius: 10px; }}"
            )
            card._radio.set_checked(active)
        # Swap which grid is shown — quality (video) vs audio choices
        audio_mode = (fid == "audio")
        self.quality_grid.setVisible(not audio_mode)
        self.audio_grid.setVisible(audio_mode)
        # The "QUALITY" caption is shared by both grids
        for i in range(self.quality_label_layout.count()):
            w = self.quality_label_layout.itemAt(i).widget()
            if w is not None:
                w.setVisible(True)
        self._refresh_summary()

    def _select_quality(self, qid):
        self._quality_id = qid
        t = self.theme
        for cid, card in self._quality_cards.items():
            active = (cid == qid)
            bg = (
                ("rgba(220,38,38,0.16)" if self.dark else "rgba(220,38,38,0.08)")
                if active else t['input_bg']
            )
            border = "#dc2626" if active else t['border']
            card.setStyleSheet(
                f"QFrame#{card.objectName()} {{ background: {bg}; "
                f"border: 1.5px solid {border}; border-radius: 9px; }}"
            )
            card._title_lbl.setStyleSheet(
                f"font-family: {PLEX_SANS}; font-size: 12.5px; font-weight: 800; "
                f"color: {'#dc2626' if active else t['text']}; "
                f"background: transparent;"
            )
        self._refresh_summary()

    def _select_audio(self, aid):
        self._audio_id = aid
        t = self.theme
        for cid, card in self._audio_cards.items():
            active = (cid == aid)
            bg = (
                ("rgba(220,38,38,0.16)" if self.dark else "rgba(220,38,38,0.08)")
                if active else t['input_bg']
            )
            border = "#dc2626" if active else t['border']
            card.setStyleSheet(
                f"QFrame#{card.objectName()} {{ background: {bg}; "
                f"border: 1.5px solid {border}; border-radius: 9px; }}"
            )
            card._title_lbl.setStyleSheet(
                f"font-family: {PLEX_SANS}; font-size: 12.5px; font-weight: 800; "
                f"color: {'#dc2626' if active else t['text']}; "
                f"background: transparent;"
            )
        self._refresh_summary()

    def _audio_choice(self):
        for aid, _t, _s, codec, kbps in self.AUDIO_CHOICES:
            if aid == self._audio_id:
                return codec, kbps
        return 'mp3', 320

    def _estimate_audio_bytes(self):
        codec, kbps = self._audio_choice()
        duration = getattr(self, '_duration', 0) or 0
        if codec == 'm4a':
            # Native AAC stream — use yt-dlp's reported audio_bytes if available
            return getattr(self, '_audio_bytes', 0) or (
                int(duration * 128 * 1000 / 8) if duration else 0
            )
        if duration and kbps:
            return int(duration * kbps * 1000 / 8)
        return 0

    def _card_bytes(self, h):
        """Expected size for the quality card capped at ``h``: yt-dlp's real
        pick when known, else the older closest-height estimate."""
        pick = (getattr(self, '_picks', {}) or {}).get(h)
        if pick and pick.get('bytes'):
            return pick['bytes']
        size_by_h = getattr(self, '_size_by_height', {}) or {}
        matching = [hh for hh in size_by_h if hh >= h]
        return size_by_h[min(matching)] if matching else None

    def _selected_height(self):
        for qid, _sub, _size, h in self.QUALITIES:
            if qid == self._quality_id:
                return h
        return 1080

    def _refresh_summary(self):
        t = self.theme
        audio_bytes = getattr(self, '_audio_bytes', 0) or 0
        duration = getattr(self, '_duration', 0) or 0

        if self._mode == "audio":
            folder = "~/Downloads/Music/"
            est = self._estimate_audio_bytes()
            size = self._humanize_size(est) if est else "~5\u201310 MB"
        else:
            folder = "~/Downloads/Videos/"
            # Find target height for the selected quality card
            est = self._card_bytes(self._selected_height())
            size = self._humanize_size(est) if est else "\u2014"
        self.summary_lbl.setText(
            f"<span>Will download </span>"
            f"<b style='color:{t['text']}; font-family: {PLEX_MONO};'>{size}</b>"
            f"<span> to </span>"
            f"<b style='color:{t['text']}; font-family: {PLEX_MONO};'>{folder}</b>"
        )

    # ── Fetch flow ────────────────────────────────────────────────────────────
    def _on_paste_or_fetch(self):
        if not self.url_input.text().strip():
            txt = QApplication.clipboard().text().strip()
            if txt:
                self.url_input.setText(txt)
        self.fetch_formats()

    def fetch_formats(self):
        url = self.url_input.text().strip()
        if not url:
            return
        self.fetch_btn.setEnabled(False)
        self.fetch_btn.setText("Fetching\u2026")
        self.video_title_lbl.setText("Fetching video info\u2026")
        self.video_meta_lbl.setText("")
        self._set_tags([])
        self.update_ytdlp_btn.setVisible(False)
        self.fetch_thread = FetchFormatsThread(url)
        self.fetch_thread.info_ready.connect(self._on_info_ready)
        self.fetch_thread.error.connect(self._on_fetch_error)
        self.fetch_thread.start()

    def _on_info_ready(self, info):
        self._info = info
        self.video_title = info.get('title', '') or 'video'
        self.video_title_lbl.setText(self.video_title)

        channel = info.get('channel', '') or ''
        views   = info.get('view_count', 0) or 0
        ud      = info.get('upload_date', '') or ''
        upload_str = ''
        if ud and len(ud) == 8:
            upload_str = f"{ud[:4]}-{ud[4:6]}-{ud[6:]}"
        bits = []
        if channel:
            bits.append(channel)
        if views:
            bits.append(f"{views:,} views")
        if upload_str:
            bits.append(f"Uploaded {upload_str}")
        self.video_meta_lbl.setText("  \u00b7  ".join(bits))

        tags = []
        cats = info.get('categories') or []
        if cats:
            tags.append(cats[0])
        heights = info.get('heights') or []
        if heights:
            top = max(heights)
            tags.append(f"{top}p available")
        if info.get('has_subs'):
            tags.append("CC available")
        self._set_tags(tags)

        # Update each quality card with the real size mined from yt-dlp.
        self._size_by_height = info.get('size_by_height') or {}
        self._audio_bytes    = info.get('audio_bytes') or 0
        self._audio_kbps     = info.get('audio_kbps') or 0
        self._duration       = info.get('duration') or 0
        self._picks = info.get('picks') or {}
        tiers = {2160: "4K", 1440: "QHD", 1080: "FHD", 720: "HD", 480: "SD", 360: "mobile"}
        for qid, sub, fallback, h in self.QUALITIES:
            card = self._quality_cards[qid]
            avail = (not heights) or any(hh >= h for hh in heights)
            card.setEnabled(avail)
            card.setVisible(True)
            pick = self._picks.get(h) if avail else None
            if pick:
                # Label the card with what will really be downloaded.
                fps = pick.get('fps') or 0
                card._title_lbl.setText(f"{h}p{'60' if fps >= 50 else ''}")
                card._sub_lbl.setText(" \u00b7 ".join(
                    b for b in (tiers.get(h, ""), pick.get('codec')) if b))
            else:
                card._title_lbl.setText(f"{h}p")
                card._sub_lbl.setText(tiers.get(h, sub))
            size = self._card_bytes(h) if avail else None
            card._size_lbl.setText(self._humanize_size(size) if size else "\u2014")

        # Audio card sizes — mp3 sizes derive from duration × bitrate, m4a
        # uses the actual best-audio size yt-dlp reports.
        duration = self._duration
        for aid, _t, _s, codec, kbps in self.AUDIO_CHOICES:
            if codec == 'm4a':
                bytes_ = self._audio_bytes
            elif duration and kbps:
                bytes_ = int(duration * kbps * 1000 / 8)
            else:
                bytes_ = 0
            card = self._audio_cards[aid]
            card._size_lbl.setText(
                self._humanize_size(bytes_) if bytes_ else "—"
            )
            if codec == 'm4a':
                card._sub_lbl.setText(
                    f"AAC \u00b7 {self._audio_kbps} kbps"
                    if self._audio_kbps else "AAC \u00b7 original"
                )

        self._refresh_summary()

        # Fetch the thumbnail off the UI thread
        thumb_url = info.get('thumbnail') or ''
        if thumb_url:
            self.thumb_thread = _ThumbnailFetchThread(thumb_url)
            self.thumb_thread.loaded.connect(self._on_thumb_loaded)
            self.thumb_thread.start()

        self.fetch_btn.setEnabled(True)
        self.fetch_btn.setText("Refresh")

    def _on_thumb_loaded(self, data):
        try:
            pm = QPixmap()
            if pm.loadFromData(data):
                w, h = self.thumb_lbl.width(), self.thumb_lbl.height()
                scaled = pm.scaled(
                    w, h,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                # Center-crop
                x = max(0, (scaled.width() - w) // 2)
                y = max(0, (scaled.height() - h) // 2)
                cropped = scaled.copy(x, y, w, h)
                # Round the corners via a clip-path mask
                rounded = QPixmap(w, h)
                rounded.fill(Qt.GlobalColor.transparent)
                p = QPainter(rounded)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                path = QPainterPath()
                path.addRoundedRect(0, 0, w, h, 8, 8)
                p.setClipPath(path)
                p.drawPixmap(0, 0, cropped)
                p.end()
                self.thumb_lbl.setPixmap(rounded)
                self.thumb_lbl.setText("")
        except Exception:
            pass

    def _on_fetch_error(self, err):
        self.video_title_lbl.setText("Could not fetch video info")
        self._set_tags([])
        self.fetch_btn.setEnabled(True)
        self.fetch_btn.setText("Retry")
        if self._is_stale_ytdlp_error(err):
            self.video_meta_lbl.setText(
                "yt-dlp is out of date — click \"Update yt-dlp\" below."
            )
            self.update_ytdlp_btn.setVisible(True)
        else:
            self.video_meta_lbl.setText(err)

    def _start_ytdlp_update(self):
        """Update the yt-dlp LDM actually imports (the bundled venv for packaged
        installs) via `sys.executable -m pip`, so the fix reaches the right copy."""
        self.update_ytdlp_btn.setEnabled(False)
        self.update_ytdlp_btn.setText("Updating…")
        self.log_box.append("Updating yt-dlp — this can take a minute…")
        self._ytdlp_update_thread = _YtDlpUpdateThread()
        self._ytdlp_update_thread.log.connect(lambda m: self.log_box.append(m))
        self._ytdlp_update_thread.done.connect(self._on_ytdlp_update_done)
        self._ytdlp_update_thread.start()

    def _on_ytdlp_update_done(self, ok):
        self.update_ytdlp_btn.setEnabled(True)
        self.update_ytdlp_btn.setText("Update yt-dlp")
        if ok:
            self.update_ytdlp_btn.setVisible(False)
            self.log_box.append(
                "yt-dlp updated. Fully restart LDM, then try again."
            )
            self.progress.mark_error("Restart LDM to apply update")
        else:
            self.log_box.append(
                "Automatic update failed. Open a terminal and run:\n"
                f"  {sys.executable} -m pip install -U yt-dlp"
            )

    # ── Download flow ─────────────────────────────────────────────────────────
    def _build_yt_params(self, settings, safe_title):
        """Return (ydl_opts, folder, display_name) for the given settings."""
        mode          = settings.get("mode", "combined")
        quality       = settings.get("quality", "Best")
        audio_fmt     = settings.get("audio_fmt", "mp3")
        audio_quality = settings.get("audio_quality", "320")
        embed_subs    = bool(settings.get("embed_subs", False))
        embed_thumb   = bool(settings.get("embed_thumb", True))

        if mode == "audio":
            folder = os.path.join(HOME, "Downloads", "Music")
            os.makedirs(folder, exist_ok=True)
            display_name = f"{safe_title}.{audio_fmt}"
            postprocessors = []
            if audio_fmt == "m4a":
                # Prefer the native M4A audio stream so no re-encode happens.
                fmt_selector = 'bestaudio[ext=m4a]/bestaudio'
            else:
                fmt_selector = 'bestaudio/best'
                postprocessors.append({
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': audio_fmt,
                    'preferredquality': audio_quality,
                })
            if embed_thumb:
                postprocessors.append({'key': 'EmbedThumbnail'})
            ydl_opts = {
                'format':            fmt_selector,
                'outtmpl':           os.path.join(folder, f"{safe_title}.%(ext)s"),
                'paths':             {'temp': YT_DLP_TEMP_DIR},
                'postprocessors':    postprocessors,
                'writethumbnail':    embed_thumb,
                'quiet':             True,
                'no_warnings':       True,
                'http_headers':      {'User-Agent': HEADERS['User-Agent']},
            }
        else:
            folder = os.path.join(HOME, "Downloads", "Videos")
            os.makedirs(folder, exist_ok=True)
            display_name = f"{safe_title}.mp4"
            # Map the quality id (e.g. "1080p60") to a yt-dlp height filter.
            height = None
            for qid, _sub, _size, h in self.QUALITIES:
                if qid == quality:
                    height = h
                    break
            fmt = yt_video_format_spec(None if quality == "Best" else height)
            postprocessors = []
            if embed_thumb:
                postprocessors.append({'key': 'EmbedThumbnail'})
            if embed_subs:
                postprocessors.append({'key': 'FFmpegEmbedSubtitle'})
            ydl_opts = {
                'format':              fmt,
                'outtmpl':             os.path.join(folder, f"{safe_title}.%(ext)s"),
                'paths':               {'temp': YT_DLP_TEMP_DIR},
                'merge_output_format': 'mp4',
                'postprocessors':      postprocessors,
                'writethumbnail':      embed_thumb,
                'writesubtitles':      embed_subs,
                'writeautomaticsub':   embed_subs,
                'subtitleslangs':      ['en'] if embed_subs else [],
                'quiet':               True,
                'no_warnings':         True,
                'http_headers':        {'User-Agent': HEADERS['User-Agent']},
            }
        return ydl_opts, folder, display_name

    def _current_settings(self):
        codec, kbps = self._audio_choice()
        return {
            "mode":          "audio" if self._mode == "audio" else "combined",
            "quality":       self._quality_id,
            "audio_fmt":     codec,
            "audio_quality": str(kbps) if kbps else "0",
            "embed_subs":    self.subs_chk.isChecked(),
            "embed_thumb":   self.thumb_chk.isChecked(),
        }

    def _kick_off(self, url, settings, safe_title):
        self._current_url = url
        self.download_btn.setVisible(False)
        self.fetch_btn.setEnabled(False)
        self.cancel_dl_btn.setVisible(True)
        self.cancel_dl_btn.setEnabled(True)
        self.progress.set_pct(0)
        self.progress.mark_active()
        self.log_box.clear()
        self._last_size = self._last_speed = self._last_eta = ""

        ydl_opts, folder, display_name = self._build_yt_params(settings, safe_title)
        self._dl_folder = folder
        self._dl_base   = safe_title
        self.open_file_btn.setVisible(False)
        self.open_folder_btn.setVisible(False)
        self.update_ytdlp_btn.setVisible(False)
        self.close_btn.setText("Cancel")
        self.download_started.emit(url, display_name, folder)
        self.yt_settings_captured.emit(url, settings)
        self.dl_thread = YouTubeDownloadThread(url, ydl_opts)
        self.dl_thread.progress.connect(self._on_progress)
        self.dl_thread.speed.connect(self._on_speed)
        self.dl_thread.size_info.connect(self._on_size)
        self.dl_thread.eta.connect(self._on_eta)
        self.dl_thread.log.connect(lambda msg: self.log_box.append(msg))
        self.dl_thread.finished.connect(self.on_download_finished)
        self.dl_thread.start()
        self.log_box.append("Starting download\u2026")

    def start_download(self):
        url = self.url_input.text().strip()
        if not url:
            return
        title = self.video_title or "video"
        safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1F]', '', title)[:80].strip() or "video"
        self._kick_off(url, self._current_settings(), safe_title)

    def start_with_saved_settings(self, url, settings, safe_title):
        """Resume path: skip fetch, apply settings, start downloading."""
        self.url_input.setText(url)
        mode = settings.get("mode", "combined")
        self._select_format("audio" if mode == "audio" else "video")
        q = settings.get("quality", "1080p60")
        if q in self._quality_cards:
            self._select_quality(q)
        self.subs_chk.setChecked(bool(settings.get("embed_subs", False)))
        self.thumb_chk.setChecked(bool(settings.get("embed_thumb", True)))
        self.video_title = safe_title
        self.video_title_lbl.setText(f"Resuming: {safe_title}")
        self._kick_off(url, settings, safe_title)

    # ── Progress / completion ────────────────────────────────────────────────
    def _on_progress(self, pct):
        self.progress.set_pct(pct)
        self.download_progress.emit(
            self._current_url, pct, self._last_size, self._last_speed, self._last_eta,
        )

    def _on_speed(self, spd):
        self._last_speed = spd
        self.progress.set_speed_text(spd)
        self.download_progress.emit(
            self._current_url, self.progress.bar.value(),
            self._last_size, spd, self._last_eta,
        )

    def _on_size(self, sz):
        self._last_size = sz
        self.progress.set_size_text(sz)

    def _on_eta(self, eta):
        self._last_eta = eta
        self.progress.set_eta_text(eta if eta != "\u2014" else "")

    def cancel_download(self):
        if not self.dl_thread or not self.dl_thread.isRunning():
            return
        # Cooperative cancel: flag the worker, then let yt-dlp's next
        # progress hook raise out of the network loop. on_download_finished
        # ("Cancelled") will reset the UI when the thread exits.
        self.dl_thread.running = False
        self.cancel_dl_btn.setEnabled(False)
        self.cancel_dl_btn.setText("Cancelling\u2026")
        self.log_box.append("Cancelling download\u2026")
        self.progress.mark_error("Cancelling\u2026")

    def on_download_finished(self, msg):
        self.fetch_btn.setEnabled(True)
        self.cancel_dl_btn.setVisible(False)
        # Restore the Stop button to its default state for the next download.
        self.cancel_dl_btn.setEnabled(True)
        self.cancel_dl_btn.setText("Stop")
        if msg == "Finished":
            self.progress.mark_complete()
            self.log_box.append("Download complete!")
            self.download_btn.setVisible(False)
            self.open_file_btn.setVisible(True)
            self.open_folder_btn.setVisible(True)
            # Nothing is left to cancel; the button only dismisses the dialog.
            self.close_btn.setText("Close")
        elif msg == "Cancelled":
            self.log_box.append("Download cancelled.")
            self.progress.mark_error("Cancelled")
            self.download_btn.setVisible(True)
        elif self._is_stale_ytdlp_error(msg):
            self.log_box.append(
                "yt-dlp is out of date and can no longer read YouTube.\n"
                "Click \"Update yt-dlp\" below, then try the download again."
            )
            self.progress.mark_error("yt-dlp out of date")
            self.download_btn.setVisible(True)
            self.update_ytdlp_btn.setVisible(True)
        else:
            self.log_box.append(msg)
            self.progress.mark_error(msg[:80])
            self.download_btn.setVisible(True)
        self.download_finished.emit(self._current_url, msg)

    @staticmethod
    def _is_stale_ytdlp_error(msg):
        """A stale yt-dlp on a YouTube change shows up either as 'no video
        formats' or 'Requested format is not available'."""
        m = (msg or "").lower()
        return "no video formats" in m or "requested format is not available" in m

    def _downloaded_path(self):
        """The file yt-dlp actually wrote — the container extension is only
        known after the merge, so resolve it by globbing the base name."""
        import glob as _glob
        folder = getattr(self, '_dl_folder', '')
        base   = getattr(self, '_dl_base', '')
        if folder and base:
            matches = _glob.glob(os.path.join(folder, f"{base}.*"))
            if matches:
                return matches[0]
        return ''

    def _open_downloaded_file(self):
        path = self._downloaded_path()
        if path:
            open_path(path)
        else:
            folder = getattr(self, '_dl_folder', '')
            if folder and os.path.isdir(folder):
                open_path(folder)
        self.close()

    def _open_downloaded_folder(self):
        path = self._downloaded_path()
        if path:
            open_and_select(path)
        else:
            folder = getattr(self, '_dl_folder', '')
            if folder and os.path.isdir(folder):
                open_path(folder)
        self.close()


class LuluHLSDownloadThread(QThread):
    """Download a Luluvdo / Lulustream HLS video entirely via Python
    requests within one session, then mux locally with ffmpeg.

    Why not yt-dlp or ffmpeg's network: the Lulu CDN (*.tnmr.org) returns
    403 to ffmpeg, yt-dlp, and even fresh Python requests calls if there
    is too much delay or session reuse mismatch between resolving the
    page and fetching the manifest. Doing the embed-page fetch and the
    manifest/segment fetch back-to-back in the same requests.Session
    keeps the CDN happy. ffmpeg is only invoked at the end to remux the
    concatenated .ts file into .mp4 — no network involved."""

    progress  = pyqtSignal(int)
    speed     = pyqtSignal(str)
    size_info = pyqtSignal(str)
    eta       = pyqtSignal(str)
    log       = pyqtSignal(str)
    finished  = pyqtSignal(str)

    # The CDN's nginx secure_link token is BOUND TO THE USER-AGENT: it validates
    # only when the same UA is present at mint (embed) and fetch (CDN) time, and a
    # bot-looking UA gets a poisoned token from the mint backend. curl_cffi
    # otherwise injects its own (macOS) Firefox UA, which 403s the CDN — so we pin
    # ONE realistic Linux Firefox UA on the session AND every request below.
    UA = ('Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:152.0) '
          'Gecko/20100101 Firefox/152.0')

    def __init__(self, page_url, output_path):
        super().__init__()
        self.page_url = page_url
        self.output_path = output_path
        self.running = True

    def _make_session(self):
        # curl_cffi gives a Firefox TLS fingerprint to clear Cloudflare on the
        # embed host, but it also sends its own (macOS) Firefox UA by default.
        # The CDN token is UA-bound, so force self.UA on the session and on every
        # per-request headers dict (curl_cffi honours an explicit UA override).
        if _CURL_CFFI:
            s = requests.Session(impersonate="firefox")
        else:
            s = requests.Session()
            s.headers.clear()
        s.headers.update({'User-Agent': self.UA})
        return s

    def _cdn_headers(self, base):
        return {
            'User-Agent':      self.UA,
            'Referer':         base + '/',
            'Origin':          base,
            'Accept':          '*/*',
            'Accept-Language': 'en-US,en;q=0.9',
            'Sec-Fetch-Dest':  'empty',
            'Sec-Fetch-Mode':  'cors',
            'Sec-Fetch-Site':  'cross-site',
        }

    def _resolve(self, session, base, vid):
        embed_url = f'{base}/e/{vid}'
        # Mint the token with a real-browser navigation request and NO injected
        # site cookies: a stale file_id/aff (from a different video) poisons the
        # signed token, and curl_cffi's TLS fingerprint alone clears Cloudflare.
        r = session.get(embed_url, headers={
            'User-Agent':                self.UA,
            'Accept':                    'text/html,application/xhtml+xml,'
                                         'application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language':           'en-US,en;q=0.9',
            'Referer':                   base + '/',
            'Upgrade-Insecure-Requests': '1',
            'Sec-Fetch-Dest':            'document',
            'Sec-Fetch-Mode':            'navigate',
            'Sec-Fetch-Site':            'none',
        }, timeout=15)
        r.raise_for_status()
        pm = re.search(
            r"function\(p,a,c,k,e,d\)\{.*?\}\((.+\.split\('\|'\)\))\)",
            r.text, re.DOTALL,
        )
        if not pm:
            raise Exception("Player config not found on embed page")
        unp = _unpack_packed_js(pm.group(1))
        if not unp:
            raise Exception("Failed to decode packed JS")
        sm = re.search(r'(https?://[^\s"\']+\.m3u8[^\s"\']*)', unp)
        if not sm:
            raise Exception("No m3u8 URL in player config")
        return sm.group(1)

    def _select_variant(self, master_text, master_url):
        from urllib.parse import urljoin
        # Prefer highest BANDWIDTH; fall back to first non-comment line.
        best_url, best_bw = None, -1
        lines = master_text.splitlines()
        for i, ln in enumerate(lines):
            if ln.startswith('#EXT-X-STREAM-INF'):
                m = re.search(r'BANDWIDTH=(\d+)', ln)
                bw = int(m.group(1)) if m else 0
                # The URL is the next non-comment line
                for j in range(i + 1, len(lines)):
                    nxt = lines[j].strip()
                    if nxt and not nxt.startswith('#'):
                        if bw > best_bw:
                            best_bw, best_url = bw, urljoin(master_url, nxt)
                        break
        if best_url:
            return best_url
        # No variants — master is itself a media playlist
        return master_url

    def run(self):
        try:
            m = lulu_page_match(self.page_url)
            if not m:
                raise Exception("Not a Luluvid / Luluvdo / Lulustream URL")
            base, vid = m.groups()
            session = self._make_session()
            cdn = self._cdn_headers(base)
            # No browser-cookie replay: the CDN token is UA-bound, not cookie-
            # gated, and injecting a stale per-video file_id/aff cookie poisons
            # the freshly-minted token. A clean curl_cffi session clears the
            # embed host's Cloudflare on TLS fingerprint alone.
            self._cookies = None

            # 1) Resolve packed-JS → master.m3u8
            self.log.emit("Resolving stream URL...")
            master_url = self._resolve(session, base, vid)

            # 2) Fetch master playlist
            self.log.emit("Fetching master playlist...")
            r = session.get(master_url, headers=cdn, cookies=self._cookies, timeout=20)
            if r.status_code != 200:
                raise Exception(
                    f"Master playlist returned HTTP {r.status_code}"
                )
            master_text = r.text

            # 3) Pick best variant
            variant_url = self._select_variant(master_text, master_url)

            # 4) Fetch variant playlist (or treat master as media playlist)
            if variant_url != master_url:
                r = session.get(variant_url, headers=cdn, cookies=self._cookies, timeout=20)
                if r.status_code != 200:
                    raise Exception(
                        f"Variant playlist returned HTTP {r.status_code}"
                    )
                playlist_text = r.text
            else:
                playlist_text = master_text

            # 5) Parse segment URLs + encryption keys
            from urllib.parse import urljoin
            seg_entries = []  # (url, key_bytes_or_None, iv_bytes_or_None, seq)
            cur_key, cur_iv = None, None
            seq = 0
            for ln in playlist_text.splitlines():
                ln = ln.strip()
                if ln.startswith('#EXT-X-KEY'):
                    method_m = re.search(r'METHOD=([^,\s]+)', ln)
                    if method_m and method_m.group(1) == 'NONE':
                        cur_key, cur_iv = None, None
                    else:
                        uri_m = re.search(r'URI="([^"]+)"', ln)
                        iv_m  = re.search(r'IV=0x([0-9a-fA-F]+)', ln)
                        if uri_m:
                            key_r = session.get(uri_m.group(1), headers=cdn, cookies=self._cookies, timeout=10)
                            cur_key = key_r.content
                        cur_iv = bytes.fromhex(iv_m.group(1).zfill(32)) if iv_m else None
                elif ln and not ln.startswith('#'):
                    seg_entries.append((urljoin(variant_url, ln), cur_key, cur_iv, seq))
                    seq += 1

            if not seg_entries:
                raise Exception("No segments in playlist")
            encrypted = any(e[1] is not None for e in seg_entries)
            if encrypted and not _HAS_AES:
                raise Exception(
                    "Stream is AES-128 encrypted but pycryptodome is not installed. "
                    "Run:  pip install pycryptodome --break-system-packages"
                )
            self.log.emit(f"Downloading {len(seg_entries)} segments "
                          f"({'encrypted' if encrypted else 'plain'})...")

            # 6) Download + decrypt segments to a temp .ts file with progress
            tmp_ts = self.output_path + '.lulu.tmp.ts'
            total_bytes = 0
            t0 = time.time()
            with open(tmp_ts, 'wb') as fh:
                for i, (seg_url, seg_key, seg_iv, seg_seq) in enumerate(seg_entries):
                    if not self.running:
                        try: os.remove(tmp_ts)
                        except Exception: pass
                        self.finished.emit("Cancelled")
                        return
                    last_err = None
                    for attempt in range(5):
                        try:
                            r = session.get(seg_url, headers=cdn, cookies=self._cookies, timeout=30)
                            if r.status_code == 200:
                                last_err = None
                                break
                            last_err = f"HTTP {r.status_code}"
                        except Exception as exc:
                            last_err = str(exc)
                        if attempt < 4:
                            time.sleep(min(2 ** attempt, 8))
                    if last_err is not None:
                        raise Exception(
                            f"Segment {i+1}/{len(seg_entries)} failed "
                            f"after 5 attempts: {last_err}"
                        )
                    data = r.content
                    if seg_key is not None:
                        iv = seg_iv if seg_iv is not None else seg_seq.to_bytes(16, 'big')
                        data = _AES.new(seg_key, _AES.MODE_CBC, iv).decrypt(data)
                    fh.write(data)
                    total_bytes += len(data)
                    pct = int(100 * (i + 1) / len(seg_entries))
                    self.progress.emit(pct)
                    self.size_info.emit(format_size(total_bytes))
                    elapsed = max(time.time() - t0, 0.001)
                    bps = total_bytes / elapsed
                    self.speed.emit(f"{format_size(int(bps))}/s")
                    if i + 1 < len(seg_entries):
                        rem = (len(seg_entries) - (i + 1)) * (elapsed / (i + 1))
                        self.eta.emit(format_eta(int(rem)))
                    else:
                        self.eta.emit("—")

            # 7) Remux to MP4 via ffmpeg locally (no network)
            self.log.emit("Muxing to MP4...")
            try:
                subprocess.run(
                    ['ffmpeg', '-y', '-i', tmp_ts,
                     '-c', 'copy', '-bsf:a', 'aac_adtstoasc',
                     self.output_path],
                    check=True, capture_output=True, timeout=300,
                )
                try: os.remove(tmp_ts)
                except Exception: pass
            except subprocess.CalledProcessError as e:
                err = (e.stderr or b'').decode('utf-8', 'replace').strip()
                self.log.emit(f"ffmpeg mux failed: {err[:200]}")
                # Even if mux fails, keep the .ts file as a fallback.
                if os.path.exists(tmp_ts):
                    os.replace(tmp_ts, self.output_path)

            self.progress.emit(100)
            self.finished.emit("Finished")

        except FileNotFoundError:
            self.finished.emit("Error: ffmpeg not installed")
        except Exception as e:
            # Always surface SOMETHING — a plain Exception (e.g. "Segment N
            # failed: HTTP 403") used to fall between two duplicate `except
            # Exception` blocks and get swallowed with no finished signal,
            # leaving the dialog hung at 0% forever.
            self.log.emit(f"Download failed: {e}")
            if any(x in type(e).__module__ for x in ('requests', 'curl')):
                self.finished.emit(f"Error: network error — {str(e)[:120]}")
            else:
                self.finished.emit(f"Error: {str(e)[:160]}")



class _TransientHTTPError(Exception):
    """A 429/5xx reply worth waiting out (CDN busy or rate-limiting a burst)."""


class DownloadThread(QThread):
    progress       = pyqtSignal(int)
    speed          = pyqtSignal(str)
    downloaded     = pyqtSignal(str)
    eta            = pyqtSignal(str)
    finished       = pyqtSignal(str)
    # Human-readable activity line for the downloader window: "Requesting file
    # size…", "Resuming from 1.2 GB…", "Downloading…", etc. Lets the IDM-style
    # dialog show what the worker is doing, not just a frozen 0%.
    status         = pyqtSignal(str)
    # Emitted when the worker locks in the final on-disk filename/path
    # (after Content-Disposition parsing, CT sniffing, and the second
    # uniqueness check).  The row started with an enqueue-time guess;
    # this signal lets the UI sync display name, icon, and stored path
    # so Open File / Show in Folder / Resume use the truth.
    name_finalized = pyqtSignal(str, str)  # filename, full_path

    def __init__(self, url, filename, is_video=False, referer="", resume_from=0):
        super().__init__()
        self.url = url
        self.filename = fs_safe_name(filename)
        self.is_video = is_video
        self.referer = referer
        self.resume_from = resume_from
        self.running = True
        self._proc = None
        # The live streaming response, so stop() can tear the socket down.
        # Cancelling via the ``running`` flag alone isn't enough: the flag is
        # only read between chunks, and curl_cffi parks the transfer on a
        # ThreadPoolExecutor whose atexit hook joins it on the way out — a
        # quit with a stalled download then blocks the whole interpreter.
        self._resp = None

    def run(self):
        if self.is_video:
            self.download_video()
        else:
            self.download_file()

    def download_video(self):
        try:
            folder = choose_folder(self.filename)
            base = os.path.splitext(self.filename)[0]
            out_template = os.path.join(folder, f"{base}.%(ext)s")
            ydl_opts = {
                'outtmpl': out_template,
                'paths': {'temp': YT_DLP_TEMP_DIR},
                'restrictfilenames': False,
                'progress_hooks': [self.yt_dlp_hook],
                'no_warnings': False,
                'ignoreerrors': False,
                'http_headers': {'User-Agent': HEADERS['User-Agent']},
                'nocheckcertificate': True,
                **impersonate_opts(self.url),
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(self.url, download=True)
                if info is None:
                    raise Exception("Could not extract video info")
            self.finished.emit("Finished")
        except Exception as e:
            self.finished.emit(f"Error: {str(e)[:60]}")

    def yt_dlp_hook(self, d):
        if not self.running:
            raise Exception("Cancelled")
        if d['status'] == 'downloading':
            p = d.get('_percent_str', '0%').replace('%', '').strip()
            try:
                self.progress.emit(int(float(p)))
            except Exception:
                pass
            self.speed.emit(d.get('_speed_str', 'N/A'))
            dl_bytes = d.get('downloaded_bytes') or 0
            total_bytes = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            if total_bytes:
                self.downloaded.emit(f"{format_size(dl_bytes)} / {format_size(total_bytes)}")
                self.eta.emit(format_eta(d.get('eta') or 0))
            else:
                self.downloaded.emit(format_size(dl_bytes))
                self.eta.emit("—")
        elif d['status'] == 'finished':
            self.progress.emit(100)
            self.downloaded.emit(format_size(d.get('total_bytes') or 0))
            self.eta.emit("—")

    def download_file(self):
        if needs_curl(self.url):
            self.download_with_curl()
        else:
            self.download_with_requests()

    def download_with_curl(self):
        try:
            folder = choose_folder(self.filename)
            filepath = os.path.join(folder, self.filename)
            if not shutil.which("curl"):
                self.download_with_requests()
                return
            cmd = [
                "curl", "-L", "-o", filepath,
                "--progress-bar", "--retry", "3",
                "--retry-delay", "2", "--connect-timeout", "15",
                "-A", HEADERS["User-Agent"],
            ]
            if self.referer:
                cmd += ["-e", self.referer]
            if self.resume_from > 0:
                cmd += ["-C", str(self.resume_from)]
            if is_gofile_url(self.url):
                token = get_gofile_token(gofile_content_id(self.url))
                if token:
                    cmd += ["-b", f"accountToken={token}"]
            cmd.append(self.url)
            if self.resume_from > 0:
                self.status.emit(f"Resuming from {format_size(self.resume_from)}…")
            else:
                self.status.emit("Starting download…")
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )
            for line in self._proc.stderr:
                if not self.running:
                    self._proc.kill()
                    self.finished.emit("Cancelled")
                    return
                pct_match = re.search(r'(\d+(?:\.\d+)?)\s*%', line)
                if pct_match:
                    try:
                        self.progress.emit(int(float(pct_match.group(1))))
                        if os.path.exists(filepath):
                            self.downloaded.emit(format_size(os.path.getsize(filepath)))
                    except Exception:
                        pass
            self._proc.wait()
            if self._proc.returncode == 0 and os.path.exists(filepath):
                self.progress.emit(100)
                self.downloaded.emit(format_size(os.path.getsize(filepath)))
                self.eta.emit("—")
                self.finished.emit("Finished")
            else:
                self.finished.emit("curl Failed")
        except Exception as e:
            self.finished.emit(f"Error: {str(e)[:60]}")

    def download_with_requests(self):
        try:
            session = requests.Session()
            headers = HEADERS.copy()
            if self.referer:
                headers["Referer"] = self.referer
            if self.resume_from > 0:
                headers["Range"] = f"bytes={self.resume_from}-"
            session.headers.update(headers)
            try:
                # Cookies provided by the companion extension over the bridge.
                if os.path.exists(COOKIES_FILE):
                    import http.cookiejar
                    cj = http.cookiejar.MozillaCookieJar(COOKIES_FILE)
                    cj.load(ignore_discard=True, ignore_expires=True)
                    session.cookies.update(cj)
            except Exception:
                pass
            if is_gofile_url(self.url):
                token = get_gofile_token(gofile_content_id(self.url))
                if token:
                    try:
                        session.cookies.set("accountToken", token, domain=".gofile.io")
                    except Exception:
                        session.headers["Cookie"] = (
                            (session.headers.get("Cookie", "") + "; " if session.headers.get("Cookie") else "")
                            + f"accountToken={token}"
                        )
                else:
                    reason = _GOFILE_LAST_ERR or "unknown"
                    self.finished.emit(
                        f"Error: Gofile auth failed — {reason}"
                    )
                    return
            self.status.emit("Requesting file size…")
            try:
                # A HEAD would spend pixeldrain's one-time captcha token and
                # the real GET would then fail with 424; the extension has
                # already resolved the filename from /api/file/<id>/info.
                if is_pixeldrain_captcha_url(self.url):
                    raise RuntimeError("skip HEAD")
                head = session.head(self.url, allow_redirects=True, timeout=10, verify=False)
                # If the server hands us an HTML page for what should be a
                # binary file, auth failed (e.g. Gofile token not authorized
                # for this content). Bail instead of saving an 11KB landing
                # page as `.mp4`.
                _ct_head = head.headers.get("Content-Type", "").split(";")[0].strip().lower()
                _url_ext = os.path.splitext(urlparse(self.url).path)[1].lower()
                if _ct_head in ("text/html", "application/xhtml+xml") and _url_ext not in (".html", ".htm"):
                    # Cloudflare's "security check" page (bot challenge) needs a
                    # real browser — say so instead of the generic HTML error.
                    if head.headers.get("cf-mitigated", "").lower() == "challenge":
                        self.finished.emit(
                            "Error: site requires a browser check \u2014 download it in Firefox"
                        )
                        return
                    detail = (
                        f" [{_GOFILE_LAST_ERR}]"
                        if is_gofile_url(self.url) and _GOFILE_LAST_ERR
                        else ""
                    )
                    self.finished.emit(
                        f"Error: server returned HTML, not the file{detail}"
                    )
                    return
                cd = head.headers.get("Content-Disposition", "")
                # `filename*=` (RFC 5987) does not contain the substring
                # "filename=", so a plain `in` check would skip it. Match on
                # the bare token instead and let the regexes pick the form.
                if "filename" in cd.lower():
                    m = re.search(r"filename\*\s*=\s*[\w-]+'[^']*'([^;\r\n]+)", cd, re.I)
                    if m:
                        self.filename = unquote(m.group(1).strip())
                    else:
                        m = re.search(r'filename\s*=\s*"([^"]+)"', cd, re.I)
                        if not m:
                            m = re.search(r"filename\s*=\s*([^;\s\"']+)", cd, re.I)
                        if m:
                            candidate = m.group(1).strip().strip("'\"")
                            if candidate.lower() not in ("utf-8", "utf8", "ascii", "iso-8859-1"):
                                self.filename = candidate
                # Captured "UTF-8" from a broken Content-Disposition parser
                # upstream — derive the real name from the URL path instead.
                if self.filename.strip().lower() in ("utf-8", "utf8", "ascii", "iso-8859-1"):
                    url_name = unquote(urlparse(self.url).path.rsplit("/", 1)[-1])
                    if url_name:
                        self.filename = url_name
                # Fix 6: Some servers put the real filename in a ?name= query
                # parameter (e.g. upfiles.download) rather than Content-Disposition.
                # Only use it when our current filename still has no extension.
                if not os.path.splitext(self.filename)[1]:
                    try:
                        qs_name = parse_qs(urlparse(self.url).query).get("name", [None])[0]
                        if qs_name and os.path.splitext(qs_name)[1]:
                            self.filename = qs_name
                    except Exception:
                        pass
                # Fix 7: If the filename STILL has no extension, sniff from
                # Content-Type.  Handles opaque force-download tokens (krakencloud
                # etc.) where the URL path is a hash with no extension at all.
                # application/octet-stream defaults to .mp4 only for video CDNs;
                # real binary types like zip are already caught by Content-Disposition.
                if not os.path.splitext(self.filename)[1]:
                    ct = head.headers.get("Content-Type", "").split(";")[0].strip().lower()
                    _ct_ext = {
                        "video/mp4": ".mp4", "video/webm": ".webm",
                        "video/x-matroska": ".mkv", "video/x-msvideo": ".avi",
                        "video/quicktime": ".mov", "video/x-flv": ".flv",
                        "video/mp2t": ".ts", "video/m4v": ".m4v",
                        "application/zip": ".zip",
                        "application/x-zip-compressed": ".zip",
                        "application/x-rar-compressed": ".rar",
                        "application/x-7z-compressed": ".7z",
                        "application/x-tar": ".tar",
                        "application/gzip": ".gz",
                        "application/pdf": ".pdf",
                        "application/vnd.android.package-archive": ".apk",
                        "application/octet-stream": ".mp4",   # last-resort for video CDNs
                    }
                    ext = _ct_ext.get(ct, "")
                    if not ext and ct.startswith("video/"):
                        ext = ".mp4"
                    if ext:
                        self.filename += ext
            except Exception:
                pass

            # replace generic / captured names with timestamp
            _generic = {
                "download", "video.mp4", "video.mkv", "video.webm",
                "captured_video.mp4", "captured_video.mkv",
                "captured_video.webm", "captured_video.avi",
                "captured_video.ts", "captured_video.m4v",
            }
            _base = os.path.basename(self.filename).lower().split('?')[0]
            if _base in _generic or _base.startswith('captured_video'):
                _ext = os.path.splitext(self.filename)[1] or '.mp4'
                _ts  = time.strftime('%Y-%m-%d_%H-%M-%S')
                self.filename = f'video_{_ts}{_ext}'

            self.filename = fs_safe_name(self.filename)
            folder = choose_folder(self.filename)
            # Re-run uniqueness check here — the Content-Disposition block
            # above may have reset self.filename to the server's original
            # name, discarding any (1)/(2) suffix computed before the thread
            # started.  We must guarantee a unique path before opening the
            # file for writing.
            if self.resume_from == 0:
                _ub, _ue = os.path.splitext(self.filename)
                _un, _uc = self.filename, 1
                while os.path.exists(os.path.join(folder, _un)):
                    _un = f"{_ub} ({_uc}){_ue}"
                    _uc += 1
                self.filename = _un
            filepath = os.path.join(folder, self.filename)
            # Tell the UI the authoritative on-disk filename so the row,
            # icon, and stored path match what we're about to write.  Must
            # fire before the first byte hits disk; otherwise Open File /
            # Show in Folder / clear_item all act on the stale enqueue-time
            # path.
            try:
                self.name_finalized.emit(self.filename, filepath)
            except Exception:
                pass
            # Some CDNs cap concurrent connections per-IP and reject the
            # second handshake with SSL EOF. Retry with backoff so a queued
            # download just waits for a slot instead of hard-failing.
            MAX_ATTEMPTS = 60
            RETRY_DELAY  = 5
            current_resume = self.resume_from
            if current_resume > 0:
                self.status.emit(f"Resuming from {format_size(current_resume)}…")
            else:
                self.status.emit("Starting download…")
            attempt = 0
            while True:
                attempt += 1
                if current_resume > 0:
                    session.headers["Range"] = f"bytes={current_resume}-"
                    mode = "ab"
                else:
                    session.headers.pop("Range", None)
                    mode = "wb"
                downloaded_bytes = current_resume
                try:
                    # curl_cffi Response has no __enter__/__exit__, so
                    # `with session.get(...) as r` crashes immediately.
                    # Plain assignment + try/finally works for both libraries.
                    r = session.get(self.url, stream=True, allow_redirects=True, timeout=30, verify=False)
                    self._resp = r
                    try:
                        if current_resume > 0 and r.status_code == 416:
                            # Range not satisfiable — file already complete
                            self.finished.emit("Finished")
                            return
                        # Busy CDN nodes answer a burst of parallel
                        # downloads with 503s; wait and retry a few times
                        # before giving up with the real HTTP error.
                        if r.status_code in (429, 502, 503, 504) and attempt < 12:
                            raise _TransientHTTPError(r.status_code)
                        if r.status_code not in (200, 206):
                            r.raise_for_status()
                        # Server ignored our Range header (200 = full body, not
                        # 206 = partial). Appending would corrupt the file, so
                        # restart cleanly from zero.
                        if current_resume > 0 and r.status_code == 200:
                            self.status.emit("Server doesn't support resume — restarting")
                            mode = "wb"
                            downloaded_bytes = 0
                            current_resume = 0
                        self.status.emit("Downloading…")
                        total_from_header = int(r.headers.get("content-length", 0) or 0)
                        total = total_from_header + current_resume if total_from_header > 0 else 0
                        start_time = time.time()
                        with open(filepath, mode) as f:
                            for chunk in r.iter_content(chunk_size=65536):
                                if not self.running:
                                    self.finished.emit("Cancelled")
                                    return
                                if chunk:
                                    f.write(chunk)
                                    downloaded_bytes += len(chunk)
                                    if total > 0:
                                        pct = int(downloaded_bytes * 100 / total)
                                        self.progress.emit(pct)
                                        self.downloaded.emit(f"{format_size(downloaded_bytes)} / {format_size(total)}")
                                        elapsed = time.time() - start_time
                                        downloaded_since_start = downloaded_bytes - current_resume
                                        if elapsed > 0 and downloaded_since_start > 0:
                                            rate = downloaded_since_start / elapsed
                                            remaining_bytes = total - downloaded_bytes
                                            self.eta.emit(format_eta(remaining_bytes / rate))
                                    else:
                                        self.downloaded.emit(format_size(downloaded_bytes))
                                        self.eta.emit("—")
                                    elapsed = time.time() - start_time
                                    downloaded_since_start = downloaded_bytes - current_resume
                                    if elapsed > 0:
                                        spd = downloaded_since_start / elapsed
                                        if spd >= 1024 * 1024:
                                            self.speed.emit(f"{spd / (1024 * 1024):.2f} MB/s")
                                        else:
                                            self.speed.emit(f"{spd / 1024:.1f} KB/s")
                    finally:
                        self._resp = None
                        try:
                            r.close()
                        except Exception:
                            pass
                    break  # full stream consumed without error
                except (requests.exceptions.SSLError,
                        requests.exceptions.ConnectionError,
                        requests.exceptions.ChunkedEncodingError,
                        _TransientHTTPError) as e:
                    if not self.running:
                        self.finished.emit("Cancelled")
                        return
                    if attempt >= MAX_ATTEMPTS:
                        raise
                    # Pick up where we left off on the next attempt.
                    current_resume = downloaded_bytes
                    self.eta.emit(f"Waiting for slot (retry {attempt})")
                    self.speed.emit("—")
                    for _ in range(RETRY_DELAY):
                        if not self.running:
                            self.finished.emit("Cancelled")
                            return
                        time.sleep(1)
            self.eta.emit("—")
            self.finished.emit("Finished")
        except requests.exceptions.SSLError:
            self.finished.emit("SSL Error")
        except requests.exceptions.ConnectionError:
            self.finished.emit("Connection Error")
        except requests.exceptions.Timeout:
            self.finished.emit("Timeout")
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 424 and is_pixeldrain_captcha_url(self.url):
                self.finished.emit("Error: pixeldrain link used up — start it again from the pixeldrain page")
            else:
                self.finished.emit(f"HTTP {e.response.status_code}")
        except Exception as e:
            self.finished.emit(f"Error: {str(e)[:50]}")

    def stop(self):
        self.running = False
        if self._proc:
            try:
                self._proc.kill()
            except Exception:
                pass
        # Closing the response unblocks a worker parked in iter_content; the
        # flag alone is only noticed once another chunk arrives, which may be
        # never on a stalled connection.
        resp, self._resp = self._resp, None
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass




# ── Core downloader dialog ────────────────────────────────────────────────────
class CoreDownloaderDialog(DownloaderDialogBase):
    """Non-modal dialog for direct file downloads (zip, exe, pdf, etc.).
    Uses DownloadThread (requests/curl) — not yt-dlp."""

    download_started  = pyqtSignal(str, str, str)            # url, display_name, folder
    download_progress = pyqtSignal(str, int, str, str, str)  # url, pct, size, speed, eta
    download_finished = pyqtSignal(str, str)                 # url, status
    download_name_updated = pyqtSignal(str, str, str)        # url, new_filename, new_path

    def __init__(self, parent=None, url="", filename="", referer="", dark=True,
                 resume_from=0, save_dir=None):
        super().__init__(parent, dark=dark, window_title="LDM Core Downloader")
        self._url       = url
        self._filename  = filename
        self._referer   = referer
        self._dl_path   = ""
        self._resume_from = resume_from
        self._resume      = resume_from > 0
        self._save_dir  = save_dir or (choose_folder(filename) if filename else os.path.join(HOME, "Downloads"))
        self._user_dir_override = False
        self.dl_thread  = None
        self._last_size = ""
        self._last_speed = ""
        self._last_eta  = ""

        self.resize(680, 520)
        self.setMinimumSize(580, 460)
        self._build_body()
        self._wire_footer()

    # ── UI ────────────────────────────────────────────────────────────────────
    def _build_body(self):
        t = self.theme

        # Hero band — blue/HTTP for the Core engine.
        icon_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "toolbar_icons", "core.svg",
        )
        hero = _make_hero_band(
            self.body, self.dark, icon_path,
            title="Core Downloader",
            subtitle="Multi-segment HTTP / HTTPS / FTP downloads.",
            chip_label="HTTP",
            accent_color="#1d4ed8",
            accent_soft=("rgba(59,130,246,0.16)" if self.dark else "rgba(59,130,246,0.10)"),
        )
        self.body_layout.addWidget(hero)

        content = QWidget()
        content.setStyleSheet(f"background: {t['surface']};")
        cl = QVBoxLayout(content)
        cl.setContentsMargins(22, 16, 22, 16)
        cl.setSpacing(10)

        # URL row — read-only field with a tinted link icon on the left.
        cl.addLayout(self._field_label("URL"))
        cl.addWidget(self._url_field(self._url, tone="blue"))

        # Save as + Category (two columns).
        row1 = QHBoxLayout()
        row1.setSpacing(12)

        save_as_col = QVBoxLayout()
        save_as_col.setSpacing(6)
        save_as_col.addLayout(self._field_label("Save as"))
        self.filename_edit = QLineEdit(self._filename)
        self.filename_edit.setStyleSheet(_dialog_input_qss(t))
        self.filename_edit.textChanged.connect(self._on_filename_changed)
        save_as_col.addWidget(self.filename_edit)
        row1.addLayout(save_as_col, 16)

        cat_col = QVBoxLayout()
        cat_col.setSpacing(6)
        cat_col.addLayout(self._field_label("Category"))
        self.category_combo = QComboBox()
        # Skip "All Downloads" — it's not a real folder. Items get their per-
        # category SVG icon (assets/category_icons/) so the dropdown rows show
        # a proper icon instead of the OS-dependent emoji glyph.
        for label, _emoji, _color in CATEGORIES[1:]:
            icon_file = CATEGORY_ICON_FILE.get(label)
            if icon_file:
                icon_path = os.path.join(
                    os.path.dirname(os.path.abspath(__file__)),
                    "assets", "category_icons", icon_file,
                )
                if os.path.exists(icon_path):
                    self.category_combo.addItem(
                        QIcon(_render_svg_pixmap(icon_path, 18)),
                        f"  {label}", label,
                    )
                    continue
            self.category_combo.addItem(label, label)
        current_cat = get_category(self._filename) if self._filename else "Others"
        idx = self.category_combo.findData(current_cat)
        if idx >= 0:
            self.category_combo.setCurrentIndex(idx)
        self.category_combo.currentIndexChanged.connect(self._on_category_changed)
        cat_col.addWidget(self._category_field(self.category_combo, tone="blue"))
        row1.addLayout(cat_col, 10)

        cl.addLayout(row1)

        # Save in — folder tile + path + Browse, matching the URL tile style.
        cl.addLayout(self._field_label("Save in"))
        self.save_dir_edit = QLineEdit(self._save_dir)
        self.save_dir_edit.textEdited.connect(lambda _t: setattr(self, "_user_dir_override", True))
        cl.addWidget(self._dir_field(self.save_dir_edit, tone="blue"))

        # Progress section.
        self.progress = ProgressSection(content, dark=self.dark)
        self.progress.mark_idle()
        cl.addWidget(self.progress)
        cl.addStretch(1)

        self.body_layout.addWidget(content, 1)

    def _wire_footer(self):
        t = self.theme
        self.footer_layout.addStretch(1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        self.footer_layout.addWidget(self.cancel_btn)

        self.primary_btn = QPushButton("Download")
        self.primary_btn.setStyleSheet(_dialog_btn_qss(t, "primaryGreen"))
        self.primary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary_btn.clicked.connect(self._on_primary_clicked)
        self.footer_layout.addWidget(self.primary_btn)

        # Post-finish buttons — hidden until the download succeeds, mirroring
        # the Stream / YouTube dialogs.
        self.open_file_btn = QPushButton("Open File")
        self.open_file_btn.setStyleSheet(_dialog_btn_qss(t, "primaryBlue"))
        self.open_file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_file_btn.clicked.connect(self._open_downloaded_file)
        self.open_file_btn.setVisible(False)
        self.footer_layout.addWidget(self.open_file_btn)

        self.open_folder_btn = QPushButton("Open Folder")
        self.open_folder_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.open_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_btn.clicked.connect(self._open_downloaded_folder)
        self.open_folder_btn.setVisible(False)
        self.footer_layout.addWidget(self.open_folder_btn)

        # Cancel is hidden once the download succeeds, so without this the
        # only way out of a finished dialog is the title-bar X (Open File /
        # Open Folder both close it, but only as a side effect of acting).
        self.close_btn = QPushButton("Close")
        self.close_btn.setStyleSheet(_dialog_btn_qss(t, "secondary"))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close)
        self.close_btn.setVisible(False)
        self.footer_layout.addWidget(self.close_btn)

    def _field_label(self, text):
        t = self.theme
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        lbl = QLabel(text.upper())
        lbl.setStyleSheet(
            f"font-family: {PLEX_SANS}; font-size: 11px; font-weight: 700; "
            f"letter-spacing: 0.8px; color: {t['muted']}; background: transparent;"
        )
        layout.addWidget(lbl)
        layout.addStretch()
        return layout

    def _url_field(self, value, tone="blue"):
        t = self.theme
        tone_color = {"blue": "#3b82f6", "violet": "#8b5cf6", "red": "#ef4444"}[tone]
        sel_rgb = (
            "rgba(59,130,246,0.35)"  if tone == "blue"  else
            "rgba(139,92,246,0.35)"  if tone == "violet" else
            "rgba(239,68,68,0.35)"
        )
        frame = QFrame()
        frame.setStyleSheet(
            f"background: {t['input_bg']}; border: 1px solid {t['border']}; "
            f"border-radius: 10px;"
        )
        h = QHBoxLayout(frame)
        h.setContentsMargins(10, 8, 12, 8)
        h.setSpacing(12)
        h.addWidget(_make_glyph_tile(_TILE_SVG_LINK, tone_color, self.dark))

        edit = QLineEdit(value)
        edit.setReadOnly(True)
        edit.setCursorPosition(0)
        edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; "
            f"color: {t['text']}; font-family: {PLEX_SANS}; font-size: 13.5px; "
            f"selection-background-color: {sel_rgb}; selection-color: {t['text']}; }}"
        )
        h.addWidget(edit, 1)
        return frame

    def _category_field(self, combo, tone="blue"):
        """Wrap the category QComboBox in a tile-styled frame, mirroring the
        URL row — a tinted 4-square 'category' glyph on the left, the combo
        in the middle (transparent), and a real SVG chevron button on the
        right (Qt's CSS-triangle chevron renders inconsistently)."""
        t = self.theme
        tone_color = {"blue": "#3b82f6", "violet": "#8b5cf6", "red": "#ef4444"}[tone]
        frame = QFrame()
        frame.setStyleSheet(
            f"background: {t['input_bg']}; border: 1px solid {t['border']}; "
            f"border-radius: 10px;"
        )
        h = QHBoxLayout(frame)
        h.setContentsMargins(10, 6, 6, 6)
        h.setSpacing(10)
        h.addWidget(_make_glyph_tile(_TILE_SVG_CATEGORY, tone_color, self.dark))

        # Transparent combo + themed popup. Hide the native drop-down arrow
        # entirely — we draw our own chevron button to the right.
        combo.setStyleSheet(_dialog_combo_inline_qss(t, tone_color, hide_arrow=True))
        combo.setCursor(Qt.CursorShape.PointingHandCursor)
        _style_combo_popup(combo, t, tone_color)
        h.addWidget(combo, 1)

        chevron = QPushButton()
        chevron.setCursor(Qt.CursorShape.PointingHandCursor)
        chevron.setFlat(True)
        chevron.setFixedSize(28, 28)
        chevron.setIcon(QIcon(_render_svg_str_pixmap(
            _TILE_SVG_CHEVRON_DOWN, tone_color, size=18
        )))
        chevron.setIconSize(QSize(18, 18))
        chevron.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0; }"
            f" QPushButton:hover {{ background: rgba("
            f"{int(tone_color[1:3], 16)},{int(tone_color[3:5], 16)},"
            f"{int(tone_color[5:7], 16)},0.12); border-radius: 6px; }}"
        )
        chevron.clicked.connect(combo.showPopup)
        h.addWidget(chevron)
        return frame

    def _pick_dir(self, line_edit):
        start = line_edit.text().strip() or os.path.join(HOME, "Downloads")
        chosen = QFileDialog.getExistingDirectory(self, "Save in", start)
        if chosen:
            line_edit.setText(chosen)
            self._user_dir_override = True

    def _dir_field(self, line_edit, tone="blue", browse_label="Browse\u2026"):
        """Same tile-styled wrapper as StreamDialog._dir_field, scoped to the
        Core (blue) accent.  We keep this duplicated rather than inheriting
        because the two dialogs don't share a useful UI base."""
        t = self.theme
        tone_color = {"blue": "#3b82f6", "violet": "#8b5cf6", "red": "#ef4444"}[tone]
        hover_bg = (
            "rgba(59,130,246,0.10)"  if tone == "blue"  else
            "rgba(139,92,246,0.10)"  if tone == "violet" else
            "rgba(239,68,68,0.10)"
        )
        sel_rgb = (
            "rgba(59,130,246,0.35)"  if tone == "blue"  else
            "rgba(139,92,246,0.35)"  if tone == "violet" else
            "rgba(239,68,68,0.35)"
        )
        frame = QFrame()
        frame.setStyleSheet(
            f"background: {t['input_bg']}; border: 1px solid {t['border']}; "
            f"border-radius: 10px;"
        )
        h = QHBoxLayout(frame)
        h.setContentsMargins(10, 8, 8, 8); h.setSpacing(10)
        h.addWidget(_make_glyph_tile(_TILE_SVG_FOLDER, tone_color, self.dark))

        line_edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: {t['text']}; "
            f"font-family: {PLEX_SANS}; font-size: 13.5px; "
            f"selection-background-color: {sel_rgb}; "
            f"selection-color: {t['text']}; }}"
        )
        h.addWidget(line_edit, 1)

        browse = QPushButton(browse_label)
        browse.setCursor(Qt.CursorShape.PointingHandCursor)
        browse.setStyleSheet(
            f"QPushButton {{ background: {t['card']}; color: {t['text']}; "
            f"border: 1px solid {t['border']}; border-radius: 7px; "
            f"padding: 4px 10px; font-family: {PLEX_SANS}; font-size: 12px; "
            f"font-weight: 600; }} "
            f"QPushButton:hover {{ background: {hover_bg}; "
            f"border-color: {tone_color}; color: {tone_color}; }}"
        )
        browse.clicked.connect(lambda: self._pick_dir(line_edit))
        h.addWidget(browse)
        return frame

    # ── Behaviour ─────────────────────────────────────────────────────────────
    def _on_filename_changed(self, text):
        if self._state() == "idle" and not self._user_dir_override:
            auto = choose_folder(text)
            self._save_dir = auto
            self.save_dir_edit.setText(auto)
            # Sync category dropdown to the detected one for the new filename.
            cat = get_category(text)
            idx = self.category_combo.findData(cat)
            if idx >= 0 and idx != self.category_combo.currentIndex():
                # Block recursion: changing the combo would otherwise re-call us.
                self.category_combo.blockSignals(True)
                self.category_combo.setCurrentIndex(idx)
                self.category_combo.blockSignals(False)

    def _on_category_changed(self, _idx):
        if self._state() != "idle" or self._user_dir_override:
            return
        chosen = self.category_combo.currentData()
        if chosen:
            new_dir = os.path.join(HOME, "Downloads", chosen)
            self._save_dir = new_dir
            self.save_dir_edit.setText(new_dir)

    def _on_browse(self):
        start = self.save_dir_edit.text().strip() or os.path.join(HOME, "Downloads")
        chosen = QFileDialog.getExistingDirectory(self, "Save in", start)
        if chosen:
            self.save_dir_edit.setText(chosen)
            self._user_dir_override = True

    def _state(self):
        """idle | active | complete | error — mirrors progress section state."""
        return self.progress._state if hasattr(self, "progress") else "idle"

    def _on_primary_clicked(self):
        state = self._state()
        if state == "complete":
            self._open_folder()
        elif state == "idle":
            self._start_download()

    def _on_cancel_clicked(self):
        state = self._state()
        if state in ("downloading",):
            resp = QMessageBox.question(
                self, "Cancel download?",
                "Cancel this download? The partial file will be deleted.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if resp != QMessageBox.StandardButton.Yes:
                return
            if self.dl_thread and self.dl_thread.isRunning():
                self.dl_thread.stop()
            if self._dl_path and os.path.exists(self._dl_path):
                try:
                    os.remove(self._dl_path)
                except OSError:
                    pass
        self.close()

    def _start_download(self):
        filename = self.filename_edit.text().strip() or self._filename
        folder = self.save_dir_edit.text().strip() or self._save_dir
        os.makedirs(folder, exist_ok=True)

        # Resume keeps the existing partial's name; a fresh download picks a
        # unique one so it never clobbers an existing file.
        if self._resume and self._resume_from > 0:
            unique_name = filename
        else:
            base, ext = os.path.splitext(filename)
            unique_name, counter = filename, 1
            while os.path.exists(os.path.join(folder, unique_name)):
                unique_name = f"{base} ({counter}){ext}"
                counter += 1

        self._dl_path = os.path.join(folder, unique_name)
        self._display_name = unique_name
        self.progress.mark_active()
        self.progress.set_stage("Connecting…")
        self.primary_btn.setEnabled(False)

        self.download_started.emit(self._url, unique_name, folder)

        self.dl_thread = DownloadThread(
            self._url, unique_name, is_video=False, referer=self._referer,
            resume_from=(self._resume_from if self._resume else 0),
        )
        self.dl_thread.status.connect(self.progress.set_stage)
        self.dl_thread.progress.connect(self._on_progress)
        self.dl_thread.speed.connect(self._on_speed)
        self.dl_thread.downloaded.connect(self._on_downloaded)
        self.dl_thread.eta.connect(self._on_eta)
        self.dl_thread.name_finalized.connect(self._on_name_finalized)
        self.dl_thread.finished.connect(self._on_finished)
        self.dl_thread.start()

    def _on_name_finalized(self, filename, path):
        """Adopt the worker's authoritative on-disk name and folder.

        The worker only knows them once the response headers are in — the name
        can change (Content-Disposition, content-type sniffing, its own
        uniqueness pass) and the folder is always the category folder for the
        final extension, not whatever this dialog guessed at enqueue time.
        Without this sync _dl_path points at a file that isn't there, so Open
        Folder can't select anything and falls back to the wrong folder.
        """
        self._dl_path      = path
        self._display_name = filename
        if filename != self.filename_edit.text().strip():
            self.filename_edit.setText(filename)
        folder = os.path.dirname(path)
        if folder and folder != self.save_dir_edit.text().strip():
            self._save_dir = folder
            self.save_dir_edit.setText(folder)
            self.save_dir_edit.setCursorPosition(0)
        self.download_name_updated.emit(self._url, filename, path)

    def _on_progress(self, pct):
        self.progress.set_pct(pct)
        self.download_progress.emit(
            self._url, pct, self._last_size, self._last_speed, self._last_eta,
        )

    def _on_speed(self, s):
        self._last_speed = s
        self.progress.set_speed_text(s)

    def _on_downloaded(self, s):
        self._last_size = s
        self.progress.set_size_text(s)

    def _on_eta(self, s):
        self._last_eta = s
        self.progress.set_eta_text(s)

    def _on_finished(self, msg):
        if msg == "Finished":
            self.progress.mark_complete()
            # Swap the in-flight footer (Cancel / Download) for the post-finish
            # set (Open File / Open Folder / Close), matching Stream + YouTube.
            self.cancel_btn.setVisible(False)
            self.primary_btn.setVisible(False)
            self.open_folder_btn.setVisible(True)
            self.open_file_btn.setVisible(True)
            self.close_btn.setVisible(True)
        else:
            self.progress.mark_error(f"Status: {msg}")
            self.primary_btn.setText("Retry")
            self.primary_btn.setStyleSheet(_dialog_btn_qss(self.theme, "primaryGreen"))
            self.primary_btn.setEnabled(True)
            self.primary_btn.clicked.disconnect()
            self.primary_btn.clicked.connect(self._retry)
        self.download_finished.emit(self._url, msg)

    def _retry(self):
        # Reset progress state and reconnect the primary button to start.
        self.progress.mark_idle()
        self.primary_btn.setText("Download")
        self.primary_btn.setStyleSheet(_dialog_btn_qss(self.theme, "primaryGreen"))
        self.primary_btn.clicked.disconnect()
        self.primary_btn.clicked.connect(self._on_primary_clicked)
        self._start_download()

    def _open_folder(self):
        self._open_downloaded_folder()

    def _open_downloaded_file(self):
        path = getattr(self, '_dl_path', '')
        if path and os.path.exists(path):
            open_path(path)
        elif path:
            open_and_select(path)
        self.close()

    def _open_downloaded_folder(self):
        path = getattr(self, '_dl_path', '')
        if path:
            open_and_select(path)
        else:
            folder = self.save_dir_edit.text().strip()
            if folder and os.path.isdir(folder):
                open_path(folder)
        self.close()


# ── Variant C sidebar hero card ──────────────────────────────────────────────
class StatusSwitch(QWidget):
    """All | Unfinished | Finished switch between the search box and the URL field
    (11/17, IDM's Unfinished / Finished folders as a three-way switch). Framed like the
    fields; the chosen segment is a glossy blue capsule. Emits changed(index)."""
    changed = pyqtSignal(int)
    LABELS = ("All", "Unfinished", "Finished")
    H = 36

    def __init__(self, parent=None):
        super().__init__(parent)
        self._index = 0
        self._counts = [0, 0, 0]
        self._dark = False
        self._hover = -1
        self._f_label = QFont("Segoe UI"); self._f_label.setPixelSize(13); self._f_label.setWeight(QFont.Weight.Medium)
        self._f_count = QFont("Segoe UI"); self._f_count.setPixelSize(12); self._f_count.setWeight(QFont.Weight.DemiBold)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setToolTip("Show\nAll downloads, only unfinished ones, or only finished ones")
        self._relayout()

    def index(self):
        return self._index

    def set_index(self, i):
        if i != self._index and 0 <= i < 3:
            self._index = i
            self.update()
            self.changed.emit(i)

    def set_counts(self, total, unfinished, finished):
        new = [total, unfinished, finished]
        if new != self._counts:
            self._counts = new
            self._relayout()

    def set_dark(self, dark):
        self._dark = bool(dark)
        self.update()

    def _relayout(self):
        fl, fc = QFontMetrics(self._f_label), QFontMetrics(self._f_count)
        self._cells = []
        x = 3
        for lab, n in zip(self.LABELS, self._counts):
            w = fl.horizontalAdvance(lab) + 6 + fc.horizontalAdvance(str(n)) + 30
            self._cells.append((x, w))
            x += w
        self.setFixedSize(x + 3, self.H)
        self.update()

    def _cell_at(self, x):
        for i, (cx, w) in enumerate(self._cells):
            if cx <= x < cx + w:
                return i
        return -1

    def mouseMoveEvent(self, e):
        h = self._cell_at(e.position().x())
        if h != self._hover:
            self._hover = h
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            i = self._cell_at(e.position().x())
            if i >= 0:
                self.set_index(i)

    def paintEvent(self, _event):
        d = self._dark
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        AL = Qt.AlignmentFlag

        def rr(r, rad):
            pa = QPainterPath(); pa.addRoundedRect(r, rad, rad); return pa

        def vg(top, bot, *stops):
            g = QLinearGradient(0, top, 0, bot)
            for o, c in stops:
                g.setColorAt(o, QColor(c))
            return QBrush(g)
        fr = QRectF(1, 1, self.width() - 2, self.height() - 2)
        p.setPen(QPen(QColor("#475a78" if d else "#a3afbf"), 2))
        p.setBrush(vg(0, self.height(), (0, "#243044" if d else "#ffffff"), (1, "#1b2536" if d else "#eef2f7")))
        p.drawPath(rr(fr, 10))
        fl, fc = QFontMetrics(self._f_label), QFontMetrics(self._f_count)
        for i, (x, w) in enumerate(self._cells):
            sel = (i == self._index)
            cell = QRectF(x, 0, w, self.height())
            if sel:
                cap = cell.adjusted(1, 4, -1, -4)
                p.setPen(QPen(QColor("#145a97"), 1))
                p.setBrush(vg(cap.top(), cap.bottom(), (0, "#8fd3fa"), (.5, "#2b8fdd"), (1, "#1766ab")))
                p.drawPath(rr(cap, 7))
                p.fillPath(rr(QRectF(cap.left() + 3, cap.top() + 2, cap.width() - 6, cap.height() * .4), 5),
                           QColor(255, 255, 255, 70))
            elif i == self._hover:
                p.fillPath(rr(cell.adjusted(1, 4, -1, -4), 7), QColor(92, 184, 242, 40) if d else QColor(43, 143, 221, 26))
            if i > 0 and not sel and (i - 1) != self._index:
                p.setPen(QPen(QColor("#3b4b66" if d else "#d5dbe4"), 1))
                p.drawLine(QPointF(x + .5, 9), QPointF(x + .5, self.height() - 9))
            lab, n = self.LABELS[i], str(self._counts[i])
            lw, nw = fl.horizontalAdvance(lab), fc.horizontalAdvance(n)
            tx = x + (w - lw - 6 - nw) / 2
            # Label and count share ONE baseline (centring each font's own box put the
            # smaller count visibly lower than the label).
            base_y = (self.height() + fl.ascent() - fl.descent()) / 2.0
            p.setFont(self._f_label)
            p.setPen(QColor("#ffffff") if sel else QColor("#e2e8f0" if d else "#0f172a"))
            p.drawText(QPointF(tx, base_y), lab)
            p.setFont(self._f_count)
            p.setPen(QColor("#dbeeff") if sel else QColor("#94a3b8"))
            p.drawText(QPointF(tx + lw + 6, base_y), n)
        p.end()


class GlassPane(QWidget):
    """Background pane of the "blue glass" look (11/17): a soft vertical gradient with
    painted drop shadows under the widgets registered via add_card(), so every widget
    reads as its own card. kind="side" also draws the divider on its right edge.
    Shadows are painted here (only when the pane repaints) instead of using
    QGraphicsDropShadowEffect, which re-renders the whole child on every update."""
    COLORS = {            # (top, bottom, divider, divider highlight)
        ("page", False): ("#dce8f6", "#c9d8ea", None, None),
        ("page", True):  ("#101a2c", "#0b1220", None, None),
        ("side", False): ("#eef4fb", "#dfe9f5", "#9db1c9", "#ffffff"),
        ("side", True):  ("#1c2638", "#141c2b", "#2c3a52", None),
        # 11/17: Tj kept the glass look for the right pane only; the sidebar is flat again
        ("plain", False): ("#ffffff", "#ffffff", None, None),
        ("plain", True):  ("#1e293b", "#1e293b", None, None),
        # 11/17 sidebar pick "tint + glass details": lighter than the page, no cards
        ("tint", False): ("#f6f9fd", "#e8f0f9", "#9db1c9", "#ffffff"),
        ("tint", True):  ("#1c2638", "#141c2b", "#2c3a52", None),
    }

    def __init__(self, kind="page", parent=None):
        super().__init__(parent)
        self._kind = kind
        self._dark = False
        self._cards = []          # (widget, radius, strength)

    def add_card(self, widget, radius, strength=7):
        self._cards.append((widget, radius, strength))
        widget.installEventFilter(self)

    def eventFilter(self, obj, ev):
        # A card moved / resized / appeared: its painted shadow is in the old place.
        # Qt only repaints the area the card itself uncovers, which left stale shadow
        # patches (e.g. beside the status switch when its counts changed its width).
        if ev.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            self.update()
        return False

    def set_dark(self, dark):
        self._dark = bool(dark)
        self.update()

    def color_at(self, y):
        """Background colour at pane y (used by the list frame for its corner slivers)."""
        top, bot = (QColor(c) for c in self.COLORS[(self._kind, self._dark)][:2])
        f = min(1.0, max(0.0, y / max(1, self.height())))
        return QColor(round(top.red() + (bot.red() - top.red()) * f),
                      round(top.green() + (bot.green() - top.green()) * f),
                      round(top.blue() + (bot.blue() - top.blue()) * f))

    def paintEvent(self, _event):
        top, bot, div, div_hl = self.COLORS[(self._kind, self._dark)]
        p = QPainter(self)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, QColor(top)); g.setColorAt(1, QColor(bot))
        p.fillRect(self.rect(), QBrush(g))
        if div:
            x = self.width() - 0.5
            if div_hl:
                p.setPen(QPen(QColor(div_hl), 1)); p.drawLine(QPointF(x - 1, 0), QPointF(x - 1, self.height()))
            p.setPen(QPen(QColor(div), 1)); p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for w, rad, strength in self._cards:
            if not w.isVisibleTo(self):
                continue
            r = QRectF(QRect(w.mapTo(self, QPoint(0, 0)), w.size()))
            alpha = strength + (5 if self._dark else 0)
            for i in range(7, 0, -1):
                pa = QPainterPath()
                pa.addRoundedRect(r.adjusted(-i + 1, -i + 3, i - 1, i + 1), rad + i, rad + i)
                p.fillPath(pa, QColor(8, 20, 45, alpha))
        p.end()


class ListFrameOverlay(QWidget):
    """Draws the download list's frame ON TOP of the table (11/14): a visible 1px border
    with four rounded corners. The table's viewport/header/scrollbar are square, so the
    overlay also fills the four corner slivers outside the rounded rect with the page
    colour. Mouse-transparent; follows the table's size via an event filter."""

    RADIUS = 10

    def __init__(self, table):
        super().__init__(table)
        self._table = table
        self._page = QColor("#f4f7fb")
        self._edge = QColor("#b4bfcd")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        table.installEventFilter(self)
        # The scrollbars live in container widgets that Qt shows/raises whenever a bar
        # appears; watch them too, or they end up stacked above the frame and hide it.
        self._watched = [table]
        for bar in (table.verticalScrollBar(), table.horizontalScrollBar()):
            for w in (bar, bar.parentWidget()):
                if w is not None and w is not table and w not in self._watched:
                    w.installEventFilter(self)
                    self._watched.append(w)
        self.setGeometry(table.rect())
        self.show()
        self.raise_()
        QTimer.singleShot(0, self._sync)

    def _sync(self):
        self.setGeometry(self._table.rect())
        self.raise_()
        self._queue_backdrop()

    # The corner slivers must show exactly what is behind the list (page gradient AND
    # the list's own painted shadow) — a flat page colour left light notches in the
    # shadow. So copy those pixels from the GlassPane whenever the geometry changes.
    def set_backdrop(self, pane):
        self._pane = pane
        self._queue_backdrop()

    def _queue_backdrop(self):
        if getattr(self, "_pane", None) is not None and not getattr(self, "_backdrop_pending", False):
            self._backdrop_pending = True
            QTimer.singleShot(0, self._refresh_backdrop)

    def _refresh_backdrop(self):
        self._backdrop_pending = False
        pane = getattr(self, "_pane", None)
        if pane is None or self.width() <= 0 or self.height() <= 0 or not self._table.isVisibleTo(pane):
            return
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(0, 0, 0, 0))
        src = QRect(self._table.mapTo(pane, QPoint(0, 0)), self.size())
        pane.render(pm, QPoint(0, 0), QRegion(src), QWidget.RenderFlag.DrawWindowBackground)
        self._backdrop = pm
        self.update()

    def set_colors(self, page, edge, page_bottom=None):
        self._page, self._edge = QColor(page), QColor(edge)
        self._page_bottom = QColor(page_bottom) if page_bottom is not None else QColor(page)
        self._queue_backdrop()
        self.update()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.ZOrderChange):
            if obj is self._table:
                self._sync()
            else:
                QTimer.singleShot(0, self._sync)   # after Qt has finished raising the bar
        return False

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        full = QPainterPath()
        full.addRect(QRectF(self.rect()))
        inner = QPainterPath()
        inner.addRoundedRect(QRectF(self.rect()), self.RADIUS, self.RADIUS)
        # Cover up to the MIDDLE of the border line: stopping at its outer edge left a
        # ring of half-covered pixels where the white table showed through (light smudge
        # on the corners only). The border is stroked on top and hides the seam.
        cover = QPainterPath()
        cover.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                             self.RADIUS - 0.5, self.RADIUS - 0.5)
        slivers = full.subtracted(cover)
        backdrop = getattr(self, "_backdrop", None)
        if backdrop is not None and backdrop.size() == self.size() * self.devicePixelRatioF():
            p.save(); p.setClipPath(slivers); p.drawPixmap(0, 0, backdrop); p.restore()
        else:
            half = QPainterPath(); half.addRect(QRectF(0, 0, self.width(), self.height() / 2))
            p.fillPath(slivers.intersected(half), self._page)
            p.fillPath(slivers.subtracted(half), getattr(self, "_page_bottom", self._page))
        p.setPen(QPen(self._edge, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                          self.RADIUS - 0.5, self.RADIUS - 0.5)
        p.end()


def _field_glyph_paint(p, kind, cx, cy):
    """Paint one small skeuomorphic field glyph centred on (cx, cy), ~18 px box."""
    def pen(c, w):
        q = QPen(QColor(c), w)
        q.setCapStyle(Qt.PenCapStyle.RoundCap)
        q.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return q
    if kind == "search":
        p.setPen(pen("#3b2a1a", 4.2)); p.drawLine(QPointF(cx + 3.2, cy + 3.2), QPointF(cx + 7.4, cy + 7.4))
        p.setPen(pen("#b9793a", 2.4)); p.drawLine(QPointF(cx + 3.6, cy + 3.6), QPointF(cx + 7.2, cy + 7.2))
        g = QRadialGradient(cx - 3, cy - 3.5, 8)
        g.setColorAt(0, QColor("#ffffff")); g.setColorAt(0.6, QColor("#bfe6fb")); g.setColorAt(1, QColor("#6fb9e6"))
        p.setPen(pen("#5b6676", 1.8)); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(cx - 1.5, cy - 1.5), 5.6, 5.6)
        p.setPen(pen("#ffffff", 1.2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawArc(QRectF(cx - 5, cy - 5, 6, 6), 100 * 16, 70 * 16)
    elif kind == "globe":
        r = 7.6
        g = QRadialGradient(cx - 2.6, cy - 3, r * 1.7)
        g.setColorAt(0, QColor("#c9ecff")); g.setColorAt(0.45, QColor("#3ba3ea")); g.setColorAt(1, QColor("#0f4f96"))
        p.setPen(pen("#0c3f78", 1.1)); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(cx, cy), r, r)
        p.setPen(pen("#eaf6ff", 0.9)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r * 0.45, r - 0.6)
        p.drawLine(QPointF(cx - r + 0.8, cy), QPointF(cx + r - 0.8, cy))
        p.drawArc(QRectF(cx - r * 0.86, cy - r * 0.95, r * 1.72, r * 0.9), 200 * 16, 140 * 16)
        p.drawArc(QRectF(cx - r * 0.86, cy + r * 0.05, r * 1.72, r * 0.9), 20 * 16, 140 * 16)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 110))
        p.drawEllipse(QPointF(cx - 2.4, cy - 3.6), 2.8, 1.5)
    elif kind == "chain":
        # Two plain, thick oval links along one diagonal; no inner outline (it turned
        # jagged at 16 px). Left link is darker and crosses over the right one once.
        def _link(dx, colour):
            p.save(); p.translate(cx, cy); p.rotate(-38); p.translate(dx, 0)
            p.setPen(pen(colour, 2.7)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(-5.6, -3.3, 11.2, 6.6), 3.3, 3.3)
            p.restore()
        _link(3.7, "#8b97a8")
        _link(-3.7, "#4b596d")
        p.save(); p.translate(cx, cy); p.rotate(-38); p.translate(3.7, 0)
        p.setPen(pen("#8b97a8", 2.7)); p.drawLine(QPointF(-4.2, 3.3), QPointF(-1.2, 3.3))
        p.restore()
    elif kind == "window":
        r = QRectF(cx - 8, cy - 6.5, 16, 13)
        path = QPainterPath(); path.addRoundedRect(r, 2.2, 2.2)
        p.setPen(pen("#1e3a8a", 1.1)); p.setBrush(QColor("#ffffff")); p.drawPath(path)
        g = QLinearGradient(0, r.top(), 0, r.top() + 4.5); g.setColorAt(0, QColor("#7db7fb")); g.setColorAt(1, QColor("#1d4ed8"))
        bar = QPainterPath(); bar.addRoundedRect(QRectF(r.left() + 0.6, r.top() + 0.6, r.width() - 1.2, 4.2), 1.6, 1.6)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(g)); p.drawPath(bar)
        p.setBrush(QColor("#e8eef6")); p.drawRoundedRect(QRectF(r.left() + 2, r.top() + 6.4, r.width() - 4, 2.6), 1.2, 1.2)
        p.setBrush(QColor("#94a3b8")); p.drawRect(QRectF(r.left() + 2, r.top() + 10, 8, 1.1))
    elif kind == "clear":
        g = QLinearGradient(0, cy - 7, 0, cy + 7); g.setColorAt(0, QColor("#cbd5e1")); g.setColorAt(1, QColor("#8492a6"))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(cx, cy), 7, 7)
        p.setPen(pen("#ffffff", 1.7))
        p.drawLine(QPointF(cx - 2.6, cy - 2.6), QPointF(cx + 2.6, cy + 2.6))
        p.drawLine(QPointF(cx + 2.6, cy - 2.6), QPointF(cx - 2.6, cy + 2.6))


def _field_glyph_icon(kind, box=20, size=16):
    """QIcon of a field glyph. QLineEdit draws action icons at 16 px, so render exactly
    16 px (and a 32 px @2x) straight from the vector paint code — letting Qt shrink a
    big pixmap made the thin strokes jagged."""
    icon = QIcon()
    for dpr in (1, 2):
        pm = QPixmap(size * dpr, size * dpr)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(size * dpr / box, size * dpr / box)
        _field_glyph_paint(p, kind, box / 2.0, box / 2.0)
        p.end()
        pm.setDevicePixelRatio(dpr)
        icon.addPixmap(pm)
    return icon


URL_FIELD_GLYPH = "chain"      # "globe" | "chain" | "window"  (11/15: Tj disliked the paperclip-like link)


class UrlActionButton(QPushButton):
    """Glossy rounded-rectangle button inside the URL field: grey "Paste" while the field is empty,
    green "Download" once it holds text. Keeps itself pinned to the field's right edge."""

    def __init__(self, field):
        super().__init__(field)
        self._field = field
        self._mode = "paste"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        field.installEventFilter(self)
        field.textChanged.connect(self._sync)
        self._sync()

    def mode(self):
        return self._mode

    def _sync(self, *_):
        self._mode = "download" if self._field.text().strip() else "paste"
        w = 84 if self._mode == "download" else 70
        h = max(18, self._field.height() - 10)
        self.setFixedSize(w, h)
        self.move(self._field.width() - w - 5, (self._field.height() - h) // 2)
        self._field.setTextMargins(0, 0, w + 6, 0)
        self.setToolTip("Start downloading this link" if self._mode == "download"
                        else "Paste the link from the clipboard")
        self.update()

    def eventFilter(self, obj, ev):
        if obj is self._field and ev.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._sync()
        return False

    def enterEvent(self, ev):
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        light, base = ("#86efac", "#16a34a") if self._mode == "download" else ("#e2e8f0", "#8492a6")
        base_c = QColor(base)
        if self.isDown():
            light, base_c = base, base_c.darker(115)
        elif self.underMouse():
            light, base_c = QColor(light).lighter(108).name(), base_c.lighter(110)
        r = QRectF(0, 0, self.width(), self.height())
        rad = 7.0          # rounded rectangle (11/17), same rounding as the status switch segment
        body = QPainterPath()
        body.addRoundedRect(r, rad, rad)
        g = QLinearGradient(0, 0, 0, r.height())
        g.setColorAt(0, QColor(light)); g.setColorAt(0.5, base_c); g.setColorAt(1, base_c.darker(125))
        p.fillPath(body, QBrush(g))
        gloss = QPainterPath()
        gloss.addRoundedRect(QRectF(2, 1.5, r.width() - 4, r.height() * 0.42), rad, rad)
        p.fillPath(gloss, QColor(255, 255, 255, 85))
        p.setPen(QPen(base_c.darker(150), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        edge = QPainterPath()
        edge.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)
        p.drawPath(edge)
        f = QFont(IDM_FONT_FAMILY); f.setPixelSize(12); f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        label = "Download" if self._mode == "download" else "Paste"
        al = int(Qt.AlignmentFlag.AlignCenter)
        p.setPen(QColor(0, 0, 0, 70)); p.drawText(r.translated(0, 0.8), al, label)
        p.setPen(QColor("#ffffff")); p.drawText(r, al, label)
        p.end()


class FooterBar(QWidget):
    """Footer under the download list (11/14 "framed bar"): bordered rounded strip that
    matches the list frame, with glossy status dots + counts painted on the left
    (downloading / completed / missing / total). The speed/ETA chip is a normal child
    widget laid out on the right."""

    _BLUE = ("#8fd3fa", "#1d7fd1")
    _GREEN = ("#86efac", "#16a34a")
    _RED = ("#fca5a5", "#dc2626")
    _GREY = ("#cbd5e1", "#64748b")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dark = False
        self._counts = None      # (active, completed, missing, total)
        self.setFixedHeight(28)

    def set_dark(self, dark):
        self.dark = dark
        self.update()

    def set_counts(self, active, completed, missing, total):
        counts = (active, completed, missing, total)
        if counts != self._counts:
            self._counts = counts
            self.update()

    @staticmethod
    def _font(px, weight=QFont.Weight.Normal):
        f = QFont(IDM_FONT_FAMILY)
        f.setPixelSize(px)
        f.setWeight(weight)
        return f

    @staticmethod
    def _ball(p, cx, cy, r, light, base, glyph):
        g = QRadialGradient(cx - r * 0.3, cy - r * 0.4, r * 1.5)
        g.setColorAt(0, QColor(light))
        g.setColorAt(1, QColor(base))
        p.setPen(QPen(QColor(base).darker(130), 1))
        p.setBrush(QBrush(g))
        p.drawEllipse(QPointF(cx, cy), r, r)
        pen = QPen(QColor("#ffffff"), 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if glyph == "tick":
            p.drawPolyline([QPointF(cx - 3.2, cy + 0.2), QPointF(cx - 0.9, cy + 2.6), QPointF(cx + 3.3, cy - 2.4)])
        elif glyph == "down":
            p.drawLine(QPointF(cx, cy - 3.2), QPointF(cx, cy + 2.6))
            p.drawPolyline([QPointF(cx - 2.8, cy), QPointF(cx, cy + 3), QPointF(cx + 2.8, cy)])
        elif glyph == "bang":
            p.drawLine(QPointF(cx, cy - 3.2), QPointF(cx, cy + 0.6))
            p.drawPoint(QPointF(cx, cy + 3.2))
        else:
            for dy in (-2.6, 0, 2.6):
                p.drawLine(QPointF(cx - 2.8, cy + dy), QPointF(cx + 2.8, cy + dy))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 90))
        p.drawEllipse(QPointF(cx - r * 0.25, cy - r * 0.45), r * 0.5, r * 0.28)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = self.width(), self.height()
        r = QRectF(0.5, 0.5, w - 1, h - 1)
        path = QPainterPath()
        path.addRoundedRect(r, 9, 9)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor("#1e293b" if self.dark else "#ffffff"))
        g.setColorAt(1, QColor("#182235" if self.dark else "#f1f5f9"))
        p.fillPath(path, QBrush(g))
        p.setPen(QPen(QColor("#3b4b66" if self.dark else "#b4bfcd"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        text = QColor("#e2e8f0" if self.dark else "#0f172a")
        muted = QColor("#94a3b8" if self.dark else "#64748b")
        sep = QColor("#334155" if self.dark else "#d5dbe4")
        num_font = self._font(12, QFont.Weight.DemiBold)
        lab_font = self._font(12)
        base_y = h / 2.0 + 4.5
        x = 14.0
        if self._counts is None:
            p.setFont(lab_font)
            p.setPen(muted)
            p.drawText(QPointF(x, base_y), "Ready")
            p.end()
            return
        active, completed, missing, total = self._counts
        items = []
        if active:
            items.append((self._BLUE, "down", active, "downloading"))
        items.append((self._GREEN, "tick", completed, "completed"))
        if missing:
            items.append((self._RED, "bang", missing, "missing"))
        items.append((self._GREY, "list", total, "total"))
        for i, (col, glyph, n, label) in enumerate(items):
            if i:
                p.setPen(QPen(sep, 1))
                p.drawLine(QPointF(x, 7), QPointF(x, h - 7))
                x += 12
            self._ball(p, x + 7, h / 2.0, 6.5, col[0], col[1], glyph)
            x += 19
            num = str(n)
            p.setFont(num_font)
            p.setPen(text)
            p.drawText(QPointF(x, base_y), num)
            x += QFontMetrics(num_font).horizontalAdvance(num) + 4
            p.setFont(lab_font)
            p.setPen(muted)
            p.drawText(QPointF(x, base_y), label)
            x += QFontMetrics(lab_font).horizontalAdvance(label) + 12
        p.end()


class StorageDriveTile(QWidget):
    """Sidebar storage widget (11/14 layout, Tj's sketch): 3D drive on the left; beside it
    one left-aligned column: "Drive Storage", glass usage bar, "X GB free of Y GB".
    Bar is blue, amber under 25% free, red under 10% free; the drive LED follows."""

    LOW_FREE = 0.10
    WARN_FREE = 0.25
    PAD = 12          # inner padding of the card on every side
    ICON_W, ICON_H = 46, 35
    BAR_H = 15
    HEIGHT = 82

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dark = False
        self.used = self.total = self.free = 0.0
        self.setFixedHeight(self.HEIGHT)

    def set_usage(self, used_gb, total_gb, free_gb):
        self.used, self.total, self.free = used_gb, total_gb, free_gb
        pct = (used_gb / total_gb * 100) if total_gb else 0
        self.setToolTip(f"Drive holding your Downloads folder\n"
                        f"{used_gb:.1f} GB used ({pct:.0f}%) · {free_gb:.1f} GB free · {total_gb:.0f} GB total")
        self.update()

    def set_dark(self, dark):
        self.dark = dark
        self.update()

    @staticmethod
    def _font(px, weight=QFont.Weight.Normal):
        f = QFont(IDM_FONT_FAMILY)
        f.setPixelSize(px)
        f.setWeight(weight)
        return f

    @staticmethod
    def _vgrad(top, bottom, *stops):
        g = QLinearGradient(0, top, 0, bottom)
        for off, col in stops:
            g.setColorAt(off, QColor(col))
        return QBrush(g)

    def _state_colors(self):
        """(base, light) bar colours for the current free fraction."""
        frac_free = (self.free / self.total) if self.total else 1.0
        if frac_free < self.LOW_FREE:
            return "#dc2626", "#f87171"
        if frac_free < self.WARN_FREE:
            return "#d97706", "#fbbf24"
        return "#1d7fd1", "#5cc0f5"

    def _paint_drive_icon(self, p, x, y, w, h, led):
        """Brushed-metal external drive, 3/4 front view, with a status LED."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawRoundedRect(QRectF(x + 1, y + h - 3, w - 2, 5), 2.5, 2.5)
        top = QPainterPath()
        top.moveTo(x + w * 0.12, y)
        top.lineTo(x + w * 0.88, y)
        top.lineTo(x + w, y + h * 0.42)
        top.lineTo(x, y + h * 0.42)
        top.closeSubpath()
        p.fillPath(top, self._vgrad(y, y + h * 0.42, (0, "#f8fafc"), (1, "#cbd5e1")))
        p.setPen(QPen(QColor("#64748b"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(top)
        front = QPainterPath()
        front.addRoundedRect(QRectF(x, y + h * 0.42, w, h * 0.52), 2.5, 2.5)
        p.fillPath(front, self._vgrad(y + h * 0.42, y + h * 0.94,
                                      (0, "#e5e7eb"), (0.5, "#b6bec9"), (1, "#8b95a3")))
        p.drawPath(front)
        p.setPen(QPen(QColor(255, 255, 255, 170), 1))
        p.drawLine(QPointF(x + 2, y + h * 0.42 + 1.5), QPointF(x + w - 2, y + h * 0.42 + 1.5))
        p.setPen(QPen(QColor("#5b6472"), 1))
        for i in range(4):
            p.drawLine(QPointF(x + 5 + i * 3, y + h * 0.6), QPointF(x + 5 + i * 3, y + h * 0.8))
        c = QColor(led)
        cx, cy = x + w - 7, y + h * 0.7
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c.red(), c.green(), c.blue(), 70))
        p.drawEllipse(QPointF(cx, cy), 4, 4)
        p.setBrush(c)
        p.drawEllipse(QPointF(cx, cy), 2.2, 2.2)
        p.setBrush(QColor(255, 255, 255, 200))
        p.drawEllipse(QPointF(cx - 0.6, cy - 0.7), 0.8, 0.8)

    def _paint_bar(self, p, r, frac, base, light):
        rad = 3
        track = QPainterPath()
        track.addRoundedRect(r, rad, rad)
        p.fillPath(track, self._vgrad(r.top(), r.bottom(),
                                      (0, "#1e293b" if self.dark else "#cfd6df"),
                                      (1, "#334155" if self.dark else "#f1f5f9")))
        if frac > 0:
            fw = max(r.height(), (r.width() - 2) * min(1.0, frac))
            f = QRectF(r.left() + 1, r.top() + 1, fw, r.height() - 2)
            fill = QPainterPath()
            fill.addRoundedRect(f, rad - 1, rad - 1)
            p.fillPath(fill, self._vgrad(f.top(), f.bottom(), (0, light), (0.5, base),
                                         (1, QColor(base).darker(125).name())))
            gloss = QPainterPath()
            gloss.addRoundedRect(QRectF(f.left() + 2, f.top() + 1, f.width() - 4, f.height() * 0.38), rad, rad)
            p.fillPath(gloss, QColor(255, 255, 255, 95))
        p.setPen(QPen(QColor("#64748b" if self.dark else "#8a94a3"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(track)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        text = QColor("#e2e8f0" if self.dark else "#0f172a")
        muted = QColor("#94a3b8" if self.dark else "#64748b")
        h = self.height()

        # Own card, so it reads as a separate compartment from the category list
        card = QRectF(0.5, 0.5, self.width() - 1, h - 1)
        card_path = QPainterPath()
        card_path.addRoundedRect(card, 12, 12)
        if self.dark:
            p.fillPath(card_path, self._vgrad(0, h, (0, "#2a3850"), (1, "#1a2434")))
            p.setPen(QPen(QColor("#34435c"), 1))
        else:
            p.fillPath(card_path, self._vgrad(0, h, (0, "#ffffff"), (1, "#e3ecf6")))
            p.setPen(QPen(QColor("#9db1c9"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(card_path)

        base, light = self._state_colors()
        frac_free = (self.free / self.total) if self.total else 1.0
        led = base if frac_free < self.WARN_FREE else "#22c55e"
        pad = self.PAD

        # Drive on the left, centred against the whole text/bar column
        self._paint_drive_icon(p, pad, (h - self.ICON_H) / 2.0 - 1, self.ICON_W, self.ICON_H, led)

        # One column: title / bar / free-of-total, all sharing the same left edge
        left = pad + self.ICON_W + 12
        width = max(0.0, self.width() - pad - left)
        align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        p.setFont(self._font(12, QFont.Weight.DemiBold))
        p.setPen(text)
        p.drawText(QRectF(left, 11, width, 18), align, "Drive Storage")
        frac = (self.used / self.total) if self.total else 0.0
        self._paint_bar(p, QRectF(left, 33, width, self.BAR_H), frac, base, light)
        p.setFont(self._font(11))
        p.setPen(muted)
        label = f"{self.free:.1f} GB free of {self.total:.0f} GB" if self.total else "—"
        p.drawText(QRectF(left, 52, width, 16), align, label)
        p.end()


class _HeroBarColumn(QWidget):
    """One clickable day-column in the hero card's 7-bar week chart."""
    def __init__(self, hero, idx):
        super().__init__(hero)
        self._hero = hero
        self._idx = idx
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(58)  # bar(42) + gap(4) + label(~12)
        self.setMinimumWidth(16)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self._hero.set_selected(self._idx)
        super().mousePressEvent(ev)

    def paintEvent(self, ev):
        from PyQt6.QtGui import QFont as _QFont
        day = self._hero._days[self._idx] if self._idx < len(self._hero._days) else None
        if day is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        bar_area_h = 42
        gap = 4
        label_h = h - bar_area_h - gap
        is_sel = (self._idx == self._hero._selected_idx)
        is_today = day["is_today"]
        # Column background tint when selected
        if is_sel:
            col_path = QPainterPath()
            col_path.addRoundedRect(QRectF(0, 0, w, bar_area_h + gap + label_h), 6, 6)
            p.fillPath(col_path, QColor(96, 165, 250, int(0.12 * 255)))
        # Bar geometry
        v = max(0.0, min(1.0, float(day.get("v", 0.0))))
        bar_h = max(3, int(round(bar_area_h * v))) if v > 0 else 3
        bar_w = max(6, w - 6)
        bar_x = (w - bar_w) // 2
        bar_y = bar_area_h - bar_h
        bar_rect = QRectF(bar_x, bar_y, bar_w, bar_h)
        bar_path = QPainterPath()
        bar_path.addRoundedRect(bar_rect, 2, 2)
        if is_sel:
            grad = QLinearGradient(0, bar_y, 0, bar_y + bar_h)
            grad.setColorAt(0.0, QColor("#60a5fa"))
            grad.setColorAt(1.0, QColor("#2563eb"))
            # Glow
            for i, alpha in ((4, 30), (2, 70)):
                glow = QPainterPath()
                glow.addRoundedRect(bar_rect.adjusted(-i, -i, i, i), 4, 4)
                p.fillPath(glow, QColor(59, 130, 246, alpha))
            p.fillPath(bar_path, QBrush(grad))
        elif is_today:
            p.fillPath(bar_path, QColor(96, 165, 250, int(0.45 * 255)))
        else:
            p.fillPath(bar_path, QColor(255, 255, 255, int(0.18 * 255)))
        # Day label
        if is_sel:
            label_color = QColor("#60a5fa")
            weight = QFont.Weight.ExtraBold
        elif is_today:
            label_color = QColor("#cbd5e1")
            weight = QFont.Weight.Medium
        else:
            label_color = QColor("#64748b")
            weight = QFont.Weight.Medium
        font = _QFont(self._hero._font_family)
        font.setPointSizeF(7.5)
        font.setWeight(weight)
        p.setFont(font)
        p.setPen(label_color)
        from PyQt6.QtCore import QRectF as _QRectF
        p.drawText(_QRectF(0, bar_area_h + gap, w, label_h),
                   int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
                   day["label"])
        p.end()


class _SidebarHeroCard(QWidget):
    """Variant C dashboard hero card: gradient bg + orb + day stats + week chart."""
    def __init__(self, parent=None, font_family="IBM Plex Sans", mono_family="IBM Plex Mono",
                 bolt_svg_path=None):
        super().__init__(parent)
        self.setObjectName("heroCard")
        self._font_family = font_family
        self._mono_family = mono_family
        self._bolt_path = bolt_svg_path
        self._days = []
        self._selected_idx = 6
        self.setMinimumHeight(220)
        self._build()

    def _build(self):
        from PyQt6.QtWidgets import QGridLayout
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 14)
        outer.setSpacing(0)

        # Header: bolt + day label + date
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(6)
        self._bolt_lbl = QLabel()
        self._bolt_lbl.setFixedSize(12, 12)
        self._bolt_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if self._bolt_path and os.path.exists(self._bolt_path):
            try:
                self._bolt_lbl.setPixmap(_render_svg_pixmap(self._bolt_path, 12))
            except Exception:
                pass
        hdr.addWidget(self._bolt_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self._day_lbl = QLabel("TODAY")
        self._day_lbl.setStyleSheet(
            f"color:#cbd5e1; font-family:'{self._font_family}'; font-size:10px;"
            "font-weight:800; letter-spacing:1.2px; background:transparent;"
        )
        hdr.addWidget(self._day_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr.addStretch()
        self._date_lbl = QLabel("")
        self._date_lbl.setStyleSheet(
            f"color:#64748b; font-family:'{self._mono_family}'; font-size:10px;"
            "background:transparent;"
        )
        hdr.addWidget(self._date_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(hdr)
        outer.addSpacing(10)

        # Big number
        self._big_lbl = QLabel("0.00")
        self._big_lbl.setTextFormat(Qt.TextFormat.RichText)
        self._big_lbl.setStyleSheet("background:transparent;")
        outer.addWidget(self._big_lbl)
        outer.addSpacing(12)

        # 3-stat grid
        stats_row = QHBoxLayout()
        stats_row.setContentsMargins(0, 0, 0, 0)
        stats_row.setSpacing(5)
        self._stat_cells = []
        self._stat_value_lbls = []
        for label_text in ("FILES", "ACTIVE", "UPTIME"):
            cell = QWidget()
            cell.setObjectName("heroStatCell")
            cell.setStyleSheet("""
                QWidget#heroStatCell {
                    background: rgba(255,255,255,0.06);
                    border: 1px solid rgba(255,255,255,0.08);
                    border-radius: 8px;
                }
            """)
            cv = QVBoxLayout(cell)
            cv.setContentsMargins(3, 7, 3, 7)
            cv.setSpacing(2)
            lbl = QLabel(label_text)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(
                f"color:#94a3b8; font-family:'{self._font_family}'; font-size:8px;"
                "font-weight:700; letter-spacing:0.8px; background:transparent;"
                "border: none;"
            )
            val = QLabel("—")
            val.setAlignment(Qt.AlignmentFlag.AlignCenter)
            val.setStyleSheet(
                f"color:#f1f5f9; font-family:'{self._mono_family}'; font-size:11px;"
                "font-weight:700; background:transparent; border:none;"
            )
            cv.addWidget(lbl)
            cv.addWidget(val)
            stats_row.addWidget(cell, 1)
            self._stat_cells.append(cell)
            self._stat_value_lbls.append(val)
        outer.addLayout(stats_row)
        outer.addSpacing(12)

        # 7-bar chart
        chart_row = QHBoxLayout()
        chart_row.setContentsMargins(0, 0, 0, 0)
        chart_row.setSpacing(4)
        self._bars = []
        for i in range(7):
            col = _HeroBarColumn(self, i)
            chart_row.addWidget(col, 1)
            self._bars.append(col)
        outer.addLayout(chart_row)

    def set_data(self, days, selected_idx=None):
        """days: list of 7 dicts. Selected resets to today when bounds shift."""
        self._days = days
        if selected_idx is not None:
            self._selected_idx = max(0, min(6, selected_idx))
        elif self._selected_idx >= len(days):
            self._selected_idx = len(days) - 1
        self._refresh()

    def set_selected(self, idx):
        if 0 <= idx < len(self._days):
            self._selected_idx = idx
            self._refresh()

    def _refresh(self):
        if not self._days:
            return
        d = self._days[self._selected_idx]
        # Header
        if d["is_today"]:
            self._day_lbl.setText("TODAY")
            self._date_lbl.setText("")
        else:
            self._day_lbl.setText(d["weekday_full"].upper())
            self._date_lbl.setText(d["date_str"])
        # Big number
        gb = d["gb"]
        self._big_lbl.setText(
            f"<span style=\"font-family:'{self._font_family}';font-size:28px;font-weight:800;color:#ffffff;letter-spacing:-1px;\">{gb:.2f}</span>"
            f"<span style=\"font-family:'{self._font_family}';font-size:13px;color:#94a3b8;\">&nbsp;GB</span>"
            f"<span style=\"font-family:'{self._font_family}';font-size:11px;color:#94a3b8;\">&nbsp;downloaded</span>"
        )
        # 3-stat values
        files_val, active_val, uptime_val = d["files_text"], d["active_text"], d["uptime_text"]
        active_color = "#22c55e" if d.get("active_nonzero") else "#f1f5f9"
        self._stat_value_lbls[0].setStyleSheet(
            f"color:#f1f5f9; font-family:'{self._mono_family}'; font-size:11px;"
            "font-weight:700; background:transparent; border:none;"
        )
        self._stat_value_lbls[0].setText(files_val)
        self._stat_value_lbls[1].setStyleSheet(
            f"color:{active_color}; font-family:'{self._mono_family}'; font-size:11px;"
            "font-weight:700; background:transparent; border:none;"
        )
        self._stat_value_lbls[1].setText(active_val)
        self._stat_value_lbls[2].setStyleSheet(
            f"color:#f1f5f9; font-family:'{self._mono_family}'; font-size:11px;"
            "font-weight:700; background:transparent; border:none;"
        )
        self._stat_value_lbls[2].setText(uptime_val)
        # Repaint chart
        for b in self._bars:
            b.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        path = QPainterPath()
        path.addRoundedRect(QRectF(r), 14, 14)
        p.setClipPath(path)
        grad = QLinearGradient(QPointF(r.left(), r.top()), QPointF(r.right(), r.bottom()))
        grad.setColorAt(0.0, QColor("#1e3a8a"))
        grad.setColorAt(0.70, QColor("#0f172a"))
        grad.setColorAt(1.0, QColor("#0f172a"))
        p.fillPath(path, QBrush(grad))
        # Decorative orb: right:-30, top:-30, 100x100
        cx = r.width() - 30 + 50
        cy = -30 + 50
        orb = QRadialGradient(QPointF(cx, cy), 50)
        orb.setColorAt(0.0, QColor(59, 130, 246, int(0.30 * 255)))
        orb.setColorAt(0.70, QColor(59, 130, 246, 0))
        orb.setColorAt(1.0, QColor(59, 130, 246, 0))
        p.setBrush(QBrush(orb))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), 50, 50)
        p.end()


# ── Main window ──────────────────────────────────────────────────────────────
class SelectOnlyLineEdit(QLineEdit):
    """Value field for the Properties dialog: click puts a visible caret in the text,
    drag / double-click / Shift+arrows select any part of it and Ctrl+C copies just
    that part, but nothing can be typed, pasted, cut or dropped.  (A read-only
    QLineEdit shows no caret, so clicking it looked like nothing happened.)"""
    _NAV = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End)

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setCursorPosition(0)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
        self.setCursor(Qt.CursorShape.IBeamCursor)

    def keyPressEvent(self, event):
        if (event.key() in self._NAV or event.matches(QKeySequence.StandardKey.Copy)
                or event.matches(QKeySequence.StandardKey.SelectAll)):
            super().keyPressEvent(event)
        else:
            event.ignore()            # Esc / Enter still reach the dialog

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            event.accept()            # no X11 middle-click paste
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        menu = GlossMenu(parent=self, dark=self.palette().base().color().lightness() < 128)
        copy_act = menu.add("Copy" if self.hasSelectedText() else "Copy All", "copy", "Ctrl+C")
        all_act = menu.add("Select All", None, "Ctrl+A")
        chosen = menu.exec(event.globalPos())
        menu.deleteLater()
        if chosen == copy_act:
            if not self.hasSelectedText():
                self.selectAll()
            self.copy()
        elif chosen == all_act:
            self.selectAll()


# ── Glossy menus (11/16: Tj picked option 3 of assets/glyph_options/menu_mockups.py) ──
def _menu_glyph_paint(p, kind, x, y):
    """Paints one 16x16 menu glyph with its top-left corner at (x, y)."""
    NB, NP = Qt.BrushStyle.NoBrush, Qt.PenStyle.NoPen

    def rpen(c, w):
        return QPen(QColor(c), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)

    def vg(top, bot, c1, c2):
        g = QLinearGradient(0, top, 0, bot); g.setColorAt(0, QColor(c1)); g.setColorAt(1, QColor(c2))
        return QBrush(g)

    def rr(r, rad):
        pa = QPainterPath(); pa.addRoundedRect(r, rad, rad); return pa

    def ball(c1, c2):
        cx, cy = x + 8, y + 8
        g = QRadialGradient(cx - 2, cy - 3, 11); g.setColorAt(0, QColor(c1)); g.setColorAt(1, QColor(c2))
        p.setPen(QPen(QColor(c2).darker(130), 1)); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(cx, cy), 7.2, 7.2)
        p.setPen(NP); p.setBrush(QColor(255, 255, 255, 80)); p.drawEllipse(QPointF(cx - 1.5, cy - 3.4), 3.6, 2)
        p.setPen(rpen("#ffffff", 1.8)); p.setBrush(NB)
        return cx, cy

    def poly(*pts):
        from PyQt6.QtGui import QPolygonF
        return QPolygonF([QPointF(a, b) for a, b in pts])

    p.save()
    if kind == "open":
        pa = QPainterPath(); pa.moveTo(x + 3, y + 1.5); pa.lineTo(x + 10, y + 1.5); pa.lineTo(x + 13.5, y + 5)
        pa.lineTo(x + 13.5, y + 14.5); pa.lineTo(x + 3, y + 14.5); pa.closeSubpath()
        p.setPen(QPen(QColor("#7b8794"), 1)); p.setBrush(vg(y, y + 16, "#ffffff", "#e3e8ef")); p.drawPath(pa)
        p.setPen(NP); p.setBrush(QColor("#1d7fd1"))
        p.drawPolygon(poly((x + 6.3, y + 6.2), (x + 6.3, y + 12), (x + 11, y + 9.1)))
    elif kind == "folder":
        p.setPen(QPen(QColor("#b7791f"), 1)); p.setBrush(QColor("#e9b54a"))
        p.drawPath(rr(QRectF(x + 1.5, y + 3, 7, 5), 1.2))
        p.setBrush(vg(y + 5, y + 14, "#ffe08a", "#f0b83a")); p.drawPath(rr(QRectF(x + 1.5, y + 5, 13, 8.5), 1.4))
    elif kind == "rename":
        p.translate(x + 8, y + 8); p.rotate(45)
        p.setPen(QPen(QColor("#9a6b12"), 1)); p.setBrush(QColor("#f6c443")); p.drawRect(QRectF(-2, -6.5, 4, 9))
        p.setBrush(QColor("#f3d9b1")); p.drawPolygon(poly((-2, 2.5), (2, 2.5), (0, 6.8)))
        p.setPen(NP); p.setBrush(QColor("#e2697a")); p.drawRect(QRectF(-2, -7.5, 4, 2.2))
    elif kind == "remove":
        p.setPen(QPen(QColor("#6b7786"), 1)); p.setBrush(vg(y + 5, y + 15, "#eef1f5", "#b9c2ce"))
        pa = QPainterPath(); pa.moveTo(x + 3.5, y + 5.5); pa.lineTo(x + 12.5, y + 5.5)
        pa.lineTo(x + 11.5, y + 14.5); pa.lineTo(x + 4.5, y + 14.5); pa.closeSubpath(); p.drawPath(pa)
        p.drawPath(rr(QRectF(x + 2.5, y + 3, 11, 2.5), 1)); p.drawLine(QPointF(x + 6.5, y + 1.8), QPointF(x + 9.5, y + 1.8))
        p.setPen(QPen(QColor("#7b8794"), 1))
        p.drawLine(QPointF(x + 6.5, y + 7.5), QPointF(x + 6.8, y + 12.5)); p.drawLine(QPointF(x + 9.5, y + 7.5), QPointF(x + 9.2, y + 12.5))
    elif kind == "info":
        cx, cy = ball("#8fd3fa", "#1d7fd1")
        p.drawLine(QPointF(cx, cy - .6), QPointF(cx, cy + 3.4)); p.drawPoint(QPointF(cx, cy - 3.6))
    elif kind == "resume":
        cx, cy = ball("#86efac", "#16a34a")
        p.setPen(NP); p.setBrush(QColor("#ffffff")); p.drawPolygon(poly((cx - 2.2, cy - 3.4), (cx - 2.2, cy + 3.4), (cx + 3.6, cy)))
    elif kind == "deps":          # blue ball, white down arrow
        cx, cy = ball("#8fd3fa", "#1d7fd1")
        p.drawLine(QPointF(cx, cy - 3.6), QPointF(cx, cy + 2.8))
        p.drawPolyline(poly((cx - 3, cy + .2), (cx, cy + 3.2), (cx + 3, cy + .2)))
    elif kind == "copy":
        for dx, dy in ((4.5, 1.5), (1.5, 4.5)):
            p.setPen(QPen(QColor("#7b8794"), 1)); p.setBrush(vg(y, y + 16, "#ffffff", "#e3e8ef"))
            p.drawPath(rr(QRectF(x + dx, y + dy, 9, 10), 1.3))
    elif kind == "warn":          # amber ball with "!"
        cx, cy = ball("#fde68a", "#d97706")
        p.drawLine(QPointF(cx, cy - 3.4), QPointF(cx, cy + .6)); p.drawPoint(QPointF(cx, cy + 3.4))
    elif kind == "moon":
        cx, cy = ball("#64748b", "#1e293b")
        pa = QPainterPath(); pa.addEllipse(QPointF(cx, cy), 4, 4)
        cut = QPainterPath(); cut.addEllipse(QPointF(cx + 2.4, cy - 1.6), 3.6, 3.6)
        p.setPen(NP); p.setBrush(QColor("#fde68a")); p.drawPath(pa.subtracted(cut))
    elif kind == "bell":
        p.setPen(QPen(QColor("#a16207"), 1)); p.setBrush(vg(y + 2, y + 13, "#fde68a", "#eab308"))
        pa = QPainterPath(); pa.moveTo(x + 2.5, y + 11.5); pa.cubicTo(x + 4.5, y + 9.5, x + 3.5, y + 2.5, x + 8, y + 2.5)
        pa.cubicTo(x + 12.5, y + 2.5, x + 11.5, y + 9.5, x + 13.5, y + 11.5); pa.closeSubpath(); p.drawPath(pa)
        p.setBrush(QColor("#a16207")); p.drawEllipse(QPointF(x + 8, y + 13.3), 1.5, 1.2)
    elif kind == "silent":        # grey bell, red slash = downloads run quietly
        p.setPen(QPen(QColor("#475569"), 1)); p.setBrush(vg(y + 2, y + 13, "#e2e8f0", "#94a3b8"))
        pa = QPainterPath(); pa.moveTo(x + 2.5, y + 11.5); pa.cubicTo(x + 4.5, y + 9.5, x + 3.5, y + 2.5, x + 8, y + 2.5)
        pa.cubicTo(x + 12.5, y + 2.5, x + 11.5, y + 9.5, x + 13.5, y + 11.5); pa.closeSubpath(); p.drawPath(pa)
        p.setBrush(QColor("#475569")); p.drawEllipse(QPointF(x + 8, y + 13.3), 1.5, 1.2)
        p.setPen(rpen("#dc2626", 1.6)); p.drawLine(QPointF(x + 2.5, y + 2), QPointF(x + 13.5, y + 14))
    elif kind == "power":
        cx, cy = ball("#fca5a5", "#dc2626")
        p.drawArc(QRectF(cx - 3.4, cy - 3, 6.8, 6.8), 130 * 16, -260 * 16); p.drawLine(QPointF(cx, cy - 4.2), QPointF(cx, cy - .4))
    elif kind == "quit":          # grey ball with a white cross
        cx, cy = ball("#cbd5e1", "#64748b")
        p.drawLine(QPointF(cx - 2.6, cy - 2.6), QPointF(cx + 2.6, cy + 2.6)); p.drawLine(QPointF(cx + 2.6, cy - 2.6), QPointF(cx - 2.6, cy + 2.6))
    elif kind == "youtube":       # red screen, white triangle
        p.setPen(QPen(QColor("#991b1b"), 1)); p.setBrush(vg(y + 3, y + 13, "#f87171", "#dc2626"))
        p.drawPath(rr(QRectF(x + 1.5, y + 3, 13, 10), 3))
        p.setPen(NP); p.setBrush(QColor("#ffffff")); p.drawPolygon(poly((x + 6.4, y + 5.4), (x + 6.4, y + 10.6), (x + 10.6, y + 8)))
    elif kind == "sunrise":       # sun coming up over the horizon = starts at login
        p.setPen(rpen("#f59e0b", 1.3))
        for ax, ay, bx, by in ((8, 1.2, 8, 3), (2.6, 4, 3.9, 5.2), (13.4, 4, 12.1, 5.2),
                               (0.8, 9, 2.6, 9), (15.2, 9, 13.4, 9)):
            p.drawLine(QPointF(x + ax, y + ay), QPointF(x + bx, y + by))
        g = QRadialGradient(x + 7, y + 6.5, 7); g.setColorAt(0, QColor("#fff3b0")); g.setColorAt(1, QColor("#f59e0b"))
        sun = QPainterPath(); sun.moveTo(x + 3.2, y + 10.5)
        sun.arcTo(QRectF(x + 3.2, y + 5.7, 9.6, 9.6), 180, -180); sun.closeSubpath()
        p.setPen(QPen(QColor("#c2410c"), 1)); p.setBrush(QBrush(g)); p.drawPath(sun)
        p.setPen(QPen(QColor("#1e5fa8"), 1)); p.setBrush(vg(y + 10.5, y + 14.5, "#7cc4f5", "#2b7fd4"))
        p.drawPath(rr(QRectF(x + 1, y + 10.5, 14, 3.8), 1.5))
    elif kind == "columns":
        p.setPen(QPen(QColor("#6b7786"), 1)); p.setBrush(QColor("#ffffff")); p.drawPath(rr(QRectF(x + 1.5, y + 2.5, 13, 11), 1.5))
        p.setPen(NP); p.setBrush(QColor("#8fb8e8")); p.drawRect(QRectF(x + 2, y + 3, 12, 3))
        p.setPen(QPen(QColor("#6b7786"), 1))
        p.drawLine(QPointF(x + 6, y + 3), QPointF(x + 6, y + 13)); p.drawLine(QPointF(x + 10.5, y + 3), QPointF(x + 10.5, y + 13))
    p.restore()


class GlossMenu(QMenu):
    """Popup menu painted to match the list frame: 2px rounded frame, soft shadow,
    glossy blue highlight (same blues as the scrollbar), 16px glyphs, right-aligned
    shortcut hints, glass switches for checkable actions and an optional file header.
    Qt still does layout / hover / keyboard; QSS only reserves the space."""
    M = 10            # transparent margin that holds the shadow
    PAD = 6
    HEADER_H = 44

    def __init__(self, title="", parent=None, dark=False):
        super().__init__(title, parent)
        self._dark = dark
        self._header = None       # (QPixmap | None, title, subtitle)
        self._header_act = None
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.aboutToShow.connect(self._restyle)
        self._restyle()

    # -- building ----------------------------------------------------------
    def add(self, text, glyph=None, hint="", danger=False):
        """addAction with a glyph name, a shortcut hint shown on the right and a red 'danger' tint."""
        act = self.addAction(f"{text}\t{hint}" if hint else text)
        self.tag(act, glyph, danger)
        return act

    @staticmethod
    def tag(act, glyph=None, danger=False):
        act.setProperty("glyph", glyph or "")
        act.setProperty("danger", bool(danger))
        return act

    def set_header(self, pixmap, title, subtitle=""):
        """Call before adding actions. Room for the header is a disabled spacer action:
        asymmetric QSS padding made Qt think the menu overflowed, so the last item
        turned into a scroll zone and could not be clicked."""
        self._header = (pixmap, title, subtitle)
        if self._header_act is None:
            from PyQt6.QtWidgets import QWidgetAction
            spacer = QWidget(self)
            spacer.setFixedHeight(self.HEADER_H)
            spacer.setMinimumWidth(250)
            spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._header_act = QWidgetAction(self)
            self._header_act.setDefaultWidget(spacer)
            self._header_act.setEnabled(False)
            first = self.actions()[0] if self.actions() else None
            self.insertAction(first, self._header_act)
        self.update()

    def set_dark(self, dark):
        self._dark = bool(dark)
        self.update()

    def _restyle(self):
        has_switch = any(a.isCheckable() for a in self.actions())
        right = 62 if has_switch else 14
        outer = self.M + self.PAD
        qss = (
            "QMenu { background: transparent; border: none; font-family: 'Segoe UI'; font-size: 13px;"
            f" padding: {outer}px; }}"
            f"QMenu::item {{ background: transparent; border: none; padding: 6px {right}px 6px 34px; }}"
            "QMenu::item:selected { background: transparent; }"
            "QMenu::separator { background: transparent; height: 9px; margin: 0; }"
            "QMenu::indicator { width: 0px; height: 0px; }"
        )
        if qss != self.styleSheet():
            self.setStyleSheet(qss)

    def showEvent(self, event):
        super().showEvent(event)
        # Qt placed the (invisible) shadow margin at the anchor; pull the frame up to it.
        self.move(self.x() - self.M, self.y() - self.M + 2)

    # -- painting ----------------------------------------------------------
    @staticmethod
    def _rr(r, rad):
        pa = QPainterPath(); pa.addRoundedRect(r, rad, rad); return pa

    @staticmethod
    def _vg(top, bot, *stops):
        g = QLinearGradient(0, top, 0, bot)
        for o, c in stops:
            g.setColorAt(o, QColor(c))
        return QBrush(g)

    def _font(self, px=13, bold=False):
        f = QFont("Segoe UI"); f.setPixelSize(px)
        f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        return f

    def paintEvent(self, event):
        d = self._dark
        AL = Qt.AlignmentFlag
        NB = Qt.BrushStyle.NoBrush
        text_c = QColor("#e2e8f0" if d else "#0f172a")
        muted_c = QColor("#94a3b8" if d else "#7b8794")
        off_c = QColor("#64748b" if d else "#a3acb9")
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        M = self.M
        fr = QRectF(self.rect()).adjusted(M, M, -M, -M)
        for i in range(8, 0, -1):         # soft shadow, a little lower than the frame
            p.fillPath(self._rr(fr.adjusted(-i + 1, -i + 4, i - 1, i + 1), 10 + i),
                       QColor(0, 0, 0, 9 if d else 6))
        body = fr.adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor("#4b5d7a" if d else "#a3afbf"), 2))
        p.setBrush(self._vg(fr.top(), fr.bottom(), (0, "#243044" if d else "#ffffff"),
                            (1, "#1a2434" if d else "#f1f5f9")))
        p.drawPath(self._rr(body, 10))

        if self._header:
            pix, title, sub = self._header
            hb = QRectF(fr.left() + 2, fr.top() + 2, fr.width() - 4, self.HEADER_H + self.PAD - 5)
            p.save(); p.setClipPath(self._rr(fr.adjusted(2, 2, -2, -2), 8))
            p.fillRect(hb, self._vg(hb.top(), hb.bottom(), (0, "#2b3950" if d else "#f4f7fb"),
                                    (1, "#222e42" if d else "#e3e9f1")))
            p.restore()
            p.setPen(QPen(QColor("#3b4b66" if d else "#c5cedb"), 1))
            p.drawLine(QPointF(hb.left(), hb.bottom() + .5), QPointF(hb.right(), hb.bottom() + .5))
            tx = fr.left() + 14
            if pix is not None and not pix.isNull():
                p.drawPixmap(QRectF(fr.left() + 12, hb.center().y() - 11, 22, 22), pix, QRectF(pix.rect()))
                tx = fr.left() + 43
            tw_ = fr.right() - 12 - tx
            f = self._font(13, True); p.setFont(f); p.setPen(text_c)
            p.drawText(QRectF(tx, hb.top() + 5, tw_, 18), int(AL.AlignLeft | AL.AlignVCenter),
                       QFontMetrics(f).elidedText(title, Qt.TextElideMode.ElideMiddle, int(tw_)))
            f = self._font(11); p.setFont(f); p.setPen(QColor("#94a3b8" if d else "#64748b"))
            p.drawText(QRectF(tx, hb.top() + 23, tw_, 15), int(AL.AlignLeft | AL.AlignVCenter),
                       QFontMetrics(f).elidedText(sub, Qt.TextElideMode.ElideRight, int(tw_)))

        active = self.activeAction()
        default = self.defaultAction()
        for a in self.actions():
            if not a.isVisible() or a is self._header_act:
                continue
            r = QRectF(self.actionGeometry(a))
            if r.isEmpty():
                continue
            if a.isSeparator():
                p.setPen(QPen(QColor("#334155" if d else "#dfe4eb"), 1))
                yy = int(r.center().y()) + .5
                p.drawLine(QPointF(r.left() + 32, yy), QPointF(r.right() - 3, yy))
                continue
            enabled = a.isEnabled()
            hov = enabled and active is not None and a == active
            col = text_c if enabled else off_c
            hint_c = muted_c
            if enabled and a.property("danger"):
                col = QColor("#f87171" if d else "#b42318")
            ir = r.adjusted(.5, .5, -.5, -.5)
            if hov:
                p.setPen(QPen(QColor("#145a97"), 1))
                p.setBrush(self._vg(ir.top(), ir.bottom(), (0, "#8fd3fa"), (.5, "#2b8fdd"), (1, "#1766ab")))
                p.drawPath(self._rr(ir, 7))
                p.fillPath(self._rr(QRectF(ir.left() + 3, ir.top() + 2, ir.width() - 6, ir.height() * .4), 5),
                           QColor(255, 255, 255, 70))
                col = QColor("#ffffff"); hint_c = QColor("#dbeeff")
            iy = r.top() + (r.height() - 16) / 2
            glyph = a.property("glyph")
            if glyph:
                if not enabled:
                    p.setOpacity(.45)
                _menu_glyph_paint(p, glyph, r.left() + 8, iy)
                p.setOpacity(1)
            label, _, hint = a.text().partition("\t")
            label = label.replace("&&", "\0").replace("&", "").replace("\0", "&")
            if not hint and not a.shortcut().isEmpty():
                hint = a.shortcut().toString()
            p.setFont(self._font(13, default is not None and a == default)); p.setPen(col)
            p.drawText(QRectF(r.left() + 34, r.top(), r.width() - 40, r.height()),
                       int(AL.AlignLeft | AL.AlignVCenter), label)
            if a.isCheckable():
                self._paint_switch(p, r.right() - 38, iy, a.isChecked())
            elif hint:
                p.setFont(self._font(12)); p.setPen(hint_c)
                p.drawText(QRectF(r.left(), r.top(), r.width() - 10, r.height()),
                           int(AL.AlignRight | AL.AlignVCenter), hint)
        p.end()

    def _paint_switch(self, p, x, y, on):
        d = self._dark
        r = QRectF(x + .5, y + .5, 29, 15)
        if on:
            p.setBrush(self._vg(y, y + 16, (0, "#1766ab"), (1, "#5cb8f2"))); p.setPen(QPen(QColor("#145a97"), 1))
        elif d:
            p.setBrush(self._vg(y, y + 16, (0, "#0f1726"), (1, "#334155"))); p.setPen(QPen(QColor("#56657c"), 1))
        else:
            p.setBrush(self._vg(y, y + 16, (0, "#b6bfcb"), (1, "#dfe4ea"))); p.setPen(QPen(QColor("#8d97a6"), 1))
        p.drawPath(self._rr(r, 7.5))
        kx = x + (22 if on else 8)
        p.setPen(QPen(QColor("#7b8794"), 1))
        p.setBrush(self._vg(y, y + 16, (0, "#ffffff"), (1, "#d9dfe7")))
        p.drawEllipse(QPointF(kx, y + 8), 6, 6)


def build_donate_dialog(parent, t, dark=False):
    """Donate dialog. The Binance image is a whole phone screenshot; squeezing all of it
    into the dialog made the QR and every word tiny, so only the QR code is cut out and
    shown large, with the wording set in the app's own (bigger) type."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Support Development")
    dialog.setFixedWidth(440)
    dialog.setStyleSheet(f"""
        QDialog {{ background-color: {t['surface']}; color: {t['text']}; }}
        QLabel {{ color: {t['text']}; background: transparent; font-family: 'Segoe UI'; }}
        QPushButton {{ font-family: 'Segoe UI'; }}
    """)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(32, 26, 32, 24)
    layout.setSpacing(0)
    AC = Qt.AlignmentFlag.AlignCenter

    title = QLabel("Support Development")
    title.setStyleSheet(f"font-size: 24px; font-weight: 700; color: {t['text']};")
    title.setAlignment(AC)
    layout.addWidget(title)
    layout.addSpacing(6)

    sub = QLabel("Scan with the Binance app to donate")
    sub.setStyleSheet(f"font-size: 16px; color: {t['muted']};")
    sub.setAlignment(AC)
    layout.addWidget(sub)
    layout.addSpacing(18)

    QR = 300
    qr_label = QLabel()
    qr_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "binance_pay.png")
    qr_pix = QPixmap(qr_path)
    if not qr_pix.isNull():
        if qr_pix.width() == 1053 and qr_pix.height() == 1758:
            qr_pix = qr_pix.copy(QRect(279, 636, 493, 493))     # just the QR code + quiet zone
        qr_pix = qr_pix.scaled(QR, QR, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
    qr_label.setPixmap(qr_pix)
    qr_label.setAlignment(AC)
    qr_label.setFixedSize(QR + 24, QR + 24)
    qr_label.setStyleSheet(f"border: 2px solid {'#4b5d7a' if dark else '#a3afbf'}; border-radius: 12px;"
                           " background: #ffffff;")
    layout.addWidget(qr_label, 0, AC)
    layout.addSpacing(18)

    id_caption = QLabel("Binance Pay ID")
    id_caption.setStyleSheet(f"font-size: 14px; color: {t['muted']};")
    id_caption.setAlignment(AC)
    layout.addWidget(id_caption)
    layout.addSpacing(2)

    PAY_ID = "User-ec639"
    user_label = QLabel(PAY_ID)
    user_label.setStyleSheet(f"font-size: 24px; font-weight: 700; color: {'#fbbf24' if dark else '#b45309'};")
    user_label.setAlignment(AC)
    user_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(user_label)
    layout.addSpacing(20)

    def _btn_qss(top, bot, border, text):
        return (f"QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {top}, stop:1 {bot});"
                f" color: {text}; border: 1px solid {border}; border-radius: 10px;"
                " font-size: 15px; font-weight: 600; padding: 9px 26px; min-width: 96px; }"
                "QPushButton:hover { border-width: 2px; padding: 8px 25px; }")
    blue = _btn_qss("#6cc0f5", "#1766ab", "#145a97", "#ffffff")
    green = _btn_qss("#6ee7a0", "#15803d", "#166534", "#ffffff")
    grey = (_btn_qss("#3a475c", "#263042", "#56657c", "#e2e8f0") if dark
            else _btn_qss("#ffffff", "#dfe4ea", "#a3afbf", "#1e293b"))

    copy_btn = QPushButton("Copy ID")
    copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    copy_btn.setStyleSheet(blue)

    def _copy():
        QApplication.clipboard().setText(PAY_ID)
        copy_btn.setText("Copied")
        copy_btn.setStyleSheet(green)
        QTimer.singleShot(1800, lambda: (copy_btn.setText("Copy ID"), copy_btn.setStyleSheet(blue)))
    copy_btn.clicked.connect(_copy)

    close_btn = QPushButton("Close")
    close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    close_btn.setStyleSheet(grey)
    close_btn.clicked.connect(dialog.close)

    btn_row = QHBoxLayout()
    btn_row.setSpacing(12)
    btn_row.addStretch()
    btn_row.addWidget(copy_btn)
    btn_row.addWidget(close_btn)
    btn_row.addStretch()
    layout.addLayout(btn_row)
    return dialog


class GlossTip(QWidget):
    """Hover text for the whole app (11/17, Tj picked "framed, name + explanation"):
    2px rounded frame + soft shadow like the menus; a first line followed by more
    lines is drawn as a bold name with a muted explanation under it. Replaces
    QToolTip, whose window can't be translucent (rounded corners came out as a
    solid dark block)."""
    M = 8                 # transparent margin for the shadow
    PADX, PADY = 14, 8
    MAXW = 420
    dark = False          # set by the main window when the theme changes
    _inst = None

    @classmethod
    def instance(cls):
        if cls._inst is None:
            cls._inst = cls()
        return cls._inst

    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._title = ""
        self._body = ""
        self._f_title = QFont("Segoe UI"); self._f_title.setPixelSize(13)
        self._f_body = QFont("Segoe UI"); self._f_body.setPixelSize(12)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_text(self, text, global_pos):
        text = (text or "").strip()
        if not text:
            self.hide()
            return
        title, _, body = text.partition("\n")
        self._title, self._body = title.strip(), body.strip()
        self._f_title.setWeight(QFont.Weight.DemiBold if self._body else QFont.Weight.Normal)
        flags = int(Qt.TextFlag.TextWordWrap)
        tr = QFontMetrics(self._f_title).boundingRect(QRect(0, 0, self.MAXW, 2000), flags, self._title)
        w, h = tr.width(), max(tr.height(), 18)
        self._title_h = h
        if self._body:
            br = QFontMetrics(self._f_body).boundingRect(QRect(0, 0, self.MAXW, 2000), flags, self._body)
            w = max(w, br.width()); h += 2 + br.height()
        self.resize(w + 2 * (self.PADX + self.M) + 2, h + 2 * (self.PADY + self.M))
        x, y = global_pos.x() - 14 - self.M, global_pos.y() + 20 - self.M
        scr = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            x = max(g.left(), min(x, g.right() - self.width()))
            if y + self.height() > g.bottom():
                y = global_pos.y() - self.height() - 4 + self.M
        self.move(x, y)
        self.show()
        self.update()
        self._hide_timer.start(12000)

    def paintEvent(self, event):
        d = GlossTip.dark
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        M = self.M
        fr = QRectF(self.rect()).adjusted(M, M, -M, -M)

        def rr(r, rad):
            pa = QPainterPath(); pa.addRoundedRect(r, rad, rad); return pa
        for i in range(6, 0, -1):
            p.fillPath(rr(fr.adjusted(-i + 1, -i + 3, i - 1, i + 1), 9 + i), QColor(0, 0, 0, 9 if d else 6))
        g = QLinearGradient(0, fr.top(), 0, fr.bottom())
        g.setColorAt(0, QColor("#2b3950" if d else "#ffffff")); g.setColorAt(1, QColor("#1f2a3c" if d else "#f1f5f9"))
        p.setPen(QPen(QColor("#4b5d7a" if d else "#a3afbf"), 2)); p.setBrush(QBrush(g))
        p.drawPath(rr(fr.adjusted(1, 1, -1, -1), 9))
        flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        inner = fr.adjusted(self.PADX + 1, self.PADY, -self.PADX, -self.PADY)
        p.setFont(self._f_title); p.setPen(QColor("#e2e8f0" if d else "#0f172a"))
        p.drawText(QRectF(inner.left(), inner.top(), inner.width(), self._title_h), flags, self._title)
        if self._body:
            p.setFont(self._f_body); p.setPen(QColor("#94a3b8" if d else "#64748b"))
            p.drawText(QRectF(inner.left(), inner.top() + self._title_h + 2, inner.width(),
                              inner.height() - self._title_h - 2), flags, self._body)
        p.end()


class GlossTipFilter(QObject):
    """Application event filter: shows GlossTip instead of the native tooltip.
    Kept cheap — one integer compare for every event that is not tooltip-related."""
    _T_TIP = QEvent.Type.ToolTip
    _HIDE = frozenset((QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress,
                       QEvent.Type.Wheel, QEvent.Type.WindowDeactivate, QEvent.Type.Hide))

    def __init__(self, parent=None):
        super().__init__(parent)
        self._src = None
        self._index = None

    def eventFilter(self, obj, event):
        et = event.type()
        if et == self._T_TIP:
            return self._on_tip(obj, event)
        if self._src is not None:
            if et in self._HIDE:
                if et in (QEvent.Type.Leave, QEvent.Type.Hide) and obj is not self._src:
                    return False
                self._dismiss()
            elif et == QEvent.Type.MouseMove and obj is self._src and self._index is not None:
                view = obj.parent()
                if isinstance(view, QAbstractItemView) and view.indexAt(event.position().toPoint()) != self._index:
                    self._dismiss()         # moved on to another cell
        return False

    def _dismiss(self):
        self._src = None
        self._index = None
        if GlossTip._inst is not None:
            GlossTip._inst.hide()

    def _on_tip(self, obj, event):
        if not isinstance(obj, QWidget):
            return False
        text, index = "", None
        view = obj.parent()
        if isinstance(view, QAbstractItemView) and obj is view.viewport():
            index = view.indexAt(event.pos())
            text = index.data(Qt.ItemDataRole.ToolTipRole) if index.isValid() else ""
            if not text:
                self._dismiss()
                return True
        else:
            text = obj.toolTip()
            if not text:
                return False                # let a parent with a tooltip have it
        self._src, self._index = obj, index
        GlossTip.instance().show_text(str(text), event.globalPos())
        return True


class DownloadManager(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setObjectName("mainWindow")
        self.setWindowTitle("Ferospark LDM")
        self.resize(1200, 680)
        self.recent_urls = {}
        self.finished_urls = {}
        self.all_rows = []
        self.row_progress = {}
        # row -> last time bytes/progress moved. Progress signals are LDM's
        # liveness heartbeat; if a "Downloading" row goes silent past the grace
        # window it's dead (expired token, closed dialog, hung worker) and the
        # reconciler flags it Failed instead of lying "Downloading" forever.
        self._row_activity = {}
        self.yt_url_to_row = {}
        self.history = load_history()
        # URL → engine ("youtube" | "stream" | "http") so Resume reopens the
        # correct downloader window instead of guessing from the URL shape.
        self.download_engine = {e["url"]: e["engine"] for e in self.history
                                if e.get("url") and e.get("engine")}
        # URL → Referer used for the original request. CDNs (esp. streaming)
        # throttle or block hot-linked requests, so Resume must reuse it or the
        # download crawls.
        self.download_referer = {e["url"]: e["referer"] for e in self.history
                                 if e.get("url") and e.get("referer")}
        self._session_start = time.time()
        # URL → {mode, quality, audio_fmt} for YT resume without re-fetching formats
        self.yt_settings = {e["url"]: e["yt_settings"] for e in self.history
                            if e.get("url") and e.get("yt_settings")}
        self._settings = load_settings()
        self.dark_mode = self._settings.get("dark_mode", False)
        self.notify_enabled = self._settings.get("notifications", True)
        # Silent downloads: the download window disappears as soon as the
        # download starts; progress lives in the main list only.
        self.silent_downloads = self._settings.get("silent_downloads", False)
        self._dl_windows = {}          # url -> its downloader dialog
        # Session-only: deliberately not persisted so a forgotten toggle can't
        # unexpectedly power off the machine on a later launch.
        self.shutdown_on_finish = False
        self._shutdown_dialog = None

        script_dir = os.path.dirname(os.path.abspath(__file__))
        app_icon = QIcon()
        # Prefer the pre-rendered PNG set over the SVG. Qt's QSvgRenderer mangles
        # the app icon's radial gradients / rounded-corner clip-path (renders it
        # as a harsh near-rectangle); the PNGs are rendered with librsvg so they
        # match the design exactly. Feed every size so Qt picks the right bitmap.
        for sz in (16, 32, 48, 64, 128, 256, 512):
            candidate = os.path.join(script_dir, "icons", "linux-downloader-%d.png" % sz)
            if os.path.exists(candidate):
                app_icon.addFile(candidate, QSize(sz, sz))
        if app_icon.isNull():
            app_icon = QIcon.fromTheme("linux-downloader")
        if app_icon.isNull():
            for candidate in [
                os.path.join(script_dir, "icons", "linux-downloader.svg"),
                os.path.join(script_dir, "linux-downloader.svg"),
            ]:
                if os.path.exists(candidate):
                    app_icon = QIcon(candidate)
                    break
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
            QApplication.setWindowIcon(app_icon)
        self.app_icon = app_icon

        # Load bundled wordmark font (Rajdhani Bold); fall back silently if missing
        self._title_font_family = "Sans"
        rajdhani_path = os.path.join(script_dir, "fonts", "Rajdhani-Bold.ttf")
        if os.path.exists(rajdhani_path):
            fid = QFontDatabase.addApplicationFont(rajdhani_path)
            fams = QFontDatabase.applicationFontFamilies(fid)
            if fams:
                self._title_font_family = fams[0]

        # Load bundled IBM Plex Sans + Mono for the Variant C dashboard sidebar.
        self._plex_sans_family = "IBM Plex Sans"
        self._mono_font_family = "IBM Plex Mono"
        fonts_dir = os.path.join(script_dir, "assets", "fonts")
        plex_sans_files = [
            "IBMPlexSans-Regular.ttf", "IBMPlexSans-Medium.ttf",
            "IBMPlexSans-SemiBold.ttf", "IBMPlexSans-Bold.ttf",
        ]
        plex_mono_files = [
            "IBMPlexMono-Regular.ttf", "IBMPlexMono-SemiBold.ttf",
        ]
        for fname in plex_sans_files:
            fpath = os.path.join(fonts_dir, fname)
            if os.path.exists(fpath):
                fid = QFontDatabase.addApplicationFont(fpath)
                fams = QFontDatabase.applicationFontFamilies(fid)
                if fams:
                    self._plex_sans_family = fams[0]
        for fname in plex_mono_files:
            fpath = os.path.join(fonts_dir, fname)
            if os.path.exists(fpath):
                fid = QFontDatabase.addApplicationFont(fpath)
                fams = QFontDatabase.applicationFontFamilies(fid)
                if fams:
                    self._mono_font_family = fams[0]

        self._build_ui()
        self._tip_filter = GlossTipFilter(self)
        QApplication.instance().installEventFilter(self._tip_filter)
        self._load_history_into_table()
        self._apply_theme()
        self._update_category_counts()
        self._update_empty_state()
        self.threads = []
        start_bridge_server()
        self.timer = QTimer()
        self.timer.timeout.connect(self.check_queue)
        self.timer.start(500)
        self.taskbar_timer = QTimer()
        self.taskbar_timer.timeout.connect(self._update_taskbar_progress)
        self.taskbar_timer.start(1000)
        # Refresh the hero card every 30s so the UPTIME stat ticks even when
        # no downloads are active.
        self._hero_timer = QTimer()
        self._hero_timer.timeout.connect(self._refresh_hero_card)
        self._hero_timer.start(30_000)

        # Closing the window parks LDM in the tray instead of exiting, so the
        # browser-extension bridge and any running downloads survive an
        # accidental X.
        self._quitting = False
        self.tray = None
        self._tray_menu = None
        self._tray_hint_shown = False
        self._init_tray()

    # ── System tray ───────────────────────────────────────────────────────────
    def _init_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        icon = self.app_icon if not self.app_icon.isNull() else self.windowIcon()
        if icon.isNull():
            icon = QIcon.fromTheme("linux-downloader")
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Ferospark LDM")

        menu = QMenu()
        show_act = menu.addAction("Show LDM")
        show_act.triggered.connect(self._restore_from_tray)
        menu.addSeparator()
        quit_act = menu.addAction("Quit")
        quit_act.triggered.connect(self._quit_app)
        # Hold the reference: a QMenu with no parent is garbage-collected and
        # the tray menu silently stops opening.
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason):
        _end_tray_activation()
        # GNOME's AppIndicator extension opens the menu on left-click and never
        # delivers Trigger, which is why "Show LDM" is a menu entry too.
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self._restore_from_tray()

    def _restore_from_tray(self):
        _end_tray_activation()
        if self.isHidden():
            self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_app(self):
        _end_tray_activation()
        self._quitting = True
        self._shutdown_workers()
        self.close()

    def _shutdown_workers(self, grace_ms=1500):
        """Tear down download threads before the interpreter starts exiting.

        History and settings are already written at every mutation, so there is
        nothing left to flush here — this exists purely so Quit is instant.
        """
        for t in list(getattr(self, "threads", [])):
            try:
                if t.isRunning():
                    t.stop() if hasattr(t, "stop") else setattr(t, "running", False)
                    t.blockSignals(True)
            except Exception:
                pass
        deadline = time.time() + grace_ms / 1000.0
        for t in list(getattr(self, "threads", [])):
            try:
                remaining = int(max(0, deadline - time.time()) * 1000)
                t.wait(remaining)
            except Exception:
                pass

    def closeEvent(self, event):
        # Without a tray there's nothing to reopen from, so X must still quit.
        if self._quitting or self.tray is None:
            if self.tray is not None:
                self.tray.hide()
            event.accept()
            QApplication.quit()
            return

        event.ignore()
        self.hide()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            try:
                self.tray.showMessage(
                    "LDM is still running",
                    "Downloads keep going in the background. "
                    "Use the tray icon to reopen or quit it.",
                    self.tray.icon(), 4000,
                )
            except Exception:
                pass

    def _theme(self):
        return THEMES["dark"] if self.dark_mode else THEMES["light"]

    def _show_toast(self, message, duration=2400):
        """Show a floating toast notification that fades in then out."""
        toast = QLabel(message, self)
        toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t = self._theme()
        toast.setStyleSheet(f"""
            QLabel {{
                background-color: {t['sidebar']};
                color: {t['text']};
                border: 1px solid {t['border']};
                border-radius: 20px;
                padding: 0px 22px;
                font-size: 13px;
                font-weight: 500;
            }}
        """)
        toast.setFixedHeight(40)
        toast.adjustSize()
        w = max(toast.sizeHint().width() + 48, 280)
        toast.setFixedSize(w, 40)
        # centre over the right pane (list side), not the whole window
        pane = getattr(self, "_content_widget", None)
        if pane is not None and pane.isVisible():
            pr = QRect(pane.mapTo(self, QPoint(0, 0)), pane.size())
            toast.move(pr.x() + (pr.width() - w) // 2, self.height() - 80)
        else:
            toast.move((self.width() - w) // 2, self.height() - 80)

        effect = QGraphicsOpacityEffect(toast)
        toast.setGraphicsEffect(effect)
        effect.setOpacity(0.0)
        toast.show()
        toast.raise_()

        opacity = [0.0]

        def fade_in():
            opacity[0] = min(1.0, opacity[0] + 0.12)
            effect.setOpacity(opacity[0])
            if opacity[0] >= 1.0:
                timer_in.stop()
                QTimer.singleShot(duration, start_fade_out)

        def start_fade_out():
            opacity[0] = 1.0
            timer_out.start(25)

        def fade_out():
            opacity[0] = max(0.0, opacity[0] - 0.08)
            effect.setOpacity(opacity[0])
            if opacity[0] <= 0.0:
                timer_out.stop()
                toast.deleteLater()

        timer_in  = QTimer(self)
        timer_out = QTimer(self)
        timer_in.timeout.connect(fade_in)
        timer_out.timeout.connect(fade_out)
        timer_in.start(20)

    def _notify(self, title, message):
        if self.notify_enabled and IS_WIN:
            # Qt turns this into a native Windows toast.
            try:
                if self.tray is not None:
                    self.tray.showMessage(title, message, self.tray.icon(), 5000)
            except Exception:
                pass
        elif self.notify_enabled and IS_MAC:
            try:
                def _q(t):
                    return '"' + str(t).replace('\\', '\\\\').replace('"', '\\"') + '"'
                subprocess.Popen(
                    ['osascript', '-e',
                     f'display notification {_q(message)} with title {_q(title)}'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
        elif self.notify_enabled:
            try:
                subprocess.Popen(
                    ['notify-send', '-a', 'Ferospark LDM',
                     '-i', 'linux-downloader', title, message],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            except Exception:
                pass

    def _load_history_into_table(self):
        for entry in self.history:
            filename = entry.get("filename", "Unknown")
            path     = entry.get("path", "")
            status   = entry.get("status", "Finished")
            size     = entry.get("size", "—")
            category = entry.get("category", get_category(filename))
            url      = entry.get("url", "")

            if status == "Finished" and path and not os.path.exists(path):
                status = "File Missing"
            elif status == "Downloading":
                # Session may have ended right as the file finished writing,
                # leaving the DB entry stuck as "Downloading". Promote to
                # "Finished" when the file is actually present on disk.
                if path and os.path.exists(path):
                    status = "Finished"
                else:
                    status = "Interrupted"

            date     = entry.get("date", "")
            progress = entry.get("progress", None)
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._insert_row_items(row, filename, path, url, status, size, category, date, progress)
            # Only mark as "already downloaded" if the download truly
            # finished AND the file still exists on disk.  Interrupted /
            # cancelled / file-missing entries must NOT block re-downloads.
            if url and status == "Finished":
                self.finished_urls[self._social_dedup_key(url)] = path

    def _apply_status_style(self, item, status_text):
        if item is None:
            return
        color = STATUS_COLORS.get(status_text)
        if color is None:
            color = self._theme().get("muted", "#64748b")
        item.setForeground(QColor(color))
        f = item.font()
        f.setBold(True)
        item.setFont(f)
        item.setToolTip(status_text)

    def _insert_row_items(self, row, filename, path, url, status, size, category, date="", progress=None):
        # The file-list delegate paints the icon and sub-meta itself, so the
        # display string is the bare filename and the icon comes from the
        # category data role rather than QTableWidgetItem.setIcon().
        name_item = QTableWidgetItem(filename)
        name_item.setData(Qt.ItemDataRole.UserRole, path)
        name_item.setData(Qt.ItemDataRole.UserRole + 2, url)
        name_item.setData(FL_ROLE_CATEGORY, category)
        # Sub-meta shows the file's intrinsic size — strip any "done / " prefix
        # that the size string might carry (e.g. finished rows save "X / X").
        meta_size = size.split(" / ", 1)[1].strip() if isinstance(size, str) and " / " in size else size
        name_item.setData(FL_ROLE_TOTAL, meta_size)
        name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)

        prog_item = QTableWidgetItem()
        _progress = 100 if status == "Finished" else (progress if progress is not None else 0)
        prog_item.setData(Qt.ItemDataRole.UserRole + 1, _progress)
        prog_item.setData(Qt.ItemDataRole.UserRole + 3, self.dark_mode)
        prog_item.setFlags(prog_item.flags() & ~Qt.ItemFlag.ItemIsEditable)

        dl_item   = QTableWidgetItem(size)
        spd_item  = QTableWidgetItem("—")
        stat_item = QTableWidgetItem(status)
        stat_item.setToolTip(status)
        eta_item  = QTableWidgetItem("—")

        for item in [dl_item, spd_item, stat_item, eta_item]:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)

        self._apply_status_style(stat_item, status)

        self.table.setItem(row, 0, name_item)
        self.table.setItem(row, 1, prog_item)
        self.table.setItem(row, 2, dl_item)
        self.table.setItem(row, 3, spd_item)
        self.table.setItem(row, 4, eta_item)
        date_item = QTableWidgetItem(date)
        date_item.setFlags(date_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(row, 5, stat_item)
        self.table.setItem(row, 6, date_item)
        self.table.setRowHeight(row, FL_ROW_HEIGHT)

        self.all_rows.append({"row": row, "category": category})
        self.row_progress[row] = _progress

    def _add_to_history(self, url, filename, path, status, size, category, progress=0):
        entry = {"url": url, "filename": filename, "path": path,
                 "status": status, "size": size, "category": category,
                 "date": time.strftime("%Y-%m-%d %H:%M"),
                 "progress": progress}
        if self.yt_settings.get(url):
            entry["yt_settings"] = self.yt_settings[url]
        if self.download_engine.get(url):
            entry["engine"] = self.download_engine[url]
        if self.download_referer.get(url):
            entry["referer"] = self.download_referer[url]
        self.history = [e for e in self.history if e.get("url") != url]
        self.history.append(entry)
        save_history(self.history)

    def _load_svg_qt_compatible(self, path):
        """Read an SVG and rewrite rgba() colors that Qt's SVG renderer can't parse.

        Qt's QSvgRenderer treats `rgba(r,g,b,a)` as an invalid color and falls back
        to opaque black, which makes white-with-alpha highlights render as black
        blotches and silently drops detail strokes. Convert each rgba(...) value
        on attributes Qt does understand (rgb() + a separate *-opacity attribute).
        """
        import re
        from PyQt6.QtCore import QByteArray
        with open(path, "rb") as f:
            svg = f.read().decode("utf-8")

        rgba_re = re.compile(
            r'\b(fill|stroke|stop-color)\s*=\s*"\s*rgba\(\s*'
            r'(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)\s*"'
        )

        def repl(m):
            attr, r, g, b, a = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            opacity_attr = "stop-opacity" if attr == "stop-color" else f"{attr}-opacity"
            return f'{attr}="rgb({r},{g},{b})" {opacity_attr}="{a}"'

        return QByteArray(rgba_re.sub(repl, svg).encode("utf-8"))

    def _render_category_icon(self, label, size):
        """Render the gorgeous squircle SVG for a sidebar category at `size` px."""
        filename = CATEGORY_ICON_FILE.get(label)
        if not filename:
            return None
        icon_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "category_icons", filename,
        )
        if not os.path.exists(icon_path):
            return None
        try:
            return _render_svg_pixmap(icon_path, size)
        except Exception:
            return None

    def _parse_size_to_bytes(self, size_str):
        """Parse strings like '12.0 MB / 12.0 MB' or '285.9 MB' → bytes (first number)."""
        if not size_str:
            return 0
        try:
            first = size_str.split("/")[0].strip()
            parts = first.split()
            if len(parts) < 2:
                return 0
            num = float(parts[0])
            unit = parts[1].upper()
        except Exception:
            return 0
        mult = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}
        return int(num * mult.get(unit, 0))

    def _format_uptime(self, seconds):
        seconds = max(0, int(seconds))
        h, rem = divmod(seconds, 3600)
        m = rem // 60
        return f"{h}h {m:02d}m"

    def _compute_week_data(self):
        """Build the 7-day list (Monday → Sunday of the current week) for the hero card."""
        import datetime as _dt
        today = _dt.date.today()
        monday = today - _dt.timedelta(days=today.weekday())
        weekday_initials = ["M", "T", "W", "T", "F", "S", "S"]
        weekday_full = [
            "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY",
            "FRIDAY", "SATURDAY", "SUNDAY",
        ]
        # Aggregate finished history entries by YYYY-MM-DD
        per_day_bytes = {}
        per_day_files = {}
        for entry in self.history:
            date_str = entry.get("date", "")
            if not date_str:
                continue
            day_key = date_str.split(" ")[0]
            per_day_bytes[day_key] = per_day_bytes.get(day_key, 0) + self._parse_size_to_bytes(entry.get("size", ""))
            per_day_files[day_key] = per_day_files.get(day_key, 0) + 1
        # Active counts from the live table
        active_now = 0
        total_now = 0
        if hasattr(self, "table"):
            for row in range(self.table.rowCount()):
                total_now += 1
                stat = self.table.item(row, 5)
                if stat and stat.text() == "Downloading":
                    active_now += 1
        # Build week dicts
        days = []
        gb_values = []
        for i in range(7):
            d = monday + _dt.timedelta(days=i)
            key = d.strftime("%Y-%m-%d")
            gb = per_day_bytes.get(key, 0) / (1024 ** 3)
            gb_values.append(gb)
            days.append({
                "date": d,
                "key": key,
                "label": weekday_initials[i],
                "weekday_full": weekday_full[i],
                "date_str": d.strftime("%b %d").lstrip("0").replace(" 0", " "),
                "is_today": (d == today),
                "gb": gb,
                "files": per_day_files.get(key, 0),
            })
        max_gb = max(gb_values) if gb_values else 0
        for d in days:
            d["v"] = (d["gb"] / max_gb) if max_gb > 0 else 0.0
            d["files_text"] = str(d["files"])
            if d["is_today"]:
                d["active_text"] = f"{active_now}/{total_now}" if total_now else "0/0"
                d["active_nonzero"] = active_now > 0
                d["uptime_text"] = self._format_uptime(time.time() - self._session_start)
            else:
                d["active_text"] = "—"
                d["active_nonzero"] = False
                d["uptime_text"] = "—"
        return days

    def _refresh_hero_card(self):
        if not hasattr(self, "_hero_card"):
            return
        days = self._compute_week_data()
        prev_idx = getattr(self._hero_card, "_selected_idx", 6)
        # On first paint, default to today (last bar). After that, preserve user click.
        if not getattr(self, "_hero_initialized", False):
            today_idx = next((i for i, d in enumerate(days) if d["is_today"]), 6)
            self._hero_card.set_data(days, selected_idx=today_idx)
            self._hero_initialized = True
        else:
            self._hero_card.set_data(days, selected_idx=prev_idx)

    def _build_storage_card(self):
        """Bottom-of-sidebar storage widget: Explorer-style drive tile (10/23)."""

        card = QWidget()
        card.setObjectName("storageCard")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(14, 8, 14, 14)
        outer.setSpacing(0)

        inner = QWidget()
        inner.setObjectName("storageInner")
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self._storage_tile = StorageDriveTile()
        self._storage_tile.set_dark(self.dark_mode)
        v.addWidget(self._storage_tile)

        outer.addWidget(inner)
        self._refresh_storage_card()
        # Keep the figures live: disk fills as downloads land and frees when Tj
        # clears space. A statvfs every 20 s is negligible but stops the tile
        # from freezing at whatever the disk looked like when LDM launched.
        self._storage_timer = QTimer(self)
        self._storage_timer.setInterval(20_000)
        self._storage_timer.timeout.connect(self._refresh_storage_card)
        self._storage_timer.start()
        return card

    def _refresh_storage_card(self):
        """Recompute disk-usage figures for the storage card."""
        if not hasattr(self, "_storage_tile"):
            return
        target = os.path.join(HOME, "Downloads")
        if not os.path.exists(target):
            target = HOME
        try:
            usage = shutil.disk_usage(target)
        except Exception:
            return
        gb = 1024 ** 3
        used_gb = (usage.total - usage.free) / gb
        total_gb = usage.total / gb
        free_gb = usage.free / gb
        self._storage_tile.set_usage(used_gb, total_gb, free_gb)

    def _make_toolbar_svg_btn(self, icon_filename, tooltip, label_text,
                              _unused_color=None, _unused_bg=None):
        """Create a toolbar button that loads a full SVG icon file."""
        from PyQt6.QtSvg import QSvgRenderer

        LABEL_CLR   = self._toolbar_label_color()   # black like IDM (light text in dark mode)
        HOVER_LIGHT = "rgba(100, 116, 139, 0.10)"
        HOVER_DARK  = "rgba(59, 130, 246, 0.13)"
        hover_bg = HOVER_DARK if self.dark_mode else HOVER_LIGHT

        icon_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "toolbar_icons", icon_filename,
        )

        wrapper = QWidget()
        wrapper.setFixedSize(86, 84)
        wrapper.setStyleSheet("background: transparent;")
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(2, 2, 2, 4)
        wrapper_layout.setSpacing(0)

        btn = QPushButton()
        btn.setFixedSize(82, 80)
        btn.setToolTip(tooltip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)

        render_size  = 192
        display_size = 48

        renderer = QSvgRenderer(self._load_svg_qt_compatible(icon_path))
        pixmap = QPixmap(render_size, render_size)
        pixmap.fill(QColor(0, 0, 0, 0))
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        renderer.render(p)
        p.end()
        display_pixmap = pixmap.scaled(
            display_size, display_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

        icon_lbl = QLabel()
        icon_lbl.setPixmap(display_pixmap)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        icon_lbl.setFixedSize(display_size, display_size)
        icon_lbl.setStyleSheet("background: transparent; border: none;")

        text_lbl = QLabel(label_text)
        text_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text_lbl.setStyleSheet(self._toolbar_label_qss(LABEL_CLR))
        text_lbl.setFont(self._toolbar_label_font())

        vbox = QVBoxLayout(btn)
        vbox.setContentsMargins(0, 4, 0, 3)
        vbox.setSpacing(6)          # breathing room between icon and caption
        vbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.addWidget(icon_lbl)
        vbox.addWidget(text_lbl)

        btn.setStyleSheet(f"""
            QPushButton {{
                background-color: transparent;
                border: none;
                border-radius: 16px;
            }}
            QPushButton:hover {{
                background-color: {hover_bg};
            }}
            QPushButton:pressed {{
                background-color: {hover_bg};
                padding-top: 1px;
            }}
            QPushButton:disabled {{
                background-color: transparent;
            }}
            QToolTip {{
                background-color: #1e293b;
                color: #e2e8f0;
                border: 1px solid #475569;
                border-radius: 8px;
                padding: 6px 14px;
                font-size: 12px;
                font-weight: bold;
            }}
        """)

        wrapper_layout.addWidget(btn)
        wrapper._inner_btn = btn
        btn._icon_lbl = icon_lbl
        btn._text_lbl = text_lbl
        btn._icon_path = icon_path
        return wrapper

    def _toolbar_label_color(self):
        return "#e2e8f0" if self.dark_mode else "#000000"

    @staticmethod
    def _toolbar_label_qss(color):
        # colour only: the font is set as a QFont identical to the download rows' text
        # (QSS font properties would override it)
        return f"background: transparent; border: none; color: {color};"

    @staticmethod
    def _toolbar_label_font():
        f = QFont(IDM_FONT_FAMILY)
        f.setFamilies([IDM_FONT_FAMILY] + FlNameDelegate._bengali_fallbacks())
        f.setPixelSize(12)
        return f

    def _restyle_toolbar_labels(self):
        clr = self._toolbar_label_color()
        for name in ("_start_wrap", "_resume_wrap", "_cancel_wrap", "_clear_item_wrap", "_clear_wrap",
                     "_open_folder_wrap", "_yt_wrap", "_about_wrap", "_donate_wrap", "_exit_wrap"):
            w = getattr(self, name, None)
            lbl = getattr(getattr(w, "_inner_btn", None), "_text_lbl", None)
            if lbl is not None:
                lbl.setStyleSheet(self._toolbar_label_qss(clr))
                lbl.setFont(self._toolbar_label_font())

    def _open_selected_folder(self):
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 0)
        if not item:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if path and os.path.exists(path):
            open_and_select(path)
        elif path and os.path.isdir(os.path.dirname(path)):
            open_path(os.path.dirname(path))
            self._show_toast("File missing — opened its folder")
        else:
            self._show_toast("Folder not found on disk")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete and self.table.hasFocus():
            self.clear_item()
        super().keyPressEvent(event)

    def _build_ui(self):
        t = self._theme()
        central = QWidget()
        central.setObjectName("mainWindow")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._menubar = QMenuBar()
        self._update_menubar_style()

        self._gloss_menus = []

        def _bar_menu(title):
            m = GlossMenu(title, self._menubar, dark=self.dark_mode)
            self._menubar.addMenu(m)
            self._gloss_menus.append(m)
            return m

        file_menu = _bar_menu("File")
        yt_action = QAction("YouTube Downloader", self)
        yt_action.setShortcut("Ctrl+Y")
        yt_action.triggered.connect(lambda: self.open_youtube_dialog())
        file_menu.addAction(yt_action)
        file_menu.addSeparator()
        clear_all_action = QAction("Clear All Downloads…", self)
        clear_all_action.triggered.connect(self._confirm_clear_all)
        GlossMenu.tag(clear_all_action, "remove", danger=True)
        file_menu.addAction(clear_all_action)
        file_menu.addSeparator()
        quit_action = QAction("Quit", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self._quit_app)
        file_menu.addAction(quit_action)

        view_menu = _bar_menu("View")
        self._dark_action = QAction("Dark Mode", self)
        self._dark_action.setCheckable(True)
        self._dark_action.setChecked(self.dark_mode)
        self._dark_action.triggered.connect(self._toggle_dark_mode)
        view_menu.addAction(self._dark_action)
        view_menu.addSeparator()
        self._notif_action = QAction("Download Notifications", self)
        self._notif_action.setCheckable(True)
        self._notif_action.setChecked(self.notify_enabled)
        self._notif_action.triggered.connect(self._toggle_notifications)
        view_menu.addAction(self._notif_action)
        self._silent_action = QAction("Silent Downloads", self)
        self._silent_action.setCheckable(True)
        self._silent_action.setChecked(self.silent_downloads)
        self._silent_action.setToolTip("After you click Download, the download window "
                                       "closes and the download carries on in the list")
        self._silent_action.triggered.connect(self._toggle_silent_downloads)
        view_menu.addAction(self._silent_action)
        self._shutdown_action = QAction("Shut Down When Downloads Finish", self)
        self._shutdown_action.setCheckable(True)
        self._shutdown_action.setChecked(self.shutdown_on_finish)
        self._shutdown_action.triggered.connect(self._toggle_shutdown_on_finish)
        view_menu.addAction(self._shutdown_action)
        if _autostart_supported():
            self._autostart_action = QAction("Start with System", self)
            self._autostart_action.setCheckable(True)
            self._autostart_action.setChecked(autostart_enabled())
            self._autostart_action.triggered.connect(self._toggle_autostart)
            view_menu.addAction(self._autostart_action)
        view_menu.addSeparator()
        reset_cols_action = QAction("Reset Column Widths", self)
        reset_cols_action.triggered.connect(self._reset_column_widths)
        view_menu.addAction(reset_cols_action)

        help_menu = _bar_menu("Help")
        deps_action = QAction("Install Dependencies", self)
        deps_action.triggered.connect(self.install_dependencies)
        help_menu.addAction(deps_action)
        log_action = None
        if LOG_FILE:
            # Packaged Mac/Windows builds: the log is the only way to see why
            # a download failed, so make it one click to find and send.
            log_action = QAction("Show Log File", self)
            log_action.triggered.connect(lambda: open_and_select(LOG_FILE))
            help_menu.addAction(log_action)
        help_menu.addSeparator()
        about_action = QAction("About", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

        for _act, _glyph in ((yt_action, "youtube"), (quit_action, "quit"),
                             (self._dark_action, "moon"), (self._notif_action, "bell"),
                             (self._silent_action, "silent"),
                             (self._shutdown_action, "power"), (reset_cols_action, "columns"),
                             (deps_action, "deps"), (about_action, "info")):
            GlossMenu.tag(_act, _glyph)
        if log_action is not None:
            GlossMenu.tag(log_action, "info")
        if getattr(self, "_autostart_action", None) is not None:
            GlossMenu.tag(self._autostart_action, "sunrise")

        outer.addWidget(self._menubar)

        body = QWidget()
        root = QHBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._sidebar = GlassPane("tint")
        self._sidebar.setFixedWidth(250)
        self._sidebar.setObjectName("sidebar")
        sidebar_layout = QVBoxLayout(self._sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)

        from PyQt6.QtWidgets import QFrame, QScrollArea

        self._sidebar_title = QWidget()
        title_layout = QHBoxLayout(self._sidebar_title)
        title_layout.setContentsMargins(18, 16, 18, 12)
        title_layout.setSpacing(11)

        icon_label = QLabel()
        icon_label.setFixedSize(34, 34)
        icon_label.setScaledContents(True)
        pix = self.app_icon.pixmap(34, 34) if not self.app_icon.isNull() else None
        if pix is None or pix.isNull():
            script_dir = os.path.dirname(os.path.abspath(__file__))
            png_path = os.path.join(script_dir, "icons", "linux-downloader-128.png")
            if os.path.exists(png_path):
                pix = QPixmap(png_path).scaled(34, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if pix and not pix.isNull():
            icon_label.setPixmap(pix)
        title_layout.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        wordmark_col = QVBoxLayout()
        wordmark_col.setContentsMargins(0, 0, 0, 0)
        wordmark_col.setSpacing(1)
        self._title_label = GradientTextLabel(
            "LDM", family=self._title_font_family,
            size=16, letter_spacing=3,
        )
        wordmark_col.addWidget(self._title_label, 0, Qt.AlignmentFlag.AlignLeft)
        self._title_subtitle = FlatBearingLabel("BY FEROSPARK")
        self._title_subtitle.setObjectName("brandSubtitle")
        wordmark_col.addWidget(self._title_subtitle, 0, Qt.AlignmentFlag.AlignLeft)
        title_layout.addLayout(wordmark_col)
        title_layout.addStretch()
        sidebar_layout.addWidget(self._sidebar_title)

        # ── Variant C hero (dashboard) card ───────────────────────────────────
        hero_wrap = QWidget()
        hero_wrap_layout = QHBoxLayout(hero_wrap)
        hero_wrap_layout.setContentsMargins(14, 0, 14, 14)
        hero_wrap_layout.setSpacing(0)
        bolt_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "sidebar_icons", "bolt.svg",
        )
        self._hero_card = _SidebarHeroCard(
            font_family=getattr(self, "_plex_sans_family", "IBM Plex Sans"),
            mono_family=getattr(self, "_mono_font_family", "IBM Plex Mono"),
            bolt_svg_path=bolt_path,
        )
        hero_wrap_layout.addWidget(self._hero_card)
        sidebar_layout.addWidget(hero_wrap)

        # CATEGORIES caption row: "CATEGORIES"  ……  "72 total"
        # Categories live in their own card (11/17 blue-glass look)
        self._cat_card = QFrame()
        self._cat_card.setObjectName("catCard")
        cat_card_layout = QVBoxLayout(self._cat_card)
        cat_card_layout.setContentsMargins(0, 0, 0, 0)
        cat_card_layout.setSpacing(0)
        cat_card_wrap = QWidget()
        cat_card_wrap_layout = QHBoxLayout(cat_card_wrap)
        cat_card_wrap_layout.setContentsMargins(0, 0, 0, 0)
        cat_card_wrap_layout.addWidget(self._cat_card)

        cat_caption_wrap = QWidget()
        cat_caption_layout = QHBoxLayout(cat_caption_wrap)
        cat_caption_layout.setContentsMargins(14, 0, 14, 8)
        cat_caption_layout.setSpacing(0)
        self._cat_section_label = QLabel("CATEGORIES")
        self._cat_section_label.setObjectName("catSectionLabel")
        cat_caption_layout.addWidget(self._cat_section_label)
        cat_caption_layout.addStretch()
        self._cat_total_label = QLabel("0 total")
        self._cat_total_label.setObjectName("catTotalLabel")
        cat_caption_layout.addWidget(self._cat_total_label)
        cat_card_layout.addWidget(cat_caption_wrap)

        # Hidden sentinel kept for backwards compatibility (older code may touch it).
        self._sidebar_sep = QFrame()
        self._sidebar_sep.setObjectName("sidebarSep")
        self._sidebar_sep.setFixedHeight(0)
        self._sidebar_sep.setVisible(False)

        self._cat_scroll = QWidget()
        self._cat_scroll.setObjectName("catScroll")
        cat_layout = QVBoxLayout(self._cat_scroll)
        cat_layout.setContentsMargins(8, 0, 8, 0)
        cat_layout.setSpacing(2)

        self._cat_buttons = []
        self._cat_badges = []
        self._cat_accents = []  # kept (always invisible) so theme code can address them
        self._cat_icons = []
        self._cat_text_labels = []
        self._current_cat_row = 0
        for i, (label, emoji, color) in enumerate(CATEGORIES):
            btn = QWidget()
            btn.setObjectName(f"catBtn_{i}")
            btn.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_layout = QHBoxLayout(btn)
            btn_layout.setContentsMargins(8, 5, 8, 5)
            btn_layout.setSpacing(9)

            # Accent kept zero-width — Variant C has no left-bar accent.
            accent = QWidget()
            accent.setObjectName(f"catAccent_{i}")
            accent.setFixedWidth(0)
            accent.setFixedHeight(0)
            accent.setVisible(False)

            icon_lbl = QLabel()
            icon_lbl.setObjectName(f"catIcon_{i}")
            icon_lbl.setFixedSize(22, 22)
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            pix22 = self._render_category_icon(label, 22)
            if pix22 is not None:
                icon_lbl.setPixmap(pix22)
            btn_layout.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

            text_label = QLabel(label)
            text_label.setObjectName(f"catText_{i}")
            text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            btn_layout.addWidget(text_label, 1, Qt.AlignmentFlag.AlignVCenter)

            badge = QLabel("")
            badge.setObjectName(f"catBadge_{i}")
            badge.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            badge.setVisible(False)
            btn_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)

            btn.mousePressEvent = lambda e, idx=i: self._on_cat_clicked(idx)
            cat_layout.addWidget(btn)
            self._cat_buttons.append(btn)
            self._cat_badges.append(badge)
            self._cat_accents.append(accent)
            self._cat_icons.append(icon_lbl)
            self._cat_text_labels.append(text_label)

        cat_card_layout.addWidget(self._cat_scroll)
        sidebar_layout.addWidget(cat_card_wrap)
        sidebar_layout.addStretch(1)

        # ── Storage card ──────────────────────────────────────────────────────
        self._storage_card = self._build_storage_card()
        sidebar_layout.addWidget(self._storage_card)

        root.addWidget(self._sidebar)
        self._sidebar.add_card(self._hero_card, 16, 9)
        self._sidebar.add_card(self._storage_tile, 12, 6)

        self._content_widget = GlassPane("page")
        content_layout = QVBoxLayout(self._content_widget)
        content_layout.setContentsMargins(16, 14, 16, 10)
        content_layout.setSpacing(10)

        # Search + URL row
        top_row = QHBoxLayout()
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Search downloads")
        self._search_input.setFixedWidth(220)
        self._search_input.setFixedHeight(36)
        self._search_input.textChanged.connect(self.filter_by_search)
        self._search_input.addAction(_field_glyph_icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self._search_clear = self._search_input.addAction(_field_glyph_icon("clear"),
                                                          QLineEdit.ActionPosition.TrailingPosition)
        self._search_clear.setToolTip("Clear search")
        self._search_clear.setVisible(False)
        self._search_clear.triggered.connect(self._search_input.clear)
        self._search_input.textChanged.connect(lambda txt: self._search_clear.setVisible(bool(txt)))

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Paste URL here")
        self.url_input.setFixedHeight(36)
        self.url_input.returnPressed.connect(self.start_manual)
        self.url_input.addAction(_field_glyph_icon(URL_FIELD_GLYPH), QLineEdit.ActionPosition.LeadingPosition)
        self._url_action_btn = UrlActionButton(self.url_input)
        self._url_action_btn.clicked.connect(self._on_url_action)
        self._status_switch = StatusSwitch()
        self._status_switch.changed.connect(lambda _i: self._apply_filters())
        self._status_timer = QTimer(self)        # debounce: status cells change in bursts
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(150)
        self._status_timer.timeout.connect(self._refresh_status_switch)
        top_row.addWidget(self._search_input)
        top_row.addSpacing(8)
        top_row.addWidget(self._status_switch)
        top_row.addSpacing(8)
        top_row.addWidget(self.url_input)
        content_layout.addLayout(top_row)

        # ── Toolbar ──────────────────────────────────────────────────────────
        self._toolbar = QWidget()
        self._toolbar.setObjectName("toolbar")
        toolbar_layout = QHBoxLayout(self._toolbar)
        toolbar_layout.setContentsMargins(8, 8, 8, 8)
        toolbar_layout.setSpacing(6)

        # Toolbar buttons — squircle SVG icons loaded from assets/toolbar_icons/
        self._start_wrap       = self._make_toolbar_svg_btn("start.svg",   "Start\nDownloads the link in the URL box", "START")
        self._resume_wrap      = self._make_toolbar_svg_btn("resume.svg",  "Resume\nContinues the selected unfinished download", "RESUME")
        self._cancel_wrap      = self._make_toolbar_svg_btn("cancel.svg",  "Cancel\nStops the most recent running download", "CANCEL")
        self._clear_item_wrap  = self._make_toolbar_svg_btn("remove.svg",  "Remove\nRemoves the selected downloads from the list", "REMOVE")
        self._clear_wrap       = self._make_toolbar_svg_btn("clear.svg",   "Clear\nRemoves completed downloads from the list", "CLEAR")
        self._open_folder_wrap = self._make_toolbar_svg_btn("folder.svg",  "Open\nShows the selected download in its folder", "OPEN")
        self._yt_wrap          = self._make_toolbar_svg_btn("youtube.svg", "YouTube\nOpens the YouTube downloader", "YOUTUBE")
        self._about_wrap       = self._make_toolbar_svg_btn("about.svg",   "About\nAbout Ferospark LDM", "ABOUT")
        self._donate_wrap      = self._make_toolbar_svg_btn("donate.svg",  "Donate\nSupport development with Binance Pay", "DONATE")
        self._exit_wrap        = self._make_toolbar_svg_btn("exit.svg",    "Exit\nQuits LDM completely, tray icon included", "EXIT")

        # Extract inner buttons for signal connections
        self.start_btn = self._start_wrap._inner_btn
        self.resume_btn = self._resume_wrap._inner_btn
        self.cancel_btn = self._cancel_wrap._inner_btn
        self.clear_item_btn = self._clear_item_wrap._inner_btn
        self.clear_btn = self._clear_wrap._inner_btn
        self.open_folder_btn = self._open_folder_wrap._inner_btn
        self.yt_btn = self._yt_wrap._inner_btn
        self.about_btn = self._about_wrap._inner_btn
        self.donate_btn = self._donate_wrap._inner_btn
        self.exit_btn = self._exit_wrap._inner_btn

        for w in [self._start_wrap, self._resume_wrap, self._cancel_wrap,
                  self._clear_item_wrap, self._clear_wrap,
                  self._open_folder_wrap, self._yt_wrap,
                  self._about_wrap, self._donate_wrap, self._exit_wrap]:
            toolbar_layout.addWidget(w)
        toolbar_layout.addStretch()

        self.start_btn.clicked.connect(self.start_manual)
        self.resume_btn.clicked.connect(self._resume_selected)
        self.cancel_btn.clicked.connect(self.cancel_last)
        self.clear_item_btn.clicked.connect(self.clear_item)
        self.clear_btn.clicked.connect(self.clear_completed)
        self.open_folder_btn.clicked.connect(self._open_selected_folder)
        self.yt_btn.clicked.connect(lambda: self.open_youtube_dialog())
        self.about_btn.clicked.connect(self.show_about)
        self.donate_btn.clicked.connect(self._open_donate)
        self.exit_btn.clicked.connect(self._quit_app)

        content_layout.addWidget(self._toolbar)

        self.table = QTableWidget()
        # IDM-style list. Logical columns keep their old meaning (lots of code
        # reads them by index); col 7 is the painted-only Description, col 1
        # (progress) is hidden — Status shows the percent — and the header
        # shows them in IDM's order: name, size, status, description, rate,
        # date added, time left.
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels(["File Name", "Progress", "Size", "Transfer rate",
                                              "Time left", "Status", "Date Added", "Description"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for col in range(self.table.columnCount()):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        for col, width in IDM_COLUMN_WIDTHS.items():
            self.table.setColumnWidth(col, width)
        self.table.setColumnHidden(1, True)
        _hdr = self.table.horizontalHeader()
        for visual, logical in enumerate(IDM_COLUMN_ORDER):
            _hdr.moveSection(_hdr.visualIndex(logical), visual)
        _hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        _hdr.setStretchLastSection(False)
        _hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # ── Restore saved column widths (own key: the card layout's saved
        # widths had Speed/ETA at 0 px) ──────────────────────────────
        saved_widths = self._settings.get("idm_column_widths", {})
        for col_str, width in saved_widths.items():
            if int(col_str) != 0:
                self.table.setColumnWidth(int(col_str), width)
        self.table.horizontalHeader().setMinimumSectionSize(40)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(FL_ROW_HEIGHT)
        self.table.setIconSize(QSize(18, 18))
        self.table.setAlternatingRowColors(False)
        self.table.setSortingEnabled(False)
        self.table.horizontalHeader().sectionClicked.connect(self._sort_by_column)
        self.table.horizontalHeader().sectionResized.connect(self._on_column_resized)

        # File-list redesign delegates — one per column. See the README in
        # LDM_file_list_v1/ for the visual spec they implement.
        sans = getattr(self, "_plex_sans_family", "IBM Plex Sans")
        mono = getattr(self, "_mono_font_family", "IBM Plex Mono")
        self._fl_name_delegate     = IdmNameDelegate(self.table, sans, mono)
        self._fl_progress_delegate = FlProgressDelegate(self.table, sans, mono)   # hidden column
        self._fl_downloaded_delegate = IdmSizeDelegate(self.table, sans, mono)
        self._fl_speed_delegate    = IdmRateDelegate(self.table, sans, mono)
        self._fl_eta_delegate      = IdmTimeLeftDelegate(self.table, sans, mono)
        self._fl_status_delegate   = IdmStatusDelegate(self.table, sans, mono)
        self._fl_date_delegate     = IdmDateDelegate(self.table, sans, mono)
        self._fl_desc_delegate     = IdmDescriptionDelegate(self.table, sans, mono)
        self.table.setItemDelegateForColumn(0, self._fl_name_delegate)
        self.table.setItemDelegateForColumn(1, self._fl_progress_delegate)
        self.table.setItemDelegateForColumn(2, self._fl_downloaded_delegate)
        self.table.setItemDelegateForColumn(3, self._fl_speed_delegate)
        self.table.setItemDelegateForColumn(4, self._fl_eta_delegate)
        self.table.setItemDelegateForColumn(5, self._fl_status_delegate)
        self.table.setItemDelegateForColumn(6, self._fl_date_delegate)
        self.table.setItemDelegateForColumn(7, self._fl_desc_delegate)
        # Kept for compatibility with code that reads `progress_delegate`.
        self.progress_delegate = self._fl_progress_delegate

        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_context_menu)
        # Keys shown as hints in the right-click menu (Del is handled in keyPressEvent).
        for _seqs, _fn in ((("Return", "Enter"), self._row_open),
                           (("Ctrl+Return", "Ctrl+Enter"), self._row_open_folder),
                           (("F2",), self._row_rename),
                           (("Alt+Return", "Alt+Enter"), self._show_properties),
                           (("Ctrl+C",), self._row_copy_link)):
            for _seq in _seqs:
                _sc = QShortcut(QKeySequence(_seq), self.table)
                _sc.setContext(Qt.ShortcutContext.WidgetShortcut)
                _sc.activated.connect(lambda f=_fn: self._on_current_row(f))

        self._table_stack = QStackedWidget()
        self._table_stack.addWidget(self.table)

        self._empty_state = QWidget()
        self._empty_state.setObjectName("emptyState")
        empty_layout = QVBoxLayout(self._empty_state)
        empty_layout.setContentsMargins(20, 20, 20, 20)
        empty_layout.setSpacing(12)
        empty_layout.addStretch()

        self._empty_icon = QLabel()
        self._empty_icon.setObjectName("emptyIcon")
        _pix = self._empty_state_icon_pixmap(80)
        if _pix is not None:
            self._empty_icon.setPixmap(_pix)
        else:
            self._empty_icon.setText("⬇")
        self._empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_icon)

        self._empty_title = QLabel("No downloads yet")
        self._empty_title.setObjectName("emptyTitle")
        self._empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_title)

        self._empty_hint = QLabel("Paste a URL above or use the browser extension")
        self._empty_hint.setObjectName("emptyHint")
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint.setWordWrap(True)
        empty_layout.addWidget(self._empty_hint)

        empty_layout.addStretch()
        self._table_stack.addWidget(self._empty_state)

        content_layout.addWidget(self._table_stack)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.model().rowsInserted.connect(lambda *_: self._update_empty_state())
        self.table.model().rowsRemoved.connect(lambda *_: self._update_empty_state())

        # Status bar — summary text on the left, speed/ETA chip on the right.
        # The chip surfaces speed and ETA for the currently selected
        # downloading row (the columns themselves are hidden from the table).
        self._status_row = FooterBar()      # paints the frame + counts itself
        status_row_layout = QHBoxLayout(self._status_row)
        status_row_layout.setContentsMargins(14, 0, 14, 0)
        status_row_layout.setSpacing(12)
        self._status_bar = self._status_row
        status_row_layout.addStretch(1)

        self._status_metric = QWidget()
        self._status_metric.setObjectName("statusMetric")
        metric_layout = QHBoxLayout(self._status_metric)
        metric_layout.setContentsMargins(0, 0, 0, 0)
        metric_layout.setSpacing(14)
        mono = getattr(self, "_mono_font_family", "IBM Plex Mono")
        speed_font = QFont(IDM_FONT_FAMILY); speed_font.setPixelSize(12); speed_font.setWeight(QFont.Weight.DemiBold)
        eta_font   = QFont(IDM_FONT_FAMILY); eta_font.setPixelSize(12); eta_font.setWeight(QFont.Weight.DemiBold)
        self._status_speed_label = QLabel("")
        self._status_speed_label.setFont(speed_font)
        self._status_speed_label.setStyleSheet("color: #16a34a; background: transparent;")
        self._status_eta_label = QLabel("")
        self._status_eta_label.setFont(eta_font)
        self._status_eta_label.setStyleSheet("color: #475569; background: transparent;")
        metric_layout.addWidget(self._status_speed_label)
        metric_layout.addWidget(self._status_eta_label)
        self._status_metric.hide()
        status_row_layout.addWidget(self._status_metric, 0, Qt.AlignmentFlag.AlignRight)

        content_layout.addWidget(self._status_row)
        self._content_widget.add_card(self._search_input, 10, 5)
        self._content_widget.add_card(self.url_input, 10, 5)
        self._content_widget.add_card(self._status_switch, 10, 5)
        self.table.itemChanged.connect(self._on_table_item_changed)
        self._content_widget.add_card(self._toolbar, 20, 8)
        self._content_widget.add_card(self.table, 10, 8)
        self._content_widget.add_card(self._status_row, 9, 5)

        root.addWidget(self._content_widget)
        outer.addWidget(body)

    def _update_menubar_style(self):
        t = self._theme()
        d = self.dark_mode
        for m in getattr(self, "_gloss_menus", []):
            m.set_dark(d)
        bar_top, bar_bot = ("#243044", "#1b2536") if d else ("#ffffff", "#eef2f7")
        bar_line = "#3b4b66" if d else "#9db1c9"
        hov_bg, hov_bd = ("rgba(92,184,242,0.16)", "rgba(92,184,242,0.35)") if d else ("#e6f0fd", "#bfd7f7")
        self._menubar.setStyleSheet(f"""
            QMenuBar {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {bar_top}, stop:1 {bar_bot});
                color: {t['text']};
                border-bottom: 1px solid {bar_line};
                font-family: 'Segoe UI';
                font-size: 13px;
                padding: 2px 6px;
            }}
            QMenuBar::item {{
                padding: 4px 12px;
                border: 1px solid transparent;
                border-radius: 7px;
                background: transparent;
            }}
            QMenuBar::item:selected {{
                background: {hov_bg};
                border: 1px solid {hov_bd};
            }}
            QMenuBar::item:pressed {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #8fd3fa, stop:0.5 #2b8fdd, stop:1 #1766ab);
                border: 1px solid #145a97;
                color: #ffffff;
            }}
            QToolTip {{
                background-color: {t['surface']};
                color: {t['text']};
                border: 1px solid {t['border']};
                border-radius: 6px;
                padding: 5px 10px;
                font-size: 12px;
            }}
        """)

    def _apply_table_style(self):
        t = self._theme()

        # The row interiors are painted by custom delegates, not QSS, so push the
        # current theme to them here (and repaint) — otherwise the rows stay white
        # in dark mode while the rest of the chrome goes dark.
        for _name in ("_fl_name_delegate", "_fl_progress_delegate",
                      "_fl_downloaded_delegate", "_fl_speed_delegate",
                      "_fl_eta_delegate", "_fl_status_delegate", "_fl_date_delegate",
                      "_fl_desc_delegate"):
            _d = getattr(self, _name, None)
            if _d is not None:
                _d.dark = self.dark_mode
        if self.table is not None:
            self.table.viewport().update()

        # Card chrome — surface, 14px radius, thin border, soft shadow.
        # Delegates paint each row's interior; the table itself only provides
        # the outer card and the header strip.
        # Glass scrollbar (11/14): recessed track + glossy blue handle like the storage bar
        _sb_stops = (("#0c1422", "#1a2540", "#141d30") if self.dark_mode
                     else ("#cfd6df", "#e9edf2", "#f4f6f9"))
        _sb_track_v = ("qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 %s, stop:0.35 %s, stop:1 %s)" % _sb_stops)
        _sb_track_h = ("qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 %s, stop:0.35 %s, stop:1 %s)" % _sb_stops)
        _sb_line = "#2a3a55" if self.dark_mode else "#b9c2ce"
        if getattr(self, "_list_frame", None) is None:
            self._list_frame = ListFrameOverlay(self.table)
        _pane = self._content_widget
        _ty = self.table.mapTo(_pane, QPoint(0, 0)).y() if self.table.window() is _pane.window() else 0
        _bot = _pane.color_at(_ty + self.table.height()).darker(108)     # sits in the card's shadow
        self._list_frame.set_colors(_pane.color_at(_ty), "#3b4b66" if self.dark_mode else "#b4bfcd", _bot)
        self._list_frame.set_backdrop(_pane)
        self.table.setStyleSheet(f"""
            QTableWidget {{
                background-color: {t['surface']};
                border: none;      /* frame is drawn by ListFrameOverlay */
                gridline-color: transparent;
                outline: none;
                selection-background-color: {t['selected']};
                selection-color: {t['selected_text']};
                font-size: 13px;
                color: {t['text']};
            }}
            QTableWidget::item {{
                padding: 0px;
                border: none;
            }}
            QTableWidget::item:selected {{
                background-color: {t['selected']};
                color: {t['selected_text']};
            }}
            QHeaderView::section {{
                background-color: {'#1e293b' if self.dark_mode else '#ffffff'};
                color: {t['text'] if self.dark_mode else '#1a1a1a'};
                font-family: '{IDM_FONT_FAMILY}';
                font-size: 12px;
                font-weight: 400;
                padding: 0px 6px;
                border: none;
                border-right: 1px solid {'#334155' if self.dark_mode else '#e5e5e5'};
                border-bottom: 1px solid {'#334155' if self.dark_mode else '#d5d5d5'};
            }}
            QHeaderView::section:first {{
                padding-left: 28px;
            }}
            QHeaderView::section:last {{
                border-right: none;
            }}
            QHeaderView::section:hover {{
                background-color: {'#26334a' if self.dark_mode else '#d9ebf9'};
            }}
            QHeaderView {{
                background-color: {t['header']};
            }}
            QScrollBar:vertical {{
                background: {_sb_track_v};
                width: 14px;
                margin: 0;
                border-left: 1px solid {_sb_line};
            }}
            QScrollBar::handle:vertical {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8fd3fa, stop:0.4 #5cc0f5, stop:0.5 #1d7fd1, stop:1 #1766ab);
                border: 1px solid #14568f;
                border-radius: 5px;
                min-height: 36px;
                margin: 2px 1px 2px 1px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #b5e3fd, stop:0.4 #7fd0fa, stop:0.5 #2f93e6, stop:1 #1e78c6);
            }}
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical {{
                height: 0; border: none; background: none;
            }}
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical {{
                background: none;
            }}
            QScrollBar:horizontal {{
                background: {_sb_track_h};
                height: 14px;
                margin: 0;
                border-top: 1px solid {_sb_line};
            }}
            QScrollBar::handle:horizontal {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #8fd3fa, stop:0.4 #5cc0f5, stop:0.5 #1d7fd1, stop:1 #1766ab);
                border: 1px solid #14568f;
                border-radius: 5px;
                min-width: 36px;
                margin: 1px 2px 1px 2px;
            }}
            QScrollBar::handle:horizontal:hover {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #b5e3fd, stop:0.4 #7fd0fa, stop:0.5 #2f93e6, stop:1 #1e78c6);
            }}
            QScrollBar::add-line:horizontal,
            QScrollBar::sub-line:horizontal {{
                width: 0; border: none; background: none;
            }}
            QScrollBar::add-page:horizontal,
            QScrollBar::sub-page:horizontal {{
                background: none;
            }}
        """)

        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(FL_ROW_HEIGHT)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)

        # Qt CSS doesn't support letter-spacing reliably on headers — apply via QFont
        header_font = QFont(IDM_FONT_FAMILY)
        header_font.setPixelSize(12)
        header_font.setWeight(QFont.Weight.Normal)
        self.table.horizontalHeader().setFont(header_font)
        self.table.horizontalHeader().setFixedHeight(26)

    def _apply_theme(self):
        t = self._theme()
        accent = t.get("accent", "#2f81f7")
        GlossTip.dark = self.dark_mode

        # ── Main window ───────────────────────────────────────────────────────
        self.centralWidget().setStyleSheet(f"""
            QWidget#mainWindow {{
                background-color: {t['bg']};
                color: {t['text']};
                font-family: -apple-system, 'Segoe UI', Ubuntu, sans-serif;
            }}
        """)

        # ── Menubar ────────────────────────────────────────────────────────────
        self._update_menubar_style()

        self._restyle_toolbar_labels()

        # ── Sidebar ────────────────────────────────────────────────────────────
        d = self.dark_mode
        self._sidebar.set_dark(d)
        self._content_widget.set_dark(d)
        self._status_switch.set_dark(d)
        self._sidebar.setStyleSheet("")
        self._cat_card.setStyleSheet(f"""
            QFrame#catCard {{ background: transparent; border: none; }}
        """)
        self._sidebar_title.setStyleSheet(f"""
            background-color: transparent;
            border-bottom: none;
        """)
        self._title_label.set_accent(accent)
        # Ember app icon colours: warm yellow → orange → red, same in light and dark
        self._title_label.set_stops([(0.0, "#ffc94d"), (0.5, "#ff8a1f"), (1.0, "#e0301e")])
        # Color is applied via setColor() (FlatBearingLabel ignores QSS color
        # because it does its own painting). The QSS only sets font geometry.
        self._title_subtitle.setColor(t['faint'])
        self._title_subtitle.setStyleSheet(f"""
            QLabel#brandSubtitle {{
                font-size: 10px;
                font-weight: 600;
                letter-spacing: 0.5px;
                background: transparent;
            }}
        """)

        # Hidden — kept for compatibility with the old layout.
        self._sidebar_sep.setStyleSheet("QFrame#sidebarSep { background: transparent; }")

        self._cat_section_label.setStyleSheet(f"""
            QLabel#catSectionLabel {{
                color: {t['faint']};
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 1.2px;
                background: transparent;
            }}
        """)
        if hasattr(self, "_cat_total_label"):
            self._cat_total_label.setStyleSheet(f"""
                QLabel#catTotalLabel {{
                    color: {t['faint']};
                    font-family: '{getattr(self, '_mono_font_family', 'IBM Plex Mono')}';
                    font-size: 10px;
                    font-weight: 600;
                    background: transparent;
                }}
            """)
        self._cat_scroll.setStyleSheet(f"""
            QWidget#catScroll {{ background: transparent; }}
        """)
        self._style_cat_buttons()
        self._style_storage_card()
        self._style_empty_state()

        # ── Content area ───────────────────────────────────────────────────────
        self._content_widget.setStyleSheet("")      # GlassPane paints the page itself

        # ── Inputs ─────────────────────────────────────────────────────────────
        _in_shade = "#0a1220" if self.dark_mode else "#dfe4ea"
        _in_edge = "#475a78" if self.dark_mode else "#a3afbf"
        input_style = f"""
            QLineEdit {{
                background-color: qlineargradient(x1:0,y1:0,x2:0,y2:1,
                    stop:0 {_in_shade}, stop:0.16 {t['input_bg']}, stop:1 {t['input_bg']});
                color: {t['text']};
                border: 2px solid {_in_edge};
                border-radius: 10px;
                padding: 0px 8px;
                font-size: 13px;
            }}
            QLineEdit:focus {{
                border: 2px solid {accent};
                background-color: qlineargradient(x1:0,y1:0,x2:0,y2:1,
                    stop:0 {_in_shade}, stop:0.16 {t['input_focus']}, stop:1 {t['input_focus']});
            }}
            QLineEdit::placeholder {{
                color: {t['faint']};
            }}
        """
        self.url_input.setStyleSheet(input_style)
        self._search_input.setStyleSheet(input_style)

        # ── Toolbar ────────────────────────────────────────────────────────────
        _tb = ("stop:0 #2a3850, stop:0.5 #222e42, stop:1 #1a2434" if d
               else "stop:0 #ffffff, stop:0.5 #f4f8fc, stop:1 #e3ecf6")
        self._toolbar.setStyleSheet(f"""
            QWidget#toolbar {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, {_tb});
                border: 1px solid {'#34435c' if d else '#9db1c9'};
                border-radius: 20px;
            }}
        """)
        # Shadows under the toolbar / sidebar cards are painted by GlassPane now.
        self._toolbar.setGraphicsEffect(None)
        self._sidebar.setGraphicsEffect(None)

        # ── Table ──────────────────────────────────────────────────────────────
        self._apply_table_style()

        # ── Status bar ─────────────────────────────────────────────────────────
        self._status_bar.set_dark(self.dark_mode)
        _chip = "#5cc0f5" if self.dark_mode else "#1d7fd1"
        self._status_speed_label.setStyleSheet(f"color: {_chip}; background: transparent;")
        self._status_eta_label.setStyleSheet(f"color: {_chip}; background: transparent;")

        # ── Update progress delegate dark flag ─────────────────────────────────
        for row_info in self.all_rows:
            row = row_info["row"]
            prog_item = self.table.item(row, 1)
            if prog_item:
                prog_item.setData(Qt.ItemDataRole.UserRole + 3, self.dark_mode)
        self.table.viewport().update()

    def _toggle_dark_mode(self):
        self.dark_mode = not self.dark_mode
        self._dark_action.setChecked(self.dark_mode)
        self._settings["dark_mode"] = self.dark_mode
        save_settings(self._settings)
        self._apply_theme()

    def _toggle_silent_downloads(self):
        self.silent_downloads = not self.silent_downloads
        self._silent_action.setChecked(self.silent_downloads)
        self._settings["silent_downloads"] = self.silent_downloads
        save_settings(self._settings)
        self._show_toast("Silent downloads on: windows close once a download starts"
                         if self.silent_downloads else
                         "Silent downloads off: download windows stay open")

    def _wire_background(self, dialog):
        """Give a downloader dialog its "Run in Background" button and the
        Silent Downloads behaviour. Hidden dialogs keep downloading; a finished
        or cancelled one closes itself without ever showing again, while one
        that failed comes back so its Retry / Update buttons can be used."""
        btn = QPushButton("Run in Background")
        btn.setStyleSheet(_dialog_btn_qss(dialog.theme, "secondary"))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip("Hide this window. The download keeps going and its "
                       "progress shows in LDM's list.")
        btn.setVisible(False)
        btn.clicked.connect(dialog.send_to_background)
        dialog.footer_layout.insertWidget(0, btn)
        dialog._bg_btn = btn

        def _started(url, _name, _folder):
            self._dl_windows[url] = dialog
            btn.setVisible(True)
            if self.silent_downloads:
                QTimer.singleShot(250, dialog.send_to_background)

        def _finished(url, msg):
            btn.setVisible(False)
            if not dialog._backgrounded:
                return
            if msg in ("Finished", "Cancelled") or msg.startswith("Error: Cancelled"):
                if self._dl_windows.get(url) is dialog:
                    self._dl_windows.pop(url, None)
                QTimer.singleShot(0, dialog.close)
            else:
                dialog.bring_back()

        dialog.download_started.connect(_started)
        dialog.download_finished.connect(_finished)
        dialog.finished.connect(lambda *_: [self._dl_windows.pop(u, None) for u, d
                                            in list(self._dl_windows.items()) if d is dialog])

    def _toggle_notifications(self):
        self.notify_enabled = not self.notify_enabled
        self._notif_action.setChecked(self.notify_enabled)
        self._settings["notifications"] = self.notify_enabled
        save_settings(self._settings)

    def _toggle_autostart(self):
        want = not autostart_enabled()
        if set_autostart(want):
            self._show_toast("LDM will start in the tray when you log in" if want
                             else "LDM won't start when you log in")
        else:
            self._show_toast("Couldn't change the startup setting")
        self._autostart_action.setChecked(autostart_enabled())

    def _toggle_shutdown_on_finish(self):
        self.shutdown_on_finish = not self.shutdown_on_finish
        self._shutdown_action.setChecked(self.shutdown_on_finish)
        if self.shutdown_on_finish:
            self._show_toast("PC will shut down when all downloads finish")
        else:
            self._show_toast("Auto shutdown disabled")

    def _has_active_downloads(self):
        for row in range(self.table.rowCount()):
            stat = self.table.item(row, 5)
            if stat and stat.text() in ("Downloading", "Queued"):
                return True
        return False

    def _maybe_shutdown(self):
        if not self.shutdown_on_finish:
            return
        if self._has_active_downloads():
            return
        if self._shutdown_dialog is not None:
            return
        self._begin_shutdown_countdown()

    def _begin_shutdown_countdown(self):
        seconds = 30
        dlg = QDialog(self)
        dlg.setWindowTitle("Shutting Down")
        dlg.setModal(True)
        layout = QVBoxLayout(dlg)
        label = QLabel()
        label.setWordWrap(True)
        layout.addWidget(label)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

        state = {"remaining": seconds}
        def render():
            label.setText(
                f"All downloads finished.\n\n"
                f"PC will shut down in {state['remaining']} seconds."
            )
        render()

        timer = QTimer(dlg)
        timer.setInterval(1000)

        def tick():
            state["remaining"] -= 1
            if state["remaining"] <= 0:
                timer.stop()
                dlg.accept()
                self._do_shutdown()
                return
            render()
        timer.timeout.connect(tick)

        def on_cancel():
            timer.stop()
            self.shutdown_on_finish = False
            self._shutdown_action.setChecked(False)
            dlg.reject()
        cancel_btn.clicked.connect(on_cancel)
        dlg.finished.connect(lambda _=None: setattr(self, "_shutdown_dialog", None))

        self._shutdown_dialog = dlg
        timer.start()
        dlg.show()

    def _do_shutdown(self):
        try:
            subprocess.Popen(
                ["shutdown", "/s", "/t", "0"] if IS_WIN else
                ["osascript", "-e", 'tell app "System Events" to shut down'] if IS_MAC else
                ["systemctl", "poweroff"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            self._show_toast(f"Shutdown failed: {e}")

    def _reset_column_widths(self):
        for col, width in IDM_COLUMN_WIDTHS.items():
            self.table.setColumnWidth(col, width)
        self._settings["idm_column_widths"] = {}
        save_settings(self._settings)


    def _update_category_counts(self):
        counts = {cat[0]: 0 for cat in CATEGORIES}
        for row_info in self.all_rows:
            cat = row_info.get("category", "Others")
            if cat in counts:
                counts[cat] += 1
            counts["All Downloads"] += 1

        for i, (label, emoji, color) in enumerate(CATEGORIES):
            count = counts.get(label, 0)
            badge = self._cat_badges[i]
            if count > 0:
                badge.setText(str(count))
                badge.setVisible(True)
            else:
                badge.setText("")
                badge.setVisible(False)

        if hasattr(self, "_cat_total_label"):
            self._cat_total_label.setText(f"{counts.get('All Downloads', 0)} total")
        if hasattr(self, "_status_timer"):
            self._status_timer.start()
        self._refresh_hero_card()

    def _on_column_resized(self, col, old_width, new_width):
        if col in (0, 1) or new_width <= 0:      # name stretches; progress is hidden
            return
        widths = self._settings.setdefault("idm_column_widths", {})
        widths[str(col)] = new_width
        save_settings(self._settings)

    def _sort_by_column(self, col):
        if col in (1, 7):
            return  # progress is hidden; description is painted, not stored
        self.table.sortItems(col, Qt.SortOrder.AscendingOrder)

    def _on_cat_clicked(self, index):
        self._current_cat_row = index
        self._style_cat_buttons()
        self.filter_by_category(index)

    def _style_cat_buttons(self):
        t = THEMES["dark" if self.dark_mode else "light"]
        text_color = "#0f172a" if not self.dark_mode else t['text']
        mono = getattr(self, "_mono_font_family", "IBM Plex Mono")
        # Selected row = framed glass highlight, same blues as the toolbar frame (11/17)
        if self.dark_mode:
            sel_grad, sel_edge = "stop:0 rgba(92,184,242,0.24), stop:1 rgba(92,184,242,0.10)", "#3d6a9c"
        else:
            sel_grad, sel_edge = "stop:0 #f3f9ff, stop:1 #c6defa", "#84acdd"
        for i, (label, emoji, color) in enumerate(CATEGORIES):
            btn = self._cat_buttons[i]
            badge = self._cat_badges[i]
            is_sel = (i == self._current_cat_row)
            r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
            if is_sel:
                btn.setStyleSheet(f"""
                    QWidget#catBtn_{i} {{
                        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, {sel_grad});
                        border: 1px solid {sel_edge};
                        border-radius: 7px;
                    }}
                    QLabel#catText_{i} {{
                        color: {color};
                        font-size: 12px;
                        font-weight: 700;
                        background: transparent;
                    }}
                """)
                badge.setStyleSheet(f"""
                    QLabel#catBadge_{i} {{
                        color: {color};
                        font-family: '{mono}';
                        font-size: 10.5px;
                        font-weight: 700;
                        background: transparent;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QWidget#catBtn_{i} {{
                        background: transparent;
                        border: 1px solid transparent;
                        border-radius: 7px;
                    }}
                    QWidget#catBtn_{i}:hover {{
                        background: rgba({r},{g},{b}, 0.06);
                    }}
                    QLabel#catText_{i} {{
                        color: {text_color};
                        font-size: 12px;
                        font-weight: 500;
                        background: transparent;
                    }}
                """)
                badge.setStyleSheet(f"""
                    QLabel#catBadge_{i} {{
                        color: #94a3b8;
                        font-family: '{mono}';
                        font-size: 10.5px;
                        font-weight: 600;
                        background: transparent;
                    }}
                """)

    def _style_storage_card(self):
        if not hasattr(self, "_storage_card"):
            return
        if hasattr(self, "_storage_tile"):
            self._storage_tile.set_dark(self.dark_mode)
        self._storage_card.setStyleSheet("""
            QWidget#storageCard { background: transparent; }
            QWidget#storageInner { background: transparent; border: none; }
        """)

    def _update_empty_state(self):
        if not hasattr(self, "_table_stack"):
            return
        is_empty = self.table.rowCount() == 0
        self._table_stack.setCurrentIndex(1 if is_empty else 0)
        self._content_widget.update()        # the list's shadow comes and goes with it

    def _empty_state_icon_pixmap(self, size):
        """The LDM app icon for the empty list, rendered sharp at the screen's scale."""
        dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 1.0
        icon = getattr(self, "app_icon", None)
        if icon is None or icon.isNull():
            script_dir = os.path.dirname(os.path.abspath(__file__))
            for name in ("icons/linux-downloader.svg", "icons/linux-downloader-256.png"):
                path = os.path.join(script_dir, name)
                if os.path.exists(path):
                    icon = QIcon(path)
                    break
        if icon is None or icon.isNull():
            return None
        pix = icon.pixmap(QSize(size, size), dpr)
        return None if pix.isNull() else pix

    def _style_empty_state(self):
        if not hasattr(self, "_empty_state"):
            return
        t = THEMES["dark" if self.dark_mode else "light"]
        self._empty_state.setStyleSheet("QWidget#emptyState { background: transparent; }")
        self._empty_icon.setStyleSheet(
            f"QLabel#emptyIcon {{ color: {t['faint']}; font-size: 56px; background: transparent; }}"
        )
        self._empty_title.setStyleSheet(
            f"QLabel#emptyTitle {{ color: {t['muted']}; font-size: 16px; font-weight: 600; background: transparent; }}"
        )
        self._empty_hint.setStyleSheet(
            f"QLabel#emptyHint {{ color: {t['faint']}; font-size: 13px; background: transparent; }}"
        )

    FINISHED_STATES = ("Finished", "File Missing")     # missing = downloaded, then moved

    def _row_is_finished(self, row):
        it = self.table.item(row, 5)
        return bool(it) and it.text() in self.FINISHED_STATES

    def _row_passes_filters(self, row, category, search_text=None):
        """Category (sidebar) AND search box AND the All/Unfinished/Finished switch."""
        current_cat = CATEGORIES[self._current_cat_row][0]
        if current_cat != "All Downloads" and category != current_cat:
            return False
        if search_text is None:
            search_text = self._search_input.text().lower().strip()
        if search_text:
            name_item = self.table.item(row, 0)
            if search_text not in (name_item.text().lower() if name_item else ""):
                return False
        mode = self._status_switch.index() if hasattr(self, "_status_switch") else 0
        if mode:
            fin = self._row_is_finished(row)
            if (mode == 1 and fin) or (mode == 2 and not fin):
                return False
        return True

    def _apply_filters(self):
        text = self._search_input.text().lower().strip()
        for row_info in self.all_rows:
            row = row_info["row"]
            self.table.setRowHidden(row, not self._row_passes_filters(row, row_info["category"], text))

    def filter_by_search(self, text):
        self._apply_filters()

    def filter_by_category(self, index):
        self._apply_filters()
        self._refresh_status_switch(refilter=False)     # counts follow the chosen category

    def _on_table_item_changed(self, item):
        if item.column() == 5:
            self._status_timer.start()

    def _refresh_status_switch(self, refilter=True):
        """Counts on the switch (within the chosen category); re-filter if it is active."""
        if not hasattr(self, "_status_switch"):
            return
        current_cat = CATEGORIES[self._current_cat_row][0]
        total = fin = 0
        for row_info in self.all_rows:
            if current_cat != "All Downloads" and row_info.get("category") != current_cat:
                continue
            total += 1
            if self._row_is_finished(row_info["row"]):
                fin += 1
        self._status_switch.set_counts(total, total - fin, fin)
        if refilter and self._status_switch.index():
            self._apply_filters()

    def install_dependencies(self):
        if IS_WIN or IS_MAC:
            QMessageBox.information(
                self, "Dependencies",
                "This build already includes everything LDM needs "
                "(Python, yt-dlp, ffmpeg, ffprobe and Deno).\n\n"
                "If a site stops working, use \"Update yt-dlp\" in the download "
                "window to fetch the newest yt-dlp.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Install Dependencies")
        dialog.setMinimumWidth(520)
        dialog.setStyleSheet("""
            QDialog { background-color: #ffffff; color: #1e293b; }
            QLabel { color: #1e293b; font-size: 13px; }
            QPushButton { border-radius: 6px; font-size: 12px; font-weight: 600; padding: 6px 14px; border: none; }
            QLineEdit { border-radius: 6px; padding: 7px 10px; font-family: monospace; font-size: 12px; border: 1px solid #334155; }
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("Install Dependencies")
        title.setStyleSheet("font-size: 16px; font-weight: bold; color: #2563eb;")
        layout.addWidget(title)

        intro = QLabel("Open a terminal and run these 3 commands one by one:")
        intro.setStyleSheet("color: #64748b; font-size: 12px;")
        layout.addWidget(intro)

        commands = [
    ("1. System packages  (ffmpeg, curl, PyQt6 SVG)",
     "sudo apt install -y ffmpeg curl python3-pyqt6.qtsvg"),
    ("2. Python packages  (PyQt6, requests, yt-dlp, curl_cffi, pycryptodome)",
     "pip install -U PyQt6 requests yt-dlp \"curl_cffi>=0.10,<0.15\" pycryptodome --break-system-packages"),
    ("3. Deno  —  JavaScript runtime required for YouTube",
     "curl -fsSL https://deno.land/install.sh | sh && sudo ln -sf ~/.deno/bin/deno /usr/local/bin/deno"),
]

        for label_text, cmd in commands:
            lbl = QLabel(label_text)
            lbl.setStyleSheet("font-size: 12px; font-weight: bold; color: #334155; margin-top: 4px;")
            layout.addWidget(lbl)
            cmd_row = QHBoxLayout()
            cmd_box = QLineEdit(cmd)
            cmd_box.setReadOnly(True)
            cmd_box.setStyleSheet("""
                QLineEdit {
                    background-color: #1e293b; color: #22c55e;
                    border: 1px solid #334155; border-radius: 6px;
                    padding: 7px 10px; font-family: monospace; font-size: 12px;
                }
            """)
            copy_btn = QPushButton("Copy")
            copy_btn.setFixedWidth(64)
            copy_btn.setStyleSheet("QPushButton { background-color: #2563eb; color: white; } QPushButton:hover { background-color: #1d4ed8; }")
            copy_btn.clicked.connect(lambda _, c=cmd, b=copy_btn: self._copy_cmd(c, b))
            cmd_row.addWidget(cmd_box)
            cmd_row.addWidget(copy_btn)
            layout.addLayout(cmd_row)

        note = QLabel("After installing, restart the app. Deno is required for YouTube downloads.")
        note.setStyleSheet("color: #94a3b8; font-size: 11px; margin-top: 4px;")
        note.setWordWrap(True)
        layout.addWidget(note)

        close_btn = QPushButton("Close")
        close_btn.setStyleSheet("QPushButton { background-color: #f1f5f9; color: #475569; border: 1px solid #e2e8f0; } QPushButton:hover { background-color: #e2e8f0; }")
        close_btn.clicked.connect(dialog.close)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)
        dialog.exec()

    def show_about(self):
        t = self._theme()
        accent = t.get("accent", "#2563eb")
        dialog = QDialog(self)
        dialog.setWindowTitle("About")
        dialog.setFixedWidth(380)
        dialog.setStyleSheet(f"""
            QDialog {{
                background-color: {t['surface']};
                color: {t['text']};
            }}
            QLabel {{ color: {t['text']}; background: transparent; }}
            QPushButton {{ border-radius: 14px; font-size: 13px; font-weight: 600; padding: 10px 24px; border: none; }}
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        if not self.app_icon.isNull():
            icon_label = QLabel()
            icon_label.setPixmap(self.app_icon.pixmap(56, 56))
            icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_label.setStyleSheet("background: transparent;")
            layout.addWidget(icon_label)

        layout.addSpacing(8)

        name_label = QLabel("Ferospark LDM")
        name_label.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {t['text']};")
        name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(name_label)

        version_label = QLabel("Version 3.1")
        version_label.setStyleSheet(f"font-size: 12px; color: {t['muted']};")
        version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(version_label)

        layout.addSpacing(12)

        dev_card = QWidget()
        dev_card.setStyleSheet(f"background-color: {t['bg']}; border-radius: 14px; padding: 12px 16px;")
        dev_layout = QVBoxLayout(dev_card)
        dev_layout.setContentsMargins(16, 12, 16, 12)
        dev_layout.setSpacing(4)
        dev_title = QLabel("Developer")
        dev_title.setStyleSheet(f"font-size: 11px; color: {t['faint']}; background: transparent;")
        dev_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dev_name = QLabel("Tanjim")
        dev_name.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {t['text']}; background: transparent;")
        dev_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dev_email = QLabel("tpodbcs@gmail.com")
        dev_email.setStyleSheet(f"font-size: 12px; color: {t['muted']}; background: transparent;")
        dev_email.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dev_layout.addWidget(dev_title)
        dev_layout.addWidget(dev_name)
        dev_layout.addWidget(dev_email)
        layout.addWidget(dev_card)

        layout.addSpacing(12)

        close_btn = QPushButton("Close")
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {t['bg']};
                color: {t['muted']};
                border: none;
                border-radius: 14px;
                padding: 10px 24px;
            }}
            QPushButton:hover {{
                background-color: {t['category_hover']};
                color: {t['text']};
            }}
        """)
        close_btn.clicked.connect(dialog.close)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        dialog.exec()

    def _copy_cmd(self, cmd, btn):
        QApplication.clipboard().setText(cmd)
        btn.setText("Copied!")
        btn.setStyleSheet("QPushButton { background-color: #16a34a; color: white; }")
        QTimer.singleShot(2000, lambda: (
            btn.setText("Copy"),
            btn.setStyleSheet("QPushButton { background-color: #2563eb; color: white; } QPushButton:hover { background-color: #1d4ed8; }")
        ))

    def open_youtube_dialog(self, prefill_url="", skip_fetch=False):
        if prefill_url:
            self.download_engine[prefill_url] = "youtube"
        dialog = YouTubeDialog(self, prefill_url=prefill_url, dark=self.dark_mode, skip_fetch=skip_fetch)
        dialog.download_started.connect(self._on_yt_download_started)
        dialog.download_progress.connect(self._on_yt_progress)
        dialog.download_finished.connect(self._on_yt_finished)
        dialog.yt_settings_captured.connect(self._on_yt_settings)
        if not hasattr(self, '_yt_dialogs'):
            self._yt_dialogs = []
        self._yt_dialogs.append(dialog)
        self._yt_dialogs = [d for d in self._yt_dialogs if d.isVisible() or d is dialog or d._backgrounded]
        self._wire_background(dialog)
        dialog.finished.connect(lambda: self._yt_dialogs.remove(dialog) if dialog in self._yt_dialogs else None)
        dialog.show()
        return dialog

    def _on_yt_settings(self, url, settings):
        self.yt_settings[url] = dict(settings)
        # If this URL already has a history row, update it so resume survives restart
        for e in self.history:
            if e.get("url") == url:
                e["yt_settings"] = dict(settings)
        save_history(self.history)

    def open_stream_dialog(self, url="", filename="", page_referer="",
                           resume=False, save_dir=None, autostart=False):
        # If already downloaded, show the same "Already Downloaded" dialog the
        # core downloader uses — let the user choose to skip or download with a
        # new name.  "rename" → proceed with a unique filename; anything else →
        # abort so the user isn't surprised by a silent duplicate.
        # Skipped on resume: the file is intentionally incomplete and must keep
        # its exact name to continue.
        if url:
            self.download_engine[url] = "stream"
            if page_referer:
                self.download_referer[url] = page_referer
        if not resume:
            existing_path = self.check_already_finished(url)
            if existing_path:
                if self._show_already_downloaded_dialog(existing_path) != "rename":
                    return None
                filename = self._resolve_unique_name(filename or os.path.basename(url.split("?")[0]) or "video.mp4")
        dialog = StreamDialog(self, url=url, filename=filename, page_referer=page_referer,
                              dark=self.dark_mode, resume=resume, save_dir=save_dir)
        dialog.download_started.connect(self._on_yt_download_started)
        dialog.download_progress.connect(self._on_yt_progress)
        dialog.download_finished.connect(self._on_yt_finished)
        dialog.download_name_updated.connect(self._on_download_name_updated)
        if not hasattr(self, '_stream_dialogs'):
            self._stream_dialogs = []
        self._stream_dialogs.append(dialog)
        self._stream_dialogs = [d for d in self._stream_dialogs if d.isVisible() or d is dialog or d._backgrounded]
        self._wire_background(dialog)
        dialog.finished.connect(lambda: self._stream_dialogs.remove(dialog) if dialog in self._stream_dialogs else None)
        dialog.show()
        if autostart:
            dialog._start_download()
        return dialog

    def _resolve_unique_name(self, filename):
        """Return a filename that is unique against both disk and in-progress
        table rows, so concurrent downloads never collide on the same name."""
        folder = choose_folder(filename)
        base, ext = os.path.splitext(filename)
        # Collect all names currently shown in the table (any status)
        active_names = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item:
                active_names.add(item.text().strip())
        unique_name = filename
        counter = 1
        while (
            os.path.exists(os.path.join(folder, unique_name))
            or unique_name in active_names
        ):
            unique_name = f"{base} ({counter}){ext}"
            counter += 1
        return unique_name

    def open_core_dialog(self, url="", filename="", referer="", resume_from=0,
                         save_dir=None, autostart=False):
        if url:
            self.download_engine[url] = "http"
            if referer:
                self.download_referer[url] = referer
        if resume_from <= 0:
            existing_path = self.check_already_finished(url)
            if existing_path:
                if self._show_already_downloaded_dialog(existing_path) != "rename":
                    return None
                # "Download with New Name" chosen -- proceed with a unique filename below
            # Pre-resolve a globally unique name (disk + in-progress table rows)
            unique_filename = self._resolve_unique_name(filename)
        else:
            # Resume: keep the existing partial's exact name so the worker
            # appends to the same file.
            unique_filename = filename
        dialog = CoreDownloaderDialog(self, url=url, filename=unique_filename,
                                      referer=referer, dark=self.dark_mode,
                                      resume_from=resume_from, save_dir=save_dir)
        dialog.download_started.connect(self._on_yt_download_started)
        dialog.download_progress.connect(self._on_yt_progress)
        dialog.download_finished.connect(self._on_yt_finished)
        dialog.download_name_updated.connect(self._on_download_name_updated)
        if not hasattr(self, '_core_dialogs'):
            self._core_dialogs = []
        self._core_dialogs.append(dialog)
        self._core_dialogs = [d for d in self._core_dialogs if d.isVisible() or d is dialog or d._backgrounded]
        self._wire_background(dialog)
        dialog.finished.connect(lambda: self._core_dialogs.remove(dialog) if dialog in self._core_dialogs else None)
        dialog.show()
        if autostart:
            dialog._start_download()
        return dialog


    def _on_yt_download_started(self, url, display_name, folder):
        full_path = os.path.join(folder, display_name)
        category = get_category(display_name)

        # Resume path (or repeat-download of same URL): an existing row is
        # already registered — reuse it instead of inserting a duplicate.
        existing = self.yt_url_to_row.get(url)
        if existing is not None and 0 <= existing < self.table.rowCount():
            row = existing
            name_item = self.table.item(row, 0)
            if name_item:
                name_item.setText(f"  {display_name}")
                name_item.setIcon(get_file_icon(display_name))
                name_item.setData(Qt.ItemDataRole.UserRole, full_path)
            stat_item = self.table.item(row, 5)
            if stat_item:
                stat_item.setText("Downloading")
                self._apply_status_style(stat_item, "Downloading")
            self.row_progress[row] = 0
            self._update_progress(row, 0)
            self._update_cell(row, 2, "—")
            self._update_cell(row, 3, "—")
            self._update_cell(row, 4, "—")
            return

        row = self.table.rowCount()
        self.table.insertRow(row)
        _now = time.strftime("%Y-%m-%d %H:%M")
        self._insert_row_items(row, display_name, full_path, url, "Downloading", "—", category, _now)
        self.row_progress[row] = 0
        self.yt_url_to_row[url] = row
        if not self._row_passes_filters(row, category):
            self.table.setRowHidden(row, True)
        self._update_category_counts()

    def _on_yt_progress(self, url, pct, size, speed, eta):
        row = self.yt_url_to_row.get(url)
        if row is None:
            return
        self._update_progress(row, pct)
        if size:  self._update_cell(row, 2, size)
        if speed: self._update_cell(row, 3, speed)
        if eta:   self._update_cell(row, 4, eta)

    def _on_yt_finished(self, url, status):
        row = self.yt_url_to_row.get(url)
        fallback = getattr(self, "_kvs_fallback", {}).pop(url, None)
        if (fallback and status not in ("Finished", "Cancelled")
                and (row is None or self.row_progress.get(row, 0) == 0)):
            # yt-dlp couldn't use the KVS page and nothing was downloaded:
            # try the direct link the browser captured, once.
            direct, fname, page = fallback
            print(f"[kvs] page failed ({status[:80]}); retrying direct link", flush=True)
            QTimer.singleShot(0, lambda: self.open_core_dialog(
                url=direct, filename=fname, referer=page, autostart=True))
        if row is None:
            print(f"[warn] _on_yt_finished dropped: no row for status={status} url={url[:120]}", flush=True)
            return
        stat_item = self.table.item(row, 5)
        if stat_item:
            stat_item.setText(status)
            self._apply_status_style(stat_item, status)
            if status == "Finished":
                self._update_progress(row, 100)
                self._update_cell(row, 4, "—")
                name_item = self.table.item(row, 0)
                filename = name_item.text().strip() if name_item else ""
                path = name_item.data(Qt.ItemDataRole.UserRole) if name_item else ""
                # yt-dlp reports per-stream bytes during progress (audio track
                # alone for a/v merges), so the final merged size is only known
                # after the file is written — read it off disk now.
                if path and os.path.exists(path):
                    disk_size = format_size(os.path.getsize(path))
                    self._update_cell(row, 2, f"{disk_size} / {disk_size}")
                size = self.table.item(row, 2).text() if self.table.item(row, 2) else "—"
                category = get_category(filename)
                self._add_to_history(url, filename, path, "Finished", size, category)
                self.finished_urls[self._social_dedup_key(url)] = path
                self._notify("Download Complete", f"{filename} finished downloading.")
                self._maybe_shutdown()
            else:
                self._update_cell(row, 3, "—")
                self._update_cell(row, 4, "—")
                # save cancelled/failed so they survive restart
                name_item = self.table.item(row, 0)
                filename  = name_item.text().strip() if name_item else ""
                path      = name_item.data(Qt.ItemDataRole.UserRole) if name_item else ""
                size      = self.table.item(row, 2).text() if self.table.item(row, 2) else "—"
                category  = get_category(filename)
                pct       = self.row_progress.get(row, 0)
                self._add_to_history(url, filename, path, status, size, category, pct)

    def _on_download_name_updated(self, url, new_filename, new_path):
        row = self.yt_url_to_row.get(url)
        if row is None:
            return
        name_item = self.table.item(row, 0)
        if name_item:
            name_item.setText(f"  {new_filename}")
            name_item.setIcon(get_file_icon(new_filename))
            name_item.setData(Qt.ItemDataRole.UserRole, new_path)
        self._update_progress(row, 0)
        stat_item = self.table.item(row, 5)
        if stat_item:
            stat_item.setText("Downloading")
            self._apply_status_style(stat_item, "Downloading")

    def _on_worker_name_finalized(self, row, filename, path):
        """Sync row display + stored path with the worker's authoritative
        on-disk filename.  Called after the worker passes its final
        uniqueness check, before the first byte is written."""
        if row is None or row < 0 or row >= self.table.rowCount():
            return
        name_item = self.table.item(row, 0)
        if name_item:
            name_item.setText(f"  {filename}")
            name_item.setIcon(get_file_icon(filename))
            name_item.setData(Qt.ItemDataRole.UserRole, path)

    def _reconcile_stalled_downloads(self):
        # A "Downloading" row can disagree with reality two ways: the file
        # finished but the signal was dropped (-> Finished), or no bytes are
        # arriving at all because the download died (-> Failed). Reconcile both
        # from on-disk state + the progress heartbeat (self._row_activity).
        # No byte has moved in this long => the download is considered dead.
        STALL_GRACE_SECONDS = 180
        now = time.time()
        for row_info in self.all_rows:
            row = row_info["row"]
            stat_item = self.table.item(row, 5)
            if not stat_item or stat_item.text() != "Downloading":
                continue
            name_item = self.table.item(row, 0)
            if not name_item:
                continue
            path = name_item.data(Qt.ItemDataRole.UserRole) or ""
            url  = name_item.data(Qt.ItemDataRole.UserRole + 2) or ""
            worker_running = any(getattr(t, "url", None) == url and t.isRunning()
                                 for t in self.threads)
            complete = bool(path and os.path.exists(path) and os.path.getsize(path) > 0)

            # Case 1: file fully written, but the finished signal never landed.
            if complete and not worker_running:
                filename  = name_item.text().strip()
                disk_size = format_size(os.path.getsize(path))
                self._update_cell(row, 2, f"{disk_size} / {disk_size}")
                self._update_cell(row, 3, "—")
                self._update_cell(row, 4, "—")
                stat_item.setText("Finished")
                self._apply_status_style(stat_item, "Finished")
                self._update_progress(row, 100)
                if url:
                    self.finished_urls[self._social_dedup_key(url)] = path
                self._add_to_history(url, filename, path, "Finished",
                                     f"{disk_size} / {disk_size}",
                                     get_category(filename))
                print(f"[reconcile] Marked stalled download Finished: {filename}", flush=True)
                continue

            # Case 2: no bytes arriving. A live download (dialog or thread) keeps
            # the heartbeat fresh; silence past the grace window means it's dead.
            last = self._row_activity.get(row)
            if last is None:
                self._row_activity[row] = now          # first sighting: grant grace
                continue
            if not worker_running and (now - last) > STALL_GRACE_SECONDS:
                filename = name_item.text().strip()
                size     = self.table.item(row, 2).text() if self.table.item(row, 2) else "—"
                self._update_cell(row, 3, "—")
                self._update_cell(row, 4, "—")
                stat_item.setText("Failed")
                self._apply_status_style(stat_item, "Failed")
                self._add_to_history(url, filename, path, "Failed", size,
                                     get_category(filename),
                                     self.row_progress.get(row, 0))
                print(f"[reconcile] Marked dead download Failed: {filename}", flush=True)

    def _update_taskbar_progress(self):
        self._reconcile_stalled_downloads()
        active = [t for t in self.threads if t.isRunning()]
        total_pct, count = 0, 0
        total_size = 0

        for row_info in self.all_rows:
            row = row_info["row"]
            stat_item = self.table.item(row, 5)
            if stat_item and stat_item.text() == "Downloading":
                total_pct += self.row_progress.get(row, 0)
                count += 1

        total_rows = len(self.all_rows)
        finished_rows = sum(1 for r in self.all_rows
                           if self.table.item(r["row"], 5) and
                           self.table.item(r["row"], 5).text() == "Finished")

        missing_rows = sum(1 for r in self.all_rows
                           if self.table.item(r["row"], 5) and
                           self.table.item(r["row"], 5).text() == "File Missing")

        if count > 0:
            avg = int(total_pct / count)
            self.setWindowTitle(f"Ferospark LDM  [{avg}% — {count} active]")
            self._status_bar.set_counts(count, finished_rows, missing_rows, total_rows)
        else:
            self.setWindowTitle("Ferospark LDM")
            self._status_bar.set_counts(0, finished_rows, missing_rows, total_rows)
        self._refresh_status_chip()

    def is_duplicate(self, url):
        now = time.time()
        if url in self.recent_urls and now - self.recent_urls[url] < 5.0:
            return True
        self.recent_urls[url] = now
        self.recent_urls = {k: v for k, v in self.recent_urls.items() if now - v < 5.0}
        return False

    def _social_dedup_key(self, url):
        """
        For social CDN URLs that change tokens on every request, extract
        a stable key (video ID) for dedup instead of the full URL.
        """
        try:
            import base64, json as _json
            from urllib.parse import urlparse, parse_qs
            p    = urlparse(url)
            host = p.netloc.lower()
            if 'twimg.com' in host:
                m = re.search(r'/(\d{15,})', p.path)
                if m: return f'twimg_{m.group(1)}'
            if 'fbcdn.net' in host or 'cdninstagram.com' in host:
                qs  = parse_qs(p.query)
                efg = qs.get('efg', [None])[0]
                if efg:
                    try:
                        meta = _json.loads(base64.b64decode(efg + '==').decode())
                        vid  = meta.get('video_id')
                        if vid: return f'fbcdn_{vid}'
                    except Exception:
                        pass
            if any(d in host for d in ('instagram.com', 'facebook.com', 'fb.watch')):
                m = re.search(r'/(?:reels?|p|tv|reel|videos)/([A-Za-z0-9_\-]+)', url)
                if m: return f'fb_{m.group(1)}'
                m = re.search(r'[?&]v=(\d+)', url)
                if m: return f'fb_{m.group(1)}'
            if any(d in host for d in ('twitter.com', 'x.com')):
                m = re.search(r'/status/(\d+)', url)
                if m: return f'tw_{m.group(1)}'
            # pvvstream CDN — same video is re-issued with a fresh ?secure= token
            # on every page load.  Key on VIDEO_ID + RES_ID so recaptures of the
            # same video are correctly recognised across token refreshes.
            _pv = re.search(r'/videos/([^/]+)/([^/]+)/vid_\w+\.mp4', url, re.I)
            if _pv:
                return f'pvv_{_pv.group(1)}_{_pv.group(2)}'
        except Exception:
            pass
        return url

    def check_already_finished(self, url):
        key = self._social_dedup_key(url)
        path = self.finished_urls.get(key)
        if path is None:
            return None
        # If the file no longer exists on disk (deleted, moved, renamed),
        # treat it as never downloaded and remove the stale entry so it
        # never causes a false-positive again.
        if not os.path.exists(path):
            del self.finished_urls[key]
            return None
        return path

    def _show_already_downloaded_dialog(self, existing_path):
        """
        Show a themed dialog when a URL was already downloaded.
        Returns 'rename'  → proceed with a new auto-generated filename.
        Returns 'skip'    → do nothing.
        """
        t = self._theme()
        accent = t.get("accent", "#2563eb")

        dialog = QDialog(self)
        dialog.setWindowTitle("Already Downloaded")
        dialog.setFixedWidth(400)
        dialog.setStyleSheet(f"""
            QDialog {{
                background-color: {t['surface']};
                color: {t['text']};
            }}
            QLabel {{ color: {t['text']}; background: transparent; }}
            QPushButton {{
                border-radius: 10px;
                font-size: 13px;
                font-weight: 600;
                padding: 9px 22px;
                border: none;
            }}
        """)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(10)

        # -- Icon + title row
        title_row = QHBoxLayout()
        icon_lbl = QLabel("\u26a0\ufe0f")
        icon_lbl.setStyleSheet("font-size: 26px; background: transparent;")
        title_lbl = QLabel("Already Downloaded")
        title_lbl.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {t['text']};")
        title_row.addWidget(icon_lbl)
        title_row.addSpacing(8)
        title_row.addWidget(title_lbl)
        title_row.addStretch()
        layout.addLayout(title_row)

        # -- Body
        fname = os.path.basename(existing_path)
        body = QLabel(
            f"<b>{fname}</b> has already been downloaded.<br>"
            f"<span style='color:{t['muted']};font-size:12px;'>"
            f"What would you like to do with this new download?</span>"
        )
        body.setWordWrap(True)
        body.setStyleSheet(f"font-size: 13px; color: {t['text']};")
        layout.addWidget(body)

        layout.addSpacing(6)

        # -- Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        btn_rename = QPushButton("\u2b07  Download with New Name")
        btn_rename.setStyleSheet(f"""
            QPushButton {{
                background-color: {accent};
                color: #ffffff;
            }}
            QPushButton:hover {{
                background-color: {accent}cc;
            }}
        """)

        btn_skip = QPushButton("Skip")
        btn_skip.setStyleSheet(f"""
            QPushButton {{
                background-color: {t['bg']};
                color: {t['muted']};
                border: 1px solid {t['border']};
            }}
            QPushButton:hover {{
                background-color: {t['category_hover']};
                color: {t['text']};
            }}
        """)

        result = ["skip"]
        btn_rename.clicked.connect(lambda: (result.__setitem__(0, "rename"), dialog.accept()))
        btn_skip.clicked.connect(dialog.reject)

        btn_row.addStretch()
        btn_row.addWidget(btn_skip)
        btn_row.addWidget(btn_rename)
        layout.addLayout(btn_row)

        dialog.exec()
        return result[0]

    def show_context_menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        name_item = self.table.item(row, 0)
        stat_item = self.table.item(row, 5)
        status = stat_item.text() if stat_item else ""
        url = (name_item.data(Qt.ItemDataRole.UserRole + 2) or "") if name_item else ""

        menu = GlossMenu(parent=self, dark=self.dark_mode)
        if name_item:
            filename = name_item.text().strip()
            category = name_item.data(FL_ROLE_CATEGORY) or next(
                (r.get("category") for r in self.all_rows if r.get("row") == row), "Others")
            ext = os.path.splitext(filename)[1].lstrip(".").upper()
            size_item = self.table.item(row, 2)
            size = size_item.text().strip() if size_item else ""
            shown = {"Finished": "Complete"}.get(status, status)
            sub = "  ·  ".join(x for x in (ext, size, shown) if x)
            menu.set_header(get_file_icon_pixmap(category, 44), filename, sub)

        open_act        = menu.add("Open", "open", "Enter")
        menu.setDefaultAction(open_act)
        open_folder_act = menu.add("Open in Folder", "folder", "Ctrl+Enter")
        menu.addSeparator()
        # Resume only for failed/cancelled downloads
        resume_act = None
        if status not in ("Finished", "File Missing", "Downloading"):
            resume_act = menu.add("Resume Download", "resume")
        show_win_act = None
        _win = self._dl_windows.get(url) if url else None
        if _win is not None and not _win.isVisible():
            show_win_act = menu.add("Show Download Window", "open")
        copy_link_act = menu.add("Copy Download Link", "copy", "Ctrl+C")
        copy_link_act.setEnabled(bool(url))
        # Copy Error — only for error statuses
        copy_err_act = None
        non_error = {"Finished", "File Missing", "Downloading", "Cancelled", ""}
        if status and status not in non_error:
            copy_err_act = menu.add("Copy Error Message", "warn")
        menu.addSeparator()
        rename_act = menu.add("Rename", "rename", "F2")
        sel_rows = {ix.row() for ix in self.table.selectionModel().selectedRows()}
        multi = len(sel_rows) > 1 and row in sel_rows
        remove_act = menu.add(f"Remove {len(sel_rows)} from List" if multi else "Remove from List",
                              "remove", "Del", danger=True)
        menu.addSeparator()
        props_act = menu.add("Properties", "info", "Alt+Enter")

        action = menu.exec(self.table.viewport().mapToGlobal(pos))
        menu.deleteLater()
        if action is None:
            return
        if action == open_act:
            self._row_open(row)
        elif action == open_folder_act:
            self._row_open_folder(row)
        elif action == rename_act:
            self._row_rename(row)
        elif action == remove_act:
            # Same full removal as the Del key / toolbar (history + partial files).
            if not multi:
                self.table.setCurrentCell(row, 0)
            self.clear_item()
        elif action == props_act:
            self._show_properties(row)
        elif action == copy_link_act:
            self._row_copy_link(row)
        elif copy_err_act and action == copy_err_act:
            QApplication.clipboard().setText(status)
        elif resume_act and action == resume_act:
            self._resume_download(row)
        elif show_win_act and action == show_win_act:
            _win.bring_back()

    def _on_current_row(self, fn):
        row = self.table.currentRow()
        if row >= 0:
            fn(row)

    def _row_path(self, row):
        item = self.table.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _row_open(self, row):
        path = self._row_path(row)
        if path and os.path.exists(path):
            open_path(path)
        else:
            self._show_toast("File not found on disk")

    def _row_open_folder(self, row):
        path = self._row_path(row)
        if path and os.path.exists(path):
            open_and_select(path)
        elif path and os.path.isdir(os.path.dirname(path)):
            # File gone but its folder still exists — open the folder
            # (no highlight is possible without the file) and tell the
            # user why nothing got selected.
            open_path(os.path.dirname(path))
            self._show_toast("File missing — opened its folder")
        else:
            self._show_toast("Folder not found on disk")

    def _row_copy_link(self, row):
        item = self.table.item(row, 0)
        url = (item.data(Qt.ItemDataRole.UserRole + 2) or "") if item else ""
        if url:
            QApplication.clipboard().setText(url)
            self._show_toast("Download link copied")

    def _row_rename(self, row):
        path = self._row_path(row)
        if not (path and os.path.exists(path)):
            self._show_toast("File not found on disk")
            return
        from PyQt6.QtWidgets import QInputDialog
        old_name = os.path.basename(path)
        new_name, ok = QInputDialog.getText(self, "Rename", "New filename:", text=old_name)
        if ok and new_name.strip() and new_name.strip() != old_name:
            new_path = os.path.join(os.path.dirname(path), new_name.strip())
            try:
                os.rename(path, new_path)
                name_item = self.table.item(row, 0)
                if name_item:
                    name_item.setText(new_name.strip())
                    name_item.setData(Qt.ItemDataRole.UserRole, new_path)
                    # Update history so the new name/path persists across restarts
                    url = name_item.data(Qt.ItemDataRole.UserRole + 2) or ''
                    for entry in self.history:
                        if entry.get('url') == url or entry.get('path') == path:
                            entry['filename'] = new_name.strip()
                            entry['path']     = new_path
                            break
                    save_history(self.history)
            except Exception as e:
                QMessageBox.warning(self, "Rename", f"Could not rename:\n{e}")

    def _show_properties(self, row):
        name_item = self.table.item(row, 0)
        if not name_item:
            return
        filename = name_item.text().strip()
        path     = name_item.data(Qt.ItemDataRole.UserRole) or ''
        url      = name_item.data(Qt.ItemDataRole.UserRole + 2) or ''
        status   = self.table.item(row, 5).text() if self.table.item(row, 5) else ''
        size     = self.table.item(row, 2).text() if self.table.item(row, 2) else ''
        date     = self.table.item(row, 6).text() if self.table.item(row, 6) else ''
        category = next((r['category'] for r in self.all_rows if r['row'] == row), '')
        folder   = os.path.dirname(path) if path else ''
        disk_size = ''
        if path and os.path.exists(path):
            try:
                b = os.path.getsize(path)
                if b >= 1024**3:   disk_size = f'{b/(1024**3):.2f} GB'
                elif b >= 1024**2: disk_size = f'{b/(1024**2):.1f} MB'
                elif b >= 1024:    disk_size = f'{b/1024:.1f} KB'
                else:              disk_size = f'{b} B'
            except Exception:
                pass
        t = self._theme()
        dialog = QDialog(self)
        dialog.setWindowTitle('Properties')
        dialog.setMinimumWidth(580)
        bg   = t['bg']
        txt  = t['text']
        ibg  = t['input_bg']
        bdr  = t['border']
        muted = t['muted']
        dialog.setStyleSheet(
            f'QDialog {{ background-color: {bg}; color: {txt}; }}'
            f'QLabel  {{ color: {txt}; font-size: 13px; }}'
            f'QLineEdit {{ background-color: {ibg}; color: {txt};'
            f'  border: 1px solid {bdr}; border-radius: 5px;'
             '  padding: 5px 10px; font-size: 12px;'
             '  selection-background-color: #2b8fdd; selection-color: #ffffff; }'
             'QPushButton { border-radius: 5px; font-size: 12px;'
             '  font-weight: 600; padding: 6px 14px; border: none; }'
        )
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(4)
        title_lbl = QLabel(filename)
        title_lbl.setStyleSheet(f'font-size: 14px; font-weight: bold; color: {txt}; margin-bottom: 6px;')
        title_lbl.setWordWrap(True)
        layout.addWidget(title_lbl)
        from PyQt6.QtWidgets import QFrame
        def _divider():
            line = QFrame()
            line.setFrameShape(QFrame.Shape.HLine)
            line.setStyleSheet(f'color: {bdr}; margin: 4px 0;')
            layout.addWidget(line)
        def _field(label_text, value, copyable=True):
            w = QWidget()
            hl = QHBoxLayout(w)
            hl.setContentsMargins(0, 3, 0, 3)
            hl.setSpacing(10)
            lbl = QLabel(label_text)
            lbl.setFixedWidth(88)
            lbl.setStyleSheet(f'color: {muted}; font-size: 12px; font-weight: bold;')
            hl.addWidget(lbl)
            if copyable:
                fld = SelectOnlyLineEdit(value)
                hl.addWidget(fld)
            else:
                vl = QLabel(value or '—')
                vl.setStyleSheet(f'color: {txt}; font-size: 12px;')
                vl.setWordWrap(True)
                hl.addWidget(vl)
            layout.addWidget(w)
        _field('File',      filename,  copyable=False)
        _field('Status',    status,    copyable=False)
        _field('Category',  category,  copyable=False)
        _divider()
        _field('Size',      disk_size or size or '—', copyable=False)
        _field('Date',      date or '—', copyable=False)
        _field('Folder',    folder,    copyable=True)
        _field('Full Path', path,      copyable=True)
        _divider()
        _field('Source URL', url,      copyable=True)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 10, 0, 0)
        if folder and os.path.exists(folder):
            ob = QPushButton('Open Folder')
            ob.setStyleSheet(
                'QPushButton { background-color: #f1f5f9; color: #475569; border: 1px solid #e2e8f0; }'
                'QPushButton:hover { background-color: #e2e8f0; }'
            )
            ob.clicked.connect(lambda: open_and_select(path) if path and os.path.exists(path)
                               else open_path(folder))
            ob.setFixedSize(112, 32)
            btn_row.addWidget(ob)
        btn_row.addStretch()
        cb = QPushButton('Close')
        cb.setStyleSheet(
            'QPushButton { background-color: #2563eb; color: white; }'
            'QPushButton:hover { background-color: #1d4ed8; }'
        )
        cb.clicked.connect(dialog.close)
        cb.setFixedSize(112, 32)          # same size as Open Folder (11/17)
        btn_row.addWidget(cb)
        layout.addLayout(btn_row)
        if getattr(self, "_props_no_exec", False):     # offscreen tests grab the dialog instead
            self._props_dialog = dialog
            return
        dialog.exec()

    def _resume_download(self, row):
        name_item = self.table.item(row, 0)
        if not name_item:
            return
        url = name_item.data(Qt.ItemDataRole.UserRole + 2)
        path = name_item.data(Qt.ItemDataRole.UserRole)
        filename = name_item.text().strip()
        if not url:
            return

        # Which downloader created this? Tagged at creation (persisted in
        # history). Routes Resume back to the matching window instead of
        # guessing from the URL shape — a stream captured as a page URL (not
        # .m3u8) would otherwise misroute to the HTTP downloader.
        engine = self.download_engine.get(url)
        # Reuse the original Referer — CDNs throttle/deny hot-linked requests
        # without it, which crawls a resumed download to a few KB/s.
        referer = self.download_referer.get(url, "")

        # Reset row status
        stat_item = self.table.item(row, 5)
        if stat_item:
            stat_item.setText("Downloading")
            self._apply_status_style(stat_item, "Downloading")
        self._update_cell(row, 3, "—")
        self._update_cell(row, 4, "—")
        category = get_category(filename)

        # YouTube: restart from scratch via the full YT dialog.
        # Saved settings (if any) let us skip the Fetch/quality step.
        if engine == "youtube" or is_youtube_url(url):
            folder = os.path.dirname(path) if path else os.path.join(HOME, "Downloads", "Videos")
            os.makedirs(folder, exist_ok=True)
            base = os.path.splitext(os.path.basename(path or filename))[0] or "video"
            # Scrub partial files so yt-dlp truly starts fresh.
            for partial in glob.glob(os.path.join(folder, glob.escape(base) + ".*")):
                try:
                    os.remove(partial)
                except OSError:
                    pass

            self.row_progress[row] = 0
            self._update_progress(row, 0)
            self._update_cell(row, 2, "—")
            self.yt_url_to_row[url] = row

            # Close any leftover YT dialog (and Stream dialog) for this URL so
            # the user isn't juggling the old cancelled window alongside the new one.
            for d in list(getattr(self, "_yt_dialogs", [])):
                try:
                    d_url = getattr(d, "_current_url", "") or d.url_input.text().strip()
                    if d_url == url:
                        d.close()
                except Exception:
                    pass
            for d in list(getattr(self, "_stream_dialogs", [])):
                try:
                    if getattr(d, "_url", "") == url:
                        d.close()
                except Exception:
                    pass

            settings = self.yt_settings.get(url)
            dialog = self.open_youtube_dialog(prefill_url=url, skip_fetch=bool(settings))
            if settings:
                dialog.start_with_saved_settings(url, settings, base)
            return

        # HLS/DASH stream (yt-dlp) download. It can't be byte-resumed, but yt-dlp
        # keeps its already-downloaded fragments in YT_DLP_TEMP_DIR, so re-running
        # with the SAME output name + continuedl picks up where it left off.
        # Reopen the Stream Downloader in resume mode (exact name, auto-start) and
        # let it continue — do NOT scrub the partial or the fragments.
        url_path_lower = url.split("?", 1)[0].lower()
        # Direct progressive files go to HTTP even if they were first captured
        # as a stream (older rows) — see the stream_hls routing in the bridge.
        _direct_file = url_path_lower.rsplit(".", 1)[-1] in ("mp4", "webm", "mkv", "mov", "m4v")
        if (engine == "stream" and not _direct_file) or url_path_lower.endswith(".m3u8") or url_path_lower.endswith(".mpd"):
            stat_item = self.table.item(row, 5)
            if stat_item:
                stat_item.setText("Resuming")
                self._apply_status_style(stat_item, "Downloading")
            self.yt_url_to_row[url] = row
            self.open_stream_dialog(
                url=url,
                filename=filename or "stream.mp4",
                page_referer=referer,
                save_dir=(os.path.dirname(path) if path else None),
                resume=True,
                autostart=True,
            )
            return

        # HTTP download: open the IDM-style downloader window so the user can
        # watch what it's doing (requesting file size, resuming, succeeded or
        # failed) instead of a silent, frozen 0% row. The dialog resumes from
        # the bytes already on disk and drives this same table row.
        resume_from = 0
        if path and os.path.exists(path):
            resume_from = os.path.getsize(path)
        self.yt_url_to_row[url] = row
        self.open_core_dialog(
            url=url,
            filename=filename,
            referer=referer,
            resume_from=resume_from,
            save_dir=(os.path.dirname(path) if path else None),
            autostart=True,
        )

    def check_queue(self):
        if not show_queue.empty():
            while not show_queue.empty():
                show_queue.get()
            self._restore_from_tray()
        while not url_queue.empty():
            item = url_queue.get()
            url      = item[0]
            filename = item[1]
            msg_type = item[2]
            referer  = item[3] if len(item) > 3 else ""
            if self.is_duplicate(url):
                continue
            # Bunkr/MixDrop pages hide the real file behind JS that yt-dlp can't
            # read. The floating capture button forwards the page URL here,
            # bypassing the manual-entry resolver, so resolve it to the direct
            # CDN link here too. Falls through if resolution fails.
            if is_bunkr_url(url):
                direct, real_name = resolve_bunkr_url(url)
                if direct:
                    self.raise_(); self.activateWindow()
                    # Resolved to a direct CDN file — open the downloader window
                    # (like a captured "file") instead of silently adding a row.
                    self.open_core_dialog(
                        url=direct,
                        filename=real_name or f"bunkr_{bunkr_file_id(url)}")
                    continue
            if is_mixdrop_url(url):
                direct, real_name, ref = resolve_mixdrop_url(url)
                if direct:
                    self.raise_(); self.activateWindow()
                    # Resolved to a direct CDN .mp4 — open the IDM-style downloader
                    # window (same as a captured "file") instead of silently adding
                    # a table row, so the capture button gives visible feedback.
                    self.open_core_dialog(
                        url=direct,
                        filename=real_name or f"mixdrop_{mixdrop_file_id(url)}.mp4",
                        referer=ref or "")
                    continue
            # Streamtape: a get_video link captured in the browser is bound to
            # the browser's IP — re-mint it from LDM's own IP (see resolver).
            _st = url if is_streamtape_url(url) else (referer if is_streamtape_url(referer) else "")
            if _st:
                direct, real_name, ref = resolve_streamtape_url(_st)
                if direct:
                    self.raise_(); self.activateWindow()
                    self.open_core_dialog(
                        url=direct,
                        filename=real_name or f"streamtape_{streamtape_file_id(_st)}.mp4",
                        referer=ref or "")
                    continue
            # SoundCloud / Bandcamp / … link (right-click "Download with
            # Linux Manager"), or the track's audio stream sniffed on its page:
            # download the track itself as an MP3.
            _music = url if is_audio_site_url(url) else (
                referer if msg_type == "stream_hls" and is_audio_site_url(referer) else "")
            if _music:
                self.raise_(); self.activateWindow()
                self.open_music_link(_music)
                continue
            if msg_type == "youtube":
                self.raise_()
                self.activateWindow()
                self.open_youtube_dialog(prefill_url=url)
                continue
            if msg_type == "stream_hls":
                self.raise_()
                self.activateWindow()
                # Normalize embed URLs — strips /e/, /embed/ added by iframe players
                norm_url     = normalize_stream_url(url)
                norm_referer = normalize_stream_url(referer) if referer else ""
                # video.twimg.com .m4s URLs are DASH media segments — even
                # though they return content-type: video/mp4, they only
                # contain styp/moof/mdat boxes, no ftyp/moov, so they're not
                # playable standalone. The extension also forwards the tweet
                # page URL as referer; yt-dlp's TwitterIE can extract the
                # full video from that. Swap the .m4s for the status URL.
                if is_twimg_dash_segment(norm_url) and re.search(
                    r'(?:twitter\.com|x\.com)/[^/]+/status/\d+', norm_referer or ''
                ):
                    norm_url = norm_referer
                elif is_twimg_dash_segment(norm_url):
                    # No tweet to fall back on (sent from the home feed by an
                    # older extension): the chunk alone would save as an
                    # unplayable few-second fragment. Refuse it.
                    self._show_toast("X video: open the post itself, then Download", 4000)
                    continue
                _kvs_page = kvs_page_for(norm_url, norm_referer)
                if _kvs_page:
                    # Keep the captured get_file link as a backup: if yt-dlp
                    # can't read the page (Cloudflare check, age gate, login,
                    # changed player), _on_yt_finished retries with it once.
                    if not hasattr(self, "_kvs_fallback"):
                        self._kvs_fallback = {}
                    self._kvs_fallback[_kvs_page] = (
                        norm_url, filename if filename else "stream.mp4", norm_referer)
                    self.open_stream_dialog(
                        url=_kvs_page,
                        filename=filename if filename else "stream.mp4",
                        page_referer=norm_referer,
                    )
                    continue
                # A plain progressive file (e.g. Bunkr's scdn.st .mp4 sniffed
                # from the player page) gains nothing from yt-dlp: its generic
                # extractor fetches it as a "webpage" with no retry, so one CDN
                # 503 fails the download. Use the HTTP engine, which retries.
                _ext = norm_url.split("?", 1)[0].rsplit(".", 1)[-1].lower()
                if _ext in ("mp4", "webm", "mkv", "mov", "m4v"):
                    _name = filename or norm_url.split("?", 1)[0].rsplit("/", 1)[-1]
                    self.open_core_dialog(url=norm_url, filename=_name or "video.mp4",
                                          referer=norm_referer)
                    continue
                self.open_stream_dialog(
                    url=norm_url,
                    filename=filename if filename else "stream.mp4",
                    page_referer=norm_referer,
                )
                continue
            # Browser-intercepted file download → Core Downloader dialog
            if msg_type == "file":
                _url_name    = url.split("?")[0].split("/")[-1] or ""
                default_name = filename if filename else (_url_name or "download")
                self.raise_(); self.activateWindow()
                self.open_core_dialog(url=url, filename=default_name, referer=referer)
                continue
            # video_stream: direct video URL from capture button → downloader window
            default_name = "video.mp4" if msg_type == "video_stream" else "download"
            self.open_core_dialog(
                url=url, filename=filename if filename else default_name,
                referer=referer)

    def _on_url_action(self):
        """Paste / Download capsule inside the URL field."""
        if self._url_action_btn.mode() == "download":
            self.start_manual()
            return
        txt = (QApplication.clipboard().text() or "").strip()
        if txt:
            self.url_input.setText(txt.splitlines()[0].strip())
        self.url_input.setFocus()

    def open_music_link(self, url):
        """Music-site page → Stream Downloader preset to Audio (MP3); the real
        track title replaces the URL-slug name as soon as it is looked up."""
        url = audio_site_clean_url(url)
        return self.open_stream_dialog(url=url, filename=audio_site_name(url))

    def start_manual(self):
        url = self.url_input.text().strip()
        if not url:
            return
        if is_youtube_url(url):
            self.open_youtube_dialog(prefill_url=url)
            return
        if is_audio_site_url(url):
            self.open_music_link(url)
            return
        # Bunkr download pages hide the file behind a signed-URL JS flow; resolve
        # it to the direct CDN link (with its real filename) and download that as
        # a plain file. Falls through to default handling if resolution fails.
        if is_bunkr_url(url):
            direct, real_name = resolve_bunkr_url(url)
            if direct:
                self.open_core_dialog(
                    url=direct,
                    filename=real_name or f"bunkr_{bunkr_file_id(url)}")
                return
        # MixDrop hides the .mp4 behind packed JS that yt-dlp can't read; resolve
        # it to the direct CDN link and download with a MixDrop Referer (its CDN
        # rejects requests without one). Falls through if resolution fails.
        if is_mixdrop_url(url):
            direct, real_name, referer = resolve_mixdrop_url(url)
            if direct:
                self.open_core_dialog(
                    url=direct,
                    filename=real_name or f"mixdrop_{mixdrop_file_id(url)}.mp4",
                    referer=referer or "")
                return
        # Streamtape hides the real link behind JS decoys, bound to this IP.
        if is_streamtape_url(url):
            direct, real_name, referer = resolve_streamtape_url(url)
            if direct:
                self.open_core_dialog(
                    url=direct,
                    filename=real_name or f"streamtape_{streamtape_file_id(url)}.mp4",
                    referer=referer or "")
                return
        lurl  = url.lower()
        path  = url.split("?")[0]
        name  = path.split("/")[-1] or ""
        ext   = name.split(".")[-1].lower() if "." in name else ""
        page_exts  = {"html", "htm", "php", "asp", "aspx", "jsp"}
        # No extension or page extension = video hosting page, try yt-dlp
        if not ext or ext in page_exts:
            ts = time.strftime("%Y-%m-%d_%H-%M-%S")
            self.open_stream_dialog(url=normalize_stream_url(url), filename=f"video_{ts}.mp4")
            return
        # Direct video files (mp4/mkv/...) download via HTTP — yt-dlp's generic
        # extractor fetches the URL as a webpage first, which adds no value here
        # and breaks on CDNs with non-clean TLS shutdowns (SSL EOF).
        is_video = ".m3u8" in lurl or "vimeo" in lurl
        if not name:
            name = "download"
        # Every paste opens a downloader window: streams (m3u8/vimeo) use the
        # yt-dlp StreamDialog, plain files use the IDM-style Core downloader.
        if is_video:
            self.open_stream_dialog(url=url, filename=name)
        else:
            self.open_core_dialog(url=url, filename=name)

    def _check_and_enqueue(self, url, filename, is_video=False, referer=""):
        existing_path = self.check_already_finished(url)
        if existing_path:
            if self._show_already_downloaded_dialog(existing_path) != "rename":
                return
            # "Download with New Name" chosen -- _enqueue auto-resolves a unique filename
        self._enqueue(url, filename, is_video, referer)

    def _enqueue(self, url, filename, is_video=False, referer=""):
        # Direct HTTP/curl download (DownloadThread). Tag the engine unless an
        # earlier router already classified it (e.g. stream/youtube).
        self.download_engine.setdefault(url, "http")
        if referer:
            self.download_referer.setdefault(url, referer)
        folder = choose_folder(filename)
        base, ext = os.path.splitext(filename)
        unique_name, counter = filename, 1
        while os.path.exists(os.path.join(folder, unique_name)):
            unique_name = f"{base} ({counter}){ext}"
            counter += 1
        full_path = os.path.join(folder, unique_name)
        category = get_category(unique_name)
        row = self.table.rowCount()
        self.table.insertRow(row)
        _now = time.strftime("%Y-%m-%d %H:%M")
        self._insert_row_items(row, unique_name, full_path, url, "Downloading", "—", category, _now)
        self.row_progress[row] = 0

        if not self._row_passes_filters(row, category):
            self.table.setRowHidden(row, True)

        self.raise_()
        self.activateWindow()
        self._update_category_counts()

        thread = DownloadThread(url, unique_name, is_video, referer)
        self.threads.append(thread)
        # The row index lives on the thread and is shifted by _remove_row when rows
        # above it are removed (multi-select Remove / Clear completed); -1 = row gone.
        thread._ldm_row = row
        def _live(fn, t=thread):
            def call(*a):
                if t._ldm_row >= 0:
                    fn(t._ldm_row, *a)
            return call
        thread.progress.connect(  _live(lambda r, v: self._update_progress(r, v)))
        thread.downloaded.connect(_live(lambda r, s: self._update_cell(r, 2, s)))
        thread.speed.connect(     _live(lambda r, s: self._update_cell(r, 3, s)))
        thread.eta.connect(       _live(lambda r, e: self._update_cell(r, 4, e)))
        thread.name_finalized.connect(_live(lambda r, n, p: self._on_worker_name_finalized(r, n, p)))
        thread.finished.connect(  _live(lambda r, m, u=url, c=category: self._on_finished(m, r, u, c)))
        thread.start()

    def _update_progress(self, row, value):
        self._row_activity[row] = time.time()   # liveness heartbeat
        # Never go backwards unless resetting to 0 (new download start)
        current = self.row_progress.get(row, 0)
        if value < current and value != 0:
            return
        self.row_progress[row] = value
        item = self.table.item(row, 1)
        if item:
            item.setData(Qt.ItemDataRole.UserRole + 1, value)
            item.setData(Qt.ItemDataRole.UserRole + 3, self.dark_mode)
            self.table.viewport().update()

    def _update_cell(self, row, col, text):
        if col in (2, 3):                        # downloaded / speed = liveness
            self._row_activity[row] = time.time()
        item = self.table.item(row, col)
        if item:
            item.setText(text)
            if col == 5:
                item.setToolTip(text)
        else:
            new_item = QTableWidgetItem(text)
            new_item.setFlags(new_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if col == 5:
                new_item.setToolTip(text)
            self.table.setItem(row, col, new_item)
        # Keep the file-list sub-meta (EXT · TOTAL_SIZE) in sync with the
        # Downloaded cell. Use the total side of "done / total" when present.
        if col == 2:
            name_item = self.table.item(row, 0)
            if name_item is not None and text:
                total = text.split(" / ", 1)[1].strip() if " / " in text else text.strip()
                if total and total != "—":
                    name_item.setData(FL_ROLE_TOTAL, total)
        # Speed/ETA/status changes on the selected row need to flow into the
        # bottom status chip (since those columns are hidden from the table).
        if col in (3, 4, 5) and row == self.table.currentRow():
            self._refresh_status_chip()

    def _on_finished(self, msg, row, url, category):
        # Read filename and path from the live row — the worker may have
        # finalized a different name than what was captured at enqueue
        # (Content-Disposition override, second uniqueness pass, etc).
        # Using stale captured values caused Open File to silently open the
        # wrong path and history to record bogus filenames.
        name_item = self.table.item(row, 0)
        filename  = name_item.text().strip() if name_item else ""
        path      = name_item.data(Qt.ItemDataRole.UserRole) if name_item else ""
        item = self.table.item(row, 5)
        if item:
            item.setText(msg)
            self._apply_status_style(item, msg)
            if msg == "Finished":
                self._update_progress(row, 100)
                self._update_cell(row, 4, "—")
                if path:
                    self.finished_urls[self._social_dedup_key(url)] = path
                # Use the actual on-disk size; multi-stream YT downloads report
                # per-stream bytes during progress, so the final merged size is
                # only known after the file is written.
                if path and os.path.exists(path):
                    disk_size = format_size(os.path.getsize(path))
                    self._update_cell(row, 2, f"{disk_size} / {disk_size}")
                size = self.table.item(row, 2).text() if self.table.item(row, 2) else "—"
                self._add_to_history(url, filename, path, "Finished", size, category)
                self._notify("Download Complete", f"{filename} finished downloading.")
                self._maybe_shutdown()
            else:
                self._update_cell(row, 3, "—")
                self._update_cell(row, 4, "—")
                # save cancelled/failed so they survive restart and can be resumed
                size = self.table.item(row, 2).text() if self.table.item(row, 2) else "—"
                pct  = self.row_progress.get(row, 0)
                self._add_to_history(url, filename, path, msg, size, category, pct)

    def _resume_selected(self):
        row = self.table.currentRow()
        if row < 0:
            self._show_toast("Select a download to resume")
            return
        stat_item = self.table.item(row, 5)
        status = stat_item.text() if stat_item else ""
        if status == "Downloading":
            self._show_toast("Already downloading")
        elif status in ("Finished", "File Missing"):
            self._show_toast("Nothing to resume — download is already finished")
        elif status == "":
            self._show_toast("Select an interrupted download to resume")
        else:
            self._resume_download(row)

    def _on_selection_changed(self):
        self._refresh_status_chip()

    def _refresh_status_chip(self):
        """Show speed + ETA in the bottom status row when the selected row
        is currently downloading. Hide the chip otherwise."""
        if not hasattr(self, "_status_metric"):
            return
        row = self.table.currentRow()
        if row < 0:
            self._status_metric.hide()
            return
        stat_item = self.table.item(row, 5)
        if not stat_item or stat_item.text() != "Downloading":
            self._status_metric.hide()
            return
        speed = (self.table.item(row, 3).text() if self.table.item(row, 3) else "").strip()
        eta   = (self.table.item(row, 4).text() if self.table.item(row, 4) else "").strip()
        if (not speed or speed == "—") and (not eta or eta == "—"):
            self._status_metric.hide()
            return
        self._status_speed_label.setText(f"↓ {speed}" if speed and speed != "—" else "")
        self._status_eta_label.setText(f"{eta} left" if eta and eta != "—" else "")
        self._status_metric.show()
    
    def _open_donate(self):
        build_donate_dialog(self, self._theme(), self.dark_mode).exec()

    def cancel_last(self):
        for t in reversed(self.threads):
            if t.isRunning():
                t.stop()
                break

    def _other_row_owns_path(self, exclude_row, path):
        """True if any other row stores the same on-disk path. Prevents
        deleting a different row's properly-downloaded file when the user
        clears an unrelated incomplete entry that happens to share filename
        (e.g. enqueue computed a stale (1)/(2) suffix, or two history rows
        point at the same name)."""
        if not path:
            return False
        try:
            norm = os.path.normpath(os.path.abspath(path))
        except Exception:
            norm = path
        for r in range(self.table.rowCount()):
            if r == exclude_row:
                continue
            it = self.table.item(r, 0)
            if not it:
                continue
            p = it.data(Qt.ItemDataRole.UserRole)
            if not p:
                continue
            try:
                if os.path.normpath(os.path.abspath(p)) == norm:
                    return True
            except Exception:
                if p == path:
                    return True
        return False

    def _delete_partials_for_row(self, row):
        """Delete any on-disk partial files for an unfinished download row."""
        name_item = self.table.item(row, 0)
        stat_item = self.table.item(row, 5)
        if not name_item or not stat_item:
            return
        status = stat_item.text()
        if status == "Finished":
            return
        path = name_item.data(Qt.ItemDataRole.UserRole)
        url  = name_item.data(Qt.ItemDataRole.UserRole + 2)
        if not path:
            return
        folder = os.path.dirname(path)
        if url and is_youtube_url(url) and folder and os.path.isdir(folder):
            # yt-dlp produces <base>.mp4, <base>.f137.mp4, <base>.f251.m4a,
            # <base>.*.part, <base>.*.ytdl ...  — glob-clean the lot, but skip
            # any artefact another row claims as its final on-disk file.
            base = os.path.splitext(os.path.basename(path))[0]
            if base:
                for f in glob.glob(os.path.join(folder, glob.escape(base) + ".*")):
                    if self._other_row_owns_path(row, f):
                        continue
                    try:
                        os.remove(f)
                    except OSError:
                        pass
            return
        # Plain HTTP download: the file and any sibling .part
        if self._other_row_owns_path(row, path):
            # Another row owns the same final path — only the .part is safe
            # to remove (the completed file belongs to the other row).
            part = path + ".part"
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
            return
        for candidate in (path, path + ".part"):
            if os.path.exists(candidate):
                try:
                    os.remove(candidate)
                except OSError:
                    pass

    def clear_item(self):
        """REMOVE button / Del key / right-click Remove: removes every selected row
        (the list is multi-select, like IDM), or the current row if none is selected."""
        rows = sorted({ix.row() for ix in self.table.selectionModel().selectedRows()
                       if not self.table.isRowHidden(ix.row())}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        self._remove_rows(rows)

    def clear_completed(self):
        """CLEAR button, as IDM's "Delete Completed": drops every finished entry from the
        list (including ones whose file has since been moved or deleted). Files on disk
        are not touched; unfinished / failed downloads stay."""
        rows = []
        for r in range(self.table.rowCount()):
            st = self.table.item(r, 5)
            if st and st.text() in ("Finished", "File Missing"):
                rows.append(r)
        self._remove_rows(rows)
        if rows:
            self._show_toast(f"Cleared {len(rows)} completed download{'s' if len(rows) != 1 else ''}")
        else:
            self._show_toast("No completed downloads to clear")

    def _remove_rows(self, rows):
        """Remove table rows (any order given); history is written once at the end."""
        rows = sorted(set(rows), reverse=True)      # bottom-up so indices stay valid
        if not rows:
            return
        self.table.setUpdatesEnabled(False)
        try:
            for row in rows:
                self._remove_row(row)
        finally:
            self.table.setUpdatesEnabled(True)
        save_history(self.history)
        self._update_category_counts()

    def _remove_row(self, row):
        """One row out of the table + history + bookkeeping. Callers save history and
        refresh the counts afterwards (see _remove_rows)."""
        if 0 <= row < self.table.rowCount():
            self._delete_partials_for_row(row)
            name_item = self.table.item(row, 0)
            if name_item:
                url  = name_item.data(Qt.ItemDataRole.UserRole + 2)
                path = name_item.data(Qt.ItemDataRole.UserRole)
                if url:
                    # Filter history by (url, path) pair — a single URL can
                    # legitimately have multiple history entries (re-download
                    # after rename, "Download with New Name", etc).  Removing
                    # by URL alone wiped the still-good sibling entry.
                    before = len(self.history)
                    self.history = [
                        e for e in self.history
                        if not (e.get("url") == url and e.get("path") == path)
                    ]
                    if len(self.history) == before and path:
                        # No (url, path) match — fall back to URL-only so
                        # legacy entries without a path field still clear.
                        self.history = [e for e in self.history if e.get("url") != url]
                    # Only drop the cached "already finished" mapping if no
                    # other row still owns that URL's final file.
                    if not any(
                        self.table.item(r, 0)
                        and self.table.item(r, 0).data(Qt.ItemDataRole.UserRole + 2) == url
                        for r in range(self.table.rowCount()) if r != row
                    ):
                        self.finished_urls.pop(self._social_dedup_key(url), None)
                        self.yt_settings.pop(url, None)
            self.table.removeRow(row)
            # Running downloads remember their row: shift the ones below, detach this one.
            for t in getattr(self, "threads", []):
                r = getattr(t, "_ldm_row", None)
                if r is not None:
                    t._ldm_row = -1 if r == row else (r - 1 if r > row else r)
            self.yt_url_to_row = {u: (r - 1 if r > row else r)
                                  for u, r in self.yt_url_to_row.items() if r != row}
            self.row_progress.pop(row, None)
            self._row_activity.pop(row, None)
            self.all_rows = [r for r in self.all_rows if r["row"] != row]
            for r in self.all_rows:
                if r["row"] > row:
                    r["row"] -= 1
            new_progress = {}
            for r, v in self.row_progress.items():
                new_r = r - 1 if r > row else r
                new_progress[new_r] = v
            self.row_progress = new_progress
            self._row_activity = {(r - 1 if r > row else r): v
                                  for r, v in self._row_activity.items()}

    def _confirm_clear_all(self):
        """File → Clear All Downloads: empties the whole list after a confirmation."""
        n = self.table.rowCount()
        if n == 0:
            self._show_toast("The list is already empty")
            return
        unfinished = sum(1 for r in range(n) if self.table.item(r, 5)
                         and self.table.item(r, 5).text() not in ("Finished", "File Missing"))
        msg = f"Remove all {n} entries from the list?\n\nFinished files on disk are kept."
        if unfinished:
            msg += (f"\n\n{unfinished} unfinished download{'s' if unfinished != 1 else ''} will be removed"
                    " too, and their partial files deleted.")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Clear All Downloads")
        box.setText(msg)
        yes = box.addButton("Clear All", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is yes:
            self.clear_list()
            self._show_toast(f"Cleared all {n} entries")

    def clear_list(self):
        for t in getattr(self, "threads", []):
            if hasattr(t, "_ldm_row"):
                t._ldm_row = -1          # rows are going away; stop routing progress to them
        for row in range(self.table.rowCount()):
            self._delete_partials_for_row(row)
        self.history = []
        save_history(self.history)
        self.finished_urls = {}
        self.yt_settings = {}
        self.table.setRowCount(0)
        self.all_rows = []
        self.row_progress = {}
        self._row_activity = {}
        self.yt_url_to_row = {}
        self.threads = [t for t in self.threads if t.isRunning()]
        self._update_category_counts()


def _ensure_ytdlp_config():
    """YouTube's current bot protection needs a JS challenge solver that yt-dlp
    fetches from GitHub on first use. Without --remote-components ejs:github
    the fetch is blocked and extraction silently returns no formats."""
    cfg_dir = os.path.expanduser("~/.config/yt-dlp")
    cfg_path = os.path.join(cfg_dir, "config")
    flag = "--remote-components ejs:github"
    try:
        os.makedirs(cfg_dir, exist_ok=True)
        existing = ""
        if os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                existing = f.read()
        if flag not in existing:
            with open(cfg_path, "a", encoding="utf-8") as f:
                if existing and not existing.endswith("\n"):
                    f.write("\n")
                f.write(flag + "\n")
    except OSError:
        pass


def _load_dialog_fonts():
    fonts_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "fonts")
    if not os.path.isdir(fonts_dir):
        return
    for fname in os.listdir(fonts_dir):
        if fname.lower().endswith(".ttf"):
            QFontDatabase.addApplicationFont(os.path.join(fonts_dir, fname))


def _end_startup_feedback():
    """Tell the desktop our launch is over.

    The shell opens a launch sequence keyed on DESKTOP_STARTUP_ID when the
    launcher is clicked, and closes it when a window belonging to that launch
    appears. Qt never sets _NET_STARTUP_ID on its windows (confirmed with
    xprop), so the shell can't tell our window is the one it was waiting for
    and keeps the app in STARTING — which it renders as a busy cursor over its
    own panel — until the sequence times out seconds later. Neither path ever
    closes it on its own: the handoff exits without mapping a window at all,
    and a fresh launch maps one the shell won't match. So say so explicitly.

    Called before QApplication so Gdk gets a clean process; GTK is loaded here
    regardless, since QT_QPA_PLATFORMTHEME=gtk3 pulls it in anyway.
    """
    if not os.environ.get("DESKTOP_STARTUP_ID"):
        return
    try:
        import gi
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
        Gdk.init([])
        Gdk.notify_startup_complete()
        Gdk.flush()
    except Exception:
        # No PyGObject (some packaged builds) — the spinner just times out.
        pass


def _end_tray_activation():
    """Close the launch sequence the tray host opened for this click.

    GNOME's AppIndicator extension calls ProvideXdgActivationToken on our tray
    icon before delivering any click or menu action. On X11 that token is a
    startup-notification ID, and the extension only ends the sequence when the
    call *fails* — Qt implements it, so it succeeds and the sequence leaks.
    Mutter shows a busy cursor for it until its 15 s timeout, which made Quit
    and Show LDM look like LDM was still grinding away. Qt parks the token in
    XDG_ACTIVATION_TOKEN and never uses it on X11, so broadcast the standard
    startup-notification "remove" for it ourselves.

    Plain libX11 via ctypes rather than Gdk: the Flatpak runs on a KDE runtime
    with no GTK, and every X11 Qt session has libX11.
    """
    try:
        import ctypes, ctypes.util
        libc = ctypes.CDLL(None)
        libc.getenv.restype = ctypes.c_char_p
        token = libc.getenv(b"XDG_ACTIVATION_TOKEN")
        # On Wayland the token is a real xdg-activation token Qt consumes when
        # raising a window, so leave it alone there.
        if not token or QApplication.platformName() != "xcb":
            return
        libc.unsetenv(b"XDG_ACTIVATION_TOKEN")

        tok = token.decode("utf-8", "replace")
        tok = tok.replace("\\", "\\\\").replace('"', '\\"')
        # The ID contains spaces (it embeds the app name), so it must be quoted.
        msg = f'remove: ID="{tok}"'.encode() + b"\0"

        x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XCreateSimpleWindow.restype = ctypes.c_ulong
        x11.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + \
            [ctypes.c_int] * 2 + [ctypes.c_uint] * 3 + [ctypes.c_ulong] * 2
        x11.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
                                   ctypes.c_long, ctypes.c_void_p]
        x11.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

        class _ClientMessage(ctypes.Structure):
            # XClientMessageEvent. `data` is a union containing longs, so it is
            # 8-byte aligned — declaring it as char[20] shifts every byte by 4
            # and the window manager silently discards the garbled message.
            _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                        ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                        ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                        ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
                        ("_pad", ctypes.c_long * 24)]   # XEvent is 24 longs

        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return
        try:
            root = x11.XDefaultRootWindow(dpy)
            begin = x11.XInternAtom(dpy, b"_NET_STARTUP_INFO_BEGIN", 0)
            cont = x11.XInternAtom(dpy, b"_NET_STARTUP_INFO", 0)
            # Receivers reassemble the 20-byte chunks keyed on the sender's
            # window, so the message needs one of its own.
            win = x11.XCreateSimpleWindow(dpy, root, -100, -100, 1, 1, 0, 0, 0)
            for i in range(0, len(msg), 20):
                ev = _ClientMessage(type=33, send_event=1, display=dpy, window=win,  # ClientMessage
                                    message_type=begin if i == 0 else cont, format=8)
                chunk = msg[i:i + 20]
                ctypes.memmove(ev.data, chunk, len(chunk))
                x11.XSendEvent(dpy, root, 0, 1 << 22, ctypes.byref(ev))  # PropertyChangeMask
            x11.XDestroyWindow(dpy, win)
            x11.XFlush(dpy)
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        pass


# ── Start with system ─────────────────────────────────────────────────────────
# A standard XDG autostart entry. It starts LDM with --background, so it sits
# in the tray (bridge running, extension works) without opening the window.
BACKGROUND_FLAG = "--background"
AUTOSTART_FILE = os.path.join(_XDG_CONFIG_HOME, "autostart", "linux-downloader.desktop")


def _autostart_supported():
    # Inside Flatpak ~/.config/autostart isn't ours to write.
    return not os.environ.get("FLATPAK_ID")


def _autostart_exec():
    """The command the login session should run, ending in --background."""
    import shlex
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        return f"{shlex.quote(appimage)} {BACKGROUND_FLAG}"
    # Reuse the installed launcher's command, so whatever it sets up (PATH for
    # Deno, a wrapper script, the packaged /usr/bin/linux-downloader) still applies.
    for desktop in (
        os.path.join(HOME, ".local", "share", "applications", "downloader.desktop"),
        os.path.join(HOME, ".local", "share", "applications", "linux-download-manager.desktop"),
        "/usr/share/applications/linux-download-manager.desktop",
    ):
        try:
            with open(desktop, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("Exec="):
                        cmd = re.sub(r"\s%[A-Za-z]", "", line[5:].strip())
                        if cmd:
                            return f"{cmd} {BACKGROUND_FLAG}"
        except OSError:
            continue
    return (f"{shlex.quote(sys.executable)} "
            f"{shlex.quote(os.path.abspath(__file__))} {BACKGROUND_FLAG}")


_MAC_AGENT = os.path.join(HOME, "Library", "LaunchAgents", "io.github.matewinslet.ferosparkldm.plist")


def _mac_autostart_args():
    # Frozen .app: sys.executable is Contents/MacOS/<name>; else python + script.
    if getattr(sys, "frozen", False):
        return [sys.executable, BACKGROUND_FLAG]
    return [sys.executable, os.path.abspath(__file__), BACKGROUND_FLAG]


_WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_WIN_RUN_NAME = "Ferospark LDM"


def _win_autostart_cmd():
    import subprocess as _sp
    args = ([sys.executable, BACKGROUND_FLAG] if _FROZEN else
            [sys.executable.replace("python.exe", "pythonw.exe"),
             os.path.abspath(__file__), BACKGROUND_FLAG])
    return _sp.list2cmdline(args)


def autostart_enabled():
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY) as k:
                winreg.QueryValueEx(k, _WIN_RUN_NAME)
            return True
        except OSError:
            return False
    if IS_MAC:
        return os.path.exists(_MAC_AGENT)
    try:
        with open(AUTOSTART_FILE, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    return not re.search(r"^(Hidden=true|X-GNOME-Autostart-enabled=false)\s*$",
                         text, re.M | re.I)


def set_autostart(enabled):
    """Write or remove the autostart entry. Returns True on success."""
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
                if enabled:
                    winreg.SetValueEx(k, _WIN_RUN_NAME, 0, winreg.REG_SZ,
                                      _win_autostart_cmd())
                else:
                    try:
                        winreg.DeleteValue(k, _WIN_RUN_NAME)
                    except FileNotFoundError:
                        pass
            return True
        except OSError:
            return False
    if IS_MAC:
        try:
            if not enabled:
                if os.path.exists(_MAC_AGENT):
                    os.remove(_MAC_AGENT)
                return True
            import plistlib
            os.makedirs(os.path.dirname(_MAC_AGENT), exist_ok=True)
            with open(_MAC_AGENT, "wb") as f:
                plistlib.dump({
                    "Label": "io.github.matewinslet.ferosparkldm",
                    "ProgramArguments": _mac_autostart_args(),
                    "RunAtLoad": True,
                    "ProcessType": "Interactive",
                }, f)
            return True
        except OSError:
            return False
    try:
        if not enabled:
            if os.path.exists(AUTOSTART_FILE):
                os.remove(AUTOSTART_FILE)
            return True
        os.makedirs(os.path.dirname(AUTOSTART_FILE), exist_ok=True)
        with open(AUTOSTART_FILE, "w", encoding="utf-8") as f:
            f.write(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Ferospark LDM\n"
                "Comment=Start Ferospark LDM in the tray when you log in\n"
                f"Exec={_autostart_exec()}\n"
                "Icon=linux-downloader\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n"
                "X-GNOME-Autostart-Delay=5\n"
            )
        return True
    except OSError:
        return False


def _selftest(args):
    """`LDM --selftest OUTDIR [URL]`: headless check that a packaged build can
    actually download — bundled tools run, a plain HTTP download lands, yt-dlp
    downloads + ffmpeg merges. Writes selftest.txt in OUTDIR; exit 0 = pass."""
    outdir = os.path.abspath(args[0] if args else ".")
    os.makedirs(outdir, exist_ok=True)
    lines, ok = [], True

    def note(msg):
        lines.append(msg)
        with open(os.path.join(outdir, "selftest.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    note(f"platform={sys.platform} frozen={_FROZEN} yt-dlp={yt_dlp.version.__version__} "
         f"curl_cffi={_CURL_CFFI} aes={_HAS_AES}")
    for tool in ("ffmpeg", "ffprobe", "deno"):
        exe = shutil.which(tool)
        try:
            out = subprocess.run([exe, "-version" if tool != "deno" else "--version"],
                                 capture_output=True, text=True, timeout=30).stdout
            note(f"{tool}: {exe} :: {out.splitlines()[0] if out else '?'}")
        except Exception as e:
            ok = False
            note(f"{tool}: FAIL {exe} {e}")
    note(f"safe name: {fs_safe_name('a:b?c*.mp4')!r} {fs_safe_name('CON.txt')!r}")
    # YouTube's JS challenge solver scripts must be bundled (yt-dlp[default]).
    try:
        import yt_dlp_ejs
        note(f"yt-dlp-ejs: OK {yt_dlp_ejs.version}")
    except Exception as e:
        ok = False
        note(f"yt-dlp-ejs: FAIL {e!r}")
    # MP3 support: the bundled ffmpeg must have the LAME encoder.
    try:
        mp3 = os.path.join(outdir, "tone.mp3")
        subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                        "-c:a", "libmp3lame", "-b:a", "320k", mp3],
                       capture_output=True, timeout=60, check=True)
        good = os.path.getsize(mp3) > 1000
        ok &= good
        note(f"ffmpeg mp3 encode: {'OK' if good else 'FAIL'} {os.path.getsize(mp3)} bytes")
    except Exception as e:
        ok = False
        note(f"ffmpeg mp3 encode: FAIL {e!r}")
    _app = QApplication.instance() or QApplication(["ldm-selftest"])
    url = args[1] if len(args) > 1 else \
        "https://raw.githubusercontent.com/yt-dlp/yt-dlp/master/README.md"
    # Plain HTTP download through the real worker (into ~/Downloads/<cat>/).
    try:
        t = DownloadThread(url, "ldm selftest: file?.md")
        res = {}
        t.finished.connect(lambda m: res.setdefault("msg", m))
        t.name_finalized.connect(lambda n, p: res.setdefault("path", p))
        t.run()
        p = res.get("path", "")
        good = res.get("msg") == "Finished" and os.path.getsize(p) > 1000
        ok &= good
        note(f"http download: {'OK' if good else 'FAIL'} {res} "
             f"size={os.path.getsize(p) if p and os.path.exists(p) else 0}")
        if p and os.path.exists(p):
            os.remove(p)
    except Exception as e:
        ok = False
        note(f"http download: FAIL {e!r}")
    # yt-dlp: separate video + audio streams, merged by the bundled ffmpeg.
    try:
        vid = os.path.join(outdir, "yt.%(ext)s")
        with yt_dlp.YoutubeDL({"outtmpl": vid, "quiet": True, "no_warnings": True, "noprogress": True,
                               "format": "bv*[height<=240]+ba/b",
                               "paths": {"temp": YT_DLP_TEMP_DIR}}) as y:
            y.download(["https://www.youtube.com/watch?v=jNQXAC9IVRw"])
        got = [f for f in os.listdir(outdir) if f.startswith("yt.")]
        good = bool(got)
        note(f"yt-dlp + ffmpeg merge: {'OK' if good else 'FAIL'} {got}")
    except Exception as e:
        # YouTube often blocks datacenter IPs; report but don't fail on it.
        note(f"yt-dlp + ffmpeg merge: SKIPPED ({str(e)[:200]})")
    # yt-dlp audio-only → MP3 (the YouTube dialog's "Audio only" path).
    try:
        aud = os.path.join(outdir, "ytaudio.%(ext)s")
        with yt_dlp.YoutubeDL({"outtmpl": aud, "quiet": True, "no_warnings": True, "noprogress": True,
                               "format": "bestaudio/best",
                               "postprocessors": [{"key": "FFmpegExtractAudio",
                                                   "preferredcodec": "mp3",
                                                   "preferredquality": "320"}],
                               "paths": {"temp": YT_DLP_TEMP_DIR},
                               **ytdlp_fallback_opts()}) as y:
            y.download(["https://www.youtube.com/watch?v=jNQXAC9IVRw"])
        got = [f for f in os.listdir(outdir) if f.startswith("ytaudio.")]
        note(f"yt-dlp audio -> mp3: {'OK' if got == ['ytaudio.mp3'] else 'FAIL'} {got}")
        ok &= got == ["ytaudio.mp3"]
    except Exception as e:
        note(f"yt-dlp audio -> mp3: SKIPPED ({str(e)[:200]})")
    note("RESULT: " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def _ldm_already_running(port=9999):
    """True if an LDM is already answering on the bridge port."""
    try:
        import urllib.request
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/ping", timeout=2) as r:
            return r.read().strip() == b"LDM-OK"
    except Exception:
        return False


def _hand_off_to_running_instance(port=9999):
    """Ask an already-running LDM to unhide itself. True if one answered.

    Closing the window parks LDM in the tray, so clicking the launcher again
    starts a second process. Without this it would just die on the bridge port
    and the user would see nothing happen.
    """
    try:
        import urllib.request
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/show", timeout=2) as r:
            hit = r.read().strip() == b"LDM-SHOWN"
        return hit
    except Exception:
        return False


if __name__ == "__main__":
    if not (IS_MAC or IS_WIN) and not os.environ.get("QT_QPA_PLATFORMTHEME"):
        os.environ["QT_QPA_PLATFORMTHEME"] = "gtk3"
    if IS_WIN:
        # Own taskbar identity: our icon on the taskbar button, and toasts
        # labelled "Ferospark LDM" instead of "python".
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Ferospark.LDM")
        except Exception:
            pass
    if "--selftest" in sys.argv:
        sys.exit(_selftest(sys.argv[sys.argv.index("--selftest") + 1:]))
    log_line(f"Ferospark LDM starting: {sys.platform} frozen={_FROZEN} "
             f"python={sys.version.split()[0]} yt-dlp={yt_dlp.version.__version__}"
             f"{' (updated copy)' if _YTDLP_OVERRIDE_USED else ' (bundled)' if _FROZEN else ''} "
             f"ffmpeg={shutil.which('ffmpeg')} deno={shutil.which('deno')} "
             f"cookies={'cookies.txt' if os.path.exists(COOKIES_FILE) else 'firefox' if cookie_opts() else 'none'}")
    _ensure_ytdlp_config()
    _end_startup_feedback()
    background = BACKGROUND_FLAG in sys.argv
    if background:
        sys.argv = [a for a in sys.argv if a != BACKGROUND_FLAG]
        # Login start while LDM is already up: nothing to do, show nothing.
        if _ldm_already_running():
            sys.exit(0)
    elif _hand_off_to_running_instance():
        sys.exit(0)
    app = QApplication(sys.argv)
    app.setApplicationName("Ferospark LDM")
    # Ties the window to its .desktop file so the correct icon/app-id is used
    # under Wayland (and X11 WM_CLASS) — required for Flatpak icon association.
    app.setDesktopFileName("io.github.matewinslet.LinuxDownloader")
    # The window hides to the tray rather than closing, so Qt must not treat
    # "no visible windows" as a reason to exit.
    app.setQuitOnLastWindowClosed(False)
    _load_dialog_fonts()
    window = DownloadManager()

    class _YtdlpUpdated(QObject):
        ready = pyqtSignal(str)      # emitted from the update thread, queued to the UI
    _ytdlp_updated = _YtdlpUpdated()
    _ytdlp_updated.ready.connect(lambda v: window._notify(
        "YouTube support updated",
        f"yt-dlp {v} is ready. Quit and reopen Ferospark LDM to use it."))
    ytdlp_background_update(_ytdlp_updated.ready.emit)
    if IS_MAC:
        # Clicking the Dock icon while the window is parked in the menu-bar
        # tray should bring it back, like any Mac app.
        class _DockReopen(QObject):
            def eventFilter(self, obj, ev):
                if (ev.type() == QEvent.Type.ApplicationActivate
                        and not window.isVisible()
                        and not getattr(window, "_quitting", False)):
                    QTimer.singleShot(0, window._restore_from_tray)
                return False
        _dock_reopen = _DockReopen()
        app.installEventFilter(_dock_reopen)
    if not background:
        window.show()
    elif window.tray is None:
        # At login the panel's tray can appear a few seconds after LDM. Wait
        # for it; if it never comes there'd be no way back in, so open the window.
        _tray_wait = {"left": 20}
        def _wait_for_tray():
            if QSystemTrayIcon.isSystemTrayAvailable():
                window._init_tray()
            if window.tray is not None:
                return
            _tray_wait["left"] -= 1
            if _tray_wait["left"] <= 0:
                window.show()
            else:
                QTimer.singleShot(1000, _wait_for_tray)
        QTimer.singleShot(1000, _wait_for_tray)
    rc = app.exec()
    # curl_cffi runs transfers on a ThreadPoolExecutor, and concurrent.futures
    # registers an atexit hook that joins those workers regardless of daemon
    # status. A worker still inside curl.perform() therefore stalls interpreter
    # shutdown until the socket gives up — seconds of a busy cursor after Quit.
    # Everything worth persisting is written eagerly, so leave immediately.
    try:
        sys.stdout.flush(); sys.stderr.flush()
    except Exception:
        pass
    os._exit(rc)
