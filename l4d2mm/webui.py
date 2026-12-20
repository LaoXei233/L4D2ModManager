"""WebView2 UI backend for the L4D2 mod manager.

The whole interface lives in ``l4d2mm/web`` (HTML/CSS/SVG, no external assets).
This module exposes a small JSON API to the page (``window.pywebview.api``)
and keeps the same behaviour as the legacy tkinter UI:

- scan ``addons`` / ``disabled`` / ``workshop``
- enable / disable (move vpk + cover), undo
- localize workshop mods (move / copy to addons, disabled or pack folder)
- packs: create / edit / delete / import / export / archive / switch
- multi-pack overlay, drift status
- Steam subscription list + workshop metadata cache
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Optional

from . import core, packs, steam
from .core import ModEntry

APP_TITLE = "L4D2 模组管理器"


def _l4d2_pids() -> list[int]:
    """正在运行的 Left 4 Dead 2（left4dead2.exe）进程 PID 列表。非 Windows 返回空。"""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

        snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        invalid = ctypes.c_void_p(-1).value
        if not snap or snap == invalid:
            return []
        pids: list[int] = []
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.lower() == "left4dead2.exe":
                    pids.append(int(entry.th32ProcessID))
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snap)
        return pids
    except Exception:  # noqa: BLE001
        return []


def _l4d2_running() -> bool:
    """Left 4 Dead 2（left4dead2.exe）是否正在运行。"""
    return bool(_l4d2_pids())


def _kill_l4d2(timeout: float = 8.0) -> bool:
    """结束 left4dead2.exe（文件被占用时自动关游戏用）。返回是否真的结束了。"""
    if not _l4d2_pids():
        return False
    if sys.platform == "win32":
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(["taskkill", "/F", "/IM", "left4dead2.exe"],
                           capture_output=True, timeout=15, creationflags=flags)
        except Exception:  # noqa: BLE001
            pass
    import time
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not _l4d2_pids():
            return True
        time.sleep(0.2)
    return not _l4d2_pids()


def _relaunch_l4d2() -> bool:
    """改完文件后用 Steam 的链接重新启动 Left 4 Dead 2。"""
    try:
        os.startfile("steam://rungameid/550")  # type: ignore[attr-defined]
        return True
    except Exception:  # noqa: BLE001
        return False


UI_DEFAULTS = {
    "theme": "system",      # system | light | dark
    "glass": 0.72,          # 0.35 .. 1.0  panel opacity
    "blur": 18,             # px, 0 .. 40
    "density": "standard",  # standard | compact
    # 版本冲突：默认每次都提醒；打开后按整合包记住「本地 / 工坊」的选择。
    "conflictRemember": False,
    # 新手引导：看过一次（或点过「跳过」）就记 True，下次启动不再自动弹。
    "onboardingDone": False,
    # 游戏联动：改模组文件后同步 addonlist.txt（花名册）；游戏在跑时弹提示。
    "addonlistSync": True,
    # 切换整合包 / 叠加启用成功后：游戏没在运行时，询问要不要现在启动游戏
    "askLaunchAfterSwitch": True,
}


def _web_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = Path(base) / "l4d2mm" / "web"
        if p.is_dir():
            return p
        p = Path(base) / "web"
        if p.is_dir():
            return p
    return Path(__file__).resolve().parent / "web"


def _entry_id(e: ModEntry) -> str:
    return hashlib.sha1(str(e.path).encode("utf-8")).hexdigest()[:16]


def _plan_summary(plan) -> dict:
    """SwitchPlan / OverlayPlan -> plain dict for the page."""
    return {
        "packs": list(getattr(plan, "packs", []) or []),
        "pack": getattr(plan, "pack_name", ""),
        "enable": int(plan.enable_count),
        "disable": int(plan.disable_count),
        "folderCopies": [Path(p).name for p in plan.folder_copies],
        "duplicates": list(getattr(plan, "duplicates", []) or []),
        "unlocalized": list(plan.unlocalized),
        "missing": list(plan.missing),
        "conflicts": list(plan.conflicts),
    }


class Bridge:
    """Thread-safe backend exposed to the page as ``window.pywebview.api``."""

    def __init__(self):
        self._window = None
        self._cfg = core.Config()
        self._pack_store = packs.PackStore()
        self._cache = steam.WorkshopCache(core.app_data_dir() / "workshop_cache.json")
        self._cache_dir = core.cache_dir()
        self._steam_dirs = steam.find_steam_dirs()
        self._install: Optional[steam.GameInstall] = None
        self._addons_dir: Optional[Path] = None
        self._entries: list[ModEntry] = []
        self._unmanaged: list[tuple[str, int]] = []
        self._sub_accounts: list[steam.AccountSubs] = []
        self._sub_ids: set[str] = set()
        self._id_accounts: dict[str, list[str]] = {}
        self._undo_stack: list[dict] = []
        self._by_id: dict[str, ModEntry] = {}
        # 版本冲突：本地（根/disabled）与 addons\workshop 同名但内容不同的模组
        self._conflicts: list[dict] = []
        self._conflict_ids: set[str] = set()
        # MD5 缓存：(path|size|mtime_ns) -> md5，落盘到 %APPDATA%
        self._fp_cache: dict[str, str] = {}
        self._fp_dirty = False
        self._load_hash_cache()
        self._lock = threading.RLock()
        self._init_game()

    # ------------------------------------------------------------ lifecycle
    def _init_game(self):
        inst = None
        if self._cfg.l4d2_root:
            inst = steam.normalize_game_path(self._cfg.l4d2_root)
        if inst is None:
            cands = steam.detect_l4d2(self._steam_dirs)

            def vpk_count(i: steam.GameInstall) -> int:
                try:
                    return sum(1 for x in i.addons.iterdir() if x.suffix.lower() == ".vpk")
                except OSError:
                    return 0

            if cands:
                inst = max(cands, key=vpk_count)
        if inst is not None:
            self._set_game(inst, save=True)

    def _set_game(self, inst: steam.GameInstall, save: bool = False):
        self._install = inst
        self._addons_dir = inst.addons
        try:
            self._addons_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if save:
            self._cfg.set_l4d2_root(str(inst.root))
        self._load_subs()
        self._rescan()

    def _load_subs(self):
        try:
            self._sub_accounts = steam.load_subscriptions(self._steam_dirs)
        except Exception:  # noqa: BLE001
            self._sub_accounts = []
        self._sub_ids = set()
        self._id_accounts = {}
        for acc in self._sub_accounts:
            for pid in acc.items:
                self._sub_ids.add(pid)
                self._id_accounts.setdefault(pid, []).append(acc.label)

    # ------------------------------------------------------- conflict hashes
    def _hash_cache_path(self) -> Path:
        return core.app_data_dir() / "content_hash_cache.json"

    def _load_hash_cache(self) -> None:
        try:
            raw = json.loads(self._hash_cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(raw, dict):
            self._fp_cache = {str(k): str(v) for k, v in raw.items() if v}

    def _save_hash_cache(self) -> None:
        if not self._fp_dirty:
            return
        try:
            path = self._hash_cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._fp_cache, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
            self._fp_dirty = False
        except OSError:
            pass

    def _fingerprint(self, path) -> str:
        """Cached MD5 of a vpk: key = path|size|mtime_ns, so a changed file re-hashes."""
        p = Path(path)
        try:
            st = p.stat()
        except OSError:
            return ""
        key = f"{p}|{st.st_size}|{st.st_mtime_ns}"
        got = self._fp_cache.get(key)
        if got is None:
            try:
                got = core.file_md5(p)
            except OSError:
                return ""
            self._fp_cache[key] = got
            self._fp_dirty = True
        return got

    def _refresh_conflicts(self) -> None:
        self._conflicts = []
        self._conflict_ids = set()
        if not self._addons_dir:
            return
        try:
            raw = core.detect_conflicts(self._entries, self._fingerprint)
        except Exception:  # noqa: BLE001 — 冲突检测失败不能拖垮扫描
            raw = []
        ids = {str(e.path): _entry_id(e) for e in self._entries}
        for c in raw:
            c["localId"] = ids.get(c["localPath"], "")
            c["workshopId"] = ids.get(c["workshopPath"], "")
            self._conflict_ids.add(c["localId"])
            self._conflict_ids.add(c["workshopId"])
        self._conflicts = raw
        self._save_hash_cache()

    def _rescan(self) -> str:
        if not self._addons_dir or not Path(self._addons_dir).is_dir():
            self._entries = []
            self._unmanaged = []
            self._by_id = {}
            self._conflicts = []
            self._conflict_ids = set()
            return "未检测到游戏目录"
        result = core.scan_addons(self._addons_dir)
        self._entries = result.entries
        self._unmanaged = result.unmanaged_dirs
        self._attach_api()
        self._by_id = {_entry_id(e): e for e in self._entries}
        self._refresh_conflicts()
        return f"已载入 {len(self._entries)} 个模组"

    def _addons_sig(self) -> str:
        """addons 根目录 VPK 的指纹（名字+大小+mtime），判断操作有没有动到游戏会读的东西。"""
        if not self._addons_dir:
            return ""
        try:
            items = sorted(
                (p.name, p.stat().st_size, p.stat().st_mtime_ns)
                for p in Path(self._addons_dir).iterdir()
                if p.is_file() and p.suffix.lower() == ".vpk"
            )
        except OSError:
            return ""
        return hashlib.sha1(json.dumps(items, ensure_ascii=False).encode("utf-8")).hexdigest()

    def _game_hint(self, before_sig: str) -> bool:
        """文件操作收尾：按开关同步 addonlist.txt（花名册）；返回是否要弹「游戏正在运行」提示。

        只有「真的改了游戏会读的东西」（addons 根目录有变 / addonlist 被改写）且
        left4dead2.exe 正在运行，才返回 True。
        """
        if not self._addons_dir:
            return False
        if not self.settings_get().get("addonlistSync", True):
            return False
        try:
            sync_changed = bool(core.sync_addonlist(Path(self._addons_dir)).get("changed"))
        except Exception:  # noqa: BLE001
            sync_changed = False
        touched = sync_changed or (self._addons_sig() != before_sig)
        return bool(touched and _l4d2_running())

    def _switch_effects(self, before_sig: str) -> dict:
        """切换整合包 / 叠加启用成功后的游戏联动。

        只有真的改了文件（addons 根目录签名变了 / addonlist 被改写）才：
        - 游戏在跑 → 结束 left4dead2.exe → 用 Steam 重新启动（重启了就不再弹旧提示）
        - 游戏没在跑 → askLaunch=True（前端弹「要现在启动游戏吗？」，设置 askLaunchAfterSwitch 可关）
        - 关不掉游戏 → 退回旧的「游戏正在运行」提示（gameHint=True）
        「游戏联动」总开关（ui.addonlistSync）关掉时什么都不做。
        """
        out = {"gameHint": False, "askLaunch": False, "restarted": False, "restartFailed": False}
        if not self._addons_dir:
            return out
        s = self.settings_get()
        if not s.get("addonlistSync", True):
            return out
        touched = self._addons_sig() != before_sig
        try:
            sync_changed = bool(core.sync_addonlist(Path(self._addons_dir)).get("changed"))
        except Exception:  # noqa: BLE001
            sync_changed = False
        if not (touched or sync_changed):
            return out
        ask = bool(s.get("askLaunchAfterSwitch", True))
        if _l4d2_running():
            if not _kill_l4d2():
                out["gameHint"] = True      # 关不掉：退回「回游戏 → 附加组件 → 返回」提示
                return out
            if _relaunch_l4d2():
                out["restarted"] = True
            else:
                out["restartFailed"] = True
                out["askLaunch"] = ask
            return out
        out["askLaunch"] = ask
        return out

    def _retry_after_locked(self, retry, undo_base: int = 0):
        """文件被 L4D2 占用（WinError 32/33）时：结束游戏 → 重来一次 → 重新启动游戏。

        retry 是无参函数，重新调一次同一个操作；undo_base 是操作开始前的撤销栈长度，
        用来把「第一次成功的部分 + 重试这次」合并成一步撤销。结束游戏失败返回 None。
        """
        if not _kill_l4d2():
            return None
        self._rescan()
        out = retry()
        extra = len(self._undo_stack) - undo_base
        if extra >= 2:
            moves: list = []
            copies: list = []
            for op in self._undo_stack[undo_base:]:
                moves.extend(op.get("moves") or [])
                copies.extend(op.get("copies") or [])
            del self._undo_stack[undo_base:]
            self._undo_stack.append({"moves": moves, "copies": copies})
        if _relaunch_l4d2():
            tail = "（L4D2 开着占用文件：已自动关闭，改完后已重新启动游戏）"
            if isinstance(out, dict):
                out["restarted"] = True
                out["restartFailed"] = False
                out["askLaunch"] = False
                out["gameHint"] = False
        else:
            tail = "（L4D2 开着占用文件：已自动关闭，改完后重启游戏失败，请手动开）"
            if isinstance(out, dict):
                out["restarted"] = False
                out["restartFailed"] = True
        if isinstance(out, dict):
            out["message"] = (out.get("message") or "") + tail
        return out

    def _attach_api(self):
        for e in self._entries:
            e.api = self._cache.get(e.workshop_id) if e.workshop_id else None

    def _entry(self, eid) -> Optional[ModEntry]:
        return self._by_id.get(str(eid))

    # -------------------------------------------------------------- snapshot
    def _entry_dict(self, e: ModEntry, pack_map: dict[str, list[str]]) -> dict:
        return {
            "id": _entry_id(e),
            "filename": e.filename,
            "name": e.display_name,
            "addonTitle": e.addon_title or "",
            "author": e.display_author or "",
            "version": e.version or "",
            "tags": e.content_tags[:6],
            "tagsAll": e.content_tags,
            "description": e.description or "",
            "localized": e.localized,
            "conflict": _entry_id(e) in self._conflict_ids,
            "enabled": e.enabled,
            "location": e.location,
            "size": e.size,
            "sizeText": core.human_size(e.size),
            "wid": e.workshop_id or "",
            "subscribed": bool(e.workshop_id and e.workshop_id in self._sub_ids),
            "accounts": self._id_accounts.get(e.workshop_id or "", []),
            "packs": pack_map.get(e.filename.lower(), []),
            "error": e.error or "",
            "entriesCount": e.entries_count,
            "hasCover": bool(e.cover_files) or e.has_cover_in_vpk or bool((e.api or {}).get("preview_url")),
            "coverUrl": str((e.api or {}).get("preview_url") or ""),
            "addonlist": e.addonlist_state or "",
        }

    def _subs_rows(self) -> list[dict]:
        rows: dict[str, dict] = {}
        for acc in self._sub_accounts:
            for pid, meta in acc.items.items():
                rec = rows.setdefault(pid, {"time": 0, "accounts": []})
                try:
                    t = int(meta.get("time_subscribed") or 0)
                except (TypeError, ValueError):
                    t = 0
                if t > rec["time"]:
                    rec["time"] = t
                if acc.label not in rec["accounts"]:
                    rec["accounts"].append(acc.label)
        by_wid: dict[str, list[ModEntry]] = {}
        for e in self._entries:
            if e.workshop_id:
                by_wid.setdefault(e.workshop_id, []).append(e)
        out = []
        for pid, rec in rows.items():
            es = by_wid.get(pid, [])
            loc = [e for e in es if e.localized]
            if any(e.enabled for e in loc):
                status = "已启用"
            elif loc:
                status = "已禁用"
            elif es:
                status = "未本地化"
            else:
                status = "未安装"
            title = es[0].display_name if es else ""
            if not title:
                d = self._cache.get(pid) or {}
                title = str(d.get("title") or "")
            cached = self._cache.get(pid) or {}
            author = es[0].display_author if es and es[0].display_author else ""
            if not author:
                author = str(cached.get("creator") or "")
            desc = es[0].description if es and es[0].description else ""
            if not desc:
                desc = core.clean_bbcode(str(cached.get("description") or ""))
            tags = [str(t) for t in (es[0].content_tags if es else []) if str(t).strip()]
            if not tags:
                tags = [str(t) for t in (cached.get("tags") or []) if str(t).strip()]
            size = es[0].size if es else 0
            out.append({
                "wid": pid,
                "title": title or "（无标题）",
                "status": status,
                "time": rec["time"],
                "timeText": self._fmt_time(rec["time"]),
                "accounts": rec["accounts"],
                "author": author,
                "description": desc[:1200],
                "tags": tags[:8],
                "size": size,
                "sizeText": core.human_size(size) if size else str(cached.get("file_size") or "—"),
                "installed": bool(es),
                "entryId": _entry_id(es[0]) if es else "",
            })
        out.sort(key=lambda r: (-r["time"], r["wid"]))
        return out

    @staticmethod
    def _fmt_time(t: int) -> str:
        if not t:
            return "—"
        import time as _t
        try:
            return _t.strftime("%Y-%m-%d", _t.localtime(t))
        except (OSError, ValueError):
            return "—"

    def _pack_dict(self, p) -> dict:
        folder: list[str] = []
        if self._addons_dir:
            folder = sorted(packs.folder_files(
                packs.pack_folder_path(self._addons_dir, p.name)).keys())
        return {"name": p.name, "description": p.description,
                "members": list(p.members), "count": len(p.members),
                "folder": folder, "dirName": packs.archive_dir_name(p.name),
                "versions": dict(p.versions or {})}

    def _pack_health(self, p) -> dict:
        """整合包状态（左侧列表状态列用）：是否生效、是否偏离、模组分布、冲突数。"""
        mem = {m.lower() for m in p.members}
        by_name: dict[str, list[ModEntry]] = {}
        ws_names: set[str] = set()
        for e in self._entries:
            k = e.filename.lower()
            if k not in mem:
                continue
            if e.localized:
                by_name.setdefault(k, []).append(e)
            else:
                ws_names.add(k)
        folder: set[str] = set()
        if self._addons_dir:
            folder = set(packs.folder_files(
                packs.pack_folder_path(self._addons_dir, p.name)).keys())
        cnt = {"enabled": 0, "disabled": 0, "unlocalized": 0, "folder": 0, "missing": 0}
        for k in mem:
            if k in by_name:
                if any(e.enabled for e in by_name[k]):
                    cnt["enabled"] += 1
                else:
                    cnt["disabled"] += 1
            elif k in folder:
                cnt["folder"] += 1
            elif k in ws_names:
                cnt["unlocalized"] += 1
            else:
                cnt["missing"] += 1
        active = p.name in self._pack_store.active_packs
        mode = (self._pack_store.active_mode or "") if active else ""
        info = packs.drift_info_multi([p], mode or packs.MODE_EXCLUSIVE,
                                      self._entries, addons_dir=self._addons_dir)
        return {"active": active, "mode": mode,
                "ok": info.ok, "summary": info.summary(),
                "counts": cnt,
                "conflicts": sum(1 for c in self._conflicts if c["key"] in mem)}

    def _snapshot(self) -> dict:
        pack_map: dict[str, list[str]] = {}
        for p in self._pack_store.packs:
            for m in p.members:
                pack_map.setdefault(m.lower(), []).append(p.name)
        return {
            "version": core.APP_VERSION,
            "addonsDir": str(self._addons_dir or ""),
            "gameRoot": str(self._install.root) if self._install else "",
            "entries": [self._entry_dict(e, pack_map) for e in self._entries],
            "conflicts": [dict(c) for c in self._conflicts],
            "packs": [self._pack_dict(p) for p in self._pack_store.packs],
            "packHealth": {p.name: self._pack_health(p) for p in self._pack_store.packs},
            "activePacks": list(self._pack_store.active_packs),
            "activeMode": self._pack_store.active_mode or "",
            "unmanaged": [{"name": n, "count": c} for n, c in self._unmanaged],
            "accounts": [{"key": a.account_id, "label": a.label, "count": len(a.items)}
                         for a in self._sub_accounts],
            "subs": self._subs_rows(),
            "undoDepth": len(self._undo_stack),
            "settings": self.settings_get(),
            "drift": self.drift(),
        }

    # ------------------------------------------------------- js api: state
    def bootstrap(self) -> dict:
        with self._lock:
            msg = self._rescan()
            return {"ok": True, "message": msg, "state": self._snapshot()}

    def rescan(self) -> dict:
        with self._lock:
            self._load_subs()
            msg = self._rescan()
            return {"ok": True, "message": msg, "state": self._snapshot()}

    def fetch_details(self, force: bool = True) -> dict:
        with self._lock:
            ids = set(self._sub_ids) | {e.workshop_id for e in self._entries if e.workshop_id}
            to = sorted(i for i in ids if force or self._cache.is_stale(i))
            if not to:
                return {"ok": True, "message": "Steam 信息已是最新", "state": self._snapshot()}
            fetched: dict[str, dict] = {}
            errors: list[str] = []
            for start in range(0, len(to), 50):
                chunk = to[start:start + 50]
                data, errs = steam.fetch_workshop_details(chunk)
                fetched.update(data)
                errors.extend(errs)
            if fetched:
                self._cache.update(fetched)
                self._attach_api()
                msg = f"Steam 信息已更新：{len(fetched)} 条"
            else:
                msg = "Steam 信息获取失败（继续使用本地 addoninfo 数据）"
            if errors:
                msg += f" · {errors[0]}"
            return {"ok": True, "message": msg, "state": self._snapshot()}

    @staticmethod
    def _data_uri(path) -> dict:
        if path is None or not Path(path).is_file():
            return {"ok": False}
        try:
            raw = Path(path).read_bytes()
        except OSError:
            return {"ok": False}
        if len(raw) > 12 * 1024 * 1024:
            return {"ok": False}
        suffix = Path(path).suffix.lower()
        mime = {".png": "image/png", ".gif": "image/gif", ".bmp": "image/bmp",
                ".webp": "image/webp"}.get(suffix, "image/jpeg")
        return {"ok": True, "src": f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")}

    def cover(self, eid: str) -> dict:
        e = self._entry(eid)
        if e is None:
            return {"ok": False}
        path: Optional[Path] = None
        try:
            for f in e.cover_files:
                if f.is_file():
                    path = f
                    break
            if path is None and e.has_cover_in_vpk:
                path = core.ensure_embedded_cover(e, self._cache_dir)
            if path is None and e.workshop_id:
                url = str((e.api or {}).get("preview_url") or "")
                if url:
                    path = core.download_thumbnail(url, e.workshop_id, self._cache_dir)
        except Exception:  # noqa: BLE001
            path = None
        return self._data_uri(path)

    def cover_wid(self, wid: str) -> dict:
        """Cover for a subscription row that may not be installed locally."""
        wid = str(wid or "").strip()
        if not wid:
            return {"ok": False}
        url = str((self._cache.get(wid) or {}).get("preview_url") or "")
        if not url:
            return {"ok": False}
        try:
            path = core.download_thumbnail(url, wid, self._cache_dir)
        except Exception:  # noqa: BLE001
            path = None
        return self._data_uri(path)

    # ------------------------------------------------------ js api: settings
    def settings_get(self) -> dict:
        cur = dict(UI_DEFAULTS)
        raw = self._cfg.data.get("ui")
        if isinstance(raw, dict):
            if raw.get("theme") in ("system", "light", "dark"):
                cur["theme"] = raw["theme"]
            if raw.get("density") in ("standard", "compact"):
                cur["density"] = raw["density"]
            for key in ("glass", "blur"):
                try:
                    val = float(raw.get(key, cur[key]))
                except (TypeError, ValueError):
                    continue
                cur[key] = val
        cur["glass"] = max(0.35, min(1.0, cur["glass"]))
        cur["blur"] = max(0, min(40, int(cur["blur"])))
        cur["conflictRemember"] = bool(raw.get("conflictRemember")) if isinstance(raw, dict) else False
        cur["onboardingDone"] = bool(raw.get("onboardingDone")) if isinstance(raw, dict) else False
        cur["addonlistSync"] = bool(raw.get("addonlistSync", True)) if isinstance(raw, dict) else True
        cur["askLaunchAfterSwitch"] = bool(raw.get("askLaunchAfterSwitch", True)) if isinstance(raw, dict) else True
        return cur

    def settings_set(self, payload: dict) -> dict:
        with self._lock:
            cur = self.settings_get()
            payload = payload or {}
            if payload.get("theme") in ("system", "light", "dark"):
                cur["theme"] = payload["theme"]
            if payload.get("density") in ("standard", "compact"):
                cur["density"] = payload["density"]
            if "conflictRemember" in payload:
                cur["conflictRemember"] = bool(payload["conflictRemember"])
            if "onboardingDone" in payload:
                cur["onboardingDone"] = bool(payload["onboardingDone"])
            if "addonlistSync" in payload:
                cur["addonlistSync"] = bool(payload["addonlistSync"])
            if "askLaunchAfterSwitch" in payload:
                cur["askLaunchAfterSwitch"] = bool(payload["askLaunchAfterSwitch"])
            for key in ("glass", "blur"):
                if key in payload:
                    try:
                        cur[key] = float(payload[key])
                    except (TypeError, ValueError):
                        pass
            cur["glass"] = max(0.35, min(1.0, cur["glass"]))
            cur["blur"] = max(0, min(40, int(cur["blur"])))
            self._cfg.data["ui"] = dict(cur)
            self._cfg.save()
            return {"ok": True, "settings": cur}

    # ----------------------------------------------------------- js api: mods
    def _toggle_plans(self, ids: list, mode: str):
        """(plans, skipped_unlocalized) for the current entries."""
        plans: list[tuple[ModEntry, bool]] = []
        skipped_unloc = 0
        for eid in ids or []:
            e = self._entry(eid)
            if e is None or not e.localized:
                skipped_unloc += 1
                continue
            if mode == "enable":
                target = True
            elif mode == "disable":
                target = False
            else:
                target = not e.enabled
            if e.enabled != target:
                plans.append((e, target))
        return plans, skipped_unloc

    def toggle(self, ids: list, mode: str = "toggle", choices=None) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            undo_base = len(self._undo_stack)
            if not self._addons_dir:
                return {"ok": False, "message": "未检测到游戏目录"}
            sel_ids = {str(i) for i in (ids or [])}
            plans, skipped_unloc = self._toggle_plans(ids, mode)
            resolved_any = False
            if any(target for _e, target in plans):
                confl = [c for c in self._conflicts
                         if c["localId"] in sel_ids or c["workshopId"] in sel_ids]
                if confl:
                    resolved, missing = self._pick_conflict_choices(confl, choices, None)
                    if missing:
                        return {"ok": False, "needsConflict": True, "conflicts": missing,
                                "message": f"{len(missing)} 个模组版本冲突，先选择用本地版本还是工坊版本",
                                "state": self._snapshot()}
                    for key, ch in resolved.items():
                        rec = next((c for c in self._conflicts if c["key"] == key), None)
                        if rec is not None:
                            self._apply_conflict(rec, ch)
                    resolved_any = True
                    plans, skipped_unloc = self._toggle_plans(ids, mode)
            if not plans:
                if resolved_any:
                    hint = self._game_hint(before_sig)
                    self._rescan()
                    return {"ok": True, "message": "已按冲突选择切换版本",
                            "state": self._snapshot(), "changed": 0, "gameHint": hint}
                msg = "所选模组已经是目标状态"
                if skipped_unloc:
                    msg = "未本地化的模组要先本地化"
                return {"ok": True, "message": msg, "state": self._snapshot(), "changed": 0}
            results, undo = core.move_entries(plans, self._addons_dir)
            if undo:
                self._undo_stack.append({"moves": undo, "copies": []})
            if any(getattr(r, "locked", False) for r in results):
                res = self._retry_after_locked(lambda: self.toggle(ids, mode, choices), undo_base)
                if res is not None:
                    return res
            ok = [r for r in results if r.ok]
            fails = [r for r in results if not r.ok]
            msg = f"已更新 {len(ok)} 个模组" if not fails else (
                f"完成 {len(ok)} 个，失败 {len(fails)} 个：" +
                "；".join(f"{r.entry.display_name}: {r.message}" for r in fails[:3]))
            hint = self._game_hint(before_sig)
            self._rescan()
            return {"ok": True, "message": msg, "changed": len(ok),
                    "state": self._snapshot(), "gameHint": hint}

    def undo(self) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            if not self._undo_stack:
                return {"ok": True, "message": "没有可撤销的操作", "state": self._snapshot()}
            op = self._undo_stack.pop()
            errors: list[str] = []
            # 先删复制出来的文件，再把移动的文件移回原位 —— 否则同名文件会把原位占住
            for p in reversed(op.get("copies") or []):
                try:
                    if p.exists():
                        p.unlink()
                except OSError as exc:
                    errors.append(f"{Path(p).name}: {exc}")
            errors += core.undo_moves(op.get("moves") or [])
            msg = "已撤销上次操作" if not errors else f"撤销完成，但有 {len(errors)} 个问题：{errors[0]}"
            hint = self._game_hint(before_sig)
            self._rescan()
            return {"ok": True, "message": msg, "state": self._snapshot(), "gameHint": hint}

    def localize(self, ids: list, mode: str, pack_name: str = "") -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            if not self._addons_dir:
                return {"ok": False, "message": "未检测到游戏目录"}
            targets = [self._entry(i) for i in (ids or [])]
            targets = [e for e in targets if e is not None and not e.localized]
            if not targets:
                return {"ok": True, "message": "没有未本地化的模组", "state": self._snapshot()}
            pn = pack_name if (pack_name and self._pack_store.get(pack_name)) else None
            try:
                dest, copy = packs.localize_target(self._addons_dir, mode, pn)
            except ValueError as exc:
                return {"ok": False, "message": str(exc), "state": self._snapshot()}
            results, um, uc = core.localize_entries(targets, self._addons_dir, dest, copy=copy)
            if um or uc:
                self._undo_stack.append({"moves": um, "copies": uc})
            ok = [r for r in results if r.ok]
            fails = [r for r in results if not r.ok]
            label = {"move_root": "移动到 addons 根", "move_disabled": "移动到 disabled",
                     "copy_root": "复制到 addons 根", "copy_pack": "复制到整合包文件夹"}.get(mode, mode)
            msg = f"已本地化 {len(ok)} 个模组（{label}）"
            if fails:
                msg += f"，失败 {len(fails)} 个：" + "；".join(
                    f"{r.entry.display_name}: {r.message}" for r in fails[:3])
            hint = self._game_hint(before_sig)
            self._rescan()
            return {"ok": True, "message": msg, "state": self._snapshot(), "gameHint": hint}

    def choose_game(self) -> dict:
        with self._lock:
            if self._window is None:
                return {"ok": False, "message": "窗口未就绪"}
            res = self._window.create_file_dialog(_fd("FOLDER"))
            if not res:
                return {"ok": False, "cancelled": True, "message": "", "state": self._snapshot()}
            path = res[0]
            inst = steam.normalize_game_path(path)
            if inst is None:
                return {"ok": False, "state": self._snapshot(),
                        "message": "这个目录里没找到 left4dead2\\addons，请选择游戏根目录"}
            self._set_game(inst, save=True)
            return {"ok": True, "message": f"已设置游戏目录：{inst.root}", "state": self._snapshot()}

    def auto_detect(self) -> dict:
        with self._lock:
            cands = steam.detect_l4d2(self._steam_dirs)
            if not cands:
                return {"ok": False, "state": self._snapshot(),
                        "message": "没有从 Steam 库检测到 L4D2，请手动选择目录"}
            best = cands[0]
            for c in cands:
                try:
                    n1 = sum(1 for x in c.addons.iterdir() if x.suffix.lower() == ".vpk")
                    n2 = sum(1 for x in best.addons.iterdir() if x.suffix.lower() == ".vpk")
                    if n1 > n2:
                        best = c
                except OSError:
                    continue
            self._set_game(best, save=True)
            return {"ok": True, "state": self._snapshot(),
                    "message": f"已检测到游戏目录：{best.root}"}

    def launch_game(self) -> dict:
        try:
            os.startfile("steam://rungameid/550")  # type: ignore[attr-defined]
            return {"ok": True, "message": "正在启动 Left 4 Dead 2"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"启动失败：{exc}"}

    def open_addons(self) -> dict:
        if self._addons_dir and Path(self._addons_dir).is_dir():
            os.startfile(str(self._addons_dir))  # type: ignore[attr-defined]
            return {"ok": True, "message": ""}
        return {"ok": False, "message": "还没有检测到 addons 目录"}

    def reveal(self, eid: str) -> dict:
        e = self._entry(eid)
        if e is None or not e.path.exists():
            return {"ok": False, "message": "文件不存在"}
        try:
            subprocess.Popen(["explorer", "/select,", str(e.path)])
            return {"ok": True, "message": ""}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"打开位置失败：{exc}"}

    def open_workshop(self, wid: str) -> dict:
        wid = str(wid or "").strip()
        if not wid.isdigit():
            return {"ok": False, "message": "没有工坊 ID"}
        webbrowser.open(steam.WORKSHOP_ITEM_URL.format(wid))
        return {"ok": True, "message": ""}

    def open_link(self, url: str) -> dict:
        """Open an external http(s) link in the system browser."""
        u = str(url or "").strip()
        if u.startswith("http://") or u.startswith("https://"):
            webbrowser.open(u)
            return {"ok": True, "message": ""}
        return {"ok": False, "message": "链接无效"}

    # --------------------------------------------------- window / background
    def window_min(self) -> dict:
        if self._window is not None:
            try:
                self._window.minimize()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "message": str(exc)}
        return {"ok": True}

    def window_toggle_max(self) -> dict:
        if self._window is None:
            return {"ok": False}
        try:
            if getattr(self, "_maximized", False):
                self._window.restore()
                self._maximized = False
            else:
                self._window.maximize()
                self._maximized = True
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
        return {"ok": True, "maximized": bool(self._maximized)}

    def window_close(self) -> dict:
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True}

    def window_rect(self) -> dict:
        if self._window is None:
            return {"ok": False}
        try:
            return {"ok": True, "x": int(self._window.x), "y": int(self._window.y),
                    "w": int(self._window.width), "h": int(self._window.height)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}

    def window_set_rect(self, x: int, y: int, w: int, h: int) -> dict:
        """Used by the frameless window's drag/resize handles."""
        if self._window is None:
            return {"ok": False}
        try:
            w = max(1040, int(w))
            h = max(640, int(h))
            self._window.move(int(x), int(y))
            self._window.resize(w, h)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
        return {"ok": True}

    def _bg_path(self) -> Path:
        return core.app_data_dir() / "background.jpg"

    def background_get(self) -> dict:
        p = self._bg_path()
        try:
            if p.is_file() and p.stat().st_size > 0:
                raw = p.read_bytes()
                return {"ok": True, "data": "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")}
        except OSError:
            pass
        return {"ok": True, "data": ""}

    def background_pick(self) -> dict:
        with self._lock:
            if self._window is None:
                return {"ok": False, "message": "窗口未就绪"}
            res = self._window.create_file_dialog(
                _fd("OPEN"),
                file_types=("图片 (*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.gif)", "所有文件 (*.*)"),
            )
            if not res:
                return {"ok": False, "cancelled": True, "message": ""}
            src = Path(res[0])
            try:
                from PIL import Image
                im = Image.open(src).convert("RGB")
                im.thumbnail((1920, 1080))
                dest = self._bg_path()
                dest.parent.mkdir(parents=True, exist_ok=True)
                im.save(dest, "JPEG", quality=88, optimize=True)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "message": f"读取图片失败：{exc}"}
            try:
                raw = dest.read_bytes()
            except OSError as exc:
                return {"ok": False, "message": f"保存背景失败：{exc}"}
            return {"ok": True, "message": f"已设置背景：{src.name}",
                    "data": "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")}

    def background_clear(self) -> dict:
        with self._lock:
            try:
                self._bg_path().unlink()
            except OSError:
                pass
            return {"ok": True, "message": "已恢复默认背景"}

    # ------------------------------------------------------ version conflicts
    def _conflicts_for_members(self, members) -> list[dict]:
        keys = {str(m).lower() for m in (members or [])}
        out, seen = [], set()
        for c in self._conflicts:
            if c["key"] in keys and c["key"] not in seen:
                seen.add(c["key"])
                out.append(c)
        return out

    def _pick_conflict_choices(self, conflicts, choices=None, packs_list=None):
        """explicit choice > remembered (per pack, only when setting is on) > missing."""
        remember = bool(self.settings_get().get("conflictRemember"))
        given = {str(k).lower(): str(v) for k, v in (choices or {}).items()}
        resolved: dict[str, str] = {}
        missing: list[dict] = []
        for c in conflicts:
            key = c["key"]
            if key in resolved:
                continue
            val = given.get(key)
            if val not in ("local", "workshop") and remember:
                for p in packs_list or []:
                    v = (p.versions or {}).get(key)
                    if v in ("local", "workshop"):
                        val = v
                        break
            if val in ("local", "workshop"):
                resolved[key] = val
            else:
                missing.append(c)
        return resolved, missing

    def _move_with_cover(self, src: Path, dst_dir: Path) -> list[tuple[Path, Path]]:
        """Move a vpk (+ same-stem covers) to dst_dir, with a unique name if taken."""
        src = Path(src)
        dst_dir = Path(dst_dir)
        dst_dir.mkdir(parents=True, exist_ok=True)
        target = core.unique_path(dst_dir, src.name)
        shutil.move(str(src), str(target))
        moves: list[tuple[Path, Path]] = [(src, target)]
        old_stem = src.stem.lower()
        try:
            images = [p for p in src.parent.iterdir()
                      if p.is_file() and p.suffix.lower() in core.IMAGE_EXTS
                      and p.stem.lower() == old_stem]
        except OSError:
            images = []
        for img in images:
            t = core.unique_path(dst_dir, f"{target.stem}{img.suffix}")
            try:
                shutil.move(str(img), str(t))
                moves.append((img, t))
            except OSError:
                pass
        return moves

    def _apply_conflict(self, rec: dict, choice: str) -> dict:
        """把选中的版本放到 addons 根启用。

        workshop: 复制工坊版到根（启用），根里已有的旧本地版挪到 disabled 保留。
        local:    本地版（通常在 disabled）移回根启用，根里的工坊版挪到 disabled 保留。
        """
        if not self._addons_dir:
            return {"ok": False, "message": "未检测到游戏目录"}
        addons = Path(self._addons_dir)
        disabled = addons / core.DISABLED_DIR_NAME
        name = rec["filename"]
        ws_path = Path(rec["workshopPath"])
        local_path = Path(rec["localPath"])
        root_target = addons / name
        moves: list[tuple[Path, Path]] = []
        copies: list[Path] = []

        def same_content(a: Path, b: Path) -> bool:
            try:
                if a.stat().st_size != b.stat().st_size:
                    return False
                return self._fingerprint(a) == self._fingerprint(b)
            except OSError:
                return False

        if choice == "workshop":
            if not ws_path.is_file():
                return {"ok": False, "message": "工坊那份已经不在了"}
            if root_target.is_file() and not same_content(root_target, ws_path):
                moves += self._move_with_cover(root_target, disabled)
            if not root_target.is_file():
                try:
                    shutil.copy2(str(ws_path), str(root_target))
                    copies.append(root_target)
                    for img in ws_path.parent.iterdir():
                        if (img.is_file() and img.suffix.lower() in core.IMAGE_EXTS
                                and img.stem.lower() == ws_path.stem.lower()):
                            t = addons / img.name
                            if not t.exists():
                                shutil.copy2(str(img), str(t))
                                copies.append(t)
                except OSError as exc:
                    if moves or copies:
                        self._undo_stack.append({"moves": moves, "copies": copies})
                    return {"ok": False, "message": f"复制工坊版本失败：{exc}"}
            if moves or copies:
                self._undo_stack.append({"moves": moves, "copies": copies})
            self._rescan()
            return {"ok": True, "message": f"已用工坊版本：{rec['name']}"}

        if choice == "local":
            if not local_path.is_file():
                return {"ok": False, "message": "本地那份已经不在了"}
            if local_path.parent == addons:
                return {"ok": True, "message": f"本地版本已经在用：{rec['name']}"}
            if root_target.is_file():
                moves += self._move_with_cover(root_target, disabled)
            moves += self._move_with_cover(local_path, addons)
            if moves:
                self._undo_stack.append({"moves": moves, "copies": []})
            self._rescan()
            return {"ok": True, "message": f"已用本地版本：{rec['name']}"}

        return {"ok": False, "message": "未知的冲突选择"}

    def conflict_apply(self, filename: str, choice: str) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            key = str(filename or "").lower()
            rec = next((c for c in self._conflicts if c["key"] == key), None)
            if rec is None:
                return {"ok": False, "message": "这个模组当前没有版本冲突", "state": self._snapshot()}
            res = self._apply_conflict(rec, choice)
            res["gameHint"] = self._game_hint(before_sig)
            self._rescan()
            res["state"] = self._snapshot()
            return res

    # ----------------------------------------------------------- js api: packs
    def pack_save(self, payload: dict) -> dict:
        with self._lock:
            payload = payload or {}
            name = str(payload.get("name") or "").strip()
            if not name:
                return {"ok": False, "message": "整合包名称不能为空", "state": self._snapshot()}
            old = payload.get("oldName") or None
            members = list(payload.get("members") or [])
            prev = self._pack_store.get(old) if old else self._pack_store.get(name)
            versions: dict[str, str] = {}
            if prev is not None:
                keep = {str(m).lower() for m in members}
                versions = {k: v for k, v in (prev.versions or {}).items() if k in keep}
            pack = packs.Pack(name=name, description=str(payload.get("description") or ""),
                              members=members, versions=versions)
            if not self._pack_store.upsert(pack, renamed_from=old):
                return {"ok": False, "message": f"已存在同名整合包「{name}」", "state": self._snapshot()}
            want = {m.lower() for m in pack.members}
            # 同名但本地已经有副本（根 / disabled）的不算未本地化；
            # 已复制进该包文件夹的也不算（否则每次保存都弹本地化窗）。
            localized_keys = {e.filename.lower() for e in self._entries if e.localized}
            folder_keys: set[str] = set()
            if self._addons_dir:
                folder_keys = set(packs.folder_files(
                    packs.pack_folder_path(self._addons_dir, pack.name)).keys())
            unloc = [e for e in self._entries
                     if not e.localized and e.filename.lower() in want
                     and e.filename.lower() not in localized_keys
                     and e.filename.lower() not in folder_keys]
            return {"ok": True, "state": self._snapshot(), "unlocalized": [_entry_id(e) for e in unloc],
                    "message": f"已保存整合包「{name}」（{len(pack.members)} 个模组）"}

    def pack_delete(self, name: str) -> dict:
        with self._lock:
            pack = self._pack_store.get(name)
            if pack is None:
                return {"ok": False, "message": "整合包不存在", "state": self._snapshot()}
            self._pack_store.remove(pack.name)
            return {"ok": True, "message": f"已删除整合包「{pack.name}」", "state": self._snapshot()}

    # ---------------------------------------------------- pack bulk / order
    def packs_reorder(self, names: list) -> dict:
        with self._lock:
            order = {str(n): i for i, n in enumerate(names or [])}
            if not order:
                return {"ok": False, "message": "没有顺序", "state": self._snapshot()}
            self._pack_store.packs.sort(key=lambda p: order.get(p.name, len(order)))
            self._pack_store.save()
            return {"ok": True, "message": "", "state": self._snapshot()}

    def packs_delete_many(self, names: list) -> dict:
        with self._lock:
            n = 0
            for nm in names or []:
                p = self._pack_store.get(nm)
                if p is not None:
                    self._pack_store.remove(p.name)
                    n += 1
            if not n:
                return {"ok": False, "message": "没有选中存在的整合包", "state": self._snapshot()}
            return {"ok": True, "message": f"已删除 {n} 个整合包", "state": self._snapshot()}

    def pack_duplicate(self, name: str) -> dict:
        with self._lock:
            p = self._pack_store.get(name)
            if p is None:
                return {"ok": False, "message": "整合包不存在", "state": self._snapshot()}
            new_name = self._pack_store.unique_name(f"{p.name} 副本")
            np = packs.Pack(name=new_name, description=p.description,
                            members=list(p.members), versions=dict(p.versions or {}))
            self._pack_store.upsert(np)
            return {"ok": True, "message": f"已复制为「{new_name}」",
                    "name": new_name, "state": self._snapshot()}

    def packs_merge(self, names: list, new_name: str = "", description: str = "") -> dict:
        with self._lock:
            plist = []
            for n in names or []:
                p = self._pack_store.get(n)
                if p is not None and p not in plist:
                    plist.append(p)
            if len(plist) < 2:
                return {"ok": False, "message": "至少选两个整合包才能合并", "state": self._snapshot()}
            members: list[str] = []
            versions: dict[str, str] = {}
            for p in plist:
                members.extend(p.members)
                for k, v in (p.versions or {}).items():
                    versions.setdefault(k, v)
            merged = packs.dedupe_members(members)
            nm = str(new_name or "").strip() or self._pack_store.unique_name("合并整合包")
            if self._pack_store.get(nm) is not None:
                return {"ok": False, "message": f"已存在同名整合包「{nm}」", "state": self._snapshot()}
            keep = {m.lower() for m in merged}
            versions = {k: v for k, v in versions.items() if k in keep}
            self._pack_store.upsert(packs.Pack(name=nm, description=str(description or ""),
                                               members=merged, versions=versions))
            return {"ok": True, "name": nm,
                    "message": f"已合并 {len(plist)} 个整合包 →「{nm}」（{len(merged)} 个模组）",
                    "state": self._snapshot()}

    def packs_bulk_edit(self, names: list, payload: dict) -> dict:
        """批量改包内模组 / 描述 / 重命名。payload: add[], remove[], description, prefix, suffix"""
        with self._lock:
            payload = payload or {}
            add = [str(x).strip() for x in (payload.get("add") or []) if str(x).strip()]
            rem = {str(x).strip().lower() for x in (payload.get("remove") or []) if str(x).strip()}
            desc_set = payload.get("description")
            prefix = str(payload.get("prefix") or "")
            suffix = str(payload.get("suffix") or "")
            plist = []
            for n in names or []:
                p = self._pack_store.get(n)
                if p is not None and p not in plist:
                    plist.append(p)
            if not plist:
                return {"ok": False, "message": "没有选整合包", "state": self._snapshot()}
            changed = 0
            errors: list[str] = []
            for p in plist:
                members = list(p.members)
                keys = {m.lower() for m in members}
                for m in add:
                    if m.lower() not in keys:
                        members.append(m)
                        keys.add(m.lower())
                if rem:
                    members = [m for m in members if m.lower() not in rem]
                new_name = p.name
                if prefix or suffix:
                    cand = f"{prefix}{p.name}{suffix}".strip()
                    if cand and cand != p.name:
                        existing = self._pack_store.get(cand)
                        if existing is not None and existing is not p:
                            errors.append(f"「{p.name}」改名冲突，保持原名")
                        else:
                            new_name = cand
                desc = p.description if desc_set is None else str(desc_set)
                keep = {m.lower() for m in members}
                versions = {k: v for k, v in (p.versions or {}).items() if k in keep}
                np = packs.Pack(name=new_name, description=desc, members=members, versions=versions)
                if self._pack_store.upsert(np, renamed_from=p.name):
                    changed += 1
                else:
                    errors.append(f"「{p.name}」保存失败")
            msg = f"已更新 {changed} 个整合包"
            if errors:
                msg += "；" + "；".join(errors[:3])
            return {"ok": True, "message": msg, "state": self._snapshot()}

    def pack_problems(self, name: str) -> dict:
        with self._lock:
            p = self._pack_store.get(name)
            if p is None:
                return {"ok": False, "message": "整合包不存在", "state": self._snapshot()}
            mem = {m.lower() for m in p.members}
            by_name: set[str] = set()
            ws: dict[str, ModEntry] = {}
            for e in self._entries:
                k = e.filename.lower()
                if k not in mem:
                    continue
                if e.localized:
                    by_name.add(k)
                else:
                    ws[k] = e
            folder: set[str] = set()
            if self._addons_dir:
                folder = set(packs.folder_files(
                    packs.pack_folder_path(self._addons_dir, p.name)).keys())
            unloc = sorted(k for k in mem if k not in by_name and k not in folder and k in ws)
            missing = sorted(k for k in mem if k not in by_name and k not in folder and k not in ws)
            confl = [c for c in self._conflicts if c["key"] in mem]
            return {"ok": True, "name": p.name, "unlocalized": unloc, "missing": missing,
                    "conflicts": confl,
                    "unlocalizedIds": [_entry_id(ws[k]) for k in unloc if k in ws]}

    def pack_repair(self, name: str) -> dict:
        """一键修复未本地化：把包内未本地化的模组复制到该包的包文件夹。"""
        with self._lock:
            before_sig = self._addons_sig()
            p = self._pack_store.get(name)
            if p is None:
                return {"ok": False, "message": "整合包不存在", "state": self._snapshot()}
            if not self._addons_dir:
                return {"ok": False, "message": "未检测到游戏目录", "state": self._snapshot()}
            mem = {m.lower() for m in p.members}
            by_name = {e.filename.lower() for e in self._entries if e.localized}
            folder = set(packs.folder_files(
                packs.pack_folder_path(self._addons_dir, p.name)).keys())
            targets = [e for e in self._entries
                       if not e.localized and e.filename.lower() in mem
                       and e.filename.lower() not in by_name
                       and e.filename.lower() not in folder]
            if not targets:
                return {"ok": True, "message": "没有需要修复的未本地化模组", "state": self._snapshot()}
            dest = packs.pack_folder_path(self._addons_dir, p.name)
            results, um, uc = core.localize_entries(targets, self._addons_dir, dest, copy=True)
            if um or uc:
                self._undo_stack.append({"moves": um, "copies": uc})
            ok = sum(1 for r in results if r.ok)
            fails = [r for r in results if not r.ok]
            msg = f"已把 {ok} 个未本地化模组复制进「{p.name}」的包文件夹"
            if fails:
                msg += (f"；失败 {len(fails)} 个：" +
                        "；".join(f"{r.entry.display_name}: {r.message}" for r in fails[:3]))
            hint = self._game_hint(before_sig)
            self._rescan()
            return {"ok": True, "message": msg, "state": self._snapshot(), "gameHint": hint}

    def pack_export_many(self, names: list) -> dict:
        with self._lock:
            plist = []
            for n in names or []:
                p = self._pack_store.get(n)
                if p is not None and p not in plist:
                    plist.append(p)
            if not plist:
                return {"ok": False, "message": "没有选整合包"}
            if self._window is None:
                return {"ok": False, "message": "窗口未就绪"}
            res = self._window.create_file_dialog(_fd("FOLDER"))
            if not res:
                return {"ok": False, "cancelled": True, "message": ""}
            folder = Path(res[0])
            written = 0
            errors: list[str] = []
            for p in plist:
                target = folder / f"{packs.safe_dir_name(p.name)}.l4d2pack.json"
                try:
                    packs.export_pack(p, target)
                    written += 1
                except OSError as exc:
                    errors.append(f"{p.name}: {exc}")
            msg = f"已导出 {written} 个整合包到 {folder}"
            if errors:
                msg += f"；失败 {len(errors)} 个"
            return {"ok": written > 0, "message": msg}

    def pack_archive_many(self, names: list) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            if not self._addons_dir:
                return {"ok": False, "message": "未检测到游戏目录", "state": self._snapshot()}
            ok = 0
            failed: list[str] = []
            for n in names or []:
                p = self._pack_store.get(n)
                if p is None:
                    continue
                dest = self._addons_dir / packs.ARCHIVE_SUBDIR / packs.archive_dir_name(p.name)
                res = packs.archive_pack(p, self._entries, dest, overwrite=True)
                if res.get("aborted"):
                    failed.append(f"{p.name}（缺 {len(res['missing'])}）")
                else:
                    ok += 1
            hint = self._game_hint(before_sig)
            self._rescan()
            msg = f"已归档 {ok} 个整合包"
            if failed:
                msg += f"；无法归档 {len(failed)} 个：" + "、".join(failed[:5])
            return {"ok": True, "message": msg, "state": self._snapshot(), "gameHint": hint}

    def pack_archive_info(self, name: str) -> dict:
        with self._lock:
            pack = self._pack_store.get(name)
            if pack is None:
                return {"ok": False, "message": "整合包不存在"}
            dest = (self._addons_dir / packs.ARCHIVE_SUBDIR / packs.archive_dir_name(pack.name)
                    if self._addons_dir else None)
            localized = {e.filename.lower() for e in self._entries if e.localized}
            in_folder = set(packs.folder_files(dest).keys()) if dest else set()
            missing = [m for m in pack.members
                       if m.lower() not in localized and m.lower() not in in_folder]
            return {"ok": True, "pack": pack.name, "dest": str(dest or ""),
                    "exists": bool(dest and dest.exists()), "missing": missing,
                    "count": len(pack.members)}

    def pack_archive(self, name: str, overwrite: bool = True) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            pack = self._pack_store.get(name)
            if pack is None:
                return {"ok": False, "message": "整合包不存在", "state": self._snapshot()}
            if not self._addons_dir:
                return {"ok": False, "message": "未检测到游戏目录", "state": self._snapshot()}
            dest = self._addons_dir / packs.ARCHIVE_SUBDIR / packs.archive_dir_name(pack.name)
            result = packs.archive_pack(pack, self._entries, dest, overwrite=bool(overwrite))
            if result.get("aborted"):
                miss = "、".join(result["missing"][:6])
                msg = f"归档取消：{len(result['missing'])} 个模组不在本地（{miss}），先本地化再归档"
                return {"ok": False, "aborted": True, "missing": result["missing"],
                        "message": msg, "state": self._snapshot()}
            msg = (f"已归档到 {dest}：复制 {result['copied']} 个文件，"
                   f"跳过 {len(result['skipped'])}，缺失 {len(result['missing'])}")
            hint = self._game_hint(before_sig)
            self._rescan()
            return {"ok": True, "message": msg, "state": self._snapshot(), "gameHint": hint,
                    "result": {"dir": str(dest), "copied": result["copied"],
                               "skipped": len(result["skipped"]), "missing": result["missing"]}}

    def pack_from_folder(self) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            if not self._addons_dir:
                return {"ok": False, "message": "未检测到游戏目录", "state": self._snapshot()}
            if self._window is None:
                return {"ok": False, "message": "窗口未就绪", "state": self._snapshot()}
            res = self._window.create_file_dialog(_fd("FOLDER"))
            if not res:
                return {"ok": False, "cancelled": True, "message": "", "state": self._snapshot()}
            src = Path(res[0])
            try:
                vpks = sorted(p for p in src.iterdir()
                              if p.is_file() and p.suffix.lower() == ".vpk")
            except OSError as exc:
                return {"ok": False, "message": f"载入失败：{exc}", "state": self._snapshot()}
            if not vpks:
                return {"ok": False, "message": "这个文件夹里没有 .vpk 文件", "state": self._snapshot()}
            disabled = self._addons_dir / core.DISABLED_DIR_NAME
            try:
                disabled.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                return {"ok": False, "message": f"载入失败：{exc}", "state": self._snapshot()}
            try:
                images = [p for p in src.iterdir()
                          if p.is_file() and p.suffix.lower() in core.IMAGE_EXTS]
            except OSError:
                images = []
            copied = 0
            skipped = 0
            names: list[str] = []
            for vpk in vpks:
                names.append(vpk.name)
                files = [vpk] + [img for img in images if img.stem.lower() == vpk.stem.lower()]
                for f in files:
                    if (disabled / f.name).exists() or (self._addons_dir / f.name).exists():
                        skipped += 1
                        continue
                    try:
                        shutil.copy2(str(f), str(disabled / f.name))
                        copied += 1
                    except OSError:
                        skipped += 1
            hint = self._game_hint(before_sig)
            self._rescan()
            msg = f"从文件夹载入：复制 {copied} 个文件，跳过 {skipped} 个同名文件"
            return {"ok": True, "state": self._snapshot(), "names": names,
                    "packName": src.name, "message": msg, "gameHint": hint}

    def pack_export(self, name: str) -> dict:
        with self._lock:
            pack = self._pack_store.get(name)
            if pack is None:
                return {"ok": False, "message": "整合包不存在"}
            if self._window is None:
                return {"ok": False, "message": "窗口未就绪"}
            res = self._window.create_file_dialog(
                _fd("SAVE"), save_filename=f"{packs.safe_dir_name(pack.name)}.l4d2pack.json",
                file_types=("整合包定义 JSON (*.json)", "所有文件 (*.*)"))
            if not res:
                return {"ok": False, "cancelled": True, "message": ""}
            path = Path(res[0] if isinstance(res, (list, tuple)) else res)
            try:
                packs.export_pack(pack, path)
            except OSError as exc:
                return {"ok": False, "message": f"导出失败：{exc}"}
            return {"ok": True, "message": f"已导出整合包：{path}"}

    def pack_import(self) -> dict:
        with self._lock:
            if self._window is None:
                return {"ok": False, "message": "窗口未就绪"}
            res = self._window.create_file_dialog(
                _fd("OPEN"),
                file_types=("整合包定义 JSON (*.json)", "所有文件 (*.*)"))
            if not res:
                return {"ok": False, "cancelled": True, "message": "", "state": self._snapshot()}
            path = Path(res[0])
            try:
                pack = packs.import_pack(path)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "message": f"导入失败：{exc}", "state": self._snapshot()}
            if self._pack_store.get(pack.name) is not None:
                old_name = pack.name
                pack.name = self._pack_store.unique_name(pack.name)
                msg = f"已存在同名包，导入为「{pack.name}」（原「{old_name}」）"
            else:
                msg = f"已导入整合包「{pack.name}」（{len(pack.members)} 个模组）"
            self._pack_store.upsert(pack)
            return {"ok": True, "message": msg, "state": self._snapshot(), "name": pack.name}

    def _overlay_previous(self) -> list[packs.Pack]:
        if self._pack_store.active_mode != packs.MODE_OVERLAY:
            return []
        out = []
        for n in self._pack_store.active_packs:
            p = self._pack_store.get(n)
            if p is not None:
                out.append(p)
        return out

    def switch_preview(self, name: str) -> dict:
        with self._lock:
            pack = self._pack_store.get(name)
            if pack is None:
                return {"ok": False, "message": "整合包不存在"}
            folder = (packs.pack_folder_path(self._addons_dir, pack.name)
                      if self._addons_dir else None)
            excl = packs.plan_switch(pack, packs.MODE_EXCLUSIVE, self._entries, folder_dir=folder)
            over = packs.plan_overlay([pack], self._entries, self._addons_dir,
                                      previous=self._overlay_previous())
            return {"ok": True, "name": pack.name, "memberCount": len(pack.members),
                    "exclusive": _plan_summary(excl), "overlay": _plan_summary(over),
                    "conflicts": self._conflicts_for_members(pack.members),
                    "rememberConflict": bool(self.settings_get().get("conflictRemember"))}

    def pack_switch(self, name: str, mode: str, choices=None) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            undo_base = len(self._undo_stack)
            pack = self._pack_store.get(name)
            if pack is None:
                return {"ok": False, "message": "整合包不存在", "state": self._snapshot()}
            if not self._addons_dir:
                return {"ok": False, "message": "未检测到游戏目录", "state": self._snapshot()}
            confl = self._conflicts_for_members(pack.members)
            if confl:
                resolved, missing = self._pick_conflict_choices(confl, choices, [pack])
                if missing:
                    return {"ok": False, "needsConflict": True, "conflicts": missing,
                            "message": f"{len(missing)} 个模组版本冲突，先选择用本地版本还是工坊版本",
                            "state": self._snapshot()}
                for key, ch in resolved.items():
                    rec = next((c for c in self._conflicts if c["key"] == key), None)
                    if rec is not None:
                        self._apply_conflict(rec, ch)
                if self.settings_get().get("conflictRemember"):
                    pack.versions.update(resolved)
                    self._pack_store.save()
            if mode == packs.MODE_OVERLAY:
                plan = packs.plan_overlay([pack], self._entries, self._addons_dir,
                                          previous=self._overlay_previous())
                res = self._finish_overlay(plan, [pack.name], before_sig)
                if res.get("locked"):
                    out = self._retry_after_locked(lambda: self.pack_switch(name, mode, choices), undo_base)
                    if out is not None:
                        return out
                return res
            folder = packs.pack_folder_path(self._addons_dir, pack.name)
            plan = packs.plan_switch(pack, packs.MODE_EXCLUSIVE, self._entries, folder_dir=folder)
            results, copy_fail = self._apply_move_plan(plan)
            if any(getattr(r, "locked", False) for r in results):
                out = self._retry_after_locked(lambda: self.pack_switch(name, mode, choices), undo_base)
                if out is not None:
                    return out
            fails = [r for r in results if not r.ok]
            self._pack_store.set_active(pack.name, packs.MODE_EXCLUSIVE)
            msg = (f"已切换到「{pack.name}」（独占）：启用 {plan.enable_count}、"
                   f"禁用 {plan.disable_count}")
            if plan.unlocalized:
                msg += f"、未本地化跳过 {len(plan.unlocalized)}"
            if plan.missing:
                msg += f"、缺失 {len(plan.missing)}"
            if plan.conflicts:
                msg += f"、重名冲突 {len(plan.conflicts)}"
            if fails:
                msg += f"、移动失败 {len(fails)}"
            if copy_fail:
                msg += f"、复制失败 {copy_fail}"
            eff = self._switch_effects(before_sig)
            if eff.get("restarted"):
                msg += "（L4D2 正在运行：改完后已重新启动游戏）"
            elif eff.get("restartFailed"):
                msg += "（已关闭 L4D2，但重新启动失败，请手动启动）"
            self._rescan()
            return {"ok": True, "message": msg, "state": self._snapshot(), **eff}

    def overlay_preview(self, names: list) -> dict:
        with self._lock:
            plist = []
            for n in names or []:
                p = self._pack_store.get(n)
                if p is not None:
                    plist.append(p)
            if not plist:
                return {"ok": False, "message": "没有勾选整合包"}
            plan = packs.plan_overlay(plist, self._entries, self._addons_dir,
                                      previous=self._overlay_previous())
            members: list[str] = []
            for p in plist:
                members.extend(p.members)
            return {"ok": True, "plan": _plan_summary(plan), "packs": [p.name for p in plist],
                    "conflicts": self._conflicts_for_members(members),
                    "rememberConflict": bool(self.settings_get().get("conflictRemember"))}

    def overlay_apply(self, names: list, choices=None) -> dict:
        with self._lock:
            before_sig = self._addons_sig()
            undo_base = len(self._undo_stack)
            plist = []
            for n in names or []:
                p = self._pack_store.get(n)
                if p is not None:
                    plist.append(p)
            if not plist:
                return {"ok": False, "message": "先在左侧列表勾选要叠加的整合包", "state": self._snapshot()}
            members: list[str] = []
            for p in plist:
                members.extend(p.members)
            confl = self._conflicts_for_members(members)
            if confl:
                resolved, missing = self._pick_conflict_choices(confl, choices, plist)
                if missing:
                    return {"ok": False, "needsConflict": True, "conflicts": missing,
                            "message": f"{len(missing)} 个模组版本冲突，先选择用本地版本还是工坊版本",
                            "state": self._snapshot()}
                for key, ch in resolved.items():
                    rec = next((c for c in self._conflicts if c["key"] == key), None)
                    if rec is not None:
                        self._apply_conflict(rec, ch)
                if self.settings_get().get("conflictRemember"):
                    for p in plist:
                        keys = {m.lower() for m in p.members}
                        p.versions.update({k: v for k, v in resolved.items() if k in keys})
                    self._pack_store.save()
            plan = packs.plan_overlay(plist, self._entries, self._addons_dir,
                                      previous=self._overlay_previous())
            res = self._finish_overlay(plan, [p.name for p in plist], before_sig)
            if res.get("locked"):
                out = self._retry_after_locked(lambda: self.overlay_apply(names, choices), undo_base)
                if out is not None:
                    return out
            return res

    def _finish_overlay(self, plan, names: list[str], before_sig: str = "") -> dict:
        results, copy_fail = self._apply_move_plan(plan)
        if any(getattr(r, "locked", False) for r in results):
            self._rescan()
            return {"ok": False, "locked": True,
                    "message": "移动失败：文件被 L4D2 占用，自动关闭游戏也没成功，请先手动退出 L4D2 再试",
                    "state": self._snapshot()}
        fails = [r for r in results if not r.ok]
        self._pack_store.set_active_many(names, packs.MODE_OVERLAY)
        msg = (f"已叠加 {len(names)} 个整合包：{' + '.join(names)}"
               f"（启用 {plan.enable_count}、禁用 {plan.disable_count}）")
        if plan.duplicates:
            msg += f"、同名模组 {len(plan.duplicates)} 个（先勾的生效）"
        if plan.unlocalized:
            msg += f"、未本地化跳过 {len(plan.unlocalized)}"
        if plan.missing:
            msg += f"、缺失 {len(plan.missing)}"
        if plan.conflicts:
            msg += f"、重名冲突 {len(plan.conflicts)}"
        if fails:
            msg += f"、移动失败 {len(fails)}"
        if copy_fail:
            msg += f"、复制失败 {copy_fail}"
        eff = self._switch_effects(before_sig) if before_sig else {
            "gameHint": False, "askLaunch": False, "restarted": False, "restartFailed": False}
        if eff.get("restarted"):
            msg += "（L4D2 正在运行：改完后已重新启动游戏）"
        elif eff.get("restartFailed"):
            msg += "（已关闭 L4D2，但重新启动失败，请手动启动）"
        self._rescan()
        return {"ok": True, "message": msg, "state": self._snapshot(), **eff}

    # ------------------------------------------------------------ move helper
    def _copy_files_to_root(self, files: list[Path]) -> tuple[list[Path], int]:
        copied: list[Path] = []
        failed = 0
        for f in files:
            if not f.is_file():
                failed += 1
                continue
            target = Path(self._addons_dir) / f.name
            if target.exists():
                continue
            try:
                shutil.copy2(str(f), str(target))
                copied.append(target)
            except OSError:
                failed += 1
        return copied, failed

    def _apply_move_plan(self, plan):
        copied: list[Path] = []
        copy_fail = 0
        for src in plan.folder_copies:
            files = [src]
            try:
                for img in src.parent.iterdir():
                    if (img.is_file() and img.suffix.lower() in core.IMAGE_EXTS
                            and img.stem.lower() == src.stem.lower()):
                        files.append(img)
            except OSError:
                pass
            got, bad = self._copy_files_to_root(files)
            copied.extend(got)
            copy_fail += bad
        results, undo = core.move_entries(plan.plans, self._addons_dir)
        if undo or copied:
            self._undo_stack.append({"moves": undo, "copies": copied})
        return results, copy_fail

    # ------------------------------------------------------------ drift / state
    def drift(self) -> dict:
        """Drift of the active pack set (for the status line)."""
        with self._lock:
            names = [n for n in self._pack_store.active_packs if self._pack_store.get(n)]
            if not names:
                return {"ok": False, "text": "未激活整合包"}
            mode = self._pack_store.active_mode or packs.MODE_EXCLUSIVE
            plist = [self._pack_store.get(n) for n in names]
            info = packs.drift_info_multi(plist, mode, self._entries, addons_dir=self._addons_dir)
            label = " + ".join(names)
            mode_txt = "独占" if mode == packs.MODE_EXCLUSIVE else "叠加"
            if info.ok:
                text = f"{label} · {mode_txt} · 状态一致"
            else:
                extra = info.summary()
                text = f"{label} · {mode_txt} · 已偏离" + (f" · {extra}" if extra else "")
            return {"ok": info.ok, "text": text, "label": label, "mode": mode,
                    "summary": info.summary()}


def _fd(kind: str) -> int:
    """Return the pywebview dialog type constant (OPEN / FOLDER / SAVE)."""
    import webview  # local import: keeps the bridge importable without a GUI
    fd = getattr(webview, "FileDialog", None)
    if fd is not None and hasattr(fd, kind):
        return int(getattr(fd, kind))
    return int(getattr(webview, {"OPEN": "OPEN_DIALOG", "FOLDER": "FOLDER_DIALOG", "SAVE": "SAVE_DIALOG"}[kind]))


def _window_geometry():
    """Fit the window inside the current screen's work area (logical px)."""
    try:
        import webview
        scr = webview.screens[0]
        sw, sh = int(scr.width), int(scr.height)
    except Exception:  # noqa: BLE001
        return 1360, 860, None, None
    w = min(1440, max(1040, sw - 96))
    h = min(880, max(640, sh - 96))
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 2)
    return w, h, x, y


def main():
    import webview  # local import so the bridge can be unit-tested without it

    bridge = Bridge()
    w, h, x, y = _window_geometry()
    win = webview.create_window(
        APP_TITLE,
        url=(_web_dir() / "index.html").as_uri(),
        js_api=bridge,
        width=w, height=h, x=x, y=y,
        min_size=(1040, 640),
        background_color="#0E1014",
        frameless=True,
        easy_drag=False,
    )
    bridge._window = win
    webview.start(debug=False)


if __name__ == "__main__":
    main()
