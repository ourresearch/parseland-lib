"""Reference lists a publisher's template prints the same way on every article page it serves, for the publishers
whose parsers read none (#2215's contract: the list from the winning parser, else from the page template's back matter).

Every reader takes the page's soup before the parsers run and returns {} or {"references": [...],
"references_complete": bool}. A list is called whole only when the template prints it in full on this page: one
entry per reference, every entry with text, and no sign of a cut ("show all", numbering with gaps).
"""
import copy
import json
import re
from html import unescape
from urllib.parse import unquote

from bs4 import BeautifulSoup, NavigableString

from parseland_lib.back_matter import _clean_doi, _numbering_whole, _pick_doi, _printed_doi, _without_list_numbers
from parseland_lib.publisher.parsers.utils import raw_has, squash

_BRACKET_LEFTOVER = re.compile(r"\s*\[\s*\]")


def _text_without(entry, selector):
    """The entry's printed text, without the link blocks the template adds after it."""
    entry = copy.copy(entry)
    for tag in entry.select(selector):
        tag.decompose()
    text = squash(entry.get_text(" "))
    text = _BRACKET_LEFTOVER.sub("", text)  # "[<a>Google Scholar</a>]" leaves "[ ]"
    text = re.sub(r"\s+([,.;:)\]])", r"\1", text)
    return re.sub(r"([(\[])\s+", r"\1", text).strip()


def _doi_link(entry, selector):
    for a in entry.select(selector):
        if doi := _clean_doi(a.get("href")):
            return doi
    return None


def _result(refs, whole):
    if not refs:
        return {}
    return {"references": refs, "references_complete": bool(whole), "references_delimited": True}


# MDPI (classic and 2025 Nuxt templates): <section id="html-references_list"><ol><li data-content="1.">..., each
# entry followed by "[Google Scholar] [CrossRef] [PubMed] [Scilit]" link buttons
_MDPI_BUTTONS = "a.google-scholar, a.cross-ref, a.pub_med"


def mdpi_references(soup):
    section = soup.select_one("#html-references_list")
    if not section:
        return {}
    entries = section.select("li")
    if not entries or any(e.find("li") for e in entries):
        return {}
    refs, labels = [], []
    for entry in entries:
        text = _text_without(entry, _MDPI_BUTTONS)
        if not text:
            return {}
        cross = [a.get("href") for a in entry.select("a.cross-ref") if "doi.org/" in (a.get("href") or "")]
        refs.append({"raw": text, "doi": _pick_doi(_clean_doi(cross[0]) if cross else None, _printed_doi(text))})
        labels.append(entry.get("data-content"))
    return _result(refs, _numbering_whole(labels))


# Frontiers: the 2024 template's <li class="References__item"> (label, text, then a "References__links" list of
# PubMed / CrossRef / Google Scholar links), the older one's <div class="References"> holding the entry
# ("ReferencesCopy1", its number typed in: "1. Temple, S. ...") and its links ("ReferencesCopy2")
def frontiers_references(soup):
    refs, labels = [], []
    if items := soup.select("li.References__item"):
        for item in items:
            content = item.select_one(".References__content")
            text = _text_without(content, ".References__links") if content else ""
            if not text:
                return {}
            label = item.select_one(".References__label")
            labels.append(squash(label.get_text()) if label else None)
            refs.append({"raw": text, "doi": _pick_doi(_doi_link(item, ".References__links a[href*='doi.org/']"),
                                                         _printed_doi(text))})
        return _result(refs, _numbering_whole(labels))
    blocks = soup.select("div.References")
    texts, dois = [], []
    for block in blocks:
        copy1 = block.select_one(".ReferencesCopy1")
        text = squash(copy1.get_text(" ")) if copy1 else ""
        if not text:
            return {}
        texts.append(re.sub(r"\s+([,.;:)\]])", r"\1", text))
        dois.append(_doi_link(block, ".ReferencesCopy2 a[href*='doi.org/']"))
    if not texts:
        return {}
    stripped, numbered = _without_list_numbers(texts)
    refs = [{"raw": t, "doi": _pick_doi(d, _printed_doi(t))} for t, d in zip(stripped, dois)]
    return _result(refs, numbered)


# Silverchair (ACS, RSC, Oxford Academic, AIP, JAMA, GeoScienceWorld ...): <div class="ref-list"> of
# <div class="ref"><div class="ref-content"><span class="label">1.</span><div class="ref-body">..., each entry with its
# "Google Scholar", "Crossref", "Search ADS", "PubMed" and OpenURL link blocks
_SILVERCHAIR_LINKS = (".citation-links, .crossref-doi, .adsDoiReference, .xslopenurl, .google-scholar-ref-link, "
                      ".worldcat-reference-ref-link, .label, .title-label, .inst-open-url-holders")
_BUTTON_WORDS = {"pubmed", "crossref", "google scholar", "search ads", "worldcat", "pubmed central", "pmc", "ads"}


def silverchair_references(soup):
    lists = soup.select("div.ref-list")
    if len(lists) != 1:
        return {}
    refs, labels = [], []
    for entry in lists[0].select("div.ref-content"):
        if entry.find_parent("div", class_="ref-content"):
            continue
        body = copy.copy(entry)
        for tag in body.select("div.pub-id"):  # a "PubMed" button outside the link block; a printed DOI stays
            if squash(tag.get_text()).lower() in _BUTTON_WORDS:
                tag.decompose()
        text = _text_without(body, _SILVERCHAIR_LINKS)
        if not text:
            return {}
        label = entry.select_one(".label")
        labels.append(squash(label.get_text()) if label else None)
        refs.append({"raw": text, "doi": _pick_doi(
            _doi_link(body, ".pub-id a, .pub-id-doi a"), _printed_doi(text), _doi_link(entry, ".crossref-doi a"))})
    return _result(refs, _numbering_whole(labels))


# PLOS: <ol class="references"><li><span class="order">1.</span>... text ... <ul class="reflinks" data-doi="...">
# ("View Article", "PubMed/NCBI", "Google Scholar")
def plos_references(soup):
    lists = soup.select("ol.references")
    if len(lists) != 1:
        return {}
    refs, labels = [], []
    for item in lists[0].find_all("li", recursive=False):
        text = _text_without(item, "span.order, ul.reflinks")
        if not text:
            return {}
        order = item.select_one("span.order")
        labels.append(squash(order.get_text()) if order else None)
        links = item.select_one("ul.reflinks")
        linked = _clean_doi(links.get("data-doi")) if links is not None else None
        refs.append({"raw": text, "doi": _pick_doi(linked, _printed_doi(text))})
    return _result(refs, _numbering_whole(labels))


# PubMed Central (2024 template): <section class="ref-list"> (entries sometimes in nested sub-sections) holding
# <li><span class="label">1.</span><cite>entry text</cite> [<a>DOI</a>] [<a>PMC free article</a>] [<a>PubMed</a>]
# [<a>Google Scholar</a>]</li>; scanned back issues print a "Selected References" list that says it may be partial
_PMC_PARTIAL = re.compile(r"may not be the complete list|selected references", re.I)


def pmc_references(soup):
    sections = [s for s in soup.select("section.ref-list") if not s.find_parent("section", class_="ref-list")]
    if not sections:
        return {}
    refs, labels, whole = [], [], True
    for section in sections:
        for item in section.find_all("li"):
            cite = item.find("cite")
            if cite is None or item.find_parent("cite") is not None:
                return {}
            text = _text_without(cite, "a[href*='scholar.google'], a[href*='pubmed.ncbi']")
            if not text:
                return {}
            label = item.find("span", class_="label", recursive=False)
            labels.append(squash(label.get_text()) if label else None)
            linked = None
            for a in item.find_all("a", href=True):
                if a.find_parent("cite") is None and (linked := _clean_doi(a["href"])):
                    break
            refs.append({"raw": text, "doi": _pick_doi(linked, _printed_doi(text))})
        heading_and_notes = " ".join(squash(t.get_text(" ")) for t in section.find_all(["h2", "h3", "p"], recursive=False))
        if _PMC_PARTIAL.search(heading_and_notes):
            whole = False
    return _result(refs, whole and _numbering_whole(labels))


# Lippincott (journals.lww.com): <div class="article-references__item js-article-reference"> holding the entry, its
# number typed in ("1.", "[1].", or a bullet "•") and a nested <div> of "Cited Here" / PubMed / CrossRef links
_LWW_BULLET = re.compile(r"^[•·▪]\s*")
_LWW_NUMBER = re.compile(r"^\[(\d{1,4})\]\.?\s*")


def lww_references(soup):
    texts, dois = [], []
    for entry in soup.select("div.article-references__item.js-article-reference"):
        if entry.find_parent("div", class_="article-references__item"):
            continue
        text = _text_without(entry, "div, ul")
        if not text:
            return {}
        texts.append(_LWW_NUMBER.sub(r"\1. ", _LWW_BULLET.sub("", text)))
        link = entry.select_one("ul.article-references__item-links a[href*='doi.org/10.']")
        dois.append(_clean_doi(unquote(link["href"])) if link is not None else None)
    if not texts:
        return {}
    stripped, numbered = _without_list_numbers(texts)
    refs = [{"raw": t, "doi": _pick_doi(d, _printed_doi(t))} for t, d in zip(stripped, dois)]
    return _result(refs, numbered)


# AIP's older Scitation template: <ol><li><span class="ref-num">1.</span><span class="ref-text">entry, then its
# "Google Scholar" link and, in <span class="sfxlink">, a "Scitation" link (/doi/10.1063/...) or "Crossref" / "ISI"
# linkouts (a note printed after the links is the entry's)
_SCITATION_BUTTONS = {"google scholar", "scitation", "crossref", "isi", "medline", "cas", "pubmed", "chemport",
                      "spin", "ads"}
_LINKOUT_KEY = re.compile(r"[?&]key=(10\.\d{4,9}/[^&\s]+)")


def scitation_references(soup):
    refs, labels = [], []
    for item in soup.select("li"):
        number, body = item.find("span", class_="ref-num"), item.find("span", class_="ref-text")
        if number is None or body is None or number.parent is not item:
            continue
        body = copy.copy(body)
        linked = None
        for a in body.find_all("a", href=True):
            label = squash(a.get_text()).lower()
            href = unquote(a["href"])
            if label == "scitation" and (m := re.match(r"^/doi/(10\.\d{4,9}/\S+)", href)):
                linked = linked or _clean_doi(m.group(1))
            elif label == "crossref" and (m := _LINKOUT_KEY.search(href)):
                linked = linked or _clean_doi(m.group(1))
            if label in _SCITATION_BUTTONS:
                a.decompose()
        text = squash(body.get_text(" "))
        text = re.sub(r"\s+([,.;:)\]])", r"\1", text)
        text = re.sub(r"([(\[])\s+", r"\1", text).strip(" ,")
        if not text:
            return {}
        labels.append(squash(number.get_text()))
        refs.append({"raw": text, "doi": _pick_doi(linked, _printed_doi(text))})
    return _result(refs, _numbering_whole(labels))


# JAMA Network: <div class="references"><div class="reference"><a class="reference-number">1.</a>
# <div class="reference-content">entry, then PubMed / Google Scholar / Crossref (a.crossref-doi) links. The page can
# print the list twice (article and references tab): the first is read.
_JAMA_LINKS = "a.google-scholar-ref-link, a.crossref-doi, a.pubmed-link, .inst-open-url-holders, a.pmc-link"


def jama_references(soup):
    container = soup.select_one("div.references")
    if container is None:
        return {}
    refs, labels = [], []
    for entry in container.select("div.reference"):
        content = entry.select_one("div.reference-content")
        text = _text_without(content, _JAMA_LINKS) if content is not None else ""
        if not text:
            return {}
        number = entry.select_one("a.reference-number")
        labels.append(squash(number.get_text()) if number is not None else None)
        # the DOI link printed in the entry before the Crossref button, whose href can stop early ("10.5811/westjem")
        refs.append({"raw": text, "doi": _pick_doi(_doi_link(content, 'a[href*="doi.org/10."]'),
                                                    _doi_link(entry, "a.crossref-doi"), _printed_doi(text))})
    return _result(refs, _numbering_whole(labels))


# Hindawi: <li class="ArticleReferences_articleReference__..."><div class="referenceContent"><p class="referenceText">
# entry</p>View at: <a href="https://doi.org/...">Publisher Site</a> | Google Scholar
def hindawi_references(soup):
    refs = []
    for entry in soup.select("div.referenceContent"):
        text_tag = entry.select_one("p.referenceText")
        text = squash(text_tag.get_text(" ")) if text_tag is not None else ""
        text = re.sub(r"([(\[])\s+", r"\1", re.sub(r"\s+([,.;:)\]])", r"\1", text)).strip()
        if not text:
            return {}
        refs.append({"raw": text, "doi": _pick_doi(_doi_link(entry, "a[href*='doi.org/10.']"), _printed_doi(text))})
    return _result(refs, True)


# HighWire (BMJ, CMAJ, J Neurosci, AJNR, SNMMI ...): <div class="section ref-list"><ol class="cit-list"><li> with
# <div class="cit-metadata"> (author list and <cite>) and a <div class="cit-extra"> of OpenUrl / CrossRef / PubMed
# links; the OpenUrl link's query names the cited work's DOI (rft_id=info:doi/...)
_OPENURL_DOI = re.compile(r"rft_id=info:doi/(10\.\d{4,9}/[^&\s]+)")
_EXTERNAL_REF_DOI = re.compile(r"external-ref\?access_num=(10\.\d{4,9}/[^&\s]+)&link_type=DOI")


def highwire_references(soup):
    lists = [ol for ol in soup.select("div.ref-list ol.cit-list") if not ol.find_parent("ol", class_="cit-list")]
    if len(lists) != 1:
        return {}
    refs = []
    for item in lists[0].find_all("li", recursive=False):
        meta = item.select_one("div.cit-metadata")
        text = squash(meta.get_text(" ")) if meta is not None else ""
        text = re.sub(r"([(\[])\s+", r"\1", re.sub(r"\s+([,.;:)\]])", r"\1", text)).strip()
        if not text:
            return {}
        openurl = None
        for a in item.select("div.cit-extra a[href]"):
            href = unquote(unquote(a["href"]))
            if m := (_OPENURL_DOI.search(href) or _EXTERNAL_REF_DOI.search(href)):
                openurl = _clean_doi(m.group(1))
                break
        refs.append({"raw": text, "doi": _pick_doi(_doi_link(meta, "a[href*='doi.org/10.']"), _printed_doi(text),
                                                     openurl)})
    return _result(refs, True)


# De Gruyter Brill full text: <span class="ref-list"><p class="reference"><span class="reference-label">1. </span>
# <span class="reference-mixed-citation">entry</span> then "Search in Google Scholar" / PubMed / a.doi links
def degruyter_references(soup):
    lists = soup.select(".ref-list")
    lists = [lst for lst in lists if not lst.find_parent(class_="ref-list")]
    if len(lists) != 1:
        return {}
    refs, labels = [], []
    for entry in lists[0].select("p.reference"):
        cite = entry.select_one("span.reference-mixed-citation")
        text = squash(cite.get_text(" ")) if cite is not None else ""
        text = re.sub(r"([(\[])\s+", r"\1", re.sub(r"\s+([,.;:)\]])", r"\1", text)).strip()
        if not text:
            return {}
        label = entry.select_one("span.reference-label")
        labels.append(squash(label.get_text()).rstrip(".") if label is not None else None)
        outside = [a for a in entry.select("a.doi[href]") if not a.find_parent(class_="reference-mixed-citation")]
        refs.append({"raw": text, "doi": _pick_doi(_doi_link(cite, "a[href*='doi.org/10.']"), _printed_doi(text),
                                                     _clean_doi(outside[0]["href"]) if outside else None)})
    if not refs:
        return {}
    whole = all(lab is None for lab in labels) or _numbering_whole(labels)
    return _result(refs, whole)


# ScienceDirect: <section class="bibliography"><section class="bibliography-sec"><ol class="references"><li>
# <span class="label">[1]</span><span class="reference"> authors / title / host (with the DOI link), then
# div.ReferenceLinks (Scopus, Google Scholar)
def sciencedirect_references(soup):
    sections = soup.select("section.bibliography")
    if len(sections) != 1:
        return {}
    refs, labels = [], []
    for item in sections[0].select("ol.references > li"):
        entry = item.select_one("span.reference")
        text = _text_without(entry, "div.ReferenceLinks, svg") if entry is not None else ""
        if not text:
            return {}
        label = item.select_one("span.label")
        labels.append(squash(label.get_text()).strip("[]") if label is not None else None)
        # the host line prints the DOI; else ReferenceLinks' Crossref button links it
        refs.append({"raw": text, "doi": _pick_doi(_doi_link(entry.select_one("div.host") or entry,
                                                              "a[href*='doi.org/10.']"), _printed_doi(text),
                                                     _doi_link(entry, "div.ReferenceLinks a[href*='doi.org/10.']"))})
    return _result(refs, _numbering_whole(labels))


# Dove Medical Press: <h2>References</h2><p id="cit0001" class="$reftext"><a name="cit0001">1.</a> entry</p>
def dove_references(soup):
    refs, labels = [], []
    for entry in soup.find_all("p", class_="$reftext"):
        number = entry.find("a", attrs={"name": True})
        labels.append(squash(number.get_text()) if number is not None else None)
        entry = copy.copy(entry)
        if (first := entry.find("a", attrs={"name": True})) is not None:
            first.decompose()
        text = squash(entry.get_text(" "))
        text = re.sub(r"([(\[])\s+", r"\1", re.sub(r"\s+([,.;:)\]])", r"\1", text)).strip()
        if not text:
            return {}
        refs.append({"raw": text, "doi": _pick_doi(_doi_link(entry, "a[href*='doi.org/10.']"), _printed_doi(text))})
    return _result(refs, _numbering_whole(labels))


# SCIRP: a table of <tr><td>[<a href="../reference/referencespapers?referenceid=...">1</a>]</td><td><a name="ref1">
# </a>entry <br/>[<a href="https://doi.org/...">CrossRef</a>] [<a>PubMed</a>]</td></tr>
def scirp_references(soup):
    refs, labels = [], []
    for link in soup.select("td > a[href*='referencespapers?referenceid=']"):
        row = link.find_parent("tr")
        cells = row.find_all("td", recursive=False) if row is not None else []
        if len(cells) != 2:
            return {}
        labels.append(squash(link.get_text()))
        cell = copy.copy(cells[1])
        for a in cell.find_all("a", href=True):
            a.decompose()  # the [CrossRef] / [PubMed] link buttons; a printed DOI is text
        for br in cell.find_all("br"):
            br.replace_with(" ")
        text = _BRACKET_LEFTOVER.sub("", squash(cell.get_text()))
        text = re.sub(r"([(\[])\s+", r"\1", re.sub(r"\s+([,.;:)\]])", r"\1", text)).strip()
        if not text:
            return {}
        refs.append({"raw": text, "doi": _pick_doi(_printed_doi(text), _doi_link(cells[1], "a[href*='doi.org/10.']"))})
    return _result(refs, _numbering_whole(labels))


# The JATS journal template of Korean society journals (M2PI / KAMJE hosts): <div class="ref-list table"><div
# name="jats-ref-pub" class="ref_layer">1. entry <br/> crossref / pubmed icon links</div>
def jats_ref_layer_references(soup):
    refs, labels = [], []
    for entry in soup.select("div.ref_layer"):
        entry = copy.copy(entry)
        crossref = _doi_link(entry, "a[href*='doi.org/10.']")
        for tag in entry.find_all(["a", "font"]):
            if tag.find("img") is not None or tag.name == "font":
                tag.decompose()
        text = squash(entry.get_text(" "))
        m = re.match(r"(\d+)\.\s+", text)
        labels.append(m.group(1) if m else None)
        text = text[m.end():] if m else text
        text = re.sub(r"([(\[])\s+", r"\1", re.sub(r"\s+([,.;:)\]])", r"\1", text)).strip()
        if not text:
            return {}
        refs.append({"raw": text, "doi": _pick_doi(_printed_doi(text), crossref)})
    if None in labels:
        return {}
    return _result(refs, _numbering_whole(labels))


# PubFactory (ASTMH, AMS, Brill, Bristol UP ...): <div class="content-references-list"><ul class="List"><li><div
# class="reference"><span class="enumerator">1.</span><p class="citationText">...</p><ul class="citationActions">
def pubfactory_references(soup):
    refs, labels = [], []
    # the first list only: a page can print it again in another tab
    if (container := soup.select_one("div.content-references-list")) is None:
        return {}
    for entry in container.select("li div.reference"):
        cite = entry.select_one("p.citationText")
        if cite is None:
            return {}
        number = entry.select_one("span.enumerator")
        labels.append(squash(number.get_text()).rstrip(".") if number else None)
        text = re.sub(r"\s+([,.;:)\]])", r"\1", squash(cite.get_text("")))
        if not text:
            return {}
        refs.append({"raw": text, "doi": _pick_doi(_printed_doi(text), _doi_link(cite, "a[href*='doi.org/10.']"))})
    return _result(refs, all(labels) and _numbering_whole(labels) or not any(labels))


# Magtech (Beijing Magtech, ~65 mostly Chinese journal hosts; magtech.py reads the older template's bylines), oxjob #4531.
# The older template's panel: <a id="reference">参考文献 <span class="badge">30</span></a>, then div#collapseThree with one
# table row per reference (magtech.py's rows), or the whole list in one cell: "[1] ...<br>[2] ...", or run together.
# The newer template (body#metaVue) keeps the list in one of four places:
#   table.mag_rich_ref_table, one per reference, order-1-num its place in the page's own order;
#   window.metaData = {"referenceList": [{"label": "1", "citationList": [{"content": ..., "doi": ...}]}]} in a script;
#   <div class="main_content_center_left_one_cankaowenxian">[1] ...<br>[2] ...</div>;
#   "reference":"[1] ...\n[2] ..." in a script's article record.
# Many of its pages load the list from a second file and hold only "{{...}}" slots: those give nothing.
# A reference printed in Chinese and then in English under one number is one reference, joined with a space.
# (every pattern below runs on untrusted text: no repeat inside a repeat, ASCII digits, bounded lengths)
_MAGTECH_NUMBER = re.compile(r"[\[［〔【]\s?([0-9]{1,3})\s?[\]］〕】]")
_MAGTECH_PLAIN_NUMBER = re.compile(r"(?m)^([0-9]{1,3})(?:\s?[.．、]\s?|\s)(?=[^\W\d])")
# a bracket inside a reference, not its number: "Journal of Chemistry, 12[3]: 45-52", "自然资办发[12]号"
_MAGTECH_ISSUE = re.compile(r"\s?[:：,，.;；)）号]")
# lists of other articles, numbered the same way, that a broken page could nest in the panel
_MAGTECH_OTHER_LIST = re.compile(r"(?im)^[^\w\n]{0,3}(?:相关文章|编辑推荐|推荐阅读|本文评价|related articles)(.*)$")
# one link button printed after a reference: "[CrossRef]", "本文引用 [1]", "[本文引用: 2]"
_MAGTECH_BUTTON = re.compile(
    r"\s?[\[［]?\s?(?:本文引用|CrossRef|PubMed|CSCD|Google Scholar|百度学术|万方)\s?[:：]?\s?"
    r"(?:[(\[（]?[0-9]{1,5}[)\]）]?)?\s?[\]］]?\s?$", re.I)
_MAGTECH_BUTTON_CHARS = 40  # longer than any button
_MAGTECH_METADATA = re.compile(r"\bwindow\.metaData\s{0,9}=\s{0,9}(?=\{)")
_MAGTECH_YEAR = re.compile(r"(?<!\d)(?:1[6-9]|20)\d\d(?!\d)")
# how a reference that was not cut ends: a stop, a closing bracket or quote, a page or year (a page can be "e12a")
_MAGTECH_END = re.compile(r"(?:[.。．;；)）\]］”\"’》>/]|\d[A-Za-z]?)$")
_ESCAPED_TAG = re.compile(r"</?(?:i|b|em|strong|sub|sup|span|font|p|br|a)\b[^<>]*>", re.I)


def _magtech_lines(node):
    """The node's printed lines: a new one at each <br>, paragraph, item or row."""
    node = copy.copy(node)
    for tag in node.find_all(["script", "style", "template"]):
        tag.decompose()
    for tag in node.find_all(["br", "p", "li", "tr", "div"]):
        tag.insert_before("\x00")
        if tag.name != "br":
            tag.insert_after("\x00")
    return _magtech_clean_lines(node.get_text().split("\x00"))


def _magtech_clean_lines(lines):
    return [line for line in (squash(_ESCAPED_TAG.sub("", unescape(line))) for line in lines) if line]


def _magtech_cut(text, marks):
    """(entries, text before the first) of the text cut at the marks [(number, start, end)] that run 1, 2, 3 ..."""
    entries, last, before = [], None, ""
    for number, start, end in marks:
        if number == len(entries) + 1:
            if last is None:
                before = text[:start]
            else:
                entries[-1] = text[last:start]
            entries.append("")
            last = end
    if entries:
        entries[-1] = text[last:]
    return entries, before


def _magtech_without_buttons(text):
    """The squashed text without the link buttons at its end, taken off one at a time."""
    end = len(text)
    while m := _MAGTECH_BUTTON.search(text, max(0, end - _MAGTECH_BUTTON_CHARS), end):
        end = m.start()
    return text[:end].strip()


def _magtech_before_other_list(text):
    """(the text before another list's heading, whether that is surely where this one ends)."""
    m = _MAGTECH_OTHER_LIST.search(text)
    if m is None:
        return text, True
    # a line that is the heading and its count; a cited title that opens a line with the same words goes on, and so
    # may the list after it
    listed = [int(n.group(1)) for n in _MAGTECH_NUMBER.finditer(text, 0, m.start())]
    after = _MAGTECH_NUMBER.search(text, m.end())
    heading = not re.search(r"[^\W\d_]", m.group(1)) and not (
        after is not None and listed and int(after.group(1)) == listed[-1] + 1)
    return text[:m.start()], heading


def _magtech_numbered(lines):
    """([raw], whole) of a list printed with its numbers in the text."""
    text, whole = _magtech_before_other_list("\n".join(lines))
    inline = [(int(m.group(1)), m.start(), m.end()) for m in _MAGTECH_NUMBER.finditer(text)
              if not (m.start() and text[m.start() - 1].isalnum() and _MAGTECH_ISSUE.match(text, m.end()))]
    opening = [m for m in inline if m[1] == 0 or text[m[1] - 1] == "\n"]
    entries, before = _magtech_cut(text, opening)
    marks, by_line = inline, len(entries) >= 2
    found, found_before = _magtech_cut(text, inline)
    # entries run together on one line; or some of them, where the lines' own numbers skip what stands inside a line and
    # go on after it ("[6] ... [7] ...<br>[8] ..."). Never a number after the last line's: that can be the entry's words
    if not by_line or opening[-1][0] == len(found) > len(entries):
        entries, before, by_line = found, found_before, False
    plain = [(int(m.group(1)), m.start(), m.end()) for m in _MAGTECH_PLAIN_NUMBER.finditer(text)]
    if not entries:
        entries, before = _magtech_cut(text, plain)
        marks, by_line = plain, True
        if len(entries) < 2:
            return [], False
    elif any(number == len(entries) + 1 for number, _, _ in plain):
        whole = False  # "[1] ...", then "2. ..." and "3. ..." on lines of their own
    # nothing before the first entry, and every number in its turn or repeated before the same entry's translation (a
    # gap, "[25] ... [1] ... [26]", or a next number that doesn't open its line: entries the numbers can't tell apart)
    whole, at = whole and not before.strip(), 0
    for number, start, _ in marks:
        opens = not by_line or start == 0 or text[start - 1] == "\n"
        whole = whole and (number == at or number == at + 1 and opens)
        at = max(at, number)
    raws = []
    for i, entry in enumerate(entries, 1):
        # the number again before the English version: "[1] 张三. ...\n[1] Zhang S. ..."
        entry = re.sub(rf"(?m)^[\[［〔【]\s?{i}\s?[\]］〕】]", " ", entry)
        raws.append(_magtech_without_buttons(squash(entry)))
    return raws, whole


def _magtech_list(lines):
    """([raw], whole) of a list printed as text. One without numbers is kept when its lines read as references, and is
    never whole: nothing says a line is one reference."""
    raws, whole = _magtech_numbered(lines)
    if raws:
        return raws, whole
    if len(lines) >= 2 and sum(bool(_MAGTECH_YEAR.search(line)) for line in lines) >= 0.7 * len(lines):
        return [_magtech_without_buttons(line) for line in lines], False
    return [], False


def _magtech_result(raws, whole, stated="", dois=None):
    """The result; `stated`: the count the page's heading prints, as its digits, or ""."""
    if not raws or any("{{" in raw for raw in raws):
        return {}
    # (an entry that is only its number stays out of the list, and the list isn't whole)
    whole = whole and all(len(raw) > 10 for raw in raws) and stated in ("", str(len(raws))) and bool(
        _MAGTECH_YEAR.search(raws[-1]) and _MAGTECH_END.search(raws[-1]))
    dois = dois or [None] * len(raws)
    return _result([{"raw": raw, "doi": _pick_doi(doi, _printed_doi(raw))} for raw, doi in zip(raws, dois) if raw], whole)


def _magtech_panel(soup):
    from parseland_lib.publisher.parsers.magtech import Magtech, _template_head  # (that module's parser is the rows')
    heading, box = soup.find(id="reference"), soup.find(id="collapseThree")
    if heading is None or box is None or not _template_head(soup):
        return {}
    badge = heading.find(class_="badge")
    stated = re.sub(r"[^0-9]", "", badge.get_text()) if badge is not None else ""
    refs, count = Magtech(soup).reference_rows()
    if refs:
        last = refs[-1]["raw"]
        return _result(refs, count > 0 and stated in ("", str(count)) and bool(
            _MAGTECH_YEAR.search(last) and _MAGTECH_END.search(last)))
    return _magtech_result(*_magtech_list(_magtech_lines(box)), stated=stated)


def _magtech_rich_rows(soup):
    tables = [t for t in soup.select("#mag_rich_ref_list table.mag_rich_ref_table, #mag_rich_ref_tab table.mag_rich_ref_table")
              if "{{" not in (t.get("id") or "") and t.find_parent("template") is None]
    places = [t.get("order-1-num") or "" for t in tables]
    if not tables or not all(re.fullmatch(r"[0-9]{1,4}", p) for p in places) or len(set(places)) != len(places):
        return {}  # the page's own order can't be told
    raws, dois, labels = [], [], []
    for table in sorted(tables, key=lambda t: int(t["order-1-num"])):
        cells = table.select_one("tr").find_all("td", recursive=False) if table.select_one("tr") is not None else []
        if len(cells) != 2:
            return {}
        parts = [d for d in cells[1].select("div.new_full_rich_cankaowenxian_zuozhe")
                 if "new_full_rich_cankaowenxian_lianjie" not in d["class"]]
        raws.append(squash(" ".join(_magtech_text(d) for d in parts)))
        dois.append(_doi_link(cells[1], "div.new_full_rich_cankaowenxian_lianjie a[href*='doi.org/10.']"))
        labels.append(squash(cells[0].get_text()).strip("[]［］."))
    return _magtech_result(raws, all(labels) and labels == [str(i) for i in range(1, len(labels) + 1)], dois=dois)


def _magtech_text(node):
    return " ".join(_magtech_lines(node))


def _magtech_fragment(markup):
    """A record's markup, parsed with no wrapper of ours: a stray "</div>" would close it and drop what follows."""
    return BeautifulSoup("<body>" + markup.replace("\x00", " "), "lxml")


def _magtech_metadata(soup):
    """The article's own record, window.metaData = {...}: {} when the page has none, or more than one that differ."""
    records = []
    for tag in soup.find_all("script"):
        script = tag.string or ""
        for m in _MAGTECH_METADATA.finditer(script) if '"reference' in script else ():
            try:
                record = json.JSONDecoder(strict=False).raw_decode(script, m.end())[0]
            except (ValueError, RecursionError):
                return {}
            if record not in records:
                records.append(record)
    return records[0] if len(records) == 1 else {}


def _magtech_reference_list(rows):
    """metaData's "referenceList": [{"label": "1", "citationList": [{"content": ..., "doi": ...}]}]"""
    if not isinstance(rows, list) or not all(isinstance(row, dict) and isinstance(row.get("citationList"), list) and all(
            isinstance(c, dict) for c in row["citationList"]) for row in rows):
        return {}
    raws, dois = [], []
    for row in rows:
        texts = [c["content"] for c in row["citationList"] if isinstance(c.get("content"), str)]
        raws.append(squash(" ".join(_magtech_text(_magtech_fragment(text)) for text in texts)))
        links = [link for c in row["citationList"] for link in (c.get("doi"), c.get("url")) if isinstance(link, str)]
        dois.append(next((doi for link in links if (doi := _clean_doi(link))), None))
    labels = [str(row.get("label") or "").strip("[]［］. ") for row in rows]
    return _magtech_result(raws, labels == [str(i) for i in range(1, len(rows) + 1)], dois=dois)


def _magtech_record_text(value):
    """metaData's "article": {"reference": "[1] ...\n[2] ..."}; it breaks lines with "\n" too, where markup doesn't."""
    if not isinstance(value, str) or not value.strip():
        return {}
    return _magtech_result(*_magtech_list(_magtech_lines(_magtech_fragment(re.sub(r"[\r\n]+", "<br/>", value)))))


def _magtech_printed_box(box):
    if box.find_parent("template") is not None or box.find("table") is not None or "{{" in str(box):
        return {}
    found = _magtech_result(*_magtech_list(_magtech_lines(box)))
    after = next((x for x in box.next_siblings if not (type(x) is NavigableString and not x.strip())), None)
    if found and (getattr(after, "name", None) == "br" or type(after) is NavigableString and after.strip()):
        found["references_complete"] = False  # a stray "</div>" closed the box: the text goes on after it
    return found


def _magtech_page(soup):
    record = _magtech_metadata(soup)
    article = record.get("article")
    # the places the page can keep the list, the best marked up first
    found = [_magtech_rich_rows(soup), _magtech_reference_list(record.get("referenceList")),
             *map(_magtech_printed_box, soup.select("div.main_content_center_left_one_cankaowenxian")),
             _magtech_record_text(article.get("reference") if isinstance(article, dict) else None)]
    found = [f for f in found if f]
    if not found:
        return {}
    agree = len({len(f["references"]) for f in found}) == 1
    return {**found[0], "references_complete": agree and found[0]["references_complete"]}


def magtech_references(soup, lp_content):
    if raw_has(lp_content, 'id="metaVue"'):
        return _magtech_page(soup)
    return _magtech_panel(soup)


def _via(name, found):
    """The reader's result, naming the reading path (parse.py gates whole calls by path and host, #2849)."""
    return {**found, "references_via": "site:" + name} if found.get("references") else found


def site_references(soup, lp_content):
    if raw_has(lp_content, "content-references-list") and raw_has(lp_content, "citationText") and not soup.find(
            "meta", attrs={"name": "citation_reference"}):
        return _via("pubfactory", pubfactory_references(soup))
    if raw_has(lp_content, 'name="jats-ref-pub"') and raw_has(lp_content, 'class="ref_layer"'):
        return _via("jats_ref_layer", jats_ref_layer_references(soup))
    if raw_has(lp_content, "referencespapers?referenceid="):
        return _via("scirp", scirp_references(soup))
    if raw_has(lp_content, 'class="$reftext"'):
        return _via("dove", dove_references(soup))
    if raw_has(lp_content, 'class="bibliography') and raw_has(lp_content, "bibliography-sec"):
        return _via("sciencedirect", sciencedirect_references(soup))
    if raw_has(lp_content, "reference-mixed-citation") and raw_has(lp_content, 'class="reference"'):
        return _via("degruyter", degruyter_references(soup))
    if raw_has(lp_content, "html-references_list"):
        return _via("mdpi", mdpi_references(soup))
    if raw_has(lp_content, "References__item") or raw_has(lp_content, "ReferencesCopy1"):
        return _via("frontiers", frontiers_references(soup))
    if raw_has(lp_content, '<ol class="references">') and raw_has(lp_content, "reflinks"):
        return _via("plos", plos_references(soup))
    if raw_has(lp_content, 'name="ncbi_db"') and raw_has(lp_content, "<cite") and (pmc := pmc_references(soup)):
        return _via("pmc", pmc)
    if raw_has(lp_content, 'class="ref-list') and raw_has(lp_content, "ref-content"):
        return _via("silverchair", silverchair_references(soup))
    if raw_has(lp_content, "js-article-reference"):
        return _via("lww", lww_references(soup))
    if raw_has(lp_content, "cit-metadata") and raw_has(lp_content, "cit-list") and (hw := highwire_references(soup)):
        return _via("highwire", hw)
    if raw_has(lp_content, 'class="referenceText"') and raw_has(lp_content, 'class="referenceContent"'):
        return _via("hindawi", hindawi_references(soup))
    if raw_has(lp_content, 'class="reference-content"') and raw_has(lp_content, 'class="reference-number"'):
        return _via("jama", jama_references(soup))
    if raw_has(lp_content, 'class="ref-num"') and raw_has(lp_content, 'class="ref-text"'):
        return _via("scitation", scitation_references(soup))
    # (a page that states its list in citation_reference tags keeps those: parse.py reads them)
    if (raw_has(lp_content, 'id="reference"') and raw_has(lp_content, "collapseThree") or raw_has(
            lp_content, 'id="metaVue"') and raw_has(lp_content, "main_content_center_left_one")) and not raw_has(
            lp_content, "citation_reference"):
        found = magtech_references(soup, lp_content)
        return _via("magtech", found)
    return {}


_KV_DOI = re.compile(r"(?:^|;)\s*citation_doi=(.+?)\s*(?=;\s*citation_\w+=|;?\s*$)")  # SICI DOIs hold ";"


def keyed_citation_tags(soup):
    """citation_reference tags in Highwire's key=value form ("citation_title=...; citation_author=...;"), the page's
    only statement of its reference list when it prints none (Silverchair, Atypon and HighWire sites that load the
    list into a tab): one entry per tag, as the tag states it. Plain-text tags beside them are entries too."""
    texts = [squash(m.get("content")) for m in soup.find_all("meta", attrs={"name": "citation_reference"})]
    if not texts or sum("citation_" in t for t in texts) * 2 < len(texts):
        return {}  # mostly printed text: a list in the plain form, where one key=value tag is a stray (#2239)
    if _printed_in_body(soup, texts):
        return {}  # the page prints its list: the tags are not what it shows
    refs = []
    for text in texts:  # one entry per tag, in tag order: a repeated tag is its own entry (charter § 6 2026-12-04 06:45)
        if not text:
            continue
        if "citation_" in text:
            m = _KV_DOI.search(text)
            doi = _clean_doi(m.group(1).strip()) if m else None
        else:
            doi = _printed_doi(text)
        refs.append({"raw": text, "doi": doi})
    # whole when every tag holds an entry and nothing on the page says entries are missing (a References tab that is
    # empty, still loading or on another page doesn't say so). A tag naming one author twice holds several references
    # run together (ACS writes a numbered entry's lettered parts into one tag): a list made mostly of such tags is not
    # one entry per reference.
    whole = all(texts) and sum(map(_repeats_an_author, texts)) <= len(texts) / 3
    return _result(refs, whole)


_KV_TITLE = re.compile(r"citation_title=([^;]+)")
_LETTERS = re.compile(r"[^\w]+")


def _printed_in_body(soup, texts):
    """True when the page's visible text prints the tags' references: the titles of several of them."""
    titles = [_LETTERS.sub(" ", m.group(1)).strip().lower() for t in texts if (m := _KV_TITLE.search(t))]
    titles = [t for t in titles if len(t) > 25][:12]
    if not titles:
        return False
    body = soup.body
    if body is None:
        return False
    text = " " + _LETTERS.sub(" ", body.get_text(" ")).lower() + " "
    found = sum(1 for t in titles if t in text)
    return found >= max(1, len(titles) // 3)


_KV_AUTHOR = re.compile(r"citation_author=([^;]+)")


def _repeats_an_author(text):
    names = [squash(n).lower() for n in _KV_AUTHOR.findall(text)]
    return len(names) != len(set(names))
