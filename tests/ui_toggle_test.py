"""UI-level toggle test on a temporary addons fixture (does not touch the real install)."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import ImageGrab  # noqa: E402

from l4d2mm import steam  # noqa: E402
from l4d2mm.ui import App  # noqa: E402

REAL = Path(os.environ.get(
    "L4D2_ADDONS_DIR",
    r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons",
))

small = None
for p in REAL.glob("*.vpk"):
    if p.stat().st_size < 300000:
        small = p
        break
assert small is not None

tmp = tempfile.mkdtemp(prefix="l4d2mm_ui_")
root = Path(tmp) / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
addons.mkdir(parents=True)
shutil.copy2(small, addons / small.name)
img_src = REAL / (small.stem + ".jpg")
if img_src.is_file():
    shutil.copy2(img_src, addons / img_src.name)
else:
    (addons / (small.stem + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0fixture")
inst = steam.GameInstall(root=root, addons=addons)

app = App()
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


def grab(name):
    app.update_idletasks()
    full = ImageGrab.grab()
    scale = full.size[0] / max(1, app.winfo_screenwidth())
    x, y = app.winfo_rootx(), app.winfo_rooty()
    w, h = app.winfo_width(), app.winfo_height()
    full.crop((int(x * scale), int(y * scale), int((x + w) * scale), int((y + h) * scale))).save(
        Path(__file__).resolve().parent / name
    )


def step_setup():
    app._set_game(inst, save=False)
    app.after(900, step_scan)


def step_scan():
    rows = app.tree.get_children()
    check("ui rows == 1", len(rows) == 1, len(rows))
    check("fixture enabled", bool(app.entries) and app.entries[0].enabled, app.entries and app.entries[0].enabled)
    app.tree.selection_set(rows[0])
    app.update()
    app._toggle_command(False)
    app.after(900, step_disabled)


def step_disabled():
    check("disabled exists on disk", (addons / "disabled" / small.name).is_file())
    check("source gone", not (addons / small.name).exists())
    check("ui entry disabled", bool(app.entries) and not app.entries[0].enabled,
          app.entries and app.entries[0].enabled)
    check("cover moved", (addons / "disabled" / (small.stem + ".jpg")).is_file())
    grab("ui_smoke_disabled.png")
    app._undo()
    app.after(900, step_undo)


def step_undo():
    check("undo restored vpk", (addons / small.name).is_file())
    check("undo removed disabled copy", not (addons / "disabled" / small.name).exists())
    check("ui entry enabled again", bool(app.entries) and app.entries[0].enabled,
          app.entries and app.entries[0].enabled)
    check("undo restored cover", (addons / (small.stem + ".jpg")).is_file())
    print("FAILS:", fails)
    app.destroy()


app.after(500, step_setup)
app.mainloop()
print("UI TOGGLE TEST DONE")
sys.exit(1 if fails else 0)
