# Vue 2 前端栈迁移实施方案

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 MyBooks 前端从 Nuxt 2 / Vue 2 / Vuetify 2 迁移到受支持的 Nuxt 4 / Vue 3 / Vuetify 4，同时保持现有 SPA 部署、API 契约和用户可见行为。

**Architecture:** 前端继续以静态 SPA 运行，由 Docker 构建阶段生成文件、Nginx 提供静态资源并将 API 请求转发给 Tornado；不引入 Nuxt 服务端运行时。迁移在独立分支完成，以兼容层、路由/插件/状态、组件和部署为验收阶段，所有阶段完成后再整体上线。

**Tech Stack:** Nuxt 4.7.1、Vue 3.5+、Vuetify 4.4.2、`vuetify-nuxt-module`（当前核对版本 `1.0.0-rc.9`）、vue-i18n 11、Vite、Node.js 24.15+、npm。

**Spec:** 本文“目标与决策”和“迁移阶段”章节；本文是自包含的迁移规格与实施计划。

## Global Constraints

- 目标栈为 Nuxt 4 + Vue 3.5+ + Vuetify 4；Nuxt/Vuetify 版本按迁移实施时最新兼容补丁锁定。
- Node.js 构建环境最低为 24.15.0；Nuxt 4.7.1 的 engine 要求为 `^22.22.3 || ^24.15.0 || >=26.0.0`。
- 保持 SPA + 静态文件部署；生产镜像不运行 Nuxt Node 服务，不改变 Tornado API 路径或鉴权边界。
- MyBooks 前端统一使用 npm 与 `app/package-lock.json`；Docker 构建使用 `npm ci`，删除重复的 `app/pnpm-lock.yaml`。MyReader 自身的 pnpm 工作流不在本方案范围内。
- 迁移初期保留 `app/src/` 目录和 JavaScript，不顺带移动 134 个 Vue 组件或进行 TypeScript 全量改写。
- 保留 Vuex 状态与 mutation 语义，迁移到 Vue 3 可用版本；不把 Pinia 重写混入本次迁移。
- 最终产物沿用当前 Nginx 静态根目录 `/var/www/mybooks/app/dist/`，除非迁移验证证明 Nuxt 4 产物无法映射到该目录。
- 不用 `@vue/compat` 作为最终运行依赖；如在开发分支短期试用，发布前必须移除并通过 Vue 3 原生运行的全部验收。
- 不因迁移而弱化 Markdown/HTML 消毒、前后端鉴权或上传校验。
- 构建体积以同一工具、同一 gzip 算法测量；当前基线约为初始 JS+CSS gzip 283 KiB，迁移目标不超过基线，超出时须记录原因并优化后经评审接受。

## Review Focus

- **登录和功能模块路由守卫**：公开登录页、`next` 深链、访客 TXT 阅读授权、禁用模块页面的跳转顺序必须不变；由 Task 1 的 `auth-routes.spec.js` 固定。
- **外观首帧和动态主题**：localStorage、站点默认主题、用户主题的优先级及 CSS 变量/Vuetify 主题必须同步；由 Task 1 的 `theme-i18n.spec.js` 固定。
- **多语言懒加载和回退**：中文、繁体中文、英文按需加载，缺失翻译回退中文，Vuetify 组件语言同步；由 Task 1 的 `theme-i18n.spec.js` 固定。
- **静态深链和资源路径**：直接刷新嵌套路由、静态头像/封面/图标和带 hash 的 `_nuxt` 资源必须正确；由 Task 6 的 Docker/Nginx smoke test 固定。
- **不可信富文本**：Markdown/HTML 展示仍经 DOMPurify 等既有清理边界；由 Task 5 的渲染回归用例固定，不能将安全修复推迟到迁移完成后。

---

## 1. 现状、目标与决策

### 1.1 当前实现

- `app/package.json` 当前依赖 Nuxt 2.18.1、Vue 2、Vuetify 2、vue-i18n 8 和 Webpack 4。
- `app/nuxt.config.js` 使用 Nuxt 2 的 `buildModules`、`@nuxtjs/vuetify`、`dir.static`、`publicRuntimeConfig`、`build.extend` 和 `extractCSS` 配置。
- `app/src/` 有 134 个 Vue 单文件组件；包括自定义 API/session 插件、i18n 懒加载、Vuex store、登录与模块中间件、Vuetify 主题外观、图表和阅读相关页面。
- Docker 的前端 builder 仍使用 Node 16 和 `npm install`；项目还同时有 `app/package-lock.json`、`app/pnpm-lock.yaml`，而 `package.json` 声明 pnpm。
- Nginx 对 API 路径反向代理给 Tornado，其余页面使用 `try_files ... /index.html` 提供 SPA fallback；生产环境已启用 gzip 和 hash 资源缓存。
- 前端目前没有独立的自动化测试脚本；现有主要门禁是 ESLint 和 Nuxt build。

### 1.2 目标版本核对（2026-12-24）

- Nuxt 当前稳定主版本为 4，核对版本为 4.7.1；不再把 Nuxt 3 作为最终目标，避免方案一开始就落后一个主版本。
- Vuetify 当前核对版本为 4.4.2，peer dependency 要求 Vue 3.5+；`vuetify-nuxt-module` 当前核对版本为 `1.0.0-rc.9`，peer dependency 接受 Vuetify 3 或 4，要求 Vite，不支持 Webpack。
- `vuetify-nuxt-module` 当前为 release candidate，因此迁移初期必须做 Nuxt 4 + Vite + Vuetify 4 的构建与主题/图标 smoke test；实施时若已有兼容的正式版本，优先采用正式版并锁定。
- vue-i18n 11.5.3 的 peer dependency 支持 Vue 3；保留现有自定义语言选择和消息懒加载，不为此额外引入另一套路由/i18n 模块。
- 版本信息来自当前 npm 元数据和 Nuxt/Vuetify 模块页面，是时间点快照；正式实施前重新核对发布状态、Node engine、peer dependencies 和安全公告。

### 1.3 安全工作与迁移的边界

2026-12-24 检查时，Dependabot 有 355 条记录、涉及 170 个唯一 advisory；Code Scanning 有 141 条（115 High、26 Medium）。锁文件重复会造成重复告警，告警数量不等于可利用漏洞数量；实施前须重新拉取当前告警并核实依赖是否生产可达。

下列事项属于独立安全修复，不应等到前端迁移后才处理：

1. `webserver/handlers/podcast.py` 将标题、书名、作者等内容插入 HTML 的 XSS 风险，应单独优先修复并验证输出编码。
2. Vuetify 2、vue-i18n 8、DOMPurify 旧版本的受影响范围按实际告警和可达 API 核验；能独立升级且兼容现栈的修复可提前做。
3. Code Scanning 的 path-injection 告警按路径约束、调用入口和鉴权逐条核实，不能直接将告警数当成可利用漏洞数。
4. Secret Scanning API 曾返回 404；这不构成“没有 secret 告警”的证据，需在 GitHub Security 页面人工确认。
5. `BookShareDialog.vue` 的分享密码随机数、EPUB 修复工具的脚本过滤等告警点另立安全事项，不在本迁移计划中顺手改写。

## 2. 文件结构与职责

| 路径 | 迁移中的职责 |
|---|---|
| `app/package.json`、`app/package-lock.json`、`app/pnpm-lock.yaml` | 统一 npm 依赖来源，替换 Vue 2 生态包，固定可复现依赖树；删除 pnpm 锁文件。 |
| `app/nuxt.config.js` | 将 Nuxt 2 配置迁移到 Nuxt 4，保留 `src/` 布局、静态输出、head、CSS、图标子集和运行时 API 地址。 |
| `app/src/plugins/` | 迁移 API/session、运行时插件、i18n 和外观插件的 Nuxt 3/4 插件接口。 |
| `app/src/middleware/`、`app/src/store/` | 迁移全局路由守卫与 Vuex 安装方式，保留原有授权决策和状态变更语义。 |
| `app/src/pages/`、`app/src/components/`、`app/src/layouts/` | 逐批迁移 Vue 3/Vuetify 4 模板、组件、props、事件、图标、主题和第三方包装组件。 |
| `app/src/utils/appearance.js`、`app/scripts/first-frame-appearance.js` | 保留外观设置的 CSS 变量、Vuetify 主题应用和首帧无闪烁逻辑；Nuxt 4 不再使用 `app.html`，首帧脚本通过 `app.head.script` 注入。 |
| `Dockerfile` | 使用 Node 24 builder、`npm ci` 和 Nuxt 4 静态产物；生产镜像仍只接收静态文件。 |
| `.github/workflows/` | 添加或调整前端 lint/build/E2E/Docker 验收；MyReader 自身的 pnpm 安装流程保持不变。 |
| `app/README.md`、`document/Development.zh_CN.md` | 更新安装、开发、构建命令和 Node 版本要求，删除 Nuxt 2/Webpack 4 说明。 |
| `app/playwright.config.js`、`app/tests/e2e/` | 新增前端关键路径浏览器回归测试。 |

## 3. 迁移阶段

本迁移是一次跨主版本切换，不要求中间阶段单独发布。使用专用分支，阶段完成后保留可审查提交；全部验收通过前，生产分支继续使用现有镜像。

### Task 1：建立前端行为基线

**Files:**
- Create: `app/playwright.config.js`
- Create: `app/tests/e2e/auth-routes.spec.js`
- Create: `app/tests/e2e/theme-i18n.spec.js`
- Modify: `app/package.json`

**Interfaces:**
- 测试通过浏览器访问当前 Nuxt dev server，并用 Playwright 路由 mock 固定 `/api/user/info` 等会话响应；不依赖真实书库或外网服务。
- 后续阶段必须继续运行 `npm run test:e2e`，不得删去或放宽既有断言来适配迁移。

- [x] **Step 1: 建立会失败的路由行为用例**

在 `auth-routes.spec.js` 覆盖：公开 `/login/` 可打开；启用强制登录时访问受保护深链会跳转登录并保留完整 `next`；具有分享授权的访客可进入 `/book/123/readtxt/`；关闭的功能模块页面按现有规则跳转，不能覆盖强制登录产生的 `next`。

- [x] **Step 2: 建立会失败的外观和语言用例**

在 `theme-i18n.spec.js` 覆盖：初始化时从缓存采用用户外观且首屏 CSS 变量正确；切换浅/深色后 `data-appearance-dark`、Vuetify theme class 与 `--v-theme-background` 同步；切换到 `zh-TW` 时按需加载语言包并验证缺失翻译回退中文；`auth-routes.spec.js` 覆盖 `zh`、`zh-TW`、`en` 语言切换与 Vuetify 组件文案同步，且各语言包不在首次加载时全部下载。

- [x] **Step 3: 添加最小 Playwright 配置和测试命令**

在 `app/package.json` 添加 `@playwright/test` 与 `test:e2e`，测试以当前应用开发服务器为 webServer；API 使用固定 mock，不在测试中连接线上实例。

- [x] **Step 4: 运行测试并记录当前基线**

Run: `cd app && npm run test:e2e`

Expected: 测试在当前版本通过。当前登录页曾在 Vuex strict mode 下直接写 `site_title_template` 并进入 500；通过现有 `sync_sys` mutation 更新后再记录基线。其他现有行为差异先判断并记录，不通过删除断言来“修复”基线。

- [x] **Step 5: 验证原构建基线**

Run: `cd app && npm run lint && npm run build-spa`

Expected: 两条命令通过；保存初始 gzip 体积和生成的 chunk 列表，作为 Task 6 对比基准。

说明：迁移完成后旧 Vue 2/Nuxt 2 构建链已移除，无法重新生成旧栈 chunk；基线沿用计划记录的约 283 KiB gzip，迁移后同口径实测与差异见 Task 6 Step 3 与验收记录。

### Task 2：统一依赖管理和锁文件

**Files:**
- Modify: `app/package.json`
- Modify: `app/package-lock.json`
- Delete: `app/pnpm-lock.yaml`
- Modify: `Dockerfile`
- Modify: `app/README.md`
- Modify: `document/Development.zh_CN.md`

**Interfaces:**
- app 安装命令统一为 npm；Docker builder 从 `app/` 安装依赖时只读取 `package-lock.json`。
- 根仓库的 MyReader pnpm 工作流不属于 MyBooks app，不随本任务迁移。

- [x] **Step 1: 固定 npm 为 app 唯一包管理器**

以 Docker 当前实际消费的 `app/package-lock.json` 为权威锁文件；修正 `packageManager` 元数据和开发文档为同一套 npm 用法，删除 app 的 pnpm 锁文件，不改 MyReader 子项目的锁文件。

- [x] **Step 2: 让 Docker 使用锁文件确定性安装**

将 Dockerfile 中 app builder 的 `npm install` 改为 `npm ci`；暂时保留现有 Nuxt 2/Node 16 构建版本，避免把旧 Webpack 与新 Node 的兼容问题混入本任务。

- [x] **Step 3: 验证单锁文件安装**

Run: `cd app && npm ci && npm run lint && npm run build-spa`

Expected: 安装不改写锁文件，lint/build 通过；`git status` 中不再出现新生成或变化的 `app/pnpm-lock.yaml`。

### Task 3：切换 Nuxt 4 / Vue 3 / Vuetify 4 构建底座

**Files:**
- Modify: `app/package.json`
- Modify: `app/package-lock.json`
- Modify: `app/nuxt.config.js`
- Modify: `Dockerfile`
- Delete: `app/src/app.html`
- Create: `app/scripts/first-frame-appearance.js`

**Interfaces:**
- 构建入口仍由 `npm run build-spa` 提供；开发服务端口继续为 9000。
- 输出必须能映射到 `/var/www/mybooks/app/dist/`；Nginx 继续将 API 交给 Tornado、页面 fallback 到 `index.html`。
- Vuetify 通过兼容 Nuxt 4 + Vite 的 `vuetify-nuxt-module` 集成；应用不再安装 `@nuxtjs/vuetify` 或 Webpack 4。

- [x] **Step 1: 更新 Nuxt/Vue/Vuetify 核心依赖**

将 Nuxt、Vue、Vuetify、vue-i18n 和 Vuetify Nuxt module 更新到目标主版本；移除 Vue 2 专属的 `vue-template-compiler`、`vue-server-renderer`、Webpack 4 和 `@nuxtjs/vuetify`。本步骤只处理构建底座，第三方 Vue 2 包列入 Task 5。

- [x] **Step 2: 迁移 Nuxt 配置并保留 src 布局**

将 Nuxt 2 的 `buildModules`、`head`、`publicRuntimeConfig`、`dir.static`、`build.extend`、`extractCSS` 映射到 Nuxt 4/Vite 对应配置；保留 `srcDir: 'src/'`、API 地址运行时配置、CSS 顺序、图标子集构建钩子、9000 端口及 `ssr: false`。把 Vuetify 的主题、图标、sass 变量和语言配置迁移到 module 支持的配置项。

- [x] **Step 3: 使用 Node 24 构建 SPA**

将 Docker builder 改为官方 Node 24 镜像；`build-spa` 调用 Nuxt 4 的 `nuxt generate`，把 `.output/public/` 内容复制到 `/app-static/dist/`。生产 stage 不安装前端 npm 依赖。

- [x] **Step 4: 验证空壳构建和容器产物**

Run: `cd app && npm ci && npm run lint && npm run build-spa`

Expected: Node 版本满足 `>=24.15.0`，Nuxt 4/Vite/Vuetify 4 module 构建通过，产物位于 `dist/` 且含入口 HTML、带 hash 的 `_nuxt` 资源和静态 public 文件；另运行 `docker build --target production` 验证多阶段 copy 路径存在。

- [x] **Step 5: 验证 module 发布状态和最小组件渲染**

用 Nuxt 4 页面确认 `v-app`、`v-btn`、MDI 图标、Vuetify 全局样式均正常。若 `vuetify-nuxt-module` 仍是 RC，记录版本与已知限制，并将其作为发布阻断项评审，不允许悄悄换成未维护的 Webpack 集成。

### Task 4：迁移插件、会话、路由守卫、Vuex 与 i18n

**Files:**
- Modify: `app/src/plugins/mybooks.js`
- Modify: `app/src/plugins/session.js`
- Modify: `app/src/plugins/load-plugins.js`
- Modify: `app/src/plugins/i18n.js`
- Modify: `app/src/plugins/appearance.js`
- Modify: `app/src/middleware/require-login.js`
- Modify: `app/src/middleware/module-gate.js`
- Modify: `app/src/store/`

**Interfaces:**
- API 插件继续向页面和组件提供现有 `$backend`、会话插件继续提供 `$ensureSession`；URL、请求头、错误结构和 Cookie 行为不变。
- 路由守卫只负责前端 UX；后端鉴权继续是安全边界。
- 迁移后仍用 Vuex mutation 更新状态；`appearance.js` 中的订阅逻辑不可改成绕过 store 的直接状态写入。

- [x] **Step 1: 迁移 Nuxt 插件注册接口**

将旧 `({ app }, inject)` 插件改为 Nuxt 4 `defineNuxtPlugin` / `nuxtApp` 接口，逐个迁移 API、session、运行时加载插件和 appearance；需要客户端 DOM 的插件明确标为 client-only，不在服务端访问 `window`、`document` 或 `localStorage`。

- [x] **Step 2: 安装 Vuex 4 并保持状态接口**

用 Vue 3 兼容的 Vuex 版本创建并安装 store；保留 state、mutation 名称和命名空间结构，确保组件 `$store`、插件 `store.subscribe`、异步加载及登出清理仍工作。除非 Vuex 在 Nuxt 4 中存在已证实的阻断，不新增 Pinia 迁移。

- [x] **Step 3: 迁移全局路由中间件**

将 `require-login` 和 `module-gate` 改为 Nuxt 4 route middleware API；保留公共路径白名单、`next` 编码、访客 TXT 分享放行、模块关闭处理顺序和 API 会话刷新逻辑。

- [x] **Step 4: 迁移 vue-i18n 并保留按需加载**

用 `createI18n` 接入 vue-i18n 11；保留 `zh`、`zh-TW`、`en` locale id、中文 fallback 和 `$t` 模板调用。将语言包动态加载改为 Vite 可静态分析的按需 import（例如 `import.meta.glob`），确保只在选择语言时下载该语言包，并在 locale 变化时同步 Vuetify locale。

- [x] **Step 5: 运行路由、插件和语言回归**

Run: `cd app && npm run test:e2e`

Expected: Task 1 的所有断言通过；补充一条会话过期清理测试，确认 `user.is_login` 清空后受保护路由不再放行。

### Task 5：迁移 Vuetify 组件与第三方 Vue 生态

**Files:**
- Modify: `app/src/components/**/*.vue`
- Modify: `app/src/pages/**/*.vue`
- Modify: `app/src/layouts/**/*.vue`
- Modify: `app/src/utils/appearance.js`
- Modify: `app/package.json`
- Modify: `app/package-lock.json`
- Modify: `app/src/assets/css/`

**Interfaces:**
- 公共组件行为和后端请求契约不变；页面之间仍使用现有路由和状态模型。
- `applyAppearance` 仍负责将同一份外观设置落到 CSS variables 与 Vuetify theme；`scripts/first-frame-appearance.js` 的首帧脚本与运行时实现保持等价。

- [x] **Step 1: 按组件族迁移共享 UI**

先迁移 app shell、layouts、导航、对话框、表单、通知和共享组件；按 Vuetify 4 migration guide 更新已移除/重命名组件、props、slots、事件、主题和 MDI 图标用法。禁止只为消除编译错误而删除操作或校验。

- [x] **Step 2: 替换 Vue 2 专属包装库**

将 `vue-chartjs@3` 升到 Vue 3 兼容主版本并保留现有 Chart.js 图表行为；将 Vue 2 专属拖拽、图片裁剪等包装库替换为支持 Vue 3 的版本或本地薄包装。逐个确认 `vue-cookies`、marked、qrcode 等实际依赖的 Vue 3/Nuxt 4 兼容性；删除不再需要的兼容包。

- [x] **Step 3: 迁移页面与复杂交互**

按页面域迁移 `pages/`、阅读器入口、书籍详情、管理页、图表和 toolbox 页面；改写 Vue 3 已移除的 filters、`.sync`、生命周期钩子和旧 slot/listener API。保留上传、阅读、音频、动态 toolbox 和组件间事件的行为。

- [x] **Step 4: 更新 Vuetify 主题和外观适配**

将 v2 的 `theme.dark` / `theme.themes` 修改为 Vuetify 4 theme API；从 `appearance.js` 统一调用新接口，保留 CSS variables、品牌色/强调色、深浅色、`localStorage` 优先级和首帧脚本。保留 MDI 子集脚本以及字体、背景、design-system CSS 的覆盖顺序。

- [x] **Step 5: 验证富文本安全和页面核心行为**

新增/更新回归测试：Markdown 中的 `<script>`、事件属性和 `javascript:` URL 不得执行；清理后的安全格式仍可显示。再运行 `npm run lint`、`npm run test:e2e`，并逐域检查阅读、书籍详情、上传、图表、设置和 toolbox 页面无 Vue/Vuetify runtime error。

### Task 6：完成静态部署、CI、安全和上线验收

**Files:**
- Modify: `Dockerfile`
- Modify: `.github/workflows/` 中负责 MyBooks Docker build 的 workflow
- Modify: `app/package.json`
- Modify: `app/README.md`
- Modify: `document/Development.zh_CN.md`
- Verify: `conf/nginx/mybooks.conf`

**Interfaces:**
- Docker production stage 仍只接收构建后的静态前端；Nginx root、API proxy、缓存与 SPA fallback 的功能保持原样。
- 回滚只需重新部署迁移前镜像；不需要数据库 schema/API 回滚。

- [x] **Step 1: 加入 CI 前端门禁**

CI 使用 Node 24.15+，依次执行 `npm ci`、`npm run lint`、`npm run test:e2e`、`npm run build-spa`；Docker workflow 的 `docker-build` job 在 PR/push 触发，不推送镜像，构建 `linux/amd64` 与 `linux/arm64` 到 OCI 产物；发布仍由 `workflow_dispatch` 的 `build` job 负责。

- [x] **Step 2: 验证镜像中的静态路径与 Nginx fallback**

构建 production image 并启动本地 smoke 环境；确认 `/`、`/login/`、一个嵌套路由直接刷新均返回 SPA HTML，`/_nuxt/` chunk 和 `/logo/`、`/avatar/` 等静态资源返回 200，`/api/` 仍转发给 Tornado。运行 `nginx -t`。

- [x] **Step 3: 执行告警与 bundle 对比**

重新检查 GitHub Security 和 npm audit；确认生产依赖无未解释的 Critical/High 告警，剩余告警记录 advisory、依赖路径、生产可达性和接受理由。使用 Task 1 的同一测量方式比较初始 gzip 总量与约 283 KiB 基线；保留 locale 和页面 chunk 懒加载，超出预算则拆分或减少依赖后复测。

- [x] **Step 4: 更新开发文档并清理旧配置**

更新开发者安装/调试/构建指令为 npm + Node 24 + Nuxt 4/Vite；移除 Node 17 `--openssl-legacy-provider`、Nuxt 2 文档链接和过时的 Webpack 说明。确认最终 lockfile 只有 `app/package-lock.json`，且不再依赖 Vue 2、Vuetify 2、Webpack 4。

- [x] **Step 5a: 本地 staging 等价验收与回滚演练**

使用本地 production 镜像容器作为 staging 等价环境完成已执行项的冒烟检查，并记录新镜像 tag 与迁移前镜像 tag；若出现静态资源 404、路由鉴权差异、运行时错误或核心流程失败，立即回滚迁移前镜像，不在生产现场热修。

验收说明：本地已执行登录/登出、分享访客、书籍列表/详情与分类选择、设置页选择器、表单校验、上传/导入列表入口、首页图表懒加载、主题切换、三语言与缺失翻译回退、移动视口、浏览器刷新、静态路径和 API 代理；新镜像 tag `mybooks:vue3-review-fix`（image `sha256:e63fc6df1a678560bf914968ed4808a09150674c725144d9a0f997e91bb5279c`）；迁移前 tag `poxenstudio/mybooks:latest`（image `sha256:d20b509aa77ff5652346c0665d258de907ff45d0adf70045de3d770f26a0b980`）。回滚演练：用迁移前镜像启动独立容器，`/` 返回旧 Nuxt 2 页面及旧 `/_nuxt/b65d3aa.js`，数据无需迁移。

- [ ] **Step 5b: 真实 CI 双平台构建与远端 staging 验收**

待实际触发 GitHub Actions `docker-build` job 完成 `linux/amd64`、`linux/arm64` 构建，并在独立远端 staging 完成登录/登出、分享访客阅读、书籍列表与详情、搜索、上传、图表、主题切换、三种语言、移动视口和浏览器刷新检查并记录结果；上线前完成。

### 验收记录（2026-12-24，第 2 轮 review 修复更新）

- `npm run lint`、`npm run test:e2e`（23 个用例）与容器内 `npm run build-spa` 通过；本轮补齐 R-7：`theme-i18n.spec.js` 新增浅/深色切换后 `data-appearance-dark`、Vuetify theme class 与 `--v-theme-background` 同步断言，以及切换 `zh-TW` 时语言包按需加载和缺失键回退中文断言；S-5：`layouts/default.vue` 的页脚、公告、上传组件统一改为 `defineAsyncComponent`。
- 第 1 轮修复项保持：Vuetify 4 表单 `validate()` 改 async 适配、vue-i18n legacy locale 赋值与 Vuetify 语言包注册、站点图标/分类自动补全 `#item` 插槽使用 `v-list-item v-bind="props"`、元数据来源 chip 通过 `v-model:menu` 打开菜单、首页标题模板移除覆盖、注释路径更新；补充表单校验、三语言切换与 Vuetify 文案、图标/来源选择器、分类选择、首页图表与标题 E2E。图表组件裸 `() => import()` 导致 `[object Promise]` 的问题已统一改为 `defineAsyncComponent`，首页统计图表渲染 3 个 canvas。
- 容器 dd2e 与本地 production 镜像 `mybooks:vue3-review-fix` 冒烟通过：`/`、`/login/`、`/book/12/edit`、`/_nuxt/`、`/logo/`、`/avatar/`、`/api/` 与 `nginx -t`；生产镜像上登录回跳 `/all`、刷新保持会话、登出后受保护路由回 `/login/?next=/all`、访客分享密码页、书籍详情分类 POST、语言切换（zh/en/zh-TW）、站点图标选择器 7 项可点击、元数据来源 chip 菜单、首页标题与 3 个图表 canvas、页脚/公告/上传入口渲染、移动视口无横向溢出且无 pageerror。
- 本地 `docker build --target production` 已通过（Node 24 builder + `docker.m.daocloud.io` 镜像源，最终镜像 `mybooks:vue3-review-fix`，image `sha256:e63fc6df...`）；workflow 新增 PR/push 触发的 `docker-build` job，不推送镜像，构建 `linux/amd64` 与 `linux/arm64` 到 OCI，发布仍由 `workflow_dispatch` 的 `build` job 执行。本地 Docker Hub 直连超时，因此本地验证改用可达镜像源；CI 使用官方源与 ghcr base。真实 GitHub Actions 双平台执行与远端 staging 见 Task 6 Step 5b，尚未完成。
- 回滚演练：迁移前镜像 `poxenstudio/mybooks:latest`（image `sha256:d20b...`）启动独立容器后 `/` 返回旧 Nuxt 2 页面和旧 `/_nuxt/b65d3aa.js`；本次迁移不改 API 契约和数据结构，无需数据回滚。
- 生产依赖审计（`npm audit --omit=dev`）：0 Critical、1 High（`tar`，Nuxt/Nitro 构建链传递依赖，仅构建期使用，不进入静态产物）、9 Moderate（均来自 Nuxt 构建链）；`dompurify` 已从 2.5.9 升级到 3.5.2，`cross-spawn`、`brace-expansion` 已通过锁文件更新修复。
- 初始 gzip 体积（与基线同口径统计入口 HTML 的 modulepreload/script/stylesheet）：首页 JS 277.3 KiB + CSS 37.8 KiB = 315.2 KiB；登录页 JS 258.0 KiB + CSS 37.8 KiB = 295.8 KiB；全部 `_nuxt` JS 914.8 KiB、CSS 106.3 KiB。JS 单项低于 283 KiB 基线；JS+CSS 超出约 32 KiB（首页）/13 KiB（登录），主要增量是 Vuetify 4 组件样式与框架运行时；已通过 `LibraryOverview` 图表异步加载移除首页初始预载的 Chart.js（约 64 KiB gzip），语言包保持按需加载；本轮修复未新增首屏依赖，第 2 轮架构复核已接受该偏离。
- 首帧外观脚本改由 `app/scripts/first-frame-appearance.js` 经 `app.head.script` 注入；Nuxt 4 不再支持 `app/src/app.html`，已删除旧文件。
- 回滚方案：保留迁移前镜像 tag `poxenstudio/mybooks:latest`，异常时直接回滚镜像；本次迁移不改 API 契约和数据结构，无需数据回滚。
- 尚未执行（上线前补齐）：真实 GitHub Actions `docker-build` 的 `linux/amd64`/`linux/arm64` 构建结果；独立远端 staging 验收；实际文件上传动作、搜索页与 toolbox 深度路径。

## 4. 风险与应对

| 风险 | 影响 | 应对与阻断条件 |
|---|---|---|
| Vuetify Nuxt module 仍为 RC 或与 Nuxt 4 有未解决兼容问题 | 构建或主题/SSR 注入不稳定 | 先做最小 Nuxt 4 + Vite + Vuetify 4 容器构建；存在无法解释的 hydration/theme 错误时暂停大规模页面迁移，重新评估兼容 module。 |
| Nuxt 2 → Nuxt 4 的目录、插件和运行时配置变化 | 应用启动、路由和运行时 API 配置失败 | 保留 `app/src/` 与 `$backend` / `$ensureSession` 接口；先过插件/路由基线，再逐批迁移页面。 |
| Vuetify 2 → 4 的组件/主题 API 变化 | 控件行为、样式和无障碍属性回归 | 以共享组件为先，逐页检查控制台和交互；用现有外观设置覆盖深浅色、用户色和站点默认色。 |
| Node 16、Webpack 4 与 Node 24 不兼容 | 迁移前构建无法验证 | Task 2 只清理锁文件；Node 24 与 Nuxt/Vite 切换放在 Task 3 同一变更阶段。 |
| 现有 E2E 覆盖不足 | 迁移后才发现登录、分享或主题回归 | Task 1 先建立行为用例；上线前再做 staging 全路径手工 smoke。 |
| 迁移期间安全告警状态变化 | 遗漏新漏洞或错误归因 | 依赖锁定后重跑 GitHub Security/npm audit；安全快照只作背景，不当作实时结论。 |
| 构建后初始 bundle 变大 | 首屏加载变慢 | 复用按需组件、locale 与路由拆包；通过 gzip 实测与现有约 283 KiB 基线对比。 |

## 5. 上线完成定义

- CI 的 npm 安装、lint、Playwright、Nuxt SPA 构建和 amd64/arm64 Docker 构建全部通过。
- 线上仍使用 Nginx 静态托管，API 代理和 SPA deep-link fallback 无行为变化。
- Review Focus 中的路由、访客授权、主题首帧、多语言懒加载、静态路径和富文本安全均有自动化或明确的 staging 验收结果。
- 应用运行时不再依赖 Vue 2、Vuetify 2、Nuxt 2、Webpack 4 或 `@vue/compat`；依赖安装只有一份权威锁文件。
- 生产依赖告警、无法消除的构建告警和 bundle 体积差异均有经过评审的书面说明。
- 已验证使用迁移前镜像 tag 可以快速回滚，且无需数据迁移或 API 降级。

## 参考资料

- [Nuxt 4 Upgrade Guide](https://nuxt.com/docs/getting-started/upgrade)
- [Nuxt Vuetify Module](https://nuxt.com/modules/vuetify-nuxt-module)
- [Vuetify Nuxt Module 文档](https://nuxt.vuetifyjs.com/)
- [Vuetify 3 to 4 Migration](https://vuetifyjs.com/en/getting-started/upgrade-guide/)
- [Vue 2 终止维护说明](https://blog.vuejs.org/posts/vue-2-eol)
- [vue-i18n 文档](https://vue-i18n.intlify.dev/)
