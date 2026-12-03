# X-TG Bot

轻量级 Telegram Bot 网页客服后台。填入 Bot Token 即可在网页端统一管理多个机器人、处理用户私聊消息、备份文件并接收管理员通知。

- 仅使用 **官方 Telegram Bot API**，Webhook 优先，附带 Long Polling 调试模式
- **不包含** Userbot、TDLib、个人账号登录等任何违规能力
- 技术栈：Python 3.11 + FastAPI + SQLite + 原生 JS/CSS（无前端构建）
- 单容器部署，数据全部持久化到 Docker Volume

---

## 功能清单

### 多 Bot 管理
- 添加 / 编辑 / 删除多个 Bot Token，保存时自动调用 `getMe` 校验
- Bot 之间会话、消息、文件、配置完全隔离
- 每个 Bot 独立配置公网地址、Webhook、WebDAV、通知渠道与推送策略

### 会话与消息
- 左侧会话列表 + 右侧聊天窗口的 IM 风格界面
- 文本、图片、文件、语音、视频等消息时序展示
- 消息本地持久化（SQLite），文件落盘保存原始文件名与发送时间
- 标记已读、用户备注、会话归档、拉黑用户
- 拉黑后忽略该用户新消息，并禁止网页端向其发送消息
- 归档会话在“归档”标签页查看，默认不显示在首页列表

### 网页端发送
- 发送纯文本、图片、任意附件
- 图片自动使用 `sendPhoto`，其他文件使用 `sendDocument`
- 发送成功后立即刷新聊天界面并更新会话摘要

### 文件接收与 WebDAV 备份
- 用户发来的图片 / 附件先下载到本地 `uploads/` 目录
- 每个 Bot 独立配置 WebDAV 地址、账号、密码、远端目录
- 开启开关后自动上传备份；失败写入日志，不阻塞消息接收
- 聊天面板内图片直接预览，PDF / 纯文本可在线预览，任意文件可下载

### 管理员通知
支持四种渠道（可同时开启）：
- 通用 Webhook：ntfy、钉钉机器人、飞书机器人、pushplus、自定义 JSON
- SMTP 邮件
- Telegram 通知机器人（独立 Token + 管理员 chat_id）
- 企业微信自建应用

推送策略：
- 仅新用户首条消息 / 全部消息
- 同一会话 N 秒内消息合并推送（防轰炸）

推送内容包含 Bot 名称、用户标识、消息预览与直达后台会话链接。

### 日志
- 消息接收记录
- 文件落盘与 WebDAV 同步成功 / 失败
- 通知推送成功 / 失败
- 网页“运行日志”面板 + `docker logs` + `/data/logs/app.log`

---

## 项目结构

```
X-TG Bot/
├── Dockerfile                  # 单容器镜像
├── docker-compose.yml          # 可选的 Compose 部署
├── install.sh                  # 交互式安装脚本（Debian / Ubuntu）
├── requirements.txt
├── .env.example                # Compose 环境变量示例
├── .dockerignore
├── .gitignore
├── README.md
└── app/
    ├── main.py                 # FastAPI 入口、页面路由、生命周期
    ├── config.py               # 环境变量与路径配置
    ├── database.py             # SQLite 建表、连接、日志查询
    ├── security.py             # 单管理员登录、签名 Cookie
    ├── logger.py               # 运行日志 / 调试日志
    ├── routers/
    │   ├── auth.py             # 登录 / 登出 / 当前用户
    │   ├── bots.py             # Bot 管理、Webhook、WebDAV/通知测试
    │   ├── conversations.py    # 会话、消息、发送、文件下载、日志
    │   └── webhook.py          # Telegram Webhook 接收端
    ├── services/
    │   ├── telegram.py         # Bot API 客户端 + 令牌桶限流
    │   ├── handler.py          # 消息处理、文件下载、WebDAV 触发
    │   ├── chat.py             # 会话/消息数据操作、网页端发送
    │   ├── webdav.py           # WebDAV 客户端（MKCOL / PUT）
    │   ├── notifier.py         # 多渠道通知 + 冷却合并调度
    │   └── polling.py          # Long Polling 调试模式
    └── static/
        ├── login.html
        ├── app.html
        ├── css/app.css
        └── js/
            ├── login.js
            └── app.js
```

运行时数据（挂载到 `/data`，容器重建不丢失）：

```
/data/
├── xtg.db          # SQLite：Bot、会话、消息、备注、拉黑、通知配置、日志
├── uploads/        # 用户发来的文件 + 网页端发出的文件副本
├── logs/app.log    # 运行日志（滚动，5MB x 3）
└── app_secret.key  # 未设置 APP_SECRET 时自动生成的会话签名密钥
```

---

## 快速部署

### 方式一：install.sh（推荐）

```bash
cd "X-TG Bot"
chmod +x install.sh
./install.sh
```

脚本会交互式询问：

1. 宿主机监听端口（默认 `8080`）
2. 管理员用户名（默认 `admin`）
3. 管理员密码（回车自动生成 16 位随机密码）
4. 公网 HTTPS 地址（可留空，稍后在后台填写）

随后自动完成镜像构建、数据卷创建、容器启动与健康检查，并输出访问地址、登录信息以及停止 / 重启 / 查看日志命令。

> 需要已安装 Docker；若提示权限不足，请使用 `sudo ./install.sh` 或把当前用户加入 `docker` 组。

### 方式二：docker run

```bash
cd "X-TG Bot"

docker build -t x-tg-bot:latest .

docker volume create x-tg-bot-data

docker run -d \
  --name x-tg-bot \
  --restart unless-stopped \
  -p 8080:8080 \
  -e INTERNAL_PORT=8080 \
  -e ADMIN_USERNAME=admin \
  -e ADMIN_PASSWORD='替换为强密码' \
  -e APP_SECRET="$(openssl rand -hex 24)" \
  -e PUBLIC_BASE_URL=https://bot.example.com \
  -e TZ=Asia/Shanghai \
  -v x-tg-bot-data:/data \
  x-tg-bot:latest
```

访问：`http://服务器IP:8080`

### 方式三：docker compose

```bash
cp .env.example .env
# 编辑 .env，至少修改 ADMIN_PASSWORD
docker compose up -d --build
```

### 常用运维命令

```bash
docker logs -f x-tg-bot        # 查看运行日志
docker stop x-tg-bot           # 停止
docker start x-tg-bot          # 启动
docker restart x-tg-bot        # 重启
docker rm -f x-tg-bot          # 删除容器（数据卷保留）

# 升级：拉取新代码后重新构建
docker build -t x-tg-bot:latest .
docker rm -f x-tg-bot
# 重新执行 install.sh 或上面的 docker run 命令，数据卷会被复用
```

---

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ADMIN_USERNAME` | `admin` | 管理员账号（单管理员） |
| `ADMIN_PASSWORD` | `admin123` | 管理员密码，生产环境必须修改 |
| `APP_SECRET` | 自动生成 | 会话签名密钥，留空则生成并保存到 `/data/app_secret.key` |
| `INTERNAL_PORT` | `8080` | 容器内监听端口 |
| `DATA_DIR` | `/data` | 数据目录（SQLite、上传、日志） |
| `PUBLIC_BASE_URL` | 空 | 公网 HTTPS 地址，用于生成 Webhook 与通知链接 |
| `MAX_UPLOAD_MB` | `45` | 网页端发送附件大小上限（Telegram Bot API 发送上限 50MB） |
| `LOG_LEVEL` | `INFO` | `DEBUG` 时输出调试日志 |
| `SESSION_TTL_HOURS` | `72` | 登录会话有效期（小时） |
| `COOKIE_SECURE` | `0` | 使用 HTTPS 后建议设为 `1`，Cookie 仅通过 HTTPS 传输 |
| `TELEGRAM_API_BASE` | `https://api.telegram.org` | 如需自建 Bot API 反代可修改 |
| `HTTP_PROXY` / `HTTPS_PROXY` | 空 | 服务器访问 Telegram 需要代理时可设置（httpx 会自动使用） |
| `NO_PROXY` | 空 | 访问局域网 WebDAV 时排除代理，例如 `127.0.0.1,192.168.0.0/16` |

> 宿主机端口由 `-p 宿主机端口:8080` 决定，容器内固定使用 8080。

---

## 完整使用步骤

### 1. 创建 Bot 并获取 Token

1. 在 Telegram 搜索 `@BotFather`
2. 发送 `/newbot`，按提示设置显示名与用户名（用户名必须以 `bot` 结尾）
3. 复制返回的 Token，形如 `123456789:AAHxxxxxxxxxxxxxxxxxxxxxxxx`
4. 可选：`/setdescription`、`/setuserpic` 完善 Bot 资料

### 2. 登录后台

浏览器打开 `http://服务器IP:8080`，使用 install.sh 中设置的账号密码登录。系统无注册入口，仅单管理员。

### 3. 添加 Bot

点击左侧“机器人”面板右上角 `＋`，填入 Token（名称可选），保存时会自动校验 Token 并读取 Bot 用户名。

### 4. 配置 Webhook（生产模式）

Telegram 要求 Webhook 必须是 **HTTPS** 公网地址，因此需要域名 + 证书 + 反向代理。

#### 4.1 Nginx 反向代理示例

```nginx
server {
    listen 80;
    server_name bot.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name bot.example.com;

    ssl_certificate     /etc/letsencrypt/live/bot.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/bot.example.com/privkey.pem;

    # 允许上传附件
    client_max_body_size 60m;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

申请证书：`certbot --nginx -d bot.example.com`

#### 4.2 Caddy 示例（自动 HTTPS）

```caddyfile
bot.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

#### 4.3 在后台设置

1. 进入“管理设置 → Bot 设置”
2. 填写“公网访问地址”，例如 `https://bot.example.com`
3. 点击“保存配置”，再点击“设置 Webhook”
4. 点击“刷新状态”，确认 `当前 Webhook` 已显示地址且无错误

系统自动生成的 Webhook 地址格式：

```
https://你的域名/api/webhook/{bot_id}/{secret}
```

其中 `secret` 同时作为 `secret_token` 校验请求头，避免伪造请求。

#### 4.4 手动设置（可选）

```bash
curl -F "url=https://bot.example.com/api/webhook/1/你的SECRET" \
     -F "secret_token=你的SECRET" \
     "https://api.telegram.org/bot<BOT_TOKEN>/setWebhook"
```

查看状态：

```bash
curl "https://api.telegram.org/bot<BOT_TOKEN>/getWebhookInfo"
```

### 5. Long Polling 本地调试

没有 HTTPS 域名时，可在“Bot 设置”中勾选“启用 Long Polling”。系统会先删除 Webhook，再通过 `getUpdates` 拉取消息。

> Polling 仅用于调试；生产环境请使用 Webhook，避免重启期间消息延迟与并发问题。同一 Bot 不能同时使用 Webhook 和 Polling。

### 6. 开始接待

用户私聊 Bot 后，会话会出现在左侧列表。点击会话即可查看消息并回复；支持发送图片、附件，支持备注、归档、拉黑。

Webhook 模式下新消息每 5 秒自动刷新到界面。

---

## WebDAV 配置说明

进入“管理设置 → WebDAV”，每个 Bot 独立配置：

| 字段 | 说明 |
| --- | --- |
| 开启自动备份 | 开启后，用户发来的文件在本地落盘成功后立即上传 WebDAV |
| WebDAV 地址 | 服务根地址，需包含协议与路径前缀 |
| 账号 / 密码 | Basic Auth 凭据；坚果云必须使用“应用密码” |
| 远端目录 | 相对于 WebDAV 根地址的目录，如 `x-tg-bot` |

远端保存路径：

```
远端目录 / BotID / YYYYMMDD / msg_{消息ID}_{原始文件名}
```

### 常见服务填写方式

**坚果云**

- 地址：`https://dav.jianguoyun.com/dav/`
- 账号：坚果云登录邮箱
- 密码：网页端“安全设置 → 添加应用 → 生成应用密码”
- 远端目录：`x-tg-bot`

**Nextcloud**

- 地址：`https://cloud.example.com/remote.php/dav/files/你的用户名/`
- 账号 / 密码：Nextcloud 账号与密码（建议应用密码）
- 远端目录：`x-tg-bot`

**群晖 WebDAV**

- 地址：`https://你的域名:5006/`（或 `http://IP:5005/`）
- 账号 / 密码：群晖账号
- 远端目录：`x-tg-bot`

配置完成后可点击“测试上传”验证连通性。上传失败会写入“运行日志”（类别 `webdav`，级别 `ERROR`），不会影响消息接收与本地保存。

---

## 通知渠道配置教程

进入“管理设置 → 通知渠道”，先设置推送策略：

- **推送模式**：`全部消息推送` 或 `仅新用户首条消息`
- **合并冷却**：同一会话在 N 秒内的多条消息合并成一条通知，默认 60 秒，填 0 关闭合并

通知内容示例：

```
【X-TG Bot 新消息】
机器人: 客服一号
用户: 张三 (@zhangsan) [ID: 123456789]
内容: 你好，请问发货了吗？
备注: VIP 客户
直达会话: https://bot.example.com/app?bot=1&conv=8
```

### 1. 通用 Webhook

选择类型并填写地址：

- **ntfy**：地址填 `https://ntfy.sh/你的主题`；若使用自建服务或需要鉴权，在 Token 中填 Bearer Token
- **钉钉机器人**：群设置 → 智能群助手 → 添加机器人 → 自定义 → Webhook。安全设置请选择“自定义关键词”，关键词填 `X-TG`。系统发送的标题包含 `X-TG Bot`
- **飞书机器人**：群设置 → 群机器人 → 添加 → 自定义机器人 → Webhook。签名校验暂不支持，请使用“自定义关键词”并填 `X-TG`
- **pushplus**：地址填 `https://www.pushplus.plus/send`，Token 填 pushplus 的 token
- **自定义 JSON**：向地址 POST `{"title": "...", "text": "...", "content": "..."}`

### 2. SMTP 邮件

| 字段 | 示例 |
| --- | --- |
| 服务器 | `smtp.qq.com` / `smtp.gmail.com` / `smtp.163.com` |
| 端口 | `465`（SSL）或 `587`（STARTTLS） |
| 账号 | 完整邮箱地址 |
| 密码 | QQ / 163 使用“授权码”；Gmail 使用“应用专用密码” |
| 发件人 | 一般与账号相同 |
| 收件人 | 管理员邮箱，多个用英文逗号分隔 |
| 使用 SSL | 465 端口勾选；587 端口取消勾选 |

### 3. Telegram 通知

1. 找 `@BotFather` 再创建一个通知专用 Bot，获取 Token
2. 用管理员账号给该通知 Bot 发送任意消息（如 `/start`）
3. 获取 `chat_id`：浏览器访问
   `https://api.telegram.org/bot<通知BOT_TOKEN>/getUpdates`
   在返回 JSON 中找到 `message.chat.id`
4. 填入“通知 Bot Token”和“管理员 chat_id”

### 4. 企业微信自建应用

1. 登录企业微信管理后台 → 应用管理 → 应用 → 创建应用
2. 获取 `AgentId` 与 `Secret`
3. 在“我的企业”页面获取 `CorpID`
4. 将服务器公网 IP 加入应用的“企业可信 IP”（如后台有该限制）
5. 接收人填企业成员账号，多个用 `|` 分隔，或填 `@all`

配置完成后点击“发送测试通知”，页面会显示每个渠道的推送结果，同时写入运行日志（类别 `notify`）。

---

## 日志说明

- **运行日志**：消息接收、文件落盘、WebDAV 同步、通知推送、登录、配置变更
- **调试日志**：Telegram API 调用细节、重复更新忽略等，仅在 `LOG_LEVEL=DEBUG` 时输出
- 查看方式：
  - 后台“管理设置 → 运行日志”，可按类别 / 级别筛选
  - `docker logs -f x-tg-bot`
  - 容器内 `/data/logs/app.log`（滚动保存，最多约 20MB）

日志中不会输出完整 Bot Token（统一做掩码处理）。

---

## 数据持久化与备份

所有数据位于 Docker Volume `x-tg-bot-data` 的 `/data` 目录：

- `xtg.db`：Bot 配置、会话、消息、备注、拉黑记录、归档状态、通知配置、日志
- `uploads/`：聊天文件
- `logs/`：运行日志
- `app_secret.key`：会话签名密钥

容器删除、重建、升级都不会影响以上数据。备份示例：

```bash
docker run --rm \
  -v x-tg-bot-data:/data \
  -v "$(pwd)":/backup \
  alpine tar czf /backup/x-tg-bot-backup.tar.gz -C /data .
```

恢复：

```bash
docker run --rm \
  -v x-tg-bot-data:/data \
  -v "$(pwd)":/backup \
  alpine sh -c "rm -rf /data/* && tar xzf /backup/x-tg-bot-backup.tar.gz -C /data"
```

---

## 限制与说明

1. 仅处理私聊消息，群组、频道及其他类型的更新会被忽略
2. 仅支持官方 Bot API；不实现 Userbot / TDLib / 个人账号登录
3. 内置每 Bot 独立令牌桶限流（默认 25 次/秒），并对 429 自动退避重试
4. Telegram Bot API 下载文件上限约 20MB，网页端发送文件上限 50MB（默认限制 45MB）
5. 单管理员模式，无子账号与权限体系
6. Webhook 必须使用 HTTPS；HTTP 环境请使用 Long Polling 调试
7. 数据未加密存储，请自行做好服务器与数据卷的访问控制

---

## 常见问题

**Webhook 设置失败：地址必须是 HTTPS**

Telegram 只接受 HTTPS Webhook。请先按上文配置 Nginx / Caddy 与证书，再在后台填写 `https://` 开头的公网地址。

**用户发消息后后台没有会话**

- 确认 Webhook 状态正常（“刷新状态”中 `pending_update_count` 不再增长且无 `last_error_message`）
- 确认用户是私聊 Bot，而不是在群里 @ Bot
- 查看“运行日志”是否有消息接收记录
- 检查是否误开了 Long Polling 但 VPS 网络无法访问 Telegram

**文件显示“接收中”很久**

Telegram 文件下载可能因网络较慢而延迟；超过 Bot API 限制的文件无法下载。可查看日志中的“文件接收失败”记录。

**通知收不到**

- 确认已开启“管理员消息通知”且对应渠道开关已启用并保存
- 点击“发送测试通知”查看具体失败原因
- 检查冷却时间：默认 60 秒内同一会话只推送一次
- 检查 VPS 是否能访问对应服务（钉钉、飞书、企业微信、SMTP 等）

**忘记管理员密码**

停止并删除容器（保留数据卷），使用新的 `ADMIN_PASSWORD` 重新执行 `docker run` / `install.sh` 即可，数据不受影响。

**如何修改监听端口**

重新执行 `install.sh` 并填写新的宿主机端口；或手动 `docker rm -f x-tg-bot` 后用新的 `-p` 重新运行。
