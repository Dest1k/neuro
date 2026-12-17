@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title NEURO   -   PEARL   0.4.0   -   INFERENCE FIRST   -   COMPACT
if not defined LOCALAPPDATA exit /b 2
echo Start the metrics controller separately. Missing signal pauses mining.
"%~dp0neuro-miner.exe" --compact --inference-state "%LOCALAPPDATA%\neuro-miner\gpu.state"
set "result=%errorlevel%"
if not "%result%"=="0" if not defined NEURO_MAX_SECONDS if not defined NEURO_MAX_ATTEMPTS pause
exit /b %result%
