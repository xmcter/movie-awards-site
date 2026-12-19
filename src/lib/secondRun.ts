import type { AuteurNews, Film, StreamingRelease } from "@/types";

/**
 * 二轮流媒体定档过滤（2026-12-19 用户定）：
 * 影片已经出过资源（片库·微博资源动态），或已完成首轮数字发行（更早的 announced
 * 数字/流媒体上线日在本条定档发布前已经到了），之后 Hulu / Netflix / Max 等平台的
 * 二轮流媒体定档不再进主时间线。
 * 例外：明确更高清/更高规格的新资源或版本，且写明了升级说明（qualityUpgrade +
 * upgradeNote，说明里须出现 4K / HDR / 杜比视界 等规格词）时，允许重新上时间线，
 * 并在卡片上展示升级说明。
 */

export const QUALITY_UPGRADE_RE =
  /\b(?:4K|8K|UHD|2160p|HDR(?:10\+?)?|Dolby\s*Vision|IMAX)\b|杜比视界|更高清|更高画质|超高清|蓝光原盘/i;

export interface QualityUpgradeLike {
  qualityUpgrade?: boolean;
  upgradeNote?: string;
  upgradeNoteEn?: string;
}

/** 只有显式标记且升级说明里写明了具体规格，才算有效的画质升级。 */
export function isVerifiedQualityUpgrade(item: QualityUpgradeLike | undefined): boolean {
  if (!item || item.qualityUpgrade !== true) return false;
  const note = (item.upgradeNote || "").trim();
  if (!note) return false;
  return QUALITY_UPGRADE_RE.test(`${note} ${item.upgradeNoteEn || ""}`);
}

export function qualityUpgradeNote(
  item: QualityUpgradeLike | undefined,
  locale: "zh" | "en" = "zh",
): string | undefined {
  if (!isVerifiedQualityUpgrade(item) || !item) return undefined;
  const zh = (item.upgradeNote || "").trim();
  if (locale === "en") return (item.upgradeNoteEn || "").trim() || zh;
  return zh;
}

function newsTime(news: AuteurNews): string {
  return news.sourcePublishedAt || news.publishedAt || `${news.date}T00:00:00+08:00`;
}

function releaseTime(release: StreamingRelease): string {
  return release.sourcePublishedAt || release.publishedAt || "";
}

function shanghaiDay(iso: string): string {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return iso.slice(0, 10);
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(t));
}

/** 片库·微博资源动态 = 站内已出资源记录。 */
export function isResourceNews(news: AuteurNews): boolean {
  return news.id.startsWith("movie-peek-");
}

export interface SecondRunIndex {
  /** canonical film id -> 资源动态时间（ISO，升序） */
  resourceTimes: Map<string, string[]>;
  /** canonical film id -> 该片（含别名记录）的 announced 流媒体/数字发行 */
  releases: Map<string, Array<{ filmId: string; release: StreamingRelease }>>;
}

export function buildSecondRunIndex(
  films: Film[],
  news: AuteurNews[],
  aliases: Record<string, string>,
): SecondRunIndex {
  const canon = (id: string) => aliases[id] || id;
  const resourceTimes = new Map<string, string[]>();
  for (const n of news) {
    if (!isResourceNews(n)) continue;
    const key = canon(n.filmId);
    const list = resourceTimes.get(key) || [];
    list.push(newsTime(n));
    resourceTimes.set(key, list);
  }
  for (const list of resourceTimes.values()) list.sort();
  const releases = new Map<string, Array<{ filmId: string; release: StreamingRelease }>>();
  for (const film of films) {
    for (const release of film.streaming || []) {
      if (release.status !== "announced" || !release.date) continue;
      const key = canon(film.id);
      const list = releases.get(key) || [];
      list.push({ filmId: film.id, release });
      releases.set(key, list);
    }
  }
  return { resourceTimes, releases };
}

export type SecondRunReason = "resource-already-out" | "first-digital-release-passed";

/**
 * 判断一条 announced 流媒体定档在其发布时间 at 是否属于「已出资源/已首轮数字发行之后的二轮定档」。
 * 返回原因；不是二轮则返回 undefined。不判断画质升级例外，由调用方决定。
 */
export function secondRunReason(
  index: SecondRunIndex,
  canonicalFilmId: string,
  sourceFilmId: string,
  release: StreamingRelease,
  at: string = releaseTime(release),
): SecondRunReason | undefined {
  if (!at) return undefined;
  const atMs = Date.parse(at);
  const resources = index.resourceTimes.get(canonicalFilmId) || [];
  if (resources.some((t) => Date.parse(t) <= atMs)) return "resource-already-out";
  const day = shanghaiDay(at);
  const others = index.releases.get(canonicalFilmId) || [];
  for (const other of others) {
    if (other.filmId === sourceFilmId && other.release === release) continue;
    if (
      other.filmId === sourceFilmId &&
      other.release.platform === release.platform &&
      other.release.date === release.date
    ) {
      continue;
    }
    const otherAt = releaseTime(other.release);
    // 只看比本条更早发布的发行安排；同批发布的多平台首发不算二轮。
    if (otherAt && Date.parse(otherAt) > atMs) continue;
    if (other.release.date && other.release.date <= day) return "first-digital-release-passed";
  }
  return undefined;
}

/** 主时间线是否应展示这条流媒体定档。 */
export function admitsStreamingToTimeline(
  index: SecondRunIndex,
  canonicalFilmId: string,
  sourceFilmId: string,
  release: StreamingRelease,
): boolean {
  if (isVerifiedQualityUpgrade(release)) return true;
  return !secondRunReason(index, canonicalFilmId, sourceFilmId, release);
}
