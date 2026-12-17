@echo off
chcp 65001 >nul
cd /d "%~dp0"
start "" "%~dp0dist\流星阅卷\流星阅卷.exe"
