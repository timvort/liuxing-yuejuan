# -*- coding: utf-8 -*-
"""v1.27.0 智能阅提速测试：同卡多题合并请求 + 并发批改线程池。

背景：用户实测 ~1 分钟才批一题（免费接口长输出生成慢），串行队列
46 人班要等半小时以上。提速两杠杆：
  1) 同一张卡的多道主观题合并为一次请求（省每请求固定开销）；
  2) 批改线程池 N 路并发（默认 3，设置页 1-4），429 由 llm_client 退避兜底。
合并请求失败或个别题没出分时自动拆单张重试（失败半径一题）。

用法：python output/test_llm_speed.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.llm_client import LocalLLM, LocalLLMError  # noqa: E402


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


ITEMS2 = [{"sid": "主观1", "path": "p1.jpg", "q_text": "计算题", "max": 12,
           "rubric": "公式3分+结果9分"},
          {"sid": "主观2", "path": "p2.jpg", "q_text": "证明题", "max": 13,
           "rubric": ""}]


def test_build_prompt_multi():
    print("-- 多题提示词 --")
    p = LocalLLM._build_grade_prompt_multi(ITEMS2)
    expect("共 2 道题" in p and "第 1 题：计算题（满分 12 分）" in p
           and "第 2 题：证明题（满分 13 分）" in p, "逐题题号/满分块齐全")
    expect("公式列错" in p and "严禁猜测给分" in p, "阅卷要求规则保留")
    expect('"i": 1' in p and '"i": 2' in p, "JSON 数组输出格式带题序号")


def test_parse_multi():
    print("-- 多题结果解析 --")
    # 1) 纯 JSON 数组
    text = ('【第1题 学生答案誊写】\nv=at\n'
            '【第1题 评分结果】\n总得分：8 / 12 分\n分步得分：\n1. 公式 得3\n'
            '【第1题 复核提示】\n字迹潦草\n'
            '【第2题 评分结果】\n总得分：13 / 13 分\n'
            '【JSON】[{"i": 1, "score": 8, "total": 12, "confidence": 0.9}, '
            '{"i": 2, "score": 13.5, "total": 13, "confidence": 0.8}]')
    rs = LocalLLM._parse_grade_multi(text, ITEMS2)
    expect(rs[0]["score"] == 8.0 and rs[0]["error"] is None, "第 1 题分数正确")
    expect("总得分：8 / 12 分" in rs[0]["comment"]
           and "复核提示" not in rs[0]["comment"],
           f"评语取自评分结果分区且不含复核提示：{rs[0]['comment'][:30]}…")
    expect(rs[1]["score"] == 13.0, "超满分夹回 13（13.5 → 13）")
    # 2) ```json 代码块包裹
    text2 = '前言\n```json\n[{"i":1,"score":2,"total":12},{"i":2,"score":3,"total":13}]\n```\n后记'
    rs2 = LocalLLM._parse_grade_multi(text2, ITEMS2)
    expect(rs2[0]["score"] == 2.0 and rs2[1]["score"] == 3.0, "代码块数组解析")
    # 3) 模型没按数组输出：只回了散对象（按 i 回填）
    text3 = '…【JSON】{"i": 2, "score": 5, "total": 13}…'
    rs3 = LocalLLM._parse_grade_multi(text3, ITEMS2)
    expect(rs3[0]["error"] and rs3[1]["score"] == 5.0, "缺题报错、按 i 回填")
    # 4) 数组缺 i 字段 → 按出现顺序
    text4 = '[{"score": 1, "total": 12}, {"score": 2, "total": 13}]'
    rs4 = LocalLLM._parse_grade_multi(text4, ITEMS2)
    expect(rs4[0]["score"] == 1.0 and rs4[1]["score"] == 2.0, "缺 i 按顺序回填")
    # 5) 全没解析到 → 两项都带 error（调用方拆单重试）
    rs5 = LocalLLM._parse_grade_multi("模型答非所问", ITEMS2)
    expect(all(r["error"] for r in rs5), "解析失败逐项报错")
    # 6) score 字符串"12分"容错
    text6 = '[{"i":1,"score":"8分","total":12},{"i":2,"score":"13","total":13}]'
    rs6 = LocalLLM._parse_grade_multi(text6, ITEMS2)
    expect(rs6[0]["score"] == 8.0 and rs6[1]["score"] == 13.0, "字符串分数容错")
    # 7) 誊写里的 [看不清] 不会把方括号配对搞坏
    text7 = ('【第1题 学生答案誊写】\n公式 [看不清] 后续\n'
             '【JSON】[{"i":1,"score":6,"total":12},{"i":2,"score":7,"total":13}]')
    rs7 = LocalLLM._parse_grade_multi(text7, ITEMS2)
    expect(rs7[0]["score"] == 6.0 and rs7[1]["score"] == 7.0,
           "字符串内方括号不干扰数组抓取")


def test_grade_multi_request(monkey_target="chat_with_images"):
    print("-- grade_subjective_multi 请求组装 --")
    llm = LocalLLM({"enabled": True, "base_url": "http://x/v1",
                    "model": "m", "api_key": "EMPTY"})
    captured = {}

    def fake_chat(prompt, paths, system=None, max_tokens=None):
        captured["prompt"] = prompt
        captured["paths"] = list(paths)
        captured["system"] = system
        captured["max_tokens"] = max_tokens
        return ('【JSON】[{"i":1,"score":9,"total":12,"confidence":0.9},'
                '{"i":2,"score":10,"total":13,"confidence":0.8}]')

    setattr(llm, monkey_target, fake_chat)
    rs = llm.grade_subjective_multi(ITEMS2)
    expect(captured["paths"] == ["p1.jpg", "p2.jpg"], "两张图按序发送")
    expect(captured["system"] is not None
           and "多道主观题" in captured["system"], "多题系统提示生效")
    expect(captured["max_tokens"] == 8192, "长输出预算 8192")
    expect(rs[0]["score"] == 9.0 and rs[1]["score"] == 10.0, "结果与题对齐")
    # 整组请求失败：每项带同一 error（供调用方拆单重试）
    def boom(*a, **k):
        raise LocalLLMError("主接口与备用接口均失败")
    setattr(llm, monkey_target, boom)
    rs2 = llm.grade_subjective_multi(ITEMS2)
    expect(len(rs2) == 2 and all("均失败" in (r["error"] or "") for r in rs2),
           "请求异常逐项返回 error")


def test_gui_flow():
    print("-- GUI 分组入队 + 降级重试 + 并发烟雾 --")
    tmp = tempfile.mkdtemp(prefix="v1270_gui_")
    import app.config as cfgmod
    old_root = cfgmod.PROJECT_ROOT
    cfgmod.PROJECT_ROOT = tmp
    with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"llm": {"enabled": True, "base_url": "http://x/v1",
                           "model": "m", "api_key": "EMPTY", "workers": 3}},
                  f, ensure_ascii=True)
    import tkinter as tk
    import queue as _q
    from app import gui as guimod
    mb_backup = {}
    for fn in ("askyesno", "askyesnocancel", "showinfo", "showwarning",
               "showerror"):
        mb_backup[fn] = getattr(guimod.messagebox, fn)
        setattr(guimod.messagebox, fn, lambda *a, **k: True)
    root = tk.Tk()
    root.withdraw()
    app = None
    try:
        app = guimod.MainApp(root)
        expect(app._llm_workers == 3, "并发数默认 3（配置 workers）")

        # ---- 先让后台批改线程就位（v1.30.12 复盘：修「峰值并发 0」的真根因）----
        # 根因：gui._start_background_threads 是 `root.after(600, ...)` 延迟启动的
        #       （v1.27.2 为了 Win11 任务栏图标才延后启线程），线程真正起来前
        #       队列没人消费。测试为做「入队结构检查」把 app._llm_queue 换成
        #       新队列——若后台线程恰好在换队列的空档里启动，它会读到**新属性**
        #       并永久阻塞在上面（_llm_queue_loop 每轮重读 self._llm_queue），
        #       后面换回原队列再入 4 条就无人消费 → 峰值并发 0、耗满 60s。
        # 现象：单独跑必过、全量套件里连续失败——套件负载下这段代码执行
        #       时刻越过 600ms 的概率高得多。
        # 修法：换队列**之前**先推进事件循环把线程拉起来，并确认「已有线程
        #       阻塞在原队列的 get() 上」。用 Condition 的等待者数判断，
        #       不消费队列、不构造 LocalLLM、不发任何网络请求。
        ready = False
        t_wait = time.time() + 15
        while time.time() < t_wait:
            root.update()
            # queue 内部属性名跨版本有别（3.12 起 not_empty / 更早 _not_empty）
            cond = (getattr(app._llm_queue, "not_empty", None)
                    or getattr(app._llm_queue, "_not_empty", None))
            try:
                waiters = len(cond._waiters)
            except AttributeError:
                waiters = 0
            if waiters > 0:
                ready = True
                break
            time.sleep(0.02)
        expect(ready, "后台批改线程已在原队列上待命（已阻塞在 get()）")

        # 真实工作线程阻塞在旧队列的 get() 上；换一个无人消费的新队列，
        # 分组结果就能静态检查（烟雾测试再切回去让真线程消费）
        old_q = app._llm_queue
        app._llm_queue = _q.Queue()
        app.template = {"grids": {"choices": []},
                        "sub_score_grids": {"主观1": {}, "主观2": {}},
                        "score_scheme": {}}
        app.subject_name = "未分科"
        # 一张卡两道主观题裁图 → 一条队列项
        res = {"student_no": "000641901", "flags": [],
               "sub_scores": {"主观1": None, "主观2": None},
               "essay_crops": {"主观1": "p1.jpg", "主观2": "p2.jpg"},
               "essay_meta": {"主观1": {"q_text": "计算题", "max": 12,
                                       "rubric": ""},
                              "主观2": {"q_text": "证明题", "max": 13,
                                       "rubric": ""}}}
        n = app._enqueue_llm_grading([res], [])
        expect(n == 2, "入队按题计数（total 口径不变）")
        kinds = []
        while True:
            try:
                it = app._llm_queue.get_nowait()
            except Exception:
                break
            kinds.append(it.get("kind"))
            if it.get("kind") == "grade":
                expect(len(it["items"]) == 2
                       and [x["sid"] for x in it["items"]] == ["主观1", "主观2"],
                       "同卡两题合并为一条队列项")
        expect(kinds.count("grade") == 1, f" grade 请求只发 1 次（ kinds={kinds}）")

        # ---- 降级重试：合并请求第 1 题没出分 → 拆单张重试该题 ----
        # 裁图必须是真实存在的文件（丢失会被直接判「文件丢失」不重试）
        crop1 = os.path.join(tmp, "p1.jpg")
        crop2 = os.path.join(tmp, "p2.jpg")
        for p in (crop1, crop2):
            with open(p, "wb") as f:
                f.write(b"\xff\xd8\xe0fake")

        class FakeLLMPartial:
            last_usage = {"total_tokens": 100}
            last_target = "mock"

            def __init__(self, cfg=None):
                pass

            def grade_subjective_multi(self, items):
                return [{"score": 9.0, "comment": "ok", "error": None},
                        {"score": None, "comment": "",
                         "error": "多题结果缺第 2 题"}]

            def grade_subjective(self, image, question, max_score, rubric):
                return {"score": 11.0, "comment": "单张补批", "error": None}

        old_llm = guimod.LocalLLM
        guimod.LocalLLM = FakeLLMPartial
        item = {"kind": "grade", "batch": 99, "subject": "未分科",
                "results_list": [res], "res": res,
                "items": [{"sid": "主观1", "path": crop1, "q_text": "计算题",
                           "max": 12, "rubric": ""},
                          {"sid": "主观2", "path": crop2, "q_text": "证明题",
                           "max": 13, "rubric": ""}]}
        app._llm_run_grade(item)
        root.update()          # flush root.after(_llm_grade_done)
        guimod.LocalLLM = old_llm
        expect(res["sub_scores"]["主观1"] == 9.0
               and res["sub_scores"]["主观2"] == 11.0,
               "合并成功题保留、失败题拆单重试补分")
        expect(res["sub_scores"].get("主观2") == 11.0, "拆单结果写入")

        # ---- 并发烟雾：4 条队列项、每条耗时 0.3s，3 路并发应显著快于串行 ----
        lock = threading.Lock()
        stat = {"cur": 0, "max": 0}

        class FakeLLMSlow:
            last_usage = {"total_tokens": 10}
            last_target = "mock"

            def __init__(self, cfg=None):
                pass

            def grade_subjective_multi(self, items):
                with lock:
                    stat["cur"] += 1
                    stat["max"] = max(stat["max"], stat["cur"])
                time.sleep(0.3)
                with lock:
                    stat["cur"] -= 1
                return [{"score": float(it["max"]), "comment": "", "error": None}
                        for it in items]

            def grade_subjective(self, image, question, max_score, rubric):
                with lock:
                    stat["cur"] += 1
                    stat["max"] = max(stat["max"], stat["cur"])
                time.sleep(0.3)
                with lock:
                    stat["cur"] -= 1
                return {"score": float(max_score), "comment": "", "error": None}

        guimod.LocalLLM = FakeLLMSlow
        # 切回真实工作线程消费的旧队列（3 路并发）。
        # root.after 从工作线程只在 mainloop() 下可用；本测试用 update()
        # 轮询，换成线程安全的收集器，循环里手动执行回调（等价时序）。
        app._llm_queue = old_q
        pending_after = []
        app.root.after = lambda ms, fn=None, *a: (
            pending_after.append((fn, a)), 0)[1]
        crops = []
        for i in range(4):
            cp = os.path.join(tmp, f"smoke_{i}.jpg")
            with open(cp, "wb") as f:
                f.write(b"\xff\xd8\xe0fake")
            crops.append(cp)
        res2 = {"student_no": "X", "flags": [],
                "sub_scores": {"主观1": None},
                "essay_crops": {"主观1": crops[0]},
                "essay_meta": {"主观1": {"q_text": "q", "max": 5, "rubric": ""}}}
        n2 = app._enqueue_llm_grading(
            [dict(res2, student_no=str(i),
                  essay_crops={"主观1": crops[i]}) for i in range(4)], [])
        expect(n2 == 4, "4 条入队")
        t0 = time.time()
        # deadline 15s → 60s：这条是并发**烟雾**测试，判据是
        # 「峰值并发 ≥ 2」。60s 是余量，不是修复手段——真正的修复是上面
        # 的哨兵（把后台线程的等待队列固定下来），deadline 只是兜底。
        deadline = time.time() + 60
        while time.time() < deadline:
            root.update()
            while pending_after:
                fn, a = pending_after.pop(0)
                if fn:
                    fn(*a)
            cands = [bb for bb in app._llm_batches.values()
                     if bb["total"] == n2]
            if cands and cands[-1]["done"] >= n2:
                break
            time.sleep(0.02)
        elapsed = time.time() - t0
        guimod.LocalLLM = old_llm
        expect(stat["max"] >= 2,
               f"确实并发执行（峰值并发 {stat['max']}，耗时 {elapsed:.2f}s）")
        expect(stat["cur"] == 0 and elapsed < 60,
               f"4 条全部批改完成（耗时 {elapsed:.2f}s，"
               f"串行约 1.2s；并发提速以峰值并发为准，套件负载下计时会抖动）")
        # ---- 设置页并发数落盘 + 夹位 ----
        app.llm_workers.delete(0, "end")
        app.llm_workers.insert(0, "9")
        app.save_llm_cfg()
        expect(app.cfg["llm"]["workers"] == 4, "并发数夹位 1-4（9→4）")
        print("✅ v1.27.0 提速全部通过")
    finally:
        try:
            app._on_close()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        for fn, fbak in mb_backup.items():
            setattr(guimod.messagebox, fn, fbak)
        cfgmod.PROJECT_ROOT = old_root
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_build_prompt_multi()
    test_parse_multi()
    test_grade_multi_request()
    test_gui_flow()
