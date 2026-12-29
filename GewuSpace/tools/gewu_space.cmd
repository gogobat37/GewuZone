@echo off
setlocal DisableDelayedExpansion
for %%D in ("%~dp0..\..") do set "ROOT=%%~fD"
if exist "%ROOT%\gewu" goto :root_ok
for %%D in ("%~dp0..") do set "ROOT=%%~fD"
:root_ok
if exist "%ROOT%\.runtime\install-env\git\cmd\git.exe" set "PATH=%ROOT%\.runtime\install-env\git\cmd;%PATH%"
if exist "%ROOT%\.runtime\install-env\venv\Scripts\python.exe" goto :use_venv
python -I -X utf8 -B "%~dp0gewu_space.py" %*
exit /b %ERRORLEVEL%
:use_venv
"%ROOT%\.runtime\install-env\venv\Scripts\python.exe" -I -X utf8 -B "%~dp0gewu_space.py" %*
exit /b %ERRORLEVEL%
