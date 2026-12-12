#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod child_process;
mod credentials;
mod host_bridge_trait;
mod prepress;
mod range_downloader;
mod source_preview;
mod tunnel_daemon;
mod window_snap;
mod workflow;

use std::{
    fmt, fs, io::Read, path::PathBuf, sync::{Arc, Mutex as WindowMutex}, time::Duration,
};

use credentials::AdminLock;
use host_bridge_trait::{BridgeError, HostBridge, PowerclipResult};
use serde::{Deserialize, Serialize};
use tauri::{
    ipc::Response, path::BaseDirectory, LogicalSize, Manager, PhysicalPosition, State, WebviewWindow,
    WindowEvent,
};
use tokio::sync::{watch, Mutex};
use window_snap::{Dock, SnapStatus};
use workflow::{ArtworkResult, ArtworkTask, Candidate, Connection, Engine, Frame, Mode, Overrides, Status, Workflow};
use source_preview::{PreviewCache, SourcePreview};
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
            -32001 if error.data.as_ref().and_then(|d| d.get("kind")).and_then(|v| v.as_str())
                .is_some_and(|v| matches!(v, "document-mismatch" | "selection-changed")) =>
                "文档、页面或选中对象已变化。请切回原稿再试。",
            -32602 if error.data.as_ref().and_then(|d| d.get("kind")).and_then(|v| v.as_str()) == Some("invalid-bitmap") =>
                "图片格式、尺寸或透明边缘不符合要求，请检查原图。",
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
    preview: Mutex<PreviewCache>,
    cancel: watch::Sender<()>,
    workflow: Mutex<Workflow>,
    host: Arc<dyn HostBridge>,
    admin: Mutex<AdminLock>,
    dock: Dock,
    layout: WindowMutex<WindowLayout>,
    status: watch::Sender<Status>,
}

#[derive(Deserialize, Serialize)]
struct FreeWindowBounds {
    x: i32,
    y: i32,
    width: f64,
    height: f64,
}

struct WindowLayout {
    path: PathBuf,
    free: Option<FreeWindowBounds>,
    expanded_size: Option<LogicalSize<f64>>,
}

impl WindowLayout {
    fn load(path: PathBuf) -> Self {
        let free = fs::File::open(&path).ok()
            .and_then(|file| serde_json::from_reader(file.take(4096)).ok());
        Self { path, free, expanded_size: None }
    }

    fn remember(&mut self, window: &WebviewWindow) -> tauri::Result<()> {
        if self.expanded_size.is_none() && !window.is_maximized()? && !window.is_minimized()? {
            let position = window.outer_position()?;
            let size = window.inner_size()?.to_logical::<f64>(window.scale_factor()?);
            self.free = Some(FreeWindowBounds {
                x: position.x, y: position.y, width: size.width, height: size.height,
            });
        }
        Ok(())
    }

    fn restore(&self, window: &WebviewWindow) -> tauri::Result<()> {
        let Some(bounds) = &self.free else { return Ok(()) };
        for monitor in window.available_monitors()? {
            let position = monitor.position();
            let size = monitor.size();
            let x = i64::from(bounds.x) - i64::from(position.x);
            let y = i64::from(bounds.y) - i64::from(position.y);
            let scale = monitor.scale_factor();
            let width = bounds.width.clamp(360.0, (f64::from(size.width) / scale).max(360.0));
            let visible = (x + (width * scale) as i64).min(i64::from(size.width)) - x.max(0);
            if visible >= (120.0 * scale) as i64 && y >= 0 && y + (40.0 * scale) as i64 <= i64::from(size.height) {
                window.set_position(PhysicalPosition::new(bounds.x, bounds.y))?;
                let height = bounds.height.clamp(560.0, (f64::from(size.height) / scale).max(560.0));
                window.set_size(LogicalSize::new(width, height))?;
                break;
            }
        }
        Ok(())
    }

    fn save(&self) -> std::io::Result<()> {
        let (Some(bounds), Some(parent)) = (&self.free, self.path.parent()) else { return Ok(()) };
        fs::create_dir_all(parent)?;
        let mut temp = tempfile::NamedTempFile::new_in(parent)?;
        serde_json::to_writer(temp.as_file_mut(), bounds)?;
        temp.persist(&self.path)?;
        Ok(())
    }
}

#[derive(Serialize)]
struct AppStatus {
    #[serde(flatten)]
    status: Status,
    snap: SnapStatus,
    #[serde(rename = "cdrVersion")]
    cdr_version: Option<String>,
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
    AppStatus { status, snap: state.dock.status(), cdr_version: state.dock.cdr_version() }
}

#[tauri::command]
fn set_snap(
    state: State<'_, AppState>, window: WebviewWindow, enabled: bool, restore_position: Option<bool>,
) -> AppResult<SnapStatus> {
    let layout = &mut *state.layout.lock().map_err(|_| AppError::new("无法读取伴侣窗口位置。"))?;
    let was_pinned = matches!(state.dock.status(), SnapStatus::Attached | SnapStatus::Waiting);
    if enabled && !was_pinned {
        let _ = layout.remember(&window);
    }
    let status = state.dock.set_enabled(enabled)?;
    if !enabled && was_pinned && restore_position.unwrap_or(false) && layout.expanded_size.is_none() {
        let _ = layout.restore(&window);
    }
    Ok(status)
}

#[tauri::command]
fn set_topmost(window: WebviewWindow, enabled: bool) -> AppResult<()> {
    window.set_always_on_top(enabled).map_err(|_| AppError::new("无法更新窗口置顶。"))
}

#[tauri::command]
fn set_collapsed(state: State<'_, AppState>, window: WebviewWindow, collapsed: bool) -> AppResult<()> {
    let failed = |_| AppError::new("无法调整伴侣窗口。");
    let mut layout = state.layout.lock().map_err(|_| AppError::new("无法读取伴侣窗口尺寸。"))?;
    let minimum = LogicalSize::new(360.0, 560.0);
    if collapsed && layout.expanded_size.is_none() {
        if matches!(state.dock.status(), SnapStatus::Disabled | SnapStatus::Unavailable) {
            let _ = layout.remember(&window);
        }
        let scale = window.scale_factor().map_err(failed)?;
        let size = window.inner_size().map_err(failed)?.to_logical::<f64>(scale);
        let capsule = LogicalSize::new(36.0, 120.0);
        window.set_min_size(Some(capsule)).map_err(failed)?;
        if let Err(error) = window.set_size(capsule).and_then(|_| window.set_resizable(false)) {
            let _ = window.set_min_size(Some(minimum));
            let _ = window.set_size(size);
            return Err(failed(error));
        }
        layout.expanded_size = Some(size);
    } else if !collapsed {
        if let Some(size) = layout.expanded_size {
            window.set_resizable(true).map_err(failed)?;
            window.set_min_size(Some(minimum)).map_err(failed)?;
            window.set_size(size).map_err(failed)?;
            layout.expanded_size = None;
        }
    }
    Ok(())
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
    state.cancel.send_replace(());
    let mut workflow = state.workflow.lock().await;
    if state.host.write_pending() {
        return Err(AppError::new("CorelDRAW 仍在写入，请等待完成后再退出账号。"));
    }
    workflow.sign_out();
    state.preview.lock().await.clear();
    state.status.send_replace(workflow.snapshot());
    Ok(())
}

#[tauri::command]
async fn inspect_frame(state: State<'_, AppState>) -> AppResult<Frame> {
    let mut workflow = state.workflow.lock().await;
    workflow.inspect(state.host.as_ref()).await
}

#[tauri::command]
fn cancel_generation(state: State<'_, AppState>) {
    state.cancel.send_replace(());
}

// The cancellation channel is independent of the workflow mutex. Never race a CDR write.
async fn cancellable<T>(mut signal: watch::Receiver<()>, job: impl std::future::Future<Output = AppResult<T>>) -> AppResult<T> {
    use std::{future::{poll_fn, Future}, pin::pin, task::Poll};
    let mut cancelled = pin!(signal.changed());
    let mut job = pin!(job);
    poll_fn(|cx| {
        if cancelled.as_mut().poll(cx).is_ready() {
            return Poll::Ready(Err(AppError::new("已停止等待。云端可能已受理，请核对后再生成。")));
        }
        job.as_mut().poll(cx)
    }).await
}

#[tauri::command]
async fn generate_candidates(
    state: State<'_, AppState>, mode: Mode, engine: Engine, prompt: String, count: usize,
) -> AppResult<Vec<Candidate>> {
    let signal = state.cancel.subscribe();
    let mut workflow = state.workflow.lock().await;
    let result = cancellable(signal, workflow.generate(state.host.as_ref(), mode, engine, prompt, count)).await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn get_candidate_image(state: State<'_, AppState>, id: String) -> AppResult<Response> {
    let workflow = state.workflow.lock().await;
    Ok(Response::new(workflow.candidate_image(&id).await?))
}

#[tauri::command]
async fn place_candidate(state: State<'_, AppState>, id: String) -> AppResult<PowerclipResult> {
    let mut workflow = state.workflow.lock().await;
    let result = workflow.place(state.host.as_ref(), &id).await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn inspect_artwork_source(state: State<'_, AppState>) -> AppResult<SourcePreview> {
    let _workflow = state.workflow.lock().await;
    state.preview.lock().await.inspect(state.host.as_ref()).await
}

#[tauri::command]
async fn generate_artwork(state: State<'_, AppState>, task: ArtworkTask) -> AppResult<ArtworkResult> {
    let signal = state.cancel.subscribe();
    let mut workflow = state.workflow.lock().await;
    let expected = state.preview.lock().await.selected();
    let result = cancellable(signal, workflow.generate_artwork(state.host.clone(), task, expected)).await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn get_artwork_image(state: State<'_, AppState>, id: String, reference: bool) -> AppResult<Response> {
    let workflow = state.workflow.lock().await;
    Ok(Response::new(workflow.artwork_image(&id, reference).await?))
}

#[tauri::command]
async fn apply_artwork(state: State<'_, AppState>, id: String) -> AppResult<serde_json::Value> {
    let mut workflow = state.workflow.lock().await;
    state.preview.lock().await.clear();
    let result = workflow.apply_artwork(state.host.as_ref(), &id).await;
    state.status.send_replace(workflow.snapshot());
    result
}

#[tauri::command]
async fn discard_image(state: State<'_, AppState>) -> AppResult<()> {
    let mut workflow = state.workflow.lock().await;
    if state.host.write_pending() {
        return Err(AppError::new("CorelDRAW 仍在写入，请等待完成后再清空。"));
    }
    state.preview.lock().await.clear();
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

#[cfg(windows)]
fn instance_signal() -> Option<std::os::windows::io::OwnedHandle> {
    use std::os::windows::io::FromRawHandle;
    use windows_sys::Win32::{
        Foundation::{GetLastError, ERROR_ALREADY_EXISTS},
        System::Threading::{CreateEventW, SetEvent},
    };
    // An auto-reset event also queues a second launch during WebView startup.
    let name = windows_sys::core::w!("Local\\CDRPrepress.Desktop.Show.4D46A81D");
    unsafe {
        let handle = CreateEventW(std::ptr::null(), 0, 0, name);
        assert!(!handle.is_null(), "failed to create desktop instance event");
        let existing = GetLastError() == ERROR_ALREADY_EXISTS;
        let owner = std::os::windows::io::OwnedHandle::from_raw_handle(handle);
        if existing {
            SetEvent(handle);
            return None;
        }
        Some(owner)
    }
}

fn main() {
    #[cfg(windows)]
    let Some(signal) = instance_signal() else { return };
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .expect("failed to create the companion runtime");
    tauri::async_runtime::set(runtime.handle().clone());

    tauri::Builder::default()
        .setup(move |app| {
            let window = app.get_webview_window("main").ok_or_else(|| AppError::new("伴侣窗口缺失。"))?;
            #[cfg(windows)]
            {
                use std::os::windows::io::AsRawHandle;
                use windows_sys::Win32::System::Threading::{WaitForSingleObject, INFINITE};
                let existing = window.clone();
                std::thread::spawn(move || {
                    while unsafe { WaitForSingleObject(signal.as_raw_handle(), INFINITE) } == 0 {
                        let _ = existing.unminimize();
                        let _ = existing.show();
                        let _ = existing.set_focus();
                    }
                });
            }
            let data = app.path().app_local_data_dir()?;
            let default_icc = app.path().resolve("resources/JapanColor2011Coated.icc", BaseDirectory::Resource)?;
            let executable = std::env::current_exe()?;
            let binaries = executable.parent().ok_or_else(|| AppError::new("应用安装目录不可用。"))?;
            #[cfg(windows)]
            let host = Arc::new(host_bridge_trait::WindowsHost::new(binaries.join("windows-cdr-bridge.exe")));
            #[cfg(not(windows))]
            let host = Arc::new(host_bridge_trait::UnavailableHost);

            let workflow = Workflow::new(data.clone(), binaries.join("xray.exe"), default_icc)?;
            let (status, _) = watch::channel(workflow.snapshot());
            let layout = WindowLayout::load(data.join("window-layout.json"));
            let _ = layout.restore(&window);
            app.manage(AppState {
                preview: Mutex::new(PreviewCache::default()),
                cancel: watch::channel(()).0,
                workflow: Mutex::new(workflow),
                admin: Mutex::new(AdminLock::new(binaries.join("admin.argon2id"))),
                host,
                dock: Dock::new(&window)?,
                layout: WindowMutex::new(layout),
                status,
            });
            let closing_window = window.clone();
            window.on_window_event(move |event| {
                let WindowEvent::CloseRequested { api, .. } = event else { return };
                let state = closing_window.state::<AppState>();
                if state.host.write_pending() {
                    api.prevent_close();
                    return;
                }
                state.cancel.send_replace(());
                if let Ok(mut layout) = state.layout.lock() {
                    if matches!(state.dock.status(), SnapStatus::Disabled | SnapStatus::Unavailable) {
                        let _ = layout.remember(&closing_window);
                    }
                    let _ = layout.save();
                };
            });

            let app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                loop {
                    tokio::time::sleep(Duration::from_secs(20)).await;
                    let state = app_handle.state::<AppState>();
                    if let Ok(mut workflow) = state.workflow.try_lock() {
                        if state.host.write_pending() { continue; }
                        workflow.maintain_tunnel().await;
                        state.status.send_replace(workflow.snapshot());
                    };
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_status, set_snap, set_topmost, set_collapsed, connect_staff, disconnect_staff,
            inspect_frame, generate_candidates, cancel_generation, get_candidate_image, place_candidate, discard_image,
            inspect_artwork_source, generate_artwork, get_artwork_image, apply_artwork,
            unlock_admin, save_admin, lock_admin,
        ])
        .run(tauri::generate_context!())
        .expect("failed to launch desktop companion");
}
