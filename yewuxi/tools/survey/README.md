# 问卷调研工具（`yewuxi/tools/survey/`）

来源：贡献者 nova-link-072 的提交 `1087f10`（原文件 `app.py` / `survey.html` / `admin.html` / `requirements.txt` 直接放在仓库根目录）。2026-11-30 归入 `tools/survey/`，内容未改，只调整了目录。

## 这是什么

一个纯 Python 标准库的本地问卷系统：问卷页 + 统计后台 + SQLite 落库 + CSV 导出。**与主应用（`app/server.py`，端口 8000）是两个独立进程**，靠端口区分，互不引用。

## 启动

```bash
cd yewuxi/tools/survey
python app.py            # 问卷 http://localhost:3000  后台 http://localhost:3000/admin
```

- 后台默认密码 `admin888`，可用环境变量覆盖：`ADMIN_PASSWORD=*** python app.py`。
- 端口从 `PORT`（默认 3000）起，被占用时自动顺延最多 10 个。
- 数据落在 `data/survey.db`；删掉即重置。该目录已被 `.gitignore` 排除。
- 题目定义在 `app.py` 的 `QUESTIONS` 里，改这里即同时改问卷和后台。

## 为什么放进主仓库

`README.md` §5 把「真实用户研究」列为从演示转试点的前置条件，仓库此前没有承载问卷的工具。这份提交正好补上，且零依赖、可离线跑。

## 边界（并入时未做的事）

- 没有接主应用的数据：导出的 CSV 需要人工整理，不存在自动回写 `data/frozen.json` 的通道。
- 没有做鉴权加固：`ADMIN_PASSWORD` 是单一共享口令，`HOST = '0.0.0.0'` 允许局域网访问。**只在可信局域网内使用**，不要暴露到公网。
- 没有单元测试；它不在 `tests/` 的覆盖范围内，CI 不校验它。
