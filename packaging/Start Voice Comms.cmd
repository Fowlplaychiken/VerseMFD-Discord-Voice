@echo off
setlocal DisableDelayedExpansion
start "" /b "%~dp0runtime\pythonw.exe" -B "%~dp0launch.py"
exit /b %ERRORLEVEL%
