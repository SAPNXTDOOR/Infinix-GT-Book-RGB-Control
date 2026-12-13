import ctypes
import sys
from collections.abc import Callable

import pystray
from PIL import Image, ImageDraw

from config import find_icon_path


def set_windows_app_id(app_id: str = "GTBook.RGBControl") -> None:
    """Ensure the Windows taskbar uses our custom icon instead of Python's icon."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def enable_windows_dark_menus() -> None:
    """Force native Win32 popup menus (used by pystray) into dark mode on Win10/11."""
    if sys.platform != "win32":
        return
    try:
        uxtheme = ctypes.WinDLL("uxtheme")
        set_preferred_app_mode = uxtheme[135]
        set_preferred_app_mode.argtypes = [ctypes.c_int]
        set_preferred_app_mode.restype = ctypes.c_int
        set_preferred_app_mode(2)  # 2 = ForceDark
        flush_menu_themes = uxtheme[136]
        flush_menu_themes.argtypes = []
        flush_menu_themes.restype = None
        flush_menu_themes()
    except Exception:
        pass


def create_tray_icon_image() -> Image.Image:
    """Fallback dark-themed RGB badge icon if no custom icon file is present."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    draw.rounded_rectangle(
        (2, 2, size - 3, size - 3),
        radius=14,
        fill="#16161B",
        outline="#343440",
        width=2,
    )
    ring_box = (13, 13, size - 14, size - 14)
    draw.arc(ring_box, start=210, end=330, fill="#00E5FF", width=7)
    draw.arc(ring_box, start=330, end=90, fill="#8F00FF", width=7)
    draw.arc(ring_box, start=90, end=210, fill="#FF2A6D", width=7)
    draw.ellipse((26, 26, 38, 38), fill="#E4E4EA")
    return img


def load_tray_icon_image() -> Image.Image:
    """Load icon.ico or icon.png for the tray, or fall back to the default badge."""
    icon_path = find_icon_path()
    if icon_path:
        try:
            with Image.open(icon_path) as img:
                return img.convert("RGBA").copy()
        except Exception:
            pass
    return create_tray_icon_image()


class TrayManager:
    """Manages the Windows system tray icon with Open and Exit actions."""

    def __init__(self, on_open: Callable[[], None], on_exit: Callable[[], None]):
        self._on_open = on_open
        self._on_exit = on_exit
        self._icon: pystray.Icon | None = None

    @property
    def is_active(self) -> bool:
        return self._icon is not None

    def start(self) -> None:
        if self._icon is not None:
            return
        try:
            menu = pystray.Menu(
                pystray.MenuItem("Open", lambda _i, _m: self._on_open(), default=True),
                pystray.MenuItem("Exit", lambda _i, _m: self._on_exit()),
            )
            self._icon = pystray.Icon(
                "GTBookRGBControl",
                load_tray_icon_image(),
                "GT Book RGB Control",
                menu,
            )
            self._icon.run_detached()
        except Exception:
            self._icon = None

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None