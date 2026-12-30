#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""music_source_client.py — 音乐源客户端（真实后端：@VmomoVBot / MusicFinder / Let's Music）的异步客户端。

用途
----
用「用户 Telegram 账号的 session」（userbot 方式，不是 bot token）与目标 bot（默认真实后端 @VmomoVBot）
私聊，完成：

    搜索歌名  ->  得到 10 条候选 (Track)  ->  按 hash 取音频 (AudioResult，落盘)

设计目标
--------
* **自包含**：只依赖 Python 标准库 + ``telethon``（>= 1.42；开发环境实测 1.44）。
  不 import AstrBot，也不依赖任何第三方包。
* **单连接、串行操作**：一个 :class:`MusicSourceClient` 持有**一个** Telethon 连接，
  内部用 ``asyncio.Lock`` 把搜索/取歌/账户查询串行化（bot 对话本身是有状态的，
  并发发消息容易串回复）。多个 AstrBot 用户请共享同一个 client 实例。
* **回复关联**：bot 的回复**不带 reply_to**（实测 2026-12-28 所有回复
  ``reply_to=None``），因此关联靠三重约束：
    1) 发起请求前先取「当前最新消息 id」作为基线，只接受 id > 基线的**新**消息；
    2) 只接受来自目标 bot（默认真实后端 @VmomoVBot）的 **incoming** 消息（事件监听 + 低频 getHistory 兜底）；
    3) 内容特征：
       - 搜索结果：文本里的 ``🎗[ <query> ] Page : <n>`` 页脚回显查询词；
       - 音频：消息内联按钮 data 含请求的 hash（``lyric<hash>``/``hires<hash>``…）；
       - 音质：点击 ``<quality><hash>`` 回调后**新到**的、按钮含该 hash 的音频。
  这样用户手动和 bot 的对话（其它歌/其它查询）不会被误抓；极小概率的同 hash/同
  query 并发手动操作无法 100% 区分（见 docs/PROTOCOL.md「已知限制」）。
* **凭据只从参数 / 环境变量读取**，绝不写入代码、日志或异常信息：
    - ``MUSIC_SOURCE_SESSION`` 或 ``TG_SESSION``   Telethon session 文件路径
    - ``MUSIC_SOURCE_API_ID`` / ``TG_API_ID``       Telegram api_id
    - ``MUSIC_SOURCE_API_HASH`` / ``TG_API_HASH``   Telegram api_hash
    - ``MUSIC_SOURCE_DOWNLOAD_DIR``                 默认下载目录（也可用 dest_dir 覆盖）
    - ``MUSIC_SOURCE_BOT``                          目标 bot，默认 ``VmomoVBot``（真实后端）
* **超时 / 重试 / FLOOD_WAIT**：
    - Telegram ``FloodWaitError``：自动 sleep(retry_after+1) 后重试（有限次）；
      client 的 ``flood_sleep_threshold`` 默认 5s，超过 5s 的限流会抛到本模块的
      重试逻辑里记录并等待，而不是被 Telethon 静默吞掉；
    - 回复超时：默认再重试 1 次（``response_retries=1``）；
    - 下载：校验字节数（与文档 size 对比），写 ``.part`` 临时文件，成功后原子
      ``os.replace``；失败/超时会删除 ``.part``，不留垃圾。
* **不轮询轰炸**：实测 ``messages.getHistory`` 以 ~5 次/秒轮询会被 Telegram
  限流（单次阻塞 16–25s，Telethon 自动 sleep）。本客户端以 Telethon
  ``NewMessage`` 事件为主，兜底轮询从 1.2s 后才开始、周期 2.5s，一次请求通常
  0 次额外 getHistory。

典型用法
--------
::

    from music_source_client import MusicSourceClient

    client = MusicSourceClient(
        session_path="/path/to/main.session",
        api_id=..., api_hash=...,        # 或省略，从环境变量读
        download_dir="./music-source-downloads",
    )
    async with client:
        tracks = await client.search("ditto")
        print(tracks[0].title, tracks[0].artist, tracks[0].hash)
        audio = await client.fetch(tracks[0].hash, quality="mp3")
        print(audio.local_path, audio.size, audio.sha256)

CLI::

    export MUSIC_SOURCE_SESSION=/path/to/main.session
    export TG_API_ID=... TG_API_HASH=...
    python music_source_client.py search "ditto"
    python music_source_client.py fetch <hash> --quality mp3 --out /tmp/music-source
    python music_source_client.py e2e "ditto" --out /tmp/music-source --evidence-dir ./out
    python music_source_client.py account

契约细节 / 实测记录 / 已知限制见 ``docs/PROTOCOL.md``。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

try:  # pragma: no cover - import 失败时给出清晰提示
    from telethon import TelegramClient, events
    from telethon.errors import FloodWaitError, PeerFloodError, TimedOutError
    from telethon.tl.functions.messages import GetBotCallbackAnswerRequest
except Exception as _exc:  # pragma: no cover
    raise SystemExit(
        "music_source_client 需要 telethon>=1.42（仅此一个第三方依赖）："
        f"import telethon 失败: {_exc!r}"
    )

__all__ = [
    "MusicSourceClient",
    "Track",
    "AudioResult",
    "MusicSourceError",
    "MusicSourceConfigError",
    "MusicSourceAuthError",
    "MusicSourceConnectionError",
    "MusicSourceTimeout",
    "MusicSourceRateLimit",
    "MusicSourceNotFound",
    "MusicSourceQualityUnavailable",
    "MusicSourcePageBoundary",
    "MusicSourceProtocolError",
    "MusicSourceDownloadError",
    "parse_search_message",
    "parse_available_qualities",
    "extract_lyrics_body",
    "normalize_hash",
    "normalize_quality",
    "redact_text",
    "redact_obj",
    "sanitize_filename",
    "main",
]

log = logging.getLogger("music_source_client")

# ---------------------------------------------------------------------------
# 常量（全部来自 2026-12-28 实测，详见 docs/PROTOCOL.md）
# ---------------------------------------------------------------------------

DEFAULT_SOURCE_BOT = "VmomoVBot"

#: 单条搜索结果链接（真实后端 @VmomoVBot）：https://t.me/VmomoVBot?start=id-<32hex>
RESULT_LINK_RE = re.compile(r"https?://t\.me/[A-Za-z0-9_]+\?start=id-([0-9a-fA-F]{32})")
HASH_RE = re.compile(r"^[0-9a-f]{32}$")
PAGE_FOOTER_RE = re.compile(r"🎗\s*\[\s*(?P<q>.*?)\s*\]\s*Page\s*:\s*(?P<page>\d+)")
TYPE_RE = re.compile(r"Type:\s*([A-Za-z0-9_+\-]+)")
DURATION_RE = re.compile(r"Duration:\s*(\d{1,3}):(\d{2})")
SIZE_RE = re.compile(r"Size:\s*([0-9.]+\s*[KMG]?)")
ALBUM_RE = re.compile(r"^Album:\s*(.+)$", re.M)
ARTIST_LINE_RE = re.compile(r"^Artist:\s*(.+)$", re.M)
BR_RE = re.compile(r"Br:\s*(\d+)\s*k", re.I)

#: 无结果 / 找不到 类回复（2026-12-28 未实测到真正无结果——模糊搜索总能返回结果；
#: 这些词按常见形态预留，命中且没有 Page 页脚时视为 0 条结果）。
NO_RESULT_RE = re.compile(
    r"未找到|找不到|没有找到|搜不到|搜索不到|无结果|没有相关|暂无相关|暂无结果|没有搜到"
)

#: bot 文本层面的限流 / 错误 / 权限提示
RATE_LIMIT_RE = re.compile(
    r"频繁|操作过快|请求过快|稍后再试|稍后重试|冷却|太快|限流|次数过多|已达上限|超出限制|请稍等"
    r"|请勿重复|重复请求|repeatedly|same song"
)
NOT_FOUND_RE = re.compile(
    r"未找到|找不到|没有找到|无结果|搜索不到|没有相关|暂无相关|不存在|已下架|资源失效|失效|没有这首|没有该"
)
QUALITY_GATE_RE = re.compile(
    r"开通|会员|VIP|vip|积分|付费|无损|升级|购买|权限|体验"
)
FAIL_RE = re.compile(r"失败|出错|错误|无法|不能|不支持|不足|请先|非法|异常|超时")

#: 出现这些文本时认为「bot 已经给了文字答复，不会再有音频」，等待 ``hint_grace``
#: 秒后若仍无音频则按文本分类报错（首次点 flac 时 bot 会先发 2 条开通/体验提示，
#: 2–3 秒后才发音频，因此 grace 默认 8 秒，避免误判）。
_ERROR_HINT_RE = re.compile(
    "|".join(
        [
            RATE_LIMIT_RE.pattern,
            NOT_FOUND_RE.pattern,
            QUALITY_GATE_RE.pattern,
            FAIL_RE.pattern,
            r"欢迎使用 MusicFinder",
        ]
    )
)

#: 音质参数 -> (按钮 data 前缀, 期望 mime 家族, 说明)。
#: 实测（2026-12-28）：
#:   mp3   : audio/mpeg, 3,068,588 B, "Type: mp3"            （默认，/start 直接返回）
#:   hq    : audio/mpeg, 7,559,703 B, "Br: 320k"             （按钮 "HQ"）
#:   flac  : audio/x-flac, 24,323,002 B, "Type: flac"        （按钮 "SQ"）
#:   hires : audio/x-flac, 38,881,286 B, "Br: 2000k Type: flac"（按钮 "Hi-Res"）
QUALITY_BUTTON_PREFIX = {"mp3": None, "hq": "hq", "hires": "hires", "flac": "flac"}
_QUALITY_ALIASES = {
    "mp3": "mp3",
    "hq": "hq",
    "high": "hq",
    "hires": "hires",
    "hi-res": "hires",
    "hi_res": "hires",
    "high-res": "hires",
    "flac": "flac",
    "sq": "flac",
    "lossless": "flac",
}
_FLAC_MIMES = {"audio/x-flac", "audio/flac", "audio/x-flac+ogg"}
_MPEG_FAMILY_MIMES = {
    "audio/mpeg",
    "audio/mp4",
    "audio/x-m4a",
    "audio/aac",
    "audio/x-aac",
    "audio/ogg",
}
_MIME_EXT = {
    "audio/mpeg": "mp3",
    "audio/x-flac": "flac",
    "audio/flac": "flac",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
}
#: 32 位 hex hash 在 bot 回调 data 里的前缀（lyric/favorite/hires/hq/flac 均为 "<cmd><hash>"）
_HASH_BUTTON_PREFIXES = ("hires", "hq", "flac", "lyric", "favorite", "play")
_PAGE_BUTTON_PREFIX = "pageTo"

#: 不随对象打印的敏感配置名
_SENSITIVE_KEYS = {"api_hash", "api_id", "token", "password", "session_path"}


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class MusicSourceError(Exception):
    """所有 music_source_client 异常的基类。"""


class MusicSourceConfigError(MusicSourceError):
    """配置缺失 / session 文件不存在 / 参数非法。"""


class MusicSourceAuthError(MusicSourceError):
    """Telegram user session 未登录或已失效。"""


class MusicSourceConnectionError(MusicSourceError):
    """连接 Telegram 失败（网络、api_id/api_hash、协议错误等）。"""


class MusicSourceTimeout(MusicSourceError):
    """等待 bot 回复超时。"""


class MusicSourceRateLimit(MusicSourceError):
    """Telegram FLOOD_WAIT / PEER_FLOOD，或 bot 文本层面的「操作频繁」。"""

    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


class MusicSourceNotFound(MusicSourceError):
    """搜索无结果 / 歌曲资源不存在 / start payload 被回退为欢迎语。"""


class MusicSourceQualityUnavailable(MusicSourceError):
    """请求的音质按钮不存在，或 bot 提示需要开通会员/积分（权限门槛）。"""

    def __init__(self, message: str, available: Optional[Sequence[str]] = None):
        super().__init__(message)
        self.available = list(available or [])


class MusicSourcePageBoundary(MusicSourceError):
    """翻页已到边界：当前搜索消息上没有更前/更后的页（没有 Prev/Next 按钮）。"""

    def __init__(self, page: int, direction: int = 1):
        self.page = int(page)
        self.direction = 1 if int(direction) >= 0 else -1
        super().__init__("已经是最后一页了" if self.direction > 0 else "已经是第一页了")


class MusicSourceProtocolError(MusicSourceError):
    """bot 返回了无法识别 / 不符合预期的内容。"""


class MusicSourceDownloadError(MusicSourceError):
    """音频下载失败（超时、字节数不符、文件不可写等）。"""


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass
class Track:
    """一条搜索结果。"""

    index: int  # 列表序号 1..10
    title: str
    artist: str
    hash: str  # 32 位 hex，取歌/回调的键
    raw_link: str  # t.me/VmomoVBot?start=id-<hash>（真实后端默认 bot 的链接格式）
    query: str = ""
    page: int = 1
    message_id: Optional[int] = None
    raw: dict = field(default_factory=dict, repr=False)

    def to_dict(self, redact: bool = True) -> dict:
        d = {
            "index": self.index,
            "title": self.title,
            "artist": self.artist,
            "hash": self.hash,
            "raw_link": self.raw_link,
            "query": self.query,
            "page": self.page,
            "message_id": self.message_id,
        }
        if self.raw:
            d["raw"] = redact_obj(self.raw) if redact else self.raw
        return d


@dataclass
class AudioResult:
    """取到的音频（mp3 / hq / flac / hires）。"""

    title: str
    artist: str
    duration: Optional[int]  # 秒；flac 的文档属性 duration=0，此时回退解析文本 "Duration: mm:ss"
    quality: str  # 请求的音质：mp3 | hq | hires | flac
    mime: str
    size: int  # 字节数（= 下载后文件大小）
    local_path: Optional[str]  # 本地绝对路径（download=False 时为 None）
    file_name: Optional[str]  # bot 给出的原始文件名
    raw: dict = field(default_factory=dict, repr=False)
    sha256: Optional[str] = None
    album: Optional[str] = None
    type_label: Optional[str] = None  # 文本里的 "Type: xxx"（hq 无 Type，有 "Br: 320k"）
    bitrate_label: Optional[str] = None  # 文本里的 "Br: 2000k" / "Br: 320k"
    detected_quality: Optional[str] = None  # 由 mime + 文本/文件名推断的实际音质
    track_hash: str = ""
    message_id: Optional[int] = None
    track: Optional[Track] = field(default=None, repr=False)
    #: 源音频消息按钮上可用的音质档位（仅 hires/hq/flac 子集，按 Hi-Res→HQ→SQ 顺序；不含 mp3）。
    available_qualities: list[str] = field(default_factory=list)
    #: 原始基础 mp3 音频消息的 id（用于发完后切回 MP3 / 作为歌词/音质切换锚点）。
    base_message_id: Optional[int] = None

    def to_dict(self, redact: bool = True) -> dict:
        d = {
            "title": self.title,
            "artist": self.artist,
            "duration": self.duration,
            "quality": self.quality,
            "mime": self.mime,
            "size": self.size,
            "local_path": self.local_path,
            "file_name": self.file_name,
            "sha256": self.sha256,
            "album": self.album,
            "type_label": self.type_label,
            "bitrate_label": self.bitrate_label,
            "detected_quality": self.detected_quality,
            "track_hash": self.track_hash,
            "message_id": self.message_id,
            "available_qualities": list(self.available_qualities),
            "base_message_id": self.base_message_id,
        }
        if self.track is not None:
            d["track"] = self.track.to_dict(redact=redact)
        if self.raw:
            d["raw"] = redact_obj(self.raw) if redact else self.raw
        return d


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _norm(s: str) -> str:
    """查询词归一化：折叠空白 + casefold（用于和 bot 页脚回显比对）。"""
    return " ".join((s or "").split()).casefold()


def _raw_text(msg: Any) -> str:
    raw = getattr(msg, "raw_text", None)
    if raw is None:
        raw = getattr(msg, "message", None)
    return raw or ""


def _fmt_text(msg: Any) -> str:
    return getattr(msg, "text", None) or ""


def _utf16_slice(text: str, offset: int, length: int) -> str:
    """按 Telegram 实体的 UTF-16 code unit 偏移切 Python 字符串。"""
    try:
        data = text.encode("utf-16-le")
        return data[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="replace")
    except Exception:
        return ""


def _utf16_to_py_index(text: str, units: int) -> int:
    """UTF-16 code unit 偏移 -> Python str 下标。"""
    if units <= 0:
        return 0
    try:
        data = text.encode("utf-16-le")
        return len(data[: units * 2].decode("utf-16-le", errors="ignore"))
    except Exception:
        return units


def _index_from_prefix(prefix: str) -> Optional[int]:
    """解析列表行首序号：1️⃣..9️⃣ / 🔟。返回 1..10 或 None。"""
    p = (prefix or "").strip()
    if not p:
        return None
    if p.startswith("🔟"):
        return 10
    m = re.match(r"^([1-9])\ufe0f?\u20e3", p)
    if m:
        return int(m.group(1))
    return None


def _iter_buttons(msg: Any) -> list:
    rm = getattr(msg, "reply_markup", None)
    out = []
    for row in getattr(rm, "rows", None) or []:
        for b in getattr(row, "buttons", None) or []:
            out.append(b)
    return out


def _decode_data(data: Any) -> Optional[str]:
    if data is None:
        return None
    if isinstance(data, bytes):
        try:
            return data.decode("utf-8")
        except Exception:
            return data.decode("utf-8", errors="replace")
    return str(data)


def button_data_list(msg: Any) -> list[str]:
    """消息内联按钮的 data（字符串）列表。URL 按钮没有 data，不在其中。"""
    out = []
    for b in _iter_buttons(msg):
        d = _decode_data(getattr(b, "data", None))
        if d is not None:
            out.append(d)
    return out


def button_dump(msg: Any) -> list[dict]:
    """按钮结构化快照（用于 raw / 证据）。"""
    out = []
    for b in _iter_buttons(msg):
        d = {"cls": type(b).__name__, "text": getattr(b, "text", None)}
        url = getattr(b, "url", None)
        data = getattr(b, "data", None)
        if url is not None:
            d["url"] = url
        if data is not None:
            d["data"] = _decode_data(data)
        out.append(d)
    return out


def _page_button_data(
    buttons: Sequence[dict], target_page: int, direction: int = 1
) -> Optional[str]:
    """从按钮快照里找目标页的翻页按钮 data。

    实测（2026-12-29）：真实后端 ``@VmomoVBot`` 的搜索结果消息翻页按钮是
    ``Next``（data=``pageTo<N+1>@@<num>@@<uid>``）与 ``Prev``（``pageTo<N-1>@@...``）；
    点它后 bot **原地编辑**同一条消息（页脚 ``Page : N``、按钮换成新一页）。
    优先按 `pageTo<target>@@` 精确匹配；找不到再按按钮文字（Next/下一页/Prev/上一页）
    兜底；都没有返回 None。
    """
    target = int(target_page)
    prefix = f"{_PAGE_BUTTON_PREFIX}{target}@@"
    cands = [
        b
        for b in buttons or []
        if str(b.get("data") or "").startswith(_PAGE_BUTTON_PREFIX)
    ]
    for b in cands:
        if str(b.get("data") or "").startswith(prefix):
            return str(b["data"])
    labels = (
        ("next", "下一页", "下页", "下一頁")
        if int(direction) >= 0
        else ("prev", "previous", "上一页", "上页", "上一頁")
    )
    for b in cands:
        text = str(b.get("text") or "").strip().lower()
        if any(lbl in text for lbl in labels):
            return str(b["data"])
    return None


def _media_kind(msg: Any) -> Optional[str]:
    """'audio' | 'document' | 'photo' | 'webpage' | 其它类名 | None。"""
    media = getattr(msg, "media", None)
    if media is None:
        return None
    doc = getattr(media, "document", None)
    if doc is not None:
        mime = (getattr(doc, "mime_type", "") or "").lower()
        return "audio" if mime.startswith("audio/") else "document"
    name = type(media).__name__
    if name == "MessageMediaWebPage":
        return "webpage"
    if name == "MessageMediaPhoto":
        return "photo"
    return name


def _doc_info(msg: Any) -> Optional[dict]:
    media = getattr(msg, "media", None)
    doc = getattr(media, "document", None) if media is not None else None
    if doc is None:
        return None
    attrs = []
    for a in getattr(doc, "attributes", None) or []:
        ad = {"cls": type(a).__name__}
        for k in ("file_name", "duration", "title", "performer"):
            v = getattr(a, k, None)
            if v is not None:
                ad[k] = v
        attrs.append(ad)
    return {
        "id": getattr(doc, "id", None),
        "mime": getattr(doc, "mime_type", None),
        "size": getattr(doc, "size", None),
        "dc": getattr(doc, "dc_id", None),
        "attrs": attrs,
    }


def _file_info(msg: Any) -> Optional[dict]:
    f = getattr(msg, "file", None)
    if f is None:
        return None
    return {
        "name": getattr(f, "name", None),
        "mime": getattr(f, "mime_type", None),
        "size": getattr(f, "size", None),
        "duration": getattr(f, "duration", None),
        "title": getattr(f, "title", None),
        "performer": getattr(f, "performer", None),
    }


def message_dump(msg: Any) -> dict:
    """消息的结构化快照（用于 raw / 证据；默认可能含自己的 uid，输出前请用 redact_obj）。"""
    d = {
        "id": getattr(msg, "id", None),
        "date": msg.date.astimezone().isoformat() if getattr(msg, "date", None) else None,
        "out": getattr(msg, "out", None),
        "reply_to": (
            msg.reply_to.reply_to_msg_id
            if getattr(msg, "reply_to", None) is not None
            else None
        ),
        "raw_text": _raw_text(msg),
    }
    rm = getattr(msg, "reply_markup", None)
    if rm is not None:
        d["buttons"] = button_dump(msg)
    doc = _doc_info(msg)
    if doc is not None:
        d["media"] = "document"
        d["doc"] = doc
    elif getattr(msg, "media", None) is not None:
        d["media"] = type(msg.media).__name__
    f = _file_info(msg)
    if f is not None:
        d["file"] = f
    ents = []
    for e in getattr(msg, "entities", None) or []:
        ed = {"cls": type(e).__name__}
        for k in ("offset", "length", "url", "user_id"):
            v = getattr(e, k, None)
            if v is not None:
                ed[k] = v
        ents.append(ed)
    if ents:
        d["entities"] = ents
    return d


def _audio_mime(msg: Any) -> str:
    doc = _doc_info(msg)
    return (doc or {}).get("mime") or ""


def _audio_hash_in_buttons(msg: Any, track_hash: str) -> bool:
    """音频消息的内联按钮是否带有该 hash（lyric/favorite/hires/hq/flac 均带）。"""
    h = track_hash.lower()
    for d in button_data_list(msg):
        if d.endswith(h) and d[: -len(h)] in _HASH_BUTTON_PREFIXES:
            return True
    return False


def _is_audio_for(msg: Any, track_hash: str) -> bool:
    """是否为「属于该 hash 的音频消息」。

    * 必须是 audio/* 文档；
    * 按钮 data 必须含该 hash（实测所有音频消息都有 lyric/favorite/...<hash> 按钮）；
    * 若消息没有任何内联按钮（异常降级），退化为要求文本以 "Artist:" 开头。
    """
    if _media_kind(msg) != "audio":
        return False
    btns = button_data_list(msg)
    if btns:
        return _audio_hash_in_buttons(msg, track_hash)
    return _raw_text(msg).lstrip().startswith("Artist:")


def _detect_quality(msg: Any) -> Optional[str]:
    """由 mime + 文本/文件名推断实际音质（仅用于记录/校验，不作为强约束）。"""
    mime = _audio_mime(msg).lower()
    raw = _raw_text(msg)
    fname = (_file_info(msg) or {}).get("name") or ""
    fn = fname.lower()
    if mime in _FLAC_MIMES:
        # hires 文本： "Size: 37.08M  Br: 2000k  Type: flac"；flac 文本无 Br
        br = BR_RE.search(raw)
        if br and int(br.group(1)) >= 1500:
            return "hires"
        if "hi-res" in fn or "hires" in fn:
            return "hires"
        return "flac"
    if mime in _MPEG_FAMILY_MIMES:
        br = BR_RE.search(raw)
        if (br and int(br.group(1)) >= 256) or "-hq." in fn or "_hq." in fn:
            return "hq"
        return "mp3"
    return None


def _mime_family_ok(mime: str, quality: str) -> bool:
    m = (mime or "").lower()
    if quality in ("flac", "hires"):
        return m in _FLAC_MIMES
    return m in _MPEG_FAMILY_MIMES


def _pick_quality_audio(
    quality: str,
    track_hash: str,
    messages: Sequence[Any],
    hash_matched: Any = None,
) -> tuple[Any, dict]:
    """从音质回调后 bot 新发的消息里挑出最终音频（兼容一次回多个专辑版本）。

    实测（2026-12-29，点歌 Peaches，hash ``1d21750e…``）：基础音频消息只有 ``SQ`` 按钮；
    点 SQ 后 bot 连续回 3 条音频：

    * 350  ``audio/x-flac``  71.21M  hash ``460d3c09…``（专辑 Peaches 的真 FLAC）
    * 351  ``audio/x-flac``  20.87M  hash ``ae3fba4d…``（专辑 Justice 中国豪华特别版的真 FLAC）
    * 352  ``audio/mpeg``     7.64M  hash ``1d21750e…``（与 base mp3 字节完全相同，文本却写 ``Type: flac``）

    旧逻辑只认「按钮含原 hash」→ 选到 352 → mime 校验失败 → 误报协议异常。这里改为：

    1. 先看 mime 家族匹配（真 flac/hires 或 mpeg）的候选；
    2. 其中 hash 匹配优先，其次 ``_detect_quality`` 与请求一致优先，再按体积小（下载快）优先；
    3. 没有 mime 匹配的：退回 hash 匹配的那条（伪 FLAC，由上层按实际 mime 降级）；
    4. 再没有则取第一条音频。

    返回 ``(msg | None, info)``；``info`` 含 ``candidates`` / ``hash_matched`` / ``family_ok`` 等。
    """
    h = (track_hash or "").lower()
    audios = [m for m in messages or [] if _media_kind(m) == "audio"]
    cands: list[dict] = []
    for m in audios:
        mime = _audio_mime(m)
        size = int((_doc_info(m) or {}).get("size") or 0)
        cands.append(
            {
                "msg": m,
                "id": getattr(m, "id", None),
                "mime": mime,
                "size": size,
                "detected": _detect_quality(m) or "",
                "hash_matched": _audio_hash_in_buttons(m, h),
                "family_ok": _mime_family_ok(mime, quality),
            }
        )
    info: dict[str, Any] = {
        "candidates": [
            {k: c[k] for k in ("id", "mime", "size", "detected", "hash_matched", "family_ok")}
            for c in cands
        ]
    }
    fam = [c for c in cands if c["family_ok"]]
    if fam:
        fam.sort(
            key=lambda c: (
                not c["hash_matched"],
                not (c["detected"] == quality),
                c["size"] or 10**12,
                c["id"] or 0,
            )
        )
        chosen = fam[0]
    else:
        hm = [c for c in cands if c["hash_matched"]]
        chosen = hm[0] if hm else (cands[0] if cands else None)
    if chosen is None:
        if hash_matched is not None and _media_kind(hash_matched) == "audio":
            return hash_matched, info
        return None, info
    info.update(
        {
            "chosen_message_id": chosen["id"],
            "chosen_mime": chosen["mime"],
            "chosen_size": chosen["size"],
            "hash_matched": bool(chosen["hash_matched"]),
            "family_ok": bool(chosen["family_ok"]),
            "detected_quality": chosen["detected"],
        }
    )
    return chosen["msg"], info


def normalize_quality(quality: str) -> str:
    """把用户输入的音质名归一化为 mp3 / hq / hires / flac。"""
    q = (quality or "mp3").strip().lower()
    if q not in _QUALITY_ALIASES:
        raise MusicSourceConfigError(
            f"不支持的 quality={quality!r}；可选：mp3 / hq / hires / flac（别名 sq=flac, hi-res=hires）"
        )
    return _QUALITY_ALIASES[q]


def normalize_hash(value: str) -> str:
    """接受 32 位 hex / ``id-<hash>`` / ``play<hash>`` / t.me 链接，返回小写 32 位 hex。"""
    s = str(value or "").strip()
    m = re.search(r"start=id-([0-9a-fA-F]{32})", s)
    if m:
        return m.group(1).lower()
    m = re.match(r"^(?:play|id-)?([0-9a-fA-F]{32})$", s)
    if m:
        return m.group(1).lower()
    raise MusicSourceConfigError(
        f"无效的 track hash: {value!r}（应为 32 位 hex，或 id-<hash> / t.me/<bot>?start=id-<hash> 链接）"
    )


def sanitize_filename(name: Optional[str], fallback: str = "audio.bin", max_len: int = 150) -> str:
    """把 bot 给的文件名变成安全的单层文件名（保留中文/Unicode，去掉路径分隔符与控制字符）。"""
    n = (name or "").replace("\\", "/").split("/")[-1]
    n = "".join(ch for ch in n if ch >= " " and ch != "\x7f")
    n = n.strip().strip(".").strip()
    if not n:
        n = fallback
    if len(n) > max_len:
        stem, dot, ext = n.rpartition(".")
        if dot and 0 < len(ext) <= 8:
            n = stem[: max_len - len(ext) - 1] + "." + ext
        else:
            n = n[:max_len]
    return n or fallback


def _redact_patterns(uid: Optional[str] = None) -> list[tuple[re.Pattern, str]]:
    pats: list[tuple[re.Pattern, str]] = []
    if uid:
        pats.append((re.compile(re.escape(str(uid))), "<USER_ID>"))
    pats.extend(
        [
            (re.compile(r"close@\d+"), "close@<USER_ID>"),
            (re.compile(r"(@@)\d+"), r"\1<USER_ID>"),
            (re.compile(r"(用户\s*ID[：:]\s*)\d+"), r"\1<USER_ID>"),
            (re.compile(r"(Telegram\s*ID[：:]?\s+)\d+"), r"\1<USER_ID>"),
            (re.compile(r"(Telegram\s*ID[：:]\s*)\d+"), r"\1<USER_ID>"),
            (re.compile(r"(?i)\b(api[_-]?hash|token|password|passwd)\b\s*[=:]\s*\S+"), r"\1=<REDACTED>"),
            (re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b"), "<BOT_TOKEN>"),
        ]
    )
    return pats


def redact_text(text: Any, uid: Optional[str] = None) -> Any:
    """脱敏：用户 id（close@uid / @@uid / 用户 ID：uid）、疑似 token、api_hash。"""
    if not isinstance(text, str):
        return text
    out = text
    for pat, repl in _redact_patterns(uid):
        out = pat.sub(repl, out)
    return out


def redact_obj(obj: Any, uid: Optional[str] = None) -> Any:
    """递归脱敏 dict/list/str（用于 CLI --json 与证据文件）。"""
    if isinstance(obj, str):
        return redact_text(obj, uid)
    if isinstance(obj, dict):
        return {k: redact_obj(v, uid) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, uid) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# 解析：搜索结果
# ---------------------------------------------------------------------------


def _play_button_map(msg: Any) -> dict[str, dict]:
    """{hash: {'index': n|None, 'text': ...}}，来自 ``play<hash>`` 回调按钮。"""
    out: dict[str, dict] = {}
    for b in _iter_buttons(msg):
        data = _decode_data(getattr(b, "data", None))
        if not data or not data.startswith("play"):
            continue
        h = data[4:].strip().lower()
        if not HASH_RE.match(h):
            continue
        text = getattr(b, "text", None) or ""
        m = re.match(r"^\s*(\d+)", text)
        out[h] = {"index": int(m.group(1)) if m else None, "text": text}
    return out


def parse_search_message(msg: Any, query: str = "") -> list[Track]:
    """从 bot 的搜索结果列表消息中解析出 Track 列表。

    解析优先级：
    1. ``MessageEntityTextUrl`` 实体：url 形如 ``...?start=id-<32hex>``，title 是实体覆盖的
       原文；artist 是 title 后 `` - `` 到行尾的内容（用 UTF-16 偏移精确切分）；
    2. 若实体缺失，退回解析格式化文本里的 markdown 链接 ``[title](url) - __artist__``；
    3. 若链接也缺失，退回按原始行 ``1️⃣ 标题 - 歌手`` + 顺序配对 ``play<hash>`` 按钮。

    广告行（列表顶部带链接的第一行）不会被误收：只认 ``start=id-<32hex>`` 的链接。
    """
    raw = _raw_text(msg)
    fmt = _fmt_text(msg)
    tracks: list[Track] = []
    seen: set[str] = set()
    play = _play_button_map(msg)
    page = 1
    mpage = PAGE_FOOTER_RE.search(raw)
    if mpage:
        page = int(mpage.group("page"))
    message_id = getattr(msg, "id", None)

    def _add(index: Optional[int], title: str, artist: str, h: str, url: str, ordinal: int) -> None:
        h = h.lower()
        if h in seen:
            return
        seen.add(h)
        idx = index if isinstance(index, int) and index > 0 else ordinal
        tracks.append(
            Track(
                index=idx,
                title=(title or "").strip(),
                artist=(artist or "").strip(),
                hash=h,
                raw_link=url or f"https://t.me/{DEFAULT_SOURCE_BOT}?start=id-{h}",
                query=query,
                page=page,
                message_id=message_id,
            )
        )

    # --- 1) TextUrl 实体（首选，最精确） ---------------------------------
    for e in getattr(msg, "entities", None) or []:
        url = getattr(e, "url", None)
        if not url:
            continue
        mm = RESULT_LINK_RE.search(url)
        if not mm:
            continue
        h = mm.group(1).lower()
        offset = int(getattr(e, "offset", 0) or 0)
        length = int(getattr(e, "length", 0) or 0)
        title = _utf16_slice(raw, offset, length) or ""
        py_end = _utf16_to_py_index(raw, offset + length)
        tail = raw[py_end:].split("\n", 1)[0] if py_end <= len(raw) else ""
        m_artist = re.match(r"^\s*-\s*(.*?)\s*$", tail)
        artist = m_artist.group(1) if m_artist else ""
        py_start = _utf16_to_py_index(raw, offset)
        line_start = raw.rfind("\n", 0, py_start) + 1
        prefix = raw[line_start:py_start]
        index = _index_from_prefix(prefix)
        if index is None and h in play:
            index = play[h].get("index")
        _add(index, title, artist, h, url, len(tracks) + 1)

    # --- 2) 格式化文本里的 markdown 链接（实体缺失时兜底） -----------------
    if not tracks and fmt:
        for mm in re.finditer(
            r"\[([^\]]+)\]\((https?://t\.me/[^)\s]+\?start=id-([0-9a-fA-F]{32}))\)\s*-\s*__(.+?)__",
            fmt,
        ):
            title, url, h, artist = mm.group(1), mm.group(2), mm.group(3), mm.group(4)
            # 行首序号/序号在 markdown 里仍可见：向前找行首
            line_start = fmt.rfind("\n", 0, mm.start()) + 1
            prefix = fmt[line_start : mm.start()]
            index = _index_from_prefix(prefix)
            _add(index, title, artist, h, url, len(tracks) + 1)

    # --- 3) 原始行 + play 按钮顺序配对（最后兜底） ---------------------------
    if not tracks and raw:
        play_order = [
            (h, info)
            for h, info in sorted(
                play.items(), key=lambda kv: (kv[1].get("index") or 99, kv[0])
            )
        ]
        ordinal = 0
        for m in re.finditer(
            r"(?m)^(?:(?P<num>[1-9])\ufe0f?\u20e3|🔟)\s*(?P<rest>.+?)\s*$", raw
        ):
            ordinal += 1
            num = int(m.group("num")) if m.group("num") else 10
            rest = m.group("rest")
            if " - " in rest:
                title, artist = rest.split(" - ", 1)
            else:
                title, artist = rest, ""
            if ordinal <= len(play_order):
                h, _info = play_order[ordinal - 1]
                _add(num, title, artist, h, "", ordinal)
            else:
                break
        if tracks:
            # 序号未解析时也补齐 raw_link
            for t in tracks:
                if not t.raw_link or "start=id-" not in t.raw_link:
                    t.raw_link = f"https://t.me/{DEFAULT_SOURCE_BOT}?start=id-{t.hash}"

    tracks.sort(key=lambda t: (t.index, ))
    return tracks


def _is_search_reply(msg: Any, query_norm: str) -> bool:
    """判断一条 incoming 消息是否为本次 query 的搜索结果回复。"""
    if _media_kind(msg) == "audio":
        return False
    raw = _raw_text(msg)
    if not raw:
        return False
    m = PAGE_FOOTER_RE.search(raw)
    if m:
        # 页脚回显查询词：[ 周杰伦 ] Page : 1；只有回显一致才认，避免误抓别人/别的查询
        return _norm(m.group("q")) == query_norm
    if NO_RESULT_RE.search(raw) and "Page :" not in raw:
        return True
    return False


def _parse_audio_text(raw: str) -> dict:
    """解析音频消息文本里的元数据行。"""
    out: dict[str, Any] = {}
    m = ALBUM_RE.search(raw)
    if m:
        out["album"] = m.group(1).strip()
    m = ARTIST_LINE_RE.search(raw)
    if m:
        out["artist"] = m.group(1).strip()
    m = TYPE_RE.search(raw)
    if m:
        out["type"] = m.group(1).strip().lower()
    m = BR_RE.search(raw)
    if m:
        out["br"] = f"{m.group(1)}k"
    m = DURATION_RE.search(raw)
    if m:
        try:
            out["duration"] = int(m.group(1)) * 60 + int(m.group(2))
        except Exception:
            pass
    m = SIZE_RE.search(raw)
    if m:
        out["size_text"] = m.group(1).strip()
    return out


#: 音频消息按钮上的音质前缀（Hi-Res / HQ / SQ）固定顺序。
_AVAILABLE_QUALITY_ORDER = ("hires", "hq", "flac")


def parse_available_qualities(msg_or_data: Any) -> list[str]:
    """从源音频消息的内联按钮（或 data 列表）解析可用音质，固定返回 ``hires/hq/flac`` 子集。

    识别 ``hires<hash>`` / ``hq<hash>`` / ``flac<hash>``（hash 为 32 位 hex）；其余按钮
    （close/lyric/favorite/play/pageTo）忽略。接受 message 对象、data 字符串、data 列表、
    button_dump 样式 dict 列表或 None。
    """
    if msg_or_data is None:
        return []
    if isinstance(msg_or_data, str):
        items: list[Any] = [msg_or_data]
    elif isinstance(msg_or_data, (bytes, bytearray)):
        items = [msg_or_data.decode("utf-8", "ignore")]
    elif isinstance(msg_or_data, dict):
        items = [msg_or_data.get("data")]
    elif isinstance(msg_or_data, (list, tuple, set)):
        items = list(msg_or_data)
    else:
        items = button_data_list(msg_or_data)
    found: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            item = item.get("data")
        if isinstance(item, (bytes, bytearray)):
            item = item.decode("utf-8", "ignore")
        if not isinstance(item, str):
            continue
        for q in _AVAILABLE_QUALITY_ORDER:
            if re.fullmatch(re.escape(q) + r"[0-9a-fA-F]{32}", item):
                found.add(q)
                break
    return [q for q in _AVAILABLE_QUALITY_ORDER if q in found]


#: 源 bot 在歌词末尾追加的下载提示（措辞随歌词长度/版本不同）。已实测：
#: - ``点击下方 📄 图标可下载歌词文件。``（常规歌词，如「我会等」「晴天」）
#: - ``完整歌词较长，请点击 📄 下载歌词文件。``（长歌词，如 Magnetic — ILLIT）
#: 两者都是源端引导，插件统一用「===后续歌词已截断===」+「lrc」入口替代，不应展示给用户。
_LYRIC_HINT_LINE_RE = re.compile(
    r"^(?:[^\n]*📄[^\n]*(?:歌词文件|完整歌词|歌词|lyric|lrc)[^\n]*"
    r"|(?:点击下方|完整歌词较长|歌词较长)[^\n]*(?:下载|获取)[^\n]*)$",
    re.I,
)
_LYRIC_TAG_RE = re.compile(r"</?(?:b|i|u|strong|em|code|pre)>", re.I)


def _strip_trailing_lyric_hints(text: str) -> str:
    """去掉歌词末尾的源端下载提示行（含其前后的空行；可连续多行）。"""
    lines = text.split("\n")
    while lines:
        last = lines[-1].strip()
        if not last or _LYRIC_HINT_LINE_RE.match(last):
            lines.pop()
            continue
        break
    return "\n".join(lines)


def extract_lyrics_body(raw_text: str) -> str:
    """从源 bot 编辑后的音频 caption 中提取歌词正文。

    格式（实测）：``base caption + "\\n\\n" + 歌词 body + "\\n\\n<源端下载提示>``；
    提示可能是 ``点击下方 📄 图标可下载歌词文件。`` 或 ``完整歌词较长，请点击 📄 下载歌词文件。``
    等（见 ``_LYRIC_HINT_LINE_RE``）。无 ``\\n\\n``（即 base caption）→ 返回 ``""``；
    去掉尾部提示/空行与 ``<b>`` 等字面标签；保留正文内的标题/制作信息行。
    """
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _strip_trailing_lyric_hints(text).strip()
    idx = text.find("\n\n")
    if idx == -1:
        return ""
    body = text[idx + 2 :]
    body = (
        body.replace("<br>", "\n")
        .replace("<br/>", "\n")
        .replace("<br />", "\n")
    )
    body = _LYRIC_TAG_RE.sub("", body)
    return body.strip()


def _build_audio_result(
    msg: Any,
    *,
    track_hash: str,
    requested_quality: str,
    local_path: Optional[str] = None,
    sha256: Optional[str] = None,
    extra: Optional[dict] = None,
) -> AudioResult:
    raw_text = _raw_text(msg)
    doc = _doc_info(msg) or {}
    f = _file_info(msg) or {}
    attrs = {a.get("cls"): a for a in doc.get("attrs", [])}
    audio_attr = attrs.get("DocumentAttributeAudio", {})
    fn_attr = attrs.get("DocumentAttributeFilename", {})
    parsed = _parse_audio_text(raw_text)

    title = audio_attr.get("title") or ""
    if not title:
        stem = (f.get("name") or fn_attr.get("file_name") or "").rsplit(".", 1)[0]
        title = stem.split("-")[0] if stem else ""
    artist = audio_attr.get("performer") or parsed.get("artist") or ""
    duration = audio_attr.get("duration") or 0
    if not duration:
        duration = parsed.get("duration")
    mime = doc.get("mime") or f.get("mime") or ""
    size = doc.get("size") or f.get("size") or 0
    file_name = f.get("name") or fn_attr.get("file_name") or None
    raw = {
        "message": message_dump(msg),
        "parsed_text": parsed,
        "detected_quality": _detect_quality(msg),
        "track_hash": track_hash,
        "quality_requested": requested_quality,
    }
    if extra:
        raw.update(extra)
    return AudioResult(
        title=title,
        artist=artist,
        duration=int(duration) if duration else None,
        quality=requested_quality,
        mime=mime,
        size=int(size),
        local_path=local_path,
        file_name=file_name,
        raw=raw,
        sha256=sha256,
        album=parsed.get("album"),
        type_label=parsed.get("type"),
        bitrate_label=parsed.get("br"),
        detected_quality=_detect_quality(msg),
        track_hash=track_hash,
        message_id=getattr(msg, "id", None),
    )


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


class MusicSourceClient:
    """音乐源客户端（userbot session；默认目标 bot 为 @VmomoVBot / MusicFinder）。

    参数
    ----
    session_path:
        Telethon session 文件路径（可带或不带 ``.session`` 后缀）。默认读环境变量
        ``MUSIC_SOURCE_SESSION`` / ``TG_SESSION``。
    api_id / api_hash:
        Telegram API 凭据。默认读 ``MUSIC_SOURCE_API_ID``/``TG_API_ID``、
        ``MUSIC_SOURCE_API_HASH``/``TG_API_HASH``。**不会**被写进日志或异常文本。
    download_dir:
        默认下载目录。默认读 ``MUSIC_SOURCE_DOWNLOAD_DIR``，否则 ``./music_source_downloads``。
    timeout:
        等待单次 bot 回复的默认超时（秒），默认 25。
    download_timeout:
        单个文件下载超时（秒），默认 180。
    bot_username:
        目标 bot；默认读环境变量 ``MUSIC_SOURCE_BOT``，否则 ``VmomoVBot``（真实后端）。
    response_retries:
        回复超时后的整步重试次数（默认 1，即最多 2 次尝试）。FLOOD_WAIT 重试另计。
    flood_max_retries:
        Telegram FLOOD_WAIT / 瞬时错误的最大重试次数（默认 3）。
    flood_sleep_threshold:
        传给 Telethon 的阈值（默认 5s）：≤5s 的 FLOOD_WAIT 由 Telethon 内部 sleep；
        更长的会抛到本模块，由本模块记录并 sleep 后重试，避免静默长阻塞。
    poll_interval / first_poll_delay:
        兜底 getHistory 轮询的周期 / 首次延迟（默认 2.5s / 1.2s）。正常情况下
        回复由事件推送（约 0.3–1s 到达），轮询不触发。
    hint_grace:
        收到 bot 的提示/错误文本后，再等多久音频（默认 8s）；用于区分「先发提示、
        后发音频」的首次无损体验流程与「只有报错文本」的失败流程。
    device_model / system_version / app_version:
        传给 Telethon 的设备信息（仅用于展示，无敏感内容）。
    """

    def __init__(
        self,
        session_path: Optional[str | os.PathLike] = None,
        api_id: Optional[int | str] = None,
        api_hash: Optional[str] = None,
        download_dir: Optional[str | os.PathLike] = None,
        *,
        timeout: float = 25.0,
        download_timeout: float = 180.0,
        bot_username: Optional[str] = None,
        response_retries: int = 1,
        flood_max_retries: int = 3,
        flood_sleep_threshold: float = 5.0,
        poll_interval: float = 2.5,
        first_poll_delay: float = 1.2,
        hint_grace: float = 8.0,
        device_model: str = "MusicSourceAstrBot",
        system_version: str = "1.0",
        app_version: str = "1.0",
    ) -> None:
        self.session_path = session_path or os.environ.get("MUSIC_SOURCE_SESSION") or os.environ.get("TG_SESSION")
        self._api_id_raw = api_id if api_id is not None else (
            os.environ.get("MUSIC_SOURCE_API_ID") or os.environ.get("TG_API_ID")
        )
        self._api_hash = api_hash if api_hash is not None else (
            os.environ.get("MUSIC_SOURCE_API_HASH") or os.environ.get("TG_API_HASH")
        )
        self.download_dir = Path(
            download_dir
            or os.environ.get("MUSIC_SOURCE_DOWNLOAD_DIR")
            or "./music_source_downloads"
        ).expanduser()
        self.timeout = float(timeout)
        self.download_timeout = float(download_timeout)
        self.bot_username = (
            bot_username or os.environ.get("MUSIC_SOURCE_BOT") or DEFAULT_SOURCE_BOT
        ).lstrip("@")
        self.response_retries = max(0, int(response_retries))
        self.flood_max_retries = max(0, int(flood_max_retries))
        self.flood_sleep_threshold = float(flood_sleep_threshold)
        self.poll_interval = max(0.3, float(poll_interval))
        self.first_poll_delay = max(0.0, float(first_poll_delay))
        self.hint_grace = max(0.0, float(hint_grace))
        self.device_model = device_model
        self.system_version = system_version
        self.app_version = app_version

        # 运行时状态
        self._client: Optional[TelegramClient] = None
        self._bot: Any = None
        self._bot_id: Optional[int] = None
        self._api_id: Optional[int] = None
        self._connect_lock = asyncio.Lock()
        self._op_lock = asyncio.Lock()
        self._inbox: "OrderedDict[int, Any]" = OrderedDict()
        self._inbox_max_id = 0
        self._inbox_changed = asyncio.Event()
        self._last_out_id = 0
        self._last_elapsed: Optional[float] = None
        #: 最近一次 search 的原始信息（调试/证据用）：
        #: {'query','message_id','page','tracks','raw','text','buttons','elapsed_s'}
        self.last_search: Optional[dict] = None
        #: 高音质按钮缺失时缓存刚收到的 base mp3 消息：``(hash, msg, monotonic_ts)``。
        #: 调用方收到 MusicSourceQualityUnavailable 后会立刻退回 mp3；若再次 /start 同一首，
        #: bot 可能回 "Please do not request the same song repeatedly."（实测 2026-12-29），
        #: 所以退回 mp3 时直接复用这条 base 音频，不再向 bot 重发请求。
        self._base_audio_cache: Optional[tuple[str, Any, float]] = None
        self._uid_hint: Optional[str] = None  # 若 account() 读到了用户 id，用于脱敏日志

    # -- 展示 -------------------------------------------------------------

    def __repr__(self) -> str:  # 不打印凭据 / 路径
        state = "connected" if self.connected else "disconnected"
        return f"<MusicSourceClient bot=@{self.bot_username} {state}>"

    @property
    def connected(self) -> bool:
        return bool(self._client is not None and getattr(self._client, "is_connected", lambda: False)())

    def _session_file(self) -> str:
        p = os.fspath(self.session_path) if self.session_path else ""
        if not p:
            raise MusicSourceConfigError(
                "未配置 session 路径：请传 session_path，或设置环境变量 MUSIC_SOURCE_SESSION / TG_SESSION"
            )
        return p if p.endswith(".session") else p + ".session"

    def _resolve_api(self) -> tuple[int, str]:
        if not self._api_id_raw or not self._api_hash:
            raise MusicSourceConfigError(
                "缺少 Telegram API 凭据：请传 api_id/api_hash，或设置环境变量 "
                "MUSIC_SOURCE_API_ID/MUSIC_SOURCE_API_HASH（或 TG_API_ID/TG_API_HASH）"
            )
        try:
            api_id = int(self._api_id_raw)
        except Exception:
            raise MusicSourceConfigError("api_id 必须是整数") from None
        if not re.fullmatch(r"[0-9a-fA-F]{32}", str(self._api_hash).strip()):
            raise MusicSourceConfigError("api_hash 必须是 32 位十六进制字符串")
        return api_id, str(self._api_hash).strip()

    # -- 连接管理 ----------------------------------------------------------

    async def __aenter__(self) -> "MusicSourceClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def connect(self) -> "MusicSourceClient":
        """建立唯一一条 Telethon 连接并解析 bot 实体；幂等。"""
        async with self._connect_lock:
            if self._client is not None and self._client.is_connected():
                return self
            if self._client is not None:  # 清理异常残留
                try:
                    await self._client.disconnect()
                except Exception:  # pragma: no cover
                    pass
                self._client = None
                self._bot = None
                self._bot_id = None
                self._inbox.clear()
                self._inbox_max_id = 0
            api_id, api_hash = self._resolve_api()
            session_file = self._session_file()
            if not Path(session_file).is_file():
                raise MusicSourceConfigError(
                    f"session 文件不存在：{session_file}（请确认路径；MUSIC_SOURCE_SESSION/TG_SESSION 或 session_path）"
                )
            client = TelegramClient(
                os.fspath(self.session_path),
                api_id,
                api_hash,
                device_model=self.device_model,
                system_version=self.system_version,
                app_version=self.app_version,
                flood_sleep_threshold=self.flood_sleep_threshold,
                connection_retries=5,
                retry_delay=1,
                auto_reconnect=True,
                receive_updates=True,
            )
            try:
                await client.connect()
                if not await client.is_user_authorized():
                    raise MusicSourceAuthError(
                        "Telegram user session 未登录或已失效；请先用该 session 完成登录（不要在插件里放验证码/2FA）"
                    )
                bot = await client.get_entity(self.bot_username)
                self._bot = bot
                self._bot_id = getattr(bot, "id", None)
                self._client = client
                self._api_id = api_id
                client.add_event_handler(self._on_new_message, events.NewMessage(incoming=True))
                log.info("connected to @%s (bot id=%s)", self.bot_username, self._bot_id)
                return self
            except MusicSourceError:
                try:
                    await client.disconnect()
                except Exception:  # pragma: no cover
                    pass
                raise
            except Exception as exc:
                try:
                    await client.disconnect()
                except Exception:  # pragma: no cover
                    pass
                raise MusicSourceConnectionError(
                    f"连接 Telegram 失败：{type(exc).__name__}: {exc}"
                ) from exc

    async def close(self) -> None:
        """断开连接（持操作锁，避免在取歌中途断开）；幂等。"""
        async with self._op_lock:
            client = self._client
            self._client = None
            self._bot = None
            self._bot_id = None
            self._inbox.clear()
            self._inbox_max_id = 0
            self._inbox_changed.clear()
            if client is not None:
                try:
                    client.remove_event_handler(self._on_new_message)
                except Exception:  # pragma: no cover
                    pass
                try:
                    await client.disconnect()
                except Exception:  # pragma: no cover
                    pass
                log.info("disconnected from @%s", self.bot_username)

    async def _ensure_connected(self) -> None:
        if not self.connected:
            await self.connect()

    # -- 事件 / 收件箱 ------------------------------------------------------

    async def _on_new_message(self, event: Any) -> None:
        try:
            msg = getattr(event, "message", None)
            if msg is None or getattr(msg, "out", False):
                return
            sid = getattr(msg, "sender_id", None)
            if self._bot_id is not None and sid is not None and sid != self._bot_id:
                return
            # 只接受与目标 bot 的私聊（真实后端 @VmomoVBot）：它在群组/频道里发的消息 sender_id 也可能等于 bot id，
            # 若混入收件箱会污染 new_messages（实测曾出现群消息被当成本次回复的文本）。
            cid = getattr(msg, "chat_id", None)
            if self._bot_id is not None and cid is not None and cid != self._bot_id:
                return
            self._ingest([msg])
        except Exception as exc:  # 事件回调绝不能抛出去
            log.debug("event handler error: %r", exc)

    def _ingest(self, msgs: Iterable[Any]) -> None:
        changed = False
        for m in msgs or []:
            mid = getattr(m, "id", None)
            if mid is None:
                continue
            if getattr(m, "out", False):
                continue
            sid = getattr(m, "sender_id", None)
            if self._bot_id is not None and sid is not None and sid != self._bot_id:
                continue
            cid = getattr(m, "chat_id", None)
            if self._bot_id is not None and cid is not None and cid != self._bot_id:
                continue
            if mid not in self._inbox:
                self._inbox[mid] = m
                changed = True
            if mid > self._inbox_max_id:
                self._inbox_max_id = mid
        while len(self._inbox) > 300:
            self._inbox.popitem(last=False)
        if changed:
            self._inbox_changed.set()

    def _new_messages(self, baseline: int) -> list[Any]:
        return sorted(
            (m for mid, m in self._inbox.items() if mid > baseline),
            key=lambda m: getattr(m, "id", 0),
        )

    # -- Telegram 调用封装（FLOOD_WAIT / 瞬时错误重试） ----------------------

    async def _call_tg(self, factory, *, what: str = "tg-call"):
        """执行一次 Telegram API 调用；对 FloodWait / 瞬时网络错误做有限重试。"""
        attempts = self.flood_max_retries + 1
        for i in range(attempts):
            t0 = time.monotonic()
            try:
                res = await factory()
                dt = time.monotonic() - t0
                if dt > 0.5:
                    log.debug("%s took %.2fs", what, dt)
                return res
            except FloodWaitError as e:
                wait = float(getattr(e, "seconds", 1) or 1) + 1.0
                if i >= self.flood_max_retries:
                    raise MusicSourceRateLimit(
                        f"{what}: Telegram FLOOD_WAIT {int(wait)}s（重试 {i} 次后仍被限流）",
                        retry_after=wait,
                    ) from e
                log.warning("%s: Telegram FLOOD_WAIT %ss，sleep 后重试 (%d/%d)", what, int(wait), i + 1, attempts)
                await asyncio.sleep(wait)
            except PeerFloodError as e:
                raise MusicSourceRateLimit(
                    f"{what}: Telegram PEER_FLOOD（账号被限制主动私聊，请稍后再试/检查账号状态）",
                    retry_after=60.0,
                ) from e
            except (TimedOutError, ConnectionError, OSError) as e:
                if i >= self.flood_max_retries:
                    raise MusicSourceConnectionError(
                        f"{what}: 网络/超时错误（重试 {i} 次后失败）：{type(e).__name__}: {e}"
                    ) from e
                wait = 1.0 + i
                log.warning("%s: 瞬时错误 %r，%.1fs 后重试 (%d/%d)", what, e, wait, i + 1, attempts)
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                raise
        raise MusicSourceConnectionError(f"{what}: 重试耗尽")  # pragma: no cover

    async def _send(self, text: str) -> Any:
        """发送一条私聊文本（带 FLOOD_WAIT 处理）。返回 Telethon Message。"""
        sent = await self._call_tg(
            lambda: self._client.send_message(self._bot, text), what=f"send_message({text[:24]!r})"
        )
        mid = getattr(sent, "id", None)
        if mid:
            self._last_out_id = max(self._last_out_id, int(mid))
        return sent

    async def _callback(self, msg_id: int, data: bytes) -> Any:
        """点击内联回调按钮（GetBotCallbackAnswerRequest）。返回 BotCallbackAnswer。"""
        return await self._call_tg(
            lambda: self._client(
                GetBotCallbackAnswerRequest(peer=self._bot, msg_id=msg_id, data=data)
            ),
            what=f"callback(msg={msg_id}, data={data[:20]!r})",
        )

    async def _baseline(self) -> int:
        """当前会话最新消息 id（取 getHistory 最新 1 条 + 本地已知最大 id 的较大者）。"""
        latest = 0
        try:
            msgs = await self._call_tg(
                lambda: self._client.get_messages(self._bot, limit=1), what="baseline"
            )
            if msgs:
                latest = int(msgs[0].id)
                self._ingest(msgs)
        except MusicSourceError:
            raise
        except Exception as exc:  # 基线失败不应致命，退回本地已知 id
            log.debug("baseline get_messages failed: %r", exc)
        return max(latest, self._inbox_max_id, self._last_out_id)

    async def _poll_fallback(self, label: str) -> None:
        """兜底：低频拉一次 getHistory，把新消息塞进收件箱（防止事件丢失）。"""
        try:
            msgs = await self._call_tg(
                lambda: self._client.get_messages(self._bot, limit=15), what=f"poll({label})"
            )
            self._ingest(msgs or [])
        except MusicSourceError:
            raise
        except Exception as exc:
            log.debug("poll fallback failed: %r", exc)

    # -- 等待 / 关联 --------------------------------------------------------

    async def _wait_for(
        self,
        predicate,
        baseline: int,
        timeout: float,
        *,
        hint_pred=None,
        label: str = "",
    ) -> tuple[Optional[Any], list[Any], Optional[float]]:
        """等待一条满足 ``predicate`` 的 incoming 消息（id > baseline）。

        返回 ``(matched_msg | None, new_messages, first_match_elapsed_s | None)``。

        机制：Telethon NewMessage 事件负责低延迟唤醒；兜底轮询在
        ``first_poll_delay`` 后开始、每 ``poll_interval`` 一次（避免 getHistory 限流）。
        """
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        deadline = t0 + max(0.01, float(timeout))
        next_poll = t0 + self.first_poll_delay
        hint_max_id: Optional[int] = None
        hint_last_t: Optional[float] = None
        while True:
            now = loop.time()
            if now >= next_poll:
                await self._poll_fallback(label)
                next_poll = loop.time() + self.poll_interval
                now = loop.time()
            new = self._new_messages(baseline)
            for m in new:
                try:
                    if predicate(m):
                        return m, new, round(loop.time() - t0, 2)
                except Exception as exc:  # predicate 不应抛；保守当作不匹配
                    log.debug("predicate error: %r", exc)
            if hint_pred is not None:
                hint_ids = []
                for m in new:
                    try:
                        if hint_pred(m):
                            hint_ids.append(int(getattr(m, "id", 0) or 0))
                    except Exception:
                        pass
                if hint_ids:
                    hmax = max(hint_ids)
                    if hint_max_id is None or hmax > hint_max_id:
                        hint_max_id = hmax
                        hint_last_t = now
                    if hint_last_t is not None and (now - hint_last_t) >= self.hint_grace:
                        return None, new, None
            if now >= deadline:
                return None, new, None
            # 等一小段（事件推送唤醒）；同时留给兜底轮询/超时检查
            self._inbox_changed.clear()
            wait = min(0.25, max(0.0, deadline - loop.time()))
            if wait > 0:
                try:
                    await asyncio.wait_for(self._inbox_changed.wait(), wait)
                except asyncio.TimeoutError:
                    pass

    async def _collect_more(
        self, baseline: int, settle: float = 1.2, max_wait: float = 3.5
    ) -> list[Any]:
        """在等到首条目标回复后，再多等一小段收集连续到达的其它消息。

        用于音质回调：bot 对同一首歌可能连续回多条不同专辑版本的音频（如 Peaches 的 SQ
        回 3 条）。等到「没有新消息持续 ``settle`` 秒」或 ``max_wait`` 封顶即返回全部新消息。
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, float(max_wait))
        last_change = loop.time()
        seen = {int(getattr(m, "id", 0) or 0) for m in self._new_messages(baseline)}
        while loop.time() < deadline:
            now = loop.time()
            new = self._new_messages(baseline)
            fresh = [m for m in new if int(getattr(m, "id", 0) or 0) not in seen]
            if fresh:
                for m in fresh:
                    seen.add(int(getattr(m, "id", 0) or 0))
                last_change = now
            if now - last_change >= settle:
                break
            self._inbox_changed.clear()
            wait = min(0.2, max(0.0, deadline - loop.time()))
            if wait > 0:
                try:
                    await asyncio.wait_for(self._inbox_changed.wait(), wait)
                except asyncio.TimeoutError:
                    pass
        return self._new_messages(baseline)

    def _error_hint(self, msg: Any) -> bool:
        """文本是否像错误/限流/权限/未找到提示（触发 hint_grace 倒计时）。"""
        if _media_kind(msg) == "audio":
            return False
        raw = _raw_text(msg)
        return bool(raw and _ERROR_HINT_RE.search(raw))

    def _classify_no_response(self, new: Sequence[Any], label: str) -> MusicSourceError:
        """没等到目标消息时，根据新到的文本回复给出尽量准确的异常。"""
        texts = [_raw_text(m) for m in new if _media_kind(m) != "audio"]
        joined = "\n".join(t.strip() for t in texts if t and t.strip())
        if joined:
            if RATE_LIMIT_RE.search(joined):
                return MusicSourceRateLimit(
                    f"{label}: bot 提示操作频繁/受限：{joined[:300]}", retry_after=10.0
                )
            if "欢迎使用 MusicFinder" in joined:
                return MusicSourceNotFound(
                    f"{label}: bot 回了欢迎语，/start payload 可能被拒绝（hash 无效或资源不存在）：{joined[:200]}"
                )
            if NOT_FOUND_RE.search(joined):
                return MusicSourceNotFound(f"{label}: bot 提示未找到/失效：{joined[:300]}")
            if QUALITY_GATE_RE.search(joined):
                return MusicSourceQualityUnavailable(
                    f"{label}: bot 提示需要会员/积分/开通权限（未返回音频）：{joined[:400]}"
                )
            if FAIL_RE.search(joined) or joined:
                return MusicSourceProtocolError(f"{label}: bot 返回了非预期文本：{joined[:400]}")
        return MusicSourceTimeout(f"{label}: 在超时时间内没有等到目标回复（新消息 {len(new)} 条）")

    # -- 公共 API：账户 / 搜索 / 取歌 ---------------------------------------

    async def account(self, *, timeout: Optional[float] = None) -> dict:
        """发送 ``/vip`` 读取账户信息：用户 id、VIP/无损状态、到期时间、当前积分、语言。

        返回 dict::

            {'user_id': '...', 'vip': '已开通'|'未开通', 'vip_expires': '2027-01-04 07:52:59'|None,
             'points': 15, 'language': '简体中文', 'raw': '个人中心\\n...', 'message_id': 20101}

        注意：每次调用会向 bot 发一条 ``/vip``（用户聊天里可见）。
        """
        async with self._op_lock:
            await self._ensure_connected()
            to = self.timeout if timeout is None else float(timeout)
            baseline = await self._baseline()
            sent = await self._send("/vip")
            baseline = max(baseline, int(getattr(sent, "id", 0) or 0))
            msg, new, elapsed = await self._wait_for(
                lambda m: ("当前积分" in _raw_text(m)) or ("个人中心" in _raw_text(m)),
                baseline,
                to,
                hint_pred=self._error_hint,
                label="account",
            )
            if msg is None:
                raise self._classify_no_response(new, "account(/vip)")
            raw = _raw_text(msg)
            out: dict[str, Any] = {
                "raw": raw,
                "message_id": getattr(msg, "id", None),
                "elapsed_s": elapsed,
                "user_id": None,
                "vip": None,
                "vip_expires": None,
                "points": None,
                "language": None,
            }
            m = re.search(r"用户\s*ID[：:]\s*(\d+)", raw)
            if m:
                out["user_id"] = m.group(1)
                self._uid_hint = m.group(1)
            m = re.search(r"VIP\s*状态[：:]\s*(.+)", raw)
            if m:
                out["vip"] = m.group(1).strip()
            m = re.search(r"到期时间[：:]\s*(.+)", raw)
            if m:
                out["vip_expires"] = m.group(1).strip()
            m = re.search(r"当前积分[：:]\s*(-?\d+)", raw)
            if m:
                out["points"] = int(m.group(1))
            m = re.search(r"当前语言[：:]\s*(.+)", raw)
            if m:
                out["language"] = m.group(1).strip()
            return out

    async def search(
        self,
        query: str,
        *,
        timeout: Optional[float] = None,
        retries: Optional[int] = None,
    ) -> list[Track]:
        """发送查询词，返回 1–10 条 :class:`Track`（按列表序号排序）。

        * 查询词原样作为普通文本发送；不要以 ``/`` 开头（会被 bot 当命令；本方法会
          拒绝 ``/`` 开头的查询，避免误触发 /start、/vip 等）。
        * 关联：只接受请求发出后、来自 bot 的、页脚 ``[ <query> ] Page : N`` 回显
          一致的文本消息。
        * 无结果时返回 ``[]``（``self.last_search`` 里仍保留原始信息）；等不到任何
          回复则抛 :class:`MusicSourceTimeout`（默认重试 1 次）。
        """
        q = (query or "").strip()
        if not q:
            raise MusicSourceConfigError("query 不能为空")
        if q.startswith("/"):
            raise MusicSourceConfigError("query 不能以 '/' 开头（会被 bot 当成命令；请去掉前导 '/'）")
        if len(q) > 512:
            raise MusicSourceConfigError("query 过长（>512 字符）")
        qn = _norm(q)
        async with self._op_lock:
            await self._ensure_connected()
            to = self.timeout if timeout is None else float(timeout)
            tries = (self.response_retries + 1) if retries is None else max(0, int(retries)) + 1
            last_exc: Optional[MusicSourceError] = None
            for attempt in range(tries):
                t0 = time.monotonic()
                baseline = await self._baseline()
                sent = await self._send(q)
                baseline = max(baseline, int(getattr(sent, "id", 0) or 0))
                msg, new, elapsed = await self._wait_for(
                    lambda m, _qn=qn: _is_search_reply(m, _qn),
                    baseline,
                    to,
                    hint_pred=self._error_hint,
                    label=f"search {q!r}",
                )
                if msg is not None:
                    raw = _raw_text(msg)
                    tracks = parse_search_message(msg, query=q)
                    mpage = PAGE_FOOTER_RE.search(raw)
                    self.last_search = {
                        "query": q,
                        "message_id": getattr(msg, "id", None),
                        "page": int(mpage.group("page")) if mpage else None,
                        "tracks": [t.to_dict(redact=False) for t in tracks],
                        "raw": raw,
                        "text": _fmt_text(msg),
                        "buttons": button_dump(msg),
                        "sent_message_id": getattr(sent, "id", None),
                        "elapsed_s": round(time.monotonic() - t0, 2),
                        "first_reply_s": elapsed,
                    }
                    return tracks
                exc = self._classify_no_response(new, f"search {q!r}")
                last_exc = exc
                if isinstance(exc, MusicSourceTimeout) and attempt + 1 < tries:
                    log.warning("search %r 超时，%.1fs 后重试 (%d/%d)", q, 0.8, attempt + 1, tries)
                    await asyncio.sleep(0.8)
                    continue
                raise exc
            raise last_exc or MusicSourceTimeout(f"search {q!r}: 超时")  # pragma: no cover

    async def page(
        self,
        direction: int = 1,
        *,
        timeout: Optional[float] = None,
        retries: Optional[int] = None,
    ) -> list[Track]:
        """翻页：点击当前搜索结果消息上的 Next/Prev 按钮，返回新一页 :class:`Track`。

        * 实测（2026-12-29）：``Next``/``Prev`` 回调会让 bot **原地编辑**原搜索消息
          （不是新发消息）：页脚变成 ``Page : N``，按钮换成新一页的 ``play<hash>``，
          并出现新的 ``pageTo<N±1>@@...`` 按钮。``Next`` 在第 2 页变成 ``pageTo3@@``，
          同时出现 ``Prev``=``pageTo1@@``。
        * 需要先成功调用过 :meth:`search`（用 ``last_search`` 里的消息 id 与按钮）；
          翻页成功后更新 ``last_search``（page/tracks/raw/buttons/message_id）。
        * 已是第一页/最后一页（找不到对应按钮）抛 :class:`MusicSourcePageBoundary`。
        * 等不到编辑后的消息抛 :class:`MusicSourceTimeout`（默认按 ``response_retries`` 重试）。
        """
        d = 1 if int(direction) >= 0 else -1
        ls = self.last_search
        if not ls or not ls.get("message_id") or not ls.get("query"):
            raise MusicSourceConfigError("尚未搜索，无法翻页")
        q = str(ls["query"])
        qn = _norm(q)
        msg_id = int(ls["message_id"])
        page_now = int(ls.get("page") or 1)
        target = page_now + d
        to = self.timeout if timeout is None else float(timeout)
        tries = (self.response_retries + 1) if retries is None else max(0, int(retries)) + 1

        async def _get(mid: int) -> Any:
            got = await self._call_tg(
                lambda: self._client.get_messages(self._bot, ids=[mid]),
                what=f"page_read(msg={mid})",
            )
            if isinstance(got, list):
                return got[0] if got else None
            return got

        def _page_of(msg: Any) -> Optional[int]:
            if msg is None or _media_kind(msg) == "audio":
                return None
            m = PAGE_FOOTER_RE.search(_raw_text(msg))
            if not m:
                return None
            try:
                return int(m.group("page"))
            except Exception:
                return None

        async def _accept(msg: Any, elapsed: float) -> list[Track]:
            raw = _raw_text(msg)
            tracks = parse_search_message(msg, query=q)
            ls.update(
                {
                    "page": _page_of(msg) or target,
                    "message_id": getattr(msg, "id", None) or msg_id,
                    "tracks": [t.to_dict(redact=False) for t in tracks],
                    "raw": raw,
                    "text": _fmt_text(msg),
                    "buttons": button_dump(msg),
                    "page_elapsed_s": round(elapsed, 2),
                }
            )
            return tracks

        async with self._op_lock:
            await self._ensure_connected()
            last_exc: Optional[MusicSourceError] = None
            for attempt in range(tries):
                t0 = time.monotonic()
                cur = await _get(msg_id)
                cur_page = _page_of(cur)
                if cur is not None and cur_page == target:
                    return await _accept(cur, time.monotonic() - t0)
                if cur is None:
                    raise MusicSourceProtocolError(f"page: 找不到搜索结果消息（id={msg_id}）")
                if cur_page is not None:
                    page_now = cur_page
                    target = cur_page + d
                data = _page_button_data(button_dump(cur), target, d)
                if not data:
                    raise MusicSourcePageBoundary(page_now, d)
                # 新消息兜底基线（正常翻页是编辑原消息，不会新发）
                baseline = await self._baseline()
                try:
                    await self._callback(msg_id, data.encode("utf-8"))
                except MusicSourceError:
                    raise
                except Exception as exc:  # 回调超时不代表没生效：继续等编辑
                    log.warning("page callback(%s, %s) raised: %r", msg_id, data[:24], exc)
                deadline = time.monotonic() + to
                while time.monotonic() < deadline:
                    cand = await _get(msg_id)
                    if _page_of(cand) == target:
                        return await _accept(cand, time.monotonic() - t0)
                    # 兜底：极少数情况若 bot 新发一条 Page : N 列表消息也接受
                    try:
                        recent = await self._call_tg(
                            lambda: self._client.get_messages(self._bot, limit=8),
                            what="page_poll",
                        )
                    except MusicSourceError:
                        raise
                    except Exception:
                        recent = []
                    for m in recent or []:
                        if getattr(m, "out", False):
                            continue
                        if int(getattr(m, "id", 0) or 0) <= baseline:
                            continue
                        if _page_of(m) == target and _is_search_reply(m, qn):
                            self._ingest([m])
                            return await _accept(m, time.monotonic() - t0)
                    await asyncio.sleep(0.25)
                last_exc = MusicSourceTimeout(f"page({q!r}, {target}): 等待翻页超时")
                if attempt + 1 < tries:
                    log.warning(
                        "page %r -> %d 超时，%.1fs 后重试 (%d/%d)",
                        q,
                        target,
                        0.8,
                        attempt + 1,
                        tries,
                    )
                    await asyncio.sleep(0.8)
                    continue
                raise last_exc
            raise last_exc or MusicSourceTimeout(f"page({q!r}): 超时")  # pragma: no cover

    def page_available(self, direction: int = 1) -> bool:
        """当前搜索结果是否还有下一页(+1)/上一页(-1)（依据 last_search 的翻页按钮）。

        用于列表文案展示：第 1 页只显示「➡️ 下一页」，中间页显示「⬅️ 上一页 ｜ ➡️ 下一页」，
        最后一页只显示「⬅️ 上一页」；没有翻页按钮（单页结果）返回 False。
        """
        ls = self.last_search or {}
        page_now = int(ls.get("page") or 1)
        d = 1 if int(direction) >= 0 else -1
        return _page_button_data(ls.get("buttons") or [], page_now + d, d) is not None

    async def fetch(
        self,
        track_hash: str,
        quality: str = "mp3",
        dest_dir: Optional[str | os.PathLike] = None,
        *,
        timeout: Optional[float] = None,
        download: bool = True,
        track: Optional[Track] = None,
        retries: Optional[int] = None,
    ) -> AudioResult:
        """按 track hash 取音频并（默认）落盘，返回 :class:`AudioResult`。

        流程（实测最稳路径）：

        * ``quality="mp3"``（默认）：发 ``/start id-<hash>``，bot 直接回一条 mp3 音频
          （实测约 1.0–2.0s，消息约 3.0MB）。
        * ``quality="hq" | "hires" | "flac"``：先发 ``/start id-<hash>`` 得到基础 mp3
          音频消息（不下载，只为了拿它的内联按钮），再点该消息上的
          ``<hq|hires|flac><hash>`` 回调按钮，等 bot 发新音频（按钮含同一 hash），
          只下载最终音频。若该曲目没有对应按钮（不同曲目可用音质不同，例如有的只有
          HQ+SQ 没有 Hi-Res），抛 :class:`MusicSourceQualityUnavailable`（附 available 列表），
          同时把刚收到的 base mp3 消息缓存 300s；调用方随后改取 ``quality="mp3"``
          时会直接复用这条 base 音频，不再重发 ``/start``（避免 bot 的
          "Please do not request the same song repeatedly." 限流）。
        * flac 首次点击：bot 可能先发两条「开通无损会员 / 已获 7 天体验」文本，2–3s
          后再发 flac 音频；本方法会等音频（hint_grace 默认 8s），不会把提示文本当失败。
        * 若等待超时：默认整步重试 1 次（``response_retries=1``）；重试可能让聊天里多
          一条 bot 音频（见 docs/PROTOCOL.md 限制）。
        * 下载：写到 ``<dest_dir>/<hash[:16]>-<quality>/<原文件名>``，先写
          ``*.part``、校验字节数（对比文档 size）、算 sha256，再 ``os.replace`` 原子
          落盘；失败/超时会删除 ``.part``，不留垃圾。
        * ``download=False`` 时不下载：``local_path``/``sha256`` 为 None，其余元数据照常。
        """
        h = normalize_hash(track_hash)
        q = normalize_quality(quality)
        async with self._op_lock:
            await self._ensure_connected()
            to = self.timeout if timeout is None else float(timeout)
            tries = (self.response_retries + 1) if retries is None else max(0, int(retries)) + 1
            last_exc: Optional[MusicSourceError] = None
            msg: Any = None
            info: dict = {}
            first_s: Optional[float] = None
            cb_el: Optional[float] = None
            cached = self._base_audio_cache
            if (
                q == "mp3"
                and cached is not None
                and cached[0] == h
                and (time.monotonic() - cached[2]) <= 300.0
            ):
                # 音质按钮缺失后的 mp3 退回：复用刚收到的 base 音频，避免重复 /start
                self._base_audio_cache = None
                msg = cached[1]
                info = {
                    "mode": "cached-base",
                    "track_hash": h,
                    "cached_age_s": round(time.monotonic() - cached[2], 2),
                }
                log.info(
                    "fetch(%s, mp3): 复用刚取到的基础音频（避免重复 /start 被 bot 限流）",
                    h[:8],
                )
            if msg is None:
                for attempt in range(tries):
                    try:
                        msg, info, first_s, cb_el = await self._fetch_once(h, q, to)
                        break
                    except MusicSourceTimeout as exc:
                        last_exc = exc
                        if attempt + 1 < tries:
                            log.warning("fetch(%s, %s) 超时，%.1fs 后重试 (%d/%d)", h, q, 0.8, attempt + 1, tries)
                            await asyncio.sleep(0.8)
                            continue
                        raise
                else:  # pragma: no cover
                    raise last_exc or MusicSourceTimeout(f"fetch({h}, {q}): 超时")

            # 校验音频家族（mp3/hq -> mpeg 家族；flac/hires -> flac 家族）
            mime = _audio_mime(msg)
            if not _mime_family_ok(mime, q):
                # 容器与请求不符：按实际容器降级（如 bot 把原 mp3 标成 SQ/flac → 按 mp3 发），
                # 不再直接抛「异常内容」；只有 mime 完全无法识别时才报协议错误。
                det = _detect_quality(msg) or ""
                if mime in _FLAC_MIMES:
                    eff_q = "hires" if det == "hires" else "flac"
                elif mime in _MPEG_FAMILY_MIMES:
                    eff_q = "hq" if det == "hq" else "mp3"
                else:
                    eff_q = ""
                if not eff_q or not _mime_family_ok(mime, eff_q):
                    raise MusicSourceProtocolError(
                        f"fetch({h}, {q}): bot 返回的音频 mime={mime!r} 与请求音质不符"
                        f"（detected_quality={det!r}, message_id={getattr(msg, 'id', None)}）"
                    )
                info = dict(info or {})
                info["requested_quality"] = q
                info["fallback_from"] = q
                info["fallback_reason"] = (
                    f"bot 返回的音频 mime={mime!r}（detected={det!r}）与请求音质 {q} 不符，按实际容器 {eff_q} 处理"
                )
                log.warning("fetch(%s, %s): %s", h[:8], q, info["fallback_reason"])
                q = eff_q

            base_dir = Path(dest_dir if dest_dir is not None else self.download_dir).expanduser().resolve()
            local_path: Optional[str] = None
            sha256: Optional[str] = None
            size = int((_doc_info(msg) or {}).get("size") or 0)
            if download:
                dl = await self._download_audio(msg, h, q, base_dir)
                local_path = dl["local_path"]
                sha256 = dl["sha256"]
                size = dl["size"]
            extra = {
                "request": info,
                "first_reply_s": first_s,
                "callback_elapsed_s": cb_el,
                "elapsed_s": info.get("elapsed_s"),
                "download": {"local_path": local_path, "sha256": sha256} if download else None,
            }
            result = _build_audio_result(
                msg,
                track_hash=h,
                requested_quality=q,
                local_path=local_path,
                sha256=sha256,
                extra=extra,
            )
            result.size = size or result.size
            result.track = track
            result.available_qualities = (
                parse_available_qualities(msg) or list(info.get("available_qualities") or [])
            )
            base_mid = info.get("base_audio_message_id")
            if base_mid is None and result.quality == "mp3":
                base_mid = result.message_id
            result.base_message_id = base_mid
            return result

    async def fetch_existing(
        self,
        track_hash: str,
        quality: str = "mp3",
        *,
        source_message_id: int,
        base_message_id: Optional[int] = None,
        dest_dir: Optional[str | os.PathLike] = None,
        timeout: Optional[float] = None,
        download: bool = True,
        track: Optional[Track] = None,
    ) -> AudioResult:
        """从**已有音频消息**取音频（不重发 ``/start``）：用于发完后的音质切换 / 切回 MP3。

        * ``quality="mp3"``：下载 ``base_message_id or source_message_id`` 的原始 mp3 消息；
        * ``quality="hq"/"flac"/"hires"``：在 ``source_message_id`` 消息上找对应按钮点击，
          等新音频消息（多专辑/伪 FLAC 用 ``_pick_quality_audio`` 选真音频），再下载。

        ``source_message_id`` 为当前源音频消息（带 lyric/quality 按钮）的 id。
        """
        h = normalize_hash(track_hash)
        q = normalize_quality(quality)
        async with self._op_lock:
            await self._ensure_connected()
            to = self.timeout if timeout is None else float(timeout)
            t0 = time.monotonic()
            base_dir = Path(dest_dir if dest_dir is not None else self.download_dir).expanduser().resolve()
            anchor = await self._get_message(int(source_message_id))
            if anchor is None:
                raise MusicSourceProtocolError(f"源音频消息不存在：id={source_message_id}")
            anchor_avail = parse_available_qualities(anchor)
            info: dict[str, Any] = {
                "mode": "existing",
                "source_message_id": int(source_message_id),
                "anchor_message_id": getattr(anchor, "id", None),
                "available_qualities": anchor_avail,
            }
            base_mid: Optional[int] = base_message_id
            if q == "mp3":
                target_id = int(base_message_id or source_message_id)
                msg = anchor if target_id == int(source_message_id) else await self._get_message(target_id)
                if msg is None:
                    raise MusicSourceProtocolError(f"源音频消息不存在：id={target_id}")
                base_mid = target_id
                info.update({"mode": "existing-mp3", "base_audio_message_id": base_mid})
                avail = parse_available_qualities(msg) or anchor_avail
                info["available_qualities"] = avail
            else:
                btn = self._find_quality_button(anchor, q, h)
                if btn is None:
                    raise MusicSourceQualityUnavailable(
                        f"曲目 {h} 的音频消息没有 {q} 按钮；可用音质按钮：{anchor_avail or '无'}",
                        available=anchor_avail,
                    )
                before = await self._baseline()
                before = max(before, int(getattr(anchor, "id", 0) or 0))
                cb_t0 = time.monotonic()
                ans = await self._callback(int(anchor.id), btn.encode("utf-8"))
                cb_el = round(time.monotonic() - cb_t0, 2)
                ans_msg = getattr(ans, "message", None)
                ans_dump = {
                    "message": ans_msg,
                    "alert": getattr(ans, "alert", None),
                    "url": getattr(ans, "url", None),
                    "cache_time": getattr(ans, "cache_time", None),
                }
                if ans_msg and not re.fullmatch(r"(?i)\s*ok\s*", str(ans_msg)):
                    txt = str(ans_msg)
                    if RATE_LIMIT_RE.search(txt):
                        raise MusicSourceRateLimit(
                            f"{q} 回调：bot 提示操作频繁：{txt[:200]}", retry_after=10.0
                        )
                q_msg, q_new, _q_first = await self._wait_for(
                    lambda m: _is_audio_for(m, h)
                    or (_media_kind(m) == "audio" and _mime_family_ok(_audio_mime(m), q)),
                    before,
                    to,
                    hint_pred=self._error_hint,
                    label=f"{q} callback(existing) {h[:8]}",
                )
                if q_msg is None:
                    exc = self._classify_no_response(q_new, f"{q} 回调（{btn}）")
                    if isinstance(exc, MusicSourceProtocolError) and ans_msg and not re.fullmatch(r"(?i)\s*ok\s*", str(ans_msg)):
                        exc = MusicSourceProtocolError(f"{exc}；callback_answer={ans_msg!r}")
                    raise exc
                all_new = await self._collect_more(before)
                chosen, pick_info = _pick_quality_audio(q, h, all_new, hash_matched=q_msg)
                msg = chosen if chosen is not None else q_msg
                if base_mid is None:
                    base_mid = int(getattr(anchor, "id", 0) or 0) or None
                avail = parse_available_qualities(msg) or anchor_avail
                info.update(
                    {
                        "mode": "existing-callback",
                        "base_audio_message_id": base_mid,
                        "callback_data": btn,
                        "callback_answer": ans_dump,
                        "callback_elapsed_s": cb_el,
                        "hash_matched": bool(pick_info.get("hash_matched", True)),
                        "pick": pick_info,
                        "available_qualities": avail,
                        "elapsed_s": round(time.monotonic() - t0, 2),
                    }
                )
            # 校验音频家族；与请求不符时按实际容器降级（与 fetch 一致）
            mime = _audio_mime(msg)
            if not _mime_family_ok(mime, q):
                det = _detect_quality(msg) or ""
                if mime in _FLAC_MIMES:
                    eff_q = "hires" if det == "hires" else "flac"
                elif mime in _MPEG_FAMILY_MIMES:
                    eff_q = "hq" if det == "hq" else "mp3"
                else:
                    eff_q = ""
                if not eff_q or not _mime_family_ok(mime, eff_q):
                    raise MusicSourceProtocolError(
                        f"fetch_existing({h}, {q}): 音频 mime={mime!r} 与请求音质不符"
                        f"（detected_quality={det!r}, message_id={getattr(msg, 'id', None)}）"
                    )
                info.update(
                    {
                        "requested_quality": q,
                        "fallback_from": q,
                        "fallback_reason": (
                            f"音频 mime={mime!r}（detected={det!r}）与请求音质 {q} 不符，"
                            f"按实际容器 {eff_q} 处理"
                        ),
                    }
                )
                log.warning("fetch_existing(%s, %s): %s", h[:8], q, info["fallback_reason"])
                q = eff_q
            size = int((_doc_info(msg) or {}).get("size") or 0)
            local_path: Optional[str] = None
            sha256: Optional[str] = None
            if download:
                dl = await self._download_audio(msg, h, q, base_dir)
                local_path = dl["local_path"]
                sha256 = dl["sha256"]
                size = dl["size"]
            result = _build_audio_result(
                msg,
                track_hash=h,
                requested_quality=q,
                local_path=local_path,
                sha256=sha256,
                extra={
                    "request": info,
                    "elapsed_s": info.get("elapsed_s"),
                    "download": {"local_path": local_path, "sha256": sha256} if download else None,
                },
            )
            result.size = size or result.size
            result.track = track
            result.available_qualities = list(info.get("available_qualities") or [])
            result.base_message_id = base_mid
            return result

    # -- 内部：从已有消息点按钮 / 读消息 -------------------------------------

    async def _get_message(self, msg_id: int) -> Any:
        """按 id 读取与目标 bot 私聊中的一条消息（无则 None）。"""
        msgs = await self._call_tg(
            lambda: self._client.get_messages(self._bot, ids=[int(msg_id)]),
            what=f"get_messages(ids=[{msg_id}])",
        )
        if not msgs:
            return None
        if isinstance(msgs, (list, tuple)):
            return msgs[0] if msgs else None
        return msgs

    @staticmethod
    def _find_quality_button(msg: Any, quality: str, track_hash: str) -> Optional[str]:
        """在消息按钮中找对应音质按钮 data：优先 ``<prefix><track_hash>``，否则任意同前缀 32hex。"""
        prefix = QUALITY_BUTTON_PREFIX.get(quality)
        if not prefix:
            return None
        btns = button_data_list(msg)
        exact = f"{prefix}{track_hash.lower()}"
        if exact in btns:
            return exact
        for d in btns:
            if re.fullmatch(re.escape(prefix) + r"[0-9a-fA-F]{32}", d):
                return d
        return None

    async def _ensure_lyrics_loaded(
        self, source_message_id: int, timeout: float = 12.0
    ) -> tuple[Any, dict]:
        """（无锁）确保源音频消息已加载歌词：必要时点 📖，等源 bot 原地编辑后解析。"""
        msg = await self._get_message(int(source_message_id))
        if msg is None:
            raise MusicSourceProtocolError(f"源音频消息不存在：id={source_message_id}")

        def _parse(m: Any) -> tuple[Optional[str], str]:
            btns = button_data_list(m)
            lf = next((d for d in btns if re.fullmatch(r"lyricfile[0-9a-fA-F]{32}", d)), None)
            return lf, extract_lyrics_body(_raw_text(m))

        lf, body = _parse(msg)
        if lf and body:
            return msg, {
                "body": body,
                "raw_text": _raw_text(msg),
                "message_id": int(getattr(msg, "id", source_message_id)),
                "lyricfile_data": lf,
                "available_qualities": parse_available_qualities(msg),
                "elapsed_s": 0.0,
                "already_loaded": True,
            }
        lyric_data = next(
            (d for d in button_data_list(msg) if re.fullmatch(r"lyric[0-9a-fA-F]{32}", d)),
            None,
        )
        if lyric_data is None and not lf:
            raise MusicSourceProtocolError(
                f"源音频消息没有 📖 歌词按钮（id={getattr(msg, 'id', source_message_id)}）"
            )
        before_text = _raw_text(msg)
        t0 = time.monotonic()
        if lyric_data is not None:
            await self._callback(int(msg.id), lyric_data.encode("utf-8"))
        deadline = time.monotonic() + max(0.5, float(timeout))
        last = msg
        while time.monotonic() < deadline:
            await asyncio.sleep(0.35)
            cur = await self._get_message(int(source_message_id))
            if cur is None:
                continue
            last = cur
            lf2, body2 = _parse(cur)
            if (lf2 and body2) or (body2 and _raw_text(cur) != before_text) or (lf2 and _raw_text(cur) != before_text):
                break
        lf2, body2 = _parse(last)
        if not body2 and not lf2:
            raise MusicSourceTimeout(
                f"歌词获取超时（{timeout:.0f}s 内源未返回歌词；message_id={source_message_id}）"
            )
        return last, {
            "body": body2,
            "raw_text": _raw_text(last),
            "message_id": int(getattr(last, "id", source_message_id)),
            "lyricfile_data": lf2,
            "available_qualities": parse_available_qualities(last),
            "elapsed_s": round(time.monotonic() - t0, 2),
            "already_loaded": False,
        }

    async def get_lyrics(
        self, track_hash: str = "", *, source_message_id: int, timeout: float = 12.0
    ) -> dict:
        """获取源音频消息的歌词（点 📖 → 源 bot 原地编辑消息）。

        返回 ``{body, raw_text, message_id, lyricfile_data, available_qualities, elapsed_s}``；
        若已加载过（有 lyricfile 且 body 非空）则不重复点击。超时抛 MusicSourceTimeout，
        无消息/无按钮抛 MusicSourceProtocolError。
        """
        async with self._op_lock:
            await self._ensure_connected()
            _msg, data = await self._ensure_lyrics_loaded(int(source_message_id), timeout)
            return data

    async def get_lyric_file(
        self,
        track_hash: str = "",
        *,
        source_message_id: int,
        dest_dir: Optional[str | os.PathLike] = None,
        timeout: float = 15.0,
    ) -> dict:
        """获取完整歌词文件（先在需要时加载歌词 → 点 📄 lyricfile → 下载新到的 .lrc 文档）。

        返回 ``{local_path, file_name, size, mime, message_id, caption, elapsed_s}``；
        落盘到 ``<dest_dir 或 download_dir>/lyrics/``；超时 MusicSourceTimeout，
        无按钮/无消息 MusicSourceProtocolError，下载失败 MusicSourceDownloadError。
        """
        async with self._op_lock:
            await self._ensure_connected()
            msg, lyr = await self._ensure_lyrics_loaded(int(source_message_id), min(float(timeout), 12.0))
            lf = lyr.get("lyricfile_data")
            if not lf:
                raise MusicSourceProtocolError(
                    f"源音频消息没有 📄 完整歌词按钮（id={getattr(msg, 'id', source_message_id)}）"
                )
            baseline = max(await self._baseline(), int(getattr(msg, "id", 0) or 0))
            t0 = time.monotonic()
            await self._callback(int(msg.id), str(lf).encode("utf-8"))
            deadline = time.monotonic() + max(0.5, float(timeout))
            found: Any = None
            while time.monotonic() < deadline:
                await asyncio.sleep(0.4)
                msgs = await self._call_tg(
                    lambda: self._client.get_messages(self._bot, limit=10),
                    what="lyricfile poll",
                )
                for m in msgs or []:
                    if getattr(m, "out", False):
                        continue
                    if int(getattr(m, "id", 0) or 0) <= baseline:
                        continue
                    doc = getattr(getattr(m, "media", None), "document", None)
                    if doc is None:
                        continue
                    if _media_kind(m) == "audio":
                        continue
                    name = (_file_info(m) or {}).get("name") or _attr_filename(m) or ""
                    if name.lower().endswith(".lrc") or _media_kind(m) == "document":
                        found = m
                        break
                if found is not None:
                    break
            if found is None:
                raise MusicSourceTimeout(
                    f"完整歌词文件获取超时（{timeout:.0f}s 内未收到 .lrc 文档；message_id={source_message_id}）"
                )
            raw_name = (_file_info(found) or {}).get("name") or _attr_filename(found) or ""
            if not raw_name:
                h = track_hash or str(lf)[len("lyricfile") :]
                raw_name = f"{(h or 'lyrics')[:8]}.lrc"
            if not raw_name.lower().endswith(".lrc"):
                raw_name += ".lrc"
            safe = sanitize_filename(raw_name, fallback="lyrics.lrc")
            if not safe.lower().endswith(".lrc"):
                safe += ".lrc"
            out_dir = Path(dest_dir if dest_dir is not None else self.download_dir).expanduser().resolve() / "lyrics"
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise MusicSourceDownloadError(f"无法创建歌词目录 {out_dir}: {exc}") from exc
            local_path = out_dir / safe
            tmp_path = out_dir / (safe + ".part")
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
                dl = await asyncio.wait_for(
                    self._client.download_media(found, file=str(tmp_path)),
                    timeout=self.download_timeout,
                )
                got = Path(dl) if dl else tmp_path
                if not got.exists():
                    raise MusicSourceDownloadError(f"歌词文件下载后不存在：{got}")
                size = got.stat().st_size
                if size <= 0:
                    raise MusicSourceDownloadError(f"歌词文件为空：{got.name}")
                os.replace(str(got), str(local_path))
                return {
                    "local_path": str(local_path),
                    "file_name": safe,
                    "size": int(size),
                    "mime": (_doc_info(found) or {}).get("mime") or "",
                    "message_id": int(getattr(found, "id", 0) or 0),
                    "caption": _raw_text(found),
                    "elapsed_s": round(time.monotonic() - t0, 2),
                }
            except MusicSourceError:
                _unlink_quietly(tmp_path)
                raise
            except (asyncio.TimeoutError, TimeoutError) as exc:
                _unlink_quietly(tmp_path)
                raise MusicSourceDownloadError(f"歌词文件下载超时：{safe}") from exc
            except Exception as exc:
                _unlink_quietly(tmp_path)
                if isinstance(exc, MusicSourceDownloadError):
                    raise
                raise MusicSourceDownloadError(
                    f"歌词文件下载失败：{type(exc).__name__}: {exc}"
                ) from exc

    async def resolve_and_fetch(
        self,
        query: str,
        *,
        index: int = 1,
        quality: str = "mp3",
        dest_dir: Optional[str | os.PathLike] = None,
        timeout: Optional[float] = None,
        download: bool = True,
    ) -> AudioResult:
        """一步到位：搜索 -> 选第 ``index`` 条（1 起）-> 取音频。

        返回的 ``AudioResult.track`` 指向选中的 :class:`Track`。
        搜索无结果抛 :class:`MusicSourceNotFound`；``index`` 越界抛 :class:`MusicSourceNotFound`。
        """
        tracks = await self.search(query, timeout=timeout)
        if not tracks:
            raise MusicSourceNotFound(f"搜索 {query!r} 没有结果")
        idx = int(index)
        if idx < 1 or idx > len(tracks):
            raise MusicSourceNotFound(
                f"index={idx} 越界：搜索 {query!r} 共 {len(tracks)} 条（1..{len(tracks)}）"
            )
        tr = tracks[idx - 1]
        return await self.fetch(
            tr.hash,
            quality=quality,
            dest_dir=dest_dir,
            timeout=timeout,
            download=download,
            track=tr,
        )

    # -- 内部：取歌单步 / 下载 -------------------------------------------------

    async def _fetch_once(
        self, h: str, q: str, timeout: float
    ) -> tuple[Any, dict, Optional[float], Optional[float]]:
        """一次取歌尝试：返回 (audio_msg, request_info, first_reply_s, callback_elapsed_s)。"""
        t0 = time.monotonic()
        baseline = await self._baseline()
        sent = await self._send(f"/start id-{h}")
        sent_id = int(getattr(sent, "id", 0) or 0)
        baseline = max(baseline, sent_id)
        base_msg, new, first_s = await self._wait_for(
            lambda m: _is_audio_for(m, h),
            baseline,
            timeout,
            hint_pred=self._error_hint,
            label=f"start id-{h[:8]}",
        )
        if base_msg is None:
            raise self._classify_no_response(new, f"/start id-{h}")
        info: dict[str, Any] = {
            "mode": "start",
            "start_payload": f"id-{h}",
            "sent_message_id": sent_id,
            "start_reply_message_id": getattr(base_msg, "id", None),
            "start_reply_mime": _audio_mime(base_msg),
            "texts_before_start_audio": [_raw_text(m) for m in new if _media_kind(m) != "audio"],
        }
        if q == "mp3":
            info["base_audio_message_id"] = getattr(base_msg, "id", None)
            info["available_qualities"] = parse_available_qualities(base_msg)
            info["elapsed_s"] = round(time.monotonic() - t0, 2)
            return base_msg, info, first_s, None

        # --- 音质：在基础音频消息上点对应按钮 ---
        prefix = QUALITY_BUTTON_PREFIX[q]
        btn = f"{prefix}{h}"
        btns = button_data_list(base_msg)
        if btn not in btns:
            avail = [
                d[: -len(h)] for d in btns if d.endswith(h) and d[: -len(h)] in ("hires", "hq", "flac")
            ]
            # 缓存 base mp3：调用方退回 mp3 时复用，避免立刻重发 /start 被 bot 限流
            self._base_audio_cache = (h, base_msg, time.monotonic())
            raise MusicSourceQualityUnavailable(
                f"曲目 {h} 的基础音频消息没有 {q} 按钮（data={btn!r}）；该曲目可用音质按钮：{avail or '无'}",
                available=avail,
            )
        before = await self._baseline()
        before = max(before, int(getattr(base_msg, "id", 0) or 0))
        cb_t0 = time.monotonic()
        ans = await self._callback(int(base_msg.id), btn.encode("utf-8"))
        cb_el = round(time.monotonic() - cb_t0, 2)
        ans_msg = getattr(ans, "message", None)
        ans_dump = {
            "message": ans_msg,
            "alert": getattr(ans, "alert", None),
            "url": getattr(ans, "url", None),
            "cache_time": getattr(ans, "cache_time", None),
        }
        # bot 有时用 callback answer 的 message 带错误/限流信息（实测成功为 'ok'）
        if ans_msg and not re.fullmatch(r"(?i)\s*ok\s*", str(ans_msg)):
            txt = str(ans_msg)
            if RATE_LIMIT_RE.search(txt):
                raise MusicSourceRateLimit(f"{q} 回调：bot 提示操作频繁：{txt[:200]}", retry_after=10.0)
        # 等音频：既接受 hash 匹配的音频，也接受 mime 家族匹配的新音频（bot 对某些歌会回
        # 多个专辑版本，真 FLAC 的按钮 hash 可能与所选曲目不同，见 _pick_quality_audio）。
        q_msg, q_new, q_first = await self._wait_for(
            lambda m: _is_audio_for(m, h)
            or (_media_kind(m) == "audio" and _mime_family_ok(_audio_mime(m), q)),
            before,
            timeout,
            hint_pred=self._error_hint,
            label=f"{q} callback {h[:8]}",
        )
        if q_msg is None:
            exc = self._classify_no_response(q_new, f"{q} 回调（{btn}）")
            if isinstance(exc, MusicSourceProtocolError) and ans_msg and not re.fullmatch(r"(?i)\s*ok\s*", str(ans_msg)):
                exc = MusicSourceProtocolError(f"{exc}；callback_answer={ans_msg!r}")
            raise exc
        # 多等一小段，收集同一回调连续发来的其它专辑版本，再挑最终音频
        all_new = await self._collect_more(before)
        chosen, pick_info = _pick_quality_audio(q, h, all_new, hash_matched=q_msg)
        if chosen is not None:
            q_msg = chosen
        info.update(
            {
                "mode": "start+callback",
                "base_audio_message_id": getattr(base_msg, "id", None),
                "available_qualities": parse_available_qualities(base_msg),
                "callback_data": btn,
                "callback_answer": ans_dump,
                "callback_elapsed_s": cb_el,
                "texts_before_quality_audio": [_raw_text(m) for m in all_new if _media_kind(m) != "audio"],
                "hash_matched": bool(pick_info.get("hash_matched", True)),
                "pick": pick_info,
                "elapsed_s": round(time.monotonic() - t0, 2),
            }
        )
        return q_msg, info, q_first, cb_el

    async def _download_audio(
        self, msg: Any, track_hash: str, quality: str, base_dir: Path
    ) -> dict:
        """下载音频到 ``base_dir/<hash16>-<quality>/<文件名>``，带校验、重试、临时文件清理。"""
        doc = _doc_info(msg) or {}
        f = _file_info(msg) or {}
        mime = (doc.get("mime") or f.get("mime") or "").lower()
        expected = int(doc.get("size") or f.get("size") or 0)
        orig_name = f.get("name") or _attr_filename(msg) or f"music-source-{track_hash[:12]}-{quality}.{_MIME_EXT.get(mime, 'bin')}"
        safe = sanitize_filename(orig_name, fallback=f"music-source-{track_hash[:12]}-{quality}.{_MIME_EXT.get(mime, 'bin')}")
        local_dir = base_dir / f"{track_hash[:16]}-{quality}"
        try:
            local_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise MusicSourceDownloadError(f"无法创建下载目录 {local_dir}: {exc}") from exc
        local_path = local_dir / safe
        tmp_path = local_dir / (safe + ".part")

        attempts = 2
        last_err: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
                if local_path.exists():
                    local_path.unlink()
                dl = await asyncio.wait_for(
                    self._client.download_media(msg, file=str(tmp_path)),
                    timeout=self.download_timeout,
                )
                got_path = Path(dl) if dl else tmp_path
                if not got_path.exists():
                    raise MusicSourceDownloadError(f"下载后文件不存在：{got_path}")
                got_size = got_path.stat().st_size
                if expected and got_size != expected:
                    raise MusicSourceDownloadError(
                        f"下载大小不符：期望 {expected} B，实际 {got_size} B（{got_path.name}）"
                    )
                if got_size <= 0:
                    raise MusicSourceDownloadError(f"下载文件为空：{got_path.name}")
                # 原子落地
                os.replace(str(got_path), str(local_path))
                h = hashlib.sha256()
                with open(local_path, "rb") as fp:
                    for chunk in iter(lambda: fp.read(1024 * 1024), b""):
                        h.update(chunk)
                return {
                    "local_path": str(local_path),
                    "sha256": h.hexdigest(),
                    "size": int(got_size),
                }
            except asyncio.CancelledError:
                _unlink_quietly(tmp_path)
                raise
            except FloodWaitError as exc:
                last_err = exc
                wait = float(getattr(exc, "seconds", 1) or 1) + 1.0
                log.warning("下载触发 FLOOD_WAIT %ss，等待后重试 (%d/%d)", int(wait), attempt + 1, attempts)
                _unlink_quietly(tmp_path)
                await asyncio.sleep(wait)
            except (asyncio.TimeoutError, TimeoutError) as exc:
                last_err = exc
                _unlink_quietly(tmp_path)
                log.warning("下载超时（>%.0fs），重试 (%d/%d)", self.download_timeout, attempt + 1, attempts)
            except MusicSourceDownloadError as exc:
                last_err = exc
                _unlink_quietly(tmp_path)
                log.warning("下载失败：%s；重试 (%d/%d)", exc, attempt + 1, attempts)
            except Exception as exc:
                last_err = exc
                _unlink_quietly(tmp_path)
                log.warning("下载异常 %r；重试 (%d/%d)", exc, attempt + 1, attempts)
        _unlink_quietly(tmp_path)
        raise MusicSourceDownloadError(
            f"音频下载失败（{attempts} 次尝试）：{type(last_err).__name__ if last_err else 'Error'}: {last_err}"
        ) from last_err


def _attr_filename(msg: Any) -> Optional[str]:
    doc = _doc_info(msg) or {}
    for a in doc.get("attrs", []):
        if a.get("cls") == "DocumentAttributeFilename" and a.get("file_name"):
            return a["file_name"]
    return None


def _unlink_quietly(path: Path) -> None:
    try:
        p = Path(path)
        if p.exists():
            p.unlink()
    except Exception:  # pragma: no cover
        pass


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def _axis_defaults(args: argparse.Namespace) -> dict:
    """从 CLI 参数构造 MusicSourceClient 关键字参数；凭据只走参数/env。"""
    kw: dict[str, Any] = {}
    if getattr(args, "session", None):
        kw["session_path"] = args.session
    if getattr(args, "api_id", None) is not None:
        kw["api_id"] = args.api_id
    if getattr(args, "api_hash", None) is not None:
        kw["api_hash"] = args.api_hash
    if getattr(args, "out", None):
        kw["download_dir"] = args.out
    if getattr(args, "timeout", None) is not None:
        kw["timeout"] = args.timeout
    return kw


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--session", default=None, help="Telethon session 路径（默认读 MUSIC_SOURCE_SESSION/TG_SESSION）")
    common.add_argument("--api-id", type=int, default=None, help="Telegram api_id（默认读 MUSIC_SOURCE_API_ID/TG_API_ID）")
    common.add_argument("--api-hash", default=None, help="Telegram api_hash（默认读 MUSIC_SOURCE_API_HASH/TG_API_HASH）")
    common.add_argument("--out", default=None, help="下载目录（默认读 MUSIC_SOURCE_DOWNLOAD_DIR 或 ./music_source_downloads）")
    common.add_argument("--timeout", type=float, default=None, help="等待 bot 回复的单步超时秒数（默认 25）")
    common.add_argument("--json", action="store_true", help="输出 JSON（默认人类可读）")
    common.add_argument("-v", "--verbose", action="store_true", help="调试日志（不打印凭据）")

    p = argparse.ArgumentParser(
        prog="music_source_client.py",
        description="音乐源客户端（真实后端 @VmomoVBot / MusicFinder）：搜索 / 取歌 / e2e / 账户。凭据只从参数或环境变量读取。",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", parents=[common], help="搜索歌曲，列出 10 条候选（含 hash）")
    s.add_argument("query", help="歌曲名/歌手名（不能以 / 开头）")

    f = sub.add_parser("fetch", parents=[common], help="按 hash 取音频并保存")
    f.add_argument("hash", help="32 位 hex / id-<hash> / t.me 链接")
    f.add_argument("--quality", default="mp3", help="mp3（默认）/ hq / hires / flac(别名 sq)")
    f.add_argument("--no-download", action="store_true", help="只取消息元数据，不下载文件")

    e = sub.add_parser("e2e", parents=[common], help="端到端：搜索 -> 选第 N 条 -> 取音频 -> 落盘 -> 输出证据")
    e.add_argument("query", help="歌曲名/歌手名")
    e.add_argument("--pick", type=int, default=1, help="选第几条结果（1 起，默认 1）")
    e.add_argument("--quality", default="mp3", help="mp3（默认）/ hq / hires / flac")
    e.add_argument("--evidence-dir", default=None, help="把脱敏证据 JSON 写到该目录（e2e-<时间>.json）")

    sub.add_parser("account", parents=[common], help="读取 /vip 账户信息（积分、VIP/无损状态、到期时间）")
    return p


async def _run_cli(args: argparse.Namespace) -> int:
    client = MusicSourceClient(**_axis_defaults(args))
    rc = 0
    async with client:
        if args.cmd == "search":
            tracks = await client.search(args.query)
            uid = client._uid_hint
            if args.json:
                payload = {
                    "query": args.query,
                    "count": len(tracks),
                    "tracks": [t.to_dict(redact=True) for t in tracks],
                    "message_id": (client.last_search or {}).get("message_id"),
                    "elapsed_s": (client.last_search or {}).get("elapsed_s"),
                }
                print(json.dumps(redact_obj(payload, uid), ensure_ascii=False, indent=2))
            else:
                if not tracks:
                    print(f"未找到结果：{args.query!r}")
                for t in tracks:
                    print(f"{t.index:>2}. {t.title} — {t.artist}  [{t.hash}]  {t.raw_link}")
                if tracks:
                    print(
                        f"\n共 {len(tracks)} 条；消息 id={ (client.last_search or {}).get('message_id') }"
                        f"；耗时 {(client.last_search or {}).get('elapsed_s')}s"
                    )
            if not tracks:
                rc = 2  # 无结果（脚本可区分）
        elif args.cmd == "fetch":
            audio = await client.fetch(
                args.hash,
                quality=args.quality,
                dest_dir=args.out,
                download=not args.no_download,
            )
            uid = client._uid_hint
            if args.json:
                print(json.dumps(redact_obj(audio.to_dict(redact=True), uid), ensure_ascii=False, indent=2))
            else:
                print(f"标题：{audio.title}")
                print(f"歌手：{audio.artist}")
                print(f"时长：{audio.duration}s  音质：{audio.quality}（detected={audio.detected_quality}）")
                print(f"MIME：{audio.mime}  大小：{audio.size} B ({audio.size / 1048576:.2f} MiB)")
                print(f"文件名：{audio.file_name}")
                if audio.local_path:
                    print(f"本地：{audio.local_path}")
                    print(f"SHA256：{audio.sha256}")
                print(f"消息 id：{audio.message_id}  耗时：{(audio.raw.get('request') or {}).get('elapsed_s')}s")
        elif args.cmd == "e2e":
            t0 = time.monotonic()
            tracks = await client.search(args.query)
            if not tracks:
                raise MusicSourceNotFound(f"搜索 {args.query!r} 没有结果")
            if args.pick < 1 or args.pick > len(tracks):
                raise MusicSourceNotFound(f"--pick={args.pick} 越界：共 {len(tracks)} 条")
            track = tracks[args.pick - 1]
            audio = await client.fetch(
                track.hash, quality=args.quality, dest_dir=args.out, track=track
            )
            elapsed = round(time.monotonic() - t0, 2)
            uid = client._uid_hint
            report = {
                "generated_at": _now_iso(),
                "query": args.query,
                "pick": args.pick,
                "tracks": [t.to_dict(redact=True) for t in tracks],
                "audio": audio.to_dict(redact=True),
                "elapsed_s": elapsed,
                "search_message_id": (client.last_search or {}).get("message_id"),
                "search_elapsed_s": (client.last_search or {}).get("elapsed_s"),
            }
            if args.evidence_dir:
                edir = Path(args.evidence_dir).expanduser().resolve()
                edir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d-%H%M%S")
                ep = edir / f"e2e-{stamp}.json"
                ep.write_text(
                    json.dumps(redact_obj(report, uid), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                report["evidence_file"] = str(ep)
            if args.json:
                print(json.dumps(redact_obj(report, uid), ensure_ascii=False, indent=2))
            else:
                print(f"查询：{args.query!r} -> 选中第 {args.pick} 条：{track.title} — {track.artist}")
                print(f"hash：{track.hash}")
                print(f"音质：{audio.quality}（detected={audio.detected_quality}）  MIME：{audio.mime}")
                print(f"大小：{audio.size} B ({audio.size / 1048576:.2f} MiB)  时长：{audio.duration}s")
                print(f"本地：{audio.local_path}")
                print(f"SHA256：{audio.sha256}")
                print(f"耗时：{elapsed}s（搜索 {(client.last_search or {}).get('elapsed_s')}s）")
                if report.get("evidence_file"):
                    print(f"证据：{report['evidence_file']}")
        elif args.cmd == "account":
            acc = await client.account()
            uid = client._uid_hint
            if args.json:
                print(json.dumps(redact_obj(acc, uid), ensure_ascii=False, indent=2))
            else:
                print(f"用户 ID：{uid or '?'}")
                print(f"VIP/无损：{acc['vip']}  到期：{acc['vip_expires']}")
                print(f"积分：{acc['points']}  语言：{acc['language']}")
        else:  # pragma: no cover
            raise MusicSourceConfigError(f"未知子命令: {args.cmd}")
    return rc


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        return asyncio.run(_run_cli(args))
    except MusicSourceError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"error": type(exc).__name__, "message": redact_text(str(exc))}, ensure_ascii=False))
        print(f"[{type(exc).__name__}] {redact_text(str(exc))}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
