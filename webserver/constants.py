#!/usr/bin/python
# -*- coding: UTF-8 -*-
CHROME_HEADERS = {
    "Accept-Language": "zh-CN,zh;q=0.8,zh-TW;q=0.6",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
}

CHROME_MOBILE_HEADERS = {
    "Accept-Language": "zh-CN,zh;q=0.8,zh-TW;q=0.6",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "User-Agent": "Mozilla/5.0 (Linux; U; Android 16;) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Mobile Safari/537.36",
}

CUSTOM_COVER_IMAGE = "/data/books/logo/default_cover.jpg"

DEFAULT_ISBN = "0000000000001"

CALIBRE_ERROR_FLAG = "<*ERROR*>"
# fb2（FictionBook2）为 calibre 内置元数据读写的 XML 电子书，MyReader 阅读器原生渲染
SUPPORTED_EBOOK_FORMATS = ["azw3", "epub", "mobi", "pdf", "txt", "azw", "docx", "fb2"]
# 扫描版/漫画包（DJVU/UVZ/CBZ）：入库前校验容器、以文件名编目为底、同名多候选按新书入库；不可转换。见 base/book_files.py
SCANNED_DOCUMENT_FORMATS = ["djvu", "uvz", "cbz"]
# 允许上传/扫描入库的全部格式
ACCEPTED_BOOK_FORMATS = SUPPORTED_EBOOK_FORMATS + SCANNED_DOCUMENT_FORMATS
META_WRITABLE_FORMATS = ["epub", "azw3", "pdf", "djvu", "cbz", "fb2"]
SUPPORTED_AUDIO_FORMATS = ['.mp3', ".m4a", ".m4b", ".wav", ".wma", ".opus"]
# 有声书字幕文件格式（与音频文件同目录同名，如 0001_第一章.wav -> 0001_第一章.srt）
SUPPORTED_SUBTITLE_FORMATS = ['.srt', '.vtt']

COLUMN_CATEGORY = "category"
CALIBRE_COLUMN_CATEGORY = "#category"

COLUMN_FOLDER = "folder"
CALIBRE_COLUMN_FOLDER = "#folder"

# 书籍来源
COLUMN_BOOK_TYPE = "book_type"
CALIBRE_COLUMN_BOOK_TYPE = "#book_type"
BOOK_TYPE_EBOOK = 0  # 电子书
BOOK_TYPE_PHYSICAL = 1  # 实体书

# 物理书籍数量
COLUMN_PHY_COUNT = "book_count"
CALIBRE_COLUMN_PHY_COUNT = "#book_count"

# 外部链接
COLUMN_EXT_LINK = "ext_link"
CALIBRE_COLUMN_EXT_LINK = "#ext_link"

# 实体书的位置
COLUMN_LOCATION = "location"
CALIBRE_COLUMN_LOCATION = "#location"

# 动态封面
COLUMN_DYNAMIC_COVER = "dynamic_cover"
CALIBRE_COLUMN_DYNAMIC_COVER = "#dynamic_cover"

# 译者
COLUMN_TRANSLATORS = "translators"
CALIBRE_COLUMN_TRANSLATORS = "#translators"

# 书籍目录结构（markdown格式，保留层次），见 webserver/services/catalog.py
COLUMN_CATALOG = "catalog"
CALIBRE_COLUMN_CATALOG = "#catalog"

# 正文字数（中文字符 + 西文单词），见 webserver/services/word_count.py
COLUMN_WORD_COUNT = "word_count"
CALIBRE_COLUMN_WORD_COUNT = "#word_count"

# MyBooks 位标记，见 webserver/mybooks_flags.py
COLUMN_MYBOOKS_FLAG = "mybooks_flag"
CALIBRE_COLUMN_MYBOOKS_FLAG = "#mybooks_flag"

# Audio related constants
ENABLE_VIP_QUOTA_KEY = "ENABLE_VIP_QUOTA"
ENABLE_AUDIO_CONVERSION_LOG = "ENABLE_AUDIO_CONVERSION_LOG"

# 每用户每日下载配额，见 webserver/services/download_quota_service.py
ENABLE_DOWNLOAD_QUOTA_KEY = "ENABLE_DOWNLOAD_QUOTA"
GLOBAL_DOWNLOAD_QUOTA_KEY = "GLOBAL_DOWNLOAD_QUOTA"

# Performance profiling options
# 当设置中此选项设为True时，表示每隔5分钟对后台占用的内存进行统计分析
# 统计的结果输出到/data/logs/profiling.log中
# 同时统计后台各接口调用的次数、平均耗时、最大耗时的数据
ENABLE_PROFILE = "ENABLE_PROFILE"
PROFILE_INTERVAL = "PROFILE_INTERVAL"
PROFILE_OUTPUT_INTERVAL = 5 * 60  # 每5分钟输出一次性能分析结果（单位：秒）
PROFILE_LOG_PATH = "/data/log/profiling.log"  # 性能分析日志文件路径

ENABLE_OPDS_SERVICE = "ENABLE_OPDS_SERVICE"
ENABLE_PODCAST_SERVICE = "ENABLE_PODCAST_SERVICE"

DEEPSEEK_API_BASE = "https://api.deepseek.com"

AUTO_FILL_META = "auto_fill_meta"
META_SELECTED_SOURCES = "META_SELECTED_SOURCES"
META_SOURCE_GOOGLE = "google"
META_SOURCE_AMAZON = "amazon"
META_SOURCE_XHSD = "xinhua"
META_SOURCE_DOUBAN = "douban"
META_SOURCE_DOUBAN_V2 = "douban_v2"
META_SOURCE_BAIDU = "baidu"
META_SOURCE_YOUSHU = "youshu"
META_SOURCE_NEODB = "neodb"
META_SOURCE_UJXSW = "ujxsw"

# User reading range setting
ALLOW_READ_RANGE_SETTING = "ALLOW_READ_RANGE_SETTING"
DEFAULT_READ_RANGE = "DEFAULT_READ_RANGE"

# audio books
AUDIO_BOOK_IMPORTS = "audiobooks"
AUDIO_META_ALBUM = "album"
AUDIO_META_ARTIST = "artist"
IMPORT_TYPE_EBOOK = 0
IMPORT_TYPE_AUDIOBOOK = 2
IMPORT_TYPE_BAIDU_PAN = 3

BAIDU_PAN_CREDENTIAL_KEYS = (
    "BAIDU_PAN_INSTANCE_ID",
    "BAIDU_PAN_REFRESH_TOKEN",
    "BAIDU_PAN_ACCESS_TOKEN",
    "BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT",
    "BAIDU_PAN_ACCOUNT",
)

TRADITIONAL_CHINESE_CODE = "zha"
DEFAULT_LANGUAGE_CODE = "zho"
JAPANESE_CODE = "jpn"

UPGRABLE_REVISION = "UPGRABLE_REVISION"

SOCIAL_AUTH_INACTIVE_USER_URL = '/login?social_error=pending'

# 新注册用户的逐项默认权限：权限码 -> (CONF 键, 旧版粗粒度开关)。
# 权限串里小写=允许、大写=禁止；逐项键没配置过时回退到旧开关，
# 保证升级前已关闭的书籍管理/推送权限不会被默认值重新放开。
NEW_USER_PERMISSION_ITEMS = (
    ("l", "NEW_USER_PERMISSION_LOGIN", None),
    ("u", "NEW_USER_PERMISSION_UPLOAD", "ALLOW_NEW_USER_MANAGE_BOOK"),
    ("s", "NEW_USER_PERMISSION_DOWNLOAD", "ALLOW_NEW_USER_MANAGE_BOOK"),
    ("e", "NEW_USER_PERMISSION_EDIT", "ALLOW_NEW_USER_MANAGE_BOOK"),
    ("d", "NEW_USER_PERMISSION_DELETE", "ALLOW_NEW_USER_MANAGE_BOOK"),
    ("p", "NEW_USER_PERMISSION_PUSH", "ALLOW_NEW_USER_PUSH_BOOK"),
    ("r", "NEW_USER_PERMISSION_READ", None),
)
NEW_USER_PERMISSION_KEYS = tuple(item[1] for item in NEW_USER_PERMISSION_ITEMS)


# 旧粗粒度开关 -> 受其控制的逐项键（顺序与上面的权限项一致），由权限项表推导，
# 新增权限位时只改一处，避免 loader 回填与实际控权范围漂移。
def _legacy_permission_groups():
    groups = {}
    for _, key, legacy_key in NEW_USER_PERMISSION_ITEMS:
        if legacy_key:
            groups.setdefault(legacy_key, []).append(key)
    return tuple((legacy_key, tuple(keys)) for legacy_key, keys in groups.items())


NEW_USER_PERMISSION_LEGACY_GROUPS = _legacy_permission_groups()

# 社交登录流水线（静态配置，不随站点设置持久化）
SOCIAL_AUTH_PIPELINE = (
    'social_core.pipeline.social_auth.social_details',
    'social_core.pipeline.social_auth.social_uid',
    'social_core.pipeline.social_auth.auth_allowed',
    'social_core.pipeline.social_auth.social_user',
    'webserver.social_pipeline.check_registration',
    'social_core.pipeline.user.get_username',
    'social_core.pipeline.user.create_user',
    'social_core.pipeline.social_auth.associate_user',
    'social_core.pipeline.social_auth.load_extra_data',
    'webserver.social_pipeline.init_new_user',
    'social_core.pipeline.user.user_details',
)

EPUB_VIEWER_DEFAULT = "epubjs.html"
EPUB_VIEWER_MYREADADER = "MyReader"
PDF_READER_DEFAULT = "pdfjs.html"
PDF_READER_MYREADADER = "MyReader"
