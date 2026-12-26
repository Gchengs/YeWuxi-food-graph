#!/usr/bin/env bash
# ============================================================
# 小锡（yewuxi）上线脚本 —— 在服务器上跑，不要在本机 PowerShell 里跑
# 用法（本机一行，不会有多行粘贴问题）：
#   ssh root@<服务器公网IP> "bash /root/yewuxi-deploy/apply.sh"
# 前置：/root/yewuxi-src.tgz、/root/yewuxi-deploy/、/root/setup-qwen.sh 已上传
# 幂等：可重复执行；已存在的用户/文件不会重复创建
# 安全：nginx 只监听 127.0.0.1:8090，测试期走 SSH 隧道，避免 Basic Auth 明文过公网
# ============================================================
set -euo pipefail

APP_DIR=/opt/yewuxi
BOT_APP=/opt/qq-todo-bot
DEPLOY_DIR=/root/yewuxi-deploy
TARBALL=/root/yewuxi-src.tgz
SVC_USER=yewuxi
MODEL_NAME=${MODEL:-qwen2.5-0.5b}
MODEL_ALIAS=${ALIAS:-yewuxi-intent}

log()  { printf '\033[1;32m[+]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "必须以 root 运行"
[[ -f $TARBALL ]] || die "缺 $TARBALL（本机先 scp 上传 yewuxi-src.tgz）"
[[ -d $DEPLOY_DIR ]] || die "缺目录 $DEPLOY_DIR（本机先 scp -r yewuxi-deploy）"

# 找到模型安装脚本（两次上传可能落在不同路径）
SETUP_QWEN=""
for cand in /root/setup-qwen.sh /root/qwen-deploy/setup-qwen.sh "$DEPLOY_DIR/setup-qwen.sh"; do
  [[ -f $cand ]] && { SETUP_QWEN=$cand; break; }
done
[[ -n $SETUP_QWEN ]] || die "缺 setup-qwen.sh（本机先 scp 上传到 /root/setup-qwen.sh）"
log "模型安装脚本：$SETUP_QWEN"

# ---------- 1. 依赖 ----------
if ! command -v python3 >/dev/null 2>&1; then
  log "安装 python3"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq && apt-get install -y -qq python3 >/dev/null
fi
log "python3 $(python3 -V 2>&1 | awk '{print $2}')"
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
  || die "需要 Python 3.11+，当前 $(python3 -V 2>&1)；Ubuntu 22.04 自带 3.10，请先安装 3.11+"

# ---------- 2. 产品代码就位 ----------
log "解包产品代码"
rm -rf /tmp/yewuxi-src
mkdir -p /tmp/yewuxi-src
tar -xzf "$TARBALL" -C /tmp/yewuxi-src
SRC=$(find /tmp/yewuxi-src -maxdepth 2 -name app -type d | head -1)
[[ -n $SRC ]] || die "压缩包里没找到 app/ 目录，请检查本机 tar 命令是否只打了这几个路径"
SRC=$(dirname "$SRC")
command -v rsync >/dev/null 2>&1 || { log "安装 rsync"; apt-get update -qq && apt-get install -y -qq rsync >/dev/null; }
if [[ -d "$APP_DIR" ]] && [[ -n "$(ls -A "$APP_DIR" 2>/dev/null || true)" ]]; then
  BACKUP_DIR="/root/yewuxi-backups/$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$BACKUP_DIR"
  rsync -a --exclude data --exclude .env "$APP_DIR"/ "$BACKUP_DIR"/
  log "旧版本代码已备份到 $BACKUP_DIR（回滚：rsync -a --delete --exclude data --exclude .env $BACKUP_DIR/ $APP_DIR/）"
fi
mkdir -p "$APP_DIR"
# 首次安装时用压缩包里的 data/ 初始化；之后 data/ 与 .env 始终保留在服务器上，不被覆盖或删除
if [[ ! -d "$APP_DIR/data" ]]; then
  [[ -d "$SRC/data" ]] || die "压缩包里缺 data/ 目录，无法初始化 $APP_DIR/data"
  rsync -a "$SRC/data" "$APP_DIR/data"
fi
rsync -a --delete --exclude data --exclude .env "$SRC"/ "$APP_DIR"/
log "已同步到 $APP_DIR：$(ls "$APP_DIR" | tr '\n' ' ')"

# ---------- 3. 运行用户 ----------
id -u "$SVC_USER" >/dev/null 2>&1 || { log "创建系统用户 $SVC_USER"; useradd -r -s /usr/sbin/nologin -d "$APP_DIR" "$SVC_USER"; }

# ---------- 4. 网页登录口令（先建，供 nginx 与 qwen 脚本共用）----------
NEW_PASS=""
if [[ ! -f /etc/nginx/.htpasswd ]] || ! grep -q '^qwen:' /etc/nginx/.htpasswd 2>/dev/null; then
  command -v htpasswd >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq apache2-utils >/dev/null; }
  NEW_PASS=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | head -c 12)
  if [[ -f /etc/nginx/.htpasswd ]]; then
    printf '%s\n' "$NEW_PASS" | htpasswd -i /etc/nginx/.htpasswd qwen >/dev/null 2>&1
  else
    printf '%s\n' "$NEW_PASS" | htpasswd -i -c /etc/nginx/.htpasswd qwen >/dev/null 2>&1
  fi
  (umask 077; printf '用户名: qwen\n口令: %s\n生成时间: %s\n重设: qwen-ctl passwd qwen\n' "$NEW_PASS" "$(date '+%F %T')" > /root/qwen-login.txt)
  log "已生成网页口令（存在 /root/qwen-login.txt）"
else
  log "沿用已有网页口令（/root/qwen-login.txt 可查）"
fi

# ---------- 5. 换模型：0.5B + 接口名 yewuxi-intent ----------
log "停掉旧的模型实例"
systemctl stop qwen 2>/dev/null || true
log "安装模型：$MODEL_NAME（接口模型名 $MODEL_ALIAS）"
MODEL="$MODEL_NAME" ALIAS="$MODEL_ALIAS" bash "$SETUP_QWEN"

# ---------- 6. 产品配置与启动 ----------
log "写入 .env 与 systemd"
install -m 600 -o "$SVC_USER" -g "$SVC_USER" "$DEPLOY_DIR/yewuxi.env" "$APP_DIR/.env"
[[ -d "$APP_DIR/data" ]] || die "缺 $APP_DIR/data，产品起不来"
chown -R "$SVC_USER":"$SVC_USER" "$APP_DIR/data"
install -m 644 "$DEPLOY_DIR/yewuxi.service" /etc/systemd/system/yewuxi.service
systemctl daemon-reload
systemctl enable yewuxi >/dev/null 2>&1 || true
systemctl restart yewuxi
sleep 3

# ---------- 7. nginx 反代 8090 ----------
log "配置 nginx 反代（8090 → 127.0.0.1:8000）"
install -m 644 "$DEPLOY_DIR/nginx-yewuxi.conf" /etc/nginx/sites-available/yewuxi
ln -sf /etc/nginx/sites-available/yewuxi /etc/nginx/sites-enabled/yewuxi
# reload 在"新增监听端口"时会 bind() 98 失败并整体不生效，必须 restart
nginx -t && systemctl restart nginx

# ---------- 8. 自检 ----------
echo
log "自检 1/4：模型接口名"
curl -s --max-time 5 http://127.0.0.1:8080/v1/models | grep -o '"id":"[^"]*"' || warn "模型没起来，看 journalctl -u qwen -n 40"

log "自检 2/4：产品服务状态"
systemctl is-active yewuxi && echo "  yewuxi: running" || echo "  yewuxi: 未运行"

log "自检 3/4：走一次真实提问"
RESP=$(curl -s --max-time 60 -X POST http://127.0.0.1:8000/api/ask \
  -H 'Content-Type: application/json' -d '{"text":"想吃点辣的，两个人，人均80以内"}' || true)
printf '%s' "$RESP" | head -c 700; echo
printf '%s' "$RESP" | grep -q '"called":true' \
  && log "模型已参与（llm.called=true）" \
  || warn "模型这次没参与（called=false），看下面 llm.errors 里的 kind：timeout 是太慢，http 400 是约束解码不支持"

log "自检 4/4：内存"
free -m

IP=$(curl -s --max-time 3 http://100.100.100.200/latest/meta-data/eipv4 || true)
cat <<EOF

================ 完成 ================
产品页面（仅服务器本机监听 127.0.0.1:8090）：
  本机浏览器：http://127.0.0.1:8090
  SSH 隧道：  ssh -N -L 8090:127.0.0.1:8090 root@${IP:-<服务器公网IP>}
  然后打开 http://127.0.0.1:8090（浏览器会弹口令框，账号 qwen）

网页聊天（qwen 仅本机监听 127.0.0.1:8081）：
  SSH 隧道：  ssh -N -L 8081:127.0.0.1:8081 root@${IP:-<服务器公网IP>}
  然后打开 http://127.0.0.1:8081（同一套口令）

模型接口：http://127.0.0.1:8080/v1 （模型名 $MODEL_ALIAS，仅本机可用）

测试期不要放行 8090/8081 到公网：Basic Auth 在明文 HTTP 下只是 base64，必须走 SSH 隧道；
如确需公网访问，请在外层加 TLS 反向代理。

日常：
  systemctl status yewuxi qwen
  journalctl -u yewuxi -n 50 --no-pager
  qwen-ctl login            # 查看网页口令
  tail -f /var/log/qwen/server.log
=====================================
EOF
