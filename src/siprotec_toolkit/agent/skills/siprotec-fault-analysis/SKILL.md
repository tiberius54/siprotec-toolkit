---
name: siprotec-fault-analysis
description: Analyse a SIPROTEC 5 fault record (COMTRADE or a record inside a DIGSI .dz5) with the siprotec-toolkit MCP tools and write up what happened, with numbers from the tools only.
---

# Fault record analysis

Use the `siprotec-toolkit` MCP tools. Every number in your answer must come from a tool result, not from your own
arithmetic. Name records as a `.cfg` path or `archive.dz5#<number>`.

1. `toolkit_status` once, to see the rules and tools.
2. `fault_summary` for the record: fault type, inception, clearing, pickup/operate/trip/breaker timing, functions.
3. `analyze_record` for record health (bad channels, infinite values), phasors and the event sequence.
   Report any health finding before trusting a channel.
4. If inrush or overexcitation is a question, `harmonics` on the phase currents (2nd and 5th, % of fundamental).
5. Transformer differential (87T) trip: `check_87t` with the device's TEA-X and the side-to-measuring-point map.
   `max_margin` >= 1 means the computed point reached the operate region; below 1 means the recorded currents
   do not explain an 87T operate.
6. Earlier or similar events: `record_history` (a .dz5 gives every record), then `compare_records` for two of them.
7. Report for others: `fault_report` to a NEW .html path; pass `hide_names` when it leaves the team.

Write-up: one-sentence summary first, then a short timing table (ms from trigger), health caveats, and what
would confirm the conclusion. Say which tool each number came from. Never suggest changing relay settings on a live
device; setting changes go through the siprotec-settings-change workflow on a copy.
