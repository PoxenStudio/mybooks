"""
修订规则解析与正文的整词、字面替换实现
@author: PoxenStudio, 2026
"""

import json
import re
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

from .errors import ExtensionError, IssueCollector, PayloadError
from .models import RevisionRule, RevisionStats
from .parsers import ID_RE, clean_text, stable_id
from .xhtml import XhtmlDocument

REVISION_MODES = {"literal", "whole-word"}
SKIP_PARENTS = {"script", "style", "code", "pre", "rt", "rp", "svg", "math", "head", "title"}


class RevisionParser:
    def parse(self, payload: Any) -> list[RevisionRule]:
        items = self._items(payload)
        rules: list[RevisionRule] = []
        for order, raw in enumerate(items):
            source = clean_text(self._field(raw, "from", "source", "search"), 500).strip()
            if not source:
                continue
            replacement = clean_text(self._field(raw, "to", "replacement", "replace"), 1000).replace("\n", " ")
            mode = str(raw.get("mode") or "literal").lower()
            if mode not in REVISION_MODES:
                mode = "literal"
            raw_id = str(raw.get("id") or "")
            rule_id = raw_id if raw_id.startswith("rv-") and ID_RE.match(raw_id) else stable_id(
                "rv-", source, replacement, order
            )
            try:
                rule_order = int(raw.get("order", order))
            except (TypeError, ValueError):
                rule_order = order
            rules.append(
                RevisionRule(
                    id=rule_id,
                    mode=mode,
                    source=source,
                    replacement=replacement,
                    order=rule_order,
                    case_sensitive=bool(raw.get("caseSensitive") or raw.get("case_sensitive")),
                )
            )
        rules.sort(key=lambda item: (item.order, item.id))
        return rules

    @staticmethod
    def _items(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, (bytes, bytearray)):
            try:
                payload = payload.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PayloadError("revision.invalid", "规则不是合法的 UTF-8") from exc
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise PayloadError("revision.invalid", "规则不是合法的 JSON") from exc
        if isinstance(payload, dict):
            for key in ("revisions", "rules", "items"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
            else:
                payload = [payload]
        if not isinstance(payload, list):
            raise PayloadError("revision.invalid", "规则必须是数组")
        return [item for item in payload if isinstance(item, dict)]

    @staticmethod
    def _field(raw: dict[str, Any], *names: str) -> Any:
        for name in names:
            if raw.get(name) not in (None, ""):
                return raw[name]
        return ""


class RevisionApplier:
    def __init__(self, issues: IssueCollector | None = None):
        self.issues = issues or IssueCollector()
        self._soup = BeautifulSoup("", "html.parser")

    def apply(
        self,
        document: XhtmlDocument,
        rules: list[RevisionRule],
        stats: RevisionStats,
        *,
        default_case_sensitive: bool = False,
        max_matches: int = 50000,
    ) -> int:
        count = 0
        for rule in rules:
            pattern = self._pattern(rule, default_case_sensitive)
            rule_hits = 0
            for node in list(document.body.find_all(string=True)):
                if not isinstance(node, NavigableString) or self._skipped(node):
                    continue
                hits = self._replace_node(node, pattern, rule)
                rule_hits += hits
                count += hits
                stats.matches += hits
                if stats.matches > max_matches:
                    raise ExtensionError("revision.too_many_matches", "命中数超过上限，请细化规则", 422)
            stats.rule_hits[rule.id] = stats.rule_hits.get(rule.id, 0) + rule_hits
        if count:
            document.changed = True
        stats.rules = len(rules)
        return count

    def _replace_node(self, node: NavigableString, pattern: re.Pattern, rule: RevisionRule) -> int:
        text = str(node)
        matches = list(pattern.finditer(text))
        if not matches:
            return 0
        parts: list[Any] = []
        cursor = 0
        for match in matches:
            if match.start() > cursor:
                parts.append(NavigableString(text[cursor:match.start()]))
            span = self._soup.new_tag("span")
            span["class"] = ["mbk-rev", f"mbk-rev--id-{rule.id}"]
            if rule.replacement:
                span.string = rule.replacement
            parts.append(span)
            cursor = match.end()
        if cursor < len(text):
            parts.append(NavigableString(text[cursor:]))
        first = parts[0]
        node.replace_with(first)
        current = first
        for part in parts[1:]:
            current.insert_after(part)
            current = part
        return len(matches)

    @staticmethod
    def _pattern(rule: RevisionRule, default_case_sensitive: bool) -> re.Pattern:
        flags = 0
        if not (rule.case_sensitive or default_case_sensitive):
            flags = re.IGNORECASE
        escaped = re.escape(rule.source)
        if rule.mode == "whole-word":
            escaped = r"(?<!\w)" + escaped + r"(?!\w)"
        return re.compile(escaped, flags)

    @staticmethod
    def _skipped(node: NavigableString) -> bool:
        parent = node.parent
        while isinstance(parent, Tag):
            if parent.name.lower() in SKIP_PARENTS:
                return True
            parent = parent.parent
        return False


def rule_pattern(rule: RevisionRule, default_case_sensitive: bool = False) -> re.Pattern:
    return RevisionApplier._pattern(rule, default_case_sensitive)
