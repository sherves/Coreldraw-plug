# gateway-cn 国内网关

网关只处理订阅、任务提示词、积分和 URL 文本。门店在本机直连 `https://*.byteimg.com` 下载即梦图片，参考图也留在门店电脑。本机执行人脸检测后，客户端通过 `ref.has_face` 报告结果。含人脸或需要传参考图时，客户端可根据响应转到海外 Nano Banana 3。

## 部署

在国内机使用 Python 3.12。以专用系统用户安装 Dreamina CLI，在该用户的环境下运行 `dreamina login --headless`。服务以同一账号运行，使用该用户的登录态。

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
- 在 `dreamina_executable` 配置可执行文件绝对路径。示例文本生图命令为 `dreamina text2image --prompt=… --ratio=1:1 --submit_poll=120`。在实际安装版本上核对参数和终端输出。可用 `dreamina_generate_args` 调整参数模板，其中 `{prompt}` 和 `{aspect_ratio}` 原样替换到单个参数内。选择只输出 CDN URL、禁用图片下载的模式。积分命令为 `dreamina user_credit`。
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
| `POST /api/v1/jimeng/generate` | 店员 | `{"prompt":"红金促销底纹","aspect_ratio":"16:9"}`。异步等待 CLI，返回 `{"image_urls":[…],"reference_face_detected":false}`。含可选 `"ref":{"has_face":true}` 时返回 `422` 和 `suggested_channel: "nano_banana_3"`。对无脸的参考图也返回该通道提示，并标记 `reference_face_detected: false`。客户端上传或内嵌的参考图会被拒绝。 |
| `GET /api/v1/jimeng/credit` | 店员 | `200 {"remaining_credit":125}`。客户端可定期轮询。网关按 `credit_cache_seconds` 缓存最近一次成功结果，并合并同时到达的查询。 |
| `PUT /api/v1/admin/subscription-source` | 管理员 | `{"url":"https://…"}` 或 `{"inline":"vless://…"}`。验证门店节点后原子写入配置并返回 `204`。 |
| `PUT /api/v1/admin/staff-tokens` | 管理员 | `{"staff_token_sha256":["…","…"]}`。原子替换全部店员口令摘要。清空列表立即作废全部口令。成功返回 `204`。 |

口令缺失或无效时返回 `401`。请求体媒体类型错误时返回 `415`。CLI 操作超时时返回 `504`。服务端错误响应不包含 CLI 原始输出或上游订阅地址。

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
