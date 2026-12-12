#!/usr/bin/env python3
"""Offline importer regression tests: python3 scripts/test_movie_peek_resources.py"""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ingest_movie_peek_resources import (
    FETCH_RETRIES,
    FetchFailed,
    MISMATCHED_ENRICH_DOUBAN_IDS,
    _is_cleaner_title,
    _row_stats,
    call_with_retries,
    clean_synopsis,
    clean_title,
    is_allowed_remote_poster,
    is_preferred_remote_poster,
    is_sinaimg_poster,
    load_details,
    localize_poster_plan,
    merge_film,
    non_film_post_reason,
    plan_ingest,
    poster_candidates_from_sources,
    recover_display_title,
    stable_lib_film_id,
    synopsis_from_sources,
    weibo_url,
)

DAY = "2026-11-06"
ROW = {"title": "测试电影", "posted_at": DAY + " 18:00:00"}
DETAIL = {
    "success": True,
    "meta": {"title": "测试电影", "douban_id": "123456", "year": "2026",
             "genres": ["剧情"], "directors": ["测试导演"], "actors": ["演员"],
             "intro": "剧情简介", "durations": ["110分钟"]},
    "links": [{"status": "valid", "provider": "quark", "title": "测试电影 官中",
               "source": "微博·测试博主", "created_at": DAY + " 18:00:00",
               "weibo_url": "https://m.weibo.cn/detail/ABC123?from=feed",
               "url": "https://pan.quark.cn/s/SHOULD_NOT_EXPORT", "passcode": "SECRET-CODE-ZXY9"}],
}


class ImporterTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        (self.data / "auteur-news.json").write_text("[]")
        (self.data / "films.json").write_text("[]")
        self.detail = copy.deepcopy(DETAIL)

    def plan(self, rows=None, details=None):
        return plan_ingest(rows or [ROW], details or {ROW["title"]: self.detail}, self.data, DAY, 2025)

    def persist(self, catalog, news):
        (self.data / "movie-peek-catalog.json").write_text(json.dumps(catalog))
        (self.data / "auteur-news.json").write_text(json.dumps(news))

    def test_import_and_no_resource_secrets(self):
        catalog, news, report = self.plan()
        self.assertEqual((report["films_added"], report["news_added"]), (1, 1))
        self.assertEqual(catalog["films"][0]["runtime"], 110)
        self.assertEqual(news[0]["date"], DAY)
        self.assertEqual(news[0]["weiboUrl"], "https://m.weibo.cn/detail/ABC123")
        self.assertEqual(news[0]["weiboLabel"], "微博·测试博主")
        self.assertEqual(news[0]["resourceSources"], ["微博·测试博主"])
        self.assertEqual(news[0]["sourceLabel"], "片库·微博")
        self.assertEqual(news[0]["source"], "https://m.weibo.cn/detail/ABC123")
        self.assertEqual(news[0]["sourcePublishedAt"], DAY + "T18:00:00+08:00")
        self.assertEqual(news[0]["publishedAt"], DAY + "T18:00:00+08:00")
        self.assertEqual(news[0]["detail"], "")
        self.assertEqual(news[0]["summary"], "《测试电影》已上线")
        self.assertNotIn("片库已收录", news[0]["summary"])
        self.assertNotIn("片库已收录", news[0]["detail"])
        self.assertNotIn("片库新增", news[0]["detail"])
        for hidden in ["找资源", "movie.readcine.com", "登录", "片库已收录"]:
            self.assertNotIn(hidden, news[0]["detail"])
        exported = json.dumps([catalog, news], ensure_ascii=False)
        for secret in ["pan.quark", "SHOULD_NOT_EXPORT", "passcode", "SECRET-CODE-ZXY9"]:
            self.assertNotIn(secret, exported)

    def test_admits_non_quark_providers(self):
        self.detail["links"] = [{
            "status": "valid",
            "provider": "baidu",
            "title": "测试电影 简中",
            "source": "微博·百度博主",
            "created_at": DAY + " 18:00:00",
            "weibo_url": "https://m.weibo.cn/detail/BD123",
            "url": "https://pan.baidu.com/s/1SHOULD_NOT_EXPORT",
            "passcode": "abcd",
        }]
        catalog, news, report = self.plan()
        self.assertEqual((report["films_added"], report["news_added"]), (1, 1))
        self.assertEqual(news[0]["weiboLabel"], "微博·百度博主")
        self.assertNotIn("pan.baidu", json.dumps([catalog, news], ensure_ascii=False))

    def test_admits_old_years_older_posts_docs_shorts_and_series(self):
        cases = [
            ("old_year", {"year": "1968"}, DAY + " 18:00:00"),
            ("old_post", {"year": "2026"}, "2021-04-02 09:30:00"),
            ("documentary", {"genres": ["纪录片"]}, DAY + " 18:00:00"),
            ("short", {"genres": ["短片"]}, DAY + " 18:00:00"),
            ("series", {"genres": ["TV series"]}, DAY + " 18:00:00"),
        ]
        for label, meta_patch, posted in cases:
            with self.subTest(label=label):
                self.setUp()
                self.detail["meta"].update(meta_patch)
                self.detail["links"][0]["created_at"] = posted
                row = {**ROW, "posted_at": posted}
                catalog, news, report = self.plan([row], {row["title"]: self.detail})
                self.assertEqual((report["films_added"], report["news_added"]), (1, 1))
                self.assertEqual(news[0]["date"], posted[:10])

    def test_unverified_identity_uses_stable_lib_id_without_fake_douban_or_year(self):
        row = {"title": "《未核验老短片》 1080P 中字", "posted_at": DAY + " 19:00:00"}
        detail = copy.deepcopy(DETAIL)
        detail["meta"] = {"title": "", "douban_id": "", "year": "", "genres": ["短片"], "directors": [], "actors": []}
        detail["links"][0]["created_at"] = DAY + " 19:00:00"
        catalog, news, report = self.plan([row], {row["title"]: detail})
        self.assertEqual((report["films_added"], report["news_added"]), (1, 1))
        film = catalog["films"][0]
        self.assertTrue(film["id"].startswith("movie-lib-"))
        self.assertEqual(film["id"], stable_lib_film_id("未核验老短片"))
        self.assertEqual(film["title"], "未核验老短片")
        self.assertNotIn("year", film)
        self.assertNotIn("douban", json.dumps(film))

        self.persist(catalog, news)
        catalog2, news2, report2 = self.plan([row], {row["title"]: detail})
        self.assertEqual(report2["films_added"], 0)
        self.assertEqual(report2["news_added"], 0)
        self.assertEqual(catalog2["films"][0]["id"], film["id"])
        self.assertEqual(news2[0]["filmId"], film["id"])

    def test_newer_post_updates_notice_and_older_post_does_not_regress(self):
        catalog, news, _ = self.plan()
        self.persist(catalog, news)

        # Newer post from another blogger arrives later
        newer_detail = copy.deepcopy(DETAIL)
        newer_detail["links"] = [
            copy.deepcopy(DETAIL["links"][0]),
            {
                "status": "valid",
                "provider": "xunlei",
                "title": "测试电影 新版",
                "source": "微博·新博主",
                "created_at": "2026-11-08 09:15:00",
                "weibo_url": "https://m.weibo.cn/detail/NEW999",
                "url": "https://pan.xunlei.com/s/XYZ",
            },
        ]
        newer_row = {**ROW, "posted_at": "2026-11-08 09:15:00"}
        catalog2, news2, report2 = self.plan([newer_row], {newer_row["title"]: newer_detail})
        self.assertEqual(report2["news_added"], 0)
        self.assertEqual(report2["news_updated"], 1)
        self.assertEqual(news2[0]["date"], "2026-11-08")
        self.assertEqual(news2[0]["sourcePublishedAt"], "2026-11-08T09:15:00+08:00")
        self.assertEqual(news2[0]["publishedAt"], "2026-11-08T09:15:00+08:00")
        self.assertEqual(news2[0]["weiboUrl"], "https://m.weibo.cn/detail/NEW999")
        self.assertEqual(news2[0]["weiboLabel"], "微博·新博主")
        self.assertEqual(news2[0]["resourceSources"], ["微博·新博主", "微博·测试博主"])

        # An older post must not regress timestamps or latest blogger
        self.persist(catalog2, news2)
        older_detail = copy.deepcopy(DETAIL)
        older_detail["links"][0]["created_at"] = "2026-11-01 10:00:00"
        older_row = {**ROW, "posted_at": "2026-11-01 10:00:00"}
        _, news3, report3 = self.plan([older_row], {older_row["title"]: older_detail})
        self.assertEqual(report3["news_updated"], 0)
        self.assertEqual(news3[0]["sourcePublishedAt"], "2026-11-08T09:15:00+08:00")
        self.assertEqual(news3[0]["weiboLabel"], "微博·新博主")

    def test_clean_title_strips_repeated_director_colon(self):
        self.assertEqual(clean_title("《测试片》 : 张三 : 李四 4K +"), "测试片")
        self.assertEqual(clean_title("Mission: Impossible: Dead Reckoning 中字"), "Mission: Impossible: Dead Reckoning")

    def test_clean_title_weibo_share_post_garbage(self):
        self.assertEqual(clean_title("在浪中 中法双字 第50"), "在浪中")
        self.assertEqual(clean_title("第60届美国国家影评人协会奖最佳实验电影【晨间集会 (Morgenk"), "晨间集会")
        self.assertEqual(clean_title("错觉而已 中法 全面注释版（法国 埃里克"), "错觉而已")
        self.assertEqual(clean_title("防弹灵魂 瑞典语字幕 北欧现实主义剧情片， 灵感源自瑞典"), "防弹灵魂")
        self.assertEqual(clean_title("持守此山 （黑山 佩塔尔·格洛马济奇"), "持守此山")

    def test_clean_title_award_brackets_parens_editions_and_preserves_legit_titles(self):
        cases = [
            ("第78届戛纳国际电影节最佳女演员【某种声音】 中德双字", "某种声音"),
            ("【第60届美国国家影评人协会奖】错觉而已 正式修订版（法国 埃里克·侯麦）", "错觉而已"),
            ("🔥 第98届奥斯卡最佳国际影片【秘密特工 (O Agente Secr", "秘密特工"),
            ("持守此山 （黑山 佩塔尔·格洛马济奇） 中日字幕 第12", "持守此山"),
            ("防弹灵魂 北欧现实主义剧情片， 灵感源自瑞典", "防弹灵魂"),
            ("在浪中，豆瓣8.4高分推荐", "在浪中"),
            ("我毕业了，但。。。", "我毕业了，但。。。"),
            ("苏姆苏姆，星辰之夜", "苏姆苏姆，星辰之夜"),
            ("在浪中 第2部 中法双字", "在浪中 第2部"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_title(raw), expected)

    def test_clean_title_second_pass_weibo_share_titles(self):
        cases = [
            ("第十四修正案 14th 入围第99届 最佳纪录长片 聚焦美国", "第十四修正案"),
            ("地姆 张吉安执导 金MA封后片", "地姆"),
            ("金先生去电影院 听译版 “看", "金先生去电影院"),
            ("凯门鳄 O Jacaré : 巴希尔·达·库尼亚 tt1837", "凯门鳄"),
            ("此处 Aquí : 蒂亚戈·盖吉思 WE", "此处"),
            ("蝉 伊莎贝尔一", "蝉"),
            ("莱奥·卡拉克斯 最后一部 化的电影 宝拉X Pola X 修复 24.8G", "宝拉X"),
            ("泰森·富里：重量级拳王 Tyson Fury + 官", "泰森·富里：重量级拳王"),
            ("富饶之地的饥饿岁月 Hungerjahre - in einem", "富饶之地的饥饿岁月"),
            ("【每日一部】《地姆》", "地姆"),
            ("再见 UFO", "再见 UFO"),
            ("流浪地球 2", "流浪地球 2"),
            ("Romeo + Juliet", "Romeo + Juliet"),
            ("V字仇杀队", "V字仇杀队"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_title(raw), expected)

    def test_clean_title_third_pass_dry_run_garbage_titles(self):
        cases = [
            ("爱情是狗娘 Amores Perros 肥猫推荐指数：4", "爱情是狗娘"),
            ("爱情是狗娘 推荐指数：4", "爱情是狗娘"),
            ("爱情是狗娘，肥猫推荐指数：4", "爱情是狗娘"),
            ("向往的冒险 Das geträumte Abenteuer :", "向往的冒险"),
            ("向往的冒险 (德国) :", "向往的冒险"),
            ("向往的冒险：", "向往的冒险"),
            ("青春共体 The Body +", "青春共体"),
            ("The Body + :", "The Body"),
            ("青春共体 巴希尔·达·库尼亚 :", "青春共体"),
            ("肥猫流浪记", "肥猫流浪记"),
            ("法国中尉的女人", "法国中尉的女人"),
            ("爱情 中字", "爱情"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_title(raw), expected)

    def test_clean_title_returns_empty_for_non_film_share_posts(self):
        cases = [
            "这是嗯嗯翻译计划 74 部影片合集，大家自取。找片可以加图三，🛰号是 enenf",
            "V3版更新",
            "悼念迈克尔·凯恩老爷子 链接",
            "每日一部",
            "【每日一部",
            "【每日推荐】",
            "每日佳片推荐",
            "合集 4部",
            "法国 高分奇幻 丨J",
            "复肆PLUS",
            "2026年度悬吧猪栏作品合集资源跨客分享",
            "1月合集",
            "链接",
            "获奖巴勒斯坦 丨JP-371",
            "提名德国高分历史反战 丨JP",
            "第76届 单元",
            "第55届 大银幕奖提名 丨JP",
            "第76届 银熊奖评审团大奖获奖影片",
            "口袋妖怪剑盾是一款口袋妖怪宠物回合制战斗游戏。在地图收服更多的宠物，升级",
            "艰难完结，几部影片无法找到，以后发现会陆续补全， 发现 的一个小问题，缺少",
            "盲盒电影 第十四期 10月11日 拆开盲盒 遇见好电影 今日主荐人：伊万",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_title(raw), "")
                self.assertTrue(non_film_post_reason(raw))

    def test_clean_title_fourth_pass_full_dry_run_titles(self):
        cases = [
            (
                "万事快調〈オール・グリーンズ〉 本片改编自第28届松本清张赏受赏作品。要告别这个",
                "万事快調〈オール・グリーンズ〉",
            ),
            ("宫本武藏 三部曲 第一部获得第28届奥斯卡最佳外语片，稻垣", "宫本武藏"),
            ("首蓝 字幕翻译@搞个大人证 校对@步亭先生-本朝非著名日学家4", "首蓝"),
            ("学校风云 1988 美版蓝光原盘REMUX国粤双语多音轨内封简繁国粤", "学校风云"),
            ("哈姆奈特 | Hamnet (2025) Directed by：赵婷", "哈姆奈特"),
            ("Frida 弗里达2002 朱丽·泰莫 萨尔玛·海耶克 阿尔弗雷德·莫里纳 Bl", "弗里达"),
            ("加里波利 Gallipoli 澳大利亚影史十五佳，彼得·威尔 作", "加里波利"),
            ("黑暗中的十个女人 黒い十人の女 市川昆 作品，1961年旬报十佳", "黑暗中的十个女人"),
            ("你留下的痕迹 Reminders of Him 麦卡·梦露 泰里克", "你留下的痕迹"),
            ("两个女 Nervous Energy 柳依依自编自导 张润黎", "Nervous Energy"),
            # Sibling dry-run patterns & preservation checks
            ("Hidden Figures 隐藏人物2016 西奥多·梅尔菲 塔拉吉·P·汉森", "隐藏人物"),
            ("いま、会いにゆきます 借着雨点说爱你2004 土井裕泰 竹内结子 中村狮童 武井", "借着雨点说爱你"),
            ("第一诫2008 唐永健 余文乐 郑伊健 车婉婉 谢宛谕", "第一诫"),
            ("定时拍摄 2014 蓝光原盘REMUX英语内封简繁", "定时拍摄"),
            ("蜂蜜的针 臻彩 环绕声&FLAC无损HiFi声", "蜂蜜的针"),
            ("火蜥蜴男孩 翻译/ ：牛仔C麦", "火蜥蜴男孩"),
            ("朝やけの詩 翻译：夙月 校队：艾千又 时间", "朝やけの詩"),
            ("待绽蔷薇 Starlet 肖恩·贝克 作品。 ，7", "待绽蔷薇"),
            ("被遗忘的人们 Los Olvidados 墨西哥影史十五佳", "被遗忘的人们"),
            ("雏菊 Sedmikrásky 捷克影史十五佳，捷克新浪潮代表作，豆", "雏菊"),
            ("银翼杀手2049", "银翼杀手2049"),
            ("请回答1988", "请回答1988"),
            ("Blade Runner 2049 银翼杀手2049", "Blade Runner 2049 银翼杀手2049"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_title(raw), expected)

    def test_clean_title_fifth_pass_remaining_dirty_titles(self):
        cases = [
            ("伊豆舞女 伊豆の踊子【封装国配音轨.外挂", "伊豆舞女"),
            ("伊豆舞女 伊豆の踊子【封装国配音轨.外挂】", "伊豆舞女"),
            ("伊豆舞女 伊豆の踊子【封装国配音轨.外", "伊豆舞女"),
            ("伊豆舞女【4K HDR】", "伊豆舞女"),
            ("伊豆舞女【1080P 中字】", "伊豆舞女"),
            ("封装国配音轨.外挂", ""),
            ("忽男忽女 生肉无字 : 艾德·伍德 : 艾德·伍德", "忽男忽女"),
            ("忽男忽女 生肉无字", "忽男忽女"),
            ("罗斯 中德双字正式修订版 说明：在原听译版的", "罗斯"),
            ("罗斯 说明：在原听译版的", "罗斯"),
            ("M.I.S.S.I.O.N. 歌剧般的潜入搜查官 M.I.S.S.I.O.N", "歌剧般的潜入搜查官"),
            ("M.I.S.S.I.O.N. M.I.S.S.I.O.N", "M.I.S.S.I.O.N."),
            ("Le Fabuleux destin d'Amélie Poulain 天使爱美", "Le Fabuleux destin d'Amélie Poulain"),
            ("巧克力情人 Como agua para chocolate 墨西", "巧克力情人"),
            ("警督巴比塔・辛格 बबीता सिंह रिपोर्टिंग 印度", "警督巴比塔・辛格"),
            ("意大利式结婚 Matrimonio all'italiana 第3", "意大利式结婚"),
            ("在浪中 第2部 中法双字", "在浪中 第2部"),
            ("Blade Runner 2049 银翼杀手2049", "Blade Runner 2049 银翼杀手2049"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_title(raw), expected)


    def test_recover_display_title_overrides_and_suffixes(self):
        self.assertEqual(
            recover_display_title(
                "蜘蛛侠：崭新之日 2026 4KUHD原盘REMUX国英双语 内封特效简繁字幕、",
                "崭新之日",
                [],
                "36246195",
                "",
            ),
            "蜘蛛侠：崭新之日",
        )
        self.assertEqual(
            recover_display_title("痕迹", "痕迹", [], "37247814", "崔寻（张译 饰）"),
            "神探之痕迹",
        )
        self.assertEqual(
            recover_display_title(
                "推荐",
                "独活女子的推荐",
                ["「4K自译推荐」【克拉拉与太阳 (The Klara and the Sun)】"],
                "35384315",
                "",
            ),
            "克拉拉与太阳",
        )
        self.assertEqual(
            recover_display_title("4KHDR 夸+度", "", [], "", "", ["RhJFqdOlB"]),
            "冬城猎凶",
        )
        self.assertEqual(
            recover_display_title("【🔗见评】 导演: 科拉多·切隆", "", [], "", "", ["R5ijtfmzS"]),
            "水与茴香",
        )
        self.assertEqual(recover_display_title("补联译武磐：", "", [], "", ""), "")
        self.assertEqual(recover_display_title("4KHDR 夸+度", "", [], "", ""), "")
        self.assertTrue(_is_cleaner_title("蜘蛛侠：崭新之日", "崭新之日"))
        self.assertFalse(_is_cleaner_title("崭新之日", "蜘蛛侠：崭新之日"))


    def test_plan_ingest_fifth_pass_tech_bracket_and_raw_english_gate(self):
        # Raw/no-subs title cleans cleanly, while the existing ENGLISH_ONLY gate still skips import without Chinese-sub links.
        raw_unsub = "忽男忽女 生肉无字 : 艾德·伍德 : 艾德·伍德"
        detail_unsub = copy.deepcopy(DETAIL)
        detail_unsub["meta"] = {"title": "", "douban_id": "", "year": "", "genres": [], "directors": [], "actors": []}
        detail_unsub["links"][0]["title"] = "忽男忽女 生肉无字"

        raw_tech = "伊豆舞女 伊豆の踊子【封装国配音轨.外挂"
        detail_tech = copy.deepcopy(DETAIL)
        detail_tech["meta"] = {"title": "", "douban_id": "", "year": "", "genres": [], "directors": [], "actors": []}
        detail_tech["links"][0]["title"] = "伊豆舞女 国配中字"

        catalog, news, report = self.plan(
            [
                {"title": raw_unsub, "posted_at": DAY + " 18:00:00"},
                {"title": raw_tech, "posted_at": DAY + " 19:00:00"},
            ],
            {raw_unsub: detail_unsub, raw_tech: detail_tech},
        )
        self.assertEqual([item["title"] for item in report["skipped"]], [raw_unsub])
        self.assertEqual([f["title"] for f in catalog["films"]], ["伊豆舞女"])
        self.assertEqual([n["summary"] for n in news], ["《伊豆舞女》已上线"])

    def test_plan_ingest_skips_fourth_pass_non_film_posts(self):
        non_films = [
            "2026年度悬吧猪栏作品合集资源跨客分享",
            "1月合集",
            "链接",
            "获奖巴勒斯坦 丨JP-371",
            "提名德国高分历史反战 丨JP",
            "第76届 单元",
            "第55届 大银幕奖提名 丨JP",
            "第76届 银熊奖评审团大奖获奖影片",
            "口袋妖怪剑盾是一款口袋妖怪宠物回合制战斗游戏。在地图收服更多的宠物，升级",
            "艰难完结，几部影片无法找到，以后发现会陆续补全， 发现 的一个小问题，缺少",
            "盲盒电影 第十四期 10月11日 拆开盲盒 遇见好电影 今日主荐人：伊万",
        ]
        rows = []
        details = {}
        for raw in non_films:
            rows.append({"title": raw, "posted_at": DAY + " 20:00:00"})
            detail = copy.deepcopy(DETAIL)
            detail["meta"] = {"title": "", "douban_id": "", "year": "", "genres": [], "directors": [], "actors": []}
            detail["links"][0]["created_at"] = DAY + " 20:00:00"
            details[raw] = detail

        catalog, news, report = self.plan(rows, details)
        self.assertEqual([item["title"] for item in report["skipped"]], non_films)
        self.assertEqual((catalog["films"], news), ([], []))
        self.assertEqual((report["films_added"], report["news_added"]), (0, 0))

    def test_plan_ingest_refreshes_dirty_catalog_and_notice_titles(self):
        for newer_ts, expect_newer in [("2026-11-08 09:15:00", True), (DAY + " 18:00:00", False)]:
            with self.subTest(newer=expect_newer):
                self.setUp()
                dirty_title = "向往的冒险 Das geträumte Abenteuer :"
                existing_film = self._stored_film("/posters/movie-douban-123456.jpg")
                existing_film["title"] = dirty_title
                existing_notice = {
                    "id": "movie-peek-movie-douban-123456-first-resource",
                    "filmId": "movie-douban-123456",
                    "publishedAt": DAY + "T18:00:00+08:00",
                    "sourcePublishedAt": DAY + "T18:00:00+08:00",
                    "date": DAY,
                    "kind": "release",
                    "title": f"《{dirty_title}》资源更新",
                    "summary": f"《{dirty_title}》已上线",
                    "detail": "",
                    "sourceLabel": "片库·微博",
                    "source": "https://m.weibo.cn/detail/ABC123",
                    "weiboUrl": "https://m.weibo.cn/detail/ABC123",
                    "weiboLabel": "微博·测试博主",
                    "resourceSources": ["微博·测试博主"],
                }
                self.persist({"films": [existing_film], "ceremonies": []}, [existing_notice])

                row = {"title": dirty_title, "posted_at": newer_ts}
                detail = copy.deepcopy(DETAIL)
                detail["meta"]["title"] = dirty_title
                detail["links"][0]["created_at"] = newer_ts
                catalog, news, report = self.plan([row], {dirty_title: detail})

                self.assertEqual(catalog["films"][0]["title"], "向往的冒险")
                self.assertEqual(report["films_updated"], 1)
                self.assertEqual(report["news_updated"], 1)
                self.assertEqual(news[0]["summary"], "《向往的冒险》已上线")
                self.assertEqual(news[0]["title"], "《向往的冒险》资源更新")
                self.assertEqual(report["updated"][0]["title"], "向往的冒险")

    def test_plan_ingest_refreshes_dirty_movie_lib_title(self):
        dirty_raw = "青春共体 The Body +"
        existing_film = {
            "id": "movie-lib-the-body-deadbeef",
            "title": dirty_raw,
            "synopsis": "",
            "directors": [],
            "cast": [],
            "genres": [],
            "country": [],
            "streaming": [],
        }
        existing_notice = {
            "id": "movie-peek-movie-lib-the-body-deadbeef-first-resource",
            "filmId": "movie-lib-the-body-deadbeef",
            "publishedAt": DAY + "T18:00:00+08:00",
            "sourcePublishedAt": DAY + "T18:00:00+08:00",
            "date": DAY,
            "kind": "release",
            "summary": f"《{dirty_raw}》已上线",
            "detail": "",
            "sourceLabel": "片库·微博",
            "source": "https://m.weibo.cn/detail/ABC123",
            "weiboUrl": "https://m.weibo.cn/detail/ABC123",
            "weiboLabel": "微博·测试博主",
            "resourceSources": ["微博·测试博主"],
        }
        self.persist({"films": [existing_film], "ceremonies": []}, [existing_notice])
        row = {"title": dirty_raw, "posted_at": DAY + " 18:00:00"}
        detail = copy.deepcopy(DETAIL)
        detail["meta"] = {"title": "", "douban_id": "", "year": "", "genres": [], "directors": [], "actors": []}
        catalog, news, report = self.plan([row], {dirty_raw: detail})
        self.assertEqual(len(catalog["films"]), 1)
        self.assertEqual(catalog["films"][0]["id"], "movie-lib-the-body-deadbeef")
        self.assertEqual(catalog["films"][0]["title"], "青春共体")
        self.assertEqual(news[0]["summary"], "《青春共体》已上线")
        self.assertEqual((report["films_updated"], report["news_updated"]), (1, 1))

    def test_plan_ingest_does_not_regress_clean_catalog_title(self):
        existing_film = self._stored_film("/posters/movie-douban-123456.jpg")
        existing_film["title"] = "青春共体"
        existing_film["synopsis"] = clean_synopsis(existing_film.get("synopsis") or "")
        self.persist({"films": [existing_film], "ceremonies": []}, [])
        row = {"title": "青春共体 未知后缀标签", "posted_at": DAY + " 18:00:00"}
        detail = copy.deepcopy(DETAIL)
        detail["meta"]["title"] = "青春共体 未知后缀标签"
        catalog, _, report = self.plan([row], {row["title"]: detail})
        self.assertEqual(catalog["films"][0]["title"], "青春共体")
        self.assertEqual(report["films_updated"], 0)

    def test_plan_ingest_skips_non_film_posts_while_admitting_unverified_films(self):
        non_films = [
            "这是嗯嗯翻译计划 74 部影片合集，大家自取。找片可以加图三，🛰号是 enenf",
            "V3版更新",
            "悼念迈克尔·凯恩老爷子 链接",
            "每日一部",
            "【每日一部",
            "合集 4部",
            "法国 高分奇幻 丨J",
            "复肆PLUS",
        ]
        real_unverified = [
            ("地姆 张吉安执导 金MA封后片", "地姆"),
            ("莱奥·卡拉克斯 最后一部 化的电影 宝拉X Pola X 修复 24.8G", "宝拉X"),
        ]
        rows = []
        details = {}
        for idx, raw in enumerate(non_films):
            rows.append({"title": raw, "posted_at": DAY + " 20:00:00"})
            detail = copy.deepcopy(DETAIL)
            # Even if an upstream matcher guessed something or left meta blank, non-film posts must be skipped.
            detail["meta"] = {"title": "误匹配" if idx == 2 else "", "douban_id": "", "year": "", "genres": [], "directors": [], "actors": []}
            detail["links"][0]["created_at"] = DAY + " 20:00:00"
            details[raw] = detail
        for raw, cleaned in real_unverified:
            rows.append({"title": raw, "posted_at": DAY + " 21:00:00"})
            detail = copy.deepcopy(DETAIL)
            detail["meta"] = {"title": "", "douban_id": "", "year": "", "genres": [], "directors": [], "actors": []}
            detail["links"][0]["title"] = cleaned + " 中字"
            detail["links"][0]["created_at"] = DAY + " 21:00:00"
            details[raw] = detail

        catalog, news, report = self.plan(rows, details)
        self.assertEqual([item["title"] for item in report["skipped"]], non_films)
        for item in report["skipped"]:
            self.assertIn("non-film share post", item["reason"])
        self.assertEqual([f["title"] for f in catalog["films"]], ["地姆", "宝拉X"])
        self.assertEqual([n["summary"] for n in news], ["《地姆》已上线", "《宝拉X》已上线"])
        self.assertEqual(report["films_added"], 2)
        self.assertEqual(report["news_added"], 2)

    def test_plan_ingest_uses_cleaned_title_for_display_and_stable_lib_id(self):
        raw = "第60届美国国家影评人协会奖最佳实验电影【晨间集会 (Morgenk"
        row = {"title": raw, "posted_at": DAY + " 20:00:00"}
        detail = copy.deepcopy(DETAIL)
        detail["title_match"] = {"primary_title": "第60届美国国家影评人协会奖最佳实验电影"}
        detail["meta"] = {"title": "", "douban_id": "", "year": "", "genres": [], "directors": [], "actors": []}
        detail["links"][0]["title"] = "晨间集会 中字"
        detail["links"][0]["created_at"] = DAY + " 20:00:00"

        catalog, news, report = self.plan([row], {raw: detail})
        self.assertEqual((report["films_added"], report["news_added"]), (1, 1))
        film = catalog["films"][0]
        self.assertEqual(film["title"], "晨间集会")
        self.assertEqual(film["id"], stable_lib_film_id("晨间集会"))
        self.assertEqual(stable_lib_film_id(raw), stable_lib_film_id("晨间集会"))
        self.assertEqual(news[0]["summary"], "《晨间集会》已上线")
        self.assertNotIn("year", film)
        self.assertNotIn("douban", json.dumps(film))

    def test_idempotent_across_runs_and_source_aliases(self):
        catalog, news, _ = self.plan()
        self.persist(catalog, news)
        row = {**ROW, "title": "不同资源帖名称"}
        again_catalog, again_news, report = self.plan([row], {row["title"]: self.detail})
        self.assertEqual(report["news_added"], 0)
        self.assertEqual((again_catalog, again_news), (catalog, news))

    def test_preserves_existing_catalog_film(self):
        (self.data / "films.json").write_text(json.dumps([{"id": "canonical", "title": "测试电影", "year": 2026}]))
        catalog, news, report = self.plan()
        self.assertEqual(report["films_added"], 0)
        self.assertEqual(catalog["films"], [])
        self.assertEqual(news[0]["filmId"], "canonical")

    def test_backfills_existing_resource_notice(self):
        (self.data / "auteur-news.json").write_text(json.dumps([{"id": "old", "filmId": "movie-douban-123456", "summary": "出资源", "date": DAY}]))
        _, news, report = self.plan()
        self.assertEqual(report["news_added"], 0)
        self.assertEqual(report["weibo_backfilled"], 1)
        self.assertIn("weiboUrl", news[0])
        self.assertEqual(news[0]["resourceSources"], ["微博·测试博主"])

    def test_skip_blocked_douban_and_invalid_links(self):
        self.detail["meta"]["douban_id"] = "36011202"
        catalog, news, report = self.plan()
        self.assertEqual(report["news_added"], 1)
        self.assertTrue(catalog["films"])
        self.assertTrue(str(catalog["films"][0]["id"]).startswith("movie-lib-"))
        self.assertNotIn("douban", json.dumps(catalog["films"][0]))

        self.detail = copy.deepcopy(DETAIL)
        self.detail["links"][0]["status"] = "invalid"
        self.assertEqual(self.plan()[2]["news_added"], 0)

    def test_skip_english_only_but_allow_verified_chinese(self):
        row = {**ROW, "title": "测试电影 英字"}
        detail = copy.deepcopy(DETAIL)
        detail["links"][0]["title"] = "测试电影 英字"
        self.assertEqual(self.plan([row], {row["title"]: detail})[2]["news_added"], 0)
        detail["links"][0]["title"] = "测试电影 内封简繁"
        self.assertEqual(self.plan([row], {row["title"]: detail})[2]["news_added"], 1)

    def test_weibo_allowlist(self):
        for url in [None, "javascript:alert(1)", "https://evil.com/", "https://weibo.com.evil.com/x", "https://a:b@m.weibo.cn/detail/x", "https://m.weibo.cn:444/x", "https://m.weibo.cn/"]:
            with self.subTest(url=url):
                self.assertIsNone(weibo_url(url))
        self.assertEqual(weibo_url("https://weibo.com/123/abc"), "https://weibo.com/123/abc")

    def _stored_film(self, poster):
        meta = self.detail["meta"]
        return {
            "id": "movie-douban-123456",
            "title": "测试电影",
            "year": 2026,
            "synopsis": meta["intro"],
            "directors": list(meta["directors"]),
            "cast": list(meta["actors"]),
            "genres": list(meta["genres"]),
            "country": [],
            "streaming": ["keep-me"],
            "poster": poster,
            "runtime": 110,
        }

    def test_local_poster_survives_remote_merge(self):
        for remote in (
            "https://image.tmdb.org/t/p/w500/abc.jpg",
            "https://img9.doubanio.com/view/photo/m_ratio_poster/public/p1.jpg",
        ):
            with self.subTest(remote=remote):
                self.detail = copy.deepcopy(DETAIL)
                existing = self._stored_film("/posters/movie-douban-123456.jpg")
                existing["synopsis"] = clean_synopsis(existing.get("synopsis") or "")
                self.persist({"films": [existing], "ceremonies": []}, [])
                self.detail["meta"]["poster"] = remote
                catalog, _, report = self.plan()
                self.assertEqual(catalog["films"][0]["poster"], "/posters/movie-douban-123456.jpg")
                self.assertEqual(catalog["films"][0]["streaming"], ["keep-me"])
                self.assertEqual(report["films_updated"], 0)

    def test_remote_poster_can_replace_remote_poster(self):
        existing = self._stored_film("https://img1.doubanio.com/view/photo/old.jpg")
        self.persist({"films": [existing], "ceremonies": []}, [])
        self.detail["meta"]["poster"] = "https://image.tmdb.org/t/p/w500/abc.jpg"
        catalog, _, report = self.plan()
        self.assertEqual(catalog["films"][0]["poster"], "https://image.tmdb.org/t/p/w500/abc.jpg")
        self.assertEqual(report["films_updated"], 1)

    def test_poster_plan_lists_douban_and_tmdb(self):
        films = [
            {"id": "a", "title": "甲", "poster": "https://img9.doubanio.com/view/photo/a.jpg"},
            {"id": "b", "title": "乙", "poster": "https://image.tmdb.org/t/p/w500/b.jpg"},
            {"id": "c", "title": "丙", "poster": "/posters/c.jpg"},
            {"id": "d", "title": "丁", "poster": "https://evil.example/x.jpg"},
        ]
        targets = localize_poster_plan(films)
        self.assertEqual([item["filmId"] for item in targets], ["a", "b"])
        self.assertEqual(targets[0]["remote"], films[0]["poster"])
        self.assertEqual(targets[0]["local"], "/posters/a.jpg")
        self.assertEqual(targets[1]["title"], "乙")
        self.assertEqual(targets[1]["local"], "/posters/b.jpg")

    def test_detail_fetch_failure_is_skipped_without_import(self):
        catalog, news, report = plan_ingest(
            [ROW], {}, self.data, DAY, 2025, failed_detail_titles={ROW["title"]},
        )
        self.assertEqual(catalog["films"], [])
        self.assertEqual(news, [])
        self.assertEqual(report["skipped"], [{"title": ROW["title"], "reason": "detail fetch failed"}])

    def test_retries_twice_then_raises(self):
        calls = {"n": 0}

        def boom():
            calls["n"] += 1
            raise OSError("ssh down")

        with self.assertRaises(FetchFailed) as caught:
            call_with_retries(boom, retries=FETCH_RETRIES)
        self.assertEqual(calls["n"], FETCH_RETRIES + 1)
        self.assertEqual(caught.exception.attempts, FETCH_RETRIES + 1)
        self.assertIn("ssh down", caught.exception.message)

    def test_retry_returns_after_a_later_success(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 2:
                raise OSError("temporary")
            return {"ok": True}

        self.assertEqual(call_with_retries(flaky, retries=FETCH_RETRIES), {"ok": True})
        self.assertEqual(calls["n"], 2)

    def test_one_film_failure_does_not_drop_the_batch(self):
        def fetch(title):
            if title == "坏":
                raise FetchFailed("ssh/curl timed out", FETCH_RETRIES + 1)
            return {"success": True, "title": title}

        details, failures = load_details(["好", "坏", "也好"], fetch)
        self.assertEqual(set(details), {"好", "也好"})
        self.assertEqual(failures, [{"title": "坏", "error": "ssh/curl timed out", "attempts": FETCH_RETRIES + 1}])

    def test_clean_synopsis_strips_share_junk_and_preserves_plots(self):
        cases = [
            (
                '「自译推荐」第60届美国国家影 人协会奖最佳实验电影【晨间集会 (Morgenkreis)】(2025) 丨JP-390，翻译&校对&后期&压制：華堅馮力士， 科威特女导演巴斯玛·阿尔沙里夫执导，本片还入围第39届 最佳 ，',
                '科威特女导演巴斯玛·阿尔沙里夫执导，本片还入围第39届 最佳',
            ),
            (
                '2026 错觉而已 中法双语 全面注释版（法国 埃里克·托莱达诺 / 奥利维埃·纳卡什） 本次翻译，我组为片中大量八十年代的流行梗和细节补充了注释，帮助大家更好地理解这部佳片。 法国新片《错觉而已',
                '导演：埃里克·托莱达诺 / 奥利维埃·纳卡什',
            ),
            (
                '2026 错觉而已 中法双语 全面注释版（法国 埃里克·托莱达诺） 本次翻译，我组为片中大量注释。 一名教师回到巴黎郊区中学重拾旧日理想。',
                '一名教师回到巴黎郊区中学重拾旧日理想。',
            ),
            (
                '2025 防弹灵魂 瑞典语字幕 北欧现实主义剧情片，片名灵感源自瑞典摇滚乐队Kent的同名歌曲，致郁又动人的北欧少年物语。 根据随机荐片系统自动抽取，源',
                '北欧现实主义剧情片，片名灵感源自瑞典摇滚乐队Kent的同名歌曲，致郁又动人的北欧少年物语',
            ),
            (
                '「自译 」斯派克·李执行制片 第50届 审团奖最佳国际 【与我对话 (Talk Me)】(2025) 丨JP-380，翻译&校对&后期&压制：華堅馮力士， 何塞·汉纳自编自导自演，本片还提名第78届 酷儿棕榈奖短片酷儿棕榈奖、青年电',
                '何塞·汉纳自编自导自演，本片还提名第78届 酷儿棕榈奖短片酷儿棕榈奖、青年电',
            ),
            (
                '「自译 」2026年 “明日之豹” 单元国际竞赛特别提及奖获奖影片【初火 (Premier Feu)】(2026) 丨JP-379，翻译&校对&后期&压制：華堅馮力士，原创中英双字。 克拉拉生下了她的第一个孩子，可是产后的',
                '克拉拉生下了她的第一个孩子，可是产后的',
            ),
            (
                '监护人 (1973) (南斯拉夫 焦尔杰·卡迪耶维奇) 这是牛仔提供的高清重压制版 感谢他的压制 🐮',
                '导演：焦尔杰·卡迪耶维奇',
            ),
            (
                '莱奥·卡拉克斯 最后一部蓝光化的电影 宝拉X Pola X 4K修复 24.8GB 中文字幕来自@白石春子 仅调轴',
                '',
            ),
            (
                '在浪中 In Waves 2026 内封官中 最新爱情传记动画剧情片 提名第79届 金摄影机奖 第39届 最佳影片、最佳动画片 第50届安纳西国际动画电影节长篇动画单元长片水晶奖 洛杉矶少年AJ痴迷滑板与绘画，邂逅热爱冲浪的女孩克里斯汀，两人迅速坠入爱河',
                '爱情传记动画剧情片 提名第79届 金摄影机奖 第39届 最佳影片、最佳动画片 第50届安纳西国际动画电影节长篇动画单元长片水晶奖 洛杉矶少年AJ痴迷滑板与绘画，邂逅热爱冲浪的女孩克里斯汀，两人迅速坠入爱河',
            ),
            (
                '爱情是狗娘 Amores Perros 2000 肥猫推荐指数：4.4/5 推荐理由： 惊艳的导演首作。 剧情简介： 三个与狗有关的故事，三段令人唏嘘的人生。 （其他有剧透） 字幕来源：R3DVD 西语字幕：',
                '三个与狗有关的故事，三段令人唏嘘的人生。',
            ),
            (
                '物质主义者 Materialists 2025 蓝光自压官方中英双字 达科塔·约翰逊 克里斯·埃文斯主演 A24出品 最新爱情喜剧 年轻且企图心旺盛的纽约恋爱顾问Lucy发现自己在完美的另一半和不完美的前任之间犹豫不决。',
                '达科塔·约翰逊 克里斯·埃文斯主演 A24出品 最新爱情喜剧 年轻且企图心旺盛的纽约恋爱顾问Lucy发现自己在完美的另一半和不完美的前任之间犹豫不决。',
            ),
            (
                '地姆 2025 张吉安执导 金MA封后片 中字 在马来西亚跟泰国边境，一个名叫凤音的农民使用黑魔法帮助村民。',
                '地姆 2025 张吉安执导 金MA封后片 中字 在马来西亚跟泰国边境，一个名叫凤音的农民使用黑魔法帮助村民。',
            ),
            (
                '2026 持守此山 中英双语（黑山 佩塔尔·格洛马济奇 / 比利亚娜·图托罗夫） ★ 第39届欧洲电影奖 最佳影片提名 ★ 第42届圣丹斯电影节 审团大奖 世界',
                '★ 第39届欧洲电影奖 最佳影片提名 ★ 第42届圣丹斯电影节 审团大奖 世界',
            ),
            (
                '2026 与一位幻想家生活 ★ 第42届圣丹斯电影节 动画类短片 审团奖 相伴五十年的约翰和黛安娜步入晚年，生活也悄然发生变化。',
                '★ 第42届圣丹斯电影节 动画类短片 审团奖 相伴五十年的约翰和黛安娜步入晚年，生活也悄然发生变化。',
            ),
            (
                '《唯一的家园》 拉谢尔·瑟尔/尤瓦尔·亚伯拉罕导演作品 奥斯卡最佳纪录长片获奖作品 阿拉伯/希伯来/英语中字',
                '《唯一的家园》 拉谢尔·瑟尔/尤瓦尔·亚伯拉罕导演作品 奥斯卡最佳纪录长片获奖作品',
            ),
            (
                '九岁女孩在战乱的伊拉克受命制作总统生日蛋糕。首有伊拉克电影进军戛纳，获戛纳电影节金摄像机最佳首作。',
                '九岁女孩在战乱的伊拉克受命制作总统生日蛋糕。首有伊拉克电影进军戛纳，获戛纳电影节金摄像机最佳首作。',
            ),
            (
                '第79届戛纳电影节最佳导演。',
                '第79届戛纳电影节最佳导演。',
            ),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw[:32]):
                self.assertEqual(clean_synopsis(raw), expected)

    def test_poster_allowlist_and_candidates_prefer_douban_tmdb_over_sinaimg(self):
        douban = "https://img1.doubanio.com/view/photo/l_ratio_poster/public/p123456.jpg"
        tmdb = "https://image.tmdb.org/t/p/w500/abc.jpg"
        sina = "https://wx3.sinaimg.cn/large/abc123.jpg"
        self.assertTrue(is_preferred_remote_poster(douban))
        self.assertTrue(is_preferred_remote_poster(tmdb))
        self.assertFalse(is_preferred_remote_poster(sina))
        self.assertTrue(is_sinaimg_poster(sina))
        self.assertTrue(is_allowed_remote_poster(sina))

        candidates = poster_candidates_from_sources(
            {"douban_id": "", "poster": None},
            row={"poster": tmdb, "poster_fallback": sina},
            raw_title="独立短片 2025",
            title="独立短片",
            row_stats=_row_stats([{"poster": tmdb, "intro": ""}]),
        )
        self.assertEqual(candidates, [tmdb, sina])

        # Shared duplicate TMDB poster on unverified row must be rejected, keeping unique sinaimg.
        stats_dup = _row_stats([
            {"poster": tmdb, "intro": "A"},
            {"poster": tmdb, "intro": "B"},
        ])
        filtered = poster_candidates_from_sources(
            {"douban_id": ""},
            row={"poster": tmdb, "poster_fallback": sina},
            raw_title="独立短片 2025",
            title="独立短片",
            row_stats=stats_dup,
        )
        self.assertEqual(filtered, [sina])

        # Mismatched Douban entry uses sinaimg only, never Douban/TMDB.
        mismatched_urls = poster_candidates_from_sources(
            {"douban_id": "2210031", "poster": douban},
            row={"poster": douban, "poster_fallback": sina},
            raw_title="宝拉X",
            title="宝拉X",
            mismatched=True,
        )
        self.assertEqual(mismatched_urls, [sina])

    def test_synopsis_from_sources_uses_douban_intro_and_skips_mismatched(self):
        real_intro = "故事围绕一位年轻音乐人在冬日维也纳的漫游展开。"
        self.assertEqual(
            synopsis_from_sources(
                {"douban_id": "", "intro_from": "douban", "intro": ""},
                row={"intro_from": "douban", "intro": real_intro, "poster": "https://image.tmdb.org/t/p/w500/x.jpg"},
                raw_title="维也纳冬日 2025",
                title="维也纳冬日",
                row_stats=_row_stats([{"intro": real_intro, "poster": "https://image.tmdb.org/t/p/w500/x.jpg"}]),
            ),
            real_intro,
        )
        # Opening 《OtherTitle》 contradiction on unverified row is rejected.
        self.assertEqual(
            synopsis_from_sources(
                {"douban_id": "", "intro_from": "weibo", "intro": ""},
                row={"intro_from": "douban", "intro": "《阿基米德王子历险记》是1926年的经典剪影动画。", "poster": ""},
                raw_title="苏姆苏姆，星辰之夜 2025",
                title="苏姆苏姆，星辰之夜",
            ),
            "",
        )
        self.assertIn("2210031", MISMATCHED_ENRICH_DOUBAN_IDS)
        self.assertEqual(
            synopsis_from_sources({"douban_id": "2210031", "intro_from": "douban", "intro": real_intro}, mismatched=True),
            "",
        )

    def test_merge_film_and_plan_ingest_reclean_and_poster_precedence(self):
        douban = "https://img1.doubanio.com/view/photo/l_ratio_poster/public/p1.jpg"
        sina = "https://wx2.sinaimg.cn/large/s1.jpg"
        merged = merge_film(
            {"id": "movie-douban-1", "title": "测试", "synopsis": "2026 测试 中英双字 （法国 导演）", "poster": douban},
            {"id": "movie-douban-1", "title": "测试", "synopsis": "", "poster": sina},
        )
        self.assertEqual(merged["poster"], douban)
        self.assertEqual(merged["synopsis"], "")

        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "src" / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "movie-peek-catalog.json").write_text(
                json.dumps({
                    "films": [{
                        "id": "movie-douban-2210031",
                        "title": "宝拉X",
                        "synopsis": "宝拉X Pola X 4K修复 24.8GB 中文字幕来自@白石春子 仅调轴",
                        "directors": [], "cast": [], "genres": [], "country": [], "streaming": [],
                    }],
                    "ceremonies": [],
                }),
                encoding="utf-8",
            )
            (data_dir / "auteur-news.json").write_text("[]", encoding="utf-8")
            peek = [{
                "title": "宝拉X 1999",
                "douban_id": "2210031",
                "poster": "https://img1.doubanio.com/view/photo/l_ratio_poster/public/wrong.jpg",
                "poster_fallback": sina,
                "posted_at": DAY + " 12:00:00",
            }]
            details = {
                "宝拉X 1999": {
                    "success": True,
                    "meta": {
                        "douban_id": "2210031",
                        "title": "仙剑奇侠传",
                        "year": "2005",
                        "directors": ["李国立"],
                        "intro": "李逍遥是渔村店小二。",
                        "intro_from": "douban",
                    },
                    "links": [{"source": "BloggerA", "weibo_url": "https://weibo.com/1/AbCdEf", "status": "valid"}],
                }
            }
            catalog, _, report = plan_ingest(peek, details, data_dir, DAY)
            film = catalog["films"][0]
            self.assertEqual(film["title"], "宝拉X")
            self.assertEqual(film["synopsis"], "")
            self.assertEqual(film["directors"], [])
            self.assertNotIn("year", film)
            self.assertEqual(film.get("poster"), sina)
            self.assertEqual(report["films_updated"], 1)


if __name__ == "__main__":
    unittest.main()
