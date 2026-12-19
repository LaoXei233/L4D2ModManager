# -*- coding: utf-8 -*-
"""E2E：首次启动新手引导（高亮气泡导览 5 步 + 设置里重看 + 看过不再弹）v1.9.3。

运行：py -3 tests/ui_web_tour.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_tour_app_")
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


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_tour_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "a.vpk")
(addons / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"c")
inst = steam.GameInstall(root=root, addons=addons)

bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.pack_save({"name": "P", "description": "", "members": ["a.vpk"], "oldName": None})
# 注意：这里故意不设 onboardingDone → 模拟首次启动

import webview  # noqa: E402

window = webview.create_window(
    "E2E tour", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1280, height=820, hidden=True,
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


def step_text(q):
    return js(f"document.querySelector('{q}').textContent")


def bubble_ok():
    return js("(() => { const b = document.querySelector('.tour-bubble').getBoundingClientRect();"
              " return b.left >= 0 && b.top >= 0 && b.right <= window.innerWidth && b.bottom <= window.innerHeight"
              " && b.width > 100 && b.height > 60; })()")


def spot_covers(sel):
    return js(f"(() => {{ const s = document.querySelector('.tour-spot').getBoundingClientRect();"
              f" const t = document.querySelector('{sel}').getBoundingClientRect();"
              f" const cx = s.left + s.width / 2, cy = s.top + s.height / 2;"
              f" return cx >= t.left && cx <= t.right && cy >= t.top && cy <= t.bottom; }})()")


def driver():
    try:
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 1", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        # 隐藏窗口里 CSS 过渡不跑帧 → 测试内关掉 spot 的过渡，只验证最终几何位置
        js("document.head.insertAdjacentHTML('beforeend',"
           " '<style>.tour-spot{transition:none !important}</style>'); 'ok'")

        # 1) 首次启动自动弹出（等过 700ms 延迟）
        wait_for("!!document.querySelector('#tourLayer')", 20)
        check("首次启动自动弹出引导", js("!!document.querySelector('#tourLayer')") is True)
        check("第一步文案计数", step_text('#tourKicker') == '新手引导 · 1 / 5', step_text('#tourKicker'))
        check("第一步标题", step_text('#tourTitle') == '① 确认游戏目录', step_text('#tourTitle'))
        check("步骤圆点 5 个", js("document.querySelectorAll('#tourDots .tour-dot').length") == 5)
        check("第 1 个圆点点亮", js("document.querySelectorAll('#tourDots .tour-dot')[0].classList.contains('on')") is True)
        check("上一步禁用", js("document.querySelector('#tourPrev').disabled") is True)
        check("聚光洞覆盖目标 #gamePath", spot_covers('#gamePath') is True)
        check("气泡在视口内", bubble_ok() is True)

        # 2) 下一步 → 第 2 步
        js("document.querySelector('#tourNext').click(); 'ok'")
        time.sleep(0.3)
        check("第二步标题", step_text('#tourTitle') == '② 模组列表', step_text('#tourTitle'))
        check("第二步计数", step_text('#tourKicker') == '新手引导 · 2 / 5', step_text('#tourKicker'))
        check("聚光洞覆盖目标 #modsTable", spot_covers('#modsTable') is True)
        check("上一步可用", js("document.querySelector('#tourPrev').disabled") is False)

        # 3) 下一步 → 第 3 步（本地化）
        js("document.querySelector('#tourNext').click(); 'ok'")
        time.sleep(0.25)
        check("第三步标题", step_text('#tourTitle') == '③ 本地化', step_text('#tourTitle'))
        check("聚光洞覆盖目标 #ddLoc", spot_covers('#ddLoc') is True)

        # 4) 下一步 → 第 4 步（整合包导航）
        js("document.querySelector('#tourNext').click(); 'ok'")
        time.sleep(0.25)
        check("第四步标题", step_text('#tourTitle') == '④ 整合包', step_text('#tourTitle'))

        # 5) 下一步 → 第 5 步（切到整合包页高亮「切换」）
        js("document.querySelector('#tourNext').click(); 'ok'")
        time.sleep(0.4)
        check("第五步标题", step_text('#tourTitle') == '⑤ 切换与撤销', step_text('#tourTitle'))
        check("第五步切到整合包页", js("ui.view") == 'packs', js("ui.view"))
        check("聚光洞覆盖目标 #btnPackSwitch", spot_covers('#btnPackSwitch') is True)
        check("最后一步按钮变「开始使用」", step_text('#tourNext') == '开始使用', step_text('#tourNext'))

        # 6) 完成 → 关掉引导、恢复原视图、记住已看过
        js("document.querySelector('#tourNext').click(); 'ok'")
        time.sleep(0.4)
        check("完成后引导层消失", js("!!document.querySelector('#tourLayer')") is False)
        check("完成后恢复原视图 mods", js("ui.view") == 'mods', js("ui.view"))
        check("settings.onboardingDone = true", js("S.settings.onboardingDone") is True)
        time.sleep(0.3)
        check("后端已持久化 onboardingDone", bridge.settings_get().get("onboardingDone") is True,
              bridge.settings_get().get("onboardingDone"))

        # 7) 再次调用自动弹入口 → 不再弹
        js("maybeAutoTour(); 'ok'")
        time.sleep(0.3)
        check("已看过不再自动弹", js("!!document.querySelector('#tourLayer')") is False)

        # 8) 设置里有「重新查看使用指引」→ 点了再弹
        js("openSettings(); 'ok'")
        wait_for("!!document.querySelector('#btnTourOpen')", 10)
        check("设置里有重新查看入口", js("!!document.querySelector('#btnTourOpen')") is True)
        js("document.querySelector('#btnTourOpen').click(); 'ok'")
        wait_for("!!document.querySelector('#tourLayer')", 10)
        check("重新查看后引导出现", js("!!document.querySelector('#tourLayer')") is True)
        check("重新查看从第 1 步开始", step_text('#tourTitle') == '① 确认游戏目录', step_text('#tourTitle'))
        check("设置弹窗已关闭", js("!!document.querySelector('.modal-back')") is False)

        # 9) Esc 退出
        js("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); 'ok'")
        time.sleep(0.3)
        check("Esc 退出引导", js("!!document.querySelector('#tourLayer')") is False)

        # 10) 手动 startTour + 跳过按钮
        js("startTour(); 'ok'")
        wait_for("!!document.querySelector('#tourLayer')", 5)
        js("document.querySelector('#tourSkip').click(); 'ok'")
        time.sleep(0.25)
        check("跳过按钮关掉引导", js("!!document.querySelector('#tourLayer')") is False)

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
print("WEB TOUR DONE")
sys.exit(1 if fails else 0)
