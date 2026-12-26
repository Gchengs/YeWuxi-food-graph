# 问卷调研工具（`yewuxi/tools/survey/`）

来源：贡献者 nova-link-072 的提交 `1087f10`（原文件 `app.py` / `survey.html` / `admin.html` / `requirements.txt` 直接放在仓库根目录）。2026-11-30 归入 `tools/survey/`；2026-12-25 批次补了口令比较、请求体排空、IP 解析与 CSV 导出加固，并新增 `tests/test_survey.py`。

## 这是什么

一个纯 Python 标准库的本地问卷系统：问卷页 + 统计后台 + SQLite 落库 + CSV 导出。**与主应用（`app/server.py`，端口 8000）是两个独立进程**，靠端口区分，互不引用。

## 启动

```bash
cd yewuxi/tools/survey
python app.py            # 问卷 http://localhost:3000  后台 http://localhost:3000/admin
```

- 后台默认密码 `admin888`，可用环境变量覆盖：`ADMIN_PASSWORD=*** python app.py`。管理页登录后用 `X-Admin-Password` 请求头携带口令，不把口令写进 URL；`GET /api/stats?pwd=…` 仅为旧链接保留。
- 端口从 `PORT`（默认 3000）起，被占用时自动顺延最多 10 个；`NO_BROWSER=1` 可禁止自动打开浏览器。
- 数据落在 `tools/survey/data/survey.db`（相对 `tools/survey/`；测试通过替换 `DATA_DIR` / `DB_PATH` 隔离），删掉即重置。该目录已被 `.gitignore` 排除。
- 题目定义在 `app.py` 的 `QUESTIONS` 里，改这里即同时改问卷和后台。

## 为什么放进主仓库

`README.md` §5 把「真实用户研究」列为从演示转试点的前置条件，仓库此前没有承载问卷的工具。这份提交正好补上，且零依赖、可离线跑。

## 边界与加固

- 没有接主应用的数据：导出的 CSV 需要人工整理，不存在自动回写 `data/frozen.json` 的通道。
- 仍是单一共享口令、无账号体系；`HOST = '0.0.0.0'` 允许局域网访问，**只在可信局域网内使用**，不要暴露到公网。
- 已加固：口令用常量时间比较并支持非 ASCII 字符；只信任本机回环传来的 `X-Forwarded-For`；CSV 导出对公式注入加前缀转义；畸形/超长/带 `Transfer-Encoding` 的请求体直接关闭连接，HTTP/1.1 keep-alive 不残留未读请求体。
- 单元测试见 `tests/test_survey.py`，随 `python -m unittest discover -s tests` 一起执行。
