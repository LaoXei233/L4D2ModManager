"""Pure-logic tests for multi-pack overlay (mixing several packs at once)."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from l4d2mm import packs  # noqa: E402
from l4d2mm.core import ModEntry  # noqa: E402

results = {}


def check(name, ok, detail=""):
    results[name] = bool(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def E(name, enabled, location="enabled", size=1):
    return ModEntry(path=Path("X:/fake") / location / name, enabled=enabled, size=size,
                    filename=name, stem=Path(name).stem, location=location)


owner = packs.Pack(name="人物", members=["c.vpk"])
gun = packs.Pack(name="枪", members=["d.vpk", "c.vpk"])
map_pack = packs.Pack(name="地图", members=["a.vpk"])
entries = [E("a.vpk", True), E("b.vpk", True), E("c.vpk", False), E("d.vpk", False)]

# ---- union of two packs: both members enabled, same member first-checked wins
p1 = packs.plan_overlay([owner, gun], entries)
check("packs order kept", p1.packs == ["人物", "枪"], p1.packs)
check("two packs enable their members",
      sorted((e.filename, on) for e, on in p1.plans) == [("c.vpk", True), ("d.vpk", True)],
      [(e.filename, on) for e, on in p1.plans])
check("duplicate member reported once", p1.duplicates == ["c.vpk"], p1.duplicates)
check("overlay counts", p1.enable_count == 2 and p1.disable_count == 0,
      (p1.enable_count, p1.disable_count))
check("no missing/unlocalized", p1.missing == [] and p1.unlocalized == [], (p1.missing, p1.unlocalized))

p2 = packs.plan_overlay([gun, owner], entries)
check("duplicate order independent of pack order",
      p2.duplicates == ["c.vpk"] and p2.enable_count == 2,
      (p2.duplicates, p2.enable_count))

# ---- mods outside the checked packs are untouched
check("outside mod never disabled",
      all(e.filename not in ("a.vpk", "b.vpk") for e, _on in p1.plans),
      [(e.filename, on) for e, on in p1.plans])

# ---- dropping a previously checked pack disables its members
after_p1 = [E("a.vpk", True), E("b.vpk", True), E("c.vpk", True), E("d.vpk", True)]
gun_only = packs.Pack(name="枪2", members=["d.vpk"])
p3 = packs.plan_overlay([gun_only], after_p1, previous=[owner, gun_only])
check("dropped pack member disabled",
      [(e.filename, on) for e, on in p3.plans] == [("c.vpk", False)],
      [(e.filename, on) for e, on in p3.plans])
check("dropped pack count", p3.disable_count == 1 and p3.enable_count == 0,
      (p3.enable_count, p3.disable_count))

p4 = packs.plan_overlay([map_pack], after_p1, previous=[owner])
check("dropped member disabled, other pack member kept",
      [(e.filename, on) for e, on in p4.plans] == [("c.vpk", False)],
      [(e.filename, on) for e, on in p4.plans])
check("shared member stays enabled when still covered",
      all(e.filename != "d.vpk" for e, _on in p3.plans))

# ---- member shared by remaining pack is not disabled
p5 = packs.plan_overlay([gun], after_p1, previous=[owner, gun])
check("no disable for covered shared member",
      all(e.filename != "d.vpk" for e, _on in p5.plans))

# ---- disabling a dropped member with disabled duplicate: same size -> planned; diff size -> conflict
dup_entries = [E("a.vpk", True), E("c.vpk", True), E("c.vpk", False, "disabled"),
               E("b.vpk", True), E("d.vpk", False)]
p6 = packs.plan_overlay([], dup_entries, previous=[owner])
check("same-size dup planned for disable", p6.conflicts == [] and
      any(e.filename == "c.vpk" and not on for e, on in p6.plans),
      (p6.conflicts, [(e.filename, on) for e, on in p6.plans]))
check("empty selection disables previous", p6.disable_count == 1, p6.disable_count)
dup_big = [E("a.vpk", True), E("c.vpk", True), E("c.vpk", False, "disabled", size=99),
           E("b.vpk", True)]
p6b = packs.plan_overlay([], dup_big, previous=[owner])
check("diff-size dup conflict reported", p6b.conflicts == ["c.vpk"], p6b.conflicts)
check("diff-size dup not planned", all(e.filename != "c.vpk" for e, _on in p6b.plans),
      [(e.filename, on) for e, on in p6b.plans])

# ---- unlocalized and missing members
w = E("w.vpk", False, "workshop")
entries2 = entries + [w]
p7 = packs.plan_overlay([packs.Pack(name="W", members=["w.vpk", "nope.vpk"])],
                        entries2)
check("unlocalized skipped", p7.unlocalized == ["w.vpk"], p7.unlocalized)
check("missing reported", p7.missing == ["nope.vpk"], p7.missing)

# ---- pack-folder copies: first checked pack wins for the same filename
with tempfile.TemporaryDirectory() as td:
    addons = Path(td)
    fa = addons / "packs" / "A"
    fb = addons / "packs" / "B"
    fa.mkdir(parents=True)
    fb.mkdir(parents=True)
    (fa / "x.vpk").write_bytes(b"A")
    (fb / "x.vpk").write_bytes(b"B")
    (fb / "y.vpk").write_bytes(b"Y")
    pA = packs.Pack(name="A", members=["x.vpk"])
    pB = packs.Pack(name="B", members=["x.vpk", "y.vpk"])
    p8 = packs.plan_overlay([pA, pB], [], addons_dir=addons)
    check("folder copy first pack wins",
          [p.parent.name for p in p8.folder_copies] == ["A", "B"]
          and [p.name for p in p8.folder_copies] == ["x.vpk", "y.vpk"],
          [(p.parent.name, p.name) for p in p8.folder_copies])
    check("folder duplicate reported", p8.duplicates == ["x.vpk"], p8.duplicates)
    check("folder copy enable count", p8.enable_count == 2, p8.enable_count)
    # swapped order -> B wins
    p9 = packs.plan_overlay([pB, pA], [], addons_dir=addons)
    check("swapped order B wins",
          [p.parent.name for p in p9.folder_copies] == ["B", "B"],
          [(p.parent.name, p.name) for p in p9.folder_copies])

    # ---- multi-pack drift over the union
    local = [E("a.vpk", True), E("c.vpk", False), E("d.vpk", True), E("w.vpk", False, "workshop")]
    d = packs.drift_info_multi([owner, gun], "overlay", local)
    check("drift multi reports not enabled",
          d.not_enabled == ["c.vpk"] and d.ok is False, d)
    d2 = packs.drift_info_multi([map_pack], "overlay", local)
    check("drift overlay ignores extra", d2.ok and d2.extra_enabled == [], d2)

# ---- PackStore multi-active persistence
with tempfile.TemporaryDirectory() as td:
    path = Path(td) / "packs.json"
    st = packs.PackStore(path)
    st.upsert(packs.Pack(name="A", members=["a.vpk"]))
    st.upsert(packs.Pack(name="B", members=["b.vpk"]))
    st.set_active_many(["B", "A", "B", "nope"], "overlay")
    check("set_active_many order + dedupe",
          st.active_packs == ["B", "A"] and st.active_pack == "B"
          and st.active_mode == "overlay", (st.active_packs, st.active_pack, st.active_mode))
    st2 = packs.PackStore(path)
    check("multi-active persisted", st2.active_packs == ["B", "A"], st2.active_packs)
    # legacy active_pack only file still loads
    path.write_text('{"version":1,"active_pack":"A","active_mode":"exclusive","packs":'
                    '[{"name":"A","members":["a.vpk"]}]}', encoding="utf-8")
    st3 = packs.PackStore(path)
    check("legacy active_pack loads", st3.active_packs == ["A"] and st3.active_mode == "exclusive",
          (st3.active_packs, st3.active_mode))
    # rename follows all active entries
    st2.upsert(packs.Pack(name="B2", members=["b.vpk"]), renamed_from="B")
    check("rename updates active list", st2.active_packs == ["B2", "A"], st2.active_packs)
    st2.remove("B2")
    check("remove keeps other active", st2.active_packs == ["A"] and st2.active_pack == "A",
          (st2.active_packs, st2.active_pack))
    st2.remove("A")
    check("remove last clears mode",
          st2.active_packs == [] and st2.active_mode is None and st2.active_pack is None,
          (st2.active_packs, st2.active_mode))
    # exclusive keeps one entry only
    st2.upsert(packs.Pack(name="A", members=["a.vpk"]))
    st2.upsert(packs.Pack(name="B", members=["b.vpk"]))
    st2.set_active_many(["A", "B"], "exclusive")
    check("exclusive keeps single", st2.active_packs == ["A"] and st2.active_mode == "exclusive",
          (st2.active_packs, st2.active_mode))

failed = [k for k, v in results.items() if not v]
print("\n==== SUMMARY ====")
print("total:", len(results), "failed:", len(failed), failed)
sys.exit(1 if failed else 0)
