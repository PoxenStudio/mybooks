#!/usr/bin/env python3
"""
MCP Service Module

统一处理MCP协议请求的服务模块，供不同传输协议调用。
@author: PoxenStudio, 2025-12
"""

import logging
import json
import json as json_lib
import urllib.parse
import traceback
import uuid
import time
import secrets
import base64
import os
import re
from webserver.i18n import _
from typing import Any, Sequence, Dict, Optional

from mcp.server import Server
from mcp.types import Tool, TextContent
from webserver.constants import CALIBRE_COLUMN_CATEGORY, COLUMN_CATEGORY, AUTO_FILL_META
from webserver.constants import CALIBRE_ERROR_FLAG, CALIBRE_COLUMN_BOOK_TYPE, BOOK_TYPE_EBOOK, BOOK_TYPE_PHYSICAL
from webserver.handlers.base import BaseHandler
from webserver.base.formatter import MCPBookFormatter
from webserver.base.html_sanitize import sanitize_book_comments
from webserver.services.book_search import BookSearch
from webserver.services.autofill import AutoFillService
from webserver import loader, utils
from webserver import constants
from webserver.mcp.api_tools import API_TOOLS

CONF = loader.get_settings()
MCP_TOKEN_KEY = "AI_MCP_TOKEN"


def _user_is_admin(user):
    is_admin = getattr(user, "is_admin", False)
    if callable(is_admin):
        try:
            return bool(is_admin())
        except Exception:
            return False
    return bool(is_admin)


class MCPService:
    """MCP协议处理服务类"""
    MAX_BOOKS_COUNT_IN_RESULT = 20  # 返回结果中最大书籍数量限制
    TOKEN_EXPIRE_HOURS = 24  # Token过期时间（小时）

    def __init__(self, base_handler: BaseHandler = None, token: str = None):
        """初始化MCP服务"""
        self.token = token
        self.server = Server("mybooks-mcp")
        self.base_handler = base_handler
        self.authenticated_tokens = {}  # 存储有效的token和用户信息
        self.need_login = True
        self.need_login_prompt = ""
        self._setup_tools()

    def _setup_tools(self):
        """设置工具定义"""
        logging.info("[MCP Service]setup up tools")
        if MCP_TOKEN_KEY in CONF and len(CONF[MCP_TOKEN_KEY]) > 0:
            self.authenticated_tokens[CONF[MCP_TOKEN_KEY]] = {
                "user_id": 1,
                "username": "admin",
                "static": True,
                "created_at": time.time(),
                "expires_at": time.time() + (self.TOKEN_EXPIRE_HOURS * 3600 * 365 * 5)  # 永不过期
            }
            logging.info("[MCP Service]Loaded existing MCP token from configuration")
            if self.token:
                self.need_login = False
        else:
            logging.info("[MCP Service]Not setup token, need to login or token parameter")

        if self.need_login:
            self.need_login_prompt = "Requires an authentication token parameter which is obtained through login."

    def _generate_token(self, user_id: int, username: str) -> str:
        """生成访问令牌（基础版本）"""
        return self._generate_token_with_user_info_basic(user_id, username)

    def _generate_token_with_user_info_basic(self, user_id: int, username: str) -> str:
        """生成访问令牌（基础版本）"""
        # 生成token
        token = secrets.token_urlsafe(32)

        # 存储token信息
        self.authenticated_tokens[token] = {
            "user_id": user_id,
            "username": username,
            "created_at": time.time(),
            "expires_at": time.time() + (self.TOKEN_EXPIRE_HOURS * 3600)
        }

        return token

    def _generate_token_with_user_info(self, user) -> str:
        """生成访问令牌（包含完整用户信息）"""
        # 生成token
        token = secrets.token_urlsafe(32)

        # 存储token信息（包含更多用户信息便于复用）
        self.authenticated_tokens[token] = {
            "user_id": user.id,
            "username": user.username,
            "auth_version": int(user.auth_version or 0),
            "name": user.name,
            "is_admin": user.is_admin(),
            "is_active": user.is_active(),
            "created_at": time.time(),
            "expires_at": time.time() + (self.TOKEN_EXPIRE_HOURS * 3600)
        }

        return token

    def _find_existing_token(self, username: str) -> Optional[str]:
        """查找用户的现有有效token"""
        current_time = time.time()

        for token, token_info in self.authenticated_tokens.items():
            if (token_info["username"] == username and current_time < token_info["expires_at"]):
                return token

        return None

    def _validate_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token or token not in self.authenticated_tokens:
            return None

        token_info = self.authenticated_tokens[token]
        if time.time() > token_info["expires_at"]:
            del self.authenticated_tokens[token]
            return None

        user_id = token_info.get("user_id")
        if user_id:
            from webserver.models import Reader

            session = self.base_handler.sqlite_session if self.base_handler else None
            user = session.query(Reader).filter(Reader.id == user_id).first() if session else None
            if not user:
                self.authenticated_tokens.pop(token, None)
                return None
            version_matches = token_info.get("static") or (
                "auth_version" in token_info
                and int(user.auth_version or 0) == int(token_info["auth_version"])
            )
            if not user.active or not user.can_login() or not version_matches:
                self.authenticated_tokens.pop(token, None)
                logging.info("MCP token revoked for user %s after auth state change", user_id)
                return None
            if token_info.get("static"):
                token_info["auth_version"] = int(user.auth_version or 0)
                token_info["is_admin"] = user.is_admin()

        return token_info

    def _require_auth(self, arguments: dict[str, Any]) -> Optional[Dict[str, Any]]:
        """检查请求是否已认证，返回用户信息或None"""
        if self.token is not None:
            # 优先使用路径上带的token参数
            token = self.token
        else:
            token = arguments.get("token")
        if not token:
            return None

        return self._validate_token(token)

    def _user_can_view_book(self, book_id, user) -> bool:
        """MCP 认证用户是否可见该书：管理员全部可见；私藏（sole）仅收藏人可见。

        无法判定（无 sqlite 会话、查询失败、collector_id 为空）时失败关闭。
        """
        if user is None or book_id is None:
            return False
        try:
            if _user_is_admin(user):
                return True
            session = getattr(self.base_handler, "sqlite_session", None)
            if session is None:
                # 无法判定 sole 归属时失败关闭，避免把他人私藏当作公开书
                logging.error("[MCP]sqlite_session unavailable; denying book %s visibility", book_id)
                return False
            from webserver.models import Item
            rows = (
                session.query(Item.collector_id)
                .filter(Item.book_id == int(book_id), Item.sole == 1)
                .all()
            )
            for row in rows:
                collector_id = row[0]
                if collector_id is None or int(collector_id) != int(user.id):
                    return False
            return True
        except Exception:
            logging.exception("[MCP]visibility check failed for book %s", book_id)
            return False

    def _get_mcp_user(self, user_info):
        """解析 MCP token 对应的 Reader；不存在/无法查询时返回 None。"""
        if not user_info:
            return None
        try:
            from webserver.models import Reader
            session = getattr(self.base_handler, "sqlite_session", None)
            if session is None:
                return None
            return session.query(Reader).get(user_info.get("user_id"))
        except Exception:
            logging.exception("[MCP]failed to resolve token user")
            return None

    def _call_get_book_without_visibility(self, book_id, raise_exception=False):
        """调用 base_handler.get_book 并关闭 handler 侧（current_user=None）的可见性过滤。"""
        getter = self.base_handler.get_book
        try:
            return getter(book_id, raise_exception=raise_exception, check_visibility=False)
        except TypeError as err:
            # 兼容不接收 check_visibility 的测试替身/旧 handler
            if "check_visibility" not in str(err):
                raise
            return getter(book_id, raise_exception=raise_exception)

    def _call_get_books_without_visibility(self, ids):
        """调用 base_handler.get_books 并关闭 handler 侧可见性过滤（由 MCP 自行过滤）。"""
        getter = self.base_handler.get_books
        try:
            return getter(ids=ids, check_visibility=False)
        except TypeError as err:
            if "check_visibility" not in str(err):
                raise
            return getter(ids=ids)

    def _invisible_sole_book_ids(self, user):
        """MCP token 用户不可见的私藏（sole）书籍 ID 集合；无法判定时返回 None（失败关闭）。"""
        if user is None:
            return None
        if _user_is_admin(user):
            return set()
        try:
            session = getattr(self.base_handler, "sqlite_session", None)
            if session is None:
                logging.error(
                    "[MCP]sqlite_session unavailable; hiding all sole books for non-admin user"
                )
                return None
            from sqlalchemy import or_ as sql_or
            from webserver.models import Item

            rows = (
                session.query(Item.book_id)
                .filter(
                    Item.sole == 1,
                    sql_or(Item.collector_id.is_(None), Item.collector_id != int(user.id)),
                )
                .all()
            )
            return {int(row[0]) for row in rows if row[0] is not None}
        except Exception:
            logging.exception("[MCP]failed to resolve invisible sole books")
            return None

    def _filter_visible_book_ids(self, book_ids, user):
        """批量过滤不可见的私藏书 ID（一次查询，避免列表分页/计数 N+1）。"""
        ids = list(book_ids or [])
        hidden_ids = self._invisible_sole_book_ids(user)
        if hidden_ids is None:
            return []
        visible = []
        for raw_id in ids:
            try:
                bid = int(raw_id)
            except (TypeError, ValueError):
                continue
            if bid not in hidden_ids:
                visible.append(raw_id)
        return visible

    def _count_visible_authors(self, hidden_ids, visible_ids=None):
        """统计对 token 用户可见书籍的作者数（优先 SQL，失败回退到书籍列表）。"""
        try:
            cache = getattr(self.base_handler, "calibre_db_cache", None)
            backend = getattr(cache, "backend", None)
            conn = getattr(backend, "conn", None)
            if conn is not None and hasattr(conn, "get"):
                sql = (
                    "SELECT count(DISTINCT l.author) FROM books_authors_link l "
                    "WHERE l.book NOT IN (SELECT value FROM json_each(?))"
                )
                params = (json.dumps(sorted(int(bid) for bid in hidden_ids)),)
                rows = conn.get(sql, params)
                return int(rows[0][0] or 0) if rows else 0
        except Exception:
            logging.exception("[MCP]failed to count visible authors via SQL")
        if visible_ids is not None:
            try:
                books = self._call_get_books_without_visibility(visible_ids)
                authors = set()
                for book in books or []:
                    for author in book.get("authors") or []:
                        authors.add(author)
                return len(authors)
            except Exception:
                logging.exception("[MCP]failed to count visible authors from books")
        return 0

    def _reading_range_enabled(self):
        return bool(CONF.get(constants.ALLOW_READ_RANGE_SETTING, False))

    def _book_in_user_reading_range(self, book, user):
        """token 用户视角下的阅读范围校验；未启用阅读范围时恒为 True。"""
        if not self._reading_range_enabled():
            return True
        if not isinstance(book, dict) or user is None:
            return False
        checker = getattr(self.base_handler, "is_book_in_reading_range", None)
        if not callable(checker):
            logging.error("[MCP]reading range checker unavailable; denying access")
            return False
        try:
            return bool(checker(book, user))
        except Exception:
            logging.exception("[MCP]reading range check failed")
            return False

    def _filter_ids_by_reading_range(self, ids, user):
        """按 token 用户阅读范围过滤 book_id，保持原有顺序。"""
        ids = list(ids or [])
        if not self._reading_range_enabled() or not ids:
            return ids
        raw_books = self._call_get_books_without_visibility(ids)
        by_id = {}
        for book in raw_books or []:
            try:
                by_id[int(book["id"])] = book
            except (KeyError, TypeError, ValueError):
                continue
        result = []
        for raw_id in ids:
            try:
                bid = int(raw_id)
            except (TypeError, ValueError):
                continue
            book = by_id.get(bid)
            if book is not None and self._book_in_user_reading_range(book, user):
                result.append(raw_id)
        return result

    def _fetch_book_for_mcp_user(self, book_id, user, raise_exception=False):
        """以 MCP token 用户身份取书：关闭 handler 可见性过滤后由 MCP 自行校验。"""
        if user is None:
            return None
        book = self._call_get_book_without_visibility(
            book_id, raise_exception=raise_exception
        )
        if not book:
            return None
        actual_id = book.get("id", book_id) if isinstance(book, dict) else book_id
        if not self._user_can_view_book(actual_id, user):
            return None
        if not self._book_in_user_reading_range(book, user):
            return None
        return book

    def _cleanup_expired_tokens(self):
        """清理过期的token"""
        current_time = time.time()
        expired_tokens = [token for token, info in self.authenticated_tokens.items()
                          if current_time > info["expires_at"]]

        for token in expired_tokens:
            del self.authenticated_tokens[token]

        if expired_tokens:
            logging.info(f"Cleaned up {len(expired_tokens)} expired tokens")

    def get_authenticated_users(self) -> Dict[str, Any]:
        """获取当前已认证的用户列表（用于调试/管理）"""
        self._cleanup_expired_tokens()
        return {
            "active_tokens": len(self.authenticated_tokens),
            "users": [
                {
                    "username": info["username"],
                    "created_at": info["created_at"],
                    "expires_at": info["expires_at"]
                }
                for info in self.authenticated_tokens.values()
            ]
        }

    async def login(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """用户登录获取访问令牌"""
        try:
            from webserver.models import Reader

            username = arguments.get("username", "").strip().lower()
            password = arguments.get("password", "").strip()
            from webserver.base.auth_security import audit_auth, login_rate_limiter, verify_dummy_password

            ip = getattr(getattr(self.base_handler, "request", None), "remote_ip", "") if self.base_handler else ""
            decision = login_rate_limiter.check("device", username, ip)
            if decision.blocked:
                audit_auth("AUTH_RATE_LIMITED", "mcp", username, ip, retry_after=decision.retry_after)
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Too many failed attempts, try again later", "retry_after": decision.retry_after}))]

            if not username or not password:
                return [TextContent(type="text",
                                    text=json.dumps({"status": "error", "message": "Missing username or password"}))]

            if not self.base_handler:
                return [TextContent(type="text",
                                    text=json.dumps({"status": "error", "message": "Service not available"}))]

            user = self.base_handler.sqlite_session.query(Reader).filter(Reader.username == username).first()
            if not user:
                verify_dummy_password(password)
                login_rate_limiter.record_failure("device", username, ip)
                audit_auth("AUTH_LOGIN_FAILED", "mcp", username, ip, reason="no_user")
                return [TextContent(type="text",
                                    text=json.dumps({"status": "error", "message": "Invalid username or password"}))]

            verified = user.verify_password(password)
            if not verified.ok:
                login_rate_limiter.record_failure("device", username, ip)
                audit_auth("AUTH_LOGIN_FAILED", "mcp", username, ip, user_id=user.id, reason="bad_password")
                return [TextContent(type="text",
                                    text=json.dumps({"status": "error", "message": "Invalid username or password"}))]

            if not user.active or not user.can_login():
                audit_auth("AUTH_LOGIN_FAILED", "mcp", username, ip, user_id=user.id, reason="inactive")
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Access denied"}))]

            login_rate_limiter.record_success("device", username, ip)
            if verified.needs_upgrade:
                user.upgrade_password(password)
            audit_auth("AUTH_LOGIN_SUCCESS", "mcp", username, ip, user_id=user.id)
            token = self._generate_token_with_user_info(user)

            logging.info("Generated new MCP token for user %s, total tokens: %s", username, len(self.authenticated_tokens))

            result = {
                "status": "success",
                "token": token,
                "user": {
                    "id": user.id,
                    "username": user.username,
                    "name": user.name,
                    "is_admin": user.is_admin(),
                    "is_active": user.is_active()
                },
                "expires_in_hours": self.TOKEN_EXPIRE_HOURS,
                "reused": False
            }

            logging.info(f"MCP login successful for user: {username}")
            return [TextContent(type="text", text=json.dumps(result))]

        except Exception as e:
            error_msg = f"Login failed: {str(e)}"
            logging.error(error_msg)
            logging.error(traceback.format_exc())
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    async def get_books(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """获取书籍列表"""
        # 验证token
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        try:
            user = self._get_mcp_user(user_info)
            if not user:
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "User not found"}))]

            page = max(0, arguments.get("page", 1) - 1)
            page_size = arguments.get("page_size", 20)
            page_size = max(min(page_size, 20), 10)
            cmts = arguments.get("include_comments", False)
            desc = arguments.get("desc", True)

            self.base_handler.calibre_db.sort(field="id", ascending=(not desc))
            start = page * page_size
            end = start + page_size
            all_ids = list(self.base_handler.calibre_db_cache.search(""))
            all_ids.sort(reverse=desc)
            # 先按 token 用户过滤不可见私藏书，再分页：避免隐藏书占页/空页
            visible_ids = self._filter_visible_book_ids(all_ids, user)

            books = []
            if self._reading_range_enabled():
                # 阅读范围需要读元数据判断：先按 token 用户过滤再分页
                raw_books = (
                    self._call_get_books_without_visibility(visible_ids)
                    if visible_ids else []
                )
                by_id = {}
                for raw_book in raw_books or []:
                    try:
                        by_id[int(raw_book["id"])] = raw_book
                    except (KeyError, TypeError, ValueError):
                        continue
                filtered_ids = []
                for raw_id in visible_ids:
                    try:
                        bid = int(raw_id)
                    except (TypeError, ValueError):
                        continue
                    raw_book = by_id.get(bid)
                    if raw_book is not None and self._book_in_user_reading_range(raw_book, user):
                        filtered_ids.append(bid)
                page_ids = filtered_ids[start:end]
                page_books = [by_id[bid] for bid in page_ids if bid in by_id]
                if page_books:
                    cdn_url = self.base_handler.cdn_url
                    books = [MCPBookFormatter(b, cdn_url).format(cmts) for b in page_books]
            else:
                page_ids = visible_ids[start:end]
                if page_ids:
                    cdn_url = self.base_handler.cdn_url
                    raw_books = self._call_get_books_without_visibility(page_ids)
                    books = [MCPBookFormatter(b, cdn_url).format(cmts) for b in raw_books]

            if not books:
                return [TextContent(type="text", text=json.dumps({"status": "success", "message": _(u"没有找到书籍"), "books": []}))]
            return [TextContent(type="text", text=json.dumps(books))]
        except Exception as e:
            logging.error(f"Error listing books: {e}")
            logging.error(traceback.format_exc())
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": _(u"列举书籍时发生错误: %s") % str(e)}))]

    async def update_book_info(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """更新书籍详细信息"""
        # 验证token
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        try:
            book_id = arguments.get("book_id")
            if not book_id:
                return [TextContent(type="text", text=json.dumps({"status": "error",
                                                                  "message": "Missing required parameter: book_id"}))]

            # 支持的字段
            supported_keys = ["title", "authors", "isbn", "comments", "tags"]

            # 先解析 token 用户：未授权调用方不得看到任何书名/元数据
            user = self._get_mcp_user(user_info)
            if not user:
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "User not found"}))]

            if not user.can_edit():
                return [TextContent(type="text", text=json.dumps({"status": "error",
                                                                  "message": "Permission denied: cannot edit books"}))]

            # 获取书籍（关闭 handler 侧可见性过滤，由 MCP 按 token 用户校验）
            try:
                book = self._fetch_book_for_mcp_user(book_id, user, raise_exception=False)
            except Exception:
                book = None
            if not book:
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": f"Book not found: {book_id}"}))]
            bid = book["id"]

            # 检查权限 - 需要管理员权限或者是书籍拥有者
            if not (_user_is_admin(user) or self.base_handler.is_book_owner(bid, user_info["user_id"])):
                return [TextContent(type="text", text=json.dumps({"status": "error",
                                                                  "message": "Permission denied: not book owner or admin"}))]

            # 获取当前书籍元数据
            mi = self.base_handler.calibre_db.get_metadata(bid, index_is_id=True)
            if not mi:
                return [TextContent(type="text", text=json.dumps({"status": "error",
                                                                  "message": "Failed to get book metadata"}))]

            # 记录更新的字段
            updated_fields = []

            # 更新指定的字段
            for key in supported_keys:
                if key in arguments and key != "token":  # 排除token字段
                    val = arguments[key]
                    if key == "authors" and isinstance(val, str):
                        # 如果authors是字符串，转换为列表
                        val = [val.strip()] if val.strip() else []
                    elif key in ("authors", "tags") and isinstance(val, list):
                        # 确保authors&tags列表中的每个元素都是字符串
                        val = [str(author).strip() for author in val if str(author).strip()]
                    elif key == COLUMN_CATEGORY:
                        val = str(val).strip()
                    elif key == "comments":
                        val = sanitize_book_comments(val)

                    mi.set(key, val)
                    updated_fields.append(f"{key}: {val}")

            if not updated_fields:
                return [TextContent(type="text", text=json.dumps({"status": "error",
                                                                  "message": "No valid fields to update"}))]

            # 保存元数据
            self.base_handler.calibre_db.set_metadata(bid, mi, force_changes=True)
            if COLUMN_CATEGORY in arguments:
                # 同步更新calibre的category列（如果有传入category参数）
                category_val = arguments[COLUMN_CATEGORY]
                self.base_handler.calibre_db_cache.set_field(CALIBRE_COLUMN_CATEGORY, {book_id: category_val})

            result = {
                "status": "success",
                "message": f"Successfully updated book (ID: {bid})",
                "updated_fields": updated_fields,
                "updated_by": user_info["username"]
            }
            logging.info(f"Book {bid} updated via MCP by {user_info['username']}: {updated_fields}")

            return [TextContent(type="text", text=json.dumps(result))]

        except Exception as e:
            error_msg = f"Error updating book info: {str(e)}"
            logging.error(error_msg)
            logging.error(traceback.format_exc())
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    async def logout(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """用户登出，删除token"""
        try:
            token = arguments.get("token")
            if not token:
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Missing token parameter"}))]

            if token in self.authenticated_tokens:
                username = self.authenticated_tokens[token]["username"]
                del self.authenticated_tokens[token]
                logging.info(f"User {username} logged out, token removed")
                return [TextContent(type="text", text=json.dumps({"status": "success", "message": "Logged out successfully"}))]
            else:
                return [TextContent(type="text", text=json.dumps({"status": "error",
                                                                  "message": "Token not found or already expired"}))]

        except Exception as e:
            error_msg = f"Logout failed: {str(e)}"
            logging.error(error_msg)
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    async def query_book_metadata(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """Query book metadata online by title or ISBN."""
        # 验证token
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        try:
            title = arguments.get("title", "").strip()
            isbn = arguments.get("isbn", "").strip()

            if not title and not isbn:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "At least one of 'title' or 'isbn' is required"
                }))]

            # 使用BookSearch查询图书元数据。search_books 同步等待各信息源插件（最长
            # 60s），直接调用会冻住 tornado ioloop，下放线程池执行
            books = await utils.run_in_threadpool(
                BookSearch.search_books,
                title=title if title else None,
                isbn=isbn if isbn else None,
            )

            if not books:
                return [TextContent(type="text", text=json.dumps({
                    "status": "success",
                    "message": "No books found from online resource",
                    "books": []
                }))]

            # 格式化返回结果
            formatted_books = []
            for book in books:
                comments = book.get("comments", "")
                if comments:
                    comments = sanitize_book_comments(comments)
                book_info = {
                    "title": book.get("title", ""),
                    "authors": book.get("authors", []),
                    "author_sort": book.get("author_sort", ""),
                    "publisher": book.get("publisher", ""),
                    "isbn": book.get("isbn", ""),
                    "isbn13": book.get("isbn13", ""),
                    "comments": comments,
                    "tags": book.get("tags", []),
                    "rating": book.get("rating", 0),
                    "pubdate": str(book.get("pubdate", "")) if book.get("pubdate") else "",
                    "cover_url": book.get("cover_url", ""),
                    "source": book.get("source", ""),
                    "provider_key": book.get("provider_key", ""),
                    "provider_value": book.get("provider_value", "")
                }
                formatted_books.append(book_info)

            result = {
                "status": "success",
                "message": f"Found {len(formatted_books)} book(s) online",
                "books": formatted_books,
                "queried_by": user_info["username"]
            }

            logging.info(f"Book metadata query by {user_info['username']}: title='{title}', isbn='{isbn}', "
                         f"found={len(formatted_books)} results")
            return [TextContent(type="text", text=json.dumps(result))]

        except Exception as e:
            error_msg = f"Error querying book metadata: {str(e)}"
            logging.error(error_msg)
            logging.error(traceback.format_exc())
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    async def auto_fill_book_info(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """Auto-fill book information from online sources."""
        # 验证token
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        try:
            book_ids = arguments.get("book_ids")
            title = arguments.get("title", "").strip()
            only_tags = arguments.get("only_tags", False)

            # 先检查用户与编辑权限：后续列表/结果只面向可编辑的 token 用户
            user = self._get_mcp_user(user_info)
            if not user:
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "User not found"}))]

            if not user.can_edit():
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Permission denied: cannot edit books"
                }))]

            # 如果提供了title，先搜索对应的书籍
            if title and not book_ids:
                # 搜索匹配的书籍，并过滤掉 token 用户不可见的私藏书
                raw_search_ids = self.base_handler.calibre_db_cache.search(title) or []
                search_ids = [bid for bid in raw_search_ids if self._user_can_view_book(bid, user)]
                search_ids = self._filter_ids_by_reading_range(search_ids, user)

                if not search_ids:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": f"No books found with title: {title}"
                    }))]

                if len(search_ids) == 1:
                    # 只有一本书，自动更新
                    book_ids = [search_ids[0]]
                else:
                    # 有多本书，返回列表让用户选择（不包含不可见私藏书的标题）
                    book_list = []
                    for bid in search_ids[:20]:  # 最多返回20本
                        try:
                            book = self._fetch_book_for_mcp_user(bid, user, raise_exception=False)
                            if not book:
                                continue
                            book_list.append({
                                "id": book["id"],
                                "title": book["title"],
                                "authors": book.get("authors", []),
                                "publisher": book.get("publisher", ""),
                                "isbn": book.get("isbn", "")
                            })
                        except Exception as e:
                            logging.error(f"Error getting book {bid}: {e}")

                    return [TextContent(type="text", text=json.dumps({
                        "status": "multiple_found",
                        "message": f"Found {len(search_ids)} books with title '{title}'. Please specify book_ids to update.",
                        "books": book_list,
                        "total": len(search_ids)
                    }))]

            # 验证book_ids参数
            if not book_ids:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Either book_ids or title parameter is required"
                }))]

            # 确保book_ids是列表
            if not isinstance(book_ids, list):
                book_ids = [book_ids]

            # 处理每本书的自动填充
            results = []
            success_count = 0
            failed_count = 0
            skipped_count = 0

            autofill_service = AutoFillService()

            for book_id in book_ids:
                try:
                    # 验证书籍ID
                    book_id = int(book_id)

                    # 检查书籍是否存在且对 token 用户可见
                    try:
                        book = self._fetch_book_for_mcp_user(book_id, user, raise_exception=False)
                    except Exception:
                        book = None
                    if not book:
                        results.append({
                            "book_id": book_id,
                            "status": "error",
                            "message": f"Book not found: {book_id}"
                        })
                        failed_count += 1
                        continue

                    # 检查权限（管理员或书籍拥有者）；未授权不返回标题
                    if not (_user_is_admin(user) or self.base_handler.is_book_owner(book_id, user_info["user_id"])):
                        results.append({
                            "book_id": book_id,
                            "status": "error",
                            "message": "Permission denied: not book owner or admin"
                        })
                        skipped_count += 1
                        continue

                    # 执行自动填充。auto_fill 内含联网搜索与 AI 请求，同步等待会冻住
                    # ioloop，下放线程池执行
                    success = await utils.run_in_threadpool(
                        autofill_service.auto_fill,
                        book_id,
                        only_tags=only_tags,
                        force_update=True,
                    )
                    if success:
                        results.append({
                            "book_id": book_id,
                            "title": book.get("title", ""),
                            "status": "success",
                            "message": "Book information updated successfully"
                        })
                        success_count += 1
                    else:
                        results.append({
                            "book_id": book_id,
                            "title": book.get("title", ""),
                            "status": "failed",
                            "message": "Failed to retrieve online information or no update needed"
                        })
                        failed_count += 1

                except ValueError:
                    results.append({
                        "book_id": book_id,
                        "status": "error",
                        "message": "Invalid book ID format"
                    })
                    failed_count += 1
                except Exception as e:
                    logging.error(f"Error auto-filling book {book_id}: {e}")
                    logging.error(traceback.format_exc())
                    results.append({
                        "book_id": book_id,
                        "status": "error",
                        "message": str(e)
                    })
                    failed_count += 1

            result = {
                "status": "completed",
                "message": f"Processed {len(book_ids)} book(s): {success_count} succeeded,"
                           f"{failed_count} failed, {skipped_count} skipped",
                "summary": {
                    "total": len(book_ids),
                    "success": success_count,
                    "failed": failed_count,
                    "skipped": skipped_count
                },
                "results": results,
                "updated_by": user_info["username"]
            }

            logging.info(f"Auto-fill completed by {user_info['username']}: {success_count}/{len(book_ids)} succeeded")
            return [TextContent(type="text", text=json.dumps(result))]

        except Exception as e:
            error_msg = f"Error in auto-fill operation: {str(e)}"
            logging.error(error_msg)
            logging.error(traceback.format_exc())
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    async def download_book(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """Download an ebook file from the collection."""
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        try:
            from webserver.models import Reader

            # 参数校验
            book_id = arguments.get("book_id")
            req_format = arguments.get("format")
            supported_formats = ["epub", "azw3", "pdf"]
            fallback_order = ["epub", "azw3", "pdf"]

            if book_id is None:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Missing required parameter: book_id"
                }))]

            if req_format is not None:
                req_format = str(req_format).strip().lower()
                if req_format not in supported_formats:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": f"Unsupported format: {req_format}. Only epub, azw3, pdf are supported"
                    }))]

            # 权限校验（与 BookDownload 一致）
            user = self.base_handler.sqlite_session.query(Reader).get(user_info["user_id"])
            if not user:
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "User not found"}))]

            if not user.can_save():
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Permission denied: user cannot download books"
                }))]
            if not user.is_active():
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Permission denied: inactive user"
                }))]

            # 查书（由 MCP 按 token 用户校验可见性）
            book = self._fetch_book_for_mcp_user(int(book_id), user, raise_exception=False)
            if not book:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": f"Book not found: {book_id}"
                }))]

            # 选格式：指定则校验存在；未指定按 epub -> azw3 -> pdf 顺序
            if req_format:
                selected_format = req_format
                if f"fmt_{selected_format}" not in book:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": f"Book {book['id']} does not have format: {selected_format}"
                    }))]
            else:
                selected_format = None
                for fmt in fallback_order:
                    if f"fmt_{fmt}" in book:
                        selected_format = fmt
                        break
                if not selected_format:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "No downloadable format found for this book (epub/azw3/pdf)"
                    }))]

            file_path = book.get(f"fmt_{selected_format}")
            if not file_path or not os.path.exists(file_path):
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": f"Book file not found for format: {selected_format}"
                }))]

            # 下载计数
            from webserver.models import Reading
            from webserver.services.download_quota_service import DownloadQuotaService
            DownloadQuotaService.charge(user, book["id"], selected_format, Reading.PROTOCOL_WEB, consume_quota=False)

            with open(file_path, "rb") as f:
                file_data = f.read()

            result = {
                "status": "success",
                "book_id": book["id"],
                "title": book.get("title", ""),
                "format": selected_format,
                "filename": f"{book['id']}-{book.get('title', 'book')}.{selected_format}",
                "file_size": len(file_data),
                "file_content": base64.b64encode(file_data).decode("ascii"),
                "downloaded_by": user_info["username"]
            }

            logging.info(
                f"Book downloaded via MCP by {user_info['username']}: "
                f"book_id={book['id']}, format={selected_format}, size={len(file_data)}"
            )
            return [TextContent(type="text", text=json.dumps(result))]

        except Exception as e:
            error_msg = f"Error downloading book: {str(e)}"
            logging.error(error_msg)
            logging.error(traceback.format_exc())
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    async def upload_book(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """Upload a new ebook file to the collection."""
        # 验证token
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        try:
            from calibre.ebooks.metadata.meta import get_metadata
            from webserver.models import Reader

            # 检查用户权限
            user = self.base_handler.sqlite_session.query(Reader).get(user_info["user_id"])
            if not user:
                return [TextContent(type="text", text=json.dumps({"status": "error", "message": "User not found"}))]

            # 检查是否允许上传（必须读"有效"访客开关：REQUIRE_LOGIN 下恒为 False，
            # 否则遗留的访客上传开关为真时，没有上传权限的账号也能上传）
            from webserver.services.book_access_service import BookAccessService

            if not BookAccessService.guest_upload_allowed():
                # Reader 没有 is_guest()（游客是 handler.current_user=None），token 用户按登录用户处理
                is_guest_check = getattr(user, "is_guest", None)
                if callable(is_guest_check) and is_guest_check():
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "Permission denied: guest users cannot upload books"
                    }))]
                if not user.can_upload():
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "Permission denied: user cannot upload books"
                    }))]

            # 获取参数
            filename = arguments.get("filename", "").strip()
            file_content_base64 = arguments.get("file_content", "").strip()
            target_book_id = arguments.get("book_id")

            if not filename:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Missing required parameter: filename"
                }))]

            if not file_content_base64:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Missing required parameter: file_content"
                }))]

            # 解码base64文件内容
            try:
                file_data = base64.b64decode(file_content_base64)
            except Exception as e:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": f"Invalid base64 file content: {str(e)}"
                }))]

            # 检查文件大小（50MB = 50 * 1024 * 1024 bytes）
            max_size = 50 * 1024 * 1024
            if len(file_data) > max_size:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": f"File size exceeds limit: {len(file_data)} bytes (max: {max_size} bytes)"
                }))]

            # 处理文件名编码
            def convert_encoding(s):
                try:
                    return s.group(0).encode("latin1").decode("utf8")
                except Exception:
                    return s.group(0)

            filename = re.sub(r"[\x80-\xFF]+", convert_encoding, filename)
            logging.info(f"MCP upload book filename = {repr(filename)}")

            # 验证文件格式
            fmt = os.path.splitext(filename)[1]
            fmt = fmt[1:] if fmt else None
            if not fmt:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": "Invalid filename: no file extension"
                }))]

            fmt = fmt.lower()
            # 限制为epub/pdf/azw3格式
            supported_formats = ['epub', 'pdf', 'azw3']
            if fmt not in supported_formats:
                return [TextContent(type="text", text=json.dumps({
                    "status": "error",
                    "message": f"Unsupported format: {fmt}. Only epub, pdf, azw3 are supported"
                }))]

            # 指定了 book_id 时，在任何文件写入之前先校验目标书籍存在且当前用户有权编辑
            if target_book_id is not None and str(target_book_id).strip() != "":
                try:
                    target_book_id = int(str(target_book_id).strip())
                except (TypeError, ValueError):
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "Invalid book_id"
                    }))]
                if target_book_id <= 0:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "Invalid book_id"
                    }))]
                target_book = self._fetch_book_for_mcp_user(target_book_id, user, raise_exception=False)
                if not target_book:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": f"Book not found: {target_book_id}"
                    }))]
                if not user.can_edit() or not (
                    _user_is_admin(user) or self.base_handler.is_book_owner(target_book_id, user.id)
                ):
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "Permission denied: not book owner or admin"
                    }))]
            else:
                target_book_id = None

            # 保存文件到临时路径
            upload_path = CONF.get("upload_path", "/tmp")
            fpath = os.path.join(upload_path, filename)
            with open(fpath, "wb") as f:
                f.write(file_data)
            logging.info(f"Saved upload file to [{fpath}]")

            try:
                # 检查是否为添加格式到已有书籍
                if target_book_id:
                    return await self._add_format_to_existing_book(
                        target_book_id, fpath, fmt, user_info
                    )

                # 读取电子书元数据
                failed = False
                with open(fpath, "rb") as stream:
                    mi = get_metadata(stream, stream_type=fmt, use_libprs_metadata=True)
                    if mi.title and mi.title == CALIBRE_ERROR_FLAG:
                        logging.error(f"Failed to get metadata for {fpath}, reason: {mi.comments}")
                        failed = True
                    mi.title = utils.super_strip(mi.title)
                    if mi.author_sort == "Unknown" and mi.authors and len(mi.authors) > 0:
                        mi.authors = [utils.super_strip(a) for a in mi.authors]
                    else:
                        mi.authors = [utils.super_strip(mi.author_sort)]

                if failed:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "Cannot recognize this ebook file or it is DRM protected"
                    }))]

                if mi.comments:
                    mi.comments = sanitize_book_comments(mi.comments)

                # 对于PDF格式的特殊处理
                if fmt == "pdf":
                    title = mi.title.strip() if mi.title else ""
                    if not title or title.find(_(u"下载工具")) >= 0:
                        mi.title = utils.remove_zlibrary_suffix(filename.replace("." + fmt, ""))
                    if mi.authors is None or len(mi.authors) == 0 or mi.authors[0].lower() == "unknown":
                        mi.authors = [_(u"佚名")]

                logging.info(f"Upload book title = {repr(mi.title)}")

                # 检查是否存在同名书籍：只合并当前用户可编辑的候选（can_edit + 管理员/所有者）
                books = self.base_handler.calibre_db.books_with_same_title(mi)
                if books:
                    if not user.can_edit():
                        books = []
                    elif not _user_is_admin(user):
                        from webserver.models import Item

                        owned_ids = {
                            row[0]
                            for row in self.base_handler.sqlite_session.query(Item.book_id)
                            .filter(Item.collector_id == user.id, Item.book_id.in_(books))
                            .all()
                        }
                        books = [bid for bid in books if bid in owned_ids]
                if books:
                    book_id = None
                    for bid in books:
                        b = self.base_handler.calibre_db.get_metadata(bid, index_is_id=True)
                        # 如果是实体书，则跳过
                        if b.get(CALIBRE_COLUMN_BOOK_TYPE, BOOK_TYPE_EBOOK) == BOOK_TYPE_PHYSICAL:
                            continue
                        if b.get("authors", "") != mi.authors:
                            continue
                        if fmt.upper() in b.formats:
                            return [TextContent(type="text", text=json.dumps({
                                "status": "error",
                                "message": f"Book '{mi.title}' already has {fmt.upper()} format",
                                "book_id": b.get("id")
                            }))]
                        if book_id is None:
                            book_id = b.get("id")

                    # 添加格式或创建新书
                    if book_id is None:
                        book_id = await self._add_new_book_via_mcp(mi, [fpath], user_info["user_id"])
                    else:
                        self.base_handler.calibre_db.add_format(book_id, fmt.upper(), fpath, True)
                else:
                    book_id = await self._add_new_book_via_mcp(mi, [fpath], user_info["user_id"])

                result = {
                    "status": "success",
                    "message": "Book uploaded successfully",
                    "book_id": book_id,
                    "title": mi.title,
                    "authors": mi.authors,
                    "format": fmt.upper(),
                    "uploaded_by": user_info["username"]
                }

                logging.info(f"Book uploaded via MCP by {user_info['username']}: {mi.title} (ID: {book_id})")
                return [TextContent(type="text", text=json.dumps(result))]

            finally:
                # 清理临时文件
                if os.path.exists(fpath):
                    os.remove(fpath)
                    logging.debug(f"Cleaned up temporary file: {fpath}")

        except Exception as e:
            error_msg = f"Error uploading book: {str(e)}"
            logging.error(error_msg)
            logging.error(traceback.format_exc())
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    async def _add_new_book_via_mcp(self, mi, fpaths, user_id: int) -> int:
        """添加新书籍（MCP专用版本，自动补全不阻塞事件循环）"""
        from webserver.models import Item

        book_id = self.base_handler.calibre_db.import_book(mi, fpaths)
        self.base_handler.increase_history_count("upload_history")
        item = Item()
        item.book_id = book_id
        item.collector_id = user_id
        self.base_handler.sqlite_session.add(item)
        self.base_handler.sqlite_session.commit()
        if CONF.get(AUTO_FILL_META, False):
            # auto_fill 含联网/AI 请求：经后台异步服务队列调度（正常模式仅入队立即返回）；
            # 若单测/特殊环境关闭 async_mode，则下放线程池避免阻塞 ioloop。
            try:
                autofill_service = AutoFillService()
                if autofill_service.async_mode():
                    autofill_service.auto_fill_async(book_id)
                else:
                    await utils.run_in_threadpool(autofill_service.auto_fill, book_id)
            except Exception as err:
                logging.warning("[MCP]auto_fill after upload failed for book %s: %s", book_id, err)
        return book_id

    async def _add_format_to_existing_book(self, book_id: int, fpath: str,
                                           fmt: str, user_info: dict) -> Sequence[TextContent]:
        """向已存在的书籍添加新格式文件"""
        # 先解析 token 用户，再取书（由 MCP 按 token 用户校验可见性）
        user = self._get_mcp_user(user_info)
        if not user:
            return [TextContent(type="text", text=json.dumps({
                "status": "error",
                "message": "User not found"
            }))]

        book = self._fetch_book_for_mcp_user(book_id, user, raise_exception=False)
        if not book:
            return [TextContent(type="text", text=json.dumps({
                "status": "error",
                "message": f"Book not found: {book_id}"
            }))]

        # 检查权限：具备编辑权限位，且为管理员或书籍所有者
        if not user.can_edit() or not (
            _user_is_admin(user) or self.base_handler.is_book_owner(book_id, user.id)
        ):
            return [TextContent(type="text", text=json.dumps({
                "status": "error",
                "message": "Permission denied: not book owner or admin"
            }))]

        # 检查格式是否已存在
        if f"fmt_{fmt}" in book:
            return [TextContent(type="text", text=json.dumps({
                "status": "error",
                "message": f"Book already has {fmt.upper()} format",
                "book_id": book_id
            }))]

        try:
            self.base_handler.calibre_db.add_format(book_id, fmt.upper(), fpath, True)
            logging.info(f"Successfully added {fmt.upper()} format to book {book_id}")

            try:
                try:
                    self.base_handler.save_book_meta(book_id, fmt=fmt, check_visibility=False)
                except TypeError as err:
                    if "check_visibility" not in str(err):
                        raise
                    self.base_handler.save_book_meta(book_id, fmt=fmt)
                logging.info(f"Metadata written to new format {fmt.upper()} for book {book_id}")
            except Exception as e:
                logging.warning(f"Failed to write metadata to new format: {e}")

            return [TextContent(type="text", text=json.dumps({
                "status": "success",
                "message": f"Successfully added {fmt.upper()} format to book",
                "book_id": book_id,
                "format": fmt.upper(),
                "uploaded_by": user_info["username"]
            }))]
        except Exception as e:
            logging.error(f"Failed to add format to book {book_id}: {e}")
            return [TextContent(type="text", text=json.dumps({
                "status": "error",
                "message": f"Failed to add format: {str(e)}"
            }))]

    async def get_books_count(self, arguments: dict[str, Any]) -> Sequence[TextContent]:
        """Get the current count of books in the collection."""
        # 验证token
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        try:
            if self.base_handler is None:
                books_count = 0
                author_count = 0
            else:
                user = self._get_mcp_user(user_info)
                if not user:
                    return [TextContent(type="text", text=json.dumps({
                        "status": "error",
                        "message": "User not found"
                    }))]
                hidden_ids = self._invisible_sole_book_ids(user)
                if hidden_ids is None:
                    books_count = 0
                    author_count = 0
                elif self._reading_range_enabled():
                    visible_ids = None
                    try:
                        all_ids = self.base_handler.calibre_db_cache.all_book_ids()
                        if isinstance(all_ids, (list, tuple, set, frozenset)):
                            visible_ids = [
                                bid for bid in all_ids if int(bid) not in hidden_ids
                            ]
                    except Exception:
                        logging.exception("[MCP]failed to enumerate books for count")
                        visible_ids = None
                    if visible_ids is None:
                        books_count = 0
                        author_count = 0
                    else:
                        raw_books = (
                            self._call_get_books_without_visibility(visible_ids)
                            if visible_ids else []
                        )
                        allowed_books = [
                            book for book in (raw_books or [])
                            if self._book_in_user_reading_range(book, user)
                        ]
                        books_count = len(allowed_books)
                        authors = set()
                        for book in allowed_books:
                            for author in book.get("authors") or []:
                                authors.add(author)
                        author_count = len(authors)
                elif not hidden_ids:
                    db = self.base_handler.calibre_db
                    books_count = db.count()
                    author_count = len(db.all_authors())
                else:
                    visible_ids = None
                    try:
                        all_ids = self.base_handler.calibre_db_cache.all_book_ids()
                        if isinstance(all_ids, (list, tuple, set, frozenset)):
                            visible_ids = [
                                bid for bid in all_ids if int(bid) not in hidden_ids
                            ]
                    except Exception:
                        logging.exception("[MCP]failed to enumerate books for count")
                        visible_ids = None
                    if visible_ids is not None:
                        books_count = len(visible_ids)
                    else:
                        try:
                            books_count = max(
                                int(self.base_handler.calibre_db.count()) - len(hidden_ids), 0
                            )
                        except Exception:
                            books_count = 0
                    author_count = self._count_visible_authors(hidden_ids, visible_ids)

            result = {
                "status": "success",
                "data": {
                    "books": books_count,
                    "authors": author_count
                },
                "message": f"Total {books_count} books, and {author_count} authors."
            }
            logging.info(f"Books count requested by {user_info['username']}, returning: {books_count}")
            return [TextContent(type="text", text=json.dumps(result))]
        except Exception as e:
            error_msg = f"Error getting books count: {str(e)}"
            logging.error(error_msg)
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": error_msg}))]

    def _native_tools(self):
        """MCP 独有、直接在进程内实现的工具；其余工具见 api_tools.API_TOOLS（与 mybooks skill 对齐）"""
        return {
            "login": self.login,
            "logout": self.logout,
            "get_books_count": self.get_books_count,
            "get_books": self.get_books,
            "update_book_info": self.update_book_info,
            "query_book_metadata": self.query_book_metadata,
            "auto_fill_book_info": self.auto_fill_book_info,
            "upload_book": self.upload_book,
            "download_book": self.download_book,
        }

    @staticmethod
    def _legacy_search_args(arguments: dict[str, Any]) -> dict[str, Any]:
        """兼容旧版 MCP search_books 的 rating/tags/create_time 参数，转成 Calibre 表达式并入 name"""
        exprs = []
        if arguments.get("rating"):
            exprs.append(f"rating:{arguments['rating']}")
        for tag in str(arguments.get("tags") or "").split(","):
            if tag.strip():
                exprs.append('tags:"%s"' % tag.strip().replace('"', '\\"'))
        if arguments.get("create_time"):
            exprs.append(f"date:{arguments['create_time']}")
        if not exprs:
            return arguments
        args = {k: v for k, v in arguments.items() if k not in ("rating", "tags", "create_time")}
        name = str(args.get("name") or "").strip()
        if name:
            # 普通关键字无法与表达式直接 AND，改用字段参数：关键字退化为书名/作者任一包含
            exprs.insert(0, '(title:"{0}" OR authors:"{0}")'.format(name.replace('"', '\\"')))
        args["name"] = " AND ".join(exprs)
        return args

    async def _api_request(self, user_info: Dict[str, Any], method: str, path: str,
                           params: Optional[Dict[str, Any]] = None, json: Any = None) -> Dict[str, Any]:
        """以 MCP 认证用户的身份，通过本机回环 HTTP 调用 MyBooks API（与 skill 走同一套 handler）"""
        from tornado.httpclient import AsyncHTTPClient, HTTPRequest
        from tornado.options import options
        from tornado.web import create_signed_value

        handler = self.base_handler
        secret = handler.application.settings["cookie_secret"]
        now = str(int(time.time()))
        from webserver.models import Reader

        user = handler.sqlite_session.query(Reader).filter(Reader.id == user_info["user_id"]).first()
        if not user or not user.active or not user.can_login():
            raise PermissionError("MCP user is no longer allowed to access the library")
        cookies = {
            "user_id": str(user.id),
            "auth_version": str(int(user.auth_version or 0)),
            "lt": now,
            "invited": now,
        }
        cookie_header = "; ".join(f"{k}={create_signed_value(secret, k, v).decode()}" for k, v in cookies.items())

        opts = options.as_dict()
        host = opts.get("host") or ""
        host = host if host not in ("", "0.0.0.0", "::") else "127.0.0.1"
        if ":" in host:
            host = f"[{host}]"
        url = f"http://{host}:{opts.get('port') or 8080}{path}"
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)

        # 透传原始请求的 Host/Proto，使返回的封面等链接指向对外地址而不是 127.0.0.1
        req = handler.request
        headers = {
            "Cookie": cookie_header,
            "X-Forwarded-Host": req.headers.get("X-Forwarded-Host", req.host),
            "X-Forwarded-Proto": req.headers.get("X-Forwarded-Proto", req.protocol),
            "X-Real-Ip": req.remote_ip or "",
        }
        body = None
        if method in ("POST", "PUT", "PATCH") or json is not None:
            body = json_lib.dumps(json if json is not None else {})
            headers["Content-Type"] = "application/json"

        resp = await AsyncHTTPClient().fetch(
            HTTPRequest(url, method=method, headers=headers, body=body, request_timeout=300,
                        follow_redirects=False, allow_nonstandard_methods=True),
            raise_error=False,
        )
        try:
            return json_lib.loads(resp.body)
        except Exception:
            text = (resp.body or b"")[:500].decode("utf-8", "replace")
            return {"err": "http.error", "code": resp.code, "msg": text or str(resp.error)}

    async def call_api_tool(self, tool_name: str, arguments: dict[str, Any]) -> Sequence[TextContent]:
        user_info = self._require_auth(arguments)
        if not user_info:
            return [TextContent(type="text", text=json.dumps({"status": "error", "message": "Authentication required"}))]

        args = {k: v for k, v in arguments.items() if k != "token"}
        if tool_name == "search_books":
            args = self._legacy_search_args(args)

        async def call(method, path, params=None, json=None):
            return await self._api_request(user_info, method, path, params=params, json=json)

        try:
            result = await API_TOOLS[tool_name].func(call, args)
        except PermissionError as e:
            self.authenticated_tokens.pop(str(arguments.get("token") or self.token or ""), None)
            result = {"status": "error", "message": str(e)}
        except Exception as e:
            logging.error(f"[MCP] tool {tool_name} failed: {e}")
            logging.error(traceback.format_exc())
            result = {"status": "error", "message": f"{tool_name} failed: {e}"}
        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    async def list_tools(self) -> list[Tool]:
        """获取可用工具列表"""
        tools = [
            Tool(
                name="get_books_count",
                description="Get the current count of books in the mybooks collection." + self.need_login_prompt,
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
            Tool(
                name="get_books",
                description="Get a list of books in the collection by page." + self.need_login_prompt,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "page": {
                            "type": "number",
                            "description": "Page number to retrieve books from, starting from 1"
                        },
                        "page_size": {
                            "type": "number",
                            "description": "Number of books per page, default and maximum is 10",
                            "default": 10
                        },
                        "desc": {
                            "type": "boolean",
                            "description": "Whether to sort the books id in descending order."
                        },
                        "include_comments": {
                            "type": "boolean",
                            "description": "Whether to include book comments in the response."
                                           "It could save tokens if not include comments.",
                            "default": False
                        }
                    },
                    "required": ["page"]
                }
            ),
            Tool(
                name="update_book_info",
                description="Update book information including title, authors, ISBN, comments, and category." + self.need_login_prompt,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "book_id": {
                            "type": ["string", "integer"],
                            "description": "ID of the book to update"
                        },
                        "title": {
                            "type": "string",
                            "description": "Book title"
                        },
                        "authors": {
                            "type": ["string", "array"],
                            "description": "Author name (string) or list of author names (array)",
                            "items": {
                                "type": "string"
                            }
                        },
                        "isbn": {
                            "type": "string",
                            "description": "ISBN number of the book"
                        },
                        "comments": {
                            "type": "string",
                            "description": "Book description or comments.For HTML contents, do not convert <> to &lt; and &gt;"
                        },
                        "tags": {
                            "type": ["string", "array"],
                            "description": "Tag name (string) or list of tag names (array)",
                            "items": {
                                "type": "string"
                            }
                        },
                        "category": {
                            "type": "string",
                            "description": "Category of the book. It is a free text field and can be used for any categorization purpose."
                        }
                    },
                    "required": ["book_id"]
                }
            ),
            Tool(
                name="query_book_metadata",
                description="Query book metadata online by title or ISBN. "
                            "This is useful for finding book information before adding it to the collection or "
                            "updating existing books." + self.need_login_prompt + "\n\n"
                            "Returns a list of books with metadata including:\n"
                            "- title: Book title\n"
                            "- authors: List of authors\n"
                            "- publisher: Publisher name\n"
                            "- isbn/isbn13: ISBN numbers\n"
                            "- comments: Book description\n"
                            "- tags: List of tags\n"
                            "- rating: Rating (0-10)\n"
                            "- pubdate: Publication date\n"
                            "- cover_url: Cover image URL\n"
                            "- source: Data source (douban/baike/youshu)\n",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Book title to search for"
                        },
                        "isbn": {
                            "type": "string",
                            "description": "ISBN number to search for"
                        }
                    },
                    "anyOf": [
                        {"required": ["title"]},
                        {"required": ["isbn"]}
                    ]
                }
            ),
            Tool(
                name="auto_fill_book_info",
                description="Automatically update book information from online sources (Douban, Baike, etc.). "
                            "This tool is preferred for updating existing books in the collection."
                            "This tool fetches and fills missing metadata including cover, description, tags, "
                            "publisher, and other details." + self.need_login_prompt + "\n\n"
                            "You can specify either book_ids or title:\n"
                            "- book_ids: Array of book IDs to update (can be a single ID or multiple IDs)\n"
                            "- title: Book title to search. If only one book matches, it will be auto-updated. "
                            "If multiple books match, a list will be returned for you to choose specific IDs.\n\n"
                            "Returns:\n"
                            "- When using title with multiple matches: list of books for selection\n"
                            "- When updating: summary of success/failed/skipped books with details for each book",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "book_ids": {
                            "type": ["array", "integer", "string"],
                            "description": "Book ID(s) to auto-fill. Can be a single ID or an array of IDs",
                            "items": {
                                "type": ["integer", "string"]
                            }
                        },
                        "title": {
                            "type": "string",
                            "description": "Book title to search for. If one book found, auto-update."
                                           "If multiple found, return list for selection."
                        },
                        "only_tags": {
                            "type": "boolean",
                            "description": "Whether to only update tags without changing other metadata.",
                            "default": False
                        }
                    },
                    "anyOf": [
                        {"required": ["book_ids"]},
                        {"required": ["title"]}
                    ]
                }
            ),
            # Tool(
            #     name="upload_book",
            #     description="Upload a new ebook file to the collection. Supports epub, pdf, and azw3 formats. "
            #                 "File size must be within 50MB." + self.need_login_prompt + "\n\n"
            #                 "Required parameters:\n"
            #                 "- filename: Name of the ebook file (including extension)\n"
            #                 "- file_content: Base64 encoded file content\n\n"
            #                 "Optional parameters:\n"
            #                 "- book_id: If specified, adds the file as a new format to an existing book instead of creating a new book\n\n"
            #                 "Returns:\n"
            #                 "- success: book_id, title, authors, format, and uploader info\n"
            #                 "- error: error message with details",
            #     inputSchema={
            #         "type": "object",
            #         "properties": {
            #             "filename": {
            #                 "type": "string",
            #                 "description": "Filename of the ebook (e.g., 'book.epub', 'document.pdf')"
            #             },
            #             "file_content": {
            #                 "type": "string",
            #                 "description": "Base64 encoded file content"
            #             },
            #             "book_id": {
            #                 "type": ["integer", "string"],
            #                 "description": "Optional: ID of existing book to add format to"
            #             }
            #         },
            #         "required": ["filename", "file_content"]
            #     }
            # ),
            # Tool(
            #     name="download_book",
            #     description="Download a book file from the collection in epub/azw3/pdf format." + self.need_login_prompt + "\n\n"
            #                 "Required parameters:\n"
            #                 "- book_id: ID of the book to download\n\n"
            #                 "Optional parameters:\n"
            #                 "- format: Specify one format from epub/azw3/pdf. "
            #                 "If omitted, it will auto-select by priority: epub -> azw3 -> pdf\n\n"
            #                 "Returns:\n"
            #                 "- success: base64 file content, selected format, and metadata\n"
            #                 "- error: book or format not found, or permission denied",
            #     inputSchema={
            #         "type": "object",
            #         "properties": {
            #             "book_id": {
            #                 "type": ["integer", "string"],
            #                 "description": "ID of the book to download"
            #             },
            #             "format": {
            #                 "type": "string",
            #                 "description": "Optional format: epub, azw3, or pdf"
            #             }
            #         },
            #         "required": ["book_id"]
            #     }
            # )
        ]
        tools += [Tool(name=t.name, description=t.description + self.need_login_prompt, inputSchema=t.input_schema())
                  for t in API_TOOLS.values()]
        if self.need_login:
            for tool in tools:
                schema = self._tool_input_schema(tool)
                required = schema.setdefault("required", [])
                if "token" not in required:
                    required.append("token")
                schema.setdefault("properties", {})["token"] = {
                    "type": "string",
                    "description": "Authentication token obtained t login"
                }

            tools.append(
                Tool(
                    name="login",
                    description="Authenticate with username and password to get access token",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "username": {
                                "type": "string",
                                "description": "Username for authentication"
                            },
                            "password": {
                                "type": "string",
                                "description": "Password for authentication"
                            }
                        },
                        "required": ["username", "password"]
                    }
                )
            )
            tools.append(
                Tool(
                    name="logout",
                    description="Logout and invalidate the authentication token obtained from login",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "token": {
                                "type": "string",
                                "description": "Authentication token to invalidate"
                            }
                        },
                        "required": ["token"]
                    }
                )
            )
        return tools

    @staticmethod
    def _tool_input_schema(tool: Tool) -> Dict[str, Any]:
        """Return a tool's mutable argument schema.

        mcp 1.x exposes the field as ``inputSchema``; mcp 2.x renamed the model
        field to ``input_schema`` (the camelCase name is only an alias). Reading
        both keeps the token injection working on either SDK version.
        """
        schema = getattr(tool, "inputSchema", None)
        if schema is None:
            schema = getattr(tool, "input_schema", None)
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
            if hasattr(tool, "input_schema"):
                tool.input_schema = schema
            else:
                tool.inputSchema = schema
        return schema

    def _create_jsonrpc_response(self, request_id: Any, result: Any = None, error: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        创建标准的JSON-RPC响应

        Args:
            request_id: 请求ID
            result: 成功时的结果数据
            error: 错误时的错误信息，格式为 {"code": int, "message": str}

        Returns:
            JSON-RPC响应字典
        """
        response = {
            "jsonrpc": "2.0",
            "id": request_id
        }

        if error is not None:
            response["error"] = error
        else:
            response["result"] = result

        return response

    def _create_tool_result(self, request_id: Any, content_text: str) -> Dict[str, Any]:
        """
        创建工具调用的结果响应

        Args:
            request_id: 请求ID
            content_text: 工具返回的文本内容

        Returns:
            JSON-RPC响应字典
        """
        return self._create_jsonrpc_response(
            request_id,
            result={"content": [{"type": "text", "text": content_text}]}
        )

    def create_initialization_options(self) -> Dict[str, Any]:
        """创建初始化选项，包含会话ID"""
        session_id = str(uuid.uuid4())
        logging.info(f"Creating MCP server with session ID: {session_id}")

        return {
            "protocolVersion": "2024-11-05",
            "capabilities": {
                "tools": {}
            },
            "serverInfo": {
                "name": "mybooks-mcp",
                "version": "0.1.0",
                "description": ("Local ebooks management system developed by PoxenStudio. "
                                "Use this tool to manage your ebook collection in mybooks, and query book info online."),
            },
            "sessionId": session_id
        }

    async def handle_request(self, request_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        统一处理MCP请求

        Args:
            request_data: JSON-RPC请求数据

        Returns:
            JSON-RPC响应数据
        """
        method = request_data.get("method")
        request_id = request_data.get("id")
        params = request_data.get("params", {})

        try:
            # 处理初始化请求
            if method == "initialize":
                init_options = self.create_initialization_options()
                return self._create_jsonrpc_response(request_id, result=init_options)

            # 处理工具列表请求（支持新旧两种方法名）
            elif method == "tools/list":
                tools = await self.list_tools()
                return self._create_jsonrpc_response(
                    request_id,
                    # by_alias is required: mcp>=2 names the model fields in snake_case
                    # (input_schema) and only exposes the spec's camelCase (inputSchema)
                    # through the alias. Dumping without it makes every client see an
                    # empty argument schema, so tool arguments are silently dropped.
                    result={"tools": [tool.model_dump(exclude_none=True, by_alias=True) for tool in tools]}
                )

            # 处理工具调用请求（支持新旧两种方法名）
            elif method == "tools/call":
                tool_name = params.get("name")
                arguments = params.get("arguments", {})

                handler = self._native_tools().get(tool_name)
                if handler is not None:
                    result = await handler(arguments)
                    return self._create_tool_result(request_id, result[0].text)
                if tool_name in API_TOOLS:
                    result = await self.call_api_tool(tool_name, arguments)
                    return self._create_tool_result(request_id, result[0].text)
                return self._create_jsonrpc_response(
                    request_id,
                    error={"code": -32601, "message": f"Unknown tool: {tool_name}"}
                )

            # 未知方法
            else:
                return self._create_jsonrpc_response(
                    request_id,
                    error={"code": -32601, "message": f"Method not found: {method}"}
                )

        except Exception as e:
            logging.error(f"Error handling MCP request: {e}")
            return self._create_jsonrpc_response(
                request_id,
                error={"code": -32603, "message": f"Internal error: {str(e)}"}
            )
