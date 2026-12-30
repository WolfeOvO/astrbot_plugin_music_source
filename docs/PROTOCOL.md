# 音乐源协议说明（@VmomoVBot / MusicFinder）

- 版本：v1.1（2026-12-28 实测；取歌核心接口冻结；2026-12-29 补测翻页 / 同曲重复限流 / 多专辑与伪 FLAC / 歌词 / 完整 lrc / 音质切换）
- 文档定位：记录 @VmomoVBot（MusicFinder）的消息协议、实测数据与已知限制，是客户端与插件的设计依据
- 配套客户端：仓库根 `music_source_client.py`（自包含，仅依赖 Telethon；接口约定见 §9；协议实现见 §5.5、§6.1、§16、§17）
- 被测对象：Telegram bot **@VmomoVBot**（id `2035680002`，显示名 MusicFinder；欢迎语“欢迎使用 MusicFinder”，频道 `t.me/VmoMusic`，音乐群 `t.me/VmoMusicSearch`）
- 测试账号：Telegram 用户账号（以 userbot session 私聊 bot；文中 uid 统一脱敏为 `<USER_ID>`）。**本文不记录任何 api_id/api_hash/session 内容**
- 测试窗口：2026-12-28 07:16–08:17 CST（含 07:16–07:19 的前期手动测试；07:45–08:17 为协议实测）；2026-12-29 补测翻页、同曲重复限流、多专辑/伪 FLAC；11:22–11:34 CST 补测歌词 / 完整 lrc / 音质切换（探针）；18:05–18:07 CST 用插件真实链路复验点歌/换 HQ/歌词/完整 lrc/切回 MP3（消息 id 465–467）；18:20–18:24 线上 QQ 实测 #music→6→语音+文件、sq→多专辑 FLAC 24.13MB、📖 无歌词分支（Candy Bounce）
- 运行环境：Python 3.11.15 + Telethon **1.44.0**（实跑）；Python 3.12.3 仅做语法/编译检查；系统时区 Asia/Shanghai
- 约束：**只用一个进程连接测试账号 session**；所有测试消息都真实出现在测试账号与 @VmomoVBot 的私聊里；未点广告/签到/付费；未改 BotFather 或任何 bot 配置

> 说明：文中“实测”= 真实跑通并留有消息/文件/sha256 记录；“未验证”= 未实测或证据不足，第 12 节汇总。消息 id 均为该私聊的 Telegram message id（消息 id 示例，如 20047、20102；可与第 2 节实测过程对照）。

---

## 1. 结论速览（TL;DR）

| 问题 | 结论 |
|---|---|
| 最稳的程序化取歌路径 | **发文本 `/start id-<hash>`** → bot 直接回一条 mp3 音频消息（实测 0.36–1.03s；消息按钮带同一 hash，可强关联）。客户端默认走这条。 |
| 回调 `play<hash>` | 也可用：对搜索结果消息点 `play<hash>`，`GetBotCallbackAnswerRequest` 返回 `{'message':'ok'}`，约 0.4s 后 bot 发同一条 mp3。适合已有结果消息的场景。 |
| 裸 `/start` | 只回欢迎语（4 次实测，含一次紧跟搜索结果之后）→ **不会**重播/取歌。历史消息 20046→20047 的“裸 `/start` 后出音频”**未复现**，详见 5.4。 |
| 回复关联 | bot **所有回复 `reply_to=None`**（不是 reply）。关联 = 请求前最新消息 id 基线 + 仅 bot 新消息 + 内容特征（音频按钮含 hash；搜索页脚回显 query）。**例外**：`📖`/`📘` 歌词切换是原地编辑原音频消息（id 不变、不新发）；`📄` 完整歌词是新发 `.lrc` document 消息（见 §17）。 |
| 默认 mp3 | `audio/mpeg`，**3,068,588 B**（2.93 MiB），`Type: mp3`，185s，文件如 `Ditto-NewJeans_(뉴진스)-NewJeans_ OMG.mp3`；无需 VIP、不扣积分。 |
| HQ | 按钮 `HQ`（`hq<hash>`）→ `audio/mpeg` 320k，**7,497,710–7,559,703 B**（7.15–7.21 MiB），文本 `Br: 320k`；不扣积分。 |
| FLAC（SQ） | 按钮 `SQ`（`flac<hash>`）→ `audio/x-flac`，**24,323,002 B**（23.20 MiB），`Type: flac`；**首次点击自动开通 7 天无损会员体验**（实测时 VIP 已开通，到期 `2027-01-04 07:52:59`），先发 2 条提示文本再发音频；之后重复点击直接回音频。不扣积分。 |
| Hi-Res | 按钮 `Hi-Res`（`hires<hash>`）→ `audio/x-flac` 2000k，**38,881,286 B**（37.08 MiB），`Br: 2000k Type: flac`；不扣积分（在 7 天体验期内）。**不是每首歌都有 Hi-Res 按钮**（如裴梨版 Ditto 只有 HQ+SQ）。 |
| 歌词（📖） | 点音频消息的 `📖`（`lyric<hash>`）→ bot **原地编辑**该音频消息（id 不变）：base caption + `\n\n` + 歌词节选 + `\n\n` + 源端下载提示；提示措辞随歌词长度/版本不同：`点击下方 📄 图标可下载歌词文件。`（我会等/晴天）或 `完整歌词较长，请点击 📄 下载歌词文件。`（Magnetic — ILLIT，2026-12-30 实测）。`📖` 换为 `📘 hiddenlyric<hash>` + `📄 lyricfile<hash>`（音质按钮保留）；≤3s 生效，callback answer `{'message':'ok'}`。再点 `📘` 恢复 base（已实测）。 |
| 歌词节选 | 聊天内为节选：我会等 body 204 字（自然收尾「美梦会提前到达」）；晴天 body 651 字（含 `<b>词：周杰伦</b>` 等 8 个字面标签）、末行截断在「…说了拜」；Magnetic — ILLIT 正文 636 字（源端提示另 20 字）。bot 不追加截断标记；插件展示时固定追加空行 + `===后续歌词已截断===` + 空行 + 下载入口；完整版见 `.lrc`（见 §17.3）。 |
| 完整 lrc（📄） | 点 `📄`（`lyricfile<hash>`）→ bot **新发**一条 document：`mime=''`、无按钮、文件名 `<歌名>-<歌手>.lrc`、size 2,352 B（我会等）/2,485 B（晴天，仅元数据）、caption `<歌名> - <歌手> 歌词\n\n播放器官网: zpod.net`；下载后为 UTF-8 LRC（`[mm:ss.xx]`，我会等 55 行 / 正文 677 字）。 |
| 音质切换 | 已有音频消息上直接点 `HQ`/`SQ`/`Hi-Res` 按钮即回**新音频消息**（无需 `/start`、无重复请求提示）；晴天 mp3 4,380,622 B → HQ 10,901,086 B / SQ 31,430,143 B；我会等仅 HQ/SQ（见 §17.6）。 |
| 积分 | **没有任何操作扣积分**。搜索反而 **+1**，带约 **60 秒冷却**（实测 1.8s/34s 间隔 → +0；65s 间隔 → +1；131s → +1；冷却窗口 35–65s）；mp3 播放、`play` 回调、HQ/FLAC/Hi-Res 全部 **0**。签到 +10 是 07:19 手动做的，客户端**不**签到。08:17 实测积分 **19**。 |
| 频控 | Telegram `messages.getHistory` 以 ~5–7 次/秒轮询会被限流（单次阻塞 16–25s；Telethon 自动 sleep）→ 客户端改用 **NewMessage 事件为主 + 低频兜底轮询**。2 连发 `/start`（间隔 0.15s）无 `FLOOD_WAIT`、无 bot 限流文本，两条音频都回。更高频/批量未测。 |
| bot-to-bot | Bot API 侧 bot 私聊 @VmomoVBot 被 Telegram 硬拦（`400 USER_BOT_TO_BOT_DISABLED`，已实测；本协议不再重复）；inline 查询不可用。**必须用用户 session（userbot）**。前端 bot 只能负责用户侧交互，不能直接私聊 @VmomoVBot。 |
| 公开 HTTP API / 上游 | **未找到**。GitHub 仓库/issue 搜 `VmomoVBot`、`VmoMusic` 均 0 命中；通用 `MusicFinder` 仓库全是无关项目；DDG 验证码、Bing 返回无关结果、`t.me/s/VmoMusic` 抓取超时；bot 文本无任何 HTTP 端点；音频经 Telegram DC 文件下发（20047 `dc_id=5`），不是 HTTP。见第 8 节。 |
| 主要限制 | 单账号 session 必须独占；账号持有人的手机会看到所有自动化消息；同一 hash 并发/同 query 并发的手动操作无法 100% 区分；`/artist` 未实现（翻页已于 2026-12-29 补测并实现，见 §4.2/§16）；无结果/会员到期/无效 hash 的真实错误文本未观测；FLAC/Hi-Res 下载慢（实测 0.75–1.3 MB/s）；歌词为源节选（完整版仅 `.lrc`）、`favorite` 按钮仍未点、旧音频消息按钮长期有效性未测。 |

---

## 2. 实测环境与过程

- 07:16–07:19 手动：`/start`、`ditto`（2 次）、`/vip`、`/player`、`签到`、`/start`（触发 20047 音频，见 5.4）。
- 07:45–07:56 第一轮探针：`/vip`（13→14）、`/help`、`ditto` 搜索、`/start id-06bc…`（→20062）、回调 `play69ed…`（→20065）、回调 `flac69ed…`（→20068/20069/20070）、只读查 BotFather 历史。
- 07:58–08:02 第二轮探针：`/vip`（VIP/到期/积分）、`周杰伦` 搜索、`/vip`、裸 `/start`、`zzqqxx不存在歌曲987654321` 搜索、`/vip`、回调 `hires06bc`（20089）、`hq69ed`（20090）、`flac69ed` 复点（20091）、2 连发 `/start id-69ed…`（20092/20093→20094/20095）、下载 20070 校验。
- 08:06 诊断：事件/轮询时序、裸 `/start`（20099→20100→20101）；`getHistory` 限流测试（40 次 @ ~7/s，一次阻塞 16.27s）。
- 08:13–08:15 客户端 e2e：`e2e "ditto"`（20102–20105，mp3 落盘）、`fetch 06bc… --quality hq`（20106–20108，HQ 落盘）、`account`（20109/20110，17 分）。
- 08:16–08:17 积分冷却实验（17→18→18→19，见 §7.1）：基线 17 → 搜索 A 18（+1）→ 1.8s 后搜索 B 18（+0）→ 等 65s → 搜索 C 19（+1）。
- 全程只有一个 Telethon 进程连接测试账号 session；每次脚本结束 `disconnect()`；08:33 只读导出时间线后再断开。**收尾时无残留进程。**
- 2026-12-29 补测：翻页（Next/Prev 原地编辑，见 §4.2/§16）、同曲重复请求限流（§16）、多专辑/伪 FLAC（§6.1/§16）；11:22–11:34 CST 歌词 / 完整 lrc / 音质切换探针（消息 id 428–453，见 §17）。

> 暴露面提醒：截至 2026-12-29 补测，这些测试在测试账号与 @VmomoVBot 的真实私聊里留下了 70+ 条消息（含多首 mp3/hq/flac/hires、晴天 HQ/SQ、Peaches 多专辑、多个 `.lrc` 文件；最新消息 id 约 467，后续验证略增）。未删除（删除会破坏可复核性）；如需清理可在手机端删除或让客户端后续支持（未实现）。

---

## 3. 消息协议总览

所有交互都在「测试账号 ↔ @VmomoVBot」私聊（PeerUser，bot id `2035680002`）：

```
测试账号 (user session)                         @VmomoVBot
        │ 发送 "ditto"（普通文本）                    │
        ├───────────────────────────────────────────►│
        │◄───────────────────────────────────────────┤ 1 条搜索结果消息（文本+内联按钮，无 reply_to）
        │  文本: 1️⃣ 标题 - 歌手 ... + 🎗[ ditto ] Page : 1
        │  按钮: 1 🎸~10 🪗 (data=play<hash>) + Next(pageTo2@@…) + 广告 URL 按钮
        │                                             │
        │ ① 发送 "/start id-<hash>"（推荐）             │
        ├───────────────────────────────────────────►│
        │◄───────────────────────────────────────────┤ 新音频消息（audio/mpeg 或 audio/x-flac，无 reply_to）
        │  文本: Artist:/Album:/Duration:… Type: mp3  │  按钮: 🗑 close@<uid> / 📖 lyric<hash> / 🤍 favorite<hash>
        │        / Hi-Res hires<hash> / HQ hq<hash> / SQ flac<hash>
        │                                             │
        │ ② 或：点击结果消息的回调按钮 play<hash>        │
        ├───────────────────────────────────────────►│ GetBotCallbackAnswerRequest → answer {"message":"ok"}
        │◄───────────────────────────────────────────┤ 同 ① 的音频消息
        │                                             │
        │ ③ 点音频消息上的 HQ / SQ / Hi-Res 回调          │
        ├───────────────────────────────────────────►│ GetBotCallbackAnswerRequest(peer, msg_id=音频id, data=<q><hash>)
        │◄───────────────────────────────────────────┤ 新音频消息（同 hash 按钮、对应 mime/size）
        │◄───────────────────────────────────────────┤（仅首次 flac）2 条提示文本：开通说明 + 7 天体验
        │                                             │
        │ /vip → 个人中心（用户 ID / VIP 状态 / 到期时间 / 当前积分 / 语言）      │
        │ /help → 用法（搜索、群组 /vmo、/artist；无积分/API 说明）              │
```

关键事实（均实测）：

- **所有 bot 回复 `reply_to=None`**（消息 id 示例：20047/20062/20065/20070/20080/20082/20084/20086/20089–20091/20094–20095/20101/20105/20108/20110/20114/20118/20122 等）。
- bot 对一条请求**只发 1 条消息**；仅「首次 flac」会先发 2 条文本再发音频（共 3 条）。
- 搜索/取歌均**没有**“正在处理”中间消息；没有“已播放/重复”提示。
- 结果/音频消息都带内联键盘（`ReplyInlineMarkup`）；欢迎/`/vip`/`/help` 带 `ReplyKeyboardMarkup` 或回调按钮。
- 消息内容没有任何 HTTP API 端点；唯一“链接”是 `t.me/VmomoVBot?start=id-<hash>`（bot 深链）与 `t.me/VmomoVBot?start=an_<base64>`（歌手链接）、`t.me/VmoMusic/920`（开通说明帖）、`t.me/vmo_store/60`（zpod 播放器广告）。

---

## 4. 搜索

### 4.1 请求

发一条**普通文本**（`send_message(bot, query)`）。实测：`ditto`、`周杰伦`、`zzqqxx不存在歌曲987654321`。

- 不能以 `/` 开头（会被当命令）——客户端 `search()` 会拒绝。
- 查询词被 bot 原样回显到页脚（`🎗[ 周杰伦 ] Page : 1`、`🎗[ zzqqxx不存在歌曲987654321 ] Page : 1`、`🎗[ ditto ] Page : 1`），**大小写/空格未规范化**（`ditto` 小写回显小写；`周杰伦` 中文正常；含空格/emoji 的 query 未测）。客户端用 `" ".join(q.split()).casefold()` 与页脚回显比较。
- **模糊搜索**：`zzqqxx不存在歌曲987654321` 并没有返回“未找到”，而是按“不存在”等词返回 10 条结果（20102 的 `从来不存在的地址` 等）。**真正“无结果”的回复文本未观测**；客户端按 `NO_RESULT_RE` 预留识别（`未找到/找不到/无结果/暂无…`），未实测。

### 4.2 回复结构（以 20080 `周杰伦` 为例）

原始文本（`m.raw_text`）：

```
1️⃣ 晴天 - 周杰伦
2️⃣ 青花瓷 - 周杰伦
...
🔟 夜曲&周杰伦 - 夜曲&周杰伦

🎗[ 周杰伦 ] Page : 1
```

格式化文本（`m.text`）：标题为 `[标题](https://t.me/VmomoVBot?start=id-<hash>)`、歌手为 `__歌手__`；实体为 `MessageEntityTextUrl`（标题，url 含 hash）+ `MessageEntityItalic`（歌手）+ `MessageEntityBold`（页脚 `周杰伦`）。

- 列表**可能有广告首行**（ditto 的 20032/20045/20058/20099/20103 第一行是 `🎯 <博彩广告文案>`，链接是外部域名；周杰伦 20080 无广告行），格式为 `🎯 [广告文案](外链)\n\n1️⃣ …`。**广告行不是结果**：只认 `?start=id-<32hex>` 的 TextUrl 实体（或按钮 `play<hash>`），广告链接永远不匹配。
- 行首序号：`1️⃣..9️⃣`（`数字 + U+FE0F + U+20E3`）与 `🔟`（U+1F51F）。歌手名可能被截断（`..` 结尾，如 `无人给买小蛋糕&琛..`）——按原文取。
- 每行格式固定为 `标题 - 歌手`；标题/歌手本身可含空格、括号、`&`、`-`（如 `周杰伦-霍元甲 - 周杰伦`、`上海一九四三 (周杰伦) - 周杰伦`）。**客户端用实体偏移切标题、用标题后的 ` - ` 到行尾切歌手**，不用简单 split，避免标题含 ` - ` 时切错。
- `Page : N` 为页码；翻页按钮 data 形如 `pageTo2@@<数字>@@<uid>`（中间数字每次不同，为分页令牌；末尾是测试账号的 uid，输出/日志要脱敏）。
  - **2026-12-29 补测**：按钮文字为 `Next` / `Prev`（不是「下一页」）；点 `Next` 后 bot **原地编辑**原搜索消息（消息 id 不变、`edit_date` 更新、页脚变 `Page : 2`、10 首结果与 `play<hash>` 按钮整体换成新一页），同时出现 `Prev`（`pageTo1@@…`）与 `Next`（`pageTo3@@…`）；不会新发消息。客户端已实现 `MusicSourceClient.page(direction=±1)`（见 §16）。

### 4.3 内联按钮

| 按钮 | 类型 | data / url | 说明 |
|---|---|---|---|
| `1 🎸` … `10 🪗` | callback | `play<32hex>` | 序号+乐器 emoji 随机；hash 与标题链接一致；`play` 后无分隔符 |
| `音乐群` / `电影群` | url | `https://t.me/VmoMusicSearch` / `https://t.me/soutv` | 忽略 |
| `Next` / `Prev` | callback | `pageTo<N±1>@@<数字>@@<uid>` | 翻页：点击后 bot **原地编辑**当前搜索结果消息为第 N±1 页；第 1 页只有 `Next`，第 2 页起 `Prev`+`Next` |
| 广告 URL 按钮（1–4 个，随搜索变化） | url | 外部博彩/引流链接 | **忽略，不点** |

### 4.4 解析结果

客户端 `parse_search_message()`：优先 TextUrl 实体（UTF-16 偏移切标题 + 行内 ` - ` 取歌手 + 行首序号），实体缺失时回退格式化文本 markdown 解析，再回退“原始行 + `play` 按钮顺序”。`Track.raw_link` 取实体 URL；`hash` 取 URL 里的 32 位 hex（同时与 `play` 按钮交叉核对）。

### 4.5 耗时/关联

- 发送 → 列表到达：**0.3–2.0s**（20079→20080 约 2.0s；20098→20099 0.85s；20102→20103 ~1.0s；20114 约 1.0s；20122 约 0.6–0.9s）。
- 关联：`m.id > 请求前基线` 且来自 bot 且非音频且（页脚回显 == 归一化 query，或无结果文本且无 `Page :`）。别的查询/手动操作的列表不会匹配（除非同时手动搜同一 query，见 §11.3）。

---

## 5. 取歌：路径对比与关联

### 5.1 路径 A（推荐）：发 `/start id-<hash>`

- 发送文本 `"/start id-<32hex>"`（Telegram 侧实体为 `MessageEntityBotCommand`，长度 6；出站消息原样可见，如 20061、20092、20093、20104、20106）。
- bot 直接回**一条新音频消息**（无前置文本），时间 **0.36–1.03s**：20061→20062（~1.0s）、20092/93→20094/95（~0.36s）、20104→20105（0.92s，客户端计时）、20106→20107（~0.4s）。
- 回复音频按钮必带 `lyric<hash>`/`favorite<hash>`（以及可用音质的 `hires|hq|flac<hash>`）→ **hash 关联极强**；`close@<uid>` 不参与关联。
- 可重试：超时重发 `/start id-<hash>` 是幂等的（同一 hash → 同一文件，见 5.3），不会串歌。
- 出站消息会留在聊天里（聊天里可见一条 `/start id-…`），透明可审计。

### 5.2 路径 B：回调 `play<hash>`

- 需要先拿到结果消息（`search()` 返回的 `Track.message_id`）且按钮 data 仍在。
- 调用（Telethon 层）：`await tg(GetBotCallbackAnswerRequest(peer=bot, msg_id=<结果消息id>, data=b"play<32hex>"))`（`tg` 为 `TelegramClient`；`MusicSourceClient.fetch()` 内部即此调用）。
- 返回 `BotCallbackAnswer(message='ok', alert=False, url=None, cache_time=0)`；实测 cb 往返约 **1.1s**（20063 后 07:52:46 点击 → 20065 07:52:47 到达；脚本计时 cb=1.11s、音频在 cb 返回后 0.4s 内出现）。
- 回复音频与路径 A **完全相同**（20065 与 20094/20095 同 doc id `6149771827838200808`，3,072,351 B；注意裴梨版 mp3 比 NewJeans 版大 3,763 B，属正常不同曲目）。
- 优点：不在聊天里留 `/start` 消息；缺点：依赖结果消息 id/按钮、若结果消息被编辑/删除或过期则可能失效（未测过期）。
- **客户端默认用路径 A**；路径 B 仅作为对照验证，未做进 `fetch()`。

### 5.3 重复/并发行为

- 对同一 hash 多次 `/start id-…`：每次都会新发一条音频消息（20094/20095 是两条独立消息、同 doc id；20070 与 20091 同 doc id `6149771827838200934`、同 sha256）→ **客户端应去重/缓存**（本客户端每次仍下载，靠落盘路径 `<hash16>-<quality>/<name>` 覆盖；插件层可加缓存）。
- 2 连发 `/start id-69ed…`（20092 @08:02:23、20093 @08:02:24，间隔 0.15s）：两条都正常发出，无 `FloodWaitError`；bot 回 20094、20095 两条音频（均 08:02:24）。**客户端串行 + 基线**：只取 id > 基线之后、按钮含该 hash 的**第一条**音频；第二条重复音频留在聊天里成为历史消息，被下次基线排除。
- 未观测到“播放太频繁”文本或 Telegram `FLOOD_WAIT`（仅 2 连发，样本小）。

### 5.4 裸 `/start` 与历史 20046 异常（未完全定论）

- 4 次实测裸 `/start` 均只返回欢迎语（**不**出音频）：
  - 20029→20030（07:16:50）、20040→20041（07:18:57）、20083→20084（08:00:06）、20100→20101（08:06:03，**紧跟 ditto 列表 20099 之后**）。
- 历史 20046（07:19:17）`out=True raw='/start'`（实体 `BotCommand(0,6)`，**无 payload**），1 秒后 20047 音频（hash `06bc…` = 当时列表 20045 的第 1 条）。该现象**未能复现**：
  - 裸 `/start` 在同样“刚搜完 ditto”的上下文（20099→20100）只回欢迎语 20101；
  - `/start id-06bc…` 带 payload 时稳定出音频（20061→20062、20104→20105 等）。
  - 最可能解释：07:19:17 当时同时/先后点了列表里的内联按钮 `1 🎸`（`play06bc…`）→ 回调触发 20047 音频；20046 裸 `/start` 的欢迎回复被手动删除或与回调处理交错（未证实）。**未验证**：删除消息不可从普通 history 读出。
- 对客户端的结论：**永远发带 payload 的 `/start id-<hash>`，绝不发裸 `/start`**；客户端也不会把欢迎语当音频（`_is_audio_for` 要求 `audio/*` 文档）。

### 5.5 关联算法（`music_source_client.py` 实现）

1. 发起请求前：`baseline = max(get_messages(bot, limit=1).id, 本地收件箱最大 bot 消息 id, 上次出站消息 id)`。
2. 出站请求（`/start id-…` 或回调）后，只接受 `id > baseline` 且来自 @VmomoVBot（`sender_id == 2035680002`）的 incoming 消息。
3. 消息渠道：Telethon `events.NewMessage(incoming=True)` 事件实时入收件箱；兜底 `getHistory(limit=15)` 在首轮延迟 1.2s 后、每 2.5s 最多一次（见 §7.2 为何不能高频轮询）。
4. 匹配谓词：
   - 搜索：非音频 + 页脚 `[ <query> ]` 归一化等于请求 query，或（无 `Page :` 的）无结果文本。
   - 取歌（mp3）：`audio/*` 文档 + 按钮 data 含 `lyric|favorite|hires|hq|flac|play` + `<hash>`（`close@uid` 不算）；无按钮的异常降级才看文本 `Artist:` 开头。
   - 音质：回调前同样取 baseline；接受 `id > baseline`、按钮含同 hash 的新音频；再校验 mime 家族（mp3/hq → `audio/mpeg` 等 mpeg 家族；flac/hires → `audio/x-flac` 家族），不符抛 `MusicSourceProtocolError`。
5. 文本提示（`开通/会员/积分/频繁/未找到/失败/…`）不会立刻中断等待：`hint_grace=8s` 内若音频到达仍算成功（首次 flac 提示文本后 2–3s 才到音频）；grace 内无音频则按文本归类成 `MusicSourceRateLimit` / `MusicSourceNotFound` / `MusicSourceQualityUnavailable` / `MusicSourceProtocolError`，无文本则 `MusicSourceTimeout`（默认整步重试 1 次）。
6. 残留风险：账号持有人在看手机时**同时手动搜同一 query 或点同一 hash**，可能与自动化请求交错（极小概率；见 §11.3）。

---

## 6. 音质（mp3 / HQ / FLAC / Hi-Res）

### 6.1 按钮与回调 data

音频消息内联按钮（顺序固定）：`🗑 close@<uid>`、`📖 lyric<hash>`、`🤍 favorite<hash>`、`Hi-Res hires<hash>`、`HQ hq<hash>`、`SQ flac<hash>`。**可用音质随曲目不同**：

- NewJeans《Ditto》（hash `06bc905f…`）：`Hi-Res` + `HQ` + `SQ` 三档都有（20062/20089/20105/20108）。
- 裴梨《Ditto》（hash `69edf6bd…`）：只有 `HQ` + `SQ`（20065/20090/20091），**没有 Hi-Res 按钮** → 请求 `quality="hires"` 时客户端在点击前就抛 `MusicSourceQualityUnavailable(available=['hq','flac'])`（未真点，避免无效回调）。
- DooPiano《Ditto》（hash `4daffd0a…`，2026-12-29 补测）：**只有 `flac`**（无 `hq`/`hires`）→ 请求 `hq` 抛 `MusicSourceQualityUnavailable(available=['flac'])`。
- **多专辑版本（2026-12-29 补测，Peaches，hash `1d21750e…`）**：base 音频只有 `SQ`；点 SQ 后 bot **连续回 3 条**音频，且真 FLAC 的按钮 hash 与所选曲目**不同**：
  - `audio/x-flac` 74,673,750B（71.21M），专辑 `Peaches`，按钮 hash `460d3c09…`
  - `audio/x-flac` 21,882,981B（20.87M），专辑 `Justice (中国豪华特别版)`，按钮 hash `ae3fba4d…`
  - `audio/mpeg` 8,006,102B（7.64M，文本 `Type: flac`），专辑 `Valentine Pop Hits 2022`，按钮 hash `1d21750e…`（原 hash）；下载后与原 base mp3 sha256 相同（`faa6a409ecd19f26…`）→ **伪 FLAC**（原专辑无真无损）
  - 客户端 `_pick_quality_audio`：先收集同一回调连发的新音频（`_collect_more`，静默 1.2s/封顶 3.5s），在 mime 家族匹配的候选里按 hash 匹配→detected 一致→体积最小挑选；无 mime 匹配才退回 hash 匹配并按实际容器降级。
- 推测按钮集合 = 该曲目实际有资源的音质；未穷举其他曲目。

### 6.2 实测数据（2026-12-28）

| 音质 | 触发方式 | 消息 id | MIME | 大小 (B) | MiB | 文件名 | 文本元数据 | 文档 duration | sha256（前缀/后缀） |
|---|---|---|---:|---:|---:|---|---|---:|---|
| mp3（NewJeans） | `/start id-06bc…` | 20062 / 20105 | `audio/mpeg` | 3,068,588 | 2.93 | `Ditto-NewJeans_(뉴진스)-NewJeans_ OMG.mp3` | `Duration: 03:05  Type: mp3` | 185 | `a28b4c93…877af0` |
| mp3（裴梨） | 回调 `play69ed…` | 20065 | `audio/mpeg` | 3,072,351 | 2.93 | `Ditto-裴梨-Ditto.mp3` | `Duration: 03:06  Type: mp3` | 186 | `44399ce9…8056e8` |
| mp3（裴梨） | `/start id-69ed…` ×2 | 20094 / 20095 | `audio/mpeg` | 3,072,351 | 2.93 | `Ditto-裴梨-Ditto.mp3` | 同上 | 186 | （未单独落盘；doc id 同 20065：`6149771827838200808`） |
| HQ（NewJeans） | 客户端 `fetch --quality hq`（`/start` + `hq06bc` 回调） | 20107(基础) → 20108 | `audio/mpeg` | 7,497,710 | 7.15 | `Ditto-NewJeans_뉴진스-HQ.mp3` | `Size: 7.15M  Br: 320k` | 185 | `bdfaaa52…03ee4` |
| HQ（裴梨） | 回调 `hq69ed` | 20090 | `audio/mpeg` | 7,559,703 | 7.21 | `Ditto-裴梨-HQ.mp3` | `Size: 7.21M  Br: 320k` | 186 | `18e85fa4…0153`（完整值见 §13） |
| FLAC（裴梨，首次） | 回调 `flac69ed` | 20070 | `audio/x-flac` | 24,323,002 | 23.20 | `Ditto-裴梨-HQ.flac` | `Size: 23.20M  Type: flac` | 0（flac 无时长属性；文本 03:06=186s） | `b6cbf4b2…0ca91` |
| FLAC（裴梨，复点） | 回调 `flac69ed` | 20091 | `audio/x-flac` | 24,323,002 | 23.20 | `Ditto-裴梨-HQ.flac` | 同上 | 0 | 与 20070 **同 sha256**（`b6cbf4b2…`） |
| Hi-Res（NewJeans） | 回调 `hires06bc` | 20089 | `audio/x-flac` | 38,881,286 | 37.08 | `Ditto-NewJeans (뉴진스).flac` | `Size: 37.08M  Br: 2000k  Type: flac` | 185 | `0b1c6cc8…21fc2` |

> 完整 sha256 见 §13（可按消息 id 对照）；文件名里的 `HQ` 出现在 flac 上（`Ditto-裴梨-HQ.flac`）是 bot 自己的命名，按实际保留；`local_path` 用 `<hash[:16]>-<quality>/` 分目录避免同名覆盖。

### 6.3 首次点 FLAC：自动 7 天无损体验

点 `SQ`（`flac69ed…`）于 20065 → 消息流：

| 时间 | id | 内容 |
|---|---|---|
| 07:52:58 | 20068 | `我们已收录大量高品质音乐，并会持续补充。开通无损会员后可收听 SQ、Hi-Res 等高品质版本。\n开通说明：https://t.me/VmoMusic/920` |
| 07:52:59 | 20069 | `你已获得 7 天无损会员体验，高品质收听功能已生效。` |
| 07:53:01 | 20070 | flac 音频（23.2MB，`Type: flac`） |

- 回调 answer 仍为 `{'message':'ok'}`（cb 往返 1.11s；音频在首条提示后约 3s、末条提示后约 2s 到达）。
- `/vip` 变化：`VIP 状态：未开通`（07:52:56，20067）→ `VIP 状态：已开通`、`到期时间：2027-01-04 07:52:59`（07:59:33，20078）。**首次点 flac 即自动开通体验**，无需积分/付费/确认。
- 复点 `flac`（08:01:49，20065 → 20091）：**不再发提示文本**，直接回 flac 音频（回调 1.11s，音频 0.09s 后已在收件箱）。`hires`/`hq`（在体验期内）也直接回音频，无提示文本。
- 体验到期（2027-01-04 07:52:59）后的行为未验证；无体验/VIP 时点 `Hi-Res`/`HQ` 是否被拦未验证（flac 首次会自动送体验，故不一定存在“无 VIP 被拦”的路径——**未验证**）。
- 积分：点 flac 前后 `/vip` 均 14（07:52:55 → 07:59:33），无扣分；hires/hq/flac 复点后 08:06:01 `/vip` 仍 15（与 08:00:36 一致），无扣分。

### 6.4 默认 mp3 是否需要 VIP / 扣积分

- 07:51–07:52（`VIP 状态：未开通`）两次取 mp3 成功（20062、20065），`/vip` 14→14 → **mp3 免费且不扣积分**。
- 音质回调（hq/hires/flac）均 0 积分（见上）。

---

## 7. 积分、频控与错误形态

### 7.1 积分（实测流水；消息 id 可在 §2/§13 对照）

| 时间 | 动作 | 观察点 | 积分 | 变化 |
|---|---|---|---:|---:|
| 11-25 05:46 | 历史 `/vip` | 20078 前史 19143 | 1 | — |
| 07:17:33 | 07:16 `/start` + 第 1 次 `ditto` | 20035 | 2 | +1（搜索奖励；/start 是否也奖未区分） |
| 07:19:00 | 手动 `签到`（“签到成功！积分 +10”） | 20043 | 12 | +10（手动，客户端不做） |
| 07:19:08 | 第 2 次 `ditto` | 07:47:14 /vip 20052 | 13 | +1 |
| 07:51:03 | 第 3 次 `ditto` | 20060 | 14 | +1 |
| 07:51:07 | `/start id-06bc…`（mp3） | 20064 | 14 | 0 |
| 07:52:46 | 回调 `play69ed`（mp3） | 20067 | 14 | 0 |
| 07:52:57 | 回调 `flac69ed`（体验+flac） | 20078 | 14 | 0 |
| 07:59:36 | `周杰伦` 搜索 | 20082 | 15 | +1 |
| 08:00:10 | `zzqqxx不存在歌曲987654321` 搜索（距上次 34s） | 20088 | 15 | **0** |
| 08:00:39–08:02:24 | `hires` + `hq` + `flac` 复点 + 2 连发 `/start` | 20097（08:06:01） | 15 | 0 |
| 08:06:02 / 08:13:55 | 两次 `ditto` 搜索 | 20110（08:15:10） | 17 | +2（每次 +1） |
| 08:16:17 | 基线 `/vip` | 20112 | 17 | — |
| 08:16:xx | 搜索 A（距上次搜索 ~3 分钟） | 20116 | 18 | **+1** |
| 08:16:xx+1.8s | 搜索 B（紧接 A） | 20120 | 18 | **0** |
| 08:17:xx | 搜索 C（等 65s 后） | 20124 | 19 | **+1** |

**结论**：

- **搜索从不扣积分**；搜索会 **+1**，但**有冷却**：间隔 1.8s → +0；间隔 34s → +0；间隔 65s → +1；间隔 131s → +1。冷却阈值在 **(34s, 65s]**，最可能是 **60 秒**（未做 60s 边界细测；也未能区分是“距上次搜索”还是“距上次奖励”）。
- **取歌（mp3，`/start` 或 `play` 回调）不扣积分**；**音质回调（hq/hires/flac）不扣积分**。全部实测 delta = 0。
- `/vip`、`/help` 不扣分（多次调用后积分只随搜索增加）。
- 签到 +10 存在（07:19 手动触发，文案“签到成功！积分 +10”）；**客户端不实现签到/收藏/我的/积分按钮**，也不调用任何付费/VIP 购买流程。
- “积分不足/扣积分”场景**从未出现**；积分用途（`积分商城`/开通无损会员）**未验证**；`/vip` 只有 `个人中心`（无积分规则说明）；`/help` 也无积分/频控/API 说明。
- 08:17:28 实测当前积分 **19**，`VIP 状态：已开通`，`到期时间：2027-01-04 07:52:59`（7 天无损体验）。积分随时可能因账号持有人/其他操作变化，插件应以 `account()` 实时值为准。

### 7.2 频控与限流（重要，实测踩坑）

1. **Telegram `messages.getHistory` 会被限流**：只读压测 40 次 `get_messages`、间隔 0.15s（~7 次/秒）→ 第 30 次单次阻塞 **16.27s**（Telethon 默认 `flood_sleep_threshold=60` 自动 sleep 后重试），其余偶发 0.5–1.1s。第一轮探针里以 ~5 次/秒轮询时也出现两次 ~25s 阻塞（表现为“回复明明 1 秒就到了，检测却延迟 24–25s”）。
   - 对策：客户端 `flood_sleep_threshold=5`（>5s 的限流抛给本模块记录并 sleep 重试）；**以事件推送为主**，兜底 `getHistory` 首轮 1.2s 后才开始、每 2.5s 最多一次；每次请求通常 0–2 次 `getHistory`（基线 1 次 + 少量兜底）。
   - 次要选项：`client.flood_sleep_threshold` 调大（如 60）可让 Telethon 自己睡，但会静默长阻塞、日志里看不到；不推荐用于交互式插件。
2. **发送/回调未见 Telegram `FLOOD_WAIT`**：2 连发 `/start`（0.15s 间隔）无异常；回调单次 1.1–1.8s；整轮 40+ 条消息未触发 `FloodWaitError`/`PeerFloodError`。
3. **bot 侧应用限流**：仅实测到同曲重复的英文提示 `Please do not request the same song repeatedly.`（见 §16）；中文“操作频繁/稍后再试/次数过多”等文案未观测；客户端 `RATE_LIMIT_RE` 同时覆盖中英文（含 `repeatedly` / `same song`）→ `MusicSourceRateLimit(retry_after≈10)`，以及 `Not found / Quality gate / Fail` 归类；其它分支真实文案**未实测**。
4. **连接层**：一次 CLI 运行出现 `Attempt 1 at connecting failed: TimeoutError`（Telethon 自动重试成功；`connection_retries=5`）；客户端对 `TimedOutError/ConnectionError/OSError` 也有重试（默认 3 次，退避 1s/2s/3s）。
5. **下载**：未触发限流；速度见 §7.3。

### 7.3 耗时实测（实测环境 → Telegram DC）

| 操作 | 典型耗时 |
|---|---|
| 搜索（发出 → 列表到达） | 0.3–2.0s（客户端 e2e 计时 0.61–1.07s；探针首轮 2.0s） |
| `/start id-…` → mp3 音频消息 | 0.36–1.03s（客户端 0.92s） |
| 回调 `play<hash>` answer | ~1.1s；音频在 answer 后 ~0.4s（或几乎同时） |
| 回调音质 answer | 1.11–1.79s；音频在 answer 后 0.07–0.4s 出现（hires 一次音频先于 answer 返回被收件箱捕获） |
| 首次 flac（提示+音频） | 回调起约 4s 收到音频（提示 07:52:58/59 → 音频 07:53:01） |
| 下载 3.07MB mp3 | ~2–4s（e2e 全程 7.6s 含搜索/取歌/下载/校验） |
| 下载 7.5MB HQ | 8.6–9s |
| 下载 23.2MB FLAC | 31.0–31.8s |
| 下载 38.9MB Hi-Res | 51.5s |
| 客户端整段（e2e：搜索+mp3+落盘+sha） | 7.6s（总）；搜索 1.07s，取歌 0.92s |

下载速率约 0.75–1.3 MB/s（实测出口）；**其他网络环境（如容器部署）的下载速率未测**。因此 flac/hires 在插件里应设较长 `download_timeout`（默认 180s 足够）并考虑用户体验（先发 mp3 再异步补无损，或限制并发放大）。

### 7.4 错误形态汇总

| 场景 | 真实行为 | 客户端处理 |
|---|---|---|
| 无效/过期 hash 的 `/start id-…` | **未测**（未编造 hash 去试，避免无效消息）；可能回欢迎语或文本错误 | `_classify_no_response`：欢迎语 → `MusicSourceNotFound`；未找到类文本 → `MusicSourceNotFound`；其它文本 → `MusicSourceProtocolError`；无回复 → `MusicSourceTimeout`（重试 1 次） |
| 搜索无结果 | **未观测**（模糊搜索总能出结果） | `NO_RESULT_RE` 命中 → 返回 `[]`（CLI 退出码 2） |
| 体验到期后再点 flac/hires | **未验证**（到期 2027-01-04） | 提示文本（开通/会员/积分）→ hint_grace 8s 无音频 → `MusicSourceQualityUnavailable` |
| 曲目无某音质按钮 | 裴梨版无 Hi-Res（实测按钮集合） | 点击前检查按钮 → `MusicSourceQualityUnavailable(available=[...])` |
| 同一首短时间重复 `/start` | 实测 `Please do not request the same song repeatedly.`（音质不可用后立刻退回 mp3 时触发） | `fetch()` 在 `MusicSourceQualityUnavailable` 时缓存刚收到的 base mp3（`_base_audio_cache`，300s）；退回 `mp3` 直接复用，不再重发 `/start`；漏缓存时 `RATE_LIMIT_RE` 会命中 `repeatedly` / `same song` → `MusicSourceRateLimit(retry_after=10)`（hint_grace 约 8s 后归类，不再等满 search_timeout） |
| 音频 mime 与请求不符 | 2026-12-29：点 SQ 拿到原 hash 的 `audio/mpeg`（与 base mp3 同字节）；真 FLAC 换了 hash 另发 | 收集全部新音频后 `_pick_quality_audio` 选择；仍不符则按实际容器降级（flac→mp3/hq 等），mime 无法识别才 `MusicSourceProtocolError` |
| 下载字节数不符/超时/为空 | 未观测（异常路径单测未做） | `.part` 清理 + 重试 2 次 → `MusicSourceDownloadError` |
| Telegram `FLOOD_WAIT` | `getHistory` 实测被限流；发送/回调未触发 | `_call_tg`：sleep(`seconds+1`) 重试最多 3 次；超限 → `MusicSourceRateLimit(retry_after)` |
| `PEER_FLOOD` | 未触发 | `MusicSourceRateLimit(retry_after=60)` |
| bot 文本限流 | 同曲重复英文 `Please do not request the same song repeatedly.` 已实测并纳入 `RATE_LIMIT_RE`；中文限流文案未触发 | `RATE_LIMIT_RE` → `MusicSourceRateLimit(retry_after=10)` |
| session 失效/不存在 | 未触发（session 正常） | `MusicSourceAuthError` / `MusicSourceConfigError` |
| 网络/连接 | 1 次瞬时 TimeoutError（Telethon 自愈） | `MusicSourceConnectionError`（重试 3 次后） |

---

## 8. 公开 HTTP API / 上游调研（如实记录）

目标：确认是否存在**不用 userbot** 的公开 API/上游（MusicFinder / VmomoVBot / VmoMusic / zpod 等）。

| 渠道 | 查询 | 结果 |
|---|---|---|
| GitHub Search API（仓库） | `q=VmomoVBot` | **total_count=0** |
| GitHub Search API（仓库） | `q=VmoMusic` | **0** |
| GitHub Search API（issue/PR） | `q=VmomoVBot OR VmoMusic` | **0** |
| GitHub Search API（仓库） | `q=zpod+music+telegram` | **0** |
| GitHub Search API（仓库） | `q=MusicFinder+telegram+bot` | 8 条，**全部无关**：`ALIILAPRO/MusicFinder`（浏览器扩展，通过 Telegram bot 搜歌，另一套）、`Medetw/…`、`mxkolosok/…`、`Medeeet/…`、`agntdev/musicfinder`、`denbutor/…`、`Akbarjon219/…`、`BrainyVampire/…`；无 Vmomo/MusicFinder(Let's Music) 对应物 |
| grep.app | `q=VmomoVBot` | HTTP 429（Vercel 人机校验），**未取得结果** |
| DuckDuckGo HTML | `q=VmomoVBot` | 人机验证码，**未取得结果** |
| Bing | `"VmomoVBot" OR "VmoMusic"` | 返回无关通用结果（引号未生效），**无有效命中** |
| `t.me/s/VmoMusic`（频道预览） | — | 抓取连接超时，**未取到**；`t.me/VmoMusic/920` HTTP 200 但静态 HTML 只有 embed 壳、无正文（JS 加载） |
| bot 自身文本 | `/start`、`/help`、`/vip`、音频/列表消息 | 仅 t.me 深链、频道/群链接、zpod 播放器广告；**无任何 HTTP API、webhook、token 或文档地址** |
| 音频下发 | 20047 文档 `dc_id=5` | 走 Telegram MTProto 文件（DC 5），不是 HTTP 直链 |

**结论**：**未找到**可绕过 userbot 的公开 HTTP API 或可复用上游；GitHub/issue 检索 0 命中，搜索引擎/频道预览受限未取得有效信息，bot 文本不暴露 API。唯一已实测可用通道 = 用用户 session 与 @VmomoVBot 私聊（本协议）。未做穷尽性证明（例如 TG 频道正文、私有仓库、闭源后端无法查）；`t.me/VmoMusic/920` 的开通说明正文未读到；zpod 播放器 / `@vmo_store` 是独立播放器产品，未发现与搜索/取歌 API 的关系，未深入。

---

## 9. 客户端 `music_source_client.py` 接口约定

### 9.1 依赖与文件需求

- **依赖**：Python 3.9+（实测 3.11.15 实跑通过；3.12.3 仅 `py_compile` 语法/编译检查）+ **telethon ≥ 1.42**（实测环境 1.44.0；用到的符号 `TelegramClient`、`events.NewMessage(incoming=True)`、`GetBotCallbackAnswerRequest`、`FloodWaitError/PeerFloodError/TimedOutError`、`download_media`、`remove_event_handler` 均为 Telethon 长期稳定 API；**1.42 未做运行时实测**，仅静态核对 1.44 签名）。不依赖 AstrBot/其他包。
- **文件**：`music_source_client.py` 单文件即可（位于仓库根；复制进插件目录或 `sys.path.insert`；仓库内插件 `main.py` 以包内相对导入 `from .music_source_client import ...` 使用）。
- **需要的外部资源**：
  1. **Telethon user session 文件**（SQLite，`.session`）：测试账号的 session 副本（**只允许一个进程打开同一个 session**）。
  2. **api_id / api_hash**：通过环境变量/参数传入（**不要写进代码/配置仓库/日志**）。
  3. **下载目录**：持久化目录（如 `./music_source_downloads` 或部署时指定的挂载卷，3MB–39MB/首）。
- **环境变量**（均可被构造参数覆盖）：`MUSIC_SOURCE_SESSION`（或 `TG_SESSION`）、`MUSIC_SOURCE_API_ID`（或 `TG_API_ID`）、`MUSIC_SOURCE_API_HASH`（或 `TG_API_HASH`）、`MUSIC_SOURCE_DOWNLOAD_DIR`（默认 `./music_source_downloads`）、`MUSIC_SOURCE_BOT`（默认 `VmomoVBot`）。
- **安全**：`api_hash`/`api_id` 不进 `repr`、不写日志、不进异常文本（异常只含操作名/长度/消息 id）；`session_path` 不在 `repr`；`raw` 字段里的 `close@<uid>`、`pageTo…@@<uid>`、`用户 ID：<uid>`、`Telegram ID  <uid>` 可用 `redact_text()/redact_obj()/Track.to_dict(redact=True)/AudioResult.to_dict(redact=True)` 脱敏（CLI/导出默认脱敏）。

### 9.2 生命周期与并发

```python
from music_source_client import MusicSourceClient, MusicSourceError, MusicSourceNotFound, MusicSourceRateLimit, MusicSourceQualityUnavailable, MusicSourceTimeout

# 插件加载时创建一次（同一 asyncio loop 内！）
client = MusicSourceClient(
    session_path=os.environ["MUSIC_SOURCE_SESSION"],   # 或省略，走环境变量
    download_dir=os.environ.get("MUSIC_SOURCE_DOWNLOAD_DIR", "./music_source_downloads"),
    timeout=25.0,
)
await client.connect()          # 可选；search/fetch/page/account 会懒连接
# ... 插件卸载时
await client.close()
```

> 独立脚本 / `sys.path` 场景用上面的绝对导入；作为 AstrBot 插件包（`main.py` 与客户端同目录）使用时改为 `from .music_source_client import ...`。

- **单例**：一个 AstrBot 进程只建一个 `MusicSourceClient`（内部 1 条 Telethon 连接 + 1 把 `asyncio.Lock`）；`search/page/fetch/account/resolve_and_fetch` 串行执行，多个用户并发调用会排队（单次约 1–3s，flac 下载另算）。**不要每次请求 new 一个 client**，也不要在多个进程/worker 里同时打开同一个 session 文件（SQLite 锁 + 更新分发 + 重复自动化消息；若多 worker，建议只在一个 worker 跑本 client，或做成独立 sidecar 服务）。
- **事件循环绑定**：Telethon 连接绑定创建时的 asyncio loop；必须在 AstrBot 运行中的 loop 里 `connect()`/调用方法。支持 `async with MusicSourceClient(...) as c:`（`__aenter__` → `connect()`，`__aexit__` → `close()`）。
- `connect()`/`close()` 幂等；`close()` 会等当前操作完成（持操作锁）再断开；`client.connected` 可查状态；未连接时调用 API 会自动 `connect()`。
- **session 拷贝注意**：先停掉所有持有原 session 的进程，再复制 `.session`（若同目录有 `-journal`/`-wal` 一并处理；最稳用 `sqlite3 old ".backup 'new.session'"`）；权限 `600`；不要提交到 git；不要在插件里做登录/验证码/2FA（session 失效让管理员更新文件）。

### 9.3 API 一览（**接口冻结**）

```python
class MusicSourceClient:
    def __init__(self, session_path=None, api_id=None, api_hash=None, download_dir=None, *,
                 timeout=25.0, download_timeout=180.0, bot_username=None,
                 response_retries=1, flood_max_retries=3, flood_sleep_threshold=5.0,
                 poll_interval=2.5, first_poll_delay=1.2, hint_grace=8.0,
                 device_model="MusicSourceAstrBot", system_version="1.0", app_version="1.0")

    async def connect(self) -> MusicSourceClient
    async def close(self) -> None
    async def search(self, query: str, *, timeout=None, retries=None) -> list[Track]
    async def page(self, direction: int = 1, *, timeout=None, retries=None) -> list[Track]
    def page_available(self, direction: int = 1) -> bool
    async def fetch(self, track_hash: str, quality: str = "mp3", dest_dir=None, *,
                    timeout=None, download=True, track: Track | None = None,
                    retries=None) -> AudioResult
    async def fetch_existing(self, track_hash: str, quality: str = "mp3", *,
                             source_message_id: int, base_message_id: int | None = None,
                             dest_dir=None, timeout=None, download=True,
                             track: Track | None = None) -> AudioResult   # 二期：不重发 /start
    async def get_lyrics(self, track_hash: str = "", *, source_message_id: int,
                         timeout: float = 12.0) -> dict                    # 二期：📖 歌词
    async def get_lyric_file(self, track_hash: str = "", *, source_message_id: int,
                             dest_dir=None, timeout: float = 15.0) -> dict  # 二期：📄 完整 .lrc
    async def resolve_and_fetch(self, query: str, *, index=1, quality="mp3",
                                dest_dir=None, timeout=None, download=True) -> AudioResult
    async def account(self, *, timeout=None) -> dict
    @property
    def connected(self) -> bool
```

- `track_hash`：32 位 hex / `id-<hash>` / `play<hash>` / `t.me/VmomoVBot?start=id-<hash>` 链接均可（`normalize_hash`）。
- `bot_username`：目标 bot，默认取 `MUSIC_SOURCE_BOT`，否则 `VmomoVBot`（真实后端）；`device_model`/`system_version`/`app_version` 仅用于 Telethon 设备展示，无敏感内容。
- `quality`：`mp3`（默认）| `hq` | `hires` | `flac`；别名 `sq`→`flac`、`hi-res`→`hires`、`high`→`hq`（`normalize_quality`）。
- `page(direction=±1)`：翻当前搜索结果页（需先 `search()` 成功；`+1` 下一页、`-1` 上一页），成功返回新一页 `Track` 并更新 `last_search`；已是边界抛 `MusicSourcePageBoundary`；`page_available(±1)` 用于列表文案判断是否显示翻页按钮（见 §16）。
- `dest_dir`：覆盖本次下载目录；实际落盘 `dest_dir/<hash[:16]>-<quality>/<sanitized 原文件名>`（同名覆盖是幂等的；`os.replace` 原子落盘；失败/超时清理 `*.part`）。`download=False` 时 `local_path=None`、`sha256=None`，不写盘。
- `search()` 无结果返回 `[]`（CLI 退出码 2）；`resolve_and_fetch()` 无结果/越界抛 `MusicSourceNotFound`。
- `account()`：发一条 `/vip`，返回 `{'user_id','vip','vip_expires','points','language','raw','message_id','elapsed_s'}`（`user_id` 字段与 `raw` 含原始 uid，输出/入库前请用 `redact_obj(obj, uid)` 脱敏为 `<USER_ID>`）。**每次调用会在聊天里发一条 `/vip`**，不要高频轮询；积分/会员状态建议缓存 ≥60s。
- `client.last_search`：最近一次搜索的 `{query,message_id,page,tracks,raw,text,buttons,sent_message_id,elapsed_s,first_reply_s,...}`（调试/审计；含原始按钮，输出前脱敏；翻页还会更新 `page`/`tracks`/`buttons`/`page_elapsed_s`）。
- **二期（2026-12-29 晚）**：`fetch_existing` / `get_lyrics` / `get_lyric_file` 见 §17.7；`AudioResult.available_qualities`（仅 `hires`/`hq`/`flac` 子集，按 Hi-Res→HQ→SQ 顺序，不含 mp3）与 `AudioResult.base_message_id`（原始 mp3 消息 id）；`fetch()` 也会填这两个字段。纯函数 `parse_available_qualities(msg_or_data)` 与 `extract_lyrics_body(raw_text)` 供解析/测试。

数据类（字段名稳定）：

```python
@dataclass
class Track:
    index: int            # 1..10
    title: str
    artist: str
    hash: str             # 32 hex
    raw_link: str         # https://t.me/VmomoVBot?start=id-<hash>
    query: str = ""
    page: int = 1
    message_id: int | None = None
    raw: dict = {}        # 当前仅空/调试信息
    # .to_dict(redact=True)

@dataclass
class AudioResult:
    title: str
    artist: str
    duration: int | None          # 秒；flac 用文本 "Duration: mm:ss" 回退（文档 duration=0）
    quality: str                  # 请求的音质 mp3|hq|hires|flac
    mime: str                     # audio/mpeg | audio/x-flac | ...
    size: int                     # 字节（=落盘大小）
    local_path: str | None        # 绝对路径（download=False 为 None）
    file_name: str | None         # bot 原始文件名
    raw: dict = {}                # message(raw_text/buttons/doc), parsed_text, detected_quality,
                                  # request(模式/回调 answer/耗时/提示文本), download(local_path/sha256)
    sha256: str | None = None
    album: str | None = None
    type_label: str | None = None      # "mp3"/"flac"…；HQ 无 Type，看 bitrate_label
    bitrate_label: str | None = None   # "320k"/"2000k"
    detected_quality: str | None = None # mp3/hq/flac/hires（由 mime+Br+文件名推断，仅记录）
    track_hash: str = ""
    message_id: int | None = None
    track: Track | None = None
    available_qualities: list[str] = []   # 二期：源音频消息按钮可用档位（hires/hq/flac 子集）
    base_message_id: int | None = None    # 二期：原始 mp3 base 消息 id（切回 MP3 / 切换锚点）
    # .to_dict(redact=True)
```

异常（全部继承 `MusicSourceError`）：

| 异常 | 触发 | 插件建议文案/动作 |
|---|---|---|
| `MusicSourceConfigError` | 缺 session 路径/文件不存在/缺 api 凭据/query 非法/quality 非法/hash 非法 | 管理员配置错误；提示联系管理员 |
| `MusicSourceAuthError` | session 未登录/失效 | 管理员更新 session |
| `MusicSourceConnectionError` | 连接/网络重试耗尽 | 稍后重试 |
| `MusicSourceTimeout` | 等回复超时（已重试 1 次） | 稍后重试 |
| `MusicSourceRateLimit` | Telegram FLOOD_WAIT/PEER_FLOOD 或 bot 限流文本（含同曲重复提示）；`.retry_after` 秒 | “操作频繁，请 N 秒后再试” |
| `MusicSourceNotFound` | 搜索无结果、越界、`/start` 回欢迎语、未找到/失效文本 | “没找到这首歌” |
| `MusicSourceQualityUnavailable` | 曲目无该音质按钮（`.available`）或 bot 提示会员/积分门槛 | “该曲目没有 Hi-Res/需要无损会员” |
| `MusicSourcePageBoundary` | 翻页时已到第一页/最后一页（无对应 `Next`/`Prev` 按钮） | 提示“已经是第一页/最后一页” |
| `MusicSourceProtocolError` | bot 回复形态不符合预期（非预期文本/mime 不符） | 记录日志并提示重试 |
| `MusicSourceDownloadError` | 下载超时/大小不符/空文件/写盘失败（已重试 2 次） | 提示重试；检查磁盘 |

### 9.4 CLI（用于验收/排障；凭据只从 env/参数）

```bash
export MUSIC_SOURCE_SESSION="$HOME/user.session"      # 或 TG_SESSION
export MUSIC_SOURCE_API_ID=...                        # 或 TG_API_ID
export MUSIC_SOURCE_API_HASH=...                      # 或 TG_API_HASH
PY=python3

$PY music_source_client.py search "ditto"
$PY music_source_client.py fetch 06bc905fc08db4843af835eecb1957ba --quality mp3 --out ./downloads
$PY music_source_client.py fetch 06bc905fc08db4843af835eecb1957ba --quality hq  --out ./downloads --json
$PY music_source_client.py e2e "ditto" --out ./downloads --evidence-dir ./out
$PY music_source_client.py account
```

- 在已安装 Telethon 的 Python 环境运行（容器内同理）。
- CLI `--json` 输出默认脱敏（`<USER_ID>`）；`e2e --evidence-dir <dir>` 在 `<dir>` 写 `e2e-<时间>.json`（脱敏）。退出码：0 成功；1 异常（stderr/JSON 带 `error` 类型）；2 搜索无结果。
- `search` 人类可读输出每行：`序号. 标题 — 歌手  [hash]  link`；`fetch` 输出标题/歌手/时长/音质/MIME/大小/文件名/本地路径/SHA256/消息 id/耗时。

### 9.5 AstrBot 插件集成伪代码

```python
# AstrBot 插件示意（仓库内 main.py 为完整实现）
import os
from .music_source_client import MusicSourceClient, MusicSourceError, MusicSourceNotFound, MusicSourceQualityUnavailable

class MusicSourcePlugin(Star):
    async def initialize(self):
        self.music = MusicSourceClient(
            session_path=os.environ["MUSIC_SOURCE_SESSION"],
            download_dir=os.environ.get("MUSIC_SOURCE_DOWNLOAD_DIR", "./music_source_downloads"),
        )
        await self.music.connect()

    async def terminate(self):
        await self.music.close()

    @filter.command("music", alias={"点歌"})
    async def on_song(self, event, query: str = ""):
        # 1) 搜索（可选：先列出候选让用户选，再用 Track.hash fetch）
        tracks = await self.music.search(query)
        if not tracks:
            yield event.plain_result("没搜到相关歌曲，换个关键词试试～")
            return
        if len(tracks) > 1:
            # 把候选发回用户（Track.index/title/artist/hash）；用户选序号后 fetch
            ...
        # 2) 取 mp3（默认；无损需 VIP/体验，见 §6）
        try:
            audio = await self.music.fetch(tracks[0].hash, quality="mp3", dest_dir=..., track=tracks[0])
        except MusicSourceQualityUnavailable as e:
            yield event.plain_result(f"该音质不可用：{e}"); return
        except MusicSourceError as e:
            yield event.plain_result(f"取歌失败：{e}"); return
        # 3) 用 AstrBot 平台适配器把 audio.local_path（或 file_name）作为音频/文件发给用户
        #    发送前可按需用 audio.title/artist/duration 做文案；file_name 为 bot 原始文件名。
```

要点：

- 用 `resolve_and_fetch(query, index=1, quality="mp3", dest_dir=...)` 可一步完成（返回 `AudioResult.track`）。
- **flac/hires 前先确认按钮**：`fetch(..., quality="hires")` 在无按钮时抛 `MusicSourceQualityUnavailable`（`available` 列表）；插件可先用 `fetch(..., quality="mp3")` 或 `search` 后提示，或直接 try/except 降级到 `mp3`/`hq`。
- **下载慢**：flac 23MB/31s、hires 39MB/52s（实测）；插件应异步执行/给用户进度提示；避免短超时（默认 `download_timeout=180`）。
- **积分/账户**：`await client.account()` 可读当前积分/VIP（每次发一条 `/vip`）；不要每次点歌都查，缓存或按需。
- 翻页用 `client.page(±1)`（§16），不要手动拼回调 data；**不要**调用：签到、收藏、`/player`、zpod、广告按钮；`search()` 拒绝 `/` 开头的 query。
- **聊天噪音**：每次取歌会向该账号与 @VmomoVBot 的真实私聊发一条 `/start id-…` + bot 回一条音频（音质请求多一条基础 mp3 + 一条目标音频）。账号持有人用手机也能看到；这是 userbot 方案的固有限制（bot-to-bot 被禁，见 §11）。

---

## 10. 推荐调用流程

### 10.1 单曲点播（最短路径）

```
search(query)                     # 1 条出站 + 1 条列表；0.3–2s
  ├─ 0 条 → MusicSourceNotFound / 提示
  └─ 选 track[i]
fetch(track.hash, "mp3")          # 1 条 /start id-… + 1 条音频；0.4–1s；下载 ~2–4s
  → AudioResult(local_path, sha256, title, artist, duration, size, file_name, ...)
```

### 10.2 无损/高品质

```
fetch(track.hash, "flac"|"hq"|"hires")
  ├─ 发 /start id-<hash> → 基础 mp3 音频消息（只拿按钮，不下载）
  ├─ 检查按钮 <q><hash>；没有 → MusicSourceQualityUnavailable(available)
  ├─ 回调 <q><hash>（GetBotCallbackAnswerRequest, msg_id=基础音频消息id）
  ├─ 等新音频（按钮含同 hash）；首次 flac 可能先来 2 条提示文本，hint_grace=8s 内等到音频
  └─ 校验 mime 家族 → 下载（.part → 校验 size → os.replace → sha256）
```

### 10.3 直接给 hash（已知 hash，如缓存/用户提供）

```
fetch(hash, quality, dest_dir)    # 不依赖搜索结果消息；/start 幂等可重试
```

### 10.4 对账/健康检查

```
account() → {'points': 19, 'vip': '已开通', 'vip_expires': '2027-01-04 07:52:59', ...}
```
（每次 `/vip` 会出现在聊天里；不要做成心跳轮询。）

---

## 11. 已知限制与风险

1. **bot-to-bot 被 Telegram 硬禁**：前端 bot 无法直接私聊 @VmomoVBot（`USER_BOT_TO_BOT_DISABLED`）；inline 模式禁用。因此插件侧**必须**保留一个用户 session（测试账号或专用账号）做 userbot 取歌；前端 bot 只能负责用户侧交互。若用日常账号 session，自动化消息会出现在该账号与 bot 的真实私聊中（且手机可见）。
2. **session 独占/并发**：同一 `.session` 文件同一时刻只应有一个 Telethon 进程；多进程会 SQLite 锁/更新分发错乱/重复消息。多 worker 需单 worker 或 sidecar。聊天状态（如“下一个动作”）是共享的，本客户端靠 `asyncio.Lock` 串行 + 内容关联隔离，但**无法隔离手动操作**。
3. **手动操作干扰（残余风险）**：bot 回复不带 reply_to，关联靠“新消息 + 内容特征”。若账号持有人此刻手动搜**同一 query**，我们可能把那条列表当成本次结果（结果本身相同，影响小）；若手动点**同一 hash** 的 `play`/音质，可能被当成本次回复（音频同 hash，影响小）。不同 query/不同 hash 不会误抓（页脚回显/按钮 hash 校验）。**极端情况**：手动 `/start` 其他 hash 的音频若碰巧在等待窗口且按钮含的是别的 hash → 被忽略。
4. **重复音频/消息噪音**：超时重试会重发 `/start`/回调，聊天里可能多出 1 条音频；2 连发会各回一条；同一曲多次 fetch 每次都新发。客户端只取第一条并落盘覆盖；历史残留不自动删除（未实现清理）。
5. **会员/体验到期**：7 天体验到 `2027-01-04 07:52:59`；到期后 flac/hires/hq 行为、是否需要积分/付费、错误文案均**未验证**；客户端会按提示文本→`MusicSourceQualityUnavailable`，但 grace/文案未实测。若体验到期，插件可自动降级 mp3。
6. **按钮可用性随曲目变化**：Hi-Res 并非全曲目都有；未穷举。客户端按基础音频消息上的按钮判断；旧音频消息（历史）按钮可能仍可点（未测过期/失效）。
7. **`/artist` 与 `/vmo` 群组未接入**：`/artist`（`/help` 提及）与群组 `/vmo` 模式未测试、未接入；翻页已实现（`client.page(±1)`，见 §4.2/§16）。
8. **无结果/无效 hash 的错误形态未验证**：模糊搜索使“无结果”难触发；未拿无效 hash 做破坏性测试（避免无意义消息）。客户端有兜底分类，但真实文案未核对。
9. **Telegram 风控/账号安全**：批量/高频私聊 bot、被举报、异常登录都可能触发 `PEER_FLOOD`/限制/封号；本客户端已限速串行、低频轮询、FloodWait 退避，但**不保证**账号安全；建议控制调用量（教学/演示场景 ≤ 每用户每分钟 1–2 次；不要循环刷歌）。若被要求验证/风控，立即停用并人工处理。
10. **版权/ToS**：@VmomoVBot 提供的是第三方音乐资源（含广告/博彩推广），下载/转发受版权与 Telegram ToS 约束；插件应仅用于个人合理使用，不要公开分发/二次分发音频；不要点击广告/付费。本客户端与文档不构成对资源合法性的背书。
11. **`/vip`/`account()` 的 uid 与按钮 data**：`close@<uid>`、`pageTo…@@<uid>`、`用户 ID：<uid>`、`Telegram ID  <uid>` 出现在原文/按钮中；脱敏工具已覆盖这些模式，但**不要**把 `.raw` 原样公开/入库；日志用 `logging` 且不打印 raw（客户端日志只含 bot 用户名、消息 id、耗时、错误类型）。
12. **下载/磁盘**：flac 23MB、hires 39MB；下载目录需持久卷与清理策略（当前无自动淘汰）；同名覆盖幂等；`*.part` 失败自动清理，异常断电可能残留 `.part`（启动时可自行清理 `*.part`）。
13. **Telethon 版本差异**：实测环境 1.44.0；部署环境 Telethon 1.42 未运行时验证（API 稳定，已静态核对）；若 1.42 有行为差异（如 `events.NewMessage`/`download_media`），以实测为准并反馈。Python 3.12 仅编译检查未实跑（3.11 实跑通过；无 3.12 专属语法）。
14. **web 调研受限**：DDG 验证码、Bing 无关、t.me/s 超时、grep.app 429 → “无公开 API”的结论基于 GitHub API（0 命中）与 bot 文本/行为，不是穷尽性证明；`t.me/VmoMusic/920` 开通说明正文未读到。
15. **历史 20046 异常**：见 5.4，未复现/未定论；客户端不依赖裸 `/start`，不受影响。

---

## 12. 未验证项清单

- [ ] 无效/过期 hash 发 `/start id-…` 的真实回复（欢迎语？错误文本？无回复？）
- [ ] 真正“搜索无结果”的回复文本（模糊搜索太强，未触发）
- [ ] bot 文本限流（“操作频繁/稍后再试”等）真实文案与阈值；高频（>2 连发、>5 次/分）行为
- [ ] `FLOOD_WAIT` on `send_message`/回调的触发阈值与 `PEER_FLOOD` 表现
- [ ] 体验到期（2027-01-04 07:52:59 后）flac/hires/hq 行为、积分门槛、错误文案
- [ ] 无体验/VIP 时 `Hi-Res`/`HQ` 是否被拦（首次 flac 自动送体验，未走纯无 VIP 的 hires/hq 路径）
- [ ] 积分用途/扣除场景（积分商城、开通会员）、每日搜索奖励上限/冷却精确值（仅知 35–65s 窗口，疑似 60s）
- [ ] 其他曲目的按钮集合（是否都有 HQ/SQ、何时有 Hi-Res）、按钮/结果消息过期时间
- [ ] `/artist`、`/vmo` 群组、`/vip` 内按钮（切换语言/账号转移/收藏/积分/签到/我的）——**未使用**
- [ ] “收藏”按钮（`favorite<hash>`）——仍未点；歌词 `lyric` / 隐藏歌词 `hiddenlyric` / 完整歌词 `lyricfile` 已实测（见 §17）
- [x] 无歌词曲目：线上 18:24 实测 Candy Bounce 点 📖 后 body_len=0，插件输出「（未获取到歌词内容）」且不追加截断标记；其它纯音乐/源异常形态未测；歌词在会员到期后的行为未测
- [ ] 旧音频消息上的按钮长期有效性（超时/过期后点 `📖`/`📄`/`HQ` 是否仍可用；仅验证同一会话数分钟内有效）
- [ ] Telethon 1.42 运行时、Python 3.12 运行时（仅编译检查）、容器/其他网络环境下下载速度
- [ ] 多进程共享 session 的具体失败形态（仅按 Telethon/SQLite 常识规避，未实测）
- [ ] `t.me/VmoMusic/920` 正文、频道/群内是否有公开 API 说明（抓取受限）
- [ ] zpod 播放器 / `@vmo_store` 是否提供任何 API（未深入；与搜索/取歌无直接证据）

---

## 13. 实测样本 sha256（按消息 id）

以下为实测下载文件的完整 SHA-256（`sha256sum` / `shasum -a 256` 可对下载文件复核；同一文件重复下载结果一致，如 20070/20091、20062/20105）：

```
a28b4c937ac2a42cb56d97150207ed81d7e6c37309b105e41cb591e481877af0  # 20062 / 20105  Ditto-NewJeans_(뉴진스)-NewJeans_ OMG.mp3 (3,068,588 B)
bdfaaa52dcaa789e1efaafa76dfce056fdc96a53afd615575c50bc84fa603ee4  # 20108  Ditto-NewJeans_뉴진스-HQ.mp3 (7,497,710 B；基础音频 20107)
44399ce99bc8583993ddf17f47d87605222ae34e849a1561dce4a987bb8056e8  # 20065  Ditto-裴梨-Ditto.mp3 (3,072,351 B；回调 play69ed)
b6cbf4b20b30b3a9aca75f0b20d45720cafea6fcfb1aeb600660a6a755a0ca91  # 20070 / 20091  Ditto-裴梨-HQ.flac (24,323,002 B；首次/复点)
0b1c6cc8f2835d7e15bfe1ffdd53e0393a3e1ce25fc925378cf27f3a4ca21fc2  # 20089  Ditto-NewJeans (뉴진스).flac (38,881,286 B；Hi-Res)
18e85fa4e91977a2ce09011bcdcd28d2afa7ce90c1397fbd5f903df8ae250153  # 20090  Ditto-裴梨-HQ.mp3 (7,559,703 B；回调 hq69ed)
```

补充说明：

- 20094/20095（裴梨 mp3，`/start id-69ed…` 两次）与 20065 同 doc id `6149771827838200808`，未单独落盘校验。
- 20070 首次 FLAC 前有提示文本 20068/20069；20091 为复点，无提示文本。
- 20047（历史裸 `/start` 后音频，hash `06bc…`）未单独落盘校验。
- 多专辑 / 伪 FLAC（2026-12-29）样本：真 FLAC 74,673,750 B、21,882,981 B；伪 FLAC 8,006,102 B（sha256 前缀 `faa6a409ecd19f26…`，与原 base mp3 相同）。

---

## 14. 复现命令

```bash
# 在仓库根目录；先准备测试账号的 Telethon session 与 api_id/api_hash
export MUSIC_SOURCE_SESSION="$HOME/user.session"   # 或 TG_SESSION
export MUSIC_SOURCE_API_ID=...                     # 或 TG_API_ID
export MUSIC_SOURCE_API_HASH=...                   # 或 TG_API_HASH
PY=python3

# 1) 编译/自检（不联网）
$PY -m py_compile music_source_client.py

# 2) 真实 e2e（会向账号与 @VmomoVBot 的私聊发 1 搜索 + 1 /start；约 8s）
$PY music_source_client.py e2e "ditto" --out ./downloads --evidence-dir ./out

# 3) 取 HQ（会发 1 次 /start 拿基础音频 + 1 次回调；约 15s 含 7.5MB 下载）
$PY music_source_client.py fetch 06bc905fc08db4843af835eecb1957ba --quality hq --out ./downloads

# 4) 账户（1 条 /vip）
$PY music_source_client.py account
```

**结果可复核**：`e2e` 导出的 JSON 中 `audio.sha256`、`size` 与下载文件一致（完整值见 §13）；消息 id 与正文可在 Telegram 客户端对照。所有测试都在测试账号与 @VmomoVBot 的真实私聊中进行，会留下真实的出站 `/start` 与 bot 回复消息。

---

## 15. 给插件/二次开发者的 5 句话

1. `async with MusicSourceClient(session_path, download_dir=...)` → `tracks = await client.search(q)` → `audio = await client.fetch(tracks[i].hash, "mp3")` → 发送 `audio.local_path`；接口已冻结（见 §9）。
2. 搜索不扣分、播放与音质不扣分；搜索有约 60s 冷却的 +1 奖励；实测时 19 分、VIP 已开通（7 天体验至 2027-01-04 07:52:59）；状态会变，以 `account()` 为准。
3. 首次 flac 会自动开 7 天体验并先发 2 条提示文本；客户端已处理（hint_grace 8s），不会把提示当失败；体验到期路径未验证，插件请 try/except 降级 mp3。
4. 不要高频轮询/批量刷：`getHistory` 限流实测 16–25s 阻塞；客户端已改为事件+低频兜底，串行取歌；下载 flac/hires 慢（31s/52s），插件要异步/给进度。
5. 公开 HTTP API 未找到；唯一通道是 userbot 私聊；session 必须独占、脱敏、不要提交；bot-to-bot 被 Telegram 禁止，前端 bot 只能负责用户侧交互。

## 16. 2026-12-29 补测：翻页 / 同曲重复请求限流 / 音质回退

- **翻页（已实现）**：`client.page(1)` / `client.page(-1)`；`client.page_available(±1)` 判断当前页是否还有下一页/上一页。步骤：取 `last_search["message_id"]` 原消息 → 在按钮快照里找 `pageTo<target>@@`（文字兜底 `Next`/`Prev`）→ `GetBotCallbackAnswerRequest(msg_id, data)` → 轮询 `get_messages(ids=[msg_id])` 直到页脚 `Page : target` 且 query 回显一致（另留新发消息兜底）→ `parse_search_message()` 解析并更新 `last_search`；无按钮抛 `MusicSourcePageBoundary`。
  - 实测：第 1 页 → 第 2 页 → 回第 1 页成功（约 1–3s）；第 2 页标题/曲目与第 1 页不同；再次 `prev` 抛「已经是第一页了」。
  - 翻页只改结果列表；**音质按钮仍在选歌后的音频消息上**，与页码无关；翻页后选歌用新页的 `hash` 即可。
  - 第 2 页按钮示例：`Prev`=`pageTo1@@<数字>@@<uid>`、`Next`=`pageTo3@@<数字>@@<uid>`（`<数字>` 为每次不同的分页令牌；`<uid>` 为测试账号 uid）。
- **同曲重复限流**：同一 hash 的 `/start` 若紧跟在一次 `/start` 后（如音质按钮缺失、插件立刻退回 mp3），bot 会回 `Please do not request the same song repeatedly.`（2026-12-29 06:40:53 实测；此前 08:01 的 2 连发 *同一 hash* 又都能回音频，触发条件未完全确定，但与播放后立刻重复请求有关）。客户端现在在 `MusicSourceQualityUnavailable` 时缓存 base mp3，插件退回 mp3 复用缓存，实测不再触发；即使漏缓存，`RATE_LIMIT_RE` 已纳入 `repeatedly` / `same song`，会归类为 `MusicSourceRateLimit`（约 8s hint_grace 后，而非等满超时按协议异常处理）。
- **音质由用户选**：bot 侧音质是音频消息按钮（`HQ`/`SQ`/`Hi-Res`）；选歌时指定音质（如回复 `1 hq` / `1 flac`，或命令带 `--flac`）时，后台 `/start` 拿 base 音频后点对应音质按钮；**发完后的换音质**则直接在当前源音频消息上点按钮（不重发 `/start`，见 §17.6）。缺少按钮时降级 mp3 并提示可选档位。
- **多专辑版本 / 伪 FLAC（2026-12-29 07:04 实测）**：Peaches 点 SQ 后 bot 连回 3 条，2 条真 FLAC 的 hash 变了、原 hash 那条是原 mp3 重标 `Type: flac`。旧逻辑按 hash 选到伪 FLAC 后因 mime 校验失败报「异常内容」。现 `_collect_more` + `_pick_quality_audio` 选真 FLAC（体积最小者），插件提示所选专辑版本（如「Justice (中国豪华特别版)」20.87M）；只有伪 FLAC 时按 mp3 发送并提示。

---

## 17. 2026-12-29 晚补测：歌词（📖）/ 完整 lrc（📄）/ 音质切换（二期）

> 实测方式：短暂停 AstrBot 释放 userbot session，用一次性 session 拷贝在 `astrbot` 镜像里跑探针（`lyric_probe2/3/4/5` 与插件真实链路 `plugin_probe6`）；只对 @VmomoVBot 发真实消息，未点广告/签到/付费。消息 id 为测试账号与 bot 私聊的真实 id（该时段 428–467）。

### 17.1 歌词按钮 `📖`（`lyric<hash>`）：原地编辑音频消息

- 在**任一音频消息**（mp3 / hq / flac / hires）上点 `📖`（`lyric<hash>`，callback answer `{'message':'ok'}`，`alert=False`）→ bot **原地编辑**该音频消息（**id 不变**、`edit_date` 更新；不新发消息）：
  - 文本 = `base caption + "\n\n" + 歌词节选 + "\n\n" + 源端下载提示`；提示实测有两种措辞：`点击下方 📄 图标可下载歌词文件。`（常规，如 我会等/晴天）与 `完整歌词较长，请点击 📄 下载歌词文件。`（长歌词，如 Magnetic — ILLIT；2026-12-30 用户反馈实测：旧版提取只剥离前者，导致后者泄漏进聊天歌词）。
  - 按钮：`📖` 被替换为 `📘 hiddenlyric<hash>` + `📄 lyricfile<hash>`；`🗑 close`、`🤍 favorite` 与音质按钮（`Hi-Res`/`HQ`/`SQ`）保留。
- 生效时间：点击后 ≤3s 可见编辑（探针在 3.1s 轮询时已看到新文本）；多次/不同曲目实测一致（我会等、晴天）。
- 注意：编辑后的 caption 会包含**字面 HTML 标签**（如 `<b>词：周杰伦</b>`）；Telethon `raw_text` 所见即如此，插件展示时应去掉 `</?b>` 等标签。base caption 与歌词之间用 `\n\n` 分隔。

### 17.2 歌词节选与截断

- bot 聊天内歌词是**节选**（不是完整歌词）：
  - 我会等（承桓，hash `0819af03…`）：body **204 字**（自然收尾「美梦会提前到达」）；完整 `.lrc` 正文 677 字 → 聊天版只是部分；
  - 晴天（周杰伦，hash `528ebf4c…`）：body **651 字**，末行被截断在「…但故事的最后你好像还是说了**拜**」（完整应为「拜拜」）；body 含 8 个字面 `<b>…</b>` 标签（词/曲/合声/合声编写）。
- **bot 不追加任何截断标记**；`===后续歌词已截断===` 是**插件层**固定追加的提示（本项目约定），排版为歌词正文后依次：空行、`===后续歌词已截断===`、空行、`📄 回复「lrc」下载完整歌词文件（.lrc）`（`build_lyric_text`）；无歌词（源未返回/纯音乐）时插件输出「（未获取到歌词内容）」且不追加截断标记。
- 提取规则（`extract_lyrics_body`）：先从尾部连续剥离源端下载提示行及其前后空行（`_LYRIC_HINT_LINE_RE`：含 `📄` + 歌词文件/完整歌词/歌词/lyric/lrc 的行，或「点击下方 / 完整歌词较长 / 歌词较长」+ 下载/获取 的行；可连续多行、顺序不限）→ 取首个 `\n\n` 之后 → 去 `<b>/<i>/<u>/<strong>/<em>` 等字面标签 → strip；base caption（无空行）返回 `""`。正文里的标题/制作信息行（如 `晴天 - 周杰伦 (Jay Chou)`）保留；正文末行只含「歌词」字样但无 `📄`/下载语义时不会被误删。

### 17.3 完整歌词文件 `📄`（`lyricfile<hash>`）

- 仅在歌词已加载（消息被 📖 编辑后）时出现；在**该音频消息**上点 `📄`（`lyricfile<hash>`，answer `ok`）→ bot **新发**一条 document 消息（id > 音频消息；不是编辑）：
  - `mime` 字段为空（Telethon `document.mime_type=''`）；无按钮；
  - 文件名：`我会等-承桓.lrc` / `晴天-周杰伦.lrc`；size 2,352 B（我会等）/ 2,485 B（晴天）；
  - caption：`<歌名> - <歌手> 歌词\n\n播放器官网: zpod.net`；
  - 下载后为 UTF-8 LRC 文本（我会等 55 行 / 2,352 B；`[00:00.00] 作词 : 路夕月` … `[03:08.85]总有一天 会预先到达`；末尾无换行）。LRC 与聊天歌词可能来自不同歌词版本（措辞不同，见 17.2），以 `.lrc` 为准。
- 点击 `📄` 不需要再次点 `📖`；但若消息处于 base 状态（无 `📄`），客户端 `get_lyric_file` 会先自动点 `📖` 再点 `📄`。
- 实测（插件链路）：点 `📄` 后约 0.3–1s 收到 `.lrc` 消息并下载成功（2,352 B）；随后用 `File` 组件发回用户（QQ 文件消息 / TG document）。

### 17.4 隐藏歌词 `📘`（`hiddenlyric<hash>`）

- 歌词已加载后点 `📘` → bot 再次**原地编辑**该消息：caption 恢复为 base（仅元数据），按钮恢复为 `📖` + 音质按钮（`📘`/`📄` 消失）。即 `📘` 是「收起/隐藏歌词」开关（实测 我会等 445：编辑后 294 字 → 点 📘 后回到 69 字 base）。插件二期未暴露该按钮；需要时可再点 `📖` 重新加载。

### 17.5 音频消息按钮（含歌词后）

- base/任一音质音频消息：`🗑 close@<uid>`、`📖 lyric<hash>`、`🤍 favorite<hash>`、按曲目可用的 `Hi-Res hires<hash>`、`HQ hq<hash>`、`SQ flac<hash>`。
- 点 `📖` 后：`📖` 变为 `📘 hiddenlyric<hash>` + `📄 lyricfile<hash>`（音质按钮保留）。
- 点音质按钮**不会**编辑原消息，而是**新发**一条对应音质的音频消息（新消息按钮仍带 `lyric/favorite/音质` 同 hash，可继续点歌词或再切音质）；`📖` 只作用于被点的那条消息。
- 实测按钮集合：我会等（承桓）只有 `HQ`/`SQ`（无 Hi-Res）；晴天（周杰伦）有 `Hi-Res`/`HQ`/`SQ`。

### 17.6 音质切换：在已有音频消息上直接点（不重发 `/start`）

- 在**当前/已有音频消息**上直接点 `HQ`/`SQ`/`Hi-Res` → callback `ok` → bot 新发一条对应音质音频消息（约 1–2s 收到消息；下载耗时另计）：
  - 晴天（周杰伦）：mp3 4,380,622 B；`HQ` 10,901,086 B（`Br: 320k`，10.40M，文件名 `晴天-周杰伦-HQ.mp3`）；`SQ` 31,430,143 B（`Type: flac`，29.97M，文件名 `晴天-周杰伦-HQ.flac`，2 次独立回调均成功）；`Hi-Res` 按钮存在（未下载，按既往 ~38.9M）。
  - 我会等（承桓）：mp3 3,531,937 B；`HQ` 7,898,405 B（7.53 MB）；`SQ` 未下载（按钮存在）。
- 新消息按钮仍带同一 hash 的 `lyric`/音质按钮；多专辑/伪 FLAC 处理同 §6.1/§16（`_pick_quality_audio` 选真 FLAC）。
- 与 `/start` 重复请求的区别：直接点已有消息按钮不会触发 `Please do not request the same song repeatedly.`；因此插件「听后换音质」采用 `fetch_existing`（不重发 `/start`），而选歌时首次取高音质仍走 `/start` + 按钮（§16）。
- 切回 MP3：无 mp3 按钮，直接下载原始 base mp3 消息的媒体（base 消息被歌词编辑后媒体仍是原 mp3；id 不变）；实测下载 3,531,937 B 成功。

### 17.7 客户端接口与插件行为（二期）

```python
# 纯函数
parse_available_qualities(msg_or_data) -> list[str]   # 仅 hires/hq/flac 子集，固定顺序
extract_lyrics_body(raw_text) -> str                  # 去 metadata/尾部源端提示/字面标签；base → ""
```

- `AudioResult.available_qualities` / `base_message_id`：`fetch()`（mp3 与高音质）均填；`fetch_existing` 亦填。
- `fetch_existing(track_hash, quality, *, source_message_id, base_message_id=None, ...)`：
  - `quality='mp3'`：下载 `base_message_id or source_message_id` 的 base mp3（不点按钮、不 `/start`）；
  - 高音质：以 `source_message_id` 为锚消息，找 `<prefix><hash>` 按钮（优先精确 hash，其次同前缀 32hex）→ 点 → `_wait_for` + `_collect_more` + `_pick_quality_audio` → 下载；缺按钮抛 `MusicSourceQualityUnavailable(available=...)`；mime 不符按实际容器降级（`fallback_from`）。
- `get_lyrics(track_hash="", *, source_message_id, timeout=12.0)` → `{body, raw_text, message_id, lyricfile_data, available_qualities, elapsed_s}`；已加载（有 lyricfile 且 body 非空）不重复点击；否则点 `📖` 后每 0.35s `get_messages(ids=[msg.id])` 等原地编辑（12s 超时 → `MusicSourceTimeout`；无按钮/无消息 → `MusicSourceProtocolError`）。
- `get_lyric_file(track_hash="", *, source_message_id, dest_dir=None, timeout=15.0)` → `{local_path, file_name, size, mime, message_id, caption, elapsed_s}`；必要时先自动加载歌词 → 点 `📄` → 每 0.4s 查 `get_messages(limit=10)` 找 `id>baseline` 的非音频 document（`.lrc`）→ 下载到 `<dest_dir 或 download_dir>/lyrics/<name>.lrc`（`.part` → `os.replace`，校验 size>0）。
- 插件层（`main.py`）行为：
  - QQ 上媒体顺序：`正在获取` → `📂文件稍大，拉取到QQ需要点时间，稍安勿躁~`（每次、仅 QQ）→ `record` → `File` → **两者都结束后**说明文字 → 听后提示；`both` 两者都失败时不发说明文字（只发回退文案）。
  - 听后提示：`🎚️ 可选音质：<按按钮可用档位>（回复「hi-res」「hq」「sq」切换）` + `📖 看歌词：回复「歌词」` + `📄 完整歌词：回复「lrc」`（提示统一引导文字关键词；emoji `📖`/`📄` 仍兼容）；无更高音质时只发歌词/完整歌词两行。
  - 听后上下文按「会话 + 发送者」隔离、固定 30 分钟（`ACTIVE_TTL=1800`）；回复 `hi-res`/`hq`/`sq`/`mp3`/`flac`/`hires`/`无损`… 或 `1 hq`、`/music hq`、`/music 1 --flac` 换音质；`📖`/`歌词`/`/music 歌词` 看歌词；`📄`/`lrc`/`/music 📄` 下载 `.lrc`；`取消` 清除。新搜索清空旧上下文。
  - 换音质后源消息更新为新音质消息，后续 `📖`/`📄` 自动作用到最新源消息；旧消息仍在。
  - 插件固定追加空行 + `===后续歌词已截断===` + 空行 + `📄 回复「lrc」下载完整歌词文件（.lrc）`（`build_lyric_text`）；`📘` 未暴露；`🤍` 未实现。
  - 搜索结果列表（`build_list_text`）：`🎵 「<query>」搜索结果` + 页码 + 序号 + `━━━━` + `🎚️ 当前音质：<当前/默认>` + `👉 回复序号取歌（1-N）`；**不再展示「🎼 换音质：…」提示行**（用户要求取消搜索结果阶段的换音质选项；发完音频后的听后提示仍列出可用音质并引导 `hi-res`/`hq`/`sq`）。`1 hq`/`1 --flac`、`/music ... --flac` 选歌/搜索时指定音质仍兼容，帮助文本保留说明。

### 17.8 二期未验证 / 限制

- `favorite<hash>`（🤍）仍未点；`close@uid` 仍不参与关联。
- 无歌词/纯音乐曲目点 📖 的真实返回未测；歌词节选的实际截断规则（字数/行数/来源）未逆出，只按实测观察固定追加截断标记。
- 旧音频消息按钮的长期有效性未测（只验证同一会话数分钟内可继续点 `📖`/`📄`/音质；多久过期未知）。
- `.lrc` 内容版本可能与聊天歌词不同（§17.2/17.3）；LRC 中水印/署名行为由源决定，插件不改写内容。
- 16 秒级超时/重试未在弱网下系统压测；`get_lyrics`/`get_lyric_file` 的 12s/15s 超时为经验值（实测 0.3–3s 内完成）。
- 插件真实链路验收（18:05–18:07）用假 event 驱动 `main.py` + 真实 `MusicSourceClient`，覆盖点歌→换 HQ→歌词→`.lrc`→切回 MP3→不可用档位；**QQ/TG 实际平台收发**由线上 QQ 实测（TG 前端 bot 当前 token 失效，见交付说明）。`on_any_message`/`cmd_music` 分发由 72 项离线单测覆盖。
