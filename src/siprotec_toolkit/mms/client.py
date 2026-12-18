"""Read-only MMS client connection.

    with Connection("192.168.1.10") as c:
        print(c.identify())
        for d in c.domains(): ...

Every request goes through _request, which calls pdu.assert_read_only on the
exact bytes before they are written to the socket. There is no method here
that builds a write, a control, a report enable or a file operation.
"""

from __future__ import annotations

import socket
import time

from siprotec_toolkit.formats import ber
from siprotec_toolkit.mms import iso, pdu
from siprotec_toolkit.mms.trace import Trace

MMS_PORT, SECURE_MMS_PORT = 102, 3782
BATCH = 40  # variables per Read request


class ConnectError(RuntimeError):
    pass


class Connection:
    def __init__(self, host: str, port: int = MMS_PORT, timeout: float = 10.0, trace: Trace | None = None,
                 max_pdu: int = 65000) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.trace = trace
        self.max_pdu = max_pdu
        self.sock: socket.socket | None = None
        self._buf = b""
        self._invoke = 0
        self.tpdu_size = 1 << iso.TPDU_SIZE_CODE
        self.server_max_pdu: int | None = None
        self.services_supported = ""
        self.unsolicited: list[pdu.Pdu] = []  # should stay empty: this client never enables reports
        self.requests = 0

    # ---- connection ---------------------------------------------------------------------------
    def __enter__(self) -> "Connection":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def connect(self) -> dict:
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as e:
            raise ConnectError(f"no TCP connection to {self.host}:{self.port} ({e}). Check the IP, the port "
                               f"and that this PC is on the station network.") from e
        self.sock.settimeout(self.timeout)
        if self.trace:
            self.trace.open(self.sock.getsockname(), (self.host, self.port))
        self._send_raw(iso.tpkt(iso.cotp_cr()), "COTP connect request")
        cc = iso.parse_cotp(self._recv_tpkt())
        if cc.code != 0xD0:
            raise ConnectError(f"transport connection refused (COTP {cc.code:#x}). If the device uses "
                               f"Secure MMS (IEC 62351 TLS), a plain connection is not accepted.")
        if cc.tpdu_size:
            self.tpdu_size = cc.tpdu_size
        initiate = pdu.initiate_request(self.max_pdu)
        pdu.assert_read_only(initiate)
        payload = iso.session_connect(iso.presentation_connect(iso.acse_aarq(initiate)))
        self._send_cotp(payload, "associate request (MMS initiate)")
        kind, ppdu = iso.parse_session(self._recv_message())
        if kind != "accept":
            raise ConnectError(f"association refused by the server (session {kind}). The device may have no "
                               f"free MMS client slot (SIPROTEC 5: 6 per Ethernet module) or need Secure MMS.")
        _, acse_bytes = iso.parse_presentation(ppdu)
        a = iso.parse_acse(acse_bytes)
        if a.result not in (0, None):
            raise ConnectError(f"association rejected ({a.diagnostic or 'result ' + str(a.result)})")
        resp = pdu.decode(a.user) if a.user else None
        if resp is None or resp.kind != "initiate-response":
            raise ConnectError(f"MMS initiate failed ({resp.kind if resp else 'no MMS response'})")
        for k in resp.body.children():
            if k.tag == 0x80:
                self.server_max_pdu = ber.to_uint(k.value)
            if k.tag == 0xA4:
                for d in k.children():
                    if d.tag == 0x82:
                        self.services_supported = ber.to_bits(d.value)
        return {"host": self.host, "port": self.port, "max_pdu": self.server_max_pdu}

    def close(self) -> None:
        if not self.sock:
            return
        try:
            self._send_cotp(iso.session_finish(iso.user_data(iso.PCI_ACSE, iso.acse_rlrq())), "release request")
            self.sock.settimeout(2.0)
            self._recv_message()
        except (OSError, iso.IsoError, ConnectError):
            pass
        finally:
            try:
                self.sock.close()
            finally:
                self.sock = None
                if self.trace:
                    self.trace.close()

    # ---- transport ----------------------------------------------------------------------------
    def _send_raw(self, data: bytes, note: str) -> None:
        assert self.sock is not None
        if self.trace:
            self.trace.add("out", data, note)
        self.sock.sendall(data)

    def _send_cotp(self, spdu: bytes, note: str) -> None:
        for tp in iso.cotp_dt(spdu, self.tpdu_size):
            self._send_raw(iso.tpkt(tp), note)

    def _recv_tpkt(self) -> bytes:
        assert self.sock is not None
        while True:
            done, self._buf = iso.split_tpkts(self._buf)
            if done:
                first = done[0]
                # put the rest back (as TPKTs) for the next call
                self._buf = b"".join(iso.tpkt(x) for x in done[1:]) + self._buf
                if self.trace:
                    self.trace.add("in", iso.tpkt(first), "")
                return first
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout as e:
                raise ConnectError(f"no answer from {self.host} within {self.timeout:g} s") from e
            if not chunk:
                raise ConnectError("the server closed the connection")
            self._buf += chunk

    def _recv_message(self) -> bytes:
        """One complete SPDU, joining COTP data TPDUs until end of TSDU."""
        data = b""
        while True:
            t = iso.parse_cotp(self._recv_tpkt())
            if t.code == 0x80:
                raise ConnectError("the server disconnected the transport (COTP DR)")
            if t.code != 0xF0:
                continue
            data += t.data
            if t.eot:
                return data

    def _request(self, build) -> pdu.Pdu:
        self._invoke = (self._invoke + 1) % 0x7FFFFFFF
        iid = self._invoke
        mms = build(iid)
        pdu.assert_read_only(mms)  # the one gate every request passes
        p = pdu.decode(mms)
        self._send_cotp(iso.SESSION_DATA + iso.user_data(iso.PCI_MMS, mms), p.summary())
        self.requests += 1
        while True:
            kind, payload = iso.unwrap(self._recv_message())
            if not payload:
                if kind in ("finish", "disconnect", "abort", "ABRT"):
                    raise ConnectError(f"the server ended the association ({kind})")
                continue
            r = pdu.decode(payload)
            if self.trace:
                self.trace.annotate_last(r.summary())
            if r.kind == "unconfirmed":
                self.unsolicited.append(r)
                continue
            if r.invoke_id != iid:
                continue
            if r.kind == "confirmed-response":
                return r
            if r.kind == "confirmed-error":
                raise pdu.MmsError(r.service)
            if r.kind == "reject":
                raise pdu.MmsError(r.service or "request rejected")
            raise pdu.MmsError(f"unexpected {r.kind}")

    # ---- services (all read-only) -----------------------------------------------------------------
    def identify(self) -> dict[str, str]:
        return pdu.parse_identify(self._request(pdu.identify).body)

    def _name_list(self, object_class: int, domain: str | None) -> list[str]:
        out: list[str] = []
        after = None
        while True:
            r = self._request(lambda i: pdu.get_name_list(i, object_class, domain, after))
            names, more = pdu.parse_name_list(r.body)
            out += names
            if not more or not names:
                return out
            after = names[-1]

    def domains(self) -> list[str]:
        return self._name_list(pdu.CLASS_DOMAIN, None)

    def variables(self, domain: str) -> list[str]:
        return self._name_list(pdu.CLASS_NAMED_VARIABLE, domain)

    def variable_lists(self, domain: str) -> list[str]:
        return self._name_list(pdu.CLASS_NAMED_VARIABLE_LIST, domain)

    def journals(self, domain: str) -> list[str]:
        return self._name_list(pdu.CLASS_JOURNAL, domain)

    def read(self, domain: str, items: list[str]) -> list[pdu.AccessResult]:
        out: list[pdu.AccessResult] = []
        for i in range(0, len(items), BATCH):
            part = items[i:i + BATCH]
            r = self._request(lambda iid: pdu.read(iid, [(domain, x) for x in part]))
            res = pdu.parse_read_response(r.body)
            if len(res) != len(part):
                raise pdu.MmsError(f"read returned {len(res)} results for {len(part)} variables")
            out += res
        return out

    def read_one(self, domain: str, item: str) -> pdu.AccessResult:
        return self.read(domain, [item])[0]

    def type_of(self, domain: str, item: str) -> pdu.TypeSpec:
        return pdu.parse_gvaa(self._request(lambda i: pdu.get_variable_access_attributes(i, domain, item)).body)

    def list_members(self, domain: str, name: str) -> list[tuple[str | None, str]]:
        return pdu.parse_gnvla(self._request(lambda i: pdu.get_named_variable_list_attributes(i, domain, name)).body)

    def now(self) -> float:
        return time.time()
