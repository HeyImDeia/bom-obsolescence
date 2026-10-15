@echo off
rem Double-click to start BOM Ops: models on the Lightning Studio, tunnel, and the web app.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_bom_ops.ps1" %*
pause
