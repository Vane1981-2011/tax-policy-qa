#!/usr/bin/env python3
"""构建《新增值税法学习手册》专题数据。

输入
  tools/handbook-source.json   小颖言税原手册的篇目快照（标题 / 链接 / 分节）
  data.json.gz                 本库政策法规（按文号、标题匹配）
  library.json.gz              本库解读与问答（按标题匹配）

输出
  handbook.json                学习手册页（handbook.html）的数据源

匹配原则：只认「文号完全一致」或「规范化标题完全一致」两种硬命中；
不做相似度 / 包含匹配——把「增值税一般纳税人登记」当成「…思维导图」会制造假可读。
每条的 ``match`` 字段记录命中依据，便于复核。

用法
  python3 tools/build_handbook.py                # 用本地快照重建 handbook.json
  python3 tools/build_handbook.py --refresh      # 先抓最新原手册再重建
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_JSON = ROOT / "tools" / "handbook-source.json"
DATA_GZ = ROOT / "data.json.gz"
LIB_GZ = ROOT / "library.json.gz"
OUT_JSON = ROOT / "handbook.json"

ARTICLE_URL = "https://www.yingtax.cn/article/online-243defc3-3a7f-4e2d-882f-af0f466f030c.html"
SOURCE_PAGE = "https://www.yingtax.cn/?readpage=1&id=online-243defc3-3a7f-4e2d-882f-af0f466f030c"
SOURCE_TITLE = "新增值税法学习手册"
SOURCE_AUTHOR = "小颖言税"
SNAPSHOT = "2027-01-02"

# 本页自写的阶段导语（不是原手册的正文）
SECTIONS = [
    {
        "id": "law", "ordinal": "一", "name": "政策原文", "nav": "政策原文", "goal": "建立框架",
        "intro": "先读《增值税法》与《实施条例》，再按业务查配套公告。34 篇都是法律、行政法规、财政部与税务总局公告等效力文件，本库全部可读。",
    },
    {
        "id": "interp", "ordinal": "二", "name": "官方解读", "nav": "官方解读", "goal": "按业务查",
        "intro": "税务总局及各地税务机关的解读、即问即答、图解与操作指引。遇到具体业务，先在标题里搜关键词；本库已收录的直接开全文，其余开原站。",
    },
    {
        "id": "note", "ordinal": "三", "name": "小颖言税学习笔记", "nav": "学习笔记", "goal": "复习查漏",
        "intro": "作者的对照表、思维导图、变化点梳理与实务笔记，适合二轮复习。均为原作者版权作品，本页只提供入口，不转载正文。",
    },
]

HEAD_RE = re.compile(
    r"<p[^>]*>\s*([一二三])、\s*(政策原文|官方解读|小颖言税学习笔记)\s*<span[^>]*>\s*(\d+)\s*篇\s*</span>\s*</p>",
    re.S,
)
ITEM_RE = re.compile(
    r"<p[^>]*>\s*<span[^>]*>\s*(\d+)\.\s*</span>\s*<a[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>(.*?)</p>",
    re.S,
)


def clean(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).replace("\xa0", " ").strip()


def _snapshot_from_page(page: str) -> str:
    m = re.search(r"截至(\d{4})年(\d{1,2})月(\d{1,2})日", page)
    if not m:
        return ""
    return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))


def parse_article(page: str) -> dict:
    """从原手册 HTML 中解析三级篇目。"""
    events = []
    for m in HEAD_RE.finditer(page):
        events.append((m.start(), "head", m.group(1), clean(m.group(2)), int(m.group(3))))
    for m in ITEM_RE.finditer(page):
        events.append((m.start(), "item", m.group(1), m.group(2), clean(m.group(3)), clean(m.group(4))))
    events.sort(key=lambda x: x[0])

    sections, entries, cur = [], [], None
    for ev in events:
        if ev[1] == "head":
            cur = ev[3]
            sections.append({"name": ev[3], "ordinal": ev[2], "declared": ev[4]})
        else:
            entries.append({
                "section": cur,
                "no": int(ev[2]),
                "title": ev[4],
                "url": html.unescape(ev[3]),
                "source_note": ev[5],
            })
    if not entries:
        raise SystemExit("原手册没有解析出任何篇目，请核对页面结构")
    for s in sections:
        got = sum(1 for e in entries if e["section"] == s["name"])
        if got != s["declared"]:
            raise SystemExit(f"分节计数不符：{s['name']} 声明 {s['declared']}，实得 {got}")
    return {
        "title": SOURCE_TITLE,
        "author": SOURCE_AUTHOR,
        "source_url": ARTICLE_URL,
        "source_page": SOURCE_PAGE,
        "snapshot": _snapshot_from_page(page) or SNAPSHOT,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sections": sections,
        "entries": entries,
    }


def refresh_source() -> None:
    req = urllib.request.Request(ARTICLE_URL, headers={"User-Agent": "Mozilla/5.0 (tax-policy-qa handbook builder)"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        page = resp.read().decode("utf-8", "replace")
    source = parse_article(page)
    SOURCE_JSON.write_text(json.dumps(source, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已刷新篇目快照：{len(source['entries'])} 篇 → {SOURCE_JSON.name}")


def norm_title(text: str) -> str:
    return re.sub(r"[\s《》〈〉（）()\u3000·，。、“”\"'\-—_:：;；!！?？|｜/&→+＋]", "", text or "")


def doc_numbers(title: str) -> list[str]:
    t = re.sub(r"[\s\u3000]", "", title or "")
    out: list[str] = []
    pats = [
        r"(?:财政部|国家税务总局|海关总署|税务总局|国家发展改革委|民政部|商务部|国家卫生健康委|中国证监会|工业和信息化部|国家市场监督管理总局|国务院){0,8}公告\d{4}年第\d+号",
        r"国家税务总局令第\d+号",
        r"财税〔\d{4}〕\d+号",
    ]
    for pat in pats:
        out.extend(re.findall(pat, t))
    return out


def strip_number_suffix(title: str) -> str:
    return re.sub(r"（[^（）]*?(?:公告|令|〔)[^（）]*?）\s*$", "", title or "").strip()


def load_rows(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return json.load(fh).get("d") or []


def build_indexes(policy: list[dict], lib: list[dict]):
    by_num, by_title = {}, {}
    for rec in policy:
        n = re.sub(r"\s", "", rec.get("n") or "")
        if n:
            by_num.setdefault(n, rec)
        by_title.setdefault(norm_title(rec.get("t") or ""), rec)
    lib_title = {}
    for rec in lib:
        lib_title.setdefault(norm_title(rec.get("t") or ""), rec)
    return by_num, by_title, lib_title


def stable_id(section_id: str, title: str, seq: int, seen: dict) -> str:
    base = norm_title(re.sub(r"[（(]\d{6,8}更新[）)]|[（(]\d{4}年\d{1,2}月\d{1,2}日更新[）)]", "", title))
    h = hashlib.sha1((section_id + "|" + base).encode("utf-8")).hexdigest()[:10]
    slug = section_id + "-" + h
    if slug in seen:
        seen[slug] += 1
        slug += "-" + str(seen[slug])
    else:
        seen[slug] = 1
    return slug


def build(source: dict) -> dict:
    policy = load_rows(DATA_GZ)
    lib = load_rows(LIB_GZ) if LIB_GZ.exists() else []
    by_num, by_title, lib_title = build_indexes(policy, lib)

    sec_meta = {s["name"]: s for s in SECTIONS}
    out_sections = [
        {"id": s["id"], "ordinal": s["ordinal"], "name": s["name"], "nav": s.get("nav") or s["name"],
         "goal": s["goal"], "intro": s["intro"], "entries": []}
        for s in SECTIONS
    ]
    sec_by_name = {s["name"]: s for s in out_sections}
    seen: dict[str, int] = {}
    stats = {s["id"]: {"total": 0, "matched": 0} for s in SECTIONS}
    methods = {"文号": 0, "政策标题": 0, "解读标题": 0}

    for item in source["entries"]:
        meta = sec_meta.get(item["section"])
        if not meta:
            raise SystemExit(f"未知分节：{item['section']}")
        target = sec_by_name[item["section"]]
        hit, method = None, ""
        for num in doc_numbers(item["title"]):
            if num in by_num:
                hit, method = by_num[num], "文号"
                break
        if hit is None:
            t = norm_title(strip_number_suffix(item["title"]))
            if t in by_title:
                hit, method = by_title[t], "政策标题"
            elif t in lib_title:
                hit, method = lib_title[t], "解读标题"
        kind = "yingtax"
        if "mp.weixin.qq.com" in item["url"]:
            kind = "wechat"
        entry = {
            "id": stable_id(meta["id"], item["title"], item["no"], seen),
            "no": item["no"],
            "title": item["title"],
            "src": item["url"],
            "kind": kind,
            "source_note": item.get("source_note") or "",
        }
        stats[meta["id"]]["total"] += 1
        if hit is not None:
            entry["type"] = "local"
            entry["match"] = method
            entry["hit"] = {
                "u": hit.get("u") or "",
                "t": hit.get("t") or "",
                "d": hit.get("d") or "",
                "k": "policy" if hit in policy else "lib",
            }
            stats[meta["id"]]["matched"] += 1
            methods[method] = methods.get(method, 0) + 1
        else:
            entry["type"] = kind
        target["entries"].append(entry)

    total = sum(v["total"] for v in stats.values())
    matched = sum(v["matched"] for v in stats.values())
    out = {
        "v": 1,
        "title": SOURCE_TITLE,
        "subtitle": "增值税法（2026-01-01 施行）专题学习导读",
        "source": {
            "author": source.get("author") or SOURCE_AUTHOR,
            "url": source.get("source_url") or ARTICLE_URL,
            "page": source.get("source_page") or SOURCE_PAGE,
            "snapshot": source.get("snapshot") or SNAPSHOT,
            "declared": "共 163 篇",
        },
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stats": {
            "total": total,
            "matched": matched,
            "wechat": sum(1 for s in out_sections for e in s["entries"] if e["kind"] == "wechat"),
            "by_section": stats,
            "by_match": methods,
        },
        "sections": out_sections,
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="先抓取原手册最新篇目再构建")
    ap.add_argument("--out", default=str(OUT_JSON))
    args = ap.parse_args()

    if args.refresh:
        refresh_source()
    if not SOURCE_JSON.exists():
        print(f"× 缺少篇目快照：{SOURCE_JSON}", file=sys.stderr)
        return 2
    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    data = build(source)
    out = Path(args.out)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    st = data["stats"]
    print(f"已生成 {out.name}：{st['total']} 篇，本库可读 {st['matched']} 篇（微信原文 {st['wechat']} 篇）")
    for sid, v in st["by_section"].items():
        print(f"  {sid}: {v['matched']}/{v['total']}")
    print(f"  命中方式：{st['by_match']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
