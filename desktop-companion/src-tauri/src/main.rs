#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod child_process;
mod credentials;
mod host_bridge_trait;
mod prepress;
mod range_downloader;
mod tunnel_daemon;
mod window_snap;
mod workflow;

use std::{fmt, time::Duration};

use credentials::AdminLock;
use host_bridge_trait::{BridgeError, HostBridge, PowerclipResult};
use serde::Serialize;
use tauri::{path::BaseDirectory, LogicalSize, Manager, State, WebviewWindow};
use tokio::sync::{watch, Mutex};
use window_snap::{Dock, SnapStatus};
use workflow::{Connection, Engine, Frame, Mode, Overrides, Status, Workflow};
use zeroize::Zeroizing;

pub type AppResult<T> = Result<T, AppError>;

#[derive(Debug, Serialize)]
pub struct AppError {
    code: Option<i32>,
    message: String,
}

impl AppError {
    fn new(message: &str) -> Self {
        Self { code: None, message: message.into() }
    }

    fn with_code(code: i32, message: &str) -> Self {
        Self { code: Some(code), message: message.into() }
    }

    fn staff_rejected() -> Self {
        Self::with_code(401, "网关拒绝店员口令，请核对签发状态。")
    }
}

impl fmt::Display for AppError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for AppError {}

impl From<BridgeError> for AppError {
    fn from(error: BridgeError) -> Self {
        let message = match error.code {
            -32001 => "请在 CorelDRAW 中选中图框。",
            -32002 => "请打开 CorelDRAW，确认宿主边车已随应用安装。",
            -32003 if error.message == "not-implemented-in-phase1" => "当前阶段暂不支持此操作。",
            -32003 => "当前选中对象不支持该操作。",
            -32004 => "本地 ICC 转换失败。",
            -32005 => "CorelDRAW 撤销事务失败。",
            -32006 => "CorelDRAW 宿主边车未返回可用响应。",
            _ => "CorelDRAW 宿主边车返回错误。",
        };
        Self::with_code(error.code, message)
    }
}

struct AppState {
    workflow: Mutex<Workflow>,
    host: Box<dyn HostBridge>,
    admin: Mutex<AdminLock>,
    dock: Dock,
    status: watch::Sender<Status>,
}

#[derive(Serialize)]
struct AppStatus {
    #[serde(flatten)]
    status: Status,
    snap: SnapStatus,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct AdminSettings {
    grant: String,
    default_bootstrap_url: String,
    overrides: Overrides,
}

#[tauri::command]
fn get_status(state: State<'_, AppState>) -> AppStatus {
    let status = *state.status.borrow();
    AppStatus { status, snap: state.dock.status() }
}

#[tauri::command]
fn set_snap(state: State<'_, AppState>, enabled: bool) -> AppResult<SnapStatus> {
    state.dock.set_enabled(enabled)
}

#[tauri::command]
fn set_topmost(window: WebviewWindow, enabled: bool) -> AppResult<()> {
    window.set_always_on_top(enabled).map_err(|_| AppError::new("无法更新窗口置顶。"))
}

#[tauri::command]
fn set_collapsed(window: WebviewWindow, collapsed: bool) -> AppResult<()> {
    let height = if collapsed { 56.0 } else { 660.0 };
    window.set_size(LogicalSize::new(368.0, height)).map_err(|_| AppError::new("无法调整伴侣窗口。"))
}

#[tauri::command]
async fn connect_staff(state: State<'_, AppState>, token: String) -> AppResult<()> {
    let token = Zeroizing::new(token);
    let mut workflow = state.workflow.lock().await;
    state.status.send_modify(|status| status.connection = Connection::Connecting);
    let result = workflow.connect(token).await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn disconnect_staff(state: State<'_, AppState>) -> AppResult<()> {
    let mut workflow = state.workflow.lock().await;
    workflow.sign_out();
    state.status.send_replace(workflow.snapshot());
    Ok(())
}

#[tauri::command]
async fn inspect_frame(state: State<'_, AppState>) -> AppResult<Frame> {
    let mut workflow = state.workflow.lock().await;
    workflow.inspect(state.host.as_ref()).await
}

#[tauri::command]
async fn generate_frame(
    state: State<'_, AppState>, mode: Mode, engine: Engine, prompt: String,
) -> AppResult<Frame> {
    let mut workflow = state.workflow.lock().await;
    let result = workflow.generate(state.host.as_ref(), mode, engine, prompt).await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn prepare_image(state: State<'_, AppState>) -> AppResult<()> {
    let mut workflow = state.workflow.lock().await;
    let result = workflow.prepare().await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn place_image(state: State<'_, AppState>) -> AppResult<PowerclipResult> {
    let mut workflow = state.workflow.lock().await;
    let result = workflow.place(state.host.as_ref()).await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn discard_image(state: State<'_, AppState>) -> AppResult<()> {
    let mut workflow = state.workflow.lock().await;
    workflow.discard();
    state.status.send_replace(workflow.snapshot());
    Ok(())
}

#[tauri::command]
async fn unlock_admin(state: State<'_, AppState>, password: String) -> AppResult<AdminSettings> {
    let password = Zeroizing::new(password);
    let mut admin = state.admin.lock().await;
    let workflow = state.workflow.lock().await;
    let grant = admin.unlock(password).await?;
    Ok(AdminSettings {
        grant,
        default_bootstrap_url: workflow.default_bootstrap(),
        overrides: workflow.read_settings(),
    })
}

#[tauri::command]
async fn save_admin(state: State<'_, AppState>, grant: String, overrides: Overrides) -> AppResult<()> {
    let mut admin = state.admin.lock().await;
    let mut workflow = state.workflow.lock().await;
    admin.require(&grant)?;
    workflow.update_settings(overrides).await?;
    admin.revoke(&grant);
    state.status.send_replace(workflow.snapshot());
    Ok(())
}

#[tauri::command]
async fn lock_admin(state: State<'_, AppState>, grant: String) -> AppResult<()> {
    state.admin.lock().await.revoke(&grant);
    Ok(())
}

fn main() {
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .expect("failed to create the companion runtime");
    tauri::async_runtime::set(runtime.handle().clone());

    tauri::Builder::default()
        .setup(|app| {
            let window = app.get_webview_window("main").ok_or_else(|| AppError::new("伴侣窗口缺失。"))?;
            let data = app.path().app_local_data_dir()?;
            let default_icc = app.path().resolve("resources/JapanColor2011Coated.icc", BaseDirectory::Resource)?;
            let executable = std::env::current_exe()?;
            let binaries = executable.parent().ok_or_else(|| AppError::new("应用安装目录不可用。"))?;
            #[cfg(windows)]
            let host = Box::new(host_bridge_trait::WindowsHost::new(binaries.join("windows-cdr-bridge.exe")));
            #[cfg(not(windows))]
            let host = Box::new(host_bridge_trait::UnavailableHost);

            let workflow = Workflow::new(data.clone(), binaries.join("xray.exe"), default_icc)?;
            let (status, _) = watch::channel(workflow.snapshot());
            app.manage(AppState {
                workflow: Mutex::new(workflow),
                admin: Mutex::new(AdminLock::new(binaries.join("admin.argon2id"))),
                host,
                dock: Dock::new(&window)?,
                status,
            });

            let app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                loop {
                    tokio::time::sleep(Duration::from_secs(20)).await;
                    let state = app_handle.state::<AppState>();
                    if let Ok(mut workflow) = state.workflow.try_lock() {
                        workflow.maintain_tunnel().await;
                        state.status.send_replace(workflow.snapshot());
                    };
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_status, set_snap, set_topmost, set_collapsed, connect_staff, disconnect_staff,
            inspect_frame, generate_frame, prepare_image, place_image, discard_image,
            unlock_admin, save_admin, lock_admin,
        ])
        .run(tauri::generate_context!())
        .expect("failed to launch desktop companion");
}
