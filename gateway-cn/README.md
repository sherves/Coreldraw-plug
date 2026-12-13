# gateway-cn 国内网关

网关只处理订阅、任务提示词、积分和 URL 文本。门店直拉私有 OSS。需要参考图时只接受 `ref.has_face` 元数据，由客户端提示用户选择海外 Nano Banana 3。

## 部署

国内网关使用 Python 3.12+。网关进程只调用 CLI 查询积分。`dreamina-canvas` 1.5.2 的生成、下载由同地域隔离任务承担，可与网关共用成都 ECS。

```sh
cd gateway-cn
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
umask 077
cp config.example.json config.json
chmod 600 config.json
```

管理员密码使用可打印的 ASCII 字符，将 Argon2id 哈希写入 `admin_password_hash`。以下命令在终端隐藏密码输入：

```sh
.venv/bin/python -c 'from argon2 import PasswordHasher; from getpass import getpass; print(PasswordHasher().hash(getpass("管理员密码: ")))'
```

每个店员口令使用 32 个随机字节的无填充 Base64url 表示。将第一行仅交给店员，将第二行加入服务端配置的 `staff_token_sha256` 列表：

```sh
.venv/bin/python -c 'import hashlib, secrets; token = secrets.token_urlsafe(32); print(token); print(hashlib.sha256(token.encode("ascii")).hexdigest())'
```

- 将 `shop_uuid` 改为海外服务端强制回环路由的门店专用 UUID。订阅源可以是 `{"inline":"…"}` 或 `{"url":"https://…"}`。HTTPS 源主机名须逐个加入 `subscription_hosts`，且上游须提供 UTF-8 文本、YAML 或 JSON。网关拒绝重定向。订阅解析支持 VLESS URI 列表、Base64 编码 URI 列表和 Clash 的 `proxies` 条目。匹配的门店节点使用 VLESS + REALITY over TCP。
- `dreamina_executable`、`dreamina_credit_args` 指定本地只读积分命令。历史 `dreamina_generate_args` 为配置兼容保留，生成请求不再使用它。积分可查并不代表独立执行器就绪。
- 配置文件和所在目录须允许服务账号原子替换。管理操作只写入店员口令摘要及服务器配置。运行一个 Uvicorn 工作进程，使口令替换在更新成功后立即对全部请求生效。已发出的加密载荷可由原持有人解密。如需让已拿到的节点参数失效，在海外端轮换门店专用 UUID，再更新本机的对应配置。

```sh
GATEWAY_CN_CONFIG="$PWD/config.json" .venv/bin/python -m uvicorn app.main:create_app \
  --factory --host 127.0.0.1 --port 8001 --workers 1
```

前置反代负责公网 HTTPS，Uvicorn 监听 `127.0.0.1:8001`。反代示例用 Nginx，将证书和域名替换为部署值。反代超时应覆盖配置的 CLI 超时及预期排队时间。访问日志省略授权头。

```nginx
server {
    listen 443 ssl;
    server_name gateway-cn.example.com;
    ssl_certificate     /path/to/fullchain.pem;
    ssl_certificate_key /path/to/privkey.pem;

    client_max_body_size 128k;
    proxy_read_timeout 600s;
    proxy_http_version 1.1;
    proxy_request_buffering off;

    location /api/v1/ {
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_pass http://127.0.0.1:8001;
    }

    location = /api/v1/jimeng/generate {
        client_max_body_size 24k;
        if ($content_type !~* "^application/json([[:space:]]*;|$)") {
            return 415;
        }
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_pass http://127.0.0.1:8001;
    }
}
```

## API

所有请求使用 `Authorization: Bearer <口令>`。店员端点使用店员口令，管理端点使用管理员密码。带请求体的端点使用 UTF-8 JSON。

| 路由 | 权限 | 请求与响应 |
| --- | --- | --- |
| `GET /api/v1/bootstrap` | 店员 | `200 {"payload":"…"}`。编码载荷和整个 JSON 响应均严格小于 2,000 字节。 |
| `GET /api/v1/capabilities` | 店员 | `jimeng.enabled` 表示 OSS 转发配置和服务口令已就位，不做实时扣费探测。 |
| `GET /api/v1/jimeng/models` | 店员 | 查询 2K 图片目录、默认模型、每款支持的张数及提示词长度。 |
| `POST /api/v1/jimeng/quote` | 店员 | 文生图参数加 `model`，只保存草稿和报价。整批上限 `max_credits` 与一次性 `quote_id` 需随原请求传入生成接口。详见 [V5](../docs/deployments/jimeng-images-v5.md)。 |
| `POST /api/v1/jimeng/generate` | 店员 | `{"prompt":"红金促销底纹","aspect_ratio":"16:9","n":4}`。`n` 可用 1、2、4，默认 1。成功返回 `image_urls`、`reference_face_detected: false`、`image_origin: "oss"`。传入 `ref` 返回 `422` 和 `suggested_channel: "nano_banana_3"`。未配置执行器或服务口令（32–512 个可见 ASCII）时返回 503 和 `X-CDR-Submission: not-submitted`。提交后店员被撤权返回 403，禁止自动重提。 |
| `GET /api/v1/jimeng/credit` | 店员 | `200 {"remaining_credit":125}`。客户端可定期轮询。网关按 `credit_cache_seconds` 缓存最近一次成功结果，并合并同时到达的查询。 |
| `PUT /api/v1/admin/subscription-source` | 管理员 | `{"url":"https://…"}` 或 `{"inline":"vless://…"}`。验证门店节点后原子写入配置并返回 `204`。 |
| `PUT /api/v1/admin/staff-tokens` | 管理员 | `{"staff_token_sha256":["…","…"]}`。原子替换全部店员口令摘要。清空列表立即作废全部口令。成功返回 `204`。 |

口令缺失或无效时返回 `401`。请求体媒体类型错误时返回 `415`。CLI 操作超时时返回 `504`。服务端错误响应不包含 CLI 原始输出或上游订阅地址。

### 私有 OSS 元数据接入

`dreamina_oss_executor` 缺省为 `null`。接入时在受保护配置中填入固定任务地址 `executor_url` 和精确的公网桶主机名 `download_host`。异机地址使用有效 TLS 证书、HTTPS 443 端口和受保护环境变量 `GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER`；成都同机仅接受精确值 `unix:/run/cdr-jimeng-http.sock`，通过 systemd `LoadCredential=executor:…` 注入口令，强制 httpx UDS、固定 `/generate` 和 `/quote`、不重试。仅同机可设 `quoted_images=true`。`download_host` 的格式为 `<bucket>.oss-cn-<region>.aliyuncs.com`。未配置执行器时生成端点返回 `503`。

国内网关用执行器口令发送 `POST` 到上述固定任务地址，请求 JSON 为 `{"prompt":"红金促销底纹","aspect_ratio":"16:9","n":4}`。执行器以 `200` 返回 `{"image_urls":[…]}`，张数与请求一致。网关按 OSS 对象键去重，核对 HTTPS 主机、OSS V4 签名字段和最长 600 秒的有效期，将原链接与 `image_origin: "oss"` 返回店员。执行器响应只接受未压缩的 `application/json`，上限 24 KiB，禁止重定向。请求不受支持、执行器繁忙、超时分别返回 `422`、`429`、`504`，其它执行器故障返回 `502`。

转发预算用 `dreamina_oss_executor.timeout_seconds` 配置，默认 260 秒，覆盖执行器 210 秒生成预算并留出回滚余量。并发沿用 `dreamina_max_concurrent`，等槽最多 5 秒。店员断开时网关关闭执行器请求，反代须传播断连。门店下载域名须由客户端另行配置和信任，`8:1` 请求返回 `422`。

执行器在提交前检查 OSS 内网读写与清理权限。仅当受信执行器返回 `503` 且响应头 `X-CDR-Submission` 唯一且值为 `not-submitted` 时，网关才把这类存储拒绝以同样的状态码和标记告知客户端。其他执行器 `503` 归一为无标记 `502`。不向客户端透传上游错误正文。公网维护页的 `503` 不能当成上述明确拒绝。

执行器与私有 OSS 桶同地域，成都 ECS 上采用隔离服务。它负责 CLI 登录态、专用画布、模型权限、临时文件和 OSS 角色授权。流程为创建生图任务、等待完成、按成功资源 ID 下载到仅服务账号可访问的临时目录、通过 `oss-cn-<region>-internal.aliyuncs.com` 上传到私有桶，然后用公网桶地址签发 600 秒的 V4 GET URL。使用 ASCII 对象键，例如 `jobs/<任务标识>/1.png`，签名所需请求头限于客户端会自动发送的 `Host`。临时文件在完成、失败或取消后清理，部分上传的对象由执行器回收。执行器每 5 分钟主动扫描并删除满 23 小时的对象，桶的 1 天生命周期兜底。 [执行器部署和清理说明](../dreamina-oss-executor/README.md) · [OSS 生命周期执行时点](https://www.alibabacloud.com/help/en/oss/analysis-of-the-reasons-why-the-oss-configuration-file-does-not-take-effect-after-its-lifecycle)

以下是仓库核查过的 `dreamina-canvas` 1.5.2 接口，供独立执行环境复用。部署时使用参数数组调用，`DREAMINA_CLI`、`DREAMINA_PROFILE`、`DREAMINA_PROJECT`、`DREAMINA_MODEL` 和临时路径由该环境配置。 [即梦 CLI 命令核查](../docs/surveys/dreamina-cli.md)

```bash
"$DREAMINA_CLI" --profile "$DREAMINA_PROFILE" --region cn --format json --non-interactive \
  node create image --project-id "$DREAMINA_PROJECT" --mode t2i --model "$DREAMINA_MODEL" \
  --ratio "$DREAMINA_RATIO" --resolution 2K --count "$DREAMINA_COUNT" --prompt="$DREAMINA_PROMPT" \
  --submit-id "$DREAMINA_SUBMIT_ID" --credit-ceiling "$DREAMINA_CREDIT_CEILING" --run

"$DREAMINA_CLI" --profile "$DREAMINA_PROFILE" --region cn --format json --non-interactive \
  operation wait "$DREAMINA_SUBMIT_ID" --project-id "$DREAMINA_PROJECT" --timeout 120s --interval 5s

"$DREAMINA_CLI" --profile "$DREAMINA_PROFILE" --region cn --format json --non-interactive \
  resource download "$DREAMINA_RESOURCE_ID" --project-id "$DREAMINA_PROJECT" --output "$DREAMINA_TEMP_FILE"
```

提交时记录提交 ID，并用返回的 `data.submission.submitId` 核对关联。等待超时或退出码 `20` 时用 `operation status` 查询同一提交。完成结果使用 `data.resources[].resourceId` 和资源状态，下载回执提供 `path`、`size`、`sha256`。四张真实候选已验证，正式图片入口见 [V5](../docs/deployments/jimeng-images-v5.md)。

### Bootstrap 载荷 v1

每枚店员口令同时充当该店员的订阅加密主密钥。客户端用口令的 **ASCII 字节**作为 PBKDF2 输入，服务端只保存口令摘要。客户端解密后将节点保存在内存并通过 stdin 注入代理内核。

1. 将 `payload` 按无填充 Base64url 解码。
2. 前 33 字节为头部，依次为版本 `0x01`（1 字节）、PBKDF2 迭代数（4 字节大端整数）、随机盐（16 字节）、随机 nonce（12 字节）。头部原始字节整体作为 GCM AAD。
3. 用 PBKDF2-HMAC-SHA256 派生 32 字节密钥，迭代数接受 100,000 至 2,000,000。用 AES-256-GCM 验证并解密余下字节，末尾 16 字节是认证标签。
4. 解密后的 UTF-8 JSON 含 `server`、`port`、`uuid`、`publicKey`、`shortId`、`serverName`、`fingerprint`、`flow` 和可选的 `spiderX`。协议和传输固定为 VLESS + REALITY over TCP。

## 本地验收

从仓库根目录执行以下命令。冒烟测试将样例复制为临时配置，使用假节点及一次性口令拉起回环 Uvicorn，检查 HTTP 200、载荷大小和解密，最后结束进程。

```sh
gateway-cn/.venv/bin/python -m pytest gateway-cn/tests -q
gateway-cn/.venv/bin/python gateway-cn/tests/smoke.py
```

离线环境可在本机准备包含完整依赖的 wheel 目录，再用 `pip install --no-index --find-links <wheel目录> -r gateway-cn/requirements.txt` 安装。单元测试使用本地假 CLI 和假订阅数据，无需登录或访问任何上游。
