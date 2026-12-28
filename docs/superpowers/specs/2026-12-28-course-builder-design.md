# Course builder and process bus pilot: design

Approved by Matthew on 2026-12-28. The reviewed document, with the page sketch, is
https://claude.ai/artifact/4EbvuFHDyYjKw2mpcN6kbe. This file records what the code must keep.

- **Intent:** interactive training pages to hand to customers and teammates, for self-study, or to teach from.
- **Output:** one offline HTML file per course and edition. No login, no install, no network requests.
- **Editions:** `mine` (everything), `team` (names replaced, internal facts labelled), `customer` (public only).
- **Marks:** every block, rule and picture is public or internal. No mark means internal.
- **Customer gate:** the build stops and lists each item that is internal, a blocked name, or a DIGSI
  screenshot, manual excerpt or photo without a recorded approval. The finished page is scanned again.
- **Facts are linked:** rules by knowledge-pack ID; load figures computed by `core/network_load.py` at build time.
- **Lab math** in the page is tested against `core/`, and the page checks itself against built-in core values.
- **Learner progress** stays in the browser, with export and restore.
- **Presenter view:** larger text, instructor notes, timings, hidden answers. No notes in customer pages.
- **Look:** the web UI's navy and petrol, no Siemens logo, light and dark, phone and print.
- **Not in the first version:** learner tracking, certificates, translations, slide export, any relay or DIGSI link.

Approaches: one builder with course folders (chosen); hand-written HTML per topic (drifts); hosted site
(needs accounts, not offline).

The pilot's assumed learner knows DIGSI 5 basics and is new to process bus.
