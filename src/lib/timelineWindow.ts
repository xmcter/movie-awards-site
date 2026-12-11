import { groupByDay } from "@/lib/dayGroups";
import { publicationTime } from "@/lib/timelineOrder";
import type { TimelineEvent } from "@/types";

/** 每批凑满大约这么多张主卡就停。天是分组单位，不把同一天拆开。 */
export const TIMELINE_BATCH_CARDS = 15;

export function dayCountForBatches(
  groups: { items: unknown[] }[],
  batches: number,
): number {
  let index = 0;
  for (let batch = 0; batch < batches && index < groups.length; batch++) {
    let cards = 0;
    while (index < groups.length) {
      cards += groups[index]!.items.length;
      index += 1;
      if (cards >= TIMELINE_BATCH_CARDS) break;
    }
  }
  return index;
}

interface GroupedTimelineItem {
  event: TimelineEvent;
  priorEvents: TimelineEvent[];
}

/** 与 Timeline 默认「每片仅最新」一致：按 filmId 去重，较早动态进 priorEvents。 */
export function groupTimelineByFilm(events: TimelineEvent[]): GroupedTimelineItem[] {
  const filmMap = new Map<string, GroupedTimelineItem>();
  const result: GroupedTimelineItem[] = [];
  for (const e of events) {
    const key = e.filmId;
    if (!key) {
      result.push({ event: e, priorEvents: [] });
      continue;
    }
    const existing = filmMap.get(key);
    if (!existing) {
      const item: GroupedTimelineItem = { event: e, priorEvents: [] };
      filmMap.set(key, item);
      result.push(item);
    } else {
      existing.priorEvents.push(e);
    }
  }
  return result;
}

/**
 * 首页 HTML 只内联首批卡片所需事件，其余写入 /data/timeline-rest-*.json 延后加载。
 * 首批按天凑满约 TIMELINE_BATCH_CARDS 张主卡；同片的 priorEvents 一并保留，保证首屏展开一致。
 */
export function takeInitialTimelineEvents(
  events: TimelineEvent[],
  batches = 1,
): { initial: TimelineEvent[]; rest: TimelineEvent[] } {
  const grouped = groupTimelineByFilm(events);
  const dayGroups = groupByDay(grouped, (it) => publicationTime(it.event).slice(0, 10));
  const shownDayCount = dayCountForBatches(dayGroups, batches);
  const keepIds = new Set<string>();
  for (const g of dayGroups.slice(0, shownDayCount)) {
    for (const it of g.items) {
      keepIds.add(it.event.id);
      for (const p of it.priorEvents) keepIds.add(p.id);
    }
  }
  const initial = events.filter((e) => keepIds.has(e.id));
  const rest = events.filter((e) => !keepIds.has(e.id));
  return { initial, rest };
}

export function timelineRestUrl(locale: "zh" | "en"): string {
  return locale === "en" ? "/data/timeline-rest-en.json" : "/data/timeline-rest-zh.json";
}
