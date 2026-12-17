"""Edit setting values in a TEA-X file, changing nothing else.

Works on the text, not a re-serialised XML tree, so every other byte of the
export (namespaces, attribute order, whitespace, CRLF) stays as DIGSI wrote
it. Output is for import into an offline project copy only; see CLAUDE.md.
"""

from __future__ import annotations

import re
from pathlib import Path

_SETTING_END = re.compile(r"</[\w-]+:Setting>")


class TeaXEditError(ValueError):
    pass


def _setting_span(text: str, uid: str) -> tuple[int, int, int]:
    """(start of <Setting, end of its start tag, end of </Setting>) for a uid."""
    needle = f'visibleUniqueId="{uid}"'
    hits = [m.start() for m in re.finditer(re.escape(needle), text)]
    if len(hits) != 1:
        raise TeaXEditError(f"setting {uid} found {len(hits)} times, expected once")
    i = hits[0]
    start = text.rfind("<", 0, i)
    tag_end = text.find(">", i) + 1
    if ":Setting " not in text[start : start + 40]:
        raise TeaXEditError(f"{uid} is not on a Setting element")
    m = _SETTING_END.search(text, tag_end)
    if not m:
        raise TeaXEditError(f"setting {uid} has no closing tag")
    return start, tag_end, m.end()


def set_value(text: str, uid: str, value: str, group: int = 1, val_import: bool | None = None) -> str:
    """Return text with setting `uid` set to raw `value` in `group`.

    val_import: if given, also set the Setting's valImport attribute.
    """
    start, tag_end, end = _setting_span(text, uid)
    body = text[tag_end:end]
    pat = re.compile(rf'(<[\w-]+:Group index="{group}" value=")([^"]*)(")')
    new_body, n = pat.subn(lambda m: m.group(1) + _escape(value) + m.group(3), body, count=1)
    if n != 1:
        raise TeaXEditError(f"setting {uid} has no value for group {group}")
    head = text[start:tag_end]
    if val_import is not None:
        flag = "true" if val_import else "false"
        if 'valImport="' in head:
            head = re.sub(r'valImport="[^"]*"', f'valImport="{flag}"', head, count=1)
        else:
            head = head.replace(f'visibleUniqueId="{uid}"', f'valImport="{flag}" visibleUniqueId="{uid}"', 1)
    return text[:start] + head + new_body + text[end:]


def _escape(v: str) -> str:
    return v.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def edit_file(src: str | Path, dst: str | Path, changes: list[tuple[str, str]], **kw) -> None:
    """Apply (uid, raw value) changes from src to dst. Refuses to overwrite src."""
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise TeaXEditError("write to a copy, never over the source export")
    raw = src.read_bytes()
    text = raw.decode("utf-8-sig")
    for uid, value in changes:
        text = set_value(text, uid, value, **kw)
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    dst.write_bytes(bom + text.encode("utf-8"))
