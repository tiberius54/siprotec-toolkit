"""TCF (Total Configuration File) of a SIPROTEC 5 device: identity, addresses and integrity.

A .tcf is a zip. ``CfgMeta.xml`` is the readable manifest: device name,
configuration versions, used function points, IP interfaces, and for every
configuration file its SHA-256 and (for some) a value checksum.
``cfg/ProductCode`` holds the ordering code.

The configuration itself (``cfg/device.dcf`` and friends) is a Siemens binary
format and is not decoded here: import the TCF into a DIGSI 5 project copy
and export a TEA-X to read settings.
"""

from __future__ import annotations

import base64
import hashlib
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

EMPTY_SHA1 = "da39a3ee5e6b4b0d3255bfef95601890afd80709"  # written when a file has no value checksum


@dataclass
class TcfFile:
    component: str  # DCF, HDF, TRF, CID, CCF, SCF
    position: str  # Mainboard, COM2, ...
    name: str  # entry name in the zip
    sha256: str
    value_checksum: str  # "" when the manifest has none
    state: str  # ok / missing / changed / unchecked


@dataclass
class Tcf:
    device_name: str
    iec_name: str
    config_version: str
    com_version: str
    function_points: str
    source: str
    created: str  # as written by the tool, month first
    product_code: str
    interfaces: list[dict] = field(default_factory=list)
    files: list[TcfFile] = field(default_factory=list)
    unlisted: list[str] = field(default_factory=list)  # entries the manifest does not mention

    @property
    def device_type(self) -> str:
        return self.product_code.split("-", 1)[0]

    @property
    def intact(self) -> bool:
        return all(f.state in ("ok", "unchecked") for f in self.files)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _entry(text: str) -> str:
    text = text.replace("\\", "/")
    return text[2:] if text.startswith("./") else text


def _sha256(z: zipfile.ZipFile, name: str) -> str:
    h = hashlib.sha256()
    with z.open(name) as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return base64.b64encode(h.digest()).decode()


def load(path: str | Path) -> Tcf:
    with zipfile.ZipFile(path) as z:
        names = {_entry(n): n for n in z.namelist() if not n.endswith("/")}
        if "CfgMeta.xml" not in names:
            raise ValueError(f"{Path(path).name} has no CfgMeta.xml: not a SIPROTEC 5 TCF")
        root = ET.fromstring(z.read(names["CfgMeta.xml"]))
        files = []
        for comp in root:
            if _local(comp.tag) != "Component":
                continue
            for f in comp:
                name = _entry(f.get("localPath", ""))
                want, checksum = f.get("hash", ""), f.get("valueCheckSum", "")
                if name not in names:
                    state = "missing"
                elif f.get("hashAlgorithm", "").upper().replace("-", "") != "SHA256" or not want:
                    state = "unchecked"
                else:
                    try:
                        state = "ok" if _sha256(z, names[name]) == want else "changed"
                    except (zipfile.BadZipFile, OSError):  # damaged entry
                        state = "changed"
                files.append(TcfFile(comp.get("name", ""), comp.get("hwPos", ""), name, want,
                                     "" if checksum == EMPTY_SHA1 else checksum, state))
        code = z.read(names["cfg/ProductCode"]).decode("utf-8", "replace").strip() if "cfg/ProductCode" in names else ""
        listed = {f.name for f in files} | {"CfgMeta.xml"}
        return Tcf(
            device_name=root.get("deviceName", ""), iec_name=root.get("iecName", ""),
            config_version=root.get("cfgVersion", ""), com_version=root.get("comCfgVersion", ""),
            function_points=root.get("usedFunctionPoints", ""), source=root.get("source", ""),
            created=root.get("createdOn", ""), product_code=code,
            interfaces=[{"name": i.get("name", ""), "ip": i.get("ipAddress", ""), "access": i.get("access", "")}
                        for i in root if _local(i.tag) == "IpInterface"],
            files=files, unlisted=sorted(set(names) - listed),
        )
