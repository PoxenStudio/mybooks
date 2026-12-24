#!/usr/bin/env python3
# vim:fileencoding=UTF-8:ts=4:sw=4:sta:et:sts=4:ai
# PoxenStudio@2026

__license__ = "GPL v3"
__copyright__ = "2010, Kovid Goyal <kovid@kovidgoyal.net>"
__docformat__ = "restructuredtext en"

import binascii
import hashlib
import logging
import sys
from collections import defaultdict
from functools import partial
from webserver.i18n import _
from itertools import repeat

from calibre import guess_type
from calibre import prepare_string_for_xml as xml
from calibre.ebooks.metadata import fmt_sidx
from calibre.library.comments import comments_to_html
from calibre.utils.config import tweaks
from calibre.utils.date import as_utc
from calibre.utils.filenames import ascii_text
from calibre.utils.icu import sort_key
from lxml import etree, html
from lxml.builder import ElementMaker
from tornado import web
from webserver import loader
from webserver.constants import (
    CALIBRE_COLUMN_CATEGORY,
    CALIBRE_COLUMN_EXT_LINK,
    CALIBRE_COLUMN_FOLDER,
    CALIBRE_COLUMN_LOCATION,
    CALIBRE_COLUMN_TRANSLATORS,
)
from webserver.handlers.base import BaseHandler, is_hide_all_visibility
from webserver.base import modules as feature_modules
from webserver.base.html_sanitize import sanitize_book_comments

CONF = loader.get_settings()

# MyBooks 内置自定义列：按字段 key 固定可翻译名称，避免 calibre 中的显示名被改动后漏翻。
CATEGORY_NAME_KEYS = {
    CALIBRE_COLUMN_CATEGORY: "Book Category",
    CALIBRE_COLUMN_FOLDER: "Book Folder",
    CALIBRE_COLUMN_LOCATION: "Location",
    CALIBRE_COLUMN_TRANSLATORS: "Translator",
}


def category_display_name(category, meta):
    return CATEGORY_NAME_KEYS.get(category, meta.get("name", category))


def custom_fields_to_display(db):
    ckeys = set(db.field_metadata.ignorable_field_keys())
    yes_fields = set(CONF["opds_will_display"])
    no_fields = set(CONF["opds_wont_display"])
    if "*" in yes_fields:
        yes_fields = ckeys
    if "*" in no_fields:
        no_fields = ckeys
    return frozenset(ckeys & (yes_fields - no_fields))


class Offsets(object):
    "Calculate offsets for a paginated view"

    def __init__(self, offset, delta, total):
        if offset < 0:
            offset = 0
        if offset >= total:
            raise web.HTTPError(404, reason="Invalid offset: %r" % offset)
        last_allowed_index = total - 1
        last_current_index = offset + delta - 1
        self.slice_upper_bound = offset + delta
        self.offset = offset
        self.next_offset = last_current_index + 1
        if self.next_offset > last_allowed_index:
            self.next_offset = -1
        self.previous_offset = self.offset - delta
        if self.previous_offset < 0:
            self.previous_offset = 0
        self.last_offset = last_allowed_index - delta
        if self.last_offset < 0:
            self.last_offset = 0


def format_tag_string(tags, sep, ignore_max=False, no_tag_count=False, joinval=", "):
    MAX = sys.maxsize if ignore_max else CONF["opds_max_tags_shown"]
    if tags:
        tlist = [t.strip() for t in tags.split(sep)]
    else:
        tlist = []
    tlist.sort(key=sort_key)
    if len(tlist) > MAX:
        tlist = tlist[:MAX] + ["..."]
    if no_tag_count:
        return joinval.join(tlist) if tlist else ""
    else:
        return u"%s:&:%s" % (tweaks["opds_max_tags_shown"], joinval.join(tlist)) if tlist else ""


def url_for(name, **kwargs):
    base_href = "/opds"
    urls = {}
    urls["opds"] = base_href
    urls["opdst"] = base_href + "/"
    urls["opdscategory"] = base_href + "/category/%(category)s/%(which)s"
    urls["opdscategorygroup"] = base_href + "/categorygroup/%(category)s/%(which)s"
    urls["opdsnavcatalog"] = base_href + "/nav/%(which)s"
    urls["opdssearch"] = base_href + "/search/%(query)s"
    return urls[name] % kwargs


def first_char(item):
    val = getattr(item, "sort", item.name)
    if not val:
        val = "A"
    for c in ascii_text(val):
        if c.isalnum():
            return c
    return "A"


def hexlify(x):
    return binascii.hexlify(x.encode("utf-8")).decode("ascii")


def unhexlify(x):
    return binascii.unhexlify(x).decode("utf-8")


E = ElementMaker(
    namespace="http://www.w3.org/2005/Atom",
    nsmap={
        None: "http://www.w3.org/2005/Atom",
        "dc": "http://purl.org/dc/terms/",
        "opds": "http://opds-spec.org/2010/catalog",
    },
)


FEED = E.feed
TITLE = E.title
ID = E.id
ICON = E.icon
SUBTITLE = E.subtitle

LINK = partial(E.link, type="application/atom+xml")
NAVLINK = partial(E.link, type="application/atom+xml;type=feed;profile=opds-catalog")
START_LINK = partial(NAVLINK, rel="start")
UP_LINK = partial(NAVLINK, rel="up")
FIRST_LINK = partial(NAVLINK, rel="first")
LAST_LINK = partial(NAVLINK, rel="last")
NEXT_LINK = partial(NAVLINK, rel="next", title="Next")
PREVIOUS_LINK = partial(NAVLINK, rel="previous")


def UPDATED(dt, *args, **kwargs):
    return E.updated(as_utc(dt).strftime("%Y-%m-%dT%H:%M:%S+00:00"), *args, **kwargs)


def SEARCH_LINK(base_href, *args, **kwargs):
    kwargs["rel"] = "search"
    kwargs["title"] = "Search"
    kwargs["href"] = base_href + "/search/{searchTerms}"
    return LINK(*args, **kwargs)


def AUTHOR(name, uri=None):
    args = [E.name(name)]
    if uri is not None:
        args.append(E.uri(uri))
    return E.author(*args)


def NAVCATALOG_ENTRY(base_href, updated, title, description, query):
    href = base_href + "/nav/" + hexlify(query)
    id_ = "calibre-nav:" + str(hashlib.sha1(href.encode("utf-8")).hexdigest())
    return E.entry(
        TITLE(title),
        ID(id_),
        UPDATED(updated),
        E.content(description, type="text"),
        NAVLINK(href=href),
    )


XHTML_NS = "http://www.w3.org/1999/xhtml"


def _strip_undeclared_prefixes(root):
    """去掉 HTML 片段里没有声明的命名空间前缀，避免生成非法 XML。

    HTML 允许 ``xlink:href``、``<x:y>`` 这类名字，XML 则要求前缀先声明。
    已声明的前缀（含 ``xml``/``xmlns``）保留，只清理无声明的那部分。
    """
    declared = {"xml"}
    for node in root.iter():
        for attr in node.attrib:
            if attr.startswith("xmlns:"):
                declared.add(attr[6:])
    for node in root.iter():
        for attr in [a for a in node.attrib if ":" in a]:
            prefix = attr.split(":", 1)[0]
            if prefix != "xmlns" and prefix not in declared:
                del node.attrib[attr]
        tag = node.tag
        if isinstance(tag, str) and ":" in tag:
            prefix, local = tag.split(":", 1)
            if prefix not in declared:
                node.tag = local


def html_to_lxml(raw):
    """把 HTML 片段转换成位于 XHTML 命名空间下的 lxml 元素。

    ``comments_to_html()`` 等来源的 HTML 可能不规范，所以先用 HTML 解析器
    （容错：补全标签、解码 ``&nbsp;`` 等），再序列化后按 XML 重新解析一次，
    让整棵子树真正落在 XHTML 命名空间里；否则嵌入 Atom 文档时子元素会继承
    Atom 的默认命名空间。返回的 ``<div>`` 可直接放进 ``<content type="xhtml">``。
    """
    root = html.fragment_fromstring("<div>%s</div>" % raw)
    root.set("xmlns", XHTML_NS)
    try:
        return etree.fromstring(etree.tostring(root, encoding="utf-8"))
    except etree.XMLSyntaxError:
        _strip_undeclared_prefixes(root)
        data = etree.tostring(root, encoding="utf-8")
        try:
            return etree.fromstring(data)
        except etree.XMLSyntaxError:
            from calibre.ebooks.oeb.parse_utils import _html4_parse

            return _html4_parse(data)


def CATALOG_ENTRY(item, item_kind, base_href, updated, ignore_count=False, add_kind=False):
    id_ = "calibre:category:" + item.name
    iid = "N" + item.name
    if item.id is not None:
        iid = "I" + str(item.id)
        iid += ":" + item_kind
    link = NAVLINK(href=base_href + "/" + hexlify(iid))
    count = (_("%d books") if item.count > 1 else _("%d book")) % item.count
    if ignore_count:
        count = ""
    if item.use_sort_as_name:
        name = item.sort
    else:
        name = item.name
    return E.entry(
        TITLE(name + ("" if not add_kind else " (%s)" % item_kind)),
        ID(id_),
        UPDATED(updated),
        E.content(count, type="text"),
        link,
    )


def CATALOG_GROUP_ENTRY(item, category, base_href, updated):
    id_ = "calibre:category-group:" + category + ":" + item.text
    iid = item.text
    link = NAVLINK(href=base_href + "/" + hexlify(iid))
    return E.entry(
        TITLE(item.text),
        ID(id_),
        UPDATED(updated),
        E.content(_("%d items") % item.count, type="text"),
        link,
    )


def ACQUISITION_ENTRY(item, db, updated, CFM, CKEYS, prefix):
    FM = db.FIELD_MAP
    title = item[FM["title"]]
    if not title:
        title = _("Unknown")
    authors = item[FM["authors"]]
    if not authors:
        authors = _("佚名")
    authors = " & ".join([i.replace("|", ",") for i in authors.split(",")])
    extra = []
    rating = item[FM["rating"]] or 0
    if rating > 0:
        rating = u"".join(repeat(u"\u2605", int(rating / 2.0)))
        extra.append(_("RATING: %s<br />") % rating)
    tags = item[FM["tags"]]
    if tags:
        extra.append(_("TAGS: %s<br />") % xml(format_tag_string(tags, ",", ignore_max=True, no_tag_count=True)))
    series = item[FM["series"]]
    if series:
        extra.append(
            _("SERIES: %(series)s [%(sidx)s]<br />")
            % dict(series=xml(series), sidx=fmt_sidx(float(item[FM["series_index"]])))
        )

    comments = item[FM["comments"]]
    if comments:
        comments = sanitize_book_comments(comments)
        if comments:
            comments = comments_to_html(comments)
            extra.append(comments)
    if extra:
        extra = html_to_lxml("\n".join(extra))
    idm = "uuid"
    id_ = "urn:%s:%s" % (idm, item[FM["uuid"]])
    ans = E.entry(TITLE(title), E.author(E.name(authors)), ID(id_), UPDATED(updated))
    if len(extra):
        ans.append(E.content(extra, type="xhtml"))
    formats = item[FM["formats"]]
    if formats:
        for fmt in formats.split(","):
            fmt = fmt.lower()
            mt = guess_type("a." + fmt)[0]
            href = prefix + "/api/book/%s.%s?from=opds" % (item[FM["id"]], fmt)
            if mt:
                link = E.link(type=mt, href=href)
                link.set("rel", "http://opds-spec.org/acquisition")
                ans.append(link)
    ans.append(
        E.link(
            type="image/jpeg",
            href=prefix + "/get/thumb_240_320/%s.jpg?size=240x320&from=opds" % item[FM["id"]],
            rel="http://opds-spec.org/cover",
        )
    )
    ans.append(
        E.link(
            type="image/jpeg",
            href=prefix + "/get/thumb_120_200/%s.jpg?size=120x200&from=opds" % item[FM["id"]],
            rel="http://opds-spec.org/thumbnail",
        )
    )

    return ans


def default_feed_title():
    # 站点语言由 BaseHandler.set_i18n() 按请求设置，不能在这里提前翻译成常量
    return CONF['site_title'] + " " + _("Library")


class Feed(object):
    def __init__(
        self,
        id_,
        updated,
        subtitle=None,
        title=None,
        up_link=None,
        first_link=None,
        last_link=None,
        next_link=None,
        previous_link=None,
    ):
        self.base_href = url_for("opds")

        self.root = FEED(
            TITLE(title or default_feed_title()),
            AUTHOR(CONF['site_title'], uri="http://calibre-ebook.com"),
            ID(id_),
            ICON("/favicon.png"),
            UPDATED(updated),
            SEARCH_LINK(self.base_href),
            START_LINK(href=self.base_href),
        )
        if up_link:
            self.root.append(UP_LINK(href=up_link))
        if first_link:
            self.root.append(FIRST_LINK(href=first_link))
        if last_link:
            self.root.append(LAST_LINK(href=last_link))
        if next_link:
            self.root.append(NEXT_LINK(href=next_link))
        if previous_link:
            self.root.append(PREVIOUS_LINK(href=previous_link))
        if subtitle:
            self.root.insert(1, SUBTITLE(subtitle))

    def __bytes__(self):
        return etree.tostring(self.root, pretty_print=True, encoding="utf-8", xml_declaration=True)


class TopLevel(Feed):
    def __init__(
        self,
        updated,  # datetime object in UTC
        categories,
        id_="urn:calibre:main",
        subtitle=_("Books in your library"),
    ):
        Feed.__init__(self, id_, updated, subtitle=subtitle)

        subc = partial(NAVCATALOG_ENTRY, self.base_href, updated)
        subcatalogs = [
            subc(_(u"By {0}").format(title), _("Books sorted by {0}").format(desc), q) for title, desc, q in categories
        ]
        for x in subcatalogs:
            self.root.append(x)


class NavFeed(Feed):
    def __init__(self, id_, updated, offsets, page_url, up_url, title=None):
        kwargs = {"up_link": up_url}
        kwargs["first_link"] = page_url
        kwargs["last_link"] = page_url + "?offset=%d" % offsets.last_offset
        if offsets.offset > 0:
            kwargs["previous_link"] = page_url + "?offset=%d" % offsets.previous_offset
        if offsets.next_offset > -1:
            kwargs["next_link"] = page_url + "?offset=%d" % offsets.next_offset
        if title:
            kwargs["title"] = title
        Feed.__init__(self, id_, updated, **kwargs)


class AcquisitionFeed(NavFeed):
    def __init__(self, updated, id_, items, offsets, page_url, up_url, db, prefix, title=None):
        NavFeed.__init__(self, id_, updated, offsets, page_url, up_url, title=title)
        CFM = db.field_metadata
        CKEYS = [key for key in sorted(custom_fields_to_display(db), key=lambda x: sort_key(CFM[x]["name"]))]
        for item in items:
            self.root.append(ACQUISITION_ENTRY(item, db, updated, CFM, CKEYS, prefix))


class CategoryFeed(NavFeed):
    def __init__(self, items, which, id_, updated, offsets, page_url, up_url, db, title=None):
        NavFeed.__init__(self, id_, updated, offsets, page_url, up_url, title=title)
        base_href = self.base_href + "/category/" + hexlify(which)
        ignore_count = False
        if which == "search":
            ignore_count = True
        for item in items:
            self.root.append(
                CATALOG_ENTRY(
                    item,
                    item.category,
                    base_href,
                    updated,
                    ignore_count=ignore_count,
                    add_kind=which != item.category,
                )
            )


class CategoryGroupFeed(NavFeed):
    def __init__(self, items, which, id_, updated, offsets, page_url, up_url, title=None):
        NavFeed.__init__(self, id_, updated, offsets, page_url, up_url, title=title)
        base_href = self.base_href + "/categorygroup/" + hexlify(which)
        for item in items:
            self.root.append(CATALOG_GROUP_ENTRY(item, which, base_href, updated))


class OpdsHandler(BaseHandler):
    def send_error_of_not_invited(self):
        self.set_header("WWW-Authenticate", "Basic")
        self.set_status(401)
        raise web.Finish()

    def check_opds_enabled(self):
        # OPDS 认证：显式勾选「OPDS 不需登录」时让路，阅读设备多半只能填订阅地址。
        auth_required = CONF.get("ENABLE_OPDS_AUTH", False) and not feature_modules.opds_anonymous_allowed(CONF)
        if auth_required and self.current_user is None:
            self.set_header("WWW-Authenticate", "Basic")
            self.set_status(401)
            raise web.Finish()
        if not CONF.get("ENABLE_OPDS_SERVICE", True):
            raise web.HTTPError(503, reason="OPDS service is not enabled")

    def all_soled_ids(self):
        """当前访问者不可见的私藏书籍 ID（管理员为空集合）。"""
        return self._invisible_private_book_ids()

    def _visible_categories(self):
        """只包含当前访问者可见书籍的分类及计数。

        过滤逻辑失败时按失败关闭处理（返回空分类），绝不回落到未过滤的
        全量 get_categories() 泄露他人私藏书籍的分类/计数。
        """
        hidden_ids = self._invisible_private_book_ids()
        if is_hide_all_visibility(hidden_ids):
            return {}
        if not hidden_ids:
            try:
                return self.calibre_db.get_categories()
            except Exception:
                logging.exception("Failed to load OPDS categories")
                return {}
        try:
            all_ids_raw = self.calibre_db_cache.all_book_ids()
        except Exception:
            logging.exception("Failed to enumerate books for OPDS category filtering")
            return {}
        if not isinstance(all_ids_raw, (list, tuple, set, frozenset)):
            logging.error("Unexpected all_book_ids result type: %r", type(all_ids_raw))
            return {}
        all_ids = set(all_ids_raw)
        existing_hidden = set(hidden_ids) & all_ids
        if not existing_hidden:
            try:
                return self.calibre_db.get_categories()
            except Exception:
                logging.exception("Failed to load OPDS categories")
                return {}
        visible_ids = all_ids - existing_hidden
        if not visible_ids:
            return {}
        try:
            # legacy LibraryDatabase.get_categories(sort='name', ids=None)
            # 只接受 ids 参数（内部转 new_api Cache 的 book_ids）。
            return self.calibre_db.get_categories(ids=visible_ids)
        except Exception:
            logging.exception("Failed to load filtered OPDS categories")
            return {}

    def get_opds_acquisition_feed(
        self,
        ids,
        offset,
        page_url,
        up_url,
        id_,
        sort_by="title",
        ascending=True,
        feed_title=None,
    ):
        idx = self.calibre_db.FIELD_MAP["id"]
        if not ids:
            raise web.HTTPError(404, reason="No books found")
        # remove sole ids
        sole_ids = self.all_soled_ids()
        ids = [i for i in ids if i not in sole_ids]
        if not ids:
            raise web.HTTPError(404, reason="No books found")
        items = [x for x in self.calibre_db.data.iterall() if x[idx] in ids]
        self.sort(items, sort_by, ascending)
        max_items = CONF["opds_max_items"]
        offsets = Offsets(offset, max_items, len(items))
        items = items[offsets.offset : offsets.offset + max_items]
        updated = self.calibre_db.last_modified()
        self.set_header("Last-Modified", self.last_modified(updated))
        self.set_header("Content-Type", "application/atom+xml; profile=opds-catalog; charset=UTF-8")
        return bytes(
            AcquisitionFeed(
                updated,
                id_,
                items,
                offsets,
                page_url,
                up_url,
                self.calibre_db,
                CONF["opds_url_prefix"],
                title=feed_title,
            )
        )

    def opds_search(self, query=None, offset=0):
        try:
            offset = int(offset)
        except:
            raise web.HTTPError(404, reason="Not found")
        if query is None:
            raise web.HTTPError(404, reason="Not found")
        try:
            ids = self.search_for_books(query)
        except:
            raise web.HTTPError(404, reason="Search: %r not understood" % query)
        page_url = url_for("opdssearch", query=query)
        return self.get_opds_acquisition_feed(ids, offset, page_url, url_for("opds"), "calibre-search:" + query)

    def get_opds_all_books(self, which, page_url, up_url, offset=0):
        try:
            offset = int(offset)
        except:
            raise web.HTTPError(404, reason="Not found")
        if which not in ("title", "newest"):
            raise web.HTTPError(404, reason="Not found")
        sort = "timestamp" if which == "newest" else "title"
        ascending = which == "title"
        feed_title = {"newest": _("Newest"), "title": _("Title")}.get(which, which)
        feed_title = default_feed_title() + " :: " + _("By {0}").format(feed_title)
        ids = list(self.calibre_db_cache.search(""))
        return self.get_opds_acquisition_feed(
            ids,
            offset,
            page_url,
            up_url,
            id_="calibre-all:" + sort,
            sort_by=sort,
            ascending=ascending,
            feed_title=feed_title,
        )

    def opds_category_group(self, category=None, which=None, offset=0):
        try:
            offset = int(offset)
        except:
            raise web.HTTPError(404, reason="Not found")

        if not which or not category:
            raise web.HTTPError(404, reason="Not found")

        categories = self._visible_categories()
        page_url = url_for("opdscategorygroup", category=category, which=which)

        category = unhexlify(category)
        if self._physical_category_hidden(category):
            raise web.HTTPError(404, reason="Category not found")
        if category not in categories:
            raise web.HTTPError(404, reason="Category %r not found" % which)
        category_meta = self.calibre_db.field_metadata
        meta = category_meta.get(category, {})
        category_name = category_display_name(category, meta)
        which = unhexlify(which)
        feed_title = default_feed_title() + " :: " + (_("By {0} :: {1}").format(_(category_name), which))
        owhich = hexlify("N" + which)
        up_url = url_for("opdsnavcatalog", which=owhich)
        items = categories[category]

        def belongs(x, which):
            return first_char(x).lower() == which.lower()

        items = [x for x in items if belongs(x, which)]
        if not items:
            raise web.HTTPError(404, reason="No items in group %r:%r" % (category, which))
        updated = self.calibre_db.last_modified()

        id_ = "calibre-category-group-feed:" + category + ":" + which
        max_items = CONF["opds_max_items"]
        offsets = Offsets(offset, max_items, len(items))
        items = list(items)[offsets.offset : offsets.offset + max_items]

        self.set_header("Last-Modified", self.last_modified(updated))
        self.set_header("Content-Type", "application/atom+xml; charset=UTF-8")

        return bytes(
            CategoryFeed(
                items,
                category,
                id_,
                updated,
                offsets,
                page_url,
                up_url,
                self.calibre_db,
                title=feed_title,
            )
        )

    def _physical_category_hidden(self, category):
        """实体书模块或子开关关闭时，位置分类连直接 URL 一起下线。"""
        if category != CALIBRE_COLUMN_LOCATION:
            return False
        if not CONF.get("ENABLE_PHYSICAL_BOOKS", True):
            return True
        return not feature_modules.module_enabled(feature_modules.MODULE_PHYSICAL)

    def opds_navcatalog(self, which=None, offset=0):
        try:
            offset = int(offset)
        except:
            raise web.HTTPError(404, reason="Not found")

        if not which:
            raise web.HTTPError(404, reason="Not found")

        page_url = url_for("opdsnavcatalog", which=which)
        up_url = url_for("opds")
        which = unhexlify(which)
        type_ = which[0]
        which = which[1:]
        if self._physical_category_hidden(which):
            raise web.HTTPError(404, reason="Category not found")
        if type_ == "O":
            return self.get_opds_all_books(which, page_url, up_url, offset=offset)
        elif type_ == "N":
            return self.get_opds_navcatalog(which, page_url, up_url, offset=offset)
        raise web.HTTPError(404, reason="Not found")

    def get_opds_navcatalog(self, which, page_url, up_url, offset=0):
        categories = self._visible_categories()
        if which not in categories:
            raise web.HTTPError(404, reason="Category %r not found" % which)

        items = categories[which]
        updated = self.calibre_db.last_modified()
        category_meta = self.calibre_db.field_metadata
        meta = category_meta.get(which, {})
        category_name = category_display_name(which, meta)
        feed_title = default_feed_title() + " :: " + _("By {0}").format(_(category_name))

        id_ = "calibre-category-feed:" + which

        MAX_ITEMS = CONF["opds_max_ungrouped_items"]

        if len(items) <= MAX_ITEMS:
            max_items = CONF["opds_max_items"]
            offsets = Offsets(offset, max_items, len(items))
            items = list(items)[offsets.offset : offsets.offset + max_items]
            ans = CategoryFeed(
                items,
                which,
                id_,
                updated,
                offsets,
                page_url,
                up_url,
                self.calibre_db,
                title=feed_title,
            )
        else:

            class Group:
                def __init__(self, text, count):
                    self.text, self.count = text, count

            groups = defaultdict(int)
            for x in items:
                c = first_char(x)
                groups[c.upper()] += 1

            items = []
            for c in sorted(groups.keys(), key=sort_key):
                items.append(Group(c, groups[c]))

            max_items = CONF["opds_max_items"]
            offsets = Offsets(offset, max_items, len(items))
            items = items[offsets.offset : offsets.offset + max_items]
            ans = CategoryGroupFeed(items, which, id_, updated, offsets, page_url, up_url, title=feed_title)

        self.set_header("Last-Modified", self.last_modified(updated))
        self.set_header("Content-Type", "application/atom+xml; charset=UTF-8")

        return bytes(ans)

    def opds_category(self, category=None, which=None, offset=0):
        try:
            offset = int(offset)
        except:
            raise web.HTTPError(404, reason="Not found")

        if not which or not category:
            raise web.HTTPError(404, reason="Not found")

        page_url = url_for("opdscategory", which=which, category=category)
        up_url = url_for("opdsnavcatalog", which=category)

        which, category = unhexlify(which), unhexlify(category)
        if self._physical_category_hidden(category):
            raise web.HTTPError(404, reason="Category not found")
        type_ = which[0]
        which = which[1:]
        if type_ == "I":
            try:
                p = which.index(":")
                category = which[p + 1 :]
                which = which[:p]
                # This line will toss an exception for composite columns
                which = int(which[:p])
            except:
                # Might be a composite column, where we have the lookup key
                if not (
                    category in self.calibre_db.field_metadata
                    and self.calibre_db.field_metadata[category]["datatype"] == "composite"
                ):
                    raise web.HTTPError(404, reason="Tag %r not found" % which)

        # "I" 分支会用 which 里的后缀覆盖 category，必须再查一次，
        # 否则 category=tags + which=I<id>:#location 能绕过位置分类下线
        if self._physical_category_hidden(category):
            raise web.HTTPError(404, reason="Category not found")

        categories = self._visible_categories()
        if category not in categories:
            raise web.HTTPError(404, reason="Category %r not found" % which)

        if category == "search":
            try:
                ids = self.search_for_books('search:"%s"' % which)
            except:
                raise web.HTTPError(404, reason="Search: %r not understood" % which)
            return self.get_opds_acquisition_feed(ids, offset, page_url, up_url, "calibre-search:" + which)

        if type_ != "I":
            raise web.HTTPError(404, reason="Non id categories not supported")

        q = category
        if q == "news":
            q = "tags"
        ids = self.calibre_db.get_books_for_category(q, which)
        sort_by = "series" if category == "series" else "title"

        return self.get_opds_acquisition_feed(
            ids,
            offset,
            page_url,
            up_url,
            "calibre-category:" + category + ":" + str(which),
            sort_by=sort_by,
        )

    def opds(self):
        categories = self._visible_categories()
        category_meta = self.calibre_db.field_metadata
        cats = [
            (_("Newest"), _("Date"), "Onewest"),
            (_("Title"), _("Title"), "Otitle"),
        ]

        def getter(x):
            try:
                return category_meta[x]["name"].lower()
            except KeyError:
                return x

        # 内部/辅助字段不对外暴露；External Link 只是书源的下载跳转，不作为 OPDS 目录。
        # 目录浏览、实体书位置分别跟随对应功能开关。
        hidden_categories = {"formats", "identifiers", CALIBRE_COLUMN_EXT_LINK}
        if not CONF.get("ENABLE_FOLDER_BROWSE", False):
            hidden_categories.add(CALIBRE_COLUMN_FOLDER)
        if self._physical_category_hidden(CALIBRE_COLUMN_LOCATION):
            hidden_categories.add(CALIBRE_COLUMN_LOCATION)

        for category in sorted(categories, key=lambda x: sort_key(getter(x))):
            if len(categories[category]) == 0:
                continue
            if category in hidden_categories:
                continue
            meta = category_meta.get(category, None)
            if meta is None:
                continue
            if category_meta.is_ignorable_field(category) and category not in custom_fields_to_display(self.calibre_db):
                continue
            name = _(category_display_name(category, meta))
            cats.append((name, name, "N" + category))

        updated = self.calibre_db.last_modified()
        self.set_header("Last-Modified", self.last_modified(updated))
        self.set_header("Content-Type", "application/atom+xml; charset=UTF-8")

        feed = TopLevel(updated, cats)

        return bytes(feed)


class OpdsIndex(OpdsHandler):
    def get(self):
        self.check_opds_enabled()
        self.write(self.opds())


class OpdsNav(OpdsHandler):
    def get(self, which):
        self.check_opds_enabled()
        offset = self.get_argument("offset", 0)
        self.write(self.opds_navcatalog(which, offset=offset))


class OpdsCategory(OpdsHandler):
    def get(self, category, which):
        self.check_opds_enabled()
        offset = self.get_argument("offset", 0)
        self.write(self.opds_category(category, which, offset=offset))


class OpdsCategoryGroup(OpdsHandler):
    def get(self, category, which):
        self.check_opds_enabled()
        offset = self.get_argument("offset", 0)
        self.write(self.opds_category_group(category, which, offset=offset))


class OpdsSearch(OpdsHandler):
    def get(self, which):
        self.check_opds_enabled()
        offset = self.get_argument("offset", 0)
        self.write(self.opds_search(which, offset=offset))


def routes():
    return [
        (r"/opds/?", OpdsIndex),
        (r"/opds/nav/(.*)", OpdsNav),
        (r"/opds/category/(.*)/(.*)", OpdsCategory),
        (r"/opds/categorygroup/(.*)/(.*)", OpdsCategoryGroup),
        (r"/opds/search/(.*)", OpdsSearch),
    ]
