@echo off
rem Wrapper: runs tools\install-agent-guards.py with the Python launcher, or python.
where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 "%~dp0install-agent-guards.py" %*
) else (
    python "%~dp0install-agent-guards.py" %*
)
exit /b %ERRORLEVEL%
