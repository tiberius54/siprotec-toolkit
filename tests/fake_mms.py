"""A small MMS server for tests: speaks the ISO stack, answers the read-only
services from an in-memory model, and records every service it is asked for."""

from __future__ import annotations

import socket
import threading

from siprotec_toolkit.formats import ber, mms_data
from siprotec_toolkit.formats.ber import tlv
from siprotec_toolkit.mms import iso, pdu

V = mms_data.Value


def enc_type(spec) -> bytes:
    """spec: a Data kind name, or a list of (name, spec) for a structure."""
    if isinstance(spec, list):
        comps = b"".join(tlv(0x30, tlv(0x80, n.encode()) + tlv(0xA1, enc_type(s))) for n, s in spec)
        return tlv(0xA2, tlv(0xA1, comps))
    n = mms_data.NUM[spec]
    return tlv(0x80 | n, b"" if spec in ("boolean", "utc-time") else b"\x20")


class FakeServer:
    def __init__(self, model: dict[str, dict[str, V]], types: dict[tuple[str, str], list] | None = None,
                 lists: dict[tuple[str, str], list[tuple[str, str]]] | None = None, page: int = 25,
                 refuse: bool = False) -> None:
        self.model = model  # domain -> item -> Value (leaves and whole control blocks)
        self.names = {d: sorted(self._all_names(items)) for d, items in model.items()}
        self.types = types or {}
        self.lists = lists or {}
        self.page = page
        self.refuse = refuse
        self.services: list[str] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    @staticmethod
    def _all_names(items) -> set[str]:
        out = set()
        for name in items:
            parts = name.split("$")
            for i in range(1, len(parts) + 1):
                out.add("$".join(parts[:i]))
        return out

    def close(self) -> None:
        self.sock.close()

    # ---- wire ----
    def _serve(self) -> None:
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        buf = b""
        data = b""
        with conn:
            while True:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                tpkts, buf = iso.split_tpkts(buf)
                for tp in tpkts:
                    c = iso.parse_cotp(tp)
                    if c.code == 0xE0:
                        conn.sendall(iso.tpkt(bytes([6, 0xD0, 0, 1, 0, 1, 0])))
                        continue
                    data += c.data
                    if not c.eot:
                        continue
                    spdu, data = data, b""
                    reply = self._handle(spdu)
                    if reply is None:
                        return
                    for t in iso.cotp_dt(reply, 1024):
                        conn.sendall(iso.tpkt(t))

    def _handle(self, spdu: bytes) -> bytes | None:
        kind, ppdu = iso.parse_session(spdu)
        if kind == "connect":
            if self.refuse:
                return bytes([12, 0])
            init = pdu.decode(iso.parse_acse(iso.parse_presentation(ppdu)[1]).user)
            assert init.kind == "initiate-request"
            self.services.append("initiate")
            resp = tlv(0xA9, tlv(0x80, ber.enc_int(16000)) + tlv(0x81, b"\x05") + tlv(0x82, b"\x05")
                       + tlv(0x83, b"\x0a") + tlv(0xA4, tlv(0x80, b"\x01") + tlv(0x81, b"\x05\xf1\x00")
                                                  + tlv(0x82, b"\x03" + b"\x6a\x08" + b"\x00" * 9)))
            aare = tlv(0x61, tlv(0xA1, tlv(0x06, ber.enc_oid(iso.OID_MMS_CTX))) + tlv(0xA2, tlv(0x02, b"\x00"))
                       + tlv(0xA3, tlv(0xA1, tlv(0x02, b"\x00"))) + tlv(0xBE, tlv(0x28, tlv(0x02, b"\x03") + tlv(0xA0, resp))))
            cpa = tlv(0x31, tlv(0xA0, tlv(0x80, b"\x01")) + tlv(0xA2, tlv(0x83, b"\x00\x00\x00\x01")
                                                                   + iso.user_data(iso.PCI_ACSE, aare)))
            params = bytes([5, 6, 0x13, 1, 0, 0x16, 1, 2]) + bytes([0xC1, len(cpa)]) + cpa
            return bytes([14, len(params)]) + params
        if kind == "finish":
            self.services.append("release")
            rlre = iso.user_data(iso.PCI_ACSE, tlv(0x63, tlv(0x80, b"\x00")))
            return bytes([10, len(rlre) + 2, 0xC1, len(rlre)]) + rlre
        _, mms = iso.parse_presentation(ppdu)
        req = pdu.decode(mms)
        self.services.append(req.service)
        body = self._service(req)
        if body is None:
            out = tlv(0xA4, tlv(0x80, ber.enc_int(req.invoke_id)) + tlv(0x81, b"\x01"))
        elif body[:1] == b"!":
            out = tlv(0xA2, tlv(0x02, ber.enc_int(req.invoke_id)) + tlv(0xA2, tlv(0xA0, tlv(0x82, b"\x02"))))
        else:
            out = tlv(0xA1, tlv(0x02, ber.enc_int(req.invoke_id)) + body)
        return iso.SESSION_DATA + iso.user_data(iso.PCI_MMS, out)

    def _service(self, req: pdu.Pdu) -> bytes | None:
        b = req.body
        if req.service == "identify":
            return tlv(0xA2, tlv(0x80, b"TestVendor") + tlv(0x81, b"7SX85") + tlv(0x82, b"V10.00"))
        if req.service == "getNameList":
            kids = b.children()
            cls = ber.to_int(kids[0].children()[0].value)
            scope = kids[1].children()[0]
            after = next((ber.to_str(k.value) for k in kids if k.tag == 0x82), None)
            if cls == pdu.CLASS_DOMAIN:
                names = sorted(self.model)
            elif cls == pdu.CLASS_NAMED_VARIABLE:
                names = self.names.get(ber.to_str(scope.value), [])
            elif cls == pdu.CLASS_NAMED_VARIABLE_LIST:
                names = sorted(n for d, n in self.lists if d == ber.to_str(scope.value))
            else:
                names = []
            if after:
                names = [n for n in names if n > after]
            part, more = names[:self.page], len(names) > self.page
            return tlv(0xA1, tlv(0xA0, b"".join(tlv(0x1A, n.encode()) for n in part))
                       + tlv(0x81, b"\xff" if more else b"\x00"))
        if req.service == "read":
            lst = b.children()[0].children()[0]
            res = b""
            for v in lst.children():
                d, i = pdu.parse_object_name(v.children()[0].children()[0])
                val = self.model.get(d, {}).get(i)
                res += mms_data.encode(val) if val is not None else tlv(0x80, b"\x0a")
            return tlv(0xA4, tlv(0xA1, res))
        if req.service == "getVariableAccessAttributes":
            d, i = pdu.parse_object_name(b.children()[0].children()[0])
            fc = i.split("$")[1]
            spec = self.types.get((d, fc))
            if spec is None:
                return b"!"
            return tlv(0xA6, tlv(0x80, b"\x00") + tlv(0xA2, enc_type(spec)))
        if req.service == "getNamedVariableListAttributes":
            d, n = pdu.parse_object_name(b.children()[0])
            members = self.lists.get((d, n))
            if members is None:
                return b"!"
            body = b"".join(tlv(0x30, tlv(0xA0, tlv(0xA1, tlv(0x1A, md.encode()) + tlv(0x1A, mi.encode()))))
                            for md, mi in members)
            return tlv(0xAC, tlv(0x80, b"\x00") + tlv(0xA1, body))
        return None  # anything else is rejected
