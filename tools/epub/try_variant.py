import argparse
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.epub import EpubArchive
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput
from webserver.epub_extension.xhtml import TextIndex, XhtmlDocument


def pick_quote(source: Path) -> tuple[str, str]:
    with EpubArchive(source) as archive:
        opf = archive.find_opf()
        for href in opf.spine_hrefs():
            if not href.lower().endswith((".xhtml", ".html", ".htm")):
                continue
            document = XhtmlDocument(archive.read(href), href, opf.epub3)
            index = TextIndex(document)
            if len(index._norm_text) < 120:
                continue
            start = min(100, max(0, len(index._norm_text) // 4))
            quote = index._norm_text[start:start + 42].strip()
            if len(quote) >= 12:
                return href, quote
    raise SystemExit("未能从书中选取可定位正文，请用 --quote 手动指定")


def main() -> int:
    parser = argparse.ArgumentParser(description="生成一本带 MyBooks 扩展内容的测试 EPUB")
    parser.add_argument("epub", type=Path, help="源 EPUB 路径")
    parser.add_argument("--output", type=Path, help="输出路径，默认 logs/epub-variant-test/<书名>-variant.epub")
    parser.add_argument("--quote", help="用于内联批注的原文片段；默认自动选取")
    parser.add_argument("--book-id", type=int, default=0)
    args = parser.parse_args()

    source = args.epub.expanduser().resolve()
    if not source.is_file():
        raise SystemExit(f"源文件不存在: {source}")
    href, quote = ("", args.quote) if args.quote else pick_quote(source)
    if not quote:
        raise SystemExit("--quote 不能为空")

    output = args.output or ROOT / "logs" / "epub-variant-test" / f"{source.stem}-variant.epub"
    output = output.expanduser().resolve()
    payload = {
        "profiles": [
            {"id": "p-0001", "nickname": "测试读者甲"},
            {"id": "p-0002", "nickname": "测试读者乙"},
        ],
        "annotations": [
            {
                "id": "an-local0001",
                "noteId": "local-note-1",
                "author": "p-0001",
                "style": "highlight",
                "color": "blue",
                "note": "这是本地冒烟测试写入的批注。",
                "createdAt": "2026-12-15T20:00:00+08:00",
                "locator": {"href": href, "quote": {"text": quote}},
            }
        ],
        "bottles": [
            {
                "id": "bt-local0001",
                "author": "p-0002",
                "address": "杭州",
                "message": "第一条留言，应被同一作者的后一条替换",
                "addressConsent": True,
                "createdAt": "2026-12-15T20:00:00+08:00",
            },
            {
                "id": "bt-local0002",
                "author": "p-0002",
                "address": "杭州",
                "message": "这是保留下来的最新留言",
                "addressConsent": True,
                "createdAt": "2026-12-15T21:00:00+08:00",
            },
        ],
        "reviews": [
            {
                "id": "rv-local0001",
                "reviewId": 1,
                "author": "p-0001",
                "rating": 9,
                "comment": "本地测试评论：合成链路正常。",
                "status": "approved",
                "createdAt": "2026-12-15T19:00:00+08:00",
            }
        ],
    }
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(
            source,
            output,
            payload,
            BuildOptions(book_id=args.book_id, source_title=source.stem, label="本地测试共读版"),
        )
    )
    with zipfile.ZipFile(output) as zf:
        bad = zf.testzip()
        social = json.loads(zf.read("mybooks/social.json"))
    print(f"输出文件: {output}")
    print(f"大小: {result.size} bytes")
    print(f"variantId: {result.variant_id}")
    print(f"统计: {json.dumps(result.stats.as_dict(), ensure_ascii=False)}")
    print(f"ZIP 校验: {'通过' if bad is None else '失败: ' + bad}")
    print(f"漂流瓶: {[item['message'] for item in social['bottles']]}")
    if result.issues:
        print(f"问题: {json.dumps(result.issues, ensure_ascii=False)}")
    print("可用 Apple Books、Calibre 或 MyReader 打开输出文件检查高亮、脚注和社交内容。")
    return 0 if bad is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
