// mybooks-desktop Tauri 壳：托盘、单实例、后端子进程生命周期与健康检查。
//
// 职责边界：
// - 后端（mybooks webserver + shim calibre）由 PyInstaller 打成
//   `<install>/backend/mybooks-backend.exe`，本壳只负责拉起/守护/优雅停止；
// - 首启向导写 `<app_config>/desktop.json`（数据目录/书库/端口/开机自启）；
//   配置里记录安装根目录，换目录安装后旧配置自动失效；
// - 成功后窗口导航到 http://127.0.0.1:<port>/（内嵌 WebView2）；
// - 后端正常退出来自 mybooks 安装页的 os._exit(0)（上游靠 supervisor 拉起），
//   监控线程检测到进程退出/端口失联会自动重启。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::collections::{HashMap, VecDeque};
use std::fs;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use tauri::menu::{CheckMenuItem, Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, Url, Wry};
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
// wry 的 WebView2 默认参数；additional_browser_args 会整体替换默认值，必须显式带上。
#[cfg(windows)]
const WEBVIEW_ARGS: &str =
    "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --ignore-certificate-errors";

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DesktopConfig {
    data_dir: String,
    library: String,
    #[serde(default = "default_port")]
    port: u16,
    #[serde(default)]
    autostart: bool,
    /// 绑定 0.0.0.0，允许局域网访问（HTTP/HTTPS 跟随 https 开关）。
    /// 默认开启：手机/平板访问是常见需求，站点默认要求登录。
    #[serde(default = "default_lan")]
    lan: bool,
    /// 全站 HTTPS；证书取 data/ssl/ssl.crt|key，缺失时后端自动生成自签证书。
    #[serde(default)]
    https: bool,
    /// 常驻：阻止系统休眠（网络/转换任务不中断）。
    #[serde(default)]
    prevent_sleep: bool,
    /// 写入配置时的安装根目录。配置按 Tauri identifier 存在用户目录，不随安装
    /// 位置变化；换目录安装后必须据此判定旧 data_dir/library 已不属于本次安装。
    #[serde(default)]
    install_root: String,
    /// 桌面选项默认值版本，用于一次性迁移（见 migrate_config_options）。
    #[serde(default)]
    options_rev: u32,
}

/// 1：局域网访问改为默认开启，旧配置（含显式写入的旧默认 lan:false）一次性迁移。
const CURRENT_OPTIONS_REV: u32 = 1;

fn default_port() -> u16 {
    8080
}

fn default_lan() -> bool {
    true
}

fn default_desktop_config(
    data_dir: String,
    library: String,
    install_root: String,
) -> DesktopConfig {
    DesktopConfig {
        data_dir,
        library,
        port: default_port(),
        autostart: false,
        lan: default_lan(),
        https: false,
        prevent_sleep: false,
        install_root,
        options_rev: CURRENT_OPTIONS_REV,
    }
}

/// 旧版配置在保存时会显式落盘 `"lan": false`（当时默认关闭），仅靠 serde
/// default 无法让升级用户吃到新默认值。这里按 options_rev 做一次性迁移：
/// 只迁移一次并把 options_rev 落盘，之后用户在托盘关闭会持久保留为 false。
fn migrate_config_options(mut cfg: DesktopConfig) -> (DesktopConfig, bool) {
    if cfg.options_rev < 1 {
        cfg.lan = default_lan();
        cfg.options_rev = CURRENT_OPTIONS_REV;
        return (cfg, true);
    }
    (cfg, false)
}

struct BackendProc {
    child: Child,
    port: u16,
    reader_port: u16,
    control_port: u16,
    token: String,
}

#[derive(Default)]
struct AppState {
    backend: Mutex<Option<BackendProc>>,
    cfg: Mutex<Option<DesktopConfig>>,
    last_error: Mutex<Option<String>>,
    starting: AtomicBool,
    quitting: AtomicBool,
    reader_seq: AtomicUsize,
    preview_seq: AtomicUsize,
}

/// 安装根目录：Windows 是壳 exe 所在目录；macOS 是 app 包的 Contents/Resources
/// （backend/calibre/ffmpeg 都放这里，避免破坏签名）；Linux 是 exe 所在目录
/// （deb/AppImage 里可执行文件与资源同目录）。
fn install_dir() -> Option<PathBuf> {
    if let Ok(dir) = std::env::var("MYBOOKS_APP_DIR") {
        let dir = dir.trim();
        if !dir.is_empty() {
            return Some(PathBuf::from(dir));
        }
    }
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?.to_path_buf();
    #[cfg(target_os = "macos")]
    {
        if dir.ends_with("Contents/MacOS") {
            if let Some(contents) = dir.parent() {
                let resources = contents.join("Resources");
                if resources.join("backend").is_dir() {
                    return Some(resources);
                }
            }
        }
    }
    Some(dir)
}

#[cfg(not(windows))]
fn platform_data_base() -> String {
    #[cfg(target_os = "macos")]
    {
        let home = std::env::var("HOME").unwrap_or_default();
        return format!("{home}/Library/Application Support");
    }
    #[cfg(not(target_os = "macos"))]
    {
        match std::env::var("XDG_DATA_HOME") {
            Ok(v) if !v.trim().is_empty() => v,
            _ => {
                let home = std::env::var("HOME").unwrap_or_default();
                format!("{home}/.local/share")
            }
        }
    }
}

fn default_data_dir() -> String {
    #[cfg(windows)]
    {
        // 安装版：数据放安装目录下的 data\，卸载时由安装器保留。
        if let Some(dir) = install_dir() {
            return dir.join("data").to_string_lossy().into_owned();
        }
        match std::env::var("LOCALAPPDATA") {
            Ok(v) => format!("{v}\\MyBooks"),
            Err(_) => "C:\\MyBooks".to_string(),
        }
    }
    #[cfg(not(windows))]
    {
        format!("{}/MyBooks", platform_data_base())
    }
}

fn default_library() -> String {
    #[cfg(windows)]
    {
        // 安装版：书库放安装目录下的 library\；calibre 要求路径 < 75 字符，
        // 安装目录过长时退回用户主目录，避免首启直接失败。
        if let Some(dir) = install_dir() {
            let candidate = dir.join("library");
            if candidate.to_string_lossy().chars().count() < 75 {
                return candidate.to_string_lossy().into_owned();
            }
        }
        match std::env::var("USERPROFILE") {
            Ok(v) => format!("{v}\\MyBooks Library"),
            Err(_) => "C:\\MyBooks Library".to_string(),
        }
    }
    #[cfg(not(windows))]
    {
        let home = std::env::var("HOME").unwrap_or_default();
        format!("{home}/MyBooks Library")
    }
}

fn config_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app
        .path()
        .app_config_dir()
        .map_err(|e| format!("无法定位配置目录: {e}"))?;
    Ok(dir.join("desktop.json"))
}

fn install_root_string() -> String {
    install_dir()
        .map(|dir| dir.to_string_lossy().into_owned())
        .unwrap_or_default()
}

/// Windows 路径不区分大小写；末尾分隔符与首尾空白不影响比较。
fn same_path(left: &str, right: &str) -> bool {
    fn norm(value: &str) -> String {
        let trimmed = value.trim().trim_end_matches(|c| c == '\\' || c == '/');
        if cfg!(windows) {
            trimmed.to_lowercase()
        } else {
            trimmed.to_string()
        }
    }
    let (a, b) = (norm(left), norm(right));
    !a.is_empty() && a == b
}

/// 配置按 Tauri identifier 存放在用户目录，和安装位置无关：换目录安装后旧配置
/// 仍会命中，并把后端拉到上一个安装的数据目录（新安装的 data 因此是空的）。
/// 这里用安装根目录 + 本安装的默认路径判定配置归属；不属于本次安装就重建，
/// 保证首启向导和后端使用的都是安装目录下的 {app}\data、{app}\library。
fn reconcile_config(
    mut cfg: DesktopConfig,
    install_root: &str,
    default_data: &str,
    default_library: &str,
) -> (DesktopConfig, bool) {
    // 路径本来就是本安装默认值：只补记安装根目录（兼容无 installRoot 的旧配置）。
    if same_path(&cfg.data_dir, default_data) && same_path(&cfg.library, default_library) {
        cfg.install_root = install_root.to_string();
        return (cfg, true);
    }
    // 同一安装目录下保留用户自定义路径。
    if same_path(&cfg.install_root, install_root) {
        return (cfg, true);
    }
    (
        DesktopConfig {
            data_dir: default_data.to_string(),
            library: default_library.to_string(),
            port: cfg.port,
            autostart: cfg.autostart,
            lan: cfg.lan,
            https: cfg.https,
            prevent_sleep: cfg.prevent_sleep,
            install_root: install_root.to_string(),
            options_rev: cfg.options_rev,
        },
        false,
    )
}

/// 读配置；环境变量（MYBOOKS_DATA_DIR / MYBOOKS_LIBRARY / MYBOOKS_PORT）可覆盖，
/// 便于开发期直接 `cargo run` 而不走首启向导。
fn load_config(app: &AppHandle) -> Result<Option<DesktopConfig>, String> {
    let path = config_path(app)?;
    let install_root = install_root_string();
    let default_data = default_data_dir();
    let default_library = default_library();
    let loaded = if path.is_file() {
        let text = fs::read_to_string(&path).map_err(|e| e.to_string())?;
        serde_json::from_str::<DesktopConfig>(&text).ok()
    } else {
        None
    };
    let mut configured = loaded.is_some();
    let mut base = match loaded {
        Some(existing) => {
            let (cfg, usable) =
                reconcile_config(existing, &install_root, &default_data, &default_library);
            configured = usable;
            let (cfg, migrated) = migrate_config_options(cfg);
            if configured && migrated {
                let _ = save_config(app, &cfg);
            }
            cfg
        }
        None => default_desktop_config(default_data, default_library, install_root),
    };
    if let Ok(v) = std::env::var("MYBOOKS_DATA_DIR") {
        if !v.trim().is_empty() {
            base.data_dir = v;
            configured = true;
        }
    }
    if let Ok(v) = std::env::var("MYBOOKS_LIBRARY") {
        if !v.trim().is_empty() {
            base.library = v;
            configured = true;
        }
    }
    if let Ok(v) = std::env::var("MYBOOKS_PORT") {
        if let Ok(p) = v.parse::<u16>() {
            base.port = p;
        }
    }
    Ok(if configured { Some(base) } else { None })
}

fn save_config(app: &AppHandle, cfg: &DesktopConfig) -> Result<(), String> {
    let mut cfg = cfg.clone();
    cfg.install_root = install_root_string();
    let path = config_path(app)?;
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| format!("创建配置目录失败: {e}"))?;
    }
    let text = serde_json::to_string_pretty(&cfg).map_err(|e| e.to_string())?;
    fs::write(&path, text).map_err(|e| format!("写配置失败: {e}"))
}

fn backend_exe_name() -> &'static str {
    if cfg!(windows) {
        "mybooks-backend.exe"
    } else {
        "mybooks-backend"
    }
}

fn backend_exe() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("MYBOOKS_BACKEND_EXE") {
        let path = PathBuf::from(p);
        if path.is_file() {
            return Some(path);
        }
    }
    let dir = install_dir()?;
    for candidate in [
        dir.join("backend").join(backend_exe_name()),
        dir.join(backend_exe_name()),
    ] {
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

#[derive(Clone)]
struct HealthTarget {
    port: u16,
    control_port: u16,
    token: String,
    tls: bool,
}

#[derive(Clone, Copy, PartialEq)]
enum Health {
    Ok,
    /// The backend answers but its embedded MyReader static server is dead.
    ReaderDown,
    Down,
}

fn http_ok(port: u16, tls: bool) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_secs(2)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
    let req = b"GET /api/startup/status HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
    let mut buf = [0u8; 32];
    if tls {
        // 本机自签证书是桌面端默认形态；这个探针只连 127.0.0.1，不承载用户数据。
        let Ok(connector) = native_tls::TlsConnector::builder()
            .danger_accept_invalid_certs(true)
            .build()
        else {
            return false;
        };
        let Ok(mut tls_stream) = connector.connect("127.0.0.1", stream) else {
            return false;
        };
        if tls_stream.write_all(req).is_err() {
            return false;
        }
        matches!(tls_stream.read(&mut buf), Ok(n) if n >= 3 && buf.starts_with(b"HTT"))
    } else {
        if stream.write_all(req).is_err() {
            return false;
        }
        matches!(stream.read(&mut buf), Ok(n) if n >= 3 && buf.starts_with(b"HTT"))
    }
}

/// Read the backend control server's `/health` JSON (token-authenticated).
fn control_health(target: &HealthTarget) -> Option<serde_json::Value> {
    if target.control_port == 0 {
        return None;
    }
    let addr = SocketAddr::from(([127, 0, 0, 1], target.control_port));
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(2)).ok()?;
    let req = format!(
        "GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nX-MyBooks-Token: {}\r\nConnection: close\r\n\r\n",
        target.token
    );
    stream.write_all(req.as_bytes()).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let mut text = String::new();
    stream.read_to_string(&mut text).ok()?;
    let (head, body) = text.split_once("\r\n\r\n")?;
    if !head.starts_with("HTTP/1.1 200") && !head.starts_with("HTTP/1.0 200") {
        return None;
    }
    serde_json::from_str(body.trim()).ok()
}

/// Health of the whole desktop backend: MyBooks itself plus the embedded
/// MyReader static server the control endpoint reports on.
fn backend_health(target: &HealthTarget) -> Health {
    if let Some(value) = control_health(target) {
        let reader = value.get("reader").and_then(|v| v.as_str()).unwrap_or("");
        let reader_port = value
            .get("reader_port")
            .and_then(|v| v.as_u64())
            .unwrap_or(0);
        // reader_port == 0 means this install has no MyReader static layer
        // (built-in epubjs/pdf.js fallback) — that is not a failure.
        if reader_port != 0 && reader != "ok" {
            return Health::ReaderDown;
        }
        return Health::Ok;
    }
    // The control thread is unreachable. Fall back to the MyBooks probe so a
    // transient control-endpoint hiccup does not restart a healthy backend.
    if http_ok(target.port, target.tls) {
        Health::Ok
    } else {
        Health::Down
    }
}

fn spawn_backend(cfg: &DesktopConfig) -> Result<BackendProc, String> {
    let exe = backend_exe().ok_or_else(|| {
        format!(
            "找不到 backend/{}（安装不完整或 MYBOOKS_BACKEND_EXE 未设置）",
            backend_exe_name()
        )
    })?;
    let data_dir = PathBuf::from(&cfg.data_dir);
    fs::create_dir_all(data_dir.join("logs")).map_err(|e| format!("创建数据目录失败: {e}"))?;
    let state_file = data_dir.join("backend.json");
    let _ = fs::remove_file(&state_file);
    let stdout = fs::File::create(data_dir.join("logs").join("backend-stdout.log"))
        .map_err(|e| format!("打开后端日志失败: {e}"))?;
    let stderr = stdout.try_clone().map_err(|e| e.to_string())?;

    let mut cmd = Command::new(&exe);
    cmd.arg("--port")
        .arg(cfg.port.to_string())
        .arg("--host")
        .arg(if cfg.lan { "0.0.0.0" } else { "127.0.0.1" })
        .env("MYBOOKS_DATA_DIR", &cfg.data_dir)
        .env("MYBOOKS_LIBRARY", &cfg.library)
        .env("MYBOOKS_PARENT_PID", std::process::id().to_string())
        .env(
            "MYBOOKS_TLS",
            if cfg.https { "1" } else { "0" },
        )
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(stderr));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let mut child = cmd.spawn().map_err(|e| format!("启动后端失败: {e}"))?;

    let deadline = Instant::now() + Duration::from_secs(240);
    loop {
        if Instant::now() > deadline {
            let _ = child.kill();
            return Err("后端启动超时（240s），请查看数据目录 logs/backend-stdout.log".into());
        }
        if let Ok(text) = fs::read_to_string(&state_file) {
            if let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) {
                if let Some(err) = value.get("error").and_then(|x| x.as_str()) {
                    let _ = child.kill();
                    return Err(err.to_string());
                }
                if let Some(port) = value.get("port").and_then(|x| x.as_u64()) {
                    let control_port = value
                        .get("control_port")
                        .and_then(|x| x.as_u64())
                        .unwrap_or(0) as u16;
                    let token = value
                        .get("control_token")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_string();
                    let reader_port = value
                        .get("reader_port")
                        .and_then(|x| x.as_u64())
                        .unwrap_or(0) as u16;
                    return Ok(BackendProc {
                        child,
                        port: port as u16,
                        reader_port,
                        control_port,
                        token,
                    });
                }
            }
        }
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!("后端进程提前退出（{status}），请查看 logs/backend-stdout.log"));
        }
        std::thread::sleep(Duration::from_millis(300));
    }
}

fn stop_backend(proc_: &mut BackendProc) {
    if proc_.control_port != 0 {
        let addr = SocketAddr::from(([127, 0, 0, 1], proc_.control_port));
        if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_secs(2)) {
            let req = format!(
                "POST /shutdown HTTP/1.1\r\nHost: 127.0.0.1\r\nX-MyBooks-Token: {}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                proc_.token
            );
            let _ = stream.write_all(req.as_bytes());
            let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
            let mut buf = [0u8; 256];
            let _ = stream.read(&mut buf);
        }
    }
    let pid = proc_.child.id();
    let deadline = Instant::now() + Duration::from_secs(12);
    while Instant::now() < deadline {
        if let Ok(Some(_)) = proc_.child.try_wait() {
            return;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    #[cfg(windows)]
    {
        let _ = Command::new("taskkill")
            .args(["/PID", &pid.to_string(), "/T", "/F"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = pid;
    let _ = proc_.child.kill();
    let _ = proc_.child.wait();
}

fn backend_scheme(app: &AppHandle) -> &'static str {
    let https = app
        .state::<AppState>()
        .cfg
        .lock()
        .unwrap()
        .as_ref()
        .map(|c| c.https)
        .unwrap_or(false);
    if https { "https" } else { "http" }
}

fn navigate_to_backend(app: &AppHandle, port: u16) {
    let scheme = backend_scheme(app);
    if let Some(window) = app.get_webview_window("main") {
        if let Ok(url) = Url::parse(&format!("{scheme}://127.0.0.1:{port}/")) {
            let _ = window.navigate(url);
        }
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// 书籍阅读请求走独立窗口：主界面保留在书库/详情页，用户可反复开多本。
fn is_reader_path(path: &str) -> bool {
    path == "/read"
        || path.starts_with("/read/")
        || path == "/readerx"
        || path.starts_with("/readerx/")
        || path == "/reader"
        || path.starts_with("/reader/")
}

fn is_reader_url(url: &Url) -> bool {
    let host = url.host_str().unwrap_or("").to_ascii_lowercase();
    let local = host == "127.0.0.1" || host == "localhost" || host == "::1" || host == "[::1]";
    local && is_reader_path(url.path())
}

/// 可预览的后端裸资源：`/get/*` 封面/缩略图等图片或提取内容。
/// `/api/*` 下载、OPDS、WebDAV 等仍走主窗口导航，避免附件在预览窗口里变空白页。
fn is_preview_asset_path(path: &str) -> bool {
    path.starts_with("/get/")
}

fn is_preview_url(url: &Url) -> bool {
    let scheme = url.scheme();
    if scheme != "http" && scheme != "https" {
        return false;
    }
    let host = url.host_str().unwrap_or("").to_ascii_lowercase();
    let local = host == "127.0.0.1" || host == "localhost" || host == "::1" || host == "[::1]";
    local && is_preview_asset_path(url.path())
}

/// 下载完成后在系统文件管理器里展示的位置。
#[derive(Debug, PartialEq, Eq)]
enum RevealTarget {
    File(PathBuf),
    Dir(PathBuf),
}

/// 文件还在时选中文件本身；文件被移走/改名后回退到仍存在的父目录。
fn reveal_target(path: &Path) -> Option<RevealTarget> {
    if path.is_file() {
        return Some(RevealTarget::File(path.to_path_buf()));
    }
    if path.is_dir() {
        return Some(RevealTarget::Dir(path.to_path_buf()));
    }
    path.parent()
        .filter(|dir| !dir.as_os_str().is_empty() && dir.is_dir())
        .map(|dir| RevealTarget::Dir(dir.to_path_buf()))
}

#[cfg(target_os = "windows")]
fn explorer_path_text(path: &Path) -> std::io::Result<String> {
    let text = path.display().to_string();
    if text.contains('"') || text.contains('\r') || text.contains('\n') {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "路径包含无法安全传给 Explorer 的字符",
        ));
    }
    Ok(text)
}

#[cfg(target_os = "windows")]
fn explorer_quoted_arg(path: &Path) -> std::io::Result<String> {
    Ok(format!("\"{}\"", explorer_path_text(path)?))
}

#[cfg(target_os = "windows")]
fn explorer_dir_arg(path: &Path) -> std::io::Result<String> {
    let text = explorer_path_text(path)?;
    // 盘符根目录（C:\）放进引号会以 `\"` 结尾，Explorer 可能解析成转义引号；
    // 它不含逗号/空格，直接传原文。其他目录去掉尾部反斜杠再引用。
    if text.len() == 3 && text.ends_with(":\\") {
        return Ok(text);
    }
    Ok(format!("\"{}\"", text.trim_end_matches('\\')))
}

#[cfg(target_os = "windows")]
fn spawn_reveal(target: &RevealTarget) -> std::io::Result<()> {
    use std::os::windows::process::CommandExt;
    let mut cmd = Command::new("explorer.exe");
    match target {
        RevealTarget::File(path) => {
            // explorer 用自己的命令行解析：/select 必须紧跟带引号的路径。
            cmd.raw_arg(format!("/select,{}", explorer_quoted_arg(path)?));
        }
        RevealTarget::Dir(dir) => {
            // 不带引号的目录路径会被 Explorer 在逗号/等号处拆分。
            cmd.raw_arg(explorer_dir_arg(dir)?);
        }
    }
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map(|_| ())
}

#[cfg(target_os = "macos")]
fn spawn_reveal(target: &RevealTarget) -> std::io::Result<()> {
    let mut cmd = Command::new("open");
    match target {
        RevealTarget::File(path) => {
            cmd.arg("-R").arg(path);
        }
        RevealTarget::Dir(dir) => {
            cmd.arg(dir);
        }
    }
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    let _ = child.wait();
    Ok(())
}

#[cfg(all(unix, not(target_os = "macos")))]
fn spawn_reveal(target: &RevealTarget) -> std::io::Result<()> {
    // xdg-open 只能打开目录，不能在文件管理器里选中文件。
    let dir = match target {
        RevealTarget::Dir(dir) => dir,
        RevealTarget::File(path) => path.parent().unwrap_or(path),
    };
    let mut child = Command::new("xdg-open")
        .arg(dir)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    let _ = child.wait();
    Ok(())
}

/// 一笔已记录、等待 Finished 的下载。
struct PendingDownload {
    label: String,
    path: PathBuf,
    at: Instant,
}

/// 按 URL 记录 Requested 的落盘路径，并在 Finished 时只消费一份对应记录。
///
/// Linux 的 WebKitGTK 共享一个 WebContext：每个挂过 on_download 的 webview 都会在
/// 同一 context 上追加下载回调。decide-destination 是 true-handled 信号，Requested
/// 只由最先注册的窗口（main，隐藏到托盘时一直存在）收到；Finished 则会对每个仍
/// 打开的窗口各触发一次。记录里保存窗口 label，Finished 只消费 label 匹配的记录，
/// 让一次下载只打开一次文件管理器。macOS 的 Finished 拿不到路径（平台限制），靠
/// 这里记录的 path 兜底。
struct DownloadTracker {
    pending: HashMap<String, VecDeque<PendingDownload>>,
}

const PENDING_DOWNLOAD_TTL: Duration = Duration::from_secs(24 * 60 * 60);

impl DownloadTracker {
    fn new() -> Self {
        Self {
            pending: HashMap::new(),
        }
    }

    fn prune(&mut self, now: Instant) {
        self.pending.retain(|_, queue| {
            queue.retain(|entry| now.saturating_duration_since(entry.at) < PENDING_DOWNLOAD_TTL);
            !queue.is_empty()
        });
    }

    fn requested(&mut self, label: &str, url: &str, path: &Path) {
        let now = Instant::now();
        self.prune(now);
        let queue = self.pending.entry(url.to_string()).or_default();
        queue.push_back(PendingDownload {
            label: label.to_string(),
            path: path.to_path_buf(),
            at: now,
        });
    }

    /// 返回本次 Finished 需要打开查看的路径；重复/非匹配窗口的 Finished 返回 None。
    fn finished(
        &mut self,
        label: &str,
        url: &str,
        path: Option<PathBuf>,
        success: bool,
    ) -> Option<PathBuf> {
        self.prune(Instant::now());
        let queue = self.pending.get_mut(url)?;
        let candidates: Vec<usize> = queue
            .iter()
            .enumerate()
            .filter(|(_, entry)| entry.label == label)
            .map(|(index, _)| index)
            .collect();
        if candidates.is_empty() {
            return None;
        }
        let chosen = if let Some(event_path) = path.as_deref() {
            candidates
                .iter()
                .copied()
                .find(|&index| queue[index].path.as_path() == event_path)
                .unwrap_or(candidates[0])
        } else if candidates.len() == 1 {
            candidates[0]
        } else if success {
            // macOS Finished 没有 path：同窗口同 URL 并发时优先挑已落盘的那笔。
            candidates
                .iter()
                .copied()
                .find(|&index| queue[index].path.is_file())
                .unwrap_or(candidates[0])
        } else {
            // 失败事件不会生成文件：优先移除未落盘的记录，避免误删成功那笔。
            candidates
                .iter()
                .copied()
                .find(|&index| !queue[index].path.is_file())
                .unwrap_or(candidates[0])
        };
        let record = match queue.remove(chosen) {
            Some(record) => record,
            None => return None,
        };
        if queue.is_empty() {
            self.pending.remove(url);
        }
        if !success {
            return None;
        }
        Some(path.unwrap_or(record.path))
    }
}

fn download_tracker() -> &'static Mutex<DownloadTracker> {
    static TRACKER: OnceLock<Mutex<DownloadTracker>> = OnceLock::new();
    TRACKER.get_or_init(|| Mutex::new(DownloadTracker::new()))
}

fn reveal_downloaded_file(path: PathBuf) {
    let spawned = std::thread::Builder::new()
        .name("mybooks-reveal-download".into())
        .spawn(move || {
            let Some(target) = reveal_target(&path) else {
                eprintln!("[download] 找不到下载文件或其目录: {}", path.display());
                return;
            };
            if let Err(err) = spawn_reveal(&target) {
                eprintln!("[download] 打开下载目录失败 ({}): {err}", path.display());
            }
        });
    if let Err(err) = spawned {
        eprintln!("[download] 启动打开下载目录线程失败: {err}");
    }
}

/// 桌面壳统一下载处理：保持 wry/WebView 默认落盘路径（系统下载目录），
/// 下载成功后在资源管理器中打开文件所在目录方便查看。
fn handle_download_event(webview_label: &str, event: tauri::webview::DownloadEvent<'_>) -> bool {
    use tauri::webview::DownloadEvent;
    match event {
        DownloadEvent::Requested { url, destination } => {
            if let Ok(mut tracker) = download_tracker().lock() {
                tracker.requested(webview_label, url.as_str(), destination);
            }
            true
        }
        DownloadEvent::Finished { url, path, success } => {
            let saved = download_tracker().lock().ok().and_then(|mut tracker| {
                tracker.finished(webview_label, url.as_str(), path, success)
            });
            if let Some(saved) = saved {
                reveal_downloaded_file(saved);
            }
            true
        }
        // non_exhaustive：未来新增事件默认放行。
        _ => true,
    }
}

/// 主窗口只允许加载 Tauri 自身页面和当前后端的两个端口；其他 loopback 端口
/// 交给系统浏览器，避免本地服务页面拿到主窗口的 remote ACL。
fn is_allowed_main_url(app: &AppHandle, url: &Url) -> bool {
    if url.scheme() == "tauri" {
        return true;
    }
    let host = url.host_str().unwrap_or("").to_ascii_lowercase();
    if host == "tauri.localhost" {
        return true;
    }
    let local = host == "127.0.0.1" || host == "localhost" || host == "::1";
    if !local {
        return false;
    }
    let port = url.port_or_known_default();
    let state = app.state::<AppState>();
    let guard = state.backend.lock().unwrap();
    if let Some(backend) = guard.as_ref() {
        if port == Some(backend.port) {
            return true;
        }
        if backend.reader_port != 0 && port == Some(backend.reader_port) {
            return true;
        }
    }
    false
}

fn is_backend_window_label(label: &str) -> bool {
    label.starts_with("reader-") || label.starts_with("preview-")
}

fn close_backend_windows(app: &AppHandle) {
    for (label, window) in app.webview_windows() {
        if is_backend_window_label(&label) {
            let _ = window.close();
        }
    }
}

fn webview_data_dir() -> Option<PathBuf> {
    std::env::var("MYBOOKS_WEBVIEW_DATA_DIR")
        .ok()
        .map(|v| v.trim().to_string())
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
}

fn open_reader_window(app: &AppHandle, url: Url) {
    let state = app.state::<AppState>();
    let seq = state.reader_seq.fetch_add(1, Ordering::SeqCst) + 1;
    let label = format!("reader-{seq}");
    // 阅读器窗口同样允许本机自签证书（HTTPS 模式），外链一律交给系统浏览器。
    let nav_app = app.clone();
    let nav_label = label.clone();
    let mut builder = tauri::WebviewWindowBuilder::new(
        app,
        &label,
        tauri::WebviewUrl::External(url),
    )
    .title("MyBooks 阅读器")
    .inner_size(1180.0, 860.0)
    .min_inner_size(720.0, 560.0)
    .center()
    .initialization_script_for_all_frames(READER_INIT_SCRIPT)
    .on_new_window(move |url, _features| {
        let host = url.host_str().unwrap_or("").to_ascii_lowercase();
        let internal = host == "127.0.0.1" || host == "localhost" || url.scheme() == "tauri";
        if internal {
            if let Some(win) = nav_app.get_webview_window(&nav_label) {
                let _ = win.navigate(url.clone());
                let _ = win.set_focus();
            }
        } else {
            open_external_url(url.as_str());
        }
        tauri::webview::NewWindowResponse::Deny
    })
    .on_navigation(move |url| {
        let scheme = url.scheme();
        if scheme == "http" || scheme == "https" {
            let host = url.host_str().unwrap_or("").to_ascii_lowercase();
            if host != "127.0.0.1" && host != "localhost" && host != "::1" {
                open_external_url(url.as_str());
                return false;
            }
        }
        true
    })
    .on_download(|webview, event| handle_download_event(webview.label(), event));
    #[cfg(windows)]
    {
        builder = builder.additional_browser_args(WEBVIEW_ARGS);
    }
    if let Some(dir) = webview_data_dir() {
        builder = builder.data_directory(dir);
    }
    match builder.build() {
        Ok(window) => {
            let _ = window.show();
            let _ = window.set_focus();
        }
        Err(err) => eprintln!("[reader] 打开阅读窗口失败: {err}"),
    }
}

fn open_preview_window(app: &AppHandle, url: Url) {
    let state = app.state::<AppState>();
    let seq = state.preview_seq.fetch_add(1, Ordering::SeqCst) + 1;
    let label = format!("preview-{seq}");
    let nav_app = app.clone();
    let new_window_app = app.clone();
    let mut builder = tauri::WebviewWindowBuilder::new(
        app,
        &label,
        tauri::WebviewUrl::External(url),
    )
    .title("MyBooks 预览")
    .inner_size(900.0, 820.0)
    .min_inner_size(480.0, 360.0)
    .center()
    .on_new_window(move |url, _features| handle_new_window(&new_window_app, url))
    .on_navigation(move |url| {
        // 预览窗口只展示当前后端的资源；外链交给系统浏览器，其他 scheme 一律拒绝。
        if url.scheme() == "http" || url.scheme() == "https" {
            if is_allowed_main_url(&nav_app, url) {
                return true;
            }
            open_external_url(url.as_str());
        }
        false
    })
    .on_download(|webview, event| handle_download_event(webview.label(), event));
    #[cfg(windows)]
    {
        builder = builder.additional_browser_args(WEBVIEW_ARGS);
    }
    if let Some(dir) = webview_data_dir() {
        builder = builder.data_directory(dir);
    }
    match builder.build() {
        Ok(window) => {
            let _ = window.show();
            let _ = window.set_focus();
        }
        Err(err) => eprintln!("[preview] 打开预览窗口失败: {err}"),
    }
}

/// 新窗口请求统一分发：阅读器→阅读窗口，`/get/*` 裸资源→预览窗口，
/// 其他本机前端页面→主窗口导航，外链→系统浏览器。
fn handle_new_window(app: &AppHandle, url: Url) -> tauri::webview::NewWindowResponse<Wry> {
    if is_reader_url(&url) {
        let app = app.clone();
        std::thread::spawn(move || open_reader_window(&app, url));
        return tauri::webview::NewWindowResponse::Deny;
    }
    if is_allowed_main_url(app, &url) {
        if is_preview_url(&url) {
            let app = app.clone();
            std::thread::spawn(move || open_preview_window(&app, url));
            return tauri::webview::NewWindowResponse::Deny;
        }
        if let Some(win) = app.get_webview_window("main") {
            let _ = win.navigate(url.clone());
            let _ = win.show();
            let _ = win.set_focus();
        }
    } else {
        open_external_url(url.as_str());
    }
    tauri::webview::NewWindowResponse::Deny
}

fn start_backend_blocking(app: &AppHandle) -> Result<u16, String> {
    let state = app.state::<AppState>();
    if state.starting.swap(true, Ordering::SeqCst) {
        return Err("后端正在启动中".into());
    }
    let result: Result<u16, String> = (|| {
        let cfg = state
            .cfg
            .lock()
            .unwrap()
            .clone()
            .ok_or_else(|| "尚未完成首启设置".to_string())?;
        {
            let old = state.backend.lock().unwrap().take();
            if let Some(mut old) = old {
                // 阅读器/预览窗口依赖旧后端端口/会话；重启前后统一关闭，避免留下断连窗口。
                // 先释放 backend 锁：window.close 会回主线程，主线程导航时也要拿这把锁。
                close_backend_windows(app);
                stop_backend(&mut old);
            }
        }
        let backend = spawn_backend(&cfg)?;
        let port = backend.port;
        // backend.json 在启动状态服务器 bind 之前写入；等端口真正能应答再
        // 导航，避免 WebView2 落到“连接被拒绝”错误页且没有工具条可刷新。
        let wait_until = Instant::now() + Duration::from_secs(30);
        while Instant::now() < wait_until {
            if http_ok(port, cfg.https) {
                break;
            }
            std::thread::sleep(Duration::from_millis(200));
        }
        *state.backend.lock().unwrap() = Some(backend);
        navigate_to_backend(app, port);
        Ok(port)
    })();
    match &result {
        Ok(_) => {
            *state.last_error.lock().unwrap() = None;
        }
        Err(err) => {
            *state.last_error.lock().unwrap() = Some(err.clone());
        }
    }
    state.starting.store(false, Ordering::SeqCst);
    result
}

fn spawn_start_thread(app: &AppHandle) {
    let handle = app.clone();
    std::thread::spawn(move || {
        let _ = start_backend_blocking(&handle);
    });
}

fn start_monitor(app: AppHandle) {
    std::thread::spawn(move || {
        let mut failures = 0u32;
        loop {
            std::thread::sleep(Duration::from_secs(5));
            let state = app.state::<AppState>();
            if state.quitting.load(Ordering::SeqCst) {
                return;
            }
            let tls = state
                .cfg
                .lock()
                .unwrap()
                .as_ref()
                .map(|c| c.https)
                .unwrap_or(false);
            let target = state.backend.lock().unwrap().as_ref().map(|b| HealthTarget {
                port: b.port,
                control_port: b.control_port,
                token: b.token.clone(),
                tls,
            });
            let health = match &target {
                Some(target) => backend_health(target),
                None => Health::Down,
            };
            if health == Health::Ok {
                failures = 0;
                continue;
            }
            failures += 1;
            if failures < 2 {
                continue;
            }
            if health == Health::ReaderDown {
                eprintln!("[monitor] MyReader static server unresponsive; restarting backend");
            }
            failures = 0;
            let handle = app.clone();
            std::thread::spawn(move || {
                let _ = start_backend_blocking(&handle);
            });
        }
    });
}

fn apply_autostart(app: &AppHandle, enable: bool) {
    use tauri_plugin_autostart::ManagerExt;
    let manager = app.autolaunch();
    let result = if enable {
        manager.enable()
    } else {
        manager.disable()
    };
    if let Err(err) = result {
        eprintln!("[desktop] 设置开机自启失败: {err}");
    }
}

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn open_in_browser(app: &AppHandle) {
    let port = app
        .state::<AppState>()
        .backend
        .lock()
        .unwrap()
        .as_ref()
        .map(|b| b.port);
    if let Some(port) = port {
        let url = format!("{}://127.0.0.1:{port}/", backend_scheme(app));
        open_external_url(&url);
    }
}

fn open_external_url(url: &str) {
    // 只放行浏览器/邮件协议；WebView 里的 target=_blank 外链交给系统默认程序。
    // Windows 不用 `cmd /C start`：URL 里的 `&` 会被 cmd 当作命令分隔符
    // （命令注入），rundll32 直接接收 argv，不经过 shell。
    if !(url.starts_with("http://") || url.starts_with("https://")
        || url.starts_with("mailto:"))
    {
        return;
    }
    #[cfg(windows)]
    let mut cmd = {
        let mut cmd = Command::new("rundll32.exe");
        cmd.args(["url.dll,FileProtocolHandler", url]);
        cmd
    };
    #[cfg(target_os = "macos")]
    let mut cmd = {
        let mut cmd = Command::new("open");
        cmd.arg(url);
        cmd
    };
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut cmd = {
        let mut cmd = Command::new("xdg-open");
        cmd.arg(url);
        cmd
    };
    let _ = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn();
}

fn quit_app(app: &AppHandle) {
    let state = app.state::<AppState>();
    state.quitting.store(true, Ordering::SeqCst);
    PREVENT_SLEEP.store(false, Ordering::SeqCst);
    if let Some(mut backend) = state.backend.lock().unwrap().take() {
        stop_backend(&mut backend);
    }
    app.exit(0);
}

// ---------------- 常驻：阻止系统休眠 ----------------

static PREVENT_SLEEP: AtomicBool = AtomicBool::new(false);
#[cfg(windows)]
static SLEEP_KEEPER_STARTED: AtomicBool = AtomicBool::new(false);

fn apply_prevent_sleep(enable: bool) {
    PREVENT_SLEEP.store(enable, Ordering::SeqCst);
    #[cfg(windows)]
    {
        if !SLEEP_KEEPER_STARTED.swap(true, Ordering::SeqCst) {
            // 单线程常驻：flag=false 时释放 ES_CONTINUOUS，重新开启无需再起线程。
            std::thread::spawn(|| {
                use winapi::um::winbase::SetThreadExecutionState;
                use winapi::um::winnt::{ES_CONTINUOUS, ES_SYSTEM_REQUIRED};
                loop {
                    if PREVENT_SLEEP.load(Ordering::SeqCst) {
                        unsafe {
                            SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED);
                        }
                    } else {
                        unsafe {
                            SetThreadExecutionState(ES_CONTINUOUS);
                        }
                    }
                    std::thread::sleep(Duration::from_secs(10));
                }
            });
        }
    }
    #[cfg(not(windows))]
    {
        let _ = enable;
    }
}

fn build_tray_menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let cfg = app.state::<AppState>().cfg.lock().unwrap().clone();
    let flag = |f: fn(&DesktopConfig) -> bool| cfg.as_ref().map(f).unwrap_or(false);
    let open = MenuItem::with_id(app, "open", "打开主界面", true, None::<&str>)?;
    let browser = MenuItem::with_id(app, "browser", "在浏览器打开", true, None::<&str>)?;
    let lan = CheckMenuItem::with_id(
        app,
        "toggle_lan",
        "允许局域网访问",
        true,
        cfg.as_ref().map(|c| c.lan).unwrap_or_else(default_lan),
        None::<&str>,
    )?;
    let https = CheckMenuItem::with_id(
        app, "toggle_https", "启用 HTTPS", true, flag(|c| c.https), None::<&str>)?;
    let autostart = CheckMenuItem::with_id(
        app, "toggle_autostart", "开机自动启动", true, flag(|c| c.autostart), None::<&str>)?;
    let sleep = CheckMenuItem::with_id(
        app, "toggle_sleep", "阻止系统休眠", true, flag(|c| c.prevent_sleep), None::<&str>)?;
    let sep1 = tauri::menu::PredefinedMenuItem::separator(app)?;
    let sep2 = tauri::menu::PredefinedMenuItem::separator(app)?;
    let restart = MenuItem::with_id(app, "restart", "重启服务", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
    Menu::with_items(
        app,
        &[&open, &browser, &sep1, &lan, &https, &autostart, &sleep, &sep2, &restart, &quit],
    )
}

fn refresh_tray(app: &AppHandle) {
    if let Some(tray) = app.tray_by_id("main") {
        match build_tray_menu(app) {
            Ok(menu) => {
                let _ = tray.set_menu(Some(menu));
            }
            Err(err) => eprintln!("[tray] 刷新菜单失败: {err}"),
        }
    }
}

fn toggle_desktop_option(app: &AppHandle, key: &str) {
    let state = app.state::<AppState>();
    let snapshot = {
        let mut guard = state.cfg.lock().unwrap();
        let Some(cfg) = guard.as_mut() else {
            return;
        };
        match key {
            "lan" => cfg.lan = !cfg.lan,
            "https" => cfg.https = !cfg.https,
            "autostart" => cfg.autostart = !cfg.autostart,
            "prevent_sleep" => cfg.prevent_sleep = !cfg.prevent_sleep,
            _ => return,
        }
        cfg.clone()
    };
    if let Err(err) = save_config(app, &snapshot) {
        eprintln!("[desktop] 保存桌面选项失败: {err}");
    }
    *state.cfg.lock().unwrap() = Some(snapshot.clone());
    match key {
        "autostart" => apply_autostart(app, snapshot.autostart),
        "prevent_sleep" => apply_prevent_sleep(snapshot.prevent_sleep),
        // 端口绑定/协议变化必须重启后端；阅读器窗口会随之关闭。
        "lan" | "https" => spawn_start_thread(app),
        _ => {}
    }
    refresh_tray(app);
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let menu = build_tray_menu(app)?;
    let mut builder = TrayIconBuilder::with_id("main")
        .tooltip("MyBooks")
        .menu(&menu)
        // 左键直接唤起主窗口；右键仍然弹菜单。
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            // Windows 上左键抬起和双击都会派发；两者都做幂等的 show_main，
            // 避免用户双击时因为吞掉第一次 Click 而毫无反应。
            let activate = matches!(
                event,
                TrayIconEvent::Click {
                    button: MouseButton::Left,
                    button_state: MouseButtonState::Up,
                    ..
                } | TrayIconEvent::DoubleClick {
                    button: MouseButton::Left,
                    ..
                }
            );
            if activate {
                show_main(tray.app_handle());
            }
        })
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show_main(app),
            "browser" => open_in_browser(app),
            "toggle_lan" => toggle_desktop_option(app, "lan"),
            "toggle_https" => toggle_desktop_option(app, "https"),
            "toggle_autostart" => toggle_desktop_option(app, "autostart"),
            "toggle_sleep" => toggle_desktop_option(app, "prevent_sleep"),
            "restart" => spawn_start_thread(app),
            "quit" => quit_app(app),
            _ => {}
        });
    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    builder.build(app)?;
    Ok(())
}

// ---------------- 前端命令 ----------------

#[tauri::command]
fn get_bootstrap(app: AppHandle) -> serde_json::Value {
    let state = app.state::<AppState>();
    let cfg = state.cfg.lock().unwrap().clone();
    let (running, port) = {
        let guard = state.backend.lock().unwrap();
        (
            guard.is_some(),
            guard.as_ref().map(|b| b.port),
        )
    };
    let error = state.last_error.lock().unwrap().clone();
    serde_json::json!({
        "configured": cfg.is_some(),
        "dataDir": cfg.as_ref().map(|c| c.data_dir.clone()).unwrap_or_else(default_data_dir),
        "library": cfg.as_ref().map(|c| c.library.clone()).unwrap_or_else(default_library),
        "port": cfg.as_ref().map(|c| c.port).unwrap_or_else(default_port),
        "autostart": cfg.as_ref().map(|c| c.autostart).unwrap_or(false),
        "lan": cfg.as_ref().map(|c| c.lan).unwrap_or_else(default_lan),
        "https": cfg.as_ref().map(|c| c.https).unwrap_or(false),
        "preventSleep": cfg.as_ref().map(|c| c.prevent_sleep).unwrap_or(false),
        "running": running,
        "webPort": port,
        "error": error,
    })
}

#[tauri::command]
fn get_status(app: AppHandle) -> serde_json::Value {
    let state = app.state::<AppState>();
    let (running, port) = {
        let guard = state.backend.lock().unwrap();
        (guard.is_some(), guard.as_ref().map(|b| b.port))
    };
    serde_json::json!({
        "running": running,
        "webPort": port,
        "error": state.last_error.lock().unwrap().clone(),
    })
}

#[tauri::command]
fn save_setup(
    app: AppHandle,
    data_dir: String,
    library: String,
    port: u16,
    autostart: bool,
    lan: bool,
    https: bool,
    prevent_sleep: bool,
) -> Result<(), String> {
    let data_dir = data_dir.trim().to_string();
    let library = library.trim().to_string();
    if data_dir.is_empty() || library.is_empty() {
        return Err("数据目录和书库目录不能为空".into());
    }
    if cfg!(windows) && library.chars().count() >= 75 {
        return Err("书库路径过长：calibre 在 Windows 上要求少于 75 个字符".into());
    }
    let cfg = DesktopConfig {
        data_dir,
        library,
        port: if port == 0 { default_port() } else { port },
        autostart,
        lan,
        https,
        prevent_sleep,
        install_root: install_root_string(),
        options_rev: CURRENT_OPTIONS_REV,
    };
    fs::create_dir_all(&cfg.data_dir).map_err(|e| format!("创建数据目录失败: {e}"))?;
    save_config(&app, &cfg)?;
    *app.state::<AppState>().cfg.lock().unwrap() = Some(cfg.clone());
    apply_autostart(&app, cfg.autostart);
    apply_prevent_sleep(cfg.prevent_sleep);
    refresh_tray(&app);
    spawn_start_thread(&app);
    Ok(())
}

#[tauri::command]
fn set_desktop_options(
    app: AppHandle,
    lan: bool,
    https: bool,
    autostart: bool,
    prevent_sleep: bool,
) -> Result<(), String> {
    let state = app.state::<AppState>();
    let cfg = {
        let mut guard = state.cfg.lock().unwrap();
        let cfg = guard.as_mut().ok_or_else(|| "尚未完成首启设置".to_string())?;
        cfg.lan = lan;
        cfg.https = https;
        cfg.autostart = autostart;
        cfg.prevent_sleep = prevent_sleep;
        cfg.clone()
    };
    save_config(&app, &cfg)?;
    *state.cfg.lock().unwrap() = Some(cfg.clone());
    apply_autostart(&app, cfg.autostart);
    apply_prevent_sleep(cfg.prevent_sleep);
    refresh_tray(&app);
    spawn_start_thread(&app);
    Ok(())
}

#[tauri::command]
fn restart_backend(app: AppHandle) -> Result<(), String> {
    spawn_start_thread(&app);
    Ok(())
}

#[tauri::command]
fn quit_app_command(app: AppHandle) {
    quit_app(&app);
}

/// 注入到 mybooks 页面：target="_blank" 链接 + 桌面导航工具条。
/// 脚本源文件独立放在 `desktop/src/desktop-init.js`，便于浏览器侧单测。
const PAGE_INIT_SCRIPT: &str = include_str!("../../src/desktop-init.js");

/// 注入到阅读器窗口的所有 frame：F11 / Alt+Enter 切换全屏。静态导出的
/// MyReader 是 web 构建，自身只保留了 Tauri 平台的全屏分支；这里用 HTML5
/// Fullscreen（Windows 由 wry 同步成原生无边框窗口，macOS/Linux 交给系统
/// WebView）。全 frame 注入是为了让焦点在 EPUB 正文 iframe 里时也能生效。
const READER_INIT_SCRIPT: &str = include_str!("../../src/reader-init.js");


fn main() {
    tauri::Builder::default()        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app);
        }))
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            get_bootstrap,
            get_status,
            save_setup,
            set_desktop_options,
            restart_backend,
            quit_app_command
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            eprintln!("[setup] creating main window");
            let nav_app = handle.clone();
            let nav_app_nav = handle.clone();
            let mut builder = tauri::WebviewWindowBuilder::new(
                app,
                "main",
                tauri::WebviewUrl::App("index.html".into()),
            )
            .title("MyBooks")
            .inner_size(1280.0, 860.0)
            .min_inner_size(960.0, 640.0)
            .visible(false)
            .center()
            .resizable(true)
            .initialization_script(PAGE_INIT_SCRIPT);
            #[cfg(windows)]
            {
                builder = builder.additional_browser_args(WEBVIEW_ARGS);
            }
            if let Some(dir) = webview_data_dir() {
                builder = builder.data_directory(dir);
            }
            let window = builder
                .on_new_window(move |url, _features| {
                    // mybooks 前端大量 target="_blank"（书籍详情/阅读器/封面等）。
                    // WebView2/Tauri 默认 Deny 新窗口 → 点击毫无反应。这里：
                    //  - 阅读器 URL → 独立阅读窗口
                    //  - /get/* 裸资源（封面图/缩略图等）→ 独立预览窗口
                    //  - 其他本机前端页面 URL → 在主窗口导航
                    //  - 外链 → 系统默认浏览器
                    handle_new_window(&nav_app, url)
                })
                // 无 target=_blank 的阅读链接（例如 @click 直接 location.href）
                // 也会在这里被拦下，改成新窗口。
                .on_navigation(move |url| {
                    if is_reader_url(url) {
                        let app = nav_app_nav.clone();
                        let target = url.clone();
                        std::thread::spawn(move || open_reader_window(&app, target));
                        return false;
                    }
                    // HTTPS 模式对整个 webview 关闭了证书校验；外部页面和
                    // 其他 loopback 服务页面都不应在这个窗口里加载。
                    let scheme = url.scheme();
                    if scheme == "http" || scheme == "https" {
                        if !is_allowed_main_url(&nav_app_nav, url) {
                            open_external_url(url.as_str());
                            return false;
                        }
                    }
                    true
                })
                .on_download(|webview, event| handle_download_event(webview.label(), event))
                .build()?;
            eprintln!("[setup] loading config");
            let loaded = match load_config(&handle) {
                Ok(value) => value,
                Err(err) => {
                    eprintln!("[setup] load_config failed: {err}");
                    None
                }
            };
            *handle.state::<AppState>().cfg.lock().unwrap() = loaded.clone();
            if let Some(cfg) = loaded.as_ref() {
                apply_prevent_sleep(cfg.prevent_sleep);
            }
            // 托盘失败不应阻断应用（例如受限会话/无桌面 shell 环境）
            if let Err(err) = build_tray(&handle) {
                eprintln!("[setup] tray unavailable: {err}");
            }
            if loaded.is_some() {
                spawn_start_thread(&handle);
            } else {
                let _ = window.show();
            }
            start_monitor(handle);
            eprintln!("[setup] done");
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                // 只有主窗口收进托盘；阅读器窗口正常关闭（否则会越开越多隐藏窗口）。
                if window.label() != "main" {
                    return;
                }
                // 关闭窗口 = 收进托盘，后端继续后台运行（下载/扫描/同步不中断）
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building mybooks desktop")
        .run(|_app, _event| {});
}

#[cfg(test)]
mod tests {
    use super::*;

    fn desktop_config(data_dir: &str, library: &str, install_root: &str) -> DesktopConfig {
        DesktopConfig {
            data_dir: data_dir.to_string(),
            library: library.to_string(),
            port: 8080,
            autostart: false,
            lan: false,
            https: false,
            prevent_sleep: false,
            install_root: install_root.to_string(),
            options_rev: CURRENT_OPTIONS_REV,
        }
    }

    #[test]
    fn reader_paths_are_detected() {
        assert!(is_reader_path("/read/1"));
        assert!(is_reader_path("/read/1?format=epub"));
        assert!(is_reader_path("/readerx/open"));
        assert!(is_reader_path("/reader"));
        assert!(!is_reader_path("/book/1"));
        assert!(!is_reader_path("/readers"));
    }

    #[test]
    fn only_loopback_reader_urls_open_a_window() {
        let local = Url::parse("http://127.0.0.1:8080/read/1").unwrap();
        assert!(is_reader_url(&local));
        let lan = Url::parse("http://192.168.1.10:8080/read/1").unwrap();
        assert!(!is_reader_url(&lan));
        let external = Url::parse("https://example.com/read/1").unwrap();
        assert!(!is_reader_url(&external));
    }

    #[test]
    fn preview_asset_paths_are_get_assets_only() {
        assert!(is_preview_asset_path("/get/cover/1.jpg"));
        assert!(is_preview_asset_path("/get/thumb_240_320/1.jpg"));
        assert!(is_preview_asset_path("/get/pcover?url=x"));
        assert!(!is_preview_asset_path("/api/book/1.epub"));
        assert!(!is_preview_asset_path("/opds"));
        assert!(!is_preview_asset_path("/webdav/"));
        assert!(!is_preview_asset_path("/read/1"));
        assert!(!is_preview_asset_path("/book/1"));
        assert!(!is_preview_asset_path("/admin/books"));
    }

    #[test]
    fn backend_windows_cover_reader_and_preview_labels() {
        assert!(is_backend_window_label("reader-1"));
        assert!(is_backend_window_label("preview-2"));
        assert!(!is_backend_window_label("main"));
    }

    #[test]
    fn preview_urls_are_loopback_assets_only() {
        let cover = Url::parse("http://127.0.0.1:8080/get/cover/1.jpg").unwrap();
        assert!(is_preview_url(&cover));
        let lan = Url::parse("http://192.168.1.10:8080/get/cover/1.jpg").unwrap();
        assert!(!is_preview_url(&lan));
        let external = Url::parse("https://example.com/get/cover/1.jpg").unwrap();
        assert!(!is_preview_url(&external));
        let page = Url::parse("http://127.0.0.1:8080/book/1").unwrap();
        assert!(!is_preview_url(&page));
        let tauri = Url::parse("tauri://localhost/get/cover/1.jpg").unwrap();
        assert!(!is_preview_url(&tauri));
    }

    // 换目录安装后，旧安装留下的配置不能继续生效（否则后端仍读写旧数据目录）。
    #[test]
    fn config_from_previous_install_is_rebuilt() {
        let (cfg, usable) = reconcile_config(
            desktop_config("C:\\Old\\data", "C:\\Old\\library", ""),
            "D:\\New",
            "D:\\New\\data",
            "D:\\New\\library",
        );
        assert!(!usable);
        assert_eq!(cfg.data_dir, "D:\\New\\data");
        assert_eq!(cfg.library, "D:\\New\\library");
        assert_eq!(cfg.install_root, "D:\\New");
        assert_eq!(cfg.port, 8080);
        // 重建只换安装路径，旧配置里的选项值保留
        assert!(!cfg.lan);
        assert!(!cfg.https);
    }

    // 旧版本配置没有 installRoot，但路径正好是本安装默认值：原地升级，保留配置。
    #[test]
    fn legacy_config_at_same_default_paths_is_kept() {
        let (cfg, usable) = reconcile_config(
            desktop_config("D:\\New\\data\\", "D:\\New\\library", ""),
            "D:\\New",
            "D:\\New\\data",
            "D:\\New\\library",
        );
        assert!(usable);
        assert_eq!(cfg.install_root, "D:\\New");
    }

    // 同一安装目录下的自定义路径保留（installRoot 匹配）。
    #[test]
    fn same_install_keeps_custom_paths() {
        let (cfg, usable) = reconcile_config(
            desktop_config("E:\\Books\\data", "E:\\Books\\library", "D:\\New"),
            "D:\\New",
            "D:\\New\\data",
            "D:\\New\\library",
        );
        assert!(usable);
        assert_eq!(cfg.data_dir, "E:\\Books\\data");
        assert_eq!(cfg.library, "E:\\Books\\library");
    }

    // 新安装默认允许局域网访问（手机/平板直接可打开）。
    #[test]
    fn new_config_enables_lan_by_default() {
        let cfg = default_desktop_config(
            "D:\\data".into(),
            "D:\\lib".into(),
            "D:\\app".into(),
        );
        assert!(cfg.lan);
        assert_eq!(cfg.port, 8080);
        assert!(!cfg.https);
    }

    // 旧配置没有 lan 字段：按新默认值开启；旧配置里的显式 false 由版本迁移一次性开启。
    #[test]
    fn missing_lan_field_defaults_enabled_and_explicit_false_kept() {
        let missing: DesktopConfig = serde_json::from_str(
            r#"{"dataDir":"D:\\data","library":"D:\\lib"}"#,
        )
        .unwrap();
        assert!(missing.lan);
        assert_eq!(missing.port, 8080);
        let off: DesktopConfig = serde_json::from_str(
            r#"{"dataDir":"D:\\data","library":"D:\\lib","lan":false}"#,
        )
        .unwrap();
        assert!(!off.lan);
        assert_eq!(off.options_rev, 0);
    }

    #[test]
    fn legacy_lan_false_is_migrated_once_and_later_opt_out_persists() {
        let old: DesktopConfig = serde_json::from_str(
            r#"{"dataDir":"D:\\data","library":"D:\\lib","lan":false}"#,
        )
        .unwrap();
        let (migrated, changed) = migrate_config_options(old);
        assert!(changed);
        assert!(migrated.lan);
        assert_eq!(migrated.options_rev, CURRENT_OPTIONS_REV);

        // 迁移后用户再关闭 LAN：optionsRev=1，后续启动保持关闭
        let off: DesktopConfig = serde_json::from_str(
            r#"{"dataDir":"D:\\data","library":"D:\\lib","lan":false,"optionsRev":1}"#,
        )
        .unwrap();
        let (kept, changed) = migrate_config_options(off);
        assert!(!changed);
        assert!(!kept.lan);
        assert_eq!(kept.options_rev, CURRENT_OPTIONS_REV);
    }

    struct TempTestDir(PathBuf);

    impl Drop for TempTestDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn reveal_target_prefers_file_then_parent_directory() {
        let exe_dir = std::env::current_exe()
            .unwrap()
            .parent()
            .unwrap()
            .to_path_buf();
        let guard = TempTestDir(exe_dir.join(format!(
            "mybooks-reveal-test-{}",
            std::process::id()
        )));
        let base = &guard.0;
        let _ = std::fs::remove_dir_all(base);
        std::fs::create_dir_all(base).unwrap();
        let file = base.join("book.epub");
        std::fs::write(&file, b"epub").unwrap();

        assert_eq!(reveal_target(&file), Some(RevealTarget::File(file.clone())));
        // 下载文件被移走后回退到仍存在的下载目录
        assert_eq!(
            reveal_target(&base.join("missing.epub")),
            Some(RevealTarget::Dir(base.clone()))
        );
        assert_eq!(reveal_target(base), Some(RevealTarget::Dir(base.clone())));
        assert_eq!(reveal_target(&base.join("gone").join("book.epub")), None);
    }

    #[test]
    fn tracker_reveals_once_for_requesting_window_only() {
        let mut tracker = DownloadTracker::new();
        let url = "http://127.0.0.1:8080/api/book/1.epub?dl=a";
        let path = PathBuf::from(r"C:\Users\test\Downloads\book.epub");
        tracker.requested("main", url, &path);

        // Linux 共享 WebContext：其他已打开窗口的 Finished 不得重复触发或消费记录
        assert_eq!(
            tracker.finished("reader-1", url, Some(path.clone()), true),
            None
        );
        assert_eq!(tracker.finished("preview-1", url, None, true), None);
        // macOS Finished 没有 path，用记录兜底；随后重复 Finished 无动作
        assert_eq!(tracker.finished("main", url, None, true), Some(path.clone()));
        assert_eq!(tracker.finished("main", url, Some(path), true), None);
    }

    #[test]
    fn tracker_queues_same_url_and_drops_failed_downloads() {
        let mut tracker = DownloadTracker::new();
        let url = "http://127.0.0.1:8080/api/book/2.epub?dl=b";
        let first = PathBuf::from(r"C:\Users\test\Downloads\book.epub");
        let second = PathBuf::from(r"C:\Users\test\Downloads\book (1).epub");
        tracker.requested("main", url, &first);
        tracker.requested("main", url, &second);
        assert_eq!(tracker.finished("main", url, None, true), Some(first.clone()));
        assert_eq!(
            tracker.finished("main", url, Some(second.clone()), true),
            Some(second.clone())
        );
        // 不同窗口 label 的同 URL 下载按窗口标签匹配，不会错拿别的窗口的队列项
        tracker.requested("main", url, &first);
        tracker.requested("reader-1", url, &second);
        assert_eq!(
            tracker.finished("reader-1", url, None, true),
            Some(second.clone())
        );
        assert_eq!(
            tracker.finished("main", url, Some(first.clone()), true),
            Some(first)
        );
        // 失败事件消费记录但不触发打开
        tracker.requested("main", url, &second);
        assert_eq!(tracker.finished("main", url, None, false), None);
        assert_eq!(tracker.finished("main", url, Some(second), true), None);
    }

    #[test]
    fn tracker_ignores_expired_records() {
        let mut tracker = DownloadTracker::new();
        let url = "http://127.0.0.1:8080/api/book/3.epub?dl=c";
        let path = PathBuf::from(r"C:\Users\test\Downloads\book.epub");
        tracker.requested("main", url, &path);
        for entry in tracker.pending.get_mut(url).unwrap() {
            entry.at = Instant::now() - PENDING_DOWNLOAD_TTL - Duration::from_secs(1);
        }
        assert_eq!(tracker.finished("main", url, Some(path), true), None);
        assert!(tracker.pending.is_empty());
    }

    #[test]
    fn tracker_macos_out_of_order_same_window_uses_landed_file() {
        let exe_dir = std::env::current_exe()
            .unwrap()
            .parent()
            .unwrap()
            .to_path_buf();
        let guard = TempTestDir(exe_dir.join(format!(
            "mybooks-tracker-test-{}",
            std::process::id()
        )));
        let _ = std::fs::remove_dir_all(&guard.0);
        std::fs::create_dir_all(&guard.0).unwrap();
        let landed = guard.0.join("book (1).epub");
        std::fs::write(&landed, b"epub").unwrap();
        let missing = guard.0.join("book.epub");

        let mut tracker = DownloadTracker::new();
        let url = "http://127.0.0.1:8080/api/book/4.epub?dl=d";
        tracker.requested("main", url, &missing);
        tracker.requested("main", url, &landed);
        // macOS Finished 恒无 path：先失败的那笔应消费未落盘记录，不误删成功记录
        assert_eq!(tracker.finished("main", url, None, false), None);
        assert_eq!(tracker.finished("main", url, None, true), Some(landed));
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn windows_explorer_args_quote_paths() {
        assert_eq!(
            explorer_quoted_arg(Path::new("C:\\Users\\a b\\book.epub")).unwrap(),
            "\"C:\\Users\\a b\\book.epub\""
        );
        assert_eq!(explorer_dir_arg(Path::new("C:\\")).unwrap(), "C:\\");
        assert_eq!(
            explorer_dir_arg(Path::new("\\\\server\\share\\")).unwrap(),
            "\"\\\\server\\share\""
        );
        assert_eq!(
            explorer_dir_arg(Path::new("D:\\Books, 2026")).unwrap(),
            "\"D:\\Books, 2026\""
        );
        assert!(explorer_dir_arg(Path::new("D:\\bad\"name")).is_err());
    }
}
