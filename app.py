import sys
import os
import logging
import shutil
import subprocess
import hashlib
from datetime import datetime
from pathlib import Path

from PIL import Image

from PySide6.QtCore import (
    Qt,
    QUrl,
    QSize,
    QPoint,
    QMimeData,
    QSettings,
    QTimer,
    QThreadPool,
    QRunnable,
    Signal,
    QObject,
)
from PySide6.QtGui import (
    QPixmap,
    QDrag,
    QImage,
    QIcon,
    QPainter,
    QColor,
    QShortcut,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QScrollArea,
    QGridLayout,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QMessageBox,
    QMenu,
    QFileDialog,
    QSystemTrayIcon,
    QFrame,
)


APP_NAME = "IMGapp"
ORG_NAME = "IMGapp"
GITHUB_REPO = "B0TN3T01/IMGapp"

def _read_version() -> str:
    try:
        p = Path(__file__).resolve().parent / "version.txt"
        if getattr(sys, "frozen", False):
            p = Path(sys._MEIPASS) / "version.txt"
        return p.read_text(encoding="utf-8").strip()
    except Exception:
        return "0.0.0"

APP_VERSION = _read_version()

SUPPORTED_FILE_TYPES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}

CARD_SPACING = 10
MIN_COLUMNS = 1
HISTORY_LIMIT = 500

CARD_SIZE_DEFAULT = 200
CARD_SIZE_MIN = 80
CARD_SIZE_MAX = 400
CARD_SIZE_STEP = 20

DUPLICATE_WINDOW_MS = 3000


# ---------------------------------------------------------------------------
# Темы
# ---------------------------------------------------------------------------

def apply_theme(app, dark: bool) -> None:
    """Применяет тёмную или светлую тему ко всему приложению."""
    if dark:
        from PySide6.QtGui import QPalette
        palette = QPalette()
        dark_colors = {
            QPalette.Window:          "#1e1e1e",
            QPalette.WindowText:      "#e0e0e0",
            QPalette.Base:            "#2b2b2b",
            QPalette.AlternateBase:   "#262626",
            QPalette.ToolTipBase:     "#2b2b2b",
            QPalette.ToolTipText:     "#e0e0e0",
            QPalette.Text:            "#e0e0e0",
            QPalette.Button:          "#3a3a3a",
            QPalette.ButtonText:      "#e0e0e0",
            QPalette.BrightText:      "#ffffff",
            QPalette.Link:            "#4da6ff",
            QPalette.Highlight:       "#2979ff",
            QPalette.HighlightedText: "#ffffff",
        }
        for role, hex_color in dark_colors.items():
            color = QColor(hex_color)
            palette.setColor(role, color)
            disabled = QColor(hex_color)
            disabled.setAlpha(110)
            palette.setColor(QPalette.Disabled, role, disabled)
        app.setPalette(palette)
        app.setStyleSheet("""
            QWidget        { background-color: #1e1e1e; color: #e0e0e0; }
            QScrollArea    { border: none; }
            QMenu          { background-color: #2b2b2b; color: #e0e0e0;
                             border: 1px solid #444; }
            QMenu::item:selected { background-color: #2979ff; color: #fff; }
            QPushButton    { background-color: #3a3a3a; color: #e0e0e0;
                             border: 1px solid #555; border-radius: 4px;
                             padding: 4px 10px; }
            QPushButton:hover    { background-color: #4a4a4a; }
            QPushButton:pressed  { background-color: #2979ff; }
            QLabel[frameShape="1"] { border: 1px solid #444;
                                     background-color: #2b2b2b; }
            QScrollBar:vertical        { background: #2b2b2b; width: 8px; }
            QScrollBar::handle:vertical { background: #555; border-radius: 4px; min-height: 20px; }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical { height: 0px; }
            QToolTip { background-color: #2b2b2b; color: #e0e0e0;
                       border: 1px solid #555; }
        """)
    else:
        app.setPalette(app.style().standardPalette())
        app.setStyleSheet("")



# ---------------------------------------------------------------------------
# Автообновление
# ---------------------------------------------------------------------------

class UpdateChecker(QObject):
    update_available = Signal(str, str)   # (latest_version, download_url)
    no_update = Signal()
    error = Signal(str)

    def check(self):
        import urllib.request
        import json

        try:
            url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
            req = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())

            latest = data.get("tag_name", "").lstrip("v")
            if not latest:
                self.no_update.emit()
                return

            download_url = ""
            for asset in data.get("assets", []):
                name = asset.get("name", "")
                if name.endswith(".exe") or name.endswith(".zip"):
                    download_url = asset.get("browser_download_url", "")
                    break

            if self._is_newer(latest, APP_VERSION):
                self.update_available.emit(latest, download_url)
            else:
                self.no_update.emit()

        except Exception as e:
            self.error.emit(str(e))

    @staticmethod
    def _is_newer(latest: str, current: str) -> bool:
        def parse(v):
            try:
                return tuple(int(x) for x in v.split("."))
            except ValueError:
                return (0,)
        return parse(latest) > parse(current)


class UpdateCheckerRunnable(QRunnable):
    def __init__(self, checker: UpdateChecker):
        super().__init__()
        self.checker = checker

    def run(self):
        self.checker.check()


class DownloaderSignals(QObject):
    finished = Signal(str, str)   # (latest_version, tmp_exe_path)
    error = Signal(str)


class UpdateDownloader(QRunnable):
    def __init__(self, latest: str, url: str):
        super().__init__()
        self.latest = latest
        self.url = url
        self.signals = DownloaderSignals()

    def run(self):
        import urllib.request
        import tempfile

        try:
            tmp_dir = Path(tempfile.mkdtemp())
            tmp_exe = tmp_dir / "IMGapp_new.exe"
            urllib.request.urlretrieve(self.url, tmp_exe)
            self.signals.finished.emit(self.latest, str(tmp_exe))
        except Exception as e:
            self.signals.error.emit(str(e))


def resource_path(relative_path: str) -> Path:
    """
    Path to bundled resources.

    Development:
        рядом с app.py

    PyInstaller .exe:
        внутри временной папки sys._MEIPASS
    """
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / relative_path

    return Path(__file__).resolve().parent / relative_path


WINDOW_ICON_PATH = resource_path("window_icon.ico")


def get_app_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        local_appdata = os.getenv("LOCALAPPDATA")
        if local_appdata:
            return Path(local_appdata) / APP_NAME
        return Path.home() / f".{APP_NAME}"

    return Path(__file__).resolve().parent


APP_DIR = get_app_data_dir()
IMAGE_DIR = APP_DIR / "images"
IMAGE_DIR.mkdir(parents=True, exist_ok=True)


def make_filename() -> Path:
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    return IMAGE_DIR / f"{timestamp}.png"


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def qimage_to_png_file(qimage: QImage) -> tuple[Path, str]:
    """
    Save QImage to PNG and return (path, pixel_hash).

    Hash is based on normalized raw pixels, not PNG file bytes.
    This prevents duplicate screenshots when Windows/clipboard fires
    two slightly different save events for the same image.
    """
    file_path = make_filename()

    normalized = qimage.convertToFormat(QImage.Format_RGBA8888)

    raw = bytes(normalized.bits())
    hash_data = (
        normalized.width().to_bytes(4, "little")
        + normalized.height().to_bytes(4, "little")
        + raw
    )
    h = _hash_bytes(hash_data)

    if not normalized.save(str(file_path), "PNG"):
        raise RuntimeError("Не удалось сохранить изображение из буфера.")

    return file_path, h


def image_file_to_png_file(source_path: Path) -> tuple[Path, str]:
    """
    Convert image file to PNG and return (path, pixel_hash).
    WEBP is supported if Pillow has WEBP support installed.
    """
    file_path = make_filename()

    with Image.open(source_path) as img:
        img = img.convert("RGBA")

        hash_data = (
            img.width.to_bytes(4, "little")
            + img.height.to_bytes(4, "little")
            + img.tobytes()
        )
        h = _hash_bytes(hash_data)

        img.save(file_path, "PNG")

    return file_path, h


class _ThumbSignals(QObject):
    ready = Signal(QImage)
    error = Signal()


class ThumbnailLoader(QRunnable):
    def __init__(self, file_path: Path, thumb_w: int, thumb_h: int):
        super().__init__()
        self.file_path = file_path
        self.thumb_w = thumb_w
        self.thumb_h = thumb_h
        self.signals = _ThumbSignals()

    def run(self):
        image = QImage(str(self.file_path))

        if image.isNull():
            self.signals.error.emit()
            return

        thumb = image.scaled(
            QSize(self.thumb_w, self.thumb_h),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

        self.signals.ready.emit(thumb)


class ImageCard(QLabel):
    def __init__(self, file_path: Path, card_size: int, on_delete=None, parent=None):
        super().__init__(parent)

        self.file_path = file_path
        self.drag_start_pos = QPoint()
        self.on_delete = on_delete
        self._thumb_loader = None

        self.setAlignment(Qt.AlignCenter)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self.setFrameShape(QFrame.Box)
        self.setFrameShadow(QFrame.Sunken)
        self.setLineWidth(1)
        self.setContentsMargins(6, 6, 6, 6)

        self._apply_size(card_size)
        self.set_thumbnail(card_size)

    def _apply_size(self, card_size: int):
        self.setFixedSize(card_size, int(card_size * 1.125))

    def resize_card(self, card_size: int):
        self._apply_size(card_size)
        self.set_thumbnail(card_size)

    def set_thumbnail(self, card_size: int):
        thumb_w = max(20, card_size - 20)
        thumb_h = int(thumb_w * 0.93)

        loader = ThumbnailLoader(self.file_path, thumb_w, thumb_h)
        loader.signals.ready.connect(self._on_thumb_ready)
        loader.signals.error.connect(self._on_thumb_error)

        self._thumb_loader = loader
        QThreadPool.globalInstance().start(loader)

    def _on_thumb_ready(self, image: QImage):
        pixmap = QPixmap.fromImage(image)
        self.setPixmap(pixmap)
        self.setToolTip(str(self.file_path))

    def _on_thumb_error(self):
        self.setPixmap(QPixmap())
        self.setText("Ошибка\nизображения")

    def _show_context_menu(self, pos):
        menu = QMenu(self)

        menu.addAction("Открыть", self._action_open)
        menu.addAction("Сохранить как…", self._action_save_as)
        menu.addAction("Копировать в буфер", self._action_copy_to_clipboard)
        menu.addSeparator()
        menu.addAction("Показать в папке", self._action_show_in_folder)
        menu.addSeparator()
        menu.addAction("Удалить", self._action_delete)

        menu.exec(self.mapToGlobal(pos))

    def _action_open(self):
        if not self.file_path.exists():
            QMessageBox.warning(self, "Ошибка", "Файл не найден.")
            return

        if sys.platform == "win32":
            os.startfile(self.file_path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(self.file_path)])
        else:
            subprocess.Popen(["xdg-open", str(self.file_path)])

    def _action_save_as(self):
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить как",
            str(Path.home() / self.file_path.name),
            "PNG Images (*.png);;All Files (*)",
        )

        if dest:
            shutil.copy2(self.file_path, dest)

    def _action_copy_to_clipboard(self):
        pixmap = QPixmap(str(self.file_path))

        if pixmap.isNull():
            QMessageBox.warning(self, "Ошибка", "Не удалось скопировать изображение.")
            return

        QApplication.clipboard().setPixmap(pixmap)

    def _action_show_in_folder(self):
        if not self.file_path.exists():
            QMessageBox.warning(self, "Ошибка", "Файл не найден.")
            return

        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(self.file_path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(self.file_path)])
        else:
            subprocess.Popen(["xdg-open", str(self.file_path.parent)])

    def _action_delete(self):
        reply = QMessageBox.question(
            self,
            "Удалить",
            f"Удалить файл?\n{self.file_path.name}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if reply == QMessageBox.Yes:
            self.file_path.unlink(missing_ok=True)

            if self.on_delete:
                self.on_delete(self)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._action_open()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_start_pos = event.position().toPoint()

    def mouseMoveEvent(self, event):
        if not event.buttons() & Qt.LeftButton:
            return

        distance = (event.position().toPoint() - self.drag_start_pos).manhattanLength()

        if distance < QApplication.startDragDistance():
            return

        if not self.file_path.exists():
            return

        mime_data = QMimeData()
        mime_data.setUrls([QUrl.fromLocalFile(str(self.file_path))])

        drag = QDrag(self)
        drag.setMimeData(mime_data)

        current_pixmap = self.pixmap()
        if current_pixmap and not current_pixmap.isNull():
            drag.setPixmap(current_pixmap)

        drag.exec(Qt.CopyAction)


class ClipboardImageGallery(QWidget):
    def __init__(self):
        super().__init__()

        self.setWindowTitle(APP_NAME)

        if WINDOW_ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(WINDOW_ICON_PATH)))

        self._settings = QSettings(ORG_NAME, APP_NAME)

        self.clipboard = QApplication.clipboard()
        self._recent_hashes: dict[str, int] = {}

        self.cards: list[ImageCard] = []
        self._card_size: int = self._settings.value(
            "ui/card_size",
            CARD_SIZE_DEFAULT,
            type=int,
        )
        self._card_size = max(CARD_SIZE_MIN, min(CARD_SIZE_MAX, self._card_size))

        self._always_on_top: bool = self._settings.value(
            "window/always_on_top",
            False,
            type=bool,
        )

        self._locked: bool = self._settings.value(
            "window/locked",
            False,
            type=bool,
        )

        self._dark_theme: bool = self._settings.value(
            "ui/dark_theme",
            True,       # тёмная тема по умолчанию
            type=bool,
        )

        self._current_columns = MIN_COLUMNS

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(80)
        self._resize_timer.timeout.connect(self._rebuild_grid)

        self._state_timer = QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.setInterval(500)
        self._state_timer.timeout.connect(self._save_state)

        self._build_ui()
        apply_theme(QApplication.instance(), self._dark_theme)

        self.quit_shortcut = QShortcut(QKeySequence("Ctrl+Q"), self)
        self.quit_shortcut.activated.connect(self._quit_app)

        self._restore_state()
        self._apply_always_on_top(self._always_on_top, show_after=True)
        self._apply_lock_state(self._locked, save=False)

        self.clipboard.dataChanged.connect(self.on_clipboard_changed)

        self._setup_tray()
        self.load_existing_images()
        self._update_title()
        self._apply_pending_update()
        self._check_for_updates(silent=True)

    def _build_ui(self):
        self.main_layout = QVBoxLayout(self)

        toolbar = QHBoxLayout()

        clear_button = QPushButton("Очистить")
        clear_button.clicked.connect(self.clear_gallery)

        settings_button = QPushButton("⚙  Настройки")
        settings_button.clicked.connect(self._show_settings_menu)

        self._watermark = QLabel(">_B0TN3T")
        self._watermark.setAlignment(Qt.AlignCenter)
        self._watermark.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._apply_watermark_style(self._dark_theme)

        toolbar.addWidget(clear_button)
        toolbar.addStretch()
        toolbar.addWidget(self._watermark)
        toolbar.addStretch()
        toolbar.addWidget(settings_button)

        self.main_layout.addLayout(toolbar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)

        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.container = QWidget()
        self.grid = QGridLayout(self.container)
        self.grid.setSpacing(CARD_SPACING)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        self.scroll.setWidget(self.container)
        self.main_layout.addWidget(self.scroll)

        self.scroll.viewport().installEventFilter(self)

        self._current_columns = self._compute_columns()

    def _apply_lock_state(self, locked: bool, save: bool = True):
        self._locked = locked

        if locked:
            self.setFixedSize(self.size())
        else:
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)

        if save:
            self._save_state()

    def _make_tray_icon(self) -> QIcon:
        if WINDOW_ICON_PATH.exists():
            return QIcon(str(WINDOW_ICON_PATH))

        pm = QPixmap(16, 16)
        pm.fill(QColor(0, 0, 0, 0))

        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#2b78d0"))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(0, 0, 16, 16, 3, 3)

        painter.setBrush(QColor("white"))
        painter.drawRect(2, 5, 12, 8)

        painter.setBrush(QColor("#2b78d0"))
        painter.drawRect(4, 7, 8, 4)

        painter.end()
        return QIcon(pm)

    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray = QSystemTrayIcon(self._make_tray_icon(), self)
        self.tray.setToolTip(APP_NAME)

        tray_menu = QMenu(self)  # родитель — окно, не удалится раньше времени
        tray_menu.addAction("Открыть", self._show_window)
        tray_menu.addSeparator()
        tray_menu.addAction("Выход", self._quit_app)

        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _show_window(self):
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _quit_app(self):
        self._save_state()

        if hasattr(self, "tray"):
            self.tray.hide()

        QApplication.quit()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self._show_window()

    def closeEvent(self, event):
        self._save_state()

        if hasattr(self, "tray") and self.tray.isVisible():
            event.ignore()
            self.hide()
            self.tray.showMessage(
                APP_NAME,
                "Приложение свёрнуто в трей. Нажмите на иконку, чтобы открыть.",
                QSystemTrayIcon.Information,
                2000,
            )
        else:
            event.accept()

    def _show_settings_menu(self):
        menu = QMenu(self)

        lock_action = menu.addAction("🔒  Блокировка окна")
        lock_action.setCheckable(True)
        lock_action.setChecked(self._locked)
        lock_action.triggered.connect(self._toggle_lock)

        ontop_action = menu.addAction("📌  Поверх всех окон")
        ontop_action.setCheckable(True)
        ontop_action.setChecked(self._always_on_top)
        ontop_action.triggered.connect(self._toggle_always_on_top)

        dark_action = menu.addAction("🌙  Тёмная тема")
        dark_action.setCheckable(True)
        dark_action.setChecked(self._dark_theme)
        dark_action.triggered.connect(self._toggle_dark_theme)

        menu.addSeparator()

        quit_action = menu.addAction("🚪  Выход")
        quit_action.triggered.connect(self._quit_app)

        btn = self.sender()
        pos = btn.mapToGlobal(btn.rect().bottomLeft())
        menu.exec(pos)

    def _apply_pending_update(self):
        tmp_exe = self._settings.value("update/pending_exe", "", type=str)
        if not tmp_exe:
            return

        self._settings.remove("update/pending_exe")
        self._settings.remove("update/pending_version")
        self._settings.sync()

        tmp_path = Path(tmp_exe)
        if tmp_path.exists():
            self._apply_update(str(tmp_path))

    def _check_for_updates(self, silent: bool = True):
        self._updater = UpdateChecker()
        self._updater.update_available.connect(self._on_update_available)
        self._updater.no_update.connect(lambda: None)
        self._updater.error.connect(lambda e: logging.warning("Update check error: %s", e))
        QThreadPool.globalInstance().start(UpdateCheckerRunnable(self._updater))

    def _on_update_available(self, latest: str, download_url: str):
        if not download_url:
            return
        # Тихое скачивание — пользователь ничего не видит
        downloader = UpdateDownloader(latest, download_url)
        downloader.signals.finished.connect(self._on_download_finished)
        downloader.signals.error.connect(
            lambda e: logging.warning("Update download error: %s", e)
        )
        QThreadPool.globalInstance().start(downloader)

    def _on_download_finished(self, latest: str, tmp_exe: str):
        self._settings.setValue("update/pending_exe", tmp_exe)
        self._settings.setValue("update/pending_version", latest)
        self._settings.sync()
        logging.info("Update v%s downloaded, will apply on next launch", latest)

    def _on_update_btn_clicked(self):
        pass

    def _apply_update(self, tmp_exe: str):
        if getattr(sys, "frozen", False):
            exe_path = Path(sys.executable).resolve()
        else:
            return  # в режиме разработки не заменяем файлы

        import tempfile
        bat_dir = Path(tempfile.mkdtemp())
        bat = bat_dir / "update.bat"
        bat.write_text(
            f"@echo off\n"
            f"timeout /t 2 /nobreak >nul\n"
            f"move /y \"{tmp_exe}\" \"{exe_path}\"\n"
            f"start \"\" \"{exe_path}\"\n"
            f"del \"%~f0\"\n",
            encoding="ascii",
        )

        import subprocess
        subprocess.Popen(
            ["cmd", "/c", str(bat)],
            creationflags=subprocess.DETACHED_PROCESS,
        )
        self._quit_app()

    def _toggle_lock(self, checked: bool):
        self._apply_lock_state(checked, save=True)

    def _toggle_always_on_top(self, checked: bool):
        self._always_on_top = checked
        self._apply_always_on_top(checked, show_after=True)
        self._save_state()

    def _apply_watermark_style(self, dark: bool):
        color = "rgba(255,255,255,40)" if dark else "rgba(0,0,0,40)"
        self._watermark.setStyleSheet(f"""
            color: {color};
            font-family: Consolas, monospace;
            font-size: 13px;
            font-weight: bold;
            letter-spacing: 2px;
            background: transparent;
        """)

    def _toggle_dark_theme(self, checked: bool):
        self._dark_theme = checked
        apply_theme(QApplication.instance(), checked)
        self._apply_watermark_style(checked)
        self._save_state()

    def _apply_always_on_top(self, checked: bool, show_after: bool = True):
        flags = self.windowFlags()

        if checked:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint

        self.setWindowFlags(flags)

        if show_after:
            self.show()

    def _update_title(self):
        self.setWindowTitle(f"{APP_NAME}  v{APP_VERSION}")

    def _compute_columns(self) -> int:
        if not hasattr(self, "scroll"):
            return MIN_COLUMNS

        available_width = self.scroll.viewport().width()
        columns = available_width // (self._card_size + CARD_SPACING)

        return max(MIN_COLUMNS, columns)

    def eventFilter(self, obj, event):
        if obj is self.scroll.viewport() and event.type() == event.Type.Wheel:
            if event.modifiers() & Qt.ControlModifier:
                if self._locked:
                    return True

                delta = event.angleDelta().y()
                self._zoom_cards(CARD_SIZE_STEP if delta > 0 else -CARD_SIZE_STEP)
                return True

        return super().eventFilter(obj, event)

    def _zoom_cards(self, delta: int):
        if self._locked:
            return

        viewport_max = self.scroll.viewport().width() - CARD_SPACING * 2
        upper = min(CARD_SIZE_MAX, max(CARD_SIZE_MIN, viewport_max))

        new_size = max(CARD_SIZE_MIN, min(upper, self._card_size + delta))

        if new_size == self._card_size:
            return

        self._card_size = new_size

        for card in self.cards:
            card.resize_card(new_size)

        self._rebuild_grid()
        self._schedule_save_state()

    def _rebuild_grid(self):
        if not hasattr(self, "grid"):
            return

        for card in self.cards:
            self.grid.removeWidget(card)

        columns = self._compute_columns()
        self._current_columns = columns

        for index, card in enumerate(self.cards):
            row = index // columns
            col = index % columns
            self.grid.addWidget(card, row, col)

    def add_image_card(self, file_path: Path, prepend: bool = False):
        card = ImageCard(
            file_path,
            card_size=self._card_size,
            on_delete=self.remove_card,
        )

        if prepend:
            self.cards.insert(0, card)
            self._rebuild_grid()
        else:
            self.cards.append(card)
            columns = max(MIN_COLUMNS, self._current_columns)
            index = len(self.cards) - 1
            row = index // columns
            col = index % columns
            self.grid.addWidget(card, row, col)

        self._update_title()

    def remove_card(self, card: ImageCard):
        if card in self.cards:
            self.cards.remove(card)

        self.grid.removeWidget(card)
        card.setParent(None)

        self._rebuild_grid()
        self._update_title()

    def _enforce_history_limit(self):
        files = sorted(IMAGE_DIR.glob("*.png"))

        excess = len(files) - HISTORY_LIMIT

        if excess <= 0:
            return

        paths_to_remove = set()

        for file_path in files[:excess]:
            file_path.unlink(missing_ok=True)
            paths_to_remove.add(file_path)

        cards_to_remove = [
            card for card in self.cards
            if card.file_path in paths_to_remove
        ]

        for card in cards_to_remove:
            if card in self.cards:
                self.cards.remove(card)

            self.grid.removeWidget(card)
            card.setParent(None)

        if cards_to_remove:
            self._rebuild_grid()
            self._update_title()

    def _is_recent_duplicate(self, h: str) -> bool:
        now = int(datetime.now().timestamp() * 1000)

        expired = [
            old_hash
            for old_hash, timestamp in self._recent_hashes.items()
            if now - timestamp > DUPLICATE_WINDOW_MS
        ]

        for old_hash in expired:
            self._recent_hashes.pop(old_hash, None)

        if h in self._recent_hashes:
            return True

        self._recent_hashes[h] = now
        return False

    def on_clipboard_changed(self):
        mime = self.clipboard.mimeData()

        try:
            if mime.hasImage():
                qimage = self.clipboard.image()

                if not qimage.isNull():
                    file_path, h = qimage_to_png_file(qimage)

                    if self._is_recent_duplicate(h):
                        file_path.unlink(missing_ok=True)
                        return

                    self.add_image_card(file_path, prepend=True)
                    self._enforce_history_limit()
                    return

            if mime.hasUrls():
                for url in mime.urls():
                    if not url.isLocalFile():
                        continue

                    source_path = Path(url.toLocalFile())

                    if source_path.suffix.lower() not in SUPPORTED_FILE_TYPES:
                        continue

                    file_path, h = image_file_to_png_file(source_path)

                    if self._is_recent_duplicate(h):
                        file_path.unlink(missing_ok=True)
                        continue

                    self.add_image_card(file_path, prepend=True)
                    self._enforce_history_limit()

        except Exception as e:
            logging.warning("Не удалось обработать буфер: %s", e)

    def load_existing_images(self):
        self._enforce_history_limit()

        for card in self.cards:
            self.grid.removeWidget(card)
            card.setParent(None)

        self.cards.clear()

        files = sorted(IMAGE_DIR.glob("*.png"), reverse=True)

        for file_path in files:
            self.add_image_card(file_path)

        self._update_title()

    def _restore_state(self):
        s = self._settings

        x = s.value("window/x", 100, type=int)
        y = s.value("window/y", 100, type=int)
        w = s.value("window/width", 900, type=int)
        h = s.value("window/height", 600, type=int)

        # Проверяем что окно попадает в пределы экрана
        screen = QApplication.primaryScreen().availableGeometry()
        margin = 50  # минимальный видимый край окна в пикселях

        if (x + w < margin or x > screen.right() - margin or
                y + h < margin or y > screen.bottom() - margin):
            # Координаты за экраном — центрируем окно
            x = (screen.width() - w) // 2
            y = (screen.height() - h) // 2

        self.setGeometry(x, y, w, h)

    def _save_state(self):
        s = self._settings
        geo = self.geometry()

        s.setValue("window/x", geo.x())
        s.setValue("window/y", geo.y())
        s.setValue("window/width", geo.width())
        s.setValue("window/height", geo.height())
        s.setValue("window/always_on_top", self._always_on_top)
        s.setValue("window/locked", self._locked)
        s.setValue("ui/card_size", self._card_size)
        s.setValue("ui/dark_theme", self._dark_theme)

        s.sync()

    def _schedule_save_state(self):
        if hasattr(self, "_state_timer"):
            self._state_timer.start()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._schedule_save_state()

    def resizeEvent(self, event):
        super().resizeEvent(event)

        if hasattr(self, "_resize_timer"):
            self._resize_timer.start()

        if not self._locked:
            self._schedule_save_state()

    def clear_gallery(self):
        for file_path in IMAGE_DIR.glob("*.png"):
            file_path.unlink(missing_ok=True)

        for card in self.cards:
            self.grid.removeWidget(card)
            card.setParent(None)

        self.cards.clear()
        self._recent_hashes.clear()
        self._update_title()


if __name__ == "__main__":
    import traceback

    log_path = Path(__file__).resolve().parent / "crash.log"

    try:
        app = QApplication(sys.argv)
        app.setStyle("Fusion")

        if WINDOW_ICON_PATH.exists():
            app.setWindowIcon(QIcon(str(WINDOW_ICON_PATH)))

        window = ClipboardImageGallery()
        window.show()

        sys.exit(app.exec())

    except Exception:
        err = traceback.format_exc()
        log_path.write_text(err, encoding="utf-8")
        print(err)
        input("CRASHED — press Enter to exit")