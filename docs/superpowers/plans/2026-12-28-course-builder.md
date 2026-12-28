# Course builder implementation plan

**Goal:** build the course format, the edition gate and the page, proven by one finished lesson and lab.
**Spec:** `docs/superpowers/specs/2026-12-28-course-builder-design.md`
**Execution:** native, in one session. Matthew reviews the page after task 4 before the rest is written.

| Task | Files | Produces | Proven by |
| --- | --- | --- | --- |
| 1. Format | `courses/model.py`, `courses/course.schema.json` | `load(folder) -> Course`, `iter_blocks` | schema and dangling-reference tests |
| 2. Gate | `courses/editions.py` | `select(course, edition)`, `problems(...)`, `scan_html(...)` | internal, unmarked, unapproved picture and name all refused |
| 3. Page | `courses/player.{html,css,js}`, `courses/labs.js`, `courses/build.py` | `build(folder, edition, ...) -> BuildResult`, CLI `siprotec course` | node parity test against `core/network_load.py`; browser run offline |
| 4. Lesson 3, lab A | `courses/process-bus-bay/` | first review page | customer build passes with public facts only |
| 5. Rest of the pilot | same folder | other lessons, walkthrough, lab B, case, quiz | after the review |

## Review focus

- Browser blocks storage: the page still works and says progress is not saved.
- Course text containing `</script>` or HTML: shown as text, never run.
- A blocked name in different case, or inside an SVG picture: still found.
- A missing screenshot: shown as pending, build does not crash.
- A customer build without a blocked-names list: refused, not silently passed.
