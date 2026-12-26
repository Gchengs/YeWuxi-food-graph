#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
无锡旅行智能体问卷调查 —— 本地问卷系统（纯 Python 标准库，无需安装依赖）

启动方式：
    双击「启动问卷.bat」，或在命令行执行  python app.py

访问地址：
    问卷页  http://localhost:3000
    统计后台 http://localhost:3000/admin
    后台默认密码 admin888（可用环境变量 ADMIN_PASSWORD 覆盖）

数据存放在 data/survey.db，导出 CSV 在统计后台点击按钮即可。
"""

import csv
import hmac
import io
import ipaddress
import json
import os
import socket
import sqlite3
import sys
import threading
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# ============================ 基础配置 ============================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "survey.db")

SURVEY_TITLE = "无锡旅行智能体调研"
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin888")
BASE_PORT = int(os.environ.get("PORT", "3000"))
HOST = "0.0.0.0"  # 允许同一局域网内的手机、电脑访问

# ============================ 问卷题目 ============================
# 如需改题，直接修改这里的 title / options 即可，页面与后台会自动同步。

QUESTIONS = [
    {
        "id": 1,
        "type": "single",
        "title": "如果有一款专门针对无锡旅游的智能体，你是否愿意尝试使用？",
        "options": ["是", "否"],
    },
    {
        "id": 2,
        "type": "multi",
        "title": "你希望该智能体为你提供哪些服务？",
        "options": [
            "景点路线规划",
            "美食推荐，避坑",
            "讲解无锡历史，文化景点",
            "酒店，民宿推荐",
        ],
    },
    {
        "id": 3,
        "type": "single",
        "title": "你更偏好智能体以哪种形式与你交互？",
        "options": ["文字聊天", "语音对话", "图文卡片推荐", "视频引导"],
    },
    {
        "id": 4,
        "type": "multi",
        "title": "使用智能体时，你最担心什么问题？",
        "options": [
            "路线推荐不符合喜好",
            "信息过时",
            "回答不够人性化",
            "泄露隐私",
        ],
    },
    {
        "id": 5,
        "type": "single",
        "title": "你是否希望这个无锡智能体可以根据你的情况定制行程？",
        "options": ["强烈需要", "有就更好，没有也没关系", "不需要"],
    },
    {
        "id": 6,
        "type": "multi",
        "title": "你希望该智能体区分不同游玩风格吗？",
        "options": ["休闲漫游", "美食打卡", "人文历史研学"],
    },
    {
        "id": 7,
        "type": "single",
        "title": "使用智能体时，哪一项交互体验你最看重？",
        "options": ["回答简洁", "语言亲切自然", "配图直观好看", "响应速度快"],
    },
    {
        "id": 8,
        "type": "multi",
        "title": "除景点美食外，你希望智能体验能够帮助你解决哪些问题？",
        "options": [
            "停车位置与收费",
            "寄行李地点",
            "酒店推荐",
            "卫生间，饮水点位置",
            "特产避坑，伴手礼挑选",
        ],
    },
    {
        "id": 9,
        "type": "multi",
        "title": "你觉得智能体还需要具备什么特色，才能适配本地旅游？",
        "options": [
            "熟悉无锡本地小众点位",
            "熟悉地道的老街，避免网红溢价餐饮",
            "掌握本地活动，花期预告",
        ],
    },
    {
        "id": 10,
        "type": "text",
        "title": "你对智能体还有哪些建议？",
        "options": [],
    },
]

# ============================ 数据库 ============================


def get_db():
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    with conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS submissions (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                ip         TEXT,
                answers    TEXT NOT NULL
            )
            """
        )
    conn.close()


def save_submission(answers, ip):
    conn = get_db()
    try:
        with conn:
            conn.execute(
                "INSERT INTO submissions (created_at, ip, answers) VALUES (?, ?, ?)",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), ip, json.dumps(answers, ensure_ascii=False)),
            )
    finally:
        conn.close()


def clear_submissions():
    conn = get_db()
    try:
        with conn:
            conn.execute("DELETE FROM submissions")
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'submissions'")
    finally:
        conn.close()


def submission_count():
    conn = get_db()
    try:
        row = conn.execute("SELECT COUNT(*) AS n FROM submissions").fetchone()
    finally:
        conn.close()
    return row["n"] if row else 0


# ============================ 校验与统计 ============================


def public_questions():
    return [
        {"id": q["id"], "type": q["type"], "title": q["title"], "options": q["options"]}
        for q in QUESTIONS
    ]


def validate_answers(raw):
    if not isinstance(raw, dict):
        return None, "提交数据格式不正确"
    cleaned = {}
    for q in QUESTIONS:
        key = str(q["id"])
        value = raw.get(key)

        if q["type"] == "text":
            if not isinstance(value, str):
                value = ""
            value = value.strip()
            if len(value) > 600:
                return None, "第 %d 题内容过长（最多 600 字）" % q["id"]
            if not value:
                return None, "请完成第 %d 题" % q["id"]
            cleaned[key] = value

        elif q["type"] == "single":
            if value not in q["options"]:
                return None, "请完成第 %d 题" % q["id"]
            cleaned[key] = value

        else:  # multi
            if not isinstance(value, list) or not value:
                return None, "请完成第 %d 题" % q["id"]
            picked = []
            for item in value:
                if item not in q["options"]:
                    return None, "第 %d 题选项不合法" % q["id"]
                if item not in picked:
                    picked.append(item)
            cleaned[key] = picked
    return cleaned, None


def build_stats():
    conn = get_db()
    try:
        rows = conn.execute("SELECT created_at, answers FROM submissions ORDER BY id DESC").fetchall()
    finally:
        conn.close()

    total = len(rows)
    today = datetime.now().strftime("%Y-%m-%d")
    today_count = sum(1 for r in rows if r["created_at"].startswith(today))

    counts = {}
    for q in QUESTIONS:
        counts[q["id"]] = {opt: 0 for opt in q["options"]}

    texts = []
    multi_total = 0
    valid = 0

    for row in rows:
        try:
            ans = json.loads(row["answers"])
        except Exception:
            continue
        if not isinstance(ans, dict):
            continue
        valid += 1
        for q in QUESTIONS:
            value = ans.get(str(q["id"]))
            if q["type"] == "single" and isinstance(value, str):
                if value in counts[q["id"]]:
                    counts[q["id"]][value] += 1
            elif q["type"] == "multi" and isinstance(value, list):
                multi_total += len(value)
                for item in value:
                    if item in counts[q["id"]]:
                        counts[q["id"]][item] += 1
            elif q["type"] == "text" and isinstance(value, str) and value.strip():
                texts.append({"time": row["created_at"], "text": value.strip()})

    question_stats = []
    for q in QUESTIONS:
        item = {
            "id": q["id"],
            "type": q["type"],
            "title": q["title"],
            "options": q["options"],
            "counts": [counts[q["id"]].get(opt, 0) for opt in q["options"]],
            "answered": valid,
        }
        if q["type"] == "text":
            item["texts"] = texts[:300]
        question_stats.append(item)

    days = [
        (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        for i in range(6, -1, -1)
    ]
    trend = [
        {"date": d, "count": sum(1 for r in rows if r["created_at"].startswith(d))}
        for d in days
    ]

    yes_count = counts[1].get("是", 0)
    avg_choices = round(multi_total / valid, 1) if valid else 0

    return {
        "title": SURVEY_TITLE,
        "total": total,
        "today": today_count,
        "yesRate": round(yes_count / valid * 100, 1) if valid else 0,
        "avgChoices": avg_choices,
        "trend": trend,
        "questions": question_stats,
    }


def lan_addresses():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ips.add(sock.getsockname()[0])
        sock.close()
    except Exception:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127.") and not ip.startswith("169.254."))


def server_info(port):
    return {
        "local": "http://localhost:%d" % port,
        "lan": ["http://%s:%d" % (ip, port) for ip in lan_addresses()],
        "admin": "http://localhost:%d/admin" % port,
    }


# ============================ HTTP 服务 ============================


def password_matches(candidate):
    # compare_digest 对含非 ASCII 字符的 str 会抛 TypeError；统一转 UTF-8 bytes 比较
    if not isinstance(candidate, str):
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), str(ADMIN_PASSWORD).encode("utf-8"))


def resolve_client_ip(peer, forwarded):
    # 仅信任本机回环（前置反代）传来的 X-Forwarded-For，避免局域网直连时伪造来源 IP
    candidate = peer
    if peer in ("127.0.0.1", "::1") and forwarded:
        candidate = forwarded.split(",")[0].strip()
    for value in (candidate, peer):
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            continue
    return ""


def csv_safe(value):
    text = "" if value is None else str(value)
    if text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


class SurveyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WuxiSurvey/1.0"

    def handle(self):
        # 浏览器关闭页面时可能主动断开连接，忽略此类异常，保持控制台整洁
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass

    # -------------------- 输出工具 --------------------

    def _send(self, status, body, content_type="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, status=200):
        self._send(status, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    def _html(self, filename):
        with open(os.path.join(WEB_DIR, filename), "r", encoding="utf-8") as file:
            self._send(200, file.read(), "text/html; charset=utf-8")

    def _read_json(self):
        # HTTP/1.1 长连接下未读走的请求体会污染下一次请求解析，超限或非法长度必须直接关闭连接
        self._body_read = False
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            self._body_read = True
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.close_connection = True
            self._body_read = True
            return None
        if length < 0 or length > 64 * 1024:
            self.close_connection = True
            self._body_read = True
            return None
        if length == 0:
            self._body_read = True
            return None
        try:
            raw = self.rfile.read(length)
        except OSError:
            self.close_connection = True
            self._body_read = True
            return None
        self._body_read = True
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None

    def _consume_remaining(self):
        if getattr(self, "_body_read", False):
            return
        self._body_read = True
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.close_connection = True
            return
        if self.headers.get("Transfer-Encoding") or length < 0 or length > 64 * 1024:
            self.close_connection = True
            return
        if length:
            try:
                self.rfile.read(length)
            except OSError:
                self.close_connection = True

    def _is_admin(self, query):
        password = self.headers.get("X-Admin-Password") or ""
        if not password and query:
            password = (query.get("pwd") or [""])[0]
        return password_matches(password)

    # -------------------- 路由 --------------------

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path, query = parsed.path, parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                return self._html("survey.html")
            if path in ("/admin", "/admin/"):
                return self._html("admin.html")
            if path == "/api/questions":
                return self._json({"ok": True, "title": SURVEY_TITLE, "questions": public_questions()})
            if path == "/api/stats":
                if not self._is_admin(query):
                    return self._json({"ok": False, "error": "密码错误或未登录"}, 401)
                return self._json(
                    {
                        "ok": True,
                        "stats": build_stats(),
                        "info": server_info(self.server.server_port),
                    }
                )
            if path == "/api/export":
                if not self._is_admin(query):
                    return self._json({"ok": False, "error": "密码错误或未登录"}, 401)
                return self._export_csv()
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            return self._json({"ok": False, "error": "页面不存在"}, 404)
        except Exception as exc:
            self.close_connection = True
            print("GET 处理出错:", exc)
            return self._json({"ok": False, "error": "服务器内部错误"}, 500)

    def do_POST(self):
        self._body_read = False
        try:
            path = urlparse(self.path).path

            if path == "/api/login":
                data = self._read_json()
                ok = isinstance(data, dict) and password_matches(data.get("password"))
                self._consume_remaining()
                if ok:
                    return self._json({"ok": True})
                return self._json({"ok": False, "error": "密码不正确"}, 401)

            if path == "/api/submit":
                data = self._read_json()
                answers = data.get("answers") if isinstance(data, dict) else None
                cleaned, error = validate_answers(answers)
                self._consume_remaining()
                if error:
                    return self._json({"ok": False, "error": error}, 400)
                ip = resolve_client_ip(self.client_address[0], self.headers.get("X-Forwarded-For"))
                save_submission(cleaned, ip)
                print("[%s] 新增问卷 1 份，累计 %d 份" % (datetime.now().strftime("%H:%M:%S"), submission_count()))
                return self._json({"ok": True})

            if path == "/api/clear":
                ok = self._is_admin(parse_qs(urlparse(self.path).query))
                self._consume_remaining()
                if not ok:
                    return self._json({"ok": False, "error": "密码错误或未登录"}, 401)
                clear_submissions()
                print("[%s] 已清空全部问卷数据" % datetime.now().strftime("%H:%M:%S"))
                return self._json({"ok": True})

            self._consume_remaining()
            return self._json({"ok": False, "error": "接口不存在"}, 404)
        except Exception as exc:
            self.close_connection = True
            print("POST 处理出错:", exc)
            return self._json({"ok": False, "error": "服务器内部错误"}, 500)

    # -------------------- CSV 导出 --------------------

    def _export_csv(self):
        conn = get_db()
        try:
            rows = conn.execute("SELECT created_at, ip, answers FROM submissions ORDER BY id ASC").fetchall()
        finally:
            conn.close()

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            ["序号", "提交时间", "IP"] + ["Q%d %s" % (q["id"], q["title"]) for q in QUESTIONS]
        )
        for index, row in enumerate(rows, 1):
            try:
                answers = json.loads(row["answers"])
            except Exception:
                answers = {}
            if not isinstance(answers, dict):
                answers = {}
            line = [index, csv_safe(row["created_at"]), csv_safe(row["ip"] or "")]
            for q in QUESTIONS:
                value = answers.get(str(q["id"]), "")
                if isinstance(value, list):
                    value = "；".join(str(v) for v in value)
                line.append(csv_safe(value))
            writer.writerow(line)

        body = ("\ufeff" + buffer.getvalue()).encode("utf-8")
        filename = "wuxi_survey_%s.csv" % datetime.now().strftime("%Y%m%d_%H%M%S")
        self._send(
            200,
            body,
            "text/csv; charset=utf-8",
            {"Content-Disposition": 'attachment; filename="%s"' % filename},
        )

    def log_message(self, fmt, *args):
        pass  # 保持控制台整洁，只打印关键事件


# ============================ 启动 ============================


def start():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    init_db()

    httpd = None
    port = BASE_PORT
    for candidate in range(BASE_PORT, BASE_PORT + 10):
        try:
            httpd = ThreadingHTTPServer((HOST, candidate), SurveyHandler)
            port = candidate
            break
        except OSError:
            continue

    if httpd is None:
        print("启动失败：端口 %d-%d 均被占用，请关闭占用程序后重试。" % (BASE_PORT, BASE_PORT + 9))
        input("按回车键退出...")
        sys.exit(1)

    info = server_info(port)
    print("=" * 56)
    print("  %s  已启动" % SURVEY_TITLE)
    print("-" * 56)
    print("  问卷地址 : %s" % info["local"])
    print("  统计后台 : %s" % info["admin"])
    print("  后台密码 : %s" % ADMIN_PASSWORD)
    if info["lan"]:
        print("  局域网分享 : %s" % "  ".join(info["lan"]))
    else:
        print("  局域网分享 : 未检测到可用网卡，请检查网络连接")
    print("-" * 56)
    print("  手机与电脑连接同一 WiFi，即可通过局域网地址填写问卷")
    print("  关闭本窗口或按 Ctrl+C 即可停止服务")
    print("=" * 56)

    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(info["local"])).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    start()
