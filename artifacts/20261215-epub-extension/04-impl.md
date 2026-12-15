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

- `revisions.py` 与链路 A 原地修订、备份、回滚、Calibre 覆盖。
- 跨段落最多 20 片段、链接内引用位置优化、全局批注多脚注去重的完整边界。
- CFI 解析、`chapterIndex + position` 的完整回退链。
- 取消/确认/放弃接口、全局并发上限、超时、重启恢复、按书互斥与严格 compare-and-set。
- `derivedDownload.stale` 与原书哈希两级判定；当前只返回基础字段。
- 远程头像下载与 SSRF 防护；当前仅读取站内本地头像。
- 审计、后台设置白名单。
- 测试专家验收、架构师 G2 review。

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
