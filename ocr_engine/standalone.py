# -*- coding: utf-8 -*-
"""独立英文 OCR 工具（不依赖流星阅卷主程序）。

用法：
    python ocr_engine/standalone.py 图片1.png [图片2.jpg ...]   # 命令行识别
    python ocr_engine/standalone.py --gui                      # 小窗口（选图→出文字）
    python ocr_engine/standalone.py --watch 目录               # 监视目录，新图自动识别存 .txt

识别结果同时打印到屏幕；--watch 模式写 <原图名>.txt 到同目录。
"""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))

from ocr_engine.engine import OcrEngine, imread_cn, imwrite_cn  # noqa: E402


def ocr_one(eng, path):
    img = imread_cn(path)
    if img is None:
        print("[跳过] 读不了图:", path)
        return None
    t0 = time.time()
    items = eng.ocr(img)
    txt = "\n".join("%s  (%.2f)" % (it["text"], it["conf"]) for it in items)
    print("=" * 60)
    print("文件:", path, "  用时 %.1fs" % (time.time() - t0))
    print(txt or "(未识别到文字)")
    return txt


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, scrolledtext
    eng = OcrEngine()
    root = tk.Tk()
    root.title("英文 OCR（流星阅卷·本地引擎）")
    root.geometry("760x520")
    tv = scrolledtext.ScrolledText(root, font=("Consolas", 12))
    tv.pack(fill="both", expand=True, padx=8, pady=8)

    def pick():
        fps = filedialog.askopenfilenames(filetypes=[
            ("图片", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff"),
            ("所有文件", "*.*")])
        for fp in fps:
            tv.insert("end", "识别中: %s ...\n" % fp)
            root.update_idletasks()
            try:
                items = eng.ocr(fp)
                tv.insert("end", "\n".join(
                    "%s  (%.2f)" % (i["text"], i["conf"]) for i in items)
                    or "(未识别到文字)")
                tv.insert("end", "\n" + "=" * 50 + "\n")
            except Exception as e:
                tv.insert("end", "[出错] %r\n" % e)

    tk.Button(root, text="选择图片识别（可多选）", command=pick,
              font=("Microsoft YaHei", 11)).pack(pady=6)
    root.mainloop()


def run_watch(eng, folder):
    print("监视目录（Ctrl+C 退出）:", os.path.abspath(folder))
    seen = set()
    while True:
        try:
            for fn in sorted(os.listdir(folder)):
                if fn in seen or not fn.lower().endswith(
                        (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")):
                    continue
                seen.add(fn)
                fp = os.path.join(folder, fn)
                txt = ocr_one(eng, fp)
                if txt is not None:
                    out = os.path.splitext(fp)[0] + ".txt"
                    with open(out, "w", encoding="utf-8") as f:
                        f.write(txt.replace("  (", " (") + "\n")
                    print("已存:", out)
            time.sleep(2)
        except KeyboardInterrupt:
            print("退出")
            return


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    eng = OcrEngine()
    chk = eng.selfcheck()
    print("[自检] %s" % ("通过: " + chk["text"] if chk["ok"]
                         else "异常（识别不到测试文字）: " + chk["text"]))
    if args[0] == "--gui":
        run_gui()
        return
    if args[0] == "--watch":
        folder = args[1] if len(args) > 1 else "."
        run_watch(eng, folder)
        return
    for p in args:
        ocr_one(eng, p)


if __name__ == "__main__":
    main()
