@echo off
setlocal DisableDelayedExpansion
if exist "%~dp0.runtime\install-env\git\cmd\git.exe" set "PATH=%~dp0.runtime\install-env\git\cmd;%PATH%"
if exist "%~dp0.runtime\install-env\venv\Scripts\python.exe" goto :use_venv
python -I -X utf8 -B "%~dp0gewu" %*
exit /b %ERRORLEVEL%
:use_venv
"%~dp0.runtime\install-env\venv\Scripts\python.exe" -I -X utf8 -B "%~dp0gewu" %*
exit /b %ERRORLEVEL%
