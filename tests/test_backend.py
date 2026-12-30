#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""后端离线测试：mock NerdZap / ITAD 响应，验证数据库生成与查询（不写入真实 Deck 数据目录）"""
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

NERDZAP_HTML = """<ol class="eh-list">
<li class="eh-year" data-year="2026"><h3>Epic free games 2026</h3></li>
<li class="eh-row" data-year="2026" data-t="test game" data-s="2026-12-24" data-slug="test-game">
  <span class="eh-date" title="24 Dec 2026 to 31 Dec 2026">24 Dec 2026</span>
  <span class="eh-thumb"><img src="https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/12345/header.jpg"></span>
  <span class="eh-main"><a class="eh-title" href="/free-games/epic/test-game/">Test Game</a>
  <button class="eh-trailer" data-trailer-appid="12345"></button></span>
</li>
<li class="eh-row" data-year="2026" data-t="test game" data-s="2026-01-02" data-slug="test-game">
  <span class="eh-date" title="2 Jan 2026 to 9 Jan 2026">2 Jan 2026</span>
  <span class="eh-thumb"><img src="https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/12345/header.jpg"></span>
  <span class="eh-main"><a class="eh-title" href="/free-games/epic/test-game/">Test Game</a>
  <button class="eh-trailer" data-trailer-appid="12345"></button></span>
</li>
<li class="eh-row" data-year="2026" data-t="no steam page" data-s="2026-01-01" data-slug="no-steam-page">
  <span class="eh-date" title="1 Jan 2026">1 Jan 2026</span>
  <span class="eh-main"><a class="eh-title" href="/free-games/epic/no-steam-page/">No Steam Page</a></span>
</li>
</ol>"""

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


def fake_http(url, method="GET", body=None, timeout=25, accept="application/json"):
    if "nerdzap.com/free-games/epic/history" in url:
        return NERDZAP_HTML
    if "/lookup/id/shop/61/v1" in url:
        return {"app/12345": GID}
    if "/games/prices/v3" in url:
        return PRICES
    raise AssertionError("unexpected url: " + url)


class BackendTest(unittest.TestCase):
    def test_epic_builtin_db_fallback(self):
        """无用户数据时回退内置 NerdZap 数据库，新用户装完即可判定 Epic 免费"""
        try:
            os.remove(main._db_path("epic_free"))
        except OSError:
            pass
        builtin = main._read_json(os.path.join(BASE, "db", "epic_free.json"))
        self.assertIsNotNone(builtin)
        self.assertIn("NerdZap", str(builtin.get("source")))
        self.assertGreater(builtin.get("count", 0), 100)
        self.assertGreater(builtin.get("nameOnly", 0), 0)
        out = asyncio.run(main.Plugin.lookup(main.Plugin, appid="7800"))
        self.assertTrue(out["ok"])
        self.assertTrue(out["epic"]["found"])
        self.assertEqual(out["dbUpdated"]["epic"], builtin["updated"])

    def test_epic_build_and_lookup(self):
        with mock.patch.object(main, "_http", side_effect=fake_http):
            r = asyncio.run(main.Plugin.rebuild_epic(main.Plugin))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["count"], 2, "有 appid 与仅名称各 1 条")
        self.assertEqual(r["nameOnly"], 1)
        self.assertEqual(r["scannedGiveaways"], 3)
        data = main._read_json(main._db_path("epic_free"))
        self.assertEqual(data["source"], "NerdZap Epic giveaway history")
        self.assertEqual(data["items"][0]["appid"], "12345")
        self.assertEqual(data["items"][0]["count"], 2)
        rec = data["items"][0]["records"][0]
        self.assertEqual(rec["publish"], "2026-12-24")
        self.assertEqual(rec["expiry"], "2026-12-31")
        self.assertIn("nerdzap.com/free-games/epic/test-game/", rec["url"])

        out = asyncio.run(main.Plugin.lookup(main.Plugin, appid="12345", names='["Test Game"]'))
        self.assertTrue(out["ok"])
        self.assertTrue(out["epic"]["found"])
        self.assertEqual(out["epic"]["item"]["appid"], "12345")

    def test_epic_name_only_fuzzy_match_and_appid_priority(self):
        with mock.patch.object(main, "_http", side_effect=fake_http):
            asyncio.run(main.Plugin.rebuild_epic(main.Plugin))
        # 有 appid 时优先按 appid 命中，即使名称能匹配到另一条仅名称记录
        out = asyncio.run(main.Plugin.lookup(
            main.Plugin, appid="12345", names='["No Steam Page"]'
        ))
        self.assertEqual(out["epic"]["match"], "appid")
        self.assertEqual(out["epic"]["item"]["appid"], "12345")

        # 无 appid 命中时按名称模糊匹配仅名称条目
        out = asyncio.run(main.Plugin.lookup(
            main.Plugin, appid="99999", names='["No Steam Page Deluxe"]'
        ))
        self.assertTrue(out["epic"]["found"])
        self.assertEqual(out["epic"]["match"], "name")
        self.assertEqual(out["epic"]["item"]["title"], "No Steam Page")
        self.assertNotIn("appid", out["epic"]["item"])
        panel = main.build_panel_html(out, "99999")
        self.assertIn("曾免费 1 次", panel)

    def test_epic_retry_on_timeout_and_progress(self):
        calls = {"n": 0}

        def flaky(url, method="GET", body=None, timeout=25, accept="application/json"):
            if "nerdzap.com/free-games/epic/history" in url:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise TimeoutError("The read operation timed out")
            return fake_http(url, method=method, body=body, timeout=timeout, accept=accept)

        with mock.patch.object(main, "_http", side_effect=flaky):
            r = asyncio.run(main.Plugin.rebuild_epic(main.Plugin))
        self.assertTrue(r["ok"], r)
        self.assertEqual(calls["n"], 2, "首次超时后应自动重试")
        p = asyncio.run(main.Plugin.epic_progress(main.Plugin))
        self.assertFalse(p["running"])
        self.assertEqual(p["phase"], "done")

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
        self.assertFalse(main._title_match(["Hades"], ["Hades II"]))
        self.assertTrue(main._title_match(["Hades"], ["Hades"]))
        self.assertTrue(main._title_match(["The Witcher 3 Wild Hunt"], [
            "The Witcher 3 Wild Hunt Game of the Year Edition"
        ]))
        # 版本/罗马数字轻微差异也应模糊命中
        self.assertTrue(main._title_match(
            ["Sid Meier's Civilization VI Platinum Edition"],
            ["Sid Meier's Civilization 6: Platinum Edition"]
        ))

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
