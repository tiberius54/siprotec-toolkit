"""siprotec-digsi: fixed DIGSI clicks for TEA-X export and import (Windows).

    siprotec-digsi inspect [--out digsi_controls.txt]
        write the names of everything DIGSI shows (open the dialog first)
    siprotec-digsi export --device "Folder/PR01" --out C:\\exports\\PR01.teax
    siprotec-digsi import --device "Folder/PR01" --file C:\\exports\\PR01_edited.teax --project-copy "NexusDev_guides"
        fills in the import dialog and stops; you click Import in DIGSI

--device is the device's path in DIGSI's project tree, levels separated by /.
--recipe points at a corrected copy of recipe.json if DIGSI's labels differ.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from siprotec_toolkit.digsi import flows


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="siprotec-digsi", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inspect")
    i.add_argument("--out", default="digsi_controls.txt")
    for name in ("export", "import"):
        s = sub.add_parser(name)
        s.add_argument("--device", required=True)
        s.add_argument("--recipe")
        if name == "export":
            s.add_argument("--out", required=True)
        else:
            s.add_argument("--file", required=True)
            s.add_argument("--project-copy", required=True)
            s.add_argument("--screenshot", help="save a picture of the filled-in dialog")
    a = p.parse_args(argv)

    from siprotec_toolkit.digsi.pywinauto_desk import PywinautoDesk

    desk = PywinautoDesk()
    if a.cmd == "inspect":
        desk.dump(Path(a.out))
        print(f"wrote {a.out}")
        return 0
    recipe = flows.load_recipe(a.recipe)
    path = [x for x in a.device.replace("\\", "/").split("/") if x]
    if a.cmd == "export":
        r = flows.export_teax(desk, path, Path(a.out), recipe)
    else:
        r = flows.prepare_import(desk, path, Path(a.file), a.project_copy, recipe,
                                 Path(a.screenshot) if a.screenshot else None)
    print(("OK: " if r.ok else "FAILED: ") + r.message)
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
