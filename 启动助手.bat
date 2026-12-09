@echo off
rem 一键启动 chess-helper-app（Windows / Python 3.10 venv）
cd /d %~dp0
set PYTHONPATH=%~dp0
start "" ".venv\Scripts\python.exe" app\main.py
