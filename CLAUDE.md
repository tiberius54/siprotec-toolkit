# Rules for AI agents working in this repo

- Never write to a live relay. No firmware changes, setting uploads or loads,
  through DIGSI, SIPROTEC Tools, MMS or anything else. SIPROTEC Tools is used
  for reading (log pulling) only.
- Writes go only to offline copies: edit a TEA-X copy, import into a project
  copy, re-export and diff. Matthew approves every import.
- Prefer exported files (TEA-X, SCD/IID, COMTRADE) over screen control.
  Screen control is glue for export/import clicks and screenshots.
- Protection math lives in `core/` with unit tests, never only in an agent's reasoning.
- Real customer data stays in `data/` (git-ignored). Fixtures must be scrubbed
  of customer and substation names.
- Step logs must validate against `capture/steplog.schema.json`.
