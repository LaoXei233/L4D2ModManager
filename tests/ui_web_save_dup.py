# -*- coding: utf-8 -*-
"""E2E 回归：本地与 addons\\workshop 存在同名模组时，保存整合包不应误弹「本地化」窗口。"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_savedup_app_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRC = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_savedup_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "dup.vpk")                       # 本地启用
shutil.copy2(SRC, addons / "workshop" / "dup.vpk")          # 同名 workshop 副本
inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示
bridge.pack_save({"name": "P", "description": "", "members": ["dup.vpk"], "oldName": None})

import webview  # noqa: E402

window = webview.create_window(
    "E2E savedup", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1200, height=800, hidden=True,
)
bridge._window = window


def js(e):
    return window.evaluate_js(e)


def wait_for(e, timeout=30.0, step=0.15):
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


def driver():
    try:
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 2", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(0.8)
        js("openPackEditor('P'); 'ok'")
        wait_for("!!document.querySelector('#edList')", 15)
        js("document.querySelector('#edDesc').value = 'changed'; 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        wait_for("S.packs.some(p => p.name === 'P' && p.description === 'changed')", 15)
        time.sleep(0.5)
        has_modal = js("!!document.querySelector('.modal-back')")
        check("保存后没有误弹本地化窗口", has_modal is False, has_modal)
        print("FAILS:", fails)
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        fails.append(f"exception: {exc}")
        print("FAILS:", fails)
    finally:
        try:
            window.destroy()
        except Exception:  # noqa: BLE001
            pass


webview.start(driver)
print("SAVEDUP DONE")
sys.exit(1 if fails else 0)
