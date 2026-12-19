"""UI test: multi-pack overlay (left pack list with checkboxes + 叠加启用)."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import packs, steam  # noqa: E402
from l4d2mm.ui import App  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
small = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]
small_bytes = small.read_bytes()

tmp = tempfile.mkdtemp(prefix="l4d2mm_overlay_")
root = Path(tmp) / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
for name, d in (("a", addons), ("b", addons), ("c", addons / "disabled"),
                ("d", addons / "disabled")):
    (d / (name + ".vpk")).write_bytes(small_bytes)
    (d / (name + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0" + name.encode())
inst = steam.GameInstall(root=root, addons=addons)

app = App()
app.pack_store = packs.PackStore(Path(tmp) / "packs.json")
app._overlay_sel = []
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


def tick(name):
    app._toggle_overlay_pack(name)


def step_setup():
    app._set_game(inst, save=False)
    app.pack_store.upsert(packs.Pack(name="人物", description="人物皮肤", members=["c.vpk"]))
    app.pack_store.upsert(packs.Pack(name="枪", description="枪皮肤", members=["a.vpk", "b.vpk"]))
    app.pack_store.upsert(packs.Pack(name="地图", description="地图", members=["d.vpk"]))
    app._refresh_pack_views(select="人物")
    app._ask_overlay_dialog = lambda plan: True
    app.after(1200, step_list)


def step_list():
    rows = app.pack_list.get_children()
    check("pack list shows all packs", len(rows) == 3, rows)
    check("check column starts empty",
          all(app.pack_list.item(i, "values")[0] == "○" for i in rows),
          [app.pack_list.item(i, "values") for i in rows])
    check("member tree still per pack", len(app.pack_tree.get_children()) == 1,
          len(app.pack_tree.get_children()))

    tick("人物")
    tick("枪")
    check("tick order recorded", app._overlay_sel == ["人物", "枪"], app._overlay_sel)
    check("checkbox glyph updated",
          app.pack_list.item("人物", "values")[0] == "●"
          and app.pack_list.item("地图", "values")[0] == "○",
          [app.pack_list.item("人物", "values"), app.pack_list.item("地图", "values")])
    app._overlay_apply()
    app.after(1200, step_after_apply1)


def step_after_apply1():
    check("c enabled by 人物", state_of("c.vpk") is True, state_of("c.vpk"))
    check("a/b stay enabled", state_of("a.vpk") is True and state_of("b.vpk") is True,
          (state_of("a.vpk"), state_of("b.vpk")))
    check("active packs recorded", app.pack_store.active_packs == ["人物", "枪"],
          app.pack_store.active_packs)
    check("active mode overlay", app.pack_store.active_mode == "overlay",
          app.pack_store.active_mode)
    check("status lists both packs",
          "人物 + 枪" in app.pack_status_var.get() and "状态一致" in app.pack_status_var.get(),
          app.pack_status_var.get())
    check("status bar mentions overlay result",
          "已叠加 2 个整合包" in app.status_var.get(), app.status_var.get())

    # untick 人物, tick 地图 -> 人物's member c must be disabled again
    tick("人物")
    tick("地图")
    check("untick reorders", app._overlay_sel == ["枪", "地图"], app._overlay_sel)
    app._overlay_apply()
    app.after(1200, step_after_apply2)


def step_after_apply2():
    check("dropped pack member disabled",
          state_of("c.vpk") is False and (addons / "disabled" / "c.vpk").is_file(),
          state_of("c.vpk"))
    check("new pack member enabled", state_of("d.vpk") is True, state_of("d.vpk"))
    check("kept pack members still enabled",
          state_of("a.vpk") is True and state_of("b.vpk") is True,
          (state_of("a.vpk"), state_of("b.vpk")))
    check("active packs updated", app.pack_store.active_packs == ["枪", "地图"],
          app.pack_store.active_packs)
    check("status updated", "枪 + 地图" in app.pack_status_var.get(),
          app.pack_status_var.get())
    check("undo stack grew", len(app.undo_stack) >= 2, len(app.undo_stack))

    # manual disable of a pack member -> drift shows it
    e = next(x for x in app.entries if x.filename == "a.vpk")
    e.enabled = False
    app._update_pack_status()
    check("drift detects disabled member", "未启用 1" in app.pack_status_var.get(),
          app.pack_status_var.get())
    print("FAILS:", fails)
    app.destroy()


app.after(500, step_setup)
app.mainloop()
print("UI OVERLAY TEST DONE")
sys.exit(1 if fails else 0)
