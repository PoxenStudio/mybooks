#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import argparse
import asyncio
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from webserver.services.weread import gateway, import_service  # noqa: E402
from webserver.services.weread.gateway import WereadError  # noqa: E402
from webserver.services.weread.secret_box import mask_key  # noqa: E402


def _resolve_key(args):
    key = (getattr(args, "api_key", None) or os.environ.get("WEREAD_API_KEY") or "").strip()
    if not key:
        raise SystemExit("缺少 API Key：请通过 --api-key 或环境变量 WEREAD_API_KEY 提供")
    return key


def _print_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _notebook_out(item):
    book = item.get("book") if isinstance(item.get("book"), dict) else {}
    return {
        "bookId": str(item.get("bookId") or ""),
        "title": book.get("title") or item.get("title") or "",
        "author": book.get("author") or item.get("author") or "",
        "isbn": book.get("isbn") or item.get("isbn") or "",
        "sort": item.get("sort"),
        "noteCount": item.get("noteCount") or 0,
        "reviewCount": item.get("reviewCount") or 0,
        "bookmarkCount": item.get("bookmarkCount") or 0,
    }


async def cmd_verify(args):
    key = _resolve_key(args)
    result = await gateway.validate_api_key(key)
    output = {"ok": True, "key_mask": mask_key(key), "notice": result.get("notice") or ""}
    if args.json:
        _print_json(output)
    else:
        print(f"API Key 验证通过：{output['key_mask']}")
        if output["notice"]:
            print(f"网关提示：{output['notice']}")
    return 0


async def _collect_notebooks(key, count, max_pages, title_filter=""):
    items = []
    cursor = None
    seen = set()
    pages = 0
    while pages < max_pages:
        pages += 1
        page = await gateway.fetch_notebooks_page(key, count=count, last_sort=cursor)
        items.extend(page["books"])
        if title_filter:
            keyword = title_filter.strip().lower()
            matched = [item for item in page["books"] if keyword in _notebook_out(item)["title"].lower()]
            if matched:
                return matched, True
        if not page["has_more"]:
            break
        next_cursor = gateway.next_notebook_cursor(page["books"], cursor)
        if next_cursor is None or (cursor is not None and next_cursor <= int(cursor)) or next_cursor in seen:
            raise WereadError("weread.cursor_stalled", "微信读书列表分页游标未前进")
        seen.add(next_cursor)
        cursor = next_cursor
    return items, False


async def cmd_notebooks(args):
    key = _resolve_key(args)
    if args.all:
        items, _ = await _collect_notebooks(key, args.count, args.max_pages, args.filter or "")
        result = {
            "count": len(items),
            "books": [_notebook_out(item) for item in items],
        }
    else:
        page = await gateway.fetch_notebooks_page(key, count=args.count, last_sort=args.last_sort)
        items = page["books"]
        if args.filter:
            keyword = args.filter.strip().lower()
            items = [item for item in items if keyword in _notebook_out(item)["title"].lower()]
        result = {
            "count": len(items),
            "has_more": page["has_more"],
            "next_last_sort": gateway.next_notebook_cursor(page["books"], args.last_sort) or 0,
            "total_book_count": page["total_book_count"],
            "total_note_count": page["total_note_count"],
            "notice": page["notice"],
            "books": [_notebook_out(item) for item in items],
        }
    if args.json:
        _print_json(result)
    else:
        for item in result["books"]:
            print(f"{item['bookId']}\t{item['title']}\t{item['author']}\tsort={item['sort']}\tnotes={item['noteCount']}")
        print(
            f"本页 {len(result['books'])} 本"
            + (f"，还有更多，next_last_sort={result.get('next_last_sort')}" if result.get("has_more") else "")
        )
    return 0


async def cmd_book(args):
    key = _resolve_key(args)
    merged = await import_service.fetch_anchors(key, args.book_id)
    output = {
        "ok": True,
        "weread_book_id": args.book_id,
        "anchors": len(merged["anchors"]),
        "kinds": merged["kinds"],
        "skipped_empty": merged["skipped_empty"],
        "review_pages": merged.get("review_pages", 0),
        "notice": merged.get("notice") or "",
    }
    if args.show_anchors:
        output["items"] = [
            {
                "id": anchor["id"],
                "kind": anchor.get("kind") or "highlight",
                "text": anchor.get("text") or "",
                "note": anchor.get("note") or "",
                "chapterHint": anchor.get("chapterHint") or "",
                "createdAt": anchor.get("createdAt"),
            }
            for anchor in merged["anchors"][: args.limit]
        ]
    if args.json:
        _print_json(output)
    else:
        print(
            f"批注锚点 {output['anchors']} 条（{output['kinds']}），跳过空项 {output['skipped_empty']}，"
            f"想法分页 {output['review_pages']}"
        )
        for item in output.get("items", []):
            print(f"[{item['kind']}] {item['id']} {item['chapterHint']} 原文={item['text'][:40]!r} 想法={item['note'][:40]!r}")
    return 0


async def cmd_full(args):
    key = _resolve_key(args)
    await gateway.validate_api_key(key)
    matches, found = await _collect_notebooks(key, 50, args.max_pages, args.title or "")
    if args.title and not matches:
        raise WereadError("weread.no_item", f"在微信读书书架未找到标题包含“{args.title}”的书籍")
    if not matches:
        matches, _ = await _collect_notebooks(key, args.count, 1)
    target = matches[0]
    info = _notebook_out(target)
    merged = await import_service.fetch_anchors(key, info["bookId"])
    output = {
        "ok": True,
        "key_mask": mask_key(key),
        "book": info,
        "anchors": len(merged["anchors"]),
        "kinds": merged["kinds"],
        "skipped_empty": merged["skipped_empty"],
        "review_pages": merged.get("review_pages", 0),
    }
    _print_json(output)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="微信读书 API Key 与批注数据连通性测试脚本")
    parser.add_argument("--api-key", default=None, help="微信读书 API Key，默认读取 WEREAD_API_KEY")
    sub = parser.add_subparsers(dest="command", required=True)

    verify = sub.add_parser("verify", help="验证 API Key 连通性")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=cmd_verify)

    notebooks = sub.add_parser("notebooks", help="拉取微信读书书籍列表")
    notebooks.add_argument("--count", type=int, default=20)
    notebooks.add_argument("--last-sort", type=int, default=None)
    notebooks.add_argument("--all", action="store_true")
    notebooks.add_argument("--max-pages", type=int, default=10)
    notebooks.add_argument("--filter", default="")
    notebooks.add_argument("--json", action="store_true")
    notebooks.set_defaults(func=cmd_notebooks)

    book = sub.add_parser("book", help="拉取并合并指定书籍的划线与想法")
    book.add_argument("--book-id", required=True)
    book.add_argument("--show-anchors", action="store_true")
    book.add_argument("--limit", type=int, default=20)
    book.add_argument("--json", action="store_true")
    book.set_defaults(func=cmd_book)

    full = sub.add_parser("full", help="验证 Key、按书名查找微信书籍并拉取合并批注")
    full.add_argument("--title", default="")
    full.add_argument("--count", type=int, default=50)
    full.add_argument("--max-pages", type=int, default=10)
    full.set_defaults(func=cmd_full)
    return parser


async def _main():
    parser = build_parser()
    args = parser.parse_args()
    return await args.func(args)


def main():
    try:
        code = asyncio.run(_main())
    except WereadError as err:
        print(f"ERROR {err.code}: {err.message}", file=sys.stderr)
        code = 1
    except KeyboardInterrupt:
        code = 130
    sys.exit(code)


if __name__ == "__main__":
    main()
