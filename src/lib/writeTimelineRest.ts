import fs from "node:fs";
import path from "node:path";
import type { TimelineEvent } from "@/types";
import { timelineRestUrl } from "@/lib/timelineWindow";

/** 构建期把非首屏事件写到 public/data，随静态导出发布。 */
export function writeTimelineRestFile(locale: "zh" | "en", rest: TimelineEvent[]): string {
  const rel = timelineRestUrl(locale).replace(/^\//, "");
  const publicPath = path.join(process.cwd(), "public", rel);
  fs.mkdirSync(path.dirname(publicPath), { recursive: true });
  fs.writeFileSync(publicPath, JSON.stringify(rest));
  // 若 out/ 已存在（导出中后段），同步一份，避免漏拷。
  const outPath = path.join(process.cwd(), "out", rel);
  try {
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, JSON.stringify(rest));
  } catch {
    // out 尚未创建时忽略
  }
  return timelineRestUrl(locale);
}
