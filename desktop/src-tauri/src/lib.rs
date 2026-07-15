use std::sync::{Arc, Mutex};

use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandChild;

fn stop_sidecar(child: CommandChild) {
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        use std::process::Command;

        // PyInstaller onefile uses a parent/child process pair. Kill the whole
        // tree so closing StoryVoice cannot leave the local API or GPU worker alive.
        let pid = child.pid().to_string();
        let _ = Command::new("taskkill")
            .args(["/PID", &pid, "/T", "/F"])
            .creation_flags(0x08000000)
            .status();
    }
    let _ = child.kill();
}

pub fn run() {
    let sidecar_child: Arc<Mutex<Option<CommandChild>>> = Arc::new(Mutex::new(None));
    let setup_child = Arc::clone(&sidecar_child);
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_shell::init())
        .setup(move |app| {
            if !cfg!(debug_assertions) {
                let (_rx, child) = app
                    .shell()
                    .sidecar("storyvoice-backend")?
                    .args(["--host", "127.0.0.1", "--port", "8765"])
                    .spawn()?;
                *setup_child.lock().expect("sidecar mutex poisoned") = Some(child);
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building StoryVoice Desktop");

    app.run(move |_app_handle, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            if let Some(child) = sidecar_child
                .lock()
                .expect("sidecar mutex poisoned")
                .take()
            {
                stop_sidecar(child);
            }
        }
    });
}
