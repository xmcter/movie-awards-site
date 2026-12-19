/**
 * 回归：二轮流媒体定档过滤 + 画质升级例外 + 《希望》重复合并（2026-12-19）。
 * 真实数据只读；构造用例只在内存里调用纯函数，不写任何数据文件。
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const ts = require("typescript");
const root = path.resolve(__dirname, "..");
const resolve = Module._resolveFilename;
Module._resolveFilename = function (name, ...args) {
  return resolve.call(this, name.startsWith("@/") ? path.join(root, "src", name.slice(2)) : name, ...args);
};
require.extensions[".ts"] = (mod, filename) => mod._compile(ts.transpileModule(fs.readFileSync(filename, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, esModuleInterop: true, target: ts.ScriptTarget.ES2020 },
}).outputText, filename);

const { getTimelineEvents, getComingSoonReleases, getFilm, films, FILM_ALIASES, auteurNews } = require("../src/lib/data.ts");
const {
  buildSecondRunIndex,
  admitsStreamingToTimeline,
  secondRunReason,
  isVerifiedQualityUpgrade,
  qualityUpgradeNote,
} = require("../src/lib/secondRun.ts");

const events = getTimelineEvents();
const ids = new Set(events.map((e) => e.id));

// 1. 真实数据：《峡湾》《希望》的 Hulu 二轮定档不在主时间线；首轮数字发行与资源动态保留。
assert.ok(!ids.has("stream-fjord-hulu-2027-01-29"), "fjord Hulu second-run must be filtered");
assert.ok(!ids.has("stream-hope-na-hulu-2027-01-22"), "hope-na Hulu event must be gone");
assert.ok(!ids.has("stream-movie-lib-e895e44a-hulu-2027-01-22"), "Hope Hulu second-run must be filtered");
assert.ok(ids.has("stream-fjord-apple-tv-2026-11-24"), "fjord first digital release stays");
assert.ok(ids.has("auteur-movie-peek-fjord-first-resource"), "fjord resource notice stays");
assert.ok(ids.has("auteur-movie-peek-movie-lib-e895e44a-first-resource"), "Hope resource notice stays");
// 同类：首轮 PVOD 之后的订阅平台定档、已出资源之后的定档
assert.ok(!ids.has("stream-the-dog-stars-hulu-2026-12-03"), "Dog Stars Hulu after PVOD filtered");
assert.ok(!ids.has("stream-april-x-max-2026-12-18"), "April X Max after PVOD filtered");
assert.ok(!ids.has("stream-tony-max-2026-11-20"), "Tony Max after resource filtered");
// 不误杀：定档发布时尚未出资源、也未首轮数字发行的
for (const keep of [
  "stream-fatherland-mubi-2026-12-25",
  "stream-possible-love-netflix-2026-11-06",
  "stream-la-bola-negra-netflix-2026-12-02",
  "stream-the-samurai-and-the-prisoner-other-2026-12-15",
]) assert.ok(ids.has(keep), `${keep} was announced before any resource and must stay`);
assert.ok(!events.some((e) => e.filmId === "hope-na"), "no timeline event may point at hope-na");
assert.equal(events.filter((e) => e.filmTitle === "希望").length, 1, "Hope appears once on the timeline");

// 2. 《希望》合并
assert.equal(FILM_ALIASES["hope-na"], "movie-lib-e895e44a");
assert.ok(!films.some((f) => f.id === "hope-na"), "hope-na record removed from catalogs");
const hope = getFilm("movie-lib-e895e44a");
assert.ok(hope, "canonical Hope exists");
assert.deepEqual(hope.directors, ["罗泓轸"]);
assert.equal(hope.titleEn, "Hope");
assert.equal(hope.year, 2026);
assert.equal(hope.doubanRating && hope.doubanRating.doubanId, "36179101");
assert.ok(hope.streaming.some((r) => r.platform === "hulu" && r.date === "2027-01-22"), "Hulu date kept on film page data");
assert.ok(!JSON.stringify([films, auteurNews]).includes("罗泓轼"), "misspelled director removed");
const hopeEvents = events.filter((e) => e.filmId === "movie-lib-e895e44a");
assert.deepEqual(hopeEvents.map((e) => e.id), ["auteur-movie-peek-movie-lib-e895e44a-first-resource"]);
assert.deepEqual(hopeEvents[0].directors, ["罗泓轸"]);

// 3. 即将上线同口径
const soon = getComingSoonReleases(new Date("2026-12-19T12:00:00+08:00"));
assert.ok(!soon.some((r) => r.filmId === "fjord" || r.filmId === "movie-lib-e895e44a" || r.filmId === "hope-na"),
  "second-run dates must not appear in coming soon");

// 4. 构造用例（内存）
const film = (id, streaming) => ({ id, title: id, synopsis: "", directors: [], cast: [], genres: [], streaming });
const res = (filmId, at) => ({ id: `movie-peek-${filmId}-first-resource`, filmId, date: at.slice(0, 10), publishedAt: at, kind: "release", summary: "x" });
const hulu = { platform: "hulu", date: "2027-01-22", status: "announced", publishedAt: "2026-12-19T10:00:00+08:00" };

// 4a. 已出资源后的二轮定档 → 过滤
let idx = buildSecondRunIndex([film("a", [hulu])], [res("a", "2026-10-14T08:30:29+08:00")], {});
assert.equal(secondRunReason(idx, "a", "a", hulu), "resource-already-out");
assert.equal(admitsStreamingToTimeline(idx, "a", "a", hulu), false);

// 4b. 首轮数字发行已过、之后的订阅平台定档 → 过滤
const pvod = { platform: "other", date: "2026-10-27", status: "announced", publishedAt: "2026-11-05T13:56:39+08:00" };
const later = { platform: "hulu", date: "2026-12-03", status: "announced", publishedAt: "2026-12-01T10:00:51+08:00" };
idx = buildSecondRunIndex([film("b", [pvod, later])], [], {});
assert.equal(secondRunReason(idx, "b", "b", later), "first-digital-release-passed");
assert.equal(secondRunReason(idx, "b", "b", pvod), undefined, "first digital release itself stays");

// 4c. 尚未出资源、首轮定档仍在未来 → 保留（不误杀首次定档）
const future1 = { platform: "netflix", date: "2027-02-01", status: "announced", publishedAt: "2026-12-01T10:00:00+08:00" };
const future2 = { platform: "hulu", date: "2027-03-01", status: "announced", publishedAt: "2026-12-10T10:00:00+08:00" };
idx = buildSecondRunIndex([film("c", [future1, future2])], [], {});
assert.equal(admitsStreamingToTimeline(idx, "c", "c", future1), true);
assert.equal(admitsStreamingToTimeline(idx, "c", "c", future2), true);
// 定档发布早于资源 → 保留
idx = buildSecondRunIndex([film("d", [future1])], [res("d", "2026-12-15T08:00:00+08:00")], {});
assert.equal(admitsStreamingToTimeline(idx, "d", "d", future1), true);

// 4d. 别名记录上的资源也算同一部片
idx = buildSecondRunIndex([film("canon", []), film("alias", [hulu])], [res("canon", "2026-10-01T00:00:00+08:00")], { alias: "canon" });
assert.equal(admitsStreamingToTimeline(idx, "canon", "alias", hulu), false);

// 4e. 画质升级例外：显式标记 + 写明规格 → 放行并给出说明
const upgrade = { ...hulu, qualityUpgrade: true, upgradeNote: "4K HDR 版本", upgradeNoteEn: "4K HDR version" };
idx = buildSecondRunIndex([film("a", [upgrade])], [res("a", "2026-10-14T08:30:29+08:00")], {});
assert.equal(admitsStreamingToTimeline(idx, "a", "a", upgrade), true);
assert.equal(qualityUpgradeNote(upgrade, "zh"), "4K HDR 版本");
assert.equal(qualityUpgradeNote(upgrade, "en"), "4K HDR version");
// 标记了但没写说明 / 说明没写规格 → 不算升级，仍过滤
for (const bad of [
  { ...hulu, qualityUpgrade: true },
  { ...hulu, qualityUpgrade: true, upgradeNote: "新版本" },
  { ...hulu, upgradeNote: "4K 版本" },
]) {
  assert.equal(isVerifiedQualityUpgrade(bad), false);
  assert.equal(admitsStreamingToTimeline(idx, "a", "a", bad), false);
}

// 5. 正式数据里没有任何编造的画质升级标记
for (const f of films) for (const r of f.streaming || []) assert.ok(!r.qualityUpgrade, `${f.id} unexpectedly marked qualityUpgrade`);
for (const n of auteurNews) assert.ok(!n.qualityUpgrade, `${n.id} unexpectedly marked qualityUpgrade`);

// 6. 展示：升级说明进入时间线标题，badge 标「画质升级」（中/英）
const dataSrc = fs.readFileSync(path.join(root, "src/lib/data.ts"), "utf8");
assert.ok(dataSrc.includes('upgradeNote ? `'), 'streaming headline must append upgrade note');
assert.ok(dataSrc.includes('newsUpgradeNote ? `'), 'resource headline must append upgrade note');
assert.ok(dataSrc.includes('en ? "Quality upgrade" : "画质升级"'), "upgrade badge must be bilingual");

console.log(`ok: second-run filter, quality-upgrade exception and Hope merge verified (${events.length} timeline events)`);
