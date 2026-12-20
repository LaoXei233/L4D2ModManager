# -*- coding: utf-8 -*-
"""Bughunt round 2：包文件夹副本切换 / 撤销 / 归档覆盖 / 修复后归档 / 删除激活包。"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_bh2_")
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
A, B, C = SMALL[0], SMALL[1], SMALL[2]

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_bh2_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(A, addons / "a.vpk")
shutil.copy2(B, addons / "workshop" / "x.vpk")
shutil.copy2(C, addons / "workshop" / "y.vpk")
inst = steam.GameInstall(root=root, addons=addons)
br = Bridge()
br._set_game(inst, save=False)
st = br.bootstrap()["state"]

br.pack_save({"name": "P", "description": "", "members": ["a.vpk", "x.vpk"], "oldName": None})
br.pack_save({"name": "Q", "description": "", "members": ["y.vpk"], "oldName": None})

x_id = next(e["id"] for e in st["entries"] if e["filename"] == "x.vpk")
y_id = next(e["id"] for e in st["entries"] if e["filename"] == "y.vpk")
r = br.localize([x_id], "copy_pack", "P")
check("localize copy_pack x → P", r["ok"], r.get("message"))
r = br.localize([y_id], "copy_pack", "Q")
check("localize copy_pack y → Q", r["ok"], r.get("message"))
x_in_p = addons / "packs" / "P" / "x.vpk"
check("x 进 P 包文件夹", x_in_p.is_file())

# 保存 P 后，已经进了包文件夹的 x 不该再被列为「未本地化」
r = br.pack_save({"name": "P", "description": "", "members": ["a.vpk", "x.vpk"], "oldName": "P"})
check("保存 P 时 x 不再弹未本地化",
      not any(e["filename"] == "x.vpk" for e in r["state"]["entries"]
              if e["id"] in set(r.get("unlocalized") or [])), r.get("unlocalized"))

# 切换到 P（独占）：x 从包文件夹复制到根并启用
pv = br.switch_preview("P")
check("switch_preview 有 folderCopies 1（x）", pv["ok"] and len(pv["exclusive"]["folderCopies"]) == 1,
      pv.get("exclusive"))
r = br.pack_switch("P", "exclusive")
check("切换 P 后 x 复制到根", (addons / "x.vpk").is_file(), r.get("message"))
check("包文件夹里 x 还在", x_in_p.is_file())
r = br.undo()
check("撤销后 根里 x 被删掉", not (addons / "x.vpk").exists(), r.get("message"))
check("撤销后 包文件夹 x 仍在", x_in_p.is_file())

# 归档 P：x 在包文件夹里、a 在根 → 应能成功（不拆包）
r = br.pack_archive("P", True)
check("归档 P 成功（x 在包文件夹里）", r.get("ok") is True, r.get("message"))
check("归档后 P 文件夹仍有 a 与 x",
      (addons / "packs" / "P" / "a.vpk").is_file() and x_in_p.is_file())

# 归档 Q：y 只在其包文件夹里（workshop 也还有） → 成功
r = br.pack_archive("Q", True)
check("归档 Q 成功（y 只在包文件夹）", r.get("ok") is True, r.get("message"))

# 归档覆盖清理：T 先含 a+x，再移除 a 重新归档 → T 文件夹的 a.vpk 应被清掉，x 保留
# 先让 x 复制到 addons 根（copy_root 模式），T 才能找到 a 和 x
st_now = br.bootstrap()["state"]
x_ws = next(e["id"] for e in st_now["entries"]
            if e["filename"] == "x.vpk" and e["location"] == "workshop")
r = br.localize([x_ws], "copy_root", "")
check("x copy_root 到根", r["ok"] and (addons / "x.vpk").is_file(), r.get("message"))
br.pack_save({"name": "T", "description": "", "members": ["a.vpk", "x.vpk"], "oldName": None})
r = br.pack_archive("T", True)
check("归档 T 含 a+x", (addons / "packs" / "T" / "a.vpk").is_file()
      and (addons / "packs" / "T" / "x.vpk").is_file(), r.get("message"))
br.pack_save({"name": "T", "description": "", "members": ["x.vpk"], "oldName": "T"})
r = br.pack_archive("T", True)
check("覆盖归档 T 后 a.vpk 被清掉", not (addons / "packs" / "T" / "a.vpk").exists(), r.get("message"))
check("覆盖归档 T 后 x.vpk 还在", (addons / "packs" / "T" / "x.vpk").is_file())

# 删除当前激活的包 → active_packs 清空
br.pack_switch("P", "exclusive")
r = br.pack_delete("P")
check("删除激活包后 active_packs 不含 P", "P" not in (r["state"].get("activePacks") or []),
      r["state"].get("activePacks"))
check("删除激活包后 activeMode 清空", (r["state"].get("activeMode") or "") == "",
      r["state"].get("activeMode"))

# 修复未本地化：新包 R 含未本地化的 y（Q 的副本还在 Q 文件夹，对 R 无效）→ repair → archive
br.pack_save({"name": "R", "description": "", "members": ["y.vpk"], "oldName": None})
pr = br.pack_problems("R")
check("R 有问题：未本地化 y", pr["unlocalized"] == ["y.vpk"], pr)
r = br.pack_repair("R")
check("R repair 成功", r["ok"], r.get("message"))
check("R 包文件夹有 y", (addons / "packs" / "R" / "y.vpk").is_file())
info = br.pack_archive_info("R")
check("R 修复后归档信息无 missing", info["missing"] == [], info["missing"])
r = br.pack_archive("R", True)
check("R 修复后可以归档", r.get("ok") is True, r.get("message"))

print("FAILS:", fails)
sys.exit(1 if fails else 0)
