"""Steam helpers: L4D2 install detection, workshop subscriptions and the
public Steam Workshop metadata API."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

APP_ID = "550"
WORKSHOP_ITEM_URL = "https://steamcommunity.com/sharedfiles/filedetails/?id={}"
WORKSHOP_API_URL = (
    "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
)

_STEAMID64_BASE = 76561197960265728

# --------------------------------------------------------------------- VDF

_VDF_TOKEN_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|([^\s{}"]+)', re.S)


def _vdf_tokens(text: str) -> list[str]:
    out: list[str] = []
    for m in _VDF_TOKEN_RE.finditer(text):
        if m.group(1) is not None:
            out.append(m.group(1).replace('\\"', '"').replace("\\\\", "\\"))
        elif m.group(2) is not None:
            out.append(m.group(2))
        else:
            out.append(m.group(3))
    return out


def parse_vdf(text: str) -> dict:
    """Small generic KeyValues parser (nested dicts, quoted strings)."""
    tokens = _vdf_tokens(text)
    pos = 0

    def parse_obj() -> dict:
        nonlocal pos
        result: dict = {}
        while pos < len(tokens):
            token = tokens[pos]
            if token == "}":
                pos += 1
                return result
            if token == "{":
                pos += 1
                continue
            key = token
            pos += 1
            if pos >= len(tokens):
                result[key] = ""
                break
            nxt = tokens[pos]
            if nxt == "{":
                pos += 1
                result[key] = parse_obj()
            else:
                result[key] = nxt
                pos += 1
        return result

    return parse_obj()


def read_vdf_file(path) -> dict:
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return {}
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")
    return parse_vdf(text)


# ------------------------------------------------------------- Steam paths


@dataclass
class GameInstall:
    root: Path          # ...\common\Left 4 Dead 2
    addons: Path        # ...\left4dead2\addons
    steam_dir: Optional[Path] = None
    library: Optional[Path] = None

    @property
    def left4dead2(self) -> Path:
        return self.root / "left4dead2"


def _registry_steam_dirs() -> list[Path]:
    out: list[Path] = []
    try:
        import winreg  # type: ignore
    except ImportError:
        return out
    entries = [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]
    for hive, subkey, value_name in entries:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, value_name)
                if value:
                    out.append(Path(str(value).replace("\\", "/")))
        except OSError:
            continue
    return out


def find_steam_dirs() -> list[Path]:
    import os

    cands: list[Path] = []
    cands.extend(_registry_steam_dirs())
    program_files = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    cands.append(Path(program_files) / "Steam")
    cands.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam")
    # common library locations on other drives
    for drive in "CDEFGH":
        cands.append(Path(f"{drive}:/SteamLibrary"))
        cands.append(Path(f"{drive}:/Steam"))

    seen: set[str] = set()
    out: list[Path] = []
    for p in cands:
        try:
            rp = p.resolve()
        except OSError:
            continue
        key = str(rp).lower()
        if key in seen:
            continue
        seen.add(key)
        if rp.is_dir():
            out.append(rp)
    return out


def _library_folders(steam_dir: Path) -> list[Path]:
    libs: list[Path] = [steam_dir]
    vdf = steam_dir / "steamapps" / "libraryfolders.vdf"
    data = read_vdf_file(vdf) if vdf.is_file() else {}
    root = data.get("libraryfolders") or data.get("LibraryFolders") or {}
    if isinstance(root, dict):
        for key, value in root.items():
            if isinstance(value, dict) and value.get("path"):
                libs.append(Path(str(value["path"])))
            elif isinstance(value, str) and key.isdigit():
                libs.append(Path(value))
    out: list[Path] = []
    seen: set[str] = set()
    for lib in libs:
        try:
            rp = lib.resolve()
        except OSError:
            continue
        k = str(rp).lower()
        if k in seen or not rp.is_dir():
            continue
        seen.add(k)
        out.append(rp)
    return out


def steam_libraries(steam_dirs: Optional[list[Path]] = None) -> list[Path]:
    if steam_dirs is None:
        steam_dirs = find_steam_dirs()
    libs: list[Path] = []
    seen: set[str] = set()
    for sd in steam_dirs:
        for lib in _library_folders(sd):
            k = str(lib).lower()
            if k not in seen:
                seen.add(k)
                libs.append(lib)
    return libs


def detect_l4d2(steam_dirs: Optional[list[Path]] = None) -> list[GameInstall]:
    """Find all L4D2 installs across known Steam libraries."""
    if steam_dirs is None:
        steam_dirs = find_steam_dirs()
    found: list[GameInstall] = []
    seen: set[str] = set()
    for lib in steam_libraries(steam_dirs):
        root = lib / "steamapps" / "common" / "Left 4 Dead 2"
        try:
            rp = root.resolve()
        except OSError:
            continue
        key = str(rp).lower()
        if key in seen:
            continue
        seen.add(key)
        if (root / "left4dead2" / "addons").is_dir():
            found.append(
                GameInstall(
                    root=root,
                    addons=root / "left4dead2" / "addons",
                    steam_dir=steam_dirs[0] if steam_dirs else None,
                    library=lib,
                )
            )
    return found


def normalize_game_path(raw) -> Optional[GameInstall]:
    """Accept game root / left4dead2 / addons / addons path and return install."""
    if not raw:
        return None
    p = Path(str(raw)).expanduser()
    candidates: list[Path] = []
    if p.is_file():
        p = p.parent
    cur = p
    # walk up 3 levels looking for a folder named left4dead2
    for _ in range(4):
        candidates.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for cand in candidates:
        # cand is addons dir
        if cand.name.lower() == "addons" and cand.parent.name.lower() == "left4dead2":
            root = cand.parent.parent
            if (root / "left4dead2").is_dir():
                return _make_install(root)
        # cand is left4dead2 dir
        if cand.name.lower() == "left4dead2" and (cand / "addons").is_dir():
            return _make_install(cand.parent)
        # cand is the game root
        if (cand / "left4dead2" / "addons").is_dir():
            return _make_install(cand)
        # cand is game root without addons yet: still accept if left4dead2 exists
        if (cand / "left4dead2").is_dir():
            return _make_install(cand)
    return None


def _make_install(root: Path) -> GameInstall:
    steam_dirs = find_steam_dirs()
    library = None
    for lib in steam_libraries(steam_dirs):
        try:
            if str(lib).lower() == str(root.parents[1]).lower():
                library = lib
                break
        except (IndexError, OSError):
            pass
    return GameInstall(
        root=root,
        addons=root / "left4dead2" / "addons",
        steam_dir=steam_dirs[0] if steam_dirs else None,
        library=library,
    )


# ------------------------------------------------------ subscriptions (本地)


@dataclass
class AccountSubs:
    account_id: str              # SteamID3, the userdata folder name
    steamid64: str
    persona: str
    items: dict[str, dict] = field(default_factory=dict)  # id -> meta

    @property
    def label(self) -> str:
        return self.persona or self.account_id


def _load_login_users(steam_dirs: list[Path]) -> dict[str, dict]:
    users: dict[str, dict] = {}
    for sd in steam_dirs:
        vdf = sd / "config" / "loginusers.vdf"
        if not vdf.is_file():
            continue
        data = read_vdf_file(vdf)
        root = data.get("users") or data.get("Users") or {}
        if isinstance(root, dict):
            for k, v in root.items():
                if isinstance(v, dict):
                    users[str(k)] = v
    return users


def account_id_to_steamid64(account_id: str) -> str:
    try:
        return str(int(account_id) + _STEAMID64_BASE)
    except (TypeError, ValueError):
        return ""


def _parse_subscriptions_vdf(path: Path) -> dict[str, dict]:
    data = read_vdf_file(path)
    root = data.get("subscribedfiles") or data.get("SubscribedFiles") or {}
    items: dict[str, dict] = {}
    if isinstance(root, dict):
        for k, v in root.items():
            if isinstance(v, dict) and v.get("publishedfileid"):
                pid = str(v.get("publishedfileid"))
                items[pid] = {
                    "time_subscribed": _safe_int(v.get("time_subscribed")),
                    "disabled_locally": str(v.get("disabled_locally", "0")),
                    "source": "subscriptions.vdf",
                }
    return items


def _safe_int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _parse_appworkshop_acf(path: Path) -> dict[str, dict]:
    """Parse appworkshop_550.acf WorkshopItemDetails if present."""
    data = read_vdf_file(path)
    app = data.get("AppWorkshop") or data.get("appworkshop") or {}
    items: dict[str, dict] = {}
    if isinstance(app, dict):
        details = app.get("WorkshopItemDetails") or {}
        if isinstance(details, dict):
            for pid, meta in details.items():
                if pid.isdigit():
                    items[pid] = {
                        "time_subscribed": 0,
                        "disabled_locally": "0",
                        "source": "appworkshop_550.acf",
                    }
    return items


def load_subscriptions(steam_dirs: Optional[list[Path]] = None) -> list[AccountSubs]:
    """Read every userdata/<id>/ugc/550_subscriptions.vdf plus appworkshop acfs."""
    if steam_dirs is None:
        steam_dirs = find_steam_dirs()
    users = _load_login_users(steam_dirs)

    accounts: dict[str, AccountSubs] = {}
    for sd in steam_dirs:
        userdata = sd / "userdata"
        if userdata.is_dir():
            for acc_dir in userdata.iterdir():
                if not acc_dir.is_dir() or not acc_dir.name.isdigit():
                    continue
                sub_file = acc_dir / "ugc" / f"{APP_ID}_subscriptions.vdf"
                if not sub_file.is_file():
                    continue
                items = _parse_subscriptions_vdf(sub_file)
                sid64 = account_id_to_steamid64(acc_dir.name)
                persona = ""
                u = users.get(sid64) or {}
                if isinstance(u, dict):
                    persona = str(u.get("PersonaName") or "")
                rec = accounts.get(acc_dir.name)
                if rec is None:
                    accounts[acc_dir.name] = AccountSubs(
                        account_id=acc_dir.name,
                        steamid64=sid64,
                        persona=persona,
                        items=items,
                    )
                else:
                    rec.items.update(items)

    # appworkshop_550.acf in any library
    for lib in steam_libraries(steam_dirs):
        acf = lib / "steamapps" / "workshop" / f"appworkshop_{APP_ID}.acf"
        if acf.is_file():
            items = _parse_appworkshop_acf(acf)
            if items:
                key = f"lib:{str(lib).lower()}"
                accounts.setdefault(
                    key,
                    AccountSubs(
                        account_id=key,
                        steamid64="",
                        persona=f"库 {lib.name}",
                        items=items,
                    ),
                )
    return sorted(accounts.values(), key=lambda a: a.label.lower())


# ------------------------------------------------------ Steam Workshop API

_KEEP_FIELDS = (
    "publishedfileid",
    "result",
    "title",
    "description",
    "creator",
    "time_created",
    "time_updated",
    "visibility",
    "favorited",
    "tags",
    "preview_url",
    "file_size",
    "subscriptions",
    "filename",
    "consumer_app_id",
)


def fetch_workshop_details(
    ids: list[str], timeout: int = 25
) -> tuple[dict[str, dict], list[str]]:
    """Batch query ISteamRemoteStorage/GetPublishedFileDetails.

    Returns (details_by_id, error_messages). Network failures are collected,
    not raised, so the UI can fall back to VPK addoninfo data.
    """
    clean: list[str] = []
    for i in ids:
        s = str(i).strip()
        if s and s not in clean:
            clean.append(s)
    out: dict[str, dict] = {}
    errors: list[str] = []
    for start in range(0, len(clean), 100):
        chunk = clean[start:start + 100]
        fields = [("itemcount", str(len(chunk)))]
        fields += [(f"publishedfileids[{idx}]", pid) for idx, pid in enumerate(chunk)]
        body = urllib.parse.urlencode(fields).encode("utf-8")
        req = urllib.request.Request(
            WORKSHOP_API_URL,
            data=body,
            headers={"User-Agent": "L4D2ModManager/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - network errors are reported
            errors.append(f"{type(exc).__name__}: {exc}")
            continue
        details = (((payload or {}).get("response") or {}).get("publishedfiledetails")) or []
        for d in details:
            pid = str(d.get("publishedfileid") or "")
            if not pid:
                continue
            if _safe_int(d.get("result"), 0) != 1:
                out[pid] = {"publishedfileid": pid, "result": d.get("result"), "title": ""}
                continue
            item = {}
            for k in _KEEP_FIELDS:
                if k in d:
                    item[k] = d[k]
            tags = d.get("tags") or []
            item["tags"] = [
                (t.get("tag", "") if isinstance(t, dict) else str(t)) for t in tags if t
            ]
            item["publishedfileid"] = pid
            out[pid] = item
    return out, errors


class WorkshopCache:
    """Disk cache of Workshop metadata, keyed by published file id."""

    def __init__(self, path: Path, ttl: int = 7 * 24 * 3600):
        self.path = Path(path)
        self.ttl = ttl
        self.items: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, dict):
            self.items = items

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps({"version": 1, "items": self.items}, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(self.path)
        except OSError:
            pass

    def get(self, wid: str) -> Optional[dict]:
        rec = self.items.get(str(wid))
        if isinstance(rec, dict):
            d = rec.get("data")
            if isinstance(d, dict):
                return d
        return None

    def fetched_at(self, wid: str) -> float:
        rec = self.items.get(str(wid))
        if isinstance(rec, dict):
            try:
                return float(rec.get("fetched_at") or 0)
            except (TypeError, ValueError):
                return 0.0
        return 0.0

    def is_stale(self, wid: str) -> bool:
        return (time.time() - self.fetched_at(wid)) > self.ttl

    def update(self, mapping: dict[str, dict]) -> None:
        now = time.time()
        for wid, data in mapping.items():
            self.items[str(wid)] = {"data": data, "fetched_at": now}
        self.save()

    def missing_or_stale(self, ids: list[str]) -> list[str]:
        return [str(i) for i in ids if self.is_stale(str(i))]
