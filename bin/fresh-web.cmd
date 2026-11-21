@echo off
rem Launcher for the fresh-web MCP server on Windows: prefers the py launcher, then python.
set "PYTHONPATH=%~dp0..;%PYTHONPATH%"
where py >nul 2>nul && (py -3 -m fresh_web %* & exit /b)
python -m fresh_web %*
