@echo off
rem Thin Windows wrapper: the logic lives in check.py (Python 3 stdlib only).
setlocal
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% "%~dp0check.py" %*
exit /b %ERRORLEVEL%
