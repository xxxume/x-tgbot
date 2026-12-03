#!/usr/bin/env bash
#
# X-TG Bot 交互式安装脚本
# 兼容环境：Debian 10+ / Ubuntu 18.04+（需已安装 Docker）
#
# 功能：
#   1. 交互式设置宿主机端口、管理员账号、管理员密码、公网访问地址
#   2. 构建镜像并创建持久化数据卷（SQLite / 上传文件 / 日志 / 密钥）
#   3. 启动容器并输出访问地址、登录信息、常用运维命令
#
# 使用：
#   chmod +x install.sh
#   ./install.sh
#
# 可选环境变量（非交互场景）：
#   PORT / ADMIN_USERNAME / ADMIN_PASSWORD / PUBLIC_BASE_URL / APP_SECRET
#   IMAGE_NAME / CONTAINER_NAME / VOLUME_NAME
#
set -euo pipefail

# ---------------------------------------------------------------------------
# 基础变量
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_NAME="${IMAGE_NAME:-x-tg-bot:latest}"
CONTAINER_NAME="${CONTAINER_NAME:-x-tg-bot}"
VOLUME_NAME="${VOLUME_NAME:-x-tg-bot-data}"
INTERNAL_PORT=8080

DEFAULT_PORT="${PORT:-8080}"
DEFAULT_ADMIN="${ADMIN_USERNAME:-admin}"

# ---------------------------------------------------------------------------
# 输出样式
# ---------------------------------------------------------------------------
info() { printf '\033[32m[INFO]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[WARN]\033[0m %s\n' "$*"; }
err()  { printf '\033[31m[ERROR]\033[0m %s\n' "$*" >&2; }
die()  { err "$*"; exit 1; }

# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
random_secret() {
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 24
    elif [ -r /dev/urandom ]; then
        head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'
    else
        date +%s%N | sha256sum | awk '{print $1}'
    fi
}

command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# ---------------------------------------------------------------------------
# 前置检查
# ---------------------------------------------------------------------------
check_docker() {
    if ! command_exists docker; then
        err "未检测到 Docker。"
        cat <<'EOF'
请先安装 Docker（Debian / Ubuntu）：
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
安装完成后重新运行本脚本。
EOF
        exit 1
    fi

    if ! docker info >/dev/null 2>&1; then
        die "无法连接 Docker 守护进程，请确认 Docker 已启动，或使用 sudo 运行本脚本。"
    fi

    if ! docker compose version >/dev/null 2>&1 && ! command_exists docker-compose; then
        warn "未检测到 docker compose（本脚本不依赖，可忽略）。"
    fi
}

# ---------------------------------------------------------------------------
# 交互式配置
# ---------------------------------------------------------------------------
collect_config() {
    echo
    echo "=============================================="
    echo "            X-TG Bot 安装向导"
    echo "=============================================="
    echo "提示：直接回车即使用方括号中的默认值。"
    echo

    # 宿主机端口
    local input_port
    read -r -p "1) 服务监听端口 [${DEFAULT_PORT}]: " input_port || true
    PORT="${input_port:-$DEFAULT_PORT}"
    if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
        die "端口不合法：${PORT}"
    fi

    # 管理员用户名
    local input_admin
    read -r -p "2) 管理员用户名 [${DEFAULT_ADMIN}]: " input_admin || true
    ADMIN_USER="${input_admin:-$DEFAULT_ADMIN}"
    [ -n "$ADMIN_USER" ] || die "管理员用户名不能为空"

    # 管理员密码
    local input_pass
    if [ -n "${ADMIN_PASSWORD:-}" ]; then
        ADMIN_PASS="$ADMIN_PASSWORD"
        info "使用环境变量 ADMIN_PASSWORD 作为管理员密码"
    else
        read -r -s -p "3) 管理员密码 [回车自动生成随机密码]: " input_pass || true
        echo
        if [ -z "$input_pass" ]; then
            ADMIN_PASS="$(random_secret | cut -c1-16)"
            GENERATED_PASS=1
            info "已自动生成随机密码"
        else
            ADMIN_PASS="$input_pass"
            GENERATED_PASS=0
        fi
    fi

    # 公网访问地址（用于 Webhook 与通知链接）
    local input_base="${PUBLIC_BASE_URL:-}"
    echo
    echo "Webhook 需要 HTTPS 公网地址，例如 https://bot.example.com（可暂时留空，稍后在后台填写）。"
    read -r -p "4) 公网访问地址 [${input_base}]: " base_input || true
    PUBLIC_BASE_URL="${base_input:-$input_base}"
    PUBLIC_BASE_URL="${PUBLIC_BASE_URL%/}"

    # 会话签名密钥
    APP_SECRET_VALUE="${APP_SECRET:-$(random_secret)}"
}

confirm_config() {
    echo
    echo "----------------------------------------------"
    echo " 宿主机端口     : ${PORT}"
    echo " 容器内端口     : ${INTERNAL_PORT}"
    echo " 管理员用户名   : ${ADMIN_USER}"
    if [ "${GENERATED_PASS:-0}" = "1" ]; then
        echo " 管理员密码     : ${ADMIN_PASS}（自动生成，请妥善保存）"
    else
        echo " 管理员密码     : ********"
    fi
    echo " 公网访问地址   : ${PUBLIC_BASE_URL:-未设置（可稍后在后台填写）}"
    echo " 镜像名称       : ${IMAGE_NAME}"
    echo " 容器名称       : ${CONTAINER_NAME}"
    echo " 数据卷         : ${VOLUME_NAME}"
    echo "----------------------------------------------"

    local answer
    read -r -p "确认开始构建并启动？[Y/n]: " answer || true
    case "${answer:-Y}" in
        n|N|no|NO) info "已取消安装"; exit 0 ;;
    esac
}

# ---------------------------------------------------------------------------
# 构建与启动
# ---------------------------------------------------------------------------
build_image() {
    info "开始构建镜像 ${IMAGE_NAME}（首次构建可能需要几分钟）..."
    docker build -t "$IMAGE_NAME" "$SCRIPT_DIR"
    info "镜像构建完成"
}

prepare_volume() {
    if ! docker volume inspect "$VOLUME_NAME" >/dev/null 2>&1; then
        info "创建持久化数据卷 ${VOLUME_NAME}"
        docker volume create "$VOLUME_NAME" >/dev/null
    else
        info "复用已有数据卷 ${VOLUME_NAME}（数据不会丢失）"
    fi
}

start_container() {
    if docker ps -a --format '{{.Names}}' | grep -Fxq "$CONTAINER_NAME"; then
        warn "检测到同名容器 ${CONTAINER_NAME}，正在移除旧容器（数据卷保留）"
        docker rm -f "$CONTAINER_NAME" >/dev/null
    fi

    info "启动容器 ${CONTAINER_NAME} ..."
    docker run -d \
        --name "$CONTAINER_NAME" \
        --restart unless-stopped \
        -p "${PORT}:${INTERNAL_PORT}" \
        -e INTERNAL_PORT="${INTERNAL_PORT}" \
        -e DATA_DIR=/data \
        -e ADMIN_USERNAME="$ADMIN_USER" \
        -e ADMIN_PASSWORD="$ADMIN_PASS" \
        -e APP_SECRET="$APP_SECRET_VALUE" \
        -e PUBLIC_BASE_URL="$PUBLIC_BASE_URL" \
        -e TZ=Asia/Shanghai \
        -v "${VOLUME_NAME}:/data" \
        "$IMAGE_NAME" >/dev/null
}

wait_health() {
    info "等待服务启动..."
    local status=""
    for _ in $(seq 1 30); do
        if ! docker ps --format '{{.Names}}' | grep -Fxq "$CONTAINER_NAME"; then
            err "容器已退出，最近日志如下："
            docker logs --tail 80 "$CONTAINER_NAME" || true
            exit 1
        fi
        status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$CONTAINER_NAME" 2>/dev/null || echo unknown)"
        if [ "$status" = "healthy" ]; then
            info "服务健康检查通过"
            return 0
        fi
        sleep 2
    done

    warn "健康检查暂未通过（状态: ${status:-unknown}），请执行 docker logs -f ${CONTAINER_NAME} 查看原因。"
}

# ---------------------------------------------------------------------------
# 结果输出
# ---------------------------------------------------------------------------
print_summary() {
    local server_ip=""
    if command_exists hostname; then
        server_ip="$(hostname -I 2>/dev/null | awk '{print $1}')" || true
    fi
    [ -n "$server_ip" ] || server_ip="<服务器IP>"

    echo
    echo "=============================================="
    echo "          X-TG Bot 部署完成"
    echo "=============================================="
    echo "访问地址   : http://${server_ip}:${PORT}"
    echo "本机访问   : http://127.0.0.1:${PORT}"
    echo "登录账号   : ${ADMIN_USER}"
    echo "登录密码   : ${ADMIN_PASS}"
    echo
    echo "数据卷     : ${VOLUME_NAME} -> /data（SQLite / 上传文件 / 日志）"
    echo "配置文件   : 所有 Bot、WebDAV、通知配置均保存在数据卷内"
    echo
    echo "Webhook 配置："
    echo "  1. 使用 Nginx / Caddy 为服务配置 HTTPS 域名"
    echo "  2. 登录后台，进入 [管理设置 -> Bot 设置]，填写公网地址并点击 [设置 Webhook]"
    echo "  3. Webhook 地址格式：https://你的域名/api/webhook/{bot_id}/{secret}"
    echo
    echo "常用命令："
    echo "  查看日志   : docker logs -f ${CONTAINER_NAME}"
    echo "  停止服务   : docker stop ${CONTAINER_NAME}"
    echo "  启动服务   : docker start ${CONTAINER_NAME}"
    echo "  重启服务   : docker restart ${CONTAINER_NAME}"
    echo "  更新版本   : 重新执行 ./install.sh（数据卷保留）"
    echo "  卸载容器   : docker rm -f ${CONTAINER_NAME}"
    echo "  删除数据   : docker volume rm ${VOLUME_NAME}（谨慎，会丢失全部会话）"
    echo "=============================================="

    if [ "${PUBLIC_BASE_URL:-}" = "" ]; then
        echo
        warn "尚未配置公网 HTTPS 地址：Webhook 模式暂不可用，可先用 Long Polling 本地调试。"
    fi
}

# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
main() {
    check_docker
    collect_config
    confirm_config
    build_image
    prepare_volume
    start_container
    wait_health
    print_summary
}

main "$@"
