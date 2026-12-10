# -*- coding: utf-8 -*-
# mybooks-desktop 安装包第三方组件获取（Windows / CI 使用）。
#
# 产物（默认 dist/vendor，供 tools/stage_release.py 组装）：
#   calibre/    calibre portable 7.6 解包后的 Calibre 目录（含 calibre-server.exe）
#   ffmpeg/     ffmpeg.exe（+ ffprobe.exe）
#   webview2/   MicrosoftEdgeWebview2Setup.exe（缺失 Runtime 时由 Inno 静默安装）
#   licenses/   GPL-3.0 全文 + 第三方来源说明
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File installer/fetch_vendor.ps1
#   powershell ... -CalibreVersion 7.6.0 -Stage dist/vendor
param(
    [string]$Stage = "",
    [string]$CalibreVersion = "7.6.0"
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
if (-not $Stage) { $Stage = Join-Path $Repo "dist\vendor" }
$Stage = [System.IO.Path]::GetFullPath($Stage)
$Work = Join-Path $env:TEMP ("mybooks-vendor-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $Work | Out-Null
New-Item -ItemType Directory -Force -Path $Stage | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "calibre") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "ffmpeg") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "webview2") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "licenses") | Out-Null

function Get-File([string]$Url, [string]$OutFile) {
    Write-Host "[vendor] download $Url"
    # curl.exe 在 Windows 10+ 自带，重定向/断点行为比 Invoke-WebRequest 稳
    & curl.exe -L --fail --retry 3 --retry-delay 2 -o $OutFile $Url
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $OutFile) -or (Get-Item $OutFile).Length -le 0) {
        Remove-Item $OutFile -Force -ErrorAction SilentlyContinue
        throw "下载失败：$Url"
    }
}

# ---------------- calibre portable ----------------
# calibre 的 portable installer 是自研 Win32 程序：**argv[1] = 安装目标目录**
# （没有 /S 开关；给了目标目录就是 automated 模式，不弹 UI）。而且它要求
# "<目标>\Calibre Portable" 全路径 < 59 字符，所以目标目录必须短（不能用
# 长长的 %TEMP% 路径）。
$calibreExe = Join-Path $Work "calibre-portable-installer.exe"
Get-File "https://download.calibre-ebook.com/$CalibreVersion/calibre-portable-installer-$CalibreVersion.exe" $calibreExe
$extractDir = Join-Path $env:SystemDrive "mb-calibre-portable"
if (Test-Path $extractDir) { Remove-Item -Recurse -Force $extractDir }
New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
Write-Host "[vendor] extract calibre portable (automated target: $extractDir)"
$proc = Start-Process -FilePath $calibreExe -ArgumentList ('"{0}"' -f $extractDir) -WorkingDirectory $extractDir -Wait -PassThru
Write-Host "[vendor] calibre installer exit=$($proc.ExitCode)"
$server = Get-ChildItem -Path $extractDir -Recurse -Filter "calibre-server.exe" -ErrorAction SilentlyContinue |
    Select-Object -First 1
if (-not $server) {
    throw "calibre portable 解包后找不到 calibre-server.exe（目标目录：$extractDir）"
}
$calibreRoot = Split-Path -Parent $server.FullName
Write-Host "[vendor] calibre root: $calibreRoot"
Copy-Item -Path (Join-Path $calibreRoot "*") -Destination (Join-Path $Stage "calibre") -Recurse -Force
# calibre portable 的 COPYRIGHT/许可文件（存在就带进 licenses）
foreach ($name in @("COPYRIGHT", "LICENSE", "LICENSE.txt", "COPYING")) {
    $p = Join-Path $calibreRoot $name
    if (Test-Path $p) { Copy-Item $p (Join-Path $Stage "licenses\CALIBRE-$name") -Force }
}
Remove-Item -Recurse -Force $extractDir -ErrorAction SilentlyContinue

# ---------------- ffmpeg ----------------
$ffzip = Join-Path $Work "ffmpeg.zip"
Get-File "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" $ffzip
$ffDir = Join-Path $Work "ffmpeg"
Expand-Archive -Path $ffzip -DestinationPath $ffDir -Force
$ff = Get-ChildItem -Path $ffDir -Recurse -Filter "ffmpeg.exe" | Select-Object -First 1
if (-not $ff) { throw "ffmpeg zip 里没有 ffmpeg.exe" }
Copy-Item $ff.FullName (Join-Path $Stage "ffmpeg\ffmpeg.exe") -Force
$fp = Get-ChildItem -Path $ffDir -Recurse -Filter "ffprobe.exe" | Select-Object -First 1
if (-not $fp) { throw "ffmpeg zip 里没有 ffprobe.exe（有声书合并依赖）" }
Copy-Item $fp.FullName (Join-Path $Stage "ffmpeg\ffprobe.exe") -Force
# gyan essentials 是 GPL 构建：带 LICENSE（zip 顶层通常有 LICENSE 文本）
$ffLicense = Get-ChildItem -Path $ffDir -Recurse -Include "LICENSE", "LICENSE.txt", "COPYING.GPLv3" |
    Select-Object -First 1
if ($ffLicense) { Copy-Item $ffLicense.FullName (Join-Path $Stage "licenses\FFMPEG-$($ffLicense.Name)") -Force }

# ---------------- WebView2 Evergreen Bootstrapper ----------------
# Tauri 的 WebView2 安装配置只对 tauri-bundler 生效；本项目用 Inno 自组安装包，
# 由 Inno 在 PrepareToInstall 里检测并静默运行这个 bootstrapper（约 1.9 MB，
# 仅缺 Runtime 的机器需要联网）。官方固定 fwlink；下载后校验微软签名。
$wv2Tmp = Join-Path $Work "MicrosoftEdgeWebview2Setup.exe"
Get-File "https://go.microsoft.com/fwlink/p/?LinkId=2124703" $wv2Tmp
$sig = Get-AuthenticodeSignature $wv2Tmp
if ($sig.Status -ne "Valid" -or -not $sig.SignerCertificate -or $sig.SignerCertificate.Subject -notmatch 'CN=Microsoft Corporation') {
    Remove-Item $wv2Tmp -Force -ErrorAction SilentlyContinue
    throw "WebView2 bootstrapper 签名校验失败：$($sig.Status) / $($sig.SignerCertificate.Subject)"
}
$wv2 = Join-Path $Stage "webview2\MicrosoftEdgeWebview2Setup.exe"
Copy-Item $wv2Tmp $wv2 -Force
$wv2Info = Get-Item $wv2
$wv2Version = $wv2Info.VersionInfo.FileVersion
$wv2Hash = (Get-FileHash $wv2 -Algorithm SHA256).Hash
Write-Host "[vendor] WebView2 bootstrapper: $wv2Version ($($wv2Info.Length) bytes, sha256=$wv2Hash)"

# ---------------- 许可证文本 ----------------
# GPL-3.0 文本随仓（installer/licenses/GPL-3.0.txt）：CI 访问 www.gnu.org
# 偶发被网络策略拒绝，许可证文本没必要每次联网拉。
$gplLocal = Join-Path $PSScriptRoot "licenses\GPL-3.0.txt"
if (Test-Path $gplLocal) {
    Copy-Item $gplLocal (Join-Path $Stage "licenses\GPL-3.0.txt") -Force
} else {
    Get-File "https://www.gnu.org/licenses/gpl-3.0.txt" (Join-Path $Stage "licenses\GPL-3.0.txt")
}

# ---------------- 来源说明 ----------------
@"
calibre $CalibreVersion (portable, unmodified)
  binary:  https://download.calibre-ebook.com/$CalibreVersion/calibre-portable-installer-$CalibreVersion.exe
  source:  https://github.com/kovidgoyal/calibre/tree/v$CalibreVersion
  license: GPL-3.0 (see GPL-3.0.txt); bundled as a separate program, unmodified.

FFmpeg (gyan.dev essentials build, GPL)
  binary:  https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip
  source:  https://www.gyan.dev/ffmpeg/builds/#git-master-builds (build scripts/links)
  license: GPL-3.0-or-later (see FFMPEG-* license files); invoked as a separate
           executable for WMA -> MP3 conversion.

Microsoft Edge WebView2 Evergreen Bootstrapper
  binary:  https://go.microsoft.com/fwlink/p/?LinkId=2124703
  version: $wv2Version
  sha256:  $wv2Hash
  signer:  $($sig.SignerCertificate.Thumbprint)
  license: Microsoft Software License Terms for Microsoft Edge WebView2 Runtime
           (https://developer.microsoft.com/microsoft-edge/webview2/)
  note:    redistributed unmodified; Inno runs it with /silent /install only
           when the WebView2 Runtime is missing.
"@ | Set-Content -Path (Join-Path $Stage "licenses\THIRD-PARTY-SOURCES.txt") -Encoding UTF8

Write-Host "[vendor] OK -> $Stage"
