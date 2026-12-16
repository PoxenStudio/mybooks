"""
构建链路的统一错误类型与问题收集器
@author: PoxenStudio, 2026
"""

from dataclasses import dataclass, field
from typing import Any


class ExtensionError(Exception):
    def __init__(self, code: str, message: str = "", status: int = 400):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.status = status

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


class PayloadError(ExtensionError):
    def __init__(self, code: str = "payload.invalid", message: str = ""):
        super().__init__(code, message, 400)


class PreflightError(ExtensionError):
    def __init__(self, code: str = "epub.invalid", message: str = "", status: int = 422):
        super().__init__(code, message, status)


@dataclass
class BuildIssue:
    code: str
    message: str
    level: str = "warning"
    item_id: str = ""
    chapter: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "level": self.level,
            "itemId": self.item_id,
            "chapter": self.chapter,
        }


@dataclass
class IssueCollector:
    items: list[BuildIssue] = field(default_factory=list)
    limit: int = 200
    dropped: int = 0

    def add(
        self,
        code: str,
        message: str,
        *,
        level: str = "warning",
        item_id: str = "",
        chapter: str = "",
    ) -> None:
        if len(self.items) >= self.limit:
            self.dropped += 1
            return
        self.items.append(BuildIssue(code, message, level, item_id, chapter))

    def as_dicts(self) -> list[dict[str, Any]]:
        return [item.as_dict() for item in self.items]
