@echo off
cd /d "%~dp0"
py -3 -m xm4 %*
if errorlevel 1 pause
