#!/usr/bin/env bash
# ============================================================
# Qwen2.5-1.5B-Instruct 一键部署（自包含单文件 · 服务器全自动 · 不依赖本地任何文件）
# 适用：阿里云 ecs.e-c1m1.large（2 vCPU 共享 / 1735MB）· Ubuntu 26.04 · 与 qq-todo-bot 共存
# 用法：root 下执行 bash setup-qwen.sh
#   可选：MODEL_QUANT=q4_k_m|q3_k_m|q2_k  PARALLEL=1|2  SLOT_CTX=3072  PUB_PORT=8081
# 说明：脚本内嵌网页与运维工具，会自己下载 llama.cpp 与模型，删掉/重跑都是安全的（幂等）
# 安全：测试期 nginx 只监听 127.0.0.1:$PUB_PORT，走 SSH 隧道访问；Basic Auth 在明文 HTTP 下不能直接暴露公网
# ============================================================
set -euo pipefail

APP_DIR=${APP_DIR:-/opt/qwen}
BIN_DIR="$APP_DIR/bin"; MODEL_DIR="$APP_DIR/models"; WEB_DIR="$APP_DIR/web"
LOG_DIR=/var/log/qwen
PORT=${PORT:-8080}
PUB_PORT=${PUB_PORT:-8081}
PARALLEL=${PARALLEL:-1}                     # 测试期默认单路；要多人再改 2
MODEL=${MODEL:-qwen2.5-1.5b}                # 可选 qwen2.5-1.5b / qwen2.5-0.5b（0.5B 给产品接入用）
MODEL_QUANT=${MODEL_QUANT:-}                # 留空=按内存和并发自动选
ALIAS=${ALIAS:-}                            # OpenAI 接口里的模型名；留空=用 MODEL 本身
BUILD_TAG=${BUILD_TAG:-b13171}
SVC_USER=qwen
BOT_UNIT=qq-todo-bot
AUTH_USER=${AUTH_USER:-qwen}

log()  { printf '\033[1;32m[+]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "请用 root 执行"

CPU_CORE=$(nproc)
MEM_MB=$(awk '/MemTotal/{printf "%d", $2/1024}' /proc/meminfo)
AVAIL_MB=$(awk '/MemAvailable/{printf "%d", $2/1024}' /proc/meminfo)
SWAP_MB=$(awk '/SwapTotal/{printf "%d", $2/1024}' /proc/meminfo)
DISK_FREE_MB=$(df -Pm / | awk 'NR==2{print $4}')
INST_TYPE=$(curl -s --max-time 3 http://100.100.100.200/latest/meta-data/instance/instance-type || true)
UPTIME_D=$(awk '{printf "%d", $1/86400}' /proc/uptime)
log "实例 ${INST_TYPE:-未知} · ${CPU_CORE} 核 · 内存 ${MEM_MB}MB（可用 ${AVAIL_MB}MB）· swap ${SWAP_MB}MB · 磁盘剩 ${DISK_FREE_MB}MB · 开机 ${UPTIME_D} 天"
[[ $DISK_FREE_MB -lt 4000 ]] && die "磁盘剩余不足 4GB（模型 + 依赖约 2GB，还要留日志空间）"

# 量化与上下文：单路用 Q4 + 3072；多路降到 Q3 + 2048（内存账见 README）
if [[ -z "$MODEL_QUANT" ]]; then
  if   [[ "$MODEL" == "qwen2.5-0.5b" ]]; then MODEL_QUANT=q4_k_m
  elif [[ $PARALLEL -ge 2 && $MEM_MB -lt 2000 ]]; then MODEL_QUANT=q3_k_m
  elif [[ $MEM_MB -ge 1700 ]]; then MODEL_QUANT=q4_k_m
  elif [[ $MEM_MB -ge 1400 ]]; then MODEL_QUANT=q3_k_m
  else                              MODEL_QUANT=q2_k
  fi
fi
if [[ -z "${SLOT_CTX:-}" ]]; then [[ $PARALLEL -ge 2 ]] && SLOT_CTX=2048 || SLOT_CTX=3072; fi
# 产品接入（yewuxi）只做三选一 + enum 约束，短上下文足够，且给 Python 后端省内存
[[ "$MODEL" == "qwen2.5-0.5b" ]] && SLOT_CTX=${SLOT_CTX_05:-1024}

case "${MODEL}/${MODEL_QUANT}" in
  qwen2.5-1.5b/q4_k_m) MODEL_REPO=Qwen/Qwen2.5-1.5B-Instruct-GGUF; MODEL_SIZE=1117320736; MODEL_SHA=6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e ;;
  qwen2.5-1.5b/q3_k_m) MODEL_REPO=Qwen/Qwen2.5-1.5B-Instruct-GGUF; MODEL_SIZE=924455968;  MODEL_SHA=58cb5c05ecef48e82961f1a2be6544145ea26136f69dddda4bbbd092f0e4b993 ;;
  qwen2.5-1.5b/q2_k)   MODEL_REPO=Qwen/Qwen2.5-1.5B-Instruct-GGUF; MODEL_SIZE=752880160;  MODEL_SHA=5ede348e91ce1e7a330926ec5b202c27b864d065149dc463257fde1f98865b3a ;;
  qwen2.5-0.5b/q4_k_m) MODEL_REPO=Qwen/Qwen2.5-0.5B-Instruct-GGUF; MODEL_SIZE=491400032;  MODEL_SHA=74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db ;;
  qwen2.5-0.5b/q8_0)   MODEL_REPO=Qwen/Qwen2.5-0.5B-Instruct-GGUF; MODEL_SIZE=675710816;  MODEL_SHA=ca59ca7f13d0e15a8cfa77bd17e65d24f6844b554a7b6c12e07a5f89ff76844e ;;
  *) die "不支持 ${MODEL}/${MODEL_QUANT}；可选 1.5b 的 q4_k_m/q3_k_m/q2_k，0.5b 的 q4_k_m/q8_0" ;;
esac
MODEL_FILE=${MODEL}-instruct-${MODEL_QUANT}.gguf
[[ -z "$ALIAS" ]] && ALIAS=$MODEL
CTX_TOTAL=$(( SLOT_CTX * PARALLEL ))
THREADS=$(( CPU_CORE > 2 ? 2 : CPU_CORE ))
log "计划：$MODEL_QUANT · 并发 $PARALLEL × 上下文 $SLOT_CTX（总 $CTX_TOTAL）· 线程 $THREADS · 对外端口 $PUB_PORT"

for p in $PORT; do
  if ss -lntH 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${p}$"; then
    die "端口 $p 已被占用：$(ss -lntp 2>/dev/null | grep -E "[:.]${p}\b" | head -1)
    （大概率是上一版 qwen 还在跑：先 systemctl stop qwen 再执行）"
  fi
done
# 对外端口被旧 nginx 配置占着是正常的：脚本后面会重写配置并 reload，这里只提示不拦
if ss -lntH 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${PUB_PORT}$"; then
  warn "端口 $PUB_PORT 已在监听（通常是自己上一版 nginx），稍后会重写配置，不影响"
fi

# ---------- 1. 依赖 ----------
export DEBIAN_FRONTEND=noninteractive
log "安装依赖"
apt-get update -qq
apt-get install -y -qq curl wget ca-certificates tar xz-utils nginx apache2-utils >/dev/null

# ---------- 2. swap（这台机器原本 Swap=0，不加必被 OOM 杀）----------
if [[ $SWAP_MB -lt 512 ]]; then
  log "创建 2G swap"
  fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
  chmod 600 /swapfile; mkswap /swapfile >/dev/null; swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  printf 'vm.swappiness=20\nvm.vfs_cache_pressure=200\n' > /etc/sysctl.d/99-qwen.conf
  sysctl --system -q
fi

# ---------- 3. 账号与目录 ----------
id -u "$SVC_USER" >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin -d "$APP_DIR" "$SVC_USER"
mkdir -p "$BIN_DIR" "$MODEL_DIR" "$WEB_DIR" "$LOG_DIR"

# ---------- 4. llama.cpp 预编译包（4 个源依次重试）----------
if [[ ! -x "$BIN_DIR/llama-server" ]]; then
  PKG="llama-${BUILD_TAG}-bin-ubuntu-x64.tar.gz"; TMP=/tmp/$PKG; ok=0
  for prefix in "https://ghfast.top/" "https://gh-proxy.com/" "https://ghproxy.net/" ""; do
    url="${prefix}https://github.com/ggml-org/llama.cpp/releases/download/${BUILD_TAG}/${PKG}"
    log "下载 llama.cpp：$url"
    if wget -q --timeout=20 --tries=1 -O "$TMP" "$url" && [[ $(stat -c%s "$TMP" 2>/dev/null || echo 0) -gt 3000000 ]]; then ok=1; break; fi
    warn "该源失败，换下一个"
  done
  [[ $ok -eq 1 ]] || die "全部镜像失败。可改源码编译，但这台只剩 1.2GB 内存，必须 cmake --build build -j1"
  tar -xzf "$TMP" -C /tmp
  SERVER_BIN=$(find /tmp -maxdepth 3 -name llama-server -type f | head -1)
  [[ -n "$SERVER_BIN" ]] || die "包内没有 llama-server；把 tar -tzf $TMP | head -50 的输出发我"
  cp -a "$(dirname "$SERVER_BIN")/." "$BIN_DIR"/; chmod +x "$BIN_DIR"/*
  rm -f "$TMP"
fi
"$BIN_DIR/llama-server" --version 2>&1 | head -2 || warn "二进制无法执行，可能是 glibc 或指令集不兼容"

# ---------- 5. 模型（入方向流量不计费，约 16 分钟）----------
if [[ ! -f "$MODEL_DIR/$MODEL_FILE" ]] || [[ $(stat -c%s "$MODEL_DIR/$MODEL_FILE") -ne $MODEL_SIZE ]]; then
  log "下载模型 $MODEL_FILE（$((MODEL_SIZE/1024/1024))MB，断点续传）"
  wget -c --timeout=30 --tries=3 -O "$MODEL_DIR/$MODEL_FILE.part" \
       "https://modelscope.cn/models/${MODEL_REPO}/resolve/master/$MODEL_FILE" \
    || wget -c --timeout=30 --tries=3 -O "$MODEL_DIR/$MODEL_FILE.part" \
       "https://hf-mirror.com/${MODEL_REPO}/resolve/main/$MODEL_FILE"
  mv -f "$MODEL_DIR/$MODEL_FILE.part" "$MODEL_DIR/$MODEL_FILE"
fi
log "校验 sha256"
echo "$MODEL_SHA  $MODEL_DIR/$MODEL_FILE" | sha256sum -c - >/dev/null || die "校验失败：删掉 $MODEL_DIR/$MODEL_FILE 重跑"
log "模型 OK"

# ---------- 6. 网页（内嵌，不需要任何本地文件）----------
cat > "$WEB_DIR/index.html" <<'QWEN_HTML_EOF'
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Qwen2.5-1.5B 对话</title>
<style>
  :root{
    --bg:#f6f7f9; --panel:#ffffff; --border:#e3e6ea; --text:#1c2024; --muted:#707885;
    --accent:#2f6fed; --accent-soft:#eaf1ff; --user:#2f6fed; --code-bg:#f2f4f7;
    --danger:#d94848; --warn:#b7791f; --warn-bg:#fdf6e3;
  }
  @media (prefers-color-scheme: dark){
    :root{
      --bg:#14161a; --panel:#1c1f24; --border:#2c3138; --text:#e6e8eb; --muted:#9aa3ae;
      --accent:#5b8ff9; --accent-soft:#1e2938; --user:#3b6fd4; --code-bg:#252a31;
      --danger:#e06c6c; --warn:#d8b36a; --warn-bg:#2a2416;
    }
  }
  *{box-sizing:border-box;}
  html,body{height:100%;margin:0;}
  body{
    background:var(--bg); color:var(--text); font:15px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI",
    "PingFang SC","Microsoft YaHei","Source Han Sans SC",sans-serif;
    display:flex; flex-direction:column;
  }
  header{
    display:flex; align-items:center; gap:10px; padding:10px 16px;
    background:var(--panel); border-bottom:1px solid var(--border);
  }
  header .dot{width:8px;height:8px;border-radius:50%;background:#3fb950;flex:none;}
  header .dot.off{background:#d94848;}
  header h1{font-size:14px;font-weight:600;margin:0;}
  header .sub{font-size:12px;color:var(--muted);}
  header .spacer{flex:1;}
  button{
    font:inherit;font-size:13px;cursor:pointer;border-radius:8px;border:1px solid var(--border);
    background:transparent;color:var(--text);padding:6px 12px;transition:.15s;
  }
  button:hover{background:var(--accent-soft);border-color:var(--accent);color:var(--accent);}
  button.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:500;}
  button.primary:hover{filter:brightness(1.08);color:#fff;}
  button:disabled{opacity:.5;cursor:not-allowed;}

  .qbar{
    padding:7px 16px;font-size:12.5px;background:var(--warn-bg);color:var(--warn);
    border-bottom:1px solid var(--border);text-align:center;
  }

  main{flex:1;overflow-y:auto;padding:20px 16px 8px;}
  .wrap{max-width:820px;margin:0 auto;display:flex;flex-direction:column;gap:16px;}

  .msg{display:flex;gap:10px;align-items:flex-start;}
  .msg .who{
    flex:none;width:28px;height:28px;border-radius:8px;display:grid;place-items:center;
    font-size:12px;font-weight:600;background:var(--code-bg);color:var(--muted);margin-top:2px;
  }
  .msg.user .who{background:var(--user);color:#fff;}
  .msg .body{
    background:var(--panel);border:1px solid var(--border);border-radius:10px;
    padding:10px 14px;min-width:0;overflow-wrap:anywhere;
  }
  .msg.user .body{background:var(--accent-soft);border-color:transparent;}
  .body p{margin:0 0 8px;} .body p:last-child{margin-bottom:0;}
  .body pre{
    background:var(--code-bg);border-radius:8px;padding:10px 12px;overflow-x:auto;margin:8px 0;
    font:13px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,"Courier New",monospace;
  }
  .body code{
    font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
    background:var(--code-bg);padding:1px 5px;border-radius:4px;
  }
  .body pre code{background:none;padding:0;}
  .body ul{margin:6px 0;padding-left:20px;}
  .meta{font-size:11px;color:var(--muted);margin-top:6px;}
  .cursor::after{content:"▌";color:var(--accent);animation:blink 1s steps(2) infinite;}
  @keyframes blink{50%{opacity:0;}}

  .empty{text-align:center;color:var(--muted);padding:40px 0;font-size:14px;line-height:2;}
  .empty b{color:var(--text);font-weight:600;}

  footer{background:var(--panel);border-top:1px solid var(--border);padding:12px 16px;}
  .inbar{max-width:820px;margin:0 auto;display:flex;gap:10px;align-items:flex-end;}
  textarea{
    flex:1;resize:none;font:inherit;color:var(--text);background:var(--bg);
    border:1px solid var(--border);border-radius:10px;padding:10px 12px;max-height:180px;
    outline:none;transition:.15s;
  }
  textarea:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft);}
  .hint{max-width:820px;margin:6px auto 0;font-size:11px;color:var(--muted);display:flex;gap:14px;flex-wrap:wrap;}

  dialog{
    border:1px solid var(--border);border-radius:12px;background:var(--panel);color:var(--text);
    padding:18px 20px;width:min(520px,92vw);
  }
  dialog::backdrop{background:rgba(0,0,0,.35);}
  dialog h3{margin:0 0 14px;font-size:15px;}
  .field{margin-bottom:12px;}
  .field label{display:block;font-size:12px;color:var(--muted);margin-bottom:4px;}
  .field input[type=text], .field textarea, .field select{
    width:100%;font:inherit;font-size:13px;color:var(--text);background:var(--bg);
    border:1px solid var(--border);border-radius:8px;padding:7px 9px;outline:none;
  }
  .field textarea{min-height:64px;resize:vertical;}
  .row{display:flex;gap:10px;}
  .row .field{flex:1;}
  .err{color:var(--danger);font-size:13px;white-space:pre-wrap;}
</style>
</head>
<body>
<header>
  <span class="dot" id="dot"></span>
  <h1>Qwen2.5-1.5B-Instruct</h1>
  <span class="sub" id="stat">连接中…</span>
  <span class="spacer"></span>
  <button id="btnCfg">参数</button>
  <button id="btnClear">清空</button>
</header>
<div class="qbar" id="qbar" hidden></div>

<main id="main">
  <div class="wrap" id="list"></div>
</main>

<footer>
  <div class="inbar">
    <textarea id="input" rows="1" placeholder="说点什么… Enter 发送，Shift+Enter 换行"></textarea>
    <button class="primary" id="btnSend">发送</button>
    <button id="btnStop" style="display:none">停止</button>
  </div>
  <div class="hint">
    <span>模型 qwen2.5-1.5b · CPU 推理</span>
    <span id="hintTemp">温度 0.7</span>
    <span>多人共用：回答越长，大家等得越久，建议 512 token 以内</span>
  </div>
</footer>

<dialog id="dlg">
  <h3>生成参数</h3>
  <div class="field">
    <label>System Prompt（角色设定）</label>
    <textarea id="sys">你是一个严谨、简洁的中文助手。回答准确，不确定的地方明确说不确定，不要编造。回答尽量简短。</textarea>
  </div>
  <div class="row">
    <div class="field">
      <label>温度 temperature</label>
      <input type="text" id="temp" value="0.7">
    </div>
    <div class="field">
      <label>最大输出 tokens</label>
      <input type="text" id="maxtok" value="512">
    </div>
  </div>
  <div class="field">
    <label>上下文携带轮数（多人共用时别开大）</label>
    <select id="turns">
      <option value="2">最近 2 轮（最省）</option>
      <option value="4" selected>最近 4 轮</option>
      <option value="6">最近 6 轮</option>
    </select>
  </div>
  <div style="text-align:right;margin-top:16px">
    <button id="btnSave" class="primary">保存</button>
  </div>
</dialog>

<script>
(function(){
  "use strict";
  const $ = id => document.getElementById(id);
  const API = "/v1/chat/completions";
  const LS_MSG = "qwen_chat_msgs_v1", LS_CFG = "qwen_chat_cfg_v1";

  let history = [];
  let cfg = { sys:"你是一个严谨、简洁的中文助手。回答准确，不确定的地方明确说不确定，不要编造。回答尽量简短。",
              temp:0.7, maxtok:512, turns:4 };
  let ctrl = null, busy = false;

  try{ cfg = Object.assign(cfg, JSON.parse(localStorage.getItem(LS_CFG)||"{}")); }catch(e){}
  try{ history = JSON.parse(localStorage.getItem(LS_MSG)||"[]"); }catch(e){}

  const esc = s => s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
  function md(src){
    let s = esc(src);
    const blocks = [];
    s = s.replace(/```(\w*)\n([\s\S]*?)```/g, (m, lang, code) => {
      blocks.push('<pre><code>' + code.replace(/\n$/,"") + '</code></pre>');
      return "\u0000B" + (blocks.length-1) + "\u0000";
    });
    s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    s = s.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
    s = s.replace(/^#{1,3}\s+(.+)$/gm, "<b>$1</b>");
    s = s.replace(/^\s*[-*]\s+(.+)$/gm, "• $1");
    const out = s.split(/\n{2,}/).map(p => p.trim() ? "<p>" + p.replace(/\n/g,"<br>") + "</p>" : "").join("");
    return out.replace(/\u0000B(\d+)\u0000/g, (m,i) => blocks[+i]);
  }

  function bubble(role, content, meta){
    const d = document.createElement("div");
    d.className = "msg " + role;
    d.innerHTML = '<div class="who">' + (role === "user" ? "我" : "AI") + '</div>'
                + '<div class="body"><div class="text"></div>' + (meta ? '<div class="meta">'+esc(meta)+'</div>' : '') + '</div>';
    d.querySelector(".text").innerHTML = md(content||"");
    return d;
  }
  function renderAll(){
    const list = $("list"); list.innerHTML = "";
    if(!history.length){
      list.innerHTML = '<div class="empty"><b>Qwen2.5-1.5B</b> · 15 亿参数，跑在一台 2 核 CPU 上<br>'
                     + '这台机器同时只能服务 2 个人，第 3 个人要排队<br>'
                     + '擅长分类、摘要、改写、结构化抽取；复杂推理会胡说，别当真<br>'
                     + '回答按字慢慢出，不是卡住了</div>';
      return;
    }
    history.forEach(m => list.appendChild(bubble(m.role, m.content, m.meta)));
    scrollDown();
  }
  const scrollDown = () => { const m = $("main"); m.scrollTop = m.scrollHeight; };

  /* ---------- 状态与排队 ---------- */
  function num(txt, name){
    const m = txt.match(new RegExp("^llamacpp:" + name + "\\s+([0-9.eE+]+)", "m"));
    return m ? Number(m[1]) : null;
  }
  async function probe(){
    try{
      const rm = await fetch("/v1/models", {cache:"no-store"});
      if(!rm.ok) throw new Error("status " + rm.status);
      $("dot").classList.remove("off");
      $("stat").textContent = "已连通 · CPU 推理";
      try{
        const rr = await fetch("/metrics", {cache:"no-store"});
        if(rr.ok){
          const t = await rr.text();
          const p = num(t, "requests_processing"), d = num(t, "requests_deferred");
          if(p !== null){
            const bar = $("qbar");
            bar.hidden = false;
            if(d && d > 0){
              bar.textContent = "当前 " + p + " 人正在生成，还有 " + d + " 人排队（前面每人约 20–60 秒）";
            }else{
              bar.textContent = "当前 " + p + " 人正在生成，空闲槽位 " + Math.max(0, 2 - p) + " 个";
            }
          }
        }
      }catch(e){}
    }catch(e){
      $("dot").classList.add("off");
      $("stat").textContent = (e.message === "status 401") ? "口令无效，请刷新页面" : "未连通";
      $("qbar").hidden = true;
    }
  }

  /* ---------- 发送 ---------- */
  async function send(){
    if(busy) return;
    const text = $("input").value.trim();
    if(!text) return;
    $("input").value = ""; autoGrow();
    pushMsg({role:"user", content:text});
    $("list").querySelectorAll(".empty").forEach(e=>e.remove());

    busy = true;
    $("btnSend").disabled = true; $("btnSend").style.display = "none"; $("btnStop").style.display = "";
    ctrl = new AbortController();

    const node = bubble("assistant", "");
    node.querySelector(".text").classList.add("cursor");
    $("list").appendChild(node); scrollDown();
    const textEl = node.querySelector(".text"), metaEl = node.querySelector(".meta");

    const t0 = performance.now();
    let acc = "", chars = 0, firstAt = 0;

    try{
      const payload = {
        model: "qwen2.5-1.5b",
        messages: [{role:"system", content:cfg.sys}]
                  .concat(history.slice(-cfg.turns*2))
                  .concat([{role:"user", content:text}]),
        temperature: Number(cfg.temp) || 0.7,
        max_tokens: Math.min(Number(cfg.maxtok) || 512, 1024),
        stream: true
      };
      const resp = await fetch(API, {
        method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify(payload), signal: ctrl.signal
      });
      if(resp.status === 429) throw new Error("请求太频繁了（每人每分钟最多 6 次），等几秒再发。");
      if(resp.status === 401) throw new Error("口令不对或已过期，刷新页面（Ctrl+F5）重新输入。");
      if(!resp.ok){
        const t = await resp.text();
        throw new Error("HTTP " + resp.status + "\n" + t.slice(0,300));
      }
      if(!resp.body) throw new Error("浏览器不支持流式读取");

      const reader = resp.body.getReader(), dec = new TextDecoder();
      let buf = "";
      while(true){
        const {done, value} = await reader.read();
        if(done) break;
        buf += dec.decode(value, {stream:true});
        const lines = buf.split("\n");
        buf = lines.pop();
        for(const line of lines){
          const s = line.trim();
          if(!s.startsWith("data:")) continue;
          const data = s.slice(5).trim();
          if(data === "[DONE]") continue;
          try{
            const j = JSON.parse(data);
            const d = j.choices && j.choices[0] && j.choices[0].delta;
            const piece = d && (d.content || "");
            if(piece){
              if(!firstAt){ firstAt = performance.now(); textEl.classList.remove("cursor"); }
              acc += piece; chars += piece.length;
              textEl.innerHTML = md(acc);
              const sec = (performance.now()-t0)/1000;
              const wait = firstAt ? ((firstAt-t0)/1000) : sec;
              metaEl.textContent = chars + " 字 · " + sec.toFixed(1) + " s · 约 "
                                 + (chars/Math.max(sec-wait,0.3)).toFixed(1) + " 字/s"
                                 + (wait > 3 ? " · 起始等待 " + wait.toFixed(0) + " s（可能排队）" : "");
              scrollDown();
            }
          }catch(e){}
        }
      }
      if(!acc.trim()) acc = "（没有输出内容，可能达到上下文上限，或参数异常）";
      metaEl.textContent = chars + " 字 · " + ((performance.now()-t0)/1000).toFixed(1) + " s";
      pushMsg({role:"assistant", content:acc, meta:metaEl.textContent});
    }catch(err){
      textEl.classList.remove("cursor");
      if(err.name === "AbortError"){
        if(acc.trim()) pushMsg({role:"assistant", content:acc, meta:"已中断"});
      }else{
        textEl.innerHTML = '<div class="err">' + esc(String(err.message||err)) + '</div>';
      }
    }finally{
      busy = false;
      $("btnStop").style.display = "none"; $("btnSend").style.display = "";
      $("btnSend").disabled = false; ctrl = null; $("input").focus();
      probe();
    }
  }

  function pushMsg(m){
    history.push(m);
    try{ localStorage.setItem(LS_MSG, JSON.stringify(history.slice(-40))); }catch(e){}
    renderAll();
  }

  const autoGrow = () => { const t = $("input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight,180) + "px"; };

  $("input").addEventListener("input", autoGrow);
  $("input").addEventListener("keydown", e => {
    if(e.key === "Enter" && !e.shiftKey && !e.isComposing){ e.preventDefault(); send(); }
  });
  $("btnSend").addEventListener("click", send);
  $("btnStop").addEventListener("click", () => { if(ctrl) ctrl.abort(); });
  $("btnClear").addEventListener("click", () => {
    if(history.length && !confirm("清空当前对话记录？")) return;
    history = []; try{ localStorage.removeItem(LS_MSG); }catch(e){} renderAll();
  });

  $("btnCfg").addEventListener("click", () => {
    $("sys").value = cfg.sys; $("temp").value = cfg.temp;
    $("maxtok").value = cfg.maxtok; $("turns").value = String(cfg.turns);
    $("dlg").showModal();
  });
  $("btnSave").addEventListener("click", () => {
    cfg.sys = $("sys").value || cfg.sys;
    cfg.temp = parseFloat($("temp").value) || 0.7;
    cfg.maxtok = Math.min(parseInt($("maxtok").value,10) || 512, 1024);
    cfg.turns = parseInt($("turns").value,10) || 4;
    try{ localStorage.setItem(LS_CFG, JSON.stringify(cfg)); }catch(e){}
    $("hintTemp").textContent = "温度 " + cfg.temp;
    $("dlg").close();
  });

  $("hintTemp").textContent = "温度 " + cfg.temp;
  renderAll(); probe(); setInterval(probe, 8000); autoGrow();
})();
</script>
</body>
</html>
QWEN_HTML_EOF
log "网页已写入 $WEB_DIR/index.html"

# ---------- 7. 运维工具（内嵌）----------
cat > /usr/local/bin/qwen-ctl <<'QWEN_CTL_EOF'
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
QWEN_CTL_EOF
chmod 755 /usr/local/bin/qwen-ctl
log "运维工具已装 /usr/local/bin/qwen-ctl"

# ---------- 8. systemd ----------
cat > /etc/systemd/system/qwen.service <<EOF
[Unit]
Description=${MODEL} (llama.cpp, ${PARALLEL}x${SLOT_CTX})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SVC_USER
Group=$SVC_USER
Environment="LD_LIBRARY_PATH=$BIN_DIR"
WorkingDirectory=$APP_DIR
# -c 为总上下文，按 --parallel 均分给各会话槽位
# -b 512 -ub 256：压低计算缓冲，1735MB 机器上能省下 100MB 左右
ExecStart=$BIN_DIR/llama-server \\
  --model $MODEL_DIR/$MODEL_FILE \\
  --alias $ALIAS \\
  --host 127.0.0.1 --port $PORT \\
  --ctx-size $CTX_TOTAL --parallel $PARALLEL \\
  --threads $THREADS --threads-batch $THREADS \\
  --batch-size 512 --ubatch-size 256 \\
  --jinja --metrics \\
  --log-file $LOG_DIR/server.log
Restart=always
RestartSec=5
LimitNOFILE=65535
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
# 内存不够时先杀模型，别杀跑了 39 天的 qq-todo-bot
OOMScoreAdjust=600
# CPU 让路，bot 的 00:10 / 03:20 / 周六 08:00 定时任务不被拖慢
CPUWeight=40
Nice=5
IOSchedulingClass=best-effort
IOSchedulingPriority=7

[Install]
WantedBy=multi-user.target
EOF

BOT_PROTECTED=0
if systemctl list-unit-files 2>/dev/null | grep -q "^${BOT_UNIT}.service"; then
  mkdir -p "/etc/systemd/system/${BOT_UNIT}.service.d"
  printf '[Service]\n# 由 qwen 部署脚本添加：降低被 OOM Killer 选中概率\nOOMScoreAdjust=-600\n' \
    > "/etc/systemd/system/${BOT_UNIT}.service.d/20-oom-protect.conf"
  BOT_PROTECTED=1
fi

systemctl daemon-reload
systemctl enable --now qwen.service

# ---------- 9. nginx：静态页 + API 反代 + 鉴权 + 限流 ----------
cat > /etc/nginx/conf.d/qwen-limits.conf <<'EOF'
# 每人每分钟最多 6 次提问，突发 3 次
limit_req_zone $binary_remote_addr zone=qwen_req:10m rate=6r/m;
limit_conn_zone $binary_remote_addr zone=qwen_conn:10m;
EOF

if [[ ! -f /etc/nginx/.htpasswd ]] || ! grep -q "^${AUTH_USER}:" /etc/nginx/.htpasswd 2>/dev/null; then
  NEW_PASS=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | head -c 12)
  # 用 -i 从 stdin 读口令，避免口令出现在进程参数里被 ps 看到；已有文件时不加 -c，避免覆盖其他账号
  if [[ -f /etc/nginx/.htpasswd ]]; then
    printf '%s\n' "$NEW_PASS" | htpasswd -i /etc/nginx/.htpasswd "$AUTH_USER" >/dev/null 2>&1
  else
    printf '%s\n' "$NEW_PASS" | htpasswd -i -c /etc/nginx/.htpasswd "$AUTH_USER" >/dev/null 2>&1
  fi
  PASS_IS_NEW=1
  # 口令落盘，root 独占：丢了不用重设，cat 一下就有
  (
    umask 077
    {
      printf '# Qwen 网页登录凭据（仅 root 可读）\n'
      printf '地址: http://127.0.0.1:%s（SSH 隧道转发，见 README）\n' "$PUB_PORT"
      printf '用户名: %s\n' "$AUTH_USER"
      printf '口令: %s\n' "$NEW_PASS"
      printf '生成时间: %s\n' "$(date '+%F %T')"
      printf '重设: qwen-ctl passwd %s\n' "$AUTH_USER"
    } > /root/qwen-login.txt
  )
else
  NEW_PASS=""; PASS_IS_NEW=0
fi

cat > /etc/nginx/sites-available/qwen <<EOF
server {
    listen 127.0.0.1:$PUB_PORT;      # 仅本机监听：测试期走 SSH 隧道，避免 Basic Auth 明文过公网
    server_name _;
    root $WEB_DIR;
    index index.html;

    auth_basic "Qwen Chat";
    auth_basic_user_file /etc/nginx/.htpasswd;

    limit_conn qwen_conn 2;
    limit_req_status 429;
    limit_conn_status 429;
    client_max_body_size 4m;

    location / { try_files \$uri /index.html; }
    location /v1/ {
        limit_req zone=qwen_req burst=3 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_buffering off;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
    }
    location = /health  { proxy_pass http://127.0.0.1:$PORT/health; }
    location = /metrics { proxy_pass http://127.0.0.1:$PORT/metrics; }
}
EOF
ln -sf /etc/nginx/sites-available/qwen /etc/nginx/sites-enabled/qwen
rm -f /etc/nginx/sites-enabled/default
# 注意：这里必须是 restart 不是 reload。listen 地址/端口变更时，旧 worker 还占着原地址，
# reload 会报 bind() 98 Address already in use 并整体不生效。
nginx -t && systemctl restart nginx

# ---------- 10. 健康检查 + 实测 ----------
log "等待模型加载（约 20–60 秒）"
ready=0
for i in $(seq 1 60); do
  curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && { ready=1; break; }
  sleep 3
done
[[ $ready -eq 1 ]] || { journalctl -u qwen -n 40 --no-pager; die "健康检查失败，详见 $LOG_DIR/server.log"; }

T0=$(date +%s%N)
RESP=$(curl -s "http://127.0.0.1:$PORT/v1/chat/completions" -H 'Content-Type: application/json' -d '{
  "model":"qwen2.5-1.5b","messages":[{"role":"user","content":"用一句话解释什么是自动化"}],
  "max_tokens":64,"temperature":0.3}')
T1=$(date +%s%N)
TOK=$(printf '%s' "$RESP" | grep -oE '"completion_tokens":[0-9]+' | tail -1 | cut -d: -f2)
ELAPSED=$(awk -v a="$T0" -v b="$T1" 'BEGIN{printf "%.2f",(b-a)/1000000000}')
TPS=$(awk -v t="${TOK:-0}" -v e="$ELAPSED" 'BEGIN{ if(e>0) printf "%.1f", t/e; else print "0" }')
log "实测：${TOK:-?} token / ${ELAPSED}s ≈ ${TPS} token/s"
free -m

IP=$(curl -s --max-time 3 http://100.100.100.200/latest/meta-data/eipv4 || true)
cat <<EOF

================ 部署完成 ================
地址（仅服务器本机监听）：http://127.0.0.1:$PUB_PORT
SSH 隧道：ssh -N -L $PUB_PORT:127.0.0.1:$PUB_PORT root@${IP:-<服务器公网IP>}
参数：$MODEL/$MODEL_QUANT · 接口模型名 $ALIAS · 并发 $PARALLEL × 上下文 $SLOT_CTX · 线程 $THREADS
服务：systemctl status qwen      日志：tail -f $LOG_DIR/server.log
EOF
if [[ "${PASS_IS_NEW:-0}" -eq 1 ]]; then
  printf '账号：%s\n口令：%s\n凭据已存：/root/qwen-login.txt（仅 root 可读，随时 cat 查看）\n' "$AUTH_USER" "$NEW_PASS"
else
  printf '账号：沿用 /etc/nginx/.htpasswd 里的 %s（口令未改）\n' "$AUTH_USER"
  printf '凭据若忘了：qwen-ctl passwd %s 重设，或 qwen-ctl login 看记录\n' "$AUTH_USER"
fi
cat <<EOF

【测试期访问】无需放行公网端口，nginx 只监听 127.0.0.1:$PUB_PORT。
  在本机建立隧道后打开 http://127.0.0.1:$PUB_PORT（Basic Auth 明文 HTTP 不能直接暴露公网；
  如确需公网访问，必须在外层套 TLS 反向代理）。

【日常】
  qwen-ctl status     # 服务 + 排队 + 内存
  qwen-ctl mem        # si/so 是否在换页（该降配的信号）
  qwen-ctl off / on   # 让路给周报 cron
  qwen-ctl passwd bob # 加一个账号
  qwen-ctl logs       # 跟日志

【升级为可并发版本】测试完要给人用时，一条命令切到 2 路 + Q3：
  PARALLEL=2 MODEL_QUANT=q3_k_m bash setup-qwen.sh
==========================================
EOF
