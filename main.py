# -*- coding: utf-8 -*-
"""decky-GameInfo · Steam 游戏速查面板后端

设计原则：
1. 商店页面板由本文件内联的 CDP 注入器直接写入独立 CEF 页面；只读取 appid
   与少量标题节点，不在商店页抓取价格、DRM、DLC 等多余 DOM。
2. 史低按当前 appid 实时查询 ITAD（15 分钟缓存）；游戏库 / XGP / Epic 免费
   记录使用内置库判定，避免打开一个游戏页就扫描整库。
3. Decky legacy loader 会把「类」当 self 传入，因此所有供前端调用的方法
   均为 async @staticmethod，内部调用统一 Plugin._xxx()。
4. Decky 的 PyInstaller 内嵌 certifi 路径不可靠，HTTPS 一律显式使用系统 CA。
5. 仅使用 Python 标准库；注入器代码内联在本文件，因为 Decky 安装目录不允许
   新增文件，只能覆盖已有文件。
"""

import asyncio
import datetime
import glob
import hashlib
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import base64
import socket
import struct
import threading

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
PACKAGE_DB_DIR = os.path.join(PLUGIN_DIR, "db")
DATA_DIR_NAME = "decky-GameInfo"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _home():
    h = os.path.expanduser("~")
    if not h or h == "~" or not os.path.isdir(h):
        return "/home/deck"
    return h


def _data_dir():
    """可写数据目录：优先 Decky data 目录，不可写时回退到用户目录（升级插件不丢数据）"""
    home = _home()
    candidates = [
        os.path.join(home, "homebrew", "data", DATA_DIR_NAME),
        os.path.join(home, ".homebrew", "data", DATA_DIR_NAME),
        os.path.join(home, ".local", "share", DATA_DIR_NAME),
    ]
    for p in candidates:
        try:
            os.makedirs(p, exist_ok=True)
            probe = os.path.join(p, ".write_test")
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
            return p
        except Exception:
            continue
    return os.path.join(PLUGIN_DIR, "db")


def _db_path(name):
    return os.path.join(_data_dir(), "db", name + ".json")


def _today():
    return datetime.date.today().isoformat()


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, obj):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _ssl_context():
    """显式系统 CA，绕开 Decky PyInstaller 内嵌 certifi 路径失效问题"""
    candidates = [
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/pki/tls/certs/ca-bundle.crt",
        "/etc/ssl/cert.pem",
    ]
    for p in candidates:
        try:
            if os.path.isfile(p) and os.access(p, os.R_OK):
                return ssl.create_default_context(cafile=p)
        except Exception:
            pass
    try:
        return ssl.create_default_context()
    except Exception:
        return None


def _http(url, method="GET", body=None, timeout=25):
    data = None
    headers = {
        "User-Agent": "SteamInfoPanelDecky/2.0 (+Steam Deck)",
        "Accept": "application/json",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = _ssl_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        raw = resp.read().decode("utf-8", "replace")
    if not raw.strip():
        return None
    try:
        return json.loads(raw)
    except Exception:
        return raw


def _http_retry(url, method="GET", body=None, timeout=15, attempts=3):
    """带重试的 ITAD 请求：单次超时/429/5xx 不再让整次库更新直接失败。"""
    last = None
    for i in range(max(1, attempts)):
        try:
            return _http(url, method=method, body=body, timeout=timeout)
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (408, 425, 429, 500, 502, 503, 504):
                raise
        except Exception as e:
            last = e
        if i < attempts - 1:
            time.sleep(0.6 * (2 ** i))
    raise last


# Epic 扫描进度：供前端在长时间更新时轮询显示，避免"看起来卡死"
_EPIC_PROGRESS = {
    "running": False, "phase": "", "scanned": 0, "epic": 0,
    "mapped": 0, "skippedPages": 0, "skippedChunks": 0,
    "resumed": False, "error": "", "updated": "",
}


def _epic_progress(**changes):
    _EPIC_PROGRESS.update(changes)
    return dict(_EPIC_PROGRESS)


def _norm_title(s):
    """名称规范化：大小写 / 商标符号 / 标点 / 空白统一"""
    if not s:
        return ""
    s = str(s).lower()
    s = re.sub(r"[®™©]", " ", s)
    s = re.sub(r"[^\w\u4e00-\u9fff]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def _title_match(names, candidates):
    """模糊判定：相等，或长度接近的一方包含另一方（短词不参与，避免 Skul→Skull 误报）"""
    for n in names or []:
        a = _norm_title(n)
        if not a:
            continue
        for c in candidates or []:
            b = _norm_title(c)
            if not b:
                continue
            if a == b:
                return True
            short, long = (a, b) if len(a) <= len(b) else (b, a)
            if len(short) >= 8 and len(short) / float(len(long)) >= 0.45 and short in long:
                return True
    return False


def _parse_names_arg(names):
    if isinstance(names, (list, tuple)):
        return [str(x) for x in names if x]
    if not names:
        return []
    if isinstance(names, str):
        try:
            o = json.loads(names)
            if isinstance(o, list):
                return [str(x) for x in o if x]
        except Exception:
            pass
        return [names] if names.strip() else []
    return [str(names)]


# ---------------------------------------------------------------------------
# 设置
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS = {
    "itadKey": "",
    "steamPath": "",
    "autoUpdate": True,
    "lastAutoUpdate": "",
}


def _settings():
    s = _read_json(os.path.join(_data_dir(), "settings.json"), {})
    out = dict(DEFAULT_SETTINGS)
    if isinstance(s, dict):
        for k in DEFAULT_SETTINGS:
            if k in s:
                out[k] = s[k]
    return out


def _save_settings(s):
    _write_json(os.path.join(_data_dir(), "settings.json"), s)


# ---------------------------------------------------------------------------
# 自动更新调度：每周五 12:00（本地时间）更新 Steam 游戏库 / XGP / Epic
# ---------------------------------------------------------------------------

_UPDATE_SLOT_WEEKDAY = 4  # datetime.weekday(): Mon=0 ... Fri=4


def _last_due_slot(now=None):
    """返回当前时刻之前最近一个「周五 12:00」；未到本周五时回退到上周五。"""
    now = now or datetime.datetime.now()
    slot = now.replace(hour=12, minute=0, second=0, microsecond=0)
    slot -= datetime.timedelta(days=(slot.weekday() - _UPDATE_SLOT_WEEKDAY) % 7)
    if slot > now:
        slot -= datetime.timedelta(days=7)
    return slot


def _next_due_slot(now=None):
    """返回下一次将要执行的周五 12:00。"""
    now = now or datetime.datetime.now()
    slot = now.replace(hour=12, minute=0, second=0, microsecond=0)
    slot += datetime.timedelta(days=(_UPDATE_SLOT_WEEKDAY - slot.weekday()) % 7)
    if slot <= now:
        slot += datetime.timedelta(days=7)
    return slot


def _auto_update_due():
    """是否该跑本周自动更新：开关打开、且上次成功时间早于最近一个周五 12:00。"""
    s = _settings()
    if not s.get("autoUpdate"):
        return False
    slot = _last_due_slot()
    last_raw = s.get("lastAutoUpdate")
    if last_raw:
        try:
            last = datetime.datetime.fromisoformat(str(last_raw))
            if last >= slot:
                return False
        except Exception:
            pass
    return True


_UPDATE_PROGRESS = {
    "running": False, "phase": "", "results": {}, "error": "", "auto": False,
}
_UPDATE_BUSY = threading.Lock()


def _set_update_progress(**changes):
    _UPDATE_PROGRESS.update(changes)
    return dict(_UPDATE_PROGRESS)


def _update_all_libraries(key="", auto=False):
    """顺序更新 Steam 游戏库 / XGP / Epic；单库失败不影响其余库。"""
    if not _UPDATE_BUSY.acquire(blocking=False):
        return {"ok": False, "error": "已有更新任务正在运行", "running": True}
    results = {}
    try:
        k = str(key or _settings().get("itadKey") or "").strip()
        _set_update_progress(running=True, phase="start", results={}, error="", auto=auto)
        for name, fn in (
            ("owned", _scan_steam_library),
            ("xgp", _refresh_xgp),
            ("epic", lambda: _refresh_epic(k)),
        ):
            _set_update_progress(phase=name)
            try:
                results[name] = fn()
            except Exception as e:
                results[name] = {"ok": False, "error": str(e)}
            _set_update_progress(results=dict(results))
        ok = all(bool((r or {}).get("ok")) for r in results.values())
        if auto and ok:
            s = _settings()
            s["lastAutoUpdate"] = datetime.datetime.now().isoformat()
            _save_settings(s)
        if not ok:
            failed = [n for n, r in results.items() if not (r or {}).get("ok")]
            _set_update_progress(error="更新失败：" + ",".join(failed))
        _set_update_progress(phase="done", results=dict(results))
        return {"ok": ok, "results": results, "auto": auto}
    except Exception as e:
        _set_update_progress(error=str(e), phase="error")
        return {"ok": False, "error": str(e)}
    finally:
        _UPDATE_PROGRESS["running"] = False
        _UPDATE_BUSY.release()


_auto_scheduler = None


def _auto_scheduler_loop():
    while True:
        try:
            if _auto_update_due():
                _update_all_libraries(auto=True)
        except Exception:
            pass
        time.sleep(300)


def _start_auto_scheduler():
    global _auto_scheduler
    if _auto_scheduler and _auto_scheduler.is_alive():
        return _auto_scheduler
    _auto_scheduler = threading.Thread(
        target=_auto_scheduler_loop, name="decky-gameinfo-autoupdate", daemon=True
    )
    _auto_scheduler.start()
    return _auto_scheduler


# ---------------------------------------------------------------------------
# 1. Steam 本地库
# ---------------------------------------------------------------------------

def _find_steam_roots():
    custom = (_settings().get("steamPath") or "").strip()
    home = _home()
    roots = [custom] if custom else []
    roots += [
        os.path.join(home, ".local", "share", "Steam"),
        os.path.join(home, ".steam", "steam"),
        os.path.join(home, "Games", "Steam"),
        "/home/deck/.local/share/Steam",
        "/home/deck/.steam/steam",
    ]
    found = []
    for r in roots:
        if r and os.path.isdir(r) and r not in found:
            found.append(r)
    return found


def _vdf_pairs(text):
    """通用 KeyValues 字符串对提取：'key' 'value'"""
    return re.findall(r'"([^"\\]+)"\s+"([^"\\]*)"', text or "")


def _collect_localconfig_appids(path):
    """读取 localconfig.vdf 中 apps 节点下的全部 appid（包含未安装的游戏）"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception:
        return set()

    ids = set()
    depth = 0
    in_apps = False
    apps_depth = 0
    for line in lines:
        stripped = line.strip()
        if not in_apps:
            if re.match(r'^"apps"\s*$', stripped):
                in_apps = True
                apps_depth = depth
            depth += stripped.count("{") - stripped.count("}")
            continue

        m = re.match(r'^"(\d+)"\s*$', stripped)
        if m and depth == apps_depth + 1:
            ids.add(m.group(1))
        depth += stripped.count("{") - stripped.count("}")
        if depth <= apps_depth and stripped.startswith("}"):
            in_apps = False
    return ids


def _collect_librarycache_appids(config_dir):
    """读取 librarycache/*.json 的文件名 appid（家庭库/共享库接触过的游戏）"""
    ids = set()
    for path in glob.glob(os.path.join(config_dir, "librarycache", "*.json")):
        name = os.path.basename(path)[:-5]
        if name.isdigit() and int(name) > 10:
            ids.add(name)
    return ids


UI_LIBRARY_ENGINE = "steam-ui-v2"


def _collect_steam_ui_library():
    """从 Steam 客户端自己的库（Decky 前端 appStore）读取游戏清单。

    app_type=1 是「游戏」，排除带 optional_parent_app_id 的附属条目（如
    tModLoader、银月堡），与 Steam 库页面「游戏」计数一致。
    """
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(CDP_LIST_URL, timeout=3) as r:
            targets = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None

    target = None
    for t in targets:
        if (t.get("type") == "page"
                and "steamloopback.host" in str(t.get("url") or "")):
            target = t
            break
    if not target:
        return None

    expr = ("(function(){try{var m=window.appStore&&window.appStore.m_mapApps;"
            "if(!m||typeof m.keys!=='function')return '[]';var out=[];"
            "Array.from(m.keys()).forEach(function(k){var a=m.get(k);"
            "if(a&&a.app_type===1&&!a.optional_parent_app_id){"
            "out.push({id:String(k),name:a.display_name||''});}});"
            "return JSON.stringify(out);}catch(e){return '[]'}})()")
    client = CDPClient(timeout=12)
    try:
        client.connect(target)
        raw = client.evaluate(expr)
    except Exception:
        return None
    finally:
        client.close()

    if not isinstance(raw, str):
        return None
    try:
        arr = json.loads(raw)
    except Exception:
        return None
    if not isinstance(arr, list) or not arr:
        return None

    out = {}
    for rec in arr:
        appid = str((rec or {}).get("id") or "")
        if not appid.isdigit():
            continue
        out[appid] = {
            "appid": appid,
            "name": str((rec or {}).get("name") or ""),
            "installed": False,
            "source": "steam_ui",
        }
    return out or None


def _collect_dynamicstore_owned():
    """从已登录的商店会话读取 Steam 服务器判定的拥有列表（区分本人/家庭库）"""
    try:
        target = CDPClient.find_store_target()
        if not target:
            return None
        expr = ("(function(){try{var x=new XMLHttpRequest();"
                "x.open('GET','https://store.steampowered.com/dynamicstore/userdata/',false);"
                "x.send(null);if(x.status!==200)return '[]';"
                "var d=JSON.parse(x.responseText);"
                "return JSON.stringify(d.rgOwnedApps||[]);}catch(e){return '[]'}})()")
        client = CDPClient(timeout=12)
        try:
            client.connect(target)
            raw = client.evaluate(expr)
        finally:
            client.close()
        ids = json.loads(raw) if isinstance(raw, str) else []
        return set(str(x) for x in ids) if isinstance(ids, list) else set()
    except Exception:
        return None


def _scan_steam_library():
    """扫描本机 Steam：已安装游戏（appmanifest）+ 账号拥有游戏（localconfig）"""
    roots = _find_steam_roots()
    if not roots:
        return {
            "ok": False,
            "error": "未找到 Steam 安装目录，请在设置中指定 Steam 路径（如 /home/deck/.local/share/Steam）",
        }

    items = {}
    errors = []

    # 已安装游戏：名称来自 appmanifest
    for root in roots:
        for manifest in glob.glob(os.path.join(root, "steamapps", "appmanifest_*.acf")):
            try:
                with open(manifest, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            except Exception:
                continue
            kv = dict(_vdf_pairs(txt))
            appid = kv.get("appid", "")
            if not appid.isdigit():
                m = re.search(r'"appid"\s+"(\d+)"', txt)
                if not m:
                    continue
                appid = m.group(1)
            name = kv.get("name", "") or ""
            items[appid] = {"appid": appid, "name": name, "installed": True}

    # 账号拥有的全部游戏（含未安装）：从 localconfig.vdf
    for root in roots:
        userdata = os.path.join(root, "userdata")
        for cfg in glob.glob(os.path.join(userdata, "*", "config", "localconfig.vdf")):
            for appid in _collect_localconfig_appids(cfg):
                if appid not in items:
                    items[appid] = {"appid": appid, "name": "", "installed": False, "source": "owned"}

    # 家庭库 / 共享库游戏：Steam 为每个接触过的库游戏缓存详情到 librarycache/*.json。
    # 家庭库里玩过的游戏不会写进本账号 localconfig，但会留下缓存，并入后即可判定为「已在库」。
    family_count = 0
    for root in roots:
        userdata = os.path.join(root, "userdata")
        for cfg_dir in glob.glob(os.path.join(userdata, "*", "config")):
            for appid in _collect_librarycache_appids(cfg_dir):
                if appid not in items:
                    items[appid] = {"appid": appid, "name": "", "installed": False, "source": "family"}
                    family_count += 1

    # Steam 客户端库（Decky 前端 appStore）是「库 - 游戏」页面的权威来源。
    # 之前的 localconfig + librarycache 只能读到 455 条，缺少大量只在客户端
    # 库中登记、但未写进本地配置的家庭库/已购游戏；这里以客户端库为准。
    engine = "local-cache"
    ui_items = _collect_steam_ui_library()
    if ui_items:
        owned_ids = _collect_dynamicstore_owned() or set()
        installed_ids = set(k for k, v in items.items() if v.get("installed"))
        merged = {}
        for appid, rec in ui_items.items():
            it = dict(rec)
            it["installed"] = appid in installed_ids
            it["source"] = "owned" if (not owned_ids or appid in owned_ids) else "family"
            merged[appid] = it
        items = merged
        family_count = sum(1 for v in items.values() if v.get("source") == "family")
        engine = UI_LIBRARY_ENGINE

    if not items:
        return {
            "ok": False,
            "error": "Steam 目录存在但未读取到游戏清单（libraryfolders / localconfig 为空）",
        }

    out = {
        "updated": _today(),
        "scannedAt": time.time(),
        "engine": engine,
        "source": ("Steam client library (appStore)" if engine == UI_LIBRARY_ENGINE
                   else "local Steam library + family/shared librarycache"),
        "count": len(items),
        "familyCount": family_count,
        "items": sorted(items.values(), key=lambda x: int(x["appid"]) if x["appid"].isdigit() else 0),
    }
    if errors:
        out["errors"] = errors[:5]
    _write_json(_db_path("owned"), out)
    return {"ok": True, "count": out["count"], "updated": out["updated"], "roots": roots}


# ---------------------------------------------------------------------------
# 2. XGP 目录
# ---------------------------------------------------------------------------

XGP_SIGL = "f6f1f99f-9b49-4ccd-b3bf-4d9767a77f5e"


def _load_xgp():
    """优先可写数据目录，其次插件内置目录"""
    for p in (_db_path("xgp"), os.path.join(PACKAGE_DB_DIR, "xgp.json")):
        data = _read_json(p)
        if isinstance(data, dict) and data.get("items"):
            return data
    return {"updated": "", "count": 0, "items": []}


def _refresh_xgp():
    j = _http(
        "https://catalog.gamepass.com/sigls/v2?id=%s&market=US&language=en-us" % XGP_SIGL,
        timeout=30,
    )
    ids = []
    if isinstance(j, list):
        for e in j:
            if isinstance(e, dict) and e.get("id"):
                ids.append(e["id"])
    if not ids:
        raise RuntimeError("Game Pass 目录接口未返回产品 ID")

    items = []
    for i in range(0, len(ids), 20):
        chunk = ids[i:i + 20]
        try:
            r = _http(
                "https://displaycatalog.mp.microsoft.com/v7.0/products?bigIds="
                + ",".join(chunk)
                + "&market=US&languages=en-us&fieldsTemplate=StoreSDK",
                timeout=35,
            )
            for p in (r or {}).get("Products", []) or []:
                lp = (p.get("LocalizedProperties") or [{}])[0] or {}
                if lp.get("ProductTitle"):
                    items.append({"id": p.get("ProductId", ""), "title": lp["ProductTitle"]})
        except Exception:
            pass  # 某批失败不影响其余目录
        time.sleep(0.2)

    if not items:
        raise RuntimeError("未能获取 Game Pass 目录名称")

    # 与现有库合并去重：在线批次偶发失败时不会把目录条数越更越少
    previous = _load_xgp().get("items") or []
    merged = {}
    for it in previous + items:
        key = _norm_title(it.get("title", "")) or str(it.get("id", ""))
        if key:
            merged[key] = it
    items = sorted(merged.values(), key=lambda x: str(x.get("title", "")).lower())

    out = {
        "updated": _today(),
        "source": "catalog.gamepass.com + displaycatalog",
        "count": len(items),
        "items": items,
    }
    _write_json(_db_path("xgp"), out)
    return {"ok": True, "count": out["count"], "updated": out["updated"]}


# ---------------------------------------------------------------------------
# 3. Epic 免费记录（ITAD Giveaways）
# ---------------------------------------------------------------------------

def _is_epic_giveaway(g):
    if not isinstance(g, dict):
        return False
    shop = g.get("shop") or {}
    if str(shop.get("id", "")) == "16":
        return True
    if re.search(r"epic", str(shop.get("name", "")), re.I):
        return True
    if re.search(r"epic", str(g.get("title", "")), re.I):
        return True
    return False


def _appid_from_shop_ids(values):
    for v in values or []:
        m = re.match(r"^app/(\d+)$", str(v))
        if m:
            return m.group(1)
    return None


def _chunked(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _refresh_epic(key):
    """全量拉取 ITAD 赠送列表 → 过滤 Epic → 批量映射 Steam appid → 生成本地库。

    ITAD 单次最多返回 50 条，全量约 50 页、耗时 2~3 分钟；加入分页重试与
    断点续传，任何一页偶发超时都不会让整次更新白跑。
    """
    if not key:
        raise RuntimeError("未配置 ITAD API key（在插件设置中填写，免费申请：isthereanydeal.com/apps/my）")

    base = "https://api.isthereanydeal.com"
    state_path = _db_path("epic_scan")
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    state = _read_json(state_path, None) or {}
    resumed = bool(state.get("keyHash") == key_hash and not state.get("done"))
    giveaways = {}
    if resumed:
        for gid, rec in (state.get("giveaways") or {}).items():
            if isinstance(rec, dict) and rec.get("itadId"):
                giveaways[gid] = rec
    offset = int(state.get("offset") or 0) if resumed else 0
    page_limit = 50
    scanned = offset
    skipped_pages = 0
    skipped_chunks = 0
    _epic_progress(phase="scan", scanned=scanned, epic=len(giveaways),
                   skippedPages=0, skippedChunks=0, resumed=resumed, error="")

    def save_state(done=False):
        _write_json(state_path, {
            "keyHash": key_hash, "offset": offset, "done": done,
            "scanned": scanned, "giveaways": giveaways,
            "updated": _today(),
        })

    while offset < 20000:
        url = (
            base + "/giveaways/v1?key=" + urllib.parse.quote(key)
            + "&offset=%d&limit=%d&expired=true&sort=-publish" % (offset, page_limit)
        )
        try:
            batch = _http_retry(url, timeout=15, attempts=3)
        except Exception as e:
            save_state(False)
            raise RuntimeError(
                "扫描第 %d 页失败（进度已保存，再点一次「更新 Epic」可续传）：%s"
                % (scanned // page_limit + 1, e)
            )
        if not isinstance(batch, list) or not batch:
            break
        for g in batch:
            if not _is_epic_giveaway(g):
                continue
            for game in g.get("games") or []:
                gid = game.get("id")
                if not gid:
                    continue
                rec = giveaways.setdefault(gid, {
                    "itadId": gid,
                    "title": game.get("title", ""),
                    "count": 0,
                    "records": [],
                })
                rec["count"] += 1
                rec["records"].append({
                    "title": g.get("title", ""),
                    "publish": g.get("publish"),
                    "expiry": g.get("expiry"),
                    "url": g.get("details") or g.get("url"),
                })
        offset += len(batch)
        scanned = offset
        save_state(False)
        _epic_progress(scanned=scanned, epic=len(giveaways))
        if len(batch) < page_limit:
            break
        time.sleep(0.05)

    if not giveaways:
        raise RuntimeError("ITAD 未返回 Epic 赠送记录（检查 key 是否有效）")

    _epic_progress(phase="map", mapped=0)
    gids = list(giveaways.keys())
    by_appid = {}
    mapped = 0
    lookup_url = base + "/lookup/shop/61/id/v1?key=" + urllib.parse.quote(key)
    for chunk in _chunked(gids, 200):
        try:
            r = _http_retry(lookup_url, method="POST", body=chunk, timeout=20, attempts=3)
        except Exception:
            skipped_chunks += 1
            _epic_progress(skippedChunks=skipped_chunks)
            continue
        if not isinstance(r, dict):
            skipped_chunks += 1
            continue
        for gid, shop_ids in r.items():
            appid = _appid_from_shop_ids(shop_ids)
            if not appid:
                continue
            rec = giveaways.get(gid)
            if not rec:
                continue
            rec = dict(rec)
            rec["appid"] = appid
            rec["records"] = rec["records"][-20:]
            entry = by_appid.setdefault(appid, {
                "appid": appid,
                "title": rec["title"],
                "count": 0,
                "records": [],
            })
            entry["count"] += rec["count"]
            entry["records"].extend(rec["records"])
            mapped += 1
        _epic_progress(mapped=mapped)
        time.sleep(0.05)

    items = []
    for appid, entry in by_appid.items():
        entry["records"] = sorted(
            entry["records"],
            key=lambda x: str(x.get("publish") or ""),
            reverse=True,
        )[:20]
        items.append(entry)
    items.sort(key=lambda x: int(x["appid"]))

    out = {
        "updated": _today(),
        "source": "ITAD giveaways (Epic)",
        "count": len(items),
        "items": items,
    }
    _write_json(_db_path("epic_free"), out)
    # 全量完成才清除续传点；key 变更时下次自动从头扫描
    try:
        os.remove(state_path)
    except OSError:
        pass
    _epic_progress(phase="done", scanned=scanned, epic=len(giveaways), mapped=mapped,
                   skippedPages=skipped_pages, skippedChunks=skipped_chunks,
                   updated=out["updated"], error="")
    return {
        "ok": True,
        "count": out["count"],
        "mapped": mapped,
        "scannedGiveaways": scanned,
        "resumed": resumed,
        "skippedChunks": skipped_chunks,
        "updated": out["updated"],
    }


# ---------------------------------------------------------------------------
# 4. 史低价格（ITAD CN / Steam shop 61）
# ---------------------------------------------------------------------------

def _refresh_prices(key, appids=None):
    if not key:
        raise RuntimeError("未配置 ITAD API key（在插件设置中填写）")

    owned = _read_json(_db_path("owned"), None)
    owned_names = {}
    if owned and owned.get("items"):
        owned_names = {
            str(it.get("appid", "")): (it.get("name") or "")
            for it in owned["items"]
        }
    if not appids:
        if not owned_names:
            raise RuntimeError("Steam 游戏库为空，请先重建游戏库")
        appids = list(owned_names.keys())
    appids = list(dict.fromkeys(str(a) for a in appids if str(a).isdigit()))
    if not appids:
        raise RuntimeError("没有可查询的 appid")

    base = "https://api.isthereanydeal.com"
    gid_by_app = {}
    for chunk in _chunked(["app/" + a for a in appids], 200):
        try:
            r = _http(
                base + "/lookup/id/shop/61/v1?key=" + urllib.parse.quote(key),
                method="POST",
                body=chunk,
                timeout=40,
            )
        except Exception:
            continue
        if isinstance(r, dict):
            for shop_id, gid in r.items():
                if gid and shop_id.startswith("app/"):
                    gid_by_app[shop_id[4:]] = gid
        time.sleep(0.15)

    if not gid_by_app:
        raise RuntimeError("ITAD 未能把 Steam appid 映射到游戏条目")

    by_appid = {}
    gids = list(dict.fromkeys(gid_by_app.values()))
    for chunk in _chunked(gids, 200):
        try:
            r = _http(
                base + "/games/prices/v3?key=" + urllib.parse.quote(key)
                + "&country=CN&shops=61",
                method="POST",
                body=chunk,
                timeout=45,
            )
        except Exception:
            continue
        if isinstance(r, list):
            pairs = [(x.get("id"), x) for x in r if isinstance(x, dict)]
        elif isinstance(r, dict):
            pairs = list(r.items())
        else:
            continue
        for gid, rec in pairs:
            if not isinstance(rec, dict) or not gid:
                continue
            deal = None
            for d in rec.get("deals") or []:
                if str((d.get("shop") or {}).get("id", "")) == "61":
                    deal = d
                    break

            def amount(p):
                if isinstance(p, dict) and p.get("amount") is not None:
                    try:
                        return float(p["amount"])
                    except Exception:
                        return None
                return None

            steam_low = amount((deal or {}).get("storeLow"))
            all_low = None
            hl = rec.get("historyLow") or {}
            if isinstance(hl, dict):
                all_low = amount(hl.get("all"))
            low = steam_low if steam_low is not None else all_low
            if low is None:
                continue

            for appid, g in gid_by_app.items():
                if g != gid:
                    continue
                by_appid[appid] = {
                    "appid": appid,
                    "title": owned_names.get(appid, ""),
                    "itadTitle": owned_names.get(appid, ""),
                    "lowCNY": low,
                    "scope": "steam" if steam_low is not None else "all",
                    "curCNY": amount((deal or {}).get("price")),
                    "regularCNY": amount((deal or {}).get("regular")),
                    "discount": (deal or {}).get("cut"),
                    "allLowCNY": all_low,
                }
        time.sleep(0.15)

    if not by_appid:
        raise RuntimeError("ITAD 未返回价格数据（key 权限不足或游戏无国区价格）")

    out = {
        "updated": _today(),
        "source": "ITAD prices/v3 country=CN shop=61",
        "count": len(by_appid),
        "items": [by_appid[a] for a in sorted(by_appid, key=lambda x: int(x))],
    }
    _write_json(_db_path("prices"), out)
    return {"ok": True, "count": out["count"], "updated": out["updated"]}


# ---------------------------------------------------------------------------
# 按需实时查询史低：只查当前打开的这一个游戏，不扫描整个游戏库
# ---------------------------------------------------------------------------

_LIVE_CACHE = {}        # appid -> (timestamp, item)
_LIVE_TTL = 900          # 缓存 15 分钟，避免同一页面重复请求
_LIVE_KEY = ""           # 记录缓存所属 key，key 变更时清空


def _live_lowest(rec):
    """从 ITAD prices/v3 的单条记录中解析国区史低"""
    if not isinstance(rec, dict):
        return None
    deal = None
    for d in rec.get("deals") or []:
        if str((d.get("shop") or {}).get("id", "")) == "61":
            deal = d
            break

    def amount(p):
        if isinstance(p, dict) and p.get("amount") is not None:
            try:
                return float(p["amount"])
            except Exception:
                return None
        return None

    steam_low = amount((deal or {}).get("storeLow"))
    all_low = None
    hl = rec.get("historyLow") or {}
    if isinstance(hl, dict):
        all_low = amount(hl.get("all"))
    low = steam_low if steam_low is not None else all_low
    if low is None:
        return None
    return {
        "lowCNY": low,
        "scope": "steam" if steam_low is not None else "all",
        "curCNY": amount((deal or {}).get("price")),
        "regularCNY": amount((deal or {}).get("regular")),
        "discount": (deal or {}).get("cut"),
        "allLowCNY": all_low,
    }


def _live_price(appid, key, ttl=_LIVE_TTL):
    """即时查询单个 Steam appid 的国区史低（ITAD lookup + prices/v3），带短期缓存。"""
    appid = str(appid or "").strip()
    if not appid.isdigit() or not key:
        return None
    global _LIVE_CACHE, _LIVE_KEY
    if _LIVE_KEY != key:
        _LIVE_CACHE = {}
        _LIVE_KEY = key
    now = time.time()
    hit = _LIVE_CACHE.get(appid)
    if hit and now - hit[0] < ttl:
        return hit[1]

    base = "https://api.isthereanydeal.com"
    qkey = urllib.parse.quote(key)
    try:
        mapped = _http(base + "/lookup/id/shop/61/v1?key=" + qkey,
                       method="POST", body=["app/" + appid], timeout=15)
    except Exception:
        return None
    gid = None
    if isinstance(mapped, dict):
        for shop_id, g in mapped.items():
            if str(shop_id) == "app/" + appid and g:
                gid = g
                break
    if not gid:
        return None

    try:
        recs = _http(base + "/games/prices/v3?key=" + qkey
                     + "&country=CN&shops=61", method="POST", body=[gid], timeout=15)
    except Exception:
        return None
    if isinstance(recs, list) and recs:
        rec = recs[0]
    elif isinstance(recs, dict):
        rec = recs.get(gid)
    else:
        rec = None
    parsed = _live_lowest(rec)
    if not parsed:
        return None

    item = dict(parsed)
    item["appid"] = appid
    _LIVE_CACHE[appid] = (now, item)
    return item


# ---------------------------------------------------------------------------
# 查询：只按 appid + 名称，在内置库中判定
# ---------------------------------------------------------------------------

def _find_in_db(data, appid, names, name_keys):
    if not data or not data.get("items"):
        return None, "empty"
    for it in data["items"]:
        if appid and str(it.get("appid", "")) == str(appid):
            return it, "appid"
    for it in data["items"]:
        candidates = []
        for k in name_keys:
            v = it.get(k)
            if isinstance(v, list):
                candidates.extend(v)
            elif v:
                candidates.append(v)
        if _title_match(names, candidates):
            return it, "name"
    return None, "miss"


def _status_block(hit, match, labels):
    if not hit:
        return {"found": False, "match": match, "text": labels[0]}
    return {"found": True, "match": match, "item": hit, "text": labels[1]}


def _ensure_owned_initialized():
    """首次使用或旧库升级时自动生成 Steam 客户端游戏库（安装后无需手动操作）"""
    data = _read_json(_db_path("owned"), None)
    if isinstance(data, dict):
        if data.get("engine") == UI_LIBRARY_ENGINE:
            return
        # 旧库或未取到客户端库时，10 分钟内不重复扫描；之后自动重试升级
        try:
            if time.time() - float(data.get("scannedAt") or 0) < 600:
                return
        except Exception:
            pass
    try:
        _scan_steam_library()
    except Exception:
        pass


def Query(appid="", names=""):
    """统一查询入口。names 可为 JSON 数组字符串或逗号分隔文本。

    史低按当前 appid 实时查询（不扫全库）；游戏库判定读本地库，
    首次/旧库升级时才扫描一次（含家庭库），之后走缓存。
    """
    _ensure_owned_initialized()
    appid = str(appid or "").strip()
    names = _parse_names_arg(names)
    if not appid and not names:
        return {"ok": False, "error": "未提供 appid 或游戏名称"}

    owned_db = _read_json(_db_path("owned"), None) or _read_json(
        os.path.join(PACKAGE_DB_DIR, "owned.json"), None
    )
    xgp_db = _load_xgp()
    epic_db = _read_json(_db_path("epic_free"), None)
    price_db = _read_json(_db_path("prices"), None)

    owned, m_owned = _find_in_db(owned_db, appid, names, ["name"])
    xgp, m_xgp = _find_in_db(xgp_db, appid, names, ["title"])
    epic, m_epic = _find_in_db(epic_db, appid, names, ["title"])

    # 史低：优先按当前 appid 实时查询（只查这一个游戏），失败再回退内置库
    price, m_price = None, "miss"
    key = str(_settings().get("itadKey") or "").strip()
    if appid and key:
        live = _live_price(appid, key)
        if live:
            price, m_price = live, "live"
    if not price:
        price, m_price = _find_in_db(price_db, appid, names, ["itadTitle", "title"])
    price_block = _status_block(price, m_price, ["无史低数据", "有史低数据"])
    if price and m_price == "live":
        price_block["live"] = True

    out = {
        "ok": True,
        "appid": appid,
        "names": names,
        "price": price_block,
        "owned": _status_block(owned, m_owned, ["未拥有", "已拥有"]),
        "xgp": _status_block(xgp, m_xgp, ["不在 XGP", "在 XGP"]),
        "epic": _status_block(epic, m_epic, ["未免费过", "曾免费"]),
        "dbUpdated": {
            "owned": owned_db.get("updated") if owned_db else None,
            "xgp": xgp_db.get("updated"),
            "epic": epic_db.get("updated") if epic_db else None,
            "prices": price_db.get("updated") if price_db else None,
        },
    }
    return out


# ---------------------------------------------------------------------------
# Decky 插件入口（全部静态方法）
# ---------------------------------------------------------------------------

class Plugin:
    @staticmethod
    async def _main(self=None, **kwargs):
        # 后端加载时确保注入器线程启动（同步 Query，避免 coroutine）
        try:
            start_injector(Query)
        except Exception:
            pass
        return None

    @staticmethod
    async def _unload(self=None, **kwargs):
        # 卸载时停止注入器线程，避免重复线程与残留面板
        try:
            inj = globals().get("_injector")
            if inj:
                inj.stop()
                globals()["_injector"] = None
        except Exception:
            pass
        return None

    @staticmethod
    async def get_settings(self=None, **kwargs):
        return {"ok": True, "settings": _settings()}

    @staticmethod
    async def set_settings(self=None, itadKey="", steamPath="", autoUpdate=None, **kwargs):
        s = _settings()
        if itadKey is not None:
            s["itadKey"] = str(itadKey).strip()
        if steamPath is not None:
            s["steamPath"] = str(steamPath).strip()
        if autoUpdate is not None:
            s["autoUpdate"] = bool(autoUpdate)
        _save_settings(s)
        return {"ok": True, "settings": s}

    @staticmethod
    async def update_settings(self=None, **kwargs):
        """自动更新配置：开关、上次执行时间、下次执行时间。"""
        s = _settings()
        return {
            "ok": True,
            "autoUpdate": bool(s.get("autoUpdate")),
            "lastAutoUpdate": s.get("lastAutoUpdate") or "",
            "nextUpdate": _next_due_slot().isoformat(timespec="minutes"),
            "due": _auto_update_due(),
        }

    @staticmethod
    async def set_auto_update(self=None, enabled=False, **kwargs):
        s = _settings()
        s["autoUpdate"] = bool(enabled)
        _save_settings(s)
        return {"ok": True, "autoUpdate": s["autoUpdate"]}

    @staticmethod
    async def update_progress(self=None, **kwargs):
        return dict(_UPDATE_PROGRESS)

    @staticmethod
    async def update_all(self=None, key="", **kwargs):
        """手动更新三库：线程池执行，前端轮询 update_progress 显示进度。"""
        k = str(key or _settings().get("itadKey") or "").strip()
        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, _update_all_libraries, k, False)
        except Exception as e:
            _set_update_progress(error=str(e), phase="error", running=False)
            return {"ok": False, "error": str(e)}

    @staticmethod
    async def get_db_info(self=None, **kwargs):
        _ensure_owned_initialized()
        info = {}
        for name in ("owned", "xgp", "epic_free", "prices"):
            data = _read_json(_db_path(name))
            if data is None and name == "xgp":
                data = _read_json(os.path.join(PACKAGE_DB_DIR, "xgp.json"))
            info[name] = {
                "exists": bool(data),
                "count": (data or {}).get("count", 0),
                "updated": (data or {}).get("updated"),
                "path": _db_path(name),
            }
        return {"ok": True, "info": info, "dataDir": _data_dir()}

    @staticmethod
    async def rebuild_owned(self=None, **kwargs):
        try:
            return _scan_steam_library()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    async def rebuild_xgp(self=None, **kwargs):
        try:
            return _refresh_xgp()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    async def epic_progress(self=None, **kwargs):
        """前端轮询用：返回 Epic 长时间更新的实时进度。"""
        return dict(_EPIC_PROGRESS)

    @staticmethod
    async def rebuild_epic(self=None, key="", **kwargs):
        # 放到线程池执行，避免阻塞 Decky 后端的 asyncio 事件循环；
        # 前端可同时调用 epic_progress 显示扫描进度。
        if _EPIC_PROGRESS.get("running"):
            return {"ok": True, "running": True, "msg": "Epic 更新正在进行中"}
        k = str(key or _settings().get("itadKey") or "").strip()
        _epic_progress(running=True, phase="start", error="")
        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, _refresh_epic, k)
        except Exception as e:
            _epic_progress(phase="error", error=str(e))
            return {"ok": False, "error": str(e)}
        finally:
            _EPIC_PROGRESS["running"] = False

    @staticmethod
    async def rebuild_prices(self=None, key="", appids=None, **kwargs):
        try:
            k = str(key or _settings().get("itadKey") or "").strip()
            return _refresh_prices(k, _parse_names_arg(appids))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    async def rebuild_all(self=None, key="", **kwargs):
        results = {}
        k = str(key or _settings().get("itadKey") or "").strip()
        for name, fn in (
            ("owned", _scan_steam_library),
            ("xgp", _refresh_xgp),
            ("epic", lambda: _refresh_epic(k)),
            ("prices", lambda: _refresh_prices(k)),
        ):
            try:
                results[name] = fn()
            except Exception as e:
                results[name] = {"ok": False, "error": str(e)}
        return {"ok": True, "results": results}

    @staticmethod
    async def lookup(self=None, appid="", names="", **kwargs):
        try:
            return Query(appid, names)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    async def injector_status(self=None, **kwargs):
        """商店页面板注入器状态（通过 CDP 直连商店页，绕开 Decky 跨进程限制）"""
        try:
            inj = globals().get("_injector")
            if not inj:
                inj = start_injector(Query)
            return {"ok": True, "status": inj.status()}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    async def set_panel_collapsed(self=None, collapsed=False, **kwargs):
        try:
            inj = globals().get("_injector") or start_injector(Query)
            inj.set_collapsed(bool(collapsed))
            return {"ok": True, "collapsed": bool(collapsed)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    async def open_external_url(self=None, url="", **kwargs):
        """在 Steam 内置浏览器打开外部链接（用于 API Key 申请页）"""
        import webbrowser
        if not url or not str(url).startswith("https://"):
            return {"ok": False, "error": "无效链接"}
        errors = []
        # 首选：通过 CDP 在商店页里 window.open，Steam 会用内置浏览器打开新标签
        try:
            target = CDPClient.find_store_target()
            if target:
                client = CDPClient(timeout=3)
                try:
                    client.connect(target)
                    client.evaluate("window.open(" + _js_str(url) + ",'_blank')")
                    return {"ok": True, "method": "steam-browser"}
                finally:
                    client.close()
        except Exception as e:
            errors.append(str(e))
        # 回退：系统默认浏览器（桌面模式有效）
        try:
            webbrowser.open(str(url))
            return {"ok": True, "method": "system-browser"}
        except Exception as e:
            errors.append(str(e))
        return {"ok": False, "error": "；".join(errors)}


# ============ 商店页注入器（内联，兼容安装目录只读环境） ============

CDP_LIST_URL = "http://127.0.0.1:8080/json/list"
PANEL_ID = "steam-info-quick-panel"
STYLE_ID = "steam-info-quick-style"

PANEL_CSS = (
    "#" + PANEL_ID + "{background:linear-gradient(135deg,rgba(24,32,46,.98),rgba(16,23,35,.98));"
    "border:1px solid rgba(102,192,244,.42);border-radius:10px;box-shadow:0 8px 28px rgba(0,0,0,.5);"
    "color:#e8f1fa;font-family:'Noto Sans CJK SC','Microsoft YaHei',Arial,sans-serif;"
    "margin:6px 0 10px;max-width:900px;overflow:hidden;z-index:9999;position:relative;}"
    "#" + PANEL_ID + " .sip-head{display:flex;align-items:center;justify-content:space-between;"
    "padding:9px 14px;cursor:pointer;user-select:none;background:rgba(102,192,244,.12);"
    "border-bottom:1px solid rgba(255,255,255,.08);font-size:14px;font-weight:600;}"
    "#" + PANEL_ID + " .sip-title{display:flex;align-items:center;gap:8px;}"
    "#" + PANEL_ID + " .sip-dot{width:8px;height:8px;border-radius:50%;background:#66c0f4;"
    "box-shadow:0 0 10px rgba(102,192,244,.9);}"
    "#" + PANEL_ID + " .sip-arrow{font-size:12px;color:#9fb6c9;transition:transform .18s;}"
    "#" + PANEL_ID + " .sip-body{padding:8px 14px 10px;display:grid;"
    "grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:6px 14px;}"
    "#" + PANEL_ID + ".sip-collapsed .sip-body{display:none;}"
    "#" + PANEL_ID + ".sip-collapsed .sip-arrow{transform:rotate(-90deg);}"
    "#" + PANEL_ID + " .sip-item{display:flex;flex-direction:column;gap:2px;padding:6px 8px;"
    "background:rgba(255,255,255,.04);border-radius:6px;min-width:0;}"
    "#" + PANEL_ID + " .sip-label{font-size:11px;color:#8fa7bb;}"
    "#" + PANEL_ID + " .sip-value{font-size:13px;line-height:1.4;color:#e8f1fa;"
    "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}"
    "#" + PANEL_ID + " .sip-value.good{color:#7fd88b;}"
    "#" + PANEL_ID + " .sip-value.warn{color:#f2c05b;}"
    "#" + PANEL_ID + " .sip-value.bad{color:#a9b6c2;}"
    "#" + PANEL_ID + " .sip-note{font-size:10px;color:#7e96aa;}"
    "#" + PANEL_ID + " .sip-note .sip-hot{color:#ff6b6b;font-weight:600;}"
    "#" + PANEL_ID + " .sip-foot{grid-column:1/-1;border-top:1px solid rgba(255,255,255,.07);"
    "padding-top:7px;font-size:10px;color:#71899d;display:flex;justify-content:space-between;gap:10px;}"
)


def _js_str(s):
    return json.dumps(str(s if s is not None else ""), ensure_ascii=False)


def esc(s):
    return (str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _row(label, value, cls="", note="", note_html=""):
    return ('<div class="sip-item"><span class="sip-label">' + label + '</span>'
            '<span class="sip-value ' + cls + '">' + esc(value) + '</span>'
            + ('<span class="sip-note">' + (note_html or esc(note)) + '</span>'
               if (note or note_html) else "") + '</div>')


def _money(v, fallback="暂无数据"):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return "¥%.2f" % v
    return fallback


def build_panel_html(data, appid):
    """用内置库查询结果生成面板 HTML（四项）"""
    if not data or not data.get("ok"):
        body = _row("状态", "查询失败：" + str((data or {}).get("error", "")), "warn")
        foot = '<span>内置数据库查询出错</span><span>appid ' + esc(appid) + '</span>'
    else:
        p = data.get("price") or {}
        o = data.get("owned") or {}
        x = data.get("xgp") or {}
        e = data.get("epic") or {}

        price_text, price_cls, price_note_html = "暂无数据", "bad", ""
        if p.get("found") and p.get("item"):
            it = p["item"]
            scope = "Steam 国区" if it.get("scope") == "steam" else "全商店"
            price_text = _money(it.get("lowCNY")) + " · " + scope
            price_cls = "good"
            if isinstance(it.get("curCNY"), (int, float)):
                cur = it["curCNY"]
                cur_txt = "当前 " + _money(cur)
                low = it.get("lowCNY")
                # 当前价高于史低 → 红字提示（不打折/非史低时一眼可见）
                if isinstance(low, (int, float)) and cur > low + 1e-6:
                    price_note_html = ('<span class="sip-hot">' + esc(cur_txt)
                                       + '</span> · 高于史低')
                else:
                    price_note_html = esc(cur_txt)
                if it.get("discount"):
                    price_note_html += " · -" + esc(it["discount"]) + "%"
            if p.get("live"):
                price_note_html = ("实时 " if not price_note_html
                                   else price_note_html + " · 实时")

        owned_text = "已在游戏库" if o.get("found") else "未在游戏库"
        owned_cls = "good" if o.get("found") else "bad"
        owned_note = "按游戏名匹配" if o.get("match") == "name" else ""
        if o.get("found") and (o.get("item") or {}).get("source") == "family":
            owned_text = "已在家庭共享库"
            owned_note = "家庭库 / 共享库"

        xgp_text = "已在 XGP 会员库" if x.get("found") else "不在 XGP 会员库"
        xgp_cls = "good" if x.get("found") else "bad"
        xgp_note = (x.get("item") or {}).get("title", "") if x.get("found") else ""

        epic_text, epic_cls, epic_note = "未免费过", "bad", ""
        if e.get("found"):
            it = e.get("item") or {}
            epic_text = "曾免费 %s 次" % (it.get("count") or 1)
            epic_cls = "warn"
            recs = it.get("records") or []
            if recs:
                epic_note = "最近 " + str(recs[0].get("publish") or "")[:10]

        body = (_row("① 史低价格", price_text, price_cls, note_html=price_note_html)
                + _row("② 是否已在游戏库", owned_text, owned_cls, owned_note)
                + _row("③ 是否在 XGP 会员", xgp_text, xgp_cls, xgp_note)
                + _row("④ Epic 曾否免费", epic_text, epic_cls, epic_note))

        u = data.get("dbUpdated") or {}
        dates = sorted([u[k] for k in ("owned", "xgp", "epic") if u.get(k)])
        stamp = "库更新 " + dates[-1] if dates else "库未生成"
        foot = '<span>' + esc(stamp) + '</span><span>appid ' + esc(appid) + ' · 史低实时查询</span>'

    return ('<div class="sip-head"><span class="sip-title"><span class="sip-dot"></span>'
            '游戏速查 · Steam / XGP / Epic</span><span class="sip-arrow">▼</span></div>'
            '<div class="sip-body">' + body + '<div class="sip-foot">' + foot + '</div></div>')


def build_inject_js(html, collapsed):
    """生成在商店页执行的注入脚本：插入/替换面板并绑定收缩事件"""
    return ("(function(){var id=" + _js_str(PANEL_ID) + ",sid=" + _js_str(STYLE_ID) + ";"
            "if(!document.getElementById(sid)){var s=document.createElement('style');"
            "s.id=sid;s.textContent=" + _js_str(PANEL_CSS) + ";(document.head||document.body).appendChild(s);}"
            "var old=document.getElementById(id);if(old&&old.parentNode)old.parentNode.removeChild(old);"
            "var el=document.createElement('div');el.id=id;el.innerHTML=" + _js_str(html) + ";"
            "if(" + ("true" if collapsed else "false") + ")el.className='sip-collapsed';"
            "el.querySelector('.sip-head').addEventListener('click',function(){"
            "var c=el.className.indexOf('sip-collapsed')>=0;"
            "el.className=c?el.className.replace('sip-collapsed','').trim():(el.className+' sip-collapsed').trim();"
            "try{localStorage.setItem('sip-decky-collapsed',c?'0':'1')}catch(e){}});"
            # 置顶：优先插到商店内容根容器的第一个可见子元素前（应用根下），
            # 保证打开游戏页滚到顶部时面板就在最上方；sticky 让下滚也保持可见。
            # 插在外层模板容器（React 挂载点之外），避免被 React 重渲染清除；
            # 该容器位于页面最顶部，滚到顶时面板即在最上方。
            "var root=document.querySelector('.responsive_page_template_content')"
            "||document.querySelector('.game_page_background')||document.getElementById('application_root');"
            "if(root){var first=null;var kids=root.children;"
            "for(var i=0;i<kids.length;i++){var k=kids[i];if(k.tagName==='SCRIPT'||k.tagName==='LINK'"
            "||(k.style&&k.style.display==='none'))continue;first=k;break;}"
            "if(first&&first.parentNode){root.insertBefore(el,first);}else{root.insertBefore(el,root.firstChild);}}"
            "else if(document.body){document.body.insertBefore(el,document.body.firstChild);}"
            "})()")


# ---------------------------------------------------------------------------
# 极简 WebSocket 客户端（CDP 只需文本帧，标准库实现，避免额外依赖）
# ---------------------------------------------------------------------------

class CDPError(Exception):
    pass


class CDPClient:
    def __init__(self, timeout=4):
        self.timeout = timeout
        self.sock = None
        self.seq = 0

    @staticmethod
    def find_store_target():
        try:
            # 绕过代理：本地 CDP 必须直连 127.0.0.1（Decky 进程可能继承代理 env）
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(CDP_LIST_URL, timeout=3) as r:
                targets = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            return None
        for t in targets:
            url = str(t.get("url") or "")
            if "store.steampowered.com" in url and t.get("type") == "page":
                return t
        return None

    def connect(self, target):
        ws_url = target.get("webSocketDebuggerUrl") or ""
        if not ws_url.startswith("ws://"):
            raise CDPError("CDP target 无 WebSocket 地址")
        rest = ws_url[5:]
        hostport, path = rest.split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
               % (path, hostport, key))
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CDPError("CDP 握手失败")
            buf += chunk
        if b"101" not in buf.split(b"\r\n")[0]:
            raise CDPError("CDP 握手被拒绝: " + buf[:80].decode("replace"))

    def _send_frame(self, data):
        payload = data.encode("utf-8")
        mask = os.urandom(4)
        head = bytearray([0x81])
        n = len(payload)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        head += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(head) + masked)

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise CDPError("CDP 连接断开")
            buf += chunk
        return buf

    def _recv_frame(self):
        h = self._recv_exact(2)
        n = h[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._recv_exact(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._recv_exact(8))[0]
        masked = bool(h[1] & 0x80)
        mask = self._recv_exact(4) if masked else b""
        payload = self._recv_exact(n)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return payload.decode("utf-8", "replace")

    def evaluate(self, expression, return_value=True):
        self.seq += 1
        ident = self.seq
        params = {"expression": expression, "returnByValue": return_value}
        self._send_frame(json.dumps({"id": ident, "method": "Runtime.evaluate", "params": params}))
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            msg = json.loads(self._recv_frame())
            if msg.get("id") == ident:
                res = msg.get("result", {}).get("result", {})
                if "exceptionDetails" in msg.get("result", {}):
                    raise CDPError(str(msg["result"]["exceptionDetails"])[:200])
                return res.get("value")
        raise CDPError("CDP 求值超时")

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        self.sock = None


# ---------------------------------------------------------------------------
# 注入器线程
# ---------------------------------------------------------------------------

class Injector(threading.Thread):
    """后台轮询商店页，按 appid 变化刷新面板"""

    def __init__(self, query_fn, interval=1.5):
        threading.Thread.__init__(self, daemon=True)
        self.query_fn = query_fn
        self.interval = interval
        self.stop_flag = threading.Event()
        self.last_appid = ""
        self.last_names = ""
        self.last_error = ""
        self.last_success = None
        self.collapsed = False
        try:
            self.collapsed = os.environ.get("SIP_PANEL_COLLAPSED") == "1"
        except Exception:
            pass

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self._tick()
                self.last_error = ""
            except Exception as e:
                self.last_error = str(e)[:200]
            self.stop_flag.wait(self.interval)

    def _tick(self):
        target = CDPClient.find_store_target()
        if not target:
            self.last_appid = ""
            return
        client = CDPClient()
        try:
            client.connect(target)
            # 只读 appid + 少量标题节点，不抓页面其他数据
            expr = ("JSON.stringify({url:location.href,"
                    "h1:(document.querySelector('h1')||{}).textContent||'',"
                    "og:(document.querySelector(\"meta[property='og:title']\")||{}).content||'',"
                    "title:document.title||''})")
            info = client.evaluate(expr)
            if not info:
                return
            data = json.loads(info) if isinstance(info, str) else info
            url = str(data.get("url") or "")
            import re
            m = re.search(r"/app/(\d+)", url)
            appid = m.group(1) if m else ""
            if not appid:
                self.last_appid = ""
                return  # 商店首页等无游戏详情页，不注入

            names = [data[k] for k in ("h1", "og", "title") if data.get(k)]
            names_key = "|".join(names)
            if appid == self.last_appid and names_key == self.last_names:
                return

            result = self.query_fn(appid=appid, names=json.dumps(names, ensure_ascii=False))
            html = build_panel_html(result, appid)
            client.evaluate(build_inject_js(html, self.collapsed))
            self.last_appid = appid
            self.last_names = names_key
            self.last_success = time.time()
        finally:
            client.close()

    def status(self):
        return {
            "running": self.is_alive(),
            "appid": self.last_appid,
            "lastSuccess": self.last_success,
            "lastError": self.last_error,
        }

    def set_collapsed(self, value):
        self.collapsed = bool(value)
        self.last_appid = ""  # 下次 tick 重新注入

    def stop(self):
        self.stop_flag.set()


_injector = None
_query_fn = None


def start_injector(query_fn):
    global _injector, _query_fn
    _query_fn = query_fn
    if _injector and _injector.is_alive():
        return _injector
    _injector = Injector(query_fn)
    _injector.start()
    return _injector


def get():
    return _injector


# 插件后端加载时启动商店页注入器与自动更新调度（纯后台线程，不阻塞 Decky 生命周期）
try:
    start_injector(Query)
except Exception as _e:
    pass

try:
    _start_auto_scheduler()
except Exception as _e:
    pass
