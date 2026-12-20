"""整合包 (mod packs): named member lists, switching plans, drift and archive."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from . import core
from .core import ModEntry

PACK_FORMAT = "l4d2-mod-pack"
PACK_VERSION = 1
MODE_EXCLUSIVE = "exclusive"
MODE_OVERLAY = "overlay"
VALID_MODES = (MODE_EXCLUSIVE, MODE_OVERLAY)
ARCHIVE_SUBDIR = "packs"
LOCALIZE_MODES = ("move_root", "move_disabled", "copy_root", "copy_pack")
LOCALIZE_LABELS = {
    "move_root": "移动到 addons 根目录（立刻启用）",
    "move_disabled": "移动到 addons\\disabled（保持禁用，切换时启用）",
    "copy_root": "复制到 addons 根目录（保留 workshop 原文件）",
    "copy_pack": "复制到整合包文件夹 addons\\packs\\<包名>\\（保留 workshop 原文件）",
}


def _key(name: str) -> str:
    return str(name).strip().lower()


def dedupe_members(members: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for m in members or []:
        s = str(m).strip()
        if not s:
            continue
        k = s.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
    return out


def safe_dir_name(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]+', "_", str(name)).strip(" .")
    return s or "pack"


def archive_dir_name(pack_name: str) -> str:
    """Folder name under addons\\packs\\: sanitized, with a short hash when the
    name had to be changed (so two different packs never share one folder)."""
    raw = str(pack_name).strip()
    base = safe_dir_name(raw)
    if base == raw:
        return base
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]
    return f"{base}~{digest}"


def pack_folder_path(addons_dir, pack_name) -> Path:
    """...\\addons\\packs\\<archive folder name>\\"""
    return Path(addons_dir) / ARCHIVE_SUBDIR / archive_dir_name(str(pack_name))


def folder_files(folder_dir) -> dict[str, Path]:
    """Map lowercase vpk filename -> path for vpk files in a pack folder."""
    out: dict[str, Path] = {}
    if not folder_dir:
        return out
    try:
        folder = Path(folder_dir)
        if not folder.is_dir():
            return out
        for f in folder.iterdir():
            if f.is_file() and f.suffix.lower() == ".vpk":
                out.setdefault(f.name.lower(), f)
    except OSError:
        pass
    return out


def localize_target(addons_dir, mode: str, pack_name: Optional[str] = None):
    """Return (dest_dir, copy) for a localize mode."""
    addons_dir = Path(addons_dir)
    if mode == "move_root":
        return addons_dir, False
    if mode == "move_disabled":
        return addons_dir / core.DISABLED_DIR_NAME, False
    if mode == "copy_root":
        return addons_dir, True
    if mode == "copy_pack":
        if not pack_name:
            raise ValueError("copy_pack 需要一个整合包名")
        return pack_folder_path(addons_dir, pack_name), True
    raise ValueError(f"未知的本地化方式: {mode}")


def _localized(entries: Iterable[ModEntry]) -> list[ModEntry]:
    return [e for e in entries if getattr(e, "localized", True)]


@dataclass
class Pack:
    name: str
    description: str = ""
    members: list[str] = field(default_factory=list)
    created: float = 0.0
    updated: float = 0.0
    # filename.lower() -> "local" | "workshop": 这个包遇到版本冲突时用哪一份。
    # 只有设置里「记住每个整合包的选择」打开时才会写入 / 生效。
    versions: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "members": list(self.members),
            "created": self.created,
            "updated": self.updated,
            "versions": dict(self.versions or {}),
        }

    @classmethod
    def from_dict(cls, data) -> Optional["Pack"]:
        if not isinstance(data, dict):
            return None
        name = str(data.get("name") or "").strip()
        if not name:
            return None
        try:
            created = float(data.get("created") or 0)
            updated = float(data.get("updated") or 0)
        except (TypeError, ValueError):
            created = updated = 0.0
        members = data.get("members")
        if not isinstance(members, (list, tuple)):
            members = []
        versions: dict[str, str] = {}
        raw_versions = data.get("versions")
        if isinstance(raw_versions, dict):
            for k, v in raw_versions.items():
                if str(v) in ("local", "workshop"):
                    versions[str(k).lower()] = str(v)
        return cls(
            name=name,
            description=str(data.get("description") or ""),
            members=dedupe_members(str(m) for m in members),
            created=created,
            updated=updated,
            versions=versions,
        )


class PackStore:
    """packs.json under %APPDATA%/L4D2ModManager (or an explicit path)."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else core.app_data_dir() / "packs.json"
        self.packs: list[Pack] = []
        # active_packs: ordered set of packs that are currently switched on.
        # exclusive -> exactly one entry; overlay -> one or more (check order).
        self.active_packs: list[str] = []
        self.active_pack: Optional[str] = None
        self.active_mode: Optional[str] = None
        self.active_at: float = 0.0
        self.load()

    # ------------------------------------------------------------- storage
    def load(self) -> None:
        self.packs = []
        self.active_packs = []
        self.active_pack = None
        self.active_mode = None
        self.active_at = 0.0
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for item in data.get("packs") or []:
            pack = Pack.from_dict(item)
            if pack is not None:
                self.packs.append(pack)
        am = data.get("active_mode")
        self.active_mode = am if am in VALID_MODES else None
        ap = data.get("active_pack")
        names: list[str] = []
        raw = data.get("active_packs")
        if isinstance(raw, (list, tuple)):
            for n in raw:
                p = self.get(str(n))
                if p is not None and p.name not in names:
                    names.append(p.name)
        if not names and ap:
            p = self.get(str(ap))
            if p is not None:
                names.append(p.name)
        self.active_packs = names
        self.active_pack = names[0] if names else None
        try:
            self.active_at = float(data.get("active_at") or 0)
        except (TypeError, ValueError):
            self.active_at = 0.0
        if not self.active_packs:
            self.active_mode = None
            self.active_at = 0.0

    def save(self) -> None:
        data = {
            "version": 1,
            "active_pack": self.active_pack,
            "active_packs": list(self.active_packs),
            "active_mode": self.active_mode,
            "active_at": self.active_at,
            "packs": [p.to_dict() for p in self.packs],
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self.path)
        except OSError:
            pass

    # ------------------------------------------------------------- queries
    def names(self) -> list[str]:
        return [p.name for p in self.packs]

    def get(self, name: Optional[str]) -> Optional[Pack]:
        if not name:
            return None
        key = _key(name)
        for p in self.packs:
            if _key(p.name) == key:
                return p
        return None

    def unique_name(self, base: str) -> str:
        base = str(base).strip() or "未命名整合包"
        taken = {_key(p.name) for p in self.packs}
        if _key(base) not in taken:
            return base
        i = 2
        while _key(f"{base} ({i})") in taken:
            i += 1
        return f"{base} ({i})"

    # -------------------------------------------------------------- mutate
    def upsert(self, pack: Pack, renamed_from: Optional[str] = None) -> bool:
        """Add or replace a pack. Returns False if another pack owns the name."""
        pack.name = str(pack.name).strip()
        if not pack.name:
            return False
        pack.members = dedupe_members(pack.members)
        old = self.get(renamed_from) if renamed_from else None
        same = self.get(pack.name)
        if same is not None and same is not old:
            return False
        now = time.time()
        if old is not None:
            pack.created = old.created or now
            pack.updated = now
            idx = self.packs.index(old)
            self.packs[idx] = pack
        elif same is not None:
            pack.created = same.created or now
            pack.updated = now
            self.packs[self.packs.index(same)] = pack
        else:
            pack.created = pack.created or now
            pack.updated = now
            self.packs.append(pack)
        if old is not None and self.active_packs:
            self.active_packs = [pack.name if _key(n) == _key(old.name) else n
                                 for n in self.active_packs]
            self.active_pack = self.active_packs[0] if self.active_packs else None
        self.save()
        return True

    def remove(self, name: str) -> bool:
        pack = self.get(name)
        if pack is None:
            return False
        self.packs.remove(pack)
        if self.active_packs:
            self.active_packs = [n for n in self.active_packs
                                 if _key(n) != _key(pack.name)]
        self.active_pack = self.active_packs[0] if self.active_packs else None
        if not self.active_packs:
            self.active_mode = None
            self.active_at = 0.0
        self.save()
        return True

    def set_active(self, name: Optional[str], mode: Optional[str]) -> None:
        """Single-pack activation (exclusive, or a one-pack overlay)."""
        if name is None:
            self.active_packs = []
            self.active_pack = None
            self.active_mode = None
            self.active_at = 0.0
        else:
            pack = self.get(name)
            if pack is None:
                return
            self.active_packs = [pack.name]
            self.active_pack = pack.name
            self.active_mode = mode if mode in VALID_MODES else MODE_EXCLUSIVE
            self.active_at = time.time()
        self.save()

    def set_active_many(self, names: list[str], mode: Optional[str]) -> None:
        """Activate several packs at once (overlay); order = check order."""
        resolved: list[str] = []
        for n in names or []:
            pack = self.get(n)
            if pack is not None and pack.name not in resolved:
                resolved.append(pack.name)
        if mode == MODE_EXCLUSIVE:
            resolved = resolved[:1]
        self.active_packs = resolved
        self.active_pack = resolved[0] if resolved else None
        if resolved:
            self.active_mode = mode if mode in VALID_MODES else MODE_OVERLAY
            self.active_at = time.time()
        else:
            self.active_mode = None
            self.active_at = 0.0
        self.save()


# ------------------------------------------------------------------ switch


@dataclass
class SwitchPlan:
    pack_name: str
    mode: str
    # (entry, target_enabled) pairs ready for core.move_entries()
    plans: list[tuple[ModEntry, bool]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    # vpk files in the pack's own folder that must be copied to addons root
    folder_copies: list[Path] = field(default_factory=list)
    # members that only exist as addons\workshop\*.vpk — skipped at switch time
    unlocalized: list[str] = field(default_factory=list)

    @property
    def enable_count(self) -> int:
        return (sum(1 for _e, enabled in self.plans if enabled)
                + len(self.folder_copies))

    @property
    def disable_count(self) -> int:
        return sum(1 for _e, enabled in self.plans if not enabled)

    @property
    def is_empty(self) -> bool:
        return not self.plans


def _split_names(entries: list[ModEntry]):
    by_name: dict[str, list[ModEntry]] = {}
    for e in entries:
        by_name.setdefault(e.filename.lower(), []).append(e)
    enabled = {e.filename.lower() for e in entries if e.enabled}
    disabled = {e.filename.lower() for e in entries if not e.enabled}
    return by_name, enabled, disabled


def plan_switch(
    pack: Pack, mode: str, entries: list[ModEntry], folder_dir=None
) -> SwitchPlan:
    """Plan the moves needed to switch to *pack* in the given mode.

    exclusive: pack members enabled, everything else disabled.
    overlay:   pack members enabled, everything else left as is.
    Members that only exist in addons\\workshop are skipped (reported in
    ``unlocalized``) — a pack is expected to hold localized files only.
    """
    if mode not in VALID_MODES:
        mode = MODE_EXCLUSIVE
    by_name, enabled_names, disabled_names = _split_names(_localized(entries))
    workshop_names: set[str] = {
        e.filename.lower()
        for e in entries if not getattr(e, "localized", True)
    }
    folder_map = folder_files(folder_dir)
    desired = {m.lower() for m in pack.members}
    plan = SwitchPlan(pack_name=pack.name, mode=mode)

    for n in sorted(desired):
        if n in by_name:
            if n in enabled_names:
                continue
            entry = next((e for e in by_name[n] if not e.enabled), None)
            if entry is not None:
                plan.plans.append((entry, True))
        elif n in folder_map:
            plan.folder_copies.append(folder_map[n])
        elif n in workshop_names:
            plan.unlocalized.append(n)
        else:
            plan.missing.append(n)

    if mode == MODE_EXCLUSIVE:
        for n in sorted(enabled_names - desired):
            entry = next((e for e in by_name[n] if e.enabled), None)
            if entry is None:
                continue
            if n in disabled_names:
                # disabled 里也有同名文件：大小不一样肯定不是同一份 → 冲突不动；
                # 大小一样则交给 move_entries 比 md5，内容一致就允许禁用（覆盖那份）
                dup = next((e for e in by_name[n] if not e.enabled), None)
                if dup is None or dup.size != entry.size:
                    plan.conflicts.append(n)
                    continue
            plan.plans.append((entry, False))
    return plan


# ------------------------------------------------------- multi-pack overlay


@dataclass
class OverlayPlan:
    """Plan for mixing several packs (check order = precedence)."""

    packs: list[str] = field(default_factory=list)
    # (entry, target_enabled) pairs ready for core.move_entries()
    plans: list[tuple[ModEntry, bool]] = field(default_factory=list)
    # vpk files found in a checked pack's own folder, copied to addons root
    folder_copies: list[Path] = field(default_factory=list)
    # same member listed by several checked packs — the first checked wins
    duplicates: list[str] = field(default_factory=list)
    # members that only exist in addons\workshop — skipped
    unlocalized: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    # members to disable are blocked by a same-named file in disabled
    conflicts: list[str] = field(default_factory=list)

    @property
    def enable_count(self) -> int:
        return (sum(1 for _e, enabled in self.plans if enabled)
                + len(self.folder_copies))

    @property
    def disable_count(self) -> int:
        return sum(1 for _e, enabled in self.plans if not enabled)


def plan_overlay(
    packs_list: list[Pack], entries: list[ModEntry], addons_dir=None,
    previous: list[Pack] | None = None,
) -> OverlayPlan:
    """Combine several packs in overlay mode.

    - checked packs are applied in order; a member claimed by an earlier pack
      wins (``duplicates`` reports the later ones)
    - members of ``previous`` (the overlay set that was active before) that no
      checked pack covers any more are disabled again
    - mods that belong to no pack are never touched (overlay semantics)
    """
    by_name, enabled_names, disabled_names = _split_names(_localized(entries))
    workshop_names: set[str] = {
        e.filename.lower()
        for e in entries if not getattr(e, "localized", True)
    }
    plan = OverlayPlan()
    claimed: dict[str, str] = {}

    for pack in packs_list:
        if pack.name in plan.packs:
            continue
        plan.packs.append(pack.name)
        folder_map = (folder_files(pack_folder_path(addons_dir, pack.name))
                      if addons_dir else {})
        for member in pack.members:
            k = member.lower()
            if k in claimed:
                if k not in plan.duplicates:
                    plan.duplicates.append(member)
                continue
            claimed[k] = pack.name
            if k in by_name:
                if k in enabled_names:
                    continue
                entry = next((e for e in by_name[k] if not e.enabled), None)
                if entry is not None:
                    plan.plans.append((entry, True))
            elif k in folder_map:
                plan.folder_copies.append(folder_map[k])
            elif k in workshop_names:
                plan.unlocalized.append(k)
            else:
                plan.missing.append(k)

    old_members: set[str] = set()
    for pack in previous or []:
        old_members.update(m.lower() for m in pack.members)
    for k in sorted(old_members - set(claimed)):
        if k not in by_name or k not in enabled_names:
            continue
        entry = next((e for e in by_name[k] if e.enabled), None)
        if entry is None:
            continue
        if k in disabled_names:
            # 同 disabled 里的同名副本：大小一样才可能是同内容，交给 move_entries 比 md5
            dup = next((e for e in by_name[k] if not e.enabled), None)
            if dup is None or dup.size != entry.size:
                plan.conflicts.append(k)
                continue
        plan.plans.append((entry, False))
    return plan


@dataclass
class DriftInfo:
    ok: bool
    missing: list[str] = field(default_factory=list)
    unlocalized: list[str] = field(default_factory=list)
    not_enabled: list[str] = field(default_factory=list)
    extra_enabled: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts: list[str] = []
        if self.missing:
            parts.append(f"缺失 {len(self.missing)}")
        if self.unlocalized:
            parts.append(f"未本地化 {len(self.unlocalized)}")
        if self.not_enabled:
            parts.append(f"未启用 {len(self.not_enabled)}")
        if self.extra_enabled:
            parts.append(f"包外启用 {len(self.extra_enabled)}")
        return "、".join(parts)


def _drift(members: set[str], mode: str, entries: list[ModEntry],
           folder_maps: list[dict[str, Path]]) -> DriftInfo:
    by_name, enabled_names, disabled_names = _split_names(_localized(entries))
    workshop_names = {
        e.filename.lower()
        for e in entries if not getattr(e, "localized", True)
    }
    in_folder: set[str] = set()
    for fm in folder_maps:
        in_folder.update(fm)
    unlocalized = sorted(
        n for n in members
        if n not in by_name and n not in in_folder and n in workshop_names
    )
    missing = sorted(
        n for n in members
        if n not in by_name and n not in in_folder and n not in workshop_names
    )
    not_enabled = sorted(
        n for n in members
        if (n in by_name and n not in enabled_names)
        or (n not in by_name and n in in_folder)
    )
    extra_enabled = (
        sorted(enabled_names - members) if mode == MODE_EXCLUSIVE else []
    )
    duplicates = sorted(enabled_names & disabled_names)
    ok = not (missing or unlocalized or not_enabled or extra_enabled)
    return DriftInfo(
        ok=ok,
        missing=missing,
        unlocalized=unlocalized,
        not_enabled=not_enabled,
        extra_enabled=extra_enabled,
        duplicates=duplicates,
    )


def drift_info(
    pack: Pack, mode: str, entries: list[ModEntry], folder_dir=None
) -> DriftInfo:
    """Compare the current addon state against one pack."""
    return _drift({m.lower() for m in pack.members}, mode, entries,
                  [folder_files(folder_dir)])


def drift_info_multi(
    packs_list: list[Pack], mode: str, entries: list[ModEntry], addons_dir=None
) -> DriftInfo:
    """Drift against the union of several packs (overlay mixing)."""
    members: set[str] = set()
    folder_maps: list[dict[str, Path]] = []
    for pack in packs_list:
        members.update(m.lower() for m in pack.members)
        if addons_dir:
            folder_maps.append(folder_files(pack_folder_path(addons_dir, pack.name)))
    return _drift(members, mode, entries, folder_maps)


# ------------------------------------------------------- export / import


def _pack_manifest(pack: Pack) -> dict:
    return {
        "format": PACK_FORMAT,
        "version": PACK_VERSION,
        "name": pack.name,
        "description": pack.description,
        "members": list(pack.members),
        "exported_at": time.time(),
    }


def export_pack(pack: Pack, path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_pack_manifest(pack), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def import_pack(path) -> Pack:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("members"), (list, tuple)):
        raise ValueError("不是有效的整合包定义文件（缺少 members 列表）")
    fmt = str(data.get("format") or "")
    if fmt and fmt != PACK_FORMAT:
        raise ValueError(f"不认识的整合包格式：{fmt}")
    name = str(data.get("name") or Path(path).stem).strip()
    if name.lower().endswith(".l4d2pack"):
        name = name[:-9]
    members = []
    for m in data["members"]:
        s = str(m).strip()
        if not s:
            continue
        if not s.lower().endswith(".vpk"):
            s += ".vpk"
        members.append(s)
    return Pack(
        name=name or Path(path).stem,
        description=str(data.get("description") or ""),
        members=dedupe_members(members),
    )


# --------------------------------------------------------------- archive


def _remove_archived_member(dest_dir: Path, member: str) -> None:
    """Delete one archived member (its vpk and same-stem cover images)."""
    stem = Path(member).stem.lower()
    try:
        files = [f for f in dest_dir.iterdir() if f.is_file()]
    except OSError:
        return
    for f in files:
        low = f.name.lower()
        if low == member.lower():
            victim = f
        elif f.stem.lower() == stem and f.suffix.lower() in core.IMAGE_EXTS:
            victim = f
        else:
            continue
        try:
            victim.unlink()
        except OSError:
            pass


def archive_pack(
    pack: Pack, entries: list[ModEntry], dest_dir, overwrite: bool = True,
    allow_partial: bool = False,
) -> dict:
    """Copy pack member VPKs + covers into dest_dir, plus pack_manifest.json.

    The archive is all-or-nothing: when any member cannot be found locally
    (unlocalized in addons\\workshop, or deleted), nothing is written and the
    result carries ``aborted=True`` plus the ``missing`` list — a pack is never
    archived half-way. Pass ``allow_partial=True`` for an explicit partial copy.

    With overwrite=True the folder becomes an exact snapshot of the pack: files
    of members that were removed from the pack since the last archive are
    deleted (only files this function manages: vpk / cover images / manifest).
    """
    dest_dir = Path(dest_dir)
    by_name: dict[str, ModEntry] = {}
    for e in _localized(entries):
        by_name.setdefault(e.filename.lower(), e)
    # 已经在包文件夹里的成员（例如「修复未本地化」/「本地化到包文件夹」之后的）也算有，
    # 不当作缺失 —— 归档仍然要求整个包齐全，只是不再把它们误判成缺文件。
    in_place = set(folder_files(dest_dir).keys())

    missing = [m for m in pack.members
               if m.lower() not in by_name and m.lower() not in in_place]
    if missing and not allow_partial:
        return {"dir": dest_dir, "copied": 0, "skipped": [],
                "missing": missing, "aborted": True}

    dest_dir.mkdir(parents=True, exist_ok=True)
    manifest = dest_dir / "pack_manifest.json"
    old_members: set[str] = set()
    if manifest.is_file():
        try:
            old = json.loads(manifest.read_text(encoding="utf-8"))
            old_members = {str(m).lower() for m in (old.get("members") or [])}
        except (OSError, ValueError):
            old_members = set()

    copied = 0
    skipped: list[str] = []
    written: set[str] = set()
    for member in pack.members:
        key = member.lower()
        entry = by_name.get(key)
        if entry is None:
            if key in in_place:
                # 已经在归档文件夹里 → 原地保留，它的封面也算 written（防止被当陈旧封面删掉）
                written.add(key)
                stem = Path(member).stem.lower()
                try:
                    for f in dest_dir.iterdir():
                        if (f.is_file() and f.stem.lower() == stem
                                and f.suffix.lower() in core.IMAGE_EXTS):
                            written.add(f.name.lower())
                except OSError:
                    pass
            continue
        files = [entry.path]
        files += [p for p in entry.cover_files if p.is_file()]
        for src in files:
            if not src.is_file():
                continue
            target = dest_dir / src.name
            if target.exists() and not overwrite:
                skipped.append(src.name)
                continue
            try:
                shutil.copy2(str(src), str(target))
                copied += 1
                written.add(target.name.lower())
            except OSError:
                skipped.append(src.name)

    if overwrite:
        keep = {m.lower() for m in pack.members}
        stale = set(old_members - keep)
        try:
            leftovers = [f for f in dest_dir.iterdir() if f.is_file()]
        except OSError:
            leftovers = []
        keep_stems = {Path(m).stem.lower() for m in keep}
        for f in leftovers:
            low = f.name.lower()
            if f.suffix.lower() == ".vpk" and low not in keep:
                stale.add(low)
            elif (f.stem.lower() in keep_stems and f.suffix.lower() in core.IMAGE_EXTS
                  and low not in written):
                stale.add(low)  # cover of a current member that changed name/type
        for name in sorted(stale):
            _remove_archived_member(dest_dir, name)

    try:
        manifest.write_text(
            json.dumps(_pack_manifest(pack), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass
    return {"dir": dest_dir, "copied": copied, "skipped": skipped,
            "missing": missing, "aborted": False}
