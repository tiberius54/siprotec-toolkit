"""siprotec course check | build"""

from __future__ import annotations

import argparse
from pathlib import Path

from siprotec_toolkit.courses import build as cb
from siprotec_toolkit.courses import editions as ed
from siprotec_toolkit.courses.model import CourseError, load


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="siprotec course")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check the course files and what a customer edition would refuse")
    c.add_argument("folder")
    b = sub.add_parser("build", help="write one offline HTML page")
    b.add_argument("folder")
    b.add_argument("--edition", choices=ed.EDITIONS, default="mine")
    b.add_argument("--names", help="JSON file with blocked names and their replacements")
    b.add_argument("--media", help="screenshot folder (default data/courses/<id>/media)")
    b.add_argument("--out", help="output file (default data/courses/<id>/<id>_<edition>.html)")
    a = ap.parse_args(argv)
    try:
        course = load(a.folder)
        if a.cmd == "check":
            written = len(course.lessons)
            print(f"{course.data['title']}: {written} of {len(course.data['lessons'])} lessons written, files are valid")
            found = ed.problems(ed.select(course, "customer"), "customer", {})
            print("customer edition: " + ("no unmarked, internal or unapproved items" if not found else "would be refused"))
            for x in found:
                print("  " + x)
            return 0
        names = ed.load_names(a.names) if a.names else None
        base = Path("data/courses") / course.id
        r = cb.build(a.folder, a.edition, a.out or base / f"{course.id}_{a.edition}.html",
                     media=a.media or base / "media", names=names)
    except cb.EditionRefused as e:
        print(f"{a.edition} edition refused, nothing written:")
        for line in str(e).splitlines():
            print("  " + line)
        return 1
    except (CourseError, OSError, ValueError) as e:
        print(e)
        return 2
    print(f"{r.path}  {r.size / 1e6:.1f} MB")
    for x in r.pending:
        print(f"  picture pending: {x}")
    if a.edition != "mine":
        print("  look at every screenshot before this page goes out: text inside pictures is not checked")
    return 0
