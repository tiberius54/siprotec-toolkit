"""Record an engineering session as a step log with screenshots.

Session folder layout:
    <sessions>/<id>/steplog.json
    <sessions>/<id>/screens/007.png
    <sessions>/<id>/teax/007.teax     snapshot of the watched export, if it changed

If a TEA-X export path is watched, each step compares the current export
with the last snapshot. When DIGSI has written a new export since the last
step, the setting differences become that step's verified_changes.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from siprotec_toolkit.capture import steplog
from siprotec_toolkit.core import settings_diff
from siprotec_toolkit.formats import teax

Screenshotter = Callable[[Path], None]


def default_screenshot(path: Path) -> None:
    """Full-screen capture (all monitors) with Pillow; works on Windows and macOS."""
    from PIL import ImageGrab

    ImageGrab.grab(all_screens=True).save(path)


class Recorder:
    def __init__(
        self,
        root: str | Path,
        session_id: str,
        title: str,
        *,
        device: str = "",
        tool: str = "DIGSI 5",
        driver: str = "human",
        watch_teax: str | Path | None = None,
        screenshot: Screenshotter = default_screenshot,
    ) -> None:
        self.dir = Path(root) / session_id
        self.screens = self.dir / "screens"
        self.snaps = self.dir / "teax"
        self.log_path = self.dir / "steplog.json"
        self.watch = Path(watch_teax) if watch_teax else None
        self.screenshot = screenshot
        self.screens.mkdir(parents=True, exist_ok=True)

        if self.log_path.exists():
            self.log = steplog.load(self.log_path)
        else:
            extra = {"started": datetime.now().astimezone().isoformat(timespec="seconds")}
            if device:
                extra["device"] = device
            self.log = steplog.new_session(session_id, title, tool=tool, driver=driver, **extra)
            steplog.save(self.log, self.log_path)

        self._last_snap: Path | None = None
        self._last_mtime: float | None = None
        if self.watch and self.watch.exists():
            self._last_snap = self._snapshot("000")

    def _snapshot(self, tag: str) -> Path:
        self.snaps.mkdir(exist_ok=True)
        dst = self.snaps / f"{tag}.teax"
        shutil.copy2(self.watch, dst)
        self._last_mtime = self.watch.stat().st_mtime
        return dst

    def _teax_changes(self, tag: str) -> list[dict] | None:
        """Verified changes since the last snapshot, or None if no new export."""
        if not self.watch or not self.watch.exists():
            return None
        if self._last_mtime is not None and self.watch.stat().st_mtime == self._last_mtime:
            return None
        snap = self._snapshot(tag)
        if self._last_snap is None:
            self._last_snap = snap
            return None
        changes = settings_diff.diff(teax.load(self._last_snap), teax.load(snap))
        self._last_snap = snap
        return settings_diff.as_steps(changes)

    def capture(self, stage: str, action: str, *, ui_path: str = "", why: str = "",
                notes: str = "", manual_refs: list[dict] | None = None, shot: bool = True,
                image: str | Path | None = None) -> dict:
        """Add a step. image = a screenshot already taken (moved in); else one is taken now."""
        n = len(self.log["steps"]) + 1
        tag = f"{n:03d}"
        fields: dict = {}
        if image or shot:
            png = self.screens / f"{tag}.png"
            if image:
                Path(image).replace(png)
            else:
                self.screenshot(png)
            fields["screens"] = {"after": f"screens/{png.name}"}
        if ui_path:
            fields["ui_path"] = ui_path
        if why:
            fields["why"] = why
        if notes:
            fields["notes"] = notes
        if manual_refs:
            fields["manual_refs"] = manual_refs
        changes = self._teax_changes(tag)
        if changes is not None:
            fields["verified_changes"] = changes
        step = steplog.add_step(self.log, stage, action, **fields)
        steplog.save(self.log, self.log_path)
        return step

    def undo(self) -> dict | None:
        """Remove the last step (its screenshot stays on disk)."""
        if not self.log["steps"]:
            return None
        step = self.log["steps"].pop()
        steplog.save(self.log, self.log_path)
        return step
