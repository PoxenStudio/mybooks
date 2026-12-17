# 实施记录：EPUB 派生版本与批注服务

- task-id：20261215-epub-extension
- 角色：开发工程师
- 开始日期：2026-12-15
- 技术方案基线：v0.5 + G1 已确认口径（A13/A19/A39/A41、配额、管理员边界、漂流瓶文件内留言与按作者替换）
- 门控说明：G1 记录为「需修改」，用户直接要求开始实施；本记录只覆盖已实现的纯引擎与后续明确列出的范围，不代表架构评审通过。

## 当前进度

### 已完成

| 范围 | 代码 | 说明 |
| --- | --- | --- |
| 领域模型 | `webserver/epub_extension/models.py` | Annotation/Bottle/Review/Profile/Locator/BuildOptions/BuildResult |
| 错误与 issue | `errors.py` | 业务错误码、200 条 issue 上限 |
| 解析器 | `parsers.py` | 批注/漂流瓶/评论/档案；稳定 ID；时间归一；指纹；漂流瓶按 author 后者覆盖；地址 consent 强制 |
| EPUB 容器 | `epub.py` | container/OPF 解析、ZIP 安全校验、mimetype 首项 STORED、原子覆盖、sha256 |
| XHTML | `xhtml.py` | 文本索引、引文+前后文定位、跨文本节点包裹、脚注、EPUB2/3 结构、样式引用 |
| 定位 | `locator.py` | quote 优先，position 仅无 quote 时使用 |
| 批注渲染 | `annotations.py` | 预设/自定义色、类名 ID、noteonly、章末脚注、EPUB2/3 |
| 头像 | `social.py` | Pillow 格式校验、缩放、JPEG/PNG/WebP、单张与总量预算、哈希命名 |
| social/extension | `social_assembler.py` | 档案引用完整性、variantId 派生、OPF 所需元数据 |
| 产物自检 | `validation.py` | ZIP、mimetype、manifest 注册、social 引用、章节 id 唯一性 |
| 门面 | `builder.py` | 解析→定位→改写→打包→自检；未定位降级 |
| 自动化测试 | `tests/test_epub_extension_builder.py`、`tests/test_epub_variant_service.py` | 11 项：EPUB2/3、头像、漂流瓶替换、指纹、未定位、consent、签名拒绝、真实书、ORM 取数、TTL、下载分派 |
| 数据取数 | `services/epub_annotation_source.py` | 读取 `reading_records` 公开笔记、`book_reviews` 已通过评论、`readers` 昵称与本地头像；不写数据库 |
| 产物服务 | `services/epub_variant_service.py` | 固定目录 `EPUB_VARIANT_DIR/<book_id>/`、`variant.json`、同步/后台生成、单运行+单排队骨架、TTL 清理 |
| 管理接口 | `handlers/epub_variant.py` | `GET/POST/DELETE /api/admin/book/<id>/epub-variant`，`@is_admin` |
| 下载与详情 | `handlers/book.py` | `?variant=current` 分派书库外产物；跳过下载配额；详情返回 `derivedDownload` |
| 启动挂载 | `main.py` | 注册 handler 路由，启动 TTL 清理线程 |
| 后台状态 | `BackgroundService` + `SERVICE_TYPE_EPUB_VARIANT` | 登记任务、真实阶段进度、完成/失败结果；顶栏显示书名、阶段、章节数、批注/漂流瓶/评论统计；`GET` 返回 `backgroundTask` |

### 未完成

- 链路 A 增强项：`span.mbk-rev` 标记、删书级联清理修订日志与备份、历史修订列表之外的备份浏览。
- 跨段落最多 20 片段、链接内引用位置优化、全局批注多脚注去重的完整边界。
- CFI 解析、`chapterIndex + position` 的完整回退链。
- 远程头像下载与 SSRF 防护；当前仅读取站内本地头像与请求体 `avatars` 路径覆盖。
- 方案 §3.5/§5/§7.2/§7.3/§10 的合并排队语义、阶段枚举与「无 DELETE」需由架构师同步到 v0.6（G2-15 的文档部分）。
- 测试专家验收。

## 关键实现决定

- `variantId = share-<sha1(book_id:fingerprint) 前10位>`，共 16 字符；不入库、不进入下载路径与 `book_hash`。
- OPF manifest href 按 OPF 目录生成相对路径（如 `../mybooks/social.json`），ZIP 内实际路径仍是 OPF 同级 `mybooks/`。
- 同一作者的判定优先使用 `readerId/authorId/author`，保留输入中合法的 `p-xxxx` 档案 ID。
- 目前只实现请求中 `avatars` 字节映射，不做网络下载与数据库读取。
- 派生 EPUB 不写 `revisions.json`，`settings.revisionMarkup=none`，与零建表/修订外置日志一致。

## 验证

```bash
python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py -q
# 11 passed
```

服务级用例使用 sqlite 内存库创建 `readers/book_reviews/reading_records`，验证评论与批注进入 `social.json`。下载用例直接调用 `BookDownload.parse_url_path`，验证 `variant=current` 返回产物路径且 `_charge_download` 不再扣配额。

真实书用例：`tests/library/海明威/老人与海 (10)/老人与海 - 海明威.epub`，成功生成包含 1 条内联批注、脚注、CSS、1 条漂流瓶、1 条评论的 EPUB，`zipfile.testzip()` 无错误。

## v0.7：管理端 UI 与书库内联写回（2026-12-16）

- 技术方案基线：`document/design/EPUB派生版本与批注服务技术方案.md` §15（15.1-15.9），不另写 02-tech-design，不跑 G1。
- 范围：文件处理菜单两个入口、合并批注（覆盖/追加、作者信息开关）、漂流瓶读写、`items.bottles` 缓存（NULL/`{}`/完整对象三态）。

### 进度

| 步骤 | 状态 | 说明 |
| --- | --- | --- |
| M5-1 引擎：剥离、嵌套渲染、ref 外层锚点、allow_existing_extension、manifest 去重 | 已完成 | 见下方 M5-1 明细，`pytest tests/test_epub_extension_builder.py` 13 passed |
| M5-2 漂流瓶写回：读 social.json、只替换 bottles、按 id 去重 | 已完成 | 既有扩展走最小改写，XHTML 零改动；无扩展走 builder，`test_epub_inplace_bottles.py` 6 passed |
| M5-3 `EpubInplaceService`：备份/覆盖/校验/回滚、items 缓存 | 已完成 | 继承 `EpubRevisionService`，新增 `_op_for/_log_extra/_build_stage/_after_apply` 钩子；`items.bottles` 三态 |
| M5-4 `handlers/epub_inplace.py` 四个接口 | 已完成 | sources / merge / bottles GET+POST，`main.py` 注册 `epub_inplace.routes()` |
| M5-5 前端两个主对话框 + 添加漂流瓶小对话框 + i18n | 已完成 | `EpubAnnotationMergeDialog` / `EpubBottleDialog` / `EpubBottleAddDialog`；三语言已补文案 |
| M5-6 测试三件套 | 已完成 | annotations 6 + bottles 6 + api 6（HTTP 套件依赖 calibre，本机不可跑） |

### 已确认的实现口径

- `items.bottles`：NULL 未提取 / `{}` 已提取但为空 / 完整对象带文件戳；`{}` 每次打开只查 ZIP 条目名，不解包。
- 漂流瓶去重按条目 `id`，仅本入口；派生链路仍按 `author`。
- 漂流瓶必须写作者档案（协议 §8.4 要求 `author`），不受批注作者信息开关影响。
- 合并落点为书库 EPUB 原地替换，复用 `EpubRevisionService` 的备份、覆盖、哈希校验、回滚与日志；日志新增 `op`、`summary`。

### 关键代码发现（实施依据）

- `EpubArchive.write` 先写原条目、再写 `additions` 且跳过已存在名字，所以覆盖已存在的 `mybooks/*` 必须走 `replacements`。
- `OpfDocument.add_item` 只按 item_id 去重，不按 href；若既有 manifest 用了别的 id，会重复登记，需要 href 去重。
- `XhtmlDocument.wrap_range` 遇到 `mbk-anno` 祖先直接跳过并记 `annotation.overlap`，是同位置批注丢失的原因。

### M5-1 明细（已完成）

| 文件 | 变更 |
| --- | --- |
| `epub_extension/models.py` | `BuildOptions` 新增 `allow_existing_extension`、`strip_existing_annotations`、`bottle_dedupe`；`BuildStats` 新增 `stripped` |
| `epub_extension/xhtml.py` | `MAX_ANNO_NEST=3`；`wrap_range` 支持 `allow_nested` 与深度判断；新增 `_annotation_depth`；`insert_ref` 插到最外层 `mbk-anno` 之后 |
| `epub_extension/annotations.py` | `render_chapter` 支持 `allow_nested`、同 id 去重；新增 `strip_chapter`（解包 span、删 ref 与脚注、移除 anno.css link） |
| `epub_extension/builder.py` | 允许既有 `mybooks/`（`allow_existing_extension`）；剥离模式遍历全部 spine 章节；渲染前剥离并统计 `stats.stripped`；解析传 `bottle_dedupe` |
| `epub_extension/package.py` | `register` 按 href 去重，避免重复登记；`write` 把已存在条目的 additions 转入 replacements |
| `epub_extension/parsers.py` | `parse(..., bottle_dedupe)`；按 id 去重时跳过 `addressConsent` 校验；`_register_author` 优先用 `author.id` 的 `p-` 档案 id，保证既有 social.json 往返后档案不漂移 |

### M5-2～M5-6 明细（已完成）

| 文件 | 变更 |
| --- | --- |
| `webserver/services/epub_revision_service.py` | `_apply_locked` 抽出 `_build_stage`、`_op_for`、`_log_extra`、`_after_apply` 四个可覆盖钩子；日志新增 `op`、`summary`；构建结果统一走 outcome 字典 |
| `webserver/services/epub_inplace_service.py` | 新增 `EpubInplaceService`：合并批注与漂流瓶写回；`items.bottles` 三态缓存（NULL/`{}`/带文件戳对象）；档案 id 由 reader/nickname 稳定派生；孤儿头像清理；审计 `epub_inplace.*` |
| `webserver/handlers/epub_inplace.py` | `GET/POST /api/admin/book/<id>/epub-annotations/*`、`GET/POST /api/admin/book/<id>/epub-bottles`；`inplace.disabled/no_target/busy/reader_invalid/no_annotations` |
| `webserver/main.py` | 注册 `epub_inplace` 模块与路由 |
| `webserver/models.py`、`services/async_service.py` | `Item.bottles TEXT` 可空列 + `ALTER TABLE items ADD COLUMN bottles TEXT` |
| `epub_extension/models.py`、`social_assembler.py`、`builder.py`、`package.py` | `keep_avatar_refs` 保留无字节头像引用；剥离模式清理未引用头像；`write` 同步移除被删条目的 manifest 注册 |
| `app/src/pages/book/_bookid.vue` | 文件处理菜单 `v-if="book.is_owner || canInlineEpub"`，owner 项包 `<template>`；新增两个入口 |
| `app/src/components/EpubAnnotationMergeDialog.vue` | 来源/模式/作者信息开关、进度与结果提示 |
| `app/src/components/EpubBottleDialog.vue`、`EpubBottleAddDialog.vue` | 瓶子列表 + 待写入队列 + 二级添加对话框（地址 consent、章节/引文、关联批注） |
| `app/locales/zh.json`、`zh-TW.json`、`en.json` | 新增 `book.epubMerge*`、`book.epubBottle*` 文案 |

### 下一步（新上下文从这里继续）

1. 交给架构师 G2 review（覆盖 `EpubInplaceService`、四个接口、三个前端组件）。
2. 在具备 calibre 依赖的环境执行 `tests/test_epub_inplace_api.py` 的 HTTP 用例。
3. UI 交付前补一次 impeccable 检查。


## 已知问题与偏离

- 技术方案 §9 仍写「漂流瓶 200」，与最新 G1 决策冲突；代码按最新决策不设条数上限、按作者替换。
- 尚未实现 R4 系列并发/回滚修正，因为对应服务与修订链路尚未开始。
- `OutputValidator` 目前只检查 manifest 注册与基本结构，未做 CSS 选择器白名单和全部需求容量断言。

## 下一步

1. 补任务取消/确认/放弃、超时、重启恢复与并发状态机，对照 R4-01/R4-02。
2. 补 `stale` 判定、审计与 BackgroundService。
3. 实现链路 A 原地修订、备份与回滚。
4. 交测试专家按真实 HTTP 管理接口执行验收，再交架构师 G2 review。

## 提交记录

- `c592accb6 feat(epub): add variant builder core`
- `4c36a6667 feat(epub): collect reading data and store variant outputs`
- `cdd503a4d feat(epub): expose variant generation and download`
- `25350996 fix(epub): tolerate mocked request arguments in download`
- `5abcccbda fix(epub): isolate background task database session`
- `9806cadf test(epub): add local variant smoke script`
- `9aad7325 test(epub): add self-contained variant sample runner`
- `d473b8e3 refactor(epub): split packaging and extend build contract`
- `2a224b0d fix(epub): enforce variant lifecycle, idempotency and http contract`
- `c9efbfc7 docs(epub): record G2 review fixes`
- `1174fdcd feat(epub): deliver in-place revision chain`
- `0f81b6f0 fix(epub): address G2 round 2 review findings`
- `bc21833b docs(epub): record G2 round 2 fixes`
- `475274fa fix(epub): anonymize notes and harden rollback verification`

## G2 第 1 轮修复（2026-12-15）

按 `03-arch-review.md` 第 5 轮 G2 结论逐项处理；只改代码与测试，未改需求文档与技术方案。

| 编号 | 处理 | 落点 |
| --- | --- | --- |
| G2-01 | 已修复：`create_task` 先读 `variant.json`，`succeeded` 且指纹一致返回 `hit=true` 与原 `downloadUrl`；先比 `sourceStamp`，不一致再算 `source_sha256` | `epub_variant_service.py` `create_task`/`_hit_state` |
| G2-02 | 已修复：清理器传活跃集合；删除先改名到 `.trash` 再删；启动回收 `.work/*`、`.trash/*`、无主 `.tmp`、非成功态无主产物 | `VariantStore.cleanup`/`boot_cleanup`/`_discard_path`、`VariantCleaner`、`install_cleaner` |
| G2-03 | 已修复：改为复数 `/epub-variants` + `/current` + confirm/discard/cancel；`GET` 无任务返回 404；删除方案外 `DELETE` | `handlers/epub_variant.py`、`main.py` |
| G2-04 | 已修复：`BuildResult.requires_confirm` 与未定位占比；产物停 `.tmp`、状态 `needs_confirm`；确认 `os.replace`、放弃删除 | `builder.py`、`epub_variant_service.py` `confirm`/`discard` |
| G2-05 | 已修复：`ThreadPoolExecutor(EPUB_VARIANT_MAX_CONCURRENT)`、任务超时、取消事件与安全点检查、取消后清理 | `EpubVariantService.executor`/`_check_control`/`cancel` |
| G2-06 | 已修复：派生下载缓存键追加 `"current"`、`Cache-Control: no-store`；登录用户走 `consume_quota=False` 保留下载统计，访客只做鉴权不扣次数 | `handlers/book.py` `parse_url_path`/`_charge_download` |
| G2-07 | 已修复：`derivedDownload` 固定返回 `status/label/size/sha256/sourceSha256/stale/createdAt/expiresAt/downloadUrl`，按原书 `(size, mtime)` 比对 `sourceStamp` | `EpubVariantService.derived_download`、`handlers/book.py` |
| G2-08 | 已修复：任务开始与阶段切换原子写 `variant.json`，补 `stage/params/sourceStamp/operatorId/durationMs/outputBytes/finishedAt`；启动残留 `running` 置 `failed` 并清临时文件 | `epub_variant_service.py` `_new_task`/`_report_progress`/`_execute`/`_fail`、`VariantStore.boot_cleanup` |
| G2-09 | 已修复：请求体只接受 `label/include/annotation/limits/avatars/bottles`，删除明文 profiles 入口；补 `include.profiles`、`annotation.readerIds/minLength`、`limits.maxProfiles`、`operatorId`；共享人数复用 `SYNC_SHARED_NOTES_MAX_USERS` | `epub_variant_service.normalized_request`/`_collect`、`epub_annotation_source.py` |
| G2-10 | 已修复：预检加密内容、固定版式、原书 500MB、产物 600MB、`EPUB_VARIANT_ENABLED` 总开关、错误码 `book.no_epub`、改写章节严格 XHTML 校验 | `builder.py` `_preflight_*`、`package.py`、`validation.py`、`settings.py` |
| G2-11 | 已修复：新增 `services/audit.py`，提交/命中/确认/放弃/取消/派生下载写 `mybooks.audit` JSON 行 | `services/audit.py`、`epub_variant_service.py`、`handlers/book.py` |
| G2-12 | 已修复：新增 `package.py` 承担 OPF 注册与打包；`build(ExtensionBuildInput)` 收敛入口；回写 `dcterms:modified`；`BuildResult` 补 `requires_confirm`/`report` | `epub_extension/package.py`、`models.py`、`builder.py` |
| G2-13 | 已交付最小闭环：`revisions.py` 规则解析/字面量与整词替换、`revision_builder.py` 预检/改写/`dcterms:modified`/结构自检、`epub_revision_service.py` 备份、Calibre 覆盖后哈希校验、回滚、日志、后台执行、按书互斥、超时与启动对账、`handlers/epub_revision.py` 四个接口 + 审计 | `epub_extension/revisions.py`、`revision_builder.py`、`services/epub_revision_service.py`、`handlers/epub_revision.py`、`main.py`、`settings.py`、`background_service.py` |
| G2-14 | 部分修复：`ParserSet.parse` 接受 JSON `str`/`bytes`；`MIN_ANCHOR_CHARS=4` 标 `weak_anchor`，多处命中标 `ambiguous`；未拆 `LocatorParser`/`RevisionParser` 独立类 | `parsers.py`、`locator.py`、`models.py` |
| G2-15 | 已关闭：架构师在 G2 第 2 轮把方案同步到 v0.6（合并排队、派生下载不占配额、阶段枚举、错误码、按书复用后台任务）；实现保持 `merged/queuePosition` 合并排队与现有阶段名 | 方案 v0.6、`epub_variant_service.py`、`background_service.py` |
| G2-16 | 部分修复：在现有两个测试文件补充 A19 命中、清理活跃保护、启动对账、needs_confirm 确认/放弃、下载统计不扣配额、固定版式/加密/JSON 文本/`dcterms:modified` 用例；其余 A 编号仍按现有文件归并 | `tests/test_epub_extension_builder.py`、`tests/test_epub_variant_service.py` |

### 验证（G2 修复后）

```bash
python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_epub_revision_service.py tests/test_guest_download_quota.py -q
# 52 passed
python3 -m pytest tests/test_epub_revision_service.py tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_guest_download_quota.py tests/test_lite_download_chunk.py tests/test_download_sign.py -q
# 58 passed
python3 webserver/test/epub_variants/run_sample.py
# 输出 sample-variant.epub：annotations=6 bottles=2 reviews=2 unlocated=1，ZIP 校验通过
```

链路 A 覆盖：字面量/整词替换命中统计、零命中拒绝、备份哈希、覆盖后哈希不一致回填、回滚恢复原始字节、启动对账 `not_applied`/`applied`、与派生任务互斥。

### 剩余风险

- 修订日志与备份的清理目前只在成功覆盖后按数量裁剪；删书级联仍未接入 `cascade_delete_book_data`。
- `EPUB_VARIANT_ENABLED` / `EPUB_REVISION_ENABLED` 默认关闭，部署后需显式开启才能使用管理接口与清理器。
- `needs_confirm` 等待确认期间后台任务停在 99%，`BackgroundService` 无独立「待确认」状态，只在 `progress_data.stage` 区分。
- `include.profiles=false` 与评论/漂流瓶互斥（返回 `params.profiles_required`），管理端需同时关闭这两项；批注与章末脚注已匿名。
- `span.mbk-rev` 目前只做文本级包裹；若后续在修订后的书上再叠加批注，需要保证「外层批注、内层修订」的嵌套顺序。

## G2 第 2 轮修复（R2，2026-12-15）

| 编号 | 处理 | 落点 |
| --- | --- | --- |
| R2-01 | 已修复：`include.profiles=false` 时产物不写 `profiles`、批注去掉 `author`，统计 `profiles=0`；评论/漂流瓶需要作者档案时返回 `params.profiles_required` | `social_assembler.py` `assemble`、`models.py` `BuildOptions.include_profiles`、`epub_variant_service.py` 选项接线 |
| R2-02 | 已修复：`source_modified` 从 Calibre `last_modified` 传入 `extension.json.book.sourceModified`；打包时把原 OPF `dcterms:modified` 原值写入 `mybooks:source-modified`（EPUB 3 用 `property`，EPUB 2 用 `name/content`） | `epub_variant_service.py` `prepare`/`_execute`、`builder.py`、`package.py` |
| R2-03 | 已修复：修订命中按规则 id 包 `span.mbk-rev mbk-rev--id-<ruleId>`，非命中文本保持原节点，命中统计不变 | `revisions.py` `RevisionApplier._replace_node` |
| R2-04 | 已修复：提交时先比 `sourceStamp`，一致复用 `variant.json.sourceSha256`，仅不一致才重算全书哈希 | `epub_variant_service.py` `prepare` |
| R2-05 | 已修复：取消运行中任务时一并清空 `pending`，合并进来的请求不会在取消后继续执行 | `epub_variant_service.py` `cancel` |
| R2-06 | 已修复：`discard` 结束对应 `BackgroundTask`（写 `variant.discarded` 失败态），不再停在 99% | `epub_variant_service.py` `discard` |
| R2-07 | 已修复：删除派生下载分支中从未读取的 `_download_cache` 写入 | `handlers/book.py` `parse_url_path` |
| R2-08 | 已修复：回滚覆盖后校验文件哈希与 `sourceSha256` 一致，不一致抛 `revision.verify_failed`，不写 `rolled_back` | `epub_revision_service.py` `_rollback_locked` |
| R2-09 | 已修复：规则条数上限下沉到 `EpubRevisionService.submit/apply`，脚本与内部调用同样受限 | `epub_revision_service.py` `_parse_rules` |
| R2-10 | 已修复：删除 `PackageWriter` 未使用的 `issues` 参数 | `package.py`、`builder.py` |
| R2-11 | 已修复：补取消清 pending、取消/超时安全点、discard 结束后台任务、执行器并发上限、规则条数上限用例 | `tests/test_epub_variant_service.py`、`tests/test_epub_revision_service.py` |
| R2-12 | 已修复：`derived_download` 在 `succeeded` 但产物文件缺失时返回空，详情与下载行为一致 | `epub_variant_service.py` `derived_download` |

### 验证（R2 修复后）

```bash
python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_epub_revision_service.py tests/test_guest_download_quota.py -q
# 59 passed
python3 webserver/test/epub_variants/run_sample.py
# 输出 sample-variant.epub：annotations=6 bottles=2 reviews=2 unlocated=1，ZIP 校验通过
```

新增用例：`test_include_profiles_false_hides_profiles_and_author`、`test_include_profiles_false_rejects_social_authors`、`test_output_writes_dcterms_modified`（含 `mybooks:source-modified`）、`test_cancel_clears_pending_and_marks_canceled`、`test_check_control_rejects_cancel_and_timeout`、`test_discard_finishes_background_task`、`test_executor_respects_concurrency_config`、`test_apply_rejects_too_many_rules`；修订用例断言 `mbk-rev--id-rv-0001/0002`。

## G2 第 3 轮修复（R3，2026-12-15）

| 编号 | 处理 | 落点 |
| --- | --- | --- |
| R3-01 | 已修复：`include.profiles=false` 时批注渲染器只收到空昵称映射，章末 `mbk-note` 只保留日期与留言，不再泄漏真实昵称；用例断言章节不含真实昵称且脚注文本仍在 | `builder.py` `profile_names`、`tests/test_epub_extension_builder.py` |
| R3-02 | 已补用例：`prepare` 从 Calibre `last_modified` 取 `sourceModified`，并在 `sourceStamp` 一致时复用记录哈希 | `tests/test_epub_variant_service.py` `test_prepare_passes_source_modified_and_reuses_stamp` |
| R3-03 | 已修复：`discard` 结束后台任务时带上 `bookId` 与标题，避免出现「《》派生版」 | `epub_variant_service.py` `discard` |
| R3-04 | 已修复：回滚后若无法解析产物路径或文件缺失，直接抛 `revision.verify_failed`，不再跳过校验写 `rolled_back` | `epub_revision_service.py` `_rollback_locked` |
| R3-05 | 已修复：执行器并发用例结束前 `shutdown`，避免测试间共享 1 worker 执行器 | `tests/test_epub_variant_service.py` |
| R3-06 | 已同步：方案 §3.5.1 写明 `include.profiles` 与评论/漂流瓶互斥、脚注匿名；本文件同步该语义 | 方案 v0.6、04-impl |

### 验证（R3 修复后）

```bash
python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_epub_revision_service.py tests/test_guest_download_quota.py -q
# 61 passed
python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_epub_revision_service.py tests/test_guest_download_quota.py tests/test_lite_download_chunk.py tests/test_download_sign.py -q
# 67 passed
python3 webserver/test/epub_variants/run_sample.py
# 输出 sample-variant.epub：annotations=6 bottles=2 reviews=2 unlocated=1，ZIP 校验通过
```

实测 `include.profiles=false` 产物：`social.profiles=[]`、批注无 `author`、章节不含真实昵称，脚注 meta 为 `2026-11-20`。

## G2 第 5 轮修复（2026-12-16）

按 `03-arch-review.md` 第 9 轮结论处理，基线提交 `96bb8cfd`。

| 编号 | 处理 | 落点 |
| --- | --- | --- |
| G2-17 | 已修复：新增 `_audit_apply`；成功写 `epub_inplace.annotation_merge` / `epub_inplace.bottle_write`（op、result、条数、跳过、丢弃、durationMs、resultSha256），失败在 `_fail_log` 补同名事件（error、durationMs） | `services/epub_revision_service.py:559-565`、`:333-351`；`services/epub_inplace_service.py:459-508` |
| G2-18 | 已修复：备份时记录 `sourceStamp`，覆盖前复检 `(size, mtime)`，不一致中止为 `revision.source_changed`；`_run_apply` / `_run_rollback` 在按书锁内执行；`bottles()` 提取前后各取一次戳，文件变化或同书任务运行中不写缓存 | `services/epub_revision_service.py:492-497`、`:528-535`、`:432-445`；`services/epub_inplace_service.py:245-266` |
| G2-19 | 已修复：builder 在剥离模式上报 `strip` 阶段；`STAGE_MAP` 增加 `strip`；`_progress` 把 stage/progress 节流写入修订日志，前端按 `log.stage` 文案 + 百分比进度条展示 | `epub_extension/builder.py:108-112`；`services/epub_revision_service.py:368-397`；`components/EpubAnnotationMergeDialog.vue:19-22`；`components/EpubBottleDialog.vue:22-26` |
| G2-20 | 已修复：批量上限常量化 `MAX_BOTTLE_BATCH`，超限记警告并在响应、`summary`、审计里回报 `dropped` | `services/epub_inplace_service.py:47-48`、`:669-680`、`:182-216` |
| G2-21 | 已修复：有 `social.json` 但缺 `extension.json` 时拒写 `bottle.file_invalid`；兜底元数据补 `generator` 与 `book.title` | `services/epub_inplace_service.py:325-331`、`:963-969` |
| G2-22 | 已修复：添加对话框增加头像预览与「写入我的头像」开关，条目带 `useAvatar`；服务端按昵称+开关派生档案，关闭时不再写 `avatar` | `components/EpubBottleAddDialog.vue:37-59`；`components/EpubBottleDialog.vue:123-135`；`services/epub_inplace_service.py:697-704` |
| G2-24 | 已修复：`epub.encrypted` / `epub.fixed_layout` / `epub.signed` 统一包装为 `inplace.unsupported(422)` | `services/epub_inplace_service.py:47`、`:95-99`、`:299-302`、`:356-361` |
| G2-25 | 已修复：`_after_apply` 对所有带 social 的写回刷新缓存（无瓶子写 `{}`）；新增 `_after_rollback` 回滚后按文件重建缓存 | `services/epub_inplace_service.py:466-490`；`services/epub_revision_service.py:623-629` |

### 新增用例

- `test_merge_records_stage_and_operation_audit`：stage=`done`、进度 100、审计含 op/条数/耗时，合并后缓存为 `{}`。
- `test_merge_aborts_when_source_changed_during_build`：构建期间原书被改 → `revision.source_changed`，文件未被覆盖。
- `test_bottles_cache_reset_after_rollback`：回滚钩子把缓存重置为 `{}`。
- `test_unsupported_layout_maps_to_inplace_error`：固定版式映射 `inplace.unsupported`。
- `test_bottle_batch_reports_dropped_entries`、`test_bottle_write_rejects_social_without_extension`、`test_bottle_profile_skips_avatar_when_disabled`。

### 已知偏离（G2-23，待架构师同步方案）

- GET `/epub-bottles` 契约额外返回 `annotations`、`chapters`，`items.bottles` 缓存对象同样多这两个键（用于关联批注下拉与投放位置下拉）；方案 §15.6.2 尚未记录，需架构师下一轮同步。

### 验证（修复后）

```bash
python3 -m pytest tests/test_epub_inplace_annotations.py tests/test_epub_inplace_bottles.py \
  tests/test_epub_extension_builder.py tests/test_epub_revision_service.py tests/test_epub_variant_service.py -q
# 59 passed
```

前端三个组件与 `_bookid.vue` 通过 `node --check`；`test_epub_inplace_api.py` 仍需具备 calibre 依赖的环境执行。

## G2 第 6 轮复核遗留（2026-12-16）

G2 门禁已通过；以下 1 项 P2、3 项 P3 登记为后续迭代，不阻塞测试与终验：

| 编号 | 级别 | 内容 |
| --- | --- | --- |
| G2-26 | P2 | `file_stamp` 的 mtime 为整数秒，覆盖前复检可追加 `sha256` 或 ns 精度 |
| G2-27 | P3 | `_refresh_bottles` 重复调用 `stat`，可缓存一次戳 |
| G2-28 | P3 | 失败路径写日志会丢失 `stage/progress` 字段 |
| G2-29 | P3 | 同昵称开关头像产生两个档案（`#noavatar` 派生 id），展示一致 |

## 2026-12-18 漂流瓶 guid / writerKey

- 范围：为 `Reader` 增加独立 `guid` 字段；漂流瓶写入时使用按书隔离的 `writerKey` 识别当前用户，同一用户重复写入替换旧瓶；无原始 `guid` 或 `reader_id` 写入 EPUB。
- 变更文件：
  - `webserver/models.py`：`Reader.guid` 列、`generate_guid()`、`ensure_guid()`、`save()` 懒补、启动迁移补齐 `readers.guid`。
  - `webserver/services/async_service.py`：旧库 `readers.guid` 列补齐。
  - `webserver/services/epub_inplace_service.py`：`bottle_writer_key(book_id, guid)`；`_reader_guid()` 懒生成并条件更新；`_bottle_entries()` 写入 `writerKey` 且同批同用户后者覆盖；`_merge_bottles()` 按 `writerKey` 替换旧瓶并清理同 writerKey 重复旧项。
  - `webserver/epub_extension/models.py`、`parsers.py`：`Bottle.writer_key` 解析与 `social.json` 序列化。
  - `document/design/EPUB扩展协议需求说明.md`：补充 `writerKey` 字段与替换/隐私规则。
  - `tests/test_epub_inplace_bottles.py`：guid 迁移、懒补、同用户替换、不同用户并存、无地址/批量等用例。
- 需求映射：`writerKey = sha256("epub-bottle|{book_id}|{guid}")[:16]`；同用户连续写入替换旧记录，不同用户及无 `writerKey` 历史瓶保留；不暴露原始 `guid`。
- 调试日志：`[READER] guid generated`、`[EPUB_INPLACE] reader guid backfilled`、`[EPUB_INPLACE] bottle entries prepared`、`[EPUB_INPLACE] merge bottles`。
- 验证：
  - `python3 -m pytest tests/test_epub_inplace_bottles.py tests/test_epub_extension_builder.py tests/test_epub_acceptance.py -q` → 48 passed。
  - `tests/test_epub_variant_service.py` 仅既有 `calibre_db` 用例失败；`tests/test_auth_login_permission.py` 4 个既有基线失败，均与本次改动无关。
- 已知偏离：未做 `_bottle_items` 下发 `writerKey`（前端展示不需要）；旧瓶无 `writerKey` 视为来源未知保留，不做迁移猜测。
