---
name: siprotec-station-troubleshooting
description: Troubleshoot an IEC 61850 station (GOOSE, SV, PTP, MMS) from SCD files, network captures and, only with the engineer's go-ahead, a read-only MMS survey.
---

# IEC 61850 station troubleshooting

Work from files first; contact a device only when the engineer asks for it.

1. `check_scl` on the SCD (or `dz5_station` for a station file inside a .dz5): IEDs, control blocks,
   subscriptions, issues.
2. After any engineering change: `station_diff` old vs new SCD (pass `renames` for IEDs renamed on purpose) and
   `check_supervision`.
3. Network behaviour: `analyze_capture` on a .pcap/.pcapng with the SCD. Read findings by severity: GOOSE
   stNum/sqNum gaps and TAL, SV smpCnt losses and smpSynch, PTP grandmaster and clock class, MMS writes,
   bandwidth per VLAN against the 60 % SV rule.
4. Device state: prefer `compare_mms_survey` on a saved survey. `mms_survey` (live, read-only) exists only if the
   server was started with --allow-live-read; ask the engineer first, then pass confirm_read_only=True. It takes
   one of the device's MMS client connections while it runs.
5. Back limits and rules with `search_manuals` (document and page).

Answer with the likely cause first, the evidence (tool and finding), and the next check to confirm it.
