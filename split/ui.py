import threading
from tkinter import colorchooser

import customtkinter as ctk
from PIL import Image, ImageTk

from config import (
    BREATH_STYLES,
    DIRECTIONS,
    KBD_COLOR_MODES,
    KBD_DIRECTION_MODES,
    KBD_MODES,
    KBD_SPEED_MODES,
    MAX_CUSTOM_COLORS,
    MECHA_COLOR_MODES,
    MECHA_MODES,
    MECHA_SPEED_MODES,
    PRESET_COLORS,
    ZONE_LABELS,
    contrast_text,
    default_kbd_state,
    default_mecha_state,
    find_icon_path,
    load_config,
    next_suggested_color,
    normalize_hex_color,
    save_config,
    selected_border,
)
from effects import LightingEngine
from hardware import HardwareController, list_serial_ports
from tray import TrayManager


class GTBookRGBApp(ctk.CTk):
    def __init__(self, start_in_tray: bool = False):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("GT Book RGB Control")
        self.geometry("940x740")
        self.minsize(880, 620)

        self._window_icon_photo = None
        self._apply_window_icon()

        self.default_entry_border = ctk.ThemeManager.theme["CTkEntry"]["border_color"]
        self.hw = HardwareController()
        self.state_lock = threading.Lock()
        self._closing = False

        # Active selection indices
        self.active_zone = 0
        self.active_kbd_breath_idx = 0
        self.active_kbd_wave_idx = 0
        self.active_mecha_breath_idx = 0

        # States + Config load
        self.kbd_state = default_kbd_state()
        self.mecha_state = default_mecha_state()
        self.advanced_mode = load_config(self.kbd_state, self.mecha_state)

        self._build_ui()
        self._update_kbd_visibility()
        self._update_mecha_visibility()

        self._refresh_ports(select_saved=True)
        self._connect_kbd()
        if self.mecha_state["port"]:
            self._connect_mecha()

        # Start background lighting engine
        self.engine = LightingEngine(self.hw, self._snapshot_state)
        self.engine.start()

        # Start system tray icon
        self.tray = TrayManager(
            on_open=lambda: self.after(0, self._show_from_tray),
            on_exit=lambda: self.after(0, self._exit_app),
        )
        self.tray.start()
        self.protocol("WM_DELETE_WINDOW", self._hide_to_tray)

        if start_in_tray and self.tray.is_active:
            self.withdraw()

    # ---------------- Window Icon ---------------- #

    def _apply_window_icon(self) -> None:
        icon_path = find_icon_path()
        if not icon_path:
            return

        def _set_icon() -> None:
            try:
                if icon_path.lower().endswith(".ico"):
                    self.iconbitmap(icon_path)
                else:
                    with Image.open(icon_path) as img:
                        self._window_icon_photo = ImageTk.PhotoImage(
                            img.convert("RGBA")
                        )
                    self.wm_iconphoto(True, self._window_icon_photo)
            except Exception:
                pass

        _set_icon()
        # Re-apply after 250ms to override CustomTkinter's delayed default icon on Windows
        self.after(250, _set_icon)

    # ---------------- State & Lifecycle ---------------- #

    def _snapshot_state(self) -> tuple[bool, dict, dict]:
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
        return adv, ks, ms

    def _save_config(self) -> None:
        with self.state_lock:
            save_config(self.advanced_mode, self.kbd_state, self.mecha_state)

    def _show_from_tray(self) -> None:
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()

    def _hide_to_tray(self) -> None:
        self._save_config()
        if self.tray.is_active:
            self.withdraw()
        else:
            self._exit_app()

    def _exit_app(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.engine.stop()
        self._save_config()
        self.tray.stop()
        self.hw.close_all()
        self.quit()
        self.destroy()

    # ---------------- UI Helpers ---------------- #

    def _set_entry_text(self, entry: ctk.CTkEntry, text: str) -> None:
        entry.configure(border_color=self.default_entry_border)
        entry.delete(0, "end")
        entry.insert(0, text)

    def _reset_entry_border(self, entry: ctk.CTkEntry) -> None:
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

    def _build_ui(self) -> None:
        self.grid_columnconfigure((0, 1), weight=1, uniform="panel")
        self.grid_rowconfigure(1, weight=1)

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

        self.ui_mode_var = ctk.StringVar(
            value="Advanced" if self.advanced_mode else "Simple"
        )
        ctk.CTkSegmentedButton(
            header_bar,
            values=["Simple", "Advanced"],
            variable=self.ui_mode_var,
            command=self._on_ui_mode_change,
            width=180,
        ).grid(row=0, column=1, sticky="e")

        self._build_keyboard_panel()
        self._build_mecha_panel()

    def _build_keyboard_panel(self) -> None:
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

    def _build_mecha_panel(self) -> None:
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

    def _update_kbd_visibility(self) -> None:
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

    def _update_mecha_visibility(self) -> None:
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

    def _refresh_kbd_color_ui(self) -> None:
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

    def _refresh_mecha_color_ui(self) -> None:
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

    def _on_ui_mode_change(self, value: str) -> None:
        self.advanced_mode = value == "Advanced"
        with self.state_lock:
            self.kbd_state["dirty"] = True
            self.mecha_state["dirty"] = True
        self._update_kbd_visibility()
        self._update_mecha_visibility()
        self._save_config()

    def _connect_kbd(self) -> None:
        ok, msg = self.hw.connect_keyboard()
        self.kbd_status_lbl.configure(
            text=msg, text_color="#4ADE80" if ok else "#FF6B6B"
        )
        with self.state_lock:
            self.kbd_state["dirty"] = True

    def _refresh_ports(self, select_saved: bool = False) -> None:
        ports = list_serial_ports()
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

    def _connect_mecha(self) -> None:
        port = self.mecha_port_var.get()
        ok, msg = self.hw.connect_mecha(port)
        self.mecha_status_lbl.configure(
            text=msg, text_color="#4ADE80" if ok else "#FF6B6B"
        )
        with self.state_lock:
            self.mecha_state["port"] = port if ok else self.mecha_state["port"]
            self.mecha_state["dirty"] = True
        self._save_config()

    def _select_zone(self, index: int) -> None:
        self.active_zone = index
        self._refresh_kbd_color_ui()

    def _select_kbd_seq_slot(self, index: int) -> None:
        if self.kbd_mode_var.get() == "Wave":
            self.active_kbd_wave_idx = index
        else:
            self.active_kbd_breath_idx = index
        self._refresh_kbd_color_ui()

    def _add_kbd_seq_color(self) -> None:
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

    def _remove_kbd_seq_color(self) -> None:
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

    def _pick_kbd_color(self) -> None:
        current, _ = self._get_active_kbd_color()
        _, hex_val = colorchooser.askcolor(color=current, title="Pick Keyboard Color")
        if hex_val:
            self._set_kbd_color(hex_val.upper())

    def _apply_kbd_hex(self, _event=None) -> None:
        normalized = normalize_hex_color(self.kbd_hex_entry.get())
        if not normalized:
            self.kbd_hex_entry.configure(border_color="#FF5252")
            return
        self._set_kbd_color(normalized)

    def _set_kbd_color(self, hex_val: str) -> None:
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

    def _apply_active_color_to_all(self) -> None:
        with self.state_lock:
            color = self.kbd_state["zones"][self.active_zone]
            self.kbd_state["zones"] = [color] * 4
            self.kbd_state["dirty"] = True
        self._refresh_kbd_color_ui()
        self._save_config()

    def _on_kbd_bright(self, value: float) -> None:
        val = int(round(value))
        self.kbd_bright_lbl.configure(text=f"Brightness: {val}%")
        with self.state_lock:
            self.kbd_state["brightness"] = val
            self.kbd_state["dirty"] = True

    def _on_kbd_speed(self, value: float) -> None:
        val = int(round(value))
        self.kbd_speed_lbl.configure(text=f"Speed: {val}")
        with self.state_lock:
            self.kbd_state["speed"] = val
            self.kbd_state["dirty"] = True

    def _on_kbd_change(self, *_) -> None:
        with self.state_lock:
            self.kbd_state["mode"] = self.kbd_mode_var.get()
            self.kbd_state["direction"] = self.kbd_dir_var.get()
            self.kbd_state["breath_style"] = self.kbd_breath_style_var.get()
            self.kbd_state["always_on"] = self.kbd_always_on_var.get()
            self.kbd_state["dirty"] = True
        self._update_kbd_visibility()
        self._save_config()

    def _select_mecha_seq_slot(self, index: int) -> None:
        self.active_mecha_breath_idx = index
        self._refresh_mecha_color_ui()

    def _add_mecha_seq_color(self) -> None:
        with self.state_lock:
            seq = self.mecha_state["breath_colors"]
            if len(seq) < MAX_CUSTOM_COLORS:
                seq.append(next_suggested_color(seq))
                self.active_mecha_breath_idx = len(seq) - 1
                self.mecha_state["dirty"] = True
        self._refresh_mecha_color_ui()
        self._save_config()

    def _remove_mecha_seq_color(self) -> None:
        with self.state_lock:
            seq = self.mecha_state["breath_colors"]
            if len(seq) > 1:
                idx = max(0, min(self.active_mecha_breath_idx, len(seq) - 1))
                seq.pop(idx)
                self.active_mecha_breath_idx = max(0, min(idx, len(seq) - 1))
                self.mecha_state["dirty"] = True
        self._refresh_mecha_color_ui()
        self._save_config()

    def _pick_mecha_color(self) -> None:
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

    def _apply_mecha_hex(self, _event=None) -> None:
        normalized = normalize_hex_color(self.mecha_hex_entry.get())
        if not normalized:
            self.mecha_hex_entry.configure(border_color="#FF5252")
            return
        self._set_mecha_color(normalized)

    def _set_mecha_color(self, hex_val: str) -> None:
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

    def _on_mecha_bright(self, value: float) -> None:
        val = int(round(value))
        self.mecha_bright_lbl.configure(text=f"Brightness: {val}%")
        with self.state_lock:
            self.mecha_state["brightness"] = val
            self.mecha_state["dirty"] = True

    def _on_mecha_speed(self, value: float) -> None:
        val = int(round(value))
        self.mecha_speed_lbl.configure(text=f"Speed: {val}")
        with self.state_lock:
            self.mecha_state["speed"] = val
            self.mecha_state["dirty"] = True

    def _on_mecha_change(self, *_) -> None:
        with self.state_lock:
            self.mecha_state["mode"] = self.mecha_mode_var.get()
            self.mecha_state["dirty"] = True
        self._update_mecha_visibility()
        self._save_config()