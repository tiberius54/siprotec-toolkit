"""COMFEDE (IEEE C37.239) event logs as SIPROTEC Tools and the device Web UI write them.

One file holds every log of the device (operational, setting history, fault,
switching device, communication supervision, ...). An operational entry holds
one event; a fault-log entry holds all events of one fault. Both are written
newest first and are returned oldest first here.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class Event:
    entry: str
    time: datetime | None
    signal: str
    value: str
    validity: str  # "good (process)", "questionable (process)", ... or ""


@dataclass
class Entry:
    id: str
    time: datetime | None  # the entry's own time (fault inception), else its first event
    events: list[Event]


@dataclass
class Log:
    name: str
    entries: list[Entry]

    @property
    def events(self) -> list[Event]:
        return [e for entry in self.entries for e in entry.events]


@dataclass
class DeviceLogs:
    bay: str = ""
    station: str = ""
    product_code: str = ""
    serial: str = ""
    firmware: str = ""
    logs: list[Log] = field(default_factory=list)

    def log(self, words: str) -> Log | None:
        return next((g for g in self.logs if words.lower() in g.name.lower()), None)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(e: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in e if _local(c.tag) == name), None)


def _text(e: ET.Element, name: str) -> str:
    c = _child(e, name)
    return (c.text or "").strip() if c is not None else ""


def _time(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def load(path: str | Path) -> DeviceLogs:
    root = ET.parse(path).getroot()
    if _local(root.tag) != "COMFEDE":
        raise ValueError(f"{Path(path).name} is not a COMFEDE file")
    out = DeviceLogs()
    for log in (x for x in root if _local(x.tag) == "Log"):
        loc = _child(log, "Location")
        plate = _child(loc, "IEDNameplate") if loc is not None else None
        if loc is not None and not out.bay:
            out.bay, out.station = loc.get("bayName", ""), loc.get("stationName", "")
        if plate is not None and not out.serial:
            out.product_code, out.serial = plate.get("name", ""), plate.get("serNum", "")
            out.firmware = plate.get("swRev", "")
        entries = []
        for en in (x for x in log if _local(x.tag) == "Entry"):
            eid = en.get("entryId", "")
            events = [Event(eid, _time(d.get("t")), _text(d, "DataRef"), _text(d, "Val"), d.get("validity", ""))
                      for d in en if _local(d.tag) == "EntryData"]
            events.reverse()
            own = _time(en.get("timeOfEntry"))
            entries.append(Entry(eid, own or (events[0].time if events else None), events))
        entries.reverse()
        out.logs.append(Log(log.get("logName", ""), entries))
    return out
