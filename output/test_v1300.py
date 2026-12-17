# -*- coding: utf-8 -*-
"""v1.30.0 回归：Word 试卷直读映射 + 按班级批量打印画像 + 两处 bug 修。

1. 版本断言（隐性约定：自检先认版本号）。
2. kp_name_list 学科过滤：物理→只出物理类知识点（v1.29.0 误按
   「理科/文科」类别 LIKE 永远落空，整库 2.6 万条全塞提示词）。
3. map_objective_kp_pages：打桩 LocalLLM.chat 捕获消息——内容里带
   image_url 页图 + 提示词含题号答案与清单；空图/无题号报错分支。
4. chat() 1210 自愈：thinking=disabled 撞上恒思考模型（400/1210）
   → 去掉 thinking 改 reasoning_effort=low 同接口重试成功。
5. docx_paper：文件不存在报人话错误；假 Word COM + 真 pypdfium2 出
   页图回路；超页数上限拦截。
6. build_portrait_pdf 四元组页眉（班级批量每页带姓名考号）+ 三元组
   旧调用不破。
7. _BatchPortraitDialog._worker：假学生/假 query_portrait → 跳过无
   数据学生、页元组带专属页眉、PDF 页数正确（不真打印）。
"""
import os
import sys
import types
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TMP = os.path.join(tempfile.mkdtemp(), "portrait.db")
TMP_DIR = os.path.dirname(TMP)          # TMP 是库文件路径，临时文件用它的目录
os.environ["PORTRAIT_DB"] = TMP

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from vutil import v_at_least  # noqa: E402
from app import __version__  # noqa: E402
expect(v_at_least(__version__, "1.30.11"),
           f"版本号 = 1.30.11（实际 {__version__}）")

# ---- 2) kp_name_list 学科过滤 ----
from app import portrait_db  # noqa: E402
n_dim, n_kp, _n_stu = portrait_db.init_db()
expect(n_kp > 0, f"init_db 首启自动导入知识点不崩（v1.29.0 缺 import sys "
                 f"实际一直 NameError，kp=0；现在 kp={n_kp}）")
conn = portrait_db.connect()
conn.execute("DELETE FROM knowledge_points")
kp_rows = [
    ("gzwl01", "动量定理", "高中物理"), ("gzwl02", "动量守恒定律", "高中物理"),
    ("czwl01", "速度", "初中物理"), ("gzyy01", "定语从句", "高中英语"),
    ("gzsx01", "导数", "高中数学"),
]
conn.executemany(
    "INSERT INTO knowledge_points(code, name, subject) VALUES (?,?,?)",
    kp_rows)
conn.commit()
conn.close()
lst = portrait_db.kp_name_list("物理")
expect(set(lst) == {"动量定理", "动量守恒定律", "速度"},
       f"物理只带物理类知识点（实际 {len(lst)} 条）")
expect(portrait_db.kp_name_list("高中物理") == ["动量守恒定律", "动量定理"],
       "全名精确匹配优先")
expect(portrait_db.kp_name_list("英语") == ["定语从句"], "英语过滤")
expect(len(portrait_db.kp_name_list("未分科")) == 5, "未分科回退全部")

# ---- 3) map_objective_kp_pages ----
from app.llm_client import LocalLLM  # noqa: E402
llm = LocalLLM({"enabled": True, "base_url": "http://x", "model": "m"})

captured = {}


def fake_chat(messages, temperature=None, max_tokens=None):
    captured["messages"] = messages
    captured["max_tokens"] = max_tokens
    return ('{"questions":[{"no":1,"options":[{"letter":"A","kp":"动量定理"},'
            '{"letter":"B","kp":"速度"}]}]}')


llm.chat = fake_chat
img1 = os.path.join(TMP_DIR, "page1.png")
img2 = os.path.join(TMP_DIR, "page2.png")
for p in (img1, img2):
    open(p, "wb").write(b"\x89PNG fake")
ok, payload = llm.map_objective_kp_pages(
    [img1, img2], [(1, "A")], "物理", ["动量定理", "速度"])
expect(ok and payload["questions"][0]["options"][0]["kp"] == "动量定理",
       "图片版映射解析")
content = captured["messages"][0]["content"]
imgs = [p for p in content if p.get("type") == "image_url"]
expect(len(imgs) == 2, f"消息带 2 张页图（实际 {len(imgs)}）")
expect("data:image/png;base64," in imgs[0]["image_url"]["url"],
       "页图走 base64 data URL")
expect("第1题（正确答案：A）" in content[0]["text"], "提示词含题号答案")
expect("整页图片" in content[0]["text"] and "动量定理" in content[0]["text"],
       "提示词含图片说明与知识点清单")
expect(captured["max_tokens"] == 8192, "图片版 max_tokens=8192（思考余量）")
ok, err = llm.map_objective_kp_pages([], [(1, "A")], "物理", [])
expect(not ok and "页图" in err, "空页图报错")
ok, err = llm.map_objective_kp_pages([img1], [], "物理", [])
expect(not ok and "题号" in err, "无题号报错")
ok, payload2 = llm.map_objective_kp(
    "第1题……", [(1, "A")], "物理", ["动量定理"])
expect(ok and payload2["questions"][0]["options"][0]["kp"] == "动量定理",
       "文字版映射不破（共用解析）")


def fake_chat2(messages, temperature=None, max_tokens=None):
    return ('{"questions":[{"no":1,"options":[{"letter":"A","kp":'
            '"动量定理与动能定理的综合（最接近：动量定理的内容）"},'
            '{"letter":"B","kp":"动量守恒定律"}]}]}')


llm.chat = fake_chat2
ok, payload3 = llm.map_objective_kp_pages(
    [img1], [(1, "A")], "物理", ["动量定理的内容", "动量守恒定律"])
opts = {o["letter"]: o["kp"] for o in payload3["questions"][0]["options"]}
expect(opts["A"] == "动量定理的内容",
       f"「（最接近：xxx）」尾巴剥掉取清单名（实际 {opts['A']}）")
expect(opts["B"] == "动量守恒定律", "本来照抄的不动")

# ---- 4) chat() 1210 自愈 ----
import requests as _rq  # noqa: E402
from app import llm_client  # noqa: E402


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body

    @property
    def text(self):
        return str(self._body)


bodies = []


def fake_post(url, headers=None, json=None, timeout=None):
    bodies.append(dict(json))     # 拷贝！body_t 被自愈逻辑原地改（别名）
    if len(bodies) == 1:
        return _Resp(400, {"error": {"code": "1210",
                                     "message": "该模型始终思考"}})
    return _Resp(200, {"choices": [{"message": {"content": "OK"}}],
                       "usage": {}})


llm_client.requests.post = fake_post
llm2 = LocalLLM({"enabled": True, "base_url": "http://x", "model": "glm-5.3",
                 "api_key": "k", "thinking": "disabled"})
try:
    out = llm2.chat([{"role": "user", "content": "hi"}])
    expect(out == "OK", "1210 后自愈重试成功")
    expect(bodies[0].get("thinking") == {"type": "disabled"}
           and "thinking" not in bodies[1],
           "重试请求去掉了 thinking")
    expect(bodies[1].get("reasoning_effort") == "low",
           "重试请求带 reasoning_effort=low")
finally:
    llm_client.requests.post = _rq.post

# ---- 5) docx_paper ----
from app import docx_paper  # noqa: E402
try:
    docx_paper.docx_to_pdf(os.path.join(TMP_DIR, "no_such.docx"),
                           os.path.join(TMP_DIR, "no_such.pdf"))
    expect(False, "缺文件应报错")
except docx_paper.DocxPaperError as e:
    expect("不存在" in str(e), f"缺文件报人话错误（{e}）")

# 假 Word COM + 真 PDF（reportlab 现造 2 页）→ 真 pypdfium2 出页图
from reportlab.pdfgen import canvas as _rc  # noqa: E402
fixture_pdf = os.path.join(TMP_DIR, "fixture.pdf")
_c = _rc.Canvas(fixture_pdf)
_c.drawString(100, 700, "p1")
_c.showPage()
_c.drawString(100, 700, "p2")
_c.save()


class _FakeDoc:
    def ExportAsFixedFormat(self, out, fmt):
        with open(fixture_pdf, "rb") as f:
            with open(out, "wb") as g:
                g.write(f.read())

    def Close(self, _save):
        pass


class _FakeDocs:
    def Open(self, path, ReadOnly=True, AddToRecentFiles=False):
        return _FakeDoc()


class _FakeWord:
    Visible = None
    DisplayAlerts = None

    def __init__(self):
        self.Documents = _FakeDocs()

    def Quit(self):
        pass


saved_modules = {k: sys.modules.get(k) for k in
                 ("pythoncom", "win32com", "win32com.client")}
fake_pycom = types.ModuleType("pythoncom")
fake_pycom.CoInitialize = lambda: None
fake_pycom.CoUninitialize = lambda: None
fake_wcom = types.ModuleType("win32com")
fake_wclient = types.ModuleType("win32com.client")
fake_wclient.DispatchEx = lambda name: _FakeWord()
fake_wcom.client = fake_wclient
sys.modules.update({"pythoncom": fake_pycom, "win32com": fake_wcom,
                    "win32com.client": fake_wclient})
try:
    docx = os.path.join(TMP_DIR, "卷子.docx")
    open(docx, "wb").write(b"fake docx")
    out_dir = os.path.join(TMP_DIR, "pages")
    paths = docx_paper.paper_page_images(docx, out_dir)
    expect(len(paths) == 2 and all(os.path.exists(p) for p in paths),
           f"出 2 张整页图（实际 {len(paths)}）")
    try:
        docx_paper.paper_page_images(docx, out_dir, max_pages=1)
        expect(False, "超页数应拦截")
    except docx_paper.DocxPaperError as e:
        expect("超过" in str(e), f"超页数拦截（{e}）")
finally:
    for k, v in saved_modules.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v

# ---- 6) build_portrait_pdf 四元组页眉 ----
from app.gui import build_portrait_pdf  # noqa: E402
data = {"dims": ["规范", "思路", "表达"], "recent": {"规范": 4.0},
        "history": {}, "n_students": 1, "n_records": 3}
out_pdf = os.path.join(TMP_DIR, "hdr.pdf")
build_portrait_pdf(out_pdf, ["全局页眉", "全局副标题"], [
    ("dims", "整体画像", data, ["学情画像 · 642001 张三", "班级：20班"]),
    ("dims", "学科画像", data),
])
import pypdfium2 as pdfium  # noqa: E402
pdf = pdfium.PdfDocument(out_pdf)
expect(len(pdf) == 2, f"PDF 2 页（实际 {len(pdf)}）")
txt0 = pdf[0].get_textpage().get_text_bounded()
txt1 = pdf[1].get_textpage().get_text_bounded()
expect("张三" in txt0 and "20班" in txt0, "第 1 页带学生专属页眉")
expect("全局页眉" in txt1 and "张三" not in txt1, "第 2 页沿用全局页眉")

# ---- 7) _BatchPortraitDialog._worker（不真打印）----
import tkinter as tk  # noqa: E402
from app import portrait_dialogs as pdlg  # noqa: E402

root = tk.Tk()
root.withdraw()
try:
    class _FakeSubj:
        @staticmethod
        def cget(key):
            return ("全部", "物理")

    fake_app = types.SimpleNamespace(
        cfg={"paths": {"output_dir": TMP_DIR}})
    fake_pwin = types.SimpleNamespace(app=fake_app,
                                      recent_var=tk.StringVar(
                                          value="近一个月"),
                                      subject_cb=_FakeSubj)
    dlg = pdlg._BatchPortraitDialog(root, fake_pwin)
    dlg.after = lambda ms, fn: fn()           # 不进 mainloop，直接执行回调
    portrait_dialogs_msgbox = pdlg.messagebox
    pdlg.messagebox = types.SimpleNamespace(
        showinfo=lambda *a, **k: None, showwarning=lambda *a, **k: None,
        askyesno=lambda *a, **k: False)
    # 假名单 + 假 query_portrait：两人有数据、一人没数据
    dlg.tree.insert("", "end", iid="a", values=("☑", "642001", "张三"),
                    tags=("on",))
    dlg.tree.insert("", "end", iid="b", values=("☑", "642002", "李四"),
                    tags=("on",))
    dlg.tree.insert("", "end", iid="c", values=("☑", "642003", "王五"),
                    tags=("on",))

    def fake_qp(scope, target, subject, recent, recent_n, content,
                knowledge_code="", db_file=None):
        if target == "642003":
            return {"dims": ["规范"], "recent": {}, "history": {},
                    "n_students": 0, "n_records": 0}
        return {"dims": ["规范", "思路"], "recent": {"规范": 4.0},
                "history": {"规范": 3.0}, "n_students": 1, "n_records": 5}

    orig_qp, orig_ls, orig_lc = (portrait_db.query_portrait,
                                 portrait_db.list_students,
                                 portrait_db.list_classes)
    portrait_db.query_portrait = fake_qp
    portrait_db.list_students = lambda db_file=None: []
    portrait_db.list_classes = lambda db_file=None: ["20班"]
    built = {}

    def fake_build(out_path, header_lines, pages):
        built["pages"] = pages
        _c2 = _rc.Canvas(out_path)
        for _ in pages:
            _c2.showPage()
        _c2.save()
        return out_path

    import app.gui as agui
    orig_build = agui.build_portrait_pdf
    agui.build_portrait_pdf = fake_build
    try:
        dlg.cls_var.set("20班")
        dlg._worker([("642001", "张三"), ("642002", "李四"),
                     ("642003", "王五")], "20班", "物理", True, True,
                    "month", 1, print_it=False)
        pages = built.get("pages") or []
        # 张三/李四各 2 页（综合+学科），王五无数据跳过
        expect(len(pages) == 4, f"批量页数=4（实际 {len(pages)}）")
        expect(all(len(p) == 4 and "64200" in p[3][0] for p in pages),
               "每页带学生专属页眉四元组")
        expect("王五" in dlg.status.cget("text"),
               "无数据学生在状态栏点名")
        sel = dlg._selected()
        expect(sel == [("642001", "张三"), ("642002", "李四"),
                       ("642003", "王五")], "树勾选读取")
        # 点行切换勾选（树未渲染 bbox 取不到，桩 identify_row 定位）
        orig_idrow = dlg.tree.identify_row
        dlg.tree.identify_row = lambda y: "a"
        ret = dlg._toggle_row(types.SimpleNamespace(y=1))
        expect(ret == "break", "点行返回 break（不进选中态）")
        expect([s[0] for s in dlg._selected()][:2] == ["642002", "642003"],
               "点行切换勾选生效（张三由勾转不勾）")
        dlg._toggle_row(types.SimpleNamespace(y=1))
        dlg.tree.identify_row = orig_idrow
    finally:
        agui.build_portrait_pdf = orig_build
        portrait_db.query_portrait = orig_qp
        portrait_db.list_students = orig_ls
        portrait_db.list_classes = orig_lc
        pdlg.messagebox = portrait_dialogs_msgbox
    dlg.destroy()
finally:
    root.destroy()

print()

# ---- 8) _ObjKpDialog：空输入/无 LLM 警告分支 + 关窗清理 ----
root2 = tk.Tk()
root2.withdraw()
try:
    warns = []

    def _warn(title, msg, **k):
        warns.append(msg)

    pdlg.messagebox = types.SimpleNamespace(
        showwarning=_warn, showinfo=lambda *a, **k: None)
    fake_app2 = types.SimpleNamespace(
        subject_name="物理", answer_key={1: "A"}, cfg={"llm": {}},
        _exam_tag=lambda: "tag1")
    dlg2 = pdlg._ObjKpDialog(root2, fake_app2)
    dlg2._ai_analyze()                 # 没贴文字也没读文档 → 警告
    expect(any("先粘贴" in m or "读取 Word" in m for m in warns),
           "空输入走警告分支")
    warns.clear()
    dlg2.txt.insert("1.0", "第1题：……")
    dlg2._ai_analyze()                 # 有文字但 LLM 没配 → 警告
    expect(any("没配置" in m for m in warns), "无 LLM 配置走警告分支")
    cleanup_dir = os.path.join(TMP_DIR, "kp_paper_cleanup")
    os.makedirs(cleanup_dir, exist_ok=True)
    dlg2._doc_dir = cleanup_dir
    dlg2.destroy()
    expect(not os.path.exists(cleanup_dir), "关窗清理页图临时目录")
finally:
    pdlg.messagebox = portrait_dialogs_msgbox
    root2.destroy()

print("FAILED:", len(FAILS)) if FAILS else print("ALL PASS")
sys.exit(1 if FAILS else 0)
