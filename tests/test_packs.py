"""Pure-logic tests for the pack (整合包) system."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from l4d2mm import packs
from l4d2mm.core import ModEntry  # noqa: E402

results = {}


def check(name, ok, detail=""):
    results[name] = bool(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def E(name, enabled, size=100):
    return ModEntry(path=Path("X:/fake") / name, enabled=enabled, size=size,
                    filename=name, stem=Path(name).stem)


# ---- PackStore CRUD / persistence
import tempfile  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    store_path = Path(td) / "packs.json"
    st = packs.PackStore(store_path)
    check("store initially empty", st.packs == [] and st.active_pack is None)

    p = packs.Pack(name="联机用", description="和朋友联机", members=["a.vpk", "B.vpk", "a.vpk"])
    check("upsert ok", st.upsert(p) is True)
    check("dedupe members", st.get("联机用").members == ["a.vpk", "B.vpk"], st.get("联机用").members)

    st2 = packs.PackStore(store_path)
    check("persisted", st2.get("联机用") is not None and st2.get("联机用").description == "和朋友联机")
    check("persisted members", st2.get("联机用").members == ["a.vpk", "B.vpk"])

    # rename
    old = st2.get("联机用")
    renamed = packs.Pack(name="联机", description=old.description, members=list(old.members))
    check("rename ok", st2.upsert(renamed, renamed_from="联机用") is True)
    check("old name gone", st2.get("联机用") is None)
    check("new name exists", st2.get("联机") is not None)

    # duplicate name rejected
    st2.upsert(packs.Pack(name="单机", members=[]))
    check("duplicate name rejected", st2.upsert(packs.Pack(name="单机", members=["x.vpk"])) is False)
    check("duplicate name kept original", st2.get("单机").members == [])
    check("unique_name", st2.unique_name("单机") == "单机 (2)", st2.unique_name("单机"))

    # active state persistence
    st2.set_active("联机", "exclusive")
    st3 = packs.PackStore(store_path)
    check("active persisted", st3.active_pack == "联机" and st3.active_mode == "exclusive")
    # rename active pack should follow
    old_pack = st3.get("联机")
    renamed2 = packs.Pack(name="联机2", description=old_pack.description,
                          members=list(old_pack.members))
    check("rename active ok", st3.upsert(renamed2, renamed_from="联机") is True)
    check("active follows rename", st3.active_pack == "联机2", st3.active_pack)
    # remove clears active
    st3.remove("联机2")
    check("remove clears active", st3.active_pack is None and st3.get("联机2") is None)

    # export / import
    src = packs.Pack(name="导出测试", description="desc", members=["a.vpk", "b.vpk"])
    out = Path(td) / "pack.l4d2pack.json"
    packs.export_pack(src, out)
    data = json.loads(out.read_text(encoding="utf-8"))
    check("export format", data.get("format") == packs.PACK_FORMAT and data.get("members") == ["a.vpk", "b.vpk"])
    back = packs.import_pack(out)
    check("import roundtrip", back.name == "导出测试" and back.description == "desc"
          and back.members == ["a.vpk", "b.vpk"], back)
    # import tolerates names without .vpk
    out2 = Path(td) / "noext.json"
    out2.write_text(json.dumps({"name": "无后缀", "members": ["c"]}), encoding="utf-8")
    back2 = packs.import_pack(out2)
    check("import adds .vpk", back2.members == ["c.vpk"], back2.members)
    # invalid import
    out3 = Path(td) / "bad.json"
    out3.write_text("{}", encoding="utf-8")
    try:
        packs.import_pack(out3)
        check("invalid import raises", False)
    except ValueError:
        check("invalid import raises", True)

# ---- switching plans
entries = [E("a.vpk", True), E("b.vpk", False), E("c.vpk", True)]
pack = packs.Pack(name="P", members=["b.vpk", "missing.vpk"])

excl = packs.plan_switch(pack, "exclusive", entries)
got = [(e.filename, on) for e, on in excl.plans]
check("exclusive plans", got == [("b.vpk", True), ("a.vpk", False), ("c.vpk", False)], got)
check("exclusive counts", excl.enable_count == 1 and excl.disable_count == 2)
check("exclusive missing", excl.missing == ["missing.vpk"])

over = packs.plan_switch(pack, "overlay", entries)
got2 = [(e.filename, on) for e, on in over.plans]
check("overlay plans", got2 == [("b.vpk", True)], got2)
check("overlay no disable", over.disable_count == 0)

# already-enabled member not in plan
pack2 = packs.Pack(name="Q", members=["a.vpk"])
ex2 = packs.plan_switch(pack2, "exclusive", entries)
check("exclusive only disables non-members", [(e.filename, on) for e, on in ex2.plans]
      == [("c.vpk", False)], [(e.filename, on) for e, on in ex2.plans])
check("enabled member not re-enable", all(e.filename != "a.vpk" for e, _o in ex2.plans))

# duplicate in enabled+disabled: same size -> planned (move_entries compares md5); diff size -> conflict
dup_entries = [E("a.vpk", True), E("b.vpk", False), E("b.vpk", False)]
dup = packs.plan_switch(packs.Pack(name="D", members=["a.vpk"]), "exclusive", dup_entries)
# b appears twice in disabled only -> enabled_names - desired = {} (b not enabled) => no conflict
check("dup disabled only no conflict", dup.conflicts == [], dup.conflicts)
dup2_entries = [E("a.vpk", False), E("b.vpk", True), E("b.vpk", False)]
dup2 = packs.plan_switch(packs.Pack(name="D", members=["a.vpk"]), "exclusive", dup2_entries)
check("dup same-size planned", dup2.conflicts == [], dup2.conflicts)
check("dup same-size disable planned",
      any(e.filename == "b.vpk" and not on for e, on in dup2.plans),
      [(e.filename, on) for e, on in dup2.plans])
dup3_entries = [E("a.vpk", False), E("b.vpk", True), E("b.vpk", False, size=999)]
dup3 = packs.plan_switch(packs.Pack(name="D", members=["a.vpk"]), "exclusive", dup3_entries)
check("dup diff-size conflict", dup3.conflicts == ["b.vpk"], dup3.conflicts)
check("dup conflict not planned",
      all(not (e.filename == "b.vpk" and not on) for e, on in dup3.plans),
      [(e.filename, on) for e, on in dup3.plans])

# ---- drift
d = packs.drift_info(pack, "exclusive", entries)
check("drift not ok", not d.ok)
check("drift lists", d.missing == ["missing.vpk"] and d.not_enabled == ["b.vpk"]
      and d.extra_enabled == ["a.vpk", "c.vpk"], (d.missing, d.not_enabled, d.extra_enabled))
d2 = packs.drift_info(packs.Pack(name="P", members=["b.vpk"]), "exclusive", [E("b.vpk", True)])
check("drift exact match ok", d2.ok, d2)
d3 = packs.drift_info(packs.Pack(name="P", members=["b.vpk"]), "overlay",
                      [E("a.vpk", True), E("b.vpk", True)])
check("overlay ignores extra enabled", d3.ok and d3.extra_enabled == [], d3)
d4 = packs.drift_info(packs.Pack(name="P", members=["b.vpk"]), "exclusive",
                      [E("a.vpk", True), E("b.vpk", True)])
check("exclusive flags extra enabled", (not d4.ok) and d4.extra_enabled == ["a.vpk"], d4)
check("drift summary", "未启用" in d.summary() or "缺失" in d.summary(), d.summary())

# ---- archive
with tempfile.TemporaryDirectory() as td:
    srcdir = Path(td) / "src"
    srcdir.mkdir()
    (srcdir / "a.vpk").write_bytes(b"vpkdata")
    (srcdir / "a.jpg").write_bytes(b"jpgdata")
    e = ModEntry(path=srcdir / "a.vpk", enabled=True, size=7, filename="a.vpk", stem="a",
                 cover_files=[srcdir / "a.jpg"])
    dest = Path(td) / "packs" / "P"
    res = packs.archive_pack(packs.Pack(name="P", description="d",
                                        members=["a.vpk", "missing.vpk"]), [e], dest,
                             allow_partial=True)
    check("archive copies vpk", (dest / "a.vpk").read_bytes() == b"vpkdata")
    check("archive copies cover", (dest / "a.jpg").read_bytes() == b"jpgdata")
    check("archive manifest", (dest / "pack_manifest.json").is_file())
    man = json.loads((dest / "pack_manifest.json").read_text(encoding="utf-8"))
    check("archive manifest content", man.get("name") == "P" and man.get("members") == ["a.vpk", "missing.vpk"], man)
    check("archive counts", res["copied"] == 2 and res["missing"] == ["missing.vpk"], res)
    # overwrite False
    (dest / "a.vpk").write_bytes(b"old")
    res2 = packs.archive_pack(packs.Pack(name="P", members=["a.vpk"]), [e], dest, overwrite=False)
    check("archive no overwrite", (dest / "a.vpk").read_bytes() == b"old" and "a.vpk" in res2["skipped"], res2)

    # atomic: a missing member aborts the whole archive (no half-written pack)
    dest_abort = Path(td) / "packs" / "Abort"
    r_abort = packs.archive_pack(
        packs.Pack(name="Abort", members=["a.vpk", "missing.vpk"]), [e], dest_abort)
    check("archive aborts on missing member",
          r_abort.get("aborted") is True and r_abort["missing"] == ["missing.vpk"]
          and r_abort["copied"] == 0 and not dest_abort.exists(), r_abort)

    # overwrite=True drops members removed from the pack since last archive
    (srcdir / "b.vpk").write_bytes(b"vpkb")
    (srcdir / "b.jpg").write_bytes(b"jpgb")
    eb = ModEntry(path=srcdir / "b.vpk", enabled=True, size=4, filename="b.vpk", stem="b",
                  cover_files=[srcdir / "b.jpg"])
    dest2 = Path(td) / "packs" / "Stale"
    packs.archive_pack(packs.Pack(name="Stale", members=["a.vpk", "b.vpk"]), [e, eb], dest2)
    r3 = packs.archive_pack(packs.Pack(name="Stale", members=["a.vpk"]), [e], dest2)
    check("re-archive removes stale vpk", not (dest2 / "b.vpk").exists() and r3["aborted"] is False, r3)
    check("re-archive removes stale cover", not (dest2 / "b.jpg").exists())
    check("re-archive keeps current member", (dest2 / "a.vpk").is_file())

failed = [k for k, v in results.items() if not v]
print("\n==== SUMMARY ====")
print("total:", len(results), "failed:", len(failed), failed)
sys.exit(1 if failed else 0)
