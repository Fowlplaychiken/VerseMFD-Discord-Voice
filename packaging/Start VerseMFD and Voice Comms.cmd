@echo off
setlocal DisableDelayedExpansion
start "" /b "%~dp0runtime\pythonw.exe" -I -B "%~dp0launch.py" --with-versemfd
exit /b %ERRORLEVEL%
