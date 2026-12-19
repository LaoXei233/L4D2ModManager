# -*- coding: utf-8 -*-
"""截新手引导的实际效果图（临时可视化验证，不参与回归）。

运行：py -3 tests/shot_tour.py
输出：preview_tour_1.png、preview_tour_5.png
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

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_shottour_app_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRCS = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[:3]

tmp = Path(tempfile.mkdtemp(prefix="l4d2bth_shottour_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
for i, src in enumerate(SRCS):
    shutil.copy2(src, addons / f"m{i}.vpk")
    (addons / f"m{i}.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"c")

inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.pack_save({"name": "我的整合包", "description": "", "members": ["m0.vpk"], "oldName": None})
# 不设 onboardingDone → 弹出引导

import webview  # noqa: E402

TITLE = "shot-tour"
window = webview.create_window(TITLE, url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
                               js_api=bridge, width=1280, height=820, x=60, y=50, hidden=False)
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


def grab(name):
    from PIL import ImageGrab
    hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
    rect = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    img = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom))
    out = ROOT / name
    img.save(out)
    print("saved", out, img.size)


def driver():
    try:
        wait_for("!!document.querySelector('#tourLayer')", 40)
        time.sleep(0.5)
        grab("preview_tour_1.png")
        for _ in range(4):
            js("document.querySelector('#tourNext').click(); 'ok'")
            time.sleep(0.5)
        grab("preview_tour_5.png")
        js("document.querySelector('#tourSkip').click(); 'ok'")
        time.sleep(0.2)
    finally:
        try:
            window.destroy()
        except Exception:
            pass


webview.start(driver)
print("SHOT TOUR DONE")
