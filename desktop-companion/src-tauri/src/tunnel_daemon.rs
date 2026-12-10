use std::{net::{Ipv4Addr, TcpListener}, path::Path, time::Duration};

use aes_gcm::{aead::{Aead, KeyInit, Payload}, Aes256Gcm, Nonce};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use reqwest::{redirect, Client, Proxy, StatusCode, Url};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tokio::{io::AsyncWriteExt, time::{sleep, timeout, Instant}};
use zeroize::{Zeroize, ZeroizeOnDrop, Zeroizing};

use crate::{child_process::SidecarProcess, AppError, AppResult};

pub const OVERSEAS_ORIGIN: &str = "http://127.0.0.1:8000";
pub const LONG_TIMEOUT: Duration = Duration::from_secs(360);
const CONNECT_TIMEOUT: Duration = Duration::from_secs(8);
const BOOTSTRAP_TIMEOUT: Duration = Duration::from_secs(15);
const BOOTSTRAP_LIMIT: usize = 1_999;
const HEADER_SIZE: usize = 33;
const GCM_TAG_SIZE: usize = 16;

pub fn http_builder() -> reqwest::ClientBuilder {
    Client::builder()
        .no_proxy()
        .redirect(redirect::Policy::none())
        .referer(false)
        .connect_timeout(CONNECT_TIMEOUT)
        .timeout(LONG_TIMEOUT)
}

pub fn bootstrap_origin(raw: &str) -> AppResult<Url> {
    let url = Url::parse(raw).map_err(|_| AppError::new("请输入有效的 HTTPS 国内网关地址。"))?;
    if url.scheme() != "https" || url.host().is_none() || url.path() != "/"
        || !url.username().is_empty() || url.password().is_some() || url.query().is_some()
        || url.fragment().is_some() || raw.contains('@')
    {
        return Err(AppError::new("国内网关地址须为 HTTPS 源站地址，可带端口。"));
    }
    Ok(url)
}

pub fn random_token() -> AppResult<Zeroizing<String>> {
    let mut bytes = Zeroizing::new([0u8; 24]);
    getrandom::getrandom(&mut bytes[..]).map_err(|_| AppError::new("系统随机源不可用。"))?;
    // Twenty-four independent random bytes produce exactly 32 base64url characters.
    Ok(Zeroizing::new(URL_SAFE_NO_PAD.encode(&bytes[..])))
}

pub fn valid_staff_token(token: &str) -> bool {
    let mut bytes = Zeroizing::new([0u8; 33]);
    token.len() == 43 && URL_SAFE_NO_PAD.decode_slice(token, &mut bytes[..])
        .is_ok_and(|length| length == 32)
}

#[derive(Deserialize, Zeroize, ZeroizeOnDrop)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct VlessNode {
    server: String,
    port: u16,
    uuid: String,
    public_key: String,
    short_id: String,
    server_name: String,
    fingerprint: String,
    flow: String,
    #[serde(default)]
    spider_x: String,
}

pub struct OpenedSubscription {
    node: VlessNode,
    fingerprint: [u8; 32],
}

#[derive(Deserialize)]
struct Bootstrap {
    payload: String,
}

pub async fn bounded_json<T: DeserializeOwned>(
    mut response: reqwest::Response, limit: usize, failure: &'static str,
) -> AppResult<T> {
    if response.content_length().is_some_and(|length| length > limit as u64) {
        return Err(AppError::new(failure));
    }
    let mut bytes = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| AppError::new(failure))? {
        if chunk.len() > limit - bytes.len() {
            return Err(AppError::new(failure));
        }
        bytes.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&bytes).map_err(|_| AppError::new(failure))
}

pub async fn fetch_subscription(
    direct: &Client, origin: &Url, staff: &str,
) -> AppResult<OpenedSubscription> {
    let url = origin.join("/api/v1/bootstrap").map_err(|_| AppError::new("国内网关地址无效。"))?;
    let response = direct.get(url).bearer_auth(staff).timeout(BOOTSTRAP_TIMEOUT)
        .send().await.map_err(|_| AppError::new("无法连接国内网关。"))?;
    if response.status() == StatusCode::UNAUTHORIZED {
        return Err(AppError::staff_rejected());
    }
    const FAILURE: &str = "国内网关未返回可用订阅。";
    if !response.status().is_success() {
        return Err(AppError::new(FAILURE));
    }
    let Bootstrap { payload } = bounded_json(response, BOOTSTRAP_LIMIT, FAILURE).await?;
    let staff = Zeroizing::new(staff.to_owned());
    tokio::task::spawn_blocking(move || decrypt(&payload, &staff)).await
        .map_err(|_| AppError::new(FAILURE))?
}

fn decrypt(payload: &str, staff: &str) -> AppResult<OpenedSubscription> {
    const FAILURE: &str = "订阅格式无效或身份验证失败。";
    if payload.len() > BOOTSTRAP_LIMIT {
        return Err(AppError::new(FAILURE));
    }
    let envelope = URL_SAFE_NO_PAD.decode(payload).map_err(|_| AppError::new(FAILURE))?;
    if envelope.len() <= HEADER_SIZE + GCM_TAG_SIZE || envelope[0] != 1 {
        return Err(AppError::new(FAILURE));
    }
    let iterations = u32::from_be_bytes([envelope[1], envelope[2], envelope[3], envelope[4]]);
    if !(100_000..=2_000_000).contains(&iterations) {
        return Err(AppError::new(FAILURE));
    }
    let mut key = Zeroizing::new([0u8; 32]);
    pbkdf2::pbkdf2_hmac::<Sha256>(staff.as_bytes(), &envelope[5..21], iterations, &mut key[..]);
    let cipher = Aes256Gcm::new_from_slice(&key[..]).map_err(|_| AppError::new(FAILURE))?;
    let plaintext = Zeroizing::new(cipher.decrypt(
        Nonce::from_slice(&envelope[21..HEADER_SIZE]),
        Payload { msg: &envelope[HEADER_SIZE..], aad: &envelope[..HEADER_SIZE] },
    ).map_err(|_| AppError::new(FAILURE))?);
    let fingerprint = Sha256::digest(&plaintext[..]).into();
    let node: VlessNode = serde_json::from_slice(&plaintext).map_err(|_| AppError::new(FAILURE))?;
    if node.port == 0 || !matches!(node.flow.as_str(), "" | "xtls-rprx-vision") {
        return Err(AppError::new(FAILURE));
    }
    Ok(OpenedSubscription { node, fingerprint })
}

#[derive(Serialize)]
struct SocksUser<'a> {
    user: &'a str,
    pass: &'a str,
}

#[derive(Serialize)]
struct SocksSettings<'a> {
    auth: &'static str,
    users: [SocksUser<'a>; 1],
    udp: bool,
}

#[derive(Serialize)]
struct SocksInbound<'a> {
    listen: &'static str,
    port: u16,
    protocol: &'static str,
    settings: SocksSettings<'a>,
}

#[derive(Serialize)]
struct VlessUser<'a> {
    id: &'a str,
    flow: &'a str,
    encryption: &'static str,
}

#[derive(Serialize)]
struct Vnext<'a> {
    address: &'a str,
    port: u16,
    users: [VlessUser<'a>; 1],
}

#[derive(Serialize)]
struct VlessSettings<'a> {
    vnext: [Vnext<'a>; 1],
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct RealitySettings<'a> {
    server_name: &'a str,
    public_key: &'a str,
    short_id: &'a str,
    fingerprint: &'a str,
    spider_x: &'a str,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct StreamSettings<'a> {
    network: &'static str,
    security: &'static str,
    reality_settings: RealitySettings<'a>,
}

#[derive(Serialize)]
#[serde(untagged)]
enum Outbound<'a> {
    Sink {
        tag: &'static str,
        protocol: &'static str,
    },
    Vless {
        tag: &'static str,
        protocol: &'static str,
        settings: VlessSettings<'a>,
        #[serde(rename = "streamSettings")]
        stream_settings: StreamSettings<'a>,
    },
}

#[derive(Serialize)]
struct XrayConfig<'a> {
    log: serde_json::Value,
    inbounds: [SocksInbound<'a>; 1],
    outbounds: [Outbound<'a>; 2],
    routing: serde_json::Value,
}

fn config_bytes(
    node: &VlessNode, port: u16, user: &str, pass: &str,
) -> AppResult<Zeroizing<Vec<u8>>> {
    let config = XrayConfig {
        log: serde_json::json!({ "loglevel": "none", "access": "none", "error": "none" }),
        inbounds: [SocksInbound {
            listen: "127.0.0.1",
            port,
            protocol: "socks",
            settings: SocksSettings {
                auth: "password",
                users: [SocksUser { user, pass }],
                udp: false,
            },
        }],
        outbounds: [
            Outbound::Sink { tag: "deny", protocol: "blackhole" },
            Outbound::Vless {
                tag: "shop",
                protocol: "vless",
                settings: VlessSettings {
                    vnext: [Vnext {
                        address: &node.server,
                        port: node.port,
                        users: [VlessUser { id: &node.uuid, flow: &node.flow, encryption: "none" }],
                    }],
                },
                stream_settings: StreamSettings {
                    network: "tcp",
                    security: "reality",
                    reality_settings: RealitySettings {
                        server_name: &node.server_name,
                        public_key: &node.public_key,
                        short_id: &node.short_id,
                        fingerprint: &node.fingerprint,
                        spider_x: &node.spider_x,
                    },
                },
            },
        ],
        routing: serde_json::json!({
            "domainStrategy": "AsIs",
            "rules": [
                { "type": "field", "ip": ["127.0.0.1/32"], "port": "8000",
                  "network": "tcp", "outboundTag": "shop" }
            ]
        }),
    };
    let mut bytes = Zeroizing::new(Vec::new());
    serde_json::to_writer(&mut *bytes, &config)
        .map_err(|_| AppError::new("无法构造内存代理配置。"))?;
    Ok(bytes)
}

pub struct Tunnel {
    process: SidecarProcess,
    client: Client,
    fingerprint: [u8; 32],
}

impl Tunnel {
    pub async fn start(executable: &Path, subscription: &OpenedSubscription) -> AppResult<Self> {
        if !executable.is_file() {
            return Err(AppError::new("缺少随应用打包的 Xray。"));
        }
        const START_FAILED: &str = "内嵌 Xray 启动失败。";
        for _ in 0..3 {
            let reservation = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
                .map_err(|_| AppError::new(START_FAILED))?;
            let port = reservation.local_addr().map_err(|_| AppError::new(START_FAILED))?.port();
            let user = random_token()?;
            let pass = random_token()?;
            let bytes = config_bytes(&subscription.node, port, &user, &pass)?;
            // Xray opens its own listener. Retry with newly generated credentials if the port was lost.
            drop(reservation);
            let mut process = SidecarProcess::spawn(executable, &["run", "-config", "stdin:"], false)
                .map_err(|_| AppError::new(START_FAILED))?;
            let mut stdin = process.child.stdin.take().ok_or_else(|| AppError::new(START_FAILED))?;
            timeout(Duration::from_secs(3), stdin.write_all(&bytes)).await
                .map_err(|_| AppError::new(START_FAILED))?
                .map_err(|_| AppError::new(START_FAILED))?;
            drop(stdin); // EOF tells Xray it has received the full configuration.
            drop(bytes);

            if !wait_for_listener(&mut process, port).await {
                continue;
            }
            let proxy = Proxy::all(format!("socks5h://127.0.0.1:{port}"))
                .map_err(|_| AppError::new(START_FAILED))?.basic_auth(&user, &pass);
            let client = http_builder().proxy(proxy).build().map_err(|_| AppError::new(START_FAILED))?;
            let tunnel = Self { process, client, fingerprint: subscription.fingerprint };
            tunnel.health().await?;
            return Ok(tunnel);
        }
        Err(AppError::new(START_FAILED))
    }

    pub async fn health(&self) -> AppResult<()> {
        #[derive(Deserialize)]
        struct Health { status: String }
        const FAILURE: &str = "海外网关未通过隧道健康检查。";
        let response = self.client.get(format!("{OVERSEAS_ORIGIN}/healthz"))
            .timeout(CONNECT_TIMEOUT).send().await.map_err(|_| AppError::new(FAILURE))?;
        if !response.status().is_success() {
            return Err(AppError::new(FAILURE));
        }
        let health: Health = bounded_json(response, 256, FAILURE).await?;
        if health.status != "ok" {
            return Err(AppError::new(FAILURE));
        }
        Ok(())
    }

    pub fn running(&mut self) -> bool {
        self.process.running()
    }

    pub fn same_node(&self, subscription: &OpenedSubscription) -> bool {
        self.fingerprint == subscription.fingerprint
    }

    pub fn client(&self) -> &Client {
        &self.client
    }
}

async fn wait_for_listener(process: &mut SidecarProcess, port: u16) -> bool {
    let deadline = Instant::now() + Duration::from_secs(3);
    while Instant::now() < deadline && process.running() {
        if let Some(pid) = process.child.id() {
            if owns_listener(port, pid) {
                return true;
            }
        }
        sleep(Duration::from_millis(50)).await;
    }
    false
}

#[cfg(not(windows))]
fn owns_listener(_: u16, _: u32) -> bool {
    false
}

#[cfg(windows)]
fn owns_listener(port: u16, pid: u32) -> bool {
    use std::{mem::size_of, ptr};
    use windows_sys::Win32::{
        Foundation::{ERROR_INSUFFICIENT_BUFFER, NO_ERROR},
        NetworkManagement::IpHelper::{
            GetExtendedTcpTable, MIB_TCPROW_OWNER_PID, TCP_TABLE_OWNER_PID_LISTENER,
        },
        Networking::WinSock::AF_INET,
    };

    let mut length = 0u32;
    let family = u32::from(AF_INET);
    let result = unsafe {
        GetExtendedTcpTable(ptr::null_mut(), &mut length, 0, family, TCP_TABLE_OWNER_PID_LISTENER, 0)
    };
    if result != ERROR_INSUFFICIENT_BUFFER || length < size_of::<u32>() as u32 || length > 1024 * 1024 {
        return false;
    }
    let mut buffer = vec![0u32; (length as usize).div_ceil(size_of::<u32>())];
    let result = unsafe {
        GetExtendedTcpTable(buffer.as_mut_ptr().cast(), &mut length, 0, family, TCP_TABLE_OWNER_PID_LISTENER, 0)
    };
    let count = buffer[0] as usize;
    let bytes = (length as usize).min(buffer.len() * size_of::<u32>());
    if result != NO_ERROR || count == 0
        || count > bytes.saturating_sub(size_of::<u32>()) / size_of::<MIB_TCPROW_OWNER_PID>()
    {
        return false;
    }
    // The DWORD count is immediately followed by DWORD-aligned MIB_TCPROW_OWNER_PID records.
    let rows = unsafe {
        std::slice::from_raw_parts(buffer.as_ptr().add(1).cast::<MIB_TCPROW_OWNER_PID>(), count)
    };
    rows.iter().any(|row| {
        row.dwOwningPid == pid
            && row.dwLocalAddr.to_ne_bytes() == Ipv4Addr::LOCALHOST.octets()
            && u16::from_be(row.dwLocalPort as u16) == port
    })
}
