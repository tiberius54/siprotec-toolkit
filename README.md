# siprotec-toolkit

A personal, files-first toolkit that acts as the missing programmable interface to
SIPROTEC 5 relays, DIGSI 5, SIGRA and SIPROTEC Tools, and turns real engineering
sessions into training material.

Design: [SIPROTEC engineering toolkit design](https://claude.ai/artifact/QmgcsmVjbx8tS4NmP89xBi)

## Layout

| Package | Purpose |
| --- | --- |
| `formats/` | TEA-X, SCL (SCD/IID/ICD), COMTRADE readers and writers |
| `core/` | Device model, settings diff, checks, fault analysis |
| `ui/` | Screen drivers for DIGSI 5, SIGRA, SIPROTEC Tools (glue only) |
| `capture/` | Step log schema and recorder |
| `generators/` | Guides, lab exercises, slides, quizzes from step logs |
| `knowledge/` | Manual index with page references |
| `agent/` | Tool registry with safety tiers, audit log, workflow skills, `setup-ai` |
| `mcp_server/` | MCP server built from the registry, for any AI agent |

## Step logs

Every session (captured live, or derived by diffing a finished project against a
template) is stored as a step log: see `src/siprotec_toolkit/capture/steplog.schema.json`.
Each step's settings change is proven by a TEA-X diff, not by the AI's account of it.

## Setup (Windows)

```
git clone https://github.com/tiberius54/siprotec-toolkit
cd siprotec-toolkit
python -m venv .venv
.venv\Scripts\activate
pip install -e .[all,dev]
pytest
```

## Web UI

```
siprotec-ui            # opens http://127.0.0.1:8765 (this computer only)
```

Tabs: fault records (health, waveforms, phasors, events), fault viewer (zoom,
two cursors, binary timeline, phasor diagram, sequence components, compare and
calculated channels, record history, one-click fault report (HTML that prints to
PDF, optional name hiding), CSV/COMTRADE export of the window on screen, saved
views per channel layout), project archive
(open a DIGSI .dz5 by path: devices, DIGSI history, fault records, IEC 61850
station, all read without DIGSI), device downloads (what SIPROTEC Tools
retrieved), settings (compare,
find), edit a copy (writes a new TEA-X, verified by diff), IEC 61850 station
check, network capture analysis, live MMS check (read-only), and recorded
training guides. Run it from the repo folder so the
Guides tab finds `sessions/`.

## Use

```
siprotec record data\comtrade\123_*.CFG        # health, phasors, events
siprotec diff before.teax after.teax             # settings changes
siprotec find PR01.teax "Definite-T 2"            # look up settings and ids
siprotec scl "IEC station 1.scd"                  # GOOSE/SV, subscriptions, checks
siprotec dz5 project.dz5                          # what a DIGSI archive holds
siprotec dz5 project.dz5 --record 123             # analyse a record straight from the archive
```

### SIPROTEC Tools downloads

```
siprotec retrieve                                 # everything in Downloads\SIPROTEC Tools
siprotec retrieve "C:\path\to\session" --device PR01 --log "trip"
siprotec retrieve --save                          # also copy the folders into data\retrieves
```

Reads what "Retrieve configuration and logs" collected, from a session, a folder
of sessions, one device or a zip: identity, versions, IP addresses, modules,
device logs (COMFEDE), fault list and COMTRADE records. It checks the TCF
against its own SHA-256 list, the device clock, missing logs or records and
communication supervision errors, and compares retrieves of the same relay
(matched by serial number) by names, versions, addresses and checksums. The
settings inside a TCF are a Siemens binary format and are not decoded: import
the TCF into a DIGSI project copy and export a TEA-X. The toolkit never starts
or controls SIPROTEC Tools.

### Network capture and live MMS (IEC 61850 troubleshooting)

```
siprotec capture processbus.pcapng --scd station.scd --link 100
siprotec mms 192.168.0.10 --scd station.scd --json survey.json --trace mms.pcap
siprotec mms --open survey.json --scd station.scd
```

`capture` reads pcap/pcapng (802.1Q, PRP trailers, HSR tags) and checks
GOOSE stNum/sqNum and timeAllowedToLive, SV smpCnt losses, smpSynch,
grandmaster and confRev, PTP grandmasters, clock class and the capture
clock's offset, MMS reports versus polling and any writes, and bandwidth per
VLAN against the 60 % SV rule. With `--scd` every stream is checked against its
control block (MAC, APPID, VLAN, priority, confRev, datSet, goID/svID, noASDU,
optional fields).

`mms` is a read-only MMS client: it can send only Identify, GetNameList,
Read, GetVariableAccessAttributes and GetNamedVariableListAttributes (every
outgoing PDU is checked before it reaches the socket). It never enables or
reserves a report, never writes, never operates. It reads the data model,
datasets, report/GOOSE/SV control blocks, Mod/Beh/Health, LPHD/LGOS/LSVS/LTMS,
quality and time stamps, and compares them with the SCD. The session uses one
of the device's MMS client connections (SIPROTEC 5: 6 per Ethernet module).
The trace opens in Wireshark.

### DIGSI export and import without AI screen control (Windows)

```
pip install -e .[digsi]
siprotec-digsi export --device "PR01" --out C:\exports\PR01.teax
siprotec-digsi import --device "PR01" --file C:\exports\PR01_edited.teax --project-copy "NexusDev_guides"
siprotec-digsi inspect --out digsi_controls.txt
```

Fixed clicks through Windows UI Automation, found by control names (not
screen positions), with the labels in `digsi/recipe.json`. Export waits until
a new TEA-X loads. Import refuses unless DIGSI's title shows the named project
copy, fills in the dialog and stops: you click Import. If DIGSI's labels
differ, run `inspect` with the dialog open and correct a copy of the recipe
(`--recipe`).

### Record a DIGSI session for a training guide

```
siprotec-record --id sv-subscription --title "Subscribe a 7SX85 to 6MU85 sampled values" ^
    --device 7SX85 --watch C:\exports\PR01.teax --root sessions
```

Ctrl+Alt+S captures a step (screenshot, then a short note), Ctrl+Alt+Z undoes
the last step, Ctrl+Alt+Q finishes and writes `guide.md` and `guide.html`
(images embedded, print to PDF from the browser). Re-export the TEA-X to the
watched path whenever a step changes settings: the next step records the
verified setting changes.

### MCP server (Claude Desktop, Claude Code, Codex, Astra)

```
siprotec-mcp      # stdio server
```

Claude Code: `claude mcp add siprotec -- C:\path\to\siprotec-toolkit\.venv\Scripts\siprotec-mcp.exe`

Tools: analyze_record, dz5_inventory, analyze_dz5_record, diff_teax, find_settings, edit_teax_copy (writes a new
file only), check_scl, start_session, capture_step, build_guide.

## Data

Real projects, fault records and screenshots go in `data/`, which Git ignores.
Only scrubbed samples go in `tests/fixtures/`.

## Derived guides and the manual index

Index the SIPROTEC / DIGSI manual PDFs once (needs `pip install -e .[manuals]`).
Split files named like `7SX82-85_V11_PDFpp2721-2760.pdf` are joined into one
document with the full manual's page numbers. The index lives in
`data/manuals.db` (git-ignored, the manuals are Siemens documents).

    siprotec manuals index "C:\path\to\manuals"
    siprotec manuals search overcurrent threshold

Derive the configuration steps of a finished project and write a guide
(steplog.json, guide.md, guide.html):

    siprotec derive data\teax\Siprotec_PR01.teax data\guides\PR01 --scd data\scl\station.scd

Add `--baseline blank.teax` (an export of a blank device with the same product
code and application template) so that only settings changed from the
defaults become steps. MCP tools: `derive_guide`, `search_manuals`.

## Knowledge pack

Rules, limits, code tables and test procedures, each written in our own words
with its source (document, Siemens entry ID, page). Checks, the web UI
(Knowledge tab) and AI tools (`knowledge_rules`, `known_issues`) show the entry
and its source, never the document.

    siprotec knowledge rules test mode
    siprotec knowledge rules --topic mms

Known Siemens firmware issues: parse the PMS Part 1 PDF once into
`data/knowledge/known_issues.json` (git-ignored), then check a device. A hit
means the device type and release match; check its prerequisite against the
settings before calling it a cause.

    siprotec knowledge build-issues "C:\path\to\Resources\PMS_SIPROTEC5_Devices_EN.pdf"
    siprotec knowledge issues data\teax\device.teax differential
    siprotec knowledge issues 7UT85 V09.30.01

Security advisories: which Siemens ProductCERT advisories cover a device and
firmware version, with the fix or mitigation. `--refresh` reads the public feed
into `data/knowledge/advisories.json`; the check itself is offline and sends
nothing about your devices. MCP tool: `security_advisories`.

    siprotec knowledge advisories --refresh
    siprotec knowledge advisories 7SX85 V11.00
    siprotec knowledge advisories RST2228 5.9.0

Process bus load: Mbit/s per SV stream (VLAN tag and PRP trailer counted),
streams per port within the 60 % rule, and GOOSE peak load. Stream types are
IEC 61869-9 names, optionally with the svID. Also in the Knowledge tab and as
the AI tool `sv_load`.

    siprotec knowledge sv-load                       # reference table, 8 channels
    siprotec knowledge sv-load F4800S2I12U3:SMV_MU1_Stream1 F4800S2I8U3 --link 100
    siprotec knowledge sv-load --goose 208:1         # 208-byte GOOSE, 1 ms minimum time

Fault currents from sequence impedances (symmetrical components, in
`core/fault_calc.py`): three-phase, phase-to-ground, phase-to-phase and
double phase-to-ground, with currents in amperes when you give the base. Use
it to check whether a recorded fault current is plausible; it is not a
short-circuit study. Also the AI tool `fault_calc`.

    siprotec knowledge fault-calc --z1 j0.1389 --z2 j0.1456 --z0 j0.25 --vf 1.05 --mva 100 --kv 138

Index the Resources folder next to the manuals for full-text search:
`siprotec manuals index "C:\path\to\Resources"`.

**Sharing.** `knowledge/pack/siemens_cleared.json` holds knowledge from Siemens
documents marked Restricted, cleared for our own use only. Anything handed
outside that use (for example ASU or Google training) leaves it out: run with
`SIPROTEC_SHARE_BUILD=1`, write a share copy with `siprotec knowledge export
share.json`, and run `siprotec knowledge share-check <folder>` on what you
hand over.

## Training courses

A course is a folder in `courses/`: `course.json`, one JSON file per lesson and our own drawings.
Building it gives one HTML file that works offline, keeps the learner's progress in the browser
and makes no network requests.

    siprotec course check courses/process-bus-bay
    siprotec course build courses/process-bus-bay                      # data/courses/<id>/<id>_mine.html
    siprotec course build courses/process-bus-bay --edition customer --names data/courses/names.json

Editions: `mine` holds everything, `team` replaces the names in the names file (`{"Real name":
"Station A"}`) and labels internal facts, `customer` holds public items only. Every block, quiz
question and picture carries `"mark": "public"` or `"internal"`; no mark counts as internal. The
customer build is refused, with a list, if anything internal is left, if a DIGSI screenshot, manual
excerpt or photo has no `approval` text, or if the finished page contains a blocked name or wording
from an internal rule. To leave an item out of an edition on purpose, list the others in its
`editions`. The check cannot read text inside screenshots: look at each one before a page goes out.

A course can also hold walkthroughs, made from a step log and its screenshots, and cases, where the
learner reads evidence, commits to an answer and then sees what `core/capture_checks.py` finds in the
same capture. Walkthroughs show DIGSI screens, so a customer edition refuses them without a recorded approval.

Screenshots live in `data/courses/<id>/media/`; a missing one shows as pending. Lab formulas in
`courses/labs.js` are tested against `core/`. Pictures need `pip install -e .[courses]`.

## Use with any AI

The toolkit works the same from Claude, OpenAI Codex, Gemini CLI, GitHub Copilot in VS Code, Cursor,
LM Studio (local models) or any other MCP client. One command connects a client:

```
siprotec setup-ai --list                      # supported clients and their config files
siprotec setup-ai --client codex              # show what would be written
siprotec setup-ai --client codex --write      # write it (old config backed up) and copy the skills
siprotec-mcp --http                           # or serve http://127.0.0.1:8766/mcp for other clients
```

Every tool comes from one registry (`src/siprotec_toolkit/agent/tools.py`) with a safety tier
(`read`, `write-copy`, `live-read`). No tool writes to a relay or imports into DIGSI; write tools
refuse an existing output path; the read-only live MMS survey is offered only with
`siprotec-mcp --allow-live-read`. Every call from any AI goes to `data/ai_audit/<date>.jsonl`
with the client name, arguments and a hash of the result. Rules for agents are in `AGENTS.md`;
four workflow skills (fault analysis, settings change, station troubleshooting, configuration
guide) are in `src/siprotec_toolkit/agent/skills/` and are also offered as MCP prompts.
