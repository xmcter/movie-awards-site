const assert = require("node:assert/strict");
const Module = require("node:module");
const path = require("node:path");

const rootDir = path.resolve(__dirname, "..");
const srcDir = path.join(rootDir, "src");
const origResolveFilename = Module._resolveFilename;
Module._resolveFilename = function patchedResolve(request, ...rest) {
  if (typeof request === "string" && request.startsWith("@/")) {
    return origResolveFilename.call(this, path.join(srcDir, request.slice(2)), ...rest);
  }
  return origResolveFilename.call(this, request, ...rest);
};

const jiti = require("jiti")(__filename);
const { formatWeiboResourceMeta, formatUpdateTimeLabel } = jiti(path.join(srcDir, "lib", "labels.ts"));
const { cleanReleaseSynopsis } = jiti(path.join(srcDir, "lib", "data.ts"));

// 1. formatWeiboResourceMeta list vs detail behavior
{
  const sourcePublishedAt = "2026-12-12T18:30:00+08:00";
  const item = {
    id: "movie-peek-movie-douban-1-first-resource",
    sourcePublishedAt,
    weiboUrl: "https://weibo.com/12345/AbCdEf",
    weiboLabel: "电影博主甲",
    resourceSources: ["电影博主甲", "电影博主乙", "电影博主丙"],
  };

  const expectedTimeZh = formatUpdateTimeLabel(sourcePublishedAt, "zh");
  const detailMeta = formatWeiboResourceMeta(item, "zh");
  assert.ok(detailMeta, "detail meta should exist");
  assert.equal(detailMeta.updateTime, expectedTimeZh);
  assert.ok(detailMeta.bloggers && detailMeta.bloggers.includes("电影博主甲"), "detail meta should keep blogger names");
  assert.equal(detailMeta.text, `${expectedTimeZh} · ${detailMeta.bloggers}`);

  const listMeta = formatWeiboResourceMeta(item, "zh", { includeBloggers: false });
  assert.ok(listMeta, "list meta should still include update time");
  assert.equal(listMeta.updateTime, expectedTimeZh);
  assert.equal(listMeta.bloggers, undefined);
  assert.equal(listMeta.text, expectedTimeZh);

  const listMetaEn = formatWeiboResourceMeta(item, "en", { includeBloggers: false });
  const expectedTimeEn = formatUpdateTimeLabel(sourcePublishedAt, "en");
  assert.ok(listMetaEn);
  assert.equal(listMetaEn.updateTime, expectedTimeEn);
  assert.equal(listMetaEn.bloggers, undefined);
  assert.equal(listMetaEn.text, expectedTimeEn);

  const emptyMeta = formatWeiboResourceMeta(
    { id: "movie-peek-x-first-resource", weiboLabel: "电影博主甲" },
    "zh",
    { includeBloggers: false },
  );
  assert.equal(emptyMeta, undefined);
}

// 2. cleanReleaseSynopsis share-junk stripping & plot preservation
{
  const cases = [
    [
      "「自译推荐」第60届美国国家影 人协会奖最佳实验电影【晨间集会 (Morgenkreis)】(2025) 丨JP-390，翻译&校对&后期&压制：華堅馮力士， 科威特女导演巴斯玛·阿尔沙里夫执导，本片还入围第39届 最佳 ，",
      "科威特女导演巴斯玛·阿尔沙里夫执导，本片还入围第39届 最佳",
    ],
    [
      "2026 错觉而已 中法双语 全面注释版（法国 埃里克·托莱达诺 / 奥利维埃·纳卡什） 本次翻译，我组为片中大量八十年代的流行梗和细节补充了注释，帮助大家更好地理解这部佳片。 法国新片《错觉而已",
      "",
    ],
    [
      "2026 错觉而已 中法双语 全面注释版（法国 埃里克·托莱达诺） 本次翻译，我组为片中大量注释。 一名教师回到巴黎郊区中学重拾旧日理想。",
      "一名教师回到巴黎郊区中学重拾旧日理想。",
    ],
    [
      "2025 防弹灵魂 瑞典语字幕 北欧现实主义剧情片，片名灵感源自瑞典摇滚乐队Kent的同名歌曲，致郁又动人的北欧少年物语。 根据随机荐片系统自动抽取，源",
      "北欧现实主义剧情片，片名灵感源自瑞典摇滚乐队Kent的同名歌曲，致郁又动人的北欧少年物语",
    ],
    [
      "「自译 」斯派克·李执行制片 第50届 审团奖最佳国际 【与我对话 (Talk Me)】(2025) 丨JP-380，翻译&校对&后期&压制：華堅馮力士， 何塞·汉纳自编自导自演，本片还提名第78届 酷儿棕榈奖短片酷儿棕榈奖、青年电",
      "何塞·汉纳自编自导自演，本片还提名第78届 酷儿棕榈奖短片酷儿棕榈奖、青年电",
    ],
    [
      "「自译 」2026年 “明日之豹” 单元国际竞赛特别提及奖获奖影片【初火 (Premier Feu)】(2026) 丨JP-379，翻译&校对&后期&压制：華堅馮力士，原创中英双字。 克拉拉生下了她的第一个孩子，可是产后的",
      "克拉拉生下了她的第一个孩子，可是产后的",
    ],
    [
      "监护人 (1973) (南斯拉夫 焦尔杰·卡迪耶维奇) 这是牛仔提供的高清重压制版 感谢他的压制 🐮",
      "",
    ],
    [
      "在浪中 In Waves 2026 内封官中 最新爱情传记动画剧情片 提名第79届 金摄影机奖 第39届 最佳影片、最佳动画片 第50届安纳西国际动画电影节长篇动画单元长片水晶奖 洛杉矶少年AJ痴迷滑板与绘画，邂逅热爱冲浪的女孩克里斯汀，两人迅速坠入爱河",
      "洛杉矶少年AJ痴迷滑板与绘画，邂逅热爱冲浪的女孩克里斯汀，两人迅速坠入爱河",
    ],
    [
      "爱情是狗娘 Amores Perros 2000 肥猫推荐指数：4.4/5 推荐理由： 惊艳的导演首作。 剧情简介： 三个与狗有关的故事，三段令人唏嘘的人生。 （其他有剧透） 字幕来源：R3DVD 西语字幕：",
      "三个与狗有关的故事，三段令人唏嘘的人生。",
    ],
    [
      "九岁女孩在战乱的伊拉克受命制作总统生日蛋糕。首有伊拉克电影进军戛纳，获戛纳电影节金摄像机最佳首作。",
      "九岁女孩在战乱的伊拉克受命制作总统生日蛋糕。首有伊拉克电影进军戛纳，获戛纳电影节金摄像机最佳首作。",
    ],
    [
      "第79届戛纳电影节最佳导演。",
      "第79届戛纳电影节最佳导演。",
    ],
    [
      "《唯一的家园》 拉谢尔·瑟尔/尤瓦尔·亚伯拉罕导演作品 奥斯卡最佳纪录长片获奖作品 阿拉伯/希伯来/英语中字",
      "《唯一的家园》 拉谢尔·瑟尔/尤瓦尔·亚伯拉罕导演作品 奥斯卡最佳纪录长片获奖作品",
    ],
    [
      "2026 持守此山 中英双语（黑山 佩塔尔·格洛马济奇 / 比利亚娜·图托罗夫） ★ 第39届欧洲电影奖 最佳影片提名 ★ 第42届圣丹斯电影节 审团大奖 世界",
      "★ 第39届欧洲电影奖 最佳影片提名 ★ 第42届圣丹斯电影节 审团大奖 世界",
    ],
    [
      "科威特女导演巴斯玛·阿尔沙里夫执导，本片还入围第39届 最佳",
      "科威特女导演巴斯玛·阿尔沙里夫执导，本片还入围第39届 最佳",
    ],
    [
      "导演：埃里克·托莱达诺 / 奥利维埃·纳卡什",
      "导演：埃里克·托莱达诺 / 奥利维埃·纳卡什",
    ],
  ];

  for (const [input, expected] of cases) {
    assert.equal(cleanReleaseSynopsis(input), expected, `mismatch for: ${input.slice(0, 32)}`);
  }
}

console.log("test-cleaners.cjs: all assertions passed");
