# -*- coding: utf-8 -*-
"""无头：addons 根与 disabled 里有同名副本时，切换/禁用要能处理（1.9.5）。

同内容 → 允许禁用（覆盖旧副本）；不同内容 → 冲突不动。
运行：py -3 tests/test_dup_disable.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_dupdis_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, steam  # noqa: E402
from l4d2mm.core import ModEntry  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


# ------------------------------------------------ core.move_entries 同名文件
tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_dupdis_fx_"))
addons = tmp / "Left 4 Dead 2" / "left4dead2" / "addons"
disabled = addons / "disabled"
disabled.mkdir(parents=True)

D1 = b"A" * 4096
D2 = b"B" * 4096

# 同内容：根 c 和 disabled c 内容一样 → 允许禁用（覆盖）
(addons / "c.vpk").write_bytes(D1)
(disabled / "c.vpk").write_bytes(D1)
e_c = ModEntry(path=addons / "c.vpk", enabled=True, size=len(D1),
               filename="c.vpk", stem="c")
res, undo = core.move_entries([(e_c, False)], addons)
check("同内容允许禁用", res[0].ok, res[0].message)
check("同内容：根里已消失", not (addons / "c.vpk").exists())
check("同内容：disabled 里留着", (disabled / "c.vpk").read_bytes() == D1)

# 同大小但内容不同：冲突，不能覆盖
(addons / "d.vpk").write_bytes(D1)
(disabled / "d.vpk").write_bytes(D2)
e_d = ModEntry(path=addons / "d.vpk", enabled=True, size=len(D1),
               filename="d.vpk", stem="d")
res, undo = core.move_entries([(e_d, False)], addons)
check("同大小不同内容→冲突", res[0].ok is False and "目标位置已存在" in res[0].message,
      res[0].message)
check("冲突那份根里还在", (addons / "d.vpk").read_bytes() == D1)
check("冲突那份 disabled 没被覆盖", (disabled / "d.vpk").read_bytes() == D2)

# ------------------------------------------- Bridge 切换整合包（用户场景）
REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRCS = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
SRC_A = SRCS[0]
SRC_B = next(p for p in SRCS if p.stat().st_size > SRC_A.stat().st_size + 1000)

tmp2 = Path(tempfile.mkdtemp(prefix="l4d2bh_dupdis_sw_"))
groot = tmp2 / "Left 4 Dead 2"
gaddons = groot / "left4dead2" / "addons"
gdis = gaddons / "disabled"
gdis.mkdir(parents=True)
shutil.copy2(SRC_A, gaddons / "a.vpk")
shutil.copy2(SRC_A, gaddons / "x.vpk")
shutil.copy2(SRC_A, gdis / "x.vpk")          # 同名同内容 → 应该能被禁用
shutil.copy2(SRC_B, gaddons / "b.vpk")
shutil.copy2(SRC_A, gdis / "b.vpk")          # 同名不同内容 → 应该保留冲突

inst = steam.GameInstall(root=groot, addons=gaddons)
b = Bridge()
b._set_game(inst, save=False)
b.settings_set({"onboardingDone": True, "addonlistSync": False})
b.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})

r = b.pack_switch("P", "exclusive", None)
check("切换 ok", r.get("ok") is True, r.get("message"))
check("同内容 x 被禁用（根里没了）", not (gaddons / "x.vpk").exists())
check("同内容 x 在 disabled 里", (gdis / "x.vpk").is_file())
check("不同内容 b 冲突保留在根", (gaddons / "b.vpk").is_file())
check("消息报告 1 个重名冲突", "重名冲突 1" in r.get("message", ""), r.get("message"))

st = r.get("state") or b.bootstrap()["state"]
by = {}
for e in st["entries"]:
    by.setdefault(e["filename"].lower(), []).append((e["enabled"], e["localized"]))
check("x 只剩 disabled 一条", by.get("x.vpk") == [(False, True)], by.get("x.vpk"))
check("a 仍然启用", (True, True) in by.get("a.vpk", []), by.get("a.vpk"))

u = b.undo()
check("撤销 ok", u.get("ok") is True)
check("撤销后 x 回到根", (gaddons / "x.vpk").is_file())

print("\nFAILS:", fails)
sys.exit(1 if fails else 0)
