# Infinix GT Book RGB Control

A lightweight, dark-mode Windows GUI for controlling the **4-zone RGB keyboard** and **rear Mecha Bar** on the **Infinix GT Book**—designed as a clean replacement for Infinix Control Center's lighting tab, with a built-in **Always On** fix that prevents the keyboard backlight from turning off after a few seconds of inactivity.

<p align="center">
  <a href="https://github.com/SAPNXTDOOR/Infinix-GT-Book-RGB-Control/releases/tag/GTBookRGBControl">
    <img src="https://img.shields.io/badge/Download-Latest%20Release-00E5FF?style=for-the-badge&logo=windows&logoColor=111111" alt="Download Latest Release" height="45">
  </a>
</p>

## Features

### General & Windows Integration

* **Simple & Advanced Modes:** Switch cleanly between a minimal **Simple** interface (uniform colors across all zones) and an **Advanced** interface (4-zone keyboard editing, 1–5 custom color sequences, and HEX color input).

  | Simple Mode | Advanced Mode |
  | :---: | :---: |
  | ![Simple Mode](images/simple.png) | ![Advanced Mode](images/advanced.png) |

* **Dynamic Controls:** Color pickers, zone strips, direction toggles, and speed sliders automatically show or hide based on the selected effect.

* **System Tray:** Closing the window minimizes the app to the Windows system tray so animations and keep-alives keep running in the background. Features a native Windows 10/11 dark-themed context menu (`Open` and `Exit`).

* **Windows Autostart:** One-click **Autostart** toggle in the header bar registers the app in `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` to launch silently minimized to the tray (`--tray`) on login.

* **Automatic Config Saving:** All modes, colors, brightness, speed, COM port, and UI preferences are saved automatically to `gtbook_rgb.ini`.

### Keyboard Backlight (4-Zone RGB)

* **Always On (No Timeout):** Prevents the keyboard firmware's built-in inactivity timer from shutting off the backlight.

* **Independent 4-Zone Control (Advanced Mode):** Customize **Zone 1**, **Zone 2**, **Zone 3**, and **Numpad** individually, or sync them with **Apply to All**.

* **Customizable 1–5 Color Sequences (Advanced Mode):** Pick anywhere from 1 to 5 custom colors for **Breathing** and **Wave** effects.

* **Directional Effects:** Choose **Left to Right** or **Right to Left** for `Flow`, `Wave`, `Rainbow Wave`, and `Zone-wise Rainbow Breathing`.

* **Supported Modes:**

  * `Off`

  * `Static` (Uniform or 4-Zone)

  * `Breathing` (Single, Multi-Color 1–5, or Per-Zone)

  * `Rainbow Breathing`

  * `Zone-wise Rainbow Breathing`

  * `Clock` (Hardware fixed-palette animation)

  * `Spectrum Cycle`

  * `Flow` (4-zone smooth rainbow glide)

  * `Wave` (4-zone custom-color wave)

  * `Rainbow Wave` (4-zone traveling rainbow wave)

### Rear Mecha Bar

* **Independent Controls:** Separate mode, color, brightness, speed, and COM port selector with live port refresh (`↻`).

* **Customizable 1–5 Color Breathing (Advanced Mode):** Breathe smoothly through up to 5 chosen colors.

* **Supported Modes:**

  * `Off`

  * `Static`

  * `Breathing` (Hardware single-color or Software 1–5 color)

  * `Rainbow Breathing`

  * `Spectrum Cycle`

  * `Blink` (Hardware cover/blink effect)

  * `Rainbow Blink` (Software rainbow blink)

  * `Rainbow Wave` (Hardware preset)

### Color Selection

* Native color picker dialog

* 8 quick preset color swatches

* Direct **HEX code input** (`#RRGGBB`, `RRGGBB`, or `#RGB` shorthand) in Advanced Mode

## How It Works

The Infinix GT Book uses two completely separate hardware controllers for its lighting, and this app talks to both directly without needing Infinix Control Center running:

1. **Keyboard (`BYD N16` USB HID Controller)**

   * Connects directly to USB device `VID: 0x340E`, `PID: 0x8002` (Interface `1`) using `hidapi`.

   * Sends **64-byte HID packets** (`Report ID 0x06`, command byte, RGB values, brightness, and checksum).

   * Supports both global commands (`0x10`–`0x16`) and per-zone commands (`0x60/64/70/74` for Static, `0x61/65/71/75` for Breathing, etc.).

   * **How "Always On" works:** When enabled, static modes periodically re-send the packet every 2 seconds to reset the firmware's idle sleep timer. Software-rendered effects (`Wave`, `Flow`, `Rainbow Wave`, `Rainbow Breathing`, multi-color `Breathing`) stream smooth frames at \~20 FPS over the static command (`0x11` / per-zone `0x60–0x74`), keeping the controller awake continuously without animation stuttering.

2. **Rear Mecha Bar (Onboard UART Serial)**

   * Connects to the onboard serial `COM` port at **`115200` baud** using `pyserial`.

   * Sends **17-byte serial packets** starting with header `0x34 0x0E`, followed by mode byte, RGB values (at bytes `3`, `5`, `7`), breath delay (`byte 9`), scaled brightness (`byte 10`), and an 8-bit checksum (`byte 16`).

   * Hardware modes (`Static`, `Breathing`, `Blink`, `Rainbow Wave`, `Off`) are sent once on change, while software modes (`Spectrum Cycle`, `Rainbow Breathing`, `Rainbow Blink`, and multi-color `Breathing`) stream frames smoothly over `0x01` / `0x00`.

> **Important Note:** Before using this app for the first time, open **Infinix Control Center** once, set the Mecha Bar to **Custom Mode**, and then **completely close Infinix Control Center** (including any background process in Task Manager) so it does not lock the HID interface or `COM` port.

## Running from Source

### Prerequisites

* Windows 10 or Windows 11

* Python 3.10+

### Setup

1. Clone or download this repository.

2. Install the required Python packages:

   ```
   python -m pip install customtkinter hidapi pyserial pystray pillow
   
   ```

3. *(Optional)* Place your `icon.ico` file in the same folder as `RGBControl.py`.

4. Run the application:

   ```
   python RGBControl.py
   
   ```

   To launch minimized directly to the system tray:

   ```
   python RGBControl.py --tray
   
   ```

## Compiling to a Standalone `.exe`

You can package the app into a single standalone Windows executable using **PyInstaller** so you don't need Python open to run it.

1. Install PyInstaller:

   ```
   python -m pip install pyinstaller
   
   ```

2. Run the build command from the project folder:

   ```
   python -m PyInstaller --onefile --noconsole --name "GTBookRGBControl" --icon "icon.ico" --add-data "icon.ico;." --collect-all customtkinter RGBControl.py
   
   ```

   *(If you don't have an `icon.ico` file, remove the `--icon "icon.ico"` and `--add-data "icon.ico;."` flags.)*

3. Your standalone executable will be created at:

   ```
   dist\GTBookRGBControl.exe
   
   ```

4. Move `GTBookRGBControl.exe` to a permanent folder (e.g., `C:\Apps\GTBookRGBControl\`). Launch it and toggle **Autostart** in the top bar—Windows will automatically start it minimized to the system tray whenever you boot your laptop.

## Credits

This project would not have been possible without the reverse-engineering work of the following repositories:

* [**LoggingNewMemory/Infinix-GTBook**](https://github.com/LoggingNewMemory/Infinix-GTBook) — Reverse-engineered Infinix Control Center and documented the Infinix GT Book's hardware interfaces and keyboard USB HID device (`340E:8002`).

* [**sanidhyy/infinix-gtbook-mecha-bar**](https://github.com/sanidhyy/infinix-gtbook-mecha-bar) — Reverse-engineered and documented the 17-byte UART serial protocol (`115200` baud, packet layout, modes, brightness scaling, and checksum) used to control the rear Mecha Bar.
