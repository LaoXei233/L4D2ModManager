# -*- coding: utf-8 -*-
"""无边框标题栏 / 背景图 / 外链的 Bridge 层测试（假窗口，不弹真实窗口）。

运行：py -3 tests/test_chrome.py
"""
import os
import sys
import tempfile
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_chrome_app_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, webui  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


class FakeWindow:
    def __init__(self):
        self.x = 10
        self.y = 20
        self.width = 1200
        self.height = 800
        self.next = None
        self.calls = []

    def create_file_dialog(self, *a, **kw):
        self.calls.append(("dialog", a, kw))
        return self.next

    def minimize(self):
        self.calls.append(("min",))

    def maximize(self):
        self.calls.append(("max",))

    def restore(self):
        self.calls.append(("restore",))

    def destroy(self):
        self.calls.append(("destroy",))

    def move(self, x, y):
        self.calls.append(("move", x, y))
        self.x, self.y = x, y

    def resize(self, w, h):
        self.calls.append(("resize", w, h))
        self.width, self.height = w, h


b = Bridge()
fw = FakeWindow()
b._window = fw

# ---- 窗口控制
check("window_min", b.window_min().get("ok") is True and ("min",) in fw.calls)
r10 = b.window_toggle_max()
check("window_toggle_max → maximize", r10.get("maximized") is True and ("max",) in fw.calls, r10)
r2 = b.window_toggle_max()
check("window_toggle_max 再按 → restore", r2.get("maximized") is False and ("restore",) in fw.calls, r2)
rc = b.window_rect()
check("window_rect", rc.get("ok") and rc.get("x") == 10 and rc.get("w") == 1200, rc)
rs = b.window_set_rect(100, 200, 1500, 900)
check("window_set_rect", rs.get("ok") and fw.x == 100 and fw.width == 1500, rs)
rs2 = b.window_set_rect(100, 200, 500, 400)
check("window_set_rect 最小尺寸钳制", fw.width == 1040 and fw.height == 640, (fw.width, fw.height))
check("window_close", b.window_close().get("ok") is True and ("destroy",) in fw.calls)

# ---- 背景图：用一张真实图片（PIL 生成）
from PIL import Image  # noqa: E402

img = Image.new("RGB", (300, 200), (30, 60, 120))
src_img = Path(tempfile.mkdtemp(prefix="l4d2bh_bgsrc_")) / "wallpaper.png"
img.save(src_img)

fw.next = (str(src_img),)
r = b.background_pick()
check("background_pick ok + data uri", r.get("ok") and str(r.get("data", "")).startswith("data:image/jpeg;base64,"),
      r.get("message"))
bgfile = core.app_data_dir() / "background.jpg"
check("背景缓存文件存在", bgfile.is_file(), str(bgfile))
r = b.background_get()
check("background_get 返回 data uri", r.get("ok") and str(r.get("data", "")).startswith("data:image/jpeg;base64,"))
r = b.background_clear()
check("background_clear 删除文件", r.get("ok") and not bgfile.exists(), r.get("message"))
r = b.background_get()
check("清除后 background_get 返回空", r.get("ok") and r.get("data") == "")

# 取消对话框
fw.next = None
r = b.background_pick()
check("background_pick 取消不报错", r.get("ok") is False and r.get("cancelled") is True)

# ---- 外链
opened = []
orig_open = webui.webbrowser.open
webui.webbrowser.open = lambda u, *a, **k: opened.append(u)
try:
    r = b.open_link("https://github.com/LaoXei233")
    check("open_link https 打开浏览器", r.get("ok") and opened == ["https://github.com/LaoXei233"], opened)
    r = b.open_link("javascript:alert(1)")
    check("open_link 拒绝非 http(s)", r.get("ok") is False and len(opened) == 1, opened)
finally:
    webui.webbrowser.open = orig_open

print("FAILS:", fails)
sys.exit(1 if fails else 0)
