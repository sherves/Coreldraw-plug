use std::{collections::VecDeque, path::PathBuf, sync::Arc, time::Duration};

use reqwest::{redirect, Client, RequestBuilder, Response, StatusCode, Url};
use serde::{Deserialize, Serialize};
use tempfile::TempDir;
use tokio::{task::JoinHandle, time::Instant};
use zeroize::Zeroizing;

use crate::{
    credentials::save_staff_hash,
    host_bridge_trait::{HostBridge, ImportPowerclipParams, InspectSelectionParams, ObjectType, PowerclipResult},
    prepress::{candidate_preview, validate_icc, write_cmyk_tiff},
    range_downloader::{
        approved_cdn, approved_jimeng_oss, download_domestic, download_jimeng_oss, download_overseas,
        RemoteImage,
    },
    tunnel_daemon::{
        bootstrap_origin, bounded_json, fetch_subscription, http_builder, valid_staff_token, Tunnel,
        LONG_TIMEOUT, OVERSEAS_ORIGIN,
    },
    AppError, AppResult,
};

mod artwork;
pub use artwork::{ArtworkResult, ArtworkSource, ArtworkTask};
pub(crate) use artwork::reference_path;

const REFRESH_INTERVAL: Duration = Duration::from_secs(300);
const HISTORY_LIMIT: usize = 16;

#[derive(Clone, Copy, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Connection {
    SignedOut,
    Connecting,
    DomesticOnly,
    Ready,
}

#[derive(Clone, Copy, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum JobStage {
    None,
    Download,
    Ready,
    Uncertain,
}

#[derive(Clone, Copy, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub connection: Connection,
    job: JobStage,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Frame {
    pub center_x_mm: f64,
    pub center_y_mm: f64,
    pub width_mm: f64,
    pub height_mm: f64,
    pub object_type: ObjectType,
    pub aspect_ratio: String,
    #[serde(skip_serializing)]
    shape_id: Option<String>,
    #[serde(skip_serializing)]
    document_id: Option<String>,
    #[serde(skip_serializing)]
    page_index: u32,
}

impl Frame {
    fn matches(&self, other: &Self) -> bool {
        self.object_type == other.object_type
            && self.aspect_ratio == other.aspect_ratio
            && self.shape_id == other.shape_id
            && self.document_id == other.document_id
            && self.page_index == other.page_index
            && [
                (self.center_x_mm, other.center_x_mm),
                (self.center_y_mm, other.center_y_mm),
                (self.width_mm, other.width_mm),
                (self.height_mm, other.height_mm),
            ].into_iter().all(|(before, after)| (before - after).abs() <= 0.0001)
    }
}

#[derive(Clone, Copy, Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    Frame,
    Sign,
}

#[derive(Clone, Copy, Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Engine {
    Auto,
    Jimeng,
    Codex,
    Nanobanana,
}

impl Engine {
    fn route(self, mode: Mode, aspect: &str) -> AppResult<Self> {
        let wide = matches!(aspect, "1:4" | "4:1" | "1:8" | "8:1");
        if mode == Mode::Sign && !wide {
            return Err(AppError::new("门头底纹需要 1:4、4:1、1:8 或 8:1 的选框。"));
        }
        match self {
            Self::Auto if wide => Ok(Self::Nanobanana),
            Self::Auto => Ok(Self::Jimeng),
            Self::Jimeng if wide => Err(AppError::new("即梦不支持该宽幅，请切换 Nano Banana 3。")),
            Self::Codex if !matches!(aspect, "1:1" | "3:2" | "2:3") =>
                Err(AppError::new("Codex 支持 1:1、3:2、2:3，请切换其他引擎。")),
            selected => Ok(selected),
        }
    }
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Overrides {
    pub bootstrap_url: String,
    pub icc_path: String,
}

#[derive(Deserialize)]
struct JimengResult {
    image_urls: Vec<serde_json::Value>,
    #[serde(default)]
    image_origin: Option<JimengOrigin>,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
enum JimengOrigin {
    Cdn,
    Oss,
}

#[derive(Deserialize)]
struct OverseasResult {
    images: Vec<serde_json::Value>,
}

enum Asset {
    Domestic(Url),
    JimengOss(Url),
    Overseas(RemoteImage),
}

enum DownloadItem {
    Pending {
        asset: Asset,
        directory: Option<Arc<TempDir>>,
        source: Option<PathBuf>,
        preview: Option<JoinHandle<AppResult<String>>>,
    },
    Ready(Candidate),
    Unavailable(AppError),
}

struct PendingBatch {
    frame: Frame,
    mode: Mode,
    engine: Engine,
    prompt: String,
    count: usize,
    // None means the POST was started but its result could not yet be recorded.
    items: Option<Vec<DownloadItem>>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Candidate {
    id: String,
    frame: Frame,
    preview_url: String,
}

struct CachedCandidate {
    info: Candidate,
    _directory: Arc<TempDir>,
    source: PathBuf,
}

pub struct Workflow {
    direct: Client,
    cdn: Client,
    data: PathBuf,
    xray: PathBuf,
    default_bootstrap: Option<Url>,
    default_icc: PathBuf,
    bootstrap_override: Option<Url>,
    icc_override: Option<PathBuf>,
    staff: Option<Zeroizing<String>>,
    tunnel: Option<Tunnel>,
    refresh_after: Instant,
    selection: Option<Frame>,
    pending: Option<PendingBatch>,
    candidates: VecDeque<CachedCandidate>,
    next_candidate: u64,
    uncertain_placement: Option<TempDir>,
    artwork: Option<artwork::Artwork>,
    pending_artwork: Option<artwork::PendingArtwork>,
    connection: Connection,
}

impl Workflow {
    pub fn new(data: PathBuf, xray: PathBuf, default_icc: PathBuf) -> AppResult<Self> {
        const HTTP_FAILURE: &str = "无法初始化客户端 HTTPS。";
        let direct = http_builder().build().map_err(|_| AppError::new(HTTP_FAILURE))?;
        let cdn = http_builder().redirect(redirect::Policy::custom(|attempt| {
            if attempt.previous().len() < 4 && approved_cdn(attempt.url()) {
                attempt.follow()
            } else {
                attempt.stop()
            }
        })).build().map_err(|_| AppError::new(HTTP_FAILURE))?;
        let default_bootstrap = option_env!("CDR_BOOTSTRAP_URL")
            .filter(|value| !value.is_empty()).map(bootstrap_origin).transpose()?;
        Ok(Self {
            direct,
            cdn,
            data,
            xray,
            default_bootstrap,
            default_icc,
            bootstrap_override: None,
            icc_override: None,
            staff: None,
            tunnel: None,
            refresh_after: Instant::now(),
            selection: None,
            pending: None,
            candidates: VecDeque::new(),
            next_candidate: 0,
            uncertain_placement: None,
            artwork: None,
            pending_artwork: None,
            connection: Connection::SignedOut,
        })
    }

    fn origin(&self) -> AppResult<&Url> {
        self.bootstrap_override.as_ref().or(self.default_bootstrap.as_ref())
            .ok_or_else(|| AppError::new("请管理员配置国内网关地址。"))
    }

    fn icc(&self) -> &PathBuf {
        self.icc_override.as_ref().unwrap_or(&self.default_icc)
    }

    pub fn read_settings(&self) -> Overrides {
        Overrides {
            bootstrap_url: self.bootstrap_override.as_ref().map(ToString::to_string).unwrap_or_default(),
            icc_path: self.icc_override.as_ref().map(|path| path.to_string_lossy().into_owned()).unwrap_or_default(),
        }
    }

    pub fn default_bootstrap(&self) -> String {
        self.default_bootstrap.as_ref().map(ToString::to_string).unwrap_or_default()
    }

    pub async fn update_settings(&mut self, overrides: Overrides) -> AppResult<()> {
        let origin = if overrides.bootstrap_url.trim().is_empty() {
            None
        } else {
            Some(bootstrap_origin(overrides.bootstrap_url.trim())?)
        };
        let path = if overrides.icc_path.trim().is_empty() {
            None
        } else {
            let path = PathBuf::from(overrides.icc_path.trim());
            let is_profile = path.extension().and_then(|extension| extension.to_str()).is_some_and(
                |extension| extension.eq_ignore_ascii_case("icc") || extension.eq_ignore_ascii_case("icm"),
            );
            if !path.is_absolute() || !is_profile {
                return Err(AppError::new("ICC 路径须为本地配置文件的绝对路径。"));
            }
            let candidate = path.clone();
            tokio::task::spawn_blocking(move || validate_icc(&candidate)).await
                .map_err(|_| AppError::new("无法验证 ICC 配置。"))??;
            Some(path)
        };
        let existing_origin = self.bootstrap_override.as_ref().or(self.default_bootstrap.as_ref());
        let new_origin = origin.as_ref().or(self.default_bootstrap.as_ref());
        if new_origin != existing_origin {
            self.sign_out();
        }
        self.bootstrap_override = origin;
        self.icc_override = path;
        Ok(())
    }

    pub fn snapshot(&self) -> Status {
        Status {
            connection: self.connection,
            job: if self.uncertain_placement.is_some() {
                JobStage::Uncertain
            } else if self.pending.is_some() || self.pending_artwork.is_some() {
                JobStage::Download
            } else if !self.candidates.is_empty() {
                JobStage::Ready
            } else {
                JobStage::None
            },
        }
    }

    pub fn sign_out(&mut self) {
        self.staff = None;
        self.tunnel = None;
        self.selection = None;
        self.discard();
        self.connection = Connection::SignedOut;
    }

    pub async fn connect(&mut self, token: Zeroizing<String>) -> AppResult<()> {
        if !valid_staff_token(&token) {
            return Err(AppError::new("请输入网关签发的 43 位店员口令。"));
        }
        let subscription = fetch_subscription(&self.direct, self.origin()?, &token).await?;
        let hash_token = Zeroizing::new(token.to_string());
        let data = self.data.clone();
        tokio::task::spawn_blocking(move || save_staff_hash(&data, &hash_token)).await
            .map_err(|_| AppError::new("无法保存店员口令哈希。"))??;
        self.sign_out();
        self.staff = Some(token);
        match Tunnel::start(&self.xray, &subscription).await {
            Ok(tunnel) => {
                self.tunnel = Some(tunnel);
                self.refresh_after = Instant::now() + REFRESH_INTERVAL;
                self.connection = Connection::Ready;
                Ok(())
            }
            Err(error) => {
                self.connection = Connection::DomesticOnly;
                Err(error)
            }
        }
    }

    pub async fn maintain_tunnel(&mut self) {
        let Some(staff) = self.staff.as_ref() else { return };
        if let Some(tunnel) = self.tunnel.as_mut() {
            if !tunnel.running() || tunnel.health().await.is_err() {
                self.tunnel = None;
            }
        }
        if self.tunnel.is_some() && Instant::now() < self.refresh_after {
            return;
        }
        let Ok(origin) = self.origin() else { return };
        let refreshed = match fetch_subscription(&self.direct, origin, staff).await {
            Ok(subscription) if self.tunnel.as_ref().is_some_and(|current| current.same_node(&subscription)) => true,
            Ok(subscription) => match Tunnel::start(&self.xray, &subscription).await {
                Ok(new_tunnel) => {
                    self.tunnel = Some(new_tunnel);
                    true
                }
                Err(_) => false,
            },
            Err(error) if error.code == Some(401) => {
                self.sign_out();
                return;
            }
            Err(_) => false,
        };
        let refresh_interval = if refreshed { REFRESH_INTERVAL } else { Duration::from_secs(30) };
        self.refresh_after = Instant::now() + refresh_interval;
        self.connection = if self.tunnel.is_some() { Connection::Ready } else { Connection::DomesticOnly };
    }

    pub async fn inspect(&mut self, host: &dyn HostBridge) -> AppResult<Frame> {
        self.selection = None;
        let frame = read_frame(host).await?;
        self.selection = Some(frame.clone());
        Ok(frame)
    }

    pub async fn generate(
        &mut self, host: &dyn HostBridge, mode: Mode, engine: Engine, prompt: String, count: usize,
    ) -> AppResult<Vec<Candidate>> {
        if !matches!(count, 1 | 2 | 4) {
            return Err(AppError::new("生成张数必须为 1、2 或 4。"));
        }
        let prompt = prompt.trim();
        if prompt.is_empty() || prompt.chars().count() > 2000 || prompt.contains('\0') {
            return Err(AppError::new("描述须为 1 至 2000 字。"));
        }
        let frame = read_frame(host).await?;
        if !self.selection.as_ref().is_some_and(|expected| expected.matches(&frame)) {
            self.selection = None;
            return Err(AppError::new("CDR 选框已变化，请重新读取。"));
        }
        let engine = engine.route(mode, &frame.aspect_ratio)?;
        let resume = self.pending.as_ref().is_some_and(|batch| {
            batch.frame.matches(&frame) && batch.mode == mode && batch.engine == engine
                && batch.prompt == prompt && batch.count == count
        });
        if !resume {
            let request = self.candidate_request(engine, &frame.aspect_ratio, prompt, count)?;
            self.pending = Some(PendingBatch {
                frame, mode, engine, prompt: prompt.into(), count, items: None,
            });
            let response = request.send().await.map_err(|_| generation_unconfirmed())?;
            if rejected_before_generation(response.status()) {
                self.pending = None;
            }
            check_generation_status(&response)?;
            let assets = candidate_assets(engine, response, count).await?;
            self.pending.as_mut().expect("submitted batch").items = Some(assets);
        }
        self.download_candidates().await
    }

    fn candidate_request(
        &mut self, engine: Engine, aspect: &str, prompt: &str, count: usize,
    ) -> AppResult<RequestBuilder> {
        let staff = self.staff.as_ref().ok_or_else(|| AppError::new("请先输入店员口令。"))?;
        let mut body = serde_json::json!({ "prompt": prompt, "aspect_ratio": aspect });
        if count > 1 {
            body["n"] = count.into();
        }
        let request = match engine {
            Engine::Jimeng => {
                let url = self.origin()?.join("/api/v1/jimeng/generate")
                    .map_err(|_| AppError::new("国内网关地址无效。"))?;
                self.direct.post(url)
            }
            Engine::Codex | Engine::Nanobanana => {
                let tunnel = self.tunnel.as_mut().ok_or_else(|| AppError::new("海外隧道未连接。"))?;
                if !tunnel.running() {
                    return Err(AppError::new("海外隧道已断开，等待自动重连。"));
                }
                let channel = if matches!(engine, Engine::Codex) { "codex" } else { "nanobanana" };
                body["channel"] = channel.into();
                body["operation"] = "generate".into();
                tunnel.client().post(format!("{OVERSEAS_ORIGIN}/api/v1/generate"))
            }
            Engine::Auto => unreachable!("route selected a concrete engine"),
        };
        Ok(request.bearer_auth(staff.as_str()).timeout(LONG_TIMEOUT).json(&body))
    }

    async fn download_candidates(&mut self) -> AppResult<Vec<Candidate>> {
        let batch = self.pending.as_mut().ok_or_else(|| AppError::new("没有待下载的图像。"))?;
        let items = batch.items.as_mut().ok_or_else(generation_unconfirmed)?;
        let mut failure = None;
        let mut result = Vec::with_capacity(items.len());
        for item in items {
            match item {
                DownloadItem::Ready(info) => result.push(info.clone()),
                DownloadItem::Unavailable(error) => remember_download_failure(&mut failure, error),
                DownloadItem::Pending { asset, directory, source, preview } => {
                    let downloaded = prepare_candidate(
                        asset, directory, source, preview, &self.direct, &self.cdn,
                        self.staff.as_ref().map(|staff| staff.as_str()), self.tunnel.as_mut(),
                    ).await;
                    match downloaded {
                        Ok(preview_url) => {
                            self.next_candidate += 1;
                            let info = Candidate {
                                id: self.next_candidate.to_string(),
                                frame: batch.frame.clone(),
                                preview_url,
                            };
                            self.candidates.push_back(CachedCandidate {
                                info: info.clone(),
                                _directory: directory.take().expect("candidate directory"),
                                source: source.take().expect("prepared candidate image"),
                            });
                            if self.candidates.len() > HISTORY_LIMIT {
                                self.candidates.pop_front();
                            }
                            result.push(info.clone());
                            *item = DownloadItem::Ready(info);
                        }
                        Err(error) => {
                            if error.code == Some(410) {
                                let error = unavailable_image(error);
                                remember_download_failure(&mut failure, &error);
                                *item = DownloadItem::Unavailable(error);
                            } else {
                                remember_download_failure(&mut failure, &error);
                            }
                        }
                    }
                }
            }
        }
        if let Some(error) = failure {
            return if result.is_empty() { Err(error) } else { Ok(result) };
        }
        self.pending = None;
        Ok(result)
    }

    fn candidate(&self, id: &str) -> AppResult<&CachedCandidate> {
        self.candidates.iter().find(|candidate| candidate.info.id == id)
            .ok_or_else(|| AppError::new("该候选图已从本地历史中移除。"))
    }

    pub async fn candidate_image(&self, id: &str) -> AppResult<Vec<u8>> {
        let candidate = self.candidate(id)?;
        tokio::fs::read(&candidate.source).await.map_err(|_| AppError::new("无法打开本地原图。"))
    }

    pub async fn place(&mut self, host: &dyn HostBridge, id: &str) -> AppResult<PowerclipResult> {
        if self.uncertain_placement.is_some() {
            return Err(AppError::new("上次置入结果未确认，请在 CorelDRAW 检查画布后清空候选记录。"));
        }
        let candidate = self.candidate(id)?;
        let frame = candidate.info.frame.clone();
        if !frame.matches(&read_frame(host).await?) {
            return Err(AppError::new("CDR 选框已变化，请重新选中原图框。"));
        }
        let directory = tempfile::Builder::new().prefix("cdr-print-").tempdir()
            .map_err(|_| AppError::new("无法创建本地印前工作目录。"))?;
        let path = directory.path().join("print.tif");
        let (source, destination, profile) = (candidate.source.clone(), path.clone(), self.icc().clone());
        tokio::task::spawn_blocking(move || write_cmyk_tiff(&source, &destination, &profile)).await
            .map_err(|_| AppError::new("本地 CMYK 转换任务异常结束。"))??;
        if !frame.matches(&read_frame(host).await?) {
            return Err(AppError::new("CDR 选框已变化，请重新选中原图框。"));
        }
        let image_path = path.to_str().filter(|_| path.is_absolute())
            .ok_or_else(|| AppError::new("本地 CMYK 图像路径无效。"))?;
        let response = host.import_and_powerclip(ImportPowerclipParams {
            target: crate::host_bridge_trait::DocumentContext {
                document_id: frame.document_id.ok_or_else(|| AppError::new("文档已失效。"))?,
                page_index: frame.page_index,
            },
            image_path: image_path.to_owned(),
            target_frame_id: frame.shape_id,
        }).await;
        match response {
            Ok(result) if result.placed && !result.power_clip_id.is_empty() && !result.undo_group_id.is_empty() => {
                self.selection = None;
                Ok(result)
            }
            Ok(_) => {
                self.uncertain_placement = Some(directory);
                Err(AppError::new("边车未确认置入结果，请在 CorelDRAW 检查画布。"))
            }
            Err(error) if matches!(error.code, -32005 | -32006) => {
                self.uncertain_placement = Some(directory);
                Err(AppError::with_code(error.code, "无法确认置入事务结果，请在 CorelDRAW 检查画布。"))
            }
            Err(error) => Err(error.into()),
        }
    }

    pub fn discard(&mut self) {
        self.pending = None;
        self.candidates.clear();
        self.uncertain_placement = None;
        self.artwork = None;
        self.pending_artwork = None;
    }
}

async fn candidate_assets(engine: Engine, response: Response, count: usize) -> AppResult<Vec<DownloadItem>> {
    let assets: Vec<AppResult<Asset>> = if engine == Engine::Jimeng {
        let output: JimengResult = bounded_json(response, 64 * 1024, "即梦回包无效。").await?;
        let origin = output.image_origin;
        output.image_urls.iter().take(count).map(|value| {
            let url = value.as_str().and_then(|value| Url::parse(value).ok())
                .ok_or_else(|| AppError::new("即梦返回的图片地址无效。"))?;
            match origin {
                Some(JimengOrigin::Oss) if approved_jimeng_oss(&url) => Ok(Asset::JimengOss(url)),
                Some(JimengOrigin::Oss) => Err(AppError::new("即梦 OSS 下载地址或签名无效、已过期。")),
                None | Some(JimengOrigin::Cdn) if approved_cdn(&url) => Ok(Asset::Domestic(url)),
                _ => Err(AppError::new("即梦返回的图片不在已配置的下载来源中。")),
            }
        }).collect()
    } else {
        let output: OverseasResult = bounded_json(response, 16 * 1024, "海外生图回包无效。").await?;
        output.images.into_iter().take(count).map(|image| remote_image(image).map(Asset::Overseas)).collect()
    };
    let mut items: Vec<_> = assets.into_iter().map(|asset| match asset {
        Ok(asset) => DownloadItem::Pending { asset, directory: None, source: None, preview: None },
        Err(error) => DownloadItem::Unavailable(unavailable_image(error)),
    }).collect();
    items.resize_with(count, || DownloadItem::Unavailable(unavailable_image(
        AppError::new("网关返回的图像张数不足。"),
    )));
    Ok(items)
}

fn remote_image(value: serde_json::Value) -> AppResult<RemoteImage> {
    let image: RemoteImage = serde_json::from_value(value)
        .map_err(|_| AppError::new("海外网关返回了无效的图像缓存信息。"))?;
    image.validate()?;
    Ok(image)
}

async fn prepare_candidate(
    asset: &Asset, directory: &mut Option<Arc<TempDir>>, source: &mut Option<PathBuf>,
    preview: &mut Option<JoinHandle<AppResult<String>>>, direct: &Client, cdn: &Client,
    staff: Option<&str>, tunnel: Option<&mut Tunnel>,
) -> AppResult<String> {
    if directory.is_none() {
        *directory = Some(image_directory("cdr-image-")?);
    }
    let directory = directory.as_ref().expect("candidate directory");
    if source.is_none() {
        let path = match asset {
            Asset::Domestic(url) => download_domestic(cdn, url, directory.path()).await?,
            Asset::JimengOss(url) => download_jimeng_oss(direct, url, directory.path()).await?,
            Asset::Overseas(image) => {
                let (client, staff) = overseas_download_connection(tunnel, staff)?;
                download_overseas(client, staff, image, directory.path()).await?
            }
        };
        *source = Some(path);
    }
    let task = preview.get_or_insert_with(|| {
        let path = source.as_ref().expect("downloaded image").clone();
        let directory = Arc::clone(directory);
        tokio::task::spawn_blocking(move || {
            let _directory = directory;
            candidate_preview(&path)
        })
    });
    let result = task.await;
    *preview = None;
    result.map_err(|_| AppError::new("本地预览任务异常结束。"))?
        .map_err(|error| retry_bad_image(source, error))
}

fn remember_download_failure(failure: &mut Option<AppError>, error: &AppError) {
    if failure.as_ref().is_none_or(|previous| previous.code == Some(410) && error.code != Some(410))
        || error.code == Some(401)
    {
        *failure = Some(AppError { code: error.code, message: error.message.clone() });
    }
}

fn image_directory(prefix: &str) -> AppResult<Arc<TempDir>> {
    tempfile::Builder::new().prefix(prefix).tempdir().map(Arc::new)
        .map_err(|_| AppError::new("无法创建本地图像工作目录。"))
}

fn overseas_download_connection<'a, 'b>(
    tunnel: Option<&'a mut Tunnel>, staff: Option<&'b str>,
) -> AppResult<(&'a Client, &'b str)> {
    let staff = staff.ok_or_else(|| AppError::new("请先输入店员口令。"))?;
    let tunnel = tunnel.ok_or_else(|| AppError::new("海外隧道未连接，重连后可继续下载。"))?;
    if !tunnel.running() {
        return Err(AppError::new("海外隧道已断开，等待自动重连后继续下载。"));
    }
    Ok((tunnel.client(), staff))
}

fn retry_bad_image(source: &mut Option<PathBuf>, error: AppError) -> AppError {
    if let Some(path) = source.take() {
        let _ = std::fs::remove_file(path);
    }
    AppError::new(&format!("{} 再次点击可重新下载原任务的图像。", error.message))
}

fn unavailable_image(error: AppError) -> AppError {
    AppError::with_code(410, &format!("{} 更改生成参数或重新连接账号可提交新任务，可能产生费用。", error.message))
}

fn generation_unconfirmed() -> AppError {
    AppError::new("服务器可能已接收任务，无法确认结果。同参数重试不会再次提交。更改生成参数或重新连接账号可提交新任务，可能产生费用。")
}

fn rejected_before_generation(status: StatusCode) -> bool {
    matches!(status, StatusCode::UNAUTHORIZED | StatusCode::TOO_MANY_REQUESTS)
}

async fn read_frame(host: &dyn HostBridge) -> AppResult<Frame> {
    let selected = host.inspect_selection(InspectSelectionParams { export_reference_png: false }).await?;
    if selected.document_id.is_none() || selected.shape_id.is_none() || selected.page_index == 0
        || !matches!(selected.object_type, ObjectType::RectFrame | ObjectType::CurveContainer) {
        return Err(AppError::with_code(-32003, "请在 CorelDRAW 选中单个矩形或闭合曲线图框。"));
    }
    if ![selected.center_x_mm, selected.center_y_mm, selected.width_mm, selected.height_mm]
        .into_iter().all(f64::is_finite)
        || selected.width_mm <= 0.0 || selected.height_mm <= 0.0
        || !matches!(selected.closest_aspect_ratio.as_str(),
            "1:1" | "4:3" | "3:4" | "16:9" | "9:16" | "3:2" | "2:3" | "21:9" |
            "1:4" | "4:1" | "1:8" | "8:1")
    {
        return Err(AppError::new("边车返回了无效的毫米尺寸或画幅比。"));
    }
    Ok(Frame {
        center_x_mm: selected.center_x_mm,
        center_y_mm: selected.center_y_mm,
        width_mm: selected.width_mm,
        height_mm: selected.height_mm,
        object_type: selected.object_type,
        aspect_ratio: selected.closest_aspect_ratio,
        shape_id: selected.shape_id,
        document_id: selected.document_id,
        page_index: selected.page_index,
    })
}

fn check_generation_status(response: &reqwest::Response) -> AppResult<()> {
    match response.status() {
        StatusCode::OK => Ok(()),
        StatusCode::UNAUTHORIZED => Err(AppError::staff_rejected()),
        StatusCode::TOO_MANY_REQUESTS => Err(AppError::new("引擎暂时繁忙，请稍后再试。")),
        StatusCode::GATEWAY_TIMEOUT => Err(AppError::new("生图网关超时。")),
        _ => Err(AppError::new("网关未能完成生图，请检查引擎与画幅。")),
    }
}
