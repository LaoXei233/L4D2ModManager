# -*- coding: utf-8 -*-
"""E2E：游戏联动 1.9.4 —— 改模组文件后同步 addonlist.txt，游戏在跑时弹「游戏正在运行」提示。

用 monkeypatch 假装 L4D2 在跑 / 不在跑，不依赖真实进程。
运行：py -3 tests/ui_web_game_hint.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_gamehint_")
os.environ["APPDATA"] = APP_TMP
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import steam  # noqa: E402
from l4d2mm import webui  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                           r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRC = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_gamehint_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "a.vpk")
al = addons.parent / "addonlist.txt"
al.write_bytes('"AddonList"\n{\n\t"a.vpk"\t\t"1"\n}\n'.encode("gb18030"))

inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True})          # 不要新手引导打扰
assert bridge.settings_get().get("addonlistSync") is True

running_flag = {"v": True}
orig_running = webui._l4d2_running
webui._l4d2_running = lambda: running_flag["v"]

import webview  # noqa: E402

window = webview.create_window(
    "E2E gamehint", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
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


def modal_open():
    return bool(js("document.querySelector('.modal-back') ? "
                   "document.querySelector('.modal-head h2').textContent : ''") == '游戏正在运行')


def close_modal():
    js("document.querySelector('.modal-back [data-btn]').click(); 'ok'")
    wait_for("!document.querySelector('.modal-back')", 10)


def al_text() -> str:
    return al.read_text(encoding="gb18030")


def driver():
    try:
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 1", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(1.0)

        # 1) 游戏在跑：禁用模组 → gameHint → 弹窗
        js("call('toggle', [S.entries[0].id], 'disable').then((r) => absorb(r)); 'ok'")
        wait_for("!!document.querySelector('.modal-back')", 15)
        check("弹窗标题=游戏正在运行", modal_open() is True,
              js("document.querySelector('.modal-head h2') && document.querySelector('.modal-head h2').textContent"))
        txt = js("document.querySelector('.modal-body').innerText") or ""
        check("弹窗正文提到 附加组件", "附加组件" in txt, txt[:80])
        check("弹窗正文提到 返回（Back）", "返回（Back）" in txt, txt[:80])
        check("弹窗正文提到 已同步 addonlist.txt", "addonlist.txt" in txt, txt[:80])
        check("只有一个按钮「知道了」",
              js("document.querySelectorAll('.modal [data-btn]').length") == 1
              and "知道了" in (js("document.querySelector('.modal [data-btn]').textContent") or ""))
        close_modal()
        check("点「知道了」后弹窗关掉", js("!!document.querySelector('.modal-back')") is False)

        check("禁用后状态=禁用", js("S.entries[0].enabled") is False)
        check("禁用后花名册里没有 a.vpk", "a.vpk" not in al_text(), al_text().replace("\n", " | "))

        # 2) 重新启用 → 又会弹 + 花名册补回
        time.sleep(0.3)
        js("call('toggle', [S.entries[0].id], 'enable').then((r) => absorb(r)); 'ok'")
        wait_for("!!document.querySelector('.modal-back')", 15)
        check("启用时再次弹窗", modal_open() is True)
        close_modal()
        check("启用后状态=启用", js("S.entries[0].enabled") is True)
        check("启用后花名册补回 a.vpk=1", '"a.vpk"' in al_text() and '"1"' in al_text())

        # 3) 游戏没在跑：不同步提示（但 addonlist 仍会同步）
        time.sleep(0.3)
        running_flag["v"] = False
        js("call('toggle', [S.entries[0].id], 'disable').then((r) => absorb(r)); 'ok'")
        wait_for("S.entries[0].enabled === false", 15)
        time.sleep(0.6)
        check("游戏没跑时不弹窗", js("!!document.querySelector('.modal-back')") is False)
        check("游戏没跑时花名册照样同步（a.vpk 没了）", "a.vpk" not in al_text())

        # 4) 关掉开关：不弹窗也不写花名册
        time.sleep(0.3)
        running_flag["v"] = True
        bridge.settings_set({"addonlistSync": False})
        js("call('toggle', [S.entries[0].id], 'enable').then((r) => absorb(r)); 'ok'")
        wait_for("S.entries[0].enabled === true", 15)
        time.sleep(0.6)
        check("开关关掉后不弹窗", js("!!document.querySelector('.modal-back')") is False)
        check("开关关掉后不写花名册（仍无 a.vpk）", "a.vpk" not in al_text())

        # 5) 设置里能看到开关，并且是关掉的状态
        js("openSettings(); 'ok'")
        wait_for("!!document.querySelector('#setAddonlistSync')", 10)
        check("设置里有 addonlistSync 复选框", js("!!document.querySelector('#setAddonlistSync')") is True)
        check("复选框反映当前设置（未勾）", js("document.querySelector('#setAddonlistSync').checked") is False)
        js("document.querySelector('#setAddonlistSync').click(); 'ok'")
        time.sleep(0.5)
        check("勾上后设置变 true", bridge.settings_get().get("addonlistSync") is True,
              bridge.settings_get().get("addonlistSync"))
        js("document.querySelector('.modal [data-btn]').click(); 'ok'")
        time.sleep(0.3)

        print("FAILS:", fails)
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        fails.append(f"exception: {exc}")
        print("FAILS:", fails)
    finally:
        webui._l4d2_running = orig_running
        try:
            window.destroy()
        except Exception:  # noqa: BLE001
            pass


webview.start(driver)
print("WEB GAMEHINT DONE")
sys.exit(1 if fails else 0)
