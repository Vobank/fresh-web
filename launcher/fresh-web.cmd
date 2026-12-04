@echo off
rem Launcher for the fresh-web MCP server on Windows: prefers the py launcher, then python.
rem Both must be Python 3.9+. `python -m` puts the current directory first on sys.path, so run from
rem the plugin root: a fresh_web\ package or json.py in the caller's directory must never be imported.
setlocal
cd /d "%~dp0.." || exit /b 1
set "PYTHONPATH=%CD%;%PYTHONPATH%"
where py >nul 2>nul && py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && goto use_py
where python >nul 2>nul && python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && goto use_python
echo fresh-web: Python 3.9+ not found (install it from https://www.python.org/downloads/) 1>&2
exit /b 127
:use_py
py -3 -m fresh_web %*
exit /b %ERRORLEVEL%
:use_python
python -m fresh_web %*
exit /b %ERRORLEVEL%
