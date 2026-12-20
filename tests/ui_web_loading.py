# -*- coding: utf-8 -*-
"""E2E：全屏加载遮罩 + 封面/缩略图 spinner（1.9.2）。

运行：py -3 tests/ui_web_loading.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_loading_app_")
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


class TBridge(Bridge):
    def slow_call(self):
        time.sleep(1.2)
        return {"ok": True, "message": ""}

    def quick_call(self):
        return {"ok": True, "message": ""}


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_loading_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "a.vpk")
(addons / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"c")  # 同名封面 → hasCover=true
inst = steam.GameInstall(root=root, addons=addons)

bridge = TBridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示
bridge.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})

import webview  # noqa: E402

window = webview.create_window(
    "E2E loading", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1200, height=800, hidden=True,
)
bridge._window = window


def js(e):
    return window.evaluate_js(e)


def wait_for(e, timeout=30.0, step=0.1):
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
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 1", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(1.0)

        # 1) 遮罩节点存在、初始隐藏、带大转圈与文字
        check("遮罩节点存在", js("!!document.querySelector('#loadOverlay')") is True)
        check("初始不显示", js("document.querySelector('#loadOverlay').classList.contains('show')") is False)
        check("转圈元素存在", js("!!document.querySelector('#loadOverlay .load-spin')") is True)
        anim = js("getComputedStyle(document.querySelector('#loadOverlay .load-spin')).animationName")
        check("转圈有 spin 动画", anim == "spin", anim)
        check("遮罩铺满整窗",
              js("(() => { const r = document.querySelector('#loadOverlay').getBoundingClientRect();"
                 " return Math.round(r.width) === window.innerWidth && Math.round(r.height) === window.innerHeight; })()") is True,
              js("JSON.stringify(document.querySelector('#loadOverlay').getBoundingClientRect())"))
        check("文字默认「正在加载中…」", js("document.querySelector('#loadText').textContent") == "正在加载中…",
              js("document.querySelector('#loadText').textContent"))

        # 2) 慢操作：160ms 后出现遮罩，文字正确，结束后收起
        #    （隐藏窗口里 CSS 过渡不跑帧，测试内关掉过渡，只验证 show 类对应的最终样式）
        js("document.querySelector('#loadOverlay').style.transition = 'none'; 'ok'")
        js("window.__p = call('slow_call'); 'ok'")
        wait_for("document.querySelector('#loadOverlay').classList.contains('show')", 5)
        check("慢操作显示遮罩", js("document.querySelector('#loadOverlay').classList.contains('show')") is True)
        time.sleep(0.30)  # 等 0.16s 的淡入过渡走完再测不透明度
        op = js("parseFloat(getComputedStyle(document.querySelector('#loadOverlay')).opacity)")
        vis = js("getComputedStyle(document.querySelector('#loadOverlay')).visibility")
        check("遮罩不透明度 > 0", (op or 0) > 0, f"opacity={op} visibility={vis}")
        check("aria-hidden 更新", js("document.querySelector('#loadOverlay').getAttribute('aria-hidden')") == "false",
              js("document.querySelector('#loadOverlay').getAttribute('aria-hidden')"))
        wait_for("!document.querySelector('#loadOverlay').classList.contains('show')", 10)
        check("加载完成后遮罩收起", js("document.querySelector('#loadOverlay').classList.contains('show')") is False)
        check("收起后 aria-hidden 还原", js("document.querySelector('#loadOverlay').getAttribute('aria-hidden')") == "true")

        # 3) 快操作：延迟窗口内结束 → 不出现遮罩（不闪）
        js("window.__q = call('quick_call'); 'ok'")
        time.sleep(0.30)
        check("快操作不弹遮罩", js("document.querySelector('#loadOverlay').classList.contains('show')") is False)
        time.sleep(0.3)

        # 4) 已知 API 的文案映射存在
        check("CALL_TEXT 有 rescan", js("(typeof CALL_TEXT === 'object' && CALL_TEXT.rescan)") is not None)
        check("QUIET_CALLS 含 cover", js("QUIET_CALLS.has('cover')") is True)
        check("QUIET_CALLS 不含 rescan", js("QUIET_CALLS.has('rescan')") is False)

        # 5) 详情封面占位 = cv-loading + cv-spin（renderDetail 同步先写占位再 await 取图，同一轮 eval 里查）
        has_spin = js("(() => { ui.current = S.entries[0].id; renderDetail();"
                      " return !!document.querySelector('#detailCover .cv-loading .cv-spin'); })()")
        check("详情封面占位 spinner", has_spin is True, has_spin)
        has_text = js("(() => { ui.current = S.entries[0].id; renderDetail();"
                      " const el = document.querySelector('#detailCover .cv-loading');"
                      " return el ? el.innerText.indexOf('加载封面') >= 0 : false; })()")
        check("详情封面占位文字", has_text is True, has_text)
        wait_for("!!document.querySelector('#detailCover img')", 15)
        check("封面加载完成后图片替换占位", js("!!document.querySelector('#detailCover img')") is True)

        # 6) 编辑器缩略图占位 = ec-thumb-wrap + ec-thumb-load
        js("openPackEditor('P'); 'ok'")
        wait_for("!!document.querySelector('#edList .editor-row')", 15)
        check("缩略图 wrapper 存在", js("!!document.querySelector('#edList .ec-thumb-wrap')") is True)
        check("缩略图加载 spinner 存在", js("!!document.querySelector('#edList .ec-thumb-load')") is True)
        spin_anim = js("getComputedStyle(document.querySelector('#edList .ec-thumb-load'), '::before').animationName")
        check("缩略图 spinner 有 spin 动画", spin_anim == "spin", spin_anim)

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
print("WEB LOADING DONE")
sys.exit(1 if fails else 0)
