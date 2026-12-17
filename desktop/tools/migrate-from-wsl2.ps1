#requires -Version 5.1
<#
.SYNOPSIS
    旧版 MyBooks WSL2 服务 -> MyBooks 桌面版 数据迁移。

.DESCRIPTION
    旧版 WSL2 安装器把 <安装目录>\data 绑定挂载到容器 /data，所以站点数据
    全部落在 Windows 本地磁盘上，迁移不需要进入 WSL 的 ext4 文件系统。本脚本
    在停止旧 WSL 实例后，按桌面版布局复制：

        <旧>\data\books\library                    -> <新>\library
        <旧>\data\books\calibre-webserver.db       -> <新>\data\calibre-webserver.db
        <旧>\data\books\settings\auto.py           -> <新>\data\settings\auto.py
        <旧>\data\books\{resources,logo,audios,ssl,upload,imports}
                                                   -> <新>\data\...
        <旧>\data\{sync,cache}                     -> <新>\data\{sync,cache}

    源目录只读：不删除、不修改。目标目录非空时默认拒绝执行；指定 -Force 会
    先把目标 data/library 改名为 *.pre-migrate-<时间> 备份，再复制。

.PARAMETER Source
    旧版安装目录、旧版 data 目录，或旧版 data\books 目录。
    默认从注册表 "MyBooks Service" / %LOCALAPPDATA%\MyBooks Service 自动检测。

.PARAMETER TargetAppDir
    桌面版安装目录（含 MyBooks.exe 与 backend\mybooks-backend.exe）。
    默认从注册表 "MyBooks Desktop" / %LOCALAPPDATA%\Programs\MyBooks 自动检测。

.PARAMETER DataDir
    桌面版数据目录。默认依次取环境变量 MYBOOKS_DATA_DIR、
    %APPDATA%\top.mybooks.desktop\desktop.json 的 dataDir（installRoot 属于
    本安装，或 dataDir/library 同时等于本安装默认值；后者兼容无 installRoot
    的旧配置）、<TargetAppDir>\data。

.PARAMETER LibraryDir
    桌面版书库目录。默认依次取环境变量 MYBOOKS_LIBRARY、
    desktop.json 的 library（同样要求 installRoot 属于本安装，或两条路径
    同时等于本安装默认值）、<TargetAppDir>\library（过长时回退
    %USERPROFILE%\MyBooks Library）。

.PARAMETER WslDistro
    旧版 WSL 发行版名，默认 MyBooksService。

.PARAMETER Force
    目标 data/library 非空时，先改名备份再覆盖。

.PARAMETER DryRun
    只打印迁移计划与预计大小，不写任何文件。

.PARAMETER IncludeTools
    同时迁移外置工具目录（<旧>\data\books\tools 与 <旧>\data\toolbox）。
    注意：工具依赖可能是 Linux wheel，迁移后仍建议在桌面版重新安装工具。

.PARAMETER IncludeCache
    迁移 cache 目录（封面缩略图等，可由程序重建，默认不迁）。

.PARAMETER SkipAudios
    不迁移生成的有声书音频（audios 可能很大）。

.PARAMETER NoWslStop
    不自动执行 wsl --terminate <WslDistro>。仅在你确认旧服务已停止时使用。

.PARAMETER VerifyLibrary
    迁移完成后调用新安装的 calibredb check_library 校验书库（大库较慢）。

.PARAMETER Pause
    结束前等待回车（双击启动时由 migrate-from-wsl2.cmd 传入）。

.PARAMETER SkipProcessCheck
    跳过「桌面版/自带 calibre-server 正在运行」的进程检查。仅供自动化测试使用；
    正常运行不要加，否则可能复制到被占用的数据库。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\migrate-from-wsl2.ps1 -DryRun

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\migrate-from-wsl2.ps1 -Force
#>
[CmdletBinding()]
param(
    [string]$Source = "",
    [string]$TargetAppDir = "",
    [string]$DataDir = "",
    [string]$LibraryDir = "",
    [string]$WslDistro = "MyBooksService",
    [switch]$Force,
    [switch]$DryRun,
    [switch]$IncludeTools,
    [switch]$IncludeCache,
    [switch]$SkipAudios,
    [switch]$NoWslStop,
    [switch]$VerifyLibrary,
    [switch]$SkipProcessCheck,
    [switch]$Pause
)

$ErrorActionPreference = "Stop"
$script:Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$script:LogFile = Join-Path ([IO.Path]::GetTempPath()) ("mybooks-migrate-{0}.log" -f $script:Stamp)
$script:Plan = @()
$script:Backups = @()

# ---------------------------------------------------------------- 输出 / 错误

function Write-Log {
    param(
        [Parameter(Mandatory = $true)][string]$Message,
        [ValidateSet("INFO", "WARN", "ERROR", "STEP")][string]$Level = "INFO"
    )
    $line = "[{0}] [{1}] {2}" -f (Get-Date -Format "HH:mm:ss"), $Level, $Message
    switch ($Level) {
        "ERROR" { Write-Host $line -ForegroundColor Red }
        "WARN"  { Write-Host $line -ForegroundColor Yellow }
        "STEP"  { Write-Host $line -ForegroundColor Cyan }
        default { Write-Host $line }
    }
    try {
        Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    } catch {
        # 日志写不进去不能影响迁移本身
    }
}

function New-MigrationError {
    param([string]$Message, [int]$Code = 1)
    $err = New-Object System.Exception $Message
    $err.Data["ExitCode"] = $Code
    return $err
}

function Format-Bytes {
    param([long]$Bytes)
    if ($Bytes -ge 1GB) { return ("{0:N2} GB" -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ("{0:N1} MB" -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ("{0:N0} KB" -f ($Bytes / 1KB)) }
    return ("{0} B" -f $Bytes)
}

# ---------------------------------------------------------------- 路径 / 检测

function Resolve-InputPath {
    param([string]$Path)
    $expanded = [Environment]::ExpandEnvironmentVariables($Path.Trim().Trim('"'))
    return [IO.Path]::GetFullPath($expanded)
}

function Get-UninstallLocation {
    param([string]$KeyName)
    $roots = @(
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    )
    foreach ($root in $roots) {
        $key = Join-Path $root $KeyName
        try {
            $props = Get-ItemProperty -LiteralPath $key -ErrorAction Stop
            if ($props.InstallLocation) { return [string]$props.InstallLocation }
        } catch {
        }
    }
    return ""
}

function Find-UninstallByDisplayName {
    param([string]$Pattern)
    $roots = @(
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    )
    $found = @()
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $keys = Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue
        foreach ($key in $keys) {
            $props = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
            if ($props -and $props.DisplayName -match $Pattern -and $props.InstallLocation) {
                $found += [string]$props.InstallLocation
            }
        }
    }
    return $found
}

function Resolve-OldDataRoot {
    param([string]$Path)
    $root = Resolve-InputPath $Path
    if (Test-Path -LiteralPath (Join-Path $root "books\library\metadata.db")) { return $root }
    if (Test-Path -LiteralPath (Join-Path $root "data\books\library\metadata.db")) {
        return (Join-Path $root "data")
    }
    if (Test-Path -LiteralPath (Join-Path $root "library\metadata.db")) {
        if ((Split-Path -Leaf $root) -eq "books") { return (Split-Path -Parent $root) }
        return $root
    }
    return ""
}

function Find-OldDataRoot {
    $candidates = New-Object System.Collections.Generic.List[string]
    $location = Get-UninstallLocation "MyBooks Service_is1"
    if ($location) { $candidates.Add($location) }
    foreach ($item in (Find-UninstallByDisplayName '^MyBooks Service$')) {
        $candidates.Add($item)
    }
    $default = Join-Path $env:LOCALAPPDATA "MyBooks Service"
    $candidates.Add($default)

    foreach ($candidate in $candidates) {
        if (-not $candidate) { continue }
        try {
            $root = Resolve-OldDataRoot $candidate
            if ($root) { return $root }
        } catch {
        }
    }
    return ""
}

function Find-TargetAppDir {
    $candidates = @()
    $location = Get-UninstallLocation "{6F1B8C2E-4D3A-4C9B-9E27-0A5B4C8D1E63}_is1"
    if ($location) { $candidates += $location }
    foreach ($item in (Find-UninstallByDisplayName '^MyBooks Desktop$')) {
        $candidates += $item
    }
    $candidates += (Join-Path $env:LOCALAPPDATA "Programs\MyBooks")

    foreach ($candidate in $candidates) {
        if (-not $candidate) { continue }
        try {
            $root = Resolve-InputPath $candidate
            $exe = Join-Path $root "MyBooks.exe"
            if (-not (Test-Path -LiteralPath $exe)) {
                $exe = Join-Path $root "mybooks-desktop.exe"
            }
            $backend = Join-Path $root "backend\mybooks-backend.exe"
            if ((Test-Path -LiteralPath $exe) -and (Test-Path -LiteralPath $backend)) {
                return $root
            }
        } catch {
        }
    }
    return ""
}

function Read-DesktopConfig {
    $path = Join-Path $env:APPDATA "top.mybooks.desktop\desktop.json"
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try {
        return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json)
    } catch {
        Write-Log ("读取 desktop.json 失败，忽略：{0}" -f $_.Exception.Message) WARN
        return $null
    }
}

function Test-DirHasContent {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if (-not $item) { return $false }
    if (-not $item.PSIsContainer) { return $true }
    $children = Get-ChildItem -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $children) { return $false }
    return (@($children).Count -gt 0)
}

function Test-PathInside {
    param([string]$Child, [string]$Parent)
    $sep = [IO.Path]::DirectorySeparatorChar
    $childFull = [IO.Path]::GetFullPath($Child).TrimEnd($sep)
    $parentFull = [IO.Path]::GetFullPath($Parent).TrimEnd($sep)
    if ($childFull.Equals($parentFull, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    return $childFull.StartsWith($parentFull + $sep, [StringComparison]::OrdinalIgnoreCase)
}

function Resolve-ExistingPath {
    # 把路径中已存在的前缀展开为 junction/符号链接的真实目标（可嵌套）。
    param([string]$Path)
    $full = [IO.Path]::GetFullPath($Path)
    $sep = [IO.Path]::DirectorySeparatorChar
    $root = [IO.Path]::GetPathRoot($full)
    $parts = $full.Substring($root.Length).Split(
        [char[]]@($sep), [StringSplitOptions]::RemoveEmptyEntries)
    $current = $root
    foreach ($part in $parts) {
        $next = Join-Path $current $part
        $item = Get-Item -LiteralPath $next -Force -ErrorAction SilentlyContinue
        if (-not $item) { $current = $next; continue }
        $target = $null
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            $target = @($item.Target) | Select-Object -First 1
        }
        if ($target) {
            if (-not [IO.Path]::IsPathRooted($target)) {
                $target = Join-Path (Split-Path -Parent $next) $target
            }
            $current = [IO.Path]::GetFullPath($target)
        } else {
            $current = $next
        }
    }
    return $current
}

function Test-SamePath {
    # 与 Tauri 壳的 same_path 对齐：trim + 去尾分隔符 + Unicode 小写比较。
    # Rust 用 to_lowercase()，这里用 ToLowerInvariant() 后做 Ordinal 比较。
    param([string]$Left, [string]$Right)
    $a = ([string]$Left).Trim().TrimEnd([char[]]@('\', '/'))
    $b = ([string]$Right).Trim().TrimEnd([char[]]@('\', '/'))
    if (-not $a -or -not $b) { return $false }
    return [string]::Equals($a.ToLowerInvariant(), $b.ToLowerInvariant(),
        [StringComparison]::Ordinal)
}

function Get-ScalarLength {
    # Rust 的 chars().count() 按 Unicode 标量值计数；PowerShell 的 .Length
    # 是 UTF-16 代码单元，增补平面字符会多算 1。
    param([string]$Value)
    $count = 0
    foreach ($ch in ([string]$Value).ToCharArray()) {
        if ([char]::IsHighSurrogate($ch)) { continue }
        $count++
    }
    return $count
}

# ---------------------------------------------------------------- 统计 / 校验

function Get-TreeStats {
    param([string]$Path)
    $files = 0L
    $bytes = 0L
    try {
        $measure = Get-ChildItem -LiteralPath $Path -Recurse -Force -File -ErrorAction SilentlyContinue |
            Measure-Object -Property Length -Sum
        if ($measure) {
            $files = [long]$measure.Count
            if ($measure.Sum) { $bytes = [long]$measure.Sum }
        }
    } catch {
        Write-Log ("统计目录失败（不影响迁移）：{0} - {1}" -f $Path, $_.Exception.Message) WARN
    }
    return [pscustomobject]@{ Files = $files; Bytes = $bytes }
}

function Assert-SqliteHeader {
    param([string]$Path)
    $stream = $null
    try {
        $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        $buffer = New-Object byte[] 16
        $read = $stream.Read($buffer, 0, 16)
        if ($read -lt 15) {
            throw (New-MigrationError ("不是有效的 SQLite 文件（太短）：{0}" -f $Path) 4)
        }
        $magic = [Text.Encoding]::ASCII.GetString($buffer, 0, 15)
        if ($magic -ne "SQLite format 3") {
            throw (New-MigrationError ("不是有效的 SQLite 文件：{0}" -f $Path) 4)
        }
    } finally {
        if ($stream) { $stream.Dispose() }
    }
}

function Assert-NoMyBooksProcesses {
    if ($SkipProcessCheck) {
        Write-Log "已按 -SkipProcessCheck 跳过进程检查。" WARN
        return
    }
    $running = @()
    foreach ($name in @("MyBooks", "mybooks-desktop", "mybooks-backend")) {
        if (Get-Process -Name $name -ErrorAction SilentlyContinue) { $running += $name }
    }
    # calibre-server 只拦桌面版自带的那份：用户自己运行的 Calibre content server
    # 不应阻塞迁移（它不持有目标目录里的文件）。
    $bundledCalibre = Join-Path $appDir "calibre"
    foreach ($proc in @(Get-Process -Name "calibre-server" -ErrorAction SilentlyContinue)) {
        $path = ""
        try { $path = [IO.Path]::GetFullPath($proc.Path) } catch { }
        if ($path -and (Test-PathInside $path $bundledCalibre)) {
            $running += "calibre-server"
        }
    }
    if ($running.Count -gt 0) {
        throw (New-MigrationError (
            "以下进程仍在运行：{0}。`r`n请先退出 MyBooks 桌面版（含托盘图标），再重新运行迁移。" -f ($running -join ", ")
        ) 1)
    }
}

function Assert-FreeSpace {
    param([string]$TargetPath, [long]$NeededBytes)
    if ($NeededBytes -le 0) { return }
    try {
        $root = [IO.Path]::GetPathRoot($TargetPath)
        if (-not $root -or -not $root.EndsWith(":\")) { return }
        $drive = Get-PSDrive -Name $root.Substring(0, 1) -ErrorAction SilentlyContinue
        if (-not $drive -or $null -eq $drive.Free) { return }
        $free = [long]$drive.Free
        $needed = [long]($NeededBytes * 1.05)
        Write-Log ("目标磁盘剩余 {0}，预计需要 {1}" -f (Format-Bytes $free), (Format-Bytes $needed))
        if ($free -lt $needed) {
            throw (New-MigrationError (
                "目标磁盘空间不足：剩余 {0}，需要 {1}。`r`n可先指定 -LibraryDir 到空间更大的磁盘。" -f (Format-Bytes $free), (Format-Bytes $needed)
            ) 1)
        }
    } catch [System.Management.Automation.DriveNotFoundException] {
    }
}

# ---------------------------------------------------------------- 复制

function Invoke-Robocopy {
    param(
        [string]$SourceDir,
        [string]$DestinationDir,
        [string[]]$Extra = @()
    )
    New-Item -ItemType Directory -Path $DestinationDir -Force | Out-Null
    $robocopyArgs = @(
        $SourceDir, $DestinationDir,
        "/E", "/COPY:DAT", "/DCOPY:DAT", "/R:2", "/W:2", "/MT:8", "/XJ", "/NP", "/NFL", "/NDL"
    ) + $Extra
    Write-Log ("复制：{0} -> {1}" -f $SourceDir, $DestinationDir) STEP
    & robocopy.exe @robocopyArgs | Out-Host
    $code = $LASTEXITCODE
    if ($code -ge 8) {
        throw (New-MigrationError ("robocopy 失败（exit={0}）：{1}" -f $code, $SourceDir) 3)
    }
    Write-Log ("robocopy 完成（exit={0}）" -f $code)
}

function Copy-Database {
    param([string]$SourceDb, [string]$DestinationDb)
    $dir = Split-Path -Parent $DestinationDb
    New-Item -ItemType Directory -Path $dir -Force | Out-Null

    $tmp = "$DestinationDb.migrating"
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
    Copy-Item -LiteralPath $SourceDb -Destination $tmp -Force
    $srcLen = (Get-Item -LiteralPath $SourceDb).Length
    $tmpLen = (Get-Item -LiteralPath $tmp).Length
    if ($srcLen -ne $tmpLen) {
        throw (New-MigrationError ("数据库复制不完整：源 {0} 字节，临时文件 {1} 字节" -f $srcLen, $tmpLen) 3)
    }
    Assert-SqliteHeader $tmp

    $sidecars = @("-wal", "-journal")
    $copiedSidecars = @()
    foreach ($suffix in $sidecars) {
        $sourceSidecar = "$SourceDb$suffix"
        if (Test-Path -LiteralPath $sourceSidecar) {
            Copy-Item -LiteralPath $sourceSidecar -Destination "$tmp$suffix" -Force
            $copiedSidecars += $suffix
        }
    }

    # 清理目标里的旧库与残留 sidecar（-shm 不复制，但目标上的陈旧 -shm 必须删）
    foreach ($suffix in @("", "-wal", "-shm", "-journal")) {
        $old = "$DestinationDb$suffix"
        if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Force }
    }
    Move-Item -LiteralPath $tmp -Destination $DestinationDb
    foreach ($suffix in $copiedSidecars) {
        Move-Item -LiteralPath "$tmp$suffix" -Destination "$DestinationDb$suffix"
    }
    Write-Log ("用户数据库已复制：{0}" -f (Format-Bytes $srcLen)) STEP
}

function Add-DirPlan {
    param(
        [string]$Name,
        [string]$SourceDir,
        [string]$DestinationDir,
        [string[]]$Extra = @(),
        [bool]$Verify = $true
    )
    if (Test-Path -LiteralPath $SourceDir -PathType Container) {
        $stats = Get-TreeStats $SourceDir
        $script:Plan += [pscustomobject]@{
            Kind        = "dir"
            Name        = $Name
            Source      = $SourceDir
            Destination = $DestinationDir
            Extra       = $Extra
            Verify      = $Verify
            SourceStats = $stats
        }
    } else {
        Write-Log ("跳过（旧版没有该目录）：{0}" -f $Name)
    }
}

function Backup-TargetPath {
    param([string]$Path)
    $backup = "$Path.pre-migrate-$script:Stamp"
    $index = 1
    while (Test-Path -LiteralPath $backup) {
        $backup = "$Path.pre-migrate-$script:Stamp-$index"
        $index++
    }
    Move-Item -LiteralPath $Path -Destination $backup
    Write-Log ("已备份：{0} -> {1}" -f $Path, $backup) WARN
    return $backup
}

function Update-MigratedAutoSettings {
    param([string]$Path)
    $content = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
    $append = ""
    if ($content -notmatch "MyBooks 迁移工具追加：auto 不是可用 locale") {
        $hasKey = $content -match "site_language"
        $isAuto = $content -match "site_language['""]?\s*:\s*['""]auto['""]"
        if (-not ($hasKey -and -not $isAuto)) {
            # "auto" 不是真实存在的 locale 文件（前端会 import locales/auto.json 失败），
            # 迁移时落回简体中文；用户之后可在设置页改回英文。
            $append += "`r`n# 由 MyBooks 迁移工具追加：auto 不是可用 locale`r`n" +
                       "if settings.get('site_language') in (None, '', 'auto'):`r`n" +
                       "    settings['site_language'] = 'zh'`r`n"
        }
    }
    if ($content -notmatch "MyBooks 迁移工具追加：桌面端不适用旧容器设置 v2") {
        # 旧容器 auto.py 会整份落盘容器路径与服务器默认开关；清掉这些键，
        # 让桌面端按本机默认值重新生成（导入目录、版本检查、工具商店开关）。
        $append += "`r`n# 由 MyBooks 迁移工具追加：桌面端不适用旧容器设置 v2`r`n" +
                   "settings.pop('AUTO_CHECKING_NEW_VERSION', None)`r`n" +
                   "settings.pop('ENABLE_TOOLBOX_STORE', None)`r`n" +
                   "settings.pop('scan_upload_path', None)`r`n"
    }
    if (-not $append) { return }
    [IO.File]::AppendAllText($Path, $append, (New-Object Text.UTF8Encoding($false)))
    Write-Log "已修正迁移的 auto.py（站点语言/桌面默认设置）。" WARN
}

function Assert-TreeMatches {
    param($Item)
    $source = $Item.SourceStats
    $dest = Get-TreeStats $Item.Destination
    if ($source.Files -ne $dest.Files -or $source.Bytes -ne $dest.Bytes) {
        throw (New-MigrationError (
            "复制校验不一致：{0}`r`n  源：{1} 个文件 / {2}`r`n  目标：{3} 个文件 / {4}" -f `
            $Item.Name, $source.Files, (Format-Bytes $source.Bytes), $dest.Files, (Format-Bytes $dest.Bytes)
        ) 4)
    }
    Write-Log ("校验通过：{0}（{1} 个文件，{2}）" -f $Item.Name, $dest.Files, (Format-Bytes $dest.Bytes))
}

# ---------------------------------------------------------------- 主流程

function Invoke-Migration {
    Write-Log "MyBooks 桌面版迁移工具（WSL2 -> Windows）" STEP
    Write-Log ("日志文件：{0}" -f $script:LogFile)

    # 1. 旧版数据
    $oldData = ""
    if ($Source) {
        $oldData = Resolve-OldDataRoot $Source
        if (-not $oldData) {
            throw (New-MigrationError (
                "无法识别旧版数据目录：{0}`r`n该目录下应存在 books\library\metadata.db。" -f $Source
            ) 1)
        }
    } else {
        $oldData = Find-OldDataRoot
        if (-not $oldData) {
            throw (New-MigrationError (
                "没有找到旧版 MyBooks WSL2 数据。`r`n" +
                "如果旧版装在自定义位置，请用 -Source 指定旧安装目录或 data 目录。"
            ) 1)
        }
    }
    $oldBooks = Join-Path $oldData "books"
    $oldLibrary = Join-Path $oldBooks "library"
    $oldDb = Join-Path $oldBooks "calibre-webserver.db"
    $oldAuto = Join-Path $oldBooks "settings\auto.py"

    if (-not (Test-Path -LiteralPath (Join-Path $oldLibrary "metadata.db"))) {
        throw (New-MigrationError ("旧版书库不存在或缺少 metadata.db：{0}" -f $oldLibrary) 1)
    }
    if (-not (Test-Path -LiteralPath $oldDb)) {
        throw (New-MigrationError ("旧版用户数据库不存在：{0}" -f $oldDb) 1)
    }

    Write-Log ("旧版数据目录：{0}" -f $oldData) STEP

    # 2. 桌面版安装与目标路径
    $appDir = ""
    if ($TargetAppDir) {
        $appDir = Resolve-InputPath $TargetAppDir
    } else {
        $appDir = Find-TargetAppDir
    }
    if (-not $appDir) {
        throw (New-MigrationError (
            "没有找到 MyBooks 桌面版安装目录。`r`n请先安装桌面版，或用 -TargetAppDir 指定安装目录。"
        ) 1)
    }
    $desktopExe = Join-Path $appDir "MyBooks.exe"
    if (-not (Test-Path -LiteralPath $desktopExe)) {
        $desktopExe = Join-Path $appDir "mybooks-desktop.exe"
    }
    if (-not (Test-Path -LiteralPath $desktopExe)) {
        throw (New-MigrationError ("桌面版安装目录缺少 MyBooks.exe：{0}" -f $appDir) 1)
    }
    if (-not (Test-Path -LiteralPath (Join-Path $appDir "backend\mybooks-backend.exe"))) {
        throw (New-MigrationError ("桌面版安装不完整，缺少 backend\mybooks-backend.exe：{0}" -f $appDir) 1)
    }

    $desktopCfg = Read-DesktopConfig

    # 与 Tauri 壳 install_dir() 一致：MYBOOKS_APP_DIR 非空时原样使用
    # （不做环境变量展开/GetFullPath 规范化），否则用 MyBooks.exe 所在目录。
    $installRoot = $appDir
    $appDirOverride = [string]$env:MYBOOKS_APP_DIR
    if ($appDirOverride.Trim()) {
        $installRoot = $appDirOverride.Trim()
        if (-not [IO.Path]::IsPathRooted($installRoot)) {
            Write-Log ("MYBOOKS_APP_DIR 是相对路径（{0}），将按当前目录解析；建议用绝对路径。" -f $installRoot) WARN
        }
    }
    $defaultData = Join-Path $installRoot "data"
    $defaultLibraryCandidate = Join-Path $installRoot "library"
    if ((Get-ScalarLength $defaultLibraryCandidate) -lt 75) {
        $defaultLibrary = $defaultLibraryCandidate
    } elseif ($null -ne $env:USERPROFILE) {
        # 与 Rust format!("{v}\\MyBooks Library") 一致：空值也按已设置处理
        $defaultLibrary = "$($env:USERPROFILE)\MyBooks Library"
    } else {
        $defaultLibrary = "C:\MyBooks Library"
    }

    # desktop.json 按 Tauri identifier 存放，和安装目录无关。上游壳会给配置写
    # installRoot：路径等于本安装默认值、或 installRoot 等于本安装时才会沿用，
    # 否则视为上一个安装的配置并重建为 {app}\data / {app}\library。迁移脚本必须
    # 用同一套判断，否则会把数据写到壳之后不会读取的旧目录。
    $configUsable = $false
    if ($desktopCfg) {
        $cfgData = [string]$desktopCfg.dataDir
        $cfgLibrary = [string]$desktopCfg.library
        $cfgRoot = [string]$desktopCfg.installRoot
        if ((Test-SamePath $cfgData $defaultData) -and
            (Test-SamePath $cfgLibrary $defaultLibrary)) {
            $configUsable = $true
        } elseif (Test-SamePath $cfgRoot $installRoot) {
            $configUsable = $true
        } else {
            $msg = ("desktop.json 属于另一个安装（installRoot='{0}'，当前='{1}'），" +
                    "忽略其中的数据/书库路径，按本安装默认路径迁移。") -f $cfgRoot, $installRoot
            Write-Log $msg WARN
        }
    }

    if ($DataDir) {
        $targetData = Resolve-InputPath $DataDir
    } elseif ($env:MYBOOKS_DATA_DIR) {
        $targetData = Resolve-InputPath $env:MYBOOKS_DATA_DIR
    } elseif ($configUsable -and $desktopCfg.dataDir) {
        $targetData = Resolve-InputPath ([string]$desktopCfg.dataDir)
    } else {
        $targetData = $defaultData
    }
    $targetData = [IO.Path]::GetFullPath($targetData)

    if ($LibraryDir) {
        $targetLibrary = Resolve-InputPath $LibraryDir
    } elseif ($env:MYBOOKS_LIBRARY) {
        $targetLibrary = Resolve-InputPath $env:MYBOOKS_LIBRARY
    } elseif ($configUsable -and $desktopCfg.library) {
        $targetLibrary = Resolve-InputPath ([string]$desktopCfg.library)
    } else {
        $targetLibrary = $defaultLibrary
    }
    $targetLibrary = [IO.Path]::GetFullPath($targetLibrary)

    $targetLibraryChars = Get-ScalarLength $targetLibrary
    if ($targetLibraryChars -ge 75) {
        throw (New-MigrationError (
            ("书库路径过长（{0} 字符）：calibre 在 Windows 要求路径小于 75 字符。`r`n" +
             "请把桌面版安装到更短的路径，或用 -LibraryDir 指定更短的书库目录。`r`n当前：{1}") -f $targetLibraryChars, $targetLibrary
        ) 1)
    }
    # 解析已存在前缀中的 junction/符号链接，避免用链接绕开「源目录只读」守卫
    $oldDataReal = Resolve-ExistingPath $oldData
    $targetDataReal = Resolve-ExistingPath $targetData
    $targetLibraryReal = Resolve-ExistingPath $targetLibrary
    if (Test-PathInside $targetLibraryReal $oldDataReal) {
        throw (New-MigrationError ("桌面版书库不能放在旧版数据目录里面：{0}" -f $targetLibrary) 1)
    }
    if (Test-PathInside $targetDataReal $oldDataReal) {
        throw (New-MigrationError ("桌面版数据目录不能放在旧版数据目录里面：{0}" -f $targetData) 1)
    }
    if (Test-PathInside $targetDataReal $targetLibraryReal) {
        throw (New-MigrationError ("桌面版数据目录不能放在书库目录里面：{0}" -f $targetData) 1)
    }
    # 反向守卫：-Force 会改名目标路径，如果旧数据在目标里面，改名会把源一起搬走
    if (Test-PathInside $oldDataReal $targetDataReal) {
        throw (New-MigrationError ("旧版数据目录不能放在桌面版数据目录里面：{0}" -f $targetData) 1)
    }
    if (Test-PathInside $oldDataReal $targetLibraryReal) {
        throw (New-MigrationError ("旧版数据目录不能放在桌面版书库目录里面：{0}" -f $targetLibrary) 1)
    }

    Write-Log ("桌面版安装目录：{0}" -f $appDir) STEP
    Write-Log ("桌面版数据目录：{0}" -f $targetData)
    Write-Log ("桌面版书库目录：{0}" -f $targetLibrary)

    # 3. 迁移计划
    Add-DirPlan "书库" $oldLibrary $targetLibrary
    Add-DirPlan "站点设置" (Join-Path $oldBooks "settings") (Join-Path $targetData "settings") `
        @("/XF", "manual.py", "auto.py", "*.pyc", "/XD", "__pycache__") $false
    Add-DirPlan "用户资源" (Join-Path $oldBooks "resources") (Join-Path $targetData "resources")
    Add-DirPlan "用户头像" (Join-Path $oldBooks "avatar") (Join-Path $targetData "avatar")
    Add-DirPlan "站点图标" (Join-Path $oldBooks "logo") (Join-Path $targetData "logo")
    if (-not $SkipAudios) {
        Add-DirPlan "有声书音频" (Join-Path $oldBooks "audios") (Join-Path $targetData "audios")
    }
    Add-DirPlan "SSL 证书" (Join-Path $oldBooks "ssl") (Join-Path $targetData "ssl")
    Add-DirPlan "上传暂存" (Join-Path $oldBooks "upload") (Join-Path $targetData "upload")
    Add-DirPlan "导入暂存" (Join-Path $oldBooks "imports") (Join-Path $targetData "imports")
    Add-DirPlan "阅读同步" (Join-Path $oldData "sync") (Join-Path $targetData "sync")
    if ($IncludeCache) {
        Add-DirPlan "缓存" (Join-Path $oldData "cache") (Join-Path $targetData "cache")
    }
    if ($IncludeTools) {
        Add-DirPlan "外置工具" (Join-Path $oldBooks "tools") (Join-Path $targetData "tools")
        Add-DirPlan "工具数据" (Join-Path $oldData "toolbox") (Join-Path $targetData "toolbox")
    }

    $dbSize = (Get-Item -LiteralPath $oldDb).Length
    $planBytes = [long]$dbSize
    Write-Log "迁移计划：" STEP
    foreach ($item in $script:Plan) {
        $planBytes += $item.SourceStats.Bytes
        Write-Log ("  {0}：{1} -> {2}（{3} 个文件，{4}）" -f `
            $item.Name, $item.Source, $item.Destination, $item.SourceStats.Files, (Format-Bytes $item.SourceStats.Bytes))
    }
    Write-Log ("  用户数据库：{0} -> {1}（{2}）" -f `
        $oldDb, (Join-Path $targetData "calibre-webserver.db"), (Format-Bytes $dbSize))
    if (-not $IncludeTools) {
        Write-Log "  未迁移外置工具（Linux 依赖，建议在桌面版重新安装）；需要时加 -IncludeTools。" WARN
    }
    if (-not $IncludeCache) {
        Write-Log "  未迁移 cache（封面缩略图可重建）；需要时加 -IncludeCache。"
    }
    if ($SkipAudios) {
        Write-Log "  已按 -SkipAudios 跳过有声书音频。" WARN
    }
    if (Test-Path -LiteralPath (Join-Path $oldBooks "settings\manual.py")) {
        Write-Log "  旧版 settings\manual.py 不迁移：桌面端每次启动会生成自己的布局配置。" WARN
    }

    $dataHasContent = Test-DirHasContent $targetData
    $libraryHasContent = Test-DirHasContent $targetLibrary
    $installedTarget = Test-Path -LiteralPath (Join-Path $targetData "settings\auto.py")

    if ($dataHasContent -or $libraryHasContent) {
        if ($installedTarget) {
            Write-Log "桌面版目标目录已经完成过初始化（存在 settings\auto.py）。" WARN
            if (-not $Force) {
                throw (New-MigrationError (
                    ("桌面版目标目录已有内容，为避免误覆盖已停止。`r`n" +
                     "  数据目录：{0}`r`n  书库目录：{1}`r`n`r`n" +
                     "如果确认要覆盖，请加 -Force：会先把 data/library 改名为 *.pre-migrate-<时间> 备份。`r`n" +
                     "如果桌面版已经创建了新书库/新账号，请先确认这些数据不再需要。") -f $targetData, $targetLibrary
                ) 2)
            }
        } elseif (-not $Force) {
            # 没有 auto.py：通常是上一次迁移中断（auto.py 最后落地）。自动按 -Force
            # 处理，先备份目标再复制，避免「重试仍报目标非空」的恢复死局。
            Write-Log "目标目录非空但没有 settings\auto.py：按上次迁移中断处理，自动备份后重试。" WARN
            $Force = $true
        }
    }

    if ($DryRun) {
        Write-Log ("预计复制 {0}（{1} 个目录项 + 1 个数据库）" -f (Format-Bytes $planBytes), $script:Plan.Count) STEP
        if ($dataHasContent -or $libraryHasContent) {
            Write-Log "正式执行时会先备份目标 data/library（-Force 已指定）。" WARN
        }
        Write-Log "DryRun 完成，没有写入任何文件。" STEP
        return
    }

    # 4. 安全前提：关进程、停 WSL、查空间
    Assert-NoMyBooksProcesses

    if (-not $NoWslStop) {
        Write-Log ("停止旧版 WSL 实例 {0}（未运行会自动忽略）..." -f $WslDistro) STEP
        $terminateCode = 0
        try {
            & wsl.exe --terminate $WslDistro 2>$null | Out-Null
            $terminateCode = $LASTEXITCODE
        } catch {
            Write-Log ("wsl.exe 调用失败（可忽略）：{0}" -f $_.Exception.Message) WARN
        }
        if ($terminateCode -ne 0) {
            Write-Log ("wsl --terminate 返回 {0}（发行版可能已不存在）；" -f $terminateCode +
                "下面用独占打开确认旧数据库确实未被占用。") WARN
        }
        Start-Sleep -Seconds 3
    }

    $dbLocked = $true
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        try {
            # FileShare::None：WSL 里的 SQLite 仍持有文件句柄时，这个独占打开会失败；
            # 只读共享（ReadWrite）无法区分「没有进程打开」和「WSL 正在写」。
            $stream = [IO.File]::Open($oldDb, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
            $stream.Dispose()
            $dbLocked = $false
            break
        } catch {
            if ($attempt -lt 5) {
                Write-Log ("旧数据库仍被占用（{0}/5），1 秒后重试..." -f $attempt) WARN
                Start-Sleep -Seconds 1
            }
        }
    }
    if ($dbLocked) {
        throw (New-MigrationError (
            ("旧数据库仍被占用：{0}`r`n请确认旧版 MyBooks 已停止（可手动执行 wsl --terminate {1}），" +
             "并关闭可能正在扫描该目录的杀毒/索引软件后重试。") -f $oldDb, $WslDistro
        ) 1)
    }

    # WSL 停掉后重新取源目录/数据库快照：计划阶段的统计可能还在被旧服务写入。
    foreach ($item in $script:Plan) {
        $item.SourceStats = Get-TreeStats $item.Source
    }
    $dbSize = (Get-Item -LiteralPath $oldDb).Length
    $dbBytes = [long]$dbSize
    foreach ($suffix in @("-wal", "-journal")) {
        $sidecar = "$oldDb$suffix"
        if (Test-Path -LiteralPath $sidecar) {
            $dbBytes += (Get-Item -LiteralPath $sidecar).Length
        }
    }

    # 空间检查按卷分组：data 与 library 可能在同一块盘的不同目录，
    # 必须把两者的需求相加后再和该卷剩余空间比较。
    $volumeNeeds = @{}
    foreach ($item in $script:Plan) {
        $root = [IO.Path]::GetPathRoot($item.Destination)
        if (-not $root) { continue }
        if (-not $volumeNeeds.ContainsKey($root)) { $volumeNeeds[$root] = [long]0 }
        $volumeNeeds[$root] = [long]$volumeNeeds[$root] + [long]$item.SourceStats.Bytes
    }
    $dataRoot = [IO.Path]::GetPathRoot($targetData)
    if ($dataRoot) {
        if (-not $volumeNeeds.ContainsKey($dataRoot)) { $volumeNeeds[$dataRoot] = [long]0 }
        $volumeNeeds[$dataRoot] = [long]$volumeNeeds[$dataRoot] + [long]$dbBytes
    }
    foreach ($root in $volumeNeeds.Keys) {
        Assert-FreeSpace $root $volumeNeeds[$root]
    }

    # 5. 备份目标
    $libraryInsideData = Test-PathInside $targetLibrary $targetData

    if (($dataHasContent -or $libraryHasContent) -and $Force) {
        if ($dataHasContent) {
            $script:Backups += Backup-TargetPath $targetData
        }
        if ($libraryHasContent -and -not $libraryInsideData) {
            $script:Backups += Backup-TargetPath $targetLibrary
        }
        if ($libraryInsideData -and $libraryHasContent) {
            Write-Log "书库位于数据目录内，已随数据目录一起备份。" WARN
        }
    }

    New-Item -ItemType Directory -Path $targetData -Force | Out-Null
    New-Item -ItemType Directory -Path $targetLibrary -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $targetData "settings") -Force | Out-Null

    # 6. 复制
    $started = Get-Date
    foreach ($item in $script:Plan) {
        Invoke-Robocopy -SourceDir $item.Source -DestinationDir $item.Destination -Extra $item.Extra
    }

    $targetAuto = Join-Path $targetData "settings\auto.py"
    Copy-Database $oldDb (Join-Path $targetData "calibre-webserver.db")

    # 7. 校验
    foreach ($item in $script:Plan) {
        if ($item.Verify) { Assert-TreeMatches $item }
    }
    Assert-SqliteHeader (Join-Path $targetLibrary "metadata.db")
    Assert-SqliteHeader (Join-Path $targetData "calibre-webserver.db")
    Write-Log "书库与用户数据库的 SQLite 头校验通过。" STEP

    if ($VerifyLibrary) {
        $calibredb = Join-Path $appDir "calibre\calibredb.exe"
        if (Test-Path -LiteralPath $calibredb) {
            Write-Log "运行 calibredb check_library（大库可能较慢）..." STEP
            $oldCfg = $env:CALIBRE_CONFIG_DIRECTORY
            $env:CALIBRE_CONFIG_DIRECTORY = Join-Path ([IO.Path]::GetTempPath()) ("mybooks-migrate-calibre-{0}" -f $script:Stamp)
            try {
                & $calibredb check_library $targetLibrary | Out-Host
                if ($LASTEXITCODE -ne 0) {
                    throw (New-MigrationError ("calibredb check_library 失败（exit={0}）" -f $LASTEXITCODE) 4)
                }
            } finally {
                if ($null -eq $oldCfg) {
                    Remove-Item Env:CALIBRE_CONFIG_DIRECTORY -ErrorAction SilentlyContinue
                } else {
                    $env:CALIBRE_CONFIG_DIRECTORY = $oldCfg
                }
            }
        } else {
            Write-Log "未找到 calibredb.exe，跳过书库校验。" WARN
        }
    }

    # 安装标记（auto.py）最后落地：前面任何一步失败都不会留下 installed=True 的
    # 半成品目标（否则桌面版会跳过安装页、用空库启动，用户又没有账号可登录）。
    # 先写 .migrating 再 rename，避免断电/崩溃留下截断的 auto.py。
    $tmpAuto = "$targetAuto.migrating"
    if (Test-Path -LiteralPath $tmpAuto) { Remove-Item -LiteralPath $tmpAuto -Force }
    if (Test-Path -LiteralPath $oldAuto) {
        Copy-Item -LiteralPath $oldAuto -Destination $tmpAuto -Force
        $srcLen = (Get-Item -LiteralPath $oldAuto).Length
        $dstLen = (Get-Item -LiteralPath $tmpAuto).Length
        if ($srcLen -ne $dstLen) {
            throw (New-MigrationError ("站点设置校验不一致：auto.py 源 {0} 字节，目标 {1} 字节" -f $srcLen, $dstLen) 4)
        }
    } else {
        Write-Log "旧版没有 settings\auto.py，写入最小安装标记（installed=True）。" WARN
        $content = "# 由 MyBooks 迁移工具生成`r`nsettings = {'installed': True, 'site_language': 'zh'}`r`n"
        [IO.File]::WriteAllText($tmpAuto, $content, (New-Object Text.UTF8Encoding($false)))
    }
    Move-Item -LiteralPath $tmpAuto -Destination $targetAuto -Force
    Update-MigratedAutoSettings $targetAuto

    # 8. 总结
    $elapsed = (Get-Date) - $started
    Write-Log " " 
    Write-Log ("迁移完成（耗时 {0:N1} 秒）。" -f $elapsed.TotalSeconds) STEP
    Write-Log ("  数据目录：{0}" -f $targetData)
    Write-Log ("  书库目录：{0}" -f $targetLibrary)
    Write-Log ("  旧版数据：{0}（未修改）" -f $oldData)
    foreach ($backup in $script:Backups) {
        Write-Log ("  备份：{0}" -f $backup) WARN
    }
    Write-Log " "
    Write-Log "下一步：" STEP
    Write-Log "  1. 启动 MyBooks 桌面版。"
    Write-Log "  2. 使用旧版的管理员账号登录；书籍、书单、阅读记录和用户应全部保留。"
    Write-Log "  3. 抽查几本书能否打开，封面、音频、阅读进度是否正常。"
    Write-Log "  4. 确认无误后，再到「设置 -> 应用」卸载旧版「MyBooks Service」。"
    Write-Log ("     旧数据目录不会自动删除，确认不需要后可手动删除：{0}" -f $oldData)
    Write-Log "  5. 桌面版默认端口 8080（旧版是 80）；默认已开启局域网访问（托盘可关），HTTPS 可在托盘开启。"
    if (-not $IncludeTools) {
        Write-Log "  6. 外置工具未迁移，需要在桌面版工具箱里重新安装（依赖是平台相关的）。"
    }
    Write-Log ("迁移日志：{0}" -f $script:LogFile)
}

# 互斥：安装器、开始菜单快捷方式和手动运行可能同时启动；WaitOne(0) 不排队。
$script:Mutex = New-Object System.Threading.Mutex($false, "Local\MyBooksWsl2Migration")
$script:MutexHeld = $false
$exitCode = 0
try {
    try {
        $script:MutexHeld = $script:Mutex.WaitOne(0)
    } catch [System.Threading.AbandonedMutexException] {
        # 上一个迁移进程异常退出：锁由系统释放，按已获得处理
        $script:MutexHeld = $true
    }
    if (-not $script:MutexHeld) {
        throw (New-MigrationError "另一个迁移进程正在运行，请等待其结束后重试。" 1)
    }
    Invoke-Migration
} catch {
    $exitCode = 1
    if ($_.Exception.Data -and $_.Exception.Data.Contains("ExitCode")) {
        $exitCode = [int]$_.Exception.Data["ExitCode"]
    }
    Write-Log ("迁移失败：{0}" -f $_.Exception.Message) ERROR
    Write-Log ("详细日志：{0}" -f $script:LogFile)
} finally {
    if ($script:MutexHeld) {
        try { $script:Mutex.ReleaseMutex() } catch { }
    }
    $script:Mutex.Dispose()
}

if ($Pause) {
    Write-Host ""
    Read-Host "按回车退出" | Out-Null
}
exit $exitCode
