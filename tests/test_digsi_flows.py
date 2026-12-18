"""DIGSI click flows against a fake desktop (no DIGSI needed)."""

import shutil
from pathlib import Path

from siprotec_toolkit.digsi import flows

FIX = Path(__file__).parent / "fixtures" / "teax" / "before.teax"


class FakeDesk:
    def __init__(self, title="DIGSI 5 - NexusDev_guides_copy", export_to=None):
        self.title, self.export_to, self.calls = title, export_to, []

    def window_title(self, title_re):
        self.calls.append(("window", title_re))
        return self.title

    def select_tree_item(self, tree_re, path):
        self.calls.append(("tree", tuple(path)))

    def context_menu(self, labels_re):
        self.calls.append(("menu", tuple(labels_re)))

    def wait_dialog(self, title_re, timeout_s=30):
        self.calls.append(("dialog", title_re))

    def set_combo(self, label_re, value_re):
        self.calls.append(("combo", value_re))
        return "TEA-X"

    def set_edit(self, label_re, text):
        self.calls.append(("edit", text))

    def click(self, button_re):
        self.calls.append(("click", button_re))
        if self.export_to:
            shutil.copy(FIX, self.export_to)

    def screenshot(self, path):
        self.calls.append(("shot", str(path)))


def test_export_waits_for_a_readable_teax(tmp_path):
    out = tmp_path / "PR01.teax"
    desk = FakeDesk(export_to=out)
    r = flows.export_teax(desk, ["Site", "PR01"], out)
    assert r.ok and "settings" in r.message
    assert ("tree", ("Site", "PR01")) in desk.calls and ("edit", str(out)) in desk.calls


def test_export_fails_when_no_file_appears(tmp_path):
    recipe = flows.load_recipe()
    recipe["export"]["timeout_s"] = 0.2
    r = flows.export_teax(FakeDesk(), ["PR01"], tmp_path / "x.teax", recipe, poll_s=0.05)
    assert not r.ok


def test_import_fills_the_dialog_and_never_confirms(tmp_path):
    desk = FakeDesk()
    r = flows.prepare_import(desk, ["PR01"], FIX, "NexusDev_guides", screenshot=tmp_path / "d.png")
    assert r.ok and "click Import yourself" in r.message
    assert not [c for c in desk.calls if c[0] == "click"]
    assert ("edit", str(FIX)) in desk.calls


def test_import_refuses_outside_the_named_copy():
    desk = FakeDesk(title="DIGSI 5 - Customer_live_project")
    r = flows.prepare_import(desk, ["PR01"], FIX, "NexusDev_guides")
    assert not r.ok and [c[0] for c in desk.calls] == ["window"]
    assert not flows.prepare_import(FakeDesk(), ["PR01"], FIX, " ").ok
