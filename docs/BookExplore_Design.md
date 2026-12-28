# 书籍探索技术方案

- 版本：v1.4（索引进度增加预估剩余时间显示）
- 作者：架构师
- 日期：2026-12-28
- 状态：待开发
- 范围：书籍详情页的「书籍探索」功能（前端画布组件、后端探索接口、索引服务、数据与性能设计）

## 1. 背景与目标

### 1.1 功能目标

在书籍详情页基于当前书籍打开「书籍探索」窗口，以画布形式从左到右逐层展开关联书籍：

- 一本书向右先展开可探索的维度节点：同作者、同出版社、同分类、同标签、同系列、同译者、书名及简介关键词。
- 点击维度节点继续向右展开该维度下的书籍卡片；点击书籍卡片继续展开它的维度。
- 书籍卡片展示封面、书名、作者名，右上角提供两个小图标：基础信息（基础元信息与格式文件）和打开书籍详情。
- 画布支持逐级展开、回退、每层动态保存最佳视角、缩放（滚轮、按钮、触屏捏合）、平移。
- 支持浅色与深色样式切换。

### 1.2 范围边界

- 不修改书籍元数据，不写入阅读记录与访问记录，不产生下载配额消耗。
- 不新增站点路由，保持 Nuxt 静态导出（`ssr: false` + `nuxt generate`）的现有路由结构；探索窗口作为详情页内的独立浮层窗口存在。
- 探索路径只在当前窗口会话内保留，关闭窗口即清空；不做跨会话的探索历史持久化。
- 管理后台「系统设置 → 服务」提供可选开关「启用书名、目录及简介索引」，开启后由后台服务建立书籍索引并展示状态；关键词维度仅在索引就绪时可用。索引未启用或未就绪时，探索窗口的维度列末尾显示禁用占位节点「关键词 · 无分词（设置中索引未启用）」，其他维度与书籍展开不受影响。

### 1.3 方案概述与关键取舍

| 决策 | 选择 | 备选与否决理由 |
| --- | --- | --- |
| 展示载体 | 详情页内独立全屏浮层窗口，不新增路由 | 不新增路由可避免静态导出的路由配置；独立窗口保证画布独占视口、可关闭回到详情页 |
| 画布内核 | 独立组件 `BookExploreCanvas.vue` + Konva 10.x | 纯 Canvas 2D 需自写命中/动画/文本，成本高；G6 / Cytoscape 面向通用关系图，富卡片与图标命中需大量定制且包体大 |
| 布局模型 | 单条探索路径、每层一列，自研简化 tidy tree | 通用图布局对固定列树冗余；单路径便于回退与视角记忆。多分支并列对比留作后续迭代 |
| 展开结构 | 书 → 维度节点 → 书 交替；维度按固定顺序 | 维度节点先收敛维度值，再展开书单，避免同一层混杂多维度书目 |
| 关键词提取 | 请求时对单本书做 jieba 关键词提取 + 进程内 LRU | 原始需求只要求书名与简介关键词；全库预分词不是必需，且写入后需同步维护 |
| 关键词匹配 | 仅使用后台 FTS5 分词索引，不设按需 LIKE 回退 | 匹配行为单一可解释；未启用或未就绪时关键词维度不可用，以维度列禁用占位节点明确显示「无分词（设置中索引未启用）」或构建状态，避免静默降级造成结果不一致 |
| 索引存储 | MyBooks 自己的 SQLite（FTS5 虚表 + meta 表），不写 calibre 库 | 不改第三方 calibre 库结构；复用现有 SQLAlchemy 数据库与备份路径 |
| 搜索分词 | 索引写入与查询统一 `jieba.cut_for_search` + 停用词过滤 | 复用已有 `jieba` 依赖与既有中文搜索转换能力（OpenCC） |
| 删除清理 | 收敛在 `cascade_delete_book_data`，加外部删除对账兜底 | 项目已有统一级联清理函数，避免各删除入口漂移 |
| 状态持久化 | 探索路径与视角仅保存在窗口内存；索引进度由数据库元信息推导 | 避免跨会话历史带来的接口与存储复杂度；索引不依赖内存游标，可中断续跑 |

## 2. 交互模型

### 2.1 入口与窗口

- 书籍详情页 `app/src/pages/book/[bookid].vue` 的「使用操作区」`book-usage-actions`（与阅读、下载、听书等 chip 并列）新增「书籍探索」chip 按钮：`mdi-graph-outline` 图标 + `$t("book.explore.entry")` 文案，`role="button"`、`tabindex="0"`、支持 Enter/Space 触发，带 `aria-label`。
- 点击后打开覆盖整个视口的独立窗口（固定定位浮层，层级高于顶栏），窗口独占交互；关闭方式：右上角关闭按钮、`Esc`、或再次触发入口按钮。
- 关闭窗口恢复到详情页原滚动位置，不改变详情页状态。
- 窗口由三部分组成：顶部工具栏（标题、面包屑、回退、缩放、适应当前层、主题切换、关闭）、中间画布、DOM 覆盖层（基础信息浮层、悬停工具提示、错误提示）。

### 2.2 层级与节点

画布展示一条主探索路径，每层一列，从左到右排列：

| 层 | 内容 | 说明 |
| --- | --- | --- |
| 第 0 层 | 根书籍卡片 | 当前详情页的书籍 |
| 第 1 层 | 根书的维度节点 | 打开窗口时自动展开 |
| 第 2 层 | 所选维度下的书籍卡片 | 点击维度节点后加载 |
| 第 3 层 | 所选书籍的维度节点 | 点击第 2 层书籍后加载 |
| 第 n 层 | 依此交替 | 书籍节点 → 维度节点 → 书籍节点 |

节点有三种类型：

- 书籍节点（卡片）：封面 `132 × 180`（11:15）、书名最多 2 行、作者 1 行；卡片右上角两个图标按钮：信息 `i`（基础信息）、外跳箭头（打开详情）。点击卡片主体向右展开维度节点。
- 维度节点（胶囊）：维度图标 + 维度名 + 值，例如 `作者 · 余华`；索引就绪时包含 `关键词 · 命运`。点击向右展开该维度下的书籍卡片。
- 关键词占位节点（禁用胶囊）：索引未启用或未就绪时出现在每本书的维度列末尾，虚线边框、不可点击。索引未启用时显示 `关键词 · 无分词`，副文案 `设置中索引未启用`；其他状态按索引状态显示构建中 / 重试中 / 不可用（见 5.3.5）。占位节点不参与展开、不进入面包屑。

路径与回退规则：

- 点击最右层（当前层）的节点，向右追加一列并自动调整到最佳视角。
- 点击左侧任意已有节点，截断它右侧的所有层，回到该节点所在层并将该节点作为新的展开起点；被截断层级的视角记录一并丢弃。
- 工具栏「回退」按钮关闭最右列，恢复到上一层并还原上一层保存的视角。
- 面包屑展示 `根书 → 作者 · 余华 → 书 B → 分类 · 小说`，点击任意一段等价于跳转到对应层。
- 当前书自身不进入自己的维度结果；同一本书可以在不同路径分支下再次作为卡片出现，视为独立节点。

### 2.3 画布操作

| 操作 | 行为 |
| --- | --- |
| 拖拽空白处 / 中键拖拽 | 平移画布，拖动阈值 4px（低于阈值视为点击） |
| 鼠标滚轮 | 以光标位置为锚点缩放，缩放范围 `0.4 ~ 2.0` |
| 触屏双指捏合 | 以双指中点为锚点缩放，单指拖拽平移 |
| 工具栏 `+` / `-` | 以视口中心为锚点缩放 |
| 工具栏「适应当前层」/ 双击空白 | 重新计算当前层最佳视角 |
| 卡片信息图标 | 打开 DOM 基础信息浮层（基础元信息 + 格式文件列表） |
| 卡片打开详情图标 | 关闭探索窗口并跳转 `/book/{id}`；`Ctrl/Cmd` 点击或鼠标中键在新标签页打开 |
| 工具栏主题按钮 | 在浅色 / 深色之间切换探索窗口外观，不修改站点主题设置 |
| `Esc` | 关闭窗口；信息浮层打开时先关闭浮层 |
| `Backspace` | 回退一层 |

## 3. 技术选型

### 3.1 画布渲染方案评估

| 方案 | 渲染方式 | 与本需求匹配度 | 结论 |
| --- | --- | --- | --- |
| Konva 10.x | Canvas 2D 场景图（Stage/Layer/Group/Rect/Image/Text/Path），内置事件命中与变换 | 高：卡片、封面、图标、连线都可直接绘制，命中与层级完备；列树布局与相机由组件自研 | 采用 |
| 纯 Canvas 2D | 原生绘图 API | 中：零依赖，但命中检测、文本测量与截断、动画、DPR 适配全部手写，代码量约千行以上 | 备选 |
| AntV G6 | Canvas / WebGL 图引擎 | 中低：树布局成熟，但富卡片节点与图标命中需自定义节点类，包体大、版本 API 变动频繁 | 不采用 |
| Cytoscape.js | Canvas 图引擎 | 低：节点以背景图与标签为主，卡片级内容依赖 HTML 覆盖层，失去 canvas 性能优势；固定列树不需要其通用布局 | 不采用 |
| Sigma.js | WebGL 图渲染 | 低：面向大规模网络图，节点为点/图片，不适合富卡片与操作图标 | 不采用 |
| DOM / SVG 方案（Vue Flow、Mind Elixir 等） | DOM / SVG 节点 | 低：节点模板易写，但几百节点后布局与重绘开销明显，不符合 canvas 动态展示要求 | 不采用 |

### 3.2 选型结论

- 前端规划独立组件 `BookExploreCanvas.vue`，以 Konva（当前 npm 最新版本 `10.14.0`）作为 Canvas 2D 场景图内核；承载卡片、封面、文本、图标、连线、相机变换与命中测试。
- 业务逻辑（数据请求、路径（层级）状态、i18n、信息浮层）放在窗口壳组件与 composable 中，画布组件不依赖接口与路由，便于单独测试与复用。
- 画布与 Konva 采用动态 `import("konva")` 按需加载，不进入首屏 bundle；探索窗口组件在详情页用 `defineAsyncComponent(() => import("~/components/BookExploreWindow.vue"))` 引入，避免被 Nuxt 自动导入打回首屏 chunk。
- 后端关键词提取复用项目已有依赖 `jieba`（已在 `requirements.txt`，启动预热见 `webserver/services/warmup.py` 的 `_jieba`）。

## 4. 前端设计

### 4.1 文件规划

| 文件 | 职责 |
| --- | --- |
| `app/src/pages/book/[bookid].vue` | 新增「书籍探索」入口按钮、异步加载并挂载 `BookExploreWindow` |
| `app/src/components/BookExploreWindow.vue` | 独立窗口壳：工具栏、面包屑、缩放/回退/主题/关闭、键盘处理、DOM 浮层（信息卡、tooltip、错误提示） |
| `app/src/components/book-explore/BookExploreCanvas.vue` | 独立画布组件：Konva 初始化、渲染节点与连线（含关键词占位节点）、相机、命中测试、视角记忆；通过 props/events 与外部通信 |
| `app/src/components/book-explore/exploreLayout.js` | 列宽计算、树的后序布局、包围盒与最佳视角参数计算 |
| `app/src/components/book-explore/exploreCamera.js` | 世界坐标与屏幕坐标变换、锚点缩放、平移动画、每层视角存取 |
| `app/src/components/book-explore/exploreScene.js` | Konva 场景节点的创建/复用/主题配色、封面与文字资源、图标路径、连线绘制 |
| `app/src/components/book-explore/ExploreInfoPopover.vue` | 基础信息浮层 DOM 组件（元信息 + 格式文件列表） |
| `app/src/utils/formatDuration.js` | `formatEta(seconds, t)` 将秒数格式化为本地化剩余时间，设置页状态块与探索占位节点共用 |
| `app/src/composables/useBookExplore.js` | 列状态与展开/回退/跳转逻辑、接口请求与请求去重、书籍摘要内存缓存、`keyword_status` 占位节点生成与索引就绪轮询 |
| `app/src/pages/admin/settings.vue`（及可选的 `BookExploreIndexStatus.vue`） | 「系统设置 → 服务」新增索引开关与状态展示块（轮询索引状态接口） |
| `app/locales/{zh,zh-TW,en}.json` | 新增 `book.explore.*` 与索引相关 `settings.*` 文案（三语同步） |

### 4.2 画布组件接口

`BookExploreCanvas.vue` 只负责渲染与画布交互，不发起请求、不处理 i18n、不依赖路由：

```js
props: {
  columns: Array,        // [{ level, nodes: Node[] }]
  edges: Array,          // [{ from: nodeKey, to: nodeKey }]
  currentLevel: Number,  // 当前最右层
  theme: String,         // 'light' | 'dark'
  loadingKeys: Array,    // 加载中的节点 key
},
emits: ['node-click', 'action-click', 'hover', 'background-dblclick'],
expose: {
  goToLevel(level, { restore = true } = {}), // 回退/跳转并恢复该层视角
  fitLevel(level, { animate = true } = {}),  // 计算并应用该层最佳视角
  zoomBy(factor),                            // 以视口中心缩放
  getViewport(level),
},
```

节点数据由父组件组装为渲染字段：书籍节点含 `title`、`author`、`coverThumb`、`actions: [{ key: 'info', label }, { key: 'open', label }]`；维度节点含 `dimension`、`label`、`value`；占位节点含 `label`、`hint`、`status`（`disabled / idle / building / retrying / error`）、`progress`、`etaSeconds` 与 `clickable: false`。这样 tooltip 文案、图标提示都由父组件按 i18n 注入，维度图标由 `dimension` 键映射到内置 SVG glyph。

### 4.3 数据模型

列与节点均为普通对象，画布内部只有一份不可变快照：

```js
// 列
{ level: 2, parentKey: 'dim:author:余华@1', nodes: [Node, ...] }

// 书籍节点
{
  key: 'book:15@2',
  type: 'book',
  bookId: 15,
  title: '许三观卖血记',
  author: '余华',
  coverThumb: '/get/thumb_240_320/15.jpg?t=...&size=240x320',
  summary: { publisher, category, rating, series, formats, ... }, // 列表接口返回值，供信息浮层秒开
  metaLoaded: false,
}

// 维度节点
{
  key: 'dim:author:余华@1',
  type: 'dimension',
  dimension: 'author',
  value: '余华',
  label: '同作者',
  total: null,
}

// 关键词占位节点（不可点击）
{
  key: 'placeholder:keyword@1',
  type: 'placeholder',
  status: 'disabled',            // disabled / idle / building / retrying / error
  label: '关键词 · 无分词',
  hint: '设置中索引未启用',
  progress: 0,
  etaSeconds: null,               // 仅 building / retrying 且 pending > 0 时可能为整数
  clickable: false,
}
```

- 节点 key 在单层内唯一：`book:{bookId}@{level}`、`dim:{dimension}:{value}@{level}` 或 `placeholder:keyword@{level}`。
- 展开状态由 `columns` 长度与 `currentLevel` 表达，不再单独维护 `expanded` 布尔值。
- 节点对象使用 `markRaw`/冻结，不放进 Vue 深度响应式；Konva 对象也不进入响应式系统（Vue 3 对深层对象代理会影响帧率）。

### 4.4 布局算法

布局常量：

| 常量 | 值 | 说明 |
| --- | --- | --- |
| `CARD_W` | 132 | 书籍卡片宽（封面 132×180 + 文字区） |
| `CARD_H` | 236 | 书籍卡片高 |
| `DIM_W` | 176 | 维度节点宽（超长值截断） |
| `DIM_H` | 44 | 维度节点高 |
| `COL_GAP` | 72 | 列间距 |
| `ROW_GAP` | 16 | 同列节点垂直间距 |
| `PADDING` | 48 | 最佳视角视口内边距 |

计算步骤：

1. 每层列宽取该层所有节点宽度的最大值；第 0 列 `x = 0`，第 d 列 `x = x[d-1] + width[d-1] + COL_GAP`。
2. 简化版 tidy tree：对整棵树做后序遍历，叶子节点依次分配到垂直游标（每次累加 `node.height + ROW_GAP`）；内部节点先布局子节点，再把自身 `y` 设为第一个子节点中心与最后一个子节点中心的中点减去自身高度一半。
3. 节点在列内按接口返回顺序排列；同一本书的维度节点按固定顺序：作者 → 出版社 → 分类 → 标签 → 系列 → 译者 → 关键词。
4. 位置变化使用 220ms `easeOutCubic` 补间；新增节点从父节点位置轻微偏移并淡入（`opacity 0 → 1`，`scale 0.96 → 1`）；`prefers-reduced-motion: reduce` 时直接落位。
5. 连线绘制：父节点右侧中点 → 子节点左侧中点的三次贝塞尔曲线，控制点取水平方向 50% 处；不带箭头，颜色随主题变化。

### 4.5 相机与最佳视角

- 变换关系：`screenX = worldX * scale + tx`，`screenY = worldY * scale + ty`；相机状态 `{ tx, ty, scale }`。
- 缩放范围：`MIN_SCALE = 0.4`，`MAX_SCALE = 2.0`。
- 每层视角存储：`viewports: Map<level, { tx, ty, scale, auto, viewportW, viewportH }>`，保存在画布组件内部。
- `fitLevel(level)` 计算最佳视角：
  1. 取该层节点包围盒，并并入其父节点（若存在），保证展开来源与结果同屏可见。
  2. `fitScale = min((viewportW - 2 * PADDING) / bboxW, (viewportH - 2 * PADDING) / bboxH)`。
  3. `scale = clamp(fitScale, 0.6, 1.25)`；书单列过长时以 0.6 下限显示并垂直居中，由用户平移查看，避免卡片缩到不可读。
  4. 以包围盒中心对齐视口中心，得到 `tx`、`ty`，标记 `auto = true`。
- 视角保存时机：
  - 当前层相机每次变化（平移结束、缩放结束，节流 100ms）写回 `viewports[currentLevel]`，标记 `auto` 是否仍为自动适配。
  - 展开下一层前，先将当前相机写入当前层，再对新层执行 `fitLevel`。
  - 回退或面包屑跳转时，若 `viewports[level]` 存在则以 200ms 动画恢复，否则重新 `fitLevel`。
- 窗口尺寸变化（`ResizeObserver`）：当前层 `auto = true` 时重新 `fitLevel`；否则保持视口中心对应的世界坐标不动，仅调整 `tx/ty`。
- 滚轮缩放保持光标下世界坐标不变：`tx' = px - (px - tx) * (scale' / scale)`；工具栏按钮以视口中心为锚点。
- 预设视角按钮：工具栏显示当前缩放百分比（点击可重置为 100%）。

### 4.6 交互与命中检测

- 相机变换应用在 Konva `Stage` 的 `x/y/scale` 上，所有节点直接使用世界坐标绘制。
- 拖拽平移由 `Stage` 的 pointer 事件实现：`pointerdown` 记录起点，移动超过 4px 进入拖拽，`pointerup` 未超过阈值则按点击处理；指针捕获用 `setPointerCapture`，支持触屏双指捏合（维护活跃指针 Map）。
- 节点命中使用 Konva 自带命中图：每个节点是 `Konva.Group`，挂 `nodeKey` 属性；`click/tap` 事件触发 `node-click`。图标按钮是节点内的子 Group，监听自身 `click/tap` 并设置 `e.cancelBubble = true`，触发 `action-click({ nodeKey, action })`。
- 悬停：绘制高亮描边与指针手型；悬停 400ms 后在 DOM 层显示 tooltip（标题完整文本、作者、图标说明），画布通过 `hover` 事件上报屏幕坐标。
- 加载中节点：在维度节点/书卡片上叠加旋转指示或骨架占位（由 `loadingKeys` 驱动）；请求失败显示重试按钮节点或错误提示。
- 关键词占位节点：仅渲染、hover 与悬停说明，不触发 `node-click`、不改变相机与层级；参与列宽与垂直布局，与维度节点同列末尾排列。
- 请求竞态与超时：每次展开请求携带递增令牌，回退/截断/快速切换节点后返回的过期响应直接丢弃；单请求超时 10 秒提示重试；同一 `(dimension, value)` 并发请求合并去重。
- 触屏：单指平移、双指捏合缩放、轻点展开；`touch-action: none` 防止页面滚动干扰画布。
- 键盘：工具栏与浮层为原生按钮并支持 Tab 焦点循环；`Esc` 关闭浮层或窗口，`Backspace` 回退，`+/-` 缩放，`0` 适应当前层，方向键平移视口。

### 4.7 封面与文本渲染

- 封面使用缩略图接口 `thumb`（`/get/thumb_240_320/{id}.jpg?t={ts}&size=240x320`），132px 卡片在 DPR 2 下约 264px，缩略图接近且流量可控；加载前绘制与主题一致的圆角占位块。
- 图片缓存：`Map<url, { img, state }>` + LRU 上限 120；加载并发上限 4；加载完成后 `layer.batchDraw()`，加载失败保持占位并记录日志。
- 跨域约束：站点配置 `static_host` 时封面走 CDN 域名，绘制到 canvas 会让画布被标记为 tainted。探索画布内不调用 `getImageData`、`toDataURL`、`Konva` 滤镜等需要读像素的能力（裁剪用圆角几何而非滤镜），避免跨域封面触发安全异常；如后续必须读像素，再为封面接口补 CORS 头。
- 文本：书名最多 2 行、超出省略号（中文按字符断行，英文按词优先），作者 1 行省略；字体栈从 `getComputedStyle(document.body).fontFamily` 读取，保证与站点字体一致（MiSans 等）。
- 文本测量结果按 `文本|字号|字重|最大宽度` 缓存（上限 1000 条），避免每帧重复 `measureText`。
- 圆角跟随站点外观设置：读取 `--at-radius-card` / `--at-radius-control`（由 `design-system.css` / `appearance.css` 定义）解析为像素值，卡片用 `--at-radius-card`（默认 12px），维度节点与按钮用 `--at-radius-control`（默认 8px）；解析失败回退 8px，与 `BookCards` 一致。
- 图标：画布内的图标统一使用固定 SVG path 常量经 `Konva.Path` 绘制（卡片操作：信息、打开详情；维度节点：作者、出版社、分类、标签、系列、译者、关键词共 7 个 glyph，集中在 `exploreScene.js` 的 `EXPLORE_ICONS` 常量中），不依赖图标字体在 canvas 中的加载时机；工具栏、浮层等 DOM 图标仍走现有 MDI 子集。

### 4.8 主题

画布读取站点主题 token（复用 `app/src/utils/designTokens.js` 的 `readToken` 读取 `--at-*` 变量），主题切换时重新计算配色并批量重绘：

| 元素 | token（`app/src/assets/css/design-system.css`） | 浅色示例值 | 深色示例值 |
| --- | --- | --- | --- |
| 窗口 / 画布背景 | `--at-bg-page` | `#ffffff` | `#191919` |
| 卡片 / 浮层背景 | `--at-bg-surface` / `--at-bg-elevated` | `#ffffff` | `#202020` |
| 点阵背景 | `--at-bg-pattern-dot`（外层 `appearance.css` 的 `data-bg-pattern` 机制） | `rgba(128,128,128,0.18)` | 同左，随主题背景呈现 |
| 卡片边框 | `--at-border` | `#e5e3df` | `rgba(255,255,255,0.11)` |
| 主文字 | `--at-text-primary` | `#1a1a1a` | `#ededed` |
| 次文字 | `--at-text-secondary` | `#5d5b54` | `#b5b2ab` |
| 主色 / 悬停描边 | `--at-color-primary`（深色文字强调 `--at-color-primary-text`） | `#1976D2` | `#1976D2` / `#82b4e8` |
| 连线 | `--at-border-strong` 或 `--at-border` 与背景 mix | `#c8c4be` | `rgba(255,255,255,0.2)` |
| 维度节点底色 | `color-mix(in srgb, var(--at-color-primary) 10%, var(--at-bg-surface))` | 浅蓝底 | 深蓝灰底 |
| 关键词占位节点 | 背景 `--at-bg-subtle`、虚线边框 `--at-border-strong`、文字 `--at-text-secondary` | 浅灰底虚线 | 深灰底虚线 |
| 卡片 / 维度圆角 | `--at-radius-card` / `--at-radius-control` | 12px / 8px | 12px / 8px |

- 画布配色通过 `readToken()` 读取上表变量（外部可覆盖的 `--at-*` 变量带文档化回退值），主题切换时重新计算并批量重绘。
- 默认初始值取站点当前主题（`$vuetify.theme.global.current.dark`，与 `BookListCard.vue` 等现有组件一致）；站点主题变化时若用户未在窗口内手动切换，跟随站点变化。
- 窗口工具栏的主题按钮切换本地 `theme`（`light` / `dark`），不写回站点设置，关闭窗口即失效。
- 画布背景点阵由外层容器 CSS 绘制（复用 `--at-bg-pattern-dot`），不占用 canvas 重绘。

### 4.9 性能策略

- 渲染分层：连线层 `listening(false)`、节点层（可交互）、覆盖层（悬停/动画）；每帧合并为一次 `batchDraw`。
- 视口裁剪：按列计算屏幕包围盒，完全在视口外的列整组 `visible(false)`，只绘制可见列。
- 节点复用：按节点 key 建立索引做增量 diff，已有节点只更新属性与位置，不销毁重建。
- DPR 上限：`Konva.pixelRatio = Math.min(window.devicePixelRatio, 2)`。
- 限制规模：单层书单默认 12 本、单页最多 60 本（提供「加载更多」节点）；每本书维度节点最多 16 个；画布总节点软上限 400，超过后回退/截断旧层或提示用户。
- 列表页返回的书籍摘要直接供卡片与信息浮层复用，避免点击信息图标时重复请求。
- 异步与缓冲：Konva 动态导入；封面图片请求并发 ≤ 4；滚动/缩放只操作相机属性，不触发 Vue 响应式更新。

### 4.10 可访问性

- 窗口内工具栏、信息浮层、提示均为 DOM 元素，具备 `aria-label`、焦点样式与焦点循环；打开窗口时焦点移入关闭按钮，关闭后焦点回到详情页入口按钮。
- 画布节点无法直接进入 DOM 焦点序列：通过 `aria-live="polite"` 播报「已展开作者：余华，找到 12 本书」「已回退到上一级」等状态；所有全局操作提供等价的 DOM 按钮与快捷键。
- 遵循 `prefers-reduced-motion`，关闭节点与相机补间动画。

### 4.11 详情页集成与 i18n

- 详情页新增状态 `exploreOpen`，入口按钮点击置为 `true`；`BookExploreWindow` 使用 `defineAsyncComponent` 异步加载，首次打开时才拉取窗口与 Konva chunk。
- 窗口接收 `:book="book"`（详情页已加载的书籍对象，含 `id/title/author/img/thumb` 等），根节点直接由它构造，无需额外请求即可显示根书卡片；打开时并行请求根书维度列表。
- i18n 新增 `book.explore.*`：`title`、`entry`、`close`、`back`、`fitLevel`、`zoomIn`、`zoomOut`、`toggleTheme`、`dimension.{author,publisher,category,tag,series,translator,keyword}`、`keywordPlaceholder.{disabled,idle,building,retrying,error}.{title,hint}`、`keywordPlaceholder.adminTip`、`eta.{seconds,minutes,minutesSeconds,hours,hoursMinutes,days,daysHours,moreThanDays,calculating}`、`action.{info,open}`、`info.{publisher,pubdate,category,tags,series,isbn,rating,translators,languages,formats,fileSize,description}`、`empty`、`loadFailed`、`retry`、`loadMore`、`loading`、`levelAria`。文案需同步写入 `zh.json`、`zh-TW.json`、`en.json`。

## 5. 后端设计

### 5.1 模块与路由

- 新增服务 `webserver/services/book_explore_service.py`，类 `BookExploreService`，负责维度提取、关键词提取与匹配、书单查询、信息汇总。
- 新增服务 `webserver/services/book_explore_index_service.py`，类 `BookExploreIndexService`，负责书名 / 目录 / 简介索引的后台构建、断点续跑、增量更新与状态查询。
- 新增 handler 模块 `webserver/handlers/book_explore.py`，注册三条书籍探索只读路由、两条索引状态路由与两条管理员索引维护路由（重建 / 清空）；在 `webserver/main.py` 的 handlers 列表与 `app_routes` 中增加一行（沿用 `book_review` 等独立 handler 文件的接入方式），不改动 `webserver/handlers/book.py`。
- 在 `webserver/models.py` 新增 ORM 模型 `BookExploreIndexMeta`（`book_explore_index_meta`）并加入 `_NEW_TABLES_AUTO_ENSURE` 随启动自动建表；FTS5 虚表 `book_explore_fts` 由索引服务在 `init_app()` 用原生 DDL 创建并探测可用性（见 5.4.2）。
- 设置键 `ENABLE_BOOK_EXPLORE_INDEX` 需要三处服务端登记：`webserver/settings.py` 默认值、`webserver/base/setting_saver.py::ADMIN_SETTING_KEYS`、`AdminSettings.post` 的 `setdefault` 保留（见 5.4.1）。
- 在 `webserver/services/background_service.py` 增加任务类型 `SERVICE_TYPE_BOOK_EXPLORE_INDEX = "book_explore_index"`，让索引构建与单书更新在顶栏后台任务中可见。

| 路由 | Handler | 说明 |
| --- | --- | --- |
| `GET /api/book/([0-9]+)/explore/dimensions` | `BookExploreDimensions` | 返回根书摘要与该书的维度节点列表 |
| `GET /api/book/([0-9]+)/explore/books` | `BookExploreBooks` | 按维度值分页返回书籍卡片摘要 |
| `GET /api/book/([0-9]+)/explore/info` | `BookExploreInfo` | 返回基础元信息与格式文件列表（信息浮层用） |
| `GET /api/admin/book-explore/index/status` | `AdminBookExploreIndexStatus` | 管理员查看索引开关、构建进度、失败信息与更新时间 |
| `GET /api/book-explore/index/status` | `BookExploreIndexStatus` | 探索窗口轮询关键词索引可用性（仅返回 enabled / state / progress / eta_seconds / available，无管理字段） |
| `POST /api/admin/book-explore/index/rebuild` | `AdminBookExploreIndexRebuild` | 管理员清空并重新触发全量索引构建（要求索引开关开启且 FTS5 可用） |
| `POST /api/admin/book-explore/index/clear` | `AdminBookExploreIndexClear` | 管理员清空索引数据并持久化关闭索引开关 |

所有接口复用 `BaseHandler` 的 `@js` 输出包装、`_can_access_book(self, book_id, "any")` 访问校验（状态接口用管理员校验）与项目 i18n `_()`。

### 5.2 维度规则

| dimension | 节点值来源 | 节点生成规则（单本书） | 书单查询依据 |
| --- | --- | --- | --- |
| `author` | `book.authors` | 每个作者一个节点；跳过空值、`Unknown`、`未知`、`佚名`；最多 3 个 | `books_authors_link` + `authors.name` |
| `publisher` | `book.publisher` | 非空且非 `Unknown` 时 1 个 | `books_publishers_link` + `publishers.name` |
| `category` | `#category` 自定义列 | 非空时 1 个 | `custom_column_{colnum}` + `books_custom_column_{colnum}_link` |
| `tag` | `book.tags` | 按原顺序取最多 4 个标签 | `books_tags_link` + `tags.name` |
| `series` | `book.series` | 非空时 1 个 | `books.series` + `series.name` |
| `translator` | `#translators` 自定义列 | 按逗号拆分译者名，每个译者一个节点，最多 3 个 | 自定义列 link 表按逗号拆分后精确比对（复用 `get_translators_map` 口径） |
| `keyword` | 书名 + 简介纯文本 | 仅在索引就绪（`enabled && state == ready && pending == 0`）时由 jieba 提取最多 6 个关键词，每个关键词一个节点；未就绪时返回 `keyword_status`，由前端渲染禁用占位节点 | 匹配目标为书名 / 目录 / 简介，走 FTS5 分词索引（见 5.3） |

- 维度节点顺序固定为：作者、出版社、分类、标签、系列、译者、关键词；跨语言文案由前端根据 `key` 映射，接口返回 `key` 与 `value`，并附带中文兜底 `label`。
- 节点总数上限 16；无可用值的维度不返回节点。

### 5.3 关键词提取与匹配

#### 5.3.1 数据前提与可用条件

- 书库中现有数据只有 `books.title`、`#catalog` 与 `comments.text` 原文，没有预存的分词或索引数据。
- 关键词维度只在后台索引就绪（`enabled && state == ready && pending == 0`）时提供，关键词书单匹配统一查询 FTS5 分词索引（见 5.3.3、5.4），不设按需 LIKE 回退。
- 索引未启用或未就绪时，`/explore/dimensions` 不返回关键词维度节点，返回 `keyword_status` 供前端在维度列末尾渲染禁用占位节点（状态与文案见 5.3.5、6.1）。
- 索引就绪时，源书关键词仍在请求时按 5.3.2 实时提取（读取书的 title 与简介原文，不依赖索引行；索引只负责目标书匹配）。

#### 5.3.2 提取规则

提取入口（`BookExploreService.extract_keywords(book)`），仅在索引就绪时调用：

1. 纯文本预处理：`comments` 为清洗过的 HTML，先去除标签与实体（`re.sub` 去标签 + `html.unescape`），截取前 1200 字符。
2. 书名单独处理，避免简介关键词挤掉书名信息：
   - 清理纯标点与版本噪音（书名号、`第X版`、`修订版`、`典藏版`、`全X册`、`套装`、`合集` 等），保留副标题。
   - `jieba.analyse.extract_tags(clean_title, topK=4, allowPOS=("n","nr","ns","nt","nz","vn","an","eng","l","i"))`，按 5.3.4 过滤后最多取 2 个，且剔除与作者名相同的词（作者已有独立维度节点）。
   - 2 字书名（如《活着》《围城》）按长度 ≥ 2 保留；1 字书名或无有效词时不产生书名关键词。
3. 简介提取：`jieba.analyse.extract_tags(comments_text, topK=12, allowPOS=("n","nr","ns","nt","nz","vn","an","eng","l","i"))`，按 5.3.4 过滤后补足到总上限 6 个；简介为空时只用书名关键词。
4. jieba 加载沿用 `webserver/handlers/book.py` 的 `_load_jieba()` 容错方式（它只 `import jieba`，关键词提取前需确保 `import jieba.analyse`），加载失败时记录 warning 并返回空列表（不返回关键词维度节点）。
5. 缓存：进程内 `lru_cache(maxsize=2048)`，键为 `(book_id, last_modified)`；书籍元数据更新后 `last_modified` 变化自动失效。

#### 5.3.3 FTS5 匹配

索引就绪时，关键词书单查询流程：

- 查询关键词做繁简变体：`utils.get_opencc("s2t")` / `("t2s")` 生成去重变体集合。
- 对每个变体使用 `jieba.cut_for_search` 分词，过滤长度 < 2 与停用词后得到查询词项；词项为空时降级用原词。
- FTS5 查询：词项按 AND 组合、繁简变体按 OR 组合（词项用双引号包裹并转义），

```sql
SELECT rowid AS book_id
FROM book_explore_fts
WHERE book_explore_fts MATCH ?
ORDER BY bm25(book_explore_fts, 5.0, 2.0, 1.0), rowid DESC
```

- `bm25` 权重依次对应书名、目录、简介，同分按 `book_id DESC`，保证分页稳定；FTS5 的 `bm25()` 值越小越相关，SQL 按升序取最佳。
- 匹配语义为分词词项匹配（按 `jieba.cut_for_search` 词项），与原文子串包含不完全等价，作为统一且可解释的关键词语义记录在 §19 与 11 节风险。
- 结果 ID 列表按关键词写入版本化缓存，缓存键包含 `library_version` 与索引版本号 `index_version`，索引写入或书库变化后自动失效。

#### 5.3.4 关键词过滤规则

公共规则（提取与索引共用）：

- 去首尾空白后长度 ≥ 2；不是纯数字或标点；不在内置停用词表（的、了、是、在、和、一个、我们、本书、作者、内容、故事、介绍、一部、作品、读者、阅读、讲述、描写、通过、以及、时候、东西、问题、方式、过程 等，常量维护在服务内）。

提取额外规则：

- 剔除与书名完全相同的词、与作者名相同的词；按「书名关键词在前、简介关键词在后」去重合并，总数最多 6 个。
- 过滤后关键词为空（例如无简介且书名无有效词）时，不返回关键词维度节点，接口与其他维度正常工作。

索引额外规则（5.4.3 使用）：

- 不剔除书名或作者名；单字段内去重，ASCII 统一小写，单字段最多 500 个词项。

#### 5.3.5 关键词不可用状态与占位节点

- `/explore/dimensions` 始终返回 `keyword_status`：

```json
{
  "available": false,
  "state": "disabled",
  "progress": 0,
  "indexed": 0,
  "total": 0,
  "eta_seconds": null
}
```

- `available = enabled && state == ready && pending == 0`；`state` 取值为 `disabled / idle / building / retrying / error / ready`；`progress = indexed / total * 100`（保留一位小数，`total=0` 时为 100）。`keyword_status` 读取索引服务内存状态快照，不额外查询书库。
- `eta_seconds` 为预估剩余秒数：`building` / `retrying` 且 `pending > 0` 时按 5.4.4 公式返回整数或 `null`（样本不足）；`ready` 为 0；`disabled / idle / error` 为 `null`。
- 前端在每个书籍展开的维度列末尾追加不可点击的禁用占位节点（`type: "placeholder"`），样式为虚线边框 + 次要文字 + 锁/信息图标，悬停显示完整说明：

| `keyword_status.state` | 占位标题 | 提示文案 |
| --- | --- | --- |
| `disabled` | 关键词 · 无分词 | 设置中索引未启用 |
| `idle` | 关键词 · 分词索引准备中 | 分词索引即将开始构建 |
| `building` | 关键词 · 分词索引构建中 | 已索引 {indexed}/{total}（{progress}%），预计还需 {eta}；`eta_seconds=null` 时为「正在估算剩余时间」 |
| `retrying` | 关键词 · 分词索引重试中 | 已索引 {indexed}/{total}，存在失败项，后台重试中；`pending > 0` 时追加「，预计还需 {eta}」 |
| `error` | 关键词 · 分词索引不可用 | 后台分词索引异常，暂不可用 |

- 剩余时间格式化由 `formatEta(eta_seconds)` 统一处理：`< 60` 显示「{n} 秒」；`< 3600` 显示「{m} 分 {s} 秒」（秒为 0 时「{m} 分」）；`< 86400` 显示「{h} 小时 {m} 分」；`< 7 天` 显示「{d} 天 {h} 小时」；`>= 7 天` 显示「超过 7 天」；英文等语言按 locale 使用对应缩写单位。
- 占位节点同时输出 `data-eta-seconds`（`null` 时为空字符串），供 E2E 断言。
- `disabled` 状态下管理员 hover 额外提示「可在 系统设置 → 服务 启用」；普通用户看到「设置中索引未启用」即可，不显示无权限入口。
- 占位节点不响应点击、不发起书单请求、不进入面包屑；键盘与读屏通过 `aria-live` 与节点文案获得同样的状态信息（5.3.5 表文案即 i18n 文案）。
- 不可用状态下其他维度（作者、出版社、分类、标签、系列、译者）与书籍展开全部正常；索引就绪后占位替换为可点击的关键词节点的流程见 7.6。

### 5.4 书名、目录、简介索引服务

#### 5.4.1 设置项与状态展示

管理后台「系统设置 → 服务」新增索引配置，接入点与现有设置页机制保持一致：

- 服务端：
  - `webserver/settings.py` 的默认配置增加 `"ENABLE_BOOK_EXPLORE_INDEX": False`。
  - `webserver/base/setting_saver.py::ADMIN_SETTING_KEYS` 加入 `ENABLE_BOOK_EXPLORE_INDEX`（`PERSISTABLE_KEYS` 由 `ADMIN_SETTING_KEYS` 派生，自动可持久化）。
  - `AdminSettings.post`（`webserver/handlers/admin.py`）按现有新键模式补充 `args.setdefault("ENABLE_BOOK_EXPLORE_INDEX", CONF.get("ENABLE_BOOK_EXPLORE_INDEX", False))`，防止旧版缓存设置页提交时把该键抹掉。
  - 保存设置成功后调用 `BookExploreIndexService.get().apply_settings()` 实时启停 worker，无需重启进程；管理员查询状态接口使用 `@js` + `@is_admin`，无权限返回现有错误码。
- 前端设置页（`app/src/pages/admin/settings.vue`）：
  - `groups` 中 `services` 分组新增 section `svc-explore-index`，内含字段 `{ key: "ENABLE_BOOK_EXPLORE_INDEX", label: "settings.enable_book_explore_index", icon: "mdi-book-search-outline", type: "checkbox" }`，提示说明启用后由后台服务建立索引、可能被中断并自动继续、关闭时探索窗口关键词维度显示「无分词（设置中索引未启用）」占位提示。
  - 同一 section 增加 `special: "book_explore_index"`，模板中增加 `v-if="s.special === 'book_explore_index'"` 分支（可抽成 `BookExploreIndexStatus.vue`，参照 trash / perf 特殊块的写法）；状态请求使用现有 `$backend("/admin/book-explore/index/status")` 写法（对应后端 `/api/admin/book-explore/index/status`）。
  - `SPECIAL_BLOCKS` 数组新增 `{ key: "ENABLE_BOOK_EXPLORE_INDEX", label: "settings.enable_book_explore_index", icon: "mdi-book-search-outline", gid: "services", sid: "svc-explore-index", al: ["索引", "分词", "探索", "关键词", "目录", "简介"] }`；`SEARCH_ALIASES` 的 `zh` / `zh-TW` 补充对应别名（索引、分词、探索、关键词、目录、简介）。
- 状态展示规则：
  - 管理员进入设置页或开关保存后拉取状态接口；`state` 为 `building` / `retrying` 且设置页可见时每 3 秒轮询一次；`ready` / `error` / `disabled` / `idle` 时停止轮询，页签重新可见时补拉一次；组件销毁时清理定时器。
  - 状态为禁用时不轮询，仅显示「未启用，探索窗口关键词维度显示无分词提示」。
  - 状态区包含一行状态文案 + 进度条（构建中 / 重试中显示 `indexed/total` 百分比与预估剩余时间）+ 失败数量与最后一次错误（截断显示）；外层输出 `data-state`、`data-indexed`、`data-total`、`data-eta-seconds` 供 E2E 断言。
  - 预估剩余时间按 `formatEta(eta_seconds)` 格式化，仅在 `building` / `retrying` 且 `pending > 0` 时显示；`eta_seconds=null` 时显示「预估剩余：计算中」；`ready` / `disabled` / `error` / `idle` 不显示 ETA。
- 手动维护按钮（仅管理员设置页展示）：
  - 状态区下方提供「重建索引」与「清空索引」两个按钮，按钮带 `data-action="rebuild"` / `data-action="clear"`；点击均弹出二次确认对话框，请求进行中按钮进入 loading 且禁用，失败时显示错误提示并保持当前状态，成功后重新拉取状态并按上述轮询规则处理。
  - 「重建索引」：`ENABLE_BOOK_EXPLORE_INDEX=false` 或 `fts_available=false` 时置灰，tooltip 显示「请先启用索引」/「当前环境不支持分词索引」；可用时点击 → 确认 → `POST /admin/book-explore/index/rebuild`，接口返回后状态变为 `building` 并从 0 开始显示进度。
  - 「清空索引」：任意状态可点（用于清理残留数据）；确认对话框正文明确说明「将清空索引数据并关闭索引开关」；点击 → 确认 → `POST /admin/book-explore/index/clear`，成功后开关回显为关闭、状态为 `disabled`。
  - 新增三语文案：`settings.book_explore_index_rebuild`、`settings.book_explore_index_rebuild_confirm_title`、`settings.book_explore_index_rebuild_confirm_body`、`settings.book_explore_index_clear`、`settings.book_explore_index_clear_confirm_title`、`settings.book_explore_index_clear_confirm_body`、`settings.book_explore_index_action_failed`、`settings.book_explore_index_rebuild_needs_enabled`、`settings.book_explore_index_fts_unavailable` 等，同步写入 `zh.json`、`zh-TW.json`、`en.json`。
- 后台任务文案：`app/src/components/AppHeader.vue` 的 `getTaskTypeLabel` 增加 `book_explore_index` 映射到 `appHeader.taskTypeBookExploreIndex`，并同步 `zh.json` / `zh-TW.json` / `en.json` 的 `appHeader`、`settings` 文案。

#### 5.4.2 索引存储

索引存储在 MyBooks 自己的 SQLite 数据库（`user_database`），不写入 calibre 数据库：

```sql
CREATE VIRTUAL TABLE IF NOT EXISTS book_explore_fts USING fts5(
  title,
  catalog,
  comments,
  tokenize = 'unicode61'
);

CREATE TABLE IF NOT EXISTS book_explore_index_meta (
  book_id INTEGER PRIMARY KEY,
  content_stamp TEXT NOT NULL,
  source_modified TEXT NOT NULL,
  indexed_at TEXT NOT NULL
);
```

- 元信息表 `book_explore_index_meta` 以 ORM 模型 `BookExploreIndexMeta` 声明在 `webserver/models.py`，并加入 `_NEW_TABLES_AUTO_ENSURE`，随应用启动自动建表（`checkfirst=True` 幂等），不依赖运维重跑 `--syncdb`。
- FTS5 虚表无法由 `Base.metadata` 管理：`BookExploreIndexService.init_app()` 在应用启动时执行 `CREATE VIRTUAL TABLE IF NOT EXISTS ...` 并记录 `fts_available`；SQLite 未编译 FTS5 时记录 warning、`fts_available=False`，不阻断应用启动，索引开启后状态置为 `error`，探索窗口关键词维度显示「分词索引不可用」占位。
- `rowid` 直接使用 `book_id`；`title / catalog / comments` 三列保存分词后的词项（空格分隔），不保存原文。
- `content_stamp` 为书名 + 目录纯文本 + 简介纯文本的 SHA1，用于判断书籍内容是否真的变化；`source_modified` 为 calibre 书籍的 `last_modified`，用于对账时低成本判断是否需要重新读取内容。
- `index_version` 为进程内单调递增计数（每次索引/删除写入递增），用于关键词结果缓存失效；进程重启后缓存本就为空，无需持久化。`last_error`、`updated_at` 等运行态同样保存在服务内存，重启后由对账重建。
- 写入线程使用独立的 SQLAlchemy Session（按批次短事务提交），不共享请求线程的 `sqlite_session`；批次间休眠（默认 50ms），SQLite 写锁冲突时按 14 节策略重试，避免长时间阻塞正常请求。

#### 5.4.3 分词与写入

单本书写入流程（`index_one(book_id)`）：

1. 读取书籍内容：通过 calibre 读取 API 批量取 `title`、`comments`、`#catalog`（自定义列）；读取走 calibre 线程池与既有锁纪律（读 API 用 `calibre_db` 读锁，原生 SQL 走 `run_calibre_sql` 的串行约定）。
2. 清洗为纯文本：简介按 5.3.2 去标签、还原实体，目录与简介各截取前 4000 字符；计算 `content_stamp`。
3. 分词：三个字段分别用 `jieba.cut_for_search` 分词，按 5.3.4 的公共规则与索引额外规则过滤，空格拼接。
4. 写入：同一事务内 `DELETE FROM book_explore_fts WHERE rowid = ?` 后 `INSERT INTO book_explore_fts(rowid, title, catalog, comments) VALUES (?, ?, ?, ?)`，并 upsert `book_explore_index_meta(book_id, content_stamp, source_modified, indexed_at)`；重复执行同一本书结果一致（幂等）。
5. 书籍无任何可索引词项（如单字书名且无简介/目录）时，仍写入元信息行并插入空的 FTS 行，避免每次对账都重复处理。
6. 删除书籍（单本或批量）时的索引清理见 5.4.6，不在 `index_one` 内处理。

#### 5.4.4 后台构建、中断续跑与对账

- 启用后 `BookExploreIndexService` 启动单例 worker 线程（模块级单实例 + 启动锁；同一进程只允许一个 worker）；`apply_settings()` 发现开关关闭时发送停止信号，worker 在当前批次结束后退出；再次开启时按对账流程续跑，无需重启。
- 全量构建 / 续跑：
  1. 读取书库现存 book id 集合与 `book_explore_index_meta` 对比：meta 中缺失的书进入待索引；meta 中存在但书库已不存在的书，删除其 meta 与 FTS 行（清理上次中断、外部删除或删除操作遗漏的数据）。
  2. 对 meta 中已存在的书，先用 `source_modified`（calibre `last_modified`）做低成本比对；仅对 `source_modified` 不一致、在待处理队列中或缺失 meta 的书读取内容并计算 `content_stamp`；`content_stamp` 相同则只更新 `source_modified`/`indexed_at`，不同才重写 FTS 行。
  3. 按批次（默认 50 本）依次 `index_one`，每批更新进度（total / indexed / failed / pending）并向 `BackgroundService` 汇报：全量构建用 `add_task(SERVICE_TYPE_BOOK_EXPLORE_INDEX, "书籍探索索引", 0)` 创建任务，记录返回的 `task.id`，每批调用 `update_progress(task.id, percent, progress_data)`，结束时置为完成状态。
- 异常与重试：
  - 单本书读取、分词或写入失败时捕获异常并计入 `failed` + `last_error`，跳过该书继续处理后面的书；失败书在下一轮对账重试，连续失败 3 次后降级为仅在 10 分钟兜底对账时重试，避免坏数据每轮反复占用 worker。
  - SQLite 写锁冲突（`OperationalError: database is locked`）时当前批次回滚并按 0.5s → 1s → 2s 退避重试，最多 3 次，仍失败则本批标记失败后继续；不抛弃未提交批次。
  - worker 未捕获异常导致线程退出时记录 error 日志并置状态 `error`；下次开关保存/应用重启后重新启动并按 meta 对账恢复，不丢进度（已提交批次保留）。
- 中断恢复：索引不依赖内存游标，每次启动或重新启用都按上述对比重新计算待处理集合，因此进程重启、worker 异常退出、设置开关反复切换后再次执行都能继续收敛；已索引且 `source_modified`、`content_stamp` 一致的书直接跳过。
- 对账触发：worker 启动时、`ENABLE_BOOK_EXPLORE_INDEX` 从关到开时、检测到 calibre `library_version` 变化时（懒触发，最多每 30 秒检查一次）、以及每 10 分钟一次的兜底对账。兜底对账只检查书库存在性与 `source_modified`，不读取全部内容；外部直接修改 `#catalog` 且未刷新 `last_modified` 的情况不在首期覆盖范围（见 11 节）。
- 状态机：`disabled`（未启用）→ `idle`（已启用、worker 尚未开始或队列为空且未首次完成对账）→ `building`（有 pending 且 worker 处理中）→ `ready`（pending=0 且无待处理队列）↔ `retrying`（存在失败项，等待下一轮对账）；FTS5 不可用或 worker 异常退出时为 `error`。状态由内存运行态 + meta 与书库对比结果计算，不持久化游标。
- 空闲等待：worker 无待处理项时在条件变量上等待（带 30 秒超时用于轮询 `library_version` 与兜底对账），由 `enqueue_book`、设置变更、批次完成通知唤醒，避免空转占 CPU。
- 进度与预估剩余时间（ETA）：
  - 运行态维护 `run_started_at`（`time.monotonic()`）、`elapsed_seconds`、最近批次样本窗口与 `rate`（本/秒）、`eta_seconds`。
  - worker 每完成一个 `index_one` 批次记录 `(processed_count, elapsed)`，只保留最近最多 10 个批次且仅统计实际索引阶段（不含对账清理、休眠与超时等待）；`rate = Σprocessed_count / Σelapsed`（保留两位小数，使用单调时钟）。
  - 计算规则：当样本累计处理 < 20 本、有效批次不足 2 个或 `rate <= 0` 时 `eta_seconds = null`（前端显示「计算中」）；否则 `pending > 0` 时 `eta_seconds = ceil(pending / rate)`，`pending == 0` 时为 0；`disabled / idle / error` 恒为 `null`。结果超过 7 天时仍返回秒数，前端显示「超过 7 天」。
  - 重置规则：应用启动、开关开启、重建、清空、从 `ready` 重新进入 `building` 时重置 `run_started_at` 与样本窗口；进程重启续跑按当前剩余量重新估算；单书增量队列沿用同一模型，样本不足返回 `null`。
  - 快照更新：每批完成、状态迁移、开关切换、重建 / 清空时原子更新状态快照；状态接口读取时按当前单调时钟补算 `elapsed_seconds` 与 `eta_seconds`（复用最近 `rate`），避免两次批次之间时间停更。
  - `BackgroundService.update_progress` 的 `progress_data` 同步附带 `eta_seconds` 与 `elapsed_seconds`，供顶栏任务与调试使用。
- 手动重建与清空（由 `POST /api/admin/book-explore/index/rebuild` / `clear` 触发）：
  - 服务维护单调递增的 `generation` 计数；每次重建或清空递增一次。worker 在每个批次写入前校验 generation，不一致则回滚并放弃该批次，防止清空/重建后旧运行把脏数据写回。
  - 重建：仅 `enabled && fts_available` 时接受；在服务锁内通知当前 worker 在批次边界停止（最长等待 5 秒，超时返回 `busy` 且状态不变）→ 清空 `book_explore_fts` 与 `book_explore_index_meta`、待处理队列与失败集合 → 递增 generation 与 `index_version` → 重置进度并唤醒 worker 从零对账全量构建。正在重建中重复请求幂等返回当前 `building` 状态，不重复清空。
  - 清空：任意开关状态下接受；同样在批次边界停止 worker → 清空 FTS/meta 行、队列、失败集合与错误信息 → 递增 generation 与 `index_version` → 通过 `setting_saver` 将 `ENABLE_BOOK_EXPLORE_INDEX` 持久化为 `false`（避免 worker 立即重新构建）→ 状态转为 `disabled`、`available=false`；重复请求幂等返回 `disabled`。
  - 异常处理：DB 异常返回 `internal`，不回滚已执行的删除（单条 `DELETE` 幂等，可重试）；重建/清空都会递增 `index_version` 使关键词结果缓存失效；探索窗口通过轮询占位节点自动感知状态变化。

#### 5.4.5 书籍修改后的单任务增量更新

- 触发点（在业务写入提交成功后调用，不阻塞请求）：
  - 书籍编辑 `/api/book/{id}/edit`（`BookEdit`）
  - 在线信息更新 / 自动填充 / AI 更新（`metadata_update`、`autofill`、`BookAIFill`、`ai_fillinfo`）
  - 重置书籍信息（`reset_book_meta`）
  - 目录提取（`BookCatalog` / 目录提取服务写入 `#catalog` 后）
  - 书籍导入入库完成（扫描 / 上传导入流程落库后）
  - 书籍删除（单本删除、批量删除、工具箱 / EPUB 合并等删除、导入替换）：见 5.4.6
- 增量入口：`BookExploreIndexService.enqueue_book(book_id)` 与 `remove_book(book_id)`。内部维护去重的待处理 `set` 与失败集合（同一本书短时间内多次修改只处理一次），并唤醒 worker；worker 按单本任务处理并写入索引，同时在 `BackgroundService` 中以单本书为一个短任务展示：`add_task(SERVICE_TYPE_BOOK_EXPLORE_INDEX, "更新书籍索引：{书名}", book_id)` → 完成/失败后从任务列表移除对应任务，顶栏通过 `getTaskTypeLabel` 显示任务类型。
- 开关关闭时：`enqueue_book` / `remove_book` 直接返回，不产生后台任务；再次开启索引时由全量对账补齐所有变化。
- 若书籍修改后索引更新失败，该 book_id 留在失败集合，由下一次对账或同书再次修改时重试（重试节奏同 5.4.4 的失败降级规则）。
- 修改目录（`#catalog`）时书籍 `last_modified` 可能不变化，因此增量入口按 `book_id` 无条件标记待处理，由 `index_one` 重新计算 `content_stamp` 判断是否需要改写。
- 钩子调用失败（例如服务未初始化）只记录 warning，不回滚或阻断业务写入；该书的索引最迟在对账时补齐。

#### 5.4.6 书籍删除与回收站

项目现有多条书籍删除路径，全部经过应用侧关联数据级联清理函数 `webserver/base/book_data_cascade.py::cascade_delete_book_data`：

| 删除路径 | 调用链 |
| --- | --- |
| 详情页 / 列表单本删除 | `BookDelete` → `BaseHandler.delete_book_async` → `cascade_delete_book_data` |
| 管理后台批量删除 | `AdminDeleteBooks` → `BaseHandler.delete_book` → `cascade_delete_book_data` |
| 有声书清理删除 | `audio.py` → `BaseHandler.delete_book` → `cascade_delete_book_data` |
| 工具箱 / CoreAPI / MCP 工具 / EPUB 合并与格式合并的源书清理 | `BaseTool.delete_book_by_id` → `cascade_delete_book_data` |
| 格式删除 | `BookDeleteFormat`（仅删除单个格式，书籍保留，见下） |

处理方式：

1. 在 `cascade_delete_book_data` 内、与 `Item` / 阅读记录等关联数据同一个 MyBooks 事务中调用 `BookExploreIndexService.remove_book(book_id, db=db)`：通过 ORM 删除 `book_explore_index_meta` 行，并在 `fts_available` 为真时用 `db.execute(text("DELETE FROM book_explore_fts WHERE rowid = :id"))` 删除 FTS 行，随后由调用方统一 `commit`。FTS 删除用 `db.begin_nested()`（SAVEPOINT）包裹，FTS 表未创建或 SQLite 异常时只回滚该 savepoint 并记录 warning，meta 删除与书籍删除继续提交，不阻断书籍删除主流程。
2. `remove_book` 同时把 book_id 从待处理队列与失败集合移除，并递增 `index_version` 让关键词结果缓存失效；这样删除提交后关键词探索立刻不会再命中该书。
3. 构建中的并发删除：`index_one` 在读取内容前与写入前各检查一次该书是否仍存在于 calibre（`all_book_ids` 或 `get_book`），不存在则跳过并清理可能残留的 meta / FTS 行，避免"先读后删"把幽灵索引行写回去；删除与索引写入均在短事务内完成，重复清理幂等。
4. 绕过宿主删除入口的删除：在 calibre 桌面端或文件系统直接删书、清空回收站（`TrashManager.clear_trashs`）等不会调用 `cascade_delete_book_data`，由 5.4.4 的对账兜底——`library_version` 变化后 30 秒内或 10 分钟兜底对账发现 meta 中存在但 calibre 中不存在的 book_id，删除其 FTS / meta 行并修正状态计数。
5. 回收站与重新导入：回收站恢复（`AdminTrashBooksRestore`）或重新导入后书籍以新 book_id 进入书库，由导入完成钩子 `enqueue_book` 入队索引；若恢复流程未触达钩子，则由对账按「calibre 存在但 meta 缺失」补索引。
6. 格式删除：`BookDeleteFormat` 要求至少保留一个格式，书名 / 目录 / 简介不变，不触发索引更新；探索卡片上的 `formats` 来自书单接口实时读取，下一次请求即反映最新格式列表。
7. 探索窗口内遇到已删除书籍：展开或信息接口返回 `params.book.invalid` 时，对应节点显示错误态并提示书籍已删除，不关闭窗口；其余已加载节点与当前路径保持可用。

### 5.5 书单查询与可见性过滤

维度书单统一流程（`BookExploreService.books(handler, book_id, dimension, value, start, size)`）：

1. 校验 `dimension` 在白名单中、`value` 非空且长度 ≤ 200，`size` 限制在 `1 ~ 60`（默认 12），`start >= 0`。
2. 校验当前访问者对锚点书 `book_id` 有访问权限（`_can_access_book`），无权访问与书不存在统一返回 `params.book.invalid`。
3. 查询候选 ID（按 `id DESC` 排序，保证分页稳定）：
   - 普通维度走原生 SQL join（见 5.2）；译者值按逗号拆分后匹配；必要的元数据（自定义列 colnum）从 `handler.calibre_db.field_metadata` 读取；`#category` / `#translators` 未启用时返回空结果。
   - 关键词维度走 5.3.3 的 FTS5 查询；若请求到达时索引刚好变为未就绪（状态切换窗口期），返回错误码 `explore.keyword_unavailable` 并附带最新 `keyword_status`，前端将占位节点同步为不可用状态。
4. 过滤：
   - 剔除锚点书 `book_id`。
   - 剔除当前访问者不可见的私藏书：`handler._invisible_private_book_ids()` 返回 ID 集合时剔除对应 ID；返回 `_AllBooksHidden` 哨兵对象（带 `HIDE_ALL` 标记，读取私藏表失败时触发）时结果为空，保持失败关闭语义。
   - 开启 `ALLOW_READ_RANGE_SETTING` 时，仅保留满足 `handler.is_book_visible(book)` 的书（与现有列表页口径一致，需要加载候选行判定，仅在该配置开启时执行）。
5. 统计过滤后的 `total`，切出 `start:start+size`；加载书籍摘要后按候选 ID 顺序重排（`load_books_by_ids` 返回顺序不等于输入顺序），再格式化为卡片字段（见 6.2），返回 `has_more`。

书籍摘要字段复用 `SimpleBookFormatter`（`id/title/author/authors/rating/publisher/category/series/series_index/translators/tags/isbn/pubdate/timestamp/img/thumb/available_formats`），额外附带 `formats`（格式名数组），不返回简介 HTML 与文件大小，控制响应体积。

### 5.6 基础信息接口

`GET /api/book/{id}/explore/info` 供信息浮层使用：

- 校验访问权限后读取书籍完整行，复用 `BookFormatter(handler, book).format(with_files=True)` 的 `files`（格式、大小，权限口径与详情页一致）与基础元信息；响应中剥离 `files[].href`，只返回 `{format, size}`，不下发下载链接与签名。
- `comments` 去标签转纯文本并截断 600 字返回，避免返回大段 HTML 与 XSS 风险。
- 不记录访问记录（不调用 `BookVisitService.record`），不读取阅读状态、有声书、AI 分析等详情页扩展数据，响应只包含浮层所需字段。

### 5.7 缓存与限流

- 维度列表：单本书元数据查询走 `run_calibre_read_async`，关键词提取走进程内 LRU；不设额外的 HTTP 缓存。
- 维度书单：ID 列表按 `(dimension, value)` 存入 `VersionedCache(ttl=30, max_items=256)`，缓存完整排序 ID 列表；可见性过滤与分页在请求期执行，确保不同访问者看不到他人私藏。
- 关键词结果：单一 FTS5 查询路径，缓存键包含关键词与变体、`library_version`、`index_version`；索引状态变化或索引写入后自动失效。
- 状态快照：`keyword_status` 与公共状态接口读取索引服务内存快照，不查询数据库；每次索引批次完成、状态迁移、启用/关闭开关时原子更新快照。
- 限流：三条探索接口与公共状态接口沿用项目 `@throttle(per_user=True)`（`HeavyGate` 过载时返回 `busy`），避免逐节点展开时产生突发请求。前端对同一 `(dimension, value)` 请求去重，并限制同时展开请求数 ≤ 3；状态轮询间隔 5 秒且仅在需要时进行。
- 日志：记录每次请求的 `book_id/dimension/value/start/size`、关键词可用性与 `keyword_status.state`、候选数、过滤后总数、SQL/FTS 与关键词耗时；索引服务记录批次进度、失败书籍与耗时，便于调试与性能跟踪。

## 6. 接口契约

所有接口返回 `err` 字段；成功为 `"ok"`，失败见 6.7。

### 6.1 维度列表

`GET /api/book/{id}/explore/dimensions`

```json
{
  "err": "ok",
  "book": {
    "id": 12,
    "title": "活着",
    "author": "余华",
    "authors": ["余华"],
    "thumb": "/get/thumb_240_320/12.jpg?t=1700000000&size=240x320",
    "img": "/get/cover/12.jpg?t=1700000000"
  },
  "dimensions": [
    { "key": "author", "label": "同作者", "value": "余华" },
    { "key": "publisher", "label": "同出版社", "value": "作家出版社" },
    { "key": "category", "label": "同分类", "value": "小说" },
    { "key": "tag", "label": "同标签", "value": "中国文学" },
    { "key": "series", "label": "同系列", "value": "余华作品" },
    { "key": "translator", "label": "同译者", "value": "张三" }
  ],
  "keyword_status": {
    "available": false,
    "state": "disabled",
    "progress": 0,
    "indexed": 0,
    "total": 0,
    "eta_seconds": null
  }
}
```

- `keyword_status.available = true`（`enabled && state == ready && pending == 0`）时，`dimensions` 末尾追加若干 `{ "key": "keyword", "label": "关键词", "value": "<关键词>" }` 节点（最多 6 个），`keyword_status.state` 为 `ready`、`progress` 为 100。
- `available = false` 时不返回 `keyword` 维度节点，前端根据 `keyword_status.state` 在维度列末尾渲染禁用占位节点（文案见 5.3.5）。
- 索引未就绪时接口不执行关键词提取，仅返回 `keyword_status`，降低请求开销。

### 6.2 维度书单

`GET /api/book/{id}/explore/books?dimension=author&value=%E4%BD%99%E5%8D%8E&start=0&size=12`

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `dimension` | 是 | `author` / `publisher` / `category` / `tag` / `series` / `translator` / `keyword` |
| `value` | 是 | 维度值（URL 编码），长度 ≤ 200 |
| `start` | 否 | 起始偏移，默认 0 |
| `size` | 否 | 每页数量，默认 12，范围 1~60 |

- `dimension=keyword` 仅在索引就绪时可用；未就绪时返回 `err: "explore.keyword_unavailable"` 并附带最新 `keyword_status`。前端正常情况下通过禁用占位节点阻止触发该请求。

```json
{
  "err": "ok",
  "dimension": "author",
  "value": "余华",
  "start": 0,
  "size": 12,
  "total": 37,
  "has_more": true,
  "books": [
    {
      "id": 15,
      "title": "许三观卖血记",
      "author": "余华",
      "authors": ["余华"],
      "rating": 9,
      "publisher": "作家出版社",
      "category": "小说",
      "series": null,
      "series_index": null,
      "translators": [],
      "tags": ["中国文学"],
      "isbn": "9787506365680",
      "pubdate": "2012-08-01",
      "thumb": "/get/thumb_240_320/15.jpg?t=1700000000&size=240x320",
      "img": "/get/cover/15.jpg?t=1700000000",
      "formats": ["EPUB", "MOBI"]
    }
  ]
}
```

### 6.3 基础信息

`GET /api/book/{id}/explore/info`

```json
{
  "err": "ok",
  "book": {
    "id": 12,
    "title": "活着",
    "author": "余华",
    "authors": ["余华"],
    "translators": [],
    "publisher": "作家出版社",
    "pubdate": "2012-08-01",
    "category": "小说",
    "tags": ["中国文学"],
    "series": "余华作品",
    "series_index": 1,
    "isbn": "9787506365437",
    "rating": 9,
    "languages": "中文",
    "comments": "《活着》讲述了农村人福贵悲惨的人生遭遇……",
    "thumb": "/get/thumb_240_320/12.jpg?t=1700000000&size=240x320",
    "files": [
      { "format": "EPUB", "size": 524288 },
      { "format": "MOBI", "size": 811200 }
    ]
  }
}
```

### 6.4 索引状态（管理员）

`GET /api/admin/book-explore/index/status`

```json
{
  "err": "ok",
  "enabled": true,
  "state": "building",
  "total": 50000,
  "indexed": 1234,
  "pending": 48766,
  "failed": 0,
  "progress": 2.5,
  "elapsed_seconds": 420,
  "eta_seconds": 1580,
  "rate": 23.0,
  "index_version": 1234,
  "last_error": "",
  "updated_at": "2026-12-28 10:00:00"
}
```

| 字段 | 说明 |
| --- | --- |
| `enabled` | 设置项 `ENABLE_BOOK_EXPLORE_INDEX` 当前值 |
| `state` | `disabled` / `idle` / `building` / `retrying` / `ready` / `error` |
| `total` | 书库书籍总数 |
| `indexed` | 已有索引元信息的书籍数 |
| `pending` | 尚未处理完的书数（缺失 + 待更新） |
| `failed` | 最近一轮失败的书数 |
| `progress` | `indexed / total * 100`，保留一位小数；`total=0` 时为 100 |
| `elapsed_seconds` | 当前构建运行已用秒数（自本轮开始/恢复起按单调时钟计算，状态接口读取时实时补算） |
| `eta_seconds` | 预估剩余秒数；`building` / `retrying` 且 `pending > 0` 时为整数或 `null`（样本不足）；`ready` 为 0；`disabled / idle / error` 为 `null` |
| `rate` | 最近批次窗口的平均索引速度（本/秒，保留两位小数）；无样本时为 `null` |
| `index_version` | 索引写入版本号，用于缓存失效判断；重建 / 清空后递增 |
| `last_error` | 最近一次错误信息（可能为空） |
| `updated_at` | 最近一次索引写入或状态变更时间 |

状态与前端展示对应：`disabled` 显示「未启用，探索窗口关键词维度显示无分词提示」；`idle` 显示「已启用，等待后台任务」；`building` 显示进度条、`indexed/total`（百分比）与预估剩余时间（`eta_seconds=null` 时显示「预估剩余：计算中」）；`retrying` 额外显示失败数量与错误摘要，存在待处理项时同样显示进度与预估剩余时间；`ready` 显示「索引已就绪，共 N 本」与更新时间；`error` 显示错误信息并提示关键词维度当前不可用。ETA 展示仅用于 `building` / `retrying` 且 `pending > 0` 的情形，格式化规则同 5.3.5。

### 6.5 索引可用性（探索窗口用）

`GET /api/book-explore/index/status`

```json
{
  "err": "ok",
  "enabled": true,
  "state": "building",
  "progress": 12.3,
  "eta_seconds": 1580,
  "available": false
}
```

| 字段 | 说明 |
| --- | --- |
| `enabled` | 设置项 `ENABLE_BOOK_EXPLORE_INDEX` 当前值 |
| `state` | 同 6.4，`available` 仅在 `enabled && state == ready` 且无待处理时为 `true` |
| `progress` | 0 ~ 100，保留一位小数 |
| `eta_seconds` | 预估剩余秒数，语义同 6.4；样本不足时为 `null` |
| `available` | 探索窗口是否可以展示关键词维度节点 |

- 不要求管理员权限（探索窗口普通用户也会轮询），不返回 `total/indexed/failed/rate/last_error/updated_at` 等管理态字段。
- 响应只读内存状态快照；探索窗口在窗口打开且存在关键词占位节点时每 5 秒轮询一次，`available=true` 或窗口关闭后停止；轮询返回的 `eta_seconds` 用于更新占位节点上的预估剩余时间。

### 6.6 索引维护操作（管理员）

两个接口均使用 `@js` + `@is_admin` + 写操作限流（`@throttle(per_user=True, write=True)`），不走缓存，服务端不信任前端确认状态。

#### 6.6.1 重建索引

`POST /api/admin/book-explore/index/rebuild`（无请求体）

- 前置条件：`ENABLE_BOOK_EXPLORE_INDEX=true` 且 `fts_available=true`；否则返回 `params.invalid`，`msg` 区分「请先启用书名、目录及简介索引」与「当前环境不支持分词索引（FTS5 不可用）」，状态保持不变。
- 行为：在批次边界停止当前运行（最长等待 5 秒）→ 清空 FTS / meta / 队列 / 失败集合 → 递增 generation 与 `index_version` → 启动全量构建。正在重建中重复调用幂等返回当前状态，不重复清空。
- 成功响应：

```json
{ "err": "ok", "state": "building", "available": false }
```

- 等待当前批次超过 5 秒返回 `err: "busy"`，状态保持不变，前端提示稍后重试。

#### 6.6.2 清空索引

`POST /api/admin/book-explore/index/clear`（无请求体）

- 任意开关状态下可调用；关闭状态下用于清理残留索引数据。
- 行为：在批次边界停止 worker → 清空 FTS / meta / 队列 / 失败集合与错误信息 → 递增 generation 与 `index_version` → 通过 `setting_saver` 将 `ENABLE_BOOK_EXPLORE_INDEX` 持久化为 `false` → 状态变为 `disabled`、`available=false`。
- 成功响应：

```json
{ "err": "ok", "state": "disabled", "available": false }
```

- 重复调用幂等返回同样结果；等待当前批次超过 5 秒返回 `err: "busy"`，状态保持不变。清空成功会关闭索引开关，前端确认对话框需明确提示，探索窗口占位节点随之变为「关键词 · 无分词 / 设置中索引未启用」。

### 6.7 错误码

| err | 场景 | msg |
| --- | --- | --- |
| `params.book.invalid` | 书籍不存在、当前访问者无权访问锚点书 | 书籍不存在 |
| `params.invalid` | `dimension` 非法、`value` 为空或过长、分页参数非法；重建时索引未启用或 FTS5 不可用 | 参数错误 / 索引未启用 / 当前环境不支持分词索引 |
| `explore.keyword_unavailable` | 请求 `dimension=keyword` 时索引未启用/未就绪 | 关键词分词索引未就绪 |
| `busy` | 重建 / 清空等待当前批次超时，或限流过载 | 服务繁忙，请稍后重试 |
| `internal` | SQL 执行异常、格式化异常等 | 服务内部错误，请稍后重试 |

## 7. 关键流程

### 7.1 打开窗口与首层展开

1. 详情页点击「书籍探索」→ 异步加载 `BookExploreWindow` 与 Konva chunk → 挂载窗口。
2. 立即渲染根书卡片（使用详情页已有 `book` 数据）。
3. 并行请求 `/api/book/{id}/explore/dimensions`，成功后按返回的 `dimensions` 渲染维度节点；若 `keyword_status.available=false`，在维度列末尾追加关键词占位节点（文案按 5.3.5），并 `fitLevel(1)`、保存第 0 层视角；`state` 为 `idle/building/retrying` 时启动索引可用性轮询（见 7.6）。
4. 请求失败时在窗口内显示错误与重试按钮，不阻塞关闭窗口。

### 7.2 展开书 → 维度 → 书

1. 点击当前层书籍卡片（书籍 A）→ `columns` 截断到该层 → 请求 A 的维度列表 → 追加维度列 → `fitLevel(newLevel)`。
2. 点击当前层维度节点（作者 · 余华）→ 请求 `/api/book/{A}/explore/books?dimension=author&value=余华&start=0&size=12` → 追加书籍列 → `fitLevel(newLevel)`。关键词维度节点仅在索引就绪时存在；占位节点不响应点击与展开。
3. 书单 `has_more=true` 时在列尾追加「加载更多」节点；点击后以 `start += size` 追加下一页，保持当前相机不变。
4. 点击左侧已有节点：丢弃其右侧所有列与视角记录，将该节点视为当前层节点重新向右展开（书籍节点展开维度、维度节点加载书单），子层级数据优先复用前端缓存，随后 `fitLevel(newLevel)`。
5. 每次书籍展开维度都会按返回的 `keyword_status` 决定是否追加关键词占位节点，不依赖窗口打开时的一次性状态。

### 7.3 回退与视角恢复

1. 工具栏回退 / `Backspace`：若 `columns.length <= 1` 不处理；否则先把当前相机写回 `viewports[currentLevel]`。
2. 弹出最右列（同时丢弃该层及其右侧 `viewports` 记录），`currentLevel -= 1`。
3. 从 `viewports[newLevel]` 恢复相机（200ms 动画）；无记录则调用 `fitLevel(newLevel)`。
4. 面包屑点击第 k 层：依次丢弃 k+1 及之后的列与视角，回到第 k 层并恢复视角。

### 7.4 信息浮层与打开详情

1. 点击卡片信息图标：若节点已有完整 `summary` 字段则先以它渲染浮层基础信息；同时请求 `/api/book/{id}/explore/info` 补全格式文件与完整字段（按 `bookId` 缓存已加载结果，返回前显示加载态）。
2. 浮层为 DOM 组件，锚定在图标屏幕坐标附近，超出视口时自动翻转方向；点击浮层外或 `Esc` 关闭，不改变画布相机与层级。
3. 点击打开详情图标：关闭窗口 → `router.push('/book/' + bookId)`；带 `Ctrl/Cmd` 或中键时 `window.open('/book/' + bookId, '_blank')`，当前窗口保持打开。
4. 浮层只展示格式与大小，不提供下载按钮，避免绕过详情页的下载配额与访问统计；点击格式行不发起下载。

### 7.5 索引构建与增量更新

1. 管理员在「系统设置 → 服务」勾选「启用书名、目录及简介索引」并保存 → 设置生效，状态块开始轮询状态接口 → 索引服务发现配置变化后启动 worker。
2. worker 对账：对比 calibre 书库与 `book_explore_index_meta`，得到缺失、内容变化、已删除三组 book_id；清理已删除行，按批次索引缺失与变化书籍，每批更新状态（进度、已用时间、速度、预估剩余时间）并汇报 `BackgroundService` 进度。
3. 构建过程中进程重启、docker 重启或开关反复切换：worker 再次启动后重新对账，已索引且 `source_modified`、`content_stamp` 一致的书跳过，只处理剩余部分；单本重复写入结果一致。
4. 构建完成且无失败项 → 状态变为 `ready`，设置页状态块停止轮询并显示总数与更新时间；`keyword_status.available` 变为 `true`，之后新展开的书籍直接返回关键词维度节点；期间设置页与探索占位节点均显示进度百分比与预估剩余时间（样本不足时显示「计算中」）。
5. 书籍编辑、导入完成、目录提取、重置信息或删除 → 对应业务在提交后调用 `enqueue_book` / `remove_book` → worker 以后台单本任务处理并在 `BackgroundService` 展示；处理期间若有待处理队列，`available` 短暂为 `false`，探索窗口的关键词占位节点显示「分词索引准备中/构建中」，队列清空后自动恢复（7.6）。
6. 管理员点击「重建索引」→ 二次确认 → `POST /admin/book-explore/index/rebuild` → 服务在批次边界停止当前 worker、清空索引数据并启动全量构建 → 状态 `building` 且进度从 0 开始，探索窗口占位节点显示「分词索引构建中」，完成后自动恢复关键词维度。
7. 管理员点击「清空索引」→ 二次确认（明确将关闭索引开关）→ `POST /admin/book-explore/index/clear` → 清空索引数据并把开关持久化为关闭 → 状态 `disabled`，探索窗口占位节点变为「关键词 · 无分词 / 设置中索引未启用」并停止轮询。

### 7.6 关键词占位节点与索引就绪自动恢复

1. 探索窗口打开且画布存在关键词占位节点时，启动可用性轮询：`idle` / `building` / `retrying` 每 5 秒请求 `GET /api/book-explore/index/status`，`error` 每 15 秒，`disabled` 停止轮询；窗口隐藏（`visibilitychange`）或关闭时暂停/清理定时器，重新可见时立即拉取一次。
2. 拉取到 `available=true`：停止轮询；按各列 `parentKey` 解析出对应书籍 id 去重后重新请求 `/explore/dimensions`，用返回的关键词维度节点替换每列末尾的占位节点；保持当前列数、路径、面包屑与相机视角，仅对发生变化的列做局部重排（必要时 100ms 轻量补间）；后续新展开书籍直接显示关键词节点。
3. 状态变化但未就绪（`building` / `retrying` / `error`）：只更新占位节点的标题、进度、预估剩余时间与提示文案，不重新请求维度，不改变现有路径与视角；若状态变为 `disabled`，占位文案更新为「关键词 · 无分词 / 设置中索引未启用」并停止轮询。
4. 单个维度恢复请求失败时保留占位节点，下一轮轮询或下次展开时重试；过期响应按 4.6 的请求令牌规则丢弃。
5. 已展开并加载完成的关键词书单在其他书籍展开时被截断后按常规路径处理，不受占位恢复逻辑影响。

## 8. 性能指标

| 指标 | 目标 | 测量方式 |
| --- | --- | --- |
| 维度列表接口 P95 | < 100ms（关键词提取 LRU 命中 < 5ms） | 服务日志耗时 / tests 基准 |
| 维度书单接口 P95（普通维度，5 万册书库） | < 150ms | 同上 |
| 维度书单接口 P95（关键词，5 万册） | 索引就绪走 FTS：< 80ms；缓存命中 < 30ms；未就绪时不提供该维度 | 服务日志耗时 / 数据库基准 |
| 索引可用性状态接口 P95 | < 20ms（读内存快照） | 服务日志耗时 |
| 占位节点恢复为可点击的时延 | 索引就绪后 ≤ 5 秒（轮询周期内自动恢复） | E2E / 实测 |
| 进度与 ETA 更新频率 | 状态接口每次读取实时补算已用时间与 ETA；批次完成后刷新速度样本；前端轮询 3s / 5s 可见变化 | 单测 / E2E |
| ETA 估算偏差 | 样本充足（≥ 2 批次、≥ 20 本）后，剩余 10% 之前偏差 ≤ 30% | 日志 / 实测 |
| 基础信息接口 P95 | < 100ms | 同上 |
| 索引全量构建（5 万册） | ≤ 15 分钟（单线程，默认批次 50、批间休眠 50ms，可按机器调整） | 索引状态接口 / 服务日志 |
| 单书更新入队到索引完成 | P95 < 2s | 服务日志 |
| 索引存储占用（5 万册） | ≤ 150MB（实测后校准） | 数据库文件统计 |
| 索引状态接口 P95 | < 50ms | 服务日志 |
| 响应体积 | 维度列表 < 4KB；书单单页 < 30KB；基础信息 < 8KB | 接口抽样 |
| 打开窗口到首层维度可见 | < 500ms（本地接口） | Performance API 打点 |
| 画布平移 / 缩放帧率 | 300 节点内桌面中端设备 ≥ 50fps | Chrome Performance 录制 |
| 首开增量资源 | 探索窗口 + Konva chunk 合计 ≤ 160KB（gzip，实测后校准） | 构建产物统计 |
| 封面缓存内存 | LRU 120 张，上限约 40MB | 运行期统计 |

## 9. 实施计划

1. 后端探索接口：`BookExploreService` + `book_explore.py` 三条探索接口与两条索引状态接口的路由注册；在 `tests/` 下新增 unittest 用例（维度规则、关键词提取与匹配、`keyword_status`、可见性、分页、缓存、信息接口）。
2. 索引服务与设置接入：`BookExploreIndexMeta` 模型与 `_NEW_TABLES_AUTO_ENSURE`、FTS5 建表与探测、`BookExploreIndexService`（全量构建、中断续跑、对账、单书增量、状态机、重试、内存状态快照与 ETA 估算、重建 / 清空维护与 generation 校验）、管理员与公共状态接口及重建 / 清空接口、`ENABLE_BOOK_EXPLORE_INDEX` 三处服务端登记、设置页开关 / 状态块（含进度与预估剩余时间）/ 重建清空按钮与确认框 / 搜索别名 / 三语文案、`AppHeader` 任务类型文案、`formatDuration.js`、`cascade_delete_book_data` 删除清理与各修改触发点接入；完成索引相关 unittest。
3. 画布组件：`BookExploreCanvas.vue` 与 `exploreLayout.js`、`exploreCamera.js`、`exploreScene.js`，先用固定 mock 数据跑通渲染（含关键词占位节点）、布局、相机、命中、主题切换与性能压测（构造 300 节点）。
4. 窗口集成：`BookExploreWindow.vue`、`useBookExplore.js`、`ExploreInfoPopover.vue`、详情页入口、三语文案；联调真实接口，打通展开、回退、面包屑、加载更多、信息浮层、打开详情、关闭、请求竞态与错误重试，以及关键词占位节点展示、状态轮询与就绪后自动恢复。
5. 收尾：性能优化（视口裁剪、增量更新、动态导入确认）、可访问性与键盘操作、Playwright E2E 覆盖全部入口（含设置页索引开关与状态、未启用/构建中/就绪占位变化）、`npm run lint` 与 `npm run build-spa` 验证。

## 10. 测试与验收

### 10.1 后端用例（`tests/test_book_explore*.py`，unittest）

- 维度生成：作者/出版社/分类/标签/系列/译者分别生成正确节点；`Unknown`/`佚名`/空值被跳过；节点数量上限生效；索引未就绪时不返回 `keyword` 节点且返回正确的 `keyword_status`（`available=false`）；jieba 不可用时接口不报错。
- 关键词提取：仅在索引就绪时调用提取；HTML 去标签、实体还原、长度与停用词过滤、与书名/作者名相同剔除、去重、书名在前简介在后、topK 截断；书籍 `last_modified` 变化后缓存失效；索引未就绪时不执行提取。
- 书单查询：各维度查询结果正确；锚点书被排除；`start/size` 分页稳定、`total` 与 `has_more` 正确、返回顺序与候选 ID 顺序一致；关键词繁简变体命中、bm25 权重排序与 `id DESC` 次序稳定、FTS 特殊字符（双引号等）转义不报错；非关键词维度不受索引状态影响；关键词维度在未就绪时返回 `explore.keyword_unavailable` 并附 `keyword_status`。
- 可见性：他人私藏书不出现；管理员与所有者可见；`_AllBooksHidden` 哨兵降级为空结果；`ALLOW_READ_RANGE_SETTING` 开启时过滤范围外书籍；无权访问锚点书返回 `params.book.invalid`；非法 `dimension` 返回 `params.invalid`。
- 基础信息：返回格式与大小且不含 `href`；简介为纯文本且截断；不产生访问记录。
- 索引服务：开关关闭时不启动 worker、不写入索引，管理员与公共状态接口均返回 `disabled`；开启后全量构建完成，状态 `disabled → idle → building → ready`，`keyword_status.available` 随之变为 `true`，FTS 可检索书名、目录、简介；重复执行与中断重启（meta 部分存在、部分 FTS 缺失、source_modified 变更）后对账续跑且结果一致；单本失败记录 `failed` 与 `last_error`，下一轮重试成功，连续失败降级；SQLite 写锁冲突按退避重试；编辑 / 导入 / 目录提取 / 重置 / AI 更新触发 `enqueue_book` 并在后台更新，同一书籍连续修改去重；勾选、取消、再次勾选后索引最终收敛。
- 进度与 ETA：样本不足（< 20 本或 < 2 批次）时 `eta_seconds=null`；样本充足后 `eta_seconds=ceil(pending/rate)`；`pending=0` 时 `ready` 为 0；`disabled/idle/error` 为 `null`；`elapsed_seconds` 随单调时钟增长且状态接口读取时实时补算；重建 / 清空 / 重启 / 重新进入 building 后重置计时与速度样本；管理员与公共状态接口、`keyword_status`、`progress_data` 返回的 `eta_seconds` 一致；超过 7 天按前端格式化为「超过 7 天」。
- 删除处理：通过 `BookDelete`、`AdminDeleteBooks`、`BaseTool.delete_book_by_id`（CoreAPI / MCP / 合并工具）删除书籍后，`book_explore_fts` 与 `book_explore_index_meta` 对应行在同一流程内被清理，关键词查询不再命中，且删除索引失败（含 FTS 删除异常）不阻断书删主流程；`BookDeleteFormat` 删除格式不改变索引；构建中删除书籍（pending 计算后、index_one 执行前删除）不会产生幽灵索引行；calibre 外部删除 / 回收站清理后由对账在下一轮清理 meta 与 FTS 行；回收站恢复或重新导入产生的新 book_id 能被索引或对账补入。
- 关键词可用性与状态：索引 `disabled`、`idle`、`building`、`retrying`、`error` 或存在待处理队列时 `keyword_status.available=false` 且不返回 `keyword` 节点；模拟 FTS5 不可用（建表失败）时状态为 `error`；状态快照随批次完成、状态迁移与开关切换实时更新；就绪时同一书返回 `keyword` 节点且 `available=true`。
- 索引状态接口：管理员接口可访问、非管理员被拒绝、字段完整；公共接口无需管理员权限且不泄露管理字段；两者字段与状态一致；状态按 `disabled / idle / building / retrying / ready / error` 正确迁移。
- 设置项：`ENABLE_BOOK_EXPLORE_INDEX` 保存、缺省回填（不抹掉已有值）、非法值处理；开关切换触发 worker 启停且无需重启。
- 索引维护接口：非管理员调用重建 / 清空被拒绝；重建在索引关闭或模拟 FTS5 不可用时返回 `params.invalid` 且状态不变；开启状态下重建会清空 meta / FTS、递增 `index_version`、状态转为 `building` 并完成全量重建，重复重建幂等；清空会清空数据、持久化关闭 `ENABLE_BOOK_EXPLORE_INDEX`、状态 `disabled`、管理接口与公共接口一致；关闭状态下清空可清理残留数据；重建 / 清空遇正在写入的批次会在批次边界取消且 generation 防止旧批次写回；等待超时返回 `busy` 且状态不变。

### 10.2 前端 E2E（`app/tests/e2e/book-explore.spec.js`，Playwright）

按入口覆盖：详情页「书籍探索」入口 → 窗口打开 → 根书卡片与维度节点可见 → 点击维度节点加载书单 → 点击书籍卡片展开其维度 → 回退按钮与 `Backspace` 回退并恢复视角 → 面包屑跳层 → 滚轮/按钮缩放与「适应当前层」→ 加载更多分页 → 信息图标打开浮层并显示格式文件、`Esc` 关闭浮层 → 打开详情图标跳转 `/book/{id}` → 关闭按钮与 `Esc` 关闭窗口且焦点回到入口按钮 → 主题切换。

异常交互覆盖：接口失败/超时显示错误态并可重试；快速连续展开后回退，过期响应不写入画布；封面加载失败显示占位。

关键词占位覆盖：索引未启用时根书维度列末尾显示禁用占位节点「关键词 · 无分词 / 设置中索引未启用」，点击无反应且不发书单请求，其他维度可正常展开；模拟 `building` / `retrying` / `error` 状态时占位显示进度百分比与预估剩余时间（样本不足显示「正在估算剩余时间」）或对应文案；索引就绪后 5 秒轮询内占位自动替换为可点击关键词节点，当前路径、面包屑与相机视角不变；关闭索引开关后重新展开的书籍显示无分词占位。

管理后台覆盖：进入「系统设置 → 服务」→ 看到「启用书名、目录及简介索引」开关与状态文案 → 开启保存后状态显示构建中、进度（百分比与 `indexed/total`）与预估剩余时间（小书库或模拟状态接口）→ 完成后显示就绪与总数 → 关闭后显示未启用 → 设置页搜索「索引」「分词」可定位到该设置项；验证 `zh / zh-TW / en` 三语文案，以及 ETA 文案格式（秒 / 分秒 / 小时分 / 超过 7 天 / 计算中）。

索引维护按钮覆盖：状态区展示「重建索引」「清空索引」按钮（`data-action="rebuild|clear"`）；索引关闭或 FTS5 不可用时重建按钮置灰并有 tooltip；点击重建弹出确认框，确认后状态变为构建中且进度从 0 开始，完成后回到就绪；点击清空弹出确认框且正文说明会关闭开关，确认后开关回显关闭、状态显示未启用；操作失败时显示错误提示且状态保持不变。

测试可观测性：画布根节点输出 `data-level`、`data-scale`、`data-node-count`、`data-theme`，占位节点输出 `data-placeholder-state`、`data-eta-seconds` 与 `data-clickable="false"`，`aria-live` 区域输出当前层与节点数量；设置页索引状态块输出 `data-state`、`data-indexed`、`data-total`、`data-eta-seconds`，维护按钮输出 `data-action`，供断言使用。

### 10.3 构建门禁

- 后端：新增 unittest 用例可单独运行通过（`python -m unittest tests.test_book_explore_*`），既有相关测试不回归。
- 前端：`npm run lint`、`npm run build-spa` 通过；新增 E2E 可运行。
- 构建产物确认 Konva 与探索窗口在独立异步 chunk，不在详情页首屏静态依赖中。

## 11. 风险与应对

| 风险 | 影响 | 应对 |
| --- | --- | --- |
| 画布节点不可被 DOM 直接访问 | 可访问性与自动化测试受限 | 工具栏/浮层使用 DOM + `aria-live` + 测试用 data 属性；必要时后续补列表视图 |
| CDN 封面导致画布 tainted | 读取像素能力报错 | 画布内不读像素、不用滤镜；圆角用几何裁剪；必要时封面接口补 CORS |
| jieba 关键词质量不稳定 | 关键词维度噪音或命中少 | 停用词表与 topK 可调、数量上限 6；后续可加入词性/权重阈值调优 |
| 关键词维度在索引未启用 / 未就绪时不可用 | 用户可能误以为功能缺失 | 维度列末尾固定显示禁用占位节点与原因（无分词 / 构建中 / 重试中 / 不可用）；管理员另有设置入口提示；就绪后 5 秒内自动恢复为可点击节点 |
| 后台索引占用 CPU 或 MyBooks SQLite 写锁 | 影响正常请求 | 独立 worker 单线程、批次 50、批间休眠 50ms、独立 Session 短事务、busy 退避重试；关闭索引即停止 worker |
| FTS5 不可用或索引在建 / 有失败项 | 关键词维度不可用 | 启动时探测 FTS5 并记录 `fts_available`；`available` 仅在 `enabled && state == ready && pending == 0` 为真；不可用时占位显示具体状态，其他维度不受影响；建表失败置 `error` 并记录日志 |
| 占位状态轮询带来额外请求 | 增加少量服务端负载 | 仅在探索窗口打开且存在占位节点时轮询（5s / error 15s），读取内存快照；`available=true`、`disabled`、窗口隐藏或关闭时立即停止 |
| 管理员误操作清空 / 重建索引 | 索引数据被清空或重复构建 | 仅管理员可操作、写操作限流、前端二次确认（清空明确提示会关闭开关）；服务端 generation 校验防止旧批次脏写；清空持久化关闭开关，重新开启即可重建 |
| ETA 估算偏差大或尾部跳变 | 误导用户对剩余时间的预期 | 使用最近 10 个批次滑动窗口计算速度；样本不足（< 20 本或 < 2 批次）或速度为 0 时返回 `null` 显示「计算中」；超过 7 天显示「超过 7 天」；构建尾部剩余量小允许跳变并在日志记录实际耗时用于调参 |
| 书籍修改触发点遗漏或目录更新不刷新 `last_modified` | 索引与原文不一致 | 增量入口按 `book_id` 无条件入队并由 `content_stamp` 判断是否改写；启动时、库版本变化时与 10 分钟兜底对账补齐并清理已删除书籍；外部直接改目录且不刷新 `last_modified` 为首期已知限制（20.2） |
| 索引构建被进程重启或开关切换中断 | 索引长时间不完整 | 不依赖内存游标，每次启动/开启按 meta 与书库对比续跑，写入幂等；状态接口显示进度与剩余数量 |
| 展开请求乱序返回或长时间无响应 | 画布出现过期节点或卡在加载态 | 前端请求令牌丢弃过期响应、10 秒超时、错误节点可重试、同参数请求去重 |
| 节点数量增长造成掉帧 | 交互卡顿 | 单层分页 12、总节点软上限 400、视口裁剪、增量更新、DPR 上限 |
| 单路径展开无法并列对比分支 | 与部分用户预期不同 | 首期按单路径控制复杂度；多分支展开作为后续迭代（需扩展布局与视角模型） |

## 12. 对象生命周期

| 对象 | 创建 | 编辑 | 删除 | 状态流转 | 关联约束 |
| --- | --- | --- | --- | --- | --- |
| 探索窗口（前端） | 详情页点击「书籍探索」入口，`defineAsyncComponent` 加载并挂载浮层 | 展开/回退/缩放/平移/主题切换修改本地状态 | 关闭按钮、`Esc`、打开详情跳转后卸载，释放列、视角、图片缓存与事件监听 | `closed → opening → open → closed` | 不写服务端状态、不改详情页数据；加载失败显示错误面板且可关闭 |
| 探索列 / 节点（前端内存） | 打开窗口创建根列；节点请求成功后追加新列；`加载更多` 追加节点；维度接口返回 `keyword_status.available=false` 时追加关键词占位节点 | 布局位置、加载态、选中/悬停态随状态更新；占位节点随轮询更新文案与进度 | 点击左侧节点截断右侧列、回退弹出最右列、关窗全部清空 | `loading → loaded → error → retrying`；占位节点 `disabled / idle / building / retrying / error` | 单路径展开；单层书单分页上限 60；总节点软上限 400；占位节点不可点击、不进入面包屑 |
| 节点请求（前端） | 点击节点发起，带请求令牌，同 `(dimension, value)` 合并 | 响应回来时校验令牌与当前列是否仍有效 | 过期响应直接丢弃；请求完成/失败后释放 | `pending → success / error / timeout` | 并发展开请求 ≤ 3；超时 10 秒；不阻塞关闭窗口 |
| `book_explore_index_meta` 行 | `index_one` upsert（无词项书也写入空行） | 重索引时更新 `content_stamp`、`source_modified`、`indexed_at` | `cascade_delete_book_data` 同事务删除；对账清理已不存在 book_id；管理员清空 / 重建时全表清空 | 由对账决定 `缺失 / 已索引 / 待更新`；失败项记录在服务内存失败集合 | 1:1 对应 book_id；与 FTS 行成对维护；不写 calibre 库 |
| `book_explore_fts` 行 | `index_one` 插入（分词三列，`rowid = book_id`） | `index_one` 先删后插（同事务） | 同 meta 删除路径 + 外部删除对账；管理员清空 / 重建时全表清空 | 与 meta 行一致；`fts_available = false` 时不创建 | 幂等写入；被删除后不再被关键词命中；仅存分词结果不存原文 |
| 索引 worker / 运行态 | `init_app` 初始化服务；开关开启或应用启动检测到开启时启动单例线程 | `apply_settings` 实时启停；`enqueue_book` / `remove_book` 更新队列并唤醒；`rebuild` / `clear` 重启或停止；每批更新进度、速度与 ETA 快照 | 开关关闭、清空或当前批次结束退出；进程退出自然终止 | `disabled / idle / building / retrying / ready / error`；快照含 `progress / indexed / total / elapsed_seconds / eta_seconds / rate` | 单进程单 worker；短事务；失败降级重试；重启后由 meta 对账恢复并重置 ETA 样本 |
| 索引维护请求（重建 / 清空） | 管理员在设置页确认后发起 `POST .../rebuild|clear` | 无 | 请求完成即释放，不落库 | `pending → done(building / disabled)` 或 `failed(busy / internal)` | 仅管理员；服务锁串行；generation 递增防旧批次脏写；带操作日志；重复请求幂等 |
| 后台任务条目（BackgroundService） | 全量构建与单书更新调用 `add_task` | `update_progress` 按批次/单书更新 | 完成或失败后结束并从列表移除 | `running → completed / failed` | 仅内存态，不持久化；索引恢复不依赖该条目 |
| 设置项 `ENABLE_BOOK_EXPLORE_INDEX` | 默认值来自 `webserver/settings.py` | 管理员通过 `AdminSettings.post` 保存并触发 `apply_settings`；管理员清空索引时由 `setting_saver` 持久化为 `false` | 不适用（不删除，关闭仅停止 worker） | `false ↔ true` | 必须登记在 `ADMIN_SETTING_KEYS` 并在 `post` 中 setdefault 保留；关闭不清空索引数据，仅清空操作会清空数据并关闭开关 |
| 关键词维度节点（接口实时结果） | 索引就绪时维度接口对单本书实时提取 | `last_modified` 变化后 LRU 缓存失效重新提取 | 缓存淘汰或进程退出 | 无持久化状态 | 仅在 `keyword_status.available=true` 时返回，最多 6 个；无有效关键词时不返回节点 |
| 关键词占位节点（前端派生） | 维度接口返回 `keyword_status.available=false` 时按状态生成 | 轮询状态变化时更新 `label/hint/progress/etaSeconds/status` | 索引就绪替换为关键词节点；列被截断或窗口关闭时移除 | `disabled / idle / building / retrying / error → removed` | 不可点击、不发请求、不进面包屑；不落库；文案由 i18n 按状态与 `formatEta` 映射 |

## 13. 安全与权限

- 接口权限：三条 explore 接口校验 `_can_access_book(id, "any")`，沿用详情页访问口径（访客可读公开书）；`/api/admin/book-explore/index/status` 仅管理员可访问；`/api/book-explore/index/status` 无需管理员权限但只返回 `enabled/state/progress/eta_seconds/available`，不含失败书籍、错误文本、速度、路径等管理态信息；设置保存走既有管理员接口。
- 数据可见性：书单剔除 `_invisible_private_book_ids()` 返回的私藏 ID，返回 `_AllBooksHidden` 哨兵时结果为空；开启 `ALLOW_READ_RANGE_SETTING` 时按 `handler.is_book_visible(book)` 过滤。响应不包含阅读状态、阅读记录、访问记录等私有数据。
- 无副作用：全部探索接口只读，不写访问记录、不写阅读记录、不消耗下载配额；基础信息接口不下发文件 `href` 与下载签名。
- 注入防护：维度 SQL 全部使用参数绑定；FTS5 `MATCH` 的每个词项用双引号包裹并转义内部双引号，特殊字符不允许裸拼；`dimension` 走白名单，`value` 限制长度 ≤ 200，`start/size` 做范围夹紧。
- XSS：基础信息简介去标签转纯文本并截断，前端使用文本插值；画布文字自绘、浮层与 tooltip 使用文本，不使用 `v-html`。
- 资源滥用：`@throttle(per_user=True)` 限流（含公共状态接口）；分页大小上限 60、`start` 上限 10000；维度节点上限 16；画布节点软上限 400、图片并发 ≤ 4、封面 LRU 120；占位状态轮询 5s/15s 且只读内存快照。
- 后台服务：worker 只读取 calibre 数据库，仅写 MyBooks 数据库；状态接口的 `last_error` 返回前截断并去除绝对路径，完整堆栈只写入服务日志；索引配置只能由管理员修改。
- 索引维护操作：重建 / 清空仅管理员可调用，沿用写操作限流与现有 POST 鉴权；清空前端必须二次确认且服务端不信任前端确认状态；清空会持久化关闭索引开关并记录操作日志（操作者、动作、耗时、清空行数、结果）；重建 / 清空重复请求幂等，generation 校验防止旧批次写回。
- 画布跨域：不调用 `getImageData` / `toDataURL` / 滤镜，避免 CDN 封面导致画布污染；不为封面新增 CORS 配置。

## 14. 异常、降级、幂等与并发

| 场景 | 处理与降级 | 幂等 / 并发 |
| --- | --- | --- |
| jieba 缺失或加载失败 | 关键词提取返回空列表，不返回关键词维度节点，其他维度正常；记录 warning | 仅读操作，无副作用 |
| FTS5 不可用 | 启动探测失败记录 warning，状态 `error`，`keyword_status.available=false`；占位节点显示「分词索引不可用」，其他维度正常 | 不创建虚表，不写索引 |
| 索引构建中 / idle / retrying / 有失败项 | `available=false`；占位节点按状态显示「准备中 / 构建中 xx% / 重试中」；不提供关键词书单请求 | 对账重算待处理集合，重复执行收敛 |
| 关键词请求遇状态切换窗口 | 返回 `explore.keyword_unavailable` 并附最新 `keyword_status`；前端将占位节点同步为不可用状态 | 接口只读；重复请求结果一致 |
| 占位恢复时维度请求失败 | 保留占位节点，下一轮轮询或下次展开重试；不弹全局错误 | 重试按请求令牌丢弃过期响应 |
| 状态轮询接口失败 / 超时 | 保留当前占位文案与状态，下一周期重试；窗口其他交互不受影响 | 状态接口只读、幂等 |
| ETA 样本不足或速度异常（`rate <= 0`） | 返回 `eta_seconds=null`，设置页与占位节点显示「正在估算剩余时间 / 计算中」，不展示误导性数字；批次恢复后下一轮自动计算 | 只读字段，无副作用；计时使用单调时钟不受系统时间调整影响 |
| 索引 worker 单本异常 | 捕获异常、计入 failed 与 `last_error`、跳过该书；失败书下轮重试，连续 3 次降级到兜底对账 | 单本写入幂等；不影响其他书进度 |
| 重建时索引关闭 / FTS5 不可用 | 返回 `params.invalid` 与明确提示，状态不变；设置页重建按钮置灰并提示原因 | 无副作用 |
| 重建 / 清空遇 worker 正在写批次 | 通知 worker 在批次边界停止并递增 generation，旧批次写前校验失败回滚；等待超过 5 秒返回 `busy`，状态不变 | 服务锁串行；重建重复请求幂等返回 `building`，清空重复请求幂等返回 `disabled` |
| 清空 / 重建 DB 异常 | 返回 `internal` 并记录日志，已执行的删除不回滚（幂等可重试）；开关与状态以最终成功操作为准 | 重复操作可收敛 |
| 索引维护期间探索窗口状态变化 | 重建 → 占位变为「分词索引构建中」；清空 → 占位变为「无分词（设置中索引未启用）」并停止轮询；已加载列不追溯清空 | 状态接口只读快照 |
| SQLite 写锁冲突 / 写入失败 | 当前批次回滚，按 0.5s → 1s → 2s 退避重试，最多 3 次；仍失败标记本批失败并继续 | 批次重放幂等 |
| worker 线程异常退出 | 记录 error、状态置 `error`；下次开关保存或应用重启按 meta 对账续跑 | 无内存游标，恢复不重复写入脏数据 |
| 删除与索引并发 | `index_one` 读取前、写入前检查书是否存在；删除清理与 worker 写入均短事务，由 SQLite 串行 | 删除 `DELETE` 幂等；重复删除不报错 |
| 删除清理时 FTS 删除失败 | FTS 删除包在 SAVEPOINT 中，失败仅回滚该语句并 warning，meta 与书籍删除继续 | meta 删除幂等 |
| 前端接口失败 / 超时 | 节点显示错误态与「重试」；10 秒超时；窗口其余部分可用 | 同 `(dimension, value)` 请求去重 |
| 前端响应乱序 | 请求令牌校验，截断/回退后过期响应丢弃 | 晚到响应不影响当前列状态 |
| 索引就绪后占位替换与用户操作并发 | 按列父书 id 去重请求维度并只替换占位节点，保留路径/视角；期间用户回退或截断列时按令牌丢弃过期恢复结果 | 替换布局幂等，可重复触发 |
| 封面加载失败 / Konva 加载失败 | 封面显示占位块并记录日志；Konva chunk 加载失败显示错误面板，可关闭窗口 | 图片失败不进入缓存死循环，固定占位 |
| 用户重复点击 / 重复删除 | 展开中节点忽略重复点击；`BookDelete._deleting` 防同书并发删除 | 接口 GET 幂等；索引写入 upsert |

## 15. 依赖与集成

| 依赖 / 集成点 | 现状与版本 | 用途 | 注意与降级 |
| --- | --- | --- | --- |
| Konva | npm 新增 `konva`（当前最新 `10.14.0`），仅在探索窗口内动态 `import("konva")` | Canvas 2D 场景图、事件命中、图片/文本/路径绘制 | 首屏不加载；加载失败显示错误面板 |
| Vue / Nuxt / Vuetify | 项目现有 Nuxt 4 SPA（`ssr: false`）、Vue 3、Vuetify 4 | 窗口壳、设置页、主题与 i18n | 不新增路由；`defineAsyncComponent` 异步加载窗口 |
| jieba | 已在 `requirements.txt`，`webserver/services/warmup.py` 启动预热；`handlers/book.py::_load_jieba()` 仅 import jieba | 关键词提取与索引分词 | 提取前需 `import jieba.analyse`；缺失时降级 |
| OpenCC | 已有依赖，`webserver/utils.py::get_opencc` | 关键词繁简变体 | 转换失败保留原词 |
| SQLite FTS5 | Python 标准库 `sqlite3`；本机实测 3.50.2 支持 FTS5 | 关键词分词索引虚表 | 部署环境启动探测；不支持时状态 `error`，探索窗口显示关键词不可用占位，其他维度正常 |
| MyBooks SQLite / SQLAlchemy | `webserver/models.py`、`Base.metadata.create_all`、`_NEW_TABLES_AUTO_ENSURE` | 索引 meta 表与所有业务表 | 新增 `BookExploreIndexMeta` 加入自动建表列表；worker 用独立 Session |
| calibre 数据库访问 | `BaseHandler.calibre_db`、`calibre_db_cache`、`run_calibre_read_async` / `run_calibre_sql`、`db_lock` | 读取书籍元信息、自定义列、执行维度查询 | 只读；原生 SQL 走 `run_calibre_sql`；不直接写 calibre 库 |
| 删除级联 | `webserver/base/book_data_cascade.py::cascade_delete_book_data` | 宿主与工具箱删除路径统一清理 | 回调失败不阻断删除；SAVEPOINT 隔离 FTS |
| 后台任务 | `webserver/services/background_service.py`（新增 `SERVICE_TYPE_BOOK_EXPLORE_INDEX`）、`AppHeader.vue` 任务类型文案 | 顶栏展示索引构建与单书更新进度 | 任务仅内存态；前端 `getTaskTypeLabel` 补映射 |
| 设置系统 | `webserver/settings.py`、`setting_saver.py::ADMIN_SETTING_KEYS`、`AdminSettings.post`、`settings.vue`（`groups.services`、`SPECIAL_BLOCKS`、`SEARCH_ALIASES`） | 索引开关保存、回显、搜索与状态块 | 三处服务端登记缺一不可；三语文案同步 |
| 封面与字体 | `SimpleBookFormatter` 生成 `thumb`（带 `cdn_url` 前缀）、`design-system.css` `--at-*` 变量 | 卡片封面与主题配色 | 跨域不读像素；字体栈读 `body` 计算样式 |
| 测试设施 | 后端 `tests/test_*.py`（unittest）、前端 `app/tests/e2e/`（Playwright，`npm run test:e2e`） | 接口与 E2E 验证 | 新增 `book-explore` 相关测试文件 |

## 16. 可观测性

- 后端探索接口日志（info）：`book_id`、`dimension`、`value`、`start`、`size`、`keyword_status.state` 与 `available`、候选数、过滤后总数、阶段耗时（关键词提取、FTS、格式化），异常记录 error 带堆栈。
- 索引服务日志：启动/停止、FTS5 探测结果、对账批次进度（pending/indexed/failed/elapsed/rate/eta_seconds）、重试与退避、失败书籍 ID 与原因、删除清理结果（含被 SAVEPOINT 回滚的 warning）。
- 运行态可观测面：`/api/admin/book-explore/index/status` 返回 `enabled/state/total/indexed/pending/failed/progress/elapsed_seconds/eta_seconds/rate/index_version/last_error/updated_at`；`/api/book-explore/index/status` 返回 `enabled/state/progress/eta_seconds/available`；`BackgroundService` 顶栏任务展示构建与单书更新进度（含 ETA）。
- 索引维护日志（info）：操作者、动作（`rebuild` / `clear`）、等待当前批次耗时、清空行数、结果（`ok` / `busy` / `internal`）；异常带堆栈，权限拒绝沿用现有鉴权日志。
- 前端调试日志（debug 级别）：窗口打开与关闭、展开/回退/跳层、路径切换、关键词占位状态变化与就绪恢复、状态轮询启停、请求失败/超时/过期丢弃、Konva 或封面加载失败；不打印用户隐私数据。
- 不引入新的监控/追踪系统；沿用现有 `logging` 与 Perf 相关能力。

## 17. 规范符合性

- 本仓库无 `docs/Coding_Standards.md`；遵循 `.trae/rules/project_rules.md`：代码尽量不写注释，确需注释不超过两行；不新增解释性注释或「已移除」说明。
- 关键路径按项目偏好输出调试日志（入口、分支、外部调用、异常、状态变更），日志不含密钥与隐私数据。
- UI 遵循 `document/DESIGN.md` 与 `app/src/assets/css/design-system.css`：颜色、边框、圆角、阴影全部使用 `--at-*` 变量，同时适配 `.v-theme--light` / `.v-theme--dark`；不硬编码主题色；图标使用现有 MDI 子集机制（新增图标会被 `app/scripts/build-mdi-subset.js` 扫描收集）。
- 国际化：新增文案同步 `zh.json`、`zh-TW.json`、`en.json`，不在组件内硬编码中文（后端 `_()` 兜底文案除外）。
- 后端约定：`@js` 包装、`@auth` / `@is_admin` 权限、错误码沿用 `params.*` 风格；calibre 访问遵守 `run_calibre_*` 与 `db_lock` 纪律；MyBooks 数据库经 SQLAlchemy Session 操作；不改 calibre 数据库结构；不新增站点路由；不操作 git。
- 方案文档符合架构师模板要求：包含方案取舍、模块边界、接口、数据模型、对象生命周期、依赖、异常降级幂等并发、安全、性能容量、可观测性、实施拆分、需求映射、风险与未决问题。

## 18. 需求映射

设计条目编号与章节对应：

- DS-1 交互窗口与层级路径（§2、§4.2–4.5、§7.1–7.3）
- DS-2 画布独立组件与渲染（§3、§4.1、§4.4–4.10）
- DS-3 探索接口与书单/信息契约（§5.1–5.2、§5.5–5.7、§6.1–6.3、6.5–6.7）
- DS-4 关键词提取（§5.3.1–5.3.2、5.3.4）
- DS-5 关键词匹配、后台索引与可用性占位（§5.3.3–5.3.5、§5.4、§7.6）
- DS-6 索引设置项、状态展示与手动维护（§5.4.1、§6.4、§6.6、§7.5、§7.6）
- DS-7 删除与回收站处理（§5.4.6）
- DS-8 安全与权限（§13）
- DS-9 异常、降级、幂等与并发（§14）
- DS-10 依赖集成与规范符合性（§15、§17）
- DS-11 对象生命周期（§12）
- DS-12 性能与可观测性（§8、§16）

| 需求 | 说明 | 设计条目 | 验收方式（AC） |
| --- | --- | --- | --- |
| FR-1 | 从书籍详情页打开独立、可关闭的探索窗口，关闭后回到详情页 | DS-1、DS-2 | AC-1：Playwright 打开/关闭/Esc/焦点回归；使用操作区入口 chip 可见 |
| FR-2 | 从左到右逐级展开（书 → 维度 → 书），可回退、面包屑跳层 | DS-1、DS-3 | AC-2：E2E 展开维度、展开书、回退、跳层、加载更多；单测覆盖锚点排除与分页 |
| FR-3 | 维度包含同作者、同出版社、同分类、标签、系列、译者、书名及简介关键词（分词；关键词仅索引就绪时提供） | DS-3、DS-4、DS-5 | AC-3：单测七类维度生成规则与书单查询、索引未就绪不返回 keyword 节点；jieba 缺失降级用例 |
| FR-4 | 书籍卡片封面+书名+作者；两个图标：基础信息（基础元信息+格式文件）、打开书籍详情 | DS-2、DS-3 | AC-4：E2E 信息浮层显示元信息与格式文件（无下载链接）、打开详情跳转；单测 info 字段 |
| FR-5 | 高性能 canvas 动态展示：缩放、平移、每层动态保存最佳视角、回退恢复 | DS-2、DS-12 | AC-5：E2E 缩放/自适应/回退视角恢复（data-scale 断言）；300 节点性能录屏 ≥ 50fps |
| FR-6 | 支持浅色与深色样式切换 | DS-2、DS-10 | AC-6：E2E 切换 `data-theme`；`design-system.spec.js` 同款主题对比检查 |
| FR-7 | 设置-服务提供「启用书名、目录及简介索引」开关与状态；后台建索引可中断多次执行；书籍修改后台单任务更新 | DS-5、DS-6、DS-9、DS-11 | AC-7：设置页 E2E 开关/状态/搜索；单测构建、中断续跑、幂等、增量去重、失败重试、FTS 不可用时占位状态 |
| FR-8 | 删除书籍（含各删除入口与外部删除）时索引清理、格式删除不影响索引 | DS-7 | AC-8：单测各删除入口后 FTS/meta 清理、构建中删除、外部删除对账、回收站恢复补索引 |
| FR-9 | 可见性与权限：私藏、阅读范围、访客、管理员接口 | DS-8 | AC-9：单测 `_AllBooksHidden`、阅读范围过滤、无权锚点书、非管理员状态接口拒绝 |
| FR-10 | 关键词检索语义与性能可解释：分词词项匹配、bm25 排序、缓存失效口径清晰 | DS-5、DS-9、DS-12 | AC-10：单测繁简变体命中、bm25 排序与缓存失效、未就绪错误码；性能指标按 §8 测量（容量假设见 20.2） |
| FR-11 | 索引未启用或未就绪时在探索显示中明确提示：未启用显示「关键词 · 无分词（设置中索引未启用）」禁用占位；构建中/重试中/不可用按状态提示；就绪后自动恢复可点击关键词维度 | DS-5、DS-6 | AC-11：E2E 验证 disabled/building/retrying/error 占位文案与不可点击、就绪后 5 秒内自动替换为关键词节点且路径与视角不变；单测 `keyword_status` 与 `explore.keyword_unavailable` |
| FR-12 | 管理员可在设置-服务手动重建索引或清空索引；清空时同步关闭索引开关并持久化 | DS-5、DS-6 | AC-12：单测与 E2E 覆盖管理员权限拒绝、重建前置条件与幂等、清空清空数据并关闭开关、二次确认与按钮禁用态、并发批次取消与 generation 防脏写 |
| FR-13 | 显示索引进度时同时展示进度（百分比与已索引/总数）和预估剩余时间（ETA） | DS-5、DS-6、DS-12 | AC-13：单测 ETA 计算边界（样本不足返回 null、滑窗速率、pending=0、状态重置）；E2E 验证设置页与探索占位节点显示进度与格式化 ETA、`data-eta-seconds`、样本不足显示计算中、超过 7 天文案 |

## 19. 术语表

| 术语 | 含义 |
| --- | --- |
| 探索窗口 | `BookExploreWindow` 承载的全屏浮层窗口，包含工具栏、画布与 DOM 浮层 |
| 探索路径 / 层（level） / 列（column） | 从根书到当前最右层的单条展开链；每层渲染为一列节点 |
| 书籍节点 / 维度节点 / 加载更多节点 / 关键词占位节点 | 画布上的四类节点：书卡片、维度值胶囊、分页加载占位、关键词索引不可用时的禁用占位胶囊 |
| 无分词 / keyword_status | 索引未启用或未就绪时关键词占位节点显示的状态文案；`keyword_status` 为维度接口返回的可用性快照（`available/state/progress/indexed/total`） |
| 最佳视角 / 视角记忆 | `fitLevel` 计算并应用的当前层视角；`viewports[level]` 保存每层相机，回退时恢复 |
| 维度书单 | `GET /explore/books` 按维度值与分页返回的书籍卡片摘要 |
| 后台索引服务 | `BookExploreIndexService`，负责 FTS5 索引构建、续跑、对账与单书更新 |
| meta 表 / FTS 行 | `book_explore_index_meta` 元信息行与 `book_explore_fts` 虚表行，按 `book_id` 一一对应 |
| `source_modified` / `content_stamp` | calibre `last_modified`（低成本变化检测）与内容 SHA1（真实内容变化判定） |
| 索引状态 | `disabled` / `idle` / `building` / `retrying` / `ready` / `error`；`available` 仅在 `ready` 且无待处理项时为 `true` |
| 重建索引 / 清空索引 / generation | 管理员手动维护操作；重建清空数据后启动全量构建（要求索引开启且 FTS5 可用）；清空清空数据并持久化关闭索引开关；`generation` 每次维护递增，用于阻止旧批次写回脏数据 |
| 已用时间 / 预估剩余时间（ETA） | `elapsed_seconds` 为当前构建运行已用秒数；`eta_seconds` 为预估剩余秒数（`building` / `retrying` 且 `pending > 0` 时为整数或 `null`，`ready` 为 0，其余状态为 `null`）；`rate` 为最近批次窗口平均速度（本/秒），前端由 `formatEta` 格式化为本地化文本 |

## 20. 默认参数与已确认决策

### 20.1 默认参数

| 参数 | 默认值 |
| --- | --- |
| 书单分页 | `size=12`，最大 60；`start` 上限 10000 |
| 维度节点上限 | 共 16 个；作者 3、标签 4、译者 3、关键词 6 |
| 关键词提取 | 书名最多 2 个 + 简介最多 4 个，合计上限 6 个；简介文本截断 1200 字；基础信息简介截断 600 字 |
| 缩放范围 | `0.4 ~ 2.0`；自动适配 clamp 到 `0.6 ~ 1.25` |
| 动画时长 / 视角节流 | 节点布局 220ms；相机恢复 200ms；视角保存节流 100ms |
| 前端请求 | 超时 10 秒；并发展开请求 ≤ 3；同 `(dimension, value)` 去重 |
| 封面资源 | LRU 120 张，并发 4，DPR 上限 2 |
| 缓存 | 关键词查询 30s / 256 项；书单 ID 30s / 256 项；关键词提取 LRU 2048 |
| 书单排序 | `id DESC`；FTS 路径按 bm25（权重 5/2/1），同分按 `id DESC` |
| 索引开关 | `ENABLE_BOOK_EXPLORE_INDEX` 默认 `false` |
| 索引字段与分词 | 书名 / 目录 / 简介；每字段截断 4000 字、最多 500 个词项、词长 ≥ 2；`jieba.cut_for_search` + 停用词过滤；ASCII 转小写 |
| 索引构建 | 批次 50 本；批间休眠 50ms；单本书失败跳过并下轮重试，连续失败 3 次降级到 10 分钟兜底对账 |
| 索引写锁重试 | SQLite busy 时 0.5s → 1s → 2s 退避，最多 3 次 |
| 索引对账 | 启动 / 开启 / 库版本变化（最多每 30s 检查一次）+ 每 10 分钟兜底；设置页状态块轮询 3s |
| 关键词可用性 | 仅 `enabled && state == ready && pending == 0` 时提供关键词维度与 FTS 查询；否则维度列末尾显示禁用占位节点，不设 LIKE 回退 |
| 探索窗口状态轮询 | `idle/building/retrying` 每 5s，`error` 每 15s，`disabled` 停止；窗口隐藏或关闭时暂停/清理；就绪后停止 |
| 索引维护 | 重建仅在 `enabled && fts_available` 时可用；清空同时持久化关闭 `ENABLE_BOOK_EXPLORE_INDEX`；等待当前批次上限 5 秒；重复请求幂等（重建返回 `building`、清空返回 `disabled`） |
| 进度与 ETA 估算 | 最近 10 个批次滑动窗口计算 `rate`（仅统计索引阶段）；累计 < 20 本、有效批次 < 2 或 `rate <= 0` 时 `eta_seconds=null`（显示计算中）；否则 `ceil(pending / rate)`；超过 7 天显示「超过 7 天」；状态接口读取时实时补算 elapsed 与 eta |

### 20.2 已确认决策（原未决项）

以下 9 项已于 2026-12-28 在当前会话逐项确认，当前无未决项：

| 序号 | 事项 | 确认结论 | 落地位置 |
| --- | --- | --- | --- |
| 1 | 探索入口位置 | 放在详情页「使用操作区」`book-usage-actions`，与阅读、下载、听书等 chip 并列 | §2.1、§4.1、§18 AC-1 |
| 2 | 主题切换模式 | 窗口内本地浅色 / 深色两态，初始值取站点主题，不写回站点设置 | §2.3、§4.8 |
| 3 | 基础信息浮层下载 | 不提供下载，只展示格式与大小，不下发 `href` 与签名；下载仍走详情页 | §5.6、§6.3、§13 |
| 4 | 探索路径写入 URL | 不写入 URL，路径仅保留在窗口会话内，关闭即清空 | §1.3、§2.1 |
| 5 | 管理员手动维护按钮 | 提供「重建索引」与「清空索引」按钮；重建需开关开启且 FTS5 可用；清空会清空数据并持久化关闭索引开关；两者均二次确认并幂等 | §5.4.1、§5.4.4、§6.6、§7.5、§10、§18 FR-12 |
| 6 | 容量与部署基线 | 书库 ≤ 5 万册、应用单进程部署；超出该基线需重新评估批次、休眠与性能指标 | §8、§20.1 |
| 7 | 目录是否提取关键词 | 目录不参与关键词维度提取，只参与 FTS 索引匹配；关键词维度只来自书名 + 简介 | §5.2、§5.3.1、§5.4.3 |
| 8 | 关闭索引时数据处理 | 保留已建索引数据（仅停止 worker 并在探索显示无分词占位），重新开启可续跑；只有「清空索引」才清空数据 | §5.4.1、§5.4.4、§5.4.6 |
| 9 | 外部改目录不刷新 `last_modified` | 接受首期限制：对账按 `source_modified` 快速检查，外部目录改动滞后可由对账重试、重新开启或手动重建补齐 | §5.4.4、§6.6、§11 |

补充需求（2026-12-28）：显示索引进度时需同时显示进度（百分比与 `indexed/total`）和预估剩余时间（ETA）。已作为 FR-13 / AC-13 纳入本方案，涉及 §5.3.5、§5.4.1、§5.4.4、§6.1、§6.4、§6.5、§7.5–7.6、§8、§10、§16、§20.1。
