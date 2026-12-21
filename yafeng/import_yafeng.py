# -*- coding: utf-8 -*-
r"""把 YaFeng 提示词库（yafeng.me 抓取结果）导入 localbanana 词库。

数据源: L:\工作流\小工具\YaFeng提示词抓取\data\prompts.jsonl
目标库: 本目录 prompts.db (prompts 表)

规则（沿用 import_pm.py 的男性过滤口径）:
  · 丢弃主体为男性的条目（先剔 female/woman/spider-man 等假阳性再判）
  · 丢弃中英文都为空 / 过短(<30) / 与现有库文本重复
  · 分类按站点分类合并到节点分类:
      写真人像 + 摄影街拍 -> 真人摄影     (category=Photography)
      二次元动漫          -> 动漫插画     (category=Illustration, tags+=anime)
      3D 潮玩微缩         -> 3D渲染       (category=3D, tags+=3d-render)
      其余站点分类         -> 同名新分类   (category=中文名)
  · id = 'yf-' + md5(norm(zh or en))[:20]，重复导入幂等
  · 不改写「本地导入」分类，避免被节点清空本地词库按钮误删

用法:
  python import_yafeng.py                # 干跑
  python import_yafeng.py --show-drop    # 干跑 + 被丢弃样例
  python import_yafeng.py --apply        # 真写（自动备份 prompts.db.bak-yafeng-<时间>）
  python import_yafeng.py --undo         # 撤销所有 yf- 前缀条目
"""
import hashlib
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import import_pm as pm  # 复用男性/假阳性正则与 norm()

LB_DB = HERE / "prompts.db"
SRC = Path(r"L:\工作流\小工具\YaFeng提示词抓取\data\prompts.jsonl")
ID_PREFIX = "yf-"

# 站点分类 -> (节点分类显示名, 写入 category 列的值, 追加 tags)
CAT_MAP = {
    "写真人像": ("真人摄影", "Photography", ""),
    "摄影街拍": ("真人摄影", "Photography", ""),
    "二次元动漫": ("动漫插画", "Illustration", "anime"),
    "3D 潮玩微缩": ("3D渲染", "3D", "3d-render"),
    "国风古风": ("国风古风", "国风古风", ""),
    "海报排版": ("海报排版", "海报排版", ""),
    "广告设计": ("广告设计", "广告设计", ""),
    "影视奇幻": ("影视奇幻", "影视奇幻", ""),
    "建筑空间": ("建筑空间", "建筑空间", ""),
    "电商商拍": ("电商商拍", "电商商拍", ""),
    "科幻赛博": ("科幻赛博", "科幻赛博", ""),
    "未分类": ("未分类", "未分类", ""),
}
FALLBACK = ("未分类", "未分类", "")


def norm_key(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower().strip(" ,，、;；。.")


def make_id(text: str) -> str:
    return ID_PREFIX + hashlib.md5(norm_key(text).encode("utf-8")).hexdigest()[:20]


def clean_one_line(s: str) -> str:
    s = (s or "").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s{2,}", " ", s).strip()


def is_male(text: str) -> bool:
    t = strip_noise(text or "")
    t = pm.MAN_FALSE.sub(" ", t)
    t = _MALE_FALSE2.sub(" ", t)
    return bool(pm.MALE.search(t))


# 站点提示词里常见的「非主体男性」噪声，先剥掉再判，避免把女性条目误杀
#   --no / Negative prompt 之后整段是反向词，不是主体
#   [男性 / 女性 / 时尚模特] 模板槽位
#   男性化 / masculine 这类描述风格的词
#   Guy Bourdin（摄影师名，不是 guy）
_NOISE_CUT = re.compile(
    r"(?:--no\b|negative\s*prompt\s*[:：]?|负面提示词\s*[:：]?|反向提示词\s*[:：]?|负向提示词\s*[:：]?)", re.I)
_MALE_FALSE2 = re.compile(
    r"男性化|女性化|男性气质|男性特征|男子气概|男性荷尔蒙|"
    r"男性(?:雕塑|石膏|雕像|半身像)|"
    r"(?<![a-z])male\s+(?:sculpt\w*|statue|bust|marble|stone|figure)|"
    r"(?<![a-z])(?:masculine|masculinity|manly)(?![a-z])|"
    r"(?<![a-z])guy\s+bourdin(?![a-z])|"
    r"青少年|少年感",
    re.I)


def strip_noise(t: str) -> str:
    m = _NOISE_CUT.search(t)
    if m:
        t = t[:m.start()]
    # [男性 / 女性 / 时尚模特] 这类模板槽位整体去掉
    t = re.sub(r"\[[^\]]*(?:男性|\bmale\b)[^\]]*\]",
               lambda mm: "" if re.search(r"女性|\bfemale\b|\bwoman\b", mm.group(0), re.I) else mm.group(0),
               t, flags=re.I)
    return t


def load_src():
    rows = []
    if not SRC.exists():
        raise SystemExit(f"找不到抓取结果：{SRC}")
    with open(SRC, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(__import__("json").loads(line))
            except Exception:
                pass
    return rows


def collect():
    rows = load_src()

    con = sqlite3.connect(f"file:{LB_DB.as_posix()}?mode=ro", uri=True, timeout=30)
    existing = set()
    for zh, en in con.execute("SELECT prompt_zh, prompt_en FROM prompts"):
        for v in (zh, en):
            if v:
                existing.add(norm_key(v))
    con.close()

    keep, drop = [], []
    reasons = {}
    seen = set()
    seen_ids = set()
    for o in rows:
        pid = o.get("id") or ""
        title = clean_one_line(o.get("title"))
        zh = clean_one_line(o.get("descriptionCN"))
        en = clean_one_line(o.get("promptEN"))
        site_cat = (o.get("category") or "").strip()
        node_cat, db_cat, extra_tags = CAT_MAP.get(site_cat, FALLBACK)

        if not zh and not en:
            reasons["空文本"] = reasons.get("空文本", 0) + 1
            drop.append(("空文本", title))
            continue
        if len(zh or en) < 30:
            reasons["过短"] = reasons.get("过短", 0) + 1
            drop.append(("过短", zh or en))
            continue
        if is_male(" ".join([title, zh, en])):
            reasons["男性主体"] = reasons.get("男性主体", 0) + 1
            drop.append(("男性主体", title or zh[:40]))
            continue
        # 只要女性：必须有明确的女性主体信号（沿用 import_pm 的女性信号正则）
        # 建筑/风景/静物/纯排版这类没有人物的条目会在这里被挡掉
        probe = strip_noise(" ".join([title, zh, en]))
        if not (pm.FEMALE_ZH.search(probe) or pm.FEMALE_EN.search(probe)):
            reasons["无女性信号"] = reasons.get("无女性信号", 0) + 1
            drop.append(("无女性信号", title or zh[:40]))
            continue

        key = norm_key(zh) if zh else norm_key(en)
        if key in existing:
            reasons["库内重复"] = reasons.get("库内重复", 0) + 1
            drop.append(("库内重复", title or zh[:40]))
            continue
        if key in seen:
            reasons["本次重复"] = reasons.get("本次重复", 0) + 1
            drop.append(("本次重复", title or zh[:40]))
            continue
        seen.add(key)

        nid = make_id(zh or en)
        if nid in seen_ids:
            nid = ID_PREFIX + hashlib.md5((nid + en).encode("utf-8")).hexdigest()[:20]
        seen_ids.add(nid)

        imgs = o.get("imageUrl") or ""
        if isinstance(imgs, str) and imgs.strip().startswith("["):
            try:
                import json
                arr = json.loads(imgs)
                imgs = arr[0] if arr else ""
            except Exception:
                pass
        tags = ",".join(x for x in ["yafeng", extra_tags] if x)
        keep.append({
            "id": nid,
            "title": title or (zh[:24] if zh else en[:24]),
            "zh": zh, "en": en,
            "ar": (o.get("aspectRatio") or pm.guess_ar(zh or en) or "2:3"),
            "db_cat": db_cat, "node_cat": node_cat, "site_cat": site_cat or "未分类",
            "tags": tags, "thumb": imgs if isinstance(imgs, str) else "",
            "views": int(o.get("views") or 0),
            "created": o.get("created_at") or o.get("date") or "",
        })
    return rows, keep, drop, reasons


def main():
    args = sys.argv[1:]
    apply_ = "--apply" in args
    undo = "--undo" in args
    show_drop = "--show-drop" in args

    if undo:
        con = sqlite3.connect(LB_DB, timeout=30)
        n = con.execute("DELETE FROM prompts WHERE id LIKE ?", (ID_PREFIX + "%",)).rowcount
        con.commit()
        left = con.execute("SELECT COUNT(*) FROM prompts").fetchone()[0]
        con.close()
        print(f"已撤销 {n} 条 YaFeng 导入｜prompts 剩 {left} 条")
        return

    rows, keep, drop, reasons = collect()
    print(f"YaFeng 抓取 {len(rows)} 条｜可导入 {len(keep)} 条｜丢弃 {len(drop)} 条")
    for k, v in sorted(reasons.items(), key=lambda x: -x[1]):
        print(f"  {k:<10}{v}")

    # 站点分类 -> 节点分类 落位表
    site_stat, node_stat = {}, {}
    for k in keep:
        site_stat[k["site_cat"]] = site_stat.get(k["site_cat"], 0) + 1
        node_stat[k["node_cat"]] = node_stat.get(k["node_cat"], 0) + 1
    print("\n站点分类 -> 节点分类 落位：")
    for sc in sorted(site_stat, key=lambda x: -site_stat[x]):
        print(f"  {sc:<10} {site_stat[sc]:>5}  ->  {CAT_MAP.get(sc, FALLBACK)[0]}")
    print("\n合并后节点分类：")
    for nc, n in sorted(node_stat.items(), key=lambda x: -x[1]):
        print(f"  {nc:<10}{n}")

    for k in keep[:5]:
        print(f"  [{k['site_cat']}->{k['node_cat']}] {k['title']} | {k['zh'][:60]}")
    if show_drop:
        print("\n被丢弃样例（前 20）：")
        for why, t in drop[:20]:
            print(f"  [{why}] {(t or '')[:70]}")

    if not apply_:
        print("\n（干跑，未改库。确认后加 --apply）")
        return

    ts = time.strftime("%Y%m%d-%H%M%S")
    bak = LB_DB.with_name(f"prompts.db.bak-yafeng-{ts}")
    src = sqlite3.connect(LB_DB, timeout=30)
    dst = sqlite3.connect(bak)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    print(f"\n已备份: {bak.name}")

    con = sqlite3.connect(LB_DB, timeout=30)
    cur = con.cursor()
    n = 0
    for k in keep:
        try:
            cur.execute(
                """INSERT OR IGNORE INTO prompts
                   (id,title,title_en,prompt_en,prompt_zh,prompt_ja,aspect_ratio,
                    category,tags,thumb_url,full_url,model,view_count,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (k["id"], k["title"], k["title"], k["en"], k["zh"], "", k["ar"],
                 k["db_cat"], k["tags"], k["thumb"], k["thumb"], "yafeng", k["views"], k["created"]))
            n += cur.rowcount
        except Exception as e:
            print("  跳过：", e)
    con.commit()
    total = cur.execute("SELECT COUNT(*) FROM prompts").fetchone()[0]
    con.close()
    print(f"已写入 {n} 条｜localbanana 库内共 {total} 条")
    print("提示：重启 ComfyUI 后，「分类」下拉会出现新分类；旧的 真人摄影/动漫插画/3D渲染 已包含 YaFeng 条目。")


if __name__ == "__main__":
    main()
