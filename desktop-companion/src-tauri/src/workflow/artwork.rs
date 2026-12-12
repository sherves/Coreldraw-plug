use std::{path::{Path, PathBuf}, sync::Arc, time::Duration};

use serde::{Deserialize, Serialize};
use crate::{host_bridge_trait::DocumentContext, source_preview::same_bitmap};
use serde_json::{json, Value};
use tempfile::{NamedTempFile, TempDir};
use tokio::task::JoinHandle;

use crate::{
    host_bridge_trait::{
        HostBridge, ImportCutlineParams, InspectSelectionParams, ObjectType, ReplaceBitmapParams,
        Selection, TraceBitmapParams,
    },
    prepress::{candidate_preview, write_cmyk_tiff},
    range_downloader::{download_overseas, RemoteImage},
    tunnel_daemon::{bounded_json, LONG_TIMEOUT, OVERSEAS_ORIGIN},
    AppError, AppResult,
};

use super::{
    check_generation_status, generation_unconfirmed, image_directory, overseas_download_connection,
    rejected_before_generation, remote_image, retry_bad_image, unavailable_image, OverseasResult, Workflow,
};

const SOURCE_LIMIT: u64 = 12 * 1024 * 1024;
const SELECT_BITMAP: &str = "请在 CorelDRAW 中选中一张位图。";

#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "snake_case", deny_unknown_fields)]
pub enum ArtworkTask {
    Cutout { prompt: String, bleed: f64 },
    Upscale { prompt: String, resolution: Resolution, style: UpscaleStyle },
    VectorCleanup { style: VectorStyle },
}

#[derive(Deserialize, Serialize)]
pub enum Resolution {
    #[serde(rename = "4K")]
    FourK,
    #[serde(rename = "8K")]
    EightK,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum UpscaleStyle {
    Preserve,
    Redraw,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum VectorStyle {
    Monochrome,
    FlatColor,
}

impl VectorStyle {
    fn as_str(&self) -> &'static str {
        match self {
            Self::Monochrome => "monochrome",
            Self::FlatColor => "flat_color",
        }
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ArtworkResult {
    id: String,
    preview_url: String,
    reference_url: Option<String>,
    pixel_width: Option<u32>,
    pixel_height: Option<u32>,
    dpi: Option<f64>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ArtworkSource {
    pixel_width: u32,
    pixel_height: u32,
    dpi: Option<f64>,
}

impl ArtworkSource {
    pub fn from_selection(selection: &Selection) -> AppResult<Self> {
        let (Some(pixel_width), Some(pixel_height)) = (selection.pixel_width, selection.pixel_height) else {
            return Err(AppError::new(SELECT_BITMAP));
        };
        if selection.object_type != ObjectType::Bitmap || selection.shape_id.is_none() || selection.document_id.is_none() {
            return Err(AppError::new(SELECT_BITMAP));
        }
        Ok(Self { pixel_width, pixel_height, dpi: effective_dpi(selection) })
    }
}

pub(super) struct Artwork {
    target: DocumentContext,
    id: String,
    _directory: Arc<TempDir>,
    path: PathBuf,
    task: ArtworkTask,
    original: Option<Selection>,
    source: Option<PathBuf>,
}

pub(super) struct PendingArtwork {
    target: DocumentContext,
    payload: Value,
    directory: Arc<TempDir>,
    remote: Option<AppResult<RemoteImage>>,
    downloaded: Option<PathBuf>,
    preview: Option<JoinHandle<Result<PreparedArtwork, PreviewError>>>,
    result: ArtworkResult,
    original: Option<Selection>,
    source: Option<PathBuf>,
}

struct PreparedArtwork {
    preview: String,
    // Drop the staging file before the directory, including on a detached job's exit.
    png: Option<NamedTempFile>,
    _directory: Arc<TempDir>,
}

enum PreviewError {
    Image(AppError),
    Staging(AppError),
}

impl Workflow {
    pub async fn generate_artwork(
        &mut self, host: Arc<dyn HostBridge>, task: ArtworkTask, expected: Option<Selection>,
    ) -> AppResult<ArtworkResult> {
        if self.uncertain_placement.is_some() {
            return Err(AppError::with_code(-32005, "请先检查 CorelDRAW 画布并清除上次未确认的状态。"));
        }
        let mut body = task.payload()?;
        self.artwork = None;
        let target = host.inspect_document().await?;
        let selected = if matches!(task, ArtworkTask::Cutout { .. }) {
            None
        } else {
            let current = host.inspect_selection(InspectSelectionParams { export_reference_png: false }).await?;
            if !expected.as_ref().is_some_and(|shown| same_bitmap(shown, &current))
                || current.document_id.as_ref() != Some(&target.document_id) || current.page_index != target.page_index {
                return Err(AppError::new("选中位图已变化，请核对原图缩略图后再生成。"));
            }
            Some(current)
        };
        let resume = match self.pending_artwork.as_ref().filter(|pending| pending.payload == body && pending.target == target) {
            Some(pending) => match &pending.original {
                None => true,
                Some(original) => selected.as_ref().is_some_and(|current| same_bitmap(current, original)),
            },
            None => false,
        };
        if !resume {
            let (client, staff) = overseas_download_connection(
                self.tunnel.as_mut(), self.staff.as_ref().map(|staff| staff.as_str()),
            )?;
            let mut pending = PendingArtwork {
                target,
                payload: body.clone(), directory: image_directory("cdr-artwork-")?,
                remote: None, downloaded: None, preview: None, original: None, source: None,
                result: ArtworkResult {
                    id: String::new(), preview_url: String::new(), reference_url: None,
                    pixel_width: None, pixel_height: None, dpi: None,
                },
            };
            if let Some(selected) = &selected {
                prepare_reference(host, client, staff, &mut pending, &mut body, selected).await?;
            }
            let request = client.post(format!("{OVERSEAS_ORIGIN}/api/v1/generate"))
                .bearer_auth(staff).timeout(LONG_TIMEOUT).json(&body);
            self.pending_artwork = Some(pending);
            let response = request.send().await.map_err(|_| generation_unconfirmed())?;
            if rejected_before_generation(response.status()) {
                self.pending_artwork = None;
            }
            check_generation_status(&response)?;
            let mut response: OverseasResult = bounded_json(response, 16 * 1024, "海外生图回包无效。").await?;
            let remote = if response.images.len() == 1 {
                remote_image(response.images.remove(0))
            } else {
                Err(AppError::new("网关未返回预期的一张图像。"))
            };
            self.pending_artwork.as_mut().expect("submitted artwork").remote = Some(remote.map_err(unavailable_image));
        }

        let pending = self.pending_artwork.as_mut().expect("pending artwork");
        if pending.downloaded.is_none() {
            let remote = match pending.remote.as_ref().ok_or_else(generation_unconfirmed)? {
                Ok(remote) => remote,
                Err(error) => return Err(AppError { code: error.code, message: error.message.clone() }),
            };
            let (client, staff) = overseas_download_connection(
                self.tunnel.as_mut(), self.staff.as_ref().map(|staff| staff.as_str()),
            )?;
            match download_overseas(client, staff, remote, pending.directory.path()).await {
                Ok(path) => pending.downloaded = Some(path),
                Err(error) if error.code == Some(410) => {
                    let error = unavailable_image(error);
                    pending.remote = Some(Err(AppError { code: error.code, message: error.message.clone() }));
                    return Err(error);
                }
                Err(error) => return Err(error),
            }
        }
        let transparent = matches!(task, ArtworkTask::Cutout { .. });
        let upscale = match &task {
            ArtworkTask::Upscale { resolution, .. } => Some((
                match resolution { Resolution::FourK => 3840, Resolution::EightK => 7680 },
                (pending.result.pixel_width.ok_or_else(|| AppError::new(SELECT_BITMAP))?,
                 pending.result.pixel_height.ok_or_else(|| AppError::new(SELECT_BITMAP))?),
            )),
            _ => None,
        };
        let path = pending.downloaded.as_ref().expect("downloaded artwork").clone();
        let directory = &pending.directory;
        let job = pending.preview.get_or_insert_with(|| {
            let directory = Arc::clone(directory);
            let source = path.clone();
            tokio::task::spawn_blocking(move || prepare_artwork_output(&source, directory, transparent, upscale))
        });
        let prepared = job.await;
        pending.preview = None;
        let PreparedArtwork { preview, png, .. } = match prepared {
            Ok(Ok(prepared)) => prepared,
            Ok(Err(PreviewError::Image(error))) => return Err(retry_bad_image(&mut pending.downloaded, error)),
            Ok(Err(PreviewError::Staging(error))) => return Err(error),
            Err(_) => return Err(AppError::new("本地预览任务异常结束。")),
        };
        let path = if let Some(png) = png {
            let destination = pending.directory.path().join("cutout.png");
            png.persist(&destination).map_err(|_| AppError::new("无法暂存透明图像。"))?;
            destination
        } else {
            path
        };

        let PendingArtwork { target, directory, mut result, original, source, .. } =
            self.pending_artwork.take().expect("prepared artwork");
        self.next_candidate += 1;
        result.id = self.next_candidate.to_string();
        result.preview_url = preview;
        self.artwork = Some(Artwork {
            target,
            id: result.id.clone(), _directory: directory, path, task, original, source,
        });
        Ok(result)
    }

    pub async fn artwork_image(&self, id: &str, reference: bool) -> AppResult<Vec<u8>> {
        let artwork = self.artwork.as_ref().filter(|artwork| artwork.id == id)
            .ok_or_else(|| AppError::new("该预览已失效，请重新生成。"))?;
        let path = if reference {
            artwork.source.as_deref().ok_or_else(|| AppError::new("当前任务没有参考图。"))?
        } else {
            &artwork.path
        };
        tokio::fs::read(path).await.map_err(|_| AppError::new("无法打开本地图像。"))
    }

    pub async fn apply_artwork(&mut self, host: &dyn HostBridge, id: &str) -> AppResult<Value> {
        if self.uncertain_placement.is_some() {
            return Err(AppError::new("上次写入结果未确认，请先检查 CorelDRAW 画布。"));
        }
        let artwork = self.artwork.as_ref().filter(|artwork| artwork.id == id)
            .ok_or_else(|| AppError::new("该预览已失效，请重新生成。"))?;
        let directory = tempfile::Builder::new().prefix("cdr-print-").tempdir()
            .map_err(|_| AppError::new("无法创建本地印前工作目录。"))?;
        let response = match &artwork.task {
            ArtworkTask::Cutout { bleed, .. } => {
                host.import_transparent_with_cutline(ImportCutlineParams {
                    target: artwork.target.clone(),
                    image_path: local_path(&artwork.path)?.into(), cutline_points_mm: Vec::new(), bleed_mm: *bleed,
                }).await.map(|result| json!(result))
            }
            ArtworkTask::Upscale { .. } => {
                let original = artwork.original.as_ref().ok_or_else(|| AppError::new(SELECT_BITMAP))?;
                let output = directory.path().join("print.tif");
                let (source, destination, profile) = (artwork.path.clone(), output.clone(), self.icc().clone());
                tokio::task::spawn_blocking(move || write_cmyk_tiff(&source, &destination, &profile)).await
                    .map_err(|_| AppError::new("本地 CMYK 转换任务异常结束。"))??;
                require_original(host, original).await?;
                host.replace_bitmap_inplace(ReplaceBitmapParams {
                    old_bitmap_id: original.shape_id.clone().ok_or_else(|| AppError::new(SELECT_BITMAP))?,
                    new_image_path: local_path(&output)?.into(), target: artwork.target.clone(),
                }).await.map(|result| json!(result))
            }
            ArtworkTask::VectorCleanup { style } => {
                let bitmap = directory.path().join("trace.png");
                let (source, destination) = (artwork.path.clone(), bitmap.clone());
                tokio::task::spawn_blocking(move || crate::prepress::write_reference_png(&source, &destination))
                    .await.map_err(|_| AppError::new("本地描摹源图准备失败。"))??;
                require_original(host, artwork.original.as_ref().ok_or_else(|| AppError::new(SELECT_BITMAP))?).await?;
                host.trace_clean_bitmap_to_vector(TraceBitmapParams {
                    target: artwork.target.clone(),
                    source_shape_id: artwork.original.as_ref().and_then(|s| s.shape_id.clone())
                        .ok_or_else(|| AppError::new(SELECT_BITMAP))?,
                    image_path: local_path(&bitmap)?.into(), style: style.as_str().into(),
                }).await.map(|result| json!(result))
            }
        };
        match response {
            Ok(result) if result["undoGroupId"].as_str().is_some_and(|id| !id.is_empty())
                && result["replaced"].as_bool() != Some(false) => {
                self.artwork = None;
                Ok(result)
            }
            Ok(_) => {
                self.uncertain_placement = Some(directory);
                Err(AppError::with_code(-32005, "未收到 CorelDRAW 写入确认，请检查画布。"))
            }
            Err(error) if matches!(error.code, -32005 | -32006) => {
                self.uncertain_placement = Some(directory);
                Err(error.into())
            }
            Err(error) => Err(error.into()),
        }
    }

}

fn prepare_artwork_output(
    path: &Path, directory: Arc<TempDir>, transparent: bool,
    upscale: Option<(u32, (u32, u32))>,
) -> Result<PreparedArtwork, PreviewError> {
    let (preview, png) = if transparent {
        let preview = crate::prepress::transparent_preview(path).map_err(PreviewError::Image)?;
        let png = tempfile::Builder::new().suffix(".png").tempfile_in(directory.path())
            .map_err(|_| PreviewError::Staging(AppError::new("无法暂存透明图像。")))?;
        crate::prepress::write_reference_png(path, png.path()).map_err(PreviewError::Staging)?;
        (preview, Some(png))
    } else if let Some((min_edge, original)) = upscale {
        (crate::prepress::upscale_preview(path, min_edge, original).map_err(PreviewError::Image)?, None)
    } else {
        (candidate_preview(path).map_err(PreviewError::Image)?, None)
    };
    Ok(PreparedArtwork { preview, png, _directory: directory })
}

async fn prepare_reference(
    host: Arc<dyn HostBridge>, client: &reqwest::Client, staff: &str,
    pending: &mut PendingArtwork, body: &mut Value, selected: &Selection,
) -> AppResult<()> {
    // Let the read-only RPC receive its correlated response and take ownership of the export
    // even if the caller drops the JoinHandle while waiting for it.
    let (current, exported) = tokio::spawn(async move {
        let current = host.inspect_selection(InspectSelectionParams { export_reference_png: true }).await?;
        let exported = current.reference_png_path.as_deref().and_then(reference_path)
            .ok_or_else(|| AppError::new("边车未返回有效的本地参考图。"))?;
        Ok::<_, AppError>((current, exported))
    }).await.map_err(|_| AppError::new("无法读取位图参考图。"))??;
    if !same_bitmap(selected, &current) || current.document_id.as_ref() != Some(&pending.target.document_id)
        || current.page_index != pending.target.page_index {
        return Err(AppError::new(SELECT_BITMAP));
    }
    let original_path = pending.directory.path().join("reference.png");
    let bytes = read_source(&exported.0).await?;
    let directory = Arc::clone(&pending.directory);
    let preview_path = original_path.clone();
    let (bytes, preview) = tokio::task::spawn_blocking(move || {
        let _directory = directory;
        std::fs::write(&preview_path, &bytes).map_err(|_| AppError::new("无法暂存本地参考图。"))?;
        let preview = candidate_preview(&preview_path)?;
        Ok::<_, AppError>((bytes, preview))
    }).await.map_err(|_| AppError::new("原图预览任务异常结束。"))??;
    let response = client.post(format!("{OVERSEAS_ORIGIN}/api/v1/source"))
        .bearer_auth(staff).header("Content-Type", "image/png").timeout(Duration::from_secs(60))
        .body(bytes).send().await.map_err(|_| AppError::new("无法上传位图原图。"))?;
    if response.status() == reqwest::StatusCode::PAYLOAD_TOO_LARGE {
        return Err(AppError::new("原图超过上传大小上限。"));
    }
    response.error_for_status_ref().map_err(|_| AppError::new("原图上传未成功。"))?;
    let source: Value = bounded_json(response, 4096, "原图上传回包无效。").await?;
    let cache_id = source.get("cache_id").and_then(Value::as_str)
        .filter(|id| id.len() == 32 && id.bytes().all(|b| b.is_ascii_digit() || matches!(b, b'a'..=b'f')))
        .ok_or_else(|| AppError::new("原图上传回包无效。"))?;
    body["source_cache_id"] = cache_id.into();
    // The exported source has no canvas rotation. Its ratio can differ from the selection bounds.
    // CDR reports the nearest preset. For custom sizes let the gateway use the
    // actual source dimensions instead of requesting a crop that fails validation.
    if let Some(ratio) = current.bitmap_aspect_ratio.as_ref().filter(|ratio| {
        if body["operation"] != "upscale" { return true; }
        let (Some(w), Some(h), Some((a, b))) = (current.pixel_width, current.pixel_height, ratio.split_once(':'))
            else { return false };
        matches!((a.parse::<u32>(), b.parse::<u32>()), (Ok(x), Ok(y)) if u64::from(w) * u64::from(y) == u64::from(h) * u64::from(x))
    }) {
        body["aspect_ratio"] = ratio.clone().into();
    }
    pending.result.reference_url = Some(preview);
    pending.result.pixel_width = current.pixel_width;
    pending.result.pixel_height = current.pixel_height;
    pending.result.dpi = effective_dpi(&current);
    pending.original = Some(current);
    pending.source = Some(original_path);
    Ok(())
}

impl ArtworkTask {
    fn payload(&self) -> AppResult<Value> {
        let mut body = match self {
            Self::Cutout { prompt, bleed } => {
                if !(-1.0..=10.0).contains(bleed) || prompt.trim().is_empty() {
                    return Err(AppError::new("请填写素材描述及 −1 至 10 mm 的刀线偏移。"));
                }
                json!({
                    "operation": "generate", "background": "transparent",
                    "prompt": format!("Generate a print-ready isolated subject with a clean transparent background. {}", prompt.trim()),
                })
            }
            Self::Upscale { prompt, resolution, style } => json!({
                "operation": "upscale", "prompt": prompt.trim(), "resolution": resolution, "upscale_style": style,
            }),
            Self::VectorCleanup { style } => json!({"operation": "vector_cleanup", "vector_style": style}),
        };
        if body["prompt"].as_str().is_some_and(|prompt| prompt.chars().count() > 2200 || prompt.contains('\0')) {
            return Err(AppError::new("描述过长或包含无效字符。"));
        }
        body["channel"] = "nanobanana".into();
        Ok(body)
    }
}

fn effective_dpi(selection: &Selection) -> Option<f64> {
    if let Some(dpi) = selection.bitmap_dpi.filter(|dpi| *dpi > 0) {
        return Some(f64::from(dpi));
    }
    let width = f64::from(selection.pixel_width?) * 25.4 / selection.width_mm;
    let height = f64::from(selection.pixel_height?) * 25.4 / selection.height_mm;
    let dpi = width.min(height);
    (dpi.is_finite() && dpi > 0.0).then_some(dpi)
}

async fn require_original(host: &dyn HostBridge, original: &Selection) -> AppResult<()> {
    let current = host.inspect_selection(InspectSelectionParams { export_reference_png: false }).await?;
    if !same_bitmap(&current, original) {
        return Err(AppError::new("位图或文档已切换，请重新选中原图。"));
    }
    Ok(())
}

fn local_path(path: &Path) -> AppResult<&str> {
    path.to_str().ok_or_else(|| AppError::new("本地图像路径无效。"))
}

pub(crate) struct ReferencePng(PathBuf);

impl AsRef<Path> for ReferencePng {
    fn as_ref(&self) -> &Path { &self.0 }
}

impl Drop for ReferencePng {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

pub(crate) fn reference_path(value: &str) -> Option<ReferencePng> {
    let candidate = PathBuf::from(value);
    let name = candidate.file_name()?.to_str()?;
    let id = name.strip_prefix("cdr-reference-")?.strip_suffix(".png")?;
    if id.len() != 32 || !id.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return None;
    }
    let parent = candidate.parent()?.canonicalize().ok()?;
    if parent != std::env::temp_dir().canonicalize().ok()? {
        return None;
    }
    let path = parent.join(name);
    std::fs::symlink_metadata(&path).ok()?.is_file().then_some(ReferencePng(path))
}

async fn read_source(path: &Path) -> AppResult<Vec<u8>> {
    use tokio::io::AsyncReadExt;
    let error = |_| AppError::new("无法读取本机参考图。");
    let file = tokio::fs::File::open(path).await.map_err(error)?;
    let mut bytes = Vec::new();
    file.take(SOURCE_LIMIT + 1).read_to_end(&mut bytes).await.map_err(error)?;
    if bytes.len() as u64 > SOURCE_LIMIT {
        return Err(AppError::new("原图超过 12 MiB 的上传大小上限。"));
    }
    if !bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
        return Err(AppError::new("本机参考图不是有效 PNG。"));
    }
    Ok(bytes)
}
