# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
ASCII 视频播放器 (Windows CMD)
================================
将视频逐帧转换为 ASCII 字符画面并在 Windows 控制台中实时播放。

核心特性:
  * 自动检测 CMD 控制台可视行列数与字体像素宽高比
  * 窗口尺寸变化时实时重算 ASCII 网格，严格保持视频宽高比
  * 窗口越大 -> 字符网格越密 -> 分辨率越高、画面越清晰
  * ffmpeg 按目标网格 Lanczos 缩放，Pillow 灰度化 + 字节查表映射，单帧单次写入
  * 启动默认进入 CMD 原生全屏（不支持时回退最大化），并停在启动确认界面，
    按 Enter/空格后才开始播放；播放中按 F 可随时切换全屏/窗口
  * 支持拖拽视频到 exe、命令行参数、运行时按 O 打开本地视频
  * 三种上色模式：灰度 / 局部上色（默认启用，高保真）/ 全彩
  * 默认高保真局部上色：fine 70 级字符梯度 + 30% 上色面积 + 原图色度(1.0)，
    按色度显著度+中心偏置选取关键区域并 3x3 平滑成片，其余保持中性灰阶
  * 支持同步音频、多档字符梯度、暂停、左右箭头进度跳转、循环播放

快捷键: Space 暂停/继续 | R 切换字符集 | C 切换上色模式 | A 声音开关 | H 状态栏
        ← 回退 10 秒 | → 前进 10 秒 | F 全屏/窗口 | +/- 亮度 | O 打开本地视频 | Q/Esc 退出
"""

import argparse
import ctypes
from ctypes import wintypes
import math
import msvcrt
import os
import re
import subprocess
import sys
import threading
import time

from PIL import Image, ImageFilter

# ---------------------------------------------------------------------------
# 字符集梯度（由暗到亮，均为纯 ASCII 字符）
# ---------------------------------------------------------------------------
RAMPS = {
    "classic": " .:-=+*#%@",
    "balanced": " .,:;irsXA253hMHGS#9B&@",
    "fine": " .'`^\",:;Il!i><~+_-?][}{1)(|\\/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$",
    "blocks": " .:-+*#%@",
}
RAMP_ORDER = ["classic", "balanced", "fine"]

# ---------------------------------------------------------------------------
# Windows 控制台 API
# ---------------------------------------------------------------------------
STD_OUTPUT_HANDLE = -11
STD_INPUT_HANDLE = -10
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
SW_MAXIMIZE = 3
CONSOLE_FULLSCREEN_MODE = 1
CONSOLE_WINDOWED_MODE = 2


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class SMALL_RECT(ctypes.Structure):
    _fields_ = [("Left", ctypes.c_short), ("Top", ctypes.c_short),
                ("Right", ctypes.c_short), ("Bottom", ctypes.c_short)]


class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [("dwSize", COORD), ("dwCursorPosition", COORD),
                ("wAttributes", wintypes.WORD), ("srWindow", SMALL_RECT),
                ("dwMaximumWindowSize", COORD)]


class CONSOLE_CURSOR_INFO(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("bVisible", wintypes.BOOL)]


class CONSOLE_FONT_INFOEX(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("nFont", wintypes.DWORD),
                ("dwFontSize", COORD), ("FontFamily", wintypes.UINT),
                ("FontWeight", wintypes.UINT), ("FaceName", wintypes.WCHAR * 32)]


K32 = ctypes.windll.kernel32
K32.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO)]
K32.GetConsoleFontSize.argtypes = [wintypes.HANDLE, wintypes.DWORD]
K32.GetConsoleFontSize.restype = COORD
K32.GetCurrentConsoleFontEx.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(CONSOLE_FONT_INFOEX)]
K32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
K32.SetConsoleCursorPosition.argtypes = [wintypes.HANDLE, COORD]
K32.SetConsoleScreenBufferSize.argtypes = [wintypes.HANDLE, COORD]
K32.SetConsoleCursorInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(CONSOLE_CURSOR_INFO)]
K32.SetConsoleTitleW.argtypes = [wintypes.LPCWSTR]
K32.SetConsoleOutputCP.argtypes = [wintypes.UINT]
K32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
K32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
K32.SetConsoleDisplayMode.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(COORD)]
K32.SetConsoleDisplayMode.restype = wintypes.BOOL
U32 = ctypes.windll.user32
U32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
U32.ShowWindow.restype = wintypes.BOOL
K32.GetConsoleWindow.restype = wintypes.HWND


class Console:
    def __init__(self, title="ASCII Video Player", fullscreen=True):
        self.h = K32.GetStdHandle(STD_OUTPUT_HANDLE)
        info = CONSOLE_SCREEN_BUFFER_INFO()
        needs_alloc = (
            self.h in (0, -1, None)
            or not K32.GetConsoleScreenBufferInfo(self.h, ctypes.byref(info))
            or info.dwSize.X <= 0
        )
        if needs_alloc:
            K32.AllocConsole()
            self.h = K32.GetStdHandle(STD_OUTPUT_HANDLE)
        K32.SetConsoleTitleW(title)
        K32.SetConsoleOutputCP(65001)  # UTF-8，便于状态栏显示中文
        mode = wintypes.DWORD()
        if K32.GetConsoleMode(self.h, ctypes.byref(mode)):
            K32.SetConsoleMode(self.h, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
        ci = CONSOLE_CURSOR_INFO(1, False)
        K32.SetConsoleCursorInfo(self.h, ctypes.byref(ci))
        self.fullscreen = False
        self._written = wintypes.DWORD()
        if fullscreen:
            self.set_fullscreen(True)
            if not self.fullscreen:  # ConPTY / 终端宿主不支持原生全屏时回退最大化
                hwnd = K32.GetConsoleWindow()
                if hwnd:
                    U32.ShowWindow(hwnd, SW_MAXIMIZE)

    def set_fullscreen(self, enable):
        """切换 CMD 原生全屏与窗口模式；返回是否成功。"""
        new_size = COORD()
        ok = bool(K32.SetConsoleDisplayMode(
            self.h, CONSOLE_FULLSCREEN_MODE if enable else CONSOLE_WINDOWED_MODE,
            ctypes.byref(new_size),
        ))
        self.fullscreen = enable if ok else False
        return ok

    def viewport(self):
        """返回控制台可视窗口的 (列数, 行数)。"""
        info = CONSOLE_SCREEN_BUFFER_INFO()
        if not K32.GetConsoleScreenBufferInfo(self.h, ctypes.byref(info)):
            return 80, 25
        cols = info.srWindow.Right - info.srWindow.Left + 1
        rows = info.srWindow.Bottom - info.srWindow.Top + 1
        return max(1, cols), max(1, rows)

    def cell_aspect(self):
        """返回单个字符单元格的 宽/高 像素比（通常为 0.5）。"""
        font = CONSOLE_FONT_INFOEX()
        font.cbSize = ctypes.sizeof(CONSOLE_FONT_INFOEX)
        cw = ch = 0
        if K32.GetCurrentConsoleFontEx(self.h, False, ctypes.byref(font)):
            cw, ch = font.dwFontSize.X, font.dwFontSize.Y
        if cw <= 0 or ch <= 0:
            info = CONSOLE_SCREEN_BUFFER_INFO()
            if K32.GetConsoleScreenBufferInfo(self.h, ctypes.byref(info)):
                f = K32.GetConsoleFontSize(self.h, 0)
                cw, ch = f.X, f.Y
        if cw <= 0:
            cw = 8
        if ch <= 0:
            ch = 16
        return max(0.2, min(1.5, cw / ch))

    def set_buffer(self, cols, rows):
        K32.SetConsoleScreenBufferSize(self.h, COORD(cols, rows))

    def home(self):
        K32.SetConsoleCursorPosition(self.h, COORD(0, 0))

    def write(self, data):
        """单次 WriteFile 写入整帧字节，避免逐行 print 的开销与撕裂。"""
        self.home()
        n = len(data)
        view = (ctypes.c_char * n).from_buffer_copy(data)
        ok = K32.WriteFile(self.h, view, n, ctypes.byref(self._written), None)
        return bool(ok) and self._written.value == n


# ---------------------------------------------------------------------------
# ffmpeg 定位与视频探测
# ---------------------------------------------------------------------------
def get_ffmpeg():
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    for candidate in (os.path.join(base, "ffmpeg.exe"),
                      os.path.join(base, "resources", "ffmpeg.exe")):
        if os.path.isfile(candidate):
            return candidate
    if getattr(sys, "frozen", False):
        candidate = os.path.join(sys._MEIPASS, "ffmpeg.exe")
        if os.path.isfile(candidate):
            return candidate
        import glob
        found = [p for p in glob.glob(os.path.join(sys._MEIPASS, "ffmpeg*.exe")) if os.path.isfile(p)]
        if found:
            return found[0]
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        raise RuntimeError("未找到 ffmpeg.exe，请确认它与程序位于同一目录。")


def default_video():
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    for rel in ("resources/bad_apple.mp4", "bad_apple.mp4"):
        p = os.path.join(base, rel)
        if os.path.isfile(p):
            return p
    return None


IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".ico")


def is_image_file(path):
    return os.path.splitext(path)[1].lower() in IMAGE_EXTS


def probe_video(ffmpeg, path):
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", path],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=0x08000000,  # CREATE_NO_WINDOW
    )
    text = proc.stderr.decode("utf-8", errors="replace")
    vline = next((ln for ln in text.splitlines() if "Video:" in ln), "")
    if not vline:
        raise RuntimeError("无法解析视频流，请确认文件是有效的视频格式")
    m = re.search(r"\b(\d{2,5})x(\d{2,5})\b", vline)
    vw, vh = (int(m.group(1)), int(m.group(2))) if m else (1920, 1080)
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", vline)
    fps = float(m.group(1)) if m else 25.0
    fps = max(1.0, min(120.0, fps))
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    duration = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) if m else 0.0
    return vw, vh, fps, duration


def start_decoder(ffmpeg, path, cols, rows, seek=0.0, brightness=0.0, contrast=1.0):
    cmd = [ffmpeg, "-v", "error", "-nostdin"]
    if seek > 0.005:
        cmd += ["-ss", f"{seek:.3f}"]
    cmd += ["-i", path]
    vf = f"scale={cols}:{rows}:flags=lanczos"
    if abs(brightness) > 1e-3 or abs(contrast - 1.0) > 1e-3:
        vf += f",eq=brightness={brightness:.3f}:contrast={contrast:.3f}"
    cmd += ["-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-fps_mode", "passthrough", "pipe:1"]
    return subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        bufsize=1024 * 1024, creationflags=0x08000000,
    )


def read_exact(stream, n):
    buf = stream.read(n)
    if buf is None:
        return None
    while len(buf) < n:
        more = stream.read(n - len(buf))
        if not more:
            return None
        buf += more
    return buf


# ---------------------------------------------------------------------------
# ASCII 映射
# ---------------------------------------------------------------------------
def build_lut(ramp, gamma=1.0):
    n = len(ramp)
    return bytes(ord(ramp[min(n - 1, int(((i / 255.0) ** gamma) * (n - 1) + 0.5))])
                 for i in range(256))


CUBE = [0, 95, 135, 175, 215, 255]
R6 = [min(5, (i * 5 + 127) // 255) for i in range(256)]
ANSI_PREFIX = tuple(b"\x1b[38;5;" + str(16 + 36 * r + 6 * g + b).encode() + b"m"
                    for r in range(6) for g in range(6) for b in range(6))


def render_gray(rgb, cols, rows, lut, indent=0):
    img = Image.frombytes("RGB", (cols, rows), rgb)
    gray = img.convert("L").tobytes()
    chars = gray.translate(lut)
    pad = b" " * indent
    step = indent + cols + 1
    out = bytearray(rows * step - 1)
    for y in range(rows):
        s = y * cols
        d = y * step
        out[d:d + indent] = pad
        out[d + indent:d + indent + cols] = chars[s:s + cols]
        if y != rows - 1:
            out[d + indent + cols] = 10  # '\n'
    return bytes(out)


def render_color(rgb, cols, rows, lut, indent=0):
    out = bytearray()
    pad = b" " * indent
    prev = -1
    for y in range(rows):
        if indent:
            out += pad
        base = y * cols * 3
        for x in range(cols):
            i = base + x * 3
            r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
            c = R6[r] * 36 + R6[g] * 6 + R6[b]
            if c != prev:
                out += ANSI_PREFIX[c]
                prev = c
            lum = (77 * r + 150 * g + 29 * b) >> 8
            out += lut[lum:lum + 1]
        if y != rows - 1:
            out += b"\x1b[0m\n"
            prev = -1
    out += b"\x1b[0m"
    return bytes(out)


NEUTRAL = b"\x1b[0m"


def render_spot(rgb, cols, rows, lut, area=0.12, saturation=0.65, indent=0):
    """局部上色：仅对少数高显著度（高色度 + 中心视觉焦点）区域着色，
    其余字符保持中性灰阶；3x3 平滑避免零散噪点，并降低饱和度以控制色彩面积与强度。"""
    img = Image.frombytes("RGB", (cols, rows), rgb)
    gray = img.convert("L")
    lum = gray.tobytes()
    chars = lum.translate(lut)
    hsv = img.convert("HSV").tobytes()

    n = cols * rows
    cx = (cols - 1) / 2.0
    cy = (rows - 1) / 2.0
    norm = max(1.0, math.hypot(cx, cy))
    scores = bytearray(n)
    for y in range(rows):
        dy2 = ((y - cy) / norm) ** 2
        base = y * cols
        for x in range(cols):
            i = base + x
            s = hsv[i * 3 + 1]                     # 色度饱和度 0..255
            dx = (x - cx) / norm
            bias = max(0.0, 1.0 - math.sqrt(dx * dx + dy2))
            scores[i] = min(255, int(s * 0.82 + bias * 58))

    smooth = Image.frombytes("L", (cols, rows), bytes(scores)).filter(
        ImageFilter.BoxBlur(1)
    ).tobytes()
    frac = max(0.02, min(0.35, area))
    k = max(1, int(n * frac))
    thresh = sorted(smooth)[max(0, n - k)]

    out = bytearray()
    pad = b" " * indent
    prev = -2   # -2 未设定 / -1 中性灰阶 / 0..215 调色板索引
    sat = max(0.15, min(1.0, saturation))
    for y in range(rows):
        if indent:
            out += pad
        base = y * cols
        for x in range(cols):
            i = base + x
            c = -1
            if smooth[i] >= thresh:
                j = i * 3
                l = lum[i]
                r = int(l + (rgb[j] - l) * sat)
                g = int(l + (rgb[j + 1] - l) * sat)
                b = int(l + (rgb[j + 2] - l) * sat)
                c = R6[min(255, max(0, r))] * 36 + R6[min(255, max(0, g))] * 6 + R6[min(255, max(0, b))]
            if c != prev:
                out += NEUTRAL if c == -1 else ANSI_PREFIX[c]
                prev = c
            out += chars[i:i + 1]
        if y != rows - 1:
            out += b"\n"
    out += NEUTRAL
    return bytes(out)


def fmt_time(sec):
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


# ---------------------------------------------------------------------------
# 可选同步音频（WinMM waveOut，解码为 44.1kHz 16-bit 立体声 PCM）
# ---------------------------------------------------------------------------
class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD)]


class WAVEHDR(ctypes.Structure):
    _fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD),
                ("dwBytesRecorded", wintypes.DWORD), ("dwUser", ctypes.c_size_t),
                ("dwFlags", wintypes.DWORD), ("dwLoops", wintypes.DWORD),
                ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]


WINMM = ctypes.windll.winmm
SAMPLE_RATE = 44100
BYTES_PER_SEC = SAMPLE_RATE * 2 * 2
CHUNK = 4096  # ~23 ms


class AudioPlayer:
    def __init__(self, ffmpeg, path, seek=0.0):
        self.ffmpeg = ffmpeg
        self.path = path
        self.seek = seek
        self.stop_flag = threading.Event()
        self.proc = None
        self.hwo = None
        self.thread = None

    def start(self):
        wfx = WAVEFORMATEX(1, 2, SAMPLE_RATE, BYTES_PER_SEC, 4, 16, 0)
        hwo = ctypes.c_void_p()
        if WINMM.waveOutOpen(ctypes.byref(hwo), 0xFFFFFFFF, ctypes.byref(wfx), 0, 0, 0) != 0:
            return False
        self.hwo = hwo
        cmd = [self.ffmpeg, "-v", "error", "-nostdin"]
        if self.seek > 0.005:
            cmd += ["-ss", f"{self.seek:.3f}"]
        cmd += ["-i", self.path, "-vn", "-f", "s16le", "-ac", "2", "-ar", str(SAMPLE_RATE), "pipe:1"]
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=1024 * 256, creationflags=0x08000000,
        )
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return True

    def _run(self):
        pool = []
        try:
            for _ in range(24):
                buf = ctypes.create_string_buffer(CHUNK)
                hdr = WAVEHDR(ctypes.cast(buf, ctypes.c_void_p).value, CHUNK, 0, 0, 0, 0, None, 0)
                if WINMM.waveOutPrepareHeader(self.hwo, ctypes.byref(hdr), ctypes.sizeof(hdr)) != 0:
                    break
                pool.append((buf, hdr))
            if not pool:
                return
            start_wall = time.perf_counter()
            sent = 0
            idx = 0
            while not self.stop_flag.is_set():
                data = read_exact(self.proc.stdout, CHUNK)
                if not data:
                    break
                buf, hdr = pool[idx % len(pool)]
                ctypes.memmove(buf, data, len(data))
                hdr.dwBufferLength = len(data)
                hdr.dwFlags = 0
                if WINMM.waveOutWrite(self.hwo, ctypes.byref(hdr), ctypes.sizeof(hdr)) != 0:
                    break
                sent += len(data)
                idx += 1
                delay = (start_wall + sent / BYTES_PER_SEC) - time.perf_counter()
                if delay > 0:
                    time.sleep(min(delay, 0.05))
        except Exception:
            pass
        finally:
            if self.hwo:
                WINMM.waveOutReset(self.hwo)
                for _, hdr in pool:
                    try:
                        WINMM.waveOutUnprepareHeader(self.hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                    except Exception:
                        pass
                WINMM.waveOutClose(self.hwo)
                self.hwo = None
            if self.proc:
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=1.0)
                except Exception:
                    pass

    def stop(self):
        self.stop_flag.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1.5)


# ---------------------------------------------------------------------------
# 键盘控制线程
# ---------------------------------------------------------------------------
class State:
    def __init__(self, opts):
        self.opts = opts
        self.quit = False
        self.pause = False
        self.ramp_idx = RAMP_ORDER.index(opts.ramp)
        # 0 灰度 | 1 局部上色（默认：高保真，面积 30%、原图色度、fine 字符梯度）| 2 全彩
        self.color_mode = getattr(opts, "initial_color_mode",
                                  2 if opts.full_color else (0 if opts.gray else 1))
        self.audio = opts.audio
        self.audio_changed = False
        self.input_mode = False
        self.hud = not opts.no_hud
        self.brightness = opts.brightness
        self.seek_delta = None      # 相对跳转秒数
        self.toast = ""             # 跳转提示（状态栏单行内显示）
        self.toast_until = 0.0
        self.toggle_fullscreen = False
        self.open_video = False     # 请求打开新视频
        self.new_path = None
        self.lock = threading.Lock()


def key_thread(st):
    while not st.quit:
        try:
            if st.input_mode:
                time.sleep(0.05)
                continue
            if not msvcrt.kbhit():
                time.sleep(0.03)
                continue
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                ch = msvcrt.getwch()
                if ch == "K":
                    st.seek_delta = -10.0
                    st.toast = "<< 回退 10 秒"
                    st.toast_until = time.perf_counter() + 1.2
                elif ch == "M":
                    st.seek_delta = 10.0
                    st.toast = ">> 前进 10 秒"
                    st.toast_until = time.perf_counter() + 1.2
                continue
            if ch in ("q", "Q", "\x1b"):
                st.quit = True
            elif ch == " ":
                st.pause = not st.pause
            elif ch in ("r", "R"):
                st.ramp_idx = (st.ramp_idx + 1) % len(RAMP_ORDER)
            elif ch in ("c", "C"):
                st.color_mode = (st.color_mode + 1) % 3
            elif ch in ("a", "A"):
                st.audio = not st.audio
                st.audio_changed = True
            elif ch in ("h", "H"):
                st.hud = not st.hud
            elif ch in ("+", "="):
                st.brightness = min(0.35, round(st.brightness + 0.03, 3))
            elif ch in ("-", "_"):
                st.brightness = max(-0.35, round(st.brightness - 0.03, 3))
            elif ch in ("o", "O"):
                st.open_video = True
            elif ch in ("f", "F"):
                st.toggle_fullscreen = True
        except Exception:
            time.sleep(0.1)


# ---------------------------------------------------------------------------
# 主播放循环
# ---------------------------------------------------------------------------
def play_image(path, opts, console):
    """静态图片：按 CMD 可视尺寸生成字符帧并保持显示，窗口缩放时重算网格。"""
    try:
        with Image.open(path) as img:
            base = img.convert("RGB")
        iw, ih = base.size
    except Exception as exc:
        raise RuntimeError("无法读取图片：%s" % exc)
    dar = iw / float(ih)
    st = State(opts)
    threading.Thread(target=key_thread, args=(st,), daemon=True).start()
    layout = None
    title = os.path.basename(path)
    rendered = 0
    try:
        while not st.quit:
            vcols, vrows = console.viewport()
            if vcols < 24 or vrows < 8:
                time.sleep(0.08)
                continue
            hud_rows = 1 if st.hud else 0
            avail_rows = max(6, vrows - hud_rows)
            cell_cols_per_row = dar / console.cell_aspect()
            cap_cols = min(vcols, opts.max_cols)
            cap_rows = min(avail_rows, opts.max_rows)
            target_rows = max(6, min(cap_rows, int(cap_cols / cell_cols_per_row)))
            target_cols = max(16, min(cap_cols, int(target_rows * cell_cols_per_row)))
            left = max(0, (vcols - target_cols) // 2)
            top = max(0, (avail_rows - target_rows) // 2)
            if (target_cols, target_rows, left, top) != layout:
                layout = (target_cols, target_rows, left, top)
                console.set_buffer(vcols, vrows)
                console.write(b"\x1b[0m\x1b[2J")
            cols, rows, left, top = layout
            top_pad = b"\n" * top
            rgb = base.resize((cols, rows), Image.Resampling.LANCZOS).tobytes()
            lut = build_lut(RAMPS[RAMP_ORDER[st.ramp_idx]], opts.gamma)
            if st.color_mode == 1:
                frame = render_spot(rgb, cols, rows, lut, opts.color_area, opts.color_saturation, indent=left)
            elif st.color_mode == 2:
                frame = render_color(rgb, cols, rows, lut, indent=left)
            else:
                frame = render_gray(rgb, cols, rows, lut, indent=left)
            if st.hud:
                mode = ("灰度", "局部上色", "全彩")[st.color_mode]
                hud = (" %s | 静态图片 %dx%d 字符 | %s | R字符 C上色 +/-亮度 Q退出"
                       % (title[:36], cols, rows, mode))
                hud_b = hud.encode("utf-8")
                if len(hud_b) > vcols:
                    cut = vcols
                    while cut > 0 and (hud_b[cut] & 0xC0) == 0x80:
                        cut -= 1
                    hud_b = hud_b[:cut]
                else:
                    hud_b = hud_b.ljust(vcols, b" ")
                console.write(top_pad + frame + b"\x1b[0m\n" + hud_b)
            else:
                console.write(top_pad + frame)
            rendered += 1
            if opts.frames and rendered >= opts.frames:
                break
            time.sleep(0.15)
    finally:
        K32.SetConsoleCursorPosition(console.h, COORD(0, 0))
        try:
            sys.stdout.write("\x1b[0m\x1b[?25h")
            sys.stdout.flush()
        except Exception:
            pass


def play(path, opts, console):
    if is_image_file(path):
        return play_image(path, opts, console)
    ffmpeg = get_ffmpeg()
    try:
        vw, vh, fps, duration = probe_video(ffmpeg, path)
    except Exception as exc:
        raise RuntimeError("无法读取视频流：%s" % exc)
    dar = vw / vh
    st = State(opts)
    threading.Thread(target=key_thread, args=(st,), daemon=True).start()

    proc = None
    audio = None
    grid = None
    layout = None
    frame_idx = max(0, int(round(opts.start * fps)))
    wall_start = time.perf_counter() - frame_idx / fps
    fps_counter = 0
    fps_window = time.perf_counter()
    shown_fps = 0.0
    last_resize = 0.0
    pending_resize = None
    paused_state = False
    title = os.path.basename(path)

    def stop_audio():
        nonlocal audio
        if audio is not None:
            audio.stop()
            audio = None

    def start_audio(seek):
        nonlocal audio
        stop_audio()
        if st.audio:
            player = AudioPlayer(ffmpeg, path, seek)
            if player.start():
                audio = player

    def stop_decoder():
        nonlocal proc
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass
            proc = None

    def restart(seek):
        nonlocal proc, grid, frame_idx, wall_start
        stop_decoder()
        cols, rows = grid
        proc = start_decoder(ffmpeg, path, cols, rows, seek, st.brightness, opts.contrast)
        frame_idx = max(0, int(round(seek * fps)))
        wall_start = time.perf_counter() - frame_idx / fps
        if not st.pause:
            start_audio(seek)

    st.audio_changed = False

    try:
        while not st.quit:
            # --- 音频开关 ---
            if st.audio_changed:
                st.audio_changed = False
                if st.audio and not st.pause:
                    start_audio(frame_idx / fps)
                else:
                    stop_audio()

            # --- 运行时打开新视频 ---
            if st.open_video:
                st.open_video = False
                pause_now = st.pause
                st.pause = True
                st.input_mode = True
                stop_audio()
                console.write(b"\x1b[0m\x1b[2J")
                sys.stdout.write("\n请输入本地视频路径（直接回车取消）: ")
                sys.stdout.flush()
                try:
                    line = sys.stdin.readline().strip().strip('"')
                except Exception:
                    line = ""
                if line and os.path.isfile(line):
                    path = os.path.abspath(line)
                    title = os.path.basename(path)
                    vw, vh, fps, duration = probe_video(ffmpeg, path)
                    dar = vw / vh
                    grid = None
                    frame_idx = 0
                    wall_start = time.perf_counter()
                st.input_mode = False
                st.pause = pause_now
                console.write(b"\x1b[0m\x1b[2J")

            # --- 相对跳转 ---
            if st.seek_delta is not None:
                d = st.seek_delta
                st.seek_delta = None
                if grid is not None:
                    cur = frame_idx / fps
                    if duration > 0:
                        target_s = min(max(0.0, cur + d), max(0.0, duration - 0.2))
                    else:
                        target_s = max(0.0, cur + d)
                    restart(target_s)
                    console.write(b"\x1b[0m\x1b[2J")

            # --- 全屏 / 窗口切换 ---
            if st.toggle_fullscreen:
                st.toggle_fullscreen = False
                if console.set_fullscreen(not console.fullscreen):
                    time.sleep(0.15)
                    pending_resize = None
                    console.write(b"\x1b[0m\x1b[2J")

            # --- 检测控制台窗口尺寸 ---
            vcols, vrows = console.viewport()
            if vcols < 24 or vrows < 8:
                time.sleep(0.08)
                continue

            hud_rows = 1 if st.hud else 0
            avail_rows = max(6, vrows - hud_rows)
            cell_ratio = console.cell_aspect()     # 单个字符 宽/高
            cell_cols_per_row = dar / cell_ratio   # 保持画面比例时 cols / rows

            # 同时受可视列数与行数约束，取能保持 DAR 的最大网格
            cap_cols = min(vcols, opts.max_cols)
            cap_rows = min(avail_rows, opts.max_rows)
            target_rows = max(6, min(cap_rows, int(cap_cols / cell_cols_per_row)))
            target_cols = max(16, min(cap_cols, int(target_rows * cell_cols_per_row)))
            # 画面按原比例居中显示，两侧和上下剩余区域留空
            left = max(0, (vcols - target_cols) // 2)
            top = max(0, (avail_rows - target_rows) // 2)
            target_layout = (target_cols, target_rows, left, top)

            now = time.perf_counter()
            if layout != target_layout:
                # 防抖：等待窗口拖拽稳定
                if pending_resize != (target_layout, vcols, vrows):
                    pending_resize = (target_layout, vcols, vrows)
                    last_resize = now
                    time.sleep(0.06)
                    continue
                if now - last_resize < 0.08:
                    time.sleep(0.03)
                    continue
                pending_resize = None
                need_restart = grid is None or (target_cols, target_rows) != grid
                seek = frame_idx / fps
                layout = target_layout
                grid = (target_cols, target_rows)
                # 缓冲区与可视窗口一致，避免滚动条；满宽写入不产生额外换行
                console.set_buffer(vcols, vrows)
                console.write(b"\x1b[0m\x1b[2J")
                if need_restart:
                    restart(seek)
            else:
                pending_resize = None

            # --- 暂停状态 ---
            if st.pause:
                if not paused_state:
                    paused_state = True
                    stop_decoder()
                    stop_audio()
                if st.hud:
                    hud = f" [已暂停] {target_cols}x{target_rows} ASCII | {fmt_time(frame_idx / fps)} / {fmt_time(duration)} | 空格继续  Q退出"
                    line = hud.encode("utf-8")[:max(1, vcols - 1)].ljust(vcols, b" ")
                    console.write(("\x1b[0m\x1b[%d;1H" % vrows).encode() + line)
                time.sleep(0.05)
                continue
            if paused_state:
                paused_state = False
                restart(frame_idx / fps)

            # --- 读取一帧并渲染 ---
            cols, rows, left, top = layout
            top_pad = b"\n" * top
            raw = read_exact(proc.stdout, cols * rows * 3)
            if raw is None:
                # 播放结束：循环或退出
                if opts.once:
                    break
                frame_idx = 0
                wall_start = time.perf_counter()
                restart(0.0)
                raw = read_exact(proc.stdout, cols * rows * 3)
                if raw is None:
                    break

            lut = build_lut(RAMPS[RAMP_ORDER[st.ramp_idx]], opts.gamma)
            if st.color_mode == 1:
                frame = render_spot(raw, cols, rows, lut, opts.color_area, opts.color_saturation, indent=left)
            elif st.color_mode == 2:
                frame = render_color(raw, cols, rows, lut, indent=left)
            else:
                frame = render_gray(raw, cols, rows, lut, indent=left)

            # 帧同步（按视频原始帧率）
            target_t = wall_start + frame_idx / fps
            delay = target_t - time.perf_counter()
            if delay > 0:
                time.sleep(min(delay, 0.1))

            if st.hud:
                fps_counter += 1
                if time.perf_counter() - fps_window >= 0.6:
                    shown_fps = fps_counter / (time.perf_counter() - fps_window)
                    fps_counter = 0
                    fps_window = time.perf_counter()
                mode = ("灰度", f"局部上色{int(opts.color_area * 100)}%", "全彩")[st.color_mode]
                snd = "有声" if st.audio else "静音"
                toast = f" [{st.toast}]" if st.toast and time.perf_counter() < st.toast_until else ""
                hud = (f" {title[:40]} | {cols}x{rows} 字符 | {shown_fps:.0f} FPS | "
                       f"{fmt_time(frame_idx / fps)}/{fmt_time(duration)}{toast} | "
                       f"{RAMP_ORDER[st.ramp_idx]} {mode} {snd} | 空格暂停 R字符 C上色 A声音 H隐藏 O打开 Q退出")
                # 按显示宽度截断（中文占 2 列），这里用保守字节裁剪 + 补足空格
                hud_b = hud.encode("utf-8")
                if len(hud_b) > vcols:
                    cut = vcols
                    while cut > 0 and (hud_b[cut] & 0xC0) == 0x80:
                        cut -= 1
                    hud_b = hud_b[:cut]
                else:
                    hud_b = hud_b.ljust(vcols, b" ")
                console.write(top_pad + frame + b"\x1b[0m\n" + hud_b)
            else:
                console.write(top_pad + frame)

            frame_idx += 1
            if opts.frames and frame_idx >= opts.frames:
                break
            # 若解码落后于时间轴，重置时间基准，避免持续追赶
            if time.perf_counter() - (wall_start + frame_idx / fps) > 0.5:
                wall_start = time.perf_counter() - frame_idx / fps

    finally:
        stop_audio()
        stop_decoder()
        K32.SetConsoleCursorPosition(console.h, COORD(0, 0))
        try:
            if not opts.frames and not opts.no_prompt:
                sys.stdout.write("\x1b[0m\x1b[?25h\n播放结束，按任意键关闭窗口...\n")
                sys.stdout.flush()
                msvcrt.getwch()
            else:
                sys.stdout.write("\x1b[0m\x1b[?25h\n")
                sys.stdout.flush()
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser(
        description="在 Windows CMD 中播放 ASCII 字符视频（自动适配控制台尺寸）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n"
               "  ASCII视频播放器.exe                      播放内置演示视频\n"
               "  ASCII视频播放器.exe \"D:\\电影\\video.mp4\"   播放本地视频\n"
               "  也可直接把视频文件拖到 exe 图标上\n"
               "快捷键: 空格暂停 | R字符集 | C上色模式 | ←回退10秒 →前进10秒 | F全屏 | H状态栏 | O打开 | Q退出",
    )
    parser.add_argument("video", nargs="?", help="本地视频路径（支持拖拽）")
    parser.add_argument("--ramp", choices=list(RAMPS.keys()), default="fine", help="ASCII 字符集梯度（默认 fine 细节最丰富）")
    parser.add_argument("--gray", action="store_true", help="启动时使用纯灰阶模式")
    parser.add_argument("--color", action="store_true", help="局部上色（默认即启用，高保真配置）")
    parser.add_argument("--full-color", action="store_true", help="启用整屏 256 色 ANSI 全彩模式")
    parser.add_argument("--color-area", type=float, default=0.30, help="局部上色面积占比 (0.02~0.35，默认 0.30 高保真)")
    parser.add_argument("--color-saturation", type=float, default=1.0, help="局部上色饱和度系数 (0.15~1.0，默认 1.0 原图色度)")
    parser.add_argument("--audio", action="store_true", help="启用同步音频输出（WinMM）")
    parser.add_argument("--once", action="store_true", help="播放一遍后停止（默认循环）")
    parser.add_argument("--no-hud", action="store_true", help="隐藏底部状态栏")
    parser.add_argument("--no-fullscreen", action="store_true", help="启动时不进入全屏（保留窗口模式）")
    parser.add_argument("--auto-start", action="store_true", help="跳过启动确认界面，直接开始播放")
    parser.add_argument("--no-prompt", action="store_true", help="播放结束后不等待按键，直接退出")
    parser.add_argument("--gamma", type=float, default=1.0, help="亮度伽马 (<1 提亮暗部)")
    parser.add_argument("--brightness", type=float, default=0.0, help="亮度偏移 (-0.3~0.3)")
    parser.add_argument("--contrast", type=float, default=1.0, help="对比度 (ffmpeg eq)")
    parser.add_argument("--max-cols", type=int, default=320, help="最大字符列数上限")
    parser.add_argument("--max-rows", type=int, default=160, help="最大字符行数上限")
    parser.add_argument("--frames", type=int, default=0, help="仅渲染指定帧数后退出（测试用）")
    parser.add_argument("--start", type=float, default=0.0, help="从指定秒数开始播放")
    opts = parser.parse_args()

    video = opts.video
    if video:
        video = video.strip().strip('"')
        if not os.path.isfile(video):
            print(f"错误：找不到文件：{video}", file=sys.stderr)
            sys.exit(1)
    else:
        video = default_video()
        if not video:
            print("错误：未找到内置视频，请通过参数或拖拽指定本地视频/图片路径。", file=sys.stderr)
            sys.exit(1)
    video = os.path.abspath(video)

    try:
        console = Console(title="ASCII 字符视频播放器 - " + os.path.basename(video),
                          fullscreen=not opts.no_fullscreen)
        ffmpeg = get_ffmpeg()
    except Exception as exc:
        print(f"错误：无法初始化控制台或解码器：{exc}", file=sys.stderr)
        sys.exit(1)
    opts.initial_color_mode = 2 if opts.full_color else (0 if opts.gray else 1)
    mode_names = ("灰度", "局部上色·高保真", "全彩")

    def media_line(path):
        if is_image_file(path):
            try:
                with Image.open(path) as img:
                    w, h = img.size
                return f"当前图片：{os.path.basename(path)}  ({w}x{h})"
            except Exception:
                return f"当前图片：{os.path.basename(path)}"
        try:
            info = probe_video(ffmpeg, path)
            return (f"当前视频：{os.path.basename(path)}  "
                    f"({info[0]}x{info[1]}, {info[2]:.0f} fps, {fmt_time(info[3])})")
        except Exception:
            return f"当前视频：{os.path.basename(path)}"

    def show_start_panel(info_text=""):
        vcols, vrows = console.viewport()
        screen = "全屏" if console.fullscreen else "窗口"
        lines = [
            "========================================================================",
            "  ASCII 字符视频播放器 — Windows CMD",
            "------------------------------------------------------------------------",
            f"  控制台：{vcols} 列 x {vrows} 行 | 字符宽高比 {console.cell_aspect():.2f} | {screen}",
            "  " + media_line(video),
            f"  上色模式：{mode_names[opts.initial_color_mode]}  |  字符梯度：{opts.ramp}",
            "------------------------------------------------------------------------",
            "  >>> 按 [Enter] 或 [空格] 开始播放",
            "  [O] 选择本地视频或图片   [C] 切换上色模式   [F] 切换全屏/窗口   [Q] 退出",
            "  播放中：空格暂停 | ←回退10秒 →前进10秒 | R字符集 | C上色 | A声音 | H状态栏",
            "========================================================================",
        ]
        if info_text:
            lines.append(f"  {info_text}")
        console.write(b"\x1b[0m\x1b[2J")
        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()

    if not opts.auto_start:
        show_start_panel()
        while True:
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                msvcrt.getwch()  # 忽略方向键扩展码
                continue
            if ch in ("\r", "\n", " "):
                break
            if ch in ("q", "Q", "\x1b"):
                sys.stdout.write("\x1b[0m\x1b[?25h\n")
                return
            if ch in ("o", "O"):
                sys.stdout.write("\n  请输入本地视频或图片路径（直接回车取消）: ")
                sys.stdout.flush()
                line = sys.stdin.readline().strip().strip('"')
                if line and os.path.isfile(line):
                    video = os.path.abspath(line)
                    show_start_panel()
                else:
                    show_start_panel("未选择有效文件，保持当前文件")
            elif ch in ("c", "C"):
                opts.initial_color_mode = (opts.initial_color_mode + 1) % 3
                show_start_panel()
            elif ch in ("f", "F"):
                ok = console.set_fullscreen(not console.fullscreen)
                show_start_panel("已切换为原生全屏" if ok and console.fullscreen else "已切换为窗口模式")

    console.write(b"\x1b[0m\x1b[2J")
    try:
        play(video, opts, console)
    except Exception as exc:
        try:
            sys.stdout.write("\x1b[0m\x1b[?25h\n")
            sys.stdout.flush()
        except Exception:
            pass
        print(f"错误：播放失败：{exc}", file=sys.stderr)
        sys.stderr.flush()
        time.sleep(1.5)
        sys.exit(1)


if __name__ == "__main__":
    main()
