"""UI-level test: localization, localize-on-pack-save, pack-folder switch + undo."""
import os
import hashlib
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
small = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]
small_bytes = small.read_bytes()

tmp = tempfile.mkdtemp(prefix="l4d2mm_loc_")
root = Path(tmp) / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
for name, dirpath in (("local_a", addons), ("local_d", addons / "disabled"),
                      ("workshop_w", addons / "workshop")):
    (dirpath / (name + ".vpk")).write_bytes(small_bytes)
    (dirpath / (name + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0" + name.encode())
inst = steam.GameInstall(root=root, addons=addons)

app = App()
app.pack_store = packs.PackStore(Path(tmp) / "packs.json")
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


def iid_of(e):
    return hashlib.sha1(str(e.path).encode("utf-8")).hexdigest()[:16]


def step_setup():
    app._set_game(inst, save=False)
    app._refresh_pack_views()
    app.after(1200, step_scan)


def step_scan():
    check("entries == 3", len(app.entries) == 3, [e.filename for e in app.entries])
    check("tree rows == 3", len(app.tree.get_children()) == 3)
    w = next(e for e in app.entries if e.filename == "workshop_w.vpk")
    check("workshop_w unlocalized", not w.localized, w.location)
    check("tree loc column says 否",
          app.tree.item(iid_of(w), "values")[4] == "否",
          app.tree.item(iid_of(w), "values"))
    app.loc_filter_var.set("未本地化")
    app._apply_filters()
    check("filter 未本地化 -> 1 row", len(app.tree.get_children()) == 1,
          len(app.tree.get_children()))
    app.loc_filter_var.set("本地化：全部")
    app._apply_filters()
    check("filter reset -> 3 rows", len(app.tree.get_children()) == 3)

    app.tree.selection_set(iid_of(w))
    app._toggle_command(False)
    check("toggle refuses unlocalized", "未本地化" in app.status_var.get(),
          app.status_var.get())
    check("no move on refused toggle",
          (addons / "workshop" / "workshop_w.vpk").is_file()
          and not (addons / "disabled" / "workshop_w.vpk").exists())

    app.pack_store.upsert(packs.Pack(name="本地化包", members=[]))
    app._refresh_pack_views(select="本地化包")
    app._ask_localize_dialog = lambda entries, pack_name=None: "copy_pack"
    app._localize_entries([w])
    app.after(1200, step_localized)


def step_localized():
    pack_dir = addons / "packs" / "本地化包"
    check("copied to pack folder", (pack_dir / "workshop_w.vpk").is_file())
    check("cover copied to pack folder", (pack_dir / "workshop_w.jpg").is_file())
    check("workshop original kept",
          (addons / "workshop" / "workshop_w.vpk").is_file()
          and (addons / "workshop" / "workshop_w.jpg").is_file())
    w = next((e for e in app.entries if e.filename == "workshop_w.vpk"), None)
    check("w still unlocalized (workshop original kept)",
          w is not None and not w.localized, w)

    # editor-save flow with an unlocalized member -> prompts localize
    (addons / "workshop" / "workshop_x.vpk").write_bytes(small_bytes)
    (addons / "workshop" / "workshop_x.jpg").write_bytes(b"\xff\xd8\xff\xe0x")
    app._rescan_sync()
    app._ask_localize_dialog = lambda entries, pack_name=None: "copy_pack"

    def click_save(tries=0):
        for ch in app.winfo_children():
            if isinstance(ch, PackEditor):
                ch._save()
                return
        if tries < 10:
            app.after(150, lambda: click_save(tries + 1))

    app.after(250, click_save)
    app._open_pack_editor(None, prefill=["workshop_x.vpk"], name="包本地化测试")
    app.after(1200, step_editor)


def step_editor():
    pack = app.pack_store.get("包本地化测试")
    check("pack saved", pack is not None and pack.members == ["workshop_x.vpk"], pack)
    check("editor save copied x to pack folder",
          (addons / "packs" / "包本地化测试" / "workshop_x.vpk").is_file()
          and (addons / "workshop" / "workshop_x.vpk").is_file())
    x = next((e for e in app.entries if e.filename == "workshop_x.vpk"), None)
    check("x still unlocalized (copy keeps workshop)", x is not None and not x.localized, x)

    # pack-folder fallback switch
    folder = addons / "packs" / "包文件夹测试"
    folder.mkdir(parents=True)
    (folder / "folder_only.vpk").write_bytes(small_bytes)
    (folder / "folder_only.jpg").write_bytes(b"\xff\xd8\xff\xe0f")
    app.pack_store.upsert(packs.Pack(name="包文件夹测试", members=["folder_only.vpk"]))
    app._refresh_pack_views(select="包文件夹测试")
    app._ask_switch_dialog = lambda pack: "exclusive"
    app._switch_to_pack("包文件夹测试")
    app.after(1200, step_folder)


def step_folder():
    check("folder copy enabled in root", (addons / "folder_only.vpk").is_file()
          and (addons / "folder_only.jpg").is_file())
    check("folder archive kept",
          (addons / "packs" / "包文件夹测试" / "folder_only.vpk").is_file())
    check("active pack", app.pack_store.active_pack == "包文件夹测试",
          app.pack_store.active_pack)
    check("status consistent", "状态一致" in app.pack_status_var.get(),
          app.pack_status_var.get())
    check("exclusive disabled local_a",
          (addons / "disabled" / "local_a.vpk").is_file()
          and not (addons / "local_a.vpk").exists())
    app._undo()
    app.after(1200, step_undo)


def step_undo():
    check("undo removes folder copy", not (addons / "folder_only.vpk").exists())
    check("undo keeps archive",
          (addons / "packs" / "包文件夹测试" / "folder_only.vpk").is_file())
    check("undo restores local_a", (addons / "local_a.vpk").is_file())
    # no source selector in the pack editor any more
    (addons / "workshop" / "workshop_y.vpk").write_bytes(small_bytes)
    app._rescan_sync()
    ed = PackEditor(app, None, ["workshop_y.vpk"], "临时包")
    check("editor has no source selector", not hasattr(ed, "source_var"))
    ed._cancel()
    # a pack member that is still unlocalized must be skipped, not copied
    app.pack_store.upsert(packs.Pack(name="包未本地化跳过", members=["workshop_y.vpk"]))
    app._refresh_pack_views(select="包未本地化跳过")
    app._ask_switch_dialog = lambda pack: "overlay"
    app._switch_to_pack("包未本地化跳过")
    app.after(1200, step_skip)


def step_skip():
    check("unlocalized member not copied",
          (addons / "workshop" / "workshop_y.vpk").is_file()
          and not (addons / "workshop_y.vpk").exists())
    check("status says skipped", "未本地化跳过 1" in app.status_var.get(),
          app.status_var.get())
    app._rescan_sync()
    check("pack drift shows unlocalized", "未本地化" in app.pack_status_var.get(),
          app.pack_status_var.get())
    print("FAILS:", fails)
    app.destroy()


app.after(600, step_setup)
app.mainloop()
print("UI LOCALIZE TEST DONE")
sys.exit(1 if fails else 0)
