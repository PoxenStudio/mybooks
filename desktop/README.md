# MyBooks Desktop

Windows / macOS / Linux 桌面版 MyBooks：不依赖 WSL2、Docker 或单独安装 calibre。安装包自带 calibre 7.6、FFmpeg、Python 后端和外置工具 Python 运行时，用 Tauri 2 承载 MyBooks 前端与 MyReader 静态阅读器。

## 组成

```text
desktop/
├── backend/            # PyInstaller 后端入口 + 桌面适配层
├── src-tauri/          # Tauri 2 壳（托盘/单实例/健康检查/独立阅读窗口）
├── src/                # 壳的本地加载页与页面注入脚本
├── shim/               # calibre 的 clean-room 兼容层（path-calibre 挂载）
├── installer/          # PyInstaller spec / Inno Setup / vendor 获取
├── tools/              # 构建、MyReader 静态导出、打包脚本
├── tests/              # 桌面端单测
├── third-party/
│   └── myreader/       # MyReader 静态导出的临时 fallback 补丁（AGPL-3.0）
└── requirements-desktop.txt
```

## 阅读窗口

点开图书会打开独立的阅读窗口，主窗口停留在书库/详情页。阅读窗口支持：

- `F11` / `Alt+Enter`，或阅读窗口右上角工具栏的全屏按钮，进入/退出全屏（`Esc` 退出由系统 WebView 处理）；
- 焦点在正文里时同样有效：`desktop/src/reader-init.js` 会注入到 EPUB 内容 iframe；
- Windows 下由 Tauri/wry 转成原生无边框窗口，macOS/Linux 交给系统 WebView；静态导出的 MyReader 无需额外配置。

## 下载

书籍详情页（及阅读窗口等）触发的下载保持系统默认落盘位置，不弹另存为：

- Windows：系统「下载」文件夹（通常 `%USERPROFILE%\Downloads`）
- macOS：`~/Downloads/`
- Linux：XDG user-dirs 的下载目录（`~/.config/user-dirs.dirs`，通常 `~/Downloads`；未配置时为进程当前目录）

下载成功后在系统文件管理器中打开所在目录方便查看：Windows 用 `explorer /select` 选中文件，macOS 用 `open -R` 在 Finder 中显示，Linux 用 `xdg-open` 打开所在目录。

## 构建（Windows）

在仓库根目录执行：

```powershell
python -m pip install -r requirements.txt -r desktop/requirements-desktop.txt
python -m pip install pyinstaller

cd app
npm ci
$env:NODE_OPTIONS="--openssl-legacy-provider"
npm run build-spa
cd ..

# MyReader 静态导出（构建时也可由 CI 拉取 MyReader 最新版本）
python desktop/tools/build_myreader_static.py `
  --source .upstream/myreader `
  --out build/myreader-static

# 后端（PyInstaller onedir）
python desktop/tools/build_backend.py `
  --mybooks . `
  --app-dist app/dist `
  --myreader-static build/myreader-static `
  --dist dist `
  --work build/pyinstaller

# Tauri 壳
cd desktop/src-tauri
tauri build --no-bundle
cd ../..

# 第三方运行时（calibre / FFmpeg / WebView2 bootstrapper / 外置工具 Python）
./desktop/installer/fetch_vendor.ps1 -Stage dist/vendor

# 组装安装器输入并编译 Inno Setup
python desktop/tools/stage_release.py `
  --shell desktop/src-tauri/target/release `
  --backend dist/mybooks-backend `
  --vendor dist/vendor `
  --stage dist/stage

ISCC.exe /DMyAppVersion=0.0.0 /DSourceDir="$PWD\dist\stage" `
  desktop/installer/mybooks-desktop.iss
```

## 构建（macOS / Linux）

前端、后端、MyReader 静态导出的命令与 Windows 相同，第三方运行时和打包换成跨平台脚本：

```bash
# 第三方运行时（calibre 7.6 + FFmpeg + tool-python）
python desktop/installer/fetch_vendor.py --stage dist/vendor

# Tauri 壳（不需要 --bundle，打包由下面的脚本负责）
cd desktop/src-tauri && tauri build --no-bundle && cd ../..

# 组装 stage（--shell 可传目录，兼容 MyBooks / mybooks-desktop 两种产物名）
python desktop/tools/stage_release.py \
  --shell desktop/src-tauri/target/release \
  --backend dist/mybooks-backend \
  --vendor dist/vendor \
  --stage dist/stage

# macOS -> MyBooks.app + .dmg；Linux -> .deb + AppImage
python desktop/tools/package_release.py \
  --version 0.0.0 --stage dist/stage --out dist/installer
```

macOS 安装包未做 Apple 公证（ad-hoc 签名），首次打开需要在 Finder 里右键「打开」。
Linux 构建需要 webkit2gtk-4.1 / gtk3 开发包，AppImage 目标机还需系统提供
libwebkit2gtk-4.1 与 libayatana-appindicator3。

## 数据与安装

- Windows 程序：`%LOCALAPPDATA%\Programs\MyBooks`，数据 `<安装目录>\data`，书库 `<安装目录>\library`
- macOS：程序 `MyBooks.app`，数据 `~/Library/Application Support/MyBooks`，书库 `~/MyBooks Library`
- Linux：程序 `/usr/lib/mybooks-desktop`（`/usr/bin/mybooks-desktop` 软链），数据 `~/.local/share/MyBooks`，书库 `~/MyBooks Library`
- 桌面端选项：`%APPDATA%\top.mybooks.desktop\desktop.json`（macOS 为 `~/Library/Application Support/top.mybooks.desktop`，Linux 为 `~/.config/top.mybooks.desktop`）
- 局域网访问默认开启（旧配置升级后一次性开启，托盘菜单可关闭）；首次安装页完成前只监听 `127.0.0.1`，安装完成后自动重启并开放局域网。手机/平板无法访问时请在系统防火墙中放行端口。
- 桌面端默认开启「工具商店」与「自动检查版本更新」（旧版落盘的 `False` 首次升级时一次性强制迁移为开启；桌面端新版本通知引导前往 GitHub Releases 下载安装包）；在设置页关闭后保留用户选择，不再每次启动被覆盖。

卸载/升级不会删除 `data` 和 `library`。

## 外置工具 Python 运行时

桌面安装包随 `tool-python`：Windows 为 Python 3.13 embeddable + pip，macOS / Linux 为 python-build-standalone 的 Python 3.13（`install_only_stripped`，自带 pip）。桌面后端启动时把解释器路径写入环境变量 `MYBOOKS_TOOL_PYTHON`，供需要 `pip install --target` / 独立 worker 子进程的外置工具箱工具（如「有声书字幕」的 faster-whisper）使用。该解释器不加入系统 `PATH`。容器 / 源码开发态没有该变量时工具回退到真实 `sys.executable`（行为不变）；冻结桌面端如缺少 `tool-python`，需自行用 `MYBOOKS_TOOL_PYTHON`（绝对路径、可执行文件）指向可用 Python，否则依赖 Python 的工具会报环境未就绪。

外置工具启动 `tool-python` 子进程时应剥离桌面后端继承的 PyInstaller 动态库变量（`LD_LIBRARY_PATH` / `DYLD_LIBRARY_PATH` / `DYLD_FALLBACK_LIBRARY_PATH` / `LD_PRELOAD` / `DYLD_INSERT_LIBRARIES`），并设置 `PYTHONDONTWRITEBYTECODE=1`（隔离查询用 `-B`），避免安装后的 wheel 误加载后端 `_internal` 的同名库，或向只读/已签名的运行时目录写 `__pycache__`；`tool_audiobook_srt` 已按此处理。

运行时来源与许可证见 `licenses/THIRD-PARTY-SOURCES.txt`、`licenses/PYTHON-LICENSE.txt` 与 `licenses/PIP-LICENSES/`。

## 从旧版 WSL2 迁移

如果你之前用过旧版 **MyBooks Service（WSL2 版）**，新版 Windows 安装器检测到旧数据后，会在文件复制完成后自动执行迁移（静默安装跳过）；也可以从开始菜单运行「迁移旧版 WSL2 数据」，或手动执行 `<安装目录>\tools\migrate-from-wsl2.ps1`。书库、账号、书单、阅读记录、站点设置和用户头像会复制到桌面版，旧数据保持不动。详细说明见 [docs/migrate-from-wsl2.md](docs/migrate-from-wsl2.md)。

## 许可证

`desktop/` 下的原创代码与主仓一致，按 **BSD-2-Clause** 发布（根 `LICENSE`）。安装包分发的第三方组件保持各自许可：

- calibre：GPL-3.0
- FFmpeg：GPL-3.0-or-later
- MyReader 静态产物：AGPL-3.0
- edge-tts：GPL-3.0
- Lato 字体：SIL OFL 1.1
- Python 3.13（embeddable / python-build-standalone）：PSF-2.0；pip：MIT
- WebView2 Bootstrapper：Microsoft 许可

完整来源与合规说明见 [`installer/licenses/NOTICE.txt`](installer/licenses/NOTICE.txt)。

`desktop/third-party/myreader/patches/` 是 MyReader 静态导出能力的临时 fallback（MyReader PR #62），按 AGPL-3.0 授权；MyReader 合并并发布后应删除该目录，直接使用上游 `build-web-static`。
