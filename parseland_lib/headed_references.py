"""A reference list printed under its own heading, for pages no parser or site reader took a list from.

Small publishers' templates (journal sites built on WordPress, Elementor, in-house CMSs, OJS forks) print the list as
an <ol> or <ul> right under a "References" / "Bibliography" / "Literatura" heading, one <li> per entry. The reader
takes that one list and nothing else: the heading must name a reference list and nothing more, the list must be the
first thing of its kind after the heading, and each item must read as one reference (a few words and a year or a
number). It never takes a list run into another list under the same heading: that's two lists, or one cut in two.
"""
import copy
import re

from parseland_lib.back_matter import _clean_doi, _linkout_key_doi, _pick_doi, _printed_doi, _without_list_numbers
from parseland_lib.publisher.parsers.utils import squash

_HEADING = re.compile(
    r"^\W*(?:\d+\.?\s*)?(?:references?(?: list| cited)?|bibliography|bibliographie|bibliograf[ií]a|bibliografie|"
    r"literature(?: cited)?|works cited|literatur|literatura|literaturverzeichnis|referencias(?: bibliogr[aá]ficas)?|"
    r"refer[eê]ncias(?: bibliogr[aá]ficas)?|r[ée]f[ée]rences(?: bibliographiques)?|riferimenti(?: bibliografici)?|"
    r"kaynak[çc]a|kaynaklar|daftar pustaka|referensi|referencje|bibliografia|"
    r"список литературы|литература|список використаних джерел|література|список источников|"
    r"参考文献|참고문헌)\s*(?:\(\d+\))?\s*:?\s*$", re.I)
_HEADING_TAGS = re.compile(r"^h[1-6]$")
_YEAR_OR_NUMBER = re.compile(r"\d")
# link buttons printed after an entry: not its text
_BUTTON_TEXT = re.compile(
    r"^\W*(?:google scholar|crossref|cross ref|pubmed|pmc|psycinfo|pubmed central|medline|scopus|web of science|isi|"
    r"free full text|full text|ft|abstract|view article|view in article|doi|scilit|ads|link|article|"
    r"semantic scholar|europe pmc|worldcat|search in google scholar|find in google scholar|back to text|"
    r"go to original source\.*|view in article)\W*$", re.I)
_MIN_ENTRIES = 2
_MIN_LABELLED_RUN = 6
_MIN_RUN = 4  # three paragraphs under a heading are too few to tell a list by
_DATED = re.compile(r"\b(?:1[6-9]|20)\d\d[a-z]?\b|\bn\.\s?d\.|\bin press\b", re.I)
_MORE = re.compile(r"\b(?:show|view|load|see|fetch) (?:all|more)\b", re.I)


_COUNT_LINE = re.compile(r"^this (?:article|chapter|paper) references \d+ other publications\.?$", re.I)


def _is_widget(tag):
    """A section-link button or a reference-count line between a heading and its list."""
    text = squash(tag.get_text(" "))
    links = tag.find_all("a")
    in_page = bool(links) and all((a.get("href") or "#").startswith("#") for a in links)  # a "Go to" section menu
    return bool(text) and len(text) < 80 and (tag.find("button") is not None or in_page or bool(_COUNT_LINE.match(
        text)))


def _signature(tag):
    return tag.name, tuple(tag.get("class") or ())


def _entry_run(first):
    """`first` and the siblings after it with the same tag name and classes, up to the first element that differs:
    entries printed one per <p> or <div>. None when the run holds a heading or a list (that's a section, not entries)."""
    run, sibling = [], first
    while sibling is not None and _signature(sibling) == _signature(first):
        if sibling.find(_HEADING_TAGS) or sibling.find(["ol", "ul", "table"]):
            return None
        run.append(sibling)
        sibling = sibling.find_next_sibling()
    return _Run(run)


class _Run(list):
    """Entries printed as sibling elements (one <p> or <div> each), standing in for a list's <li>s."""
    name = "run"


def _heading_list(heading):
    """The <ol>/<ul> the heading introduces: its first following element that is or holds a list, before any other
    heading, or a run of like <p> / <div> siblings there (one entry each). None when something else with text comes
    first."""
    node = heading
    for _ in range(6):
        sibling = node.find_next_sibling()
        while sibling is not None:
            if sibling.name in ("ol", "ul"):
                return sibling
            if sibling.name == "div" and len(sibling.find_all("li", recursive=False)) >= 2 and all(
                    child.name == "li" for child in sibling.find_all(True, recursive=False)):
                return sibling  # <div class="references"><li>..</li>..</div>: a list in all but name
            if _is_widget(sibling):  # "Click to copy section link", "This article references 49 other publications."
                sibling = sibling.find_next_sibling()
                continue
            if _HEADING_TAGS.match(sibling.name or "") or sibling.find(_HEADING_TAGS):
                return None
            lists = sibling.find_all(["ol", "ul"])
            if lists:
                text_before = squash(sibling.get_text()).find(squash(lists[0].get_text())[:30])
                return lists[0] if text_before == 0 else None
            if sibling.name in ("p", "div") and squash(sibling.get_text()) :
                # a wrapper that holds the run (<div class="refs"><p>..</p><p>..</p></div>) or the run itself
                inner = [c for c in sibling.find_all(True, recursive=False)]
                if sibling.name == "div" and len(inner) >= 3 and len({_signature(c) for c in inner}) == 1 and \
                        inner[0].name in ("p", "div") and squash(sibling.get_text()).startswith(
                            squash(inner[0].get_text())[:30]):
                    return _entry_run(inner[0])
                return _entry_run(sibling)
            if squash(sibling.get_text()):
                return None
            sibling = sibling.find_next_sibling()
        # the heading sits alone in a wrapper (<div class="title"><h2>References</h2></div>): look after the wrapper
        node = node.parent
        if node is None or node.name in ("body", "html") or len(squash(node.get_text())) > 80:
            return None
    return None


def _list_key(found):
    """What tells two printed copies of one list apart from two lists: the number of entries and their opening words."""
    items = list(found) if isinstance(found, _Run) else found.find_all("li", recursive=False)
    return len(items), tuple(squash(item.get_text(" "))[:60] for item in items[:3]), \
        squash(items[-1].get_text(" "))[:60] if items else ""


def _without_link_lists(item):
    """A list item without the nested lists of link buttons printed after its entry (<ul class="links"><li>Google
    Scholar</li>...</ul>, or an empty one), and with a single-item list around the entry unwrapped."""
    if not item.find(["ol", "ul"]):
        return item
    item = copy.copy(item)
    for nested in item.find_all(["ol", "ul"]):
        if nested.parent is None:
            continue
        texts = [squash(li.get_text(" ")) for li in nested.find_all("li")]
        if all(not t or _BUTTON_TEXT.match(t) for t in texts):
            nested.decompose()
    for nested in item.find_all(["ol", "ul"], recursive=False):
        inner = nested.find_all("li", recursive=False)
        if len(inner) == 1 and squash(item.get_text(" ")) == squash(inner[0].get_text(" ")):
            nested.replace_with(inner[0])
            inner[0].unwrap()
    return item


def _entry(item):
    item = copy.copy(item)
    doi, linkout = None, _linkout_key_doi(item)
    for a in item.find_all("a", href=True):
        href = a["href"]
        if "doi.org/10." in href and "scholar" not in href:
            doi = doi or _clean_doi(href)
        if _BUTTON_TEXT.match(a.get_text(" ", strip=True)) and not _printed_doi(a.get_text()):
            a.decompose()
    for tag in item.find_all(["sup"]):
        if tag.find("a", href=re.compile(r"^#")):
            tag.decompose()
    for block in item.find_all(["div", "p", "br", "li", "td", "tr"]):  # a space between block parts; inline markup
        block.append(" ")                                               # joins as printed ("n<sup>o</sup> 4")
    doi = doi or linkout
    # "DOI: 10.2147/ CMAR.S254365": the DOI's suffix printed after a space
    text = re.sub(r"(\b10\.\d{4,9}/)\s+(?=[\w(])", r"\1", squash(item.get_text()))
    text = re.sub(r"\[\s*\]|\(\s*\)", "", text)
    text = squash(re.sub(r"\s+([,.;)\]])", r"\1", re.sub(r"([(\[])\s+", r"\1", text)))
    text = re.sub(r"(?<=\.)[,;]+$", "", text)  # the separators of link buttons taken out after the entry
    return {"raw": text, "doi": _pick_doi(_printed_doi(text), doi)}


_LABEL = re.compile(_HEADING.pattern.replace(r"(?:references?(?: list| cited)?|", r"(?:references?(?: list| cited)?|"
                                                                                   r"reference|"), re.I)
_NOT_READ = ("script", "style", "noscript", "template", "button", "title", "option", "a")
_LABEL_TEXT = re.compile(r"^\W*(?:\d+\.?\s*)?(?:ref|bib|lit|works|r[ée]f|kayn|daftar|список|литер|літер|参考|참고)", re.I)


def _labelled_lists(soup):
    """The lists (or runs of entry paragraphs) printed right after a label that is no heading tag: a text that is
    a reference-list heading on its own (<strong>References</strong>, <div class="title">REFERENCES</div>, a
    table's "Bibliography" cell, a <summary>, <p>Referências</p>), read as _heading_list reads after a heading."""
    out = []
    for label in soup.find_all(string=_LABEL_TEXT):
        if label.parent is None or label.parent.name in _NOT_READ or type(label).__name__ != "NavigableString":
            continue
        text = squash(str(label))
        if not _LABEL.match(text):
            continue
        element = label.parent
        while element.parent is not None and element.parent.name not in ("body", "html", "[document]") and \
                squash(element.parent.get_text(" ")) == squash(element.get_text(" ")):
            element = element.parent
        if squash(element.get_text(" ")) != text or element.find_parent(["nav", "header", "footer"]) is not None:
            continue
        found = _heading_list(element)
        # a label over one paragraph or one item (a "References" link box, a citation line) introduces no list
        size = len(found) if isinstance(found, _Run) else len(found.find_all("li", recursive=False)) if found else 0
        # (a label is weaker evidence than a heading: a run under one must be longer, unit test test_acg_papers)
        if found is not None and size >= (_MIN_LABELLED_RUN if isinstance(found, _Run) else _MIN_ENTRIES) and \
                found not in out:
            out.append(found)
    return out


def headed_reference_list(soup):
    """{} or {"references": [...], "references_complete": bool} for the one list printed
    under a reference-list heading."""
    found, counts = [], []
    for heading in soup.find_all(_HEADING_TAGS):
        text = squash(heading.get_text(" "))
        if not text or not _HEADING.match(text):
            continue
        if (lst := _heading_list(heading)) is not None and lst not in found:
            found.append(lst)
            # "References (25)", "64 References": the number of entries the site has ("2. References" numbers the
            # section)
            count = re.search(r"\((\d+)\)", text) or re.match(r"^(\d+)\s", text)
            counts.append(int(count.group(1)) if count else None)
    if not found:
        found, counts = _labelled_lists(soup), [None]
        counts = counts * len(found)
    # a printed list wins over runs of paragraphs (a "References" link block in a menu reads as a run too)
    lists = [(f, c) for f, c in zip(found, counts) if not isinstance(f, _Run)]
    if lists:
        found, counts = [f for f, _ in lists], [c for _, c in lists]
    # the same list printed twice (a tab pane and the article body): one list
    unique = {}
    for f, c in zip(found, counts):
        unique.setdefault(_list_key(f), (f, c))
    found, counts = [f for f, _ in unique.values()], [c for _, c in unique.values()]
    if len(found) != 1:  # none, or several lists that each say they are the references
        return {}
    lst = found[0]
    run = isinstance(lst, _Run)
    items = list(lst) if run else [_without_link_lists(item) for item in lst.find_all("li", recursive=False)]
    if len(items) < (_MIN_RUN if run else _MIN_ENTRIES) or any(item.find(["ol", "ul", "table"]) for item in items):
        return {}
    # paragraphs after a heading are prose unless nearly every one is dated like a reference
    if run and sum(bool(_DATED.search(squash(item.get_text()))) for item in items) < 0.9 * len(items):
        return {}
    refs, odd = [], 0
    for item in items:
        entry = _entry(item)
        words = entry["raw"].split()
        if len(words) < 4 or not _YEAR_OR_NUMBER.search(entry["raw"]):
            # an entry with no year or number ("Minutes of Meetings of the House ...") among many that have one
            if len(words) < 3:
                return {}
            odd += 1
        refs.append(entry)
    if odd and (len(refs) < 10 or odd > len(refs) // 10):
        return {}
    # paragraphs that each hold several line-broken entries: the entries can't be told apart
    if run and any(br.find_next(string=re.compile(r"\w")) in item.find_all(string=True)
                   for item in items for br in item.find_all("br")):
        return {}
    # numbers the author typed into each entry ("1. ", "[2] "): not the entry's text; numbers that don't run 1..n
    # are a list with a hole
    texts, numbered = _without_list_numbers([ref["raw"] for ref in refs])
    # ... and a DOI broken at a dot ("10.4212/cjhp. v75i1.3252") can't be read whole
    numbered = numbered and not any(re.search(r"\b10\.\d{4,9}/\S+\.\s+[a-z]+\d+[\w.]*", text) for text in texts)
    for ref, text in zip(refs, texts):
        ref["raw"] = text
    # "References (25)" over the first ten (ScienceDirect's preview): the count says how many there are
    count = counts[0]
    # another list straight after this one, under the same heading: the list goes on there, or it's a second list
    following = (items[-1] if run else lst).find_next_sibling()
    whole = numbered and (following is None or following.name not in ("ol", "ul")) and count in (None, len(refs))
    # ... or the numbering goes on in the paragraphs after it ("10. Liu L, ..." after nine items)
    if following is not None and re.match(r"^\[?%d\b" % (len(refs) + 1), squash(following.get_text(" "))):
        whole = False
    # a list nested in a collapsed / "show more" widget may hold only the first entries
    if any(_MORE.search(squash(sibling.get_text(" ") if hasattr(sibling, "get_text") else str(sibling)))
           for sibling in (items[-1] if run else lst).next_siblings):
        whole = False
    for i, ref in enumerate(refs, 1):
        ref["position"] = i
    return {"references": [{"raw": r["raw"], "doi": r["doi"]} for r in refs], "references_complete": whole}
