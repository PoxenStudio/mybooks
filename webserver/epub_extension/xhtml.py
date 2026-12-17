"""
XHTML 章节的读写、文本索引与范围包裹
@author: PoxenStudio, 2026
"""

import re
import posixpath
from bisect import bisect_right
from dataclasses import dataclass

from bs4 import BeautifulSoup, NavigableString, Tag

from .errors import IssueCollector

FORBIDDEN_PARENTS = {"script", "style", "code", "pre", "rt", "rp", "svg", "math", "head"}
SKIP_CLASSES = {"mbk-note", "mbk-anno-ref"}
MAX_ANNO_NEST = 3
XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
DOCTYPE_RE = re.compile(r"<!DOCTYPE[^>]*>", re.IGNORECASE)


@dataclass
class TextRange:
    start: int
    end: int

    @property
    def length(self) -> int:
        return max(0, self.end - self.start)


class TextIndex:
    def __init__(self, document: "XhtmlDocument"):
        self.document = document
        self.nodes: list[NavigableString] = []
        self.node_starts: list[int] = []
        self.node_ends: list[int] = []
        self.text = ""
        self._norm_text = ""
        self._norm_to_raw: list[int] = []
        self._raw_to_norm: list[int] = []
        self._node_lookup: dict[int, int] = {}
        self._build()

    def _eligible(self, node: NavigableString) -> bool:
        parent = node.parent
        while isinstance(parent, Tag):
            if parent.name.lower() in FORBIDDEN_PARENTS:
                return False
            classes = parent.get("class") or []
            if isinstance(classes, str):
                classes = classes.split()
            if any(name in SKIP_CLASSES for name in classes):
                return False
            if parent.name.lower() == "body":
                break
            parent = parent.parent
        return True

    def _build(self) -> None:
        body = self.document.soup.find("body") or self.document.soup
        raw_parts: list[str] = []
        offset = 0
        for node in body.find_all(string=True):
            if not isinstance(node, NavigableString) or not self._eligible(node):
                continue
            text = str(node)
            if not text:
                continue
            self._node_lookup[id(node)] = len(self.nodes)
            self.nodes.append(node)
            self.node_starts.append(offset)
            offset += len(text)
            self.node_ends.append(offset)
            raw_parts.append(text)
        self.text = "".join(raw_parts)
        self._normalize()

    def _normalize(self) -> None:
        chars: list[str] = []
        mapping: list[int] = []
        previous_space = False
        for index, char in enumerate(self.text):
            if char.isspace():
                if previous_space:
                    continue
                char = " "
                previous_space = True
            else:
                previous_space = False
            chars.append(char)
            mapping.append(index)
        self._norm_text = "".join(chars)
        self._norm_to_raw = mapping

    @staticmethod
    def normalize_text(text: str) -> str:
        return re.sub(r"\s+", " ", text or "")

    def find(
        self,
        quote: str,
        prefix: str = "",
        suffix: str = "",
        *,
        start: int = 0,
        all_occurrences: bool = False,
    ) -> list[TextRange]:
        needle = self.normalize_text(quote)
        if not needle:
            return []
        prefix_n = self.normalize_text(prefix)[-32:]
        suffix_n = self.normalize_text(suffix)[:32]
        occurrences: list[int] = []
        cursor = max(0, start)
        while True:
            found = self._norm_text.find(needle, cursor)
            if found < 0:
                break
            occurrences.append(found)
            cursor = found + max(1, len(needle))
            if not all_occurrences:
                break
        if not occurrences:
            return []
        if prefix_n or suffix_n:
            def score(pos: int) -> int:
                value = 0
                if prefix_n and self._norm_text[max(0, pos - len(prefix_n)):pos] == prefix_n:
                    value += 2
                end = pos + len(needle)
                if suffix_n and self._norm_text[end:end + len(suffix_n)] == suffix_n:
                    value += 2
                return value

            best_score = max(score(pos) for pos in occurrences)
            if best_score > 0:
                occurrences = [pos for pos in occurrences if score(pos) == best_score]
        selected = occurrences if all_occurrences else occurrences[:1]
        ranges: list[TextRange] = []
        for pos in selected:
            end_norm = pos + len(needle) - 1
            if pos >= len(self._norm_to_raw) or end_norm >= len(self._norm_to_raw):
                continue
            raw_start = self._norm_to_raw[pos]
            raw_end = self._norm_to_raw[end_norm] + 1
            while raw_end < len(self.text) and self.text[raw_end - 1].isspace():
                raw_end -= 1
            ranges.append(TextRange(raw_start, max(raw_start + 1, raw_end)))
        return ranges

    def node_position(self, node: NavigableString, offset: int = 0) -> int | None:
        index = self._node_lookup.get(id(node))
        if index is None:
            return None
        return self.node_starts[index] + max(0, min(int(offset), len(str(node))))

    def element_position(self, element: Tag, edge: str = "start") -> int | None:
        if not isinstance(element, Tag):
            return None
        matches: list[int] = []
        for index, node in enumerate(self.nodes):
            parent = node.parent
            while isinstance(parent, Tag) and parent is not element:
                parent = parent.parent
            if parent is element:
                matches.append(index)
        if not matches:
            return None
        return self.node_starts[matches[0]] if edge == "start" else self.node_ends[matches[-1]]

    def position_ratio(self, position: int) -> float:
        total = len(self._norm_text)
        if total <= 0:
            return 0.0
        raw_index = min(max(position, 0), len(self.text) - 1)
        norm_index = bisect_right(self._norm_to_raw, raw_index)
        return min(1.0, max(0.0, norm_index / total))

    def node_slice(self, range_: TextRange):
        index = bisect_right(self.node_starts, range_.start) - 1
        if index < 0:
            return []
        result = []
        while index < len(self.nodes) and self.node_starts[index] < range_.end:
            node_start = self.node_starts[index]
            node_end = self.node_ends[index]
            if node_end <= range_.start:
                index += 1
                continue
            local_start = max(0, range_.start - node_start)
            local_end = min(node_end - node_start, range_.end - node_start)
            if local_end > local_start:
                result.append((self.nodes[index], local_start, local_end))
            index += 1
        return result


class XhtmlDocument:
    def __init__(self, data: bytes, href: str, epub3: bool = False):
        self.data = data
        self.href = href
        self.epub3 = epub3
        self.soup = BeautifulSoup(data, "html.parser")
        self.xml_decl = XML_DECL_RE.match(data.decode("utf-8", "ignore"))
        self.doctype = DOCTYPE_RE.search(data.decode("utf-8", "ignore"))
        self.changed = False

    @property
    def body(self) -> Tag:
        return self.soup.find("body") or self.soup

    def ensure_epub_namespace(self) -> None:
        if not self.epub3:
            return
        html = self.soup.find("html")
        if html is not None and not html.get("xmlns:epub"):
            html["xmlns:epub"] = "http://www.idpf.org/2007/ops"
            self.changed = True

    def add_stylesheet(self, relative_href: str) -> None:
        head = self.soup.find("head")
        if head is None:
            return
        for link in head.find_all("link"):
            if "mybooks/anno.css" in str(link.get("href") or ""):
                return
        link = self.soup.new_tag("link")
        link["rel"] = "stylesheet"
        link["type"] = "text/css"
        link["href"] = relative_href
        head.append(link)
        self.changed = True

    def wrap_range(
        self,
        range_: TextRange,
        classes: list[str],
        issues: IssueCollector,
        item_id: str = "",
        allow_nested: bool = False,
    ) -> list[Tag]:
        index = TextIndex(self)
        fragments = index.node_slice(range_)
        spans: list[Tag] = []
        for node, start, end in fragments:
            parent = node.parent
            if parent is None:
                continue
            depth = self._annotation_depth(parent)
            if depth and (not allow_nested or depth >= MAX_ANNO_NEST):
                issues.add(
                    "annotation.overlap",
                    "批注范围与已有批注重叠，已跳过重叠片段",
                    item_id=item_id,
                    chapter=self.href,
                )
                continue
            text = str(node)
            before, middle, after = text[:start], text[start:end], text[end:]
            if not middle:
                continue
            insertion: list[NavigableString | Tag] = []
            if before:
                insertion.append(NavigableString(before))
            span = self.soup.new_tag("span")
            span["class"] = list(dict.fromkeys(classes))
            span.string = middle
            insertion.append(span)
            if after:
                insertion.append(NavigableString(after))
            node.replace_with(*insertion)
            spans.append(span)
            self.changed = True
        return spans

    @staticmethod
    def _annotation_classes(tag: Tag) -> list[str]:
        classes = tag.get("class") or []
        return classes.split() if isinstance(classes, str) else list(classes)

    @classmethod
    def _annotation_depth(cls, tag: Tag) -> int:
        depth = 0
        current = tag
        while isinstance(current, Tag):
            if "mbk-anno" in cls._annotation_classes(current):
                depth += 1
            current = current.parent
        return depth

    @staticmethod
    def _inside_annotation(tag: Tag) -> bool:
        current = tag
        while isinstance(current, Tag):
            classes = current.get("class") or []
            if isinstance(classes, str):
                classes = classes.split()
            if "mbk-anno" in classes:
                return True
            current = current.parent
        return False

    def append_footnote(self, annotation_id: str, note: str, author: str, created_at: str) -> Tag | None:
        if not note:
            return None
        self.ensure_epub_namespace()
        tag_name = "aside" if self.epub3 else "div"
        note_tag = self.soup.new_tag(tag_name)
        note_tag["class"] = "mbk-note"
        note_tag["id"] = f"mbk-note-{annotation_id}"
        if self.epub3:
            note_tag["epub:type"] = "footnote"
            note_tag["role"] = "doc-footnote"
        text_tag = self.soup.new_tag("p")
        text_tag["class"] = "mbk-note-text"
        text_tag.string = note
        note_tag.append(text_tag)
        meta_tag = self.soup.new_tag("p")
        meta_tag["class"] = "mbk-note-meta"
        meta_tag.string = " · ".join(part for part in (author, created_at[:10]) if part)
        note_tag.append(meta_tag)
        self.body.append(note_tag)
        self.changed = True
        return note_tag

    def insert_ref(self, anchor: Tag, annotation_id: str) -> None:
        ref = self.soup.new_tag("a")
        ref["class"] = "mbk-anno-ref"
        ref["href"] = f"#mbk-note-{annotation_id}"
        if self.epub3:
            ref["epub:type"] = "noteref"
            ref["role"] = "doc-noteref"
        ref.string = "†"
        target = anchor
        current = anchor
        while isinstance(current, Tag):
            if "mbk-anno" in self._annotation_classes(current):
                target = current
            current = current.parent
        parent = target.parent
        if parent is not None and parent.name.lower() == "a":
            parent.insert_after(ref)
        else:
            target.insert_after(ref)
        self.changed = True

    def serialize(self) -> bytes:
        if not self.changed:
            return self.data
        output = str(self.soup)
        if self.xml_decl and not output.lstrip().startswith("<?xml"):
            output = self.xml_decl.group(0) + "\n" + output
        if self.doctype and "<!DOCTYPE" not in output.upper():
            declaration = self.doctype.group(0)
            if output.lstrip().startswith("<?xml"):
                end = output.find("?>") + 2
                output = output[:end] + "\n" + declaration + output[end:]
            else:
                output = declaration + "\n" + output
        return output.encode("utf-8")


def chapter_stylesheet_href(chapter_href: str) -> str:
    directory = posixpath.dirname(chapter_href)
    if not directory:
        return "mybooks/anno.css"
    return "../" * (directory.count("/") + 1) + "mybooks/anno.css"
