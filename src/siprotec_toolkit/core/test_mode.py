"""Test mode and simulation: what a subscriber does with a message.

Rules: IEC 61850-7-4 Table A.2 as listed in the knowledge pack entry
test.mod_beh_table, LPHD.Sim (IEC 61850-7-1), and test.sv_beh_mismatch for
sampled values in SIPROTEC 5.
"""

from __future__ import annotations

from dataclasses import dataclass

# behaviour: (function runs, outputs operate, data with q.test=false, data with q.test=true, what it sends)
BEHAVIOUR = {
    "on": (True, True, "valid", "invalid", "q.test=false"),
    "on-blocked": (True, False, "valid", "invalid", "q.test=false"),
    "test": (True, True, "valid", "valid", "q.test=true"),
    "test/blocked": (True, False, "valid", "valid", "q.test=true"),
    "off": (False, False, "not processed", "not processed", "q.validity=invalid"),
}


@dataclass(frozen=True)
class Result:
    source: str | None      # "real", "simulated", or None when nothing usable arrives
    data: str | None        # "valid", "invalid", "not processed"
    acts: bool              # the function acts on the message
    contact: bool           # and an output contact operates
    sends: str


def pick_source(sim_on: bool, real: bool, simulated: bool) -> str | None:
    """Which copy a subscriber listens to. Simulated messages count only while LPHD.Sim is on."""
    if sim_on and simulated:
        return "simulated"
    return "real" if real else None


def receive(beh: str, sim_on: bool, real_test: bool | None, sim_test: bool | None) -> Result:
    """A trip message arrives. `*_test` is its test flag, or None when that copy is not on the network."""
    runs, outputs, plain, flagged, sends = BEHAVIOUR[beh]
    source = pick_source(sim_on, real_test is not None, sim_test is not None)
    if source is None:
        return Result(None, None, False, False, sends)
    data = flagged if (sim_test if source == "simulated" else real_test) else plain
    acts = runs and data == "valid"
    return Result(source, data, acts, acts and outputs, sends)


def in_test(beh: str) -> bool:
    return beh.startswith("test")


def sv_used(relay_beh: str, mu_beh: str) -> bool:
    """A SIPROTEC 5 relay uses a stream only if it and the merging unit agree on Test."""
    return "off" not in (relay_beh, mu_beh) and in_test(relay_beh) == in_test(mu_beh)
