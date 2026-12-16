/* 前端离线 smoke test：mock Decky/React，验证设置面板美化、API Key 状态与跳转按钮 */
const fs = require('fs');
const path = require('path');

const code = fs.readFileSync(path.join(__dirname, '..', 'dist', 'index.js'), 'utf8');

function run(initialKey) {
  const state = { calls: [], plugin: null };
  let useStateIndex = 0;
  // 顺序：itadKey, info, status, msg, busy, editingKey, keyLoaded, autoUpdate, updateInfo
  const useStateValues = [initialKey, null, null, "", false, false, true, false, null];

  const React = {
    createElement(type, props, ...children) {
      const p = Object.assign({}, props || {});
      if (children.length > 0) {
        p.children = children.length === 1 ? children[0] : children;
      }
      if (typeof type === 'function') { type(p); }
      return { type, props: p };
    },
    useState() {
      const v = useStateValues[useStateIndex % useStateValues.length];
      useStateIndex++;
      return [v, function () {}];
    },
    useEffect(fn) { fn(); return function () {}; },
  };
  const stub = function () { return null; };
  const DFL = {
    PanelSection: stub, PanelSectionRow: stub, ButtonItem: stub, TextField: stub,
    definePlugin(fn) {
      state.plugin = fn({
        callPluginMethod(name, args) {
          state.calls.push([name, args]);
          const results = {
            get_settings: { settings: { itadKey: initialKey } },
            get_db_info: { info: {} },
            injector_status: { status: { running: true, appid: '', lastError: '' } },
            update_settings: { ok: true, autoUpdate: false, nextUpdate: '2026-12-18T12:00' },
            set_auto_update: { ok: true, autoUpdate: true },
            update_progress: { running: false, phase: '' },
            update_all: { ok: true, results: {} },
            open_external_url: { ok: true, method: 'steam-browser' },
          };
          return Promise.resolve({ success: true, result: results[name] || {} });
        },
      });
      return state.plugin;
    },
    staticClasses: { Title: 'title' },
  };

  new Function('DFL', 'SP_REACT', code)(DFL, React);
  if (!state.plugin || !state.plugin.content || !state.plugin.title) {
    throw new Error('definePlugin 结构异常');
  }
  state.tree = state.plugin.content.type(state.plugin.content.props);
  return state;
}

function walk(node, fn) {
  if (!node || typeof node !== 'object') { return; }
  fn(node);
  if (node.props && node.props.children) {
    (Array.isArray(node.props.children) ? node.props.children : [node.props.children]).forEach(c => walk(c, fn));
  }
}

function nodeText(node) {
  let out = '';
  walk(node, function (n) {
    if (typeof n === 'string') { out += n; }
    if (n.props && typeof n.props.children === 'string') { out += n.props.children; }
  });
  return out;
}

// 场景 1：未配置 key —— 应有渐变申请卡片，点击跳转官网，且显示输入框
const s1 = run('');
const names = s1.calls.map(c => c[0]);
['get_settings', 'get_db_info', 'update_settings', 'injector_status'].forEach(n => {
  if (names.indexOf(n) < 0) { throw new Error('缺少初始化调用：' + n); }
});
let applyClicked = false;
walk(s1.tree, function (node) {
  const props = node.props || {};
  if (!applyClicked && props.onClick && nodeText(node).indexOf('免费申请 ITAD API Key') >= 0) {
    applyClicked = true;
    props.onClick();
  }
});
if (!applyClicked) { throw new Error('未找到渐变样式的 API Key 申请卡片'); }
if (nodeText(s1.tree).indexOf('API Key 已配置') >= 0) {
  throw new Error('未配置 key 却显示「已配置」');
}

// 场景 2：已配置 key —— 应显示「已配置」徽章与脱敏，不再出现空输入框
const s2 = run('abcd1234efgh5678');
const t2 = nodeText(s2.tree);
if (t2.indexOf('API Key 已配置') < 0) { throw new Error('已配置 key 未显示「已配置」徽章'); }
if (t2.indexOf('abcd••••5678') < 0) { throw new Error('已配置 key 未脱敏显示'); }
if (t2.indexOf('修改 Key') < 0) { throw new Error('缺少「修改 Key」入口'); }

// 场景 3：更新区应只有「自动更新 / 手动更新」两个卡片，不再有单独的 XGP/Epic 按钮
let refreshButtons = 0;
let svgIcons = 0;
let autoCard = null;
let manualCard = null;
walk(s2.tree, function (node) {
  const props = node.props || {};
  if (props.className === 'sip-refresh-btn') {
    refreshButtons++;
    if (props.role !== 'button') { throw new Error('更新卡片缺少 role=button'); }
    const text = nodeText(node);
    if (text.indexOf('自动更新') >= 0) { autoCard = node; }
    if (text.indexOf('手动更新') >= 0) { manualCard = node; }
  }
  if (node.type === 'svg') { svgIcons++; }
});
if (refreshButtons !== 2) { throw new Error('更新卡片数量异常：' + refreshButtons); }
if (svgIcons < 2) { throw new Error('更新卡片缺少内联 SVG 图标：' + svgIcons); }
if (!autoCard || !manualCard) { throw new Error('缺少自动更新或手动更新卡片'); }
if (t2.indexOf('更新 XGP') >= 0 || t2.indexOf('更新 Epic') >= 0) {
  throw new Error('旧的单独更新按钮未移除');
}
if (t2.indexOf('每周五 12:00') < 0 || t2.indexOf('游戏库 / XGP / Epic') < 0) {
  throw new Error('自动更新卡片缺少说明');
}

// 场景 4：点击自动更新开关应持久化设置，点击手动更新应触发三库更新
autoCard.props.onClick();
manualCard.props.onClick();

setTimeout(function () {
  const openCalls = s1.calls.filter(c => c[0] === 'open_external_url');
  if (!openCalls.length) { throw new Error('申请卡片未触发 open_external_url'); }
  const url = openCalls[0][1] && openCalls[0][1].url;
  if (!url || url.indexOf('isthereanydeal.com/apps/my') < 0) {
    throw new Error('API Key 链接错误：' + url);
  }
  const autoCall = s2.calls.filter(c => c[0] === 'set_auto_update');
  const manualCall = s2.calls.filter(c => c[0] === 'update_all');
  if (!autoCall.length || autoCall[0][1].enabled !== true) {
    throw new Error('自动更新开关未触发 set_auto_update');
  }
  if (!manualCall.length) { throw new Error('手动更新未触发 update_all'); }
  console.log('OK: 设置面板、自动/手动更新卡片、API Key 状态与跳转均通过 (' + url + ')');
  process.exit(0);
}, 50);
