"""Magtech's two other article templates (magtech.py reads the Bootstrap one), oxjob #4532.

The newer template (body#metaVue; 表面技术, 清华大学学报, 地理科学, 中国电机工程学报 and ~35 more hosts) draws its byline in the
browser from one record the page carries, as <input id="article_metaJson" value="{...}"> or as
window.metaData = {...} in a script:

    "authorList": [{"name_cn": "毕军", "name_en": "Jun BI", "xref": "<sup>1</sup><sup>, </sup><sup>2</sup>",
                    "zuoZheDiZhiL_cn": ["the author's own addresses"]}]          (xref and the addresses: some pages)
    "article": {"zuoZhe_CN": "陈军<sup>1</sup>, 李伟<sup>2,*</sup>", "zuoZhe_EN": ...}      (the byline as printed)
    "affList_cn": ["1.大连理工大学, 辽宁 大连 116024; <br>2.鞍山师范学院, 辽宁 鞍山 114007"]  (or one item per address)

The oldest template is a table: <td class="J_author_cn">NAME<sup>1</sup>, NAME<sup>2</sup></td>, and the addresses in the
next <span class="J_author_dizhi">.

An author gets the addresses their labels name. One address on the page is everybody's. Several addresses with nothing
that says whose is whose are nobody's. As in magtech.py the byline is the page's own language: Chinese, or English on a
page in English.
"""
import json
import re
import unicodedata
from html import escape

from bs4 import BeautifulSoup, NavigableString

from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.magtech import Magtech, _SYMBOL, _norm_name
from parseland_lib.publisher.parsers.parser import PublisherParser

_DATA_VAR = "window.metaData"
# (not magtech.py's 男/女: both are also given names, "李亚男")
_NOT_NAME = re.compile(r"@|e-?mail|https?:|\d{3}|简介|\{\{", re.I)
_BREAK = re.compile(r"</?br\b[^>]*>|#br#|</(?:p|div|li)>", re.I)
_LINE_END = "\ue000"  # (a private-use letter: the HTML parser drops control characters)
_HAN_NAME = re.compile(r"^[\u3400-\u9fff\s]+$")
# a label in an address list: in a <sup> (kept as \x01..\x02), or with a stop or bracket after it
_KEY = r"(?:[0-9]{1,2}\s?[a-z]?|[a-z])"
_LABEL = re.compile(rf"\x01\s*[(（\[]?\s*({_KEY})\s*[.．、)）\]]?\s*\x02\s*[.．、)）]?|({_KEY})\s*(?:[.．、)）]|\x01\s*[.．]\s*\x02)")
# at the start of a line a bare number will do: "1 长安大学", "1Psychological Counseling Center"; not "1号楼"
_BARE_LABEL = re.compile(r"([0-9]{1,2})\s*(?=[^\W\d_])(?![号楼层室路年月])")
# the next address's bare number after a semicolon or glued to the postcode: "重庆 4000302重庆材料研究院"
_GLUED_LABEL = re.compile(r"(?:[;；]\s*|(?<![0-9])[0-9]{6}\s*)([0-9])\s*(?=[^\W\d_])(?![号楼层室路年月])")
_CIRCLED = re.compile(r"[\u2460-\u2473]")  # ① to ⑳
# labels printed as plain text after a Chinese name: "杨蕾1a，赵建1、2"
_PLAIN_LABELS = re.compile(r"(?<=[\u3400-\u9fff])\s*([0-9]{1,2}[a-z]?(?:\s*[,，、]\s*[0-9]{1,2}[a-z]?)*)(?![0-9a-z])")
_OPENS = re.compile(r"[\s;；,，。.(（\x02]")
_LETTER_PART = re.compile(r"(?:^|(?<=[\s;；,，:：\u3400-\u9fff]))([a-z])\s*[.．、)）]\s*(?=[^\W\d_])")
_INSTITUTION = re.compile(r"大学|学院|学校|研究|医院|公司|中心|实验室|局|厂|馆|universit|institut|college|hospital|"
                          r"academy|school|laborator|cent(?:er|re)|compan|co\.", re.I)
_CONTACT_WORD = re.compile(r"^通[信讯]作者\s*[,，]\s*")
# what a review's byline prints after each name: "郑昆颖 综述, 陈光弟 审校" (written by, checked by)
_ROLES = {"综述", "审校", "审阅", "指导"}
_EQUAL = re.compile(r"contributed equally|equal(?:ly)? contribut|共同第一作者|并列第一作者|同等贡献", re.I)
_TRIM = " \t\r\n;；,，。、"


def _fragment(markup):
    return BeautifulSoup(f"<span>{markup}</span>", "lxml").span


def _circled_as_sup(markup):
    return _CIRCLED.sub(lambda m: f"<sup>{unicodedata.normalize('NFKC', m.group())}</sup>", markup)


def _key(label):
    return re.sub(r"[\s.．、()（）\[\]]", "", unicodedata.normalize("NFKC", label)).lower()


def page_record(soup):
    """The newer template's article record, or None."""
    body = _sx.find(soup, "body")
    if body is None or body.get("id") != "metaVue":
        return None
    field = _sx.find(soup, id="article_metaJson")
    text = field.get("value") if field is not None else None
    if not text:
        for script in _sx.find_all(soup, "script"):
            source = script.string or ""
            at = source.find(_DATA_VAR)
            if at >= 0 and re.match(r"\s*=\s*\{", source[at + len(_DATA_VAR):]):
                text = source[source.find("{", at):]
                break
    if not text:
        return None
    try:
        record = json.JSONDecoder(strict=False).raw_decode(text.strip())[0]
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


# ---- the byline

def _han_names(name):
    """"刘灿 胡小平 刘家强" -> three names; "李 真  张红凤" -> "李真", "张红凤"; anything not Chinese stays as it is."""
    if not _HAN_NAME.match(name):
        return [name]
    out, tokens = [], name.split()
    for i, token in enumerate(tokens):
        # a lone character is a surname when another word follows it, else the end of the name before
        if out and (len(out[-1]) == 1 or len(token) == 1 and i == len(tokens) - 1):
            out[-1] += token
        else:
            out.append(token)
    return out


def read_names(markup):
    """[{"name", "labels", "symbols", "mail"}] of a byline printed as markup."""
    markup = _circled_as_sup(re.sub(r"[\s\u3000]+", " ", _BREAK.sub(" ", markup or "")))
    span = _fragment(_PLAIN_LABELS.sub(r"<sup>\1</sup>", markup))
    for sup in span.find_all("sup"):  # names with nothing but a label between them: "鞠成婷<sup>1</sup> 李苑<sup>2</sup>"
        inside = set(map(id, sup.descendants))
        for node in sup.next_elements:
            if id(node) in inside:
                continue
            if getattr(node, "name", None) == "sup":
                break
            if type(node) is NavigableString and node.strip():
                if re.match(r"\s*[^\W\d_]", node):
                    node.replace_with(NavigableString("," + node))
                break
    entries = Magtech._read_byline(span, _NOT_NAME) or []
    out = []
    for entry in entries:
        names = _han_names(entry["name"])
        out += [{"name": n, "labels": [], "symbols": "", "mail": False} for n in names[:-1]]
        out.append({**entry, "name": names[-1]})
    for entry in out:
        entry["labels"] = _labels(entry["labels"])
    return [entry for entry in out if entry["name"] not in _ROLES]


def _labels(tokens):
    """The labels of one author: "1a" then "b" is 1a and 1b; "1-3" is 1, 2 and 3."""
    out = []
    for token in map(_key, tokens):
        spread = re.fullmatch(r"(\d{1,2})[-–~—](\d{1,2})", token)
        if spread and int(spread[1]) < int(spread[2]):
            out += [str(n) for n in range(int(spread[1]), int(spread[2]) + 1)]
        elif re.fullmatch(r"[a-z]", token) and out and (group := re.fullmatch(r"(\d{1,2})[a-z]?", out[-1])):
            if out[-1] == group[1]:  # "1" "a": one label in two pieces
                out[-1] += token
            else:
                out.append(group[1] + token)
        elif token:
            out.append(token)
    return out


# ---- the addresses

def _next_label(label):
    if label.isdigit():
        return str(int(label) + 1)
    return label[:-1] + chr(ord(label[-1]) + 1)


def _split_line(line):
    """[(label, text)] of one printed line: "1.X；2.Y" is two addresses. The label is "" when it opens with none."""
    line = line.strip()
    while line[:1] in "(（" and line[:1]:
        line = line[1:].strip()
    first = _LABEL.match(line) or _BARE_LABEL.match(line)
    if first is None:
        return [("", line)]
    label = _key(next(g for g in first.groups() if g))
    nested = re.match(r"\s*1\s*[.．、]\s*(?=[^\W\d_])", line[first.end():])
    if nested and not re.fullmatch(r"[a-z]", label):  # "1.1.滨州学院；2.山东省…中心": two addresses under label 1
        return [(label, text) for _, text in _split_line(line[first.end():])]
    marks = [(label, 0, first.end())]
    hits = [(_key(h.group(1) or h.group(2)), h.start(), h.end()) for h in _LABEL.finditer(line, first.end())
            if h.group(1) or _OPENS.match(line[h.start() - 1])]
    hits += [(h.group(1), h.start(1), h.end()) for h in _GLUED_LABEL.finditer(line, first.end())]
    for hit in sorted(hits, key=lambda h: h[1]):
        if hit[0] == _next_label(marks[-1][0]) and hit[1] >= marks[-1][2]:
            marks.append(hit)
    ends = [start for _, start, _ in marks[1:]] + [len(line)]
    return [(name, line[begin:end]) for (name, _, begin), end in zip(marks, ends)]


def _clean(text):
    text = " ".join(text.replace("\x01", "").replace("\x02", "").split()).strip(_TRIM)
    for opening, closing in ("()", "（）"):  # the bracket round the whole list, not one in a name: "重庆大学(电气学院)"
        if text.count(closing) > text.count(opening) or text.count("(") + text.count("（") < text.count(")") + text.count("）"):
            text = text.removesuffix(closing).strip(_TRIM)
    return text


def read_addresses(parts):
    """[(label, text)] of the addresses, printed as a list of markup strings; "" for an address without a label."""
    items = []
    for part in parts or []:
        if not isinstance(part, str):
            continue
        span = _fragment(_BREAK.sub(_LINE_END, _circled_as_sup(re.sub(r"[\r\n\t]+", " ", part))))
        for sup in span.find_all("sup"):
            sup.replace_with(f"\x01{sup.get_text()}\x02")
        text = span.get_text()
        for line in text.split(_LINE_END):
            if not _clean(line):
                continue
            found = _split_line(line)
            if items and items[-1][0] and not found[0][0]:  # an address that goes on after a line break
                items[-1] = (items[-1][0], f"{items[-1][1]} {found[0][1]}")
                continue
            items += found
    out = []
    for label, text in items:
        item = (label, _clean(text))
        if item not in out and (item[1] or label):
            out.append(item)
            out += _letter_parts(*item)
    return out


def _letter_parts(label, text):
    """The parts an address names with letters: "1" "沈阳化工大学 a.机械学院 b.研究所,沈阳 110142" -> ("1a", "沈阳化工大学 机械学院,
    沈阳 110142"), ("1b", "沈阳化工大学 研究所,沈阳 110142"): the name before the parts and the town after them are shared."""
    if not label.isdigit():
        return []
    marks = []
    for hit in _LETTER_PART.finditer(text):
        if hit.group(1) == chr(ord("a") + len(marks)):
            marks.append(hit)
    if len(marks) < 2:
        return []
    shared = text[:marks[0].start()].strip(_TRIM + ":：")
    ends = [m.start() for m in marks[1:]] + [len(text)]
    parts = [text[m.end():end].strip(_TRIM) for m, end in zip(marks, ends)]
    town = re.search(r"[,，].*$", parts[-1])
    if town and not any(re.search(r"[,，]", p) for p in parts[:-1]):
        parts[:-1] = [p + town.group() for p in parts[:-1]]
    return [(label + m.group(1), f"{shared} {p}".strip()) for m, p in zip(marks, parts)]


def _by_name(authors, text):
    """Each author's own stretch of an address that names them: "王星曌，厦门大学教育研究院；邬大光，厦门大学教育研究院教授"."""
    spots = []
    for author in authors:
        name = r"\s*".join(map(re.escape, _norm_name(author["name"])))
        hit = re.search(rf"(?:^|(?<=[;；。]))\s*{name}\s*[,，:：]\s*", text, re.I)
        if hit is None:
            return None
        spots.append(hit)
    order = sorted(spots, key=lambda m: m.start())
    if order[0].start() != 0:
        return None
    ends = {m.start(): n.start() for m, n in zip(order, order[1:])}
    return [[t] if (t := _CONTACT_WORD.sub("", text[m.end():ends.get(m.start(), len(text))].strip(_TRIM))) else []
            for m in spots]


def link(authors, addresses, own=None):
    """The addresses of each author: [[text]], in the authors' order. own: each author's addresses as the record states
    them, used when the printed labels don't say."""
    whole = [(label, text) for label, text in addresses if text and not re.fullmatch(r"\d{1,2}[a-z]", label)]
    known = {label for label, _ in addresses if label}
    if any(label in known for a in authors for label in a["labels"]):
        return [[text for label in dict.fromkeys(a["labels"]) for name, text in addresses if name == label and text]
                for a in authors]
    if len(whole) == 1:
        text = whole[0][1]
        if named := _by_name(authors, text):
            return named
        several = [p for p in re.split(r"[;；]", text) if _INSTITUTION.search(p)]
        labels = {tuple(a["labels"]) for a in authors}
        if len(authors) == 1 or len(several) < 2 and len(labels) == 1:
            return [[text] for _ in authors]
    elif len(authors) == 1:
        return [[text for _, text in whole]]
    if own and len(own) == len(authors) and any(own) and (len(set(map(tuple, own))) > 1 or len(own[0]) == 1):
        return own
    return [[] for _ in authors]


def _corresponding(authors, notes, general):
    """Indices of the corresponding authors: named in the note for them, or starred."""
    text = _norm_name(" ".join(_fragment(n).get_text(" ") for n in notes if isinstance(n, str)))
    named = {i for i, a in enumerate(authors) if text and _norm_name(a["name"]) in text}
    if named:
        return named
    if any(_EQUAL.search(n) for n in [*notes, *general] if isinstance(n, str)):
        return set()
    return {i for i, a in enumerate(authors) if _SYMBOL.search(a["symbols"])}


class _MagtechByline:
    """What the two templates share: a claim is a byline that was read; everything but the authors is as it was. (Not a
    PublisherParser itself: each page is offered to that class's direct subclasses.)"""
    prefer_publisher_authors_over_generic = True

    def _read(self):
        raise NotImplementedError

    def _authors(self):
        if not hasattr(self, "_authors_cache"):
            self._authors_cache = self._read()
        return self._authors_cache

    def is_publisher_specific_parser(self):
        return bool(self._authors())

    def authors_found(self):
        return self.is_publisher_specific_parser()

    _english_page = Magtech._english_page

    def parse(self):
        return {"authors": self._authors(), "abstract": generic_abstract(self.soup)}


def generic_abstract(soup):
    """The abstract the page had before its byline was read here: the generic reader's."""
    generic = GenericPublisherParser(soup)
    parsed = generic.parse() if generic.authors_found() else None
    return parsed.get("abstract") if isinstance(parsed, dict) else None


def _result(authors, affiliations, corresponding):
    return [{"name": a["name"], "affiliations": mine, "is_corresponding": i in corresponding}
            for i, (a, mine) in enumerate(zip(authors, affiliations))]


class MagtechRecord(_MagtechByline, PublisherParser):
    parser_name = "magtech_record"

    def _read(self):
        record = page_record(self.soup)
        if record is None:
            return []
        for lang in ("en", "cn") if self._english_page() else ("cn", "en"):
            listed, authors = self._names(record, lang)
            if authors:
                break
        else:
            listed, authors, lang = [], self._tagged_names(), "cn"
        if not authors:
            return []
        other = "cn" if lang == "en" else "en"
        addresses = read_addresses(record.get(f"affList_{lang}")) or read_addresses(record.get(f"affList_{other}"))
        own = None
        if len(listed) == len(authors):
            own = [list(dict.fromkeys(text for _, text in read_addresses(a.get(f"zuoZheDiZhiL_{lang}")) if text))
                   for a in listed]
        notes = record.get(f"authorNotesCorresp_{lang}") or record.get(f"authorNotesCorresp_{other}") or []
        general = record.get(f"authorNotes_{lang}") or []
        return _result(authors, link(authors, addresses, own), _corresponding(authors, notes, general))

    @staticmethod
    def _names(record, lang):
        """(the record's author list, the byline) in one language."""
        listed = [a for a in record.get(f"authorList_{lang}") or record.get("authorList") or []
                  if isinstance(a, dict) and (a.get(f"name_{lang}") or "").strip()]
        printed = read_names((record.get("article") or {}).get(f"zuoZhe_{lang.upper()}"))
        if printed and not any(a.get("xref") for a in listed):
            return listed, printed
        authors = []
        for a in listed:
            name = _SYMBOL.sub("", " ".join(_fragment(a[f"name_{lang}"]).get_text().split())).strip(" ,，;；")
            if _HAN_NAME.match(name):
                name = name.replace(" ", "")
            mark = _fragment(a.get("xref_en" if lang == "en" and a.get("xref_en") else "xref") or "").get_text(",")
            if name:
                authors.append({"name": name, "symbols": "".join(_SYMBOL.findall(mark)), "labels": _labels(
                    t for t in re.split(r"[\s,，、;；]+", _SYMBOL.sub(",", mark)) if t)})
        return listed, authors

    def _tagged_names(self):
        """A page whose record leaves the byline empty (控制工程) names its authors in a meta tag."""
        for name in ("citation_authors", "authors"):
            tag = _sx.find(self.soup, "meta", attrs={"name": name})
            if tag is not None and (authors := read_names(escape(tag.get("content") or ""))):
                return authors
        return []


class MagtechTable(_MagtechByline, PublisherParser):
    parser_name = "magtech_table"

    def _read(self):
        cells = {lang: _sx.find(self.soup, "td", class_=f"J_author_{lang}") for lang in ("cn", "en")}
        if not any(cells.values()):
            return []
        order = ("en", "cn") if self._english_page() else ("cn", "en")
        for cell in (cells[lang] for lang in order):
            authors = read_names(cell.decode_contents()) if cell is not None else []
            if authors:
                spot = cell.find_next(class_=["J_author_dizhi", "J_author_cn", "J_author_en"])
                printed = [spot.decode_contents()] if spot is not None and "J_author_dizhi" in spot["class"] else []
                return _result(authors, link(authors, read_addresses(printed)), _corresponding(authors, [], []))
        return []
