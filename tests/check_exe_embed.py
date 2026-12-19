# -*- coding: utf-8 -*-
"""确认 dist\\L4D2ModManager.exe 里内嵌的前端资源与源码一致（构建物是否最新）。"""
import hashlib
import pathlib
import sys

from PyInstaller.archive.readers import CArchiveReader

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXE = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "L4D2ModManager.exe"
if not EXE.is_file():
    print("no exe:", EXE)
    sys.exit(2)

arch = CArchiveReader(str(EXE))
toc = list(arch.toc)
print("toc entries:", len(toc))

names = [n for n in toc if n.replace("\\", "/").startswith("l4d2mm/web/")]
print("embedded web entries:", names)
bad = 0
for n in names:
    rel = n.replace("\\", "/")
    src = ROOT / rel
    if not src.is_file():
        print("MISSING in source:", rel)
        continue
    data = arch.extract(n)
    same = data == src.read_bytes()
    print(f"{'OK  ' if same else 'DIFF'} {rel} {len(data)}B "
          f"{hashlib.sha256(data).hexdigest()[:10]} vs {hashlib.sha256(src.read_bytes()).hexdigest()[:10]}")
    if not same:
        bad += 1
    for word in ("成员", "加入整合包", "包内模组"):
        print(f"     {word}: {data.count(word.encode('utf-8'))}")

# 顺便检查 pyz 里的 python 源码是不是最新（只比 webui 模块的字节码大小）
try:
    from PyInstaller.archive.readers import ZlibArchiveReader
    import tempfile

    pyz = arch.extract("PYZ.pyz")
    with tempfile.NamedTemporaryFile(suffix=".pyz", delete=False) as fh:
        fh.write(pyz)
        p = fh.name
    z = ZlibArchiveReader(p)
    names2 = list(z.toc)
    print("pyz entries:", len(names2), "has l4d2mm.webui:",
          any("webui" in str(x) for x in names2))
    # 抽查 python 侧最新文案是否进包（webui.pack_save 的成功消息）
    code = z.extract("l4d2mm.webui")
    strings = []

    def _walk(obj):
        if isinstance(obj, str):
            strings.append(obj)
        elif hasattr(obj, "co_consts"):
            for c in obj.co_consts:
                _walk(c)

    _walk(code)
    print("has new pack_save message:", "已保存整合包「" in strings)
    print("has 成员 in webui module:", any("成员" in s for s in strings))
except Exception as exc:  # noqa: BLE001
    print("pyz check skipped:", type(exc).__name__, exc)

sys.exit(1 if bad else 0)
