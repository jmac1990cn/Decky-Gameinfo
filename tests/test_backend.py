#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""后端离线测试：mock ITAD 响应，验证数据库生成与查询（不写入真实 Deck 数据目录）"""
import asyncio
import datetime
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
os.environ["HOME"] = tempfile.mkdtemp(prefix="sip-test-home-")

import main  # noqa: E402


GID = "018d937f-42c6-70a5-a29b-9d8c2e0f7b84"

GIVEAWAYS = [
    {
        "id": 1,
        "title": "Test Game - Free on Epic",
        "shop": {"id": 16, "name": "Epic Games Store"},
        "publish": "2026-01-01T00:00:00Z",
        "expiry": "2026-01-08T00:00:00Z",
        "details": "https://isthereanydeal.com/giveaways/1/",
        "games": [{"id": GID, "title": "Test Game"}],
    },
    {
        "id": 2,
        "title": "Other - Free on GOG",
        "shop": {"id": 35, "name": "GOG"},
        "games": [{"id": "018d937f-aaaa-bbbb-cccc-ddddeeeeffff", "title": "Other"}],
    },
]

PRICES = [{
    "id": GID,
    "historyLow": {"all": {"amount": 9.9, "currency": "CNY"}},
    "deals": [{
        "shop": {"id": 61, "name": "Steam"},
        "price": {"amount": 39.0, "currency": "CNY"},
        "regular": {"amount": 98.0, "currency": "CNY"},
        "cut": 60,
        "storeLow": {"amount": 19.9, "currency": "CNY"},
    }],
}]


def fake_http(url, method="GET", body=None, timeout=25):
    if "/giveaways/v1" in url:
        return GIVEAWAYS
    if "/lookup/shop/61/id/v1" in url:
        return {GID: ["app/12345", "sub/999"]}
    if "/lookup/id/shop/61/v1" in url:
        return {"app/12345": GID}
    if "/games/prices/v3" in url:
        return PRICES
    raise AssertionError("unexpected url: " + url)


class BackendTest(unittest.TestCase):
    def test_epic_build_and_lookup(self):
        with mock.patch.object(main, "_http", side_effect=fake_http):
            r = asyncio.run(main.Plugin.rebuild_epic(main.Plugin, key="fake-key"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["count"], 1)
        data = main._read_json(main._db_path("epic_free"))
        self.assertEqual(data["items"][0]["appid"], "12345")
        self.assertEqual(data["items"][0]["count"], 1)

        out = asyncio.run(main.Plugin.lookup(main.Plugin, appid="12345", names='["Test Game"]'))
        self.assertTrue(out["ok"])
        self.assertTrue(out["epic"]["found"])
        self.assertEqual(out["epic"]["item"]["appid"], "12345")

    def test_epic_retry_on_timeout_and_progress(self):
        calls = {"n": 0}

        def flaky(url, method="GET", body=None, timeout=25):
            if "/giveaways/v1" in url:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise TimeoutError("The read operation timed out")
            return fake_http(url, method=method, body=body, timeout=timeout)

        with mock.patch.object(main, "_http", side_effect=flaky):
            r = asyncio.run(main.Plugin.rebuild_epic(main.Plugin, key="fake-key"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(calls["n"], 2, "首次超时后应自动重试")
        p = asyncio.run(main.Plugin.epic_progress(main.Plugin))
        self.assertFalse(p["running"])
        self.assertEqual(p["phase"], "done")

    def test_epic_resume_from_checkpoint(self):
        key_hash = __import__("hashlib").sha256(b"fake-key").hexdigest()[:16]
        main._write_json(main._db_path("epic_scan"), {
            "keyHash": key_hash, "offset": 50, "done": False,
            "giveaways": {GID: {"itadId": GID, "title": "Test Game",
                                "count": 1, "records": []}},
        })
        with mock.patch.object(main, "_http", side_effect=fake_http):
            r = asyncio.run(main.Plugin.rebuild_epic(main.Plugin, key="fake-key"))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["resumed"])
        self.assertEqual(r["scannedGiveaways"], 52)
        data = main._read_json(main._db_path("epic_free"))
        self.assertEqual(data["items"][0]["count"], 2)
        self.assertFalse(os.path.exists(main._db_path("epic_scan")))

    def test_price_build_and_lookup(self):
        main._write_json(main._db_path("owned"), {
            "updated": "2026-11-26", "count": 1,
            "items": [{"appid": "12345", "name": "Test Game", "installed": True}],
        })
        with mock.patch.object(main, "_http", side_effect=fake_http):
            r = asyncio.run(main.Plugin.rebuild_prices(main.Plugin, key="fake-key"))
        self.assertTrue(r["ok"], r)
        data = main._read_json(main._db_path("prices"))
        self.assertEqual(data["items"][0]["lowCNY"], 19.9)
        self.assertEqual(data["items"][0]["scope"], "steam")

    def test_title_match_no_false_positive(self):
        self.assertFalse(main._title_match(["Skul"], ["Skull and Bones"]))
        self.assertTrue(main._title_match(["Hades"], ["Hades"]))
        self.assertTrue(main._title_match(["The Witcher 3 Wild Hunt"], [
            "The Witcher 3 Wild Hunt Game of the Year Edition"
        ]))

    def test_panel_marks_current_price_above_low(self):
        data = {
            "ok": True,
            "price": {"found": True, "live": True, "item": {
                "lowCNY": 15.6, "curCNY": 78.0, "scope": "steam",
            }},
            "owned": {"found": True, "item": {"appid": "235210"}},
            "xgp": {"found": False},
            "epic": {"found": False},
        }
        html = main.build_panel_html(data, "235210")
        self.assertIn('<span class="sip-hot">当前 ¥78.00</span>', html)
        self.assertIn("高于史低", html)
        # 当前价等于史低时不应标红
        data["price"]["item"]["curCNY"] = 15.6
        self.assertNotIn("sip-hot", main.build_panel_html(data, "235210"))

    def test_plugin_identifier_is_consistent(self):
        self.assertEqual(main.DATA_DIR_NAME, "decky-GameInfo")
        with open(os.path.join(BASE, "plugin.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["name"], "decky-GameInfo")
        with open(os.path.join(BASE, "package.py"), encoding="utf-8") as f:
            self.assertIn('ROOT = "decky-GameInfo"', f.read())
        with open(os.path.join(BASE, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertIn("~/homebrew/plugins/decky-GameInfo/", readme)
        self.assertIn("~/homebrew/data/decky-GameInfo/", readme)

    def test_auto_update_slot_and_toggle(self):
        fri = datetime.datetime(2026, 12, 18, 12, 0)
        self.assertEqual(main._last_due_slot(datetime.datetime(2026, 12, 18, 10, 0)),
                         fri - datetime.timedelta(days=7))
        self.assertEqual(main._last_due_slot(datetime.datetime(2026, 12, 18, 13, 0)), fri)
        self.assertEqual(main._next_due_slot(datetime.datetime(2026, 12, 18, 10, 0)), fri)
        self.assertEqual(main._next_due_slot(datetime.datetime(2026, 12, 18, 13, 0)),
                         fri + datetime.timedelta(days=7))
        s = main._settings()
        s["autoUpdate"] = False
        s["lastAutoUpdate"] = ""
        main._save_settings(s)
        self.assertFalse(asyncio.run(main.Plugin.update_settings(main.Plugin))["autoUpdate"])
        self.assertFalse(main._auto_update_due())
        r = asyncio.run(main.Plugin.set_auto_update(main.Plugin, enabled=True))
        self.assertTrue(r["autoUpdate"])
        self.assertTrue(main._auto_update_due())
        s = main._settings()
        s["lastAutoUpdate"] = datetime.datetime.now().isoformat()
        main._save_settings(s)
        self.assertFalse(main._auto_update_due())

    def test_update_all_libraries(self):
        s = main._settings()
        s["lastAutoUpdate"] = ""
        main._save_settings(s)
        calls = []

        def fake(name):
            def run(*a, **kw):
                calls.append(name)
                return {"ok": True, "count": 1}
            return run

        with mock.patch.object(main, "_scan_steam_library", side_effect=fake("owned")), \
                mock.patch.object(main, "_refresh_xgp", side_effect=fake("xgp")), \
                mock.patch.object(main, "_refresh_epic", side_effect=fake("epic")):
            r = main._update_all_libraries(key="fake-key", auto=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(calls, ["owned", "xgp", "epic"])
        self.assertTrue(main._settings()["lastAutoUpdate"])
        p = asyncio.run(main.Plugin.update_progress(main.Plugin))
        self.assertFalse(p["running"])
        self.assertEqual(p["phase"], "done")

    def test_all_methods_loader_style(self):
        P = main.Plugin
        with mock.patch.object(main, "_http", side_effect=fake_http):
            for name in ("get_settings", "get_db_info", "update_settings", "set_auto_update",
                         "update_progress", "rebuild_owned", "rebuild_epic",
                         "epic_progress", "rebuild_prices", "rebuild_all", "lookup"):
                r = asyncio.run(getattr(P, name)(P))
                self.assertIsInstance(r, dict, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
