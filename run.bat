@echo off
title AutoClip Shorts — 1-Click YouTube Shorts Generator
cd /d "%~dp0"
echo Starting AutoClip Shorts Web UI at http://127.0.0.1:5050 ...
start "" http://127.0.0.1:5050
python app.py
pause
