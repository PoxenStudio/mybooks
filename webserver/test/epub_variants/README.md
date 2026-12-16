# EPUB 派生合成本地样例

用一份固定的批注/漂流瓶/评论 JSON 对样书 `sample.epub` 做一次派生合成，输出可直接用阅读器打开的文件，用于手工验证引擎链路（解析 → 定位 → 改写 XHTML → 写 `mybooks/` → 打包 → 自检）。

不需要数据库、Calibre 或 Web 服务，只依赖仓库本身的 Python 环境。

## 快速开始

在仓库根目录执行：

```bash
python3 webserver/test/epub_variants/run_sample.py
```

脚本会：

1. 读取 `sample.epub` 与 `sample_payload.json`；
2. 输出 `output/sample-variant.epub`（`output/` 已在 `.gitignore` 中）；
3. 打开产物做自检，并打印统计、`variantId`、SHA256 与问题列表。

成功后末尾会打印：

```
输出文件: .../webserver/test/epub_variants/output/sample-variant.epub
统计: {"annotations": 6, "bottles": 2, "reviews": 2, "profiles": 3, "unlocated": 1, "fragments": 5, ...}
检查: {"entries": 9, "inlineMarkup": 5, "annotations": 6, "bottles": 2, "reviews": 2, ...}
问题列表（1 条）:
  - [warning] annotation.unlocated: 引文无法定位，转入未定位列表 (an-missing0001)
```

样书预期结果：

- 6 条批注进入 `social.json`，其中 5 条成功内联，1 条故意写错引文后进入未定位列表，不阻断生成；
- `bookmark` 类型被跳过；
- 同一作者的漂流瓶只保留最新一条，最终 2 条；
- 只有 `approved` 评论进入产物，`pending` 被过滤，最终 2 条。

## 参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--epub` | 本目录 `sample.epub` | 源 EPUB，可换成任意 EPUB 3 或 EPUB 2 文件 |
| `--payload` | 本目录 `sample_payload.json` | 批注/漂流瓶/评论 JSON |
| `--output` | `output/<源文件名>-variant.epub` | 产物路径 |
| `--book-id` | `8502` | 写入 `extension.json` 的书籍 ID |
| `--label` | `本地派生测试版` | 产物标签，会出现在 `extension.json` |

换一本书验证：

```bash
python3 webserver/test/epub_variants/run_sample.py \
  --epub "/path/to/book.epub" \
  --payload /path/to/payload.json \
  --output /tmp/book-variant.epub \
  --book-id 1234
```

`--payload` 可参考 `sample_payload.json` 的字段：`profiles`、`annotations`、`bottles`、`reviews`；`locator.href` 要相对 OPF 目录（样例为 `OEBPS/Text/ch1.xhtml`），`quote.text` 必须能在对应章节文本中找到。

## 检查产物

```bash
unzip -l webserver/test/epub_variants/output/sample-variant.epub
unzip -p webserver/test/epub_variants/output/sample-variant.epub mybooks/social.json | python3 -m json.tool
```

再用 Apple Books、Calibre 或 MyReader 打开产物，确认高亮、脚注、章末批注与漂流瓶展示正常。

## 与自动化测试的关系

本目录只做人工冒烟；引擎回归在仓库测试里：

```bash
python3 -m pytest tests/test_epub_extension_builder.py tests/test_epub_variant_service.py -q
```

服务层与写回接口的用例：

```bash
python3 -m pytest tests/test_epub_inplace_annotations.py tests/test_epub_inplace_bottles.py -q
```

HTTP 契约用例 `tests/test_epub_inplace_api.py` 需要具备 Calibre 依赖的运行环境。

## 常见问题

- `ModuleNotFoundError: webserver`：脚本会把仓库根加入 `sys.path`，通常是从仓库外复制脚本单独执行导致；在本仓库内执行即可。
- `EPUB 不存在` / `JSON 不存在`：`--epub`、`--payload` 传了相对路径时会按当前工作目录解析，建议用绝对路径。
- 批注全部进入未定位列表：`locator.href` 与 OPF 目录不匹配，或 `quote.text` 与章节文本不一致（跨段落或含标签会被拆散）。
