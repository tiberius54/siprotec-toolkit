"""The real desktop for ``flows``: DIGSI 5 through Windows UI Automation (pywinauto).

Controls are found by their accessible names, not by screen position, so the
script does not depend on window size, theme or resolution.
"""

from __future__ import annotations

import re
import time
from pathlib import Path


def _rx(pattern: str):
    return re.compile(pattern, re.I)


class PywinautoDesk:
    def __init__(self) -> None:
        from pywinauto import Desktop  # Windows only; pip install pywinauto

        self._desktop = Desktop(backend="uia")
        self.main = None
        self.dialog = None

    def window_title(self, title_re: str) -> str:
        for w in self._desktop.windows():
            if _rx(title_re).search(w.window_text() or ""):
                self.main = w
                w.set_focus()
                return w.window_text()
        raise LookupError(f"no DIGSI window matching {title_re!r}; start DIGSI and open the project")

    def _find(self, root, rx, control_type=None):
        for c in root.descendants(control_type=control_type) if control_type else root.descendants():
            if rx.search(c.window_text() or ""):
                return c
        raise LookupError(f"no {control_type or 'control'} matching {rx.pattern!r}")

    def select_tree_item(self, tree_re: str, path: list[str]) -> None:
        node = None
        scope = self.main
        for part in path:
            node = self._find(scope, _rx(rf"^{re.escape(part)}$"), "TreeItem")
            try:
                node.expand()
            except Exception:  # noqa: BLE001 - leaves cannot expand
                pass
            scope = node
        node.select()
        node.click_input(button="right")
        time.sleep(0.5)

    def context_menu(self, labels_re: list[str]) -> None:
        for label in labels_re:
            menu_root = self._desktop
            item = None
            for w in menu_root.windows():
                try:
                    item = self._find(w, _rx(label), "MenuItem")
                    break
                except LookupError:
                    continue
            if item is None:
                raise LookupError(f"no menu item matching {label!r}")
            item.click_input()
            time.sleep(0.5)

    def wait_dialog(self, title_re: str, timeout_s: float = 30) -> None:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            for w in [*self._desktop.windows(), *self.main.children(control_type="Window")]:
                if _rx(title_re).search(w.window_text() or ""):
                    self.dialog = w
                    w.set_focus()
                    return
            time.sleep(0.5)
        raise LookupError(f"dialog {title_re!r} did not open")

    def _labelled(self, label_re: str, control_type: str):
        """The control named like the label, or the first one after a text that matches it."""
        rx = _rx(label_re)
        items = self.dialog.descendants()
        for k, c in enumerate(items):
            if rx.search(c.window_text() or ""):
                if c.element_info.control_type == control_type:
                    return c
                for nxt in items[k + 1:k + 6]:
                    if nxt.element_info.control_type == control_type:
                        return nxt
        raise LookupError(f"no {control_type} for label {label_re!r} in {self.dialog.window_text()!r}")

    def set_combo(self, label_re: str, value_re: str) -> str:
        combo = self._labelled(label_re, "ComboBox")
        combo.expand()
        for item in combo.descendants(control_type="ListItem"):
            if _rx(value_re).search(item.window_text() or ""):
                item.select()
                return item.window_text()
        raise LookupError(f"no entry matching {value_re!r} in {label_re!r}")

    def set_edit(self, label_re: str, text: str) -> None:
        edit = self._labelled(label_re, "Edit")
        edit.set_edit_text(text)

    def click(self, button_re: str) -> None:
        self._find(self.dialog, _rx(button_re), "Button").click_input()

    def screenshot(self, path: Path) -> None:
        (self.dialog or self.main).capture_as_image().save(str(path))

    def dump(self, path: Path) -> None:
        """Write every window's control tree (for checking recipe labels)."""
        with open(path, "w", encoding="utf-8") as f:
            for w in self._desktop.windows():
                f.write(f"=== {w.window_text()!r}\n")
                for c in w.descendants():
                    f.write(f"{c.element_info.control_type:12s} {c.window_text()!r}\n")
