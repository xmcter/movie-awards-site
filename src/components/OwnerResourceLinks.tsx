"use client";

import { useEffect, useState } from "react";
import { PREFS_API_BASE, loadPrefsSession } from "@/lib/prefs";
import { formatWeiboBloggerNames, shanghaiDateTimeParts } from "@/lib/labels";

/**
 * 影片页：仅站长本人在前端登录后可见的资源卡片（归并电影库能力到资讯站）。
 *
 * - 链接只存在 ECS 服务端（readcine-prefs），经鉴权接口
 *   GET {PREFS_API_BASE}/quark-links?film=<filmId> 返回；不进仓库、静态产物、公开 JSON。
 * - 身份：prefs Bearer 会话或 .readcine.com 共享登录 Cookie；后端只认站长本人。
 * - 未登录 / 非授权 / 异常 / 无记录：严格返回 null，匿名 DOM 不留任何占位、图标或提示词。
 */

export interface OwnerResourceLink {
  url: string;
  code?: string;
  passcode?: string;
  title?: string;
  posted_at?: string;
  provider?: string;
  source?: string;
  /** 分享内最大视频文件大小（字节），由服务端缓存提供；拿不到时不返回 */
  video_size?: number;
}

const PROVIDER_META: Record<
  string,
  { zh: string; en: string; badgeClass: string }
> = {
  quark: {
    zh: "夸克",
    en: "Quark",
    badgeClass: "border-amber-400/40 bg-amber-400/10 text-amber-200",
  },
  baidu: {
    zh: "百度",
    en: "Baidu",
    badgeClass: "border-sky-400/40 bg-sky-400/10 text-sky-200",
  },
  xunlei: {
    zh: "迅雷",
    en: "Xunlei",
    badgeClass: "border-indigo-400/40 bg-indigo-400/10 text-indigo-200",
  },
  aliyun: {
    zh: "阿里",
    en: "Aliyun",
    badgeClass: "border-violet-400/40 bg-violet-400/10 text-violet-200",
  },
  alipan: {
    zh: "阿里",
    en: "Aliyun",
    badgeClass: "border-violet-400/40 bg-violet-400/10 text-violet-200",
  },
  "115": {
    zh: "115",
    en: "115",
    badgeClass: "border-orange-400/40 bg-orange-400/10 text-orange-200",
  },
  uc: {
    zh: "UC",
    en: "UC",
    badgeClass: "border-teal-400/40 bg-teal-400/10 text-teal-200",
  },
  pikpak: {
    zh: "PikPak",
    en: "PikPak",
    badgeClass: "border-emerald-400/40 bg-emerald-400/10 text-emerald-200",
  },
  kdocs: {
    zh: "金山文档",
    en: "WPS Docs",
    badgeClass: "border-cyan-400/40 bg-cyan-400/10 text-cyan-200",
  },
};

function safeHttps(url: unknown): string | null {
  if (typeof url !== "string") return null;
  try {
    const u = new URL(url);
    return u.protocol === "https:" && !u.username && !u.password ? u.toString() : null;
  } catch {
    return null;
  }
}

function inferProviderKey(provider: unknown, safeUrl: string): string {
  const raw = typeof provider === "string" ? provider.trim().toLowerCase() : "";
  if (raw && raw in PROVIDER_META) return raw;
  if (raw === "ali" || raw === "aliyundrive") return "aliyun";
  if (raw === "wps") return "kdocs";
  try {
    const host = new URL(safeUrl).hostname.toLowerCase();
    if (host.includes("quark.cn")) return "quark";
    if (host.includes("baidu.com")) return "baidu";
    if (host.includes("xunlei.com")) return "xunlei";
    if (host.includes("aliyundrive.com") || host.includes("alipan.com")) return "aliyun";
    if (host.includes("115.com") || host.includes("115cdn.com") || host.includes("anxia.com")) return "115";
    if (host.includes("uc.cn")) return "uc";
    if (host.includes("mypikpak.com") || host.includes("pikpak")) return "pikpak";
    if (host.includes("kdocs.cn")) return "kdocs";
  } catch {
    // ignore
  }
  return "other";
}

function providerBadge(provider: unknown, safeUrl: string, locale: "zh" | "en") {
  const key = inferProviderKey(provider, safeUrl);
  const meta = PROVIDER_META[key];
  if (meta) {
    return {
      label: locale === "en" ? meta.en : meta.zh,
      className: meta.badgeClass,
    };
  }
  return {
    label: locale === "en" ? "Other" : "其他",
    className: "border-cinema-border bg-cinema-elevated text-cinema-muted",
  };
}

/** 人类可读大小（1024 进制，与网盘显示一致）：4.82 GB / 850 MB */
export function formatVideoSize(bytes: unknown): string | null {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes <= 0) return null;
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  const text = i === 0 ? String(Math.round(v)) : v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2);
  return `${text} ${units[i]}`;
}

function videoSizeOf(l: OwnerResourceLink): number | null {
  const v = l.video_size;
  return typeof v === "number" && Number.isFinite(v) && v > 0 ? v : null;
}

function parsePostedTs(value?: string): number {
  if (!value) return Number.NEGATIVE_INFINITY;
  const s = value.trim();
  if (!s) return Number.NEGATIVE_INFINITY;
  const parsed = Date.parse(
    /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$/.test(s)
      ? `${s.replace(" ", "T")}${s.length === 16 ? ":00" : ""}+08:00`
      : s,
  );
  return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
}

function formatPublishedMinute(value: unknown, locale: "zh" | "en"): string {
  const iso = typeof value === "string" ? value.trim() : "";
  const parts = shanghaiDateTimeParts(iso);
  if (!parts) {
    return locale === "en" ? "🕐 Time unknown" : "🕐 发布时间未知";
  }
  const stamp = parts.hh && parts.mm
    ? `${parts.y}-${parts.mo}-${parts.d} ${parts.hh}:${parts.mm}`
    : `${parts.y}-${parts.mo}-${parts.d}`;
  return locale === "en" ? `🕐 ${stamp}` : `🕐 发布 ${stamp}`;
}

function copyTextFallback(text: string): boolean {
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

export default function OwnerResourceLinks({
  filmId,
  locale = "zh",
}: {
  filmId: string;
  locale?: "zh" | "en";
}) {
  const [links, setLinks] = useState<OwnerResourceLink[] | null>(null);
  const [copiedUrl, setCopiedUrl] = useState<string | null>(null);
  const en = locale === "en";

  useEffect(() => {
    let alive = true;
    const controller = new AbortController();

    const load = () => {
      const s = loadPrefsSession();
      fetch(`${PREFS_API_BASE}/quark-links?film=${encodeURIComponent(filmId)}`, {
        credentials: "include",
        cache: "no-store",
        signal: controller.signal,
        headers: {
          Accept: "application/json",
          ...(s ? { Authorization: `Bearer ${s.token}` } : {}),
        },
      })
        .then(async (res) => {
          if (!res.ok) return null;
          const data = (await res.json()) as { links?: OwnerResourceLink[] };
          const deduped: OwnerResourceLink[] = [];
          const seen = new Set<string>();
          for (const item of data.links || []) {
            const url = safeHttps(item?.url);
            if (!url || seen.has(url)) continue;
            seen.add(url);
            deduped.push({ ...item, url });
          }
          deduped.sort((a, b) => parsePostedTs(b.posted_at) - parsePostedTs(a.posted_at));
          // 有夸克时不再展示迅雷/百度推荐；无夸克才展示（阿里/115 等其他网盘不变）
          const hasQuark = deduped.some((l) => inferProviderKey(l.provider, l.url) === "quark");
          const visible = hasQuark
            ? deduped.filter((l) => !["xunlei", "baidu"].includes(inferProviderKey(l.provider, l.url)))
            : deduped;
          return visible.length ? visible : null;
        })
        .catch(() => null)
        .then((v) => {
          if (alive) setLinks(v);
        });
    };

    load();
    window.addEventListener("prefs-session-changed", load);
    window.addEventListener("storage", load);
    return () => {
      alive = false;
      controller.abort();
      window.removeEventListener("prefs-session-changed", load);
      window.removeEventListener("storage", load);
    };
  }, [filmId]);

  if (!links || links.length === 0) return null;

  // 最大视频文件：至少两条可见资源有有效大小时才标识；并列最大都标识。
  const knownSizes = links.map(videoSizeOf).filter((v): v is number => v !== null);
  const maxSize =
    links.length > 1 && knownSizes.length >= 2 ? Math.max(...knownSizes) : null;

  const handleCopy = async (link: OwnerResourceLink) => {
    const code = (link.code || link.passcode || "").trim();
    const payload = code
      ? `${link.url} (${en ? "Code" : "提取码"}: ${code})`
      : link.url;
    let ok = false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(payload);
        ok = true;
      }
    } catch {
      ok = false;
    }
    if (!ok) ok = copyTextFallback(payload);
    if (ok) {
      setCopiedUrl(link.url);
      window.setTimeout(() => {
        setCopiedUrl((cur) => (cur === link.url ? null : cur));
      }, 1800);
    }
  };

  return (
    <section
      data-owner-resource
      className="rounded-2xl border border-cinema-border bg-cinema-card p-4 sm:p-6"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="font-display text-lg text-cinema-text">
          {en ? "Resources" : "资源"}
        </h2>
        <span className="text-xs text-cinema-muted tabular-nums">
          {links.length}
        </span>
      </div>
      <ul className="mt-3 space-y-3">
        {links.map((l) => {
          const badge = providerBadge(l.provider, l.url, locale);
          const code = (l.code || l.passcode || "").trim();
          const sourceLabel = l.source
            ? formatWeiboBloggerNames(undefined, l.source, locale)
            : undefined;
          const timeText = formatPublishedMinute(l.posted_at, locale);
          const copied = copiedUrl === l.url;
          const size = videoSizeOf(l);
          const sizeText = formatVideoSize(size);
          const isLargest = maxSize !== null && size !== null && size === maxSize;

          return (
            <li
              key={l.url}
              className="rounded-xl border border-cinema-border/80 bg-cinema-elevated/40 p-3 sm:p-4"
            >
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span
                  className={`inline-flex items-center rounded-full border px-2 py-0.5 font-medium ${badge.className}`}
                >
                  {badge.label}
                </span>
                {sourceLabel ? (
                  <span className="text-cinema-text/90">{sourceLabel}</span>
                ) : null}
                <span className="text-cinema-muted tabular-nums">{timeText}</span>
                {sizeText ? (
                  <span
                    data-video-size={size ?? undefined}
                    className="inline-flex items-center gap-1 rounded-full border border-cinema-border bg-cinema-card px-2 py-0.5 font-medium tabular-nums text-cinema-text"
                    title={en ? "Largest video file in this share" : "该分享内最大的视频文件"}
                  >
                    <span aria-hidden="true">🎬</span>
                    <span>{sizeText}</span>
                  </span>
                ) : null}
                {isLargest ? (
                  <span
                    data-largest-video
                    className="inline-flex items-center rounded-full bg-cinema-gold px-2 py-0.5 font-semibold text-cinema-bg"
                  >
                    {en ? "Largest" : "最大文件"}
                  </span>
                ) : null}
              </div>

              {l.title ? (
                <p className="mt-2 text-sm text-cinema-text">{l.title}</p>
              ) : null}

              <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-all rounded-lg border border-cinema-border/70 bg-cinema-bg/70 px-3 py-2 font-mono text-xs text-cinema-text select-all">
                {l.url}
              </pre>

              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div>
                  {code ? (
                    <span className="inline-flex items-center gap-1.5 rounded-md border border-cinema-border/70 bg-cinema-bg/50 px-2 py-1 text-cinema-muted">
                      <span>{en ? "Passcode:" : "提取码："}</span>
                      <code className="font-mono text-cinema-text select-all">{code}</code>
                    </span>
                  ) : null}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleCopy(l)}
                    className="inline-flex min-h-9 items-center justify-center rounded-full border border-cinema-border bg-cinema-card px-3 py-1 text-xs text-cinema-text transition hover:border-cinema-gold/50 hover:text-cinema-gold"
                  >
                    {copied ? (en ? "Copied" : "已复制") : (en ? "Copy" : "复制")}
                  </button>
                  <a
                    href={l.url}
                    target="_blank"
                    rel="noopener noreferrer nofollow"
                    referrerPolicy="no-referrer"
                    className="inline-flex min-h-9 items-center justify-center gap-1 rounded-full border border-cinema-gold/40 bg-cinema-gold/10 px-3 py-1 text-xs font-medium text-cinema-gold transition hover:bg-cinema-gold/20"
                  >
                    <span>{en ? "Open" : "打开"}</span>
                    <span className="text-[10px] opacity-80">↗</span>
                  </a>
                </div>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
