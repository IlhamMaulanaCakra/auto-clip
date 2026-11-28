@echo off
title YouTube Chat-Spike Auto-Clipper
cd /d "%~dp0"
echo Starting UI (http://localhost:5173) + Python Worker (5050)...
start "" http://localhost:5173
npm.cmd run dev:all
pause
