use tauri_plugin_shell::ShellExt;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .setup(|app| {
            if !cfg!(debug_assertions) {
                let (_rx, _child) = app
                    .shell()
                    .sidecar("novel-voice-backend")?
                    .args(["--host", "127.0.0.1", "--port", "8765"])
                    .spawn()?;
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running Novel Voice Studio");
}

