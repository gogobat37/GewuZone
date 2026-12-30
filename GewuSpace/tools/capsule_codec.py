#!/usr/bin/env python3
"""Signed CAS 4MB Delta Capsule Codec & Node Ed25519 Identity (Batch 5 / SYS-Track-D).

Pure Python 3.9+ stdlib + OpenSSL Ed25519 + zstd (zlib fallback):
- Node cryptographic identity strictly lives in `<runtime_root>/node-identity/` (0600/0700),
  never exposed inside host `<data_root>` (`gewu-data`).
- Content-addressed 4MB chunking (`CASChunkStore`) for deduplicated delta sync.
- Three capsule protocols:
  1. `domain`: forbids `runtime/` payloads (`E_DOMAIN_CAPSULE_RUNTIME_FORBIDDEN`), installs to
     `.gewu/domains/<domain_id>/` (0444) while preserving receiver's local `usecases/*.md`.
  2. `pack`: zero-`.venv` cross-arch source bundle; resets status to `draft` and forces
     `GewuAudit` dual-surface scan before approval.
  3. `deliverable`: strips staging/workbench/IDE directories (`05-dropzone`, `00-dropzone`,
     `60-workbench`, `.obsidian`, `.git`); consumes via `mount` (`_peer-mounts/<sender>__<topic>/`
     0444 read-only bookshelf, default) or `ingraft` (`pre-peer-accept` Git snapshot + atomic merge).
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple
import zlib


@contextmanager
def _safe_temp_dir(prefix: str = "gw-", dir: Optional[str] = None) -> Iterator[str]:
    """Windows sandbox ACL-safe temporary directory: cleanup errors never abort callers."""
    tdir = tempfile.mkdtemp(prefix=prefix, dir=dir)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir)
        except OSError:
            try:
                if not os.path.islink(tdir):
                    os.chmod(tdir, 0o700)
            except OSError:
                pass
            try:
                for r_dir, dnames, fnames in os.walk(tdir, followlinks=False):
                    for dn in dnames:
                        dp = os.path.join(r_dir, dn)
                        if not os.path.islink(dp):
                            try:
                                os.chmod(dp, 0o700)
                            except OSError:
                                pass
                    for fn in fnames:
                        fp = os.path.join(r_dir, fn)
                        if not os.path.islink(fp):
                            try:
                                os.chmod(fp, 0o600)
                            except OSError:
                                pass
            except OSError:
                pass
            try:
                shutil.rmtree(tdir, ignore_errors=True)
            except OSError:
                pass

CAPSULE_SCHEMA = "gewu.capsule/v1"
CHUNK_SIZE = 4 * 1024 * 1024
VALID_CAPSULE_KINDS = frozenset({"domain", "pack", "deliverable"})
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9\u4e00-\u9fff._-]+")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_DELIVERABLE_STRIP_DIRS = frozenset({
    "05-dropzone",
    "00-dropzone",
    "G01-dropzone",
    "G01a-dropzone",
    "K02-workbench",
    "M02-workbench",
    "60-workbench",
    ".obsidian",
    ".git",
    ".gewu",
    "_peer-mounts",
    "__pycache__",
})
_PACK_STRIP_DIRS = frozenset({".venv", "venv", "__pycache__", ".git", ".pytest_cache"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _chmod_safe(path: Path, mode: int, fallback: Optional[int] = None) -> None:
    if _is_link(path):
        return
    try:
        os.chmod(path, mode)
    except PermissionError:
        if fallback is not None:
            try:
                os.chmod(path, fallback)
            except OSError:
                pass
    except OSError:
        pass


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _safe_slug(raw: str, default: str = "item") -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", str(raw or "").strip()).strip("-.")
    return (cleaned[:64] or default)


def _validate_rel_path(rel: str) -> str:
    s = str(rel or "").replace("\\", "/").strip("/")
    if not s or s.startswith("/") or ":" in s:
        raise ValueError(f"E_CAPSULE_BAD_PATH: 非法相对路径 {rel!r}")
    parts = s.split("/")
    if any(pt in ("", ".", "..") for pt in parts):
        raise ValueError(f"E_CAPSULE_BAD_PATH: 路径越界 {rel!r}")
    return "/".join(parts)


# ---------------------------------------------------------------------------
# Cross-Platform ECDSA P-256 (OpenSSL when available + Zero-Dependency Stdlib Fallback)
# ---------------------------------------------------------------------------

_P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_P256_A = _P256_P - 3
_P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_P256_G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)
_P256_SPKI_PREFIX = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")
_P256_PKCS8_PREFIX = bytes.fromhex("3041020100301306072a8648ce3d020106082a8648ce3d030107042730250201010420")


def _find_openssl_bin() -> Optional[str]:
    found = shutil.which("openssl")
    if found:
        return found
    if os.name == "nt":
        for cand in (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/usr/bin/openssl.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/mingw64/bin/openssl.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Git/usr/bin/openssl.exe",
        ):
            if cand.is_file():
                return str(cand)
    return None


def _ec_add(p1: Optional[Tuple[int, int]], p2: Optional[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % _P256_P == 0:
            return None
        lam = (3 * x1 * x1 + _P256_A) * pow((2 * y1) % _P256_P, _P256_P - 2, _P256_P) % _P256_P
    else:
        lam = (y2 - y1) * pow((x2 - x1) % _P256_P, _P256_P - 2, _P256_P) % _P256_P
    x3 = (lam * lam - x1 - x2) % _P256_P
    y3 = (lam * (x1 - x3) - y1) % _P256_P
    return (x3, y3)


def _ec_mul(k: int, pt: Tuple[int, int]) -> Optional[Tuple[int, int]]:
    res: Optional[Tuple[int, int]] = None
    addend: Optional[Tuple[int, int]] = pt
    kk = k % _P256_N
    while kk > 0:
        if kk & 1:
            res = _ec_add(res, addend)
        addend = _ec_add(addend, addend)
        kk >>= 1
    return res


def _pem_wrap(label: str, der: bytes) -> str:
    b64 = base64.b64encode(der).decode("ascii")
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"


def _pem_unwrap(pem: str) -> bytes:
    lines = [ln.strip() for ln in str(pem or "").splitlines() if ln.strip() and not ln.strip().startswith("-----")]
    return base64.b64decode("".join(lines))


def _der_int(v: int) -> bytes:
    raw = v.to_bytes((v.bit_length() + 7) // 8 or 1, "big")
    if raw[0] & 0x80:
        raw = b"\x00" + raw
    return b"\x02" + bytes([len(raw)]) + raw


def _parse_der_sig(der: bytes) -> Optional[Tuple[int, int]]:
    if len(der) < 8 or der[0] != 0x30:
        return None
    idx = 2 if der[1] < 0x80 else (2 + (der[1] & 0x7F))
    if idx >= len(der) or der[idx] != 0x02:
        return None
    r_len = der[idx + 1]
    r_end = idx + 2 + r_len
    if r_end >= len(der) or der[r_end] != 0x02:
        return None
    s_len = der[r_end + 1]
    s_end = r_end + 2 + s_len
    if s_end != len(der):
        return None
    r = int.from_bytes(der[idx + 2:r_end], "big")
    s = int.from_bytes(der[r_end + 2:s_end], "big")
    return (r, s)


def _py_p256_keygen() -> Tuple[str, str]:
    d = secrets.randbelow(_P256_N - 1) + 1
    pub = _ec_mul(d, _P256_G)
    assert pub is not None
    pub_der = _P256_SPKI_PREFIX + b"\x04" + pub[0].to_bytes(32, "big") + pub[1].to_bytes(32, "big")
    priv_der = _P256_PKCS8_PREFIX + d.to_bytes(32, "big")
    return _pem_wrap("PRIVATE KEY", priv_der), _pem_wrap("PUBLIC KEY", pub_der)


def _py_p256_parse_priv(pem: str) -> Optional[int]:
    try:
        der = _pem_unwrap(pem)
    except Exception:
        return None
    # Both PKCS#8 and SEC1 P-256 private keys embed `02 01 01 04 20 <32-byte d>`
    marker = b"\x02\x01\x01\x04\x20"
    pos = der.find(marker)
    if pos < 0 or pos + len(marker) + 32 > len(der):
        return None
    d = int.from_bytes(der[pos + len(marker):pos + len(marker) + 32], "big")
    return d if (1 <= d < _P256_N) else None


def _py_p256_parse_pub(pem: str) -> Optional[Tuple[int, int]]:
    try:
        der = _pem_unwrap(pem)
    except Exception:
        return None
    if len(der) >= 65 and der[-65] == 0x04:
        x = int.from_bytes(der[-64:-32], "big")
        y = int.from_bytes(der[-32:], "big")
        if (y * y - (x * x * x + _P256_A * x + 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B)) % _P256_P == 0:
            return (x, y)
    return None


def _py_p256_sign(priv_pem: str, payload: bytes) -> str:
    d = _py_p256_parse_priv(priv_pem)
    if d is None:
        raise RuntimeError("E_PY_SIGN_UNSUPPORTED_KEY: 非 P-256 私钥且本机缺少 openssl")
    z = int.from_bytes(hashlib.sha256(payload).digest(), "big")
    for _ in range(32):
        k = secrets.randbelow(_P256_N - 1) + 1
        pt = _ec_mul(k, _P256_G)
        if pt is None:
            continue
        r = pt[0] % _P256_N
        if r == 0:
            continue
        s = (pow(k, _P256_N - 2, _P256_N) * (z + r * d)) % _P256_N
        if s == 0:
            continue
        body = _der_int(r) + _der_int(s)
        sig_der = b"\x30" + bytes([len(body)]) + body
        return base64.b64encode(sig_der).decode("ascii")
    raise RuntimeError("E_PY_SIGN_FAILED")


def _py_p256_verify(pub_pem: str, payload: bytes, sig_raw: bytes) -> bool:
    pub = _py_p256_parse_pub(pub_pem)
    rs = _parse_der_sig(sig_raw)
    if pub is None or rs is None:
        return False
    r, s = rs
    if not (1 <= r < _P256_N and 1 <= s < _P256_N):
        return False
    z = int.from_bytes(hashlib.sha256(payload).digest(), "big")
    w = pow(s, _P256_N - 2, _P256_N)
    u1 = (z * w) % _P256_N
    u2 = (r * w) % _P256_N
    pt = _ec_add(_ec_mul(u1, _P256_G), _ec_mul(u2, pub))
    return pt is not None and (pt[0] % _P256_N) == r


# ---------------------------------------------------------------------------
# Node Identity (strictly inside container-private runtime_root)
# ---------------------------------------------------------------------------

def ensure_node_identity(runtime_root: Path, alias: str = "") -> Dict[str, Any]:
    """Generate or load ECDSA P-256 node identity under `<runtime_root>/node-identity/` (0700/0600)."""
    id_dir = runtime_root.resolve() / "node-identity"
    id_dir.mkdir(parents=True, exist_ok=True)
    _chmod_safe(id_dir, 0o700)

    priv_p = id_dir / "ed25519_private.pem"
    pub_p = id_dir / "ed25519_public.pem"
    meta_p = id_dir / "node.json"

    if not priv_p.is_file() or not pub_p.is_file():
        openssl_bin = _find_openssl_bin()
        if openssl_bin:
            # Prefer cross-platform ECDSA P-256 (works identically on macOS LibreSSL, Linux OpenSSL 1.1/3, Windows OpenSSL)
            r1 = subprocess.run(
                [openssl_bin, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(priv_p)],
                capture_output=True, text=True, check=False, timeout=15,
            )
            if r1.returncode == 0:
                _chmod_safe(priv_p, 0o600)
                r2 = subprocess.run(
                    [openssl_bin, "ec", "-in", str(priv_p), "-pubout", "-out", str(pub_p)],
                    capture_output=True, text=True, check=False, timeout=15,
                )
                if r2.returncode != 0:
                    r2 = subprocess.run(
                        [openssl_bin, "pkey", "-in", str(priv_p), "-pubout", "-out", str(pub_p)],
                        capture_output=True, text=True, check=False, timeout=15,
                    )
                if r2.returncode != 0:
                    priv_pem_py, pub_pem_py = _py_p256_keygen()
                    priv_p.write_bytes(priv_pem_py.encode("utf-8"))
                    pub_p.write_bytes(pub_pem_py.encode("utf-8"))
            else:
                priv_pem_py, pub_pem_py = _py_p256_keygen()
                priv_p.write_bytes(priv_pem_py.encode("utf-8"))
                pub_p.write_bytes(pub_pem_py.encode("utf-8"))
        else:
            # Zero-dependency pure-Python ECDSA P-256 fallback (native Windows without openssl.exe!)
            priv_pem_py, pub_pem_py = _py_p256_keygen()
            priv_p.write_bytes(priv_pem_py.encode("utf-8"))
            pub_p.write_bytes(pub_pem_py.encode("utf-8"))
        _chmod_safe(priv_p, 0o600)
        _chmod_safe(pub_p, 0o644)

    pub_pem = pub_p.read_text("utf-8").strip() + "\n"
    node_id = "nd-" + hashlib.sha256(pub_pem.encode("utf-8")).hexdigest()[:16]

    existing: Dict[str, Any] = {}
    if meta_p.is_file() and not _is_link(meta_p):
        try:
            existing = json.loads(meta_p.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = {}

    eff_alias = (
        str(alias or "").strip()
        or str(os.environ.get("GEWU_NODE_ALIAS") or "").strip()
        or str(existing.get("alias") or "").strip()
        or f"{node_id}@gewu"
    )
    meta = {
        "schema": "gewu.node-identity/v1",
        "node_id": node_id,
        "alias": eff_alias,
        "public_key_pem": pub_pem,
        "created_at": str(existing.get("created_at") or _utc_now()),
    }
    if existing != meta:
        fd, tmp = tempfile.mkstemp(prefix=".nid-", suffix=".tmp", dir=str(id_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
                fp.flush()
                os.fsync(fp.fileno())
            _chmod_safe(Path(tmp), 0o600)
            os.replace(tmp, meta_p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    return {**meta, "private_key_path": str(priv_p), "public_key_path": str(pub_p)}


def sign_bytes(priv_key_path: Path, payload: bytes) -> str:
    """Sign raw bytes with node private key (OpenSSL ECDSA P-256/Ed25519, or pure-Python P-256 fallback)."""
    openssl_bin = _find_openssl_bin()
    if not openssl_bin:
        return _py_p256_sign(Path(priv_key_path).read_text("utf-8"), payload)
    with _safe_temp_dir(prefix="gewu-sign-") as td:
        in_f = Path(td) / "msg.bin"
        sig_f = Path(td) / "sig.bin"
        in_f.write_bytes(payload)
        res = subprocess.run(
            [openssl_bin, "dgst", "-sha256", "-sign", str(priv_key_path), "-out", str(sig_f), str(in_f)],
            capture_output=True, text=True, check=False, timeout=15,
        )
        if res.returncode != 0:
            res = subprocess.run(
                [openssl_bin, "pkeyutl", "-sign", "-inkey", str(priv_key_path), "-rawin", "-in", str(in_f), "-out", str(sig_f)],
                capture_output=True, text=True, check=False, timeout=15,
            )
        if res.returncode != 0:
            return _py_p256_sign(Path(priv_key_path).read_text("utf-8"), payload)
        return base64.b64encode(sig_f.read_bytes()).decode("ascii")


def verify_bytes(pub_key_pem: str, payload: bytes, sig_b64: str) -> bool:
    """Verify signature over raw bytes (OpenSSL ECDSA P-256/Ed25519, or pure-Python P-256 fallback)."""
    if not pub_key_pem or not sig_b64:
        return False
    try:
        sig_raw = base64.b64decode(sig_b64, validate=True)
    except ValueError:
        return False
    openssl_bin = _find_openssl_bin()
    if not openssl_bin:
        return _py_p256_verify(pub_key_pem, payload, sig_raw)
    with _safe_temp_dir(prefix="gewu-vfy-") as td:
        pub_f = Path(td) / "pub.pem"
        in_f = Path(td) / "msg.bin"
        sig_f = Path(td) / "sig.bin"
        pub_f.write_text(pub_key_pem.strip() + "\n", encoding="utf-8")
        in_f.write_bytes(payload)
        sig_f.write_bytes(sig_raw)
        res = subprocess.run(
            [openssl_bin, "dgst", "-sha256", "-verify", str(pub_f), "-signature", str(sig_f), str(in_f)],
            capture_output=True, text=True, check=False, timeout=15,
        )
        if res.returncode == 0:
            return True
        res2 = subprocess.run(
            [openssl_bin, "pkeyutl", "-verify", "-pubin", "-inkey", str(pub_f), "-rawin", "-in", str(in_f), "-sigfile", str(sig_f)],
            capture_output=True, text=True, check=False, timeout=15,
        )
        if res2.returncode == 0:
            return True
    return _py_p256_verify(pub_key_pem, payload, sig_raw)


# ---------------------------------------------------------------------------
# CAS 4MB Chunk Store (zstd with zlib fallback)
# ---------------------------------------------------------------------------

def _compress_chunk(raw: bytes) -> Tuple[bytes, str]:
    zstd_bin = shutil.which("zstd")
    if zstd_bin:
        res = subprocess.run(
            [zstd_bin, "-q", "-3", "-c"],
            input=raw, capture_output=True, check=False, timeout=30,
        )
        if res.returncode == 0:
            return res.stdout, "zstd"
    return zlib.compress(raw, level=6), "zlib"


def _decompress_chunk(comp: bytes, codec: str, *, max_bytes: int = CHUNK_SIZE) -> bytes:
    limit = max(1, int(max_bytes))
    if codec == "zstd":
        zstd_bin = shutil.which("zstd")
        if not zstd_bin:
            raise RuntimeError("E_ZSTD_MISSING: 需要 zstd 解压分块")
        proc = subprocess.Popen(
            [zstd_bin, "-q", "-d", "-c"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        out_chunks: List[bytes] = []
        total = 0
        def _feed() -> None:
            try:
                proc.stdin.write(comp)
            except OSError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        import threading as _th
        feeder = _th.Thread(target=_feed, daemon=True)
        feeder.start()
        try:
            while True:
                buf = proc.stdout.read(min(65536, limit + 1 - total))
                if not buf:
                    break
                total += len(buf)
                if total > limit:
                    proc.kill()
                    proc.wait(timeout=5)
                    raise ValueError(f"E_CHUNK_DECOMPRESS_LIMIT: 分块解压体积超出上限（>{limit} 字节）")
                out_chunks.append(buf)
            err_b = proc.stderr.read(4096)
            rc = proc.wait(timeout=30)
        finally:
            feeder.join(timeout=2)
        if rc != 0:
            raise ValueError(f"E_CHUNK_DECOMPRESS_FAILED: {err_b.decode('utf-8', errors='replace')[:200]}")
        return b"".join(out_chunks)
    if codec == "zlib":
        dobj = zlib.decompressobj()
        raw = dobj.decompress(comp, limit + 1)
        if len(raw) > limit or dobj.unconsumed_tail:
            raise ValueError(f"E_CHUNK_DECOMPRESS_LIMIT: 分块解压体积超出上限（>{limit} 字节）")
        tail = dobj.flush(limit + 1 - len(raw))
        raw += tail
        if len(raw) > limit:
            raise ValueError(f"E_CHUNK_DECOMPRESS_LIMIT: 分块解压体积超出上限（>{limit} 字节）")
        return raw
    if codec == "raw":
        if len(comp) > limit:
            raise ValueError(f"E_CHUNK_DECOMPRESS_LIMIT: 原始分块体积超出上限（>{limit} 字节）")
        return comp
    raise ValueError(f"E_UNKNOWN_CODEC: {codec!r}")


class CASChunkStore:
    """Content-addressed 4MB chunk store under `<runtime_root>/cas/chunks/`."""

    def __init__(self, chunks_dir: Path) -> None:
        self.chunks_dir = chunks_dir.resolve()
        self.chunks_dir.mkdir(parents=True, exist_ok=True)
        _chmod_safe(self.chunks_dir, 0o700)

    def _find_path(self, sha256_hex: str) -> Optional[Tuple[Path, str]]:
        if not _SHA256_RE.fullmatch(sha256_hex):
            return None
        for ext, codec in ((".zst", "zstd"), (".zlb", "zlib"), (".raw", "raw")):
            p = self.chunks_dir / f"{sha256_hex}{ext}"
            if p.is_file() and not _is_link(p):
                return p, codec
        return None

    def has(self, sha256_hex: str) -> bool:
        return self._find_path(sha256_hex) is not None

    def put_raw(self, raw: bytes) -> Tuple[str, int, str]:
        h = hashlib.sha256(raw).hexdigest()
        ex = self._find_path(h)
        if ex is not None:
            return h, ex[0].stat().st_size, ex[1]
        comp, codec = _compress_chunk(raw)
        ext = ".zst" if codec == "zstd" else ".zlb"
        dst = self.chunks_dir / f"{h}{ext}"
        fd, tmp = tempfile.mkstemp(prefix=".cas-", suffix=".tmp", dir=str(self.chunks_dir))
        try:
            with os.fdopen(fd, "wb") as fp:
                fp.write(comp)
                fp.flush()
                os.fsync(fp.fileno())
            _chmod_safe(Path(tmp), 0o600)
            os.replace(tmp, dst)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return h, len(comp), codec

    def put_compressed(self, sha256_hex: str, comp: bytes, codec: str) -> Tuple[bool, str]:
        if not _SHA256_RE.fullmatch(sha256_hex):
            return False, "E_INVALID_CHUNK_HASH"
        if self.has(sha256_hex):
            return True, "already_present"
        try:
            raw = _decompress_chunk(comp, codec)
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
        if hashlib.sha256(raw).hexdigest() != sha256_hex:
            return False, "E_CHUNK_HASH_MISMATCH"
        ext = ".zst" if codec == "zstd" else (".zlb" if codec == "zlib" else ".raw")
        dst = self.chunks_dir / f"{sha256_hex}{ext}"
        fd, tmp = tempfile.mkstemp(prefix=".cas-", suffix=".tmp", dir=str(self.chunks_dir))
        try:
            with os.fdopen(fd, "wb") as fp:
                fp.write(comp)
                fp.flush()
                os.fsync(fp.fileno())
            _chmod_safe(Path(tmp), 0o600)
            os.replace(tmp, dst)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return True, "stored"

    def get_compressed(self, sha256_hex: str) -> Tuple[bytes, str]:
        ex = self._find_path(sha256_hex)
        if ex is None:
            raise FileNotFoundError(f"E_CHUNK_MISSING: {sha256_hex}")
        return ex[0].read_bytes(), ex[1]

    def get_raw(self, sha256_hex: str) -> bytes:
        comp, codec = self.get_compressed(sha256_hex)
        raw = _decompress_chunk(comp, codec)
        if hashlib.sha256(raw).hexdigest() != sha256_hex:
            raise ValueError(f"E_CHUNK_CORRUPTED: {sha256_hex}")
        return raw


# ---------------------------------------------------------------------------
# Capsule Packing & Verification
# ---------------------------------------------------------------------------

def _iter_source_files(root: Path, *, kind: str) -> List[Tuple[str, Path]]:
    items: List[Tuple[str, Path]] = []
    for cur, dnames, fnames in os.walk(root, topdown=True, followlinks=False):
        cp = Path(cur)
        rel_dir = "" if cp == root else cp.relative_to(root).as_posix()
        kept_dirs: List[str] = []
        for dn in sorted(dnames):
            dp = cp / dn
            if _is_link(dp):
                continue
            if kind == "deliverable" and (dn in _DELIVERABLE_STRIP_DIRS or dn.startswith(".")):
                continue
            if kind == "pack" and dn in _PACK_STRIP_DIRS:
                continue
            if kind == "domain" and (dn in ("runtime", ".git", "__pycache__", ".venv") or (rel_dir == "" and dn == "runtime")):
                continue
            kept_dirs.append(dn)
        dnames[:] = kept_dirs

        for fn in sorted(fnames):
            fp = cp / fn
            if _is_link(fp) or not fp.is_file():
                continue
            if fn.endswith((".pyc", ".pyo")) or fn == ".DS_Store":
                continue
            rel = fp.relative_to(root).as_posix()
            items.append((rel, fp))
    return items


def pack_capsule(
    *,
    kind: str,
    source_root: Path,
    identity: Mapping[str, Any],
    chunk_store: CASChunkStore,
    title: str = "",
    domain_id: str = "",
    pack_id: str = "",
    topic: str = "",
    extra_meta: Optional[Mapping[str, Any]] = None,
) -> Tuple[Dict[str, Any], str, Dict[str, Any]]:
    """Pack a sanitized directory into CAS 4MB chunks + signed canonical manifest."""
    if kind not in VALID_CAPSULE_KINDS:
        raise ValueError(f"E_INVALID_CAPSULE_KIND: {kind!r}")
    src = source_root.resolve()
    if not src.is_dir() or _is_link(src):
        raise FileNotFoundError(f"E_CAPSULE_SOURCE_MISSING: {src}")

    if kind == "pack" and not (src / "PACK.yaml").is_file():
        raise ValueError("E_PACK_MANIFEST_MISSING: Pack 胶囊缺少顶层 PACK.yaml")

    files_meta: List[Dict[str, Any]] = []
    all_chunk_hashes: List[str] = []
    seen_chunks: Set[str] = set()
    total_raw = 0
    total_comp = 0
    devlog_entries = 0

    for rel, fp in _iter_source_files(src, kind=kind):
        rel_clean = _validate_rel_path(rel)
        f_hash = hashlib.sha256()
        f_chunks: List[str] = []
        f_size = 0
        with fp.open("rb") as fh:
            while True:
                buf = fh.read(CHUNK_SIZE)
                if not buf:
                    break
                f_size += len(buf)
                f_hash.update(buf)
                ch_h, ch_comp, _ = chunk_store.put_raw(buf)
                f_chunks.append(ch_h)
                if ch_h not in seen_chunks:
                    seen_chunks.add(ch_h)
                    all_chunk_hashes.append(ch_h)
                    total_comp += ch_comp
        if f_size == 0:
            ch_h, ch_comp, _ = chunk_store.put_raw(b"")
            f_chunks.append(ch_h)
            if ch_h not in seen_chunks:
                seen_chunks.add(ch_h)
                all_chunk_hashes.append(ch_h)
                total_comp += ch_comp
        total_raw += f_size
        if rel_clean.endswith("devlog.jsonl"):
            try:
                devlog_entries = sum(1 for ln in fp.read_text("utf-8", errors="ignore").splitlines() if ln.strip())
            except OSError:
                pass
        files_meta.append({
            "rel_path": rel_clean,
            "size": f_size,
            "sha256": f_hash.hexdigest(),
            "chunks": f_chunks,
        })

    tx_seed = f"{identity['node_id']}:{kind}:{domain_id}:{pack_id}:{topic}:{_utc_now()}:{len(files_meta)}:{total_raw}"
    tx_id = "cap-" + hashlib.sha256(tx_seed.encode("utf-8")).hexdigest()[:16]
    manifest: Dict[str, Any] = {
        "schema": CAPSULE_SCHEMA,
        "tx_id": tx_id,
        "kind": kind,
        "title": title or pack_id or topic or domain_id or tx_id,
        "domain_id": domain_id,
        "pack_id": pack_id,
        "topic": topic,
        "sender_node_id": str(identity["node_id"]),
        "sender_alias": str(identity["alias"]),
        "created_at": _utc_now(),
        "chunk_size": CHUNK_SIZE,
        "file_count": len(files_meta),
        "total_raw_bytes": total_raw,
        "chunk_hashes": all_chunk_hashes,
        "devlog_entries": devlog_entries,
        "files": files_meta,
    }
    if extra_meta:
        manifest["extra"] = dict(extra_meta)

    sig_b64 = sign_bytes(Path(str(identity["private_key_path"])), canonical_json_bytes(manifest))
    stats = {
        "tx_id": tx_id,
        "file_count": len(files_meta),
        "chunk_count": len(all_chunk_hashes),
        "total_raw_bytes": total_raw,
        "total_compressed_bytes": total_comp,
    }
    return manifest, sig_b64, stats


def verify_capsule(
    manifest: Mapping[str, Any],
    sig_b64: str,
    sender_pub_pem: str,
    chunk_store: CASChunkStore,
) -> Tuple[bool, str, str]:
    """Verify Ed25519 signature, path/kind security invariants, and full CAS chunk integrity."""
    if str(manifest.get("schema") or "") != CAPSULE_SCHEMA:
        return False, "E_CAPSULE_BAD_SCHEMA", "不支持的胶囊协议版本"
    kind = str(manifest.get("kind") or "")
    if kind not in VALID_CAPSULE_KINDS:
        return False, "E_INVALID_CAPSULE_KIND", f"非法胶囊类型 {kind!r}"

    if not verify_bytes(sender_pub_pem, canonical_json_bytes(manifest), sig_b64):
        return False, "E_CAPSULE_BAD_SIGNATURE", "Ed25519 数字签名校验失败（疑似被篡改或伪造）"

    files = manifest.get("files")
    if not isinstance(files, list):
        return False, "E_CAPSULE_BAD_MANIFEST", "files 字段缺失"
    if len(files) > 10000:
        return False, "E_CAPSULE_SIZE_EXCEEDED", f"胶囊文件数量超出安全上限（{len(files)} > 10000）"

    total_bytes = 0
    max_total_bytes = 512 * 1024 * 1024
    for ent in files:
        if not isinstance(ent, Mapping):
            return False, "E_CAPSULE_BAD_MANIFEST", "文件条目格式异常"
        try:
            rel = _validate_rel_path(str(ent.get("rel_path") or ""))
        except ValueError as exc:
            return False, "E_CAPSULE_BAD_PATH", str(exc)
        try:
            decl_sz = int(ent.get("size") or 0)
        except (ValueError, TypeError):
            return False, "E_CAPSULE_BAD_MANIFEST", f"文件大小字段非法：{rel}"
        if decl_sz < 0 or (total_bytes + decl_sz) > max_total_bytes:
            return False, "E_CAPSULE_SIZE_EXCEEDED", f"胶囊累计解压体积超出安全上限（>{max_total_bytes} 字节）"
        parts = rel.split("/")
        top = parts[0]

        if kind == "domain" and (top == "runtime" or "runtime" in parts):
            return False, "E_DOMAIN_CAPSULE_RUNTIME_FORBIDDEN", f"域胶囊严禁夹带或覆盖 runtime/ 内核固件：{rel}"
        if kind == "pack" and any(pt in _PACK_STRIP_DIRS for pt in parts):
            return False, "E_PACK_CAPSULE_FORBIDDEN_FILE", f"Pack 胶囊禁止夹带环境或缓存目录：{rel}"
        if kind == "deliverable" and any(pt in _DELIVERABLE_STRIP_DIRS for pt in parts):
            return False, "E_DELIVERABLE_UNSANITIZED_FILE", f"交付卷胶囊未脱敏，包含禁传目录：{rel}"

        chunks = ent.get("chunks")
        if not isinstance(chunks, list) or not chunks:
            return False, "E_CAPSULE_MISSING_CHUNKS", f"文件缺少分块列表：{rel}"
        h = hashlib.sha256()
        sz = 0
        for ch_h in chunks:
            ch_s = str(ch_h)
            if not chunk_store.has(ch_s):
                return False, "E_CAPSULE_MISSING_CHUNK", f"缺少 CAS 分块 {ch_s}"
            try:
                raw = chunk_store.get_raw(ch_s)
            except Exception as exc:  # noqa: BLE001
                return False, "E_CHUNK_CORRUPTED", str(exc)
            sz += len(raw)
            if (total_bytes + sz) > max_total_bytes:
                return False, "E_CAPSULE_SIZE_EXCEEDED", f"胶囊分块实际体积超出安全上限：{rel}"
            h.update(raw)
        if h.hexdigest() != str(ent.get("sha256") or "") or sz != decl_sz:
            return False, "E_CAPSULE_FILE_HASH_MISMATCH", f"文件重组哈希不匹配：{rel}"
        total_bytes += sz

    return True, "", "verified"


def _reassemble_file(ent: Mapping[str, Any], chunk_store: CASChunkStore, dst: Path) -> None:
    if _is_link(dst) or (dst.parent.exists() and _is_link(dst.parent)):
        raise ValueError(f"E_CAPSULE_SYMLINK_TARGET: 禁止向符号链接路径写入胶囊文件 '{dst.name}'")
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".capf-", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            for ch_h in (ent.get("chunks") or []):
                fp.write(chunk_store.get_raw(str(ch_h)))
            fp.flush()
            os.fsync(fp.fileno())
        if _is_link(dst):
            raise ValueError(f"E_CAPSULE_SYMLINK_TARGET: 目标文件被替换为符号链接 '{dst.name}'")
        os.replace(tmp, dst)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Capsule Apply / Consume Protocols (invoked strictly after human approval)
# ---------------------------------------------------------------------------

def apply_domain_capsule(
    overlay_root: Path,
    manifest: Mapping[str, Any],
    chunk_store: CASChunkStore,
) -> Dict[str, Any]:
    """Install/upgrade a domain capsule under `.gewu/domains/<domain_id>/` (0444), preserving `usecases/*.md`."""
    dom_id = _safe_slug(str(manifest.get("domain_id") or manifest.get("title") or ""), "CustomDomain")
    dst_root = (overlay_root.resolve() / "domains" / dom_id).resolve()
    if overlay_root.resolve() not in dst_root.parents:
        raise ValueError("E_DOMAIN_TARGET_TRAVERSAL")

    # Unseal existing target if upgrading
    if dst_root.exists():
        for cur, dnames, fnames in os.walk(dst_root):
            _chmod_safe(Path(cur), 0o755)
            for fn in fnames:
                _chmod_safe(Path(cur) / fn, 0o644)

    dst_root.mkdir(parents=True, exist_ok=True)
    preserved_usecases: List[str] = []
    written = 0

    for ent in (manifest.get("files") or []):
        rel = _validate_rel_path(str(ent["rel_path"]))
        if rel.split("/")[0] == "runtime" or "runtime" in rel.split("/"):
            raise ValueError(f"E_DOMAIN_CAPSULE_RUNTIME_FORBIDDEN: {rel}")
        target = (dst_root / rel).resolve()
        if dst_root not in target.parents:
            raise ValueError(f"E_PATH_TRAVERSAL: {rel}")
        # Preserve receiver's local usecases/*.md 100%
        if rel.startswith("usecases/") and target.is_file():
            preserved_usecases.append(rel)
            continue
        _reassemble_file(ent, chunk_store, target)
        written += 1

    # Seal installed domain assets 0444/0555 (keep usecases writable 0644/0755)
    dirs_to_seal: List[Path] = []
    for cur, dnames, fnames in os.walk(dst_root, topdown=True):
        cp = Path(cur)
        rel_d = "" if cp == dst_root else cp.relative_to(dst_root).as_posix()
        if rel_d == "usecases" or rel_d.startswith("usecases/"):
            _chmod_safe(cp, 0o755)
            for fn in fnames:
                _chmod_safe(cp / fn, 0o644)
            continue
        for fn in fnames:
            _chmod_safe(cp / fn, 0o444)
        if cp != dst_root:
            dirs_to_seal.append(cp)
    for dp in reversed(dirs_to_seal):
        _chmod_safe(dp, 0o555)

    return {
        "ok": True,
        "action": "apply_domain",
        "domain_id": dom_id,
        "written_files": written,
        "preserved_usecases": preserved_usecases,
        "target_rel": f".gewu/domains/{dom_id}",
    }


def apply_pack_capsule(
    ws_root: Path,
    data_root: Path,
    overlay_root: Path,
    runtime_root: Path,
    manifest: Mapping[str, Any],
    chunk_store: CASChunkStore,
    pack_mod: Any,
    *,
    domains: Optional[Sequence[str]] = None,
    build_env: bool = True,
) -> Dict[str, Any]:
    """Reassemble pack capsule -> force import (`draft` + `GewuAudit`) -> approve if requested & clean."""
    with _safe_temp_dir(prefix="gewu-peer-pack-") as td:
        stage_dir = Path(td) / _safe_slug(str(manifest.get("pack_id") or "pack"))
        stage_dir.mkdir(parents=True, exist_ok=True)
        for ent in (manifest.get("files") or []):
            rel = _validate_rel_path(str(ent["rel_path"]))
            _reassemble_file(ent, chunk_store, stage_dir / rel)
        rc_imp, pl_imp = pack_mod.import_pack(
            ws_root, data_root, overlay_root, runtime_root, stage_dir, build_env=build_env
        )
        if rc_imp != 0:
            return {"ok": False, "action": "apply_pack", "import_result": pl_imp, "error_code": pl_imp.get("error_code", "E_PACK_IMPORT_FAILED")}
        pid = str(pl_imp.get("pack_id") or manifest.get("pack_id") or "")
        if pl_imp.get("status") == "quarantined":
            return {"ok": False, "action": "apply_pack", "pack_id": pid, "status": "quarantined", "error_code": "E_PACK_QUARANTINED", "import_result": pl_imp}
        rc_app, pl_app = pack_mod.approve_pack(data_root, overlay_root, pid, domains=list(domains) if domains else None)
        return {
            "ok": rc_app == 0,
            "action": "apply_pack",
            "pack_id": pid,
            "import_result": pl_imp,
            "approve_result": pl_app,
        }


def apply_deliverable_mount(
    data_root: Path,
    manifest: Mapping[str, Any],
    chunk_store: CASChunkStore,
) -> Dict[str, Any]:
    """Default zero-conflict mode: mount deliverable read-only (0444) under `_peer-mounts/<sender>__<topic>/`."""
    sender_slug = _safe_slug(str(manifest.get("sender_alias") or manifest.get("sender_node_id") or "peer").split("@")[0], "peer")
    topic_slug = _safe_slug(str(manifest.get("topic") or manifest.get("title") or manifest.get("tx_id") or "topic"), "topic")
    mount_name = f"{sender_slug}__{topic_slug}"
    mounts_root = (data_root.resolve() / "_peer-mounts").resolve()
    mounts_root.mkdir(parents=True, exist_ok=True)
    dst_root = (mounts_root / mount_name).resolve()
    if mounts_root not in dst_root.parents:
        raise ValueError("E_MOUNT_TRAVERSAL")

    # Unseal prior version of same mount cleanly before refresh
    if dst_root.exists():
        for cur, dnames, fnames in os.walk(dst_root):
            _chmod_safe(Path(cur), 0o755)
            for fn in fnames:
                _chmod_safe(Path(cur) / fn, 0o644)
        shutil.rmtree(dst_root)

    dst_root.mkdir(parents=True, exist_ok=True)
    written = 0
    for ent in (manifest.get("files") or []):
        rel = _validate_rel_path(str(ent["rel_path"]))
        target = (dst_root / rel).resolve()
        if dst_root not in target.parents:
            raise ValueError(f"E_PATH_TRAVERSAL: {rel}")
        _reassemble_file(ent, chunk_store, target)
        written += 1

    origin_meta = {
        "schema": "gewu.peer-mount-origin/v1",
        "tx_id": manifest.get("tx_id"),
        "sender_node_id": manifest.get("sender_node_id"),
        "sender_alias": manifest.get("sender_alias"),
        "domain_id": manifest.get("domain_id"),
        "topic": manifest.get("topic"),
        "title": manifest.get("title"),
        "mounted_at": _utc_now(),
        "file_count": written,
        "readonly_mode": "0444",
    }
    (dst_root / "_PEER_ORIGIN.json").write_text(json.dumps(origin_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Seal entire mount read-only 0444 / 0555
    dirs_to_seal: List[Path] = []
    for cur, dnames, fnames in os.walk(dst_root, topdown=True):
        cp = Path(cur)
        for fn in fnames:
            _chmod_safe(cp / fn, 0o444)
        dirs_to_seal.append(cp)
    for dp in reversed(dirs_to_seal):
        _chmod_safe(dp, 0o555)

    return {
        "ok": True,
        "action": "deliverable_mount",
        "mount_name": mount_name,
        "mount_rel": f"_peer-mounts/{mount_name}",
        "written_files": written,
        "mode": "0444",
    }


def apply_deliverable_clone(
    data_root: Path,
    manifest: Mapping[str, Any],
    chunk_store: CASChunkStore,
    *,
    target_scope: str = "",
) -> Dict[str, Any]:
    """Clone a received deliverable capsule into an independent editable task scope under `<Domain>-data/<new_scope>/`."""
    domain_id = _safe_slug(str(manifest.get("domain_id") or "GewuResearch"), "GewuResearch")
    dom_vol = (data_root.resolve() / f"{domain_id}-data").resolve()
    dom_vol.mkdir(parents=True, exist_ok=True)

    raw_topic = str(target_scope or manifest.get("topic") or manifest.get("title") or "").strip()
    base_scope = _safe_slug(raw_topic, f"{domain_id}-shared")
    # Avoid overwriting an existing local scope: append short suffix if target already exists
    cand_scope = base_scope
    dst_root = (dom_vol / cand_scope).resolve()
    if dst_root.exists():
        suffix = hashlib.sha256(f"{manifest.get('tx_id','')}:{_utc_now()}".encode("utf-8")).hexdigest()[:6]
        cand_scope = f"{base_scope[:48]}-peer-{suffix}"
        dst_root = (dom_vol / cand_scope).resolve()
    if dom_vol not in dst_root.parents:
        raise ValueError("E_CLONE_TARGET_TRAVERSAL")

    dst_root.mkdir(parents=True, exist_ok=True)
    written = 0
    for ent in (manifest.get("files") or []):
        rel = _validate_rel_path(str(ent["rel_path"]))
        target = (dst_root / rel).resolve()
        if dst_root not in target.parents:
            raise ValueError(f"E_PATH_TRAVERSAL: {rel}")
        _reassemble_file(ent, chunk_store, target)
        _chmod_safe(target, 0o644)
        written += 1

    # Record provenance inside system logs (keep task root clean)
    sys_dir = "S10-system" if (dst_root / "S10-system").is_dir() else "90-system"
    ledger_p = dst_root / sys_dir / "logs" / "peer-clone-origin.json"
    ledger_p.parent.mkdir(parents=True, exist_ok=True)
    ledger_p.write_text(json.dumps({
        "schema": "gewu.peer-clone-origin/v1",
        "tx_id": manifest.get("tx_id"),
        "sender_node_id": manifest.get("sender_node_id"),
        "sender_alias": manifest.get("sender_alias"),
        "source_domain_id": domain_id,
        "source_topic": manifest.get("topic"),
        "title": manifest.get("title"),
        "cloned_scope": cand_scope,
        "cloned_at": _utc_now(),
        "file_count": written,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "ok": True,
        "action": "deliverable_clone",
        "domain_id": domain_id,
        "scope": cand_scope,
        "target_rel": f"{domain_id}-data/{cand_scope}",
        "written_files": written,
    }


def apply_deliverable_ingraft(
    ws_root: Path,
    data_root: Path,
    manifest: Mapping[str, Any],
    chunk_store: CASChunkStore,
    daemon_mod: Any,
    seal_guard: Any,
    dom_info: Mapping[str, Any],
) -> Dict[str, Any]:
    """Ingraft deliverable into active domain volume with automatic `pre-peer-accept` Git safety tag."""
    tx_id = str(manifest.get("tx_id") or "tx")
    domain_id = str(dom_info.get("domain_id") or dom_info.get("directory") or manifest.get("domain_id") or "GewuResearch")
    dom_vol = (data_root.resolve() / f"{domain_id}-data").resolve()
    dom_vol.mkdir(parents=True, exist_ok=True)
    raw_topic = str(manifest.get("topic") or "").strip()
    topic = _safe_slug(raw_topic, "topic") if raw_topic else ""

    # Step 1: Mandatory pre-peer-accept safety snapshot BEFORE writing 1 byte
    tag_prefix = f"pre-peer-accept-{_safe_slug(tx_id, 'tx')[:16]}"
    pre_snap = daemon_mod.run_volume_git_snapshot(
        ws_root,
        data_root,
        dom_info,
        tag_prefix=tag_prefix,
        message=f"PRE-PEER-ACCEPT: safety snapshot before ingrafting {tx_id} from {manifest.get('sender_alias')}",
    )

    written = 0
    written_rels: List[str] = []
    with seal_guard.write_transaction(domain_id):
        projects_root = (dom_vol / "50-projects").resolve()
        use_topic = bool(topic and not any(str(e.get("rel_path", "")).startswith("50-projects/") for e in (manifest.get("files") or [])))
        base_target = (projects_root / topic).resolve() if use_topic else dom_vol
        if use_topic and projects_root not in base_target.parents:
            raise ValueError(f"E_PATH_TRAVERSAL: 非法 topic 路径 '{raw_topic}'")
        base_target.mkdir(parents=True, exist_ok=True)
        for ent in (manifest.get("files") or []):
            rel = _validate_rel_path(str(ent["rel_path"]))
            rel_parts_l = {pt.lower() for pt in Path(rel).parts}
            if rel_parts_l & {"90-system", "s10-system", ".git"}:
                raise ValueError(f"E_SYSTEM_DIR_FORBIDDEN: 禁止向系统目录嫁接文件 '{rel}'")
            target = (base_target / rel).resolve()
            if (base_target not in target.parents) or (dom_vol not in target.parents):
                raise ValueError(f"E_PATH_TRAVERSAL: {rel}")
            _reassemble_file(ent, chunk_store, target)
            written += 1
            written_rels.append(target.relative_to(dom_vol).as_posix())

        # Record cryptographic provenance ledger inside 90-system/logs/
        ledger_p = dom_vol / "90-system/logs/peer-ingraft-ledger.jsonl"
        ledger_p.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": _utc_now(),
            "tx_id": tx_id,
            "sender_node_id": manifest.get("sender_node_id"),
            "sender_alias": manifest.get("sender_alias"),
            "topic": topic,
            "file_count": written,
            "pre_snapshot_tag": pre_snap.get("tag", ""),
            "pre_snapshot_commit": pre_snap.get("commit", ""),
        }
        with ledger_p.open("a", encoding="utf-8", newline="\n") as lfp:
            lfp.write(json.dumps(rec, ensure_ascii=False) + "\n")

    post_snap = daemon_mod.run_volume_git_snapshot(
        ws_root,
        data_root,
        dom_info,
        tag_prefix="peer-ingraft",
        message=f"PEER-INGRAFT: merged {tx_id} ({written} files) from {manifest.get('sender_alias')}",
    )

    return {
        "ok": True,
        "action": "deliverable_ingraft",
        "domain_id": domain_id,
        "tx_id": tx_id,
        "written_files": written,
        "written_rels": written_rels[:50],
        "pre_snapshot": pre_snap,
        "post_snapshot": post_snap,
    }
