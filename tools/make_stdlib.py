"""Pack the pure-Python standard library of the ARM64 build into one zip of .pyc files."""
import os, sys, zipfile, py_compile, tempfile, importlib.util

src, out = sys.argv[1], sys.argv[2]
assert sys.version_info[:2] == (3, 13), "must compile with the same minor version as the target"
SKIP_DIRS = {"test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "pydoc_data",
             "site-packages", "__pycache__", "lib-dynload", "idle_test", "unittest", "venv",
             "multiprocessing", "sqlite3", "dbm", "curses", "xmlrpc", "wsgiref", "__phello__"}
count = 0
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z, tempfile.TemporaryDirectory() as tmp:
    for root, dirs, files in os.walk(src):
        rel_root = os.path.relpath(root, src)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("config-"))
        for name in sorted(files):
            if not name.endswith(".py") or name == "turtle.py":
                continue
            rel = os.path.normpath(os.path.join(rel_root, name))
            cfile = os.path.join(tmp, "m.pyc")
            py_compile.compile(os.path.join(root, name), cfile=cfile, dfile=rel, doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
            z.write(cfile, rel + "c")
            count += 1
print(count, "modules,", os.path.getsize(out) // 1024, "KiB")
