# -*- coding: utf-8 -*-
"""无头：文件被占用（WinError 32）时自动结束 L4D2 → 重试 → 重启游戏（1.9.6）。

用 CreateFileW 占住一个 vpk 模拟 L4D2 的锁；_kill_l4d2 / _relaunch_l4d2 用假函数，
不会真去关你正在玩的游戏。
运行：py -3 tests/test_locked_auto_restart.py
"""
import ctypes
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_lock_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam, webui  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


if sys.platform != "win32":
    print("skip: windows only")
    sys.exit(0)

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateFileW.restype = ctypes.c_void_p
kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint,
                                 ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                 ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x1
OPEN_EXISTING = 3
INVALID = ctypes.c_void_p(-1).value


def lock_file(p: Path):
    h = kernel32.CreateFileW(str(p), GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING, 0, None)
    assert h and h != INVALID, f"lock failed: {ctypes.get_last_error()}"
    return h


def unlock_file(h):
    kernel32.CloseHandle(ctypes.c_void_p(h))


# 假的关游戏 / 重启游戏（不会动真游戏）；关游戏 = 放开我们的假文件锁
state = {"handle": None, "killed": 0, "launch": 0}


def fake_kill(timeout=8.0):
    state["killed"] += 1
    if state["handle"] is not None:
        unlock_file(state["handle"])
        state["handle"] = None
    return True


def fake_launch():
    state["launch"] += 1
    return True


webui._kill_l4d2 = fake_kill
webui._relaunch_l4d2 = fake_launch

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRCS = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
SRC_A = SRCS[0]
SRC_B = next(p for p in SRCS if p.stat().st_size > SRC_A.stat().st_size + 1000)


def make_fixture(prefix):
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    root = tmp / "Left 4 Dead 2"
    addons = root / "left4dead2" / "addons"
    (addons / "disabled").mkdir(parents=True)
    (addons / "workshop").mkdir(parents=True)
    return root, addons


# ------------------------------------------------ 1) toggle 禁用遇到文件占用
root, addons = make_fixture("l4d2bh_lock_toggle_")
shutil.copy2(SRC_A, addons / "a.vpk")
inst = steam.GameInstall(root=root, addons=addons)
b = Bridge()
b._set_game(inst, save=False)
b.settings_set({"onboardingDone": True, "addonlistSync": False})
st = b.bootstrap()["state"]
id_a = next(e["id"] for e in st["entries"] if e["filename"].lower() == "a.vpk")

# 先确认不加锁能禁用（基线）
# 这里直接加锁：占住根目录 a.vpk，模拟 L4D2 持着句柄
state["handle"] = lock_file(addons / "a.vpk")
r = b.toggle([id_a], "disable")
st2 = r.get("state") or b.bootstrap()["state"]
a_after = next(e for e in st2["entries"] if e["filename"].lower() == "a.vpk")
check("toggle 遇到占用会自动关游戏重试", r.get("ok") is True and a_after["enabled"] is False, r.get("message"))
check("toggle: 关了一次游戏", state["killed"] == 1, state["killed"])
check("toggle: 重启了一次游戏", state["launch"] == 1, state["launch"])
check("toggle: 消息里说明了自动重启", "自动关闭" in (r.get("message") or ""), r.get("message"))
check("toggle: 根里 a.vpk 已经移走", not (addons / "a.vpk").exists())
check("toggle: disabled/a.vpk 存在", (addons / "disabled" / "a.vpk").is_file())

# ------------------------------------------------ 2) pack_switch 独占遇到文件占用
root2, addons2 = make_fixture("l4d2bh_lock_switch_")
shutil.copy2(SRC_A, addons2 / "a.vpk")   # 包成员
shutil.copy2(SRC_B, addons2 / "b.vpk")   # 包外 → 要禁用
inst2 = steam.GameInstall(root=root2, addons=addons2)
b2 = Bridge()
b2._set_game(inst2, save=False)
b2.settings_set({"onboardingDone": True, "addonlistSync": False})
b2.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})

state["killed"] = 0
state["launch"] = 0
state["handle"] = lock_file(addons2 / "b.vpk")
r2 = b2.pack_switch("P", "exclusive", None)
check("switch 遇到占用会自动关游戏重试", r2.get("ok") is True and "自动关闭" in (r2.get("message") or ""), r2.get("message"))
check("switch: 关了一次游戏", state["killed"] == 1, state["killed"])
check("switch: 重启了一次游戏", state["launch"] == 1, state["launch"])
check("switch: 包外 b 被禁用（根里没了）", not (addons2 / "b.vpk").exists())
check("switch: disabled/b.vpk 存在", (addons2 / "disabled" / "b.vpk").is_file())
check("switch: 包成员 a 还在根", (addons2 / "a.vpk").is_file())
check("switch: 占用路径重试后 restarted=True、不再询问",
      r2.get("restarted") is True and r2.get("askLaunch") is False, r2)

# ------------------------------------------------ 3) 关不掉游戏时：回退报移动失败
root3, addons3 = make_fixture("l4d2bh_lock_fail_")
shutil.copy2(SRC_A, addons3 / "a.vpk")
inst3 = steam.GameInstall(root=root3, addons=addons3)
b3 = Bridge()
b3._set_game(inst3, save=False)
b3.settings_set({"onboardingDone": True, "addonlistSync": False})
st3 = b3.bootstrap()["state"]
id_a3 = next(e["id"] for e in st3["entries"] if e["filename"].lower() == "a.vpk")
state["handle"] = lock_file(addons3 / "a.vpk")
webui._kill_l4d2 = lambda timeout=8.0: False   # 结束游戏失败
r3 = b3.toggle([id_a3], "disable")
check("关不掉游戏时：回退为失败消息", "失败" in (r3.get("message") or "") or "已更新" not in (r3.get("message") or ""),
      r3.get("message"))
check("关不掉游戏时：a.vpk 还在根里", (addons3 / "a.vpk").is_file())
if state["handle"] is not None:
    unlock_file(state["handle"])
    state["handle"] = None
webui._kill_l4d2 = fake_kill   # 恢复假杀

# ------------------------------------------------ 4) 部分成功 + 被锁：撤销要合成一步
root4, addons4 = make_fixture("l4d2bh_lock_mix_")
shutil.copy2(SRC_B, addons4 / "b.vpk")                # 已启用、包外 → 要禁用（将被锁）
shutil.copy2(SRC_A, addons4 / "disabled" / "a.vpk")   # 已禁用、包成员 → 要启用（先成功）
inst4 = steam.GameInstall(root=root4, addons=addons4)
b4 = Bridge()
b4._set_game(inst4, save=False)
b4.settings_set({"onboardingDone": True, "addonlistSync": False})
b4.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
state["killed"] = 0
state["launch"] = 0
state["handle"] = lock_file(addons4 / "b.vpk")
r4 = b4.pack_switch("P", "exclusive", None)
check("mixed: 重试后切换成功", r4.get("ok") is True and "自动关闭" in (r4.get("message") or ""), r4.get("message"))
check("mixed: a 启用 b 禁用",
      (addons4 / "a.vpk").is_file() and not (addons4 / "b.vpk").exists())
check("mixed: 撤销栈合成一步", len(b4._undo_stack) == 1, len(b4._undo_stack))
b4.undo()
check("mixed: 一次撤销全还原",
      (addons4 / "disabled" / "a.vpk").is_file() and (addons4 / "b.vpk").is_file()
      and not (addons4 / "a.vpk").exists())

# ------------------------------------------------ 5) overlay 路径：关不掉游戏也要有提示和 state
root5, addons5 = make_fixture("l4d2bh_lock_ov_")
shutil.copy2(SRC_A, addons5 / "a.vpk")
shutil.copy2(SRC_B, addons5 / "b.vpk")
inst5 = steam.GameInstall(root=root5, addons=addons5)
b5 = Bridge()
b5._set_game(inst5, save=False)
b5.settings_set({"onboardingDone": True, "addonlistSync": False})
b5.pack_save({"name": "P1", "description": "", "members": ["a.vpk", "b.vpk"], "oldName": None})
b5.pack_save({"name": "P2", "description": "", "members": ["a.vpk"], "oldName": None})
b5.overlay_apply(["P1"])
state["handle"] = lock_file(addons5 / "b.vpk")
webui._kill_l4d2 = lambda timeout=8.0: False
r5 = b5.pack_switch("P2", "overlay")
check("overlay kill 失败：有 message", bool(r5.get("message")) and "L4D2" in (r5.get("message") or ""),
      r5.get("message"))
check("overlay kill 失败：有 state", "state" in r5)

# ------------------------------------------------ 6) toggle 混合（先成功一个、另一个被锁）：撤销记录不能丢
if state["handle"] is not None:
    unlock_file(state["handle"])
    state["handle"] = None
webui._kill_l4d2 = fake_kill
root6, addons6 = make_fixture("l4d2bh_lock_tgmix_")
shutil.copy2(SRC_A, addons6 / "disabled" / "a.vpk")    # 已禁用 → 启用（先成功）
shutil.copy2(SRC_B, addons6 / "b.vpk")                 # 已启用 → 禁用（被锁）
inst6 = steam.GameInstall(root=root6, addons=addons6)
b6 = Bridge()
b6._set_game(inst6, save=False)
b6.settings_set({"onboardingDone": True, "addonlistSync": False})
st6 = b6.bootstrap()["state"]
id_a6 = next(e["id"] for e in st6["entries"] if e["filename"].lower() == "a.vpk")
id_b6 = next(e["id"] for e in st6["entries"] if e["filename"].lower() == "b.vpk")
state["killed"] = 0
state["launch"] = 0
state["handle"] = lock_file(addons6 / "b.vpk")
r6 = b6.toggle([id_a6, id_b6], "toggle")
check("toggle mixed: 重试后成功", r6.get("ok") is True and "自动关闭" in (r6.get("message") or ""),
      r6.get("message"))
check("toggle mixed: 关游戏一次、重启一次", state["killed"] == 1 and state["launch"] == 1,
      (state["killed"], state["launch"]))
check("toggle mixed: a 启用 b 禁用",
      (addons6 / "a.vpk").is_file() and (addons6 / "disabled" / "b.vpk").is_file()
      and not (addons6 / "b.vpk").exists())
check("toggle mixed: 撤销栈合成一步", len(b6._undo_stack) == 1, len(b6._undo_stack))
b6.undo()
check("toggle mixed: 一次撤销全还原",
      (addons6 / "disabled" / "a.vpk").is_file() and (addons6 / "b.vpk").is_file()
      and not (addons6 / "a.vpk").exists())
if state["handle"] is not None:
    unlock_file(state["handle"])
    state["handle"] = None

print("\nFAILS:", fails)
sys.exit(1 if fails else 0)
