"""DIGSI export/import flows, written against a small desktop interface so they
can be tested without DIGSI. ``pywinauto_desk.PywinautoDesk`` drives the real
DIGSI; tests use a fake.

Safety, by design:
* Export only reads the project.
* Import fills the dialog and then STOPS. It never presses the final Import
  button: Matthew checks the dialog and clicks it himself. It also refuses to
  run unless DIGSI's title shows the project copy you name.
* Nothing here talks to a relay; online functions are never touched.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Protocol

from siprotec_toolkit.formats import teax


class Desk(Protocol):
    def window_title(self, title_re: str) -> str: ...
    def select_tree_item(self, tree_re: str, path: list[str]) -> None: ...
    def context_menu(self, labels_re: list[str]) -> None: ...
    def wait_dialog(self, title_re: str, timeout_s: float = 30) -> None: ...
    def set_combo(self, label_re: str, value_re: str) -> str: ...
    def set_edit(self, label_re: str, text: str) -> None: ...
    def click(self, button_re: str) -> None: ...
    def screenshot(self, path: Path) -> None: ...


def load_recipe(path: str | Path | None = None) -> dict:
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return json.loads(resources.files("siprotec_toolkit.digsi").joinpath("recipe.json").read_text(encoding="utf-8"))


@dataclass
class Result:
    ok: bool
    message: str
    file: str = ""


def export_teax(desk: Desk, device_path: list[str], out: Path, recipe: dict | None = None,
                poll_s: float = 1.0) -> Result:
    """Right-click the device in the project tree > Export > TEA-X > save to ``out``.
    Succeeds only when a new file at ``out`` loads as TEA-X."""
    r = recipe or load_recipe()
    e = r["export"]
    out = Path(out)
    before = out.stat().st_mtime if out.exists() else None
    desk.window_title(r["main_window"])
    desk.select_tree_item(r["project_tree"], device_path)
    desk.context_menu(e["menu"])
    desk.wait_dialog(e["dialog"])
    desk.set_combo(e["format_combo"], e["format_value"])
    desk.set_edit(e["path_edit"], str(out))
    desk.click(e["go_button"])
    deadline = time.monotonic() + float(e.get("timeout_s", 300))
    while time.monotonic() < deadline:
        if out.exists() and (before is None or out.stat().st_mtime > before):
            try:
                d = teax.load(out)
                return Result(True, f"exported {len(d.settings)} settings from {d.project}", str(out))
            except Exception:  # noqa: BLE001 - DIGSI may still be writing
                pass
        time.sleep(poll_s)
    return Result(False, f"no new TEA-X at {out} after {e.get('timeout_s', 300)} s")


def prepare_import(desk: Desk, device_path: list[str], file: Path, project_copy: str,
                   recipe: dict | None = None, screenshot: Path | None = None) -> Result:
    """Open the import dialog for the device and fill in ``file``; never confirm.
    Refuses unless the DIGSI window title contains ``project_copy``."""
    r = recipe or load_recipe()
    i = r["import"]
    file = Path(file)
    if not project_copy.strip():
        return Result(False, "name the project copy to import into (--project-copy)")
    teax.load(file)  # refuse a file the toolkit cannot read
    title = desk.window_title(r["main_window"])
    if project_copy.lower() not in title.lower():
        return Result(False, f"DIGSI shows {title!r}, not the project copy {project_copy!r}; nothing done")
    desk.select_tree_item(r["project_tree"], device_path)
    desk.context_menu(i["menu"])
    desk.wait_dialog(i["dialog"])
    desk.set_edit(i["path_edit"], str(file))
    if screenshot:
        desk.screenshot(screenshot)
    return Result(True, "import dialog filled in; check it in DIGSI and click Import yourself", str(file))
