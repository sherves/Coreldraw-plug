use std::{io, path::{Path, PathBuf}, sync::Arc, time::Duration};

use reqwest::{
    header::{ACCEPT_ENCODING, AUTHORIZATION, CONTENT_ENCODING, CONTENT_LENGTH, CONTENT_RANGE, CONTENT_TYPE, RANGE},
    Client, Response, StatusCode, Url,
};
use serde::Deserialize;
use tokio::{
    fs::{self, File, OpenOptions},
    io::AsyncWriteExt,
    task::JoinSet,
    time::{sleep_until, timeout_at, Instant},
};

use crate::{tunnel_daemon::{LONG_TIMEOUT, OVERSEAS_ORIGIN}, AppError, AppResult};

const WORKERS: u64 = 4;
const MAX_IMAGE_BYTES: u64 = 128 * 1024 * 1024;
const READ_STALL: Duration = Duration::from_secs(12);

#[derive(Clone, Deserialize)]
pub struct RemoteImage {
    cache_id: String,
    download_url: String,
    size: u64,
    content_type: String,
}

impl RemoteImage {
    pub fn validate(&self) -> AppResult<()> {
        if self.cache_id.len() != 32
            || !self.cache_id.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
            || self.download_url != format!("/api/v1/download/{}", self.cache_id)
            || !(1..=MAX_IMAGE_BYTES).contains(&self.size)
            || !supported_media(&self.content_type)
        {
            return Err(AppError::new("海外网关返回了无效的图像缓存信息。"));
        }
        Ok(())
    }
}

struct Download {
    client: Client,
    auth: reqwest::header::HeaderValue,
    image: RemoteImage,
    deadline: Instant,
}

#[derive(Clone, Copy)]
struct Part {
    first: u64,
    end: u64, // Exclusive, even for the last segment.
}

impl Part {
    fn len(self) -> u64 {
        self.end - self.first
    }
}

pub async fn download_overseas(
    client: &Client, staff: &str, image: &RemoteImage, directory: &Path,
) -> AppResult<PathBuf> {
    image.validate()?;
    let mut auth = reqwest::header::HeaderValue::from_str(&format!("Bearer {staff}"))
        .map_err(|_| AppError::staff_rejected())?;
    auth.set_sensitive(true);
    let download = Arc::new(Download {
        client: client.clone(),
        auth,
        image: image.clone(),
        deadline: Instant::now() + LONG_TIMEOUT,
    });
    let mut workers = JoinSet::new();
    let mut parts = Vec::new();
    for index in 0..WORKERS {
        let part = Part {
            first: image.size * index / WORKERS,
            end: image.size * (index + 1) / WORKERS,
        };
        if part.len() == 0 {
            continue;
        }
        let path = directory.join(format!("range-{index}.part"));
        parts.push((path.clone(), part));
        let download = Arc::clone(&download);
        workers.spawn(async move { download.part(part, &path).await });
    }

    // Drain every worker before returning so a retry can safely reuse the part files.
    let mut failure = None;
    while let Some(worker) = workers.join_next().await {
        let result = worker.unwrap_or_else(|_| Err(AppError::new("下载任务异常结束。")));
        if let Err(error) = result {
            if failure.is_none() || error.code == Some(401) {
                failure = Some(error);
            }
        }
    }
    if let Some(error) = failure {
        return Err(error);
    }

    let staged = directory.join("image.assembling");
    let mut output = File::create(&staged).await.map_err(disk_error)?;
    for (path, part) in parts {
        let mut input = File::open(path).await.map_err(disk_error)?;
        if tokio::io::copy(&mut input, &mut output).await.map_err(disk_error)? != part.len() {
            return Err(AppError::new("下载分段长度不一致。"));
        }
    }
    output.flush().await.map_err(disk_error)?;
    drop(output);
    let complete = directory.join("image.bin");
    fs::rename(staged, &complete).await.map_err(disk_error)?;
    for index in 0..WORKERS {
        let _ = fs::remove_file(directory.join(format!("range-{index}.part"))).await;
    }
    Ok(complete)
}

impl Download {
    async fn part(&self, part: Part, path: &Path) -> AppResult<()> {
        let mut received = match fs::metadata(path).await {
            Ok(metadata) => metadata.len(),
            Err(error) if error.kind() == io::ErrorKind::NotFound => 0,
            Err(error) => return Err(disk_error(error)),
        };
        if received > part.len() {
            return Err(AppError::new("本地下载分段长度无效。"));
        }
        let mut delay = Duration::from_secs(1);
        while received < part.len() {
            if Instant::now() >= self.deadline {
                return Err(AppError::new("下载超过 360 秒，可继续下载已有分段。"));
            }
            let first = part.first + received;
            let end_inclusive = part.end - 1;
            let request = self.client
                .get(format!("{OVERSEAS_ORIGIN}{}", self.image.download_url))
                .header(AUTHORIZATION, self.auth.clone())
                .header(ACCEPT_ENCODING, "identity")
                .header(RANGE, format!("bytes={first}-{end_inclusive}"))
                .send();
            if let Ok(Ok(mut response)) = timeout_at(self.read_deadline(), request).await {
                let status = response.status();
                if status != StatusCode::TOO_MANY_REQUESTS && !status.is_server_error() {
                    self.validate_response(&response, first, end_inclusive)?;
                    let mut output = OpenOptions::new().create(true).append(true).open(path)
                        .await.map_err(disk_error)?;
                    while let Ok(Ok(Some(chunk))) = timeout_at(self.read_deadline(), response.chunk()).await {
                        if chunk.len() as u64 > part.len() - received {
                            return Err(AppError::new("响应超出请求的字节范围。"));
                        }
                        output.write_all(&chunk).await.map_err(disk_error)?;
                        received += chunk.len() as u64;
                    }
                    output.flush().await.map_err(disk_error)?;
                    if received == part.len() {
                        return Ok(());
                    }
                }
            }
            sleep_until(self.deadline.min(Instant::now() + delay)).await;
            delay = (delay * 2).min(Duration::from_secs(8));
        }
        Ok(())
    }

    fn read_deadline(&self) -> Instant {
        self.deadline.min(Instant::now() + READ_STALL)
    }

    fn validate_response(&self, response: &Response, first: u64, end: u64) -> AppResult<()> {
        let status = response.status();
        if status == StatusCode::UNAUTHORIZED {
            return Err(AppError::staff_rejected());
        }
        if status == StatusCode::NOT_FOUND {
            return Err(AppError::new("海外图像缓存已失效，请重新生成。"));
        }
        let expected_range = format!("bytes {first}-{end}/{}", self.image.size);
        let headers = response.headers();
        let length = headers.get(CONTENT_LENGTH).and_then(|value| value.to_str().ok())
            .and_then(|value| value.parse::<u64>().ok());
        if status != StatusCode::PARTIAL_CONTENT
            || headers.get(CONTENT_RANGE).and_then(|value| value.to_str().ok()) != Some(expected_range.as_str())
            || length != Some(end - first + 1)
            || media(response) != Some(self.image.content_type.as_str())
            || !identity_encoding(response)
        {
            return Err(AppError::new("海外网关返回的 Range 响应与请求不符。"));
        }
        Ok(())
    }
}

pub fn approved_cdn(url: &Url) -> bool {
    url.scheme() == "https" && url.username().is_empty() && url.password().is_none()
        && url.port_or_known_default() == Some(443)
        && url.host_str().is_some_and(|host| host == "byteimg.com" || host.ends_with(".byteimg.com"))
        && !url.path().trim_matches('/').is_empty()
}

pub async fn download_domestic(client: &Client, url: &Url, directory: &Path) -> AppResult<PathBuf> {
    download_direct(client, url, directory, approved_cdn).await
}

pub fn approved_jimeng_oss(url: &Url) -> bool {
    let Some(bucket_host) = option_env!("CDR_JIMENG_OSS_HOST") else { return false };
    let Some((bucket, endpoint)) = bucket_host.split_once('.') else { return false };
    let Some(region) = endpoint.strip_prefix("oss-cn-").and_then(|host| host.strip_suffix(".aliyuncs.com"))
        else { return false };
    !bucket.is_empty() && !region.is_empty() && !region.ends_with("-internal")
        && url.scheme() == "https" && url.host_str() == Some(bucket_host)
        && url.username().is_empty() && url.password().is_none() && url.port_or_known_default() == Some(443)
        && !url.path().trim_matches('/').is_empty() && url.query().is_some_and(|query| !query.is_empty())
        && url.fragment().is_none()
}

pub async fn download_direct(
    client: &Client, url: &Url, directory: &Path, approved: fn(&Url) -> bool,
) -> AppResult<PathBuf> {
    const FAILURE: &str = "无法从已配置的来源下载即梦图像。";
    if !approved(url) {
        return Err(AppError::new(FAILURE));
    }
    let mut response = client.get(url.clone()).header(ACCEPT_ENCODING, "identity")
        .send().await.map_err(|_| AppError::new(FAILURE))?;
    if response.status() != StatusCode::OK
        || !approved(response.url())
        || !media(&response).is_some_and(supported_media)
        || !identity_encoding(&response)
        || response.content_length().is_some_and(|length| length > MAX_IMAGE_BYTES)
    {
        return Err(AppError::new(FAILURE));
    }
    let expected_length = response.content_length();
    let staged = directory.join("image.assembling");
    let mut output = File::create(&staged).await.map_err(disk_error)?;
    let mut length = 0;
    while let Some(chunk) = response.chunk().await.map_err(|_| AppError::new(FAILURE))? {
        length += chunk.len() as u64;
        if length > MAX_IMAGE_BYTES {
            return Err(AppError::new("即梦图像超出本地大小上限。"));
        }
        output.write_all(&chunk).await.map_err(disk_error)?;
    }
    if length == 0 || expected_length.is_some_and(|expected| expected != length) {
        return Err(AppError::new(FAILURE));
    }
    output.flush().await.map_err(disk_error)?;
    drop(output);
    let complete = directory.join("image.bin");
    fs::rename(staged, &complete).await.map_err(disk_error)?;
    Ok(complete)
}

fn media(response: &Response) -> Option<&str> {
    response.headers().get(CONTENT_TYPE)?.to_str().ok()?.split(';').next().map(str::trim)
}

fn supported_media(media: &str) -> bool {
    matches!(media, "image/png" | "image/jpeg" | "image/webp")
}

fn identity_encoding(response: &Response) -> bool {
    response.headers().get(CONTENT_ENCODING)
        .is_none_or(|encoding| encoding.as_bytes().eq_ignore_ascii_case(b"identity"))
}

fn disk_error(_: io::Error) -> AppError {
    AppError::new("无法读写本地图像工作目录。")
}
