# decky-GameInfo

Steam Deck / Decky 插件：打开 Steam 商店游戏详情页时，在页面顶部插入一张可收缩的速查面板，显示四项信息：

1. **史低价格** — ITAD 国区实时查询，当前价高于史低时红字提示
2. **是否已在游戏库** — 含家庭共享库，命中家庭库会单独标注
3. **是否在 XGP 会员库** — 内置 Game Pass 目录
4. **Epic 是否曾免费** — NerdZap Epic 免费赠送历史（2018 至今，含 Steam appid）

## 设计要点

- **面板通过本地 CDP 注入**：Decky 前端运行在 `steamloopback.host`，与商店页是独立 CEF 进程，无法直接访问商店 DOM。后端连接 `127.0.0.1:8080`，只从页面读取 appid 和少量标题节点，再把面板插到 `.responsive_page_template_content` 顶部。
- **史低按需查询**：打开某个游戏页时只查这一款游戏（15 分钟内存缓存），不扫描整库生成价格表。
- **库判定走内置数据**：Steam 客户端库（`appStore.m_mapApps`）+ `dynamicstore/userdata` 区分本人 / 家庭库；客户端库不可用时回退 `localconfig.vdf` + `librarycache/*.json`。
- **匹配优先级**：所有库先按 Steam appid 精确匹配，未命中再按游戏名称模糊匹配（相等 / 包含 / 高相似度，短词不参与包含以防误报）；Epic 库中无 appid 的记录只保留名称供此回退路径使用。
- **单文件后端**：注入器代码内联在 `main.py`，因为 Decky 安装目录不允许新增文件，只能覆盖已有文件。
- **仅用 Python 标准库**，HTTPS 显式使用系统 CA，避免 Decky 内嵌 certifi 失效。

> 插件内部标识统一为 `decky-GameInfo`：`plugin.json` 的 `name`、zip 根目录、安装目录、数据目录均使用同一名称。从零安装的用户无需任何额外配置。

## 安装

1. 安装 Decky Loader。
2. 直接下载最新版预编译包：[decky-GameInfo.zip](https://github.com/jmac1990cn/Decky-Gameinfo/releases/download/latest/decky-GameInfo.zip)；或运行 `python3 package.py` 自行生成。该文件由 GitHub Actions 在每次 `main` 更新后自动构建并覆盖，始终对应最新代码。
3. 解压到 `~/homebrew/plugins/decky-GameInfo/`，目录下直接包含 `plugin.json`、`main.py`、`dist/index.js`、`db/`。
4. 重载 Decky，在快速访问菜单中看到「⚡ 游戏速查」。

## 使用

1. 打开快速访问菜单 →「游戏速查」。
2. 没有 ITAD API Key 时，点击渐变卡片跳转官网免费申请；填好后点「保存并启用」。已配置时只显示脱敏 key 和「修改 Key」入口。
3. 打开任意 Steam 商店游戏详情页，页面顶部出现速查面板；点击标题栏可收缩，状态会被记住。
4. 库更新区只有两个选项：
   - **自动更新**（默认开启）：每周五 12:00（本机时间）自动更新 Steam 游戏库、XGP、Epic；错过时间后下次启动会补跑一次，卡片上显示下次执行时间，点一下即可关闭/开启。
   - **手动更新**：点后立即更新上述三个库，面板实时显示当前阶段（游戏库 / XGP / Epic）。Epic 从 NerdZap 单次抓取即可完成，无需 ITAD key。

## 数据源

| 功能 | 来源 | 更新方式 |
|---|---|---|
| 史低价格 | ITAD `/lookup/id/shop/61/v1` + `/games/prices/v3?country=CN&shops=61` | 打开游戏页实时查询，需 key |
| 游戏库 | Steam 客户端 `appStore.m_mapApps`（`app_type=1`，排除附属条目）+ `dynamicstore/userdata` | 首次自动同步；之后每周五 12:00 自动更新或点「手动更新」 |
| XGP | 内置 631 条目录 + `catalog.gamepass.com` | 每周五 12:00 自动更新 / 「手动更新」，与内置库合并去重 |
| Epic 免费 | [NerdZap Epic Giveaway History](https://nerdzap.com/free-games/epic/history)（内置 629 条快照：530 含 appid + 99 仅名称） | 每周五 12:00 自动更新 / 「手动更新」，无需 key，单次请求约 3 秒 |

数据文件保存在 `~/homebrew/data/decky-GameInfo/`，更新插件不会丢失。

## 目录结构

```text
decky-GameInfo/
├── plugin.json          # Decky 插件元数据（无 api_version，legacy 调用）
├── package.json         # 项目元数据与脚本
├── main.py              # 后端：CDP 注入器 + 库查询 + 面板渲染，纯标准库
├── src/index.js         # 前端源码（ES5 风格，无需构建工具）
├── dist/index.js        # 前端 bundle，由 build.sh 从 src 复制
├── db/xgp.json          # 内置 Game Pass 目录
├── db/epic_free.json    # 内置 Epic 免费赠送历史（NerdZap）
├── tests/               # 后端 / 前端离线测试
├── build.sh             # 同步 src → dist 并检查语法
├── package.py           # 生成 Decky 插件 zip
├── releases/            # 预编译安装包，可直接下载安装
└── LICENSE              # MIT
```

## 开发

```bash
bash build.sh          # 同步前端并做语法检查
bash tests/run.sh      # 运行全部离线测试
python3 package.py     # 生成安装包
```

## 已知限制

- 商店页 appid 从 URL 读取；年龄验证拦截页（`/agecheck/`）不注入面板。
- 内置 XGP 目录为 Game Pass 主机全量目录，未区分 PC 阵容。
- ITAD 的 `storeLow` 不含发生日期，面板只显示金额与当前价。
- 未配置 ITAD key 时仅史低显示「暂无数据」，游戏库、XGP、Epic 免费判定均不受影响。
- 史低实时查询依赖本机可访问 ITAD API，失败时回退内置价格库（若有）；Epic 免费依赖 NerdZap，失败时回退内置 `db/epic_free.json`。
- NerdZap 中未关联 Steam appid 的赠送记录（合集版、无 Steam 页游戏等）按名称入库，只保留名称与免费次数。打开商店页时优先按 appid 匹配，appid 未命中再按游戏名称模糊匹配（相等、包含或高相似度），因此这类游戏也可能显示「曾免费」。

## License

MIT © 2026 Wang
