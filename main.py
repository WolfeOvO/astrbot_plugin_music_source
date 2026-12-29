"""astrbot_plugin_music_source — QQ 音乐音源 / 音乐点歌插件。

底层通过「已登录的 Telegram 用户账号」（Telethon userbot session）向音乐源机器人
（默认 @VmomoVBot / MusicFinder）搜索歌曲并取回音频，再通过 AstrBot 的
QQ / Telegram 平台把音频发回请求者。

为什么需要「用户账号 session」而不是 bot token：
    Telegram 禁止 bot 与 bot 私聊（Bot API 报 400 USER_BOT_TO_BOT_DISABLED），
    音乐源机器人又只支持私聊（inline 模式不可用）。因此由插件用用户账号的
    Telethon session（MTProto userbot）代发请求，再经 AstrBot 转发音频。

交互：
    /music <歌名>              → 搜索，列出 1-10 首
    回复序号 1-10              → 取该首音频并发送（同一会话同一发送者）
    回复「取消」               → 放弃
    /music <歌名> #2           → 跳过列表，直接取第 2 首
    /music <歌名> --flac       → 指定音质（--mp3/--hq/--hires/--flac）
    /music 状态                → 查看音乐源账户积分/VIP
    /music帮助                 → 帮助

依赖：AstrBot >= 4.29；Telethon >= 1.42（AstrBot 容器通常已内置）。本目录下的
``music_source_client.py`` 是自包含的协议客户端（只依赖标准库 + telethon）。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import File, Plain
from astrbot.api.star import Context, Star, register
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

from .music_source_client import (
    AudioResult,
    MusicSourceAuthError,
    MusicSourceClient,
    MusicSourceConfigError,
    MusicSourceConnectionError,
    MusicSourceDownloadError,
    MusicSourceError,
    MusicSourceNotFound,
    MusicSourcePageBoundary,
    MusicSourceProtocolError,
    MusicSourceQualityUnavailable,
    MusicSourceRateLimit,
    MusicSourceTimeout,
    Track,
    button_data_list,
    normalize_quality,
)

PLUGIN_NAME = "astrbot_plugin_music_source"
PLUGIN_VERSION = "1.1.0"
#: 默认音乐源机器人（可在插件配置 source_bot 覆盖；不是前端 bot）。
SOURCE_BOT_USERNAME = "VmomoVBot"

QUALITY_LABELS = {
    "mp3": "MP3 标准",
    "hq": "HQ 320k",
    "hires": "Hi-Res 无损",
    "flac": "FLAC 无损",
}
QUALITY_FLAGS = {
    "--mp3": "mp3",
    "--hq": "hq",
    "--hires": "hires",
    "--hi-res": "hires",
    "--flac": "flac",
    "--sq": "flac",
}
SUPPORTED_QUALITIES = ("mp3", "hq", "hires", "flac")
#: 选歌回复里可用的音质词（``1 flac`` / ``1 --hq`` / ``1 无损`` …）。
QUALITY_WORDS = {
    "mp3": "mp3",
    "标准": "mp3",
    "hq": "hq",
    "高品质": "hq",
    "高品": "hq",
    "320k": "hq",
    "hires": "hires",
    "hi-res": "hires",
    "hi_res": "hires",
    "高解析": "hires",
    "flac": "flac",
    "sq": "flac",
    "无损": "flac",
    "lossless": "flac",
}

# 唤醒前缀可能已被 AstrBot 剥掉；这里兼容裸命令与带前缀/带 @bot 的写法。
_CMD_RE = re.compile(
    r"^[/#]?\s*(?:music|点歌)(?:@[A-Za-z0-9_]+)?(?:\s+|$)",
    re.IGNORECASE,
)
_INDEX_RE = re.compile(r"(?:^|\s)#(\d{1,2})\s*$")
_CANCEL_WORDS = {"取消", "cancel", "q", "算了", "不要了", "不用了"}
_PAGE_NEXT_WORDS = {"下一页", "下页", "下一頁", "next", "n", "more", "更多", "继续"}
_PAGE_PREV_WORDS = {"上一页", "上页", "上一頁", "prev", "previous", "back", "b"}
_PAGE_NEXT_SYMBOLS = {"➡", "▶", "⏩", "⏭"}
_PAGE_PREV_SYMBOLS = {"⬅", "◀", "⏪", "⏮"}
_HELP_WORDS = {"帮助", "help", "?", "？", "-h", "--help"}
_ACCOUNT_WORDS = {"状态", "账户", "账号", "积分", "account"}


# ---------------------------------------------------------------------------
# 纯函数（可离线单测）
# ---------------------------------------------------------------------------


def parse_music_args(
    text: str, default_quality: str = "mp3"
) -> tuple[str, Optional[int], str]:
    """解析 ``music``（别名 点歌）命令后的参数。

    返回 ``(query, direct_index, quality)``：
    * ``query``：去掉命令名、音质 flag、末尾 ``#N`` 后的搜索词；
    * ``direct_index``：``#N`` 指定的直接选歌序号（1 起），没有则 None；
    * ``quality``：``--flac`` 等 flag 指定的音质，否则用默认音质。
    """
    raw = (text or "").strip()
    m = _CMD_RE.match(raw)
    if m:
        rest = raw[m.end() :].strip()
    else:
        # 容错：若调用方传的是纯参数（无命令名），按纯参数处理；但含空格的第一段
        # 若像命令则剥掉。
        parts = raw.split(None, 1)
        if parts and _CMD_RE.match(parts[0]):
            rest = parts[1].strip() if len(parts) > 1 else ""
        else:
            rest = raw

    q = normalize_quality(default_quality) if default_quality else "mp3"
    toks = rest.split()
    kept: list[str] = []
    for tok in toks:
        low = tok.lower()
        if low in QUALITY_FLAGS:
            q = QUALITY_FLAGS[low]
            continue
        kept.append(tok)
    rest2 = " ".join(kept).strip()

    index: Optional[int] = None
    mm = _INDEX_RE.search(rest2)
    if mm:
        index = int(mm.group(1))
        rest2 = rest2[: mm.start()].strip()

    return rest2, index, q


def quality_from_token(tok: str) -> Optional[str]:
    """把单个 token 解析成音质（``--flac`` / ``flac`` / ``sq`` / ``无损`` …）；不是音质返回 None。"""
    t = (tok or "").strip().lower()
    if not t:
        return None
    if t in QUALITY_FLAGS:
        return QUALITY_FLAGS[t]
    return QUALITY_WORDS.get(t)


def explicit_quality(text: str) -> Optional[str]:
    """文本里显式带的音质（只认 ``--flac`` 这类 flag，供 ``/music 1 --flac`` 用）。"""
    for tok in (text or "").split():
        low = tok.lower()
        if low in QUALITY_FLAGS:
            return QUALITY_FLAGS[low]
    return None


def num_emoji(n: int) -> str:
    """列表序号 emoji：1–9 → 1️⃣…9️⃣；10 → 🔟；其它回退 ``n.``。"""
    n = int(n)
    if 1 <= n <= 9:
        return f"{n}\ufe0f\u20e3"
    if n == 10:
        return "🔟"
    return f"{n}."


def _parse_index_token(tok: str) -> Optional[int]:
    """解析选歌序号 token：``1`` / ``1️⃣`` / ``1⃣`` / ``🔟`` / ``10``；否则 None。"""
    t = (tok or "").strip()
    if not t:
        return None
    if t.isdigit():
        v = int(t)
        return v if 1 <= v <= 99 else None
    norm = t.replace("\ufe0f", "").replace("\ufe0e", "")
    if norm == "🔟":
        return 10
    # keycap emoji：数字 + U+20E3（如 1⃣）
    if len(norm) == 2 and norm[0] in "123456789" and norm[1] == "\u20e3":
        return int(norm[0])
    return None


def parse_select_reply(text: str) -> Optional[tuple[int, Optional[str]]]:
    """解析选歌回复：``1`` / ``1️⃣`` / ``🔟`` / ``1 flac`` / ``1 --hq`` / ``1 无损``。

    返回 ``(序号, 音质或 None)``；不是选歌回复（含未知后缀）返回 None。
    """
    raw = (text or "").strip()
    if not raw:
        return None
    toks = raw.split()
    idx = _parse_index_token(toks[0])
    if idx is None:
        return None
    q: Optional[str] = None
    for tok in toks[1:]:
        qq = quality_from_token(tok)
        if qq is None:
            return None
        q = qq
    return idx, q


def _strip_emoji_ws(text: str) -> str:
    """去掉 emoji / 变体选择符 / 空白 / 常见标点，用于匹配「⬅️ 上一页」这类回复。"""
    out: list[str] = []
    for ch in text or "":
        o = ord(ch)
        if ch.isspace() or o in (0xFE0E, 0xFE0F, 0x200D, 0x20E3):
            continue
        if (
            0x1F000 <= o <= 0x1FAFF
            or 0x2600 <= o <= 0x27BF
            or 0x2190 <= o <= 0x21FF
            or 0x2B00 <= o <= 0x2BFF
            or 0x25A0 <= o <= 0x25FF
            or o in (0x23E9, 0x23EA, 0x23EB, 0x23EC, 0x23F4, 0x23F5)
        ):
            continue
        if ch in "：:，,。.、|｜/()（）【】[]「」\"'":
            continue
        out.append(ch)
    return "".join(out).strip().lower()


def parse_page_word(text: str) -> Optional[int]:
    """翻页回复：下一页/Next/➡️/▶️ → 1；上一页/Prev/⬅️/◀️ → -1；否则 None。

    兼容带 emoji 的写法（``⬅️ 上一页``、``下一页 ➡️``、纯 ``➡️``）。
    """
    raw = (text or "").strip()
    if not raw:
        return None
    compact = raw.replace("\ufe0f", "").replace("\ufe0e", "").strip().lower()
    if compact in _PAGE_NEXT_SYMBOLS:
        return 1
    if compact in _PAGE_PREV_SYMBOLS:
        return -1
    core = _strip_emoji_ws(compact)
    if core in _PAGE_NEXT_WORDS:
        return 1
    if core in _PAGE_PREV_WORDS:
        return -1
    return None


def fmt_duration(seconds: Optional[int]) -> str:
    if not seconds or seconds <= 0:
        return "未知时长"
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def fmt_size(size: Optional[int]) -> str:
    if not size or size <= 0:
        return "未知大小"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.2f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"


def build_list_text(
    query: str,
    tracks: list[Track],
    timeout: int,
    quality: str = "mp3",
    page: int = 1,
    has_prev: bool = True,
    has_next: bool = True,
) -> str:
    cur = QUALITY_LABELS.get(quality, quality)
    nav: list[str] = []
    if has_prev:
        nav.append("⬅️ 上一页")
    if has_next:
        nav.append("➡️ 下一页")
    nav_cmds = " / ".join(
        (["「上一页」"] if has_prev else []) + (["「下一页」"] if has_next else [])
    )
    lines = [
        f"🎵 「{query}」搜索结果",
        f"📄 第 {page} 页",
        "",
    ]
    for i, t in enumerate(tracks, 1):
        title = (t.title or "未知歌曲").strip()
        artist = (t.artist or "未知歌手").strip()
        lines.append(f"{num_emoji(i)} {title} — {artist}")
    lines += [
        "",
        "━━━━━━━━━━━━━━━━",
        f"🎚️ 当前音质：{cur}",
        f"👉 回复序号取歌（1-{len(tracks)}），如：1",
        "🎼 换音质：回复「序号 音质」，如：1 flac / 1 hq / 1 hires / 1 mp3",
    ]
    if nav:
        lines += [
            "",
            " ｜ ".join(nav),
            f"🔁 回复{nav_cmds}翻页",
        ]
    lines += [
        "",
        f"❌ 回复「取消」放弃（{timeout}s 内有效）",
        f"✍️ 也可直接发：/music {query} #序号",
    ]
    return "\n".join(lines)


def build_caption(audio: AudioResult, short: bool = False) -> str:
    title = (audio.title or "未知歌曲").strip()
    artist = (audio.artist or "未知歌手").strip()
    q = QUALITY_LABELS.get(audio.quality, audio.quality)
    dur = fmt_duration(audio.duration)
    size = fmt_size(audio.size)
    if short:
        return f"🎵 {title} — {artist}｜{dur}｜{size}｜{q}"
    return (
        f"🎵 {title} — {artist}\n"
        f"⏱ {dur}｜{size}｜{q}"
    )


def build_fallback_text(track: Track, audio: Optional[AudioResult] = None) -> str:
    title = (track.title or "未知歌曲").strip()
    artist = (track.artist or "未知歌手").strip()
    lines = ["⚠ 音频发送失败，请稍后重试。"]
    lines.append(f"🎵 {title} — {artist}")
    if audio is not None:
        lines.append(f"（已取到 {fmt_size(audio.size)}，{QUALITY_LABELS.get(audio.quality, audio.quality)}）")
    return "\n".join(lines)


#: 发送音频后可继续回复「换音质 / 看歌词 / 下载完整歌词」的上下文有效期（秒）。
ACTIVE_TTL = 1800

#: QQ 发送语音/文件前的固定提示（用户要求：QQ 每次都发，且必须在语音/文件之前）。
QQ_SLOW_HINT = "📂文件稍大，拉取到QQ需要点时间，稍安勿躁~"

#: 源音频消息按钮上的音质（Hi-Res / HQ / SQ）→ 展示名与推荐回复词。
_ACTIVE_QUALITY_ORDER = ("hires", "hq", "flac")
_ACTIVE_QUALITY_LABELS = {"hires": "Hi-Res", "hq": "HQ", "flac": "SQ"}
_ACTIVE_QUALITY_KEYS = {"hires": "hi-res", "hq": "hq", "flac": "sq"}

_LYRIC_REPLY_WORDS = {"📖", "📖歌词", "歌词", "看歌词", "lyric", "lyrics"}
_LRC_REPLY_WORDS = {
    "📄", "📄歌词", "lrc", "歌词文件", "完整歌词", "完整版歌词",
    "完整歌词文件", "下载歌词", "歌词下载",
}


def _norm_reply(text: str) -> str:
    """规范化回复：去首尾空白/变体选择符并转小写（保留 emoji 本体）。"""
    return (text or "").strip().replace("\ufe0f", "").replace("\ufe0e", "").lower()


def is_lyric_reply(text: str) -> bool:
    """是否「看歌词」回复：``📖`` / ``歌词`` / ``看歌词`` / ``lyric``（可带 📖）。"""
    t = _norm_reply(text)
    if not t:
        return False
    if t in _LYRIC_REPLY_WORDS:
        return True
    if "📖" in t and "📄" not in t:
        return t.replace("📖", "").strip() in ("", "歌词", "看歌词", "lyric", "lyrics")
    return False


def is_lrc_reply(text: str) -> bool:
    """是否「下载完整歌词文件」回复：``📄`` / ``lrc`` / ``完整歌词``（可带 📄）。"""
    t = _norm_reply(text)
    if not t:
        return False
    if t in _LRC_REPLY_WORDS:
        return True
    if "📄" in t and "📖" not in t:
        return t.replace("📄", "").strip() in (
            "", "歌词", "lrc", "歌词文件", "完整歌词", "完整版歌词", "完整歌词文件", "下载歌词",
        )
    return False


def parse_quality_reply(text: str) -> Optional[str]:
    """解析发送音频后的换音质回复：``hq`` / ``hi-res`` / ``sq`` / ``flac`` / ``1 hq`` / ``1 --flac`` 等。"""
    toks = (text or "").strip().split()
    if not toks:
        return None
    if len(toks) == 1:
        return quality_from_token(toks[0])
    if len(toks) == 2 and _parse_index_token(toks[0]) is not None:
        return quality_from_token(toks[1])
    return None


def _available_quality_text(available: list[str]) -> str:
    labels = [
        _ACTIVE_QUALITY_LABELS[q]
        for q in _ACTIVE_QUALITY_ORDER
        if q in (available or [])
    ]
    return " / ".join(labels) if labels else "无"


def build_action_hint(available: list[str]) -> str:
    """音频发送后的后续操作提示：按源按钮可用音质 + 看歌词入口。"""
    lines: list[str] = []
    quals = [q for q in _ACTIVE_QUALITY_ORDER if q in (available or [])]
    if quals:
        labels = " / ".join(_ACTIVE_QUALITY_LABELS[q] for q in quals)
        replies = "".join("「" + _ACTIVE_QUALITY_KEYS[q] + "」" for q in quals)
        lines.append(f"🎚️ 可选音质：{labels}（回复{replies}切换）")
    lines.append("📖 看歌词：回复「歌词」")
    lines.append("📄 完整歌词：回复「lrc」")
    return "\n".join(lines)


def build_lyric_text(title: str, artist: str, body: str) -> str:
    """歌词消息：标题 + 歌词节选 + 截断标记 + 完整版入口。"""
    title = (title or "未知歌曲").strip()
    artist = (artist or "未知歌手").strip()
    body = (body or "").strip()
    head = f"📖 {title} — {artist}"
    if not body:
        return (
            f"{head}\n\n"
            "（未获取到歌词内容）\n"
            "📄 回复「lrc」下载完整歌词文件（.lrc）"
        )
    return (
        f"{head}\n\n"
        f"{body}\n\n"
        "===后续歌词已截断===\n"
        "📄 回复「lrc」下载完整歌词文件（.lrc）"
    )


def build_lrc_caption(file_name: str) -> str:
    return f"📄 完整歌词文件：{file_name}"


def build_help_text(
    default_quality: str = "mp3", select_timeout: int = 90, max_results: int = 10
) -> str:
    q = QUALITY_LABELS.get(default_quality, default_quality)
    timeout = int(select_timeout) if select_timeout else 90
    rows = min(10, max(1, int(max_results or 10)))
    return (
        "🎵 音乐点歌\n"
        "\n"
        "🔍 搜索\n"
        f"  /music <歌名或歌手>      搜索并列出候选（最多 {rows} 首/页，可翻页）\n"
        "  /music <歌名> #2         直接取第 2 首\n"
        "  /music <歌名> --flac     搜索时就指定音质（--mp3 / --hq / --hires / --flac）\n"
        "\n"
        f"🎧 选歌（{timeout}s 内有效）\n"
        f"  回复序号 1-{rows:<2}            取对应歌曲（默认 {q}）\n"
        "  回复 1 flac / 1 hq       选第 1 首并指定音质（mp3 / hq / hires / flac）\n"
        "  ⬅️ 上一页 / ➡️ 下一页      翻搜索结果页（也可发 /music 下一页）\n"
        "  回复「取消」             放弃本次选择\n"
        "\n"
        "🎚️ 听后操作（发送音频后 30 分钟内有效）\n"
        "  回复 hi-res / hq / sq / mp3  切换当前曲目音质（以曲目实际可用为准）\n"
        "  回复「歌词」            查看歌词（节选；完整版见下）\n"
        "  回复「lrc」             下载完整歌词文件（.lrc）\n"
        "\n"
        "👤 其它\n"
        "  /music 状态              查看账户积分 / VIP\n"
        "  /music 帮助              查看本帮助\n"
        "\n"
        "说明：插件通过已登录的 Telegram 账号取回音频，再经本机器人发回；"
        f"音质由你用命令选择，未指定时默认 {q}。\n"
        "无损（flac/hires）依赖取歌账号的会员/体验资格，且文件较大、传输较慢。"
    )


# ---------------------------------------------------------------------------
# 插件主体
# ---------------------------------------------------------------------------


@dataclass
class PendingSelection:
    key: str
    query: str
    tracks: list[Track]
    quality: str
    created_at: float
    expires_at: float
    sender_id: str = ""
    page: int = 1


@dataclass
class ActiveContext:
    """发送音频后的上下文：用于换音质 / 看歌词 / 下载完整歌词。"""

    key: str
    track: Track
    query: str
    quality: str
    audio: AudioResult
    source_message_id: int
    base_message_id: Optional[int]
    available: list[str] = field(default_factory=list)
    expires_at: float = 0.0


@register(
    PLUGIN_NAME,
    "WolfeOvO",
    "通过已登录的 Telegram 账号在线获取 QQ 音乐音频（支持 QQ / Telegram）",
    PLUGIN_VERSION,
)
class MusicSourcePlugin(Star):
    """QQ 音乐音源 / 音乐点歌插件。"""

    def __init__(self, context: Context, config: Any):
        super().__init__(context)
        self._config = config or {}
        self._data_dir = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME
        self._pending: dict[str, PendingSelection] = {}
        self._active: dict[str, ActiveContext] = {}
        self._client: Optional[MusicSourceClient] = None
        self._client_lock = asyncio.Lock()
        self._closing = False
        self._bg_tasks: list[asyncio.Task] = []
        self._last_sent_path: Optional[str] = None
        self._file_rotation_lock = asyncio.Lock()
        self._observer_attached = False

    # ---- 配置辅助 ---------------------------------------------------------

    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            v = self._config.get(key, default)
        except Exception:
            v = default
        if v is None:
            return default
        if isinstance(v, str) and not v.strip() and default is not None:
            return default
        return v

    def _debug(self) -> bool:
        return bool(self._cfg("debug", False))

    def _default_quality(self) -> str:
        q = str(self._cfg("default_quality", "mp3") or "mp3").strip().lower()
        return q if q in SUPPORTED_QUALITIES else "mp3"

    def _select_timeout(self) -> int:
        try:
            return max(10, int(self._cfg("select_timeout", 90)))
        except Exception:
            return 90

    def _max_results(self) -> int:
        try:
            return min(10, max(1, int(self._cfg("max_results", 10))))
        except Exception:
            return 10

    def _source_bot(self) -> str:
        """音乐源机器人用户名（配置 source_bot，缺省 VmomoVBot）。"""
        name = str(self._cfg("source_bot", SOURCE_BOT_USERNAME) or "").strip().lstrip("@")
        return name or SOURCE_BOT_USERNAME

    def _debug_front_bot(self) -> str:
        """debug/e2e 用的前端 bot 用户名（配置 debug_front_bot，可留空）。"""
        return str(self._cfg("debug_front_bot", "") or "").strip().lstrip("@")

    def _download_dir(self) -> Path:
        raw = str(
            self._cfg("download_dir", "")
            or (self._data_dir / "downloads")
        ).strip()
        return Path(raw).expanduser()

    def _file_ttl(self) -> int:
        try:
            return max(60, int(self._cfg("file_ttl", 3600)))
        except Exception:
            return 3600

    def _cleanup_delay(self) -> int:
        try:
            return max(5, int(self._cfg("cleanup_delay", 60)))
        except Exception:
            return 60

    # ---- 生命周期 ---------------------------------------------------------

    async def initialize(self) -> None:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._download_dir().mkdir(parents=True, exist_ok=True)
        except Exception as e:  # 目录不可写不应阻止插件加载
            logger.warning(f"[music_source] 创建下载目录失败: {e!r}")
        # NapCat 以非 root 身份读共享卷里的音频；目录给 755（不影响 session 文件 600）
        for d in (self._data_dir, self._download_dir()):
            try:
                os.chmod(d, 0o755)
            except OSError:
                pass
        logger.info(
            f"[music_source] 插件已加载 v{PLUGIN_VERSION}; data_dir={self._data_dir}; "
            f"default_quality={self._default_quality()}; debug={self._debug()}"
        )
        self._bg_tasks.append(
            asyncio.create_task(self._debug_watcher(), name="music-source-debug-watcher")
        )

    async def terminate(self) -> None:
        self._closing = True
        for t in self._bg_tasks:
            t.cancel()
        tasks = list(self._bg_tasks)
        self._bg_tasks.clear()
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.close()
            except Exception as e:
                logger.debug(f"[music_source] close client: {e!r}")
        logger.info("[music_source] 插件已卸载")

    # ---- Telegram 客户端（懒连接） ----------------------------------------

    async def _get_client(self) -> MusicSourceClient:
        if self._client is not None and self._client.connected:
            return self._client
        async with self._client_lock:
            if self._client is not None and self._client.connected:
                return self._client
            api_id_raw = self._cfg("tg_api_id", 0)
            try:
                api_id: Optional[int] = int(api_id_raw) if api_id_raw not in (0, "0", "", None) else None
            except Exception:
                api_id = None
            api_hash = str(self._cfg("tg_api_hash", "") or "").strip() or None
            session_path = str(
                self._cfg("session_path", "")
                or (self._data_dir / "music_user")
            ).strip()
            # Telethon 1.42(容器) 与 1.44(生成 session) 的 sessions 表差一列 tmp_auth_key；
            # 若旁路存在 .t142 兼容副本则优先用它（由 scripts/session_compat.py 或部署脚本生成）。
            _compat = session_path + ".t142"
            if Path(_compat + ".session").is_file():
                session_path = _compat
            try:
                timeout = float(self._cfg("search_timeout", 25))
            except Exception:
                timeout = 25.0
            try:
                download_timeout = float(self._cfg("download_timeout", 240))
            except Exception:
                download_timeout = 240.0
            try:
                retries = int(self._cfg("response_retries", 1))
            except Exception:
                retries = 1
            client = MusicSourceClient(
                session_path=session_path,
                api_id=api_id,
                api_hash=api_hash,
                download_dir=self._download_dir(),
                timeout=timeout,
                download_timeout=download_timeout,
                response_retries=retries,
                bot_username=self._source_bot(),
            )
            await client.connect()
            self._client = client
            self._attach_observer(client)
            logger.info(f"[music_source] Telethon 已连接（session={session_path}）")
            return client

    def _attach_observer(self, client: MusicSourceClient) -> None:
        """debug 时监听音乐源机器人（及可选的前端 bot）的入站消息，用于 E2E 验收取证。

        只记录这些 bot 的来消息（标题/文本/媒体大小），不记录其它聊天；仅
        debug=true 时生效。"""
        if self._observer_attached or not self._debug():
            return
        tg = getattr(client, "_client", None)
        if tg is None:
            return
        try:
            from telethon import events as tg_events

            async def _observer(event: Any) -> None:
                try:
                    sender = await event.get_sender()
                    uname = (getattr(sender, "username", None) or "").lower()
                    targets = {self._source_bot().lower()}
                    front = self._debug_front_bot().lower()
                    if front:
                        targets.add(front)
                    if uname not in targets:
                        return
                    msg = getattr(event, "message", None)
                    media = ""
                    if msg is not None and getattr(msg, "media", None) is not None:
                        doc = getattr(msg.media, "document", None)
                        if doc is not None:
                            media = (
                                f"document mime={getattr(doc, 'mime_type', None)} "
                                f"size={getattr(doc, 'size', None)}"
                            )
                        else:
                            media = type(msg.media).__name__
                    rec = {
                        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "from": uname,
                        "text": (event.raw_text or "")[:200].replace("\n", " "),
                        "media": media,
                        "id": getattr(msg, "id", None),
                        "out": getattr(msg, "out", None),
                        "sender_id": getattr(msg, "sender_id", None),
                        "chat_id": getattr(event, "chat_id", None),
                        "reply_to": getattr(getattr(msg, "reply_to", None), "reply_to_msg_id", None),
                        "btns": button_data_list(msg)[:12],
                        "inbox": list(getattr(client, "_inbox", {}))[-6:],
                        "bot_id": getattr(client, "_bot_id", None),
                    }
                    logger.info(f"[music_source-e2e] TG <- @{uname}: {json.dumps(rec, ensure_ascii=False)}")
                    try:
                        self._data_dir.mkdir(parents=True, exist_ok=True)
                        with (self._data_dir / "e2e_observer.jsonl").open(
                            "a", encoding="utf-8"
                        ) as f:
                            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    except Exception:
                        pass
                except Exception as e:
                    logger.debug(f"[music_source-e2e] observer: {e!r}")

            tg.add_event_handler(_observer, tg_events.NewMessage(incoming=True))
            self._observer_attached = True
            target_desc = f"@{self._source_bot()}"
            if self._debug_front_bot():
                target_desc += f" / @{self._debug_front_bot()}"
            logger.info(f"[music_source] debug 观察器已挂载（监听 {target_desc}）")
        except Exception as e:
            logger.warning(f"[music_source] 挂载 debug 观察器失败: {e!r}")

    @staticmethod
    def _is_benign_disconnect(e: BaseException) -> bool:
        name = type(e).__name__.lower()
        return any(
            s in name
            for s in ("disconnect", "connection", "serverclosed", "timedout", "timeout")
        )

    # ---- debug / E2E 文件触发器（仅 debug=true 生效） ----------------------

    async def _debug_watcher(self) -> None:
        """本地文件触发器：仅供部署验收用，生产建议 debug=false。

        * ``<plugin_data>/e2e_send.txt``：把内容以用户账号身份发给前端 bot
          （``debug_front_bot``），用于无第二账号时自测 TG 前端全链路。
        * ``<plugin_data>/debug_onebot.json``：``{"action": ..., "params": {...}}``，
          通过在线 aiocqhttp(OneBot) 实例调用，用于测试 NapCat 发语音/文件能力。
        * ``<plugin_data>/debug_send_audio.json``：``{"user_id": ..., "mode": "record|file"}``
          用最近一次下载的音频向指定 QQ 发送（测试 QQ 发送路径）。
        """
        while not self._closing:
            await asyncio.sleep(1.5)
            if not self._debug():
                continue
            try:
                p = self._data_dir / "e2e_send.txt"
                if p.exists():
                    text = p.read_text(encoding="utf-8", errors="replace").strip()
                    try:
                        p.unlink()
                    except Exception:
                        pass
                    if text:
                        await self._e2e_send_tg(text)
                q = self._data_dir / "debug_onebot.json"
                if q.exists():
                    raw = q.read_text(encoding="utf-8", errors="replace")
                    try:
                        q.unlink()
                    except Exception:
                        pass
                    await self._debug_onebot(json.loads(raw))
                r = self._data_dir / "debug_send_audio.json"
                if r.exists():
                    raw = r.read_text(encoding="utf-8", errors="replace")
                    try:
                        r.unlink()
                    except Exception:
                        pass
                    await self._debug_send_audio(json.loads(raw))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"[music_source-e2e] watcher: {e!r}")

    async def _e2e_send_tg(self, text: str) -> None:
        front = self._debug_front_bot()
        if not front:
            logger.warning("[music_source-e2e] 未配置 debug_front_bot，跳过 e2e_send")
            return
        client = await self._get_client()
        tg = getattr(client, "_client", None)
        if tg is None:
            raise RuntimeError("telethon client unavailable")
        try:
            ent = await tg.get_entity(f"@{front}")
        except Exception:
            ent = await tg.get_entity(front)
        await tg.send_message(ent, text)
        logger.info(f"[music_source-e2e] 已用用户账号向 @{front} 发送: {text[:100]!r}")

    def _find_onebot(self) -> Any:
        try:
            insts = self.context.platform_manager.get_insts()
        except Exception:
            insts = []
        for inst in insts:
            bot = getattr(inst, "bot", None)
            api = getattr(bot, "api", None)
            if bot is not None and api is not None and hasattr(api, "call_action"):
                return bot
        return None

    async def _debug_onebot(self, req: dict) -> None:
        action = str(req.get("action") or "")
        params = req.get("params") or {}
        out: dict[str, Any] = {"action": action}
        bot = self._find_onebot()
        if bot is None:
            out.update({"ok": False, "error": "no aiocqhttp bot instance"})
        else:
            try:
                api = bot.api
                res = await api.call_action(action, **params)
                out.update({"ok": True, "result": res})
            except Exception as e:
                out.update({"ok": False, "error": repr(e)})
        try:
            (self._data_dir / "e2e_onebot_result.json").write_text(
                json.dumps(out, ensure_ascii=False, default=str, indent=1),
                encoding="utf-8",
            )
        except Exception:
            pass
        logger.info(f"[music_source-e2e] onebot {action}: {str(out)[:400]}")

    async def _debug_send_audio(self, req: dict) -> None:
        """用当前 aiocqhttp 实例把最近下载的音频发给指定 QQ（测试 QQ 发送路径）。"""
        user_id = req.get("user_id") or req.get("group_id")
        if not user_id:
            logger.warning("[music_source-e2e] debug_send_audio: missing user_id/group_id")
            return
        dl = self._download_dir()
        files = sorted(
            [p for p in dl.rglob("*") if p.is_file() and not p.name.endswith(".part")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not files:
            logger.warning("[music_source-e2e] debug_send_audio: no downloaded audio found")
            return
        path = files[0]
        is_group = bool(req.get("group_id"))
        mode = str(req.get("mode") or "record").lower()
        bot = self._find_onebot()
        if bot is None:
            logger.warning("[music_source-e2e] debug_send_audio: no onebot instance")
            return
        action = "send_group_msg" if is_group else "send_private_msg"
        target = {"group_id": int(req["group_id"])} if is_group else {"user_id": int(req["user_id"])}
        out: dict[str, Any] = {"file": str(path), "mode": mode, "action": action}
        try:
            if mode == "record":
                msg = [{"type": "record", "data": {"file": path.as_uri()}}]
            elif mode == "file":
                msg = [{"type": "file", "data": {"file": path.as_uri(), "name": path.name}}]
            elif mode == "base64":
                import base64

                msg = [
                    {
                        "type": "record",
                        "data": {"file": "base64://" + base64.b64encode(path.read_bytes()).decode()},
                    }
                ]
            else:
                msg = [{"type": "text", "data": {"text": f"debug mode={mode}"}}]
            res = await bot.api.call_action(action, **target, message=msg)
            out.update({"ok": True, "result": res})
        except Exception as e:
            out.update({"ok": False, "error": repr(e)})
        try:
            (self._data_dir / "e2e_audio_result.json").write_text(
                json.dumps(out, ensure_ascii=False, default=str, indent=1),
                encoding="utf-8",
            )
        except Exception:
            pass
        logger.info(f"[music_source-e2e] debug_send_audio: {str(out)[:400]}")

    # ---- 会话键 / 选歌状态 ------------------------------------------------

    @staticmethod
    def _pending_key(event: AstrMessageEvent) -> str:
        return f"{event.unified_msg_origin}::{event.get_sender_id()}"

    def _expired(self, p: PendingSelection) -> bool:
        return time.time() > p.expires_at

    def _prune_pending(self) -> None:
        now = time.time()
        for k in [k for k, v in self._pending.items() if now > v.expires_at]:
            self._pending.pop(k, None)

    def _get_active(self, key: str) -> Optional[ActiveContext]:
        """取发送后的上下文；过期自动清理。"""
        ctx = self._active.get(key)
        if ctx is None:
            return None
        if time.time() > ctx.expires_at:
            self._active.pop(key, None)
            return None
        return ctx

    def _prune_active(self) -> None:
        now = time.time()
        for k in [k for k, v in self._active.items() if now > v.expires_at]:
            self._active.pop(k, None)

    # ---- 发送辅助 ---------------------------------------------------------

    async def _send_plain(self, event: AstrMessageEvent, text: str) -> None:
        try:
            await event.send(event.plain_result(text))
        except Exception as e:
            logger.warning(f"[music_source] 发送文本失败: {e!r}")

    async def _send_audio(
        self, event: AstrMessageEvent, audio: AudioResult
    ) -> bool:
        platform = event.get_platform_name()
        mode = str(self._cfg("send_mode", "both") or "both").strip().lower()
        if platform == "aiocqhttp":
            return await self._send_audio_qq(event, audio, mode)
        if platform == "telegram":
            return await self._send_audio_tg(event, audio)
        return await self._send_audio_generic(event, audio)

    @staticmethod
    def _audio_path(audio: AudioResult) -> Optional[Path]:
        if not audio.local_path:
            return None
        p = Path(audio.local_path)
        try:
            return p if p.is_file() and p.stat().st_size > 0 else None
        except OSError:
            return None

    def _make_readable(self, path: Optional[str]) -> None:
        """NapCat 以 uid 1000 读共享卷音频：文件 644、目录 755（session 文件仍 600）。"""
        if not path:
            return
        p = Path(path)
        try:
            os.chmod(p, 0o644)
        except OSError:
            pass
        for d in (p.parent, p.parent.parent, self._download_dir(), self._data_dir):
            try:
                os.chmod(d, 0o755)
            except OSError:
                pass

    @staticmethod
    def _is_qq_ack_timeout(e: BaseException) -> bool:
        """NapCat 发媒体后 20s 等 QQ 内核回执超时，但消息可能已送达。

        实测 2026-12-29：``send_private_msg`` 的 record/file 返回 ok=false
        ``Timeout: NTEvent ... NodeIKernelMsgService/sendMsg ...``，但
        ``get_friend_msg_history`` 查到了已送达的语音/文件。这里按已送达处理，
        避免重复发文件或误报失败。
        """
        s = str(e)
        return "NTEvent" in s and "Timeout" in s

    async def _send_audio_tg(self, event: AstrMessageEvent, audio: AudioResult) -> bool:
        caption = build_caption(audio)
        path = self._audio_path(audio)
        if path is None:
            return False
        try:
            chain = [
                Plain(caption + "\n"),
                File(name=audio.file_name or path.name, file=str(path)),
            ]
            await event.send(event.chain_result(chain))
            return True
        except Exception as e:
            logger.warning(f"[music_source] Telegram 发送音频失败: {e!r}")
            return False

    async def _send_audio_qq(
        self, event: AstrMessageEvent, audio: AudioResult, mode: str
    ) -> bool:
        """QQ(aiocqhttp/NapCat) 发送：先按 ``mode`` 发媒体，全部结束后再发说明文字。

        - ``both``：语音 record + 文件 File 都发；**等两者都结束**（含回执超时）后才发说明。
        - ``auto``：语音优先（OneBot ``record`` 直传本地文件，走共享卷
          /AstrBot/data，NapCat 可直接读，避免 Record 组件转 wav/base64 的
          巨大开销）；record 明确失败才退回 File 组件；结束后发说明。
        - ``voice``：仅语音（失败退 File）；结束后发说明。
        - ``file``：仅文件；发送成功后发说明。
        媒体发送失败时由上层发中性回退文案（含歌名/歌手/大小/音质）。
        """
        path = self._audio_path(audio)
        if path is None:
            return False
        caption = build_caption(audio)

        async def send_caption() -> None:
            """等语音/文件都结束后再发说明文字（用户要求：媒体结束前不出文字）。"""
            try:
                await event.send(event.plain_result(caption))
            except Exception as e:
                logger.warning(f"[music_source] QQ 发送说明文字失败: {e!r}")

        bot = getattr(event, "bot", None)
        api = getattr(bot, "api", None)
        is_group = bool(event.get_group_id())
        action = "send_group_msg" if is_group else "send_private_msg"
        try:
            target: dict[str, Any] = (
                {"group_id": int(event.get_group_id())}
                if is_group
                else {"user_id": int(event.get_sender_id())}
            )
        except Exception:
            target = {}

        async def send_record() -> bool:
            """发 OneBot 语音（record）；NapCat 回执超时按已送达。"""
            if api is None or not hasattr(api, "call_action") or not target:
                return False
            try:
                res = await api.call_action(
                    action,
                    **target,
                    message=[{"type": "record", "data": {"file": path.as_uri()}}],
                )
                logger.info(f"[music_source] QQ record 已发送: {str(res)[:200]}")
                return True
            except Exception as e:
                if self._is_qq_ack_timeout(e):
                    logger.warning(
                        f"[music_source] QQ record 已发出但 NapCat 回执超时（按成功处理）: {e!r}"
                    )
                    return True
                logger.warning(f"[music_source] QQ record 发送失败: {e!r}")
                return False

        async def send_file() -> bool:
            """发 File 组件（QQ 文件消息）；NapCat 回执超时按已送达。"""
            try:
                chain = [File(name=audio.file_name or path.name, file=str(path))]
                await event.send(event.chain_result(chain))
                logger.info(f"[music_source] QQ File 已发送: {path.name}")
                return True
            except Exception as e:
                if self._is_qq_ack_timeout(e):
                    logger.warning(
                        f"[music_source] QQ File 已发出但 NapCat 回执超时（按成功处理）: {e!r}"
                    )
                    return True
                logger.warning(f"[music_source] QQ File 发送失败: {e!r}")
                return False

        media_ok = False
        if mode in ("auto", "voice", "both"):
            voice_ok = await send_record()
            if mode == "both":
                # 语音 + 文件都发：等两者都结束（含回执超时/失败）后再出说明文字。
                file_ok = await send_file()
                media_ok = voice_ok or file_ok
                if voice_ok and not file_ok:
                    logger.warning("[music_source] QQ 语音已发但文件未发成功（both 模式）")
                elif not media_ok:
                    logger.warning("[music_source] QQ 语音与文件均发送失败（both 模式）")
            elif voice_ok:
                media_ok = True
            else:
                logger.info("[music_source] QQ record 未成功，退回文件消息")
                media_ok = await send_file()
        else:
            media_ok = await send_file()

        if media_ok:
            await send_caption()
        return media_ok

    async def _send_document(
        self, event: AstrMessageEvent, path: str, name: str, caption: str
    ) -> bool:
        """发送一份文档（如 .lrc 歌词文件）；QQ 回执超时按已送达。"""
        p = Path(path) if path else None
        if p is None or not p.is_file():
            return False
        try:
            chain = [Plain(caption + "\n"), File(name=name, file=str(p))]
            await event.send(event.chain_result(chain))
            return True
        except Exception as e:
            if event.get_platform_name() == "aiocqhttp" and self._is_qq_ack_timeout(e):
                logger.warning(f"[music_source] 歌词文件已发出但 NapCat 回执超时（按成功处理）: {e!r}")
                return True
            logger.warning(f"[music_source] 发送歌词文件失败: {e!r}")
            return False

    async def _send_audio_generic(
        self, event: AstrMessageEvent, audio: AudioResult
    ) -> bool:
        path = self._audio_path(audio)
        if path is None:
            return False
        caption = build_caption(audio)
        try:
            chain = [
                Plain(caption + "\n"),
                File(name=audio.file_name or path.name, file=str(path)),
            ]
            await event.send(event.chain_result(chain))
            return True
        except Exception as e:
            logger.warning(f"[music_source] 通用平台发送音频失败: {e!r}")
            return False

    # ---- 下载文件清理 -----------------------------------------------------

    async def _cleanup_old_files(self) -> None:
        if bool(self._cfg("keep_files", False)):
            return
        dl = self._download_dir()
        if not dl.is_dir():
            return
        cutoff = time.time() - self._file_ttl()
        try:
            for p in list(dl.rglob("*")):
                if not p.is_file():
                    continue
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink()
                except OSError:
                    pass
            for d in sorted([x for x in dl.rglob("*") if x.is_dir()], reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass
        except Exception as e:
            logger.debug(f"[music_source] cleanup: {e!r}")

    async def _delayed_unlink(self, path: Optional[str]) -> None:
        if not path or bool(self._cfg("keep_files", False)):
            return
        await asyncio.sleep(self._cleanup_delay())
        try:
            p = Path(path)
            if p.is_file():
                p.unlink()
            parent = p.parent
            try:
                parent.rmdir()
            except OSError:
                pass
        except Exception:
            pass

    def _schedule_cleanup(self, path: Optional[str]) -> None:
        if not path or bool(self._cfg("keep_files", False)):
            return
        try:
            t = asyncio.create_task(self._delayed_unlink(path))
            self._bg_tasks.append(t)
            # 防止任务列表无限增长
            self._bg_tasks = [x for x in self._bg_tasks if not x.done()]
        except Exception:
            pass

    async def _rotate_sent_file(self, current_path: Optional[str]) -> None:
        """Keep the newest successfully sent file and remove its predecessor."""
        if not current_path or bool(self._cfg("keep_files", False)):
            return
        async with self._file_rotation_lock:
            previous = self._last_sent_path
            self._last_sent_path = current_path
            if not previous or Path(previous) == Path(current_path):
                return
            try:
                old = Path(previous)
                if old.is_file():
                    old.unlink()
                    logger.info(f"[music_source] removed previous sent file: {old.name}")
                try:
                    old.parent.rmdir()
                except OSError:
                    pass
            except OSError as e:
                logger.warning(f"[music_source] could not remove previous sent file {previous!r}: {e!r}")

    # ---- 错误文案 ---------------------------------------------------------

    @staticmethod
    def _err_text(e: BaseException, stage: str) -> str:
        if isinstance(e, MusicSourceConfigError):
            return "⚠ 插件尚未配置好（缺 Telegram session / API 凭据），请联系管理员。"
        if isinstance(e, MusicSourceAuthError):
            return "⚠ Telegram session 登录已失效，请联系管理员更新 session 文件。"
        if isinstance(e, MusicSourceRateLimit):
            ra = getattr(e, "retry_after", None)
            if ra:
                return f"⏳ 操作频繁，请 {int(ra) + 1} 秒后再试。"
            return "⏳ 操作频繁，请稍后再试。"
        if isinstance(e, MusicSourceTimeout):
            return f"⌛ {stage}超时，请稍后再试。"
        if isinstance(e, MusicSourceNotFound):
            return "❌ 没有找到相关歌曲。"
        if isinstance(e, MusicSourceQualityUnavailable):
            avail = getattr(e, "available", None) or []
            return f"⚠ 该曲目没有所选音质（可选：{', '.join(avail) or '未知'}）。"
        if isinstance(e, MusicSourcePageBoundary):
            return f"📄 {e}"
        if isinstance(e, MusicSourceProtocolError):
            return "⚠ 服务返回了异常内容，请稍后再试。"
        if isinstance(e, MusicSourceDownloadError):
            return "⚠ 音频下载失败，请稍后再试。"
        if isinstance(e, MusicSourceConnectionError):
            return "⚠ 连接 Telegram 失败，请稍后再试。"
        if isinstance(e, MusicSourceError):
            return f"❌ {stage}失败，请稍后再试。"
        return f"❌ {stage}出错，请稍后再试。"

    # ---- 核心动作 ---------------------------------------------------------

    async def _search_and_list(
        self, event: AstrMessageEvent, query: str, direct_index: Optional[int], quality: str
    ) -> None:
        # 新搜索开始时清掉上一首的听后上下文，避免「换音质/看歌词」误作用到旧歌。
        self._active.pop(self._pending_key(event), None)
        await self._cleanup_old_files()
        try:
            client = await self._get_client()
            tracks = await client.search(query)
        except MusicSourceError as e:
            logger.warning(f"[music_source] search {query!r} failed: {type(e).__name__}: {e}")
            try:
                c = self._client
                if c is not None:
                    logger.warning(
                        f"[music_source] client state: inbox_max={getattr(c, '_inbox_max_id', None)} "
                        f"last_out={getattr(c, '_last_out_id', None)} "
                        f"inbox_ids={list(getattr(c, '_inbox', {}))[-8:]} "
                        f"bot_id={getattr(c, '_bot_id', None)}"
                    )
            except Exception:
                pass
            await self._send_plain(event, self._err_text(e, "搜索"))
            return
        except Exception as e:
            logger.error(f"[music_source] search {query!r} unexpected: {e!r}\n{traceback.format_exc()}")
            await self._send_plain(event, "❌ 搜索出错，请稍后再试。")
            return

        if not tracks:
            await self._send_plain(event, f"❌ 没有找到「{query}」相关的歌，换个关键词试试。")
            return

        tracks = tracks[: self._max_results()]
        if direct_index is not None:
            if not 1 <= direct_index <= len(tracks):
                await self._send_plain(
                    event,
                    f"序号超出范围：共 {len(tracks)} 首（1-{len(tracks)}）。",
                )
                return
            if not self._allowed(event):
                return
            await self._fetch_and_send(event, tracks[direct_index - 1], quality, query=query)
            return

        key = self._pending_key(event)
        now = time.time()
        timeout = self._select_timeout()
        page = int(getattr(tracks[0], "page", 1) or 1) if tracks else 1
        has_prev = client.page_available(-1)
        has_next = client.page_available(1)
        self._pending[key] = PendingSelection(
            key=key,
            query=query,
            tracks=tracks,
            quality=quality,
            created_at=now,
            expires_at=now + timeout,
            sender_id=str(event.get_sender_id()),
            page=page,
        )
        self._prune_pending()
        await self._send_plain(
            event,
            build_list_text(
                query,
                tracks,
                timeout,
                quality,
                page=page,
                has_prev=has_prev,
                has_next=has_next,
            ),
        )

    async def _fetch_and_send(
        self,
        event: AstrMessageEvent,
        track: Track,
        quality: str,
        query: str = "",
        *,
        anchor_message_id: Optional[int] = None,
        base_message_id: Optional[int] = None,
    ) -> Optional[AudioResult]:
        """取歌并发送；成功后记录发送后上下文并给出换音质/看歌词提示。"""
        quality = normalize_quality(quality or "mp3")
        label = QUALITY_LABELS.get(quality, quality)
        title = (track.title or "未知歌曲").strip()
        artist = (track.artist or "未知歌手").strip()
        await self._send_plain(event, f"🎵 正在获取：{title} — {artist}（{label}）…")
        platform = event.get_platform_name()
        if platform == "aiocqhttp":
            # 用户要求：QQ 每次都先发这条；且必须等语音+文件都结束才发说明文字。
            await self._send_plain(event, QQ_SLOW_HINT)
        fallback_notified = False
        try:
            client = await self._get_client()
            try:
                if anchor_message_id is not None:
                    audio = await client.fetch_existing(
                        track.hash,
                        quality=quality,
                        source_message_id=anchor_message_id,
                        base_message_id=base_message_id,
                        dest_dir=self._download_dir(),
                        track=track,
                    )
                else:
                    audio = await client.fetch(
                        track.hash, quality=quality, dest_dir=self._download_dir(), track=track
                    )
            except MusicSourceQualityUnavailable as e:
                if quality != "mp3":
                    avail = getattr(e, "available", None) or []
                    await self._send_plain(
                        event,
                        f"⚠ 该曲目没有 {label}（可选：{_available_quality_text(avail)}），改用 MP3 重试…",
                    )
                    fallback_notified = True
                    if anchor_message_id is not None:
                        audio = await client.fetch_existing(
                            track.hash,
                            quality="mp3",
                            source_message_id=anchor_message_id,
                            base_message_id=base_message_id,
                            dest_dir=self._download_dir(),
                            track=track,
                        )
                    else:
                        audio = await client.fetch(
                            track.hash, quality="mp3", dest_dir=self._download_dir(), track=track
                        )
                else:
                    raise
        except MusicSourceError as e:
            logger.warning(f"[music_source] fetch {track.hash[:8]} q={quality} failed: {type(e).__name__}: {e}")
            try:
                c = self._client
                if c is not None:
                    logger.warning(
                        f"[music_source] client state: inbox_max={getattr(c, '_inbox_max_id', None)} "
                        f"last_out={getattr(c, '_last_out_id', None)} "
                        f"inbox_ids={list(getattr(c, '_inbox', {}))[-8:]} "
                        f"bot_id={getattr(c, '_bot_id', None)}"
                    )
            except Exception:
                pass
            await self._send_plain(event, self._err_text(e, "取歌"))
            return None
        except Exception as e:
            logger.error(f"[music_source] fetch unexpected: {e!r}\n{traceback.format_exc()}")
            await self._send_plain(event, "❌ 取歌出错，请稍后再试。")
            return None

        self._make_readable(audio.local_path)
        try:
            req_info = (audio.raw or {}).get("request") or {}
        except Exception:
            req_info = {}
        if not fallback_notified:
            fb = req_info.get("fallback_from")
            if fb and audio.quality != quality:
                actual = QUALITY_LABELS.get(audio.quality, audio.quality)
                note = (
                    f"ℹ️ 该曲目「{label}」实际返回的是 {actual}，"
                    f"已按 {actual}发送。"
                )
                logger.info(f"[music_source] quality fallback: {note}")
                await self._send_plain(event, note)
            elif quality != "mp3" and req_info.get("hash_matched") is False:
                album = (audio.album or "").strip()
                ver = f"「{album}」版" if album else "其它专辑版本"
                note = f"ℹ️ 该曲目有多个专辑版本，已选用{ver}（{fmt_size(audio.size)}）的 {label}。"
                logger.info(f"[music_source] multi-version pick: {note}")
                await self._send_plain(event, note)
        ok = False
        try:
            ok = await self._send_audio(event, audio)
        except Exception as e:
            logger.error(f"[music_source] send audio unexpected: {e!r}\n{traceback.format_exc()}")
            ok = False

        if ok:
            logger.info(
                f"[music_source] audio sent: {audio.title} - {audio.artist} | q={audio.quality} "
                f"| size={audio.size} | mime={audio.mime} | sha256={str(audio.sha256)[:12]} "
                f"| platform={platform} | session={event.unified_msg_origin}"
            )
            await self._rotate_sent_file(audio.local_path)
            key = self._pending_key(event)
            now = time.time()
            prev = self._active.get(key)
            base_mid = audio.base_message_id or base_message_id
            if base_mid is None and prev is not None and prev.track.hash == track.hash:
                base_mid = prev.base_message_id
            if base_mid is None and audio.quality == "mp3":
                base_mid = audio.message_id
            avail = list(audio.available_qualities or [])
            if not avail and prev is not None and prev.track.hash == track.hash:
                avail = list(prev.available)
            self._active[key] = ActiveContext(
                key=key,
                track=track,
                query=query or (prev.query if prev is not None and prev.track.hash == track.hash else ""),
                quality=audio.quality,
                audio=audio,
                source_message_id=int(audio.message_id or 0),
                base_message_id=base_mid,
                available=avail,
                expires_at=now + ACTIVE_TTL,
            )
            self._prune_active()
            hint = build_action_hint(avail)
            if hint:
                await self._send_plain(event, hint)
            return audio
        await self._send_plain(event, build_fallback_text(track, audio))
        return None

    async def _switch_quality(
        self, event: AstrMessageEvent, ctx: ActiveContext, quality: str
    ) -> None:
        """发送音频后回复音质词：用当前源音频消息上的按钮直接切换（不重发 /start）。"""
        quality = normalize_quality(quality or "mp3")
        label = QUALITY_LABELS.get(quality, quality)
        if quality != "mp3" and ctx.available and quality not in ctx.available:
            await self._send_plain(
                event,
                f"⚠ 该曲目没有 {label}（可选：{_available_quality_text(ctx.available)}，或回复「mp3」）。",
            )
            return
        anchor = ctx.source_message_id or None
        base = ctx.base_message_id
        if quality == "mp3" and not base:
            anchor = None
        await self._fetch_and_send(
            event,
            ctx.track,
            quality,
            query=ctx.query,
            anchor_message_id=anchor,
            base_message_id=base,
        )

    async def _send_lyrics(self, event: AstrMessageEvent, ctx: ActiveContext) -> None:
        """回复 📖/歌词：点击源音频消息的歌词按钮并发送节选歌词（末尾带截断标记）。"""
        mid = ctx.source_message_id or int(ctx.audio.message_id or 0)
        if not mid:
            await self._send_plain(event, "⚠ 未找到源音频消息，请重新 /music 搜索。")
            return
        try:
            client = await self._get_client()
            data = await client.get_lyrics(ctx.track.hash, source_message_id=mid)
        except MusicSourceError as e:
            logger.warning(f"[music_source] lyric {ctx.track.hash[:8]} failed: {type(e).__name__}: {e}")
            await self._send_plain(event, self._err_text(e, "获取歌词"))
            return
        except Exception as e:
            logger.error(f"[music_source] lyric unexpected: {e!r}\n{traceback.format_exc()}")
            await self._send_plain(event, "❌ 获取歌词出错，请稍后再试。")
            return
        body = str(data.get("body") or "")
        await self._send_plain(event, build_lyric_text(ctx.track.title, ctx.track.artist, body))
        logger.info(
            f"[music_source] lyric sent: {ctx.track.title} - {ctx.track.artist} | body_len={len(body)} "
            f"| message_id={data.get('message_id')} | session={event.unified_msg_origin}"
        )

    async def _send_lyric_file(self, event: AstrMessageEvent, ctx: ActiveContext) -> None:
        """回复 📄/lrc：点击源音频消息的 📄 按钮，下载完整 .lrc 文件并发送。"""
        mid = ctx.source_message_id or int(ctx.audio.message_id or 0)
        if not mid:
            await self._send_plain(event, "⚠ 未找到源音频消息，请重新 /music 搜索。")
            return
        try:
            client = await self._get_client()
            data = await client.get_lyric_file(
                ctx.track.hash, source_message_id=mid, dest_dir=self._download_dir()
            )
        except MusicSourceError as e:
            logger.warning(
                f"[music_source] lyric file {ctx.track.hash[:8]} failed: {type(e).__name__}: {e}"
            )
            await self._send_plain(event, self._err_text(e, "获取完整歌词"))
            return
        except Exception as e:
            logger.error(f"[music_source] lyric file unexpected: {e!r}\n{traceback.format_exc()}")
            await self._send_plain(event, "❌ 获取完整歌词出错，请稍后再试。")
            return
        path = str(data.get("local_path") or "")
        name = str(data.get("file_name") or (Path(path).name if path else "") or "lyrics.lrc")
        self._make_readable(path)
        ok = await self._send_document(event, path, name, build_lrc_caption(name))
        if ok:
            logger.info(
                f"[music_source] lrc sent: {name} | size={data.get('size')} | platform={event.get_platform_name()} "
                f"| session={event.unified_msg_origin}"
            )
        else:
            await self._send_plain(event, "⚠ 歌词文件发送失败，请稍后再试。")

    def _allowed(self, event: AstrMessageEvent) -> bool:
        allowed = self._cfg("allowed_sessions", []) or []
        if not allowed:
            return True
        try:
            return event.unified_msg_origin in allowed
        except Exception:
            return False

    # ---- 命令入口 ---------------------------------------------------------

    @filter.command("music", alias={"点歌"})
    async def cmd_music(self, event: AstrMessageEvent):
        """音乐点歌：/music <歌名>（回复序号取歌）"""
        if not self._allowed(event):
            await self._send_plain(event, "⚠ 当前会话未开通点歌权限。")
            return
        raw = (event.message_str or "").strip()
        query, direct_index, quality = parse_music_args(raw, self._default_quality())
        if not query:
            await self._send_plain(event, build_help_text(self._default_quality(), self._select_timeout(), self._max_results()))
            return
        if query in _HELP_WORDS:
            await self._send_plain(event, build_help_text(self._default_quality(), self._select_timeout(), self._max_results()))
            return
        if query in _ACCOUNT_WORDS:
            await self._cmd_account(event)
            return
        if query.lower() in _CANCEL_WORDS:
            self._pending.pop(self._pending_key(event), None)
            self._active.pop(self._pending_key(event), None)
            await self._send_plain(event, "已取消点歌。")
            return

        key = self._pending_key(event)
        pending = self._pending.get(key)
        if pending is not None and not self._expired(pending):
            sel = parse_select_reply(query)
            if sel is not None:
                idx, qsel = sel
                q = qsel or explicit_quality(raw) or pending.quality
                await self._select_pending(event, pending, idx, q)
                return
            page_dir = parse_page_word(query)
            if page_dir is not None:
                await self._page_pending(event, pending, page_dir)
                return
        if query.isdigit() and pending is not None:
            self._pending.pop(key, None)

        # 发送音频后的操作（无待选列表时）：/music hq、/music 1 --flac、/music 歌词、/music 📄 …
        active = self._get_active(key)
        if active is not None and query not in _CANCEL_WORDS:
            if is_lrc_reply(query):
                await self._send_lyric_file(event, active)
                return
            if is_lyric_reply(query):
                await self._send_lyrics(event, active)
                return
            if query.isdigit() and pending is None:
                qq = explicit_quality(raw) or quality_from_token(query)
                if qq is not None:
                    await self._switch_quality(event, active, qq)
                    return
            sel = parse_select_reply(query)
            if sel is not None:
                qq = sel[1] or explicit_quality(raw)
                if qq is not None:
                    await self._switch_quality(event, active, qq)
                    return
            qq = parse_quality_reply(query)
            if qq is not None:
                await self._switch_quality(event, active, qq)
                return

        await self._search_and_list(event, query, direct_index, quality)

    @filter.command("music帮助", alias={"musichelp", "点歌帮助"})
    async def cmd_help(self, event: AstrMessageEvent):
        """音乐点歌帮助"""
        await self._send_plain(event, build_help_text(self._default_quality(), self._select_timeout(), self._max_results()))

    async def _cmd_account(self, event: AstrMessageEvent) -> None:
        await self._send_plain(event, "🔎 正在查询账户信息…")
        try:
            client = await self._get_client()
            acc = await client.account()
        except MusicSourceError as e:
            logger.warning(f"[music_source] account failed: {type(e).__name__}: {e}")
            await self._send_plain(event, self._err_text(e, "查询账户"))
            return
        except Exception as e:
            logger.error(f"[music_source] account unexpected: {e!r}")
            await self._send_plain(event, "❌ 查询账户出错，请稍后再试。")
            return
        lines = ["👤 账户信息"]
        if acc.get("points") is not None:
            lines.append(f"积分：{acc.get('points')}")
        if acc.get("vip"):
            lines.append(f"VIP：{acc.get('vip')}")
            if acc.get("vip_expires"):
                lines.append(f"到期：{acc.get('vip_expires')}")
        await self._send_plain(event, "\n".join(lines))

    async def _select_pending(
        self,
        event: AstrMessageEvent,
        pending: PendingSelection,
        idx: int,
        quality: Optional[str] = None,
    ) -> None:
        key = pending.key
        if not 1 <= idx <= len(pending.tracks):
            await self._send_plain(
                event,
                f"序号超出范围：请回复 1-{len(pending.tracks)}，或回复「取消」（也可回复「下一页」翻页）。",
            )
            return
        self._pending.pop(key, None)
        q = normalize_quality(quality or pending.quality or "mp3")
        await self._fetch_and_send(event, pending.tracks[idx - 1], q, query=pending.query)

    async def _page_pending(
        self, event: AstrMessageEvent, pending: PendingSelection, direction: int
    ) -> None:
        """翻搜索结果页：调 client.page()（点击 bot 的 Next/Prev，原地编辑原消息）。"""
        key = pending.key
        if self._expired(pending):
            self._pending.pop(key, None)
            await self._send_plain(event, "⌛ 选歌已超时，请重新 /music 搜索。")
            return
        try:
            client = await self._get_client()
            tracks = await client.page(direction)
        except MusicSourcePageBoundary as e:
            await self._send_plain(event, f"📄 {e}（当前第 {pending.page} 页）")
            return
        except MusicSourceError as e:
            logger.warning(
                f"[music_source] page {pending.query!r} d={direction} failed: {type(e).__name__}: {e}"
            )
            await self._send_plain(event, self._err_text(e, "翻页"))
            return
        except Exception as e:
            logger.error(f"[music_source] page unexpected: {e!r}\n{traceback.format_exc()}")
            await self._send_plain(event, "❌ 翻页出错，请稍后再试。")
            return
        tracks = (tracks or [])[: self._max_results()]
        if not tracks:
            await self._send_plain(event, f"📄 第 {pending.page + direction} 页没有结果了。")
            return
        has_prev = client.page_available(-1)
        has_next = client.page_available(1)
        now = time.time()
        timeout = self._select_timeout()
        pending.tracks = tracks
        pending.page = int(getattr(tracks[0], "page", 0) or (pending.page + direction))
        pending.expires_at = now + timeout
        self._pending[key] = pending
        self._prune_pending()
        await self._send_plain(
            event,
            build_list_text(
                pending.query,
                tracks,
                timeout,
                pending.quality,
                page=pending.page,
                has_prev=has_prev,
                has_next=has_next,
            ),
        )

    # ---- 裸回复选歌 / 翻页（不经 /music 前缀） ----------------------------

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_any_message(self, event: AstrMessageEvent):
        """拦截选歌期回复（序号/音质/翻页/取消）与发送后的操作（换音质/看歌词/完整歌词）。"""
        key = self._pending_key(event)
        raw = (event.message_str or "").strip()
        if not raw:
            return
        pending = self._pending.get(key)
        if pending is not None:
            # 其它指令（/music ... 等）交给命令处理器；这里不抢
            if raw.startswith("/") or raw.startswith("#"):
                return
            if raw.lower() in _CANCEL_WORDS:
                self._pending.pop(key, None)
                self._active.pop(key, None)
                await self._send_plain(event, "已取消点歌。")
                return
            page_dir = parse_page_word(raw)
            if page_dir is not None:
                if self._expired(pending):
                    self._pending.pop(key, None)
                    await self._send_plain(event, "⌛ 选歌已超时，请重新 /music 搜索。")
                    return
                await self._page_pending(event, pending, page_dir)
                return
            sel = parse_select_reply(raw)
            if sel is None:
                if self._expired(pending):
                    self._pending.pop(key, None)
                return
            if self._expired(pending):
                self._pending.pop(key, None)
                await self._send_plain(event, "⌛ 选歌已超时，请重新 /music 搜索。")
                return
            idx, qsel = sel
            await self._select_pending(event, pending, idx, qsel)
            return

        # 无待选列表：处理发送音频后的操作（换音质 / 📖 歌词 / 📄 完整歌词）
        ctx = self._get_active(key)
        if ctx is None:
            return
        if raw.startswith("/") or raw.startswith("#"):
            return
        if raw.lower() in _CANCEL_WORDS:
            self._active.pop(key, None)
            await self._send_plain(event, "已取消点歌。")
            return
        if is_lrc_reply(raw):
            await self._send_lyric_file(event, ctx)
            return
        if is_lyric_reply(raw):
            await self._send_lyrics(event, ctx)
            return
        q = parse_quality_reply(raw)
        if q is not None:
            await self._switch_quality(event, ctx, q)


# prod 2026-12-28
# prod 2026-12-28
