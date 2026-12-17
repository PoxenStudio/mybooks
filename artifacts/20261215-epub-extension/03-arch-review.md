# 评审记录：EPUB 扩展规范（架构评审）

- task-id：20261215-epub-extension
- 评审角色：架构师（当前会话模型 DeepSeek-V4.1-Flash，技能建议 V4 PRO；用户已指定继续）
- 被审产物：`document/design/EPUB扩展协议需求说明.md`（规范草案 v0.2）
- 参照代码：`webserver/models.py`、`webserver/services/reading_stats_service.py`、`webserver/services/sync_service.py`、`webserver/services/cfi_gen/`、`webserver/handlers/sync.py`、MyReader `app/src/services/transformers/sanitizer.ts`、`app/src/libs/bookContentTransform.ts`
- 日期：2026-12-15
- 轮次：架构评审第 1 轮 / 最多 3 轮
- 说明：本次评审对象是规范文档，不是 04 实现；按架构师对技术方案的前置评审执行。

## 结论

不通过

存在 1 项 P0：派生版本默认使用 `cloud-<id>-epub-<variant_id>`，与 MyBooks 现有 `book_hash` 解析契约直接冲突，会导致 book_id 识别、共享批注、阅读统计与进度全部失效；同时 `book_reading_stats` 的唯一键没有 variant 维度，「进度隔离」在当前数据模型上不成立。该问题决定派生版本的身份方案，必须先定案再进入实现。

另有 8 项 P1：EPUB 2 内联属性不合规、容量预算不闭合、地址隐私与撤回缺失、漂流瓶缺少审核限流、`position` 语义未定义、批注去重标识不稳定、修订导致批注丢失的策略不足、签名 EPUB 未处理。

## 阻塞项

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| A-1 | P0 | 集成契约 / 完整性缺失 | 规范默认派生版本使用 `cloud-<id>-epub-<variant_id>`，并声称「服务端仍按 `cloud-<id>` 前缀解析」。现有解析正则是 `^cloud-(\d+)-[a-zA-Z0-9]+$`，多一段 `-<variant_id>` 直接不匹配；`ReadingRecord.book_id` 会退化为负数占位值，`/api/sync` 的共享批注、阅读统计与书籍关联都找不到原书。同时 `book_reading_stats` 唯一键是 `(reader_id, book_id, format)`，没有 variant 维度，文档所说的「派生版本进度独立」无法落地 | 规范 §10.6:636、Q6:854；`webserver/models.py:882`、`webserver/services/reading_stats_service.py:42`、`webserver/models.py:823` | 二选一并写入规范：① 扩展 hash 语法，同步修改两处正则、统计表增加 `variant_id` 维度、唯一键与迁移，并补解析/统计/共享批注用例；② 保持 `cloud-<id>-epub`，variant 作为独立字段存入 sync config 与前端本地键，不进入 book_hash。同步关闭 Q6，更新 §10.6、A13/A20 |
| A-2 | P1 | 兼容性 / 完整性缺失 | 内联批注与修订使用 `data-mbk-anno`、`data-mbk-rev`、`data-mbk-from`。EPUB 2 内容文档是 XHTML 1.1，`data-*` 不在 DTD 内，严格校验器会报错；A15 却要求 EPUB 2「批注、漂流瓶都正常」。另外 `anno.css` 大量使用 CSS 变量，EPUB 2 阅读器不一定支持 | 规范 §7.1:247/256、§9:551、A15:837、§7.2:272-298 | 明确 EPUB 2 兼容档：用 `class` 中的 id token（如 `mbk-anno-id-an-0007`）或按片段 `id` 编码，保留 `data-*` 仅作 EPUB 3 增强；`anno.css` 增加无变量回退；或在规范中限定内联批注仅 EPUB 3，EPUB 2 降级为纯高亮/不写批注。补 strict 校验用例 |
| A-3 | P1 | 完整性缺失 / 容量 | 容量预算自相矛盾：`social.json` 上限 10MB，但允许 5000 条批注、单条留言 5000 字符，理论上限约 25MB，还未计 JSON 转义、昵称、时间等开销；头像允许 1000 个档案、单张 200KB，总量可达 200MB，没有总字节上限。MyReader 侧又按 10MB 截断 | 规范 §8.7:516-521、§10.5:628、§8.6:497-508、配置:780 | 给出闭合的字节预算公式，三选一：拆分为按章节的 `social-<n>.json` 并加索引；降低批注条数/留言长度；提高上限并同步 MyReader 解析上限。新增头像总大小上限（建议 10–20MB）与 EPUB 产物总大小上限；A21 增加实际文件大小与头像总量断言 |
| A-4 | P1 | 安全 / 隐私 | `bottles[].address` 必填且随公开 EPUB 分发，但规范只写了「用户主动填写、不做推断」，没有投瓶时的隐私提示、公开范围确认、撤回与已分发文件处理。地址是新增的 `book_bottles` 数据，`Reader` 表本身没有地址字段，属于新采集个人数据；导出后文件可被复制，文档也承认删除只影响后续版本 | 规范 §8.4:439、457-458、476、§14:813-816；`webserver/models.py:94-125`（Reader 无 address 字段） | 投瓶流程增加明确同意与公开提示；地址粒度建议只到城市级并允许「不公开地址」降级；导出任务增加隐私告知与审计；定义作者删除、管理员下架、过期版本清理与已分发文件的处理口径。若产品坚持必填，需要写明依据与风险接受人 |
| A-5 | P1 | 生命周期缺失 / 安全 | 漂流瓶只有投放、列表、作者删除三个接口，`book_bottles.status` 有 `hidden` 状态却没有管理端隐藏/恢复接口，也没有频率限制与内容审核。公开投放接口在登录后可无限写，配合导出会进入所有派生文件 | 规范 §12.7:743-747、`book_bottles` 表:755-766、§12.4:700 | 增加管理端 hidden/restore 接口与审计；按用户+书籍限流（如每分钟/每天次数）；校验留言长度、空白、重复内容、链接与敏感词策略；明确 hidden 不参与导出。若 v1 不做审核，删除 `hidden` 状态，避免死字段 |
| A-6 | P1 | 术语 / 完整性缺失 | 漂流瓶 `locator.position` 只写「章节内位置，0 到 1」，没有定义是文本偏移比例、滚动比例还是 CFI 等价物。没有 `quote` 只有 `position` 时，MyReader 无法稳定还原位置；不同排版、字号、简繁转换后结果会漂移 | 规范 §8.4:454、示例:376、§10.3:611 | 定义 `position` 为「章节纯文本累计长度归一化比例」，写明统计范围（是否含标题、脚注、空白）与计算算法；定位优先级固定为 `cfi` → `quote` → `chapterIndex + position` → 章节起点；补桌面对照用例 |
| A-7 | P1 | 完整性缺失 | 批注去重依赖 `noteId`，但 `noteId` 在规范里是可选的；批注 id 又建议 `an-<序号>`，每次导出可能变化。没有 `noteId` 时，MyReader 无法判断内联批注与 `/api/sync` 拉到的同一条笔记，重复高亮或重复卡片不可避免 | 规范 §8.3:417、§10.2:604、§12.3:695 | 源自 `reading_records` 的批注必须写 `noteId`；`id` 由 `noteId` 稳定推导（如 `an-<hash>`），不用序号；无 `noteId` 的批注标记为独立内容，不参与去重。补「同名笔记 + 扩展批注」去重用例 |
| A-8 | P1 | 完整性缺失 | 规范固定「先修订、后批注」，批注用修订后的文本重定位；找不到就跳过。对全书术语替换场景，大量批注可能因为引文被替换而静默消失，只在报告里计数，没有产品级处置策略 | 规范 §7.4:319-322、§12.3:691 | 定义重叠处理：批注引文被替换时，映射到替换后的文本并保留批注；无法映射时保留为「未定位批注」条目（带原始 quote 与章节）供 MyReader 列表展示；导出报告给出丢失数量，超过阈值时阻止生成或要求管理员确认 |
| A-9 | P1 | 兼容性 / 安全 | 预检没有处理 `META-INF/signatures.xml`。重打包会修改 OPF 与正文，原签名必然失效；产物却可能保留签名文件，形成「有签名但校验失败」的 EPUB | 规范 §12.2:675-685（预检无签名项）、§12.6:704-706 | 预检识别 `META-INF/signatures.xml`：默认拒绝并返回 `epub.signed`，或明确剥离签名并在报告中告知；补一条验收用例 |

## 非阻塞建议

| 编号 | 严重度 | 类别 | 建议 | 依据 |
| --- | --- | --- | --- | --- |
| S-1 | P2 | 抽象不足 / 双源 | 正文类名与 `annotations[].style/color` 重复表达同一事实，规范又规定「正文优先」。建议元数据不再写 color/style，或生产侧校验不一致直接失败，避免两套值长期漂移 | 规范 §7.1:247、§8.3:414-415 |
| S-2 | P2 | 术语 | `extension.json` 的 `book.hash` 示例是 `cloud-8502-epub`，而派生版本又用独立 hash，读者无法判断这是原书 hash 还是产物 hash。建议改名 `sourceHash`，并补 `variantHash` 的明确归属 | 规范 §6:195、§10.6:636 |
| S-3 | P2 | 性能 | `social.json` 单文件承载全部批注、漂流瓶、评论与档案，5000 条批注时移动端一次解析压力大。建议按章节拆分为 `social/index.json` + `social/section-<n>.json`，或在 `extension.json` 提供分区索引，MyReader 惰性加载 | 规范 §4:99-103、§8.1:331-333、§10.5:628 |
| S-4 | P2 | 兼容性 | 新增 `mybooks/` 目录没有处理与原书已有路径冲突的情况。预检应检查 `mybooks/`、`mybooks/avatars/` 是否已存在；存在时拒绝或改用 `mybooks-ext/`，避免覆盖原书资源 | 规范 §4:93-104、§5:164-166 |
| S-5 | P2 | 兼容性 | `anno.css` 依赖 CSS 变量与 `text-decoration-thickness`，EPUB 2 阅读器支持不一致。建议在色值前写一份无变量 fallback，并避免 `wavy` 作为唯一可识别样式 | 规范 §7.2:272-298 |
| S-6 | P2 | 接口完整性 | `GET /api/book/<id>` 只写「增加 `epubVariants[]`」，没有定义每项字段、是否分页、游客是否可见、与 `files[]` 的关系。建议固定 DTO：`variantId/label/size/sha256/sourceSha256/createdAt/downloadUrl`，并与 §10.6 的本地标识方案对齐 | 规范 §12.7:737、§10.6:634-638 |
| S-7 | P2 | 数据模型 | `book_bottles` 只有字段清单，没有索引与约束。建议加 `(book_id, status, create_time)` 索引、`(reader_id, book_id, create_time)` 限流查询索引，并明确 `reader_id` 外键与删除策略 | 规范 §12.7:755-766 |
| S-8 | P2 | 并发 / 可运维 | 只做了「同一本书单任务」，没有全局并发上限。批量生成 10 本书会同时解包、改 XHTML、Pillow 重编码头像，CPU/IO 可能打满。建议增加全局 worker 数与队列上限，任务超时可取消 | 规范 §12.7:711、§12.1:658-669 |
| S-9 | P2 | 版本一致性 | `extension.json`、`social.json`、`revisions.json` 各自有 `version`，没有规定三者关系。建议规定 social/revisions 的版本不得高于 extension，且 MyReader 以 extension 为主版本做兼容判断 | 规范 §6:190、§8.1:340、§9:553 |
| S-10 | P2 | 产品行为 | 规范在派生版本下改为 `own=1`、不拉他人共享批注；这会让用户在派生版本里看不到「最新」的他人的批注，只能看导出快照。建议在版本说明里明确「快照」语义，并在 UI 提示，避免用户误以为是实时共读 | 规范 §10.2:605-606 |

## 已核对通过项

- 文件布局、OPF `prefix` 与 `meta` 声明、EPUB 2 legacy meta、ZIP 条目与 manifest 注册要求完整，能支撑独立解析（§5:118-170）。
- 内联批注只包裹原文、不改文字，规定了片段上限、行内标签拆分、禁止区域与降级行为，方向正确（§7:239-329）。
- `social.json` 对作者档案、批注元数据、漂流瓶、评论的字段划分清楚，头像内嵌、禁止外链、按哈希去重符合离线分发目标（§8:331-524）。
- 漂流瓶「头像 + 昵称 + 地址 + 留言」四项映射明确，地址按瓶快照保存，符合本轮产品要求（§8.4:433-476）。
- 生产流程顺序、预检主要分支、原子落盘、确定性打包、自检项覆盖主链路（§12:654-724）。
- MyReader 侧发现、批注渲染、漂流瓶图标、评论面板、清洗保留属性、无远程请求的降级要求明确（§10:582-638）。
- 安全基线覆盖 ZIP 炸弹、路径穿越、XXE、纯文本转义、头像格式限制（§14:809-817）。
- 验收用例覆盖主流程、EPUB 2、旧客户端、其他阅读器、模糊定位与容量上限（§15:819-843）。

## 复核记录

- 第 1 轮：不通过。A-1 为派生版本身份与现有 `book_hash` 契约冲突；P1 集中在 EPUB 2 合规、容量预算、隐私同意、漂流瓶治理、定位语义、去重稳定性、批注丢失策略与签名处理。
- 建议修复顺序：A-1（先定 hash/统计方案）→ A-2、A-6、A-7（直接影响实现与验收）→ A-3、A-4、A-5（容量与治理）→ A-8、A-9 → P2。
- 修复后需重新提交规范文档，进行第 2 轮架构评审；本轮未修改任何代码。

## 后续修订（2026-12-15）

- 规范 §7 已重写：批注 id 改用 `mbk-anno--id-*` 类名承载，移除 `data-*`；有留言时增加章末脚注 `mbk-note`，并补充 MyReader 渲染现状、完整内容矩阵与跨阅读器 CSS。
- 由于 §7 重写，本记录中 §7 相关行号已变化；复核时以最新文件为准。

## 修复对照（第 1 轮后，待第 2 轮复核）

| 编号 | 处理方式 | 落点 | 状态 |
| --- | --- | --- | --- |
| A-1 | 采用扩展 hash `cloud-<id>-<format>-<variantId>`；写明解析正则、两处解析函数同步、`BookReadingStats.variant_id` 与唯一键 `(reader_id, book_id, format, variant_id)`、迁移与测试要求；Q6 关闭 | §10.6、§10.7、§6 约束、§16 Q6 | 待复核 |
| A-2 | 正文改用 `mbk-anno--id-*` 类名承载 id，移除 `data-*`；EPUB 2 用 `div` 笔记块、不写 `epub:type`/`role`；`anno.css` 改显式色值、无 CSS 变量、保留浅色回退 | §7.2、§7.4、A15、A26 | 待复核 |
| A-3 | 容量改为 `social.json` 24MB、2000 条批注、单条 3000 字符、头像总量 15MB；补字节预算、产物总大小 600MB、配置项与 A21/A38 断言 | §8.7、§12.6、§12.7、A21、A38、§17.2 | 待复核 |
| A-4 | 地址必填需 `address_consent = 1` 且 `address_consent_at` 非空；投瓶界面强制提示，导出过滤未同意数据；补删除/隐藏/已分发文件口径与风险接受说明 | §8.4、§12.4、§14、A6、A32 | 待复核 |
| A-5 | 新增管理员 `PATCH` 隐藏/恢复接口、审计、`hidden` 不导出；限流默认每分钟 3 次、每天 20 次、单书 200 条；补索引与 `reader_id` 关联策略 | §12.7、§8.4、A33 | 待复核 |
| A-6 | `position` 定义为章节纯文本累计字符比例，写明统计范围、计算方式与定位优先级 `cfi` → `quote` → `chapterIndex + position` → 章节起点 | §8.4、A37 | 待复核 |
| A-7 | 来源为笔记的批注强制写 `noteId`；`id` 由 `noteId` 哈希稳定推导，示例改为 `an-4d8979dd7979`；无 `noteId` 的手工条目单独处理 | §8.3、§8.1、§12.3、A29 | 待复核 |
| A-8 | 引文无法映射时写 `unlocated=true` 与 `locator`，不写内联 span；MyReader 增加「未定位批注」列表；未定位占比超过阈值时需管理员确认 | §7.7、§8.3、§10.2、§12.3、§12.6、A11、A12、A30、A31 | 待复核 |
| A-9 | 预检识别 `META-INF/signatures.xml`：默认拒绝 `epub.signed`，`EPUB_VARIANT_STRIP_SIGNATURE = true` 时剥离并在报告说明 | §12.2、§12.7、§17.2、A34 | 待复核 |
| S-1 | 统一为正文类名决定样式与预设色，元数据只提供留言、作者与自定义色原值，并要求生产侧校验一致 | §7.5、§8.3 | 待复核 |
| S-2 | `book.hash` 改名 `book.sourceHash`，新增 `variant.hash` 并固定为 `cloud-<id>-<format>-<variantId>` | §6、§10.7 | 待复核 |
| S-3 | v1 保留单文件，写明 24MB 上限与后续按章节拆分的迁移条件 | §8.7 | 已定 |
| S-4 | 预检新增 `mybooks/` 路径冲突检查，返回 `epub.path_conflict` | §12.2、§17.1、A35 | 待复核 |
| S-5 | `anno.css` 去掉 CSS 变量，使用显式色值与浅色回退，并说明可拆分为 `anno.css`/`anno3.css` | §7.4 | 待复核 |
| S-6 | 固定 `epubVariants[]` DTO 字段、登录可见性与 `downloadUrl` 规则 | §12.7 | 待复核 |
| S-7 | 补 `book_bottles` 索引、状态约束、`reader_id` 关联与导出跳过策略 | §12.7 | 待复核 |
| S-8 | 新增全局并发上限 `EPUB_VARIANT_MAX_CONCURRENT`、取消与超时清理 | §12.7 | 待复核 |
| S-9 | 规定 `social.json`/`revisions.json` 版本不得高于 `extension.json`，MyReader 以 extension 主版本判断 | §11 | 待复核 |
| S-10 | 明确派生批注为导出快照，界面必须标注「快照」 | §10.6 | 待复核 |

## 第 2 轮：技术方案评审（`document/design/EPUB派生版本与批注服务技术方案.md` v0.1）

- 被审产物：`document/design/EPUB派生版本与批注服务技术方案.md`（v0.1，2026-12-15）
- 需求基线：`document/design/EPUB扩展协议需求说明.md` v0.2
- 参照代码：`webserver/handlers/book.py`、`webserver/handlers/base.py`、`webserver/models.py`、`webserver/services/reading_stats_service.py`、`webserver/services/sync_service.py`、`webserver/services/book_review_service.py`、`webserver/services/async_service.py`、`webserver/services/koreader_service.py`、`webserver/toolbox/epub_merge_lib.py`、`requirements.txt`
- 评审角色：架构师（当前会话 DeepSeek-V4.1-Flash，技能建议 V4 PRO；沿用第 1 轮用户指定继续）
- 轮次：第 2 轮 / 最多 3 轮
- 说明：本轮只审技术方案，未审实现（尚无 04-impl.md 与代码）。

### 结论

不通过

2 项 P0：派生版本下载路径与现有 `BookDownload` 同路径，按方案注册会接管全部原书下载并错误复用下载缓存/配额；A19「相同输入命中已有产物」在随机 `variant_id` 与含 `taskId` 的产物下无法成立，映射表也无对应用例。两项分别涉及既有契约与验收用例，必须先定案。

P1 集中在统计改造清单不完整、正则重复依据错误、`verifying` 确认与取消接口缺失、A11/A37 定位设计缺失、迁移 PRAGMA 用法错误、漂流瓶治理与头像 SSRF 无落点。

### 阻塞项

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| R2-01 | P0 | 集成契约 / 破坏既有功能 | 方案让 `handlers/epub_variant.py` 注册 `/api/book/<id>.epub?variant=` 并「放在 `(r"/api/book/([0-9]+\..+)")` 之前」。路由正则不看 query，`/api/book/8502.epub`（不带 variant）会先命中新 handler，原书下载、游客下载、分享链接下载、下载签名全部被接管。即使把分支放进 `BookDownload`，现有缓存 key 是 `(uid,bid,fmt,is_opds)`、配额按 `(bid,fmt)` 扣，派生下载会命中原书缓存返回错误文件并共用配额 | 方案 §2.1:104、§3.5:564/571；`webserver/handlers/book.py:5211`、`2581`、`2668-2723`；`webserver/handlers/base.py:168`；需求 §10.6:869 | 收敛到 `BookDownload.parse_url_path` 内按 `variant` 参数分派：无 variant 走原逻辑（行为零变化），有 variant 走 `EpubVariantService` 取路径；`_download_cache` key 与 `_charge_download` 维度显式加 variant；补「原书 epub 下载在功能开启前后行为一致」与「派生/原书缓存互不串」两个用例 |
| R2-02 | P0 | 完整性缺失 / 关键 AC 无落点 | A19 要求「相同参数与数据快照重复提交 → 命中已有产物，返回同一 `variantId` 与哈希」。方案每次创建都随机生成 `share-YYYYMMDD-<6位随机>`，而产物内含 `extension.json` 的 `variant.id` 与 `generator.taskId`，确定性打包也只能保证同一份输入内容一致，两次创建的产物必然不同；§7.2 还规定同 `variant_id` 已存在时返回 `variant.exists` 而非命中。映射表把 A19 归到 `test_epub_extension_limits.py`（容量用例），无任何设计条目 | 方案 §7.2:778、§12.2:971；需求 A19:1149、§12.7:1014 | 二选一并写入方案：① 增加输入指纹（`source_sha256` + 规范化 payload + 合并后选项，排除 `taskId`），任务创建前查指纹命中则返回已有成功版本；② 明确 v1 不做幂等，请领域专家修改 A19 与映射表 |
| R2-03 | P1 | 抽象不足 / 依据错误 | §4.4 以「`models.py` 与 `reading_stats_service.py` 不能互相 import」为由在两处重复维护同一正则，并要求「新增单测锁定解析结果一致」。实际 `reading_stats_service.py` 已 import `models`，被禁止的只是反向依赖 | 方案 §4.4:687；`webserver/models.py:882`；`webserver/services/reading_stats_service.py:22`、`42` | 正则与解析函数只保留在 `models.py`，`reading_stats_service` 直接 import 复用；删掉「两份正则 + 一致性单测」的方案 |
| R2-04 | P1 | 完整性缺失 / 统计隔离 | 统计改造清单不完整且函数名有误：① 内存写缓冲 `BookFormatStatsBuffer._states` 的键是 `(reader_id, book_id, fmt)`，`flush()` 按三元组解包并回填，不加 variant 会把派生阅读记到原书；② `ReadingStatsService.heartbeat/on_explicit` 入参、`sync_service` 只有 `book_hash` 解析出 `fmt` 后调 heartbeat，第三段 variant 无处透传；③ 方案写的 `get_book_reading_stats` 不存在，实际是 `get_book_format_stats`（详情页按格式返回，派生版本会让同一格式出现两行）；④ `update_book_format_stats`、`book.py` 的 `heartbeat` 调用点未列；⑤ `koreader_service` 用 `func.sum(total_seconds)` 按书聚合，派生行会重复计数 | 方案 §4.3:669-673；`reading_stats_service.py:568`、`573`、`594`、`624`、`633`、`717-726`、`729`；`sync_service.py:436-450`；`handlers/book.py:4073`；`koreader_service.py:261`、`576` | 按真实函数逐个列改造点：缓冲键与解包改四元组、heartbeat 增加 `variant_id` 默认 `""`、sync 解析第三段并透传、`get_book_format_stats` 默认过滤 `variant_id == ""`、`func.sum` 聚合加 variant 过滤；补「原书与派生同时阅读后统计不串、详情不重复」用例 |
| R2-05 | P1 | 需求冲突 / 方案内外矛盾 | §8 写「下载派生版本…不允许访客」，需求写「鉴权与配额与普通下载一致」（分享访客有授权即可下载）；同一份方案里 §8 写「头像不接受 SVG/GIF/远程 URL」，§6 与 §1.1 又写 `requests` 下载远程头像 | 方案 §8:847、§8:858、§6:732、§1.1:18；需求 §10.6:869 | 下载权限按需求口径改为复用 `BookAccessService` 的既有判定（含访客授权与配额）；头像规则二选一并统一全文与上游章节 |
| R2-06 | P1 | 安全 | 头像 URL 来自同步载荷：共享笔记由服务端拼 `author.avatar`（gravatar 或站点地址），但本人笔记 payload 由客户端提交，可写入任意 URL。方案只限制超时/大小/格式，没有 SSRF 防护 | 方案 §6:732、§12.5（需求 §12.5:989-993）；`webserver/services/sync_service.py:242-269` | 下载前校验协议仅 http/https、解析后拒绝私网/回环/链路本地地址、禁止跨域重定向，或仅接受站内头像相对路径；补私网地址被拒的用例 |
| R2-07 | P1 | 生命周期缺失 | 「未定位占比超阈值 → 任务停在 `verifying` 等管理员确认」没有对应状态（`status` 枚举无 `needs_confirm`），没有确认/放弃接口，没有等待超时与清理；§3.3 又凭空返回 `needs_confirm` 结果值 | 方案 §3.3:504、§4.1:629、§7.1:773；需求 §12.6:1004 | 定义 `needs_confirm` 状态、确认与放弃接口（或复用 cancel + 重跑）、等待超时后的处置，并补状态流转用例 |
| R2-08 | P1 | 接口缺失 | 需求要求「任务支持取消与超时」，方案只有 `threading.Event` 取消语义，没有取消 API；删除版本也未定义「运行中先取消还是拒绝」 | 方案 §7.3:797、§3.5:558-563；需求 §12.7:1010 | 增加取消接口与状态码，明确运行中删除版本的处置（建议先取消再删），`failed/canceled` 重跑路径同时写明 |
| R2-09 | P1 | 完整性缺失 / AC A11 | 「先修订、后批注，按引文在修订后文本定位」无法满足 A11「能映射到替换后文本时保留批注并重定位」：被替换的引文在修订后文本里已不存在，只能落 `unlocated`。方案未设计任何原文→新文映射 | 方案 §3.2.1:452-458、§1.1:18；需求 §12.3:975、A11:1141 | 修订阶段记录每条规则的命中位置与长度变化，生成原文本偏移→新文本偏移映射；批注定位先查映射、再查引文，均失败才 `unlocated`；补 A11 用例 |
| R2-10 | P1 | 完整性缺失 / AC A37 | 漂流瓶只带 `chapterIndex + position` 时的反向解析没有算法与口径：`TextLocator` 只定义正向 `position(chapter, range) -> float`，没有 `position → TextRange`；需求写明的「无法唯一定位回退章节起点」也没有落点 | 方案 §2.2:194、§3.2.3:478；需求 §8.4:668-674、A37:1167 | 增加 `resolve_by_position(chapter, ratio)`，写明文本计数口径（含标题、排除 `script/style` 与 `mbk-note`、空白折叠），并定义回退与报告字段 |
| R2-11 | P1 | 迁移可执行性 | §4.5 第 4 步把 `PRAGMA foreign_keys=OFF` 放进 `async_service.setup()` 的事务里：SQLite 在事务内设置该 pragma 为 no-op，实际会在带外键的表重建时触发约束错误或静默跳过。重建 DDL 也没写 `reader_id` 外键与两个索引的具体语句，未复用现有 `upgrade_step` 机制 | 方案 §4.5:697；`webserver/services/async_service.py:110-126` | 在开启事务前用独立连接关闭 FK，或改用 `ALTER TABLE ADD COLUMN` + 唯一索引重建的免重建路径；给出完整 DDL、幂等判断与失败回滚，套用 `upgrade_step("db_book_reading_stats")` |
| R2-12 | P1 | 治理落点缺失 | §8/§10 写了「敏感词校验」「写审计日志」，但仓库没有敏感词模块，也没有审计表或审计日志通道；限流只给配置值，`Index(reader_id, status)` 支撑不了「每分钟/每天」时间窗查询，重复内容判定口径也未写 | 方案 §8:848、§10:884、§4.2:654；需求 §12.7:1032、§14:1121-1124 | 明确敏感词来源（配置项/词表）、审计落地（新表或统一 logger + 保留期）、限流实现（按时间窗计数 + `(reader_id, create_time)` 索引）与重复内容判定；纳入 §11 任务拆分 |
| R2-13 | P1 | 需求偏离未说明 | ZIP 条目上限：需求要求 20000，方案写「沿用 `epub_merge_lib` 的 5000 条」，未标为偏离；压缩比 100:1 的判定口径（按单条目还是全包）也未写 | 方案 §9:864；需求 §12.2:955-956；`webserver/toolbox/epub_merge_lib.py:43` | 二选一：按需求实现 20000 并说明内存代价，或标注为有意偏离并请领域专家确认；补压缩比判定口径 |
| R2-14 | P1 | 数据契约错误 | 方案写「`author` 直接作为 profile id；缺失时使用匿名档案」，但现有共享笔记的 `author` 是对象 `{nickname, avatar}`，直接被当 id 会导致解析失败或档案错乱；档案 id 规则 `p-<序号>` 与「author 即 id」两套规则并存，未定义去重键 | 方案 §3.2.1:446、§3.2.3:476；`webserver/services/sync_service.py:242-246`；需求 §8.2:606-614 | 明确 `author` 三种形态（对象/空/字符串 id）与归一化规则；档案去重键用可用信息拼哈希（有稳定 id 用 id，否则昵称+头像哈希），并写进 ProfileParser 规则 |

### 非阻塞建议

| 编号 | 严重度 | 类别 | 建议 | 依据 |
| --- | --- | --- | --- | --- |
| T-1 | P2 | 过度设计 | `BookReviewService.list_for_export` 无需新增：`list_for_book(db, book_id, None, limit)` 已只返回 approved 并给出总数，直接复用 | 方案 §6:735；`webserver/services/book_review_service.py:117-133` |
| T-2 | P2 | 事实错误 | §6 依赖表写 `book_data_cascade`，仓库没有该模块，级联删除实际是 `BaseHandler.cascade_delete_book_data` | 方案 §6:738；`webserver/handlers/base.py:1505` |
| T-3 | P2 | 完整性 | 档案上限 1000 无对应配置项；A21 要求「超出时降低头像质量」，方案只有截断/省略，没有降质量路径 | 方案 §9:866、§6.1:743-762；需求 A21:1151 |
| T-4 | P2 | 性能 | `expired` 由详情接口实时比对原书 SHA-256，500MB 书每次详情都要全量读盘。建议用 `size + mtime` 快速判定，或落库缓存原书指纹、只在下载时校验 | 方案 §8:851、§7.1:774 |
| T-5 | P2 | 完整性 | `source.changed` 出现在 §7.1 但未进 §3.6 错误码表；`report_json` 无大小上限，2000 条 issue 会撑大行记录 | 方案 §7.1:774、§3.6:577-599 |
| T-6 | P2 | 完整性 | 需求 §12.6 的 `dcterms:modified` 更新与 `mybooks:source-modified` 回写、JSON 键序稳定/无 BOM 未写进 DS-7 | 需求 §12.6:1000-1001；方案 DS-7:345 |
| T-7 | P2 | 完整性 | `social.json` 字段契约未说明以需求 §8 为准；漂流瓶 `quote.prefix/suffix` 的 32 字符上限未进 `LocatorParser` | 方案 §3.2.3:478；需求 §8.4:663 |
| T-8 | P2 | 一致性 | 导出共享批注是否沿用 `SYNC_SHARED_NOTES_MAX_USERS`（默认 20 人）未定，会与阅读器内看到的共享范围不一致 | `webserver/services/sync_service.py:223`；方案 §3.1（需求 §13:1107） |
| T-9 | P2 | 生命周期 | `EPUB_VARIANT_KEEP_PER_BOOK` 的清理触发时机（成功落盘后/定时）未写；重启把全部非终态标 `failed` 会连排队任务一起丢弃，建议 `pending` 保留可重跑 | 方案 §4.6:712、§5:719、§7.4:839 |
| T-10 | P2 | 可运维 | 调度线程的启动挂载点（`main.py` 或 `AsyncService.start_service`）未写；`BookTaskQueue` 停服时如何优雅结束未定义 | 方案 §2.3:303-314；`webserver/services/async_service.py:332` |

### 已核对通过项

- 「纯引擎 + 适配服务」分层与 `epub_merge_lib` 的独立库模式一致，引擎可脱离 DB/Calibre/Tornado 单测，边界清晰（§1.2-1.3）。
- 派生文件放 `EPUB_VARIANT_DIR`、不进 Calibre `formats`，与 Calibre 同格式覆盖的实际行为一致，方案结论成立（§1.3、§4.6）。
- 任务状态枚举与需求 §12.7 完全一致；「多书并行、单书串行、每书最多一个运行 + 一个排队」的合并规则与 A39-A41 对得上（§7.2-7.3）。
- 存储布局「`.tmp` → 自检 → `os.replace`」、`mimetype` STORED 首条、按原顺序写回，符合需求 §12.6。
- 容量数值与需求 §8.7 一致（2000 批注 / 200 瓶 / 50 评论 / 24MB / 15MB / 600MB），配置项命名与默认值可对上（§6.1）。
- 错误码表在需求 §17.1 基础上补齐了 `variant.*`、`bottle.*` 的 HTTP 映射，覆盖面基本完整（§3.6）。
- 测试组织与现有 `tests/` pytest 约定一致，`tests/test_epub_merge_core.py` 的 `sys.path` 独立模式可复用（§11.0）。

### 复核记录（第 2 轮）

- 第 2 轮：不通过。2 项 P0 为下载路由/缓存冲突与 A19 幂等缺口；P1 覆盖统计改造清单、正则重复、确认与取消生命周期、A11/A37 定位、迁移 PRAGMA、漂流瓶治理、头像 SSRF、条目上限偏离、`author` 契约。
- 建议修复顺序：R2-01、R2-02（先定契约）→ R2-03、R2-04、R2-14（数据与统计落点）→ R2-09、R2-10（定位算法）→ R2-07、R2-08、R2-11（生命周期与迁移）→ R2-05、R2-06、R2-12、R2-13 → P2。
- 本轮只审方案，未修改任何代码与需求文档；方案修订后进入第 3 轮复核。

### 修复对照（第 2 轮后，待第 3 轮复核）

方案已升到 v0.2，落点如下：

| 编号 | 处理方式 | 落点 | 状态 |
| --- | --- | --- | --- |
| R2-01 | 下载不新增路由，改为 `BookDownload.parse_url_path` 内按 `variant` 分派；缓存键 `(uid,bid,fmt,variant,is_opds)`、配额 `(bid,fmt,variant)`；补「不带 variant 行为不变」退出标准 | §1.3、§2.1、§3.5、§11 M3 | 待复核 |
| R2-02 | 新增 `input_fingerprint`（`source_sha256` + 归一化 payload + 选项，排除 `taskId`/`label`/`created_by`），命中成功版本直接返回；`TaskDecision.hit`；映射表把 A19 改到 service 测试 | §1.3、§3.4、§4.1、§7.2、§12.2 | 待复核 |
| R2-03 | 正则与解析单源放 `models.parse_cloud_hash`，`reading_stats_service` 保留函数名做薄封装；删除「两份正则 + 一致性单测」 | §4.4 | 待复核 |
| R2-04 | 统计改造改为按真实函数列表：缓冲四元组键、`heartbeat`/`on_explicit`/`report_duration` 入参、`apply_book_format_update`、`update_book_format_stats`、`get_book_format_stats`、`koreader_service` 的 `func.sum`、`sync_service` 与 `book.py` 透传 | §4.3、§11 M3-5 | 待复核 |
| R2-05 | 下载鉴权改为与普通下载一致（含分享访客）；头像规则统一为「站内本地优先 + 远程下载 + 格式限制」 | §8、§6、§1.1 | 待复核 |
| R2-06 | 头像下载增加协议、私网/回环/链路本地、跨 host 重定向、魔数校验 | §8、§2.1、§6、§13 Q3 | 待复核 |
| R2-07 | 新增 `needs_confirm` 状态、`confirm`/`discard` 接口、等待超时配置与自动放弃 | §3.5、§4.1、§5、§7.1、§7.4、§6.1 | 待复核 |
| R2-08 | 新增 `cancel` 接口、运行中删除先取消、终态返回 `task.not_cancelable` | §3.5、§3.6、§5、§7.3 | 待复核 |
| R2-09 | `RevisionApplier` 产出 `offset_map`，批注定位先查修订映射；失败才 unlocated，报告 `revised_overlap` | §2.2、§3.2.1、§3.2.4、§7.1 | 待复核 |
| R2-10 | `TextLocator` 增加 `resolve_by_position`，定义文本计数口径与章节起点回退 | §2.2、§3.2.3、§12.2 | 待复核 |
| R2-11 | 迁移改为 `upgrade_step` + 完整 DDL；说明事务内 `foreign_keys` 为 no-op、无需关 FK；补 `foreign_key_check` | §4.5、§2.1 | 待复核 |
| R2-12 | 审计落点为 `audit.log_event` → `mybooks.audit`；敏感词走 `BOTTLE_SENSITIVE_WORDS`；限流按时间窗查询并新增 `(reader_id, create_time)` 索引；重复内容比对口径 | §2.1、§4.2、§6、§6.1、§8、§10 | 待复核 |
| R2-13 | 条目上限按需求 20000（新增配置），解压比 100:1、单条目 64MB 写明口径 | §6.1、§9 | 待复核 |
| R2-14 | `author` 兼容对象/空/字符串三种形态，档案去重键按 id → 昵称+头像哈希 → 匿名 | §3.2.1、§3.2.3、§3.2.4 | 待复核 |
| T-1 | 删除 `list_for_export`，复用 `list_for_book` | §6 | 已改 |
| T-2 | 级联删除改为 `BaseHandler.cascade_delete_book_data` | §6 | 已改 |
| T-3 | 新增 `EPUB_VARIANT_MAX_PROFILES`；头像超限降质量路径写入 | §6.1、§9 | 已改 |
| T-4 | `expired` 先比 size/mtime，再算 SHA-256 并缓存 5 分钟 | §9 | 已改 |
| T-5 | `source.changed` 进错误码表；`report_json` issue 上限 500 条、单行 256KB | §3.6、§10 | 已改 |
| T-6 | DS-7 与 M1-4 补 `dcterms:modified`、`mybooks:source-modified` | §2.4、§11 M1-4 | 已改 |
| T-7 | 声明 social/revisions/extension 契约以需求 §6/§8/§9 为准；`quote.prefix/suffix` 截断 32 | §3.2.3 | 已改 |
| T-8 | 导出人数上限复用 `SYNC_SHARED_NOTES_MAX_USERS` | §2.1、§6 | 已改 |
| T-9 | 保留数清理在成功后执行；重启只失败非终态、`pending` 保留 | §4.6、§5、§7.4 | 已改 |
| T-10 | 调度线程挂载点与退出流程写入 | §7.3 | 已改 |

## 范围变更（2026-12-15，第 3 轮前）

业务口径确认后，方案按两条**互不影响**的链路重划，派生文件不再入库：

- 链路 A 原地修订：管理员提交规则，服务备份原书后覆盖 Calibre 同格式文件，`book_id`、书架、阅读记录、笔记与分享关系不变，可回滚。
- 链路 B 派生下载：批注/漂流瓶/评论/头像写进新 EPUB 供下载，书库与 Calibre 目录零改动，不生成 `book_hash`、不参与统计。

由此第 1 轮与第 2 轮的部分结论失效，需在第 3 轮按新口径复核：

| 评审项 | 原解法 | 现状 |
| --- | --- | --- |
| 首轮 A-1（派生版本身份/统计冲突） | 扩展 hash 第三段 + `BookReadingStats.variant_id` | 撤回。派生文件不入库，`book_hash` 保持 `cloud-<id>-<format>`，解析与统计零改动 |
| R2-03（正则单源） | `models.parse_cloud_hash` 薄封装 | 失效，不需要改 |
| R2-04（统计改造清单） | 缓冲四元组键等 11 处 | 失效，`reading_stats_service` 零改动 |
| R2-09（修订后批注重定位） | `offset_map` + `revised_overlap` | 拆分：派生链路不再处理修订；A11/A30 改由原地修订链路承接，口径为「替换区间与既有笔记引文重叠时计数并写日志」 |
| R2-11（统计表迁移） | `upgrade_step` + 重建 DDL | 失效，只保留两张新表 `create_all` |
| T-7（`revisions.json` 契约） | 以需求 §9 为准 | 调整：任何 EPUB 都不再写 `revisions.json`，溯源写 `.revisions/` 外部日志；需求 §9 需同步 |
| A36、需求 §10.6/§10.7 | 派生 hash 与统计隔离 | 与本次口径冲突，方案 §12.3 列明不承接理由 |

第 3 轮需重点复核的新增面：

1. 原地修订的备份、覆盖、回滚三段是否都有原书不变性保证，覆盖失败时如何回填。
2. `EPUB_REVISION_BACKUP_DIR` 与 `.revisions/` 的权限、保留策略、级联删除与启动 `interrupted` 标记。
3. 覆盖后 `CalibreCacheCleanService.clear_calibre_cache()` 与 `BookDownload._download_cache` 的刷新口径是否足够。
4. 零命中、备份失败、改写失败、自检失败四类结果对原书与日志状态的一致性。
5. `variant_hash` 只作对外标识后，下载与详情接口是否还存在隐含的统计依赖。

### 第二次范围变更（同日，零建表）

业务口径再次收敛为“派生文件只是临时任务”，方案升到 v0.4：

- 不再新建 `epub_variants` 与 `book_bottles`，数据库零改动；`async_service` 不需要 `upgrade_step`。
- 派生任务状态与元数据写 `EPUB_VARIANT_DIR/<book_id>/variant.json`，产物固定为 `variant.epub`，同书新任务原子覆盖。
- 下载地址固定为 `/api/book/<id>.epub?variant=current`，不再有 `variant_id` 与 `variant_hash`。
- 漂流瓶随生成请求传入，服务端不存储、不提供投放/列表/审核接口。
- 超过 `EPUB_VARIANT_TTL_SEC`（默认 86400）的书籍目录由 `VariantCleaner` 定时删除，旧链接返回 404。
- 实现形态是内部功能：引擎放 `webserver/epub_extension/`，服务放 `webserver/services/`；不继承 `BaseTool`、不注册 toolbox、不调用 `CoreApi`，覆盖 Calibre 格式由服务直接调 `CalibreDB.add_format(..., replace=True)`。

因此又有以下评审项失效或改变落点：

| 评审项 | 原解法 | 现状 |
| --- | --- | --- |
| R2-02（A19 幂等） | DB 唯一键 + 指纹索引查询 | 改为读 `variant.json` 比对指纹与原书哈希，无 DB |
| R2-07（`needs_confirm`） | 独立超时配置 | 保留状态，取消独立超时，随目录 TTL 清理 |
| R2-11（迁移） | 两张新表 `create_all` | 完全无迁移 |
| R2-12（漂流瓶治理） | `book_bottles` + 限流 + 敏感词 + 审核 | 需求层面不承接，退化为请求参数校验 |
| R2-08（取消） | DB 状态 + 队列删除 | 进程内取消事件；无“排队任务”概念 |
| 需求 §10.6/§10.7、A36、A32/A33 | 派生 hash、统计隔离、瓶子治理 | 方案 §12.3 列明不承接 |

第 3 轮复核需额外确认：无 DB 情况下重启后的状态一致性、同书替换的取消时序、TTL 清理与正在运行任务的竞态、`variant.json` 损坏时的降级。

## 第 3 轮：技术方案评审（`EPUB派生版本与批注服务技术方案.md` v0.4）

- 被审产物：`document/design/EPUB派生版本与批注服务技术方案.md`（v0.4，1187 行，两条链路 + 零建表）
- 需求基线：`document/design/EPUB扩展协议需求说明.md` v0.2
- 评审角色：架构师（当前会话 DeepSeek-V4.1-Flash，技能建议 V4 PRO；沿用第 1 轮用户指定继续）
- 轮次：第 3 轮 / 3（本轮达到技能规定的轮次上限）
- 参照代码（本轮实测）：`webserver/handlers/book.py:2581-2732`、`webserver/handlers/base.py:825-826/1505-1512`、`webserver/base/accel.py:12-20`、`webserver/base/book_data_cascade.py:31`、`webserver/services/calibre_cache_clean.py:48-100/183`、`webserver/services/background_service.py:13-27/85-158`、`webserver/services/async_service.py:332/397-420`、`webserver/services/book_review_service.py:117-133`、`webserver/services/sync_service.py:207-247`、`webserver/main.py:445/566-567`、`calibre/7.6/calibre/db/cache.py:1945`、`desktop/shim/calibre/db/legacy.py:591-605`、`webserver/settings.py:19-46`
- 说明：本轮只审技术方案，不含实现；不修改需求文档与代码，不执行 git 操作。

### 结论

不通过

阻塞项共 15 项：1 项 P0 + 7 项 P1 + 7 项 P2。

P0 是 `EPUB_VARIANT_DIR/.revisions/` 与定时清理的作用域冲突：清理器按「一级目录 + `variant.json` 缺失按 mtime 删除」扫描（§4.6:829），而修订日志就放在同一目录的一级子目录（§4.4:793），24 小时后会被当作过期派生目录整体删除，与 §4.3:774、§5:840「日志长期保留」和回滚依赖日志直接矛盾，属于会静默丢失溯源与回滚能力的删除规则错误。

P1 集中在：管理端提交接口入参契约缺失、A13/A19/A39/A41 的需求映射与 v0.4 行为相反、同书替换在 HTTP 线程 `join` 旧任务（最长 1800 秒）且超时后双任务并写、修订覆盖崩溃窗口无恢复判定、A20 依赖的原书哈希计算与 §9 口径冲突、`add_format` 参数与仓库实际签名不符、派生与修订两条链路无互斥。

### 阻塞项

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| R3-01 | P0 | 生命周期缺失 / 完整性缺失 | 定时清理扫描 `EPUB_VARIANT_DIR/` 下一级目录，`variant.json` 缺失即按 mtime 删除。`.revisions/`（修订日志）与 `.trash/` 同在该一级目录，修订日志没有 `variant.json`，超过 `EPUB_VARIANT_TTL_SEC` 后 `8502/.revisions` 会被整体删除。修订日志是回滚与溯源的唯一凭据（备份本身不含规则与状态），删掉后 `GET/POST /revisions`、`rollback` 全部失效，而方案同时声明「日志长期保留」。清理器也没有排除隐藏目录，`.trash` 被当作书目目录再删一次 | 方案 §4.3:774、§4.4:791-795、§4.6:829、§5:840、§3.5:644-646 | 清理器只处理名称为纯数字的书目目录（`re.match(r"^\d+$")`），显式跳过 `.revisions`、`.trash`、`.work`；`sweep()` 与 `sweep_workdirs()` 的扫描根与作用域分开写清；补用例：TTL 到期后修订日志与备份仍在、`rollback` 仍可用；补用例：`.revisions` 目录不被任何清理路径删除 |
| R3-02 | P1 | 完整性缺失 / 接口定义 | 管理端 `POST /api/admin/book/<id>/epub-variants` 只有一句「提交生成任务」，没有入参结构。缺 `bottles`/`annotations`/`reviews`/`profiles` 是请求体显式传入还是服务端按 `reading_records`/评论表自动取数、`include.*` 具体键、读者范围、`label`、`avatars` 来源与格式、`annotation.style` 默认值。§7.2 的 `normalized_options` 又把 `include.*`、`annotation.*`、`limits` 当作已存在字段，指纹与实际行为都无从实现 | 方案 §3.5:638、§3.1:438、§7.2:924、§4.1:713 | 增加「提交任务请求 DTO」表：字段名、类型、必填、默认值、来源（请求体 / 服务端取数）、是否参与指纹；明确批注与评论由服务端取数、漂流瓶必须由请求体传入；把 `params` 的规范化结果与指纹字段一一对应 |
| R3-03 | P1 | 完整性缺失 / 需求映射 | §12.2 把 A19、A39-A41 标为已覆盖、M3 退出标准写「覆盖 A19、A39-A41」，但 v0.4 行为与用例相反：A39 要求「第二次合并到排队任务，只产生一个 `pending`，返回 `merged=true`」，A41 要求「不打断当前任务，完成后自动开始」，方案是「取消旧任务并替换，返回 `replaced=true`」（§7.2:929、§7.3:939）；A19 要求「返回同一 `variantId` 与哈希」，零建表后没有 `variantId`；A13 要求派生文件「看到替换后的正文」，v0.4 明确派生链路不应用修订（§3.2.4:548）。这三处口径变更都没有写进 §12.3 | 方案 §12.2:1134-1135、§11:1089、§12.3:1145-1154、§3.2.4:548；需求 A13:1143、A19:1149、A39:1169、A41:1171 | 在 §12.3 增补 A13、A19、A39、A41 四行口径变更（替换而非合并、无 `variantId`、派生产物不含修订），把 §12.2 的映射改成对应新用例（如「替换与取消」而非「合并」）；同步提需求文档修订，未修订前不得声称覆盖 |
| R3-04 | P1 | 生命周期缺失 / 并发 | 同书替换在接口线程里 `task.cancel()` 后 `task.join(timeout=EPUB_VARIANT_TASK_TIMEOUT_SEC)`（默认 1800 秒）。`create_task` 由 Tornado 请求 handler 同步调用，最长阻塞 30 分钟会卡住整个 IOLoop；`join` 超时返回后旧任务仍在跑，新任务照常提交，两个任务同时写同一 `variant.epub`、`variant.epub.tmp`、`variant.json` 与 `.work`，`os.replace` 与状态写盘互相覆盖，可能把 `succeeded` 覆盖成 `failed` 或写入半成品 | 方案 §7.3:929-961、§3.5:638、§5:839 | 改为非阻塞：接口只置取消标记并登记新任务，返回 `202/replaced`；旧任务在安全点退出后由 runner 串行启动新任务；旧任务在超时内未退出时拒绝新任务并返回 409 `variant.busy`（新增错误码）；补用例：join 超时、双任务不同时写盘、状态不被回退 |
| R3-05 | P1 | 生命周期缺失 | 修订的崩溃窗口没有恢复判定。备份完成 → `add_format` 覆盖 → 日志置 `succeeded` 之间进程被杀，启动时只把 `running` 标 `interrupted`，但无法判断原书此刻是「未修改」「已修改」还是「写了一半」。日志里已有 `sourceSha256`/`resultSha256`，却没有对账步骤，也没有在 `interrupted` 状态上给出「已修改，可回滚」或「需人工比对」的结论 | 方案 §4.3:755、§5:840、§7.4:972、§7.1:909 | 启动对账：把当前 `format_abspath` 的哈希与日志 `sourceSha256`/`resultSha256` 比对，得出 `unchanged` / `applied` / `unknown` 三态写入日志；`applied` 时允许直接回滚；`unknown` 时在接口与审计里输出备份路径与人工恢复指引；补用例覆盖三个窗口 |
| R3-06 | P1 | 完整性缺失 / 性能 | A20 要求详情标记 `sourceSha256` 不一致，方案 §9 却写「过期判定只看 `updatedAt`，不再比较 size、mtime 或重算 SHA-256」。要判断「原书更新过」只能在每次 `create_task` 重算整本 SHA-256（§7.2:928），500MB 上限下单次就要读满整本书；详情接口若同样重算，等于每次打开详情页读 500MB。T-4 曾定的「先比 size/mtime、再算哈希并缓存」在 v0.4 被删掉，A20 失去可落地的判定口径 | 方案 §9:1001、§7.2:928、§3.5:652；需求 A20:1150 | 恢复两级判定：详情与命中先用 calibre 的 `size`（`sizeof_format`）与 `last_modified`/mtime 比对，变化时才计算 SHA-256 并缓存（缓存键含 size+mtime，TTL 5 分钟）；明确 `derivedDownload` 增加 `stale` 布尔或由 MyReader 自行比对，并写清「TTL 内仍可下载，仅提示过期」；补 A20 用例 |
| R3-07 | P1 | 其他 / 兼容性 | 覆盖原书声明为 `CalibreDB.add_format(book_id, fmt, path, index_is_id=True, replace=True)`。仓库内 calibre 7.6 的实际签名是 `add_format(self, book_id, fmt, stream_or_path, replace=True, run_hooks=True, dbapi=None)`，没有 `index_is_id`；带 `index_is_id` 的只有 legacy `Library.add_format`（`desktop/shim/calibre/db/legacy.py:591` 形态）。方案也没写调用对象是 `self.settings["legacy"]`（`handlers/base.py:825`）还是 `new_api`，而 `run_hooks` 默认 True 会跑文件类型插件改写产物，与「产物哈希可校验、正文只做字面量替换」的承诺冲突 | 方案 §1.3:66、§6:854、§11 M4-1:1095；`calibre/7.6/calibre/db/cache.py:1945`、`desktop/shim/calibre/db/legacy.py:591-605`、`webserver/handlers/base.py:825` | 明确调用 `self.settings["legacy"]`，写成 `add_format(book_id, fmt, path, index_is_id=True, replace=True, notify=False)`；对 `run_hooks` 显式取舍（原地修订必须 `run_hooks=False`，否则禁止承诺哈希与自检一致）；覆盖后重新取 `format_abspath` 并校验 size 与哈希；补用例：覆盖后格式文件哈希等于自检产物哈希 |
| R3-08 | P1 | 生命周期缺失 / 并发 | 两条链路对同一本书没有互斥：派生生成读原书，修订会替换原书；`VariantCleaner` 的活跃集合只来自 `VariantTaskRunner`，而修订任务复用同一 `.work` 目录约定，且其书目目录里可能存在超过 TTL 的 `variant.json` —— 一次清理会把正在修订的工作目录连同日志一起删掉；反过来派生生成期间原书被修订覆盖，`source_sha256` 只能事后报 `source.changed`，没有事前防护 | 方案 §4.5:822、§4.6:830、§7.1:908、§4.2:737 | 增加按书互斥：同书存在 `running` 修订时拒绝创建派生任务，反之返回 `revision.running`；把修订 runner 的任务也并入清理器的活跃集合（或给 `.work` 加 owner 标记统一判定）；`.work` 目录按链路分子目录，避免同名任务键混用 |
| R3-09 | P2 | 完整性缺失 | `BackgroundService` 需要新增两种 `SERVICE_TYPE_*` 常量；`update_task` 只对白名单类型替换旧运行中任务（`background_service.py:121-129`），新类型不在白名单，每提交一次就新增一条记录，永不替换也不清理；`cancel_task` 只改状态，不触发服务侧取消，方案也未写联动 | 方案 §6:859、§10:1025、§3.4:632 | 写明新增常量名；决定新类型是否加入替换白名单与保留条数；写清取消的实际入口是 runner 的取消事件，`BackgroundService` 只做展示 |
| R3-10 | P2 | 其他 / 落点不准 | 「启动清理是异步任务（`AsyncService.start_service` 同处挂载）」「调度线程在 `main.py` 启动阶段拉起（与 `AsyncService.start_service` 挂载位置一致）」不成立：`start_service` 只在被 `register_service` 装饰的函数被调用时才创建队列，不是启动挂载点；清理服务的真实挂载点是 `main.py:566-567`（`get_cache_clean_service()`），初始化入口是 `main.py:445`（`AsyncService().setup(...)`） | 方案 §4.5:815、§7.3:943；`webserver/services/async_service.py:332/420`、`webserver/main.py:445/566-567` | 改成具体落点：清理器与调度器都在 `main.py` 的 `setup` 之后、`ioloop.start()` 之前显式启动，写明函数名与行号；删除「与 `AsyncService.start_service` 同处挂载」的表述 |
| R3-11 | P2 | 完整性缺失 | 级联删除只挂在 `BaseHandler.cascade_delete_book_data`，但 `webserver/toolbox/base_tool.py:313` 直接调用模块函数 `cascade_delete_book_data(...)`，不经过 handler 静态方法，走这条路径删书不会清理 `EPUB_VARIANT_DIR/<book_id>`、修订日志与备份（只能等 TTL，备份则永久残留）。另外 §6 写「不再需要数据库级联」表述错误：既有 DB 级联仍然必需 | 方案 §6:860；`webserver/handlers/base.py:1505-1512`、`webserver/base/book_data_cascade.py:31`、`webserver/toolbox/base_tool.py:313` | 把文件清理放进 `webserver/base/book_data_cascade.py` 的公共函数（或新增 `delete_book_files(book_id)` 由两条删除路径共同调用）；改正「不再需要数据库级联」的表述 |
| R3-12 | P2 | 其他 | 派生下载沿用 `(uid, bid, fmt, protocol)` 配额口径，同一本书先下原书再下派生文件要扣两次；派生文件由管理员生成，普通读者下载是否应计入其每日配额没有产品结论 | 方案 §3.5:650；`webserver/handlers/book.py:2668-2684` | 明确口径：派生下载不计配额，或按 `fmt="epub-variant"` 单独计次并在 UI 提示；两者都需在 §3.5 与测试里固定 |
| R3-13 | P2 | 生命周期缺失 | 成功路径先 `os.replace` 产物、再写 `variant.json`。中间崩溃会留下「新 `variant.epub` + 旧 `variant.json(status=running)`」，重启把状态标 `failed`，产物既不可下载又要等 TTL 才清；启动清理只处理无记录的 `variant.epub.tmp`，没有无主 `variant.epub` 的处理 | 方案 §4.1:725-727、§4.5:821、§7.4:969 | 写明该窗口的处理：启动时若 `variant.json` 非 `succeeded` 且存在 `variant.epub`，删除产物或标记 `orphan` 并在下次任务覆盖；补一条重启用例 |
| R3-14 | P2 | 过度设计 | `TaskDecision.queue_position`（0 表示立即提交、>0 表示等并发槽）在 `ThreadPoolExecutor` 上没有可靠来源，接口也没有消费方；A39/A41 的合并语义已被替换语义取代，位次更没有意义 | 方案 §3.4:582、§7.2:930 | 删除该字段，或改为可实现的 `queueDepth`（等待中的书数），并在接口文档同步 |
| R3-15 | P2 | 完整性缺失 | `affected_notes` 用规则 `from` 与 `reading_records` 引文做子串匹配统计，但没有定义 notes payload 的字段路径（`text`/`quote`/`ranges`）、匹配范围（是否含 `prefix`/`suffix`）、大小写与整词口径，统计结果不可复现 | 方案 §4.3:775；`webserver/services/sync_service.py:207-247` | 写明读取的 payload 字段与匹配算法（与 `RevisionApplier` 同口径：`literal`/`whole-word`、大小写敏感设置），补一条对照用例 |

### 已核对通过项（本轮实测代码）

- 下载不新增路由可行：`/api/book/([0-9]+\..+)` 注册在 `webserver/handlers/book.py:5211`，正则只看路径不看 query；在 `parse_url_path`（`book.py:2686`）内按 `variant` 分派不会接管原书下载，不带 `variant` 时逻辑不变。
- 缓存键扩展可行：现有键为 `(uid, bid, fmt, is_opds)`（`book.py:2692`），追加 `"current"` 不影响原书条目；命中时用 `os.path.exists` 自愈（`book.py:2696`），产物被覆盖或被 TTL 删除后都能正确回落到分派逻辑。
- `accel` 分支不会给派生文件生成错误的重定向头：`uri_for` 对书库外路径返回 `None`（`webserver/base/accel.py:16-20`），`BookDownload.get` 会回退到普通发送（`book.py:2726-2732`）。
- 覆盖后刷新缓存的口径成立：`clear_calibre_cache()` 确实清理 `format_metadata_cache`、`extra_files_cache`、`dirtied_cache`、`cover_caches` 等（`webserver/services/calibre_cache_clean.py:48-100`），`get_cache_clean_service()` 存在（`:183`）；`_download_cache` 60 秒 TTL + `os.path.exists` 自愈（`book.py:2664-2667`）。
- `BookReviewService.list_for_book(db, book_id, None, limit)` 签名与「只返回 approved 并给出总数」一致（`webserver/services/book_review_service.py:117-133`），T-1 的复用结论仍成立。
- 共享批注取数口径可复用：`_shared_notes` 校验 `ENABLE_SHARED_NOTES` 与 `MODULE_SHARED_READING`，按 `SYNC_SHARED_NOTES_MAX_USERS` 截断，并跳过关闭分享的读者（`webserver/services/sync_service.py:216-236`），与 T-8 一致。
- `BackgroundService` 四个方法齐备（`add_task`/`update_progress`/`complete_task`/`cancel_task` 见 `background_service.py:85/160/195/225`），进度展示可用（遗留白名单问题见 R3-09）。
- 零建表结论自洽：不新增表、不动 `book_hash` 解析、`async_service` 不加 `upgrade_step`，与需求 §10.6/§10.7 的冲突已在 §12.3 列明（A36 等）。
- 安全面收敛合理：`variant` 只接受 `current`、产物路径不出现在接口、目录 0700、备份目录与书库分离、头像协议/私网/重定向/魔数校验（§8:982-994）。

### 前两轮阻塞项在 v0.4 的落点复核

| 前轮编号 | v0.4 落点 | 本轮判定 |
| --- | --- | --- |
| R2-01 下载路由与缓存冲突 | `parse_url_path` 内分派（§3.5:650），缓存键追加 `"current"`，M3 退出标准含「不带 variant 行为不变」 | 通过（配额维度改为共用，见 R3-12） |
| R2-02 A19 幂等 | 指纹 = `source_sha256 + normalized_payload + normalized_options`，排除 `taskId`/`label`/`operatorId`（§7.2:914-931） | 通过（映射与 `variantId` 口径见 R3-03，入参见 R3-02） |
| R2-05 下载鉴权、R2-06 头像 SSRF | 鉴权复用 `BookAccessService`（§3.5:650、§8:982）；头像协议/私网/重定向/魔数（§8:990） | 通过 |
| R2-07 `needs_confirm` | 状态 + 确认/放弃接口，取消独立超时、随 TTL 清理（§3.5:640-641、§7.4:968） | 通过 |
| R2-08 取消 | 取消事件 + `task.not_cancelable`（§7.3:940、§3.6:674） | 部分通过（join 阻塞与超时并发见 R3-04） |
| R2-09 修订与批注重定位 | 拆链：派生链路不处理修订；A11/A30 改由原地修订计数并记日志（§3.2.4:548、§12.3:1150） | 通过（统计口径见 R3-15） |
| R2-10 `position` 定位 | `resolve_by_position` + 短引文策略与阈值（§2.2:207-211、§3.2.1:513-521） | 通过 |
| R2-11 统计表迁移、R2-03 正则单源、R2-04 统计改造清单 | 零建表，相关项失效 | 失效（已确认无残留依赖） |
| R2-12 漂流瓶治理 | 退化为请求参数校验（§3.2.2:527-531、§12.3:1152-1153） | 按新口径通过 |
| R2-13 条目上限 | 20000 条目、100:1 解压比、单条目 64MB（§6.1:874-875、§9:998-999） | 通过 |
| R2-14 `author` 三形态与档案去重 | §3.2.1:507、§3.2.4:544-546 | 通过 |
| T-2 级联删除、T-4 过期判定、T-8 人数上限、T-10 调度挂载 | §6:860、§9:1001、§6:864、§7.3:943 | T-8 通过；T-2、T-4、T-10 回退或落点不准（R3-11、R3-06、R3-10） |

### 复核记录（第 3 轮）

- 第 3 轮：不通过。1 项 P0（修订日志与备份被派生 TTL 清理误删）+ 7 项 P1（接口入参缺失、需求映射与行为相反、替换 join 阻塞与双任务并写、修订崩溃窗口无恢复、A20 哈希成本与 §9 冲突、`add_format` 签名与 `run_hooks`、两条链路无互斥）+ 7 项 P2。
- 修复顺序建议：R3-01（数据安全）→ R3-04、R3-05、R3-08（并发与恢复）→ R3-07、R3-06（Calibre 落盘与过期判定）→ R3-02、R3-03（契约与映射）→ P2。
- 轮次提示：本轮为第 3 轮，已达技能规定的「同一环节最多 3 轮」。继续第 4 轮、或带风险进入开发（G1 领域专家确认段仍为「待确认」，见方案 §14:1181-1187），需用户明确选择。
- 本轮未修改任何代码与需求文档，未执行 git 操作。

## 修复对照（第 3 轮后，v0.5；状态以第 4 轮复核为准）

方案已按本轮阻塞项修订为 v0.5，落点如下：

| 编号 | 处理方式 | 落点 | 状态 |
| --- | --- | --- | --- |
| R3-01 | 清理器只扫描纯数字书目目录，显式排除 `.revisions`/`.trash`/`.work`；日志与备份只在删书时级联删除 | 方案 §2.1、§4.3、§4.6、§5 | 待复核 |
| R3-02 | 新增「提交任务请求体」表：字段、必填、默认、来源、是否参与指纹；批注/评论/档案由服务端取数 | 方案 §3.5.1、§7.2 | 待复核 |
| R3-03 | §12.3 增补 A13、A19、A39/A41 三行口径变更；§12.2、M3 退出标准改为替换/取消用例 | 方案 §11、§12.2、§12.3、§14 | 待复核 |
| R3-04 | 替换改为非阻塞：置取消并登记 pending 后立即返回；按书串行启动；超时未退出返回 409 `variant.busy` | 方案 §3.5、§3.6、§7.2、§7.3、§5 | 待复核 |
| R3-05 | 启动按 `sourceSha256`/`resultSha256` 对账，写 `recovery=not_applied/applied/unknown`，`applied` 可直接回滚 | 方案 §4.3、§5、§7.4、§11 M4 | 待复核 |
| R3-06 | 恢复两级判定：先比 `(size, mtime)` 与 `sourceStamp`，必要时才算哈希并缓存 5 分钟；`derivedDownload` 增加 `stale` | 方案 §3.5、§4.1、§7.2、§8、§9 | 待复核 |
| R3-07 | 明确调用 `self.settings["legacy"].add_format(..., index_is_id=True, replace=True, notify=False)`，覆盖后校验大小与哈希；说明 `new_api` 不能用 | 方案 §1.3、§6、§11 M4-1 | 待复核 |
| R3-08 | 两条链路按书互斥；清理器活跃集合包含修订 runner；`.work` 用 `rev-` 前缀隔离 | 方案 §1.3、§4.5、§4.6、§5、§7.1 | 待复核 |
| R3-09 | 明确两个 `SERVICE_TYPE_*` 常量、替换白名单与「取消走 runner」 | 方案 §6、§10 | 待复核 |
| R3-10 | 挂载点改为 `main.py:445`/`main.py:566-567`，删除 `AsyncService.start_service` 表述 | 方案 §4.5、§7.3 | 待复核 |
| R3-11 | 文件清理移入 `book_data_cascade` 公共函数，覆盖 `base_tool.py:313` 删除路径；修正「不再需要数据库级联」表述 | 方案 §6 | 待复核 |
| R3-12 | 派生下载配额按 `fmt="epub-variant"` 单独计次，与原书互不占用 | 方案 §3.5、§8、§13 Q21 | 待复核 |
| R3-13 | 启动删除非 `succeeded` 状态下的无主产物并记 `orphan_removed` | 方案 §4.1、§4.5、§5 | 待复核 |
| R3-14 | `queue_position` 改为 `queue_depth`（等待中的书数），仅展示 | 方案 §2.3、§3.4、§7.2、§7.3 | 待复核 |
| R3-15 | 明确读 `reading_records.kind='notes'` 的 `payload.text` 与 `ranges[].text`，按规则 `mode` 同口径匹配 | 方案 §4.3 | 待复核 |

复核入口：按上述落点重读方案，重点验证 R3-01（清理作用域）、R3-04（替换时序）、R3-05（崩溃对账）、R3-06（两级判定）是否与 §4/§7/§9 全文一致。本轮仍未修改代码与需求文档。

## 第 4 轮：v0.5 修复复核（用户指定继续）

- 被审产物：`document/design/EPUB派生版本与批注服务技术方案.md`（v0.5，1223 行）
- 需求基线：`document/design/EPUB扩展协议需求说明.md` v0.2
- 轮次：第 4 轮（第 3 轮已达技能约定的 3 轮上限，本轮由用户明确要求继续）
- 复核方式：逐条核对 R3-01～R3-15 的落点，并检查修改是否引入新的前后矛盾；必要处复查源码
- 参照代码补充：`webserver/services/download_quota_service.py:145-168`、`webserver/services/reading_stats_service.py:705-708`

### 结论

需修改

无新增 P0。第 3 轮的 1 项 P0（R3-01）已闭合；7 项 P1 中 4 项完全闭合（R3-02、R3-05、R3-06、R3-07），3 项部分闭合（R3-03、R3-04、R3-08）。本轮新发现 1 项 P1 级回滚逻辑矛盾（R4-03）和 1 项 P1 级需求映射残留（R4-04），共 4 项 P1 需修；另有 3 项 P2。

### 第 3 轮阻塞项闭合情况

| 编号 | 结论 | 依据与遗留 |
| --- | --- | --- |
| R3-01 | 闭合 | §4.6:850 只扫 `^\d+$` 目录并排除 `.revisions`/`.trash`；§4.3:796、§5:862 明确日志不参与 TTL。清理作用域与 §4.4 布局不再冲突 |
| R3-02 | 闭合 | §3.5.1:654-669 已给出请求 DTO 与取数来源；仅 `bottles` 必填/默认值矛盾，见 R4-05 |
| R3-03 | 部分闭合 | §12.3:1185-1187 已补 A13/A19/A39/A41，但 §12.3 引言与 M2 退出标准仍保留旧口径，见 R4-04 |
| R3-04 | 部分闭合 | 已去掉 HTTP 线程 `join`（§7.3:961、伪代码:972-989），但超时由谁判定、`pending` 归属、旧任务终态覆写未定义，见 R4-01 |
| R3-05 | 闭合 | §4.3:775、§7.4:999、§11 M4-2 已定义 `recovery` 三态与对账；回滚前置条件另有矛盾，见 R4-03 |
| R3-06 | 闭合 | §4.1:734 新增 `sourceStamp`，§7.2:951、§9:1028-1029 与 `derivedDownload.stale`（§3.5:652）形成闭环；精度风险见 R4-06 |
| R3-07 | 闭合 | §1.3:66、§6:877、M4-1:1124 统一为 `self.settings["legacy"]` + `index_is_id/replace/notify`，并要求覆盖后校验哈希 |
| R3-08 | 部分闭合 | §7.1:934 与 §4.6:852 已加互斥和活跃集合，但只覆盖 `running` 派生任务，漏掉 `needs_confirm`，见 R4-02 |
| R3-09 | 部分闭合 | 常量与取消入口已写（§6:883），但「加入 `update_task` 替换白名单」不适用于多书并行，见 R4-07 |
| R3-10 | 闭合 | §4.5:836、§7.3:968 改为 `main.py:445/566-567` 的真实挂载点 |
| R3-11 | 闭合 | §6:884 改为公共 `cascade_delete_book_data` 内清理，覆盖 `toolbox/base_tool.py:313` |
| R3-12 | 闭合 | §3.5:650 配额键为 `epub-variant`；已核实 `DownloadQuotaService.charge` 的 `fmt` 只参与窗口期去重键（`download_quota_service.py:153-167`），`record_download` 不传 fmt（`reading_stats_service.py:705-708`），不会产生伪格式统计 |
| R3-13 | 闭合 | §4.1:745、§4.5:842 已覆盖「新产物 + 旧状态」的启动清理 |
| R3-14 | 闭合 | `queue_position` 已全部替换为 `queue_depth`（§2.3:328、§3.4:586、§7.2:953） |
| R3-15 | 闭合 | §4.3:795 明确 `payload.text`、`ranges[].text` 与 `mode` 同口径；§6:878 同步 |

### 阻塞项（本轮）

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| R4-01 | P1 | 生命周期缺失 / 并发 | 替换时序仍有三个未定义点：① 接口已立即返回 `replaced=true`，「旧任务超时未退出时返回 409 `variant.busy`」没有返回对象；② 旧任务退出时按 §7.3:966 写 `canceled`，会覆写请求刚写入的 `pending`，新任务状态被旧任务终结；③ 超时后 `pending` 是保留、丢弃还是转 `failed`，以及由谁启动新任务未定义 | 方案 §7.2:952、§7.3:961-966、§7.3 伪代码:972-989、§5:861 | 明确：a) `variant.busy` 只在「已有 pending 替换或旧任务已判定超时」时由创建接口同步返回，正常替换一律 202；b) 状态按 `taskId` 做 compare-and-set，旧任务只能终结自己的 task，禁止覆写新 task 的 `pending`；c) runner 在旧线程完全退出并清理后才启动新 task，超时由 runner 的看门狗判定并把 pending 置 `failed/variant.busy`，之后旧任务即使退出也不再自动启动；补「替换中旧任务写 canceled 不影响 pending」「超时后不双跑」用例 |
| R4-02 | P1 | 生命周期缺失 / 并发 | 跨链路互斥只检查 `running` 派生任务；`needs_confirm` 的线程已退出但产物停在 `.tmp`，此时允许修订覆盖原书。确认时又不校验来源，管理员会把基于旧正文的产物确认成当前版本。另外确认/放弃在 handler 线程执行，不在 runner 活跃集合内，可能与 TTL 清理同时删除同一目录 | 方案 §7.1:934、§5:861、§3.5:640-641、§4.6:852、§7.2:951 | 把 `needs_confirm` 也纳入「派生占用」：存在该状态时修订提交返回 409 `variant.busy`（或要求先确认/放弃）；`confirm` 时重新校验 `sourceStamp`，原书已变化则拒绝确认并要求重新生成；确认/放弃与 cleaner 共用 per-book 锁或原子 rename，避免目录在操作中被删 |
| R4-03 | P1 | 完整性缺失 / 生命周期 | 回滚前置条件自相矛盾：§5:863 写「回滚前校验 `sourceSha256` 与备份哈希一致」，但成功修订后当前文件哈希是 `resultSha256`，永远不等于 `sourceSha256`，按此实现所有成功修订都无法回滚；§3.6:705 又把「来源哈希已变化」列为不可回滚，进一步加深歧义。连续两次修订、回滚后的状态也没有定义 | 方案 §5:863、§3.6:705、§4.3:775/788/793 | 改成三条明确校验：① 备份文件哈希等于日志 `sourceSha256`；② 当前文件哈希等于该日志 `resultSha256`（保证没有后续修订或外部改动）；③ 回滚后文件哈希等于 `sourceSha256`，日志置 `rolled_back`。当前哈希等于后续修订结果时返回新错误码 `revision.superseded`（409），v1 不支持链式逆序回滚；补「成功修订后可回滚」「二次修订后拒绝回滚第一次」用例 |
| R4-04 | P1 | 完整性缺失 / 需求映射 | §12.3 引言仍称所有变更条目都建立在「派生入库 + 独立 hash + 统计」假设上，新增的 A13/A19/A39/A41 不属于该假设；M2 退出标准仍写「覆盖 A5-A10、A13-A18、A21-A26、A31、A33-A38」，其中 A13 已改口径、A33 明确不承接、A36 属于 M4 原地修订，和 §12.2 的映射表冲突 | 方案 §12.3:1173、§11 M2:1096、§12.2:1158-1168 | 把引言改为「以下条目与本次两条链路的定案冲突或由其他链路承接」；M2 退出标准改为 A14-A18（A13 按 §12.3）、A21-A26、A31、A34-A35、A37-A38；A33 标不承接，A36 移到 M4；全文再扫一遍 A13/A33/A36 的「覆盖」表述 |
| R4-05 | P2 | 接口定义 | `bottles` 在请求体中被标为「`include.bottles` 为 true 时必填」，同一行默认值又是「空」；而 `include.bottles` 默认 true，等于每个请求都必须显式传 `bottles`，与「无瓶子时可省略」的实现直觉不符 | 方案 §3.5.1:665 | 改为「否，缺省为 `[]`」；只有显式传入且元素非法时才按 §3.2.2 拒绝/跳过 |
| R4-06 | P2 | 完整性 / 性能 | `sourceStamp` 只用 `(size, mtime)`，未定义 mtime 精度与回填语义：回滚用 `copy2` 会恢复原 mtime，若文件大小也相同，可能与生成时的 stamp 完全一致；同尺寸覆写且 mtime 精度不足时也会漏判 `stale` | 方案 §4.1:734、§7.2:951、§9:1029、§4.3:774 | `sourceStamp` 增加 `st_ctime_ns`（或 Calibre `last_modified`），并写明回滚/外部替换后的判定；仍无法区分时以 `sourceSha256` 复核为准，在报告中提示 |
| R4-07 | P2 | 可观测性 / 并发 | R3-09 要求把 `epub_variant`/`epub_revision` 加入 `BackgroundService.update_task` 的「替换白名单」，但该白名单的语义是按 `service_type` 删除所有运行中任务（`background_service.py:121-137`）。多本书并行时，提交 B 书会把 A 书的进度记录从内存表删掉，与「多本书可并行」矛盾 | 方案 §6:883；`webserver/services/background_service.py:121-137` | 不要把这两个类型加入全局替换白名单；改为按 `(service_type, book_id)` 复用同一任务记录，并定义每类型保留的终态记录数（如最近 50 条） |

### 已复核无误的新增修改

- `variant.json` 新增 `sourceStamp` 后，指纹命中、详情 `stale`、§9 容量说明三处口径一致（§4.1:734、§7.2:951、§9:1028-1029）。
- 清理器的数字目录过滤同时解决了 `.revisions`、`.trash` 与隐藏目录问题，且与启动清理（§4.5）职责分离：启动清 `.work`/`.trash`/无主产物，周期清过期书目目录。
- 派生下载配额不会污染阅读统计：`fmt` 只进入 `_charged` 键，不进入 `record_download`（`download_quota_service.py:153-167`、`reading_stats_service.py:705-708`），R3-12 的方案表述可直接实施。
- `add_format` 的调用对象已统一为 legacy 入口，与 `handlers/base.py:825` 的 `self.calibre_db` 一致，避免了把 `index_is_id` 传给 calibre 7.6 `Cache.add_format` 的 TypeError。
- §12.2 的测试文件拆分（`test_epub_variant_replace.py`、`test_epub_revision_recovery.py`）与 M3/M4 退出标准对应，可直接进入测试计划。

### 复核记录（第 4 轮）

- 结论：需修改。P0 已清零；R3-01～R3-15 中 12 项闭合，R3-03/R3-04/R3-08 仍有残留，新增 R4-03、R4-04 两项 P1。
- 建议修复顺序：R4-03（回滚正确性）→ R4-01、R4-02（并发状态机）→ R4-04（映射一致性）→ R4-05～R4-07。
- 本轮只更新本评审记录，未修改方案、代码或需求文档，未执行 git 操作。

## G1 决策输入（2026-12-15，领域专家）

以下口径已由用户以领域专家身份确认，方案 v0.6 必须据此修订；它们同时改变第 3/4 轮部分判断：

| 条目 | 决策 | 对架构修订的影响 |
| --- | --- | --- |
| A13 | 派生 EPUB 不含修订，正文为生成时原文 | R3-03 中 A13 项关闭；保持两条链路拆分 |
| A19 | 保留稳定展示 `variantId`，由 `book_id` + 输入指纹派生，不入库、不参与下载路径与 `book_hash` | R3-02 的 DTO 与 `variant.json` 需补 `variantId` 计算和回显；§12.3 不再列 A19 |
| A39/A41 | 当前任务不打断，同书最多一个排队任务，参数最后一次为准，返回 `merged=true`/`queuePosition`；取消运行任务时连带取消排队任务 | 推翻 v0.5 的「取消并替换」；R4-01 需按「运行 + pending 队列」重写，`variant.busy` 仅用于互斥冲突或队列状态非法，不再表示替换超时 |
| 派生下载配额 | 不消耗注册用户每日配额，也不占访客次数；鉴权、访客授权判定与下载统计保留 | 推翻 R3-12 的「`epub-variant` 单独计次」；实现对应 `consume_quota=False`，访客路径只做授权判断不 `charge` |
| 管理员操作边界 | 修订与派生任务的写操作、管理端状态查询仅管理员可用；读者与 MyReader 只有只读信息和下载 | Q16 关闭；全部接口保持 `/api/admin/` + `AdminHandler`，补普通读者/访客 403 用例 |
| 漂流瓶性质 | 漂流瓶只是生成请求写入 EPUB 的一段留言，不是服务端对象；无投放、列表、隐藏、删除、过期与撤回 | Q20 关闭；删除「24 小时后随产物失效」表述，服务器产物 TTL 不影响已分发 EPUB；不得新增 `book_bottles` 或状态字段 |
| 漂流瓶条数 | 不限制条数；同一作者连续提交时后一次替换前一次 | 方案 §3.2.2 改为按 `author` 去重；删除 `EPUB_VARIANT_MAX_BOTTLES`、`limits.maxBottles` 与 `bottle.truncated`；测试用例改为「同作者两次提交只保留最后一条」 |

G1 总体结论仍为「需修改」：方案需升级 v0.6 对齐上述决策，并闭合 R4-02～R4-07。

## 第 5 轮：实现 review（G2）

- 评审角色：架构师（当前会话 DeepSeek-V4.1-Flash，技能建议 V4 PRO；沿用用户指定继续）
- 被审范围：当前分支最近 8 个提交 `c592accb`、`4c36a666`、`cdd503a4`、`25350996`、`5abcccbd`、`9806cadf`、`9aad7325`、`eb2b9ba8`
- 被审产物：`document/design/EPUB派生版本与批注服务技术方案.md`（1245 行）、`artifacts/20261215-epub-extension/04-impl.md`
- 参照代码：`webserver/epub_extension/*`、`webserver/services/epub_variant_service.py`、`epub_annotation_source.py`、`background_service.py`、`handlers/epub_variant.py`、`handlers/book.py`、`webserver/settings.py`、`tests/test_epub_*.py`
- 轮次：G2 第 1 轮 / 最多 3 轮
- 说明：本轮只审实现，不改代码；未执行 git 写操作。

### 结论

不通过

交付范围只覆盖 M1、M2 与 M3 的一部分：纯引擎、取数、产物落盘、下载分派与后台进度可用，但 **A19 幂等命中、`needs_confirm` 状态、HTTP 状态机入口、清理器活跃保护** 四项验收要求完全缺失；DS-13（原地修订链路）整链未实现。此外，实现与方案在接口路径、`variant.json` 字段、下载缓存与配额、配置项上存在系统性偏离，需先统一口径再继续。

### 阻塞项

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| G2-01 | P0 | 完整性缺失 | A19「相同输入命中已有产物」未实现：`create_task` 只判断是否有运行中任务，从不比较 `inputFingerprint`，也从不读取已成功的 `variant.json`，任何重复提交都会重新解包重写；返回体没有 `hit` | 方案 §7.2:951-953、M3 退出标准 §11:1113；`epub_variant_service.py:204-254` | 在 `create_task` 进入新任务前读 `store.read_state`，`status=succeeded` 且指纹一致时直接返回 `hit=true` 与原 `downloadUrl`；按 §7.2 两级来源校验（先 `sourceStamp`，再 `sourceSha256`） |
| G2-02 | P0 | 生命周期缺失 / 数据安全 | 周期清理不传活跃集合：`VariantCleaner` 调 `store.cleanup()` 无参，`cleanup` 内 `active` 恒为空。正在生成的书目目录若留有上一次成功状态（`updatedAt` 已过期），会在任务写盘途中被整目录删除；同时缺少方案要求的 `.trash` 原子改名与启动时 `.work`/无主 `.tmp` 回收 | 方案 §4.5:839-846、§4.6:855-856；`epub_variant_service.py:143-148`、`:95-124` | 清理前从 `EpubVariantService` 与修订 runner 取活跃 `book_id` 集合传入；删除改为先 `rename` 到 `.trash` 再删；补启动清理扫描 `.work/*`、`.trash/*` 与无记录 `variant.epub.tmp` |
| G2-03 | P0 | 术语或交互不符 / 生命周期缺失 | HTTP 契约与方案不一致：实现只有单数路径 `/api/admin/book/<id>/epub-variant`，方案是复数 `epub-variants` 且含 `/current`、`/current/confirm`、`/current/discard`、`/current/cancel` 四个入口；`GET` 没有任务时返回 200 `status=not_found`，方案要求 404；另新增了方案外的 `DELETE` | 方案 §3.5:638-650、§3.6:696-697；`handlers/epub_variant.py:11-47`、`epub_variant_service.py:187-202` | 二选一并对齐：按方案补齐复数路径与 confirm/discard/cancel，`GET` 无任务返回 404；或把实现路径与「无 DELETE」写回方案。`DELETE` 若保留需补权限、审计与文档 |
| G2-04 | P0 | 完整性缺失 | `needs_confirm` 整条路径缺失：无 `EPUB_VARIANT_UNLOCATED_MAX_RATIO` 判定、`BuildResult.requires_confirm`、产物停在 `.tmp`、确认/放弃接口与状态流转；未定位批注目前只记 issue 并继续生成 | 方案 §3.3:569/576、§4.4:827、§5:864、§7.1:931；`builder.py:29-176`、`epub_variant_service.py:420-470` | 在 `BuildResult` 增加 `requires_confirm` 与未定位占比计算；服务层按阈值把状态置 `needs_confirm` 并保留 `variant.epub.tmp`，确认时 `os.replace`，放弃时删除 |
| G2-05 | P1 | 完整性缺失 | 并发与超时未落地：每本书直接 `threading.Thread` 启动，没有 `EPUB_VARIANT_MAX_CONCURRENT` 全局并发槽、没有 `EPUB_VARIANT_TASK_TIMEOUT_SEC`、没有 `variant.busy`、没有取消事件与安全点检查；批量提交 N 本书会同时解包 N 个 ZIP | 方案 §7.3:962-970、§7.4:996；`epub_variant_service.py:246-253` | 引入 `ThreadPoolExecutor(max_workers=EPUB_VARIANT_MAX_CONCURRENT)` 与等待队列；任务内检查取消事件；超时写 `failed` 并清理 `.work` |
| G2-06 | P1 | 完整性缺失 / 安全 | 下载分派偏离方案：`variant=current` 分支在 `_download_cache` 之前直接 return，缓存键没有追加 `"current"`，响应没有 `Cache-Control: no-store`；并且因为绕过了 `_charge_download`，`ReadingStatsService.record_download` 不再被调用（该调用只在 `DownloadQuotaService.charge` 内），与 G1「下载统计保留」冲突 | 方案 §3.5:652、G1 决策「下载统计保留」；`handlers/book.py:2714-2731`、`:2734`、`download_quota_service.py:162` | 派生分支补 `no-store`；按 G1 保留统计：在跳过配额的情况下单独调用 `record_download`（或抽出 `charge(consume_quota=False)`），并补注册用户/访客/管理员三类用例 |
| G2-07 | P1 | 完整性缺失 | `derivedDownload` 字段不全：缺 `status` 与 `stale`，也没有原书 `(size, mtime)` / 哈希比对逻辑，管理员无法判断产物是否已过期于原书 | 方案 §3.5:654；`handlers/book.py:484-490` | 补 `status` 与 `stale`；`variant.json` 存 `sourceStamp`，详情读取时比对当前原书 |
| G2-08 | P1 | 生命周期缺失 | `variant.json` 与方案字段不符：缺 `stage`、`params`、`sourceStamp`、`operatorId`、`durationMs`、`outputBytes`、`finishedAt`；且只在成功/失败时写盘，运行中不写，重启后 `pending/running` 对账与「状态先写盘」无法成立 | 方案 §4.1:723-749、§5:864；`epub_variant_service.py:440-470` | 任务开始与每个阶段结束原子写 `variant.json`；补齐字段；启动时把残留 `running` 置 `failed` 并清 `.tmp`/`.work` |
| G2-09 | P1 | 安全 / 完整性缺失 | 请求体契约偏离：接受并直接使用 `request["profiles"]` 明文档案，而方案明确「请求体不接受批注、评论、档案的明文」；缺 `include.profiles`、`annotation.readerIds`、`annotation.minLength`、`limits.maxProfiles`、`avatars` 路径映射与 `operatorId`，取数也不复用 `SYNC_SHARED_NOTES_MAX_USERS` | 方案 §3.5.1:658-671、§6:889；`epub_variant_service.py:432-437`、`epub_annotation_source.py:24-70` | 删除明文 profiles 入口（只允许 `avatars` 覆盖路径）；补齐参数校验与上限；共享读者人数上限复用既有配置 |
| G2-10 | P1 | 完整性缺失 | 预检与开关缺失：未检测加密与固定版式、未限制原书 500MB 与产物 600MB、无 `EPUB_VARIANT_ENABLED` 总开关拦截、无严格 XHTML 校验；错误码用 `book.epub_missing`，方案为 `book.no_epub` | 方案 §3.6:680-692、§6.1:896-907；`builder.py:62-70`、`epub.py:170-205` | 补预检分支与对应错误码；`create_task` 前置开关判断返回 `epub_variant.disabled`；M2 用例加严格校验 |
| G2-11 | P1 | 完整性缺失 | 审计完全缺失：没有 `services/audit.py`，提交、确认、放弃、取消、下载派生文件均无 `mybooks.audit` 事件；DS-12 未落地 | 方案 §6:888、§8:1008-1009、§10:1053；代码中无该文件 | 新建 `audit.log_event`，覆盖方案列出的六类事件与字段（含 `operator_id`、`ip`、`result`） |
| G2-12 | P1 | 抽象不足 / 术语或交互不符 | DS-7/DS-8 结构偏离：未创建 `package.py`（打包与 OPF 注册混在 `epub.py`/`builder.py`）；未回写 `dcterms:modified`；`BuildResult` 缺 `requires_confirm`/`report`；`EpubExtensionBuilder.build` 是四参数而非方案的 `build(ExtensionBuildInput)` | 方案 §2.4:400-401、§3.3:554-570；`builder.py:29-176`、`epub.py:210-260` | 二选一：把打包拆到 `package.py` 并按 `ExtensionBuildInput` 收敛入口；或把当前分层的偏离写进方案并说明理由（`dcterms:modified` 不应省） |
| G2-13 | P1 | 完整性缺失 | DS-13 链路 A 整链未交付：`revisions.py`、`revision_builder.py`、`epub_revision_service.py`、`handlers/epub_revision.py` 均不存在，M4 的全部退出标准（备份、Calibre 覆盖、回滚、启动对账、`revision.running`）无法验证 | 方案 §11:1121-1138、DS-13 §2.4:406；`webserver/epub_extension/` 与 `services/` 文件清单 | 按 M4-1～M4-4 实施，或由领域专家把 DS-13 调整出本期范围并同步 §12 映射 |
| G2-14 | P2 | 完整性缺失 / 抽象不足 | 解析器接口与方案不符：`ParserSet.parse` 只接受 dict/list，不接受 §3.1 要求的 JSON `str`/`bytes`；没有 `RevisionParser`、`LocatorParser` 独立类；`MIN_ANCHOR_CHARS=4`、`weak_anchor`/`ambiguous` 标注未实现，短引文多处命中时直接取第一处 | 方案 §3.1:412-438、§3.2:460-481、§3.2.1:509-521；`parsers.py:17-100`、`locator.py:14-38` | 补 `str`/`bytes` 反序列化入口；补短引文消歧与 `weak_anchor` 标注；按需拆出 `LocatorParser` |
| G2-15 | P2 | 术语或交互不符 | 方案与 G1/实现三方不一致：§3.5/§5/§7.2/§7.3 仍写「取消并替换」「`variant.busy` 表示替换超时」，而 G1 已定「不打断、合并排队」且实现也是 `merged`/`queuePosition`；§6 要求把 `epub_variant` 加入 `update_task` 替换白名单，实际未加（加了会让多书互相覆盖），正确做法是按 `(service_type, book_id)` 复用；§10 阶段名 `preparing/rewriting/packing/verifying` 与实现 `collect/preflight/render/social/pack/validate` 不符 | 方案 §3.5:640、§5:864、§7.2:954、§7.3:965-967、§6:884、§10:1055；`epub_variant_service.py:23-33`、`background_service.py:120-137` | 更新方案为合并排队语义；白名单改为按书复用并在方案中写明；阶段枚举统一为一套（建议以实现的阶段名为准并写进 §10） |
| G2-16 | P2 | 完整性缺失 | 测试组织与映射无法核验：方案 §11.0 与 §12.2 列出 12 个测试文件及 A1-A41 的落点，实际只有 `tests/test_epub_extension_builder.py` 与 `tests/test_epub_variant_service.py`，A5-A10、A21、A26、A34、A35、A37 等没有可追溯用例 | 方案 §11.0:1060-1066、§12.2:1156-1170；`tests/` 实际文件 | 按映射补齐用例文件，或把 §12.2 收敛为现有两个文件并逐条标注 A 编号，确保每条验收可追溯 |

### 已核对通过项

- 零数据库变更成立：8 个提交未改 `webserver/models.py`，未新增表、字段与迁移，`book_hash` 解析与 `book_reading_stats` 未被触碰（方案 §4.2:752-759、DS-10）。
- 不带 `variant` 的原书下载行为未变：`parse_url_path` 的派生分支在任何缓存与配额逻辑之前返回，`_charge_download` 的变体短路只对 `_is_variant_download` 生效（`handlers/book.py:2686-2734`）；`tests/test_guest_download_quota.py` 回归通过。
- 引擎分层成立：`webserver/epub_extension/` 只依赖标准库与 `bs4`/Pillow，不 import Calibre、Tornado 或工具箱，符合「内部功能不挂 toolbox」的取舍（方案 §1.3:60）。
- 容器安全基线到位：ZIP 条目数、单条目大小、总解压量、压缩比、路径穿越、`mimetype` 首项 STORED、签名拒绝、`mybooks/` 冲突均有检查（`epub.py:13-15`、`:180-205`、`builder.py:62-70`）。
- 容量约束部分落地：`social.json` 24MB、头像单张 200KB 与总量 15MB 有实际校验（`social_assembler.py:121-123`、`social.py:9-11`）。
- 漂流瓶语义与 G1 一致：解析阶段按 `author` 后者覆盖前者，`stats.bottles` 与产物按去重后计数，`addressConsent` 强制，无任何落库与投放接口（`parsers.py:221-253`）。
- 未定位降级正确：引文找不到时写 `unlocated=true` 且不阻断整本生成（`builder.py:85-115`）。
- 产物正确性可用：真实《老人与海》与自包含样例均输出可被 `zipfile` 校验的 EPUB，含内联 `span`、章末脚注、`social.json`、`extension.json`、OPF 注册与 `anno.css`；同一章多条批注改为逐条重新定位，避免偏移失效。
- 后台进度可用：`BackgroundService` 新增 `SERVICE_TYPE_EPUB_VARIANT`，任务表与书锁进程内共享，后台线程使用独立 DB 会话；完成态带 `variantId`、`downloadUrl` 与统计，失败态带错误信息（`epub_variant_service.py:159-200`、`:264-330`）。
- 现有自动化测试稳定：`python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_guest_download_quota.py -q` 为 35 passed。

### 提交对照

| 提交 | 对应范围 | 评价 |
| --- | --- | --- |
| `c592accb` | M1/M2 纯引擎 | 主体完整；缺 `revisions.py`、`package.py`、`dcterms:modified`、短引文消歧 |
| `4c36a666` | 取数与产物存储 | 取数可用；缺 `AvatarResolver`、共享人数上限、明文 profiles 越界 |
| `cdd503a4` | 管理接口与下载分派 | 接口契约偏离，缺 `/current` 与确认/放弃/取消 |
| `25350996` | 下载 Mock 兼容 | 合理，回归通过 |
| `5abcccbd` | 后台会话隔离 | 合理，解决请求会话跨线程问题 |
| `9806cadf` | 本地冒烟脚本 | 合理，不依赖 cwd |
| `9aad7325` | 自包含样例 | 合理，覆盖多种批注与同人替换 |
| `eb2b9ba8` | 后台进度接入 | 方向正确；阶段名与方案不一致 |

### 复核记录（第 5 轮）

- 结论：不通过。P0 四项：A19 幂等命中、清理活跃保护、HTTP 状态机入口、`needs_confirm` 阈值路径；P1 九项集中在并发超时、下载统计与缓存头、`derivedDownload` 字段、`variant.json` 持久化、请求体契约、预检与开关、审计、DS-7/DS-8 结构、DS-13 未交付。
- 建议修复顺序：G2-02（先防数据被误删）→ G2-01、G2-03、G2-04（状态机与幂等）→ G2-06、G2-07、G2-08（下载与状态一致性）→ G2-09、G2-10、G2-11 → G2-05、G2-12、G2-13 → P2。
- 方案需同步升级 v0.6：按 G1 改写替换语义、统一阶段枚举、修正 §6 白名单表述、把接口路径与「无 DELETE」定稿；否则实现与文档会持续互相判错。
- 本轮未修改代码与方案，未执行 git 操作。

## 第 6 轮：G2 第 2 轮（修复复核）

- task-id：20261215-epub-extension
- 评审角色：架构师（当前会话模型 DeepSeek-V4.1-Flash，技能建议 V4 PRO；沿用用户指定继续）
- 被审产物：`artifacts/20261215-epub-extension/04-impl.md`、分支 `feature/epub` 提交 `d473b8e3`、`2a224b0d`、`c9efbfc7`、`1174fdcd`
- 方案基线：`document/design/EPUB派生版本与批注服务技术方案.md` v0.6（本轮由架构师同步 G1 决策与阶段/错误码，见文末「v0.6 落实记录」）
- 日期：2026-12-15
- 轮次：第 6 轮 / G2 第 2 轮

### 结论

需修改

无 P0：第 5 轮四项 P0 均已落地，既有下载契约、`book_hash` 与数据库零变更仍成立。3 项 P1 分别是 `include.profiles=false` 无效、`sourceModified` 链路缺失、原地修订未写 `span.mbk-rev`；均可在现有结构内修复，不涉及重新设计。

### 阻塞项

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行 / 编号） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| R2-01 | P1 | 完整性缺失 | `include.profiles=false` 只清空显式 `profiles` 与头像，解析器仍会为每个批注作者生成 `Profile`，产物照样写 `social.profiles`、昵称与作者引用，开关实际无效 | 方案 §3.5.1 `include.profiles`；`epub_variant_service.py:587-589`、`parsers.py:147-158`；04-impl 已在「剩余风险」承认 | 在 `ParserSet` 增加 `include_profiles`（或先清空作者昵称），为 false 时产物不写 `profiles`、不写 `nickname`/`avatar`，批注仅保留匿名作者；补用例断言 `social.profiles == []` 且批注仍可渲染 |
| R2-02 | P1 | 完整性缺失 | 原书修改时间未采集：`prepare`/`BuildOptions` 从不传 `source_modified`，`extension.json.book.sourceModified` 恒为空；EPUB 3 只更新了 `dcterms:modified`，没有把原值写入 `mybooks:source-modified`，M1-4 交付项未满足 | 需求 §6:`book.sourceModified` 必填、§10:1000；方案 M1-4；`epub_variant_service.py:591-603`、`:912-939`；`social_assembler.py:87-93`；`epub.py:130-136`、`package.py` 无该 meta | 从 Calibre `last_modified` 取值随 `BuildOptions.source_modified` 传入；EPUB 3 写 `dcterms:modified` 后补 `<meta property="mybooks:source-modified">原值</meta>`，EPUB 2 写 `name/content`；补断言 |
| R2-03 | P1 | 完整性缺失 | 链路 A 只做纯文本替换，未把替换文本包进 `span.mbk-rev mbk-rev--id-<rule id>`；方案模块表、DS-5 与 M1 退出标准均要求该结构，阅读端无法看到修订痕迹 | 方案 §1.2:46、§2.3:113、DS-5、M1 退出标准:1089；需求 §7.5:778-782；`revisions.py:84-113`（`node.replace_with(replaced)`） | 替换命中时按规则 id 包裹 `span.mbk-rev`，并处理与批注 span 的嵌套顺序（外层批注、内层修订）；补 M1 退出用例。若产品确定 v1 不做可见标记，需领域专家变更 A13/方案，不能只在 04 记为剩余风险 |

### 非阻塞建议

| 编号 | 严重度 | 类别 | 建议 | 依据 |
| --- | --- | --- | --- | --- |
| R2-04 | P2 | 性能 | 提交时无条件计算全书 `source_sha256`，两级校验省不掉 IO；应先比 `sourceStamp`，一致直接复用 `variant.json.sourceSha256` 计算指纹，仅不一致时读原书 | `epub_variant_service.py:591` 与 `:648-651`；方案 §7.2 两级校验 |
| R2-05 | P2 | 生命周期 | 取消运行中任务不清 `pending`，合并进来的待执行请求会在取消后继续启动，与 A41「取消运行任务时一并取消排队任务」不符 | `epub_variant_service.py:894`、`:1078-1101`；需求 A41 |
| R2-06 | P2 | 交互 | `discard` 只删文件与状态，未结束对应 `BackgroundTask`，管理端顶栏会长期停在 99%「等待确认」 | `epub_variant_service.py:1060-1076` |
| R2-07 | P2 | 抽象不足 | 派生下载分支写入 `_download_cache` 但该分支之后直接返回，缓存永远读不到；要么按缓存查一次，要么删掉写入 | `handlers/book.py:2722-2727` 与 `:2744-2748` |
| R2-08 | P2 | 完整性 | 回滚覆盖后没有校验恢复文件的哈希/大小，`apply` 有校验而回滚没有；Calibre 覆盖失败会静默写成 `rolled_back` | `epub_revision_service.py:505-529` 对比 `:468-474` |
| R2-09 | P2 | 抽象不足 | `EPUB_REVISION_MAX_RULES` 只在 handler 校验，`EpubRevisionService.submit/apply` 同步入口不设限，脚本或内部调用可绕过 | `handlers/epub_revision.py:52-53`、`epub_revision_service.py` `submit/apply` |
| R2-10 | P2 | 过度设计 | `PackageWriter.__init__` 接收 `issues` 但从未使用，属死参数 | `package.py:34-39` |
| R2-11 | P2 | 完整性 | 新增测试未覆盖取消、超时、全局并发槽与 `discard` 结束后台任务；R2-05/R2-06 无法回归 | `tests/test_epub_variant_service.py`、`tests/test_epub_revision_service.py` |
| R2-12 | P2 | 完整性 | `succeeded` 但产物文件被外部删除时，`derived_download` 仍返回 `downloadUrl`，详情与下载 404 不一致；建议详情先判文件存在并降级 | `epub_variant_service.py:463-481`、`handlers/book.py:2716-2720` |

### G2 逐项复核

| 编号 | 结论 | 证据 |
| --- | --- | --- |
| G2-01 | 通过 | `create_task` 命中判定与两级来源校验（`epub_variant_service.py:642-656`）；用例 `test_create_task_hits_identical_input`、`test_create_task_rebuilds_after_content_change` |
| G2-02 | 通过 | `VariantStore.cleanup/boot_cleanup`（`:228-326`）、`.trash` 原子改名（`:202-211`）、清理器活跃集合（`:340-384`）；用例 `test_store_cleanup_skips_active_books`、`test_boot_cleanup_reconciles_running_state` |
| G2-03 | 通过 | 复数路径与 `/current`、confirm/discard/cancel（`handlers/epub_variant.py:20-83`），`GET` 无任务 404，无 DELETE |
| G2-04 | 通过 | `BuildResult.requires_confirm`（`models.py:260`）、阈值判定（`builder.py:189`）、`.tmp` 保留与 `confirm` 转正（`epub_variant_service.py:1025-1058`）；用例 `test_needs_confirm_confirm_and_discard` |
| G2-05 | 通过（P2 见 R2-05） | 全局执行器、超时与取消安全点（`epub_variant_service.py:439-445`、`:866-872`） |
| G2-06 | 通过 | 派生下载 `no-store`、缓存键加 `"current"`、`consume_quota=False` 且访客不扣次数（`handlers/book.py:2722-2734`、`_charge_download`）；三个下载用例 |
| G2-07 | 通过 | `derived_download` 固定字段与 `stale`（`epub_variant_service.py:463-488`） |
| G2-08 | 通过 | 任务开始与阶段切换写 `variant.json`，字段齐全（`:658-700`、`:941-968`），启动对账（`:257-300`） |
| G2-09 | 部分通过（P1 R2-01） | 明文入口已删、`readerIds/minLength/limits/avatars/operatorId` 与 `SYNC_SHARED_NOTES_MAX_USERS` 已接（`:60-110`、`:606-640`）；`include.profiles` 仍无效 |
| G2-10 | 通过 | 加密/固定版式/大小/开关/`book.no_epub`（`builder.py:210-232`、`settings.py:193`）、严格 XHTML（`validation.py:99-126`）；三个预检用例 |
| G2-11 | 通过 | `services/audit.py:8`，提交/命中/确认/放弃/取消/下载/修订/回滚均有事件 |
| G2-12 | 通过（P2 见 R2-10） | `package.py`、`build(ExtensionBuildInput)`（`builder.py:33`）、`dcterms:modified`（`epub.py:130-136`）、`BuildResult.report` |
| G2-13 | 部分通过（P1 R2-03） | 备份、覆盖后哈希校验、回滚、日志、后台执行、启动对账、按书互斥、超时与四个接口均已落地（`epub_revision_service.py`、`handlers/epub_revision.py:34-77`、`main.py:477-481`）；缺 `span.mbk-rev` |
| G2-14 | 部分通过 | `parse` 接受 `str`/`bytes`（`parsers.py:36-53`）、`weak_anchor`/`ambiguous` 已标（`:64`、`locator.py`）；未拆独立 Parser 类，按 P2 接受 |
| G2-15 | 通过 | 方案 v0.6 已同步合并排队、派生下载不占配额、阶段枚举、错误码与同书互斥；实现按 `(service_type, book_id)` 复用后台任务 |
| G2-16 | 部分通过 | 关键回归已补（A19、清理保护、needs_confirm、下载统计、回滚/对账、预检）；方案已将测试文件归并为三个并登记映射；R2-11 仍需补取消/超时/并发用例 |

### 已核对通过项

- 既有契约未破坏：不带 `variant` 的下载路径、`book_hash` 解析、`book_reading_stats`、数据库表结构均未改。
- 零方案外依赖：新增模块只用标准库与既有 `bs4`/Pillow；引擎层不 import Calibre/Tornado。
- 注释符合规则：新增代码无解释性注释，仅有必要的模块边界结构。
- 开关默认关闭，管理接口与清理器不会在未启用时运行；派生与修订按书互斥（`epub_variant_service.py:514-517`、`epub_revision_service.py:276-280`）。
- 独立验证：`python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_epub_revision_service.py tests/test_guest_download_quota.py -q` 为 52 passed。

### 本轮方案变更（架构师）

- 方案升级 v0.6：§1.2/§2.3/§3.4/§3.5/§3.5.1/§3.6/§4.1/§5/§6/§7.2/§7.3/§8/§9/§10/§11 按 G1 决策与实现同步；错误码补 `params.reader_not_found`、`variant.canceled/timeout/failed`、`revision.too_many_rules/too_many_matches/timeout`。
- DS-5 收敛为「只输出命中统计，不输出偏移映射」（Q18 不消费），`span.mbk-rev` 保留为必需。
- 测试文件在 M1-5/M2-4 归并为现有三个文件，A/DS 映射由 04-impl 维护。

### 复核记录（第 6 轮）

- 结论：需修改。P0 清零；P1 三项（R2-01/02/03）集中在请求契约生效、协议必填字段与修订可见标记。
- 修复顺序：R2-01、R2-02（改动小、直接影响产物正确性）→ R2-03（需要处理 span 嵌套与用例）→ R2-05/R2-06/R2-08（状态与回滚一致性）→ 其余 P2。
- 本轮只读代码并同步技术方案，未改业务代码，未执行 git 操作；04-impl 需在修复后更新完成项与提交记录，再进入第 7 轮复核或转测试专家。

## 第 7 轮：G2 第 3 轮（R2 修复复核）

- task-id：20261215-epub-extension
- 评审角色：架构师（当前会话模型 DeepSeek-V4.1-Flash，技能建议 V4 PRO；沿用用户指定继续）
- 被审产物：`artifacts/20261215-epub-extension/04-impl.md` R2 段、提交 `0f81b6f0`、`bc21833b`
- 方案基线：`document/design/EPUB派生版本与批注服务技术方案.md` v0.6（本轮补充 `include.profiles` 的脚注匿名与互斥说明）
- 日期：2026-12-15
- 轮次：第 7 轮 / G2 第 3 轮

### 结论

需修改

无 P0；R2 的 3 项 P1 中 R2-02、R2-03 已闭环，R2-01 只修了 `social.json`，正文脚注仍泄漏真实昵称。另发现 4 项 P2，可在同一次修复内处理。

### 阻塞项

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行 / 编号） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| R3-01 | P1 | 隐私 / 完整性 | `include.profiles=false` 时 `social.json` 已匿名，但生成正文时仍把完整 `profile.id → nickname` 传给批注渲染器，章末 `mbk-note` 写出真实昵称；实测产物包含「阿澈 · 2026-11-20」 | `builder.py:139-143`（`render_chapter` 传全量昵称）、`annotations.py:73-80`；`social_assembler.py:29-30` 只拦评论/漂流瓶 | 关闭档案时渲染器只收到空昵称映射（或统一「匿名读者」）；补用例断言产物章节不含任何真实昵称且脚注仍保留时间与留言 |

### 非阻塞建议

| 编号 | 严重度 | 类别 | 建议 | 依据 |
| --- | --- | --- | --- | --- |
| R3-02 | P2 | 测试 | `sourceModified` 只测了 builder 选项，未覆盖 service 从 Calibre 取 `last_modified` 的接线；当前 FakeCalibre 无该字段，接线回退未被验证 | `epub_variant_service.py:607`、`:1142-1146`、`tests/test_epub_variant_service.py` |
| R3-03 | P2 | 交互 | `discard` 结束后台任务时传入的最小 state 没有 `bookId`/标题，`_service_item` 生成「《》派生版」，仅影响文案 | `epub_variant_service.py:1083-1087`、`:763-787` |
| R3-04 | P2 | 健壮性 | 回滚后的哈希校验依赖 `_format_path` 解析成功；解析返回空时直接跳过校验并写 `rolled_back`，与「回滚必须校验」不一致 | `epub_revision_service.py:536-539` |
| R3-05 | P2 | 测试隔离 | `test_executor_respects_concurrency_config` 把类级 `_executor` 置空并建成 1 worker，后续用例共享该执行器，存在测试间污染 | `tests/test_epub_variant_service.py` 该用例 |
| R3-06 | P3 | 文档 | `include.profiles` 与评论/漂流瓶的互斥关系先前未写入方案；本轮已补 §3.5.1，04-impl 也应同步该语义 | 方案 §3.5.1:665 |

### R2 逐项复核

| 编号 | 结论 | 证据 |
| --- | --- | --- |
| R2-01 | 部分通过（P1 R3-01） | `social.profiles=[]`、批注无 `author`、`stats.profiles=0` 已实测；评论/漂流瓶冲突返回 `params.profiles_required`；脚注昵称仍泄漏 |
| R2-02 | 通过 | 实测 EPUB 3 产物含 `prefix="mybooks: …"`、`<meta property="mybooks:source-modified">原值</meta>`、`dcterms:modified` 为构建时间；`extension.json.book.sourceModified` 与选项一致 |
| R2-03 | 通过 | 同一文本节点两次命中实测输出两个 `span.mbk-rev mbk-rev--id-rv-0009`，非命中文本保持原节点；用例断言 `mbk-rev--id-rv-0001/0002` |
| R2-04 | 通过 | `prepare` 先比 `sourceStamp`，一致复用记录哈希（`epub_variant_service.py:594-600`）；同尺寸同 mtime 的极端场景按方案接受 |
| R2-05 | 通过 | 取消先清 `pending` 再置事件（`:1103-1104`），用例覆盖 queued 分支 |
| R2-06 | 通过（P2 R3-03） | `discard` 读取并结束 `backgroundTaskId`（`:1078-1087`），用例断言传入 `canceled` |
| R2-07 | 通过 | 派生下载分支不再写无用缓存；用例改为断言缓存键不存在 |
| R2-08 | 通过（P2 R3-04） | 回滚覆盖后按 `sourceSha256` 校验（`:536-539`） |
| R2-09 | 通过 | `submit/apply` 走 `_parse_rules`，超限返回 `revision.too_many_rules` |
| R2-10 | 通过 | `PackageWriter` 构造参数缩减为 `(archive, opf, options)` |
| R2-11 | 部分通过（P2 R3-05） | 新增取消/超时/discard/规则上限/并发用例；执行器用例存在全局状态污染 |
| R2-12 | 通过 | `derived_download` 在产物缺失时返回 `None`，与下载 404 一致 |

### 已核对通过项

- 独立复跑：`python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_epub_revision_service.py tests/test_guest_download_quota.py tests/test_lite_download_chunk.py tests/test_download_sign.py -q` 为 65 passed；`python3 webserver/test/epub_variants/run_sample.py` 生成产物通过 ZIP 校验。
- `social.json` 校验器要求 `author` 必须存在于 `profiles`；关闭档案后批注去掉 `author`，未触发 `social.author_missing`。
- EPUB 3 的 `mybooks:` 前缀只写一次，未与原书前缀冲突；EPUB 2 走 `name/content`，两种模式都有用例覆盖。
- 修订 DOM 结构与文本内容均正确，`dcterms:modified` 同步更新；修订规则上限下沉后 handler 与 service 行为一致。
- 未发现新增方案外依赖、无关改动或破坏既有下载/统计契约的变更。

### 复核记录（第 7 轮）

- 结论：需修改。仅剩 R3-01 一项 P1，修复点集中在 `builder.py` 传给批注渲染器的昵称映射。
- 修复顺序：R3-01 → R3-04（回滚校验不得静默跳过）→ R3-02/R3-03/R3-05 测试与文案。
- 本轮只读代码与实测产物，并同步方案 `include.profiles` 语义，未改业务代码、未执行 git 操作；修复后进入第 8 轮复核，或对 R3-01 修复做定点复核后转测试专家。

## 第 8 轮：G2 第 4 轮（R3 修复复核）

- task-id：20261215-epub-extension
- 评审角色：架构师（当前会话模型 DeepSeek-V4.1-Flash，技能建议 V4 PRO；沿用用户指定继续）
- 被审产物：`artifacts/20261215-epub-extension/04-impl.md` R3 段、提交 `475274fa`、`0e603806`
- 方案基线：`document/design/EPUB派生版本与批注服务技术方案.md` v0.6
- 日期：2026-12-15
- 轮次：第 8 轮 / G2 第 4 轮

### 结论

通过

R3 的 1 项 P1 与 5 项 P2 已闭环；本轮未发现新的 P0/P1。G2 关闭，可进入测试计划、脚本与执行（05/06）。

### R3 逐项复核

| 编号 | 结论 | 证据 |
| --- | --- | --- |
| R3-01 | 通过 | `builder.py:102-107` 关闭档案时 `profile_names={}`；实测产物 `social.profiles=[]`、批注无 `author`、章节与 `social.json` 均不含真实昵称，脚注 meta 仅剩 `2026-11-20`；默认开启档案时仍为 2 个档案且昵称保留，无回归；用例新增昵称泄漏断言 |
| R3-02 | 通过 | `test_prepare_passes_source_modified_and_reuses_stamp` 覆盖 Calibre `last_modified → sourceModified` 与 stamp 命中复用哈希；实测 `2026-11-01T08:00:00+00:00` |
| R3-03 | 通过 | `epub_variant_service.py:1083-1091` 结束后台任务时带 `bookId` 与标题；用例断言 `bookId=8502` |
| R3-04 | 通过 | `epub_revision_service.py:536-539` 路径缺失/哈希不一致均抛 `revision.verify_failed`；用例断言日志保持 `succeeded`，可重试 |
| R3-05 | 通过 | 执行器用例 `finally` 中 `shutdown`，不再污染后续用例 |
| R3-06 | 通过 | 方案 §3.5.1 与 04-impl 已写明 `include.profiles` 与评论/漂流瓶互斥、脚注匿名 |

### 独立验证

```bash
python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py tests/test_epub_revision_service.py tests/test_guest_download_quota.py tests/test_lite_download_chunk.py tests/test_download_sign.py -q
# 67 passed
```

- 匿名产物实测：`profiles=[]`、批注键无 `author`、昵称泄漏为 False、脚注仅日期。
- 默认产物实测：`profiles=2`、章节保留昵称，匿名开关未影响默认路径。
- 昵称出口扫描：引擎内只剩 `builder.py:104` 一处受开关控制，解析器仅做去重键与模型赋值。

### 遗留项（不阻塞 G2，转测试与运维跟踪）

| 编号 | 内容 | 处理方 |
| --- | --- | --- |
| G2-R1 | 修订日志/备份未接入删书级联清理 | 后续迭代 |
| G2-R2 | `EPUB_VARIANT_ENABLED` / `EPUB_REVISION_ENABLED` 默认关闭，部署需显式开启 | 运维/部署说明 |
| G2-R3 | `needs_confirm` 等待期间后台任务停在 99%，仅 `progress_data.stage` 区分 | 前端/测试接受 |
| G2-R4 | 回滚校验失败时日志仍为 `succeeded`，允许重试；需在测试用例中覆盖失败后重试路径 | 测试专家 |

### 复核记录（第 8 轮）

- 结论：通过。P0/P1 清零，R2/R3 修复均有测试或实测证据。
- 下一阶段：测试专家按 05-test-plan.md 编写并执行验收，覆盖管理接口契约、匿名产物、回滚失败重试、清理器与下载统计；之后由领域专家终验。
- 本轮只读代码与实测产物，未改业务代码、未执行 git 操作。



## 第 9 轮：G2 第 5 轮（v0.7 管理端内联写回）

- 评审对象：提交 `96bb8cfd feat(epub): write annotations and bottles back into library epub`
- 方案基线：`document/design/EPUB派生版本与批注服务技术方案.md` §15.1-§15.9
- 说明：本轮只读已提交代码与测试，不依赖 04 的自述；未改业务代码。

### 结论

需修改

3 项 P1、6 项 P2。合并/漂流瓶主链路、三态缓存、备份覆盖与错误码已落地；阻塞点集中在审计契约、写回前并发复检、阶段枚举与两处交互/契约不一致。

### 阻塞项

| 编号 | 严重度 | 类别 | 问题 | 依据（文件:行） | 修改要求 |
| --- | --- | --- | --- | --- | --- |
| G2-17 | P1 | 审计契约 | 操作专属审计只记 `result="queued"`；成功时落的是通用 `revision.apply`，不含 `op`、批注/漂流瓶条数与耗时，与 §15.8「每次操作写一条含结果、条数、耗时」不符 | `services/epub_inplace_service.py:135-142`、`:185-192`；`services/epub_revision_service.py:533-541` | 成功/失败各补一条 `epub_inplace.annotation_merge` / `epub_inplace.bottle_write`，带 `op`、`result`、条数、`durationMs`；或在通用审计里透出 `op` 与 `summary` |
| G2-18 | P1 | 并发 | 覆盖前未复检源文件戳/哈希：备份在构建前，`_overwrite` 直接覆盖，构建期间 Calibre 侧替换会被静默丢弃；`bottles()` GET 提取不持按书锁，可与写回任务交叉写缓存 | `epub_revision_service.py:470-522`（备份→构建→覆盖无复检）；`epub_inplace_service.py:242-268`（无 `lock_for`） | 覆盖前比对 `(size, mtime)` 与备份来源一致，不一致中止并回滚；读侧提取在锁内或写入前二次比对戳 |
| G2-19 | P1 | 交互一致性 | 阶段枚举与 §15.2 不一致：无 `strip`，`preflight/social/validate` 折叠成 `merge/pack`；前端只显示不确定进度条，没有「备份/合并/剥离/写入正文/打包/覆盖/完成」 | `services/epub_inplace_service.py:39-44`；`components/EpubAnnotationMergeDialog.vue:18-21`；`components/EpubBottleDialog.vue:24` | 二选一：补齐 `strip` 等阶段并让对话框按 `backgroundTask` 阶段显示；或由架构师把 §15.2 改成折叠后的枚举并同步文案 |

### 非阻塞建议

| 编号 | 严重度 | 问题 | 依据 |
| --- | --- | --- | --- |
| G2-20 | P2 | 单次写入静默截断到 100 条漂流瓶，丢弃数量既不回报也不进审计 | `services/epub_inplace_service.py:603` |
| G2-21 | P2 | 文件有 `social.json` 但缺 `extension.json` 时走最小改写，`_updated_extension` 用兜底值拼元数据，`generator`、`book.title` 等协议必填项缺失 | `services/epub_inplace_service.py:318`、`:839-870` |
| G2-22 | P2 | 添加漂流瓶对话框没有头像控件，固定使用当前管理员头像，与 §15.6.1「头像可填站内头像」不符 | `components/EpubBottleDialog.vue:133-135`；`components/EpubBottleAddDialog.vue` 无 avatar 字段 |
| G2-23 | P2 | GET 契约新增 `annotations`、`chapters`，缓存对象同样多这两个键，方案 §15.6.2 未记录 | `services/epub_inplace_service.py:734-763`；方案 §15.6.2 |
| G2-24 | P2 | 未实现 `inplace.unsupported`，固定版式/加密等预检直接抛引擎错误码，§15.7 错误码表与实际返回不一致 | `handlers/epub_inplace.py:19-28`；`epub_extension/builder.py:260` |
| G2-25 | P2 | 合并写回后不刷新 `items.bottles`（只有漂流瓶写回走 `_after_apply`），回滚也不刷新；当前依赖戳失配在下次 GET 自愈 | `services/epub_inplace_service.py:427-442`；`epub_revision_service.py:624-628` |

### 已核对通过项

| 项 | 证据 |
| --- | --- |
| 菜单可见性与 owner 原项隔离 | `pages/book/_bookid.vue:242`、`:293-299`；对话框按 `canInlineEpub` 挂载 `:369-370` |
| 覆盖=所选范围快照、追加按 noteId 去重、作者信息开关只作用于新批注 | `services/epub_inplace_service.py:481-586`；`tests/test_epub_inplace_annotations.py` 4 个用例通过 |
| 漂流瓶写回只替换 bottles，XHTML 零改动，annotations/reviews/profiles 保留 | `services/epub_inplace_service.py:315-436`；`tests/test_epub_inplace_bottles.py::test_bottle_write_keeps_existing_annotations` |
| `items.bottles` 三态与 `{}` 仅查条目名 | `services/epub_inplace_service.py:242-268`、`:668-732`、`:801-838`；`models.py:567`；`services/async_service.py:184` |
| 错误码 `inplace.disabled/busy/no_target/reader_invalid/no_annotations` | `services/epub_inplace_service.py:87-111`、`:444-479`；`handlers/epub_inplace.py:19-28` |
| 既有扩展放行、剥离旧标记、孤儿头像清理与 manifest 去重 | `epub_extension/builder.py:108`、`:178-179`、`:234-241`；`epub_extension/package.py:45-56`、`:74-75`；`social_assembler.py:50` |
| 回滚复用修订链路（备份、哈希校验、日志） | `epub_revision_service.py:502-521`、`:624-628` |

### 独立验证

```bash
python3 -m pytest tests/test_epub_inplace_annotations.py tests/test_epub_inplace_bottles.py \
  tests/test_epub_extension_builder.py tests/test_epub_revision_service.py tests/test_epub_variant_service.py -q
# 52 passed
```

- `tests/test_epub_inplace_api.py` 无法在本机执行：环境缺 `calibre.db`，HTTP harness 整体不可用（既有问题），转测试环境执行。
- UI 只做代码级检查；渲染态检查需要可运行实例与 `impeccable detect --cdp`，本轮无证据，转测试阶段。

### 复核记录（第 9 轮）

- 结论：需修改。G2-17/G2-18/G2-19 修完并补测试后复核；P2 可一并处理或在 04 中登记为已知偏离。
- 下一阶段：开发工程师修复后回第 9 轮复核；之后进测试专家（05/06）。

## 第 10 轮：G2 第 6 轮（G2-17/18/19 修复复核）

- 评审对象：工作区修复（基线 `96bb8cfd`）
- 方案基线：`document/design/EPUB派生版本与批注服务技术方案.md` v0.7（本轮由架构师同步）
- 说明：本轮只读代码、测试与方案，独立复核；未改业务代码。

### 结论

通过

P1 清零：G2-17、G2-18、G2-19 均有代码与用例证据。G2-23 由架构师同步到方案 v0.7 后关闭。剩余 1 项 P2、3 项 P3 为非阻塞建议。

### P1 逐项复核

| 编号 | 结论 | 证据 |
| --- | --- | --- |
| G2-17 | 通过 | 成功走 `_audit_apply`（`epub_revision_service.py:584`），子类写入 `epub_inplace.annotation_merge` / `epub_inplace.bottle_write`，带 `op/scope/mode/write_profiles/annotations/bottles/skipped/dropped/duration_ms/result_sha256`（`epub_inplace_service.py:491-511`）；失败在 `_fail_log` 补同名事件与 `duration_ms`（`:513-529`）；`test_merge_records_stage_and_operation_audit` 断言 op、条数、耗时与 `stage=done`/`progress=100` |
| G2-18 | 通过 | 备份时记录 `sourceStamp`（`epub_revision_service.py:512-517`），覆盖前 `_source_unchanged` 比对，失败为 `revision.source_changed`（`:549-555`、`:334-337`）；`_run_apply`/`_run_rollback` 持按书锁（`:452-455`、`:463-466`）；提取侧前后两次取戳且同书任务运行时不写缓存（`epub_inplace_service.py:282-290`）；`test_merge_aborts_when_source_changed_during_build` 验证文件未被覆盖 |
| G2-19 | 通过 | builder 剥离模式上报 `strip`（`epub_extension/builder.py:108-112`）；`STAGE_MAP` 增加 `strip`，`_progress` 节流把 `stage/progress/stageAt` 写进修订日志（`epub_revision_service.py:389-418`），完成后清理内存态（`:420-423`）；两个对话框按 `log.stage` 显示文案 + 百分比进度（`EpubAnnotationMergeDialog.vue:19-22,186-190`、`EpubBottleDialog.vue:28-32,169-173`）；三语文案齐全 |

### P2/P3 处理复核

| 编号 | 结论 | 证据 |
| --- | --- | --- |
| G2-20 | 通过 | `MAX_BOTTLE_BATCH=100`，超限记警告并在响应 `entries/dropped`、`summary.dropped`、审计 `dropped` 回报（`epub_inplace_service.py:47-48,182-216,700-705`）；`test_bottle_batch_reports_dropped_entries` |
| G2-21 | 通过 | 有 `social.json` 缺 `extension.json` 拒写 `bottle.file_invalid`（`:325-331`），兜底补 `generator`/`book.title`（`:963-969`）；`test_bottle_write_rejects_social_without_extension` |
| G2-22 | 通过 | 添加对话框有头像预览与「写入我的头像」开关（`EpubBottleAddDialog.vue:37-59,161`），服务端按 `useAvatar` 派生档案且关闭时不写 `avatar`（`epub_inplace_service.py:712-716`）；`test_bottle_profile_skips_avatar_when_disabled` |
| G2-23 | 通过（文档） | 方案 v0.7 已补 `items.bottles` 缓存对象与 `GET /epub-bottles` 的 `annotations`/`chapters`，并写明缺 `extension.json` 拒写、覆盖前复检与提取侧二次比对 |
| G2-24 | 通过 | `epub.encrypted/fixed_layout/signed` 包装为 `inplace.unsupported(422)`（`epub_inplace_service.py:47,97-99,323,381`）；`test_unsupported_layout_maps_to_inplace_error` |
| G2-25 | 通过 | 写回后按 social 刷新缓存，无瓶写 `{}`（`:472-479`）；回滚后 `_after_rollback` 重建（`:481-489`、`epub_revision_service.py:623-629`）；`test_bottles_cache_reset_after_rollback` 与合并后缓存为 `{}` 断言 |

### 非阻塞建议（转后续迭代）

| 编号 | 级别 | 内容 | 依据 |
| --- | --- | --- | --- |
| G2-26 | P2 | `file_stamp` 的 mtime 取整数秒，同一秒内同尺寸改写理论上可漏检；建议覆盖前追加 `sha256` 比对或改用 ns 精度 | `epub_variant_service.py:58-63`、`epub_revision_service.py:334-337` |
| G2-27 | P3 | `_refresh_bottles` 重复三次 `stat`，日志里也重复调用；可缓存一次戳 | `epub_inplace_service.py:282-290` |
| G2-28 | P3 | 失败路径写日志时用本地 dict，会丢掉 `stage/progress` 字段；前端在失败前最后一次轮询已拿到阶段，影响可接受 | `epub_revision_service.py:593-610` |
| G2-29 | P3 | 同昵称开/关头像会得到两个档案（`#noavatar` 派生 id）；展示昵称一致，可接受 | `epub_inplace_service.py:713` |

### 独立验证

```bash
python3 -m pytest tests/test_epub_inplace_annotations.py tests/test_epub_inplace_bottles.py \
  tests/test_epub_extension_builder.py tests/test_epub_revision_service.py tests/test_epub_variant_service.py -q
# 59 passed
```

- 新增用例 10 个（annotations 4、bottles 3、其余为原有），覆盖阶段/审计、源文件变更中止、回滚缓存、批量丢弃、缺 extension、头像开关、不支持映射。
- `tests/test_epub_inplace_api.py` 仍需具备 calibre 依赖的环境执行；渲染态 UI 检查同样需可运行实例。

### 复核记录（第 10 轮）

- 结论：通过，G2 门禁关闭。剩余 G2-26～G2-29 为非阻塞，登记到 04 的「已知问题」由后续迭代处理。
- 下一阶段：测试专家按 05-test-plan.md 执行验收（重点：真实 HTTP 契约、并发写回与提取、回滚失败重试、渲染态 UI），出 06-test-report 后交领域专家 G3。
- 本轮只读代码与测试，仅修改技术方案文档（v0.7 同步），未改业务代码、未执行 git 操作。

## 2026-12-18 漂流瓶 guid / writerKey 实现 review

- 输入：`04-impl.md` 2026-12-18 段、实际代码与测试、`EPUB扩展协议需求说明.md` §8.4。
- 结论：通过（G2），无阻塞项；以下为非阻塞改进项。

### 核对结果

- 数据模型：`Reader.guid` 独立列与迁移到位（`webserver/models.py:99`、`models.py:157-169`、`models.py:1662`、`async_service.py:251-255`），未放入 `extra`，不会随历史记录裁剪或接口下发泄露。
- 标识生成：`bottle_writer_key` 使用 `sha256("epub-bottle|{book_id}|{guid}")[:16]`（`epub_inplace_service.py:74-75`）；写入时从 `operator_id` 懒补 `guid`（`epub_inplace_service.py:1024-1061`），原始 `guid` 不进入 EPUB。
- 替换逻辑：`_bottle_entries` 同批同用户后者覆盖（`epub_inplace_service.py:743-769`），`_merge_bottles` 按 `writerKey` 替换并清理重复旧项（`epub_inplace_service.py:920-957`）；不同 `writerKey` 与无 `writerKey` 历史瓶保留。
- 解析/序列化：`Bottle.writer_key` 已贯通解析与 `social.json` 输出（`webserver/epub_extension/models.py:143-160`、`parsers.py:268-278`），新文件路径与已有 extension 重写路径均有测试覆盖。
- 验证：相关 48 项通过；实现说明与测试一致，未发现过度设计、隐私回归或规范违背。

### 非阻塞改进项

1. [P3][其他] `_reader_guid` 回填后重新查询同一 session 对象，若未来 session 配置 `expire_on_commit=False`，可能读到旧 `guid`；建议使用 `db.refresh(reader)` 或 `populate_existing()`（`epub_inplace_service.py:1042-1049`）。当前生产 `expire_on_commit` 为默认 `True`，不影响现有行为。
2. [P3][完整性] 用户更换昵称后旧瓶被替换，但 `social.json` 的旧 profile 未按引用清理，多次换名会累积无引用档案；建议在 `_rewrite_bottles` 合并后按 `annotations + bottles + reviews` 引用集合裁剪（`epub_inplace_service.py:400-403`）。
3. [P3][交互一致] 前端 `EpubBottleDialog` 仍支持一次添加多条待写入，提交后同一用户仅保留最后一条；建议后续限制单用户只保留一条待写入或在界面提示，避免“添加多条只保存最后一条”的预期偏差（`app/src/components/EpubBottleDialog.vue`）。
4. [P3][文档一致] 协议文档 §15 仍存在“地址必填”与 §8.4 可选地址口径不一致的旧条目（`EPUB扩展协议需求说明.md:1021`、`:1070`），需后续同步。

- 下一步：可进入测试专家阶段或由用户决定是否处理上述非阻塞项；本轮未改业务代码、未执行 git 操作。
