import sys

from tray import enable_windows_dark_menus, set_windows_app_id
from ui import GTBookRGBApp


def main() -> None:
    set_windows_app_id()
    enable_windows_dark_menus()
    start_minimized = "--tray" in sys.argv or "--minimized" in sys.argv
    app = GTBookRGBApp(start_in_tray=start_minimized)
    app.mainloop()


if __name__ == "__main__":
    main()