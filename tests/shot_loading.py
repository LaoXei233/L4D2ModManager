# -*- coding: utf-8 -*-
"""截一张全屏加载遮罩的实际效果图（临时可视化验证，不参与回归）。

运行：py -3 tests/shot_loading.py
输出：preview_loading.png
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

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_shot_app_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRCS = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[:3]

tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_shot_fx_"))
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

import webview  # noqa: E402

TITLE = "shot-loading"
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
        time.sleep(1.0)
        # 模拟一个耗时操作：直接让 busy 计数 +1 并带文案（会走 160ms 延迟→显示遮罩）
        js("setBusy(1, '正在刷新模组列表…'); 'ok'")
        time.sleep(0.6)
        from PIL import ImageGrab
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        rect = ctypes.wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        bbox = (rect.left, rect.top, rect.right, rect.bottom)
        img = ImageGrab.grab(bbox=bbox)
        out = ROOT / "preview_loading.png"
        img.save(out)
        print("saved", out, img.size)
        js("setBusy(-1); 'ok'")
    finally:
        try:
            window.destroy()
        except Exception:
            pass


webview.start(driver)
print("SHOT DONE")
