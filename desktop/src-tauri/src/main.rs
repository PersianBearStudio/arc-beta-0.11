//! A.R.C desktop shell.
//!
//! The shell is deliberately thin: it hosts the webview and nothing else. All
//! agency lives in the local Python kernel, so a compromised UI cannot grant the
//! agent new powers — it can only click buttons the API already exposes.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    arc_desktop_lib::run()
}