//! JARVIS 桌面外殼（決定紀錄 025）：系統列、開機自啟，並管理背景的 Python 主程式。
//!
//! Python 以 `uv run python -m jarvis --background` 啟動，標準輸出每行一筆 JSON 事件
//! （ready／notice／warning／error／stopped），外殼存最近幾筆並轉給視窗顯示；
//! 要結束時寫入 `quit` 並關閉標準輸入，等它自己收尾。

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, RunEvent, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};

/// 視窗最多保留幾筆事件
const HISTORY_LIMIT: usize = 50;
/// 送出 quit 後等 Python 自己結束的時間，超過就強制結束
const QUIT_TIMEOUT: Duration = Duration::from_secs(10);
/// 開機自啟時帶的參數：只放系統列、不開視窗
const HIDDEN_ARG: &str = "--hidden";

#[derive(Default)]
struct Backend {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    history: VecDeque<Value>,
    /// 每次啟動加一，讓舊程序的讀取執行緒不會把結束事件算到新程序頭上
    generation: u64,
}

type BackendState = Mutex<Backend>;

/// jarvis repo 的位置：預設是編譯時這個專案的上兩層，可用 JARVIS_REPO_DIR 覆寫
fn repo_dir() -> PathBuf {
    if let Some(dir) = std::env::var_os("JARVIS_REPO_DIR") {
        return PathBuf::from(dir);
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
}

/// 外殼自己產生的事件時間（Unix 秒）；Python 事件用它自己的 ts
fn now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn record(app: &AppHandle, event: Value) {
    let state = app.state::<BackendState>();
    let mut backend = state.lock().unwrap();
    backend.history.push_back(event.clone());
    while backend.history.len() > HISTORY_LIMIT {
        backend.history.pop_front();
    }
    drop(backend);
    // 視窗沒開時送不出去沒關係，下次開視窗會從 history 補
    let _ = app.emit("jarvis-event", event);
}

fn shell_event(kind: &str, text: String) -> Value {
    json!({ "type": kind, "text": text, "source": "shell", "at": now() })
}

fn start_backend(app: &AppHandle) {
    let state = app.state::<BackendState>();
    let mut backend = state.lock().unwrap();
    if backend.child.is_some() {
        return;
    }
    let mut command = Command::new("uv");
    command
        .args(["run", "python", "-m", "jarvis", "--background"])
        .current_dir(repo_dir())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // 不跳出主控台視窗
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(err) => {
            drop(backend);
            record(
                app,
                shell_event(
                    "error",
                    format!("無法啟動 JARVIS（uv run python -m jarvis）：{err}"),
                ),
            );
            return;
        }
    };
    backend.generation += 1;
    let generation = backend.generation;
    let stdout = child.stdout.take().expect("stdout 已設為 piped");
    let stderr = child.stderr.take().expect("stderr 已設為 piped");
    backend.stdin = child.stdin.take();
    backend.child = Some(child);
    drop(backend);

    let out_app = app.clone();
    thread::spawn(move || {
        for line in BufReader::new(stdout).lines() {
            let Ok(line) = line else { break };
            if line.trim().is_empty() {
                continue;
            }
            let event = serde_json::from_str::<Value>(&line)
                .unwrap_or_else(|_| shell_event("output", line));
            record(&out_app, event);
        }
        on_backend_exit(&out_app, generation);
    });

    // uv 的安裝訊息、Python 的例外都在標準錯誤；只記最後幾行供視窗顯示
    let err_app = app.clone();
    thread::spawn(move || {
        for line in BufReader::new(stderr).lines() {
            let Ok(line) = line else { break };
            if !line.trim().is_empty() {
                record(&err_app, shell_event("stderr", line));
            }
        }
    });
}

fn on_backend_exit(app: &AppHandle, generation: u64) {
    let state = app.state::<BackendState>();
    let mut backend = state.lock().unwrap();
    if backend.generation != generation {
        return;
    }
    let status = backend.child.take().map(|mut child| child.wait());
    backend.stdin = None;
    drop(backend);
    let text = match status {
        Some(Ok(status)) => format!("JARVIS 背景程式已結束（{status}）"),
        Some(Err(err)) => format!("JARVIS 背景程式已結束，讀不到結束碼：{err}"),
        // stop_backend 已經處理過
        None => return,
    };
    record(app, shell_event("exited", text));
}

/// 請 Python 收尾後結束；超過 QUIT_TIMEOUT 才強制結束
fn stop_backend(app: &AppHandle) {
    let state = app.state::<BackendState>();
    let mut backend = state.lock().unwrap();
    let Some(mut child) = backend.child.take() else {
        return;
    };
    if let Some(mut stdin) = backend.stdin.take() {
        let _ = stdin.write_all(b"quit\n");
        // stdin 在這裡關閉，Python 讀到 EOF 也會結束
    }
    drop(backend);
    let deadline = Instant::now() + QUIT_TIMEOUT;
    let text = loop {
        match child.try_wait() {
            Ok(Some(status)) => break format!("JARVIS 背景程式已結束（{status}）"),
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(100)),
            Ok(None) => {
                let _ = child.kill();
                let _ = child.wait();
                break "JARVIS 背景程式沒有回應，已強制結束".to_string();
            }
            Err(err) => break format!("查不到 JARVIS 背景程式狀態：{err}"),
        }
    };
    record(app, shell_event("exited", text));
}

#[tauri::command]
fn recent_events(state: tauri::State<'_, BackendState>) -> Vec<Value> {
    state.lock().unwrap().history.iter().cloned().collect()
}

#[tauri::command]
fn restart_backend(app: AppHandle) {
    stop_backend(&app);
    start_backend(&app);
}

fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let autostart_on = app.autolaunch().is_enabled().unwrap_or(false);
    let show = MenuItem::with_id(app, "show", "開啟 JARVIS", true, None::<&str>)?;
    let autostart = CheckMenuItem::with_id(
        app,
        "autostart",
        "開機自動啟動",
        true,
        autostart_on,
        None::<&str>,
    )?;
    let quit = MenuItem::with_id(app, "quit", "結束", true, None::<&str>)?;
    let separator = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(app, &[&show, &autostart, &separator, &quit])?;

    let icon = app
        .default_window_icon()
        .cloned()
        .expect("tauri.conf.json 要設定圖示");
    let autostart_item = autostart.clone();
    TrayIconBuilder::with_id("main")
        .icon(icon)
        .tooltip("J.A.R.V.I.S.")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(move |app, event| match event.id().as_ref() {
            "show" => show_main_window(app),
            "autostart" => {
                let manager = app.autolaunch();
                let want = !manager.is_enabled().unwrap_or(false);
                let result = if want {
                    manager.enable()
                } else {
                    manager.disable()
                };
                if let Err(err) = result {
                    record(
                        app,
                        shell_event("error", format!("無法變更開機自動啟動：{err}")),
                    );
                }
                // 以實際狀態為準，失敗時勾選不會跟著變
                let actual = manager.is_enabled().unwrap_or(false);
                let _ = autostart_item.set_checked(actual);
            }
            "quit" => {
                stop_backend(app);
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main_window(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        // 必須第一個註冊：第二次開啟時把原本的視窗叫出來，不會多跑一份 Python
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main_window(app);
        }))
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            Some(vec![HIDDEN_ARG]),
        ))
        .manage(BackendState::default())
        .invoke_handler(tauri::generate_handler![recent_events, restart_backend])
        .setup(|app| {
            build_tray(app.handle())?;
            if !std::env::args().any(|arg| arg == HIDDEN_ARG) {
                show_main_window(app.handle());
            }
            start_backend(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            // 關閉視窗只是縮到系統列；要真的結束從系統列選「結束」
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("JARVIS 桌面外殼啟動失敗");

    app.run(|app, event| {
        // 不論從哪裡結束（例如登出 Windows），都先請 Python 收尾
        if let RunEvent::Exit = event {
            stop_backend(app);
        }
    });
}
