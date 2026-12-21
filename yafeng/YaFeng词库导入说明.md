# YaFeng 提示词导入说明（2026-12-21）

## 做了什么

把 yafeng.me 抓下来的 5,000 条提示词，按「只要女性」过滤后写进 `prompts.db`，
并把节点的「分类」下拉按站点分类扩容（同义合并）。

## 数据与结果

- 数据源：`L:\工作流\小工具\YaFeng提示词抓取\data\prompts.jsonl`
- 判定规则：沿用 `import_pm.py` 的 `MALE / MAN_FALSE / FEMALE_ZH / FEMALE_EN`
  - 先剥噪声再判男性：`--no`/`Negative prompt`/`负面提示词` 之后整段、`[男性 / 女性 / ...]` 模板槽位、`男性化`/`masculine`、摄影师名 `Guy Bourdin`、男性雕塑/雕像
  - 命中男性主体 → 丢弃；**没有明确女性信号（中文 女性/少女/裙/旗袍…，英文 1girl/woman/she/lingerie…）也丢弃**（建筑/风景/静物/纯排版在这一步掉）
  - 中英文都为空、正文 < 30 字、与现有库文本重复 → 丢弃
- 结果：5,000 → 可导入 4,081（丢弃 919：无女性信号 776、男性主体 126、过短 15、重复 2）
- 库总量：24,188 → **28,269**（id 前缀 `yf-`，可 `--undo` 整批撤）

## 分类合并（站点分类 → 节点分类）

| 站点分类 | 节点分类 | 落库 category | 条数 |
|---|---|---|---|
| 写真人像 + 摄影街拍 | 真人摄影 | `Photography` | 3,233 |
| 二次元动漫 | 动漫插画 | `Illustration`（tags+anime） | 266 |
| 3D 潮玩微缩 | 3D渲染 | `3D`（tags+3d-render） | 46 |
| 国风古风 | 国风古风（新增） | `国风古风` | 230 |
| 海报排版 | 海报排版（新增） | `海报排版` | 117 |
| 建筑空间 | 建筑空间（新增） | `建筑空间` | 53 |
| 影视奇幻 | 影视奇幻（新增） | `影视奇幻` | 46 |
| 未分类 | 未分类（新增） | `未分类` | 36 |
| 电商商拍 | 电商商拍（新增） | `电商商拍` | 26 |
| 科幻赛博 | 科幻赛博（新增） | `科幻赛博` | 18 |
| 广告设计 | 广告设计（新增） | `广告设计` | 10 |

每个条目同时写入 `prompt_zh`（站点 `descriptionCN`）与 `prompt_en`（`promptEN`），中/英/全库三种语言模式都能抽。

## 代码改动

1. `fetcher.py`：新增 `EXTRA_CATS` 常量；`random_prompt()` 与 `counts()` 的分类分支各加一段
   `elif content_type in EXTRA_CATS: conds.append("category = '<名>'")`。
   真人摄影/动漫插画/3D渲染 仍走原条件，导入时已把 category 写成它们认识的值，所以不用改。
2. `lb_nodes.py`：`LBRandomBeautyPrompt._CATS` 扩成
   `关闭 / 真人摄影 / 动漫插画 / 3D渲染 / 国风古风 / 海报排版 / 广告设计 / 影视奇幻 / 建筑空间 / 电商商拍 / 科幻赛博 / 未分类 / 本地导入 / L3 / 在线API / 法典 / 法典·涩`。
   其余逻辑（`_cat_name` 剥数字、`cat_counts_bg` 后台计数）不用动。
3. `import_yafeng.py`（新增）：导入脚本。

## 脚本用法

```bash
cd L:\ComfyUI\ComfyUI\custom_nodes\localbanana-prompts
set PY=L:\ComfyUI\python_embeded\python.exe
%PY% import_yafeng.py                 # 干跑
%PY% import_yafeng.py --show-drop     # 干跑 + 被丢样例，复核过滤准不准
%PY% import_yafeng.py --apply         # 真写（先自动备份 prompts.db.bak-yafeng-<时间>）
%PY% import_yafeng.py --undo          # 撤销所有 yf- 条目
```

## 注意

- **改完必须重启 ComfyUI**，`fetcher.py` / `lb_nodes.py` 是进程内导入，热改不生效。
- 「分类」下拉带数字的选项会随库/`_is_banned` 口径变化，旧工作流里存的带数字值由 `_cat_name()` 兜底剥掉，不受影响。
- 本次备份：`prompts.db.bak-yafeng-20261221-163830`。
- 撤销：`--undo` 只删 `yf-%` 条目；整库回滚用备份文件覆盖 `prompts.db`。
