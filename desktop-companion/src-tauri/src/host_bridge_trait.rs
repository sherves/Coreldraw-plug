//! Wire types follow host-bridges/protocol/ipc_schema.json 1.0.0.

use async_trait::async_trait;
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ObjectType {
    RectFrame,
    CurveContainer,
    Bitmap,
    Group,
    Mixed,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct InspectSelectionParams {
    #[serde(default)]
    pub export_reference_png: bool,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Selection {
    #[serde(rename = "centerX_mm")]
    pub center_x_mm: f64,
    #[serde(rename = "centerY_mm")]
    pub center_y_mm: f64,
    pub width_mm: f64,
    pub height_mm: f64,
    #[serde(rename = "objectType")]
    pub object_type: ObjectType,
    #[serde(rename = "closestAspectRatio")]
    pub closest_aspect_ratio: String,
    #[serde(rename = "referencePngPath")]
    pub reference_png_path: Option<String>,
    #[serde(default, rename = "shapeId")]
    pub shape_id: Option<String>,
    #[serde(default, rename = "documentId")]
    pub document_id: Option<String>,
    #[serde(default, rename = "pixelWidth")]
    pub pixel_width: Option<u32>,
    #[serde(default, rename = "pixelHeight")]
    pub pixel_height: Option<u32>,
    #[serde(default, rename = "bitmapAspectRatio")]
    pub bitmap_aspect_ratio: Option<String>,
    #[serde(default, rename = "bitmapDpi")]
    pub bitmap_dpi: Option<i32>,
    #[serde(rename = "pageIndex")]
    pub page_index: u32,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DocumentContext {
    pub document_id: String,
    pub page_index: u32,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ImportPowerclipParams {
    #[serde(flatten)]
    pub target: DocumentContext,
    pub image_path: String,
    pub target_frame_id: Option<String>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PowerclipResult {
    pub placed: bool,
    pub power_clip_id: String,
    pub undo_group_id: String,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct CutlinePoint {
    pub x_mm: f64,
    pub y_mm: f64,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct ImportCutlineParams {
    #[serde(flatten)]
    pub target: DocumentContext,
    #[serde(rename = "imagePath")]
    pub image_path: String,
    #[serde(rename = "cutlinePoints_mm")]
    pub cutline_points_mm: Vec<CutlinePoint>,
    pub bleed_mm: f64,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CutlineResult {
    pub group_id: String,
    pub cutline_node_count: u32,
    pub undo_group_id: String,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ReplaceBitmapParams {
    pub old_bitmap_id: String,
    pub new_image_path: String,
    #[serde(flatten)]
    pub target: DocumentContext,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ReplaceBitmapResult {
    pub replaced: bool,
    pub undo_group_id: String,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TraceBitmapParams {
    #[serde(flatten)]
    pub target: DocumentContext,
    pub source_shape_id: String,
    pub image_path: String,
    pub style: String,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TraceBitmapResult {
    pub group_id: String,
    pub curve_count: u32,
    pub undo_group_id: String,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ForegroundLayer {
    pub image_path: String,
    pub z_index: i32,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct PosterText {
    pub content: String,
    #[serde(rename = "centerX_mm")]
    pub center_x_mm: f64,
    #[serde(rename = "centerY_mm")]
    pub center_y_mm: f64,
    #[serde(rename = "fontHeight_mm")]
    pub font_height_mm: f64,
    #[serde(rename = "isDarkText")]
    pub is_dark_text: bool,
    #[serde(rename = "fillColorCMYK", skip_serializing_if = "Option::is_none")]
    pub fill_color_cmyk: Option<Value>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AssemblePosterParams {
    pub background_image_path: String,
    pub foreground_layers: Vec<ForegroundLayer>,
    pub texts: Vec<PosterText>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AssemblePosterResult {
    pub undo_group_id: String,
    pub layer_count: u32,
    pub text_count: u32,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct BridgeError {
    pub code: i32,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<serde_json::Map<String, Value>>,
}

impl BridgeError {
    pub fn not_implemented() -> Self {
        Self {
            code: -32003,
            message: "not-implemented-in-phase1".into(),
            data: Some(serde_json::Map::from_iter([(
                "kind".into(),
                Value::String("not-implemented-in-phase1".into()),
            )])),
        }
    }

    pub fn unavailable() -> Self {
        Self { code: -32002, message: "CorelDRAW 宿主边车不可用".into(), data: None }
    }

    pub fn transport_failed() -> Self {
        Self { code: -32006, message: "CorelDRAW 宿主边车未返回可用响应".into(), data: None }
    }
}

type BridgeResult<T> = Result<T, BridgeError>;

#[async_trait]
pub trait HostBridge: Send + Sync {
    fn write_pending(&self) -> bool { false }

    async fn inspect_document(&self) -> BridgeResult<DocumentContext> {
        Err(BridgeError::not_implemented())
    }
    async fn inspect_selection(&self, params: InspectSelectionParams) -> BridgeResult<Selection>;
    async fn import_and_powerclip(&self, params: ImportPowerclipParams) -> BridgeResult<PowerclipResult>;

    async fn import_transparent_with_cutline(&self, _: ImportCutlineParams) -> BridgeResult<CutlineResult> {
        Err(BridgeError::not_implemented())
    }

    async fn replace_bitmap_inplace(&self, _: ReplaceBitmapParams) -> BridgeResult<ReplaceBitmapResult> {
        Err(BridgeError::not_implemented())
    }

    async fn trace_clean_bitmap_to_vector(&self, _: TraceBitmapParams) -> BridgeResult<TraceBitmapResult> {
        Err(BridgeError::not_implemented())
    }

    async fn assemble_editable_poster(&self, _: AssemblePosterParams) -> BridgeResult<AssemblePosterResult> {
        Err(BridgeError::not_implemented())
    }
}

#[cfg(not(windows))]
pub struct UnavailableHost;

#[cfg(not(windows))]
#[async_trait]
impl HostBridge for UnavailableHost {
    async fn inspect_selection(&self, _: InspectSelectionParams) -> BridgeResult<Selection> {
        Err(BridgeError::unavailable())
    }

    async fn import_and_powerclip(&self, _: ImportPowerclipParams) -> BridgeResult<PowerclipResult> {
        Err(BridgeError::unavailable())
    }
}

#[cfg(windows)]
mod windows {
    use super::*;
    use crate::child_process::SidecarProcess;
    use serde::de::DeserializeOwned;
    use std::{
        path::{Path, PathBuf},
        sync::atomic::{AtomicU64, Ordering},
        time::Duration,
    };
    use tokio::{
        io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
        process::{ChildStdin, ChildStdout},
        sync::Mutex,
        time::timeout,
    };

    const MAX_LINE: u64 = 128 * 1024;
    const RPC_TIMEOUT: Duration = Duration::from_secs(45);

    #[derive(Serialize)]
    struct Request<'a, P> {
        jsonrpc: &'static str,
        id: &'a str,
        method: &'static str,
        params: P,
    }

    #[derive(Deserialize)]
    struct Response {
        jsonrpc: String,
        id: String,
        #[serde(default, deserialize_with = "present")]
        result: Option<Value>,
        #[serde(default, deserialize_with = "present")]
        error: Option<BridgeError>,
    }

    fn present<'de, T, D>(deserializer: D) -> Result<Option<T>, D::Error>
    where
        T: Deserialize<'de>,
        D: serde::Deserializer<'de>,
    {
        T::deserialize(deserializer).map(Some)
    }

    struct Session {
        process: SidecarProcess,
        stdin: ChildStdin,
        stdout: BufReader<ChildStdout>,
    }

    impl Session {
        fn spawn(path: &Path) -> BridgeResult<Self> {
            let mut process = SidecarProcess::spawn(path, &[], true)
                .map_err(|_| BridgeError::unavailable())?;
            let stdin = process.child.stdin.take().ok_or_else(BridgeError::unavailable)?;
            let stdout = process.child.stdout.take().ok_or_else(BridgeError::unavailable)?;
            Ok(Self { process, stdin, stdout: BufReader::new(stdout) })
        }

        async fn exchange(&mut self, request: &[u8], id: &str) -> BridgeResult<Response> {
            self.stdin.write_all(request).await.map_err(|_| BridgeError::transport_failed())?;
            self.stdin.flush().await.map_err(|_| BridgeError::transport_failed())?;

            let mut bytes = Vec::new();
            (&mut self.stdout).take(MAX_LINE).read_until(b'\n', &mut bytes).await
                .map_err(|_| BridgeError::transport_failed())?;
            if bytes.last() != Some(&b'\n') {
                return Err(BridgeError::transport_failed());
            }
            let response: Response =
                serde_json::from_slice(&bytes).map_err(|_| BridgeError::transport_failed())?;
            if response.jsonrpc != "2.0"
                || response.id != id
                || response.result.is_some() == response.error.is_some()
                || response.result.as_ref().is_some_and(|result| !result.is_object())
            {
                return Err(BridgeError::transport_failed());
            }
            Ok(response)
        }
    }

    pub struct WindowsHost {
        executable: PathBuf,
        request_id: AtomicU64,
        session: std::sync::Arc<Mutex<Option<Session>>>,
        writing: std::sync::Arc<std::sync::atomic::AtomicBool>,
    }

    struct WriteGuard(std::sync::Arc<std::sync::atomic::AtomicBool>);

    impl Drop for WriteGuard {
        fn drop(&mut self) {
            self.0.store(false, Ordering::Release);
        }
    }

    impl WindowsHost {
        pub fn new(executable: PathBuf) -> Self {
            Self { executable, request_id: AtomicU64::new(1), session: Default::default(), writing: Default::default() }
        }

        async fn rpc<P: Serialize + Send, T: DeserializeOwned>(
            &self, method: &'static str, params: P,
        ) -> BridgeResult<T> {
            let id = self.request_id.fetch_add(1, Ordering::Relaxed).to_string();
            let mut request = serde_json::to_vec(&Request { jsonrpc: "2.0", id: &id, method, params })
                .map_err(|_| BridgeError::transport_failed())?;
            request.push(b'\n');

            let mut slot = timeout(RPC_TIMEOUT, self.session.clone().lock_owned()).await
                .map_err(|_| BridgeError::unavailable())?;
            if slot.as_mut().is_some_and(|live| !live.process.running()) {
                *slot = None;
            }
            let mut session = match slot.take() {
                Some(live) => live,
                None => Session::spawn(&self.executable)?,
            };
            // Timing out a write must not kill the sidecar inside BeginCommandGroup.
            // Keep exclusive ownership until it finishes; never replay an uncertain write.
            let response = if method.starts_with("inspect_") {
                let response = timeout(RPC_TIMEOUT, session.exchange(&request, &id)).await
                    .map_err(|_| BridgeError::transport_failed())??;
                *slot = Some(session);
                response
            } else {
                self.writing.store(true, Ordering::Release);
                let writing = WriteGuard(self.writing.clone());
                let exchange = tokio::spawn(async move {
                    let _writing = writing;
                    let response = session.exchange(&request, &id).await?;
                    drop(_writing);
                    *slot = Some(session);
                    Ok::<_, BridgeError>(response)
                });
                timeout(RPC_TIMEOUT, exchange).await.map_err(|_| BridgeError::transport_failed())?
                    .map_err(|_| BridgeError::transport_failed())??
            };
            if let Some(error) = response.error {
                return Err(error);
            }
            let result = serde_json::from_value(response.result.ok_or_else(BridgeError::transport_failed)?)
                .map_err(|_| BridgeError::transport_failed())?;
            Ok(result)
        }
    }

    #[async_trait]
    impl HostBridge for WindowsHost {
        fn write_pending(&self) -> bool { self.writing.load(Ordering::Acquire) }

        async fn inspect_document(&self) -> BridgeResult<DocumentContext> {
            self.rpc("inspect_document", serde_json::json!({})).await
        }

        async fn inspect_selection(&self, params: InspectSelectionParams) -> BridgeResult<Selection> {
            self.rpc("inspect_selection", params).await
        }

        async fn import_and_powerclip(&self, params: ImportPowerclipParams) -> BridgeResult<PowerclipResult> {
            self.rpc("import_and_powerclip", params).await
        }

        async fn import_transparent_with_cutline(&self, params: ImportCutlineParams) -> BridgeResult<CutlineResult> {
            self.rpc("import_transparent_with_cutline", params).await
        }

        async fn replace_bitmap_inplace(&self, params: ReplaceBitmapParams) -> BridgeResult<ReplaceBitmapResult> {
            self.rpc("replace_bitmap_inplace", params).await
        }

        async fn trace_clean_bitmap_to_vector(&self, params: TraceBitmapParams) -> BridgeResult<TraceBitmapResult> {
            self.rpc("trace_clean_bitmap_to_vector", params).await
        }
    }
}

#[cfg(windows)]
pub use windows::WindowsHost;
