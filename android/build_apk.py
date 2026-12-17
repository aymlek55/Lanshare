#!/usr/bin/env python3
"""Builds LanShare.apk without Gradle: aapt, javac, dalvik-exchange, zipalign and apksigner.

    python3 build_apk.py --python PATH --wget PATH --stdlib PATH --android-jar PATH [--out FILE] [--work DIR]

  --python       a static aarch64 (musl) python3 executable, stripped; becomes lib/arm64-v8a/libpython.so
  --wget         a static aarch64 wget executable; becomes lib/arm64-v8a/libwget.so
  --stdlib       the pure-Python standard library as one zip of .pyc files (see tools/make_stdlib.py)
  --android-jar  android.jar of API level 34 (any 24+ works if it has resources)
  --keystore     signing key (made on first use if the file does not exist)

The executables are shipped as "libraries" on purpose: Android unpacks files named lib*.so into the app's native
library folder, and that is the only place an app may run programs from (Android 10 and later).
"""

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KEY_ALIAS = "lanshare"
KEY_PASSWORD = "lanshare-personal"      # a personal-use key; see README


def run(command, **kwargs):
    print("  $", " ".join(command), flush=True)
    result = subprocess.run(command, capture_output=True, text=True, **kwargs)
    noise = ("Picked up JAVA_TOOL_OPTIONS", "Picked up _JAVA_OPTIONS")
    out = "\n".join(line for line in (result.stdout + result.stderr).splitlines()
                    if line.strip() and not line.startswith(noise) and "UnsupportedAppUsage" not in line)
    if result.returncode != 0:
        sys.exit(f"command failed ({result.returncode}):\n{out}")
    return out


def check_imports(scripts):
    """Every module a shipped script imports must be part of Python or be one of the shipped scripts."""
    stdlib = getattr(sys, "stdlib_module_names", None)
    if stdlib is None:
        print("  (this Python cannot list its standard library; skipping the import check)")
        return
    shipped = {name[:-3] for name in scripts}
    problems = []
    for name in scripts:
        with open(os.path.join(ROOT, "common", name), encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                wanted = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                wanted = [node.module.split(".")[0]]
            else:
                continue
            problems += [f"{name} imports {module}, which is neither part of Python nor shipped"
                         for module in wanted if module not in stdlib and module not in shipped]
    if problems:
        sys.exit("check failed:\n" + "\n".join(sorted(set(problems))))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", required=True)
    parser.add_argument("--wget", required=True)
    parser.add_argument("--stdlib", required=True)
    parser.add_argument("--android-jar", required=True)
    parser.add_argument("--keystore", default=os.path.join(HERE, "signing", "lanshare.keystore"))
    parser.add_argument("--out", default=os.path.join(ROOT, "dist", "LanShare.apk"))
    parser.add_argument("--work", default=os.path.join(ROOT, "build-android"))
    args = parser.parse_args()

    work = os.path.abspath(args.work)
    out = os.path.abspath(args.out)
    shutil.rmtree(work, ignore_errors=True)
    for folder in ("assets/py", "gen", "classes", "dex", "native/lib/arm64-v8a"):
        os.makedirs(os.path.join(work, folder))
    os.makedirs(os.path.dirname(out), exist_ok=True)

    print("1/7 staging files")
    shutil.copytree(os.path.join(HERE, "assets", "ui"), os.path.join(work, "assets", "ui"))
    # every shared script ships: a list of names here (and in PyEnv) once left discovery.py out on the phone
    scripts = sorted(f for f in os.listdir(os.path.join(ROOT, "common")) if f.endswith(".py"))
    for name in scripts:
        shutil.copy(os.path.join(ROOT, "common", name), os.path.join(work, "assets", "py", name))
    check_imports(scripts)
    shutil.copy(args.stdlib, os.path.join(work, "assets", "py", "python313.zip"))
    os.makedirs(os.path.join(work, "assets", "licenses"))
    shutil.copy(os.path.join(HERE, "NOTICE.txt"), os.path.join(work, "assets", "licenses", "NOTICE.txt"))
    shutil.copy(os.path.join(ROOT, "third_party", "wget-COPYING.txt"), os.path.join(work, "assets", "licenses", "wget-COPYING.txt"))
    for source, name in ((args.python, "libpython.so"), (args.wget, "libwget.so")):
        target = os.path.join(work, "native", "lib", "arm64-v8a", name)
        shutil.copy(source, target)
        os.chmod(target, 0o755)

    print("2/7 resources and manifest (aapt)")
    base = os.path.join(work, "base.apk")
    run(["aapt", "package", "-f", "-m", "-J", os.path.join(work, "gen"), "-M", os.path.join(HERE, "AndroidManifest.xml"),
         "-S", os.path.join(HERE, "res"), "-A", os.path.join(work, "assets"), "-I", args.android_jar,
         "--min-sdk-version", "24", "--target-sdk-version", "34", "-F", base])

    print("3/7 compiling Java")
    sources = [os.path.join(work, "gen", "com", "lanshare", "app", "R.java")]
    source_dir = os.path.join(HERE, "src", "com", "lanshare", "app")
    sources += sorted(os.path.join(source_dir, f) for f in os.listdir(source_dir) if f.endswith(".java"))
    # --release 8: dalvik-exchange cannot handle lambdas or method references, so the code does not use them
    run(["javac", "--release", "8", "-Xlint:-options", "-encoding", "UTF-8", "-classpath", args.android_jar,
         "-d", os.path.join(work, "classes")] + sources)

    print("4/7 dex")
    run(["dalvik-exchange", "--dex", "--min-sdk-version=24", "--output=" + os.path.join(work, "dex", "classes.dex"),
         os.path.join(work, "classes")])
    run(["aapt", "add", base, "classes.dex"], cwd=os.path.join(work, "dex"))

    print("5/7 native programs")
    run(["aapt", "add", base, "lib/arm64-v8a/libpython.so", "lib/arm64-v8a/libwget.so"], cwd=os.path.join(work, "native"))

    print("6/7 align and sign")
    aligned = os.path.join(work, "aligned.apk")
    run(["zipalign", "-f", "-p", "4", base, aligned])
    if not os.path.exists(args.keystore):
        os.makedirs(os.path.dirname(os.path.abspath(args.keystore)), exist_ok=True)
        run(["keytool", "-genkeypair", "-keystore", args.keystore, "-alias", KEY_ALIAS, "-keyalg", "RSA", "-keysize", "2048",
             "-validity", "36500", "-storepass", KEY_PASSWORD, "-keypass", KEY_PASSWORD, "-dname", "CN=LanShare, O=Personal build"])
    run(["apksigner", "sign", "--ks", args.keystore, "--ks-key-alias", KEY_ALIAS, "--ks-pass", "pass:" + KEY_PASSWORD,
         "--key-pass", "pass:" + KEY_PASSWORD, "--min-sdk-version", "24", "--v4-signing-enabled", "false", "--out", out, aligned])

    print("7/7 checks")
    print(run(["apksigner", "verify", "--verbose", "--min-sdk-version", "24", out]))
    badging = run(["aapt", "dump", "badging", out])
    for wanted in ("package: name='com.lanshare.app'", "sdkVersion:'24'", "targetSdkVersion:'34'", "native-code: 'arm64-v8a'",
                   "launchable-activity: name='com.lanshare.app.MainActivity'"):
        if wanted not in badging:
            sys.exit(f"check failed: {wanted!r} is not in the badging output")
    with zipfile.ZipFile(out) as apk:
        names = set(apk.namelist())
        for needed in ("classes.dex", "AndroidManifest.xml", "resources.arsc", "lib/arm64-v8a/libpython.so",
                       "lib/arm64-v8a/libwget.so", "assets/py/python313.zip", *["assets/py/" + name for name in scripts],
                       "assets/ui/index.html", "assets/ui/app.js", "assets/ui/share.js", "assets/ui/download.js", "assets/ui/style.css",
                       "assets/licenses/NOTICE.txt", "assets/licenses/wget-COPYING.txt"):
            if needed not in names:
                sys.exit(f"check failed: {needed} is missing from the APK")
        bad = apk.testzip()
        if bad:
            sys.exit(f"check failed: corrupt entry {bad}")
    # Android 11 and later refuse to install an app whose resources.arsc is compressed or not 4-byte aligned.
    report = run(["zipalign", "-c", "-v", "4", out])
    if "resources.arsc (OK)" not in report or "Verification successful" not in report:
        sys.exit("check failed: resources.arsc must be stored uncompressed and 4-byte aligned:\n" + report)
    # What a phone has after installing: the phone's own copy code (PyFiles.java) run against this APK.
    # (layout_test.py without --no-run also starts the helpers with the phone's own Python, under qemu.)
    layout = tempfile.mkdtemp(prefix="lanshare-layout-")
    print(run([sys.executable, os.path.join(HERE, "tests", "layout_test.py"), out, "--no-run", "--work",
               os.path.join(layout, "work")]))
    shutil.rmtree(layout, ignore_errors=True)
    print(f"built {out} ({os.path.getsize(out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
