import unittest
from unittest import mock

from webserver.constants import META_SELECTED_SOURCES
from webserver.services import book_search
from webserver.services.book_search import BookSearch
from webserver.utils import is_valid_isbn


class _CompletedFuture:
    def result(self, timeout=None):
        return []


class _ImmediateExecutor:
    def submit(self, function, **kwargs):
        function(**kwargs)
        return _CompletedFuture()


class TestIsValidISBN(unittest.TestCase):
    def test_accepts_checksum_valid_isbn10_and_isbn13(self):
        self.assertTrue(is_valid_isbn("0-306-40615-2"))
        self.assertTrue(is_valid_isbn("978-0-306-40615-7"))
        self.assertTrue(is_valid_isbn("0-8044-2957-X"))

    def test_rejects_bad_checksum_and_placeholder(self):
        self.assertFalse(is_valid_isbn("0000000000001"))
        self.assertFalse(is_valid_isbn("9780306406158"))
        self.assertFalse(is_valid_isbn("0306406153"))

    def test_rejects_non_string_and_non_isbn_values(self):
        self.assertFalse(is_valid_isbn(None))
        self.assertFalse(is_valid_isbn("1234567890"))


class TestBookSearchISBN(unittest.TestCase):
    def test_search_preserves_valid_isbn(self):
        plugin = mock.Mock()
        plugin.name = "test"
        plugin.search.return_value = []

        with mock.patch.object(book_search, "CONF", {META_SELECTED_SOURCES: ["test"]}), \
                mock.patch.object(BookSearch, "_enabled_plugins", return_value=[plugin]), \
                mock.patch.object(BookSearch, "_get_search_executor", return_value=_ImmediateExecutor()):
            BookSearch.search_books(title="三体", isbn="978-0-306-40615-7")

        plugin.search.assert_called_once_with(
            title="三体",
            isbn="978-0-306-40615-7",
            publisher=None,
        )

    def test_search_ignores_invalid_isbn_and_uses_title(self):
        plugin = mock.Mock()
        plugin.name = "test"
        plugin.search.return_value = []

        with mock.patch.object(book_search, "CONF", {META_SELECTED_SOURCES: ["test"]}), \
                mock.patch.object(BookSearch, "_enabled_plugins", return_value=[plugin]), \
                mock.patch.object(BookSearch, "_get_search_executor", return_value=_ImmediateExecutor()):
            BookSearch.search_books(
                title="另一个人",
                isbn="0000000000001",
                publisher="广西师范大学出版社",
            )

        plugin.search.assert_called_once_with(
            title="另一个人",
            isbn=None,
            publisher="广西师范大学出版社",
        )

    def test_search_best_does_not_pass_invalid_isbn_or_mutate_input(self):
        mi = mock.Mock(title="三体", isbn="0000000000001")
        search_mi = mock.Mock(title="三体", isbn=None)
        mi.deepcopy.return_value = search_mi
        plugin = mock.Mock()
        plugin.name = "test"
        plugin.search_best.return_value = None

        with mock.patch.object(book_search, "CONF", {META_SELECTED_SOURCES: ["test"]}), \
                mock.patch.object(BookSearch, "_enabled_plugins", return_value=[plugin]):
            BookSearch.search_best_book(mi)

        plugin.search_best.assert_called_once_with(search_mi)
        self.assertIsNone(search_mi.isbn)
        self.assertEqual(mi.isbn, "0000000000001")

    def test_physical_isbn_lookup_skips_invalid_isbn(self):
        with mock.patch.object(book_search, "CONF", {META_SELECTED_SOURCES: ["douban"]}), \
                mock.patch.object(book_search, "DoubanMetaPlugin") as douban_plugin:
            result = BookSearch.find_physical_book_by_isbn("0000000000001")

        self.assertIsNone(result)
        douban_plugin.assert_not_called()


if __name__ == "__main__":
    unittest.main()
