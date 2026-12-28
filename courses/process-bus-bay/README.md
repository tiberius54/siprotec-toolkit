# Course: Commission a process bus bay

    siprotec course check courses/process-bus-bay
    siprotec course build courses/process-bus-bay --edition mine

Screenshots go in `data/courses/process-bus-bay/media/` (git-ignored):

| File | Source |
| --- | --- |
| `mu-stream-settings.png` | step 24 of the MU_PCB101 guide (`data/guides/MU_PCB101/screens/024.png`) |
| `mu/steplog.json`, `mu/screens/` | `data/guides/MU_PCB101/` |
| `pr01/steplog.json`, `pr01/screens/` | `data/guides/PR01/` |

Without the step logs the page still builds, and the walkthroughs say so.

## The case

`case/after-update.pcapng` and `case/relay-station.scd` are synthetic. Write the
capture again with `python tests/make_case_capture.py`; a test checks that the
file and the script agree. The tables in the case are read from these two files
by `core/capture_checks.py` when the page is built.
