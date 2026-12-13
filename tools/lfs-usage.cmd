@echo off
rem Thin Windows wrapper: the logic lives in lfs-usage.py (Python 3 stdlib only).
setlocal
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% "%~dp0lfs-usage.py" %*
exit /b %ERRORLEVEL%
