# -*- coding: utf-8 -*-
"""端到端：整合包列表的状态列 / 搜索 / 行内改名 / 右键菜单 / 批量操作 / 修复。

运行：py -3 tests/ui_web_pack_list.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_pkl_app_")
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


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_pkl_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
shutil.copy2(SRC, addons / "a.vpk")
shutil.copy2(SRC, addons / "disabled" / "d.vpk")
shutil.copy2(SRC, addons / "workshop" / "c.vpk")
inst = steam.GameInstall(root=root, addons=addons)

bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示
bridge.pack_save({"name": "甲", "description": "", "members": ["a.vpk"], "oldName": None})
bridge.pack_save({"name": "乙", "description": "", "members": ["c.vpk"], "oldName": None})
bridge.pack_save({"name": "丙", "description": "", "members": ["d.vpk"], "oldName": None})
bridge.pack_switch("甲", "exclusive")

import webview  # noqa: E402

window = webview.create_window(
    "E2E pack list", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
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
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length >= 3", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(1.0)

        # 1) 状态列
        rows = js("""(() => [...document.querySelectorAll('#packList .pack-row')].map((r) => ({
              name: r.dataset.pack,
              state: (r.querySelector('.pstate') || {}).innerText || '',
            })))()""")
        by = {r["name"]: r["state"] for r in rows}
        check("整合包列表有状态列（3 行）", len(rows) == 3, rows)
        check("甲 显示 已启用（独占）", "已启用（独占）" in by.get("甲", ""), by.get("甲"))
        check("乙 显示 未启用", "未启用" in by.get("乙", ""), by.get("乙"))

        # 2) 搜索框
        js("const q = document.querySelector('#packQ'); q.value = '甲'; q.dispatchEvent(new Event('input')); 'ok'")
        n = js("document.querySelectorAll('#packList .pack-row').length")
        check("搜索「甲」→ 1 行", n == 1, n)
        js("const q = document.querySelector('#packQ'); q.value = ''; q.dispatchEvent(new Event('input')); 'ok'")
        n = js("document.querySelectorAll('#packList .pack-row').length")
        check("清空搜索 → 3 行", n == 3, n)

        # 3) 行内改名（双击名字）
        js("""(() => {
              const row = [...document.querySelectorAll('#packList .pack-row')].find(r => r.dataset.pack === '乙');
              row.querySelector('.pname').dispatchEvent(new MouseEvent('dblclick', {bubbles: true}));
              return 'ok';
            })()""")
        wait_for("!!document.querySelector('#packList input.prename')", 10)
        js("""const inp = document.querySelector('#packList input.prename');
              inp.value = '乙X';
              inp.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); 'ok'""")
        wait_for("S.packs.some(p => p.name === '乙X')", 15)
        check("行内改名 乙→乙X", js("S.packs.some(p => p.name === '乙X')"))

        # 4) 右键菜单
        js("""(() => {
              const row = [...document.querySelectorAll('#packList .pack-row')].find(r => r.dataset.pack === '甲');
              row.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, clientX: 120, clientY: 120}));
              return 'ok';
            })()""")
        wait_for("!!document.querySelector('.ctx-menu')", 10)
        n_items = js("document.querySelectorAll('.ctx-menu .ctx-item').length")
        check("右键菜单有 10 项", n_items == 10, n_items)
        js("document.body.click(); 'ok'")

        # 5) 唯一复选框 = 选中（叠加启用 + 批量操作共用）→ 批量条 → 批量菜单 → 批量改描述
        n_cb = js("(() => [...document.querySelectorAll('#packList .pack-row')].map(r => r.querySelectorAll('input[type=checkbox]').length))()")
        check("每行只有一个复选框（叠加 + 批量共用）", all(x == 1 for x in n_cb), n_cb)
        js("""(() => {
              const cb = [...document.querySelectorAll('#packList input[data-pick]')]
                .find(c => c.dataset.pick === '甲');
              cb.click(); return 'ok';
            })()""")
        time.sleep(0.3)
        js("""(() => {
              const cb = [...document.querySelectorAll('#packList input[data-pick]')]
                .find(c => c.dataset.pick === '乙X');
              cb.click(); return 'ok';
            })()""")
        time.sleep(0.3)
        check("勾选同时进叠加集（ui.overlay 2 个）", js("ui.overlay.length") == 2, js("ui.overlay"))
        check("批量条出现且已选 2 个",
              js("!document.querySelector('#packBulkBar').classList.contains('hidden')")
              and "已选 2" in (js("document.querySelector('#packBulkCount').innerText") or ""),
              js("document.querySelector('#packBulkCount') && document.querySelector('#packBulkCount').innerText"))
        js("document.querySelector('#btnPackBulk').click(); 'ok'")
        wait_for("document.querySelectorAll('.drop-menu .drop-item').length === 9", 10)
        check("批量菜单 9 项", js("document.querySelectorAll('.drop-menu .drop-item').length") == 9)
        js("[...document.querySelectorAll('.drop-menu .drop-item')].find(b => b.dataset.v === 'desc').click(); 'ok'")
        wait_for("!!document.querySelector('#bdDesc')", 10)
        js("document.querySelector('#bdDesc').value = '批量描述测试'; 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        wait_for("S.packs.filter(p => p.description === '批量描述测试').length >= 2", 15)
        check("批量改描述生效",
              js("S.packs.filter(p => p.description === '批量描述测试').length") >= 2)

        # 6) 修复（未本地化 → 复制到包文件夹）
        js("doRepair('乙X'); 'ok'")
        wait_for("!!document.querySelector('.modal')", 10)
        title = js("document.querySelector('.modal h2') ? document.querySelector('.modal h2').innerText : ''")
        check("修复弹窗标题", "修复" in (title or ""), title)
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")  # 修复未本地化
        time.sleep(1.5)
        dest = addons / "packs" / "乙X" / "c.vpk"
        check("修复未本地化 → 复制进包文件夹", dest.is_file(), str(dest))
        check("workshop 原文件仍在", (addons / "workshop" / "c.vpk").is_file())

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
print("WEB PACK LIST DONE")
sys.exit(1 if fails else 0)
