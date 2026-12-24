"""
Toolbox Core API 层
@author: PoxenStudio, 2026-8

给工具（无论是内置工具还是未来的外部插件）提供一份版本化、语义化的接口，把工具代码与
Calibre / SQLAlchemy 的内部实现细节解耦。设计背景见
`document/Toolbox_Dynamic_Design.md` 第二节。

`CoreAPI` 挂在 `BaseTool.api` 上（`BaseTool.__init__` 里构造），按命名空间划分：

- `CoreAPI.calibre`  —— Calibre 书库读写
- `CoreAPI.db`        —— 应用 SQLAlchemy 模型读写（Reader / Item）
- `CoreAPI.tasks`     —— 后台任务生命周期
- `CoreAPI.messages`  —— 站内消息
- `CoreAPI.storage`   —— 工具专属数据目录 + 持久配置
- `CoreAPI.settings`  —— 系统配置只读白名单（`SettingsAPI.ALLOWED_KEYS`）
- `CoreAPI.utils`     —— 通用文本/日期处理，转发 `webserver/utils.py` 里的纯函数

`BookMetadata`（本文件顶部）是 `CoreAPI.calibre.get_metadata`/`set_metadata`/`import_book`
用到的"书籍元数据"类型契约——一份结构化子类型（`typing.Protocol`）声明，不是重新实现的
类：运行时仍是原生 Calibre `Metadata` 实例，工具作者只需要
`from webserver.toolbox.core_api import BookMetadata` 做类型标注，不需要
`import calibre`。详见该类的 docstring。
"""
import errno
import hashlib
import json
import logging
import os
import datetime
import tempfile
from typing import Any, Callable, Dict, List, Optional, Protocol, runtime_checkable

from webserver import loader
from webserver.base.formatter import SimpleBookFormatter
from webserver.base.html_sanitize import sanitize_book_comments
from webserver.base.global_state import get_global_state
from webserver.i18n import _

# Core API 的语义化版本号，工具 manifest.json 里的 core_api_version 据此做兼容性检查
# 版本与 MyBooks 发行版/功能的对应：
#   1.3.0 -> v4.3.1
#   1.4.0 -> v4.4.2
#   1.5.0 -> 新增 calibre.get_category_with_count
CORE_API_VERSION = "1.5.0"


class _NamespaceBase:
    """各命名空间的公共基类：持有对宿主 BaseTool 实例的引用。

    不在 __init__ 时缓存 owner.db / owner.session ——它们是在每次
    `@AsyncService.register_service` 调用时才被重新赋值的（见
    `webserver/services/async_service.py` 的 `register_service`），所以这里的方法都要
    在被调用的那一刻才去读 `self._owner.db` / `self._owner.session`，不能提前缓存。
    """

    def __init__(self, owner):
        self._owner = owner


@runtime_checkable
class BookMetadata(Protocol):
    """`CoreAPI.calibre` 里"书籍元数据"这个概念的类型契约，结构对齐
    `calibre.ebooks.metadata.book.base.Metadata`，但只是一份 :pep:`544` 结构化子类型
    （`typing.Protocol`）声明，不是一个真正的实现类：

    - 运行时该方法实际传递/返回的**仍然是原本那个 Calibre `Metadata` 实例**，没有做任何
      字段搬运/复制/转换——这里只是给它一个不挂 `calibre.*` 模块路径的类型名，工具作者
      写 `from webserver.toolbox.core_api import BookMetadata` 做类型标注/IDE 补全即可，
      不需要（也不应该）直接 `import calibre`。
    - 之所以不用一个全新的 dataclass/普通类重新定义再互相转换：Calibre `Metadata` 本身是
      一个通过 `__getattr__`/`__setattr__` 代理到内部 `_data` 字典的动态对象（支持任意
      `#custom_column` 键、`is_null()`/`deepcopy()` 等一整套语义），重新定义一份等价类会
      需要在两边手动同步字段列表、还要写一次容易出 bug 的双向转换，维护成本远高于这里
      "只声明用得到的结构子集"的做法；Protocol 是纯静态类型层面的东西，没有任何运行时
      开销，也不会在 `isinstance()` 时误判（`@runtime_checkable` 只检查方法/属性是否存在，
      不检查类型）。
    - 只列出 Core API 实际用得到、值得对外承诺的字段；不在这份列表里的字段/自定义列，
      仍然可以通过下面的 `get(field, default)` 读到——这也是真实 `Metadata.get()` 的原样
      转发，行为与直接用 Calibre 的 `Metadata` 一致。
    """

    title: str
    title_sort: str
    authors: List[str]
    author_sort: str
    tags: List[str]
    comments: Optional[str]
    series: Optional[str]
    series_index: Optional[float]
    publisher: Optional[str]
    pubdate: Optional[datetime.datetime]
    languages: List[str]
    identifiers: Dict[str, str]
    rating: Optional[float]
    uuid: str

    def get(self, field: str, default: Any = None) -> Any:
        """读取任意字段（包括不在上面列表里的自定义列，如 `#mytags`），不存在时返回 default。"""
        ...

    def set(self, field: str, val: Any, extra: Any = None) -> None:
        """写入任意字段，`extra` 语义与 Calibre 原生 `Metadata.set()` 一致（如系列索引）。"""
        ...

    def is_null(self, field: str) -> bool:
        """判断某字段是否为"空值"（Calibre 对不同字段类型有各自的空值约定）。"""
        ...


class CalibreAPI(_NamespaceBase):
    """Calibre 书库访问。"""

    def search_books(self, query: str, max_results: int = 20, include_comments: bool = False) -> List[dict]:
        """按 Calibre 搜索语法查询书籍。

        Args:
            query: Calibre 搜索表达式（如 `tag:小说`）。
            max_results: 最多返回的书籍数。
            include_comments: 是否在结果里带上简介字段。

        Returns:
            dict 列表，含 id/title/authors/formats 等字段。
        """
        ids = list(self._owner.db.new_api.search(query))[:max_results]
        if not ids:
            return []
        books = self._owner.db.get_data_as_dict(ids=ids)
        cdn_url = get_global_state().cdn_url
        return [SimpleBookFormatter(b, cdn_url).format(include_comments) for b in books]

    def new_metadata(self, title: str, authors: Optional[List[str]] = None) -> BookMetadata:
        """构造一个新的元数据对象（常见于"生成新书"场景，配合 `import_book` 使用）。

        `BookMetadata` 只是类型契约，Protocol 本身不能被实例化——这个方法把真正的构造逻辑
        （即 `calibre.ebooks.metadata.book.base.Metadata(title, authors)`）收在这里，
        调用方因此不需要自己 `import calibre`。
        """
        from calibre.ebooks.metadata.book.base import Metadata
        return Metadata(title, authors or [_("未知作者")])

    def get_metadata(self, book_id: int, get_cover: bool = False, cover_as_data: bool = False) -> BookMetadata:
        """返回指定书籍的元数据对象。

        Args:
            book_id: 书籍 id。
            get_cover: 是否附带封面（返回对象上会带封面路径/数据，取决于 `cover_as_data`）。
            cover_as_data: 为 True 时封面以内存字节形式返回，而不是磁盘路径；仅在
                `get_cover=True` 时有意义。

        Returns:
            `BookMetadata`（类型契约见该类 docstring；运行时是原生 Calibre `Metadata`）。
        """
        if not get_cover and not cover_as_data:
            return self._owner.get_book_metadata(book_id)
        return self._owner.db.get_metadata(
            book_id, index_is_id=True, get_cover=get_cover, cover_as_data=cover_as_data
        )

    def set_metadata(self, book_id: int, mi: BookMetadata, force_changes: bool = True) -> None:
        """写回书籍元数据。

        Args:
            book_id: 书籍 id。
            mi: 新的元数据对象，通常是 `get_metadata`/`new_metadata` 得到的实例改好字段后传回。
            force_changes: 是否强制写入未显式标记为"已修改"的字段（对齐 Calibre 原生
                `set_metadata` 的同名参数）；默认 True，保证调用方直接改属性即可生效。
        """
        if getattr(mi, "comments", None):
            mi.comments = sanitize_book_comments(mi.comments)
        self._owner.db.set_metadata(book_id, mi, force_changes=force_changes)

    def get_data_as_dict(self, ids: List[int]) -> List[dict]:
        """按 book_id 列表批量返回书籍 dict。

        Args:
            ids: 书籍 id 列表。

        Returns:
            dict 列表，含 available_formats/title 等字段，顺序与 `ids` 无关。

        注意：Calibre 实现是遍历整个书库、逐条判断 `id in ids` 后才过滤，所以即使 `ids`
        只有几本书，耗时也与书库总量成正比；`ids` 为列表时每次判断还是 O(len(ids))。
        反复按单本调用（循环里传 `[book_id]`）会退化为 O(N²)，应一次传入全部 id；
        只需单个字段时改用 `get_field_map`。
        """
        return self._owner.db.get_data_as_dict(ids=ids)

    def cover(self, book_id: int) -> Optional[bytes]:
        """返回书籍封面的原始字节。

        Args:
            book_id: 书籍 id。

        Returns:
            封面图片的原始字节；没有封面时返回 None。
        """
        return self._owner.db.cover(book_id, index_is_id=True)

    def set_cover(self, book_id: int, cover: bytes) -> None:
        """设置书籍封面。

        Args:
            book_id: 书籍 id。
            cover: 封面图片的原始字节（如 JPEG/PNG 数据）。
        """
        self._owner.db.set_cover(book_id, cover)

    def import_book(self, mi: BookMetadata, formats: List[str]) -> Optional[int]:
        """将本地格式文件与给定元数据一并入库。

        Args:
            mi: 新书的元数据，通常由 `new_metadata` 构造。
            formats: 本地格式文件的绝对路径列表（如 `["/tmp/x.epub"]`）。

        Returns:
            新书的 book_id；入库失败时返回 None。
        """
        if getattr(mi, "comments", None):
            mi.comments = sanitize_book_comments(mi.comments)
        return self._owner.db.import_book(mi, formats)

    def search_ids(self, query: str) -> List[int]:
        """按 Calibre 搜索语法查询书籍，只取 id，不取详情。

        Args:
            query: Calibre 搜索表达式。

        Returns:
            排序后的 book_id 列表。
        """
        return sorted(self._owner.db.new_api.search(query))

    def get_custom(self, book_id: int, label: str):
        """读取单本书某个自定义列的值。

        Args:
            book_id: 书籍 id。
            label: 自定义列名，不带 `#` 前缀（如 `"book_type"`）；系统内已有的自定义列
                参见 `webserver/constants.py` 里的 `CALIBRE_COLUMN_*` 常量（去掉 `#` 前缀
                即为这里的 `label`），如 `CALIBRE_COLUMN_CATEGORY`("#category")、
                `CALIBRE_COLUMN_FOLDER`("#folder")、`CALIBRE_COLUMN_BOOK_TYPE`("#book_type")、
                `CALIBRE_COLUMN_PHY_COUNT`("#book_count")、`CALIBRE_COLUMN_EXT_LINK`("#ext_link")、
                `CALIBRE_COLUMN_LOCATION`("#location")、`CALIBRE_COLUMN_TRANSLATORS`("#translators")、
                `CALIBRE_COLUMN_CATALOG`("#catalog")。

        Returns:
            该列在该书上的值，类型取决于列本身（文本/数字/布尔/列表等）。
        """
        return self._owner.db.get_custom(book_id, label=label, index_is_id=True)

    def get_field_map(self, field: str, book_ids: List[int]) -> Dict[int, Any]:
        """批量读取同一个字段在多本书上的值，不构造完整元数据，适合全库统计。

        相对 `get_data_as_dict`：后者为每本书构造包含所有字段（含格式、路径、全部自定义列等）
        的完整 dict，书多时耗时、耗内存；本方法只读取一个字段，直接走内存缓存，开销小得多，
        且返回 `{book_id: value}`，可按 id 直接取值。只需单个字段时优先用本方法。

        Args:
            field: Calibre 字段名。内置字段直接写名字（如 `"tags"`、`"series"`、`"languages"`）；
                自定义列须带 `#` 前缀（如 `"#category"`），与 `get_custom` 的 label 不同。
            book_ids: 书籍 id 列表。为空时返回空 dict，**不会**回退为全部书籍；
                全库统计需自行传入全部 id（如 `all_book_ids()`）。

        Returns:
            `{book_id: value}`；值类型取决于字段（多值字段为 tuple，无值为 None 或空 tuple）。
            字段不存在时抛出 `KeyError`。
        """
        return self._owner.db.new_api.all_field_for(field, book_ids)

    def get_category_with_count(self, meta: str) -> List[dict]:
        """返回某个分类元数据的全部取值及各自关联的书籍数。

        Args:
            meta: 分类字段，支持 ``tag``、``author``、``publisher``、``series``、
                ``rating`` 和 ``language``。

        Returns:
            按关联书籍数降序排列的 ``{"id", "name", "count"}`` 字典列表，未关联书籍的
            分类值也会返回且 count 为 0。统计由书库数据库直接完成，不会逐本读取书籍元数据。

        Raises:
            ValueError: ``meta`` 不是支持的分类字段。
        """
        category_fields = {
            "tag": ("tags", "name", "tag"),
            "author": ("authors", "name", "author"),
            "publisher": ("publishers", "name", "publisher"),
            "series": ("series", "name", "series"),
            "rating": ("ratings", "rating", "rating"),
            "language": ("languages", "lang_code", "lang_code"),
        }
        try:
            table, name_column, link_field = category_fields[meta]
        except KeyError as err:
            raise ValueError(f"Unsupported category meta: {meta}") from err

        sql = f"""SELECT A.id, A.{name_column}, count(distinct B.book) as count
            FROM {table} AS A
            LEFT JOIN books_{table}_link AS B ON A.id = B.{link_field}
            GROUP BY A.id
            ORDER BY count DESC"""
        from webserver.handlers.base import BaseHandler

        with BaseHandler.db_lock:
            rows = self._owner.db.new_api.backend.conn.get(sql)
        return [{"id": row[0], "name": row[1], "count": row[2]} for row in rows]

    def set_custom(self, label: str, values: dict) -> None:
        """批量写入自定义列的值。

        Args:
            label: 自定义列名，不带 `#` 前缀；系统内已有的自定义列参见
                `webserver/constants.py` 里的 `CALIBRE_COLUMN_*` 常量（去掉 `#` 前缀即为
                这里的 `label`），如 `CALIBRE_COLUMN_CATEGORY`("#category")、
                `CALIBRE_COLUMN_FOLDER`("#folder")、`CALIBRE_COLUMN_BOOK_TYPE`("#book_type")、
                `CALIBRE_COLUMN_PHY_COUNT`("#book_count")、`CALIBRE_COLUMN_EXT_LINK`("#ext_link")、
                `CALIBRE_COLUMN_LOCATION`("#location")、`CALIBRE_COLUMN_TRANSLATORS`("#translators")、
                `CALIBRE_COLUMN_CATALOG`("#catalog")。
            values: `{book_id: value}`，一次性写入多本书。
        """
        self._owner.db.new_api.set_field(label, values)

    def remove_formats(self, values: dict) -> None:
        """批量删除格式文件。

        Args:
            values: `{book_id: [fmt, ...]}`，fmt 为格式名（如 `"EPUB"`）。
        """
        self._owner.db.new_api.remove_formats(values)

    def set_language(self, book_id: int, language: str) -> None:
        """设置书籍语言。

        Args:
            book_id: 书籍 id。
            language: 语言代码（如 `"zho"`/`"eng"`，ISO 639-2/B）。
        """
        self._owner.set_book_language(book_id, language)

    def all_book_ids(self) -> List[int]:
        """返回书库中所有书籍的 id 列表。"""
        return self._owner.get_all_book_ids()

    def import_file(
        self,
        user_id: int,
        file_path: str,
        title: str,
        authors: List[str],
        *,
        delete_after_import: bool = True,
    ) -> int:
        """将磁盘上的一个文件作为新书导入书库。

        Args:
            user_id: 发起导入的用户 id（用于记录/权限相关上下文）。
            file_path: 待导入文件的绝对路径。
            title: 书名。
            authors: 作者列表。
            delete_after_import: 导入成功后是否删除原始文件，默认 True。

        Returns:
            新书的 book_id。
        """
        return self._owner.import_file(
            user_id, file_path, title, authors, delete_after_import=delete_after_import
        )

    def merge_formats(self, source_book_id: int, target_book_id: int) -> list:
        """把源书的格式文件合并进目标书（合并后源书里对应格式被移动，不再重复保留）。

        Args:
            source_book_id: 源书 book_id。
            target_book_id: 目标书 book_id。

        Returns:
            实际合并过去的格式名列表。
        """
        return self._owner.merge_book_formats(source_book_id, target_book_id)

    def add_format(self, book_id: int, fmt: str, file_path: str, replace: bool = True) -> None:
        """给书籍添加一个格式文件。

        Args:
            book_id: 书籍 id。
            fmt: 格式名（如 `"EPUB"`），大小写不敏感，Calibre 内部会统一处理。
            file_path: 本地格式文件的绝对路径。
            replace: 该书已存在同名格式时是否替换，默认 True；传 False 时若已存在同格式则
                不做任何修改（对应 Calibre 原生 `add_format` 的同名参数）。
        """
        self._owner.db.add_format(book_id, fmt, file_path, index_is_id=True, replace=replace)

    def format_abspath(self, book_id: int, fmt: str) -> Optional[str]:
        """返回某本书某个格式文件在磁盘上的绝对路径。

        Args:
            book_id: 书籍 id。
            fmt: 格式名（如 `"EPUB"`）。

        Returns:
            绝对路径；该格式不存在时返回 None。
        """
        return self._owner.db.format_abspath(book_id, fmt, index_is_id=True)

    def delete_book(self, book_id: int) -> None:
        """从书库中删除一本书（含其所有格式文件）。

        Args:
            book_id: 书籍 id。
        """
        self._owner.delete_book_by_id(book_id)


class AppDBAPI(_NamespaceBase):
    """应用数据库访问（Reader / Item），不暴露裸的 SQLAlchemy Session。"""

    def get_item_by_book_id(self, book_id: int) -> Optional[dict]:
        """按 book_id 查找对应的 `Item` 记录（应用侧对每本 Calibre 书籍的附加信息，如入库人）。

        Args:
            book_id: Calibre 书籍 id。

        Returns:
            `{"id", "book_id", "collector_id"}`；不存在时返回 None。
        """
        from webserver.models import Item

        item = self._owner.session.query(Item).filter(Item.book_id == book_id).first()
        if not item:
            return None
        return {
            "id": item.id,
            "book_id": item.book_id,
            "collector_id": item.collector_id,
        }

    def create_item(self, book_id: int, collector_id: int) -> dict:
        """为一本书创建 `Item` 记录（登记入库人），并持久化。

        Args:
            book_id: Calibre 书籍 id。
            collector_id: 入库人（`Reader`）的用户 id。

        Returns:
            新建记录的 `{"id", "book_id", "collector_id"}`。
        """
        from webserver.models import Item

        item = Item()
        item.book_id = book_id
        item.collector_id = collector_id
        item.save()
        return {"id": item.id, "book_id": item.book_id, "collector_id": item.collector_id}

    def delete_item_by_book_id(self, book_id: int) -> None:
        """删除某本书对应的 `Item` 记录（不存在时静默跳过）。

        Args:
            book_id: Calibre 书籍 id。
        """
        from webserver.models import Item

        item = self._owner.session.query(Item).filter(Item.book_id == book_id).first()
        if item:
            self._owner.session.delete(item)
            self._owner.session.commit()

    def get_reader(self, user_id: int) -> Optional[dict]:
        """按用户 id 查找 `Reader`（应用用户账号）。

        Args:
            user_id: 用户 id。

        Returns:
            `{"id", "username", "name", "admin"}`；不存在时返回 None。
        """
        from webserver.models import Reader

        reader = self._owner.session.query(Reader).filter(Reader.id == user_id).first()
        if not reader:
            return None
        return {
            "id": reader.id,
            "username": reader.username,
            "name": reader.name,
            "admin": reader.admin,
        }


class TasksAPI(_NamespaceBase):
    """后台任务生命周期，转发给 `BaseTool` 现有实现（不改变行为）。"""

    def create_task(self, progress_data: Optional[dict] = None) -> int:
        """创建一个后台任务记录，供前端轮询进度。

        Args:
            progress_data: 任务的初始自定义数据（如描述、总数），可为 None。

        Returns:
            新建任务的 task_id。
        """
        return self._owner.create_task(progress_data=progress_data)

    def update_progress(
        self, task_id: int, progress: int, progress_data: Optional[dict] = None
    ) -> None:
        """更新任务进度。

        Args:
            task_id: `create_task` 返回的任务 id。
            progress: 进度百分比（0-100）。
            progress_data: 本次一并更新的自定义数据，可为 None（不更新）。
        """
        self._owner.update_task_progress(task_id, progress, progress_data=progress_data)

    def complete_task(self, task_id: int, error_message: Optional[str] = None) -> None:
        """标记任务结束。

        Args:
            task_id: `create_task` 返回的任务 id。
            error_message: 失败原因；为 None 时视为成功完成。
        """
        self._owner.complete_task(task_id, error_message=error_message)

    def make_progress_callback(
        self,
        task_id: int,
        progress_data_factory: Optional[Callable[[int], dict]] = None,
        outer_callback: Optional[Callable[[int], None]] = None,
    ) -> Callable[[int], None]:
        """构造一个 `(progress: int) -> None` 回调，内部自动调用 `update_progress`。

        便于把进度上报接进那些只接受单参数回调的循环/子调用里。

        Args:
            task_id: `create_task` 返回的任务 id。
            progress_data_factory: 可选，按当前 progress 生成本次的 progress_data。
            outer_callback: 可选，在更新进度之后再额外调用一次的回调（如日志/中止检查）。

        Returns:
            可直接传给循环体使用的回调函数。
        """
        return self._owner.make_progress_callback(
            task_id,
            progress_data_factory=progress_data_factory,
            outer_callback=outer_callback,
        )


class MessagesAPI(_NamespaceBase):
    """站内消息（`Message` 模型封装），供工具在后台任务之外再发一条持久化通知。"""

    def send_message(self, user_id: int, msg: str, status: str = "info") -> None:
        """给用户发一条站内信，等同于 `AsyncService.add_msg` 的逻辑；发送前会先清理该用户
        同内容的旧消息（避免重复刷屏）。

        Args:
            user_id: 接收消息的用户 id；为假值（0/None）时直接跳过，不发送。
            msg: 消息正文。
            status: 消息级别，如 `"info"`/`"warning"`/`"error"`，默认 `"info"`。
        """
        from webserver.models import Message

        if not user_id:
            return
        Message.cleanup_messages(user_id, msg)
        m = Message(user_id, status, msg)
        m.save()

    def cleanup_messages(self, user_id: int, msg_content: str, days: int = 31) -> int:
        """删除用户 `days` 天前发送过的同内容旧消息。

        Args:
            user_id: 用户 id。
            msg_content: 要匹配清理的消息正文。
            days: 保留天数，早于该天数的同内容消息会被删除，默认 31。

        Returns:
            实际删除的消息条数。
        """
        from webserver.models import Message

        return Message.cleanup_messages(user_id, msg_content, days=days)


class StorageAPI(_NamespaceBase):
    """工具专属数据目录 + 持久配置。"""

    CONFIG_FILENAME = "config.json"
    # 单个工具最多保留多少份损坏配置备份，防止反复损坏把目录撑满。
    CORRUPT_BACKUP_KEEP = 10
    # 目录 fsync 不可用时返回的 errno；不同平台不一定都有这些常量。
    _DIR_FSYNC_UNSUPPORTED_ERRNOS = frozenset(
        getattr(errno, name) for name in ("EINVAL", "ENOTSUP", "EOPNOTSUPP")
        if hasattr(errno, name)
    )

    def get_work_dir(self, unique_key: Optional[str] = None) -> str:
        """获取（并按需创建）该工具专属的临时工作目录。

        Args:
            unique_key: 可选的区分键（如任务 id），传入时每个 key 对应独立的子目录，避免
                并发任务互相覆盖文件；不传则返回工具共享的工作目录。

        Returns:
            工作目录的绝对路径。
        """
        return self._owner.get_work_dir(unique_key)

    def cleanup_work_dir(self, work_dir: str) -> None:
        """删除 `get_work_dir` 创建的工作目录及其内容。

        Args:
            work_dir: `get_work_dir` 返回的目录路径。
        """
        self._owner.cleanup_work_dir(work_dir)

    def _tool_dir(self) -> str:
        """该工具持久数据目录的绝对路径（不保证已创建）。"""
        return os.path.join(self._owner.TOOL_DATA_ROOT, self._owner.tool_id())

    def _config_path(self) -> str:
        """返回该工具持久配置文件（`config.json`）的绝对路径，目录不存在时自动创建。"""
        tool_dir = self._tool_dir()
        os.makedirs(tool_dir, exist_ok=True)
        return os.path.join(tool_dir, self.CONFIG_FILENAME)

    @staticmethod
    def _fsync_dir(directory: str) -> None:
        """把目录项（rename/unlink）刷盘。

        只跳过明确不支持目录 fsync 的平台/文件系统；真实 I/O 错误向上抛，
        避免调用方以为目录项已经持久化。
        """
        try:
            fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        except OSError as err:
            if err.errno in StorageAPI._DIR_FSYNC_UNSUPPORTED_ERRNOS:
                return
            if os.name == "nt" and err.errno in (errno.EACCES, errno.EPERM):
                return
            raise
        try:
            os.fsync(fd)
        except OSError as err:
            if err.errno not in StorageAPI._DIR_FSYNC_UNSUPPORTED_ERRNOS:
                raise
        finally:
            os.close(fd)

    @staticmethod
    def _corrupt_backup_path(path: str, raw: bytes) -> str:
        """损坏配置的备份路径：按内容寻址，同一份内容只留一份。"""
        digest = hashlib.sha256(raw).hexdigest()[:16]
        return "%s.corrupt-%s" % (path, digest)

    @staticmethod
    def _prune_corrupt_backups(path: str, keep_path: str) -> None:
        """最多保留 `CORRUPT_BACKUP_KEEP` 份备份，且刚写入的那份永不删除。"""
        tool_dir = os.path.dirname(path)
        prefix = StorageAPI.CONFIG_FILENAME + ".corrupt-"
        try:
            names = [n for n in os.listdir(tool_dir) if n.startswith(prefix)]
        except OSError as err:
            logging.warning(
                "[CoreAPI.storage] Failed to list corrupt backups: %s", err)
            return
        entries = []
        for name in names:
            full = os.path.join(tool_dir, name)
            if full == keep_path:
                continue
            try:
                entries.append((os.stat(full).st_mtime_ns, full))
            except OSError:
                continue
        keep_others = StorageAPI.CORRUPT_BACKUP_KEEP - 1
        excess = len(entries) - keep_others
        if excess <= 0:
            return
        entries.sort()
        deleted = False
        for _mtime_ns, full in entries[:excess]:
            try:
                os.unlink(full)
                deleted = True
            except OSError:
                pass
        if deleted:
            try:
                StorageAPI._fsync_dir(tool_dir)
            except OSError as err:
                logging.warning(
                    "[CoreAPI.storage] Failed to sync backup dir: %s", err)

    @classmethod
    def _archive_corrupt_config(cls, path: str, raw: bytes) -> str:
        """按原始字节归档损坏配置；同一份内容重复读取不会产生新备份。

        故意不删除 `config.json`：读路径不销毁任何文件，真正的覆盖由
        `set_config` 的原子 `os.replace` 完成。这样跨进程也没有“校验通过后
        文件被替换、再按路径误删新文件”的窗口。
        """
        backup = cls._corrupt_backup_path(path, raw)
        try:
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return backup
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            try:
                # umask 可能削掉 0o600 的位，显式收紧到仅属主可读写。
                os.chmod(backup, 0o600)
            except OSError as chmod_err:
                logging.warning(
                    "[CoreAPI.storage] Failed to restrict mode of %s: %s",
                    backup, chmod_err)
        except OSError:
            try:
                os.unlink(backup)
            except OSError:
                pass
            raise
        cls._fsync_dir(os.path.dirname(path))
        cls._prune_corrupt_backups(path, backup)
        logging.warning("[CoreAPI.storage] Corrupt config archived to %s", backup)
        return backup

    @classmethod
    def _preserve_corrupt_config(cls, path: str) -> None:
        """覆盖前确认现存配置可解析；损坏则先归档，归档失败直接抛出。"""
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            return
        try:
            json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            cls._archive_corrupt_config(path, raw)

    def get_config(self) -> dict:
        """读取该工具的持久配置（`config.json`），不存在或读取失败时返回空 dict。

        内容损坏（JSON/编码错误/解析器上限）时先把原始字节备份到
        `config.json.corrupt-<内容哈希>`，避免后续一次默认配置写回把原账号数据
        无可恢复地覆盖掉。备份按内容去重，读路径本身不删除也不改写
        `config.json`；权限/IO 错误不归档，保留原文件等下次重试。

        Returns:
            配置内容。
        """
        path = self._config_path()
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            return {}
        except OSError as err:
            # 权限/IO 错误不应被当成损坏文件搬走；保留原文件等下次重试。
            logging.warning(
                "[CoreAPI.storage] Failed to read config %s: %s", path, err)
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as err:
            # 递归层数/整数位数超限等解析器限制也按损坏处理。
            logging.warning(
                "[CoreAPI.storage] Corrupt config %s: %s", path, err)
            try:
                self._archive_corrupt_config(path, raw)
            except OSError as archive_err:
                # 备份失败也不动原文件；set_config 覆盖前会再试一次，
                # 仍失败则拒绝覆盖。
                logging.warning(
                    "[CoreAPI.storage] Failed to archive corrupt config %s: %s",
                    path, archive_err)
            return {}

    def set_config(self, data: dict) -> None:
        """整份覆盖写入该工具的持久配置（`config.json`）。

        覆盖前若发现现存配置已损坏，会先按原始字节归档；归档失败则拒绝覆盖。
        写入走同目录临时文件 + fsync + `os.replace` 原子替换，避免进程崩溃/
        磁盘中断把 config.json 截断成半截。

        Args:
            data: 要保存的配置内容，会以 JSON（UTF-8，缩进 2）整体覆盖旧文件。

        Raises:
            RuntimeError: 写入失败，或现存配置损坏且无法归档时抛出。`os.replace`
                成功后的目录 fsync 失败只记日志——此时新配置已经可见，不能再让
                调用方误以为保存失败而用旧值重试。
        """
        tool_dir = self._tool_dir()
        path = self._config_path()
        first_write = not os.path.exists(path)
        tmp_path = None
        try:
            if first_write:
                # 首次写入：目录可能刚由 get_config 创建，把它的目录项也刷盘。
                self._fsync_dir(os.path.dirname(tool_dir))
            self._preserve_corrupt_config(path)
            fd, tmp_path = tempfile.mkstemp(
                prefix=".config-", suffix=".tmp", dir=os.path.dirname(path))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, path)
            tmp_path = None
        except Exception as err:
            logging.error(
                "[CoreAPI.storage] Failed to write config %s: %s", path, err)
            raise RuntimeError(_("保存工具配置失败")) from err
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        try:
            self._fsync_dir(os.path.dirname(path))
        except OSError as err:
            logging.error(
                "[CoreAPI.storage] Config %s saved but directory fsync failed: %s",
                path, err)


class SettingsAPI(_NamespaceBase):
    """系统配置只读访问，White-list 制——`webserver.settings`/`auto.py`/`manual.py`
    合并后的 `CONF` 里混有数据库连接串、各种第三方 API key/token 等敏感项，不能整份透出
    给工具（尤其是未来的外部工具），所以这里只允许读 `ALLOWED_KEYS` 里显式登记过的
    非敏感只读配置项，不在名单里的 key 一律返回调用方传入的 `default`。

    需要新增可读配置项时，把 key 加进 `ALLOWED_KEYS` 并在后面的注释里写清楚这一项
    为什么可以放行；不要为了方便某个工具就放开整份 `CONF`。
    """

    # key -> 一句话说明为什么这项配置可以只读透出给工具
    ALLOWED_KEYS = {
        "auto_fill_meta": "是否自动补全导入书籍的元数据，纯行为开关，不含敏感信息",
        "audio_output_folder": "音频类工具的输出目录路径，本地文件系统路径，不含敏感信息",
        "DEFAULT_LANGUAGE": "站点默认语言，用于工具自行做多语言展示的兜底",
    }

    def get(self, key: str, default=None):
        """读取一项白名单内的系统配置。

        Args:
            key: 配置项 key，必须在 `ALLOWED_KEYS` 中登记过。
            default: 该 key 不在白名单内，或合并后的 `CONF` 里没有这项时的兜底返回值。

        Returns:
            配置值；不在白名单内的 key 直接返回 `default`，不抛异常（会记一条 warning 日志）。
        """
        if key not in self.ALLOWED_KEYS:
            logging.warning("[CoreAPI.settings] Key %r not in ALLOWED_KEYS, returning default", key)
            return default
        return loader.get_settings().get(key, default)


class UtilsAPI(_NamespaceBase):
    """通用文本/日期处理，纯函数转发给 `webserver/utils.py`，不依赖宿主 `BaseTool` 的状态。"""

    def strip(self, s: str) -> str:
        """去除首尾空白，并过滤掉其余不可打印字符，转发 `webserver.utils.super_strip`。

        Args:
            s: 待处理的字符串。

        Returns:
            处理后的字符串。
        """
        from webserver.utils import super_strip
        return super_strip(s)

    def get_title_sort(self, title: str) -> str:
        """把书名转成用于排序的 ASCII 小写形式，转发 `webserver.utils.get_title_sort`。

        Args:
            title: 原始书名。

        Returns:
            用于排序比较的规范化字符串。
        """
        from webserver.utils import get_title_sort
        return get_title_sort(title)

    def guess_title_author_from_filename(self, name: str):
        """从"《书名》作者：xxx"这类文件名里拆出 `(title, author)`。

        Args:
            name: 文件名（不含目录，可含或不含扩展名）。

        Returns:
            `(title, author)` 二元组；猜不出的部分为 None。
        """
        from webserver.utils import guess_title_author_from_filename
        return guess_title_author_from_filename(name)

    def parse_date(self, date_str: str):
        """按常见格式（含中文"年月日"）解析日期字符串。

        Args:
            date_str: 日期字符串，如 `"2024-01-01"`、`"2024年1月1日"`。

        Returns:
            解析成功返回 `datetime.date`/`datetime.datetime`；失败返回 None。
        """
        from webserver.utils import parse_date
        return parse_date(date_str)


class CoreAPI:
    """按命名空间聚合的 Core API 入口，`BaseTool.__init__` 里构造一次并挂在 `self.api`。"""

    VERSION = CORE_API_VERSION

    def __init__(self, owner):
        self.calibre = CalibreAPI(owner)
        self.db = AppDBAPI(owner)
        self.tasks = TasksAPI(owner)
        self.messages = MessagesAPI(owner)
        self.storage = StorageAPI(owner)
        self.settings = SettingsAPI(owner)
        self.utils = UtilsAPI(owner)
