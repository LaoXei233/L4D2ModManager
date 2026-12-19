"""Launch the Tk UI, wait for scan + fetch, screenshot the detail view, exit."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import ImageGrab  # noqa: E402

from l4d2mm.ui import App  # noqa: E402

OUT = Path(__file__).resolve().parent / "ui_smoke_detail.png"

app = App()


def grab(name):
    app.update_idletasks()
    full = ImageGrab.grab()
    scale = full.size[0] / max(1, app.winfo_screenwidth())
    x, y = app.winfo_rootx(), app.winfo_rooty()
    w, h = app.winfo_width(), app.winfo_height()
    box = (int(x * scale), int(y * scale), int((x + w) * scale), int((y + h) * scale))
    img = full.crop(box)
    img.save(Path(__file__).resolve().parent / name)
    return img.size


def select_one():
    kids = app.tree.get_children()
    print("rows", len(kids), "fetched", sum(1 for e in app.entries if e.api))
    target = None
    for iid in kids:
        e = app._iid_to_entry.get(iid)
        if e and e.workshop_id and e.api and e.api.get("preview_url"):
            target = iid
            break
    if target is None and kids:
        target = kids[0]
    if target:
        app.tree.selection_set(target)
        app.tree.see(target)
    app.after(2500, finish)


def finish():
    print("shot size", grab("ui_smoke_detail.png"))
    e = app._detail_entry
    if e:
        print("selected:", e.display_name, e.workshop_id, "cover", bool(app._cover_image))
    print("counts:", app.count_var.get())
    print("status:", app.status_var.get())
    print("geo:", app.winfo_width(), app.winfo_height(), "req:", app.winfo_reqwidth(), app.winfo_reqheight())
    app.notebook.select(2)
    app.after(800, shot_subs)


def shot_subs():
    print("subs shot size", grab("ui_smoke_subs.png"))
    print("subs rows", len(app.subs_tree.get_children()), "hint:", app.subs_hint_var.get())
    import tempfile
    from l4d2mm import packs
    tmp = tempfile.mkdtemp(prefix="l4d2mm_smoke_")
    app.pack_store = packs.PackStore(Path(tmp) / "packs.json")
    demo_members = [e.filename for e in app.entries[:2]]
    app.pack_store.upsert(packs.Pack(name="演示整合包",
                                     description="界面演示用（临时数据，不会落盘到配置）",
                                     members=demo_members))
    app._refresh_pack_views(select="演示整合包")
    app.notebook.select(1)
    app.after(700, shot_packs)


def shot_packs():
    print("packs shot size", grab("ui_smoke_packs.png"))
    print("packs rows", len(app.pack_tree.get_children()), "title:", app.pack_title_var.get())
    app.destroy()


app.after(9000, select_one)
app.mainloop()
print("UI SMOKE DONE")
