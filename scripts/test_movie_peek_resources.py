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
    call_with_retries,
    clean_title,
    load_details,
    localize_poster_plan,
    non_film_post_reason,
    plan_ingest,
    stable_lib_film_id,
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
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_title(raw), "")
                self.assertTrue(non_film_post_reason(raw))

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
        self.assertEqual((catalog["films"], news), ([], []))
        self.assertEqual(len(report["skipped"]), 1)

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


if __name__ == "__main__":
    unittest.main()
