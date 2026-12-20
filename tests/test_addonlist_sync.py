# -*- coding: utf-8 -*-
"""无头测试：sync_addonlist（花名册同步）+ Bridge 的 gameHint 判定（1.9.4）。

运行：py -3 tests/test_addonlist_sync.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_alsync_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, steam  # noqa: E402
from l4d2mm import webui  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


def wfile(p: Path, text: str, enc="gb18030", nl="\n"):
    p.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\n", nl).encode(enc)
    p.write_bytes(data)


# ---------------------------------------------------------------- core sync
tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_alsync_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
addons.mkdir(parents=True)

for n in ("a.vpk", "b.vpk", "c.vpk", "中文名字.vpk"):
    (addons / n).write_bytes(b"vpk")
al = addons.parent / "addonlist.txt"
orig_text = ('"AddonList"\n{\n'
             '\t"a.vpk"\t\t"1"\n'
             '\t"b.vpk"\t\t"0"\n'
             '\t"gone.vpk"\t\t"1"\n'
             '\t"workshop\\123.vpk"\t\t"1"\n'
             '\t"mydir"\t\t"1"\n'
             '}\n')
wfile(al, orig_text, nl="\r\n")
orig_bytes = al.read_bytes()

res = core.sync_addonlist(addons)
check("同步触发 changed", res.get("changed") is True, res)
check("补了缺失条目", set(res.get("added", [])) == {"c.vpk", "中文名字.vpk"}, res.get("added"))
check("0 → 1", res.get("enabled") == ["b.vpk"], res.get("enabled"))
check("删掉不存在的条目", res.get("removed") == ["gone.vpk"], res.get("removed"))

after = al.read_bytes()
check("备份 = 原件", (addons.parent / "addonlist.txt.bak").read_bytes() == orig_bytes)
check("保留 CRLF 换行", b"\r\n" in after and b"\n\n" not in after.replace(b"\r\n", b"\n\r"))
text = after.decode("gb18030")
check("a/b/c/中文 都在且为 1",
      all(f'"{n}"' in text for n in ("a.vpk", "b.vpk", "c.vpk", "中文名字.vpk")))
check("b 的值被改成 1", '"b.vpk"\t\t"1"' in text, [l for l in text.splitlines() if "b.vpk" in l])
check("gone 被删掉", "gone.vpk" not in text)
check("带路径的 workshop 条目保留", '"workshop\\123.vpk"\t\t"1"' in text)
check("非 vpk 目录条目保留", '"mydir"\t\t"1"' in text)

res2 = core.sync_addonlist(addons)
check("第二次同步幂等（不写盘）", res2.get("changed") is False, res2)
check("备份没被第二次改掉", (addons.parent / "addonlist.txt.bak").read_bytes() == orig_bytes)

# addonlist 不存在 → 新建
root2 = tmp / "NoList"
addons2 = root2 / "left4dead2" / "addons"
addons2.mkdir(parents=True)
(addons2 / "x.vpk").write_bytes(b"v")
res3 = core.sync_addonlist(addons2)
al2 = addons2.parent / "addonlist.txt"
check("没花名册时新建", res3.get("changed") is True and al2.is_file(), res3)
check("新建的花名册有 x.vpk = 1", '"x.vpk"' in al2.read_text(encoding="gb18030"))

# 空目录 + 没花名册 → 什么都不做
root3 = tmp / "Empty"
addons3 = root3 / "left4dead2" / "addons"
addons3.mkdir(parents=True)
res4 = core.sync_addonlist(addons3)
check("空目录不建空花名册", res4.get("changed") is False and not (addons3.parent / "addonlist.txt").exists(), res4)

# addonlist 存在但是空文件 → 要补出完整的 "AddonList" { ... } 结构
root4 = tmp / "EmptyFile"
addons4 = root4 / "left4dead2" / "addons"
addons4.mkdir(parents=True)
(addons4 / "y.vpk").write_bytes(b"y")
(addons4.parent / "addonlist.txt").write_bytes(b"")
res5 = core.sync_addonlist(addons4)
txt4 = (addons4.parent / "addonlist.txt").read_text(encoding="gb18030")
check("空文件补完整结构（AddonList + 花括号 + y.vpk）",
      '"AddonList"' in txt4 and "{" in txt4 and "}" in txt4 and '"y.vpk"' in txt4, txt4)

# 被截断（有 a.vpk 条目、没有右花括号）→ 已有条目和带路径条目都不能丢
root5 = tmp / "Truncated"
addons5 = root5 / "left4dead2" / "addons"
addons5.mkdir(parents=True)
(addons5 / "a.vpk").write_bytes(b"a")
(addons5 / "b.vpk").write_bytes(b"b")
(root5 / "left4dead2" / "addonlist.txt").write_bytes(
    '"AddonList"\n{\n\t"a.vpk"\t\t"1"\n\t"workshop\\123.vpk"\t\t"1"\n'.encode("gb18030"))
res6 = core.sync_addonlist(addons5)
txt5 = (root5 / "left4dead2" / "addonlist.txt").read_text(encoding="gb18030")
check("截断文件：原有 a.vpk 条目保留", '"a.vpk"' in txt5, txt5)
check("截断文件：带路径条目保留", '"workshop\\123.vpk"' in txt5, txt5)
check("截断文件：缺的 b.vpk 补上", '"b.vpk"' in txt5, txt5)
check("截断文件：补上收尾花括号", txt5.rstrip().endswith("}"), txt5)
res7 = core.sync_addonlist(addons5)
check("截断文件：修好后再次同步幂等", res7.get("changed") is False, res7)

# ------------------------------------------------- Bridge: 设置 + gameHint
REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRC = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]

fx = Path(tempfile.mkdtemp(prefix="l4d2bh_alsync_bridge_"))
groot = fx / "Left 4 Dead 2"
gaddons = groot / "left4dead2" / "addons"
(gaddons / "disabled").mkdir(parents=True)
(gaddons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, gaddons / "a.vpk")
wfile(gaddons.parent / "addonlist.txt", '"AddonList"\n{\n\t"a.vpk"\t\t"1"\n}\n')

inst = steam.GameInstall(root=groot, addons=gaddons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True})

check("默认设置 addonlistSync=True", bridge.settings_get().get("addonlistSync") is True,
      bridge.settings_get().get("addonlistSync"))

def entry_id_by_name(state, name="a.vpk"):
    return next(e["id"] for e in state["entries"] if e["filename"].lower() == name)


entry_id = entry_id_by_name(bridge.bootstrap()["state"])

orig_running = webui._l4d2_running
try:
    webui._l4d2_running = lambda: True
    r = bridge.toggle([entry_id], "disable")
    check("禁用成功", r.get("ok") is True and r.get("changed") == 1, r.get("message"))
    check("游戏在跑 → gameHint True", r.get("gameHint") is True, r.get("gameHint"))
    text = (gaddons.parent / "addonlist.txt").read_text(encoding="gb18030")
    check("禁用后花名册去掉 a.vpk", "a.vpk" not in text, text.replace("\n", " | "))
    entry_id = entry_id_by_name(r["state"])

    r = bridge.toggle([entry_id], "enable")
    check("启用后 gameHint True", r.get("gameHint") is True, r.get("gameHint"))
    text = (gaddons.parent / "addonlist.txt").read_text(encoding="gb18030")
    check("启用后花名册补回 a.vpk=1", '"a.vpk"' in text and '"1"' in text)
    entry_id = entry_id_by_name(r["state"])

    webui._l4d2_running = lambda: False
    r = bridge.toggle([entry_id], "disable")
    check("游戏没跑 → gameHint False", r.get("gameHint") is False, r.get("gameHint"))
    text = (gaddons.parent / "addonlist.txt").read_text(encoding="gb18030")
    check("游戏没跑也同步了花名册", "a.vpk" not in text)
    entry_id = entry_id_by_name(r["state"])

    # 关掉开关：不同步也不提示
    webui._l4d2_running = lambda: True
    bridge.settings_set({"addonlistSync": False})
    r = bridge.toggle([entry_id], "enable")
    check("关开关后 gameHint False", r.get("gameHint") is False, r.get("gameHint"))
    text = (gaddons.parent / "addonlist.txt").read_text(encoding="gb18030")
    check("关开关后不写花名册（仍无 a.vpk）", "a.vpk" not in text)
    bridge.settings_set({"addonlistSync": True})
    entry_id = entry_id_by_name(r["state"])

    # 再开开关，文件已和花名册不一致 → 下次操作会同步
    r = bridge.toggle([entry_id], "disable")
    check("重新开开关后 gameHint True", r.get("gameHint") is True, r.get("gameHint"))
finally:
    webui._l4d2_running = orig_running

print("\nFAILS:", fails)
sys.exit(1 if fails else 0)
