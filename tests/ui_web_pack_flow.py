# -*- coding: utf-8 -*-
"""端到端：在假 addons 夹具上跑真实 WebView2 页面，驱动「模组管理 → 加入整合包 → 勾选模组 → 保存」。

覆盖用户诉求：
1) 模组管理页选中模组 → 加入整合包（新建 / 加入已有）
2) 整合包页编辑器里勾选/取消勾选模组 → 保存后归类为一个整合包
3) 页面文案统一叫「模组」，不出现「成员」

运行：py -3 tests/ui_web_pack_flow.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP_TMP = tempfile.mkdtemp(prefix="l4d2bh_webe2e_app_")
os.environ["APPDATA"] = APP_TMP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l4d2mm import core, steam  # noqa: E402
from l4d2mm.webui import Bridge  # noqa: E402

REAL = Path(os.environ.get("L4D2_ADDONS_DIR",
                      r"D:\SteamLibrary\steamapps\common\Left 4 Dead 2\left4dead2\addons"))
SMALL = sorted(REAL.glob("*.vpk"), key=lambda p: p.stat().st_size)[:4]
assert len(SMALL) >= 4, "需要 4 个真实 vpk 做夹具"

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
    if not ok:
        fails.append(name)


# ---- fixture: 3 个本地化（2 启用 + 1 禁用）+ 1 个未本地化（workshop）
tmp = Path(tempfile.mkdtemp(prefix="l4d2bh_webe2e_fx_"))
root = tmp / "Left 4 Dead 2"
addons = root / "left4dead2" / "addons"
(addons / "disabled").mkdir(parents=True)
(addons / "workshop").mkdir(parents=True)
for i, src in enumerate(SMALL[:3]):
    d = addons if i < 2 else addons / "disabled"
    shutil.copy2(src, d / src.name)
    (d / (src.stem + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0jc")
shutil.copy2(SMALL[3], addons / "workshop" / SMALL[3].name)
(addons / "workshop" / (SMALL[3].stem + ".jpg")).write_bytes(b"\xff\xd8\xff\xe0jc")
inst = steam.GameInstall(root=root, addons=addons)

bridge = Bridge()
bridge._set_game(inst, save=False)
bridge.settings_set({"onboardingDone": True, "addonlistSync": False})  # 已有用户：跳过引导 + 关掉游戏联动提示

import webview  # noqa: E402

window = webview.create_window(
    "E2E", url=(ROOT / "l4d2mm" / "web" / "index.html").as_uri(),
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
        wait_for("typeof S !== 'undefined' && S && S.entries && S.entries.length === 4", 40)
        wait_for("!!(window.pywebview && window.pywebview.api)", 20)
        wait_for("document.querySelectorAll('#modsBody tr').length >= 4", 20)
        print("loaded entries:", js("S.entries.map(e=>e.filename).join(',')"))

        # 文案检查：整页 + 整合包页都不得出现「成员」
        check("页面无「成员」字样", js("!document.body.innerText.includes('成员')"))
        check("工具栏有「加入整合包」按钮",
              js("!!document.querySelector('#btnAddToPack') && "
                 "document.querySelector('#btnAddToPack').textContent.includes('整合包')"),
              js("document.querySelector('#btnAddToPack').textContent.trim()"))
        check("整合包页有新建入口", js("!!document.querySelector('#btnPackNew')"))

        # 1) 模组管理页：选中 2 个本地化模组 → 加入整合包（新建）
        js("ui.sel = new Set(S.entries.filter(e=>e.localized).slice(0,2).map(e=>e.id)); 'ok'")
        js("openAddToPack(); 'ok'")
        wait_for("!!document.querySelector('#atpName')", 10)
        js("document.querySelector('#atpName').value='测试整合包'; 'ok'")
        js("document.querySelector('#atpDesc').value='e2e 夹具'; 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        wait_for("S.packs.some(p=>p.name==='测试整合包')", 15)
        check("加入整合包 → 新建成功", js("S.packs.find(p=>p.name==='测试整合包').count") == 2,
              js("JSON.stringify(S.packs.map(p=>[p.name,p.count]))"))
        check("新建后没有本地化弹窗（全本地化）",
              js("!document.querySelector('.modal-back')"))

        # 2) 整合包页：编辑器里勾选第 3 个模组 → 保存
        js("ui.view='packs'; ui.pack='测试整合包'; renderShell(); openPackEditor('测试整合包'); 'ok'")
        wait_for("!!document.querySelector('#edList')", 10)
        check("编辑器列出全部模组",
              js("document.querySelectorAll('#edList .editor-row').length") == 4,
              js("document.querySelectorAll('#edList .editor-row').length"))
        check("编辑器已选中 2 个",
              js("document.querySelectorAll('#edList input[data-ek]:checked').length") == 2,
              js("document.querySelectorAll('#edList input[data-ek]:checked').length"))
        js("""(() => {
              const row = [...document.querySelectorAll('#edList .editor-row')]
                .find(r => {
                  const cb = r.querySelector('input[data-ek]');
                  return cb && !cb.checked
                    && !r.querySelector('.ec-state').textContent.includes('未本地化');
                });
              row.querySelector('input').click(); return 'ok';
            })()""")

        js("document.querySelector('.modal #edDesc').value='勾选一个后保存'; 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        wait_for("S.packs.find(p=>p.name==='测试整合包').count === 3", 15)
        check("编辑器勾选 → 保存归类为同一整合包",
              js("S.packs.filter(p=>p.name==='测试整合包').length") == 1,
              js("JSON.stringify(S.packs.map(p=>[p.name,p.count]))"))
        check("描述已更新",
              js("S.packs.find(p=>p.name==='测试整合包').description") == "勾选一个后保存")

        # 3) 选中模组 → 加入已有整合包
        js("ui.view='mods'; renderShell(); ui.sel = new Set([S.entries.find(e=>e.localized).id]); 'ok'")
        js("openAddToPack(); 'ok'")
        wait_for("!!document.querySelector('input[name=atpMode]')", 10)
        js("document.querySelector('input[name=atpMode][value=existing]').click(); 'ok'")
        wait_for("!document.querySelector('#atpExisting').classList.contains('hidden')", 10)
        js("document.querySelector('input[name=atpPack]').click(); 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        time.sleep(1.2)
        check("加入已有整合包（同模组去重后仍 3 个）",
              js("S.packs.find(p=>p.name==='测试整合包').count") == 3,
              js("JSON.stringify(S.packs.map(p=>[p.name,p.count]))"))

        # 4) 落盘：packs.json 里有该整合包
        pj = Path(APP_TMP) / "L4D2ModManager" / "packs.json"
        raw = pj.read_text(encoding="utf-8") if pj.is_file() else ""
        check("packs.json 已写盘", "测试整合包" in raw and "members" in raw, str(pj))

        # 5) 本地化对话框只保留「复制到整合包文件夹」
        js("""(() => {
              const un = S.entries.find(e => !e.localized);
              ui.view = 'mods'; renderShell();
              ui.sel = new Set([un.id]);
              return 'ok';
            })()""")
        js("openAddToPack(); 'ok'")
        wait_for("!!document.querySelector('#atpName')", 10)
        js("document.querySelector('#atpName').value='本地化测试包'; 'ok'")
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        wait_for("!!document.querySelector('.modal input[name=locmode]')", 15)
        check("本地化对话框只有 1 个选项",
              js("document.querySelectorAll('.modal input[name=locmode]').length") == 1,
              js("document.querySelectorAll('.modal input[name=locmode]').length"))
        check("唯一选项是 copy_pack",
              js("document.querySelector('.modal input[name=locmode]').value") == "copy_pack",
              js("document.querySelector('.modal input[name=locmode]').value"))
        loc_txt = js("document.querySelector('.modal .radio').innerText") or ""
        check("本地化对话框显示目标包文件夹",
              "addons\\packs\\本地化测试包\\" in loc_txt, str(loc_txt).replace("\n", " | "))
        js("document.querySelectorAll('.modal [data-btn]')[1].click(); 'ok'")
        time.sleep(1.5)
        folder = addons / "packs" / "本地化测试包"
        check("复制到整合包文件夹",
              folder.is_dir() and any(folder.glob("*.vpk")),
              [p.name for p in folder.glob("*")] if folder.is_dir() else "no folder")
        check("workshop 原文件保留", (addons / "workshop" / SMALL[3].name).is_file())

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
print("WEB E2E DONE")
sys.exit(1 if fails else 0)
