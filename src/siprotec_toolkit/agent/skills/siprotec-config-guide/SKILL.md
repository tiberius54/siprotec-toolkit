---
name: siprotec-config-guide
description: Turn a finished SIPROTEC 5 project (TEA-X export, optional blank baseline and SCD) into a step-by-step DIGSI configuration guide, or record a live DIGSI session as a guide.
---

# Configuration guide from a finished project

1. `derive_guide` with the finished TEA-X, a blank `baseline_teax` of the same product code (so only real changes
   become steps) and the station SCD for GOOSE/SV steps, into a NEW folder. Every step's change comes from the
   files, not from you.
2. Check each step's `ui_path` (DIGSI menu path) against `search_manuals` and cite document and page. Mark any step
   you could not confirm instead of guessing.
3. To record a session instead: `start_session`, then `capture_step` per step (screenshot plus why), then
   `build_guide`. A watched TEA-X adds verified diffs per step.

Guides are for people to follow in DIGSI on a project copy. Keep customer and substation names out of anything
shared outside the team.
