import threading
import time

import hid
import serial
import serial.tools.list_ports

from config import KBD_PID, KBD_VID, MECHA_BAUD


def build_kbd_packet(cmd: int, r: int, g: int, b: int, brightness_pct: int) -> bytes:
    """Build a 64-byte BYD N16 USB HID lighting report."""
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
    """Build a 17-byte Infinix GT Book rear Mecha bar UART packet."""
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


def list_serial_ports() -> list[str]:
    """Return available COM port device names."""
    return [p.device for p in serial.tools.list_ports.comports()]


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
