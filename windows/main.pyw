"""LanShare for Windows: share folders and files, or download them with wget."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp text on high-DPI screens
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LanShare.App")
    except Exception:
        pass
    from lanshare_ui.app import App
    App(HERE).run()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        report = traceback.format_exc()
        try:
            folder = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "LanShare")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "error.log"), "a", encoding="utf-8") as handle:
                handle.write(report + "\n")
            import tkinter
            from tkinter import messagebox
            root = tkinter.Tk()
            root.withdraw()
            messagebox.showerror("LanShare", "LanShare could not start.\n\n" + report[-600:])
        except Exception:
            pass
