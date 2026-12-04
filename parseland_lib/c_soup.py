"""C-backed lazy DOM implementation for IndexedSoup using lxml.etree.

Parses HTML directly into a pure-C libxml2 DOM (`lxml.etree.fromstring` with
`HTMLParser(recover=True, strip_cdata=False, collect_ids=False, huge_tree=True)`)
and wraps BS4 `Tag` objects lazily on demand — avoiding ~90% of Python `Tag`,
`attrs` dict, `_ch` list, and `NavigableString` allocations during `parse_page`.
"""

from collections import defaultdict
import re

from bs4.dammit import EncodingDetector
from bs4.element import (
    CData,
    CharsetMetaAttributeValue,
    Comment,
    ContentMetaAttributeValue,
    Doctype,
    NavigableString,
    ProcessingInstruction,
    RubyParenthesisString,
    RubyTextString,
    Script,
    Stylesheet,
    Tag,
    TemplateString,
)
from lxml import etree

_obj_new = object.__new__
_str_new = str.__new__

_ASCII_SPACES = " \n\r\t\x0c"
_WS_MAP = {
    "\n": "\n", " ": " ", "": " ",
    "\n ": "\n", "\n  ": "\n", "\n   ": "\n", "\n    ": "\n",
    "\n     ": "\n", "\n      ": "\n", "\n        ": "\n",
    "\n          ": "\n", "\n            ": "\n", "\n              ": "\n",
    "\n                ": "\n", "\n                  ": "\n",
    "\n                    ": "\n",
    "\n\n": "\n", "\n\n ": "\n", "\n\n  ": "\n", "\n\n    ": "\n",
    "\n\t": "\n", "\n\t\t": "\n", "\n\t\t\t": "\n", "\n\t\t\t\t": "\n",
    "\r\n": "\n", "\r\n  ": "\n", "\r\n    ": "\n",
    "  ": " ", "   ": " ", "    ": " ", "\t": " ", "\t\t": " ",
}
_ws_map_get = _WS_MAP.get

_PRESERVE_WS = frozenset(("pre", "textarea"))
_STRING_CONTAINERS = {
    "rt": RubyTextString,
    "rp": RubyParenthesisString,
    "style": Stylesheet,
    "script": Script,
    "template": TemplateString,
}
_STRING_CONTAINER_NAMES = frozenset(_STRING_CONTAINERS)

_RARE_UNIV_CDATA = frozenset(("accesskey", "dropzone"))
_TAG_CDATA = {
    "a": frozenset(("rel", "rev")),
    "link": frozenset(("rel", "rev")),
    "td": frozenset(("headers",)),
    "th": frozenset(("headers",)),
    "form": frozenset(("accept-charset",)),
    "object": frozenset(("archive",)),
    "area": frozenset(("rel",)),
    "icon": frozenset(("sizes",)),
    "iframe": frozenset(("sandbox",)),
    "output": frozenset(("for",)),
}
_INDEXED_VAL_ATTRS = frozenset((
    "name",
    "property",
    "rel",
    "role",
    "itemprop",
    "type",
    "typeof",
    "title",
    "http-equiv",
    "data-test",
    "data-testid",
    "data-extent",
    "data-title",
))
_SPECIAL_ATTR_CONVERT = frozenset(("accesskey", "dropzone"))
_TAG_SPECIAL_CONVERT = {t: _SPECIAL_ATTR_CONVERT | v for t, v in _TAG_CDATA.items()}

# Precompiled XPaths (pure C libxml2 evaluation)
_XP_CLASS_STR = etree.XPath("descendant-or-self::*/@class")
_XP_ID_STR = etree.XPath("descendant-or-self::*/@id")
_XP_HAS_CLASS = etree.XPath("descendant-or-self::*[@class]")
_XP_HAS_ID = etree.XPath("descendant-or-self::*[@id]")
_XP_BY_INDEXED_ATTR = {k: etree.XPath(f"descendant-or-self::*[@{k}]") for k in _INDEXED_VAL_ATTRS}
_XP_ATTR_VAL_STR = {k: etree.XPath(f"descendant-or-self::*/@{k}") for k in _INDEXED_VAL_ATTRS}
_XP_ATTR_CACHE = dict(_XP_BY_INDEXED_ATTR)
_XP_HAS_ATTR_CACHE = {}
_VALID_NCNAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]*$")

# Fast charset sniff regex for UTF-8 fast-path (mirrors EncodingDetector HTML charset sniffing)
_CHARSET_SNIFF_RE = re.compile(
    rb"""(?:charset\s*=\s*['"]?|encoding\s*=\s*['"])([a-zA-Z0-9._-]+)""",
    re.IGNORECASE,
)
_UTF8_ALIASES = frozenset((b"utf-8", b"utf8", b"us-ascii", b"ascii"))

_etree_Comment = etree.Comment
_etree_PI = etree.ProcessingInstruction


def _norm_ws(text, in_pws):
    if in_pws:
        return text
    ws = _ws_map_get(text)
    if ws is not None:
        return ws
    if text and text[0] <= " " and text.isspace() and not text.strip(_ASCII_SPACES):
        return "\n" if "\n" in text else " "
    return text


def _is_fast_utf8_bytes(raw):
    """Return True if `raw` has no non-UTF-8 BOM and no non-UTF-8 charset declaration
    in the first 2048 bytes (so trying UTF-8 directly matches EncodingDetector)."""
    if not raw:
        return False
    b0 = raw[0]
    if b0 in (0xEF, 0xFF, 0xFE, 0x00):
        if raw[:3] == b"\xef\xbb\xbf":
            return False  # BOM handled separately
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
            return False
    head = raw[:2048]
    hl = head.lower()
    if b"charset" not in hl and b"encoding" not in hl[:512]:
        return True
    for m in _CHARSET_SNIFF_RE.finditer(head):
        if m.group(1).lower() not in _UTF8_ALIASES:
            return False
    return True


def parse_c_html(markup):
    """Parse HTML bytes or str into an lxml C root element.
    Returns `(c_root, orig_enc, declared_enc, has_doctype_raw)` or `None` to fall back."""
    if isinstance(markup, bytes):
        if not markup or (len(markup) < 64 and not markup.strip()):
            return None
        if _is_fast_utf8_bytes(markup):
            try:
                p = etree.HTMLParser(
                    recover=True,
                    strip_cdata=False,
                    collect_ids=False,
                    huge_tree=True,
                    encoding="utf-8",
                )
                root = etree.fromstring(markup, p)
                if root is not None:
                    return (root, "utf-8", None, None)
                return None
            except (etree.ParserError, UnicodeDecodeError, LookupError):
                pass
        elif markup[:3] == b"\xef\xbb\xbf":
            stripped = markup[3:]
            if not stripped:
                return None
            try:
                p = etree.HTMLParser(
                    recover=True,
                    strip_cdata=False,
                    collect_ids=False,
                    huge_tree=True,
                    encoding="utf-8",
                )
                root = etree.fromstring(stripped, p)
                if root is not None:
                    return (root, "utf-8", None, None)
                return None
            except (etree.ParserError, UnicodeDecodeError, LookupError):
                pass

        # Exact EncodingDetector fallback (non-UTF-8 or declared non-UTF-8 charset)
        detector = EncodingDetector(markup, is_html=True)
        m = detector.markup
        for enc in detector.encodings:
            try:
                p = etree.HTMLParser(
                    recover=True,
                    strip_cdata=False,
                    collect_ids=False,
                    huge_tree=True,
                    encoding=enc,
                )
                root = etree.fromstring(m, p)
                if root is not None:
                    return (root, enc, detector.declared_encoding, None)
                return None
            except (etree.ParserError, UnicodeDecodeError, LookupError):
                continue
        return None

    if isinstance(markup, str):
        if not markup or (len(markup) < 64 and not markup.strip()):
            return None
        m = markup[1:] if markup[0] == "\ufeff" else markup
        try:
            p = etree.HTMLParser(
                recover=True,
                strip_cdata=False,
                collect_ids=False,
                huge_tree=True,
            )
            root = etree.fromstring(m, p)
            if root is not None:
                return (root, None, None, None)
            return None
        except (etree.ParserError, UnicodeDecodeError, LookupError):
            try:
                mb = m.encode("utf-8")
                p = etree.HTMLParser(
                    recover=True,
                    strip_cdata=False,
                    collect_ids=False,
                    huge_tree=True,
                    encoding="utf-8",
                )
                root = etree.fromstring(mb, p)
                if root is not None:
                    return (root, "utf-8", None, None)
            except (etree.ParserError, UnicodeDecodeError, LookupError):
                pass
        return None

    return None


def _convert_c_attrs(name, attrib):
    """Convert lxml `_Attrib` to BS4 Tag.attrs dict."""
    if not attrib:
        return {}
    d = dict(attrib)
    tag_cdata = _TAG_CDATA.get(name)
    if tag_cdata is None:
        v = d.get("class")
        if v is not None:
            d["class"] = v.split()
        if len(d) > (1 if v is not None else 0):
            if "accesskey" in d:
                d["accesskey"] = d["accesskey"].split()
            if "dropzone" in d:
                d["dropzone"] = d["dropzone"].split()
        if name == "meta":
            charset = d.get("charset")
            if charset is not None:
                d["charset"] = CharsetMetaAttributeValue(charset)
            else:
                content = d.get("content")
                http_equiv = d.get("http-equiv")
                if content is not None and http_equiv is not None and http_equiv.lower() == "content-type":
                    d["content"] = ContentMetaAttributeValue(content)
    else:
        v = d.get("class")
        if v is not None:
            d["class"] = v.split()
        if name == "a" or name == "link" or name == "area":
            v = d.get("rel")
            if v is not None:
                d["rel"] = v.split()
            if len(d) > 1:
                if "rev" in d:
                    d["rev"] = d["rev"].split()
                if "accesskey" in d:
                    d["accesskey"] = d["accesskey"].split()
                if "dropzone" in d:
                    d["dropzone"] = d["dropzone"].split()
        else:
            spec = _TAG_SPECIAL_CONVERT[name]
            if not spec.isdisjoint(d):
                for k in spec:
                    sv = d.get(k)
                    if sv is not None:
                        d[k] = sv.split()
    return d


def _c_in_pws_and_sc(c_el):
    """Return `(in_pws, sc_cls)` by walking `c_el` and its C ancestors."""
    in_pws = False
    sc_cls = None
    cur = c_el
    pws_set = _PRESERVE_WS
    sc_get = _STRING_CONTAINERS.get
    while cur is not None:
        tg = cur.tag
        if not in_pws and tg in pws_set:
            in_pws = True
        if sc_cls is None:
            sc = sc_get(tg)
            if sc is not None:
                sc_cls = sc
        cur = cur.getparent()
    return in_pws, sc_cls


def _c_in_pws(c_el):
    """Return True if `c_el` or any C ancestor is in `_PRESERVE_WS`."""
    cur = c_el
    pws_set = _PRESERVE_WS
    while cur is not None:
        if cur.tag in pws_set:
            return True
        cur = cur.getparent()
    return False


def _c_has_doctype_in_raw(soup):
    """Return True if the original markup contained an explicit `<!DOCTYPE` declaration."""
    cached = soup.__dict__.get("_c_has_doctype")
    if cached is not None:
        return cached
    raw = soup._raw
    if isinstance(raw, (bytes, bytearray)):
        res = b"<!doctype" in raw[:8192].lower()
    elif isinstance(raw, str):
        res = "<!doctype" in raw[:8192].lower()
    else:
        res = False
    soup.__dict__["_c_has_doctype"] = res
    return res


def _materialize_root_ch(soup):
    """Materialize top-level `_ch` list of a C-mode IndexedSoup (`[Doctype?, comments, html, comments]`)."""
    c_root = soup._c_root
    ch = []
    if c_root is None:
        soup.__dict__["_ch"] = ch
        return ch

    # Leading siblings before c_root (comments / PIs)
    prevs = []
    cur = c_root.getprevious()
    while cur is not None:
        prevs.append(cur)
        cur = cur.getprevious()
    prevs.reverse()

    # Check Doctype (only if explicitly present in raw markup; libxml2 synthesizes HTML 4.0 Transitional otherwise)
    dt_obj = None
    if _c_has_doctype_in_raw(soup):
        di = c_root.getroottree().docinfo
        if di.doctype:
            dt_obj = Doctype.for_name_and_ids(di.root_name, di.public_id, di.system_url)
            dt_obj.parent = soup

    # Note: XML PIs appear before Doctype in HTML; comments may appear before or after.
    # Emit PIs first, then Doctype, then comments (matches libxml2 SAX event order).
    dt_emitted = False
    for node in prevs:
        nt = node.tag
        if nt is _etree_PI:
            pi_s = (node.target or "") + " " + (node.text or "")
            o = _str_new(ProcessingInstruction, _norm_ws(pi_s, False))
            o.parent = soup
            ch.append(o)
        elif nt is _etree_Comment:
            if dt_obj is not None and not dt_emitted:
                ch.append(dt_obj)
                dt_emitted = True
            o = _str_new(Comment, _norm_ws(node.text or "", False))
            o.parent = soup
            ch.append(o)
    if dt_obj is not None and not dt_emitted:
        ch.append(dt_obj)

    root_tag = soup._wrap_c(c_root)
    root_tag.__dict__["parent"] = soup
    ch.append(root_tag)

    cur = c_root.getnext()
    while cur is not None:
        nt = cur.tag
        if nt is _etree_Comment:
            o = _str_new(Comment, _norm_ws(cur.text or "", False))
            o.parent = soup
            ch.append(o)
        elif nt is _etree_PI:
            pi_s = (cur.target or "") + " " + (cur.text or "")
            o = _str_new(ProcessingInstruction, _norm_ws(pi_s, False))
            o.parent = soup
            ch.append(o)
        cur = cur.getnext()

    soup.__dict__["_ch"] = ch
    return ch


def _materialize_tag_ch(tag, c_el, soup):
    """Materialize ONLY immediate children of `tag` from `c_el` into `tag.__dict__['_ch']`."""
    c_idx = soup._c_idx
    if c_idx is not None and not c_idx._has_pws and not c_idx._has_sc_anc:
        in_pws = False
        sc_cls = _STRING_CONTAINERS.get(c_el.tag)
    else:
        in_pws, sc_cls = _c_in_pws_and_sc(c_el)
    ch = []
    append = ch.append
    wrap = soup._wrap_c
    _str = str
    t = c_el.text
    if t:
        nt = t if (in_pws or t[0] > " ") else _norm_ws(t, False)
        if sc_cls is None:
            append(nt)
        else:
            o = _str_new(sc_cls, nt)
            o.parent = tag
            append(o)
    for child in c_el:
        ct = child.tag
        if type(ct) is _str:
            ctag = wrap(child)
            ctag.__dict__["parent"] = tag
            append(ctag)
        elif ct is _etree_Comment:
            txt = child.text or ""
            cm = _str_new(Comment, txt if (in_pws or not txt or txt[0] > " ") else _norm_ws(txt, False))
            cm.parent = tag
            append(cm)
        elif ct is _etree_PI:
            pi_s = (child.target or "") + " " + (child.text or "")
            pi = _str_new(ProcessingInstruction, pi_s if (in_pws or pi_s[0] > " ") else _norm_ws(pi_s, False))
            pi.parent = tag
            append(pi)
        tl = child.tail
        if tl:
            ntl = tl if (in_pws or tl[0] > " ") else _norm_ws(tl, False)
            if sc_cls is None:
                append(ntl)
            else:
                o = _str_new(sc_cls, ntl)
                o.parent = tag
                append(o)
    tag.__dict__["_ch"] = ch
    return ch


class _LazyChDescriptor:
    """Non-data descriptor on Tag._ch: zero overhead when '_ch' is in tag.__dict__."""
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return None
        d = obj.__dict__
        if d.get("_c_mode"):
            return _materialize_root_ch(obj)
        c_el = d.get("_c_el")
        if c_el is not None:
            soup = d.get("_c_soup")
            if soup is not None:
                return _materialize_tag_ch(obj, c_el, soup)
        return None


class _LazyParentDescriptor:
    """Non-data descriptor on Tag.parent: zero overhead when 'parent' is in tag.__dict__."""
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return None
        d = obj.__dict__
        c_el = d.get("_c_el")
        if c_el is None:
            return None
        soup = d.get("_c_soup")
        if soup is None:
            return None
        cp = c_el.getparent()
        if cp is None:
            p = soup if c_el is soup._c_root else None
        else:
            p = soup._wrap_c(cp)
        d["parent"] = p
        return p


class _LazyAttrsDescriptor:
    """Non-data descriptor on Tag.attrs: zero overhead when 'attrs' is in tag.__dict__."""
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return None
        d = obj.__dict__
        c_el = d.get("_c_el")
        if c_el is None:
            raise AttributeError("attrs")
        attrs = _convert_c_attrs(d["name"], c_el.attrib)
        d["attrs"] = attrs
        return attrs


def _c_el_get_text(c_el, separator="", strip=False, soup=None):
    """Extract `Tag.get_text(separator, strip)` directly from C `_Element` (default types)."""
    # Fast leaf path (no child elements)
    if len(c_el) == 0:
        t = c_el.text
        if not t:
            return ""
        if strip:
            return t.strip()
        if t[0] <= " ":
            ws = _ws_map_get(t)
            if ws is not None:
                c_idx = soup._c_idx if soup is not None else None
                if c_idx is not None and not c_idx._has_pws:
                    return ws
                return t if _c_in_pws(c_el) else ws
            if t.isspace() and not t.strip(_ASCII_SPACES):
                c_idx = soup._c_idx if soup is not None else None
                if c_idx is not None and not c_idx._has_pws:
                    return "\n" if "\n" in t else " "
                return t if _c_in_pws(c_el) else ("\n" if "\n" in t else " ")
        return t

    out = []
    _c_el_collect_texts(c_el, out, strip, soup)
    return separator.join(out)


def _c_el_collect_texts(c_el, out, strip=False, soup=None):
    """Append text chunks of `c_el` (default types) into `out`."""
    sc_names = _STRING_CONTAINER_NAMES
    pws_names = _PRESERVE_WS
    _str = str
    append = out.append

    if strip:
        def _walk_strip(el):
            t = el.text
            if t:
                s = t.strip()
                if s:
                    append(s)
            for ch in el:
                ct = ch.tag
                if type(ct) is _str and ct not in sc_names:
                    _walk_strip(ch)
                tl = ch.tail
                if tl:
                    s = tl.strip()
                    if s:
                        append(s)

        _walk_strip(c_el)
        return

    c_idx = soup._c_idx if soup is not None else None
    ws_get = _ws_map_get
    if c_idx is not None and not c_idx._has_pws:
        def _walk_np(el):
            t = el.text
            if t:
                if t[0] > " ":
                    append(t)
                else:
                    w = ws_get(t)
                    append(w if w is not None else _norm_ws(t, False))
            for ch in el:
                ct = ch.tag
                if type(ct) is _str and ct not in sc_names:
                    if len(ch) == 0:
                        t2 = ch.text
                        if t2:
                            if t2[0] > " ":
                                append(t2)
                            else:
                                w = ws_get(t2)
                                append(w if w is not None else _norm_ws(t2, False))
                    else:
                        _walk_np(ch)
                tl = ch.tail
                if tl:
                    if tl[0] > " ":
                        append(tl)
                    else:
                        w = ws_get(tl)
                        append(w if w is not None else _norm_ws(tl, False))

        _walk_np(c_el)
        return

    init_pws = _c_in_pws(c_el)

    def _walk(el, pws):
        t = el.text
        if t:
            append(t if (pws or t[0] > " ") else _norm_ws(t, False))
        for ch in el:
            ct = ch.tag
            if type(ct) is _str and ct not in sc_names:
                _walk(ch, pws or (ct in pws_names))
            tl = ch.tail
            if tl:
                append(tl if (pws or tl[0] > " ") else _norm_ws(tl, False))

    _walk(c_el, init_pws)


def _c_all_strings(c_el, strip, soup):
    """Generator matching `Tag._all_strings(strip, types=_default_interesting)` directly on C `_Element`."""
    sc_names = _STRING_CONTAINER_NAMES
    pws_names = _PRESERVE_WS
    _str = str
    if strip:
        def _gen_strip(el):
            t = el.text
            if t:
                s = t.strip()
                if s:
                    yield s
            for ch in el:
                ct = ch.tag
                if type(ct) is _str and ct not in sc_names:
                    yield from _gen_strip(ch)
                tl = ch.tail
                if tl:
                    s = tl.strip()
                    if s:
                        yield s
        return _gen_strip(c_el)

    wrap = soup._wrap_c
    c_idx = soup._c_idx if soup is not None else None
    no_pws = c_idx is not None and not c_idx._has_pws

    def _gen_raw(el, pws):
        t = el.text
        if t:
            s = _str_new(NavigableString, t if (pws or t[0] > " ") else _norm_ws(t, False))
            s.parent = wrap(el)
            yield s
        for ch in el:
            ct = ch.tag
            if type(ct) is _str and ct not in sc_names:
                yield from _gen_raw(ch, pws or (ct in pws_names))
            tl = ch.tail
            if tl:
                s = _str_new(NavigableString, tl if (pws or tl[0] > " ") else _norm_ws(tl, False))
                s.parent = wrap(el)
                yield s

    return _gen_raw(c_el, False if no_pws else _c_in_pws(c_el))


def _c_el_get_sc_text(c_el, sc_cls, separator="", strip=False):
    """Extract `Tag.get_text()` for `<script>` / `<style>` / `<template>` / `<rt>` / `<rp>`."""
    if len(c_el) == 0:
        t = c_el.text
        if not t:
            return ""
        if strip:
            return t.strip()
        return _norm_ws(t, _c_in_pws(c_el))
    return None  # Fallback to materialized path for rare nested tags inside script/template


def _c_el_fast_checks_pass(c_el, checks):
    """Fast conservative C-level pre-filter before wrapping `c_el` into a BS4 `Tag`.
    `checks` items are `(k, v, mode)` tuples from `_compile_simple_find_checks`."""
    attrib = c_el.attrib
    if not attrib:
        for k, v, mode in checks:
            if mode != 4 and mode != 6:
                return False
        return True
    for k, v, mode in checks:
        if mode == 0:
            if k not in attrib:
                return False
        elif mode == 1:
            cv = c_el.get("class")
            if not cv or v not in cv:
                return False
        elif mode == 2:
            av = c_el.get(k)
            if av is None:
                return False
            if av != v and v not in av:
                return False
        elif mode == 3:
            if k not in attrib:
                return False
        elif mode == 4:
            if k in attrib:
                return False
        elif mode == 5:
            if k not in attrib:
                return False
    return True


def _c_subtag_find_many(c_el, soup, recursive, name_mode, name_arg, checks, limit, match_fn):
    """C-native `tag.find_all(...)` on unmaterialized C-backed `Tag` without materializing non-matches."""
    wrap = soup._wrap_c
    _str = str
    out = []
    append = out.append

    if not recursive:
        for ch in c_el:
            ct = ch.tag
            if type(ct) is not _str:
                continue
            if name_mode == 1 and ct != name_arg:
                continue
            if name_mode == 2 and ct not in name_arg:
                continue
            if checks is not None:
                if not _c_el_fast_checks_pass(ch, checks):
                    continue
                wt = wrap(ch)
                if not match_fn(wt, checks):
                    continue
            else:
                wt = wrap(ch)
            append(wt)
            if limit and len(out) >= limit:
                break
        return out

    if name_mode == 1:
        it = c_el.iter(name_arg)
    elif name_mode == 2:
        it = c_el.iter(*name_arg)
    else:
        it = c_el.iter()

    if checks is None:
        if name_mode == 0:
            for el in it:
                if el is c_el or type(el.tag) is not _str:
                    continue
                append(wrap(el))
                if limit and len(out) >= limit:
                    break
        else:
            for el in it:
                if el is c_el:
                    continue
                append(wrap(el))
                if limit and len(out) >= limit:
                    break
    else:
        if name_mode == 0:
            for el in it:
                if el is c_el or type(el.tag) is not _str:
                    continue
                if not _c_el_fast_checks_pass(el, checks):
                    continue
                wt = wrap(el)
                if match_fn(wt, checks):
                    append(wt)
                    if limit and len(out) >= limit:
                        break
        else:
            for el in it:
                if el is c_el:
                    continue
                if not _c_el_fast_checks_pass(el, checks):
                    continue
                wt = wrap(el)
                if match_fn(wt, checks):
                    append(wt)
                    if limit and len(out) >= limit:
                        break
    return out


def _c_subtag_find_one(c_el, soup, recursive, name_mode, name_arg, checks, match_fn):
    """C-native `tag.find(...)` on unmaterialized C-backed `Tag`."""
    res = _c_subtag_find_many(c_el, soup, recursive, name_mode, name_arg, checks, 1, match_fn)
    return res[0] if res else None


def _c_find_strings(root_tag, c_root, soup, string_arg, limit, is_soup_root=False):
    """C-native `find_all(string=str|Pattern)` without materializing non-matching subtrees."""
    is_str = type(string_arg) is str
    search = None if is_str else string_arg.search
    out = []
    append = out.append
    _str = str
    pws_names = _PRESERVE_WS
    init_pws = False if is_soup_root else _c_in_pws(c_root)

    def _emit_match(parent_el, match_idx_in_ch):
        ptag = soup if parent_el is None else soup._wrap_c(parent_el)
        pch = ptag._ch
        node = pch[match_idx_in_ch]
        if type(node) is _str:
            ns = _str_new(NavigableString, node)
            ns.parent = ptag
            pch[match_idx_in_ch] = ns
            append(ns)
        else:
            append(node)
        return bool(limit and len(out) >= limit)

    # Check leading comments/PIs if searching whole soup
    if is_soup_root:
        prevs = []
        cur = c_root.getprevious()
        while cur is not None:
            prevs.append(cur)
            cur = cur.getprevious()
        if prevs:
            prevs.reverse()
            # Match root _ch ordering by checking comments/PIs
            for node in prevs:
                nt = node.tag
                if nt is _etree_PI:
                    val = _norm_ws((node.target or "") + " " + (node.text or ""), False)
                elif nt is _etree_Comment:
                    val = _norm_ws(node.text or "", False)
                else:
                    continue
                if (val == string_arg) if is_str else (search(val) is not None):
                    # Materialize root _ch and find exact node
                    rch = soup._ch
                    for rc in rch:
                        if isinstance(rc, NavigableString) and str(rc) == val and rc not in out:
                            append(rc)
                            if limit and len(out) >= limit:
                                return out
                            break

    skip_pure_ws = (
        (bool(string_arg) and not string_arg.isspace())
        if is_str
        else (search("") is None and search(" ") is None and search("\n") is None and search("\t") is None)
    )

    if skip_pure_ws:
        # Fast flat C-speed scan via `c_root.iter()` — ZERO recursion, ZERO ch_idx tracking
        # on non-matching nodes, ZERO `_norm_ws` (non-pure-ws strings are unchanged by `_norm_ws`).
        # Hits are tuples `(kind, el)`: 0=el.text, 1=Comment/PI child, 2=child.tail.
        hits = []
        h_append = hits.append
        has_nonleaf_tail = False
        if is_str:
            for el in c_root.iter():
                ct = el.tag
                if type(ct) is _str:
                    t = el.text
                    if t and t == string_arg:
                        h_append((0, el))
                elif ct is _etree_Comment:
                    t = el.text
                    if t and t == string_arg:
                        h_append((1, el))
                elif ct is _etree_PI:
                    t = (el.target or "") + " " + (el.text or "")
                    if t == string_arg:
                        h_append((1, el))
                if el is not c_root:
                    tl = el.tail
                    if tl and tl == string_arg:
                        if len(el) > 0:
                            has_nonleaf_tail = True
                        h_append((2, el))
        else:
            for el in c_root.iter():
                ct = el.tag
                if type(ct) is _str:
                    t = el.text
                    if t and (t[0] > " " or not t.isspace()) and search(t) is not None:
                        h_append((0, el))
                elif ct is _etree_Comment:
                    t = el.text
                    if t and (t[0] > " " or not t.isspace()) and search(t) is not None:
                        h_append((1, el))
                elif ct is _etree_PI:
                    t = (el.target or "") + " " + (el.text or "")
                    if (t[0] > " " or not t.isspace()) and search(t) is not None:
                        h_append((1, el))
                if el is not c_root:
                    tl = el.tail
                    if tl and (tl[0] > " " or not tl.isspace()) and search(tl) is not None:
                        if len(el) > 0:
                            has_nonleaf_tail = True
                        h_append((2, el))

        if not hits:
            pass  # jump straight to trailing comments/PIs
        elif not has_nonleaf_tail or len(hits) == 1:
            for kind, el in hits:
                if kind == 0:
                    if _emit_match(el, 0):
                        return out
                else:
                    parent = el.getparent()
                    ch_idx = 1 if parent.text else 0
                    for ch in parent:
                        if ch == el:
                            if kind == 1:
                                if _emit_match(parent, ch_idx):
                                    return out
                            else:
                                if _emit_match(parent, ch_idx + 1):
                                    return out
                            break
                        ch_idx += 1
                        if ch.tail:
                            ch_idx += 1
        else:
            # Rare: multiple hits with a non-leaf tail; fall back to exact recursive document-order walk
            has_nonleaf_tail = True

    if not skip_pure_ws or (skip_pure_ws and hits and has_nonleaf_tail and len(hits) > 1):
        def _walk(el, pws):
            ch_idx = 0
            t = el.text
            if t:
                if not (skip_pure_ws and t[0] <= " " and t.isspace()):
                    nt = t if (pws or t[0] > " ") else _norm_ws(t, False)
                    if (nt == string_arg) if is_str else (search(nt) is not None):
                        if _emit_match(el, ch_idx):
                            return True
                ch_idx += 1
            for child in el:
                ct = child.tag
                if type(ct) is _str:
                    if _walk(child, pws or (ct in pws_names)):
                        return True
                    ch_idx += 1
                elif ct is _etree_Comment:
                    ct_s = child.text or ""
                    if not (skip_pure_ws and ct_s and ct_s[0] <= " " and ct_s.isspace()):
                        nt = ct_s if (pws or not ct_s or ct_s[0] > " ") else _norm_ws(ct_s, False)
                        if (nt == string_arg) if is_str else (search(nt) is not None):
                            if _emit_match(el, ch_idx):
                                return True
                    ch_idx += 1
                elif ct is _etree_PI:
                    pi_s = (child.target or "") + " " + (child.text or "")
                    nt = pi_s if (pws or pi_s[0] > " ") else _norm_ws(pi_s, False)
                    if (nt == string_arg) if is_str else (search(nt) is not None):
                        if _emit_match(el, ch_idx):
                            return True
                    ch_idx += 1
                tl = child.tail
                if tl:
                    if not (skip_pure_ws and tl[0] <= " " and tl.isspace()):
                        ntl = tl if (pws or tl[0] > " ") else _norm_ws(tl, False)
                        if (ntl == string_arg) if is_str else (search(ntl) is not None):
                            if _emit_match(el, ch_idx):
                                return True
                    ch_idx += 1
            return False

        if _walk(c_root, init_pws):
            return out

    # Trailing comments/PIs if searching whole soup
    if is_soup_root:
        cur = c_root.getnext()
        while cur is not None:
            nt = cur.tag
            if nt is _etree_Comment:
                val = _norm_ws(cur.text or "", False)
            elif nt is _etree_PI:
                val = _norm_ws((cur.target or "") + " " + (cur.text or ""), False)
            else:
                cur = cur.getnext()
                continue
            if (val == string_arg) if is_str else (search(val) is not None):
                rch = soup._ch
                for rc in rch:
                    if isinstance(rc, NavigableString) and str(rc) == val and rc not in out:
                        append(rc)
                        if limit and len(out) >= limit:
                            return out
                        break
            cur = cur.getnext()

    return out


def _c_doc_key(el):
    """Compute pre-order DFS document-order tuple for C `_Element` in O(depth)."""
    path = []
    cur = el
    while True:
        p = cur.getparent()
        if p is None:
            break
        path.append(p.index(cur))
        cur = p
    path.reverse()
    return tuple(path)


class _CTagPosMap:
    """Lazy `tag_pos[id(tag)]` mapping using O(depth) `_c_doc_key` without materializing `all_tags`."""
    __slots__ = ("_id_to_cel", "_cache")

    def __init__(self, id_to_cel):
        self._id_to_cel = id_to_cel
        self._cache = {}

    def __getitem__(self, tid):
        k = self._cache.get(tid)
        if k is None:
            cel = self._id_to_cel[tid]
            k = _c_doc_key(cel)
            self._cache[tid] = k
        return k

    def get(self, tid, default=None):
        k = self._cache.get(tid)
        if k is not None:
            return k
        cel = self._id_to_cel.get(tid)
        if cel is None:
            return default
        k = _c_doc_key(cel)
        self._cache[tid] = k
        return k


_ATTR_LOWER_BYTES = {k: k.encode("ascii") for k in _INDEXED_VAL_ATTRS}


class _LazyTagKeysView:
    """Keys view for `_LazyTagMap` backed by pre-indexed `_c_by_tag` dict."""
    __slots__ = ("_c_by_tag",)

    def __init__(self, c_by_tag):
        self._c_by_tag = c_by_tag

    def __and__(self, other):
        return self._c_by_tag.keys() & other

    __rand__ = __and__

    def __contains__(self, k):
        return k in self._c_by_tag

    def __iter__(self):
        return iter(self._c_by_tag)

    def __len__(self):
        return len(self._c_by_tag)


class _LazyTagMap:
    """Dict-like lazy `by_tag` mapping: O(1) lookup in `_c_by_tag`, wraps `Tag`s only on demand."""
    __slots__ = ("_soup", "_c_by_tag", "_cache")

    def __init__(self, soup, c_by_tag):
        self._soup = soup
        self._c_by_tag = c_by_tag
        self._cache = {}

    def get(self, name, default=None):
        res = self._cache.get(name)
        if res is not None:
            return res
        cels = self._c_by_tag.get(name)
        if not cels:
            return default
        wrap = self._soup._wrap_c
        res = [wrap(el) for el in cels]
        self._cache[name] = res
        return res

    def __getitem__(self, name):
        res = self._cache.get(name)
        if res is not None:
            return res
        cels = self._c_by_tag[name]
        wrap = self._soup._wrap_c
        res = [wrap(el) for el in cels]
        self._cache[name] = res
        return res

    def __contains__(self, name):
        return name in self._c_by_tag

    def keys(self):
        return self._c_by_tag.keys()

    def __iter__(self):
        return iter(self._c_by_tag)

    def items(self):
        return [(k, self[k]) for k in self._c_by_tag]

    def values(self):
        return [self[k] for k in self._c_by_tag]

    def __bool__(self):
        return bool(self._c_by_tag)

    def __len__(self):
        return len(self._c_by_tag)


class _LazyClassMap:
    """Dict-like lazy `by_class` mapping: O(1) lookup in `_c_by_class`, wraps `Tag`s only on demand."""
    __slots__ = ("_soup", "_c_by_class", "_wrapped")

    def __init__(self, soup, c_by_class):
        self._soup = soup
        self._c_by_class = c_by_class
        self._wrapped = {}

    def get(self, cls, default=None):
        w = self._wrapped.get(cls)
        if w is not None:
            return w
        cels = self._c_by_class.get(cls)
        if not cels:
            return default
        wrap = self._soup._wrap_c
        w = [wrap(el) for el in cels]
        self._wrapped[cls] = w
        return w

    def __getitem__(self, cls):
        w = self._wrapped.get(cls)
        if w is not None:
            return w
        cels = self._c_by_class[cls]
        wrap = self._soup._wrap_c
        w = [wrap(el) for el in cels]
        self._wrapped[cls] = w
        return w

    def __contains__(self, cls):
        return cls in self._c_by_class

    def keys(self):
        return self._c_by_class.keys()

    def __iter__(self):
        return iter(self._c_by_class)

    def __len__(self):
        return len(self._c_by_class)

    def __bool__(self):
        return bool(self._c_by_class)

    def items(self):
        return [(c, self[c]) for c in self._c_by_class]


class _LazyIdMap:
    """Dict-like lazy `by_id` mapping: O(1) lookup in `_c_by_id`, wraps `Tag`s only on demand."""
    __slots__ = ("_soup", "_c_by_id", "_wrapped")

    def __init__(self, soup, c_by_id):
        self._soup = soup
        self._c_by_id = c_by_id
        self._wrapped = {}

    def get(self, idv, default=None):
        w = self._wrapped.get(idv)
        if w is not None:
            return w
        cels = self._c_by_id.get(idv)
        if not cels:
            return default
        wrap = self._soup._wrap_c
        w = [wrap(el) for el in cels]
        self._wrapped[idv] = w
        return w

    def __getitem__(self, idv):
        w = self._wrapped.get(idv)
        if w is not None:
            return w
        cels = self._c_by_id[idv]
        wrap = self._soup._wrap_c
        w = [wrap(el) for el in cels]
        self._wrapped[idv] = w
        return w

    def __contains__(self, idv):
        return idv in self._c_by_id

    def keys(self):
        return self._c_by_id.keys()

    def __iter__(self):
        return iter(self._c_by_id)

    def __len__(self):
        return len(self._c_by_id)

    def __bool__(self):
        return bool(self._c_by_id)

    def items(self):
        return [(k, self[k]) for k in self._c_by_id]


_EMPTY_DICT = {}


class _LazyAttrValKeysView:
    """Keys view for `_LazyAttrValMap`: fast `& small_set` using lazy `_get_c_by_attr_val`."""
    __slots__ = ("_idx",)

    def __init__(self, idx):
        self._idx = idx

    def __and__(self, other):
        get_bav = self._idx._get_c_by_attr_val
        out = set()
        for pk in other:
            if type(pk) is tuple and len(pk) == 2:
                cm = get_bav(pk[0])
                if cm and pk[1] in cm:
                    out.add(pk)
        return out

    __rand__ = __and__

    def __contains__(self, pk):
        if type(pk) is not tuple or len(pk) != 2:
            return False
        cm = self._idx._get_c_by_attr_val(pk[0])
        return bool(cm) and pk[1] in cm

    def __iter__(self):
        get_bav = self._idx._get_c_by_attr_val
        for k in _INDEXED_VAL_ATTRS:
            cm = get_bav(k)
            if cm:
                for v in cm:
                    yield (k, v)


class _LazyAttrValMap:
    """Dict-like lazy `by_attr_val` mapping backed by lazy per-attr `_get_c_by_attr_val`."""
    __slots__ = ("_soup", "_idx", "_wrapped")

    def __init__(self, soup, idx):
        self._soup = soup
        self._idx = idx
        self._wrapped = {}

    def _ensure_attr(self, attr):
        return self._idx._get_c_by_attr_val(attr)

    def get(self, pk, default=None):
        w = self._wrapped.get(pk)
        if w is not None:
            return w
        if type(pk) is not tuple or len(pk) != 2:
            return default
        cm = self._idx._get_c_by_attr_val(pk[0])
        if not cm:
            return default
        cels = cm.get(pk[1])
        if not cels:
            return default
        wrap = self._soup._wrap_c
        w = [wrap(el) for el in cels]
        self._wrapped[pk] = w
        return w

    def __getitem__(self, pk):
        w = self.get(pk)
        if w is None:
            raise KeyError(pk)
        return w

    def __contains__(self, pk):
        if type(pk) is not tuple or len(pk) != 2:
            return False
        cm = self._idx._get_c_by_attr_val(pk[0])
        return bool(cm) and pk[1] in cm

    def keys(self):
        return _LazyAttrValKeysView(self._idx)

    def match_regex(self, k, pat):
        """Return list of wrapped tag lists whose attr `k` value matches `pat`."""
        cm = self._idx._get_c_by_attr_val(k)
        if not cm:
            return []
        search = pat.search
        return [self[(k, val)] for val in cm if search(val)]

    def __len__(self):
        get_bav = self._idx._get_c_by_attr_val
        return sum(len(get_bav(k)) for k in _INDEXED_VAL_ATTRS)

    def items(self):
        get_bav = self._idx._get_c_by_attr_val
        out = []
        for k in _INDEXED_VAL_ATTRS:
            cm = get_bav(k)
            if cm:
                for v in cm:
                    pk = (k, v)
                    out.append((pk, self[pk]))
        return out


_INDEXED_ALL_ATTRS = _INDEXED_VAL_ATTRS | frozenset(("class", "id"))


class _LazyAttrMap:
    """Dict-like lazy `by_attr` mapping backed by `_CSoupIndex._get_c_by_attr`."""
    __slots__ = ("_idx", "_soup", "_cache")

    def __init__(self, idx, soup):
        self._idx = idx
        self._soup = soup
        self._cache = {}

    def get(self, attr, default=None):
        res = self._cache.get(attr)
        if res is not None:
            return res if res else default
        cels = self._idx._get_c_by_attr(attr)
        if not cels:
            self._cache[attr] = ()
            return default
        wrap = self._soup._wrap_c
        res = [wrap(el) for el in cels]
        self._cache[attr] = res
        return res

    def __getitem__(self, attr):
        res = self.get(attr)
        if res is None:
            raise KeyError(attr)
        return res

    def __contains__(self, attr):
        return self._idx._has_c_attr(attr)


class _CSoupIndex:
    """Lazy C-backed drop-in replacement for `_SoupIndex`."""
    __slots__ = (
        "_soup",
        "_c_root",
        "_c_by_tag",
        "_c_by_class",
        "_c_by_id",
        "_c_by_attr_cache",
        "_c_has_attr_cache",
        "_c_present_attrs",
        "_c_by_attr_val",
        "_n_tags",
        "_has_pws",
        "_has_sc_anc",
        "_all_tags",
        "_dead_all_ids",
        "by_tag",
        "by_tag_lower",
        "by_class",
        "by_id",
        "_by_attr",
        "_by_attr_lower",
        "_has_upper_attr",
        "by_attr_val",
        "_in_template",
        "_corr_string_parents",
        "_star_string_parents",
        "_manuscript_parents",
        "_tag_pos",
        "_head_idx_cache",
        "_class_names_str",
        "_class_names_lower",
        "_id_names_str",
        "_id_names_lower",
    )

    def __init__(self, soup):
        c_root = soup._c_root
        self._soup = soup
        self._c_root = c_root

        # Single-pass C-element index using C defaultdict(list): builds c_by_tag,
        # c_by_class, c_by_id, c_present_attrs, and c_by_attr_val with ZERO Tag allocations!
        c_by_tag = defaultdict(list)
        c_by_class = defaultdict(list)
        c_by_id = defaultdict(list)
        c_by_attr_val = {}
        c_present_attrs = set()
        add_attr = c_present_attrs.add
        bav_get = c_by_attr_val.get
        idx_all = _INDEXED_ALL_ATTRS
        n_tags = 0
        if c_root is not None:
            for el in c_root.iter(tag=etree.Element):
                n_tags += 1
                tg = el.tag
                c_by_tag[tg].append(el)
                items = el.items()
                if items:
                    for k, v in items:
                        add_attr(k)
                        if k in idx_all and v:
                            if k == "class":
                                if " " not in v and "\t" not in v and "\n" not in v:
                                    c_by_class[v].append(el)
                                else:
                                    for c in v.split():
                                        cl = c_by_class[c]
                                        if not cl or cl[-1] is not el:
                                            cl.append(el)
                            elif k == "id":
                                c_by_id[v].append(el)
                            else:
                                cm = bav_get(k)
                                if cm is None:
                                    c_by_attr_val[k] = cm = defaultdict(list)
                                if k == "rel" and (tg == "a" or tg == "link" or tg == "area"):
                                    vs = v.split()
                                    for item in vs:
                                        al = cm[item]
                                        if not al or al[-1] is not el:
                                            al.append(el)
                                    if len(vs) > 1:
                                        joined = " ".join(vs)
                                        al = cm[joined]
                                        if not al or al[-1] is not el:
                                            al.append(el)
                                else:
                                    cm[v].append(el)

        c_by_tag.default_factory = None
        c_by_class.default_factory = None
        c_by_id.default_factory = None
        for cm in c_by_attr_val.values():
            cm.default_factory = None

        self._c_by_tag = c_by_tag
        self._c_by_class = c_by_class
        self._c_by_id = c_by_id
        self._c_by_attr_cache = {}
        self._c_has_attr_cache = {}
        self._c_present_attrs = c_present_attrs
        self._c_by_attr_val = c_by_attr_val
        self._n_tags = n_tags
        self._has_pws = ("pre" in c_by_tag) or ("textarea" in c_by_tag)
        self._has_sc_anc = ("template" in c_by_tag) or ("rt" in c_by_tag) or ("rp" in c_by_tag)
        self._all_tags = None
        self._dead_all_ids = None
        self.by_tag = _LazyTagMap(soup, c_by_tag)
        self.by_tag_lower = self.by_tag
        self.by_class = _LazyClassMap(soup, c_by_class)
        self.by_id = _LazyIdMap(soup, c_by_id)
        self._by_attr = _LazyAttrMap(self, soup)
        self._by_attr_lower = self._by_attr
        self._has_upper_attr = False
        self.by_attr_val = _LazyAttrValMap(soup, self)
        self._in_template = None
        self._corr_string_parents = None
        self._star_string_parents = None
        self._manuscript_parents = None
        self._tag_pos = None
        self._head_idx_cache = None
        self._class_names_str = None
        self._class_names_lower = None
        self._id_names_str = None
        self._id_names_lower = None

    def _get_c_by_attr_val(self, attr):
        """Return `{val: [c_el, ...]}` for `attr` (pre-populated in single-pass `__init__`)."""
        return self._c_by_attr_val.get(attr, _EMPTY_DICT)

    def _has_c_attr(self, attr):
        """O(1) check whether any C element in `c_root` has attribute `attr`."""
        pa = self._c_present_attrs
        if pa is not None:
            return attr in pa
        cached = self._c_has_attr_cache.get(attr)
        if cached is not None:
            return cached
        res_list = self._c_by_attr_cache.get(attr)
        if res_list is not None:
            ans = bool(res_list)
            self._c_has_attr_cache[attr] = ans
            return ans
        if attr.isascii() and not self._soup.raw_might_contain_ci(attr.lower().encode("ascii")):
            self._c_by_attr_cache[attr] = ()
            self._c_has_attr_cache[attr] = False
            return False
        c_root = self._c_root
        if c_root is None:
            self._c_has_attr_cache[attr] = False
            return False
        xp = _XP_HAS_ATTR_CACHE.get(attr)
        if xp is None:
            if _VALID_NCNAME_RE.match(attr):
                xp = etree.XPath(f"boolean(descendant-or-self::*[@{attr}])")
                _XP_HAS_ATTR_CACHE[attr] = xp
            else:
                ans = any(attr in el.attrib for el in c_root.iter(tag=etree.Element))
                self._c_has_attr_cache[attr] = ans
                return ans
        ans = bool(xp(c_root))
        if not ans:
            self._c_by_attr_cache[attr] = ()
        self._c_has_attr_cache[attr] = ans
        return ans

    def _get_c_by_attr(self, attr):
        """Return raw C `_Element` list (or empty tuple) having attribute `attr`, lazily cached."""
        pa = self._c_present_attrs
        if pa is not None and attr not in pa:
            return ()
        res = self._c_by_attr_cache.get(attr)
        if res is not None:
            return res
        if pa is None and attr.isascii() and not self._soup.raw_might_contain_ci(attr.lower().encode("ascii")):
            self._c_by_attr_cache[attr] = ()
            return ()
        c_root = self._c_root
        if c_root is None:
            self._c_by_attr_cache[attr] = ()
            return ()
        xp = _XP_ATTR_CACHE.get(attr)
        if xp is None:
            if _VALID_NCNAME_RE.match(attr):
                xp = etree.XPath(f"descendant-or-self::*[@{attr}]")
                _XP_ATTR_CACHE[attr] = xp
            else:
                res = [el for el in c_root.iter(tag=etree.Element) if attr in el.attrib]
                self._c_by_attr_cache[attr] = res
                return res
        res = xp(c_root)
        self._c_by_attr_cache[attr] = res
        return res

    @property
    def all_tags(self):
        at = self._all_tags
        if at is None:
            c_root = self._c_root
            if c_root is None:
                at = []
            else:
                wrap = self._soup._wrap_c
                at = [wrap(el) for el in c_root.iter(tag=etree.Element)]
            self._all_tags = at
        return at

    @property
    def half_all_tags(self):
        return self._n_tags >> 1

    @property
    def by_attr(self):
        return self._by_attr

    @property
    def by_attr_lower(self):
        return self._by_attr_lower

    @property
    def tag_pos(self):
        pos = self._tag_pos
        if pos is None:
            pos = _CTagPosMap(self._soup._id_to_cel)
            self._tag_pos = pos
        return pos

    @property
    def class_names_str(self):
        s = self._class_names_str
        if s is None:
            s = "\x00".join(self._c_by_class) if self._c_by_class else ""
            self._class_names_str = s
        return s

    @property
    def class_names_lower(self):
        s = self._class_names_lower
        if s is None:
            s = self.class_names_str.lower()
            self._class_names_lower = s
        return s

    @property
    def id_names_str(self):
        s = self._id_names_str
        if s is None:
            s = "\x00".join(self._c_by_id) if self._c_by_id else ""
            self._id_names_str = s
        return s

    @property
    def id_names_lower(self):
        s = self._id_names_lower
        if s is None:
            s = self.id_names_str.lower()
            self._id_names_lower = s
        return s

    @property
    def in_template(self):
        it = self._in_template
        if it is None:
            tpls = self._c_by_tag.get("template")
            if not tpls:
                it = frozenset()
            else:
                it = set()
                wrap = self._soup._wrap_c
                _str = str
                for tpl in tpls:
                    for el in tpl.iter():
                        if el is not tpl and type(el.tag) is _str:
                            it.add(id(wrap(el)))
            self._in_template = it
        return it

    def _scan_text_parents(self):
        """Single C `iter()` pass to find `star_string_parents` and `corr_string_parents`."""
        rb = self._soup.raw_bytes_if_safe()
        check_star = True
        check_corr = True
        if rb is not None:
            if b"*" not in rb and b"\xe2\x88\x97" not in rb and b"&#" not in rb and b"&lowast;" not in rb:
                check_star = False
            if not self._soup.raw_might_contain_ci(b"correspond"):
                check_corr = False
            if not check_star and not check_corr:
                self._star_string_parents = ()
                self._corr_string_parents = ()
                return
        stars = []
        corrs = []
        wrap = self._soup._wrap_c
        sc_names = _STRING_CONTAINER_NAMES
        _str = str
        if check_star and check_corr:
            for el in self._c_root.iter():
                tg = el.tag
                if type(tg) is _str and tg not in sc_names:
                    t = el.text
                    if t:
                        if "*" in t or "\u2217" in t:
                            wt = wrap(el)
                            if not stars or stars[-1] is not wt:
                                stars.append(wt)
                        if len(t) >= 10 and ("rr" in t or "RR" in t or "Rr" in t or "rR" in t) and "correspond" in t.lower():
                            wt = wrap(el)
                            if not corrs or corrs[-1] is not wt:
                                corrs.append(wt)
                tl = el.tail
                if tl:
                    p = el.getparent()
                    if p is not None and p.tag not in sc_names:
                        if "*" in tl or "\u2217" in tl:
                            wt = wrap(p)
                            if not stars or stars[-1] is not wt:
                                stars.append(wt)
                        if len(tl) >= 10 and ("rr" in tl or "RR" in tl or "Rr" in tl or "rR" in tl) and "correspond" in tl.lower():
                            wt = wrap(p)
                            if not corrs or corrs[-1] is not wt:
                                corrs.append(wt)
        elif check_star:
            for el in self._c_root.iter():
                tg = el.tag
                if type(tg) is _str and tg not in sc_names:
                    t = el.text
                    if t and ("*" in t or "\u2217" in t):
                        wt = wrap(el)
                        if not stars or stars[-1] is not wt:
                            stars.append(wt)
                tl = el.tail
                if tl and ("*" in tl or "\u2217" in tl):
                    p = el.getparent()
                    if p is not None and p.tag not in sc_names:
                        wt = wrap(p)
                        if not stars or stars[-1] is not wt:
                            stars.append(wt)
        else:
            for el in self._c_root.iter():
                tg = el.tag
                if type(tg) is _str and tg not in sc_names:
                    t = el.text
                    if t and len(t) >= 10 and ("rr" in t or "RR" in t or "Rr" in t or "rR" in t) and "correspond" in t.lower():
                        wt = wrap(el)
                        if not corrs or corrs[-1] is not wt:
                            corrs.append(wt)
                tl = el.tail
                if tl and len(tl) >= 10 and ("rr" in tl or "RR" in tl or "Rr" in tl or "rR" in tl) and "correspond" in tl.lower():
                    p = el.getparent()
                    if p is not None and p.tag not in sc_names:
                        wt = wrap(p)
                        if not corrs or corrs[-1] is not wt:
                            corrs.append(wt)
        self._star_string_parents = stars
        self._corr_string_parents = corrs

    @property
    def star_string_parents(self):
        sp = self._star_string_parents
        if sp is None:
            self._scan_text_parents()
            sp = self._star_string_parents
        return sp

    @property
    def corr_string_parents(self):
        cp = self._corr_string_parents
        if cp is None:
            self._scan_text_parents()
            cp = self._corr_string_parents
        return cp

    @property
    def manuscript_parents(self):
        mp = self._manuscript_parents
        if mp is None:
            rb = self._soup.raw_bytes_if_safe()
            skip = False
            if rb is not None:
                pos = rb.find(b"Manuscript")
                if pos < 0:
                    skip = True
                else:
                    skip = True
                    while pos >= 0:
                        lo = pos - 512 if pos > 512 else 0
                        if b"Open" in rb[lo:pos]:
                            lo2 = pos - 1024 if pos > 1024 else 0
                            if b"View" in rb[lo2:pos]:
                                skip = False
                                break
                        pos = rb.find(b"Manuscript", pos + 10)
            if skip:
                mp = ()
            else:
                mp = []
                wrap = self._soup._wrap_c
                sc_names = _STRING_CONTAINER_NAMES
                _str = str
                for el in self._c_root.iter():
                    tg = el.tag
                    if type(tg) is _str and tg not in sc_names:
                        t = el.text
                        if t and 10 <= len(t) <= 20 and "Manuscript" in t:
                            wt = wrap(el)
                            if not mp or mp[-1] is not wt:
                                mp.append(wt)
                    tl = el.tail
                    if tl and 10 <= len(tl) <= 20 and "Manuscript" in tl:
                        p = el.getparent()
                        if p is not None and p.tag not in sc_names:
                            wt = wrap(p)
                            if not mp or mp[-1] is not wt:
                                mp.append(wt)
            self._manuscript_parents = mp
        return mp

    @property
    def has_manuscript(self):
        return bool(self.manuscript_parents)

    def get_head_index(self, head_tag):
        cache = self._head_idx_cache
        if cache is not None and cache[0] is head_tag:
            return cache[1]
        from parseland_lib.fast_soup import _HeadIndex
        hidx = _HeadIndex(head_tag)
        self._head_idx_cache = (head_tag, hidx)
        return hidx


def _c_idx_remove_cels(c_idx, removed_cels):
    """Incrementally remove `removed_cels` (set of C `_Element`s) from `_CSoupIndex`."""
    aff_tags = set()
    aff_classes = set()
    aff_ids = set()
    aff_attr_vals = set()
    idx_attrs = _INDEXED_VAL_ATTRS
    for cel in removed_cels:
        tg = cel.tag
        aff_tags.add(tg)
        items = cel.items()
        if items:
            for k, v in items:
                if not v:
                    continue
                if k == "class":
                    if " " not in v and "\t" not in v and "\n" not in v:
                        aff_classes.add(v)
                    else:
                        aff_classes.update(v.split())
                elif k == "id":
                    aff_ids.add(v)
                elif k in idx_attrs:
                    if k == "rel" and (tg == "a" or tg == "link" or tg == "area"):
                        vs = v.split()
                        for item in vs:
                            aff_attr_vals.add((k, item))
                        if len(vs) > 1:
                            aff_attr_vals.add((k, " ".join(vs)))
                    else:
                        aff_attr_vals.add((k, v))

    c_bt = c_idx._c_by_tag
    bt_cache = c_idx.by_tag._cache
    for tg in aff_tags:
        lst = c_bt.get(tg)
        if lst is not None:
            nl = [x for x in lst if x not in removed_cels]
            if nl:
                c_bt[tg] = nl
            else:
                c_bt.pop(tg, None)
        bt_cache.pop(tg, None)

    if aff_classes:
        c_bc = c_idx._c_by_class
        bc_wrap = c_idx.by_class._wrapped
        for c in aff_classes:
            lst = c_bc.get(c)
            if lst is not None:
                nl = [x for x in lst if x not in removed_cels]
                if nl:
                    c_bc[c] = nl
                else:
                    c_bc.pop(c, None)
            bc_wrap.pop(c, None)
        c_idx._class_names_str = None
        c_idx._class_names_lower = None

    if aff_ids:
        c_bi = c_idx._c_by_id
        bi_wrap = c_idx.by_id._wrapped
        for iv in aff_ids:
            lst = c_bi.get(iv)
            if lst is not None:
                nl = [x for x in lst if x not in removed_cels]
                if nl:
                    c_bi[iv] = nl
                else:
                    c_bi.pop(iv, None)
            bi_wrap.pop(iv, None)
        c_idx._id_names_str = None
        c_idx._id_names_lower = None

    if c_idx._c_by_attr_cache:
        c_idx._c_by_attr_cache.clear()
    if c_idx._c_has_attr_cache:
        c_idx._c_has_attr_cache.clear()
    c_idx._c_present_attrs = None
    if c_idx._by_attr._cache:
        c_idx._by_attr._cache.clear()

    if aff_attr_vals:
        c_bav = c_idx._c_by_attr_val
        bav_wrap = c_idx.by_attr_val._wrapped
        for pk in aff_attr_vals:
            k, v = pk
            cm = c_bav.get(k)
            if cm is not None:
                lst = cm.get(v)
                if lst is not None:
                    nl = [x for x in lst if x not in removed_cels]
                    if nl:
                        cm[v] = nl
                    else:
                        cm.pop(v, None)
                if not cm:
                    c_bav.pop(k, None)
            bav_wrap.pop(pk, None)

    c_idx._n_tags = max(0, c_idx._n_tags - len(removed_cels))
    c_idx._has_pws = ("pre" in c_bt) or ("textarea" in c_bt)
    c_idx._has_sc_anc = ("template" in c_bt) or ("rt" in c_bt) or ("rp" in c_bt)
    c_idx._all_tags = None
    c_idx._head_idx_cache = None
    c_idx._tag_pos = None
    c_idx._in_template = None
    c_idx._corr_string_parents = None
    c_idx._star_string_parents = None
    c_idx._manuscript_parents = None


def c_fast_extract_leaves(soup, to_extract, new_str_cache=None):
    """Extract leaf/subtree tags directly from `soup._c_root` without full BS4 materialization,
    updating `_CSoupIndex` incrementally in place."""
    c_to_tag = soup._c_to_tag
    c_idx = soup._c_idx
    c_root = soup._c_root
    removed_cels = set()
    add_rem = removed_cels.add
    seen = set()

    for el in to_extract:
        eid = id(el)
        if eid in seen:
            continue
        seen.add(eid)
        ed = el.__dict__
        ce = ed.get("_c_el")
        if ce is None or ce is c_root:
            # Non-C tag or root element: fall back to full materialization
            materialize_c_soup(soup)
            soup._fast_extract_leaves(to_extract, new_str_cache=new_str_cache)
            return
        cp = ce.getparent()
        if cp is None:
            ed["parent"] = None
            continue

        # Collect ce and all its descendant elements for incremental index removal
        add_rem(ce)
        if len(ce) > 0:
            for desc in ce.iter(tag=etree.Element):
                add_rem(desc)

        # Preserve ce.tail in C DOM
        tl = ce.tail
        if tl:
            prev = ce.getprevious()
            if prev is not None:
                prev.tail = (prev.tail or "") + tl
            else:
                cp.text = (cp.text or "") + tl
            ce.tail = None

        # If parent Tag already had _ch materialized, remove `el` from parent._ch too
        ptag = c_to_tag.get(cp)
        if ptag is not None:
            pch = ptag.__dict__.get("_ch")
            if pch is not None:
                for i, c in enumerate(pch):
                    if c is el:
                        del pch[i]
                        break

        cp.remove(ce)
        ed["parent"] = None
        ed.pop("next_sibling", None)
        ed.pop("previous_sibling", None)
        ed.pop("next_element", None)
        ed.pop("previous_element", None)

    if not removed_cels:
        return

    if c_idx is not None:
        _c_idx_remove_cels(c_idx, removed_cels)

    soup._str_cache = new_str_cache
    soup._cache.clear()
    soup._gen += 1
    soup._extract_ops += 1


def c_fast_clear_tag(soup, tag, decompose=False):
    """Clear children (and text) of a C-backed `tag` directly on `soup._c_root` without
    full BS4 materialization, updating `_CSoupIndex` incrementally in place.
    Returns True if handled in C mode, False if caller should run fallback."""
    td = tag.__dict__
    ce = td.get("_c_el")
    if ce is None:
        return False

    has_children = len(ce) > 0
    has_text = bool(ce.text)
    ch = td.get("_ch")
    if not has_children and not has_text and not ch:
        return True

    c_to_tag = soup._c_to_tag
    c_idx = soup._c_idx
    removed_cels = set()
    add_rem = removed_cels.add
    direct_children = list(ce) if has_children else ()
    if direct_children:
        for child in direct_children:
            if type(child.tag) is str:
                add_rem(child)
                if len(child) > 0:
                    for desc in child.iter(tag=etree.Element):
                        add_rem(desc)
            ce.remove(child)
            child.tail = None
    ce.text = None

    items = None
    if ch is not None:
        items = list(ch)
        ch.clear()

    if decompose:
        for cel in removed_cels:
            wt = c_to_tag.pop(cel, None)
            if wt is not None:
                wt.__dict__.clear()
                wt.contents = []
                wt._decomposed = True
        if items:
            for c in items:
                if type(c) is not str:
                    c.__dict__.clear()
                    c.contents = []
                    c._decomposed = True
    else:
        for child in direct_children:
            wt = c_to_tag.get(child)
            if wt is not None:
                wd = wt.__dict__
                wd["parent"] = None
                wd.pop("next_sibling", None)
                wd.pop("previous_sibling", None)
                wd.pop("next_element", None)
                wd.pop("previous_element", None)
        if items:
            for c in items:
                if type(c) is not str:
                    c.parent = None

    if removed_cels and c_idx is not None:
        _c_idx_remove_cels(c_idx, removed_cels)

    soup._str_cache = None
    soup._cache.clear()
    soup._gen += 1
    soup._extract_ops += 1
    return True


_VOID_TAGS = frozenset((
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
))
_CDATA_TAGS = frozenset(("script", "style"))


def _fast_decode_c_html(soup):
    """Serialize a C-mode IndexedSoup directly from `soup._c_root` matching BS4 `decode()`
    byte-for-byte, without wrapping BS4 Tags or materializing `_ch`."""
    c_root = soup._c_root
    if c_root is None:
        return ""
    pieces = []
    append = pieces.append
    _str = str
    _list = list
    _tuple = tuple
    _CDATA = _CDATA_TAGS
    _VOID = _VOID_TAGS
    _PWS = _PRESERVE_WS
    _TAG_CD = _TAG_CDATA
    _RARE_CD = _RARE_UNIV_CDATA
    _CMT = _etree_Comment
    _PI = _etree_PI
    _nw = _norm_ws
    _AttrCharset = (CharsetMetaAttributeValue, ContentMetaAttributeValue)
    c_to_tag = soup._c_to_tag
    c_to_tag_get = c_to_tag.get if c_to_tag else None

    # Leading siblings + Doctype
    prevs = []
    cur = c_root.getprevious()
    while cur is not None:
        prevs.append(cur)
        cur = cur.getprevious()
    if prevs:
        prevs.reverse()

    dt_str = None
    if _c_has_doctype_in_raw(soup):
        di = c_root.getroottree().docinfo
        if di.doctype:
            dt_obj = Doctype.for_name_and_ids(di.root_name, di.public_id, di.system_url)
            dt_str = dt_obj.PREFIX + dt_obj + dt_obj.SUFFIX

    dt_emitted = False
    for node in prevs:
        nt = node.tag
        if nt is _PI:
            pi_s = _nw((node.target or "") + " " + (node.text or ""), False)
            append("<?" + pi_s + ">")
        elif nt is _CMT:
            if dt_str is not None and not dt_emitted:
                append(dt_str)
                dt_emitted = True
            append("<!--" + _nw(node.text or "", False) + "-->")
    if dt_str is not None and not dt_emitted:
        append(dt_str)

    def _emit_bs4_attrs(attrs):
        for k, v in (attrs.items() if len(attrs) == 1 else sorted(attrs.items())):
            if v is None:
                append(" " + (k if type(k) is _str else _str(k)))
            else:
                tv = type(v)
                if tv is _str:
                    val = v
                elif tv is _list or tv is _tuple:
                    val = " ".join(v)
                elif isinstance(v, _AttrCharset):
                    val = v.encode("utf-8")
                else:
                    val = _str(v)
                if "&" in val:
                    val = val.replace("&", "&amp;")
                if "<" in val:
                    val = val.replace("<", "&lt;")
                if ">" in val:
                    val = val.replace(">", "&gt;")
                if '"' not in val:
                    append(f' {k}="{val}"')
                elif "'" not in val:
                    append(f" {k}='{val}'")
                else:
                    val = val.replace('"', "&quot;")
                    append(f' {k}="{val}"')

    def _walk(el, in_pws):
        tg = el.tag
        wt = c_to_tag_get(el) if c_to_tag_get is not None else None
        items = el.items()
        if wt is not None and "attrs" in wt.__dict__:
            attrs = wt.__dict__["attrs"]
            has_attrs = bool(attrs)
        else:
            attrs = None
            has_attrs = bool(items)

        n_ch = len(el)
        txt = el.text
        child_pws = in_pws or (tg in _PWS)
        in_cdata = tg in _CDATA

        if not has_attrs:
            if n_ch == 0 and not txt:
                append("<" + tg + "/>" if tg in _VOID else "<" + tg + "></" + tg + ">")
                return
            if n_ch == 0:
                t = txt if child_pws else _nw(txt, False)
                if not in_cdata:
                    if "&" in t:
                        t = t.replace("&", "&amp;")
                    if "<" in t:
                        t = t.replace("<", "&lt;")
                    if ">" in t:
                        t = t.replace(">", "&gt;")
                append("<" + tg + ">" + t + "</" + tg + ">")
                return
            append("<" + tg + ">")
        else:
            append("<" + tg)
            if attrs is not None:
                _emit_bs4_attrs(attrs)
            elif tg == "meta":
                _emit_bs4_attrs(_convert_c_attrs(tg, el.attrib))
            else:
                if len(items) > 1:
                    items.sort()
                tcd = _TAG_CD.get(tg)
                for k, v in items:
                    if v is None:
                        append(" " + k)
                        continue
                    if k == "class" or k in _RARE_CD or (tcd is not None and k in tcd):
                        if v and ("  " in v or "\t" in v or "\n" in v or "\r" in v or v[0] <= " " or v[-1] <= " "):
                            v = " ".join(v.split())
                    if "&" in v:
                        v = v.replace("&", "&amp;")
                    if "<" in v:
                        v = v.replace("<", "&lt;")
                    if ">" in v:
                        v = v.replace(">", "&gt;")
                    if '"' not in v:
                        append(f' {k}="{v}"')
                    elif "'" not in v:
                        append(f" {k}='{v}'")
                    else:
                        v = v.replace('"', "&quot;")
                        append(f' {k}="{v}"')
            if n_ch == 0 and not txt:
                append("/>" if tg in _VOID else "></" + tg + ">")
                return
            if n_ch == 0:
                t = txt if child_pws else _nw(txt, False)
                if not in_cdata:
                    if "&" in t:
                        t = t.replace("&", "&amp;")
                    if "<" in t:
                        t = t.replace("<", "&lt;")
                    if ">" in t:
                        t = t.replace(">", "&gt;")
                append(">" + t + "</" + tg + ">")
                return
            append(">")

        if txt:
            t = txt if child_pws else _nw(txt, False)
            if not in_cdata:
                if "&" in t:
                    t = t.replace("&", "&amp;")
                if "<" in t:
                    t = t.replace("<", "&lt;")
                if ">" in t:
                    t = t.replace(">", "&gt;")
            append(t)
        for ch in el:
            ct = ch.tag
            if type(ct) is _str:
                _walk(ch, child_pws)
            elif ct is _CMT:
                ct_txt = ch.text or ""
                if not child_pws:
                    ct_txt = _nw(ct_txt, False)
                append("<!--" + ct_txt + "-->")
            elif ct is _PI:
                pi_s = (ch.target or "") + " " + (ch.text or "")
                if not child_pws:
                    pi_s = _nw(pi_s, False)
                append("<?" + pi_s + ">")
            tl = ch.tail
            if tl:
                t = tl if child_pws else _nw(tl, False)
                if not in_cdata:
                    if "&" in t:
                        t = t.replace("&", "&amp;")
                    if "<" in t:
                        t = t.replace("<", "&lt;")
                    if ">" in t:
                        t = t.replace(">", "&gt;")
                append(t)
        append("</" + tg + ">")

    try:
        _walk(c_root, False)
    except (RecursionError, _FallbackDecode):
        return None

    # Trailing siblings after c_root
    cur = c_root.getnext()
    while cur is not None:
        nt = cur.tag
        if nt is _CMT:
            append("<!--" + _nw(cur.text or "", False) + "-->")
        elif nt is _PI:
            pi_s = _nw((cur.target or "") + " " + (cur.text or ""), False)
            append("<?" + pi_s + ">")
        cur = cur.getnext()

    return "".join(pieces)


class _FallbackDecode(Exception):
    pass


def materialize_c_soup(soup):
    """Convert a C-mode `IndexedSoup` into a fully materialized BS4 `IndexedSoup` tree,
    preserving exact `Tag` object identity for every already-wrapped element in `soup._c_to_tag`."""
    if not soup._c_mode:
        return
    c_root = soup._c_root
    soup._c_mode = False
    if c_root is None:
        soup.__dict__.setdefault("_ch", [])
        soup._c_idx = None
        return

    # Materialize root _ch if not already done
    if "_ch" not in soup.__dict__:
        _materialize_root_ch(soup)

    wrap = soup._wrap_c
    _str = str
    pws_names = _PRESERVE_WS
    sc_get = _STRING_CONTAINERS.get

    # Iterative DFS to materialize every C element's `_ch` and `parent`
    # Stack items: (c_el, tag, in_pws, sc_cls)
    root_tag = wrap(c_root)
    root_tag.__dict__["parent"] = soup
    stack = [(c_root, root_tag, c_root.tag in pws_names, sc_get(c_root.tag))]
    while stack:
        cel, tag, in_pws, sc_cls = stack.pop()
        td = tag.__dict__
        td.pop("_c_el", None)
        td.pop("_c_soup", None)
        if "attrs" not in td:
            td["attrs"] = _convert_c_attrs(cel.tag, cel.attrib)
        already_ch = "_ch" in td
        if already_ch:
            # Still need to recurse into C children that aren't materialized yet
            for child in cel:
                ct = child.tag
                if type(ct) is _str:
                    ctag = wrap(child)
                    ctag.__dict__.setdefault("parent", tag)
                    stack.append((child, ctag, in_pws or (ct in pws_names), sc_cls or sc_get(ct)))
            continue

        ch = []
        append = ch.append
        t = cel.text
        if t:
            nt = _norm_ws(t, in_pws)
            if sc_cls is None:
                append(nt)
            else:
                o = _str_new(sc_cls, nt)
                o.parent = tag
                append(o)
        for child in cel:
            ct = child.tag
            if type(ct) is _str:
                ctag = wrap(child)
                ctag.__dict__["parent"] = tag
                append(ctag)
                stack.append((child, ctag, in_pws or (ct in pws_names), sc_cls or sc_get(ct)))
            elif ct is _etree_Comment:
                cm = _str_new(Comment, _norm_ws(child.text or "", in_pws))
                cm.parent = tag
                append(cm)
            elif ct is _etree_PI:
                pi_s = (child.target or "") + " " + (child.text or "")
                pi = _str_new(ProcessingInstruction, _norm_ws(pi_s, in_pws))
                pi.parent = tag
                append(pi)
            tl = child.tail
            if tl:
                ntl = _norm_ws(tl, in_pws)
                if sc_cls is None:
                    append(ntl)
                else:
                    o = _str_new(sc_cls, ntl)
                    o.parent = tag
                    append(o)
        td["_ch"] = ch

    # Clear C pointers so all subsequent operations use pure BS4 materialized paths
    soup._c_root = None
    soup._c_idx = None
    soup._c_to_tag.clear()
    soup._id_to_cel.clear()
    soup._idx = None
    soup._pending_rem = None
    # Note: remove _c_el/_c_soup from materialized tags is unnecessary because
    # '_ch' and 'parent' are now in every tag's __dict__ — except fast_tag_get_text/find
    # check `'_ch' not in self.__dict__`, so they automatically use `_ch`!
