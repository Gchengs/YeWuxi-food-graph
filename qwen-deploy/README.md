# Qwen2.5-1.5B-Instruct 部署方案（v4 · 测试期 · 服务器自包含）

- 日期：2026-12-13
- 目标机：`<服务器公网IP>` · 华东1 · `ecs.e-c1m1.large` · 2 vCPU 共享 · 1735MB（可用 1240MB）· Swap 0 · 40G ESSD Entry · Ubuntu 26.04.1
- 阶段：测试期，低并发；服务跑在服务器上，**不依赖本地电脑做任何中转**
- 交付物：`setup-qwen.sh`（唯一需要传上服务器的文件，自包含）

---

## 1. 本阶段结论

**就一个文件，传上去跑一遍，完事。** 网页、运维工具、systemd、nginx 全在脚本里，模型和 llama.cpp 由脚本自己下。服务器上不需要任何本地文件，本地电脑只当浏览器用。

测试期配置：`Q4_K_M 权重 + 3072 上下文 + 单路并发`，理由是低并发时质量优先，且单路时计算缓冲最小。以后要放宽到两人同时用，一条命令切 `PARALLEL=2 + Q3_K_M`。

访问方式：nginx 只监听服务器 `127.0.0.1:8081`，测试期通过 SSH 隧道访问（Basic Auth 在明文 HTTP 下只是 base64，不能直接暴露公网）：
`ssh -N -L 8081:127.0.0.1:8081 root@<服务器公网IP>`，然后本机打开 `http://127.0.0.1:8081`。如确需公网访问，必须在外层套 TLS 反向代理。

---

## 2. 交付物

| 文件 | 作用 | 要不要传服务器 |
|---|---|---|
| **`setup-qwen.sh`** | 一键部署，内嵌网页 + `qwen-ctl` + systemd + nginx | **只传这一个** |
| `web/index.html` | 聊天页源文件（已内嵌进上面那个脚本，留作维护） | 不用 |
| `qwen-ctl.sh` | 运维工具源文件（已内嵌） | 不用 |
| `setup-qwen.in` | 生成脚本用的模板，改完网页后可重新生成 | 不用 |

脚本是**幂等**的：重复跑不会重复建 swap、不会重下已校验过的模型、口令只在缺失时生成。

---

## 3. 把脚本送上服务器（三条路，都不用本地工具链）

**推荐 A：阿里云控制台 → 实例 → 远程连接 / Workbench（网页终端）→ 顶部"上传文件"**，把 `setup-qwen.sh` 传到 `/root/`。浏览器即可，本地不装任何东西。

B：如果终端不支持上传，用网页终端里的"粘贴"，在新文件里粘进去：

```bash
cat > /root/setup-qwen.sh <<'PASTE_EOF'
   （把 setup-qwen.sh 全文粘在这里）
PASTE_EOF
bash /root/setup-qwen.sh
```

C：你本来就有 `~/.ssh/id_ed25519` 免密登录，用 scp 传也行（这条才用到本地电脑，非必需）：

```bash
scp "C:/Users/gcs20/Desktop/ai agent/qwen-deploy/setup-qwen.sh" root@<服务器公网IP>:/root/
```

---

## 4. 部署步骤

```bash
# 1) 传上去之后，在服务器终端执行
bash /root/setup-qwen.sh
#    约 20 分钟，绝大部分时间在下载 1.04GB 模型（入方向不计费，实测 8.7Mbps）

# 2) 不需要放行公网端口：nginx 只监听 127.0.0.1:8081，8080 也只听 127.0.0.1

# 3) 本机建立 SSH 隧道后打开 http://127.0.0.1:8081
ssh -N -L 8081:127.0.0.1:8081 root@<服务器公网IP>
#    弹框输入脚本打印的账号口令（随机 12 位，只显示一次）
```

脚本会把这几件事做完：查规格 → 按内存选量化 → 建 2G swap → 下 llama.cpp（4 个源重试）→ 下模型并校验 sha256 → 写网页 → 装 `qwen-ctl` → 写 systemd（含 OOM/CPU 让路）→ 给 bot 加 OOM 保护 drop-in → 配 nginx（鉴权 + 限流）→ 健康检查 → 实测一条 token/s 并打印。

### 4.1 那个"口令"到底是什么

它是**网页的登录口令，不是服务器密码、也不是阿里云账号密码**。

测试期 nginx 只监听 `127.0.0.1:8081`，但外层仍保留 HTTP Basic Auth，作为走 SSH 隧道或以后加 TLS 时的第二道门槛：浏览器打开页面时弹一个系统对话框（标题 `Qwen Chat`），用户名 `qwen`，密码是脚本随机生成的 12 位串——**它同时会被写进 `/root/qwen-login.txt`（600），所以不用背，`qwen-ctl login` 随时能查**。不要把 Basic Auth 直接暴露在明文 HTTP 公网上。

| 情况 | 怎么办 |
|---|---|
| **忘记 / 想再看一眼** | `qwen-ctl login` —— 直接读 `/root/qwen-login.txt`（仅 root 可读，不用靠脑子记） |
| 想设成自己好记的口令 | `printf '%s\n' '你的口令' \| htpasswd -i /etc/nginx/.htpasswd qwen && systemctl reload nginx`（用 `-i` 避免口令出现在进程参数里） |
| 要彻底换一个随机口令 | `qwen-ctl passwd qwen`，打印新口令并更新上面的凭据文件，旧的立刻失效 |
| 想加一个人 | `qwen-ctl passwd bob`，把"用户名+口令"发给他 |
| 测试期干脆不要口令 | 把 nginx 配置里 `auth_basic` 那两行注释掉 + `systemctl reload nginx`（**不推荐**：仅限可信本机/隧道环境） |

所以不需要"背下来"：生成时脚本会把地址、用户名、口令、生成时间写进 `/root/qwen-login.txt`，权限 600。丢了就 `qwen-ctl login`，改了密码它会自动更新这个文件。

记在密码管理器或便签里都行，它只影响这个网页，泄露了也不影响服务器本身。

---

## 5. 测试期配置为什么是这样

| 决策 | 值 | 理由 |
|---|---|---|
| 量化 | Q4_K_M（1.04GB） | 低并发时质量优先；单路内存 ≈ 1330–1410MB，靠 2G swap 顶住 |
| 上下文 | 3072 | 2048 聊几轮就吃满；3072 的 KV 只占 43MB，代价很小 |
| 并发 | 1 | 单路时计算缓冲最小、延迟最低 |
| 线程 | 2 | 2 vCPU 全给推理；bot 空闲时 CPU 基本不冲突 |
| 缓冲 | b512 / ub256 | 比默认省约 100MB 匿名内存 |

要切到两人同时用：`PARALLEL=2 MODEL_QUANT=q3_k_m bash /root/setup-qwen.sh`（内存账：并行 2 时 Q4 会持续换页，必须配 Q3）。

---

## 6. 验收清单

- [ ] `curl -s http://127.0.0.1:8080/health` → 200
- [ ] 浏览器打开公网地址 **必须弹口令框**；不弹说明鉴权没生效，立刻停下检查
- [ ] 页面能正常出字，`meta` 里的"字/s"记下来（这是唯一该采信的速度）
- [ ] `qwen-ctl status` 显示服务 running、排队 0
- [ ] `free -m` available > 40MB，`Swap used` < 400MB
- [ ] `qwen-ctl mem` 里 `si/so` 空闲为 0（非 0 就是在拿磁盘当内存）
- [ ] `systemctl is-active qq-todo-bot` 仍是 active（bot 没被牵连）
- [ ] 重启一次后 `qwen` 与 `qq-todo-bot` 都自启

---

## 7. 运维（都在服务器上，一条命令）

```bash
qwen-ctl status      # 服务状态 + 排队人数 + RSS + 内存
qwen-ctl mem         # 换页情况，判断该不该降配
qwen-ctl logs        # 跟日志
qwen-ctl off / on    # 让路给周六 08:00 周报、03:20 备份
qwen-ctl passwd bob  # 加账号（发给对方 用户名+口令）
qwen-ctl deluser bob
qwen-ctl test        # 打一条请求看响应
```

---

## 8. 风险与坑

1. **明文 Basic Auth 不能上公网**。当前默认只监听 `127.0.0.1:8081`，走 SSH 隧道；若以后把 `listen` 改成公网地址，必须先套 TLS 反向代理，并保留强口令 + 每 IP 6 次/分限流，别为了"方便"把 `auth_basic` 注释掉。
2. **OOM 仍可能牵连 bot**。优先级反转（qwen=600 / bot=-600）+ 2G swap 只是让内核"先杀我"。`journalctl -u qq-todo-bot` 出现 restart 就 `qwen-ctl off`。
3. **ESSD Entry 换页**。IOPS 基础约 8000，权重页被换出后速度从 6 掉到 1–2，判据是 `si/so`。
4. **1.5B 会编**。抽取、分类、改写、简单问答可以；专业问题它会自信地胡说，测试时别拿它的答案当事实。
5. **到期** 2027-11-03，届时不再 0 元。

---

## 9. 回滚（不想要了就三行）

```bash
systemctl disable --now qwen && rm -f /etc/systemd/system/qwen.service
rm -f /etc/nginx/sites-enabled/qwen /etc/nginx/conf.d/qwen-limits.conf && systemctl reload nginx
rm -rf /opt/qwen /var/log/qwen /usr/local/bin/qwen-ctl && swapoff /swapfile && rm -f /swapfile
```

---

## 10. 需要你确认

1. 口令记下来了吗？丢了就 `qwen-ctl passwd qwen` 重设（旧口令同时失效）。
2. 测试期默认**不开放公网**：nginx 只监听 `127.0.0.1:8081`，通过 SSH 隧道访问，无需改安全组；如确需公网访问，请先加 TLS 反向代理。
3. 跑完把 `qwen-ctl status`、`free -m`、`qwen-ctl mem` 三条输出贴回来，我判定 Q4 站不站得住。
