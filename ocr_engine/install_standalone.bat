@echo off
rem 流星阅卷·本地 OCR 引擎 独立安装（不装流星阅卷也能用）
rem 生成独立 venv 并在桌面创建「英文OCR」快捷方式
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 找不到 python，请先安装 Python 3.10+ 并勾选 Add to PATH
    pause & exit /b 1
)

if not exist venv (
    echo 创建独立环境 venv（约 300MB，含 onnx 模型）...
    python -m venv venv || (pause & exit /b 1)
)
call venv\Scripts\activate.bat
python -m pip install -U pip -q
pip install -r requirements.txt || (echo [错误] 依赖安装失败，检查网络 & pause & exit /b 1)

rem 自检
python -c "import sys; sys.path.insert(0,'..'); from ocr_engine import OcrEngine; r=OcrEngine().selfcheck(); print('[自检]', '通过' if r['ok'] else '异常:'+r['text']); sys.exit(0 if r['ok'] else 1)" || (echo [错误] 引擎自检未通过 & pause & exit /b 1)

rem 桌面快捷方式（指向独立小窗口）
set SP=%USERPROFILE%\Desktop\英文OCR.bat
(
    echo @echo off
    echo cd /d "%~dp0"
    echo call venv\Scripts\activate.bat
    echo python standalone.py --gui
) > "%SP%"
echo.
echo 安装完成：桌面双击「英文OCR」即可独立使用；命令行用法见 README.md
pause
