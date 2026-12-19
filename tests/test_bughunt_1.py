# -*- coding: utf-8 -*-
"""Bughunt round 1: archive / pack_save 场景（临时夹具，不碰真实 addons）。"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_bh1_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import packs, steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SMALL = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
A, B, C = SMALL[0], SMALL[1], SMALL[2]

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_bh1_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
# a：本地启用 + workshop 里同名同内容（用户机器的现状）
shutil.copy2(A, addons / "a.vpk")
shutil.copy2(A, addons / "workshop" / "a.vpk")
# b：只在 workshop（未本地化）
shutil.copy2(B, addons / "workshop" / "b.vpk")
# c：本地禁用
shutil.copy2(C, addons / "disabled" / "c.vpk")
inst = steam.GameInstall(root=root, addons=addons)

br = Bridge()
br._set_game(inst, save=False)
st = br.bootstrap()["state"]
check("fixture 4 条 entry", len(st["entries"]) == 4, len(st["entries"]))

# ---- 场景 1：保存包时，同名 workshop 副本不该算「未本地化」
r = br.pack_save({"name": "P1", "description": "", "members": ["a.vpk", "c.vpk"], "oldName": None})
unloc_names = {e["filename"] for e in r["state"]["entries"] if e["id"] in set(r.get("unlocalized", []))}
check("pack_save: a.vpk 已本地化（根里有），不该出现在 unlocalized", "a.vpk" not in unloc_names,
      r.get("unlocalized"))
check("pack_save: c.vpk（disabled 里）同样不该算未本地化", "c.vpk" not in unloc_names, r.get("unlocalized"))

# ---- 场景 2：把 b.vpk 本地化到包文件夹（复制）后，归档应成功
# 先建只含 b 的包 → 保存 → unlocalized 应该指向 b
r = br.pack_save({"name": "P2", "description": "", "members": ["b.vpk"], "oldName": None})
check("pack_save: 纯未本地化的 b.vpk 会被列为 unlocalized",
      any(e["filename"] == "b.vpk" for e in r["state"]["entries"]
          if e["id"] in set(r.get("unlocalized", []))), r.get("unlocalized"))
r = br.localize(r["unlocalized"], "copy_pack", "P2")
check("localize copy_pack 成功", r["ok"], r.get("message"))
check("b.vpk 复制进 P2 包文件夹", (addons / "packs" / "P2" / "b.vpk").is_file())

info = br.pack_archive_info("P2")
check("归档信息：包文件夹里有 b.vpk，不该报 missing", info.get("missing") == [],
      info.get("missing"))

r = br.pack_archive("P2", True)
check("归档「包文件夹里已有」的成员应成功", r.get("ok") is True and not r.get("aborted"),
      r.get("message"))
check("归档后包文件夹仍有 b.vpk", (addons / "packs" / "P2" / "b.vpk").is_file())

# ---- 场景 3：成员只在包文件夹 + 有一份在 workshop → 归档成功（b 还在 workshop 里）
check("workshop 原件还在", (addons / "workshop" / "b.vpk").is_file())
info2 = br.pack_archive_info("P2")
check("再一次归档信息 missing 仍为空", info2.get("missing") == [], info2.get("missing"))

print("FAILS:", fails)
sys.exit(1 if fails else 0)
