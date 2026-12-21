#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YaFeng 提示词库抓取器
- 数据源: https://yafeng.me/sitemap.xml -> /prompt/<id>.html  (服务端渲染页内嵌 window.__YAFENG_INITIAL_POST__)
- 断点续抓: data/prompts.jsonl 已存在的 id 自动跳过
- 导出: 导出/prompts_all.csv, prompts_all.json, by_category/*.txt (每行一条中文提示词, 便于导入本地词库)

用法:
    python yafeng_scraper.py --fetch            # 抓取(默认)
    python yafeng_scraper.py --export           # 仅重新导出
    python yafeng_scraper.py --fetch --workers 8
"""
import argparse
import csv
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

BASE = "https://yafeng.me"
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
EXPORT_DIR = os.path.join(ROOT, "导出")
JSONL = os.path.join(DATA_DIR, "prompts.jsonl")
ERRORS = os.path.join(DATA_DIR, "errors.log")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": BASE + "/",
}

_lock = threading.Lock()
_dec = json.JSONDecoder()


def make_session():
    s = requests.Session()
    s.headers.update(HEADERS)
    # 注意: 本机环境变量里可能带 HTTP_PROXY, requests 会优先用 env 覆盖 session.proxies。
    # 这里保持默认(走系统代理), 需要直连时设 YAFENG_NO_PROXY=1。
    if os.environ.get("YAFENG_NO_PROXY") == "1":
        s.trust_env = False
    return s


def log_error(msg):
    with _lock:
        with open(ERRORS, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def get_sitemap_ids(session):
    r = session.get(BASE + "/sitemap.xml", timeout=40)
    r.raise_for_status()
    ids = re.findall(r"<loc>https://yafeng\.me/prompt/([0-9a-fA-F]+)\.html</loc>", r.text)
    seen, out = set(), []
    for i in ids:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def parse_detail(html):
    """返回 dict 或 None"""
    idx = html.find("window.__YAFENG_INITIAL_POST__=")
    if idx != -1:
        try:
            obj, _ = _dec.raw_decode(html[idx + len("window.__YAFENG_INITIAL_POST__="):])
            if isinstance(obj, dict) and obj.get("id"):
                return obj
        except Exception as e:
            log_error(f"raw_decode failed: {e}")
    # 兜底: 从 meta / JSON-LD 提取
    m_title = re.search(r'<meta property="og:title" content="([^"]*)"', html)
    m_desc = re.search(r'<meta name="description" content="([^"]*)"', html)
    m_img = re.search(r'<meta property="og:image" content="([^"]*)"', html)
    if not (m_title or m_desc):
        return None
    return {
        "id": None,
        "title": (m_title.group(1) if m_title else "").replace(" - YaFeng 创意提示词库 | AI 视觉灵感与 Prompt 精选 - yafeng.me", ""),
        "category": "",
        "descriptionCN": m_desc.group(1) if m_desc else "",
        "promptEN": "",
        "imageUrl": m_img.group(1) if m_img else "",
        "_fallback": True,
    }


def fetch_one(session, pid, retries=3):
    url = f"{BASE}/prompt/{pid}.html"
    last = None
    for attempt in range(retries):
        try:
            r = session.get(url, timeout=25)
            if r.status_code == 200 and "__YAFENG_INITIAL_POST__" in r.text:
                obj = parse_detail(r.text)
                if obj:
                    obj["id"] = obj.get("id") or pid
                    obj["url"] = url
                    return obj
            last = f"HTTP {r.status_code} len={len(r.text)}"
        except Exception as e:
            last = repr(e)
        time.sleep(0.6 * (attempt + 1))
    log_error(f"{pid} failed: {last}")
    return None


def load_done_ids():
    done = set()
    if os.path.exists(JSONL):
        with open(JSONL, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    done.add(json.loads(line)["id"])
                except Exception:
                    pass
    return done


def cmd_fetch(workers, limit):
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(EXPORT_DIR, exist_ok=True)
    s = make_session()
    ids = get_sitemap_ids(s)
    print(f"[sitemap] {len(ids)} 个详情页")
    done = load_done_ids()
    todo = [i for i in ids if i not in done]
    if limit:
        todo = todo[:limit]
    print(f"[resume] 已完成 {len(done)}, 待抓 {len(todo)}")
    if not todo:
        return

    t0 = time.time()
    ok = fail = 0
    local = threading.local()

    def work(pid):
        nonlocal ok, fail
        if not hasattr(local, "s"):
            local.s = make_session()
        obj = fetch_one(local.s, pid)
        if obj:
            with _lock:
                with open(JSONL, "a", encoding="utf-8") as f:
                    f.write(json.dumps(obj, ensure_ascii=False) + "\n")
            ok += 1
        else:
            fail += 1
        n = ok + fail
        if n % 100 == 0:
            el = time.time() - t0
            rate = n / el if el else 0
            print(f"[进度] {n}/{len(todo)} ok={ok} fail={fail} {rate:.1f}页/秒 耗时{el:.0f}s", flush=True)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(work, pid) for pid in todo]
        for _ in as_completed(futs):
            pass
    print(f"[完成] ok={ok} fail={fail} 总耗时 {time.time()-t0:.0f}s")


def split_images(v):
    if not v:
        return []
    if isinstance(v, list):
        return v
    s = str(v).strip()
    if s.startswith("["):
        try:
            a = json.loads(s)
            if isinstance(a, list):
                return a
        except Exception:
            pass
    return [s]


def cmd_export():
    os.makedirs(EXPORT_DIR, exist_ok=True)
    rows = {}
    if os.path.exists(JSONL):
        with open(JSONL, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                    rows[o.get("id")] = o
                except Exception:
                    pass
    data = list(rows.values())
    # 按日期倒序
    data.sort(key=lambda x: (x.get("date") or "", x.get("id") or ""), reverse=True)
    print(f"[export] 读取 {len(data)} 条")

    flat = []
    for o in data:
        cn = (o.get("descriptionCN") or "").strip()
        en = (o.get("promptEN") or "").strip()
        flat.append({
            "id": o.get("id", ""),
            "title": (o.get("title") or "").strip(),
            "category": (o.get("category") or "未分类").strip(),
            "aspectRatio": o.get("aspectRatio") or "",
            "date": o.get("date") or "",
            "views": o.get("views") or 0,
            "promptCN": cn.replace("\r", " ").replace("\n", " "),
            "promptEN": en.replace("\r", " ").replace("\n", " "),
            "images": "|".join(split_images(o.get("imageUrl"))),
            "url": o.get("url") or (f"{BASE}/prompt/{o.get('id')}.html" if o.get("id") else ""),
        })

    with open(os.path.join(EXPORT_DIR, "prompts_all.json"), "w", encoding="utf-8") as f:
        json.dump(flat, f, ensure_ascii=False, indent=1)
    with open(os.path.join(EXPORT_DIR, "prompts_all.jsonl"), "w", encoding="utf-8") as f:
        for r in flat:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(EXPORT_DIR, "prompts_all.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(flat[0].keys()) if flat else
                           ["id", "title", "category", "aspectRatio", "date", "views", "promptCN", "promptEN", "images", "url"])
        w.writeheader()
        w.writerows(flat)

    # 按分类导出纯文本, 每行一条中文提示词(去重), 方便节点"本地导入/本地词库"
    by_cat = os.path.join(EXPORT_DIR, "by_category")
    os.makedirs(by_cat, exist_ok=True)
    cats = {}
    for r in flat:
        if r["promptCN"]:
            cats.setdefault(r["category"], [])
            cats[r["category"]].append(r["promptCN"])
    # 保留已存在文件的清理交给用户; 这里覆盖同名文件
    index = []
    for cat, arr in sorted(cats.items(), key=lambda kv: -len(kv[1])):
        uniq = list(dict.fromkeys(arr))
        safe = re.sub(r'[\\/:*?"<>|]', "_", cat)
        p = os.path.join(by_cat, f"{safe}.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(uniq))
        index.append((cat, len(uniq)))
    # 全量合并池(去重)
    all_cn = list(dict.fromkeys([r["promptCN"] for r in flat if r["promptCN"]]))
    with open(os.path.join(EXPORT_DIR, "all_prompts_cn.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(all_cn))
    all_en = list(dict.fromkeys([r["promptEN"] for r in flat if r["promptEN"]]))
    with open(os.path.join(EXPORT_DIR, "all_prompts_en.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(all_en))

    print(f"[export] 有中文提示词 {len(all_cn)} 条 / 英文 {len(all_en)} 条 / 分类 {len(index)} 个")
    for c, n in index:
        print(f"   - {c}: {n}")
    no_cn = sum(1 for r in flat if not r["promptCN"])
    print(f"[export] 无中文提示词(空) {no_cn} 条; 输出目录: {EXPORT_DIR}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--export", action="store_true")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    if not a.fetch and not a.export:
        a.fetch = True
        a.export = True
    if a.fetch:
        cmd_fetch(a.workers, a.limit)
    if a.export:
        cmd_export()


if __name__ == "__main__":
    main()
