# news.readcine.com 编辑标准（2026-11-05：流媒体定档 · 出资源通知）

站点定位：从「影展/奖项时间线」收敛为**「流媒体定档 · 出资源通知」**。只告诉影迷两件事——**这部新片什么时候能在流媒体看**，以及**什么时候已经有可下资源**。

## 核心使命与站点联动
1. **银幕新讯（news）**：主站 —— 官宣流媒体定档日，并全量收录微博采集片库动态（可见更新时间/博主名作来源标注，不设微博原帖入口）；导赏内容已与资讯站合并、取片规则统一，详情页直接展示剧情介绍/创作背景/导演主演等导赏板块，不再外链 guide.readcine.com（2026-12-13 用户定：列表与详情页去微博原帖入口、去导赏外链入口）。匿名访客与普通账号只看资讯与导赏，站长本人（`tonycter@gmail.com`）在前端登录 `readcine-prefs` 后于影片页客户端动态解锁多网盘资源卡片。
2. **电影导赏（guide）**：辅助站 —— 内容已并入资讯站详情页，资讯站不再设导赏外链入口。
3. **电影片库（movie）**：采集与资源后端 —— 浏览器端首页/搜索/影片页可重定向至 `news.readcine.com`，`127.0.0.1:8080` 采集服务、数据库与 `/api/peek` 等内部接口继续保留。

---

## 硬上限
- **不再设每日条数上限**。时间线按 `publishedAt` / `sourcePublishedAt` 倒序；质量闸（口水定档硬过滤、作者/获奖/MUBI 优先）在入库时完成，**绝不用定档/上映日分桶**。
- 代码：`src/lib/data.ts` 的 `shouldAdmitStreaming()` / `streamingQualityScore()`。不再按日配额截断。
- 同一天排序优先级（`eventPriority()`）：
  **出资源通知 > 作者/获奖向定档与已上线 > 其余定档**；口水流媒体在 `shouldAdmitStreaming()` 硬过滤。
- **时间线完全不进影展/奖项/入围/提名卡片**（影片档案页可保留历史奖讯字段；有奖项/作者线索的**定档**可优先展示）。

---

## 只收（KEEP）——两大主轴

### 1. 新片流媒体定档（主轴 A）
- 官方或权威行业媒体公布的确切流媒体上线日期 + 平台（Netflix / Apple TV+ / Max / Prime / Criterion Channel / MUBI / Disney+ / 国内正版平台等）。
- 必须有 `YYYY-MM-DD`；未定档、TBA、空头支票不进时间线（可留在影片页写「尚未公布」）。
- 地区必填：美国区日期只写美国，不得当全球；When To Stream / JustWatch 须用平台官方月单或 Variety、Deadline、The Wrap 二次核对。
- 来源必填：写入 `streaming[].source`；没有可核来源的不落站。
- 选片：**只收新片定档**（上映/首映年 ≥ 当前年−2（近两年新片））；在此之上再优先作者向 / 获奖 / MUBI。`streamingQualityScore` 负分或未达阈值的口水定档（节日片、无导演流水线、纯商业凑数）**不进主列表**（仍可留在影片档）。
- **未来定档**（日期尚未到）以 badge「定档」进时间线；**已到日**以 badge「已上线」进时间线。

### 2. 微博采集片源 / 新片上线 → 站内通知（主轴 B）
- 下列来源与场景均会进入时间线通知：
  - 高质量中字压制或官方数字版释出，有可核来源与时间戳；
  - **电影片库后台**采集并保留有效 HTTPS 分享链接与微博原帖的所有影片条目（按最新微博发帖时间倒序排序；若后续有其他博主补发更新的微博帖，该片自动上移并刷新更新时间与博主展示）。
- **并站范围（2026-12-12）**：微博采集片源不再限死近 7 天或近两年新片，也不按纪录片/短片或未核验豆瓣条目剔除——含老片、纪录片、短片及未核验片名（保留资源原片名，使用稳定 `movie-lib-*` ID，不编造假豆瓣号或年份）；常规流媒体定档（主轴 A）仍维持原有质量闸、近两年年窗与纪录片/剧集排除规则。
- 卡片须带片名、更新时间戳（`更新 MM-DD HH:MM`）与可见微博博主名（多博主保留列表；不只藏在 tooltip 或来源门控后面），不设微博原帖入口（2026-12-13 用户定，博主名/更新时间仅作来源标注）；**禁止对匿名访客或非站长账号输出任何网盘类型、链接计数、提取码、下载提示或「登录后查看」占位**。
- **站长专属资源卡片**：公开静态 HTML 与 `src/data/*.json` **绝不**落网盘 URL 或提取码；仅站长本人（`tonycter@gmail.com`）通过 `.readcine.com` SSO Cookie 或 `readcine-prefs` Bearer 会话在影片页客户端拉取 `/api/prefs/quark-links` 后，才渲染多网盘资源卡片（夸克 / 百度 / 迅雷 / 阿里 / 115 等，按发帖时间倒序）。
- **本阶段通知通道仅站内时间线**（外推邮件/IM 归 P1）。
- 不编造「已出货」；无有效资源或无可核微博原帖则跳过，已知豆瓣错配黑名单与仅英字无中字条目继续跳过。

---

## 不收（DROP）
- ❌ **老电影 / 经典回档流媒体定档**（主轴 A 流媒体定档仍仅收近两年新片；**微博采集片库条目走主轴 B，允许收录老片、纪录片、短片与未核验条目**）。
- ❌ **一切影展/奖项/入围/提名刷屏**（含三大节最高主奖、奥斯卡等；时间线一律不进）。
- ❌ **常规资讯/流媒体定档中的纪录片与剧集**（主轴 A 与常规资讯仍排除纪录片/剧集，人工放行名单与主轴 B 微博采集片库条目除外）。
- ❌ 纯国外线下院线点映/开画（国内看不到）。
- ❌ 小型影展、副奖、观众奖、技术支线、影评人协会奖、WIP/创投。
- ❌ 纯公关式分数波动、票房、宣发炒作、映后掌声；口碑首跨默认不进时间线。
- ❌ 未定档的空头支票（开机、选角传闻、无日期 TBA）。
- ❌ 无中字、无法获取的「资源」传闻。
- ❌ 卡片副标题 / meta 列表与主标题信息重复（平台、日期、地区等只留一处）。

---

## 数据落点
- 流媒体定档 / 上线 → `streaming` 字段，以及 `density-pack.json` / `auteur-news.json` / `wts-streaming-catalog.json` / `won-streaming-catalog.json` / `motn-streaming-catalog.json`
- 自动定档源（2026-11-05）：
  - **When To Stream**：远窗 PVOD / 数字版；`scripts` 侧由 Muse 定时或一次性抓取 → `wts-streaming-catalog.json`
  - **What's on Netflix**：美区 Netflix 近窗日历（公开 JSON-LD）；复跑 `python3 scripts/fetch_whatson_netflix.py` → `won-streaming-catalog.json`；与 WTS/MotN 按同平台同日去重，不清理其它平台远窗
  - **Movie of the Night（Streaming Availability API）**：美区近 ~31 天 Netflix/Disney+/Prime/Apple/Max/Mubi upcoming；复跑 `MOTN_API_KEY=… python3 scripts/fetch_motn_upcoming.py` → `motn-streaming-catalog.json`；不覆盖已有同平台 announced 日期
- 时间线定档卡展示来源标签（中文优先）：由 `streaming[].sourceLabel` 或 `source` URL host 推导（定档追踪 / Netflix上新日历 / 片夜定档 / 片库·微博）；卡片显示为「来源·站名 · 原文/收录时间」
- 出资源通知 → `auteur-news.json`（摘要含「出资源/熟肉/网盘可下」等可识别词，便于 badge 与优先级）
- 奖项 JSON 可保留作影片档案参考，**不得**再进入 `getTimelineEvents()` 时间线
- 不得只改 `film-copy.json`（不含 streaming，改了无效）

---

## 流媒体字段规则（沿用并收紧）
- 只写官方已公布的确切日期 + 平台；未公布写「尚未公布」，不编造。
- `announced` 必须有 `YYYY-MM-DD`；`tba` / `estimated` 不得带日期。
- 平台须在 `src/types/index.ts` 枚举内；`region` 为字符串，不用旧 `regions` 数组。
- 影片页：有日期在上、由近到远；无日期在下。


## 片库全量采集稿源（2026-12-12 升级）
- `python3 scripts/ingest_movie_peek_resources.py --dry-run` 预览；去掉 `--dry-run` 才写数据。连接只来自 `PEEK_SSH_HOST`、`PEEK_SSH_IDENTITY`、`PEEK_API_BASE`（或同名命令行参数，或 `PEEK_CONFIG` 的 KEY=VALUE 文件）。示例见 README，代码里不放真实主机和密钥路径。
- 通过 SSH 在对端读取内网 `/api/movies?group=1&limit=5000` → `/api/movie_detail`，不经过公开 OAuth API，也不在仓库保存密钥（片库 `/api/peek` 仍保留前 8 条供外部只读调用）。单片详情失败重试 2 次后记入报告，不中断整批。`--dry-run` 会列出待本地化的豆瓣与 TMDB 海报。已有 `/posters/` 路径优先于远程海报 URL。
- 导入目录：`src/data/movie-peek-catalog.json`（已核豆瓣用 `movie-douban-<id>` 或规范 id；未核验片名用稳定 `movie-lib-<slug>`，保留原片名且不伪造豆瓣号或年份）；通知：`auteur-news.json`，每个 `filmId` 保留一条资源动态，当有更新的 `posted_at`（含其他博主补帖）时更新 `sourcePublishedAt`、`publishedAt`、`date`、`weiboUrl`、`weiboLabel` 与 `resourceSources`（唯一博主列表，最新在前）。
- 仅拦截 `BLOCKED_DOUBAN_IDS`、无中字的纯英字帖、无可核微博原帖或无任何有效链接的条目；全网盘类型（夸克/百度/迅雷/阿里/115 等）的有效链接均可触发入库，但仅通过 `readcine-prefs` 同步给站长本人（`tonycter@gmail.com`），不落仓库与公开构建产物。
- 公开站点（卡片、事件页、影片页）对所有人可见更新时间戳与微博博主名（来源标注，不设微博原帖跳转入口，2026-12-13 用户定）；仅站长登录后在影片页通过 `OwnerResourceLinks` 客户端加载多网盘资源卡片，匿名 DOM 中零下载文案与占位。离线回归：`python3 scripts/test_movie_peek_resources.py`。
- 定时采集与发布在 ECS 侧按需执行；GitHub Pages 的构建工作流仅基于仓库静态构建。

## 时间线发布时间与排序（2026-11-06）
- 内容按首次发布/入库的 `publishedAt` 倒序；有 `sourcePublishedAt`（源站原文时间）时优先用它排序与展示。旧作者短讯缺精确时间时使用 `auteur-news.date` 的上海发布日。平台 `streaming.date` 只描述上线安排，绝不作为列表排序或主列表日期展示。
- 列表不展示定档日；改为在来源芯片旁展示「原文 M月D日」或仅有入库戳时的「收录 M月D日」。具体平台上线日仍在影片档案查阅。
- 存量流媒体 `publishedAt` 由 Git 中该 filmId/platform/date 首次出现的提交时间回填，不拿定档日或本次构建日冒充；peek 用片库 `posted_at` 写入 `sourcePublishedAt`；WON/MotN 新稿在采集时记录上海时间，重跑不刷新旧稿时间。人工或 WTS 入库必须同时写入首次入库时间，校验会拦截缺值。
- 精选完成后再严格按发布时间排序，不再把资源类型固定置顶。

## 来源与原文时间（2026-11-06）
- 卡片必显可读来源名（中文优先）：片夜定档 / Netflix上新日历 / 定档追踪 / 片库·微博 / 好莱坞报道 等；不堆英文长 URL。
- peek 出资源：`sourceLabel=片库·微博`，`source`/`weiboUrl` 为微博原帖，`sourcePublishedAt`=片库 `posted_at`。

## 英文版生成口径（2026-12-13 瘦身，用户拍板 A→B→C）
- 英文事件页整类不生成；英文站事件链接回退中文事件页，旧 `/en/event/*` 由托管层 301 回 `/event/*`。
- 英文电影页只生成有像样英文简介的（`isIndexableFilmEn`，与 sitemap 口径一致）；无英文页的片，英文站列表链接回退中文电影页，旧 `/en/film/*` 301 回 `/film/*`。
- 事件页「上一篇/下一篇」只传相邻窗口（±25），禁止把全部资讯目录嵌入每页。

## 二轮流媒体定档过滤（2026-12-19 用户定）
- 影片**已经出过资源**（站内有片库·微博资源动态 `movie-peek-*`），或**已完成首轮数字发行**（同一部片更早发布的 announced 数字版/流媒体上线日，在本条定档发布时已经到了，如 PVOD / Apple TV 数字版），之后 Hulu / Netflix / Max / Shudder 等平台的**二轮流媒体定档不再进主时间线**，也不列入「即将上线」。影片页的流媒体栏仍保留该日期。
- 判断时点是这条定档的发布时间（`sourcePublishedAt` / `publishedAt`）：定档发布时还没出资源、首轮上线日也还没到的，照常保留；之后才出资源的，不追溯撤下早先的定档。同一批发布的多平台首发不算二轮。
- 同一部片的重复记录按 `FILM_ALIASES` 归到规范 filmId 再判断（如 `hope-na` → `movie-lib-e895e44a`）。
- **更高画质例外**：只有出现明确更高清/更高规格的新资源或版本时才允许重新上时间线，并且必须写明好在哪里：在该 streaming 行或资源动态上写 `"qualityUpgrade": true` 和 `upgradeNote`（中文，须含 4K / 8K / HDR / 杜比视界 / UHD / 更高清 等规格词），英文可写 `upgradeNoteEn`。只标记不写说明、或说明里没有规格词的，仍按二轮过滤。卡片标题追加「· 升级说明」，badge 显示「画质升级 / Quality upgrade」。**不得编造未经核实的画质升级**。
- 代码：`src/lib/secondRun.ts`（`secondRunReason()` / `admitsStreamingToTimeline()` / `isVerifiedQualityUpgrade()`），接入 `src/lib/data.ts` 的 `getTimelineEvents()` 与 `getComingSoonReleases()`。回归：`node scripts/test-second-run.cjs`。
- 实例：《峡湾》11/24 已 Apple TV 数字发行、12/18 已出资源 → 12/19 收录的 Hulu 2027-01-29 不进时间线；罗泓轸《希望》10/14 已出资源 → Hulu 2027-01-22 不进时间线。两者都不是画质升级。
- 入库时同样遵守：WTS / WON / MotN 抓到的定档若属于上述二轮，不要为它新建影片条目或重复条目；可以挂在规范影片的 `streaming` 里留档，但不要标 `qualityUpgrade`，除非确有可核的更高规格版本。
