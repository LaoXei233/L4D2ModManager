# -*- coding: utf-8 -*-
"""版本冲突（本地 vs addons\\workshop 同名不同内容）—— Bridge 层测试。

运行：py -3 tests/test_conflicts.py
"""
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_conf_app_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, packs, steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402
from l4d2mm import webui as _webui  # noqa: E402
_webui._l4d2_running = lambda: False  # 测完别去重启本机可能正开着的 L4D2


REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SMALL = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
A = SMALL[0]                                     # 旧版内容
B = SMALL[1]                                     # 新版内容（和 A 不同）
assert A.read_bytes() != B.read_bytes(), "夹具需要两份不同内容的 vpk"

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


def md5(p: Path) -> str:
    return core.file_md5(p)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_conf_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)

# 冲突对：999999.vpk 本地=旧(A)，workshop=新（同大小、内容不同 → reason=content）
NEW_BYTES = bytes(bytearray(A.read_bytes())[:-1] + bytes([A.read_bytes()[-1] ^ 0xA5]))
NEW_MD5 = hashlib.md5(NEW_BYTES).hexdigest()
shutil.copy2(A, addons / "999999.vpk")
(addons / "999999.jpg").write_bytes(b"\xff\xd8\xff\xe0old")
(addons / "workshop" / "999999.vpk").write_bytes(NEW_BYTES)
(addons / "workshop" / "999999.jpg").write_bytes(b"\xff\xd8\xff\xe0new")
# 相同内容的一对：888888.vpk 两边一样 → 不算冲突
shutil.copy2(A, addons / "888888.vpk")
shutil.copy2(A, addons / "workshop" / "888888.vpk")
# 一个普通本地模组，用来测试「启用」
shutil.copy2(A, addons / "777777.vpk")
inst = steam.GameInstall(root=root, addons=addons)

b = Bridge()
b._set_game(inst, save=False)
st = b.bootstrap()["state"]

keys = sorted({c["key"] for c in st["conflicts"]})
check("检测到 1 个冲突（同名不同内容）", keys == ["999999.vpk"], keys)
check("相同内容 888888 不报冲突", "888888.vpk" not in keys, keys)
conf = next(c for c in st["conflicts"] if c["key"] == "999999.vpk")
check("冲突记录带两边信息",
      conf["localSize"] == conf["workshopSize"] and conf["reason"] == "content"
      and bool(conf["localMd5"]) and bool(conf["workshopMd5"])
      and conf["localMd5"] != conf["workshopMd5"],
      conf)
by = {e["filename"] + "|" + e["location"]: e for e in st["entries"]}
check("本地行 + workshop 行都带 conflict 标记",
      by["999999.vpk|enabled"]["conflict"] is True
      and by["999999.vpk|workshop"]["conflict"] is True,
      (by["999999.vpk|enabled"]["conflict"], by["999999.vpk|workshop"]["conflict"]))
check("888888 行不带 conflict 标记",
      by["888888.vpk|enabled"]["conflict"] is False
      and by["888888.vpk|workshop"]["conflict"] is False)

# 用本地版本（本地本来就在根，什么都不动）
r = b.conflict_apply("999999.vpk", "local")
check("用本地版本（已在根）ok", r["ok"], r.get("message"))
check("根里仍是旧版 A", md5(addons / "999999.vpk") == md5(A))

# 用工坊版本 → 根 = 新版 B；旧版 A 挪到 disabled（同名保留）
r = b.conflict_apply("999999.vpk", "workshop")
check("用工坊版本 ok", r["ok"], r.get("message"))
check("根里变成新版 B", md5(addons / "999999.vpk") == NEW_MD5)
check("旧版 A 保留在 disabled",
      (addons / "disabled" / "999999.vpk").is_file()
      and md5(addons / "disabled" / "999999.vpk") == md5(A),
      sorted(p.name for p in (addons / "disabled").iterdir()))
st = r["state"]
check("用完工坊版本后冲突仍然在（本地旧版 vs workshop 新版）",
      any(c["key"] == "999999.vpk" and c["localLocation"] == "disabled" for c in st["conflicts"]),
      [(c["key"], c["localLocation"]) for c in st["conflicts"]])
check("冲突本地 id 改指向 disabled 那份",
      next(c for c in st["conflicts"] if c["key"] == "999999.vpk")["localLocation"] == "disabled")
check("工坊封面也复制到根", (addons / "999999.jpg").is_file())

# 用本地版本 → 本地旧版从 disabled 回根，工坊副本挪到 disabled（唯一名）
r = b.conflict_apply("999999.vpk", "local")
st = r["state"]
check("用本地版本 ok", r["ok"], r.get("message"))
check("根里回到旧版 A", md5(addons / "999999.vpk") == md5(A))
names = sorted(p.name for p in (addons / "disabled").iterdir())
check("工坊副本被挪到 disabled 并加后缀", any("999999~2" in n for n in names), names)

# 再次用工坊版本（每轮都要重新选，默认不记）
r = b.conflict_apply("999999.vpk", "workshop")
check("再次用工坊版本 ok", r["ok"] and md5(addons / "999999.vpk") == NEW_MD5, r.get("message"))

# ---- 设置与「记住选择」
s = b.settings_get()
check("冲突记住设置默认关", s.get("conflictRemember") is False, s.get("conflictRemember"))
b.pack_save({"name": "老版包", "description": "", "members": ["999999.vpk"], "oldName": None})
pv = b.switch_preview("老版包")
check("switch_preview 带 conflicts", pv["ok"] and any(c["key"] == "999999.vpk" for c in pv["conflicts"]),
      [c["key"] for c in pv.get("conflicts", [])])
check("switch_preview 带 rememberConflict", pv.get("rememberConflict") is False)
r = b.pack_switch("老版包", "exclusive")
check("没选版本 → needsConflict", r["ok"] is False and r.get("needsConflict") is True and r["conflicts"], r.get("message"))

r = b.pack_switch("老版包", "exclusive", {"999999.vpk": "local"})
check("选了本地版本 → 切换成功", r["ok"] and md5(addons / "999999.vpk") == md5(A), r.get("message"))

b.settings_set({"conflictRemember": True})
b.pack_save({"name": "新版包", "description": "", "members": ["999999.vpk"], "oldName": None})
r = b.pack_switch("新版包", "exclusive", {"999999.vpk": "workshop"})
check("记住了 → 包 versions 写入 workshop",
      r["ok"] and b._pack_store.get("新版包").versions.get("999999.vpk") == "workshop",
      b._pack_store.get("新版包").versions)
r = b.pack_switch("老版包", "exclusive", {"999999.vpk": "local"})
check("老版包记住 local",
      r["ok"] and b._pack_store.get("老版包").versions.get("999999.vpk") == "local",
      b._pack_store.get("老版包").versions)
r = b.pack_switch("新版包", "exclusive")   # 不传 choices，用记住的 workshop
check("记住后不再问（新版包用记的 workshop）",
      r["ok"] and md5(addons / "999999.vpk") == NEW_MD5, r.get("message"))
r = b.pack_switch("老版包", "exclusive")   # 用记住的 local
check("记住后不再问（老版包用记的 local）",
      r["ok"] and md5(addons / "999999.vpk") == md5(A), r.get("message"))

# pack_save 重新保存不能把 versions 丢掉
b.pack_save({"name": "新版包", "description": "改描述", "members": ["999999.vpk"], "oldName": "新版包"})
check("改包信息后 versions 保留",
      b._pack_store.get("新版包").versions.get("999999.vpk") == "workshop",
      b._pack_store.get("新版包").versions)

# 改包成员把它去掉再保存 → 该条的记住清掉
b.pack_save({"name": "新版包", "description": "改描述", "members": [], "oldName": "新版包"})
check("移出成员 → versions 清掉",
      "999999.vpk" not in (b._pack_store.get("新版包").versions or {}),
      b._pack_store.get("新版包").versions)

# ---- toggle（启用）冲突也要先选
b.settings_set({"conflictRemember": False})
b.conflict_apply("999999.vpk", "workshop")   # 让本地旧版进 disabled，好测「启用冲突模组」
st = b.bootstrap()["state"]
local_id = next(e["id"] for e in st["entries"]
                if e["filename"] == "999999.vpk" and e["location"] == "disabled")
r = b.toggle([local_id], "enable")
check("启用冲突模组未选 → needsConflict", r["ok"] is False and r.get("needsConflict") is True, r.get("message"))
r = b.toggle([local_id], "enable", {"999999.vpk": "local"})
check("启用 + 选本地 → ok", r["ok"], r.get("message"))
check("根是旧版 A", md5(addons / "999999.vpk") == md5(A))

# ---- 普通 toggle 不受影响
wid7 = next(e["id"] for e in st["entries"] if e["filename"] == "777777.vpk")
r = b.toggle([wid7], "disable")
check("普通模组禁用正常", r["ok"] and (addons / "disabled" / "777777.vpk").is_file(), r.get("message"))
r = b.toggle([wid7], "enable")
check("普通模组启用正常", r["ok"] and (addons / "777777.vpk").is_file(), r.get("message"))

print("FAILS:", fails)
sys.exit(1 if fails else 0)
