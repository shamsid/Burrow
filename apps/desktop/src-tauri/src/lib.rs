//! Burrow desktop shell.
//!
//! On start-up the shell makes a fresh session token, starts the engine
//! sidecar with it, and waits for the engine's `{"event":"ready","port":N}`
//! line on stdout. The screens ask for the port and token with the
//! `engine_info` command. The engine is stopped when the app exits.
//! Release builds also check for and install updates (see `updates`).

mod engine;
mod updates;

use engine::{EngineInfo, EngineState};
use tauri::{Manager, RunEvent, State};
use updates::PendingUpdate;

#[tauri::command]
async fn engine_info(state: State<'_, EngineState>) -> Result<EngineInfo, String> {
    state.wait_ready().await
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(EngineState::default())
        .manage(PendingUpdate::default())
        .setup(|app| {
            let handle = app.handle().clone();
            if updates::configured(&handle) {
                handle.plugin(tauri_plugin_updater::Builder::new().build())?;
            }
            engine::start(&handle)?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            engine_info,
            updates::update_feed,
            updates::update_check,
            updates::update_install
        ])
        .build(tauri::generate_context!())
        .expect("error while building Burrow");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            handle.state::<EngineState>().stop();
        }
    });
}
