"""MMS PDUs (ISO 9506-2): the read-only requests this client may send, and a
decoder for every PDU it may receive or find in a capture.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from siprotec_toolkit.formats import ber, mms_data
from siprotec_toolkit.formats.ber import tlv

# ConfirmedServiceRequest / Response choice numbers (ISO 9506-2)
SERVICES = {
    0: "status", 1: "getNameList", 2: "identify", 3: "rename", 4: "read", 5: "write",
    6: "getVariableAccessAttributes", 7: "defineNamedVariable", 8: "defineScatteredAccess",
    9: "getScatteredAccessAttributes", 10: "deleteVariableAccess", 11: "defineNamedVariableList",
    12: "getNamedVariableListAttributes", 13: "deleteNamedVariableList", 14: "defineNamedType",
    15: "getNamedTypeAttributes", 16: "deleteNamedType", 17: "input", 18: "output",
    19: "takeControl", 20: "relinquishControl", 21: "defineSemaphore", 22: "deleteSemaphore",
    23: "reportSemaphoreStatus", 24: "reportPoolSemaphoreStatus", 25: "reportSemaphoreEntryStatus",
    26: "initiateDownloadSequence", 27: "downloadSegment", 28: "terminateDownloadSequence",
    29: "initiateUploadSequence", 30: "uploadSegment", 31: "terminateUploadSequence",
    32: "requestDomainDownload", 33: "requestDomainUpload", 34: "loadDomainContent",
    35: "storeDomainContent", 36: "deleteDomain", 37: "getDomainAttributes", 38: "createProgramInvocation",
    39: "deleteProgramInvocation", 40: "start", 41: "stop", 42: "resume", 43: "reset", 44: "kill",
    45: "getProgramInvocationAttributes", 46: "obtainFile", 47: "defineEventCondition",
    48: "deleteEventCondition", 49: "getEventConditionAttributes", 50: "reportEventConditionStatus",
    51: "alterEventConditionMonitoring", 52: "triggerEvent", 53: "defineEventAction",
    54: "deleteEventAction", 55: "getEventActionAttributes", 56: "reportEventActionStatus",
    57: "defineEventEnrollment", 58: "deleteEventEnrollment", 59: "alterEventEnrollment",
    60: "reportEventEnrollmentStatus", 61: "getEventEnrollmentAttributes", 62: "acknowledgeEventNotification",
    63: "getAlarmSummary", 64: "getAlarmEnrollmentSummary", 65: "readJournal", 66: "writeJournal",
    67: "initializeJournal", 68: "reportJournalStatus", 69: "createJournal", 70: "deleteJournal",
    71: "getCapabilityList", 72: "fileOpen", 73: "fileRead", 74: "fileClose", 75: "fileRename",
    76: "fileDelete", 77: "fileDirectory",
}

# The only confirmed services this client may send. Everything here reads.
READ_ONLY_SERVICES = frozenset({1, 2, 4, 6, 12})

# Services that change something in the server (shown in capture analysis).
CHANGING_SERVICES = frozenset({3, 5, 7, 8, 10, 11, 13, 14, 16, 18, 19, 20, 21, 22, 26, 27, 28, 32, 34, 36,
                               38, 39, 40, 41, 42, 43, 44, 46, 47, 48, 51, 52, 53, 54, 57, 58, 59, 62, 66,
                               67, 69, 70, 75, 76})

PDU_KINDS = {0: "confirmed-request", 1: "confirmed-response", 2: "confirmed-error", 3: "unconfirmed",
             4: "reject", 5: "cancel-request", 6: "cancel-response", 7: "cancel-error",
             8: "initiate-request", 9: "initiate-response", 10: "initiate-error", 11: "conclude-request",
             12: "conclude-response", 13: "conclude-error"}

# ObjectClass numbers for GetNameList
CLASS_NAMED_VARIABLE, CLASS_NAMED_VARIABLE_LIST, CLASS_JOURNAL, CLASS_DOMAIN = 0, 2, 8, 9


class ReadOnlyViolation(RuntimeError):
    """An outgoing PDU was not one of the read-only services. Nothing was sent."""


class MmsError(RuntimeError):
    pass


def _object_name(domain: str | None, item: str) -> bytes:
    """ObjectName: vmd-specific [0] or domain-specific [1] {domainId, itemId}."""
    if domain is None:
        return tlv(0x80, item.encode())
    return tlv(0xA1, tlv(0x1A, domain.encode()) + tlv(0x1A, item.encode()))


def _confirmed(invoke_id: int, service: bytes) -> bytes:
    return tlv(0xA0, tlv(0x02, ber.enc_int(invoke_id)) + service)


# ---- requests (read-only services only) ---------------------------------------------------

def identify(invoke_id: int) -> bytes:
    return _confirmed(invoke_id, tlv(0x82, b""))


def get_name_list(invoke_id: int, object_class: int, domain: str | None = None,
                  continue_after: str | None = None) -> bytes:
    scope = tlv(0x80, b"") if domain is None else tlv(0x81, domain.encode())
    body = tlv(0xA0, tlv(0x80, ber.enc_int(object_class))) + tlv(0xA1, scope)
    if continue_after:
        body += tlv(0x82, continue_after.encode())
    return _confirmed(invoke_id, tlv(0xA1, body))


def read(invoke_id: int, items: list[tuple[str, str]]) -> bytes:
    variables = b"".join(tlv(0x30, tlv(0xA0, _object_name(d, i))) for d, i in items)
    return _confirmed(invoke_id, tlv(0xA4, tlv(0xA1, tlv(0xA0, variables))))


def read_list(invoke_id: int, domain: str, name: str) -> bytes:
    """Read the values of a named variable list (an IEC 61850 dataset)."""
    return _confirmed(invoke_id, tlv(0xA4, tlv(0xA1, tlv(0xA1, _object_name(domain, name)))))


def get_variable_access_attributes(invoke_id: int, domain: str, item: str) -> bytes:
    return _confirmed(invoke_id, tlv(0xA6, tlv(0xA0, _object_name(domain, item))))


def get_named_variable_list_attributes(invoke_id: int, domain: str, name: str) -> bytes:
    return _confirmed(invoke_id, tlv(0xAC, _object_name(domain, name)))


def initiate_request(max_pdu: int = 65000) -> bytes:
    # servicesSupportedCalling as libiec61850 sends it: some servers refuse a shorter list.
    # It only announces capability; what is actually sent is limited by assert_read_only.
    services = bytes([0x03, 0xEE, 0x1C, 0x00, 0x00, 0x04, 0x08, 0x00, 0x00, 0x79, 0xEF, 0x18])
    detail = tlv(0x80, b"\x01") + tlv(0x81, b"\x05\xf1\x00") + tlv(0x82, services)
    return tlv(0xA8, tlv(0x80, ber.enc_int(max_pdu)) + tlv(0x81, b"\x05") + tlv(0x82, b"\x05")
               + tlv(0x83, b"\x0a") + tlv(0xA4, detail))


def conclude_request() -> bytes:
    return b"\x8b\x00"


def assert_read_only(pdu: bytes) -> None:
    """Raise unless pdu is an initiate, a conclude, or a confirmed request for a read-only service."""
    if not pdu:
        raise ReadOnlyViolation("empty PDU")
    if pdu[0] in (0xA8, 0x8B):  # initiate-request, conclude-request
        return
    if pdu[0] != 0xA0:
        raise ReadOnlyViolation(f"PDU type {pdu[0]:#04x} is not allowed")
    top, _ = ber.decode_one(pdu)
    kids = top.children()
    if len(kids) != 2 or kids[0].tag != 0x02:
        raise ReadOnlyViolation("malformed confirmed request")
    n = kids[1].number
    if n not in READ_ONLY_SERVICES:
        raise ReadOnlyViolation(f"service {SERVICES.get(n, n)} is not read-only")


# ---- decoding --------------------------------------------------------------------------------

@dataclass
class Pdu:
    kind: str
    invoke_id: int | None = None
    service: str = ""
    service_num: int | None = None
    body: ber.Tlv | None = None  # the service element
    raw: bytes = b""

    def summary(self) -> str:
        bits = [self.kind]
        if self.service:
            bits.append(self.service)
        if self.invoke_id is not None:
            bits.append(f"id {self.invoke_id}")
        return " ".join(bits)


def decode(raw: bytes) -> Pdu:
    top, _ = ber.decode_one(raw)
    kind = PDU_KINDS.get(top.number, f"pdu{top.number}")
    p = Pdu(kind, raw=raw)
    if top.number in (0, 1):
        kids = top.children()
        p.invoke_id = ber.to_uint(kids[0].value)
        if len(kids) > 1:
            svc = kids[1]
            p.service_num, p.service, p.body = svc.number, SERVICES.get(svc.number, f"service{svc.number}"), svc
    elif top.number == 2:
        kids = top.children()
        p.invoke_id = ber.to_uint(kids[0].value)
        p.body = kids[-1]
        p.service = error_text(kids[-1])
    elif top.number == 3:
        kids = top.children()
        if kids:
            p.body = kids[0]
            p.service = {0: "informationReport", 1: "unsolicitedStatus", 2: "eventNotification"}.get(
                kids[0].number, f"unconfirmed{kids[0].number}")
    elif top.number == 4:
        kids = top.children()
        for k in kids:
            if k.tag == 0x80:
                p.invoke_id = ber.to_uint(k.value)
            else:
                p.service = f"reject class {k.number} code {ber.to_int(k.value)}"
    else:
        p.body = top
    return p


ERROR_CLASSES = {0: "vmd-state", 1: "application-reference", 2: "definition", 3: "resource", 4: "service",
                 5: "service-preempt", 6: "time-resolution", 7: "access", 8: "initiate", 9: "conclude",
                 10: "cancel", 11: "file", 12: "others"}


def error_text(service_error: ber.Tlv) -> str:
    for k in service_error.children():
        if k.tag == 0xA0:
            for c in k.children():
                return f"error {ERROR_CLASSES.get(c.number, c.number)} code {ber.to_int(c.value)}"
    return "error"


DATA_ACCESS_ERRORS = {0: "object-invalidated", 1: "hardware-fault", 2: "temporarily-unavailable",
                      3: "object-access-denied", 4: "object-undefined", 5: "invalid-address",
                      6: "type-unsupported", 7: "type-inconsistent", 8: "object-attribute-inconsistent",
                      9: "object-access-unsupported", 10: "object-non-existent", 11: "object-value-invalid"}


@dataclass
class AccessResult:
    value: mms_data.Value | None
    error: str = ""


def parse_read_response(body: ber.Tlv) -> list[AccessResult]:
    out = []
    lst = ber.find(body.children(), 0xA1)
    for r in (lst.children() if lst else []):
        if r.tag == 0x80:
            out.append(AccessResult(None, DATA_ACCESS_ERRORS.get(ber.to_int(r.value), f"error {ber.to_int(r.value)}")))
        else:
            out.append(AccessResult(mms_data.decode(r)))
    return out


def parse_name_list(body: ber.Tlv) -> tuple[list[str], bool]:
    kids = body.children()
    names = [ber.to_str(t.value) for t in (ber.find(kids, 0xA0).children() if ber.find(kids, 0xA0) else [])]
    more = ber.find(kids, 0x81)  # moreFollows BOOLEAN DEFAULT TRUE
    return names, True if more is None or not more.value else bool(more.value[0])


def parse_identify(body: ber.Tlv) -> dict[str, str]:
    f = {c.tag: ber.to_str(c.value) for c in body.children()}
    return {"vendor": f.get(0x80, ""), "model": f.get(0x81, ""), "revision": f.get(0x82, "")}


@dataclass
class TypeSpec:
    kind: str
    components: list[tuple[str, "TypeSpec"]] = field(default_factory=list)  # structures
    element: "TypeSpec | None" = None  # arrays
    count: int = 0  # arrays: elements; strings: size
    size: int | None = None

    def plain(self):
        if self.kind == "structure":
            return {n: t.plain() for n, t in self.components}
        if self.kind == "array":
            return {"array": self.count, "of": self.element.plain() if self.element else None}
        return self.kind if self.size is None else f"{self.kind}({self.size})"


_TYPE_KIND = {3: "boolean", 4: "bit-string", 5: "integer", 6: "unsigned", 7: "float", 9: "octet-string",
              10: "visible-string", 11: "generalized-time", 12: "binary-time", 13: "bcd", 15: "obj-id",
              16: "mms-string", 17: "utc-time"}


def parse_type(t: ber.Tlv) -> TypeSpec:
    n = t.number
    if n == 2:
        comps = []
        lst = ber.find(t.children(), 0xA1)
        for c in (lst.children() if lst else []):
            parts = c.children()
            name = next((ber.to_str(p.value) for p in parts if p.tag == 0x80), "")
            ctype = next((p for p in parts if p.tag == 0xA1), None)
            comps.append((name, parse_type(ctype.children()[0]) if ctype else TypeSpec("?")))
        return TypeSpec("structure", comps)
    if n == 1:
        kids = t.children()
        cnt = next((ber.to_uint(k.value) for k in kids if k.tag == 0x81), 0)
        el = next((k for k in kids if k.tag == 0xA2), None)
        return TypeSpec("array", element=parse_type(el.children()[0]) if el else None, count=cnt)
    if n == 0:
        return TypeSpec("typeName")
    size = None
    if n in (4, 5, 6, 9, 10, 16) and t.value:
        size = ber.to_int(t.value)
    return TypeSpec(_TYPE_KIND.get(n, f"type{n}"), size=size)


def parse_gvaa(body: ber.Tlv) -> TypeSpec:
    ts = ber.find(body.children(), 0xA2)
    if ts is None or not ts.children():
        raise MmsError("no type in GetVariableAccessAttributes response")
    return parse_type(ts.children()[0])


def parse_object_name(t: ber.Tlv) -> tuple[str | None, str]:
    if t.tag == 0xA1:
        d, i = t.children()[:2]
        return ber.to_str(d.value), ber.to_str(i.value)
    return None, ber.to_str(t.value)


def parse_gnvla(body: ber.Tlv) -> list[tuple[str | None, str]]:
    out = []
    lst = ber.find(body.children(), 0xA1)
    for v in (lst.children() if lst else []):
        spec = ber.find(v.children(), 0xA0)
        if spec and spec.children():
            out.append(parse_object_name(spec.children()[0]))
    return out


def parse_information_report(body: ber.Tlv) -> tuple[str, list[AccessResult]]:
    """(variable list name, results). IEC 61850 reports use the name RPT; results[0] is RptID."""
    kids = body.children()
    name = ""
    if kids and kids[0].tag == 0xA1 and kids[0].children():
        name = parse_object_name(kids[0].children()[0])[1]
    results = []
    lst = next((k for k in kids if k.tag == 0xA0 and k is not kids[0]), None)
    for r in (lst.children() if lst else []):
        results.append(AccessResult(None, "error") if r.tag == 0x80 else AccessResult(mms_data.decode(r)))
    return name, results
