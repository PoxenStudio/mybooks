#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webserver.services.cfi_gen.launcher import generate_cfis
from webserver.services.weread.import_service import merge_book_notes

FIXTURE_DIR = Path(__file__).resolve().parent
BOOK_ID = "CB_0dn4R94QqE2E72g71F5Qb4vz"
TARGET_TEXT = "东北人"
TARGET_BOOKMARK_ID = "bm:CB_0dn4R94QqE2E72g71F5Qb4vz_2_4207-4210"
TARGET_CONTEXT = "气仙沼的人，乃至于全东北人修复一度重创的心灵所"


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_fixture():
    bookmarklist = load_json(FIXTURE_DIR / "jiexianyouxi_bookmarklist.json")
    review_pages = sorted(FIXTURE_DIR.glob("jiexianyouxi_reviews_page_*.json"))
    reviews = []
    for path in review_pages:
        reviews.extend(load_json(path).get("reviews") or [])
    return bookmarklist, {"reviews": reviews, "pages": len(review_pages)}


def build_merged(bookmarklist, review_data):
    return merge_book_notes(bookmarklist, review_data)


def validate_fixture(bookmarklist, review_data, merged):
    assert bookmarklist["book"]["bookId"] == BOOK_ID
    assert bookmarklist["book"]["title"] == "界线游戏"
    assert len(bookmarklist["updated"]) == 2
    assert len(bookmarklist["chapters"]) == 1
    assert len(review_data["reviews"]) == 2
    anchors = merged["anchors"]
    assert len(anchors) == 3
    assert merged["kinds"] == {
        "highlight": 1,
        "note": 2,
        "chapter_comment": 0,
        "book_review": 0,
    }
    target = next(anchor for anchor in anchors if anchor["text"] == TARGET_TEXT)
    assert target["id"] == TARGET_BOOKMARK_ID
    assert target["chapterHint"] == "第2章"
    assert target["contextAbstract"] == TARGET_CONTEXT
    assert target["range"] == "4207-4210"
    assert target["note"] == "我什么都不知道"
    assert target["kind"] == "note"
    review = next(
        item["review"]
        for item in review_data["reviews"]
        if item.get("review", {}).get("abstract") == TARGET_TEXT
    )
    assert review["contextAbstract"] == TARGET_CONTEXT
    assert review["range"] == "4207-4210"
    return target


def print_fixture_summary(bookmarklist, review_data, merged, target):
    print(
        f"数据校验通过: 划线 {len(bookmarklist['updated'])} 条, "
        f"章节 {len(bookmarklist['chapters'])} 个, 想法 {len(review_data['reviews'])} 条, "
        f"合并锚点 {len(merged['anchors'])} 个 {merged['kinds']}"
    )
    print(
        f"目标锚点: id={target['id']} chapterHint={target['chapterHint']} "
        f"text={target['text']!r} note={target['note']!r}"
    )


async def resolve_with_epub(anchors, epub_path, on_ambiguous):
    cfi_anchors = [
        {
            "id": anchor["id"],
            "text": anchor.get("text") or "",
            "chapterHint": anchor.get("chapterHint") or "",
            "contextAbstract": anchor.get("contextAbstract") or "",
            "range": anchor.get("range") or "",
        }
        for anchor in anchors
    ]
    return await generate_cfis(str(epub_path), cfi_anchors, on_ambiguous=on_ambiguous)


def report_resolution(anchors, results):
    anchors_by_id = {anchor["id"]: anchor for anchor in anchors}
    unique_ok = 0
    for result in results:
        anchor = anchors_by_id.get(result["id"], {})
        ok_unique = result.get("status") == "ok" and int(result.get("matchCount") or 0) == 1
        if ok_unique:
            unique_ok += 1
        print(
            f"  [{result.get('status')}] matchCount={result.get('matchCount', 0)} "
            f"resolution={result.get('ambiguousResolution', '')!r} "
            f"chapterHint={anchor.get('chapterHint')!r} text={anchor.get('text', '')[:24]!r} "
            f"cfi={result.get('cfi') or ''}"
        )
    print(f"定位汇总: 唯一命中 {unique_ok}/{len(results)}")
    return unique_ok == len(results)


def test_merge_fixture():
    bookmarklist, review_data = load_fixture()
    merged = build_merged(bookmarklist, review_data)
    validate_fixture(bookmarklist, review_data, merged)


def main():
    parser = argparse.ArgumentParser(description="离线校验《界线游戏》微信读书批注导入数据与定位结果")
    parser.add_argument(
        "--epub",
        default=os.environ.get("WEREAD_TEST_EPUB", ""),
        help="本地 EPUB 路径，用于验证 CFI 定位；也可通过 WEREAD_TEST_EPUB 环境变量指定",
    )
    parser.add_argument(
        "--on-ambiguous",
        choices=["error", "first_match"],
        default="error",
        help="存在多处匹配时的策略，默认 error",
    )
    parser.add_argument(
        "--allow-non-ok",
        action="store_true",
        help="定位存在非唯一命中时仍返回 0，仅打印报告",
    )
    args = parser.parse_args()

    bookmarklist, review_data = load_fixture()
    merged = build_merged(bookmarklist, review_data)
    target = validate_fixture(bookmarklist, review_data, merged)
    print_fixture_summary(bookmarklist, review_data, merged, target)

    if not args.epub:
        print("未指定 --epub，仅完成离线数据校验；指定 EPUB 后可验证 CFI 定位结果。")
        return 0

    epub_path = Path(args.epub)
    if not epub_path.is_file():
        print(f"EPUB 文件不存在: {epub_path}", file=sys.stderr)
        return 2

    results = asyncio.run(resolve_with_epub(merged["anchors"], epub_path, args.on_ambiguous))
    all_unique = report_resolution(merged["anchors"], results)
    if not all_unique and not args.allow_non_ok:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
