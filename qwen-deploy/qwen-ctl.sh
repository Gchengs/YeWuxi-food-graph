#!/usr/bin/env bash
# qwen-ctl —— 这台机器上的模型运维工具（零依赖）
# 用法：qwen-ctl {status|queue|login|on|off|restart|logs|mem|test|bench [档位]|passwd <用户名>|deluser <用户名>}
set -uo pipefail
APP_DIR=/opt/qwen; BIN=$APP_DIR/bin; MODELS=$APP_DIR/models; PORT=8080; HTPW=/etc/nginx/.htpasswd
log(){ printf '\033[1;32m[+]\033[0m %s\n' "$*"; }
warn(){ printf '\033[1;33m[!]\033[0m %s\n' "$*"; }

metric(){   # 从 llama.cpp 的 prometheus 输出里取一个数
  curl -s --max-time 2 "http://127.0.0.1:$PORT/metrics" 2>/dev/null \
    | grep -E "^llamacpp:$1" | head -1 | awk '{print $2}'
}

case "${1:-status}" in
  status)
    systemctl is-active qwen >/dev/null && echo "服务: running" || echo "服务: stopped"
    echo "并发: 服务中 $(metric requests_processing) / 排队 $(metric requests_deferred)"
    ss -lntp 2>/dev/null | grep -E "[:.](8080|8081)\b" || echo "端口: 8080/8081 未监听"
    echo "--- 内存 ---"; free -m | head -2
    ps -o pid,rss,pmem,etime,comm -C llama-server 2>/dev/null || echo "llama-server 未运行"
    ;;
  queue)  echo "服务中: $(metric requests_processing)  排队: $(metric requests_deferred)" ;;
  on)      systemctl start qwen && log "已启动" ;;
  off)     systemctl stop qwen && log "已停止，内存已还给 qq-todo-bot" ;;
  restart) systemctl restart qwen && log "已重启" ;;
  logs)    tail -f /var/log/qwen/server.log ;;
  mem)
    echo "--- 内存 ---"; free -m
    echo "--- 换页（si/so 持续非 0 = 正在拿磁盘当内存，速度会崩）---"; vmstat 1 5
    echo "--- OOM 记录 ---"; journalctl -u qwen -n 50 --no-pager | grep -iE "killed|oom" || echo "无"
    ;;
  test)
    curl -s "http://127.0.0.1:$PORT/v1/chat/completions" -H 'Content-Type: application/json' \
      -d '{"model":"qwen2.5-1.5b","messages":[{"role":"user","content":"你好，简单介绍你自己"}],"max_tokens":64}'
    echo
    ;;
  bench)
    Q=${2:-q4_k_m}; F="$MODELS/qwen2.5-1.5b-instruct-$Q.gguf"
    [[ -f "$F" ]] || { warn "没有 $F，先跑 MODEL_QUANT=$Q bash deploy-qwen.sh"; exit 1; }
    warn "跑基准时服务仍在占内存，测完记得 qwen-ctl restart"
    LD_LIBRARY_PATH=$BIN "$BIN/llama-bench" -m "$F" -t 2 -p 256 -n 64 2>&1 | tail -6
    ;;
  passwd)
    U=${2:-}; [[ -n "$U" ]] || { warn "用法：qwen-ctl passwd <用户名>"; exit 1; }
    P=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | head -c 12)
    # 用 -i 从 stdin 读口令，避免口令出现在进程参数里被 ps 看到
    if [[ -f $HTPW ]]; then
      printf '%s\n' "$P" | htpasswd -i $HTPW "$U" >/dev/null 2>&1
    else
      printf '%s\n' "$P" | htpasswd -i -c $HTPW "$U" >/dev/null 2>&1
    fi
    log "账号 $U 的口令：$P   （只显示这一次）"
    if [[ "$U" == "qwen" ]]; then
      (umask 077; printf '用户名: %s\n口令: %s\n重设时间: %s\n' "$U" "$P" "$(date '+%F %T')" > /root/qwen-login.txt)
      echo "已更新凭据记录：/root/qwen-login.txt"
    else
      echo "把 用户名+口令 发给对方即可，页面会弹框要求输入"
    fi
    ;;
  login)
    [[ -f /root/qwen-login.txt ]] && cat /root/qwen-login.txt || warn "没有凭据记录；用 qwen-ctl passwd qwen 生成一个"
    ;;
  deluser)
    U=${2:-}; [[ -n "$U" ]] || { warn "用法：qwen-ctl deluser <用户名>"; exit 1; }
    htpasswd -D $HTPW "$U" >/dev/null 2>&1 && log "已删除 $U" || warn "没有账号 $U"
    ;;
  *) sed -n '2,3p' "$0" ;;
esac
