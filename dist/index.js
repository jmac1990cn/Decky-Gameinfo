// @ts-check
/* decky-GameInfo · Steam 游戏速查面板前端源码
 *
 * ES5 风格手写 bundle，无需 node 工具链；dist/index.js 由 build.sh 复制本文件。
 * 运行时注入：DFL (decky-frontend-lib) / SP_REACT。
 *
 * 商店页面板由后端通过本地 CDP 直接注入（main.py 内联 Injector），本前端只负责
 * 设置、状态显示与轻量库更新。史低已改为打开游戏页按需实时查询，不再扫描整库。
 */
(function (deckyFrontendLib, React) {
    "use strict";

    var h = React.createElement;
    var useState = React.useState;
    var useEffect = React.useEffect;

    var PanelSection = deckyFrontendLib.PanelSection;
    var PanelSectionRow = deckyFrontendLib.PanelSectionRow;
    var ButtonItem = deckyFrontendLib.ButtonItem;
    var TextField = deckyFrontendLib.TextField;
    var definePlugin = deckyFrontendLib.definePlugin;
    var staticClasses = deckyFrontendLib.staticClasses;

    var ITAD_KEY_URL = "https://isthereanydeal.com/apps/my/";

    var C = {
        accent: "#66c0f4",
        green: "#7fd88b",
        yellow: "#f2c05b",
        muted: "#8fa7bb",
        light: "#cfdde8",
        cardBg: "rgba(255,255,255,.045)",
        border: "rgba(255,255,255,.08)"
    };

    var S = {
        hero: {
            background: "linear-gradient(135deg,rgba(102,192,244,.20),rgba(26,90,160,.10))",
            border: "1px solid rgba(102,192,244,.28)",
            borderRadius: "10px", padding: "12px 13px", margin: "0 0 10px"
        },
        heroTop: { display: "flex", alignItems: "center", gap: "10px" },
        heroIcon: {
            fontSize: "19px", lineHeight: "1", width: "34px", height: "34px",
            borderRadius: "9px", display: "flex", alignItems: "center", justifyContent: "center",
            background: "linear-gradient(135deg,#1a9fff,#66c0f4)",
            boxShadow: "0 2px 10px rgba(102,192,244,.35)"
        },
        heroTitle: { fontSize: "15px", fontWeight: "600", color: "#eaf4fb" },
        heroSub: { fontSize: "11px", color: C.muted, marginTop: "4px", lineHeight: "1.55" },
        sectionHead: { display: "flex", alignItems: "center", gap: "8px", margin: "6px 0 7px" },
        badge: {
            width: "18px", height: "18px", borderRadius: "5px", fontSize: "11px",
            fontWeight: "700", color: C.accent, background: "rgba(102,192,244,.16)",
            display: "flex", alignItems: "center", justifyContent: "center"
        },
        sectionTitle: { fontSize: "12px", fontWeight: "600", color: C.light },
        card: {
            background: C.cardBg, border: "1px solid " + C.border,
            borderRadius: "8px", padding: "9px 11px"
        },
        hint: { fontSize: "11px", color: C.muted, lineHeight: "1.55" },
        statusRow: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", color: C.light },
        dot: { width: "8px", height: "8px", borderRadius: "50%", flexShrink: "0" },
        statusMeta: { marginLeft: "auto", fontSize: "11px", color: C.muted },
        dbRow: { display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: "11px", padding: "3px 0" },
        dbName: { color: C.light },
        dbVal: { color: C.muted },
        // 更新按钮：等宽图标卡片，替代被挤压截断的原生 ButtonItem
        actions: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px", marginTop: "8px", width: "100%" },
        refreshBtn: {
            position: "relative", display: "flex", alignItems: "center", gap: "8px",
            minWidth: "0", height: "46px", padding: "0 9px", boxSizing: "border-box",
            borderRadius: "10px", cursor: "pointer", userSelect: "none",
            transition: "transform .12s ease, filter .12s ease, box-shadow .12s ease"
        },
        refreshIcon: {
            width: "28px", height: "28px", flexShrink: "0", borderRadius: "8px",
            display: "flex", alignItems: "center", justifyContent: "center"
        },
        refreshBody: { minWidth: "0", flex: "1", textAlign: "left" },
        refreshTitle: {
            fontSize: "12px", fontWeight: "600", color: "#e8f3fa", lineHeight: "1.25",
            whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis"
        },
        refreshSub: {
            fontSize: "10px", color: C.muted, marginTop: "2px",
            whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis"
        },
        toggle: {
            flexShrink: "0", minWidth: "34px", textAlign: "center", padding: "3px 5px",
            borderRadius: "6px", fontSize: "10px", fontWeight: "700", letterSpacing: "0.4px"
        },
        msg: {
            fontSize: "11px", lineHeight: "1.55", padding: "9px 11px", borderRadius: "8px",
            background: "rgba(102,192,244,.10)", border: "1px solid rgba(102,192,244,.20)",
            color: "#c7dcea", marginTop: "4px"
        },
        // 申请 API Key 的渐变卡片按钮（替代灰扑扑的原生 ButtonItem）
        keyApply: {
            display: "flex", alignItems: "center", gap: "10px", padding: "11px 12px",
            borderRadius: "10px", cursor: "pointer", userSelect: "none",
            background: "linear-gradient(135deg,rgba(26,159,255,.30),rgba(102,192,244,.12))",
            border: "1px solid rgba(102,192,244,.42)",
            boxShadow: "0 2px 12px rgba(26,159,255,.16)"
        },
        keyApplyIcon: {
            fontSize: "18px", lineHeight: "1", width: "32px", height: "32px",
            borderRadius: "8px", display: "flex", alignItems: "center", justifyContent: "center",
            background: "rgba(102,192,244,.20)"
        },
        keyApplyBody: { flex: "1", minWidth: "0" },
        keyApplyTitle: { fontSize: "12px", fontWeight: "600", color: "#eaf4fb" },
        keyApplySub: { fontSize: "10px", color: C.muted, marginTop: "2px" },
        keyApplyArrow: { fontSize: "18px", color: C.accent, fontWeight: "600" },
        // 已配置徽章
        configured: {
            background: "rgba(127,216,139,.10)", border: "1px solid rgba(127,216,139,.32)",
            borderRadius: "10px", padding: "10px 12px"
        },
        configuredTop: { display: "flex", alignItems: "center", gap: "8px" },
        configuredIcon: {
            width: "20px", height: "20px", borderRadius: "50%", flexShrink: "0",
            background: "rgba(127,216,139,.22)", color: C.green, fontSize: "13px", fontWeight: "700",
            display: "flex", alignItems: "center", justifyContent: "center"
        },
        configuredTitle: { fontSize: "12px", fontWeight: "600", color: C.green },
        configuredKey: {
            fontSize: "11px", color: "#cfe6d2", marginTop: "6px",
            fontFamily: "monospace", letterSpacing: "1px"
        },
        changeBtn: {
            display: "inline-block", marginTop: "8px", padding: "4px 10px",
            borderRadius: "6px", fontSize: "11px", cursor: "pointer", userSelect: "none",
            background: "rgba(255,255,255,.08)", border: "1px solid rgba(255,255,255,.12)",
            color: C.light
        }
    };

    function call(serverApi, name, params) {
        return serverApi.callPluginMethod(name, params || {}).then(function (res) {
            if (res && res.success) { return res.result; }
            throw (res && res.result) || "调用失败";
        });
    }

    function fieldValue(e) {
        if (e && e.target) { return e.target.value; }
        return typeof e === "string" ? e : "";
    }

    function maskKey(key) {
        var k = String(key || "");
        if (k.length <= 8) { return k ? k.charAt(0) + "••••" + k.charAt(k.length - 1) : ""; }
        return k.slice(0, 4) + "••••" + k.slice(-4);
    }

    function sectionHead(num, title) {
        return h("div", { style: S.sectionHead },
            h("span", { style: S.badge }, String(num)),
            h("span", { style: S.sectionTitle }, title)
        );
    }

    // 内联 SVG 图标：Xbox Game Pass 绿色 X / Epic 盾牌，避免 emoji 在不同字体下变形
    function iconXGP() {
        return h("svg", { width: "20", height: "20", viewBox: "0 0 24 24", "aria-hidden": "true" },
            h("rect", { x: "0", y: "0", width: "24", height: "24", rx: "6", fill: "#107C10" }),
            h("path", {
                d: "M6.8 6.8 L17.2 17.2 M17.2 6.8 L6.8 17.2",
                stroke: "#ffffff", strokeWidth: "2.4", strokeLinecap: "round"
            })
        );
    }

    function iconEpic() {
        return h("svg", { width: "20", height: "20", viewBox: "0 0 24 24", "aria-hidden": "true" },
            h("rect", { x: "0", y: "0", width: "24", height: "24", rx: "6", fill: "#2f2a38" }),
            h("path", {
                d: "M12 3.4c2.7 1 5.2 2.1 7.3 3.2v5.4c0 4.1-2.8 7.3-7.3 9.1-4.5-1.8-7.3-5-7.3-9.1V6.6c2.1-1.1 4.6-2.2 7.3-3.2z",
                fill: "#f0f0f2"
            }),
            h("path", {
                d: "M12 6.3c1.9.7 3.7 1.5 5.2 2.2v3.8c0 2.8-2 5-5.2 6.2-3.2-1.2-5.2-3.4-5.2-6.2V8.5c1.5-.7 3.3-1.5 5.2-2.2z",
                fill: "#2f2a38"
            })
        );
    }

    function iconClock() {
        return h("svg", { width: "20", height: "20", viewBox: "0 0 24 24", "aria-hidden": "true" },
            h("rect", { x: "0", y: "0", width: "24", height: "24", rx: "6", fill: "#1f5f8b" }),
            h("circle", { cx: "12", cy: "12.5", r: "6.4", fill: "none", stroke: "#e8f3fa", strokeWidth: "1.8" }),
            h("path", {
                d: "M12 8.8v4l2.6 1.6", fill: "none", stroke: "#66c0f4",
                strokeWidth: "1.8", strokeLinecap: "round", strokeLinejoin: "round"
            })
        );
    }

    function iconRefresh() {
        return h("svg", { width: "20", height: "20", viewBox: "0 0 24 24", "aria-hidden": "true" },
            h("rect", { x: "0", y: "0", width: "24", height: "24", rx: "6", fill: "#6a4bb5" }),
            h("path", {
                d: "M18.4 9.2a6.6 6.6 0 1 0 .6 4.4 M18.4 5.6v3.8h-3.8",
                fill: "none", stroke: "#f0ebff", strokeWidth: "1.9",
                strokeLinecap: "round", strokeLinejoin: "round"
            })
        );
    }

    var REFRESH_CSS = ".sip-refresh-btn:hover{filter:brightness(1.16);}"
        + ".sip-refresh-btn:active{transform:translateY(1px) scale(.985);}"
        + ".sip-refresh-btn[aria-disabled='true']{opacity:.55;cursor:wait;}"
        + ".sip-refresh-btn[aria-disabled='true']:active{transform:none;}";

    function Content(props) {
        var serverApi = props.serverApi;
        var [itadKey, setItadKey] = useState("");
        var [info, setInfo] = useState(null);
        var [status, setStatus] = useState(null);
        var [msg, setMsg] = useState("");
        var [busy, setBusy] = useState(false);
        var [editingKey, setEditingKey] = useState(false);
        var [keyLoaded, setKeyLoaded] = useState(false);
        var [autoUpdate, setAutoUpdate] = useState(false);
        var [updateInfo, setUpdateInfo] = useState(null);

        function refreshInfo() {
            return call(serverApi, "get_db_info").then(function (r) {
                setInfo(r && r.info ? r.info : {});
            }).catch(function () { setInfo({}); });
        }

        function refreshStatus() {
            return call(serverApi, "injector_status").then(function (r) {
                setStatus(r && r.status ? r.status : null);
            }).catch(function () { setStatus(null); });
        }

        function refreshUpdateSettings() {
            return call(serverApi, "update_settings").then(function (r) {
                setAutoUpdate(!!(r && r.autoUpdate));
                setUpdateInfo(r || {});
            }).catch(function () { setUpdateInfo({}); });
        }

        useEffect(function () {
            var alive = true;
            call(serverApi, "get_settings").then(function (r) {
                if (!alive) { return; }
                var s = (r && r.settings) || {};
                setItadKey(s.itadKey || "");
                setKeyLoaded(true);
            }).catch(function () { setKeyLoaded(true); });
            refreshInfo();
            refreshUpdateSettings();
            // 注入器状态只在打开面板时读一次：商店页面板由后端自动注入，
            // 无需在非商店页持续轮询检测（避免"未运行"提示与无谓请求）。
            refreshStatus();
            return function () { alive = false; };
        }, []);

        function save() {
            if (!itadKey) { setMsg("请先填入 API Key 再保存"); return; }
            setBusy(true);
            call(serverApi, "set_settings", { itadKey: itadKey })
                .then(function () {
                    setEditingKey(false);
                    setMsg("API Key 已保存，史低查询即刻生效");
                })
                .catch(function (e) { setMsg("保存失败：" + e); })
                .then(function () { setBusy(false); });
        }

        function openKeyPage() {
            setBusy(true);
            call(serverApi, "open_external_url", { url: ITAD_KEY_URL })
                .then(function (r) {
                    setMsg(r && r.ok ? "已打开 API Key 申请页（" + r.method + "）"
                        : "打开失败：" + (r && r.error));
                })
                .catch(function (e) { setMsg("打开失败：" + e); })
                .then(function () { setBusy(false); });
        }

        function updateProgressText(p) {
            if (!p || !p.running) { return ""; }
            if (p.phase === "owned") { return "正在更新游戏库：扫描 Steam 客户端…"; }
            if (p.phase === "xgp") { return "正在更新 XGP 会员目录…"; }
            if (p.phase === "epic") { return "正在更新 Epic 免费记录：连接 NerdZap 中…"; }
            return "正在更新：准备中…";
        }

        function toggleAuto() {
            var next = !autoUpdate;
            setAutoUpdate(next);
            setBusy(true);
            call(serverApi, "set_auto_update", { enabled: next }).then(function (r) {
                setMsg(r && r.autoUpdate
                    ? "自动更新已开启：每周五 12:00 更新游戏库 / XGP / Epic"
                    : "自动更新已关闭");
                return refreshUpdateSettings();
            }).catch(function (e) {
                setAutoUpdate(!next);
                setMsg("设置失败：" + e);
            }).then(function () { setBusy(false); });
        }

        function updateAll() {
            setBusy(true);
            setMsg("正在更新游戏库 / XGP / Epic…");
            var timer = setInterval(function () {
                call(serverApi, "update_progress").then(function (p) {
                    var text = updateProgressText(p);
                    if (text) { setMsg(text); }
                }).catch(function () { /* 进度轮询失败不影响主请求 */ });
            }, 1500);
            call(serverApi, "update_all", { key: itadKey }).then(function (r) {
                if (!r || !r.ok) { throw (r && r.error) || "更新失败"; }
                var labels = { owned: "游戏库", xgp: "XGP", epic: "Epic" };
                var parts = [];
                ["owned", "xgp", "epic"].forEach(function (k) {
                    var v = (r.results || {})[k] || {};
                    parts.push(labels[k] + (v.count != null ? " " + v.count + " 条" : " 完成"));
                });
                setMsg("更新完成：" + parts.join("、"));
                return refreshInfo().then(refreshUpdateSettings);
            }).catch(function (e) { setMsg("更新失败：" + e); })
                .then(function () { clearInterval(timer); setBusy(false); });
        }

        var appid = (status && status.appid) || "";
        var onStore = !!appid;
        var statusRow = h("div", { style: S.card },
            h("div", { style: S.statusRow },
                h("span", {
                    style: Object.assign({}, S.dot, { background: onStore ? C.green : C.muted,
                        boxShadow: onStore ? ("0 0 8px " + C.green) : "none" })
                }),
                h("span", null, onStore ? "已检测到游戏详情页" : "等待进入游戏详情页"),
                h("span", { style: S.statusMeta }, appid ? ("appid " + appid) : "非商店页时不检测")
            )
        );

        var dbRows = [];
        if (info) {
            var labels = { owned: "游戏库", xgp: "XGP 会员", epic_free: "Epic 免费" };
            ["owned", "xgp", "epic_free"].forEach(function (k) {
                var v = info[k] || {};
                dbRows.push(h("div", { style: S.dbRow, key: k },
                    h("span", { style: S.dbName }, labels[k]),
                    h("span", { style: S.dbVal },
                        v.exists ? ((v.count || 0) + " 条 · " + (v.updated || "未生成")) : "未生成")
                ));
            });
        } else {
            dbRows.push(h("div", { style: S.hint }, "本地库加载中…"));
        }

        // API Key 区域：已配置时显示绿色徽章（不再出现空框），点「修改 Key」才展开输入框
        var hasKey = !!itadKey;
        var keyArea;
        if (!keyLoaded) {
            keyArea = h("div", { style: S.hint }, "正在读取已保存的 API Key…");
        } else if (hasKey && !editingKey) {
            keyArea = h("div", { style: S.configured },
                h("div", { style: S.configuredTop },
                    h("span", { style: S.configuredIcon }, "✓"),
                    h("span", { style: S.configuredTitle }, "API Key 已配置")
                ),
                h("div", { style: S.configuredKey }, maskKey(itadKey)),
                h("div", { style: S.changeBtn, role: "button", onClick: function () { setEditingKey(true); } }, "修改 Key")
            );
        } else {
            keyArea = h("div", null,
                h(TextField, {
                    label: hasKey ? "修改 API Key" : "ITAD API Key",
                    value: itadKey,
                    onChange: function (e) { setItadKey(fieldValue(e)); }
                }),
                h(ButtonItem, { onClick: save, disabled: busy }, hasKey ? "保存新 Key" : "保存并启用")
            );
        }

        var nextText = (updateInfo && updateInfo.nextUpdate)
            ? String(updateInfo.nextUpdate).replace("T", " ").slice(5, 16) : "";
        var autoSub = autoUpdate
            ? ("已开启 · 下次 " + (nextText || "周五 12:00"))
            : "每周五 12:00 · 游戏库 / XGP / Epic";

        var keyApplyCard = h("div", { style: S.keyApply, role: "button", onClick: openKeyPage },
            h("div", { style: S.keyApplyIcon }, "🔑"),
            h("div", { style: S.keyApplyBody },
                h("div", { style: S.keyApplyTitle }, "免费申请 ITAD API Key"),
                h("div", { style: S.keyApplySub }, "点击跳转官网 · 无需付费")
            ),
            h("div", { style: S.keyApplyArrow }, "›")
        );

        return h(PanelSection, { title: "游戏速查" },
            // 品牌头
            h(PanelSectionRow, null,
                h("div", { style: S.hero },
                    h("div", { style: S.heroTop },
                        h("div", { style: S.heroIcon }, "⚡"),
                        h("div", null,
                            h("div", { style: S.heroTitle }, "Steam 游戏速查"),
                            h("div", { style: S.heroSub }, "商店页顶部速查面板 · 史低实时查询")
                        )
                    )
                )
            ),
            // 运行状态
            h(PanelSectionRow, null, statusRow),
            // ① 史低查询
            h(PanelSectionRow, null, sectionHead(1, "史低查询（实时）")),
            h(PanelSectionRow, null,
                h("div", { style: S.card },
                    h("div", { style: S.hint },
                        "只需填一次 ITAD API Key；之后打开任意游戏详情页即时查询国区史低，无需建库。")
                )
            ),
            h(PanelSectionRow, null, keyApplyCard),
            h(PanelSectionRow, null, keyArea),
            // ② 辅助判定
            h(PanelSectionRow, null, sectionHead(2, "辅助判定（本地库）")),
            h(PanelSectionRow, null,
                h("div", { style: S.card }, dbRows)
            ),
            h(PanelSectionRow, null,
                h("div", { style: S.actions },
                    h("style", { key: "sip-refresh-css" }, REFRESH_CSS),
                    h("div", {
                        className: "sip-refresh-btn",
                        role: "button",
                        "aria-checked": autoUpdate ? "true" : "false",
                        "aria-disabled": busy ? "true" : "false",
                        style: Object.assign({}, S.refreshBtn, {
                            background: autoUpdate
                                ? "linear-gradient(135deg,rgba(16,124,16,.34),rgba(127,216,139,.12))"
                                : "linear-gradient(135deg,rgba(120,140,160,.24),rgba(200,215,225,.06))",
                            border: autoUpdate ? "1px solid rgba(127,216,139,.38)" : "1px solid rgba(255,255,255,.12)",
                            boxShadow: autoUpdate ? "0 2px 10px rgba(16,124,16,.18)" : "none"
                        }),
                        onClick: function () { if (!busy) { toggleAuto(); } }
                    },
                        h("div", {
                            style: Object.assign({}, S.refreshIcon, {
                                background: autoUpdate ? "rgba(16,124,16,.28)" : "rgba(255,255,255,.10)"
                            })
                        }, iconClock()),
                        h("div", { style: S.refreshBody },
                            h("div", { style: S.refreshTitle }, "自动更新"),
                            h("div", { style: S.refreshSub }, autoSub)
                        ),
                        h("div", {
                            style: Object.assign({}, S.toggle, {
                                background: autoUpdate ? "rgba(127,216,139,.26)" : "rgba(255,255,255,.10)",
                                color: autoUpdate ? C.green : C.muted
                            })
                        }, autoUpdate ? "ON" : "OFF")
                    ),
                    h("div", {
                        className: "sip-refresh-btn",
                        role: "button",
                        "aria-disabled": busy ? "true" : "false",
                        style: Object.assign({}, S.refreshBtn, {
                            background: "linear-gradient(135deg,rgba(150,120,220,.30),rgba(230,226,240,.10))",
                            border: "1px solid rgba(200,185,245,.32)",
                            boxShadow: "0 2px 10px rgba(120,90,200,.18)"
                        }),
                        onClick: function () { if (!busy) { updateAll(); } }
                    },
                        h("div", {
                            style: Object.assign({}, S.refreshIcon, { background: "rgba(200,185,245,.20)" })
                        }, iconRefresh()),
                        h("div", { style: S.refreshBody },
                            h("div", { style: S.refreshTitle }, "手动更新"),
                            h("div", { style: S.refreshSub }, "立即更新游戏库 / XGP / Epic")
                        ),
                        h("div", { style: S.keyApplyArrow }, "›")
                    )
                )
            ),
            // 提示
            h(PanelSectionRow, null,
                h("div", { style: S.msg },
                    msg || "进入任意 Steam 商店游戏详情页，页面最上方会出现速查面板；商店首页不显示。")
            )
        );
    }

    var index = definePlugin(function (serverApi) {
        return {
            title: h("div", { className: staticClasses.Title }, "游戏速查"),
            content: h(Content, { serverApi: serverApi }),
            icon: h("div", null, "⚡"),
            onDismount: function () { }
        };
    });

    return index;
})(DFL, SP_REACT);
