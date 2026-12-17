@echo off
cd /d "%~dp0"
neuro-miner.exe
if errorlevel 1 pause
