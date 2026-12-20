# -*- coding: utf-8 -*-
"""随机操作 fuzz：在小型夹具上乱点各种 Bridge 操作，抓崩溃 / 状态不一致。

运行：py -3 tests/test_fuzz_ops.py
"""
import os
import random
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_fuzz_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402
from l4d2mm import webui as _webui  # noqa: E402
_webui._l4d2_running = lambda: False  # 测完别去重启本机可能正开着的 L4D2


REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SMALL = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[:5]

rng = random.Random(20261220)
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_fuzz_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)

# 初始夹具：root 2 个，disabled 1 个，workshop 2 个（其中一个和 root 同名不同内容）
shutil.copy2(SMALL[0], addons / "m0.vpk")
shutil.copy2(SMALL[1], addons / "m1.vpk")
shutil.copy2(SMALL[2], addons / "disabled" / "m2.vpk")
shutil.copy2(SMALL[3], addons / "workshop" / "m3.vpk")
shutil.copy2(SMALL[4], addons / "workshop" / "m0.vpk")   # 同名冲突（m0 内容不同）

inst = steam.GameInstall(root=root, addons=addons)
b = Bridge()
b._set_game(inst, save=False)
b.bootstrap()

NAMES = ["f0", "f1", "f2", "f3"]
POOL = ["m0.vpk", "m1.vpk", "m2.vpk", "m3.vpk"]
ops_ok = 0
errors = []


def state():
    return b.bootstrap()["state"]


def ids_of(st, pred=lambda e: True):
    return [e["id"] for e in st["entries"] if pred(e)]


for it in range(160):
    try:
        st = state()
        op = rng.choice(["save", "save", "localize", "toggle", "switch", "overlay",
                         "archive", "repair", "dup", "merge", "bulk", "reorder", "del",
                         "undo", "conflict"])
        if op == "save":
            nm = rng.choice(NAMES)
            mem = rng.sample(POOL, rng.randint(0, len(POOL)))
            old = nm if any(p["name"] == nm for p in st["packs"]) and rng.random() < 0.5 else None
            r = b.pack_save({"name": nm, "description": f"d{it}", "members": mem, "oldName": old})
            assert isinstance(r, dict) and "ok" in r
        elif op == "localize":
            cand = ids_of(st, lambda e: not e["localized"])
            if cand:
                mode = rng.choice(["copy_pack", "move_disabled", "copy_root"])
                pn = rng.choice([p["name"] for p in st["packs"]]) if st["packs"] else ""
                if mode == "copy_pack" and not st["packs"]:
                    pn = ""
                b.localize([rng.choice(cand)], mode, pn)
        elif op == "toggle":
            cand = ids_of(st, lambda e: e["localized"])
            if cand:
                b.toggle([rng.choice(cand)], rng.choice(["enable", "disable", "toggle"]))
        elif op == "switch":
            if st["packs"]:
                p = rng.choice(st["packs"])
                mode = rng.choice(["exclusive", "overlay"])
                r = b.pack_switch(p["name"], mode)
                if r.get("needsConflict"):
                    b.pack_switch(p["name"], mode, {c["key"]: rng.choice(["local", "workshop"]) for c in r["conflicts"]})
        elif op == "overlay":
            names = [p["name"] for p in rng.sample(st["packs"], min(2, len(st["packs"])))]
            if names:
                r = b.overlay_apply(names)
                if r.get("needsConflict"):
                    b.overlay_apply(names, {c["key"]: rng.choice(["local", "workshop"]) for c in r["conflicts"]})
        elif op == "archive":
            if st["packs"]:
                p = rng.choice(st["packs"])
                b.pack_archive_info(p["name"])
                b.pack_archive(p["name"], rng.choice([True, False]))
        elif op == "repair":
            if st["packs"]:
                p = rng.choice(st["packs"])
                b.pack_problems(p["name"])
                b.pack_repair(p["name"])
        elif op == "dup":
            if st["packs"]:
                b.pack_duplicate(rng.choice(st["packs"])["name"])
        elif op == "merge":
            if len(st["packs"]) >= 2:
                names = [p["name"] for p in rng.sample(st["packs"], 2)]
                b.packs_merge(names, f"M{it}", "")
        elif op == "bulk":
            if st["packs"]:
                names = [p["name"] for p in rng.sample(st["packs"], min(2, len(st["packs"])))]
                payload = rng.choice([
                    {"add": [rng.choice(POOL)]},
                    {"remove": [rng.choice(POOL)]},
                    {"description": f"bd{it}"},
                    {"prefix": "X-", "suffix": ""},
                ])
                b.packs_bulk_edit(names, payload)
        elif op == "reorder":
            names = [p["name"] for p in st["packs"]]
            rng.shuffle(names)
            if names:
                b.packs_reorder(names)
        elif op == "del":
            if st["packs"]:
                b.pack_delete(rng.choice(st["packs"])["name"])
        elif op == "undo":
            b.undo()
        elif op == "conflict":
            if st["conflicts"]:
                c = rng.choice(st["conflicts"])
                b.conflict_apply(c["key"], rng.choice(["local", "workshop"]))
        ops_ok += 1
    except Exception as exc:  # noqa: BLE001
        errors.append((it, traceback.format_exc()[-800:]))

print(f"ops completed: {ops_ok}/160")
for i, e in enumerate(errors[:5]):
    print("---- error at", e[0])
    print(e[1])
check("fuzz 无异常", not errors, len(errors))

# 一致性检查：所有包成员的 vpk 都能在 root/disabled/workshop/包文件夹 找到（或明确标 missing）
st = state()
for p in st["packs"]:
    mem = {m.lower() for m in p["members"]}
    mem_h = (st["packHealth"].get(p["name"]) or {}).get("counts") or {}
    total = sum(mem_h.get(k, 0) for k in ("enabled", "disabled", "unlocalized", "folder", "missing"))
    if total != len(mem):
        fails.append(f"packHealth {p['name']} total {total} != {len(mem)}")
check("packHealth 计数和 = 成员数", all(
    sum(((st["packHealth"].get(p["name"]) or {}).get("counts") or {}).values()) == len(p["members"])
    for p in st["packs"]))

print("FAILS:", fails)
sys.exit(1 if fails else 0)
