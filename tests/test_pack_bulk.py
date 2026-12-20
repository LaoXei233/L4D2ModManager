# -*- coding: utf-8 -*-
"""整合包列表增强（状态 / 排序 / 批量 / 修复）—— Bridge 层测试。

运行：py -3 tests/test_pack_bulk.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_pkb_app_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402
from l4d2mm import webui as _webui  # noqa: E402
_webui._l4d2_running = lambda: False  # 测完别去重启本机可能正开着的 L4D2


REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SMALL = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
A = SMALL[0]

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_pkb_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
for name in ("a.vpk", "b.vpk"):
    shutil.copy2(A, addons / name)
shutil.copy2(A, addons / "disabled" / "d.vpk")
shutil.copy2(A, addons / "workshop" / "c.vpk")
inst = steam.GameInstall(root=root, addons=addons)

b = Bridge()
b._set_game(inst, save=False)
st = b.bootstrap()["state"]

b.pack_save({"name": "甲", "description": "d1", "members": ["a.vpk", "b.vpk"], "oldName": None})
b.pack_save({"name": "乙", "description": "d2", "members": ["c.vpk"], "oldName": None})
b.pack_save({"name": "丙", "description": "d3", "members": ["d.vpk"], "oldName": None})

# ---- packHealth（状态列数据）
st = b.bootstrap()["state"]
health = st["packHealth"]
check("packHealth 有 3 个包", set(health) == {"甲", "乙", "丙"}, sorted(health))
h = health["甲"]
check("未激活包 active=False", h["active"] is False)
check("甲 counts: enabled 2", h["counts"]["enabled"] == 2, h["counts"])
check("乙 counts: unlocalized 1", health["乙"]["counts"]["unlocalized"] == 1, health["乙"]["counts"])
check("丙 counts: disabled 1", health["丙"]["counts"]["disabled"] == 1, health["丙"]["counts"])

# 切到甲后 → active / mode / ok
r = b.pack_switch("甲", "exclusive")
health = r["state"]["packHealth"]
check("切换后 甲 active=True mode=exclusive ok=True",
      health["甲"]["active"] is True and health["甲"]["mode"] == "exclusive"
      and health["甲"]["ok"] is True, health["甲"])

# ---- 排序
r = b.packs_reorder(["丙", "甲", "乙"])
check("packs_reorder 生效", [p["name"] for p in r["state"]["packs"]] == ["丙", "甲", "乙"],
      [p["name"] for p in r["state"]["packs"]])
st = b.bootstrap()["state"]
check("排序已落盘", [p["name"] for p in st["packs"]] == ["丙", "甲", "乙"],
      [p["name"] for p in st["packs"]])

# ---- 复制
r = b.pack_duplicate("甲")
check("pack_duplicate", r["ok"] and r["name"] == "甲 副本" and
      any(p["name"] == "甲 副本" for p in r["state"]["packs"]), r.get("message"))

# ---- 批量改成员
r = b.packs_bulk_edit(["甲", "乙"], {"add": ["d.vpk"]})
mem = {p["name"]: p["members"] for p in r["state"]["packs"]}
check("批量加成员", "d.vpk" in mem["甲"] and "d.vpk" in mem["乙"], mem)
r = b.packs_bulk_edit(["乙"], {"remove": ["d.vpk"]})
mem = {p["name"]: p["members"] for p in r["state"]["packs"]}
check("批量移除成员", "d.vpk" not in mem["乙"], mem["乙"])

# ---- 批量改描述
r = b.packs_bulk_edit(["甲", "乙"], {"description": "统一描述"})
de = {p["name"]: p["description"] for p in r["state"]["packs"]}
check("批量改描述", de["甲"] == "统一描述" and de["乙"] == "统一描述", de)

# ---- 批量重命名（前缀+后缀）
r = b.packs_bulk_edit(["甲", "乙"], {"prefix": "P-", "suffix": "-S"})
names = [p["name"] for p in r["state"]["packs"]]
check("批量重命名", "P-甲-S" in names and "P-乙-S" in names, names)

# ---- 合并
r = b.packs_merge(["P-甲-S", "P-乙-S"], "合并包", "merged")
check("packs_merge", r["ok"] and any(p["name"] == "合并包" for p in r["state"]["packs"]), r.get("message"))
merged = next(p for p in r["state"]["packs"] if p["name"] == "合并包")
check("合并成员去重", sorted(merged["members"]) == sorted(set(merged["members"])) and len(merged["members"]) >= 3,
      merged["members"])

# ---- 缺失 / 修复
b.pack_save({"name": "坏包", "description": "", "members": ["c.vpk", "nope.vpk"], "oldName": None})
pr = b.pack_problems("坏包")
check("pack_problems: unlocalized+missing",
      pr["ok"] and pr["unlocalized"] == ["c.vpk"] and pr["missing"] == ["nope.vpk"], pr)
r = b.pack_repair("坏包")
dest = addons / "packs" / "坏包" / "c.vpk"
check("pack_repair 复制到包文件夹", r["ok"] and dest.is_file(), r.get("message"))
check("workshop 原文件保留", (addons / "workshop" / "c.vpk").is_file())
pr = b.pack_problems("坏包")
check("修复后 unlocalized 清零（包文件夹算已修复）", pr["unlocalized"] == [], pr)

# ---- 批量归档
b.pack_save({"name": "归档包1", "description": "", "members": ["a.vpk"], "oldName": None})
b.pack_save({"name": "归档包2", "description": "", "members": ["b.vpk"], "oldName": None})
r = b.pack_archive_many(["归档包1", "归档包2", "坏包"])
check("pack_archive_many 归档成功 2 个，坏包缺 nope 失败",
      r["ok"] and (addons / "packs" / "归档包1" / "a.vpk").is_file()
      and (addons / "packs" / "归档包2" / "b.vpk").is_file()
      and "无法归档 1" in r["message"], r["message"])

# ---- 批量导出（假窗口）
class FakeWindow:
    def __init__(self):
        self.next = None
        self.calls = []

    def create_file_dialog(self, *a, **kw):
        self.calls.append((a, kw))
        return self.next


fw = FakeWindow()
b._window = fw
outdir = tmp / "exports"
outdir.mkdir()
fw.next = (str(outdir),)
r = b.pack_export_many(["归档包1", "归档包2"])
check("pack_export_many", r["ok"] and (outdir / "归档包1.l4d2pack.json").is_file()
      and (outdir / "归档包2.l4d2pack.json").is_file(), r.get("message"))

# ---- 批量删除
r = b.packs_delete_many(["归档包1", "归档包2"])
names = [p["name"] for p in r["state"]["packs"]]
check("packs_delete_many", "归档包1" not in names and "归档包2" not in names, names)

print("FAILS:", fails)
sys.exit(1 if fails else 0)
