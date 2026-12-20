# -*- coding: utf-8 -*-
"""截一张整合包列表的实际效果图（1.9.8：每行一个复选框 = 选中，叠加 + 批量共用）。

临时可视化验证，不参与回归。运行：py -3 tests/shot_packs.py
输出：preview_packs.png
"""
import ctypes
import ctypes.wintypes
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_shotpk_app_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRCS = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
SRC_A, SRC_B, SRC_C, SRC_D = SRCS[0], SRCS[1], SRCS[2], SRCS[3]

tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_shotpk_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC_A, addons / "a.vpk")
shutil.copy2(SRC_B, addons / "disabled" / "b.vpk")
shutil.copy2(SRC_C, addons / "disabled" / "c.vpk")
shutil.copy2(SRC_D, addons / "workshop" / "d.vpk")

inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})
bridge.pack_save({"name": "人物皮肤", "description": "只换人物模型", "members": ["a.vpk"], "oldName": None})
bridge.pack_save({"name": "枪皮肤", "description": "", "members": ["b.vpk"], "oldName": None})
bridge.pack_save({"name": "地图", "description": "", "members": ["c.vpk"], "oldName": None})
bridge.pack_save({"name": "玩法改动", "description": "", "members": ["d.vpk"], "oldName": None})
bridge.pack_switch("人物皮肤", "exclusive")

import webview  # noqa: E402

TITLE = "shot-packs"
window = webview.create_window(TITLE, url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
                               js_api=bridge, width=1440, height=740, x=30, y=20, hidden=False)
bridge._window = window


def js(e):
    return window.evaluate_js(e)


def wait_for(e, timeout=30.0, step=0.1):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if js(e):
                return True
        except Exception:
            pass
        time.sleep(step)
    raise AssertionError(f"timeout waiting for {e!r}")


def driver():
    try:
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 4", 40)
        time.sleep(1.0)
        js("ui.view = 'packs'; ui.pack = '枪皮肤'; ui.overlay = ['枪皮肤', '地图']; renderAll(); 'ok'")
        time.sleep(4.0)   # 等 toast 消失
        from PIL import ImageGrab
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        rc = ctypes.wintypes.RECT()
        ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rc))
        pt = ctypes.wintypes.POINT(0, 0)
        ctypes.windll.user32.ClientToScreen(hwnd, ctypes.byref(pt))
        img = ImageGrab.grab(bbox=(pt.x, pt.y, pt.x + rc.right, pt.y + rc.bottom))
        out = ROOT / "preview_packs.png"
        img.save(out)
        print("saved", out, img.size)
    finally:
        try:
            window.destroy()
        except Exception:
            pass


webview.start(driver)
print("SHOT PACKS DONE")
