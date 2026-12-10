use std::{path::PathBuf, time::Duration};

use reqwest::{redirect, Client, StatusCode, Url};
use serde::{Deserialize, Serialize};
use tempfile::TempDir;
use tokio::time::Instant;
use zeroize::Zeroizing;

use crate::{
    credentials::save_staff_hash,
    host_bridge_trait::{HostBridge, ImportPowerclipParams, InspectSelectionParams, ObjectType, PowerclipResult},
    prepress::{validate_icc, write_cmyk_tiff},
    range_downloader::{approved_cdn, download_domestic, download_overseas, RemoteImage},
    tunnel_daemon::{
        bootstrap_origin, bounded_json, fetch_subscription, http_builder, valid_staff_token, Tunnel,
        LONG_TIMEOUT, OVERSEAS_ORIGIN,
    },
    AppError, AppResult,
};

const REFRESH_INTERVAL: Duration = Duration::from_secs(300);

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
}

impl Frame {
    fn matches(&self, other: &Self) -> bool {
        self.object_type == other.object_type
            && self.aspect_ratio == other.aspect_ratio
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

#[derive(Clone, Copy, Deserialize)]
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
    image_urls: Vec<String>,
}

#[derive(Deserialize)]
struct OverseasResult {
    images: Vec<RemoteImage>,
}

enum Asset {
    Domestic(Url),
    Overseas(RemoteImage),
}

struct Job {
    asset: Asset,
    frame: Frame,
    directory: TempDir,
    source: Option<PathBuf>,
    stage: JobStage,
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
    job: Option<Job>,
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
            job: None,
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
            if self.job.is_some() {
                return Err(AppError::new("请先处理当前图像，再切换订阅网关。"));
            }
            self.sign_out();
        }
        if self.icc_override != path {
            if let Some(job) = self.job.as_mut() {
                if matches!(job.stage, JobStage::Ready) {
                    job.stage = JobStage::Download;
                }
            }
        }
        self.bootstrap_override = origin;
        self.icc_override = path;
        Ok(())
    }

    pub fn snapshot(&self) -> Status {
        Status {
            connection: self.connection,
            job: self.job.as_ref().map_or(JobStage::None, |job| job.stage),
        }
    }

    pub fn sign_out(&mut self) {
        self.staff = None;
        self.tunnel = None;
        self.selection = None;
        self.job = None;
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
        &mut self, host: &dyn HostBridge, mode: Mode, engine: Engine, prompt: String,
    ) -> AppResult<Frame> {
        if self.job.is_some() {
            return Err(AppError::new("请先处理当前图像。"));
        }
        let prompt = prompt.trim();
        if prompt.is_empty() || prompt.chars().count() > 2000 || prompt.contains('\0') {
            return Err(AppError::new("描述须为 1 至 2000 字。"));
        }
        let expected = self.selection.as_ref()
            .ok_or_else(|| AppError::new("请先读取 CorelDRAW 选框。"))?;
        let frame = read_frame(host).await?;
        if !expected.matches(&frame) {
            self.selection = None;
            return Err(AppError::new("CDR 选框已变化，请重新读取。"));
        }
        let engine = engine.route(mode, &frame.aspect_ratio)?;
        let staff = self.staff.as_ref().ok_or_else(|| AppError::new("请先输入店员口令。"))?;
        let profile = self.icc().clone();
        tokio::task::spawn_blocking(move || validate_icc(&profile)).await
            .map_err(|_| AppError::new("无法验证 ICC 配置。"))??;

        let directory = tempfile::Builder::new().prefix("cdr-image-").tempdir()
            .map_err(|_| AppError::new("无法创建本地图像工作目录。"))?;
        let aspect = &frame.aspect_ratio;
        let asset = match engine {
            Engine::Jimeng => {
                let url = self.origin()?.join("/api/v1/jimeng/generate")
                    .map_err(|_| AppError::new("国内网关地址无效。"))?;
                let response = self.direct.post(url).bearer_auth(staff.as_str())
                    .json(&serde_json::json!({ "prompt": prompt, "aspect_ratio": aspect }))
                    .send().await.map_err(|_| AppError::new("无法连接即梦网关。"))?;
                check_generation_status(&response)?;
                let output: JimengResult = bounded_json(response, 64 * 1024, "即梦回包无效。").await?;
                let first = output.image_urls.first().and_then(|value| Url::parse(value).ok())
                    .filter(approved_cdn).ok_or_else(|| AppError::new("即梦未返回可用 CDN 图像。"))?;
                Asset::Domestic(first)
            }
            Engine::Codex | Engine::Nanobanana => {
                let tunnel = self.tunnel.as_mut()
                    .ok_or_else(|| AppError::new("海外隧道未连接。"))?;
                if !tunnel.running() {
                    return Err(AppError::new("海外隧道已断开，等待自动重连。"));
                }
                let channel = if matches!(engine, Engine::Codex) { "codex" } else { "nanobanana" };
                let response = tunnel.client().post(format!("{OVERSEAS_ORIGIN}/api/v1/generate"))
                    .timeout(LONG_TIMEOUT).bearer_auth(staff.as_str())
                    .json(&serde_json::json!({
                        "channel": channel, "operation": "generate", "prompt": prompt, "aspect_ratio": aspect,
                    }))
                    .send().await.map_err(|_| AppError::new("无法通过隧道连接海外生图网关。"))?;
                check_generation_status(&response)?;
                let output: OverseasResult = bounded_json(response, 16 * 1024, "海外生图回包无效。").await?;
                let image = output.images.into_iter().next()
                    .ok_or_else(|| AppError::new("海外网关未返回图像。"))?;
                image.validate()?;
                Asset::Overseas(image)
            }
            Engine::Auto => unreachable!("route selected a concrete engine"),
        };
        self.job = Some(Job { asset, frame: frame.clone(), directory, source: None, stage: JobStage::Download });
        Ok(frame)
    }

    pub async fn prepare(&mut self) -> AppResult<()> {
        let profile = self.icc().clone();
        let job = self.job.as_mut().ok_or_else(|| AppError::new("没有待下载的图像。"))?;
        if !matches!(job.stage, JobStage::Download) {
            return Err(AppError::new("当前图像无需下载。"));
        }
        let directory = job.directory.path();
        if job.source.is_none() {
            let path = match &job.asset {
                Asset::Domestic(url) => download_domestic(&self.cdn, url, directory).await?,
                Asset::Overseas(image) => {
                    let staff = self.staff.as_ref().ok_or_else(|| AppError::new("请先输入店员口令。"))?;
                    let tunnel = self.tunnel.as_mut().ok_or_else(|| AppError::new("海外隧道未连接。"))?;
                    if !tunnel.running() {
                        return Err(AppError::new("海外隧道已断开，等待自动重连后继续下载。"));
                    }
                    download_overseas(tunnel.client(), staff, image, directory).await?
                }
            };
            job.source = Some(path);
        }
        let source = job.source.clone().ok_or_else(|| AppError::new("本地原图不可用。"))?;
        let output = directory.join("print.tif");
        tokio::task::spawn_blocking(move || write_cmyk_tiff(&source, &output, &profile)).await
            .map_err(|_| AppError::new("本地 CMYK 转换任务异常结束。"))??;
        job.stage = JobStage::Ready;
        Ok(())
    }

    pub async fn place(&mut self, host: &dyn HostBridge) -> AppResult<PowerclipResult> {
        let job = self.job.as_mut().ok_or_else(|| AppError::new("没有待置入的图像。"))?;
        if !matches!(job.stage, JobStage::Ready) {
            return Err(AppError::new("当前图像无法置入。"));
        }
        let current = read_frame(host).await?;
        if !job.frame.matches(&current) {
            return Err(AppError::new("CDR 选框已变化，请重新选中原图框。"));
        }
        let path = job.directory.path().join("print.tif");
        let image_path = path.to_str().filter(|_| path.is_absolute())
            .ok_or_else(|| AppError::new("本地 CMYK 图像路径无效。"))?;
        let response = host.import_and_powerclip(ImportPowerclipParams {
            image_path: image_path.to_owned(),
            target_frame_id: None,
        }).await;
        match response {
            Ok(result) if result.placed && !result.power_clip_id.is_empty() && !result.undo_group_id.is_empty() => {
                self.job = None;
                self.selection = None;
                Ok(result)
            }
            Ok(_) => {
                job.stage = JobStage::Uncertain;
                Err(AppError::new("边车未确认置入结果，请在 CorelDRAW 检查画布。"))
            }
            Err(error) if matches!(error.code, -32005 | -32006) => {
                job.stage = JobStage::Uncertain;
                Err(AppError::with_code(error.code, "无法确认置入事务结果，请在 CorelDRAW 检查画布。"))
            }
            Err(error) => Err(error.into()),
        }
    }

    pub fn discard(&mut self) {
        self.job = None;
    }
}

async fn read_frame(host: &dyn HostBridge) -> AppResult<Frame> {
    let selected = host.inspect_selection(InspectSelectionParams { export_reference_png: false }).await?;
    if !matches!(selected.object_type, ObjectType::RectFrame | ObjectType::CurveContainer) {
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
