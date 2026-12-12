@echo off
rem Wrapper: runs tools\merge.py with the Python launcher, or python.
where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 -I -B "%~dp0merge.py" %*
) else (
    python -I -B "%~dp0merge.py" %*
)
exit /b %ERRORLEVEL%
