"""G2「可演示」闸门：三个页面可点、10 条查询出结果、20 张酒店卡、数据版本一致。

用法：
    python scripts/gate_g2.py
    python scripts/gate_g2.py --out data/g2/g2_metrics.json

口径：
- G1 必须先 pass，且 G1 记录的 data sha256 必须与当前 candidates.json 一致；否则 G2 直接 blocked。
- 三个页面指 H5 顶栏三个视图：问一句 / 今晚找店 / 数据可视化（酒店卡与夜间路线入口
  已合并进相应视图，不再单独占 tab）；脚本从 HTTP 拉取首页，校验三个 data-view 按钮与
  对应的 data-view-panel 都在服务端真实返回的 HTML 里。
- 10 条查询全部要求返回至少 1 家 A 级店，并与规则引擎结果逐条比对数量。
- 酒店卡要求 20 张、2 条精选路线；每张卡必须有真实 booking_url（非 xxxx 占位）与 disclosure。
- 本闸门是软件与数据口径检查，不等于真实用户测试或门店审计。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import threading
import urllib.request
from datetime import datetime, timezone
from http.server import HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.domain import Query, recommend  # noqa: E402
from app.server import make_handler  # noqa: E402
from app.storage import Repository  # noqa: E402

CANDIDATES = ROOT / "data" / "candidates.json"
G1_METRICS = ROOT / "data" / "golden" / "g1_metrics.json"
E2E_REPORT = ROOT / "data" / "e2e" / "report.json"
DEFAULT_OUT = ROOT / "data" / "g2" / "g2_metrics.json"

QUERIES = [
    ("H01 夜宵默认", {"hotel_id": "H01", "at": "2026-12-05T22:30:00+08:00", "budget": "200", "max_walk_minutes": "20"}),
    ("H01 避海鲜", {"hotel_id": "H01", "at": "2026-12-05T22:30:00+08:00", "budget": "200", "max_walk_minutes": "20", "avoid": "seafood"}),
    ("H01 凌晨跨夜", {"hotel_id": "H01", "at": "2026-12-06T01:00:00+08:00", "budget": "200", "max_walk_minutes": "20"}),
    ("H01 面食午市", {"hotel_id": "H01", "at": "2026-12-06T12:00:00+08:00", "budget": "200", "max_walk_minutes": "20", "category": "面食"}),
    ("H02 小笼馄饨", {"hotel_id": "H02", "at": "2026-12-06T12:00:00+08:00", "budget": "40", "max_walk_minutes": "15", "category": "小笼馄饨"}),
    ("H02 严格预算", {"hotel_id": "H02", "at": "2026-12-06T12:00:00+08:00", "budget": "20", "max_walk_minutes": "15"}),
    ("H02 预算边界", {"hotel_id": "H02", "at": "2026-12-06T12:00:00+08:00", "budget": "28", "max_walk_minutes": "15", "category": "小笼馄饨"}),
    ("H02 30 元午餐", {"hotel_id": "H02", "at": "2026-12-06T12:00:00+08:00", "budget": "30", "max_walk_minutes": "15"}),
    ("H03 夜宵", {"hotel_id": "H03", "at": "2026-12-06T22:30:00+08:00", "budget": "150", "max_walk_minutes": "25"}),
    ("H05 深夜", {"hotel_id": "H05", "at": "2026-12-06T23:00:00+08:00", "budget": "150", "max_walk_minutes": "25"}),
]

PAGES = [
    ("问一句", 'data-view="ask"', 'data-view-panel="ask"'),
    ("今晚找店", 'data-view="explore"', 'data-view-panel="explore"'),
    ("数据可视化", 'data-view="data"', 'data-view-panel="data"'),
]


def http_get(base: str, path: str, params: dict | None = None):
    url = base + path
    if params:
        from urllib.parse import urlencode
        url += "?" + urlencode(params)
    with urllib.request.urlopen(url, timeout=15) as response:
        if response.status != 200:
            raise AssertionError(f"{path} returned HTTP {response.status}")
        return response.read()


def check(item_id: str, name: str, passed: bool, detail: str, checks: list) -> None:
    # 只记录不抛：首项失败就中断会让 --out 永远写不出来，失败项与已通过项都拿不到证据。
    checks.append({"id": item_id, "name": name, "pass": bool(passed), "detail": detail})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G2 可演示闸门")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    raw = CANDIDATES.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    digest = hashlib.sha256(raw).hexdigest()
    checks: list[dict] = []
    g1 = json.loads(G1_METRICS.read_text(encoding="utf-8")) if G1_METRICS.exists() else {}
    e2e = json.loads(E2E_REPORT.read_text(encoding="utf-8")) if E2E_REPORT.exists() else {}
    non_empty = 0
    detail_rows: list[dict] = []

    with tempfile.TemporaryDirectory() as tmp:
        repository = Repository(Path(tmp) / "g2.sqlite3", CANDIDATES)
        server = HTTPServer(("127.0.0.1", 0), make_handler(repository))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            # G1 前置
            check("G2-0", "G1 已通过且数据哈希一致",
                  g1.get("status") == "pass" and g1.get("data", {}).get("sha256") == digest,
                  f"G1 status={g1.get('status')}；G1 sha256={str(g1.get('data', {}).get('sha256'))[:12]}，"
                  f"当前 sha256={digest[:12]}", checks)

            # 三个页面
            html = http_get(base, "/").decode("utf-8")
            missing = [name for name, tab, panel in PAGES if tab not in html or panel not in html]
            check("G2-1", "三个视图按钮与对应 panel 均可由服务端返回",
                  not missing, f"缺失：{missing or '无'}；首页 {len(html)} 字节", checks)
            for asset in ("/app.js", "/js/render.js", "/js/map.js", "/styles.css"):
                body = http_get(base, asset)
                check(f"G2-1-{asset}", f"{asset} 可加载", len(body) > 500, f"{len(body)} 字节", checks)

            # 10 条查询
            for name, params in QUERIES:
                payload = json.loads(http_get(base, "/api/recommendations", params).decode("utf-8"))
                items = payload.get("items") or []
                expected = recommend(data, Query.from_params(params, data))["items"]
                ok = bool(items) and len(items) == len(expected)
                non_empty += 1 if items else 0
                detail_rows.append({"query": name, "total": len(items), "passed": ok})
                check(f"G2-2-{name}", f"查询「{name}」返回结果且与规则引擎一致", ok,
                      f"HTTP {len(items)} 家；规则引擎 {len(expected)} 家", checks)
            check("G2-2", "10 条查询全部有结果", non_empty == len(QUERIES),
                  f"{non_empty}/{len(QUERIES)} 条非空", checks)

            # 酒店卡
            cards = json.loads(http_get(base, "/api/hotel-cards").decode("utf-8"))
            hotels = cards.get("hotels") or []
            routes = cards.get("routes") or []
            bad_links = [h["id"] for h in hotels
                         if not str(h.get("booking_url", "")).startswith("http")
                         or "xxxx" in str(h.get("booking_url", ""))]
            no_disclosure = [h["id"] for h in hotels if not h.get("disclosure")]
            no_nearby = [h["id"] for h in hotels if not h.get("nearby")]
            check("G2-3", "酒店卡 20 张且链接/披露/周边齐全",
                  len(hotels) == 20 and not bad_links and not no_disclosure and not no_nearby,
                  f"酒店卡 {len(hotels)} 张；坏链 {bad_links or '无'}；缺披露 {no_disclosure or '无'}；"
                  f"缺周边 {no_nearby or '无'}", checks)
            check("G2-4", "精选路线 2 条", len(routes) == 2, f"{len(routes)} 条", checks)

            # 数据版本一致性
            check("G2-5", "E2E 报告通过且数据版本一致",
                  e2e.get("passed") is True and e2e.get("dataset_sha256") == digest
                  and e2e.get("scenario_count") == 3,
                  f"E2E passed={e2e.get('passed')}；场景 {e2e.get('scenario_count')}；"
                  f"E2E sha256={str(e2e.get('dataset_sha256'))[:12]}", checks)
            levels = {level: sum(1 for s in data["shops"] if s.get("data_level") == level) for level in "ABC"}
            check("G2-6", "数据集 100 店 / A34-B63-C3 / schema 2.0.0",
                  len(data["shops"]) == 100 and data.get("schema_version") == "2.0.0"
                  and data.get("mode") == "real"
                  and levels == {"A": 34, "B": 63, "C": 3},
                  f"{len(data['shops'])} 店；A{levels['A']}-B{levels['B']}-C{levels['C']}；"
                  f"schema {data.get('schema_version')}；mode {data.get('mode')}", checks)
        except Exception as exc:  # 闸门必须留下失败证据：接口起不来也要写出 metrics，而不是只留一段 traceback
            checks.append({"id": "G2-X", "name": "闸门执行", "pass": False,
                           "detail": f"{type(exc).__name__}: {exc}"})
        finally:
            server.shutdown()
            server.server_close()
            repository.close()

    passed = all(item["pass"] for item in checks)
    result = {
        "gate": "G2 可演示",
        "status": "pass" if passed else "blocked",
        "reviewed_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "data": {
            "path": str(CANDIDATES.relative_to(ROOT)).replace("\\", "/"),
            "sha256": digest,
            "schema_version": data.get("schema_version"),
            "mode": data.get("mode"),
            "shops": len(data["shops"]),
            "a_shops": sum(1 for s in data["shops"] if s.get("data_level") == "A"),
            "b_shops": sum(1 for s in data["shops"] if s.get("data_level") == "B"),
            "c_shops": sum(1 for s in data["shops"] if s.get("data_level") == "C"),
        },
        "g1_status": g1.get("status"),
        "checks": checks,
        "queries": detail_rows,
        "limitations": [
            "三个页面为 H5 顶栏三视图（问一句/今晚找店/数据可视化），闸门验证服务端返回的视图/panel 与静态资源，不是人工点击验收。",
            "10 条查询是固定回归查询，不等于真实用户任务测试。",
            "酒店卡 20 张来自 candidates 的 booking_url，未做实时房态核验。",
        ],
        "decision": "G2 通过，可进入报告与最终提交阶段。" if passed else "G2 未通过：按失败项修复后复评。",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"G2 状态：{result['status']}（{sum(1 for c in checks if c['pass'])}/{len(checks)} 项通过）")
    for item in checks:
        print(f"  {'PASS' if item['pass'] else 'FAIL'} {item['id']} {item['name']}：{item['detail']}")
    print(f"  {result['decision']}")
    print(f"已写入 {args.out}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
