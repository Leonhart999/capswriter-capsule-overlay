# coding: utf-8
"""
Floating capsule overlay for CapsWriter-Offline using Win32 UpdateLayeredWindow + Pillow.

Renders a per-pixel alpha, 2x supersampled, non-focus-stealing, click-through
floating pill above the Windows taskbar with a logarithmic dB audio waveform,
animated starburst indicator, and quasi-streaming live transcript preview.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import os
import queue
import re
import threading
import time
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    from config_client import ClientConfig as Config
except Exception:
    Config = None

try:
    from core.logger import get_logger
    logger = get_logger("client.overlay")
except Exception:
    import logging
    logger = logging.getLogger("client.overlay")

# ---------------------------------------------------------------------------
# Win32 constants & structures (64-bit safe)
# ---------------------------------------------------------------------------

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = ctypes.c_void_p(-1)
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0
SPI_GETWORKAREA = 0x0030
PM_REMOVE = 0x0001
WM_DESTROY = 0x0002

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t

WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM
)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


_user32 = ctypes.windll.user32
_gdi32 = ctypes.windll.gdi32
_kernel32 = ctypes.windll.kernel32

_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE

_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
_user32.DefWindowProcW.restype = LRESULT

_user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
_user32.RegisterClassExW.restype = wintypes.ATOM

_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
_user32.CreateWindowExW.restype = wintypes.HWND

_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL

_user32.SetWindowPos.argtypes = [
    wintypes.HWND, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
_user32.SetWindowPos.restype = wintypes.BOOL

_user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
    wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
]
_user32.UpdateLayeredWindow.restype = wintypes.BOOL

_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC

_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.ReleaseDC.restype = ctypes.c_int

_user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND,
    wintypes.UINT, wintypes.UINT, wintypes.UINT,
]
_user32.PeekMessageW.restype = wintypes.BOOL

_user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]

_user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT
]
_user32.SystemParametersInfoW.restype = wintypes.BOOL

_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC

_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.DeleteDC.restype = wintypes.BOOL

_gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
_gdi32.CreateDIBSection.restype = wintypes.HBITMAP

_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ

_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteObject.restype = wintypes.BOOL

try:
    _user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    _user32.GetDpiForWindow.restype = wintypes.UINT
    _HAS_DPI_FOR_WINDOW = True
except AttributeError:
    _HAS_DPI_FOR_WINDOW = False


# ---------------------------------------------------------------------------
# Visual theme, icon geometry & font helpers
# ---------------------------------------------------------------------------

_BG_COLOR = (22, 22, 26, 240)          # Warm obsidian
_BORDER_COLOR = (255, 255, 255, 34)    # Subtle glass hairline
_ACCENT_COLOR = (217, 119, 87)         # Warm terracotta
_DONE_COLOR = (52, 211, 153)           # Emerald checkmark
_TEXT_PRIMARY = (244, 244, 245, 255)   # Crisp off-white
_TEXT_MUTED = (161, 161, 170, 230)     # Muted timer text
_DIVIDER_COLOR = (255, 255, 255, 36)

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
]


def _build_default_starburst() -> list[tuple[float, float]]:
    """Build an original 12-ray tapered organic starburst normalized to [-1, 1]."""
    n_rays = 12
    # Slightly varied lengths and angular offsets for an organic hand-drawn feel
    lengths = [1.00, 0.86, 0.96, 0.82, 0.98, 0.88, 1.00, 0.84, 0.95, 0.85, 0.97, 0.83]
    angle_jitter = [0.00, 0.05, -0.04, 0.03, -0.05, 0.04, 0.00, -0.04, 0.05, -0.03, 0.04, -0.05]
    pts: list[tuple[float, float]] = []
    inner_r = 0.24
    for i in range(n_rays):
        base_a = (2.0 * math.pi * i) / n_rays + angle_jitter[i]
        next_a = (2.0 * math.pi * (i + 1)) / n_rays + angle_jitter[(i + 1) % n_rays]
        r_tip = lengths[i]
        tip_half_w = 0.072 if (i % 2 == 0) else 0.062

        # Tapered ray: left base -> left tip shoulder -> tip -> right tip shoulder -> valley
        a_l = base_a - tip_half_w
        a_r = base_a + tip_half_w
        valley_a = base_a + (next_a - base_a) * 0.5
        if valley_a < base_a:
            valley_a += math.pi

        pts.append((math.cos(a_l) * (r_tip * 0.94), math.sin(a_l) * (r_tip * 0.94)))
        pts.append((math.cos(base_a) * r_tip, math.sin(base_a) * r_tip))
        pts.append((math.cos(a_r) * (r_tip * 0.94), math.sin(a_r) * (r_tip * 0.94)))
        pts.append((math.cos(valley_a) * inner_r, math.sin(valley_a) * inner_r))
    return pts


def parse_svg_polygon(path_d: str) -> list[tuple[float, float]]:
    """Parse a polyline-like SVG path (M/L/l/H/h/V/v/a/z) into normalized [-1, 1] points."""
    tokens = re.findall(r"[A-Za-z]|[-+]?(?:\d*\.\d+|\d+)", path_d)
    pts: list[tuple[float, float]] = []
    cx, cy = 0.0, 0.0
    cmd = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("z", "Z"):
                continue
        if cmd == "M":
            cx, cy = float(tokens[i]), float(tokens[i + 1])
            pts.append((cx, cy))
            i += 2
            cmd = "L"
        elif cmd == "L":
            cx, cy = float(tokens[i]), float(tokens[i + 1])
            pts.append((cx, cy))
            i += 2
        elif cmd == "l":
            cx += float(tokens[i])
            cy += float(tokens[i + 1])
            pts.append((cx, cy))
            i += 2
        elif cmd == "H":
            cx = float(tokens[i])
            pts.append((cx, cy))
            i += 1
        elif cmd == "h":
            cx += float(tokens[i])
            pts.append((cx, cy))
            i += 1
        elif cmd == "V":
            cy = float(tokens[i])
            pts.append((cx, cy))
            i += 1
        elif cmd == "v":
            cy += float(tokens[i])
            pts.append((cx, cy))
            i += 1
        elif cmd == "a":
            flag_tok = tokens[i + 3]
            if len(flag_tok) >= 2 and flag_tok[0] in "01" and flag_tok[1] in "01":
                if len(flag_tok) == 2:
                    dx = float(tokens[i + 4])
                    dy = float(tokens[i + 5])
                    i += 6
                else:
                    dx = float(flag_tok[2:])
                    dy = float(tokens[i + 4])
                    i += 5
            else:
                dx = float(tokens[i + 5])
                dy = float(tokens[i + 6])
                i += 7
            cx += dx
            cy += dy
            pts.append((cx, cy))
        else:
            i += 1

    if not pts:
        return []
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    mid_x = (min(xs) + max(xs)) * 0.5
    mid_y = (min(ys) + max(ys)) * 0.5
    half_span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6) * 0.5
    return [((x - mid_x) / half_span, (y - mid_y) / half_span) for x, y in pts]


def load_icon_polygon(svg_path: str = "") -> list[tuple[float, float]]:
    """Load a custom local SVG icon if configured, otherwise return the built-in starburst."""
    if svg_path and os.path.isfile(svg_path):
        try:
            content = open(svg_path, encoding="utf-8").read()
            match = re.search(r'<path[^>]*\bd="([^"]+)"', content)
            if match:
                pts = parse_svg_polygon(match.group(1))
                if len(pts) >= 3:
                    return pts
        except Exception as e:
            logger.debug(f"Failed to load custom overlay SVG '{svg_path}': {e}")
    return _build_default_starburst()


def _load_font(px_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, px_size)
            except Exception:
                continue
    return ImageFont.load_default()


def _truncate_tail(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
) -> str:
    """Keep the tail of streaming text so the latest spoken words stay visible."""
    if not text:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    budget = max_width - draw.textlength(ellipsis, font=font)
    if budget <= 0:
        return ellipsis
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi) // 2
        if draw.textlength(text[mid:], font=font) <= budget:
            hi = mid
        else:
            lo = mid + 1
    return ellipsis + text[lo:]


def _truncate_head(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
) -> str:
    """Keep the beginning of final text when showing done confirmation."""
    if not text:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    budget = max_width - draw.textlength(ellipsis, font=font)
    if budget <= 0:
        return ellipsis
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid], font=font) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis


# ---------------------------------------------------------------------------
# Overlay controller
# ---------------------------------------------------------------------------

class RecordingOverlay:
    """Thread-safe singleton floating capsule overlay."""

    _instance: Optional[RecordingOverlay] = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs) -> RecordingOverlay:
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self, start_thread: bool = True) -> None:
        if self._initialized:
            return
        self._initialized = True

        self._queue: queue.Queue = queue.Queue()
        self._hwnd: Optional[int] = None
        self._wndproc_ref = None
        self._dpi_scale: float = 1.0

        self._mode: str = "hidden"  # hidden | recording | recognizing | done
        self._visible: bool = False
        self._alpha: float = 0.0
        self._target_alpha: float = 0.0

        self._start_time: float = 0.0
        self._done_until: float = 0.0
        self._preview_text: str = ""
        self._final_text: str = ""
        self._target_rms: float = 0.0
        self._smooth_rms: float = 0.0
        self._peak_db: float = -30.0
        self._bars: list[float] = [0.16] * 9

        self._session_id: int = 0
        self._active_session_id: int = 0

        svg_path = getattr(Config, "overlay_icon_svg", "") if Config else ""
        self._icon_pts = load_icon_polygon(svg_path)

        self._font_text = None
        self._font_timer = None

        if start_thread:
            self._thread = threading.Thread(
                target=self._run_loop,
                daemon=True,
                name="RecordingOverlayThread",
            )
            self._thread.start()

    # ------------------------------------------------------------------
    # Public thread-safe API
    # ------------------------------------------------------------------

    def start_recording(self) -> int:
        self._session_id += 1
        sid = self._session_id
        self._active_session_id = sid
        self._queue.put(("start", sid, time.monotonic()))
        return sid

    def update_level(self, rms: float) -> None:
        self._queue.put(("level", float(rms)))

    def update_preview(self, session_id: int, text: str) -> None:
        if session_id != self._active_session_id:
            return
        self._queue.put(("preview", session_id, text.strip()))

    def set_recognizing(self, session_id: int) -> None:
        if session_id != self._active_session_id:
            return
        self._queue.put(("recognizing", session_id))

    def show_final(self, text: str, duration_ms: int = 1100) -> None:
        self._queue.put(("done", text.strip(), duration_ms))

    def hide(self) -> None:
        self._active_session_id = -1
        self._queue.put(("hide",))

    # ------------------------------------------------------------------
    # Win32 window creation & event loop
    # ------------------------------------------------------------------

    def _create_window(self) -> Optional[int]:
        hinstance = _kernel32.GetModuleHandleW(None)
        class_name = f"CapsWriterCapsuleOverlay_{os.getpid()}"

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_DESTROY:
                return 0
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = class_name
        _user32.RegisterClassExW(ctypes.byref(wc))

        ex_style = (
            WS_EX_LAYERED
            | WS_EX_TRANSPARENT
            | WS_EX_TOOLWINDOW
            | WS_EX_TOPMOST
            | WS_EX_NOACTIVATE
        )
        hwnd = _user32.CreateWindowExW(
            ex_style,
            class_name,
            "CapsWriterOverlay",
            WS_POPUP,
            0, 0, 1, 1,
            None, None, hinstance, None,
        )
        if not hwnd:
            return None

        if _HAS_DPI_FOR_WINDOW:
            try:
                dpi = _user32.GetDpiForWindow(hwnd)
                if dpi > 0:
                    self._dpi_scale = dpi / 96.0
            except Exception:
                self._dpi_scale = 1.0

        return hwnd

    def _pump_win32_messages(self) -> None:
        msg = wintypes.MSG()
        while _user32.PeekMessageW(ctypes.byref(msg), self._hwnd, 0, 0, PM_REMOVE):
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

    def _get_work_area(self) -> tuple[int, int, int, int]:
        rect = wintypes.RECT()
        if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
        return 0, 0, 1920, 1040

    def _ensure_fonts(self) -> None:
        if self._font_text is None or self._font_timer is None:
            ss = 2
            s = self._dpi_scale
            self._font_text = _load_font(max(14, int(round(13.5 * s * ss))))
            self._font_timer = _load_font(max(12, int(round(11.5 * s * ss))))

    def _run_loop(self) -> None:
        try:
            self._hwnd = self._create_window()
            if not self._hwnd:
                logger.warning("Failed to create capsule overlay window")
                return

            self._ensure_fonts()

            last_tick = time.monotonic()
            while True:
                self._pump_win32_messages()
                self._drain_events()

                now = time.monotonic()
                dt = min(0.08, max(0.005, now - last_tick))
                last_tick = now

                if self._mode == "done" and now >= self._done_until:
                    self._target_alpha = 0.0

                if self._target_alpha > self._alpha:
                    self._alpha = min(self._target_alpha, self._alpha + dt * 9.0)
                elif self._target_alpha < self._alpha:
                    self._alpha = max(self._target_alpha, self._alpha - dt * 5.5)

                if self._alpha <= 0.01 and self._target_alpha == 0.0:
                    if self._visible:
                        _user32.ShowWindow(self._hwnd, SW_HIDE)
                        self._visible = False
                    self._mode = "hidden"
                    time.sleep(0.04)
                    continue

                if self._mode == "recording":
                    db = 20.0 * math.log10(max(self._target_rms, 1e-6))
                    if db > self._peak_db:
                        self._peak_db = db
                    else:
                        self._peak_db += (-30.0 - self._peak_db) * min(1.0, dt * 0.6)
                    floor_db = -62.0
                    span_db = max(18.0, self._peak_db - floor_db)
                    norm = min(1.0, max(0.0, (db - floor_db) / span_db))
                    norm = norm ** 0.85

                    rate = 24.0 if norm > self._smooth_rms else 8.5
                    self._smooth_rms += (norm - self._smooth_rms) * min(1.0, dt * rate)
                    self._target_rms *= max(0.0, 1.0 - dt * 10.0)

                    t = now - self._start_time
                    n_bars = len(self._bars)
                    for i in range(n_bars):
                        pos = (i / (n_bars - 1)) * 2.0 - 1.0
                        envelope = math.exp(-1.25 * pos * pos)
                        wave = 0.68 + 0.32 * math.sin(t * 10.5 + i * 0.95)
                        target_h = 0.14 + 0.86 * self._smooth_rms * envelope * wave
                        target_h = max(0.14, min(1.0, target_h))
                        self._bars[i] += (target_h - self._bars[i]) * min(1.0, dt * 20.0)

                img = self._render_frame(now)
                self._present(img, int(round(self._alpha * 255)))
                time.sleep(0.028)

        except Exception as e:
            logger.warning(f"Capsule overlay loop error: {e}")

    def _drain_events(self) -> None:
        while True:
            try:
                ev = self._queue.get_nowait()
            except queue.Empty:
                break

            kind = ev[0]
            if kind == "start":
                _, sid, ts = ev
                self._mode = "recording"
                self._start_time = ts
                self._preview_text = ""
                self._final_text = ""
                self._target_rms = 0.0
                self._smooth_rms = 0.0
                self._peak_db = -30.0
                self._bars = [0.14] * 9
                self._target_alpha = 1.0

            elif kind == "level":
                _, rms = ev
                if rms > self._target_rms:
                    self._target_rms = rms

            elif kind == "preview":
                _, sid, text = ev
                if self._mode == "recording" and sid == self._active_session_id and text:
                    self._preview_text = text

            elif kind == "recognizing":
                _, sid = ev
                if sid == self._active_session_id:
                    self._mode = "recognizing"
                    self._target_alpha = 1.0

            elif kind == "done":
                _, text, duration_ms = ev
                if text:
                    self._mode = "done"
                    self._final_text = text
                    self._done_until = time.monotonic() + (duration_ms / 1000.0)
                    self._target_alpha = 1.0
                else:
                    self._target_alpha = 0.0

            elif kind == "hide":
                self._target_alpha = 0.0

    # ------------------------------------------------------------------
    # 2x supersampled capsule rendering
    # ------------------------------------------------------------------

    def _render_frame(self, now: float) -> Image.Image:
        self._ensure_fonts()
        ss = 2
        s = self._dpi_scale
        u = s * ss

        pill_h = int(round(42 * u))
        pad_x = int(round(16 * u))
        shadow_pad = int(round(14 * u))
        shadow_dy = int(round(4 * u))
        max_text_w = int(round(440 * u))

        measure_img = Image.new("RGBA", (1, 1))
        mdraw = ImageDraw.Draw(measure_img)

        has_preview = self._mode == "recording" and bool(self._preview_text)
        display_text = ""
        text_w = 0

        if self._mode == "recording":
            elapsed = max(0.0, now - self._start_time)
            timer_str = f"{elapsed:.1f}s"
            timer_w = int(math.ceil(mdraw.textlength(timer_str, font=self._font_timer)))
            if has_preview:
                display_text = _truncate_tail(mdraw, self._preview_text, self._font_text, max_text_w)
                text_w = int(math.ceil(mdraw.textlength(display_text, font=self._font_text)))
                content_w = int(round((18 + 10 + 26 + 14) * u)) + text_w
            else:
                content_w = int(round((18 + 12 + 58 + 12) * u)) + timer_w

        elif self._mode == "recognizing":
            if self._preview_text:
                display_text = _truncate_tail(mdraw, self._preview_text, self._font_text, max_text_w)
            else:
                display_text = "Recognizing..."
            text_w = int(math.ceil(mdraw.textlength(display_text, font=self._font_text)))
            content_w = int(round((18 + 10) * u)) + text_w

        else:  # done
            display_text = _truncate_head(mdraw, self._final_text, self._font_text, max_text_w)
            text_w = int(math.ceil(mdraw.textlength(display_text, font=self._font_text)))
            content_w = int(round((16 + 10) * u)) + text_w

        pill_w = max(int(round(130 * u)), content_w + pad_x * 2)
        canvas_w = pill_w + shadow_pad * 2
        canvas_h = pill_h + shadow_pad * 2 + shadow_dy

        # 1. Soft diffused drop shadow
        shadow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        sx0 = shadow_pad
        sy0 = shadow_pad + shadow_dy
        sx1 = sx0 + pill_w
        sy1 = sy0 + pill_h
        radius = pill_h // 2
        sdraw.rounded_rectangle(
            (sx0, sy0, sx1, sy1),
            radius=radius,
            fill=(0, 0, 0, 125),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=int(round(6.5 * u))))

        # 2. Pill surface + hairline border
        px0 = shadow_pad
        py0 = shadow_pad
        px1 = px0 + pill_w
        py1 = py0 + pill_h
        cy = (py0 + py1) // 2

        draw = ImageDraw.Draw(shadow)
        draw.rounded_rectangle(
            (px0, py0, px1, py1),
            radius=radius,
            fill=_BG_COLOR,
            outline=_BORDER_COLOR,
            width=max(1, int(round(1.0 * u))),
        )

        # 3. Mode-specific content
        cursor_x = px0 + pad_x

        if self._mode == "recording":
            elapsed = max(0.0, now - self._start_time)

            icon_cx = cursor_x + int(round(9 * u))
            self._draw_starburst(
                draw, icon_cx, cy, u, elapsed, boost=self._smooth_rms, speed=1.0
            )
            cursor_x += int(round((18 + (10 if has_preview else 12)) * u))

            bars = self._bars[2:7] if has_preview else self._bars
            bar_w = max(2, int(round(3.0 * u)))
            bar_gap = max(2, int(round(3.5 * u)))
            max_bar_h = int(round((18 if has_preview else 22) * u))
            min_bar_h = max(bar_w, int(round(3.5 * u)))

            for val in bars:
                bh = int(round(min_bar_h + (max_bar_h - min_bar_h) * val))
                by0 = cy - bh // 2
                by1 = by0 + bh
                mix = min(1.0, val * 1.15)
                r = int(_ACCENT_COLOR[0] + (246 - _ACCENT_COLOR[0]) * mix * 0.45)
                g = int(_ACCENT_COLOR[1] + (182 - _ACCENT_COLOR[1]) * mix * 0.45)
                b = int(_ACCENT_COLOR[2] + (152 - _ACCENT_COLOR[2]) * mix * 0.45)
                a = int(175 + 80 * mix)
                draw.rounded_rectangle(
                    (cursor_x, by0, cursor_x + bar_w, by1),
                    radius=bar_w // 2,
                    fill=(r, g, b, a),
                )
                cursor_x += bar_w + bar_gap

            if has_preview:
                div_x = cursor_x + int(round(3 * u))
                div_h = int(round(14 * u))
                draw.line(
                    (div_x, cy - div_h // 2, div_x, cy + div_h // 2),
                    fill=_DIVIDER_COLOR,
                    width=max(1, int(round(1.0 * u))),
                )
                text_x = div_x + int(round(10 * u))
                draw.text(
                    (text_x, cy),
                    display_text,
                    font=self._font_text,
                    fill=_TEXT_PRIMARY,
                    anchor="lm",
                )
            else:
                timer_str = f"{elapsed:.1f}s"
                draw.text(
                    (px1 - pad_x, cy),
                    timer_str,
                    font=self._font_timer,
                    fill=_TEXT_MUTED,
                    anchor="rm",
                )

        elif self._mode == "recognizing":
            icon_cx = cursor_x + int(round(9 * u))
            self._draw_starburst(
                draw, icon_cx, cy, u, now, boost=0.45, speed=1.8
            )
            text_x = cursor_x + int(round(28 * u))
            draw.text(
                (text_x, cy),
                display_text,
                font=self._font_text,
                fill=_TEXT_PRIMARY,
                anchor="lm",
            )

        else:  # done
            cx = cursor_x + int(round(7 * u))
            stroke = max(2, int(round(2.1 * u)))
            p1 = (cx - int(round(5.0 * u)), cy + int(round(0.2 * u)))
            p2 = (cx - int(round(1.4 * u)), cy + int(round(3.8 * u)))
            p3 = (cx + int(round(5.4 * u)), cy - int(round(3.6 * u)))
            draw.line([p1, p2, p3], fill=(*_DONE_COLOR, 255), width=stroke, joint="curve")

            text_x = cursor_x + int(round(22 * u))
            draw.text(
                (text_x, cy),
                display_text,
                font=self._font_text,
                fill=_TEXT_PRIMARY,
                anchor="lm",
            )

        out_w = max(1, canvas_w // ss)
        out_h = max(1, canvas_h // ss)
        return shadow.resize((out_w, out_h), Image.Resampling.LANCZOS)

    def _draw_starburst(
        self,
        draw: ImageDraw.ImageDraw,
        cx: int,
        cy: int,
        u: float,
        t: float,
        boost: float = 0.0,
        speed: float = 1.0,
    ) -> None:
        """Draw the animated starburst polygon with rotation and breathing rays."""
        if not self._icon_pts:
            return
        base_rot = t * 0.65 * speed
        cos_r = math.cos(base_rot)
        sin_r = math.sin(base_rot)
        base_scale = (9.2 + 0.85 * boost) * u

        poly: list[tuple[float, float]] = []
        for nx, ny in self._icon_pts:
            r = math.hypot(nx, ny)
            if r > 0.35:
                theta = math.atan2(ny, nx)
                wave = math.sin(t * 4.0 * speed + theta * 3.0)
                wave2 = math.cos(t * 2.5 * speed - theta * 5.0)
                outer_weight = min(1.0, (r - 0.35) / 0.65)
                radial_gain = 1.0 + outer_weight * (0.13 * wave + 0.07 * wave2)
            else:
                radial_gain = 1.0

            mx = nx * radial_gain
            my = ny * radial_gain
            rx = mx * cos_r - my * sin_r
            ry = mx * sin_r + my * cos_r
            poly.append((cx + rx * base_scale, cy + ry * base_scale))

        draw.polygon(poly, fill=(*_ACCENT_COLOR, 255))

    def _present(self, img: Image.Image, const_alpha: int) -> None:
        if not self._hwnd:
            return
        w, h = img.size
        left, top, right, bottom = self._get_work_area()
        margin_bottom = int(round(14 * self._dpi_scale))
        x = left + ((right - left) - w) // 2
        y = max(top + 20, bottom - h - margin_bottom)

        arr = np.asarray(img, dtype=np.uint16)
        a = arr[:, :, 3:4]
        rgb_pre = (arr[:, :, :3] * a + 127) // 255
        bgra = np.empty((h, w, 4), dtype=np.uint8)
        bgra[:, :, 0] = rgb_pre[:, :, 2]
        bgra[:, :, 1] = rgb_pre[:, :, 1]
        bgra[:, :, 2] = rgb_pre[:, :, 0]
        bgra[:, :, 3] = a[:, :, 0]
        raw_bytes = bgra.tobytes()

        screen_dc = _user32.GetDC(0)
        mem_dc = _gdi32.CreateCompatibleDC(screen_dc)
        hbitmap = None
        old_obj = None
        try:
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB

            bits_ptr = ctypes.c_void_p()
            hbitmap = _gdi32.CreateDIBSection(
                mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS,
                ctypes.byref(bits_ptr), None, 0,
            )
            if not hbitmap or not bits_ptr.value:
                return

            ctypes.memmove(bits_ptr.value, raw_bytes, len(raw_bytes))
            old_obj = _gdi32.SelectObject(mem_dc, hbitmap)

            dst_pt = POINT(x, y)
            wnd_sz = SIZE(w, h)
            src_pt = POINT(0, 0)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, const_alpha)), AC_SRC_ALPHA)

            if not self._visible:
                _user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
                _user32.SetWindowPos(
                    self._hwnd, HWND_TOPMOST, x, y, w, h,
                    SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
                self._visible = True

            _user32.UpdateLayeredWindow(
                self._hwnd,
                screen_dc,
                ctypes.byref(dst_pt),
                ctypes.byref(wnd_sz),
                mem_dc,
                ctypes.byref(src_pt),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
        finally:
            if old_obj:
                _gdi32.SelectObject(mem_dc, old_obj)
            if hbitmap:
                _gdi32.DeleteObject(hbitmap)
            if mem_dc:
                _gdi32.DeleteDC(mem_dc)
            if screen_dc:
                _user32.ReleaseDC(0, screen_dc)


_overlay: Optional[RecordingOverlay] = None


def get_recording_overlay() -> RecordingOverlay:
    """Get or create the singleton recording overlay."""
    global _overlay
    if _overlay is None:
        _overlay = RecordingOverlay()
    return _overlay
