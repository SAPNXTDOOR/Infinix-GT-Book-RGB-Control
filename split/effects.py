import colorsys
import math
import threading
import time
from collections.abc import Callable

from config import KBD_MODES, KBD_ZONE_CMDS, MECHA_MODES, hex_to_rgb, sample_color_loop
from hardware import HardwareController, build_kbd_packet, build_mecha_packet


def breath_wave_from_phase(
    phase: float, brightness: int, min_floor: float = 0.08
) -> float:
    scale = brightness / 100.0
    frac = phase - int(phase)
    # 0 at trough (0.0 & 1.0), 1 at peak (0.5)
    wave = (1.0 - math.cos(frac * 2.0 * math.pi)) / 2.0
    return (min_floor + (1.0 - min_floor) * wave) * scale


def compute_soft_rgb(
    mode: str, brightness: int, speed: int, elapsed: float
) -> tuple[int, int, int]:
    scale = brightness / 100.0
    rainbow_sec = max(3.0, 26.0 - speed * 2.0)
    breath_sec = max(1.0, 7.5 - speed * 0.6)
    hue = (elapsed / rainbow_sec) % 1.0

    if mode == "Rainbow Breathing":
        level = breath_wave_from_phase(elapsed / breath_sec, brightness, 0.08)
        r, g, b = colorsys.hsv_to_rgb(hue, 1.0, level)
        return int(r * 255), int(g * 255), int(b * 255)
    r, g, b = colorsys.hsv_to_rgb(hue, 1.0, scale)
    return int(r * 255), int(g * 255), int(b * 255)


def compute_zone_flow_packets(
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
        val = breath_wave_from_phase(elapsed / breath_sec, brightness, 0.08)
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


def compute_zone_wave_packets(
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


def compute_zone_rainbow_wave_packets(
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


class LightingEngine:
    """Background worker driving software effects and keyboard keep-alives."""

    def __init__(
        self,
        hw: HardwareController,
        get_snapshot: Callable[[], tuple[bool, dict, dict]],
    ):
        self.hw = hw
        self.get_snapshot = get_snapshot
        self._running = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False

    def _worker_loop(self) -> None:
        start_t = time.monotonic()
        prev_t = start_t
        last_kbd_send = 0.0

        kbd_breath_phase = 0.0
        kbd_wave_phase = 0.0
        kbd_wave_color_phase = 0.0
        mecha_breath_phase = 0.0
        mecha_blink_phase = 0.0
        last_mecha_blink_key = None

        while self._running:
            now = time.monotonic()
            dt = now - prev_t
            prev_t = now
            elapsed = now - start_t

            adv, ks, ms = self.get_snapshot()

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
                pkts = compute_zone_rainbow_wave_packets(
                    ks["direction"], ks["brightness"], ks["speed"], elapsed
                )
                self.hw.write_kbd_zones(pkts)
                last_kbd_send = now

            elif k_mode in ("Flow", "Zone-wise Rainbow Breathing"):
                pkts = compute_zone_flow_packets(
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
                pkts = compute_zone_wave_packets(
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
                        level = breath_wave_from_phase(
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
                        level = breath_wave_from_phase(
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
                r, g, b = compute_soft_rgb(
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
                    level = breath_wave_from_phase(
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
                r, g, b = compute_soft_rgb(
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
