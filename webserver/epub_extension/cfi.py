"""
解析 EPUB CFI 的章节索引与章节内文本位置
@author: PoxenStudio, 2026
"""

from dataclasses import dataclass, field

from bs4.element import Comment, Declaration, Doctype, NavigableString, ProcessingInstruction, Tag

from .xhtml import TextIndex, XhtmlDocument

_BEFORE = object()
_AFTER = object()
_FIRST = object()
_LAST = object()


@dataclass
class CfiStep:
    index: int
    offset: int | None = None


@dataclass
class ParsedCfi:
    spine_index: int | None = None
    start_path: list[CfiStep] = field(default_factory=list)
    end_path: list[CfiStep] = field(default_factory=list)


def parse_cfi(value: str) -> ParsedCfi:
    text = str(value or "").strip()
    if text.startswith("epubcfi(") and text.endswith(")"):
        text = text[8:-1]
    if not text:
        return ParsedCfi()
    segments = _split_top(text, ",")
    parent = _parse_indirections(segments[0]) if segments else []
    result = ParsedCfi(spine_index=_spine_index(parent[0]) if parent else None)
    if len(parent) < 2:
        return result
    content_parent = parent[-1]
    start_segments = _parse_indirections(segments[1]) if len(segments) > 1 else []
    end_segments = _parse_indirections(segments[2]) if len(segments) > 2 else []
    if start_segments:
        result.start_path = content_parent + start_segments[0]
        result.end_path = content_parent + (end_segments[0] if end_segments else start_segments[0])
    else:
        result.start_path = list(content_parent)
        result.end_path = list(content_parent)
    return result


def resolve_cfi_offset(document: XhtmlDocument, index: TextIndex, cfi: str) -> int | None:
    parsed = parse_cfi(cfi)
    if not parsed.start_path:
        return None
    root = document.soup.find("html") or document.soup
    point = _resolve_path(root, parsed.start_path)
    if point is None:
        return None
    kind, node, value = point
    if kind == "text":
        return index.node_position(node, value)
    return index.element_position(node, value)


def _spine_index(parts: list[CfiStep]) -> int | None:
    if len(parts) < 2 or parts[0].index != 6:
        return None
    step = parts[-1].index
    if step < 2 or step % 2:
        return None
    return step // 2 - 1


def _parse_indirections(segment: str) -> list[list[CfiStep]]:
    if not segment:
        return []
    return [_parse_steps(part) for part in _split_top(segment, "!")]


def _split_top(text: str, separator: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    escaped = False
    for char in text:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "^":
            current.append(char)
            escaped = True
            continue
        if char == "[":
            depth += 1
        elif char == "]" and depth:
            depth -= 1
        if char == separator and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    parts.append("".join(current))
    return parts


def _parse_steps(part: str) -> list[CfiStep]:
    steps: list[CfiStep] = []
    pos = 0
    length = len(part)
    while pos < length:
        char = part[pos]
        if char == "^":
            pos += 2
            continue
        if char == "[":
            pos = _skip_assertion(part, pos)
            continue
        if char != "/":
            pos += 1
            continue
        start = pos + 1
        pos = start
        while pos < length and part[pos].isdigit():
            pos += 1
        if pos == start:
            continue
        step = CfiStep(index=int(part[start:pos]))
        if pos < length and part[pos] == ":":
            offset_start = pos + 1
            pos = offset_start
            while pos < length and part[pos].isdigit():
                pos += 1
            if pos > offset_start:
                step.offset = int(part[offset_start:pos])
        steps.append(step)
    return steps


def _skip_assertion(text: str, start: int) -> int:
    pos = start + 1
    while pos < len(text):
        if text[pos] == "^":
            pos += 2
            continue
        if text[pos] == "]":
            return pos + 1
        pos += 1
    return pos


def _is_char_data(node) -> bool:
    return isinstance(node, NavigableString) and not isinstance(
        node, (Comment, Declaration, Doctype, ProcessingInstruction)
    )


def _child_chunks(node: Tag) -> list:
    chunks: list = []
    for child in node.children:
        if not isinstance(child, Tag) and not _is_char_data(child):
            continue
        if not chunks:
            chunks.append(child)
            continue
        last = chunks[-1]
        if _is_char_data(child):
            if isinstance(last, list):
                last.append(child)
            elif _is_char_data(last):
                chunks[-1] = [last, child]
            else:
                chunks.append(child)
        elif isinstance(last, Tag):
            chunks.append(None)
            chunks.append(child)
        else:
            chunks.append(child)
    if chunks and isinstance(chunks[0], Tag):
        chunks.insert(0, _FIRST)
    if chunks and isinstance(chunks[-1], Tag):
        chunks.append(_LAST)
    chunks.insert(0, _BEFORE)
    chunks.append(_AFTER)
    return chunks


def _resolve_path(root: Tag, steps: list[CfiStep]):
    node = root
    for step in steps:
        if not isinstance(node, Tag):
            return None
        chunks = _child_chunks(node)
        if step.index < 0 or step.index >= len(chunks):
            return None
        chunk = chunks[step.index]
        if chunk is None:
            return None
        if chunk is _BEFORE or chunk is _FIRST:
            return ("element", node, "start")
        if chunk is _AFTER or chunk is _LAST:
            return ("element", node, "end")
        if isinstance(chunk, Tag):
            node = chunk
            continue
        if isinstance(chunk, list):
            remaining = max(0, step.offset or 0)
            for text_node in chunk:
                size = len(str(text_node))
                if remaining <= size:
                    return ("text", text_node, remaining)
                remaining -= size
            last = chunk[-1]
            return ("text", last, len(str(last)))
        return ("text", chunk, max(0, step.offset or 0))
    if isinstance(node, Tag):
        return ("element", node, "start")
    return ("text", node, 0)
