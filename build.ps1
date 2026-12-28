# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
# 重新编译 C# 界面与后端，并组装 dist 目录。
# 需要：.NET SDK 10、Python 3.13（pillow、pyinstaller）、项目根目录下的 ffmpeg.exe

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

if (-not (Test-Path "ffmpeg.exe")) {
    throw "未找到 ffmpeg.exe，请把它放在项目根目录后再运行。"
}

$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }

Write-Host "[1/3] 打包后端 ascii_backend.exe ..."
& $py -m PyInstaller --noconfirm --clean --distpath dist --workpath build\backend backend\backend.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败（退出码 $LASTEXITCODE）。" }

Write-Host "[2/3] 发布 C# 界面 ASCII视频播放器_CSharp.exe ..."
dotnet publish src\AsciiVideoPlayer.csproj -c Release -r win-x64 --self-contained true `
    -p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true `
    -p:IncludeNativeLibrariesForSelfExtract=true -p:DebugType=none -p:DebugSymbols=false `
    -o build\publish
if ($LASTEXITCODE -ne 0) { throw "dotnet publish 失败（退出码 $LASTEXITCODE）。" }
Copy-Item "build\publish\ASCII视频播放器_CSharp.exe" "dist\ASCII视频播放器_CSharp.exe" -Force

Write-Host "[3/3] 复制资源与说明 ..."
New-Item -ItemType Directory -Force "dist\resources" | Out-Null
Copy-Item "resources\bad_apple.mp4" "dist\resources\bad_apple.mp4" -Force
Copy-Item "使用说明.txt" "dist\使用说明.txt" -Force

Write-Host "打包完成：$PSScriptRoot\dist"
