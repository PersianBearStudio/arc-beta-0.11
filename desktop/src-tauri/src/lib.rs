//! Tauri entry point.

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            // Surface the shell in the log so a support bundle can confirm that the
            // desktop wrapper is what launched, not a bare browser tab.
            println!("A.R.C desktop shell ready (identifier: {})", app.config().identifier);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running the A.R.C desktop shell");
}