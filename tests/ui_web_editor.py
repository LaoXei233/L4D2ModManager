# -*- coding: utf-8 -*-
"""端到端：编辑整合包对话框 = 模组管理页同款（大弹窗 / 列 / 筛选 / 排序 / 封面缩略图 / 统计条）。

运行：py -3 tests/ui_web_editor.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_editorapp_")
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


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_editorapp_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "a.vpk")
shutil.copy2(SRC, addons / "b.vpk")
(addons / "b.jpg").write_bytes(b"\xff\xd8\xff\xe0b")
shutil.copy2(SRC, addons / "disabled" / "d.vpk")
shutil.copy2(SRC, addons / "workshop" / "c.vpk")
inst = steam.GameInstall(root=root, addons=addons)

bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示
bridge.pack_save({"name": "测试包", "description": "", "members": ["a.vpk"], "oldName": None})

import webview  # noqa: E402

window = webview.create_window(
    "E2E editor", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1300, height=820, hidden=True,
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
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 4", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(0.8)

        # 打开编辑器
        js("openPackEditor('测试包'); 'ok'")
        wait_for("!!document.querySelector('.modal.xl')", 15)
        check("编辑器是 xwide 大弹窗", js("!!document.querySelector('.modal.xl')"))

        # 统计条 / 列 / 排序头 / 缩略图
        stats = js("document.querySelector('#edStats').innerText") or ""
        check("统计条：共/已选/已启用/已禁用/未本地化", "共 4 个模组" in stats and "已选 1" in stats, stats)
        check("表头 8 个可排序列", js("document.querySelectorAll('.editor-head [data-esort]').length") == 8,
              js("document.querySelectorAll('.editor-head [data-esort]').length"))
        rows = js("document.querySelectorAll('#edList .editor-row').length")
        check("编辑器列出 4 个模组", rows == 4, rows)
        cols = js("""(() => {
              const r = document.querySelector('#edList .editor-row');
              return ['ec-wid','ec-loc','ec-sub','ec-tags','ec-size'].every(c => r.querySelector('.' + c));
            })()""")
        check("补齐列：工坊ID/本地化/订阅/类型/大小", cols is True, cols)
        n_th = js("document.querySelectorAll('#edList img.ec-thumb-img').length")
        check("每行带封面缩略图", n_th == 4, n_th)

        # 筛选：状态=未本地化 → 只剩 1 行
        js("document.querySelector('#edddState').click(); 'ok'")
        wait_for("document.querySelectorAll('.drop-menu .drop-item').length >= 3", 10)
        js("[...document.querySelectorAll('.drop-menu .drop-item')].find(b => b.dataset.v === 'unlocalized').click(); 'ok'")
        time.sleep(0.3)
        n = js("document.querySelectorAll('#edList .editor-row').length")
        check("状态筛选 未本地化 → 1 行", n == 1, n)
        check("只剩 c.vpk", js("document.querySelectorAll('#edList input[data-ek]')[0].dataset.ek") == "c.vpk",
              js("document.querySelectorAll('#edList input[data-ek]')[0].dataset.ek"))
        # 全选当前筛选 → 勾上 c
        js("document.querySelector('#edAll').click(); 'ok'")
        time.sleep(0.3)
        check("全选当前筛选选中 c", js("document.querySelector('#edList input[data-ek]').checked") is True)
        # 清空
        js("document.querySelector('#edNone').click(); 'ok'")
        time.sleep(0.3)
        check("清空后 0 选中", js("document.querySelectorAll('#edList input[data-ek]:checked').length") == 0)

        # 搜索框
        js("const s = document.querySelector('#edSearch'); s.value = 'c.vpk'; s.dispatchEvent(new Event('input')); 'ok'")
        time.sleep(0.3)
        n = js("document.querySelectorAll('#edList .editor-row').length")
        check("搜索 c.vpk → 1 行", n == 1, n)
        js("const s = document.querySelector('#edSearch'); s.value = ''; s.dispatchEvent(new Event('input')); 'ok'")
        time.sleep(0.3)

        # 排序：点大小列头
        js("document.querySelector('.editor-head [data-esort=size]').click(); 'ok'")
        time.sleep(0.3)
        arrow = js("document.querySelector('.editor-head [data-esort=size] .arrow').innerText")
        check("点表头排序出现箭头", arrow in ("↑", "↓"), arrow)

        # 封面 object-fit = contain
        fit = js("""(() => {
              for (const sh of document.styleSheets) {
                for (const r of sh.cssRules) {
                  if (r.selectorText === '.cover img') return r.style.objectFit;
                }
              }
              return '';
            })()""")
        check("封面图 object-fit 改成 contain", fit == "contain", fit)

        # 关掉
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
print("WEB EDITOR DONE")
sys.exit(1 if fails else 0)
