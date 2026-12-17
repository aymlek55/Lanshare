# Ready-made builds

| File | Version | For |
|---|---|---|
| [`LanShare.apk`](LanShare.apk) | 1.1.1 | Android 7.0 or newer, 64-bit ARM. Installs over 1.0.x and 1.1.0 (same signing key). |
| [`LanShare.exe`](LanShare.exe) | 1.1.0 | Windows 10 or 11, 64-bit, no install. The first time you share, it offers to let other devices through Windows Firewall (one administrator prompt). |

Open the file on GitHub and choose *Download raw file*. See the main [README](../README.md) for how to use them.

**Not yet verified on real devices:** the Windows Firewall step, and most of the Android app's Java layer (see the Status section of the README). Version 1.1.0 of the phone app failed on its first real phone with `No module named 'discovery'`; 1.1.1 fixes that.

SHA-256, to check a download:

```
f123ea53d0c7850f8bc77f23a6e92aed1db5909444d46f87c917516b16375bdb  LanShare.apk
0100631e61d34942d6a1730d01b11252989f6edbb391c5921f5ea028e28b2bb3  LanShare.exe
```

These files are built from the source in this repository (`android/build_apk.py` and `windows/build_windows.py`). The APK is signed with a personal key that is not published here.
