# mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（v1.30.15 补：本地 OCR 引擎与模型进包）。

⚠ 为什么要显式收集（别删）：
    1. rapidocr 3.x 的 `__init__.py` 用 `__getattr__` **懒加载** `.main`
       （`from rapidocr import RapidOCR` 走的是动态 import_module），
       PyInstaller 的静态分析看不见 → 必须写进 hiddenimports，
       否则打包版 `from rapidocr import RapidOCR` 直接 ImportError，
       英语填空的本地 OCR 模式在 exe 里**根本跑不起来**。
    2. PP-OCRv6 的 .onnx 模型是**数据文件**（不是 .py），必须走 datas，
       否则引擎会去网上下载（离线环境直接失败）。
    3. `default_models.yaml` / `config.yaml` 是模型路由表，
       位置按 `Path(__file__).parents[1]` 解析 → 必须放到
       `<_internal>/rapidocr/` 下，路径才对得上。
"""

import glob as _glob
import os as _os
import sys as _sys


def _find_rapid_root():
    """定位 rapidocr 包目录（跟着打包用的解释器走，不写死路径）。"""
    cands = []
    sp = getattr(_sys, 'prefix', '')
    cands.append(_os.path.join(sp, 'Lib', 'site-packages'))
    if hasattr(_sys, 'version_info'):
        cands.append(_os.path.join(sp, 'lib',
                                   'python%d.%d' % _sys.version_info[:2],
                                   'site-packages'))
    cands.extend(p for p in _sys.path if p)
    for base in cands:
        p = _os.path.join(base, 'rapidocr')
        if _os.path.isdir(p):
            return p
    return None


_RAPID = _find_rapid_root()
_RAPID_DATAS = []
_RAPID_HIDDEN = [
    # 懒加载入口（静态分析追不到）
    'rapidocr', 'rapidocr.main', 'rapidocr.utils.load_image',
    'rapidocr.utils.vis_res', 'rapidocr.utils.download_models',
    'rapidocr.utils.model_resolver', 'rapidocr.utils.download_file',
    'rapidocr.utils.parse_parameters', 'rapidocr.utils.log',
    'rapidocr.inference_engine.base',
    'rapidocr.inference_engine.onnxruntime',
    'rapidocr.ch_ppocr_rec', 'rapidocr.ch_ppocr_det', 'rapidocr.ch_ppocr_cls',
    'rapidocr.cal_rec_boxes',
    # 传递依赖（omegaconf 动态读 yaml、det 后处理用 shapely/pyclipper）
    'omegaconf', 'omegaconf.base', 'omegaconf.nodes', 'omegaconf.dictconfig',
    'omegaconf.listconfig', 'omegaconf.basecontainer', 'omegaconf._yaml',
    'omegaconf.resolvers', 'omegaconf.grammar_parser',
    'omegaconf.grammar_visitor', 'omegaconf.omegaconf',
    'colorlog', 'shapely', 'pyclipper', 'requests', 'tqdm', 'yaml',
    'onnxruntime',
]
if _RAPID:
    for _y in ('default_models.yaml', 'config.yaml'):
        _p = _os.path.join(_RAPID, _y)
        if _os.path.isfile(_p):
            _RAPID_DATAS.append((_p, 'rapidocr'))
    for _m in sorted(_glob.glob(_os.path.join(_RAPID, 'models', '*.onnx'))):
        _RAPID_DATAS.append((_m, 'rapidocr/models'))
else:
    print('⚠ 没找到 rapidocr 包，打包版将不含本地 OCR（英语填空走不了 fill_ocr）')


def _find_mfc_binaries():
    """MFC 运行库（win32ui.pyd 的硬依赖）——必须显式加进 binaries。

    ⚠ 为什么不能靠 PyInstaller 自动收：
       `PyInstaller/depend/dylib.py::WinExcludeList` 默认**排除 C:\\Windows 下的
       一切 DLL**，只放行 `_win_includes` 里点名的 CRT（msvcp140/vcruntime140/
       concrt140/vcomp140…）——**MFC 不在放行名单里**。于是 win32ui.pyd 被收进
       包（_internal/pythonwin/），它依赖的 mfc140u.dll 却永远留在打包机系统里。
       没装 MFC 运行库的电脑上 `import win32ui` 直接报
       「DLL load failed while importing win32ui: 找不到指定的模块」，
       直连打印整条链路失效（2026-12-11 用户另一台电脑实测的根因）。

    放在 pythonwin/（与 win32ui.pyd 同目录）：CPython 加载扩展模块用
    LOAD_WITH_ALTERED_SEARCH_PATH，**扩展模块所在目录最先被搜**，不依赖
    PyInstaller 启动器怎么设 DLL 搜索路径。"""
    sysroot = _os.environ.get('SystemRoot', r'C:\Windows')
    out = []
    for _name in ('mfc140u.dll',):
        _p = _os.path.join(sysroot, 'System32', _name)
        if _os.path.isfile(_p):
            out.append((_p, 'pythonwin'))
        else:
            print('⚠ 没找到 %s：打包版直连打印可能不可用（缺 MFC 运行库）' % _p)
    return out


a = Analysis(
    ['launcher.py'],
    pathex=[],
    binaries=_find_mfc_binaries(),
    datas=[('assets/meteor_melon.ico', 'assets'),
           ('tools/twain_bridge.exe', 'tools')] + _RAPID_DATAS,
    hiddenimports=['reportlab', 'reportlab.pdfbase', 'reportlab.pdfbase.ttfonts', 'pypdfium2',
                   'win32ui', 'win32print', 'win32api', 'win32con',
                   'pythoncom', 'win32com.client',
                   # v1.30.13：本地 OCR 引擎（英语填空）——可选依赖。
                   # 主程序用 app.local_ocr.get_engine() 懒加载，缺包时静默
                   # 退回 LLM 路径；打进包是为了让「训练好的分类器」在
                   # 打包版里也能用（app.local_ocr 是懒加载 import，
                   # PyInstaller 静态分析追不到，必须显式 hiddenimports）。
                   'app.local_ocr', 'ocr_engine', 'ocr_engine.engine',
                   'ocr_engine.features', 'ocr_engine.fuzzy_match'] + _RAPID_HIDDEN,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='流星阅卷',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/meteor_melon.ico',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    # mfc140u.dll 不让 UPX 压：MFC DLL 压缩后偶发加载异常，而它一旦加载失败
    # 直连打印就整条链断（见 _find_mfc_binaries）。
    upx_exclude=['mfc140u.dll'],
    name='流星阅卷',
)
