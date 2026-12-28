"""Write the synthetic capture of the process bus course case.

    python tests/make_case_capture.py

The merging unit publishes revision 2 of its stream; the relay's station file
still says 1. The grandmaster is in holdover: true, but not the cause.
"""

from pathlib import Path

import netgen as ng

OUT = Path(__file__).parents[1] / "courses" / "process-bus-bay" / "case" / "after-update.pcapng"
GM = bytes.fromhex("0200000000f00001")
REL_MAC = bytes.fromhex("0200000000b1")


def frames() -> list[tuple[float, bytes]]:
    t0, rate = 1_800_000_000.0, 4800
    out = [(t0 + i / rate, ng.sv(i, sv_id="MU1_BAY1", conf_rev=2, synch=1, gm=GM)) for i in range(1920)]
    for k in range(2):
        out.append((t0 + 0.0123 + k * 0.3, ng.goose(4, 118 + k, t=t0 - 600, conf_rev=2)))
        trip = ng.goose(1, 940 + k, t=t0 - 9000, appid=0x11, gocb="REL1PROT/LLN0$GO$GoCB1", dataset="REL1PROT/LLN0$DS_Trip",
                        go_id="REL1/PROT/GoCB1", conf_rev=1, dst="01-0C-CD-01-00-11", pos="01")
        out.append((t0 + 0.0451 + k * 0.3, trip[:6] + REL_MAC + trip[12:]))
    out.append((t0 + 0.2, ng.ptp_announce(77, gm=GM, clock_class=7)))
    return sorted(out, key=lambda x: x[0])


if __name__ == "__main__":
    ng.write_pcapng(OUT, frames())
    print(OUT, OUT.stat().st_size)
