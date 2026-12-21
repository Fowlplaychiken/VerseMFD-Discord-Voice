@echo off
setlocal DisableDelayedExpansion
start "" /b /wait "%~dp0runtime\pythonw.exe" -B "%~dp0launch.py" --stop
exit /b %ERRORLEVEL%
