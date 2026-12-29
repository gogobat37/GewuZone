#!/bin/sh
set -eu

# init_linux.sh — Linux direct-copied / git-cloned workspace initializer & doctor.
# Detects/downloads Python 3.9+ (x86_64/aarch64 glibc), then delegates to GewuSpace/tools/_init_core.py
# for domain discovery, venv setup, dependency checks, skill sync, and gateway validation.

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)

DEFAULT_PY_VERSION="3.12.16"
DEFAULT_PY_TAG="20261110"
DEFAULT_PY_FILE_ARM64="cpython-${DEFAULT_PY_VERSION}%2B${DEFAULT_PY_TAG}-aarch64-unknown-linux-gnu-install_only.tar.gz"
DEFAULT_PY_SHA_ARM64="4792f81750282597fb2a3389fe18b945ed2ba6aad5e45ad406d122c58cb33081"
DEFAULT_PY_FILE_X64="cpython-${DEFAULT_PY_VERSION}%2B${DEFAULT_PY_TAG}-x86_64-unknown-linux-gnu-install_only.tar.gz"
DEFAULT_PY_SHA_X64="c2f87d4b4e8db3abddb0f116c6ccfc503d0cbdbb9ee8faacddad1b679ec12e99"
DEFAULT_PY_MIRROR_1="https://registry.npmmirror.com/-/binary/python-build-standalone/${DEFAULT_PY_TAG}"
DEFAULT_PY_MIRROR_2="https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/${DEFAULT_PY_TAG}"
DEFAULT_PY_MIRROR_3="https://github.com/astral-sh/python-build-standalone/releases/download/${DEFAULT_PY_TAG}"

WS_ARG=""
EXPLICIT_PY=""
PYTHON_URL="${GEWU_PYTHON_URL:-}"
PYTHON_TAR="${GEWU_PYTHON_TAR:-}"
PYTHON_SHA256="${GEWU_PYTHON_SHA256:-}"
FORCE_DOWNLOAD_PY=0
OFFLINE=0
WHEELS_DIR=""
REINSTALL=0
export GEWU_INIT_TOOLS_DIR="$SCRIPT_DIR"
export GEWU_INIT_BROWSER="${GEWU_INIT_BROWSER:-0}"
CHECK_ONLY=0
SKIP_SKILLS=0
SKIP_GIT_CHECK=0
SKIP_GIT_INIT=0
JSON_OUT=0
OBPACK_POLICY=""

usage() {
  cat <<'EOF'
Usage: sh GewuSpace/tools/init_linux.sh [options]

Options:
  --workspace <dir>         Target Gewu workspace root (default: auto-detect)
  --python <path>           Explicit Python 3.9+ interpreter (with venv/ensurepip)
  --force-download-python   Download standalone CPython into .runtime/install-env/python
  --python-url <url>        Override standalone CPython tarball URL
  --python-tar <path>       Use a local standalone CPython .tar.gz archive
  --python-sha256 <hex>     Expected SHA-256 for custom --python-url / --python-tar
  --offline                 Install Python packages offline (--no-index)
  --wheels-dir <dir>        Local wheelhouse directory for pip --find-links
  --reinstall               Rebuild venv and reinstall domain dependencies
  --with-browser            Install optional workspace Node.js, Playwright and Chromium
  --skip-browser            Skip installing workspace Node.js, Playwright and Chromium (default)
  --check-only              Inspect only; make zero modifications to workspace
  --skip-skills             Skip .agents/skills symlink synchronization
  --skip-git-check          Warn instead of failing if git is unavailable
  --skip-git-init           Skip creating missing toolchain and data repositories
  --obpack-policy <mode>    Non-empty .obsidian handling: ask (default), overwrite, skip-existing
  --json                    Emit machine-readable JSON receipt on stdout
  -h, --help                Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --workspace)
      [ "$#" -ge 2 ] || { printf '%s\n' "--workspace requires a directory path" >&2; exit 2; }
      WS_ARG="$2"; shift 2 ;;
    --workspace=*)
      WS_ARG="${1#*=}"; shift ;;
    --python)
      [ "$#" -ge 2 ] || { printf '%s\n' "--python requires an interpreter path" >&2; exit 2; }
      EXPLICIT_PY="$2"; shift 2 ;;
    --python=*)
      EXPLICIT_PY="${1#*=}"; shift ;;
    --force-download-python)
      FORCE_DOWNLOAD_PY=1; shift ;;
    --python-url)
      [ "$#" -ge 2 ] || { printf '%s\n' "--python-url requires a URL" >&2; exit 2; }
      PYTHON_URL="$2"; shift 2 ;;
    --python-url=*)
      PYTHON_URL="${1#*=}"; shift ;;
    --python-tar)
      [ "$#" -ge 2 ] || { printf '%s\n' "--python-tar requires a file path" >&2; exit 2; }
      PYTHON_TAR="$2"; shift 2 ;;
    --python-tar=*)
      PYTHON_TAR="${1#*=}"; shift ;;
    --python-sha256)
      [ "$#" -ge 2 ] || { printf '%s\n' "--python-sha256 requires a hex digest" >&2; exit 2; }
      PYTHON_SHA256="$2"; shift 2 ;;
    --python-sha256=*)
      PYTHON_SHA256="${1#*=}"; shift ;;
    --offline)
      OFFLINE=1; shift ;;
    --wheels-dir)
      [ "$#" -ge 2 ] || { printf '%s\n' "--wheels-dir requires a directory path" >&2; exit 2; }
      WHEELS_DIR="$2"; shift 2 ;;
    --wheels-dir=*)
      WHEELS_DIR="${1#*=}"; shift ;;
    --reinstall)
      REINSTALL=1; shift ;;
    --with-browser)
      export GEWU_INIT_BROWSER=1; shift ;;
    --skip-browser)
      export GEWU_INIT_BROWSER=0; shift ;;
    --check-only)
      CHECK_ONLY=1; shift ;;
    --skip-skills)
      SKIP_SKILLS=1; shift ;;
    --skip-git-check)
      SKIP_GIT_CHECK=1; shift ;;
    --skip-git-init)
      SKIP_GIT_INIT=1; shift ;;
    --obpack-policy)
      [ "$#" -ge 2 ] || { printf '%s\n' "--obpack-policy requires ask|overwrite|skip-existing" >&2; exit 2; }
      OBPACK_POLICY="$2"; shift 2 ;;
    --obpack-policy=*)
      OBPACK_POLICY="${1#*=}"; shift ;;
    --json)
      JSON_OUT=1; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      printf 'Unknown option: %s\n' "$1" >&2
      usage >&2
      exit 2 ;;
  esac
done

use_color=0
if [ -t 2 ] && [ "${TERM:-}" != "dumb" ] && [ -z "${NO_COLOR:-}" ]; then
  use_color=1
fi

notice() {
  msg="$1"
  kind="${2:-stage}"
  if [ "$use_color" -eq 1 ]; then
    case "$kind" in
      title)   code="1;7" ;;
      stage)   code="1;36" ;;
      success) code="1;32" ;;
      warn)    code="33" ;;
      error)   code="1;31" ;;
      *)       code="0" ;;
    esac
    printf '\033[%sm%s\033[0m\n' "$code" "$msg" >&2
  else
    printf '%s\n' "$msg" >&2
  fi
}

fail_early() {
  reason="$1"
  notice "✗ 初始化失败：${reason}" "error"
  if [ "$JSON_OUT" -eq 1 ] || [ ! -t 1 ]; then
    esc=$(printf '%s' "$reason" | tr '\n\r\t' '   ' | sed 's/\\/\\\\/g; s/"/\\"/g')
    printf '{"schema":"gewu.init-linux/1","status":"failed","reason":"%s"}\n' "$esc"
  fi
  exit 2
}

# 1. Host OS & Architecture check
HOST_OS=$(uname -s)
[ "$HOST_OS" = "Linux" ] || fail_early "init_linux.sh 仅支持 Linux（当前系统：${HOST_OS}）"

RAW_ARCH=$(uname -m)
case "$RAW_ARCH" in
  x86_64|amd64) HOST_ARCH="x86_64" ;;
  aarch64|arm64) HOST_ARCH="aarch64" ;;
  *) fail_early "不支持的 Linux 架构：${RAW_ARCH}（支持 x86_64 / aarch64）" ;;
esac

# 2. Resolve Workspace Root
looks_like_workspace() {
  cand="$1"
  [ -d "$cand" ] || return 1
  if [ -f "$cand/gewu" ] || [ -f "$cand/GewuSpace/SPACE.md" ]; then
    return 0
  fi
  for sub in "$cand"/*; do
    [ -d "$sub" ] || continue
    if [ -f "$sub/DOMAIN.md" ] && [ -f "$sub/runtime/kernel/cli.py" ]; then
      return 0
    fi
    if [ -f "$sub/app.json" ] && [ -f "$sub/contracts/cli-manifest.json" ]; then
      return 0
    fi
  done
  return 1
}

resolve_abs_dir() {
  (CDPATH= cd -- "$1" 2>/dev/null && pwd -P)
}

if [ -n "$WS_ARG" ]; then
  WS_ROOT=$(resolve_abs_dir "$WS_ARG") || fail_early "工作区目录不存在：${WS_ARG}"
else
  PARENT_DIR=$(resolve_abs_dir "$SCRIPT_DIR/..") || fail_early "无法解析父目录"
  GPARENT_DIR=$(resolve_abs_dir "$SCRIPT_DIR/../.." 2>/dev/null || printf '%s' "")
  if looks_like_workspace "$SCRIPT_DIR"; then
    WS_ROOT="$SCRIPT_DIR"
  elif [ -n "$GPARENT_DIR" ] && looks_like_workspace "$GPARENT_DIR"; then
    WS_ROOT="$GPARENT_DIR"
  elif looks_like_workspace "$PARENT_DIR"; then
    WS_ROOT="$PARENT_DIR"
  else
    fail_early "未在当前目录或上级目录发现格物工作区（缺少 gewu 或域清单），请通过 --workspace 指定"
  fi
fi

looks_like_workspace "$WS_ROOT" || fail_early "目标目录不是有效的格物工作区：${WS_ROOT}"

if [ -n "$WHEELS_DIR" ]; then
  WHEELS_DIR=$(resolve_abs_dir "$WHEELS_DIR") || fail_early "离线 wheels 目录不存在：${WHEELS_DIR}"
fi

notice " Gewu · Linux 工作区检测与初始化 (${HOST_ARCH}) " "title"
notice "▶ 阶段 1/6：检测工作区与本机 Python 3.9+（含 venv / ensurepip）"

# 3. Probe or download Python 3.9+
probe_python() {
  py="$1"
  [ -n "$py" ] || return 1
  [ -x "$py" ] || return 1
  "$py" -I -B -c "import sys, venv, ensurepip, ssl; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1
}

calc_sha256() {
  file="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$file" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$file" | awk '{print $1}'
  else
    return 1
  fi
}

download_file() {
  url="$1"
  dst="$2"
  if command -v curl >/dev/null 2>&1; then
    curl -fL --retry 3 --connect-timeout 20 -o "$dst" "$url"
  elif command -v wget >/dev/null 2>&1; then
    wget -q --tries=3 --timeout=20 -O "$dst" "$url"
  else
    return 1
  fi
}

BASE_PY=""
PY_SOURCE=""
STANDALONE_PY_DIR="$WS_ROOT/.runtime/install-env/python"
STANDALONE_PY_BIN="$STANDALONE_PY_DIR/bin/python3"

if [ "$FORCE_DOWNLOAD_PY" -eq 0 ]; then
  if [ -n "$EXPLICIT_PY" ]; then
    probe_python "$EXPLICIT_PY" || fail_early "指定的 Python 不满足 3.9+（含 venv/ensurepip/ssl）：${EXPLICIT_PY}"
    BASE_PY="$EXPLICIT_PY"
    PY_SOURCE="explicit-python"
  elif probe_python "$STANDALONE_PY_BIN"; then
    BASE_PY="$STANDALONE_PY_BIN"
    PY_SOURCE="workspace-standalone-existing"
  else
    PATH_PY3=$(command -v python3 2>/dev/null || true)
    for cand in \
      "$PATH_PY3" \
      "/usr/local/bin/python3" \
      "/usr/bin/python3"
    do
      [ -e "$cand" ] || continue
      if probe_python "$cand"; then
        BASE_PY="$cand"
        PY_SOURCE="local-system"
        break
      fi
    done
  fi
fi

download_and_install_python() {
  if [ -n "$PYTHON_TAR" ]; then
    [ -f "$PYTHON_TAR" ] || fail_early "指定的 Python 安装包不存在：${PYTHON_TAR}"
    src_archive="$PYTHON_TAR"
    expected_sha="$PYTHON_SHA256"
    cleanup_archive=0
  else
    [ "$OFFLINE" -eq 0 ] || fail_early "未找到可用本机 Python 3.9+（或缺失 python3-venv），且处于 --offline 模式；请提供 --python-tar 或 --python"
    if [ -n "$PYTHON_URL" ]; then
      set -- "$PYTHON_URL"
      expected_sha="$PYTHON_SHA256"
    else
      if [ "$HOST_ARCH" = "aarch64" ]; then
        py_file="$DEFAULT_PY_FILE_ARM64"
        expected_sha="$DEFAULT_PY_SHA_ARM64"
      else
        py_file="$DEFAULT_PY_FILE_X64"
        expected_sha="$DEFAULT_PY_SHA_X64"
      fi
      set -- "${DEFAULT_PY_MIRROR_1}/${py_file}" "${DEFAULT_PY_MIRROR_2}/${py_file}" "${DEFAULT_PY_MIRROR_3}/${py_file}"
    fi
    tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/gewu-py-dl.XXXXXX")
    src_archive="$tmp_dir/cpython-standalone.tar.gz"
    cleanup_archive=1
    notice "▶ 未检测到可用本机 Python 3.9+（含 venv），正在下载 Linux (${HOST_ARCH}) 独立 CPython ${DEFAULT_PY_VERSION} 到工作区..." "warn"
    dl_ok=0
    for cand_url in "$@"; do
      rm -f "$src_archive"
      notice "  • 尝试镜像：${cand_url}"
      if download_file "$cand_url" "$src_archive"; then
        if [ -n "$expected_sha" ]; then
          actual_sha=$(calc_sha256 "$src_archive") || {
            rm -rf "$tmp_dir"
            fail_early "缺少 sha256sum / shasum，无法校验独立 CPython 归档"
          }
          if [ "$actual_sha" != "$expected_sha" ]; then
            notice "  ! 镜像文件 SHA-256 不匹配（actual=${actual_sha}），尝试下一个源..." "warn"
            continue
          fi
        fi
        dl_ok=1
        break
      fi
      notice "  ! 当前镜像下载失败，自动切换下一个源..." "warn"
    done
    if [ "$dl_ok" -ne 1 ]; then
      rm -rf "$tmp_dir"
      fail_early "下载独立 CPython 失败（已尝试国内镜像与官方源；可尝试 --python-url / --python-tar，或安装系统 python3 + python3-venv）"
    fi
  fi

  if [ -n "$expected_sha" ]; then
    actual_sha=$(calc_sha256 "$src_archive") || {
      [ "$cleanup_archive" -eq 1 ] && rm -rf "$tmp_dir"
      fail_early "缺少 sha256sum / shasum，无法校验独立 CPython 归档"
    }
    if [ "$actual_sha" != "$expected_sha" ]; then
      [ "$cleanup_archive" -eq 1 ] && rm -rf "$tmp_dir"
      fail_early "独立 CPython 归档 SHA-256 校验不匹配（expected=${expected_sha}, actual=${actual_sha}）"
    fi
  fi

  mkdir -p "$WS_ROOT/.runtime/install-env"
  chmod 700 "$WS_ROOT/.runtime" "$WS_ROOT/.runtime/install-env" 2>/dev/null || true
  stage_dir=$(mktemp -d "$WS_ROOT/.runtime/install-env/.python-stage.XXXXXX")
  if ! tar -xzf "$src_archive" -C "$stage_dir"; then
    rm -rf "$stage_dir"
    [ "$cleanup_archive" -eq 1 ] && rm -rf "$tmp_dir"
    fail_early "解压独立 CPython 失败（需 tar 与 gzip）"
  fi
  [ "$cleanup_archive" -eq 1 ] && rm -rf "$tmp_dir"

  if [ -x "$stage_dir/python/bin/python3" ]; then
    extracted_root="$stage_dir/python"
  elif [ -x "$stage_dir/bin/python3" ]; then
    extracted_root="$stage_dir"
  else
    rm -rf "$stage_dir"
    fail_early "独立 CPython 归档结构异常（未找到 bin/python3）"
  fi

  if ! probe_python "$extracted_root/bin/python3"; then
    rm -rf "$stage_dir"
    fail_early "下载的独立 CPython 自检失败（若为 Alpine/musl 系统，请安装系统 python3 与 py3-pip/venv 或通过 --python 指定）"
  fi

  rm -rf "$STANDALONE_PY_DIR"
  mv "$extracted_root" "$STANDALONE_PY_DIR"
  rm -rf "$stage_dir"
  BASE_PY="$STANDALONE_PY_BIN"
  PY_SOURCE="workspace-standalone-downloaded"
}

if [ -z "$BASE_PY" ]; then
  if [ "$CHECK_ONLY" -eq 1 ]; then
    fail_early "未检测到满足要求的 Python 3.9+（含 venv/ensurepip/ssl），且当前为 --check-only 模式"
  fi
  download_and_install_python
fi

PY_VER=$("$BASE_PY" -I -B -c "import sys; print('.'.join(map(str, sys.version_info[:3])))")
notice "✓ 基础 Python 就绪：${PY_VER} (${PY_SOURCE})" "success"

CORE_PY="$SCRIPT_DIR/_init_core.py"
[ -f "$CORE_PY" ] && [ ! -L "$CORE_PY" ] || fail_early "缺少共享初始化核心模块 GewuSpace/tools/_init_core.py"

# 4. Delegate to shared _init_core.py
set -- "$BASE_PY" -I -X utf8 -B "$CORE_PY" \
  --platform linux \
  --workspace "$WS_ROOT" \
  --base-python "$BASE_PY" \
  --python-source "$PY_SOURCE" \
  --host-arch "$HOST_ARCH"
[ "$CHECK_ONLY" -eq 1 ] && set -- "$@" --check-only
[ "$OFFLINE" -eq 1 ] && set -- "$@" --offline
[ -n "$WHEELS_DIR" ] && set -- "$@" --wheels-dir "$WHEELS_DIR"
[ "$REINSTALL" -eq 1 ] && set -- "$@" --reinstall
[ "$SKIP_SKILLS" -eq 1 ] && set -- "$@" --skip-skills
[ "$SKIP_GIT_CHECK" -eq 1 ] && set -- "$@" --skip-git-check
[ "$SKIP_GIT_INIT" -eq 1 ] && set -- "$@" --skip-git-init
[ -n "$OBPACK_POLICY" ] && set -- "$@" --obpack-policy "$OBPACK_POLICY"
[ "$JSON_OUT" -eq 1 ] && set -- "$@" --json
if [ "${GEWU_INIT_BROWSER:-0}" = "1" ]; then
  set -- "$@" --with-browser
else
  set -- "$@" --skip-browser
fi
exec "$@"
