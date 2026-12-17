@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title NEURO   -   PEARL   0.4.0   -   BATCH
"%~dp0neuro-miner.exe" --wide --batch
set "result=%errorlevel%"
if not "%result%"=="0" if not defined NEURO_MAX_SECONDS if not defined NEURO_MAX_ATTEMPTS pause
exit /b %result%
