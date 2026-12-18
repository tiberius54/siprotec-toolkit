"""MMS Data values (ISO 9506 Data CHOICE), as used by MMS reads and GOOSE allData."""

from __future__ import annotations

from dataclasses import dataclass

from siprotec_toolkit.formats import ber

# Data ::= CHOICE tag numbers
ARRAY, STRUCTURE, BOOLEAN, BIT_STRING, INTEGER, UNSIGNED, FLOAT = 1, 2, 3, 4, 5, 6, 7
OCTET_STRING, VISIBLE_STRING, GENERALIZED_TIME, BINARY_TIME, BCD = 9, 10, 11, 12, 13
BOOLEAN_ARRAY, OBJ_ID, MMS_STRING, UTC_TIME = 14, 15, 16, 17

KIND = {ARRAY: "array", STRUCTURE: "structure", BOOLEAN: "boolean", BIT_STRING: "bit-string",
        INTEGER: "integer", UNSIGNED: "unsigned", FLOAT: "float", OCTET_STRING: "octet-string",
        VISIBLE_STRING: "visible-string", GENERALIZED_TIME: "generalized-time", BINARY_TIME: "binary-time",
        BCD: "bcd", BOOLEAN_ARRAY: "boolean-array", OBJ_ID: "obj-id", MMS_STRING: "mms-string",
        UTC_TIME: "utc-time"}
NUM = {v: k for k, v in KIND.items()}


@dataclass(frozen=True)
class Value:
    kind: str
    v: object  # bool, int, float, str, ber.UtcTime, or list[Value]

    def plain(self):
        """JSON-friendly: lists for structures, ISO text for times, bit text for bit strings."""
        if isinstance(self.v, list):
            return [x.plain() for x in self.v]
        if isinstance(self.v, ber.UtcTime):
            return {"utc": self.v.iso(), "flags": self.v.flags(), "accuracy_bits": self.v.accuracy_bits}
        if isinstance(self.v, bytes):
            return self.v.hex()
        return self.v

    def text(self) -> str:
        if isinstance(self.v, list):
            return "{" + ", ".join(x.text() for x in self.v) + "}"
        if isinstance(self.v, ber.UtcTime):
            return self.v.iso() + (" [" + ",".join(self.v.flags()) + "]" if self.v.flags() else "")
        if isinstance(self.v, bytes):
            return self.v.hex()
        if isinstance(self.v, float):
            return f"{self.v:.6g}"
        return str(self.v)


def decode(t: ber.Tlv) -> Value:
    n = t.number
    kind = KIND.get(n, f"tag{n}")
    if n in (ARRAY, STRUCTURE):
        return Value(kind, [decode(c) for c in t.children()])
    if n == BOOLEAN:
        return Value(kind, any(t.value))
    if n == BIT_STRING:
        return Value(kind, ber.to_bits(t.value))
    if n == INTEGER:
        return Value(kind, ber.to_int(t.value))
    if n == UNSIGNED:
        return Value(kind, ber.to_uint(t.value))
    if n == FLOAT:
        return Value(kind, ber.to_float(t.value))
    if n in (VISIBLE_STRING, MMS_STRING):
        return Value(kind, ber.to_str(t.value))
    if n == UTC_TIME:
        return Value(kind, ber.to_utc(t.value))
    return Value(kind, bytes(t.value))


def decode_list(buf: bytes) -> list[Value]:
    return [decode(t) for t in ber.decode_all(buf)]


def encode(v: Value) -> bytes:
    n = NUM[v.kind]
    if n in (ARRAY, STRUCTURE):
        return ber.tlv(0xA0 | n, b"".join(encode(x) for x in v.v))
    tag = 0x80 | n
    if n == BOOLEAN:
        body = b"\xff" if v.v else b"\x00"
    elif n == BIT_STRING:
        body = ber.enc_bits(v.v)
    elif n in (INTEGER, UNSIGNED):
        body = ber.enc_int(int(v.v))
    elif n == FLOAT:
        import struct
        body = b"\x08" + struct.pack(">f", float(v.v))
    elif n in (VISIBLE_STRING, MMS_STRING):
        body = str(v.v).encode()
    elif n == UTC_TIME:
        body = ber.enc_utc(v.v)
    else:
        body = bytes(v.v)
    return ber.tlv(tag, body)


# ---- IEC 61850 quality (bit string of 13 bits) ---------------------------------

VALIDITY = {"00": "good", "01": "invalid", "10": "reserved", "11": "questionable"}
DETAIL = ["overflow", "outOfRange", "badReference", "oscillatory", "failure", "oldData",
          "inconsistent", "inaccurate"]


def quality(bits: str) -> dict:
    """IEC 61850-7-3 Quality from its bit text (validity first)."""
    b = (bits + "0" * 13)[:13]
    return {
        "validity": VALIDITY[b[0:2]],
        "detail": [name for name, x in zip(DETAIL, b[2:10]) if x == "1"],
        "source": "substituted" if b[10] == "1" else "process",
        "test": b[11] == "1",
        "operator_blocked": b[12] == "1",
    }


def quality_ok(q: dict) -> bool:
    return q["validity"] == "good" and not q["detail"] and not q["test"] and not q["operator_blocked"] \
        and q["source"] == "process"


def quality_text(q: dict) -> str:
    parts = [q["validity"]] + q["detail"]
    if q["source"] != "process":
        parts.append(q["source"])
    if q["test"]:
        parts.append("test")
    if q["operator_blocked"]:
        parts.append("operatorBlocked")
    return ", ".join(parts)
