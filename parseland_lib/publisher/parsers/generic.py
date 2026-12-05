from parseland_lib import soup_index as _sx
import functools
from bisect import bisect_right
from itertools import accumulate, chain, islice
import re

from bs4 import BeautifulSoup, NavigableString
from bs4.element import CData, Tag

from parseland_lib.publisher.parsers.parser import PublisherParser


# how a byline's legend opens after its star: "* Corresponding author", "* E-mail: ...", "* To whom correspondence ..."
_LEGEND_OPENER = re.compile(
    r"\s*(?:corresponding|correspondence|authors?\s+for\s+correspondence|to\s+whom|"
    r"address\s+(?:all\s+)?correspondence|e-?mail|contact)\b", re.I)


# Every correspondence marker _has_correspondence_marker reads in a text has this word in it
_CORRESPOND_WORD = re.compile(r"correspond", re.I)
_STAR = re.compile(r"[*∗]")  # what _has_star() looks for
_NODE_TEXT_ATTRS = ("title", "aria-label", "data-authorindex")


def _page_strings(soup):
    """The strings among the soup's descendants, in order."""
    strings = []
    append = strings.append
    node, stop = _sx.walk_bounds(soup)
    while node is not stop:  # (soup.descendants)
        if isinstance(node, NavigableString):
            append(node)
        node = node.next_element
    return strings


def _tags_holding(strings, pattern):
    """The tags (by id) that have a string in which `pattern` finds something among their descendants (`strings`:
    _page_strings() of the page). The pattern finds no NUL character in any match, and so nothing across the NULs
    the strings are joined with here.

    _node_text joins a tag's strings and a few attribute values with spaces and squeezes whitespace, so a run of
    non-space characters in it is in one of those strings or values: a tag none of whose strings or values holds
    a marker word or character has a text without it, and need not be read."""
    holding = {}
    joined = "\0".join(strings)
    indexes = _literal_holders(strings, joined, pattern)
    if indexes is None:
        if pattern.search(joined) is None:
            return holding
        starts = [0]
        starts.extend(accumulate(len(string) + 1 for string in strings))
        indexes = (bisect_right(starts, match.start()) - 1 for match in pattern.finditer(joined))
    last = -1
    for index in indexes:
        if index == last:
            continue
        last = index
        node = strings[index]
        kind = type(node)
        parent = node.parent
        while parent is not None:
            # only the strings get_text reads for that tag: a <body> doesn't read its <script>s' strings
            types = parent.interesting_string_types
            if types is None or (kind is types if isinstance(types, type) else kind in types):
                holding[id(parent)] = parent
            parent = parent.parent
    return holding


def _literal_holders(strings, joined, pattern):
    """The indexes of the strings (joined with NULs in `joined`) in which `pattern` finds something, ascending (an
    index once per match), found by plain substring search, for _STAR and _CORRESPOND_WORD; None for another pattern
    or when a string holds a NUL.

    _STAR finds the two characters themselves. _CORRESPOND_WORD (re.I) finds the word in any case of its ASCII
    letters, and with U+017F (long s) for its s: on a text without that character, the word in the UTF-8 of the
    text with ASCII letters lower-cased (no other byte of the UTF-8 of a character is ASCII)."""
    if pattern is _STAR:
        haystack, needles = joined, ("*", "\u2217")
        nul = "\0"
    elif pattern is _CORRESPOND_WORD and "\u017f" not in joined:
        try:
            haystack, needles = joined.encode("utf-8").lower(), (b"correspond",)
        except UnicodeEncodeError:
            return None
        nul = b"\0"
    else:
        return None
    if haystack.count(nul) != len(strings) - 1:
        return None  # (a string with a NUL in it)
    positions = []
    for needle in needles:
        find = haystack.find
        at = find(needle)
        while at != -1:
            positions.append(at)
            at = find(needle, at + 1)
    if len(needles) > 1:
        positions.sort()
    indexes = []
    count = haystack.count
    index = last = 0
    for at in positions:
        index += count(nul, last, at)
        last = at
        indexes.append(index)
    return indexes


def _attribute_holds(tag, test):
    attrs = tag.attrs
    if not attrs:
        return False
    for attr in _NODE_TEXT_ATTRS:
        value = attrs.get(attr)
        if value and test(str(value)):
            return True
    return False


_TEXT_LIMIT = 1200  # the longest text a correspondence block or byline candidate may have
_DEFAULT_TYPES = (NavigableString, CData)  # the strings a tag but <script>, <style>, <template> ... reads


def _text_exceeds(tag, limit=_TEXT_LIMIT):
    """Whether _node_text(tag) is surely longer than `limit`, read from as few of its strings as that takes.

    _node_text starts with get_text(" ", strip=True) squeezed: the tag's non-empty stripped strings, each with its
    whitespace runs squeezed to one space, joined by single spaces (the attribute values it adds after them only
    lengthen it). Its length is at least that of those strings so far."""
    types = tag.interesting_string_types
    total = -1
    for node in tag.descendants:
        if types is None:
            if not isinstance(node, NavigableString):
                continue
        else:
            kind = type(node)
            if isinstance(types, type):
                if kind is not types:
                    continue
            elif kind not in types:
                continue
        words = node.split()
        if words:
            total += 1 + len(words) - 1
            for word in words:
                total += len(word)
            if total > limit:
                return True
    return False


def _names_corresponding_author(class_name):
    """Whether a class list naming this class may name "corresponding-author" (_has_correspondence_marker): the
    names joined by spaces have it when one of them does, it having no space."""
    return "corresponding-author" in class_name.lower()


def _compact(text):
    """The text's lower-cased letters and digits a-z, 0-9 (asked for each author in turn: the last one is kept)."""
    if _LAST_COMPACT and _LAST_COMPACT[0] == text:
        return _LAST_COMPACT[1]
    compact = re.sub(r"[^a-z0-9]+", "", text.lower())
    _LAST_COMPACT[:] = [text, compact]
    return compact


_LAST_COMPACT = _sx.page_cache([])


def _has_star(text):
    return "*" in text or "∗" in text


def _caseless_lower(text):
    """text.lower(), or None when the text has a character a case-blind pattern matches to an ASCII letter (U+0130,
    U+0131, U+017F, U+212A): elsewhere an ASCII letter or digit lower-cases to itself or its small letter, and no other
    character to one of them."""
    if "\u0130" in text or "\u0131" in text or "\u017f" in text or "\u212a" in text:
        return None
    return text.lower()


_NON_WORD_RUN = re.compile(r"\W+")
_BEFORE_STAR_RUN = re.compile(r"[\d,\s†‡§#]*")
_ASCII_ALNUM_LOWER = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")


def _star_matches(text, lowered, tokens):
    """The star positions of _author_star_patterns()'s pattern for these name tokens in this order, matched with
    finditer() in text, worked out without compiling it (lowered: _caseless_lower(text), as long as text, each
    character lower-cased to one). The pattern, case-blind: no letter or digit before; the tokens, each but the
    first after a run of non-word characters (the run is all of them there: a token starts with a word character);
    no letter or digit after; then a run of digits, commas, white space, daggers, section signs and "#" (all of it:
    a star is none of them) and a star. In a text without U+0130, U+0131, U+017F and U+212A, the characters the
    case-blind letters and digits take are the ASCII letters and digits, lower-cased in `lowered`."""
    first = tokens[0].lower()
    rest = [token.lower() for token in tokens[1:]]
    size = len(text)
    found = []
    at = lowered.find(first)
    while at >= 0:
        end = None
        if at == 0 or lowered[at - 1] not in _ASCII_ALNUM_LOWER:
            pos = at + len(first)
            for token in rest:
                run = _NON_WORD_RUN.match(text, pos)
                if run is None or not lowered.startswith(token, run.end()):
                    pos = None
                    break
                pos = run.end() + len(token)
            if pos is not None and (pos == size or lowered[pos] not in _ASCII_ALNUM_LOWER):
                star = _BEFORE_STAR_RUN.match(text, pos).end()
                if star < size and text[star] in "*\u2217":
                    end = star + 1
        if end is not None:
            found.append(end - 1)
            at = lowered.find(first, end)  # (finditer goes on after a match)
        else:
            at = lowered.find(first, at + 1)
    return found


def _star_after_name(text, lowered, tokens):
    """GenericPublisherParser._author_has_attached_star(text, name) for a name of these tokens (see _star_matches)."""
    orders = [tokens]
    if len(tokens) >= 2:
        orders.append(list(reversed(tokens)))
    for ordered in orders:
        for star in _star_matches(text, lowered, ordered):
            if _LEGEND_OPENER.match(text, star + 1) and re.search(r"[*∗]", text[:star]):
                continue
            return True
    return False


class GenericPublisherParser(PublisherParser):
    parser_name = "generic_publisher_parser"

    def __init__(self, soup):
        super().__init__(soup)
        self._parse_result = None

    def is_publisher_specific_parser(self):
        return False

    def authors_found(self):
        parsed = self.parse()
        return parsed.get('authors') or parsed.get('abstract')

    def parse(self):
        if not self._parse_result:
            authors = self.parse_author_meta_tags()
            authors = self.mark_preprints_starred_corresponding(authors)
            self._strings_memo = []  # (the two readers below only read the page)
            try:
                authors = self.mark_explicit_correspondence_block(authors)
                authors = self.mark_visible_byline_starred_corresponding(authors)
            finally:
                self._strings_memo = None
            self._parse_result = {
                "authors": authors,
                "abstract": (
                    self.parse_abstract_meta_tags(include_seo_tags=False)
                    or self.parse_structured_abstract_section()
                    or self.parse_printed_seo_description()
                ),
            }

        return self._parse_result

    @staticmethod
    def _person_key(name):
        return re.sub(r"[^a-z0-9]+", "", (name or "").lower())

    def mark_preprints_starred_corresponding(self, authors):
        """Use Preprints.org's visible byline star when citation metadata omits CA.

        Preprints.org exposes authors in citation meta tags but keeps the
        corresponding marker only in ``div.manuscript-authors`` as a ``*`` sup.
        Keep this domain-specific so generic citation metadata pages elsewhere
        do not inherit star semantics from unrelated footnote markers.
        """
        if not authors or not self.domain_in_meta_og_url("preprints.org"):
            return authors
        byline = _sx.select_one(self.soup, "div.manuscript-authors")
        if not byline:
            return authors

        starred_keys = set()
        for sup in _sx.find_all(byline, "sup"):
            if "*" not in sup.get_text(" ", strip=True):
                continue
            name_text = ""
            for sibling in sup.previous_siblings:
                if hasattr(sibling, "get_text"):
                    text = sibling.get_text(" ", strip=True)
                else:
                    text = str(sibling).strip()
                if text:
                    name_text = re.split(r",|;", text)[-1].strip()
                    break
            key = self._person_key(name_text)
            if key:
                starred_keys.add(key)

        if not starred_keys:
            return authors
        for author in authors:
            key = self._person_key(author.get("name"))
            if key in starred_keys:
                author["is_corresponding"] = True
            elif author.get("is_corresponding") is None:
                author["is_corresponding"] = False
        return authors

    _strings_memo = None  # [_page_strings(self.soup)] once read, while readers that change nothing run

    def _strings(self):
        memo = self._strings_memo
        if memo is None:
            return _page_strings(self.soup)
        if not memo:
            memo.append(_page_strings(self.soup))
        return memo[0]

    def _candidates(self, holding, test, class_test=None):
        """The tags of the page the loops below may take, in document order (_sx.find_all(soup, True): all of them,
        when no index answers): those in `holding`, those with a value v of an attribute _node_text reads for which
        test(str(v)), and those with a class name passing class_test."""
        soup = self.soup
        found = _sx.tags_with_values(soup, _NODE_TEXT_ATTRS, test)
        named = [] if class_test is None else _sx.class_tags(soup, class_test)
        if found is not None and named is not None:
            found = _sx.in_document_order(soup, [*found, *named, *(tag for tag in holding.values() if tag is not soup)])
            if found is not None:
                return found
        return _sx.find_all(soup, True)

    _text_cache = None  # id(tag) -> _node_text(tag), while a reader that changes nothing walks the page

    def _node_text(self, node):
        cache = self._text_cache
        if cache is None:
            return self._read_node_text(node)
        text = cache.get(id(node))
        if text is None:
            text = cache[id(node)] = self._read_node_text(node)
        return text

    _long_cache = None  # id(tag) -> _text_exceeds(tag), alongside _text_cache

    def _is_long(self, node):
        """Whether len(self._node_text(node)) > 1200 is sure, without reading all of a long text."""
        text_cache = self._text_cache
        if text_cache is not None:
            text = text_cache.get(id(node))
            if text is not None:
                return len(text) > _TEXT_LIMIT
        cache = self._long_cache
        if cache is None:
            return _text_exceeds(node)
        found = cache.get(id(node))
        if found is None:
            found = cache[id(node)] = self._text_exceeds(node)
        return found

    def _text_exceeds(self, tag):
        """_text_exceeds(tag), read from the page's strings (self._strings()) in the tag's run of them, while the
        readers that change nothing run: a tag's descendants are the nodes from its first child to its last
        descendant in document order, and so its strings a run of the page's."""
        memo = self._strings_memo
        types = tag.interesting_string_types
        if not memo or (types is not _DEFAULT_TYPES and types != _DEFAULT_TYPES):
            return _text_exceeds(tag)
        if not tag.contents:
            return False
        if len(memo) == 1:
            strings = memo[0]
            memo.append(dict(zip(map(id, strings), range(len(strings)))))
            memo.append([None] * len(strings))
        strings, positions, weights = memo
        last = tag
        while isinstance(last, Tag) and last.contents:
            last = last.contents[-1]
        node = tag.contents[0]
        while not isinstance(node, NavigableString):
            if node is last:
                return False  # (no string in it)
            node = node.next_element
            if node is None:
                return _text_exceeds(tag)
        start = positions.get(id(node))
        node = last
        while not isinstance(node, NavigableString):
            node = node.previous_element
            if node is None or node is tag:
                return _text_exceeds(tag)
        end = positions.get(id(node))
        if start is None or end is None or end < start:
            return _text_exceeds(tag)
        total = -1
        for index in range(start, end + 1):
            weight = weights[index]
            if weight is None:
                string = strings[index]
                kind = type(string)
                if kind is NavigableString or kind is CData:
                    words = string.split()
                    weight = len(words) + sum(map(len, words)) if words else 0
                else:
                    weight = 0
                weights[index] = weight
            if weight:
                total += weight
                if total > _TEXT_LIMIT:
                    return True
        return False

    @staticmethod
    def _read_node_text(node):
        if not node:
            return ""
        parts = []
        text = node.get_text(" ", strip=True)
        if text:
            parts.append(text)
        for attr in ("title", "aria-label", "data-authorindex"):
            value = node.get(attr)
            if value:
                parts.append(str(value))
        return re.sub(r"\s+", " ", " ".join(parts)).strip()

    @staticmethod
    @functools.lru_cache(maxsize=2048)  # asked for each author at every candidate block of a page
    def _person_keys(name):
        """The name as letters-and-digits keys in the two orders a page prints it: as the tag has it, and with the
        family name at the other end ("Aziz, Hamidi Abdul" -> "Hamidi Abdul Aziz"; "Olivier J.J. Ronsin" ->
        "Ronsin, Olivier J.J."). Not every word reversed: for a name of three words or more that order ("Abdul
        Hamidi Aziz") is no page's, so the named author went unmatched and a block naming every author looked like
        it named one other, who got the mark (#2239: Springer chapters and Pure portals read as record pages)."""
        name = name or ""
        if "," in name:
            first, _, rest = name.partition(",")
        else:
            words = name.split()
            first, rest = (words[-1], " ".join(words[:-1])) if words else ("", "")
        parts = [re.sub(r"[^a-z0-9]+", "", part.lower()) for part in (first, rest)]
        parts = [part for part in parts if part]
        return frozenset(("".join(parts), "".join(reversed(parts)))) if parts else frozenset()

    @classmethod
    def _text_has_person(cls, text, name):
        compact = _compact(text or "")
        return any(key and key in compact for key in cls._person_keys(name))

    @staticmethod
    def _has_email_signal(text, node):
        if re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", text or "", re.I):
            return True
        return bool(node and _sx.select_one(node, 'a[href^="mailto:"]:not([href^="mailto:?"])'))

    @staticmethod
    def _has_correspondence_marker(text, node):
        if node:
            class_text = " ".join(str(c) for c in (node.get("class") or []))
            if "corresponding-author" in class_text.lower():
                return True
        return bool(re.search(
            r"\b(corresponding author|correspondence to|author for correspondence|"
            r"corresponding e-?mail|corresponding email)\b",
            text or "",
            re.I,
        ))

    def _small_explicit_correspondence_block(self, marker_node, authors):
        for node in [marker_node, *list(marker_node.parents)[:6]]:
            if self._is_long(node):
                continue  # (it would be passed over below: as long, if not for lacking a marker)
            text = self._node_text(node)
            if not self._has_correspondence_marker(text, node):
                continue
            if len(text) > 1200:
                continue
            matched = [
                author for author in authors
                if self._text_has_person(text, author.get("name"))
            ]
            if len(matched) == 1:
                return node, matched
            if len(authors) == 1 and self._has_email_signal(text, node):
                return node, authors
        return None, []

    def mark_explicit_correspondence_block(self, authors):
        """Mark CAs only when a compact author block explicitly says so.

        Generic pages contain many courtesy mailto links and support/contact
        addresses, so this intentionally ignores email-only signals. The block
        must contain an explicit correspondence marker and exactly one parsed
        author name, or be a one-author page with an explicit marker plus email.
        """
        if not authors:
            return authors

        matched_keys = set()
        holding = _tags_holding(self._strings(), _CORRESPOND_WORD)
        self._text_cache = {}  # (the loop only reads the page)
        self._long_cache = {}
        try:
            search = _CORRESPOND_WORD.search
            for tag in self._candidates(holding, search, _names_corresponding_author):
                if id(tag) not in holding:
                    attrs = tag.attrs
                    if not attrs:
                        continue  # no marker in its text (see _tags_holding) nor in its attributes
                    for attr in _NODE_TEXT_ATTRS:
                        value = attrs.get(attr)
                        if value and search(str(value)):
                            break
                    else:
                        if not (attrs.get("class") and self._has_correspondence_marker("", tag)):
                            continue  # no marker in its text (see _tags_holding)
                if all(self._is_long(node) for node in chain((tag,), islice(tag.parents, 6))):
                    continue  # no block _small_explicit_correspondence_block could take
                text = self._node_text(tag)
                if not self._has_correspondence_marker(text, tag):
                    continue
                _, matched = self._small_explicit_correspondence_block(tag, authors)
                for author in matched:
                    key = self._person_key(author.get("name"))
                    if key:
                        matched_keys.add(key)
        finally:
            self._text_cache = None
            self._long_cache = None

        if not matched_keys:
            return authors
        for author in authors:
            key = self._person_key(author.get("name"))
            if key in matched_keys:
                author["is_corresponding"] = True
            elif author.get("is_corresponding") is None:
                author["is_corresponding"] = False
        return authors

    @staticmethod
    def _node_attr_text(node):
        parts = []
        for attr in ("class", "id", "role", "property", "name", "title", "aria-label"):
            value = node.get(attr)
            if isinstance(value, list):
                parts.extend(str(item) for item in value)
            elif value:
                parts.append(str(value))
        return " ".join(parts).lower()

    @classmethod
    def _is_likely_byline_node(cls, node, text, authors):
        attr_text = cls._node_attr_text(node)
        if re.search(r"\b(author|authors|byline|by-line|contrib|contributor|creator)\b", attr_text):
            return True
        matched_count = sum(
            1 for author in authors
            if cls._text_has_person(text, author.get("name"))
        )
        if len(authors) == 1:
            return matched_count == 1 and len(text) <= 500
        return matched_count >= 2 and len(text) <= 700

    @staticmethod
    def _has_star_marker(text):
        return "*" in (text or "") or "∗" in (text or "")

    @staticmethod
    def _author_star_patterns(name):
        tokens = re.findall(r"[A-Za-z0-9]+", name or "")
        if not tokens:
            return []
        orders = [tokens]
        if len(tokens) >= 2:
            orders.append(list(reversed(tokens)))
        patterns = []
        for ordered in orders:
            name_re = r"[\s\W]+".join(re.escape(token) for token in ordered)
            patterns.append(
                re.compile(
                    rf"(?<![A-Za-z0-9]){name_re}(?![A-Za-z0-9])"
                    rf"\s*(?:[\d,\s†‡§#]+)?[*∗]",
                    re.I,
                )
            )
        return patterns

    @classmethod
    def _author_has_attached_star(cls, text, name, lowered=False):
        text = text or ""
        if lowered is not None:
            # every token of the name is in a match, in A-Z/a-z either case: a text whose lower-cased form lacks
            # one has none (lowered: None when the text has a character the case-blind patterns take for an ASCII
            # letter, U+0130, U+0131, U+017F, U+212A)
            if lowered is False:
                lowered = _caseless_lower(text)
            if lowered is not None:
                tokens = re.findall(r"[A-Za-z0-9]+", name or "")
                if any(token.lower() not in lowered for token in tokens):
                    return False
                if tokens:
                    return _star_after_name(text, lowered, tokens)
        for pattern in cls._author_star_patterns(name):
            for match in pattern.finditer(text):
                star = match.end() - 1
                # A star that opens the legend ("* Corresponding author for this work") is the legend's own key,
                # not a mark on the name printed before it: Elsevier Pure portals print the legend right after
                # the last author, who was marked along with the starred one (#2239). Only when an earlier star
                # is there for the legend to explain: a lone star between a name and the label is that name's.
                if _LEGEND_OPENER.match(text, star + 1) and re.search(r"[*∗]", text[:star]):
                    continue
                return True
        return False

    def _has_nested_byline_star_candidate(self, node, authors):
        for child in _sx.find_all(node, True):
            if child.name in {"script", "style", "meta", "head", "title"}:
                continue
            if self._is_long(child):
                continue
            text = self._node_text(child)
            if (
                text
                and len(text) <= 1200
                and self._has_star_marker(text)
                and self._is_likely_byline_node(child, text, authors)
            ):
                return True
        return False

    def _nearby_star_note_text(self, node):
        pieces = [self._node_text(node)]
        for sibling in list(node.next_siblings)[:4]:
            if hasattr(sibling, "get_text"):
                text = sibling.get_text(" ", strip=True)
            else:
                text = str(sibling).strip()
            if text:
                pieces.append(text)
            if len(" ".join(pieces)) > 1200:
                break
        parent = getattr(node, "parent", None)
        if parent and not self._is_long(parent):
            parent_text = self._node_text(parent)
            if parent_text and len(parent_text) <= 1200:
                pieces.append(parent_text)
        return re.sub(r"\s+", " ", " ".join(pieces)).strip()

    @staticmethod
    def _star_note_polarity(text):
        snippets = [match.group(0) for match in re.finditer(r"[*∗]\s*.{0,350}", text or "")]
        if not snippets and text:
            snippets = [text]
        positive = any(
            (
                re.search(
                    r"\b(corresponding author|correspondence|"
                    r"to whom correspondence should be addressed)\b",
                    snippet,
                    re.I,
                )
                or (
                    re.search(r"\be-?mail\s*:", snippet, re.I)
                    or re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", snippet, re.I)
                )
            )
            for snippet in snippets
        )
        negative = any(
            re.search(
                r"\b(contributed equally|equal contribution|co-?first|joint first|"
                r"present address|deceased)\b",
                snippet,
                re.I,
            )
            for snippet in snippets
        )
        return positive, negative

    def mark_visible_byline_starred_corresponding(self, authors):
        """Use visible byline stars as a conservative generic CA fallback.

        This runs only after higher-confidence generic rules. It trusts a star
        only when it is attached to a parsed author in a compact byline-like
        node, and blocks common non-CA star notes such as equal contribution.
        """
        if not authors or any(author.get("is_corresponding") is True for author in authors):
            return authors

        starred_keys = set()
        has_positive_note = False
        holding = _tags_holding(self._strings(), _STAR)
        self._text_cache = {}  # (the loop only reads the page)
        self._long_cache = {}
        try:
            for tag in self._candidates(holding, _has_star):
                if id(tag) not in holding:
                    attrs = tag.attrs
                    if not attrs:
                        continue  # no star in its text (see _tags_holding)
                    for attr in _NODE_TEXT_ATTRS:
                        value = attrs.get(attr)
                        if value and _has_star(str(value)):
                            break
                    else:
                        continue  # no star in its text (see _tags_holding)
                if tag.name in {"script", "style", "meta", "head", "title", "html", "body"}:
                    continue
                if self._is_long(tag):
                    continue  # (passed over below in any case)
                if any(parent.name in {"nav", "footer"} for parent in tag.parents):
                    continue
                text = self._node_text(tag)
                if not self._has_star_marker(text):
                    continue
                if len(text) > 1200:
                    continue
                if not self._is_likely_byline_node(tag, text, authors):
                    continue
                if self._has_nested_byline_star_candidate(tag, authors):
                    continue

                note_text = self._nearby_star_note_text(tag)
                positive_note, negative_note = self._star_note_polarity(note_text)
                if negative_note and not positive_note:
                    continue
                has_positive_note = has_positive_note or positive_note

                lowered = _caseless_lower(text or "")
                for author in authors:
                    if self._author_has_attached_star(text, author.get("name"), lowered):
                        key = self._person_key(author.get("name"))
                        if key:
                            starred_keys.add(key)
        finally:
            self._text_cache = None
            self._long_cache = None

        if not starred_keys:
            return authors
        if not has_positive_note:
            starred_fraction = len(starred_keys) / max(len(authors), 1)
            if len(authors) > 1 and len(starred_keys) > 1 and starred_fraction >= 0.5:
                return authors

        for author in authors:
            key = self._person_key(author.get("name"))
            if key in starred_keys:
                author["is_corresponding"] = True
            elif author.get("is_corresponding") is None:
                author["is_corresponding"] = False
        return authors

    def parse_structured_abstract_section(self):
        """Recover generic Atypon/TechRxiv-style visible abstract sections.

        Some generic pages expose only truncated dc.Description metadata but
        have a full semantic abstract in ``section#abstract``. Keep this narrow
        to avoid treating article navigation as an abstract.
        """
        section = (
            _sx.select_one(self.soup, 'section#abstract[role="doc-abstract"]')
            or _sx.select_one(self.soup, 'section#abstract[property="abstract"]')
            or _sx.select_one(self.soup, 'section[property="abstract"][typeof="Text"]')
        )
        if not section:
            return None

        section_soup = BeautifulSoup(str(section), "lxml")
        for heading in _sx.find_all(section_soup, re.compile(r"^h[1-6]$")):
            if heading.get_text(" ", strip=True).lower() == "abstract":
                heading.decompose()

        text = re.sub(r"\s+", " ", section_soup.get_text(" ", strip=True)).strip()
        if len(text) <= 200:
            return None
        return text

    test_cases = [
        {
            "doi": "10.1158/1538-7445.sabcs18-4608",
            "result": {
                "authors": [
                    {
                        "name": "Shanshan Deng",
                        "affiliations": [
                            "University of Tennessee Health Science Center, Memphis, TN."
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Hao Chen",
                        "affiliations": [
                            "University of Tennessee Health Science Center, Memphis, TN."
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Raisa Krutilina",
                        "affiliations": [
                            "University of Tennessee Health Science Center, Memphis, TN."
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Najah G. Albadari",
                        "affiliations": [
                            "University of Tennessee Health Science Center, Memphis, TN."
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Tiffany N. Seagroves",
                        "affiliations": [
                            "University of Tennessee Health Science Center, Memphis, TN."
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Duane D. Miller",
                        "affiliations": [
                            "University of Tennessee Health Science Center, Memphis, TN."
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Wei Li",
                        "affiliations": [
                            "University of Tennessee Health Science Center, Memphis, TN."
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "<p>Triple-negative breast cancer (TNBC) cases account for about 15% of all breast cancers in the United States and have poorer overall prognosis relative to other molecular subtypes, partially due to the rapid development of drug resistance to chemotherapies and the increased risk of visceral metastasis. One of the standard treatment regimens for TNBC is the use of a taxane-based chemotherapy, such as paclitaxel, which stabilizes microtubules. However, drug resistance and neurotoxicities often limit the clinical efficacy of taxanes. Therefore, there are continuous needs to develop more effective therapies that could overcome resistance to taxanes. In this study, a novel series of structurally related pyridine analogs based on our previously reported lead compound ABI-274, was designed and synthesized to identify a molecule with improved antiproliferative potency. Most of these pyridine compounds exhibited potent cytotoxicity when tested in a panel of melanoma and breast cancer cell lines, with IC<sub>50</sub> values in the low nanomolar range. Among them, CH-II-77 is the most potent compound with an IC<sub>50</sub> value of 1\u22123 nM against these cancer cell lines, including paclitaxel-resistant sublines. The high-resolution X-ray crystal structure of CH-II-77 in complex with tubulin protein confirmed its direct binding to the colchicine-binding site. It strongly induced apoptosis and produced G2/M phase cell cycle arrest in TNBC cells in a dose-dependent manner <i>in vitro</i>. <i>In vivo</i>, CH-II-77 inhibited tumor growth in A375 melanoma xenografts and MDA-MB-231 TNBC xenografts in a dose-dependent manner. CH-II-77 was able to induce tumor necrosis and apoptosis <i>in vivo</i>. Collectively, these studies strongly suggest that CH-II-77 is a potent inhibitor of the growth of TNBC <i>in vitro</i> and <i>in vivo</i>. Thus, CH-II-77 and optimization of this analog are promising new generation of tubulin inhibitors for the treatment of TNBC and other types of cancers where tubulin inhibitors are currently being used clinically.</p><p><b>Citation Format:</b> Shanshan Deng, Hao Chen, Raisa Krutilina, Najah G. Albadari, Tiffany N. Seagroves, Duane D. Miller, Wei Li. Colchicine binding site agents as potent tubulin inhibitors suppressing triple negative breast cancer [abstract]. In: Proceedings of the American Association for Cancer Research Annual Meeting 2019; 2019 Mar 29-Apr 3; Atlanta, GA. Philadelphia (PA): AACR; Cancer Res 2019;79(13 Suppl):Abstract nr 4608.</p>",
            },
        },
    ]
