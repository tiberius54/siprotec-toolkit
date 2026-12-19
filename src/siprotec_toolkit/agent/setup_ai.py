"""Connect an AI client to the toolkit's MCP server, and give it the workflow skills.

    siprotec setup-ai --client codex                 print what would be written
    siprotec setup-ai --client codex --write         write it (the old config is backed up first)
    siprotec setup-ai --list                         clients and their config files

The server is started as `<this python> -m siprotec_toolkit.mcp_server`, so it
works from any folder without activating the venv. SIPROTEC_AI_CLIENT tells
the audit log which client made each call.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from siprotec_toolkit.agent import skills

SERVER_NAME = "siprotec-toolkit"


@dataclass(frozen=True)
class Client:
    name: str
    label: str
    config: str  # path with ~ and %APPDATA% / {appsupport}; "" = print only
    kind: str  # json-mcpServers | json-servers | codex-toml | print
    skills_dir: str = ""  # where user-level skills go; "" = client has no skills folder
    note: str = ""


def _appdata() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path.home() / ".config"


CLIENTS: dict[str, Client] = {c.name: c for c in [
    Client("claude-code", "Claude Code", ".mcp.json", "json-mcpServers", "~/.claude/skills",
           "Project scope: .mcp.json in the folder you start Claude Code from (the repo)."),
    Client("claude-desktop", "Claude Desktop", "{appdata}/Claude/claude_desktop_config.json", "json-mcpServers", "",
           "Restart Claude Desktop afterwards."),
    Client("codex", "OpenAI Codex (CLI, IDE, app)", "~/.codex/config.toml", "codex-toml", "~/.agents/skills"),
    Client("gemini", "Gemini CLI", "~/.gemini/settings.json", "json-mcpServers", "~/.gemini/skills"),
    Client("vscode", "VS Code (GitHub Copilot agent mode)", ".vscode/mcp.json", "json-servers", "",
           "Workspace scope: .vscode/mcp.json in the repo."),
    Client("cursor", "Cursor", "~/.cursor/mcp.json", "json-mcpServers", ""),
    Client("lmstudio", "LM Studio (local models)", "~/.lmstudio/mcp.json", "json-mcpServers", "",
           "If LM Studio keeps mcp.json elsewhere, open Program > Install > Edit mcp.json and paste the entry."),
    Client("other", "Any other MCP client", "", "print", "",
           "Add a stdio server with this command; or run `siprotec-mcp --http` and point the client at "
           "http://127.0.0.1:8766/mcp."),
]}


def server_entry(client: str, allow_live_read: bool = False) -> dict:
    args = ["-m", "siprotec_toolkit.mcp_server"] + (["--allow-live-read"] if allow_live_read else [])
    return {"command": sys.executable, "args": args, "env": {"SIPROTEC_AI_CLIENT": client}}


def config_path(c: Client, cwd: Path | None = None) -> Path | None:
    if not c.config:
        return None
    p = c.config.replace("{appdata}", str(_appdata()))
    path = Path(p).expanduser()
    return path if path.is_absolute() else (cwd or Path.cwd()) / path


def _toml_str(s: str) -> str:
    return json.dumps(s)  # a JSON string is a valid TOML basic string


def codex_block(entry: dict) -> str:
    args = ", ".join(_toml_str(a) for a in entry["args"])
    env = "\n".join(f"{k} = {_toml_str(v)}" for k, v in entry["env"].items())
    return (f"[mcp_servers.{SERVER_NAME}]\ncommand = {_toml_str(entry['command'])}\nargs = [{args}]\n\n"
            f"[mcp_servers.{SERVER_NAME}.env]\n{env}\n")


def render(c: Client, current: str, entry: dict) -> str:
    """The new config file text: current config with the toolkit entry added or replaced."""
    if c.kind == "codex-toml":
        lines, out, skip = current.splitlines(), [], False
        for ln in lines:  # drop an earlier toolkit block, keep everything else as written
            s = ln.strip()
            if s.startswith("[") and s.endswith("]"):
                skip = s.strip("[]").split(".")[:2] == ["mcp_servers", SERVER_NAME]
            if not skip:
                out.append(ln)
        text = "\n".join(out).rstrip()
        return (text + "\n\n" if text else "") + codex_block(entry)
    data = json.loads(current) if current.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("config file is not a JSON object; edit it by hand")
    if c.kind == "json-servers":
        data.setdefault("servers", {})[SERVER_NAME] = {"type": "stdio", **entry}
    else:
        data.setdefault("mcpServers", {})[SERVER_NAME] = entry
    return json.dumps(data, indent=2) + "\n"


def install_skills(c: Client, root: Path | None = None) -> list[Path]:
    if not c.skills_dir:
        return []
    dest_root = Path(c.skills_dir).expanduser() if root is None else root
    out = []
    for sk in skills.load():
        dest = dest_root / sk.name
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sk.folder / "SKILL.md", dest / "SKILL.md")
        out.append(dest / "SKILL.md")
    return out


def setup(client: str, write: bool = False, allow_live_read: bool = False, with_skills: bool = True,
          cwd: Path | None = None) -> str:
    c = CLIENTS[client]
    entry = server_entry(client, allow_live_read)
    path = config_path(c, cwd)
    if path is None:
        return f"{c.label}: add a stdio MCP server named {SERVER_NAME}:\n{json.dumps(entry, indent=2)}\n{c.note}"
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    new = render(c, current, entry)
    if not write:
        lines = [f"{c.label}: would write {path}", new]
        if with_skills and c.skills_dir:
            lines.append(f"and copy {len(skills.load())} workflow skills to {Path(c.skills_dir).expanduser()}")
        lines.append("Run again with --write to apply. " + c.note)
        return "\n".join(lines)
    path.parent.mkdir(parents=True, exist_ok=True)
    msg = [f"{c.label}: wrote {path}"]
    if path.exists():
        backup = path.with_name(path.name + f".bak-{_dt.datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(path, backup)
        msg.append(f"  previous config saved as {backup}")
    path.write_text(new, encoding="utf-8")
    if with_skills:
        for p in install_skills(c):
            msg.append(f"  skill {p}")
    if c.note:
        msg.append(c.note)
    return "\n".join(msg)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="siprotec setup-ai", description="Connect an AI client to the toolkit.")
    ap.add_argument("--client", choices=sorted(CLIENTS))
    ap.add_argument("--write", action="store_true", help="write the config (default: only show it)")
    ap.add_argument("--allow-live-read", action="store_true", help="also offer the read-only live MMS survey")
    ap.add_argument("--no-skills", action="store_true", help="do not copy the workflow skills")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    if a.list or not a.client:
        for c in CLIENTS.values():
            print(f"  {c.name:15s} {c.label:40s} {config_path(c) or '(prints the entry)'}")
        return 0 if a.list else 2
    print(setup(a.client, a.write, a.allow_live_read, not a.no_skills))
    return 0
