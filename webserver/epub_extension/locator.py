from dataclasses import dataclass

from .models import Locator
from .xhtml import TextIndex, TextRange, XhtmlDocument


@dataclass
class LocatedRange:
    chapter_href: str
    range: TextRange


class TextLocator:
    def resolve(
        self,
        document: XhtmlDocument,
        locator: Locator,
        *,
        all_occurrences: bool = False,
    ) -> list[TextRange]:
        index = TextIndex(document)
        if locator.quote_text:
            ranges = index.find(
                locator.quote_text,
                locator.quote_prefix,
                locator.quote_suffix,
                all_occurrences=all_occurrences,
            )
            if ranges:
                return ranges
        if locator.position is not None and 0 <= locator.position <= 1 and not locator.quote_text:
            total = len(index.text)
            point = int(total * locator.position)
            return [TextRange(point, min(total, point + 1))] if total else []
        return []

    def position(self, document: XhtmlDocument, range_: TextRange) -> float:
        return TextIndex(document).position_ratio(range_.start)
