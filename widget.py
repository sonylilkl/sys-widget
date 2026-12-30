#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Minimal frameless desktop widget for Windows: clock + live PC usage.

Pure desktop app: no browser, no local HTTP server. A single borderless
per-pixel-alpha layered window is drawn with Pillow and updated in place.

Drag anywhere to move. Right click for the small menu (always on top / exit).
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

from sys_widget.diagnostics import STATE_DIR, log
from sys_widget.startup import autostart_command, autostart_enabled, set_autostart
from sys_widget.themes import DEFAULT_THEME as DEFAULT_THEME
from sys_widget.themes import THEME_ORDER, THEMES, resolve_theme

BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
# Existing source installations may still have the original offline packages.
if not getattr(sys, "frozen", False) and sys.prefix == sys.base_prefix and (BASE / "vendor").is_dir():
    sys.path.insert(0, str(BASE / "vendor"))

try:
    from sys_widget.metrics import HISTORY_LEN, Collector, clamp
    from sys_widget.render import (
        FONT_DIR,
        PAD_L,
        PAD_T,
        PANEL_H,
        PANEL_W,
        Renderer,
        make_preview_background,
    )
    from sys_widget.render import IR as IR
    from sys_widget.render import Y_DIV1 as Y_DIV1
    from sys_widget.render import Image as Image
except ImportError as exc:
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None

APP_NAME = "sys-widget"
WINDOW_CLASS = "SysWidgetMinimal"
WINDOW_TITLE = "sys"
MUTEX_NAME = "Local\\SysWidgetMinimal_v1"
STATE_FILE = STATE_DIR / "state.json"


def fatal(message: str) -> None:
    log("FATAL: " + message)
    try:
        ctypes.windll.user32.MessageBoxW(None, message, "sys", 0x10)
    except Exception:
        pass
    raise SystemExit(1)


def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except Exception:
        pass


def reset_saved_position() -> None:
    """Forget saved position and pinned state but keep the selected theme."""
    data = load_state()
    for key in ("x", "y", "pinned"):
        data.pop(key, None)
    save_state(data)


# ---------------------------------------------------------------------------
# autostart at Windows login (per-user, no admin rights required)
# ---------------------------------------------------------------------------
def _say(text: str = "") -> None:
    try:
        if sys.stdout is not None:
            print(text, flush=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Win32 layered window
# ---------------------------------------------------------------------------
IS_WINDOWS = os.name == "nt"
LRESULT = ctypes.c_ssize_t

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:  # pragma: no cover
    user32 = gdi32 = kernel32 = None

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_TIMER = 0x0113
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONUP = 0x0205
WM_NCLBUTTONDOWN = 0x00A1
WM_NULL = 0x0000
HTCAPTION = 2
SW_SHOWNOACTIVATE = 4
SW_SHOWNORMAL = 1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
ULW_ALPHA = 2
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
SPI_GETWORKAREA = 0x0030
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
MF_STRING = 0x0000
MF_CHECKED = 0x0008
MF_POPUP = 0x0010
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
IDM_PIN = 1
IDM_EXIT = 2
IDM_AUTOSTART = 3
IDM_RESET_POS = 4
IDM_OPEN_FOLDER = 5
IDM_THEME_BASE = 100
TIMER_ID = 1


def theme_for_cmd(cmd: int) -> str | None:
    """Theme id for a popup-menu command, or None when cmd is not a theme item."""
    idx = cmd - IDM_THEME_BASE
    if 0 <= idx < len(THEME_ORDER):
        return THEME_ORDER[idx]
    return None


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wt.HDC),
        ("fErase", wt.BOOL),
        ("rcPaint", wt.RECT),
        ("fRestore", wt.BOOL),
        ("fIncUpdate", wt.BOOL),
        ("rgbReserved", ctypes.c_ubyte * 32),
    ]


WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

if IS_WINDOWS:
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wt.ATOM
    user32.CreateWindowExW.argtypes = [
        wt.DWORD,
        wt.LPCWSTR,
        wt.LPCWSTR,
        wt.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wt.HWND,
        wt.HMENU,
        wt.HINSTANCE,
        wt.LPVOID,
    ]
    user32.CreateWindowExW.restype = wt.HWND
    user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    user32.LoadCursorW.restype = wt.HANDLE
    user32.UpdateLayeredWindow.argtypes = [
        wt.HWND,
        wt.HDC,
        ctypes.POINTER(wt.POINT),
        ctypes.POINTER(wt.SIZE),
        wt.HDC,
        ctypes.POINTER(wt.POINT),
        wt.COLORREF,
        ctypes.POINTER(BLENDFUNCTION),
        wt.DWORD,
    ]
    user32.UpdateLayeredWindow.restype = wt.BOOL
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.SetWindowPos.argtypes = [
        wt.HWND,
        wt.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wt.UINT,
    ]
    user32.SetWindowPos.restype = wt.BOOL
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetWindowRect.restype = wt.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.TranslateMessage.restype = wt.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    user32.KillTimer.restype = wt.BOOL
    user32.ReleaseCapture.argtypes = []
    user32.ReleaseCapture.restype = wt.BOOL
    user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.SendMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    user32.GetCursorPos.restype = wt.BOOL
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wt.HMENU
    user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    user32.AppendMenuW.restype = wt.BOOL
    user32.TrackPopupMenu.argtypes = [
        wt.HMENU,
        wt.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wt.HWND,
        ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [wt.HMENU]
    user32.DestroyMenu.restype = wt.BOOL
    user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.BeginPaint.restype = wt.HDC
    user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.EndPaint.restype = wt.BOOL
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowW.restype = wt.HWND
    user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.DestroyWindow.restype = wt.BOOL
    user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
    user32.SystemParametersInfoW.restype = wt.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.GetDC.argtypes = [wt.HWND]
    user32.GetDC.restype = wt.HDC
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.GetDpiForSystem.argtypes = []
    user32.GetDpiForSystem.restype = wt.UINT
    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateDIBSection.argtypes = [
        wt.HDC,
        ctypes.POINTER(BITMAPINFOHEADER),
        wt.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wt.HANDLE,
        wt.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
    gdi32.SelectObject.restype = wt.HANDLE
    gdi32.DeleteObject.argtypes = [wt.HANDLE]
    gdi32.DeleteObject.restype = wt.BOOL
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.DeleteDC.restype = wt.BOOL
    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HINSTANCE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    kernel32.CreateMutexW.restype = wt.HANDLE


def enable_dpi_awareness() -> float:
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass
    try:
        dpi = int(user32.GetDpiForSystem())
    except Exception:
        dpi = 96
    if dpi < 72 or dpi > 480:
        dpi = 96
    return dpi / 96.0


class WidgetApp:
    def __init__(self, renderer: Renderer, collector: Collector, state: dict) -> None:
        self.renderer = renderer
        self.collector = collector
        self.theme_id = renderer.theme_id
        self.hwnd = None
        self.pinned = bool(state.get("pinned", True))
        self.dragging = False
        self.menu_open = False
        self.last_second = -1
        self.last_version = -1
        self._wndproc_ref = WNDPROC(self._wndproc)
        self.x = 0
        self.y = 0
        self._place_from_state(state)

    # -- position ----------------------------------------------------------
    def _default_position(self) -> tuple[int, int]:
        rect = wt.RECT()
        margin = int(round(4 * self.renderer.s))
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            # window origin -> visible panel sits 28 px from the right, 24 px from the top
            return rect.right - self.renderer.w_px - margin, rect.top + margin
        return 0, 0

    def _place_from_state(self, state: dict) -> None:
        x, y = state.get("x"), state.get("y")
        ok = isinstance(x, (int, float)) and isinstance(y, (int, float))
        if ok:
            vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
            vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
            xi, yi = int(x), int(y)
            # require at least the visible panel to be reachable on the virtual desktop
            px = xi + int(round(PAD_L * self.renderer.s))
            py = yi + int(round(PAD_T * self.renderer.s))
            pw = int(round(PANEL_W * self.renderer.s))
            ph = int(round(PANEL_H * self.renderer.s))
            ok = px >= vx and py >= vy and px + pw <= vx + vw and py + ph <= vy + vh
        if not ok:
            xi, yi = self._default_position()
        self.x, self.y = int(xi), int(yi)

    def _save_state(self) -> None:
        save_state(
            {"x": int(self.x), "y": int(self.y), "pinned": bool(self.pinned), "theme": self.theme_id}
        )

    def set_theme(self, theme_id: str) -> None:
        if not isinstance(theme_id, str) or theme_id not in THEMES:
            return
        self.theme_id = self.renderer.set_theme(theme_id)
        self._save_state()
        self.refresh(force=True)

    # -- window management -------------------------------------------------
    def create(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, 32512)  # IDC_ARROW
        wc.hbrBackground = None
        wc.lpszClassName = WINDOW_CLASS
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error()
            if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                raise OSError(f"RegisterClassExW failed ({err})")
        ex_style = WS_EX_LAYERED | WS_EX_TOOLWINDOW | (WS_EX_TOPMOST if self.pinned else 0)
        hwnd = user32.CreateWindowExW(
            ex_style,
            WINDOW_CLASS,
            WINDOW_TITLE,
            WS_POPUP,
            self.x,
            self.y,
            self.renderer.w_px,
            self.renderer.h_px,
            None,
            None,
            hinst,
            None,
        )
        if not hwnd:
            raise OSError(f"CreateWindowExW failed ({ctypes.get_last_error()})")
        self.hwnd = hwnd
        user32.SetTimer(hwnd, TIMER_ID, 200, None)

    def _layered_update(self, pixels: bytes) -> None:
        hwnd = self.hwnd
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = self.renderer.w_px, self.renderer.h_px
        hdc_screen = user32.GetDC(None)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_screen, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp:
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(None, hdc_screen)
            return
        old = gdi32.SelectObject(hdc_mem, hbmp)
        ctypes.memmove(bits, pixels, min(len(pixels), w * h * 4))
        pt_dst = wt.POINT(r.left, r.top)
        sz = wt.SIZE(w, h)
        pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(
            hwnd,
            hdc_screen,
            ctypes.byref(pt_dst),
            ctypes.byref(sz),
            hdc_mem,
            ctypes.byref(pt_src),
            0,
            ctypes.byref(blend),
            ULW_ALPHA,
        )
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)

    def refresh(self, force: bool = False) -> None:
        if not self.hwnd:
            return
        now = datetime.now()
        # One frame per second keeps the clock exact and the CPU cost tiny.
        if not force and now.second == self.last_second:
            return
        self.last_second = now.second
        snap = self.collector.snapshot()
        self.last_version = snap.get("version")
        pixels = self.renderer.frame_bgra(snap, now)
        self._layered_update(pixels)

    def set_pinned(self, pinned: bool) -> None:
        if not self.hwnd:
            return
        after = wt.HWND(HWND_TOPMOST if pinned else HWND_NOTOPMOST)
        for _ in range(2):
            user32.SetWindowPos(self.hwnd, after, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            self.pinned = bool(pinned)
            if self._is_topmost() == bool(pinned):
                break
        self._save_state()

    def _is_topmost(self) -> bool:
        try:
            return bool(user32.GetWindowLongW(self.hwnd, -20) & WS_EX_TOPMOST)
        except Exception:
            return False

    def show(self) -> None:
        self.last_second = -1
        self.last_version = -1
        self.refresh(force=True)
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        after = wt.HWND(HWND_TOPMOST if self.pinned else HWND_NOTOPMOST)
        user32.SetWindowPos(self.hwnd, after, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    # -- menu --------------------------------------------------------------
    def _toggle_autostart(self) -> None:
        try:
            new_state = set_autostart(not autostart_enabled())
            log(f"autostart={'on' if new_state else 'off'} cmd={autostart_command()}")
        except Exception:
            log("autostart error: " + traceback.format_exc())

    def _reset_position(self) -> None:
        if not self.hwnd:
            return
        x, y = self._default_position()
        self.x, self.y = int(x), int(y)
        user32.SetWindowPos(
            self.hwnd,
            None,
            self.x,
            self.y,
            0,
            0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        )
        self._save_state()
        self.refresh(force=True)

    def _open_folder(self) -> None:
        try:
            os.startfile(BASE)
        except Exception:
            log("open folder error: " + traceback.format_exc())

    def _show_menu(self) -> None:
        if self.menu_open:
            return
        self.menu_open = True
        try:
            auto_on = autostart_enabled()
            hmenu = user32.CreatePopupMenu()
            pin_flags = MF_STRING | (MF_CHECKED if self.pinned else 0)
            auto_flags = MF_STRING | (MF_CHECKED if auto_on else 0)
            # Same items, order and wording as the AirPods widget menu.
            user32.AppendMenuW(hmenu, pin_flags, IDM_PIN, "Поверх всех окон")
            user32.AppendMenuW(hmenu, auto_flags, IDM_AUTOSTART, "Автозапуск при входе")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            theme_menu = user32.CreatePopupMenu()
            for idx, tid in enumerate(THEME_ORDER):
                flags = MF_STRING | (MF_CHECKED if tid == self.theme_id else 0)
                user32.AppendMenuW(theme_menu, flags, IDM_THEME_BASE + idx, THEMES[tid]["title"])
            user32.AppendMenuW(hmenu, MF_POPUP, theme_menu, "Тема")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, IDM_RESET_POS, "Сбросить позицию")
            user32.AppendMenuW(hmenu, MF_STRING, IDM_OPEN_FOLDER, "Открыть папку виджета")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, IDM_EXIT, "Закрыть")
            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self.hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, self.hwnd, None
            )
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
            user32.DestroyMenu(hmenu)
            theme = theme_for_cmd(cmd)
            if theme is not None:
                self.set_theme(theme)
            elif cmd == IDM_PIN:
                self.set_pinned(not self.pinned)
            elif cmd == IDM_AUTOSTART:
                self._toggle_autostart()
            elif cmd == IDM_RESET_POS:
                self._reset_position()
            elif cmd == IDM_OPEN_FOLDER:
                self._open_folder()
            elif cmd == IDM_EXIT:
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        finally:
            self.menu_open = False

    # -- window procedure --------------------------------------------------
    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TIMER:
                if not self.dragging:
                    self.refresh()
                return 0
            if msg == WM_LBUTTONDOWN:
                user32.ReleaseCapture()
                self.dragging = True
                try:
                    user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, 0)
                finally:
                    self.dragging = False
                    r = wt.RECT()
                    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
                        self.x, self.y = r.left, r.top
                    self._save_state()
                    self.refresh(force=True)
                return 0
            if msg == WM_RBUTTONUP:
                self._show_menu()
                return 0
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                user32.BeginPaint(hwnd, ctypes.byref(ps))
                user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_CLOSE:
                log("WM_CLOSE")
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                log("WM_DESTROY")
                user32.KillTimer(hwnd, TIMER_ID)
                self._save_state()
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log("wndproc error: " + traceback.format_exc())
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def bring_existing_to_front() -> None:
    hwnd = user32.FindWindowW(WINDOW_CLASS, None)
    if hwnd:
        user32.ShowWindow(hwnd, SW_SHOWNORMAL)
        user32.SetForegroundWindow(hwnd)


def acquire_single_instance():
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True, None
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False, handle
    return True, handle


def demo_snapshot() -> dict:
    hist = []
    for i in range(HISTORY_LEN):
        t = i / HISTORY_LEN
        hist.append(
            round(clamp(22 + 14 * (0.5 + 0.5 * (1 if int(t * 11) % 2 else -1)) * (0.4 + 0.4 * t)), 1)
        )
    return {
        "version": 1,
        "ts": time.time(),
        "uptime": 54321.0,
        "cpu": {"percent": 23.0, "history": hist},
        "mem": {"percent": 74.0, "used_gb": 11.9, "total_gb": 15.9},
        "gpu": {"percent": 8.0, "mem_used_mb": 2048, "mem_total_mb": 6144, "temp_c": 51},
        "disk": {"drive": "C:", "percent": 79.0},
        "net": {"down_bps": 18400.0, "up_bps": 5100.0},
    }


def run_preview(path: str, theme_id: str | None = None) -> int:
    if theme_id is None:
        theme_id = load_state().get("theme")
    theme_id = resolve_theme(theme_id)
    scale = 1.0
    renderer = Renderer(scale, theme_id)
    collector = Collector()
    collector.start()
    collector.ready.wait(timeout=5.0)
    snap = collector.snapshot()
    collector.stop_event.set()
    if not snap.get("version"):
        snap = demo_snapshot()
    frame = renderer.preview(snap, datetime.now())
    bg = make_preview_background(620, 480, THEMES[theme_id]["preview_bg"])
    bg.alpha_composite(frame, (110, 50))
    bg.convert("RGB").save(path)
    _say(f"preview saved: {path} ({bg.width}x{bg.height}) theme={renderer.theme_id}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Minimal frameless clock + PC usage widget")
    parser.add_argument("--self-test", action="store_true", help="check the packaged renderer and exit")
    parser.add_argument("--preview", metavar="PNG", help="render a preview image and exit (no window)")
    parser.add_argument(
        "--theme",
        choices=THEME_ORDER,
        help="theme for --preview, or the startup theme when launched without --preview",
    )
    parser.add_argument(
        "--reset-position",
        action="store_true",
        help="forget saved position and pinned state (keeps the theme)",
    )
    parser.add_argument(
        "--autostart",
        choices=("on", "off", "status"),
        help="turn autostart at Windows login on/off, or print its state, then exit",
    )
    args = parser.parse_args()

    if _IMPORT_ERROR is not None:
        fatal(f"Не удалось загрузить зависимости. Установите requirements.txt.\n{_IMPORT_ERROR}")

    if args.self_test:
        r = Renderer()
        frame = r.frame_bgra(demo_snapshot(), datetime.now())
        if len(frame) != r.w_px * r.h_px * 4 or not IS_WINDOWS:
            raise RuntimeError("Renderer self-test failed")
        return 0

    if args.autostart:
        if args.autostart == "status":
            _say("autostart: " + ("on" if autostart_enabled() else "off"))
        else:
            try:
                state_now = set_autostart(args.autostart == "on")
            except Exception as exc:
                _say(f"autostart error: {exc}")
                return 1
            _say("autostart: " + ("on" if state_now else "off"))
        _say("command: " + autostart_command())
        return 0

    if args.preview:
        return run_preview(args.preview, args.theme)

    if not IS_WINDOWS:
        fatal("Виджет рассчитан на Windows.")
        return 1

    if not FONT_DIR.joinpath("JetBrainsMono-Medium.ttf").exists():
        fatal("Не найдены шрифты в assets/fonts.")
        return 1

    first, mutex = acquire_single_instance()
    if not first:
        bring_existing_to_front()
        return 0

    if args.reset_position:
        reset_saved_position()

    log(f"start pid={os.getpid()} via={Path(sys.executable).name}")
    try:
        scale = enable_dpi_awareness()
        state = load_state()
        if args.theme:
            state["theme"] = args.theme
        renderer = Renderer(scale, resolve_theme(state.get("theme")))
        collector = Collector()
        collector.start()
        collector.ready.wait(timeout=3.0)
        app = WidgetApp(renderer, collector, state)
        app.create()
        app.show()
        r = wt.RECT()
        user32.GetWindowRect(app.hwnd, ctypes.byref(r))
        log(
            f"shown hwnd={app.hwnd} rect=({r.left},{r.top},{r.right - r.left},{r.bottom - r.top}) pinned={app.pinned} scale={scale:.2f}"
        )
        msg = wt.MSG()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == 0 or ret == -1:
                log(f"message loop ended ret={ret}")
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        collector.stop_event.set()
        return 0
    except Exception:
        log("fatal: " + traceback.format_exc())
        fatal("Виджет не смог запуститься:\n" + traceback.format_exc(limit=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
