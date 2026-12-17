@echo off
cd /d "%~dp0"
neuro-miner.exe --config "%~dp0miner.local.json"
if errorlevel 1 pause
