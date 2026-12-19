"""One list of everything an AI may call, with a safety tier per tool.

Every door (the MCP server today; REST later) is built from REGISTRY, so a tool
exists for every AI or for none. Safety is enforced here, not in a prompt:

    read        reads files, returns results. Never writes anything.
    write-copy  writes NEW files only: an output path must not exist (so a
                source file is never overwritten), or, for the training
                tools, files go only inside the session or guide folder.
    live-read   opens a read-only connection to a device (MMS allow-list gate
                in siprotec_toolkit.mms). Only registered when the server is
                started with --allow-live-read, and each call needs
                confirm_read_only=True.

There is no tier for writing to a relay, uploading settings or firmware,
or importing into DIGSI: those functions do not exist for any AI.

Every call is appended to an audit log (JSON lines, one file per day) with the
client name, tool, tier, arguments, outcome and a hash of the result.
"""

from __future__ import annotations

import datetime as _dt
import functools
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

TIERS = ("read", "write-copy", "live-read")


@dataclass
class Tool:
    name: str
    func: Callable[..., Any]
    tier: str
    title: str
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def summary(self) -> str:
        return (self.func.__doc__ or "").strip().splitlines()[0] if self.func.__doc__ else ""


REGISTRY: dict[str, Tool] = {}


def tool(tier: str = "read", title: str = "", tags: tuple[str, ...] = ()):
    """Register a function as an AI tool. The function's signature and docstring are its schema."""
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}")

    def deco(func: Callable[..., Any]) -> Callable[..., Any]:
        if func.__name__ in REGISTRY:
            raise ValueError(f"tool {func.__name__} registered twice")
        REGISTRY[func.__name__] = Tool(func.__name__, func, tier, title or func.__name__.replace("_", " "), tags)
        return func

    return deco


def tools(allow_live_read: bool = False) -> list[Tool]:
    """The tools a door should expose."""
    return [t for t in REGISTRY.values() if allow_live_read or t.tier != "live-read"]


# ---- safety helpers used by the tools ---------------------------------------

def new_output(path: str, suffixes: tuple[str, ...] = ()) -> Path:
    """Check a write-copy output path: must not exist, parent must exist, suffix allowed."""
    p = Path(path).expanduser()
    if p.exists():
        raise ValueError(f"{p} exists; choose a new file name (tools never overwrite files)")
    if not p.parent.is_dir():
        raise ValueError(f"folder {p.parent} does not exist")
    if suffixes and p.suffix.lower() not in suffixes:
        raise ValueError(f"output must end with {' or '.join(suffixes)}")
    return p


def require_confirm(confirm_read_only: bool) -> None:
    if confirm_read_only is not True:
        raise ValueError("live-read tools need confirm_read_only=True, after the engineer agreed to connect "
                         "to this device")


# ---- audit log ----------------------------------------------------------------

def audit_dir() -> Path:
    """$SIPROTEC_AUDIT_DIR, else data/ai_audit next to the repo's data folder (git-ignored)."""
    env = os.environ.get("SIPROTEC_AUDIT_DIR")
    if env:
        return Path(env)
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / "data").is_dir() and (base / "pyproject.toml").is_file():
            return base / "data" / "ai_audit"
    return Path.cwd() / "data" / "ai_audit"


def client_name() -> str:
    """Which AI client started the server; setup-ai writes it into each client's config."""
    return os.environ.get("SIPROTEC_AI_CLIENT", "unknown")


def _short(v: Any, limit: int = 400) -> Any:
    s = v if isinstance(v, (str, int, float, bool)) or v is None else json.dumps(v, default=str)
    if isinstance(s, str) and len(s) > limit:
        return s[:limit] + f"... ({len(s)} chars)"
    return s


def audit(t: Tool, kwargs: dict, ok: bool, result: Any = None, error: str = "", ms: float = 0.0) -> None:
    entry = {
        "time": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds"),
        "client": client_name(), "tool": t.name, "tier": t.tier,
        "args": {k: _short(v) for k, v in kwargs.items()}, "ok": ok, "ms": round(ms, 1),
    }
    if ok:
        blob = json.dumps(result, default=str, sort_keys=True).encode()
        entry["result_sha256"] = hashlib.sha256(blob).hexdigest()
        entry["result_bytes"] = len(blob)
    else:
        entry["error"] = error[:1000]
    d = audit_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{entry['time'][:10]}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str) + "\n")
    except OSError:
        pass  # an unwritable audit folder must not stop the engineer's work


def audited(t: Tool) -> Callable[..., Any]:
    """The tool function wrapped with the audit log; the signature is kept for schema generation."""

    @functools.wraps(t.func)
    def run(*args, **kwargs):
        start = time.perf_counter()
        try:
            out = t.func(*args, **kwargs)
        except Exception as e:
            audit(t, kwargs, False, error=f"{type(e).__name__}: {e}", ms=(time.perf_counter() - start) * 1000)
            raise
        audit(t, kwargs, True, out, ms=(time.perf_counter() - start) * 1000)
        return out

    return run
