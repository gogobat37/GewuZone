@echo off
setlocal DisableDelayedExpansion

rem init_win.cmd - Windows direct-copied / git-cloned workspace initializer & doctor.
rem Detects/downloads Python 3.9+ (x64/ARM64), then delegates to GewuSpace\tools\_init_core.py
rem for domain discovery, venv setup, dependency checks, skill sync, MinGit, and gateway validation.

set "INIT_ENTRY=%~f0"
set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
set "GEWU_INIT_TOOLS_DIR=%SCRIPT_DIR%"

set "DEFAULT_PY_VERSION=3.12.16"
set "DEFAULT_PY_TAG=20261110"
set "PCT2B=%%2B"
set "DEFAULT_PY_FILE_X64=cpython-%DEFAULT_PY_VERSION%%PCT2B%%DEFAULT_PY_TAG%-x86_64-pc-windows-msvc-install_only.tar.gz"
set "DEFAULT_PY_SHA_X64=e23fe5b16926de1d81661b1a97352e89fb167549c55a6825796ccd0f32ec7f1b"
set "DEFAULT_PY_FILE_ARM64=cpython-%DEFAULT_PY_VERSION%%PCT2B%%DEFAULT_PY_TAG%-aarch64-pc-windows-msvc-install_only.tar.gz"
set "DEFAULT_PY_SHA_ARM64=7122bf62a0cf601527ba62e19ca715d64db86b269765da23937e9ac7f968f39c"
set "DEFAULT_PY_MIRROR_1=https://registry.npmmirror.com/-/binary/python-build-standalone/%DEFAULT_PY_TAG%"
set "DEFAULT_PY_MIRROR_2=https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/%DEFAULT_PY_TAG%"
set "DEFAULT_PY_MIRROR_3=https://github.com/astral-sh/python-build-standalone/releases/download/%DEFAULT_PY_TAG%"

set "WS_ARG="
set "EXPLICIT_PY="
set "PY_URL=%GEWU_PYTHON_URL%"
set "PY_TAR=%GEWU_PYTHON_TAR%"
set "PY_SHA=%GEWU_PYTHON_SHA256%"
set "FORCE_DL_PY=0"
set "CHECK_ONLY=0"
set "OFFLINE=0"
set "JSON_OUT=0"

:parse_args
if "%~1"=="" goto after_parse
set "CUR_ARG=%~1"
if /I "%CUR_ARG%"=="-h" goto show_help
if /I "%CUR_ARG%"=="--help" goto show_help
if /I "%CUR_ARG%"=="--force-download-python" goto flag_force_py
if /I "%CUR_ARG%"=="--check-only" goto flag_check_only
if /I "%CUR_ARG%"=="--offline" goto flag_offline
if /I "%CUR_ARG%"=="--json" goto flag_json
if /I "%CUR_ARG%"=="--workspace" goto arg_ws
if /I "%CUR_ARG:~0,12%"=="--workspace=" goto arg_ws_eq
if /I "%CUR_ARG%"=="--python" goto arg_py
if /I "%CUR_ARG:~0,9%"=="--python=" goto arg_py_eq
if /I "%CUR_ARG%"=="--python-url" goto arg_py_url
if /I "%CUR_ARG:~0,13%"=="--python-url=" goto arg_py_url_eq
if /I "%CUR_ARG%"=="--python-tar" goto arg_py_tar
if /I "%CUR_ARG:~0,13%"=="--python-tar=" goto arg_py_tar_eq
if /I "%CUR_ARG%"=="--python-sha256" goto arg_py_sha
if /I "%CUR_ARG:~0,16%"=="--python-sha256=" goto arg_py_sha_eq
shift
goto parse_args

:flag_force_py
set "FORCE_DL_PY=1"
shift
goto parse_args

:flag_check_only
set "CHECK_ONLY=1"
shift
goto parse_args

:flag_offline
set "OFFLINE=1"
shift
goto parse_args

:flag_json
set "JSON_OUT=1"
shift
goto parse_args

:arg_ws
if "%~2"=="" goto missing_arg
set "WS_ARG=%~2"
shift
shift
goto parse_args

:arg_ws_eq
set "WS_ARG=%CUR_ARG:~12%"
shift
goto parse_args

:arg_py
if "%~2"=="" goto missing_arg
set "EXPLICIT_PY=%~2"
shift
shift
goto parse_args

:arg_py_eq
set "EXPLICIT_PY=%CUR_ARG:~9%"
shift
goto parse_args

:arg_py_url
if "%~2"=="" goto missing_arg
set "PY_URL=%~2"
shift
shift
goto parse_args

:arg_py_url_eq
set "PY_URL=%CUR_ARG:~13%"
shift
goto parse_args

:arg_py_tar
if "%~2"=="" goto missing_arg
set "PY_TAR=%~2"
shift
shift
goto parse_args

:arg_py_tar_eq
set "PY_TAR=%CUR_ARG:~13%"
shift
goto parse_args

:arg_py_sha
if "%~2"=="" goto missing_arg
set "PY_SHA=%~2"
shift
shift
goto parse_args

:arg_py_sha_eq
set "PY_SHA=%CUR_ARG:~16%"
shift
goto parse_args

:missing_arg
echo Option %~1 requires an argument. 1>&2
exit /b 2

:show_help
echo Usage: GewuSpace\tools\init_win.cmd [options]
echo.
echo Options:
echo   --workspace ^<dir^>         Target Gewu workspace root (default: auto-detect)
echo   --python ^<path^>           Explicit Python 3.9+ interpreter (with venv/ensurepip)
echo   --force-download-python   Download standalone CPython into .runtime\install-env\python
echo   --python-url ^<url^>        Override standalone CPython tarball URL
echo   --python-tar ^<path^>       Use a local standalone CPython .tar.gz archive
echo   --python-sha256 ^<hex^>     Expected SHA-256 for custom --python-url / --python-tar
echo   --offline                 Install Python packages offline (--no-index)
echo   --wheels-dir ^<dir^>        Local wheelhouse directory for pip --find-links
echo   --reinstall               Rebuild venv and reinstall domain dependencies
echo   --with-browser            Install optional workspace Node.js, Playwright and Chromium
echo   --skip-browser            Skip installing workspace Node.js, Playwright and Chromium (default)
echo   --check-only              Inspect only; make zero modifications to workspace
echo   --skip-skills             Skip .agents\skills link synchronization
echo   --skip-git-check          Warn instead of failing if git is unavailable
echo   --skip-git-init           Skip creating missing toolchain and data repositories
echo   --json                    Emit machine-readable JSON receipt on stdout
echo   -h, --help                Show this help message
exit /b 0

:after_parse
set "WIN_ARCH=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "WIN_ARCH=%PROCESSOR_ARCHITEW6432%"
if /I "%WIN_ARCH%"=="ARM64" (
  set "HOST_ARCH=arm64"
) else (
  set "HOST_ARCH=x86_64"
)

rem Resolve workspace root in CMD so we know where .runtime\install-env\python lives
set "WS_ROOT="
if not defined WS_ARG goto detect_ws_root
pushd "%WS_ARG%" 2>nul
if errorlevel 1 (
  echo Target workspace directory not found: "%WS_ARG%" 1>&2
  exit /b 2
)
set "WS_ROOT=%CD%"
popd
goto ws_resolved

:detect_ws_root
if exist "%SCRIPT_DIR%\gewu" (
  set "WS_ROOT=%SCRIPT_DIR%"
  goto ws_resolved
)
if exist "%SCRIPT_DIR%\GewuSpace\SPACE.md" (
  set "WS_ROOT=%SCRIPT_DIR%"
  goto ws_resolved
)
for %%D in ("%SCRIPT_DIR%\..\..") do set "GPARENT_DIR=%%~fD"
if exist "%GPARENT_DIR%\gewu" (
  set "WS_ROOT=%GPARENT_DIR%"
  goto ws_resolved
)
if exist "%GPARENT_DIR%\GewuSpace\SPACE.md" (
  set "WS_ROOT=%GPARENT_DIR%"
  goto ws_resolved
)
for %%D in ("%SCRIPT_DIR%\..") do set "PARENT_DIR=%%~fD"
if exist "%PARENT_DIR%\gewu" (
  set "WS_ROOT=%PARENT_DIR%"
  goto ws_resolved
)
if exist "%PARENT_DIR%\GewuSpace\SPACE.md" (
  set "WS_ROOT=%PARENT_DIR%"
  goto ws_resolved
)
for /D %%G in ("%SCRIPT_DIR%\*") do (
  if exist "%%~fG\DOMAIN.md" if exist "%%~fG\runtime\kernel\cli.py" set "WS_ROOT=%SCRIPT_DIR%"
  if exist "%%~fG\app.json" if exist "%%~fG\contracts\cli-manifest.json" set "WS_ROOT=%SCRIPT_DIR%"
)
if defined WS_ROOT goto ws_resolved
for /D %%G in ("%GPARENT_DIR%\*") do (
  if exist "%%~fG\DOMAIN.md" if exist "%%~fG\runtime\kernel\cli.py" set "WS_ROOT=%GPARENT_DIR%"
  if exist "%%~fG\app.json" if exist "%%~fG\contracts\cli-manifest.json" set "WS_ROOT=%GPARENT_DIR%"
)
if defined WS_ROOT goto ws_resolved
for /D %%G in ("%PARENT_DIR%\*") do (
  if exist "%%~fG\DOMAIN.md" if exist "%%~fG\runtime\kernel\cli.py" set "WS_ROOT=%PARENT_DIR%"
  if exist "%%~fG\app.json" if exist "%%~fG\contracts\cli-manifest.json" set "WS_ROOT=%PARENT_DIR%"
)
if not defined WS_ROOT (
  echo Unable to detect Gewu workspace root. Pass --workspace ^<dir^>. 1>&2
  exit /b 2
)

:ws_resolved
echo Gewu Windows workspace check and init (%HOST_ARCH%) 1>&2
echo Stage 1/6: Checking workspace and local Python 3.9+ (venv/ensurepip) 1>&2

set "BASE_PY="
set "PY_SOURCE="
set "STANDALONE_PY=%WS_ROOT%\.runtime\install-env\python\python.exe"

if "%FORCE_DL_PY%"=="1" goto need_download_py

if defined EXPLICIT_PY (
  "%EXPLICIT_PY%" -I -X utf8 -B -c "import sys,venv,ensurepip,ssl;sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>nul
  if errorlevel 1 (
    echo Specified Python does not satisfy 3.9+ with venv/ensurepip/ssl. 1>&2
    exit /b 2
  )
  set "BASE_PY=%EXPLICIT_PY%"
  set "PY_SOURCE=explicit-python"
  goto py_ready
)

if exist "%STANDALONE_PY%" (
  "%STANDALONE_PY%" -I -X utf8 -B -c "import sys,venv,ensurepip,ssl;sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>nul
  if not errorlevel 1 (
    set "BASE_PY=%STANDALONE_PY%"
    set "PY_SOURCE=workspace-standalone-existing"
    goto py_ready
  )
)

py -3 -I -X utf8 -B -c "import sys,venv,ensurepip,ssl;sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>nul
if not errorlevel 1 (
  for /f "usebackq delims=" %%P in (`py -3 -I -X utf8 -B -c "import sys;print(sys.executable)"`) do set "BASE_PY=%%P"
  set "PY_SOURCE=local-system"
  goto py_ready
)

python -I -X utf8 -B -c "import sys,venv,ensurepip,ssl;sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>nul
if not errorlevel 1 (
  for /f "usebackq delims=" %%P in (`python -I -X utf8 -B -c "import sys;print(sys.executable)"`) do set "BASE_PY=%%P"
  set "PY_SOURCE=local-system"
  goto py_ready
)

python3 -I -X utf8 -B -c "import sys,venv,ensurepip,ssl;sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>nul
if not errorlevel 1 (
  for /f "usebackq delims=" %%P in (`python3 -I -X utf8 -B -c "import sys;print(sys.executable)"`) do set "BASE_PY=%%P"
  set "PY_SOURCE=local-system"
  goto py_ready
)

:need_download_py
if "%CHECK_ONLY%"=="1" (
  echo Python 3.9+ with venv/ensurepip/ssl not found under --check-only mode. 1>&2
  exit /b 2
)

set "ARCHIVE_CLEANUP=0"
if defined PY_TAR (
  if not exist "%PY_TAR%" (
    echo Specified --python-tar does not exist: "%PY_TAR%" 1>&2
    exit /b 2
  )
  set "SRC_ARCHIVE=%PY_TAR%"
  set "EXPECTED_SHA=%PY_SHA%"
  goto verify_py_archive
)

if "%OFFLINE%"=="1" (
  echo Python 3.9+ not found and --offline is set; pass --python-tar or --python. 1>&2
  exit /b 2
)

set "DL_TMP=%TEMP%\gewu-py-dl-%RANDOM%%RANDOM%"
mkdir "%DL_TMP%" 2>nul
set "SRC_ARCHIVE=%DL_TMP%\cpython-standalone.tar.gz"
set "ARCHIVE_CLEANUP=1"
echo Local Python 3.9+ unavailable; downloading Windows (%HOST_ARCH%) standalone CPython %DEFAULT_PY_VERSION%... 1>&2

if defined PY_URL goto use_custom_py_url
if "%HOST_ARCH%"=="arm64" (
  set "PY_FILE=%DEFAULT_PY_FILE_ARM64%"
  set "EXPECTED_SHA=%DEFAULT_PY_SHA_ARM64%"
) else (
  set "PY_FILE=%DEFAULT_PY_FILE_X64%"
  set "EXPECTED_SHA=%DEFAULT_PY_SHA_X64%"
)
set "DL_CAND_1=%DEFAULT_PY_MIRROR_1%/%PY_FILE%"
set "DL_CAND_2=%DEFAULT_PY_MIRROR_2%/%PY_FILE%"
set "DL_CAND_3=%DEFAULT_PY_MIRROR_3%/%PY_FILE%"
goto start_py_download

:use_custom_py_url
set "EXPECTED_SHA=%PY_SHA%"
set "DL_CAND_1=%PY_URL%"
set "DL_CAND_2="
set "DL_CAND_3="

:start_py_download
set "DL_OK=0"
for %%U in ("%DL_CAND_1%" "%DL_CAND_2%" "%DL_CAND_3%") do (
  if not "%%~U"=="" (
    set "DL_URL=%%~U"
    call :download_and_check_py
  )
)
if not "%DL_OK%"=="1" (
  rmdir /s /q "%DL_TMP%" 2>nul
  echo Failed to download standalone CPython archive from China mirrors and GitHub. 1>&2
  exit /b 2
)
goto after_verify_py_archive

:download_and_check_py
if "%DL_OK%"=="1" exit /b 0
if exist "%SRC_ARCHIVE%" del /f /q "%SRC_ARCHIVE%" 2>nul
echo   * Trying mirror: "%DL_URL%" 1>&2
set "DL_STEP_OK=0"
where curl.exe >nul 2>nul
if not errorlevel 1 (
  curl.exe -fL --retry 2 --connect-timeout 15 -o "%SRC_ARCHIVE%" "%DL_URL%"
  if not errorlevel 1 set "DL_STEP_OK=1"
)
if "%DL_STEP_OK%"=="0" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -UseBasicParsing -Uri $env:DL_URL -OutFile $env:SRC_ARCHIVE"
  if not errorlevel 1 set "DL_STEP_OK=1"
)
if "%DL_STEP_OK%"=="0" (
  echo   ! Mirror download failed, trying next mirror... 1>&2
  exit /b 0
)
if not defined EXPECTED_SHA goto dl_sha_ok
set "ACTUAL_SHA="
for /f "usebackq delims=" %%H in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "(Get-FileHash -LiteralPath $env:SRC_ARCHIVE -Algorithm SHA256).Hash.ToLowerInvariant()" 2^>nul`) do set "ACTUAL_SHA=%%H"
if not defined ACTUAL_SHA (
  for /f "tokens=*" %%H in ('certutil -hashfile "%SRC_ARCHIVE%" SHA256 ^| findstr /R /I "^[0-9a-f][0-9a-f ]*$"') do set "ACTUAL_SHA=%%H"
)
if defined ACTUAL_SHA set "ACTUAL_SHA=%ACTUAL_SHA: =%"
if /I not "%ACTUAL_SHA%"=="%EXPECTED_SHA%" (
  echo   ! Mirror archive SHA-256 mismatch: actual="%ACTUAL_SHA%", trying next mirror... 1>&2
  exit /b 0
)
:dl_sha_ok
set "DL_OK=1"
exit /b 0

:verify_py_archive
if not defined EXPECTED_SHA goto after_verify_py_archive
set "ACTUAL_SHA="
for /f "usebackq delims=" %%H in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "(Get-FileHash -LiteralPath $env:SRC_ARCHIVE -Algorithm SHA256).Hash.ToLowerInvariant()" 2^>nul`) do set "ACTUAL_SHA=%%H"
if not defined ACTUAL_SHA (
  for /f "tokens=*" %%H in ('certutil -hashfile "%SRC_ARCHIVE%" SHA256 ^| findstr /R /I "^[0-9a-f][0-9a-f ]*$"') do set "ACTUAL_SHA=%%H"
)
if defined ACTUAL_SHA set "ACTUAL_SHA=%ACTUAL_SHA: =%"
if /I "%ACTUAL_SHA%"=="%EXPECTED_SHA%" goto after_verify_py_archive
if "%ARCHIVE_CLEANUP%"=="1" rmdir /s /q "%DL_TMP%" 2>nul
echo Standalone CPython SHA-256 mismatch: expected="%EXPECTED_SHA%", actual="%ACTUAL_SHA%" 1>&2
exit /b 2

:after_verify_py_archive
where tar.exe >nul 2>nul
if not errorlevel 1 goto have_tar
if "%ARCHIVE_CLEANUP%"=="1" rmdir /s /q "%DL_TMP%" 2>nul
echo Windows built-in tar.exe is required to extract standalone CPython archive. 1>&2
exit /b 2

:have_tar
if not exist "%WS_ROOT%\.runtime\install-env" mkdir "%WS_ROOT%\.runtime\install-env"
set "PY_STAGE=%WS_ROOT%\.runtime\install-env\.python-stage-%RANDOM%%RANDOM%"
mkdir "%PY_STAGE%"
tar.exe -xzf "%SRC_ARCHIVE%" -C "%PY_STAGE%"
if errorlevel 1 (
  rmdir /s /q "%PY_STAGE%" 2>nul
  if "%ARCHIVE_CLEANUP%"=="1" rmdir /s /q "%DL_TMP%" 2>nul
  echo Failed to extract standalone CPython archive. 1>&2
  exit /b 2
)
if "%ARCHIVE_CLEANUP%"=="1" rmdir /s /q "%DL_TMP%" 2>nul

if exist "%PY_STAGE%\python\python.exe" (
  set "EXTRACTED_ROOT=%PY_STAGE%\python"
) else (
  set "EXTRACTED_ROOT=%PY_STAGE%"
)
if not exist "%EXTRACTED_ROOT%\python.exe" (
  rmdir /s /q "%PY_STAGE%" 2>nul
  echo Extracted CPython archive missing python.exe. 1>&2
  exit /b 2
)
"%EXTRACTED_ROOT%\python.exe" -I -X utf8 -B -c "import sys,venv,ensurepip,ssl;sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>nul
if errorlevel 1 (
  rmdir /s /q "%PY_STAGE%" 2>nul
  echo Downloaded standalone CPython self-check failed. 1>&2
  exit /b 2
)

if exist "%WS_ROOT%\.runtime\install-env\python" rmdir /s /q "%WS_ROOT%\.runtime\install-env\python"
move "%EXTRACTED_ROOT%" "%WS_ROOT%\.runtime\install-env\python" >nul
rmdir /s /q "%PY_STAGE%" 2>nul
set "BASE_PY=%STANDALONE_PY%"
set "PY_SOURCE=workspace-standalone-downloaded"

:py_ready
set "GEWU_INIT_WS_ROOT=%WS_ROOT%"
set "GEWU_INIT_BASE_PY=%BASE_PY%"
set "GEWU_INIT_PY_SOURCE=%PY_SOURCE%"
set "GEWU_INIT_HOST_ARCH=%HOST_ARCH%"
if not exist "%SCRIPT_DIR%\_init_core.py" (
  echo Missing shared initializer core: GewuSpace\tools\_init_core.py 1>&2
  exit /b 2
)
"%BASE_PY%" -I -X utf8 -B "%SCRIPT_DIR%\_init_core.py" --platform windows %*
exit /b %ERRORLEVEL%
