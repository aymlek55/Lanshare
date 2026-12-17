"""Windows Firewall: let other devices on the local network reach LanShare.

Windows blocks incoming connections to a program until a firewall rule allows it. The first time a program
listens, Windows asks, but that question is easy to miss, and answering Cancel, or leaving "Public networks"
unticked on a network Windows calls public, quietly blocks everyone except this computer. That is why a share
can work on the computer itself and from nowhere else.

This module looks for our rule and, when asked, adds it: first it removes every rule for the program (a block
rule created by pressing Cancel beats any allow rule), then it allows the program on every kind of network but
only for addresses on the local subnet, never the internet. Windows asks for administrator permission once.
"""

import hashlib
import os
import subprocess
import sys

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ERROR_CANCELLED = 1223  # what Windows reports when the person says No to the permission question


def supported():
    return os.name == "nt"


def program():
    """The program that listens for other devices: the Python this app runs on."""
    return os.path.normpath(os.path.abspath(sys.executable))


def rule_name(path=None):
    """One name per program path, so a new version (which unpacks somewhere else) gets its own rule."""
    path = os.path.normcase(path or program())
    return "LanShare " + hashlib.sha1(path.encode("utf-8", "replace")).hexdigest()[:8]


def _system32():
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")


def status(path=None):
    """'ok' when our rule exists, 'missing' when it does not, 'unknown' when Windows could not be asked.

    Asking needs no administrator rights. netsh says "No rules match" with exit code 1 in every language.
    """
    if not supported():
        return "unknown"
    try:
        done = subprocess.run([os.path.join(_system32(), "netsh.exe"), "advfirewall", "firewall", "show", "rule",
                               "name=" + rule_name(path)], capture_output=True, timeout=15, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return {0: "ok", 1: "missing"}.get(done.returncode, "unknown")


def cmd_parameters(path=None, netsh=None):
    """The command line for cmd.exe that removes old rules for the program and then adds ours.

    cmd strips one pair of outer quotes after /c, so the whole chain is wrapped in an extra pair.
    The result of the chain is the result of its last step, the one that adds the rule.
    """
    path = path or program()
    netsh = netsh or os.path.join(_system32(), "netsh.exe")
    for bad in '%^"!':
        if bad in path:
            raise ValueError(f"the program path contains {bad!r}, which cmd.exe cannot pass on safely")
    steps = []
    if "lanshare" in path.lower():  # only ever clear rules of our own private copy of Python
        steps.append(f'"{netsh}" advfirewall firewall delete rule name=all program="{path}"')
    steps.append(f'"{netsh}" advfirewall firewall add rule name="{rule_name(path)}" dir=in action=allow '
                 f'protocol=TCP program="{path}" enable=yes profile=any remoteip=localsubnet')
    return '/c "' + " & ".join(steps) + '"'


def _run_elevated(file, parameters, timeout):
    """Runs a program with administrator rights and waits for it. Returns (exit_code, error_code)."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                    ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    ole32 = ctypes.WinDLL("ole32")
    initialised = ole32.CoInitializeEx(None, 2) >= 0  # shell verbs are COM based; this thread has no COM yet
    try:
        info = SHELLEXECUTEINFOW()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = 0x40 | 0x100  # keep the process handle, and do not return before the launch is done
        info.lpVerb = "runas"
        info.lpFile = file
        info.lpParameters = parameters
        info.nShow = 0
        if not shell32.ShellExecuteExW(ctypes.byref(info)):
            return None, ctypes.get_last_error()
        try:
            if kernel32.WaitForSingleObject(info.hProcess, int(timeout * 1000)) != 0:
                return None, -1
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
            return code.value, 0
        finally:
            kernel32.CloseHandle(info.hProcess)
    finally:
        if initialised:
            ole32.CoUninitialize()


def allow(path=None, timeout=120):
    """Adds the rule. Returns {"ok": True} or {"ok": False, "cancelled": bool, "message": str}. Blocks.

    Windows shows its permission question; the person may say No, which is reported as `cancelled`.
    """
    path = path or program()
    if not supported():
        return {"ok": False, "cancelled": False, "message": "This is only needed on Windows."}
    try:
        parameters = cmd_parameters(path)
    except ValueError as error:
        return {"ok": False, "cancelled": False, "message": str(error)}
    try:
        code, error = _run_elevated(os.path.join(_system32(), "cmd.exe"), parameters, timeout)
    except (OSError, AttributeError, ValueError) as problem:
        return {"ok": False, "cancelled": False, "message": f"Windows would not run the change: {problem}"}
    if error == ERROR_CANCELLED:
        return {"ok": False, "cancelled": True, "message": "Permission was not given."}
    if code is None:
        return {"ok": False, "cancelled": False, "message": "Windows did not answer in time."}
    if code != 0:
        return {"ok": False, "cancelled": False, "message": f"Windows did not accept the rule (code {code})."}
    return {"ok": True}


def manual_steps(path=None):
    """What to do by hand when the automatic way is not possible."""
    path = path or program()
    return ("To allow it yourself:\n"
            "1. Open Windows Security, then Firewall & network protection.\n"
            "2. Choose Allow an app through firewall, then Change settings.\n"
            "3. Choose Allow another app, Browse, and pick this file:\n"
            f"   {path}\n"
            "4. Tick both Private and Public for it, then OK.\n\n"
            "If you use another security program with its own firewall, allow the same file there.")
