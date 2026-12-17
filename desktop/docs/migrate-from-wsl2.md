# 从旧版 WSL2 迁移到 MyBooks 桌面版

本文面向安装过旧版 **MyBooks Service（WSL2 版）** 的用户，说明如何把书库、账号、书单、阅读记录和站点设置迁移到 **MyBooks 桌面版**。

## 为什么可以“直接复制”

旧版 WSL2 安装器把 `<旧安装目录>\data` 绑定挂载到容器里的 `/data`：

```
%LOCALAPPDATA%\MyBooks Service\data  ->  WSL 容器 /data
```

所以书库和数据库本来就在 Windows 磁盘上，不需要进入 WSL 的 ext4 文件系统，也不需要 `docker cp`、`tar` 或导出镜像。迁移工具只做三件事：

1. 停掉旧 WSL 实例，释放文件占用；
2. 按桌面版的新布局复制数据；
3. 校验文件数量和 SQLite 文件头。

源目录**只读**：迁移工具不会删除、移动或修改旧数据。

## 迁移内容

| 旧版（`data\` 下） | 桌面版 | 说明 |
|---|---|---|
| `books\library\` | `<安装目录>\library\` | calibre 书库（书籍文件 + `metadata.db`） |
| `books\calibre-webserver.db` | `data\calibre-webserver.db` | 用户、书单、阅读记录、权限等 |
| `books\settings\auto.py` | `data\settings\auto.py` | 站点设置 + 安装完成标记 |
| `books\resources\` | `data\resources\` | 封面背景、好友资源等 |
| `books\avatar\` | `data\avatar\` | 用户上传头像（桌面版启动时回灌到前端 avatar 目录） |
| `books\logo\` | `data\logo\` | 站点图标图片与默认封面（启动时按 `site_icon` 回灌站点图标） |
| `books\audios\` | `data\audios\` | 生成的有声书音频（可用 `-SkipAudios` 跳过） |
| `books\ssl\` | `data\ssl\` | 自定义 HTTPS 证书 |
| `books\upload\`、`books\imports\` | `data\upload\`、`data\imports\` | 上传/扫描暂存 |
| `data\sync\` | `data\sync\` | MyReader 阅读同步数据 |

默认**不迁移**：

- `books\tools\`、`data\toolbox\`：外置工具及其依赖。工具依赖（`faster-whisper`、PyAV、模型等）通常是 Linux 版，搬到 Windows 不可用；请在桌面版工具箱里重新安装工具。确需保留时加 `-IncludeTools`（不保证可运行）。
- `data\cache\`：封面缩略图等缓存，程序会重建。需要时加 `-IncludeCache`。
- `books\convert\`、`books\progress\`、`books\extract\`：转换/解包临时目录。

## 使用方法

### 方式一：安装器自动执行（推荐）

新版安装器检测到旧版 `MyBooks Service` 时，会在文件复制完成后自动打开控制台窗口执行迁移，完成后才进入完成页；迁移失败时不会自动启动 MyBooks。静默安装（`/SILENT`）不会自动迁移，请用下面的开始菜单快捷方式或手动运行。

### 方式二：开始菜单快捷方式

安装完成后，开始菜单里会出现 **「迁移旧版 WSL2 数据」**（仅在检测到旧版时创建）。双击运行，按提示操作。

### 方式三：手动运行

脚本在安装目录的 `tools\` 下：

```powershell
cd "$env:LOCALAPPDATA\Programs\MyBooks\tools"
powershell -ExecutionPolicy Bypass -File .\migrate-from-wsl2.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\migrate-from-wsl2.ps1
```

`-DryRun` 只打印计划和预计大小，不写文件。确认无误后再去掉 `-DryRun` 正式执行。

## 命令行参数

| 参数 | 说明 |
|---|---|
| `-Source <路径>` | 旧版安装目录、旧版 `data` 目录或 `data\books` 目录；默认自动检测 |
| `-TargetAppDir <路径>` | 桌面版安装目录；默认从注册表/默认位置检测 |
| `-DataDir <路径>` | 桌面版数据目录；默认取 `MYBOOKS_DATA_DIR` > `desktop.json`（`installRoot` 属于本安装，或 `dataDir` 与 `library` 同时等于本安装默认值）> `<安装目录>\data` |
| `-LibraryDir <路径>` | 桌面版书库目录；默认取 `MYBOOKS_LIBRARY` > `desktop.json`（同上，`installRoot` 属于本安装，或两条路径同时等于默认值）> `<安装目录>\library` |
| `-Force` | 目标 `data`/`library` 非空时，先改名备份为 `*.pre-migrate-<时间>` 再覆盖 |
| `-DryRun` | 只打印计划，不写文件 |
| `-IncludeTools` | 同时迁移外置工具目录（可能不可用） |
| `-IncludeCache` | 同时迁移 cache |
| `-SkipAudios` | 跳过有声书音频（体积大时使用） |
| `-NoWslStop` | 不自动执行 `wsl --terminate MyBooksService` |
| `-VerifyLibrary` | 用新安装的 `calibredb check_library` 校验书库（大库较慢） |

示例：

```powershell
# 旧版装在 D 盘
.\migrate-from-wsl2.ps1 -Source "D:\MyBooks Service" -DryRun

# 桌面版已经启动过一次（目标非空），先备份再覆盖
.\migrate-from-wsl2.ps1 -Force

# 书库放到空间更大的磁盘
.\migrate-from-wsl2.ps1 -LibraryDir "D:\MyBooks Library"
```

## 迁移后

1. 启动 MyBooks 桌面版。
2. 用旧版的管理员账号登录。书籍、书单、阅读记录、用户和权限都应保留。
3. 抽查几本书：能否打开、封面是否正常、有声书能否播放、阅读进度是否还在。
4. 确认无误后，再到「设置 → 应用」卸载旧版 **MyBooks Service**。卸载器会注销 `MyBooksService` 这个 WSL 实例，但旧 `data` 目录不会被自动删除；确认不再需要后手动删除即可。
5. 桌面版默认端口是 **8080**（旧版通过 nginx 走 80）。桌面版默认已开启局域网访问（可在托盘菜单关闭）；HTTPS 如需启用可在托盘菜单勾选。旧版的 `.wslconfig` 网络设置（`networkingMode=mirrored` 等）对桌面版无效，可以保留，也可以之后自行清理。

## 注意事项

- **先退出桌面版**。迁移工具会检查 `MyBooks`、`mybooks-backend` 和桌面版自带的 `calibre-server`；自己另开的 Calibre content server 不受影响。
- 迁移工具默认会执行 `wsl --terminate MyBooksService`。如果旧版已经停止，加不加 `-NoWslStop` 都可以。
- 目标目录已有内容且桌面版已经初始化过（存在 `settings\auto.py`）时，默认**拒绝覆盖**。确认要覆盖时加 `-Force`，工具会先改名备份，不会直接删除。目标非空但**没有** `auto.py` 时视为上次迁移中断，会自动备份后重试。
- 书库路径在 Windows 上必须小于 75 个字符（calibre 的硬性限制）。路径过长时请用 `-LibraryDir` 指定更短的目录，并在启动桌面版前设置相同的 `MYBOOKS_LIBRARY`（或先完成迁移再启动）。
- 迁移完成后旧的 WSL 实例和旧数据目录仍然存在，确认新版正常前不要删除。
- 迁移失败时安装器**不会**自动启动桌面版。请按控制台/日志里的报错处理（例如关闭占用旧数据库的进程、释放磁盘空间）后，从开始菜单重新运行迁移；失败时目标最多是部分副本，旧数据始终不受影响。

## 常见问题

**提示“没有找到旧版 MyBooks WSL2 数据”？**

旧版可能装在自定义目录。用 `-Source` 指定旧安装目录，或直接指定：

```powershell
.\migrate-from-wsl2.ps1 -Source "D:\Somewhere\MyBooks Service\data"
```

**提示“桌面版目标目录已有内容”？**

桌面版已经启动过（可能已经创建了空书库/管理员）。确认这些数据不再需要后加 `-Force`；工具会先把 `data` 和 `library` 改名为 `*.pre-migrate-<时间>` 备份。如果目标非空但不存在 `settings\auto.py`（多半是上次迁移中断），工具会自动按 `-Force` 处理，不需要手动加。

**书库很大，复制很慢？**

首次复制是完整拷贝，耗时取决于磁盘。迁移可重复执行：中断后重新运行 `-Force` 会重新备份并复制，建议一次跑完。空间不足时用 `-LibraryDir` 指向更大的磁盘。

**外置工具还需要吗？**

需要的话在桌面版「工具箱 → 商店」重新安装。工具的业务数据（`data\toolbox`）可以用 `-IncludeTools` 一并迁移，但 Python 依赖仍需重装。

**迁移后登录不了？**

确认用的是旧版管理员账号；用户表在 `calibre-webserver.db` 里。若忘记密码，可在旧版还能登录时先重置，或按项目文档直接修改 sqlite 的 `readers.password/salt`。

## 发布方式（维护者）

- **随安装包分发**：`tools/stage_release.py` 把脚本放进 `dist/stage/tools/`，安装器安装到 `{app}\tools\`；检测到旧版数据时，文件复制完成后自动执行迁移，开始菜单也会出现「迁移旧版 WSL2 数据」快捷方式。
- **随 Release 分发**：CI 生成 `dist/installer/MyBooks-WSL2-Migration.zip`（脚本 + 双击启动器 + 本文档），打 `v*` tag 时和安装包一起挂到 GitHub Release。已经装过桌面版的用户可以只下载这个 zip。
- **兼容性**：脚本按当前桌面版布局（`<安装目录>\data`、`<安装目录>\library`）编写；以后如果调整数据布局，需要同步修改脚本和 `tests/test_migrate_from_wsl2.py`。

