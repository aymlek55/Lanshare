"""Builds LanShare.exe, one file that unpacks itself on first start and then runs the app.

    python build_windows.py --python PYTHON_DIR --wget WGET_EXE --out DIST_DIR [--work WORK_DIR]

PYTHON_DIR  an unpacked 64-bit Windows CPython that includes tkinter, for example the
            "install_only_stripped" archive of python-build-standalone, folder "python".
WGET_EXE    a Windows build of GNU Wget (see NOTICE.txt for how the bundled one was made).
Needs `makensis` (NSIS 3) on the PATH.
"""

import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
COMMON = os.path.join(HERE, "..", "common")
VERSION = "1.1.0"

# Things in a stock Python that this app never touches.
DROP_TOP = {"include", "libs", "Scripts"}
DROP_LIB = {"site-packages", "idlelib", "ensurepip", "venv", "pydoc_data", "turtledemo", "test", "lib2to3"}
DROP_TCL = {"tix8.4.3", "nmake", "tclConfig.sh", "tclooConfig.sh", "tclstub86.lib", "tk86t.lib",
            "tkstub86.lib", "tcl86t.lib"}
DROP_DLL = ("_test", "_ctypes_test", "_sqlite3", "sqlite3", "_wmi", "winsound")

NOTICE = """LanShare for Windows {version}

This program bundles:
  * CPython {python} (PSF License)           https://www.python.org/ , standalone build by
    python-build-standalone                   https://github.com/astral-sh/python-build-standalone
  * Tcl/Tk 8.6 (BSD-style license)             https://www.tcl-lang.org/
  * GNU Wget 1.21.4 (GPL-3.0-or-later)         https://www.gnu.org/software/wget/
    Built unmodified from the Ubuntu 24.04 source package "wget 1.21.4" with mingw-w64, statically
    linked, configured with: --without-ssl --disable-nls --disable-iri --without-libpsl
    --without-zlib --disable-pcre --disable-pcre2 --without-libuuid --disable-ntlm.
    The complete corresponding source is available from the Ubuntu archive
    (apt source wget) and from https://ftp.gnu.org/gnu/wget/ . The license is in bin\\COPYING.txt.

LanShare itself is in the "app" folder as readable Python source.
Everything is unpacked to %LOCALAPPDATA%\\LanShare\\{version}. To remove LanShare, delete the
%LOCALAPPDATA%\\LanShare folder (and %APPDATA%\\LanShare, which holds your remembered settings).
"""


def copy_tree(source, target, skip=lambda root, name: False):
    for root, dirs, files in os.walk(source):
        rel = os.path.relpath(root, source)
        dirs[:] = [d for d in dirs if not skip(rel, d)]
        os.makedirs(os.path.join(target, rel), exist_ok=True)
        for name in files:
            if not skip(rel, name):
                shutil.copy2(os.path.join(root, name), os.path.join(target, rel, name))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", required=True)
    parser.add_argument("--wget", required=True)
    parser.add_argument("--wget-license", default="")
    parser.add_argument("--out", required=True)
    parser.add_argument("--work", default=os.path.join(HERE, "..", "build", "windows"))
    args = parser.parse_args()

    stage = os.path.abspath(os.path.join(args.work, "stage"))
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)

    def skip_python(rel, name):
        parts = rel.split(os.sep)
        if rel == ".":
            return name in DROP_TOP
        if parts[0] == "Lib":
            return len(parts) == 1 and name in DROP_LIB
        if parts[0] == "tcl":
            return len(parts) == 1 and name in DROP_TCL
        if parts[0] == "DLLs":
            return name.startswith(DROP_DLL)
        return False

    copy_tree(args.python, os.path.join(stage, "python"), skip_python)
    app = os.path.join(stage, "app")
    copy_tree(os.path.join(HERE, "lanshare_ui"), os.path.join(app, "lanshare_ui"),
              lambda rel, name: name == "__pycache__")
    for name in ("main.pyw",):
        shutil.copy2(os.path.join(HERE, name), app)
    for name in ("server.py", "client.py", "discovery.py"):
        shutil.copy2(os.path.join(COMMON, name), app)
    os.makedirs(os.path.join(stage, "bin"))
    shutil.copy2(args.wget, os.path.join(stage, "bin", "wget.exe"))
    if args.wget_license:
        shutil.copy2(args.wget_license, os.path.join(stage, "bin", "COPYING.txt"))
    python_version = "3.13"
    with open(os.path.join(stage, "NOTICE.txt"), "w", encoding="utf-8", newline="\r\n") as handle:
        handle.write(NOTICE.format(version=VERSION, python=python_version))

    os.makedirs(args.out, exist_ok=True)
    exe = os.path.abspath(os.path.join(args.out, "LanShare.exe"))
    subprocess.run(["makensis", "-V2", f"-DVERSION={VERSION}", f"-DSTAGE={stage}", f"-DOUT={exe}",
                    f"-DICON={os.path.abspath(os.path.join(HERE, 'lanshare.ico'))}",
                    os.path.join(HERE, "lanshare.nsi")], check=True)
    size = os.path.getsize(exe) / 1e6
    total = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(stage) for f in fs) / 1e6
    print(f"built {exe}: {size:.1f} MB (unpacks to {total:.0f} MB)")


if __name__ == "__main__":
    sys.exit(main())
