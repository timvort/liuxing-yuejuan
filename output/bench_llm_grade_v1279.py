# -*- coding: utf-8 -*-
"""主观题（智能阅）批改耗时基准——复刻 app 真实路径。

链路（与 gui._llm_run_grade 一致）：
  recognize_card_pair(mode="llm", essay_crop_dir) 逐卡裁主观题图
  → 每卡 1 次合并请求 grade_subjective_multi（两道作文图同发）
  → 失败拆单题重试 grade_subjective
  → 3 线程并发（cfg.llm.workers，上限 4）

用法：
  A 阶段（本地，无需 key）：
    venv-TIM-WORK/Scripts/python.exe output/bench_llm_grade_v1279.py prep
  B 阶段（网络实测）：
    ... bench_llm_grade_v1279.py net --key 智谱key [--cards 6] [--workers 3]
  两阶段一起：--stage both

100 卡外推：net 阶段输出 avg/min/max 单请求耗时与 3 并发吞吐，
按 100 卡 ÷ workers × avg 估算总时长。
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app.omr as omr
from app.llm_client import LocalLLM

BATCH = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                     "英语", "20261029_102756")
TPL_PATH = os.path.join(ROOT, "templates", "英语答题卡.json")
CFG1025 = os.path.join(ROOT, "dist-data-backup-1025n", "config.json")
OUT = os.path.join(ROOT, "output", "bench_llm")
CROP_DIR = os.path.join(OUT, "crops")
DEFAULT_SUBS = ("主观2", "主观3")          # 每卡 2 道大题（作文）


def load_cfg():
    c = json.load(open(CFG1025, encoding="utf-8"))
    return c["llm"]


def _out_dir(tag):
    """按基准标签分目录（英语/物理互不覆盖）。"""
    d = os.path.join(OUT, tag)
    os.makedirs(d, exist_ok=True)
    return d


def prep_cards(n_cards, subs=DEFAULT_SUBS, tpl_path=TPL_PATH, batch=BATCH,
               tag="english"):
    """A 阶段：真实管线裁图 + 客户端预处理计时 + 负载测量。"""
    crop_dir = _out_dir(tag)
    tpl = json.load(open(tpl_path, encoding="utf-8"))
    pages = tpl.get("pages") or ["front"]
    single = len(pages) < 2
    cards = []
    t_crop_all = 0.0
    for i in range(1, n_cards + 1):
        fp = os.path.join(batch, "page_%03d.jpg" % (i if single else 2 * i - 1))
        bp = os.path.join(batch, "page_%03d.jpg" % (2 * i))
        if not os.path.exists(fp):
            continue
        t0 = time.perf_counter()
        res = omr.recognize_card_pair(
            omr.load_image(fp),
            None if single else (
                omr.load_image(bp) if os.path.exists(bp) else None), tpl,
            page_name="card_%03d" % i,
            mode="llm", essay_crop_dir=crop_dir)
        t_crop = time.perf_counter() - t0
        t_crop_all += t_crop
        meta = res.get("essay_meta") or {}
        crops = res.get("essay_crops") or {}
        items = []
        for sid in subs:
            if sid in crops and sid in meta:
                items.append({"sid": sid, "path": crops[sid],
                              "q_text": meta[sid].get("q_text") or sid,
                              "max": meta[sid].get("max") or 25,
                              "rubric": meta[sid].get("rubric") or ""})
        cards.append({"no": res.get("student_no"), "items": items,
                      "t_crop": t_crop})
        print("card%-2d %s 裁图 %.2fs（%s）" % (
            i, res.get("student_no"), t_crop,
            "、".join("%s=%.0fKB" % (it["sid"],
                                     os.path.getsize(it["path"]) / 1024)
                      for it in items)), flush=True)
    # 客户端预处理（auto_crop + shrink）+ 负载大小：每卡一次请求的实际上传体
    llm = LocalLLM(load_cfg())
    t_pp_all = 0.0
    payload_kb = []
    for c in cards:
        t0 = time.perf_counter()
        temps = [llm._preprocess_image(it["path"]) for it in c["items"]]
        t_pp = time.perf_counter() - t0
        t_pp_all += t_pp
        kb = sum(os.path.getsize(t) / 1024 for t in temps)
        payload_kb.append(kb)
        for t in temps:
            os.remove(t)
    n = len(cards)
    print("\n== A 阶段汇总（%d 卡）==" % n)
    print("逐卡裁图(含对位识别): avg=%.2fs 总=%.1fs" % (t_crop_all / n, t_crop_all))
    print("逐卡预处理(auto_crop+shrink): avg=%.2fs" % (t_pp_all / n))
    print("每卡请求负载(2图, 预处理后): avg=%.0fKB max=%.0fKB"
          % (sum(payload_kb) / n, max(payload_kb)))
    json.dump(cards, open(os.path.join(crop_dir, "cards.json"), "w",
                          encoding="utf-8"), ensure_ascii=False)
    print("卡片清单 →", os.path.join(crop_dir, "cards.json"))


def net_bench(n_cards, workers, key=None, timeout=None, singles=False,
              no_think=False, tag="english"):
    """B 阶段：N 线程并发批改，失败拆单重试（与 app 一致）。
    singles=True：每题一请求（关思考模式配套）；否则每卡 1 次合并请求。"""
    cards = json.load(open(os.path.join(_out_dir(tag), "cards.json"),
                           encoding="utf-8"))[:n_cards]
    cfg = load_cfg()
    if key:
        cfg["api_key"] = key
    if timeout:
        cfg["timeout"] = timeout
    if no_think:
        cfg["thinking"] = "disabled"
    cfg["enabled"] = True
    llm = LocalLLM(cfg)
    ok, msg = llm.check_connection()
    print("连接检测:", ok, msg[:100])
    if not ok:
        return
    stats = []

    def one(card):
        t0 = time.perf_counter()
        if singles:
            results = []
            for it in card["items"]:
                results.append(llm.grade_subjective(
                    it["path"], it["q_text"], it["max"], it["rubric"]))
        else:
            results = llm.grade_subjective_multi(card["items"])
        # 单题模式：失败的题自动补试（模拟 app「重试失败的批改」，限流
        # 高峰下第一轮常见 429，间隔 30s 补试才反映真实完成时间）
        if singles:
            for rnd in range(2):
                if all((gr or {}).get("score") is not None
                       or (gr or {}).get("error") is None
                       for gr in results):
                    break
                time.sleep(30)
                for i, it in enumerate(card["items"]):
                    gr = results[i] or {}
                    if gr.get("score") is not None:
                        continue
                    results[i] = llm.grade_subjective(
                        it["path"], it["q_text"], it["max"], it["rubric"])
        # 合并请求失败/缺分 → 拆单重试（与 _llm_run_grade 一致）
        retried = 0
        if not singles and len(card["items"]) > 1:
            for i, (it, gr) in enumerate(zip(card["items"], results)):
                if gr is not None and gr.get("score") is not None:
                    continue
                retried += 1
                results[i] = llm.grade_subjective(
                    it["path"], it["q_text"], it["max"], it["rubric"])
        secs = time.perf_counter() - t0
        toks = (llm.last_usage or {}).get("total_tokens")
        scores = {it["sid"]: (gr or {}).get("score")
                  for it, gr in zip(card["items"], results)}
        errs = {it["sid"]: str((gr or {}).get("error"))[:80]
                for it, gr in zip(card["items"], results)
                if (gr or {}).get("error")}
        stats.append({"no": card["no"], "secs": secs, "tokens": toks,
                      "retried": retried, "errs": errs, "scores": scores})
        print("card %s: %.1fs tokens=%s scores=%s%s%s" % (
            card["no"], secs, toks, scores,
            "  [拆单重试%d]" % retried if retried else "",
            ("  错误: %s" % errs) if errs else ""), flush=True)

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, cards))
    wall = time.perf_counter() - t0
    ss = sorted(s["secs"] for s in stats)
    n = len(stats)
    tok = sum(s["tokens"] or 0 for s in stats)
    print("\n== B 阶段汇总（%d 卡 × %d 大题/卡，%d 并发）=="
          % (n, len(DEFAULT_SUBS), workers))
    print("单卡请求: avg=%.1fs min=%.1fs max=%.1fs"
          % (sum(ss) / n, ss[0], ss[-1]))
    print("实测墙钟: %.1fs → 吞吐 %.2f 卡/分钟" % (wall, n / wall * 60))
    print("tokens: 共 %s，avg %s/卡" % (tok, tok // n if tok and n else "?"))
    est = 100 / workers * (sum(ss) / n)
    print(">>> 100 卡外推: 100 ÷ %d 并发 × %.1fs ≈ %.0f 分钟（%.0f 分 %02d 秒）"
          % (workers, sum(ss) / n, est / 60, est // 60, est % 60))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    args = sys.argv[1:]
    stage = args[0] if args else "prep"
    rest = args[1:]
    if stage in ("prep", "both"):
        rest2 = list(rest)
        tpl = rest2[rest2.index("--tpl") + 1] if "--tpl" in rest2 else TPL_PATH
        batch = rest2[rest2.index("--batch") + 1] if "--batch" in rest2 else BATCH
        subs = rest2[rest2.index("--subs") + 1].split(",") \
            if "--subs" in rest2 else list(DEFAULT_SUBS)
        n = int(rest2[rest2.index("--cards") + 1]) if "--cards" in rest2 else 21
        tag = rest2[rest2.index("--tag") + 1] if "--tag" in rest2 else "english"
        prep_cards(n, subs=subs, tpl_path=tpl, batch=batch, tag=tag)
    if stage in ("net", "both"):
        key = None
        if "--key" in rest:
            key = rest[rest.index("--key") + 1]
        n = int(rest[rest.index("--cards") + 1]) if "--cards" in rest else 6
        w = int(rest[rest.index("--workers") + 1]) if "--workers" in rest else 3
        to = int(rest[rest.index("--timeout") + 1]) if "--timeout" in rest else None
        tg = rest[rest.index("--tag") + 1] if "--tag" in rest else "english"
        net_bench(n, w, key, timeout=to, tag=tg,
                  singles="--singles" in rest, no_think="--no-think" in rest)
