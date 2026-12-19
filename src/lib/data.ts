import { doubanIdFromFilmId } from "@/lib/crossSeenKeys";
import verifiedFilmAwards from "@/data/verified-film-awards.json";
import fs from "fs";
import { comparePublicationTime, publicationTime } from "@/lib/timelineOrder";
import {
  admitsStreamingToTimeline,
  buildSecondRunIndex,
  isVerifiedQualityUpgrade,
  qualityUpgradeNote,
} from "@/lib/secondRun";
import path from "path";
import filmsData from "@/data/films.json";
import orgsData from "@/data/orgs.json";
import ceremoniesData from "@/data/ceremonies.json";
import auteurNewsData from "@/data/auteur-news.json";
import majorAwardsData from "@/data/major-awards.json";
import moreCatalogData from "@/data/more-catalog.json";
import extraCatalogData from "@/data/extra-catalog.json";
import densityPackData from "@/data/density-pack.json";
import wtsStreamingCatalogData from "@/data/wts-streaming-catalog.json";
import wonStreamingCatalogData from "@/data/won-streaming-catalog.json";
import motnStreamingCatalogData from "@/data/motn-streaming-catalog.json";
import moviePeekCatalogData from "@/data/movie-peek-catalog.json";
import densityCeremoniesData from "@/data/density-ceremonies.json";
import filmCopyData from "@/data/film-copy.json";

import auteurDirectorsData from "@/data/auteur-directors.json";
import priorAwardDirectorsData from "@/data/prior-award-directors.json";
import type {
  AwardCeremony,
  AwardOrg,
  AuteurNews,
  CategoryNomination,
  Film,
  FilmKind,
  TimelineEvent,
} from "@/types";
import {
  PLATFORM_LABELS,
  RELEASE_STATUS_LABELS,
  formatDate,
  formatContentDates,
  formatSourcePublishedLabel,
  normalizeSourceLabel,
  streamingSourceLabel,
} from "@/lib/labels";
import {
  badgeEn,
  formatContentDatesEn,
  formatDateEn,
  formatDateEnLong,
  formatSourcePublishedLabelEn,
  filmTitleEn,
  directorNamesEn,
  sourceLabelEn,
  splitFilmCopyEn,
  isIndexableFilmEn,
  PLATFORM_LABELS_EN,
  RELEASE_STATUS_LABELS_EN,
  type Locale,
} from "@/lib/i18n";
import {
  buildStreamingHeadlineEn,
  buildStreamingBodyEn,
  polishAuteurHeadlineEn,
  dedupeSubtitleAgainstTitleEn,
} from "@/lib/headlines-en";
import {
  buildAwardBody,
  buildAwardHeadline,
  buildStreamingBody,
  buildStreamingHeadline,
  dedupeSubtitleAgainstTitle,
  polishAuteurHeadline,
  scrubNegativeCopy,
  stripStreamingBoilerplate,
} from "@/lib/headlines";

type CatalogSlice = {
  orgs?: AwardOrg[];
  films: Film[];
  ceremonies: AwardCeremony[];
};

type FilmCopy = Partial<
  Pick<
    Film,
    | "title"
    | "titleEn"
    | "synopsis"
    | "synopsisEn"
    | "background"
    | "backgroundEn"
    | "directors"
    | "cast"
    | "genres"
    | "runtime"
    | "country"
  >
>;

const major = majorAwardsData as unknown as CatalogSlice;
const extra = moreCatalogData as unknown as CatalogSlice;
const moreExtra = extraCatalogData as unknown as CatalogSlice;
const density = densityPackData as unknown as CatalogSlice;
const wtsStreaming = wtsStreamingCatalogData as unknown as CatalogSlice;
const wonStreaming = wonStreamingCatalogData as unknown as CatalogSlice;
const motnStreaming = motnStreamingCatalogData as unknown as CatalogSlice;
const moviePeek = moviePeekCatalogData as unknown as CatalogSlice;
const densityCeremonies = densityCeremoniesData as AwardCeremony[];
const filmCopy = filmCopyData as Record<string, FilmCopy>;

/** Build-time inventory of committed posters under public/posters */
const LOCAL_POSTER_FILES = (() => {
  try {
    const dir = path.join(process.cwd(), "public", "posters");
    const map = new Map<string, string>();
    for (const name of fs.readdirSync(dir)) {
      const m = name.match(/^(.+)\.(jpe?g|png|webp)$/i);
      if (!m) continue;
      // Deterministically prefer optimized WebP when the original is retained.
      if (!map.has(m[1]!) || /\.webp$/i.test(name)) map.set(m[1]!, `/posters/${name}`);
    }
    return map;
  } catch {
    return new Map<string, string>();
  }
})();

function resolvePoster(film: Film): string | undefined {
  const disk = LOCAL_POSTER_FILES.get(film.id);
  if (disk) return disk;
  return film.poster;
}

/** 资源站标题常把 imdb 号、字幕标记、导演粘在片名后面。只去掉这些，双语片名保留。 */
export function cleanReleaseTitle(title: string, directors: string[] = []): string {
  let t = (title || "").replace(/\s*tt\d{5,}\d*/gi, " ").replace(/\s+/g, " ").trim();
  t = t.replace(/\s+(?:双字|中英双字|中字|无字|生肉|影片)\s*$/g, "").trim();
  const parts = t.split(/\s+[:：]\s+/);
  if (parts.length > 1) {
    const kept = [parts[0] || ""];
    for (const raw of parts.slice(1)) {
      const part = raw.replace(/[:：\s]+$/g, "").trim();
      if (!part) continue;
      const directorish =
        directors.some((d) => d === part || d.startsWith(part) || part.startsWith(d)) ||
        (/^[\u4e00-\u9fff·]{2,8}$/.test(part) && !/[A-Za-z]/.test(part));
      if (!directorish) kept.push(part);
    }
    t = kept.join(" ").trim();
  }
  return t.replace(/[:：\s]+$/g, "").replace(/\s+/g, " ").trim();
}

const CN_FEST_BULLET_RE =
  /^(?:★\s*(?:第?\d+届|\d{4}年?|入选)[^★。！？“"《\n]{2,55}?(?:最佳\S+|(?:动画类短片\s*)?(?:评审?|评委)?团大?奖(?:\s+世界)?|剧作家和作曲家协会奖|银海豚奖|特别奖|提名|获奖|世界首映|首映)(?=\s|$|★)\s*)+/;


function hasFilmInfo(text: string): boolean {
  return /执导|自编自导|导演|主演|编剧|获奖|提名|入围|奥斯卡|电影节|金熊|金狮|金棕榈|金豹|圣丹斯|戛纳|柏林|威尼斯|欧洲电影奖|洛迦诺|审团|评审团|最佳|讲述|故事|改编|纪录长片|纪录片|短片|动画|剧情片|喜剧|惊悚|关于|生活|发现|面对|导演作品/.test(
    text,
  );
}

function compactMetaBlock(text: string): string {
  let s = text
    .replace(/◎\s*译\s*名/g, "译名")
    .replace(/◎\s*片\s*名/g, "片名")
    .replace(/◎\s*类\s*别/g, "类型")
    .replace(/◎\s*导\s*演/g, "导演")
    .replace(/◎\s*编\s*剧/g, "编剧")
    .replace(/◎\s*主\s*演/g, "主演")
    .replace(/\s+/g, " ")
    .trim();
  s = s.replace(/\btt\d{5,}\b/g, " ").replace(/(?:WEB[-_ ]?DL|1080p|2160p|无字|夸克|百度|迅雷)\S*/gi, " ");
  s = s.replace(/\s+/g, " ").trim();
  const parts: string[] = [];
  let m = /(?:《[^》]+》)/.exec(s) || /(?:译名|片名)\s*[:：]?\s*([^\s/]{1,40})/.exec(s);
  if (m) {
    let t = (m[1] || m[0]).trim().split("/")[0].trim();
    if (!t.startsWith("《") && /[\u4e00-\u9fff]/.test(t)) t = "《" + t + "》";
    if (t) parts.push(t);
  }
  m = /导演\s*[:：]?\s*([^类型制片国家语言上映片长IMDb又名原名编剧主演年代产地]{2,40})/.exec(s);
  if (m) {
    let name = m[1].trim().split(/\s{2,}|\s(?=编剧|主演|类型)/)[0].trim();
    const cm = /^([\u4e00-\u9fff·•.]{2,20})/.exec(name);
    if (cm) name = cm[1];
    name = name.replace(/\s+[A-Z][a-z].*$/, "").trim();
    if (name.length >= 2 && name.length <= 30) parts.push("导演：" + name);
  }
  m = /编剧\s*[:：]?\s*([^类型制片国家语言上映片长IMDb又名原名主演年代产地]{2,60})/.exec(s);
  if (m) {
    let w = m[1].trim().split(/\s{2,}|\s(?=主演|类型)/)[0].trim();
    w = w.replace(/\s+[A-Z][a-z].*$/, "").trim();
    if (w.length >= 2 && w.length <= 40) parts.push("编剧：" + w);
  }
  m = /主演\s*[:：]?\s*([^类型制片国家语言上映片长IMDb又名原名年代产地]{2,80})/.exec(s);
  if (m) {
    let c = m[1].trim().split(/\s{2,}|\s(?=类型)/)[0].trim();
    // keep up to 3 names
    c = c.split(/\s*\/\s*|\s*、\s*/).slice(0, 3).join(" / ");
    if (c.length >= 2 && c.length <= 60) parts.push("主演：" + c);
  }
  const awards = s.match(/(?:★\s*)?(?:第?\d+届[^★。，]{2,48}?(?:最佳\S+|提名|大奖|金豹奖|金熊奖|金狮奖|金棕榈|审团大奖))/g) || [];
  for (const a0 of awards.slice(0, 4)) {
    const a = a0.replace(/\s+/g, " ").replace(/^[★\s]+/, "").trim();
    if (a && !parts.join("").includes(a)) parts.push(a);
  }
  m = /(?:类型|类别)\s*[:：]?\s*(.+?)(?=\s*(?:导演|编剧|主演|产地|语言|上映|片长|IMDb|制片)|$)/.exec(s);
  if (m && !/(纪录|剧情|短片|动画|喜剧|惊悚)/.test(parts.join(""))) {
    const g = m[1].replace(/\s+/g, "").trim();
    if (g && g.length <= 24) parts.push(g);
  }
  const out = [...new Set(parts.filter(Boolean))].join(" ").trim();
  return hasFilmInfo(out) || (out.length >= 8 && out.includes("导演")) ? out : "";
}

/** 微博/资源站简介常混入字幕组署名、压制参数、随机荐片尾巴与演职员表；剥离包装保留真剧情，无剧情则清空。 */
export function cleanReleaseSynopsis(text: string): string {
  const raw = (text || "").replace(/[\uFFFC\u200B]/g, "").trim();
  if (!raw) return "";

  if (
    /本微博不发布任何电影资源|汉化[0-9一二三四五六七八九十百千万]+周年纪念日|作者\s*[:：].{0,40}垮\s*[:：]?$|^这是.{0,12}(?:翻译计划|合集).{0,80}(?:公众号|永久封禁|更新计划)|^(?:导演)?合集\s*\d+部(?=\s|$)|拿走点的赞|球球了|快来见识下反向爆火的电影|\bTC版\b|^客串\s*第.{1,4}集\s*献唱|^(?:方便下载传到网盘了|补发\s*[&＆]\s*新增[^：:]*|链接)[:：]?$|^.{1,40}电影节最新纪录\s*$/i.test(
      raw,
    ) && !hasFilmInfo(raw)
  ) {
    return "";
  }
  if (/^[^。！？.!?]{1,40}\s+\S{2,20}主演(?:台剧|日剧|韩剧|美剧|港剧|英剧|电影)$/.test(raw)) {
    return "";
  }
  if (raw.includes("推荐指数") && !/(?:剧情简介|剧情梗概)\s*[:：]/.test(raw)) {
    return "";
  }

  let s = raw.replace(/\s+/g, " ").trim();
  let hadShareWrapper = false;

  const withoutEmojis = s.replace(/\[(?:doge|期待|捂嘴哭|努力|苦涩|偷笑|允悲|泪|awsl)\]/g, "").trim();
  if (withoutEmojis !== s) {
    s = withoutEmojis;
    hadShareWrapper = true;
  }

  const mPlot = /(?:剧情简介|剧情梗概)\s*[:：]\s*/.exec(s);
  if (mPlot) {
    s = s.slice(mPlot.index + mPlot[0].length).trim();
    hadShareWrapper = true;
  } else {
    const mBrief =
      /^.{1,100}?(?:4K|HDR|杜比|蓝光|中英|中字|双字|内嵌|内封|外挂|主演\s*[:：]).{0,60}?\s简介\s*[:：]\s*/i.exec(
        s,
      );
    if (mBrief) {
      s = s.slice(mBrief[0].length).trim();
      hadShareWrapper = true;
    }
  }

  const beforePrefix = s;
  s = s
    .replace(/^[✈️🌊🔥🎬🔗*]+\s*/u, "")
    .replace(/^【\s*🔗\s*[:：]?\s*/, "")
    .replace(/^(?:【[^】]*】\s*)+/, (m) =>
      m.includes("导言") || m.includes("\\") || m.includes("每日") ? "" : m,
    )
    .trim();
  if (s !== beforePrefix) hadShareWrapper = true;

  if (/^「自译[^」]*」/.test(s)) {
    hadShareWrapper = true;
    const mJp = /(?:丨|\|)\s*JP-\d+\s*[，,。.\s]*/.exec(s);
    s = mJp ? s.slice(mJp.index + mJp[0].length).trim() : s.replace(/^「自译[^」]*」\s*/, "").trim();
  }

  for (;;) {
    const next = s
      .replace(
        /^(?:本片)?(?:(?:翻译|校对|校队|后期|压制|时间轴|字幕)(?:\s*[&/&、]\s*)?)+\s*[:：]\s*\S+(?:[，,。.\s]+)?/,
        "",
      )
      .trim();
    if (next === s) break;
    s = next;
    hadShareWrapper = true;
  }

  if (hadShareWrapper) {
    s = s
      .replace(/^[^。！？]{0,60}(?:原创中(?:英双)?字|中英双字|中法双字|中德双字)[。，,\s]*/, "")
      .trim();
  }

  const looksLikeCleanCredits =
    /^《[^》]+》\s*导演\s*[:：]/.test(s) && !/[◎洗版IMDb]/.test(s) && s.length <= 220;
  const isMetaBlock =
    !looksLikeCleanCredits &&
    (/^洗版(?=\s|$)/.test(s) ||
      /(?:^|\s)◎\s*(?:译\s*名|片\s*名)/.test(s) ||
      /(?:^|\s)片名\s+\S+.*?(?:原名|又名|导演)/.test(s) ||
      (/导演\s*[:：]/.test(s) && /(?:编剧|主演|类型|制片国家|上映日期)\s*[:：]/.test(s)));
  if (isMetaBlock) {
    hadShareWrapper = true;
    const mImdb = /IMDb\s*[:：]?\s*tt\d+\s*/i.exec(s);
    if (mImdb && s.slice(mImdb.index + mImdb[0].length).trim().length >= 8) {
      s = s.slice(mImdb.index + mImdb[0].length).trim();
    } else if (s.includes("该字幕由") && /主要演员\s*[:：]/.test(s)) {
      const mCast = /主要演员\s*[:：].*?(?=\s[\u4e00-\u9fff]{2,}[，,])/.exec(s);
      if (!mCast) return "";
      s = s.slice(mCast.index + mCast[0].length).trim();
    } else {
      return compactMetaBlock(s);
    }
  }

  if (/^.{1,80}?\s超清\s+(?:自压|中英)/.test(s) && !hasFilmInfo(s)) return "";

  const beforeRelease = s;
  s = s
    .replace(
      /^.{1,90}?\s+(?:蓝光)?(?:自压(?:官方|人工)?(?:中英双字|中英字幕|官中|中字)|内封官中)(?=\s|$|[，,。.])(?:\s+(?:[\u4e00-\u9fffA-Za-z0-9·、]+?(?:主演|出品|最新[\u4e00-\u9fff]*|展映[\u4e00-\u9fff]*|剧情片|喜剧|惊悚|战争片|恐怖片|爱情喜剧|纪录片?))){0,6}(?:\s+(?:提名|获得)?第?\d+届[^。！？]{2,60}?(?:长片水晶奖|水晶奖|金摄影机奖|金熊奖|金狮奖|金棕榈|最佳\S+|大奖|奖|单元(?!\S*奖)))*\s*/,
      "",
    )
    .trim()
    .replace(/^.{1,150}?\s+(?:蓝光)?自压(?:官方|人工)?(?:中英双字|中英字幕|官中|中字)\s*/, "")
    .trim();
  if (s !== beforeRelease) hadShareWrapper = true;

  for (;;) {
    const prev = s;
    s = s
      .replace(
        /^(?:19|20)\d{2}\s+\S{1,30}(?:\s+\S{1,20}){0,2}?\s+(?:(?:中[英法日德韩俄西葡意阿]?(?:双[语字]|字幕)|[\u4e00-\u9fff]{1,4}语(?:中英?双字|中字|双字|字幕)|法语听译|官方中字|内封中字|内嵌中字|中字|全面注释版|正式修订版|修订版|修复版)\s*)+(?:\s*[-—–]\s*[\u4e00-\u9fff]{2,12}(?:电影|童影|片|剧情|喜剧|惊悚|恐怖|爱情|动画))?\s*(?:（[^）]{1,40}）|\([^)]{1,40}\))?\s*/,
        "",
      )
      .trim()
      .replace(
        /^[^\s。！？《]{1,25}\s+(?:19|20)\d{2}\s+(?:[^年，。！？\s][^年，。！？]{0,40}\s+)?(?:官方中字|中英双字|中英字幕|中文字幕|内封中字|内嵌中字|中字)(?=\s|$)\s*/,
        "",
      )
      .trim()
      .replace(
        /^(?:19|20)\d{2}\s+[^年，。！？\s][^年，。！？]{0,28}?\s*(?:(?:（[^）]{1,40}）|\([^)]{1,40}\))\s*|(?=★))/,
        "",
      )
      .trim()
      .replace(
        /^[^\s（(《。，！？]{1,30}(?:\s+[^\s（(《。，！？]{1,25}){0,4}\s*(?:\((?:19|20)\d{2}\)|（(?:19|20)\d{2}）)\s+(?:(?:\([^)]{1,50}\)|（[^）]{1,50}）)\s*)*/,
        "",
      )
      .trim()
      .replace(
        /^[^\s（(《。，！？]{1,20}(?:\s+[^\s（(《。，！？]{1,15}){0,1}\s+[（(](?:美国|英国|法国|德国|日本|韩国|意大利|西班牙|苏联|俄罗斯|波兰|匈牙利|葡萄牙|比利时|瑞典|丹麦|荷兰|巴西|阿根廷|希腊|捷克|奥地利|瑞士|爱尔兰|澳大利亚|墨西哥|中国|伊朗|土耳其)[^）)]*[）)]\s*/,
        "",
      )
      .trim()
      .replace(/^(?:原创中(?:英双)?字|中英双字|中法双字|中德双字|中文字幕|内封中字|内嵌中字|外挂中字)[。，,\s]*/, "")
      .trim()
      // Keep festival/award bullet lines (导演/奖项信息)
      .trim();
    if (s === prev) break;
    hadShareWrapper = true;
  }

  const beforeNotes = s;
  s = s
    .replace(/^本次翻译[，,]?\s*我组[^。！？.!?]*[。！？.!?]\s*/, "")
    .trim()
    .replace(/^感谢微博网友@\S+\s*的投稿[，,]?\s*带来他自译的这部《[^》]+》。\s*/, "")
    .trim()
    .replace(/^个人自译过的《[^》]+》\s*的?/, "")
    .trim()
    .replace(
      /^《[^》]+》\s*(?:（(?:19|20)\d{2}）|\((?:19|20)\d{2}\))?\s*(?:中文字幕|中英字幕|中英双字|中字)(?=\s|$)/,
      "",
    )
    .trim()
    .replace(
      /^(《[^》]+》\s*(?:[\u4e00-\u9fffA-Za-z·/]+(?:主演|导演作品|执导)\s*|[^。！？]*?(?:提名|获奖|展映)作品\s*)+)[\u4e00-\u9fff/]+(?:双字|字幕|中字)\s*$/,
      "$1",
    )
    .trim()
    .replace(/^《[^》]+》\s*(?:内嵌|内封|外挂)[^。！？]{0,40}$/, "")
    .trim()
    .replace(/^[^。！？\n]{2,40}电影节最新[\u4e00-\u9fff]{0,10}$/, "")
    .trim()
    .replace(/^(?:\d+K)?[\u4e00-\u9fff]{0,4}(?:中字|双字|字幕)$/, "")
    .trim()
    .replace(/^[^。！？\n]{1,60}(?:日语|国语|粤语|中[英法日德]?)(?:中字|双字|字幕)\s*(?:内含|附|带).*$/, "")
    .trim();
  if (s !== beforeNotes) hadShareWrapper = true;

  const beforeTail = s;
  s = s
    .replace(/[，,。.\s]*根据随机荐片系统自动抽取.*$/, "")
    .trim()
    .replace(/[，,。.\s]*(?:这是)?[^\s，。]{1,12}提供的(?:高清)?重压制版.*$/, "")
    .trim()
    .replace(
      /[，,。.\s]*(?:本片)?(?:(?:译者|翻译|校对|校队|后期|压制|字幕来源|字幕来自|时间轴)(?:\s*[/&、]\s*)?)+\s*[:：].*$/,
      "",
    )
    .trim()
    .replace(/[，,。.\s]*翻译不易[，,]?\s*转载请注明出处.*$/, "")
    .trim()
    .replace(/[，,。.\s]*中文字幕来自@\S+.*$/, "")
    .trim()
    .replace(/[，,。.\s]*如果被吞了.*$/, "")
    .trim()
    .replace(/[，,。.\s]*感谢\s*@.*$/, "")
    .trim()
    .replace(/[，,。.\s]+(?:已出[，,]?|内封[^，。]+|外挂[^，。]+|原创中(?:英双)?字)?[，,\s]*源\s*$/, "")
    .trim()
    .replace(/[，,\s]*已出\s*$/, "")
    .trim()
    .replace(/[，,\s]*（其他有剧透）\s*$/, "")
    .trim()
    .replace(/\s*[（(][^)）]{0,4}$/, "")
    .trim()
    .replace(/(?:^|\s+)(?:[\u4e00-\u9fff]{1,6}新片)?《[^》]+$/, "")
    .trim()
    .replace(/\s*。\s*《[^》]+》\s*$/, "。")
    .trim()
    .replace(
      /^[^。！？]{1,30}\s+(?:19|20)\d{2}\s+(?:新版)?(?:(?:美|英|法|德|意|西|俄|港|台|日|韩|国)?版)?(?:蓝光|4K|REMUX|原盘|杜比|加长版).*$/i,
      "",
    )
    .trim()
    .replace(
      /^.{1,60}(?:4KHDR|4K修复|杜比视界|4K国语中字|4K内封中字|4K中英字幕|高码率60帧|DTS环绕声|\d+(?:\.\d+)?GB\b).*$/i,
      (m: string) =>
        // 技术词夹在真实影片信息里（如「…豆瓣7.9分，4K修复。被…誉为…」）时只去掉技术词，不清空整句。
        /导演|主演|编剧|作品|豆瓣|影史|获奖|提名|最佳|改编|讲述|誉为/.test(m)
          ? m
              .replace(/[，,、]?\s*(?:4KHDR|4K修复|杜比视界|4K国语中字|4K内封中字|4K中英字幕|高码率60帧|DTS环绕声)/gi, "")
              .replace(/[，,、]?\s*\d+(?:\.\d+)?GB\b/gi, "")
          : "",
    )
    .trim()
    .replace(/^.{1,60}?(?:WEB[-_ ]?DL|1080p|2160p|无字\s*[｜|]).*$/i, "")
    .trim();
  if (s !== beforeTail) hadShareWrapper = true;

  if (!s) return "";
  if (/^《[^》]+》\s*(?:（[^）]*）)?$/.test(s)) return "";

  if (hadShareWrapper) {
    if ((/^“[^”]{1,20}”$/.test(s) || s.length <= 4) && !hasFilmInfo(s)) return "";
    if (s.startsWith("★") && !/[。！？]/.test(s) && !hasFilmInfo(s)) return "";
    s = s.replace(/[，,\s]*[导编主演也]$/, "").trim();
    // Keep director / award lines — only strip share packaging, never wipe film credits.
    return s.replace(/[，,、]\s*$/, "").trim();
  }

  // 未命中使用微博包装清洗规则时保留原空白（仅去首尾），避免无关条目产生无意 diff。
  return raw;
}

function applyCopy(film: Film): Film {
  const extraCopy = filmCopy[film.id];
  const local = resolvePoster(film);
  const merged: Film = extraCopy
    ? {
        ...film,
        ...extraCopy,
        directors: extraCopy.directors ?? film.directors,
        cast: extraCopy.cast ?? film.cast,
        genres: extraCopy.genres ?? film.genres,
        country: extraCopy.country ?? film.country,
        runtime: extraCopy.runtime ?? film.runtime,
        poster: local,
      }
    : { ...film, poster: local };
  const directors = merged.directors || [];
  const title = cleanReleaseTitle(merged.title, directors);
  const titleEn = merged.titleEn ? cleanReleaseTitle(merged.titleEn, directors) : merged.titleEn;
  const synopsis = cleanReleaseSynopsis(merged.synopsis || "");
  return { ...merged, title, titleEn, synopsis };
}

export const films = [
  ...(filmsData as Film[]),
  ...major.films,
  ...extra.films,
  ...moreExtra.films,
  ...density.films,
  ...wtsStreaming.films,
  ...wonStreaming.films,
  ...motnStreaming.films,
  ...moviePeek.films,
].map(applyCopy);
export const orgs = [...(orgsData as AwardOrg[]), ...(major.orgs ?? [])];
export const ceremonies = [
  ...(ceremoniesData as AwardCeremony[]),
  ...major.ceremonies,
  ...extra.ceremonies,
  ...moreExtra.ceremonies,
  ...(density.ceremonies || []),
  ...densityCeremonies,
];
export const auteurNews = auteurNewsData as AuteurNews[];

/** Maps deprecated/duplicate film slugs to their canonical film id. */
export const FILM_ALIASES: Record<string, string> = {
  "nowhere-to-lay-my-eyes": "nowhere-to-lay-eyes",
  /** MotN 侧的 la-bola-negra 与 films.json 的 the-black-ball 是同一部《黑球》。 */
  "la-bola-negra": "the-black-ball",
  /** Peek 的 movie-douban-36808876 与 films.json 的 the-odyssey 是同一部《奥德赛》。 */
  "movie-douban-36808876": "the-odyssey",
  /** WTS 的 other-mommy 与 Peek 的 movie-douban-37317907 是同一部《另一个妈妈 / Other Mommy》。 */
  "other-mommy": "movie-douban-37317907",
  /** WTS 的 the-samurai-and-the-prisoner 与 Peek 的 movie-douban-38112572 是同一部《黑牢城》。
   *  规范页用有剧情、卡司和片长的 Peek 记录；WTS 记录只留定档。 */
  "the-samurai-and-the-prisoner": "movie-douban-38112572",
  /** WON 的 kijsada-paradise 与 Peek 的 movie-douban-37657498 是同一部《猛鬼乐园》。
   *  规范页用有剧情、卡司和片长的 Peek 记录；WON 记录只留 Netflix 定档。 */
  "kijsada-paradise": "movie-douban-37657498",
  /** WON 的 heartland 与 Peek 的 movie-douban-37515883 是同一部《心乡迷踪》。 */
  "heartland": "movie-douban-37515883",
  /** WTS 的 ha-chan-shake-your-booty 与 Peek 的 movie-douban-37226713 是同一部《小春，屁股摇起来！》。 */
  "ha-chan-shake-your-booty": "movie-douban-37226713",
  /** MotN 的 being-heumann 与 Peek 的 movie-douban-37219614 是同一部《成为休曼》。 */
  "being-heumann": "movie-douban-37219614",
  /** extra-catalog 的 hope-na 与 Peek 的 movie-lib-e895e44a 是同一部罗泓轸《希望》（豆瓣 36179101）。
   *  规范页用绑定站内资源的 movie-lib-e895e44a；hope-na 记录已并入并从 extra-catalog 删除，
   *  旧 /film/hope-na 仍跳到规范页。 */
  "hope-na": "movie-lib-e895e44a",
};

function usableDoubanRating(rating: Film["doubanRating"]): boolean {
  return Boolean(
    rating &&
      typeof rating.score === "number" &&
      Number.isFinite(rating.score) &&
      rating.score > 0,
  );
}

/**
 * 影片页要展示的豆瓣分。别名页会跳到规范页，规范页自己没分时，
 * 借用指向它的那条记录上的分数（分数仍写在各自所属的 catalog 里）。
 */
/** 豆瓣 subject id：评分里带的，或 Peek 片的 movie-douban-<id> slug。跨站已看匹配用。 */
export function doubanIdOf(film: Film): string | undefined {
  const fromRating = film.doubanRating?.doubanId || doubanRatingOf(film)?.doubanId;
  if (fromRating && /^\d+$/.test(fromRating)) return fromRating;
  return doubanIdFromFilmId(film.id) || undefined;
}

export function doubanRatingOf(film: Film): Film["doubanRating"] | undefined {
  if (usableDoubanRating(film.doubanRating)) return film.doubanRating;
  for (const other of films) {
    if (FILM_ALIASES[other.id] === film.id && usableDoubanRating(other.doubanRating)) {
      return other.doubanRating;
    }
  }
  return undefined;
}

/** 质量闸人工放行名单：用户 2026-11-13 定，B.1 建议的 8 部全放行（按片 id，不改闸本身）。
 *  只放质量分与纪录片/剧集这两关；新片年窗仍硬卡。 */
export const STREAMING_ALLOWLIST = new Set([
  "avengers-endgame-encore", // 复仇者联盟4：终局之战·安可版
  "madame-web", // Madame Web
  "the-samurai-and-the-prisoner", // 武士与囚徒（黑泽清）
  "the-super-mario-galaxy-movie", // 超级马里奥
  "maddies-secret", // 麦迪的秘密
  "batman-knightfall-part-2-knightquest", // 蝙蝠侠：骑士陨落2
  "the-sun-never-sets", // 太阳永不落（Joe Swanberg）
  "fourteenth", // 第十四条（阿娃·杜威内；纪录片）
]);

export function isAllowlistedStreamingFilm(film: Film): boolean {
  return STREAMING_ALLOWLIST.has(film.id) || STREAMING_ALLOWLIST.has(FILM_ALIASES[film.id] || "");
}

export function truncateDescription(text: string, maxLen = 150): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen - 1).replace(/[，、；：,.;:\s]+$/, "")}…`;
}

const assetBase = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

function withBase(path?: string): string | undefined {
  if (!path) return undefined;
  if (/^https?:\/\//i.test(path)) return path;
  return `${assetBase}${path}`;
}

function getOrg(id: string): AwardOrg | undefined {
  return orgs.find((o) => o.id === id);
}

export function getFilm(id: string): Film | undefined {
  let decoded = id;
  try {
    decoded = decodeURIComponent(id);
  } catch {
    decoded = id;
  }
  const film = films.find((f) => f.id === id || f.id === decoded);
  if (!film) return undefined;
  return { ...film, poster: withBase(film.poster) };
}

function filmKindOf(film: Film): FilmKind {
  if (film.genres.includes("荣誉")) return "honor";
  if (film.genres.includes("评审")) return "jury";
  return "film";
}

/** 纪录片（以 genres / 标题为准，不用剧情简介以免误伤） */
export function isDocumentaryFilm(film: Film): boolean {
  const genres = (film.genres || []).join("|");
  if (/(^|[|、,，/\s])纪录(片)?($|[|、,，/\s])|纪录片|documentary|docuseries/i.test(genres)) {
    return true;
  }
  const titles = `${film.title || ""} ${film.titleEn || ""}`;
  return /纪录片|\bdocumentary\b|\bdocuseries\b/i.test(titles);
}

/** 剧集 / 迷你剧 / 连续剧（本站时间线只收电影） */
export function isSeriesFilm(film: Film): boolean {
  const genres = (film.genres || []).join("|");
  const titles = `${film.title || ""} ${film.titleEn || ""}`;
  const blob = `${genres} ${titles}`;
  return /剧集|电视剧|连续剧|迷你剧|限定剧|网剧|\bTV\s*series\b|\bminiseries\b|\blimited\s*series\b/i.test(
    blob,
  );
}

/** 时间线只收院线/长片电影：排除纪录片与剧集 */
export function isTimelineEligibleFilm(film: Film): boolean {
  // 人工放行名单（如纪录片《第十四条》）不受纪录片/剧集排除。
  if (isAllowlistedStreamingFilm(film)) return true;
  if (isDocumentaryFilm(film) || isSeriesFilm(film)) return false;
  return true;
}

const A_CLASS = new Set([
  "cannes",
  "venice",
  "berlin",
  "locarno",
  "san-sebastian",
  "shanghai",
  "tokyo",
  "busan",
  "karlovy-vary",
]);

export const AWARD_ONLY =
  /第\d+届|荣誉金狮|评委主席|日程公布|长片报名/;

/** MotN/WTS 入库时常写的「《片名》流媒体定档（美国区…）」——不是剧情，不当简介展示。 */
function isStreamingMetaSynopsis(text: string, title?: string, titleEn?: string): boolean {
  const s = (text || "").trim();
  if (!s) return false;
  if (s.length > 120) return false;
  const t = (title || "").trim();
  const te = (titleEn || "").trim();
  const mentionsTitle = t || te
    ? (t && (s.includes(t) || s.includes(`《${t}》`))) || (te && s.includes(te))
    : /《.+》/.test(s);
  const meta =
    /流媒体定档|片夜数据|以平台官方为准|美国区定档|区定档/.test(s) &&
    !/执导|主演|讲述|故事|改编|获奖|入围|拍摄|取材/.test(s);
  return Boolean(mentionsTitle && meta);
}

export function splitFilmCopy(film: Film, locale: Locale = "zh"): {
  plot: string;
  background: string;
} {
  if (locale === "en") return splitFilmCopyEn(film);
  const background = (film.background || "").trim();
  let raw = (film.synopsis || "").trim();
  // 中文简介待翻译（copyPending）时 synopsis 还是英文原文，不当中文剧情展示。
  if (film.copyPending?.includes("synopsis")) raw = "";
  if (isStreamingMetaSynopsis(raw, film.title, film.titleEn)) raw = "";
  if (background) {
    return { plot: raw, background };
  }
  // 纯奖项/日程才挪到创作背景；含导演/剧情/改编等影片信息的简介（即使带「第N届」）仍作列表 plot。
  const awardScheduleOnly =
    Boolean(raw) &&
    AWARD_ONLY.test(raw) &&
    !/执导|自编自导|导演[：:]|导演作品|主演|讲述|故事|改编|聚焦|围绕|记录|描绘|关于|生活|发现|面对|一名|一位|一个|少年|少女|女孩|男孩|入围|提名|获奖|最佳|豆瓣|影史|短名单|十佳|二十佳|五十佳|剧情片|纪录片|动画/.test(
      raw,
    );
  if (awardScheduleOnly) {
    return { plot: "", background: raw };
  }
  return { plot: raw, background: "" };
}

export function todayISO(now = new Date()): string {
  // 定时构建跑在 UTC 的 GitHub Actions 上；站内“今天”一律按上海日历，
  // 否则每天 00:30 CST 的构建会把当天冻成上海的昨天。
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

export function isPublished(date: string, today = todayISO()): boolean {
  if (!date) return true;
  return date <= today;
}

function awardLine(nom: CategoryNomination): string {
  const person =
    nom.personNames && nom.personNames.length > 0
      ? `· ${nom.personNames.join("、")}`
      : "";
  return `${nom.categoryName}${person}`;
}

type CeremonyBucket = {
  ceremony: AwardCeremony;
  org?: AwardOrg;
  film: Film;
  date: string;
  dateLabel: string;
  noms: CategoryNomination[];
};

type AuteurDirectorEntry = {
  names: string[];
  /** 给人看的奖项或来源说明，不参与匹配。 */
  note?: string;
};

/** 作者向导演（中英名）；命中则优先进时间线。名单在 src/data/auteur-directors.json。 */
const AUTEUR_DIRECTORS: string[] = (auteurDirectorsData as AuteurDirectorEntry[])
  .flatMap((entry) => entry.names)
  .map((name) => name.trim())
  .filter((name) => name.length > 0);

/** 以前得过奖（含提名）的导演；命中则优先进时间线。名单在 src/data/prior-award-directors.json。用户 2026-11-08 定：以前获奖导演拍的片尽量不拦，提名也放行。 */
const PRIOR_AWARD_DIRECTORS: string[] = (priorAwardDirectorsData as AuteurDirectorEntry[])
  .flatMap((entry) => entry.names)
  .map((name) => name.trim())
  .filter((name) => name.length > 0);

const AWARDED_FILM_IDS = (() => {
  const ids = new Set<string>();
  for (const c of ceremonies) {
    for (const n of c.nominations || []) {
      if (n.filmId) ids.add(n.filmId);
    }
  }
  return ids;
})();

/** 经典系列 IP：续集本身即有受众，直接收，不看评分。用户 2026-11-08 定：潜伏系列不拦。 */
const CLASSIC_FRANCHISE_RE = /Insidious|潜伏/i;

function isClassicFranchiseFilm(film: Film): boolean {
  const titleBlob = `${film.title || ""} ${film.titleEn || ""}`;
  return CLASSIC_FRANCHISE_RE.test(titleBlob);
}

/**
 * 填充片名硬拦（2026-11-27 用户定，恢复自旧综合分里的 −80 扣分项）：
 * 圣诞填充片、壁炉视频、汪汪队这类片名命中即硬拒，不走任何直接通道；
 * 人工放行名单仍可豁免。原正则里的 Batman.*Knight／蝙蝠侠：骑士 一项不恢复——
 * 《蝙蝠侠：骑士陨落》TMDB 9.1，用户已批准按统一标准放行。
 */
const FILLER_TITLE_RE =
  /圣诞|圣诞节|Christmas|Holiday|Tyler Perry|泰勒·?佩里|Paw Patrol|汪汪队|Warrior Kid|战士小子|Bag Man|提袋人|节日迷雾|威斯康星圣诞|快乐窃贼|完美骗子|壁炉|Super Troopers|Rolling Loud|Angel and the Badman|天使与坏蛋/i;

function isFillerTitleFilm(film: Film): boolean {
  const titleBlob = `${film.title || ""} ${film.titleEn || ""}`;
  return FILLER_TITLE_RE.test(titleBlob);
}

function directorsBlob(film: Film): string {
  return (film.directors || []).join(" ");
}

function isAuteurFilm(film: Film): boolean {
  const blob = directorsBlob(film);
  if (!blob.trim()) return false;
  return AUTEUR_DIRECTORS.some((name) => blob.includes(name));
}

function isPriorAwardDirectorFilm(film: Film): boolean {
  const blob = directorsBlob(film);
  if (!blob.trim()) return false;
  return PRIOR_AWARD_DIRECTORS.some((name) => blob.includes(name));
}

function isAwardedFilm(film: Film): boolean {
  return AWARDED_FILM_IDS.has(film.id) || AWARDED_FILM_IDS.has(FILM_ALIASES[film.id] || "");
}

/**
 * 流媒体定档只收新片：上映/首映年 >= 当前公历年 - 2（近两年新片；经典回档剔除）。
 * 经典回档、片库老片上新一律不进主列表（影片档仍可保留 streaming）。
 */
export function streamingNewFilmMinYear(now = new Date()): number {
  return now.getFullYear() - 2;
}

export function isNewStreamingFilm(film: Film, now = new Date()): boolean {
  const y = film.year;
  if (typeof y !== "number" || !Number.isFinite(y)) return false;
  return y >= streamingNewFilmMinYear(now);
}

/**
 * TMDB 评分兜底（用户 2026-11-27 定，与公众号盘点入选门槛统一）：
 * 直接通道都不中时，TMDB ≥7 分且投票数 ≥50 才收。
 * 无 TMDB 评分数据的片子按「无评分」处理，不走评分通道。
 * 评分由 scripts/fill-tmdb-ratings.mjs 在构建前补进 catalog 的 tmdbRating。
 */
export function hasTmdbScorePass(film: Film): boolean {
  const r = film.tmdbRating;
  return !!r && r.score >= 7 && r.votes >= 50;
}

export function shouldAdmitStreaming(film: Film, platform: string, now = new Date()): boolean {
  // 老片回档 / 经典上新：硬拒（即使作者或 MUBI）
  if (!isNewStreamingFilm(film, now)) return false;
  // 人工放行名单：评分不够也收（年窗仍硬卡）。
  if (isAllowlistedStreamingFilm(film)) return true;
  // 填充片名硬拦：命中直接拒，不走任何直接通道（人工放行名单已在上方豁免）。
  if (isFillerTitleFilm(film)) return false;
  // 作者 / 获奖 / 以前获奖（含提名）导演 / MUBI / 经典系列 IP 通道直接收
  if (isAuteurFilm(film) || isAwardedFilm(film) || isPriorAwardDirectorFilm(film) || platform === "mubi" || isClassicFranchiseFilm(film)) return true;
  // 兜底：TMDB 评分通道（≥7 分且投票 ≥50）
  return hasTmdbScorePass(film);
}

/** 二轮定档判断用的索引：资源动态 + 各片 announced 发行（含别名记录）。 */
const SECOND_RUN_INDEX = buildSecondRunIndex(films, auteurNews, FILM_ALIASES);

function canonicalIdOf(id: string): string {
  return FILM_ALIASES[id] || id;
}

export function getTimelineEvents(locale: Locale = "zh"): TimelineEvent[] {
  const events: TimelineEvent[] = [];
  const today = todayISO();
  const buckets = new Map<string, CeremonyBucket>();
  const en = locale === "en";

  for (const ceremony of ceremonies) {
    const org = getOrg(ceremony.orgId);

    for (const nom of ceremony.nominations) {
      const film = getFilm(nom.filmId);
      if (!film) continue;

      const sourceDate = nom.date || ceremony.date;
      const date = sourceDate || `${ceremony.year}-01-01`;
      if (!isPublished(date, today)) continue;

      const dateLabel = sourceDate ? formatDate(sourceDate) : `${ceremony.year}年`;
      const key = `${ceremony.orgId}|${ceremony.year}|${film.id}|${date}`;
      const existing = buckets.get(key);
      if (existing) {
        existing.noms.push(nom);
        continue;
      }
      buckets.set(key, {
        ceremony,
        org,
        film,
        date,
        dateLabel,
        noms: [nom],
      });
    }
  }

  // 2026-11-05：时间线完全不进影展/奖项/入围（buckets 仍可计算，但不 push）。
  void buckets;

  for (const film of films) {
    if (!isTimelineEligibleFilm(film)) continue;
    for (const release of film.streaming) {
      // EDITORIAL.md: only officially dated streaming launches make the timeline
      // (tba / estimated windows stay on the film page only).
      if (release.status !== "announced" || !release.date) continue;
      if (!release.publishedAt || !isPublished(publicationTime(release).slice(0, 10), today)) continue;
      // 质量闸：口水定档不进主列表（影片档仍保留 streaming 字段）
      if (!shouldAdmitStreaming(film, release.platform)) continue;
      // 二轮定档（2026-12-19 用户定）：已出资源或已完成首轮数字发行后的订阅平台定档不进主时间线，
      // 除非是写明规格的更高清/更高规格版本（qualityUpgrade + upgradeNote）。
      if (!admitsStreamingToTimeline(SECOND_RUN_INDEX, canonicalIdOf(film.id), film.id, release)) continue;
      const upgradeNote = qualityUpgradeNote(release, en ? "en" : "zh");
      // 重复片（见 FILM_ALIASES）：定档数据仍用原记录，展示归到规范片名下，
      // 时间线按片去重时合并为一张卡，影片页由别名跳转兜底。
      const canonicalFilm =
        FILM_ALIASES[film.id] ? films.find((f) => f.id === FILM_ALIASES[film.id]) || film : film;
      const platform = en
        ? PLATFORM_LABELS_EN[release.platform] || release.platform
        : PLATFORM_LABELS[release.platform] || release.platform;
      const statusLabel = en
        ? RELEASE_STATUS_LABELS_EN[release.status]
        : RELEASE_STATUS_LABELS[release.status];
      const datePart = en ? formatDateEn(release.date) : formatDate(release.date);
      // 日历经过不等于已核实资源：计划始终显示日期+上线，只有 peek 实证才标已上线。
      const streamBadge = en ? "Streaming planned" : "上线计划";

      const baseHeadline = en
        ? buildStreamingHeadlineEn({
            film: canonicalFilm,
            date: release.date,
            status: release.status,
            platform: release.platform,
            note: release.note,
          })
        : buildStreamingHeadline({
            film: canonicalFilm,
            platform,
            statusLabel,
            datePart,
            date: release.date,
            region: release.region,
          });
      // 画质升级例外：标题里写明好在哪里（如「4K HDR 版本」）。
      const headline = upgradeNote ? `${baseHeadline} · ${upgradeNote}` : baseHeadline;
      const body = en
        ? buildStreamingBodyEn()
        : dedupeSubtitleAgainstTitle(
            headline,
            buildStreamingBody({
              film: canonicalFilm,
              platform,
              statusLabel,
              datePart,
              region: release.region,
              note: release.note,
            }),
          );
      // detail 与 summary 同源增量；口水 note 不再塞进 detail 造成详情页叠字
      // 英文不翻译 note（中文营销套话），detail 留空。
      const noteExtra = en
        ? ""
        : stripStreamingBoilerplate(release.note || "", {
            platform,
            region: release.region,
            datePart,
            filmTitle: canonicalFilm.title,
          });
      const note = noteExtra ? `（${noteExtra}）` : "";

      const srcLabel = en ? sourceLabelEn(streamingSourceLabel(release)) : streamingSourceLabel(release);
      const sourcePublishedAt = release.sourcePublishedAt || undefined;
      const pubIso = sourcePublishedAt || release.publishedAt;
      events.push({
        id: `stream-${film.id}-${release.platform}-${release.date || "tba"}`,
        type: "streaming",
        publishedAt: pubIso,
        date: release.date || "",
        dateLabel: release.date ? (en ? formatDateEn(release.date) : formatDate(release.date)) : en ? "TBA" : "待定",
        filmId: canonicalFilm.id,
        filmTitle: en ? filmTitleEn(canonicalFilm) : canonicalFilm.title,
        filmTitleEn: canonicalFilm.titleEn,
        filmYear: canonicalFilm.year,
        filmTitleZh: canonicalFilm.title,
        filmDoubanId: doubanIdOf(canonicalFilm),
        doubanScore: doubanRatingOf(canonicalFilm)?.score,
        poster: withBase(canonicalFilm.poster),
        posterColors: canonicalFilm.posterColors,
        headline,
        summary: body,
        plot: (en ? splitFilmCopy(canonicalFilm, "en").plot : scrubNegativeCopy(splitFilmCopy(canonicalFilm).plot)) || undefined,
        filmAwards: verifiedFilmAwards.filter(a => a.filmId === canonicalFilm.id && (a.result === "won" || a.result === "nominated")),
        detail: note || undefined,
        badge: upgradeNote ? (en ? "Quality upgrade" : "画质升级") : streamBadge,
        directors: en ? directorNamesEn(canonicalFilm.directors) : canonicalFilm.directors,
        filmKind: filmKindOf(canonicalFilm),
        sourceLabel: srcLabel,
        sourceUrl: release.source?.trim() || undefined,
        sourcePublishedAt: sourcePublishedAt || release.publishedAt,
        sourcePublishedLabel: en
          ? formatSourcePublishedLabelEn(sourcePublishedAt || release.publishedAt, { isOriginal: Boolean(sourcePublishedAt) })
          : formatSourcePublishedLabel(
              sourcePublishedAt || release.publishedAt,
              { isOriginal: Boolean(sourcePublishedAt) },
            ),
      });
    }
  }

  for (const news of auteurNews) {
    if (!isPublished(news.date, today)) continue;
    // 重复片（见 FILM_ALIASES）：资讯归到规范片名下，与流媒体事件合并为一张卡。
    const film =
      getFilm(FILM_ALIASES[news.filmId] || news.filmId) || getFilm(news.filmId);
    if (!film) continue;
    const verifiedResource = news.id.startsWith("movie-peek-");
    // 微博采集片源（movie-peek-*）覆盖全库条目（含老片、纪录片、短片与未核验条目），
    // 不再受纪录片/剧集排除限制；常规资讯仍保持原过滤规则。
    if (!verifiedResource && !isTimelineEligibleFilm(film)) continue;
    const kind = filmKindOf(film);
    // 评审/荣誉/纯奖讯不进时间线
    if (kind === "jury" || kind === "honor") continue;
    const blob = `${news.summary || ""} ${news.detail || ""}`;
    // 文本明确写纪录片/剧集的也不进常规资讯时间线
    if (!verifiedResource && /纪录片|档案纪录片|纪录短片|\bdocumentary\b|剧集|电视剧|连续剧|迷你剧|限定剧|\bTV\s*series\b|\bminiseries\b/i.test(blob)) {
      continue;
    }
    if (/获奖|入围|提名|金棕榈|金狮|金熊|奥斯卡|金球|金马|Trailblazer|奖项/i.test(blob)
      && !/出资源|熟肉|网盘|可下|定档|流媒体|上线|WEB-DL|BDRip/i.test(blob)) {
      continue;
    }
    let badge = "新片";
    if (/出资源|已出源|已上线|网盘可下|可下|WEB-DL|BDRip|压制/i.test(blob)) badge = "已上线";
    else if (/定档|将于.*上线|官宣.*上线/i.test(blob)) badge = "定档";
    else if (/上线|流出|熟肉|数字版|首发/i.test(blob)) badge = "已上线";
    else if (/critic|口碑|tomatometer|metacritic/i.test(blob)) continue; // 口碑不进时间线

    // 更高画质资源再次通知：标题写明升级说明（如 4K）。
    const newsUpgradeNote = verifiedResource ? qualityUpgradeNote(news, en ? "en" : "zh") : undefined;
    const headline = en
      ? verifiedResource
        ? `${filmTitleEn(film)} is out now as of ${formatDateEnLong(news.date)}${newsUpgradeNote ? ` · ${newsUpgradeNote}` : ""}`
        : polishAuteurHeadlineEn(news.summaryEn || "", film)
      : verifiedResource
        ? `《${film.title}》已上线${newsUpgradeNote ? ` · ${newsUpgradeNote}` : ""}`
        : polishAuteurHeadline(news.summary, film);
    // 有独立 detail 时用 detail 作副文；否则用 summary，再与标题去重
    const rawSummary = en
      ? verifiedResource
        ? news.detailEn || ""
        : news.detailEn && news.detailEn.trim() && news.detailEn.trim() !== (news.summaryEn || "").trim()
          ? news.detailEn
          : news.summaryEn || ""
      : verifiedResource ? (news.detail || "") :
        news.detail && news.detail.trim() && news.detail.trim() !== (news.summary || "").trim()
          ? news.detail
          : news.summary || "";
    const summary = en
      ? dedupeSubtitleAgainstTitleEn(headline, rawSummary)
      : scrubNegativeCopy(
          dedupeSubtitleAgainstTitle(headline, scrubNegativeCopy(rawSummary)),
        );
    const srcLabel = en
      ? sourceLabelEn(
          normalizeSourceLabel(news.sourceLabel) ||
            streamingSourceLabel({ source: news.source, sourceLabel: news.sourceLabel }) ||
            (news.weiboUrl ? "Weibo" : undefined),
        )
      : normalizeSourceLabel(news.sourceLabel) ||
        streamingSourceLabel({ source: news.source, sourceLabel: news.sourceLabel }) ||
        (news.weiboUrl ? "微博" : undefined);
    const sourcePublishedAt = news.sourcePublishedAt || undefined;
    const pubIso = sourcePublishedAt || news.publishedAt || `${news.date}T00:00:00+08:00`;
    events.push({
      id: `auteur-${news.id}`,
      type: "auteur",
      publishedAt: pubIso,
      date: news.date,
      dateLabel: en ? formatDateEn(news.date) : formatDate(news.date),
      filmId: film.id,
      filmTitle: en ? filmTitleEn(film) : film.title,
      filmTitleEn: film.titleEn,
      filmYear: film.year,
      filmTitleZh: film.title,
      filmDoubanId: doubanIdOf(film),
      doubanScore: doubanRatingOf(film)?.score,
      poster: withBase(film.poster),
      posterColors: film.posterColors,
      headline,
      summary,
      plot: (en ? splitFilmCopy(film, "en").plot : scrubNegativeCopy(splitFilmCopy(film).plot)) || undefined,
        filmAwards: verifiedFilmAwards.filter(a => a.filmId === film.id && (a.result === "won" || a.result === "nominated")),
      // detail 已并入 summary 时不再挂一份，避免详情页标题/摘要/正文三重重复
      detail: undefined,
      badge: newsUpgradeNote
        ? en ? "Quality upgrade" : "画质升级"
        : en ? (verifiedResource ? "Out now" : badgeEn(badge) || badge) : verifiedResource ? "已上线" : badge,
      accentColor: badge === "已上线" ? "#34d399" : badge === "定档" ? "#38bdf8" : "#a78bfa",
      directors: en ? directorNamesEn(film.directors) : film.directors,
      filmKind: kind,
      sourceLabel: srcLabel,
      sourceUrl: (news.source || "").trim() || undefined,
      sourcePublishedAt: sourcePublishedAt || news.publishedAt,
      sourcePublishedLabel: en
        ? formatSourcePublishedLabelEn(
            sourcePublishedAt || news.publishedAt || `${news.date}T00:00:00+08:00`,
            { isOriginal: Boolean(sourcePublishedAt) },
          )
        : formatSourcePublishedLabel(
            sourcePublishedAt || news.publishedAt || `${news.date}T00:00:00+08:00`,
            { isOriginal: Boolean(sourcePublishedAt) },
          ),
      weiboUrl: news.weiboUrl,
      weiboLabel: news.weiboLabel,
      resourceSources:
        Array.isArray(news.resourceSources) && news.resourceSources.length > 0
          ? news.resourceSources
          : news.weiboLabel
            ? [news.weiboLabel]
            : undefined,
    });
  }

  // 质量闸已在入库时过滤口水定档；不再按发布日卡条数，按首次发布时间倒序。
  return events
    .filter((e) => e.type !== "win" && e.type !== "nomination")
    .sort(comparePublicationTime)
    .map(e => {
      const film = e.filmId ? getFilm(e.filmId) : undefined;
      const filmHasEnPage = film ? isIndexableFilmEn(film) : undefined;
      return en
        ? { ...e, filmHasEnPage, headline: formatContentDatesEn(e.headline || ""), summary: formatContentDatesEn(e.summary || ""), detail: e.detail ? formatContentDatesEn(e.detail) : undefined }
        : { ...e, filmHasEnPage, headline: formatContentDates(e.headline || ""), summary: formatContentDates(e.summary || ""), detail: e.detail ? formatContentDates(e.detail) : undefined };
    });
}

/** 影片页「相关动态」的去重键：标题规范化（小写、去标点空白）。 */
function eventTitleKey(event: TimelineEvent): string {
  return (event.headline || event.filmTitle || "")
    .toLowerCase()
    .replace(/[\s\p{P}\p{S}]+/gu, "");
}

export function getFilmEvents(filmId: string, locale: Locale = "zh"): TimelineEvent[] {
  const seen = new Set<string>();
  return getTimelineEvents(locale)
    .filter(
      (e) =>
        e.filmId === filmId ||
        (e.filmId !== undefined && FILM_ALIASES[e.filmId] === filmId),
    )
    // 别名合并后同一可见标题只留一条（最新的一条在前）：例如《奥德赛》的两条
    // Peek「已上线」事件，标题相同就不再重复列出。
    .filter((e) => {
      const key = eventTitleKey(e);
      if (!key) return true;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
}

/** 即将上线：已过质量闸、日期在今天及之后的流媒体定档，按日期升序。 */
export interface ComingSoonRelease {
  filmId: string;
  filmTitle: string;
  filmTitleEn?: string;
  filmYear?: number;
  poster?: string;
  posterColors?: [string, string];
  directors?: string[];
  platform: string;
  date: string;
}

export function getComingSoonReleases(now = new Date(), locale: Locale = "zh"): ComingSoonRelease[] {
  const today = todayISO(now);
  const out: ComingSoonRelease[] = [];
  const en = locale === "en";
  for (const film of films) {
    if (!isTimelineEligibleFilm(film)) continue;
    // 重复片（见 FILM_ALIASES）：展示归到规范片名下。
    const canonicalFilm =
      FILM_ALIASES[film.id] ? films.find((f) => f.id === FILM_ALIASES[film.id]) || film : film;
    for (const release of film.streaming) {
      if (release.status !== "announced" || !release.date) continue;
      if (!release.publishedAt || !isPublished(publicationTime(release).slice(0, 10), today)) continue;
      if (!shouldAdmitStreaming(film, release.platform, now)) continue;
      if (release.date < today) continue;
      // 与主时间线同口径：已出资源/已首轮数字发行后的二轮定档不列入，画质升级例外除外。
      if (!admitsStreamingToTimeline(SECOND_RUN_INDEX, canonicalIdOf(film.id), film.id, release)) continue;
      out.push({
        filmId: canonicalFilm.id,
        filmTitle: en ? filmTitleEn(canonicalFilm) : canonicalFilm.title,
        filmTitleEn: canonicalFilm.titleEn,
        filmYear: canonicalFilm.year,
        poster: withBase(canonicalFilm.poster),
        posterColors: canonicalFilm.posterColors,
        directors: en ? directorNamesEn(canonicalFilm.directors) : canonicalFilm.directors,
        platform: release.platform,
        date: release.date,
      });
    }
  }
  return out.sort((a, b) => a.date.localeCompare(b.date) || a.filmTitle.localeCompare(b.filmTitle, "zh-CN"));
}

/** 详情页复用与首页卡同一口径的已核实奖项：仅 won/nominated 且有证据链接。 */
export function getVerifiedFilmAwards(filmId: string) {
  return verifiedFilmAwards.filter(
    (a) => a.filmId === filmId && (a.result === "won" || a.result === "nominated") && Boolean(a.source?.trim()),
  );
}

/** 只将具有实质中文剧情/背景的影片档纳入索引；薄目录页仍可导航访问。 */
export function isIndexableFilm(film: Film, locale: Locale = "zh"): boolean {
  if (locale === "en") return isIndexableFilmEn(film);
  const { plot, background } = splitFilmCopy(film);
  const content = `${plot} ${background}`;
  return (content.match(/[\u4e00-\u9fff]/g) || []).length >= 40;
}
