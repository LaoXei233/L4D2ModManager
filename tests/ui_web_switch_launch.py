# -*- coding: utf-8 -*-
"""E2E：切换整合包 / 叠加启用后的启动询问（1.9.9）。

- 游戏没跑 → 弹「启动游戏？」（启动游戏 / 先不启动 + 以后不再询问）；点「启动游戏」调 launch_game
- 勾「以后不再询问」→ 设置 askLaunchAfterSwitch=False（设置里可再打开）→ 之后不再弹
- 设置里重新打开 → 又会弹
- 游戏在跑 → 不弹询问，自动重启（restart，不弹旧提示）
运行：py -3 tests/ui_web_switch_launch.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_swl_ui_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam, webui  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRCS = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
SRC_A = SRCS[0]
SRC_B = next(p for p in SRCS if p.stat().st_size > SRC_A.stat().st_size + 1000)
fails = []


def check(name, ok, detail=""):
    d = str(detail)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + d[:240]) if d else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_swl_uifx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC_A, addons / "a.vpk")
shutil.copy2(SRC_B, addons / "b.vpk")

inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": True, "askLaunchAfterSwitch": True})
bridge.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
bridge.pack_save({"name": "Q", "description": "", "members": ["b.vpk"], "oldName": None})

# 假的游戏进程检测 / 关 / 重启 / 启动游戏（不碰真游戏）
gstate = {"running": False, "kills": 0, "launches": 0}
orig_running, orig_kill, orig_relaunch = webui._l4d2_running, webui._kill_l4d2, webui._relaunch_l4d2
webui._l4d2_running = lambda: gstate["running"]


def fake_kill(timeout=8.0):
    gstate["kills"] += 1
    if gstate["running"]:
        gstate["running"] = False
        return True
    return False


def fake_relaunch():
    gstate["launches"] += 1
    gstate["running"] = True
    return True


webui._kill_l4d2 = fake_kill
webui._relaunch_l4d2 = fake_relaunch
bridge.launch_game = lambda: (gstate.__setitem__("launches", gstate["launches"] + 1)
                              or {"ok": True, "message": "正在启动 Left 4 Dead 2"})

import webview  # noqa: E402

window = webview.create_window(
    "E2E switch launch", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1200, height=800, hidden=True,
)
bridge._window = window


def js(e):
    return window.evaluate_js(e)


def wait_for(e, timeout=30.0, step=0.12):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            last = js(e)
            if last:
                return last
        except Exception as exc:  # noqa: BLE001
            last = f"ERR {type(exc).__name__}: {exc}"
        time.sleep(step)
    raise AssertionError(f"timeout waiting for {e!r} (last={last!r})")


def modal_title():
    return js("document.querySelector('.modal-head h2') ? document.querySelector('.modal-head h2').textContent : ''")


def modal_body():
    return js("document.querySelector('.modal-body') ? document.querySelector('.modal-body').innerText : ''") or ""


def wait_ask_dialog(timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if modal_title() == ("启动游戏？"):
            return True
        time.sleep(0.1)
    raise AssertionError("没有出现「启动游戏？」弹窗 (title=" + str(modal_title()) + ")")


def driver():
    try:
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 2", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(1.0)

        # 1) 游戏没跑 → 切换 P（禁 b）→ 弹「启动游戏？」
        js("call('pack_switch', 'P', 'exclusive', null).then((r) => absorb(r)); 'ok'")
        wait_ask_dialog()
        check("弹窗标题=启动游戏？", modal_title() == "启动游戏？", modal_title())
        body = modal_body()
        check("弹窗正文提到 整合包已经换好了", "整合包已经换好了" in body, body[:80])
        check("弹窗有「以后不再询问」复选框", js("!!document.querySelector('#askLaunchNoMore')") is True)
        check("按钮=先不启动 / 启动游戏",
              js("[...document.querySelectorAll('.modal [data-btn]')].map(b => b.textContent.trim()).join('|')") == "先不启动|启动游戏",
              js("[...document.querySelectorAll('.modal [data-btn]')].map(b => b.textContent.trim()).join('|')"))
        check("切换已生效（b 禁用）", js("S.entries.some(e => e.filename === 'b.vpk' && e.enabled === false)") is True)

        # 2) 点「启动游戏」→ 调 launch_game；不勾「以后不再询问」→ 设置仍为 True
        n0 = gstate["launches"]
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        wait_for("!document.querySelector('.modal-back')", 10)
        time.sleep(0.7)
        check("点启动游戏 → 调用了 launch_game", gstate["launches"] == n0 + 1, gstate)
        check("设置仍是 askLaunchAfterSwitch=True", bridge.settings_get().get("askLaunchAfterSwitch") is True)

        # 3) 再切 Q（启 b、禁 a）→ 又弹 → 勾「以后不再询问」+「先不启动」
        js("call('pack_switch', 'Q', 'exclusive', null).then((r) => absorb(r)); 'ok'")
        wait_ask_dialog()
        js("document.querySelector('#askLaunchNoMore').click(); 'ok'")
        time.sleep(0.5)
        check("勾上后设置落盘为 False", bridge.settings_get().get("askLaunchAfterSwitch") is False,
              bridge.settings_get().get("askLaunchAfterSwitch"))
        n1 = gstate["launches"]
        js("document.querySelectorAll('.modal [data-btn]')[0].click(); 'ok'")   # 先不启动
        wait_for("!document.querySelector('.modal-back')", 10)
        time.sleep(0.4)
        check("先不启动 → 没启动游戏", gstate["launches"] == n1, gstate)

        # 4) 再切 P → 不再询问
        js("call('pack_switch', 'P', 'exclusive', null).then((r) => absorb(r)); 'ok'")
        time.sleep(1.5)
        check("设置关掉后不再弹窗", js("!!document.querySelector('.modal-back')") is False,
              modal_title())

        # 5) 设置里能看到开关（未勾），勾上 → 重新开启询问
        js("openSettings(); 'ok'")
        wait_for("!!document.querySelector('#setAskLaunchAfterSwitch')", 10)
        check("设置里有 askLaunchAfterSwitch 复选框", js("!!document.querySelector('#setAskLaunchAfterSwitch')") is True)
        check("复选框反映当前设置（未勾）", js("document.querySelector('#setAskLaunchAfterSwitch').checked") is False)
        js("document.querySelector('#setAskLaunchAfterSwitch').click(); 'ok'")
        time.sleep(0.5)
        check("勾上后设置变 true", bridge.settings_get().get("askLaunchAfterSwitch") is True,
              bridge.settings_get().get("askLaunchAfterSwitch"))
        js("document.querySelector('.modal [data-btn]').click(); 'ok'")    # 关设置
        time.sleep(0.4)

        # 6) 重新打开后：切 Q → 又会弹
        js("call('pack_switch', 'Q', 'exclusive', null).then((r) => absorb(r)); 'ok'")
        wait_ask_dialog()
        js("document.querySelectorAll('.modal [data-btn]')[0].click(); 'ok'")
        wait_for("!document.querySelector('.modal-back')", 10)
        time.sleep(0.3)
        check("设置里重新打开后又会弹询问", True)

        # 7) 游戏在跑 → 不弹询问，直接重启（kill + relaunch），不弹旧提示
        gstate.update({"running": True, "kills": 0, "launches": 0})
        js("call('pack_switch', 'P', 'exclusive', null).then((r) => absorb(r)); 'ok'")
        time.sleep(2.0)
        check("游戏在跑：不弹「启动游戏？」", modal_title() != "启动游戏？", modal_title())
        check("游戏在跑：不弹旧「游戏正在运行」", modal_title() != "游戏正在运行", modal_title())
        check("游戏在跑：kill 1 次、relaunch 1 次",
              gstate["kills"] == 1 and gstate["launches"] == 1, gstate)

        print("FAILS:", fails)
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        fails.append(f"exception: {exc}")
        print("FAILS:", fails)
    finally:
        webui._l4d2_running = orig_running
        webui._kill_l4d2 = orig_kill
        webui._relaunch_l4d2 = orig_relaunch
        try:
            window.destroy()
        except Exception:  # noqa: BLE001
            pass


webview.start(driver)
print("WEB SWITCH LAUNCH DONE")
sys.exit(1 if fails else 0)
