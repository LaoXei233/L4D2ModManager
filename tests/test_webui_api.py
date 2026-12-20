# -*- coding: utf-8 -*-
"""Headless tests for the WebView UI bridge (l4d2mm/webui.py) — real file ops on a temp fixture."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_webapi_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, packs, steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402
from l4d2mm import webui as _webui  # noqa: E402
_webui._l4d2_running = lambda: False  # 测完别去重启本机可能正开着的 L4D2


REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SMALL = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[:6]

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_webapi_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
for i, src in enumerate(SMALL):
    d = addons if i < 3 else (addons / "disabled" if i < 5 else addons / "workshop")
    shutil.copy2(src, d / src.name)
    (d / (src.stem + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0" + b"c")
inst = steam.GameInstall(root=root, addons=addons)

b = Bridge()
b._set_game(inst, save=False)
st = b.bootstrap()["state"]
check("bootstrap entries", len(st["entries"]) == 6, len(st["entries"]))
check("bootstrap localized", sum(1 for e in st["entries"] if e["localized"]) == 5)
check("state has drift/settings", "drift" in st and "settings" in st)

by = {e["filename"]: e for e in st["entries"]}
ekey = {e["filename"]: e["id"] for e in st["entries"]}

# toggle enable the disabled one, undo
r = b.toggle([ekey[SMALL[3].name]], "enable")
by = {e["filename"]: e for e in r["state"]["entries"]}
check("toggle enable", by[SMALL[3].name]["enabled"] is True, r["message"])
r = b.undo()
by = {e["filename"]: e for e in r["state"]["entries"]}
check("undo restores", by[SMALL[3].name]["enabled"] is False, r["message"])

# unlocalized cannot be toggled
r = b.toggle([ekey[SMALL[5].name]], "enable")
check("unlocalized toggle refused with message", "本地化" in r["message"], r["message"])

# localize copy_root then undo removes copy
r = b.localize([ekey[SMALL[5].name]], "copy_root", "")
check("localize copy_root enabled",
      any(e["filename"] == SMALL[5].name and e["localized"] and e["enabled"]
          for e in r["state"]["entries"]), r["message"])
check("workshop original kept", (addons / "workshop" / SMALL[5].name).is_file())
r = b.undo()
check("undo removes localize copy", not (addons / SMALL[5].name).exists())

# pack save / duplicate / rename
r = b.pack_save({"name": "甲", "description": "d", "members": [SMALL[3].name, SMALL[4].name], "oldName": None})
check("pack_save ok", r["ok"] and r["state"]["packs"][0]["count"] == 2, r["message"])
r2 = b.pack_save({"name": "甲", "description": "", "members": [], "oldName": None})
check("duplicate pack rejected", r2["ok"] is False, r2["message"])
r = b.pack_save({"name": "甲改名", "description": "d", "members": [SMALL[3].name, SMALL[4].name],
                 "oldName": "甲"})
check("pack rename", r["ok"] and any(p["name"] == "甲改名" for p in r["state"]["packs"]), r["message"])

# switch preview + exclusive switch
pv = b.switch_preview("甲改名")
check("switch_preview exclusive counts",
      pv["ok"] and pv["exclusive"]["enable"] == 2 and pv["exclusive"]["disable"] == 3,
      pv.get("exclusive"))
r = b.pack_switch("甲改名", "exclusive")
by = {e["filename"]: e for e in r["state"]["entries"]}
check("exclusive switch state", by[SMALL[3].name]["enabled"] and by[SMALL[4].name]["enabled"]
      and not by[SMALL[0].name]["enabled"], r["message"])
check("drift consistent", r["state"]["drift"]["ok"] is True, r["state"]["drift"]["text"])

# overlay: second pack with a member still disabled -> overlay apply, both sets enabled
b.pack_save({"name": "乙", "description": "", "members": [SMALL[0].name, SMALL[3].name],
             "oldName": None})
pv = b.overlay_preview(["乙", "甲改名"])
check("overlay preview ok", pv["ok"] and pv["plan"]["enable"] >= 1, pv.get("plan"))
r = b.overlay_apply(["乙", "甲改名"])
by = {e["filename"]: e for e in r["state"]["entries"]}
check("overlay enables both packs", by[SMALL[0].name]["enabled"] and by[SMALL[3].name]["enabled"],
      r["message"])
check("overlay active list", r["state"]["activePacks"] == ["乙", "甲改名"], r["state"]["activePacks"])

# remove 甲改名 from the checked set -> its own member (SMALL[4]) gets disabled again
r = b.overlay_apply(["乙"])
by = {e["filename"]: e for e in r["state"]["entries"]}
check("dropped overlay pack member disabled",
      not by[SMALL[4].name]["enabled"] and by[SMALL[3].name]["enabled"], r["message"])

# archive: complete
r = b.pack_archive("乙", True)
check("archive ok", r["ok"] and (addons / "packs" / "乙" / SMALL[0].name).is_file(), r["message"])
info = b.pack_archive_info("乙")
check("archive info reflects folder", info["ok"] and info["exists"] and not info["missing"], info)

# archive: member missing -> abort, nothing written
b.pack_save({"name": "半包", "description": "", "members": [SMALL[0].name, SMALL[5].name], "oldName": None})
r = b.pack_archive("半包", True)
check("archive aborts when member unlocalized",
      r["ok"] is False and r.get("aborted") and not (addons / "packs" / "半包").exists(), r["message"])

# settings
r = b.settings_set({"theme": "light", "glass": 0.5, "blur": 8, "density": "compact"})
check("settings saved", r["ok"] and r["settings"]["theme"] == "light"
      and abs(r["settings"]["glass"] - 0.5) < 1e-6, r["settings"])

# cover data uri
cov = b.cover(ekey[SMALL[0].name])
check("cover data uri", cov.get("ok") and cov["src"].startswith("data:image/"), str(cov)[:60])

# export / import via a fake window (dialog results)
class FakeWindow:
    def __init__(self):
        self.next = None
        self.calls = []

    def create_file_dialog(self, *a, **kw):
        self.calls.append((a, kw))
        return self.next


fw = FakeWindow()
b._window = fw
out = tmp / "exported.l4d2pack.json"
fw.next = (str(out),)
r = b.pack_export("乙")
check("pack_export", r["ok"] and out.is_file(), r.get("message"))
fw.next = (str(out),)
r = b.pack_import()
check("pack_import unique name on conflict",
      r["ok"] and r["state"]["packs"] and any(p["name"].startswith("乙") for p in r["state"]["packs"]),
      r.get("message"))

# pack_from_folder: copy new vpks into disabled
folder = tmp / "packfolder"
folder.mkdir()
src2 = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[6]
shutil.copy2(src2, folder / src2.name)
fw.next = (str(folder),)
r = b.pack_from_folder()
check("pack_from_folder", r["ok"] and (addons / "disabled" / src2.name).is_file(), r.get("message"))

# subscription rows carry detail fields, cover_wid answers
st2 = b.rescan()["state"]
if st2["subs"]:
    row = st2["subs"][0]
    check("subs row detail fields", all(k in row for k in ("author", "description", "tags", "sizeText", "accounts", "status")), sorted(row)[:8])
    cw = b.cover_wid(row["wid"])
    check("cover_wid returns dict", isinstance(cw, dict) and "ok" in cw, cw if not cw.get("ok") else "ok")
else:
    check("subs rows empty (no local steam subs)", True)

print("\n==== SUMMARY ====")
print("total", len(fails) and 0 or 0, "failed:", fails)
sys.exit(1 if fails else 0)
