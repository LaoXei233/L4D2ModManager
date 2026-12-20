# -*- coding: utf-8 -*-
"""截一张「游戏正在运行」提示弹窗的实际效果图（临时可视化验证，不参与回归）。

用一个假的 running 标志，不依赖真的开着 L4D2。
运行：py -3 tests/shot_game_hint.py
输出：preview_game_hint.png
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

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_shotgh_app_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm import webui  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRC = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]

tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_shotgh_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "a.vpk")
(addons / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"c")
(addons.parent / "addonlist.txt").write_bytes(
    '"AddonList"\n{\n\t"a.vpk"\t\t"1"\n}\n'.encode("gb18030"))

inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True})
webui._l4d2_running = lambda: True   # 假装游戏在跑

import webview  # noqa: E402

TITLE = "shot-gamehint"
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


def driver():
    try:
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 1", 40)
        time.sleep(0.8)
        js("call('toggle', [S.entries[0].id], 'disable').then((r) => absorb(r)); 'ok'")
        wait_for("!!document.querySelector('.modal-back')", 15)
        time.sleep(0.4)
        from PIL import ImageGrab
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        rect = ctypes.wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        img = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom))
        out = ROOT / "preview_game_hint.png"
        img.save(out)
        print("saved", out, img.size)
        js("document.querySelector('.modal-back [data-btn]').click(); 'ok'")
    finally:
        try:
            window.destroy()
        except Exception:
            pass


webview.start(driver)
print("SHOT GAMEHINT DONE")
