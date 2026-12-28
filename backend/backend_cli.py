# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
ASCII 字符视频播放器后端入口（C# 界面版使用）
==============================================
复用未修改的 ascii_video.py / ascii_frames.py：
  ascii_backend.exe --probe <path>
  ascii_backend.exe --export <path> <out_dir> [--ramp fine]
  ascii_backend.exe <path> [播放参数...]   （等同原 CMD 播放后端）
"""

import sys


def emit(line):
    out = getattr(sys.stdout, "buffer", None)
    data = (line + "\n").encode("utf-8")
    if out is not None:
        out.write(data)
        out.flush()
    else:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def do_probe(path):
    import ascii_frames as af
    try:
        info = af.probe(path)
        emit("RESULT\t%s\t%s" % (info["kind"], af.describe(info)))
        return 0
    except af.MediaError as exc:
        emit("ERROR\t%s" % exc)
        return 1
    except Exception as exc:
        emit("ERROR\t%s" % exc)
        return 1


def do_export(path, out_dir, ramp):
    import ascii_frames as af

    def progress(count):
        emit("PROGRESS\t%d" % count)

    try:
        count = af.export_frames(path, out_dir, cols=100, rows=40, ramp=ramp, progress=progress)
        emit("DONE\t%d" % count)
        return 0
    except Exception as exc:
        emit("ERROR\t%s" % exc)
        return 1


def main():
    argv = sys.argv[1:]
    if argv and argv[0] == "--probe":
        if len(argv) < 2:
            emit("ERROR\t缺少文件路径")
            return 2
        return do_probe(argv[1])
    if argv and argv[0] == "--export":
        if len(argv) < 3:
            emit("ERROR\t缺少文件路径或输出目录")
            return 2
        ramp = "fine"
        if "--ramp" in argv:
            idx = argv.index("--ramp")
            if idx + 1 < len(argv):
                ramp = argv[idx + 1]
        return do_export(argv[1], argv[2], ramp)

    import ascii_video
    sys.argv = [sys.argv[0]] + argv
    ascii_video.main()


if __name__ == "__main__":
    sys.exit(main())
