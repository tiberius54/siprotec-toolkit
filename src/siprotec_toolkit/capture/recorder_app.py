"""Desktop step recorder for DIGSI sessions (Windows; also runs on macOS/Linux).

    python -m siprotec_toolkit.capture.recorder_app --id sv-subscription \
        --title "Subscribe a 7SX85 to 6MU85 sampled values" --device 7SX85 \
        --watch "C:\\exports\\PR01.teax"

Hotkeys (global):
    Ctrl+Alt+S   capture: screenshot, then a small window asks for stage/action/note
    Ctrl+Alt+Z   undo the last step
    Ctrl+Alt+Q   finish and write the guide

The screenshot is taken before the note window opens, so the window is
never in the picture.
"""

from __future__ import annotations

import argparse
import queue
import tkinter as tk
from pathlib import Path

from siprotec_toolkit.capture.recorder import Recorder
from siprotec_toolkit.generators import guide


def _ask(root: tk.Tk, last_stage: str) -> tuple[str, str, str, str] | None:
    """Modal form: stage, action, UI path, why. None if cancelled."""
    win = tk.Toplevel(root)
    win.title("Step note")
    win.attributes("-topmost", True)
    fields = {}
    for row, (key, label, default) in enumerate([
        ("stage", "Stage", last_stage), ("action", "What you did", ""),
        ("ui", "Where (menu > editor > field)", ""), ("why", "Why (optional)", ""),
    ]):
        tk.Label(win, text=label, anchor="w").grid(row=row, column=0, sticky="w", padx=6, pady=3)
        e = tk.Entry(win, width=70)
        e.insert(0, default)
        e.grid(row=row, column=1, padx=6, pady=3)
        fields[key] = e
    result: list = []

    def ok(_=None):
        result.append(tuple(fields[k].get().strip() for k in ("stage", "action", "ui", "why")))
        win.destroy()

    tk.Button(win, text="Save step (Enter)", command=ok).grid(row=4, column=1, sticky="e", padx=6, pady=6)
    win.bind("<Return>", ok)
    win.bind("<Escape>", lambda _: win.destroy())
    fields["action"].focus_force()
    win.grab_set()
    root.wait_window(win)
    if not result or not result[0][1]:
        return None
    return result[0]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--id", required=True, help="session id, used as folder name")
    p.add_argument("--title", required=True)
    p.add_argument("--device", default="")
    p.add_argument("--tool", default="DIGSI 5")
    p.add_argument("--watch", help="TEA-X export path to diff between steps")
    p.add_argument("--root", default="sessions", help="folder for sessions (default: ./sessions)")
    a = p.parse_args()

    from pynput import keyboard

    rec = Recorder(a.root, a.id, a.title, device=a.device, tool=a.tool, watch_teax=a.watch)
    events: queue.Queue[str] = queue.Queue()
    hk = keyboard.GlobalHotKeys({
        "<ctrl>+<alt>+s": lambda: events.put("capture"),
        "<ctrl>+<alt>+z": lambda: events.put("undo"),
        "<ctrl>+<alt>+q": lambda: events.put("quit"),
    })
    hk.start()

    root = tk.Tk()
    root.title(f"Recording: {a.title}")
    root.attributes("-topmost", True)
    status = tk.StringVar(value=f"{len(rec.log['steps'])} steps. Ctrl+Alt+S capture, Ctrl+Alt+Z undo, Ctrl+Alt+Q finish")
    tk.Label(root, textvariable=status, padx=10, pady=6).pack()
    last_stage = [rec.log["steps"][-1]["stage"] if rec.log["steps"] else ""]

    def poll():
        try:
            ev = events.get_nowait()
        except queue.Empty:
            root.after(100, poll)
            return
        if ev == "capture":
            root.withdraw()
            root.update()
            tmp = rec.screens / "_pending.png"
            rec.screenshot(tmp)
            root.deiconify()
            answer = _ask(root, last_stage[0])
            if answer:
                stage, action, ui, why = answer
                step = rec.capture(stage or "General", action, ui_path=ui, why=why, image=tmp)
                last_stage[0] = stage
                extra = f", {len(step.get('verified_changes', []))} setting change(s)" if "verified_changes" in step else ""
                status.set(f"Step {step['n']} saved{extra}. Ctrl+Alt+S next, Ctrl+Alt+Q finish")
            else:
                tmp.unlink(missing_ok=True)
                status.set("Step cancelled.")
        elif ev == "undo":
            s = rec.undo()
            status.set(f"Removed step {s['n']}." if s else "Nothing to undo.")
        elif ev == "quit":
            out = guide.write(rec.dir)
            status.set(f"Guide written: {out}")
            hk.stop()
            root.after(1500, root.destroy)
            return
        root.after(100, poll)

    root.after(100, poll)
    root.mainloop()
    print(f"Session saved in {Path(rec.dir).resolve()}")


if __name__ == "__main__":
    main()
