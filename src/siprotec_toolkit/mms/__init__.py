"""Read-only IEC 61850 MMS client (ISO 9506 over ISO-on-TCP, RFC 1006).

Only these confirmed services can leave this package: Identify, GetNameList,
Read, GetVariableAccessAttributes and GetNamedVariableListAttributes. Every
outgoing PDU is checked against that list before it reaches the socket
(see pdu.assert_read_only), so no write, control, report enable, file
delete or any other changing service can be sent to a relay.
"""
