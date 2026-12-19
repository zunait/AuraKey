mod audio;
mod config;
mod gemini;
mod paste;

use audio::{MicStream, SharedAudioBuffer};
use config::{AppConfig, HistoryEntry, SettingsView};
use gemini::{GeminiSession, ServerEvent, TranscriptBuffer};
use serde::Serialize;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::menu::{MenuBuilder, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, State, WebviewWindow};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};
use tokio::sync::Notify;

const PILL_IDLE_W: f64 = 220.0;
const PILL_IDLE_H: f64 = 52.0;
const PILL_ACTIVE_W: f64 = 460.0;
const PILL_ACTIVE_H: f64 = 112.0;
const PILL_BOTTOM_MARGIN: f64 = 72.0;
const MAX_HISTORY_ITEMS: usize = 12;

#[derive(Debug, Clone, Serialize)]
pub struct PillPayload {
    pub state: String,
    pub text: String,
    pub rms: f32,
    pub elapsed_s: u64,
    pub message: String,
    pub last_text: String,
}

struct ActiveSession {
    stop_flag: Arc<Notify>,
    cancel_flag: Arc<Notify>,
}

#[derive(Clone)]
struct AppState {
    config: Arc<Mutex<AppConfig>>,
    active: Arc<Mutex<Option<ActiveSession>>>,
    history: Arc<Mutex<Vec<HistoryEntry>>>,
    last_text: Arc<Mutex<String>>,
    current_hotkey: Arc<Mutex<String>>,
    pill_expanded: Arc<AtomicBool>,
}

fn now_label() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let h = (secs / 3600) % 24;
    let m = (secs / 60) % 60;
    let s = secs % 60;
    format!("{h:02}:{m:02}:{s:02} UTC")
}

fn position_pill(win: &WebviewWindow, width: f64, height: f64) {
    let _ = win.set_size(LogicalSize::new(width, height));
    if let Ok(Some(monitor)) = win.primary_monitor() {
        let scale = monitor.scale_factor();
        let screen_w = monitor.size().width as f64 / scale;
        let screen_h = monitor.size().height as f64 / scale;
        let x = ((screen_w - width) / 2.0).max(0.0);
        let y = (screen_h - height - PILL_BOTTOM_MARGIN).max(0.0);
        let _ = win.set_position(LogicalPosition::new(x, y));
    }
}

#[cfg(target_os = "windows")]
fn apply_no_activate(win: &WebviewWindow) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetWindowLongPtrW, SetWindowLongPtrW, GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
    };
    if let Ok(hwnd) = win.hwnd() {
        unsafe {
            let h = hwnd.0 as _;
            let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
            let next = ex | (WS_EX_NOACTIVATE as isize) | (WS_EX_TOOLWINDOW as isize);
            SetWindowLongPtrW(h, GWL_EXSTYLE, next);
        }
    }
}

#[cfg(not(target_os = "windows"))]
fn apply_no_activate(_win: &WebviewWindow) {}

fn emit_pill(
    app: &AppHandle,
    pill_expanded: &AtomicBool,
    state: &str,
    text: &str,
    rms: f32,
    elapsed_s: u64,
    message: &str,
    last_text: &str,
) {
    let expanded = state != "idle";
    if pill_expanded.swap(expanded, Ordering::Relaxed) != expanded {
        if let Some(win) = app.get_webview_window("pill") {
            let (w, h) = if expanded {
                (PILL_ACTIVE_W, PILL_ACTIVE_H)
            } else {
                (PILL_IDLE_W, PILL_IDLE_H)
            };
            position_pill(&win, w, h);
        }
    }
    let payload = PillPayload {
        state: state.to_string(),
        text: text.to_string(),
        rms,
        elapsed_s,
        message: message.to_string(),
        last_text: last_text.to_string(),
    };
    let _ = app.emit("aurakey://state", payload);
}

fn push_history(app_state: &AppState, text: &str, mode: &str, pasted: bool) {
    if text.trim().is_empty() {
        return;
    }
    if let Ok(mut last) = app_state.last_text.lock() {
        *last = text.to_string();
    }
    if let Ok(mut list) = app_state.history.lock() {
        list.insert(
            0,
            HistoryEntry {
                timestamp: now_label(),
                text: text.to_string(),
                mode: mode.to_string(),
                pasted,
            },
        );
        list.truncate(MAX_HISTORY_ITEMS);
    }
}

fn start_or_stop_recording(app: AppHandle, state: AppState) {
    let maybe_stop = {
        let guard = state.active.lock();
        if let Ok(g) = guard {
            g.as_ref().map(|s| s.stop_flag.clone())
        } else {
            None
        }
    };
    if let Some(stop_flag) = maybe_stop {
        stop_flag.notify_one();
        return;
    }

    let stop_flag = Arc::new(Notify::new());
    let cancel_flag = Arc::new(Notify::new());
    if let Ok(mut g) = state.active.lock() {
        *g = Some(ActiveSession {
            stop_flag: stop_flag.clone(),
            cancel_flag: cancel_flag.clone(),
        });
    }

    let cfg = state
        .config
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default();

    tauri::async_runtime::spawn(async move {
        run_session(app, state, cfg, stop_flag, cancel_flag).await;
    });
}

async fn run_session(
    app: AppHandle,
    state: AppState,
    cfg: AppConfig,
    stop_flag: Arc<Notify>,
    cancel_flag: Arc<Notify>,
) {
    let started = Instant::now();
    let last_saved = state
        .last_text
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default();

    emit_pill(
        &app,
        &state.pill_expanded,
        "connecting",
        "",
        0.0,
        0,
        "Connecting...",
        &last_saved,
    );

    let api_key = match config::get_api_key() {
        Ok(k) => k,
        Err(err) => {
            finish_with_error(&app, &state, &err, &last_saved);
            return;
        }
    };

    // Start microphone immediately so first spoken words buffer during WebSocket connect.
    let audio_buf = SharedAudioBuffer::new();
    let mic = match MicStream::start(audio_buf.clone()) {
        Ok(m) => m,
        Err(err) => {
            finish_with_error(&app, &state, &err, &last_saved);
            return;
        }
    };

    let session = match GeminiSession::connect(&cfg, &api_key).await {
        Ok(s) => s,
        Err(err) => {
            mic.stop();
            finish_with_error(&app, &state, &err, &last_saved);
            return;
        }
    };

    let (mut writer, mut reader) = session.split();
    let tbuf = Arc::new(Mutex::new(TranscriptBuffer::new(&cfg.mode)));
    let latest_rms = Arc::new(Mutex::new(0.0_f32));
    let turn_done = Arc::new(Notify::new());
    let stop_sent = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let mut cancelled = false;

    let r_tbuf = tbuf.clone();
    let r_rms = latest_rms.clone();
    let r_app = app.clone();
    let r_exp = state.pill_expanded.clone();
    let r_done = turn_done.clone();
    let r_stop_sent = stop_sent.clone();
    let r_last = last_saved.clone();
    let reader_task = tauri::async_runtime::spawn(async move {
        while let Ok(Some(events)) = reader.next_events().await {
            let mut should_emit = false;
            let mut saw_turn_complete = false;
            if let Ok(mut b) = r_tbuf.lock() {
                for ev in events {
                    match ev {
                        ServerEvent::Interim(txt) => {
                            b.apply_interim(&txt);
                            should_emit = true;
                        }
                        ServerEvent::Final(txt) => {
                            b.apply_final(&txt);
                            should_emit = true;
                        }
                        ServerEvent::TurnComplete => {
                            saw_turn_complete = true;
                        }
                    }
                }
            }
            if should_emit {
                let txt = r_tbuf.lock().map(|b| b.display_text()).unwrap_or_default();
                let rms = r_rms.lock().map(|v| *v).unwrap_or(0.0);
                let stage = if r_stop_sent.load(std::sync::atomic::Ordering::Relaxed) {
                    "finalizing"
                } else {
                    "recording"
                };
                emit_pill(
                    &r_app,
                    &r_exp,
                    stage,
                    &txt,
                    rms,
                    started.elapsed().as_secs(),
                    "",
                    &r_last,
                );
            }
            if saw_turn_complete && r_stop_sent.load(std::sync::atomic::Ordering::Relaxed) {
                r_done.notify_one();
                break;
            }
        }
        if r_stop_sent.load(std::sync::atomic::Ordering::Relaxed) {
            r_done.notify_one();
        }
    });

    emit_pill(
        &app,
        &state.pill_expanded,
        "recording",
        "",
        0.0,
        0,
        "Listening...",
        &last_saved,
    );

    let max_session = Duration::from_secs(540);
    loop {
        if started.elapsed() >= max_session {
            break;
        }
        let chunks = audio_buf.drain();
        for chunk in chunks {
            if let Ok(mut v) = latest_rms.lock() {
                *v = chunk.rms;
            }
            if writer.send_pcm(&chunk.pcm).await.is_err() {
                break;
            }
            let txt = tbuf.lock().map(|b| b.display_text()).unwrap_or_default();
            emit_pill(
                &app,
                &state.pill_expanded,
                "recording",
                &txt,
                chunk.rms,
                started.elapsed().as_secs(),
                "",
                &last_saved,
            );
        }

        tokio::select! {
            _ = stop_flag.notified() => {
                break;
            }
            _ = cancel_flag.notified() => {
                cancelled = true;
                break;
            }
            _ = audio_buf.notified() => {}
            _ = tokio::time::sleep(Duration::from_millis(80)) => {
                let txt = tbuf.lock().map(|b| b.display_text()).unwrap_or_default();
                let rms = latest_rms.lock().map(|v| *v).unwrap_or(0.0);
                emit_pill(&app, &state.pill_expanded, "recording", &txt, rms, started.elapsed().as_secs(), "", &last_saved);
            }
        }
    }

    mic.stop();

    if cancelled {
        reader_task.abort();
        clear_active(&state);
        emit_pill(&app, &state.pill_expanded, "cancelled", "", 0.0, 0, "Cancelled", &last_saved);
        tokio::time::sleep(Duration::from_millis(700)).await;
        emit_pill(&app, &state.pill_expanded, "idle", "", 0.0, 0, "", &last_saved);
        return;
    }

    // Flush remaining buffered microphone chunks before ending audio stream.
    for chunk in audio_buf.drain() {
        let _ = writer.send_pcm(&chunk.pcm).await;
    }

    stop_sent.store(true, Ordering::Relaxed);
    let current = tbuf.lock().map(|b| b.display_text()).unwrap_or_default();
    emit_pill(
        &app,
        &state.pill_expanded,
        "finalizing",
        &current,
        0.0,
        started.elapsed().as_secs(),
        "Cleaning...",
        &last_saved,
    );

    let _ = writer.finish_audio().await;
    let wait_timeout = Duration::from_millis(cfg.finalize_timeout_ms);
    tokio::select! {
        _ = tokio::time::timeout(wait_timeout, turn_done.notified()) => {}
        _ = cancel_flag.notified() => {
            reader_task.abort();
            clear_active(&state);
            emit_pill(&app, &state.pill_expanded, "cancelled", "", 0.0, 0, "Cancelled", &last_saved);
            tokio::time::sleep(Duration::from_millis(700)).await;
            emit_pill(&app, &state.pill_expanded, "idle", "", 0.0, 0, "", &last_saved);
            return;
        }
    }

    reader_task.abort();
    clear_active(&state);

    let final_text = tbuf.lock().map(|b| b.best_text()).unwrap_or_default();
    if final_text.trim().is_empty() {
        emit_pill(&app, &state.pill_expanded, "done", "", 0.0, 0, "No speech", &last_saved);
        tokio::time::sleep(Duration::from_millis(1200)).await;
        emit_pill(&app, &state.pill_expanded, "idle", "", 0.0, 0, "", &last_saved);
        return;
    }

    let paste_res = if cfg.auto_paste {
        paste::paste_text(&final_text, &cfg.paste_shortcut, cfg.paste_restore_delay_ms)
    } else {
        paste::copy_only(&final_text)
    };

    match paste_res {
        Ok(()) => {
            push_history(&state, &final_text, &cfg.mode, cfg.auto_paste);
            let msg = if cfg.auto_paste { "Pasted" } else { "Copied" };
            emit_pill(&app, &state.pill_expanded, "done", &final_text, 0.0, 0, msg, &final_text);
            tokio::time::sleep(Duration::from_millis(1400)).await;
            emit_pill(&app, &state.pill_expanded, "idle", "", 0.0, 0, "", &final_text);
        }
        Err(err) => {
            push_history(&state, &final_text, &cfg.mode, false);
            emit_pill(&app, &state.pill_expanded, "error", &final_text, 0.0, 0, &err, &final_text);
        }
    }
}

fn clear_active(state: &AppState) {
    if let Ok(mut g) = state.active.lock() {
        *g = None;
    }
}

fn finish_with_error(app: &AppHandle, state: &AppState, err: &str, last_saved: &str) {
    clear_active(state);
    emit_pill(app, &state.pill_expanded, "error", "", 0.0, 0, err, last_saved);
}

#[tauri::command]
fn toggle_recording(app: AppHandle, state: State<'_, AppState>) {
    start_or_stop_recording(app, state.inner().clone());
}

#[tauri::command]
fn cancel_recording(state: State<'_, AppState>) {
    if let Ok(g) = state.active.lock() {
        if let Some(s) = g.as_ref() {
            s.cancel_flag.notify_one();
        }
    }
}

#[tauri::command]
fn dismiss_pill(app: AppHandle, state: State<'_, AppState>) {
    let last_saved = state
        .last_text
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default();
    emit_pill(&app, &state.pill_expanded, "idle", "", 0.0, 0, "", &last_saved);
}

#[tauri::command]
fn copy_text(text: String) -> Result<(), String> {
    paste::copy_only(&text)
}

#[tauri::command]
fn open_settings(app: AppHandle) {
    if let Some(win) = app.get_webview_window("settings") {
        let _ = win.show();
        let _ = win.set_focus();
    }
}

#[tauri::command]
fn get_settings(state: State<'_, AppState>) -> SettingsView {
    let cfg = state.config.lock().map(|g| g.clone()).unwrap_or_default();
    let history = state.history.lock().map(|g| g.clone()).unwrap_or_default();
    SettingsView {
        config: cfg,
        has_api_key: config::has_api_key(),
        history,
    }
}

#[tauri::command]
fn save_settings(
    app: AppHandle,
    state: State<'_, AppState>,
    mut new_config: AppConfig,
    api_key: Option<String>,
) -> Result<SettingsView, String> {
    new_config.sanitize();
    config::save_config(&new_config)?;

    if let Some(key) = api_key {
        let trimmed = key.trim();
        if !trimmed.is_empty() {
            config::set_api_key(trimmed)?;
        }
    }

    let prev_hotkey = state
        .current_hotkey
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default();
    if new_config.hotkey != prev_hotkey {
        let gs = app.global_shortcut();
        if !prev_hotkey.is_empty() {
            let _ = gs.unregister(prev_hotkey.as_str());
        }
        gs.register(new_config.hotkey.as_str())
            .map_err(|e| format!("Invalid or busy hotkey '{}': {e}", new_config.hotkey))?;
        if let Ok(mut hk) = state.current_hotkey.lock() {
            *hk = new_config.hotkey.clone();
        }
    }

    if let Ok(mut g) = state.config.lock() {
        *g = new_config.clone();
    }

    let history = state.history.lock().map(|g| g.clone()).unwrap_or_default();
    Ok(SettingsView {
        config: new_config,
        has_api_key: config::has_api_key(),
        history,
    })
}

pub fn run() {
    let _ = rustls::crypto::ring::default_provider().install_default();

    let cfg = config::load_config();
    let initial_hotkey = cfg.hotkey.clone();
    let app_state = AppState {
        config: Arc::new(Mutex::new(cfg)),
        active: Arc::new(Mutex::new(None)),
        history: Arc::new(Mutex::new(Vec::new())),
        last_text: Arc::new(Mutex::new(String::new())),
        current_hotkey: Arc::new(Mutex::new(initial_hotkey.clone())),
        pill_expanded: Arc::new(AtomicBool::new(false)),
    };

    let hk_state = app_state.clone();
    tauri::Builder::default()
        .manage(app_state)
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(move |app, _shortcut, event| {
                    if event.state == ShortcutState::Pressed {
                        start_or_stop_recording(app.clone(), hk_state.clone());
                    }
                })
                .build(),
        )
        .setup(move |app| {
            if let Some(pill) = app.get_webview_window("pill") {
                position_pill(&pill, PILL_IDLE_W, PILL_IDLE_H);
                apply_no_activate(&pill);
                let _ = pill.show();
            }

            if let Some(settings) = app.get_webview_window("settings") {
                let s_win = settings.clone();
                settings.on_window_event(move |event| {
                    if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        let _ = s_win.hide();
                    }
                });
            }

            let toggle_item =
                MenuItem::with_id(app, "toggle", "Start / Stop Recording", true, None::<&str>)?;
            let settings_item = MenuItem::with_id(app, "settings", "Settings", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit AuraKey", true, None::<&str>)?;
            let menu = MenuBuilder::new(app)
                .items(&[&toggle_item, &settings_item, &quit_item])
                .build()?;

            let tray_icon = app.default_window_icon().cloned();
            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .show_menu_on_left_click(false)
                .tooltip("AuraKey — Voice Typing")
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "toggle" => {
                        let st = app.state::<AppState>().inner().clone();
                        start_or_stop_recording(app.clone(), st);
                    }
                    "settings" => {
                        if let Some(win) = app.get_webview_window("settings") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                });
            if let Some(icon) = tray_icon {
                tray_builder = tray_builder.icon(icon);
            }
            let _tray = tray_builder.build(app)?;

            // Register configured global hotkey (non-fatal if another app owns it).
            if let Err(err) = app.global_shortcut().register(initial_hotkey.as_str()) {
                eprintln!("Could not register hotkey '{initial_hotkey}': {err}");
            }

            // Open Settings automatically on first launch when API key is missing.
            if !config::has_api_key() {
                if let Some(win) = app.get_webview_window("settings") {
                    let _ = win.show();
                    let _ = win.set_focus();
                }
            }

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            toggle_recording,
            cancel_recording,
            dismiss_pill,
            copy_text,
            open_settings,
            get_settings,
            save_settings
        ])
        .run(tauri::generate_context!())
        .expect("error while running AuraKey");
}
