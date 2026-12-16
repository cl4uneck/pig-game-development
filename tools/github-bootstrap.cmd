@echo off
rem Wrapper: runs tools\github-bootstrap.py with the Python launcher, or python.
where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 "%~dp0github-bootstrap.py" %*
) else (
    python "%~dp0github-bootstrap.py" %*
)
exit /b %ERRORLEVEL%
