"""Single-layer 5-command narrow-waist CLI facade, host-path blinding & Tier 0-3 transport."""
from __future__ import annotations

from collections import deque
from contextlib import nullcontext
from datetime import datetime, timezone
import difflib, hashlib, hmac, importlib.util, json, os, re, secrets, shutil, socket, stat, struct, subprocess, sys, tempfile, time
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Set, Tuple

if __package__ in (None, ""):
    if not getattr(sys, "pycache_prefix", None):
        sys.dont_write_bytecode = True
    if "kernel.store" not in sys.modules:
        _KD = Path(__file__).resolve().parent
        if getattr(sys, "pycache_prefix", None):
            _RT = str(_KD.parent)
            if _RT not in sys.path:
                sys.path.insert(0, _RT)
            import importlib as _il
            for _mn in ("", "codec", "expr", "graph", "schema", "store", "gates"):
                _il.import_module(f"kernel.{_mn}" if _mn else "kernel")
        else:
            for _mn in ("", "codec", "expr", "graph", "schema", "store", "gates"):
                _fn, _fp = (f"kernel.{_mn}" if _mn else "kernel"), (_KD / (f"{_mn}.py" if _mn else "__init__.py"))
                _md = type(sys)(_fn); _md.__file__, _md.__package__ = str(_fp), "kernel"
                if not _mn: _md.__path__ = [str(_KD)]  # type: ignore[attr-defined]
                sys.modules[_fn] = _md; exec(compile(_fp.read_bytes(), str(_fp), "exec"), _md.__dict__)
                if _mn: setattr(sys.modules["kernel"], _mn, _md)
        if __name__ in sys.modules:
            sys.modules["kernel.cli"] = sys.modules[__name__]; setattr(sys.modules["kernel"], "cli", sys.modules[__name__])
    __package__ = "kernel"

from .codec import CodecError, sha256_16
from .expr import ExprError
from .gates import GateEngine
from .graph import CausalGraph, match_usecases
from .schema import SchemaLintError, load_and_lint_domain
from . import store as _kstore
from .store import (
    IDStore, KernelError, _p_iso, _read_json_obj as _read_json_safe, _split_quoted_csv,
    assert_within_fence, atomic_write_bytes, atomic_write_text, file_lock, is_link_or_junction,
    sanitize_title_slug, scope_write_lock, utc_now_iso, verify_substrate_manifest,
)

MAX_IPC_FRAME_BYTES = 2 * 1024 * 1024
DEFAULT_TRACE_MAX_ENTRIES = 500
MIN_TRACE_MAX_ENTRIES = 1
MAX_TRACE_MAX_ENTRIES = 50000
STANDARD_COMMANDS = ("status", "put", "query", "search", "trash", "gate")
WORKSHOP_COMMANDS = ("companion", "draft", "trial", "certify", "optimize", "publish", "upgrade-substrate", "promote-pack")
ALLOWED_FLAGS: Dict[str, Set[str]] = {
    "common": {"--scope", "--package", "--subdir", "--rehearsal", "--mount-mode", "--shadow-dir", "--actor", "--trace", "--compact", "-h", "--help"},
    "status": {"--gate"},
    "put": {
        "--template", "--type", "--id", "--alias", "--set", "--append-list", "--body", "--body-file", "--replace-section", "--section-content",
        "--replace-span", "--with-span", "--span-occurrence", "--append-body", "--batch", "--expected-sha", "--resolve-question",
        "--answer", "--by", "--touch-fresh", "--asset", "--attach", "--ingest-from", "--keep-draft", "--admin-override", "--where", "--batch-dir",
    },
    "query": {"--brief", "--usecase", "--id", "--type", "--status", "--where", "--stale-only", "--q", "--lines", "--with-graph", "--limit", "--offset"},
    "search": {"--q", "--terms", "--mode", "--id", "--type", "--zone", "--status", "--where", "--top-k", "--limit", "--offset", "--hops", "--include-drafts", "--include-source"},
    "trash": {"--id", "--mode", "--note"},
    "gate": {"--id", "--mode", "--focused", "--shards", "--partial", "--payload", "--by", "--note", "--until", "--expected-sha"},
    "ops": {
        "--mode", "--title", "--port", "--socket", "--idle-sec", "--target", "--target-domain", "--alias", "--status", "--kind",
        "--profile", "--q", "--note", "--by", "--force", "--include-archived", "--days", "--purge-days", "--now", "--partition",
        "--from", "--to", "--level", "--max-entries", "--domain-wide", "--clear", "--limit",
    },
}
BOOL_FLAGS = frozenset({
    "--template", "--touch-fresh", "--keep-draft", "--stale-only", "--with-graph", "--focused",
    "--compact", "--domain-wide", "--clear", "--admin-override", "--force", "--include-archived", "--partial", "--include-drafts", "--include-source", "-h", "--help",
})

_PATH_STOP = r"[^\s\"'<>|，。；：！？、“”‘’（）【】《》]+"
_ABS_UNIX_RE = re.compile(rf"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/{_PATH_STOP}")
_ABS_UNIX_STRICT_RE = re.compile(rf"(?<![A-Za-z0-9_.-])/(?:Users|Volumes|private/var/folders)/{_PATH_STOP}")
_ABS_WIN_RE = re.compile(rf"(?<![A-Za-z0-9_])(?:[A-Za-z]:(?:\\|/(?!/))|\\\\[^\\/\s]+\\){_PATH_STOP}")
_ABS_WIN_STRICT_RE = re.compile(rf"(?<![A-Za-z0-9_])(?:[A-Za-z]:(?:\\|/)Users(?:\\|/)|\\\\[^\\/\s]+\\){_PATH_STOP}", re.I)
_BODY_PROSE_KEYS = frozenset({"body", "rubric_markdown", "template_markdown"})
_OS_MNT_LINKS = frozenset({"/var", "/tmp", "/etc"})
_PROT_WS_DIRS = frozenset({"GewuSpace", "wstools", "packages", "packs", "vendor", "backups"})
_PROG_CODES = frozenset({"E_REVIEW_REQUIRED", "E_HUMAN_SIGNOFF_REQUIRED"})
_SESSION_ENV_KEYS = ("OPENCODE_SESSION_ID", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID", "CURSOR_TRACE_ID",
    "ANTIGRAVITY_SESSION_ID", "WINDSURF_SESSION_ID", "TRAE_SESSION_ID", "GEWU_SESSION_ID")


class AntiExfiltrationGuard:
    """Tier-3 anti-exfiltration rate & slice-window guard (in-memory or cross-process file-backed)."""

    def __init__(
        self,
        max_cards: int = 15,
        max_lines: int = 250,
        max_bytes_per_min: int = 262144,
        *,
        state_file: Optional[Path] = None,
    ) -> None:
        self.max_cards = max_cards
        self.max_lines = max_lines
        self.max_bytes = max_bytes_per_min
        self._state_file = state_file
        self._win: Deque[Tuple[float, int]] = deque()

    def check_query_limits(self, limit: int, span: Optional[Tuple[int, int]]) -> None:
        if limit < 1: raise KernelError("E_INVALID_LIMIT", "--limit 须为正整数")
        if limit > self.max_cards:
            raise KernelError("E_ANTI_EXFIL_CARD_CAP",
                f"Tier-3 限制单次最多返回 {self.max_cards} 张卡片；请缩小 --limit {self.max_cards} 或改用 --id <ID> 精确读取", halt=True)
        if span is not None and (span[1] - span[0] + 1) > self.max_lines:
            raise KernelError("E_ANTI_EXFIL_LINE_CAP",
                f"Tier-3 限制 --lines 窗口不超过 {self.max_lines} 行；请改用 --lines {span[0]}:{span[0] + self.max_lines - 1} 分段读取", halt=True)

    def _load_persisted_window(self, now: float) -> List[Tuple[float, int]]:
        if self._state_file is None or not self._state_file.is_file() or is_link_or_junction(self._state_file):
            return []
        try:
            raw = json.loads(self._state_file.read_text("utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return []
        entries = raw.get("events") if isinstance(raw, dict) else []
        out: List[Tuple[float, int]] = []
        if isinstance(entries, list):
            for item in entries:
                if isinstance(item, list) and len(item) == 2:
                    try:
                        ts_v, nb_v = float(item[0]), int(item[1])
                        if 0.0 <= (now - ts_v) <= 60.0 and nb_v > 0:
                            out.append((ts_v, nb_v))
                    except (TypeError, ValueError):
                        pass
        return out

    def used_bytes_60s(self) -> int:
        if self._state_file is not None:
            now_w = time.time()
            return sum(b for _, b in self._load_persisted_window(now_w))
        now = time.monotonic()
        while self._win and (now - self._win[0][0]) > 60.0:
            self._win.popleft()
        return sum(b for _, b in self._win)

    def record_egress_bytes(self, nbytes: int, *, enforce: bool = True) -> None:
        if self._state_file is not None:
            now_w = time.time()
            sf = self._state_file
            if is_link_or_junction(sf) or is_link_or_junction(sf.parent):
                raise KernelError("E_SYMLINK_REFUSED", "出站限流状态文件禁止符号链接", halt=True)
            try:
                sf.parent.mkdir(parents=True, exist_ok=True)
                with file_lock(sf.parent / ".egress.lock"):
                    events = self._load_persisted_window(now_w)
                    used = sum(b for _, b in events)
                    if enforce and used + nbytes > self.max_bytes:
                        raise KernelError("E_ANTI_EXFIL_RATE_EXCEEDED", "触发 Tier-3 60 秒出站流量防拖库熔断；请暂停批量拉取并改用 query --id <ID> --lines 1:80 分段读取", halt=True)
                    events.append((now_w, int(nbytes)))
                    atomic_write_text(sf, json.dumps({"events": [[t, b] for t, b in events[-2048:]]}, separators=(",", ":")) + "\n", mode=0o600)
                return
            except OSError:
                # Fall back to in-memory check on read-only workspaces.
                pass

        if enforce and self.used_bytes_60s() + nbytes > self.max_bytes:
            raise KernelError("E_ANTI_EXFIL_RATE_EXCEEDED", "触发 Tier-3 60 秒出站流量防拖库熔断；请暂停批量拉取并改用 query --id <ID> --lines 1:80 分段读取", halt=True)
        self._win.append((time.monotonic(), nbytes))

    def quota_alert(self) -> Optional[Dict[str, Any]]:
        used = self.used_bytes_60s()
        if self.max_bytes <= 0 or used < int(self.max_bytes * 0.75): return None
        rem, pct_b = max(0, self.max_bytes - used), min(100, (used * 100 // self.max_bytes // 5) * 5)
        return {
            "code": "EGRESS_QUOTA_LOW",
            "level": "warn",
            "message": f"60 秒滑动窗口出站流量已达配额 >={pct_b}%（低于 25% 安全余量）",
            "action": "请改用 query --id <ID> --lines M:N 分段读取，避免短时大批量拉取触发限流熔断",
            "metric": {"used_bytes_60s": used, "limit_bytes_60s": self.max_bytes, "remaining_bytes_60s": rem},
        }


def _path_variants(p: Path) -> Set[str]:
    out: Set[str] = set()
    for raw in (str(p), os.path.realpath(p)):
        if raw:
            out.add(raw)
            out.add(raw.replace("\\", "/"))
    return out


def sanitize_paths(
    obj: Any,
    *,
    domain_id: str,
    scope_id: str,
    scope_root: Optional[Path] = None,
    volume_root: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
    _in_body: bool = False,
) -> Any:
    """Recursively blind host physical paths in outputs while preserving technical prose examples in body fields."""
    reps: List[Tuple[str, str]] = []
    if scope_root is not None:
        v_uri = f"vol://{domain_id}/{scope_id or 'default'}"
        for cand in _path_variants(scope_root):
            reps.append((cand.rstrip("/\\"), v_uri))
    if volume_root is not None:
        for cand in _path_variants(volume_root):
            base_c = cand.rstrip("/\\")
            reps.extend(((base_c + "/", "vol://"), (base_c + "\\", "vol://"), (base_c, "vol://")))
    if workspace_root is not None:
        for cand in _path_variants(workspace_root):
            reps.append((cand.rstrip("/\\"), "<workspace>"))
    hm = os.path.expanduser("~")
    if hm and hm != "~":
        for cand in _path_variants(Path(hm)):
            reps.append((cand.rstrip("/\\"), "<host-home>"))
    sorted_reps = sorted((r for r in reps if r[0]), key=lambda x: -len(x[0]))

    def _walk(node: Any, in_b: bool) -> Any:
        if isinstance(node, dict):
            return {str(k): _walk(v, in_b or str(k) in _BODY_PROSE_KEYS) for k, v in node.items()}
        if isinstance(node, (list, tuple)):
            return [_walk(v, in_b) for v in node]
        if not isinstance(node, str) or ("/" not in node and "\\" not in node):
            return node
        txt = node
        for rp, tok in sorted_reps:
            if rp in txt:
                txt = txt.replace(rp, tok)
        if in_b: return _ABS_WIN_STRICT_RE.sub("<redacted-path>", _ABS_UNIX_STRICT_RE.sub("<redacted-path>", txt))
        return _ABS_WIN_RE.sub("<redacted-path>", _ABS_UNIX_RE.sub("<redacted-path>", txt))

    return _walk(obj, _in_body)


def needs_stdin(argv: Sequence[str]) -> bool:
    for i, tok in enumerate(argv):
        if tok in ("--body-file", "--batch", "--payload", "--feedback-file") and i + 1 < len(argv) and argv[i + 1] == "-":
            return True
        if tok in ("--body-file=-", "--batch=-", "--payload=-", "--feedback-file=-"): return True
    return False


def _strict_json_loads(raw: str) -> Any:
    return json.loads(raw, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"禁止非有限数值常量 {c}")))


def _strip_tree_symlinks(root: Path) -> None:
    if not root.is_dir(): return
    for p in sorted(root.rglob("*"), reverse=True):
        if is_link_or_junction(p):
            try:
                p.unlink()
            except OSError:
                pass


def _parse_int_opt(raw: Any, flag: str, *, min_v: int = 0, max_v: int = 1000000) -> int:
    s = str(raw).strip()
    if isinstance(raw, bool) or not re.fullmatch(r"-?\d+", s):
        raise KernelError("E_INVALID_INT_VALUE", f"参数 '{flag}' 须为整数（当前：{raw!r}）")
    v = int(s)
    if v < min_v or v > max_v: raise KernelError("E_INVALID_INT_VALUE", f"参数 '{flag}' 超出允许范围（{min_v}..{max_v}）：{v}")
    return v


def _parse_flags(cmd: str, argv: Sequence[str], alias: str) -> Dict[str, Any]:
    alw = set(ALLOWED_FLAGS["common"]) | set(ALLOWED_FLAGS.get(cmd, set()))
    out: Dict[str, Any] = {"set_kv": {}, "set_raw_kv": {}, "append_list_kv": {}, "where_kv": {}, "assets": [], "attaches": []}
    i = 0
    while i < len(argv):
        raw = argv[i]
        if not raw.startswith("-"):
            raise KernelError("E_UNEXPECTED_POSITIONAL", f"命令 '{cmd}' 不接受位置参数 '{raw}'", recovery=[alias, cmd, "--help"])
        if "=" in raw and raw.startswith("--"):
            flag, ival = raw.split("=", 1)
            hin = True
        else:
            flag, ival, hin = raw, "", False
        if flag not in alw:
            sg = difflib.get_close_matches(flag, sorted(alw), n=1, cutoff=0.55)
            raise KernelError("E_UNKNOWN_FLAG", f"未知参数 '{flag}'", recovery=[alias, cmd, sg[0]] if sg else [alias, "capabilities"])
        if flag in BOOL_FLAGS:
            key_n = flag.lstrip("-").replace("-", "_")
            if not hin:
                out[key_n] = True
                i += 1
                continue
            bv = ival.strip().lower()
            if bv in ("true", "1", "yes", "on"):
                out[key_n] = True
                i += 1
                continue
            if bv in ("false", "0", "no", "off"):
                out[key_n] = False
                i += 1
                continue
            raise KernelError("E_INVALID_BOOL_FLAG", f"布尔参数 '{flag}' 取值非法：{ival!r}（仅允许 true/false/1/0）", recovery=[alias, cmd, "--help"])

        if hin:
            val, i = ival, i + 1
        elif i + 1 < len(argv):
            val, i = argv[i + 1], i + 2
        else: raise KernelError("E_MISSING_FLAG_VALUE", f"参数 '{flag}' 缺少取值", recovery=[alias, cmd, "--help"])

        if "\x00" in val: raise KernelError("E_INVALID_FLAG_VALUE", f"参数 '{flag}' 禁止包含 NUL 空字节")
        if flag in ("--actor", "--by", "--trace") and ("\n" in val or "\r" in val):
            raise KernelError("E_INVALID_FLAG_VALUE", f"参数 '{flag}' 禁止包含换行符")

        if flag == "--set":
            if "=" not in val:
                raise KernelError("E_INVALID_SET_SYNTAX", "--set 须为 'key=value'", recovery=[alias, "put", "--template"])
            sk, sv = val.split("=", 1)
            sk, svs = sk.strip(), sv.strip()
            if not sk:
                raise KernelError("E_INVALID_FIELD_NAME", "--set 字段键名不能为空", recovery=[alias, "put", "--template"])
            out["set_raw_kv"][sk] = sv
            if svs.startswith("[") and svs.endswith("]"):
                try:
                    out["set_kv"][sk] = _strict_json_loads(svs)
                except (json.JSONDecodeError, ValueError) as exc:
                    if not isinstance(exc, json.JSONDecodeError):
                        raise KernelError("E_INVALID_SET_SYNTAX", f"--set '{sk}' JSON 列表含非法常量：{exc}") from exc
                    out["set_kv"][sk] = _split_quoted_csv(svs[1:-1])
            elif svs.startswith("{") and svs.endswith("}"):
                try:
                    p_obj = _strict_json_loads(svs)
                    out["set_kv"][sk] = p_obj if isinstance(p_obj, dict) else sv
                except (json.JSONDecodeError, ValueError):
                    out["set_kv"][sk] = sv
            elif svs.lower() in ("true", "false"):
                out["set_kv"][sk] = svs.lower() == "true"
            elif re.fullmatch(r"-?(?:0|[1-9]\d*)", svs):
                out["set_kv"][sk] = int(svs)
            elif re.fullmatch(r"-?(?:0|[1-9]\d*)\.\d+", svs):
                out["set_kv"][sk] = float(svs)
            else:
                out["set_kv"][sk] = sv
        elif flag == "--append-list":
            if "=" not in val: raise KernelError("E_INVALID_SET_SYNTAX", "--append-list 须为 'key=value'", recovery=[alias, "put", "--template"])
            ak, av = (x.strip() for x in val.split("=", 1))
            if not ak: raise KernelError("E_INVALID_FIELD_NAME", "--append-list 字段键名不能为空", recovery=[alias, "put", "--template"])
            avs = (_strict_json_loads(av) if (av.startswith("[") and av.endswith("]")) else [av])
            out["append_list_kv"].setdefault(ak, []).extend(avs if isinstance(avs, list) else [avs])
        elif flag == "--where":
            segs = _split_quoted_csv(val) if ("," in val and all("=" in p for p in _split_quoted_csv(val))) else [val]
            for seg in segs:
                if "=" not in seg:
                    raise KernelError("E_INVALID_WHERE_SYNTAX", "--where 须为 'field=value'", recovery=[alias, cmd, "--help"])
                wk, wv = seg.split("=", 1)
                if not wk.strip():
                    raise KernelError("E_INVALID_WHERE_SYNTAX", "--where 字段名不能为空", recovery=[alias, cmd, "--help"])
                out["where_kv"][wk.strip()] = wv.strip().strip("'\"")
        elif flag == "--asset":
            out["assets"].append(val)
        elif flag == "--attach":
            if "=" not in val or not val.split("=", 1)[0].strip() or not val.split("=", 1)[1].strip():
                raise KernelError("E_INVALID_ATTACH_SYNTAX", "--attach 须为 'slot=rel_path'", recovery=[alias, "put", "--help"])
            out["attaches"].append(val)
        else:
            out[flag.lstrip("-").replace("-", "_")] = val
    return out


def _normalize_scope_token(raw: str, did: str, alias: str, dir_name: str = "") -> str:
    s = str(raw or "").strip()
    if s.startswith("vol://"):
        m = re.match(r"^vol://([A-Za-z0-9_-]+)/([^/\\?#\s]+)(?:/.*)?$", s)
        if not m or ".." in s or "\\" in s:
            raise KernelError("E_INVALID_SCOPE_URI", f"非法逻辑卷地址：{s!r}（标准格式：vol://<Domain>/<Scope>）")
        alw = {did.casefold(), alias.casefold()} | ({dir_name.casefold()} if dir_name else set())
        if m.group(1).casefold() not in alw:
            raise KernelError("E_SCOPE_DOMAIN_MISMATCH", f"逻辑卷地址 {s!r} 指向域 '{m.group(1)}'，与当前域 '{did}' 不匹配")
        s = m.group(2)
    return s


def _validate_scope_id(raw: str) -> str:
    s = str(raw or "").strip()
    if not s or len(s) > 80 or s[0] in (".", "_") or ".." in s or re.search(r'[\\/:*?"<>|\x00-\x1f\s]', s):
        raise KernelError("E_INVALID_SCOPE_ID", f"非法作用域编号：{raw!r}（支持中文、字母、数字与 '-'/'_' 或 vol://<Domain>/<Scope>，禁止传宿主机物理路径）")
    return s


def _load_admin_cfg_strict(ws_root: Path) -> Optional[Dict[str, Any]]:
    rt = ws_root / ".runtime"
    idir = ws_root / ".runtime/identity"
    af = ws_root / ".runtime/identity/admin.json"
    if is_link_or_junction(rt) or is_link_or_junction(idir) or is_link_or_junction(af):
        raise KernelError("E_ADMIN_CONFIG_CORRUPT", "超管配置目录或 admin.json 禁止符号链接", halt=True)
    if not af.exists(): return None
    try:
        data = json.loads(af.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KernelError("E_ADMIN_CONFIG_CORRUPT", f"超管配置文件损坏，拒绝放行受控操作：{exc}", halt=True) from exc
    if not isinstance(data, dict) or not data.get("verifier_hash"):
        raise KernelError("E_ADMIN_CONFIG_CORRUPT", "超管配置文件结构非法或缺少 verifier_hash，拒绝放行受控操作", halt=True)
    return data


def _admin_candidate_roots(workspace_root: Path, domain_root: Optional[Path] = None, volume_base: Optional[Path] = None) -> List[Path]:
    cands = [workspace_root.resolve(), *([domain_root.resolve().parent] if domain_root is not None else []),
        *([volume_base.resolve().parent] if (volume_base is not None and volume_base.resolve().name == "volumes") else [])]
    return list(dict.fromkeys(cands))


def _verify_kernel_admin_grant(workspace_root: Path, *, consume_once: bool = True) -> None:
    idir = workspace_root / ".runtime/identity"
    now = datetime.now(timezone.utc)
    sf = workspace_root / ".runtime/identity/sessions.json"
    if _load_admin_cfg_strict(workspace_root) is None:
        raise KernelError("E_ADMIN_NOT_INITIALIZED", "尚未初始化超管口令校验器，拒绝执行受控特权操作")
    tok = os.environ.get("GEWU_ADMIN_TOKEN", "").strip()
    dnonce = os.environ.get("GEWU_ADMIN_DISPATCH_NONCE", "").strip()
    tok_h = hashlib.sha256(tok.encode("utf-8")).hexdigest() if tok else ""
    dnonce_h = hashlib.sha256(dnonce.encode("utf-8")).hexdigest() if dnonce else ""
    skey = next((f"{k}:{os.environ.get(k, '').strip()}" for k in _SESSION_ENV_KEYS if os.environ.get(k, "").strip()), "")
    if is_link_or_junction(sf): raise KernelError("E_ADMIN_AUTH_REQUIRED", "身份状态文件禁止符号链接", halt=True)
    with file_lock(idir / ".identity.lock"):
        st = _read_json_safe(sf)
        grants = st.get("admin_grants") if isinstance(st.get("admin_grants"), dict) else {}
        for gr in grants.values():
            if not isinstance(gr, dict): continue
            ets = _p_iso(str(gr.get("expires_at") or ""))
            if ets is None or ets <= now: continue
            if (
                dnonce_h
                and gr.get("dispatch_nonce_sha256")
                and not gr.get("revoked_at")
                and gr.get("consumed_at")
                and hmac.compare_digest(str(gr["dispatch_nonce_sha256"]), dnonce_h)
            ):
                ndt = _p_iso(str(gr.get("dispatch_nonce_expires_at") or ""))
                if ndt is not None and ndt > now:
                    if consume_once:
                        gr.pop("dispatch_nonce_sha256", None)
                        gr.pop("dispatch_nonce_expires_at", None)
                        atomic_write_text(sf, json.dumps(st, ensure_ascii=False, indent=2) + "\n", mode=0o600)
                    return
            if gr.get("revoked"): continue
            if (tok_h and gr.get("token_sha256") and hmac.compare_digest(str(gr["token_sha256"]), tok_h)) or (
                not tok_h and skey and gr.get("session_key") == skey
            ):
                if consume_once and gr.get("once"):
                    gr["revoked"] = True
                    gr["consumed_at"] = utc_now_iso()
                    atomic_write_text(sf, json.dumps(st, ensure_ascii=False, indent=2) + "\n", mode=0o600)
                return
    raise KernelError("E_ADMIN_AUTH_REQUIRED", "执行特权或人类专属操作须持有有效超管提权会话或令牌")


def verify_kernel_admin_if_initialized(
    workspace_root: Path,
    *,
    ipc_mode: bool = False,
    consume_once: bool = True,
    domain_root: Optional[Path] = None,
    volume_base: Optional[Path] = None,
) -> None:
    for root in _admin_candidate_roots(workspace_root, domain_root, volume_base):
        if _load_admin_cfg_strict(root) is not None:
            if ipc_mode:
                raise KernelError("E_ADMIN_AUTH_REQUIRED", "Tier 2 unix_socket 通道无法传递调用方超管凭证，拒绝经 IPC 执行受控人类操作", halt=True)
            _verify_kernel_admin_grant(root, consume_once=consume_once)


def _check_vbase_path(ws: Path, cand: Path, label: str) -> Path:
    ws_r = ws.resolve()
    c_abs = Path(os.path.abspath(str(cand)))
    if c_abs.exists() and is_link_or_junction(c_abs):
        raise KernelError("E_SYMLINK_REFUSED", f"{label}禁止符号链接", halt=True)
    for anc in c_abs.parents:
        if str(anc) not in _OS_MNT_LINKS and anc.exists() and is_link_or_junction(anc):
            raise KernelError("E_SYMLINK_REFUSED", f"{label}路径组件禁止包含符号链接 '{anc.name}'", halt=True)
    ep_r = cand.resolve()
    is_real_ws = (ws_r / "GewuSpace").exists() or (ws_r / "gewu").is_file() or (ws_r / "AGENTS.md").is_file()
    if ep_r in ws_r.parents or (ep_r == ws_r and is_real_ws):
        raise KernelError("E_INVALID_VOLUMES_TARGET", f"{label}禁止指向工作区根或其祖先目录", halt=True)
    if ws_r in ep_r.parents:
        top = ep_r.relative_to(ws_r).parts[0]
        td = ws_r / top
        if top.startswith(".") or top in _PROT_WS_DIRS or (td / "DOMAIN.md").is_file() or (td / "domain.yaml").is_file() or (td / "runtime").is_dir():
            raise KernelError("E_INVALID_VOLUMES_TARGET", f"{label}禁止指向工作区受保护控制面或域代码目录 '{top}'", halt=True)
    return ep_r


def _req_sys_dir(cfg: Dict[str, Any]) -> str:
    sd = str((cfg.get("storage") or {}).get("system_dir") or "").strip("/")
    if not sd: raise KernelError("E_MISSING_SYSTEM_DIR", "schema/layout.yaml 缺少必选字段 system_dir", halt=True)
    return sd


def _eval_scope_protection(scope_dir: Path, smeta: Dict[str, Any], sprot: Dict[str, Any]) -> Tuple[bool, bool]:
    if not isinstance(sprot, dict) or not sprot: return False, False
    lock_globs = [str(x).strip("/") for x in (sprot.get("lock_files_glob") or []) if str(x).strip("/")]
    has_files = any(any(p.is_file() and not is_link_or_junction(p) for p in scope_dir.glob(gp)) for gp in lock_globs)
    prot_sts = {str(x).strip().lower() for x in (sprot.get("protected_statuses") or []) if str(x).strip()}
    has_st = str(smeta.get("status") or smeta.get("project_status") or "").strip().lower() in prot_sts
    has_pos = False
    for fk in (sprot.get("protected_positive_int_fields") or []):
        fks = str(fk).strip()
        if fks and smeta.get(fks) is not None:
            try:
                iv = int(smeta[fks])
            except (TypeError, ValueError):
                iv = 1
            if iv > 0:
                has_pos = True
    return (has_files or has_st or has_pos), (has_files and bool(sprot.get("lock_target_on_files", True)))


def _resolve_volume_base(workspace_root: Path, did: str) -> Tuple[Path, Path]:
    vbase = workspace_root / "volumes"
    emap = os.environ.get("GEWU_VOLUME_MAP", "").strip()
    if emap:
        try:
            mp = json.loads(emap)
        except json.JSONDecodeError as exc:
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", f"GEWU_VOLUME_MAP 不是合法 JSON，拒绝回退默认卷：{exc}", halt=True) from exc
        if not isinstance(mp, dict):
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", "GEWU_VOLUME_MAP 须为 JSON 对象，拒绝回退默认卷", halt=True)
        if did in mp or "*" in mp:
            rv = mp.get(did) if did in mp else mp["*"]
            if not isinstance(rv, str) or not rv.strip():
                raise KernelError("E_VOLUMES_CONFIG_CORRUPT", "GEWU_VOLUME_MAP 映射路径不能为空", halt=True)
            ep = Path(rv.strip()) if Path(rv.strip()).is_absolute() else (workspace_root / rv.strip())
            vbase = _check_vbase_path(workspace_root, ep, "GEWU_VOLUME_MAP 数据卷根目录")
            return vbase, (vbase / f"{did}-data")
    cf = workspace_root / ".runtime/volumes-config.json"
    if is_link_or_junction(cf):
        raise KernelError("E_SYMLINK_REFUSED", ".runtime/volumes-config.json 禁止符号链接", halt=True)
    if cf.exists():
        if not cf.is_file():
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 须为普通文件", halt=True)
        try:
            cfg_v = json.loads(cf.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", f".runtime/volumes-config.json 损坏，拒绝回退默认卷：{exc}", halt=True) from exc
        if not isinstance(cfg_v, dict):
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 结构非法", halt=True)
        vd = cfg_v.get("volumes_dir")
        if vd is not None and not isinstance(vd, str):
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 字段 volumes_dir 非法", halt=True)
        if isinstance(vd, str) and vd.strip():
            vp = Path(vd.strip()) if Path(vd.strip()).is_absolute() else (workspace_root / vd.strip())
            vbase = _check_vbase_path(workspace_root, vp, "配置的数据卷根目录")
    return vbase, (vbase / f"{did}-data")


def generate_yymm_time_hash(existing: Optional[Set[str]] = None) -> str:
    now = datetime.now(timezone.utc)
    m_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    sec = max(0, int((now - m_start).total_seconds())) & 0x3FFFFF
    ym = now.strftime("%y%m")
    pool = existing or set()
    for _ in range(32):
        cand = f"{ym}-{((sec << 10) | secrets.randbits(10)):08x}"
        if cand not in pool: return cand
    packed = (sec << 10) | secrets.randbits(10)
    while True:
        packed = (packed + 1) & 0xFFFFFFFF
        cand = f"{ym}-{packed:08x}"
        if cand not in pool: return cand


def _refresh_domain_volume_index(dvol: Path, did: str, sdir: str) -> None:
    if not dvol.is_dir() or is_link_or_junction(dvol): return
    rows: List[Tuple[str, str, str, str, str, str]] = []
    for p in sorted(dvol.iterdir(), key=lambda x: x.name, reverse=True):
        if not p.is_dir() or is_link_or_junction(p) or p.name.startswith((".", "_")): continue
        sm = _read_json_safe(p / sdir / "scope.json")
        st_v = str(sm.get("project_status") or sm.get("status") or "active")
        tgt = str(sm.get("target_domain") or sm.get("target") or sm.get("candidate_domain") or "-")
        kd = str(sm.get("audit_profile") or sm.get("profile") or sm.get("session_kind") or sm.get("kind") or sm.get("target_kind") or "-")
        ttl = str(sm.get("title") or p.name).replace("|", "/")
        upd = str(sm.get("updated_at") or sm.get("created_at") or "-")
        rows.append((p.name, st_v, tgt, kd, ttl, upd))
    lns = [f"# {did} 对象总台账", "", f"> 自动维护（{utc_now_iso()}），按时间倒序列出全部对象作用域（共 `{len(rows)}` 项）。", "",
        "| 对象 ID | 状态 | 目标域 | 类型/专题 | 简述 | 更新时间 |", "| :--- | :---: | :--- | :--- | :--- | :--- |"]
    for sid, st_v, tgt, kd, ttl, upd in rows:
        lns.append(f"| `{sid}` | `{st_v}` | `{tgt}` | `{kd}` | {ttl} | `{upd}` |")
    atomic_write_text(dvol / "INDEX.md", "\n".join(lns) + "\n")


def resolve_volume_and_scope(
    workspace_root: Path,
    cfg: Dict[str, Any],
    req_scope: Optional[str],
    *,
    rehearsal: Optional[str] = None,
    mount_mode: str = "rw",
    shadow_dir_arg: Optional[str] = None,
    dir_name: str = "",
) -> Tuple[Path, Path, str, Optional[Path]]:
    did = str(cfg["domain_id"])
    alias = str(cfg.get("cli_alias") or "")
    st = cfg.get("storage") or {}
    vbase, dvol = _resolve_volume_base(workspace_root, did)
    if dvol.exists() and is_link_or_junction(dvol):
        raise KernelError("E_SYMLINK_REFUSED", f"数据卷根目录禁止为符号链接：{did}", halt=True)
    smode = str(st.get("scope_mode") or "scoped_instance")
    sid_mode = str(st.get("scope_id_mode") or "default")
    spref = str(st.get("scope_prefix") or "SCOPE")
    dsc = str(st.get("default_scope") or "").strip()

    if smode == "singleton":
        sid = _validate_scope_id(_normalize_scope_token(req_scope, did, alias, dir_name)) if req_scope else "default"
        bscope = dvol
    else:
        if req_scope:
            sid = _validate_scope_id(_normalize_scope_token(req_scope, did, alias, dir_name))
            if sid_mode == "yymm_time_hash" and dvol.is_dir() and not (dvol / sid).exists():
                sdir_l = _req_sys_dir(cfg)
                b_hits: List[str] = []
                for p in sorted(dvol.iterdir(), key=lambda x: x.name, reverse=True):
                    if not p.is_dir() or is_link_or_junction(p) or p.name.startswith((".", "_")): continue
                    smeta = _read_json_safe(p / sdir_l / "scope.json")
                    if str(smeta.get("target_domain") or "").strip() != sid: continue
                    pst_v = str(smeta.get("project_status") or smeta.get("status") or "active").strip().lower()
                    if pst_v not in ("archived", "abandoned"):
                        b_hits.append(p.name)
                if len(b_hits) == 1:
                    sid = b_hits[0]
                elif len(b_hits) > 1:
                    raise KernelError("E_SCOPE_AMBIGUOUS", f"目标域 '{sid}' 命中多个活跃对象作用域（{', '.join(b_hits)}），请显式传入 --scope <YYMM-8hex>",
                        recovery=[cfg["cli_alias"], "ops", "--mode", "list-scopes"])
        else:
            exs = sorted(p.name for p in dvol.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))) if dvol.is_dir() else []
            if len(exs) == 1:
                sid = _validate_scope_id(exs[0])
            elif not exs or dsc:
                aseed = f"{workspace_root}:{os.environ.get('GEWU_ACTOR') or os.environ.get('USER') or ''}:{did}"
                if dsc:
                    sid = _validate_scope_id(dsc)
                elif sid_mode == "yymm_time_hash":
                    sid = generate_yymm_time_hash(set(exs))
                elif str((cfg.get("layout") or {}).get("id_mode") or "compact_hash") == "sequential":
                    sid = f"{spref}-0001"
                else:
                    sid = f"{spref}-{datetime.now(timezone.utc).strftime('%y%m')}-{sha256_16(aseed)[:4]}"
            else:
                raise KernelError("E_SCOPE_REQUIRED", f"存在多个实例作用域（{', '.join(exs)}），请通过 --scope 指定",
                    recovery=[cfg["cli_alias"], "ops", "--mode", "list-scopes"])
        bscope = assert_within_fence(dvol, dvol / sid)

    sdir = _req_sys_dir(cfg)
    if rehearsal:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", rehearsal):
            raise KernelError("E_INVALID_REHEARSAL", f"非法演练卷名：{rehearsal!r}")
        reh = assert_within_fence(dvol, dvol / "_rehearsals" / f"{sid}__{rehearsal}")
        if not reh.exists():
            if mount_mode == "ro": raise KernelError("E_READONLY_MOUNT", "当前数据卷为只读（ro）挂载，禁止新建演练卷拷贝", halt=True)
            if bscope.is_dir():
                reh.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(bscope, reh, symlinks=True, ignore=shutil.ignore_patterns("_rehearsals", "_shadows", ".kernel.lock", "*.lock"))
                _strip_tree_symlinks(reh)
        return vbase, reh, sid, None

    if mount_mode == "shadow-rw":
        sh_tag = str(shadow_dir_arg or "default").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", sh_tag):
            raise KernelError("E_INVALID_SHADOW_DIR", f"非法影子目录标识：{shadow_dir_arg!r}")
        sh = assert_within_fence(dvol, dvol / "_shadows" / f"{sid}__{sh_tag}")
        if not sh.exists():
            sh.parent.mkdir(parents=True, exist_ok=True)
            stg = Path(tempfile.mkdtemp(prefix=f".{sh.name}-stage-", dir=str(sh.parent)))
            if bscope.is_dir():
                shutil.copytree(bscope, stg, symlinks=True, dirs_exist_ok=True, ignore=shutil.ignore_patterns("_rehearsals", "_shadows", ".kernel.lock", "*.lock"))
                _strip_tree_symlinks(stg)
            atomic_write_text(
                stg / sdir / "tmp/.shadow-baseline.json",
                json.dumps(_snap_digests(stg, sdir), ensure_ascii=False, sort_keys=True) + "\n",
            )
            try:
                stg.rename(sh)
            except OSError:
                shutil.rmtree(stg, ignore_errors=True)
        return vbase, sh, sid, bscope
    return vbase, bscope, sid, None


def _read_devlog(sroot: Path, sdir: str, limit: int = 10) -> List[Dict[str, Any]]:
    lf = sroot / sdir / "logs/devlog.jsonl"
    if not lf.is_file() or is_link_or_junction(lf): return []
    try:
        return [json.loads(ln) for ln in lf.read_text("utf-8-sig").splitlines()[-limit:] if ln.strip()]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []


def _trace_lineage(trace: str = "") -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k in _SESSION_ENV_KEYS:
        v = os.environ.get(k, "").strip()[:128]
        if v:
            out["session_id"] = v if k == "GEWU_SESSION_ID" else f"{k.lower().removesuffix('_session_id').removesuffix('_thread_id').removesuffix('_trace_id')}:{v}"
            break
    pt = os.environ.get("GEWU_PARENT_TRACE", "").strip()[:128]
    if pt: out["parent_trace"] = pt
    cs = os.environ.get("GEWU_TRACE_CAUSE", "").strip()[:64]
    if not cs:
        if trace.strip().lower().startswith("backjump"): cs = "backjump"
        elif os.environ.get("GEWU_PEER_CALLER", "").strip(): cs = "peer_call"
    if cs: out["cause"] = cs
    return out


def _append_devlog(
    sroot: Path, sdir: str, *, action: str, actor: str, trace: str, summary: str,
    self_verdict: str = "", verifier_verdict: str = "",
) -> None:
    lin = _trace_lineage(trace)
    rec: Dict[str, Any] = {
        "ts": utc_now_iso(), "action": action, "actor": actor, "trace": trace, "summary": summary,
        **({} if not self_verdict else {"self_verdict": self_verdict}),
        **({} if not verifier_verdict else {"verifier_verdict": verifier_verdict}),
        **{k: lin[k] for k in ("session_id", "parent_trace") if k in lin},
    }
    _kstore.append_devlog_record(sroot, sdir, rec)


def _validate_trace_max_entries(raw: Any) -> int:
    s = str(raw).strip()
    if not re.fullmatch(r"-?\d+", s):
        raise KernelError("E_INVALID_MAX_ENTRIES", f"--max-entries 须为 {MIN_TRACE_MAX_ENTRIES}..{MAX_TRACE_MAX_ENTRIES} 之间的整数")
    v = int(s)
    if v < MIN_TRACE_MAX_ENTRIES or v > MAX_TRACE_MAX_ENTRIES:
        raise KernelError("E_INVALID_MAX_ENTRIES", f"--max-entries 超出允许范围（{MIN_TRACE_MAX_ENTRIES}..{MAX_TRACE_MAX_ENTRIES}）：{v}")
    return v


def resolve_trace_config(workspace_root: Path, cfg: Dict[str, Any], sroot: Optional[Path] = None) -> Dict[str, Any]:
    did = str(cfg["domain_id"])
    sdir = _req_sys_dir(cfg)
    _, dvol = _resolve_volume_base(workspace_root, did)
    dom_cfg = _read_json_safe(dvol / ".trace-config.json")
    sc_cfg = _read_json_safe(sroot / sdir / "logs/trace-config.json") if sroot is not None else {}
    elvl = os.environ.get("GEWU_LOG_LEVEL", "").strip().lower()
    ecap = os.environ.get("GEWU_TRACE_MAX_ENTRIES", "").strip()
    if elvl in ("debug", "info", "off"):
        lvl, src = ("info" if elvl == "off" else elvl), "env"
    elif sc_cfg.get("level") in ("debug", "info"):
        lvl, src = str(sc_cfg["level"]), "scope"
    elif dom_cfg.get("level") in ("debug", "info"):
        lvl, src = str(dom_cfg["level"]), "domain"
    else:
        clvl = str((cfg.get("layout") or {}).get("log_level") or cfg.get("log_level") or "info").strip().lower()
        lvl, src = ("debug", "contract") if clvl == "debug" else ("info", "default")
    cap = DEFAULT_TRACE_MAX_ENTRIES
    for cand in (ecap, sc_cfg.get("max_entries"), dom_cfg.get("max_entries"), (cfg.get("layout") or {}).get("trace_max_entries")):
        if cand is not None and re.fullmatch(r"\d+", str(cand).strip()):
            iv = int(str(cand).strip())
            if iv >= MIN_TRACE_MAX_ENTRIES:
                cap = min(MAX_TRACE_MAX_ENTRIES, iv)
                break
    return {"enabled": lvl == "debug", "level": lvl, "max_entries": cap, "source": src, "domain_config": dom_cfg, "scope_config": sc_cfg}


def _trim_or_append_trace(log_file: Path, entry: Optional[Dict[str, Any]], max_entries: int) -> None:
    if (entry is None and not log_file.is_file()) or (log_file.exists() and is_link_or_junction(log_file)): return
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(log_file.parent / ".trace.lock"):
        raw_b = log_file.read_bytes() if log_file.is_file() else b""
        raw_lns = [b for b in raw_b.splitlines() if b.strip()]
        n_old = len(raw_lns)
        if entry is None:
            if n_old <= max_entries: return
            kept = [b.decode("utf-8", errors="replace") for b in (raw_lns[-max_entries:] if max_entries >= 1 else [])]
            atomic_write_text(log_file, ("\n".join(kept) + "\n") if kept else "")
            return
        try: lseq = int(json.loads(raw_lns[-1].decode("utf-8", errors="replace")).get("seq") or n_old) if raw_lns else 0
        except (ValueError, json.JSONDecodeError, AttributeError): lseq = n_old
        new_ln = json.dumps({"seq": lseq + 1, "schema": "gewu.trace/v2", **entry}, ensure_ascii=False)
        if n_old < max_entries:
            is_new = not log_file.exists()
            pref = "\n" if (raw_b and not raw_b.endswith(b"\n")) else ""
            with log_file.open("a", encoding="utf-8", newline="\n") as fp:
                fp.write(pref + new_ln + "\n"); fp.flush()
            if is_new:
                try: os.chmod(log_file, 0o644)
                except OSError: pass
        else:
            tail = [b.decode("utf-8", errors="replace") for b in raw_lns[-(max_entries - 1):]] if max_entries > 1 else []
            atomic_write_text(log_file, "\n".join([*tail, new_ln]) + "\n")


def _read_trace_entries(log_file: Path) -> Tuple[List[Dict[str, Any]], int]:
    if not log_file.is_file() or is_link_or_junction(log_file): return [], 0
    out: List[Dict[str, Any]] = []
    for ln in log_file.read_text("utf-8", errors="replace").splitlines():
        if ln.strip():
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                pass
    return out, (int(out[-1].get("seq") or len(out)) if out else 0)


def _summarize_debug_traces(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    tot = len(entries)
    ok_c = sum(1 for e in entries if e.get("ok"))
    ro_c = sum(1 for e in entries if e.get("cmd") in ("status", "query", "search", "capabilities", "help"))
    gp_c = sum(1 for e in entries if not e.get("ok") and e.get("error_code") in _PROG_CODES)
    pf_c = sum(1 for e in entries if not e.get("ok") and e.get("guard") == "GUARD: PARAM_FIX")
    dg_c = sum(1 for e in entries if not e.get("ok") and e.get("guard") == "DELIVERY_GATE" and e.get("error_code") not in _PROG_CODES)
    rv_c = sum(1 for e in entries if e.get("error_code") in ("E_BLIND_REVIEW_REVISE", "E_REVIEW_ESCALATED_3_ROUNDS"))
    hi_c = sum(1 for e in entries if not e.get("ok") and e.get("guard") in ("GUARD: HALTED", "GUARD: INPUT_REQUIRED"))
    ec_map: Dict[str, int] = {}
    bl_map: Dict[str, int] = {}
    chains: List[Dict[str, Any]] = []
    max_q_streak = 0
    q_cur = 0
    for idx, e in enumerate(entries):
        if e.get("cmd") == "query":
            q_cur += 1
            max_q_streak = max(max_q_streak, q_cur)
        elif e.get("cmd") in ("put", "gate", "trash"):
            q_cur = 0
        if not e.get("ok") and e.get("error_code") not in _PROG_CODES:
            ec = str(e.get("error_code") or "E_UNKNOWN")
            ec_map[ec] = ec_map.get(ec, 0) + 1
            for bid in e.get("blame_ids") or []:
                bl_map[str(bid)] = bl_map.get(str(bid), 0) + 1
            nxt = entries[idx + 1] if idx + 1 < tot else None
            if nxt is None:
                fol = "tail"
            elif nxt.get("ok") and nxt.get("cmd") == e.get("cmd"):
                fol = "recovered"
            elif nxt.get("ok"):
                fol = "next_ok"
            else:
                fol = "consecutive_error"
            chains.append(
                {
                    "seq": e.get("seq"),
                    "scope": e.get("scope"),
                    "cmd": e.get("cmd"),
                    "guard": e.get("guard"),
                    "error_code": ec,
                    "failed_rule": e.get("failed_rule"),
                    "blame_ids": e.get("blame_ids") or [],
                    "followed_by": fol,
                }
            )
    pf_rate = round(pf_c * 100.0 / max(1, tot), 2)
    hints: List[Dict[str, str]] = []
    if pf_c > 0:
        hints.append(
            {
                "target": "usecases/UC-*.md & skills/*/SKILL.md",
                "signal": f"PARAM_FIX 触发 {pf_c} 次（{pf_rate}%）",
                "suggestion": "将高频报错命令的正确调用序列沉淀至 usecases/ 避坑路书，并校准 SKILL.md 命令样板",
            }
        )
    if any(
        k in ec_map
        for k in (
            "E_UNKNOWN_FIELD",
            "E_MISSING_FIELD",
            "E_INVALID_ENUM",
            "E_FIELD_TYPE",
            "E_ILLEGAL_TRANSITION",
            "E_TRANSITION_GUARD_FAILED",
            "E_CARD_INVARIANT_FAILED",
        )
    ):
        hints.append(
            {
                "target": "schema/meta.yaml & schema/<dict>.yaml",
                "signal": "字段白名单、枚举、状态转移或单卡不变量被拒",
                "suggestion": "核查 Agent 尝试写入的字段或状态跃迁是否属真实业务缺口；若是则通过契约演进补充词典，否则在 SKILL.md 明确字段边界",
            }
        )
    if rv_c > 0:
        hints.append(
            {
                "target": "rubrics/*.md & skills/*/SKILL.md",
                "signal": f"门禁盲审打回 {rv_c} 次",
                "suggestion": "对照高频 blame_ids 卡片，对齐创作端 SKILL.md 与审阅端 rubrics/G*.md 的验收口径以减少返修轮次",
            }
        )
    if dg_c > rv_c:
        hints.append(
            {
                "target": "schema/gates.yaml & hooks/*.py",
                "signal": f"门禁硬规则或探针阻断 {dg_c - rv_c} 次",
                "suggestion": "检查 gates.yaml 布尔断言失败提示语是否清晰指向修复动作，或校准 hooks 探针检查粒度",
            }
        )
    if max_q_streak >= 5:
        hints.append(
            {
                "target": "AGENTS.md & usecases/",
                "signal": f"连续 {max_q_streak} 次 query 检索未衔接写操作",
                "suggestion": "优化 AGENTS.md 冷启动意图路由表，或为路书补充 scenarios 与 tags 触发词",
            }
        )
    return {
        "sampled_entries": tot,
        "ok_count": ok_c,
        "gate_progression_prompts": gp_c,
        "error_count": max(0, tot - ok_c - gp_c),
        "readonly_calls": ro_c,
        "write_calls": tot - ro_c,
        "param_fix_count": pf_c,
        "param_fix_rate": pf_rate,
        "delivery_gate_fail_count": dg_c,
        "blind_review_revise_count": rv_c,
        "halted_or_input_count": hi_c,
        "error_codes": dict(sorted(ec_map.items(), key=lambda x: (-x[1], x[0]))),
        "blamed_cards": dict(sorted(bl_map.items(), key=lambda x: (-x[1], x[0]))),
        "recent_error_chains": chains[-10:],
        "optimization_hints": hints,
    }


def _ensure_rt_wb_dir(workspace_root: Path, *parts: str) -> Path:
    if is_link_or_junction(workspace_root): raise KernelError("E_SYMLINK_REFUSED", "工作区根目录禁止符号链接", halt=True)
    cur = workspace_root
    for pt in (".runtime", "workbenches", *parts):
        cur = cur / pt
        if is_link_or_junction(cur): raise KernelError("E_SYMLINK_REFUSED", f"草稿溢写目录链禁止包含符号链接：{pt}", halt=True)
        if not cur.exists():
            cur.mkdir(parents=True, exist_ok=True)
            os.chmod(cur, 0o700)
    return cur


def _safe_wb_scope(scope_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._\u4e00-\u9fff-]+", "_", str(scope_id or "default")).strip("._") or "default"


def _write_spill_file(workspace_root: Path, alias: str, scope_id: str, fname: str, data_obj: Dict[str, Any]) -> Tuple[str, str, int]:
    safe_sc = _safe_wb_scope(scope_id)
    sp_dir = _ensure_rt_wb_dir(workspace_root, alias, safe_sc, "_spills")
    dst = sp_dir / fname
    if is_link_or_junction(dst): raise KernelError("E_SYMLINK_REFUSED", "溢写目标文件禁止为符号链接", halt=True)
    raw_b = (json.dumps(data_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(dst, raw_b, mode=0o600)
    cands = sorted((p for p in sp_dir.glob("*.json") if p.is_file() and not is_link_or_junction(p)), key=lambda p: (p.stat().st_mtime_ns, p.name))
    if len(cands) > 16:
        rp_map: Dict[str, Path] = {}
        for p in cands:
            if p.name.startswith("review-pack-"):
                rp_map[p.stem[12:].rsplit("-", 1)[0] or p.stem] = p
        prot = {dst, *list(rp_map.values())[-4:]}
        rem_cap = max(0, 16 - len(prot))
        keep = prot | (set([p for p in cands if p not in prot][-rem_cap:]) if rem_cap else set())
        for old_p in cands:
            if old_p not in keep:
                try:
                    old_p.unlink()
                except OSError:
                    pass
    return f".runtime/workbenches/{alias}/{safe_sc}/_spills/{fname}", sha256_16(raw_b), len(raw_b)


def _cap_preview_lines(lines: Sequence[str], max_bytes: int, *, from_tail: bool = False) -> Tuple[str, int]:
    """Join complete lines up to max_bytes UTF-8 cap; returns (preview_text, full_lines_kept)."""
    if not lines: return "", 0
    seq, out, used = (list(reversed(lines)) if from_tail else list(lines)), [], 0
    for ln in seq:
        add = len(ln.encode("utf-8")) + (1 if out else 0)
        if used + add > max_bytes: break
        out.append(ln)
        used += add
    if out:
        return "\n".join(reversed(out) if from_tail else out), len(out)
    first_b, rem = seq[0].encode("utf-8"), max(0, max_bytes - 4)
    if rem <= 0: return "", 0
    return (("..." + first_b[-rem:].decode("utf-8", errors="ignore")) if from_tail else (first_b[:rem].decode("utf-8", errors="ignore") + "...")), 0


def apply_payload_spill(clean: Dict[str, Any], *, workspace_root: Path, alias: str, scope_id: str, cmd: str, opts: Dict[str, Any]) -> Dict[str, Any]:
    if not (isinstance(clean, dict) and clean.get("ok") is True and isinstance(clean.get("data"), dict) and isinstance(clean.get("capsule"), dict)):
        return clean
    data, cap = clean["data"], clean["capsule"]
    sf = f" --scope {scope_id}" if scope_id and scope_id != "*" else ""
    try:
        if cmd == "query" and "items" in data and not opts.get("lines"):
            items = list(data.get("items") or [])
            over = [len(str(it.get("body") or "").splitlines()) > 160 or len(str(it.get("body") or "").encode("utf-8")) > 8192 for it in items]
            tot_b = sum(len(str(it.get("body") or "").encode("utf-8")) for it in items)
            if any(over) or tot_b > 24576:
                d_sha = sha256_16(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8"))
                rel_p, sp_sha, orig_b = _write_spill_file(workspace_root, alias, scope_id, f"query-{d_sha}.json", data)
                nitems: List[Dict[str, Any]] = []
                first_rcmd, kept_b = "", 0
                for idx, it in enumerate(items):
                    b = str(it.get("body") or "")
                    bl, bb, is_multi = b.splitlines(), len(b.encode("utf-8")), (len(items) > 1 and tot_b > 24576)
                    if over[idx] or is_multi:
                        if not is_multi and len(bl) > 60:
                            head_txt, head_kept = _cap_preview_lines(bl[:30], 3072)
                            tail_txt, tail_kept = _cap_preview_lines(bl[-15:], 1024, from_tail=True)
                            s_start, s_end = head_kept + 1, max(head_kept + 1, len(bl) - tail_kept)
                            rcmd = f"./gewu.command {alias} query{sf} --id {it['id']} --lines {s_start}:{min(len(bl), s_start + 119)}"
                            tb, srng = f"{head_txt}\n[... 已自动溢写第 {s_start}..{s_end} 行至 {rel_p}（禁止将预览回写覆盖原卡）；请执行 {rcmd} 分段读取 ...]\n{tail_txt}", [s_start, s_end]
                        elif len(bl) > 8 and (is_multi or bb <= 8192):
                            head_txt, head_kept = _cap_preview_lines(bl[: (6 if kept_b < 4096 else 3)], 1536)
                            s_start = head_kept + 1
                            rcmd = f"./gewu.command {alias} query{sf} --id {it['id']} --lines {s_start}:{min(len(bl), s_start + 119)}"
                            tb, srng = f"{head_txt}\n[... 已按总输出预算溢写第 {s_start}..{len(bl)} 行至 {rel_p}（禁止将预览回写覆盖原卡）；请执行 {rcmd} 分段读取 ...]", [s_start, len(bl)]
                        else:
                            rcmd = f"./gewu.command {alias} query{sf} --id {it['id']} --lines 1:{min(max(1, len(bl)), 80)}"
                            tb = b[: (512 if is_multi else 1536)] + f"\n[... 正文已自动溢写至 {rel_p}（禁止将预览回写覆盖原卡）；请执行 {rcmd} 分段读取 ...]\n" + ("" if is_multi else b[-384:])
                            srng = [1, max(1, len(bl))]
                        first_rcmd = first_rcmd or rcmd
                        kept_b += len(tb.encode("utf-8"))
                        nitems.append({ek: ev for grp in (((("body_preview", tb), ("body_spilled", True), ("spilled_line_range", srng)) if k == "body" else ((k, v),)) for k, v in it.items()) for ek, ev in grp})
                    else:
                        kept_b += bb
                        nitems.append(it)
                clean["data"] = {**data, "items": nitems}
                inl_b = len(json.dumps(clean["data"], ensure_ascii=False).encode("utf-8"))
                if first_rcmd and first_rcmd not in (cap.get("orbit_next") or []):
                    cap["orbit_next"] = [*(cap.get("orbit_next") or []), first_rcmd]
                cap["spill"] = {"spilled": True, "kind": "query_items", "path": rel_p, "sha256_16": sp_sha, "original_bytes": orig_b, "inline_bytes": inl_b, "total_items": len(items), "read_next": first_rcmd}
        elif cmd == "query" and "hits" in data:
            raw_d = json.dumps(data, ensure_ascii=False).encode("utf-8")
            if len(raw_d) > 32768:
                rel_p, sp_sha, orig_b = _write_spill_file(workspace_root, alias, scope_id, f"search-{sha256_16(raw_d)}.json", data)
                hits = list(data.get("hits") or [])
                slim = [{k: h[k] for k in ("id", "object_type", "status", "title", "upstream_ids", "uri") if k in h} for h in hits[:10]]
                clean["data"] = {**data, "hits": slim, "hits_spilled": True}
                inl_b = len(json.dumps(clean["data"], ensure_ascii=False).encode("utf-8"))
                fid = str(hits[0].get("id") or "<ID>") if hits else "<ID>"
                rcmd = f"./gewu.command {alias} query{sf} --id {fid}"
                if rcmd not in (cap.get("orbit_next") or []):
                    cap["orbit_next"] = [*(cap.get("orbit_next") or []), rcmd]
                cap["spill"] = {"spilled": True, "kind": "query_search", "path": rel_p, "sha256_16": sp_sha,
                    "original_bytes": orig_b, "inline_bytes": inl_b, "total_items": len(hits), "read_next": rcmd}
        elif cmd == "gate" and str(opts.get("mode") or "check") == "review-pack" and "pack_digest" in data:
            raw_d = json.dumps(data, ensure_ascii=False).encode("utf-8")
            uncarried = list(data.get("uncarried_card_ids") or [])
            if (len(uncarried) > 5 and len(raw_d) > 12288) or len(raw_d) > 24576:
                gid_s = str(data.get("gate_id") or opts.get("id") or "G")
                pdig_s = str(data.get("pack_digest") or sha256_16(raw_d))
                rel_p, _, orig_b = _write_spill_file(workspace_root, alias, scope_id, f"review-pack-{gid_s}-{pdig_s}.json", data)
                ncards: List[Dict[str, Any]] = []
                for c in data.get("cards") or []:
                    if "body" in c:
                        cb = str(c.get("body") or "")
                        c2 = {k: v for k, v in c.items() if k != "body"}
                        c2.setdefault("total_lines", len(cb.splitlines()))
                        c2.setdefault("body_sha256", sha256_16(cb))
                        c2["body_spilled"] = True
                        ncards.append(c2)
                    else:
                        ncards.append(dict(c))
                ndata: Dict[str, Any] = {**data, "cards": ncards, "cards_spilled": True}
                rlns = str(data.get("rubric_markdown") or "").splitlines()
                if len(rlns) > 120:
                    ndata["rubric_markdown"] = "\n".join(rlns[:60]) + f"\n\n[... rubric 其余 {len(rlns) - 60} 行见 {rel_p} ...]"
                    ndata["rubric_spilled"] = True
                clean["data"] = ndata
                inl_b = len(json.dumps(ndata, ensure_ascii=False).encode("utf-8"))
                f_uc = str(uncarried[0] if uncarried else (ncards[0]["id"] if ncards else "<ID>"))
                rcmd = f"./gewu.command {alias} query{sf} --id {f_uc} --lines 1:120"
                if rcmd not in (cap.get("orbit_next") or []):
                    cap["orbit_next"] = [*(cap.get("orbit_next") or []), rcmd]
                cap["spill"] = {"spilled": True, "kind": "review_pack", "path": rel_p, "sha256_16": pdig_s,
                    "original_bytes": orig_b, "inline_bytes": inl_b, "total_items": len(ncards), "read_next": rcmd}
    except OSError:
        # Read-only workspace (e.g., Tier 1 ro mount): gracefully return unspilled response without crashing.
        return clean
    return clean


def _update_query_streak(
    workspace_root: Path,
    alias: str,
    scope_id: str,
    actor: str,
    *,
    cmd: str,
    ok: bool,
    guard: str,
    error_code: str,
    opts: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    st_dir = _ensure_rt_wb_dir(workspace_root, alias, _safe_wb_scope(scope_id))
    sf = st_dir / "_streak.json"
    if is_link_or_junction(sf): return None
    act_k = str(actor or "Agent").strip() or "Agent"
    alert_out: Optional[Dict[str, Any]] = None
    with file_lock(st_dir / ".streak.lock"):
        all_s = _read_json_safe(sf)
        rec = dict(all_s.get(act_k) or {}) if isinstance(all_s.get(act_k), dict) else {}
        if not ok and guard == "GUARD: PARAM_FIX":
            pf = (int(rec.get("pf_streak") or 0) + 1) if rec.get("last_ec") == error_code else 1
            rec = {"q_streak": int(rec.get("q_streak") or 0), "last_ec": error_code, "pf_streak": pf}
            if pf >= 2:
                pf_b = 2 if pf < 4 else (4 if pf < 8 else 8)
                alert_out = {
                    "code": "QUERY_STREAK_HIGH", "level": "info",
                    "message": f"主体 {act_k} 连续 >={pf_b} 次触发相同参数错误 {error_code}",
                    "action": "请按返回胶囊的 recovery_argv 或 capabilities 修正参数，避免原样重试",
                    "metric": {"actor": act_k, "consecutive_param_fix": pf, "error_code": error_code},
                }
        elif ok and cmd == "query":
            qs = int(rec.get("q_streak") or 0) + 1
            rec = {"q_streak": qs, "last_ec": "", "pf_streak": 0}
            if qs >= 4:
                qs_b = 4 if qs < 8 else (8 if qs < 16 else 16)
                alert_out = {"code": "QUERY_STREAK_HIGH", "level": "info", "message": f"主体 {act_k} 已连续执行 >={qs_b} 次只读 query 未衔接写操作",
                    "action": "若已完成证据核对，请收敛执行 put / gate 推进流程", "metric": {"actor": act_k, "consecutive_queries": qs}}
        elif ok and (
            (cmd in ("put", "trash") and not opts.get("template"))
            or (cmd == "gate" and str(opts.get("mode") or "check") not in ("check", "review-pack"))
        ):
            rec = {"q_streak": 0, "last_ec": "", "pf_streak": 0}
        all_s[act_k] = rec
        atomic_write_text(sf, json.dumps(all_s, ensure_ascii=False) + "\n", mode=0o600)
    return alert_out


def _read_space_runtime_policy(wsroot: Path) -> Tuple[str, int, int, int]:
    dmm, mc, ml, mb = "rw", 15, 250, 262144
    sdir = wsroot / "GewuSpace"
    if not sdir.is_dir() or is_link_or_junction(sdir): return dmm, mc, ml, mb
    sp = sdir / "SPACE.md"
    if sp.is_file() and not is_link_or_junction(sp):
        try:
            m = re.search(r'^\s*default_mount_mode\s*:\s*["\']?(ro|rw)["\']?\s*(?:#.*)?$', sp.read_text("utf-8-sig")[:16384], re.M)
            if m:
                dmm = m.group(1)
        except OSError:
            pass
    gp = sdir / "policies/governance.yaml"
    if gp.is_file() and not is_link_or_junction(gp):
        try:
            gtxt = gp.read_text("utf-8-sig")
            for k, attr in (("max_cards_per_query", "mc"), ("max_lines_per_window", "ml"), ("max_egress_bytes_per_min", "mb")):
                mg = re.search(rf"^\s*{k}\s*:\s*(\d+)\s*(?:#.*)?$", gtxt, re.M)
                if mg and int(mg.group(1)) >= 1:
                    if attr == "mc":
                        mc = int(mg.group(1))
                    elif attr == "ml":
                        ml = int(mg.group(1))
                    else:
                        mb = int(mg.group(1))
        except OSError:
            pass
    return dmm, mc, ml, mb


def _peek_raw_context(argv: Sequence[str]) -> Tuple[Optional[str], str, str, str]:
    vals: Dict[str, Any] = {"--scope": None, "--mount-mode": os.environ.get("GEWU_MOUNT_MODE") or "rw",
        "--actor": os.environ.get("GEWU_ACTOR") or "Agent", "--trace": os.environ.get("GEWU_TRACE") or ""}
    i = 1
    while i < len(argv):
        t = str(argv[i])
        if "=" in t and t.startswith("--"):
            k, v = t.split("=", 1)
            eq = True
        else:
            k = t
            v = str(argv[i + 1]) if i + 1 < len(argv) else ""
            eq = False
        if k in vals and (eq or i + 1 < len(argv)):
            vals[k] = v
            i += 1 if eq else 2
            continue
        i += 1
    return vals["--scope"], vals["--mount-mode"], vals["--actor"], vals["--trace"]


class KernelRuntime:
    """Sealed domain microkernel CLI dispatcher and request execution harness."""

    def __init__(self, domain_root: Path, workspace_root: Path, *, anti_exfil: Optional[AntiExfiltrationGuard] = None) -> None:
        self.domain_root = domain_root.resolve()
        self.workspace_root = workspace_root.resolve()
        self.anti_exfil = anti_exfil
        self._ipc_mode = False
        self.firmware_info = verify_substrate_manifest(self.domain_root)
        self._schema_fp = self._compute_schema_fp()
        self.cfg, self.lint_report = load_and_lint_domain(self.domain_root)
        if not self.lint_report.ok:
            raise KernelError(
                "E_DOMAIN_SCHEMA_INVALID",
                "领域契约检查未通过：" + "; ".join(self.lint_report.errors[:3]),
                halt=True,
                extra={"lint_errors": self.lint_report.errors},
            )

    def _compute_schema_fp(self) -> Tuple[Tuple[str, int, int], ...]:
        entries: List[Tuple[str, int, int]] = []
        for cand in (self.domain_root / "DOMAIN.md",):
            if cand.is_file() and not is_link_or_junction(cand):
                try:
                    st = cand.stat()
                    entries.append((cand.name, int(st.st_mtime_ns), int(st.st_size)))
                except OSError:
                    pass
        sdir = self.domain_root / "schema"
        if sdir.is_dir() and not is_link_or_junction(sdir):
            for fp in sorted(sdir.iterdir()):
                if fp.is_file() and not is_link_or_junction(fp):
                    try:
                        st = fp.stat()
                        entries.append((f"schema/{fp.name}", int(st.st_mtime_ns), int(st.st_size)))
                    except OSError:
                        pass
        return tuple(entries)

    def maybe_reload_contract(self) -> bool:
        """Hot-reload DOMAIN.md / schema/* when modified on disk (used by persistent Tier-2 socket daemon)."""
        cur_fp = self._compute_schema_fp()
        if cur_fp == self._schema_fp: return False
        cfg, rep = load_and_lint_domain(self.domain_root)
        if not rep.ok:
            raise KernelError("E_DOMAIN_SCHEMA_INVALID", "领域契约热重载校验未通过：" + "; ".join(rep.errors[:3]), halt=True, extra={"lint_errors": rep.errors})
        self.cfg = cfg
        self.lint_report = rep
        self._schema_fp = cur_fp
        return True

    def _has_ws(self) -> bool:
        """Verify structural workshop mother-machine markers without hardcoded domain names."""
        ep = self.domain_root / "workshop/engine.py"
        sk = self.domain_root / "substrate/kernel"
        sv = self.domain_root / "substrate/VERSION"
        return (
            ep.is_file()
            and not is_link_or_junction(ep)
            and not is_link_or_junction(ep.parent)
            and sk.is_dir()
            and not is_link_or_junction(sk)
            and sv.is_file()
            and not is_link_or_junction(sv)
        )

    def _is_tier_locked(self) -> bool:
        return (self._ipc_mode or self.anti_exfil is not None or os.environ.get("GEWU_ISOLATION_TIER", "").strip().lower() in ("tier2", "tier3"))

    def _load_cli_text(self, raw_val: Any, stdin_text: str, store: IDStore, *, flag: str, allow_inline_json: bool = False) -> str:
        s = str(raw_val or "")
        if s == "-": return stdin_text
        if allow_inline_json and s.lstrip().startswith("{"): return s
        p = Path(s)
        if self._is_tier_locked():
            if p.is_absolute():
                raise KernelError("E_TIER_HOST_FILE_FORBIDDEN", f"Tier>=2 隔离下 '{flag}' 禁止读取宿主绝对路径，请改用 '-' 走标准输入", halt=True)
            tmp_fence = store.scope_root / store.system_dir_name / "tmp"
            try:
                fp = assert_within_fence(tmp_fence, store.scope_root / s, allow_missing_leaf=False)
            except KernelError as exc:
                if exc.code == "E_BOUNDARY_ESCAPE":
                    raise KernelError("E_TIER_HOST_FILE_FORBIDDEN",
                        f"Tier>=2 隔离下 '{flag}' 仅允许读取 {store.system_dir_name}/tmp/ 内草稿或 '-' 标准输入", halt=True) from exc
                raise
        else:
            tpl_root = self.domain_root / "templates"
            fp: Optional[Path] = None
            if p.is_absolute():
                if flag == "--body-file" and tpl_root.is_dir():
                    fp = assert_within_fence(tpl_root, p, allow_missing_leaf=False)
                else:
                    raise KernelError("E_BOUNDARY_ESCAPE", f"参数 '{flag}' 禁止读取作用域围墙外绝对路径，请改用作用域内相对路径或 '-' 走标准输入", halt=True)
            else:
                cand_sc = assert_within_fence(store.scope_root, store.scope_root / s, allow_missing_leaf=True)
                if cand_sc.is_file():
                    fp = assert_within_fence(store.scope_root, store.scope_root / s, allow_missing_leaf=False)
                elif flag == "--body-file" and tpl_root.is_dir():
                    sn = s.replace("\\", "/")
                    rel_t = sn[len(f"{self.domain_root.name}/") :] if sn.startswith(f"{self.domain_root.name}/") else sn
                    if rel_t.startswith("templates/"):
                        fp = assert_within_fence(tpl_root, self.domain_root / rel_t, allow_missing_leaf=False)
                if fp is None:
                    fp = assert_within_fence(store.scope_root, store.scope_root / s, allow_missing_leaf=False)
            # Even outside Tier>=2, block reading internal system_dir state/logs or hidden_from_export sidecars.
            try:
                rel_sc = fp.resolve().relative_to(store.scope_root.resolve()).as_posix()
            except ValueError:
                rel_sc = ""
            if rel_sc and store.is_protected_read_relpath(rel_sc):
                raise KernelError("E_PROTECTED_PATH_FORBIDDEN", f"参数 '{flag}' 禁止读取内部受保护文件或隐藏验收集：{rel_sc}", halt=True)
        try:
            if fp.stat().st_size > MAX_IPC_FRAME_BYTES:
                raise KernelError("E_PAYLOAD_TOO_LARGE", f"参数 '{flag}' 文件超过 {MAX_IPC_FRAME_BYTES} 字节安全上限")
            return fp.read_text("utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise KernelError("E_INPUT_FILE_READ", f"参数 '{flag}' 文件读取失败：{exc}") from exc

    def _maybe_emit_trace(
        self,
        *,
        argv: Sequence[str],
        stdin_text: str,
        cmd: str,
        code: int,
        clean: Dict[str, Any],
        t0: float,
        vbase: Path,
        dvol: Path,
        sroot: Optional[Path],
        sid: str,
        raw_sc: Optional[str],
        mm: str,
        actor: str,
        trace: str,
    ) -> None:
        tdir_env = os.environ.get("GEWU_TRACE_DIR", "").strip()
        if mm == "ro" and not tdir_env: return
        did = str(self.cfg["domain_id"])
        sdir = _req_sys_dir(self.cfg)
        safe_rsc = ""
        if raw_sc:
            try:
                safe_rsc = _validate_scope_id(_normalize_scope_token(raw_sc, did, str(self.cfg.get("cli_alias") or ""), self.domain_root.name))
            except KernelError:
                safe_rsc = ""
        sr_c, sid_c = sroot, sid
        if sr_c is None:
            smode = str((self.cfg.get("storage") or {}).get("scope_mode") or "scoped_instance")
            if smode == "singleton":
                sr_c, sid_c = dvol, (safe_rsc or "default")
            elif safe_rsc and (dvol / safe_rsc).is_dir():
                sr_c, sid_c = (dvol / safe_rsc), safe_rsc
            elif not raw_sc and dvol.is_dir():
                exs = [p.name for p in dvol.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))]
                if len(exs) == 1:
                    sr_c, sid_c = (dvol / exs[0]), exs[0]
            elif safe_rsc:
                sid_c = safe_rsc
        tcfg = resolve_trace_config(self.workspace_root, self.cfg, sr_c)
        if not tcfg["enabled"]: return
        if tdir_env:
            lf = assert_within_fence(Path(tdir_env).resolve(), Path(tdir_env).resolve() / f"{did}__{sid_c or 'domain'}.trace-debug.jsonl")
        elif sr_c is not None and sr_c.is_dir():
            lf = sr_c / sdir / "logs/trace-debug.jsonl"
        else:
            lf = dvol / ".trace-debug.jsonl"
        sb = stdin_text.encode("utf-8")
        skw = dict(domain_id=did, scope_id=sid_c or "default", scope_root=sr_c, volume_root=vbase, workspace_root=self.workspace_root)
        # ATIF v2.0 invariant: redact BEFORE truncation / blob reference capture
        clean_stdin = sanitize_paths(stdin_text, **skw) if stdin_text else ""
        prev_stdin = clean_stdin[:160]
        raw_argv = list(argv)
        clean_argv = sanitize_paths(raw_argv, **skw)
        smeta: Dict[str, Any] = {"bytes": len(sb), "sha16": sha256_16(sb) if sb else "", **({"preview": prev_stdin} if stdin_text else {})}
        mod_f: Dict[str, Any] = {}
        if stdin_text and (clean_stdin != stdin_text or len(clean_stdin) > 160):
            mod_f["stdin_meta.preview"] = {"redacted": clean_stdin != stdin_text, "truncated": len(clean_stdin) > 160, "original_bytes": len(sb), "kept_chars": len(prev_stdin)}
        if clean_argv != raw_argv:
            mod_f["argv"] = {"redacted": True}
        sp_meta = (clean.get("capsule") or {}).get("spill") if isinstance(clean.get("capsule"), dict) else None
        if isinstance(sp_meta, dict) and sp_meta.get("spilled"):
            mod_f["response.data"] = {"blob": {"uri": str(sp_meta.get("path") or ""), "sha256_16": str(sp_meta.get("sha256_16") or ""), "original_bytes": int(sp_meta.get("original_bytes") or 0), "inline_bytes": int(sp_meta.get("inline_bytes") or 0)}}
        lin = sanitize_paths(_trace_lineage(trace), **skw)
        ent = sanitize_paths(
            {
                "ts": utc_now_iso(), "level": "DEBUG", "source": "kernel", "domain": did, "scope": sid_c or "*",
                "actor": actor, "trace": trace, **lin, "cmd": cmd, "argv": clean_argv, "stdin_meta": smeta,
                **({"modified_fields": mod_f} if mod_f else {}), "mount_mode": mm,
                "ok": bool(clean.get("ok", code == 0)), "exit_code": code, "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
                "guard": str(clean.get("guard") or clean.get("status") or ""), "error_code": str(clean.get("error_code") or ""),
                "failed_rule": str(clean.get("failed_rule") or clean.get("message") or ""), "blame_ids": list(clean.get("blame_ids") or []),
                **({"recovery_argv": clean["recovery_argv"]} if clean.get("recovery_argv") else {}),
                "summary": str((clean.get("capsule") or {}).get("summary") or clean.get("message") or ""),
            },
            **skw,
        )
        try:
            _trim_or_append_trace(lf, ent, tcfg["max_entries"])
        except OSError:
            pass

    def _handle_list_scopes(self, opts: Dict[str, Any], did: str, alias: str, dvol: Path) -> Dict[str, Any]:
        st_cfg = self.cfg.get("storage") or {}
        sdir = _req_sys_dir(self.cfg)
        sid_mode = str(st_cfg.get("scope_id_mode") or "default")
        scopes_out: List[Dict[str, Any]] = []
        f_st = str(opts.get("status") or "").strip().lower()
        f_tgt = str(opts.get("target") or opts.get("target_domain") or "").strip().lower()
        f_kd = str(opts.get("kind") or "").strip().lower()
        f_pr = str(opts.get("profile") or "").strip().lower()
        f_q = str(opts.get("q") or "").strip().lower()
        inc_arch = bool(opts.get("include_archived"))
        if dvol.is_dir():
            for p in sorted(dvol.iterdir(), key=lambda x: x.name, reverse=(sid_mode == "yymm_time_hash")):
                if not p.is_dir() or is_link_or_junction(p) or p.name.startswith((".", "_")): continue
                sm = _read_json_safe(p / sdir / "scope.json")
                sc_st = str(sm.get("project_status") or sm.get("status") or "active").strip()
                sc_tgt = str(sm.get("target_domain") or sm.get("target") or sm.get("candidate_domain") or "").strip()
                sc_kd = str(sm.get("session_kind") or sm.get("kind") or sm.get("target_kind") or "").strip()
                sc_pr = str(sm.get("audit_profile") or sm.get("profile") or "").strip()
                sc_ttl = str(sm.get("title") or p.name)
                if not f_st and not inc_arch and sc_st.lower() in ("archived", "abandoned"): continue
                if f_st and sc_st.lower() != f_st: continue
                if f_tgt and sc_tgt.lower() != f_tgt: continue
                if f_kd and sc_kd.lower() != f_kd: continue
                if f_pr and sc_pr.lower() != f_pr: continue
                if f_q and f_q not in f"{p.name} {sc_ttl} {sc_tgt} {sc_kd} {sc_pr}".lower(): continue
                rec: Dict[str, Any] = {"scope_id": p.name, "title": sc_ttl, "uri": f"vol://{did}/{p.name}"}
                if sc_tgt:
                    rec["target_domain"] = sc_tgt
                if sc_kd:
                    rec["kind"] = sc_kd
                if sc_pr:
                    rec["profile"] = sc_pr
                rec.update({"status": sc_st, "created_at": str(sm.get("created_at") or ""), "updated_at": str(sm.get("updated_at") or "")})
                scopes_out.append(rec)
        return {
            "ok": True,
            "guard": "QA_GATE",
            "domain": did,
            "scope": "*",
            "action": "ops",
            "data": {"mode": "list-scopes", "count": len(scopes_out), "scopes": scopes_out},
            "capsule": {
                "tag": "[QA_GATE]",
                "summary": f"当前域共有 {len(scopes_out)} 个实例作用域",
                "orbit_next": [f"./gewu.command {alias} ops --mode init-scope --title \"<名称>\""],
            },
        }

    def _handle_delete_scope(
        self, opts: Dict[str, Any], did: str, alias: str, vbase: Path, dvol: Path, mm: str, actor: str
    ) -> Tuple[str, Dict[str, Any]]:
        if mm == "ro": raise KernelError("E_READONLY_MOUNT", "只读挂载模式（ro）禁止删除对象作用域", halt=True)
        if mm == "shadow-rw":
            raise KernelError("E_SHADOW_DELETE_FORBIDDEN", "影子挂载模式（shadow-rw）禁止执行 delete-scope 删除正式对象", halt=True)
        if opts.get("rehearsal"):
            raise KernelError("E_REHEARSAL_DELETE_FORBIDDEN", "演练模式（--rehearsal）下禁止执行 delete-scope 物理删除正式对象", halt=True)
        if self._is_tier_locked() and opts.get("force"):
            raise KernelError("E_TIER_HOST_FILE_FORBIDDEN", "Tier>=2 隔离通道内禁止 --force 强制物理删除对象作用域", halt=True)
        st_cfg = self.cfg.get("storage") or {}
        if str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton":
            raise KernelError("E_SINGLETON_DELETE_FORBIDDEN", "singleton 单例域禁止删除数据卷根目录", halt=True)
        if not opts.get("scope"): raise KernelError("E_SCOPE_REQUIRED", "delete-scope 须显式传入 --scope <对象ID>")
        del_sid = _validate_scope_id(_normalize_scope_token(str(opts["scope"]), did, alias, self.domain_root.name))
        sdir_d = _req_sys_dir(self.cfg)
        del_actor = str(opts.get("by") or actor)
        del_forced = bool(opts.get("force"))
        del_note = str(opts.get("note") or "")
        with file_lock(dvol / ".scope-lifecycle.lock"):
            del_dir = assert_within_fence(dvol, dvol / del_sid)
            if is_link_or_junction(del_dir) or not del_dir.is_dir():
                raise KernelError("E_SCOPE_NOT_FOUND", f"未找到待删除对象作用域 '{del_sid}'")
            lp_d = dvol / ".scope-lifecycle.jsonl"
            if is_link_or_junction(lp_d):
                raise KernelError("E_SYMLINK_REFUSED", ".scope-lifecycle.jsonl 禁止符号链接", halt=True)
            assert_within_fence(del_dir, del_dir / sdir_d)
            ws_lck_p = del_dir / sdir_d / "tmp/.workshop.lock"
            ws_ctx = file_lock(ws_lck_p) if (self._has_ws() or ws_lck_p.exists()) else nullcontext()
            trash_dir: Optional[Path] = None
            with ws_ctx, scope_write_lock(del_dir, sdir_d):
                if is_link_or_junction(del_dir) or not del_dir.is_dir():
                    raise KernelError("E_SCOPE_NOT_FOUND", f"未找到待删除对象作用域 '{del_sid}'")
                sm_d = _read_json_safe(del_dir / sdir_d / "scope.json")
                sprot = (self.cfg.get("layout") or {}).get("scope_protection") or {}
                is_prot, _ = _eval_scope_protection(del_dir, sm_d, sprot)
                if is_prot:
                    if not del_forced:
                        raise KernelError("E_SCOPE_PROTECTED",
                            f"对象 '{del_sid}' 命中作用域保护策略（scope_protection），拒绝直接删除（可改用 archive-scope 或传入 --force --by <人类签批人>）", halt=True)
                    if not str(opts.get("by") or "").strip():
                        raise KernelError("E_MISSING_HUMAN_BY", "强制删除受保护对象须提供 --by <操作者>")
                    verify_kernel_admin_if_initialized(self.workspace_root, ipc_mode=self._is_tier_locked(), domain_root=self.domain_root, volume_base=vbase)
                with lp_d.open("a", encoding="utf-8") as fp_d:
                    fp_d.write(json.dumps({"ts": utc_now_iso(), "action": "delete-scope", "phase": "intent", "scope_id": del_sid, "actor": del_actor, "forced": del_forced, "note": del_note}, ensure_ascii=False) + "\n")
                tp_root = dvol / ".trash-pending"
                tp_root.mkdir(parents=True, exist_ok=True)
                if os.name != "nt":
                    trash_dir = tp_root / f"{del_sid}-{secrets.token_hex(4)}"
                    del_dir.rename(trash_dir)
            if trash_dir is None:
                trash_dir = (dvol / ".trash-pending") / f"{del_sid}-{secrets.token_hex(4)}"
                del_dir.rename(trash_dir)
            shutil.rmtree(trash_dir)
            try:
                if not any((dvol / ".trash-pending").iterdir()): (dvol / ".trash-pending").rmdir()
            except OSError:
                pass
            with lp_d.open("a", encoding="utf-8") as fp_d:
                fp_d.write(json.dumps({"ts": utc_now_iso(), "action": "delete-scope", "phase": "completed", "scope_id": del_sid, "actor": del_actor, "forced": del_forced, "note": del_note}, ensure_ascii=False) + "\n")
            if str(st_cfg.get("scope_id_mode") or "default") == "yymm_time_hash":
                _refresh_domain_volume_index(dvol, did, sdir_d)
        return del_sid, {
            "ok": True,
            "guard": "DELIVERY_GATE",
            "domain": did,
            "scope": del_sid,
            "action": "ops",
            "data": {"mode": "delete-scope", "deleted_scope": del_sid, "forced": del_forced, "note": del_note},
            "capsule": {
                "tag": "[DELIVERY_GATE]",
                "summary": f"已删除对象作用域 {del_sid}",
                "orbit_next": [f"./gewu.command {alias} ops --mode list-scopes"],
            },
        }

    def execute_request(self, argv: Sequence[str], *, stdin_text: str = "") -> Tuple[int, Dict[str, Any]]:
        t0 = time.monotonic()
        did = str(self.cfg["domain_id"])
        alias = str(self.cfg["cli_alias"])
        sid = ""
        sroot: Optional[Path] = None
        vbase, dvol = _resolve_volume_base(self.workspace_root, did)
        raw_sc, mm, actor, trace = _peek_raw_context(argv)
        cmd = "ops" if (argv and argv[0] == "--ops") else (str(argv[0]) if argv else "capabilities")
        try:
            if not argv or argv[0] in ("-h", "--help", "help", "capabilities"):
                cl0 = self._caps()
                self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd="capabilities", code=0, clean=cl0,
                    t0=t0, vbase=vbase, dvol=dvol, sroot=None, sid="", raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
                return 0, cl0

            cmd = "ops" if argv[0] == "--ops" else argv[0]
            rest = list(argv[1:])
            if cmd in WORKSHOP_COMMANDS and self._has_ws():
                sp_w_dmm, _, _, _ = _read_space_runtime_policy(self.workspace_root)
                w_env_mm = str(os.environ.get("GEWU_MOUNT_MODE") or "").strip().lower()
                if sp_w_dmm == "ro" and ((w_env_mm and w_env_mm != "ro") or (mm and mm != "ro")):
                    raise KernelError("E_MOUNT_MODE_ESCALATION", "空间 SPACE.md 已强制只读挂载（ro），禁止通过环境变量或 --mount-mode 覆盖提权", halt=True)
                prev_w_mm, eff_w_mm = os.environ.get("GEWU_MOUNT_MODE"), ("ro" if sp_w_dmm == "ro" else (mm or w_env_mm or "rw"))
                spec = importlib.util.spec_from_file_location("forge_workshop_engine", str(self.domain_root / "workshop/engine.py"))
                assert spec and spec.loader
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                if eff_w_mm != "rw": os.environ["GEWU_MOUNT_MODE"] = eff_w_mm
                try:
                    res = mod.dispatch_workshop_command(cmd, runtime=self, argv=rest, stdin_text=stdin_text)
                finally:
                    if prev_w_mm is None: os.environ.pop("GEWU_MOUNT_MODE", None)
                    else: os.environ["GEWU_MOUNT_MODE"] = prev_w_mm
                wsc = str(res.get("scope") or "workshop")
                cl = sanitize_paths(res, domain_id=did, scope_id=wsc, volume_root=vbase, workspace_root=self.workspace_root)
                rc_w = 0 if cl.get("ok", True) else 2
                self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd=cmd, code=rc_w, clean=cl, t0=t0, vbase=vbase, dvol=dvol,
                    sroot=(dvol / wsc if (dvol / wsc).is_dir() else None), sid=wsc, raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
                return rc_w, cl

            if cmd not in (*STANDARD_COMMANDS, "ops"):
                sg = difflib.get_close_matches(
                    cmd, [*STANDARD_COMMANDS, *(WORKSHOP_COMMANDS if self._has_ws() else ()), "ops", "capabilities"], n=1, cutoff=0.55
                )
                raise KernelError("E_UNKNOWN_COMMAND", f"域 '{alias}' 不支持命令 '{cmd}'", recovery=[alias, sg[0]] if sg else [alias, "capabilities"])

            opts = _parse_flags(cmd, rest, alias)
            if opts.get("help") or opts.get("h"):
                cl_h = {"ok": True, "domain": did, "command": cmd, "allowed_flags": sorted(ALLOWED_FLAGS["common"] | ALLOWED_FLAGS.get(cmd, set()))}
                self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd=cmd, code=0, clean=cl_h, t0=t0,
                    vbase=vbase, dvol=dvol, sroot=None, sid="", raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
                return 0, cl_h

            # Monotonic read-only space baseline: SPACE.md default_mount_mode: ro cannot be bypassed by GEWU_MOUNT_MODE=rw.
            sp_dmm, _, _, _ = _read_space_runtime_policy(self.workspace_root)
            raw_env_mm = str(os.environ.get("GEWU_MOUNT_MODE") or "").strip().lower()
            cli_mm = str(opts.get("mount_mode") or "").strip().lower()
            if sp_dmm == "ro" and ((raw_env_mm and raw_env_mm != "ro") or (cli_mm and cli_mm != "ro")):
                raise KernelError("E_MOUNT_MODE_ESCALATION", "空间 SPACE.md 已强制只读挂载（ro），禁止通过环境变量或 --mount-mode 覆盖提权", halt=True)
            env_mm = "ro" if sp_dmm == "ro" else raw_env_mm
            if env_mm == "ro" and cli_mm and cli_mm != "ro":
                raise KernelError("E_MOUNT_MODE_ESCALATION", f"空间或环境已强制只读挂载（ro），禁止通过 --mount-mode {cli_mm} 覆盖提权", halt=True)
            mm = cli_mm or env_mm or "rw"
            if mm not in ("rw", "ro", "shadow-rw"): raise KernelError("E_INVALID_MOUNT_MODE", f"非法挂载模式 '{mm}'")

            actor = str(opts.get("actor") or os.environ.get("GEWU_ACTOR") or "Agent")
            trace = str(opts.get("trace") or os.environ.get("GEWU_TRACE") or "")
            omode = str(opts.get("mode") or "").strip() if cmd == "ops" else ""

            if cmd == "ops" and omode == "list-scopes":
                clean = sanitize_paths(self._handle_list_scopes(opts, did, alias, dvol),
                    domain_id=did, scope_id="*", volume_root=vbase, workspace_root=self.workspace_root)
                if self.anti_exfil is not None:
                    self.anti_exfil.record_egress_bytes(len(json.dumps(clean, ensure_ascii=False).encode("utf-8")), enforce=True)
                self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd=cmd, code=0, clean=clean, t0=t0,
                    vbase=vbase, dvol=dvol, sroot=None, sid="*", raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
                return 0, clean

            if cmd == "ops" and omode == "delete-scope":
                del_sid, raw_del = self._handle_delete_scope(opts, did, alias, vbase, dvol, mm, actor)
                clean_del = sanitize_paths(raw_del, domain_id=did, scope_id=del_sid, volume_root=vbase, workspace_root=self.workspace_root)
                self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd=cmd, code=0, clean=clean_del, t0=t0,
                    vbase=vbase, dvol=dvol, sroot=None, sid=del_sid, raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
                return 0, clean_del

            if cmd == "ops" and omode in ("", "verify-firmware") and not opts.get("scope"):
                clean_fw = sanitize_paths(
                    {"ok": True, "domain": did, "scope": "*", "action": "ops", "data": {"firmware": self.firmware_info, "lint_metrics": self.lint_report.metrics}},
                    domain_id=did, scope_id="*", volume_root=vbase, workspace_root=self.workspace_root,
                )
                if self.anti_exfil is not None:
                    self.anti_exfil.record_egress_bytes(len(json.dumps(clean_fw, ensure_ascii=False).encode("utf-8")), enforce=True)
                self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd=cmd, code=0, clean=clean_fw, t0=t0,
                    vbase=vbase, dvol=dvol, sroot=None, sid="*", raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
                return 0, clean_fw

            if cmd == "ops" and omode == "debug-trace" and opts.get("domain_wide"):
                clean_dt = sanitize_paths(self._do_debug_trace_ops(opts, store=None, mm=mm, actor=actor),
                    domain_id=did, scope_id="*", volume_root=vbase, workspace_root=self.workspace_root)
                if self.anti_exfil is not None:
                    self.anti_exfil.record_egress_bytes(len(json.dumps(clean_dt, ensure_ascii=False).encode("utf-8")), enforce=True)
                return 0, clean_dt

            req_sc = opts.get("scope")
            sid_mode_c = str((self.cfg.get("storage") or {}).get("scope_id_mode") or "default")
            if not req_sc and cmd == "ops" and omode == "init-scope":
                if sid_mode_c == "yymm_time_hash":
                    exs_i = {p.name for p in dvol.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))} if dvol.is_dir() else set()
                    req_sc = generate_yymm_time_hash(exs_i)
                elif opts.get("title"):
                    req_sc = sanitize_title_slug(str(opts["title"]), max_len=64)

            vbase, sroot, sid, sh_base = resolve_volume_and_scope(self.workspace_root, self.cfg, req_sc,
                rehearsal=opts.get("rehearsal"), mount_mode=mm, shadow_dir_arg=opts.get("shadow_dir"), dir_name=self.domain_root.name)
            store = IDStore(self.cfg, sroot, sid, mount_mode=mm, domain_root=self.domain_root, volumes_root=vbase, ipc_mode=self._ipc_mode)
            geng = GateEngine(self.domain_root, store)
            req_cards: Optional[Dict[str, Any]] = None
            if cmd == "status":
                req_cards = store.scan_cards()
                payload = self._do_status(opts, store, geng, cards=req_cards)
            elif cmd == "put":
                payload = self._do_put(opts, store, stdin_text, actor, trace, vbase=vbase)
            elif cmd == "query":
                payload = self._do_query(opts, store)
            elif cmd == "search":
                payload = self._do_search(opts, store)
            elif cmd == "trash":
                payload = self._do_trash(opts, store, actor, trace)
            elif cmd == "gate":
                payload = self._do_gate(opts, store, geng, stdin_text, actor, trace, vbase=vbase)
            else:
                payload = self._do_ops(opts, store, sh_base, actor, trace)

            clean = sanitize_paths(payload, domain_id=did, scope_id=sid, scope_root=sroot, volume_root=vbase, workspace_root=self.workspace_root)
            if self.anti_exfil is not None:
                is_ro_c = cmd in ("status", "query", "search", "capabilities") or (cmd == "gate" and str(opts.get("mode") or "check").strip() in ("check", "review-pack")) or (cmd == "ops" and omode in ("verify-firmware", "verify-chain"))
                self.anti_exfil.record_egress_bytes(len(json.dumps(clean, ensure_ascii=False).encode("utf-8")), enforce=is_ro_c)
            rc_ok = 0 if clean.get("ok", True) else 2
            alerts: List[Dict[str, Any]] = []
            if cmd == "status" and isinstance(clean.get("data"), dict):
                for al in (
                    geng.last_round_alert(str(clean["data"].get("current_gate") or ""), cards=req_cards, package_id=opts.get("package")),
                    geng.workbench_alert(self.workspace_root),
                ):
                    if al is not None:
                        alerts.append(al)
                hc_al = clean["data"].get("human_changes") if isinstance(clean["data"].get("human_changes"), dict) else {}
                if hc_al.get("has_changes"):
                    n_he, n_hd, n_ha, n_hv = len(hc_al.get("human_edited") or []), len(hc_al.get("human_deleted") or []), len(hc_al.get("human_added_unmanaged") or []), len(hc_al.get("human_edited_views") or [])
                    only_v = (n_he + n_hd + n_ha) == 0 and n_hv > 0
                    alerts.append({
                        "code": "A_HUMAN_CHANGES_DETECTED",
                        "severity": "info" if only_v else "warn",
                        "summary": f"仅检测到 {n_hv} 个手改视图（已自动保留，不覆写）" if only_v else f"检测到人类直接改动（手改卡 {n_he}、已删档 {n_hd}、手写未纳管 {n_ha}、手改视图 {n_hv}）",
                        "action": "手改视图默认自动保留，无需人工处理；如需合并受管块请使用 <!-- gewu:managed:start/end --> 标记" if only_v else f"手改卡须先 query --id 实读并融合保留手写内容再传最新 --expected-sha；人类已删文档严禁追查或恢复，仅清引用方断链；确认后执行 ops --mode sync-human-changes 并若数据卷启用 Git 则执行 tool volume_git checkpoint-human --scope {sid} 保持 Git 树洁净",
                    })
                und_dirs = clean["data"].get("undeclared_root_dirs")
                if isinstance(und_dirs, list) and und_dirs:
                    alerts.append({"code": "A_UNDECLARED_LAYOUT_ENTRIES", "severity": "info", "summary": f"巡检提醒：作用域根下存在不在 schema/layout.yaml 内的自定义目录/文档（{', '.join(str(x) for x in und_dirs[:6])}）", "action": "仅提醒不阻断流转；如需纳入正式门禁可加入 schema/layout.yaml 或归档至受管分区"})
            elif cmd == "gate":
                gmode = str(opts.get("mode") or "check").strip()
                if gmode in ("check", "review-pack") or (gmode == "record-review" and rc_ok != 0):
                    al_g = geng.last_round_alert(str(opts.get("id") or ""), cards=getattr(store, "_last_ro_cards", None), package_id=opts.get("package"))
                    if al_g is not None:
                        alerts.append(al_g)
            if self.anti_exfil is not None:
                al_e = self.anti_exfil.quota_alert()
                if al_e is not None:
                    alerts.append(al_e)
            if resolve_trace_config(self.workspace_root, self.cfg, sroot)["enabled"] and not (mm == "ro" and cmd == "query" and rc_ok == 0):
                try:
                    al_s = _update_query_streak(self.workspace_root, alias, sid, actor, cmd=cmd, ok=(rc_ok == 0),
                        guard=str(clean.get("guard") or ""), error_code=str(clean.get("error_code") or ""), opts=opts)
                    if al_s is not None:
                        alerts.append(al_s)
                except OSError:
                    pass
            if alerts and isinstance(clean.get("capsule"), dict):
                clean["capsule"]["alerts"] = sanitize_paths(
                    alerts, domain_id=did, scope_id=sid, scope_root=sroot, volume_root=vbase, workspace_root=self.workspace_root
                )
            if not self._ipc_mode and rc_ok == 0:
                clean = apply_payload_spill(clean, workspace_root=self.workspace_root, alias=alias, scope_id=sid, cmd=cmd, opts=opts)
            if not (cmd == "ops" and omode == "debug-trace" and rc_ok == 0):
                self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd=cmd, code=rc_ok, clean=clean, t0=t0,
                    vbase=vbase, dvol=dvol, sroot=sroot, sid=sid, raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
            return rc_ok, clean
        except (KernelError, CodecError, ExprError, SchemaLintError) as exc:
            ec = getattr(exc, "code", "E_KERNEL_ERROR")
            halt = bool(getattr(exc, "halt", False))
            ireq = bool(getattr(exc, "input_required", False))
            rec = list(getattr(exc, "recovery", []) or [])
            blames = list(getattr(exc, "blame_ids", []) or [])
            extra = dict(getattr(exc, "extra", {}) or {})
            if halt:
                gtag = "GUARD: HALTED"
            elif ireq:
                gtag = "GUARD: INPUT_REQUIRED"
            elif rec or ec.startswith(("E_UNKNOWN_", "E_MISSING_", "E_INVALID_", "E_UNEXPECTED_")):
                gtag = "GUARD: PARAM_FIX"
            else:
                gtag = "DELIVERY_GATE"
            ep: Dict[str, Any] = {
                "ok": False,
                "guard": gtag,
                "status": gtag,
                "terminal": halt or ireq,
                "domain": did,
                "scope": sid,
                "error_code": ec,
                "failed_rule": str(exc),
                "message": str(exc),
                "blame_ids": blames,
                "capsule": {
                    "tag": f"[{gtag}]",
                    "summary": str(exc),
                    "orbit_next": [" ".join(["./gewu.command", *rec])] if rec else [f"./gewu.command {alias} status"],
                },
                **({"recovery_argv": rec} if rec else {}),
                **extra,
            }
            if gtag == "GUARD: PARAM_FIX":
                try:
                    safe_pf = ""
                    if raw_sc:
                        try:
                            safe_pf = _validate_scope_id(_normalize_scope_token(raw_sc, did, alias, self.domain_root.name))
                        except KernelError:
                            safe_pf = ""
                    sr_pf = sroot if sroot is not None else ((dvol / safe_pf) if (safe_pf and (dvol / safe_pf).is_dir()) else None)
                    sid_pf = sid or (safe_pf if safe_pf else "default")
                    if resolve_trace_config(self.workspace_root, self.cfg, sr_pf)["enabled"]:
                        al_pf = _update_query_streak(self.workspace_root, alias, sid_pf, actor, cmd=cmd, ok=False, guard=gtag, error_code=ec, opts={})
                        if al_pf is not None:
                            ep["capsule"]["alerts"] = [al_pf]
                except (KernelError, OSError):
                    pass
            clean_ep = sanitize_paths(ep, domain_id=did, scope_id=sid, scope_root=sroot, volume_root=vbase, workspace_root=self.workspace_root)
            self._maybe_emit_trace(argv=argv, stdin_text=stdin_text, cmd=cmd, code=2, clean=clean_ep, t0=t0,
                vbase=vbase, dvol=dvol, sroot=sroot, sid=sid, raw_sc=raw_sc, mm=mm, actor=actor, trace=trace)
            return 2, clean_ep

    def _caps(self) -> Dict[str, Any]:
        sd = self.domain_root / "skills"
        td = self.domain_root / "tools"
        hd = self.domain_root / "hooks"
        has_ws = self._has_ws()
        return {
            "schema": "gewu.cli-capabilities/3",
            "kernel_schema": self.cfg["schema_version"],
            "contract_format": self.cfg.get("contract_format", "v3"),
            "ok": True,
            "cli_alias": self.cfg["cli_alias"],
            "app_id": self.cfg["domain_id"].lower(),
            "domain_id": self.cfg["domain_id"],
            "directory": self.domain_root.name,
            "title": self.cfg.get("title", self.cfg["domain_id"]),
            "domain_tier": self.cfg.get("domain_tier", "declarative"),
            **({"uses_packs": list(self.cfg["uses_packs"])} if self.cfg.get("uses_packs") else {}),
            "security_tier": "forge-kernel-v3" if has_ws else "sealed-kernel-v3",
            "backup_supported": not has_ws,
            "firmware": self.firmware_info,
            "layout": self.cfg.get("layout") or {},
            "objects": list((self.cfg.get("objects") or {}).keys()),
            "gates": [g["id"] for g in (self.cfg.get("gates") or []) if isinstance(g, dict)],
            "tools": sorted(p.name for p in td.glob("*.py")) if td.is_dir() else [],
            "hooks": sorted(p.name for p in hd.glob("*.py")) if hd.is_dir() else [],
            "commands": sorted([*STANDARD_COMMANDS, *(WORKSHOP_COMMANDS if has_ws else ()), "ops", "capabilities"]),
            "entry_skills": [
                {"name": p.parent.name, "guide": f"{self.domain_root.name}/skills/{p.parent.name}/SKILL.md"}
                for p in sorted(sd.glob("*/SKILL.md"))
            ]
            if sd.is_dir()
            else [],
        }

    def _do_status(self, opts: Dict[str, Any], store: IDStore, geng: GateEngine, *, cards: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        recovered_s = store.recover_dirty_projection()
        if recovered_s is not None:
            cards = recovered_s
        cp = geng.compass_status(package_id=opts.get("package"), gate_filter=opts.get("gate"),
            recent_devlogs=_read_devlog(store.scope_root, store.system_dir_name, 10), workspace_root=self.workspace_root, cards=cards)
        tcfg, und_dirs = resolve_trace_config(self.workspace_root, self.cfg, store.scope_root), store.undeclared_root_dirs()
        tail_ct, tail_rp = cp.pop("active_constraints", None), cp.pop("retrieval_policy", None)
        cp["debug_trace"] = {"enabled": tcfg["enabled"], "level": tcfg["level"], "max_entries": tcfg["max_entries"], "source": tcfg["source"]}
        if und_dirs: cp["undeclared_root_dirs"] = und_dirs
        if tail_ct is not None: cp["active_constraints"] = tail_ct
        if tail_rp is not None: cp["retrieval_policy"] = tail_rp
        st_zones = cp.get("staging_zones") or []
        st_cnt = int(cp.get("staging_files_count") or 0)
        if cp["awaiting_staging_input"]:
            eh = next((str(z.get("empty_hint") or "").strip() for z in st_zones if str(z.get("empty_hint") or "").strip()), "")
            z0 = str(st_zones[0].get("zone") or "") if st_zones else ""
            s_sum = (f"作用域 {store.scope_id} 为空（活跃卡 0 张，暂存区 {z0}/ 0 个文件）；{eh}" if eh else f"作用域 {store.scope_id} 为空（活跃卡 0 张，暂存区 {z0}/ 0 个文件）")
        else:
            st_part = f"，暂存区待处理 {st_cnt} 个" if st_zones else ""
            s_sum = (
                f"作用域 {store.scope_id} 当前门禁：{cp['current_gate']}"
                f"（活跃卡 {cp['total_active_cards']} 张{st_part}，"
                f"STALE {len(cp['stale_objects'])} 张，必清疑问 {len(cp['open_questions_hard'])} 项，"
                f"在途草稿台 {len(cp['active_workbenches'])} 个）"
            )
        cp_out = {k: cp[k] for k in ("current_gate", "all_gates_passed", "authority_mode", "card_counts", "total_active_cards", "package_id", "closure_card_counts", "staging_files_count", "awaiting_staging_input", "stale_objects", "open_questions_hard", "undeclared_root_dirs", "orbit_next", "active_constraints", "retrieval_policy") if k in cp} if opts.get("compact") else cp
        if opts.get("compact") and "gates" in cp:
            cp_out["gates"] = [{"id": g["id"], "status": g["status"], **({"error_code": g["error_code"]} if g.get("error_code") else {})} for g in cp["gates"]]
        return {
            "ok": True,
            "guard": "QA_GATE",
            "domain": self.cfg["domain_id"],
            "scope": store.scope_id,
            "action": "status",
            "mount_mode": store.mount_mode,
            "data": cp_out,
            "capsule": {"tag": "[QA_GATE]", "summary": s_sum, "orbit_next": cp["orbit_next"]},
            "position": {
                "current_gate": cp["current_gate"],
                "all_gates_passed": cp["all_gates_passed"],
                "authority_mode": cp["authority_mode"],
                "staging_files_count": st_cnt,
                "awaiting_staging_input": cp["awaiting_staging_input"],
                "stale_count": len(cp["stale_objects"]),
                "hard_questions_count": len(cp["open_questions_hard"]),
                "deferred_questions_count": len(cp["open_questions_deferred"]),
                "active_workbenches_count": len(cp["active_workbenches"]),
                "human_edited_count": len((cp.get("human_changes") or {}).get("human_edited") or []),
                "human_deleted_count": len((cp.get("human_changes") or {}).get("human_deleted") or []),
                "human_added_unmanaged_count": len((cp.get("human_changes") or {}).get("human_added_unmanaged") or []),
                "debug_trace_enabled": tcfg["enabled"],
            },
        }

    def _do_put(
        self,
        opts: Dict[str, Any],
        store: IDStore,
        stdin_text: str,
        actor: str,
        trace: str,
        *,
        vbase: Optional[Path] = None,
    ) -> Dict[str, Any]:
        if opts.get("template"):
            ot_in = str(opts.get("type") or next(iter(store.objects.keys())))
            tpl = store.generate_template(ot_in)
            ot = tpl["object_type"]
            return {
                "ok": True,
                "guard": "QA_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "put",
                "data": tpl,
                "capsule": {
                    "tag": "[QA_GATE]",
                    "summary": f"已生成对象 '{ot}' 样板（零写盘）",
                    "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} put --scope {store.scope_id} --type {ot} --set title=\"...\" --body-file -"],
                },
            }

        adm_ov = bool(opts.get("admin_override"))
        adm_state = {"consumed": False}

        def _chk_adm(*, consume_once: bool = True) -> None:
            if adm_state["consumed"]: return
            verify_kernel_admin_if_initialized(self.workspace_root, ipc_mode=self._ipc_mode,
                consume_once=consume_once, domain_root=self.domain_root, volume_base=vbase)
            if consume_once:
                adm_state["consumed"] = True

        if adm_ov and self._ipc_mode:
            raise KernelError("E_ADMIN_OVERRIDE_IPC_FORBIDDEN", "Tier 2 unix_socket 通道无法传递调用方超管凭证，禁止经 IPC 执行 --admin-override；请在本地网关直连执行", halt=True)

        is_human_actor = actor.strip().casefold() in ("user", "admin", "superadmin", "human")
        inited_roots: List[Path] = []
        if adm_ov:
            inited_roots = [r for r in _admin_candidate_roots(self.workspace_root, self.domain_root, vbase) if _load_admin_cfg_strict(r) is not None]
            if not inited_roots: raise KernelError("E_ADMIN_NOT_INITIALIZED", "尚未初始化超管口令校验器，拒绝执行受控特权操作")
            for r in inited_roots:
                _verify_kernel_admin_grant(r, consume_once=False)
        elif is_human_actor:
            _chk_adm(consume_once=False)

        if opts.get("batch") and opts.get("batch_dir"):
            raise KernelError("E_CONFLICTING_FLAGS", "--batch 与 --batch-dir 互斥，请择一使用")
        if opts.get("batch_dir"):
            bdir_raw = str(opts["batch_dir"]).strip().replace("\\", "/").strip("/")
            tmp_pre = f"{store.system_dir_name}/tmp/"
            bdir_rel = f"{tmp_pre}{bdir_raw}" if (bdir_raw and not bdir_raw.startswith(tmp_pre) and (store.scope_root / tmp_pre / bdir_raw).is_dir()) else bdir_raw
            if not (bdir_rel.startswith(tmp_pre) or store._match_zone(bdir_rel, {"staging", "unmanaged"})[1] is not None):
                raise KernelError("E_BATCH_DIR_OUTSIDE_WORKBENCH", f"--batch-dir 仅允许读取 {tmp_pre} 临时工作区或已声明 staging/unmanaged 区域下的草稿目录")
            bdir_p = assert_within_fence(store.scope_root, store.scope_root / bdir_rel)
            if not bdir_p.is_dir() or is_link_or_junction(bdir_p):
                raise KernelError("E_WORKBENCH_NOT_FOUND", f"--batch-dir 目录不存在或非法：{bdir_rel}")
            md_files = [p for p in sorted(bdir_p.rglob("*.md")) if p.is_file() and not is_link_or_junction(p) and not any(pt.startswith(".") for pt in p.relative_to(bdir_p).parts)]
            if not md_files: raise KernelError("E_EMPTY_BATCH_DIR", f"--batch-dir 目录 {bdir_rel} 下未找到任何 .md 草稿卡片")
            bops_d: List[Dict[str, Any]] = []
            for mp in md_files:
                rb_m = mp.read_text("utf-8-sig")
                if not rb_m.lstrip().startswith("---\n"):
                    raise KernelError("E_INVALID_BATCH_MARKDOWN", f"--batch-dir 草稿文件 {mp.name} 缺少 YAML frontmatter 头部")
                bops_d.append({"raw_markdown": rb_m, **({"set": dict(opts["set_kv"]), "set_raw": dict(opts["set_raw_kv"])} if opts.get("set_kv") else {}), **({"append_list": dict(opts["append_list_kv"])} if opts.get("append_list_kv") else {})})
            res = store.put_batch(bops_d, actor=actor, default_type=str(opts.get("type") or ""), admin_override=adm_ov, admin_check=_chk_adm)
        elif opts.get("batch"):
            raw = self._load_cli_text(opts["batch"], stdin_text, store, flag="--batch")
            try:
                bops = _strict_json_loads(raw)
            except (json.JSONDecodeError, ValueError) as exc:
                raise KernelError("E_INVALID_BATCH_JSON", f"--batch JSON 解析失败：{exc}") from exc
            if isinstance(bops, dict) and "items" in bops:
                bops = bops["items"]
            if not isinstance(bops, list): raise KernelError("E_INVALID_BATCH_JSON", "--batch 输入须为 JSON 数组")
            res = store.put_batch(bops, actor=actor, default_type=str(opts.get("type") or ""), admin_override=adm_ov, admin_check=_chk_adm)
        else:
            if opts.get("touch_fresh") and not opts.get("id"):
                raise KernelError("E_MISSING_ID", "--touch-fresh 须配合 --id 指定卡片")
            bval: Optional[str] = opts.get("body")
            sop: Dict[str, Any] = {
                "id": opts.get("id"),
                "type": opts.get("type"),
                "alias": opts.get("alias"),
                "set": opts.get("set_kv") or {},
                "set_raw": opts.get("set_raw_kv") or {},
                "append_list": opts.get("append_list_kv") or {},
                "subdir": opts.get("subdir"),
                "assets": list(opts.get("assets") or []),
                "attach": list(opts.get("attaches") or []),
                "touch_fresh": bool(opts.get("touch_fresh")),
            }
            if opts.get("ingest_from"):
                if bval is not None or opts.get("body_file"):
                    raise KernelError("E_CONFLICTING_BODY_FLAGS", "--ingest-from 禁止与 --body 或 --body-file 同时使用")
                sop["ingest_from"] = opts["ingest_from"]
                sop["keep_draft"] = bool(opts.get("keep_draft"))
            elif opts.get("body_file"):
                rb = self._load_cli_text(opts["body_file"], stdin_text, store, flag="--body-file")
                sop["raw_markdown" if rb.lstrip().startswith("---\n") else "body"] = rb
            else:
                sop["body"] = bval
            if opts.get("expected_sha"):
                sop["expected_sha"] = opts["expected_sha"]
            if opts.get("replace_section"):
                sec_body = (opts.get("section_content") if opts.get("section_content") is not None else (bval or stdin_text)) or ""
                sop["replace_section"] = (opts["replace_section"], sec_body)
                sop["body"] = None
            if opts.get("replace_span") is not None:
                if opts.get("with_span") is not None:
                    occ_v = _parse_int_opt(opts["span_occurrence"], "--span-occurrence", min_v=0, max_v=100000) if opts.get("span_occurrence") is not None else 0
                    sop["replace_span"] = {"old": str(opts["replace_span"]), "new": str(opts["with_span"]), "occurrence": occ_v}
                else:
                    rs_s = str(opts["replace_span"]).strip()
                    if not rs_s.startswith(("{", "[")):
                        raise KernelError("E_INVALID_REPLACE_SPAN", "--replace-span 须传 JSON 对象 '{\"old\":...,\"new\":...}' 或配合 --with-span 指定替换文本")
                    try:
                        sop["replace_span"] = _strict_json_loads(rs_s)
                    except (json.JSONDecodeError, ValueError) as exc:
                        raise KernelError("E_INVALID_REPLACE_SPAN", f"--replace-span JSON 解析失败：{exc}") from exc
                sop["body"] = None
            if opts.get("append_body"):
                sop["append_body"] = opts["append_body"]
            if opts.get("resolve_question") is not None:
                sop.update(
                    {
                        "resolve_question": _parse_int_opt(opts["resolve_question"], "--resolve-question", min_v=0, max_v=10000),
                        "answer": opts.get("answer") or "",
                        "by": opts.get("by") or actor,
                    }
                )
            raw_id_s = str(opts.get("id") or "").strip()
            multi_ids = [x.strip() for x in raw_id_s.split(",") if x.strip()] if "," in raw_id_s else []
            if opts.get("where_kv") and raw_id_s:
                raise KernelError("E_CONFLICTING_FLAGS", "put --where 批量条件更新禁止与 --id 同时指定")
            if multi_ids or opts.get("where_kv"):
                if any(opts.get(fk) is not None for fk in ("body", "body_file", "ingest_from", "alias", "expected_sha")):
                    raise KernelError("E_CONFLICTING_FLAGS", "多卡批量 put（--id ID1,ID2 或 --where）仅支持字段更新（--set）、追加/章节替换或 --touch-fresh，禁止共用单卡 --body/--alias/--expected-sha")
                if not (opts.get("set_kv") or opts.get("append_list_kv") or opts.get("touch_fresh") or opts.get("append_body") or opts.get("replace_section") or opts.get("replace_span") is not None):
                    raise KernelError("E_MISSING_MUTATION", "多卡批量 put 须指定更新动作（如 --set status=confirmed）")
                if opts.get("where_kv"):
                    cards_w = store.scan_cards()
                    ot_w = store.resolve_object_type(str(opts["type"])) if opts.get("type") else None
                    gr_w = CausalGraph(self.cfg, cards_w, scope_root=store.scope_root)
                    hits_w, _ = gr_w.search_with_total("", obj_type=ot_w, where_kv=opts["where_kv"], limit=100000)
                    target_ids = [h["id"] for h in hits_w]
                    if not target_ids: raise KernelError("E_NO_MATCHING_CARDS", "未找到匹配 --where 筛选条件的活跃卡片")
                else:
                    target_ids = multi_ids
                bops_m = [{**sop, "id": tid, "type": None, "set": dict(sop["set"]), "set_raw": dict(sop["set_raw"]), "append_list": dict(sop["append_list"]), "assets": list(sop["assets"]), "attach": list(sop["attach"])} for tid in target_ids]
                res = store.put_batch(bops_m, actor=actor, admin_override=adm_ov, admin_check=_chk_adm)
            else:
                res = store.put_batch([sop], actor=actor, admin_override=adm_ov, admin_check=_chk_adm)

        # Consume --once admin grant on successful privileged put if not already consumed.
        if adm_ov and not adm_state["consumed"]:
            for r in inited_roots:
                _verify_kernel_admin_grant(r, consume_once=True)
            adm_state["consumed"] = True
        elif is_human_actor and not adm_state["consumed"]:
            _chk_adm(consume_once=True)

        sids = res["saved_ids"]
        rids = res.get("reused_ids") or []
        _append_devlog(store.scope_root, store.system_dir_name, action="put:admin_override" if adm_ov else "put", actor=actor, trace=trace, summary=f"saved {','.join(sids)}")
        dout: Dict[str, Any] = {"saved_ids": sids, "reused_ids": rids, "alias_map": res["alias_map"],
            **({"reuse_ignored": res["reuse_ignored"]} if res.get("reuse_ignored") else {})}
        if not opts.get("compact"):
            dout["items"] = [
                {
                    "id": cid,
                    "object_type": res["cards"][cid].object_type,
                    "status": res["cards"][cid].status,
                    "title": res["cards"][cid].title,
                    "reused": cid in rids,
                    "uri": f"vol://{self.cfg['domain_id']}/{store.scope_id}/{res['cards'][cid].rel_path}",
                    "body_sha256": res["cards"][cid].body_sha256,
                    "approval_sha256": store.approval_sha_for_card(res["cards"][cid]),
                }
                for cid in sids
            ]
        return {
            "ok": True,
            "guard": "DELIVERY_GATE",
            "domain": self.cfg["domain_id"],
            "scope": store.scope_id,
            "action": "put",
            "data": dout,
            "capsule": {
                "tag": "[DELIVERY_GATE]",
                "summary": f"已原子落盘 {len(sids)} 张卡片（{', '.join(sids)}）",
                "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
            },
        }

    def _do_query(self, opts: Dict[str, Any], store: IDStore) -> Dict[str, Any]:
        raw_lim = str(opts.get("limit") if opts.get("limit") is not None else "12").strip()
        if not re.fullmatch(r"\d+", raw_lim) or int(raw_lim) < 1:
            raise KernelError("E_INVALID_LIMIT", "--limit 须为正整数")
        lim = int(raw_lim)
        raw_off = str(opts.get("offset") if opts.get("offset") is not None else "0").strip()
        if not re.fullmatch(r"\d+", raw_off): raise KernelError("E_INVALID_OFFSET", "--offset 须为非负整数")
        off = int(raw_off)
        span: Optional[Tuple[int, int]] = None
        if opts.get("lines"):
            m = re.fullmatch(r"(\d+):(\d+)", str(opts["lines"]).strip())
            if not m or int(m.group(1)) < 1 or int(m.group(2)) < int(m.group(1)):
                raise KernelError("E_INVALID_LINES_RANGE", "--lines 须为 'M:N'")
            span = (int(m.group(1)), int(m.group(2)))
        if self.anti_exfil is not None:
            self.anti_exfil.check_query_limits(lim, span)
        if opts.get("usecase") is not None:
            ms = match_usecases(self.domain_root, str(opts["usecase"]), limit=lim)
            return {
                "ok": True,
                "guard": "QA_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "query",
                "data": {"mode": "usecase", "matches": ms},
                "capsule": {
                    "tag": "[QA_GATE]",
                    "summary": f"命中 {len(ms)} 篇路书",
                    "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
                },
            }

        recovered_q = store.recover_dirty_projection()
        pmap = store.load_purged_receipts()
        cards = recovered_q if recovered_q is not None else store.scan_cards()
        graph = CausalGraph(self.cfg, cards, purged_receipts=pmap, scope_root=store.scope_root)
        if opts.get("brief") is not None:
            tr = graph.triage_brief(str(opts["brief"]), _read_devlog(store.scope_root, store.system_dir_name, 5))
            return {
                "ok": True,
                "guard": "CHANGE_TRIAGE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "query",
                "data": tr,
                "capsule": {
                    "tag": "[CHANGE_TRIAGE]",
                    "summary": f"分诊检索命中 {tr['matched_count']} 张存量卡片（活跃卡共 {tr['total_active_cards']} 张）",
                    "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
                },
            }
        if opts.get("stale_only"):
            sm = graph.all_stale_cards()
            return {
                "ok": True,
                "guard": "QA_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "query",
                "data": {"stale_cards": sm, "count": len(sm)},
                "capsule": {
                    "tag": "[QA_GATE]",
                    "summary": f"检出 {len(sm)} 张 STALE 卡片",
                    "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
                },
            }
        if opts.get("id"):
            rids = [x.strip() for x in str(opts["id"]).split(",") if x.strip()]
            if self.anti_exfil is not None:
                self.anti_exfil.check_query_limits(len(rids), span)
            items: List[Dict[str, Any]] = []
            miss: List[str] = []
            hdel_hits: List[Dict[str, Any]] = []
            hd_known = {x["id"]: x for x in store._vanished_card_stems(cards)}
            for hk_id, hv in store._human_deleted_map().items():
                hd_known.setdefault(hk_id, {"id": hk_id, "last_stem": str(hv.get("last_stem") or hk_id), "policy": "do_not_investigate_or_restore"})
            nxt_orb = [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"]
            for tok in rids:
                cid = graph.resolve_card_token(tok)
                if not cid or cid not in cards:
                    if (cid or tok) in pmap:
                        pk_id = cid if (cid and cid in pmap) else tok
                        items.append({**pmap[pk_id], "id": pk_id, "purged": True, "bucket": "purged"})
                        continue
                    if (cid or tok) in hd_known:
                        hdel_hits.append({**hd_known[cid or tok], "human_deleted": True, "message": "该文档已被人类直接删除，严禁追查原因或恢复重建"})
                    miss.append(tok)
                    continue
                c = cards[cid]
                bl = c.body.splitlines()
                if self.anti_exfil is not None and span is None and len(bl) > self.anti_exfil.max_lines:
                    raise KernelError("E_ANTI_EXFIL_LINE_CAP",
                        f"Tier-3 限制单次读取正文不超过 {self.anti_exfil.max_lines} 行；请改用 query --scope {store.scope_id} --id {c.id} --lines 1:{self.anti_exfil.max_lines} 分段读取", halt=True)
                ord_meta = {**{k: v for k, v in c.meta.items() if not k.endswith(("_at", "_by", "_sha", "_sha256"))}, **{k: v for k, v in c.meta.items() if k.endswith(("_at", "_by", "_sha", "_sha256"))}}
                ent: Dict[str, Any] = {
                    "id": c.id, "object_type": c.object_type, "title": c.title,
                    "uri": f"vol://{self.cfg['domain_id']}/{store.scope_id}/{c.rel_path}",
                    "anchors": sorted(c.anchor_hashes.keys()), "total_lines": len(bl),
                    "body": ("\n".join(bl[span[0] - 1 : span[1]]) if span else c.body),
                    "meta": ord_meta, "status": c.status, "body_sha256": c.body_sha256,
                    "approval_sha256": store.approval_sha_for_card(c),
                    "human_edited": bool(c.stored_body_sha256 and c.body_sha256 != c.stored_body_sha256),
                    "freshness": graph.check_card_freshness(c).__dict__,
                }
                if span is not None:
                    ent.update(
                        {
                            "line_range": [span[0], min(span[1], len(bl))] if (bl and span[0] <= len(bl)) else [span[0], span[0] - 1],
                            "has_prev": span[0] > 1,
                            "has_next": span[1] < len(bl),
                        }
                    )
                    if span[1] < len(bl):
                        win = max(1, min(250, span[1] - span[0] + 1))
                        ncmd = f"./gewu.command {self.cfg['cli_alias']} query --scope {store.scope_id} --id {c.id} --lines {span[1] + 1}:{min(len(bl), span[1] + win)}"
                        if ncmd not in nxt_orb:
                            nxt_orb.append(ncmd)
                if opts.get("with_graph"):
                    ent["impact_graph"] = graph.one_hop_graph(c.id)
                if opts.get("compact"): ent.pop("anchors", None)
                items.append(ent)
            if miss and not items:
                if hdel_hits:
                    raise KernelError("E_HUMAN_DELETED_CARD", f"卡片已被人类直接删除，严禁追查原因或尝试恢复重建：{', '.join(x['id'] for x in hdel_hits)}")
                raise KernelError("E_CARD_NOT_FOUND", f"未找到卡片：{', '.join(miss)}")
            return {
                "ok": True,
                "guard": "QA_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "query",
                "data": {"items": items, "missing": miss, **({"human_deleted": hdel_hits} if hdel_hits else {})},
                "capsule": {"tag": "[QA_GATE]", "summary": f"读取 {len(items)} 张卡片", "orbit_next": nxt_orb},
            }

        sts_filter = {s.strip() for s in str(opts["status"]).split(",") if s.strip()} if opts.get("status") else None
        hits, tot = graph.search_with_total(
            str(opts.get("q") or ""),
            obj_type=(store.alias_to_type.get(str(opts["type"]).strip().lower(), str(opts["type"]).strip()) if opts.get("type") else None),
            statuses=sts_filter,
            where_kv=opts.get("where_kv") or None,
            limit=lim,
            offset=off,
        )
        if opts.get("with_graph"):
            for h in hits:
                h["impact_graph"] = graph.one_hop_graph(h["id"])
        trunc = tot > (off + len(hits))
        s_txt = f"检索返回 {len(hits)}/{tot} 张卡片（已按 --limit {lim} 截断）" if trunc else f"检索返回 {len(hits)} 张卡片"
        return {
            "ok": True,
            "guard": "QA_GATE",
            "domain": self.cfg["domain_id"],
            "scope": store.scope_id,
            "action": "query",
            "data": {"hits": hits, "count": len(hits), "offset": off, "total_matches": tot, "truncated": trunc},
            "capsule": {
                "tag": "[QA_GATE]",
                "summary": s_txt,
                "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
            },
        }

    def _do_search(self, opts: Dict[str, Any], store: IDStore) -> Dict[str, Any]:
        raw_k = str(opts.get("top_k") if opts.get("top_k") is not None else (opts.get("limit") if opts.get("limit") is not None else "8")).strip()
        if not re.fullmatch(r"\d+", raw_k) or int(raw_k) < 1:
            raise KernelError("E_INVALID_LIMIT", "--top-k/--limit 须为正整数")
        top_k = int(raw_k)
        raw_off = str(opts.get("offset") if opts.get("offset") is not None else "0").strip()
        if not re.fullmatch(r"\d+", raw_off): raise KernelError("E_INVALID_OFFSET", "--offset 须为非负整数")
        if self.anti_exfil is not None:
            self.anti_exfil.check_query_limits(top_k, None)
        recovered_s = store.recover_dirty_projection()
        sts_f = {s.strip() for s in str(opts["status"]).split(",") if s.strip()} if opts.get("status") else None
        res = store.search_corpus(
            str(opts.get("q") or ""),
            terms_arg=str(opts.get("terms") or ""),
            mode=str(opts.get("mode") or ("get" if (opts.get("id") and not opts.get("q")) else "default")),
            target_id=str(opts.get("id") or ""),
            obj_type=str(opts.get("type") or ""),
            zone=str(opts.get("zone") or ""),
            statuses=sts_f,
            where_kv=opts.get("where_kv") or None,
            include_drafts=bool(opts.get("include_drafts")),
            include_source=bool(opts.get("include_source")),
            top_k=top_k,
            offset=int(raw_off),
            cards=recovered_s,
        )
        cnt = len(res.get("items") or []) if res["mode"] == "get" else int(res.get("count") or 0)
        ex_n = len(res.get("excluded_indexed_parents") or [])
        ex_note = f"（已按 subitem_index 屏蔽 {ex_n} 张父级原件卡）" if ex_n else ""
        s_txt = f"读取 {cnt} 条记录{ex_note}" if res["mode"] == "get" else f"search({res['mode']}) 命中 {cnt}/{res.get('total_matches', cnt)} 条记录{ex_note}"
        return {
            "ok": True, "guard": "QA_GATE", "domain": self.cfg["domain_id"], "scope": store.scope_id,
            "action": "search", "data": res,
            "capsule": {"tag": "[QA_GATE]", "summary": s_txt, "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"]},
        }

    def _do_trash(self, opts: Dict[str, Any], store: IDStore, actor: str, trace: str) -> Dict[str, Any]:
        cid = str(opts.get("id") or "").strip()
        mode = str(opts.get("mode") or "offline").strip()
        if not cid: raise KernelError("E_MISSING_ID", "trash 须指定 --id")
        res = store.trash_card(cid, mode, note=str(opts.get("note") or "").strip(), actor=actor)
        _append_devlog(store.scope_root, store.system_dir_name, action=f"trash:{mode}", actor=actor, trace=trace, summary=f"{mode} {cid}")
        return {
            "ok": True,
            "guard": "DELIVERY_GATE",
            "domain": self.cfg["domain_id"],
            "scope": store.scope_id,
            "action": "trash",
            "data": res,
            "capsule": {
                "tag": "[DELIVERY_GATE]",
                "summary": f"卡片 {cid} 已执行 '{mode}'",
                "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
            },
        }

    def _log_warn_pass_preds(self, geng: GateEngine, gid: str, pid: Optional[str], store: IDStore, actor: str, trace: str) -> None:
        idx_cur = geng.gate_index.get(gid, -1)
        if store.mount_mode == "ro" or not store.scope_root.is_dir() or idx_cur <= 0:
            return
        preds = [pg for pg in geng.gate_order[:idx_cur] if geng._gate_enforcement(pg) == "warn_only"]
        if not preds:
            return
        seen_acts = {str(e.get("action") or "") for e in _read_devlog(store.scope_root, store.system_dir_name, 50)}
        cards = store.scan_cards()
        graph = geng._graph(cards)
        for pg in preds:
            act_k = f"gate:warn-pass:{pg}"
            if act_k in seen_acts:
                continue
            pg_pkg = pid if str((geng.gates_by_id.get(pg) or {}).get("gate_scope") or "instance") == "package" else None
            try:
                pchk = geng.check_gate_full(pg, cards, graph, package_id=pg_pkg, run_hooks=False)
            except (KernelError, ExprError):
                continue
            if pchk.get("soft_warned"):
                _append_devlog(store.scope_root, store.system_dir_name, action=act_k, actor=actor, trace=trace, summary=f"WARN_PASS:{pchk.get('warning_code') or pg}", self_verdict="WARN_PASS", verifier_verdict="UNVERIFIED")
                seen_acts.add(act_k)

    def _do_gate(
        self,
        opts: Dict[str, Any],
        store: IDStore,
        geng: GateEngine,
        stdin_text: str,
        actor: str,
        trace: str,
        *,
        vbase: Optional[Path] = None,
    ) -> Dict[str, Any]:
        mode = str(opts.get("mode") or "check").strip()
        gid = str(opts.get("id") or "").strip()
        pid = opts.get("package")
        alias = self.cfg["cli_alias"]
        if mode == "mandate":
            verify_kernel_admin_if_initialized(self.workspace_root, ipc_mode=self._ipc_mode, domain_root=self.domain_root, volume_base=vbase)
            ug = str(opts.get("until") or gid or "").strip()
            bw = str(opts.get("by") or actor)
            mr = geng.set_mandate(ug, by=bw, note=str(opts.get("note") or ""))
            _append_devlog(store.scope_root, store.system_dir_name, action="gate:mandate", actor=bw, trace=trace, summary=f"mandate until {ug}")
            return {
                "ok": True,
                "guard": "DELIVERY_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "gate",
                "data": mr,
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"授权模式更新为 {mr['mode']}",
                    "orbit_next": [f"./gewu.command {alias} status --scope {store.scope_id}"],
                },
            }
        if not gid: raise KernelError("E_MISSING_GATE_ID", "gate 须指定 --id")
        recovered_g = store.recover_dirty_projection()
        if mode == "check":
            cards = recovered_g if recovered_g is not None else store.scan_cards()
            store._last_ro_cards = cards
            chk = geng.check_gate_full(gid, cards, geng._graph(cards), package_id=pid, run_hooks=True)
            eff_pf = f" --package {chk.get('package_id') or pid}" if (chk.get("package_id") or pid) else ""
            compact_keys = ("passed", "soft_warned", "enforcement", "gate_status", "warning_code", "warning_reason", "error_code", "reason", "blame_ids", "package_id", "pack_digest")
            chk_out = ({k: chk[k] for k in compact_keys if k in chk} if opts.get("compact") else chk)
            if not chk["passed"]:
                if chk.get("error_code") == "E_REVIEW_REQUIRED":
                    nxt = [f"./gewu.command {alias} gate --scope {store.scope_id}{eff_pf} --id {gid} --mode review-pack --focused"]
                elif chk.get("error_code") == "E_HUMAN_SIGNOFF_REQUIRED":
                    nxt = [f"./gewu.command {alias} gate --scope {store.scope_id}{eff_pf} --id {gid} --mode human-signoff --by <签批人> --note \"...\""]
                else:
                    nxt = [f"./gewu.command {alias} status --scope {store.scope_id}{eff_pf}"]
                return {
                    "ok": False, "guard": "DELIVERY_GATE", "domain": self.cfg["domain_id"], "scope": store.scope_id, "action": "gate",
                    "error_code": chk["error_code"], "failed_rule": chk["reason"], "blame_ids": chk.get("blame_ids") or [], "data": chk_out,
                    "capsule": {"tag": "[DELIVERY_GATE]", "summary": f"{gid} 未通过：{chk['reason']}", "orbit_next": nxt},
                }
            hr = bool(chk.get("halt_required", False))
            g_st = str(chk.get("gate_status") or ("WARN_PASS" if chk.get("soft_warned") else "PASS"))
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": self.cfg["domain_id"], "scope": store.scope_id, "action": "gate",
                "data": chk_out,
                "capsule": {"tag": "[DELIVERY_GATE]", "summary": chk["reason"], "orbit_next": [f"./gewu.command {alias} status --scope {store.scope_id}{eff_pf}"]},
                "position": {
                    "current_gate": gid, "gate_status": g_st, "authority_mode": chk.get("authority_mode", "interactive"), "halt_required": hr,
                    "terminal": hr, "stale_objects": [], "open_questions_deferred": int(chk.get("open_questions_deferred") or 0),
                },
            }
        if mode == "review-pack":
            sh_n = _parse_int_opt(opts["shards"], "--shards", min_v=1, max_v=32) if opts.get("shards") is not None else 0
            pk = geng.export_review_pack(gid, package_id=pid, focused=bool(opts.get("focused")), shards=sh_n)
            eff_pf = f" --package {pk.get('package_id') or pid}" if (pk.get("package_id") or pid) else ""
            if self.anti_exfil is not None:
                self.anti_exfil.check_query_limits(max(1, len(pk.get("cards") or [])), None)
            rc = pk.get("review_contract") or {}
            uc_n = len(pk.get("uncarried_card_ids") or [])
            s_msg = (
                f"已导出 {gid} 盲审包（{pk['pack_digest']}，待审 {uc_n} 张）；须派发独立只读 Subagent 按 rubric 逐卡挑战后凭 verdicts 回填（严禁作者自审或用 decision 笼统放行）"
                if rc.get("forbid_self_review")
                else f"已导出 {gid} 门禁审阅包（{pk['pack_digest']}，待审 {uc_n} 张）；优先派发独立 Subagent 走 subagent_blind 盲审，无子代理宿主可显式以 review_mode=self_checklist 提交降级清单自检"
            )
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": self.cfg["domain_id"], "scope": store.scope_id, "action": "gate", "data": pk,
                "capsule": {
                    "tag": "[DELIVERY_GATE]", "summary": s_msg,
                    "orbit_next": [
                        "# 派发独立只读 Subagent 挑战全部待审卡片后，按 payload_template 逐卡回填 verdicts：",
                        f"./gewu.command {alias} gate --scope {store.scope_id}{eff_pf} --id {gid} --mode record-review --actor <独立审阅者> --payload -",
                    ],
                },
            }
        if mode == "record-review":
            rp = self._load_cli_text(opts.get("payload") or "-", stdin_text, store, flag="--payload", allow_inline_json=True)
            try:
                rpl = _strict_json_loads(rp)
            except (json.JSONDecodeError, ValueError) as exc:
                raise KernelError("E_INVALID_REVIEW_JSON", f"JSON 解析失败：{exc}") from exc
            res = geng.record_review(gid, rpl, package_id=pid, actor=actor, partial=bool(opts.get("partial")))
            eff_pf = f" --package {res.get('package_id') or pid}" if (res.get("package_id") or pid) else ""
            rmd = str(res.get("review_mode") or "subagent_blind")
            sv_r = str(res["review_status"]) if rmd == "self_checklist" else "SUBMITTED"
            vv_r = "DEGRADED_SELF_CHECKLIST" if rmd == "self_checklist" else f"{res['review_status']}:{rmd}"
            self._log_warn_pass_preds(geng, gid, pid, store, actor, trace)
            _append_devlog(store.scope_root, store.system_dir_name, action=f"gate:record-review:{gid}", actor=actor,
                trace=trace, summary=f"{res['review_status']}:{rmd}", self_verdict=sv_r, verifier_verdict=vv_r)
            if res["review_status"] == "PARTIAL_RECORDED":
                rem_c = res["remaining_card_ids"]
                return {
                    "ok": True, "guard": "DELIVERY_GATE", "domain": self.cfg["domain_id"], "scope": store.scope_id,
                    "action": "gate", "data": res,
                    "capsule": {
                        "tag": "[DELIVERY_GATE]",
                        "summary": f"{gid} 已记录分片盲审（已覆盖 {res['covered_count']}/{res['total_uncarried']} 张，剩余 {len(rem_c)} 张待并行审阅）",
                        "orbit_next": [f"./gewu.command {alias} gate --scope {store.scope_id}{eff_pf} --id {gid} --mode record-review --partial --actor <下一分片审阅者> --payload -"],
                    },
                }
            if res["review_status"] != "PASS":
                f_lbl = "降级清单自检" if rmd == "self_checklist" else ("人类直审" if rmd == "human_direct" else "盲审")
                return {
                    "ok": False,
                    "guard": "DELIVERY_GATE",
                    "domain": self.cfg["domain_id"],
                    "scope": store.scope_id,
                    "action": "gate",
                    "error_code": "E_BLIND_REVIEW_REVISE",
                    "failed_rule": f"{gid} {f_lbl}要求返修：{', '.join(res['failed_ids'])}",
                    "blame_ids": res["failed_ids"],
                    "data": res,
                    "capsule": {
                        "tag": "[DELIVERY_GATE]",
                        "summary": f"{gid} {f_lbl}未通过",
                        "orbit_next": [f"./gewu.command {alias} put --scope {store.scope_id} --id {res['failed_ids'][0]}"],
                    },
                }
            hr = bool(res["halt_required"])
            if rmd == "self_checklist":
                ok_sum = f"{gid} 降级清单自检已通过（self_checklist，非独立盲审）"
            elif rmd == "human_direct":
                ok_sum = f"{gid} 人类直审已通过（human_direct）"
            else:
                ok_sum = f"{gid} 独立盲审已通过（subagent_blind）"
            return {
                "ok": True,
                "guard": "DELIVERY_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "gate",
                "data": res,
                "capsule": {"tag": "[DELIVERY_GATE]", "summary": ok_sum, "orbit_next": [f"./gewu.command {alias} status --scope {store.scope_id}{eff_pf}"]},
                "position": {
                    "current_gate": gid,
                    "gate_status": res["gate_status"],
                    "review_mode": rmd,
                    "authority_mode": res["authority_mode"],
                    "halt_required": hr,
                    "terminal": hr,
                    "open_questions_deferred": res["open_questions_deferred"],
                },
            }
        if mode == "reset-review":
            verify_kernel_admin_if_initialized(self.workspace_root, ipc_mode=self._ipc_mode, domain_root=self.domain_root, volume_base=vbase)
            res = geng.reset_review(gid, package_id=pid, by=str(opts.get("by") or actor), note=str(opts.get("note") or ""))
            eff_pf = f" --package {res.get('package_id') or pid}" if (res.get("package_id") or pid) else ""
            _append_devlog(store.scope_root, store.system_dir_name, action=f"gate:reset-review:{gid}", actor=actor, trace=trace, summary=f"reset {len(res['cleared_card_ids'])} cards")
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": self.cfg["domain_id"], "scope": store.scope_id, "action": "gate", "data": res,
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已重置 {gid} 盲审锁定指纹（清理 {len(res['cleared_card_ids'])} 张，保留历史返修轮次）",
                    "orbit_next": [f"./gewu.command {alias} gate --scope {store.scope_id}{eff_pf} --id {gid} --mode review-pack --focused"],
                },
            }
        if mode == "human-signoff":
            verify_kernel_admin_if_initialized(self.workspace_root, ipc_mode=self._ipc_mode, domain_root=self.domain_root, volume_base=vbase)
            sg = str(opts.get("by") or "")
            self._log_warn_pass_preds(geng, gid, pid, store, actor, trace)
            res = geng.human_signoff(gid, by=sg, note=str(opts.get("note") or ""), package_id=pid, expected_digest=str(opts.get("expected_sha") or ""))
            hr = bool(res["halt_required"])
            return {
                "ok": True,
                "guard": "DELIVERY_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "gate",
                "data": res,
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"{gid} 已完成签批放行",
                    "orbit_next": [f"./gewu.command {alias} status --scope {store.scope_id}"],
                },
                "position": {"current_gate": gid, "gate_status": "PASS", "authority_mode": res["authority_mode"], "halt_required": hr, "terminal": hr},
            }
        if mode == "reopen-revision":
            verify_kernel_admin_if_initialized(self.workspace_root, ipc_mode=self._ipc_mode, domain_root=self.domain_root, volume_base=vbase)
            res = geng.reopen_revision(gid, package_id=pid, by=str(opts.get("by") or actor), note=str(opts.get("note") or ""))
            _append_devlog(store.scope_root, store.system_dir_name, action=f"gate:reopen:{gid}", actor=actor, trace=trace, summary=f"unfroze {len(res['unfrozen_ids'])}")
            return {
                "ok": True,
                "guard": "DELIVERY_GATE",
                "domain": self.cfg["domain_id"],
                "scope": store.scope_id,
                "action": "gate",
                "data": res,
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已解冻 {len(res['unfrozen_ids'])} 张卡片",
                    "orbit_next": [f"./gewu.command {alias} status --scope {store.scope_id}"],
                },
            }
        raise KernelError("E_INVALID_GATE_MODE", f"不支持的 gate 模式 '{mode}'")

    def _do_ops(self, opts: Dict[str, Any], store: IDStore, sh_base: Optional[Path], actor: str, trace: str) -> Dict[str, Any]:
        mode = str(opts.get("mode") or "verify-firmware").strip()
        did = self.cfg["domain_id"]
        if mode == "verify-firmware":
            return {"ok": True, "domain": did, "scope": store.scope_id, "action": "ops", "data": {"firmware": self.firmware_info, "lint_metrics": self.lint_report.metrics}}
        if mode == "verify-chain":
            vroot_c = store.scope_root if store.scope_mode == "singleton" else store.scope_root.parent
            res_vc = _kstore.verify_devlog_chain(store.scope_root, store.system_dir_name, scope_id=store.scope_id, volume_root=vroot_c)
            return {
                "ok": True, "guard": "QA_GATE", "domain": did, "scope": store.scope_id, "action": "ops",
                "data": {"mode": "verify-chain", **res_vc},
                "capsule": {
                    "tag": "[QA_GATE]",
                    "summary": f"devlog 哈希链校验通过（共 {res_vc['entries']} 条，链式 {res_vc['chained_entries']} 条，清单锚点 {res_vc['manifest_anchors_checked']} 处，Git 锚点 {res_vc['git_anchors_checked']} 处）",
                    "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
                },
            }
        if mode == "sync-human-changes":
            res = store.sync_human_changes(actor=actor)
            _append_devlog(store.scope_root, store.system_dir_name, action="ops:sync-human-changes", actor=actor, trace=trace, summary=f"edited={len(res['synced_edited_ids'])},deleted={len(res['pruned_deleted_ids'])}")
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": did, "scope": store.scope_id, "action": "ops", "data": res,
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已确认人类变更（保留手改 {len(res['synced_edited_ids'])} 张、清理已删残余记录 {len(res['pruned_deleted_ids'])} 项，零覆盖人类手写与视图）",
                    "orbit_next": [
                        f"./gewu.command {self.cfg['cli_alias']} tool volume_git checkpoint-human --scope {store.scope_id}",
                        f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}",
                    ],
                },
            }
        if mode == "resolve-id-conflict":
            res = store.resolve_id_conflicts(actor=actor)
            if res["conflicts_found"]:
                _append_devlog(store.scope_root, store.system_dir_name, action="ops:resolve-id-conflict", actor=actor, trace=trace, summary=f"resolved {res['conflicts_found']}")
            return {
                "ok": True,
                "guard": "DELIVERY_GATE",
                "domain": did,
                "scope": store.scope_id,
                "action": "ops",
                "data": res,
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已检查并修复 {res['conflicts_found']} 处同号主键冲突",
                    "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
                },
            }
        if mode == "cascade-refresh":
            res = GateEngine(self.domain_root, store).cascade_refresh(package_id=(str(opts.get("package") or opts.get("target") or "").strip() or None), actor=actor, trace=trace)
            if res["refreshed_ids"]:
                _append_devlog(store.scope_root, store.system_dir_name, action="ops:cascade-refresh", actor=actor, trace=trace, summary=f"refreshed {len(res['refreshed_ids'])} cards")
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": did, "scope": store.scope_id, "action": "ops", "data": {"mode": mode, **res},
                "capsule": {"tag": "[DELIVERY_GATE]", "summary": f"已完成拓扑级联刷新（刷新 {len(res['refreshed_ids'])} 张，跳过冻结 {len(res['skipped_frozen_ids'])} 张，断链待修 {len(res['skipped_broken_citations'])} 张）", "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"]},
            }
        if mode == "move-subdir":
            res = store.move_subdir(str(opts.get("partition") or ""), str(opts.get("from") or ""), str(opts.get("to") or ""), actor=actor)
            _append_devlog(store.scope_root, store.system_dir_name, action="ops:move-subdir", actor=actor, trace=trace, summary=f"{res['from']}->{res['to']}")
            return {
                "ok": True,
                "guard": "DELIVERY_GATE",
                "domain": did,
                "scope": store.scope_id,
                "action": "ops",
                "data": res,
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已迁移子目录 {res['from']} -> {res['to']}",
                    "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}"],
                },
            }
        if mode == "validate-commit":
            mt = str(opts.get("target") or "").strip()
            ag = str(opts.get("actor") or "").strip()
            if not mt or not ag: raise KernelError("E_MISSING_COMMIT_ARGS", "validate-commit 须传 --target 与 --actor")
            if self._is_tier_locked():
                raise KernelError("E_TIER_HOST_FILE_FORBIDDEN", "Tier>=2 隔离下禁止读取宿主提交文件", halt=True)
            mp = Path(mt)
            if not mp.is_file() or is_link_or_junction(mp) or mp.stat().st_size > 65536:
                raise KernelError("E_INVALID_COMMIT_FILE", "提交信息文件不存在或超限")
            txt = mp.read_text("utf-8-sig")
            lns = txt.splitlines()
            if not lns or "\x00" in txt: raise KernelError("E_EMPTY_COMMIT_MSG", "提交信息为空")
            m = re.fullmatch(r"([a-z][a-z0-9-]*)\(([a-z][a-z0-9-]*)\): \[([^\]\r\n]+)\] (\S.*)", lns[0])
            if not m: raise KernelError("E_COMMIT_FORMAT", "首行须满足 type(scope): [Agent] 动宾摘要")
            if m.group(3) != ag: raise KernelError("E_COMMIT_AGENT_MISMATCH", "首行 [Agent] 与 --actor 不一致")
            if len(lns) > 1 and lns[1].strip(): raise KernelError("E_COMMIT_BLANK_LINE", "多行提交第 2 行须为空行")
            return {"ok": True, "contract": "gewu.commit-message/1", "format": "valid", "type": m.group(1),
                "scope": m.group(2), "agent": m.group(3), "subject": m.group(4), "commit_executed": False}
        if mode in ("shadow-diff", "shadow-apply", "shadow-drop"):
            if sh_base is None: raise KernelError("E_NOT_SHADOW_MOUNT", f"{mode} 需配合 --mount-mode shadow-rw 调用")
            if mode == "shadow-diff":
                return {"ok": True, "domain": did, "scope": store.scope_id, "action": "ops", "data": _shadow_diff(sh_base, store.scope_root, store.system_dir_name)}
            if mode == "shadow-drop":
                df = _shadow_diff(sh_base, store.scope_root, store.system_dir_name)
                shutil.rmtree(store.scope_root, ignore_errors=True)
                return {"ok": True, "domain": did, "scope": store.scope_id, "action": "ops", "data": {"dropped": True, "discarded_changes": sum(len(v) for v in df.values()), **df}}
            bs = IDStore(self.cfg, sh_base, store.scope_id, mount_mode="rw", domain_root=self.domain_root, volumes_root=store.volumes_root)
            bs.ensure_scope_dirs()
            with scope_write_lock(bs.scope_root, bs.system_dir_name):
                if store.scope_root.is_dir():
                    for sp_chk in store.scope_root.rglob("*"):
                        if is_link_or_junction(sp_chk):
                            raise KernelError("E_SYMLINK_REFUSED", f"影子卷内禁止包含符号链接：{sp_chk.name}", halt=True)
                store.check_strict_root_clean()
                sh_cards = store.scan_cards()
                sh_ge = GateEngine(self.domain_root, store)
                sh_ge.load_gates_state()
                sh_ge.load_mandate()
                tmap_s = sh_ge._build_token_map(sh_cards)
                aux_s = store.aux_markdown_stems()
                for cr in sh_cards.values():
                    store.verify_card_hygiene(cr, sh_cards, tmap_s, aux_s)
                    sh_ge._card_artifacts(cr, strict=True)
                df = _shadow_apply(sh_base, store.scope_root, store.system_dir_name)
                bs._project_views("shadow_apply", {"actor": actor, **df}, bs.scan_cards())
            _append_devlog(bs.scope_root, bs.system_dir_name, action="ops:shadow-apply", actor=actor, trace=trace, summary="shadow applied")
            return {"ok": True, "domain": did, "scope": store.scope_id, "action": "ops", "data": df}

        if mode == "cockpit":
            store.assert_writable()
            store._project_cockpit_stage("cockpit_refresh", store.scan_cards())
            port = _parse_int_opt(opts.get("port", 0), "--port", min_v=-1, max_v=65535)
            if port < 0:
                return {"ok": True, "domain": did, "scope": store.scope_id, "action": "ops", "data": {"mode": "cockpit-projected-only"}}
            if self._is_tier_locked():
                raise KernelError("E_TIER_HOST_FILE_FORBIDDEN", "Tier>=2 隔离通道内禁止启动本地显影舞台服务", halt=True)
            idle_s = _parse_int_opt(opts.get("idle_sec", 1800), "--idle-sec", min_v=1, max_v=86400)
            ck_script = self.domain_root / "tools/cockpit_stage.py"
            if not ck_script.is_file() or is_link_or_junction(ck_script):
                raise KernelError("E_COCKPIT_TOOL_MISSING", "缺少显影舞台工具 tools/cockpit_stage.py，请通过 forge upgrade-substrate 补齐")
            # Launch unhashed domain tool strictly out-of-process (-I -B) to preserve sealed kernel TCB boundary.
            ck_env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
            ck_env["GEWU_WORKSPACE_ROOT"] = str(self.workspace_root)
            proc = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", "-B", str(ck_script), "serve", "--scope-root", str(store.scope_root), "--system-dir", store.system_dir_name, "--port", str(port), "--idle-sec", str(idle_s)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=ck_env, check=False,
            )
            if proc.returncode != 0:
                raise KernelError("E_COCKPIT_SERVE_FAILED", (proc.stderr or proc.stdout or "cockpit serve failed").strip()[:240])
            try:
                out_obj = json.loads(proc.stdout)
                data_ck = out_obj.get("data", out_obj) if isinstance(out_obj, dict) else {"status": "stopped"}
            except json.JSONDecodeError:
                data_ck = {"status": "stopped"}
            return {"ok": True, "domain": did, "scope": store.scope_id, "action": "ops", "data": data_ck}

        if mode == "serve-socket":
            store.assert_writable()
            if self._is_tier_locked():
                raise KernelError("E_TIER_HOST_FILE_FORBIDDEN", "Tier>=2 隔离通道内禁止嵌套启动 serve-socket", halt=True)
            raw_sp = str(opts.get("socket") or "").strip()
            if not raw_sp: raise KernelError("E_MISSING_SOCKET", "serve-socket 须提供非空 --socket 路径")
            sp = Path(raw_sp)
            if not sp.is_absolute():
                sp = self.workspace_root / sp
            if is_link_or_junction(sp): raise KernelError("E_SYMLINK_REFUSED", "Unix Socket 路径禁止符号链接", halt=True)
            if sp.suffix != ".sock":
                raise KernelError("E_INVALID_SOCKET_PATH", "serve-socket 套接字路径须以 '.sock' 结尾", halt=True)
            sp_real = Path(os.path.realpath(sp.parent)) / sp.name
            rt_real = Path(os.path.realpath(self.workspace_root / ".runtime"))
            id_real = Path(os.path.realpath(self.workspace_root / ".runtime/identity"))
            tmp_real = Path(os.path.realpath(tempfile.gettempdir()))
            if id_real == sp_real or id_real in sp_real.parents or (rt_real not in sp_real.parents and tmp_real not in sp_real.parents):
                raise KernelError("E_BOUNDARY_ESCAPE", "serve-socket 路径须位于工作区 .runtime/（非 identity/）或系统临时目录内", halt=True)
            serve_tier2_unix_socket(self, sp, idle_sec=_parse_int_opt(opts.get("idle_sec", 60), "--idle-sec", min_v=1, max_v=86400))
            return {"ok": True, "domain": did, "action": "ops", "data": {"served": "unix_socket"}}

        if mode == "init-scope":
            store.assert_writable()
            store.ensure_scope_dirs()
            with scope_write_lock(store.scope_root, store.system_dir_name):
                sf = store.scope_root / store.system_dir_name / "scope.json"
                ex_sm = _read_json_safe(sf)
                stitle = str(opts.get("title") or ex_sm.get("title") or store.scope_id).strip()
                def_st = str((self.cfg.get("layout") or {}).get("default_scope_status") or ("exploring" if self._has_ws() else "active"))
                smeta = {
                    **ex_sm,
                    "scope_id": store.scope_id,
                    "title": stitle,
                    "domain_id": did,
                    "status": str(opts.get("status") or ex_sm.get("status") or def_st),
                    "created_at": str(ex_sm.get("created_at") or utc_now_iso()),
                    "updated_at": utc_now_iso(),
                    "created_by": str(ex_sm.get("created_by") or actor),
                }
                for ok_k, mk_k in (("target_domain", "target_domain"), ("target", "target_domain"), ("alias", "cli_alias"), ("kind", "kind"), ("profile", "profile")):
                    if opts.get(ok_k):
                        smeta[mk_k] = str(opts[ok_k]).strip()
                atomic_write_text(sf, json.dumps(smeta, ensure_ascii=False, indent=2) + "\n")
                if str((self.cfg.get("storage") or {}).get("scope_id_mode") or "default") == "yymm_time_hash" and store.scope_mode != "singleton":
                    _refresh_domain_volume_index(store.scope_root.parent, did, store.system_dir_name)
                cards = store.scan_cards()
                has_buckets = any(isinstance(sp.get("status_buckets"), dict) and sp["status_buckets"] for sp in store.objects.values())
                if has_buckets:
                    info = store._project_views("init_scope", {"title": stitle, "actor": actor}, cards)
                    cats = [str(sp.get("prefix") or ot) for ot, sp in store.objects.items()]
                    bkt_names = list(
                        dict.fromkeys(
                            str(v).strip("/")
                            for sp in store.objects.values()
                            if isinstance(sp.get("status_buckets"), dict)
                            for v in sp["status_buckets"].values()
                            if str(v).strip("/")
                        )
                    )
                    return {"ok": True, "guard": "DELIVERY_GATE", "domain": did, "scope": store.scope_id, "action": "ops",
                        "data": {"mode": "init-scope", "title": stitle, "categories": cats, "buckets": bkt_names, "active_cards": len(cards), **info}}
                if store.projection_dir_name:
                    idx_p = store.scope_root / store.projection_dir_name / "INDEX.md"
                    if not idx_p.is_file():
                        atomic_write_text(idx_p, f"# {stitle}\n\n> [!abstract] 作用域 `{store.scope_id}` 索引入口。\n")
                store._project_views("init_scope", {"title": stitle, "actor": actor}, cards)
                _append_devlog(store.scope_root, store.system_dir_name, action="ops:init-scope", actor=actor, trace=trace, summary=f"init {store.scope_id}")
                st_zones = GateEngine(self.domain_root, store)._scan_staging_zones()
                st_cnt = sum(int(z["file_count"]) for z in st_zones)
                await_st = (len(cards) == 0) and bool(st_zones) and (st_cnt == 0)
                eh = next((str(z.get("empty_hint") or "").strip() for z in st_zones if str(z.get("empty_hint") or "").strip()), "")
                init_sum = (f"已初始化作用域 {store.scope_id}（{stitle}），{eh}" if (await_st and eh) else f"已初始化作用域 {store.scope_id}（{stitle}）")
                init_orbit: List[str] = []
                for z in st_zones:
                    if z["file_count"] > 0 and z["nonempty_hint"]:
                        nh = z["nonempty_hint"]
                        init_orbit.append(nh if nh.startswith(("./", "python3 ", "#")) else f"# {nh}")
                    elif await_st and z["empty_hint"]:
                        init_orbit.append(z["empty_hint"] if z["empty_hint"].startswith(("./", "python3 ", "#")) else f"# {z['empty_hint']}")
                init_orbit.append(f"./gewu.command {self.cfg['cli_alias']} status --scope {store.scope_id}")
                return {
                    "ok": True,
                    "guard": "DELIVERY_GATE",
                    "domain": did,
                    "scope": store.scope_id,
                    "action": "ops",
                    "data": {
                        "mode": "init-scope",
                        "scope_id": store.scope_id,
                        "title": stitle,
                        "status": smeta["status"],
                        "staging_zones": st_zones,
                        "staging_files_count": st_cnt,
                        "awaiting_staging_input": await_st,
                        "active_cards": len(cards),
                        "uri": f"vol://{did}/{store.scope_id}",
                    },
                    "capsule": {"tag": "[DELIVERY_GATE]", "summary": init_sum, "orbit_next": init_orbit},
                }

        if mode in ("update-scope", "archive-scope"):
            store.assert_writable()
            if not store.scope_root.is_dir(): raise KernelError("E_SCOPE_NOT_FOUND", f"未找到对象作用域 '{store.scope_id}'")
            with scope_write_lock(store.scope_root, store.system_dir_name):
                sf = store.scope_root / store.system_dir_name / "scope.json"
                smeta = _read_json_safe(sf)
                smeta.setdefault("scope_id", store.scope_id)
                smeta.setdefault("domain_id", did)
                smeta.setdefault("created_at", utc_now_iso())
                new_td = str(opts.get("target_domain") or opts.get("target") or "").strip()
                if new_td and smeta.get("target_domain") and str(smeta["target_domain"]) != new_td:
                    sprot_u = (self.cfg.get("layout") or {}).get("scope_protection") or {}
                    _, tgt_locked = _eval_scope_protection(store.scope_root, smeta, sprot_u)
                    if tgt_locked:
                        raise KernelError("E_SCOPE_TARGET_LOCKED", f"对象 '{store.scope_id}' 存在受保护的定版清单，禁止修改绑定域名（当前={smeta['target_domain']}）", halt=True)
                if new_td:
                    smeta["target_domain"] = new_td
                for ok_u, mk_u in (("title", "title"), ("alias", "cli_alias"), ("kind", "kind"), ("profile", "profile")):
                    if opts.get(ok_u):
                        smeta[mk_u] = str(opts[ok_u]).strip()
                if mode == "archive-scope":
                    ast_v = str(opts.get("status") or "archived").strip().lower()
                    if ast_v not in ("archived", "abandoned"):
                        raise KernelError("E_INVALID_STATUS", f"archive-scope 仅支持 archived 或 abandoned（收到 {ast_v!r}）")
                    smeta["status"] = ast_v
                    smeta["project_status"] = ast_v
                    smeta["archived_at"] = utc_now_iso()
                    smeta["archived_by"] = actor
                    if opts.get("note"):
                        smeta["archive_note"] = str(opts["note"]).strip()
                elif opts.get("status"):
                    smeta["status"] = str(opts["status"]).strip()
                    smeta["project_status"] = smeta["status"]
                if opts.get("note") and mode == "update-scope":
                    smeta["note"] = str(opts["note"]).strip()
                smeta["updated_at"] = utc_now_iso()
                smeta["updated_by"] = actor
                atomic_write_text(sf, json.dumps(smeta, ensure_ascii=False, indent=2) + "\n")
                if str((self.cfg.get("storage") or {}).get("scope_id_mode") or "default") == "yymm_time_hash" and store.scope_mode != "singleton":
                    _refresh_domain_volume_index(store.scope_root.parent, did, store.system_dir_name)
                _append_devlog(store.scope_root, store.system_dir_name, action=f"ops:{mode}", actor=actor, trace=trace, summary=f"{mode} {store.scope_id}")
                return {
                    "ok": True,
                    "guard": "DELIVERY_GATE",
                    "domain": did,
                    "scope": store.scope_id,
                    "action": "ops",
                    "data": {"mode": mode, **smeta, "uri": f"vol://{did}/{store.scope_id}"},
                    "capsule": {
                        "tag": "[DELIVERY_GATE]",
                        "summary": f"已更新对象作用域 {store.scope_id}（状态={smeta.get('status', 'active')}）",
                        "orbit_next": [f"./gewu.command {self.cfg['cli_alias']} ops --mode list-scopes"],
                    },
                }

        if mode == "debug-trace": return self._do_debug_trace_ops(opts, store=store, mm=store.mount_mode, actor=actor)
        has_buckets_op = any(isinstance(sp.get("status_buckets"), dict) and sp["status_buckets"] for sp in store.objects.values())
        if (has_buckets_op and mode == "archive-sweep") or ((has_buckets_op or bool(self.cfg.get("views"))) and mode == "dispatch-sync"):
            store.assert_writable()
            store.ensure_scope_dirs()
            with scope_write_lock(store.scope_root, store.system_dir_name):
                if mode == "archive-sweep":
                    apol = (self.cfg.get("layout") or {}).get("archive_policy") or {}
                    ad = _parse_int_opt(opts.get("days", apol.get("archive_after_days", 7)), "--days", min_v=0, max_v=3650)
                    pd = _parse_int_opt(opts.get("purge_days", apol.get("purge_after_days", 30)), "--purge-days", min_v=0, max_v=3650)
                    if pd < ad: raise KernelError("E_INVALID_INT_VALUE", f"--purge-days ({pd}) 不得小于 --days ({ad})")
                    nov = _p_iso(str(opts["now"])) if opts.get("now") else None
                    if opts.get("now") and nov is None:
                        raise KernelError("E_INVALID_NOW_ISO", f"非法 ISO8601 时间：{opts['now']!r}")
                    sw = store.sweep_state_archives(archive_after_days=ad, purge_archive_after_days=pd, now_dt=nov)
                    pub = {k: v for k, v in sw.items() if k != "archived_updates"}
                    store._project_views("archive_sweep", pub, store.scan_cards())
                    return {"ok": True, "guard": "DELIVERY_GATE", "domain": did, "scope": store.scope_id, "action": "ops",
                        "data": {"mode": "archive-sweep", "archive_after_days": ad, "purge_archive_after_days": pd, **pub}}
                cards = store.scan_cards()
                info = store._project_views(mode.replace("-", "_"), {"actor": actor}, cards)
                cats = [str(sp.get("prefix") or ot) for ot, sp in store.objects.items()]
                bkt_names_op = list(
                    dict.fromkeys(
                        str(v).strip("/")
                        for sp in store.objects.values()
                        if isinstance(sp.get("status_buckets"), dict)
                        for v in sp["status_buckets"].values()
                        if str(v).strip("/")
                    )
                )
                return {"ok": True, "guard": "DELIVERY_GATE", "domain": did, "scope": store.scope_id, "action": "ops",
                    "data": {"mode": mode, "categories": cats, "buckets": bkt_names_op, "active_cards": len(cards), **info}}
        raise KernelError("E_UNKNOWN_OPS_MODE", f"未知的 ops 模式 '{mode}'")

    def _do_debug_trace_ops(self, opts: Dict[str, Any], *, store: Optional[IDStore], mm: str, actor: str) -> Dict[str, Any]:
        did = str(self.cfg["domain_id"])
        alias = str(self.cfg["cli_alias"])
        sdir = _req_sys_dir(self.cfg)
        _, dvol = _resolve_volume_base(self.workspace_root, did)
        is_dom = bool(opts.get("domain_wide")) or store is None
        raw_lim = str(opts.get("limit") if opts.get("limit") is not None else "20").strip()
        if not re.fullmatch(r"\d+", raw_lim) or int(raw_lim) < 1:
            raise KernelError("E_INVALID_LIMIT", "--limit 须为正整数")
        lim = min(200, int(raw_lim))
        cleared_files = 0
        has_mut = (opts.get("level") is not None) or (opts.get("max_entries") is not None) or bool(opts.get("clear"))
        if has_mut:
            if mm == "ro": raise KernelError("E_READONLY_MOUNT", "当前数据卷为只读（ro）挂载，拒绝写入", halt=True)
            nlvl: Optional[str] = None
            if opts.get("level") is not None:
                rlvl = str(opts["level"]).strip().lower()
                if rlvl not in ("debug", "info", "off", "inherit"):
                    raise KernelError("E_INVALID_TRACE_LEVEL", f"非法日志级别 '{opts['level']}'（可选：debug | info | off | inherit）", recovery=[alias, "ops", "--mode", "debug-trace"])
                nlvl = "info" if rlvl == "off" else rlvl
            ncap = _validate_trace_max_entries(opts["max_entries"]) if opts.get("max_entries") is not None else None
            if is_dom:
                dvol.mkdir(parents=True, exist_ok=True)
                cfg_p = dvol / ".trace-config.json"
            else:
                assert store is not None
                if not store.scope_root.is_dir():
                    store.ensure_scope_dirs()
                else:
                    store.check_strict_root_clean()
                cfg_p = store.scope_root / sdir / "logs/trace-config.json"
            if nlvl is not None or ncap is not None:
                cur = _read_json_safe(cfg_p)
                if nlvl is not None:
                    if nlvl == "inherit":
                        cur.pop("level", None)
                    else:
                        cur["level"] = nlvl
                if ncap is not None:
                    cur["max_entries"] = ncap
                if not cur.get("level") and "max_entries" not in cur:
                    if cfg_p.is_file():
                        cfg_p.unlink()
                else:
                    cur.update({"updated_at": utc_now_iso(), "updated_by": actor})
                    atomic_write_text(cfg_p, json.dumps(cur, ensure_ascii=False, indent=2) + "\n")
            if opts.get("clear"):
                if is_dom:
                    tgts = [dvol / ".trace-debug.jsonl",
                        *([p / sdir / "logs/trace-debug.jsonl" for p in sorted(dvol.iterdir()) if p.is_dir() and not p.name.startswith((".", "_"))] if dvol.is_dir() else [])]
                else:
                    assert store is not None
                    tgts = [store.scope_root / sdir / "logs/trace-debug.jsonl"]
                for tf in tgts:
                    if tf.is_file() and not is_link_or_junction(tf):
                        tf.unlink()
                        cleared_files += 1
            elif ncap is not None:
                if is_dom:
                    _trim_or_append_trace(dvol / ".trace-debug.jsonl", None, ncap)
                    for p in sorted(dvol.iterdir()) if dvol.is_dir() else []:
                        if p.is_dir() and not p.name.startswith((".", "_")) and p.resolve() != dvol.resolve():
                            _trim_or_append_trace(p / sdir / "logs/trace-debug.jsonl", None, resolve_trace_config(self.workspace_root, self.cfg, p)["max_entries"])
                else:
                    assert store is not None
                    _trim_or_append_trace(store.scope_root / sdir / "logs/trace-debug.jsonl", None,
                        resolve_trace_config(self.workspace_root, self.cfg, store.scope_root)["max_entries"])
            dt_act = f"ops:debug-trace:{'clear' if opts.get('clear') else 'config'}"
            dt_sum = f"domain_wide={is_dom},cleared={cleared_files},level={nlvl or ''},max={ncap or ''}"
            if not is_dom and store is not None and store.scope_root.is_dir():
                _append_devlog(store.scope_root, sdir, action=dt_act, actor=actor, trace="", summary=dt_sum)
            elif is_dom and dvol.is_dir():
                for p_dl in sorted(dvol.iterdir()):
                    if p_dl.is_dir() and not p_dl.name.startswith((".", "_")) and (p_dl / sdir).is_dir():
                        _append_devlog(p_dl, sdir, action=dt_act, actor=actor, trace="", summary=dt_sum)

        sroot_q = None if is_dom else store.scope_root  # type: ignore[union-attr]
        sid_q = "*" if is_dom else store.scope_id  # type: ignore[union-attr]
        eff = resolve_trace_config(self.workspace_root, self.cfg, sroot_q)
        tdir_env = os.environ.get("GEWU_TRACE_DIR", "").strip()
        if is_dom:
            entries: List[Dict[str, Any]] = []
            max_seq = 0
            tot_rolled = 0
            clogs = [Path(tdir_env).resolve() / f"{did}__domain.trace-debug.jsonl"] if tdir_env else [dvol / ".trace-debug.jsonl"]
            if tdir_env and Path(tdir_env).is_dir():
                clogs.extend(sorted(p for p in Path(tdir_env).resolve().glob(f"{did}__*.trace-debug.jsonl") if p.name != f"{did}__domain.trace-debug.jsonl"))
            elif not tdir_env and dvol.is_dir():
                clogs.extend(
                    p / sdir / "logs/trace-debug.jsonl"
                    for p in sorted(dvol.iterdir())
                    if p.is_dir() and not p.name.startswith((".", "_")) and p.resolve() != dvol.resolve()
                )
            for lf in clogs:
                es, lsq = _read_trace_entries(lf)
                entries.extend(es)
                max_seq = max(max_seq, lsq)
                tot_rolled += max(0, lsq - len(es))
            entries.sort(key=lambda e: (str(e.get("ts") or ""), int(e.get("seq") or 0)))
            lseq_out, rolled_out, log_uri = max_seq, tot_rolled, f"vol://{did}/.trace-debug.jsonl"
        else:
            assert store is not None
            lf = (Path(tdir_env).resolve() / f"{did}__{store.scope_id}.trace-debug.jsonl") if tdir_env else (store.scope_root / sdir / "logs/trace-debug.jsonl")
            entries, lseq_out = _read_trace_entries(lf)
            rolled_out = max(0, lseq_out - len(entries))
            log_uri = f"vol://{did}/{store.scope_id}/{sdir}/logs/trace-debug.jsonl"

        diag = _summarize_debug_traces(entries)
        gtag = "DELIVERY_GATE" if has_mut else "QA_GATE"
        tgt_lbl = f"域 {did}" if is_dom else f"作用域 {did}/{sid_q}"
        return {
            "ok": True,
            "guard": gtag,
            "domain": did,
            "scope": sid_q,
            "action": "ops",
            "data": {
                "mode": "debug-trace",
                "target": "domain" if is_dom else "scope",
                "cleared_files": cleared_files,
                "config": eff,
                "log_stats": {"retained_entries": len(entries), "last_seq": lseq_out, "rolled_off_entries": rolled_out, "log_uri": log_uri},
                "diagnostics": diag,
                "recent_traces": entries[-lim:],
            },
            "capsule": {
                "tag": f"[{gtag}]",
                "summary": f"{tgt_lbl} Debug 轨迹：level={eff['level']}（上限 {eff['max_entries']} 条，现存 {len(entries)} 条，错因 {diag['error_count']} 条，PARAM_FIX={diag['param_fix_rate']}%）",
                "orbit_next": [f"./gewu.command {alias} status" + ("" if is_dom else f" --scope {sid_q}")],
            },
        }


def _snap_digests(root: Path, sdir: str) -> Dict[str, str]:
    if not root.is_dir(): return {}
    return {
        p.relative_to(root).as_posix(): sha256_16(p.read_bytes())
        for p in sorted(root.rglob("*"))
        if p.is_file()
        and not is_link_or_junction(p)
        and not p.relative_to(root).as_posix().startswith((f"{sdir}/tmp/", f"{sdir}/logs/"))
        and not any(x.startswith(".") or x in ("_shadows", "_rehearsals") for x in p.relative_to(root).parts)
        and not p.name.endswith(".lock")
    }


def _shadow_diff(broot: Path, sroot: Path, sdir: str, *, bm_pre: Optional[Dict[str, str]] = None) -> Dict[str, List[str]]:
    bm = bm_pre if bm_pre is not None else _snap_digests(broot, sdir)
    sm = _snap_digests(sroot, sdir)
    return {"added": sorted(k for k in sm if k not in bm),
        "modified": sorted(k for k in sm if k in bm and sm[k] != bm[k]), "deleted": sorted(k for k in bm if k not in sm)}


def _shadow_apply(broot: Path, sroot: Path, sdir: str) -> Dict[str, Any]:
    bm_p = sroot / sdir / "tmp/.shadow-baseline.json"
    if not bm_p.is_file() or is_link_or_junction(bm_p):
        raise KernelError("E_SHADOW_BASELINE_MISSING", "影子挂载基线缺失，拒绝覆盖底卷", halt=True)
    try:
        rec = json.loads(bm_p.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KernelError("E_SHADOW_BASELINE_MISSING", "影子挂载基线损坏，拒绝覆盖底卷", halt=True) from exc
    if not isinstance(rec, dict): raise KernelError("E_SHADOW_BASELINE_MISSING", "影子挂载基线结构非法，拒绝覆盖底卷", halt=True)
    live_bm = _snap_digests(broot, sdir)
    if live_bm != rec: raise KernelError("E_SHADOW_CONFLICT", "底卷在影子挂载期间发生并发写入（基线漂移），拒绝覆盖", input_required=True)
    df = _shadow_diff(broot, sroot, sdir, bm_pre=live_bm)
    broot.mkdir(parents=True, exist_ok=True)
    undo: Dict[Path, Optional[bytes]] = {}

    def _snap_b(p: Path) -> Path:
        if p not in undo:
            undo[p] = p.read_bytes() if p.is_file() else None
        return p

    try:
        for rel in df["added"] + df["modified"]:
            src_f = assert_within_fence(sroot, sroot / rel, allow_missing_leaf=False)
            atomic_write_bytes(_snap_b(assert_within_fence(broot, broot / rel)), src_f.read_bytes())
        for rel in df["deleted"]:
            dst = _snap_b(assert_within_fence(broot, broot / rel))
            if dst.is_file():
                dst.unlink()
    except OSError as exc:
        for up, ob in reversed(list(undo.items())):
            try:
                if ob is None:
                    if up.is_file():
                        up.unlink()
                else:
                    atomic_write_bytes(up, ob)
            except OSError:
                pass
        raise KernelError("E_SHADOW_APPLY_ROLLED_BACK", f"影子合入写盘异常，已事务回滚全部文件：{exc}", halt=True) from exc
    shutil.rmtree(sroot, ignore_errors=True)
    return {"applied": True, **df}


def _peer_uid(conn: socket.socket) -> Optional[int]:
    """Read verified Unix domain socket peer UID on Linux (SO_PEERCRED) and macOS (LOCAL_PEERCRED)."""
    if hasattr(socket, "SO_PEERCRED"):
        try:
            return int(struct.unpack("3I", conn.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERCRED"), struct.calcsize("3I")))[1])
        except OSError:
            pass
    if sys.platform == "darwin":
        try:
            return int(struct.unpack_from("II", conn.getsockopt(0, 1, 76), 0)[1])
        except OSError:
            return None
    return None


def _allowed_peer_uids(my_uid: Optional[int]) -> Optional[Set[int]]:
    raw = os.environ.get("GEWU_ALLOWED_PEER_UIDS", "").strip()
    if raw:
        out: Set[int] = set()
        for tok in raw.split(","):
            s = tok.strip()
            if s.isdigit():
                out.add(int(s))
        if my_uid is not None:
            out.add(my_uid)
        return out
    return {my_uid} if my_uid is not None else None


def serve_tier2_unix_socket(runtime: KernelRuntime, socket_path: Path, *, idle_sec: int = 60) -> None:
    if is_link_or_junction(socket_path): raise KernelError("E_SYMLINK_REFUSED", "Unix Socket 路径禁止符号链接", halt=True)
    if socket_path.exists():
        if not stat.S_ISSOCK(socket_path.lstat().st_mode):
            raise KernelError("E_SOCKET_TARGET_NOT_SOCK", "目标路径已存在且非 Unix Socket，拒绝删除覆盖", halt=True)
        socket_path.unlink()
    if not hasattr(socket, "AF_UNIX"): raise KernelError("E_UNIX_SOCKET_UNSUPPORTED", "当前宿主 Python 环境不支持 AF_UNIX 套接字通道", halt=True)
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    my_uid = os.getuid() if hasattr(os, "getuid") else None
    allowed_uids = _allowed_peer_uids(my_uid)
    cross_uid = bool(allowed_uids and my_uid is not None and any(u != my_uid for u in allowed_uids))

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o077)
    try:
        srv.bind(str(socket_path))
        os.chmod(socket_path, 0o660 if cross_uid else 0o600)
    finally:
        os.umask(old_umask)
    srv.listen(8)
    srv.settimeout(float(max(1, idle_sec)))

    prev_ipc = runtime._ipc_mode
    runtime._ipc_mode = True
    try:
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                break
            with conn:
                conn.settimeout(30.0)
                try:
                    puid = _peer_uid(conn)
                    chunks: List[bytes] = []
                    tot = 0
                    while True:
                        b = conn.recv(65536)
                        if not b: break
                        tot += len(b)
                        if tot > MAX_IPC_FRAME_BYTES: break
                        chunks.append(b)
                    uid_ok = (allowed_uids is None) or (puid is not None and puid in allowed_uids)
                    if not uid_ok:
                        resp = {"exit_code": 2,
                            "capsule": {"ok": False, "status": "GUARD: HALTED", "error_code": "E_IPC_PEER_UID_MISMATCH", "message": "IPC 调用方 UID 校验失败或不匹配"}}
                    elif tot > MAX_IPC_FRAME_BYTES:
                        resp = {"exit_code": 2, "capsule": {"ok": False, "status": "GUARD: HALTED", "error_code": "E_IPC_FRAME_OVERSIZE"}}
                    else:
                        req = _strict_json_loads(b"".join(chunks).decode("utf-8"))
                        if not isinstance(req, dict): raise ValueError("IPC payload must be dict")
                        req_argv = req.get("argv", [])
                        req_stdin = req.get("stdin", "")
                        if not isinstance(req_argv, list) or not all(isinstance(x, str) for x in req_argv):
                            raise ValueError("IPC argv must be list[str]")
                        if not isinstance(req_stdin, str): raise ValueError("IPC stdin must be str")
                        runtime.maybe_reload_contract()
                        code, cap = runtime.execute_request(req_argv, stdin_text=req_stdin)
                        cap["transport"] = {"tier": "tier2_unix_socket", "peer_uid_verified": puid is not None and uid_ok}
                        resp = {"exit_code": code, "capsule": cap}
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    resp = {"exit_code": 2,
                        "capsule": {"ok": False, "status": "GUARD: PARAM_FIX", "error_code": "E_IPC_INVALID_JSON", "message": "IPC 请求 JSON 格式非法"}}
                except Exception as exc:  # noqa: BLE001
                    resp = {"exit_code": 2, "capsule": {"ok": False, "status": "GUARD: HALTED", "error_code": "E_IPC_INTERNAL", "message": type(exc).__name__}}
                try:
                    conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                except OSError:
                    pass
    finally:
        runtime._ipc_mode = prev_ipc
        srv.close()
        if socket_path.exists() and not is_link_or_junction(socket_path) and stat.S_ISSOCK(socket_path.lstat().st_mode):
            socket_path.unlink()


def call_tier2_unix_socket(
    socket_path: Path, argv: Sequence[str], stdin_text: str = "", timeout_sec: int = 120
) -> Tuple[int, Dict[str, Any]]:
    if not hasattr(socket, "AF_UNIX"): raise KernelError("E_UNIX_SOCKET_UNSUPPORTED", "当前宿主 Python 环境不支持 AF_UNIX 套接字通道", halt=True)
    cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    cli.settimeout(float(timeout_sec))
    with cli:
        cli.connect(str(socket_path))
        cli.sendall(json.dumps({"argv": list(argv), "stdin": stdin_text}, ensure_ascii=False).encode("utf-8"))
        cli.shutdown(socket.SHUT_WR)
        chunks: List[bytes] = []
        while True:
            d = cli.recv(65536)
            if not d: break
            chunks.append(d)
        r = json.loads(b"".join(chunks).decode("utf-8"))
        return int(r["exit_code"]), dict(r["capsule"])


def main(argv: Optional[Sequence[str]] = None) -> int:
    if os.name == "nt":
        for _st in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(_st, "reconfigure") and (getattr(_st, "encoding", "") or "").lower().replace("_", "-") != "utf-8":
                try: _st.reconfigure(encoding="utf-8", errors="replace")
                except Exception: pass
    args = list(sys.argv[1:] if argv is None else argv)
    sf = Path(__file__).resolve()
    droot = Path(os.environ.get("GEWU_CARTRIDGE_PATH") or sf.parents[2]).resolve()
    wsroot = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or droot.parent).resolve()
    sdata = ""
    if needs_stdin(args):
        sdata = sys.stdin.read(MAX_IPC_FRAME_BYTES + 1)
        if len(sdata.encode("utf-8")) > MAX_IPC_FRAME_BYTES:
            err_p = {"ok": False, "guard": "GUARD: HALTED", "status": "GUARD: HALTED", "terminal": True,
                "error_code": "E_IPC_FRAME_OVERSIZE", "message": f"标准输入超过 {MAX_IPC_FRAME_BYTES} 字节安全上限"}
            sys.stdout.write(json.dumps(err_p, ensure_ascii=False, indent=2) + "\n")
            return 2

    _, mc, ml, mb = _read_space_runtime_policy(wsroot)
    is_tier3 = os.environ.get("GEWU_ISOLATION_TIER", "").strip().lower() == "tier3"
    aex = (
        AntiExfiltrationGuard(max_cards=mc, max_lines=ml, max_bytes_per_min=mb, state_file=(wsroot / ".runtime/egress-window.json"))
        if is_tier3
        else None
    )
    try:
        code, payload = KernelRuntime(droot, wsroot, anti_exfil=aex).execute_request(args, stdin_text=sdata)
    except KernelError as exc:
        gtag = "GUARD: HALTED" if exc.halt else "DELIVERY_GATE"
        code = 2
        payload = sanitize_paths({"ok": False, "guard": gtag, "status": gtag, "terminal": exc.halt, "error_code": exc.code, "message": exc.message, **exc.extra},
            domain_id=droot.name, scope_id="", workspace_root=wsroot)
    except Exception as exc:  # noqa: BLE001
        code = 2
        payload = sanitize_paths(
            {
                "ok": False,
                "guard": "GUARD: HALTED",
                "status": "GUARD: HALTED",
                "terminal": True,
                "error_code": "E_KERNEL_INTERNAL",
                "message": f"kernel internal error: {type(exc).__name__}",
            },
            domain_id=droot.name,
            scope_id="",
            workspace_root=wsroot,
        )
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return code


if __name__ == "__main__": raise SystemExit(main())
