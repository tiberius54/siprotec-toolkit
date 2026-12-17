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
| `mcp_server/` | Tools exposed to any AI agent |

## Step logs

Every session (captured live, or derived by diffing a finished project against a
template) is stored as a step log: see `src/siprotec_toolkit/capture/steplog.schema.json`.
Each step's settings change is proven by a TEA-X diff, not by the AI's account of it.

## Setup

```
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -e .[dev]
pytest
```

## Data

Real projects, fault records and screenshots go in `data/`, which Git ignores.
Only scrubbed samples go in `tests/fixtures/`.
