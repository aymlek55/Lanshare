# LanShare

Share files between an Android phone and a Windows PC over your own Wi-Fi or network. Both apps work as a
**server** (share a folder, one file, or several files and folders) and as a **client** (find another device,
browse what it shares and download it with `wget`). Everything stays on your local network.

| File | For | Needs |
|---|---|---|
| `LanShare.apk` | Android phone or tablet | Android 7.0 or newer, 64-bit ARM (nearly every phone since 2017) |
| `LanShare.exe` | Windows PC | Windows 10 or 11, 64-bit. No install; one administrator confirmation the first time you share (see below) |

Ready-made files are in [`downloads/`](downloads/), with their versions and checksums.

This is version 1.1: `LanShare.apk` is 1.1.1 and `LanShare.exe` is 1.1.0. The APK is signed with the same key as
1.0.0, so Android installs it as an update. The EXE unpacks into its own `1.1.0` folder next to the old `1.0.0`
one; delete the old folder whenever you like.

- **1.1.1** (phone app only) fixes 1.1.0, which stopped at *Start sharing* with `ModuleNotFoundError: No module
  named 'discovery'`, and could not scan or download either. The app copied a fixed list of its own files out of
  the APK and `discovery.py` was not on it. It now copies every file it ships, and a test installs the built APK
  with the phone's own copy code and runs the helpers from the result (see Tests).
- **1.1.0** fixed sharing from the PC to the phone (the firewall), added finding and connecting by itself on both
  apps, the search bar in the phone's picker, and the filter on long lists.

## Using it

**Share** (the server): pick a folder, a file, or several, optionally set a PIN, press *Start sharing*. The app
shows its address, such as `192.168.1.23:8000`, but the other device normally finds it without being told.

**Download** (the client): open the Download tab on the other device. It scans your network by itself until it
finds a LanShare that is sharing, then connects and shows its files. If it finds several devices it lists them and
you choose; if one needs a PIN, type it and press *Connect*. Tick what you want (or take everything in the
folder), choose where to save, press *Download*. Existing files are never overwritten, files already there are
skipped, and a stopped download resumes where it left off.

Phone to PC: share on the phone, download on the PC. PC to phone: share on the PC, download on the phone.
Both devices must be on the same network (a phone hotspot works too).

**Search and filter.** On the phone, the picker for what to share has a search bar: it looks in the folder you are
in and below it for names that contain every word you type (any capitals, any language). Ticked results are added
to what you share. Long lists of files to download (in both apps) have a *Filter* box; *Select all* and *Download*
then act only on the files shown, and ticks you made stay while you change the filter.

**How the automatic connection works.** The Download tab tries every address of your own network (for
`192.168.1.20` that is `192.168.1.1` to `192.168.1.254`) on ports 8000 to 8009 and asks each one who it is. It
repeats every few seconds, more slowly the longer nothing turns up, and stops when you connect or leave the tab.
It connects by itself only when it finds exactly one device that needs no PIN, and only until you type or choose
something yourself. A device on a port outside 8000 to 8009, on a different network, or behind Wi-Fi "client
isolation" is not found: type its address in the box under *Or type an address*. The only thing the scan learns
is the device's name and whether it has a PIN; the file list and the files stay behind the PIN.

## First run on Android

1. Open `LanShare.apk`. Android asks you to allow installing from this source; allow it. Play Protect may say
   the developer is unknown: choose *Install anyway*.
2. In LanShare, allow **access to all files** when the Share tab asks (it opens Android's settings page; switch
   it on and go back). Without it Android hides every folder from the app.
3. Allow notifications when asked. Sharing and downloads run as a foreground service, and the notification is
   how Android knows to keep them running with the screen off.
4. If sharing stops when the screen is off, set LanShare's battery use to *Unrestricted* in Android's settings.

## First run on Windows

- Windows SmartScreen may warn that the app is unrecognised (it is not code-signed): *More info*, *Run anyway*.
- Windows blocks other devices from reaching a program until a firewall rule allows it. The pop-up Windows shows
  for that is easy to miss, and Cancel (or leaving "Public networks" unticked) blocks everyone except this
  computer. That is how a share can work on the PC itself and from nowhere else.
  So when you press *Start sharing* for the first time, LanShare checks the firewall and offers to add the rule
  itself. Say yes, then confirm Windows' administrator question once. The rule is called `LanShare` plus a short
  code, covers only LanShare's own copy of Python (`%LOCALAPPDATA%\LanShare\1.1.0\python\pythonw.exe`), inbound
  TCP, on every kind of network, and only for addresses on your own network, never the internet. It also removes
  any older rule for that program, because a *Block* rule made by pressing Cancel beats any *Allow* rule.
- If you say No, or the administrator question is refused, a yellow strip on the Share page warns that other devices
  may not get in and offers *Allow access* to try again. After a failed attempt it also offers *Do it myself*, which
  shows the manual steps (Windows Security, Firewall and network protection, Allow an app through firewall).
  The *Other devices can't connect?* link under the address asks again at any time. Another security program with
  its own firewall needs the same file allowed there.
- To remove LanShare: delete `%LOCALAPPDATA%\LanShare` and `%APPDATA%\LanShare`, and the firewall rule (Windows
  Security, Firewall and network protection, Advanced settings, Inbound Rules, `LanShare ...`, Delete; or in a
  Command Prompt run as administrator:
  `netsh advfirewall firewall delete rule name=all program="C:\Users\YOU\AppData\Local\LanShare\1.1.0\python\pythonw.exe"`).

## Safety

- Traffic is plain HTTP, so use it on networks you trust. A PIN keeps casual visitors out (10 wrong tries locks
  an address for a minute) but is not encryption.
- Only what you picked is shared. Hidden files and links that lead outside the shared folders are left out.
- Downloads from another device are saved under safe names and cannot write outside the folder you chose.

## If something does not work

- *No device found yet*, or *Can't reach that address*: check that *Start sharing* was pressed on the other
  device, that both are on the same network, and that the address is typed exactly as shown. On Windows, allow the
  firewall step above. Guest Wi-Fi and some routers ("AP isolation") block device-to-device traffic; a phone
  hotspot usually does not.
- A PC with VPN or virtual adapters (VirtualBox, VMware, WSL, Hyper-V) has several addresses. The Share page lists
  them with the real network first; the phone's address should start the same way (both `192.168.1.`, say).
- *Wrong PIN* / *Too many wrong PINs*: fix the PIN, or wait a minute.
- On Android, a message such as "Sharing stopped unexpectedly: ..." or "Could not start the sharing helper: ..."
  names the cause. Please pass that exact text on if you report a problem.

## Good to know

- The phone connects by IP address only; the helper programs on Android cannot look up names.
- Names in Arabic or other right-to-left scripts download correctly. The Windows window may draw them with the
  letters in the wrong order, because its toolkit (Tk) has limited support for right-to-left text.
- The Android app is 64-bit ARM only; a 32-bit-only phone cannot install it.

## Status

The Windows program was built and run, and its window driven through full sessions (sharing, finding devices,
connecting, filtering, downloading with the real `wget`), under Wine. The Android app was built and signed; its
Python server, client, network scanner, `wget` and its page were run on an emulated ARM64 CPU and in Chromium
with a stand-in for the phone's Java layer.

Not run on the real thing:

- **Windows Firewall and the administrator question.** Wine has neither. The commands are built and checked for
  form, and the steps around them are tested against a stand-in for Windows, but a real PC may still behave
  differently. That the firewall is why a PC share could not be reached from other devices is inferred from the
  symptoms, not reproduced.
- **Most of the Android Java layer** (services, permissions, notifications, the WebView, the folder search over the
  phone's storage, the helper that runs the network scan) was compiled but has not been run on a real phone or
  emulator, since none was available. The first real run, of 1.1.0, did turn up a bug there (the missing file
  above). The file copying that failed is now tested against the built APK, but expect that more first runs on
  real devices may turn up something.

## Building from source

Everything is plain Python, JavaScript and Java; no Gradle. On Linux:

```
# Windows: needs an unpacked 64-bit Windows CPython with tkinter (python-build-standalone "install_only_stripped"), NSIS 3 (makensis)
python3 windows/build_windows.py --python PATH/python --wget vendor/wget.exe --wget-license third_party/wget-COPYING.txt --out dist

# Android: needs aapt, javac (JDK 21 is fine), dalvik-exchange, zipalign, apksigner, keytool
python3.13 tools/make_stdlib.py PATH/python/lib/python3.13 python313.zip   # the target's pure-Python standard library as one zip of .pyc files
python3 android/build_apk.py --python PATH/python-aarch64-musl-static --wget PATH/wget-aarch64-static \
        --stdlib python313.zip --android-jar PATH/android-34/android.jar --out dist/LanShare.apk
```

The APK is signed with a personal key that `build_apk.py` creates on first use (`android/signing/`, password
`lanshare-personal`). It is not included in the source zip. A build with a different key cannot be installed over
an existing LanShare: uninstall the old one first. The Windows build unpacks into a folder named after
`VERSION` in `windows/build_windows.py` and `windows/lanshare.nsi`; raise it with every change, or an old copy
that is already unpacked keeps running.

Tests:

```
python3 tests/e2e.py --wget $(which wget)    # server, client and real wget end to end
python3 tests/discovery_test.py              # the network scanner, on a pretend network of 127.0.0.x addresses
python3 android/tests/ui_test.py OUTDIR      # the phone page in Chromium against the real Python; needs
                                             # pip install playwright and its Chromium. LS_UI_ONLY=main,finding,search,smoke
                                             # runs only some parts
python3 android/tests/layout_test.py LanShare.apk
                                             # what a phone has after installing the APK, made by the phone's own
                                             # copy code (PyFiles.java, run on desktop Java); then starts sharing,
                                             # scanning, browsing and downloading from that folder with the phone's
                                             # own ARM64 Python and wget under qemu-aarch64-static (skipped without
                                             # it). build_apk.py runs the copying part on every build.
tests/ui_harness.py                          # drives the Windows window (see its header)
```

Layout: `common/` shared server, client and network scanner (`server.py`, `client.py`, `discovery.py`); `windows/`
the Tk app (`lanshare_ui/`, with `firewall.py`) and installer script; `android/` the Java app, its page
(`assets/ui`) and build script; `tools/`, `tests/`, `third_party/`.

## Licenses

LanShare bundles CPython (PSF License) and GNU Wget 1.21.4 (GPL-3.0-or-later), unmodified. The wget source
(Ubuntu `wget 1.21.4-1ubuntu4.5`), the build options and the license text are in `third_party/` and in
`android/NOTICE.txt`; the Windows build writes its own `NOTICE.txt` next to the program.
