"""Pure-logic tests for localization (addons/workshop) and pack-folder fallback."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from l4d2mm import core, packs  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
small = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]
small_bytes = small.read_bytes()

results = {}


def check(name, ok, detail=""):
    results[name] = bool(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


with tempfile.TemporaryDirectory() as td:
    addons = Path(td) / "left4dead2" / "addons"
    (addons / "disabled").mkdir(parents=True)
    (addons / "workshop").mkdir(parents=True)
    (addons / "local_a.vpk").write_bytes(small_bytes)
    (addons / "local_a.jpg").write_bytes(b"\xff\xd8\xff\xe0a")
    (addons / "disabled" / "local_d.vpk").write_bytes(small_bytes)
    (addons / "disabled" / "local_d.jpg").write_bytes(b"\xff\xd8\xff\xe0d")
    (addons / "workshop" / "workshop_w.vpk").write_bytes(small_bytes)
    (addons / "workshop" / "workshop_w.jpg").write_bytes(b"\xff\xd8\xff\xe0w")

    res = core.scan_addons(addons)
    by = {e.filename: e for e in res.entries}
    check("scan finds all 3", len(res.entries) == 3, [e.filename for e in res.entries])
    check("root is localized+enabled",
          by["local_a.vpk"].location == "enabled" and by["local_a.vpk"].localized
          and by["local_a.vpk"].enabled)
    check("disabled is localized+disabled",
          by["local_d.vpk"].location == "disabled" and by["local_d.vpk"].localized
          and not by["local_d.vpk"].enabled)
    check("workshop is unlocalized",
          by["workshop_w.vpk"].location == "workshop"
          and not by["workshop_w.vpk"].localized
          and not by["workshop_w.vpk"].enabled)
    check("workshop cover mapped", len(by["workshop_w.vpk"].cover_files) == 1,
          by["workshop_w.vpk"].cover_files)
    check("workshop not unmanaged",
          all(name != "workshop" for name, _n in res.unmanaged_dirs), res.unmanaged_dirs)

    # move a workshop entry to disabled
    w = by["workshop_w.vpk"]
    r, um, uc = core.localize_entries([w], addons, addons / "disabled", copy=False)
    check("localize move_disabled ok", r[0].ok and not uc and len(um) == 2, (r[0].message, um, uc))
    check("workshop source gone", not (addons / "workshop" / "workshop_w.vpk").exists())
    check("disabled has vpk+cover",
          (addons / "disabled" / "workshop_w.vpk").is_file()
          and (addons / "disabled" / "workshop_w.jpg").is_file())
    res2 = core.scan_addons(addons)
    by2 = {e.filename: e for e in res2.entries}
    check("after move workshop empty", len(res2.entries) == 3
          and by2["workshop_w.vpk"].location == "disabled"
          and by2["workshop_w.vpk"].localized, len(res2.entries))
    check("undo_moves restores workshop",
          core.undo_moves(um) == [] and (addons / "workshop" / "workshop_w.vpk").is_file())

    # move_entries refuses workshop entries
    res3 = core.scan_addons(addons)
    w3 = {e.filename: e for e in res3.entries}["workshop_w.vpk"]
    mr, mu = core.move_entries([(w3, True)], addons)
    check("move_entries refuses workshop", (not mr[0].ok) and "未本地化" in mr[0].message,
          mr[0].message)

    # copy to addons root: workshop original kept
    r, um, uc = core.localize_entries([w3], addons, addons, copy=True)
    check("localize copy_root ok", r[0].ok and not um and len(uc) == 2, (r[0].message, uc))
    check("copy_root both exist",
          (addons / "workshop" / "workshop_w.vpk").is_file()
          and (addons / "workshop_w.vpk").is_file()
          and (addons / "workshop_w.jpg").is_file())
    res4 = core.scan_addons(addons)
    w_entries = [e for e in res4.entries if e.filename == "workshop_w.vpk"]
    check("duplicate after copy", len(w_entries) == 2
          and {e.location for e in w_entries} == {"enabled", "workshop"},
          [(e.location, e.enabled) for e in w_entries])
    for p in uc:
        p.unlink()
    check("copy cleanup", not (addons / "workshop_w.vpk").exists())

    # copy into pack folder
    dest = addons / "packs" / "P"
    r, um, uc = core.localize_entries([w3], addons, dest, copy=True)
    check("localize copy_pack ok", r[0].ok and (dest / "workshop_w.vpk").is_file()
          and (dest / "workshop_w.jpg").is_file(), (r[0].message, uc))
    check("copy_pack keeps workshop", (addons / "workshop" / "workshop_w.vpk").is_file())
    res5 = core.scan_addons(addons)
    check("packs dir not scanned as vpk entries",
          sum(1 for e in res5.entries if e.filename == "workshop_w.vpk") == 1)
    ff = packs.folder_files(dest)
    check("folder_files sees pack vpk", "workshop_w.vpk" in ff, list(ff))

    # conflict when destination already has the file
    dest_conflict = addons / "disabled"
    conflict_file = dest_conflict / "workshop_w.vpk"
    conflict_file.write_bytes(b"conflict")
    r, um, uc = core.localize_entries([{e.filename: e for e in res5.entries}["workshop_w.vpk"]],
                                      addons, dest_conflict, copy=True)
    check("conflict refused", (not r[0].ok) and "已存在" in r[0].message, r[0].message)
    check("conflict leaves destination untouched",
          conflict_file.read_bytes() == b"conflict" and not uc, (uc,))
    conflict_file.unlink()

    # localize_target mapping
    check("target move_root", packs.localize_target(addons, "move_root") == (addons, False))
    check("target move_disabled",
          packs.localize_target(addons, "move_disabled") == (addons / "disabled", False))
    check("target copy_root", packs.localize_target(addons, "copy_root") == (addons, True))
    check("target copy_pack",
          packs.localize_target(addons, "copy_pack", "P") == (dest, True))

    # plan_switch ignores workshop entries; folder fallback works
    res6 = core.scan_addons(addons)
    pack = packs.Pack(name="P", members=["workshop_w.vpk"])
    plan_folder = packs.plan_switch(pack, "exclusive", res6.entries, folder_dir=dest)
    check("folder plan copies member", len(plan_folder.folder_copies) == 1
          and plan_folder.missing == [] and plan_folder.enable_count == 1,
          (plan_folder.folder_copies, plan_folder.missing, plan_folder.enable_count))
    check("folder plan disables local_a", plan_folder.disable_count == 1,
          [(e.filename, on) for e, on in plan_folder.plans])
    plan_no_folder = packs.plan_switch(pack, "exclusive", res6.entries)
    check("no folder -> workshop member skipped",
          plan_no_folder.missing == []
          and plan_no_folder.unlocalized == ["workshop_w.vpk"]
          and plan_no_folder.enable_count == 0,
          (plan_no_folder.missing, plan_no_folder.unlocalized,
           plan_no_folder.enable_count))
    import inspect
    check("no source switch param",
          "source" not in inspect.signature(packs.plan_switch).parameters
          and not hasattr(packs, "SOURCE_ALL"))
    dinfo = packs.drift_info(pack, "exclusive", res6.entries, folder_dir=dest)
    check("drift folder member = not_enabled",
          dinfo.missing == [] and dinfo.not_enabled == ["workshop_w.vpk"] and not dinfo.ok,
          dinfo)
    dinfo_no = packs.drift_info(pack, "exclusive", res6.entries)
    check("drift unlocalized member",
          dinfo_no.unlocalized == ["workshop_w.vpk"] and dinfo_no.missing == []
          and not dinfo_no.ok, dinfo_no)

    # workshop-only entry: skipped, missing when not found anywhere
    pack_w = packs.Pack(name="W", members=["workshop_w.vpk"])
    plan_w = packs.plan_switch(pack_w, "overlay", res6.entries)
    check("workshop member skipped at switch",
          plan_w.missing == [] and plan_w.unlocalized == ["workshop_w.vpk"]
          and plan_w.enable_count == 0,
          (plan_w.missing, plan_w.unlocalized, plan_w.enable_count))
    plan_w_missing = packs.plan_switch(
        packs.Pack(name="W2", members=["no_such.vpk"]), "overlay", res6.entries)
    check("truly missing member", plan_w_missing.missing == ["no_such.vpk"]
          and plan_w_missing.enable_count == 0, plan_w_missing.missing)

failed = [k for k, v in results.items() if not v]
print("\n==== SUMMARY ====")
print("total:", len(results), "failed:", len(failed), failed)
sys.exit(1 if failed else 0)
