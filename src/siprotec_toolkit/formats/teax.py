"""TEA-X reader for DIGSI 5 exports (.teax).

Reads the parts needed for settings work: project and device identity,
hardware modules, and every <Setting> with its function path and value in
each setting group. Read-only: nothing here writes TEA-X yet.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

_NS = re.compile(r"\{.*?\}")
_PATH_TAGS = {"FunctionGroup", "Function", "FunctionBlock", "Aombay"}


def _tag(el: ET.Element) -> str:
    return _NS.sub("", el.tag)


@dataclass(frozen=True)
class Setting:
    uid: str  # DIGSI "visible unique id", e.g. 91.102; stable across exports
    path: str  # function group > function > block display names
    name: str  # display name
    internal: str
    type: str
    unit: str
    divisor: float
    values: dict[int, str]  # setting group index -> value text, already in display units
    read_only: bool
    visible: bool = True
    minimum: str = ""
    maximum: str = ""
    step: str = ""

    @property
    def key(self) -> str:
        """Identity used when comparing exports."""
        return self.uid or f"{self.path}/{self.internal}"

    def display(self, group: int = 1) -> str:
        """Value as DIGSI shows it, unit appended.

        TEA-X stores values in display units already (an INT "Operate delay"
        of 0.3 s has divisor 1000 because the device keeps milliseconds), so
        the divisor is not applied here.
        """
        raw = self.values.get(group)
        if raw is None:
            return ""
        return f"{raw} {self.unit}".strip()


@dataclass
class TeaX:
    path: Path
    format_version: str = ""
    created: str = ""
    project: str = ""
    hardware: list[str] = field(default_factory=list)
    app_config_version: str = ""
    settings: list[Setting] = field(default_factory=list)

    def by_key(self) -> dict[str, Setting]:
        return {s.key: s for s in self.settings}

    def find(self, text: str) -> list[Setting]:
        t = text.lower()
        return [s for s in self.settings if t in s.name.lower() or t in s.path.lower() or t in s.internal.lower()]


def _path(stack: list[tuple[str, str]]) -> str:
    """Display path of a setting. A bay (Aombay) is part of the path only for the bay's own blocks;
    function groups inside a bay keep their own name as the root, as DIGSI shows them."""
    items = list(stack)
    for i in range(len(items) - 1, -1, -1):
        if items[i][0] == "Aombay" and any(t == "FunctionGroup" for t, _ in items[i + 1:]):
            del items[i]
    return " > ".join(n for _, n in items if n)


def load(path: str | Path) -> TeaX:
    path = Path(path)
    doc = TeaX(path=path)
    stack: list[tuple[str, str]] = []  # (tag, display name) for open path elements
    for event, el in ET.iterparse(path, events=("start", "end")):
        tag = _tag(el)
        if event == "start":
            if tag in _PATH_TAGS:
                stack.append((tag, el.get("displayName", "")))
            elif tag == "DocumentInfo":
                doc.format_version = el.get("formatVersion", "")
                doc.created = el.get("created", "")
            elif tag == "Project" and not doc.project:
                doc.project = el.get("displayName", "")
            elif tag == "tHardwareModule":
                doc.hardware.append(el.get("type", ""))
            elif tag == "Application" and el.get("internalName") and not doc.app_config_version:
                doc.app_config_version = el.get("applicationConfigVersion", "")
            continue

        # end events
        if tag in _PATH_TAGS:
            stack.pop()
        elif tag == "Setting":
            values = {}
            meta: dict[str, str] = {}
            for child in el:
                if _tag(child) == "Group":
                    values[int(child.get("index", "1"))] = child.get("value", "")
                elif _tag(child) == "MetaData":
                    meta = dict(child.attrib)
            doc.settings.append(
                Setting(
                    uid=el.get("visibleUniqueId", ""),
                    path=_path(stack),
                    name=el.get("displayName", ""),
                    internal=el.get("internalName", ""),
                    type=el.get("type", ""),
                    unit=el.get("baseUnit", ""),
                    divisor=float(el.get("divisor", "1") or 1),
                    values=values,
                    read_only=el.get("isReadOnly") == "true",
                    visible=el.get("isVisible") != "false",
                    minimum=meta.get("minValue", ""),
                    maximum=meta.get("maxValue", ""),
                    step=meta.get("stepSize", ""),
                )
            )
            el.clear()
    return doc
