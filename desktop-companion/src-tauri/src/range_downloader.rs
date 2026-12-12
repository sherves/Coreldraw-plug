use std::{
    collections::HashMap,
    fs::{self, File, OpenOptions},
    future::{poll_fn, Future},
    io::{self, Read, Write},
    path::{Path, PathBuf},
    task::Poll,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use reqwest::{
    header::{ACCEPT_ENCODING, AUTHORIZATION, CONTENT_ENCODING, CONTENT_LENGTH, CONTENT_RANGE, CONTENT_TYPE, RANGE},
    Client, Response, StatusCode, Url,
};
use serde::Deserialize;
use tokio::time::{sleep_until, timeout_at, Instant};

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
    let download = Download {
        client: client.clone(),
        auth,
        image: image.clone(),
        deadline: Instant::now() + LONG_TIMEOUT,
    };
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
        parts.push((path, part));
    }

    {
        // Keep all four transfers in this future. An error or cancellation drops the other
        // transfers before a retry can open their part files.
        let mut workers: Vec<_> = parts.iter().map(|(path, part)| {
            Some(Box::pin(download.part(*part, path)))
        }).collect();
        poll_fn(|cx| {
            for worker in &mut workers {
                if let Some(future) = worker {
                    match future.as_mut().poll(cx) {
                        Poll::Ready(Ok(())) => *worker = None,
                        Poll::Ready(Err(error)) => return Poll::Ready(Err(error)),
                        Poll::Pending => {}
                    }
                }
            }
            if workers.iter().all(Option::is_none) { Poll::Ready(Ok(())) } else { Poll::Pending }
        }).await?;
    }

    let (staged, mut output) = StagedImage::create(directory)?;
    let mut buffer = vec![0; 256 * 1024];
    for (path, part) in &parts {
        let mut input = File::open(path).map_err(disk_error)?;
        let mut copied = 0;
        loop {
            let length = input.read(&mut buffer).map_err(disk_error)?;
            if length == 0 { break; }
            copied += length as u64;
            output.write_all(&buffer[..length]).map_err(disk_error)?;
            tokio::task::yield_now().await;
        }
        if copied != part.len() {
            return Err(AppError::new("下载分段长度不一致。"));
        }
    }
    drop(output);
    let complete = staged.publish(directory)?;
    for (path, _) in parts {
        let _ = fs::remove_file(path);
    }
    Ok(complete)
}

impl Download {
    async fn part(&self, part: Part, path: &Path) -> AppResult<()> {
        let mut received = match fs::metadata(path) {
            Ok(metadata) => metadata.len(),
            Err(error) if error.kind() == io::ErrorKind::NotFound => 0,
            Err(error) => return Err(disk_error(error)),
        };
        if received > part.len() {
            fs::remove_file(path).map_err(disk_error)?;
            received = 0;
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
                    // Synchronous writes leave a committed prefix even if the HTTP future is dropped.
                    let mut output = OpenOptions::new().create(true).append(true).open(path)
                        .map_err(disk_error)?;
                    while let Ok(Ok(Some(chunk))) = timeout_at(self.read_deadline(), response.chunk()).await {
                        if chunk.len() as u64 > part.len() - received {
                            return Err(AppError::new("响应超出请求的字节范围。"));
                        }
                        output.write_all(&chunk).map_err(disk_error)?;
                        received += chunk.len() as u64;
                    }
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
        if matches!(status, StatusCode::NOT_FOUND | StatusCode::GONE) {
            return Err(AppError::with_code(410, "海外图像缓存已失效。"));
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
        && !url.path().trim_matches('/').is_empty() && url.fragment().is_none()
        && url.as_str().len() <= 4096
        && SystemTime::now().duration_since(UNIX_EPOCH).ok().is_some_and(|now| {
            valid_oss_signature(url, now.as_secs())
        })
}

fn valid_oss_signature(url: &Url, now: u64) -> bool {
    let mut fields = HashMap::new();
    for (key, value) in url.query_pairs() {
        if !matches!(key.as_ref(), "x-oss-signature-version" | "x-oss-credential" | "x-oss-date"
            | "x-oss-expires" | "x-oss-signature" | "x-oss-security-token" | "x-oss-additional-headers")
            || value.is_empty() || fields.insert(key, value).is_some()
        {
            return false;
        }
    }
    let field = |key: &str| fields.get(key).map(|value| value.as_ref());
    let signed_at = field("x-oss-date").and_then(oss_signing_time);
    let ttl = field("x-oss-expires").and_then(|value| {
        if value.len() > 3 || value.starts_with('0') || !value.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        value.parse::<u64>().ok()
    });
    field("x-oss-signature-version") == Some("OSS4-HMAC-SHA256")
        && fields.contains_key("x-oss-credential")
        && field("x-oss-signature").is_some_and(|value| value.len() == 64
            && value.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)))
        && field("x-oss-additional-headers").is_none_or(|value| value == "host")
        && signed_at.zip(ttl).is_some_and(|(signed_at, ttl)| {
            (1..=600).contains(&ttl) && signed_at <= now + 30 && now < signed_at + ttl
        })
}

fn oss_signing_time(value: &str) -> Option<u64> {
    let bytes = value.as_bytes();
    if bytes.len() != 16 || bytes[8] != b'T' || bytes[15] != b'Z'
        || !bytes[..8].iter().chain(&bytes[9..15]).all(u8::is_ascii_digit)
    {
        return None;
    }
    let year: u64 = value[..4].parse().ok()?;
    let month: usize = value[4..6].parse().ok()?;
    let day: u64 = value[6..8].parse().ok()?;
    let hour: u64 = value[9..11].parse().ok()?;
    let minute: u64 = value[11..13].parse().ok()?;
    let second: u64 = value[13..15].parse().ok()?;
    if year < 1970 || !(1..=12).contains(&month) || hour > 23 || minute > 59 || second > 59 {
        return None;
    }
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let month_lengths = [31, if leap { 29 } else { 28 }, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    if !(1..=month_lengths[month - 1]).contains(&day) { return None; }
    let days_before_year = |year: u64| {
        let previous = year - 1;
        previous * 365 + previous / 4 - previous / 100 + previous / 400
    };
    let days = days_before_year(year) - days_before_year(1970)
        + month_lengths[..month - 1].iter().sum::<u64>() + day - 1;
    Some(days * 86_400 + hour * 3600 + minute * 60 + second)
}

pub async fn download_jimeng_oss(client: &Client, url: &Url, directory: &Path) -> AppResult<PathBuf> {
    if !approved_jimeng_oss(url) {
        return Err(AppError::with_code(410, "即梦 OSS 下载签名无效或已过期。"));
    }
    match download_direct(client, url, directory, approved_jimeng_oss).await {
        Err(error) if error.code == Some(403) => {
            Err(AppError::with_code(410, "即梦 OSS 已拒绝此下载签名。"))
        }
        result => result,
    }
}

pub async fn download_direct(
    client: &Client, url: &Url, directory: &Path, approved: fn(&Url) -> bool,
) -> AppResult<PathBuf> {
    const FAILURE: &str = "无法从已配置的来源下载即梦图像。";
    if !approved(url) {
        return Err(AppError::new(FAILURE));
    }
    let deadline = Instant::now() + LONG_TIMEOUT;
    let request = client.get(url.clone()).header(ACCEPT_ENCODING, "identity").send();
    let mut response = timeout_at(transfer_read_deadline(deadline), request).await
        .map_err(|_| AppError::new(FAILURE))?.map_err(|_| AppError::new(FAILURE))?;
    if response.url() != url && !approved(response.url()) {
        return Err(AppError::new(FAILURE));
    }
    match response.status() {
        StatusCode::NOT_FOUND | StatusCode::GONE => {
            return Err(AppError::with_code(410, "即梦图像下载链接已失效。"));
        }
        StatusCode::FORBIDDEN => return Err(AppError::with_code(403, FAILURE)),
        _ => {}
    }
    if response.status() != StatusCode::OK
        || !media(&response).is_some_and(supported_media)
        || !identity_encoding(&response)
        || response.content_length().is_some_and(|length| length > MAX_IMAGE_BYTES)
    {
        return Err(AppError::new(FAILURE));
    }
    let expected_length = response.content_length();
    let (staged, mut output) = StagedImage::create(directory)?;
    let mut length = 0;
    while let Some(chunk) = timeout_at(transfer_read_deadline(deadline), response.chunk()).await
        .map_err(|_| AppError::new(FAILURE))?.map_err(|_| AppError::new(FAILURE))?
    {
        length += chunk.len() as u64;
        if length > MAX_IMAGE_BYTES {
            return Err(AppError::new("即梦图像超出本地大小上限。"));
        }
        output.write_all(&chunk).map_err(disk_error)?;
    }
    if length == 0 || expected_length.is_some_and(|expected| expected != length) {
        return Err(AppError::new(FAILURE));
    }
    drop(output);
    staged.publish(directory)
}

fn transfer_read_deadline(deadline: Instant) -> Instant {
    deadline.min(Instant::now() + READ_STALL)
}

struct StagedImage(PathBuf);

impl StagedImage {
    fn create(directory: &Path) -> AppResult<(Self, File)> {
        let path = directory.join("image.assembling");
        let file = OpenOptions::new().write(true).create_new(true).open(&path).map_err(disk_error)?;
        Ok((Self(path), file))
    }

    fn publish(&self, directory: &Path) -> AppResult<PathBuf> {
        let complete = directory.join("image.bin");
        fs::rename(&self.0, &complete).map_err(disk_error)?;
        Ok(complete)
    }
}

impl Drop for StagedImage {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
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

#[cfg(test)]
mod tests {
    use super::{oss_signing_time, valid_oss_signature, Url};

    #[test]
    fn oss_signature_requires_fields_and_a_live_short_lifetime() {
        let date = "20240229T120000Z";
        let now = oss_signing_time(date).unwrap();
        let query = format!(
            "x-oss-signature-version=OSS4-HMAC-SHA256&x-oss-date={date}&x-oss-credential=fixture%2Fscope&x-oss-expires=600&x-oss-signature={}",
            "a".repeat(64),
        );
        let url = |query: &str| Url::parse(&format!("https://fixture.invalid/file.png?{query}")).unwrap();
        assert!(valid_oss_signature(&url(&query), now - 30));
        assert!(valid_oss_signature(&url(&query), now + 599));
        assert!(!valid_oss_signature(&url(&query), now - 31));
        assert!(!valid_oss_signature(&url(&query), now + 600));
        assert!(!valid_oss_signature(&url(&query.replace("=600", "=601")), now));
        assert!(!valid_oss_signature(&url(&format!("{query}&x-oss-expires=10")), now));
        assert!(!valid_oss_signature(&url("foo=bar"), now));
    }

    #[test]
    fn oss_timestamp_handles_utc_calendar_boundaries() {
        assert_eq!(oss_signing_time("19700101T000000Z"), Some(0));
        assert_eq!(oss_signing_time("20240229T120000Z"), Some(1_709_208_000));
        assert_eq!(oss_signing_time("21000229T000000Z"), None);
        assert_eq!(oss_signing_time("20240229T240000Z"), None);
    }
}
