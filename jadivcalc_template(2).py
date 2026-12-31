#!/usr/bin/env python3
"""JadivCalc Template – parametrický generátor matematických príkladov (PyQt6).

Generuje N-ciferné čísla deliteľné zvoleným deliteľom (voliteľne s podmienkou
na deliteľnosť ciferného súčtu) vo vzostupnom alebo zostupnom poradí.

Výstup používa typografické znamienka (÷, ×); vzor príkladu sa odvodzuje
automaticky z parametrov (napr. 'abcd/3=3*x       a+b+c+d=3*y').

Nastavenia sú v samostatnom okne (tlačidlo v pravom hornom rohu).

Ukladá:
  - register použitých príkladov  -> template-math_used.json
  - definíciu šablóny + parametre  -> template-math.json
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
MAX_COUNT = 10_000
DIV_SIGN = "÷"
MUL_SIGN = "×"

DEFAULT_USED_FILE = "template-math_used.json"
DEFAULT_TEMPLATE_FILE = "template-math.json"

# --- automatická aktualizácia -----------------------------------------------

GITHUB_OWNER = "jan-tdy"
GITHUB_REPO = "jadivcalc-template"
GITHUB_API_TAGS = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/tags"
RAW_BASE = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}"


def version_tuple(v):
    """Rozparsuje verziu/tag ('v0.1.1', '1.2') na porovnateľnú n-ticu."""
    parts = []
    for chunk in str(v).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def fetch_latest_tag(timeout=6):
    """Vráti najnovší tag na GitHube (napr. 'v0.1.2'), alebo None."""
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
    """Stiahne zdrojový kód tohto skriptu publikovaný pod `tag`.

    `progress`, ak je zadané, sa volá s percentom (0-100) počas sťahovania
    (iba ak server uvedie dĺžku obsahu)."""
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
            raise OSError(f"Neúplné stiahnutie aktualizácie: prijatých {read} z {total} bajtov")
    return b"".join(chunks)


def install_update(tag, progress=None):
    """Stiahne `tag` a prepíše spustený skript (so zálohou .bak)."""
    new_code = download_script(tag, progress=progress)
    if not new_code or b"JadivCalc" not in new_code:
        raise OSError("Stiahnutý súbor sa zdá byť poškodený.")
    target = os.path.abspath(__file__)
    try:
        compile(new_code, target, "exec")
    except (SyntaxError, UnicodeDecodeError) as err:
        raise OSError("Stiahnutý súbor nie je platný Python.") from err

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
    """Znovu spustí appku a ukončí túto inštanciu (multiplatformový reštart)."""
    QProcess.startDetached(sys.executable,
                           [os.path.abspath(__file__), *sys.argv[1:]])
    QApplication.quit()


class _TagFetcher(QThread):
    """Stiahne najnovší tag mimo GUI vlákna; emituje (tag, error)."""
    result = pyqtSignal(object, object)

    def run(self):
        try:
            self.result.emit(fetch_latest_tag(), None)
        except (urllib.error.URLError, OSError, ValueError,
                json.JSONDecodeError) as e:
            self.result.emit(None, e)


class _Downloader(QThread):
    """Stiahne a nainštaluje `tag` mimo GUI vlákna, hlási priebeh."""
    progress = pyqtSignal(int)
    done = pyqtSignal(object)  # None pri úspechu, inak vyvolaná výnimka

    def __init__(self, tag):
        super().__init__()
        self._tag = tag

    def run(self):
        try:
            install_update(self._tag, progress=self.progress.emit)
            self.done.emit(None)
        except (urllib.error.URLError, OSError) as e:
            self.done.emit(e)


# Udrž referencie na bežiace vlákna, aby ich neodpratal garbage collector.
_update_threads = []


def _track(thread):
    """Sleduj pracovné vlákno a uvoľni ho až po úplnom dokončení."""
    _update_threads.append(thread)

    def _cleanup():
        if thread in _update_threads:
            _update_threads.remove(thread)
        thread.deleteLater()

    thread.finished.connect(_cleanup, Qt.ConnectionType.QueuedConnection)


def check_for_update(parent=None, silent=True):
    """Skontroluje na GitHube novší tag (na pozadí) a výsledok ukáže v okne.

    Sieťová požiadavka beží na pracovnom vlákne, takže GUI nikdy nezamrzne. Pri
    `silent` = True (automatická kontrola pri štarte) sa chyby aj prípad „máš
    najnovšiu verziu“ nezobrazia, takže sa aplikácia spustí aj offline. Pri
    False (manuálne „Skontrolovať aktualizácie“) sa zobrazí okno s priebehom
    a každý výsledok, aby používateľ videl, čo sa stalo.
    """
    busy = None
    if not silent:
        busy = QProgressDialog("Kontrolujem aktualizácie…", None, 0, 0, parent)
        busy.setWindowTitle("Aktualizácie")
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
    """Spracuje výsledok kontroly na GUI vlákne (okná, sťahovanie, reštart)."""
    # Widgety zachytáva queued lambda; ak ich (alebo appku) používateľ medzitým
    # zavrel počas kontroly na pozadí, skonči.
    if parent is not None and sip.isdeleted(parent):
        return
    if busy is not None and not sip.isdeleted(busy):
        busy.close()

    if error is not None:
        if not silent:
            QMessageBox.warning(
                parent, "Kontrola aktualizácií zlyhala",
                f"Nepodarilo sa spojiť s GitHubom kvôli kontrole aktualizácií:\n{error}")
        return

    if not tag:
        if not silent:
            QMessageBox.warning(parent, "Kontrola aktualizácií",
                                "Na GitHube sa nenašli žiadne vydania.")
        return

    if version_tuple(tag) <= version_tuple(APP_VERSION):
        if not silent:
            QMessageBox.information(
                parent, "Aktuálna verzia",
                f"Používaš najnovšiu verziu (v{APP_VERSION}).")
        return

    ask = QMessageBox(parent)
    ask.setIcon(QMessageBox.Icon.Information)
    ask.setWindowTitle("Dostupná aktualizácia")
    ask.setText(f"K dispozícii je nová verzia {tag} "
                f"(používaš v{APP_VERSION}).")
    ask.setInformativeText("Stiahnuť a nainštalovať teraz?")
    ask.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    ask.setDefaultButton(QMessageBox.StandardButton.Yes)
    if ask.exec() != QMessageBox.StandardButton.Yes:
        return

    dlg = QProgressDialog(f"Sťahujem {tag}…", None, 0, 100, parent)
    dlg.setWindowTitle("Aktualizujem")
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
    """Zatvorí okno priebehu a oznámi výsledok sťahovania."""
    if parent is not None and sip.isdeleted(parent):
        return
    if dlg is not None and not sip.isdeleted(dlg):
        dlg.close()
    if error is not None:
        QMessageBox.critical(parent, "Aktualizácia zlyhala",
                             f"Aktualizáciu sa nepodarilo nainštalovať:\n{error}")
        return

    done = QMessageBox(parent)
    done.setIcon(QMessageBox.Icon.Information)
    done.setWindowTitle("Aktualizácia dokončená")
    done.setText(f"Aktualizované na {tag}.")
    done.setInformativeText("Reštartovať teraz, aby sa nová verzia prejavila?")
    done.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    done.setDefaultButton(QMessageBox.StandardButton.Yes)
    if done.exec() == QMessageBox.StandardButton.Yes:
        restart_app()


# --- jadro (logika, nezávislá od GUI) ---------------------------------------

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
    """Zostaví vzor príkladu z parametrov, napr.
    'abcd/3=3*x       a+b+c+d=3*y' pre 4 číslice, deliteľa 3 a cif. súčet 3."""
    letters = [chr(ord("a") + i) for i in range(num_digits)]
    number = "".join(letters)
    parts = [f"{number}/{divisor}={divisor}*x"]
    if use_sum and sum_divisor > 0:
        parts.append(f"{'+'.join(letters)}={sum_divisor}*y")
    return "       ".join(parts)


def candidates(num_digits, divisor, use_sum, sum_divisor, order):
    """Lazily yield N-digit numbers that match the selected divisibility rules."""
    low = 1 if num_digits == 1 else 10 ** (num_digits - 1)
    high = 10 ** num_digits - 1
    start = low + ((-low) % divisor)
    numbers = range(start, high + 1, divisor)
    if order == "desc":
        numbers = reversed(numbers)
    if use_sum and sum_divisor > 0:
        for number in numbers:
            if digit_sum(number) % sum_divisor == 0:
                yield number
    else:
        yield from numbers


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
        "eq_div": f"{n}{DIV_SIGN}{divisor}={q}" + ("" if r == 0 else f" zv.{r}"),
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
    """Chyba pri načítaní registra; corrupt označuje súbor bezpečný na odloženie."""

    def __init__(self, message, corrupt=False):
        super().__init__(message)
        self.corrupt = corrupt


def atomic_write_json(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2)
    temporary = path + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    except OSError:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def load_registry(path):
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as source:
            data = json.load(source)
    except OSError as err:
        raise RegistryError(f"Register sa nedá načítať:\n{path}\n\n{err}", corrupt=False)
    except ValueError as err:
        raise RegistryError(f"Register neobsahuje platný JSON:\n{path}\n\n{err}", corrupt=True)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("examples"), list):
        return data["examples"]
    raise RegistryError(f"Register má neočakávanú štruktúru:\n{path}", corrupt=True)


def quarantine_registry(path):
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = f"{path}.corrupt-{timestamp}"
    os.replace(path, backup)
    return backup


def used_set(registry, divisor, sum_divisor):
    used = set()
    for record in registry:
        if not isinstance(record, dict):
            continue
        number = record.get("n", record.get("abcd"))
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        if "divisor" not in record:
            used.add(number)
        elif record["divisor"] == divisor and record.get("sum_divisor", 0) == sum_divisor:
            used.add(number)
    return used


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
    """Načíta predtým uložené parametre generovania z `path` (ak existujú).

    Vráti slovník "params" uložený funkciou `save_template` (napr. num_digits,
    divisor, use_sum, sum_divisor, order), alebo None, ak súbor chýba, nedá sa
    načítať, alebo neobsahuje použiteľné parametre."""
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


# --- okno nastavení ---------------------------------------------------------

class SettingsDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setWindowTitle(f"Nastavenia – {APP_NAME}")
        self.setMinimumWidth(540)
        self._build(settings)

    def _build(self, s):
        lay = QVBoxLayout(self)

        # Súbory
        files = QGroupBox("Súbory")
        fg = QGridLayout(files)
        fg.addWidget(QLabel("Register (JSON):"), 0, 0)
        self.used_path = QLineEdit(s["used_path"])
        fg.addWidget(self.used_path, 0, 1)
        bu = QPushButton("…")
        bu.setFixedWidth(32)
        bu.clicked.connect(lambda: self._pick(self.used_path))
        fg.addWidget(bu, 0, 2)

        fg.addWidget(QLabel("Šablóna (JSON):"), 1, 0)
        self.tpl_path = QLineEdit(s["tpl_path"])
        fg.addWidget(self.tpl_path, 1, 1)
        bt = QPushButton("…")
        bt.setFixedWidth(32)
        bt.clicked.connect(lambda: self._pick(self.tpl_path))
        fg.addWidget(bt, 1, 2)

        clear_btn = QPushButton("Vymazať register…")
        clear_btn.clicked.connect(self._clear_registry)
        fg.addWidget(clear_btn, 2, 1, 1, 2, Qt.AlignmentFlag.AlignRight)

        fg.setColumnStretch(1, 1)
        lay.addWidget(files)

        # Parametre generovania
        params = QGroupBox("Parametre generovania")
        pg = QGridLayout(params)
        pg.addWidget(QLabel("Počet číslic:"), 0, 0)
        self.num_digits = QSpinBox()
        self.num_digits.setRange(1, 6)
        self.num_digits.setValue(s["num_digits"])
        pg.addWidget(self.num_digits, 0, 1)

        pg.addWidget(QLabel("Deliteľ:"), 1, 0)
        self.divisor = QSpinBox()
        self.divisor.setRange(1, 9999)
        self.divisor.setValue(s["divisor"])
        pg.addWidget(self.divisor, 1, 1)

        self.use_sum = QCheckBox("Ciferný súčet musí byť deliteľný:")
        self.use_sum.setChecked(s["use_sum"])
        pg.addWidget(self.use_sum, 2, 0)
        self.sum_divisor = QSpinBox()
        self.sum_divisor.setRange(1, 99)
        self.sum_divisor.setValue(s["sum_divisor"])
        pg.addWidget(self.sum_divisor, 2, 1)
        self.use_sum.toggled.connect(self.sum_divisor.setEnabled)
        self.sum_divisor.setEnabled(s["use_sum"])

        pg.addWidget(QLabel("Poradie:"), 3, 0)
        self.order = QComboBox()
        self.order.addItems(["vzostupne", "zostupne", "náhodne"])
        self.order.setCurrentIndex({"asc": 0, "desc": 1, "random": 2}
                                   .get(s["order"], 0))
        pg.addWidget(self.order, 3, 1)
        pg.setColumnStretch(1, 1)
        lay.addWidget(params)

        # Ukladanie
        opts = QGroupBox("Ukladanie")
        og = QVBoxLayout(opts)
        self.skip_used = QCheckBox("Vynechať príklady, ktoré sú už v registri")
        self.skip_used.setChecked(s["skip_used"])
        og.addWidget(self.skip_used)
        self.save_used = QCheckBox("Uložiť vygenerované do registra")
        self.save_used.setChecked(s["save_used"])
        og.addWidget(self.save_used)
        self.save_tpl = QCheckBox("Uložiť šablónu do súboru")
        self.save_tpl.setChecked(s["save_tpl"])
        og.addWidget(self.save_tpl)
        lay.addWidget(opts)

        # Aktualizácie
        updates = QGroupBox("Aktualizácie")
        ug = QHBoxLayout(updates)
        ug.addWidget(QLabel(f"Aktuálna verzia: v{APP_VERSION}"))
        ug.addStretch(1)
        btn_upd = QPushButton("Skontrolovať aktualizácie")
        btn_upd.clicked.connect(lambda: check_for_update(self, silent=False))
        ug.addWidget(btn_upd)
        lay.addWidget(updates)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.accept)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)

    def _pick(self, line_edit):
        p, _ = QFileDialog.getSaveFileName(
            self, "Vybrať súbor", line_edit.text() or "data.json",
            "JSON (*.json);;Všetky súbory (*.*)")
        if p:
            line_edit.setText(p)

    def _clear_registry(self):
        path = self.used_path.text().strip()
        if not path:
            QMessageBox.warning(self, "Upozornenie", "Nie je zadaný register.")
            return
        reply = QMessageBox.question(
            self, "Vymazať register",
            "Týmto natrvalo vymažeš všetky príklady zaznamenané v\n"
            f"{path}\n\nVšetky príklady bude možné znova vygenerovať. Pokračovať?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            save_registry(path, [])
        except OSError as e:
            QMessageBox.critical(self, "Chyba pri mazaní registra", str(e))
            return
        QMessageBox.information(self, "Register vymazaný",
                                "Register bol vymazaný.")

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


# --- hlavné okno ------------------------------------------------------------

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

        # hlavička + tlačidlo nastavení v rohu
        top = QHBoxLayout()
        title = QLabel(APP_NAME)
        hf = QFont()
        hf.setPointSize(15)
        hf.setBold(True)
        title.setFont(hf)
        top.addWidget(title)
        top.addStretch(1)
        gear = QPushButton("⚙ Nastavenia")
        gear.clicked.connect(self.open_settings)
        top.addWidget(gear)
        root.addLayout(top)

        self.subtitle = QLabel()
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet("color: gray;")
        root.addWidget(self.subtitle)

        # počet + generovať
        row = QHBoxLayout()
        row.addWidget(QLabel("Počet príkladov:"))
        self.count = QSpinBox()
        self.count.setRange(1, MAX_COUNT)
        self.count.setValue(10)
        row.addWidget(self.count)
        row.addStretch(1)
        gen = QPushButton("Generovať")
        gen.setMinimumHeight(34)
        gen.setStyleSheet("font-weight: bold;")
        gen.clicked.connect(self.generate)
        row.addWidget(gen)
        self.btn_txt = QPushButton("Uložiť ako TXT")
        self.btn_txt.setMinimumHeight(34)
        self.btn_txt.setEnabled(False)
        self.btn_txt.clicked.connect(self.save_txt)
        row.addWidget(self.btn_txt)
        self.btn_txt_blank = QPushButton("Uložiť ako TXT (bez výsledkov)")
        self.btn_txt_blank.setMinimumHeight(34)
        self.btn_txt_blank.setEnabled(False)
        self.btn_txt_blank.clicked.connect(lambda: self.save_txt(blank=True))
        row.addWidget(self.btn_txt_blank)
        root.addLayout(row)

        # výstup
        out_box = QGroupBox("Výsledok")
        out_lay = QVBoxLayout(out_box)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setFont(QFont("Monospace", 10))
        out_lay.addWidget(self.out)
        root.addWidget(out_box, 1)

        self.status = QLabel("Pripravené.")
        root.addWidget(self.status)

    def open_settings(self):
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def _refresh_subtitle(self):
        s = self.settings.get_values()
        cond = f", ciferný súčet {DIV_SIGN}{s['sum_divisor']}" if s["use_sum"] else ""
        order = {"asc": "vzostupne", "desc": "zostupne",
                 "random": "náhodne"}.get(s["order"], "vzostupne")
        self.subtitle.setText(
            f"{s['num_digits']}-cifer. čísla deliteľné {s['divisor']}{cond} · {order}\n"
            f"Register: {s['used_path']}")

    def generate(self):
        s = self.settings.get_values()
        count = self.count.value()
        sum_divisor = s["sum_divisor"] if s["use_sum"] else 0

        try:
            registry = load_registry(s["used_path"])
        except RegistryError as err:
            if not err.corrupt:
                QMessageBox.critical(self, "Chyba pri čítaní registra", str(err))
                return
            try:
                backup = quarantine_registry(s["used_path"])
            except OSError as move_error:
                QMessageBox.critical(
                    self, "Chyba pri čítaní registra",
                    f"{err}\n\nPoškodený súbor sa nepodarilo odložiť; "
                    f"nič sa nevygenerovalo ani neuložilo:\n{move_error}")
                return
            QMessageBox.warning(
                self, "Poškodený register",
                f"{err}\n\nPoškodený súbor bol presunutý sem:\n{backup}\n\n"
                "Začne sa nový register.")
            registry = []

        used = used_set(registry, s["divisor"], sum_divisor)
        numbers = candidates(
            s["num_digits"], s["divisor"], s["use_sum"],
            s["sum_divisor"], s["order"]
        )
        if s["skip_used"]:
            numbers = (number for number in numbers if number not in used)

        if s["order"] == "random":
            pool = list(numbers)
            chosen = random.sample(pool, min(count, len(pool)))
        else:
            chosen = list(itertools.islice(numbers, count))

        if not chosen:
            QMessageBox.warning(self, "Upozornenie",
                                "Pre dané parametre nie sú dostupné žiadne nové príklady.")
            return
        if count > len(chosen):
            QMessageBox.warning(
                self, "Upozornenie",
                f"Dostupných je len {len(chosen)} príkladov. Vygeneruje sa {len(chosen)}.")

        records = [make_record(n, s["divisor"], s["use_sum"], s["sum_divisor"])
                   for n in chosen]
        notes = []
        if s["save_used"] and s["used_path"]:
            new = [r for r in records if r["n"] not in used]
            try:
                save_registry(s["used_path"], registry + new)
            except OSError as e:
                QMessageBox.critical(self, "Chyba pri ukladaní registra", str(e))
                return
            notes.append(f"register +{len(new)}")

        if s["save_tpl"] and s["tpl_path"]:
            params = {k: s[k] for k in
                      ("num_digits", "divisor", "use_sum", "sum_divisor", "order")}
            try:
                save_template(s["tpl_path"], s["template"], params, len(records))
            except OSError as e:
                QMessageBox.critical(self, "Chyba pri ukladaní šablóny", str(e))
                return
            notes.append("šablóna uložená")

        self._show(records)
        self.records = records
        self.records_settings = dict(s)
        self.btn_txt.setEnabled(True)
        self.btn_txt_blank.setEnabled(True)
        suffix = ("  (" + ", ".join(notes) + ")") if notes else ""
        self.status.setText(f"Vygenerovaných {len(records)} príkladov.{suffix}")

    def _format_lines(self, records, blank=False):
        w = max((len(str(r["n"])) for r in records), default=5)
        head = f"{'#':>4}  {'číslo':<{w}}  {'delenie':<16}  ciferný súčet"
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
        if not getattr(self, "records", None):
            return
        default_name = "priklady_bez_vysledkov.txt" if blank else "priklady.txt"
        p, _ = QFileDialog.getSaveFileName(
            self, "Uložiť ako TXT", default_name,
            "Text (*.txt);;Všetky súbory (*.*)")
        if not p:
            return
        s = self.records_settings or self.settings.get_values()
        cond = f", ciferný súčet {DIV_SIGN}{s['sum_divisor']}" if s["use_sum"] else ""
        order = {"asc": "vzostupne", "desc": "zostupne",
                 "random": "náhodne"}.get(s["order"], "vzostupne")
        header = [
            f"{APP_NAME} {APP_VERSION}" + (" – bez výsledkov" if blank else ""),
            f"Šablóna: {s['template']}",
            f"Parametre: {s['num_digits']}-cifer. deliteľné {s['divisor']}{cond} · {order}",
            f"Počet: {len(self.records)}   "
            f"({datetime.now().isoformat(timespec='seconds')})",
            "",
        ]
        body = self._format_lines(self.records, blank=blank)
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(header + body) + "\n")
        except OSError as e:
            QMessageBox.critical(self, "Chyba pri ukladaní", str(e))
            return
        self.status.setText(f"Uložené do {os.path.basename(p)}")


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
    # Kontrolu aktualizácií spusti až po vykreslení okna; pri chybách / aktuálnej
    # verzii ostane ticho, aby spustenie offline nič nerušilo.
    QTimer.singleShot(0, lambda: check_for_update(w, silent=True))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
