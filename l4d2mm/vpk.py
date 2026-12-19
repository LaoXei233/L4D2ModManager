"""L4D2 addon VPK reader.

Parses VPK version 1/2 directory trees, reads addoninfo.txt and addonimage.jpg
from inside the VPK. Read-only; never writes to the game files.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

VPK_SIGNATURE = 0x55AA1234
DIR_ARCHIVE_INDEX = 0x7FFF
HEADER_SIZES = {1: 12, 2: 28}

ADDONINFO_NAME = "addoninfo.txt"
COVER_NAMES = ("addonimage.jpg", "addonimage.png", "addonimage.gif")


class VpkError(Exception):
    """Raised when a file is not a readable VPK."""


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


@dataclass
class VpkEntry:
    path: str  # normalized relative path, e.g. "models/foo.mdl"
    crc: int
    preload: bytes
    archive_index: int
    offset: int
    length: int  # bytes stored in archive, excluding preload

    @property
    def size(self) -> int:
        return len(self.preload) + self.length


@dataclass
class VpkSummary:
    entries_count: int
    addoninfo: dict
    has_cover: bool
    version: int


class VpkFile:
    """Read-only parser for a single VPK file."""

    def __init__(self, path):
        self.path = Path(path)
        self.version = 0
        self.header_size = 12
        self.tree_size = 0
        self.tree_end = 0
        self.entries: list[VpkEntry] = []
        self._index: dict[str, VpkEntry] = {}
        self._parse()

    # ------------------------------------------------------------------ parse
    def _parse(self) -> None:
        try:
            file_size = self.path.stat().st_size
            with open(self.path, "rb") as f:
                head = f.read(28)
                if len(head) < 12:
                    raise VpkError("文件过短")
                sig, version = struct.unpack_from("<II", head, 0)
                if sig != VPK_SIGNATURE:
                    raise VpkError("不是 VPK（签名不符）")
                if version not in HEADER_SIZES:
                    raise VpkError(f"不支持的 VPK 版本 {version}")
                header_size = HEADER_SIZES[version]
                (tree_size,) = struct.unpack_from("<I", head, 8)
                if tree_size <= 0 or header_size + tree_size > file_size:
                    raise VpkError("VPK 目录树大小异常")
                f.seek(header_size)
                tree = f.read(tree_size)
        except OSError as exc:
            raise VpkError(f"读取失败: {exc}") from exc

        self.version = version
        self.header_size = header_size
        self.tree_size = tree_size
        self.tree_end = header_size + tree_size
        self.entries = self._parse_tree(tree)
        for entry in self.entries:
            self._index.setdefault(entry.path.lower(), entry)

    @staticmethod
    def _parse_tree(tree: bytes) -> list[VpkEntry]:
        entries: list[VpkEntry] = []
        q = 0
        n = len(tree)

        def cstr() -> str:
            nonlocal q
            if q >= n:
                raise VpkError("目录树截断")
            end = tree.find(b"\x00", q)
            if end < 0:
                raise VpkError("目录树缺少终止符")
            raw = tree[q:end]
            q = end + 1
            return _decode(raw)

        while q < n:
            ext = cstr()
            if ext == "":
                break
            while q < n:
                folder = cstr()
                if folder == "":
                    break
                folder_norm = folder.strip(" /")
                while q < n:
                    name = cstr()
                    if name == "":
                        break
                    if q + 18 > n:
                        raise VpkError("目录项截断")
                    crc, preload_len, archive, offset, length = struct.unpack_from(
                        "<IHHII", tree, q
                    )
                    q += 16
                    (terminator,) = struct.unpack_from("<H", tree, q)
                    q += 2
                    if terminator != 0xFFFF:
                        raise VpkError("目录项结束标记错误")
                    if q + preload_len > n:
                        raise VpkError("预载数据截断")
                    preload = tree[q:q + preload_len]
                    q += preload_len
                    if folder_norm:
                        rel = f"{folder_norm}/{name}.{ext}"
                    else:
                        rel = f"{name}.{ext}"
                    entries.append(
                        VpkEntry(rel, crc, preload, archive, offset, length)
                    )
        return entries

    # ------------------------------------------------------------ lookup/read
    def find(self, path: str) -> Optional[VpkEntry]:
        return self._index.get(path.lower().strip("/"))

    def find_first(self, names: Iterable[str]) -> Optional[VpkEntry]:
        for name in names:
            entry = self.find(name)
            if entry is not None:
                return entry
        return None

    def _open_for_entry(self, entry: VpkEntry):
        if entry.archive_index in (DIR_ARCHIVE_INDEX, 0):
            return open(self.path, "rb"), self.tree_end + entry.offset
        base = self.path.stem
        if base.lower().endswith("_dir"):
            base = base[:-4]
        archive = self.path.with_name(f"{base}_{entry.archive_index:03d}.vpk")
        if not archive.is_file():
            raise VpkError(f"缺少分卷 {archive.name}")
        return open(archive, "rb"), entry.offset

    def read_entry(self, entry: VpkEntry, max_size: Optional[int] = None) -> bytes:
        limit = entry.size if max_size is None else min(entry.size, max_size)
        parts: list[bytes] = []
        if entry.preload:
            parts.append(entry.preload[:limit])
        remain = limit - sum(len(p) for p in parts)
        if remain > 0:
            fh, pos = self._open_for_entry(entry)
            try:
                fh.seek(pos)
                parts.append(fh.read(remain))
            finally:
                fh.close()
        return b"".join(parts)[:limit]


# ------------------------------------------------------------- addoninfo
_TOKEN_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|([^\s{}"]+)', re.S)


def _tokenize_kv(text: str) -> list[str]:
    tokens: list[str] = []
    for m in _TOKEN_RE.finditer(text):
        if m.group(1) is not None:
            tokens.append(m.group(1).replace('\\"', '"').replace("\\\\", "\\"))
        elif m.group(2) is not None:
            tokens.append(m.group(2))
        else:
            tokens.append(m.group(3))
    return tokens


def parse_addoninfo(raw: bytes) -> dict:
    """Parse L4D2 addoninfo.txt KeyValues text into a lowercase-key dict."""
    text = _decode(raw).lstrip("\ufeff")
    tokens = _tokenize_kv(text)
    info: dict[str, str] = {}
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("{", "}"):
            i += 1
            continue
        if i + 1 < len(tokens) and tokens[i + 1] == "{":
            # section header like "AddonInfo"
            i += 2
            continue
        if i + 1 < len(tokens):
            nxt = tokens[i + 1]
            if nxt not in ("{", "}"):
                info[tok.lower()] = nxt
                i += 2
                continue
        i += 1
    return info


def read_vpk_summary(path) -> VpkSummary:
    """Read entry count, addoninfo dict and cover presence from one VPK."""
    vpk = VpkFile(path)
    info_entry = vpk.find(ADDONINFO_NAME)
    info = parse_addoninfo(vpk.read_entry(info_entry, 64 * 1024)) if info_entry else {}
    cover = vpk.find_first(COVER_NAMES) is not None
    return VpkSummary(len(vpk.entries), info, cover, vpk.version)


def extract_embedded_cover(path, out_path: Path) -> Optional[Path]:
    """Extract addonimage.* from the VPK to out_path. Returns path or None."""
    vpk = VpkFile(path)
    entry = vpk.find_first(COVER_NAMES)
    if entry is None or entry.size > 16 * 1024 * 1024:
        return None
    suffix = Path(entry.path).suffix.lower() or ".jpg"
    target = Path(out_path).with_suffix(suffix)
    data = vpk.read_entry(entry)
    if not data:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.write_bytes(data)
    except OSError:
        return None
    return target
