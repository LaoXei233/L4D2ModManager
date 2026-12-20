# -*- coding: utf-8 -*-
"""端到端：无边框自绘标题栏 / 作者水印 / 背景图开关 / 整合包搜索框高度修复。

运行：py -3 tests/ui_web_chrome.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_chromeapp_")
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


TINY_PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


class TBridge(Bridge):
    opened = []
    bgdata = ""

    def open_link(self, url):
        TBridge.opened.append(url)
        return {"ok": True, "message": ""}

    def background_get(self):
        return {"ok": True, "data": TBridge.bgdata}

    def background_pick(self):
        TBridge.bgdata = TINY_PNG
        return {"ok": True, "data": TINY_PNG, "message": "已设置背景：test.png"}

    def background_clear(self):
        TBridge.bgdata = ""
        return {"ok": True, "message": "已恢复默认背景"}


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_chromeapp_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "a.vpk")
inst = steam.GameInstall(root=root, addons=addons)

bridge = TBridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示
bridge.pack_save({"name": "甲", "description": "", "members": ["a.vpk"], "oldName": None})

import webview  # noqa: E402

window = webview.create_window(
    "E2E chrome", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1300, height=820, hidden=True,
    frameless=True, easy_drag=False,
)
bridge._window = window


def js(expr):
    return window.evaluate_js(expr)


def wait_for(expr, timeout=30.0, step=0.15):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            last = js(expr)
            if last:
                return last
        except Exception as exc:  # noqa: BLE001
            last = f"ERR {type(exc).__name__}: {exc}"
        time.sleep(step)
    raise AssertionError(f"timeout waiting for {expr!r} (last={last!r})")


def driver():
    try:
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 1", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(0.8)

        # 1) 自绘标题栏
        check("标题栏存在", js("!!document.querySelector('#titlebar')"))
        check("标题栏 3 个窗口按钮",
              js("document.querySelectorAll('#titlebar .tb-btn').length") == 3,
              js("document.querySelectorAll('#titlebar .tb-btn').length"))
        check("标题栏文字", "L4D2 模组管理器" in (js("document.querySelector('#titlebar .tb-brand').innerText") or ""))

        # 2) 作者水印
        check("侧边栏底部有作者水印", js("!!document.querySelector('#authorStamp')"))
        check("作者名 Traveller.", js("document.querySelector('.author-name').innerText") == "Traveller.",
              js("document.querySelector('.author-name').innerText"))
        check("GitHub 链接", js("document.querySelector('#authorLink').getAttribute('href')") == "https://github.com/LaoXei233",
              js("document.querySelector('#authorLink').getAttribute('href')"))
        wait_for("document.querySelector('.author-avatar').complete && document.querySelector('.author-avatar').naturalWidth > 0", 15)
        check("头像图片加载成功", js("document.querySelector('.author-avatar').naturalWidth") > 0)
        js("document.querySelector('#authorLink').click(); 'ok'")
        time.sleep(0.5)
        check("点链接调 open_link", "https://github.com/LaoXei233" in TBridge.opened, TBridge.opened)

        # 3) 整合包搜索框高度修复
        js("ui.view = 'packs'; renderAll(); 'ok'")
        time.sleep(0.3)
        h = js("document.querySelector('.pack-tools .search').offsetHeight")
        check("整合包搜索框高度 = 32px", h == 32, h)

        # 4) 设置里选背景 → 应用；清除 → 恢复
        js("openSettings(); 'ok'")
        wait_for("!!document.querySelector('#bgPick')", 10)
        check("设置里有「选择图片」和「恢复默认」",
              js("!!document.querySelector('#bgPick') && !!document.querySelector('#bgClear')"))
        js("document.querySelector('#bgPick').click(); 'ok'")
        wait_for("document.querySelector('.backdrop').classList.contains('bg-image')", 10)
        check("选图后背景生效（.backdrop.bg-image）",
              js("document.querySelector('.backdrop').classList.contains('bg-image')"))
        js("document.querySelector('#bgClear').click(); 'ok'")
        wait_for("!document.querySelector('.backdrop').classList.contains('bg-image')", 10)
        check("恢复默认后去掉背景", not js("document.querySelector('.backdrop').classList.contains('bg-image')"))
        js("document.querySelectorAll('.modal [data-btn]')[0].click(); 'ok'")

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
print("WEB CHROME DONE")
sys.exit(1 if fails else 0)
