fn main() {
    // 主窗口加载的是 http(s)://127.0.0.1，Tauri 视为 remote origin。没有 app
    // manifest 时 custom command 一律被 ACL 拒绝；生成 allow-<cmd> 权限后，
    // capabilities/default.json（本地首启页）与 remote.json（MyBooks 页）按需放行。
    let attributes = tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
            "get_bootstrap",
            "get_status",
            "save_setup",
            "set_desktop_options",
            "restart_backend",
            "quit_app_command",
        ]),
    );
    tauri_build::try_build(attributes).expect("failed to run tauri-build");
}
