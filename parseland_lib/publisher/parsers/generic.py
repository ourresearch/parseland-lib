import functools
import re

from bs4 import BeautifulSoup
from bs4.element import CData, NavigableString, Tag

from parseland_lib.fast_soup import IndexedSoup
from parseland_lib.publisher.parsers.parser import PublisherParser


# how a byline's legend opens after its star: "* Corresponding author", "* E-mail: ...", "* To whom correspondence ..."
_LEGEND_OPENER = re.compile(
    r"\s*(?:corresponding|correspondence|authors?\s+for\s+correspondence|to\s+whom|"
    r"address\s+(?:all\s+)?correspondence|e-?mail|contact)\b", re.I)

_WHITESPACE_RE = re.compile(r"\s+")
_ALNUM_STRIP_RE = re.compile(r"[^a-z0-9]+")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
_CORR_MARKER_RE = re.compile(
    r"\b(corresponding author|correspondence to|author for correspondence|"
    r"corresponding e-?mail|corresponding email)\b",
    re.I,
)
_BYLINE_ATTR_RE = re.compile(r"\b(author|authors|byline|by-line|contrib|contributor|creator)\b")
_STAR_RE = re.compile(r"[*∗]")
_STAR_SNIPPET_RE = re.compile(r"[*∗]\s*.{0,350}")
_STAR_POS_CORR_RE = re.compile(
    r"\b(corresponding author|correspondence|"
    r"to whom correspondence should be addressed)\b",
    re.I,
)
_STAR_POS_EMAIL_LABEL_RE = re.compile(r"\be-?mail\s*:", re.I)
_STAR_NEG_RE = re.compile(
    r"\b(contributed equally|equal contribution|co-?first|joint first|"
    r"present address|deceased)\b",
    re.I,
)
_HEADING_TAG_RE = re.compile(r"^h[1-6]$")
_STAR_SKIP_TAGS = frozenset({"script", "style", "meta", "head", "title", "html", "body"})
_NESTED_STAR_SKIP_TAGS = frozenset({"script", "style", "meta", "head", "title"})
_NODE_TEXT_ATTRS = ("title", "aria-label", "data-authorindex")
_NODE_ATTR_TEXT_ATTRS = ("class", "id", "role", "property", "name", "title", "aria-label")


_TOO_LONG = object()


def _node_text_capped(node, limit=1200):
    """Exact `_node_text(node)` when descendant text length <= `limit`, else `_TOO_LONG`."""
    if not node:
        return ""
    nd = node.__dict__
    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
        cel = nd["_c_el"]
        if cel is not None:
            from parseland_lib.c_soup import _STRING_CONTAINER_NAMES
            sc_names = _STRING_CONTAINER_NAMES
            _str = str
            chunks = []
            append = chunks.append
            total = 0

            def _walk_c(el):
                nonlocal total
                t = el.text
                if t and t != "\n" and t != " ":
                    parts = t.split()
                    if parts:
                        s = parts[0] if len(parts) == 1 else " ".join(parts)
                        total += len(s) + (1 if chunks else 0)
                        if total > limit:
                            return False
                        append(s)
                for ch in el:
                    ct = ch.tag
                    if type(ct) is _str and ct not in sc_names:
                        if not _walk_c(ch):
                            return False
                    tl = ch.tail
                    if tl and tl != "\n" and tl != " ":
                        parts = tl.split()
                        if parts:
                            s = parts[0] if len(parts) == 1 else " ".join(parts)
                            total += len(s) + (1 if chunks else 0)
                            if total > limit:
                                return False
                            append(s)
                return True

            if cel.tag not in sc_names:
                if not _walk_c(cel):
                    return _TOO_LONG
            if cel.attrib:
                for attr in _NODE_TEXT_ATTRS:
                    val = cel.get(attr)
                    if val:
                        parts = val.split()
                        if parts:
                            chunks.append(" ".join(parts))
            return " ".join(chunks)
    contents = node._ch
    if contents is None:
        contents = node.__dict__.get("contents")
    chunks = []
    total = 0
    if contents:
        _Tag = Tag
        _NavStr = NavigableString
        _CData = CData
        _str = str
        append = chunks.append
        stack = list(reversed(contents))
        pop = stack.pop
        extend = stack.extend
        while stack:
            el = pop()
            te = type(el)
            if te is _str or te is _NavStr or te is _CData:
                if el == "\n" or el == " " or not el or el.isspace():
                    continue
                parts = el.split()
                if parts:
                    s = parts[0] if len(parts) == 1 else " ".join(parts)
                    total += len(s) + (1 if chunks else 0)
                    if total > limit:
                        return _TOO_LONG
                    append(s)
            elif te is _Tag:
                sub = el._ch
                if sub is None:
                    sub = el.contents
                if sub:
                    if len(sub) == 1:
                        stack.append(sub[0])
                    else:
                        extend(reversed(sub))
            elif isinstance(el, _Tag):
                sub = el._ch
                if sub is None:
                    sub = el.contents
                if sub:
                    extend(reversed(sub))
    attrs = node.attrs
    if attrs:
        for attr in _NODE_TEXT_ATTRS:
            val = attrs.get(attr)
            if val:
                parts = str(val).split()
                if parts:
                    chunks.append(" ".join(parts))
    return " ".join(chunks)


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
            is_indexed = type(self.soup) is IndexedSoup
            if is_indexed:
                cached = self.soup._cache.get("_generic_parse")
                if cached is not None:
                    self._parse_result = {
                        "authors": [
                            {
                                "name": a["name"],
                                "affiliations": list(a["affiliations"]),
                                "is_corresponding": a["is_corresponding"],
                            }
                            for a in cached["authors"]
                        ],
                        "abstract": cached["abstract"],
                    }
                    return self._parse_result
            authors = self.parse_author_meta_tags()
            authors = self.mark_preprints_starred_corresponding(authors)
            authors = self.mark_explicit_correspondence_block(authors)
            authors = self.mark_visible_byline_starred_corresponding(authors)
            self._parse_result = {
                "authors": authors,
                "abstract": (
                    self.parse_abstract_meta_tags(include_seo_tags=False)
                    or self.parse_structured_abstract_section()
                    or self.parse_printed_seo_description()
                ),
            }
            if is_indexed:
                self.soup._cache["_generic_parse"] = {
                    "authors": [
                        {
                            "name": a["name"],
                            "affiliations": list(a["affiliations"]),
                            "is_corresponding": a["is_corresponding"],
                        }
                        for a in authors
                    ],
                    "abstract": self._parse_result["abstract"],
                }

        return self._parse_result

    @staticmethod
    @functools.lru_cache(maxsize=4096)
    def _person_key(name):
        return _ALNUM_STRIP_RE.sub("", (name or "").lower())

    def mark_preprints_starred_corresponding(self, authors):
        """Use Preprints.org's visible byline star when citation metadata omits CA.

        Preprints.org exposes authors in citation meta tags but keeps the
        corresponding marker only in ``div.manuscript-authors`` as a ``*`` sup.
        Keep this domain-specific so generic citation metadata pages elsewhere
        do not inherit star semantics from unrelated footnote markers.
        """
        if not authors or not self.domain_in_meta_og_url("preprints.org"):
            return authors
        byline = self.soup.select_one("div.manuscript-authors")
        if not byline:
            return authors

        starred_keys = set()
        for sup in byline.find_all("sup"):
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

    @staticmethod
    def _node_text(node):
        if not node:
            return ""
        parts = []
        text = node.get_text(" ", strip=True)
        if text:
            parts.append(text)
        attrs = node.attrs
        if attrs:
            for attr in _NODE_TEXT_ATTRS:
                value = attrs.get(attr)
                if value:
                    parts.append(str(value))
        return _WHITESPACE_RE.sub(" ", " ".join(parts)).strip()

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
        parts = [_ALNUM_STRIP_RE.sub("", part.lower()) for part in (first, rest)]
        parts = [part for part in parts if part]
        return frozenset(("".join(parts), "".join(reversed(parts)))) if parts else frozenset()

    @classmethod
    def _text_has_person(cls, text, name):
        compact = _ALNUM_STRIP_RE.sub("", (text or "").lower())
        return any(key and key in compact for key in cls._person_keys(name))

    @staticmethod
    def _has_email_signal(text, node):
        if _EMAIL_RE.search(text or ""):
            return True
        return bool(node and node.select_one('a[href^="mailto:"]:not([href^="mailto:?"])'))

    @staticmethod
    def _has_correspondence_marker(text, node):
        if node:
            cls_val = node.attrs.get("class")
            if cls_val:
                if isinstance(cls_val, list):
                    for c in cls_val:
                        if "corresponding-author" in str(c).lower():
                            return True
                elif "corresponding-author" in str(cls_val).lower():
                    return True
        if text and ("c" in text or "C" in text):
            return bool(_CORR_MARKER_RE.search(text))
        return False

    def _small_explicit_correspondence_block(self, marker_node, authors, author_key_pairs=None, text_cache=None):
        if author_key_pairs is None:
            author_key_pairs = [(author, self._person_keys(author.get("name"))) for author in authors]
        node = marker_node
        for _ in range(7):
            if node is None:
                break
            if text_cache is not None:
                nid = id(node)
                text = text_cache.get(nid)
                if text is None:
                    text = _node_text_capped(node, 1200)
                    text_cache[nid] = text
            else:
                text = _node_text_capped(node, 1200)
            if text is _TOO_LONG:
                break
            if not self._has_correspondence_marker(text, node):
                node = node.parent
                continue
            if len(text) > 1200:
                node = node.parent
                continue
            compact = _ALNUM_STRIP_RE.sub("", text.lower())
            matched = [
                author for author, keys in author_key_pairs
                if any(key and key in compact for key in keys)
            ]
            if len(matched) == 1:
                return node, matched
            if len(authors) == 1 and self._has_email_signal(text, node):
                return node, authors
            node = node.parent
        return None, []

    def _correspondence_seed_tags(self):
        """All Tags that directly own a 'correspond' text node, a 'corresponding-author' class,
        or a 'correspond' title/aria-label/data-authorindex attribute."""
        soup = self.soup
        if type(soup) is IndexedSoup:
            idx = soup._get_index()
            seeds = {id(t): t for t in idx.corr_string_parents}
            if idx.by_class and "corresponding-author" in idx.class_names_lower:
                by_class = idx.by_class
                for ck in by_class:
                    if "corresponding-author" in ck.lower():
                        for t in by_class[ck]:
                            seeds[id(t)] = t
            if hasattr(idx, "_get_c_by_attr"):
                pa = idx._c_present_attrs
                wrap = soup._wrap_c
                for attr in _NODE_TEXT_ATTRS:
                    if pa is not None and attr not in pa:
                        continue
                    for cel in idx._get_c_by_attr(attr):
                        val = cel.get(attr)
                        if val and "correspond" in val.lower():
                            t = wrap(cel)
                            seeds[id(t)] = t
            elif idx._by_attr is not None:
                by_attr = idx._by_attr
                for attr in _NODE_TEXT_ATTRS:
                    tags = by_attr.get(attr)
                    if tags:
                        for tag in tags:
                            val = tag.attrs.get(attr)
                            if val and "correspond" in str(val).lower():
                                seeds[id(tag)] = tag
            else:
                for pk, tags in idx.by_attr_val.items():
                    if pk[0] == "title" and "correspond" in pk[1].lower():
                        for tag in tags:
                            seeds[id(tag)] = tag
                scan_attrs = []
                if soup.raw_might_contain_ci(b"aria-label"):
                    scan_attrs.append("aria-label")
                if soup.raw_might_contain_ci(b"data-authorindex"):
                    scan_attrs.append("data-authorindex")
                if scan_attrs:
                    for tag in idx.all_tags:
                        attrs = tag.attrs
                        if attrs:
                            for attr in scan_attrs:
                                val = attrs.get(attr)
                                if val and "correspond" in str(val).lower():
                                    seeds[id(tag)] = tag
                                    break
            return list(seeds.values())

        seeds = {}
        for el in soup.descendants:
            et = type(el)
            if et is NavigableString or et is CData:
                if ("c" in el or "C" in el) and "correspond" in el.lower():
                    if el.parent is not None:
                        seeds[id(el.parent)] = el.parent
            elif et is Tag or isinstance(el, Tag):
                attrs = el.attrs
                if attrs:
                    cls_val = attrs.get("class")
                    if cls_val:
                        if isinstance(cls_val, list):
                            if any("corresponding-author" in str(c).lower() for c in cls_val):
                                seeds[id(el)] = el
                                continue
                        elif "corresponding-author" in str(cls_val).lower():
                            seeds[id(el)] = el
                            continue
                    for attr in _NODE_TEXT_ATTRS:
                        val = attrs.get(attr)
                        if val and "correspond" in str(val).lower():
                            seeds[id(el)] = el
                            break
        return list(seeds.values())

    def mark_explicit_correspondence_block(self, authors):
        """Mark CAs only when a compact author block explicitly says so.

        Generic pages contain many courtesy mailto links and support/contact
        addresses, so this intentionally ignores email-only signals. The block
        must contain an explicit correspondence marker and exactly one parsed
        author name, or be a one-author page with an explicit marker plus email.
        """
        if not authors:
            return authors

        seeds = self._correspondence_seed_tags()
        if not seeds:
            return authors

        # Every Tag whose _node_text matches _has_correspondence_marker and can reach a <=1200
        # block must be a seed tag or an ancestor of one with descendant text length <= 1200.
        soup = self.soup
        text_cache = {}
        candidates = []
        visited = set()

        for seed in seeds:
            cur = seed
            while cur is not None and cur is not soup:
                cid = id(cur)
                if cid in visited:
                    break
                visited.add(cid)
                text = text_cache.get(cid)
                if text is None:
                    text = _node_text_capped(cur, 1200)
                    text_cache[cid] = text
                if text is _TOO_LONG:
                    break
                candidates.append(cur)
                cur = cur.parent

        if not candidates:
            return authors

        author_key_pairs = [(author, self._person_keys(author.get("name"))) for author in authors]
        matched_keys = set()
        for tag in candidates:
            text = text_cache[id(tag)]
            if not self._has_correspondence_marker(text, tag):
                continue
            _, matched = self._small_explicit_correspondence_block(
                tag, authors, author_key_pairs=author_key_pairs, text_cache=text_cache
            )
            for author in matched:
                key = self._person_key(author.get("name"))
                if key:
                    matched_keys.add(key)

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
        attrs = node.attrs
        if attrs:
            for attr in _NODE_ATTR_TEXT_ATTRS:
                value = attrs.get(attr)
                if isinstance(value, list):
                    parts.extend(str(item) for item in value)
                elif value:
                    parts.append(str(value))
        return " ".join(parts).lower()

    @classmethod
    def _is_likely_byline_node(cls, node, text, authors, author_keys_list=None):
        attr_text = cls._node_attr_text(node)
        if attr_text and _BYLINE_ATTR_RE.search(attr_text):
            return True
        if len(authors) == 1:
            if len(text) > 500:
                return False
        else:
            if len(text) > 700:
                return False
        compact = _ALNUM_STRIP_RE.sub("", (text or "").lower())
        if author_keys_list is None:
            author_keys_list = [cls._person_keys(author.get("name")) for author in authors]
        matched_count = sum(
            1 for keys in author_keys_list
            if any(key and key in compact for key in keys)
        )
        if len(authors) == 1:
            return matched_count == 1
        return matched_count >= 2

    @staticmethod
    def _has_star_marker(text):
        return "*" in (text or "") or "∗" in (text or "")

    _ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
    _PRE_STAR_WORD_RE = re.compile(r"([A-Za-z0-9]+)(?=(?![A-Za-z0-9])\s*(?:[\d,\s†‡§#]+)?[*∗])")

    @staticmethod
    @functools.lru_cache(maxsize=2048)
    def _author_lower_tokens(name):
        return tuple(t.lower() for t in GenericPublisherParser._ASCII_TOKEN_RE.findall(name or ""))

    @staticmethod
    @functools.lru_cache(maxsize=2048)
    def _author_star_patterns(name):
        tokens = GenericPublisherParser._ASCII_TOKEN_RE.findall(name or "")
        if not tokens:
            return ()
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
        return tuple(patterns)

    @classmethod
    def _author_has_attached_star(cls, text, name, pre_star_words=None, text_lower=None):
        if not text or ("*" not in text and "∗" not in text):
            return False
        lower_tokens = cls._author_lower_tokens(name)
        if not lower_tokens:
            return False
        if "\u017f" not in text:
            if pre_star_words is not None:
                if lower_tokens[-1] not in pre_star_words and lower_tokens[0] not in pre_star_words:
                    return False
            tl = text_lower if text_lower is not None else text.lower()
            for tok in lower_tokens:
                if tok not in tl:
                    return False
        for pattern in cls._author_star_patterns(name):
            for match in pattern.finditer(text):
                star = match.end() - 1
                # A star that opens the legend ("* Corresponding author for this work") is the legend's own key,
                # not a mark on the name printed before it: Elsevier Pure portals print the legend right after
                # the last author, who was marked along with the starred one (#2239). Only when an earlier star
                # is there for the legend to explain: a lone star between a name and the label is that name's.
                if _LEGEND_OPENER.match(text, star + 1) and _STAR_RE.search(text[:star]):
                    continue
                return True
        return False

    def _has_nested_byline_star_candidate(self, node, authors):
        for child in node.find_all(True):
            if child.name in _NESTED_STAR_SKIP_TAGS:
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

    def _nearby_star_note_text(self, node, text_cache=None):
        nid = id(node)
        if text_cache is not None and nid in text_cache:
            first = text_cache[nid]
        else:
            first = self._node_text(node)
        pieces = [first]
        sib = node.next_sibling
        count = 0
        while sib is not None and count < 4:
            count += 1
            if hasattr(sib, "get_text"):
                text = sib.get_text(" ", strip=True)
            else:
                text = str(sib).strip()
            if text:
                pieces.append(text)
            if len(" ".join(pieces)) > 1200:
                break
            sib = sib.next_sibling
        parent = getattr(node, "parent", None)
        if parent:
            pid = id(parent)
            if text_cache is not None and pid in text_cache:
                parent_text = text_cache[pid]
            else:
                parent_text = _node_text_capped(parent, 1200)
                if text_cache is not None:
                    text_cache[pid] = parent_text
            if parent_text is not _TOO_LONG and parent_text and len(parent_text) <= 1200:
                pieces.append(parent_text)
        return _WHITESPACE_RE.sub(" ", " ".join(pieces)).strip()

    @staticmethod
    def _star_note_polarity(text):
        snippets = [match.group(0) for match in _STAR_SNIPPET_RE.finditer(text or "")]
        if not snippets and text:
            snippets = [text]
        positive = any(
            (
                _STAR_POS_CORR_RE.search(snippet)
                or _STAR_POS_EMAIL_LABEL_RE.search(snippet)
                or _EMAIL_RE.search(snippet)
            )
            for snippet in snippets
        )
        negative = any(_STAR_NEG_RE.search(snippet) for snippet in snippets)
        return positive, negative

    def _star_seed_tags(self):
        soup = self.soup
        if type(soup) is IndexedSoup:
            idx = soup._get_index()
            seeds = {id(t): t for t in idx.star_string_parents}
            if hasattr(idx, "_get_c_by_attr"):
                pa = idx._c_present_attrs
                wrap = soup._wrap_c
                for attr in _NODE_TEXT_ATTRS:
                    if pa is not None and attr not in pa:
                        continue
                    for cel in idx._get_c_by_attr(attr):
                        val = cel.get(attr)
                        if val and ("*" in val or "∗" in val):
                            t = wrap(cel)
                            seeds[id(t)] = t
            elif idx._by_attr is not None:
                by_attr = idx._by_attr
                for attr in _NODE_TEXT_ATTRS:
                    tags = by_attr.get(attr)
                    if tags:
                        for tag in tags:
                            val = tag.attrs.get(attr)
                            if val:
                                sv = str(val)
                                if "*" in sv or "∗" in sv:
                                    seeds[id(tag)] = tag
            else:
                for pk, tags in idx.by_attr_val.items():
                    if pk[0] == "title" and ("*" in pk[1] or "∗" in pk[1]):
                        for tag in tags:
                            seeds[id(tag)] = tag
                scan_attrs = []
                if soup.raw_might_contain_ci(b"aria-label"):
                    scan_attrs.append("aria-label")
                if soup.raw_might_contain_ci(b"data-authorindex"):
                    scan_attrs.append("data-authorindex")
                if scan_attrs:
                    for tag in idx.all_tags:
                        attrs = tag.attrs
                        if attrs:
                            for attr in scan_attrs:
                                val = attrs.get(attr)
                                if val:
                                    sv = str(val)
                                    if "*" in sv or "∗" in sv:
                                        seeds[id(tag)] = tag
                                        break
            return list(seeds.values())

        seeds = {}
        for el in soup.descendants:
            et = type(el)
            if et is NavigableString or et is CData:
                if "*" in el or "∗" in el:
                    if el.parent is not None:
                        seeds[id(el.parent)] = el.parent
            elif et is Tag or isinstance(el, Tag):
                attrs = el.attrs
                if attrs:
                    for attr in _NODE_TEXT_ATTRS:
                        val = attrs.get(attr)
                        if val:
                            sv = str(val)
                            if "*" in sv or "∗" in sv:
                                seeds[id(el)] = el
                                break
        return list(seeds.values())

    def mark_visible_byline_starred_corresponding(self, authors):
        """Use visible byline stars as a conservative generic CA fallback.

        This runs only after higher-confidence generic rules. It trusts a star
        only when it is attached to a parsed author in a compact byline-like
        node, and blocks common non-CA star notes such as equal contribution.
        """
        if not authors or any(author.get("is_corresponding") is True for author in authors):
            return authors

        seeds = self._star_seed_tags()
        if not seeds:
            return authors

        soup = self.soup
        text_cache = {}
        all_small_star_tags = []
        visited = set()

        for seed in seeds:
            cur = seed
            while cur is not None and cur is not soup:
                cname = cur.name
                if cname in ("body", "html", "head"):
                    break
                cid = id(cur)
                if cid in visited:
                    break
                visited.add(cid)
                if cname in _NESTED_STAR_SKIP_TAGS:
                    cur = cur.parent
                    continue
                text = _node_text_capped(cur, 1200)
                text_cache[cid] = text
                if text is _TOO_LONG:
                    break
                if len(text) <= 1200 and ("*" in text or "∗" in text):
                    all_small_star_tags.append(cur)
                cur = cur.parent

        if not all_small_star_tags:
            return authors

        author_keys_list = [self._person_keys(author.get("name")) for author in authors]

        # Classify every small star tag (not in _NESTED_STAR_SKIP_TAGS) as likely-byline or not.
        # This simultaneously answers _has_nested_byline_star_candidate in O(1)!
        likely_nested_ids = set()
        outer_candidates = []
        for tag in all_small_star_tags:
            tname = tag.name
            if tname in _NESTED_STAR_SKIP_TAGS:
                continue
            text = text_cache[id(tag)]
            if not text:
                continue
            if not self._is_likely_byline_node(tag, text, authors, author_keys_list=author_keys_list):
                continue
            likely_nested_ids.add(id(tag))
            if tname in _STAR_SKIP_TAGS:
                continue
            # Check no nav/footer ancestor.
            in_nf = False
            p = tag.parent
            while p is not None:
                if p.name in ("nav", "footer"):
                    in_nf = True
                    break
                p = p.parent
            if not in_nf:
                outer_candidates.append(tag)

        if not outer_candidates:
            return authors

        # Mark any tag that has a strict descendant in likely_nested_ids.
        has_nested = set()
        if len(likely_nested_ids) > 1:
            outer_id_set = {id(t) for t in outer_candidates}
            for tag in all_small_star_tags:
                if id(tag) in likely_nested_ids:
                    p = tag.parent
                    while p is not None:
                        pid = id(p)
                        if pid in outer_id_set:
                            has_nested.add(pid)
                        p = p.parent

        starred_keys = set()
        has_positive_note = False
        for tag in outer_candidates:
            if id(tag) in has_nested:
                continue
            text = text_cache[id(tag)]
            note_text = self._nearby_star_note_text(tag, text_cache=text_cache)
            positive_note, negative_note = self._star_note_polarity(note_text)
            if negative_note and not positive_note:
                continue
            has_positive_note = has_positive_note or positive_note

            pre_star_words = (
                {m.group(1).lower() for m in self._PRE_STAR_WORD_RE.finditer(text)}
                if "\u017f" not in text else None
            )
            text_lower = text.lower() if "\u017f" not in text else None
            for author in authors:
                if self._author_has_attached_star(
                    text, author.get("name"), pre_star_words=pre_star_words, text_lower=text_lower
                ):
                    key = self._person_key(author.get("name"))
                    if key:
                        starred_keys.add(key)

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
            self.soup.select_one('section#abstract[role="doc-abstract"]')
            or self.soup.select_one('section#abstract[property="abstract"]')
            or self.soup.select_one('section[property="abstract"][typeof="Text"]')
        )
        if not section:
            return None

        section_soup = BeautifulSoup(str(section), "lxml")
        for heading in section_soup.find_all(_HEADING_TAG_RE):
            if heading.get_text(" ", strip=True).lower() == "abstract":
                heading.decompose()

        text = _WHITESPACE_RE.sub(" ", section_soup.get_text(" ", strip=True)).strip()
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
