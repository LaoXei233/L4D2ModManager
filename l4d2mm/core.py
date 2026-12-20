"""Core logic: config, addon scanning, cover matching, enable/disable moves."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import vpk

APP_NAME = "L4D2 模组管理器"
APP_VERSION = "1.9.9"
DISABLED_DIR_NAME = "disabled"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp"}
COVER_SUFFIXES = (".jpg", ".png", ".gif")

CONTENT_FLAGS = {
    "addoncontent_campaign": "战役",
    "addoncontent_map": "地图",
    "addoncontent_survival": "生存",
    "addoncontent_scavenge": "清道夫",
    "addoncontent_versus": "对抗",
    "addoncontent_survivor": "角色",
    "addoncontent_skin": "皮肤",
    "addoncontent_bossinfected": "特感",
    "addoncontent_commoninfected": "普感",
    "addoncontent_music": "音乐",
    "addoncontent_sound": "音效",
    "addoncontent_script": "脚本",
    "addoncontent_weapon": "武器",
    "addoncontent_prop": "道具",
    "addoncontent_game": "模式",
}


# ------------------------------------------------------------------ paths


def app_data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    d = Path(base) / "L4D2ModManager"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = app_data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Config:
    """Tiny JSON config stored under %APPDATA%/L4D2ModManager."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else app_data_dir() / "config.json"
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.data = data
        except (OSError, ValueError):
            self.data = {}

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    @property
    def l4d2_root(self) -> Optional[str]:
        v = self.data.get("l4d2_root")
        return str(v) if v else None

    def set_l4d2_root(self, root: Optional[str]) -> None:
        if root:
            self.data["l4d2_root"] = str(root)
        else:
            self.data.pop("l4d2_root", None)
        self.save()


# ---------------------------------------------------------------- helpers


def human_size(n: int) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def clean_bbcode(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"\[/?(?:b|i|u|s|url|img|h[1-6]|list|\*|quote|code|pre|spoiler|hr|left|right|center)(?:=[^\]]*)?\]",
                  "", text, flags=re.I)
    return text.replace("\r\n", "\n").strip()


def guess_workshop_id(filename: str, addon: dict) -> Optional[str]:
    stem = Path(filename).stem
    if stem.isdigit():
        return stem
    for key, value in addon.items():
        if key.startswith("addonurl") and isinstance(value, str):
            if "steamcommunity.com" not in value and "steampowered.com" not in value:
                continue
            m = re.search(r"[?&]id=(\d+)", value)
            if m:
                return m.group(1)
    return None


# --------------------------------------------------------------- covers


def _split_trailing_num(stem_lower: str) -> tuple[str, Optional[str]]:
    m = re.match(r"^(.*?)\s*\((\d+)\)$", stem_lower)
    if m:
        return m.group(1).strip(), m.group(2)
    return stem_lower.strip(), None


def build_cover_map(
    vpk_files: list[Path], image_files: list[Path]
) -> dict[Path, list[Path]]:
    """Map vpk -> cover images: exact same-stem first, then conservative fuzzy.

    Fuzzy rule: image stem starts with the vpk stem (or its base without a
    trailing number suffix) and, when the vpk has a number suffix, the image
    ends with the same suffix. Ambiguous candidates pick the shortest stem.
    """
    by_stem: dict[str, list[Path]] = {}
    for img in image_files:
        by_stem.setdefault(img.stem.lower(), []).append(img)

    result: dict[Path, list[Path]] = {}
    used: set[Path] = set()
    for v in vpk_files:
        exact = by_stem.get(v.stem.lower())
        if exact:
            result[v] = list(exact)
            used.update(exact)

    unmatched = [i for i in image_files if i not in used]
    for strict in (True, False):
        for v in vpk_files:
            if v in result:
                continue
            base, suffix = _split_trailing_num(v.stem.lower())
            cands: list[Path] = []
            for img in unmatched:
                il = img.stem.lower()
                if not il.startswith(base):
                    continue
                if suffix is not None:
                    _, img_suffix = _split_trailing_num(il)
                    if img_suffix != suffix:
                        continue
                cands.append(img)
            if len(cands) == 1:
                result[v] = [cands[0]]
                unmatched.remove(cands[0])
            elif len(cands) > 1 and not strict:
                cands.sort(key=lambda p: len(p.stem))
                result[v] = [cands[0]]
                unmatched.remove(cands[0])
    return result


# ---------------------------------------------------------------- entries


@dataclass
class ModEntry:
    path: Path
    enabled: bool
    size: int
    filename: str
    stem: str
    workshop_id: Optional[str] = None
    addon: dict = field(default_factory=dict)
    entries_count: int = 0
    has_cover_in_vpk: bool = False
    cover_files: list[Path] = field(default_factory=list)
    addonlist_state: Optional[str] = None
    error: str = ""
    api: Optional[dict] = None
    sub_accounts: list[str] = field(default_factory=list)
    location: str = "enabled"  # "enabled" | "disabled" | "workshop"

    # ---- display helpers
    @property
    def addon_title(self) -> str:
        return str(self.addon.get("addontitle") or "").strip()

    @property
    def display_name(self) -> str:
        if self.api and str(self.api.get("title") or "").strip():
            return str(self.api["title"]).strip()
        return self.addon_title or self.stem

    @property
    def display_author(self) -> str:
        author = str(self.addon.get("addonauthor") or "").strip()
        if author:
            return author
        if self.api:
            return str(self.api.get("creator") or "")
        return ""

    @property
    def version(self) -> str:
        return str(self.addon.get("addonversion") or "").strip()

    @property
    def tagline(self) -> str:
        return str(self.addon.get("addontagline") or "").strip()

    @property
    def description(self) -> str:
        desc = ""
        if self.api:
            desc = clean_bbcode(str(self.api.get("description") or ""))
        if not desc:
            desc = str(self.addon.get("addondescription") or "").strip()
        return desc

    @property
    def content_tags(self) -> list[str]:
        tags: list[str] = []
        for key, label in CONTENT_FLAGS.items():
            if str(self.addon.get(key, "")).strip() in ("1", "true", "True"):
                tags.append(label)
        if self.api and self.api.get("tags"):
            for t in self.api["tags"]:
                t = str(t).strip()
                if t and t not in tags:
                    tags.append(t)
        if not tags:
            low = self.filename.lower()
            if low.startswith("map-"):
                tags.append("地图")
            elif low.startswith("script") or "script" in low:
                tags.append("脚本")
            elif low.startswith("weapon"):
                tags.append("武器")
            elif "infected" in low:
                tags.append("特感")
        return tags

    @property
    def kind(self) -> str:
        return "workshop" if self.workshop_id else "local"

    @property
    def localized(self) -> bool:
        """True for addons root / addons\\disabled; False for addons\\workshop."""
        return self.location != "workshop"

    @property
    def display_tags(self) -> str:
        return " / ".join(self.content_tags[:4])


@dataclass
class ScanResult:
    entries: list[ModEntry]
    unmanaged_dirs: list[tuple[str, int]]


def read_addonlist(path: Path) -> dict[str, str]:
    """Read left4dead2/addonlist.txt (GBK) as {filename_lower: '0'/'1'}."""
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    text = raw.decode("gb18030", errors="replace")
    out: dict[str, str] = {}
    for m in re.finditer(r'^\s*"([^"]+\.vpk)"\s+"([01])"\s*$', text, re.M):
        out[m.group(1).lower()] = m.group(2)
    return out


_ADDONLIST_VPK_RE = re.compile(r'^(\s*)"([^"]+\.vpk)"(\s+)"([01])"\s*$', re.I)


def sync_addonlist(addons_dir: Path) -> dict:
    """把 left4dead2/addonlist.txt 同步成 addons 根目录里的 VPK 列表（游戏的花名册）。

    规则照游戏引擎自己刷新时的做法（ReconcileAddonListFile）：
    - addons 根目录里的 *.vpk：花名册里保证有一行，值为 "1"
    - 花名册里是 .vpk、但文件已不在根目录的条目：删掉
    - 带路径的条目（workshop\\xxx.vpk 这类）和其它条目：不动
    写盘前把原文件备份为 addonlist.txt.bak；内容没变就不写盘。
    返回 {"changed": bool, "added": [...], "removed": [...], "enabled": [...]}。
    """
    addons_dir = Path(addons_dir)
    al_path = addons_dir.parent / "addonlist.txt"
    result: dict = {"changed": False, "added": [], "removed": [], "enabled": []}
    try:
        root = {
            p.name.lower(): p.name
            for p in addons_dir.iterdir()
            if p.is_file() and p.suffix.lower() == ".vpk"
        }
    except OSError:
        return result
    existed = al_path.is_file()
    if existed:
        try:
            raw = al_path.read_bytes()
        except OSError:
            return result
        text = raw.decode("gb18030", errors="replace")
        eol = "\r\n" if "\r\n" in text else "\n"
    else:
        if not root:
            return result
        text = '"AddonList"\n{\n}\n'
        eol = "\n"

    out: list[str] = []
    seen: set[str] = set()
    for ln in text.splitlines():
        m = _ADDONLIST_VPK_RE.match(ln)
        if not m:
            out.append(ln)
            continue
        name = m.group(2)
        low = name.lower()
        if "\\" in name or "/" in name:
            out.append(ln)
            continue
        if low in root:
            seen.add(low)
            if m.group(4) == "1":
                out.append(ln)
            else:
                out.append(f'{m.group(1)}"{name}"{m.group(3)}"1"')
                result["enabled"].append(name)
        else:
            result["removed"].append(name)

    missing = [root[k] for k in sorted(root) if k not in seen]
    if missing:
        add_lines = [f'\t"{name}"\t\t"1"' for name in missing]
        close = None
        for i in range(len(out) - 1, -1, -1):
            if out[i].strip() == "}":
                close = i
                break
        if close is None:
            # 没有收尾的 }（空文件 / 被截断）：保留已有条目（含 workshop 路径条目，
            # 以及见到的根 VPK 行），把缺的外壳补齐后再追加，别写出残缺文件
            header_idx = next((i for i, ln in enumerate(out)
                               if ln.strip().lower() == '"addonlist"'), None)
            if header_idx is None:
                out[0:0] = ['"AddonList"', '{']
            elif not any(ln.strip() == "{" for ln in out):
                out.insert(header_idx + 1, '{')
            out.extend(add_lines)
            out.append('}')
        else:
            out[close:close] = add_lines
        result["added"] = missing

    if not (result["added"] or result["removed"] or result["enabled"]):
        return result
    result["changed"] = True
    try:
        if existed:
            shutil.copyfile(str(al_path), str(al_path) + ".bak")
    except OSError:
        pass
    data = (eol.join(out) + eol).encode("gb18030", errors="replace")
    tmp_path = al_path.with_name(al_path.name + ".tmp")
    try:
        tmp_path.write_bytes(data)
        os.replace(str(tmp_path), str(al_path))
    except OSError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        result["changed"] = False
    return result


def _parse_one(path: Path) -> tuple[Optional[vpk.VpkSummary], str]:
    try:
        return vpk.read_vpk_summary(path), ""
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def scan_addons(addons_dir: Path, workers: int = 8) -> ScanResult:
    addons_dir = Path(addons_dir)
    if not addons_dir.is_dir():
        return ScanResult([], [])

    root_vpks = sorted(
        p for p in addons_dir.iterdir() if p.is_file() and p.suffix.lower() == ".vpk"
    )
    root_imgs = [
        p for p in addons_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    ]
    disabled_dir = addons_dir / DISABLED_DIR_NAME
    disabled_vpks = (
        sorted(
            p for p in disabled_dir.iterdir()
            if p.is_file() and p.suffix.lower() == ".vpk"
        )
        if disabled_dir.is_dir()
        else []
    )
    disabled_imgs = (
        [
            p for p in disabled_dir.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS
        ]
        if disabled_dir.is_dir()
        else []
    )

    workshop_dir = addons_dir / "workshop"
    workshop_vpks = (
        sorted(
            p for p in workshop_dir.iterdir()
            if p.is_file() and p.suffix.lower() == ".vpk"
        )
        if workshop_dir.is_dir()
        else []
    )
    workshop_imgs = (
        [
            p for p in workshop_dir.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS
        ]
        if workshop_dir.is_dir()
        else []
    )

    root_map = build_cover_map(root_vpks, root_imgs)
    disabled_map = build_cover_map(disabled_vpks, disabled_imgs)
    workshop_map = build_cover_map(workshop_vpks, workshop_imgs)
    addonlist = read_addonlist(addons_dir.parent / "addonlist.txt")

    jobs: list[tuple[Path, bool, dict[Path, list[Path]], str]] = []
    for p in root_vpks:
        jobs.append((p, True, root_map, "enabled"))
    for p in disabled_vpks:
        jobs.append((p, False, disabled_map, "disabled"))
    for p in workshop_vpks:
        jobs.append((p, False, workshop_map, "workshop"))

    paths = [j[0] for j in jobs]
    summaries: list[tuple[Optional[vpk.VpkSummary], str]] = []
    if paths:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            summaries = list(pool.map(_parse_one, paths))

    entries: list[ModEntry] = []
    for (path, enabled, cover_map, location), (summary, err) in zip(jobs, summaries):
        addon: dict = {}
        entries_count = 0
        has_cover = False
        if summary is not None:
            addon = summary.addoninfo
            entries_count = summary.entries_count
            has_cover = summary.has_cover
        wid = guess_workshop_id(path.name, addon)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        entries.append(
            ModEntry(
                path=path,
                enabled=enabled,
                size=size,
                filename=path.name,
                stem=path.stem,
                workshop_id=wid,
                addon=addon,
                entries_count=entries_count,
                has_cover_in_vpk=has_cover,
                cover_files=list(cover_map.get(path, [])),
                addonlist_state=addonlist.get(path.name.lower()),
                error=err,
                location=location,
            )
        )

    unmanaged: list[tuple[str, int]] = []
    for d in sorted(addons_dir.iterdir()):
        if not d.is_dir():
            continue
        if d.name in (DISABLED_DIR_NAME, "workshop", "packs"):
            continue
        try:
            n = sum(1 for x in d.iterdir() if x.is_file() and x.suffix.lower() == ".vpk")
        except OSError:
            continue
        unmanaged.append((d.name, n))

    entries.sort(key=lambda e: e.display_name.casefold())
    return ScanResult(entries, unmanaged)


# ----------------------------------------------------------- move on/off


@dataclass
class MoveResult:
    entry: ModEntry
    ok: bool
    message: str = ""
    locked: bool = False   # 文件被别的进程（L4D2）占着 → WinError 32/33


def _is_lock_error(exc: BaseException) -> bool:
    """是不是「文件被别的进程占用」类错误（Windows WinError 32/33）。"""
    if getattr(exc, "winerror", None) in (32, 33):
        return True
    return isinstance(exc, PermissionError) and "另一个程序" in str(exc)


def _check_target_state(entry: ModEntry, enable: bool, addons_dir: Path) -> Optional[str]:
    if not getattr(entry, "localized", True):
        return "未本地化：请先本地化再启用/禁用"
    if enable and entry.enabled:
        return "已经是启用状态"
    if not enable and not entry.enabled:
        return "已经是禁用状态"
    if not entry.path.is_file():
        return "文件不存在"
    return None


def _same_file_content(a: Path, b: Path) -> bool:
    """两个文件是否同一份内容（先比大小，再比 md5）。"""
    try:
        sa = a.stat()
        sb = b.stat()
    except OSError:
        return False
    if sa.st_size != sb.st_size:
        return False
    if sa.st_size == 0:
        return True
    try:
        return file_md5(a) == file_md5(b)
    except OSError:
        return False


def move_entries(
    plans: list[tuple[ModEntry, bool]], addons_dir: Path
) -> tuple[list[MoveResult], list[tuple[Path, Path]]]:
    """Move (vpk + covers) for each (entry, target_enabled) plan.

    Returns per-entry results and an undo operation = list of (old, new) moves.
    目标位置已有同名文件时：内容一样（同大小同 md5）就直接覆盖过去，算成功；
    内容不一样才算冲突。
    """
    addons_dir = Path(addons_dir)
    results: list[MoveResult] = []
    undo: list[tuple[Path, Path]] = []

    for entry, enable in plans:
        problem = _check_target_state(entry, enable, addons_dir)
        if problem:
            results.append(MoveResult(entry, False, problem))
            continue
        src_dir = entry.path.parent
        dst_dir = addons_dir if enable else addons_dir / DISABLED_DIR_NAME
        files = [entry.path]
        for img in entry.cover_files:
            try:
                if img.is_file() and img.parent == src_dir:
                    files.append(img)
            except OSError:
                continue
        conflicts = []
        for f in files:
            t = dst_dir / f.name
            if t.exists() and not (t.is_file() and _same_file_content(f, t)):
                conflicts.append(f.name)
        if conflicts:
            results.append(
                MoveResult(entry, False, "目标位置已存在：" + "、".join(conflicts))
            )
            continue
        done: list[tuple[Path, Path]] = []
        try:
            dst_dir.mkdir(parents=True, exist_ok=True)
            for f in files:
                target = dst_dir / f.name
                if target.exists():
                    os.replace(str(f), str(target))   # 同名同内容：直接替换
                else:
                    shutil.move(str(f), str(target))
                done.append((f, target))
            undo.extend(done)
            results.append(MoveResult(entry, True, ""))
        except Exception as exc:  # noqa: BLE001
            for old, new in reversed(done):
                try:
                    shutil.move(str(new), str(old))
                except Exception:  # noqa: BLE001
                    pass
            results.append(MoveResult(entry, False, f"移动失败：{exc}",
                                      locked=_is_lock_error(exc)))
    return results, undo


def undo_moves(moves: list[tuple[Path, Path]]) -> list[str]:
    """Undo a move operation (new -> old). Returns error strings."""
    errors: list[str] = []
    for old, new in reversed(moves):
        if not new.exists():
            errors.append(f"找不到 {new.name}")
            continue
        if old.exists():
            errors.append(f"原位置已有 {old.name}")
            continue
        try:
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(new), str(old))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{old.name}: {exc}")
    return errors


# ------------------------------------------------------- localize (workshop)


def localize_entries(
    entries: list[ModEntry], addons_dir: Path, dest_dir: Path, copy: bool = False
) -> tuple[list[MoveResult], list[tuple[Path, Path]], list[Path]]:
    """Localize workshop entries: move/copy their VPK + covers into addons.

    Returns (results, undo_moves, undo_copies). undo_copies lists files that
    were newly created by a copy, so undo can delete them.
    """
    dest_dir = Path(dest_dir)
    results: list[MoveResult] = []
    undo_moves: list[tuple[Path, Path]] = []
    undo_copies: list[Path] = []

    for entry in entries:
        if getattr(entry, "localized", True):
            results.append(MoveResult(entry, False, "已经是本地化模组"))
            continue
        src_dir = entry.path.parent
        files = [entry.path]
        for img in entry.cover_files:
            try:
                if img.is_file() and img.parent == src_dir:
                    files.append(img)
            except OSError:
                continue
        if not entry.path.is_file():
            results.append(MoveResult(entry, False, "文件不存在"))
            continue
        conflicts = [f.name for f in files if (dest_dir / f.name).exists()]
        if conflicts:
            results.append(
                MoveResult(entry, False, "目标位置已存在：" + "、".join(conflicts))
            )
            continue
        made: list[Path] = []
        moved: list[tuple[Path, Path]] = []
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            for f in files:
                target = dest_dir / f.name
                if copy:
                    shutil.copy2(str(f), str(target))
                    made.append(target)
                else:
                    shutil.move(str(f), str(target))
                    moved.append((f, target))
            if copy:
                undo_copies.extend(made)
            else:
                undo_moves.extend(moved)
            results.append(MoveResult(entry, True, ""))
        except Exception as exc:  # noqa: BLE001
            for old, new in reversed(moved):
                try:
                    shutil.move(str(new), str(old))
                except Exception:  # noqa: BLE001
                    pass
            for target in made:
                try:
                    if target.exists():
                        target.unlink()
                except OSError:
                    pass
            results.append(MoveResult(entry, False, f"本地化失败：{exc}",
                                      locked=_is_lock_error(exc)))
    return results, undo_moves, undo_copies


# ------------------------------------------------------------ cover cache


def _cover_key(entry: ModEntry) -> str:
    raw = f"{entry.path}|{entry.size}".encode("utf-8", "replace")
    return hashlib.sha1(raw).hexdigest()[:16]


def cached_embedded_cover(entry: ModEntry, cdir: Path) -> Optional[Path]:
    base = Path(cdir) / "covers" / _cover_key(entry)
    for suffix in COVER_SUFFIXES:
        p = base.with_suffix(suffix)
        try:
            if p.is_file() and p.stat().st_size > 0:
                return p
        except OSError:
            continue
    return None


def ensure_embedded_cover(entry: ModEntry, cdir: Path) -> Optional[Path]:
    cached = cached_embedded_cover(entry, cdir)
    if cached:
        return cached
    if not entry.has_cover_in_vpk:
        return None
    base = Path(cdir) / "covers" / _cover_key(entry)
    try:
        return vpk.extract_embedded_cover(entry.path, base.with_suffix(".jpg"))
    except Exception:  # noqa: BLE001
        return None


def thumbnail_path(wid: str, cdir: Path) -> Path:
    d = Path(cdir) / "thumbs"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{wid}.jpg"


def download_thumbnail(url: str, wid: str, cdir: Path, timeout: int = 20) -> Optional[Path]:
    target = thumbnail_path(wid, cdir)
    try:
        if target.is_file() and target.stat().st_size > 0:
            return target
    except OSError:
        pass
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "L4D2ModManager/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(8 * 1024 * 1024)
        if not data:
            return None
        target.write_bytes(data)
        return target
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------- version conflicts


def file_md5(path, chunk_size: int = 1 << 20) -> str:
    """MD5 of a file, used to tell 'same content' from 'different version'."""
    h = hashlib.md5()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def unique_path(dest_dir: Path, name: str) -> Path:
    """dest_dir/name, or name~2, name~3 ... when that name is already taken."""
    dest_dir = Path(dest_dir)
    target = dest_dir / name
    if not target.exists():
        return target
    stem, suffix = Path(name).stem, Path(name).suffix
    i = 2
    while True:
        cand = dest_dir / f"{stem}~{i}{suffix}"
        if not cand.exists():
            return cand
        i += 1


def conflict_record(local: ModEntry, ws: ModEntry, reason: str,
                    local_md5: str = "", ws_md5: str = "") -> dict:
    def mtime(p: Path) -> int:
        try:
            return int(p.stat().st_mtime)
        except OSError:
            return 0

    return {
        "key": local.filename.lower(),
        "filename": local.filename,
        "name": local.display_name or ws.display_name,
        "wid": ws.workshop_id or local.workshop_id or "",
        "reason": reason,
        "localPath": str(local.path),
        "workshopPath": str(ws.path),
        "localLocation": local.location,
        "localSize": local.size,
        "workshopSize": ws.size,
        "localMtime": mtime(local.path),
        "workshopMtime": mtime(ws.path),
        "localMd5": local_md5,
        "workshopMd5": ws_md5,
        "localVersion": local.version,
        "workshopVersion": ws.version,
    }


def detect_conflicts(entries, fingerprint=None) -> list[dict]:
    """Find mods present both locally (addons root / disabled) and in
    addons\\workshop with different content.

    Matching is by vpk filename (case-insensitive), the same way pack members
    are matched. Identical content (same size + MD5) is not a conflict.
    ``fingerprint`` is an optional cached MD5 callback (path -> hex digest).
    """
    fp = fingerprint or (lambda p: file_md5(p))
    locals_by_name: dict[str, list[ModEntry]] = {}
    for e in entries:
        if e.localized:
            locals_by_name.setdefault(e.filename.lower(), []).append(e)

    out: list[dict] = []
    for w in entries:
        if w.localized:
            continue
        for local in locals_by_name.get(w.filename.lower(), []):
            try:
                local_size = local.path.stat().st_size
                ws_size = w.path.stat().st_size
            except OSError:
                continue
            if local_size != ws_size:
                out.append(conflict_record(local, w, "size"))
                continue
            try:
                local_md5 = fp(local.path)
                ws_md5 = fp(w.path)
            except OSError:
                continue
            if local_md5 != ws_md5:
                out.append(conflict_record(local, w, "content", local_md5, ws_md5))
    out.sort(key=lambda c: (c["filename"].lower(), c["localPath"]))
    return out
