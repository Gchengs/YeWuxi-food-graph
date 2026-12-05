"""生成「图谱说明与可视化」自包含 HTML（T43）。

只读取 data/candidates.json，不改数据；所有数字都在生成时从真实数据统计，
页面内不写计划口径的 900 条关系。

用法：
    python scripts/build_graph_doc.py
    python scripts/build_graph_doc.py --out docs/图谱说明与可视化.html
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "data" / "candidates.json"
DEFAULT_OUT = ROOT / "docs" / "图谱说明与可视化.html"
TZ = timezone(timedelta(hours=8))

RELATION_ORDER = ("located_in", "serves", "near_hotel", "night_partner")


def build_payload(data: dict, sha256: str) -> dict:
    shops = data["shops"]
    hotels = data["hotels"]
    dishes = data["dishes"]
    relations = data["relations"]
    evidence = data["evidence"]

    rel_count = Counter(r["relation"] for r in relations)
    rel_pair = Counter(f"{r['head_type']}-{r['relation']}->{r['tail_type']}" for r in relations)
    rel_ev_len = Counter(len(r["evidence_ids"]) for r in relations)
    ev_field = Counter(e["field"] for e in evidence)
    ev_source = Counter(e["source_type"] for e in evidence)
    ev_result = Counter(e["result"] for e in evidence)
    levels = Counter(s["data_level"] for s in shops)
    area_shops = Counter(s["area_id"] for s in shops)
    area_hotels = Counter(h["area_id"] for h in hotels)

    near = [r for r in relations if r["relation"] == "near_hotel"]
    partner = [r for r in relations if r["relation"] == "night_partner"]
    serves = [r for r in relations if r["relation"] == "serves"]

    ev_by_id = {e["id"]: e for e in evidence}
    rel_ev_fields = Counter()
    for r in relations:
        for eid in r["evidence_ids"]:
            item = ev_by_id.get(eid)
            if item:
                rel_ev_fields[item["field"]] += 1

    stats = {
        "entities": len(data["areas"]) + len(hotels) + len(shops) + len(dishes),
        "relations": len(relations),
        "evidence": len(evidence),
        "rel_count": {k: rel_count.get(k, 0) for k in RELATION_ORDER},
        "rel_pair": dict(rel_pair),
        "rel_ev_len": {str(k): v for k, v in sorted(rel_ev_len.items())},
        "rel_ev_fields": dict(rel_ev_fields),
        "ev_field": dict(ev_field),
        "ev_source": dict(ev_source),
        "ev_result": dict(ev_result),
        "levels": {k: levels.get(k, 0) for k in ("A", "B", "C")},
        "area_shops": dict(area_shops),
        "area_hotels": dict(area_hotels),
        "near_hotels": len({r["head_id"] for r in near}),
        "near_shops": len({r["tail_id"] for r in near}),
        "partner_shops": len({r["head_id"] for r in partner} | {r["tail_id"] for r in partner}),
        "serves_shops": len({r["head_id"] for r in serves}),
        "serves_dishes": len({r["tail_id"] for r in serves}),
        "shop_evidence": sum(1 for e in evidence if e["target_id"] in {s["id"] for s in shops}),
        "hotel_evidence": sum(1 for e in evidence if e["target_id"] in {h["id"] for h in hotels}),
    }

    return {
        "meta": {
            "schema_version": data.get("schema_version"),
            "mode": data.get("mode"),
            "sha256": sha256,
            "disclaimer": data.get("disclaimer"),
            "defaults": data.get("defaults"),
            "generated_at": datetime.now(TZ).replace(microsecond=0).isoformat(),
        },
        "stats": stats,
        "areas": [{"id": a["id"], "name": a["name"], "lng": a["lng"], "lat": a["lat"]} for a in data["areas"]],
        "hotels": [
            {
                "id": h["id"], "name": h["name"], "area": h["area_id"],
                "price_min": h["price_min"], "price_max": h["price_max"],
                "price_date": h["price_date"],
                "address": h["address"], "lng": h["lng"], "lat": h["lat"],
            }
            for h in hotels
        ],
        "shops": [
            {
                "id": s["id"], "name": s["name"], "area": s["area_id"], "cat": s["category"],
                "level": s["data_level"], "price": s["avg_price"], "rating": s.get("rating"),
                "hours_label": s["hours_label"], "address": s["address"],
                "seat": s["seating"], "spicy": s["spicy"],
                "allergens": s["allergens"], "heritage": s["heritage_years"],
                "sig": s["signature_dishes"], "stay": s["stay_minutes"],
                "closed": s["temporarily_closed"], "lng": s["lng"], "lat": s["lat"],
            }
            for s in shops
        ],
        "dishes": [
            {"id": d["id"], "name": d["name"], "shop": d["shop_id"], "price": d["price"], "allergens": d["allergens"]}
            for d in dishes
        ],
        "rels": [
            {
                "h": r["head_id"], "ht": r["head_type"], "r": r["relation"],
                "t": r["tail_id"], "tt": r["tail_type"], "e": r["evidence_ids"],
            }
            for r in relations
        ],
        "ev": {
            e["id"]: {
                "target": e["target_id"], "field": e["field"], "source_type": e["source_type"],
                "title": e["source_title"], "url": e["source_url"],
                "observed_at": e["observed_at"], "expires_at": e["expires_at"],
                "result": e["result"], "quote": e["quote"],
            }
            for e in evidence
        },
    }


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#f4efe6">
<title>夜无锡 · 食味图谱 — 图谱说明与可视化</title>
<style>
:root{
  --bg:#f4efe6; --surface:#fcfaf5; --elevated:#ffffff; --muted:#efe8da;
  --ink:#1c2421; --ink-muted:#4a5752; --ink-subtle:#5d6a64;
  --line:#ddd4c3; --line-strong:#b9ab93;
  --accent:#a63d1e; --accent-hover:#8d3217; --accent-soft:#f7e6df;
  --teal:#176663; --teal-soft:#e2f0ee;
  --amber:#8a5600; --amber-soft:#f6ebd5;
  --font-sans:"Noto Sans SC","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
  --font-serif:"Noto Serif SC","Songti SC",Georgia,"SimSun",serif;
  --radius:10px; --radius-lg:16px; --radius-pill:999px;
  --shadow-sm:0 1px 2px rgba(28,36,33,.05),0 4px 12px rgba(28,36,33,.04);
  --shadow-md:0 2px 6px rgba(28,36,33,.06),0 14px 30px rgba(28,36,33,.08);
  --ease-out:cubic-bezier(.16,1,.3,1); --dur:220ms; --dur-slow:420ms;
}
*,*::before,*::after{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font-sans);font-size:15px;line-height:1.65;
  animation:page-fade var(--dur-slow) var(--ease-out) both}
@keyframes page-fade{from{opacity:0}to{opacity:1}}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
h1,h2,h3{font-family:var(--font-serif);font-weight:600;letter-spacing:.01em;margin:0}
p{margin:0}
a{color:var(--accent)}
button,select,input{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}

.topbar{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:16px;flex-wrap:wrap;
  padding:12px 28px;background:rgba(244,239,230,.92);backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:12px}
.brand svg{width:38px;height:38px;flex:none}
.brand-copy strong{display:block;font-family:var(--font-serif);font-size:19px;line-height:1.2}
.brand-copy small{display:block;font-size:12px;color:var(--ink-subtle);letter-spacing:.14em}
.topbar-meta{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap}
.chip{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border:1px solid var(--line-strong);
  border-radius:var(--radius-pill);background:var(--surface);font-size:12px;color:var(--ink-muted);white-space:nowrap}
.chip b{font-weight:600;color:var(--ink)}

main{max-width:1240px;margin:0 auto;padding:28px 28px 64px;display:flex;flex-direction:column;gap:28px}
section{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-lg);
  box-shadow:var(--shadow-sm);padding:28px 30px 30px;animation:rise 560ms var(--ease-out) both}
section:nth-of-type(2){animation-delay:60ms}section:nth-of-type(3){animation-delay:120ms}
section:nth-of-type(4){animation-delay:180ms}section:nth-of-type(5){animation-delay:240ms}
section:nth-of-type(6){animation-delay:300ms}section:nth-of-type(7){animation-delay:360ms}
.sec-head{display:flex;align-items:baseline;gap:14px;flex-wrap:wrap;margin-bottom:6px}
.sec-head h2{font-size:24px}
.sec-index{font-family:var(--font-serif);font-size:13px;color:var(--accent);letter-spacing:.2em}
.sec-lede{color:var(--ink-muted);max-width:76ch;margin-bottom:20px}

.hero{display:grid;grid-template-columns:1.15fr .85fr;gap:28px;align-items:start}
.hero h1{font-size:clamp(26px,3vw,34px);line-height:1.3}
.hero-lede{margin-top:14px;color:var(--ink-muted);max-width:56ch}
.hero-note{margin-top:18px;padding:14px 16px;border-left:3px solid var(--accent);background:var(--accent-soft);
  border-radius:0 var(--radius) var(--radius) 0;font-size:14px}
.hero-note b{color:var(--accent)}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.kpi{background:var(--elevated);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px}
.kpi b{display:block;font-family:var(--font-serif);font-size:28px;line-height:1.1}
.kpi span{display:block;margin-top:4px;font-size:12px;color:var(--ink-subtle)}
.kpi small{display:block;margin-top:2px;font-size:11px;color:var(--ink-subtle)}

.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
.card{background:var(--elevated);border:1px solid var(--line);border-radius:var(--radius);padding:16px;
  display:flex;flex-direction:column;gap:8px;transition:transform var(--dur) var(--ease-out),box-shadow var(--dur) var(--ease-out)}
.card:hover{transform:translateY(-2px);box-shadow:var(--shadow-md)}
.card-top{display:flex;align-items:center;gap:8px}
.dot{width:10px;height:10px;border-radius:50%;flex:none}
.card h3{font-size:16px}
.card .en{font-size:11px;color:var(--ink-subtle);letter-spacing:.08em}
.card p{font-size:13px;color:var(--ink-muted)}
.card ul{margin:0;padding-left:16px;font-size:12px;color:var(--ink-subtle)}
.card .count{margin-top:auto;font-family:var(--font-serif);font-size:22px;color:var(--ink)}
.card .count small{font-family:var(--font-sans);font-size:12px;color:var(--ink-subtle);margin-left:4px}
.card.is-planned{background:transparent;border-style:dashed}
.card.is-planned h3{color:var(--ink-muted)}
.tag{display:inline-block;padding:2px 8px;border-radius:var(--radius-pill);font-size:11px;font-weight:600}
.tag.on{background:var(--teal-soft);color:var(--teal)}
.tag.off{background:var(--muted);color:var(--ink-subtle)}
.tag.part{background:var(--amber-soft);color:var(--amber)}

.rel-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}
.rel{background:var(--elevated);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;
  display:grid;grid-template-columns:auto 1fr;gap:6px 14px;align-items:start}
.rel .name{font-family:var(--font-serif);font-size:16px}
.rel .name code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;color:var(--accent);margin-left:6px}
.rel .dir{font-size:12px;color:var(--ink-subtle)}
.rel p{grid-column:1/-1;font-size:13px;color:var(--ink-muted)}
.rel .meta{grid-column:1/-1;display:flex;gap:8px;flex-wrap:wrap;align-items:center;font-size:12px;color:var(--ink-subtle)}
.rel .count{font-family:var(--font-serif);font-size:20px;color:var(--ink)}
.rel.is-planned{background:transparent;border-style:dashed}

.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.toggle{display:inline-flex;align-items:center;gap:8px;padding:6px 12px;border:1px solid var(--line-strong);
  border-radius:var(--radius-pill);background:var(--elevated);font-size:13px;cursor:pointer;
  transition:background var(--dur) var(--ease-out),border-color var(--dur) var(--ease-out),transform var(--dur) var(--ease-out)}
.toggle:hover{transform:translateY(-1px)}
.toggle[aria-pressed="true"]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.toggle .sw{width:18px;height:3px;border-radius:2px;background:currentColor}
.toggle .sw.dash{background:repeating-linear-gradient(90deg,currentColor 0 4px,transparent 4px 7px)}
.toggle small{opacity:.75}
.hint{font-size:12px;color:var(--ink-subtle);margin-left:auto}

.stage{position:relative;background:var(--elevated);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden}
.stage svg{display:block;width:100%;height:auto}
.legend{display:flex;gap:18px;flex-wrap:wrap;margin-top:14px;font-size:12px;color:var(--ink-muted)}
.legend span{display:inline-flex;align-items:center;gap:6px}
.lg{width:10px;height:10px;border-radius:50%}
.lg.hotel{border-radius:3px}
.lg.c{background:transparent;border:1.5px solid var(--line-strong)}
.guide{fill:none;stroke:var(--line);stroke-dasharray:2 6}
.ring-label{font-size:13px;fill:var(--ink-subtle);letter-spacing:.08em;paint-order:stroke;stroke:var(--elevated);stroke-width:4px;stroke-linejoin:round}
.edge{fill:none;stroke-linecap:round;transition:opacity var(--dur) var(--ease-out),stroke-width var(--dur) var(--ease-out)}
.edge.located_in{stroke:#b9ab93;stroke-width:1}
.edge.serves{stroke:var(--amber);stroke-width:1.2}
.edge.near_hotel{stroke:var(--teal);stroke-width:1;opacity:.16}
.edge.night_partner{stroke:var(--accent);stroke-width:1.4;stroke-dasharray:4 3}
.node{cursor:pointer;transition:opacity var(--dur) var(--ease-out)}
.node text{font-size:13px;fill:var(--ink-muted);pointer-events:none}
.node:not(.area) text{paint-order:stroke;stroke:var(--elevated);stroke-width:4px;stroke-linejoin:round}
.node .shape{transition:transform var(--dur) var(--ease-out),stroke-width var(--dur) var(--ease-out);transform-box:fill-box;transform-origin:center}
.node:hover .shape,.node.is-hot .shape{transform:scale(1.28)}
.node.area .shape{fill:var(--ink)}
.node.area text{fill:var(--bg);font-size:14px;font-weight:600}
.node.area .sub{fill:var(--ink-subtle);font-size:12px;font-weight:400;paint-order:stroke;stroke:var(--elevated);stroke-width:4px;stroke-linejoin:round}
.node.shop .shape{fill:#5d6a64}
.node.shop.lv-A .shape{fill:var(--accent)}
.node.shop.lv-C .shape{fill:var(--elevated);stroke:var(--line-strong);stroke-width:1.5}
.node.hotel .shape{fill:var(--teal)}
.node.dish .shape{fill:var(--amber)}
.node.is-dim,.edge.is-dim{opacity:.08}
.edge.is-hot{opacity:.95;stroke-width:2}
.node.is-selected .shape{stroke:var(--ink);stroke-width:2.5}
.ego-svg .node text{font-size:14px}
.ego-svg .ring-label{font-size:13px}
.node.is-center text{paint-order:normal;stroke:none}
.fade-in{animation:page-fade 700ms var(--ease-out) both}

.tip{position:absolute;z-index:5;min-width:190px;max-width:280px;padding:10px 12px;background:var(--ink);color:var(--bg);
  border-radius:var(--radius);font-size:12px;line-height:1.55;pointer-events:none;opacity:0;transform:translateY(4px);
  transition:opacity 140ms var(--ease-out),transform 140ms var(--ease-out)}
.tip.on{opacity:1;transform:none}
.tip b{display:block;font-size:13px;margin-bottom:2px}
.tip i{font-style:normal;color:#d9d0c0}

.ego{display:grid;grid-template-columns:1.35fr .65fr;gap:18px;align-items:start}
.picker{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.picker input,.picker select{padding:8px 12px;border:1px solid var(--line-strong);border-radius:var(--radius);background:var(--elevated);min-width:0}
.picker input{flex:1 1 180px}
.picker select{flex:1 1 260px}
.btn{padding:8px 14px;border:1px solid var(--line-strong);border-radius:var(--radius);background:var(--elevated);cursor:pointer;
  transition:background var(--dur) var(--ease-out),transform var(--dur) var(--ease-out)}
.btn:hover{background:var(--muted);transform:translateY(-1px)}
.facts{background:var(--elevated);border:1px solid var(--line);border-radius:var(--radius);padding:16px}
.facts h3{font-size:17px;margin-bottom:2px}
.facts .sub{font-size:12px;color:var(--ink-subtle);margin-bottom:12px}
.facts dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:6px 12px;font-size:13px}
.facts dt{color:var(--ink-subtle)}
.facts dd{margin:0}
.badge{display:inline-block;padding:1px 8px;border-radius:var(--radius-pill);font-size:11px;font-weight:600}
.badge.A{background:var(--accent-soft);color:var(--accent)}
.badge.B{background:var(--teal-soft);color:var(--teal)}
.badge.C{background:var(--muted);color:var(--ink-subtle)}
.rel-list{margin:16px 0 0;padding:0;list-style:none;display:flex;flex-direction:column;gap:8px}
.rel-list li{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 12px;background:var(--elevated);
  border:1px solid var(--line);border-radius:var(--radius);font-size:13px}
.rel-list .k{font-weight:600}
.rel-list .arrow{color:var(--ink-subtle)}
.ev-chip{padding:3px 9px;border:1px solid var(--line-strong);border-radius:var(--radius-pill);background:var(--surface);
  font-size:11px;cursor:pointer;transition:background var(--dur) var(--ease-out),border-color var(--dur) var(--ease-out)}
.ev-chip:hover{background:var(--accent-soft);border-color:var(--accent)}
.ev-card{margin-top:14px;padding:14px 16px;background:var(--muted);border-radius:var(--radius);font-size:13px}
.ev-card h4{margin:0 0 6px;font-size:13px;font-family:var(--font-sans)}
.ev-card .quote{margin-top:8px;padding-left:10px;border-left:2px solid var(--line-strong);color:var(--ink-muted)}
.ev-card .src{font-size:11px;color:var(--ink-subtle);margin-top:8px;word-break:break-all}

.bars{display:grid;grid-template-columns:repeat(2,1fr);gap:20px 32px}
.bar-group h3{font-size:15px;margin-bottom:10px}
.bar{display:grid;grid-template-columns:112px 1fr 46px;gap:10px;align-items:center;font-size:13px;margin-bottom:7px}
.bar .track{height:8px;background:var(--muted);border-radius:var(--radius-pill);overflow:hidden}
.bar .fill{height:100%;border-radius:var(--radius-pill);background:var(--accent);transform-origin:left;
  animation:grow 700ms var(--ease-out) both}
.bar .fill.teal{background:var(--teal)}.bar .fill.amber{background:var(--amber)}.bar .fill.ink{background:var(--ink)}
.bar .num{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink-muted)}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}

.repro{display:grid;grid-template-columns:1fr 1fr;gap:20px}
.repro pre{margin:10px 0 0;padding:14px 16px;background:var(--ink);color:#f4efe6;border-radius:var(--radius);
  font-size:12px;line-height:1.7;overflow-x:auto}
.repro ul{margin:10px 0 0;padding-left:18px;font-size:13px;color:var(--ink-muted)}
footer{max-width:1240px;margin:0 auto;padding:0 28px 48px;font-size:12px;color:var(--ink-subtle);word-break:break-all}

body.shot main{padding-top:20px}
body.shot section{display:none}
body.shot section.is-shot{display:block;animation:none}

@media (max-width:1024px){
  .hero,.ego,.repro{grid-template-columns:1fr}
  .cards{grid-template-columns:repeat(2,1fr)}
  .rel-grid,.bars{grid-template-columns:1fr}
}
@media (max-width:640px){
  main{padding:18px 16px 48px;gap:18px}
  section{padding:20px 18px}
  .topbar{padding:10px 16px}
  .kpis{grid-template-columns:repeat(2,1fr)}
  .cards{grid-template-columns:1fr}
  .hint{margin-left:0}
}
@media (prefers-reduced-motion:reduce){
  *{animation-duration:.01ms !important;transition-duration:.01ms !important}
  html{scroll-behavior:auto}
}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <svg viewBox="0 0 40 40" aria-hidden="true">
      <rect width="40" height="40" rx="8" fill="#f4efe6"/>
      <path fill="#a63d1e" d="M19.37 4.51A11.5 11.5 0 1 0 29.57 20.54A9.5 9.5 0 0 1 19.37 4.51Z"/>
      <path fill="none" stroke="#1c2421" stroke-width="1.8" stroke-linecap="round" d="M8 29.5c2-1.6 4-1.6 6 0s4 1.6 6 0 4-1.6 6 0"/>
      <path fill="none" stroke="#1c2421" stroke-width="1.8" stroke-linecap="round" d="M11 35c2-1.5 4-1.5 6 0s4 1.5 6 0 4-1.5 6 0"/>
    </svg>
    <span class="brand-copy"><strong>夜无锡 · 食味图谱</strong><small>GRAPH NOTES / T43</small></span>
  </div>
  <div class="topbar-meta">
    <span class="chip">数据 <b id="metaFile">data/candidates.json</b></span>
    <span class="chip">schema <b id="metaSchema">—</b></span>
    <span class="chip">mode <b id="metaMode">—</b></span>
    <span class="chip">sha256 <b id="metaSha">—</b></span>
  </div>
</header>

<main>
  <section id="overview">
    <div class="hero">
      <div>
        <div class="sec-index">00 / OVERVIEW</div>
        <h1>一张只写已核验事实的夜食关系图谱</h1>
        <p class="hero-lede">图谱回答三个问题：这家店在哪个片区、供应什么菜、离哪家酒店近；每条关系都挂着可回溯的证据。计划书里的 8 类实体 / 10 类关系 / 900 条关系是设计口径，本页只呈现实际落地的部分。</p>
        <p class="hero-note">实际落地 <b id="noteRel">—</b> 条关系（<span id="noteBreak">—</span>），<b id="noteEnt">—</b> 个实体、<b id="noteEv">—</b> 条证据。计划口径的 900 条关系未达成，页面与文档一律不写。</p>
      </div>
      <div class="kpis" id="kpis"></div>
    </div>
  </section>

  <section id="entities">
    <div class="sec-head"><span class="sec-index">01 / ENTITIES</span><h2>实体类型：计划 8 类，落地 4 类</h2></div>
    <p class="sec-lede">落地实体对应 <code>areas / hotels / shops / dishes</code> 四张契约表，字段与可空性由 schema 2.0.0 冻结。未落地的四类不是遗漏，而是被字段或范围边界替代，替代方式写在卡片里。</p>
    <div class="cards" id="entityCards"></div>
  </section>

  <section id="relations">
    <div class="sec-head"><span class="sec-index">02 / RELATIONS</span><h2>关系类型：计划 10 类，落地 4 类</h2></div>
    <p class="sec-lede">每条关系必须挂证据，且证据的 <code>target_id</code> 必须是关系某一端。<code>near_hotel</code> 与计划外新增的 <code>night_partner</code> 由 <code>scripts/extract_relations.py</code> 从结构化字段确定性推导，不调用模型、不生成事实。</p>
    <div class="rel-grid" id="relationCards"></div>
  </section>

  <section id="graph">
    <div class="sec-head"><span class="sec-index">03 / GRAPH</span><h2>全局关系总览</h2></div>
    <p class="sec-lede">两个片区各成一个星环：内圈是店铺（朱砂为 A 级），中圈是菜品，外圈是酒店。悬停看详情，点击店铺跳到下方单店图谱。</p>
    <div class="toolbar" id="relToggles"></div>
    <div class="stage" id="overviewStage"><div class="tip" id="overviewTip" role="status"></div></div>
    <div class="legend">
      <span><i class="lg" style="background:#a63d1e"></i>店铺 A 级</span>
      <span><i class="lg" style="background:#5d6a64"></i>店铺 B 级</span>
      <span><i class="lg c"></i>店铺 C 级</span>
      <span><i class="lg" style="background:#8a5600"></i>菜品</span>
      <span><i class="lg hotel" style="background:#176663"></i>酒店</span>
      <span><i class="lg" style="background:#1c2421"></i>片区</span>
    </div>
  </section>

  <section id="ego">
    <div class="sec-head"><span class="sec-index">04 / EGO GRAPH</span><h2>单店关系图谱</h2></div>
    <p class="sec-lede">与产品内店铺详情的「知识图谱关系」同源（<code>GET /api/graph?shop_id=…</code>），这里把同一份关系数据画成可读的四向布局，并可直接点开每条关系的证据。</p>
    <div class="picker">
      <input id="shopSearch" type="search" placeholder="搜索店名或类别" aria-label="搜索店名或类别">
      <select id="shopSelect" aria-label="选择店铺"></select>
      <button class="btn" id="prevShop" type="button">上一家</button>
      <button class="btn" id="nextShop" type="button">下一家</button>
    </div>
    <div class="ego">
      <div>
        <div class="stage" id="egoStage"><div class="tip" id="egoTip" role="status"></div></div>
        <ul class="rel-list" id="egoList"></ul>
        <div class="ev-card" id="evCard" hidden></div>
      </div>
      <aside class="facts" id="shopFacts"></aside>
    </div>
  </section>

  <section id="health">
    <div class="sec-head"><span class="sec-index">05 / DATA HEALTH</span><h2>数据体检</h2></div>
    <p class="sec-lede">以下分布全部在生成页面时从 <code>data/candidates.json</code> 现算，可与 <code>python scripts/validate_data.py data/candidates.json</code> 的输出对照。</p>
    <div class="bars" id="healthBars"></div>
  </section>

  <section id="repro">
    <div class="sec-head"><span class="sec-index">06 / REPRODUCE</span><h2>复现与边界</h2></div>
    <div class="repro">
      <div>
        <h3>复现路径</h3>
        <pre><code>python scripts/validate_data.py data/candidates.json
python scripts/extract_relations.py --dry-run
python scripts/build_graph_doc.py
python -m app.server --port 8000</code></pre>
        <ul>
          <li>关系由 <code>extract_relations.py</code> 重建：<code>near_hotel</code> 取酒店 1.2 km 内最近 10 家 A/B 级店；<code>night_partner</code> 取同片区、≤800 m、双方收档 ≥22:00、品类不同的最近搭档。</li>
          <li>本页数据指纹与生成时间见页脚；改数据后重跑 <code>build_graph_doc.py</code> 即可同步。</li>
        </ul>
      </div>
      <div>
        <h3>边界声明</h3>
        <ul>
          <li>营业时间与价格来自公开平台/官方页面快照，<b>非实时</b>，以商家实际为准。</li>
          <li>距离是直线换算的步行估算，<b>不是导航</b>。</li>
          <li>A 级表示字段完整度与证据新鲜度，<b>不等于</b>电话核验、卫生认证或老店认证。</li>
          <li><code>ugc</code> 证据永不支撑推荐；证据有效期为 <code>min(expires_at, observed_at + 30 天)</code>。</li>
          <li id="disclaimer"></li>
        </ul>
      </div>
    </div>
  </section>
</main>

<footer id="footer"></footer>

<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
(function () {
  'use strict';
  const DATA = JSON.parse(document.getElementById('payload').textContent);
  const S = DATA.stats;
  const REL = {
    located_in: { label: '位于片区', color: '#b9ab93', dash: false },
    serves: { label: '供应菜品', color: '#8a5600', dash: false },
    near_hotel: { label: '酒店邻近', color: '#176663', dash: false },
    night_partner: { label: '夜宵搭档', color: '#a63d1e', dash: true },
  };
  const TYPE_LABEL = { area: '片区', shop: '店铺', hotel: '酒店', dish: '菜品' };
  const SVG_NS = 'http://www.w3.org/2000/svg';

  const nodeById = {};
  DATA.areas.forEach((a) => { nodeById[a.id] = { id: a.id, name: a.name, type: 'area', raw: a }; });
  DATA.hotels.forEach((h) => { nodeById[h.id] = { id: h.id, name: h.name, type: 'hotel', raw: h }; });
  DATA.shops.forEach((s) => { nodeById[s.id] = { id: s.id, name: s.name, type: 'shop', raw: s }; });
  DATA.dishes.forEach((d) => { nodeById[d.id] = { id: d.id, name: d.name, type: 'dish', raw: d }; });
  const shopById = Object.fromEntries(DATA.shops.map((s) => [s.id, s]));
  const relsByNode = {};
  DATA.rels.forEach((r, i) => {
    r.i = i;
    (relsByNode[r.h] ||= []).push(r);
    (relsByNode[r.t] ||= []).push(r);
  });

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const svg = (tag, attrs, text) => {
    const node = document.createElementNS(SVG_NS, tag);
    for (const key in attrs || {}) node.setAttribute(key, attrs[key]);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const short = (name, max) => (name.length > max ? name.slice(0, max - 1) + '…' : name);
  const fmt = (n) => Number(n).toLocaleString('zh-CN');

  /* ---------- 顶部元数据 ---------- */
  document.getElementById('metaSchema').textContent = DATA.meta.schema_version;
  document.getElementById('metaMode').textContent = DATA.meta.mode;
  document.getElementById('metaSha').textContent = DATA.meta.sha256.slice(0, 12) + '…';
  document.getElementById('noteRel').textContent = S.relations;
  document.getElementById('noteEnt').textContent = S.entities;
  document.getElementById('noteEv').textContent = S.evidence;
  document.getElementById('noteBreak').textContent = Object.keys(REL)
    .map((k) => `${REL[k].label} ${S.rel_count[k]}`).join('、');
  document.getElementById('disclaimer').textContent = DATA.meta.disclaimer;
  document.getElementById('footer').textContent =
    `数据指纹 sha256 ${DATA.meta.sha256} · schema ${DATA.meta.schema_version} · mode ${DATA.meta.mode} · 页面生成于 ${DATA.meta.generated_at}`;

  const kpis = [
    { v: S.relations, l: '关系', s: `计划 900 条口径未达成` },
    { v: S.entities, l: '实体', s: '片区 2 · 酒店 20 · 店铺 100 · 菜品 30' },
    { v: S.evidence, l: '证据', s: `店铺 ${S.shop_evidence} · 酒店 ${S.hotel_evidence}` },
    { v: S.levels.A, l: 'A 级店铺', s: `B ${S.levels.B} · C ${S.levels.C}` },
    { v: S.near_shops, l: '被酒店覆盖的店', s: `${S.near_hotels} 家酒店 × 最近 10 家` },
    { v: S.partner_shops, l: '有夜宵搭档的店', s: `${S.rel_count.night_partner} 组搭档` },
  ];
  const kpiBox = document.getElementById('kpis');
  kpis.forEach((k) => {
    const box = el('div', 'kpi');
    box.append(el('b', '', fmt(k.v)), el('span', '', k.l), el('small', '', k.s));
    kpiBox.append(box);
  });

  /* ---------- 实体卡片 ---------- */
  const entityDefs = [
    { name: '店铺', en: 'Shop', on: true, count: DATA.shops.length, unit: '家',
      desc: '图谱的主体节点，承担推荐与地图展示。',
      fields: ['类别 / 人均 / 评分', '营业时段 hours', '招牌菜 signature_dishes', '座位 / 辣 / 过敏原', '老店年数 heritage_years'],
      color: '#a63d1e' },
    { name: '片区', en: 'Area', on: true, count: DATA.areas.length, unit: '个',
      desc: '清名桥—南长街、崇安寺—南禅寺，各 50 家店。',
      fields: ['名称', 'GCJ-02 坐标'],
      color: '#1c2421' },
    { name: '酒店', en: 'Hotel', on: true, count: DATA.hotels.length, unit: '家',
      desc: '路线的出发点，20 家各取最近 10 家店。',
      fields: ['房价区间与观察日', '地址与坐标', '预订边界说明'],
      color: '#176663' },
    { name: '菜品', en: 'Dish', on: true, count: DATA.dishes.length, unit: '道',
      desc: `集中在 ${S.serves_shops} 家店，通过 serves 关系挂到店铺。`,
      fields: ['菜名', '价格', '过敏原（可为 null）'],
      color: '#8a5600' },
    { name: '小巷', en: 'Alley', on: false, count: 0, unit: '',
      desc: '未建实体：片区已能回答“在哪儿”，巷级粒度没有真实查询需求。',
      fields: ['替代：areas 片区 + shops.address'],
      color: '#b9ab93' },
    { name: '夜生活场所', en: 'NightVenue', on: false, count: 0, unit: '',
      desc: '未采集：超出“食味”范围，且缺少可核验的营业到点来源。',
      fields: ['替代：无（明确不做）'],
      color: '#b9ab93' },
    { name: '交通', en: 'Transport', on: false, count: 0, unit: '',
      desc: '未采集：末班时间没有可靠公开来源，步行距离用直线估算。',
      fields: ['替代：距离估算 + 步行分钟上限'],
      color: '#b9ab93' },
    { name: '内容', en: 'Content', on: false, count: 0, unit: '',
      desc: '未进图谱：证据表承担“谁说的”，老店文案走 content_cards.json。',
      fields: ['替代：evidence 表 + content_cards.json'],
      color: '#b9ab93' },
  ];
  const entityBox = document.getElementById('entityCards');
  entityDefs.forEach((d) => {
    const card = el('article', 'card' + (d.on ? '' : ' is-planned'));
    const top = el('div', 'card-top');
    const dot = el('i', 'dot');
    dot.style.background = d.color;
    top.append(dot, el('h3', '', d.name));
    const tag = el('span', 'tag ' + (d.on ? 'on' : 'off'), d.on ? '已落地' : '未落地');
    tag.style.marginLeft = 'auto';
    top.append(tag);
    card.append(top, el('div', 'en', d.en.toUpperCase()), el('p', '', d.desc));
    const ul = el('ul');
    d.fields.forEach((f) => ul.append(el('li', '', f)));
    card.append(ul);
    if (d.on) {
      const c = el('div', 'count', fmt(d.count));
      c.append(el('small', '', d.unit));
      card.append(c);
    }
    entityBox.append(card);
  });

  /* ---------- 关系卡片 ---------- */
  const relationDefs = [
    { key: 'located_in', name: '位于片区', on: true, dir: '店铺 → 片区', count: S.rel_count.located_in,
      use: '回答“这家店在哪个片区”，每家店恰好一条。',
      note: `证据取自店铺端；A 片区 ${S.area_shops.A} 条、B 片区 ${S.area_shops.B} 条。` },
    { key: 'serves', name: '供应菜品', on: true, dir: '店铺 → 菜品', count: S.rel_count.serves,
      use: '回答“这家店卖什么”，对应 30 道已核验菜品。',
      note: `覆盖 ${S.serves_shops} 家店、${S.serves_dishes} 道菜；证据挂在店铺端。` },
    { key: 'near_hotel', name: '酒店邻近', on: true, dir: '酒店 → 店铺', count: S.rel_count.near_hotel,
      use: '回答“放下行李能吃什么”，是酒店卡与路线的基础。',
      note: `确定性推导：酒店 1.2 km 内最近的 10 家 A/B 级店；双端证据 = 酒店地址 + 店铺营业时间。` },
    { key: 'night_partner', name: '夜宵搭档', on: true, dir: '店铺 ↔ 店铺', count: S.rel_count.night_partner,
      use: '回答“吃完这家还能去哪家”，用于夜宵串联。',
      note: '计划外新增关系：同片区、≤800 m、双方收档 ≥22:00、品类不同，取最近一组；双端证据 = 两店营业时间。' },
    { key: 'signature_of', name: '招牌', on: false, dir: '菜品 → 店铺', count: 0,
      use: '计划用于标出招牌菜。', note: '未建关系：由 shops.signature_dishes 字段直接表达。' },
    { key: 'near', name: '邻近', on: false, dir: '店铺 → 酒店/景区', count: 0,
      use: '计划用于距离查询。', note: '落地为 near_hotel（方向为酒店 → 店铺），距离按需现算。' },
    { key: 'open_late', name: '深夜营业', on: false, dir: '店铺 → 营业时间', count: 0,
      use: '计划用于“22:00 后还开吗”。', note: `未建关系：由 shops.hours 字段 + ${S.ev_field.hours || 0} 条 hours 证据表达。` },
    { key: 'pairs_with', name: '搭配', on: false, dir: '菜品 → 菜品/夜游', count: 0,
      use: '计划用于“小笼包 + 馄饨”这类搭配。', note: '未建关系：店级搭配由 night_partner 部分替代，菜品级未做。' },
    { key: 'originated_in', name: '起源于', on: false, dir: '菜品 → 片区/文化', count: 0,
      use: '计划用于讲“这道菜的无锡故事”。', note: '未建关系：缺少可核验的菜品起源来源，不编造。' },
    { key: 'recommended_by', name: '被推荐', on: false, dir: '店铺 → 内容/用户', count: 0,
      use: '计划用于“谁推荐、证据是什么”。', note: `未建关系：由 evidence 表承担（${S.evidence} 条，来源含 platform / ugc / official）。` },
    { key: 'price_range', name: '价格带', on: false, dir: '店铺 → 价格带', count: 0,
      use: '计划用于“人均 20/30/50”筛选。', note: `未建关系：由 shops.avg_price 字段 + ${S.ev_field.price || 0} 条 price 证据表达。` },
    { key: 'transport_to', name: '交通可达', on: false, dir: '酒店/景区 → 交通', count: 0,
      use: '计划用于“怎么走、末班车”。', note: '未建关系：无可靠末班时间来源，明确不做。' },
  ];
  const relBox = document.getElementById('relationCards');
  relationDefs.forEach((d) => {
    const card = el('article', 'rel' + (d.on ? '' : ' is-planned'));
    const left = el('div');
    const name = el('div', 'name', d.name);
    name.append(el('code', '', d.key));
    left.append(name, el('div', 'dir', d.dir));
    const right = el('div');
    right.style.textAlign = 'right';
    right.append(el('span', 'tag ' + (d.on ? 'on' : 'off'), d.on ? '已落地' : '未落地'));
    if (d.on) {
      const c = el('div', 'count', fmt(d.count));
      c.style.fontSize = '18px';
      right.append(c);
    }
    card.append(left, right, el('p', '', d.use));
    const meta = el('div', 'meta', d.note);
    card.append(meta);
    relBox.append(card);
  });

  /* ---------- 全局总览 ---------- */
  const stage = document.getElementById('overviewStage');
  const tip = document.getElementById('overviewTip');
  const visible = { located_in: true, serves: true, near_hotel: true, night_partner: true };
  let selectedShop = null;

  const layout = (() => {
    const W = 1280;
    const H = 740;
    const pos = {};
    const clusters = DATA.areas.map((a, i) => ({ area: a, cx: i === 0 ? 350 : 930, cy: 370 }));
    clusters.forEach((c) => {
      const shops = DATA.shops.filter((s) => s.area === c.area.id)
        .sort((a, b) => (a.cat === b.cat ? a.id.localeCompare(b.id) : a.cat.localeCompare(b.cat, 'zh')));
      const n = shops.length;
      shops.forEach((s, i) => {
        const ang = -Math.PI / 2 + (i / n) * Math.PI * 2;
        pos[s.id] = { x: c.cx + Math.cos(ang) * 160, y: c.cy + Math.sin(ang) * 160, ang, type: 'shop' };
      });
      const shopIds = new Set(shops.map((s) => s.id));
      const byShop = {};
      DATA.dishes.forEach((d) => { if (shopIds.has(d.shop)) (byShop[d.shop] ||= []).push(d); });
      Object.keys(byShop).forEach((sid) => {
        const list = byShop[sid];
        list.forEach((d, k) => {
          const ang = pos[sid].ang + (k - (list.length - 1) / 2) * 0.1;
          pos[d.id] = { x: c.cx + Math.cos(ang) * 218, y: c.cy + Math.sin(ang) * 218, ang, type: 'dish' };
        });
      });
      const hotels = DATA.hotels.filter((h) => h.area === c.area.id);
      hotels.forEach((h, i) => {
        const ang = -Math.PI / 2 + ((i + 0.5) / hotels.length) * Math.PI * 2;
        pos[h.id] = { x: c.cx + Math.cos(ang) * 275, y: c.cy + Math.sin(ang) * 275, ang, type: 'hotel' };
      });
      pos[c.area.id] = { x: c.cx, y: c.cy, type: 'area', cluster: c };
    });
    return { W, H, pos, clusters };
  })();

  const overviewSvg = svg('svg', {
    viewBox: `0 0 ${layout.W} ${layout.H}`,
    role: 'img',
    'aria-label': `夜无锡食味图谱总览：${DATA.shops.length} 家店、${DATA.hotels.length} 家酒店、${DATA.dishes.length} 道菜与 ${S.relations} 条关系`,
  });
  const guideLayer = svg('g');
  const edgeLayer = svg('g');
  const nodeLayer = svg('g');
  overviewSvg.append(guideLayer, edgeLayer, nodeLayer);
  stage.append(overviewSvg);

  layout.clusters.forEach((c) => {
    [160, 218, 275].forEach((r) => guideLayer.append(svg('circle', { class: 'guide', cx: c.cx, cy: c.cy, r })));
    [['店铺', 160], ['菜品', 218], ['酒店', 275]].forEach(([label, r]) => {
      guideLayer.append(svg('text', { class: 'ring-label', x: c.cx, y: c.cy - r - 6, 'text-anchor': 'middle' }, label));
    });
  });

  const edgeEls = [];
  DATA.rels.forEach((r) => {
    const a = layout.pos[r.h];
    const b = layout.pos[r.t];
    if (!a || !b) return;
    let d;
    if (r.r === 'night_partner') {
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const c = layout.pos[nodeById[r.h].raw.area] || { x: mx, y: my };
      d = `M${a.x} ${a.y} Q${mx + (c.x - mx) * 0.35} ${my + (c.y - my) * 0.35} ${b.x} ${b.y}`;
    } else if (r.r === 'near_hotel') {
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      d = `M${a.x} ${a.y} Q${mx + (my - a.y) * 0.12} ${my - (mx - a.x) * 0.12} ${b.x} ${b.y}`;
    } else {
      d = `M${a.x} ${a.y} L${b.x} ${b.y}`;
    }
    const path = svg('path', { class: `edge ${r.r}`, d });
    edgeLayer.append(path);
    edgeEls.push({ el: path, rel: r });
  });

  const nodeEls = {};
  const drawNode = (id) => {
    const info = nodeById[id];
    const p = layout.pos[id];
    const g = svg('g', { class: `node ${info.type}${info.type === 'shop' ? ' lv-' + info.raw.level : ''}`, tabindex: '0', role: 'button', 'aria-label': `${TYPE_LABEL[info.type]}：${info.name}` });
    if (info.type === 'area') {
      g.append(svg('circle', { class: 'shape', cx: p.x, cy: p.y, r: 42 }));
      const parts = info.name.split('—');
      g.append(svg('text', { x: p.x, y: p.y - 3, 'text-anchor': 'middle' }, parts[0]));
      if (parts[1]) g.append(svg('text', { x: p.x, y: p.y + 15, 'text-anchor': 'middle' }, parts[1]));
      g.append(svg('text', { class: 'sub', x: p.x, y: p.y + 305, 'text-anchor': 'middle' }, `${S.area_shops[id]} 店 · ${S.area_hotels[id]} 酒店`));
    } else if (info.type === 'hotel') {
      g.append(svg('rect', { class: 'shape', x: p.x - 8, y: p.y - 8, width: 16, height: 16, rx: 4 }));
      g.append(svg('text', { x: p.x, y: p.y + 22, 'text-anchor': 'middle' }, ''));
    } else if (info.type === 'dish') {
      g.append(svg('circle', { class: 'shape', cx: p.x, cy: p.y, r: 6 }));
      g.append(svg('text', { x: p.x, y: p.y + 18, 'text-anchor': 'middle' }, ''));
    } else {
      g.append(svg('circle', { class: 'shape', cx: p.x, cy: p.y, r: info.raw.level === 'A' ? 6.5 : 5 }));
      g.append(svg('text', { x: p.x, y: p.y + 18, 'text-anchor': 'middle' }, ''));
    }
    g.addEventListener('mouseenter', () => showTip(id, p));
    g.addEventListener('mouseleave', hideTip);
    g.addEventListener('focus', () => showTip(id, p));
    g.addEventListener('blur', hideTip);
    g.addEventListener('click', () => {
      if (info.type === 'shop') selectShop(id, true);
    });
    g.addEventListener('keydown', (e) => {
      if ((e.key === 'Enter' || e.key === ' ') && info.type === 'shop') { e.preventDefault(); selectShop(id, true); }
    });
    nodeLayer.append(g);
    nodeEls[id] = g;
  };
  Object.keys(layout.pos).forEach(drawNode);

  function tipHtml(id) {
    const info = nodeById[id];
    const r = info.raw;
    if (info.type === 'shop') {
      const rels = relsByNode[id] || [];
      return `<b>${r.name}</b><i>${r.cat} · ${r.level} 级 · 人均 ${r.price ?? '—'} 元${r.rating ? ' · 评分 ' + r.rating : ''}</i><br>${r.hours_label}<br><i>关系 ${rels.length} 条 · 点击查看单店图谱</i>`;
    }
    if (info.type === 'hotel') {
      const n = (relsByNode[id] || []).length;
      return `<b>${r.name}</b><i>酒店 · 房价 ${r.price_min}—${r.price_max} 元（观察日 ${r.price_date}）</i><br>邻近店铺 ${n} 家`;
    }
    if (info.type === 'dish') {
      const shop = shopById[r.shop];
      return `<b>${r.name}</b><i>菜品 · ${r.price} 元</i><br>供应店铺：${shop ? shop.name : r.shop}`;
    }
    return `<b>${r.name}</b><i>片区 · ${S.area_shops[id]} 家店 · ${S.area_hotels[id]} 家酒店</i>`;
  }
  function showTip(id, p) {
    tip.innerHTML = tipHtml(id);
    tip.classList.add('on');
    const box = stage.getBoundingClientRect();
    const scale = box.width / layout.W;
    const left = Math.min(Math.max(12, p.x * scale + 14), box.width - 260);
    const top = Math.max(12, p.y * scale - 20);
    tip.style.left = left + 'px';
    tip.style.top = top + 'px';
    highlight(id);
  }
  function hideTip() {
    tip.classList.remove('on');
    clearHighlight();
  }
  function highlight(id) {
    const hot = new Set([id]);
    edgeEls.forEach((item) => {
      const on = (item.rel.h === id || item.rel.t === id) && visible[item.rel.r];
      item.el.classList.toggle('is-hot', on);
      item.el.classList.toggle('is-dim', !on);
      if (on) { hot.add(item.rel.h); hot.add(item.rel.t); }
    });
    Object.keys(nodeEls).forEach((nid) => {
      nodeEls[nid].classList.toggle('is-hot', hot.has(nid));
      nodeEls[nid].classList.toggle('is-dim', !hot.has(nid));
    });
  }
  function clearHighlight() {
    edgeEls.forEach((item) => item.el.classList.remove('is-hot', 'is-dim'));
    Object.keys(nodeEls).forEach((nid) => nodeEls[nid].classList.remove('is-hot', 'is-dim'));
  }
  function applyVisibility() {
    edgeEls.forEach((item) => {
      item.el.style.display = visible[item.rel.r] ? '' : 'none';
    });
  }

  const toggleBox = document.getElementById('relToggles');
  Object.keys(REL).forEach((key) => {
    const btn = el('button', 'toggle');
    btn.type = 'button';
    btn.setAttribute('aria-pressed', 'true');
    const sw = el('i', 'sw' + (REL[key].dash ? ' dash' : ''));
    sw.style.color = REL[key].color === '#b9ab93' ? '#8c7f6a' : REL[key].color;
    btn.append(sw, document.createTextNode(`${REL[key].label} ${S.rel_count[key]}`));
    btn.addEventListener('click', () => {
      visible[key] = !visible[key];
      btn.setAttribute('aria-pressed', String(visible[key]));
      applyVisibility();
    });
    toggleBox.append(btn);
  });
  toggleBox.append(el('span', 'hint', '悬停节点高亮关系 · 点击店铺查看单店图谱'));

  /* ---------- 单店图谱 ---------- */
  const egoStage = document.getElementById('egoStage');
  const egoTip = document.getElementById('egoTip');
  const egoList = document.getElementById('egoList');
  const evCard = document.getElementById('evCard');
  const facts = document.getElementById('shopFacts');
  const shopSelect = document.getElementById('shopSelect');
  const shopSearch = document.getElementById('shopSearch');
  let currentShop = null;

  const order = DATA.shops.slice().sort((a, b) => {
    if (a.level !== b.level) return a.level.localeCompare(b.level);
    if (a.area !== b.area) return a.area.localeCompare(b.area);
    return a.name.localeCompare(b.name, 'zh');
  });

  function fillSelect(keyword) {
    const kw = (keyword || '').trim().toLowerCase();
    shopSelect.textContent = '';
    order.filter((s) => !kw || s.name.toLowerCase().includes(kw) || s.cat.toLowerCase().includes(kw) || s.id.toLowerCase().includes(kw))
      .forEach((s) => {
        const opt = el('option', '', `${s.level} · ${s.name}（${s.cat}）`);
        opt.value = s.id;
        shopSelect.append(opt);
      });
    if (currentShop && [...shopSelect.options].some((o) => o.value === currentShop)) shopSelect.value = currentShop;
  }
  fillSelect('');
  shopSearch.addEventListener('input', () => fillSelect(shopSearch.value));
  shopSelect.addEventListener('change', () => selectShop(shopSelect.value, false));
  document.getElementById('prevShop').addEventListener('click', () => step(-1));
  document.getElementById('nextShop').addEventListener('click', () => step(1));
  function step(delta) {
    const list = [...shopSelect.options].map((o) => o.value);
    if (!list.length) return;
    const idx = list.indexOf(currentShop);
    const next = list[(idx + delta + list.length) % list.length];
    selectShop(next, false);
  }

  function renderEgo(id) {
    const shop = shopById[id];
    const rels = relsByNode[id] || [];
    const groups = { located_in: [], serves: [], near_hotel: [], night_partner: [] };
    rels.forEach((r) => groups[r.r].push(r));
    const W = 700;
    const dishes = groups.serves.map((r) => nodeById[r.t]);
    const dishGap = 42;
    const H = Math.max(470, dishes.length * dishGap + 130);
    const cx = 350;
    const cy = H / 2;
    const pos = { [id]: { x: cx, y: cy } };

    const areaRel = groups.located_in[0];
    if (areaRel) pos[areaRel.t] = { x: 95, y: cy };

    dishes.forEach((d, i) => {
      const y0 = cy - ((dishes.length - 1) * dishGap) / 2;
      pos[d.id] = { x: 610, y: y0 + i * dishGap };
    });

    const hotels = groups.near_hotel.map((r) => nodeById[r.h]);
    hotels.forEach((h, i) => {
      const ang = (-155 + (hotels.length === 1 ? 65 : (i / (hotels.length - 1)) * 130)) * (Math.PI / 180);
      pos[h.id] = { x: cx + Math.cos(ang) * 205, y: cy + Math.sin(ang) * 180 };
    });

    const partners = groups.night_partner.map((r) => nodeById[r.h === id ? r.t : r.h]);
    partners.forEach((p, i) => {
      const ang = (90 + (partners.length === 1 ? 0 : (i - (partners.length - 1) / 2) * 44)) * (Math.PI / 180);
      pos[p.id] = { x: cx + Math.cos(ang) * 175, y: cy + Math.sin(ang) * 165 };
    });

    const root = svg('svg', {
      viewBox: `0 0 ${W} ${H}`,
      role: 'img',
      'aria-label': `${shop.name} 的关系图谱，共 ${rels.length} 条关系`,
      class: 'fade-in ego-svg',
    });

    rels.forEach((r) => {
      const a = pos[r.h];
      const b = pos[r.t];
      if (!a || !b) return;
      root.append(svg('path', { class: `edge ${r.r}`, d: `M${a.x} ${a.y} L${b.x} ${b.y}`, style: 'opacity:.9' }));
    });
    Object.keys(REL).forEach((type) => {
      const far = groups[type].map((r) => pos[r.h === id ? r.t : r.h]).filter(Boolean);
      if (!far.length) return;
      const mx = far.reduce((sum, p) => sum + p.x, 0) / far.length;
      const my = far.reduce((sum, p) => sum + p.y, 0) / far.length;
      const text = REL[type].label + (far.length > 1 ? ` ×${far.length}` : '');
      root.append(svg('text', {
        class: 'ring-label',
        x: cx + (mx - cx) * 0.56,
        y: cy + (my - cy) * 0.56,
        'text-anchor': 'middle',
      }, text));
    });

    const draw = (nodeId, kind) => {
      const info = nodeById[nodeId];
      const p = pos[nodeId];
      const isCenter = nodeId === id;
      const g = svg('g', { class: `node ${info.type}${isCenter ? ' is-selected is-center' : ''}` });
      if (info.type === 'area') {
        g.append(svg('circle', { class: 'shape', cx: p.x, cy: p.y, r: 44 }));
        const parts = info.name.split('—');
        g.append(svg('text', { x: p.x, y: p.y - 3, 'text-anchor': 'middle', style: 'fill:#f4efe6;font-weight:600' }, parts[0]));
        if (parts[1]) g.append(svg('text', { x: p.x, y: p.y + 15, 'text-anchor': 'middle', style: 'fill:#f4efe6;font-weight:600' }, parts[1]));
      } else if (info.type === 'hotel') {
        g.append(svg('rect', { class: 'shape', x: p.x - 14, y: p.y - 14, width: 28, height: 28, rx: 7 }));
        g.append(svg('text', { x: p.x, y: p.y - 22, 'text-anchor': 'middle' }, short(info.name, 10)));
      } else if (info.type === 'dish') {
        g.append(svg('circle', { class: 'shape', cx: p.x, cy: p.y, r: 11 }));
        g.append(svg('text', { x: p.x, y: p.y + 26, 'text-anchor': 'middle' }, short(info.name, 8)));
      } else {
        g.append(svg('circle', { class: 'shape', cx: p.x, cy: p.y, r: isCenter ? 48 : 26 }));
        if (isCenter) {
          g.append(svg('text', { x: p.x, y: p.y - 4, 'text-anchor': 'middle', style: 'fill:#f4efe6;font-weight:600' }, short(info.name, 5)));
          g.append(svg('text', { x: p.x, y: p.y + 16, 'text-anchor': 'middle', style: 'fill:#e8dfd0;font-size:12px' }, `${info.raw.level} 级 · ${info.raw.cat}`));
        } else {
          g.append(svg('text', { x: p.x, y: p.y + 44, 'text-anchor': 'middle' }, short(info.name, 10)));
        }
      }
      g.addEventListener('mouseenter', () => {
        egoTip.innerHTML = tipHtml(nodeId);
        egoTip.classList.add('on');
        const box = egoStage.getBoundingClientRect();
        const scale = box.width / W;
        egoTip.style.left = Math.min(Math.max(10, p.x * scale - 90), box.width - 250) + 'px';
        egoTip.style.top = Math.max(10, p.y * scale - 70) + 'px';
      });
      g.addEventListener('mouseleave', () => egoTip.classList.remove('on'));
      root.append(g);
    };
    Object.keys(pos).forEach((nid) => draw(nid));

    egoStage.querySelectorAll('svg').forEach((n) => n.remove());
    egoStage.append(root);

    egoList.textContent = '';
    rels.forEach((r) => {
      const li = el('li');
      const k = el('span', 'k', REL[r.r].label);
      const arrow = el('span', 'arrow', `${nodeById[r.h].name} → ${nodeById[r.t].name}`);
      li.append(k, arrow);
      (r.e || []).forEach((eid) => {
        const chip = el('button', 'ev-chip', eid);
        chip.type = 'button';
        chip.addEventListener('click', () => showEvidence(eid));
        li.append(chip);
      });
      if (!r.e || !r.e.length) li.append(el('span', 'arrow', '未关联证据'));
      egoList.append(li);
    });
    if (!rels.length) egoList.append(el('li', '', '该店铺暂无关系记录。'));

    evCard.hidden = true;
    facts.textContent = '';
    facts.append(el('h3', '', shop.name));
    facts.append(el('div', 'sub', `${shop.id} · ${shop.area === 'A' ? '清名桥—南长街' : '崇安寺—南禅寺'} · ${shop.address}`));
    const dl = el('dl');
    const rows = [
      ['等级', null],
      ['类别', shop.cat],
      ['人均', shop.price === null || shop.price === undefined ? '未知' : `${shop.price} 元`],
      ['评分', shop.rating ? `${shop.rating} / 5` : '未知'],
      ['时段', shop.hours_label],
      ['招牌菜', (shop.sig || []).join('、') || '—'],
      ['座位', shop.seat === null ? '未知' : shop.seat ? '有' : '无'],
      ['辣度', shop.spicy === null ? '未知' : shop.spicy ? '辣' : '不辣'],
      ['过敏原', shop.allergens === null ? '未知' : shop.allergens.length ? shop.allergens.join('、') : '未申报'],
      ['老店年数', shop.heritage === null ? '未知' : `${shop.heritage} 年`],
      ['建议停留', `${shop.stay} 分钟`],
      ['关系', `${rels.length} 条`],
    ];
    rows.forEach(([k, v]) => {
      const dt = el('dt', '', k);
      const dd = el('dd');
      if (v === null) {
        dd.append(el('span', `badge ${shop.level}`, `${shop.level} 级`));
      } else {
        dd.textContent = v;
      }
      dl.append(dt, dd);
    });
    facts.append(dl);
  }

  function showEvidence(eid) {
    const e = DATA.ev[eid];
    evCard.textContent = '';
    if (!e) {
      evCard.append(el('h4', '', eid), el('p', '', '未找到该证据记录。'));
      evCard.hidden = false;
      return;
    }
    evCard.append(el('h4', '', `${eid} · 字段 ${e.field} · 结论 ${e.result}`));
    evCard.append(el('p', '', `${e.source_type} · ${e.title}`));
    evCard.append(el('p', '', `观察 ${e.observed_at} · 到期 ${e.expires_at} · 目标 ${e.target}`));
    evCard.append(el('p', 'quote', e.quote));
    if (e.url) {
      const src = el('p', 'src');
      const a = el('a', '', e.url);
      a.href = e.url;
      a.target = '_blank';
      a.rel = 'noreferrer noopener';
      src.append(document.createTextNode('来源链接：'), a);
      evCard.append(src);
    }
    evCard.hidden = false;
  }

  function selectShop(id, scroll) {
    if (!shopById[id]) return;
    currentShop = id;
    selectedShop = id;
    if ([...shopSelect.options].some((o) => o.value === id)) shopSelect.value = id;
    Object.keys(nodeEls).forEach((nid) => nodeEls[nid].classList.toggle('is-selected', nid === id));
    renderEgo(id);
    if (scroll) document.getElementById('ego').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /* ---------- 数据体检 ---------- */
  const health = document.getElementById('healthBars');
  const barGroups = [
    { title: '关系类型分布', items: Object.keys(REL).map((k) => [REL[k].label, S.rel_count[k], '']) },
    { title: '每条关系挂的证据数', items: Object.entries(S.rel_ev_len).map(([k, v]) => [`${k} 条`, v, 'teal']) },
    { title: '证据来源类型', items: Object.entries(S.ev_source).sort((a, b) => b[1] - a[1]).map(([k, v]) => [k, v, 'amber']) },
    { title: '证据支持的字段', items: Object.entries(S.ev_field).sort((a, b) => b[1] - a[1]).map(([k, v]) => [k, v, 'ink']) },
    { title: '证据结论', items: Object.entries(S.ev_result).sort((a, b) => b[1] - a[1]).map(([k, v]) => [k, v, 'teal']) },
    { title: '店铺等级', items: Object.entries(S.levels).map(([k, v]) => [`${k} 级`, v, '']) },
  ];
  barGroups.forEach((group) => {
    const box = el('div', 'bar-group');
    box.append(el('h3', '', group.title));
    const max = Math.max(...group.items.map((i) => i[1]), 1);
    group.items.forEach(([label, value, tone]) => {
      const row = el('div', 'bar');
      const track = el('div', 'track');
      const fill = el('div', 'fill' + (tone ? ' ' + tone : ''));
      fill.style.width = `${Math.max(4, (value / max) * 100)}%`;
      track.append(fill);
      row.append(el('span', '', label), track, el('span', 'num', fmt(value)));
      box.append(row);
    });
    health.append(box);
  });

  /* ---------- 初始化 ---------- */
  const params = new URLSearchParams(location.search);
  const only = params.get('only');
  if (only) {
    document.body.classList.add('shot');
    const target = document.getElementById(only);
    if (target) target.classList.add('is-shot');
  }
  selectShop(params.get('shop') || order[0].id, false);
  applyVisibility();
})();
</script>
</body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成图谱说明与可视化 HTML")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    raw = args.data.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    payload = build_payload(data, hashlib.sha256(raw).hexdigest())
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = TEMPLATE.replace("__PAYLOAD__", blob)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html, encoding="utf-8")
    stats = payload["stats"]
    print(f"已生成 {args.out}（{len(html.encode('utf-8'))} 字节）")
    print(f"实体 {stats['entities']} · 关系 {stats['relations']} · 证据 {stats['evidence']}")
    print("关系分布：" + "，".join(f"{k}={v}" for k, v in stats["rel_count"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
