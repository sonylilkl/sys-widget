"""Per-user Windows startup registration, shared by the CLI and menu."""

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
AUTOSTART_NAME = "SysWidget"


def autostart_command() -> str:
    """Launch the installed executable or the source entry point at login."""
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{exe}"'
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        exe = pythonw
    return f'"{exe}" "{Path(__file__).resolve().parents[1] / "widget.py"}"'


def _approved_disabled(name: str) -> bool:
    """True if the entry was switched off in Task Manager -> Startup apps."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_READ) as key:
            data, _typ = winreg.QueryValueEx(key, name)
        return isinstance(data, (bytes, bytearray)) and len(data) > 0 and bool(data[0] & 1)
    except Exception:
        return False


def autostart_enabled() -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _typ = winreg.QueryValueEx(key, AUTOSTART_NAME)
    except Exception:
        return False
    if str(value).strip().casefold() != autostart_command().casefold():
        return False
    return not _approved_disabled(AUTOSTART_NAME)


def set_autostart(enabled: bool) -> bool:
    import winreg

    command = autostart_command()
    # Remove a stale "disabled" flag from Task Manager so a re-enabled entry really starts.
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, AUTOSTART_NAME)
    except Exception:
        pass
    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, command)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, AUTOSTART_NAME)
        except FileNotFoundError:
            pass
    return autostart_enabled()
