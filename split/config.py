import configparser
import os
import sys

# --- Hardware Constants ---
KBD_VID, KBD_PID = 0x340E, 0x8002
MECHA_BAUD = 115200
APP_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)
CONFIG_PATH = os.path.join(APP_DIR, "gtbook_rgb.ini")
MAX_CUSTOM_COLORS = 5

RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
ICON_FILENAMES = ("icon.ico", "icon.png")  # Rename here if your file has another name


def find_icon_path() -> str | None:
    """Find a custom icon next to the app or inside a PyInstaller bundle."""
    for folder in (APP_DIR, RESOURCE_DIR):
        for name in ICON_FILENAMES:
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return path
    return None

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


# ---------------- Color Helpers ---------------- #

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


# ---------------- State Defaults & INI Persistence ---------------- #

def default_kbd_state() -> dict:
    return {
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


def default_mecha_state() -> dict:
    return {
        "port": "",
        "mode": "Spectrum Cycle",
        "color": "#00E5FF",
        "breath_colors": ["#00E5FF", "#8F00FF"],
        "brightness": 100,
        "speed": 5,
        "dirty": True,
    }


def load_config(kbd_state: dict, mecha_state: dict) -> bool:
    """Load saved settings from gtbook_rgb.ini. Returns advanced_mode flag."""
    advanced_mode = False
    if not os.path.exists(CONFIG_PATH):
        return advanced_mode

    cfg = configparser.ConfigParser()
    try:
        cfg.read(CONFIG_PATH, encoding="utf-8")
        if "App" in cfg:
            advanced_mode = cfg["App"].getboolean("advanced_mode", False)

        if "Keyboard" in cfg:
            k = cfg["Keyboard"]
            saved_mode = k.get("mode", "Rainbow Wave")
            saved_mode = KBD_MODE_MIGRATION.get(saved_mode, saved_mode)
            if saved_mode in KBD_MODES:
                kbd_state["mode"] = saved_mode

            saved_dir = k.get("direction", "Left to Right")
            if saved_dir in DIRECTIONS:
                kbd_state["direction"] = saved_dir

            saved_style = k.get("breath_style", "Multi-Color (1–5)")
            if saved_style in BREATH_STYLES:
                kbd_state["breath_style"] = saved_style

            fallback = normalize_hex_color(k.get("color", "#00E5FF")) or "#00E5FF"
            kbd_state["zones"] = [
                normalize_hex_color(k.get(f"zone{i}", fallback)) or fallback
                for i in range(1, 5)
            ]
            kbd_state["breath_colors"] = parse_color_list(
                k.get("breath_colors", kbd_state["zones"][0]),
                kbd_state["zones"][0],
            )
            kbd_state["wave_colors"] = parse_color_list(
                k.get("wave_colors", kbd_state["zones"][0]),
                kbd_state["zones"][0],
            )
            kbd_state["brightness"] = k.getint("brightness", 100)
            kbd_state["speed"] = k.getint("speed", 5)
            kbd_state["always_on"] = k.getboolean("always_on", True)

        if "MechaBar" in cfg:
            m = cfg["MechaBar"]
            mecha_state["port"] = m.get("port", "")
            saved_m_mode = m.get("mode", "Spectrum Cycle")
            saved_m_mode = MECHA_MODE_MIGRATION.get(saved_m_mode, saved_m_mode)
            if saved_m_mode in MECHA_MODES:
                mecha_state["mode"] = saved_m_mode

            m_color = normalize_hex_color(m.get("color", "#00E5FF")) or "#00E5FF"
            mecha_state["color"] = m_color
            mecha_state["breath_colors"] = parse_color_list(
                m.get("breath_colors", m_color), m_color
            )
            mecha_state["brightness"] = m.getint("brightness", 100)
            mecha_state["speed"] = m.getint("speed", 5)
    except Exception:
        pass

    return advanced_mode


def save_config(advanced_mode: bool, kbd_state: dict, mecha_state: dict) -> None:
    """Persist current settings to gtbook_rgb.ini."""
    cfg = configparser.ConfigParser()
    z1, z2, z3, z4 = kbd_state["zones"]
    cfg["App"] = {
        "advanced_mode": str(advanced_mode),
    }
    cfg["Keyboard"] = {
        "mode": kbd_state["mode"],
        "direction": kbd_state["direction"],
        "breath_style": kbd_state["breath_style"],
        "zone1": z1,
        "zone2": z2,
        "zone3": z3,
        "zone4": z4,
        "breath_colors": ",".join(kbd_state["breath_colors"]),
        "wave_colors": ",".join(kbd_state["wave_colors"]),
        "brightness": str(kbd_state["brightness"]),
        "speed": str(kbd_state["speed"]),
        "always_on": str(kbd_state["always_on"]),
    }
    cfg["MechaBar"] = {
        "port": mecha_state["port"],
        "mode": mecha_state["mode"],
        "color": mecha_state["color"],
        "breath_colors": ",".join(mecha_state["breath_colors"]),
        "brightness": str(mecha_state["brightness"]),
        "speed": str(mecha_state["speed"]),
    }
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            cfg.write(f)
    except Exception:
        pass
