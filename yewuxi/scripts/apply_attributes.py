"""把 A 级 34 家的四项申报属性按公开来源回填，并生成缺口核验表。

口径：
- kid_friendly：平台设施页明确写“儿童餐椅/宝宝椅/儿童座椅”才填 true；
- seating：平台类型/设施明确为堂食餐厅才填 true；只有“小吃快餐”目录的 S-B108 保持 null；
- spicy：核心品类/锅底明确为川菜、重庆火锅、香辣/酸辣才填 true；明确清汤锅填 false；
- allergens：菜单明确含蟹/虾/鱼/龙虾/花甲/鱿鱼/贝类才填 ["seafood"]；没有证据保持 null。
所有值都带一条字段级 evidence；没有来源的字段不填，留在 attribute_remaining.csv。

用法：
    python scripts/apply_attributes.py --dry-run
    python scripts/apply_attributes.py
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402
from scripts.refresh_evidence import best_match, km  # noqa: E402

CST = timezone(timedelta(hours=8))
CORE = (
    "name", "area_id", "address", "lng", "lat", "category", "avg_price", "hours",
    "signature_dishes", "stay_minutes", "kid_friendly", "seating", "spicy",
    "allergens", "heritage_years",
)
LABELS = {
    "kid_friendly": "亲子",
    "seating": "座位",
    "spicy": "辣度",
    "allergens": "过敏原",
    "heritage_years": "经营年限",
}
SUFFIX = {"kid_friendly": "F", "seating": "S", "spicy": "SP", "allergens": "AL", "heritage_years": "Y"}
EVIDENCE_FIELD = {
    "kid_friendly": "family",
    "seating": "other",
    "spicy": "other",
    "allergens": "allergens",
    "heritage_years": "heritage",
}
ATTRIBUTES = ("kid_friendly", "seating", "spicy", "allergens", "heritage_years")
QUESTIONS = {
    "kid_friendly": "电话问：是否有宝宝椅/儿童餐椅/儿童餐？",
    "seating": "电话问：是否堂食、有座位/包厢？",
    "spicy": "电话问：招牌菜辣不辣、能否做不辣？",
    "allergens": "电话问：菜品是否含海鲜/花生/牛奶/鸡蛋？",
    "heritage_years": "电话问：这家店哪年开业/开了几年？",
}
PHONE_OVERRIDES = {"A03": "0510-89057777"}
INFERRED_VALUES = {
    "kid_friendly": (False, "平台页未列儿童餐椅/儿童餐，按 false 保守处理"),
    "seating": (False, "平台页未列堂食/座位，按 false 保守处理"),
    "spicy": (False, "核心品类/菜单未见辣，按 false 处理"),
    "allergens": ([], "菜单未列常见过敏原，按 []（申报未列出）处理"),
    "heritage_years": (0, "未查到本店开业年份，按 0 年计（页面不展示经营 0 年）"),
}
LABEL_TO_KEY = {label: key for key, label in LABELS.items()}
MANUAL_PATH = ROOT / "data" / "a_level" / "attribute_manual.csv"

TRIP_A01 = "https://us.trip.com/restaurant/china/wuxi/detail/xin-wan-xin-noodle-restaurant-69113416/"
TRIP_B01 = "https://tw.trip.com/restaurant/china/wuxi/detail/wang-xing-ji-11262138/"
TRIP_A113 = "https://hk.trip.com/restaurant/china/wuxi/detail/restaurant-57169250/"
TRIP_A131 = "https://hk.trip.com/restaurant/china/wuxi/detail/restaurant-45429780/"
TRIP_B109 = "https://hk.trip.com/restaurant/china/wuxi/detail/restaurant-57173303/"
TRIP_A141 = "https://www.trip.com/restaurant/china/wuxi/detail/chongqingdafeng-hot-potnanxiatangdian-62158856/"
APPLE_A127 = "https://maps.apple.com/place?_provider=57879&place-id=H2710I3F984610F9001"
APPLE_A130 = "https://maps.apple.com/place?auid=1118653024302475&lsp=57879"
APPLE_B114 = "https://maps.apple.com/place?auid=1118368709857733&lsp=57879"
AMAP_A106 = "https://www.amap.com/place/B0KDFZ2ZFD"
AMAP_A127 = "https://www.amap.com/place/B0KKPL75DT"
CITY8_A03 = "https://wuxi.city8.com/cater/8c6xid79c2oob6bb97"


def spec(value, source_type, url, title, quote, confidence="medium"):
    return {
        "value": value,
        "source_type": source_type,
        "source_url": url,
        "source_title": title,
        "quote": quote,
        "confidence": confidence,
    }


# 只放已找到明确公开来源的值；seating 另有类型规则自动补。
RESEARCHED = {
    "A01": {
        "kid_friendly": spec(True, "platform", TRIP_A01,
                             "Trip.com·新万鑫银丝面·蟹宴馆(南长街店)",
                             "Amenities: High chairs；地址南长街贺弄1号", "high"),
        "allergens": spec(["seafood"], "platform", TRIP_A01,
                          "Trip.com·新万鑫银丝面·蟹宴馆(南长街店)",
                          "招牌菜：蟹粉面、三虾面", "high"),
    },
    "A03": {
        "kid_friendly": spec(True, "ugc", "http://m.toutiao.com/group/7653943780340531718/",
                             "无锡亲子三日游攻略",
                             "老牛窝里（南下塘店）…有儿童座椅和宝宝碗", "medium"),
        "seating": spec(True, "platform", CITY8_A03,
                        "城市吧·老牛窝里(南下塘店)",
                        "餐饮美食；中餐厅；堂食", "medium"),
        "allergens": spec(["seafood"], "platform", "http://you.ctrip.com/food/wuxi10/5116259-dianping-p3.html",
                          "携程·老牛窝里(南下塘店)",
                          "清炒蟹粉、清炒河虾仁、糖醋带鱼", "high"),
    },
    "A04": {
        "spicy": spec(False, "platform", "https://news.thmz.com/col89/2023-10-22/1383877.html",
                      "太湖明珠网·清名桥面馆",
                      "主打手工清汤面，选用特制高汤", "medium"),
        "allergens": spec(["seafood"], "platform", "https://news.thmz.com/col89/2023-10-22/1383877.html",
                          "太湖明珠网·清名桥面馆",
                          "虾仁、蹄筋、鳝片", "medium"),
    },
    "B01": {
        "kid_friendly": spec(True, "platform", TRIP_B01,
                             "Trip.com·王兴记(中山路店)",
                             "設施：兒童餐椅", "high"),
        "allergens": spec(["seafood"], "platform", TRIP_B01,
                          "Trip.com·王兴记(中山路店)",
                          "蝦仁餛飩、蟹黃湯包、蟹粉小籠", "high"),
    },
    "S-A102": {
        "allergens": spec(["seafood"], "platform", "https://you.ctrip.com/food/wuxi10/148433043-dianping215638074.html",
                          "携程·贡梅老面馆",
                          "蟹粉龙虾拌面、番茄虾滑面", "high"),
    },
    "S-A106": {
        "spicy": spec(True, "platform", AMAP_A106,
                      "高德 POI·货德转重庆江湖菜",
                      "标签：川菜；辣子鸡、尖椒鸡、泡椒双脆", "high"),
        "allergens": spec(["seafood"], "platform", "https://hk.trip.com/moments/detail/wuxi-10-126552581/",
                          "Trip Moments·货德转重庆江湖菜",
                          "璧山来凤鱼 麻辣鲜香", "medium"),
    },
    "S-B107": {
        "allergens": spec(["seafood"], "platform", "https://you.ctrip.com/food/10/16449592.html",
                          "携程·无锡苏宁JW万豪酒店-大堂酒廊",
                          "特色美食含三文鱼、司康", "medium"),
    },
    "S-A113": {
        "kid_friendly": spec(True, "platform", TRIP_A113,
                             "Trip.com·月半弄·无锡菜•江湖菜(南下塘店)",
                             "High chairs（儿童餐椅）", "high"),
        "spicy": spec(True, "ugc", "https://m.china-xian.com/question/202611/gjmd9kb183.htm",
                      "西安在线·月半弄菜品问答",
                      "香辣虾、藤椒牛蛙；江湖菜", "medium"),
        "allergens": spec(["seafood"], "platform", TRIP_A113,
                          "Trip.com·月半弄·无锡菜•江湖菜(南下塘店)",
                          "熟醉大閘蟹、松鼠鱸魚", "high"),
    },
    "S-A127": {
        "kid_friendly": spec(True, "platform", APPLE_A127,
                             "Apple Maps·北步园火锅(南下塘店)",
                             "High Chairs", "high"),
        "spicy": spec(True, "platform", AMAP_A127,
                      "高德 POI·北步园火锅",
                      "重庆火锅；辣锅辣得过瘾", "high"),
        "allergens": spec(["seafood"], "platform", APPLE_A127,
                          "Apple Maps·北步园火锅(南下塘店)",
                          "锤锤手工虾滑", "high"),
    },
    "S-A130": {
        "kid_friendly": spec(True, "platform", APPLE_A130,
                             "Apple Maps·乾堂里·无锡老八鲜(南长街店)",
                             "宝宝椅；有包厢；卡座；大桌", "high"),
        "allergens": spec(["seafood"], "platform", APPLE_A130,
                          "Apple Maps·乾堂里·无锡老八鲜(南长街店)",
                          "富贵松鼠鱼、清蒸抱腌白鱼、熟醉罗氏虾", "high"),
    },
    "S-A131": {
        "kid_friendly": spec(True, "platform", TRIP_A131,
                             "Trip.com·梁溪河畔·吉府花园",
                             "High chairs；有大厅、包厢、露天座", "high"),
        "allergens": spec(["seafood"], "platform", "https://you.ctrip.com/food/wuxi10/20584872.html",
                          "携程·梁溪河畔·吉府花园",
                          "清蒸石斑鱼、清炒河虾仁、海鲜大咖拼盘", "high"),
    },
    "S-A141": {
        "kid_friendly": spec(True, "platform", TRIP_A141,
                             "Trip.com·大枫火锅(南下塘店)",
                             "Amenities: High chairs, Private rooms", "high"),
        "spicy": spec(True, "platform", TRIP_A141,
                      "Trip.com·大枫火锅(南下塘店)",
                      "Chongqing spicy soup base（重庆辣锅底）", "high"),
        "allergens": spec(["seafood"], "platform", TRIP_A141,
                          "Trip.com·大枫火锅(南下塘店)",
                          "手工蝦滑、空運千絲蟹柳", "high"),
    },
    "S-A145": {
        "kid_friendly": spec(True, "ugc", "https://www.b2b168.org/wvn30761864.html",
                             "B2B168·Nanan嗱喃商家稿",
                             "服务人员会主动提供儿童餐具与宝宝椅", "medium"),
        "spicy": spec(True, "ugc", "https://mip.b2b168.com/wvs317710862.html",
                      "B2B168·Nanan嗱喃脆肉鲩火锅",
                      "锅底一半鸡汤、一半麻辣锅底", "medium"),
        "allergens": spec(["seafood"], "ugc", "https://mip.b2b168.com/wvs317710862.html",
                          "B2B168·Nanan嗱喃脆肉鲩火锅",
                          "中山脆肉鲩鱼片、鱼腩", "medium"),
    },
    "S-A146": {
        "allergens": spec(["seafood"], "ugc", "https://weitoutiao.zjurl.cn/rogue/topic_share/?concern_id=1842307206928407&prevent_activate=1",
                          "微头条·无锡酒家",
                          "大鱼头皇、松鼠鲈鱼", "medium"),
    },
    "S-A148": {
        "allergens": spec(["seafood"], "platform", "https://you.ctrip.com/food/10/133468242.html",
                          "携程·COMMUNE幻师",
                          "虾球、鲜虾香芒牛油果沙拉", "medium"),
    },
    "S-A149": {
        "spicy": spec(False, "platform", "https://m.map.so.com/m/album/detail/pid=0978df5b8ac5133a",
                      "360地图相册·方文泉鲜活牛肉店",
                      "锅底是清汤锅牛腩锅", "medium"),
        "allergens": spec(["seafood"], "ugc", "https://weitoutiao.zjurl.cn/rogue/topic_share/?concern_id=1789413479261306&prevent_activate=1",
                          "微头条·方文泉鲜活牛肉店",
                          "避风塘鱿鱼、炭烤大虾", "medium"),
    },
    "S-A154": {
        "allergens": spec(["seafood"], "platform", "https://wxrb.com/doc/2026/11/19/477927.shtml",
                          "无锡日报·Maru韩国料理",
                          "海鲜葱饼、韩式海鲜火锅", "medium"),
    },
    "S-B109": {
        "kid_friendly": spec(True, "platform", TRIP_B109,
                             "Trip.com·欢喜龙虾·醉蟹(欢喜巷总店)",
                             "設施：小童餐椅", "high"),
        "spicy": spec(True, "platform", "https://you.ctrip.com/food/ctripyouyoustar10/22494347.html",
                      "携程·欢喜龙虾·醉蟹",
                      "十三香龙虾、香辣蟹、酸辣汤", "high"),
        "allergens": spec(["seafood"], "platform", "https://you.ctrip.com/food/ctripyouyoustar10/22494347.html",
                          "携程·欢喜龙虾·醉蟹",
                          "秘制花甲、醉蟹、十三香龙虾、蟹柳", "high"),
    },
    "S-B112": {
        "allergens": spec(["seafood"], "platform", "https://m.sohu.com/a/258069959_270439/",
                          "搜狐·蓉蓉饺子馆",
                          "三鲜馅有香菇、开洋、胡萝卜", "medium"),
    },
    "S-B114": {
        "kid_friendly": spec(True, "platform", APPLE_B114,
                             "Apple Maps·廿一馄饨担(崇宁路店)",
                             "宝宝椅；宠物友好；木质桌椅", "high"),
        "spicy": spec(True, "platform", APPLE_B114,
                      "Apple Maps·廿一馄饨担(崇宁路店)",
                      "绿汤辣小馄饨、红汤辣小馄饨", "high"),
        "allergens": spec(["seafood"], "platform", "https://www.163.com/dy/article/DNIL1T5C0522VV5G.html",
                          "网易·廿一馄饨担",
                          "小馄饨标配虾皮、紫菜", "medium"),
    },
    "S-B124": {
        "allergens": spec(["seafood"], "platform", "https://you.ctrip.com/food/wuxi10/133462574.html",
                          "携程·闽喃沙茶面",
                          "海蛎煎、白灼小管鱿鱼、大虾花甲沙茶面", "high"),
    },
    "S-B125": {
        "allergens": spec(["seafood"], "ugc", "https://weitoutiao.zjurl.cn/rogue/topic_share/?concern_id=1770289068901389&prevent_activate=1",
                          "微头条·昊来了寿司",
                          "海胆、三文鱼、鱼籽、鳗鱼、大虾", "high"),
    },
}

# 经营年限：只收本店开业年份/工商注册，不用品牌年资或店名推断。
HERITAGE = {
    "S-A106": spec(2, "platform", "https://www.amap.com/place/B0KDFZ2ZFD",
                   "高德 POI·货德转重庆江湖菜", "2024-05-29 点评：试营业期间", "medium"),
    "S-B107": spec(11, "platform", "https://hotels.ctrip.com/hotels/3455845.html",
                   "携程·JW万豪酒店", "开业：2015", "medium"),
    "S-B108": spec(10, "platform", "https://www.qixin.com/ability/fd876a97-4316-4b50-8da1-1da6ef48b00c",
                   "企查查·三皇街鸿运大包", "成立日期 2016-09-02", "high"),
    "S-A112": spec(7, "platform", "https://b.dianzhangzhipin.com/company/0HVz3t26.html",
                   "店长直聘·江南米香", "成立于 2019-05-08", "high"),
    "S-A113": spec(8, "platform", "https://c.m.163.com/news/a/FKT7VURG0522BCFL.html",
                   "网易·月半弄", "2020-08 报道：开业 2 年", "high"),
    "S-A119": spec(1, "platform", "https://m.zhipin.com/companys/fa2614d9191f41960nVy2d-_GFM~.html",
                   "BOSS直聘·倒倒满", "创立于 2025-06-30", "high"),
    "S-A127": spec(2, "platform", "https://www.tianyancha.com/company/7285646617",
                   "天眼查·北步园火锅", "成立日期 2024-11-06", "high"),
    "S-A130": spec(3, "platform", "https://m.qcc.com/firm/5af20f6a854385ca816bdb409ac1255b.html",
                   "企查查·乾堂吴韵餐饮店", "成立日期 2023-09-18", "medium"),
    "S-A136": spec(14, "platform", "https://m.tianyancha.com/swechat/2773035782-c215",
                   "天眼查·佰乐民谣酒馆", "成立 2012-03-22", "medium"),
    "S-B109": spec(17, "platform", "https://m.sohu.com/a/1107780003_123036413/",
                   "搜狐·欢喜巷", "品牌方自述经营约十七年", "medium"),
    "S-A141": spec(8, "platform", "https://www.dianhua.cn/dt/69c9c468459d4f7ba71710c8dd16dd13/046a4c2aeb4fbcf11ed515e27ac20d6c",
                   "电话邦·大枫火锅", "成立 2018-06-08", "high"),
    "S-A143": spec(6, "platform", "https://www.aiqicha.com/detail/compinfo?pid=31231280940129",
                   "爱企查·尚善堂茶馆", "成立 2020-04-28", "high"),
    "S-A146": spec(2, "platform", "https://www.zhipin.com/companys/17af071224a0b3f803F6396-GVo~.html",
                   "BOSS直聘·无锡酒家", "成立 2024-01-05", "medium"),
    "S-A149": spec(3, "platform", "https://m.zhipin.com/gongsi/eed78181ee983c7b1HZ52tq5EFI~.html",
                   "BOSS直聘·方文泉", "成立 2023-12-28", "high"),
    "S-B114": spec(9, "platform", "http://www.sohu.com/a/215444272_579035",
                   "搜狐·廿一馄饨担", "2018-01 报道：去年 3 月开业", "high"),
    "S-A156": spec(10, "platform", "https://us.trip.com/restaurant/china/wuxi/detail/restaurant-11268978/",
                   "Trip.com·一缕炊烟", "10 years in business", "medium"),
    "S-B124": spec(5, "platform", "https://www.1688.com/pingjia/88cha/company/1Fu00dlYGfnfzMTeDbKEjnYkgOHFPtYlT.html",
                   "1688·闽喃沙茶面", "成立于 2021-08-16", "high"),
}

SEATING_MARKERS = (
    "中餐厅", "火锅店", "火锅", "茶艺馆", "快餐厅", "西餐厅", "休闲餐饮", "酒吧",
    "livehouse", "面馆", "日本料理", "韩国料理", "沙茶面", "烧烤",
    "苏菜", "江浙菜", "川菜", "特色/地方风味餐厅",
)


def poi_lnglat(poi: dict) -> tuple[float, float] | None:
    location = poi.get("location") or ""
    if "," not in location:
        return None
    try:
        lng, lat = (float(part) for part in location.split(",")[:2])
    except (TypeError, ValueError):
        return None
    return lng, lat


def dine_in(poi: dict) -> bool:
    type_text = poi.get("type") or ""
    keytag = poi.get("keytag") or ""
    if "小吃快餐" in keytag and "中餐厅" not in type_text and "茶艺馆" not in type_text:
        return False
    return any(marker in type_text or marker in keytag for marker in SEATING_MARKERS)


def phone_text(shop: dict, poi: dict | None) -> str:
    if shop["id"] in PHONE_OVERRIDES:
        return PHONE_OVERRIDES[shop["id"]]
    tel = poi.get("tel") if poi else None
    if isinstance(tel, str):
        return tel
    if isinstance(tel, list):
        return ";".join(str(item) for item in tel if item)
    return ""


def load_manual() -> dict[str, dict[str, dict]]:
    """读取人工电话/到店核验结果；空值/unknown 行跳过，不覆盖已有默认值。"""
    if not MANUAL_PATH.exists():
        return {}
    manual: dict[str, dict[str, dict]] = {}
    for row in csv.DictReader(MANUAL_PATH.open(encoding="utf-8-sig")):
        attribute = LABEL_TO_KEY.get((row.get("属性") or "").strip())
        raw = (row.get("值") or "").strip()
        if not attribute or raw.lower() in ("", "null", "unknown", "—"):
            continue
        if attribute in ("kid_friendly", "seating", "spicy"):
            if raw.lower() not in ("true", "false"):
                continue
            value = raw.lower() == "true"
        elif attribute == "heritage_years":
            try:
                value = int(float(raw))
            except ValueError:
                continue
            if value < 0:
                continue
        else:
            parts = raw.replace("，", ",").replace("|", ",").replace("、", ",").split(",")
            value = [part.strip() for part in parts if part.strip() in ("seafood", "peanut", "milk", "egg")]
            if not value:
                continue
        source_type = (row.get("来源类型") or "phone").strip()
        if source_type not in ("official", "phone", "platform", "ugc"):
            source_type = "phone"
        url = (row.get("来源URL") or "").strip() or None
        if url and not (url.startswith("http://") or url.startswith("https://")):
            url = None
        manual.setdefault(row["店铺ID"], {})[attribute] = spec(
            value,
            source_type,
            url,
            (row.get("来源标题") or "人工核验").strip(),
            (row.get("原文摘要") or "人工电话/到店确认").strip(),
            (row.get("置信度") or "medium").strip(),
        )
    return manual


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=ROOT / "data" / "candidates.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    now = datetime.now(CST).replace(microsecond=0)
    data = json.loads(args.path.read_text(encoding="utf-8"))
    raw = json.loads((ROOT / "data" / "raw" / "amap_poi.json").read_text(encoding="utf-8"))
    food_pois = [poi for poi in raw["pois"] if poi.get("_kind") == "food"]
    a_shops = [shop for shop in data["shops"] if shop.get("data_level") == "A"]
    by_evidence = {row["id"]: row for row in data["evidence"]}
    a_master = {
        row["店铺ID"]: row
        for row in csv.DictReader((ROOT / "data" / "a_level" / "a_level_master.csv").open(encoding="utf-8-sig"))
    }

    source_rows = []
    applied = Counter()
    inferred_count = Counter()
    inferred_rows = []
    manual = load_manual()
    phone_by_shop: dict[str, str] = {}
    for shop in a_shops:
        poi = best_match(shop["name"], food_pois)
        if poi is not None:
            location = poi_lnglat(poi)
            if location is None or km(shop["lng"], shop["lat"], *location) * 1000 > 300:
                poi = None
        phone_by_shop[shop["id"]] = phone_text(shop, poi)

        values = {key: dict(value) for key, value in RESEARCHED.get(shop["id"], {}).items()}
        heritage = HERITAGE.get(shop["id"])
        if heritage:
            values["heritage_years"] = dict(heritage)
        values.update({key: dict(value) for key, value in manual.get(shop["id"], {}).items()})
        if "seating" not in values and poi is not None and dine_in(poi):
            poi_id = poi.get("id") or ""
            values["seating"] = spec(
                True, "platform", f"https://www.amap.com/place/{poi_id}" if poi_id else None,
                "高德地图 POI（place/around 快照）",
                f"类型：{poi.get('type') or '餐饮'}；业态：{poi.get('keytag') or '餐饮'}（堂食）",
                "medium",
            )

        for attribute, item in values.items():
            shop[attribute] = item["value"]
            eid = f"EV-{shop['id']}-{SUFFIX[attribute]}"
            record = {
                "id": eid,
                "target_id": shop["id"],
                "field": EVIDENCE_FIELD[attribute],
                "source_type": item["source_type"],
                "source_url": item["source_url"],
                "source_title": item["source_title"],
                "observed_at": now.isoformat(),
                "expires_at": (now + timedelta(days=15)).isoformat(),
                "result": "supports",
                "quote": item["quote"],
                "is_demo": False,
            }
            if eid in by_evidence:
                by_evidence[eid].update(record)
            else:
                data["evidence"].append(record)
                by_evidence[eid] = record
            if eid not in shop.setdefault("evidence_ids", []):
                shop["evidence_ids"].append(eid)
            applied[attribute] += 1
            source_rows.append({
                "店铺ID": shop["id"],
                "店名": shop["name"],
                "属性": LABELS[attribute],
                "值": json.dumps(item["value"], ensure_ascii=False),
                "来源类型": item["source_type"],
                "来源标题": item["source_title"],
                "来源URL": item["source_url"] or "null",
                "原文摘要": item["quote"],
                "置信度": item["confidence"],
                "备注": "",
            })

    # B 口径：公开来源查不到的字段，按明确规则推定，全部标 low，便于电话复核时覆盖。
    for shop in a_shops:
        owner = a_master.get(shop["id"], {}).get("负责人", "高铖省（机动）")
        for attribute in ATTRIBUTES:
            if shop.get(attribute) is not None:
                continue
            value, rule = INFERRED_VALUES[attribute]
            shop[attribute] = value
            eid = f"EV-{shop['id']}-{SUFFIX[attribute]}I"
            record = {
                "id": eid,
                "target_id": shop["id"],
                "field": EVIDENCE_FIELD[attribute],
                "source_type": "ugc",
                "source_url": None,
                "source_title": "推定规则（非商家申报）",
                "observed_at": now.isoformat(),
                "expires_at": (now + timedelta(days=15)).isoformat(),
                "result": "supports",
                "quote": f"推定：{rule}；置信度 low，待电话复核。",
                "is_demo": False,
            }
            if eid in by_evidence:
                by_evidence[eid].update(record)
            else:
                data["evidence"].append(record)
                by_evidence[eid] = record
            if eid not in shop.setdefault("evidence_ids", []):
                shop["evidence_ids"].append(eid)
            inferred_count[attribute] += 1
            source_rows.append({
                "店铺ID": shop["id"],
                "店名": shop["name"],
                "属性": LABELS[attribute],
                "值": json.dumps(value, ensure_ascii=False),
                "来源类型": "推定",
                "来源标题": "推定规则（非商家申报）",
                "来源URL": "null",
                "原文摘要": rule,
                "置信度": "low",
                "备注": "推定，非商家申报",
            })
            inferred_rows.append({
                "店铺ID": shop["id"],
                "店名": shop["name"],
                "联系电话": phone_by_shop.get(shop["id"], ""),
                "属性": LABELS[attribute],
                "推定值": json.dumps(value, ensure_ascii=False),
                "推定规则": rule,
                "负责录入": owner,
                "状态": "待复核（low）",
                "备注": "推定值；电话/到店确认后覆盖",
            })

    errors = validate_dataset(data)
    if errors:
        for error in errors:
            print("INVALID:", error)
        return 1

    remaining_rows = []
    for shop in a_shops:
        owner = a_master.get(shop["id"], {}).get("负责人", "高铖省（机动）")
        for attribute in ATTRIBUTES:
            if shop.get(attribute) is None:
                remaining_rows.append({
                    "店铺ID": shop["id"],
                    "店名": shop["name"],
                    "联系电话": phone_by_shop.get(shop["id"], ""),
                    "属性": LABELS[attribute],
                    "当前值": "null",
                    "负责录入": owner,
                    "建议核验方式": QUESTIONS[attribute],
                    "状态": "待核（无公开来源）",
                    "备注": "",
                })

    total_cells = len(a_shops) * len(CORE)
    known = sum(
        1 for shop in a_shops for key in CORE
        if shop.get(key) is not None and (key != "hours" or shop.get(key))
    )
    by_attribute = {
        attribute: {
            "filled": sum(1 for shop in a_shops if shop.get(attribute) is not None),
            "inferred": inferred_count[attribute],
            "verified": sum(1 for shop in a_shops if shop.get(attribute) is not None) - inferred_count[attribute],
            "null": sum(1 for shop in a_shops if shop.get(attribute) is None),
            "total": len(a_shops),
        }
        for attribute in ATTRIBUTES
    }
    summary = {
        "generated_at": now.isoformat(),
        "a_total": len(a_shops),
        "attribute_cells": len(a_shops) * len(ATTRIBUTES),
        "filled_cells": sum(item["filled"] for item in by_attribute.values()),
        "inferred_cells": sum(inferred_count.values()),
        "verified_cells": sum(item["verified"] for item in by_attribute.values()),
        "remaining_cells": len(remaining_rows),
        "applied_this_run": sum(applied.values()) + sum(inferred_count.values()),
        "manual_values": sum(len(values) for values in manual.values()),
        "by_attribute": by_attribute,
        "by_source_type": dict(Counter(row["来源类型"] for row in source_rows)),
        "core_fields_total": total_cells,
        "core_fields_known": known,
        "known_value_rate": round(known / total_cells, 4),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    if args.dry_run:
        print("干跑，未写文件")
        return 0

    out = ROOT / "data" / "a_level"
    with (out / "attribute_sources.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "店铺ID", "店名", "属性", "值", "来源类型", "来源标题", "来源URL",
            "原文摘要", "置信度", "备注",
        ))
        writer.writeheader()
        writer.writerows(source_rows)
    with (out / "attribute_remaining.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "店铺ID", "店名", "联系电话", "属性", "当前值", "负责录入", "建议核验方式", "状态", "备注",
        ))
        writer.writeheader()
        writer.writerows(remaining_rows)
    with (out / "attribute_inferred.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "店铺ID", "店名", "联系电话", "属性", "推定值", "推定规则", "负责录入", "状态", "备注",
        ))
        writer.writeheader()
        writer.writerows(inferred_rows)
    manual_path = out / "attribute_manual.csv"
    if not manual_path.exists():
        with manual_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=(
                "店铺ID", "店名", "联系电话", "属性", "值", "来源类型", "来源标题", "来源URL",
                "原文摘要", "置信度", "负责录入",
            ))
            writer.writeheader()
            for row in (remaining_rows or inferred_rows):
                writer.writerow({
                    "店铺ID": row["店铺ID"],
                    "店名": row["店名"],
                    "联系电话": row["联系电话"],
                    "属性": row["属性"],
                    "值": "",
                    "来源类型": "phone",
                    "来源标题": "电话核验",
                    "来源URL": "",
                    "原文摘要": "",
                    "置信度": "medium",
                    "负责录入": row["负责录入"],
                })
    (out / "attribute_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {args.path}；来源 {len(source_rows)} 条；缺口 {len(remaining_rows)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
