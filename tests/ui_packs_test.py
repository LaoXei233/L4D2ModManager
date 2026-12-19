"""UI-level test for pack switching / undo / drift on a temporary addons fixture."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import packs, steam  # noqa: E402
from l4d2mm.ui import App, PackEditor  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))

cands = sorted(
    (p for p in REAL.glob("*.vpk") if p.stat().st_size < 800_000),
    key=lambda p: p.stat().st_size,
)
if len(cands) < 3:
    cands = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
vpks = cands[:3]
A, B, C = vpks[0].name, vpks[1].name, vpks[2].name
print("fixture vpks:", A, B, C)

tmp = tempfile.mkdtemp(prefix="l4d2mm_packs_")
root = Path(tmp) / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
for src, dst_dir in ((vpks[0], addons), (vpks[1], addons), (vpks[2], addons / "disabled")):
    shutil.copy2(src, dst_dir / src.name)
    (dst_dir / (src.stem + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0fixture")
inst = steam.GameInstall(root=root, addons=addons)

app = App()
app.pack_store = packs.PackStore(Path(tmp) / "packs.json")
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


def state_of(filename):
    for e in app.entries:
        if e.filename == filename:
            return e.enabled
    return None


def step_setup():
    app._set_game(inst, save=False)
    app.pack_store.upsert(packs.Pack(name="测试包", description="fixture", members=[B, C]))
    app._refresh_pack_views(select="测试包")
    app._ask_switch_dialog = lambda pack: "exclusive"
    app.after(1200, step_initial)


def step_initial():
    check("fixture A enabled", state_of(A) is True, state_of(A))
    check("fixture B enabled", state_of(B) is True, state_of(B))
    check("fixture C disabled", state_of(C) is False, state_of(C))
    check("pack tree rows", len(app.pack_tree.get_children()) == 2,
          len(app.pack_tree.get_children()))
    check("pack title", "测试包" in app.pack_title_var.get(), app.pack_title_var.get())
    app._switch_to_pack("测试包")
    app.after(1200, step_after_switch)


def step_after_switch():
    check("A disabled after switch", state_of(A) is False, state_of(A))
    check("B still enabled", state_of(B) is True, state_of(B))
    check("C enabled after switch", state_of(C) is True, state_of(C))
    check("A vpk on disk in disabled", (addons / "disabled" / A).is_file())
    check("C vpk on disk in root", (addons / C).is_file())
    check("A cover moved", (addons / "disabled" / (vpks[0].stem + ".jpg")).is_file())
    check("C cover moved", (addons / (vpks[2].stem + ".jpg")).is_file())
    check("active pack recorded", app.pack_store.active_pack == "测试包", app.pack_store.active_pack)
    check("active mode recorded", app.pack_store.active_mode == "exclusive", app.pack_store.active_mode)
    check("status consistent", "状态一致" in app.pack_status_var.get(), app.pack_status_var.get())
    app._undo()
    app.after(1200, step_undo)


def step_undo():
    check("undo restores A", state_of(A) is True, state_of(A))
    check("undo keeps B", state_of(B) is True, state_of(B))
    check("undo restores C", state_of(C) is False, state_of(C))
    check("undo restores A cover", (addons / (vpks[0].stem + ".jpg")).is_file())
    check("undo restores C cover", (addons / "disabled" / (vpks[2].stem + ".jpg")).is_file())
    check("status drifted after undo", "已偏离" in app.pack_status_var.get(), app.pack_status_var.get())

    # PackEditor smoke: prefill, save
    ed = PackEditor(app, None, prefill=[B, C], default_name="编辑测试")
    ed.update()
    check("editor prefilled", ed.checked == {B.lower(), C.lower()}, ed.checked)
    ed.name_var.set("编辑测试")
    ed._save()
    check("editor result", ed.result is not None
          and set(ed.result.members) == {B, C}
          and ed.result.name == "编辑测试", ed.result)
    if ed.result is not None:
        app.pack_store.upsert(ed.result)
        app._refresh_pack_views(select="编辑测试")
        check("combo updated", "编辑测试" in list(app.quick_pack_combo["values"]),
              app.quick_pack_combo["values"])

    app.pack_store.upsert(packs.Pack(name="叠加包", members=[C]))
    app._refresh_pack_views(select="叠加包")
    app._ask_switch_dialog = lambda pack: "overlay"
    app._switch_to_pack("叠加包")
    app.after(1200, step_overlay)


def step_overlay():
    check("overlay keeps A", state_of(A) is True, state_of(A))
    check("overlay keeps B", state_of(B) is True, state_of(B))
    check("overlay enables C", state_of(C) is True, state_of(C))
    check("overlay active", app.pack_store.active_pack == "叠加包"
          and app.pack_store.active_mode == "overlay",
          (app.pack_store.active_pack, app.pack_store.active_mode))
    check("overlay status consistent", "状态一致" in app.pack_status_var.get(),
          app.pack_status_var.get())
    print("FAILS:", fails)
    app.destroy()


app.after(500, step_setup)
app.mainloop()
print("UI PACKS TEST DONE")
sys.exit(1 if fails else 0)
