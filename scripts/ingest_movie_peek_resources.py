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
from collections import Counter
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
import sys
import time
from urllib.parse import urlencode, urlsplit
import urllib.error
import urllib.request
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
# 30333877 (Love and Cameras in America) is the same Weibo post already
# catalogued as movie-douban-5199173; reuse it, do not duplicate (2026-12-14).
KNOWN_FILM_IDS = {"36847425": "possible-love", "36808876": "the-odyssey", "37168181": "fjord",
                  "30333877": "movie-douban-5199173", "2042284": "the-symphony-of-dance",
                  "36885904": "i-play-rocky", "27621498": "5-arashi-no-jikan",
                  # 36179101 罗泓轸《希望》：已按 movie-lib-e895e44a 收录，勿再建重复条目（2026-12-19）
                  "36179101": "movie-lib-e895e44a"}
# Detail-page Douban mismatches confirmed by editorial review: the download
# site's detail page pairs these Douban IDs with a different film's resource.
# 36011202 is 《复仇者联盟5：毁灭日》 (2026-12-18) but the detail page pairs
# it with a 《复仇者联盟4：终局之战》 (2019) resource; the 2019 original is
# outside the new-film year window and the Encore cut already has a WTS entry.
# Skip until the detail page is corrected. (2026-11-15)
# 34429795 is 《米奇17号》 (Mickey 17, 2025) but the detail page pairs it
# with a 《编号24》 (Nr. 24, 2024) resource; title and metadata point to two
# different films. Skip until the detail page is corrected. (2026-11-21)
BLOCKED_DOUBAN_IDS = {"36011202", "34429795", "38197570", "26828285"}
# Hard skip: resource itself is not a film. 26828285 is 《和平饭店》
# (2018 TV series, 45-min episodes); re-added 2026-12-16 because
# BLOCKED_DOUBAN_IDS only blocks the Douban identity, not the resource.
SERIES_SKIP_DOUBAN_IDS = {"26828285"}
# Douban pages that describe a different film than the Weibo resource title.
# Keep the Weibo film, but do not attach the mismatched Douban identity.
MISMATCHED_DOUBAN_IDS = {"36011202", "34429795"}
# Douban IDs already present on legacy catalog entries whose upstream row metadata
# describes an unrelated film (2210031=仙剑 vs 宝拉X; 35240967=2018 US film vs 1986 大林宣彦;
# 37242626=unrelated Douban synopsis vs 기리고). Never enrich synopsis/poster from these rows.
# 27621498 pairs the Arashi documentary 《5 - 岚的时间》 resource with
# 《狩猎的时间》 (Time to Hunt) Douban metadata/poster; never enrich from it.
MISMATCHED_ENRICH_DOUBAN_IDS = MISMATCHED_DOUBAN_IDS | {"2210031", "35240967", "37242626", "27621498"}
# 38197570 摩托出租车 is a short; the merge includes shorts, so it is not skipped.
TITLE_ALIASES = {
    "克拉拉与太阳": "klara-and-the-sun",
    "黑球": "la-bola-negra",
    "5 - 岚的时间": "5-arashi-no-jikan",
}
# Manual title when the Weibo post has no usable film name in text.
WEIBO_BID_TITLE_OVERRIDES = {
    "R5ijtfmzS": "水与茴香",  # Acqua e anice / Corrado Ceron
    "RhJFqdOlB": "冬城猎凶",  # Cold Hunt poster on 夸+度 share
    "RvDbVboRP": "朦胧的欲望",
    "Rvheo3lMm": "防弹灵魂",
    "P5ahRt8yk": "珍妮特星球",
    "Rwbnaw6b8": "5 - 岚的时间",  # titled 新片速递 upstream; Arashi doc, already catalogued
    "RvWhawdrk": "黑球",  # titled 全部80张照片 upstream; La bola negra poster, already catalogued
    "RwkegAZAr": "卢丹的恶魔",  # titled 4K导剪修复版 upstream; The Devils director's cut, already catalogued
}
SUBGROUP_TITLE_RE = re.compile(
    r"(?:乱耳飞舞|影世绘|浪夙铭|千千又又)字幕组"
)
GENERIC_LABELS = {
    "推荐", "见评", "展映", "主演", "联译", "手册", "夸", "我", "A4", "不错",
    "拍得不错", "电影手册", "分享", "链接", "佳片推荐", "🔗见评", "4KHDR 夸", "崭新之日",
    "随机荐片", "电影评论", "花絮-全体点评", "GOOD TAKE",
}
DOUBAN_TITLE_OVERRIDES = {
    "36246195": "蜘蛛侠：崭新之日",
    "37247814": "神探之痕迹",
}

RESOURCE = re.compile(r"出资源|已出源|已上线|熟肉|网盘|可下|WEB-DL|BDRip|压制|数字版流出", re.I)
ENGLISH_ONLY = re.compile(r"英字|英文字幕|无中字|无字幕|生肉", re.I)
CHINESE_SUBS = re.compile(r"中字|中文字幕|官中|中英字幕|简繁|内封简|内嵌中", re.I)
# Hosts film_from_meta may store, and the localization loop may download.
# Prefer Douban / TMDB over Weibo CDN (sinaimg) fallback when both exist.
PREFERRED_POSTER_HOSTS = frozenset({
    "img1.doubanio.com", "img2.doubanio.com", "img3.doubanio.com",
    "img9.doubanio.com", "image.tmdb.org",
})
SINAIMG_HOST_RE = re.compile(r"^(?:wx\d+|ww\d+|tvax?\d+)\.sinaimg\.cn$", re.I)
REMOTE_POSTER_HOSTS = PREFERRED_POSTER_HOSTS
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
_FESTIVALS_PATTERN = (
    r"奥斯卡|戛纳|柏林|威尼斯|金球|金马|金MA|金像|金鸡|百花|华表|凯撒|戈雅|圣塞|洛迦诺|"
    r"卡罗维发利|东京|釜山|上海|多伦多|圣丹斯|美国国家影评人|影评人协会|独立精神|哥谭|"
    r"欧洲电影|英国电影学院"
)
_ORDINAL_JIE_PATTERN = r"第[0-9一二三四五六七八九十百千]+届"
_AWARD_TARGET_PATTERN = (
    r"影片|电影|剧情片|剧情长片|纪录片|纪录长片|动画片|动画长片|国际影片|国际电影|"
    r"外语片|外语电影|华语电影|实验片|实验电影|短片|导演|男主角|女主角|男演员|女演员|"
    r"男配角|女配角|编剧|摄影|新导演|处女作"
)
_AWARD_PREFIX_RE = re.compile(
    rf"^(?:{_ORDINAL_JIE_PATTERN}.*?(?:奖|电影节|影节|影展|竞赛|单元|提名|入围|获奖)"
    rf"|(?:{_FESTIVALS_PATTERN}).*?(?:奖|电影节|影节|影展|金棕榈|金狮|金熊|竞赛|单元|提名|入围|获奖|最佳)"
    rf"|最佳(?:{_AWARD_TARGET_PATTERN}|纪录|实验).*)"
)
_CHANNEL_HEADER_BODY_RE = re.compile(
    r"^(?:"
    r"(?:每日|每天|每周|每月|今日|本周)(?:一部|一影|一推|一荐|精选|推荐|佳片|好片|电影|片单)(?:电影|佳片|推荐|分享)?|"
    r"(?:高分|经典|冷门|小众|豆瓣高分|必看|周末|深夜)?(?:电影|佳片|影片|好片|片单)(?:推荐|分享|汇总|合集)|"
    r"[vV]\d+(?:\.\d+)*\s*版?\s*(?:更新|升级|发布|说明|通知)|"
    r"[vV]\d+(?:\.\d+)*\s*版|"
    r"版本更新|更新(?:公告|日志|说明|通知)|"
    r"(?:资源|片单|补档|置顶|寻片)?(?:公告|通知|汇总|合集)|"
    r"(?:资源|网盘|分享|补档|下载|夸克|百度)?链接|"
    r"复[一二三四五六七八九十壹贰叁肆伍陆柒捌玖拾\d]+(?:\s*(?:PLUS|Plus|plus|PRO|Pro|MAX|Max|VIP|版|号))?"
    r")$"
)
_COLLECTION_PROMO_RE = re.compile(
    r"(?:"
    r"合集|"
    r"\d+\s*部\s*(?:影片|电影|佳片|新片|短片|片单)|"
    r"(?:这是|本[号博人]).{0,24}(?:片单|汇总|计划|自取|找片)|"
    r"找片(?:可以|请|加)|加图[一二三四五六七八九\d]|🛰\s*号|微信号|公众号"
    r")"
)
_GAME_BLURB_RE = re.compile(
    r"是一款.{0,40}(?:回合制|战斗|冒险|养成|策略|角色扮演|RPG|动作|射击|卡牌|沙盒|模拟|益智|休闲)?(?:手|网|端|单机)?游戏"
    r"|回合制(?:战斗)?游戏"
    r"|在地图收服"
)
_OPS_NOTE_RE = re.compile(
    r"(?:"
    r"(?:几|多|部分|有)?部(?:影片|电影|作品|片子|短片|资源).{0,16}(?:无法找到|找不到|缺失|缺少|暂缺)"
    r"|(?:以后|后续|之后).{0,12}(?:陆续)?(?:补全|补档|补发|补齐)"
    r"|(?:艰难|终于|顺利)?完结\s*[，,。！!].{0,40}(?:无法找到|找不到|补全|缺少|缺失|补档|小问题)"
    r"|(?:发现|存在|有个)\s*的?\s*(?:一个)?小问题\s*[，,]\s*(?:缺少|缺失|漏)"
    r"|显示为?\s*\d+\s*部"
    r")"
)
_CHANNEL_EPISODE_RE = re.compile(
    r"(?:"
    r"(?:盲盒电影|电影盲盒|光影盲盒).{0,24}第[0-9一二三四五六七八九十百千]+期"
    r"|第[0-9一二三四五六七八九十百千]+期\s+\d{1,2}月\d{1,2}日"
    r"|(?:今日|本期)?主荐人\s*[:：]"
    r")"
)
_OBITUARY_POST_RE = re.compile(
    r"^(?:沉痛)?(?:悼念|哀悼).{2,}|"
    r"^(?:缅怀|致敬|送别).*(?:老爷子|大师|巨星|逝世|去世|离世|一路走好|走好|千古)"
)
_BADGE_BRACKET_RE = re.compile(
    rf"^(?:\d{{4}}(?:[^\s]{{0,6}}(?:新片|电影|佳作|推荐|高分))?|豆瓣\s*[\d.]+分?|IMDb\s*[\d.]+|"
    r"高清|超清|蓝光|自压|自译|首发|补档|新片|推荐|高分推荐|高分|经典|纪录片|短片|动画|获奖|入围|提名|"
    r"(?:高分|年度|必看|冷门|小众|经典|获奖)?(?:新片|佳作|推荐)|"
    r"(?:[\u4e00-\u9fff·]{0,6}\s*)?推荐(?:指数|度)(?:[:：\s].*)?|"
    r"肥猫(?:推荐|评分|打分|影评|精选|片单).*|"
    rf"(?:{_COUNTRIES_PATTERN})(?:[\s/·,，、:：].*)?|"
    r"(?:导演|主演|编剧|制片|国家|地区|语言|类型|片长|年份|豆瓣|IMDb)\s*[:：].*)$",
    re.I,
)
_CLOSED_META_PAREN_RE = re.compile(
    rf"\s*[（(]\s*(?:(?:{_COUNTRIES_PATTERN})(?:[\s/·,，、:：]+[^）)]*)?|"
    r"(?:导演|主演|编剧|制片)\s*[:：][^）)]+|"
    rf"{_ORDINAL_JIE_PATTERN}[^）)]*|"
    r"(?:中[\u4e00-\u9fff]{1,2}双字|[\u4e00-\u9fff]{1,5}语字幕|中字|双字|英字|生肉|熟肉|无字|官中|简繁|"
    r"4[kK]|HDR|1080[pP]?|(?:全面|精校)?注释版|(?:正式|精校)?修订版|未删减版|无删减版|完整版|修复版))\s*[）)]\s*$"
)
_CN_TAG_BODY = (
    r"(?:内嵌|内封|外挂|特效|官方|精校|自压|简繁|双语){0,3}"
    r"(?:[\u4e00-\u9fff]{1,5}语|中[英法德日韩意西俄葡瑞丹挪波荷泰越阿希土印文简繁]?|双语|简繁|官方|外挂|内封|内嵌|特效|纯|无)?字幕"
    r"|(?:内嵌|内封|外挂|官方|精校|自压|硬|软)?"
    r"(?:中[\u4e00-\u9fff]{1,2}双字|双语双字|简繁双字|双字|中字|英字|无字|生肉|熟肉|官中|简中|繁中|简繁|中英|简英|繁英)"
    r"|(?:[\u4e00-\u9fff]{0,5}(?:注释|修订|校对|精校|精译|精翻|翻译|听译|机翻|直译|重译|试译|译制|自译|压制|修复|剪辑|删减|洗|自压|蓝光|原盘|高码|高码率|字幕|抢先|重映|复映|剧场|配)|"
    r"正式|完整|加长|公映|终极|珍藏|典藏|流媒体|数字|导剪|重制|试映|流出|新译)版"
    r"|(?:4[kK]|2[kK]|高清|蓝光|胶片|数字|AI)?修复(?=\s+(?:\d+(?:\.\d+)?\s*[GMT]B?|4[kK]|1080|2160|HDR|UHD|WEB|BD|中|双|官|简|繁|英|生|熟)|$)"
    r"|中[英法德日韩意西俄葡瑞丹挪波荷泰越阿希土印粤]|国[英粤]|粤语|国语"
    r"|内嵌|内封|外挂|手慢无|秒存|速存|自压|自译|听译|机翻|精译|精翻|译制|特效字幕"
)
_LATIN_TAG_BODY = (
    r"(?i:hdr(?:10\+?)?|uhd|dolby\s*vision|[48]k|2160p|1080(?:\+|p)?|720p|"
    r"web[-_ ]?dl|webrip|bdrip|blu[-_ ]?ray|remux|dvdrip|hdtv|hevc|x265|x264|h\.?265|h\.?264|10bit|"
    r"\d+\.\d+\s*[gmt]b?|\d{2,}\s*[gmt]b?|\d+\s*[gmt]b)"
)
_TAG_BOUNDARY_RE = re.compile(r"(?:\s+|[，,、/]\s*|(?<=[》）】\]]))")
_CN_TAG_STEP_RE = re.compile(rf"(?:{_CN_TAG_BODY})")
_LATIN_TAG_STEP_RE = re.compile(rf"(?:{_LATIN_TAG_BODY})")
_GLUED_TAG_START_RE = re.compile(
    r"(?<=[\u4e00-\u9fff》）】\]])(?:中[英法德日韩意西俄葡瑞丹挪波荷泰越阿希土印]双字|全面注释版|正式修订版|1080[pP]|2160[pP])"
)
_CN_TAG_END_RE = re.compile(r"(?=\s|$|[，,、/（(【\[：:\+]|第\d+)")
_LATIN_TAG_END_RE = re.compile(r"(?=\s|$|[，,、/（(【\[：:\+]|[^\x00-\x7F])")
_EXTRA_TECH_ATOMS = (
    r"封装|混流|洗版|公映配音|(?:国|台|粤|日|英|双|多)配|配音|"
    r"(?:国粤|国英|国配|双语|多)?音轨|蓝光原盘|蓝光|原盘|高码率?|双语|"
    r"杜比全景声|杜比视界|全景声|环绕声|无损|臻彩|(?:4[kK]|2[kK]|高清|蓝光|胶片|数字|AI)?修复|"
    r"(?i:dts(?:-?hd)?|flac|ac3|aac|truehd|atmos|ddp|diy|2k|hifi声?|5\.1|7\.1|2\.0)"
)
_TECH_BRACKET_ATOM_RE = re.compile(rf"(?:{_CN_TAG_BODY}|{_LATIN_TAG_BODY}|{_EXTRA_TECH_ATOMS})")
_TECH_SEP_RE = re.compile(r"[\s./,+&、，·\-_|+()（）\[\]]+")
_LEADING_TAG_RE = re.compile(rf"^(?:{_CN_TAG_BODY}|{_LATIN_TAG_BODY})\s+(?=\S)")
_LEADING_HEADER_RE = re.compile(
    r"^(?:(?:每日|每天|每周|今日)(?:一部|一影|精选|推荐|佳片|好片|电影)\s*(?:[｜|:：/]\s*|\s+)"
    r"|(?:肥猫\s*推荐\s*[:：]\s*(?=[^0-9.])|肥猫推荐指数\s*[:：]\s*[\d.★☆/]+\s+))(?=\S)"
)
_LEADING_BLURB_RE = re.compile(
    rf"^(?:"
    rf"(?:{_ORDINAL_JIE_PATTERN}|(?:入围|提名|获|荣获|斩获|角逐)\s*{_ORDINAL_JIE_PATTERN})"
    r"[^\s]{0,30}?(?:奖|电影节|影节|影展|竞赛|单元|提名|入围|获奖|最佳[\u4e00-\u9fff]{1,8})"
    rf"|(?:{_FESTIVALS_PATTERN})[^\s]{{0,20}}?(?:奖|电影节|影节|影展|金棕榈|金狮|金熊|最佳[\u4e00-\u9fff]{{1,8}})"
    rf"|最佳(?:{_AWARD_TARGET_PATTERN})"
    r"|[\u4e00-\u9fff·•]{2,14}\s*(?:执导|导演|主演|编剧|监制)(?:的?(?:电影|影片|新片|新作|长片|纪录片|剧情片|处女作|代表作|作品|佳作|神作|力作))?"
    r"|[^《》【】]{2,36}?(?:·|最后一部|首部|第一部|第[二三四五六七八九十\d]+部|最[\u4e00-\u9fff]{1,6}的|执导|获奖|入围|提名|最佳|影史|经典|年度|豆瓣|IMDb|推荐)"
    r"[^《》【】]{0,32}?(?:的|一部)(?:电影|影片|新片|新作|长片|纪录片|剧情片|处女作|代表作|作品|佳作|神作|力作)"
    r")(?:\s+|(?=《))(.+)$"
)
_STANDALONE_TAG_RE = re.compile(rf"^(?:{_CN_TAG_BODY}|{_LATIN_TAG_BODY})$")
_GENRE_TAIL_WORDS = (
    r"(?:剧情片|纪录片|动画片|惊悚片|悬疑片|犯罪片|喜剧片|动作片|恐怖片|"
    r"爱情片|科幻片|奇幻片|战争片|文艺片|实验片|公路片|传记片|灾难片|武侠片|歌舞片|历史片|"
    r"家庭片|青春片|微电影|实验电影|独立电影|艺术电影|佳作|神作|力作)"
)
_GENRE_TAIL_RE = re.compile(rf"\s+[\u4e00-\u9fff]+{_GENRE_TAIL_WORDS}$")
_TAIL_AWARD_RE = re.compile(
    rf"\s+(?:(?:三部曲\s+)?(?:第[一二三四五六七八九十\d]+部|首部|前篇|后篇|本片|影片|该片|曾)\s*)?"
    rf"(?:"
    rf"(?:获得|荣获|斩获|夺得|拿下|入围|提名|获|角逐|献映|首映|展映)\s*"
    rf"(?:{_ORDINAL_JIE_PATTERN}|"
    rf"(?:{_FESTIVALS_PATTERN})(?:奖|电影节|影节|影展|金棕榈|金狮|金熊|封后|封帝|获奖|入围|提名|最佳|主竞赛)|"
    rf"最佳(?:{_AWARD_TARGET_PATTERN}))"
    rf"|{_ORDINAL_JIE_PATTERN}"
    rf"|(?:{_FESTIVALS_PATTERN})(?:奖|电影节|影节|影展|金棕榈|金狮|金熊|封后|封帝|获奖|入围|提名|最佳|主竞赛)"
    rf"|最佳(?:{_AWARD_TARGET_PATTERN})"
    rf"|(?:(?:{_COUNTRIES_PATTERN}|{_FESTIVALS_PATTERN}|美国国家评论协会|旬报|豆瓣)\S{{0,16}})?"
    rf"(?:影史(?:[十百千万一二三四五六七八九十\d]+佳|佳作|经典)|国家评论协会奖|年度十佳|旬报十佳)"
    rf"|(?:{_COUNTRIES_PATTERN})影史?(?=\s|$|[，,。])"
    rf").*$"
)
_TAIL_CREW_RE = re.compile(
    r"\s+(?:"
    r"[\u4e00-\u9fff·•、]{2,20}\s*(?:执导|自编自导|自导自演|编导|主演|编剧|监制)"
    r"|[\u4e00-\u9fff·•]{2,16}\s+作品(?=\s|$|[，,。])"
    r"|[\u4e00-\u9fff·•]{2,16}\s+(?:作|编|导)(?=$|[，,。])"
    r"|[\u4e00-\u9fff·•]{2,16}\s*导演(?=\s|$|[，,])"
    r"|(?:导演|主演|编剧|监制)\s*[:：]\s*.*"
    r"|(?:导演|主演|编剧|监制)\s+[\u4e00-\u9fff·•]{2,16}"
    r"|(?:[（(](?:19|20)\d{2}[）)]\s+)?(?:Directed|Written|Produced|Created)\s+by\s*[:：\s].*"
    r"|\S{0,12}(?:封后|封帝|获奖|夺奖|入围|提名|参赛|展映|开幕|闭幕|主竞赛)片"
    r")(?:\s.*|[，,。].*)?$",
    re.I,
)
_TAIL_BLURB_RE = re.compile(
    r"\s+(?:聚焦|讲述|围绕|改编自?|灵感(?:源自|来自)|故事(?:讲述|发生|围绕|聚焦)|"
    r"(?:本片|影片|该片)(?:讲述|聚焦|围绕|改编自?|由|获|荣获|斩获|入围|提名|根据)|"
    r"(?:听译|修订|译制|版本|字幕)?(?:说明|备注|译注|附注|附|注)\s*[:：]).*$"
)
_FATCAT_TAIL_BODY = r"肥猫(?:推荐(?:指数|度)?|评分|打分|影评|精选|片单|推(?:荐|$)|[:：\s].*|$)"
_RECOMMEND_TAIL_BODY = r"(?:肥猫\s*|[\u4e00-\u9fff]{0,4})?推荐(?:指数|度)(?:[:：\s].*)?"
_TAIL_RATING_RE = re.compile(
    rf"(?:^|\s+|[，,：:]\s*)(?:豆瓣|IMDb)\s*[:：]?\s*[\d.]+分?.*$"
    rf"|^(?:(?:肥猫\s*)?推荐(?:指数|度)(?:[:：\s].*)?|{_FATCAT_TAIL_BODY}).*$"
    rf"|(?:\s+|[，,：:]\s*)(?:{_RECOMMEND_TAIL_BODY}|{_FATCAT_TAIL_BODY}).*$",
    re.I,
)
_PASTE_COUNTRY_TOKEN_RE = re.compile(rf"^(?:{_COUNTRIES_PATTERN})(?:地区|电影|片)?$")
_PASTE_YEAR_TOKEN_RE = re.compile(r"^(?:19|20)\d{2}年?$")
_PASTE_MODIFIER_PATTERN = (
    r"(?:高分|超高分|豆瓣高分|经典|冷门|小众|必看|热门|最新|新片|年度|宝藏|硬核|烧脑|"
    r"治愈|催泪|震撼|暗黑|唯美|重口|大尺度|尺度|限制级|R级|禁片|院线|口碑|获奖|优质)"
)
_PASTE_GENRE_PATTERN = (
    r"(?:剧情|喜剧|动作|爱情|科幻|动画|悬疑|惊悚|恐怖|犯罪|奇幻|冒险|灾难|战争|历史|"
    r"传记|音乐|歌舞|西部|武侠|古装|家庭|儿童|青春|文艺|伦理|同性|纪录|实验|黑色|"
    r"心理|运动|体育|校园|职场|宫廷|魔幻|丧尸|推理|谍战|警匪|黑帮|公路|乡村|都市|"
    r"女性|励志|短片|反战|萌宠)"
)
_PASTE_AWARD_TOKEN_RE = re.compile(r"^(?:获奖|入围|提名|角逐|展映|首映|得奖)$")
_PASTE_BARE_GENRE_RE = re.compile(rf"^{_PASTE_GENRE_PATTERN}$")
_PASTE_GENRE_TOKEN_RE = re.compile(
    rf"^(?:{_PASTE_MODIFIER_PATTERN}*(?:{_PASTE_GENRE_PATTERN}){{1,2}}(?:片|电影|长片|动画|剧|佳作|佳片|好片|神作)?|"
    rf"{_PASTE_MODIFIER_PATTERN}+(?:电影|影片|佳片|好片|新片|佳作|神作|推荐)?|"
    r"(?:豆瓣\s*[\d.]+分?|IMDb\s*[\d.]+|[\d.]+分|推荐|精选|电影|影片|佳片|好片|新片|大片|佳作|神作|力作))$",
    re.I,
)
_PASTE_ATOM_PATTERNS = (
    ("award", re.compile(r"获奖|入围|提名|角逐|展映|首映|得奖")),
    ("country", re.compile(rf"(?:{_COUNTRIES_PATTERN})(?:地区|电影|影片|片)?")),
    ("year", re.compile(r"(?:19|20)\d{2}年?")),
    ("modifier", re.compile(_PASTE_MODIFIER_PATTERN)),
    ("genre", re.compile(rf"(?:{_PASTE_GENRE_PATTERN})(?:片|电影|影片|长片|动画|剧|佳作|佳片|好片|神作)?")),
    ("noun", re.compile(r"电影|影片|佳片|好片|新片|大片|佳作|神作|力作|精选")),
)
_AWARD_HEADER_SEGMENT_RE = re.compile(
    rf"^(?:{_ORDINAL_JIE_PATTERN}"
    rf"|[\u4e00-\u9fffA-Za-z0-9·-]*?(?:奖|大奖|奖提名|电影节|影节|影展|竞赛|主竞赛|单元|提名|入围|获奖|评选|"
    rf"最佳{_AWARD_TARGET_PATTERN}|(?:获奖|提名|入围|参赛|展映)(?:影片|电影|长片|短片|纪录片|动画片|外语片|国际影片|作品|片)))$"
)
_CHANNEL_SUFFIX_RE = re.compile(r"\s*[丨｜|]\s*[A-Za-z0-9_\u4e00-\u9fff·-]{1,12}\s*$")
_COMMA_BLURB_TAIL_RE = re.compile(
    rf"^(?:灵感(?:源自|来自|来源于)?|推荐|力荐|强烈推荐|必看|豆瓣|说明|改编|执导|肥猫|"
    r"讲述|聚焦|围绕|故事(?:讲述|发生|围绕|聚焦)|本片|影片|一部|年度(?:十佳|最佳|必看|黑马|神作|佳作)|"
    r"根据.{0,20}改编|由.{0,20}(?:执导|主演|导演)|(?:导演|主演|编剧)\s*[:：]?|"
    r"[\u4e00-\u9fff·•]{2,16}\s*(?:执导|自编自导|自导自演|编导|主演|编剧|监制|作品|作$|导$|编$)|"
    r"(?:19|20)\d{2}年?(?:旬报|影史|年度|豆瓣|IMDb)|"
    rf"(?:{_COUNTRIES_PATTERN})?(?:影史|新浪潮|国家评论协会)|"
    rf"评分|高分|IMDb(?:\s*[:：]?\s*[\d.]|\b)|烂番茄|提示|简介|附\s*[:：]|注\s*[:：]|"
    rf"{_ORDINAL_JIE_PATTERN}|最佳(?:{_AWARD_TARGET_PATTERN})|金M[A-Za-z]?|封后|封帝|"
    rf"(?:获|荣膺|斩获|入围|提名|角逐|献映|首映|展映).*(?:奖|电影节|影展|{_ORDINAL_JIE_PATTERN}|最佳|{_FESTIVALS_PATTERN}|主竞赛|单元)|"
    rf"[\u4e00-\u9fff]*{_GENRE_TAIL_WORDS}(?=$|[，,])|"
    r"(?:(?i:4k|1080|uhd|hdr)|中字|双字|中法|中德|中日|中英|生肉|熟肉)(?=\s|$|[，,、/]|[^\x00-\x7F]))"
)
_TAIL_CREDIT_RE = re.compile(
    r"\s+(?:"
    r"(?:字幕|听译|初译|精译|片源|时间轴?|压制|后期|特效|统筹|校对|翻译)*"
    r"(?:字幕翻译|翻译|译制|校[对队]|润色|时间轴?|压制|听译)\s*(?:[@＠/:：]|//)"
    r"|[@＠]\S+"
    r").*$"
)
_COMPOUND_TECH_TAIL_RE = re.compile(
    r"(?:\s+|[，,、/]\s*|(?<=[》）】\]]))"
    r"(?:"
    r"(?:(?:[美港台日韩德法英俄澳意西加欧国]|北美|日区|港台|欧美)版)?(?:蓝光原盘|原盘|蓝光(?=[\sA-Za-z0-9]|$|[，,、/]|原盘|REMUX|国|粤|英|中|双|内|外|版))"
    r"|(?i:remux|uhd|hdr10\+?)\b"
    r"|(?:内封|内嵌|外挂)(?:简繁|简英|中英|双字|国粤|双语|字幕|音轨)"
    r"|(?:封装|混流)(?:国配|台配|粤配|音轨|内封|内嵌|外挂|简繁|中字|双字|字幕|原盘|蓝光|[./+\s]|$)"
    r"|(?:国配|台配|粤配|日配|英配)(?:音轨|外挂|内封|内嵌|字幕|双字|中字|[\s./,+]|$)"
    r"|(?:国粤|国英|国配|双语|多)?音轨"
    r"|臻彩(?:\s|$)|(?:环绕声|全景声|杜比视界|杜比全景声|FLAC|无损)"
    r"|(?:TC|TS|CAM|HDTC)版"
    r").*$",
    re.I,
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


def _segment_paste_token(tok: str) -> list[tuple[str, str]] | None:
    """Segment a paste token (possibly glued without spaces) into (kind, text) atoms."""
    if _PASTE_AWARD_TOKEN_RE.match(tok):
        return [("award", tok)]
    if _PASTE_GENRE_TOKEN_RE.match(tok):
        kind = "bare_genre" if _PASTE_BARE_GENRE_RE.match(tok) else "genre"
        return [(kind, tok)]
    if _PASTE_COUNTRY_TOKEN_RE.match(tok):
        return [("country", tok)]
    if _PASTE_YEAR_TOKEN_RE.match(tok):
        return [("year", tok)]
    if _STANDALONE_TAG_RE.match(tok):
        return [("tag", tok)]
    n = len(tok)
    dp: list[list[tuple[str, str]] | None] = [None] * (n + 1)
    dp[n] = []
    for i in range(n - 1, -1, -1):
        for kind, pat in _PASTE_ATOM_PATTERNS:
            m = pat.match(tok, i)
            if m and dp[m.end()] is not None:
                dp[i] = [(kind, m.group(0))] + dp[m.end()]
                break
    return dp[0]


def _is_genre_tag_paste(stripped: str) -> bool:
    """True when the string is solely a country/genre/tag channel paste without a film title."""
    body = _CHANNEL_SUFFIX_RE.sub("", stripped).strip()
    has_channel_suffix = body != stripped.strip()
    if not body:
        return False
    tokens = [tok.strip("()（）[]【】") for tok in re.split(r"[\s/·,，、]+", body) if tok.strip("()（）[]【】")]
    if not tokens:
        return False
    substantive_count = 0
    has_genre_or_tag = False
    has_explicit_paste_tag = False
    for tok in tokens:
        atoms = _segment_paste_token(tok)
        if not atoms:
            return False
        for kind, _ in atoms:
            if kind == "tag":
                continue
            substantive_count += 1
            if kind in {"award", "modifier", "genre", "bare_genre", "noun"}:
                has_genre_or_tag = True
            if kind in {"award", "modifier", "genre", "noun"} or (kind == "bare_genre" and len(atoms) >= 2):
                has_explicit_paste_tag = True
    if not has_genre_or_tag:
        return False
    return substantive_count >= 2 or (has_channel_suffix and has_explicit_paste_tag)


def _is_bare_award_header(body: str, has_channel_suffix: bool) -> bool:
    """True when the string is a bare 第N届 / festival award header without a film title."""
    tokens = [tok for tok in body.split() if tok]
    if not tokens:
        return False
    if not re.match(rf"^(?:{_ORDINAL_JIE_PATTERN}|(?:{_FESTIVALS_PATTERN})(?:奖|电影节|影节|影展))", tokens[0]):
        return False
    if not all(_AWARD_HEADER_SEGMENT_RE.match(tok) for tok in tokens):
        return False
    return len(tokens) >= 2 or has_channel_suffix or bool(re.search(r"(?:单元|提名|入围|获奖|评选|最佳)", body))


def non_film_post_reason(value: str) -> str | None:
    """Return a skip reason when the whole string is clearly a non-film share post."""
    raw = str(value or "").strip()
    if not raw:
        return None
    if _COLLECTION_PROMO_RE.search(raw):
        return "non-film share post (collection or promo)"
    stripped = _LEADING_EMOJI_RE.sub("", raw).strip(" 《》「」『』【】[]()（）:：")
    if not stripped:
        return None
    if _CHANNEL_HEADER_BODY_RE.match(stripped):
        return "non-film share post (channel header or update notice)"
    if _GAME_BLURB_RE.search(stripped):
        return "non-film share post (game blurb)"
    if _OPS_NOTE_RE.search(stripped):
        return "non-film share post (channel status note)"
    if not re.search(r"《[^《》]+》", raw) and _CHANNEL_EPISODE_RE.search(stripped):
        return "non-film share post (channel episode or column)"
    if _is_genre_tag_paste(stripped):
        return "non-film share post (genre or tag channel paste)"
    if not re.search(r"《[^《》]+》", raw) and "【" not in raw:
        body = _CHANNEL_SUFFIX_RE.sub("", stripped).strip()
        if _is_bare_award_header(body, body != stripped.strip()):
            return "non-film share post (genre or tag channel paste)"
    without_link = re.sub(r"\s+(?:资源|网盘|分享|补档)?链接\s*$", "", stripped)
    if not re.search(r"《[^《》]+》", raw) and _OBITUARY_POST_RE.match(without_link):
        return "non-film share post (tribute or memorial)"
    return None


def _strip_unclosed_trailing_parens(value: str) -> str:
    """Drop truncated/unclosed trailing parentheticals and quotes (e.g. ' (Morgenk', '（法国 埃里克', ' “看')."""
    patterns = (
        r"\s*（[^）]*$",
        r"\s*\([^)]*$",
        r"\s*［[^］]*$",
        r"\s*\[[^\]]*$",
        r"\s*[“‘][^”’]*$",
        r'\s+"[^"]*$',
    )
    for pattern in patterns:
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


_YEAR_CAST_TOKEN_RE = re.compile(
    r"^(?:[\u4e00-\u9fffA-Za-z\u00C0-\u024F\u0400-\u04FF·•'-]{1,18}|[0-9]{1,2})$"
)
_CJK_PERSON_NAME_RE = re.compile(r"^(?:[\u4e00-\u9fff]{2,4}|[\u4e00-\u9fff]{1,6}·[\u4e00-\u9fffA-Za-z·]{1,12})$")
_FOREIGN_LETTER_RE = re.compile(
    r"[a-z\u00C0-\u024F\u0400-\u04FF\u0600-\u06FF\u0900-\u097F\u0E00-\u0E7F\u3040-\u30FF\uAC00-\uD7AF]"
)


def _build_country_prefix_set() -> frozenset[str]:
    base = _COUNTRIES_PATTERN.replace("(?:大陆|香港|台湾)?", "")
    countries = [item.strip() for item in base.split("|") if item.strip()]
    countries.extend(("中国大陆", "中国香港", "中国台湾"))
    prefixes: set[str] = set()
    for country in countries:
        for length in range(2, len(country) + 1):
            prefixes.add(country[:length])
    return frozenset(prefixes)


_COUNTRY_OR_PREFIX_SET = _build_country_prefix_set()


def _looks_like_cjk_metadata_tail(tail: str) -> bool:
    if tail in {"导", "编", "作"}:
        return True
    if "·" in tail or "•" in tail:
        return True
    if tail in _COUNTRY_OR_PREFIX_SET or re.fullmatch(
        rf"(?:{_COUNTRIES_PATTERN})(?:地区|电影|片|影史?)?", tail
    ):
        return True
    toks = tail.split()
    if len(toks) >= 2 and all(len(t) <= 8 and re.fullmatch(r"[\u4e00-\u9fff·•0-9]+", t) for t in toks):
        return True
    return False


def _consume_tech_bracket_prefix(text: str) -> tuple[int, int]:
    """Scan greedy tech/subtitle atoms and separators from index 0; return (atom_count, end_pos)."""
    pos = 0
    atoms = 0
    length = len(text)
    while pos < length:
        atom_m = _TECH_BRACKET_ATOM_RE.match(text, pos)
        if atom_m:
            atoms += 1
            pos = atom_m.end()
            continue
        sep_m = _TECH_SEP_RE.match(text, pos)
        if sep_m and atoms > 0:
            pos = sep_m.end()
            continue
        break
    return atoms, pos


def _is_tech_tag_only(text: str) -> bool:
    if not text:
        return False
    atoms, end_pos = _consume_tech_bracket_prefix(text)
    return atoms >= 1 and end_pos == len(text)


def _looks_like_truncated_tech_bracket(text: str) -> bool:
    atoms, end_pos = _consume_tech_bracket_prefix(text)
    return (
        atoms >= 1
        and 0 < len(text) - end_pos <= 2
        and end_pos > 0
        and text[end_pos - 1] in "./,+&、，· \t"
    )


def _consume_tag_chain(value: str, pos: int) -> bool:
    """True when one or more glued tech/subtitle tags end cleanly at a tag boundary."""
    last_kind = None
    cur = pos
    while cur < len(value):
        cn_m = _CN_TAG_STEP_RE.match(value, cur)
        if cn_m:
            last_kind = "cn"
            cur = cn_m.end()
            continue
        lat_m = _LATIN_TAG_STEP_RE.match(value, cur)
        if lat_m:
            last_kind = "latin"
            cur = lat_m.end()
            continue
        break
    if last_kind is None:
        return False
    end_re = _CN_TAG_END_RE if last_kind == "cn" else _LATIN_TAG_END_RE
    return bool(end_re.match(value, cur))


def _split_at_tag_tail(value: str) -> tuple[str, bool]:
    """Split at the earliest tech/subtitle tag (including chained glued tags like 生肉无字 or 中德双字正式修订版)."""
    cut: int | None = None
    for match in _TAG_BOUNDARY_RE.finditer(value):
        if _consume_tag_chain(value, match.end()):
            cut = match.start()
            break
    for match in _GLUED_TAG_START_RE.finditer(value):
        if cut is not None and match.start() >= cut:
            break
        if _consume_tag_chain(value, match.start()):
            cut = match.start()
            break
    if cut is None:
        return value, False
    return value[:cut], True


def _strip_repeated_foreign_frame(value: str) -> str:
    """Drop duplicated or truncated foreign title framing a Chinese title."""
    match = re.match(
        r"^([^\u4e00-\u9fff]+?)\s+([\u4e00-\u9fff].*?)\s+([^\u4e00-\u9fff]+)$",
        value,
    )
    if match:
        prefix, middle, suffix = (
            match.group(1).strip(),
            match.group(2).strip(),
            match.group(3).strip(),
        )
        p_norm, s_norm = normalized(prefix), normalized(suffix)
        if (
            len(p_norm) >= 3
            and len(s_norm) >= 3
            and not s_norm.isdigit()
            and (p_norm.startswith(s_norm) or s_norm.startswith(p_norm))
            and len(re.findall(r"[\u4e00-\u9fff]", middle)) >= 2
        ):
            if re.search(r"[一二两三四五六七八九十百\d]+[个位名][男女]$", middle) and len(re.findall(r"[A-Za-z]", prefix)) >= 4:
                return prefix
            return middle
    dup_acronym = re.match(
        r"^([A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)+\.?)\s+([A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)+\.?)$",
        value,
    )
    if dup_acronym:
        left, right = dup_acronym.group(1), dup_acronym.group(2)
        l_norm, r_norm = normalized(left), normalized(right)
        if len(r_norm) >= 3 and (l_norm.startswith(r_norm) or r_norm.startswith(l_norm)):
            return left if len(left) >= len(right) else right
    return value


def _strip_truncated_cn_after_foreign(value: str) -> str:
    """When an intact multi-word foreign title precedes a short CJK tail at the 40-char cap, keep the foreign title."""
    if not (38 <= len(value) <= 41):
        return value
    match = re.match(r"^([^\u4e00-\u9fff]+?)\s+([\u4e00-\u9fff]{1,6})$", value)
    if not match:
        return value
    foreign_head = match.group(1).strip()
    if len(foreign_head) >= 20 and len(foreign_head.split()) >= 2 and _FOREIGN_LETTER_RE.search(foreign_head):
        return foreign_head
    return value


def _strip_year_cast_dump(value: str) -> str:
    """Drop foreign title + year + cast dumps like 'Frida 弗里达2002 朱丽·泰莫 ... Bl'."""
    foreign_cn_year = re.match(
        r"^([^\u4e00-\u9fff]+?|[^\s]*[\u3040-\u30FF]\S*)\s+([\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9·：:，,、！？!?\-]*?)"
        r"((?:19|20)\d{2})(?:\s+(.+))?$",
        value,
    )
    if foreign_cn_year:
        foreign_prefix, cn_title, year_str, tail = (
            foreign_cn_year.group(1).strip(),
            foreign_cn_year.group(2).strip(),
            foreign_cn_year.group(3),
            (foreign_cn_year.group(4) or "").strip(),
        )
        year_num = int(year_str)
        has_foreign_letters = bool(
            re.search(r"[A-Za-z\u00C0-\u024F\u0400-\u04FF\u3040-\u30FF\uAC00-\uD7AF]{2,}", foreign_prefix)
        )
        if 1888 <= year_num <= 2030 and has_foreign_letters and not foreign_prefix.rstrip().endswith(year_str) and not re.search(r"[\u3040-\u30FF]", cn_title):
            if not tail or all(_YEAR_CAST_TOKEN_RE.match(tok) for tok in tail.split()):
                return cn_title

    year_cast = re.match(r"^(.+?)\s*((?:19|20)\d{2})\s+(.+)$", value)
    if year_cast:
        head, year_str, tail = year_cast.group(1).strip(), year_cast.group(2), year_cast.group(3).strip()
        year_num = int(year_str)
        toks = tail.split()
        if 1888 <= year_num <= 2030 and head and re.search(r"[\u4e00-\u9fff]", head):
            if all(_YEAR_CAST_TOKEN_RE.match(tok) for tok in toks):
                name_count = sum(1 for tok in toks if _CJK_PERSON_NAME_RE.match(tok))
                if (len(toks) == 1 and "·" in toks[0]) or (len(toks) >= 2 and name_count >= 2):
                    return head
    return value


def _strip_trailing_foreign_title(value: str) -> str:
    """Drop appended or truncated foreign-script original title (and trailing cast dump) after a Chinese title."""
    bilingual_cast = re.match(
        r"^([\u4e00-\u9fff].*?[^\s,，、/|｜])(?:\s+[/\-–—|｜]?\s*|(?<=[\u4e00-\u9fff])/)"
        r"([^\u4e00-\u9fff]+?)\s+([\u4e00-\u9fff].*)$",
        value,
    )
    if bilingual_cast:
        cn_head, foreign_mid, cjk_tail = (
            bilingual_cast.group(1).strip(),
            bilingual_cast.group(2).strip(),
            bilingual_cast.group(3).strip(),
        )
        if (
            cn_head
            and not cn_head.endswith((":", "："))
            and not re.fullmatch(r"[A-Z0-9.+/-]{1,5}", foreign_mid)
            and (_FOREIGN_LETTER_RE.search(foreign_mid) or " " in foreign_mid)
            and _looks_like_cjk_metadata_tail(cjk_tail)
        ):
            value = f"{cn_head} {foreign_mid}"

    match = re.match(
        r"^([\u4e00-\u9fff].*?[^\s,，、/|｜])(?:\s+[/\-–—|｜]?\s*|(?<=[\u4e00-\u9fff])/)"
        r"([^\u4e00-\u9fff]+|.*[\u3040-\u30FF].*)$",
        value,
    )
    if not match:
        return value
    cn_head, foreign_tail = match.group(1).strip(), match.group(2).strip()
    if not cn_head or cn_head.endswith((":", "：")) or not re.search(r"[\u4e00-\u9fff]", cn_head):
        return value
    # Keep short all-caps acronyms/numbers/Roman numerals that belong to the Chinese title (e.g. 再见 UFO, 流浪地球 2).
    if re.fullmatch(r"[A-Z0-9.+/-]{1,5}", foreign_tail):
        return value
    if re.search(r"[\u4e00-\u9fff]", foreign_tail):
        # Match Japanese original titles containing kana alongside kanji (e.g. 黒い十人の女), without breaking Chinese titles.
        if re.search(r"[\u3040-\u30FF]", cn_head):
            return value
        first_tok = foreign_tail.split()[0]
        if not re.search(r"[\u3040-\u30FF]", first_tok):
            return value
    if _FOREIGN_LETTER_RE.search(foreign_tail) or " " in foreign_tail:
        # When the Chinese prefix is obviously truncated after numeral+classifier+gender (e.g. 两个女), prefer intact English title.
        if re.search(r"[一二两三四五六七八九十百\d]+[个位名][男女]$", cn_head) and len(re.findall(r"[A-Za-z]", foreign_tail)) >= 4:
            return foreign_tail
        return cn_head
    return value


def _strip_trailing_cjk_residue(value: str) -> str:
    """Drop space-separated person names and truncated trailing CJK clauses."""
    while True:
        stripped = re.sub(r"\s+[\u4e00-\u9fff]{1,6}·[\u4e00-\u9fff·]{1,12}(?:\s+[\u4e00-\u9fffA-Za-z·]{1,12})*$", "", value)
        match = re.match(r"^(.+?)\s+([\u4e00-\u9fff]{4,})$", stripped)
        if match and match.group(2).endswith("一") and match.group(2)[-2] not in "第唯之十百千万零二三四五六七八九初周高大单同合归不专如":
            stripped = match.group(1)
        if stripped == value:
            break
        value = stripped
    return value


def _strip_trailing_country_genre_paste(value: str) -> str:
    """Drop trailing '泰国 萌宠 爱情' style country + genre tag dumps."""
    toks = value.split()
    if len(toks) < 3:
        return value
    for idx in range(1, len(toks) - 1):
        if _PASTE_COUNTRY_TOKEN_RE.match(toks[idx]) and all(
            _PASTE_COUNTRY_TOKEN_RE.match(t) or _PASTE_GENRE_TOKEN_RE.match(t) or _PASTE_YEAR_TOKEN_RE.match(t)
            for t in toks[idx + 1:]
        ):
            return " ".join(toks[:idx])
    return value


def _clean_title_tail(value: str) -> str:
    """Clean tags, unclosed/metadata parens, blurbs, and colon director tails."""
    value = _LEADING_EMOJI_RE.sub("", value).strip(" 《》「」『』")
    if non_film_post_reason(value):
        return ""
    while True:
        stripped = _LEADING_TAG_RE.sub("", value)
        if stripped == value:
            stripped = _LEADING_HEADER_RE.sub("", value)
        if stripped == value:
            break
        value = stripped.strip()
    blurb_match = _LEADING_BLURB_RE.match(value)
    if blurb_match:
        candidate = re.sub(r"^《([^《》]+)》\s*", r"\1 ", blurb_match.group(1).strip())
        if candidate and not re.fullmatch(r"(?:第?\d+[部季集期]?|EP?\d+)", candidate, re.I):
            if _clean_title_tail(candidate):
                value = candidate
    value = _strip_unclosed_trailing_parens(value)
    value = value.rstrip(" :：、,，")
    value = _strip_closed_meta_parens(value)
    value = _TAIL_CREDIT_RE.sub("", value)
    tech_parts = _COMPOUND_TECH_TAIL_RE.split(value, maxsplit=1)
    had_tech_tail = len(tech_parts) > 1
    value = tech_parts[0]
    value, had_split_tag = _split_at_tag_tail(value)
    had_tag = had_tech_tail or had_split_tag
    if had_tag:
        year_match = re.match(r"^(.+?)\s+((?:19|20)\d{2})$", value.strip())
        if year_match and 1888 <= int(year_match.group(2)) <= 2030 and re.search(r"[\u4e00-\u9fff]", year_match.group(1)):
            value = year_match.group(1)
    value = re.sub(r"(?:\s+tt\d{2,}\s*$|\s*\btt\d{4,}\d*)", "", value, flags=re.I)
    value = re.sub(
        r"\s*[｜|]\s*(?:豆瓣|\d{4}\b|[\u4e00-\u9fff]{1,5}语字幕|中字|双字|4[kK]|1080|HDR|UHD).*$",
        "",
        value,
    )
    if had_tag:
        value = re.sub(r"\s+(?:第\d+[集期]?|EP?\d+)\s*$", "", value, flags=re.I)
    for match in re.finditer(r"[，,]", value):
        head = value[:match.start()].strip()
        tail = value[match.end():].strip()
        if head and _COMMA_BLURB_TAIL_RE.match(tail):
            value = head
            break
    value = _TAIL_AWARD_RE.sub("", value)
    value = _TAIL_CREW_RE.sub("", value)
    value = _TAIL_BLURB_RE.sub("", value)
    value = _TAIL_RATING_RE.sub("", value)
    value = value.rstrip("，,、:： ")
    value = _GENRE_TAIL_RE.sub("", value)
    value = _strip_trailing_country_genre_paste(value)
    value = _strip_closed_meta_parens(value)
    trailing_stripped = re.sub(
        r"\s+(?:(?:生肉|熟肉)?(?:中[\u4e00-\u9fff]{1,2}双字|双语双字|简繁双字|双字|中字|英字|无字|生肉|熟肉)"
        r"|影片|(?:资源|网盘|分享|补档)?链接)\s*$",
        "",
        value,
    )
    if trailing_stripped != value:
        value = re.sub(r"\s+(?:第\d+[集期]?|EP?\d+)\s*$", "", trailing_stripped, flags=re.I)
    # 「片名 : 导演」是资源站粘贴，不是片名词。英文冒号副标题（含拉丁字母）保留；重复出现时剥干净。
    while True:
        stripped = re.sub(
            r"\s+[:：]\s*(?:(?!.*[A-Za-z])[^:：]{1,24}|"
            r"[\u4e00-\u9fff·•]+(?:\s+[\u4e00-\u9fff·•]+){0,2}"
            r"(?:\s+(?:tt\d+|WE|WEB[-_ ]?(?:DL|RIP)?|HD(?:R|TV)?|UH[D]?|BD(?:RIP)?|DV(?:DRIP)?|REMUX|HEVC|1080?[pP]?|2160?[pP]?|720[pP]?|[48]K|[A-Z]{1,3}|[\u4e00-\u9fff]{1,2}|\+))*)"
            r"\s*[:：]?\s*$",
            "",
            value,
        )
        if stripped == value:
            break
        value = stripped
    value = re.sub(
        r"\s*\+\s*(?:[\u4e00-\u9fff]{1,4}|(?:4[kK]|1080[pP]?|2160[pP]?|HDR?(?:10\+?)?|UHD|WEB?)\S*)?\s*$",
        "",
        value,
    )  # split at " 4K" or truncated "+ 官" leaves residue
    value = value.rstrip("，,、:： ")
    value = re.sub(r"\s+第\d+\s*$", "", value)
    value = _strip_year_cast_dump(value)
    value = _strip_repeated_foreign_frame(value)
    value = _strip_truncated_cn_after_foreign(value)
    value = _strip_trailing_foreign_title(value)
    value = _strip_trailing_cjk_residue(value)
    cleaned = re.sub(r"\s+", " ", value).strip(" :：、,，《》「」『』")
    if non_film_post_reason(cleaned) or (_is_tech_tag_only(cleaned) and cleaned != "修复"):
        return ""
    return cleaned


def _is_meta_bracket(inner: str) -> bool:
    """True when bracket contents are awards, tags, years, or country/crew metadata."""
    cleaned = _LEADING_EMOJI_RE.sub("", inner).strip(" 《》「」『』")
    if not cleaned:
        return True
    if (
        _AWARD_PREFIX_RE.match(cleaned)
        or _BADGE_BRACKET_RE.match(cleaned)
        or _STANDALONE_TAG_RE.match(cleaned)
        or _CHANNEL_HEADER_BODY_RE.match(cleaned)
        or _is_tech_tag_only(cleaned)
    ):
        return True
    return not _clean_title_tail(cleaned)



_DAILY_SHARE_RE = re.compile(r"^每日电影分享(?:（[^）]*）|\([^)]*\))?\s*")
_PIANMING_RE = re.compile(r"片名\s*[:：]?\s*([^\s原名又名【】]+)")
_BRACKET_TITLE_RE = re.compile(r"【([^【】]+)(?:】|$)")


def _strip_daily_share_header(value: str) -> str:
    return _DAILY_SHARE_RE.sub("", value).strip()


def _film_name_from_text(text: str) -> str:
    """Recover a film name hidden behind a share label or bracket."""
    text = safe_text(text)
    if not text:
        return ""
    named = _PIANMING_RE.search(text)
    if named:
        candidate = named.group(1).strip(" ：:，,")
        if candidate and candidate not in GENERIC_LABELS:
            return candidate
    for match in _BRACKET_TITLE_RE.finditer(text):
        inner = match.group(1).strip()
        inner = re.split(r"\s*[（(]", inner, maxsplit=1)[0].strip()
        if not inner or inner in GENERIC_LABELS or inner.startswith("见评") or _is_tech_tag_only(inner):
            continue
        if re.search(r"[\u4e00-\u9fffA-Za-z]", inner):
            return inner
    stripped = _strip_daily_share_header(text)
    if stripped != text:
        stripped = re.sub(r"[（(][^）)]*$", "", stripped).strip()
        stripped = re.sub(r"\s+[A-Za-z]{1,8}$", "", stripped).strip()
        if stripped and stripped not in GENERIC_LABELS:
            return stripped
    return ""


def _title_from_year_prefix(text: str) -> str:
    """Extract film names from year-prefixed or Title (YYYY) share text."""
    text = safe_text(text)
    if not text:
        return ""
    text = re.sub(r"【[^】]*字幕组[^】]*】", " ", text)
    text = re.sub(r"【随机荐片】", " ", text)
    text = re.sub(r"随机荐片", " ", text)
    m = re.match(r"^(?:19|20)\d{2}\s+([^（(【\n★]{1,40}?)\s*(?:[（(【★]|$)", text.strip())
    if m:
        cand = m.group(1).strip(" 《》「」")
        if cand and cand not in GENERIC_LABELS and "字幕组" not in cand:
            return cand
    m = re.match(r"^([^（(【\n]{1,40}?)\s*\((?:19|20)\d{2}\)", text.strip())
    if m:
        cand = m.group(1).strip(" 《》「」")
        if cand and cand not in GENERIC_LABELS and "字幕组" not in cand:
            return cand
    m = re.search(r"《([^》]{1,40})》", text)
    if m:
        cand = m.group(1).strip()
        cand = re.split(r"\s+[A-Za-z]", cand, maxsplit=1)[0].strip()
        if cand and cand not in GENERIC_LABELS and "字幕组" not in cand:
            return cand
    return ""


def recover_display_title(raw_title: str, meta_title: str, link_titles: list[str], douban: str, synopsis: str = "", weibo_bids: list[str] | None = None) -> str:
    """Choose a film name, not a share-post label."""
    raw_title = safe_text(raw_title)
    meta_title = safe_text(meta_title)
    blob = " ".join([raw_title, meta_title, *link_titles, synopsis])
    for bid in weibo_bids or []:
        override = WEIBO_BID_TITLE_OVERRIDES.get(str(bid).strip())
        if override:
            return override
    if douban in DOUBAN_TITLE_OVERRIDES:
        return DOUBAN_TITLE_OVERRIDES[douban]
    if "花絮" in raw_title and "点评" in raw_title:
        return ""
    if (
        SUBGROUP_TITLE_RE.search(raw_title)
        or SUBGROUP_TITLE_RE.search(meta_title)
        or "随机荐片" in raw_title
        or "随机荐片" in meta_title
        or ("灵感源自" in raw_title and "》" in raw_title)
        or raw_title in {"电影评论", "随机荐片"}
    ):
        for text in [raw_title, meta_title, synopsis, *link_titles]:
            recovered = _title_from_year_prefix(text) or _film_name_from_text(text)
            if recovered and recovered not in GENERIC_LABELS and "字幕组" not in recovered and "随机荐片" not in recovered:
                return recovered
        return ""

    if re.search(r"夸\s*\+\s*度", blob) or re.fullmatch(r"(?:4K)?HDR\s*夸", clean_title(raw_title) or raw_title):
        return ""
    if "补联译武磐" in raw_title or "补联译武磐" in meta_title:
        return ""

    candidates = []
    for text in [raw_title, meta_title, *link_titles]:
        recovered = _film_name_from_text(text)
        if recovered:
            candidates.append(recovered)
        cleaned = clean_title(_strip_daily_share_header(text))
        if cleaned:
            candidates.append(cleaned)

    def _usable(candidate: str) -> bool:
        if not candidate:
            return False
        if candidate in GENERIC_LABELS:
            return False
        if re.fullmatch(r"[A-Z]\d+", candidate):
            return False
        if re.fullmatch(r"联译\s*\d{4}", candidate):
            return False
        if candidate.startswith("🔗") or candidate.endswith("见评"):
            return False
        return True

    chosen = ""
    # Prefer the longest usable cleaned raw title before short meta suffixes.
    for text in [raw_title, *link_titles, meta_title]:
        cleaned = clean_title(_strip_daily_share_header(text))
        if _usable(cleaned):
            chosen = cleaned
            break
    if not chosen:
        for text in [raw_title, meta_title, *link_titles]:
            recovered = _film_name_from_text(text)
            if _usable(recovered):
                chosen = recovered
                break
    if not chosen:
        for candidate in candidates:
            if _usable(candidate):
                chosen = candidate
                break

    if chosen in {"手册"} and douban == "1307363":
        chosen = "十日拍拖手册"
    if chosen in {"不错", "拍得不错"} or (
        ("拍得不错" in blob or "GOOD TAKE" in synopsis)
        and chosen in {"不错", "拍得不错", ""}
    ):
        recovered = _film_name_from_text(synopsis) or _title_from_year_prefix(synopsis)
        if _usable(recovered) and recovered not in {"不错", "拍得不错", "GOOD TAKE"}:
            chosen = recovered
        else:
            chosen = ""
    if chosen == "电影手册" and "美丽的自由" in synopsis:
        chosen = "美丽的自由"
    if (chosen == "A4" or raw_title.startswith("A4")) and douban == "30145677":
        chosen = "青春共体"
    if chosen == "推荐" and "克拉拉与太阳" in blob:
        chosen = "克拉拉与太阳"
    if chosen in {"崭新之日", "痕迹"} and "蜘蛛侠" in blob:
        chosen = "蜘蛛侠：崭新之日"
    if chosen == "痕迹" and ("神探" in blob or "崔寻" in synopsis or "张译" in synopsis):
        chosen = "神探之痕迹"
    if chosen in GENERIC_LABELS or re.fullmatch(r"[A-Z]\d+", chosen or "") or (chosen or "").startswith("🔗"):
        return ""
    return chosen


def clean_title(value):
    if non_film_post_reason(value):
        return ""
    value = _LEADING_EMOJI_RE.sub("", str(value or "")).strip(" 《》「」『』")
    value = _strip_daily_share_header(value)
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
            if not cleaned_tail or (
                not _AWARD_PREFIX_RE.match(before.strip())
                and (_is_meta_bracket(tail) or _looks_like_truncated_tech_bracket(tail))
            ):
                return _clean_title_tail(before)
            return cleaned_tail
    else:
        award_guillemet = re.match(r"^([^《》]+?)《([^《》]+)(?:》.*)?$", value)
        if award_guillemet and _AWARD_PREFIX_RE.match(award_guillemet.group(1).strip()):
            value = award_guillemet.group(2)
    return _clean_title_tail(value)


_CN_FEST_BULLET_RE = re.compile(
    r"^(?:★\s*(?:第?\d+届|\d{4}年?|入选)[^★。！？“\"《\n]{2,55}?"
    r"(?:最佳\S+|(?:动画类短片\s*)?(?:评审?|评委)?团大?奖(?:\s+世界)?|剧作家和作曲家协会奖|银海豚奖|特别奖|提名|获奖|世界首映|首映)"
    r"(?=\s|$|★)\s*)+"
)
_WEIBO_EMOJI_RE = re.compile(r"\[(?:doge|期待|捂嘴哭|努力|苦涩|偷笑|允悲|泪|awsl)\]")
_SHARE_JUNK_SYN_RE = re.compile(
    r"本微博不发布任何电影资源"
    r"|汉化[0-9一二三四五六七八九十百千万]+周年纪念日"
    r"|作者\s*[:：].{0,40}垮\s*[:：]?$"
    r"|^这是.{0,12}(?:翻译计划|合集).{0,80}(?:公众号|永久封禁|更新计划)"
    r"|^(?:导演)?合集\s*\d+部\b"
    r"|拿走点的赞|球球了|快来见识下反向爆火的电影|\bTC版\b"
    r"|^客串\s*第.{1,4}集\s*献唱"
    r"|^(?:方便下载传到网盘了|补发\s*[&＆]\s*新增[^：:]*|链接)[:：]?$"
    r"|^.{1,40}电影节最新纪录\s*$",
    re.I,
)


def _has_film_info(text: str) -> bool:
    """True when text still carries director/award/festival/plot cues worth keeping."""
    return bool(
        re.search(
            r"执导|自编自导|导演|主演|编剧|获奖|提名|入围|奥斯卡|电影节|金熊|金狮|金棕榈|金豹|"
            r"圣丹斯|戛纳|柏林|威尼斯|欧洲电影奖|洛迦诺|审团|评审团|最佳|讲述|故事|改编|纪录长片|"
            r"纪录片|短片|动画|剧情片|喜剧|惊悚|关于|生活|发现|面对|导演作品",
            text,
        )
    )


def _normalize_douban_fields(text: str) -> str:
    """Collapse ◎导 演 / ◎类 别 spaced labels into 导演/类型 for parsing."""
    s = text
    s = re.sub(r"◎\s*译\s*名", "译名", s)
    s = re.sub(r"◎\s*片\s*名", "片名", s)
    s = re.sub(r"◎\s*年\s*代", "年代", s)
    s = re.sub(r"◎\s*产\s*地", "产地", s)
    s = re.sub(r"◎\s*类\s*别", "类型", s)
    s = re.sub(r"◎\s*语\s*言", "语言", s)
    s = re.sub(r"◎\s*上\s*映\s*日\s*期", "上映日期", s)
    s = re.sub(r"◎\s*片\s*长", "片长", s)
    s = re.sub(r"◎\s*导\s*演", "导演", s)
    s = re.sub(r"◎\s*编\s*剧", "编剧", s)
    s = re.sub(r"◎\s*主\s*演", "主演", s)
    s = re.sub(r"◎\s*IMDb[^\s]*", "IMDb", s, flags=re.I)
    return s


def _clean_person_name(name: str) -> str:
    name = re.sub(r"\btt\d{5,}\b", "", name)
    name = re.sub(r"(?:WEB[-_ ]?DL|1080p|2160p|无字|夸克|百度).*$", "", name, flags=re.I)
    name = re.split(r"\s{2,}|\s(?=编剧|主演|类型|又名|原名|制片|上映|片长|IMDb)", name.strip())[0]
    # Prefer Chinese / first token before latin full name when both present
    m = re.match(r"^([\u4e00-\u9fff·•\.]{2,20})", name.strip())
    if m:
        return m.group(1).strip(" /")
    name = re.sub(r"\s+[A-Z][a-z].*$", "", name).strip(" /")
    return name.strip(" /")[:30]


def _compact_meta_block(text: str) -> str:
    """Keep title/director/awards from a Douban-style field dump; drop tech tails."""
    s = _normalize_douban_fields(text)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\btt\d{5,}\b", " ", s)
    s = re.sub(r"(?:WEB[-_ ]?DL|1080p|2160p|无字|夸克|百度|迅雷)\S*", " ", s, flags=re.I)
    s = re.sub(r"^【?\s*🔗\s*[:：]?\s*", "", s).strip()
    s = re.sub(r"^洗版\b[^\u4e00-\u9fff◎译片导]{0,40}", "", s).strip()
    s = re.sub(r"\s+", " ", s).strip()
    parts = []
    m_title = re.search(r"(《[^》]+》)", s)
    if not m_title:
        m_title = re.search(r"(?:译名|片名)\s*[:：]?\s*([^\s/◎]{1,40})", s)
    if not m_title:
        m_title = re.match(r"^([\u4e00-\u9fffA-Za-z0-9·：:：]{1,40})", s)
    if m_title:
        t = m_title.group(1).strip().split("/")[0].strip()
        if not t.startswith("《") and re.search(r"[\u4e00-\u9fff]", t):
            t = f"《{t}》"
        if t and len(t) <= 42:
            parts.append(t)
    m_dir = re.search(
        r"导演\s*[:：]?\s*([^类型制片国家语言上映片长IMDb又名原名编剧主演年代产地]{2,60})",
        s,
    )
    if m_dir:
        name = _clean_person_name(m_dir.group(1))
        if name and len(name) >= 2:
            parts.append("导演：" + name)
    # Free-form "奥斯卡提名纪录片导演X最新短片" — keep once, skip duplicate 导演：
    m_free = re.search(r"((?:奥斯卡|戛纳|柏林|威尼斯)[^。，]{0,20}导演[^。，]{2,36})", s)
    if m_free:
        free = m_free.group(1).strip()
        # If we already have 导演：same person, prefer the richer free phrase alone
        if parts and parts[-1].startswith("导演：") and parts[-1][3:] in free:
            parts[-1] = free
        elif free not in "".join(parts):
            parts.append(free)
    m_awards = re.findall(
        r"(?:★\s*)?(?:第?\d+届[^★。，]{2,48}?(?:最佳\S+|提名|大奖|金豹奖|金熊奖|金狮奖|金棕榈|审团大奖))",
        s,
    )
    for a in m_awards[:4]:
        a = re.sub(r"\s+", " ", a).strip(" ★")
        if a and a not in "".join(parts):
            parts.append(a)
    m_genre = re.search(r"(?:类型|类别)\s*[:：]?\s*(.+?)(?=\s*(?:导演|编剧|主演|产地|语言|上映|片长|IMDb|制片)|$)", s)
    if m_genre and not any(x in "".join(parts) for x in ("纪录", "剧情", "短片", "动画", "喜剧", "惊悚")):
        g = m_genre.group(1).strip().split("制片")[0]
        g = re.split(r"\s*(?:导演|编剧|主演)\b", g)[0].strip(" /")
        g = re.sub(r"\s+", "", g)
        if g and len(g) <= 24:
            parts.append(g)
    out = " ".join(dict.fromkeys(p for p in parts if p)).strip()
    # Drop trailing truncated field crumbs
    out = re.sub(r"\s*(?:制片国家|制片国家/地|IMDb)\s*$", "", out).strip()
    return out if _has_film_info(out) or (len(out) >= 8 and "导演" in out) else ""



def clean_synopsis(value):
    """Strip Weibo share-post packaging/credits; keep director, awards, and real plot."""
    raw = safe_text(value).replace("￼", "").replace("​", "").strip()
    paren_dir_keep = ""
    if not raw:
        return ""
    # Whole-string share junk with no recoverable film info.
    if _SHARE_JUNK_SYN_RE.search(raw) and not _has_film_info(raw):
        return ""
    if re.fullmatch(r"[^。！？.!?]{1,40}\s+\S{2,20}主演(?:台剧|日剧|韩剧|美剧|港剧|英剧|电影)", raw):
        return ""
    if "推荐指数" in raw and not re.search(r"(?:剧情简介|剧情梗概)\s*[:：]", raw):
        return ""

    s = re.sub(r"\s+", " ", raw).strip()
    had_share_wrapper = False

    without_emojis = _WEIBO_EMOJI_RE.sub("", s).strip()
    if without_emojis != s:
        s = without_emojis
        had_share_wrapper = True

    m_plot = re.search(r"(?:剧情简介|剧情梗概)\s*[:：]\s*", s)
    if m_plot:
        s = s[m_plot.end():].strip()
        had_share_wrapper = True
    else:
        m_brief = re.match(
            r"^.{1,100}?(?:4K|HDR|杜比|蓝光|中英|中字|双字|内嵌|内封|外挂|主演\s*[:：]).{0,60}?\s简介\s*[:：]\s*",
            s, re.I,
        )
        if m_brief:
            s = s[m_brief.end():].strip()
            had_share_wrapper = True

    before = s
    s = re.sub(r"^[✈️🌊🔥🎬🔗*]+\s*", "", s)
    s = re.sub(r"^【\s*🔗\s*[:：]?\s*", "", s)
    s = re.sub(
        r"^(?:【[^】]*】\s*)+",
        lambda m: "" if ("导言" in m.group(0) or chr(92) in m.group(0) or "每日" in m.group(0)) else m.group(0),
        s,
    ).strip()
    if s != before:
        had_share_wrapper = True

    # 「自译推荐」…JP-390，翻译&校对&压制：…  — drop wrapper, keep film sentences after.
    if re.match(r"^「自译", s) or "自译推荐" in s[:24]:
        had_share_wrapper = True
        m_credit = re.search(
            r"(?:丨|\|)\s*JP-\d+\s*[，,。.\s]*(?:(?:翻译|校对|后期|压制)[^，,]*)*[，,。.\s]*",
            s,
        )
        if m_credit:
            s = s[m_credit.end():].strip()
        else:
            s = re.sub(r"^「自译[^」]*」\s*", "", s).strip()
            s = re.sub(r"^自译推荐\s*", "", s).strip()
            s = re.sub(
                r"^.{0,80}?翻译\s*[&＆/、]?\s*校对\s*[&＆/、]?\s*后期\s*[&＆/、]?\s*压制\s*[:：]\s*\S+\s*[，,。.\s]*",
                "", s,
            ).strip()
        # Prefer the sentence that starts at the first 《real title》 after credits.
        m_book = re.search(r"《[^》]+》[^【]{0,80}(?:导演|自编自导|执导|入围|提名)", s)
        if m_book:
            s = s[m_book.start():].strip()
        else:
            s = re.sub(
                r"^(?:最新高口碑|高口碑)?[^【]{0,40}【[^】]+】\s*(?:\((?:19|20)\d{2}\)|（(?:19|20)\d{2}）)?\s*",
                "", s,
            ).strip()
            s = re.sub(r"^第\d+届[^，,]{0,50}(?:最佳\S+|大奖)?\s*", "", s).strip()
        s = re.sub(r"[，,。.\s]*原创中字.*$", "", s).strip()

    while True:
        nxt = re.sub(
            r"^(?:本片)?(?:(?:翻译|校对|校队|后期|压制|时间轴|字幕)(?:\s*[&/&、]\s*)?)+\s*[:：]\s*\S+(?:[，,。.\s]+)?",
            "", s,
        ).strip()
        if nxt == s:
            break
        s = nxt
        had_share_wrapper = True

    # Mid-string translator credits.
    before = s
    s = re.sub(
        r"[，,。.\s]*(?:本片)?(?:(?:翻译|校对|校队|后期|压制|时间轴)(?:\s*[/&、]\s*)?)+\s*[:：]\s*[^，。]{1,30}",
        "", s,
    ).strip()
    if s != before:
        had_share_wrapper = True

    if had_share_wrapper:
        s = re.sub(
            r"^[^。！？]{0,60}(?:原创中(?:英双)?字|中英双字|中法双字|中德双字)[。，,\s]*",
            "", s,
        ).strip()

    is_meta_block = bool(
        re.match(r"^洗版\b", s)
        or re.search(r"(?:^|\s)◎\s*(?:译\s*名|片\s*名)", s)
        or re.search(r"(?:^|\s)片名\s+\S+.*?(?:原名|又名|导演)", s)
        or (re.search(r"导演\s*[:：]", s) and re.search(r"(?:编剧|主演|类型|制片国家|上映日期)\s*[:：]", s))
        or (re.search(r"(?:^|\s)片名\s+\S+", s) and re.search(r"(?:^|\s)导演\s+", s))
    )
    if is_meta_block:
        had_share_wrapper = True
        m_imdb = re.search(r"IMDb\s*[:：]?\s*tt\d+\s*", s, re.I)
        if m_imdb and len(s[m_imdb.end():].strip()) >= 8 and _has_film_info(s[m_imdb.end():]):
            s = s[m_imdb.end():].strip()
        else:
            compacted = _compact_meta_block(s)
            return compacted

    # Salvage "(国家 导演名)" credits before edition stripping eats them.
    m_paren_dir = re.search(
        r"[（(]((?:美国|英国|法国|德国|日本|韩国|意大利|西班牙|瑞典|丹麦|荷兰|比利时|瑞士|爱尔兰|澳大利亚|加拿大|中国|伊朗|土耳其|黑山|波兰|匈牙利|葡萄牙|巴西|阿根廷|希腊|捷克|奥地利|苏联|俄罗斯|墨西哥|南斯拉夫|塞尔维亚|罗马尼亚|保加利亚|克罗地亚|斯洛伐克|泰国|印度|越南|菲律宾|中国香港|中国台湾|香港|台湾)[^）)]{2,40})[）)]",
        s,
    )
    if m_paren_dir:
        inner = m_paren_dir.group(1).strip()
        # "法国 埃里克·托莱达诺 / 奥利维埃·纳卡什" or "黑山 佩塔尔…"
        names = re.sub(
            r"^(?:美国|英国|法国|德国|日本|韩国|意大利|西班牙|瑞典|丹麦|荷兰|比利时|瑞士|爱尔兰|澳大利亚|加拿大|中国|伊朗|土耳其|黑山|波兰|匈牙利|葡萄牙|巴西|阿根廷|希腊|捷克|奥地利|苏联|俄罗斯|墨西哥|南斯拉夫|塞尔维亚|罗马尼亚|保加利亚|克罗地亚|斯洛伐克|泰国|印度|越南|菲律宾|中国香港|中国台湾|香港|台湾)\s*",
            "",
            inner,
        ).strip()
        if (
            names
            and re.search(r"[\u4e00-\u9fffA-Za-z·]", names)
            and len(names) <= 40
            and names not in {"导演", "主演", "编剧", "制片", "未知"}
            and not re.fullmatch(r"(?:导演|主演|编剧)+", names)
        ):
            paren_dir_keep = "导演：" + names.split("（")[0].strip()

    if re.match(r"^.{1,80}?\s超清\s+(?:自压|中英)", s) and not _has_film_info(s):
        return ""

    before = s
    # Strip edition / subtitle-language packaging, but do NOT strip award lines.
    s = re.sub(
        r"^(?:19|20)\d{2}\s+[^年，。！？\s][^年，。！？]{0,28}?\s*"
        r"(?:(?:中[英法日德韩俄西葡意阿]?(?:双[语字]|字幕)|[一-鿿]{1,4}语(?:中英?双字|中字|双字|字幕)|"
        r"全面注释版|正式修订版|修订版|修复版|中英双语|中法双语|中德双语|中字|双字)\s*)+"
        r"(?:（[^）]{1,40}）|\([^)]{1,40}\))?\s*",
        "", s,
    ).strip()
    # Year + title + (country directors) before awards — keep awards.
    s = re.sub(
        r"^(?:19|20)\d{2}\s+[^★年，。！？\s][^★年，。！？]{0,28}?\s*(?:（[^）]{1,40}）|\([^)]{1,40}\))?\s*(?=★)",
        "", s,
    ).strip()
    # Trailing subtitle-language tags only.
    s = re.sub(
        r"(?:^|[，,\s])(?:阿拉伯|希伯来|英语|法语|德语|日语|韩语|俄语|西班牙语|葡萄牙语|意大利语|中英|中法|中德)?(?:/[^/\s]{1,12})*(?:中英双字|中文字幕|中英字幕|中字|双字|字幕)\s*$",
        "", s,
    ).strip()
    s = re.sub(r"^(?:原创中(?:英双)?字|中英双字|中法双字|中德双字|中文字幕|内封中字|内嵌中字|外挂中字)[。，,\s]*", "", s).strip()
    if s != before:
        had_share_wrapper = True

    # Remove self-press / tech prefixes when a plot / film-info sentence follows.
    # Require a real tech token — do not allow an all-optional group to match empty.
    before = s
    s = re.sub(
        r"^.{1,100}?\s+(?:蓝光\s*)?(?:"
        r"自压(?:官方|人工)?(?:中英双字|中英字幕|官中|中字|4K\+?1080P?内嵌官双|4K\+?1080P?内嵌官中)?"
        r"|自压(?:4K\+?1080P?|4K|1080[Pp])(?:内嵌|内封)?(?:官双|官中|中英双字|中英字幕|中字)?"
        r"|(?:4K\+?1080P?|4K|1080[Pp])(?:内嵌|内封)(?:官双|官中|中英双字|中英字幕|中字)"
        r"|内封官中"
        r")\s*(?:最新)?\s*",
        "", s,
    ).strip()
    if s != before:
        had_share_wrapper = True
    # Prefer 改编自…plot when edition noise still prefixes the line.
    m_adapt = re.search(r"(改编自[^。]{4,80}[。.]?\s*(?:[\u4e00-\u9fff].{8,})?)", s)
    if m_adapt and _has_film_info(m_adapt.group(1)) and len(m_adapt.group(1)) >= 12:
        head = s[: m_adapt.start()]
        if re.search(r"(?:自压|内嵌|内封|4K|1080|中字|双字)", head) or len(head) <= 60:
            s = m_adapt.group(1).strip()
            had_share_wrapper = True

    
    before = s
    s = re.sub(r"^本次翻译[，,]?\s*我组[^。！？.!?]*[。！？.!?]\s*", "", s).strip()
    s = re.sub(r"^感谢微博网友@\S+\s*的投稿[，,]?\s*带来他自译的这部《[^》]+》。\s*", "", s).strip()
    s = re.sub(r"^个人自译过的《[^》]+》\s*的?", "", s).strip()
    # Strip ONLY trailing subtitle tags after a kept 《title》 film-info line — do not wipe the line.
    s = re.sub(
        r"(《[^》]+》\s*(?:[一-鿿A-Za-z·/]+(?:主演|导演作品|执导)\s*|[^。！？]*?(?:提名|获奖|展映)作品\s*)+)"
        r"[一-鿿/]+(?:双字|字幕|中字)\s*$",
        r"\1", s,
    ).strip()
    s = re.sub(r"^《[^》]+》\s*(?:（(?:19|20)\d{2}）|\((?:19|20)\d{2}\))?\s*(?:中文字幕|中英字幕|中英双字|中字)\s*$", "", s).strip()
    s = re.sub(r"^《[^》]+》\s*(?:内嵌|内封|外挂)[^。！？]{0,40}$", "", s).strip()
    if s != before:
        had_share_wrapper = True

    before = s
    s = re.sub(r"[，,。.\s]*根据随机荐片系统自动抽取.*$", "", s).strip()
    s = re.sub(r"[，,。.\s]*(?:这是)?[^\s，。]{1,12}提供的(?:高清)?重压制版.*$", "", s).strip()
    s = re.sub(
        r"[，,。.\s]*(?:本片)?(?:(?:译者|翻译|校对|校队|后期|压制|字幕来源|字幕来自|时间轴)(?:\s*[/&、]\s*)?)+\s*[:：].*$",
        "", s,
    ).strip()
    s = re.sub(r"[，,。.\s]*翻译不易[，,]?\s*转载请注明出处.*$", "", s).strip()
    s = re.sub(r"[，,。.\s]*中文字幕来自@\S+.*$", "", s).strip()
    s = re.sub(r"[，,。.\s]*如果被吞了.*$", "", s).strip()
    s = re.sub(r"[，,。.\s]*感谢\s*@.*$", "", s).strip()
    s = re.sub(r"[，,。.\s]+(?:已出[，,]?|内封[^，。]+|外挂[^，。]+|原创中(?:英双)?字)?[，,\s]*源\s*$", "", s).strip()
    s = re.sub(r"[，,\s]*已出\s*$", "", s).strip()
    s = re.sub(r"[，,\s]*（其他有剧透）\s*$", "", s).strip()
    s = re.sub(r"\s*[（(][^)）]{0,4}$", "", s).strip()
    # Truncated dangling book-title at end (e.g. 法国新片《错觉而已)
    s = re.sub(r"(?:^|\s+)(?:[一-鿿]{1,6}新片)?《[^》]+$", "", s).strip()
    s = re.sub(r"\s*。\s*《[^》]+》\s*$", "。", s).strip()
    # Pure tech lines with no film info.
    if re.search(r"(?:WEB[-_ ]?DL|1080p|2160p|无字\s*[｜|])", s, re.I) and not _has_film_info(s):
        return ""
    if re.search(r"(?:4KHDR|杜比视界|DTS环绕声|\d+(?:\.\d+)?GB\b)", s, re.I) and not _has_film_info(s):
        return ""
    if s != before:
        had_share_wrapper = True

    s = re.sub(r"[，,、]\s*$", "", s).strip()
    s = re.sub(r"\s+", " ", s).strip(" ，,")


    # Strip trailing bluray / size / subtitle-library packaging; keep preceding film copy.

    s = re.sub(r"(（(?:19|20)?\d{2}\)|\((?:19|20)?\d{2}\))\s*中文字幕\s*", r"\1 ", s).strip()

    before = s
    s = re.sub(
        r"[，,。.\s]*蓝光\s*1080P?[，,]?\s*\d+(?:\.\d+)?G[Bb]?.*$",
        "",
        s,
        flags=re.I,
    ).strip()
    s = re.sub(
        r"[，,。.\s]*(?:外挂|内封|内嵌)?中文字幕(?:取自|来自|来自于)?\S.*$",
        "",
        s,
    ).strip()
    s = re.sub(
        r"[，,。.\s]*外挂中文字幕取自\S.*$",
        "",
        s,
    ).strip()
    s = re.sub(
        r"[，,。.\s]*感谢微博网友@\S+\s*的投稿[，,]?\s*带来他自译的这部《[^》]+》。\s*",
        " ",
        s,
    ).strip()
    s = re.sub(
        r"[，,。.\s]*该字幕由\S+根据英文字幕自译\s*",
        " ",
        s,
    ).strip()
    s = re.sub(r"[，,。.\s]*官方中字\s*$", "", s).strip()
    s = re.sub(r"\s+", " ", s).strip(" ，,")
    if s != before:
        had_share_wrapper = True

    # Drop leftover translator-only crumbs.
    if re.fullmatch(r"(?:翻译|校对|后期|压制)[:：].*", s):
        return ""
    # Title + (year) + (country director) only — prefer salvaged director credit.
    if paren_dir_keep and re.fullmatch(
        r"[^（(]{1,40}(?:\s*[（(](?:19|20)?\d{2}[）)])?\s*[（(][^）)]{2,40}[）)]\s*",
        s,
    ):
        return paren_dir_keep
    if (not s or len(s) <= 4) and paren_dir_keep:
        return paren_dir_keep
    if not s:
        return ""
    if re.fullmatch(r"《[^》]+》\s*(?:（[^）]*）)?", s):
        return ""
    if re.fullmatch(r"“[^”]{1,20}”", s) or len(s) <= 4:
        return ""
    # Keep award-only lines when they name festivals / prizes.
    if s.startswith("★") and not re.search(r"[。！？]", s) and not _has_film_info(s):
        return ""
    return s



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


def is_preferred_remote_poster(value):
    """True for Douban and TMDB poster URLs (preferred over Weibo CDN fallbacks)."""
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value.strip())
    except ValueError:
        return False
    return url.scheme == "https" and (url.hostname or "").lower() in PREFERRED_POSTER_HOSTS


def is_sinaimg_poster(value):
    """True for Weibo sinaimg CDN poster URLs."""
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value.strip())
    except ValueError:
        return False
    return url.scheme == "https" and bool(SINAIMG_HOST_RE.fullmatch(url.hostname or ""))


def is_allowed_remote_poster(value):
    """Douban/TMDB image hosts, plus Weibo sinaimg CDN as fallback."""
    return is_preferred_remote_poster(value) or is_sinaimg_poster(value)


def find_existing_local_poster(film_id: str) -> str | None:
    """Return existing /posters/<film_id>.<ext> path on disk if non-empty."""
    if not film_id:
        return None
    posters_dir = ROOT / "public" / "posters"
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        path = posters_dir / f"{film_id}{ext}"
        try:
            if path.is_file() and path.stat().st_size > 2000:
                return f"/posters/{path.name}"
        except OSError:
            continue
    return None


def localize_poster_plan(films):
    """Films whose poster is still a remote allowlisted URL, plus the local target."""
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


def _is_cleaner_title(candidate: str, existing: str) -> bool:
    """True when candidate replaces a dirty title without regressing a clean one."""
    if not candidate:
        return False
    if not existing:
        return True
    if candidate == existing:
        return False
    if candidate in GENERIC_LABELS or re.fullmatch(r"[A-Z]\d+", candidate):
        return False
    if existing in GENERIC_LABELS or re.fullmatch(r"[A-Z]\d+", existing):
        return True
    cleaned_existing = clean_title(existing) or existing
    cleaned_candidate = clean_title(candidate) or ""
    # Expanding a known short/generic leftover into a longer already-clean name.
    # Require a title separator so "青春共体 未知后缀标签" cannot win.
    if (
        cleaned_candidate == candidate
        and cleaned_existing
        and len(candidate) > len(cleaned_existing)
        and (
            candidate.endswith(cleaned_existing) is False
            and (
                candidate.startswith(cleaned_existing + "：")
                or candidate.startswith(cleaned_existing + ":")
                or candidate.startswith(cleaned_existing + "·")
                or cleaned_existing in candidate and any(
                    sep in candidate for sep in ("：", ":", "·")
                ) and normalized(cleaned_existing) in normalized(candidate)
            )
        )
    ):
        # e.g. 崭新之日 -> 蜘蛛侠：崭新之日
        if normalized(cleaned_existing) in normalized(candidate):
            return True
    # A shorter suffix of an existing film name is not cleaner.
    if candidate != cleaned_existing and normalized(candidate) in normalized(existing) and len(candidate) < len(existing):
        return False
    if cleaned_existing != existing:
        # Prefer the cleaned full name over a shorter meta suffix.
        if normalized(candidate) in normalized(cleaned_existing) and len(candidate) < len(cleaned_existing):
            return False
        return candidate == cleaned_existing or (
            normalized(cleaned_existing) in normalized(candidate) and len(candidate) <= len(cleaned_existing) + 2
        )
    # Existing title is already a film name. Keep it.
    return False


def _extract_img_bytes_ext(data: bytes) -> str | None:
    """Return image file extension when bytes have a valid JPEG/PNG/WebP signature."""
    if len(data) <= 2000:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _row_looks_mismatched(row, raw_title: str, title: str, meta) -> bool:
    """True when grouped API row metadata contradicts the film's title or post year."""
    if not isinstance(row, dict):
        return False
    douban = str((meta or {}).get("douban_id") or row.get("douban_id") or "").strip()
    if douban in MISMATCHED_ENRICH_DOUBAN_IDS:
        return True
    row_intro = (row.get("intro") or "").strip()
    meta_intro = ((meta or {}).get("intro") or "").strip()

    # Year contradiction check (for unverified rows where backend fuzzy-matched an unrelated film)
    row_year = _extract_year(row)
    if not douban and row_year is not None:
        title_years = [int(y) for y in re.findall(r"(?:^|[\s(（])((?:19|20)\d{2})(?=[\s)）]|$)", f"{raw_title} {meta_intro[:80]}")]
        if title_years and all(abs(row_year - ty) >= 2 for ty in title_years):
            return True
        imdb_m = re.search(r"tt(\d{7,8})", raw_title)
        if imdb_m and int(imdb_m.group(1)) >= 20000000 and row_year <= 2018:
            return True

    # Opening 《OtherTitle》 contradiction check
    m_open = re.match(r"^《([^》]{1,40})》", row_intro)
    if m_open and not douban:
        embedded = normalized(m_open.group(1))
        hay = normalized(f"{title} {raw_title}")
        if embedded and hay and embedded not in hay and hay not in embedded:
            # Allow references like "《沙丘》编剧..." or "《僵尸肖恩》...主演..."
            if not re.match(r"^《[^》]+》\s*(?:[与和]|编剧|导演|主演|的)", row_intro):
                return True
    return False


def _row_stats(peek) -> dict:
    """Frequency counters across grouped rows to spot backend shared-match collisions."""
    poster_counts = Counter(r.get("poster") for r in peek if isinstance(r, dict) and r.get("poster"))
    intro_counts = Counter(
        (r.get("intro") or "").strip()
        for r in peek
        if isinstance(r, dict) and (r.get("intro") or "").strip()
    )
    return {"poster_counts": poster_counts, "intro_counts": intro_counts}


def poster_candidates_from_sources(meta, row=None, raw_title="", title="", row_stats=None, mismatched=False) -> list[str]:
    """Ordered allowlisted poster URLs: Douban/TMDB preferred, sinaimg as fallback."""
    if mismatched:
        row_fb = ((row or {}).get("poster_fallback") or "").strip()
        row_p = ((row or {}).get("poster") or "").strip()
        return list(dict.fromkeys(u for u in (row_p, row_fb) if is_sinaimg_poster(u)))

    meta = meta or {}
    row = row or {}
    stats = row_stats or {}
    p_counts = stats.get("poster_counts") or {}
    i_counts = stats.get("intro_counts") or {}

    douban = str(meta.get("douban_id") or row.get("douban_id") or "").strip()
    row_poster = (row.get("poster") or "").strip()
    row_intro = (row.get("intro") or "").strip()
    row_bad = _row_looks_mismatched(row, raw_title, title, meta)
    row_preferred_safe = bool(
        is_preferred_remote_poster(row_poster)
        and not row_bad
        and (
            douban.isdigit()
            or (p_counts.get(row_poster, 1) <= 1 and i_counts.get(row_intro, 1) <= 1)
        )
    )

    preferred: list[str] = []
    fallbacks: list[str] = []
    for url, trusted in (
        (meta.get("poster"), True),
        (row_poster, row_preferred_safe or is_sinaimg_poster(row_poster)),
        (meta.get("poster_fallback"), True),
        (row.get("poster_fallback"), True),
    ):
        u = (url or "").strip()
        if not u or not trusted or not is_allowed_remote_poster(u):
            continue
        if is_preferred_remote_poster(u):
            if u not in preferred:
                preferred.append(u)
        elif is_sinaimg_poster(u):
            if u not in fallbacks:
                fallbacks.append(u)
    return preferred + fallbacks


def synopsis_from_sources(meta, row=None, raw_title="", title="", row_stats=None, mismatched=False) -> str:
    """Pick cleanest non-fabricated synopsis; prefer clean Douban intro over Weibo share text."""
    meta = meta or {}
    row = row or {}
    if mismatched:
        return ""
    stats = row_stats or {}
    p_counts = stats.get("poster_counts") or {}
    i_counts = stats.get("intro_counts") or {}
    douban = str(meta.get("douban_id") or row.get("douban_id") or "").strip()

    meta_intro = clean_synopsis(meta.get("intro"))
    if meta.get("intro_from") == "douban" and meta_intro:
        return meta_intro

    row_raw_intro = (row.get("intro") or "").strip()
    row_poster = (row.get("poster") or "").strip()
    if row.get("intro_from") == "douban" and row_raw_intro:
        row_bad = _row_looks_mismatched(row, raw_title, title, meta)
        row_intro_safe = (
            not row_bad
            and (
                douban.isdigit()
                or (i_counts.get(row_raw_intro, 1) <= 1 and p_counts.get(row_poster, 1) <= 1)
            )
        )
        if row_intro_safe:
            cleaned_row = clean_synopsis(row_raw_intro)
            if cleaned_row:
                return cleaned_row

    return meta_intro


def merge_film(imported, new_film):
    """Overlay non-empty incoming fields; re-clean synopsis and keep /posters/."""
    base = dict(imported)
    original_syn = base.get("synopsis") or ""
    cleaned_base = clean_synopsis(original_syn) if original_syn else ""
    updates = {k: v for k, v in new_film.items() if v and k != "streaming"}
    incoming_syn = (new_film.get("synopsis") or "").strip()
    # Prefer a real incoming synopsis; else keep cleaned existing; only blank when both empty.
    if incoming_syn:
        updates["synopsis"] = incoming_syn
    elif cleaned_base:
        updates["synopsis"] = cleaned_base
    elif "synopsis" in base:
        updates["synopsis"] = ""
    if is_local_poster_path(base.get("poster")) and is_http_url(updates.get("poster")):
        updates.pop("poster", None)
    elif is_preferred_remote_poster(base.get("poster")) and is_sinaimg_poster(updates.get("poster")):
        updates.pop("poster", None)
    existing_title = base.get("title") or ""
    incoming_title = updates.get("title") or ""
    if existing_title and incoming_title and not _is_cleaner_title(incoming_title, existing_title):
        updates.pop("title", None)
    cleaned_existing = clean_title(existing_title)
    if existing_title and cleaned_existing and cleaned_existing != existing_title and "title" not in updates:
        updates["title"] = cleaned_existing
    # Drop share-label titles like 拍得不错 when we cannot recover a film name.
    merged_title = updates.get("title", existing_title)
    if merged_title in GENERIC_LABELS or merged_title in {"拍得不错", "GOOD TAKE"}:
        updates["title"] = "" if not existing_title or existing_title in GENERIC_LABELS else existing_title
        if updates.get("title") in GENERIC_LABELS or updates.get("title") in {"拍得不错", "GOOD TAKE"}:
            updates["title"] = existing_title if existing_title not in GENERIC_LABELS else cleaned_existing
    return {**base, **updates}


def _download_poster_direct(poster_url: str, referer: str) -> bytes | None:
    req = urllib.request.Request(
        poster_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": referer,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            return resp.read()
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def _ssh_cmd(identity: str, ssh_host: str, remote_cmd: str) -> list[str]:
    return [
        "ssh", "-i", str(Path(identity).expanduser()), "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=yes",
        "-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/pmux-%C", "-o", "ControlPersist=120",
        ssh_host, remote_cmd,
    ]


def _download_poster_ssh(poster_url: str, referer: str, identity: str, ssh_host: str) -> bytes | None:
    cmd = _ssh_cmd(
        identity,
        ssh_host,
        (
            "curl -fsS --max-time 30 -A "
            + shlex.quote("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            + " -H "
            + shlex.quote(f"Referer: {referer}")
            + " "
            + shlex.quote(poster_url)
        ),
    )
    try:
        res = subprocess.run(cmd, check=True, capture_output=True, text=False, timeout=50)
        return res.stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None


def localize_douban_poster(film_id: str, poster_url: str, identity: str, ssh_host: str) -> str | None:
    """Download a Douban, TMDB, or Weibo sinaimg poster into public/posters/."""
    if not is_allowed_remote_poster(poster_url):
        return None
    existing = find_existing_local_poster(film_id)
    if existing:
        return existing
    host = (urlsplit(poster_url).hostname or "").lower()
    if host == "image.tmdb.org":
        referer = "https://www.themoviedb.org/"
        data = _download_poster_direct(poster_url, referer)
        if not data or not _extract_img_bytes_ext(data):
            data = _download_poster_ssh(poster_url, referer, identity, ssh_host)
    elif is_sinaimg_poster(poster_url):
        referer = "https://weibo.com/"
        data = _download_poster_ssh(poster_url, referer, identity, ssh_host)
    else:
        referer = "https://movie.douban.com/"
        data = _download_poster_ssh(poster_url, referer, identity, ssh_host)
    if not data:
        return None
    ext = _extract_img_bytes_ext(data)
    if not ext:
        return None
    out = ROOT / "public" / "posters" / f"{film_id}{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return f"/posters/{out.name}"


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


def film_from_meta(meta, film_id, title, year, row=None, raw_title="", row_stats=None, mismatched=False):
    meta_safe = {} if mismatched else (meta or {})
    effective_year = None if mismatched else year
    synopsis = synopsis_from_sources(
        meta_safe, row=row, raw_title=raw_title, title=title, row_stats=row_stats, mismatched=mismatched,
    )
    film = {
        "id": film_id, "title": title,
        "synopsis": synopsis,
        "directors": strings(meta_safe.get("directors")),
        "cast": strings(meta_safe.get("actors")), "genres": strings(meta_safe.get("genres")),
        "country": strings(meta_safe.get("countries")), "streaming": [],
    }
    if effective_year is not None:
        film["year"] = effective_year
    original = safe_text(meta_safe.get("original_title"))
    if original and original != title:
        film["titleEn"] = original
    candidates = poster_candidates_from_sources(
        meta_safe, row=row, raw_title=raw_title, title=title, row_stats=row_stats, mismatched=mismatched,
    )
    if candidates:
        film["poster"] = candidates[0]
    runtime = re.search(r"\d+", " ".join(strings(meta_safe.get("durations"))))
    if runtime:
        film["runtime"] = int(runtime.group())
    return film


_CATALOG_JUNK_CHECK_RE = re.compile(
    r"自译推荐|根据?随机荐片|字幕组|翻译[&＆]|校对[&＆]|压制[：:]|内封简?中|内嵌简?中|自压|夸克|百度网盘|\bJP-\d{2,4}\b"
)


def catalog_counts(films: list[dict]) -> dict[str, int]:
    """Count missing posters, missing synopses, and remaining share-junk synopses."""
    no_poster = 0
    no_synopsis = 0
    junk_synopsis = 0
    for film in films:
        if not film.get("poster"):
            no_poster += 1
        syn = str(film.get("synopsis") or "").strip()
        if not syn:
            no_synopsis += 1
        elif clean_synopsis(syn) != syn or _SHARE_JUNK_SYN_RE.search(syn) or _CATALOG_JUNK_CHECK_RE.search(syn):
            junk_synopsis += 1
    return {
        "total": len(films),
        "no_poster": no_poster,
        "no_synopsis": no_synopsis,
        "junk_synopsis_remaining": junk_synopsis,
    }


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
        # Existing unverified-identity entry for the same title (year often
        # missing there): reuse it instead of creating a duplicate douban
        # entry for the same Weibo post (2026-12-13 朦胧的欲望/永恒阳光巡演).
        lib_match = next(
            (f for f in by_id.values()
             if str(f.get("id", "")).startswith("movie-lib-")
             and normalized(f.get("title", "")) == normalized(title)),
            None,
        )
        if lib_match:
            return lib_match["id"]
        return douban_fid
    if year is not None:
        match = next(
            (f for f in by_id.values()
             if f.get("year") == year and normalized(f.get("title", "")) == normalized(title)),
            None,
        )
        if match:
            return match["id"]
    lib_films = [f for f in by_id.values() if str(f.get("id", "")).startswith("movie-lib-")]
    target = normalized(title)
    lib_match = next((f for f in lib_films if normalized(f.get("title", "")) == target), None) or next(
        (f for f in lib_films if normalized(clean_title(f.get("title", ""))) == target),
        None,
    )
    if lib_match:
        return lib_match["id"]
    return stable_lib_film_id(title)


def _refresh_notice_title(notice: dict, old_title: str, new_title: str, *, require_dirty: bool) -> bool:
    """Update 《title》 in notice summary/title when a catalog film title was cleaned."""
    changed = False
    is_peek = str(notice.get("id", "")).startswith("movie-peek-")
    old_tag = f"《{old_title}》" if old_title else ""
    new_tag = f"《{new_title}》"
    summary = notice.get("summary")
    if is_peek:
        if not require_dirty:
            notice["summary"] = f"{new_tag}已上线"
            notice["detail"] = ""
            changed = summary != notice["summary"]
        elif summary != f"{new_tag}已上线":
            embedded = re.fullmatch(r"《([^《》]+)》已上线", str(summary or ""))
            if (old_title and old_title != new_title) or (
                embedded and clean_title(embedded.group(1)) != embedded.group(1)
            ):
                notice["summary"] = f"{new_tag}已上线"
                notice["detail"] = ""
                changed = True
    elif old_tag and old_title != new_title and isinstance(summary, str) and old_tag in summary:
        notice["summary"] = summary.replace(old_tag, new_tag)
        changed = True
    title_field = notice.get("title")
    if old_tag and old_title != new_title and isinstance(title_field, str) and old_tag in title_field:
        notice["title"] = title_field.replace(old_tag, new_tag)
        changed = True
    return changed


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
        if name == "movie-peek-catalog.json":
            all_films.extend(catalog.get("films", []))
            continue
        path = data_dir / name
        if path.exists():
            data = read_json(path)
            all_films.extend(data if isinstance(data, list) else data.get("films", []))
    by_id = {f["id"]: f for f in reversed(all_films)}
    first_resource = {}
    for item in news:
        if RESOURCE.search(f'{item.get("summary", "")} {item.get("detail", "")}'):
            first_resource.setdefault(item["filmId"], item)
    row_stats = _row_stats(peek)
    poster_fallbacks: dict[str, list[str]] = {}
    updated_film_ids: set[str] = set()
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
        non_film_reason = non_film_post_reason(raw_title)
        if non_film_reason:
            skip(non_film_reason)
            continue
        douban = str(meta.get("douban_id") or row.get("douban_id") or "").strip()
        if douban in SERIES_SKIP_DOUBAN_IDS:
            skip("TV series, not a film (series skip douban id)")
            continue
        mismatched = douban in MISMATCHED_DOUBAN_IDS
        links_for_title = [link for link in detail.get("links", []) if isinstance(link, dict)]
        link_titles = [safe_text(link.get("title")) for link in links_for_title]
        weibo_bids = []
        for link in links_for_title:
            url = weibo_url(link.get("weibo_url"))
            if url and "/" in url:
                weibo_bids.append(url.rstrip("/").rsplit("/", 1)[-1])
        title = recover_display_title(
            raw_title,
            safe_text(meta.get("title")),
            link_titles,
            "" if mismatched else douban,
            safe_text(meta.get("intro")),
            weibo_bids,
        )
        if mismatched:
            # Keep the Weibo resource title, drop the other film's Douban metadata.
            title = clean_title(raw_title) or title
            douban = ""
            meta = {k: v for k, v in meta.items() if k in {"intro"} and False}
            year = None
        else:
            year = _extract_year(meta)
        if not title:
            skip("empty title after cleanup")
            continue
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

        mismatched_enrich = mismatched or (douban in MISMATCHED_ENRICH_DOUBAN_IDS)
        film_id = TITLE_ALIASES.get(title) or _resolve_film_id(douban, title, year, by_id)
        old_film_title = (by_id.get(film_id) or {}).get("title") or ""
        new_film = film_from_meta(
            meta,
            film_id,
            title,
            year,
            row=row,
            raw_title=raw_title,
            row_stats=row_stats,
            mismatched=mismatched_enrich,
        )
        candidates_urls = poster_candidates_from_sources(
            {} if mismatched_enrich else meta,
            row=row,
            raw_title=raw_title,
            title=title,
            row_stats=row_stats,
            mismatched=mismatched_enrich,
        )
        if len(candidates_urls) > 1:
            existing_fb = poster_fallbacks.setdefault(film_id, [])
            for extra_url in candidates_urls[1:]:
                if extra_url not in existing_fb:
                    existing_fb.append(extra_url)
        imported = next((f for f in catalog["films"] if f["id"] == film_id), None)
        if imported is not None:
            old_film_title = imported.get("title") or ""
            merged = merge_film(imported, new_film)
            if merged != imported:
                imported.update(merged)
                updated_film_ids.add(film_id)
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
                _refresh_notice_title(existing_news, old_film_title, film_title, require_dirty=False)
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
            title_refreshed = _refresh_notice_title(existing_news, old_film_title, film_title, require_dirty=True)
            if touched:
                report["weibo_backfilled"] += 1
            if title_refreshed:
                report["news_updated"] += 1
                report["updated"].append({
                    "filmId": film_id,
                    "title": film_title,
                    "weiboUrl": existing_news.get("weiboUrl") or latest_weibo,
                    "sourcePublishedAt": old_iso or src_iso,
                })
            if not touched and not title_refreshed:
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

    # Re-clean existing synopses and match already-local or row posters on all
    # catalog entries (including films skipped or absent from the active peek loop).
    rows_by_title: dict[str, dict] = {}
    for row in peek:
        rt = str(row.get("title") or "").strip()
        for key in (rt, clean_title(rt)):
            if key and key not in rows_by_title:
                rows_by_title[key] = row

    for film in catalog.get("films", []):
        fid = str(film.get("id") or "")
        touched_film = False
        if "synopsis" in film:
            original_syn = film.get("synopsis") or ""
            cleaned_syn = clean_synopsis(original_syn)
            if cleaned_syn:
                if cleaned_syn != original_syn:
                    film["synopsis"] = cleaned_syn
                    touched_film = True
            else:
                ftitle = str(film.get("title") or "")
                fallback_row = rows_by_title.get(ftitle) or rows_by_title.get(clean_title(ftitle))
                filled = ""
                if fallback_row is not None:
                    fb_douban = str(fallback_row.get("douban_id") or "").strip()
                    filled = synopsis_from_sources(
                        {"intro": fallback_row.get("intro"), "intro_from": fallback_row.get("intro_from"), "douban_id": fb_douban},
                        row=fallback_row,
                        raw_title=str(fallback_row.get("title") or ""),
                        title=ftitle,
                        row_stats=row_stats,
                        mismatched=(fb_douban in MISMATCHED_ENRICH_DOUBAN_IDS),
                    )
                if filled:
                    film["synopsis"] = filled
                    touched_film = True
                elif original_syn:
                    film["synopsis"] = ""
                    touched_film = True
        if not film.get("poster") and fid:
            existing_local = find_existing_local_poster(fid)
            if existing_local:
                film["poster"] = existing_local
                touched_film = True
            else:
                ftitle = str(film.get("title") or "")
                fallback_row = rows_by_title.get(ftitle) or rows_by_title.get(clean_title(ftitle))
                if fallback_row is not None:
                    fb_douban = str(fallback_row.get("douban_id") or "").strip()
                    cands = poster_candidates_from_sources(
                        {},
                        row=fallback_row,
                        raw_title=str(fallback_row.get("title") or ""),
                        title=ftitle,
                        row_stats=row_stats,
                        mismatched=(fb_douban in MISMATCHED_ENRICH_DOUBAN_IDS),
                    )
                    if cands:
                        film["poster"] = cands[0]
                        if len(cands) > 1:
                            existing_fb = poster_fallbacks.setdefault(fid, [])
                            for extra_url in cands[1:]:
                                if extra_url not in existing_fb:
                                    existing_fb.append(extra_url)
                        touched_film = True
        if touched_film and fid:
            updated_film_ids.add(fid)
    report["films_updated"] = len(updated_film_ids)
    if poster_fallbacks:
        report["poster_fallbacks"] = poster_fallbacks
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
    cmd = _ssh_cmd(args.identity, args.ssh_host, "curl -fsS --max-time 30 " + shlex.quote(url))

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
    total = len(titles)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for idx, (title, payload, error) in enumerate(pool.map(wrapped, titles), 1):
            if error:
                failures.append(error)
            else:
                details[title] = payload
            if idx % 100 == 0 or idx == total:
                print(f"[detail] {idx}/{total} (failures={len(failures)})", file=sys.stderr, flush=True)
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
        if row.get("title")
    ))

    def fetch_detail(title):
        return fetch_api("/api/movie_detail?" + urlencode({"title": title}), args)

    details, detail_failures = load_details(titles, fetch_detail, max_workers=max(1, int(args.workers)))
    data_dir = ROOT / "src" / "data"
    catalog_path = data_dir / "movie-peek-catalog.json"
    existing_catalog = read_json(catalog_path) if catalog_path.exists() else {"films": []}
    counts_before = catalog_counts(existing_catalog.get("films", []))
    catalog, news, report = plan_ingest(
        rows, details, data_dir, args.date, args.min_year,
        failed_detail_titles={item["title"] for item in detail_failures},
    )
    poster_fallbacks = report.pop("poster_fallbacks", {})
    report["detail_failures"] = detail_failures
    report["counts_before"] = counts_before
    # Douban, TMDB, and fallback sinaimg hotlinks are all localized; dry-run only lists them.
    pending = localize_poster_plan(catalog.get("films", []))
    report["posters_localized"] = 0
    report["posters_failed"] = []
    if args.dry_run:
        report["posters_to_localize"] = pending
    else:
        (ROOT / "public" / "posters").mkdir(parents=True, exist_ok=True)
        by_id_remote = {item["filmId"]: item["remote"] for item in pending}
        targets = []
        for film in catalog.get("films", []):
            fid = film.get("id")
            remote = by_id_remote.get(fid)
            if not remote:
                continue
            urls = list(dict.fromkeys([remote, *(poster_fallbacks.get(fid) or [])]))
            targets.append((film, urls))

        def _localize_one(pair):
            film, urls = pair
            fid = film["id"]
            for url in urls:
                local = localize_douban_poster(fid, url, args.identity, args.ssh_host)
                if local:
                    return film, local
            return film, None

        max_workers = max(1, min(8, int(args.workers)))
        total_targets = len(targets)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for idx, (film, local) in enumerate(pool.map(_localize_one, targets), 1):
                if local:
                    film["poster"] = local
                    report["posters_localized"] += 1
                else:
                    film.pop("poster", None)
                    report["posters_failed"].append({"filmId": film.get("id"), "title": film.get("title", "")})
                if idx % 100 == 0 or idx == total_targets:
                    print(
                        f"[poster] {idx}/{total_targets} (ok={report['posters_localized']} failed={len(report['posters_failed'])})",
                        file=sys.stderr,
                        flush=True,
                    )
    report["counts_after"] = catalog_counts(catalog.get("films", []))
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
