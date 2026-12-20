# -*- coding: utf-8 -*-
"""端到端：版本冲突（本地 vs addons\\workshop 同名不同内容）在真实 WebView2 页面上的表现。

覆盖：启动汇总弹窗、列表冲突徽章、详情对比+按钮、切换整合包时选版本、启用时选版本、设置开关。

运行：py -3 tests/ui_web_conflict_flow.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_confweb_app_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, packs, steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SMALL = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)
A = SMALL[0]
B = SMALL[1]
assert A.read_bytes() != B.read_bytes()

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_confweb_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)

A_BYTES = A.read_bytes()
NEW_BYTES = A_BYTES[:-1] + bytes([A_BYTES[-1] ^ 0x5A])     # 同大小、不同内容
(addons / "999999.vpk").write_bytes(A_BYTES)               # 本地旧版
(addons / "999999.jpg").write_bytes(b"\xff\xd8\xff\xe0old")
(addons / "workshop" / "999999.vpk").write_bytes(NEW_BYTES)  # 工坊新版
(addons / "workshop" / "999999.jpg").write_bytes(b"\xff\xd8\xff\xe0new")
# 相同内容 → 不算冲突
(addons / "888888.vpk").write_bytes(A_BYTES)
(addons / "workshop" / "888888.vpk").write_bytes(A_BYTES)
# 普通本地模组
(addons / "777777.vpk").write_bytes(A_BYTES)

inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示
bridge.pack_save({"name": "冲突测试包", "description": "", "members": ["999999.vpk", "777777.vpk"],
                  "oldName": None})

import webview  # noqa: E402

window = webview.create_window(
    "E2E conflicts", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1280, height=820, hidden=True,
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
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length === 5", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        time.sleep(1.0)

        # 1) 启动汇总弹窗
        wait_for("!!document.querySelector('.modal')", 15)
        title = js("document.querySelector('.modal h2').textContent") or ""
        check("启动后弹版本冲突汇总窗", "版本冲突" in title, title)
        check("汇总窗列出 1 个冲突", js("document.querySelectorAll('.modal .cf-row').length") == 1,
              js("document.querySelectorAll('.modal .cf-row').length"))
        js("document.querySelectorAll('.modal [data-btn]')[0].click(); 'ok'")

        # 2) 列表徽章（本地行 + workshop 行，共 2 个）
        wait_for("!document.querySelector('.modal-back')", 10)
        n_badge = js("document.querySelectorAll('#modsBody .badge.conflict').length")
        check("列表里冲突两行都有「冲突」徽章", n_badge == 2, n_badge)
        n_conf = js("S.conflicts.length")
        check("state.conflicts == 1", n_conf == 1, n_conf)

        # 3) 详情：冲突对比块 + 两个按钮
        js("ui.current = S.entries.find(e=>e.filename==='999999.vpk' && e.location==='enabled').id; renderDetail(); 'ok'")
        wait_for("!!document.querySelector('.conflict-box')", 10)
        check("详情有冲突对比块", js("!!document.querySelector('.conflict-box')"))
        check("详情有两个选择按钮",
              js("document.querySelectorAll('.conflict-box [data-cact]').length") == 2,
              js("document.querySelectorAll('.conflict-box [data-cact]').length"))

        # 4) 切换整合包：弹窗里出现冲突单选，选工坊版本
        js("doSwitch('冲突测试包'); 'ok'")
        wait_for("!!document.querySelector('.modal .cf-pick')", 15)
        check("切换弹窗列出冲突选择", js("document.querySelectorAll('.modal .cf-pick').length") == 1,
              js("document.querySelectorAll('.modal .cf-pick').length"))
        js("document.querySelector('.modal .cf-pick input[value=workshop]').click(); 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        time.sleep(3.0)
        check("选工坊版本 → 根里变成新内容", (addons / "999999.vpk").read_bytes() == NEW_BYTES,
              len((addons / "999999.vpk").read_bytes()))
        check("旧版挪到 disabled 保留",
              (addons / "disabled" / "999999.vpk").is_file()
              and (addons / "disabled" / "999999.vpk").read_bytes() == A_BYTES)
        check("切换后冲突仍在（旧版 vs 工坊）",
              js("S.conflicts.length >= 1 && S.conflicts[0].localLocation === 'disabled'"),
              js("JSON.stringify(S.conflicts.map(c=>[c.key,c.localLocation]))"))

        # 5) 启用冲突模组：先弹选择
        js("""(() => {
              ui.sel = new Set([S.entries.find(e=>e.filename==='999999.vpk' && e.location==='disabled').id]);
              toggleSelected('enable'); return 'ok';
            })()""")
        wait_for("!!document.querySelector('.modal .cf-pick')", 15)
        check("启用冲突模组前弹选择窗", js("document.querySelectorAll('.modal .cf-pick').length") == 1)
        js("document.querySelector('.modal .cf-pick input[value=local]').click(); 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        time.sleep(3.0)
        check("选本地版本 → 根里回到旧内容", (addons / "999999.vpk").read_bytes() == A_BYTES,
              len((addons / "999999.vpk").read_bytes()))

        # 6) 设置开关
        js("openSettings(); 'ok'")
        wait_for("!!document.querySelector('#setConflictRemember')", 10)
        check("设置里冲突记住开关存在", js("!!document.querySelector('#setConflictRemember')"))
        check("默认不记住", js("document.querySelector('#setConflictRemember').checked") is False)
        js("document.querySelector('#setConflictRemember').click(); 'ok'")
        time.sleep(0.8)
        check("点开关 → conflictRemember=true", js("S.settings.conflictRemember") is True)
        js("document.querySelectorAll('.modal [data-btn]')[0].click(); 'ok'")

        # 7) 详情按钮直接用工坊版本
        js("ui.current = S.entries.find(e=>e.filename==='999999.vpk' && e.location==='enabled').id; renderDetail(); 'ok'")
        wait_for("!!document.querySelector('.conflict-box [data-cact=workshop]')", 10)
        js("document.querySelector('.conflict-box [data-cact=workshop]').click(); 'ok'")
        time.sleep(3.0)
        check("详情按钮用工坊版本生效", (addons / "999999.vpk").read_bytes() == NEW_BYTES,
              len((addons / "999999.vpk").read_bytes()))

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
print("WEB CONFLICT E2E DONE")
sys.exit(1 if fails else 0)
