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
_BREAK = re.compile(r"</?br\b[^>]*>|#br#|</(?:p|div|li)>|\\\\", re.I)
_LINE_END = "\ue000"  # (a private-use letter: the HTML parser drops control characters)
_HAN_NAME = re.compile(r"^[\u3400-\u9fff\s]+$")
# a label in an address list: in a <sup> (kept as \x01..\x02), or with a stop or bracket after it
# the Chinese name after the Latin one: "Yao Guan-Xin (姚关心)"
_HAN_GLOSS = re.compile(r"(?<=[A-Za-z.])\s*[(（][\u3400-\u9fff\s]+[)）]")
_KEY = r"(?:[0-9]{1,2}\s?[a-z]?|[a-z])"
_LABEL = re.compile(rf"\x01\s*[(（\[]?\s*({_KEY})\s*[.．、)）\]]?\s*\x02\s*[.．、)）]?|({_KEY})\s*(?:[.．、)）]|\x01\s*[.．]\s*\x02)")
# at the start of a line a bare number will do: "1 长安大学", "1Psychological Counseling Center"; not "1号楼"
_BARE_LABEL = re.compile(r"([0-9]{1,2})\s*(?:[-–—]\s*)?(?=[^\W\d_])(?![号楼层室路年月])")
# the next address's bare number after a semicolon or glued to the postcode: "重庆 4000302重庆材料研究院"
_GLUED_LABEL = re.compile(r"(?:[;；]\s*|(?<![0-9])[0-9]{6}\s*)([0-9])\s*[)）]?\s*(?=[^\W\d_])(?![号楼层室路年月])")
_CIRCLED = re.compile(r"[\u2460-\u2473]")  # ① to ⑳
# labels printed as plain text after a Chinese name: "杨蕾1a，赵建1、2"
_PLAIN_LABELS = re.compile(r"(?<=[\u3400-\u9fff])\s*([0-9]{1,2}[a-z]?(?:\s*[,，、]\s*[0-9]{1,2}[a-z]?)*)(?![0-9a-z])")
_TAG_LABELS = re.compile(r"(?<=[^\W\d_])[0-9]{1,2}(?:\s*[,，、.]\s*[0-9]{1,2})*(?![0-9a-z])")
_SUPERSCRIPT = re.compile(r"[\u00b9\u00b2\u00b3\u2070\u2074-\u2079]+")
_TEX_LABEL = re.compile(r"\$\s*\^?\s*\{?\s*([0-9a-z*.,，\s]{1,12}?)\s*\}?\s*\$")
_PRIVATE = re.compile(r"[\ue000-\uf8ff]")
# an address's label left inside another one: the list was not split, so whose address it is isn't known
_UNSPLIT = re.compile(r"[;；]\s*[(（\[]?[0-9]{1,2}\s*[.．、)）\]]?\s*(?=[^\W\d_])(?![号楼层室路年月])")
# what follows an address, or stands in its place: a contact line; a biography is no address at all
_AFTER_ADDRESS = re.compile(r"\s*[*∗]?\s*(?:\bcorrespond(?:ence|ing)\b|通[信讯]作者\s*[:：]|\be-?mail\b|电子邮[箱件]).*$", re.I)
_BEFORE_ADDRESS = re.compile(r"^\s*(?:author affiliations?|作者单位|affiliations?)\s*[:：]\s*", re.I)
_BIOGRAPHY = re.compile(r"[0-9]{4}\s*年\s*(?:[0-9]{1,2}\s*月\s*)?(?:出\s*)?生|^\S+(?: \S+){0,4} is an? |^\S+(?: \S+){1,3} is [A-Z]")
_OPENS = re.compile(r"[\s;；,，。.(（\x02]")
_LETTER_PART = re.compile(r"(?:^|(?<=[\s;；,，:：\u3400-\u9fff]))([a-z])\s*[.．、)）]\s*(?=[^\W\d_])")
# the same with nothing after the letter, "中心a放射卫生科,b理化实验室", or with numbers, "附属医院 1药剂科， 2内分泌科"
_BARE_PART = re.compile(r"(?<=[\u3400-\u9fff,，;；])([a-z])(?=[\u3400-\u9fff])")
_NUMBER_PART = re.compile(r"(?<=[\s,，;；)）])([0-9]{1,2})\s*(?=[\u3400-\u9fff])(?![号楼层室路年月])")
# an address in brackets after a name: "D.G.Morris(Institute of Structural Metallurgy, University of Neuchatel)"
_NAMES_ADDRESS = re.compile(r"[(（][^()（）]*(?:institut|universit|laborator|hospital|大学|研究所|医院)[^()（）]*[)）]", re.I)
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


def _marks_as_sup(markup):
    """Labels printed as letters of their own or as TeX, as the <sup> they stand for: "①", "Chen¹", "Lu$^{1, 2}$"."""
    markup = _SUPERSCRIPT.sub(lambda m: f"<sup>{unicodedata.normalize('NFKC', m.group())}</sup>", _circled_as_sup(markup))
    return _TEX_LABEL.sub(r"<sup>\1</sup>", markup)


def _key(label):
    return re.sub(r"[\s.．、()（）\[\]#+$†‡§]", "", unicodedata.normalize("NFKC", label)).lower()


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
    markup = _marks_as_sup(re.sub(r"[\s\u3000]+", " ", _BREAK.sub(" ", markup or "")))
    markup = _NAMES_ADDRESS.sub("", markup)
    markup = _HAN_GLOSS.sub("", re.sub(r"&amp;|&(?=\s)", ",", markup))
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


def tagged_names(soup, lang=None):
    """The byline of a meta tag, for a page that prints none; lang: the tag in Chinese or the one that isn't, if both
    are there."""
    found = []
    for name in ("citation_authors", "authors"):
        for tag in _sx.find_all(soup, "meta", attrs={"name": name}):
            text, markup, at = tag.get("content") or "", "", 0
            for hit in _TAG_LABELS.finditer(text):
                markup += f"{escape(text[at:hit.start()])}<sup>{hit.group().replace('.', ',')}</sup>"
                at = hit.end()
            if authors := read_names(markup + escape(text[at:])):
                found.append(authors)
    if lang and len(found) > 1:
        found.sort(key=lambda authors: bool(_HAN_NAME.match(authors[0]["name"])) != (lang == "cn"))
    return found[0] if found else []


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
    line = re.sub(r"^l\s*(?=[\u3400-\u9fff])", "1", line)  # a small L typed for the label 1
    first = _LABEL.match(line) or _BARE_LABEL.match(line)
    if first is None:
        second = _GLUED_LABEL.search(line)
        if second is None or second.group(1) != "2" or line[second.start()] not in ";；":
            return [("", line)]
        line = f"1. {line}"  # "湖兴区织里医院；2荆州市第三人民医院；3...": the first address's label was left out
        first = _LABEL.match(line)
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
    text = " ".join(text.replace("\x01", "").replace("\x02", "").split())
    if _BIOGRAPHY.search(text):
        return ""
    text = _AFTER_ADDRESS.sub("", _BEFORE_ADDRESS.sub("", text)).strip(_TRIM)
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
        part = _PRIVATE.sub("", re.sub(r"[\r\n\t]+", " ", part))
        span = _fragment(_BREAK.sub(_LINE_END, _marks_as_sup(part)))
        for sup in span.find_all("sup"):
            sup.replace_with(f"\x01{sup.get_text()}\x02")
        lines = [line for line in span.get_text().split(_LINE_END) if line.strip(" \x01\x02\xa0")]
        if len(lines) > 1 and all(re.match(rf"\s*{chr(ord('a') + i)}\s*(?=[A-Z\u3400-\u9fff])", line)
                                  for i, line in enumerate(lines[:26])):  # "a Anhui Institute of ...", "b Institute ..."
            lines = [re.sub(r"^\s*([a-z])", r"\1. ", line) for line in lines]
        for line in lines:
            if not _clean(line) and not _split_line(line)[0][0]:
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
    if label and not label.isdigit():
        return []
    for pattern in (_LETTER_PART, _BARE_PART) if label else (_LETTER_PART, _BARE_PART, _NUMBER_PART):
        marks = []
        for hit in pattern.finditer(text):
            if hit.group(1) == (str(len(marks) + 1) if pattern is _NUMBER_PART else chr(ord("a") + len(marks))):
                marks.append(hit)
        if len(marks) > 1 and (pattern is _LETTER_PART or _INSTITUTION.search(text[:marks[0].start()])):
            break
    else:
        return []
    shared = text[:marks[0].start()].strip(_TRIM + ":：")
    ends = [m.start() for m in marks[1:]] + [len(text)]
    parts = [text[m.end():end].strip(_TRIM) for m, end in zip(marks, ends)]
    town = re.search(r"[,，].*$|[(（][^()（）]*[0-9]{6}\s*[)）]?$", parts[-1])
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


def _by_bracket(authors, texts):
    """Addresses that end with their authors: "河南科技大学第一附属医院(刘深圳);郑州大学第二附属医院(王在斌、娄金峰)"."""
    mine = [[] for _ in authors]
    names = {_norm_name(a["name"]): i for i, a in enumerate(authors)}
    for text in texts:
        for piece in re.split(r"[;；]", text):
            hit = re.search(r"^(.*\S)\s*[(（]([^()（）]+)[)）]\W*$", piece)
            owners = [names.get(_norm_name(n)) for n in re.split(r"[,，、]|\band\b", hit[2]) if n.strip()] if hit else [None]
            if None in owners:
                return None
            for i in owners:
                mine[i].append(hit[1].strip(_TRIM))
    return mine if all(mine) else None


def _sure(texts):
    """An author's addresses, or none when one of them is a list that wasn't split."""
    texts = list(dict.fromkeys(texts))
    return [] if any(map(_UNSPLIT.search, texts)) else texts


def link(authors, addresses, own=None):
    """The addresses of each author: [[text]], in the authors' order. own: each author's addresses as the record states
    them, used when the printed labels don't say."""
    whole = [(label, text) for label, text in addresses if text and not re.fullmatch(r"\d{1,2}[a-z]", label)]
    if any(not label for label, _ in whole):  # "西南大学,a.X;b.Y" without a number: its parts are not addresses of their own
        whole = [(label, text) for label, text in whole if not label]
    known = {label for label, _ in addresses if label}
    if any(label in known for a in authors for label in a["labels"]):
        return [_sure(text for label in dict.fromkeys(a["labels"]) for name, text in addresses if name == label and text)
                for a in authors]
    if named := _by_bracket(authors, [text for _, text in whole]):
        return named
    if len(whole) == 1:
        text = whole[0][1]
        if named := _by_name(authors, text):
            return named
        several = [p for p in re.split(r"[;；]", text) if _INSTITUTION.search(p)]
        labels = {tuple(a["labels"]) for a in authors}
        if len(authors) == 1 or len(several) < 2 and len(labels) == 1:
            return [_sure([text]) for _ in authors]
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


def _result(authors, affiliations, corresponding, stated=True):
    """stated=False: a page whose notes weren't read, where no mark on anyone means it isn't known."""
    return [{"name": a["name"], "affiliations": mine,
             "is_corresponding": i in corresponding if stated or corresponding else None}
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
            listed, authors, lang = [], tagged_names(self.soup), "cn"
        if not authors:
            return []
        other = "cn" if lang == "en" else "en"
        addresses = read_addresses(record.get(f"affList_{lang}")) or read_addresses(record.get(f"affList_{other}"))
        missing = {label for a in authors for label in a["labels"]} - {label for label, _ in addresses}
        if missing and any(label for label, _ in addresses):  # one language's list leaves an address out
            addresses += [a for a in read_addresses(record.get(f"affList_{other}")) if a[0] in missing]
        corresp = record.get(f"authorNotesCorresp_{lang}") or record.get(f"authorNotesCorresp_{other}") or []
        general = record.get(f"authorNotes_{lang}") or []
        own = None
        if not addresses:
            notes = [" ".join(_fragment(b.get("content") or "").get_text(" ").split()).strip(_TRIM)
                     for b in record.get(f"bioList_{lang}") or [] if isinstance(b, dict)]
            own = [[t for note in notes for t in (_by_name([a], note) or [[]])[0]
                    if len(t) < 100 and _INSTITUTION.search(t)] for a in authors]
            own = own if any(own) else None
            if own:
                return _result(authors, own, _corresponding(authors, corresp, general))
        if own is None and len(listed) == len(authors):
            own = [list(dict.fromkeys(text for _, text in read_addresses(a.get(f"zuoZheDiZhiL_{lang}")) if text))
                   for a in listed]
        return _result(authors, link(authors, addresses, own), _corresponding(authors, corresp, general))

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


class MagtechTable(_MagtechByline, PublisherParser):
    parser_name = "magtech_table"

    def _read(self):
        cells = {lang: _sx.find(self.soup, "td", class_=[f"J_author_{lang}", f"J_author_{lang.upper()}"])
                 for lang in ("cn", "en")}
        if not any(cells.values()):
            return []
        for lang in ("en", "cn") if self._english_page() else ("cn", "en"):
            cell = cells[lang]
            authors = read_names(cell.decode_contents()) if cell is not None else []
            if len(authors) == 1 and " " in authors[0]["name"]:  # "杨继红 张新平 Y. W. Mai 李勇": the meta tag has commas
                tagged = tagged_names(self.soup, lang)
                authors = tagged if len(tagged) > 1 else authors
            if authors:
                return _result(authors, link(authors, read_addresses(self._printed(cell))), _corresponding(authors, [], []))
        return []

    @staticmethod
    def _printed(cell):
        """The address cell under a byline: marked as one, or the next row when it names an institution."""
        spot = cell.find_next(class_=["J_author_dizhi", "J_author_cn", "J_author_en", "J_author_CN", "J_author_EN"])
        row = cell.find_parent("tr")
        under = row.find_next_sibling("tr") if row is not None else None
        under = under.find("td") if under is not None else None
        if spot is not None and "J_author_dizhi" in spot["class"] and (under is None or "J_author_dizhi" in (
                under.get("class") or []) or under.find(class_="J_author_dizhi") is not None or not under.get_text(strip=True)):
            return [spot.decode_contents()]
        if under is None or under is spot or under.find("table") is not None or len(under.get_text()) > 3000 \
                or not _INSTITUTION.search(under.get_text()):
            return []
        return [under.decode_contents()]


class MagtechTagged(_MagtechByline, PublisherParser):
    """A Bootstrap page whose byline is empty: the names are in a meta tag, the addresses in the panel."""
    parser_name = "magtech_tagged"

    def _read(self):
        if _sx.find(self.soup, "p", attrs={"data-target": ["#divPanel", "#divPanelEn"]}) is None \
                or _sx.find(self.soup, "meta", attrs={"name": "citation_author"}) is not None \
                or Magtech(self.soup)._bylines():
            return []
        lang = "en" if self._english_page() else "cn"
        authors = tagged_names(self.soup, lang)
        printed = []
        for panel in ("divPanelEn", "divPanel") if lang == "en" else ("divPanel", "divPanelEn"):
            box = _sx.find(self.soup, id=panel)
            printed = printed or [li.decode_contents() for li in (_sx.select(box, "address li") if box is not None else [])
                                  if li.get_text(strip=True)]
        return _result(authors, link(authors, read_addresses(printed)), _corresponding(authors, [], []), stated=False)

    def parse(self):
        return {"authors": self._authors(), "abstract": generic_abstract(self.soup) or Magtech(self.soup).parse_abstract()}


class MagtechPanel(_MagtechByline, PublisherParser):
    """The body#gallery template (cjournal.hep.com.cn, iacademic.info): each byline is a ul, its addresses the folded box
    after it. Claimed only when every author gets an address, else the page's meta tags serve as before."""
    parser_name = "magtech_panel"

    def _read(self):
        body = _sx.find(self.soup, "body")
        if body is None or body.get("id") != "gallery":
            return []
        bylines = []
        for names in _sx.find_all(self.soup, "ul", class_="main_content_top_btn_ul"):
            markup = _fragment(names.decode_contents())
            for name in markup.select('a:not([href^="mailto:"])'):  # each name is a link that opens its details
                name.unwrap()
            authors = read_names(markup.decode_contents())
            box = names.find_next(class_=["Author_contribution_content", "main_content_top_btn_ul"])
            if not authors or box is None or "Author_contribution_content" not in box["class"]:
                continue
            box = _fragment(box.decode_contents())
            for extra in box.select("script, style, table, [id^=correspAuthors], #fnListContent, .Put_it_away, "
                                    ".mag-xml-author-note"):
                extra.decompose()
            mine = link(authors, read_addresses([box.decode_contents()]))
            if all(mine):
                bylines.append(_result(authors, mine, _corresponding(authors, [], []), stated=False))
        if self._english_page():
            bylines.sort(key=lambda b: bool(_HAN_NAME.match(b[0]["name"])))
        return bylines[0] if bylines else []
