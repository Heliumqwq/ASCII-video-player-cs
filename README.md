# ASCII-player（C# 界面版）

Windows 桌面版 ASCII 字符视频播放器的 C# WinForms 界面实现，独立版本。界面、功能与交互流程和 Python tkinter 原版保持一致；CMD 播放与字符帧转换继续复用原版未修改的 `ascii_video.py` / `ascii_frames.py`。

原版项目（Python tkinter 界面）在 [Heliumqwq/ASCII-video-player](https://github.com/Heliumqwq/ASCII-video-player)，两个版本目录、程序和仓库相互独立，可以同时使用。

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)

## 运行

双击 `dist/ASCII视频播放器_CSharp.exe`。`dist` 目录里的 `ascii_backend.exe` 和 `resources/bad_apple.mp4` 要和它放在一起。

`ASCII视频播放器_CSharp.exe` 是自包含单文件（win-x64），不需要另外安装 .NET 运行时。`ascii_backend.exe` 已内置 ffmpeg 解码器，不需要额外放 `ffmpeg.exe`；如果 `dist/` 下放了 `ffmpeg.exe`，后端会优先使用它。

## 界面与功能

- 播放来源：本地视频或图片（浏览选择、粘贴路径、清除；路径含中文和空格可用）；内置视频区直接点“播放内置 Bad Apple 视频”开 CMD 窗口播放。
- 字符帧设置：上色模式（局部上色 / 灰度 / 全彩）、字符集（fine / classic / balanced）、CMD 启动后全屏、同步音频。
- 操作：开始播放、导出字符帧（输出 `frame_00001.txt` 等纯文本帧）、停止播放、退出。
- 状态提示：当前文件信息、探测/转换进度、播放窗口关闭提示与错误原因；文件缺失、格式不支持、内置视频或后端缺失、播放窗口被关闭都会在状态栏和弹窗里提示。

CMD 窗口快捷键与完整说明见 [使用说明.txt](使用说明.txt)。

## 目录

```
src/AsciiVideoPlayer.csproj  C# 项目文件（net10.0-windows，WinForms）
src/Program.cs               程序入口
src/MainForm.cs              界面布局、交互与后端调用
src/app.manifest             应用清单
backend/backend_cli.py       后端入口：--probe / --export / 播放
backend/ascii_video.py       CMD 播放后端（与原版逐字节一致）
backend/ascii_frames.py      字符帧转换（与原版逐字节一致）
backend/backend.spec         PyInstaller 配置（内置 ffmpeg）
resources/bad_apple.mp4      内置视频（480x360，30fps，3分39秒）
dist/                        打包结果与使用说明
build.ps1                    一键重新编译与打包
```

## 实现方式

C# 界面只负责窗口、状态与流程控制，不重写媒体处理逻辑：

- 探测文件：`ascii_backend.exe --probe <path>`，返回 UTF-8 的 `RESULT\t<kind>\t<描述>` 或 `ERROR\t<原因>`。
- 播放：`ascii_backend.exe <path> --auto-start --no-prompt --ramp ... --color|--gray|--full-color [--audio] [--no-fullscreen]`，与原版 CMD 后端参数一致。
- 导出字符帧：`ascii_backend.exe --export <path> <out_dir> --ramp ...`，逐帧输出 `PROGRESS`、`DONE` 或 `ERROR`。

启动参数通过 `ProcessStartInfo.ArgumentList` 逐个传递，不做字符串拼接，中文与空格路径不会出错。

## 重新编译

需要 .NET SDK 10、Python 3.13（pillow、pyinstaller），以及放在项目根目录的 `ffmpeg.exe`（约 101MB，未纳入仓库；可用 [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) 打包的 Windows 构建）。

```powershell
.\build.ps1
```

脚本会先用 PyInstaller 生成 `dist\ascii_backend.exe`，再 `dotnet publish` 生成 `dist\ASCII视频播放器_CSharp.exe`，并复制资源与说明。

## 协议

协议是 MIT + No Capture License 1.1（MITNC-1.1，SPDX：`LicenseRef-MITNC-1.1`），见 [LICENSE](LICENSE)。这是源码可见协议（source-available），不是 OSI 开源协议。许可证原文来自 [the-shop/mitnc](https://github.com/the-shop/mitnc) v1.1，版权行已改为本项目作者。

内置视频 `bad_apple.mp4`（Bad Apple!! 影绘 PV）以及 `ascii_backend.exe` 内打包的 ffmpeg 是第三方资源，不适用本协议，版权归各自权利人。
