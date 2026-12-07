@echo off
chcp 65001 >nul
title 谣言与反串检测系统 - 前端
cd /d "%~dp0"
echo 正在启动网页前端，浏览器将自动打开...
"D:\ano\envs\venv_ml\Scripts\python.exe" -m streamlit run webui.py
pause
