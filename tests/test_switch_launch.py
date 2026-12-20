# -*- coding: utf-8 -*-
"""无头：整合包切换 / 叠加启用后的游戏联动（1.9.9）。

- 游戏在跑 + 真的改了文件 → 结束游戏 → 重新启动（restarted=True）
- 游戏没跑 + 真的改了文件 → askLaunch=True（前端弹「要现在启动游戏吗？」）
- 没改动 → 不重启也不问
- 设置 askLaunchAfterSwitch=False → 不问
- 游戏联动总开关 addonlistSync=False → 什么都不做
运行：py -3 tests/test_switch_launch.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_swl_app_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam, webui  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

fails = []


def check(name, ok, detail=""):
    d = str(detail)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + d[:240]) if d else ""))
    if not ok:
        fails.append(name)


REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRCS = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
SRC_A = SRCS[0]
SRC_B = next(p for p in SRCS if p.stat().st_size > SRC_A.stat().st_size + 1000)

state = {"running": False, "kills": 0, "launches": 0}


def fake_running():
    return state["running"]


def fake_kill(timeout=8.0):
    state["kills"] += 1
    if state["running"]:
        state["running"] = False
        return True
    return False


def fake_launch():
    state["launches"] += 1
    state["running"] = True
    return True


webui._l4d2_running = fake_running
webui._kill_l4d2 = fake_kill
webui._relaunch_l4d2 = fake_launch


def make_fixture(prefix):
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    root = tmp / "Left 4 Dead 2"
    addons = root / "left4dead2" / "addons"
    (addons / "disabled").mkdir(parents=True)
    (addons / "workshop").mkdir(parents=True)
    return root, addons


def new_bridge(addons, root):
    inst = steam.GameInstall(root=root, addons=addons)
    b = Bridge()
    b._set_game(inst, save=False)
    # 每个用例都从同一份默认设置开始（config.json 是同一 APPDATA 共享的）
    b.settings_set({"onboardingDone": True, "addonlistSync": True, "askLaunchAfterSwitch": True})
    return b


# ------------------------------------------------ 1) 默认设置
root, addons = make_fixture("l4d2bh_swl_def_")
shutil.copy2(SRC_A, addons / "a.vpk")
shutil.copy2(SRC_B, addons / "b.vpk")
b = new_bridge(addons, root)
b.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
check("默认 askLaunchAfterSwitch=True", b.settings_get().get("askLaunchAfterSwitch") is True,
      b.settings_get().get("askLaunchAfterSwitch"))

# ------------------------------------------------ 2) 游戏没跑 + 改了文件 → askLaunch
state.update({"running": False, "kills": 0, "launches": 0})
r = b.pack_switch("P", "exclusive")
check("没跑：askLaunch True", r.get("askLaunch") is True, r)
check("没跑：不重启（restarted False）", r.get("restarted") is False, r)
check("没跑：不弹旧提示（gameHint False）", r.get("gameHint") is False, r)
check("没跑：没去关游戏", state["kills"] == 0, state["kills"])
check("没跑：切换已完成（b 禁用）", (addons / "disabled" / "b.vpk").is_file() and not (addons / "b.vpk").exists())

# ------------------------------------------------ 3) 再切一次（无改动）→ 不问也不重启
state.update({"running": True, "kills": 0, "launches": 0})
r = b.pack_switch("P", "exclusive")
check("无改动：askLaunch False", r.get("askLaunch") is False, r)
check("无改动：没重启（kills 0）", state["kills"] == 0 and state["launches"] == 0, state)

# ------------------------------------------------ 4) 关掉询问设置 → 不问了
root2, addons2 = make_fixture("l4d2bh_swl_off_")
shutil.copy2(SRC_A, addons2 / "a.vpk")
shutil.copy2(SRC_B, addons2 / "b.vpk")
b2 = new_bridge(addons2, root2)
b2.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
b2.settings_set({"askLaunchAfterSwitch": False})
state.update({"running": False, "kills": 0, "launches": 0})
r = b2.pack_switch("P", "exclusive")
check("关闭询问：askLaunch False", r.get("askLaunch") is False, r)
check("关闭询问：仍然切换成功", (addons2 / "disabled" / "b.vpk").is_file())
check("设置已落盘为 False", b2.settings_get().get("askLaunchAfterSwitch") is False)

# ------------------------------------------------ 5) 游戏在跑 + 改了文件 → 重启游戏
root3, addons3 = make_fixture("l4d2bh_swl_run_")
shutil.copy2(SRC_A, addons3 / "a.vpk")
shutil.copy2(SRC_B, addons3 / "b.vpk")
b3 = new_bridge(addons3, root3)
b3.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
state.update({"running": True, "kills": 0, "launches": 0})
r = b3.pack_switch("P", "exclusive")
check("在跑：restarted True", r.get("restarted") is True, r)
check("在跑：askLaunch False", r.get("askLaunch") is False, r)
check("在跑：gameHint False（不再弹旧提示）", r.get("gameHint") is False, r)
check("在跑：关了 1 次游戏、启动了 1 次", state["kills"] == 1 and state["launches"] == 1, state)
check("在跑：消息说明已重新启动", "已重新启动游戏" in (r.get("message") or ""), r.get("message"))

# ------------------------------------------------ 6) 游戏在跑但无改动 → 不重启
state.update({"running": True, "kills": 0, "launches": 0})
r = b3.pack_switch("P", "exclusive")
check("在跑无改动：不重启", r.get("restarted") is False and state["kills"] == 0, r)

# ------------------------------------------------ 7) 关不掉游戏 → 退回旧提示
root4, addons4 = make_fixture("l4d2bh_swl_killfail_")
shutil.copy2(SRC_A, addons4 / "a.vpk")
shutil.copy2(SRC_B, addons4 / "b.vpk")
b4 = new_bridge(addons4, root4)
b4.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
state.update({"running": True, "kills": 0, "launches": 0})
webui._kill_l4d2 = lambda timeout=8.0: False
r = b4.pack_switch("P", "exclusive")
webui._kill_l4d2 = fake_kill
check("关不掉游戏：gameHint True 退回旧提示", r.get("gameHint") is True, r)
check("关不掉游戏：restarted False", r.get("restarted") is False, r)

# ------------------------------------------------ 8) 叠加启用：同样规则
root5, addons5 = make_fixture("l4d2bh_swl_ov_")
shutil.copy2(SRC_A, addons5 / "a.vpk")
shutil.copy2(SRC_B, addons5 / "disabled" / "b.vpk")
b5 = new_bridge(addons5, root5)
b5.pack_save({"name": "P1", "description": "", "members": ["a.vpk"], "oldName": None})
b5.pack_save({"name": "P2", "description": "", "members": ["b.vpk"], "oldName": None})
state.update({"running": True, "kills": 0, "launches": 0})
r = b5.overlay_apply(["P1", "P2"])
check("叠加在跑：restarted True", r.get("restarted") is True, r)
check("叠加在跑：b 已启用", (addons5 / "b.vpk").is_file())
state.update({"running": False, "kills": 0, "launches": 0})
r = b5.overlay_apply(["P1"])
check("叠加没跑：askLaunch True", r.get("askLaunch") is True, r)

# ------------------------------------------------ 9) 游戏联动总开关关掉 → 什么都不做
root6, addons6 = make_fixture("l4d2bh_swl_nolink_")
shutil.copy2(SRC_A, addons6 / "a.vpk")
shutil.copy2(SRC_B, addons6 / "b.vpk")
b6 = new_bridge(addons6, root6)
b6.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
b6.settings_set({"addonlistSync": False})
state.update({"running": True, "kills": 0, "launches": 0})
r = b6.pack_switch("P", "exclusive")
check("总开关关：不重启不询问不提示",
      r.get("restarted") is False and r.get("askLaunch") is False and r.get("gameHint") is False, r)
check("总开关关：没去关游戏", state["kills"] == 0, state["kills"])

print("\nFAILS:", fails)
sys.exit(1 if fails else 0)
