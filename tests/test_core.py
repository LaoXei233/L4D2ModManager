"""Core smoke tests (run with py -3 tests/test_core.py)."""
import os
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, steam, vpk  # noqa: E402

REAL_ADDONS = Path(os.environ.get(
    "L4D2_ADDONS_DIR",
    r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons",
))

results = {}


def check(name, ok, detail=""):
    results[name] = (bool(ok), detail)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# 1. VPK parse
sample = REAL_ADDONS / "2396847377.vpk"
if not sample.is_file():
    # 切换过整合包后样本 VPK 可能在 disabled / packs 里
    for cand in REAL_ADDONS.rglob("2396847377.vpk"):
        sample = cand
        break
s = vpk.read_vpk_summary(sample)
check("vpk entries", s.entries_count > 1000, s.entries_count)
check("vpk title", "广州增城" in s.addoninfo.get("addontitle", ""),
      s.addoninfo.get("addontitle"))
check("vpk cover flag", s.has_cover)

with tempfile.TemporaryDirectory() as td:
    out = vpk.extract_embedded_cover(sample, Path(td) / "cover.jpg")
    check("vpk extract cover", out is not None and out.stat().st_size == 399809,
          out.stat().st_size if out else None)

# 2. Scan real addons (read only)
t0 = time.time()
result = core.scan_addons(REAL_ADDONS)
print("scan took %.2fs, entries=%d" % (time.time() - t0, len(result.entries)))
enabled = [e for e in result.entries if e.enabled]
disabled = [e for e in result.entries if not e.enabled]
# 启停状态、本地化数量与 workshop 订阅数都会随用户操作变化：只断言不少于 171 个 + 划分自洽
localized = [e for e in result.entries if e.localized]
check("scan localized count", len(localized) >= 171, len(localized))
check("scan total count", len(result.entries) >= 171, len(result.entries))
check("scan states split",
      len(enabled) + len(disabled) == len(result.entries) and len(enabled) > 0,
      f"enabled={len(enabled)} disabled={len(disabled)}")
workshop = [e for e in result.entries if e.workshop_id]
check("scan workshop ids", len(workshop) >= 100, len(workshop))  # 启用/禁用都算：启用集随切包变化（切成小包时启用只剩几个）
without_title = [e for e in enabled if not e.addon_title]
print("no addonTitle:", len(without_title))
print("no addoninfo parse:", sum(1 for e in enabled if not e.addon))
covered = sum(1 for e in enabled if e.cover_files)
print("covers matched:", covered)
print("unmanaged:", result.unmanaged_dirs)
print("sample:", [(e.display_name, e.workshop_id, e.display_tags) for e in enabled[:3]])

# 3. Subscriptions
subs = steam.load_subscriptions()
for acc in subs:
    print("account:", acc.label, acc.steamid64, len(acc.items), list(acc.items)[:4])
check("subscriptions loaded", len(subs) >= 1, len(subs))

# 4. Workshop API round-trip
data, errors = steam.fetch_workshop_details(["2396847377", "3421028554"])
check("api no errors", not errors, errors)
d1 = data.get("2396847377") or {}
check("api title", "广州增城" in str(d1.get("title", "")), d1.get("title"))
print("api sample:", json.dumps(d1, ensure_ascii=False)[:300])

# 5. Toggle round trip in a temp fixture
with tempfile.TemporaryDirectory() as td:
    addons = Path(td) / "left4dead2" / "addons"
    addons.mkdir(parents=True)
    small = REAL_ADDONS / "1680865987.vpk"
    if not small.exists():
        small = next(p for p in REAL_ADDONS.glob("*.vpk") if p.stat().st_size < 200000)
    shutil.copy2(small, addons / small.name)
    (addons / (small.stem + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0testjpg")
    r = core.scan_addons(addons)
    check("fixture scan", len(r.entries) == 1, len(r.entries))
    e = r.entries[0]
    check("fixture cover map", len(e.cover_files) == 1, e.cover_files)
    res, undo = core.move_entries([(e, False)], addons)
    check("disable move", res[0].ok and (addons / "disabled" / small.name).exists(),
          res[0].message)
    r2 = core.scan_addons(addons)
    check("fixture disabled scan",
          len(r2.entries) == 1 and not r2.entries[0].enabled,
          [(x.filename, x.enabled) for x in r2.entries])
    check("cover moved", (addons / "disabled" / (small.stem + ".jpg")).exists())
    e2 = r2.entries[0]
    res2, undo2 = core.move_entries([(e2, True)], addons)
    check("enable move", res2[0].ok and (addons / small.name).exists(), res2[0].message)
    check("cover moved back", (addons / (small.stem + ".jpg")).exists())
    # undo test
    res3, undo3 = core.move_entries([(core.scan_addons(addons).entries[0], False)], addons)
    errs = core.undo_moves(undo3)
    check("undo", not errs and (addons / small.name).exists(), errs)

failed = [k for k, (ok, _) in results.items() if not ok]
print("\n==== SUMMARY ====")
print("total:", len(results), "failed:", len(failed), failed)
sys.exit(1 if failed else 0)
