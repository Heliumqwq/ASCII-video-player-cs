# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
字符/文本帧转换工具
==================
将本地视频或图片转换为适合 Windows CMD 窗口显示的 ASCII 文本帧。

提供：
  * get_ffmpeg / built_in / kind_of / probe : 环境定位与媒体探测
  * grid_for                               : 按原始宽高比计算字符网格
  * iter_text_frames                       : 逐帧生成纯文本 ASCII 画面
  * export_frames                          : 导出 frame_xxxxx.txt 字符帧文件
"""

import os
import re
import subprocess
import sys

from PIL import Image

from ascii_video import RAMPS, build_lut, read_exact

VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv",
    ".m4v", ".mpeg", ".mpg", ".ts", ".3gp", ".ogv",
}
IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".ico",
}
CREATE_NO_WINDOW = 0x08000000


class MediaError(Exception):
    """媒体文件或解码环境的友好错误。"""


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_ffmpeg():
    base = app_dir()
    for candidate in (
        os.path.join(base, "ffmpeg.exe"),
        os.path.join(base, "resources", "ffmpeg.exe"),
    ):
        if os.path.isfile(candidate):
            return candidate
    if getattr(sys, "frozen", False):
        candidate = os.path.join(sys._MEIPASS, "ffmpeg.exe")
        if os.path.isfile(candidate):
            return candidate
    try:
        import imageio_ffmpeg
        candidate = imageio_ffmpeg.get_ffmpeg_exe()
        if os.path.isfile(candidate):
            return candidate
    except Exception:
        pass
    raise MediaError("未找到 ffmpeg.exe，请确认它与程序放在同一目录。")


def built_in(name):
    for base in (app_dir(), os.path.dirname(os.path.abspath(__file__))):
        path = os.path.join(base, "resources", name)
        if os.path.isfile(path):
            return path
    return None


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    return None


def _fmt_duration(seconds):
    seconds = max(0, int(seconds))
    return "%02d:%02d:%02d" % (seconds // 3600, (seconds // 60) % 60, seconds % 60)


def probe(path, ffmpeg=None):
    """返回 {'kind', 'width', 'height', 'fps', 'duration'}，失败抛出 MediaError。"""
    if not path or not os.path.isfile(path):
        raise MediaError("找不到文件：" + str(path))
    kind = kind_of(path)
    if kind is None:
        raise MediaError("不支持的文件格式：" + os.path.basename(path))
    if kind == "image":
        try:
            with Image.open(path) as img:
                width, height = img.size
        except Exception as exc:
            raise MediaError("无法读取图片 %s：%s" % (os.path.basename(path), exc))
        if width <= 0 or height <= 0:
            raise MediaError("图片尺寸无效：" + os.path.basename(path))
        return {"kind": "image", "width": width, "height": height,
                "fps": 0.0, "duration": 0.0}

    ffmpeg = ffmpeg or get_ffmpeg()
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW, timeout=30,
        )
    except Exception as exc:
        raise MediaError("无法调用 ffmpeg 解析视频：%s" % exc)
    text = proc.stderr.decode("utf-8", errors="replace")
    vline = next((ln for ln in text.splitlines() if "Video:" in ln), "")
    if not vline:
        raise MediaError("文件中没有可解码的视频流：" + os.path.basename(path))
    m = re.search(r"\b(\d{2,5})x(\d{2,5})\b", vline)
    if not m:
        raise MediaError("无法解析视频尺寸：" + os.path.basename(path))
    width, height = int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", vline)
    fps = max(1.0, min(120.0, float(m.group(1)) if m else 25.0))
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    duration = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) if m else 0.0
    return {"kind": kind, "width": width, "height": height,
            "fps": fps, "duration": duration}


def describe(info):
    if info["kind"] == "image":
        return "图片 %dx%d" % (info["width"], info["height"])
    return "视频 %dx%d，%.0f fps，%s" % (
        info["width"], info["height"], info["fps"], _fmt_duration(info["duration"]))


def grid_for(width, height, max_cols=100, max_rows=40, cell_ratio=0.5):
    """按原图宽高比与 CMD 字符单元格宽高比计算字符网格。"""
    dar = width / float(height)
    cols_per_row = dar / max(0.2, min(1.5, cell_ratio))
    rows = max(4, min(max_rows, int(max_cols / cols_per_row)))
    cols = max(8, min(max_cols, int(rows * cols_per_row)))
    return cols, rows


def _rgb_to_text(rgb, cols, rows, lut):
    img = Image.frombytes("RGB", (cols, rows), rgb)
    chars = img.convert("L").tobytes().translate(lut)
    return "\n".join(
        chars[y * cols:(y + 1) * cols].decode("ascii", errors="replace")
        for y in range(rows)
    )


def iter_text_frames(path, cols=100, rows=40, ramp="fine", start=0.0,
                     step=1, max_frames=0, gamma=1.0, ffmpeg=None):
    """逐帧生成纯 ASCII 文本帧；返回 (序号, 文本) 迭代器。序号从 1 开始。"""
    info = probe(path, ffmpeg)
    if ramp not in RAMPS:
        ramp = "fine"
    lut = build_lut(RAMPS[ramp], gamma)
    step = max(1, int(step))
    cols, rows = grid_for(info["width"], info["height"], cols, rows)

    if info["kind"] == "image":
        with Image.open(path) as img:
            rgb = img.convert("RGB").resize((cols, rows), Image.Resampling.LANCZOS).tobytes()
        yield 1, _rgb_to_text(rgb, cols, rows, lut)
        return

    ffmpeg = ffmpeg or get_ffmpeg()
    cmd = [ffmpeg, "-v", "error", "-nostdin"]
    if start > 0.005:
        cmd += ["-ss", "%.3f" % start]
    cmd += ["-i", path, "-vf", "scale=%d:%d:flags=lanczos" % (cols, rows),
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-fps_mode", "passthrough", "pipe:1"]
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        bufsize=1024 * 1024, creationflags=CREATE_NO_WINDOW,
    )
    index = 0
    emitted = 0
    frame_size = cols * rows * 3
    try:
        while True:
            raw = read_exact(proc.stdout, frame_size)
            if raw is None:
                break
            index += 1
            if (index - 1) % step:
                continue
            emitted += 1
            yield emitted, _rgb_to_text(raw, cols, rows, lut)
            if max_frames and emitted >= max_frames:
                break
    finally:
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except Exception:
            pass


def export_frames(path, out_dir, cols=100, rows=40, ramp="fine",
                  step=1, max_frames=0, gamma=1.0, progress=None, ffmpeg=None):
    """把视频或图片转换为 frame_00001.txt 等纯文本字符帧，返回导出帧数。"""
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    count = 0
    for index, text in iter_text_frames(
        path, cols=cols, rows=rows, ramp=ramp, step=step,
        max_frames=max_frames, gamma=gamma, ffmpeg=ffmpeg,
    ):
        name = "frame_%05d.txt" % index
        with open(os.path.join(out_dir, name), "w", encoding="ascii", newline="\r\n") as fp:
            fp.write(text + "\n")
        count = index
        if progress:
            progress(count)
    with open(os.path.join(out_dir, "说明.txt"), "w", encoding="utf-8", newline="\r\n") as fp:
        fp.write("字符帧导出结果\r\n")
        fp.write("源文件：%s\r\n" % os.path.abspath(path))
        fp.write("帧数：%d\r\n" % count)
        fp.write("字符集：%s\r\n" % ramp)
        fp.write("文件：frame_00001.txt ...\r\n")
    return count
