# -*- coding: utf-8 -*-
"""端到端回归：同名模组同时存在于本地与 workshop 时，整合包页应显示「已启用」而不是「未本地化」。

场景（用户实测）：整合包「噩梦整合」的成员在 addons 根里已启用、addons\\workshop 里也有同一份
（内容相同），但整合包页的模组表显示 未本地化 —— 原因是 packMemberRows 按文件名建索引时
被后写入的 workshop 条目覆盖。

运行：py -3 tests/ui_web_pack_state.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_pstate_app_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import packs, steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SRC = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[0]

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_pstate_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)

# 111111：本地已启用 + workshop 里同名同内容 → 整合包页要显示 已启用，不是 未本地化
shutil.copy2(SRC, addons / "111111.vpk")
shutil.copy2(SRC, addons / "workshop" / "111111.vpk")
# 222222：只在 workshop，但包文件夹里有副本 → 应显示 包文件夹
shutil.copy2(SRC, addons / "workshop" / "222222.vpk")
packdir = addons / "packs" / "P"
packdir.mkdir(parents=True)
shutil.copy2(SRC, packdir / "222222.vpk")
# 333333：只存在对应目录，用来确认「已禁用」状态
shutil.copy2(SRC, addons / "disabled" / "333333.vpk")

inst = steam.GameInstall(root=root, addons=addons)
bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示
bridge.pack_save({"name": "P", "description": "", "members": ["111111.vpk", "222222.vpk", "333333.vpk"],
                  "oldName": None})

import webview  # noqa: E402

window = webview.create_window(
    "E2E pack state", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
    js_api=bridge, width=1200, height=820, hidden=True,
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
        wait_for("document.querySelectorAll('#modsBody tr').length >= 4", 20)

        rows = js("""(() => {
              const p = S.packs.find(x => x.name === 'P');
              return packMemberRows(p).map(r => ({k: r.key, state: r.state, stateKey: r.stateKey, localized: r.localized}));
            })()""")
        by = {r["k"]: r for r in rows}
        check("本地已启用 + workshop 同名 → 显示已启用",
              by["111111.vpk"]["state"] == "已启用" and by["111111.vpk"]["localized"] is True,
              by.get("111111.vpk"))
        check("只在 workshop + 包文件夹有副本 → 显示包文件夹",
              by["222222.vpk"]["state"] == "包文件夹" and by["222222.vpk"]["stateKey"] == "folder",
              by.get("222222.vpk"))
        check("只在 disabled → 显示已禁用",
              by["333333.vpk"]["state"] == "已禁用" and by["333333.vpk"]["stateKey"] == "disabled",
              by.get("333333.vpk"))

        # 渲染统计：未本地化应为 0，包文件夹 1，已启用 1，已禁用 1
        js("ui.view = 'packs'; ui.pack = 'P'; renderShell(); renderPacks(); 'ok'")
        wait_for("document.querySelector('#packStats') && document.querySelector('#packStats').innerText.length > 0", 10)
        stats = js("document.querySelector('#packStats').innerText") or ""
        check("统计条 未本地化 0", "未本地化 0" in stats.replace("\n", " "), stats.replace("\n", " | "))
        check("统计条 已启用 1", "已启用 1" in stats.replace("\n", " "), stats.replace("\n", " | "))
        check("统计条 包文件夹 1", "包文件夹 1" in stats.replace("\n", " "), stats.replace("\n", " | "))

        # 整合包表格里 111111 行状态是 已启用
        row_state = js("""(() => {
              const tr = [...document.querySelectorAll('#packMembers tr')].find(t => t.dataset.key === '111111.vpk');
              return tr ? tr.querySelector('.c-state').innerText.trim() : '';
            })()""")
        check("整合包表格 111111 行显示已启用", row_state == "已启用", row_state)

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
print("WEB PACK STATE DONE")
sys.exit(1 if fails else 0)
