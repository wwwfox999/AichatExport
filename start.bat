@echo off
chcp 65001 >nul
cd /d "%~dp0"
title AIchatExport

if exist "runtime\python.exe" (
  "runtime\python.exe" launcher.py
) else (
  python launcher.py
)

if errorlevel 1 pause
