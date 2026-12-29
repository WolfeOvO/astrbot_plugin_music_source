"""离线单测：只测纯函数与发送分支（不连 Telegram、不依赖 AstrBot 运行时）。

任意环境可直接运行（缺少 ``astrbot`` / ``telethon`` 时自动注入最小桩）：
    python3 tests/test_logic.py
    python3 -m unittest tests.test_logic -v
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path

_PLUGIN_DIR = Path(__file__).resolve().parent.parent
_PKG = "music_source_plugin_under_test"


# ---------------------------------------------------------------------------
# 最小桩：让单测在没有安装 AstrBot / Telethon 的机器上也能跑
# ---------------------------------------------------------------------------


def _install_astrbot_stubs() -> None:
    import logging

    def _mod(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        m.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = m
        return m

    astrbot = _mod("astrbot")
    api = _mod("astrbot.api")
    api.logger = logging.getLogger("astrbot-stub")  # type: ignore[attr-defined]
    astrbot.api = api  # type: ignore[attr-defined]

    event = _mod("astrbot.api.event")

    class AstrMessageEvent:  # noqa: D401 - 仅用于类型标注
        pass

    class _Filter:
        class EventMessageType:
            ALL = "all"

        @staticmethod
        def command(*args, **kwargs):
            return lambda fn: fn

        @staticmethod
        def event_message_type(*args, **kwargs):
            return lambda fn: fn

    event.AstrMessageEvent = AstrMessageEvent  # type: ignore[attr-defined]
    event.filter = _Filter()  # type: ignore[attr-defined]

    mc = _mod("astrbot.api.message_components")

    class Plain:
        def __init__(self, text: str = ""):
            self.text = text

    class File:
        def __init__(self, name: str = "", file: str = ""):
            self.name = name
            self.file = file

    mc.Plain = Plain  # type: ignore[attr-defined]
    mc.File = File  # type: ignore[attr-defined]

    star = _mod("astrbot.api.star")

    class Context:
        pass

    class Star:
        def __init__(self, context=None):
            self.context = context

    def register(*args, **kwargs):
        return lambda cls: cls

    star.Context = Context  # type: ignore[attr-defined]
    star.Star = Star  # type: ignore[attr-defined]
    star.register = register  # type: ignore[attr-defined]

    core = _mod("astrbot.core")
    utils = _mod("astrbot.core.utils")
    astrbot_path = _mod("astrbot.core.utils.astrbot_path")
    astrbot_path.get_astrbot_plugin_data_path = (  # type: ignore[attr-defined]
        lambda: str(Path(tempfile.gettempdir()) / "astrbot-plugin-data")
    )
    core.utils = utils  # type: ignore[attr-defined]
    utils.astrbot_path = astrbot_path  # type: ignore[attr-defined]


def _install_telethon_stubs() -> None:
    def _mod(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        sys.modules[name] = m
        return m

    telethon = _mod("telethon")

    class TelegramClient:
        def __init__(self, *args, **kwargs):
            pass

    events = _mod("telethon.events")

    class NewMessage:
        def __init__(self, *args, **kwargs):
            pass

    events.NewMessage = NewMessage  # type: ignore[attr-defined]
    errors = _mod("telethon.errors")

    class _Err(Exception):
        def __init__(self, *args, **kwargs):
            super().__init__(*args)

    class FloodWaitError(_Err):
        pass

    class PeerFloodError(_Err):
        pass

    class TimedOutError(_Err):
        pass

    errors.FloodWaitError = FloodWaitError  # type: ignore[attr-defined]
    errors.PeerFloodError = PeerFloodError  # type: ignore[attr-defined]
    errors.TimedOutError = TimedOutError  # type: ignore[attr-defined]

    tl = _mod("telethon.tl")
    functions = _mod("telethon.tl.functions")
    messages = _mod("telethon.tl.functions.messages")

    class GetBotCallbackAnswerRequest:
        def __init__(self, *args, **kwargs):
            pass

    messages.GetBotCallbackAnswerRequest = GetBotCallbackAnswerRequest  # type: ignore[attr-defined]
    tl.functions = functions  # type: ignore[attr-defined]
    functions.messages = messages  # type: ignore[attr-defined]
    telethon.TelegramClient = TelegramClient  # type: ignore[attr-defined]
    telethon.events = events  # type: ignore[attr-defined]
    telethon.errors = errors  # type: ignore[attr-defined]
    telethon.tl = tl  # type: ignore[attr-defined]


try:
    import astrbot.api  # type: ignore  # noqa: F401
except Exception:  # pragma: no cover - 仅无 AstrBot 环境
    _install_astrbot_stubs()

try:
    import telethon  # type: ignore  # noqa: F401
except Exception:  # pragma: no cover - 仅无 Telethon 环境
    _install_telethon_stubs()

# 以本地目录为包加载，避免依赖 AstrBot 的 data.plugins 布局。
if _PKG not in sys.modules:
    _pkg = types.ModuleType(_PKG)
    _pkg.__path__ = [str(_PLUGIN_DIR)]  # type: ignore[attr-defined]
    sys.modules[_PKG] = _pkg

_main = importlib.import_module(f"{_PKG}.main")
_vc = importlib.import_module(f"{_PKG}.music_source_client")

MusicSourcePlugin = _main.MusicSourcePlugin
SOURCE_BOT_USERNAME = _main.SOURCE_BOT_USERNAME
build_caption = _main.build_caption
build_fallback_text = _main.build_fallback_text
build_help_text = _main.build_help_text
build_list_text = _main.build_list_text
explicit_quality = _main.explicit_quality
fmt_duration = _main.fmt_duration
fmt_size = _main.fmt_size
parse_page_word = _main.parse_page_word
parse_select_reply = _main.parse_select_reply
parse_music_args = _main.parse_music_args
quality_from_token = _main.quality_from_token

AudioResult = _vc.AudioResult
Track = _vc.Track
_page_button_data = _vc._page_button_data
_pick_quality_audio = _vc._pick_quality_audio
MusicSourceAuthError = _vc.MusicSourceAuthError
MusicSourceConfigError = _vc.MusicSourceConfigError
MusicSourceConnectionError = _vc.MusicSourceConnectionError
MusicSourceDownloadError = _vc.MusicSourceDownloadError
MusicSourceError = _vc.MusicSourceError
MusicSourceNotFound = _vc.MusicSourceNotFound
MusicSourcePageBoundary = _vc.MusicSourcePageBoundary
MusicSourceProtocolError = _vc.MusicSourceProtocolError
MusicSourceQualityUnavailable = _vc.MusicSourceQualityUnavailable
MusicSourceRateLimit = _vc.MusicSourceRateLimit
MusicSourceTimeout = _vc.MusicSourceTimeout
MusicSourceClient = _vc.MusicSourceClient

#: 用户可见文案里不允许出现的三方字样 / 来源标记。
FORBIDDEN_USER_TEXT = (
    "@",
    "Vmomo",
    "vmomo",
    "MusicFinder",
    "代你",
    "点自",
    "来源",
    "音乐源",
    "t.me/",
)


def _assert_clean_user_text(case: unittest.TestCase, text: str) -> None:
    for word in FORBIDDEN_USER_TEXT:
        case.assertNotIn(word, text, f"用户可见文案泄漏三方字样/来源: {word!r} in {text!r}")


def _track(i=1, title="Ditto", artist="NewJeans", h="a" * 32):
    return Track(
        index=i,
        title=title,
        artist=artist,
        hash=h,
        raw_link=f"https://t.me/example_music_bot?start=id-{h}",
        query="ditto",
    )


def _audio_result(**overrides):
    data = dict(
        title="Ditto",
        artist="NewJeans",
        duration=185,
        quality="mp3",
        mime="audio/mpeg",
        size=3068588,
        local_path="/tmp/x.mp3",
        file_name="x.mp3",
    )
    data.update(overrides)
    return AudioResult(**data)


class ParseArgsTests(unittest.TestCase):
    def test_plain_query(self):
        q, idx, qual = parse_music_args("music 周杰伦 晴天")
        self.assertEqual(q, "周杰伦 晴天")
        self.assertIsNone(idx)
        self.assertEqual(qual, "mp3")

    def test_query_with_leading_slash(self):
        q, idx, qual = parse_music_args("/music ditto")
        self.assertEqual(q, "ditto")
        self.assertIsNone(idx)
        self.assertEqual(qual, "mp3")

    def test_chinese_alias(self):
        q, idx, qual = parse_music_args("/点歌 晴天")
        self.assertEqual(q, "晴天")

    def test_query_with_hash_prefix(self):
        q, idx, qual = parse_music_args("#music 稻香")
        self.assertEqual(q, "稻香")

    def test_bot_suffix(self):
        q, idx, qual = parse_music_args("music@SomeMusicBot 晴天")
        self.assertEqual(q, "晴天")
        self.assertIsNone(idx)
        q2, idx2, qual2 = parse_music_args("/点歌@SomeMusicBot 晴天")
        self.assertEqual(q2, "晴天")
        self.assertIsNone(idx2)
        self.assertEqual(qual2, "mp3")

    def test_direct_index(self):
        q, idx, qual = parse_music_args("music 晴天 #2")
        self.assertEqual(q, "晴天")
        self.assertEqual(idx, 2)

    def test_direct_index_with_quality(self):
        q, idx, qual = parse_music_args("music 晴天 --flac #3")
        self.assertEqual(q, "晴天")
        self.assertEqual(idx, 3)
        self.assertEqual(qual, "flac")

    def test_quality_flag_only(self):
        q, idx, qual = parse_music_args("music --hq 晴天")
        self.assertEqual(q, "晴天")
        self.assertEqual(qual, "hq")
        self.assertIsNone(idx)

    def test_help_and_empty(self):
        q, idx, qual = parse_music_args("music 帮助")
        self.assertEqual(q, "帮助")
        q2, _, _ = parse_music_args("music")
        self.assertEqual(q2, "")
        q3, _, _ = parse_music_args("/music@SomeMusicBot")
        self.assertEqual(q3, "")

    def test_default_quality_respected(self):
        q, idx, qual = parse_music_args("music 晴天", default_quality="hq")
        self.assertEqual(qual, "hq")

    def test_case_insensitive_command(self):
        q, idx, qual = parse_music_args("MUSIC Ditto")
        self.assertEqual(q, "Ditto")

    def test_song_name_with_number(self):
        q, idx, qual = parse_music_args("music 1984")
        self.assertEqual(q, "1984")
        self.assertIsNone(idx)

    def test_song_name_with_hash_word(self):
        q, idx, qual = parse_music_args("music 七里香 #live")
        # 非纯数字的 # 不当作序号
        self.assertEqual(q, "七里香 #live")
        self.assertIsNone(idx)


class FormatTests(unittest.TestCase):
    def test_fmt_duration(self):
        self.assertEqual(fmt_duration(185), "3:05")
        self.assertEqual(fmt_duration(59), "0:59")
        self.assertEqual(fmt_duration(0), "未知时长")
        self.assertEqual(fmt_duration(None), "未知时长")

    def test_fmt_size(self):
        self.assertEqual(fmt_size(3 * 1024 * 1024), "3.00 MB")
        self.assertEqual(fmt_size(2 * 1024 * 1024 + 512 * 1024), "2.50 MB")
        self.assertEqual(fmt_size(900), "900 B")
        self.assertEqual(fmt_size(None), "未知大小")

    def test_list_text(self):
        tracks = [_track(1, "Ditto", "NewJeans"), _track(2, "Ditto", "裴梨")]
        txt = build_list_text("ditto", tracks, 90)
        self.assertIn("「ditto」搜索结果", txt)
        self.assertIn("📄 第 1 页", txt)
        self.assertIn("1️⃣ Ditto — NewJeans", txt)
        self.assertIn("2️⃣ Ditto — 裴梨", txt)
        self.assertIn("1-2", txt)
        self.assertIn("/music ditto #序号", txt)
        _assert_clean_user_text(self, txt)

    def test_caption(self):
        a = _audio_result()
        cap = build_caption(a)
        self.assertIn("Ditto — NewJeans", cap)
        self.assertIn("3:05", cap)
        self.assertIn("2.93 MB", cap)
        self.assertIn("MP3 标准", cap)
        self.assertEqual(cap.count("\n"), 1, "说明文案应只有标题/元信息两行")
        self.assertNotIn("🎧", cap)
        _assert_clean_user_text(self, cap)
        short = build_caption(a, short=True)
        self.assertNotIn("\n", short)
        _assert_clean_user_text(self, short)

    def test_fallback_text(self):
        t = _track(1, "Ditto", "NewJeans")
        txt = build_fallback_text(t)
        self.assertIn("Ditto — NewJeans", txt)
        self.assertIn("音频发送失败", txt)
        self.assertNotIn("t.me/", txt)
        self.assertNotIn("Telegram 自取", txt)
        _assert_clean_user_text(self, txt)
        with_audio = build_fallback_text(t, _audio_result())
        self.assertIn("已取到", with_audio)
        self.assertIn("MP3 标准", with_audio)
        _assert_clean_user_text(self, with_audio)

    def test_help_text(self):
        txt = build_help_text("mp3")
        self.assertIn("音乐点歌", txt)
        self.assertIn("/music", txt)
        self.assertIn("--flac", txt)
        self.assertIn("MP3", txt)
        self.assertIn("下一页", txt)
        self.assertIn("1 flac", txt)
        self.assertIn("➡️", txt)
        self.assertIn("90s 内有效", txt)
        self.assertNotIn("/vmomo", txt)
        self.assertNotIn("旧命令", txt)
        _assert_clean_user_text(self, txt)

    def test_help_text_uses_configured_timeout(self):
        txt = build_help_text("hq", 45)
        self.assertIn("45s 内有效", txt)
        self.assertIn("HQ 320k", txt)
        _assert_clean_user_text(self, txt)

    def test_help_text_uses_configured_max_results(self):
        txt = build_help_text("mp3", 90, 5)
        self.assertIn("最多 5 首/页", txt)
        self.assertIn("回复序号 1-5 ", txt)
        self.assertNotIn("1-10", txt)
        _assert_clean_user_text(self, txt)

    def test_source_bot_defaults_and_config(self):
        plugin = MusicSourcePlugin.__new__(MusicSourcePlugin)
        plugin._config = {}
        self.assertEqual(SOURCE_BOT_USERNAME, "VmomoVBot")
        self.assertEqual(plugin._source_bot(), "VmomoVBot")
        self.assertEqual(plugin._debug_front_bot(), "")
        plugin._config = {"source_bot": "@OtherMusicBot", "debug_front_bot": "@MyFrontBot"}
        self.assertEqual(plugin._source_bot(), "OtherMusicBot")
        self.assertEqual(plugin._debug_front_bot(), "MyFrontBot")
        plugin._config = {"source_bot": "  ", "debug_front_bot": "  "}
        self.assertEqual(plugin._source_bot(), "VmomoVBot")
        self.assertEqual(plugin._debug_front_bot(), "")


class ErrorTextTests(unittest.TestCase):
    """错误文案同样不能带三方字样/来源标记。"""

    def test_all_error_texts_clean(self):
        cases = [
            (MusicSourceConfigError("x"), "搜索"),
            (MusicSourceAuthError("x"), "搜索"),
            (MusicSourceRateLimit("x", retry_after=4.0), "搜索"),
            (MusicSourceTimeout("x"), "搜索"),
            (MusicSourceNotFound("x"), "搜索"),
            (MusicSourceQualityUnavailable("x", ["hq", "flac"]), "取歌"),
            (MusicSourcePageBoundary(2, 1), "翻页"),
            (MusicSourceProtocolError("x"), "搜索"),
            (MusicSourceDownloadError("x"), "取歌"),
            (MusicSourceConnectionError("x"), "取歌"),
            (MusicSourceError("x"), "取歌"),
        ]
        for exc, stage in cases:
            txt = MusicSourcePlugin._err_text(exc, stage)
            self.assertTrue(txt, f"{type(exc).__name__} 应产生错误文案")
            _assert_clean_user_text(self, txt)

    def test_timeout_is_generic(self):
        txt = MusicSourcePlugin._err_text(MusicSourceTimeout("x"), "搜索")
        self.assertEqual(txt, "⌛ 搜索超时，请稍后再试。")
        self.assertNotIn("@", txt)

    def test_protocol_error_is_generic(self):
        txt = MusicSourcePlugin._err_text(MusicSourceProtocolError("x"), "搜索")
        self.assertEqual(txt, "⚠ 服务返回了异常内容，请稍后再试。")

    def test_config_error_is_generic(self):
        txt = MusicSourcePlugin._err_text(MusicSourceConfigError("x"), "搜索")
        self.assertIn("插件尚未配置好", txt)
        self.assertIn("Telegram session", txt)
        self.assertNotIn("Vmomo", txt)


class SelectReplyTests(unittest.TestCase):
    """选歌回复 / 音质 / 翻页词解析（用户用命令选音质、翻页）。"""

    def test_plain_index(self):
        self.assertEqual(parse_select_reply("1"), (1, None))
        self.assertEqual(parse_select_reply(" 10 "), (10, None))

    def test_index_with_quality(self):
        self.assertEqual(parse_select_reply("2 flac"), (2, "flac"))
        self.assertEqual(parse_select_reply("2 --hq"), (2, "hq"))
        self.assertEqual(parse_select_reply("3 sq"), (3, "flac"))
        self.assertEqual(parse_select_reply("4 无损"), (4, "flac"))
        self.assertEqual(parse_select_reply("5 hi-res"), (5, "hires"))

    def test_emoji_index_replies(self):
        # 列表用 1️⃣…🔟 展示；用户直接回 emoji 序号也能选
        self.assertEqual(parse_select_reply("1️⃣"), (1, None))
        self.assertEqual(parse_select_reply("🔟"), (10, None))
        self.assertEqual(parse_select_reply("1️⃣ flac"), (1, "flac"))
        self.assertEqual(parse_select_reply("2️⃣ --hq"), (2, "hq"))
        self.assertEqual(parse_select_reply("1\u20e3"), (1, None))

    def test_not_select(self):
        self.assertIsNone(parse_select_reply("下一页"))
        self.assertIsNone(parse_select_reply("1 foo"))
        self.assertIsNone(parse_select_reply("1 flac extra"))
        self.assertIsNone(parse_select_reply("取消"))
        self.assertIsNone(parse_select_reply("➡️"))

    def test_explicit_quality_flag_only(self):
        self.assertEqual(explicit_quality("/music 1 --flac"), "flac")
        self.assertEqual(explicit_quality("/music ditto #2 --sq"), "flac")
        self.assertIsNone(explicit_quality("/music 1 flac"))

    def test_quality_token(self):
        self.assertEqual(quality_from_token("--hires"), "hires")
        self.assertEqual(quality_from_token("HQ"), "hq")
        self.assertIsNone(quality_from_token("hello"))

    def test_page_words(self):
        self.assertEqual(parse_page_word("下一页"), 1)
        self.assertEqual(parse_page_word("下页"), 1)
        self.assertEqual(parse_page_word("Next"), 1)
        self.assertEqual(parse_page_word("上一页"), -1)
        self.assertEqual(parse_page_word("Prev"), -1)
        # emoji 翻页：列表展示 ⬅️/➡️；纯 emoji 或带 emoji 的文字都认
        self.assertEqual(parse_page_word("➡️"), 1)
        self.assertEqual(parse_page_word("▶️"), 1)
        self.assertEqual(parse_page_word("⬅️"), -1)
        self.assertEqual(parse_page_word("◀️"), -1)
        self.assertEqual(parse_page_word("➡️ 下一页"), 1)
        self.assertEqual(parse_page_word("下一页 ➡️"), 1)
        self.assertEqual(parse_page_word("⬅️ 上一页"), -1)
        self.assertEqual(parse_page_word("上一页 ⬅️"), -1)
        self.assertIsNone(parse_page_word("1"))
        self.assertIsNone(parse_page_word("取消"))

    def test_list_text_page_and_quality_hint(self):
        tracks = [_track(1, "Ditto", "NewJeans"), _track(2, "Ditto", "裴梨")]
        txt = build_list_text("ditto", tracks, 90, page=2)
        self.assertIn("第 2 页", txt)
        self.assertNotIn("🎧 @", txt)
        self.assertIn("1-2", txt)
        self.assertIn("⬅️ 上一页 ｜ ➡️ 下一页", txt)
        self.assertIn("⬅️ 上一页", txt)
        self.assertIn("➡️ 下一页", txt)
        self.assertIn("1 flac", txt)
        self.assertIn("/music ditto #序号", txt)
        txt_hq = build_list_text("ditto", tracks, 90, "hq")
        self.assertIn("当前音质：HQ 320k", txt_hq)
        _assert_clean_user_text(self, txt)
        _assert_clean_user_text(self, txt_hq)

    def test_list_text_page_availability(self):
        tracks = [_track(1, "Ditto", "NewJeans")]
        first = build_list_text("ditto", tracks, 90, page=1, has_prev=False, has_next=True)
        self.assertIn("➡️ 下一页", first)
        self.assertNotIn("⬅️ 上一页", first)
        self.assertIn("回复「下一页」翻页", first)
        last = build_list_text("ditto", tracks, 90, page=3, has_prev=True, has_next=False)
        self.assertIn("⬅️ 上一页", last)
        self.assertNotIn("➡️ 下一页", last)
        self.assertIn("回复「上一页」翻页", last)
        single = build_list_text("ditto", tracks, 90, page=1, has_prev=False, has_next=False)
        self.assertNotIn("上一页", single)
        self.assertNotIn("下一页", single)

    def test_list_text_ten_items_keycap_and_emoji_spacing(self):
        tracks = [_track(i, f"Song {i}", "Artist") for i in range(1, 11)]
        txt = build_list_text("ditto", tracks, 90)
        self.assertIn("1️⃣ Song 1 — Artist", txt)
        self.assertIn("9️⃣ Song 9 — Artist", txt)
        self.assertIn("🔟 Song 10 — Artist", txt)
        # 分段之间有空行（标题/结果/操作区）；列表页脚不再带来源标记
        self.assertIn("搜索结果\n📄 第 1 页\n\n1️⃣", txt)
        self.assertIn("\n\n━━━━━━", txt)
        _assert_clean_user_text(self, txt)

    def test_page_button_data(self):
        btns = [
            {"text": "1 🎸", "data": "play" + "a" * 32},
            {"text": "Prev", "data": "pageTo1@@10001@@20002"},
            {"text": "Next", "data": "pageTo3@@10001@@20002"},
            {"text": "音乐群", "url": "https://t.me/example_music_group"},
        ]
        self.assertEqual(_page_button_data(btns, 3, 1), "pageTo3@@10001@@20002")
        self.assertEqual(_page_button_data(btns, 1, -1), "pageTo1@@10001@@20002")
        # 没有下一目标页且无 Next 文字按钮 → None
        self.assertIsNone(_page_button_data(btns[:2], 3, 1))
        # data 前缀异常时按按钮文字兜底
        btns2 = [{"text": "下一页", "data": "pageToX@@1@@2"}]
        self.assertEqual(_page_button_data(btns2, 2, 1), "pageToX@@1@@2")


class _QBtn:
    def __init__(self, text, data):
        self.text = text
        self.data = data


class _QAudioMsg:
    """只实现 _pick_quality_audio 用到的消息接口（模拟音乐源音频消息）。"""

    def __init__(self, mid, mime, size, hash_, text="Artist: X"):
        self.id = mid
        self.raw_text = text
        self.file = None
        doc = type(
            "Doc",
            (),
            {"mime_type": mime, "size": size, "attributes": [], "id": None, "dc_id": None},
        )()
        self.media = type("Media", (), {"document": doc})()
        h = hash_
        row = type(
            "Row",
            (),
            {
                "buttons": [
                    _QBtn("📖", f"lyric{h}".encode()),
                    _QBtn("🤍", f"favorite{h}".encode()),
                    _QBtn("SQ", f"flac{h}".encode()),
                ]
            },
        )()
        self.reply_markup = type("Markup", (), {"rows": [row]})()


class PickQualityAudioTests(unittest.TestCase):
    """多专辑版本音质回调：优先真 FLAC（hash 匹配优先、体积小优先），伪 FLAC 交上层降级。"""

    H = "1d21750e58b7ebf9aa8d6162f3ef26de"
    H_PEACHES = "460d3c092c7a328e0cf447e328908cac"
    H_JUSTICE = "ae3fba4d8ee92b6776ef7d53724c1465"

    def _peaches_msgs(self):
        # 实测：点 SQ 后音乐源连回 3 条（两条真 FLAC + 一条原 hash 的伪 FLAC）
        m_peaches = _QAudioMsg(
            350, "audio/x-flac", 74673750, self.H_PEACHES,
            "Artist: Justin Bieber&Daniel Caesar&GIVĒON | Album: Peaches | Duration: 03:18 | Size: 71.21M  Type: flac",
        )
        m_justice = _QAudioMsg(
            351, "audio/x-flac", 21882981, self.H_JUSTICE,
            "Artist: Justin Bieber&Daniel Caesar&GIVĒON | Album: Justice (中国豪华特别版) | Duration: 03:18 | Size: 20.87M  Type: flac",
        )
        m_fake = _QAudioMsg(
            352, "audio/mpeg", 8006102, self.H,
            "Artist: Justin Bieber&Daniel Caesar&GIVĒON | Album: Valentine Pop Hits 2022 | Duration: 03:18 | Size: 7.64M  Type: flac",
        )
        return [m_peaches, m_justice, m_fake]

    def test_peaches_picks_real_flac_smallest(self):
        msgs = self._peaches_msgs()
        chosen, info = _pick_quality_audio("flac", self.H, msgs, hash_matched=msgs[2])
        # 选 20.87M 的 Justice 版真 FLAC（不是原 hash 的伪 FLAC / 不是 71M 大版本）
        self.assertEqual(chosen.id, 351)
        self.assertFalse(info["hash_matched"])
        self.assertTrue(info["family_ok"])
        self.assertEqual(len(info["candidates"]), 3)
        fam = [c for c in info["candidates"] if c["family_ok"]]
        self.assertEqual({c["id"] for c in fam}, {350, 351})

    def test_fake_flac_only_falls_back_to_hash_matched(self):
        fake = self._peaches_msgs()[2]
        chosen, info = _pick_quality_audio("flac", self.H, [fake], hash_matched=fake)
        self.assertEqual(chosen.id, 352)
        self.assertTrue(info["hash_matched"])
        self.assertFalse(info["family_ok"])
        self.assertEqual(info["detected_quality"], "mp3")

    def test_normal_hash_matched_flac_preferred(self):
        real = _QAudioMsg(
            900, "audio/x-flac", 24323002, self.H,
            "Artist: NewJeans (뉴진스) | Album: NewJeans 'OMG' | Duration: 03:05 | Size: 23.20M  Type: flac",
        )
        other = _QAudioMsg(
            901, "audio/x-flac", 21882981, self.H_JUSTICE,
            "Artist: NewJeans | Album: Other | Duration: 03:05 | Size: 20.87M  Type: flac",
        )
        chosen, info = _pick_quality_audio("flac", self.H, [other, real], hash_matched=real)
        self.assertEqual(chosen.id, 900)
        self.assertTrue(info["hash_matched"])
        self.assertTrue(info["family_ok"])

    def test_hq_prefers_hash_matched_over_smaller_mp3(self):
        base = _QAudioMsg(
            910, "audio/mpeg", 3068588, self.H,
            "Artist: NewJeans | Album: X | Duration: 03:05  Type: mp3",
        )
        hq = _QAudioMsg(
            911, "audio/mpeg", 7497710, self.H,
            "Artist: NewJeans | Album: X | Duration: 03:05 Size: 7.15M  Br: 320k",
        )
        chosen, info = _pick_quality_audio("hq", self.H, [base, hq], hash_matched=hq)
        self.assertEqual(chosen.id, 911)
        self.assertTrue(info["hash_matched"])
        self.assertTrue(info["family_ok"])

    def test_no_audio_returns_hash_matched(self):
        text_msg = type("T", (), {"id": 5, "media": None, "raw_text": "hello", "file": None})()
        chosen, info = _pick_quality_audio("flac", self.H, [text_msg], hash_matched=None)
        self.assertIsNone(chosen)
        self.assertEqual(info["candidates"], [])


class ClassifyNoResponseTests(unittest.TestCase):
    """音乐源文本回复归类：同曲重复英文提示应归为限流而不是协议异常。"""

    def test_repeat_song_english_text_is_rate_limit(self):
        client = MusicSourceClient()
        msg = type(
            "M",
            (),
            {"raw_text": "Please do not request the same song repeatedly.", "message": None},
        )()
        exc = client._classify_no_response([msg], "start id-abcdef")
        self.assertIsInstance(exc, MusicSourceRateLimit)
        self.assertEqual(exc.retry_after, 10.0)


class _FakeApi:
    """模拟 OneBot api：记录 call_action；record 可按需抛超时/失败。"""

    def __init__(self, record_exc=None):
        self.calls = []
        self.record_exc = record_exc

    async def call_action(self, action, **kwargs):
        self.calls.append((action, kwargs))
        if self.record_exc is not None:
            raise self.record_exc
        return {"ok": True}


class _FakeEvent:
    """只实现 _send_audio_qq 用到的事件接口。"""

    def __init__(self, record_exc=None, send_exc=None):
        self.api = _FakeApi(record_exc)
        self.bot = type("Bot", (), {"api": self.api})()
        self.sent = []
        self.send_exc = send_exc

    def get_group_id(self):
        return ""

    def get_sender_id(self):
        return "10001"

    def get_platform_name(self):
        return "aiocqhttp"

    def plain_result(self, text):
        return {"kind": "plain", "text": text}

    def chain_result(self, chain):
        return {"kind": "chain", "chain": chain}

    async def send(self, msg):
        if self.send_exc is not None:
            raise self.send_exc
        self.sent.append(msg)


class _AckTimeout(Exception):
    """NapCat 回执超时（实际已送达）。"""


class _ExplicitFail(Exception):
    """明确失败（未送达）。"""


def _ack_timeout():
    return _AckTimeout(
        "ActionFailed: Timeout: NTEvent serviceAndMethod:NodeKernelMsgService/sendMsg"
        " ListenerName:NodeKernelMsgListener/onMsgInfoListUpdate"
    )


def _audio(tmpdir):
    p = Path(tmpdir) / "Ditto-NewJeans_(뉴진스)-NewJeans_ OMG.mp3"
    p.write_bytes(b"ID3" + b"0" * 32)
    return AudioResult(
        title="Ditto",
        artist="NewJeans",
        duration=185,
        quality="mp3",
        mime="audio/mpeg",
        size=p.stat().st_size,
        local_path=str(p),
        file_name=p.name,
    )


class SendAudioQQTests(unittest.TestCase):
    """QQ 发送模式分支：both / auto / file（不连 OneBot，用 fake event）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.audio = _audio(self._tmp.name)
        self.plugin = MusicSourcePlugin.__new__(MusicSourcePlugin)
        self.plugin._config = {}

    def _run(self, mode, event):
        return asyncio.run(self.plugin._send_audio_qq(event, self.audio, mode))

    @staticmethod
    def _has_file(msg):
        return any(type(c).__name__ == "File" for c in msg["chain"])

    def test_default_send_mode_is_both(self):
        # 配置缺省/空串时兜底 both（与 _conf_schema / README 默认一致），而不是 auto
        ev = _FakeEvent()
        ok = asyncio.run(self.plugin._send_audio(ev, self.audio))
        self.assertTrue(ok)
        self.assertEqual(len(ev.api.calls), 1)
        self.assertEqual(len(ev.sent), 2)
        self.assertEqual(ev.sent[0]["kind"], "plain")
        self.assertTrue(self._has_file(ev.sent[1]))

    def test_both_sends_record_then_file(self):
        # 语音回执超时按成功，但 both 仍继续发文件
        ev = _FakeEvent(record_exc=_ack_timeout())
        ok = self._run("both", ev)
        self.assertTrue(ok)
        self.assertEqual(len(ev.api.calls), 1)
        action, kw = ev.api.calls[0]
        self.assertEqual(action, "send_private_msg")
        self.assertEqual(kw["user_id"], 10001)
        self.assertEqual(kw["message"][0]["type"], "record")
        self.assertEqual(kw["message"][0]["data"]["file"], Path(self.audio.local_path).as_uri())
        # 说明文字单独先发；文件消息里只剩 File（不重复说明文字）
        self.assertEqual(len(ev.sent), 2)
        self.assertEqual(ev.sent[0]["kind"], "plain")
        self.assertIn("Ditto — NewJeans", ev.sent[0]["text"])
        _assert_clean_user_text(self, ev.sent[0]["text"])
        self.assertEqual(ev.sent[1]["kind"], "chain")
        self.assertTrue(self._has_file(ev.sent[1]))

    def test_both_record_ok_still_sends_file(self):
        ev = _FakeEvent()
        ok = self._run("both", ev)
        self.assertTrue(ok)
        self.assertEqual(len(ev.api.calls), 1)
        self.assertEqual(len(ev.sent), 2)
        self.assertTrue(self._has_file(ev.sent[1]))

    def test_both_record_explicit_fail_still_sends_file(self):
        ev = _FakeEvent(record_exc=_ExplicitFail("net down"))
        ok = self._run("both", ev)
        self.assertTrue(ok)
        self.assertEqual(len(ev.api.calls), 1)
        self.assertEqual(len(ev.sent), 2)
        self.assertTrue(self._has_file(ev.sent[1]))

    def test_both_file_ack_timeout_counts_as_success(self):
        ev = _FakeEvent(send_exc=_ack_timeout())
        ok = self._run("both", ev)
        self.assertTrue(ok)
        self.assertEqual(len(ev.api.calls), 1)

    def test_both_both_explicit_fail_returns_false(self):
        ev = _FakeEvent(record_exc=_ExplicitFail("record down"), send_exc=_ExplicitFail("file down"))
        ok = self._run("both", ev)
        self.assertFalse(ok)

    def test_auto_ack_timeout_does_not_fallback_to_file(self):
        # 根因回归：auto 下 record 回执超时=已送达，不再发文件
        ev = _FakeEvent(record_exc=_ack_timeout())
        ok = self._run("auto", ev)
        self.assertTrue(ok)
        self.assertEqual(len(ev.api.calls), 1)
        self.assertEqual([m["kind"] for m in ev.sent], ["plain"])

    def test_auto_explicit_fail_falls_back_to_file(self):
        ev = _FakeEvent(record_exc=_ExplicitFail("record down"))
        ok = self._run("auto", ev)
        self.assertTrue(ok)
        self.assertEqual(len(ev.api.calls), 1)
        self.assertEqual(len(ev.sent), 2)
        self.assertEqual(ev.sent[0]["kind"], "plain")
        self.assertTrue(self._has_file(ev.sent[1]))

    def test_file_mode_sends_caption_and_file_only(self):
        ev = _FakeEvent()
        ok = self._run("file", ev)
        self.assertTrue(ok)
        self.assertEqual(ev.api.calls, [])
        self.assertEqual(len(ev.sent), 1)
        self.assertEqual(ev.sent[0]["kind"], "chain")
        self.assertTrue(self._has_file(ev.sent[0]))
        plain = [c for c in ev.sent[0]["chain"] if type(c).__name__ == "Plain"]
        self.assertEqual(len(plain), 1)
        _assert_clean_user_text(self, plain[0].text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
