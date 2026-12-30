# QQ 音乐音源 (astrbot_plugin_music_source)

> 一个为 AstrBot 设计的音乐点歌插件：用已登录的 Telegram 用户账号向音乐源机器人 **@VmomoVBot（MusicFinder）** 搜索并取回 QQ 音乐音频，再通过 QQ / Telegram 发回请求者。

[![AstrBot](https://img.shields.io/badge/AstrBot-4.29%2B-blue.svg)](https://github.com/Soulter/AstrBot)
[![Telethon](https://img.shields.io/badge/Telethon-1.42%2B-blue.svg)](https://github.com/LonamiWebs/Telethon)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

主命令 `/music <歌名>`（别名 `/点歌`）：搜索 → 列表选歌 → 按所选音质取音频并发送。支持 QQ（aiocqhttp/NapCat）与 Telegram 入口，也支持翻页、指定音质、直接选第 N 首、查看账户积分 / VIP 等。

- **版本**：1.1.1
- **作者**：WolfeOvO
- **环境要求**：AstrBot `>=4.29,<5`；Telethon `>=1.42,<2`；Python 3.10+（实测 3.12）
- **实测环境**：已在 AstrBot 4.29.4 + Telethon 1.42（QQ/NapCat 与 Telegram）环境实测

> 插件名里的「QQ 音乐」指音频内容为 QQ 音乐曲库；音频由第三方音乐源机器人 **@VmomoVBot（MusicFinder）** 提供，本插件与音乐源官方无隶属关系。真实后端、消息协议与实测记录见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。

## ✨ 功能特性

- **点歌搜索**：`/music <歌名或歌手>` 搜索音乐源，列出候选（每页最多 10 首，默认 `max_results=10`；序号 `1️⃣…🔟`），支持翻页。
- **选歌与音质**：回复序号取歌（搜索结果列表只展示序号取歌，不再展示「换音质」提示）；发完音频后按听后提示回复 `hi-res` / `hq` / `sq` 等切换音质；选歌时回复「序号 音质」（如 `1 flac`、`1 hq`）或搜索命令带 `--flac` 等参数仍兼容。
- **直接选歌**：`/music 歌名 #2` 跳过列表直接取第 2 首；`/music 歌名 --flac`、`/music 歌名 #2 --flac` 一步到位。
- **翻页**：列表按实际可用方向显示 `⬅️ 上一页` / `➡️ 下一页`；回复「下一页 / 上一页」或 emoji 箭头（`➡️` / `⬅️`）翻页。
- **状态与帮助**：`/music 状态` 查看账户积分 / VIP；`/music 帮助`（以及 `/music帮助`、`/musichelp`、`/点歌帮助`）查看帮助。
- **多端发送**：Telegram 以 document 原样发送 mp3/flac；QQ 按 `send_mode` 发送语音和/或原始文件；其它平台走通用文件发送，失败回退文本。
- **QQ 发送顺序**：先发「正在获取」与 `📂文件稍大，拉取到QQ需要点时间，稍安勿躁~` 提示，再发语音与原始文件，**等语音和文件都发送结束（含回执超时）后才发说明文字**，最后发听后操作提示。
- **听后操作（30 分钟内有效）**：按源音频消息按钮列出该曲目实际可用音质（`Hi-Res / HQ / SQ`），回复对应关键词（`hi-res`、`hq`、`sq`，或 `mp3` 切回标准）即可直接切换；回复文字 `歌词` 查看歌词节选（末尾标注 `===后续歌词已截断===`），回复文字 `lrc` 下载完整 `.lrc` 歌词文件（`📖`/`📄` emoji 也可用，但提示统一引导文字）。
- **自动降级与多专辑处理**：曲目缺少所选音质时提示可选档位并改用 MP3；多专辑版本会挑选真正的 FLAC 并提示所选专辑。
- **文件滚动清理**：默认只保留最近成功发送的一首（新的一首成功发送后删除上一首），残留文件按 `file_ttl` 清理。
- **可调试、可离线测试**：`debug=true` 时提供本地文件触发器与入站观察器；内置离线单测，无需 AstrBot / Telethon 运行时即可运行。

## 🧠 工作原理

### 为什么需要「已登录用户账号的 session」

Telegram 不允许 bot 与 bot 私聊（Bot API 调用会返回 `400 USER_BOT_TO_BOT_DISABLED`）；音乐源机器人 **@VmomoVBot**（显示名 **MusicFinder**）只支持私聊，没有 inline 模式，也没有公开 HTTP API。因此不能直接让 AstrBot 上的 Telegram bot 去私聊 @VmomoVBot。

本插件的做法：

1. 用**已登录的 Telegram 用户账号**（Telethon session，即 userbot）私聊 @VmomoVBot，完成搜索、翻页、取音频与音质切换；
2. 把音频下载到本地；
3. 再通过 AstrBot 的 QQ（aiocqhttp/NapCat）或 Telegram 平台把音频发回请求者。

**前端 bot**（挂在 AstrBot 上的任意 Telegram bot，或 QQ 机器人）只负责面向用户的收发，不直接联系音乐源。

### 数据流

```
QQ (aiocqhttp/NapCat) ──┐
                        ├─► AstrBot + astrbot_plugin_music_source
Telegram 前端 bot ──────┘        │
                                 │ 1. Telethon 用户账号（userbot session）
                                 ▼
                    音乐源机器人 @VmomoVBot（MusicFinder）
                                 │ 2. 搜索结果 / 音频消息
                                 ▼
                     下载 mp3 / hq / flac / hires
                                 │ 3. 经 AstrBot 发回请求者
                                 ▼
                  QQ：语音 / 文件    Telegram：document
```

一次点歌的流程：

1. 用户发 `/music 歌名`；插件用用户账号向 @VmomoVBot 发查询，解析返回的候选（每页最多 10 条）。
2. 插件把候选渲染成列表发给用户；候选状态按「会话 + 发送者」保存，等待回复（默认 90 秒）。
3. 用户回复序号（可带音质）、翻页或取消；插件向音乐源取对应音频（基础音质走 `/start id-<hash>`；高音质通过音频消息上的音质按钮切换），下载并校验文件大小。
4. 插件按平台发送音频：Telegram 先发说明文字再以 document 原样发送，成功后发听后操作提示；QQ 先发「正在获取」+ 慢提示，再按 `send_mode` 发语音/文件，**等语音与文件都结束后**才发说明文字与听后操作提示。发送失败会回退为中性文本提示。
5. 发送成功后按滚动策略清理旧文件；同时记录「听后上下文」：30 分钟内可回复切换音质、看歌词、下载完整歌词文件（新搜索/取消会清空）。

> 协议细节（消息格式、按钮 data、翻页、多专辑/伪 FLAC、限流与耗时实测）见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。

### 关于音乐源（真实后端）

- 默认音乐源内置为 **@VmomoVBot**（MusicFinder，公开频道 [t.me/VmoMusic](https://t.me/VmoMusic)）；配置项 `source_bot` 可覆盖为其它兼容该协议的音乐源 bot，一般无需修改。
- 不同曲目可用的音质不同；`flac` / `hires` 依赖音乐源账户的会员 / 体验资格；首次点 FLAC 时，音乐源账户可能会自动开通 7 天无损体验（属于音乐源账户行为，插件不签到、不点广告、不付费）。
- 音乐源是第三方服务，协议和可用性可能变化；本插件与音乐源官方无隶属关系，音频版权归原权利人所有，请仅用于个人合理使用，不要公开分发。

### 用户可见文案

聊天里返回的文案是**中性**的：不再显示音乐源名称、第三方机器人用户名或来源标记；连「音乐源」字样也不出现，统一用「账户」「服务」「取歌账号」等中性表述。

- 列表页首只显示页码（不带来源标记），下方展示当前音质与取歌 / 翻页 / 取消提示（**不展示「换音质」选项**，换音质统一在发完音频后的听后提示中操作）；
- 音频说明只包含标题、歌手、时长、大小、音质，例如：

  ```
  🎵 晴天 — 周杰伦
  ⏱ 4:29｜3.58 MB｜MP3 标准
  ```

- 发完音频后的提示也只使用中性表述，例如：
  ```
  🎚️ 可选音质：HQ / SQ（回复「hq」「sq」切换）
  📖 看歌词：回复「歌词」
  📄 完整歌词：回复「lrc」
  ```
  （可用音质来自源音频消息按钮，按曲目实际显示；无更高音质时只保留歌词/完整歌词两行。）
- 歌词消息为 `📖 歌名 — 歌手` + 空行 + 歌词节选 + 空行 + `===后续歌词已截断===` + 空行 + `📄 回复「lrc」下载完整歌词文件（.lrc）`；源端末尾的下载提示（`点击下方 📄 图标可下载歌词文件。` / `完整歌词较长，请点击 📄 下载歌词文件。`）会被剥离，不展示给用户；**无歌词时**（源未返回/纯音乐）显示 `（未获取到歌词内容）` + `📄 回复「lrc」下载完整歌词文件（.lrc）`，不追加截断标记；在 QQ 上只按需发送文本/`.lrc` 文件。
- 帮助、报错、超时与发送失败回退文案均为中性表述（如「搜索超时，请稍后再试」「音频发送失败，请稍后重试」）；
- 真实后端信息不出现在聊天文案中，保留在 README、配置提示与协议文档中（日志中也会出现，便于排障）。

## 📦 安装

### 1. 克隆插件

把仓库放到 AstrBot 的插件目录（容器内通常为 `/AstrBot/data/plugins/astrbot_plugin_music_source/`；宿主机上通常对应 `AstrBot/data/plugins/`）：

```bash
cd /path/to/AstrBot/data/plugins
git clone https://github.com/WolfeOvO/astrbot_plugin_music_source.git
```

> 下面的路径默认按 AstrBot 官方 Docker 布局（容器内 `/AstrBot/data`）书写；若是裸机部署，请把 `/AstrBot/data` 换成你的 AstrBot 数据目录。示例里的容器名 `astrbot` 也请按实际部署替换。

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

唯一第三方依赖是 `telethon>=1.42,<2`（AstrBot 容器通常已内置 Telethon，若缺失再手动安装）。若 AstrBot 跑在容器里，请在容器内执行，例如：

```bash
docker exec -it astrbot pip install -r /AstrBot/data/plugins/astrbot_plugin_music_source/requirements.txt
```

### 3. 准备 Telethon 用户 session

准备一个**已登录的 Telegram 用户账号**，生成 Telethon session 文件，放到 AstrBot 插件数据目录：

```
/AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user.session
```

- 该账号即「取歌账号」：它会与 @VmomoVBot 私聊，自动化消息会出现在该账号的聊天列表里（手机端可见）；建议使用专用账号，避免与日常使用互相干扰。
- session 文件是敏感凭据（等同于该账号的登录态），权限建议 `600`，不要提交到仓库或外发（`.gitignore` 已忽略 `*.session`）。
- `tg_api_id` / `tg_api_hash` 是**用户账号**的 API 凭据（在 [my.telegram.org](https://my.telegram.org) → API development tools 创建），**不是 bot token**；与 session 文件配套，勿泄露。

**方式 A（推荐）：在 AstrBot 容器内直接登录**，用容器里实际运行的 Telethon 生成 session，天然匹配运行环境（AstrBot 4.29.4 镜像默认 Telethon 1.42）：

```bash
# 先确保数据目录存在（AstrBot 加载插件后也会自动创建）
docker exec astrbot mkdir -p /AstrBot/data/plugin_data/astrbot_plugin_music_source

# 按提示输入手机号、登录码；如有两步验证再输入密码
docker exec -it astrbot python -c '
from telethon import TelegramClient
client = TelegramClient(
    "/AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user",
    123456,                              # 你的 api_id（示例假值）
    "0123456789abcdef0123456789abcdef",  # 你的 api_hash（示例假值）
)
client.start()
client.disconnect()
'

# 收紧权限：session 属于敏感凭据
docker exec astrbot chmod 600 /AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user.session
```

**方式 B：在别处生成（例如本机 Telethon 1.44）→ 转成 1.42 兼容副本**

如果 session 由 Telethon 1.44 生成，而运行环境是 Telethon 1.42，直接使用可能报 `ValueError: too many values to unpack (expected 5)`（1.44 的 sessions 表比 1.42 多一列 `tmp_auth_key`）。用 `scripts/session_compat.py` 生成 1.42 兼容副本：

```bash
docker exec astrbot python /AstrBot/data/plugins/astrbot_plugin_music_source/scripts/session_compat.py \
  --src /AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user.session \
  --dst /AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user.t142.session
```

- 脚本只读取源文件、写入目标文件，不会改动原 session，也不输出密钥内容；目标文件权限自动设为 `600`。
- 插件会自动优先使用同目录下的 `<session_path>.t142.session`：若存在 `music_user.t142.session`，则不再直接读 `music_user.session`。
- 若能用方式 A 在容器内直接登录，一般不需要这一步；重新登录/替换 session 后记得重新生成兼容副本。

### 4. 配置插件

在 AstrBot WebUI → 插件 → **QQ 音乐音源** → 配置中填写（AstrBot 通常把插件配置保存在其数据目录的 `config/astrbot_plugin_music_source_config.json`，以实际部署为准）：

- **必填**：`tg_api_id`、`tg_api_hash`（用户账号的 API 凭据，不是 bot token）。
- **确认**：`session_path`（默认 `/AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user`，不带 `.session` 后缀）。
- **按需**：`send_mode`（QQ 发送方式，默认 `both`）、`allowed_sessions`、`select_timeout` 等；完整说明见下方「配置项」。
- **一般保持默认**：`source_bot`（留空即内置 @VmomoVBot）、`download_dir`、`max_results` 等。

> 若 AstrBot 未使用容器标准路径，请把 `session_path` / `download_dir` 改成实际可读写路径。

### 5. 重启 / 热重载

保存配置后重启 AstrBot，或在插件管理中重载插件（若环境启用了 `ASTRBOT_RELOAD=1`，修改插件文件也会触发热重载）。加载成功时日志会出现类似 `[music_source] 插件已加载 v1.0.0` 的记录。

### 6. 可选：Telegram 入口

若想让用户通过 Telegram 点歌，在 AstrBot 的平台配置中新增一个 Telegram bot：

- 用 BotFather **新建一个专用 bot** 给本插件用；**不要复用已有 webhook 的 bot**（避免与现有机器人/回调冲突）。
- bot token 填在 AstrBot 的平台配置中（不是本插件配置）；`tg_api_id` / `tg_api_hash` 仍是用户账号的 API 凭据，两者不要混用。
- 保存后重启 AstrBot（新增/修改平台配置后需要重启生效），然后私聊该 bot 发送 `/music 歌名`。
- 已登录的用户账号 session 仍然必需：前端 bot 只是入口，不能代替用户账号去私聊音乐源。

### 7. 可选：QQ 入口

QQ 侧使用 AstrBot 的 `aiocqhttp`（NapCat 等）平台，无需额外的插件配置：

- 在 QQ 群或私聊发送 `/music 歌名`（或 `/点歌 歌名`）；命令前缀以 AstrBot 的唤醒前缀设置为准（默认 `/`；若设为 `#`，则发 `#music 歌名`）。
- NapCat 需与 AstrBot 共享 `/AstrBot/data`（能读到同一路径下的音频文件）；插件会自动把数据目录 / 下载目录设为 `755`、音频文件设为 `644`，session 文件保持 `600`。
- QQ 侧发送行为由 `send_mode` 控制，见下方「平台差异」；NapCat 未登录或离线时 QQ 侧不可用（与插件无关）。

## ⚙️ 配置项

与 `_conf_schema.json` 一一对应，可在 AstrBot 插件配置页修改：

| 键 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `source_bot` | string | `""` | 音乐源机器人用户名（不带 `@`）。留空 = 内置默认音乐源 @VmomoVBot（MusicFinder），一般无需修改；仅在兼容同一协议的音乐源 bot 时覆盖。 |
| `tg_api_id` | int | `0` | 用户账号的 Telegram API ID（不是 bot token）；与 session 文件配套，勿泄露。 |
| `tg_api_hash` | string | `""` | 用户账号的 Telegram API Hash；与 session 文件配套，勿泄露。 |
| `session_path` | string | `/AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user` | Telethon user session 路径，**不带** `.session` 后缀。同目录下若存在 `<session_path>.t142.session`，插件会优先使用它。 |
| `download_dir` | string | `/AstrBot/data/plugin_data/astrbot_plugin_music_source/downloads` | 音频暂存目录；下载的音频先落盘再发送，之后按滚动策略清理。 |
| `send_mode` | string | `both` | **仅影响 QQ（aiocqhttp/NapCat）**。可选 `both` / `auto` / `voice` / `file`，语义见「平台差异」。Telegram 固定以 document 原样发送。 |
| `select_timeout` | int | `90` | 列出候选后等待回复序号的最长秒数（至少 10 秒）。超时后选歌状态失效，需重新搜索。 |
| `max_results` | int | `10` | 最多展示的候选数（1–10）。音乐源每页固定最多 10 条，一般无需修改。 |
| `allowed_sessions` | list | `[]` | 允许使用的会话白名单，填 `unified_msg_origin`（如 `aiocqhttp:GroupMessage:123456`、`telegram:FriendMessage:123456789`，示例为假值）；留空 = 全部允许。白名单外的会话调用 `/music` 会收到「当前会话未开通点歌权限」。 |
| `keep_files` | bool | `false` | 是否保留全部下载的音频。`false` 时采用滚动保留：下一首成功发送后删除上一首；当前最近成功发送的一首保留到下一首成功发送。 |
| `file_ttl` | int | `3600` | 旧音频清理阈值（秒）。`keep_files=false` 时，超过该时间的残留文件会在下一次搜索前清理（至少 60 秒）。 |
| `cleanup_delay` | int | `60` | 旧配置兼容项，**当前不参与清理**；保留字段以兼容旧配置。 |
| `search_timeout` | int | `25` | 等待音乐源回复的单步超时（秒）；超时后会自动重试 1 次。 |
| `download_timeout` | int | `240` | 音频下载超时（秒）。无损音频 24–39 MB，下载约 30–55 秒；默认 240 秒。 |
| `debug` | bool | `false` | 调试模式：启用本地文件触发器与入站观察器（见「调试与排障」）。生产环境建议关闭。 |
| `debug_front_bot` | string | `""` | 前端 bot 用户名（不带 `@`），**仅 `debug=true`** 的 e2e 触发器 / 观察器使用；留空则只监听 / 使用音乐源机器人。 |

> 另有两个**不在配置页**的隐藏键，可按需写入插件配置 JSON，一般无需设置：
>
> - `default_quality`：未指定音质时使用的默认音质，默认 `mp3`（可选 `mp3` / `hq` / `hires` / `flac`；聊天命令里的音质仍可覆盖它）。
> - `response_retries`：等待音乐源回复超时后的重试次数，默认 `1`（即最多尝试 2 次）；`0` 表示不重试。

## 🚀 使用示例

### 命令一览

| 用法 | 说明 |
|---|---|
| `/music <歌名或歌手>` | 搜索并列出候选（默认最多 10 首/页，可用 `max_results` 调整） |
| `/music <歌名> #2` | 跳过列表，直接取第 2 首（不指定音质时用默认音质，默认 MP3） |
| `/music <歌名> --flac` | 搜索时直接指定音质（`--mp3` / `--hq` / `--hires` / `--flac`；`--hi-res` 等价 `--hires`，`--sq` 等价 `--flac`） |
| `/music <歌名> #2 --flac` | 直接取第 2 首并按 FLAC 取 |
| `/music 状态` | 查看账户积分 / VIP（同义：`/music 账户`、`/music 账号`、`/music 积分`、`/music account`） |
| `/music 帮助` | 查看帮助（也可用 `/music帮助`、`/musichelp`、`/点歌帮助`）；不带参数发 `/music` 也会显示帮助 |
| `/music 下一页` / `/music 上一页` | 选歌期间翻页（也可直接回复「下一页」/「上一页」或 `➡️` / `⬅️`） |
| `/music 取消` | 取消当前选歌（也可直接回复「取消」） |
| 回复 `hq` / `flac` / `sq` / `hi-res`（或 `1 hq`、`/music hq` 等） | 发完音频后切换当前曲目音质（仅源音频消息按钮上实际可用的档位；`mp3` 可切回标准音质） |
| 回复 `歌词` / `看歌词`（或 `/music 歌词`；`📖` 也可） | 查看当前曲目歌词节选（末尾 `===后续歌词已截断===`） |
| 回复 `lrc` / `完整歌词`（或 `/music lrc`；`📄` 也可） | 下载当前曲目的完整 `.lrc` 歌词文件 |

主命令的别名是 `/点歌`（如 `/点歌 晴天`）。`/music 下一页`、`/music 上一页` 是针对当前选歌状态的操作；没有待选列表时会按普通搜索词处理。`/music 取消` 始终取消当前选歌。发送音频后 30 分钟内，还可直接回复音质词/歌词/完整歌词（见下节「听后操作」）。

### 搜索与选歌

1. 发送 `/music 晴天`，插件返回候选列表（示例）：

   ```
   🎵 「晴天」搜索结果
   📄 第 1 页

   1️⃣ 晴天 — 周杰伦
   2️⃣ 青花瓷 — 周杰伦
   …

   ━━━━━━━━━━━━━━━━
   🎚️ 当前音质：MP3 标准
   👉 回复序号取歌（1-10），如：1

   ➡️ 下一页
   🔁 回复「下一页」翻页

   ❌ 回复「取消」放弃（90s 内有效）
   ✍️ 也可直接发：/music 晴天 #序号
   ```

2. 回复 `1`：取第 1 首，按当前音质（默认 MP3）发送。搜索结果阶段不再展示「换音质」选项；如确需直接指定音质，`1 flac` / `1 hq` / `1 hires` / `1 mp3` / `1 无损` 仍兼容（也可等音频发送后回复 `hq` / `sq` / `hi-res` 切换）。
3. 回复 `下一页` / `上一页`（`next` / `n`、`prev` 等亦可）或 `➡️` / `⬅️` 翻页；到边界会提示「已经是第一页了」/「已经是最后一页了」。
4. 回复 `取消` 放弃；超过 `select_timeout` 秒未操作则选歌状态失效。
5. 选歌期间也可以直接发 `/music 1 --flac`、`/music 下一页` 等。

补充说明：

- 列表里的序号 emoji（`1️⃣…🔟`）也可以直接回复，如 `1️⃣`、`🔟`、`1️⃣ flac`。
- 选歌状态按「会话 + 发送者」隔离：同一会话里不同用户各自选歌互不影响；群聊中列表对全群可见，但只有发起者本人回复的序号 / 音质 / 翻页 / 取消会被当作选歌操作。
- 序号超出范围时会提示可回复的范围（`1-N`）。
- 翻页只改变候选列表；选歌后取音频与当前页码无关。

### 指定音质

音质可以在三处指定，优先级为：**选歌回复里的音质 > `/music ... --xxx` 参数 > 当前/默认音质**：

> 注：搜索结果列表已不再展示「换音质」选项（换音质统一在发完音频后的「听后操作」中进行）；下面的选歌时指定音质属于兼容用法，帮助文本中仍有说明。

1. 选歌回复带音质：`1 flac`、`1 hq`、`1 hires`、`1 mp3`、`1 无损`、`1 sq`（`1 --hq` 等也接受）。
2. 搜索命令带参数：`/music 晴天 --flac`、`/music 晴天 #2 --hires`、`/music 1 --flac`（选歌期间）。
3. 都不指定时使用默认音质：`mp3`（隐藏键 `default_quality` 可改）。

### 听后操作（换音质 / 看歌词 / 完整 lrc）

发送音频成功后，插件会保存「听后上下文」（按会话 + 发送者隔离，**30 分钟内有效**；新搜索或取消会清空），并在说明文字之后给出提示。QQ 上的实际顺序（示例）：

```
用户：/music 我会等
bot：🎵 「我会等」搜索结果 …
用户：1
bot：🎵 正在获取：我会等 — 承桓（MP3 标准）…
bot：📂文件稍大，拉取到QQ需要点时间，稍安勿躁~

bot：[语音消息]

bot：[文件]

bot：🎵 我会等 — 承桓
     ⏱ 3:15｜3.37 MB｜MP3 标准

bot：🎚️ 可选音质：HQ / SQ（回复「hq」「sq」切换）
     📖 看歌词：回复「歌词」
     📄 完整歌词：回复「lrc」
```

- **换音质**：可用档位来自源音频消息上的按钮（`Hi-Res` / `HQ` / `SQ`；不是每首歌都有全部档位，如「我会等」只有 HQ/SQ，`晴天` 三档都有）。回复 `hi-res` / `hq` / `sq`（也接受 `hires` / `flac` / `无损` 等别名，或 `1 hq`、`/music hq`、`/music 1 --flac`）即可切换：插件直接点击当前源音频消息上的对应按钮（**不重发 `/start`**），取回新音频并按同样的「正在获取 → QQ 慢提示 → 语音 → 文件 → 说明 → 提示」流程发送。回复 `mp3` 切回标准音质（从基础 mp3 消息下载）。请求不可用档位时会提示可选档位，不发起取歌。
- **看歌词**：回复文字 `歌词` 或 `看歌词`（或 `/music 歌词`；emoji `📖` 也兼容）。插件点击源音频消息的 `📖` 按钮，源 bot 会原地编辑该消息追加歌词（节选）；插件把歌词发到聊天框，格式为：`📖 歌名 — 歌手` + 空行 + 歌词正文 + 空行 + `===后续歌词已截断===` + 空行 + `📄 回复「lrc」下载完整歌词文件（.lrc）`。源端在歌词末尾追加的下载提示（「点击下方 📄…」/「完整歌词较长，请点击 📄…」等）会被剥离，不会混进歌词正文。聊天歌词来自源 bot 的节选（例如「我会等」204 字、「晴天」651 字且末行截断），**完整版需用 `.lrc`**。
- **完整歌词文件**：回复文字 `lrc` 或 `完整歌词`（或 `/music lrc`；emoji `📄` 也兼容）。插件点击源消息上的 `📄` 按钮，下载源 bot 新发的 `.lrc` 文档（UTF-8 LRC 文本），以 `📄 完整歌词文件：<歌名>-<歌手>.lrc` + 文件消息发出。若尚未加载过歌词，插件会先自动点 `📖` 再点 `📄`。
- 注意：歌词只对**当前源音频消息**生效；切换音质后源消息更新为新的音质消息，`歌词`/`lrc` 会自动作用到最新那条。`📘`（隐藏歌词）按钮由源 bot 提供，插件未暴露；`🤍` 收藏按钮未实现。

### 状态与帮助

- `/music 状态`：查询取歌账号的账户信息（会向音乐源发送 `/vip`，聊天里可见），返回积分、VIP 状态与到期时间（示例：`👤 账户信息`、`积分：19`、`VIP：已开通`、`到期：2027-01-04 07:52:59`）；数据缺失的行会省略。账户数据随时可能变化，以实时查询为准。
- `/music 帮助`、`/musichelp`、`/music帮助`、`/点歌帮助`：返回帮助文本；选歌等待秒数与候选条数分别跟随 `select_timeout` 与 `max_results`（如 `90s 内有效`、`1-10`）。

## 📱 平台差异

| 平台 | 行为 |
|---|---|
| **Telegram**（任意挂在 AstrBot 上的 Telegram bot） | 先发说明文字（标题 / 歌手 / 时长 / 大小 / 音质），再以 **document 原样发送** mp3/flac（不转码，不依赖 `send_mode`）；成功后发听后操作提示。**不发** QQ 的「文件稍大」提示；发送失败回退文本提示。 |
| **QQ（aiocqhttp/NapCat）** | 先发「正在获取」与 `📂文件稍大，拉取到QQ需要点时间，稍安勿躁~`，再按 `send_mode` 发送媒体（见下表）；**等语音/文件全部结束**后才发说明文字与听后操作提示。本地文件经 `/AstrBot/data` 共享卷由 NapCat 读取。 |
| **其它 AstrBot 平台**（如 qq_official、webchat） | 走通用路径：说明文字 + `File` 组件发送；失败回退文本提示（是否支持文件取决于平台适配器）。 |

QQ 的 `send_mode` 具体行为：

| 值 | 行为 |
|---|---|
| `both`（默认，推荐） | OneBot `record` 原生语音 → `File` 原始文件消息，**两者都结束后**再发说明文字；两者都发，**任一送达即成功**。 |
| `auto` | 语音优先：只发 `record`，明确失败时才回退 `File`；NapCat 回执超时按已送达处理，因此实际通常只发语音、不会再发文件；结束后发说明文字。 |
| `voice` | 仅语音 `record`；`record` 明确失败时回退 `File` 文件消息；结束后发说明文字。 |
| `file` | 仅文件消息：先发 `File`，成功后发说明文字（不发语音）。 |

说明：

- **NapCat 回执超时**：NapCat 发送媒体后，等待 QQ 内核回执可能超时（异常含 `NTEvent` 与 `Timeout`，约 20 秒），但消息实际已送达；插件把这类超时按成功处理，避免重复发送或误报失败。这也是 `auto` 实际只发语音的原因。
- **共享卷权限**：NapCat 以非 root 用户读 `/AstrBot/data`；插件发送前会把音频文件设为 `644`、相关目录设为 `755`（session 文件仍为 `600`，两者不冲突）。
- **回退**：所有平台在媒体发送失败（文件不存在、OneBot/NapCat 报错、平台发送异常等）时，都会改发一条中性文本提示（包含歌名/歌手；若已取到音频还会注明大小与音质），不会附来源链接。`both` 模式下只有语音和文件**都失败**才回退（不再额外发说明文字）；任一成功则照常发说明文字。
- **慢提示**：`📂文件稍大，拉取到QQ需要点时间，稍安勿躁~` 仅在 QQ 上发，且每次取歌/换音质都在媒体之前发（即使文件不大，按用户要求固定发）；Telegram 不发。
- QQ 语音/文件消息的展示方式取决于 NapCat / QQ 客户端版本；`both` 模式可同时覆盖语音与文件两种接收方式。

## 🎚️ 音质、体积与限制

| 音质参数 | 显示名称 | 典型大小 | 格式（MIME） | 说明 |
|---|---|---|---|---|
| `mp3` | MP3 标准 | 约 3–4.5 MB | `audio/mpeg` | 默认档；免费、取歌最快 |
| `hq` | HQ 320k | 约 7.5 MB | `audio/mpeg` | 320 kbps 高品质 |
| `flac` | FLAC 无损 | 约 24 MB | `audio/x-flac` | 无损（SQ）；`--sq` / `无损` 同义 |
| `hires` | Hi-Res 无损 | 约 39 MB | `audio/x-flac` | 高解析无损；并非每首都有 |

- **可用音质随曲目不同**：不是所有歌都有 Hi-Res；有的曲目只有 HQ + FLAC，甚至只有 FLAC，也可能只有基础 MP3。若所选档位不可用，插件会提示可选档位，并自动改用 MP3 重试（复用刚取到的 MP3 缓存，避免触发音乐源「请勿重复请求同一首歌」的限流）。
- **无损依赖音乐源账户会员 / 体验**：首次点 FLAC 时，音乐源账户可能会自动开通 7 天无损会员体验（音乐源账户行为，可能先发两条提示文本再发音频，约 3 秒）；体验 / 会员到期后的行为取决于音乐源，若音乐源提示该音质不可用，插件会自动改用 MP3 重试。
- **多专辑版本**：同一首歌可能有多个专辑版本。选无损时音乐源可能连续返回多条音频（真 FLAC 的 hash 可能与所选曲目不同，其中还可能混有「伪 FLAC」——实际是原 MP3 重标）。插件会收集同一回调连发的多条消息，优先选真正的 FLAC（hash 匹配 → 实际音质一致 → 体积最小），发送前提示所选专辑版本；如果只有伪 FLAC，则按实际容器（MP3）发送并提示。
- **下载耗时**：mp3 约数秒；HQ 约 10–50 秒、FLAC / Hi-Res 约 30–55 秒（视网络与 Telegram DC 速度）。`download_timeout` 默认 240 秒，`search_timeout` 默认 25 秒（超时自动重试 1 次）。
- **文件位置**：音频下载到 `download_dir`；`keep_files=false` 时按滚动策略清理，`file_ttl` 控制残留清理阈值。

## 🐛 调试与排障

`debug=true` 时，插件在 `plugin_data/astrbot_plugin_music_source/`（即插件数据目录）下提供本地文件触发器与入站观察器。触发器写入后由后台任务约每 1.5 秒轮询读取并删除；**仅 `debug=true` 生效，生产环境建议 `debug=false`**。

| 文件 | 作用 |
|---|---|
| `e2e_send.txt` | 写入任意文本：插件用**用户账号**把该文本发给 `debug_front_bot`（需已配置该前端 bot），用于自测 TG 前端全链路。 |
| `debug_onebot.json` | 写入 `{"action": "...", "params": {...}}`：通过当前在线的 aiocqhttp（OneBot）实例调用对应 action，用于测试 NapCat 能力；结果写入 `e2e_onebot_result.json`。 |
| `debug_send_audio.json` | 写入 `{"user_id": 123456, "mode": "record"}`（或 `group_id`；`mode` 可为 `record` / `file` / `base64`）：把最近一次下载的音频发给指定 QQ，测试 QQ 发送路径；结果写入 `e2e_audio_result.json`。 |
| `e2e_observer.jsonl` | 观察器以追加方式记录音乐源机器人（以及已配置的 `debug_front_bot`）的入站消息摘要：时间、文本、媒体类型 / 大小、消息 id、按钮 data 等，每行一条 JSON，便于 E2E 取证。 |

说明：

- 观察器在 Telethon 客户端连接时按 `debug` 开关挂载；只记录目标 bot（音乐源与可选的前端 bot）的来消息，不记录其它聊天。
- 调试文件包含真实账号 / 消息 id 等信息，仅用于本地验收；`.gitignore` 已忽略 `e2e_*.json`、`e2e_*.jsonl`，公开前请自行清理其余调试文件。

### 客户端 CLI（排障 / 验收用）

仓库根目录的 `music_source_client.py` 自带命令行，可不经 AstrBot 直接验证音乐源会话与取歌（需要环境已安装 `telethon`；凭据只从参数或环境变量读取）：

```bash
export MUSIC_SOURCE_SESSION=/AstrBot/data/plugin_data/astrbot_plugin_music_source/music_user
export MUSIC_SOURCE_API_ID=123456                              # 示例假值
export MUSIC_SOURCE_API_HASH=0123456789abcdef0123456789abcdef  # 示例假值

python3 music_source_client.py search "晴天"
python3 music_source_client.py fetch HASH --quality flac --out ./downloads   # HASH 换成搜索输出里的 32 位 hash
python3 music_source_client.py e2e "晴天" --out ./downloads
python3 music_source_client.py account
```

- 也支持 `--session` / `--api-id` / `--api-hash` 参数，或 `TG_SESSION` / `TG_API_ID` / `TG_API_HASH` 环境变量；`--json` 输出脱敏 JSON；退出码 `0` 成功、`1` 异常，`search` 无结果时额外返回 `2`。
- 这些命令会真实向音乐源发消息（搜索、`/start`、`/vip` 等）；**请勿与正在运行的插件同时使用同一个 session**（见「已知限制」）。
- 协议与实现细节见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。

### 常见提示与处理

| 提示（用户可见） | 可能原因 / 处理 |
|---|---|
| `⚠ 插件尚未配置好（缺 Telegram session / API 凭据），请联系管理员。` | 检查 `tg_api_id` / `tg_api_hash`、`session_path`，确认 session 文件存在且可读。 |
| `⚠ Telegram session 登录已失效，请联系管理员更新 session 文件。` | 重新登录生成 session（或重新生成 `.t142.session` 兼容副本）；确认账号未被限制。 |
| `⌛ 搜索超时，请稍后再试。` | 访问 Telegram / 音乐源网络不稳定或音乐源限流；稍后重试，必要时调大 `search_timeout`。 |
| `⏳ 操作频繁，请 N 秒后再试。` | Telegram `FLOOD_WAIT`、音乐源限流或同曲短时间重复请求；等待提示秒数后重试，避免高频刷歌。 |
| `⚠ 该曲目没有所选音质（可选：...）` | 曲目没有该档位；按提示改选可选音质（正常选歌流程中插件会自动改用 MP3 并说明）。 |
| `⚠ 音频发送失败，请稍后重试。` | 平台发送失败（NapCat 离线、平台异常等）；检查平台状态与共享卷权限后重试。 |
| `⚠ 当前会话未开通点歌权限。` | `allowed_sessions` 未包含当前会话的 `unified_msg_origin`；留空或加入白名单。 |
| `⌛ 选歌已超时，请重新 /music 搜索。` | 超过 `select_timeout` 未选歌；重新搜索即可。 |
| `📂文件稍大，拉取到QQ需要点时间，稍安勿躁~` | 正常提示（仅 QQ，媒体发送前固定发），无需处理。 |
| `⚠ 该曲目没有 Hi-Res 无损（可选：HQ / SQ，或回复「mp3」）。` | 切到当前曲目不存在的音质；按提示改回复可选关键词。 |
| `===后续歌词已截断===` | 源聊天歌词本身为节选（正常提示）；回复文字 `lrc` 下载完整 `.lrc`。 |
| `⌛ 获取歌词超时，请稍后再试。` / `⌛ 获取完整歌词超时，请稍后再试。` | 源 bot 未在超时内编辑歌词消息/发 `.lrc`；稍后重试。 |
| `⚠ 歌词文件发送失败，请稍后再试。` | `.lrc` 已取到但平台发送失败；检查平台状态后重试。 |
| `⚠ 未找到源音频消息，请重新 /music 搜索。` | 听后上下文缺少源消息 id（异常场景）；重新点歌即可。 |
| `📄 已经是第一页了（当前第 N 页）` / `📄 已经是最后一页了（当前第 N 页）` | 已到边界；换方向或重新搜索。 |

## 🧪 测试

离线单测只覆盖纯函数与发送分支，不连 Telegram、不依赖 AstrBot 运行时；测试内置 AstrBot / Telethon 最小桩，任意 Python 3.10+（实测 3.12）环境可直接运行（宿主机与 AstrBot 容器内均可）。在仓库根目录执行：

```bash
python3 tests/test_logic.py
# 或
python3 -m unittest tests.test_logic -v
```

当前共 **72 个用例**，覆盖：命令 / 参数 / 音质 flag 解析、列表与音频说明文案（含搜索结果不再出现「换音质」）、帮助 / 错误 / 回退文案的中性化检查、序号 / 音质 / 翻页回复解析、多专辑与伪 FLAC 选择、同曲重复英文提示的限流归类、QQ 发送分支（`both` / `auto` / `voice` / `file` 与默认兜底 `both`；含 `voice` 成功与失败回退文件、NapCat 回执超时与明确失败）、QQ 发送顺序（语音/文件全部结束后才出说明文字）、听后提示、换音质回复解析、歌词/完整歌词回复解析、歌词截断标记与排版、可用音质解析、歌词正文提取（含长歌词源提示剥离）、假客户端驱动的完整流程（点歌 → 换 HQ → 看歌词 → 下载 `.lrc` → 切回 MP3 → 不可用档位）以及 `on_any_message` / `/music` 命令分发。预期输出 `Ran 72 tests ... OK`。

协议层（消息格式、按钮 data、实测大小 / sha256、限流与耗时、已知限制）见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。

## ⚠️ 已知限制与注意事项

1. **必须保留已登录用户账号**：Telegram 硬性禁止 bot 与 bot 私聊，前端 bot 无法绕过；session 失效 / 被改密后需重新登录生成。
2. **session 必须独占，不要跨 IP 同时使用**：同一个用户账号 session 同一时刻只应有一个进程使用（插件与 CLI 二选一，不要同时连）；也不要在多台主机 / 容器间共享同一 session 或复制登录态，否则可能触发 Telegram `AuthKeyDuplicated` 导致 session 失效。插件内部以单连接 + 异步锁串行化搜索 / 取歌 / 状态查询，多用户共享同一账号会排队。
3. **取歌账号会产生真实聊天记录**：搜索、取歌与 `/music 状态`（`/vip`）都会出现在该账号与 @VmomoVBot 的私聊里，手机端可见。插件只读取与音乐源的私聊（按发送者 / 会话过滤），不读取其它聊天；`debug=true` 的观察器也只监听音乐源与 `debug_front_bot`。
4. **账号手动操作可能极小概率干扰**：音乐源回复不带 `reply_to`，客户端靠「请求前基线 + 仅音乐源新消息 + 内容特征（页脚回显 query / 按钮 hash）」关联；若同一账号同时在手动搜同一 query 或点同一 hash，极小概率被当作本次回复（结果本身相同，影响很小）。不同 query / hash 不会误抓。
5. **非命令消息按 AstrBot 默认流程处理**：选歌期间的纯序号、`序号 音质`、翻页词、`取消` 由插件处理；其它不带命令前缀的消息（尤其 Telegram 私聊）按 AstrBot 默认行为处理，可能进入 LLM。若只想做点歌机器人，可在 AstrBot 中按需控制 LLM 开关。
6. **群聊行为**：列表发到会话中，全群可见；只有发起者的回复被当作选歌，同一群里多人可各自发起、互不影响。建议用 `allowed_sessions` 只放行需要的群 / 私聊会话，避免无关会话消耗取歌账号。
7. **Telegram 命令菜单**：是否显示命令菜单取决于 AstrBot 命令注册 / BotFather 设置；菜单未列出时直接发送命令仍可使用。
8. **音乐源是第三方服务**：协议、可用音质、会员 / 体验政策与可用性均可能变化或下线；`source_bot` 仅适用于兼容 MusicFinder 协议的音乐源。同曲短时间重复请求可能被音乐源限流（插件已缓存基础 MP3 规避常见场景）；遇到持续超时 / 限流请稍后再试，避免高频刷歌。
9. **版权与合规**：音频来自第三方音乐源（含其自身广告 / 推广），版权归原权利人所有；请仅用于个人合理使用，不要公开分发 / 二次分发。插件不签到、不点广告、不产生付费操作，也不对资源合法性作背书。
10. **QQ 侧依赖 NapCat**：NapCat 未登录 / 掉线时 QQ 侧不可用；需与 AstrBot 共享 `/AstrBot/data`（插件已处理 755 / 644 权限）；QQ 语音 / 文件消息如何展示取决于 NapCat 与 QQ 客户端版本。
11. **其它平台**：QQ（aiocqhttp/NapCat）与 Telegram 是主要路径；其它平台走通用 `File` 发送，是否支持文件取决于 AstrBot 平台适配器，失败会回退文本提示。
12. **听后有效期 30 分钟**：换音质/看歌词/完整 `.lrc` 依赖发送音频时保存的上下文（固定 30 分钟，不可配置）；超时、新搜索或回复「取消」后需重新点歌。切换音质后歌词/完整歌词自动作用到最新源音频消息；`歌词` 依赖源 bot 原地编辑，源若改版可能失效。
13. **歌词是源节选**：聊天框歌词来自源 bot 的节选（并可能含被截断的末行），有歌词时末尾固定追加空行 + `===后续歌词已截断===` + 空行 + 下载入口；源端在歌词末尾追加的下载提示（如「点击下方 📄 图标可下载歌词文件。」「完整歌词较长，请点击 📄 下载歌词文件。」）会被插件剥离，不出现在聊天歌词里；无歌词（源未返回/纯音乐，实测 Candy Bounce）时显示 `（未获取到歌词内容）` 且不追加标记；完整版只通过 `.lrc` 文件提供（内容为 LRC 文本，可能含源站水印/署名行）。`📘`（隐藏歌词）与 `🤍` 收藏未接入。
14. **磁盘占用**：`keep_files=true` 会持续保留音频；无损单首约 24–39 MB，注意下载目录空间。默认 `keep_files=false` 只保留最近成功发送的一首，并按 `file_ttl` 清理残留；`.lrc` 文件存于 `download_dir/lyrics/`，在 `keep_files=false` 时按 `file_ttl` 清理（`keep_files=true` 时不做自动清理）。
15. **版本兼容**：要求 AstrBot `>=4.29,<5`、Telethon `>=1.42,<2`；AstrBot 更高版本若插件 API 变更可能不兼容。Telethon 1.44 生成的 session 在 1.42 环境使用时，须用 `scripts/session_compat.py` 生成 `.t142.session` 兼容副本（见「安装」）。

## 📁 目录结构

```
astrbot_plugin_music_source/
├── main.py                   # AstrBot 插件入口：命令、选歌状态、发送、清理、调试触发器
├── music_source_client.py    # 自包含的音乐源协议客户端（仅依赖 Telethon，含 CLI）
├── metadata.yaml             # 插件元数据（名称、版本、作者、支持平台）
├── _conf_schema.json         # 配置项定义（AstrBot 配置页）
├── requirements.txt          # 第三方依赖（telethon>=1.42,<2）
├── scripts/
│   └── session_compat.py     # Telethon 1.44 → 1.42 session 兼容转换
├── tests/
│   └── test_logic.py         # 离线单测（内置 AstrBot / Telethon 最小桩）
├── docs/
│   └── PROTOCOL.md           # 音乐源协议、实测数据与已知限制
├── LICENSE                   # MIT License
├── .gitignore
└── README.md
```

## 📄 协议文档

[docs/PROTOCOL.md](docs/PROTOCOL.md) 记录了真实后端 @VmomoVBot（MusicFinder）的消息协议与逆向实测：搜索结果与内联按钮格式、取歌路径（`/start id-<hash>` 与回调 `play<hash>`）、音质按钮与实测大小 / sha256、翻页、多专辑与伪 FLAC、积分 / 限流 / 耗时、**歌词（📖 原地编辑）/ 完整 `.lrc`（📄 新发文档）/ 音质切换（按钮直接点、不重发 `/start`）**、客户端接口约定与已知限制（§17 为二期补充）。修改协议解析或排查取歌/歌词异常时请先阅读该文档。

## 🙏 致谢

- 音乐源：[**@VmomoVBot**（MusicFinder）](https://t.me/VmomoVBot) —— 提供 QQ 音乐搜索与音频；公开频道 [t.me/VmoMusic](https://t.me/VmoMusic)。
- 插件框架：[AstrBot](https://github.com/Soulter/AstrBot)
- Telegram 客户端库：[Telethon](https://github.com/LonamiWebs/Telethon)

## 📄 许可证

[MIT License](LICENSE) © 2026 WolfeOvO

## 👤 作者

**WolfeOvO**

- GitHub：[WolfeOvO](https://github.com/WolfeOvO)
- 问题反馈：[Issues](https://github.com/WolfeOvO/astrbot_plugin_music_source/issues)
