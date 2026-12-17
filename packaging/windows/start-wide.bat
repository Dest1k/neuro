@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title NEURO   -   PEARL   0.4.0   -   WIDE
"%~dp0neuro-miner.exe" --wide
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
