"""
按引文与上下文在章节正文中定位批注的文本范围
@author: PoxenStudio, 2026
"""

from dataclasses import dataclass, field

from .cfi import resolve_cfi_offset
from .models import Locator
from .xhtml import TextIndex, TextRange, XhtmlDocument


@dataclass
class LocateResult:
    ranges: list[TextRange] = field(default_factory=list)
    ambiguous: bool = False

    def __bool__(self) -> bool:
        return bool(self.ranges)


class TextLocator:
    def resolve(
        self,
        document: XhtmlDocument,
        locator: Locator,
        *,
        all_occurrences: bool = False,
        weak_anchor: bool = False,
        anchor_offset: int | None = None,
    ) -> LocateResult:
        index = TextIndex(document)
        anchor = anchor_offset
        if anchor is None and locator.cfi:
            anchor = resolve_cfi_offset(document, index, locator.cfi)
        if locator.quote_text:
            ranges = index.find(
                locator.quote_text,
                locator.quote_prefix,
                locator.quote_suffix,
                all_occurrences=all_occurrences or weak_anchor,
            )
            if ranges:
                if all_occurrences:
                    return LocateResult(ranges, False)
                if len(ranges) > 1:
                    if anchor is not None:
                        closest = min(ranges, key=lambda item: abs(item.start - anchor))
                        return LocateResult([closest], False)
                    if weak_anchor:
                        return LocateResult([], True)
                return LocateResult(ranges[:1], len(ranges) > 1)
        if locator.position is not None and 0 <= locator.position <= 1 and not locator.quote_text:
            total = len(index.text)
            point = int(total * locator.position)
            return LocateResult([TextRange(point, min(total, point + 1))] if total else [])
        return LocateResult()

    def position(self, document: XhtmlDocument, range_: TextRange) -> float:
        return TextIndex(document).position_ratio(range_.start)
