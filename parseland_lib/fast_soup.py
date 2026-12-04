from collections import Counter, defaultdict
import functools
import re

from bs4 import BeautifulSoup
from bs4.builder import ParserRejectedMarkup
from bs4.builder._lxml import LXMLTreeBuilder
from parseland_lib.c_soup import (
    _CSoupIndex,
    _LazyAttrsDescriptor,
    _LazyAttrValMap,
    _LazyChDescriptor,
    _LazyParentDescriptor,
    _STRING_CONTAINER_NAMES,
    _c_all_strings,
    _c_doc_key,
    _c_el_collect_texts,
    _c_el_get_sc_text,
    _c_el_get_text,
    _c_find_strings,
    _c_subtag_find_many,
    _c_subtag_find_one,
    _convert_c_attrs,
    _fast_decode_c_html,
    c_fast_clear_tag,
    c_fast_extract_leaves,
    materialize_c_soup,
    parse_c_html,
)
from bs4.element import (
    AttributeValueWithCharsetSubstitution,
    CData,
    CharsetMetaAttributeValue,
    Comment,
    ContentMetaAttributeValue,
    DEFAULT_OUTPUT_ENCODING,
    Doctype,
    NavigableString,
    PageElement,
    PreformattedString,
    ResultSet,
    RubyParenthesisString,
    RubyTextString,
    Script,
    SoupStrainer,
    Stylesheet,
    Tag,
    TemplateString,
)
from lxml import etree
import soupsieve
from soupsieve.css_match import CSSMatch
from soupsieve.util import ascii_lower as _ascii_lower

# Attributes whose exact values we also index in (attr_lower, value) -> [Tag, ...].
_INDEXED_VAL_ATTRS = frozenset({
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
})

_CDATA_TAGS = frozenset(("script", "style"))


def _fast_decode_html(soup):
    """Fast byte-identical HTML serialization matching BeautifulSoup.decode(
    pretty_print=False, eventual_encoding='utf-8', formatter='minimal', iterator=None)."""
    if soup._c_mode and not soup._c_materialized and soup._c_root is not None:
        res = _fast_decode_c_html(soup)
        if res is not None:
            return res
    pieces = []
    append = pieces.append
    _Tag = Tag
    _NavStr = NavigableString
    _PreStr = PreformattedString
    _AttrCharset = AttributeValueWithCharsetSubstitution
    _CDATA = _CDATA_TAGS
    _str = str
    _list = list
    _tuple = tuple

    def _walk(children, in_cdata):
        for node in children:
            tnode = type(node)
            if tnode is _str or tnode is _NavStr:
                if not in_cdata:
                    if "&" in node:
                        node = node.replace("&", "&amp;")
                    if "<" in node:
                        node = node.replace("<", "&lt;")
                    if ">" in node:
                        node = node.replace(">", "&gt;")
                append(node)
            elif tnode is _Tag:
                if node.hidden:
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        _walk(sub, in_cdata)
                    continue
                name = node.name
                prefix = node.prefix
                qname = (prefix + ":" + name) if prefix else name
                attrs = node.attrs
                sub = node._ch
                if sub is None:
                    sub = node.contents
                if not attrs:
                    if not sub:
                        if node.can_be_empty_element:
                            append("<" + qname + "/>")
                        else:
                            append("<" + qname + "></" + qname + ">")
                    elif len(sub) == 1 and (type(sub[0]) is _str or type(sub[0]) is _NavStr):
                        txt = sub[0]
                        if name not in _CDATA:
                            if "&" in txt:
                                txt = txt.replace("&", "&amp;")
                            if "<" in txt:
                                txt = txt.replace("<", "&lt;")
                            if ">" in txt:
                                txt = txt.replace(">", "&gt;")
                        append("<" + qname + ">" + txt + "</" + qname + ">")
                    else:
                        append("<" + qname + ">")
                        _walk(sub, name in _CDATA)
                        append("</" + qname + ">")
                else:
                    append("<" + qname)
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
                    if not sub:
                        if node.can_be_empty_element:
                            append("/>")
                        else:
                            append("></" + qname + ">")
                    elif len(sub) == 1 and (type(sub[0]) is _str or type(sub[0]) is _NavStr):
                        txt = sub[0]
                        if name not in _CDATA:
                            if "&" in txt:
                                txt = txt.replace("&", "&amp;")
                            if "<" in txt:
                                txt = txt.replace("<", "&lt;")
                            if ">" in txt:
                                txt = txt.replace(">", "&gt;")
                        append(">" + txt + "</" + qname + ">")
                    else:
                        append(">")
                        _walk(sub, name in _CDATA)
                        append("</" + qname + ">")
            elif isinstance(node, _PreStr):
                append(node.PREFIX + node + node.SUFFIX)
            elif isinstance(node, _NavStr):
                p, s = node.PREFIX, node.SUFFIX
                if not in_cdata:
                    if "&" in node:
                        node = node.replace("&", "&amp;")
                    if "<" in node:
                        node = node.replace("<", "&lt;")
                    if ">" in node:
                        node = node.replace(">", "&gt;")
                append(p + node + s if (p or s) else node)
            else:
                append(node.output_ready("minimal"))

    try:
        root_ch = soup._ch
        if root_ch is None:
            root_ch = soup.contents
        _walk(root_ch, False)
    except RecursionError:
        return BeautifulSoup.decode(soup)
    return "".join(pieces)


def _fast_decode_html_pair(soup, skip_ids):
    """Single-pass HTML serialization returning `(full_html, without_skip_ids_html)`.
    Byte-identical to `(str(soup_before_extract), str(soup_after_extract))`."""
    full_pieces = []
    clean_pieces = []
    f_append = full_pieces.append
    c_append = clean_pieces.append
    _Tag = Tag
    _NavStr = NavigableString
    _PreStr = PreformattedString
    _AttrCharset = AttributeValueWithCharsetSubstitution
    _CDATA = _CDATA_TAGS
    _str = str
    _list = list
    _tuple = tuple

    def _walk(children, in_cdata, skipping):
        for node in children:
            tnode = type(node)
            if tnode is _str or tnode is _NavStr:
                if not in_cdata:
                    if "&" in node:
                        node = node.replace("&", "&amp;")
                    if "<" in node:
                        node = node.replace("<", "&lt;")
                    if ">" in node:
                        node = node.replace(">", "&gt;")
                f_append(node)
                if not skipping:
                    c_append(node)
            elif tnode is _Tag:
                node_skip = skipping or (id(node) in skip_ids)
                if node.hidden:
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        _walk(sub, in_cdata, node_skip)
                    continue
                name = node.name
                prefix = node.prefix
                qname = (prefix + ":" + name) if prefix else name
                attrs = node.attrs
                sub = node._ch
                if sub is None:
                    sub = node.contents
                if not attrs:
                    if not sub:
                        tok = ("<" + qname + "/>") if node.can_be_empty_element else ("<" + qname + "></" + qname + ">")
                        f_append(tok)
                        if not node_skip:
                            c_append(tok)
                    elif len(sub) == 1 and (type(sub[0]) is _str or type(sub[0]) is _NavStr):
                        txt = sub[0]
                        if name not in _CDATA:
                            if "&" in txt:
                                txt = txt.replace("&", "&amp;")
                            if "<" in txt:
                                txt = txt.replace("<", "&lt;")
                            if ">" in txt:
                                txt = txt.replace(">", "&gt;")
                        tok = "<" + qname + ">" + txt + "</" + qname + ">"
                        f_append(tok)
                        if not node_skip:
                            c_append(tok)
                    else:
                        tok_o = "<" + qname + ">"
                        tok_c = "</" + qname + ">"
                        f_append(tok_o)
                        if not node_skip:
                            c_append(tok_o)
                        _walk(sub, name in _CDATA, node_skip)
                        f_append(tok_c)
                        if not node_skip:
                            c_append(tok_c)
                else:
                    tok_o = "<" + qname
                    f_append(tok_o)
                    if not node_skip:
                        c_append(tok_o)
                    for k, v in (attrs.items() if len(attrs) == 1 else sorted(attrs.items())):
                        if v is None:
                            atok = " " + (k if type(k) is _str else _str(k))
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
                                atok = f' {k}="{val}"'
                            elif "'" not in val:
                                atok = f" {k}='{val}'"
                            else:
                                val = val.replace('"', "&quot;")
                                atok = f' {k}="{val}"'
                        f_append(atok)
                        if not node_skip:
                            c_append(atok)
                    if not sub:
                        tok = "/>" if node.can_be_empty_element else ("></" + qname + ">")
                        f_append(tok)
                        if not node_skip:
                            c_append(tok)
                    elif len(sub) == 1 and (type(sub[0]) is _str or type(sub[0]) is _NavStr):
                        txt = sub[0]
                        if name not in _CDATA:
                            if "&" in txt:
                                txt = txt.replace("&", "&amp;")
                            if "<" in txt:
                                txt = txt.replace("<", "&lt;")
                            if ">" in txt:
                                txt = txt.replace(">", "&gt;")
                        tok = ">" + txt + "</" + qname + ">"
                        f_append(tok)
                        if not node_skip:
                            c_append(tok)
                    else:
                        tok_c = "</" + qname + ">"
                        f_append(">")
                        if not node_skip:
                            c_append(">")
                        _walk(sub, name in _CDATA, node_skip)
                        f_append(tok_c)
                        if not node_skip:
                            c_append(tok_c)
            elif isinstance(node, _PreStr):
                tok = node.PREFIX + node + node.SUFFIX
                f_append(tok)
                if not skipping:
                    c_append(tok)
            elif isinstance(node, _NavStr):
                p, s = node.PREFIX, node.SUFFIX
                if not in_cdata:
                    if "&" in node:
                        node = node.replace("&", "&amp;")
                    if "<" in node:
                        node = node.replace("<", "&lt;")
                    if ">" in node:
                        node = node.replace(">", "&gt;")
                tok = p + node + s if (p or s) else node
                f_append(tok)
                if not skipping:
                    c_append(tok)
            else:
                tok = node.output_ready("minimal")
                f_append(tok)
                if not skipping:
                    c_append(tok)

    try:
        root_ch = soup._ch
        if root_ch is None:
            root_ch = soup.contents
        _walk(root_ch, False, False)
    except RecursionError:
        return None, None
    return "".join(full_pieces), "".join(clean_pieces)


_VOID_TAGS = frozenset((
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
))
_etree_tostring = etree.tostring


def _fast_decode_c_filtered_cels(
    soup,
    cleared_cels,
    kept_cels=None,
    href_cels=None,
    script_cels=None,
    c_nodes=None,
):
    """C-native filtered HTML serialization operating directly on raw C `_Element`s."""
    if c_nodes is not None:
        if not cleared_cels and not kept_cels and not href_cels and not script_cels:
            try:
                return "".join(
                    _etree_tostring(cel, encoding="unicode", method="html", with_tail=False)
                    for cel in c_nodes
                )
            except (RecursionError, ValueError):
                return None

    c_root = soup._c_root if soup is not None else None
    if c_nodes is None and c_root is None:
        return None

    sort_cels = None
    idx = soup._index if soup is not None else None
    if idx is not None and "openaccess-articleheadercontainer" in idx.class_names_lower:
        sc = set()
        for el in idx._c_by_tag.get("div", ()):
            if len(el.attrib) > 1:
                cv = el.get("class")
                if cv and "openaccess-articleheadercontainer" in cv.lower():
                    sc.add(el)
        if sc:
            sort_cels = sc

    if c_nodes is None and not cleared_cels and not href_cels and not script_cels and not sort_cels:
        try:
            return _etree_tostring(c_root, encoding="unicode", method="html", with_tail=False)
        except (RecursionError, ValueError):
            return None

    dirty_anc = set()
    add_da = dirty_anc.add
    for group in (cleared_cels, href_cels, script_cels, sort_cels):
        if group:
            for cel in group:
                p = cel.getparent()
                while p is not None and p not in dirty_anc:
                    add_da(p)
                    p = p.getparent()

    pieces = []
    append = pieces.append
    _CDATA = _CDATA_TAGS
    _VOID = _VOID_TAGS
    _str = str
    _has_cleared = bool(cleared_cels)
    _has_kept = bool(kept_cels)
    _has_href = bool(href_cels)
    _has_script = bool(script_cels)
    _has_sort = bool(sort_cels)

    def _esc_txt(s):
        if "&" in s:
            s = s.replace("&", "&amp;")
        if "<" in s:
            s = s.replace("<", "&lt;")
        if ">" in s:
            s = s.replace(">", "&gt;")
        return s

    def _walk_c(el, is_root=False):
        if _has_cleared and el in cleared_cels:
            tg = el.tag
            if _has_kept and el in kept_cels:
                append("<" + tg + ">")
                for st in kept_cels[el]:
                    append("<p>" + _esc_txt(st) + "</p>")
                append("</" + tg + ">")
            else:
                append("<" + tg + "/>")
            return
        sc_ov = script_cels.get(el) if _has_script else None
        hr_ov = href_cels.get(el) if _has_href else None
        is_sort = _has_sort and el in sort_cels
        if sc_ov is None and hr_ov is None and not is_sort and el not in dirty_anc:
            append(_etree_tostring(el, encoding="unicode", method="html", with_tail=not is_root))
            return
        tg = el.tag
        append("<" + tg)
        attrib = el.attrib
        if attrib:
            items = sorted(attrib.items()) if is_sort else attrib.items()
            for k, v in items:
                if hr_ov is not None and k == "href":
                    v = hr_ov
                if v is None:
                    append(" " + k)
                else:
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
        if sc_ov is not None:
            append(">" + sc_ov + "</" + tg + ">")
        elif len(el) == 0 and not el.text:
            append("/>" if tg in _VOID else "></" + tg + ">")
        else:
            append(">")
            in_cdata = tg in _CDATA
            txt = el.text
            if txt:
                append(txt if in_cdata else _esc_txt(txt))
            for ch in el:
                if type(ch.tag) is _str:
                    _walk_c(ch, False)
                else:
                    append(_etree_tostring(ch, encoding="unicode", method="html", with_tail=True))
            append("</" + tg + ">")
        if not is_root:
            tl = el.tail
            if tl:
                append(_esc_txt(tl))

    try:
        if c_nodes is not None:
            for cel in c_nodes:
                _walk_c(cel, True)
        else:
            _walk_c(c_root, True)
    except (RecursionError, ValueError):
        return None
    return "".join(pieces)


def _fast_decode_c_filtered(
    soup,
    cleared_ids,
    kept_by_id=None,
    href_overrides=None,
    script_overrides=None,
    nodes=None,
):
    """C-native filtered HTML serialization using libxml2 `etree.tostring` for all untouched subtrees."""
    if nodes is not None:
        c_nodes = []
        node_soup = soup
        for n in nodes:
            d = n.__dict__
            cel = d.get("_c_el")
            if cel is None:
                return None
            if node_soup is None:
                node_soup = d.get("_c_soup")
            if node_soup is not None and not node_soup._c_mode:
                return None
            c_nodes.append(cel)
        if not cleared_ids and not kept_by_id and not href_overrides and not script_overrides:
            return _fast_decode_c_filtered_cels(node_soup, (), None, None, None, c_nodes=c_nodes)
        if node_soup is None:
            return None
        id_to_cel = node_soup._id_to_cel
        cleared_cels = {id_to_cel[i] for i in cleared_ids if i in id_to_cel} if cleared_ids else set()
        kept_cels = {id_to_cel[i]: v for i, v in kept_by_id.items() if i in id_to_cel} if kept_by_id else None
        href_cels = {id_to_cel[i]: v for i, v in href_overrides.items() if i in id_to_cel} if href_overrides else None
        script_cels = {id_to_cel[i]: v for i, v in script_overrides.items() if i in id_to_cel} if script_overrides else None
        return _fast_decode_c_filtered_cels(node_soup, cleared_cels, kept_cels, href_cels, script_cels, c_nodes=c_nodes)

    if soup._c_root is None:
        return None
    id_to_cel = soup._id_to_cel
    cleared_cels = {id_to_cel[i] for i in cleared_ids if i in id_to_cel} if cleared_ids else set()
    kept_cels = {id_to_cel[i]: v for i, v in kept_by_id.items() if i in id_to_cel} if kept_by_id else None
    href_cels = {id_to_cel[i]: v for i, v in href_overrides.items() if i in id_to_cel} if href_overrides else None
    script_cels = {id_to_cel[i]: v for i, v in script_overrides.items() if i in id_to_cel} if script_overrides else None
    return _fast_decode_c_filtered_cels(soup, cleared_cels, kept_cels, href_cels, script_cels)


def _fast_decode_html_filtered(
    soup,
    cleared_ids,
    kept_by_id=None,
    href_overrides=None,
    script_overrides=None,
    nodes=None,
):
    """Fast filtered HTML serialization matching `page_potential_license_text` after
    clearing `cleared_ids` (including their `tail` text), inserting `kept_by_id` `<p>`
    statements, rewriting `href_overrides`, and replacing `script_overrides` text."""
    if nodes is not None or (soup is not None and soup._c_mode and not soup._c_materialized):
        res = _fast_decode_c_filtered(
            soup, cleared_ids, kept_by_id, href_overrides, script_overrides, nodes
        )
        if res is not None:
            return res
    pieces = []
    append = pieces.append
    _Tag = Tag
    _NavStr = NavigableString
    _PreStr = PreformattedString
    _AttrCharset = AttributeValueWithCharsetSubstitution
    _CDATA = _CDATA_TAGS
    _str = str
    _list = list
    _tuple = tuple
    _has_cleared = bool(cleared_ids)
    _has_kept = bool(kept_by_id)
    _has_href = bool(href_overrides)
    _has_script = bool(script_overrides)

    def _walk(children, in_cdata):
        skip_tail = False
        for node in children:
            tnode = type(node)
            if tnode is _str or tnode is _NavStr:
                if skip_tail:
                    continue
                if not in_cdata:
                    if "&" in node:
                        node = node.replace("&", "&amp;")
                    if "<" in node:
                        node = node.replace("<", "&lt;")
                    if ">" in node:
                        node = node.replace(">", "&gt;")
                append(node)
            elif tnode is _Tag:
                skip_tail = False
                if node.hidden:
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        _walk(sub, in_cdata)
                    continue
                nid = id(node)
                name = node.name
                prefix = node.prefix
                qname = (prefix + ":" + name) if prefix else name
                if _has_cleared and nid in cleared_ids:
                    skip_tail = True
                    if _has_kept and nid in kept_by_id:
                        append("<" + qname + ">")
                        for st in kept_by_id[nid]:
                            if "&" in st:
                                st = st.replace("&", "&amp;")
                            if "<" in st:
                                st = st.replace("<", "&lt;")
                            if ">" in st:
                                st = st.replace(">", "&gt;")
                            append("<p>" + st + "</p>")
                        append("</" + qname + ">")
                    else:
                        append("<" + qname + "/>")
                    continue
                attrs = node.attrs
                sub = node._ch
                if sub is None:
                    sub = node.contents
                sc_override = script_overrides.get(nid) if _has_script else None
                hr_override = href_overrides.get(nid) if _has_href else None
                if not attrs:
                    if sc_override is not None:
                        append("<" + qname + ">" + sc_override + "</" + qname + ">")
                    elif not sub:
                        if node.can_be_empty_element:
                            append("<" + qname + "/>")
                        else:
                            append("<" + qname + "></" + qname + ">")
                    elif len(sub) == 1 and (type(sub[0]) is _str or type(sub[0]) is _NavStr):
                        txt = sub[0]
                        if name not in _CDATA:
                            if "&" in txt:
                                txt = txt.replace("&", "&amp;")
                            if "<" in txt:
                                txt = txt.replace("<", "&lt;")
                            if ">" in txt:
                                txt = txt.replace(">", "&gt;")
                        append("<" + qname + ">" + txt + "</" + qname + ">")
                    else:
                        append("<" + qname + ">")
                        _walk(sub, name in _CDATA)
                        append("</" + qname + ">")
                else:
                    append("<" + qname)
                    attr_items = (
                        sorted(attrs.items())
                        if (len(attrs) > 1 and name == "div" and "class" in attrs)
                        else attrs.items()
                    )
                    for k, v in attr_items:
                        if hr_override is not None and k == "href":
                            v = hr_override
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
                    if sc_override is not None:
                        append(">" + sc_override + "</" + qname + ">")
                    elif not sub:
                        if node.can_be_empty_element:
                            append("/>")
                        else:
                            append("></" + qname + ">")
                    elif len(sub) == 1 and (type(sub[0]) is _str or type(sub[0]) is _NavStr):
                        txt = sub[0]
                        if name not in _CDATA:
                            if "&" in txt:
                                txt = txt.replace("&", "&amp;")
                            if "<" in txt:
                                txt = txt.replace("<", "&lt;")
                            if ">" in txt:
                                txt = txt.replace(">", "&gt;")
                        append(">" + txt + "</" + qname + ">")
                    else:
                        append(">")
                        _walk(sub, name in _CDATA)
                        append("</" + qname + ">")
            elif isinstance(node, _PreStr):
                skip_tail = False
                append(node.PREFIX + node + node.SUFFIX)
            elif isinstance(node, _NavStr):
                if skip_tail:
                    continue
                p, s = node.PREFIX, node.SUFFIX
                if not in_cdata:
                    if "&" in node:
                        node = node.replace("&", "&amp;")
                    if "<" in node:
                        node = node.replace("<", "&lt;")
                    if ">" in node:
                        node = node.replace(">", "&gt;")
                append(p + node + s if (p or s) else node)
            else:
                skip_tail = False
                append(node.output_ready("minimal"))

    try:
        if nodes is not None:
            _walk(nodes, False)
        else:
            root_ch = soup._ch
            if root_ch is None:
                root_ch = soup.contents
            _walk(root_ch, False)
    except RecursionError:
        return None
    return "".join(pieces)

_UNESCAPE_RE = re.compile(r"\\([^A-Za-z0-9_])")


def _extract_exact_literal(pattern):
    """If a compiled SoupSieve regex matches only one exact literal string, return it; else None."""
    if pattern is None:
        return None
    pat = pattern.pattern
    if len(pat) < 3 or not pat.startswith("^") or not pat.endswith(r"\Z"):
        return None
    inner = pat[1:-2]
    unescaped = _UNESCAPE_RE.sub(r"\1", inner)
    if re.escape(unescaped) == inner:
        return unescaped
    return None


def _extract_nospace_substr(pattern):
    """If a compiled SoupSieve regex is a plain substring match (from [attr*=lit]) with no whitespace,
    return (literal, ignore_case); else None."""
    if pattern is None:
        return None
    pat = pattern.pattern
    if not pat or pat.startswith("^") or pat.endswith(r"\Z"):
        return None
    unescaped = _UNESCAPE_RE.sub(r"\1", pat)
    if re.escape(unescaped) == pat and not any(ch.isspace() for ch in unescaped):
        return unescaped
    return None


def _extract_direct_attr_check(a):
    """Compile a SoupSieve SelectorAttribute into `(aname, mode, val, icase, has_xml_pat)` for direct matching."""
    aname = a.attribute.lower()
    has_xml = a.xml_type_pattern is not None
    pat_obj = a.pattern
    if pat_obj is None:
        return (aname, 0, None, False, has_xml)
    icase = a.ignore_case
    if not (pat_obj.flags & (re.IGNORECASE | re.MULTILINE)):
        pat = pat_obj.pattern
        if pat.startswith("^"):
            if pat.endswith(r"\Z"):
                inner = pat[1:-2]
                un = _UNESCAPE_RE.sub(r"\1", inner)
                if re.escape(un) == inner:
                    return (aname, 1, un, icase, has_xml)
            else:
                inner = pat[1:]
                un = _UNESCAPE_RE.sub(r"\1", inner)
                if re.escape(un) == inner:
                    return (aname, 2, un, icase, has_xml)
        elif pat.endswith(r"\Z"):
            inner = pat[:-2]
            un = _UNESCAPE_RE.sub(r"\1", inner)
            if re.escape(un) == inner:
                return (aname, 3, un, icase, has_xml)
        else:
            un = _UNESCAPE_RE.sub(r"\1", pat)
            if re.escape(un) == pat:
                return (aname, 4, un, icase, has_xml)
    return (aname, 5, pat_obj, icase, has_xml)


def _match_simple_branch(tag, b):
    """Direct exact match of an HTML Tag (namespace is None, lowercase keys) against a simple branch."""
    if b.subj_tag is not None and tag.name != b.subj_tag:
        return False
    tattrs = tag.attrs
    if b.subj_ids:
        tid = tattrs.get("id")
        for i in b.subj_ids:
            if tid != i:
                return False
    if b.subj_classes:
        cls = tattrs.get("class")
        if not cls:
            return False
        if type(cls) is list:
            for c in b.subj_classes:
                if c not in cls:
                    return False
        else:
            toks = cls.split()
            for c in b.subj_classes:
                if c not in toks:
                    return False
    if b.direct_attrs:
        for aname, mode, val, icase, has_xml in b.direct_attrs:
            av = tattrs.get(aname)
            if av is None:
                return False
            if mode == 0:
                continue
            s = av if isinstance(av, str) else " ".join(av)
            if icase and (not has_xml or tag.namespace in (None, "http://www.w3.org/1999/xhtml")):
                s = s.lower() if s.isascii() else _ascii_lower(s)
            if mode == 1:
                if s != val:
                    return False
            elif mode == 2:
                if not s.startswith(val):
                    return False
            elif mode == 3:
                if not s.endswith(val):
                    return False
            elif mode == 4:
                if val not in s:
                    return False
            else:
                if val.search(s) is None:
                    return False
    return True


def _match_simple_branch_c(el, b, wrap):
    """Direct exact match of a C `_Element` (HTML, lowercase keys) against a simple branch."""
    if b.subj_tag is not None and el.tag != b.subj_tag:
        return False
    if b.subj_ids:
        tid = el.get("id")
        for i in b.subj_ids:
            if tid != i:
                return False
    if b.subj_classes:
        cls = el.get("class")
        if not cls:
            return False
        if " " not in cls and "\t" not in cls and "\n" not in cls:
            for c in b.subj_classes:
                if cls != c:
                    return False
        else:
            toks = cls.split()
            for c in b.subj_classes:
                if c not in toks:
                    return False
    if b.direct_attrs:
        attrib = el.attrib
        for aname, mode, val, icase, has_xml in b.direct_attrs:
            av = attrib.get(aname)
            if av is None:
                return False
            if mode == 0:
                continue
            if el.tag == "meta" and (aname == "charset" or aname == "content"):
                return _match_simple_branch(wrap(el), b)
            if aname in _MULTI_VAL_ATTRS_ALL and av:
                if "  " in av or "\t" in av or "\n" in av or av[0] <= " " or av[-1] <= " ":
                    s = " ".join(av.split())
                else:
                    s = av
            else:
                s = av
            if icase:
                s = s.lower() if s.isascii() else _ascii_lower(s)
            if mode == 1:
                if s != val:
                    return False
            elif mode == 2:
                if not s.startswith(val):
                    return False
            elif mode == 3:
                if not s.endswith(val):
                    return False
            elif mode == 4:
                if val not in s:
                    return False
            else:
                if val.search(s) is None:
                    return False
    return True


def _branch_exists_in_idx(b, idx, by_tag_l, by_id, by_class, by_attr_val, root=None):
    for i in b.req_ids:
        if i not in by_id:
            return False
    for c in b.req_classes:
        if c not in by_class:
            return False
    for pair in b.req_attr_vals:
        if pair not in by_attr_val:
            return False
    for t in b.req_tags:
        if t not in by_tag_l:
            return False
    if b.req_class_substrs:
        if not by_class:
            return False
        for sub, icase in b.req_class_substrs:
            if icase:
                if sub not in idx.class_names_lower:
                    return False
            else:
                if sub not in idx.class_names_str:
                    return False
    if b.req_id_substrs:
        if not by_id:
            return False
        for sub, icase in b.req_id_substrs:
            if icase:
                if sub not in idx.id_names_lower:
                    return False
            else:
                if sub not in idx.id_names_str:
                    return False
    if b.req_id_patterns:
        if not by_id:
            return False
        for pat in b.req_id_patterns:
            if not any(pat.search(ik) for ik in by_id):
                return False
    if b.req_attrs:
        if idx._by_attr is not None:
            by_attr_l = idx.by_attr_lower
            for a in b.req_attrs:
                if a not in by_attr_l:
                    return False
        else:
            no_other_req = not (
                b.req_tags or b.req_classes or b.req_ids or b.req_attr_vals
                or b.req_class_substrs or b.req_id_substrs or b.req_id_patterns
            )
            if root is not None and (no_other_req or root._raw_lower is not None):
                for a in b.req_attrs:
                    if a.isascii() and not root.raw_might_contain_ci(a.encode("ascii")):
                        return False
            if no_other_req:
                by_attr_l = idx.by_attr_lower
                for a in b.req_attrs:
                    if a not in by_attr_l:
                        return False
    return True


def _lookup_compound_cands_c(
    idx, c_tag, c_ids, c_classes, c_attrs, c_attr_vals, c_class_substrs, c_id_patterns,
):
    """Pure-C compound candidate lookup for `_CSoupIndex`: returns raw C `_Element` sequence (no wrapping)."""
    c_by_id = idx._c_by_id
    c_by_class = idx._c_by_class
    c_by_tag = idx._c_by_tag
    get_bav = idx._get_c_by_attr_val
    best = None
    best_src = None
    for i in c_ids:
        c = c_by_id.get(i)
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
            best_src = ("id", i)
    for pair in c_attr_vals:
        cm = get_bav(pair[0])
        c = cm.get(pair[1]) if cm else None
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
            best_src = ("av", pair)
    for cl in c_classes:
        c = c_by_class.get(cl)
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
            best_src = ("cls", cl)
    if c_id_patterns:
        for pat in c_id_patterns:
            search = pat.search
            matched_lists = [els for ik, els in c_by_id.items() if search(ik)]
            if not matched_lists:
                return ()
            if len(matched_lists) == 1:
                c = matched_lists[0]
            else:
                c = [el for lst in matched_lists for el in lst]
                c.sort(key=_c_doc_key)
            if best is None or len(c) < len(best):
                best = c
                best_src = None
    if c_class_substrs:
        for sub, icase in c_class_substrs:
            if icase:
                matched_lists = [els for ck, els in c_by_class.items() if sub in ck.lower()]
            else:
                matched_lists = [els for ck, els in c_by_class.items() if sub in ck]
            if not matched_lists:
                return ()
            if len(matched_lists) == 1:
                c = matched_lists[0]
            else:
                seen = set()
                c = []
                for lst in matched_lists:
                    for el in lst:
                        if el not in seen:
                            seen.add(el)
                            c.append(el)
                c.sort(key=_c_doc_key)
            if best is None or len(c) < len(best):
                best = c
                best_src = None
    if c_tag is not None:
        c = c_by_tag.get(c_tag)
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
            best_src = ("tag", c_tag)
    if c_attrs:
        attr_cache = idx._c_by_attr_cache
        soup_ref = idx._soup
        for a in c_attrs:
            c = attr_cache.get(a)
            if c is None:
                if a.isascii() and not soup_ref.raw_might_contain_ci(a.lower().encode("ascii")):
                    attr_cache[a] = ()
                    return ()
                if best is not None and len(best) <= 64:
                    continue
                c = idx._get_c_by_attr(a)
            if not c:
                return ()
            if best is None or len(c) < len(best):
                best = c
                best_src = ("attr", a)
    if best is None:
        return None
    # Pre-filter raw C elements by remaining constraints (skip whichever constraint already produced `best`).
    if c_tag is not None and best_src != ("tag", c_tag):
        best = [el for el in best if el.tag == c_tag]
        if not best:
            return ()
    for i in c_ids:
        if best_src != ("id", i):
            best = [el for el in best if el.get("id") == i]
            if not best:
                return ()
    for cl in c_classes:
        if best_src != ("cls", cl):
            best = [el for el in best if (cv := el.get("class")) is not None and (cv == cl or cl in cv.split())]
            if not best:
                return ()
    for a in c_attrs:
        if best_src != ("attr", a):
            best = [el for el in best if a in el.attrib]
            if not best:
                return ()
    for pair in c_attr_vals:
        if pair[0] != "rel" and best_src != ("av", pair):
            k, v = pair
            best = [el for el in best if el.get(k) == v]
            if not best:
                return ()
    return best


def _lookup_compound_cands(
    idx, by_tag_l, by_id, by_class, by_attr_val,
    c_tag, c_ids, c_classes, c_attrs, c_attr_vals, c_class_substrs, c_id_patterns,
):
    if type(idx) is _CSoupIndex:
        best = _lookup_compound_cands_c(
            idx, c_tag, c_ids, c_classes, c_attrs, c_attr_vals, c_class_substrs, c_id_patterns
        )
        if not best:
            return best
        wrap = idx._soup._wrap_c
        return [wrap(el) for el in best]

    best = None
    for i in c_ids:
        c = by_id.get(i, ())
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
    for pair in c_attr_vals:
        c = by_attr_val.get(pair, ())
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
    for cl in c_classes:
        c = by_class.get(cl, ())
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
    if c_id_patterns:
        for pat in c_id_patterns:
            matched_lists = [by_id[ik] for ik in by_id if pat.search(ik)]
            if not matched_lists:
                return ()
            if len(matched_lists) == 1:
                c = matched_lists[0]
            else:
                c = [t for lst in matched_lists for t in lst]
                tag_pos = idx.tag_pos
                c.sort(key=lambda t: tag_pos[id(t)])
            if best is None or len(c) < len(best):
                best = c
    if c_class_substrs:
        for sub, icase in c_class_substrs:
            if icase:
                matched_lists = [by_class[ck] for ck in by_class if sub in ck.lower()]
            else:
                matched_lists = [by_class[ck] for ck in by_class if sub in ck]
            if not matched_lists:
                return ()
            if len(matched_lists) == 1:
                c = matched_lists[0]
            else:
                seen = set()
                c = []
                for lst in matched_lists:
                    for t in lst:
                        tid = id(t)
                        if tid not in seen:
                            seen.add(tid)
                            c.append(t)
                tag_pos = idx.tag_pos
                c.sort(key=lambda t: tag_pos[id(t)])
            if best is None or len(c) < len(best):
                best = c
    if c_tag is not None:
        c = by_tag_l.get(c_tag, ())
        if not c:
            return ()
        if best is None or len(c) < len(best):
            best = c
    if c_attrs:
        if idx._by_attr is not None:
            by_attr_l = idx.by_attr_lower
            for a in c_attrs:
                c = by_attr_l.get(a, ())
                if not c:
                    return ()
                if best is None or len(c) < len(best):
                    best = c
        elif best is None:
            if not idx._has_upper_attr:
                a0 = c_attrs[0]
                best = [t for t in idx.all_tags if a0 in t.attrs]
                if not best:
                    return ()
                for a in c_attrs[1:]:
                    best = [t for t in best if a in t.attrs]
                    if not best:
                        return ()
            else:
                by_attr_l = idx.by_attr_lower
                for a in c_attrs:
                    c = by_attr_l.get(a, ())
                    if not c:
                        return ()
                    if best is None or len(c) < len(best):
                        best = c
    return best


class _BranchPlan:
    __slots__ = (
        "req_tags",
        "req_ids",
        "req_classes",
        "req_attrs",
        "req_attr_vals",
        "req_class_substrs",
        "req_id_substrs",
        "req_id_patterns",
        "subj_tag",
        "subj_ids",
        "subj_classes",
        "subj_attrs",
        "subj_attr_vals",
        "subj_class_substrs",
        "subj_id_patterns",
        "anc_rel_type",
        "anc_tag",
        "anc_ids",
        "anc_classes",
        "anc_attrs",
        "anc_attr_vals",
        "anc_class_substrs",
        "anc_id_patterns",
        "direct_attrs",
        "is_simple",
        "is_simple_direct",
    )

    def __init__(
        self,
        req_tags,
        req_ids,
        req_classes,
        req_attrs,
        req_attr_vals,
        req_class_substrs,
        req_id_substrs,
        req_id_patterns,
        subj_tag,
        subj_ids,
        subj_classes,
        subj_attrs,
        subj_attr_vals,
        subj_class_substrs,
        subj_id_patterns,
        anc_rel_type,
        anc_tag,
        anc_ids,
        anc_classes,
        anc_attrs,
        anc_attr_vals,
        anc_class_substrs,
        anc_id_patterns,
        direct_attrs,
        is_simple,
        is_simple_direct,
    ):
        self.req_tags = req_tags
        self.req_ids = req_ids
        self.req_classes = req_classes
        self.req_attrs = req_attrs
        self.req_attr_vals = req_attr_vals
        self.req_class_substrs = req_class_substrs
        self.req_id_substrs = req_id_substrs
        self.req_id_patterns = req_id_patterns
        self.subj_tag = subj_tag
        self.subj_ids = subj_ids
        self.subj_classes = subj_classes
        self.subj_attrs = subj_attrs
        self.subj_attr_vals = subj_attr_vals
        self.subj_class_substrs = subj_class_substrs
        self.subj_id_patterns = subj_id_patterns
        self.anc_rel_type = anc_rel_type
        self.anc_tag = anc_tag
        self.anc_ids = anc_ids
        self.anc_classes = anc_classes
        self.anc_attrs = anc_attrs
        self.anc_attr_vals = anc_attr_vals
        self.anc_class_substrs = anc_class_substrs
        self.anc_id_patterns = anc_id_patterns
        self.direct_attrs = direct_attrs
        self.is_simple = is_simple
        self.is_simple_direct = is_simple_direct


@functools.lru_cache(maxsize=4096)
def _compile_selector_plan(selector):
    compiled = soupsieve.compile(selector)
    branches = []
    for sel in compiled.selectors:
        req_tags = []
        req_ids = []
        req_classes = []
        req_attrs = []
        req_attr_vals = []
        req_class_substrs = []
        req_id_substrs = []
        req_id_patterns = []

        subj_tag = None
        subj_ids = ()
        subj_classes = ()
        subj_attrs = []
        subj_attr_vals = []
        subj_class_substrs = []
        subj_id_patterns = []

        anc_rel_type = None
        anc_tag = None
        anc_ids = ()
        anc_classes = ()
        anc_attrs = []
        anc_attr_vals = []
        anc_class_substrs = []
        anc_id_patterns = []

        cur = sel
        depth = 0
        while cur is not None:
            is_subj = depth == 0
            is_anc = depth == 1
            if is_anc:
                rt = cur.rel_type
                if rt in (" ", ">", "+", "~"):
                    anc_rel_type = rt
            if cur.tag is not None and cur.tag.name not in (None, "*") and cur.tag.prefix is None:
                tname = cur.tag.name.lower()
                req_tags.append(tname)
                if is_subj:
                    subj_tag = tname
                elif is_anc:
                    anc_tag = tname
            if cur.ids:
                req_ids.extend(cur.ids)
                if is_subj:
                    subj_ids = cur.ids
                elif is_anc:
                    anc_ids = cur.ids
            if cur.classes:
                req_classes.extend(cur.classes)
                if is_subj:
                    subj_classes = cur.classes
                elif is_anc:
                    anc_classes = cur.classes
            for a in cur.attributes:
                if not a.inverse and a.prefix == "":
                    aname = a.attribute.lower()
                    covered = False
                    if not a.ignore_case and aname in _INDEXED_VAL_ATTRS:
                        lit = _extract_exact_literal(a.pattern)
                        if lit:
                            pair = (aname, lit)
                            req_attr_vals.append(pair)
                            if is_subj:
                                subj_attr_vals.append(pair)
                            elif is_anc:
                                anc_attr_vals.append(pair)
                            covered = True
                    elif aname == "class" and a.pattern is not None:
                        sub = _extract_nospace_substr(a.pattern)
                        if sub is not None:
                            item = (sub.lower() if a.ignore_case else sub, a.ignore_case)
                            req_class_substrs.append(item)
                            if is_subj:
                                subj_class_substrs.append(item)
                            elif is_anc:
                                anc_class_substrs.append(item)
                            covered = True
                    elif aname == "id" and a.pattern is not None:
                        sub = _extract_nospace_substr(a.pattern)
                        if sub is not None and not a.ignore_case:
                            req_id_substrs.append((sub, False))
                        else:
                            req_id_patterns.append(a.pattern)
                        if is_subj:
                            subj_id_patterns.append(a.pattern)
                        elif is_anc:
                            anc_id_patterns.append(a.pattern)
                        covered = True
                    if not covered:
                        req_attrs.append(aname)
                        if is_subj:
                            subj_attrs.append(aname)
                        elif is_anc:
                            anc_attrs.append(aname)
            depth += 1
            rel = cur.relation
            if rel and not rel.is_not and len(rel.selectors) == 1:
                cur = rel.selectors[0]
            else:
                cur = None

        is_simple_direct = (
            not sel.relation.selectors
            and not sel.nth
            and not sel.selectors
            and not sel.contains
            and not sel.lang
            and sel.flags == 0
            and (sel.tag is None or sel.tag.prefix is None)
            and all(not a.inverse and a.prefix == "" for a in sel.attributes)
        )
        direct_attrs = (
            tuple(_extract_direct_attr_check(a) for a in sel.attributes)
            if is_simple_direct and sel.attributes
            else ()
        )

        is_simple = is_simple_direct and all(
            a.pattern is None
            or (
                not a.ignore_case
                and a.attribute.lower() in _INDEXED_VAL_ATTRS
                and _extract_exact_literal(a.pattern) is not None
            )
            for a in sel.attributes
        )

        branches.append(
            _BranchPlan(
                tuple(dict.fromkeys(req_tags)),
                tuple(dict.fromkeys(req_ids)),
                tuple(dict.fromkeys(req_classes)),
                tuple(dict.fromkeys(req_attrs)),
                tuple(dict.fromkeys(req_attr_vals)),
                tuple(dict.fromkeys(req_class_substrs)),
                tuple(dict.fromkeys(req_id_substrs)),
                tuple(req_id_patterns),
                subj_tag,
                subj_ids,
                subj_classes,
                tuple(dict.fromkeys(subj_attrs)),
                tuple(dict.fromkeys(subj_attr_vals)),
                tuple(dict.fromkeys(subj_class_substrs)),
                tuple(subj_id_patterns),
                anc_rel_type,
                anc_tag,
                anc_ids,
                anc_classes,
                tuple(dict.fromkeys(anc_attrs)),
                tuple(dict.fromkeys(anc_attr_vals)),
                tuple(dict.fromkeys(anc_class_substrs)),
                tuple(anc_id_patterns),
                direct_attrs,
                is_simple,
                is_simple_direct,
            )
        )
    return compiled, tuple(branches)


class _HeadIndex:
    """Compact index for a `<head>` tag's direct children and descendants."""
    __slots__ = (
        "all_tags",
        "by_tag",
        "by_class",
        "by_id",
        "by_attr",
        "by_attr_val",
        "direct_all_tags",
        "direct_by_tag",
        "direct_by_class",
        "direct_by_id",
        "direct_by_attr",
        "direct_by_attr_val",
        "_tag_pos",
        "_direct_tag_pos",
        "_multi_tag_cache",
    )

    def __init__(self, head_tag):
        indexed_val_attrs = _INDEXED_VAL_ATTRS
        _Tag = Tag
        _str = str
        _list = list

        # Fast check: 95%+ of HTML <head> elements have no nested Tag descendants
        # (only flat <meta>, <link>, <title>, <style>, <script>). In that case we
        # avoid the stack/tuple allocations and share the direct_* dicts directly.
        hd = head_tag.__dict__
        if "_ch" not in hd and "_c_el" in hd and "contents" not in hd:
            head_cel = hd["_c_el"]
            head_soup = hd.get("_c_soup")
            if head_cel is not None and head_soup is not None:
                wrap = head_soup._wrap_c
                direct_tags = [wrap(c) for c in head_cel if type(c.tag) is _str]
            else:
                direct_tags = []
        else:
            head_ch = head_tag._ch
            if head_ch is None:
                head_ch = head_tag.contents
            direct_tags = [
                c for c in head_ch
                if type(c) is _Tag or isinstance(c, _Tag)
            ]
        has_nested = False
        for dt in direct_tags:
            dtd = dt.__dict__
            if "_ch" not in dtd and "_c_el" in dtd:
                ce = dtd["_c_el"]
                if ce is not None and len(ce) > 0:
                    for ch_ce in ce:
                        if type(ch_ce.tag) is _str:
                            has_nested = True
                            break
                    if has_nested:
                        break
                continue
            dc = dt._ch
            if dc is None:
                dc = dt.contents
            if dc:
                for gc in dc:
                    if type(gc) is _Tag or isinstance(gc, _Tag):
                        has_nested = True
                        break
                if has_nested:
                    break

        by_tag = {}
        by_class = {}
        by_id = {}
        by_attr = {}
        by_attr_val = {}

        if not has_nested:
            for node in direct_tags:
                tname = node.name
                lst = by_tag.get(tname)
                if lst is None:
                    by_tag[tname] = [node]
                else:
                    lst.append(node)
                attrs = node.attrs
                if attrs:
                    for k, v in attrs.items():
                        lst = by_attr.get(k)
                        if lst is None:
                            by_attr[k] = [node]
                        else:
                            lst.append(node)
                        if k == "class":
                            tv = type(v)
                            tokens = v if tv is _list else (v.split() if tv is _str and v else ())
                            for c in tokens:
                                if c:
                                    cl = by_class.get(c)
                                    if cl is None:
                                        by_class[c] = [node]
                                    elif cl[-1] is not node:
                                        cl.append(node)
                        elif k == "id":
                            if type(v) is _str and v:
                                il = by_id.get(v)
                                if il is None:
                                    by_id[v] = [node]
                                else:
                                    il.append(node)
                        else:
                            kl = k if k in indexed_val_attrs else k.lower()
                            if kl in indexed_val_attrs:
                                tv = type(v)
                                if tv is _str:
                                    if v:
                                        pk = (kl, v)
                                        vl = by_attr_val.get(pk)
                                        if vl is None:
                                            by_attr_val[pk] = [node]
                                        elif vl[-1] is not node:
                                            vl.append(node)
                                elif tv is _list:
                                    for item in v:
                                        if item:
                                            pk = (kl, item)
                                            vl = by_attr_val.get(pk)
                                            if vl is None:
                                                by_attr_val[pk] = [node]
                                            elif vl[-1] is not node:
                                                vl.append(node)
                                    if len(v) > 1:
                                        joined = " ".join(v)
                                        if joined:
                                            pk = (kl, joined)
                                            vl = by_attr_val.get(pk)
                                            if vl is None:
                                                by_attr_val[pk] = [node]
                                            elif vl[-1] is not node:
                                                vl.append(node)
            self.all_tags = direct_tags
            self.by_tag = by_tag
            self.by_class = by_class
            self.by_id = by_id
            self.by_attr = by_attr
            self.by_attr_val = by_attr_val
            self.direct_all_tags = direct_tags
            self.direct_by_tag = by_tag
            self.direct_by_class = by_class
            self.direct_by_id = by_id
            self.direct_by_attr = by_attr
            self.direct_by_attr_val = by_attr_val
            self._tag_pos = None
            self._direct_tag_pos = None
            self._multi_tag_cache = {}
            return

        all_tags = []
        direct_all_tags = []
        direct_by_tag = {}
        direct_by_class = {}
        direct_by_id = {}
        direct_by_attr = {}
        direct_by_attr_val = {}

        # Stack of (node, is_direct)
        stack = [(child, True) for child in reversed(direct_tags)]

        while stack:
            node, is_direct = stack.pop()
            all_tags.append(node)
            tname = node.name
            lst = by_tag.get(tname)
            if lst is None:
                by_tag[tname] = [node]
            else:
                lst.append(node)

            if is_direct:
                direct_all_tags.append(node)
                dlst = direct_by_tag.get(tname)
                if dlst is None:
                    direct_by_tag[tname] = [node]
                else:
                    dlst.append(node)

            attrs = node.attrs
            if attrs:
                for k, v in attrs.items():
                    lst = by_attr.get(k)
                    if lst is None:
                        by_attr[k] = [node]
                    else:
                        lst.append(node)
                    if is_direct:
                        dlst = direct_by_attr.get(k)
                        if dlst is None:
                            direct_by_attr[k] = [node]
                        else:
                            dlst.append(node)

                    if k == "class":
                        tokens = v if type(v) is _list else (v.split() if type(v) is _str and v else ())
                        for c in tokens:
                            if c:
                                cl = by_class.get(c)
                                if cl is None:
                                    by_class[c] = [node]
                                elif cl[-1] is not node:
                                    cl.append(node)
                                if is_direct:
                                    dcl = direct_by_class.get(c)
                                    if dcl is None:
                                        direct_by_class[c] = [node]
                                    elif dcl[-1] is not node:
                                        dcl.append(node)
                    elif k == "id":
                        if type(v) is _str and v:
                            il = by_id.get(v)
                            if il is None:
                                by_id[v] = [node]
                            else:
                                il.append(node)
                            if is_direct:
                                dil = direct_by_id.get(v)
                                if dil is None:
                                    direct_by_id[v] = [node]
                                else:
                                    dil.append(node)
                    else:
                        kl = k if k in indexed_val_attrs else k.lower()
                        if kl in indexed_val_attrs:
                            if type(v) is _str:
                                if v:
                                    pk = (kl, v)
                                    vl = by_attr_val.get(pk)
                                    if vl is None:
                                        by_attr_val[pk] = [node]
                                    elif vl[-1] is not node:
                                        vl.append(node)
                                    if is_direct:
                                        dvl = direct_by_attr_val.get(pk)
                                        if dvl is None:
                                            direct_by_attr_val[pk] = [node]
                                        elif dvl[-1] is not node:
                                            dvl.append(node)
                            elif type(v) is _list:
                                for item in v:
                                    if item:
                                        pk = (kl, item)
                                        vl = by_attr_val.get(pk)
                                        if vl is None:
                                            by_attr_val[pk] = [node]
                                        elif vl[-1] is not node:
                                            vl.append(node)
                                        if is_direct:
                                            dvl = direct_by_attr_val.get(pk)
                                            if dvl is None:
                                                direct_by_attr_val[pk] = [node]
                                            elif dvl[-1] is not node:
                                                dvl.append(node)
                                if len(v) > 1:
                                    joined = " ".join(v)
                                    if joined:
                                        pk = (kl, joined)
                                        vl = by_attr_val.get(pk)
                                        if vl is None:
                                            by_attr_val[pk] = [node]
                                        elif vl[-1] is not node:
                                            vl.append(node)
                                        if is_direct:
                                            dvl = direct_by_attr_val.get(pk)
                                            if dvl is None:
                                                direct_by_attr_val[pk] = [node]
                                            elif dvl[-1] is not node:
                                                dvl.append(node)

            children = node._ch
            if children is None:
                children = node.contents
            if children:
                for child in reversed(children):
                    if type(child) is _Tag or isinstance(child, _Tag):
                        stack.append((child, False))

        self.all_tags = all_tags
        self.by_tag = by_tag
        self.by_class = by_class
        self.by_id = by_id
        self.by_attr = by_attr
        self.by_attr_val = by_attr_val
        self.direct_all_tags = direct_all_tags
        self.direct_by_tag = direct_by_tag
        self.direct_by_class = direct_by_class
        self.direct_by_id = direct_by_id
        self.direct_by_attr = direct_by_attr
        self.direct_by_attr_val = direct_by_attr_val
        self._tag_pos = None
        self._direct_tag_pos = None
        self._multi_tag_cache = {}

    @property
    def tag_pos(self):
        pos = self._tag_pos
        if pos is None:
            pos = {id(t): i for i, t in enumerate(self.all_tags)}
            self._tag_pos = pos
        return pos

    @property
    def direct_tag_pos(self):
        pos = self._direct_tag_pos
        if pos is None:
            pos = {id(t): i for i, t in enumerate(self.direct_all_tags)}
            self._direct_tag_pos = pos
        return pos

    def get_multi_tags(self, names_key, recursive):
        cache = self._multi_tag_cache
        ckey = (recursive, names_key)
        res = cache.get(ckey)
        if res is not None:
            return res
        by_tag = self.by_tag if recursive else self.direct_by_tag
        matched_lists = []
        for x in names_key:
            c = by_tag.get(x)
            if c:
                matched_lists.append(c)
        if not matched_lists:
            res = ()
        elif len(matched_lists) == 1:
            res = matched_lists[0]
        else:
            merged = [t for lst in matched_lists for t in lst]
            tag_pos = self.tag_pos if recursive else self.direct_tag_pos
            merged.sort(key=lambda t: tag_pos[id(t)])
            res = merged
        cache[ckey] = res
        return res


@functools.lru_cache(maxsize=512)
def _cached_name_strainer(name_key):
    return SoupStrainer(name_key)


def _normalize_plain_name_seq(name):
    """If `name` is a non-empty list/tuple/set of plain tag-name strings (no ':'),
    return a deduplicated tuple of strings; else None."""
    if not name:
        return None
    seen = set()
    out = []
    for x in name:
        if type(x) is not str or ":" in x:
            return None
        if x not in seen:
            seen.add(x)
            out.append(x)
    return tuple(out)


def _compile_simple_find_checks(attrs, kwargs):
    """Compile simple BS4 `attrs`/`kwargs` into a list of `(key, val, mode)` tuples,
    or return None if any argument needs full SoupStrainer semantics.
    Modes:
      0 = presence (v is True)
      1 = single class token
      2 = exact str attr
      3 = re.Pattern
      4 = absence (v is False or v is None)
      5 = non-empty sequence of non-empty str values (frozenset)
      6 = callable(val)
    """
    checks = []
    _Pattern = re.Pattern
    _str = str
    if attrs:
        if type(attrs) is dict or isinstance(attrs, dict):
            items = attrs.items()
        elif type(attrs) is _str and attrs and " " not in attrs and "\t" not in attrs and "\n" not in attrs:
            items = (("class", attrs),)
        else:
            return None
        for k, v in items:
            if type(k) is not _str:
                return None
            if v is True:
                checks.append((k, True, 0))
            elif v is False or v is None:
                checks.append((k, False, 4))
            elif type(v) is _str and v:
                if k == "class":
                    if " " in v or "\t" in v or "\n" in v:
                        return None
                    checks.append((k, v, 1))
                else:
                    checks.append((k, v, 2))
            elif isinstance(v, _Pattern):
                checks.append((k, v, 3))
            elif isinstance(v, (list, tuple, set, frozenset)) and v:
                if k == "class":
                    if not all(type(x) is _str and x and " " not in x and "\t" not in x and "\n" not in x for x in v):
                        return None
                elif not all(type(x) is _str and x for x in v):
                    return None
                checks.append((k, frozenset(v), 5))
            elif callable(v):
                checks.append((k, v, 6))
            else:
                return None

    if kwargs:
        for k, v in kwargs.items():
            if k == "_stacklevel":
                continue
            if k == "class_":
                k = "class"
            if v is True:
                checks.append((k, True, 0))
            elif v is False or v is None:
                checks.append((k, False, 4))
            elif type(v) is _str and v:
                if k == "class":
                    if " " in v or "\t" in v or "\n" in v:
                        return None
                    checks.append((k, v, 1))
                else:
                    checks.append((k, v, 2))
            elif isinstance(v, _Pattern):
                checks.append((k, v, 3))
            elif isinstance(v, (list, tuple, set, frozenset)) and v:
                if k == "class":
                    if not all(type(x) is _str and x and " " not in x and "\t" not in x and "\n" not in x for x in v):
                        return None
                elif not all(type(x) is _str and x for x in v):
                    return None
                checks.append((k, frozenset(v), 5))
            elif callable(v):
                checks.append((k, v, 6))
            else:
                return None
    return checks


def _tag_matches_checks(tag, checks):
    tattrs = tag.attrs
    _list = list
    _str = str
    for k, v, mode in checks:
        if mode == 0:
            if k not in tattrs or tattrs[k] is None:
                return False
        elif mode == 1:
            c = tattrs.get("class")
            if not ((type(c) is _list and v in c) or c == v):
                return False
        elif mode == 2:
            val = tattrs.get(k)
            if not (val == v or (type(val) is _list and (v in val or " ".join(val) == v))):
                return False
        elif mode == 3:
            val = tattrs.get(k)
            if val is None:
                return False
            if type(val) is _str or isinstance(val, _str):
                if v.search(val) is None:
                    return False
            elif type(val) is _list:
                if not any(v.search(x) for x in val) and v.search(" ".join(val)) is None:
                    return False
            else:
                return False
        elif mode == 4:
            if tattrs.get(k) is not None:
                return False
        elif mode == 5:
            val = tattrs.get(k)
            if type(val) is _list:
                if not any(x in v for x in val) and " ".join(val) not in v:
                    return False
            elif val not in v:
                return False
        else:
            val = tattrs.get(k)
            if type(val) is _list:
                if not any(v(x) for x in val) and not v(" ".join(val)):
                    return False
            elif not v(val):
                return False
    return True


_Pattern = re.Pattern
_TRANS_LOWER_BYTES = bytes(range(256)).lower()
_SAFE_ASCII_ENCODINGS = frozenset((
    "utf-8", "utf8", "ascii", "iso-8859-1", "iso8859-1",
    "latin-1", "latin1", "windows-1252", "cp1252",
))


def _ch_get(parent, ch, i):
    c = ch[i]
    if type(c) is str:
        c = str.__new__(NavigableString, c)
        c.parent = parent
        ch[i] = c
    return c


def _tag_matches_string(tag, sarg, s_is_str):
    cur = tag
    _str = str
    _NavStr = NavigableString
    while True:
        ch = cur._ch
        if ch is None:
            ch = cur.contents
        if len(ch) != 1:
            return False
        c = ch[0]
        tc = type(c)
        if tc is _str or tc is _NavStr or isinstance(c, _NavStr):
            return (c == sarg) if s_is_str else (sarg.search(c) is not None)
        cur = c


def _fast_match_simple_find(cands, name, attrs, kwargs, string=None):
    """Direct exact-match check for `find(...)` without constructing SoupStrainer.
    Returns `(True, tag_or_None)` if handled, or `(False, None)` to fall back to `_find_all`."""
    if string is not None:
        if type(string) is str and string:
            s_is_str = True
        elif isinstance(string, _Pattern):
            s_is_str = False
        else:
            return False, None
    else:
        s_is_str = False

    name_mode = 0  # 0=any, 1=exact str, 2=set/tuple of str
    req_name = None
    if name is not None and name is not True:
        if type(name) is str:
            if ":" in name:
                return False, None
            name_mode = 1
            req_name = name
        elif isinstance(name, (list, tuple, set)):
            norm = _normalize_plain_name_seq(name)
            if norm is None:
                return False, None
            name_mode = 2
            req_name = norm if len(norm) <= 3 else frozenset(norm)
        else:
            return False, None

    checks = _compile_simple_find_checks(attrs, kwargs)
    if checks is None:
        return False, None

    if string is not None:
        if not checks:
            if name_mode == 0:
                for tag in cands:
                    if _tag_matches_string(tag, string, s_is_str):
                        return True, tag
                return True, None
            if name_mode == 1:
                for tag in cands:
                    if tag.name == req_name and _tag_matches_string(tag, string, s_is_str):
                        return True, tag
                return True, None
            for tag in cands:
                if tag.name in req_name and _tag_matches_string(tag, string, s_is_str):
                    return True, tag
            return True, None
        if name_mode == 0:
            for tag in cands:
                if _tag_matches_checks(tag, checks) and _tag_matches_string(tag, string, s_is_str):
                    return True, tag
            return True, None
        if name_mode == 1:
            for tag in cands:
                if tag.name == req_name and _tag_matches_checks(tag, checks) and _tag_matches_string(tag, string, s_is_str):
                    return True, tag
            return True, None
        for tag in cands:
            if tag.name in req_name and _tag_matches_checks(tag, checks) and _tag_matches_string(tag, string, s_is_str):
                return True, tag
        return True, None

    if not checks:
        if name_mode == 0:
            for tag in cands:
                return True, tag
            return True, None
        if name_mode == 1:
            for tag in cands:
                if tag.name == req_name:
                    return True, tag
            return True, None
        for tag in cands:
            if tag.name in req_name:
                return True, tag
        return True, None

    if name_mode == 0:
        for tag in cands:
            if _tag_matches_checks(tag, checks):
                return True, tag
        return True, None
    if name_mode == 1:
        for tag in cands:
            if tag.name == req_name and _tag_matches_checks(tag, checks):
                return True, tag
        return True, None
    for tag in cands:
        if tag.name in req_name and _tag_matches_checks(tag, checks):
            return True, tag
    return True, None


def _fast_match_simple_find_all(cands, name, attrs, kwargs, limit, string=None):
    """Direct exact-match check for `find_all(...)` without constructing SoupStrainer.
    Returns `(True, list_of_tags)` if handled, or `(False, None)` to fall back to `_find_all`."""
    if string is not None:
        if type(string) is str and string:
            s_is_str = True
        elif isinstance(string, _Pattern):
            s_is_str = False
        else:
            return False, None
    else:
        s_is_str = False

    name_mode = 0
    req_name = None
    if name is not None and name is not True:
        if type(name) is str:
            if ":" in name:
                return False, None
            name_mode = 1
            req_name = name
        elif isinstance(name, (list, tuple, set)):
            norm = _normalize_plain_name_seq(name)
            if norm is None:
                return False, None
            name_mode = 2
            req_name = norm if len(norm) <= 3 else frozenset(norm)
        else:
            return False, None

    checks = _compile_simple_find_checks(attrs, kwargs)
    if checks is None:
        return False, None

    out = []
    append = out.append
    if string is not None:
        for tag in cands:
            if name_mode == 1 and tag.name != req_name:
                continue
            if name_mode == 2 and tag.name not in req_name:
                continue
            if checks and not _tag_matches_checks(tag, checks):
                continue
            if _tag_matches_string(tag, string, s_is_str):
                append(tag)
                if limit and len(out) >= limit:
                    break
        return True, out

    if not checks:
        if name_mode == 0:
            return True, list(cands[:limit] if limit else cands)
        if name_mode == 1:
            for tag in cands:
                if tag.name == req_name:
                    append(tag)
                    if limit and len(out) >= limit:
                        break
            return True, out
        for tag in cands:
            if tag.name in req_name:
                append(tag)
                if limit and len(out) >= limit:
                    break
        return True, out

    if name_mode == 0:
        for tag in cands:
            if _tag_matches_checks(tag, checks):
                append(tag)
                if limit and len(out) >= limit:
                    break
        return True, out
    if name_mode == 1:
        for tag in cands:
            if tag.name == req_name and _tag_matches_checks(tag, checks):
                append(tag)
                if limit and len(out) >= limit:
                    break
        return True, out
    for tag in cands:
        if tag.name in req_name and _tag_matches_checks(tag, checks):
            append(tag)
            if limit and len(out) >= limit:
                break
    return True, out


def _fast_find_strings(root_tag, recursive, string_arg, limit):
    """Fast iterative search for `find_all(string=str|Pattern)` / `find(string=str|Pattern)`.
    Matches all `NavigableString` subclasses (identical to BS4's `_find_all(string=...)`)."""
    if recursive:
        rd = root_tag.__dict__
        if type(root_tag) is IndexedSoup and rd.get("_c_mode"):
            c_root = rd.get("_c_root")
            if c_root is not None:
                return _c_find_strings(root_tag, c_root, root_tag, string_arg, limit, is_soup_root=True)
        elif "_ch" not in rd and "_c_el" in rd:
            c_el = rd["_c_el"]
            c_soup = rd.get("_c_soup")
            if c_el is not None and c_soup is not None:
                return _c_find_strings(root_tag, c_el, c_soup, string_arg, limit, is_soup_root=False)
    _Tag = Tag
    _NavStr = NavigableString
    _str = str
    is_str = type(string_arg) is _str

    root_ch = root_tag._ch
    if root_ch is None:
        root_ch = root_tag.contents
    if not root_ch:
        return []

    if not recursive:
        out = []
        append = out.append
        if is_str:
            for i, c in enumerate(root_ch):
                tc = type(c)
                if tc is _str:
                    if c == string_arg:
                        append(_ch_get(root_tag, root_ch, i))
                        if limit and len(out) >= limit:
                            break
                elif (tc is _NavStr or isinstance(c, _NavStr)) and c == string_arg:
                    append(c)
                    if limit and len(out) >= limit:
                        break
        else:
            search = string_arg.search
            for i, c in enumerate(root_ch):
                tc = type(c)
                if tc is _str:
                    if search(c) is not None:
                        append(_ch_get(root_tag, root_ch, i))
                        if limit and len(out) >= limit:
                            break
                elif (tc is _NavStr or isinstance(c, _NavStr)) and search(c) is not None:
                    append(c)
                    if limit and len(out) >= limit:
                        break
        return out

    out = []
    append = out.append
    stack = [[root_tag, root_ch, 0]]
    if is_str:
        while stack:
            frame = stack[-1]
            parent, ch, i = frame[0], frame[1], frame[2]
            n = len(ch)
            while i < n:
                node = ch[i]
                tn = type(node)
                if tn is _str:
                    if node == string_arg:
                        append(_ch_get(parent, ch, i))
                        if limit and len(out) >= limit:
                            return out
                    i += 1
                elif tn is _Tag or isinstance(node, _Tag):
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    i += 1
                    if sub:
                        frame[2] = i
                        stack.append([node, sub, 0])
                        break
                elif tn is _NavStr or isinstance(node, _NavStr):
                    if node == string_arg:
                        append(node)
                        if limit and len(out) >= limit:
                            return out
                    i += 1
                else:
                    i += 1
            else:
                stack.pop()
    else:
        search = string_arg.search
        skip_nl = search("\n") is None
        skip_sp = search(" ") is None
        if skip_nl and skip_sp:
            while stack:
                frame = stack[-1]
                parent, ch, i = frame[0], frame[1], frame[2]
                n = len(ch)
                while i < n:
                    node = ch[i]
                    tn = type(node)
                    if tn is _str:
                        if node != "\n" and node != " " and search(node) is not None:
                            append(_ch_get(parent, ch, i))
                            if limit and len(out) >= limit:
                                return out
                        i += 1
                    elif tn is _Tag or isinstance(node, _Tag):
                        sub = node._ch
                        if sub is None:
                            sub = node.contents
                        i += 1
                        if sub:
                            frame[2] = i
                            stack.append([node, sub, 0])
                            break
                    elif tn is _NavStr or isinstance(node, _NavStr):
                        if node != "\n" and node != " " and search(node) is not None:
                            append(node)
                            if limit and len(out) >= limit:
                                return out
                        i += 1
                    else:
                        i += 1
                else:
                    stack.pop()
        else:
            while stack:
                frame = stack[-1]
                parent, ch, i = frame[0], frame[1], frame[2]
                n = len(ch)
                while i < n:
                    node = ch[i]
                    tn = type(node)
                    if tn is _str:
                        if search(node) is not None:
                            append(_ch_get(parent, ch, i))
                            if limit and len(out) >= limit:
                                return out
                        i += 1
                    elif tn is _Tag or isinstance(node, _Tag):
                        sub = node._ch
                        if sub is None:
                            sub = node.contents
                        i += 1
                        if sub:
                            frame[2] = i
                            stack.append([node, sub, 0])
                            break
                    elif tn is _NavStr or isinstance(node, _NavStr):
                        if search(node) is not None:
                            append(node)
                            if limit and len(out) >= limit:
                                return out
                        i += 1
                    else:
                        i += 1
                else:
                    stack.pop()
    return out


def _narrow_candidates(
    all_tags, by_tag, by_class, by_id, by_attr, by_attr_val, get_tag_pos, name, attrs, kwargs
):
    """Return a proven superset list of candidate Tags in document order, or None to fall back."""
    best = None
    name_lists = None
    name_total = 0

    if type(name) is str:
        if ":" not in name:
            best = by_tag.get(name, ())
            if not best:
                return ()
    elif isinstance(name, (list, tuple, set)) and name:
        norm = _normalize_plain_name_seq(name)
        if norm is not None:
            matched_lists = []
            for x in norm:
                c = by_tag.get(x)
                if c:
                    matched_lists.append(c)
            if not matched_lists:
                return ()
            if len(matched_lists) == 1:
                best = matched_lists[0]
            else:
                name_lists = matched_lists
                name_total = sum(len(lst) for lst in matched_lists)

    attr_items = None
    if attrs:
        if type(attrs) is dict:
            attr_items = list(attrs.items())
        elif isinstance(attrs, dict):
            attr_items = list(attrs.items())
        else:
            attr_items = [("class", attrs)]
    if kwargs:
        if attr_items is None:
            attr_items = []
        for k, v in kwargs.items():
            if k == "_stacklevel":
                continue
            if k == "class_":
                k = "class"
            attr_items.append((k, v))

    if attr_items:
        indexed_val_attrs = _INDEXED_VAL_ATTRS
        by_attr_dict = by_attr if type(by_attr) is dict else None
        deferred_attr_keys = None

        for k, v in attr_items:
            cand = None
            tv = type(v)
            if k == "class":
                if tv is str and v:
                    if " " not in v and "\t" not in v and "\n" not in v:
                        cand = by_class.get(v, ())
                    else:
                        tokens = v.split()
                        if tokens:
                            for tok in tokens:
                                c = by_class.get(tok, ())
                                if not c:
                                    return ()
                                if cand is None or len(c) < len(cand):
                                    cand = c
                elif (tv is list or tv is tuple or tv is set) and v and all(type(x) is str and x for x in v):
                    matched_lists = []
                    for item in v:
                        if " " not in item and "\t" not in item and "\n" not in item:
                            c = by_class.get(item)
                            if c:
                                matched_lists.append(c)
                        else:
                            toks = item.split()
                            if toks:
                                sub_best = None
                                for tok in toks:
                                    c = by_class.get(tok)
                                    if not c:
                                        sub_best = None
                                        break
                                    if sub_best is None or len(c) < len(sub_best):
                                        sub_best = c
                                if sub_best:
                                    matched_lists.append(sub_best)
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        seen = set()
                        merged = []
                        for lst in matched_lists:
                            for t in lst:
                                tid = id(t)
                                if tid not in seen:
                                    seen.add(tid)
                                    merged.append(t)
                        tag_pos = get_tag_pos()
                        merged.sort(key=lambda t: tag_pos[id(t)])
                        cand = merged
                elif v is True or isinstance(v, re.Pattern):
                    if by_attr_dict is not None:
                        cand = by_attr_dict.get("class", ())
                    else:
                        if deferred_attr_keys is None:
                            deferred_attr_keys = ["class"]
                        else:
                            deferred_attr_keys.append("class")
            elif k == "id":
                if tv is str and v:
                    cand = by_id.get(v, ())
                elif (tv is list or tv is tuple or tv is set) and v and all(type(x) is str and x for x in v):
                    matched_lists = [by_id[x] for x in v if x in by_id]
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        seen = set()
                        merged = []
                        for lst in matched_lists:
                            for t in lst:
                                tid = id(t)
                                if tid not in seen:
                                    seen.add(tid)
                                    merged.append(t)
                        tag_pos = get_tag_pos()
                        merged.sort(key=lambda t: tag_pos[id(t)])
                        cand = merged
                elif isinstance(v, re.Pattern):
                    matched_lists = [by_id[iv] for iv in by_id if v.search(iv)]
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        cand = [t for lst in matched_lists for t in lst]
                        tag_pos = get_tag_pos()
                        cand.sort(key=lambda t: tag_pos[id(t)])
                elif v is True:
                    if by_attr_dict is not None:
                        cand = by_attr_dict.get("id", ())
                    else:
                        if deferred_attr_keys is None:
                            deferred_attr_keys = ["id"]
                        else:
                            deferred_attr_keys.append("id")
            else:
                if tv is str and v:
                    if k in indexed_val_attrs:
                        cand = by_attr_val.get((k, v), ())
                    elif by_attr_dict is not None:
                        cand = by_attr_dict.get(k, ())
                    else:
                        if deferred_attr_keys is None:
                            deferred_attr_keys = [k]
                        else:
                            deferred_attr_keys.append(k)
                elif (
                    (tv is list or tv is tuple or tv is set)
                    and v
                    and k in indexed_val_attrs
                    and all(type(x) is str and x for x in v)
                ):
                    matched_lists = [by_attr_val[(k, x)] for x in v if (k, x) in by_attr_val]
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        seen = set()
                        merged = []
                        for lst in matched_lists:
                            for t in lst:
                                tid = id(t)
                                if tid not in seen:
                                    seen.add(tid)
                                    merged.append(t)
                        tag_pos = get_tag_pos()
                        merged.sort(key=lambda t: tag_pos[id(t)])
                        cand = merged
                elif isinstance(v, re.Pattern):
                    if k in indexed_val_attrs and not v.search("") and (
                        type(by_attr_val) is _LazyAttrValMap or len(by_attr_val) <= 256
                    ):
                        if type(by_attr_val) is _LazyAttrValMap:
                            matched_lists = by_attr_val.match_regex(k, v)
                        else:
                            matched_lists = [
                                lst for pk, lst in by_attr_val.items()
                                if pk[0] == k and v.search(pk[1])
                            ]
                        if not matched_lists:
                            return ()
                        if len(matched_lists) == 1:
                            cand = matched_lists[0]
                        else:
                            seen = set()
                            merged = []
                            for lst in matched_lists:
                                for t in lst:
                                    tid = id(t)
                                    if tid not in seen:
                                        seen.add(tid)
                                        merged.append(t)
                            tag_pos = get_tag_pos()
                            merged.sort(key=lambda t: tag_pos[id(t)])
                            cand = merged
                    elif by_attr_dict is not None:
                        cand = by_attr_dict.get(k, ())
                    else:
                        if deferred_attr_keys is None:
                            deferred_attr_keys = [k]
                        else:
                            deferred_attr_keys.append(k)
                elif v is True:
                    if by_attr_dict is not None:
                        cand = by_attr_dict.get(k, ())
                    else:
                        if deferred_attr_keys is None:
                            deferred_attr_keys = [k]
                        else:
                            deferred_attr_keys.append(k)

            if cand is not None:
                if not cand:
                    return ()
                if best is None or len(cand) < len(best):
                    best = cand

        if deferred_attr_keys is not None:
            if by_attr._by_attr is not None:
                ba = by_attr._by_attr
                for dk in deferred_attr_keys:
                    cand = ba.get(dk, ())
                    if not cand:
                        return ()
                    if best is None or len(cand) < len(best):
                        best = cand
            elif best is None:
                if all_tags is None:
                    all_tags = by_attr.all_tags
                dk0 = deferred_attr_keys[0]
                best = [t for t in all_tags if dk0 in t.attrs]
                if not best:
                    return ()
                for dk in deferred_attr_keys[1:]:
                    best = [t for t in best if dk in t.attrs]
                    if not best:
                        return ()

    if name_lists is not None and (best is None or name_total < len(best)):
        merged = [t for lst in name_lists for t in lst]
        tag_pos = get_tag_pos()
        merged.sort(key=lambda t: tag_pos[id(t)])
        best = merged

    if best is None and (name is True or name is None):
        return by_attr.all_tags if all_tags is None else all_tags
    return best


_MULTI_VAL_ATTRS_ALL = frozenset((
    "class", "rel", "rev", "headers", "accept-charset",
    "archive", "sizes", "sandbox", "for", "accesskey", "dropzone",
))


def _narrow_candidates_c(soup, idx, name, attrs, kwargs):
    """Pure-C candidate narrowing for `_CSoupIndex`: compares lengths and pre-filters
    on raw C `_Element` lists, wrapping ONLY the final surviving candidates."""
    c_by_tag = idx._c_by_tag
    c_by_class = idx._c_by_class
    c_by_id = idx._c_by_id
    c_by_attr_cache = idx._c_by_attr_cache
    get_bav = idx._get_c_by_attr_val
    c_present_attrs = idx._c_present_attrs

    def _c_attr_cands(attr_k, cur_best):
        c = c_by_attr_cache.get(attr_k)
        if c is not None:
            return c
        if c_present_attrs is not None and attr_k not in c_present_attrs:
            c_by_attr_cache[attr_k] = ()
            return ()
        if c_present_attrs is None and attr_k.isascii() and not soup.raw_might_contain_ci(attr_k.lower().encode("ascii")):
            c_by_attr_cache[attr_k] = ()
            return ()
        if cur_best is not None and len(cur_best) <= 64:
            return None
        return idx._get_c_by_attr(attr_k)

    best = None
    name_str = None
    name_set = None
    name_lists = None
    name_total = 0

    if type(name) is str:
        if ":" not in name:
            name_str = name
            best = c_by_tag.get(name, ())
            if not best:
                return ()
    elif isinstance(name, (list, tuple, set)) and name:
        norm = _normalize_plain_name_seq(name)
        if norm is not None:
            matched_lists = []
            for x in norm:
                c = c_by_tag.get(x)
                if c:
                    matched_lists.append(c)
            if not matched_lists:
                return ()
            name_set = frozenset(norm)
            if len(matched_lists) == 1:
                best = matched_lists[0]
            else:
                name_lists = matched_lists
                name_total = sum(len(lst) for lst in matched_lists)

    attr_items = None
    if attrs:
        if type(attrs) is dict or isinstance(attrs, dict):
            attr_items = list(attrs.items())
        else:
            attr_items = [("class", attrs)]
    if kwargs:
        if attr_items is None:
            attr_items = []
        for k, v in kwargs.items():
            if k == "_stacklevel":
                continue
            if k == "class_":
                k = "class"
            attr_items.append((k, v))

    if attr_items:
        indexed_val_attrs = _INDEXED_VAL_ATTRS
        for k, v in attr_items:
            cand = None
            tv = type(v)
            if k == "class":
                if tv is str and v:
                    if " " not in v and "\t" not in v and "\n" not in v:
                        cand = c_by_class.get(v, ())
                    else:
                        tokens = v.split()
                        if tokens:
                            for tok in tokens:
                                c = c_by_class.get(tok, ())
                                if not c:
                                    return ()
                                if cand is None or len(c) < len(cand):
                                    cand = c
                elif (tv is list or tv is tuple or tv is set) and v and all(type(x) is str and x for x in v):
                    matched_lists = []
                    for item in v:
                        if " " not in item and "\t" not in item and "\n" not in item:
                            c = c_by_class.get(item)
                            if c:
                                matched_lists.append(c)
                        else:
                            toks = item.split()
                            if toks:
                                sub_best = None
                                for tok in toks:
                                    c = c_by_class.get(tok)
                                    if not c:
                                        sub_best = None
                                        break
                                    if sub_best is None or len(c) < len(sub_best):
                                        sub_best = c
                                if sub_best:
                                    matched_lists.append(sub_best)
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        seen = set()
                        merged = []
                        for lst in matched_lists:
                            for el in lst:
                                if el not in seen:
                                    seen.add(el)
                                    merged.append(el)
                        merged.sort(key=_c_doc_key)
                        cand = merged
                elif v is True or isinstance(v, re.Pattern):
                    cand = _c_attr_cands("class", best)
            elif k == "id":
                if tv is str and v:
                    cand = c_by_id.get(v, ())
                elif (tv is list or tv is tuple or tv is set) and v and all(type(x) is str and x for x in v):
                    matched_lists = [c_by_id[x] for x in v if x in c_by_id]
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        seen = set()
                        merged = []
                        for lst in matched_lists:
                            for el in lst:
                                if el not in seen:
                                    seen.add(el)
                                    merged.append(el)
                        merged.sort(key=_c_doc_key)
                        cand = merged
                elif isinstance(v, re.Pattern):
                    search = v.search
                    matched_lists = [els for iv, els in c_by_id.items() if search(iv)]
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        cand = [el for lst in matched_lists for el in lst]
                        cand.sort(key=_c_doc_key)
                elif v is True:
                    cand = _c_attr_cands("id", best)
            else:
                if tv is str and v:
                    if k in indexed_val_attrs:
                        cm = get_bav(k)
                        cand = cm.get(v, ()) if cm else ()
                    else:
                        cand = _c_attr_cands(k, best)
                elif (
                    (tv is list or tv is tuple or tv is set)
                    and v
                    and k in indexed_val_attrs
                    and all(type(x) is str and x for x in v)
                ):
                    cm = get_bav(k)
                    if not cm:
                        return ()
                    matched_lists = [cm[x] for x in v if x in cm]
                    if not matched_lists:
                        return ()
                    if len(matched_lists) == 1:
                        cand = matched_lists[0]
                    else:
                        seen = set()
                        merged = []
                        for lst in matched_lists:
                            for el in lst:
                                if el not in seen:
                                    seen.add(el)
                                    merged.append(el)
                        merged.sort(key=_c_doc_key)
                        cand = merged
                elif isinstance(v, re.Pattern):
                    if k in indexed_val_attrs and not v.search(""):
                        cm = get_bav(k)
                        if not cm:
                            return ()
                        search = v.search
                        matched_lists = [els for val, els in cm.items() if search(val)]
                        if not matched_lists:
                            return ()
                        if len(matched_lists) == 1:
                            cand = matched_lists[0]
                        else:
                            seen = set()
                            merged = []
                            for lst in matched_lists:
                                for el in lst:
                                    if el not in seen:
                                        seen.add(el)
                                        merged.append(el)
                            merged.sort(key=_c_doc_key)
                            cand = merged
                    else:
                        cand = _c_attr_cands(k, best)
                elif v is True:
                    cand = _c_attr_cands(k, best)

            if cand is not None:
                if not cand:
                    return ()
                if best is None or len(cand) < len(best):
                    best = cand

    if name_lists is not None and (best is None or name_total < len(best)):
        merged = [el for lst in name_lists for el in lst]
        merged.sort(key=_c_doc_key)
        best = merged

    if best is None:
        if name is True or name is None:
            return idx.all_tags
        return None

    # Pre-filter raw C elements BEFORE wrapping into BS4 Tags!
    if name_str is not None:
        best = [el for el in best if el.tag == name_str]
        if not best:
            return ()
    elif name_set is not None:
        best = [el for el in best if el.tag in name_set]
        if not best:
            return ()

    if attr_items:
        multi_val = _MULTI_VAL_ATTRS_ALL
        for k, v in attr_items:
            tv = type(v)
            if tv is str and v:
                if k == "class":
                    if " " not in v and "\t" not in v and "\n" not in v:
                        best = [el for el in best if (cv := el.get("class")) is not None and (cv == v or v in cv.split())]
                elif k not in multi_val:
                    best = [el for el in best if el.get(k) == v]
            elif v is True:
                best = [el for el in best if k in el.attrib]
            elif isinstance(v, re.Pattern) and k not in multi_val:
                search = v.search
                best = [el for el in best if (av := el.get(k)) is not None and search(av) is not None]
            if not best:
                return ()

    wrap = soup._wrap_c
    return [wrap(el) for el in best]


class _SoupIndex:
    __slots__ = (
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
        "in_template",
        "corr_string_parents",
        "star_string_parents",
        "manuscript_parents",
        "_tag_pos",
        "_head_idx_cache",
        "_class_names_str",
        "_class_names_lower",
        "_id_names_str",
        "_id_names_lower",
    )

    def __init__(self, soup):
        all_tags = []
        by_tag = {}
        has_upper_tag = False
        by_class = {}
        by_id = {}
        has_upper_attr = False
        by_attr_val = {}
        in_template = set()
        corr_string_parents = []
        star_string_parents = []
        manuscript_parents = []

        # Iterative pre-order walk of Tag descendants, tracking <template> subtrees
        # and scanning interesting NavigableString/CData leaves in the same single pass.
        stack = []
        tpl_stack = []
        _Tag = Tag
        _NavStr = NavigableString
        _CData = CData
        _str = str
        _list = list
        soup_ch = soup._ch
        if soup_ch is None:
            soup_ch = soup.contents
        for child in reversed(soup_ch):
            ct = type(child)
            if ct is _Tag or isinstance(child, _Tag):
                stack.append(child)
                tpl_stack.append(False)

        indexed_val_attrs = _INDEXED_VAL_ATTRS

        while stack:
            node = stack.pop()
            in_tpl = tpl_stack.pop()

            all_tags.append(node)
            if in_tpl:
                in_template.add(id(node))

            tname = node.name
            lst = by_tag.get(tname)
            if lst is None:
                by_tag[tname] = [node]
            else:
                lst.append(node)
            if not has_upper_tag and not tname.islower() and tname.lower() != tname:
                has_upper_tag = True

            attrs = node.attrs
            if attrs:
                for k, v in attrs.items():
                    if not has_upper_attr and not k.islower() and k.lower() != k:
                        has_upper_attr = True

                    if k == "class":
                        tv = type(v)
                        if tv is _list:
                            for c in v:
                                if c:
                                    cl = by_class.get(c)
                                    if cl is None:
                                        by_class[c] = [node]
                                    elif cl[-1] is not node:
                                        cl.append(node)
                        elif tv is _str and v:
                            for c in v.split():
                                cl = by_class.get(c)
                                if cl is None:
                                    by_class[c] = [node]
                                elif cl[-1] is not node:
                                    cl.append(node)
                    elif k == "id":
                        if type(v) is _str and v:
                            il = by_id.get(v)
                            if il is None:
                                by_id[v] = [node]
                            else:
                                il.append(node)
                    else:
                        kl = k if k in indexed_val_attrs else (k.lower() if not k.islower() else k)
                        if kl in indexed_val_attrs:
                            tv = type(v)
                            if tv is _str:
                                if v:
                                    pk = (kl, v)
                                    vl = by_attr_val.get(pk)
                                    if vl is None:
                                        by_attr_val[pk] = [node]
                                    elif vl[-1] is not node:
                                        vl.append(node)
                            elif tv is _list:
                                for item in v:
                                    if item:
                                        pk = (kl, item)
                                        vl = by_attr_val.get(pk)
                                        if vl is None:
                                            by_attr_val[pk] = [node]
                                        elif vl[-1] is not node:
                                            vl.append(node)
                                if len(v) > 1:
                                    joined = " ".join(v)
                                    if joined:
                                        pk = (kl, joined)
                                        vl = by_attr_val.get(pk)
                                        if vl is None:
                                            by_attr_val[pk] = [node]
                                        elif vl[-1] is not node:
                                            vl.append(node)

            children = node._ch
            if children is None:
                children = node.contents
            if children:
                child_in_tpl = in_tpl or (tname == "template" or (has_upper_tag and tname.lower() == "template"))
                for child in reversed(children):
                    ct = type(child)
                    if ct is _Tag:
                        stack.append(child)
                        tpl_stack.append(child_in_tpl)
                    elif ct is _str or ct is _NavStr or ct is _CData:
                        if "*" in child or "\u2217" in child:
                            if not star_string_parents or star_string_parents[-1] is not node:
                                star_string_parents.append(node)
                        if ("rr" in child or "RR" in child or "Rr" in child or "rR" in child) and "correspond" in child.lower():
                            if not corr_string_parents or corr_string_parents[-1] is not node:
                                corr_string_parents.append(node)
                        if len(child) <= 20 and "Manuscript" in child:
                            if not manuscript_parents or manuscript_parents[-1] is not node:
                                manuscript_parents.append(node)
                    elif isinstance(child, _Tag):
                        stack.append(child)
                        tpl_stack.append(child_in_tpl)

        if has_upper_tag:
            by_tag_lower = {}
            for node in all_tags:
                tl = node.name.lower()
                lst = by_tag_lower.get(tl)
                if lst is None:
                    by_tag_lower[tl] = [node]
                else:
                    lst.append(node)
        else:
            by_tag_lower = by_tag

        self._all_tags = all_tags
        self._dead_all_ids = None
        self.by_tag = by_tag
        self.by_tag_lower = by_tag_lower
        self.by_class = by_class
        self.by_id = by_id
        self._by_attr = None
        self._by_attr_lower = None
        self._has_upper_attr = has_upper_attr
        self.by_attr_val = by_attr_val
        self.in_template = in_template
        self.corr_string_parents = corr_string_parents
        self.star_string_parents = star_string_parents
        self.manuscript_parents = manuscript_parents
        self._tag_pos = None
        self._head_idx_cache = None
        self._class_names_str = None
        self._class_names_lower = None
        self._id_names_str = None
        self._id_names_lower = None

    @property
    def all_tags(self):
        dead = self._dead_all_ids
        if dead is not None:
            self._all_tags = [t for t in self._all_tags if id(t) not in dead]
            self._dead_all_ids = None
        return self._all_tags

    @property
    def half_all_tags(self):
        return len(self._all_tags) >> 1

    @property
    def has_manuscript(self):
        return bool(self.manuscript_parents)

    @property
    def by_attr(self):
        ba = self._by_attr
        if ba is None:
            ba = {}
            has_upper = False
            for node in self.all_tags:
                attrs = node.attrs
                if attrs:
                    for k in attrs:
                        lst = ba.get(k)
                        if lst is None:
                            ba[k] = [node]
                        else:
                            lst.append(node)
                        if not has_upper and not k.islower() and k.lower() != k:
                            has_upper = True
            self._by_attr = ba
            self._has_upper_attr = has_upper
            if not has_upper:
                self._by_attr_lower = ba
        return ba

    @property
    def by_attr_lower(self):
        bal = self._by_attr_lower
        if bal is None:
            ba = self.by_attr
            if not self._has_upper_attr:
                self._by_attr_lower = ba
                return ba
            bal = {}
            for node in self.all_tags:
                attrs = node.attrs
                if attrs:
                    for k in attrs:
                        kl = k.lower()
                        lst = bal.get(kl)
                        if lst is None:
                            bal[kl] = [node]
                        elif lst[-1] is not node:
                            lst.append(node)
            self._by_attr_lower = bal
        return bal

    @property
    def tag_pos(self):
        pos = self._tag_pos
        if pos is None:
            pos = {id(t): i for i, t in enumerate(self.all_tags)}
            self._tag_pos = pos
        return pos

    @property
    def class_names_str(self):
        s = self._class_names_str
        if s is None:
            s = "\x00".join(self.by_class)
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
            s = "\x00".join(self.by_id)
            self._id_names_str = s
        return s

    @property
    def id_names_lower(self):
        s = self._id_names_lower
        if s is None:
            s = self.id_names_str.lower()
            self._id_names_lower = s
        return s

    def get_head_index(self, head_tag):
        cache = self._head_idx_cache
        if cache is not None and cache[0] is head_tag:
            return cache[1]
        hidx = _HeadIndex(head_tag)
        self._head_idx_cache = (head_tag, hidx)
        return hidx


_HOOKED = False
_IN_INIT = 0
_ORIG_EXTRACT = None
_DEFAULT_INTERESTING = (NavigableString, CData)


def _lazy_extract(el, _self_index=None):
    ed = el.__dict__
    ce = ed.get("_c_el")
    if ce is not None:
        cs = ed.get("_c_soup")
        if cs is None or cs._c_mode:
            cp = ce.getparent()
            if cp is not None:
                tl = ce.tail
                if tl:
                    prev = ce.getprevious()
                    if prev is not None:
                        prev.tail = (prev.tail or "") + tl
                    else:
                        cp.text = (cp.text or "") + tl
                    ce.tail = None
                cp.remove(ce)
                if cs is not None:
                    ptag = cs._c_to_tag.get(cp)
                    if ptag is not None:
                        pch = ptag.__dict__.get("_ch")
                        if pch is not None:
                            for i, c in enumerate(pch):
                                if c is el:
                                    del pch[i]
                                    break
            ed["parent"] = None
            return el
    parent = el.parent
    if parent is None:
        return el
    pch = parent._ch
    if pch is None:
        pch = parent.__dict__.get("contents")
    if pch is not None:
        if _self_index is not None and 0 <= _self_index < len(pch) and pch[_self_index] is el:
            del pch[_self_index]
        else:
            for i, c in enumerate(pch):
                if c is el:
                    del pch[i]
                    break
    el.parent = None
    return el


def _make_lazy_subtree(root):
    """Strip eager link pointers from `root` (and its subtree) and ensure `_ch` on Tags."""
    _Tag = Tag
    stack = [root]
    while stack:
        node = stack.pop()
        d = node.__dict__
        d.pop("next_sibling", None)
        d.pop("previous_sibling", None)
        d.pop("next_element", None)
        d.pop("previous_element", None)
        if type(node) is _Tag or isinstance(node, _Tag):
            ch = d.get("_ch")
            if ch is None:
                ch = d.get("contents")
                if ch is None:
                    ch = []
                d["_ch"] = ch
            for c in ch:
                if type(c) is not str:
                    stack.append(c)


def _materialize_links_subtree(root):
    """Materialize eager BS4 link pointers and NavigableStrings on a lazy subtree before
    inserting it into a non-lazy plain BeautifulSoup parent."""
    _Tag = Tag
    _str = str
    _snew = str.__new__
    _Nav = NavigableString
    prev_el = None

    def _walk(node, parent, prev_sib):
        nonlocal prev_el
        d = node.__dict__
        d["parent"] = parent
        d["previous_sibling"] = prev_sib
        d["next_sibling"] = None
        if prev_sib is not None:
            prev_sib.__dict__["next_sibling"] = node
        d["previous_element"] = prev_el
        d["next_element"] = None
        if prev_el is not None:
            prev_el.__dict__["next_element"] = node
        prev_el = node
        if type(node) is _Tag or isinstance(node, _Tag):
            ch = d.pop("_ch", None)
            if ch is None:
                ch = d.get("contents", [])
            d["contents"] = ch
            ps = None
            for i, c in enumerate(ch):
                if type(c) is _str:
                    c = _snew(_Nav, c)
                    ch[i] = c
                _walk(c, node, ps)
                ps = c

    _walk(root, None, None)


class _LazyContentsDescriptor:
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        ch = obj._ch
        if ch is not None:
            _str = str
            _snew = str.__new__
            _Nav = NavigableString
            for i, c in enumerate(ch):
                if type(c) is _str:
                    ns = _snew(_Nav, c)
                    ns.parent = obj
                    ch[i] = ns
            obj.__dict__["contents"] = ch
            return ch
        return None


class _LazyNextSiblingDescriptor:
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        parent = obj.parent
        if parent is None:
            return None
        pch = parent._ch
        if pch is None:
            pch = parent.__dict__.get("contents")
        if not pch:
            return None
        for i, c in enumerate(pch):
            if c is obj:
                if i + 1 < len(pch):
                    return _ch_get(parent, pch, i + 1)
                return None
        return None


class _LazyPrevSiblingDescriptor:
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        parent = obj.parent
        if parent is None:
            return None
        pch = parent._ch
        if pch is None:
            pch = parent.__dict__.get("contents")
        if not pch:
            return None
        for i, c in enumerate(pch):
            if c is obj:
                if i > 0:
                    return _ch_get(parent, pch, i - 1)
                return None
        return None


class _LazyNextElementDescriptor:
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        if isinstance(obj, BeautifulSoup):
            return None
        if isinstance(obj, Tag):
            ch = obj._ch
            if ch is None:
                ch = obj.__dict__.get("contents")
            if ch:
                return _ch_get(obj, ch, 0)
        cur = obj
        parent = cur.parent
        while parent is not None:
            pch = parent._ch
            if pch is None:
                pch = parent.__dict__.get("contents")
            if pch:
                for i, c in enumerate(pch):
                    if c is cur:
                        if i + 1 < len(pch):
                            return _ch_get(parent, pch, i + 1)
                        break
            cur = parent
            parent = cur.parent
        return None


class _LazyPrevElementDescriptor:
    __slots__ = ()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        parent = obj.parent
        if parent is None:
            return None
        pch = parent._ch
        if pch is None:
            pch = parent.__dict__.get("contents")
        if not pch:
            return None
        idx = -1
        for i, c in enumerate(pch):
            if c is obj:
                idx = i
                break
        if idx < 0:
            return None
        if idx == 0:
            return None if isinstance(parent, BeautifulSoup) else parent
        cur = _ch_get(parent, pch, idx - 1)
        _Tag = Tag
        while type(cur) is _Tag or isinstance(cur, _Tag):
            cch = cur._ch
            if cch is None:
                cch = cur.__dict__.get("contents")
            if not cch:
                break
            cur = _ch_get(cur, cch, len(cch) - 1)
        return cur


def _install_mutation_hooks():
    global _HOOKED, _ORIG_EXTRACT
    if _HOOKED:
        return
    _HOOKED = True

    orig_extract = PageElement.extract
    _ORIG_EXTRACT = orig_extract
    orig_insert = Tag.insert
    orig_setitem = Tag.__setitem__
    orig_delitem = Tag.__delitem__
    orig_tag_find_all = Tag.find_all
    orig_tag_find = Tag.find
    orig_tag_get_text = Tag.get_text
    orig_tag_select = Tag.select
    orig_tag_select_one = Tag.select_one
    orig_tag_string = Tag.string
    orig_tag_all_strings = Tag._all_strings
    orig_tag_descendants = Tag.descendants
    orig_tag_children = Tag.children
    orig_tag_decompose = Tag.decompose
    orig_tag_clear = Tag.clear
    orig_tag_index = Tag.index
    orig_pe_last_descendant = PageElement._last_descendant
    orig_pe_next_siblings = PageElement.next_siblings
    orig_pe_prev_siblings = PageElement.previous_siblings
    orig_pe_next_elements = PageElement.next_elements
    orig_pe_prev_elements = PageElement.previous_elements

    def _find_indexed_root(tag):
        td = tag.__dict__
        cs = td.get("_c_soup")
        if cs is not None and cs._c_mode:
            if cs._extract_ops == 0:
                if "parent" in td:
                    return cs if td["parent"] is not None else None
                ce = td.get("_c_el")
                return cs if ce is not None else None
            if "parent" in td and td["parent"] is None:
                return None
            ce = td.get("_c_el")
            if ce is not None:
                r = ce
                gp = r.getparent()
                while gp is not None:
                    r = gp
                    gp = r.getparent()
                return cs if r is cs._c_root else None
            return None
        p = td.get("parent")
        if p is None:
            return None
        p2 = p.__dict__.get("parent")
        if p2 is None:
            return p if type(p) is IndexedSoup else None
        p3 = p2.__dict__.get("parent")
        if p3 is None:
            return p2 if type(p2) is IndexedSoup else None
        while True:
            nxt = p3.__dict__.get("parent")
            if nxt is None:
                return p3 if type(p3) is IndexedSoup else None
            p3 = nxt

    def _invalidate_root(el, mark_insert=True):
        if _IN_INIT:
            return
        ed = el.__dict__
        if type(el) is IndexedSoup and ed.get("_c_mode"):
            materialize_c_soup(el)
        else:
            cs = ed.get("_c_soup")
            if cs is not None and cs._c_mode:
                if "parent" not in ed or ed["parent"] is not None:
                    materialize_c_soup(cs)
        p = el
        while p is not None:
            parent = p.parent
            if parent is None:
                if type(p) is IndexedSoup:
                    p._idx = None
                    p._pending_rem = None
                    p._str_cache = None
                    p._cache.clear()
                    p._gen += 1
                    if mark_insert:
                        p._has_inserts = True
                return
            p = parent

    def tracked_extract(self, _self_index=None):
        if not _IN_INIT:
            root = _find_indexed_root(self)
            if root is not None:
                if root._c_mode:
                    sd = self.__dict__
                    ce = sd.get("_c_el")
                    if ce is not None and ce is not root._c_root:
                        c_fast_extract_leaves(root, (self,))
                        return self
                    materialize_c_soup(root)
                parent = self.parent
                if parent is not None:
                    if type(self) is Tag or isinstance(self, Tag):
                        if root._idx is not None:
                            return root._fast_extract_single(self, _self_index)
                        root._idx = None
                        root._pending_rem = None
                    root._str_cache = None
                    root._cache.clear()
                    root._gen += 1
        if "next_sibling" not in self.__dict__:
            return _lazy_extract(self, _self_index)
        return orig_extract(self, _self_index=_self_index)

    def tracked_insert(self, position, new_child):
        _invalidate_root(self)
        if isinstance(new_child, PageElement):
            nc_cs = new_child.__dict__.get("_c_soup")
            if nc_cs is not None and nc_cs._c_mode:
                materialize_c_soup(nc_cs)
        d = self.__dict__
        ch = self._ch
        if ch is not None:
            if new_child is None:
                raise ValueError("Cannot insert None into a tag.")
            if new_child is self:
                raise ValueError("Cannot insert a tag into itself.")
            if isinstance(new_child, str) and not isinstance(new_child, NavigableString):
                new_child = NavigableString(new_child)
            if isinstance(new_child, BeautifulSoup):
                for subchild in list(new_child.contents):
                    self.insert(position, subchild)
                    position += 1
                return
            position = min(position, len(ch))
            nc_parent = new_child.parent
            if nc_parent is not None:
                if nc_parent is self:
                    current_index = self.index(new_child)
                    if current_index < position:
                        position -= 1
                new_child.extract()
            _make_lazy_subtree(new_child)
            new_child.parent = self
            ch.insert(position, new_child)
            return
        if isinstance(new_child, PageElement) and "next_sibling" not in new_child.__dict__:
            if new_child.parent is not None:
                new_child.extract()
            _materialize_links_subtree(new_child)
        return orig_insert(self, position, new_child)

    def tracked_setitem(self, key, value):
        _invalidate_root(self)
        return orig_setitem(self, key, value)

    def tracked_delitem(self, key):
        _invalidate_root(self)
        return orig_delitem(self, key)

    _default_sentinel = PageElement.default
    _default_interesting = _DEFAULT_INTERESTING
    _Tag = Tag
    _NavStr = NavigableString
    _CData = CData
    _str = str
    _str_str = str.__str__

    def lazy_tag_len(self):
        ch = self._ch
        return len(ch) if ch is not None else len(self.contents)

    def lazy_is_empty_element(self):
        ch = self._ch
        if ch is not None:
            return len(ch) == 0 and self.can_be_empty_element
        return len(self.contents) == 0 and self.can_be_empty_element

    def lazy_tag_index(self, element):
        ch = self._ch
        if ch is not None:
            for i, child in enumerate(ch):
                if child is element:
                    return i
            raise ValueError("Tag.index: element not in tag")
        return orig_tag_index(self, element)

    def lazy_tag_string_get(self):
        d = self.__dict__
        if "contents" in d:
            return orig_tag_string.fget(self)
        ch = d.get("_ch")
        if ch is None:
            ce = d.get("_c_el")
            if ce is not None:
                n = len(ce)
                if n == 0:
                    if ce.text is None:
                        return None
                    ch = self._ch
                elif n == 1 and ce.text is None and ce[0].tail is None and type(ce[0].tag) is _str:
                    ch = self._ch
                else:
                    return None
            else:
                return orig_tag_string.fget(self)
        if len(ch) != 1:
            return None
        c = ch[0]
        tc = type(c)
        if tc is _str:
            return _ch_get(self, ch, 0)
        if tc is _NavStr or isinstance(c, _NavStr):
            return c
        return c.string

    def lazy_tag_children(self):
        d = self.__dict__
        if "contents" in d:
            return orig_tag_children.fget(self)
        ch = self._ch
        if ch is None:
            return orig_tag_children.fget(self)
        def _gen():
            for i in range(len(ch)):
                yield _ch_get(self, ch, i)
        return _gen()

    def lazy_tag_descendants(self):
        ch = self._ch
        if ch is None:
            return orig_tag_descendants.fget(self)
        def _gen():
            if not ch:
                return
            stack = [[self, ch, 0]]
            while stack:
                frame = stack[-1]
                parent, cur_ch, i = frame[0], frame[1], frame[2]
                n = len(cur_ch)
                if i < n:
                    node = _ch_get(parent, cur_ch, i)
                    frame[2] = i + 1
                    yield node
                    if type(node) is _Tag or isinstance(node, _Tag):
                        sub = node._ch
                        if sub is None:
                            sub = node.contents
                        if sub:
                            stack.append([node, sub, 0])
                else:
                    stack.pop()
        return _gen()

    def lazy_tag_all_strings(self, strip=False, types=_default_sentinel):
        d = self.__dict__
        if strip and "_ch" not in d and "_c_el" in d and "contents" not in d:
            c_el = d["_c_el"]
            c_soup = d.get("_c_soup")
            if c_el is not None and c_soup is not None:
                if types is _default_sentinel:
                    types = self.interesting_string_types
                if types is _default_interesting:
                    c_idx = c_soup._c_idx
                    if c_idx is None or not c_idx._has_sc_anc:
                        return _c_all_strings(c_el, strip, c_soup)
        ch = self._ch
        if ch is None:
            return orig_tag_all_strings(self, strip, types)
        if types is _default_sentinel:
            types = self.interesting_string_types
        def _gen():
            if not ch:
                return
            is_default = types is _default_interesting
            is_single_type = isinstance(types, type)
            stack = [[self, ch, 0]]
            while stack:
                frame = stack[-1]
                parent, cur_ch, i = frame[0], frame[1], frame[2]
                n = len(cur_ch)
                if i < n:
                    node = cur_ch[i]
                    frame[2] = i + 1
                    tn = type(node)
                    if tn is _str:
                        if is_default or types is None or (is_single_type and _NavStr is types) or (not is_single_type and _NavStr in types):
                            if strip:
                                s = node.strip()
                                if s:
                                    yield s
                            else:
                                yield _ch_get(parent, cur_ch, i)
                    elif tn is _Tag or isinstance(node, _Tag):
                        sub = node._ch
                        if sub is None:
                            sub = node.contents
                        if sub:
                            stack.append([node, sub, 0])
                    else:
                        if types is None:
                            if not isinstance(node, _NavStr):
                                continue
                        elif is_single_type:
                            if tn is not types:
                                continue
                        elif tn not in types:
                            continue
                        if strip:
                            s = node.strip()
                            if s:
                                yield s
                        else:
                            yield node
                else:
                    stack.pop()
        return _gen()

    def lazy_tag_decompose(self):
        d = self.__dict__
        if "_ch" not in d and "next_sibling" in d:
            return orig_tag_decompose(self)
        self.extract()
        stack = [self]
        while stack:
            node = stack.pop()
            if type(node) is _Tag or isinstance(node, _Tag):
                nd = node.__dict__
                sub = nd.get("_ch")
                if sub is None:
                    sub = nd.get("contents")
                if sub:
                    for c in sub:
                        if type(c) is not _str:
                            stack.append(c)
            node.__dict__.clear()
            node.contents = []
            node._decomposed = True

    def lazy_tag_clear(self, decompose=False):
        if not _IN_INIT:
            root = _find_indexed_root(self)
            if root is not None and root._c_mode:
                if c_fast_clear_tag(root, self, decompose=decompose):
                    return
                materialize_c_soup(root)
        d = self.__dict__
        ce = d.get("_c_el")
        if ce is not None:
            for child in list(ce):
                ce.remove(child)
                child.tail = None
            ce.text = None
            if "_ch" not in d and "contents" not in d:
                return
        ch = self._ch
        if ch is None:
            return orig_tag_clear(self, decompose=decompose)
        if not ch:
            return
        items = list(ch)
        ch.clear()
        root = None if _IN_INIT else _find_indexed_root(self)
        if root is not None:
            if root._idx is not None:
                tag_items = [c for c in items if type(c) is _Tag or isinstance(c, _Tag)]
                if tag_items:
                    root._queue_removed_tags(tag_items)
            else:
                root._pending_rem = None
            root._str_cache = None
            root._cache.clear()
            root._gen += 1
        if decompose:
            stack = [c for c in items if type(c) is not _str]
            while stack:
                node = stack.pop()
                if type(node) is _Tag or isinstance(node, _Tag):
                    nd = node.__dict__
                    sub = nd.get("_ch")
                    if sub is None:
                        sub = nd.get("contents")
                    if sub:
                        for c in sub:
                            if type(c) is not _str:
                                stack.append(c)
                node.__dict__.clear()
                node.contents = []
                node._decomposed = True
        else:
            for c in items:
                if type(c) is not _str:
                    c.parent = None

    def lazy_pe_last_descendant(self, is_initialized=True, accept_self=True):
        if "next_sibling" in self.__dict__:
            return orig_pe_last_descendant(self, is_initialized, accept_self)
        last_child = self
        while type(last_child) is _Tag or isinstance(last_child, _Tag):
            ch = last_child._ch
            if ch is None:
                ch = last_child.contents
            if not ch:
                break
            last_child = _ch_get(last_child, ch, len(ch) - 1)
        if not accept_self and last_child is self:
            return None
        return last_child

    def lazy_pe_next_siblings(self):
        if "next_sibling" in self.__dict__:
            return orig_pe_next_siblings.fget(self)
        def _gen():
            parent = self.parent
            if parent is None:
                return
            pch = parent._ch
            if pch is None:
                pch = parent.__dict__.get("contents")
            if not pch:
                return
            pos = -1
            for i, c in enumerate(pch):
                if c is self:
                    pos = i
                    break
            if pos < 0:
                return
            cur = self
            while True:
                if cur.parent is not parent:
                    return
                if pos >= len(pch) or pch[pos] is not cur:
                    pos = -1
                    for i, c in enumerate(pch):
                        if c is cur:
                            pos = i
                            break
                    if pos < 0:
                        return
                pos += 1
                if pos >= len(pch):
                    return
                cur = _ch_get(parent, pch, pos)
                yield cur
        return _gen()

    def lazy_pe_prev_siblings(self):
        if "previous_sibling" in self.__dict__:
            return orig_pe_prev_siblings.fget(self)
        def _gen():
            parent = self.parent
            if parent is None:
                return
            pch = parent._ch
            if pch is None:
                pch = parent.__dict__.get("contents")
            if not pch:
                return
            pos = -1
            for i, c in enumerate(pch):
                if c is self:
                    pos = i
                    break
            if pos <= 0:
                return
            cur = self
            while True:
                if cur.parent is not parent:
                    return
                if pos >= len(pch) or pch[pos] is not cur:
                    pos = -1
                    for i, c in enumerate(pch):
                        if c is cur:
                            pos = i
                            break
                    if pos <= 0:
                        return
                pos -= 1
                if pos < 0:
                    return
                cur = _ch_get(parent, pch, pos)
                yield cur
        return _gen()

    def lazy_pe_next_elements(self):
        if "next_element" in self.__dict__:
            return orig_pe_next_elements.fget(self)
        def _gen():
            if isinstance(self, BeautifulSoup):
                return
            # First yield own descendants if Tag
            if type(self) is _Tag or isinstance(self, _Tag):
                ch = self._ch
                if ch is None:
                    ch = self.contents
                if ch:
                    stack = [[self, ch, 0]]
                    while stack:
                        frame = stack[-1]
                        p, cur_ch, i = frame[0], frame[1], frame[2]
                        if i < len(cur_ch):
                            node = _ch_get(p, cur_ch, i)
                            frame[2] = i + 1
                            yield node
                            if type(node) is _Tag or isinstance(node, _Tag):
                                sub = node._ch
                                if sub is None:
                                    sub = node.contents
                                if sub:
                                    stack.append([node, sub, 0])
                        else:
                            stack.pop()
            # Then walk up ancestors yielding subsequent siblings and their subtrees
            cur = self
            parent = cur.parent
            while parent is not None:
                pch = parent._ch
                if pch is None:
                    pch = parent.__dict__.get("contents")
                if pch:
                    idx = -1
                    for i, c in enumerate(pch):
                        if c is cur:
                            idx = i
                            break
                    if idx >= 0 and idx + 1 < len(pch):
                        stack = [[parent, pch, idx + 1]]
                        while stack:
                            frame = stack[-1]
                            p, cur_ch, i = frame[0], frame[1], frame[2]
                            if i < len(cur_ch):
                                node = _ch_get(p, cur_ch, i)
                                frame[2] = i + 1
                                yield node
                                if type(node) is _Tag or isinstance(node, _Tag):
                                    sub = node._ch
                                    if sub is None:
                                        sub = node.contents
                                    if sub:
                                        stack.append([node, sub, 0])
                            else:
                                stack.pop()
                cur = parent
                parent = cur.parent
        return _gen()

    def lazy_pe_prev_elements(self):
        if "previous_element" in self.__dict__:
            return orig_pe_prev_elements.fget(self)
        def _gen():
            cur = self
            parent = cur.parent
            while parent is not None:
                pch = parent._ch
                if pch is None:
                    pch = parent.__dict__.get("contents")
                if pch:
                    idx = -1
                    for i, c in enumerate(pch):
                        if c is cur:
                            idx = i
                            break
                    if idx > 0:
                        for j in range(idx - 1, -1, -1):
                            sib = _ch_get(parent, pch, j)
                            # Yield sib's subtree in reverse pre-order (last descendant first, sib last)
                            if type(sib) is _Tag or isinstance(sib, _Tag):
                                sub = sib._ch
                                if sub is None:
                                    sub = sib.contents
                                if sub:
                                    stack = [[sib, sub, len(sub) - 1]]
                                    while stack:
                                        frame = stack[-1]
                                        p, cur_ch, k = frame[0], frame[1], frame[2]
                                        if k >= 0:
                                            node = _ch_get(p, cur_ch, k)
                                            frame[2] = k - 1
                                            if type(node) is _Tag or isinstance(node, _Tag):
                                                nsub = node._ch
                                                if nsub is None:
                                                    nsub = node.contents
                                                if nsub:
                                                    stack.append([node, nsub, len(nsub) - 1])
                                                    continue
                                            yield node
                                        else:
                                            stack.pop()
                                            yield p
                                else:
                                    yield sib
                            else:
                                yield sib
                if isinstance(parent, BeautifulSoup):
                    return
                yield parent
                cur = parent
                parent = cur.parent
        return _gen()

    def fast_tag_get_text(self, separator="", strip=False, types=_default_sentinel):
        if types is _default_sentinel:
            types = self.interesting_string_types
        d = self.__dict__
        if "_ch" not in d and "_c_el" in d and "contents" not in d:
            c_el = d["_c_el"]
            if c_el is not None:
                if types is _default_interesting:
                    return _c_el_get_text(c_el, separator, strip, d.get("_c_soup"))
                res = _c_el_get_sc_text(c_el, types, separator, strip)
                if res is not None:
                    return res
        if types is not _default_interesting:
            return orig_tag_get_text(self, separator, strip, types)
        contents = self._ch
        if contents is None:
            contents = self.__dict__.get("contents")
        if not contents:
            return ""
        if len(contents) == 1:
            c0 = contents[0]
            tc0 = type(c0)
            if tc0 is _str:
                return c0.strip() if strip else c0
            if tc0 is _NavStr or tc0 is _CData:
                return c0.strip() if strip else _str_str(c0)
        out = []
        append = out.append
        stack = list(reversed(contents))
        pop = stack.pop
        extend = stack.extend
        sc_names = _STRING_CONTAINER_NAMES
        if strip:
            while stack:
                node = pop()
                tn = type(node)
                if tn is _str or tn is _NavStr or tn is _CData:
                    s = node.strip()
                    if s:
                        append(s)
                elif tn is _Tag:
                    nd = node.__dict__
                    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                        cel = nd["_c_el"]
                        if cel is not None:
                            if cel.tag not in sc_names:
                                _c_el_collect_texts(cel, out, True, nd.get("_c_soup"))
                            continue
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        if len(sub) == 1:
                            stack.append(sub[0])
                        else:
                            extend(reversed(sub))
                elif isinstance(node, _Tag):
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        extend(reversed(sub))
        else:
            while stack:
                node = pop()
                tn = type(node)
                if tn is _str or tn is _NavStr or tn is _CData:
                    append(node)
                elif tn is _Tag:
                    nd = node.__dict__
                    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                        cel = nd["_c_el"]
                        if cel is not None:
                            if cel.tag not in sc_names:
                                _c_el_collect_texts(cel, out, False, nd.get("_c_soup"))
                            continue
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        if len(sub) == 1:
                            stack.append(sub[0])
                        else:
                            extend(reversed(sub))
                elif isinstance(node, _Tag):
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        extend(reversed(sub))
        return separator.join(out)

    def _subtag_find_one(contents, recursive, name_mode, name_arg, checks):
        # name_mode: 0=any Tag, 1=exact str, 2=tuple/set of str
        if not recursive:
            for c in contents:
                if type(c) is _Tag or isinstance(c, _Tag):
                    if name_mode == 1 and c.name != name_arg:
                        continue
                    if name_mode == 2 and c.name not in name_arg:
                        continue
                    if checks is not None and not _tag_matches_checks(c, checks):
                        continue
                    return c
            return None
        if name_mode == 0 and checks is None:
            for c in contents:
                if type(c) is _Tag or isinstance(c, _Tag):
                    return c
            return None
        if len(contents) == 1:
            c0 = contents[0]
            if type(c0) is not _Tag and not isinstance(c0, _Tag):
                return None
            stack = [c0]
        else:
            stack = []
            for c in reversed(contents):
                if type(c) is _Tag or isinstance(c, _Tag):
                    stack.append(c)
            if not stack:
                return None
        pop = stack.pop
        if checks is None:
            if name_mode == 1:
                while stack:
                    node = pop()
                    if node.name == name_arg:
                        return node
                    nd = node.__dict__
                    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                        cel = nd["_c_el"]
                        cs = nd.get("_c_soup")
                        if cel is not None and cs is not None:
                            if len(cel) > 0:
                                hit = _c_subtag_find_one(cel, cs, True, 1, name_arg, None, _tag_matches_checks)
                                if hit is not None:
                                    return hit
                            continue
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
            else:
                while stack:
                    node = pop()
                    if node.name in name_arg:
                        return node
                    nd = node.__dict__
                    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                        cel = nd["_c_el"]
                        cs = nd.get("_c_soup")
                        if cel is not None and cs is not None:
                            if len(cel) > 0:
                                hit = _c_subtag_find_one(cel, cs, True, name_mode, name_arg, None, _tag_matches_checks)
                                if hit is not None:
                                    return hit
                            continue
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
            return None
        while stack:
            node = pop()
            if (
                name_mode == 0
                or (name_mode == 1 and node.name == name_arg)
                or (name_mode == 2 and node.name in name_arg)
            ):
                if _tag_matches_checks(node, checks):
                    return node
            nd = node.__dict__
            if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                cel = nd["_c_el"]
                cs = nd.get("_c_soup")
                if cel is not None and cs is not None:
                    if len(cel) > 0:
                        hit = _c_subtag_find_one(cel, cs, True, name_mode, name_arg, checks, _tag_matches_checks)
                        if hit is not None:
                            return hit
                    continue
            sub = node._ch
            if sub is None:
                sub = node.contents
            if sub:
                for ch in reversed(sub):
                    if type(ch) is _Tag or isinstance(ch, _Tag):
                        stack.append(ch)
        return None

    def _subtag_find_many(contents, recursive, name_mode, name_arg, checks, limit):
        out = []
        append = out.append
        if not recursive:
            for c in contents:
                if type(c) is _Tag or isinstance(c, _Tag):
                    if name_mode == 1 and c.name != name_arg:
                        continue
                    if name_mode == 2 and c.name not in name_arg:
                        continue
                    if checks is not None and not _tag_matches_checks(c, checks):
                        continue
                    append(c)
                    if limit and len(out) >= limit:
                        break
            return out
        if len(contents) == 1:
            c0 = contents[0]
            if type(c0) is not _Tag and not isinstance(c0, _Tag):
                return out
            stack = [c0]
        else:
            stack = []
            for c in reversed(contents):
                if type(c) is _Tag or isinstance(c, _Tag):
                    stack.append(c)
            if not stack:
                return out
        pop = stack.pop
        if checks is None:
            if name_mode == 0:
                while stack:
                    node = pop()
                    append(node)
                    if limit and len(out) >= limit:
                        break
                    nd = node.__dict__
                    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                        cel = nd["_c_el"]
                        cs = nd.get("_c_soup")
                        if cel is not None and cs is not None:
                            if len(cel) > 0:
                                rem = (limit - len(out)) if limit else None
                                sub_res = _c_subtag_find_many(cel, cs, True, 0, None, None, rem, _tag_matches_checks)
                                if sub_res:
                                    out.extend(sub_res)
                                    if limit and len(out) >= limit:
                                        break
                            continue
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
            elif name_mode == 1:
                while stack:
                    node = pop()
                    if node.name == name_arg:
                        append(node)
                        if limit and len(out) >= limit:
                            break
                    nd = node.__dict__
                    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                        cel = nd["_c_el"]
                        cs = nd.get("_c_soup")
                        if cel is not None and cs is not None:
                            if len(cel) > 0:
                                rem = (limit - len(out)) if limit else None
                                sub_res = _c_subtag_find_many(cel, cs, True, 1, name_arg, None, rem, _tag_matches_checks)
                                if sub_res:
                                    out.extend(sub_res)
                                    if limit and len(out) >= limit:
                                        break
                            continue
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
            else:
                while stack:
                    node = pop()
                    if node.name in name_arg:
                        append(node)
                        if limit and len(out) >= limit:
                            break
                    nd = node.__dict__
                    if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                        cel = nd["_c_el"]
                        cs = nd.get("_c_soup")
                        if cel is not None and cs is not None:
                            if len(cel) > 0:
                                rem = (limit - len(out)) if limit else None
                                sub_res = _c_subtag_find_many(cel, cs, True, name_mode, name_arg, None, rem, _tag_matches_checks)
                                if sub_res:
                                    out.extend(sub_res)
                                    if limit and len(out) >= limit:
                                        break
                            continue
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub:
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
            return out
        while stack:
            node = pop()
            if (
                name_mode == 0
                or (name_mode == 1 and node.name == name_arg)
                or (name_mode == 2 and node.name in name_arg)
            ):
                if _tag_matches_checks(node, checks):
                    append(node)
                    if limit and len(out) >= limit:
                        break
            nd = node.__dict__
            if "_ch" not in nd and "_c_el" in nd and "contents" not in nd:
                cel = nd["_c_el"]
                cs = nd.get("_c_soup")
                if cel is not None and cs is not None:
                    if len(cel) > 0:
                        rem = (limit - len(out)) if limit else None
                        sub_res = _c_subtag_find_many(cel, cs, True, name_mode, name_arg, checks, rem, _tag_matches_checks)
                        if sub_res:
                            out.extend(sub_res)
                            if limit and len(out) >= limit:
                                break
                    continue
            sub = node._ch
            if sub is None:
                sub = node.contents
            if sub:
                for ch in reversed(sub):
                    if type(ch) is _Tag or isinstance(ch, _Tag):
                        stack.append(ch)
        return out

    def fast_tag_find_all(self, name=None, attrs={}, recursive=True, string=None, limit=None, **kwargs):
        if type(self) is IndexedSoup:
            return orig_tag_find_all(self, name, attrs, recursive, string, limit, **kwargs)
        d = self.__dict__
        if d.get("name") == "head" and not isinstance(name, SoupStrainer) and ("_ch" in d or "_c_el" not in d):
            has_text_kw = "text" in kwargs
            if (string is None and not has_text_kw) or name is not None:
                root = _find_indexed_root(self)
                if root is not None and not root._is_xml:
                    hidx = root._get_index().get_head_index(self)
                    no_attr_or_str = (
                        string is None
                        and not has_text_kw
                        and not attrs
                        and (not kwargs or (len(kwargs) == 1 and "_stacklevel" in kwargs))
                    )
                    if recursive:
                        if no_attr_or_str:
                            if name is True or name is None:
                                tags = hidx.all_tags[:limit] if limit else hidx.all_tags
                                return ResultSet(_cached_name_strainer(name), tags)
                            if type(name) is str and ":" not in name:
                                tags = hidx.by_tag.get(name, ())
                                if limit:
                                    tags = tags[:limit]
                                return ResultSet(_cached_name_strainer(name), tags)
                            if isinstance(name, (list, tuple, set)):
                                norm = _normalize_plain_name_seq(name)
                                if norm is not None:
                                    tags = hidx.get_multi_tags(norm, True)
                                    if limit:
                                        tags = tags[:limit]
                                    return ResultSet(_cached_name_strainer(norm), tags)
                        cands = _narrow_candidates(
                            hidx.all_tags, hidx.by_tag, hidx.by_class, hidx.by_id,
                            hidx.by_attr, hidx.by_attr_val, lambda: hidx.tag_pos,
                            name, attrs, kwargs,
                        )
                    else:
                        if no_attr_or_str:
                            if name is True or name is None:
                                tags = hidx.direct_all_tags[:limit] if limit else hidx.direct_all_tags
                                return ResultSet(_cached_name_strainer(name), tags)
                            if type(name) is str and ":" not in name:
                                tags = hidx.direct_by_tag.get(name, ())
                                if limit:
                                    tags = tags[:limit]
                                return ResultSet(_cached_name_strainer(name), tags)
                            if isinstance(name, (list, tuple, set)):
                                norm = _normalize_plain_name_seq(name)
                                if norm is not None:
                                    tags = hidx.get_multi_tags(norm, False)
                                    if limit:
                                        tags = tags[:limit]
                                    return ResultSet(_cached_name_strainer(norm), tags)
                        cands = _narrow_candidates(
                            hidx.direct_all_tags, hidx.direct_by_tag, hidx.direct_by_class, hidx.direct_by_id,
                            hidx.direct_by_attr, hidx.direct_by_attr_val, lambda: hidx.direct_tag_pos,
                            name, attrs, kwargs,
                        )
                    if cands is not None:
                        if not cands:
                            return ResultSet(None)
                        if string is None and not has_text_kw:
                            handled, out = _fast_match_simple_find_all(cands, name, attrs, kwargs, limit)
                            if handled:
                                return ResultSet(None, out)
                        return self._find_all(name, attrs, string, limit, iter(cands), **kwargs)

        has_text_kw = "text" in kwargs
        if (string is not None or has_text_kw) and name is None and not attrs:
            if not kwargs or (len(kwargs) == 1 and ("text" in kwargs or "_stacklevel" in kwargs)) or (
                len(kwargs) == 2 and "text" in kwargs and "_stacklevel" in kwargs
            ):
                sarg = string if string is not None else kwargs.get("text")
                if (type(sarg) is str and sarg) or isinstance(sarg, _Pattern):
                    if recursive and "_ch" not in d and "_c_el" in d and "contents" not in d:
                        return ResultSet(None, _fast_find_strings(self, True, sarg, limit))
                    contents = self._ch
                    if contents is None:
                        contents = d.get("contents")
                    if contents is not None:
                        return ResultSet(None, _fast_find_strings(self, recursive, sarg, limit))

        if string is None and not has_text_kw and not isinstance(name, SoupStrainer):
            if "_ch" not in d and "_c_el" in d and "contents" not in d:
                c_el = d["_c_el"]
                c_soup = d.get("_c_soup")
                if c_el is not None and c_soup is not None:
                    name_mode = -1
                    name_arg = None
                    strainer_key = None
                    if name is None or name is True:
                        name_mode = 0
                        strainer_key = name
                    elif type(name) is str:
                        if ":" not in name:
                            name_mode = 1
                            name_arg = name
                            strainer_key = name
                    elif isinstance(name, (list, tuple, set)):
                        norm = _normalize_plain_name_seq(name)
                        if norm is not None:
                            name_mode = 2
                            name_arg = norm
                            strainer_key = norm
                    if name_mode >= 0:
                        if not attrs and (not kwargs or (len(kwargs) == 1 and "_stacklevel" in kwargs)):
                            out = _c_subtag_find_many(c_el, c_soup, recursive, name_mode, name_arg, None, limit, _tag_matches_checks)
                            return ResultSet(_cached_name_strainer(strainer_key), out)
                        checks = _compile_simple_find_checks(attrs, kwargs)
                        if checks is not None:
                            out = _c_subtag_find_many(c_el, c_soup, recursive, name_mode, name_arg, checks or None, limit, _tag_matches_checks)
                            return ResultSet(None, out)
            contents = self._ch
            if contents is None:
                contents = d.get("contents")
            if contents is not None:
                name_mode = -1
                name_arg = None
                strainer_key = None
                if name is None or name is True:
                    name_mode = 0
                    strainer_key = name
                elif type(name) is str:
                    if ":" not in name:
                        name_mode = 1
                        name_arg = name
                        strainer_key = name
                elif isinstance(name, (list, tuple, set)):
                    norm = _normalize_plain_name_seq(name)
                    if norm is not None:
                        name_mode = 2
                        name_arg = norm if len(norm) <= 3 else frozenset(norm)
                        strainer_key = norm
                if name_mode >= 0:
                    if not attrs and (not kwargs or (len(kwargs) == 1 and "_stacklevel" in kwargs)):
                        out = _subtag_find_many(contents, recursive, name_mode, name_arg, None, limit)
                        return ResultSet(_cached_name_strainer(strainer_key), out)
                    checks = _compile_simple_find_checks(attrs, kwargs)
                    if checks is not None:
                        out = _subtag_find_many(contents, recursive, name_mode, name_arg, checks or None, limit)
                        return ResultSet(None, out)
        return orig_tag_find_all(self, name, attrs, recursive, string, limit, **kwargs)

    def fast_tag_find(self, name=None, attrs={}, recursive=True, string=None, **kwargs):
        if type(self) is IndexedSoup:
            return orig_tag_find(self, name, attrs, recursive, string, **kwargs)
        d = self.__dict__
        if d.get("name") == "head" and not isinstance(name, SoupStrainer) and ("_ch" in d or "_c_el" not in d):
            has_text_kw = "text" in kwargs
            if (string is None and not has_text_kw) or name is not None:
                root = _find_indexed_root(self)
                if root is not None and not root._is_xml:
                    hidx = root._get_index().get_head_index(self)
                    if string is None and not has_text_kw and not attrs and not kwargs:
                        if type(name) is str and ":" not in name:
                            c = (hidx.by_tag if recursive else hidx.direct_by_tag).get(name)
                            return c[0] if c else None
                        if isinstance(name, (list, tuple, set)):
                            norm = _normalize_plain_name_seq(name)
                            if norm is not None:
                                c = hidx.get_multi_tags(norm, recursive)
                                return c[0] if c else None
                    if recursive:
                        cands = _narrow_candidates(
                            hidx.all_tags, hidx.by_tag, hidx.by_class, hidx.by_id,
                            hidx.by_attr, hidx.by_attr_val, lambda: hidx.tag_pos,
                            name, attrs, kwargs,
                        )
                    else:
                        cands = _narrow_candidates(
                            hidx.direct_all_tags, hidx.direct_by_tag, hidx.direct_by_class, hidx.direct_by_id,
                            hidx.direct_by_attr, hidx.direct_by_attr_val, lambda: hidx.direct_tag_pos,
                            name, attrs, kwargs,
                        )
                    if cands is not None:
                        if not cands:
                            return None
                        if string is None and not has_text_kw:
                            handled, hit = _fast_match_simple_find(cands, name, attrs, kwargs)
                            if handled:
                                return hit
                        res = self._find_all(name, attrs, string, 1, iter(cands), _stacklevel=3, **kwargs)
                        return res[0] if res else None

        has_text_kw = "text" in kwargs
        if (string is not None or has_text_kw) and name is None and not attrs:
            if not kwargs or (len(kwargs) == 1 and ("text" in kwargs or "_stacklevel" in kwargs)) or (
                len(kwargs) == 2 and "text" in kwargs and "_stacklevel" in kwargs
            ):
                sarg = string if string is not None else kwargs.get("text")
                if (type(sarg) is str and sarg) or isinstance(sarg, _Pattern):
                    if recursive and "_ch" not in d and "_c_el" in d and "contents" not in d:
                        res = _fast_find_strings(self, True, sarg, 1)
                        return res[0] if res else None
                    contents = self._ch
                    if contents is None:
                        contents = d.get("contents")
                    if contents is not None:
                        res = _fast_find_strings(self, recursive, sarg, 1)
                        return res[0] if res else None

        if string is None and not has_text_kw and not isinstance(name, SoupStrainer):
            if "_ch" not in d and "_c_el" in d and "contents" not in d:
                c_el = d["_c_el"]
                c_soup = d.get("_c_soup")
                if c_el is not None and c_soup is not None:
                    if len(c_el) == 0:
                        return None
                    name_mode = -1
                    name_arg = None
                    if name is None or name is True:
                        name_mode = 0
                    elif type(name) is str:
                        if ":" not in name:
                            name_mode = 1
                            name_arg = name
                    elif isinstance(name, (list, tuple, set)):
                        norm = _normalize_plain_name_seq(name)
                        if norm is not None:
                            name_mode = 2
                            name_arg = norm
                    if name_mode >= 0:
                        if not attrs and (not kwargs or (len(kwargs) == 1 and "_stacklevel" in kwargs)):
                            return _c_subtag_find_one(c_el, c_soup, recursive, name_mode, name_arg, None, _tag_matches_checks)
                        checks = _compile_simple_find_checks(attrs, kwargs)
                        if checks is not None:
                            return _c_subtag_find_one(c_el, c_soup, recursive, name_mode, name_arg, checks or None, _tag_matches_checks)
            contents = self._ch
            if contents is None:
                contents = d.get("contents")
            if contents is not None:
                if not contents:
                    return None
                name_mode = -1
                name_arg = None
                if name is None or name is True:
                    name_mode = 0
                elif type(name) is str:
                    if ":" not in name:
                        name_mode = 1
                        name_arg = name
                elif isinstance(name, (list, tuple, set)):
                    norm = _normalize_plain_name_seq(name)
                    if norm is not None:
                        name_mode = 2
                        name_arg = norm if len(norm) <= 3 else frozenset(norm)
                if name_mode >= 0:
                    if not attrs and (not kwargs or (len(kwargs) == 1 and "_stacklevel" in kwargs)):
                        return _subtag_find_one(contents, recursive, name_mode, name_arg, None)
                    checks = _compile_simple_find_checks(attrs, kwargs)
                    if checks is not None:
                        return _subtag_find_one(contents, recursive, name_mode, name_arg, checks or None)
        return orig_tag_find(self, name, attrs, recursive, string, **kwargs)

    def _subtag_select_indexed(self, selector, limit):
        d = self.__dict__
        contents = None
        if "_ch" not in d and "_c_el" in d and "contents" not in d:
            ce = d["_c_el"]
            if ce is not None and len(ce) == 0:
                return [] if limit != 1 else None
        else:
            contents = self._ch
            if contents is None:
                contents = d.get("contents")
            if not contents:
                return [] if limit != 1 else None
        compiled, branches = _compile_selector_plan(selector)
        root = _find_indexed_root(self)
        if root is not None:
            if root._is_xml:
                return _FALLBACK
            idx = root._get_index()
            by_tag_l = idx.by_tag_lower
            by_id = idx.by_id
            by_class = idx.by_class
            by_attr_val = idx.by_attr_val
            surviving = [
                b for b in branches
                if _branch_exists_in_idx(b, idx, by_tag_l, by_id, by_class, by_attr_val, root)
            ]
            if not surviving:
                return [] if limit != 1 else None
            lower_safe = (by_tag_l is idx.by_tag) and not idx._has_upper_attr
        else:
            if self.__dict__.get("known_xml"):
                return _FALLBACK
            surviving = branches
            lower_safe = False

        if contents is None:
            ce = d.get("_c_el")
            c_soup = d.get("_c_soup")
            if lower_safe and ce is not None and c_soup is not None:
                wrap = c_soup._wrap_c
                has_tpl = not (root is not None and type(idx) is _CSoupIndex and "template" not in idx._c_by_tag)
                if all(b.is_simple_direct for b in surviving):
                    if not has_tpl:
                        if len(surviving) == 1:
                            b0 = surviving[0]
                            st = b0.subj_tag
                            it = ce.iter(st) if st is not None else ce.iter(tag=etree.Element)
                            if limit == 1:
                                for el in it:
                                    if el is not ce and _match_simple_branch_c(el, b0, wrap):
                                        return wrap(el)
                                return None
                            out = []
                            append = out.append
                            for el in it:
                                if el is not ce and _match_simple_branch_c(el, b0, wrap):
                                    append(wrap(el))
                                    if limit and len(out) >= limit:
                                        break
                            return out
                        else:
                            if all(b.subj_tag is not None for b in surviving):
                                it = ce.iter(*{b.subj_tag for b in surviving})
                            else:
                                it = ce.iter(tag=etree.Element)
                            if limit == 1:
                                for el in it:
                                    if el is ce:
                                        continue
                                    for b in surviving:
                                        if _match_simple_branch_c(el, b, wrap):
                                            return wrap(el)
                                return None
                            out = []
                            append = out.append
                            for el in it:
                                if el is ce:
                                    continue
                                for b in surviving:
                                    if _match_simple_branch_c(el, b, wrap):
                                        append(wrap(el))
                                        break
                                if limit and len(out) >= limit:
                                    break
                            return out
                    else:
                        cstack = [ch for ch in reversed(ce) if type(ch.tag) is _str]
                        cpop = cstack.pop
                        if limit == 1:
                            while cstack:
                                el = cpop()
                                for b in surviving:
                                    if _match_simple_branch_c(el, b, wrap):
                                        return wrap(el)
                                if len(el) > 0 and el.tag != "template":
                                    for ch in reversed(el):
                                        if type(ch.tag) is _str:
                                            cstack.append(ch)
                            return None
                        out = []
                        append = out.append
                        while cstack:
                            el = cpop()
                            for b in surviving:
                                if _match_simple_branch_c(el, b, wrap):
                                    append(wrap(el))
                                    break
                            if limit and len(out) >= limit:
                                break
                            if len(el) > 0 and el.tag != "template":
                                for ch in reversed(el):
                                    if type(ch.tag) is _str:
                                        cstack.append(ch)
                        return out

                if all(b.subj_tag is not None for b in surviving):
                    cands = []
                    c_append = cands.append
                    if not has_tpl:
                        if len(surviving) == 1:
                            b0 = surviving[0]
                            req_attrs = b0.subj_attrs
                            for el in ce.iter(b0.subj_tag):
                                if el is ce:
                                    continue
                                if not req_attrs or all(a in el.attrib for a in req_attrs):
                                    c_append(wrap(el))
                        else:
                            for el in ce.iter(*{b.subj_tag for b in surviving}):
                                if el is not ce:
                                    c_append(wrap(el))
                    else:
                        req_tags = {b.subj_tag for b in surviving}
                        req_attrs = surviving[0].subj_attrs if len(surviving) == 1 else ()
                        cstack = [ch for ch in reversed(ce) if type(ch.tag) is _str]
                        cpop = cstack.pop
                        while cstack:
                            el = cpop()
                            if el.tag in req_tags:
                                if not req_attrs or all(a in el.attrib for a in req_attrs):
                                    c_append(wrap(el))
                            if len(el) > 0 and el.tag != "template":
                                for ch in reversed(el):
                                    if type(ch.tag) is _str:
                                        cstack.append(ch)
                    if not cands:
                        return [] if limit != 1 else None
                    matcher = CSSMatch(compiled.selectors, self, None, compiled.flags)
                    if limit == 1:
                        for node in cands:
                            if matcher.match(node):
                                return node
                        return None
                    out = []
                    for node in cands:
                        if matcher.match(node):
                            out.append(node)
                            if limit and len(out) >= limit:
                                break
                    return out

            contents = self._ch
            if not contents:
                return [] if limit != 1 else None

        # Quick check: does self have any child Tags at all?
        if len(contents) == 1:
            c0 = contents[0]
            if type(c0) is not _Tag and not isinstance(c0, _Tag):
                return [] if limit != 1 else None
            stack = [c0]
        else:
            stack = []
            for c in reversed(contents):
                if type(c) is _Tag or isinstance(c, _Tag):
                    stack.append(c)
            if not stack:
                return [] if limit != 1 else None

        # Fast path 1: all surviving branches are simple single-compound direct-matchable (HTML lowercase safe).
        if lower_safe and all(b.is_simple_direct for b in surviving):
            pop = stack.pop
            if len(surviving) == 1:
                b0 = surviving[0]
                if limit == 1:
                    while stack:
                        node = pop()
                        if _match_simple_branch(node, b0):
                            return node
                        sub = node._ch
                        if sub is None:
                            sub = node.contents
                        if sub and node.name != "template":
                            for ch in reversed(sub):
                                if type(ch) is _Tag or isinstance(ch, _Tag):
                                    stack.append(ch)
                    return None
                out = []
                append = out.append
                while stack:
                    node = pop()
                    if _match_simple_branch(node, b0):
                        append(node)
                        if limit and len(out) >= limit:
                            break
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub and node.name != "template":
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
                return out
            else:
                if limit == 1:
                    while stack:
                        node = pop()
                        for b in surviving:
                            if _match_simple_branch(node, b):
                                return node
                        sub = node._ch
                        if sub is None:
                            sub = node.contents
                        if sub and node.name != "template":
                            for ch in reversed(sub):
                                if type(ch) is _Tag or isinstance(ch, _Tag):
                                    stack.append(ch)
                    return None
                out = []
                append = out.append
                while stack:
                    node = pop()
                    for b in surviving:
                        if _match_simple_branch(node, b):
                            append(node)
                            break
                    if limit and len(out) >= limit:
                        break
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub and node.name != "template":
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
                return out

        # Fast path 2: non-simple selector where every surviving branch specifies a subj_tag (e.g., `a[href^="mailto:"]:not(...)`).
        # Pre-filter descendants by subj_tag before instantiating CSSMatch!
        if lower_safe and all(b.subj_tag is not None for b in surviving):
            if len(surviving) == 1:
                req_tag = surviving[0].subj_tag
                req_attrs = surviving[0].subj_attrs
                cands = []
                pop = stack.pop
                while stack:
                    node = pop()
                    if node.name == req_tag:
                        if not req_attrs or all(a in node.attrs for a in req_attrs):
                            cands.append(node)
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub and node.name != "template":
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
            else:
                req_tags = frozenset(b.subj_tag for b in surviving)
                cands = []
                pop = stack.pop
                while stack:
                    node = pop()
                    if node.name in req_tags:
                        cands.append(node)
                    sub = node._ch
                    if sub is None:
                        sub = node.contents
                    if sub and node.name != "template":
                        for ch in reversed(sub):
                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                stack.append(ch)
            if not cands:
                return [] if limit != 1 else None
            matcher = CSSMatch(compiled.selectors, self, None, compiled.flags)
            if limit == 1:
                for node in cands:
                    if matcher.match(node):
                        return node
                return None
            out = []
            for node in cands:
                if matcher.match(node):
                    out.append(node)
                    if limit and len(out) >= limit:
                        break
            return out

        return _FALLBACK

    def fast_tag_select(self, selector, namespaces=None, limit=None, **kwargs):
        if type(self) is IndexedSoup:
            return orig_tag_select(self, selector, namespaces, limit, **kwargs)
        if not namespaces and not kwargs and isinstance(selector, str):
            res = _subtag_select_indexed(self, selector, limit or 0)
            if res is not _FALLBACK:
                return ResultSet(None, res)
        return orig_tag_select(self, selector, namespaces, limit, **kwargs)

    def fast_tag_select_one(self, selector, namespaces=None, **kwargs):
        if type(self) is IndexedSoup:
            return orig_tag_select_one(self, selector, namespaces, **kwargs)
        if not namespaces and not kwargs and isinstance(selector, str):
            res = _subtag_select_indexed(self, selector, 1)
            if res is not _FALLBACK:
                return res
        return orig_tag_select_one(self, selector, namespaces, **kwargs)

    Tag._ch = _LazyChDescriptor()
    Tag.parent = _LazyParentDescriptor()
    Tag.attrs = _LazyAttrsDescriptor()
    Tag.contents = _LazyContentsDescriptor()
    PageElement.next_sibling = _LazyNextSiblingDescriptor()
    PageElement.previous_sibling = _LazyPrevSiblingDescriptor()
    PageElement.next_element = _LazyNextElementDescriptor()
    PageElement.previous_element = _LazyPrevElementDescriptor()

    Tag.__len__ = lazy_tag_len
    Tag.is_empty_element = property(lazy_is_empty_element)
    Tag.isSelfClosing = Tag.is_empty_element
    Tag.index = lazy_tag_index
    Tag.string = property(lazy_tag_string_get, orig_tag_string.fset)
    Tag.children = property(lazy_tag_children)
    Tag.childGenerator = lazy_tag_children
    Tag.descendants = property(lazy_tag_descendants)
    Tag.recursiveChildGenerator = lazy_tag_descendants
    Tag._all_strings = lazy_tag_all_strings
    Tag.decompose = lazy_tag_decompose
    Tag.clear = lazy_tag_clear
    PageElement._last_descendant = lazy_pe_last_descendant
    PageElement._lastRecursiveChild = lazy_pe_last_descendant
    PageElement.next_siblings = property(lazy_pe_next_siblings)
    PageElement.nextSiblingGenerator = lazy_pe_next_siblings
    PageElement.previous_siblings = property(lazy_pe_prev_siblings)
    PageElement.previousSiblingGenerator = lazy_pe_prev_siblings
    PageElement.next_elements = property(lazy_pe_next_elements)
    PageElement.nextGenerator = lazy_pe_next_elements
    PageElement.previous_elements = property(lazy_pe_prev_elements)
    PageElement.previousGenerator = lazy_pe_prev_elements

    PageElement.extract = tracked_extract
    Tag.insert = tracked_insert
    Tag.__setitem__ = tracked_setitem
    Tag.__delitem__ = tracked_delitem
    Tag.get_text = fast_tag_get_text
    Tag.getText = fast_tag_get_text
    Tag.text = property(fast_tag_get_text)
    Tag.find_all = fast_tag_find_all
    Tag.findAll = fast_tag_find_all
    Tag.findChildren = fast_tag_find_all
    Tag.find = fast_tag_find
    Tag.findChild = fast_tag_find
    Tag.select = fast_tag_select
    Tag.select_one = fast_tag_select_one


_install_mutation_hooks()

_EMPTY_TAGS = frozenset(LXMLTreeBuilder.empty_element_tags)
_PRESERVE_WS = frozenset(LXMLTreeBuilder.DEFAULT_PRESERVE_WHITESPACE_TAGS)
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
_SPECIAL_ATTRS = frozenset(("class", "id", "accesskey", "dropzone")) | _INDEXED_VAL_ATTRS
_TAG_SPECIAL_ATTRS = {t: _SPECIAL_ATTRS | v for t, v in _TAG_CDATA.items()}
_STRING_CONTAINERS = {
    "rt": RubyTextString,
    "rp": RubyParenthesisString,
    "style": Stylesheet,
    "script": Script,
    "template": TemplateString,
}
_DEFAULT_CDATA_MAP = LXMLTreeBuilder.DEFAULT_CDATA_LIST_ATTRIBUTES
_DEFAULT_PRESERVE_WS = LXMLTreeBuilder.DEFAULT_PRESERVE_WHITESPACE_TAGS
_EMPTY_NS = {}
_ASCII_SPACES = " \n\r\t\x0c"
_POST_START_SPECIAL = _EMPTY_TAGS | frozenset(_STRING_CONTAINERS) | _PRESERVE_WS
_END_SPECIAL_TAGS = _PRESERVE_WS | frozenset(_STRING_CONTAINERS)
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
_BUILDER_DISALLOWED_KWARGS = frozenset((
    "builder",
    "parse_only",
    "element_classes",
    "multi_valued_attributes",
    "preserve_whitespace_tags",
    "store_line_numbers",
    "string_containers",
    "on_duplicate_attribute",
))

_obj_new = object.__new__
_str_new = str.__new__

# Install immutable class-level defaults on Tag so fast Tag construction only
# assigns instance-varying attributes. Standard Tag.__init__ unconditionally
# assigns all of these on the instance.
Tag.namespace = None
Tag._namespaces = _EMPTY_NS
Tag.prefix = None
Tag.known_xml = False
Tag.hidden = False
Tag.can_be_empty_element = False
Tag.cdata_list_attributes = _DEFAULT_CDATA_MAP
Tag.preserve_whitespace_tags = _DEFAULT_PRESERVE_WS
Tag.interesting_string_types = _DEFAULT_INTERESTING
Tag.sourceline = None
Tag.sourcepos = None


class _ClosureTarget:
    __slots__ = ("start", "end", "data", "comment", "pi", "doctype", "close")

    def __init__(self, start, end, data, comment, pi, doctype):
        self.start = start
        self.end = end
        self.data = data
        self.comment = comment
        self.pi = pi
        self.doctype = doctype
        self.close = self._noop

    @staticmethod
    def _noop():
        return None


class _FastLXMLTreeBuilder(LXMLTreeBuilder):
    """Fast LXML HTML TreeBuilder that constructs BS4 Tag/NavigableString nodes
    and populates _SoupIndex in a single streaming pass with byte-identical DOM output."""

    def feed(self, markup):
        self._built_idx = None
        soup = self.soup
        d_soup = soup.__dict__
        if "_ch" in d_soup:
            cur_ch = d_soup["_ch"]
            d_soup.pop("contents", None)
        else:
            cur_ch = d_soup.pop("contents", [])
            soup._ch = cur_ch
        tag_stack = soup.tagStack
        tag_stack_append = tag_stack.append
        tag_stack_pop = tag_stack.pop
        cur_tag = soup.currentTag
        if cur_tag is not soup:
            cur_ch = cur_tag._ch
        pws_depth = 0
        sc_stack = []
        sc_stack_append = sc_stack.append
        sc_stack_pop = sc_stack.pop
        tpl_depth = 0
        pending = None
        is_default_parser_cls = soup.__class__ is IndexedSoup
        parser_cls = soup.__class__

        all_tags = []
        all_tags_append = all_tags.append
        by_tag = {}
        by_tag_app = {}
        by_tag_app_get = by_tag_app.get
        by_class = {}
        by_class_get = by_class.get
        by_id = defaultdict(list)
        by_attr_val = defaultdict(list)
        in_template = set()
        in_template_add = in_template.add
        corr_parents = []
        star_parents = []
        manuscript_parents = []
        idx_valid = True

        obj_new = _obj_new
        str_new = _str_new
        tag_cls = Tag
        nav_cls = NavigableString
        cdata_cls = CData
        comment_cls = Comment
        pi_cls = self.processing_instruction_class
        empty_tags = _EMPTY_TAGS
        preserve_ws = _PRESERVE_WS
        rare_univ_cdata = _RARE_UNIV_CDATA
        tag_cdata_map = _TAG_CDATA
        tag_cdata_get = tag_cdata_map.get
        tag_special_map = _TAG_SPECIAL_ATTRS
        special_attrs = _SPECIAL_ATTRS
        special_isdisjoint = special_attrs.isdisjoint
        string_containers = _STRING_CONTAINERS
        indexed_val_attrs = _INDEXED_VAL_ATTRS
        ascii_spaces = _ASCII_SPACES
        post_start_special = _POST_START_SPECIAL
        end_special_tags = _END_SPECIAL_TAGS
        ws_map_get = _WS_MAP.get
        _str = str
        super_end = super().end
        self_ref = self

        def _sync_to_soup():
            soup.currentTag = cur_tag
            soup.current_data = []
            soup.open_tag_counter.clear()
            soup.preserve_whitespace_tag_stack = []
            soup.string_container_stack = []
            pws_set = self_ref.preserve_whitespace_tags
            for t in tag_stack[1:]:
                soup.open_tag_counter[t.name] += 1
                if t.name in pws_set:
                    soup.preserve_whitespace_tag_stack.append(t)
                if t.name in string_containers:
                    soup.string_container_stack.append(t)

        def _sync_from_soup():
            nonlocal cur_tag, cur_ch, pws_depth, tpl_depth
            cur_tag = soup.currentTag
            cur_ch = cur_tag._ch
            pws_depth = len(soup.preserve_whitespace_tag_stack)
            sc_stack[:] = [string_containers[t.name] for t in soup.string_container_stack]
            tpl_depth = sum(1 for t in tag_stack[1:] if t.name.lower() == "template")

        def _flush_data(container_cls):
            nonlocal pending
            if type(pending) is _str:
                text = pending
            else:
                text = "".join(pending)
            pending = None

            is_ws = False
            if not pws_depth:
                ws_norm = ws_map_get(text)
                if ws_norm is not None:
                    text = ws_norm
                    is_ws = True
                elif text and text[0] <= " " and text.isspace() and not text.strip(ascii_spaces):
                    text = "\n" if "\n" in text else " "
                    is_ws = True

            if container_cls is None:
                if not sc_stack:
                    cur_ch.append(text)
                    if not is_ws and cur_tag is not soup:
                        if "*" in text or "\u2217" in text:
                            if not star_parents or star_parents[-1] is not cur_tag:
                                star_parents.append(cur_tag)
                        lt = len(text)
                        if lt >= 10:
                            if ("rr" in text or "RR" in text or "Rr" in text or "rR" in text) and "correspond" in text.lower():
                                if not corr_parents or corr_parents[-1] is not cur_tag:
                                    corr_parents.append(cur_tag)
                            if lt <= 20 and "Manuscript" in text:
                                if not manuscript_parents or manuscript_parents[-1] is not cur_tag:
                                    manuscript_parents.append(cur_tag)
                    return
                container_cls = sc_stack[-1]

            o = str_new(container_cls, text)
            o.parent = cur_tag
            cur_ch.append(o)

            if not is_ws and cur_tag is not soup and (container_cls is nav_cls or container_cls is cdata_cls):
                if "*" in text or "\u2217" in text:
                    if not star_parents or star_parents[-1] is not cur_tag:
                        star_parents.append(cur_tag)
                lt = len(text)
                if lt >= 10:
                    if ("rr" in text or "RR" in text or "Rr" in text or "rR" in text) and "correspond" in text.lower():
                        if not corr_parents or corr_parents[-1] is not cur_tag:
                            corr_parents.append(cur_tag)
                    if lt <= 20 and "Manuscript" in text:
                        if not manuscript_parents or manuscript_parents[-1] is not cur_tag:
                            manuscript_parents.append(cur_tag)

        def data(content):
            nonlocal pending
            if pending is None:
                pending = content
            elif type(pending) is _str:
                pending = [pending, content]
            else:
                pending.append(content)

        def start(name, attrs):
            nonlocal cur_tag, cur_ch, pws_depth, tpl_depth, pending
            if pending is not None:
                if not pws_depth and not sc_stack and type(pending) is _str:
                    ws_norm = ws_map_get(pending)
                    if ws_norm is not None:
                        cur_ch.append(ws_norm)
                        pending = None
                    elif pending and pending[0] > " ":
                        text = pending
                        pending = None
                        cur_ch.append(text)
                        if cur_tag is not soup:
                            if "*" in text or "\u2217" in text:
                                if not star_parents or star_parents[-1] is not cur_tag:
                                    star_parents.append(cur_tag)
                            lt = len(text)
                            if lt >= 10:
                                if ("rr" in text or "RR" in text or "Rr" in text or "rR" in text) and "correspond" in text.lower():
                                    if not corr_parents or corr_parents[-1] is not cur_tag:
                                        corr_parents.append(cur_tag)
                                if lt <= 20 and "Manuscript" in text:
                                    if not manuscript_parents or manuscript_parents[-1] is not cur_tag:
                                        manuscript_parents.append(cur_tag)
                    else:
                        _flush_data(None)
                else:
                    _flush_data(None)

            tag = obj_new(tag_cls)
            if attrs:
                new_attrs = attrs
                tag_cdata = tag_cdata_get(name)
                if tag_cdata is None:
                    if len(new_attrs) == 1 and "class" in new_attrs:
                        vs = new_attrs["class"].split()
                        new_attrs["class"] = vs
                        nvs = len(vs)
                        if nvs == 1:
                            c0 = vs[0]
                            cl = by_class_get(c0)
                            if cl is None:
                                by_class[c0] = [tag]
                            else:
                                cl.append(tag)
                        elif nvs > 1:
                            for c in vs:
                                cl = by_class_get(c)
                                if cl is None:
                                    by_class[c] = [tag]
                                elif cl[-1] is not tag:
                                    cl.append(tag)
                    elif not special_isdisjoint(new_attrs):
                        for k, v in new_attrs.items():
                            if k not in special_attrs:
                                continue
                            if k == "class":
                                vs = v.split()
                                new_attrs[k] = vs
                                nvs = len(vs)
                                if nvs == 1:
                                    c0 = vs[0]
                                    cl = by_class_get(c0)
                                    if cl is None:
                                        by_class[c0] = [tag]
                                    else:
                                        cl.append(tag)
                                elif nvs > 1:
                                    for c in vs:
                                        cl = by_class_get(c)
                                        if cl is None:
                                            by_class[c] = [tag]
                                        elif cl[-1] is not tag:
                                            cl.append(tag)
                            elif k == "id":
                                if v:
                                    by_id[v].append(tag)
                            elif k in indexed_val_attrs:
                                if v:
                                    vl = by_attr_val[(k, v)]
                                    if not vl or vl[-1] is not tag:
                                        vl.append(tag)
                            else:
                                new_attrs[k] = v.split()
                    if name == "meta":
                        charset = new_attrs.get("charset")
                        if charset is not None:
                            new_attrs["charset"] = CharsetMetaAttributeValue(charset)
                        else:
                            content = new_attrs.get("content")
                            http_equiv = new_attrs.get("http-equiv")
                            if content is not None and http_equiv is not None and http_equiv.lower() == "content-type":
                                new_attrs["content"] = ContentMetaAttributeValue(content)
                else:
                    if not tag_special_map[name].isdisjoint(new_attrs):
                        for k, v in new_attrs.items():
                            if k == "class":
                                vs = v.split()
                                new_attrs[k] = vs
                                nvs = len(vs)
                                if nvs == 1:
                                    c0 = vs[0]
                                    cl = by_class_get(c0)
                                    if cl is None:
                                        by_class[c0] = [tag]
                                    else:
                                        cl.append(tag)
                                elif nvs > 1:
                                    for c in vs:
                                        cl = by_class_get(c)
                                        if cl is None:
                                            by_class[c] = [tag]
                                        elif cl[-1] is not tag:
                                            cl.append(tag)
                            elif k == "id":
                                if v:
                                    by_id[v].append(tag)
                            elif k in tag_cdata:
                                vs = v.split()
                                new_attrs[k] = vs
                                if k in indexed_val_attrs:
                                    for item in vs:
                                        vl = by_attr_val[(k, item)]
                                        if not vl or vl[-1] is not tag:
                                            vl.append(tag)
                                    if len(vs) > 1:
                                        joined = " ".join(vs)
                                        vl = by_attr_val[(k, joined)]
                                        if not vl or vl[-1] is not tag:
                                            vl.append(tag)
                            elif k in indexed_val_attrs:
                                if v:
                                    vl = by_attr_val[(k, v)]
                                    if not vl or vl[-1] is not tag:
                                        vl.append(tag)
                            elif k in rare_univ_cdata:
                                new_attrs[k] = v.split()
            else:
                new_attrs = {}

            ch = []
            tag.name = name
            tag.attrs = new_attrs
            tag._ch = ch
            tag.parent = cur_tag

            all_tags_append(tag)
            if tpl_depth:
                in_template_add(id(tag))
            app = by_tag_app_get(name)
            if app is None:
                lst = [tag]
                by_tag[name] = lst
                by_tag_app[name] = lst.append
            else:
                app(tag)

            cur_ch.append(tag)
            tag_stack_append(tag)
            cur_tag = tag
            cur_ch = ch

            if name in post_start_special:
                if name in empty_tags:
                    tag.can_be_empty_element = True
                sc_cls = string_containers.get(name)
                if sc_cls is not None:
                    tag.interesting_string_types = sc_cls
                    sc_stack_append(sc_cls)
                    if name == "template":
                        tpl_depth += 1
                if name in preserve_ws:
                    pws_depth += 1

        def end(name):
            nonlocal cur_tag, cur_ch, pws_depth, tpl_depth, idx_valid, pending
            if pending is not None:
                if not pws_depth and not sc_stack and type(pending) is _str:
                    ws_norm = ws_map_get(pending)
                    if ws_norm is not None:
                        cur_ch.append(ws_norm)
                        pending = None
                    elif pending and pending[0] > " ":
                        text = pending
                        pending = None
                        cur_ch.append(text)
                        if cur_tag is not soup:
                            if "*" in text or "\u2217" in text:
                                if not star_parents or star_parents[-1] is not cur_tag:
                                    star_parents.append(cur_tag)
                            lt = len(text)
                            if lt >= 10:
                                if ("rr" in text or "RR" in text or "Rr" in text or "rR" in text) and "correspond" in text.lower():
                                    if not corr_parents or corr_parents[-1] is not cur_tag:
                                        corr_parents.append(cur_tag)
                                if lt <= 20 and "Manuscript" in text:
                                    if not manuscript_parents or manuscript_parents[-1] is not cur_tag:
                                        manuscript_parents.append(cur_tag)
                    else:
                        _flush_data(None)
                else:
                    _flush_data(None)

            if cur_tag.name == name:
                tag_stack_pop()
                cur_tag = tag_stack[-1]
                cur_ch = cur_tag._ch
                if name in end_special_tags:
                    if name in preserve_ws:
                        pws_depth -= 1
                    if name in string_containers:
                        sc_stack_pop()
                        if name == "template":
                            tpl_depth -= 1
            else:
                _sync_to_soup()
                idx_valid = False
                super_end(name)
                _sync_from_soup()

        def comment(content):
            nonlocal pending
            if pending is not None:
                _flush_data(None)
            pending = content
            _flush_data(comment_cls)

        def pi(target, pdata):
            nonlocal pending
            if pending is not None:
                _flush_data(None)
            pending = target + " " + pdata
            _flush_data(pi_cls)

        def doctype(name, pubid, system):
            if pending is not None:
                _flush_data(None)
            dt = Doctype.for_name_and_ids(name, pubid, system)
            dt.parent = cur_tag
            cur_ch.append(dt)

        encoding = soup.original_encoding
        target = _ClosureTarget(start, end, data, comment, pi, doctype)
        try:
            self.parser = etree.HTMLParser(
                target=target, strip_cdata=False, recover=True, encoding=encoding
            )
            self.parser.feed(markup)
            self.parser.close()
        except (etree.ParserError, UnicodeDecodeError, LookupError) as e:
            raise ParserRejectedMarkup(e)

        if pending is not None:
            _flush_data(None)

        if not is_default_parser_cls:
            for t in all_tags:
                t.parser_class = parser_cls

        if cur_tag is not soup:
            _sync_to_soup()
        else:
            soup.currentTag = cur_tag
            soup.current_data = []

        if idx_valid and is_default_parser_cls:
            idx = obj_new(_SoupIndex)
            has_upper_tag = any(not t.islower() and t.lower() != t for t in by_tag)
            if has_upper_tag:
                by_tag_lower = {}
                for node in all_tags:
                    tl = node.name.lower()
                    lst = by_tag_lower.get(tl)
                    if lst is None:
                        by_tag_lower[tl] = [node]
                    else:
                        lst.append(node)
            else:
                by_tag_lower = by_tag

            idx._all_tags = all_tags
            idx._dead_all_ids = None
            idx.by_tag = by_tag
            idx.by_tag_lower = by_tag_lower
            idx.by_class = by_class
            idx.by_id = dict(by_id)
            idx._by_attr = None
            idx._by_attr_lower = None
            idx._has_upper_attr = False
            idx.by_attr_val = dict(by_attr_val)
            idx.in_template = in_template
            idx.corr_string_parents = corr_parents
            idx.star_string_parents = star_parents
            idx.manuscript_parents = manuscript_parents
            idx._tag_pos = None
            idx._head_idx_cache = None
            idx._class_names_str = None
            idx._class_names_lower = None
            idx._id_names_str = None
            idx._id_names_lower = None
            self._built_idx = idx


_SHARED_C_BUILDER = _FastLXMLTreeBuilder()
_XML_DEFAULT_NS = {"xml": "http://www.w3.org/XML/1998/namespace"}


class IndexedSoup(BeautifulSoup):
    """BeautifulSoup subclass with a lazily built, mutation-invalidated tag/class/id/attr index
    and cached default `str(soup)` serialization. Semantically identical to BeautifulSoup."""

    def __init__(self, *args, **kwargs):
        global _IN_INIT
        self._idx = None
        self._pending_rem = None
        self._str_cache = None
        self._cache = {}
        self._gen = 0
        self._has_inserts = False
        self._extract_ops = 0
        self._raw = args[0] if args else kwargs.get("markup")
        self._raw_lower = None
        self._raw_norm = None
        self._lic_hint_cache = None
        self._c_mode = False
        self._c_root = None
        self._c_idx = None
        self._c_to_tag = None
        self._id_to_cel = None

        fast_builder = None
        c_eligible = False
        if len(args) == 2 and not kwargs and args[1] in ("lxml", "lxml-html"):
            c_eligible = self.__class__ is IndexedSoup
            if not c_eligible:
                fast_builder = _FastLXMLTreeBuilder()
                args = (args[0],)
                kwargs = {"builder": fast_builder}
        elif (
            len(args) <= 2
            and not (_BUILDER_DISALLOWED_KWARGS.intersection(kwargs) if kwargs else False)
            and kwargs.get("parser") in (None, "lxml", "lxml-html")
            and (
                (len(args) == 2 and args[1] in ("lxml", "lxml-html"))
                or (len(args) <= 1 and kwargs.get("features") in ("lxml", "lxml-html"))
            )
        ):
            if (
                self.__class__ is IndexedSoup
                and "from_encoding" not in kwargs
                and "exclude_encodings" not in kwargs
                and len(args) >= 1
            ):
                c_eligible = True
            else:
                fast_builder = _FastLXMLTreeBuilder()
                if len(args) == 2:
                    args = (args[0],)
                    kwargs = dict(kwargs)
                else:
                    kwargs = dict(kwargs)
                    kwargs.pop("features", None)
                kwargs.pop("parser", None)
                kwargs["builder"] = fast_builder

        if c_eligible:
            parsed = parse_c_html(args[0])
            if parsed is not None:
                c_root, orig_enc, declared_enc, _ = parsed
                self.builder = _SHARED_C_BUILDER
                self.is_xml = False
                self.known_xml = False
                self.parse_only = None
                self.markup = None
                self.original_encoding = orig_enc
                self.declared_html_encoding = declared_enc
                self.contains_replacement_characters = False
                self.name = "[document]"
                self.attrs = {}
                self.parent = None
                self.hidden = 1
                self.element_classes = {}
                self.namespace = None
                self._namespaces = _XML_DEFAULT_NS
                self.prefix = None
                self.can_be_empty_element = False
                self.cdata_list_attributes = _DEFAULT_CDATA_MAP
                self.preserve_whitespace_tags = _DEFAULT_PRESERVE_WS
                self.interesting_string_types = _DEFAULT_INTERESTING
                self.parser_class = IndexedSoup
                self._most_recent_element = None
                self.preserve_whitespace_tag_stack = []
                self.string_container_stack = []
                self.tagStack = []
                self.open_tag_counter = Counter()
                self.current_data = []
                self.currentTag = self
                self._c_mode = True
                self._c_root = c_root
                self._c_idx = None
                self._c_to_tag = {}
                self._id_to_cel = {}
                return
            fast_builder = _FastLXMLTreeBuilder()
            if len(args) == 2:
                args = (args[0],)
                kwargs = dict(kwargs)
            else:
                kwargs = dict(kwargs)
                kwargs.pop("features", None)
            kwargs.pop("parser", None)
            kwargs["builder"] = fast_builder

        _IN_INIT += 1
        try:
            super().__init__(*args, **kwargs)
        finally:
            _IN_INIT -= 1
        self._idx = fast_builder._built_idx if fast_builder is not None else None
        self._pending_rem = None
        self._str_cache = None
        self._cache = {}
        self._gen = 0
        self._has_inserts = False
        self._extract_ops = 0
        self._raw_lower = None
        self._raw_norm = None
        self._lic_hint_cache = None

    def _wrap_c(self, c_el):
        """Lazily wrap a C lxml `_Element` into a BS4 `Tag` (cached by identity)."""
        tag = self._c_to_tag.get(c_el)
        if tag is not None:
            return tag
        tag = _obj_new(Tag)
        name = c_el.tag
        tag.name = name
        tag._c_el = c_el
        tag._c_soup = self
        if name in _POST_START_SPECIAL:
            if name in _EMPTY_TAGS:
                tag.can_be_empty_element = True
            sc = _STRING_CONTAINERS.get(name)
            if sc is not None:
                tag.interesting_string_types = sc
        self._c_to_tag[c_el] = tag
        self._id_to_cel[id(tag)] = c_el
        return tag

    def _get_index(self):
        if self._c_mode:
            cidx = self._c_idx
            if cidx is None:
                cidx = _CSoupIndex(self)
                self._c_idx = cidx
            return cidx
        idx = self._idx
        if idx is None:
            idx = _SoupIndex(self)
            self._idx = idx
            self._pending_rem = None
            self._extract_ops = 0
        elif self._pending_rem is not None:
            self._flush_pending_rem(idx)
        return idx

    def raw_bytes_if_safe(self):
        """Return ASCII-compatible raw bytes of the original document when no insertions/attribute
        mutations have occurred, or None if `str(self)` must be used instead."""
        if self._has_inserts or self._is_xml:
            return None
        raw = self._raw
        if raw is None:
            return None
        if isinstance(raw, (bytes, bytearray)):
            enc = self.original_encoding
            if enc is not None and enc.lower() not in _SAFE_ASCII_ENCODINGS:
                return None
            if b"\x00" in raw[:64]:
                return None
            return raw if type(raw) is bytes else bytes(raw)
        if isinstance(raw, str):
            if "\u0130" in raw or "\u212a" in raw:
                return None
            try:
                return raw.encode("utf-8")
            except UnicodeEncodeError:
                return None
        return None

    def raw_lower_bytes_if_safe(self):
        rl = self._raw_lower
        if rl is not None:
            return rl
        rb = self.raw_bytes_if_safe()
        if rb is None:
            return None
        rl = rb.translate(_TRANS_LOWER_BYTES)
        self._raw_lower = rl
        return rl

    def raw_norm_bytes_if_safe(self):
        """Lowercased bytes with ASCII space and '-' deleted (for conservative license/hybrid precheck)."""
        rn = self._raw_norm
        if rn is not None:
            return rn
        rb = self.raw_bytes_if_safe()
        if rb is None:
            return None
        # Map UTF-8 encodings of U+0130 (İ) and U+212A (K) conservatively to ASCII i/k
        if not rb.isascii():
            if b"\xc4\xb0" in rb:
                rb = rb.replace(b"\xc4\xb0", b"i")
            if b"\xe2\x84\xaa" in rb:
                rb = rb.replace(b"\xe2\x84\xaa", b"k")
        rn = rb.translate(_TRANS_LOWER_BYTES, b" -")
        self._raw_norm = rn
        return rn

    def raw_might_contain(self, ascii_marker):
        """Fast conservative check: returns False ONLY when no insertions occurred and the raw
        input definitely does not contain `ascii_marker` (pure ASCII, UTF-16 safe)."""
        if self._str_cache is not None:
            return ascii_marker in self._str_cache
        rb = self.raw_bytes_if_safe()
        if rb is None:
            return True
        return ascii_marker.encode("ascii") in rb

    def raw_might_contain_any_bytes(self, byte_markers):
        """Fast conservative check for any of `byte_markers` in cached str or raw bytes."""
        if self._str_cache is not None:
            s = self._str_cache
            return any(m.decode("ascii") in s for m in byte_markers)
        rb = self.raw_bytes_if_safe()
        if rb is None:
            return True
        return any(m in rb for m in byte_markers)

    def raw_might_contain_ci(self, lower_ascii_bytes):
        """Fast conservative case-insensitive check for pure ASCII `lower_ascii_bytes`."""
        if self._str_cache is not None:
            s = self._str_cache
            if "\u0130" in s or "\u212a" in s:
                return True
            try:
                return lower_ascii_bytes in s.encode("utf-8").translate(_TRANS_LOWER_BYTES)
            except UnicodeEncodeError:
                return True
        rn = self.raw_norm_bytes_if_safe()
        if rn is None:
            return True
        needle = (
            lower_ascii_bytes.translate(None, b" -")
            if (b" " in lower_ascii_bytes or b"-" in lower_ascii_bytes)
            else lower_ascii_bytes
        )
        return needle in rn

    def decode(
        self,
        pretty_print=False,
        eventual_encoding=DEFAULT_OUTPUT_ENCODING,
        formatter="minimal",
        iterator=None,
    ):
        if (
            not pretty_print
            and eventual_encoding == DEFAULT_OUTPUT_ENCODING
            and formatter == "minimal"
            and iterator is None
        ):
            cached = self._str_cache
            if cached is None:
                if not self.is_xml:
                    cached = _fast_decode_html(self)
                else:
                    cached = super().decode(pretty_print, eventual_encoding, formatter, iterator)
                self._str_cache = cached
            return cached
        return super().decode(pretty_print, eventual_encoding, formatter, iterator)

    def _narrow_find_candidates(self, idx, name, attrs, kwargs):
        if type(idx) is _CSoupIndex:
            return _narrow_candidates_c(self, idx, name, attrs, kwargs)
        return _narrow_candidates(
            None,
            idx.by_tag,
            idx.by_class,
            idx.by_id,
            idx,
            idx.by_attr_val,
            lambda: idx.tag_pos,
            name,
            attrs,
            kwargs,
        )

    @staticmethod
    def _apply_removed_sets(idx, removed_ids, t_names, t_classes, t_ids, t_attrs, t_attr_vals):
        if idx._dead_all_ids is None:
            idx._dead_all_ids = set(removed_ids)
        else:
            idx._dead_all_ids.update(removed_ids)
        by_tag = idx.by_tag
        by_tag_lower = idx.by_tag_lower
        same_tag_dict = by_tag_lower is by_tag
        for tn in t_names:
            lst = by_tag.get(tn)
            if lst is not None:
                nlst = [t for t in lst if id(t) not in removed_ids]
                if nlst:
                    by_tag[tn] = nlst
                else:
                    del by_tag[tn]
            if not same_tag_dict:
                tl = tn.lower()
                lst = by_tag_lower.get(tl)
                if lst is not None:
                    nlst = [t for t in lst if id(t) not in removed_ids]
                    if nlst:
                        by_tag_lower[tl] = nlst
                    else:
                        del by_tag_lower[tl]
        by_class = idx.by_class
        for c in t_classes:
            lst = by_class.get(c)
            if lst is not None:
                nlst = [t for t in lst if id(t) not in removed_ids]
                if nlst:
                    by_class[c] = nlst
                else:
                    del by_class[c]
        by_id = idx.by_id
        for i in t_ids:
            lst = by_id.get(i)
            if lst is not None:
                nlst = [t for t in lst if id(t) not in removed_ids]
                if nlst:
                    by_id[i] = nlst
                else:
                    del by_id[i]
        if idx._by_attr is not None and t_attrs:
            by_attr = idx._by_attr
            by_attr_lower = idx._by_attr_lower
            same_attr_dict = by_attr_lower is by_attr or by_attr_lower is None
            for a in t_attrs:
                lst = by_attr.get(a)
                if lst is not None:
                    nlst = [t for t in lst if id(t) not in removed_ids]
                    if nlst:
                        by_attr[a] = nlst
                    else:
                        del by_attr[a]
                if not same_attr_dict:
                    al = a.lower()
                    lst = by_attr_lower.get(al)
                    if lst is not None:
                        nlst = [t for t in lst if id(t) not in removed_ids]
                        if nlst:
                            by_attr_lower[al] = nlst
                        else:
                            del by_attr_lower[al]
        by_attr_val = idx.by_attr_val
        for pk in t_attr_vals:
            lst = by_attr_val.get(pk)
            if lst is not None:
                nlst = [t for t in lst if id(t) not in removed_ids]
                if nlst:
                    by_attr_val[pk] = nlst
                else:
                    del by_attr_val[pk]
        if idx.in_template:
            idx.in_template.difference_update(removed_ids)
        if idx.corr_string_parents:
            idx.corr_string_parents = [t for t in idx.corr_string_parents if id(t) not in removed_ids]
        if idx.star_string_parents:
            idx.star_string_parents = [t for t in idx.star_string_parents if id(t) not in removed_ids]
        if idx.manuscript_parents:
            idx.manuscript_parents = [t for t in idx.manuscript_parents if id(t) not in removed_ids]
        idx._tag_pos = None
        idx._head_idx_cache = None
        idx._class_names_str = None
        idx._class_names_lower = None
        idx._id_names_str = None
        idx._id_names_lower = None

    def _queue_removed_tags(self, roots):
        """Record removed tag subtrees into `_pending_rem` in O(|removed|) without scanning `all_tags`."""
        idx = self._idx
        if idx is None:
            return
        rem = self._pending_rem
        has_by_attr = idx._by_attr is not None
        if rem is None:
            rem = (set(), set(), set(), set(), set() if has_by_attr else None, set())
            self._pending_rem = rem
        removed_ids, t_names, t_classes, t_ids, t_attrs, t_attr_vals = rem
        indexed_val_attrs = _INDEXED_VAL_ATTRS
        _Tag = Tag
        _str = str
        _list = list
        stack = list(roots)
        while stack:
            el = stack.pop()
            eid = id(el)
            if eid in removed_ids:
                continue
            removed_ids.add(eid)
            t_names.add(el.name)
            attrs = el.attrs
            if attrs:
                for k, v in attrs.items():
                    if t_attrs is not None:
                        t_attrs.add(k)
                    if k == "class":
                        tv = type(v)
                        if tv is _list:
                            for c in v:
                                if c:
                                    t_classes.add(c)
                        elif tv is _str and v:
                            for c in v.split():
                                t_classes.add(c)
                    elif k == "id":
                        if type(v) is _str and v:
                            t_ids.add(v)
                    else:
                        kl = k if k in indexed_val_attrs else (k.lower() if not k.islower() else k)
                        if kl in indexed_val_attrs:
                            tv = type(v)
                            if tv is _str and v:
                                t_attr_vals.add((kl, v))
                            elif tv is _list:
                                for item in v:
                                    if item:
                                        t_attr_vals.add((kl, item))
                                if len(v) > 1:
                                    joined = " ".join(v)
                                    if joined:
                                        t_attr_vals.add((kl, joined))
            el_ch = el._ch
            if el_ch is None:
                el_ch = el.contents
            if el_ch:
                for ch in el_ch:
                    if type(ch) is _Tag or isinstance(ch, _Tag):
                        stack.append(ch)

    def _flush_pending_rem(self, idx):
        rem = self._pending_rem
        self._pending_rem = None
        if rem is not None and rem[0]:
            self._apply_removed_sets(idx, rem[0], rem[1], rem[2], rem[3], rem[4], rem[5])

    @staticmethod
    def _remove_tags_from_idx(idx, all_removed, removed_ids):
        t_names = set()
        t_classes = set()
        t_ids = set()
        has_by_attr = idx._by_attr is not None
        t_attrs = set() if has_by_attr else None
        t_attr_vals = set()
        indexed_val_attrs = _INDEXED_VAL_ATTRS
        _str = str
        _list = list
        for el in all_removed:
            t_names.add(el.name)
            attrs = el.attrs
            if attrs:
                for k, v in attrs.items():
                    if has_by_attr:
                        t_attrs.add(k)
                    if k == "class":
                        tv = type(v)
                        if tv is _list:
                            for c in v:
                                if c:
                                    t_classes.add(c)
                        elif tv is _str and v:
                            for c in v.split():
                                t_classes.add(c)
                    elif k == "id":
                        if type(v) is _str and v:
                            t_ids.add(v)
                    else:
                        kl = k if k in indexed_val_attrs else (k.lower() if not k.islower() else k)
                        if kl in indexed_val_attrs:
                            tv = type(v)
                            if tv is _str and v:
                                t_attr_vals.add((kl, v))
                            elif tv is _list:
                                for item in v:
                                    if item:
                                        t_attr_vals.add((kl, item))
                                if len(v) > 1:
                                    joined = " ".join(v)
                                    if joined:
                                        t_attr_vals.add((kl, joined))
        IndexedSoup._apply_removed_sets(idx, removed_ids, t_names, t_classes, t_ids, t_attrs, t_attr_vals)

    def _fast_extract_single(self, el, _self_index=None):
        """Extract one Tag (and its subtree) from `self`, queuing `_idx` removal in O(|subtree|)."""
        if "next_sibling" not in el.__dict__:
            res = _lazy_extract(el, _self_index=_self_index)
        else:
            res = _ORIG_EXTRACT(el, _self_index=_self_index)
        if self._idx is not None:
            self._queue_removed_tags((el,))
        self._str_cache = None
        self._cache.clear()
        self._gen += 1
        return res

    def _fast_extract_leaves(self, to_extract, new_str_cache=None):
        """Extract tags (and any descendant subtrees) from `self`, updating `_idx`
        incrementally when built instead of invalidating and rebuilding it."""
        if self._c_mode:
            c_fast_extract_leaves(self, to_extract, new_str_cache=new_str_cache)
            return
        to_remove = []
        seen_ids = set()
        for el in to_extract:
            if el.__dict__.get("parent") is not None:
                eid = id(el)
                if eid not in seen_ids:
                    seen_ids.add(eid)
                    to_remove.append(el)
        if not to_remove:
            return

        idx = self._idx
        if idx is not None:
            orig_extract = _ORIG_EXTRACT
            for el in to_remove:
                if el.__dict__.get("parent") is not None:
                    if "next_sibling" not in el.__dict__:
                        _lazy_extract(el)
                    else:
                        orig_extract(el)
            self._queue_removed_tags(to_remove)
            self._str_cache = new_str_cache
            self._cache.clear()
            self._gen += 1
            return

        for el in to_remove:
            if el.__dict__.get("parent") is not None:
                el.extract()
        if new_str_cache is not None:
            self._str_cache = new_str_cache

    def find_all(self, name=None, attrs={}, recursive=True, string=None, limit=None, **kwargs):
        if not recursive or self._is_xml or isinstance(name, SoupStrainer):
            return super().find_all(name, attrs, recursive, string, limit, **kwargs)

        has_text_kw = "text" in kwargs
        if string is not None or has_text_kw:
            if name is None:
                if not attrs and (
                    not kwargs
                    or (len(kwargs) == 1 and ("text" in kwargs or "_stacklevel" in kwargs))
                    or (len(kwargs) == 2 and "text" in kwargs and "_stacklevel" in kwargs)
                ):
                    sarg = string if string is not None else kwargs.get("text")
                    if (type(sarg) is str and sarg) or isinstance(sarg, _Pattern):
                        return ResultSet(None, _fast_find_strings(self, True, sarg, limit))
                return super().find_all(name, attrs, recursive, string, limit, **kwargs)

        idx = self._get_index()

        if string is None and not has_text_kw and not attrs and (
            not kwargs or (len(kwargs) == 1 and "_stacklevel" in kwargs)
        ):
            if name is True or name is None:
                tags = idx.all_tags
                if limit:
                    tags = tags[:limit]
                return ResultSet(_cached_name_strainer(name), tags)
            if type(name) is str and ":" not in name:
                tags = idx.by_tag.get(name, ())
                if limit:
                    tags = tags[:limit]
                return ResultSet(_cached_name_strainer(name), tags)
            if isinstance(name, (list, tuple, set)):
                norm = _normalize_plain_name_seq(name)
                if norm is not None:
                    if self._c_mode and self._c_root is not None:
                        wrap = self._wrap_c
                        if limit:
                            tags = []
                            for el in self._c_root.iter(*norm):
                                tags.append(wrap(el))
                                if len(tags) >= limit:
                                    break
                        else:
                            tags = [wrap(el) for el in self._c_root.iter(*norm)]
                        return ResultSet(_cached_name_strainer(norm), tags)
                    by_tag = idx.by_tag
                    matched_lists = [by_tag[x] for x in norm if x in by_tag]
                    if not matched_lists:
                        tags = ()
                    elif len(matched_lists) == 1:
                        tags = matched_lists[0]
                    else:
                        merged = [t for lst in matched_lists for t in lst]
                        tag_pos = idx.tag_pos
                        merged.sort(key=lambda t: tag_pos[id(t)])
                        tags = merged
                    if limit:
                        tags = tags[:limit]
                    return ResultSet(_cached_name_strainer(norm), tags)

        cands = self._narrow_find_candidates(idx, name, attrs, kwargs)
        if cands is None:
            return super().find_all(name, attrs, recursive, string, limit, **kwargs)

        if not cands:
            return ResultSet(None)

        if not has_text_kw:
            handled, out = _fast_match_simple_find_all(cands, name, attrs, kwargs, limit, string=string)
            if handled:
                return ResultSet(None, out)

        return self._find_all(name, attrs, string, limit, iter(cands), **kwargs)

    def find(self, name=None, attrs={}, recursive=True, string=None, **kwargs):
        if (
            not recursive
            and string is None
            and not attrs
            and not kwargs
            and type(name) is str
            and ":" not in name
        ):
            _Tag = Tag
            root_ch = self._ch
            if root_ch is None:
                root_ch = self.contents
            for child in root_ch:
                if (type(child) is _Tag or isinstance(child, _Tag)) and child.name == name:
                    return child
            return None

        if not recursive or self._is_xml or isinstance(name, SoupStrainer):
            l = self.find_all(name, attrs, recursive, string, 1, _stacklevel=3, **kwargs)
            return l[0] if l else None

        has_text_kw = "text" in kwargs
        if (string is not None or has_text_kw) and name is None:
            if not attrs and (
                not kwargs
                or (len(kwargs) == 1 and ("text" in kwargs or "_stacklevel" in kwargs))
                or (len(kwargs) == 2 and "text" in kwargs and "_stacklevel" in kwargs)
            ):
                sarg = string if string is not None else kwargs.get("text")
                if (type(sarg) is str and sarg) or isinstance(sarg, _Pattern):
                    res = _fast_find_strings(self, True, sarg, 1)
                    return res[0] if res else None
            l = self.find_all(name, attrs, recursive, string, 1, _stacklevel=3, **kwargs)
            return l[0] if l else None

        idx = self._get_index()

        if string is None and not has_text_kw and not attrs and not kwargs:
            if type(name) is str and ":" not in name:
                cands = idx.by_tag.get(name)
                return cands[0] if cands else None
            if name is True or name is None:
                return idx.all_tags[0] if idx.all_tags else None
            if isinstance(name, (list, tuple, set)):
                norm = _normalize_plain_name_seq(name)
                if norm is not None:
                    by_tag = idx.by_tag
                    matched_lists = [by_tag[x] for x in norm if x in by_tag]
                    if not matched_lists:
                        return None
                    if len(matched_lists) == 1:
                        return matched_lists[0][0]
                    tag_pos = idx.tag_pos
                    return min((lst[0] for lst in matched_lists), key=lambda t: tag_pos[id(t)])

        cands = self._narrow_find_candidates(idx, name, attrs, kwargs)
        if cands is None:
            l = super().find_all(name, attrs, recursive, string, 1, _stacklevel=3, **kwargs)
            return l[0] if l else None
        if not cands:
            return None

        if not has_text_kw:
            handled, hit = _fast_match_simple_find(cands, name, attrs, kwargs, string=string)
            if handled:
                return hit

        l = self._find_all(name, attrs, string, 1, iter(cands), _stacklevel=3, **kwargs)
        return l[0] if l else None

    findAll = find_all
    findChild = find
    findChildren = find_all

    def _select_indexed_c(self, idx, compiled, surviving, limit):
        """Pure-C selector evaluation for `_CSoupIndex`: narrows combinators and filters
        simple branches on raw C `_Element`s, wrapping ONLY final surviving elements."""
        wrap = self._wrap_c
        _str = str
        tpls = idx._c_by_tag.get("template")
        if tpls:
            c_in_tpl = set()
            for tpl in tpls:
                for el in tpl.iter(tag=etree.Element):
                    if el is not tpl:
                        c_in_tpl.add(el)
        else:
            c_in_tpl = ()

        def _branch_cands_c(b):
            best = _lookup_compound_cands_c(
                idx, b.subj_tag, b.subj_ids, b.subj_classes, b.subj_attrs,
                b.subj_attr_vals, b.subj_class_substrs, b.subj_id_patterns,
            )
            if not best:
                return best
            rt = b.anc_rel_type
            if rt is not None:
                anc_cands = _lookup_compound_cands_c(
                    idx, b.anc_tag, b.anc_ids, b.anc_classes, b.anc_attrs,
                    b.anc_attr_vals, b.anc_class_substrs, b.anc_id_patterns,
                )
                if anc_cands is not None:
                    if not anc_cands:
                        return ()
                    n_anc = len(anc_cands)
                    n_best = len(best)
                    subj_tag = b.subj_tag
                    if rt == "+":
                        if n_anc < n_best:
                            narrowed = []
                            for a in anc_cands:
                                sib = a.getnext()
                                while sib is not None and type(sib.tag) is not _str:
                                    sib = sib.getnext()
                                if sib is not None and (subj_tag is None or sib.tag == subj_tag):
                                    narrowed.append(sib)
                            if len(narrowed) > 1 and n_anc > 1:
                                narrowed.sort(key=_c_doc_key)
                            return narrowed
                    elif rt == ">":
                        if n_anc * 4 < n_best:
                            narrowed = []
                            for a in anc_cands:
                                if (c_in_tpl and a in c_in_tpl) or a.tag == "template":
                                    continue
                                for ch in a:
                                    if type(ch.tag) is _str and (subj_tag is None or ch.tag == subj_tag):
                                        narrowed.append(ch)
                            if len(narrowed) > 1 and n_anc > 1:
                                narrowed.sort(key=_c_doc_key)
                            return narrowed
                    elif rt == " ":
                        if n_anc <= 32 and n_anc * 6 < n_best:
                            narrowed = []
                            visited = set()
                            budget = n_best
                            aborted = False
                            for a in anc_cands:
                                if a in visited or (c_in_tpl and a in c_in_tpl) or a.tag == "template":
                                    continue
                                if len(a) == 0:
                                    continue
                                stack = [ch for ch in reversed(a) if type(ch.tag) is _str]
                                pop = stack.pop
                                while stack:
                                    el = pop()
                                    visited.add(el)
                                    budget -= 1
                                    if budget < 0:
                                        aborted = True
                                        break
                                    if subj_tag is None or el.tag == subj_tag:
                                        narrowed.append(el)
                                    if len(el) > 0 and el.tag != "template":
                                        for ch in reversed(el):
                                            if type(ch.tag) is _str:
                                                stack.append(ch)
                                if aborted:
                                    break
                            if not aborted:
                                return narrowed
                    elif rt == "~":
                        if n_anc <= 16 and n_anc * 4 < n_best:
                            narrowed = []
                            seen = set()
                            for a in anc_cands:
                                sib = a.getnext()
                                while sib is not None:
                                    if type(sib.tag) is _str:
                                        if sib in seen:
                                            break
                                        seen.add(sib)
                                        if subj_tag is None or sib.tag == subj_tag:
                                            narrowed.append(sib)
                                    sib = sib.getnext()
                            if len(narrowed) > 1 and n_anc > 1:
                                narrowed.sort(key=_c_doc_key)
                            return narrowed
            return best

        if len(surviving) == 1:
            b = surviving[0]
            cands = _branch_cands_c(b)
            if cands is None:
                return _FALLBACK
            if not cands:
                return [] if limit != 1 else None

            if b.is_simple and not b.subj_attrs and len(b.subj_ids) <= 1 and len(b.subj_classes) <= 1:
                if (
                    b.subj_tag is None
                    and ((len(b.subj_ids) == 0 and len(b.subj_classes) == 1)
                         or (len(b.subj_ids) == 1 and len(b.subj_classes) == 0))
                    and not c_in_tpl
                ):
                    if limit == 1:
                        return wrap(cands[0])
                    return [wrap(el) for el in (cands[:limit] if limit else cands)]

            if b.is_simple_direct:
                if limit == 1:
                    if c_in_tpl:
                        for el in cands:
                            if el not in c_in_tpl and _match_simple_branch_c(el, b, wrap):
                                return wrap(el)
                    else:
                        for el in cands:
                            if _match_simple_branch_c(el, b, wrap):
                                return wrap(el)
                    return None
                out = []
                if c_in_tpl:
                    for el in cands:
                        if el not in c_in_tpl and _match_simple_branch_c(el, b, wrap):
                            out.append(wrap(el))
                            if limit and len(out) >= limit:
                                break
                else:
                    for el in cands:
                        if _match_simple_branch_c(el, b, wrap):
                            out.append(wrap(el))
                            if limit and len(out) >= limit:
                                break
                return out

            matcher = CSSMatch(compiled.selectors, self, None, compiled.flags)
            if limit == 1:
                if c_in_tpl:
                    for el in cands:
                        if el not in c_in_tpl:
                            wt = wrap(el)
                            if matcher.match(wt):
                                return wt
                else:
                    for el in cands:
                        wt = wrap(el)
                        if matcher.match(wt):
                            return wt
                return None
            out = []
            if c_in_tpl:
                for el in cands:
                    if el not in c_in_tpl:
                        wt = wrap(el)
                        if matcher.match(wt):
                            out.append(wt)
                            if limit and len(out) >= limit:
                                break
            else:
                for el in cands:
                    wt = wrap(el)
                    if matcher.match(wt):
                        out.append(wt)
                        if limit and len(out) >= limit:
                            break
            return out

        cand_lists = []
        total_len = 0
        half_all = idx.half_all_tags
        for b in surviving:
            c = _branch_cands_c(b)
            if c is None:
                return _FALLBACK
            if c:
                total_len += len(c)
                if total_len > half_all:
                    return _FALLBACK
                cand_lists.append(c)

        if not cand_lists:
            return [] if limit != 1 else None

        if len(cand_lists) == 1:
            merged = cand_lists[0]
        else:
            seen = set()
            unique = []
            for cl in cand_lists:
                for el in cl:
                    if el not in seen:
                        seen.add(el)
                        unique.append(el)
            unique.sort(key=_c_doc_key)
            merged = unique

        if all(b.is_simple_direct for b in surviving):
            if limit == 1:
                if c_in_tpl:
                    for el in merged:
                        if el not in c_in_tpl:
                            for b in surviving:
                                if _match_simple_branch_c(el, b, wrap):
                                    return wrap(el)
                else:
                    for el in merged:
                        for b in surviving:
                            if _match_simple_branch_c(el, b, wrap):
                                return wrap(el)
                return None
            out = []
            if c_in_tpl:
                for el in merged:
                    if el not in c_in_tpl:
                        for b in surviving:
                            if _match_simple_branch_c(el, b, wrap):
                                out.append(wrap(el))
                                break
                        if limit and len(out) >= limit:
                            break
            else:
                for el in merged:
                    for b in surviving:
                        if _match_simple_branch_c(el, b, wrap):
                            out.append(wrap(el))
                            break
                    if limit and len(out) >= limit:
                        break
            return out

        matcher = CSSMatch(compiled.selectors, self, None, compiled.flags)
        if limit == 1:
            if c_in_tpl:
                for el in merged:
                    if el not in c_in_tpl:
                        wt = wrap(el)
                        if matcher.match(wt):
                            return wt
            else:
                for el in merged:
                    wt = wrap(el)
                    if matcher.match(wt):
                        return wt
            return None
        out = []
        if c_in_tpl:
            for el in merged:
                if el not in c_in_tpl:
                    wt = wrap(el)
                    if matcher.match(wt):
                        out.append(wt)
                        if limit and len(out) >= limit:
                            break
        else:
            for el in merged:
                wt = wrap(el)
                if matcher.match(wt):
                    out.append(wt)
                    if limit and len(out) >= limit:
                        break
        return out

    def _select_indexed(self, selector, limit):
        compiled, branches = _compile_selector_plan(selector)
        idx = self._get_index()
        by_tag_l = idx.by_tag_lower
        by_id = idx.by_id
        by_class = idx.by_class
        by_attr_val = idx.by_attr_val

        # Step 1: O(1) / O(unique keys) existence pruning for every comma-separated branch.
        surviving = [
            b for b in branches
            if _branch_exists_in_idx(b, idx, by_tag_l, by_id, by_class, by_attr_val, self)
        ]
        if not surviving:
            return [] if limit != 1 else None

        if type(idx) is _CSoupIndex:
            return self._select_indexed_c(idx, compiled, surviving, limit)

        in_tpl = idx.in_template
        lower_safe = (by_tag_l is idx.by_tag) and not idx._has_upper_attr
        _Tag = Tag

        # Step 2: narrow candidates for surviving branches (including top-down combinator narrowing).
        def _branch_cands(b):
            best = _lookup_compound_cands(
                idx, by_tag_l, by_id, by_class, by_attr_val,
                b.subj_tag, b.subj_ids, b.subj_classes, b.subj_attrs,
                b.subj_attr_vals, b.subj_class_substrs, b.subj_id_patterns,
            )
            if not best:
                return best
            rt = b.anc_rel_type
            if rt is not None:
                anc_cands = _lookup_compound_cands(
                    idx, by_tag_l, by_id, by_class, by_attr_val,
                    b.anc_tag, b.anc_ids, b.anc_classes, b.anc_attrs,
                    b.anc_attr_vals, b.anc_class_substrs, b.anc_id_patterns,
                )
                if anc_cands is not None:
                    if not anc_cands:
                        return ()
                    n_anc = len(anc_cands)
                    n_best = len(best)
                    subj_tag = b.subj_tag
                    no_upper_tag = by_tag_l is idx.by_tag
                    if rt == "+":
                        if n_anc < n_best:
                            narrowed = []
                            for a in anc_cands:
                                sib = a.next_sibling
                                while sib is not None and type(sib) is not _Tag and not isinstance(sib, _Tag):
                                    sib = sib.next_sibling
                                if sib is not None:
                                    if subj_tag is None or (sib.name == subj_tag if no_upper_tag else sib.name.lower() == subj_tag):
                                        narrowed.append(sib)
                            if len(narrowed) > 1 and n_anc > 1:
                                tag_pos = idx.tag_pos
                                narrowed.sort(key=lambda t: tag_pos[id(t)])
                            return narrowed
                    elif rt == ">":
                        if n_anc * 4 < n_best:
                            narrowed = []
                            for a in anc_cands:
                                if in_tpl and id(a) in in_tpl:
                                    continue
                                if a.name == "template" or (not no_upper_tag and a.name.lower() == "template"):
                                    continue
                                a_ch = a._ch
                                if a_ch is None:
                                    a_ch = a.contents
                                for ch in a_ch:
                                    if type(ch) is _Tag or isinstance(ch, _Tag):
                                        if subj_tag is None or (ch.name == subj_tag if no_upper_tag else ch.name.lower() == subj_tag):
                                            narrowed.append(ch)
                            if len(narrowed) > 1 and n_anc > 1:
                                tag_pos = idx.tag_pos
                                narrowed.sort(key=lambda t: tag_pos[id(t)])
                            return narrowed
                    elif rt == " ":
                        if n_anc <= 32 and n_anc * 6 < n_best:
                            narrowed = []
                            visited = set()
                            budget = n_best
                            aborted = False
                            for a in anc_cands:
                                aid = id(a)
                                if aid in visited or (in_tpl and aid in in_tpl):
                                    continue
                                if a.name == "template" or (not no_upper_tag and a.name.lower() == "template"):
                                    continue
                                a_contents = a._ch
                                if a_contents is None:
                                    a_contents = a.contents
                                if not a_contents:
                                    continue
                                stack = []
                                for ch in reversed(a_contents):
                                    if type(ch) is _Tag or isinstance(ch, _Tag):
                                        stack.append(ch)
                                pop = stack.pop
                                while stack:
                                    node = pop()
                                    nid = id(node)
                                    visited.add(nid)
                                    budget -= 1
                                    if budget < 0:
                                        aborted = True
                                        break
                                    if subj_tag is None or (node.name == subj_tag if no_upper_tag else node.name.lower() == subj_tag):
                                        narrowed.append(node)
                                    sub = node._ch
                                    if sub is None:
                                        sub = node.contents
                                    if sub and node.name != "template" and (no_upper_tag or node.name.lower() != "template"):
                                        for ch in reversed(sub):
                                            if type(ch) is _Tag or isinstance(ch, _Tag):
                                                stack.append(ch)
                                if aborted:
                                    break
                            if not aborted:
                                return narrowed
                    elif rt == "~":
                        if n_anc <= 16 and n_anc * 4 < n_best:
                            narrowed = []
                            seen = set()
                            for a in anc_cands:
                                sib = a.next_sibling
                                while sib is not None:
                                    if type(sib) is _Tag or isinstance(sib, _Tag):
                                        sid = id(sib)
                                        if sid in seen:
                                            break
                                        seen.add(sid)
                                        if subj_tag is None or (sib.name == subj_tag if no_upper_tag else sib.name.lower() == subj_tag):
                                            narrowed.append(sib)
                                    sib = sib.next_sibling
                            if len(narrowed) > 1 and n_anc > 1:
                                tag_pos = idx.tag_pos
                                narrowed.sort(key=lambda t: tag_pos[id(t)])
                            return narrowed
            return best

        if len(surviving) == 1:
            b = surviving[0]
            cands = _branch_cands(b)
            if cands is None:
                return _FALLBACK
            if not cands:
                return [] if limit != 1 else None

            if b.is_simple and not b.subj_attrs and len(b.subj_ids) <= 1 and len(b.subj_classes) <= 1:
                if b.subj_tag is None and len(b.subj_ids) == 0 and len(b.subj_classes) == 1:
                    if not in_tpl:
                        if limit == 1:
                            return cands[0]
                        return cands[:limit] if limit else list(cands)
                elif b.subj_tag is None and len(b.subj_ids) == 1 and len(b.subj_classes) == 0:
                    if not in_tpl:
                        if limit == 1:
                            return cands[0]
                        return cands[:limit] if limit else list(cands)

            if b.is_simple_direct and lower_safe:
                if limit == 1:
                    if in_tpl:
                        for tag in cands:
                            if id(tag) not in in_tpl and _match_simple_branch(tag, b):
                                return tag
                    else:
                        for tag in cands:
                            if _match_simple_branch(tag, b):
                                return tag
                    return None
                out = []
                if in_tpl:
                    for tag in cands:
                        if id(tag) not in in_tpl and _match_simple_branch(tag, b):
                            out.append(tag)
                            if limit and len(out) >= limit:
                                break
                else:
                    for tag in cands:
                        if _match_simple_branch(tag, b):
                            out.append(tag)
                            if limit and len(out) >= limit:
                                break
                return out

            matcher = CSSMatch(compiled.selectors, self, None, compiled.flags)
            if limit == 1:
                if in_tpl:
                    for tag in cands:
                        if id(tag) not in in_tpl and matcher.match(tag):
                            return tag
                else:
                    for tag in cands:
                        if matcher.match(tag):
                            return tag
                return None

            out = []
            if in_tpl:
                for tag in cands:
                    if id(tag) not in in_tpl and matcher.match(tag):
                        out.append(tag)
                        if limit and len(out) >= limit:
                            break
            else:
                for tag in cands:
                    if matcher.match(tag):
                        out.append(tag)
                        if limit and len(out) >= limit:
                            break
            return out

        cand_lists = []
        total_len = 0
        half_all = idx.half_all_tags
        for b in surviving:
            c = _branch_cands(b)
            if c is None:
                return _FALLBACK
            if c:
                total_len += len(c)
                if total_len > half_all:
                    return _FALLBACK
                cand_lists.append(c)

        if not cand_lists:
            return [] if limit != 1 else None

        if len(cand_lists) == 1:
            merged = cand_lists[0]
        else:
            seen = set()
            unique = []
            for cl in cand_lists:
                for tag in cl:
                    tid = id(tag)
                    if tid not in seen:
                        seen.add(tid)
                        unique.append(tag)
            tag_pos = idx.tag_pos
            unique.sort(key=lambda t: tag_pos[id(t)])
            merged = unique

        if lower_safe and all(b.is_simple_direct for b in surviving):
            if limit == 1:
                if in_tpl:
                    for tag in merged:
                        if id(tag) not in in_tpl:
                            for b in surviving:
                                if _match_simple_branch(tag, b):
                                    return tag
                else:
                    for tag in merged:
                        for b in surviving:
                            if _match_simple_branch(tag, b):
                                return tag
                return None
            out = []
            if in_tpl:
                for tag in merged:
                    if id(tag) not in in_tpl:
                        for b in surviving:
                            if _match_simple_branch(tag, b):
                                out.append(tag)
                                break
                        if limit and len(out) >= limit:
                            break
            else:
                for tag in merged:
                    for b in surviving:
                        if _match_simple_branch(tag, b):
                            out.append(tag)
                            break
                    if limit and len(out) >= limit:
                        break
            return out

        matcher = CSSMatch(compiled.selectors, self, None, compiled.flags)
        if limit == 1:
            if in_tpl:
                for tag in merged:
                    if id(tag) not in in_tpl and matcher.match(tag):
                        return tag
            else:
                for tag in merged:
                    if matcher.match(tag):
                        return tag
            return None

        out = []
        if in_tpl:
            for tag in merged:
                if id(tag) not in in_tpl and matcher.match(tag):
                    out.append(tag)
                    if limit and len(out) >= limit:
                        break
        else:
            for tag in merged:
                if matcher.match(tag):
                    out.append(tag)
                    if limit and len(out) >= limit:
                        break
        return out

    @property
    def head(self):
        if not self._is_xml:
            idx = self._idx
            if idx is None or self._pending_rem is not None:
                idx = self._get_index()
            c = idx.by_tag.get("head")
            return c[0] if c else None
        return self.find("head")

    @property
    def body(self):
        if not self._is_xml:
            idx = self._idx
            if idx is None or self._pending_rem is not None:
                idx = self._get_index()
            c = idx.by_tag.get("body")
            return c[0] if c else None
        return self.find("body")

    @property
    def html(self):
        if not self._is_xml:
            idx = self._idx
            if idx is None or self._pending_rem is not None:
                idx = self._get_index()
            c = idx.by_tag.get("html")
            return c[0] if c else None
        return self.find("html")

    @property
    def title(self):
        if not self._is_xml:
            idx = self._idx
            if idx is None or self._pending_rem is not None:
                idx = self._get_index()
            c = idx.by_tag.get("title")
            return c[0] if c else None
        return self.find("title")

    def select(self, selector, namespaces=None, limit=None, **kwargs):
        if not self._is_xml and not namespaces and not kwargs and isinstance(selector, str):
            res = self._select_indexed(selector, limit or 0)
            if res is not _FALLBACK:
                return ResultSet(None, res)
        return super().select(selector, namespaces, limit, **kwargs)

    def select_one(self, selector, namespaces=None, **kwargs):
        if not self._is_xml and not namespaces and not kwargs and isinstance(selector, str):
            res = self._select_indexed(selector, 1)
            if res is not _FALLBACK:
                return res
        return super().select_one(selector, namespaces, **kwargs)


Tag.parser_class = IndexedSoup
_FALLBACK = object()
