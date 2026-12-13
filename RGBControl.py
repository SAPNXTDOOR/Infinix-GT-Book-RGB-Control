import colorsys
import configparser
import ctypes
import math
import os
import sys
import threading
import time
from tkinter import colorchooser

if sys.platform == "win32":
    import winreg

import customtkinter as ctk
import hid
import pystray
import serial
import serial.tools.list_ports
from PIL import Image, ImageDraw

# --- Hardware Constants ---
KBD_VID, KBD_PID = 0x340E, 0x8002
MECHA_BAUD = 115200
APP_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)
CONFIG_PATH = os.path.join(APP_DIR, "gtbook_rgb.ini")
ICON_FILENAME = "icon.ico"  # Change this to your .ico filename
MAX_CUSTOM_COLORS = 5

AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "GTBookRGBControl"

# BYD N16 Keyboard Mode Commands
KBD_MODES = {
    "Off": 0x10,
    "Static": 0x11,
    "Breathing": 0x12,
    "Rainbow Breathing": 0xFF,            # Software uniform rainbow breathing
    "Zone-wise Rainbow Breathing": 0xFE,  # Software 4-zone rainbow + breathing
    "Clock": 0x13,                        # Hardware fixed-palette animation
    "Spectrum Cycle": 0x14,               # Hardware smooth rainbow cycle
    "Flow": 0x15,                         # 4-zone smooth rainbow glide (directional)
    "Wave": 0x16,                         # 4-zone custom-color wave (directional)
    "Rainbow Wave": 0xFC,                 # Software 4-zone traveling rainbow wave
}

# BYD N16 Per-Zone Commands: (Zone 1 Left, Zone 2 Center, Zone 3 Right, Zone 4 Numpad)
KBD_ZONE_CMDS = {
    "Static": (0x60, 0x64, 0x70, 0x74),
    "Breathing": (0x61, 0x65, 0x71, 0x75),
    "Clock": (0x62, 0x66, 0x72, 0x76),
    "Spectrum Cycle": (0x63, 0x67, 0x73, 0x77),
}

# Dynamic control rules for keyboard modes
KBD_COLOR_MODES = {"Static", "Breathing", "Wave"}
KBD_DIRECTION_MODES = {
    "Rainbow Wave",
    "Flow",
    "Wave",
    "Zone-wise Rainbow Breathing",
}
KBD_SPEED_MODES = {
    "Breathing",
    "Spectrum Cycle",
    "Rainbow Breathing",
    "Zone-wise Rainbow Breathing",
    "Rainbow Wave",
    "Flow",
    "Wave",
}

DIRECTIONS = ("Left to Right", "Right to Left")
ZONE_LABELS = ("Zone 1", "Zone 2", "Zone 3", "Numpad")
BREATH_STYLES = ("Multi-Color (1–5)", "Per-Zone")

# Rear Mecha Bar Mode Commands (UART)
MECHA_MODES = {
    "Off": 0x00,
    "Static": 0x01,
    "Breathing": 0x02,
    "Rainbow Breathing": 0xFF,  # Software spectrum breathing over 0x01
    "Spectrum Cycle": 0xFE,     # Software spectrum cycle over 0x01
    "Blink": 0x06,              # Cover
    "Rainbow Blink": 0xFD,      # Software rainbow blink over 0x01 / 0x00
    "Rainbow Wave": 0x09,       # Game
}

MECHA_COLOR_MODES = {"Static", "Breathing", "Blink"}
MECHA_SPEED_MODES = {
    "Breathing",
    "Spectrum Cycle",
    "Rainbow Breathing",
    "Rainbow Blink",
}

# Migration maps for existing gtbook_rgb.ini files
KBD_MODE_MIGRATION = {
    "Always On": "Static",
    "Breath": "Breathing",
    "Rainbow": "Spectrum Cycle",
    "Rainbow Breath": "Rainbow Breathing",
    "4-Zone Rainbow Breath": "Zone-wise Rainbow Breathing",
    "4-Zone Rainbow Wave": "Rainbow Wave",
}

MECHA_MODE_MIGRATION = {
    "Always On": "Static",
    "Breath": "Breathing",
    "Rainbow": "Spectrum Cycle",
    "Rainbow Breath": "Rainbow Breathing",
    "Cover": "Blink",
    "Game": "Rainbow Wave",
}

PRESET_COLORS = [
    ("#FFFFFF", "White"),
    ("#FF0000", "Red"),
    ("#FF8C24", "Orange"),
    ("#FFFF00", "Yellow"),
    ("#00FF00", "Green"),
    ("#00E5FF", "Cyan"),
    ("#0000FF", "Blue"),
    ("#8F00FF", "Purple"),
]

ADD_COLOR_DEFAULTS = ("#FF0000", "#00E5FF", "#8F00FF", "#00FF00", "#FFFF00", "#FF8C24")
HEX_DIGITS = set("0123456789ABCDEFabcdef")


def get_autostart_command() -> str:
    """Build the Windows startup command that launches the app silently in the tray."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    python_exe = sys.executable
    if python_exe.lower().endswith("python.exe"):
        pythonw = python_exe[:-10] + "pythonw.exe"
        if os.path.isfile(pythonw):
            python_exe = pythonw
    script_path = os.path.abspath(__file__)
    return f'"{python_exe}" "{script_path}" --tray'


def is_autostart_enabled() -> bool:
    """Check whether Windows autostart is currently enabled in HKCU Run."""
    if sys.platform != "win32":
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_autostart(enabled: bool) -> bool:
    """Enable or disable Windows startup via HKCU Run registry key."""
    if sys.platform != "win32":
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            AUTOSTART_REG_PATH,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key,
                    AUTOSTART_VALUE_NAME,
                    0,
                    winreg.REG_SZ,
                    get_autostart_command(),
                )
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def enable_windows_dark_menus():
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


def get_icon_path() -> str | None:
    """Locate the custom .ico next to the script/exe or inside a PyInstaller bundle."""
    candidates = [os.path.join(APP_DIR, ICON_FILENAME)]
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, ICON_FILENAME))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def create_tray_icon_image() -> Image.Image:
    """Generate a fallback dark-themed RGB badge icon for the Windows system tray."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark rounded container
    draw.rounded_rectangle(
        (2, 2, size - 3, size - 3),
        radius=14,
        fill="#16161B",
        outline="#343440",
        width=2,
    )

    # 3-segment RGB ring inside the dark badge
    ring_box = (13, 13, size - 14, size - 14)
    draw.arc(ring_box, start=210, end=330, fill="#00E5FF", width=7)
    draw.arc(ring_box, start=330, end=90, fill="#8F00FF", width=7)
    draw.arc(ring_box, start=90, end=210, fill="#FF2A6D", width=7)

    # Center dot
    draw.ellipse((26, 26, 38, 38), fill="#E4E4EA")
    return img


def load_tray_icon_image() -> Image.Image:
    """Load the custom .ico for the tray, falling back to the generated badge."""
    icon_path = get_icon_path()
    if icon_path:
        try:
            with Image.open(icon_path) as img:
                return img.convert("RGBA")
        except Exception:
            pass
    return create_tray_icon_image()


def normalize_hex_color(raw: str) -> str | None:
    """Validate and normalize #RGB, RGB, #RRGGBB, or RRGGBB to #RRGGBB."""
    h = raw.strip().lstrip("#")
    if len(h) == 3 and all(c in HEX_DIGITS for c in h):
        h = "".join(c * 2 for c in h)
    if len(h) == 6 and all(c in HEX_DIGITS for c in h):
        return f"#{h.upper()}"
    return None


def parse_color_list(raw: str, fallback: str) -> list[str]:
    colors = []
    for item in raw.split(","):
        norm = normalize_hex_color(item)
        if norm:
            colors.append(norm)
        if len(colors) >= MAX_CUSTOM_COLORS:
            break
    return colors if colors else [fallback]


def next_suggested_color(existing: list[str]) -> str:
    used = set(existing)
    for candidate in ADD_COLOR_DEFAULTS:
        if candidate not in used:
            return candidate
    return ADD_COLOR_DEFAULTS[len(existing) % len(ADD_COLOR_DEFAULTS)]


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (255, 255, 255)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def sample_color_loop(
    colors_rgb: list[tuple[int, int, int]], pos: float
) -> tuple[float, float, float]:
    """Smoothly interpolate around a closed loop of 1-5 RGB colors."""
    n = len(colors_rgb)
    if n == 1:
        r, g, b = colors_rgb[0]
        return float(r), float(g), float(b)
    p = (pos % 1.0) * n
    i0 = int(p) % n
    i1 = (i0 + 1) % n
    t = p - int(p)
    t = t * t * (3.0 - 2.0 * t)  # Smoothstep easing
    r0, g0, b0 = colors_rgb[i0]
    r1, g1, b1 = colors_rgb[i1]
    return (
        r0 + (r1 - r0) * t,
        g0 + (g1 - g0) * t,
        b0 + (b1 - b0) * t,
    )


def contrast_text(hex_color: str) -> str:
    r, g, b = hex_to_rgb(hex_color)
    return "#111111" if (0.299 * r + 0.587 * g + 0.114 * b) > 155 else "#FFFFFF"


def selected_border(hex_color: str) -> str:
    r, g, b = hex_to_rgb(hex_color)
    return "#00B8D4" if (0.299 * r + 0.587 * g + 0.114 * b) > 210 else "#FFFFFF"


def build_kbd_packet(cmd: int, r: int, g: int, b: int, brightness_pct: int) -> bytes:
    pkt = bytearray(64)
    pkt[0] = 0x06  # Report ID
    pkt[1] = cmd
    pkt[2] = 0x04  # State flag
    pkt[7] = max(0, min(255, r))
    pkt[8] = max(0, min(255, g))
    pkt[9] = max(0, min(255, b))
    pkt[10] = max(0, min(254, int(brightness_pct * 2.55)))
    pkt[63] = sum(pkt[1:63]) & 0xFF
    return bytes(pkt)


def build_mecha_packet(
    mode_byte: int, r: int, g: int, b: int, brightness_pct: int, delay: int = 0
) -> bytes:
    pkt = bytearray(17)
    pkt[0] = 0x34
    pkt[1] = 0x0E
    pkt[2] = mode_byte
    if mode_byte != 0x00:
        if mode_byte != 0x09:  # Firmware Rainbow Wave uses preset colors only
            pkt[3] = max(0, min(255, r))
            pkt[5] = max(0, min(255, g))
            pkt[7] = max(0, min(255, b))
        if mode_byte == 0x02:  # Delay applies to hardware Breathing only
            pkt[9] = max(0, min(255, delay))
        pkt[10] = max(0, min(255, int(255 * (brightness_pct / 100.0) * 0.44)))
    pkt[16] = sum(pkt[0:16]) & 0xFF
    return bytes(pkt)


class HardwareController:
    """Thread-safe controller for BYD N16 Keyboard (HID) and Mecha Bar (UART)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.kbd_dev = None
        self.mecha_ser = None

    def connect_keyboard(self) -> tuple[bool, str]:
        with self.lock:
            self._close_kbd_unlocked()
            try:
                devices = hid.enumerate(KBD_VID, KBD_PID)
                target = next(
                    (d for d in devices if d.get("interface_number") == 1),
                    devices[0] if devices else None,
                )
                if not target:
                    return False, "Keyboard (340E:8002) not found"

                if hasattr(hid, "device"):
                    dev = hid.device()
                    dev.open_path(target["path"])
                else:
                    dev = hid.Device(path=target["path"])
                self.kbd_dev = dev
                return True, "Connected (USB HID)"
            except Exception as exc:
                return False, f"Error: {exc}"

    def connect_mecha(self, port: str) -> tuple[bool, str]:
        with self.lock:
            self._close_mecha_unlocked()
            if not port or port == "No COM ports":
                return False, "No COM port selected"
            try:
                self.mecha_ser = serial.Serial(
                    port, MECHA_BAUD, timeout=0.1, write_timeout=0.1
                )
                return True, f"Connected ({port})"
            except Exception as exc:
                return False, f"Error: {exc}"

    def write_kbd(self, packet: bytes) -> bool:
        with self.lock:
            if not self.kbd_dev:
                return False
            try:
                self.kbd_dev.write(packet)
                return True
            except Exception:
                self._close_kbd_unlocked()
                return False

    def write_kbd_zones(self, packets: list[bytes]) -> bool:
        with self.lock:
            if not self.kbd_dev:
                return False
            try:
                for idx, pkt in enumerate(packets):
                    self.kbd_dev.write(pkt)
                    if idx < len(packets) - 1:
                        time.sleep(0.002)
                return True
            except Exception:
                self._close_kbd_unlocked()
                return False

    def write_mecha(self, packet: bytes) -> bool:
        with self.lock:
            if not self.mecha_ser or not self.mecha_ser.is_open:
                return False
            try:
                self.mecha_ser.write(packet)
                return True
            except Exception:
                self._close_mecha_unlocked()
                return False

    def _close_kbd_unlocked(self):
        if self.kbd_dev:
            try:
                self.kbd_dev.close()
            except Exception:
                pass
            self.kbd_dev = None

    def _close_mecha_unlocked(self):
        if self.mecha_ser:
            try:
                self.mecha_ser.close()
            except Exception:
                pass
            self.mecha_ser = None

    def close_all(self):
        with self.lock:
            self._close_kbd_unlocked()
            self._close_mecha_unlocked()


class GTBookRGBApp(ctk.CTk):
    def __init__(self, start_in_tray: bool = False):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("GT Book RGB Control")
        self.geometry("940x740")
        self.minsize(880, 620)
        self._apply_window_icon()

        self.default_entry_border = ctk.ThemeManager.theme["CTkEntry"]["border_color"]
        self.hw = HardwareController()
        self.state_lock = threading.Lock()
        self.running = True
        self.tray_icon = None

        # Active selection indices
        self.active_zone = 0
        self.active_kbd_breath_idx = 0
        self.active_kbd_wave_idx = 0
        self.active_mecha_breath_idx = 0

        # App UI mode (False = Simple, True = Advanced) & Windows Autostart state
        self.advanced_mode = False
        self.autostart_enabled = is_autostart_enabled()

        # Default states (overridden by gtbook_rgb.ini if present)
        self.kbd_state = {
            "mode": "Rainbow Wave",
            "direction": "Left to Right",
            "breath_style": "Multi-Color (1–5)",
            "zones": ["#FF0000", "#FFFF00", "#00E5FF", "#8F00FF"],
            "breath_colors": ["#00E5FF", "#8F00FF"],
            "wave_colors": ["#00E5FF", "#8F00FF"],
            "brightness": 100,
            "speed": 5,
            "always_on": True,
            "dirty": True,
        }
        self.mecha_state = {
            "port": "",
            "mode": "Spectrum Cycle",
            "color": "#00E5FF",
            "breath_colors": ["#00E5FF", "#8F00FF"],
            "brightness": 100,
            "speed": 5,
            "dirty": True,
        }

        self._load_config()
        self._build_ui()
        self._update_kbd_visibility()
        self._update_mecha_visibility()

        self._refresh_ports(select_saved=True)
        self._connect_kbd()
        if self.mecha_state["port"]:
            self._connect_mecha()

        self.worker = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker.start()

        self._start_tray_icon()
        self.protocol("WM_DELETE_WINDOW", self._hide_to_tray)

        if start_in_tray and self.tray_icon is not None:
            self.withdraw()

    # ---------------- Window Icon & System Tray ---------------- #

    def _set_iconbitmap_safe(self, icon_path: str):
        try:
            if self.winfo_exists():
                self.iconbitmap(icon_path)
        except Exception:
            pass

    def _apply_window_icon(self):
        icon_path = get_icon_path()
        if not icon_path or sys.platform != "win32":
            return
        self._set_iconbitmap_safe(icon_path)
        # Re-apply after 250ms to override CustomTkinter's delayed default icon
        self.after(250, lambda: self._set_iconbitmap_safe(icon_path))

    def _start_tray_icon(self):
        try:
            menu = pystray.Menu(
                pystray.MenuItem("Open", self._tray_open),
                pystray.MenuItem("Exit", self._tray_exit),
            )
            self.tray_icon = pystray.Icon(
                "GTBookRGBControl",
                load_tray_icon_image(),
                "GT Book RGB Control",
                menu,
            )
            self.tray_icon.run_detached()
        except Exception:
            self.tray_icon = None

    def _tray_open(self, _icon=None, _item=None):
        self.after(0, self._show_from_tray)

    def _tray_exit(self, _icon=None, _item=None):
        self.after(0, self._exit_app)

    def _show_from_tray(self):
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()

    def _hide_to_tray(self):
        self._save_config()
        if self.tray_icon is not None:
            self.withdraw()
        else:
            self._exit_app()

    def _exit_app(self):
        if not self.running:
            return
        self.running = False
        self._save_config()
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
        self.hw.close_all()
        self.quit()
        self.destroy()

    # ---------------- UI Helpers ---------------- #

    def _set_entry_text(self, entry: ctk.CTkEntry, text: str):
        entry.configure(border_color=self.default_entry_border)
        entry.delete(0, "end")
        entry.insert(0, text)

    def _reset_entry_border(self, entry: ctk.CTkEntry):
        entry.configure(border_color=self.default_entry_border)

    def _kbd_uses_sequence(self, mode: str, breath_style: str) -> bool:
        if not self.advanced_mode:
            return False
        if mode == "Wave":
            return True
        if mode == "Breathing" and breath_style == "Multi-Color (1–5)":
            return True
        return False

    def _kbd_uses_zones(self, mode: str, breath_style: str) -> bool:
        if not self.advanced_mode:
            return False
        if mode == "Static":
            return True
        if mode == "Breathing" and breath_style == "Per-Zone":
            return True
        return False

    def _mecha_uses_sequence(self, mode: str) -> bool:
        return self.advanced_mode and mode == "Breathing"

    # ---------------- UI Construction ---------------- #

    def _build_ui(self):
        self.grid_columnconfigure((0, 1), weight=1, uniform="panel")
        self.grid_rowconfigure(1, weight=1)

        # Header with Autostart Toggle and Simple / Advanced Mode Toggle
        header_bar = ctk.CTkFrame(self, fg_color="transparent")
        header_bar.grid(
            row=0, column=0, columnspan=2, padx=18, pady=(14, 6), sticky="ew"
        )
        header_bar.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header_bar,
            text="Infinix GT Book Lighting Control",
            font=ctk.CTkFont(size=20, weight="bold"),
        ).grid(row=0, column=0, sticky="w")

        self.autostart_var = ctk.BooleanVar(value=self.autostart_enabled)
        ctk.CTkSwitch(
            header_bar,
            text="Autostart",
            variable=self.autostart_var,
            command=self._on_autostart_toggle,
        ).grid(row=0, column=1, padx=(0, 16), sticky="e")

        self.ui_mode_var = ctk.StringVar(
            value="Advanced" if self.advanced_mode else "Simple"
        )
        ctk.CTkSegmentedButton(
            header_bar,
            values=["Simple", "Advanced"],
            variable=self.ui_mode_var,
            command=self._on_ui_mode_change,
            width=180,
        ).grid(row=0, column=2, sticky="e")

        self._build_keyboard_panel()
        self._build_mecha_panel()

    def _build_keyboard_panel(self):
        frame = ctk.CTkFrame(self, corner_radius=12)
        frame.grid(row=1, column=0, padx=(18, 9), pady=(6, 18), sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)

        # Row 0: Title + Reconnect
        top = ctk.CTkFrame(frame, fg_color="transparent")
        top.grid(row=0, column=0, padx=16, pady=(14, 4), sticky="ew")
        top.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top, text="Keyboard", font=ctk.CTkFont(size=16, weight="bold")
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            top, text="Reconnect", width=88, height=28, command=self._connect_kbd
        ).grid(row=0, column=1, sticky="e")

        # Row 1: Status
        self.kbd_status_lbl = ctk.CTkLabel(
            frame, text="Disconnected", text_color="#FF6B6B", font=ctk.CTkFont(size=12)
        )
        self.kbd_status_lbl.grid(row=1, column=0, padx=16, pady=(0, 8), sticky="w")

        # Row 2-3: Mode Selector
        ctk.CTkLabel(frame, text="Mode", anchor="w").grid(
            row=2, column=0, padx=16, sticky="w"
        )
        self.kbd_mode_var = ctk.StringVar(value=self.kbd_state["mode"])
        ctk.CTkOptionMenu(
            frame,
            values=list(KBD_MODES.keys()),
            variable=self.kbd_mode_var,
            command=self._on_kbd_change,
        ).grid(row=3, column=0, padx=16, pady=(4, 12), sticky="ew")

        # Row 4: Dynamic Direction Selector
        self.kbd_dir_section = ctk.CTkFrame(frame, fg_color="transparent")
        self.kbd_dir_section.grid(row=4, column=0, padx=16, pady=(0, 12), sticky="ew")
        self.kbd_dir_section.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(self.kbd_dir_section, text="Direction", anchor="w").grid(
            row=0, column=0, sticky="w"
        )
        self.kbd_dir_var = ctk.StringVar(value=self.kbd_state["direction"])
        ctk.CTkSegmentedButton(
            self.kbd_dir_section,
            values=list(DIRECTIONS),
            variable=self.kbd_dir_var,
            command=self._on_kbd_change,
        ).grid(row=1, column=0, pady=(4, 0), sticky="ew")

        # Row 5: Dynamic Color Picker Container
        self.kbd_color_section = ctk.CTkFrame(frame, fg_color="transparent")
        self.kbd_color_section.grid(row=5, column=0, padx=16, pady=(0, 12), sticky="ew")
        self.kbd_color_section.grid_columnconfigure(0, weight=1)

        # Sub-row 0: Breathing Style Toggle (Advanced Breathing only)
        self.kbd_breath_style_subframe = ctk.CTkFrame(
            self.kbd_color_section, fg_color="transparent"
        )
        self.kbd_breath_style_subframe.grid(row=0, column=0, pady=(0, 8), sticky="ew")
        self.kbd_breath_style_subframe.grid_columnconfigure(0, weight=1)

        self.kbd_breath_style_var = ctk.StringVar(
            value=self.kbd_state["breath_style"]
        )
        ctk.CTkSegmentedButton(
            self.kbd_breath_style_subframe,
            values=list(BREATH_STYLES),
            variable=self.kbd_breath_style_var,
            command=self._on_kbd_change,
        ).grid(row=0, column=0, sticky="ew")

        # Sub-row 1: 4-Zone Strip (Advanced Static / Per-Zone Breathing)
        self.kbd_zone_subframe = ctk.CTkFrame(
            self.kbd_color_section, fg_color="transparent"
        )
        self.kbd_zone_subframe.grid(row=1, column=0, pady=(0, 8), sticky="ew")
        self.kbd_zone_subframe.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self.kbd_zone_subframe,
            text="Keyboard Zones (click a zone to edit its color)",
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        zone_strip = ctk.CTkFrame(self.kbd_zone_subframe, fg_color="transparent")
        zone_strip.grid(row=1, column=0, pady=(4, 0), sticky="ew")
        self.zone_buttons: list[ctk.CTkButton] = []
        for idx, label in enumerate(ZONE_LABELS):
            zone_strip.grid_columnconfigure(idx, weight=1, uniform="zone")
            btn = ctk.CTkButton(
                zone_strip,
                text=label,
                height=36,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda i=idx: self._select_zone(i),
            )
            btn.grid(row=0, column=idx, padx=3, sticky="ew")
            self.zone_buttons.append(btn)

        # Sub-row 2: Multi-Color Sequence Strip (Advanced Breathing / Wave, 1-5 colors)
        self.kbd_seq_subframe = ctk.CTkFrame(
            self.kbd_color_section, fg_color="transparent"
        )
        self.kbd_seq_subframe.grid(row=2, column=0, pady=(0, 8), sticky="ew")
        self.kbd_seq_subframe.grid_columnconfigure(0, weight=1)

        seq_header = ctk.CTkFrame(self.kbd_seq_subframe, fg_color="transparent")
        seq_header.grid(row=0, column=0, sticky="ew")
        seq_header.grid_columnconfigure(0, weight=1)

        self.kbd_seq_lbl = ctk.CTkLabel(
            seq_header, text="Custom Colors (1–5)", anchor="w"
        )
        self.kbd_seq_lbl.grid(row=0, column=0, sticky="w")

        self.kbd_seq_add_btn = ctk.CTkButton(
            seq_header,
            text="+",
            width=30,
            height=24,
            command=self._add_kbd_seq_color,
        )
        self.kbd_seq_add_btn.grid(row=0, column=1, padx=(4, 4))

        self.kbd_seq_rem_btn = ctk.CTkButton(
            seq_header,
            text="−",
            width=30,
            height=24,
            fg_color="#3A3A3A",
            hover_color="#4D4D4D",
            command=self._remove_kbd_seq_color,
        )
        self.kbd_seq_rem_btn.grid(row=0, column=2)

        kbd_slots_row = ctk.CTkFrame(self.kbd_seq_subframe, fg_color="transparent")
        kbd_slots_row.grid(row=1, column=0, pady=(6, 0), sticky="ew")
        self.kbd_seq_buttons: list[ctk.CTkButton] = []
        for idx in range(MAX_CUSTOM_COLORS):
            kbd_slots_row.grid_columnconfigure(idx, weight=1)
            btn = ctk.CTkButton(
                kbd_slots_row,
                text=str(idx + 1),
                height=34,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda i=idx: self._select_kbd_seq_slot(i),
            )
            btn.grid(row=0, column=idx, padx=3, sticky="ew")
            self.kbd_seq_buttons.append(btn)

        # Sub-row 3: Color Preview + Pick Color + Apply to All
        color_row = ctk.CTkFrame(self.kbd_color_section, fg_color="transparent")
        color_row.grid(row=3, column=0, pady=(0, 6), sticky="ew")
        color_row.grid_columnconfigure(1, weight=1)

        self.kbd_color_preview = ctk.CTkButton(
            color_row,
            text="",
            width=40,
            height=32,
            border_width=2,
            border_color="#666666",
            command=self._pick_kbd_color,
        )
        self.kbd_color_preview.grid(row=0, column=0, padx=(0, 8))

        self.kbd_color_btn = ctk.CTkButton(
            color_row, text="Pick Color", command=self._pick_kbd_color
        )
        self.kbd_color_btn.grid(row=0, column=1, sticky="ew")

        self.kbd_apply_all_btn = ctk.CTkButton(
            color_row,
            text="Apply to All",
            width=100,
            fg_color="#3A3A3A",
            hover_color="#4D4D4D",
            command=self._apply_active_color_to_all,
        )
        self.kbd_apply_all_btn.grid(row=0, column=2, padx=(8, 0), sticky="e")

        # Sub-row 4: HEX Code Input (Advanced Mode only)
        self.kbd_hex_row = ctk.CTkFrame(self.kbd_color_section, fg_color="transparent")
        self.kbd_hex_row.grid(row=4, column=0, pady=(0, 6), sticky="ew")
        self.kbd_hex_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(self.kbd_hex_row, text="HEX", width=36, anchor="w").grid(
            row=0, column=0, padx=(0, 6)
        )
        self.kbd_hex_entry = ctk.CTkEntry(
            self.kbd_hex_row, placeholder_text="#RRGGBB", height=30
        )
        self.kbd_hex_entry.grid(row=0, column=1, padx=(0, 8), sticky="ew")
        self.kbd_hex_entry.bind("<Return>", self._apply_kbd_hex)
        self.kbd_hex_entry.bind(
            "<KeyRelease>", lambda _: self._reset_entry_border(self.kbd_hex_entry)
        )
        ctk.CTkButton(
            self.kbd_hex_row,
            text="Apply",
            width=76,
            height=30,
            fg_color="#3A3A3A",
            hover_color="#4D4D4D",
            command=self._apply_kbd_hex,
        ).grid(row=0, column=2, sticky="e")

        # Sub-row 5: Preset Swatches
        swatches = ctk.CTkFrame(self.kbd_color_section, fg_color="transparent")
        swatches.grid(row=5, column=0, pady=(2, 0), sticky="ew")
        for idx, (hex_val, _) in enumerate(PRESET_COLORS):
            swatches.grid_columnconfigure(idx, weight=1)
            ctk.CTkButton(
                swatches,
                text="",
                width=28,
                height=24,
                corner_radius=6,
                fg_color=hex_val,
                hover_color=hex_val,
                command=lambda c=hex_val: self._set_kbd_color(c),
            ).grid(row=0, column=idx, padx=2)

        # Row 6: Dynamic Brightness Container
        self.kbd_bright_section = ctk.CTkFrame(frame, fg_color="transparent")
        self.kbd_bright_section.grid(row=6, column=0, padx=16, pady=(0, 12), sticky="ew")
        self.kbd_bright_section.grid_columnconfigure(0, weight=1)

        self.kbd_bright_lbl = ctk.CTkLabel(
            self.kbd_bright_section,
            text=f"Brightness: {self.kbd_state['brightness']}%",
            anchor="w",
        )
        self.kbd_bright_lbl.grid(row=0, column=0, sticky="w")
        self.kbd_bright_slider = ctk.CTkSlider(
            self.kbd_bright_section,
            from_=0,
            to=100,
            number_of_steps=100,
            command=self._on_kbd_bright,
        )
        self.kbd_bright_slider.set(self.kbd_state["brightness"])
        self.kbd_bright_slider.bind("<ButtonRelease-1>", lambda _: self._save_config())
        self.kbd_bright_slider.grid(row=1, column=0, pady=(4, 0), sticky="ew")

        # Row 7: Dynamic Speed Container
        self.kbd_speed_section = ctk.CTkFrame(frame, fg_color="transparent")
        self.kbd_speed_section.grid(row=7, column=0, padx=16, pady=(0, 14), sticky="ew")
        self.kbd_speed_section.grid_columnconfigure(0, weight=1)

        self.kbd_speed_lbl = ctk.CTkLabel(
            self.kbd_speed_section,
            text=f"Speed: {self.kbd_state['speed']}",
            anchor="w",
        )
        self.kbd_speed_lbl.grid(row=0, column=0, sticky="w")
        self.kbd_speed_slider = ctk.CTkSlider(
            self.kbd_speed_section,
            from_=1,
            to=10,
            number_of_steps=9,
            command=self._on_kbd_speed,
        )
        self.kbd_speed_slider.set(self.kbd_state["speed"])
        self.kbd_speed_slider.bind("<ButtonRelease-1>", lambda _: self._save_config())
        self.kbd_speed_slider.grid(row=1, column=0, pady=(4, 0), sticky="ew")

        # Row 8: Keep Keyboard Always On Switch
        self.kbd_keep_section = ctk.CTkFrame(frame, fg_color="#232323", corner_radius=8)
        self.kbd_keep_section.grid(row=8, column=0, padx=16, pady=(2, 16), sticky="ew")
        self.kbd_keep_section.grid_columnconfigure(0, weight=1)

        self.kbd_always_on_var = ctk.BooleanVar(value=self.kbd_state["always_on"])
        ctk.CTkSwitch(
            self.kbd_keep_section,
            text="Always On",
            variable=self.kbd_always_on_var,
            command=self._on_kbd_change,
            font=ctk.CTkFont(weight="bold"),
        ).grid(row=0, column=0, padx=12, pady=12, sticky="w")

    def _build_mecha_panel(self):
        frame = ctk.CTkFrame(self, corner_radius=12)
        frame.grid(row=1, column=1, padx=(9, 18), pady=(6, 18), sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)

        # Row 0: Title + COM Port Row
        top = ctk.CTkFrame(frame, fg_color="transparent")
        top.grid(row=0, column=0, padx=16, pady=(14, 4), sticky="ew")
        top.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top, text="Mecha Bar", font=ctk.CTkFont(size=16, weight="bold")
        ).grid(row=0, column=0, sticky="w")

        port_bar = ctk.CTkFrame(top, fg_color="transparent")
        port_bar.grid(row=0, column=1, sticky="e")

        self.mecha_port_var = ctk.StringVar(
            value=self.mecha_state["port"] or "No COM ports"
        )
        self.mecha_port_menu = ctk.CTkOptionMenu(
            port_bar,
            width=96,
            height=28,
            values=["No COM ports"],
            variable=self.mecha_port_var,
            command=lambda _: self._connect_mecha(),
        )
        self.mecha_port_menu.grid(row=0, column=0, padx=(0, 6))

        ctk.CTkButton(
            port_bar,
            text="↻",
            width=30,
            height=28,
            command=lambda: self._refresh_ports(select_saved=False),
        ).grid(row=0, column=1)

        # Row 1: Status
        self.mecha_status_lbl = ctk.CTkLabel(
            frame, text="Disconnected", text_color="#FF6B6B", font=ctk.CTkFont(size=12)
        )
        self.mecha_status_lbl.grid(row=1, column=0, padx=16, pady=(0, 8), sticky="w")

        # Row 2-3: Mode Selector
        ctk.CTkLabel(frame, text="Mode", anchor="w").grid(
            row=2, column=0, padx=16, sticky="w"
        )
        self.mecha_mode_var = ctk.StringVar(value=self.mecha_state["mode"])
        ctk.CTkOptionMenu(
            frame,
            values=list(MECHA_MODES.keys()),
            variable=self.mecha_mode_var,
            command=self._on_mecha_change,
        ).grid(row=3, column=0, padx=16, pady=(4, 12), sticky="ew")

        # Row 4: Dynamic Color Picker Container
        self.mecha_color_section = ctk.CTkFrame(frame, fg_color="transparent")
        self.mecha_color_section.grid(
            row=4, column=0, padx=16, pady=(0, 12), sticky="ew"
        )
        self.mecha_color_section.grid_columnconfigure(0, weight=1)

        # Sub-row 0: Multi-Color Sequence Strip (Advanced Breathing only)
        self.mecha_seq_subframe = ctk.CTkFrame(
            self.mecha_color_section, fg_color="transparent"
        )
        self.mecha_seq_subframe.grid(row=0, column=0, pady=(0, 8), sticky="ew")
        self.mecha_seq_subframe.grid_columnconfigure(0, weight=1)

        m_seq_header = ctk.CTkFrame(self.mecha_seq_subframe, fg_color="transparent")
        m_seq_header.grid(row=0, column=0, sticky="ew")
        m_seq_header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            m_seq_header, text="Breathing Colors (1–5)", anchor="w"
        ).grid(row=0, column=0, sticky="w")

        self.mecha_seq_add_btn = ctk.CTkButton(
            m_seq_header,
            text="+",
            width=30,
            height=24,
            command=self._add_mecha_seq_color,
        )
        self.mecha_seq_add_btn.grid(row=0, column=1, padx=(4, 4))

        self.mecha_seq_rem_btn = ctk.CTkButton(
            m_seq_header,
            text="−",
            width=30,
            height=24,
            fg_color="#3A3A3A",
            hover_color="#4D4D4D",
            command=self._remove_mecha_seq_color,
        )
        self.mecha_seq_rem_btn.grid(row=0, column=2)

        mecha_slots_row = ctk.CTkFrame(self.mecha_seq_subframe, fg_color="transparent")
        mecha_slots_row.grid(row=1, column=0, pady=(6, 0), sticky="ew")
        self.mecha_seq_buttons: list[ctk.CTkButton] = []
        for idx in range(MAX_CUSTOM_COLORS):
            mecha_slots_row.grid_columnconfigure(idx, weight=1)
            btn = ctk.CTkButton(
                mecha_slots_row,
                text=str(idx + 1),
                height=34,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda i=idx: self._select_mecha_seq_slot(i),
            )
            btn.grid(row=0, column=idx, padx=3, sticky="ew")
            self.mecha_seq_buttons.append(btn)

        # Sub-row 1: Simple Label (shown when not in Multi-Color Breathing)
        self.mecha_bar_color_lbl = ctk.CTkLabel(
            self.mecha_color_section, text="Bar Color", anchor="w"
        )
        self.mecha_bar_color_lbl.grid(row=1, column=0, pady=(0, 4), sticky="w")

        # Sub-row 2: Color Preview + Pick Color
        color_row = ctk.CTkFrame(self.mecha_color_section, fg_color="transparent")
        color_row.grid(row=2, column=0, pady=(0, 6), sticky="ew")
        color_row.grid_columnconfigure(1, weight=1)

        self.mecha_color_preview = ctk.CTkButton(
            color_row,
            text="",
            width=42,
            height=32,
            border_width=2,
            border_color="#666666",
            command=self._pick_mecha_color,
        )
        self.mecha_color_preview.grid(row=0, column=0, padx=(0, 10))

        self.mecha_color_btn = ctk.CTkButton(
            color_row, text="Pick Color", command=self._pick_mecha_color
        )
        self.mecha_color_btn.grid(row=0, column=1, sticky="ew")

        # Sub-row 3: HEX Code Input (Advanced Mode only)
        self.mecha_hex_row = ctk.CTkFrame(
            self.mecha_color_section, fg_color="transparent"
        )
        self.mecha_hex_row.grid(row=3, column=0, pady=(0, 6), sticky="ew")
        self.mecha_hex_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(self.mecha_hex_row, text="HEX", width=36, anchor="w").grid(
            row=0, column=0, padx=(0, 6)
        )
        self.mecha_hex_entry = ctk.CTkEntry(
            self.mecha_hex_row, placeholder_text="#RRGGBB", height=30
        )
        self.mecha_hex_entry.grid(row=0, column=1, padx=(0, 8), sticky="ew")
        self.mecha_hex_entry.bind("<Return>", self._apply_mecha_hex)
        self.mecha_hex_entry.bind(
            "<KeyRelease>", lambda _: self._reset_entry_border(self.mecha_hex_entry)
        )
        ctk.CTkButton(
            self.mecha_hex_row,
            text="Apply",
            width=76,
            height=30,
            fg_color="#3A3A3A",
            hover_color="#4D4D4D",
            command=self._apply_mecha_hex,
        ).grid(row=0, column=2, sticky="e")

        # Sub-row 4: Preset Swatches
        swatches = ctk.CTkFrame(self.mecha_color_section, fg_color="transparent")
        swatches.grid(row=4, column=0, pady=(2, 0), sticky="ew")
        for idx, (hex_val, _) in enumerate(PRESET_COLORS):
            swatches.grid_columnconfigure(idx, weight=1)
            ctk.CTkButton(
                swatches,
                text="",
                width=28,
                height=24,
                corner_radius=6,
                fg_color=hex_val,
                hover_color=hex_val,
                command=lambda c=hex_val: self._set_mecha_color(c),
            ).grid(row=0, column=idx, padx=2)

        # Row 5: Dynamic Brightness Container
        self.mecha_bright_section = ctk.CTkFrame(frame, fg_color="transparent")
        self.mecha_bright_section.grid(
            row=5, column=0, padx=16, pady=(0, 12), sticky="ew"
        )
        self.mecha_bright_section.grid_columnconfigure(0, weight=1)

        self.mecha_bright_lbl = ctk.CTkLabel(
            self.mecha_bright_section,
            text=f"Brightness: {self.mecha_state['brightness']}%",
            anchor="w",
        )
        self.mecha_bright_lbl.grid(row=0, column=0, sticky="w")
        self.mecha_bright_slider = ctk.CTkSlider(
            self.mecha_bright_section,
            from_=0,
            to=100,
            number_of_steps=100,
            command=self._on_mecha_bright,
        )
        self.mecha_bright_slider.set(self.mecha_state["brightness"])
        self.mecha_bright_slider.bind("<ButtonRelease-1>", lambda _: self._save_config())
        self.mecha_bright_slider.grid(row=1, column=0, pady=(4, 0), sticky="ew")

        # Row 6: Dynamic Speed Container
        self.mecha_speed_section = ctk.CTkFrame(frame, fg_color="transparent")
        self.mecha_speed_section.grid(
            row=6, column=0, padx=16, pady=(0, 16), sticky="ew"
        )
        self.mecha_speed_section.grid_columnconfigure(0, weight=1)

        self.mecha_speed_lbl = ctk.CTkLabel(
            self.mecha_speed_section,
            text=f"Speed: {self.mecha_state['speed']}",
            anchor="w",
        )
        self.mecha_speed_lbl.grid(row=0, column=0, sticky="w")
        self.mecha_speed_slider = ctk.CTkSlider(
            self.mecha_speed_section,
            from_=1,
            to=10,
            number_of_steps=9,
            command=self._on_mecha_speed,
        )
        self.mecha_speed_slider.set(self.mecha_state["speed"])
        self.mecha_speed_slider.bind("<ButtonRelease-1>", lambda _: self._save_config())
        self.mecha_speed_slider.grid(row=1, column=0, pady=(4, 0), sticky="ew")

    # ---------------- Dynamic Section Visibility ---------------- #

    def _update_kbd_visibility(self):
        mode = self.kbd_mode_var.get()
        breath_style = self.kbd_breath_style_var.get()
        adv = self.advanced_mode

        if mode in KBD_DIRECTION_MODES:
            self.kbd_dir_section.grid()
        else:
            self.kbd_dir_section.grid_remove()

        if mode in KBD_COLOR_MODES:
            self.kbd_color_section.grid()

            if adv and mode == "Breathing":
                self.kbd_breath_style_subframe.grid()
            else:
                self.kbd_breath_style_subframe.grid_remove()

            if self._kbd_uses_zones(mode, breath_style):
                self.kbd_zone_subframe.grid()
                self.kbd_apply_all_btn.grid()
            else:
                self.kbd_zone_subframe.grid_remove()
                self.kbd_apply_all_btn.grid_remove()

            if self._kbd_uses_sequence(mode, breath_style):
                self.kbd_seq_lbl.configure(
                    text="Wave Colors (1–5)"
                    if mode == "Wave"
                    else "Breathing Colors (1–5)"
                )
                self.kbd_seq_subframe.grid()
            else:
                self.kbd_seq_subframe.grid_remove()

            if adv:
                self.kbd_hex_row.grid()
            else:
                self.kbd_hex_row.grid_remove()

            self._refresh_kbd_color_ui()
        else:
            self.kbd_color_section.grid_remove()

        if mode == "Off":
            self.kbd_bright_section.grid_remove()
            self.kbd_keep_section.grid_remove()
        else:
            self.kbd_bright_section.grid()
            self.kbd_keep_section.grid()

        if mode in KBD_SPEED_MODES:
            self.kbd_speed_section.grid()
        else:
            self.kbd_speed_section.grid_remove()

    def _update_mecha_visibility(self):
        mode = self.mecha_mode_var.get()
        adv = self.advanced_mode

        if mode in MECHA_COLOR_MODES:
            self.mecha_color_section.grid()

            if self._mecha_uses_sequence(mode):
                self.mecha_seq_subframe.grid()
                self.mecha_bar_color_lbl.grid_remove()
            else:
                self.mecha_seq_subframe.grid_remove()
                self.mecha_bar_color_lbl.grid()

            if adv:
                self.mecha_hex_row.grid()
            else:
                self.mecha_hex_row.grid_remove()

            self._refresh_mecha_color_ui()
        else:
            self.mecha_color_section.grid_remove()

        if mode == "Off":
            self.mecha_bright_section.grid_remove()
        else:
            self.mecha_bright_section.grid()

        if mode in MECHA_SPEED_MODES:
            self.mecha_speed_section.grid()
        else:
            self.mecha_speed_section.grid_remove()

    # ---------------- Color UI Sync Helpers ---------------- #

    def _get_active_kbd_color(self) -> tuple[str, str]:
        with self.state_lock:
            mode = self.kbd_state["mode"]
            breath_style = self.kbd_state["breath_style"]
            zones = list(self.kbd_state["zones"])
            breath_colors = list(self.kbd_state["breath_colors"])
            wave_colors = list(self.kbd_state["wave_colors"])

        if self._kbd_uses_zones(mode, breath_style):
            active_hex = zones[self.active_zone]
            return active_hex, f"Pick {ZONE_LABELS[self.active_zone]} Color ({active_hex})"
        if self._kbd_uses_sequence(mode, breath_style):
            if mode == "Wave":
                idx = min(self.active_kbd_wave_idx, len(wave_colors) - 1)
                active_hex = wave_colors[idx]
            else:
                idx = min(self.active_kbd_breath_idx, len(breath_colors) - 1)
                active_hex = breath_colors[idx]
            return active_hex, f"Pick Color {idx + 1} ({active_hex})"

        if mode == "Wave":
            active_hex = wave_colors[0]
        elif mode == "Breathing":
            active_hex = breath_colors[0]
        else:
            active_hex = zones[0]
        return active_hex, f"Pick Color  ({active_hex})"

    def _refresh_kbd_color_ui(self):
        with self.state_lock:
            mode = self.kbd_state["mode"]
            zones = list(self.kbd_state["zones"])
            seq = list(
                self.kbd_state["wave_colors"]
                if mode == "Wave"
                else self.kbd_state["breath_colors"]
            )

        for idx, btn in enumerate(self.zone_buttons):
            color = zones[idx]
            is_sel = idx == self.active_zone
            btn.configure(
                fg_color=color,
                hover_color=color,
                text_color=contrast_text(color),
                border_width=3 if is_sel else 1,
                border_color=selected_border(color) if is_sel else "#444444",
            )

        active_idx = (
            self.active_kbd_wave_idx if mode == "Wave" else self.active_kbd_breath_idx
        )
        active_idx = max(0, min(active_idx, len(seq) - 1))
        if mode == "Wave":
            self.active_kbd_wave_idx = active_idx
        else:
            self.active_kbd_breath_idx = active_idx

        for idx, btn in enumerate(self.kbd_seq_buttons):
            if idx < len(seq):
                color = seq[idx]
                is_sel = idx == active_idx
                btn.grid()
                btn.configure(
                    fg_color=color,
                    hover_color=color,
                    text_color=contrast_text(color),
                    border_width=3 if is_sel else 1,
                    border_color=selected_border(color) if is_sel else "#444444",
                )
            else:
                btn.grid_remove()

        self.kbd_seq_add_btn.configure(
            state="normal" if len(seq) < MAX_CUSTOM_COLORS else "disabled"
        )
        self.kbd_seq_rem_btn.configure(state="normal" if len(seq) > 1 else "disabled")

        active_hex, label = self._get_active_kbd_color()
        self.kbd_color_preview.configure(fg_color=active_hex, hover_color=active_hex)
        self.kbd_color_btn.configure(text=label)
        self._set_entry_text(self.kbd_hex_entry, active_hex)

    def _refresh_mecha_color_ui(self):
        with self.state_lock:
            mode = self.mecha_state["mode"]
            static_color = self.mecha_state["color"]
            seq = list(self.mecha_state["breath_colors"])

        self.active_mecha_breath_idx = max(
            0, min(self.active_mecha_breath_idx, len(seq) - 1)
        )

        for idx, btn in enumerate(self.mecha_seq_buttons):
            if idx < len(seq):
                color = seq[idx]
                is_sel = idx == self.active_mecha_breath_idx
                btn.grid()
                btn.configure(
                    fg_color=color,
                    hover_color=color,
                    text_color=contrast_text(color),
                    border_width=3 if is_sel else 1,
                    border_color=selected_border(color) if is_sel else "#444444",
                )
            else:
                btn.grid_remove()

        self.mecha_seq_add_btn.configure(
            state="normal" if len(seq) < MAX_CUSTOM_COLORS else "disabled"
        )
        self.mecha_seq_rem_btn.configure(state="normal" if len(seq) > 1 else "disabled")

        if self._mecha_uses_sequence(mode):
            active_hex = seq[self.active_mecha_breath_idx]
            label = f"Pick Color {self.active_mecha_breath_idx + 1} ({active_hex})"
        elif mode == "Breathing":
            active_hex = seq[0]
            label = f"Pick Color  ({active_hex})"
        else:
            active_hex = static_color
            label = f"Pick Color  ({active_hex})"

        self.mecha_color_preview.configure(fg_color=active_hex, hover_color=active_hex)
        self.mecha_color_btn.configure(text=label)
        self._set_entry_text(self.mecha_hex_entry, active_hex)

    # ---------------- Event Handlers ---------------- #

    def _on_autostart_toggle(self):
        desired = self.autostart_var.get()
        if set_autostart(desired):
            self.autostart_enabled = desired
        else:
            self.autostart_var.set(self.autostart_enabled)

    def _on_ui_mode_change(self, value: str):
        self.advanced_mode = value == "Advanced"
        with self.state_lock:
            self.kbd_state["dirty"] = True
            self.mecha_state["dirty"] = True
        self._update_kbd_visibility()
        self._update_mecha_visibility()
        self._save_config()

    def _connect_kbd(self):
        ok, msg = self.hw.connect_keyboard()
        self.kbd_status_lbl.configure(
            text=msg, text_color="#4ADE80" if ok else "#FF6B6B"
        )
        with self.state_lock:
            self.kbd_state["dirty"] = True

    def _refresh_ports(self, select_saved: bool = False):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        if not ports:
            self.mecha_port_menu.configure(values=["No COM ports"])
            self.mecha_port_var.set("No COM ports")
            self.mecha_status_lbl.configure(
                text="No COM ports detected", text_color="#FF6B6B"
            )
            return

        self.mecha_port_menu.configure(values=ports)
        saved = self.mecha_state["port"]
        if select_saved and saved in ports:
            self.mecha_port_var.set(saved)
        elif self.mecha_port_var.get() not in ports:
            self.mecha_port_var.set(ports[0])
            self.mecha_state["port"] = ports[0]
        self._connect_mecha()

    def _connect_mecha(self):
        port = self.mecha_port_var.get()
        ok, msg = self.hw.connect_mecha(port)
        self.mecha_status_lbl.configure(
            text=msg, text_color="#4ADE80" if ok else "#FF6B6B"
        )
        with self.state_lock:
            self.mecha_state["port"] = port if ok else self.mecha_state["port"]
            self.mecha_state["dirty"] = True
        self._save_config()

    def _select_zone(self, index: int):
        self.active_zone = index
        self._refresh_kbd_color_ui()

    def _select_kbd_seq_slot(self, index: int):
        if self.kbd_mode_var.get() == "Wave":
            self.active_kbd_wave_idx = index
        else:
            self.active_kbd_breath_idx = index
        self._refresh_kbd_color_ui()

    def _add_kbd_seq_color(self):
        with self.state_lock:
            key = "wave_colors" if self.kbd_state["mode"] == "Wave" else "breath_colors"
            seq = self.kbd_state[key]
            if len(seq) < MAX_CUSTOM_COLORS:
                seq.append(next_suggested_color(seq))
                new_idx = len(seq) - 1
                self.kbd_state["dirty"] = True
            else:
                new_idx = len(seq) - 1
        if self.kbd_mode_var.get() == "Wave":
            self.active_kbd_wave_idx = new_idx
        else:
            self.active_kbd_breath_idx = new_idx
        self._refresh_kbd_color_ui()
        self._save_config()

    def _remove_kbd_seq_color(self):
        with self.state_lock:
            is_wave = self.kbd_state["mode"] == "Wave"
            key = "wave_colors" if is_wave else "breath_colors"
            seq = self.kbd_state[key]
            if len(seq) > 1:
                idx = self.active_kbd_wave_idx if is_wave else self.active_kbd_breath_idx
                idx = max(0, min(idx, len(seq) - 1))
                seq.pop(idx)
                new_idx = max(0, min(idx, len(seq) - 1))
                self.kbd_state["dirty"] = True
            else:
                new_idx = 0
        if is_wave:
            self.active_kbd_wave_idx = new_idx
        else:
            self.active_kbd_breath_idx = new_idx
        self._refresh_kbd_color_ui()
        self._save_config()

    def _pick_kbd_color(self):
        current, _ = self._get_active_kbd_color()
        _, hex_val = colorchooser.askcolor(color=current, title="Pick Keyboard Color")
        if hex_val:
            self._set_kbd_color(hex_val.upper())

    def _apply_kbd_hex(self, _event=None):
        normalized = normalize_hex_color(self.kbd_hex_entry.get())
        if not normalized:
            self.kbd_hex_entry.configure(border_color="#FF5252")
            return
        self._set_kbd_color(normalized)

    def _set_kbd_color(self, hex_val: str):
        with self.state_lock:
            mode = self.kbd_state["mode"]
            breath_style = self.kbd_state["breath_style"]
            if self._kbd_uses_zones(mode, breath_style):
                self.kbd_state["zones"][self.active_zone] = hex_val
            elif self._kbd_uses_sequence(mode, breath_style):
                if mode == "Wave":
                    idx = min(
                        self.active_kbd_wave_idx,
                        len(self.kbd_state["wave_colors"]) - 1,
                    )
                    self.kbd_state["wave_colors"][idx] = hex_val
                else:
                    idx = min(
                        self.active_kbd_breath_idx,
                        len(self.kbd_state["breath_colors"]) - 1,
                    )
                    self.kbd_state["breath_colors"][idx] = hex_val
            else:
                if mode == "Wave":
                    self.kbd_state["wave_colors"][0] = hex_val
                elif mode == "Breathing":
                    self.kbd_state["breath_colors"][0] = hex_val
                else:
                    self.kbd_state["zones"] = [hex_val] * 4
            self.kbd_state["dirty"] = True

        self._refresh_kbd_color_ui()
        self._save_config()

    def _apply_active_color_to_all(self):
        with self.state_lock:
            color = self.kbd_state["zones"][self.active_zone]
            self.kbd_state["zones"] = [color] * 4
            self.kbd_state["dirty"] = True
        self._refresh_kbd_color_ui()
        self._save_config()

    def _on_kbd_bright(self, value: float):
        val = int(round(value))
        self.kbd_bright_lbl.configure(text=f"Brightness: {val}%")
        with self.state_lock:
            self.kbd_state["brightness"] = val
            self.kbd_state["dirty"] = True

    def _on_kbd_speed(self, value: float):
        val = int(round(value))
        self.kbd_speed_lbl.configure(text=f"Speed: {val}")
        with self.state_lock:
            self.kbd_state["speed"] = val
            self.kbd_state["dirty"] = True

    def _on_kbd_change(self, *_):
        with self.state_lock:
            self.kbd_state["mode"] = self.kbd_mode_var.get()
            self.kbd_state["direction"] = self.kbd_dir_var.get()
            self.kbd_state["breath_style"] = self.kbd_breath_style_var.get()
            self.kbd_state["always_on"] = self.kbd_always_on_var.get()
            self.kbd_state["dirty"] = True
        self._update_kbd_visibility()
        self._save_config()

    def _select_mecha_seq_slot(self, index: int):
        self.active_mecha_breath_idx = index
        self._refresh_mecha_color_ui()

    def _add_mecha_seq_color(self):
        with self.state_lock:
            seq = self.mecha_state["breath_colors"]
            if len(seq) < MAX_CUSTOM_COLORS:
                seq.append(next_suggested_color(seq))
                self.active_mecha_breath_idx = len(seq) - 1
                self.mecha_state["dirty"] = True
        self._refresh_mecha_color_ui()
        self._save_config()

    def _remove_mecha_seq_color(self):
        with self.state_lock:
            seq = self.mecha_state["breath_colors"]
            if len(seq) > 1:
                idx = max(0, min(self.active_mecha_breath_idx, len(seq) - 1))
                seq.pop(idx)
                self.active_mecha_breath_idx = max(0, min(idx, len(seq) - 1))
                self.mecha_state["dirty"] = True
        self._refresh_mecha_color_ui()
        self._save_config()

    def _pick_mecha_color(self):
        with self.state_lock:
            mode = self.mecha_state["mode"]
            if mode == "Breathing":
                idx = (
                    min(
                        self.active_mecha_breath_idx,
                        len(self.mecha_state["breath_colors"]) - 1,
                    )
                    if self.advanced_mode
                    else 0
                )
                current = self.mecha_state["breath_colors"][idx]
            else:
                current = self.mecha_state["color"]
        _, hex_val = colorchooser.askcolor(color=current, title="Pick Mecha Bar Color")
        if hex_val:
            self._set_mecha_color(hex_val.upper())

    def _apply_mecha_hex(self, _event=None):
        normalized = normalize_hex_color(self.mecha_hex_entry.get())
        if not normalized:
            self.mecha_hex_entry.configure(border_color="#FF5252")
            return
        self._set_mecha_color(normalized)

    def _set_mecha_color(self, hex_val: str):
        with self.state_lock:
            if self.mecha_state["mode"] == "Breathing":
                idx = (
                    min(
                        self.active_mecha_breath_idx,
                        len(self.mecha_state["breath_colors"]) - 1,
                    )
                    if self.advanced_mode
                    else 0
                )
                self.mecha_state["breath_colors"][idx] = hex_val
            else:
                self.mecha_state["color"] = hex_val
            self.mecha_state["dirty"] = True
        self._refresh_mecha_color_ui()
        self._save_config()

    def _on_mecha_bright(self, value: float):
        val = int(round(value))
        self.mecha_bright_lbl.configure(text=f"Brightness: {val}%")
        with self.state_lock:
            self.mecha_state["brightness"] = val
            self.mecha_state["dirty"] = True

    def _on_mecha_speed(self, value: float):
        val = int(round(value))
        self.mecha_speed_lbl.configure(text=f"Speed: {val}")
        with self.state_lock:
            self.mecha_state["speed"] = val
            self.mecha_state["dirty"] = True

    def _on_mecha_change(self, *_):
        with self.state_lock:
            self.mecha_state["mode"] = self.mecha_mode_var.get()
            self.mecha_state["dirty"] = True
        self._update_mecha_visibility()
        self._save_config()

    # ---------------- Background Engine ---------------- #

    def _breath_wave_from_phase(
        self, phase: float, brightness: int, min_floor: float = 0.08
    ) -> float:
        scale = brightness / 100.0
        frac = phase - int(phase)
        wave = (1.0 - math.cos(frac * 2.0 * math.pi)) / 2.0
        return (min_floor + (1.0 - min_floor) * wave) * scale

    def _compute_soft_rgb(
        self, mode: str, brightness: int, speed: int, elapsed: float
    ) -> tuple[int, int, int]:
        scale = brightness / 100.0
        rainbow_sec = max(3.0, 26.0 - speed * 2.0)
        breath_sec = max(1.0, 7.5 - speed * 0.6)
        hue = (elapsed / rainbow_sec) % 1.0

        if mode == "Rainbow Breathing":
            level = self._breath_wave_from_phase(elapsed / breath_sec, brightness, 0.08)
            r, g, b = colorsys.hsv_to_rgb(hue, 1.0, level)
            return int(r * 255), int(g * 255), int(b * 255)
        r, g, b = colorsys.hsv_to_rgb(hue, 1.0, scale)
        return int(r * 255), int(g * 255), int(b * 255)

    def _compute_zone_flow_packets(
        self,
        mode: str,
        direction: str,
        brightness: int,
        speed: int,
        elapsed: float,
    ) -> list[bytes]:
        flow_sec = max(1.2, 11.0 - speed * 0.95)
        breath_sec = max(1.0, 7.5 - speed * 0.6)
        zone_hue_step = 0.20
        dir_sign = -1 if direction == "Left to Right" else 1

        if mode == "Zone-wise Rainbow Breathing":
            val = self._breath_wave_from_phase(elapsed / breath_sec, brightness, 0.08)
        else:
            val = brightness / 100.0

        packets = []
        for idx, cmd in enumerate(KBD_ZONE_CMDS["Static"]):
            hue = ((elapsed / flow_sec) + dir_sign * (idx * zone_hue_step)) % 1.0
            r, g, b = colorsys.hsv_to_rgb(hue, 1.0, val)
            packets.append(
                build_kbd_packet(cmd, int(r * 255), int(g * 255), int(b * 255), 100)
            )
        return packets

    def _compute_zone_wave_packets(
        self,
        hex_colors: list[str],
        direction: str,
        brightness: int,
        wave_phase: float,
        color_phase: float,
    ) -> list[bytes]:
        dir_sign = -1 if direction == "Left to Right" else 1
        colors_rgb = [hex_to_rgb(c) for c in hex_colors]
        scale = brightness / 100.0
        multi = len(colors_rgb) > 1

        packets = []
        for idx, cmd in enumerate(KBD_ZONE_CMDS["Static"]):
            crest_p = (wave_phase + dir_sign * (idx * 0.25)) % 1.0
            crest = (math.cos(crest_p * 2.0 * math.pi) + 1.0) / 2.0
            if multi:
                col_p = (color_phase + dir_sign * (idx * 0.22)) % 1.0
                base_r, base_g, base_b = sample_color_loop(colors_rgb, col_p)
                level = (0.28 + 0.72 * (crest ** 1.4)) * scale
            else:
                base_r, base_g, base_b = colors_rgb[0]
                level = (0.12 + 0.88 * (crest ** 1.6)) * scale
            packets.append(
                build_kbd_packet(
                    cmd,
                    int(base_r * level),
                    int(base_g * level),
                    int(base_b * level),
                    100,
                )
            )
        return packets

    def _compute_zone_rainbow_wave_packets(
        self,
        direction: str,
        brightness: int,
        speed: int,
        elapsed: float,
    ) -> list[bytes]:
        wave_sec = max(0.8, 5.5 - speed * 0.45)
        rainbow_sec = max(2.0, 12.0 - speed * 1.0)
        dir_sign = -1 if direction == "Left to Right" else 1
        scale = brightness / 100.0

        packets = []
        for idx, cmd in enumerate(KBD_ZONE_CMDS["Static"]):
            phase = ((elapsed / wave_sec) + dir_sign * (idx * 0.25)) % 1.0
            crest = (math.cos(phase * 2.0 * math.pi) + 1.0) / 2.0
            val = (0.18 + 0.82 * (crest ** 1.5)) * scale
            hue = ((elapsed / rainbow_sec) + dir_sign * (idx * 0.22)) % 1.0
            r, g, b = colorsys.hsv_to_rgb(hue, 1.0, val)
            packets.append(
                build_kbd_packet(cmd, int(r * 255), int(g * 255), int(b * 255), 100)
            )
        return packets

    def _worker_loop(self):
        start_t = time.monotonic()
        prev_t = start_t
        last_kbd_send = 0.0

        kbd_breath_phase = 0.0
        kbd_wave_phase = 0.0
        kbd_wave_color_phase = 0.0
        mecha_breath_phase = 0.0
        mecha_blink_phase = 0.0
        last_mecha_blink_key = None

        while self.running:
            now = time.monotonic()
            dt = now - prev_t
            prev_t = now
            elapsed = now - start_t

            with self.state_lock:
                adv = self.advanced_mode
                ks = dict(self.kbd_state)
                ks["zones"] = list(self.kbd_state["zones"])
                ks["breath_colors"] = list(self.kbd_state["breath_colors"])
                ks["wave_colors"] = list(self.kbd_state["wave_colors"])
                ms = dict(self.mecha_state)
                ms["breath_colors"] = list(self.mecha_state["breath_colors"])
                self.kbd_state["dirty"] = False
                self.mecha_state["dirty"] = False

            # --- Keyboard Update ---
            k_mode = ks["mode"]
            zones = ks["zones"]
            k_breath_sec = max(1.0, 7.5 - ks["speed"] * 0.6)
            kbd_breath_phase += dt / k_breath_sec

            if k_mode == "Off":
                if ks["dirty"]:
                    self.hw.write_kbd(build_kbd_packet(0x10, 0, 0, 0, 0))
                    last_kbd_send = now

            elif k_mode == "Rainbow Wave":
                pkts = self._compute_zone_rainbow_wave_packets(
                    ks["direction"], ks["brightness"], ks["speed"], elapsed
                )
                self.hw.write_kbd_zones(pkts)
                last_kbd_send = now

            elif k_mode in ("Flow", "Zone-wise Rainbow Breathing"):
                pkts = self._compute_zone_flow_packets(
                    k_mode, ks["direction"], ks["brightness"], ks["speed"], elapsed
                )
                self.hw.write_kbd_zones(pkts)
                last_kbd_send = now

            elif k_mode == "Wave":
                wave_sec = max(0.8, 5.5 - ks["speed"] * 0.45)
                active_wave_colors = (
                    ks["wave_colors"] if adv else [ks["wave_colors"][0]]
                )
                color_cycle_sec = max(
                    1.8, (3.2 - ks["speed"] * 0.24) * max(2, len(active_wave_colors))
                )
                kbd_wave_phase += dt / wave_sec
                kbd_wave_color_phase += dt / color_cycle_sec
                pkts = self._compute_zone_wave_packets(
                    active_wave_colors,
                    ks["direction"],
                    ks["brightness"],
                    kbd_wave_phase,
                    kbd_wave_color_phase,
                )
                self.hw.write_kbd_zones(pkts)
                last_kbd_send = now

            elif k_mode == "Breathing":
                use_per_zone = adv and ks["breath_style"] == "Per-Zone"
                active_colors = (
                    ks["breath_colors"] if adv else [ks["breath_colors"][0]]
                )

                if use_per_zone:
                    is_uniform = len(set(zones)) == 1
                    if ks["always_on"]:
                        level = self._breath_wave_from_phase(
                            kbd_breath_phase, ks["brightness"], 0.06
                        )
                        if is_uniform:
                            r, g, b = hex_to_rgb(zones[0])
                            self.hw.write_kbd(
                                build_kbd_packet(
                                    0x11,
                                    int(r * level),
                                    int(g * level),
                                    int(b * level),
                                    100,
                                )
                            )
                        else:
                            pkts = [
                                build_kbd_packet(
                                    cmd,
                                    int(r * level),
                                    int(g * level),
                                    int(b * level),
                                    100,
                                )
                                for (r, g, b), cmd in zip(
                                    (hex_to_rgb(c) for c in zones),
                                    KBD_ZONE_CMDS["Static"],
                                )
                            ]
                            self.hw.write_kbd_zones(pkts)
                        last_kbd_send = now
                    elif ks["dirty"]:
                        if is_uniform:
                            self.hw.write_kbd(
                                build_kbd_packet(
                                    0x12, *hex_to_rgb(zones[0]), ks["brightness"]
                                )
                            )
                        else:
                            pkts = [
                                build_kbd_packet(
                                    cmd, *hex_to_rgb(c), ks["brightness"]
                                )
                                for c, cmd in zip(zones, KBD_ZONE_CMDS["Breathing"])
                            ]
                            self.hw.write_kbd_zones(pkts)
                        last_kbd_send = now
                else:
                    multi = len(active_colors) > 1
                    if multi or ks["always_on"]:
                        floor = 0.01 if multi else 0.06
                        level = self._breath_wave_from_phase(
                            kbd_breath_phase, ks["brightness"], floor
                        )
                        c_hex = active_colors[
                            int(kbd_breath_phase) % len(active_colors)
                        ]
                        r, g, b = hex_to_rgb(c_hex)
                        self.hw.write_kbd(
                            build_kbd_packet(
                                0x11,
                                int(r * level),
                                int(g * level),
                                int(b * level),
                                100,
                            )
                        )
                        last_kbd_send = now
                    elif ks["dirty"]:
                        self.hw.write_kbd(
                            build_kbd_packet(
                                0x12, *hex_to_rgb(active_colors[0]), ks["brightness"]
                            )
                        )
                        last_kbd_send = now

            elif k_mode == "Rainbow Breathing" or (
                ks["always_on"] and k_mode == "Spectrum Cycle"
            ):
                r, g, b = self._compute_soft_rgb(
                    k_mode, ks["brightness"], ks["speed"], elapsed
                )
                self.hw.write_kbd(build_kbd_packet(0x11, r, g, b, 100))
                last_kbd_send = now

            else:
                refresh_sec = 2.0 if k_mode == "Static" else 4.0
                should_send = ks["dirty"] or (
                    ks["always_on"] and (now - last_kbd_send) >= refresh_sec
                )
                if should_send:
                    use_zones = adv and k_mode == "Static" and len(set(zones)) > 1
                    if use_zones:
                        pkts = [
                            build_kbd_packet(cmd, *hex_to_rgb(hex_c), ks["brightness"])
                            for hex_c, cmd in zip(zones, KBD_ZONE_CMDS["Static"])
                        ]
                        self.hw.write_kbd_zones(pkts)
                    else:
                        r, g, b = hex_to_rgb(zones[0])
                        cmd = KBD_MODES.get(k_mode, 0x11)
                        self.hw.write_kbd(
                            build_kbd_packet(cmd, r, g, b, ks["brightness"])
                        )
                    last_kbd_send = now

            # --- Mecha Bar Update ---
            m_mode = ms["mode"]
            m_breath_sec = max(1.0, 7.5 - ms["speed"] * 0.6)
            mecha_breath_phase += dt / m_breath_sec

            if m_mode != "Rainbow Blink":
                last_mecha_blink_key = None

            if m_mode == "Off":
                if ms["dirty"]:
                    self.hw.write_mecha(build_mecha_packet(0x00, 0, 0, 0, 0))

            elif m_mode == "Breathing":
                active_m_colors = (
                    ms["breath_colors"] if adv else [ms["breath_colors"][0]]
                )
                if len(active_m_colors) > 1:
                    level = self._breath_wave_from_phase(
                        mecha_breath_phase, ms["brightness"], 0.01
                    )
                    c_hex = active_m_colors[
                        int(mecha_breath_phase) % len(active_m_colors)
                    ]
                    r, g, b = hex_to_rgb(c_hex)
                    self.hw.write_mecha(
                        build_mecha_packet(
                            0x01, int(r * level), int(g * level), int(b * level), 100
                        )
                    )
                elif ms["dirty"]:
                    r, g, b = hex_to_rgb(active_m_colors[0])
                    delay = max(0, 10 - ms["speed"])
                    self.hw.write_mecha(
                        build_mecha_packet(0x02, r, g, b, ms["brightness"], delay)
                    )

            elif m_mode == "Rainbow Blink":
                blink_period = max(0.24, 2.24 - ms["speed"] * 0.20)
                mecha_blink_phase += dt / blink_period
                cycle_idx = int(mecha_blink_phase)
                is_on = (mecha_blink_phase - cycle_idx) < 0.5
                blink_key = (cycle_idx, is_on, ms["brightness"])

                if ms["dirty"] or blink_key != last_mecha_blink_key:
                    if is_on and ms["brightness"] > 0:
                        hue = (cycle_idx / 7.0) % 1.0
                        r, g, b = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
                        self.hw.write_mecha(
                            build_mecha_packet(
                                0x01,
                                int(r * 255),
                                int(g * 255),
                                int(b * 255),
                                ms["brightness"],
                            )
                        )
                    else:
                        self.hw.write_mecha(build_mecha_packet(0x00, 0, 0, 0, 0))
                    last_mecha_blink_key = blink_key

            elif m_mode in ("Spectrum Cycle", "Rainbow Breathing"):
                r, g, b = self._compute_soft_rgb(
                    m_mode, ms["brightness"], ms["speed"], elapsed
                )
                self.hw.write_mecha(build_mecha_packet(0x01, r, g, b, 100))

            elif ms["dirty"]:
                r, g, b = hex_to_rgb(ms["color"])
                cmd = MECHA_MODES.get(m_mode, 0x01)
                self.hw.write_mecha(
                    build_mecha_packet(cmd, r, g, b, ms["brightness"], 0)
                )

            time.sleep(0.05)  # ~20 FPS loop

    # ---------------- Config Persistence ---------------- #

    def _load_config(self):
        if not os.path.exists(CONFIG_PATH):
            return
        cfg = configparser.ConfigParser()
        try:
            cfg.read(CONFIG_PATH, encoding="utf-8")
            if "App" in cfg:
                self.advanced_mode = cfg["App"].getboolean("advanced_mode", False)
            if "Keyboard" in cfg:
                k = cfg["Keyboard"]
                saved_mode = k.get("mode", "Rainbow Wave")
                saved_mode = KBD_MODE_MIGRATION.get(saved_mode, saved_mode)
                if saved_mode in KBD_MODES:
                    self.kbd_state["mode"] = saved_mode
                saved_dir = k.get("direction", "Left to Right")
                if saved_dir in DIRECTIONS:
                    self.kbd_state["direction"] = saved_dir
                saved_style = k.get("breath_style", "Multi-Color (1–5)")
                if saved_style in BREATH_STYLES:
                    self.kbd_state["breath_style"] = saved_style
                fallback = normalize_hex_color(k.get("color", "#00E5FF")) or "#00E5FF"
                self.kbd_state["zones"] = [
                    normalize_hex_color(k.get(f"zone{i}", fallback)) or fallback
                    for i in range(1, 5)
                ]
                self.kbd_state["breath_colors"] = parse_color_list(
                    k.get("breath_colors", self.kbd_state["zones"][0]),
                    self.kbd_state["zones"][0],
                )
                self.kbd_state["wave_colors"] = parse_color_list(
                    k.get("wave_colors", self.kbd_state["zones"][0]),
                    self.kbd_state["zones"][0],
                )
                self.kbd_state["brightness"] = k.getint("brightness", 100)
                self.kbd_state["speed"] = k.getint("speed", 5)
                self.kbd_state["always_on"] = k.getboolean("always_on", True)
            if "MechaBar" in cfg:
                m = cfg["MechaBar"]
                self.mecha_state["port"] = m.get("port", "")
                saved_m_mode = m.get("mode", "Spectrum Cycle")
                saved_m_mode = MECHA_MODE_MIGRATION.get(saved_m_mode, saved_m_mode)
                if saved_m_mode in MECHA_MODES:
                    self.mecha_state["mode"] = saved_m_mode
                m_color = normalize_hex_color(m.get("color", "#00E5FF")) or "#00E5FF"
                self.mecha_state["color"] = m_color
                self.mecha_state["breath_colors"] = parse_color_list(
                    m.get("breath_colors", m_color), m_color
                )
                self.mecha_state["brightness"] = m.getint("brightness", 100)
                self.mecha_state["speed"] = m.getint("speed", 5)
        except Exception:
            pass

    def _save_config(self):
        cfg = configparser.ConfigParser()
        with self.state_lock:
            z1, z2, z3, z4 = self.kbd_state["zones"]
            cfg["App"] = {
                "advanced_mode": str(self.advanced_mode),
            }
            cfg["Keyboard"] = {
                "mode": self.kbd_state["mode"],
                "direction": self.kbd_state["direction"],
                "breath_style": self.kbd_state["breath_style"],
                "zone1": z1,
                "zone2": z2,
                "zone3": z3,
                "zone4": z4,
                "breath_colors": ",".join(self.kbd_state["breath_colors"]),
                "wave_colors": ",".join(self.kbd_state["wave_colors"]),
                "brightness": str(self.kbd_state["brightness"]),
                "speed": str(self.kbd_state["speed"]),
                "always_on": str(self.kbd_state["always_on"]),
            }
            cfg["MechaBar"] = {
                "port": self.mecha_state["port"],
                "mode": self.mecha_state["mode"],
                "color": self.mecha_state["color"],
                "breath_colors": ",".join(self.mecha_state["breath_colors"]),
                "brightness": str(self.mecha_state["brightness"]),
                "speed": str(self.mecha_state["speed"]),
            }
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                cfg.write(f)
        except Exception:
            pass


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Infinix.GTBookRGBControl"
            )
        except Exception:
            pass
    enable_windows_dark_menus()
    start_minimized = "--tray" in sys.argv or "--minimized" in sys.argv
    app = GTBookRGBApp(start_in_tray=start_minimized)
    app.mainloop()