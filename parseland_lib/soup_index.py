"""Faster whole-document queries on a parsed page.

Every publisher parser asks the same page for its own markers (``soup.find("meta", property="og:url")``,
``soup.select(".al-author-name")``), and each such query walks every node of the document. This module walks the
document once, keeps its tags by name, by attribute name, by class and by id, and answers a whole-document
``find`` / ``find_all`` / ``select`` / ``select_one`` from the tags that can match: it runs BeautifulSoup's own
matcher (``SoupStrainer.search``) or the compiled Soup Sieve selector (``SoupSieve.filter``) on those tags only,
so the answer is the one the query on the document gives, in document order.

The lists only ever hold too many tags, never too few: a tag removed from the page since (``decompose``,
``extract``, ``replace_with``) is dropped because it is no longer attached to the document, and every tag's name
and attributes are matched as they are now. The parsers never add tags to a page nor rename them; a query on
any other tree (a subtree, a copy, an XML document) goes to BeautifulSoup unchanged.
"""
import bisect
import operator
from itertools import chain as _chain
import os
import re

import soupsieve
from bs4 import BeautifulSoup, SoupStrainer
from bs4.element import NavigableString, ResultSet, Tag

_ATTRS_OF = operator.attrgetter("attrs")
_chain_from = _chain.from_iterable

_VERIFY = bool(os.environ.get("PARSELAND_SOUP_INDEX_VERIFY"))


def _select_skips_template():
    """Whether the installed Soup Sieve leaves a <template>'s contents out of select(): 4.x does (they are not part of
    the document), 2.x matches them. The index's select answers as the installed version does."""
    return not BeautifulSoup("<template><b></b></template>", "lxml").select("b")


_SELECT_SKIPS_TEMPLATE = _select_skips_template()

_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_NOT_WS = re.compile(r"[^ \t\r\n\f]+")
_SPACE = re.compile(r"\s")
_WS_CHAR = re.compile(r"[ \t\r\n\f]")


class _Index:
    __slots__ = ("soup", "by_name", "by_attr", "by_class", "by_id", "order", "fast_find", "fast_css",
                 "skips_template", "by_value", "by_contained", "all_tags", "merged", "queries", "odd_tokens", "attr_text", "memo",
                 "attr_values")

    def __init__(self, soup):
        self.soup = soup
        by_name, by_attr, by_class, by_id = {}, {}, {}, {}
        fast_find = fast_css = True
        odd = False  # a class name or an id value not a str
        all_tags = []
        append = all_tags.append
        node, stop = walk_bounds(soup)
        while node is not stop:  # (soup.descendants)
            if isinstance(node, Tag):
                append(node)
            node = node.next_element
        order = dict(zip(map(id, all_tags), range(1, len(all_tags) + 1)))
        split = _NOT_WS.findall
        values = []  # the attribute values: str ones and the items of list ones; and the values of other types
        add_value, add_values, odd_values = values.append, values.extend, []
        for tag in all_tags:
            name = tag.name
            lst = by_name.get(name)
            if lst is None:
                by_name[name] = [tag]
            else:
                lst.append(tag)
            if tag.prefix:
                fast_find = fast_css = False
            attrs = tag.attrs
            if not attrs:
                continue
            for key, value in attrs.items():
                kind = type(value)
                if kind is str:
                    add_value(value)
                elif kind is list:
                    add_values(value)
                else:
                    odd_values.append(value)
                lst = by_attr.get(key)
                if lst is None:
                    by_attr[key] = [tag]
                else:
                    lst.append(tag)
                if key == "class":
                    tokens = split(value) if isinstance(value, str) else value
                    if len(tokens) == 1:
                        token = tokens[0]
                        if not isinstance(token, str):
                            fast_css = False
                            odd = True
                            continue
                        lst = by_class.get(token)
                        if lst is None:
                            by_class[token] = [tag]
                        else:
                            lst.append(tag)
                        continue
                    seen = set()
                    for token in tokens:
                        if not isinstance(token, str):
                            fast_css = False
                            odd = True
                            continue
                        if token in seen:
                            continue
                        seen.add(token)
                        lst = by_class.get(token)
                        if lst is None:
                            by_class[token] = [tag]
                        else:
                            lst.append(tag)
                elif key == "id":
                    if isinstance(value, str):
                        lst = by_id.get(value)
                        if lst is None:
                            by_id[value] = [tag]
                        else:
                            lst.append(tag)
                    else:
                        fast_css = False
                        odd = True
        for name in by_name:
            if name != name.lower():
                fast_css = False
        for key in by_attr:
            if key != key.lower():
                fast_css = False
        self.by_name, self.by_attr, self.by_class, self.by_id, self.order = by_name, by_attr, by_class, by_id, order
        self.fast_find, self.fast_css = fast_find, fast_css
        self.skips_template = _SELECT_SKIPS_TEMPLATE and any(name.lower() == "template" for name in by_name)
        self.by_value = {}
        self.all_tags = all_tags
        self.by_contained = {}
        self.odd_tokens = odd
        self.attr_text = None  # (_attribute_text() of all the tags, when read)
        self.attr_values = (values, odd_values)  # (read for it: attributes are never set, see _indexed_may_contain)
        self.memo = {}  # remembered()'s answers
        self.queries = {}  # strainer key -> _fast_strainer()'s answer for this page (the index never changes)
        self.merged = {}  # (what, frozenset of keys) -> the tags of those lists, in document order

    def values(self, key):
        """The tags that have attribute `key`, by its value: a multi-valued attribute's tag is listed under each of
        its values and under them joined with spaces."""
        table = self.by_value.get(key)
        if table is None:
            table = {}
            for tag in self.by_attr.get(key, ()):
                attrs = tag.attrs
                if attrs is None:
                    continue  # (a decomposed tag: in no document)
                value = attrs.get(key)
                if isinstance(value, str):
                    keys = (value,)
                elif isinstance(value, list) and all(isinstance(v, str) for v in value):
                    keys = set(value)
                    keys.add(" ".join(value))
                else:
                    table = False  # (never from a parser) a value of another type: no value lists for this key
                    break
                for value in keys:
                    lst = table.get(value)
                    if lst is None:
                        table[value] = [tag]
                    else:
                        lst.append(tag)
            self.by_value[key] = table
        return table if table is not False else None

    def containing(self, key, needle):
        """The tags whose value of attribute `key` (a multi-valued one's: any of its values, or them joined with
        spaces) holds `needle`, A-Z and a-z taken alike; None when values() has no table for the key."""
        found = self.by_contained.get((key, needle))
        if found is None:
            if key == "class" and self.fast_css and needle and not _WS_CHAR.search(needle):
                # (in a value's class names, as the index split them: a needle with no white space in it lies within
                # one of them in the value, or in the values joined with spaces)
                table, cache_key = self.by_class, ("class names",)
            else:
                table, cache_key = self.values(key), key
            if table is None:
                found = False
            else:
                lowered = needle.translate(_ASCII_LOWER)
                joined = self.by_contained.get(cache_key)
                if joined is None:
                    # the values' UTF-8 end to end, A-Z lower-cased, with a NUL between them, and where each starts
                    values = list(table)
                    text = "\0".join(values)
                    ascii = text.isascii()
                    text = text.encode("utf-8", "surrogatepass").lower()
                    starts, at = [], 0
                    for value in values:
                        starts.append(at)
                        at += (len(value) if ascii else len(str.encode(value, "utf-8", "surrogatepass"))) + 1
                    starts.append(at)
                    joined = self.by_contained[cache_key] = (values, text, starts)
                values, text, starts = joined
                if not lowered or "\0" in lowered:
                    hits = [value for value in values if lowered in value.translate(_ASCII_LOWER)]
                else:  # (an occurrence of a needle with no NUL lies within one value, at its characters' bytes)
                    hits = []
                    lowered = lowered.encode("utf-8", "surrogatepass")
                    pos = text.find(lowered)
                    while pos != -1:
                        i = bisect.bisect_right(starts, pos) - 1
                        hits.append(values[i])
                        pos = text.find(lowered, starts[i + 1])

                found = table[hits[0]] if len(hits) == 1 else self.sort([tag for v in hits for tag in table[v]])
            self.by_contained[(key, needle)] = found
        return found if found is not False else None

    def inside(self, tags, scope=None, no_template=False):
        """The tags in the document now (not removed since it was indexed), in the same order; with a scope, those
        among its descendants. no_template: not those inside a <template> (other than the scope itself), whose
        contents Soup Sieve's select doesn't reach (_SELECT_SKIPS_TEMPLATE)."""
        soup = self.soup
        if scope is None:
            good, bad = {id(soup)}, set()  # the nodes whose descendants are in (are not in)
        else:
            good, bad = {id(scope)}, {id(soup)}
        out = []
        append = out.append
        add = good.add
        for tag in tags:
            if tag is scope:
                continue
            node = tag.parent
            if node is not None:  # (most often its parent is known)
                key = id(node)
                if key in good:
                    append(tag)
                    if not no_template:
                        add(id(tag))  # (the descendants of a tag that is in are in)
                    continue
                if key in bad:
                    continue
            path = []
            while True:
                if node is None:
                    ok = False
                    break
                key = id(node)
                if key in good:
                    ok = True
                    break
                if key in bad:
                    ok = False
                    break
                path.append(key)
                if no_template and len(node.name) == 8 and node.name.lower() == "template":
                    ok = False
                    break
                node = node.parent
            if ok:
                good.update(path)
                append(tag)
                if not no_template:
                    add(id(tag))
            else:
                bad.update(path)
        return out

    def narrow(self, tags, scope):
        """The part of a list of tags in document order that was inside `scope` when the page was indexed (a superset
        of the tags inside it now); None when the scope is not one of the indexed tags."""
        if scope is None:
            return tags
        span = self.span(tags, scope)
        return None if span is None else tags[span[0]:span[1]]

    def span(self, tags, scope):
        """(lo, hi): tags[lo:hi] is narrow(tags, scope); None when the scope is not one of the indexed tags."""
        order = self.order
        start = order.get(id(scope))
        if start is None:
            return None
        # the first tag after the scope's subtree: tags are never added or moved, so it closes the subtree's run
        node = scope
        while node is not None and node.next_sibling is None:
            node = node.parent
        end = None
        if node is not None:
            following = node.next_sibling
            if isinstance(following, Tag):
                end = order.get(id(following))
                if end is None:
                    return None
            else:
                for following in following.next_elements:
                    if isinstance(following, Tag):
                        end = order.get(id(following))
                        if end is None:
                            return None
                        break
        if not tags:
            return 0, 0
        key = self._order_of
        lo = bisect.bisect_right(tags, start, key=key)
        hi = len(tags) if end is None else bisect.bisect_left(tags, end, lo, key=key)
        return lo, hi

    def _order_of(self, tag):
        return self.order[id(tag)]

    def sort(self, tags):
        """The tags, each once, in document order."""
        ranked = dict(zip(map(self.order.__getitem__, map(id, tags)), tags))
        return list(map(ranked.__getitem__, sorted(ranked)))


_CACHE = {}  # id(soup) -> _Index; holds the soup, so the id stays its own
_CACHE_SIZE = 4


def _index(target):
    if type(target) is not BeautifulSoup or target.is_xml:
        return None
    idx = _CACHE.get(id(target))
    if idx is not None and idx.soup is target:
        return idx
    idx = _Index(target)
    if len(_CACHE) >= _CACHE_SIZE:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[id(target)] = idx
    return idx


def _scope(target):
    """(index, scope) for a query on target: the scope is None for a whole document, the tag for a tag in one; no
    index for anything else (a copy, a removed part, an XML document, not a tag)."""
    kind = type(target)
    if kind is BeautifulSoup:
        return _index(target), None
    if kind is not Tag:
        return None, None
    root = target.parent
    if root is None:
        return None, None
    while root.parent is not None:
        root = root.parent
    if type(root) is not BeautifulSoup:
        return None, None
    idx = _index(root)
    return (idx, target) if idx is not None else (None, None)


def forget(soup):
    """Drop the index of a document (call when done with the page)."""
    idx = _CACHE.get(id(soup))
    if idx is not None and idx.soup is soup:
        del _CACHE[id(soup)]


_PAGE_CACHES = []  # (cache, its empty value) of the one-page caches other modules keep


def page_cache(cache, empty=list):
    """Register a module's one-page cache (a list or dict holding the page read last, its text, bytes or tree) so that
    forget_all() empties it when the page's parse ends. Returns the cache.

    shortcut: these caches, like the index, assume one page is read at a time in a process (the service runs sync
    workers); a caller that parses pages in several threads at once needs them per thread (threading.local)."""
    _PAGE_CACHES.append((cache, empty))
    return cache


def forget_all():
    """Drop every document's index and the one-page caches (call when no page is being read: an index holds its
    document's whole tree)."""
    _CACHE.clear()
    for cache, empty in _PAGE_CACHES:
        if type(cache) is dict:
            cache.clear()
        else:
            cache[:] = empty()


# ---- find / find_all ----------------------------------------------------------------------------------------------

def _presence_implied(value):
    """Whether an attribute filter value can match only a tag that has the attribute."""
    if value is True:
        return True
    if isinstance(value, str):
        return value != ""
    return isinstance(value, re.Pattern)


def _str_list(value):
    return isinstance(value, list) and value and all(isinstance(v, str) for v in value)


def _plain(strainer):
    """No callable among the filters: matching a tag has no effect but its answer."""
    return all(value is None or isinstance(value, (str, bool, re.Pattern)) or _str_list(value)
               for value in strainer.attrs.values()) and \
        (strainer.string is None or isinstance(strainer.string, (str, re.Pattern))) and not callable(strainer.name)


def _name_only(strainer):
    """Only a tag name to match: every tag listed under that name matches (the index has no prefixed names)."""
    return isinstance(strainer.name, str) and not strainer.attrs and strainer.string is None


def _find_candidates(idx, strainer):
    name = strainer.name
    if strainer.string is not None and not name:
        return None  # (strings are matched too: only a tag can match a strainer with a name)
    lists = []
    if isinstance(name, str):
        if ":" in name or not name:
            return None
        lists.append(idx.by_name.get(name, ()))
    elif isinstance(name, list) and name and all(isinstance(n, str) and n and ":" not in n for n in name):
        names = frozenset(name)
        merged = idx.merged.get(("names", names))
        if merged is None:
            merged = idx.merged[("names", names)] = idx.sort([tag for n in names for tag in idx.by_name.get(n, ())])
        lists.append(merged)
    elif callable(name) and not isinstance(name, type):
        # (tried on every tag of the page as it is now, in order, by find_all / find below: no filter may skip it)
        return idx.all_tags if not strainer.attrs and strainer.string is None else None
    elif name is not None and name is not True and name is not False:
        return None  # a callable or pattern is tried on every tag
    for key, value in strainer.attrs.items():
        if _str_list(value):
            # (a tag's value matches when it is one of these strings, or one of a multi-valued attribute's values
            # is, or they joined with spaces are)
            having = idx.by_attr.get(key, ())
            lists.append(having)
            if not having:
                continue
            if key in ("class", "id") and idx.fast_css and not any(_SPACE.search(v) for v in value):
                # (a value with no white space is a whole value or one class name: its tags are in that list)
                table = idx.by_class if key == "class" else idx.by_id
            else:
                table = idx.values(key) if isinstance(key, str) else None
            if table is not None:
                values = frozenset(value)
                merged = idx.merged.get(("attr", key, values))
                if merged is None:
                    merged = idx.merged[("attr", key, values)] = idx.sort([tag for v in values for tag in table.get(v, ())])
                lists.append(merged)
            continue
        if not (value is None or isinstance(value, (str, bool, re.Pattern))):
            break  # a callable (or a list) is tried on every tag that gets this far: keep them all
        if _presence_implied(value):
            having = idx.by_attr.get(key, ())
            lists.append(having)
            if isinstance(value, str) and not _SPACE.search(value):
                if key == "class":
                    lists.append(idx.by_class.get(value, ()))
                elif key == "id":
                    lists.append(idx.by_id.get(value, ()))
            if isinstance(value, str) and key in ("class", "id") and not _SPACE.search(value):
                continue  # (the list just taken is the value's)
            table = idx.values(key) if isinstance(key, str) and having else None
            if table is not None:
                if isinstance(value, str):
                    lists.append(table.get(value, ()))
                elif isinstance(value, re.Pattern) and len(table) <= 64:
                    hits = [v for v in table if value.search(v)]
                    lists.append(table[hits[0]] if len(hits) == 1 else
                                 idx.sort([tag for v in hits for tag in table[v]]))
    if not lists:
        if name is True and strainer.string is None:
            return idx.all_tags
        return None
    return min(lists, key=len)


def _bind(binder, args, kwargs):
    try:
        return binder(*args, **kwargs)
    except TypeError:
        return None


def _bind_find_all(name=None, attrs={}, recursive=True, string=None, limit=None, **kwargs):
    return name, attrs, recursive, string, limit, kwargs


def _bind_find(name=None, attrs={}, recursive=True, string=None, **kwargs):
    return name, attrs, recursive, string, None, kwargs


def _key_of(value):
    """A hashable stand-in for a filter value that tells apart every two values a strainer treats differently;
    None for a value not cached (a callable, anything unusual)."""
    if value is None or value is True or value is False:
        return (0, value)
    kind = type(value)
    if kind is str:
        return (1, value)
    if kind is re.Pattern:
        return (2, value.pattern, value.flags)
    if (kind is list or kind is tuple) and all(type(v) is str for v in value):
        return (3, kind, tuple(value))
    return None


_STRAINERS = {}


def _strainer_key(name, attrs, string, kwargs):
    """A hashable key for SoupStrainer(name, attrs, string, **kwargs) that tells apart every two strainers that
    match differently; None when a filter value is not one cached."""
    if string is None and not kwargs and not attrs and type(attrs) is dict and type(name) is str:
        return ((1, name), (0, None), 4)  # (the common query by tag name alone, keyed as below)
    parts = [_key_of(name), _key_of(string)]
    if type(attrs) is dict:
        parts.append(4)
        for k, v in attrs.items():
            parts.append(k if type(k) is str else None)
            parts.append(_key_of(v))
    else:
        parts.append(5)
        parts.append(_key_of(attrs))
    for k, v in kwargs.items():
        parts.append(k)
        parts.append(_key_of(v))
    if None in parts:
        return None
    return tuple(parts)


def _strainer(name, attrs, string, kwargs, key=False):
    """SoupStrainer(name, attrs, string, **kwargs), one per distinct set of plain filter values."""
    if key is False:
        key = _strainer_key(name, attrs, string, kwargs)
    if key is not None:
        strainer = _STRAINERS.get(key)
        if strainer is not None:
            return strainer
    strainer = SoupStrainer(name, attrs, string, **kwargs)
    if key is not None:
        if len(_STRAINERS) > 4096:
            _STRAINERS.clear()
            _KINDS.clear()
        _STRAINERS[key] = strainer
    return strainer


_KINDS = {}  # strainer key -> _kind(its strainer)


def _kind(strainer):
    """(name only, name only or any tag, plain, the plain strainer's matcher or None) for a strainer."""
    name_only = _name_only(strainer)
    plain = _plain(strainer)
    return (name_only, name_only or (strainer.name is True and not strainer.attrs and strainer.string is None),
            plain, _matcher(strainer) if plain and not name_only else None)


def _fast_strainer(idx, name, attrs, recursive, string, kwargs):
    """(strainer, candidates, kind): the query's strainer, the indexed tags it may match (None: no index answers),
    and _kind(strainer)."""
    if idx is None or not idx.fast_find or recursive not in (True, False) or isinstance(name, SoupStrainer) \
            or "text" in kwargs \
            or "_stacklevel" in kwargs:
        return None, None, None
    key = _strainer_key(name, attrs, string, kwargs)
    if key is not None:
        found = idx.queries.get(key)
        if found is not None:
            return found
    strainer = _strainer(name, attrs, string, kwargs, key)
    if key is None:
        return strainer, _find_candidates(idx, strainer), _kind(strainer)
    kind = _KINDS.get(key)
    if kind is None:
        kind = _KINDS[key] = _kind(strainer)
    found = idx.queries[key] = (strainer, _find_candidates(idx, strainer), kind)
    return found


def _value_test(match_against):
    """A test of a tag's attribute value that answers as SoupStrainer's matching of it against match_against does,
    for the values a plain strainer holds; None for any other."""
    if match_against is True:
        return lambda value: value is not None
    if match_against is None or match_against is False:
        return lambda value: value is None
    if type(match_against) is str:
        if match_against == "":
            def test(value):
                if value is None:
                    return True
                if isinstance(value, str):
                    return value == ""
                return "" in value or " ".join(value) == ""
            return test

        def test(value):
            if isinstance(value, str):
                return value == match_against
            if value is None:
                return False
            return match_against in value or " ".join(value) == match_against
        return test
    if type(match_against) is re.Pattern:
        search = match_against.search

        def test(value):
            if isinstance(value, str):
                return search(value) is not None
            if value is None:
                return False
            return any(search(item) is not None for item in value) or search(" ".join(value)) is not None
        return test
    if _str_list(match_against):
        wanted = frozenset(match_against)

        def test(value):
            if isinstance(value, str):
                return value in wanted
            if value is None:
                return False
            return any(item in wanted for item in value) or " ".join(value) in wanted
        return test
    return None


def _callable_test(function):
    """SoupStrainer's matching of an attribute value against a function: called on each of a multi-valued
    attribute's values in turn, then on them joined with spaces; on any other value (None too) once."""
    def test(value):
        if isinstance(value, list):
            for item in value:
                if function(item):
                    return True
            return bool(function(" ".join(value)))
        return bool(function(value))
    return test


def _live(search):
    """search, answering False for a decomposed tag (its attrs are gone; it is in no document)."""
    def live(tag):
        return tag.attrs is not None and search(tag)
    return live


def _matcher(strainer):
    """A test answering as bool(strainer.search(tag)) does for a tag of an indexed page (no prefixed names), calling
    any function among the filters on the same values in the same order; strainer.search itself for a strainer
    with a string filter or a filter of another kind."""
    name = strainer.name
    if strainer.string is not None:
        return _live(strainer.search)
    name_fn = name_ok = names = None
    if not name or name is True:
        pass
    elif type(name) is str:
        name_ok = name
    elif _str_list(name):
        names = frozenset(name)
    elif callable(name):
        name_fn = name
    else:
        return _live(strainer.search)
    tests = []
    for key, value in strainer.attrs.items():
        test = _callable_test(value) if callable(value) else _value_test(value)
        if test is None:
            return _live(strainer.search)
        tests.append((key, test))

    def match(tag):
        if name_ok is not None:
            if tag.name != name_ok:
                return False
        elif names is not None:
            if tag.name not in names:
                return False
        attrs = tag.attrs
        if attrs is None:
            return False  # (a decomposed tag: in no document)
        for key, _ in tests:
            value = attrs.get(key)
            if not (value is None or isinstance(value, str) or
                    isinstance(value, list) and all(isinstance(v, str) for v in value)):
                return bool(strainer.search(tag))  # (before any function is called)
        if name_fn is not None and not name_fn(tag):
            return False
        for key, test in tests:
            if not test(attrs.get(key)):
                return False
        return True
    return match


def _as_is(tags, scope=None):
    return tags


def _strings(target, string, limit):
    """target.find_all(string=string, limit=limit) for a string filter True, a str or a compiled pattern alone:
    the non-empty strings among the target's descendants, in order, that the filter matches (True: any)."""
    found = []
    append = found.append
    node, stop = walk_bounds(target)
    if string is True and not limit:
        while node is not stop:  # (target.descendants)
            if isinstance(node, NavigableString) and node:
                append(node)
            node = node.next_element
        return found
    kind = type(string)
    while node is not stop:  # (target.descendants)
        if isinstance(node, NavigableString) and node:
            if string is True or (node == string if kind is str else string.search(node)):
                append(node)
                if limit and len(found) >= limit:
                    break
        node = node.next_element
    return found


def _strings_query(target, name, attrs, recursive, string, kw):
    """Whether a bound find/find_all query is one _strings() answers."""
    return name is None and recursive is True and not kw and type(attrs) is dict and not attrs and (
        string is True or type(string) is str or type(string) is re.Pattern) and type(target) in (Tag, BeautifulSoup)


def find_all(target, *args, **kwargs):
    """``target.find_all(...)``, answered from the document's index when target is a whole document."""
    bound = _bind(_bind_find_all, args, kwargs)
    if bound is not None and _strings_query(target, *bound[:4], bound[5]):
        result = ResultSet(_strainer(None, {}, bound[3], {}), _strings(target, bound[3], bound[4]))
        if _VERIFY:
            _check(result, target.find_all(*args, **kwargs), "find_all", args, kwargs)
        return result
    idx, scope = _scope(target)
    if idx is None:
        return target.find_all(*args, **kwargs)
    if bound is None:
        return target.find_all(*args, **kwargs)
    name, attrs, recursive, string, limit, kw = bound
    strainer, cands, kind = _fast_strainer(idx, name, attrs, recursive, string, kw)
    if cands is not None:
        cands = idx.narrow(cands, scope)
    if cands is None:
        return target.find_all(*args, **kwargs)
    if recursive:
        inside = idx.inside
    else:  # (the tags whose parent is the target are its children: tags are never added or moved)
        parent = idx.soup if scope is None else scope
        cands = [tag for tag in cands if tag.parent is parent]
        inside = _as_is
    if kind[1]:
        found = inside(cands, scope) if cands else []
    elif kind[2]:
        search = kind[3]
        found = [tag for tag in cands if search(tag)]
        if found:
            found = inside(found, scope)
    else:  # a callable filter sees the tags of the page as it is now, and only those, up to the limit
        search = _matcher(strainer)
        found = []
        for tag in inside(cands, scope):
            if search(tag):
                found.append(tag)
                if limit and len(found) >= limit:
                    break
    if limit:
        found = found[:limit]
    result = ResultSet(strainer, found)
    if _VERIFY:
        _check(result, target.find_all(*args, **kwargs), "find_all", args, kwargs)
    return result


def find(target, *args, **kwargs):
    """``target.find(...)``, answered from the document's index when target is a whole document."""
    bound = _bind(_bind_find, args, kwargs)
    if bound is not None and _strings_query(target, *bound[:4], bound[5]):
        found = _strings(target, bound[3], 1)
        result = found[0] if found else None
        if _VERIFY:
            _check([result], [target.find(*args, **kwargs)], "find", args, kwargs)
        return result
    idx, scope = _scope(target)
    if idx is None:
        return target.find(*args, **kwargs)
    if bound is None:
        return target.find(*args, **kwargs)
    name, attrs, recursive, string, _, kw = bound
    strainer, cands, kind = _fast_strainer(idx, name, attrs, recursive, string, kw)
    if cands is not None:
        cands = idx.narrow(cands, scope)
    if cands is None:
        return target.find(*args, **kwargs)
    if recursive:
        inside = idx.inside
    else:  # (the tags whose parent is the target are its children: tags are never added or moved)
        parent = idx.soup if scope is None else scope
        cands = [tag for tag in cands if tag.parent is parent]
        inside = _as_is
    result = None
    if kind[0]:
        for tag in cands:
            if inside((tag,), scope):
                result = tag
                break
    elif kind[2]:
        search = kind[3]
        for tag in cands:
            if search(tag) and inside((tag,), scope):
                result = tag
                break
    else:
        search = _matcher(strainer)
        for tag in inside(cands, scope):
            if search(tag):
                result = tag
                break
    if _VERIFY:
        _check([result], [target.find(*args, **kwargs)], "find", args, kwargs)
    return result


# ---- select / select_one ------------------------------------------------------------------------------------------

_PLANS = {}
_IDENT = r"-?(?:[_a-zA-Z]|[^\x00-\x7f])(?:[\w-]|[^\x00-\x7f])*"
_TYPE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]*")
_SIMPLE = re.compile(
    rf"\.(?P<cls>{_IDENT})|#(?P<id>{_IDENT})|\[\s*(?P<attr>{_IDENT})\s*(?P<op>\]|[~^$*]?=|\|=)"
    rf"|(?P<pseudo>:)")
# [attr=value] / [attr="value"] with no case flag: the element's value (multi-valued: joined by spaces) is value
_EXACT_VALUE = re.compile(rf"""\s*(?:"(?P<dq>[^"\\\n]*)"|'(?P<sq>[^'\\\n]*)'|(?P<id>{_IDENT}))\s*\]""")
# attributes whose values a selector matches case-sensitively (not in the HTML list of case-insensitive ones)
_CASE_SENSITIVE = {"name", "property", "content", "itemprop", "itemtype", "role", "id", "href", "src", "title",
                   "typeof", "about", "data-test", "data-title", "data-type"}


def _split_top(text, at):
    """Split text at the characters in `at` that are outside brackets, parentheses and quotes; None if unsure."""
    parts, depth, quote, start, i = [], 0, None, 0, 0
    while i < len(text):
        c = text[i]
        if c == "\\":
            i = _escape_end(text, i)
            if i is None:
                return None
            continue
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth == 0 and c in at:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    if quote or depth:
        return None
    parts.append(text[start:])
    return parts


_HEX_ESCAPE = re.compile(r"\\[0-9a-fA-F]{1,6}(?:\r\n|[ \t\r\n\f])?")


def _escape_end(text, pos):
    """The position after the CSS escape that starts with the backslash at pos; None if unsure."""
    m = _HEX_ESCAPE.match(text, pos)
    if m:
        return m.end()
    if pos + 1 < len(text) and text[pos + 1] not in "\r\n\f":
        return pos + 2
    return None


def _attribute_end(text, pos):
    """The position after the ']' that closes an attribute selector whose value starts at pos; None if unsure."""
    quote = None
    while pos < len(text):
        c = text[pos]
        if c == "\\":
            pos = _escape_end(text, pos)
            if pos is None:
                return None
            continue
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "]":
            return pos + 1
        elif c in "[]()":
            return None
        pos += 1
    return None


_TOKEN_END = ".#[:"


def _compound_keys(compound):
    """(kind, value) keys that every element matching the compound has; None if the compound can't be read.

    Reading stops at a CSS escape (``xml\\:lang``): the keys of the simple selectors before it still hold."""
    keys = []
    pos = 0
    m = _TYPE.match(compound)
    if m:
        pos = m.end()
        if pos < len(compound) and compound[pos] not in _TOKEN_END:
            return None  # (the name goes on: an escape, a character _TYPE doesn't read)
        keys.append(("name", m.group().lower()))
    elif compound.startswith("*"):
        pos = 1
    while pos < len(compound):
        m = _SIMPLE.match(compound, pos)
        if m is None:
            return (keys or None) if compound[pos] == "[" else None
        if m.group("pseudo"):
            break  # pseudo-classes only narrow the match further; no key from them
        if m.group("cls") or m.group("id"):
            end = m.end()
            if end < len(compound) and compound[end] not in _TOKEN_END:
                return (keys or None) if compound[end] == "\\" else None
            keys.append(("class", m.group("cls")) if m.group("cls") else ("id", m.group("id")))
        else:
            attr = m.group("attr").lower()
            keys.append(("attr", attr))
            op = m.group("op")
            if op != "]":
                v = _EXACT_VALUE.match(compound, m.end())
                if v is not None:
                    value = v.group("dq") if v.group("dq") is not None else (
                        v.group("sq") if v.group("sq") is not None else v.group("id"))
                    if op == "=" and (attr in _CASE_SENSITIVE or attr.startswith("data-")):
                        keys.append(("value", (attr, value)))
                    else:
                        # the element's value (multi-valued: joined by spaces) holds it, maybe in other case
                        keys.append(("contains", (attr, value)))
            pos = _attribute_end(compound, m.end() - 1 if op == "]" else m.end())
            if pos is None:
                return None
            continue
        pos = m.end()
    return keys


def _plan(css):
    plan = _PLANS.get(css)
    if plan is None:
        plan = False
        if isinstance(css, str) and "|" not in css.replace("|=", "") and ":scope" not in css and "&" not in css:
            parts = _split_top(css, ",")
            keys = []
            for part in parts or ():
                compounds = _compounds(part)
                if not compounds:
                    keys = None
                    break
                k = _compound_keys(compounds[-1])
                if not k:
                    keys = None
                    break
                # every compound before it must match some element of the page too (an ancestor or an earlier
                # sibling of the element, or of one of its ancestors)
                others = [ok for ok in map(_compound_keys, compounds[:-1]) if ok]
                # with no sibling combinator in the part, each of those compounds matches an ancestor of the element
                ancestors = others if len(compounds) > 1 and len(_split_top(part, "+~") or "++") == 1 else []
                # after "+": the compound before it matches the element's previous element sibling
                adjacent = None
                if len(compounds) > 1:
                    whole = part.strip()
                    head = whole[:len(whole) - len(compounds[-1])].rstrip()
                    if head.endswith("+"):
                        adjacent = _compound_keys(compounds[-2]) or None
                keys.append((k, others, ancestors, adjacent))
            if parts and keys:
                plan = (soupsieve.compile(css), keys)
        _PLANS[css] = plan
    return plan


def _compounds(part):
    """The compound selectors of a complex selector, the last one (what the matched element itself must be) last."""
    pieces = _split_top(part.strip(), " \t\n\r\f>+~")
    if pieces is None:
        return None
    return [p for p in pieces if p]


def _best(idx, keys):
    best = None
    for kind, value in keys:
        if kind == "name":
            lst = idx.by_name.get(value, ())
        elif kind == "class":
            lst = idx.by_class.get(value, ())
        elif kind == "id":
            lst = idx.by_id.get(value, ())
        elif kind == "value":
            table = idx.values(value[0])
            if table is None:
                continue
            lst = table.get(value[1], ())
            more = table.get(value[1] + "\n")
            if more:  # (the selector's pattern is ^value$: "$" matches before a final newline too)
                lst = idx.sort(list(lst) + more)
        elif kind == "contains":
            lst = idx.containing(*value)
            if lst is None:
                continue
        else:
            lst = idx.by_attr.get(value, ())
        if best is None or len(lst) < len(best):
            best = lst
    return best


def _css_candidates(idx, keys_per_part, css):
    """The candidates for a selector's plan (`keys_per_part`, from _plan(css)): they depend on the index alone."""
    found = idx.merged.get(("css", css), False)
    if found is False:
        found = idx.merged[("css", css)] = _css_candidates_of(idx, keys_per_part)
    return found


def _css_candidates_of(idx, keys_per_part):
    lists = []
    for keys, others, ancestors, _ in keys_per_part:
        best = _best(idx, keys)
        if best and any(_best(idx, other) == () or _best(idx, other) == [] for other in others):
            best = ()  # (a compound no element of the page matches)
        if best and ancestors and len(best) > 16:
            best = _under_ancestors(idx, best, ancestors)
        lists.append(best)
    if len(lists) == 1:
        return lists[0]
    return idx.sort([tag for lst in lists for tag in lst])


def _under_ancestors(idx, tags, ancestors):
    """The tags of a list in document order that were inside a tag of the smallest of the `ancestors` key lists
    when the page was indexed (a superset of those inside one now: tags are never added or moved), when that is a
    short list; else the list."""
    holders = None
    for keys in ancestors:
        found = _best(idx, keys)
        if found is not None and (holders is None or len(found) < len(holders)):
            holders = found
    if holders is None or len(holders) > 64 or 4 * len(holders) >= len(tags):
        return tags
    spans = []
    for holder in holders:
        span = idx.span(tags, holder)
        if span is None:
            return tags
        if span[0] < span[1]:
            if spans and span[0] <= spans[-1][1]:
                if span[1] > spans[-1][1]:
                    spans[-1] = (spans[-1][0], span[1])
            else:
                spans.append(span)
    if len(spans) == 1:
        return tags[spans[0][0]:spans[0][1]]
    return [tag for lo, hi in spans for tag in tags[lo:hi]]


def _after_adjacent(idx, tags, keys_per_part):
    """For a one-part selector whose last combinator is "+": the tags of a list that are now the next element
    sibling of a tag the compound before "+" may match; else the list."""
    if len(keys_per_part) != 1 or keys_per_part[0][3] is None or len(tags) <= 16:
        return tags
    before = _best(idx, keys_per_part[0][3])
    if before is None or 4 * len(before) >= len(tags):
        return tags
    following = set()
    for tag in before:
        node = tag.next_sibling
        while node is not None and not isinstance(node, Tag):
            node = node.next_sibling
        if node is not None:
            following.add(id(node))
    return [tag for tag in tags if id(tag) in following]


def _bind_select(css, namespaces=None, limit=None, **kwargs):
    return css, namespaces, limit, kwargs


def _bind_select_one(css, namespaces=None, **kwargs):
    return css, namespaces, None, kwargs


def _fast_plan(idx, css, namespaces, kwargs):
    if idx is None or not idx.fast_css or namespaces is not None or kwargs:
        return False
    return _plan(css)


def select(target, *args, **kwargs):
    """``target.select(css)``, answered from the document's index when target is a whole document."""
    idx, scope = _scope(target)
    if idx is None:
        return target.select(*args, **kwargs)
    bound = _bind(_bind_select, args, kwargs)
    if bound is None:
        return target.select(*args, **kwargs)
    css, namespaces, limit, kw = bound
    plan = _fast_plan(idx, css, namespaces, kw)
    if not plan:
        return target.select(*args, **kwargs)
    compiled, keys = plan
    cands = idx.narrow(_css_candidates(idx, keys, css), scope)
    if cands is None:
        return target.select(*args, **kwargs)
    cands = _after_adjacent(idx, cands, keys)
    found = compiled.filter(idx.inside(cands, scope, no_template=idx.skips_template)) if cands else []
    if limit and limit > 0:
        found = found[:limit]
    result = ResultSet(None, found)
    if _VERIFY:
        _check(result, target.select(*args, **kwargs), "select", css)
    return result


def select_one(target, *args, **kwargs):
    """``target.select_one(css)``, answered from the document's index when target is a whole document."""
    idx, scope = _scope(target)
    if idx is None:
        return target.select_one(*args, **kwargs)
    bound = _bind(_bind_select_one, args, kwargs)
    if bound is None:
        return target.select_one(*args, **kwargs)
    css, namespaces, _, kw = bound
    plan = _fast_plan(idx, css, namespaces, kw)
    if not plan:
        return target.select_one(*args, **kwargs)
    compiled, keys = plan
    cands = idx.narrow(_css_candidates(idx, keys, css), scope)
    if cands is None:
        return target.select_one(*args, **kwargs)
    cands = _after_adjacent(idx, cands, keys)
    result = None
    start, size = 0, 16
    while start < len(cands):  # (in growing runs: the first match is most often among the first candidates)
        found = compiled.filter(idx.inside(cands[start:start + size], scope, no_template=idx.skips_template))
        if found:
            result = found[0]
            break
        start += size
        size *= 4
    if _VERIFY:
        _check([result], [target.select_one(*args, **kwargs)], "select_one", css)
    return result


def _check(fast, slow, *what):
    if len(fast) != len(slow) or any(a is not b for a, b in zip(fast, slow)):
        with open(os.environ.get("PARSELAND_SOUP_INDEX_VERIFY"), "a") as log:
            log.write(f"MISMATCH {what!r}: {len(fast)} vs {len(slow)}\n")


# ---- what str(soup) can hold ---------------------------------------------------------------------------------------

_PLAIN_NEEDLE = re.compile(r"[A-Za-z0-9._]{5,}")


def markup_may_contain(soup, needle):
    """False only when ``needle in str(soup)`` is False (_markup_may_contain())."""
    found = _markup_may_contain(soup, needle)
    if _VERIFY and not found and needle in str(soup):
        _check([found], [None], "markup_may_contain", needle)
    return found


def _markup_may_contain(soup, needle):
    """False only when ``needle in str(soup)`` is False, without printing the document.

    The needle is letters, digits, '.' and '_' only, five or more of them: no markup character, no part of an entity
    the printer writes (``&amp;``) and no space. So an occurrence in the printed page lies inside one tag or
    attribute name, one attribute value, or a run of strings printed side by side (strings with no tag between
    them in document order), and each of those is looked at here as it is in the tree.
    """
    if not _PLAIN_NEEDLE.fullmatch(needle) or needle in "DOCTYPE" or needle in "CDATA":
        raise ValueError(needle)  # (the printer writes those two words itself: "<!DOCTYPE html>")
    if type(soup) is not BeautifulSoup or soup.is_xml:
        return True  # (a tag prints its own name and attributes; an XML document its declaration)
    found = _indexed_may_contain(soup, needle)
    if found is not None:
        return found
    run = []
    for node in soup.descendants:
        if isinstance(node, NavigableString):
            run.append(node)
            continue
        if run:
            if needle in (run[0] if len(run) == 1 else "".join(run)):
                return True
            run = []
        if needle in node.name or (node.prefix and needle in node.prefix):
            return True
        for key, value in node.attrs.items():
            if needle in key:
                return True
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                if any(needle in str(item) for item in value):
                    return True
            elif needle in str(value):
                return True
    return bool(run) and needle in "".join(run)


def _attribute_text(tags):
    """The attribute names and values of the tags (a multi-valued one's values one by one) with a NUL between them,
    in no particular order: a needle with no NUL lies in it when it lies in a name or in a value (or one of the
    values) of a tag; False when a value is of a type that prints otherwise."""
    dicts = [attrs for attrs in map(_ATTRS_OF, tags) if attrs]
    values = list(_chain_from(map(dict.values, dicts)))
    pieces = [value for value in values if type(value) is str]
    if len(pieces) != len(values):
        others = [value for value in values if type(value) is not str]
        lists = [value for value in others if type(value) is list]
        if len(lists) != len(others):
            for value in [value for value in others if type(value) is not list]:
                if not isinstance(value, str):
                    return False
                pieces.append(value)  # (as markup_may_contain() reads it: a charset value prints no such needle)
        items = list(_chain_from(lists))
        if items and set(map(type, items)) != {str}:
            return False
        pieces += items
    return "\0".join(_chain_from(dicts)) + "\0" + "\0".join(pieces)


def _indexed_attribute_text(idx):
    """_attribute_text() of the document's tags as they were indexed: the same names and values, each tag's values
    as read then (a tag removed since adds only text that is not printed: a needle there only makes the caller look
    at the page itself)."""
    values, odd_values = idx.attr_values
    if values and not set(map(type, values)) <= {str}:
        return False  # (an item of a list value that is not a str)
    pieces = list(values)
    for value in odd_values:
        if not isinstance(value, str):
            return False
        pieces.append(value)  # (as markup_may_contain() reads it: a charset value prints no such needle)
    return "\0".join(idx.by_attr) + "\0" + "\0".join(pieces)


def walk_bounds(root):
    """(first, stop): ``root.descendants`` is the chain of next_element from first up to (not including) stop, as
    BeautifulSoup walks it (stop: the next_element of the root's last descendant; for a whole document, the deepest
    last child's); (None, None) when the root has no children."""
    if not root.contents:
        return None, None
    if root.next_sibling is not None:
        last = root.next_sibling.previous_element
    else:
        last = root
        while isinstance(last, Tag) and last.contents:
            last = last.contents[-1]
    return root.contents[0], last.next_element


def _indexed_may_contain(soup, needle):
    """markup_may_contain() with the tag names and attribute values read from the page's index (names never change,
    attributes are never set; a value table lists any tag that holds the needle in a value, A-Z and a-z alike, among
    others), and only the strings walked; None when the index can't tell."""
    idx = _index(soup)
    if idx is None or not idx.fast_find:
        return None  # (a tag with a prefix prints it)
    if any(needle in name for name in idx.by_name):
        return True
    if idx.attr_text is None:
        idx.attr_text = _indexed_attribute_text(idx)
    if idx.attr_text is False or needle in idx.attr_text:
        return None  # (a value of another type, or the needle in a value: the walk tells which tag, and if it is in)
    # the strings, a NUL for each tag between them: a run of strings printed side by side is one stretch without one
    pieces = []
    append = pieces.append
    node, stop = walk_bounds(soup)
    while node is not stop:  # (soup.descendants)
        append(node if isinstance(node, NavigableString) else "\0")
        node = node.next_element
    return needle in "".join(pieces)


def remembered(soup, key, compute):
    """compute(): the first tag of the whole document `soup` that a query `key` names finds (or None), looked up once
    per document. Tags are never added, renamed or given attributes, only removed: a query that found nothing finds
    nothing later, and the tag it found, while it is still in the document, is still the first it finds."""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    if idx is None:
        return compute()
    memo = idx.memo
    if key in memo:
        tag = memo[key]
        if tag is None or idx.inside((tag,)):
            return tag
    tag = memo[key] = compute()
    return tag


def class_tags(soup, test):
    """The tags of the document now that have a class name passing `test`, in document order; None when no index
    answers (soup not a whole document, or a class name or id value that is not a str)."""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    if idx is None or idx.odd_tokens:
        return None
    found = [tag for token, tags in idx.by_class.items() if test(token) for tag in tags]
    return idx.inside(idx.sort(found)) if found else found


def id_tags(soup, test):
    """The tags of the document now whose id value passes `test`, in document order; None as for class_tags()."""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    if idx is None or idx.odd_tokens:
        return None
    found = [tag for value, tags in idx.by_id.items() if test(value) for tag in tags]
    return idx.inside(idx.sort(found)) if found else found


def tags_with_values(soup, keys, test):
    """The tags of the document now that have one of the attributes `keys` with a value v for which `v and
    test(str(v))`, in document order; None when no index answers."""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    if idx is None:
        return None
    found = []
    for key in keys:
        for tag in idx.by_attr.get(key, ()):
            attrs = tag.attrs
            if attrs:
                value = attrs.get(key)
                if value and test(str(value)):
                    found.append(tag)
    return idx.inside(idx.sort(found)) if found else found


def value_holders(soup, key, needle):
    """The tags of the document now whose `key` value may hold `needle` (A-Z and a-z taken alike; a multi-valued
    attribute's values one by one, or joined with spaces), in document order: a superset a caller tests itself;
    None when no index answers."""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    if idx is None:
        return None
    found = idx.containing(key, needle)
    if found is None:
        return None
    return idx.inside(found) if found else []


def values_absent(soup, *pairs):
    """True only when, for each (key, needle) pair, no tag of the document `soup` now has a `key` value that holds
    `needle` (A-Z and a-z taken alike; a multi-valued attribute's values one by one, or joined with spaces): a claim
    test's cheap first look. False when an index can't tell."""
    for key, needle in pairs:
        if value_holders(soup, key, needle) != []:
            return False
    return True


def in_document_order(soup, tags):
    """The tags (each a tag of the document now, other than the document itself), in document order, once each;
    None when no index answers."""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    if idx is None:
        return None
    order = idx.order
    keyed = {}
    for tag in tags:
        position = order.get(id(tag))
        if position is None:
            return None
        keyed[position] = tag
    return [keyed[position] for position in sorted(keyed)]


def lowercase_names(soup):
    """Whether soup is an indexed document whose tag names are all lower-case."""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    return idx is not None and all(name == name.lower() for name in idx.by_name)


def child(target, name):
    """``target.<name>`` for the tag names read that way (``soup.head``): on a tag, BeautifulSoup reads an attribute
    it hasn't got as ``find(name)``; anything else is asked for the attribute."""
    if type(target) is BeautifulSoup:
        return remembered(target, ("child", name), lambda: find(target, name))  # (the first such tag: see there)
    if type(target) is Tag:
        return find(target, name)
    return getattr(target, name)


# ---- str(tag) ------------------------------------------------------------------------------------------------------

from bs4.element import (AttributeValueWithCharsetSubstitution, CData, Comment, Declaration, Doctype,  # noqa: E402
                         ProcessingInstruction, RubyParenthesisString, RubyTextString, Script, Stylesheet,
                         TemplateString, XMLProcessingInstruction)

# strings printed through the formatter's entity substitution (none of them has a prefix or a suffix)
_TEXT_TYPES = frozenset(kind for kind in (NavigableString, Script, Stylesheet, TemplateString, RubyTextString,
                                          RubyParenthesisString) if kind.PREFIX == "" and kind.SUFFIX == "")
# strings printed as they are, between their prefix and suffix
_RAW_TYPES = {kind: (kind.PREFIX, kind.SUFFIX) for kind in (CData, ProcessingInstruction, XMLProcessingInstruction,
                                                             Comment, Declaration, Doctype)}
_CDATA_TAGS = frozenset(("script", "style"))  # the HTML formatter's tags whose strings are not substituted


def _open_tag(tag, close):
    attrs = tag.attrs
    prefix = tag.prefix
    out = "<" + prefix + ":" + tag.name if prefix else "<" + tag.name
    if not attrs:
        return out + close + ">"
    for key, val in (sorted(attrs.items()) if len(attrs) > 1 else attrs.items()):
        if type(val) is not str:
            if val is None:
                out += " " + key
                continue
            if isinstance(val, (list, tuple)):
                val = " ".join(val)
            elif not isinstance(val, str):
                val = str(val)
            elif isinstance(val, AttributeValueWithCharsetSubstitution):
                val = val.encode("utf-8")
        if "&" in val:
            val = val.replace("&", "&amp;")
        if "<" in val:
            val = val.replace("<", "&lt;")
        if ">" in val:
            val = val.replace(">", "&gt;")
        if '"' not in val:
            out += f' {key}="{val}"'
        elif "'" in val:
            out += " " + str(key) + '="' + val.replace('"', "&quot;") + '"'
        else:
            out += " " + str(key) + "='" + val + "'"
    return out + close + ">"


def markup(node):
    """``str(node)``, printed by _markup()."""
    printed = _markup(node)
    if _VERIFY and printed != str(node):
        _check([printed], [None], "markup")
    return printed


def _markup(node):
    """``str(node)`` for a tag of an HTML document or the document itself: the page printed as BeautifulSoup's
    default ("minimal") formatter prints it. Printed from each tag's children in turn (the walk over the document
    BeautifulSoup prints from meets them in that order); _walked_markup() when a node is of a kind this printer
    doesn't know, or the tree nests deeper than the stack allows."""
    if not isinstance(node, Tag):
        return str(node)
    root = node
    while root.parent is not None:
        root = root.parent
    if type(root) is not BeautifulSoup or root.is_xml:
        return str(node)
    pieces = []
    append = pieces.append
    text_types = _TEXT_TYPES
    raw_types = _RAW_TYPES
    cdata_tags = _CDATA_TAGS

    def emit(tag, cdata):
        for c in tag.contents:
            kind = type(c)
            if kind in text_types:
                if not cdata:
                    if "&" in c:
                        c = c.replace("&", "&amp;")
                    if "<" in c:
                        c = c.replace("<", "&lt;")
                    if ">" in c:
                        c = c.replace(">", "&gt;")
                append(c)
            elif kind is Tag:
                if c.contents or not c.can_be_empty_element:
                    name = c.name
                    if c.hidden:
                        emit(c, name in cdata_tags)
                    elif c.prefix:
                        append(_open_tag(c, ""))
                        emit(c, name in cdata_tags)
                        append("</" + c.prefix + ":" + name + ">")
                    else:
                        append(_open_tag(c, "") if c.attrs else "<" + name + ">")
                        emit(c, name in cdata_tags)
                        append("</" + name + ">")
                elif not c.hidden:
                    append(_open_tag(c, "/"))
            elif kind in raw_types:
                before, after = raw_types[kind]
                append(before + c + after)
            else:
                raise LookupError(kind)

    try:
        if node.contents or not node.can_be_empty_element:
            if node.hidden:
                emit(node, node.name in cdata_tags)
            else:
                append(_open_tag(node, ""))
                emit(node, node.name in cdata_tags)
                append("</" + node.prefix + ":" + node.name + ">" if node.prefix else "</" + node.name + ">")
        elif not node.hidden:
            append(_open_tag(node, "/"))
    except (LookupError, RecursionError):
        return _walked_markup(node)
    return "".join(pieces)


def _walked_markup(node):
    """markup(node), printed in one walk over the node's descendants."""
    pieces = []
    append = pieces.append
    stack = []
    pop = stack.pop
    push = stack.append
    text_types = _TEXT_TYPES
    raw_types = _RAW_TYPES

    if node.hidden:
        walk = node.descendants
    else:
        walk = [node]
        walk.extend(node.descendants)
    for c in walk:
        parent = c.parent
        while stack and parent is not stack[-1]:
            done = pop()
            if not done.hidden:
                append("</" + done.prefix + ":" + done.name + ">" if done.prefix else "</" + done.name + ">")
        kind = type(c)
        if kind in text_types:
            if parent is not None and parent.name in _CDATA_TAGS:
                append(c)
            else:
                text = c
                if "&" in text:
                    text = text.replace("&", "&amp;")
                if "<" in text:
                    text = text.replace("<", "&lt;")
                if ">" in text:
                    text = text.replace(">", "&gt;")
                append(text)
        elif kind is Tag:
            if c.contents or not c.can_be_empty_element:
                append("" if c.hidden else _open_tag(c, ""))
                push(c)
            else:
                append("" if c.hidden else _open_tag(c, "/"))
        elif kind in raw_types:
            before, after = raw_types[kind]
            append(before + c + after)
        else:
            return str(node)  # (a node of a kind this printer doesn't know)
    while stack:
        done = pop()
        if not done.hidden:
            append("</" + done.prefix + ":" + done.name + ">" if done.prefix else "</" + done.name + ">")
    return "".join(pieces)


def named_tags(soup, test):
    """The tags of the document now whose name passes test(name), in document order; None when no index answers.
    (Tags are never renamed, added or moved: the index's names and order are the page's.)"""
    idx = _index(soup) if type(soup) is BeautifulSoup else None
    if idx is None:
        return None
    lists = [tags for name, tags in idx.by_name.items() if test(name)]
    if not lists:
        return []
    found = lists[0] if len(lists) == 1 else idx.sort([tag for tags in lists for tag in tags])
    return idx.inside(found)


_DEFAULT_TYPES = (NavigableString, CData)  # a Tag's interesting_string_types but for <script>, <style>, <template> ...


def _text_holders(soup, phrase, lowered):
    return _text_holders_of(soup, (phrase,), lowered)


def _text_holders_of(soup, phrases, lowered):
    """The ids of the tags of the document now whose text (get_text(): its interesting strings run together) may hold
    `phrase` (in it lower-cased, when `lowered`: the phrase is then lower-case ASCII), and of every tag that reads
    strings of other kinds; None when not known.

    A tag that reads the default kinds (NavigableString, CData) reads a run of the page's such strings, those in
    its subtree, so a phrase in its text is one in all of them run together that starts in one of its strings."""
    strings = []
    append = append_string = strings.append
    others = {}
    default = _DEFAULT_TYPES
    for node in soup.descendants:
        kind = type(node)
        if kind is NavigableString or kind is CData:
            append_string(node)
        elif kind is Tag:
            types = node.interesting_string_types
            if types is not default and types != default:
                others[id(node)] = node
        elif not isinstance(node, NavigableString):
            return None  # (a tag of another class)
    joined = "".join(strings)
    if lowered:
        text = joined.lower()
        if len(text) != len(joined):
            return None  # (a character lower-cased to several: positions would not line up)
    else:
        text = joined
    holders = dict(others)
    found = {}  # (the tags added for a string, with their ancestors)
    starts = None
    for phrase in phrases:
        at = text.find(phrase)
        if at == -1:
            continue
        if starts is None:
            starts = [0]
            total = 0
            for string in strings:
                total += len(string)
                starts.append(total)
        last = -1
        while at != -1:
            index = bisect.bisect_right(starts, at) - 1
            if index != last:
                last = index
                parent = strings[index].parent
                while parent is not None and id(parent) not in found:
                    found[id(parent)] = parent
                    parent = parent.parent
            at = text.find(phrase, at + 1)
    holders.update(found)
    return holders


def text_holder_ids(soup, phrases):
    """{id: tag} of the tags of the document now whose get_text(), lower-cased, may hold one of `phrases` (lower-case
    ASCII), and of tags that read strings of other kinds: a superset; None when not known."""
    if type(soup) is not BeautifulSoup or _index(soup) is None:
        return None
    if not all(phrase and phrase.isascii() and phrase == phrase.lower() for phrase in phrases):
        return None
    return _text_holders_of(soup, phrases, True)


def tags_whose_text_may_hold(soup, phrase, lowered=False, name_test=None):
    """The tags of the document now (other than the document) whose name passes name_test (any, when None) and
    whose get_text() (lower-cased, when `lowered`) may hold `phrase`, in document order; None when not known.
    A superset: a caller tests each tag itself."""
    if type(soup) is not BeautifulSoup or _index(soup) is None:
        return None
    if lowered and (not phrase.isascii() or phrase != phrase.lower()):
        return None
    holders = _text_holders(soup, phrase, lowered)
    if holders is None:
        return None
    tags = [tag for tag in holders.values() if tag is not soup and (name_test is None or name_test(tag.name))]
    return in_document_order(soup, tags)


def find_where(target, names, test, fallback):
    """target.find(fallback) for a lambda `fallback` that is True only for tags whose name passes `names` and that
    pass test(tag): the first such tag in document order."""
    tags = named_tags(target, names)
    if tags is None:
        return target.find(fallback)
    result = next((tag for tag in tags if test(tag)), None)
    if _VERIFY:
        _check([result], [target.find(fallback)], "find_where")
    return result


def find_where_text(target, phrase, lowered, test, fallback, names=None):
    """target.find(fallback) for a lambda `fallback` that is True only for tags whose name passes `names` (any, when
    None), whose get_text() (lower-cased, when `lowered`) holds `phrase`, and that pass test(tag)."""
    tags = tags_whose_text_may_hold(target, phrase, lowered, names)
    if tags is None:
        return target.find(fallback)
    result = next((tag for tag in tags if test(tag)), None)
    if _VERIFY:
        _check([result], [target.find(fallback)], "find_where_text", phrase)
    return result


def find_all_where_text(target, phrase, lowered, test, fallback, names=None):
    """target.find_all(fallback), for a lambda as find_where_text() takes."""
    tags = tags_whose_text_may_hold(target, phrase, lowered, names)
    if tags is None:
        return target.find_all(fallback)
    result = ResultSet(None, [tag for tag in tags if test(tag)])
    if _VERIFY:
        _check(result, target.find_all(fallback), "find_all_where_text", phrase)
    return result
