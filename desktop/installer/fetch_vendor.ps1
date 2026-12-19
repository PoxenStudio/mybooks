# -*- coding: utf-8 -*-
# mybooks-desktop 安装包第三方组件获取（Windows / CI 使用）。
#
# 产物（默认 dist/vendor，供 tools/stage_release.py 组装）：
#   calibre/    calibre portable 7.6 解包后的 Calibre 目录（含 calibre-server.exe）
#   ffmpeg/     ffmpeg.exe（+ ffprobe.exe）
#   tool-python/ Python 3.13 embeddable + pip（外置工具运行时，MYBOOKS_TOOL_PYTHON）
#   webview2/   MicrosoftEdgeWebview2Setup.exe（缺失 Runtime 时由 Inno 静默安装）
#   licenses/   GPL-3.0 全文 + 第三方来源说明
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File installer/fetch_vendor.ps1
#   powershell ... -CalibreVersion 7.6.0 -Stage dist/vendor
param(
    [string]$Stage = "",
    [string]$CalibreVersion = "7.6.0",
    [string]$FfmpegVersion = "9.1"
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
if (-not $Stage) { $Stage = Join-Path $Repo "dist\vendor" }
$Stage = [System.IO.Path]::GetFullPath($Stage)
$MirrorBase = if ($env:VENDOR_MIRROR_BASE) { $env:VENDOR_MIRROR_BASE } else {
    "https://github.com/PoxenStudio/vendor-binaries/releases/download"
}
$PythonVersion = "3.13.17"
$PipVersion = "26.3.1"
$CalibreAsset = "calibre-portable-installer-$CalibreVersion.exe"
$FfmpegAsset = "ffmpeg-$FfmpegVersion-essentials_build.zip"
$PythonEmbedAsset = "python-$PythonVersion-embed-amd64.zip"
$PipWheelName = "pip-$PipVersion-py3-none-any.whl"
$PipWheelPath = "81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4"
$Sha256 = @{
    "calibre-portable-installer-7.6.0.exe" = "37b18ea02e84f3642f7d0d4020d4a43e89a316247831fd8af005fd469894b30d"
    "ffmpeg-9.1-essentials_build.zip" = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
    "python-3.13.17-embed-amd64.zip" = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
    "pip-26.3.1-py3-none-any.whl" = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
}
foreach ($requiredAsset in @($CalibreAsset, $FfmpegAsset, $PythonEmbedAsset, $PipWheelName)) {
    if (-not $Sha256.ContainsKey($requiredAsset)) {
        throw "缺少固定 SHA-256（请同步更新 fetch_vendor.ps1 的 Sha256 表）：$requiredAsset"
    }
}
$Work = Join-Path $env:TEMP ("mybooks-vendor-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $Work | Out-Null
New-Item -ItemType Directory -Force -Path $Stage | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "calibre") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "ffmpeg") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "webview2") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "licenses") | Out-Null

function Test-Sha256([string]$Path) {
    $name = Split-Path -Leaf $Path
    $expected = $Sha256[$name]
    if (-not $expected) {
        Write-Host "[vendor] no pinned sha256 for $name, skip verify"
        return $true
    }
    $actual = (Get-FileHash $Path -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $expected.ToLower()) {
        Write-Host "[vendor] sha256 mismatch: $name (expected=$expected actual=$actual)"
        return $false
    }
    Write-Host "[vendor] sha256 ok: $name"
    return $true
}

function Get-FileOnce([string]$Url, [string]$OutFile) {
    Remove-Item $OutFile -Force -ErrorAction SilentlyContinue
    Write-Host "[vendor] download $Url"
    # curl.exe 在 Windows 10+ 自带，重定向/断点行为比 Invoke-WebRequest 稳
    & curl.exe -L --fail --connect-timeout 30 --max-time 900 -o $OutFile $Url
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $OutFile) -or (Get-Item $OutFile).Length -le 0) {
        Remove-Item $OutFile -Force -ErrorAction SilentlyContinue
        Write-Host "[vendor] download failed (exit=$LASTEXITCODE): $Url"
        return $false
    }
    if (-not (Test-Sha256 $OutFile)) {
        Remove-Item $OutFile -Force -ErrorAction SilentlyContinue
        return $false
    }
    return $true
}

function Get-File([string[]]$Urls, [string]$OutFile) {
    $delays = @(5, 15, 30)
    for ($attempt = 0; $attempt -lt $delays.Count; $attempt++) {
        foreach ($url in $Urls) {
            if (Get-FileOnce $url $OutFile) { return }
        }
        if ($attempt -lt $delays.Count - 1) {
            Write-Host "[vendor] all urls failed, retry in $($delays[$attempt])s"
            Start-Sleep -Seconds $delays[$attempt]
        }
    }
    throw "下载失败：$($Urls -join ', ')"
}

# ---------------- calibre portable ----------------
# calibre 的 portable installer 是自研 Win32 程序：**argv[1] = 安装目标目录**
# （没有 /S 开关；给了目标目录就是 automated 模式，不弹 UI）。而且它要求
# "<目标>\Calibre Portable" 全路径 < 59 字符，所以目标目录必须短（不能用
# 长长的 %TEMP% 路径）。
$calibreExe = Join-Path $Work $CalibreAsset
Get-File @(
    "$MirrorBase/calibre-$CalibreVersion/$CalibreAsset",
    "https://download.calibre-ebook.com/$CalibreVersion/$CalibreAsset"
) $calibreExe
$calibreHash = (Get-FileHash $calibreExe -Algorithm SHA256).Hash.ToLower()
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
$ffAsset = $FfmpegAsset
$ffzip = Join-Path $Work $ffAsset
$ffUrls = @(
    "$MirrorBase/ffmpeg-$FfmpegVersion/$ffAsset",
    "https://github.com/GyanD/codexffmpeg/releases/download/$FfmpegVersion/$ffAsset",
    "https://www.gyan.dev/ffmpeg/builds/packages/$ffAsset"
)
Get-File $ffUrls $ffzip
$ffHash = (Get-FileHash $ffzip -Algorithm SHA256).Hash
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

# ---------------- tool Python runtime ----------------
# Toolbox 外置工具（如 audiobook_srt 的 faster-whisper）需要可 pip 安装依赖、
# 可起独立子进程的 Python：桌面后端只通过 MYBOOKS_TOOL_PYTHON 暴露解释器路径，
# 不放进系统 PATH，也不掺进 PyInstaller 后端。用官方 Windows embeddable 3.13
# （与后端 CI 同 minor）+ 钉版本的纯 Python pip wheel；嵌入包的 ._pth 固定
# sys.path 且不读取 PYTHONPATH，需显式列出 Lib\site-packages 并 import site。
$pyZip = Join-Path $Work $PythonEmbedAsset
Get-File @(
    "https://mirrors.huaweicloud.com/python/$PythonVersion/$PythonEmbedAsset",
    "https://www.python.org/ftp/python/$PythonVersion/$PythonEmbedAsset",
    "https://mirrors.aliyun.com/python-release/windows/$PythonEmbedAsset"
) $pyZip
$pyHash = (Get-FileHash $pyZip -Algorithm SHA256).Hash.ToLower()
$pyDir = Join-Path $Stage "tool-python"
if (Test-Path $pyDir) { Remove-Item -Recurse -Force $pyDir }
Expand-Archive -Path $pyZip -DestinationPath $pyDir -Force
$pyExe = Join-Path $pyDir "python.exe"
$pth = Get-ChildItem -Path $pyDir -Filter "python*._pth" | Select-Object -First 1
if (-not (Test-Path $pyExe) -or -not $pth) {
    throw "tool-python 解包后布局异常（缺 python.exe 或 ._pth）：$pyDir"
}
$pthBase = $pth.Name -replace '\._pth$', ''
@("$pthBase.zip", ".", "Lib\site-packages", "import site") |
    Set-Content -Path $pth.FullName -Encoding ASCII
$siteDir = Join-Path $pyDir "Lib\site-packages"
New-Item -ItemType Directory -Force -Path $siteDir | Out-Null
$pipWhl = Join-Path $Work $PipWheelName
Get-File @(
    "https://repo.huaweicloud.com/repository/pypi/packages/$PipWheelPath/$PipWheelName",
    "https://pypi.tuna.tsinghua.edu.cn/packages/$PipWheelPath/$PipWheelName",
    "https://files.pythonhosted.org/packages/$PipWheelPath/$PipWheelName"
) $pipWhl
$pipHash = (Get-FileHash $pipWhl -Algorithm SHA256).Hash.ToLower()
# Expand-Archive 只认 .zip；whl 本质是 zip，复制成 .zip 再解进 site-packages。
$pipZip = $pipWhl + ".zip"
Copy-Item $pipWhl $pipZip -Force
Expand-Archive -Path $pipZip -DestinationPath $siteDir -Force
Remove-Item $pipZip -Force -ErrorAction SilentlyContinue
if (-not (Test-Path (Join-Path $siteDir "pip\__init__.py"))) {
    throw "pip wheel 解包后找不到 pip/__init__.py：$siteDir"
}
Copy-Item (Join-Path $pyDir "LICENSE.txt") (Join-Path $Stage "licenses\PYTHON-LICENSE.txt") -Force
# pip wheel 的 dist-info/licenses 里是 pip 自身与 vendored 依赖的全部许可文本。
$pipLicDir = Join-Path $siteDir "pip-$PipVersion.dist-info\licenses"
$pipLicDst = Join-Path $Stage "licenses\PIP-LICENSES"
if (-not (Test-Path $pipLicDir)) {
    throw "pip wheel 缺少 dist-info/licenses：$pipLicDir"
}
if (Test-Path $pipLicDst) { Remove-Item -Recurse -Force $pipLicDst }
Copy-Item $pipLicDir $pipLicDst -Recurse -Force
& $pyExe -m pip --version
if ($LASTEXITCODE -ne 0) { throw "tool-python pip 自检失败（exit=$LASTEXITCODE）" }
& $pyExe -c "import ssl, sqlite3"
if ($LASTEXITCODE -ne 0) { throw "tool-python ssl/sqlite3 自检失败（exit=$LASTEXITCODE）" }
Write-Host "[vendor] tool-python: Python $PythonVersion + pip $PipVersion"

# ---------------- WebView2 Evergreen Bootstrapper ----------------
# Tauri 的 WebView2 安装配置只对 tauri-bundler 生效；本项目用 Inno 自组安装包，
# 由 Inno 在 PrepareToInstall 里检测并静默运行这个 bootstrapper（约 1.9 MB，
# 仅缺 Runtime 的机器需要联网）。官方固定 fwlink；下载后校验微软签名。
$wv2Tmp = Join-Path $Work "MicrosoftEdgeWebview2Setup.exe"
Get-File @("https://go.microsoft.com/fwlink/p/?LinkId=2124703") $wv2Tmp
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
    Get-File @("https://www.gnu.org/licenses/gpl-3.0.txt") (Join-Path $Stage "licenses\GPL-3.0.txt")
}

# ---------------- 来源说明 ----------------
@"
calibre $CalibreVersion (portable, unmodified)
  binary:  https://download.calibre-ebook.com/$CalibreVersion/calibre-portable-installer-$CalibreVersion.exe
  mirror:  $MirrorBase/calibre-$CalibreVersion/calibre-portable-installer-$CalibreVersion.exe
  sha256:  $calibreHash
  source:  https://github.com/kovidgoyal/calibre/tree/v$CalibreVersion
  license: GPL-3.0 (see GPL-3.0.txt); bundled as a separate program, unmodified.

FFmpeg (gyan.dev essentials build, GPL)
  binary:  https://github.com/GyanD/codexffmpeg/releases/download/$FfmpegVersion/ffmpeg-$FfmpegVersion-essentials_build.zip
  mirror:  https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-$FfmpegVersion-essentials_build.zip
  version: $FfmpegVersion
  sha256:  $ffHash
  source:  https://www.gyan.dev/ffmpeg/builds/#git-master-builds (build scripts/links)
  license: GPL-3.0-or-later (see FFMPEG-* license files); invoked as a separate
           executable for WMA -> MP3 conversion.

Python $PythonVersion (Windows embeddable package)
  binary:  https://www.python.org/ftp/python/$PythonVersion/$PythonEmbedAsset
  mirror:  https://mirrors.huaweicloud.com/python/$PythonVersion/$PythonEmbedAsset
  sha256:  $pyHash
  license: PSF-2.0 (see PYTHON-LICENSE.txt); bundled as a separate program.
  note:    interpreter binaries are unmodified; the build rewrites python313._pth
           (adds Lib\site-packages + import site) so pip can load, and extracts the
           pip wheel below into tool-python/Lib/site-packages.

pip $PipVersion (pure-Python wheel, extracted into tool-python/Lib/site-packages)
  binary:  https://files.pythonhosted.org/packages/$PipWheelPath/$PipWheelName
  sha256:  $pipHash
  license: MIT (see PIP-LICENSES/LICENSE.txt; vendored dependencies keep their own
           licenses under PIP-LICENSES/src/pip/_vendor/ and pip-*.dist-info/licenses/)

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
