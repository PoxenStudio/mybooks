import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="使用示例批注 JSON 对指定 EPUB 进行派生合成",
    )
    parser.add_argument(
        "--epub",
        type=Path,
        default=SCRIPT_DIR / "sample.epub",
        help="源 EPUB，默认使用目录内 sample.epub",
    )
    parser.add_argument(
        "--payload",
        type=Path,
        default=SCRIPT_DIR / "sample_payload.json",
        help="批注/漂流瓶/评论 JSON",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="输出 EPUB，默认 output/<源文件名>-variant.epub",
    )
    parser.add_argument("--book-id", type=int, default=8502)
    parser.add_argument("--label", default="本地派生测试版")
    return parser.parse_args()


def resolve_path(path: Path) -> Path:
    return path.expanduser() if path.is_absolute() else (Path.cwd() / path).resolve()


def inspect_output(path: Path) -> dict:
    with zipfile.ZipFile(path) as zf:
        bad_entry = zf.testzip()
        if bad_entry:
            raise RuntimeError(f"ZIP 条目损坏: {bad_entry}")
        names = set(zf.namelist())
        required = {"mimetype", "META-INF/container.xml", "mybooks/social.json", "mybooks/extension.json"}
        missing = sorted(required - names)
        if missing:
            raise RuntimeError(f"产物缺少文件: {missing}")
        social = json.loads(zf.read("mybooks/social.json").decode("utf-8"))
        extension = json.loads(zf.read("mybooks/extension.json").decode("utf-8"))
        chapter_markup = 0
        for name in names:
            if name.lower().endswith((".xhtml", ".html", ".htm")) and not name.startswith("mybooks/"):
                chapter_markup += zf.read(name).count(b"mbk-anno--id-")
    return {
        "entries": len(names),
        "inlineMarkup": chapter_markup,
        "annotations": len(social.get("annotations", [])),
        "bottles": len(social.get("bottles", [])),
        "reviews": len(social.get("reviews", [])),
        "profiles": len(social.get("profiles", [])),
        "variantId": extension["variant"]["id"],
        "sha256": extension["book"]["sourceSha256"],
    }


def main() -> int:
    args = parse_args()
    source = resolve_path(args.epub)
    payload_path = resolve_path(args.payload)
    if not source.is_file():
        raise SystemExit(f"EPUB 不存在: {source}")
    if not payload_path.is_file():
        raise SystemExit(f"JSON 不存在: {payload_path}")
    output = (
        resolve_path(args.output)
        if args.output
        else SCRIPT_DIR / "output" / f"{source.stem}-variant.epub"
    )
    output.parent.mkdir(parents=True, exist_ok=True)

    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(
            source,
            output,
            payload,
            BuildOptions(
                book_id=args.book_id,
                source_title=source.stem,
                source_hash=f"cloud-{args.book_id}-epub",
                label=args.label,
                description="webserver/test/epub_variants 本地合成测试",
            ),
        )
    )
    inspection = inspect_output(output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()

    print(f"源文件: {source}")
    print(f"输入 JSON: {payload_path}")
    print(f"输出文件: {output}")
    print(f"文件大小: {result.size} bytes")
    print(f"产物 SHA256: {digest}")
    print(f"variantId: {result.variant_id}")
    print(
        "统计: "
        + json.dumps(result.stats.as_dict(), ensure_ascii=False)
    )
    print(
        "检查: "
        + json.dumps(inspection, ensure_ascii=False)
    )
    if result.issues:
        print(f"问题列表（{len(result.issues)} 条）:")
        for issue in result.issues:
            print(f"  - [{issue['level']}] {issue['code']}: {issue['message']} ({issue.get('itemId', '')})")
    else:
        print("问题列表: 无")
    print("完成。可使用 Apple Books、Calibre 或 MyReader 打开输出 EPUB。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
