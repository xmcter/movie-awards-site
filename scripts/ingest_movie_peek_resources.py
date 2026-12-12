#!/usr/bin/env python3
"""Import Weibo-collected movie-library resource notices without persisting download secrets.

SSH reaches an on-host HTTP API because the public API requires OAuth. The
script never opens the key file itself; OpenSSH does. --dry-run fetches and
reports but changes no files. Dates are Asia/Shanghai.

Connection settings have no live defaults in this file. Export them, point
PEEK_CONFIG at a KEY=VALUE file, or pass flags. These examples are
placeholders for the docs, not a deployment:

    PEEK_SSH_HOST=user@203.0.113.10
    PEEK_SSH_IDENTITY=~/.ssh/id_ed25519
    PEEK_API_BASE=http://127.0.0.1:8080

--ssh-host, --identity, and --api-base override the environment and
PEEK_CONFIG. PEEK_CONFIG fills a variable only when that variable is unset.

Merge behavior (2026-12-12):
- Reads the full grouped Weibo library (/api/movies?group=1&limit=...) rather
  than only /api/peek's latest 8, without 7-day, year-window, documentary, or
  unverified-identity exclusions.
- Tracks latest valid Weibo post timestamp and unique bloggers per film,
  moving existing notices up when a newer post arrives.
- Unverified identities receive stable movie-lib-<slug> IDs using the
  resource site's cleaned title (no fake Douban IDs or fabricated years).
- Still enforces BLOCKED_DOUBAN_IDS, English-only without Chinese subs,
  valid eligible resources, and zero pan URL / passcode persistence.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import time
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SHANGHAI = ZoneInfo("Asia/Shanghai")
CATALOGS = [
    "films.json", "major-awards.json", "more-catalog.json", "extra-catalog.json",
    "density-pack.json", "wts-streaming-catalog.json", "won-streaming-catalog.json",
    "motn-streaming-catalog.json", "movie-peek-catalog.json",
]
# Existing curated catalog calls this film 可能的爱情; preserve its canonical ID.
# 36808876 is 《奥德赛》; the curated catalog already has it as the-odyssey.
# 37168181 is 《峡湾》 (Fjord); the curated catalog already has it as fjord
# (year 2026 there; detail page reports 2025, so title+year match misses).
KNOWN_FILM_IDS = {"36847425": "possible-love", "36808876": "the-odyssey", "37168181": "fjord"}
# Detail-page Douban mismatches confirmed by editorial review: the download
# site's detail page pairs these Douban IDs with a different film's resource.
# 36011202 is 《复仇者联盟5：毁灭日》 (2026-12-18) but the detail page pairs
# it with a 《复仇者联盟4：终局之战》 (2019) resource; the 2019 original is
# outside the new-film year window and the Encore cut already has a WTS entry.
# Skip until the detail page is corrected. (2026-11-15)
# 34429795 is 《米奇17号》 (Mickey 17, 2025) but the detail page pairs it
# with a 《编号24》 (Nr. 24, 2024) resource; title and metadata point to two
# different films. Skip until the detail page is corrected. (2026-11-21)
BLOCKED_DOUBAN_IDS = {"36011202", "34429795", "38197570"}
RESOURCE = re.compile(r"出资源|已出源|已上线|熟肉|网盘|可下|WEB-DL|BDRip|压制|数字版流出", re.I)
ENGLISH_ONLY = re.compile(r"英字|英文字幕|无中字|无字幕|生肉", re.I)
CHINESE_SUBS = re.compile(r"中字|中文字幕|官中|中英字幕|简繁|内封简|内嵌中", re.I)
# Hosts film_from_meta may store, and the localization loop may download.
REMOTE_POSTER_HOSTS = frozenset({
    "img1.doubanio.com", "img2.doubanio.com", "img3.doubanio.com",
    "img9.doubanio.com", "image.tmdb.org",
})
ENV_SSH_HOST = "PEEK_SSH_HOST"
ENV_SSH_IDENTITY = "PEEK_SSH_IDENTITY"
ENV_API_BASE = "PEEK_API_BASE"
CONFIG_ENV = "PEEK_CONFIG"
CONFIG_KEYS = frozenset({ENV_SSH_HOST, ENV_SSH_IDENTITY, ENV_API_BASE})
# Extra attempts after the first SSH/curl failure. One film then stops;
# the rest of the batch continues.
FETCH_RETRIES = 2
DEFAULT_GROUP_LIMIT = 5000
_TIME_PREFIX_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?")
_LEADING_EMOJI_RE = re.compile(
    r"^[\s🔥✨🎬🎥🎞📽🍿📺🌟⭐🏆🥇🥈🥉📌📍🆕▶►🎉💥⚡💎👑❤️"
    r"\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]+"
)
_COUNTRIES_PATTERN = (
    r"中国(?:大陆|香港|台湾)?|香港|台湾|美国|英国|法国|德国|日本|韩国|意大利|西班牙|俄罗斯|苏联|"
    r"瑞典|挪威|丹麦|芬兰|冰岛|黑山|波兰|捷克|匈牙利|奥地利|瑞士|比利时|荷兰|葡萄牙|希腊|"
    r"土耳其|伊朗|印度|巴西|阿根廷|墨西哥|加拿大|澳大利亚|新西兰|爱尔兰|罗马尼亚|保加利亚|"
    r"塞尔维亚|克罗地亚|乌克兰|以色列|埃及|摩洛哥|泰国|越南|菲律宾|马来西亚|新加坡|印尼|"
    r"智利|哥伦比亚|秘鲁|古巴|格鲁吉亚|亚美尼亚|立陶宛|拉脱维亚|爱沙尼亚|斯洛伐克|"
    r"斯洛文尼亚|北马其顿|波黑|阿尔巴尼亚|突尼斯|阿尔及利亚|塞内加尔|尼日利亚|南非|"
    r"巴基斯坦|孟加拉|斯里兰卡|尼泊尔|不丹|蒙古|哈萨克斯坦|乌兹别克斯坦|吉尔吉斯斯坦|"
    r"黎巴嫩|巴勒斯坦|叙利亚|约旦|伊拉克|沙特|阿联酋|卡塔尔"
)
_AWARD_PREFIX_RE = re.compile(
    r"^(?:第[0-9一二三四五六七八九十百千]+届.*?(?:奖|电影节|影节|影展|竞赛|单元|提名|入围|获奖)"
    r"|(?:奥斯卡|戛纳|柏林|威尼斯|金球|金马|金像|金鸡|百花|华表|凯撒|戈雅|圣塞|洛迦诺|"
    r"卡罗维发利|东京|釜山|上海|多伦多|圣丹斯|美国国家影评人|影评人协会|独立精神|哥谭|"
    r"欧洲电影|英国电影学院).*?(?:奖|电影节|影节|影展|竞赛|单元|提名|入围|获奖|最佳)"
    r"|最佳(?:影片|电影|剧情片|国际影片|外语片|动画|纪录|实验|短片|导演|男主角|女主角|"
    r"男配角|女配角|编剧|摄影|新导演|处女作).*)"
)
_BADGE_BRACKET_RE = re.compile(
    rf"^(?:\d{{4}}(?:[^\s]{{0,6}}(?:新片|电影|佳作|推荐|高分))?|豆瓣\s*[\d.]+分?|IMDb\s*[\d.]+|"
    r"高清|超清|蓝光|自压|自译|首发|补档|新片|推荐|高分推荐|高分|经典|纪录片|短片|动画|获奖|入围|提名|"
    r"(?:高分|年度|必看|冷门|小众|经典|获奖)?(?:新片|佳作|推荐)|"
    rf"(?:{_COUNTRIES_PATTERN})(?:[\s/·,，、:：].*)?|"
    r"(?:导演|主演|编剧|制片|国家|地区|语言|类型|片长|年份|豆瓣|IMDb)\s*[:：].*)$",
    re.I,
)
_CLOSED_META_PAREN_RE = re.compile(
    rf"\s*[（(]\s*(?:(?:{_COUNTRIES_PATTERN})(?:[\s/·,，、:：]+[^）)]*)?|"
    r"(?:导演|主演|编剧|制片)\s*[:：][^）)]+|"
    r"第[0-9一二三四五六七八九十百千]+届[^）)]*|"
    r"(?:中[\u4e00-\u9fff]{1,2}双字|[\u4e00-\u9fff]{1,5}语字幕|中字|双字|英字|生肉|熟肉|无字|官中|简繁|"
    r"4[kK]|HDR|1080[pP]?|(?:全面|精校)?注释版|(?:正式|精校)?修订版|未删减版|无删减版|完整版|修复版))\s*[）)]\s*$"
)
_CN_TAG_BODY = (
    r"(?:内嵌|内封|外挂|特效|官方|精校|自压|简繁|双语)*"
    r"(?:[\u4e00-\u9fff]{1,5}语|中[英法德日韩意西俄葡瑞丹挪波荷泰越阿希土印文简繁]?|双语|简繁|官方|外挂|内封|内嵌|特效|纯|无)?字幕"
    r"|(?:内嵌|内封|外挂|官方|精校|自压|硬|软)?"
    r"(?:中[\u4e00-\u9fff]{1,2}双字|双语双字|简繁双字|双字|中字|英字|无字|生肉|熟肉|官中|简中|繁中|简繁|中英|简英|繁英)"
    r"|内嵌|内封|外挂|手慢无|秒存|速存|自压|自译|特效字幕"
    r"|中[英法德日韩意西俄葡瑞丹挪波荷泰越阿希土印粤]|国[英粤]|粤语|国语"
    r"|(?:[\u4e00-\u9fff]{0,5}(?:注释|修订|校对|精校|精译|精翻|翻译|压制|修复|剪辑|删减|洗|自压|蓝光|原盘|高码|高码率|字幕)|"
    r"正式|完整|加长|公映|终极|珍藏|典藏|流媒体|数字|导剪|重制|试映|流出|新译)版"
)
_LATIN_TAG_BODY = (
    r"(?i:hdr(?:10\+?)?|uhd|dolby\s*vision|[48]k|2160p|1080(?:\+|p)?|720p|"
    r"web[-_ ]?dl|webrip|bdrip|blu[-_ ]?ray|remux|dvdrip|hdtv|hevc|x265|x264|h\.?265|h\.?264|10bit)"
)
_TAG_BOUNDARY = r"(?:\s+|[，,、/]\s*|(?<=[》）】\]]))"
_TAG_SPLIT_RE = re.compile(
    rf"(?:{_TAG_BOUNDARY}(?:{_CN_TAG_BODY})(?=\s|$|[，,、/（(【\[：:\+]|第\d+)"
    rf"|{_TAG_BOUNDARY}(?:{_LATIN_TAG_BODY})(?=\s|$|[，,、/（(【\[：:\+]|[^\x00-\x7F])"
    rf"|(?<=[\u4e00-\u9fff》）】\]])"
    r"(?:中[英法德日韩意西俄葡瑞丹挪波荷泰越阿希土印]双字|全面注释版|正式修订版|1080[pP]|2160[pP])"
    r"(?=\s|$|[，,、/（(【\[：:\+]|第\d+|[^\x00-\x7F]))"
)
_LEADING_TAG_RE = re.compile(rf"^(?:{_CN_TAG_BODY}|{_LATIN_TAG_BODY})\s+(?=\S)")
_STANDALONE_TAG_RE = re.compile(rf"^(?:{_CN_TAG_BODY}|{_LATIN_TAG_BODY})$")
_GENRE_TAIL_WORDS = (
    r"(?:剧情片|纪录片|动画片|惊悚片|悬疑片|犯罪片|喜剧片|动作片|恐怖片|"
    r"爱情片|科幻片|奇幻片|战争片|文艺片|实验片|公路片|传记片|灾难片|武侠片|歌舞片|历史片|"
    r"家庭片|青春片|微电影|实验电影|独立电影|艺术电影|佳作|神作|力作)"
)
_GENRE_TAIL_RE = re.compile(rf"\s+[\u4e00-\u9fff]+{_GENRE_TAIL_WORDS}$")
_COMMA_BLURB_TAIL_RE = re.compile(
    rf"^(?:灵感(?:源自|来自|来源于)?|推荐|力荐|强烈推荐|必看|豆瓣|说明|改编|执导|"
    r"讲述|故事(?:讲述|发生|围绕|聚焦)|本片|影片|一部|年度(?:十佳|最佳|必看|黑马|神作|佳作)|"
    r"根据.{0,20}改编|由.{0,20}(?:执导|主演|导演)|(?:导演|主演|编剧)\s*[:：]?|"
    r"评分|高分|IMDb(?:\s*[:：]?\s*[\d.]|\b)|烂番茄|提示|简介|附\s*[:：]|注\s*[:：]|"
    r"(?:获|荣膺|斩获|入围|提名|角逐|献映|首映|展映).*(?:奖|电影节|影展|戛纳|柏林|威尼斯|奥斯卡|金球|金马|金像|主竞赛|单元)|"
    rf"[\u4e00-\u9fff]*{_GENRE_TAIL_WORDS}(?=$|[，,])|"
    r"(?:(?i:4k|1080|uhd|hdr)|中字|双字|中法|中德|中日|中英|生肉|熟肉)(?=\s|$|[，,、/]|[^\x00-\x7F]))"
)


class FetchFailed(Exception):
    """SSH/curl or JSON parse failed after the retry budget."""

    def __init__(self, message: str, attempts: int):
        super().__init__(message)
        self.message = message
        self.attempts = attempts


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def weibo_url(value):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value.strip())
        if (url.scheme == "https" and url.hostname in {"m.weibo.cn", "weibo.com", "www.weibo.com"}
                and not url.username and not url.password and not url.port and url.path.strip("/")):
            # Tracking query strings/fragments are not needed to reach a post.
            return f"https://{url.hostname}{url.path}"
    except ValueError:
        pass
    return None


def _strip_unclosed_trailing_parens(value: str) -> str:
    """Drop truncated/unclosed trailing parentheticals (e.g. ' (Morgenk', '（法国 埃里克')."""
    for pattern in (r"\s*（[^）]*$", r"\s*\([^)]*$", r"\s*［[^］]*$", r"\s*\[[^\]]*$"):
        while True:
            stripped = re.sub(pattern, "", value)
            if stripped == value:
                break
            value = stripped
    return value


def _strip_closed_meta_parens(value: str) -> str:
    """Drop closed trailing parentheticals containing country/director/subtitle/edition paste."""
    while True:
        stripped = _CLOSED_META_PAREN_RE.sub("", value)
        if stripped == value:
            break
        value = stripped
    return value


def _clean_title_tail(value: str) -> str:
    """Clean tags, unclosed/metadata parens, blurbs, and colon director tails."""
    value = _LEADING_EMOJI_RE.sub("", value).strip(" 《》「」『』")
    while True:
        stripped = _LEADING_TAG_RE.sub("", value)
        if stripped == value:
            break
        value = stripped.strip()
    value = _strip_unclosed_trailing_parens(value)
    value = _strip_closed_meta_parens(value)
    parts = _TAG_SPLIT_RE.split(value, maxsplit=1)
    had_tag = len(parts) > 1
    value = parts[0]
    value = re.sub(r"\s*tt\d{5,}\d*", "", value, flags=re.I)
    value = re.sub(
        r"\s*[｜|]\s*(?:豆瓣|\d{4}\b|[\u4e00-\u9fff]{1,5}语字幕|中字|双字|4[kK]|1080|HDR|UHD).*$",
        "",
        value,
    )
    if had_tag:
        value = re.sub(r"\s+(?:第\d+[集期]?|EP?\d+)\s*$", "", value, flags=re.I)
    value = re.sub(r"\s+第[0-9一二三四五六七八九十百千]+届.*$", "", value)
    value = re.sub(r"\s+(?:豆瓣|IMDb)\s*[:：]?\s*[\d.]+分?.*$", "", value, flags=re.I)
    for match in re.finditer(r"[，,]", value):
        head = value[:match.start()].strip()
        tail = value[match.end():].strip()
        if head and (_COMMA_BLURB_TAIL_RE.match(tail) or had_tag):
            value = head
            break
    value = _GENRE_TAIL_RE.sub("", value)
    value = _strip_closed_meta_parens(value)
    trailing_stripped = re.sub(r"\s+(?:双字|中英双字|中字|无字|生肉|影片)\s*$", "", value)
    if trailing_stripped != value:
        value = re.sub(r"\s+(?:第\d+[集期]?|EP?\d+)\s*$", "", trailing_stripped, flags=re.I)
    # 「片名 : 导演」是资源站粘贴，不是片名词。英文冒号副标题（含拉丁字母）保留；重复出现时剥干净。
    while True:
        stripped = re.sub(r"\s+[:：]\s*(?!.*[A-Za-z])[^:：]{1,16}\s*[:：]?\s*$", "", value)
        if stripped == value:
            break
        value = stripped
    value = re.sub(r"\s*\+\s*$", "", value)  # split at " 4K" leaves "片名 +" residue
    return re.sub(r"\s+", " ", value).strip(" :：、,，《》「」『』")


def _is_meta_bracket(inner: str) -> bool:
    """True when bracket contents are awards, tags, years, or country/crew metadata."""
    cleaned = _LEADING_EMOJI_RE.sub("", inner).strip(" 《》「」『』")
    if not cleaned:
        return True
    if _AWARD_PREFIX_RE.match(cleaned) or _BADGE_BRACKET_RE.match(cleaned) or _STANDALONE_TAG_RE.match(cleaned):
        return True
    return not _clean_title_tail(cleaned)


def clean_title(value):
    value = _LEADING_EMOJI_RE.sub("", str(value or "")).strip(" 《》「」『』")
    if not value:
        return ""
    if "【" in value:
        # Strip metadata/badge 【...】 first when non-empty title text exists outside.
        without_meta = re.sub(
            r"【([^【】]*)】",
            lambda m: " " if _is_meta_bracket(m.group(1)) else m.group(0),
            value,
        )
        without_meta = re.sub(r"\s+", " ", without_meta).strip()
        if without_meta:
            value = without_meta
        closed = re.search(r"【([^【】]+)】", value)
        if closed:
            value = closed.group(1)
        elif "【" in value:
            before, tail = value.split("【", 1)
            cleaned_tail = _clean_title_tail(tail)
            if not before.strip():
                return cleaned_tail
            if not cleaned_tail or (not _AWARD_PREFIX_RE.match(before.strip()) and _is_meta_bracket(tail)):
                return _clean_title_tail(before)
            return cleaned_tail
    else:
        award_guillemet = re.match(r"^([^《》]+?)《([^《》]+)(?:》.*)?$", value)
        if award_guillemet and _AWARD_PREFIX_RE.match(award_guillemet.group(1).strip()):
            value = award_guillemet.group(2)
    return _clean_title_tail(value)


def clean_synopsis(value):
    text = safe_text(value).replace("\uFFFC", "").strip()
    if not text:
        return ""
    text = re.sub(r"^.*?自压(?:官方)?\S*双字\s*最新\s*", "", text).strip()
    if re.search(r"WEB[-_ ]?DL|1080p|2160p|无字\s*[｜|]", text, re.I):
        return ""
    if re.search(r"导演\s*[:：]", text) and re.search(r"主演\s*[:：]", text):
        return ""
    return text


def normalized(value):
    return re.sub(r"[\W_]", "", value).casefold()


def strings(value):
    return [safe_text(x) for x in value if safe_text(x)] if isinstance(value, list) else []


def safe_text(value):
    """Do not import source blobs containing download links or passcodes."""
    if not isinstance(value, str):
        return ""
    if re.search(r"https?://|提取码|提取密码|passcode", value, re.I):
        return ""
    return value.strip()


def stable_lib_film_id(title: str) -> str:
    """Deterministic lowercase ASCII film slug for unverified library entries."""
    raw = re.sub(r"\s+", " ", str(title or "").strip(" 《》"))
    clean = clean_title(raw) or raw
    ascii_part = re.sub(r"[^a-z0-9]+", "-", clean.lower()).strip("-")[:32].strip("-")
    digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:8]
    return f"movie-lib-{ascii_part}-{digest}" if ascii_part else f"movie-lib-{digest}"


def parse_ts(value) -> float | None:
    s = value.strip() if isinstance(value, str) else ""
    if not s:
        return None
    if re.search(r"[T ].*(?:Z|[+-]\d{2}:?\d{2})$", s):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=SHANGHAI)
            return dt.timestamp()
        except ValueError:
            pass
    m = _TIME_PREFIX_RE.match(s)
    if m:
        try:
            dt = datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)),
                int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0),
                tzinfo=SHANGHAI,
            )
            return dt.timestamp()
        except ValueError:
            return None
    try:
        dt = parsedate_to_datetime(s)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=SHANGHAI)
        return dt.timestamp()
    except Exception:
        return None


def to_shanghai_iso(value) -> str:
    ts = parse_ts(value)
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts, tz=SHANGHAI).isoformat(timespec="seconds")


def is_local_poster_path(value):
    return isinstance(value, str) and value.startswith("/posters/")


def is_http_url(value):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value.strip())
    except ValueError:
        return False
    return url.scheme in {"http", "https"} and bool(url.hostname)


def is_allowed_remote_poster(value):
    """Douban image hosts and image.tmdb.org only."""
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value.strip())
    except ValueError:
        return False
    return url.scheme == "https" and url.hostname in REMOTE_POSTER_HOSTS


def localize_poster_plan(films):
    """Films whose poster is still a Douban or TMDB URL, plus the local target."""
    plan = []
    for film in films:
        remote = film.get("poster")
        film_id = film.get("id")
        if not isinstance(film_id, str) or not film_id or not is_allowed_remote_poster(remote):
            continue
        title = film.get("title")
        plan.append({
            "filmId": film_id,
            "title": title if isinstance(title, str) else "",
            "remote": remote,
            "local": f"/posters/{film_id}.jpg",
        })
    return plan


def merge_film(imported, new_film):
    """Overlay non-empty incoming fields. A remote poster must not replace /posters/."""
    updates = {k: v for k, v in new_film.items() if v and k != "streaming"}
    if is_local_poster_path(imported.get("poster")) and is_http_url(updates.get("poster")):
        updates.pop("poster", None)
    return {**imported, **updates}


def localize_douban_poster(film_id: str, poster_url: str, identity: str, ssh_host: str) -> str | None:
    """Download a Douban or TMDB poster via SSH (this box often gets 418)."""
    if not is_allowed_remote_poster(poster_url):
        return None
    out = ROOT / "public" / "posters" / f"{film_id}.jpg"
    if out.exists() and out.stat().st_size > 2000:
        return f"/posters/{film_id}.jpg"
    remote = f"/tmp/news-poster-{film_id}.jpg"
    referer = (
        "https://www.themoviedb.org/"
        if urlsplit(poster_url).hostname == "image.tmdb.org"
        else "https://movie.douban.com/"
    )
    cmd = [
        "ssh", "-i", str(Path(identity).expanduser()), "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=yes", ssh_host,
        (
            "curl -fsS --max-time 30 -A "
            + shlex.quote("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            + " -H "
            + shlex.quote(f"Referer: {referer}")
            + " -o "
            + shlex.quote(remote)
            + " "
            + shlex.quote(poster_url)
        ),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
        out.parent.mkdir(parents=True, exist_ok=True)
        pull = [
            "scp", "-i", str(Path(identity).expanduser()), "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=yes", f"{ssh_host}:{remote}", str(out),
        ]
        subprocess.run(pull, check=True, capture_output=True, text=True, timeout=60)
        if out.exists() and out.stat().st_size > 2000:
            return f"/posters/{film_id}.jpg"
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None
    return None


def _extract_year(meta) -> int | None:
    year_string = str((meta or {}).get("year") or "").strip()
    if re.fullmatch(r"\d{4}", year_string):
        y = int(year_string)
        if 1888 <= y <= 2100:
            return y
    for pub in (meta or {}).get("pubdate") or []:
        m = re.match(r"^(\d{4})\b", str(pub or "").strip())
        if m:
            y = int(m.group(1))
            if 1888 <= y <= 2100:
                return y
    return None


def film_from_meta(meta, film_id, title, year):
    film = {
        "id": film_id, "title": title,
        "synopsis": clean_synopsis(meta.get("intro")),
        "directors": strings(meta.get("directors")),
        "cast": strings(meta.get("actors")), "genres": strings(meta.get("genres")),
        "country": strings(meta.get("countries")), "streaming": [],
    }
    if year is not None:
        film["year"] = year
    original = safe_text(meta.get("original_title"))
    if original and original != title:
        film["titleEn"] = original
    poster = meta.get("poster", "")
    if is_allowed_remote_poster(poster):
        film["poster"] = poster
    runtime = re.search(r"\d+", " ".join(strings(meta.get("durations"))))
    if runtime:
        film["runtime"] = int(runtime.group())
    return film


def _resolve_film_id(douban: str, title: str, year: int | None, by_id: dict) -> str:
    if douban.isdigit():
        known = KNOWN_FILM_IDS.get(douban)
        if known:
            return known
        douban_fid = f"movie-douban-{douban}"
        if douban_fid in by_id:
            return douban_fid
        if year is not None:
            match = next(
                (f for f in by_id.values()
                 if f.get("year") == year and normalized(f.get("title", "")) == normalized(title)),
                None,
            )
            if match:
                return match["id"]
        return douban_fid
    if year is not None:
        match = next(
            (f for f in by_id.values()
             if f.get("year") == year and normalized(f.get("title", "")) == normalized(title)),
            None,
        )
        if match:
            return match["id"]
    lib_match = next(
        (f for f in by_id.values()
         if str(f.get("id", "")).startswith("movie-lib-")
         and normalized(f.get("title", "")) == normalized(title)),
        None,
    )
    if lib_match:
        return lib_match["id"]
    return stable_lib_film_id(title)


def plan_ingest(peek, details, data_dir, day, min_year=None, *, failed_detail_titles=None):
    # min_year is kept as an optional parameter for caller compatibility; the
    # Weibo merge path admits all years, documentaries/shorts, and unverified titles.
    del min_year
    failed_detail_titles = set(failed_detail_titles or ())
    catalog_path = data_dir / "movie-peek-catalog.json"
    catalog = read_json(catalog_path) if catalog_path.exists() else {"films": [], "ceremonies": []}
    news = read_json(data_dir / "auteur-news.json")
    all_films = []
    for name in CATALOGS:
        path = data_dir / name
        if path.exists():
            data = read_json(path)
            all_films.extend(data if isinstance(data, list) else data.get("films", []))
    by_id = {f["id"]: f for f in reversed(all_films)}
    first_resource = {}
    for item in news:
        if RESOURCE.search(f'{item.get("summary", "")} {item.get("detail", "")}'):
            first_resource.setdefault(item["filmId"], item)
    report = {
        "date": day,
        "timezone": "Asia/Shanghai",
        "peek_count": len(peek),
        "films_added": 0,
        "films_updated": 0,
        "news_added": 0,
        "news_updated": 0,
        "weibo_backfilled": 0,
        "added": [],
        "updated": [],
        "skipped": [],
    }
    for row in peek:
        raw_title = row.get("title", "")

        def skip(reason):
            report["skipped"].append({"title": raw_title, "reason": reason})

        if raw_title in failed_detail_titles:
            skip("detail fetch failed")
            continue
        detail = details.get(raw_title) or {}
        meta = detail.get("meta") or {}
        if detail.get("success") is not True:
            skip("detail lookup unsuccessful")
            continue
        douban = str(meta.get("douban_id") or row.get("douban_id") or "").strip()
        if douban in BLOCKED_DOUBAN_IDS:
            skip("known detail-page Douban mismatch; held for editorial review")
            continue
        title = clean_title(safe_text(meta.get("title"))) or clean_title(safe_text(raw_title))
        if not title:
            skip("empty title after cleanup")
            continue
        year = _extract_year(meta)
        links = [link for link in detail.get("links", []) if (link.get("status") or "valid") == "valid"]
        # Do not promise Chinese subtitles where the source explicitly says otherwise.
        if ENGLISH_ONLY.search(raw_title):
            links = [link for link in links if CHINESE_SUBS.search(link.get("title") or "")]
        if not links:
            skip("no valid eligible resource (English-only/unavailable)")
            continue
        candidates = [link for link in links if weibo_url(link.get("weibo_url"))]
        if not candidates:
            skip("no verified Weibo original post")
            continue

        # Sort eligible Weibo links newest-first by original post time so the
        # latest blogger and timestamp always win.
        indexed = list(enumerate(candidates))
        indexed.sort(key=lambda pair: (
            parse_ts(pair[1].get("created_at") or "") is None,
            -(parse_ts(pair[1].get("created_at") or "") or 0.0),
            pair[0],
        ))
        candidates = [pair[1] for pair in indexed]
        source = candidates[0]
        latest_weibo = weibo_url(source["weibo_url"])
        resource_sources = []
        for link in candidates:
            lbl = safe_text(link.get("source"))
            if lbl and lbl not in resource_sources:
                resource_sources.append(lbl)
        latest_blogger = resource_sources[0] if resource_sources else "微博原帖"

        posted_raw = str(source.get("created_at") or row.get("posted_at") or row.get("updated_at") or "").strip()
        src_iso = to_shanghai_iso(posted_raw)
        if not src_iso:
            src_iso = to_shanghai_iso(str(row.get("posted_at") or row.get("updated_at") or ""))
        if not src_iso:
            src_iso = datetime.now(SHANGHAI).isoformat(timespec="seconds")
        src_ts = parse_ts(src_iso)

        film_id = _resolve_film_id(douban, title, year, by_id)
        new_film = film_from_meta(meta, film_id, title, year)
        imported = next((f for f in catalog["films"] if f["id"] == film_id), None)
        if imported is not None:
            merged = merge_film(imported, new_film)
            if merged != imported:
                imported.update(merged)
                report["films_updated"] += 1
        elif film_id not in by_id:
            catalog["films"].append(new_film)
            by_id[film_id] = new_film
            report["films_added"] += 1

        film_title = by_id[film_id]["title"]
        existing_news = first_resource.get(film_id)
        if existing_news is not None:
            old_iso = existing_news.get("sourcePublishedAt") or existing_news.get("publishedAt") or ""
            old_ts = parse_ts(old_iso)
            is_newer = src_ts is not None and old_ts is not None and src_ts > old_ts
            if is_newer:
                existing_news["sourcePublishedAt"] = src_iso
                existing_news["publishedAt"] = src_iso
                existing_news["date"] = src_iso[:10]
                existing_news["weiboUrl"] = latest_weibo
                existing_news["weiboLabel"] = latest_blogger
                existing_news["source"] = latest_weibo
                existing_news["sourceLabel"] = "片库·微博"
                if str(existing_news.get("id", "")).startswith("movie-peek-"):
                    existing_news["summary"] = f"《{film_title}》已上线"
                    existing_news["detail"] = ""
                if resource_sources:
                    existing_news["resourceSources"] = resource_sources
                report["news_updated"] += 1
                report["updated"].append({
                    "filmId": film_id,
                    "title": film_title,
                    "weiboUrl": latest_weibo,
                    "sourcePublishedAt": src_iso,
                })
                continue

            touched = False
            if not existing_news.get("weiboUrl"):
                existing_news["weiboUrl"] = latest_weibo
                existing_news["weiboLabel"] = latest_blogger
                touched = True
            if not existing_news.get("sourceLabel"):
                existing_news["sourceLabel"] = "片库·微博"
                touched = True
            if not existing_news.get("source") and existing_news.get("weiboUrl"):
                existing_news["source"] = existing_news["weiboUrl"]
                touched = True
            if not existing_news.get("sourcePublishedAt"):
                existing_news["sourcePublishedAt"] = src_iso
                existing_news["publishedAt"] = src_iso
                touched = True
            if resource_sources and existing_news.get("resourceSources") != resource_sources:
                existing_news["resourceSources"] = resource_sources
                touched = True
            if touched:
                report["weibo_backfilled"] += 1
            else:
                skip("resource notice already up to date")
            continue

        notice = {
            "id": f"movie-peek-{film_id}-first-resource",
            "filmId": film_id,
            "publishedAt": src_iso,
            "sourcePublishedAt": src_iso,
            "date": src_iso[:10],
            "kind": "release",
            "summary": f"《{film_title}》已上线",
            "detail": "",  # 不生成网盘类型、入口指南或可用性免责声明
            "sourceLabel": "片库·微博",
            "source": latest_weibo,
            "weiboUrl": latest_weibo,
            "weiboLabel": latest_blogger,
        }
        if resource_sources:
            notice["resourceSources"] = resource_sources
        news.append(notice)
        first_resource[film_id] = notice
        report["news_added"] += 1
        report["added"].append({"filmId": film_id, "title": film_title, "weiboUrl": notice["weiboUrl"]})
    return catalog, news, report


def short_fetch_error(exc: Exception) -> str:
    """Operator-facing fetch error without the SSH command or key path."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return "ssh/curl timed out"
    if isinstance(exc, json.JSONDecodeError):
        return "response was not JSON"
    if isinstance(exc, subprocess.CalledProcessError):
        text = (exc.stderr or exc.stdout or "").strip()
        lines = text.splitlines()
        tail = lines[-1] if lines else f"exit {exc.returncode}"
        return f"ssh/curl failed: {tail}"[:300]
    text = str(exc).strip() or type(exc).__name__
    return text[:300]


def call_with_retries(fn, retries=FETCH_RETRIES, pause_seconds=0):
    """Call fn. After `retries` extra attempts, raise FetchFailed."""
    attempts = retries + 1
    last_message = "fetch failed"
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as exc:
            last_message = short_fetch_error(exc)
            if attempt >= attempts:
                raise FetchFailed(last_message, attempts) from exc
            if pause_seconds:
                time.sleep(pause_seconds)
    raise FetchFailed(last_message, attempts)


def fetch_api(path, args):
    url = args.api_base.rstrip("/") + path
    cmd = ["ssh", "-i", str(Path(args.identity).expanduser()), "-o", "BatchMode=yes",
           "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=yes", args.ssh_host,
           "curl -fsS --max-time 30 " + shlex.quote(url)]

    def once():
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=50)
        return json.loads(result.stdout)

    return call_with_retries(once, retries=FETCH_RETRIES, pause_seconds=1)


def load_details(titles, fetch_one, max_workers=3):
    """Fetch each title. A failed title is reported and does not cancel the others."""

    def wrapped(title):
        try:
            return title, fetch_one(title), None
        except FetchFailed as exc:
            return title, None, {"title": title, "error": exc.message, "attempts": exc.attempts}
        except Exception as exc:
            return title, None, {"title": title, "error": short_fetch_error(exc), "attempts": 1}

    details = {}
    failures = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for title, payload, error in pool.map(wrapped, titles):
            if error:
                failures.append(error)
            else:
                details[title] = payload
    return details, failures


def apply_config_file():
    """Fill unset PEEK_* variables from PEEK_CONFIG. Does not override the environment."""
    path = (os.environ.get(CONFIG_ENV) or "").strip()
    if not path:
        return
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise SystemExit(f"{CONFIG_ENV} is not a file: {path}")
    for raw in file_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key in CONFIG_KEYS and value and key not in os.environ:
            os.environ[key] = value


def require_setting(cli_value, env_name):
    value = (cli_value or os.environ.get(env_name) or "").strip()
    if not value:
        raise SystemExit(
            f"missing {env_name}. Export it, pass the matching flag, or set {CONFIG_ENV} "
            "to a KEY=VALUE file. Names and examples are in the module docstring and README."
        )
    return value


def normalize_api_base(value):
    base = value.strip().rstrip("/")
    parts = urlsplit(base)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.path not in {"", "/"}:
        raise SystemExit(
            f"{ENV_API_BASE} must be an origin with no path. "
            "See the module docstring for an example."
        )
    return base


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--date", default=datetime.now(SHANGHAI).date().isoformat())
    parser.add_argument("--min-year", type=int, help="deprecated; kept for CLI compatibility")
    parser.add_argument("--limit", type=int, default=DEFAULT_GROUP_LIMIT, help="grouped movies limit (default: 5000)")
    parser.add_argument("--workers", type=int, default=3, help="concurrent detail fetches over SSH (default: 3)")
    parser.add_argument("--ssh-host", default=None, help=f"Overrides {ENV_SSH_HOST}.")
    parser.add_argument("--identity", default=None, help=f"Overrides {ENV_SSH_IDENTITY}.")
    parser.add_argument("--api-base", default=None, help=f"Overrides {ENV_API_BASE}.")
    args = parser.parse_args()
    date.fromisoformat(args.date)
    apply_config_file()
    args.ssh_host = require_setting(args.ssh_host, ENV_SSH_HOST)
    args.identity = require_setting(args.identity, ENV_SSH_IDENTITY)
    args.api_base = normalize_api_base(require_setting(args.api_base, ENV_API_BASE))
    try:
        grouped = fetch_api(f"/api/movies?group=1&limit={max(1, int(args.limit))}", args)
    except FetchFailed as exc:
        raise SystemExit(f"grouped movies fetch failed after {exc.attempts} attempts: {exc.message}") from exc
    if grouped.get("success") is not True or not isinstance(grouped.get("data"), list):
        raise RuntimeError("grouped movies endpoint returned an unsuccessful response")
    rows = grouped["data"]
    titles = list(dict.fromkeys(
        row["title"] for row in rows
        if row.get("title") and str(row.get("douban_id") or "") not in BLOCKED_DOUBAN_IDS
    ))

    def fetch_detail(title):
        return fetch_api("/api/movie_detail?" + urlencode({"title": title}), args)

    details, detail_failures = load_details(titles, fetch_detail, max_workers=max(1, int(args.workers)))
    data_dir = ROOT / "src" / "data"
    catalog, news, report = plan_ingest(
        rows, details, data_dir, args.date, args.min_year,
        failed_detail_titles={item["title"] for item in detail_failures},
    )
    report["detail_failures"] = detail_failures
    # Douban and TMDB hotlinks are both downloaded. Dry-run only lists them.
    pending = localize_poster_plan(catalog.get("films", []))
    report["posters_localized"] = 0
    if args.dry_run:
        report["posters_to_localize"] = pending
    else:
        by_id = {item["filmId"]: item["remote"] for item in pending}
        for film in catalog.get("films", []):
            remote = by_id.get(film.get("id"))
            if not remote:
                continue
            local = localize_douban_poster(film["id"], remote, args.identity, args.ssh_host)
            if local:
                film["poster"] = local
                report["posters_localized"] += 1
            else:
                film.pop("poster", None)
    if not args.dry_run:
        # Only explicit allowlisted metadata and Weibo URLs reach these files.
        for filename, data in [("movie-peek-catalog.json", catalog), ("auteur-news.json", news)]:
            path = data_dir / filename
            text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                path.write_text(text, encoding="utf-8")
    print(json.dumps({"dry_run": args.dry_run, **report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
