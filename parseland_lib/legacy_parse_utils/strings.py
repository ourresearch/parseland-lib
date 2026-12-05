from parseland_lib import soup_index as _sx
import re

import bs4
from bs4 import UnicodeDammit
from lxml import html, etree
from unidecode import unidecode



def clean_html(raw_html):
    cleanr = re.compile('<\w+.*?>')
    cleantext = re.sub(cleanr, '', raw_html)
    return cleantext

def cleanup_soup(soup):
    from parseland_lib.publisher.parsers.wiley import Wiley
    try:
        [script.extract() for script in soup('script')]
        [div.extract() for div in
         _sx.find_all(soup, "div", {'class': 'table-of-content'})]
        [div.extract() for div in
         _sx.find_all(soup, "li", {'class': 'linked-article__item'})]

        if Wiley(soup).is_publisher_specific_parser():
            [div.extract() for div in
             _sx.find_all(soup, 'div', {'class': 'hubpage-menu'})]

        if _sx.find(soup, 'meta', {'property': 'og:site_name', 'content': lambda
                x: 'Oncology Nursing Society' in x}):
            [div.extract() for div in
             _sx.find_all(soup, 'div', {'class': 'view-issue-articles'})]
    except Exception as e:
        pass
    return soup

_REMOVED_MARK = "\ue000parseland-removed-"
_REMOVED_MARK_RE = re.compile("\ue000parseland-removed-(\\d+)\ue001")


def printed_cleanup_soup(soup):
    """cleanup_soup(soup), with str(soup) from before it and str(soup) from after it, printed together in one pass.

    Each element cleanup_soup extracts is replaced by a marker string while the document is printed, and its own
    printing goes where its marker went in the page from before (an element prints the same on its own as in its
    document). When the page's own text holds a marker's opening, the two pages are printed the plain way."""
    from parseland_lib.publisher.parsers.wiley import Wiley
    removed = []
    printed = []

    def remove(element):
        marker = bs4.NavigableString(f"{_REMOVED_MARK}{len(removed)}\ue001")
        # (printed while still in the page: an element prints the same there as on its own, and nothing inside
        # it is removed after it)
        printed.append(_sx.markup(element))
        element.replace_with(marker)
        removed.append((marker, element))

    try:
        [remove(script) for script in _sx.find_all(soup, 'script')]
        [remove(div) for div in
         _sx.find_all(soup, "div", {'class': 'table-of-content'})]
        [remove(div) for div in
         _sx.find_all(soup, "li", {'class': 'linked-article__item'})]

        if Wiley(soup).is_publisher_specific_parser():
            [remove(div) for div in
             _sx.find_all(soup, 'div', {'class': 'hubpage-menu'})]

        if _sx.find(soup, 'meta', {'property': 'og:site_name', 'content': lambda
                x: 'Oncology Nursing Society' in x}):
            [remove(div) for div in
             _sx.find_all(soup, 'div', {'class': 'view-issue-articles'})]
    except Exception as e:
        pass
    if not removed:
        page = _sx.markup(soup)
        return soup, page, page
    marked = _sx.markup(soup)
    if marked.count(_REMOVED_MARK) + sum(text.count(_REMOVED_MARK) for text in printed) != len(removed):
        # (each marker is printed once, in the page or in the element it was put in)
        for marker, element in reversed(removed):
            marker.replace_with(element)
        before = str(soup)
        cleanup_soup(soup)
        return soup, before, str(soup)
    for marker, _ in removed:
        marker.extract()

    def expand(text):
        return _REMOVED_MARK_RE.sub(lambda found: expand(printed[int(found.group(1))]), text)

    return soup, expand(marked), _REMOVED_MARK_RE.sub("", marked)


def remove_punctuation(input_string):
    # from http://stackoverflow.com/questions/265960/best-way-to-strip-punctuation-from-a-string-in-python
    no_punc = input_string
    if input_string:
        no_punc = "".join(
            e for e in input_string if (e.isalnum() or e.isspace()))
    return no_punc

def normalize(text):
    if isinstance(text, bytes):
        text = str(text, 'ascii')
    response = text.lower()
    response = unidecode(response)
    response = clean_html(response)  # has to be before remove_punctuation
    response = remove_punctuation(response)
    response = re.sub(r"\b(a|an|the)\b", "", response)
    response = re.sub(r"\b(and)\b", "", response)
    response = re.sub(r"\s+", "", response)
    return response

def normalized_strings_equal(str1, str2):
    if str1 and str2:
        return normalize(str1) == normalize(str2)
    return False


def strip_jsessionid_from_url(url):
    url = re.sub(r";jsessionid=\w+", "", url)
    return url

def decode_escaped_href(href):
    if re.search(r'\\u[0-9a-fA-F]{4}', href):
        try:
            return href.encode().decode('unicode-escape')
        except UnicodeDecodeError:
            pass

    return href

def get_tree(page):
    return get_tree_and_source(page)[0]


_SHARED_TREE = _sx.page_cache([])  # [page, (tree, source)]: the last page str read by shared_tree_and_source(), not since taken


def shared_tree_and_source(page):
    """get_tree_and_source(page) for a reader that changes nothing in the tree: a str page read again (the same
    object) gets the same tree."""
    if _SHARED_TREE and _SHARED_TREE[0] is page:
        return _SHARED_TREE[1]
    found = get_tree_and_source(page)
    if isinstance(page, str):
        _SHARED_TREE[:] = [page, found]
    return found


def shared_tree_ready(page):
    """Whether shared_tree_and_source(page) has the tree read already."""
    return bool(_SHARED_TREE) and _SHARED_TREE[0] is page


def lend_tree_and_source(page, found):
    """Give the readers after it the tree a reader read with get_tree_and_source(page) and left as it was read."""
    if isinstance(page, str):
        _SHARED_TREE[:] = [page, found]


def own_tree_and_source(page):
    """get_tree_and_source(page) for a reader that changes the tree: the shared one, taken from the readers after
    it, when it is this page's."""
    if _SHARED_TREE and _SHARED_TREE[0] is page:
        found = _SHARED_TREE[1]
        _SHARED_TREE.clear()
        return found
    return get_tree_and_source(page)


_ENCODED = _sx.page_cache([])  # [page, page.encode('utf-8')]: the last page str remember_encoding() was given


def remember_encoding(page, encoded):
    """Keep page.encode('utf-8') (`encoded`) for get_tree_and_source(page)."""
    _ENCODED[:] = [page, encoded]


def get_tree_and_source(page):
    """get_tree(page), and the text lxml read it from when that text is a faithful source for literal_in_source():
    (tree, text) or (tree, None)."""
    if page is None:
        return None, None

    if isinstance(page, bs4.BeautifulSoup):
        page = str(page)
    elif not isinstance(page, str):
        # handle any other non-string types
        try:
            page = str(page)
        except UnicodeDecodeError:
            # Handle the case where page cannot be converted to string
            return None, None

    prepared = _PREPARED[1] if _PREPARED and _PREPARED[0] is page else None
    if prepared is not None:
        page, encoding = prepared
    else:
        encoded = _ENCODED[1] if _ENCODED and _ENCODED[0] is page else None
        if encoded is None:
            page = page.replace("&nbsp;",
                                " ")  # otherwise starts-with for lxml doesn't work
    try:
        if prepared is not None:
            pass
        elif encoded is None:
            page = page.encode('utf-8')  # this is a waste, take page as bytes later
        else:  # (the same bytes: "&nbsp;" is ASCII, and the UTF-8 of the rest is the same around it)
            page = encoded.replace(b"&nbsp;", b" ") if b"&nbsp;" in encoded else encoded
        if prepared is None:
            encoding = UnicodeDammit(page, is_html=True).original_encoding
        parser = html.HTMLParser(encoding=encoding)
        tree = html.fromstring(page, parser=parser)
    except (etree.XMLSyntaxError, etree.ParserError) as e:
        tree = None
    source = page
    if tree is None or encoding not in ("utf-8", "ascii") or _may_drop_bytes(source) or (
            b"&#" in source and _makes_ascii_by_reference(source)):
        source = None
    return tree, source


_PREPARED = _sx.page_cache([])  # [page, (bytes, encoding)]: what get_tree_and_source(page) parses, for the last page str prepared


def _prepared_input(page):
    """(bytes, encoding) get_tree_and_source(page) hands lxml for a str page, kept for it."""
    if _PREPARED and _PREPARED[0] is page:
        return _PREPARED[1]
    encoded = _ENCODED[1] if _ENCODED and _ENCODED[0] is page else None
    if encoded is None:
        data = page.replace("&nbsp;", " ").encode('utf-8')
    else:
        data = encoded.replace(b"&nbsp;", b" ") if b"&nbsp;" in encoded else encoded
    prepared = (data, UnicodeDammit(data, is_html=True).original_encoding)
    _PREPARED[:] = [page, prepared]
    return prepared


_FULL_HTML_START = re.compile(br'^\s*<(?:html|!doctype)', re.I).match  # (lxml.html.fromstring's test)
# encodings in which no byte of a character but the character ">" itself is the byte ">"; each read without state
_PREFIX_SAFE_ENCODINGS = ("utf-8", "ascii", "windows-1252", "iso-8859-1")


def head_elements(page, needle, xpath):
    """The elements `xpath` (an absolute path) finds in the tree get_tree_and_source(page) parses, as far as the parse
    of the page up to a little past the first `needle` (ASCII bytes) reaches: a list of (element, complete), where
    complete says that the parse went on past the element's tag (the parser read that tag, and everything before
    it, as it does in the whole page); None when that part of the page cannot be read alone.

    lxml's HTML parser reads a page from the start, building as it reads: it adds each node as the last child of
    the element open then, so the order of nodes in the tree is the order they were made in, and nothing made is
    taken out or changed by what follows. The parse of a leading part of the page makes the same nodes as the
    whole page's parse until the parser reaches the end of that part; a node followed by another node was made
    before that."""
    if type(page) is not str:
        return None
    data, encoding = _prepared_input(page)
    if encoding not in _PREFIX_SAFE_ENCODINGS or not _FULL_HTML_START(data):
        return None
    at = data.find(needle)
    if at < 0:
        return None
    end = data.find(b">", at)
    if end < 0:
        return None
    end = data.find(b"<", end)  # (through the next tag: what follows the needle's tag is read)
    if end < 0:
        return None
    end = data.find(b">", end)
    if end < 0 or end + 1 >= len(data):
        return None
    try:
        tree = html.fromstring(data[:end + 1], parser=html.HTMLParser(encoding=encoding))
    except (etree.XMLSyntaxError, etree.ParserError):
        return None
    if tree is None:
        return None
    return [(element, element.xpath("boolean(following::node())")) for element in tree.xpath(xpath)]


# the UTF-8 of characters an HTML parser may drop from the text it reads, joining the text around them: C0 controls
# but tab, newline and carriage return, DEL, and the noncharacters U+FDD0-U+FDEF, U+FFFE, U+FFFF (a str that encodes
# to UTF-8 has no surrogates)
_MAY_DROP_BYTES = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\xef\xb7[\x90-\xaf]|\xef\xbf[\xbe\xbf]")
_NUMERIC_REFERENCE = re.compile(rb"&#([xX][0-9a-fA-F]*|[0-9]*)")
_CONTROL_BYTES = bytes(range(0x09)) + b"\x0b\x0c" + bytes(range(0x0e, 0x20)) + b"\x7f"
_FLAG_CONTROL_BYTES = bytes(0 if byte in _CONTROL_BYTES else 1 for byte in range(256))


def _may_drop_bytes(source):
    """_MAY_DROP_BYTES.search(source), in two fast passes for the common case."""
    if 0 in source.translate(_FLAG_CONTROL_BYTES):
        return True
    if b"\xef\xb7" in source or b"\xef\xbf" in source:
        return _MAY_DROP_BYTES.search(source) is not None
    return False


# the characters other than A-Z and a-z that a case-insensitive pattern matches to one of them
_CASELESS_ASCII_LOOKALIKES = ("\u0130", "\u0131", "\u017f", "\u212a")


def caseless_ascii_text(text):
    """text.lower(), in which a case-insensitive pattern's ASCII letters match as their lower-case letters, nothing
    else; None when the text has a character that matches an ASCII letter in such a pattern (U+0130, U+0131,
    U+017F, U+212A), for which that is not so."""
    if _LAST_CASELESS and _LAST_CASELESS[0] is text:
        return _LAST_CASELESS[1]
    lowered = None
    for char in _CASELESS_ASCII_LOOKALIKES:
        if char in text:
            break
    else:
        lowered = text.lower()
    if len(text) > 4096:  # (a page's text is asked for again)
        _LAST_CASELESS[:] = [text, lowered]
    return lowered


_LAST_CASELESS = _sx.page_cache([])


def caseless_ascii_bytes(text):
    """The UTF-8 of caseless_ascii_text(text) with only A-Z lower-cased (None when that is None): its ASCII bytes are
    the ASCII characters of text.lower() (no other character lower-cases to an ASCII one there), one for one, and
    every other character is bytes 0x80-0xFF, so an ASCII string is in it exactly when it is in text.lower()."""
    if len(text) > 4096:
        found = _CASELESS_BYTES.get(text)  # (a page's text is asked for again, the same or an equal one)
        if found is not None:
            return found[0]
    lowered = None
    for char in _CASELESS_ASCII_LOOKALIKES:
        if char in text:
            break
    else:
        lowered = text.encode("utf-8", "surrogatepass").lower()
    if len(text) > 4096:
        if len(_CASELESS_BYTES) >= 4:
            _CASELESS_BYTES.pop(next(iter(_CASELESS_BYTES)))
        _CASELESS_BYTES[text] = (lowered,)
    return lowered


_CASELESS_BYTES = _sx.page_cache({})
_ASCII_BYTES = {}


def ascii_bytes(text):
    """text.encode("ascii"), remembered (for the fixed strings looked for in caseless_ascii_bytes())."""
    found = _ASCII_BYTES.get(text)
    if found is None:
        found = _ASCII_BYTES[text] = text.encode("ascii")
    return found


def _makes_ascii_by_reference(source):
    """Whether a numeric character reference in the text may stand for an ASCII character, or be one the parser
    drops (no digits, no character of that number)."""
    for found in _NUMERIC_REFERENCE.finditer(source):
        digits = found.group(1)
        hexadecimal = digits[:1] in (b"x", b"X")
        number = digits[1:] if hexadecimal else digits
        significant = number.lstrip(b"0")  # (int() refuses a string of over 4,300 digits, leading zeros included)
        if len(significant) > (6 if hexadecimal else 7):
            return True  # over 0x10FFFF
        value = int(significant or b"0", 16 if hexadecimal else 10) if number else None
        if value is None or value < 128 or value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
            return True
    return False


def literal_in_source(source, needle):
    """False only when no attribute value or text node of the tree get_tree_and_source() read from `source` (the
    UTF-8 it parsed) holds `needle` (ASCII letters, digits, spaces, '-' and '_'): the text is UTF-8 or ASCII, with no
    character the parser drops and no numeric reference to an ASCII character, so every such character of the
    tree's values and texts is there as written, and a run of them is a run of the text."""
    return needle.encode("ascii") in source
