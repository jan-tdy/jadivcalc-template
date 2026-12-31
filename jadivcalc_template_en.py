#!/usr/bin/env python3
"""JadivCalc Template – parametric math-example generator (PyQt6).

Generates N-digit numbers divisible by a chosen divisor (optionally with a
condition on the divisibility of the digit sum), in ascending or descending
order.

Output uses typographic signs (÷, ×); the example pattern is derived
automatically from the parameters (e.g. 'abcd/3=3*x       a+b+c+d=3*y').

Settings live in a separate window (button in the top-right corner).

Saves:
  - registry of used examples       -> template-math_used.json
  - template definition + parameters -> template-math.json
"""

import itertools
import json
import os
import random
import shutil
import sys
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import quote

from PyQt6 import sip
from PyQt6.QtCore import Qt, QProcess, QSettings, QStandardPaths, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressDialog, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

APP_NAME = "JadivCalc Template"
APP_VERSION = "1.0.1"
DIV_SIGN = "÷"
MUL_SIGN = "×"

DEFAULT_USED_FILE = "template-math_used.json"
DEFAULT_TEMPLATE_FILE = "template-math.json"

# Upper bound for "Number of examples" – keeps the result view and output
# files responsive even for the largest parameter combinations.
MAX_COUNT = 10_000

# --- self-update ------------------------------------------------------------

GITHUB_OWNER = "jan-tdy"
GITHUB_REPO = "jadivcalc-template"
GITHUB_API_TAGS = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/tags"
RAW_BASE = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}"


def version_tuple(v):
    """Parse a version/tag string ('v0.1.1', '1.2') into a comparable tuple."""
    parts = []
    for chunk in str(v).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def fetch_latest_tag(timeout=6):
    """Return the newest tag name on GitHub (e.g. 'v0.1.2'), or None."""
    req = urllib.request.Request(
        GITHUB_API_TAGS,
        headers={"Accept": "application/vnd.github+json", "User-Agent": APP_NAME},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        tags = json.load(resp)
    if not isinstance(tags, list) or not tags:
        return None
    best = max(tags, key=lambda t: version_tuple(t.get("name", "")))
    return best.get("name")


def download_script(tag, progress=None, timeout=20):
    """Download this script's source as published under `tag`.

    `progress`, if given, is called with an integer percentage (0-100) as the
    download streams (only when the server reports a content length)."""
    filename = os.path.basename(os.path.abspath(__file__))
    url = f"{RAW_BASE}/{quote(tag)}/{quote(filename)}"
    req = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
    chunks = []
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        try:
            total = max(0, int(resp.headers.get("Content-Length") or 0))
        except (TypeError, ValueError):
            total = 0
        read = 0
        while True:
            chunk = resp.read(8192)
            if not chunk:
                break
            chunks.append(chunk)
            read += len(chunk)
            if progress and total:
                progress(min(100, int(read * 100 / total)))
        if total and read != total:
            raise OSError(f"Incomplete update download: received {read} of {total} bytes")
    return b"".join(chunks)


def install_update(tag, progress=None):
    """Download `tag` and overwrite the running script (keeping a .bak copy)."""
    new_code = download_script(tag, progress=progress)
    if not new_code or b"JadivCalc" not in new_code:
        raise OSError("Downloaded file looks invalid.")
    target = os.path.abspath(__file__)
    try:
        compile(new_code, target, "exec")
    except (SyntaxError, UnicodeDecodeError) as err:
        raise OSError("Downloaded file is not valid Python.") from err

    tmp = target + ".new"
    backup = target + ".bak"
    try:
        with open(tmp, "wb") as f:
            f.write(new_code)
        if os.path.exists(target):
            shutil.copy2(target, backup)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def restart_app():
    """Relaunch the app and quit this instance (cross-platform restart)."""
    QProcess.startDetached(sys.executable,
                           [os.path.abspath(__file__), *sys.argv[1:]])
    QApplication.quit()


class _TagFetcher(QThread):
    """Fetch the latest tag off the GUI thread; emit (tag, error)."""
    result = pyqtSignal(object, object)

    def run(self):
        try:
            self.result.emit(fetch_latest_tag(), None)
        except (urllib.error.URLError, OSError, ValueError,
                json.JSONDecodeError) as e:
            self.result.emit(None, e)


class _Downloader(QThread):
    """Download and install `tag` off the GUI thread, reporting progress."""
    progress = pyqtSignal(int)
    done = pyqtSignal(object)  # None on success, else the raised exception

    def __init__(self, tag):
        super().__init__()
        self._tag = tag

    def run(self):
        try:
            install_update(self._tag, progress=self.progress.emit)
            self.done.emit(None)
        except (urllib.error.URLError, OSError) as e:
            self.done.emit(e)


# Keep references to running worker threads so they aren't garbage-collected.
_update_threads = []


def _track(thread):
    """Track a worker thread and drop it once it has fully finished."""
    _update_threads.append(thread)

    def _cleanup():
        if thread in _update_threads:
            _update_threads.remove(thread)
        thread.deleteLater()

    thread.finished.connect(_cleanup, Qt.ConnectionType.QueuedConnection)


def check_for_update(parent=None, silent=True):
    """Check GitHub for a newer tag (in the background) and report via popups.

    The network request runs on a worker thread so the GUI never freezes. When
    `silent` is True (the automatic check at startup) errors and the "already
    up to date" case produce no popup, so the app starts cleanly even when
    offline. When False (a manual "Check for updates") a progress dialog is
    shown and every outcome is reported so the user can see what happened.
    """
    busy = None
    if not silent:
        busy = QProgressDialog("Checking for updates…", None, 0, 0, parent)
        busy.setWindowTitle("Updates")
        busy.setWindowModality(Qt.WindowModality.WindowModal)
        busy.setCancelButton(None)
        busy.setMinimumDuration(0)
        busy.show()

    fetcher = _TagFetcher()
    fetcher.result.connect(
        lambda tag, error: _apply_update_result(parent, silent, tag, error, busy),
        Qt.ConnectionType.QueuedConnection)
    _track(fetcher)
    fetcher.start()


def _apply_update_result(parent, silent, tag, error, busy=None):
    """Handle the fetch outcome on the GUI thread (popups, download, restart)."""
    # The widgets are captured by a queued lambda; bail out if the user closed
    # them (or the app) while the background check was running.
    if parent is not None and sip.isdeleted(parent):
        return
    if busy is not None and not sip.isdeleted(busy):
        busy.close()

    if error is not None:
        if not silent:
            QMessageBox.warning(
                parent, "Update check failed",
                f"Could not reach GitHub to check for updates:\n{error}")
        return

    if not tag:
        if not silent:
            QMessageBox.warning(parent, "Update check",
                                "No releases were found on GitHub.")
        return

    if version_tuple(tag) <= version_tuple(APP_VERSION):
        if not silent:
            QMessageBox.information(
                parent, "Up to date",
                f"You are running the latest version (v{APP_VERSION}).")
        return

    ask = QMessageBox(parent)
    ask.setIcon(QMessageBox.Icon.Information)
    ask.setWindowTitle("Update available")
    ask.setText(f"A new version {tag} is available "
                f"(you are running v{APP_VERSION}).")
    ask.setInformativeText("Download and install it now?")
    ask.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    ask.setDefaultButton(QMessageBox.StandardButton.Yes)
    if ask.exec() != QMessageBox.StandardButton.Yes:
        return

    dlg = QProgressDialog(f"Downloading {tag}…", None, 0, 100, parent)
    dlg.setWindowTitle("Updating")
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setCancelButton(None)
    dlg.setMinimumDuration(0)
    dlg.setValue(0)
    dlg.show()

    downloader = _Downloader(tag)
    downloader.progress.connect(dlg.setValue, Qt.ConnectionType.QueuedConnection)
    downloader.done.connect(
        lambda err: _finish_update(parent, tag, dlg, err),
        Qt.ConnectionType.QueuedConnection)
    _track(downloader)
    downloader.start()


def _finish_update(parent, tag, dlg, error):
    """Close the progress dialog and report the download outcome."""
    if parent is not None and sip.isdeleted(parent):
        return
    if dlg is not None and not sip.isdeleted(dlg):
        dlg.close()
    if error is not None:
        QMessageBox.critical(parent, "Update failed",
                             f"Could not install the update:\n{error}")
        return

    done = QMessageBox(parent)
    done.setIcon(QMessageBox.Icon.Information)
    done.setWindowTitle("Update complete")
    done.setText(f"Updated to {tag}.")
    done.setInformativeText("Restart now to use the new version?")
    done.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    done.setDefaultButton(QMessageBox.StandardButton.Yes)
    if done.exec() == QMessageBox.StandardButton.Yes:
        restart_app()


# --- core (GUI-independent logic) -------------------------------------------

def default_data_file_path(filename):
    """Return a stable per-user path and preserve a legacy file on first run."""
    data_dir = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppDataLocation
    )
    if not data_dir:
        data_dir = os.path.join(
            os.path.expanduser("~"), ".local", "share", "jadivcalc-template"
        )
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, filename)

    # Move the old working-directory file into the stable location once, without
    # overwriting data that already exists there.
    legacy_path = os.path.abspath(filename)
    if legacy_path != path and os.path.isfile(legacy_path) and not os.path.exists(path):
        try:
            shutil.copy2(legacy_path, path)
        except OSError:
            # Keep using the old file if migration is blocked by permissions.
            return legacy_path
    return path


def default_settings():
    file_settings = QSettings("jan-tdy", APP_NAME)
    used_path = file_settings.value("files/used_path", "", type=str)
    tpl_path = file_settings.value("files/tpl_path", "", type=str)
    return {
        "used_path": used_path or default_data_file_path(DEFAULT_USED_FILE),
        "tpl_path": tpl_path or default_data_file_path(DEFAULT_TEMPLATE_FILE),
        "num_digits": 4,
        "divisor": 3,
        "use_sum": True,
        "sum_divisor": 3,
        "order": "asc",
        "skip_used": True,
        "save_used": True,
        "save_tpl": True,
    }


def digit_sum(n):
    s = 0
    while n:
        s += n % 10
        n //= 10
    return s


def build_template(num_digits, divisor, use_sum, sum_divisor):
    """Build the example pattern from the parameters, e.g.
    'abcd/3=3*x       a+b+c+d=3*y' for 4 digits, divisor 3 and digit sum 3."""
    letters = [chr(ord("a") + i) for i in range(num_digits)]
    number = "".join(letters)
    parts = [f"{number}/{divisor}={divisor}*x"]
    if use_sum and sum_divisor > 0:
        parts.append(f"{'+'.join(letters)}={sum_divisor}*y")
    return "       ".join(parts)


def candidates(num_digits, divisor, use_sum, sum_divisor, order):
    """Lazily yield N-digit numbers divisible by `divisor`, optionally with a
    digit sum divisible by `sum_divisor`, in 'asc' or 'desc' order. Nothing is
    materialised, so callers that only need a few items stay fast."""
    low = 1 if num_digits == 1 else 10 ** (num_digits - 1)
    high = 10 ** num_digits - 1
    start = low + ((-low) % divisor)          # first >= low divisible by divisor
    nums = range(start, high + 1, divisor)
    if order == "desc":
        nums = reversed(nums)
    if use_sum and sum_divisor > 0:
        for n in nums:
            if digit_sum(n) % sum_divisor == 0:
                yield n
    else:
        yield from nums


def make_record(n, divisor, use_sum, sum_divisor):
    digits = [int(ch) for ch in str(n)]
    ds = sum(digits)
    q, r = divmod(n, divisor)
    rec = {
        "n": n,
        "digits": digits,
        "divisor": divisor,
        "quotient": q,
        "remainder": r,
        "digit_sum": ds,
        "eq_div": f"{n}{DIV_SIGN}{divisor}={q}" + ("" if r == 0 else f" r.{r}"),
    }
    plus = "+".join(str(d) for d in digits)
    if use_sum and sum_divisor > 0:
        rec["sum_divisor"] = sum_divisor
        rec["sum_quotient"] = ds // sum_divisor
        rec["eq_sum"] = f"{plus}={sum_divisor}{MUL_SIGN}{ds // sum_divisor}"
    else:
        rec["eq_sum"] = f"{plus}={ds}"
    return rec


class RegistryError(Exception):
    """The registry could not be read. `corrupt` is True when the file exists
    but its content is not a valid registry (safe to move aside), False for
    I/O problems (the file must be left untouched)."""

    def __init__(self, message, corrupt):
        super().__init__(message)
        self.corrupt = corrupt


def atomic_write_json(path, data):
    """Write `data` as JSON via a temp file and os.replace, so a crash or a
    serialization error can never leave `path` half-written."""
    text = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def load_registry(path):
    """Return the list of recorded examples. A missing file is an empty
    registry; an unreadable or unparseable file raises RegistryError instead of
    silently looking empty (which would make the next save wipe it)."""
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise RegistryError(f"Cannot read registry:\n{path}\n\n{e}", corrupt=False)
    except ValueError as e:      # JSONDecodeError and UnicodeDecodeError
        raise RegistryError(f"Registry is not valid JSON:\n{path}\n\n{e}", corrupt=True)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("examples"), list):
        return data["examples"]
    raise RegistryError(f"Registry has an unexpected structure:\n{path}",
                        corrupt=True)


def quarantine_registry(path):
    """Move an unusable registry aside (never deleted) and return the new name."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = f"{path}.corrupt-{stamp}"
    os.replace(path, dest)
    return dest


def used_set(registry, divisor, sum_divisor):
    """Numbers already recorded for the given parameter combination.

    A record matches when its divisor and digit-sum divisor (0 = no digit-sum
    condition) are the same. Records written by older versions carry no
    parameters; they are treated as matching any combination so that they can
    never cause repeats."""
    out = set()
    for r in registry:
        if not isinstance(r, dict):
            continue
        n = r.get("n", r.get("abcd"))    # "abcd": backward compatibility
        if not isinstance(n, int) or isinstance(n, bool):
            continue
        if "divisor" not in r:
            out.add(n)
        elif r["divisor"] == divisor and r.get("sum_divisor", 0) == sum_divisor:
            out.add(n)
    return out


def save_registry(path, registry):
    atomic_write_json(path, registry)


def save_template(path, template_str, params, last_count):
    data = {
        "template": template_str,
        "params": params,
        "last_generated_count": last_count,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    atomic_write_json(path, data)


def validate_template_params(params):
    """Keep only saved values that are safe for the settings widgets."""
    if not isinstance(params, dict):
        return {}
    integer_ranges = {
        "num_digits": (1, 6),
        "divisor": (1, 9999),
        "sum_divisor": (1, 99),
    }
    valid = {}
    for key, value in params.items():
        if key in integer_ranges:
            low, high = integer_ranges[key]
            if type(value) is int and low <= value <= high:
                valid[key] = value
        elif key == "use_sum" and type(value) is bool:
            valid[key] = value
        elif key == "order" and value in ("asc", "desc", "random"):
            valid[key] = value
    return valid


def load_template(path):
    """Load previously saved generation parameters from `path`, if any.

    Returns the "params" dict saved by `save_template` (e.g. num_digits,
    divisor, use_sum, sum_divisor, order), or None if the file is missing,
    unreadable, or has no usable parameters."""
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return None
    if isinstance(data, dict) and isinstance(data.get("params"), dict):
        return validate_template_params(data["params"])
    return None


# --- settings window --------------------------------------------------------

class SettingsDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setWindowTitle(f"Settings – {APP_NAME}")
        self.setMinimumWidth(540)
        self._build(settings)

    def _build(self, s):
        lay = QVBoxLayout(self)

        # Files
        files = QGroupBox("Files")
        fg = QGridLayout(files)
        fg.addWidget(QLabel("Registry (JSON):"), 0, 0)
        self.used_path = QLineEdit(s["used_path"])
        fg.addWidget(self.used_path, 0, 1)
        bu = QPushButton("…")
        bu.setFixedWidth(32)
        bu.clicked.connect(lambda: self._pick(self.used_path))
        fg.addWidget(bu, 0, 2)

        fg.addWidget(QLabel("Template (JSON):"), 1, 0)
        self.tpl_path = QLineEdit(s["tpl_path"])
        fg.addWidget(self.tpl_path, 1, 1)
        bt = QPushButton("…")
        bt.setFixedWidth(32)
        bt.clicked.connect(lambda: self._pick(self.tpl_path))
        fg.addWidget(bt, 1, 2)

        clear_btn = QPushButton("Clear registry…")
        clear_btn.clicked.connect(self._clear_registry)
        fg.addWidget(clear_btn, 2, 1, 1, 2, Qt.AlignmentFlag.AlignRight)

        fg.setColumnStretch(1, 1)
        lay.addWidget(files)

        # Generation parameters
        params = QGroupBox("Generation parameters")
        pg = QGridLayout(params)
        pg.addWidget(QLabel("Number of digits:"), 0, 0)
        self.num_digits = QSpinBox()
        self.num_digits.setRange(1, 6)
        self.num_digits.setValue(s["num_digits"])
        pg.addWidget(self.num_digits, 0, 1)

        pg.addWidget(QLabel("Divisor:"), 1, 0)
        self.divisor = QSpinBox()
        self.divisor.setRange(1, 9999)
        self.divisor.setValue(s["divisor"])
        pg.addWidget(self.divisor, 1, 1)

        self.use_sum = QCheckBox("Digit sum must be divisible by:")
        self.use_sum.setChecked(s["use_sum"])
        pg.addWidget(self.use_sum, 2, 0)
        self.sum_divisor = QSpinBox()
        self.sum_divisor.setRange(1, 99)
        self.sum_divisor.setValue(s["sum_divisor"])
        pg.addWidget(self.sum_divisor, 2, 1)
        self.use_sum.toggled.connect(self.sum_divisor.setEnabled)
        self.sum_divisor.setEnabled(s["use_sum"])

        pg.addWidget(QLabel("Order:"), 3, 0)
        self.order = QComboBox()
        self.order.addItems(["ascending", "descending", "random"])
        self.order.setCurrentIndex({"asc": 0, "desc": 1, "random": 2}
                                   .get(s["order"], 0))
        pg.addWidget(self.order, 3, 1)
        pg.setColumnStretch(1, 1)
        lay.addWidget(params)

        # Saving
        opts = QGroupBox("Saving")
        og = QVBoxLayout(opts)
        self.skip_used = QCheckBox("Skip examples already in the registry")
        self.skip_used.setChecked(s["skip_used"])
        og.addWidget(self.skip_used)
        self.save_used = QCheckBox("Save generated examples to the registry")
        self.save_used.setChecked(s["save_used"])
        og.addWidget(self.save_used)
        self.save_tpl = QCheckBox("Save template to file")
        self.save_tpl.setChecked(s["save_tpl"])
        og.addWidget(self.save_tpl)
        lay.addWidget(opts)

        # Updates
        updates = QGroupBox("Updates")
        ug = QHBoxLayout(updates)
        ug.addWidget(QLabel(f"Current version: v{APP_VERSION}"))
        ug.addStretch(1)
        btn_upd = QPushButton("Check for updates")
        btn_upd.clicked.connect(lambda: check_for_update(self, silent=False))
        ug.addWidget(btn_upd)
        lay.addWidget(updates)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.accept)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)

    def _pick(self, line_edit):
        p, _ = QFileDialog.getSaveFileName(
            self, "Select file", line_edit.text() or "data.json",
            "JSON (*.json);;All files (*.*)")
        if p:
            line_edit.setText(p)

    def _clear_registry(self):
        path = self.used_path.text().strip()
        if not path:
            QMessageBox.warning(self, "Warning", "No registry file is set.")
            return
        reply = QMessageBox.question(
            self, "Clear registry",
            "This will permanently delete every example recorded in\n"
            f"{path}\n\nAll examples will be eligible for generation again. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            save_registry(path, [])
        except OSError as e:
            QMessageBox.critical(self, "Error clearing registry", str(e))
            return
        QMessageBox.information(self, "Registry cleared",
                                "The registry has been cleared.")

    def get_values(self):
        num_digits = self.num_digits.value()
        divisor = self.divisor.value()
        use_sum = self.use_sum.isChecked()
        sum_divisor = self.sum_divisor.value()
        used_path = os.path.abspath(self.used_path.text().strip() or default_data_file_path(DEFAULT_USED_FILE))
        tpl_path = os.path.abspath(self.tpl_path.text().strip() or default_data_file_path(DEFAULT_TEMPLATE_FILE))
        file_settings = QSettings("jan-tdy", APP_NAME)
        file_settings.setValue("files/used_path", used_path)
        file_settings.setValue("files/tpl_path", tpl_path)
        file_settings.sync()
        return {
            "used_path": used_path,
            "tpl_path": tpl_path,
            "template": build_template(num_digits, divisor, use_sum, sum_divisor),
            "num_digits": num_digits,
            "divisor": divisor,
            "use_sum": use_sum,
            "sum_divisor": sum_divisor,
            "order": {0: "asc", 1: "desc", 2: "random"}.get(
                self.order.currentIndex(), "asc"),
            "skip_used": self.skip_used.isChecked(),
            "save_used": self.save_used.isChecked(),
            "save_tpl": self.save_tpl.isChecked(),
        }


# --- main window ------------------------------------------------------------

class App(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.resize(720, 620)
        self.setMinimumSize(560, 480)
        self.records = []
        self.records_settings = None  # settings the current records were generated with
        settings = default_settings()
        saved = load_template(settings["tpl_path"])
        if saved:
            for key in ("num_digits", "divisor", "use_sum", "sum_divisor", "order"):
                if key in saved:
                    settings[key] = saved[key]
        self.settings = SettingsDialog(self, settings)
        self.settings.finished.connect(self._refresh_subtitle)
        self._build()
        self._refresh_subtitle()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # header + settings button in the corner
        top = QHBoxLayout()
        title = QLabel(APP_NAME)
        hf = QFont()
        hf.setPointSize(15)
        hf.setBold(True)
        title.setFont(hf)
        top.addWidget(title)
        top.addStretch(1)
        gear = QPushButton("⚙ Settings")
        gear.clicked.connect(self.open_settings)
        top.addWidget(gear)
        root.addLayout(top)

        self.subtitle = QLabel()
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet("color: gray;")
        root.addWidget(self.subtitle)

        # count + generate + export
        row = QHBoxLayout()
        row.addWidget(QLabel("Number of examples:"))
        self.count = QSpinBox()
        self.count.setRange(1, MAX_COUNT)
        self.count.setValue(10)
        row.addWidget(self.count)
        row.addStretch(1)
        gen = QPushButton("Generate")
        gen.setMinimumHeight(34)
        gen.setStyleSheet("font-weight: bold;")
        gen.clicked.connect(self.generate)
        row.addWidget(gen)
        self.btn_txt = QPushButton("Save as TXT")
        self.btn_txt.setMinimumHeight(34)
        self.btn_txt.setEnabled(False)
        self.btn_txt.clicked.connect(self.save_txt)
        row.addWidget(self.btn_txt)
        self.btn_txt_blank = QPushButton("Save as TXT (no results)")
        self.btn_txt_blank.setMinimumHeight(34)
        self.btn_txt_blank.setEnabled(False)
        self.btn_txt_blank.clicked.connect(lambda: self.save_txt(blank=True))
        row.addWidget(self.btn_txt_blank)
        root.addLayout(row)

        # output
        out_box = QGroupBox("Result")
        out_lay = QVBoxLayout(out_box)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setFont(QFont("Monospace", 10))
        out_lay.addWidget(self.out)
        root.addWidget(out_box, 1)

        self.status = QLabel("Ready.")
        root.addWidget(self.status)

    def open_settings(self):
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def _refresh_subtitle(self):
        s = self.settings.get_values()
        cond = f", digit sum {DIV_SIGN}{s['sum_divisor']}" if s["use_sum"] else ""
        order = {"asc": "ascending", "desc": "descending",
                 "random": "random"}.get(s["order"], "ascending")
        self.subtitle.setText(
            f"{s['num_digits']}-digit numbers divisible by {s['divisor']}{cond} · {order}\n"
            f"Registry: {s['used_path']}")

    def generate(self):
        s = self.settings.get_values()
        count = self.count.value()
        sum_div = s["sum_divisor"] if s["use_sum"] else 0

        try:
            registry = load_registry(s["used_path"])
        except RegistryError as e:
            if not e.corrupt:
                QMessageBox.critical(self, "Error reading registry", str(e))
                return
            # Keep the damaged file as a backup, then start a fresh registry.
            try:
                backup = quarantine_registry(s["used_path"])
            except OSError as err:
                QMessageBox.critical(
                    self, "Error reading registry",
                    f"{e}\n\nIt could not be moved aside, so nothing was "
                    f"generated or saved:\n{err}")
                return
            QMessageBox.warning(
                self, "Registry was corrupt",
                f"{e}\n\nThe damaged file was moved to:\n{backup}\n\n"
                "A new registry will be started.")
            registry = []
        used = used_set(registry, s["divisor"], sum_div)

        gen = candidates(s["num_digits"], s["divisor"], s["use_sum"],
                         s["sum_divisor"], s["order"])
        if s["skip_used"]:
            gen = (n for n in gen if n not in used)

        if s["order"] == "random":
            # Uniform sample over every eligible number, without a full shuffle.
            pool = list(gen)
            chosen = random.sample(pool, min(count, len(pool)))
        else:
            chosen = list(itertools.islice(gen, count))

        if not chosen:
            QMessageBox.warning(self, "Warning",
                                "No new examples available for the given parameters.")
            return
        if count > len(chosen):
            QMessageBox.warning(
                self, "Warning",
                f"Only {len(chosen)} examples available. {len(chosen)} will be generated.")

        records = [make_record(n, s["divisor"], s["use_sum"], s["sum_divisor"])
                   for n in chosen]

        notes = []
        if s["save_used"] and s["used_path"]:
            new = [r for r in records if r["n"] not in used]
            try:
                save_registry(s["used_path"], registry + new)
            except OSError as e:
                QMessageBox.critical(self, "Error saving registry", str(e))
                return
            notes.append(f"registry +{len(new)}")

        if s["save_tpl"] and s["tpl_path"]:
            params = {k: s[k] for k in
                      ("num_digits", "divisor", "use_sum", "sum_divisor", "order")}
            try:
                save_template(s["tpl_path"], s["template"], params, len(records))
            except OSError as e:
                QMessageBox.critical(self, "Error saving template", str(e))
                return
            notes.append("template saved")

        self._show(records)
        self.records = records
        self.records_settings = dict(s)
        self.btn_txt.setEnabled(True)
        self.btn_txt_blank.setEnabled(True)
        suffix = ("  (" + ", ".join(notes) + ")") if notes else ""
        self.status.setText(f"Generated {len(records)} examples.{suffix}")

    def _format_lines(self, records, blank=False):
        w = max((len(str(r["n"])) for r in records), default=5)
        head = f"{'#':>4}  {'number':<{w}}  {'division':<16}  digit sum"
        lines = [head, "─" * max(len(head), 40)]
        for i, r in enumerate(records, 1):
            if blank:
                eq_div = f"{r['n']}{DIV_SIGN}{r['divisor']}="
                eq_sum = "+".join(str(d) for d in r["digits"]) + "="
            else:
                eq_div = r["eq_div"]
                eq_sum = r["eq_sum"]
            lines.append(f"{i:>4}  {r['n']:<{w}}  {eq_div:<16}  {eq_sum}")
        return lines

    def _show(self, records):
        self.out.setPlainText("\n".join(self._format_lines(records)))

    def save_txt(self, blank=False):
        if not self.records:
            return
        default_name = "examples_blank.txt" if blank else "examples.txt"
        p, _ = QFileDialog.getSaveFileName(
            self, "Save as TXT", default_name,
            "Text (*.txt);;All files (*.*)")
        if not p:
            return
        s = self.records_settings or self.settings.get_values()
        cond = f", digit sum {DIV_SIGN}{s['sum_divisor']}" if s["use_sum"] else ""
        order = {"asc": "ascending", "desc": "descending",
                 "random": "random"}.get(s["order"], "ascending")
        header = [
            f"{APP_NAME} {APP_VERSION}" + (" – no results" if blank else ""),
            f"Template: {s['template']}",
            f"Parameters: {s['num_digits']}-digit divisible by {s['divisor']}{cond} · {order}",
            f"Count: {len(self.records)}   "
            f"({datetime.now().isoformat(timespec='seconds')})",
            "",
        ]
        body = self._format_lines(self.records, blank=blank)
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(header + body) + "\n")
        except OSError as e:
            QMessageBox.critical(self, "Error saving", str(e))
            return
        self.status.setText(f"Saved to {os.path.basename(p)}")


def main():
    app = QApplication(sys.argv)
    app.setOrganizationName("jan-tdy")
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    icon_file = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "assets", "jadivcalc.svg")
    if os.path.isfile(icon_file):
        app.setWindowIcon(QIcon(icon_file))
    w = App()
    w.show()
    # Run the startup update check once the window is painted; stay silent on
    # errors / "up to date" so launching offline is never interrupted.
    QTimer.singleShot(0, lambda: check_for_update(w, silent=True))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
