"""Back matter a platform's template prints the same way on every journal it hosts (oxjob #2239 round 6): reference
lists, acknowledgments and funding statements, for parse.py to fill where the winning parser returned none (#2215's
contract: each key from the parser that won the page, else from here, else nothing).

Every reader takes the page's soup before the parsers run (some parsers change it) and returns only the keys it
found: {"references": [...], "references_complete": bool, "acknowledgments": str, "funding_statement": str}.
"""
import copy
import re
import unicodedata
from itertools import islice
from urllib.parse import unquote, unquote_plus

from bs4 import Comment

from parseland_lib.publisher.parsers.utils import raw_has, squash

_DOI = re.compile(r"(?:\b|(?<=[dD][oO][iI]))(10\.\d{4,9}/\S+)")
# Where a DOI read from a text or a link stops (#2239): markup printed into the text ("...115117</li"), an encoded line
# break before the next link ("...06.005%0Ahttps://..."), a quote. Not a bare "<": old SICI DOIs carry "<0061:APG>".
# ... or a link's query ("...3760-0&casa_token=...", "...b17601&type=googlepdf", "...47733?scroll=top", #2239 round 8;
# not "&4_10": "10.1207/s15327752jpa5503&4_10" is a DOI).
_DOI_STOP = re.compile(r"</?[A-Za-z]|&lt;|%0[aAdD]|%09|[\"“”]|(?:&(?:amp;)?|\?)[A-Za-z_]\w*=")
# A SICI DOI printed with its brackets escaped twice, so the text reads "&lt;0544:RSFATT&gt;" (AMS, IntechOpen
# citation tags): the brackets belong to the DOI ("10.1175/1520-0450(1965)004<0544:RSFATT>2.0.CO;2") (#2239 round 8).
_SICI_ESCAPED = re.compile(r"&lt;(\d+:[\w:.-]*)&gt;")
_ENCODED_SPACE_END = re.compile(r"(?:%20)+$")
# a page of the cited work, not part of its DOI: ".../10.1111/j.x/abs/", ".../10.1515/9783110311075-026/html",
# "...3_17#Sec4" (a "#" alone ends SICI DOIs)
_DOI_PAGE = re.compile(r"/(?:full|abstract|abs|pdf|epdf|html)/?$|#[A-Za-z][\w.-]*$")
_GLUED_NAME = re.compile(r"(?<=\d)[A-Z][a-zà-ÿ]{2,}$")  # "...2012.11001Brini": the next reference, printed without a space
_CLOSERS = {")": "(", "]": "[", ">": "<"}


def _clean_doi(value, printed=False):
    """The first DOI in a text or link, without what a printed reference wraps it in ("<...doi/10.x/y/full>."), or
    None when what is left is a DOI cut short ("10.6008/cbpc2179-"). `printed`: the value is running text, where the
    next reference's first name can be glued to the DOI's end."""
    if not (m := _DOI.search(value or "")):
        return None
    found = _SICI_ESCAPED.sub(r"<\1>", _ENCODED_SPACE_END.sub("", m.group(1)))
    if "%20" in found:
        return None  # "...um041v10i1p1%20-%2013": a DOI typed with spaces, and half of one is no DOI
    doi = _DOI_STOP.split(found, maxsplit=1)[0]
    if "%" in doi:
        doi = unquote(doi)  # a link printed as text: "10.1023/A%3A1009456825063"
    if doi.count("(") > doi.count(")"):
        doi = doi[:doi.rfind("(")]  # a note printed against the link: "...2020.1791506(open in a new window)"
    while doi and (doi[-1] in ".,;\"'" or (doi[-1] in _CLOSERS and doi.count(doi[-1]) > doi.count(_CLOSERS[doi[-1]]))):
        doi = doi[:-1]  # a closing bracket only when the DOI doesn't open it: "10.1061/(asce)0733-9429(1988)114:8(877)"
    doi = _DOI_PAGE.sub("", doi)
    if printed:
        doi = _GLUED_NAME.sub("", doi)
    # Doubled DOI printed as "10.x/y.10.x/y" (e.g. AMS citation_reference meta tags)
    if len(doi) % 2 == 1 and doi[len(doi) // 2] == ".":
        half = doi[:len(doi) // 2]
        if half == doi[len(doi) // 2 + 1:]:
            doi = half
    return doi if "/" in doi and not doi.endswith(("/", "-", "_", "(")) else None


_DOI_REST = re.compile(r"(?=\S*\d)[A-Za-z0-9][\w.\-/()]*")  # "907601.", "2014.906716.", "devigilancia.2023.2"
_DOI_SEP_CONT = re.compile(r"^[-/](?=\S*\d)[A-Za-z0-9][\w.\-/()]*[.,;]?$")  # "/201823906007", "-018-0180-2"
_YEAR_ONLY = re.compile(r"(?:1[5-9]|20)\d{2}[a-z]?[.,;]?")


def _printed_doi(text):
    """The DOI a reference prints in its text, or None when the print breaks it in two ("doi.org/10.1080/13604813.
    2014.906716.", "doi:10.1177/1049909120 907601."): the rest can't be told from a following word, and half a DOI
    is another work's or nobody's (#2239). A DOI closed by a comma, or followed by the year, is whole
    (Copernicus: "https://doi.org/10.1002/qj.2297, 2014.")."""
    matches = list(_DOI.finditer(text or ""))
    if not matches:
        return None
    m = matches[0]
    raw_cand = m.group(1)
    rest = text[m.end():].strip()
    # A SICI DOI broken by a stray space inside its angle brackets ("...<1105: AID-SMJ133>3.0.CO;2-E")
    if rest and raw_cand.count("<") > raw_cand.count(">"):
        next_tok = rest.split(None, 1)[0]
        if ">" in next_tok:
            raw_cand = raw_cand + next_tok
            rest = rest[len(next_tok):].strip()
    # A DOI broken by a stray space before a path/hyphen continuation at the end ("10.1051/matecconf /201823906007",
    # "10.1007/s12541 -018-0180-2")
    if rest and not raw_cand.endswith((",", ";")) and _DOI_SEP_CONT.fullmatch(rest):
        raw_cand = raw_cand + rest
        rest = ""
    if rest and not raw_cand.endswith((",", ";")) and _DOI_REST.fullmatch(rest) and not _YEAR_ONLY.fullmatch(rest):
        return None  # one more piece and nothing after it
    if rest and raw_cand.endswith("."):
        next_tok = rest.split(None, 1)[0]
        if _DOI_REST.fullmatch(next_tok) and not _YEAR_ONLY.fullmatch(next_tok):
            return None  # split DOI before trailing text ("doi: 10.4212/cjhp. v75i1.3252. Erratum in: ...")
    doi = _clean_doi(raw_cand, printed=True)
    # If the reference prints a truncated DOI first and then repeats the fuller DOI ("doi:10.1093/molbev/msw. DOI:
    # https://doi.org/10.1093/molbev/msw054"), prefer the fuller extension (never across an Erratum/Corrigendum).
    if doi and len(matches) > 1:
        for m2 in matches[1:]:
            if re.search(r"errat|corrig", text[m.end():m2.start()], re.I):
                continue
            d2 = _clean_doi(m2.group(1), printed=True)
            if d2 and len(d2) > len(doi) and d2.lower().startswith(doi.lower()):
                doi = d2
    return doi


def _pick_doi(*candidates):
    """The first DOI the entry gives, in the order passed: the ones on its links before the one it prints (#2239).
    The print is the weaker reading: pages glue the next label to it ("...008706pmid", "...1804.(2023)"), drop a
    SICI's "<", or print an erratum's DOI after the entry's own. But a DOI that goes on from the chosen one with a
    hyphen, or by one last digit, is the same DOI uncut: Springer's button data stops at a bracketed DOI's hyphen
    ("10.1061/(asce)0733"), and a link can end a digit early (<a href=".../1501741080246970">...</a>0.). Letters
    after it are the page's ("...915692Fg.")."""
    doi = next((c for c in candidates if c), None)
    for other in candidates:
        if doi and other and other.lower().startswith(doi.lower()) and _UNCUT_REST.match(other[len(doi):]):
            doi = other
        # a "?" where the other reading has a character: a hyphen the page's data lost ("10.1111/1477?8947.12496" in
        # Wiley's hidden data-doi, "1477-8947" in the printed link) (#2239 round 8)
        elif doi and other and "?" in doi and len(other) == len(doi) and "?" not in other and all(
                x == y or x == "?" for x, y in zip(doi.lower(), other.lower())):
            doi = other
    return doi


_UNCUT_REST = re.compile(r"[-/]|(?:\.\d+|\d|\(\d+\))$")


def _paragraphs(block):
    """A section body's text, one line per paragraph (or the whole block when it has no <p>)."""
    paragraphs = [squash(p.get_text()) for p in block.find_all("p")] or [squash(block.get_text())]
    return "\n".join(p for p in paragraphs if p) or None


_LIST_NUMBER = re.compile(r"^[\[(]?(\d+)([a-z])?[.)\]]?$")  # "1", "1.", "[1]", "(1)", "1)", "3a."


def _numbering_whole(labels):
    """False when the entries carry list numbers that don't run 1..n (endnote lists print only the notes that cite
    something: "2.", "3.", "8." ...). Allows lettered sub-items ("3.", "3a.", "3b.", "4.") when the base numbers run
    consecutively from 1 with no gap. Labels that aren't list numbers ("p70_1)") or none at all say nothing."""
    parsed = [(int(m.group(1)), m.group(2) or "") if (m := _LIST_NUMBER.match((c or "").strip())) else None
              for c in labels]
    if all(p is None for p in parsed):
        return True
    if any(p is None for p in parsed):
        return False
    prev_n, prev_sub = 0, ""
    for n, sub in parsed:
        if n == prev_n + 1 and sub in ("", "a"):
            prev_n, prev_sub = n, sub
        elif n == prev_n and sub and (not prev_sub or ord(sub) == ord(prev_sub) + 1):
            prev_sub = sub
        else:
            return False
    return True


_ACK_HEADING = re.compile(
    r"^(?:acknowledge?ments?|agradecimentos?|agradecimientos?|remerciements?|감사의\s*글)$", re.I
)
_FUNDING_HEADING = re.compile(
    r"^(?:funding(?: information| sources?| statement|/support| and support)?|"
    r"support or funding information|disclosure of funding support|"
    r"(?:statement of )?financial support(?: and sponsorship)?|financial disclosures?|grant support|"
    r"sources? of (?:funding|support)|role of (?:the )?funding sources?|"
    r"financiamento|financiaci[oó]n|financiamiento|agencias de apoyo|"
    r"destekleyen kurum|f[öo]rderung)$",
    re.I,
)  # #2630: LWW's "Financial support and sponsorship", JAMA's "Funding/Support"


def _key_for(title):
    """The back-matter key a section title names: "Acknowledgements" -> acknowledgments, "Funding" -> funding_statement."""
    title = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", squash(title)).rstrip(":.")
    return "acknowledgments" if _ACK_HEADING.match(title) else (
        "funding_statement" if _FUNDING_HEADING.match(title) else None)


# Springer Nature's article template (link.springer.com, nature.com, BioMed Central, SpringerOpen): one
# <li class="c-article-references__item"> per entry, the entry's text in <p class="c-article-references__text">, its
# DOI on the "Article" button (data-doi) or as a doi.org link in the text; sections labelled by data-title.
_DOI_LINK = re.compile(r"doi\.org/10\.")


def _springer_entry_doi(item, text, raw):
    """The DOI on the entry's "Article" button, else its doi.org link's, else the one it prints as plain text. When
    the entry prints a doi.org link to another DOI than the button's, the link wins (#2239 round 8): the button is
    Springer's own match of the reference ("10.3109/07388551.2013.811636" beside a printed ".../2015.1004519", the
    cited year's), the link is the authors'. Not when the link is the button's DOI with marks lost ("...28703:tobtem>"
    for "...28<703:TOBTEM>"), or one runs on from the other (a cut button, a link with "pmid" glued on): _pick_doi
    decides those."""
    link = text.find("a", href=_DOI_LINK)
    button = item.find("a", attrs={"data-doi": True})
    on_button = _clean_doi(button["data-doi"]) if button is not None else None
    if on_button is None and (links_block := item.select_one("p.c-article-references__links")):
        on_button = _first_doi_href(links_block)
    on_link = _clean_doi(unquote(link["href"])) if link is not None else None
    if on_button and on_link and _doi_letters(on_button) != _doi_letters(on_link) \
            and not on_button.lower().startswith(on_link.lower()) and not on_link.lower().startswith(on_button.lower()):
        on_button = None
    return _pick_doi(on_button, on_link, _printed_doi(raw))


def _doi_letters(doi):
    return re.sub(r"[^a-z0-9]", "", doi.lower())


_SUB_HEADINGS = ["h3", "h4", "h5"]
_BOLD = ["b", "strong"]


def _bold_label(tag):
    """The label a paragraph prints in bold and nothing else ("<p><b>Sources of support</b></p>"), else None: older
    BMC pages head the sub-sections of "Acknowledgments" this way (#2239). A bold sentence is text, and so is a
    label with its text run in after it."""
    if not (tag.name == "p" or (tag.name == "div" and tag.get("role") == "paragraph")):
        return None
    if (bold := tag.find(_BOLD)) is None:
        return None
    label = squash(tag.get_text())
    if not label or len(label) > 60 or label.count(" ") > 5 or label[-1] in ".!?":
        return None
    return label if label == squash(bold.get_text()) else None


def _section_parts(content):
    """(the section's own text, {key: text of a sub-section headed "Funding" or "Acknowledgements"}) (#2239). BMC and
    Adis pages print "Funding", "Author contributions", "Availability of data" ... as sub-headings inside the
    "Acknowledgements" section: the section's own text ends at the first of them."""
    children = content.find_all(True, recursive=False)
    labels = [_bold_label(child) for child in children]
    if content.find(_SUB_HEADINGS) is None and not any(labels):
        return _paragraphs(content), {}
    own, parts, key = [], {}, "own"
    for child, label in zip(children, labels):
        if child.name in _SUB_HEADINGS or label:
            key = _key_for(child.get_text())  # None: a sub-section that is neither (its text is dropped)
        elif child.find(_SUB_HEADINGS) is not None:
            key = None  # a sub-heading wrapped in a block: whatever it heads is not the text read so far
        elif key and (text := _paragraphs(child)):
            (own if key == "own" else parts.setdefault(key, [])).append(text)
    return "\n".join(own) or None, {k: "\n".join(v) for k, v in parts.items()}


# BioMed Central prints its "Pre-publication history" link in the reference list's markup, after the last entry
# (#2239 round 7): a notice, not a cited work, and not an entry the list lacks.
_PREPUB_NOTICE = re.compile(r"^The pre-publication history for this paper can be accessed here", re.I)


def springer_nature_back_matter(soup, lp_content=None):
    found = {}
    items, refs = [], []
    for item in soup.select("li.c-article-references__item"):
        text = item.select_one("p.c-article-references__text")
        raw = squash(text.get_text()) if text else ""
        if _PREPUB_NOTICE.match(raw):
            continue
        items.append(item)
        if not raw:
            continue
        refs.append({"raw": raw, "doi": _springer_entry_doi(item, text, raw)})
    if refs:
        found["references"] = refs
        # Every entry kept and, where the list numbers its entries, numbered 1..n: endnote lists ("Notes",
        # "Literatur") print only the notes that cite something, numbered with gaps.
        counters = [item.get("data-counter") for item in items]
        found["references_complete"] = len(refs) == len(items) and _numbering_whole(counters)
        found["references_structured"] = True
        # The text cites "[53]" and the list ends at 52: entries are missing from the page's list (#2239).
        if lp_content is not None and all(_LIST_NUMBER.match((c or "").strip()) for c in counters) \
                and raw_has(lp_content, f"[{len(items) + 1}]"):
            found["references_complete"] = False
    for section in soup.select("section[data-title]"):
        title = squash(section["data-title"])
        key = _key_for(title)
        content = section.select_one("div.c-article-section__content")
        if content is None:
            continue
        if key is None:
            if title.lower() == "additional information":
                _, parts = _section_parts(content)
                for part_key, text in parts.items():
                    if text and part_key not in found:
                        found[part_key] = text
            continue
        own, parts = _section_parts(content)
        for part_key, text in [(key, own), *parts.items()]:
            if text and part_key not in found:
                found[part_key] = text
    if "funding_statement" not in found:
        for sep in soup.select("div.c-article-section__content--separator"):
            if sep.find_parent("section", attrs={"data-title": True}) is not None:
                continue
            txt = _paragraphs(sep)
            if txt and re.match(
                r"^This\s+(?:research|work|study|project)\s+(?:has\s+been|was)\s+(?:partially\s+|partly\s+)?(?:funded|supported)\s+by\b",
                txt,
                re.I,
            ):
                found["funding_statement"] = txt
                break
    return found


# Atypon Literatum (Wiley, Taylor & Francis, SAGE, Cell Press, ASM, World Scientific, ACM ...): one entry per element.
_LITERATUM_ENTRIES = (  # (raw marker checked first, so a page without the shape skips its whole-page search; selector)
    ("references-Section", "[id^=references-Section] ul.references > li"),  # Taylor & Francis: <li id="CIT0001">
    ("article-section__references", "section.article-section__references li[data-bib-id]"),  # Wiley
    ("citation-content", "section#references div.citation, #bibliography div.citation"),  # core template
    ("refnumber", "table.references tr[id^=bibr]"),  # SAGE's older template: <tr id="bibr1-..."><td class="refnumber">
    ("NLM_citation", "#references div.NLM_citation.references__item, .article_content-left div.NLM_citation.references__item"),  # ACS Literatum (skips rightTab duplicates)
    ("references__item", "li.references__item"),  # Literatum rlist references (World Scientific, ACM, SIAM, ...)
)
# link buttons, labels and placeholders printed inside an entry: not its text
_LITERATUM_NOT_TEXT = (".xlinks-container, .googleScholar-container, .refLink-block, ul.getFTR, .external-links, "
                       ".extra-links, .citation-links, .label, .bullet, .ref-google, .ref-xLink, .ref-SFXLink, "
                       "td.refnumber, .references__footer, .references__suffix, .references__counter, "
                       "span.off-screen, span.sr-only")
_BLOCKS = ["div", "p", "br", "td", "li", "tr"]
_LINKOUT_KEY = re.compile(r"[?&]key=(10\.\d{4,9}/[^&\s]+)")
_REF_DOI_PARAM = re.compile(r"[?&](?:refDoi|doiOfLink)=(10\.\d{4,9}/[^&\s]+)")
_LOCAL_DOI_HREF = re.compile(r"^(?:https?://(?:www\.)?tandfonline\.com)?/doi/(?:abs/|full/)?(10\.\d{4,9}/\S+)", re.I)
_REF_LINK_LABELS = frozenset({
    "link", "crossref", "google scholar", "web of science", "ads", "isi", "pubmed", "medline", "cas", "scopus",
})


def _entry_doi(entry, text):
    """The cited work's DOI: the one the entry's links carry, else the one it prints."""
    linked = _linked_doi(entry)
    fallback = _fallback_linkout_doi(entry)
    if linked and "?" in linked:  # a hyphen Wiley's hidden data-doi lost: the entry's doi.org link has it (#2239 round 8)
        link = entry.find("a", href=_DOI_LINK)
        return _pick_doi(linked, _clean_doi(unquote(link["href"])) if link is not None else None, _printed_doi(text), fallback)
    return _pick_doi(linked, _printed_doi(text), fallback)


def _linked_doi(entry):
    """The cited work's DOI from the entry's own DOI data (explicit pub-id, data-doi, Wiley's hidden DOI span,
    T&F's getFTR target), a link parameter naming it (refDoi=, doiOfLink=, a Crossref linkout's key=), a same-site
    /doi/10.xxxx link, or a doi.org link.
    Never a link's bare doi= parameter: linkouts and Google Scholar wrappers put the CITING article's DOI there."""
    for tag in entry.select('pub-id[pub-id-type="doi"], span.references__pub-id'):
        for cls in (tag.get("class") or []):
            if cls.startswith("10.") and not cls.startswith("10.5555/"):
                if doi := _clean_doi(cls):
                    return doi
        if doi := _clean_doi(tag.get_text()):
            if not doi.startswith("10.5555/"):
                return doi
    for tag in entry.select("[data-doi], span.data-doi, ul.getFTR[data-target]"):
        if doi := _clean_doi(tag.get("data-doi") or tag.get("data-target") or tag.get_text()):
            return doi
    for link in entry.find_all("a", href=True):
        href = unquote(link["href"])
        if match := _REF_DOI_PARAM.search(href):
            return match.group(1).rstrip(".,;")
        if match := _LOCAL_DOI_HREF.match(href):
            if (doi := _clean_doi(match.group(1))) and not doi.startswith("10.5555/"):
                return doi
        if "linkout" in href.lower():
            if "dbid=16" in href and (match := _LINKOUT_KEY.search(href)):  # dbid=16: the Crossref button
                key_doi = match.group(1).rstrip(".,;")
                if not key_doi.startswith("10.5555/"):
                    return key_doi
        elif ("doi.org/10." in href or "doi.org/doi:10." in href.lower()) and "scholar" not in href:
            return _clean_doi(href)
    return None


_GS_EMBEDDED_DOI = re.compile(r"10\.\d{4,9}/[^\s&]+")


def _fallback_linkout_doi(entry):
    """Secondary Crossref/publisher linkout keys (e.g. SAGE dbid=4, dbid=20) or Elsevier/Cell Press Google Scholar
    query links carrying the cited DOI, used only when the entry neither links nor prints a DOI itself."""
    for link in entry.find_all("a", href=True):
        href = unquote(link["href"])
        if "linkout" in href.lower() and ("dbid=4" in href or "dbid=20" in href):
            if match := _LINKOUT_KEY.search(href):
                key_doi = match.group(1).rstrip(".,;")
                if not key_doi.startswith("10.5555/"):
                    return key_doi
    if gs := entry.select_one("div.core-xlink-google-scholar a[href]"):
        raw_href = gs["href"]
        if "scholar?q=" in raw_href:
            href = unquote_plus(raw_href)
            if match := _GS_EMBEDDED_DOI.search(href):
                cand = re.sub(r"Epub$", "", match.group(0))
                doi = _clean_doi(cand)
                if doi and not doi.startswith("10.5555/"):
                    # Elsevier GS queries occasionally concatenate the article ID twice (e.g. 10.1177/X+X).
                    prefix, _, suffix = doi.partition("/")
                    if len(suffix) >= 12 and len(suffix) % 2 == 0 and suffix[:len(suffix) // 2] == suffix[len(suffix) // 2:]:
                        doi = f"{prefix}/{suffix[:len(suffix) // 2]}"
                    return doi
    return None


def _entry_text(entry):
    entry = copy.copy(entry)  # the parsers still read this soup
    for tag in entry.select(_LITERATUM_NOT_TEXT):
        tag.decompose()
    removed_links = False
    for a in list(entry.find_all("a", href=True)):
        href = a["href"].lower()
        t = squash(a.get_text()).lower()
        if "linkout" in href or "scholar.google" in href or (
            t in _REF_LINK_LABELS and ("/doi/" in href or "scholar" in href)
        ):
            a.decompose()
            removed_links = True
    for uri in entry.select("a.references__uri"):
        uri.append(" ")
    for block in entry.find_all(_BLOCKS):  # a space between block parts (the core template: author, title, journal
        block.insert_before(" ")          # in separate <div>s); inline markup joins as printed ("79-94", "(2016)")
        block.append(" ")
    text = squash(entry.get_text())
    text = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", text))
    if removed_links:
        text = re.sub(r"(?:,\s*)+$", "", text).strip()
    return text


def plain_citation_tags(soup):
    """citation_reference tags that hold each reference's printed text (Elsevier-hosted Literatum journals), not
    Highwire's key=value form ("citation_title=...; citation_author=..."): one entry per tag, in page order."""
    texts = [squash(m.get("content")) for m in soup.find_all("meta", attrs={"name": "citation_reference"})]
    if not texts or any(not t or "citation_" in t for t in texts):
        return {}
    texts, numbered = _without_list_numbers(texts)
    refs = [{"raw": t, "doi": _printed_doi(t)} for t in texts]
    # One or two tags show no numbering to prove the list whole; on a page that prints its list on another page (EDP
    # Sciences' "References" tab, /ref/...) they are no proof either (10.1051/epjconf/201715308011: 2 tags) (#2239).
    if len(texts) < 3 and _references_on_another_page(soup):
        numbered = False
    return {"references": refs, "references_complete": numbered and not _has_broken_entry(texts)}


_HIGHWIRE_KV_KEY = re.compile(r"\bcitation_[a-z_]+=")
_HIGHWIRE_DOI = re.compile(r"\bcitation_doi\s*=\s*(10\.\d{4,9}/(?:[^\s;]|;\d-[0-9A-Za-z])+)", re.I)
_HIGHWIRE_TITLE = re.compile(r"\bcitation_title\s*=\s*([^;]+)", re.I)
_HIGHWIRE_AUTHOR = re.compile(r"\bcitation_author\s*=\s*([^;]+)", re.I)
_HIGHWIRE_BROKEN = re.compile(r"\bcitation_title\s*=\s*et\s+al\b|\bcitation_year\s*=\s*\d{8}\b", re.I)


def _has_collapsed_compound_refs(texts):
    """True when >= 40% of Highwire citation_reference tags repeat the same citation_author within
    a single tag — indicating compound multi-work footnotes (e.g. 1a, 1b, 1c) whose authors were
    merged into one meta tag while dropping secondary works' titles, journals and DOIs."""
    if len(texts) < 4:
        return False
    n_dup = 0
    for t in texts:
        auths = [squash(a).lower() for a in _HIGHWIRE_AUTHOR.findall(t) if squash(a)]
        if len(auths) != len(set(auths)):
            n_dup += 1
    return n_dup / len(texts) >= 0.40


def _has_separate_ref_subpage(soup):
    """True when a page links to a dedicated /ref/ subpage for its references (e.g. EDP Sciences)."""
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip().lower()
        if "/ref/" in href and (
            squash(a.get_text()).lower() == "references" or squash(a.get("title")).lower() == "references"
        ):
            return True
    return False


def highwire_citation_tags(soup, lp_content=b""):
    """Highwire key=value citation_reference meta tags ("citation_title=...; citation_author=...;")
    as a fallback when no visible reference list is present on the page (Silverchair ACS/RSC/OUP/Emerald/JAMA,
    RSC, BMJ, Project MUSE, Thieme, etc.).
    - Skips IOPscience (whose visible references load via spinner and whose meta tags are frequently partial).
    - Requires >= 80% of non-empty citation_reference tags to carry Highwire key=value syntax (leaving mixed
      plain+highwire pages untouched).
    - Deduplicates exact identical citation_reference tags while preserving order.
    - Rejects a single self-citation tag whose citation_title matches the page's own citation_title."""
    if (
        raw_has(lp_content, "iopscience.iop.org")
        or raw_has(lp_content, "article-references__title")
        or raw_has(lp_content, "component-content-references")
    ):
        return {}
    raw_texts = [squash(m.get("content")) for m in soup.find_all("meta", attrs={"name": "citation_reference"})]
    raw_texts = [t for t in raw_texts if t]
    if not raw_texts:
        return {}
    n_hw = sum(1 for t in raw_texts if _HIGHWIRE_KV_KEY.search(t))
    if n_hw == 0 or (n_hw == 1 and 2 <= len(raw_texts) <= 3):
        return {}
    texts = list(dict.fromkeys(raw_texts))
    if len(texts) == 1:
        page_title_meta = soup.find("meta", attrs={"name": "citation_title"})
        page_title = squash(page_title_meta.get("content") or "") if page_title_meta else ""
        mt = _HIGHWIRE_TITLE.search(texts[0])
        if page_title and mt and squash(mt.group(1)).lower() == page_title.lower():
            return {}
    refs = []
    for t in texts:
        m = _HIGHWIRE_DOI.search(t)
        doi = _clean_doi(m.group(1), printed=True) if m else _printed_doi(t)
        refs.append({"raw": t, "doi": doi})
    broken = (
        _has_broken_entry(texts)
        or any(_HIGHWIRE_BROKEN.search(t) for t in texts)
        or _has_collapsed_compound_refs(texts)
    )
    if len(texts) == 1 and (
        raw_has(lp_content, "extract-view") or raw_has(lp_content, "article-extract")
        or soup.select_one('[class*="extract"]') is not None
    ):
        broken = True
    if _has_separate_ref_subpage(soup):
        broken = True
    return {"references": refs, "references_complete": not broken, "references_structured": True}


def _references_on_another_page(soup):
    """True when a link named "References" leads to another page, not to a section of this one."""
    for a in soup.find_all("a", href=True):
        href = a["href"].strip().lower()
        if href and not href.startswith(("#", "javascript")) and (
                squash(a.get_text()).lower() == "references" or squash(a.get("title")).lower() == "references"):
            return True
    return False


_PART_END = "␞"  # stands for a link block while a compound entry's text is read
_SUB_LABEL = re.compile(r"^[a-z]\)\s*")
_NEXT_SUB_LABEL = re.compile(r"\s[b-z]\)\s")


def _compound_entries(entry):
    """Wiley's chemistry and physics journals print several references under one number, lettered ("1 a) A. Kojima
    ...; b) A. K. Jena ..."), each followed by its own link block with its DOI: one entry per reference, in order
    (#2239). None when the entry is one reference, or an unlettered run of citations ("O. Kratky, Naturwiss. 42, 237
    (1955); Angew. Chem. 72, 467 (1960)": the later ones name no author, and stay one entry)."""
    if len(entry.select("div.extra-links")) < 2:
        return None
    entry, dois = copy.copy(entry), []  # a copy: the parsers still read this soup
    for block in entry.select("div.extra-links"):
        dois.append(_linked_doi(block))
        block.replace_with(_PART_END)
    texts = [squash(t) for t in _entry_text(entry).split(_PART_END)]
    if not _SUB_LABEL.match(texts[0]):
        return None
    parts = [{"raw": _SUB_LABEL.sub("", t), "doi": _pick_doi(doi, _printed_doi(t))} for t, doi in zip(texts, dois) if t]
    if texts[-1]:  # a last reference with no link block
        parts.append({"raw": _SUB_LABEL.sub("", texts[-1]), "doi": _printed_doi(texts[-1])})
    return parts


def literatum_back_matter(soup, lp_content):
    for marker, selector in _LITERATUM_ENTRIES:
        if raw_has(lp_content, marker) and (entries := soup.select(selector)):
            break
    else:
        return plain_citation_tags(soup) if raw_has(lp_content, "citation_reference") else {}
    refs, labels, whole = [], [], True
    for entry in entries:
        label = entry.select_one(".label, .bullet, .references__counter")
        labels.append(label.get_text(strip=True) if label else None)
        parts = _compound_entries(entry) if marker == "article-section__references" else None
        if parts is None:
            parts = [{"raw": raw, "doi": _entry_doi(entry, raw)}] if (raw := _entry_text(entry)) else []
        # an entry with no text, or a lettered one that still holds a second reference ("a) ...; b) ..." with no link
        # block to split it at): not a list of one entry per reference
        lettered = len(parts) > 1 or bool(parts and _SUB_LABEL.match(parts[0]["raw"]))
        whole = whole and bool(parts) and not (lettered and any(_NEXT_SUB_LABEL.search(p["raw"]) for p in parts))
        refs += parts
    if not refs:
        return {}
    # whole when every entry has text and, where the list numbers its entries, they run 1..n
    return {"references": refs, "references_complete": whole and _numbering_whole(labels),
            "references_structured": True}


# Open Journal Systems: the article page's "References" item prints the journal's reference text one entry per <p>,
# <li> or line break, and the same entries go to citation_reference tags (plain text).
_LINE_BREAK = "\u2028"  # a <br> in the references text, before splitting it into entries
_YEAR = re.compile(r"\b(1[5-9]|20)\d{2}\b|\b[nN]\.\s?d\.")


_TYPED_NUMBER = re.compile(r"^[\[(（【]?(\d{1,3})[.)\]）】【．][\s.–-]*(?=\S)")  # a number the author typed: "12. ", "[12] ",
# "12) ", "15.-Tavares", "15）..."
_URL_END = re.compile(r"(?:https?:|www\.|doi)\S*$|\S*[/@]\S*$", re.I)
_LETTER = re.compile(r"[^\W\d_]")


def _without_list_numbers(texts):
    """(the entries without the numbers their author typed, False when the numbering shows a break) (#2239).
    The contract's entry is the reference without its number. In a list typed "1. ... 36. ...", an entry with no
    number is the rest of the entry before it, and numbers that don't run 1..n are a list with a hole."""
    numbers = [m.group(1) if (m := _TYPED_NUMBER.match(t)) else None for t in texts]
    if sum(n is not None for n in numbers) < 0.8 * len(texts) or len(texts) < 3:
        return texts, True  # not a numbered list (a few entries that open with a year or a count)
    if None in numbers or not _numbering_whole(numbers):
        return texts, False
    return [_TYPED_NUMBER.sub("", t, count=1) for t in texts], True


def _sort_letter(text):
    """The letter a list sorts the entry by, without its mark: "Şişko" sorts with "S", before "Tabachnick"."""
    letter = _LETTER.search(text)
    return unicodedata.normalize("NFKD", letter.group(0))[0].casefold() if letter else ""


def _has_broken_entry(texts):
    """True when a list its author typed as plain text, in alphabetical order, shows an entry broken in two by a
    line break (#2239): the first half stops on a bare word, or on a comma, and the second half falls out of the
    order, against the first half ("Safitri, D. (2015) ... in Nbc News Online Mass" / "Media of Michael Brown's Case
    ..." / "Memon, N. ...") or against the entry after it ("Genette, Gerard. ... Traducido por Luciano Padilla
    López," / "México: Fondo de Cultura Económica, 2004." / "Landsberg, Alison. ...").
    A list in citation order gives no such sign (its numbers do: _without_list_numbers)."""
    if len(texts) < 7:
        return False  # too few lines to show an order
    first = [_sort_letter(t) for t in texts]
    if sum(b < a for a, b in zip(first, first[1:])) > max(1, 0.15 * (len(texts) - 1)):
        return False  # not an alphabetical list
    for i, text in enumerate(texts[:-1]):
        # an entry closed with a full stop, a bracket or its link is whole: a line out of order after it is mis-sorted
        open_ended = text[-1] == "," or (text[-1].isalpha() and not _URL_END.search(text))
        # the line after an open one sorts before it, or before the next entry while the open one doesn't
        if open_ended and (first[i + 1] < first[i] or (i + 2 < len(texts) and first[i] <= first[i + 2] < first[i + 1])):
            return True
    return False


def _lines(value):
    items = value.find_all("li") or value.find_all("p")
    if items:
        return [squash(item.get_text()) for item in items]
    value = copy.copy(value)
    for br in value.find_all("br"):
        br.replace_with(_LINE_BREAK)
    return [squash(line) for line in value.get_text().split(_LINE_BREAK)]


_MERGED_AUTHOR_YEAR = re.compile(
    r"\b(?:1[5-9]|20)\d{2}\b.{20,}?\.\s+[A-ZÀ-ÖØ-Þ][a-zà-ÿ'-]+,\s+(?:[A-Z]\.\s*){1,3}"
    r"(?:,\s*[A-ZÀ-ÖØ-Þ][a-zà-ÿ'-]+,\s+(?:[A-Z]\.\s*){1,3})*"
    r"(?:[,&]\s*(?:and\s+|&\s+)?[A-ZÀ-ÖØ-Þ][a-zà-ÿ'-]+,\s+(?:[A-Z]\.\s*){1,3})*"
    r"\s*\((?:1[5-9]|20)\d{2}[a-z]?\)"
)
_MID_TITLE_END = re.compile(r"\b(?:1[5-9]|20)\d{2}\)?\s+[^.,:;]*[A-Za-z]$")


def _has_mid_title_break(texts):
    """True when an entry ends mid-title after its year (no period/colon/semicolon) and the next entry has no year."""
    for i in range(len(texts) - 1):
        if _MID_TITLE_END.search(texts[i]) and not _YEAR.search(texts[i + 1]):
            return True
    return False


def _lines_with_dois(value):
    items = value.find_all("li") or value.find_all("p") or value.find_all("div", class_="references", recursive=False)
    if items:
        non_empty = [item for item in items if squash(item.get_text())]
        if len(non_empty) == 1 and non_empty[0].find("br") is not None:
            blk = copy.copy(non_empty[0])
            for br in blk.find_all("br"):
                br.replace_with(_LINE_BREAK)
            return [(squash(line), None) for line in blk.get_text().split(_LINE_BREAK) if squash(line)]
        out = []
        for item in non_empty:
            txt = squash(item.get_text())
            out.append((txt, _first_doi_href(item)))
        return out
    return [(line, None) for line in _lines(value) if line]


_OJS_REF_HEADING = re.compile(
    r"^(?:references|refer[êe]ncias|bibliograf[íi]a|bibliographie|literatur|literature\s+cited|kaynak[çc]a|"
    r"daftar\s+pustaka|список\s+литературы)\s*:?$",
    re.I,
)


def ojs_back_matter(soup):
    """For an Open Journal Systems page (parse.py checks with is_ojs_page)."""
    used_fallback_sel = False
    value = soup.select_one(
        "section.item.references .value, section.item#references .value, "
        "div.item.references .value, div.article-references-content.value"
    )
    if value is None and (ac := soup.find(id="articleCitations")):
        value = ac.find("div") or ac
    if value is None:
        for panel in soup.select("div.acc_panel"):
            if panel.find("div", class_="references", recursive=False):
                value = panel
                break
    if value is None:
        value = soup.select_one("div.article-references-content, div.article-details-references-value")
        used_fallback_sel = value is not None
    if value is None:
        for hdr in soup.find_all(["h2", "h3", "h4"]):
            if _OJS_REF_HEADING.match(squash(hdr.get_text(" "))):
                sib = hdr.find_next_sibling("div", class_="value")
                if sib is not None:
                    value = sib
                    used_fallback_sel = True
                    break
    pairs = _lines_with_dois(value) if value else []
    if not pairs:
        return plain_citation_tags(soup)
    lines = [t for t, _ in pairs]
    linked_dois = [d for _, d in pairs]
    lines, numbered = _without_list_numbers(lines)
    refs = []
    for line, ldoi in zip(lines, linked_dois):
        # When the entry already prints a 10.xxxx/ DOI in text, let _printed_doi decide so a broken auto-linkified
        # <a href="https://doi.org/10.x/trunc."> doesn't override _printed_doi's broken-DOI rejection.
        doi = _printed_doi(line) if _DOI.search(line) else ldoi
        refs.append({"raw": line, "doi": doi})
    # A journal whose source text broke references across lines prints fragments ("Silica from Spent Hydrafluoric
    # Acid – How"): a list where many entries carry no year is not one we can call whole.
    undated = sum(not _YEAR.search(line) for line in lines)
    merged = any(_MERGED_AUTHOR_YEAR.search(line) for line in lines)
    complete = (undated <= 0.2 * len(lines) and numbered
                and not merged and not _has_broken_entry(lines) and not _has_mid_title_break(lines))
    if used_fallback_sel and not complete:
        plain = plain_citation_tags(soup)
        if plain.get("references_complete"):
            return plain
    return {"references": refs, "references_complete": complete}


# Conflict-of-interest, competing-interest and financial-disclosure text is never acknowledgment or funding text, even
# where the page prints it inside the acknowledgments paragraph or under a Funding heading (#2239 round 8, #2215): a
# funder named in "X has received honoraria from Pfizer" did not fund the work, and funder rows built from it are wrong.
_COI_LABEL = re.compile(  # a sentence that opens with a COI section's label
    r"^(?:potential |statement of )?(?:conflicts? of interests?|competing (?:financial )?interests?|conflicting interests?|"
    r"duality of interests?|declarations? of (?:competing |conflicting |personal )?interests?)\b|"
    r"^disclosures?(?: statement| summary)?\s*:", re.I)
_DECLARES = re.compile(  # a sentence that declares interests: it opens a run (the disclosures that follow are COI too)
    r"conflicts? of interests?|competing (?:financial |non-?financial )?interests?|conflicting interests?|"
    r"duality of interests?|\bno (?:known |potential |other |financial )*conflicts?\b|"
    r"(?:financial|non-?financial|personal|commercial) (?:interests?|relationships?) (?:to (?:disclose|declare|report)|"
    r"that could|which could|with other people|in the products)|interests? to (?:disclose|declare|report)|"
    r"nothing to (?:disclose|declare)|\bno (?:relevant |other |additional )?(?:financial )?disclosures?\b|"
    r"relationships? to disclose", re.I)
_COI_WORDS = re.compile(  # ... or discloses one (a fee, a role, a stake): COI on its own, without opening a run
    _DECLARES.pattern + r"|honorari(?:a|um)|speakers?['’]? (?:bureau|fees?)|"
    r"(?:consult(?:ing|ancy|ation)|lecture|speaker|advisory(?: board)?|personal) fees|royalt(?:y|ies) from|"
    r"\bconsulted (?:to|for)\b|(?:commercial|financial) interests? in\b|\bholds? (?:a )?patents?\b|\bshareholders?\b|"
    r"(?:served|serves|serving) (?:as an? |on (?:the |an? )?)(?:paid )?(?:consultant|advis[oe]r|advisory board)|"
    r"advisory board member|member of (?:the |an? )?(?:scientific )?(?:advisory board|board of advisors)|"
    r"(?:unrelated to|outside(?: of)?) (?:this|the submitted|the present|the current) (?:work|study|manuscript|article)|"
    r"no benefits in any form have been or will be received from a commercial party",
    re.I)
# What ends a run of COI sentences, and is kept: a thank-you, the work's funding, the funders' role (a funding-role
# statement, part of the funding text: "The funders had no role in study design ..."), another section's run-in label
_THANKS = re.compile(r"\b(?:thank|thanks|grateful|gratitude|acknowledg|appreciat|indebted)", re.I)
_WORK_FUNDING = re.compile(
    r"\b(?:supported|funded|financed|sponsored) (?:in part |partly |partially |fully )?by\b|"
    r"\bfunding (?:was|is|has been) (?:provided|received|obtained)\b|\bfunders?\b.{0,40}\b(?:no|any) role\b|"
    r"\b(?:this|the|our) (?:work|study|research|project|trial|article|paper|review|manuscript)\b.{0,80}"
    r"\b(?:was|is|has been|were) (?:\w+ )?(?:supported|funded|financed)\b", re.I)
_RUN_IN = re.compile(
    r"^(?:authors?['’]?s?['’]? contributions?|contributions?|funding|financial (?:support|disclosures?)|"
    r"sources? of (?:funding|support)|data(?: and (?:materials?|code))? availability|availability of data|ethic(?:s|al)|"
    r"(?:informed |patient )?consent|acknowledge?ments?|presented|previous presentations?|role of the funders?|"
    r"disclaimer|notes?|footnotes?|additional information|orcid|abbreviations|supplementary|trial registration|"
    r"provenance)\b", re.I)
# a clause of a mixed sentence kept: the work's funding, its absence, or a thank-you
_CLAUSE_KEEP = re.compile(
    _WORK_FUNDING.pattern + r"|" + _THANKS.pattern + r"|\b(?:financial support|funding|grants?) for (?:this|the|our)\b|"
    r"\bno (?:\w+ ){0,2}(?:funding|financial support|grants?)\b|\bnot (?:been )?funded\b", re.I)
_CLAUSE_BREAK = re.compile(r";\s+(?:however,?\s+|but\s+)?|,\s+(?:and|but|while|whereas)\s+|"
                           r",?\s+(?:and|but)\s+(?=(?:the authors?|we|they|he|she|all|none|no|disclose|declare)\b)", re.I)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[\"“(\[]?[A-Z])")
_NOT_AN_END = re.compile(  # "Dr. Ma", "T.R. reports", "et al. 2019", "Co. Ltd."
    r"(?:\b(?:Drs?|Mrs?|Ms|Prof|St|Inc|Ltd|Co|Corp|Nos?|Vol|Figs?|al|vs|cf|Refs?|Jr|Sr|e\.g|i\.e|approx|Dept|Univ)"
    r"|(?:^|[\s.(-])[A-Z])\.$")


def _sentences(paragraph):
    out = []
    for part in _SENTENCE_BREAK.split(paragraph):
        if out and _NOT_AN_END.search(out[-1]):
            out[-1] += " " + part
        else:
            out.append(part)
    return out


def _is_coi(sentence):
    return bool(_COI_LABEL.match(sentence) or _COI_WORDS.search(sentence))


def _kept_clauses(sentence):
    """Of a sentence that mixes the work's funding or thanks with a COI declaration ("Financial support ... was
    provided by the North Shore Cancer League of Chicago; however, the authors declare that they have no conflicts of
    interest."), the funding or thanks clauses, closed with a full stop; None when it has none."""
    clauses = [c.strip(" ,;") for c in _CLAUSE_BREAK.split(sentence)]
    # a clause under a COI label alone that names the work's funding is kept ("Disclosure: This work was supported by
    # NIH grant R01 ..."): a sentence naming a grant is not COI text
    kept = [c for c in clauses if c and not _COI_WORDS.search(c) and _CLAUSE_KEEP.search(c)]
    if not kept or len(kept) == len(clauses):
        return None if not kept else sentence
    text = "; ".join(kept)
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?" else text + "."


def without_coi(text):
    """The acknowledgments or funding text without its conflict-of-interest sentences, or None when nothing else is
    left. A COI sentence names a COI label or declares or discloses interests; the sentences after it in its paragraph
    are disclosures too ("JCP has received consultation fees ...", "C.L. and N.S. are employees of ...") until a
    thank-you, the work's funding, a funders'-role statement or another run-in label. A label printed on its own line
    ("Conflict of interests") carries the run into the next paragraph."""
    if not text or not ("nterest" in text or "isclosure" in text or _COI_WORDS.search(text)):
        return text
    paragraphs, run = [], False
    for paragraph in text.split("\n"):
        sentences, kept, changed = _sentences(paragraph.strip()), [], False
        for sentence in sentences:
            if _is_coi(sentence):
                part = _kept_clauses(sentence)
                kept += [part] if part else []
                changed = True
                run = run or bool(_COI_LABEL.match(sentence) or _DECLARES.search(sentence))
            elif run and not (_RUN_IN.match(sentence) or _THANKS.search(sentence) or _WORK_FUNDING.search(sentence)):
                changed = True
            else:
                run = False
                kept.append(sentence)
        # a label alone on its line ("Conflict of interests", "Competing interests:") heads the next paragraph
        run = len(sentences) == 1 and bool(_COI_LABEL.match(sentences[0])) \
            and not re.sub(r"^\W*(?:statements?|disclosures?)?\W*", "", _COI_LABEL.sub("", sentences[0], count=1))
        if kept:
            paragraphs.append(" ".join(kept) if changed else paragraph)
    return "\n".join(paragraphs) or None


# Any template: a section headed "Acknowledgments" or "Funding" (ScienceDirect's server-rendered body, Atypon's
# div.ack, PLOS, MDPI ...). The heading's own section: the paragraphs after it, up to the next heading.
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_HEADED_WORDS = (
    "cknowledg", "CKNOWLEDG", "unding", "UNDING", "inancial", "INANCIAL",
    "rant support", "RANT SUPPORT", "gradecim", "GRADECIM", "emerciem", "EMERCIEM",
    "감사의", "inanc", "INANC", "gencias", "estekleyen", "örderung", "orderung",
    "merci", "ms_acknowledgments", "abstract-funding", 'class="ack"', "article__acknowledgements",
    "award-group", "not funded",
)
_CHROME_TAGS = {"nav", "footer"}  # not <aside>: Springer Nature leaves an ad <aside> open around the whole body
_CHROME_TOKENS = ("nav", "menu", "toc", "outline", "sidebar", "footer", "breadcrumb")
_CHROME_PREFIXES = tuple(t + "-" for t in _CHROME_TOKENS if t != "toc")  # not "toc-": PLOS's body is "toc-section"
_NON_CHROME_TOKENS = frozenset(("footer-borders",))  # HighWire wraps the entire page body in class="... footer-borders ..."


def _in_navigation(heading):
    """Inside navigation, a table of contents, a sidebar or a footer (PLOS's article body is 'toc-section': not one;
    PeerJ's <footer class="back"> is the JATS article back-matter block, not a site footer)."""
    for node in heading.parents:
        if node.name in _CHROME_TAGS:
            if node.name == "footer" and "back" in (node.get("class") or []):
                continue
            return True
        for token in [node.get("id") or ""] + (node.get("class") or []):
            token = token.lower()
            if token in _NON_CHROME_TOKENS:
                continue
            if token in _CHROME_TOKENS or token.startswith(_CHROME_PREFIXES):
                return True
    return False


# A sentence, as against a funder's name with its grant number: a verb a funding statement uses, or a full stop at the end.
_SENTENCE_WORD = re.compile(
    r"\b(?:is|are|was|were|be|been|has|have|had|by|thanks?|thanked|grateful(?:ly)?|acknowledge[sd]?|supported|funded|"
    r"financed|received|receives|provided|granted|awarded|declares?|declared|sponsored)\b", re.I)


def funder_list(entries, listed=False):
    """True when a funding section is a list of funders, not a statement (#2239 round 8): two or more entries, each its
    own card, badge, list item or line, and none a sentence ("Science and Engineering Research Board EMRII/2017/001475";
    "NCI" / "WHI" / "NIH"), or entries a <ul>/<ol> lists (Atypon's "Funding Sources": <ul><li>Open Project Program of
    ...</li></ul>). The rubric's "not a funder list shown only as metadata badges": figshare, ChemRxiv, Atypon and
    eLife render these from the funders registered with the record. One printed line or paragraph is the page's
    statement, verb or not ("FONDECYT 1981193", "None.")."""
    entries = [e for e in entries if e and e.strip()]
    if not entries or (len(entries) < 2 and not listed):
        return False
    return not any(_SENTENCE_WORD.search(e) or e.rstrip().endswith(".") for e in entries)


def _list_items(block):
    """The item texts of a block that is a list (<ul>/<ol>, or a block holding only one), else None."""
    lists = [block] if block.name in ("ul", "ol") else (
        block.find_all(["ul", "ol"], recursive=False) if block.find("p") is None else [])
    if not lists or squash(block.get_text()) != squash(" ".join(squash(l.get_text()) for l in lists)):
        return None
    return [squash(li.get_text(" ")) for l in lists for li in l.find_all("li", recursive=False)]


def _block_text(block):
    """A block's paragraphs: its <p>s, or its own text when it has none (ScienceDirect, Atypon and MDPI print
    paragraphs as <div>s). Copy-link buttons and financial-disclosure notes are not acknowledgment text."""
    if block.name in ("script", "style", "button", "form") or block.find("button") or block.get("data-type") == \
            "financial-disclosure" or any("copy" in c for c in block.get("class") or []):
        return []
    # A funder widget is metadata, not a statement (#2239): a table of funders and grant numbers after the text (Pure
    # portals), a label/value list of awards (Zenodo, ORA: "Funding agency for: ... Grant: ...").
    if block.name in ("table", "dl") or (block.find(["dt", "dd"]) is not None and block.find("p") is None):
        return []
    # Atypon's pop-up of a cited reference, hidden inside the text beside its "[24]" (Elsevier's society journals,
    # Cell Press), and OpenEdition's paragraph numbers (<span class="paranumber">): not part of the statement.
    if block.find(class_=("dropBlock__holder", "paranumber")) is not None:
        block = copy.copy(block)  # the parsers still read this soup
        for pop_up in block.find_all(class_=("dropBlock__holder", "paranumber")):
            pop_up.decompose()
    paragraphs = [] if block.name == "p" else block.find_all("p")
    texts = [squash(p.get_text()) for p in paragraphs] or [squash(block.get_text())]
    # a list of links (a funder widget: "+ Simons Foundation More from this funder") is not a statement
    link_chars = sum(len(squash(a.get_text())) for a in block.find_all("a"))
    return [] if link_chars > 0.5 * sum(len(t) for t in texts) else texts


# A paragraph that opens with another section's label, printed run-in instead of as a heading (#2239). Under
# "Funding" it ends the statement (OUP: "<em>Conflict of interest statement.</em> None declared." after the funding
# paragraph). Under "Acknowledgments" such paragraphs are part of the section as printed ("Author contributions: ...",
# "Conflict of interest: ..."), except what AAS journals list after them: "Facilities: ...", "Software: ...".
_RUN_IN_LABEL = {
    "funding_statement": re.compile(
        r"^(?:conflicts? of interests?(?: statement)?|competing (?:financial )?interests?(?: statement)?|"
        r"declaration of (?:competing )?interests?|disclosures?(?: statement)?|"
        r"authors?['’]?s?['’]? contributions?(?: statement)?|credit author(?:ship)? (?:contribution )?statement|"
        r"data (?:and (?:code|materials?) )?availability(?: statement)?|availability of data(?: and materials?)?|"
        r"ethic(?:s|al) (?:approval|statement))\s*[.:]", re.I),
    "acknowledgments": re.compile(r"^(?:facilit(?:y|ies)|software)\s*[.:]", re.I),
}


# A paragraph that is only a bold label naming another section (_bold_label: "<p><strong>Declaration of conflicting
# interests</strong></p>", "Patient consent", "Provenance and peer review") heads that section: under "Funding" it ends
# the statement (#2239 round 7: a journal printing BMJ's back-matter labels inside its "Funding" block). A bold funder
# name or funding label is not one.
_OTHER_SECTION = re.compile(
    r"^(?:declarations?\b|conflicts? of interests?|competing (?:financial )?interests?|(?:patient |informed )?consent|"
    r"ethic(?:s|al)\b|provenance\b|authors?['’]?s?['’]? contributions?|"
    r"(?:data|code|materials?) (?:and \w+ )?availability|availability of\b|disclosures?\b|acknowledge?ments?\b)", re.I)


def _other_section_labels(block):
    """The texts of the block's paragraphs that are a bold label alone naming another section."""
    if block.name == "p" or (block.name == "div" and block.get("role") == "paragraph"):
        paragraphs = [block]
    else:
        paragraphs = block.find_all(lambda t: t.name == "p" or (t.name == "div" and t.get("role") == "paragraph"))
    return {label for p in paragraphs if (label := _bold_label(p)) and _OTHER_SECTION.match(label)}


def before_other_section(text):
    """A funding text up to its first line that is only another section's label ("Patient consent", "Provenance and
    peer review", "Data availability"), whichever reader read it (#2239 round 8d): a site parser that takes a whole
    "Funding" block, or a reader that misses a label's markup, runs the statement on into the declarations after it.
    A label on the first line, a sentence and a funder's name are kept."""
    if not text or "\n" not in text:
        return text
    lines = text.split("\n")
    for i, line in enumerate(lines[1:], 1):
        label = squash(line)
        if label and len(label) <= 60 and label.count(" ") <= 5 and label[-1] not in ".!?" \
                and _OTHER_SECTION.match(label):
            return "\n".join(lines[:i]).strip() or None
    return text


# LaTeX accents a page's MathJax source leaves in back-matter text (#2239 round 8d: "Universit\(\acute {e}\) Libre de
# Bruxelles"): the accented letter, when the accent and its letter compose to one character. Math-mode accents only
# inside \( \) holding nothing else; a \( \) holding one plain letter ("\(k\)-means") loses its wrapper. Other math
# ("\(t\bar{t}\rightarrow \)", "\(C^{*}\)") stays as printed.
_MATH_ACCENT = {"acute": "\u0301", "grave": "\u0300", "ddot": "\u0308", "hat": "\u0302", "tilde": "\u0303",
                "check": "\u030c", "breve": "\u0306", "mathring": "\u030a"}
_TEXT_ACCENT = {"'": "\u0301", "`": "\u0300", '"': "\u0308", "^": "\u0302", "~": "\u0303", "c": "\u0327",
                "v": "\u030c", "u": "\u0306", "H": "\u030b", "k": "\u0328", "r": "\u030a"}
_ACCENTED = r"(?:\{\s*([A-Za-z])\s*\}|\s*([A-Za-z]))"  # the letter, braced or not
_TEX_IN_MATH = re.compile(
    r"\\\(\s*(?:\\(" + "|".join(_MATH_ACCENT) + r")(?![A-Za-z])\s*" + _ACCENTED
    + r"|\\([" + re.escape("'`\"^~") + r"])\s*" + _ACCENTED + r"|([A-Za-z]))\s*\\\)")
# Outside math only braced forms ("Cari\~{n}ena", "Bo\c{t}", "{\'e}"): an unbraced "\'" is far more often an escaped
# apostrophe ("Spinoza\'s", "l\'effet") than an accent.
_TEX_IN_TEXT = re.compile(
    r"\{\\([" + re.escape("'`\"^~") + r"])([A-Za-z])\}"
    r"|(\{)?\\([" + re.escape("'`\"^~") + r"cvuHkr])\s*\{\s*([A-Za-z])\s*\}(?(3)\})")


def _composed(letter, mark, whole):
    char = unicodedata.normalize("NFC", letter + mark)
    return char if len(char) == 1 else whole


def tex_letters(text):
    """Back-matter text with LaTeX accents rendered to their letters (see _MATH_ACCENT)."""
    if not text or "\\" not in text:
        return text

    def in_math(m):
        macro, b1, l1, sym, b2, l2, plain = m.groups()
        if plain:
            return plain
        if macro:
            return _composed(b1 or l1, _MATH_ACCENT[macro], m.group(0))
        return _composed(b2 or l2, _TEXT_ACCENT[sym], m.group(0))

    def in_text(m):
        sym1, l1, _, sym2, l2 = m.groups()
        return _composed(l1 or l2, _TEXT_ACCENT[sym1 or sym2], m.group(0))

    return _TEX_IN_TEXT.sub(in_text, _TEX_IN_MATH.sub(in_math, text))


def _is_copy_widget(tag):
    return any("copy" in c.lower() for c in (tag.get("class") or []))


def _section_header(heading):
    """The block that holds a heading and its section tools, when the template wraps them together (ACS:
    div.article_content-header > ... > h2 beside an "ARTICLE SECTIONS / Jump To" menu or copy-link button): the
    section's text follows that block, not the heading (#2239). The heading itself when it stands alone."""
    block, limit = heading, len(squash(heading.get_text())) + 90
    if any(
        sibling.get_text(strip=True) and not _is_copy_widget(sibling)
        for sibling in heading.find_next_siblings()
    ):
        return heading  # its text follows it directly
    for parent in islice(heading.parents, 4):
        if len(squash(parent.get_text())) > limit:
            break
        if any("header" in token.lower() for token in parent.get("class") or []) or parent.name == "header":
            block = parent
    return block


def _section_after(heading, key):
    header = _section_header(heading)
    siblings = header.find_next_siblings()
    if not siblings and not squash(heading.parent.get_text()).replace(squash(heading.get_text()), "").strip():
        siblings = heading.parent.find_next_siblings()  # a heading wrapped alone in its own block
    paragraphs, entries, listed = [], [], False
    heading_id = heading.get("id") or ""

    def statement(texts):
        if key == "funding_statement" and funder_list(entries, listed):
            return None  # a funder list (#2239 round 8)
        return "\n".join(p for p in texts if p) or None

    for sibling in siblings:
        if sibling.name in ("footer", "nav"):
            break
        if heading_id and (parent_id := sibling.get("data-section-parent-id")) and parent_id != heading_id:
            break
        if sibling.name in _HEADINGS:
            if not paragraphs and _key_for(sibling.get_text()) == key:
                continue  # bilingual stacked headings ("Acknowledgements" + "AGRADECIMIENTOS")
            break
        if any(d.name in _HEADINGS for d in sibling.descendants):
            break
        if heading_id and sibling.name == "div":
            child_wrappers = [
                c for c in sibling.find_all(True, recursive=False)
                if c.get("data-section-parent-id")
            ]
            if child_wrappers and any(c.get("data-section-parent-id") != heading_id for c in child_wrappers):
                for c in child_wrappers:
                    if c.get("data-section-parent-id") != heading_id:
                        break
                    c_texts = _block_text(c)
                    paragraphs += c_texts
                    entries += c_texts
                break
        texts = _block_text(sibling)
        if key == "funding_statement" and texts:
            labels = _other_section_labels(sibling)
        elif texts and sibling.name == "div" and sibling.get("role") == "paragraph":
            lbl = _bold_label(sibling)
            labels = {lbl} if (lbl and _OTHER_SECTION.match(lbl)) else ()
        else:
            labels = ()
        for i, text in enumerate(texts):
            if (_RUN_IN_LABEL[key].match(text) or text in labels) and (paragraphs or i):
                entries += texts[:i]
                return statement(paragraphs + texts[:i])
        paragraphs += texts
        items = _list_items(sibling) if texts else None
        entries += items if items is not None else texts
        listed = listed or items is not None
    return statement(paragraphs)


_NO_FUNDING_SHORT = re.compile(
    r"^(?:nil|none|n/?a|not applicable|no funding(?: support| received)?|yok|n[aã]o\s+houve)\.?$", re.I
)
_INLINE_ACK_FUNDING = re.compile(r"\bFunding:\s*", re.I)
_INLINE_NEXT_DECL = re.compile(
    r"\s+(?:Author(?:s['’]?)?\s+contributions?|Competing\s+interests?|Conflicts?\s+of\s+interest|"
    r"Data(?:\s+and\s+materials?)?\s+availability|Ethics|Supplementary\s+materials?)\s*:\s*",
    re.I,
)


def _explicit_section_text(container, strip_heading_key=None):
    """Extract paragraph text from an explicit back-matter container, optionally dropping a leading title element."""
    parts = []
    for child in container.find_all(["p", "div"], recursive=False):
        if child.name == "div" and child.find(["p", "div"]) is not None:
            for sub in child.find_all(["p", "div"], recursive=False):
                txt = squash(sub.get_text(" "))
                if txt and not (strip_heading_key and _key_for(txt) == strip_heading_key):
                    parts.append(txt)
        else:
            txt = squash(child.get_text(" "))
            if txt and not (strip_heading_key and _key_for(txt) == strip_heading_key):
                parts.append(txt)
    if not parts:
        txt = squash(container.get_text(" "))
        if strip_heading_key:
            # Strip leading title element text if present
            title_el = container.find(["strong", "b", "h2", "h3", "h4", "h5"])
            if title_el and _key_for(title_el.get_text()) == strip_heading_key:
                t_txt = squash(title_el.get_text(" "))
                if txt.startswith(t_txt):
                    txt = txt[len(t_txt):].strip(" :.")
        if txt:
            parts.append(txt)
    return "\n".join(parts) or None


def headed_back_matter(soup, lp_content):
    if not any(raw_has(lp_content, word) for word in _HEADED_WORDS):
        return {}
    found = {}
    # a name-set scan of the tree: find_all() with a list of names is ~15x slower on large pages
    for heading in [tag for tag in soup.descendants if tag.name in _HEADINGS]:
        key = _key_for(heading.get_text())
        if key is None or key in found or _in_navigation(heading):
            continue
        # A heading whose entire text is an external/page link (e.g. a book TOC linking to a "Remerciements" chapter)
        # points to another page, not a section on this page.
        hlink = heading.find("a", href=True)
        if hlink is not None:
            href = (hlink.get("href") or "").strip().lower()
            if href and not href.startswith(("#", "javascript:")) and squash(hlink.get_text()) == squash(heading.get_text()):
                continue
        if (text := _section_after(heading, key)) and (
            len(text) >= 20 or (key == "funding_statement" and _NO_FUNDING_SHORT.fullmatch(text))
        ):
            # Science / AAAS prints Acknowledgments, Funding:, Author contributions:, Competing interests:,
            # and Data and materials availability: inside one <div role="paragraph"> under Acknowledgments.
            if key == "acknowledgments" and (m_fund := _INLINE_ACK_FUNDING.search(text)):
                ack_part = text[:m_fund.start()].strip()
                rest = text[m_fund.end():].strip()
                if m_next := _INLINE_NEXT_DECL.search(rest):
                    fund_part = rest[:m_next.start()].strip()
                else:
                    fund_part = rest
                if len(ack_part) >= 20:
                    found["acknowledgments"] = ack_part
                if "funding_statement" not in found and len(fund_part) >= 20:
                    found["funding_statement"] = fund_part
                continue
            found[key] = text

    # Explicit template back-matter containers that lack an <h1>-<h6> heading
    if "acknowledgments" not in found:
        for marker, selector in (
            ("article__acknowledgements", "section.article__acknowledgements"),
            ('class="ack"', "div.ack"),
            ("merci", "div.merci"),
            ("ms_acknowledgments", "div#ms_acknowledgments"),
        ):
            if raw_has(lp_content, marker):
                for box in soup.select(selector):
                    if _in_navigation(box):
                        continue
                    # Avoid grabbing an empty/heading-only div.ack or one with nested headings already handled
                    if selector == "div.ack" and box.find(["h1", "h2", "h3", "h4", "h5", "h6"]) is not None:
                        continue
                    if selector == "section.article__acknowledgements":
                        title_el = box.find(["strong", "b", "h2", "h3", "h4", "h5"])
                        if title_el is not None:
                            t_txt = squash(title_el.get_text(" "))
                            if re.search(
                                r"interessen|konkurrierend|conflict|competing|ethic|contribut|deklaration|disclosure|funding",
                                t_txt, re.I,
                            ) and _key_for(t_txt) != "acknowledgments":
                                continue
                    txt = _explicit_section_text(box, strip_heading_key="acknowledgments")
                    if txt and len(txt) >= 20:
                        found["acknowledgments"] = txt
                        break
                if "acknowledgments" in found:
                    break

    if "acknowledgments" not in found and (raw_has(lp_content, "mainhead") or raw_has(lp_content, 'class="title"')):
        for sel_h, sel_b in (("div.mainhead", "div.Articlebody"), ("div.title", "div.content")):
            for lbl in soup.select(sel_h):
                if _key_for(lbl.get_text()) == "acknowledgments" and not _in_navigation(lbl):
                    nxt = lbl.find_next_sibling("div")
                    if nxt is not None and (txt := "\n".join(_block_text(nxt))) and len(txt) >= 20:
                        found["acknowledgments"] = txt
                        break
            if "acknowledgments" in found:
                break

    if "funding_statement" not in found:
        if raw_has(lp_content, "article__funding"):
            box = soup.select_one("section.article__funding")
            if box is not None and not _in_navigation(box):
                txt = _explicit_section_text(box, strip_heading_key="funding_statement")
                if txt and (len(txt) >= 20 or _NO_FUNDING_SHORT.fullmatch(txt)):
                    found["funding_statement"] = txt
        if "funding_statement" not in found and raw_has(lp_content, "abstract-funding"):
            box = soup.select_one("div.abstract-funding")
            if box is not None and not _in_navigation(box):
                sub = box.select_one("p.abstract-funding-subtitle")
                items = [squash(li.get_text(" ")) for li in box.select("li.abstract-funding-item") if squash(li.get_text(" "))]
                parts = ([squash(sub.get_text(" "))] if sub else []) + items
                txt = " ".join(parts)
                if txt and len(txt) >= 20:
                    found["funding_statement"] = txt
        if "funding_statement" not in found and raw_has(lp_content, "core-funding"):
            box = soup.select_one("section.core-funding")
            if box is not None and not _in_navigation(box):
                direct = squash(" ".join(str(c) for c in box.contents if isinstance(c, str)))
                if direct and len(direct) >= 25 and (_NOTE_FUNDING.search(direct) or _WORK_FUNDING.search(direct)):
                    found["funding_statement"] = direct
        if "funding_statement" not in found and raw_has(lp_content, "award-group") and (
            raw_has(lp_content, "biorxiv.org") or raw_has(lp_content, "medrxiv.org")
        ):
            awards = []
            for ag in soup.select("div.article.abstract-view div.funding-group > div.award-group"):
                txt = squash(ag.get_text(" "))
                txt = re.sub(r"\s+([,.;:])", r"\1", txt)
                if txt:
                    awards.append(txt)
            if awards:
                found["funding_statement"] = "\n".join(awards)
        if "funding_statement" not in found and raw_has(lp_content, "NLM_sec") and raw_has(lp_content, "not funded"):
            for p in soup.select("div.NLM_sec > p"):
                txt = squash(p.get_text(" "))
                if re.fullmatch(
                    r"This\s+(?:paper|study|work|research|article)\s+(?:was|has\s+not\s+been)\s+(?:not\s+)?funded\.?",
                    txt,
                    re.I,
                ) and "not" in txt.lower():
                    found["funding_statement"] = txt
                    break
        if "funding_statement" not in found and raw_has(lp_content, "Open access funding enabled"):
            for p in soup.find_all("p"):
                txt = squash(p.get_text(" "))
                if re.match(r"^Open access funding enabled and organized by\b", txt, re.I) and not _in_navigation(p):
                    found["funding_statement"] = txt
                    break

    if "acknowledgments" not in found and raw_has(lp_content, "persee.fr") and raw_has(lp_content, "remerci"):
        for div in soup.select("div.note.editorial, div.note.foot"):
            txt = squash(div.get_text(" "))
            if not txt or len(txt) < 25 or not re.search(r"\bremerci", txt, re.I):
                continue
            if "editorial" in (div.get("class") or []):
                m_rem = re.search(r"\b(?:Je\s+remercie|Nous\s+remercions)\b", txt)
                if m_rem and m_rem.start() > 0:
                    txt = txt[m_rem.start():].strip()
            found["acknowledgments"] = txt
            break

    if "acknowledgments" not in found and raw_has(lp_content, "circle-list__item__grouped__content"):
        for fn in soup.select("div.circle-list__item__grouped__content div.fn"):
            lab = fn.select_one("span.label")
            if lab is None or lab.get_text(strip=True) != "*":
                continue
            p_tags = fn.find_all("p")
            txt = "\n".join(t for p in p_tags if (t := squash(p.get_text(" "))))
            if txt and re.search(r"\b(?:express\s+(?:my|our)\s+(?:sincere\s+)?gratitude|would\s+like\s+to\s+thank)\b", txt, re.I):
                found["acknowledgments"] = txt
                break

    return found


# SciELO: the newer template lists references as div.ref-list ul.refList > li (number in sup.xref, text in a <div>);
# the classic one prints each as the <p> after an <!-- ref --> comment, number first ("1. Biermann JS. ..."), with a
# "[ Links ]" button.
_LEADING_NUMBER = re.compile(r"^(\d{1,4})\s*[.)]\s+")
_LINKS_BUTTON = re.compile(r"\[\s*(?:Links)?\s*\]")


_REFERENCES_ANCHOR = re.compile(r"refer|bibliogr|literat", re.I)
# How a reference opens: a surname, then initials ("Guimarães, f. H., A. P. do Prado ...", "Silva AB, Souza C. ...")
_ENTRY_OPENING = re.compile(r"[A-ZÀ-Þ][\w'’-]+(?: [A-ZÀ-Þ][\w'’-]+){0,2},? (?:[A-Za-z]\.|[A-Z]{1,3}[,.;]? )")


def _reads_like_entry(text):
    """A paragraph that reads like a reference: it opens with a name and its initials and carries a year."""
    return len(text) <= 1000 and bool(_ENTRY_OPENING.match(text)) and bool(_YEAR.search(text))


def _scielo_reference_list(soup):
    """(entries, sure): the article's reference list among the page's ref-list blocks (footnotes and table notes use
    the same markup): the one in a section named for references, else the longest, unsure when two real lists compete
    or when a reference is printed outside it."""
    blocks = [items for block in soup.select("div.ref-list") if (items := block.select("ul.refList > li"))]
    named = [block.select("ul.refList > li") for block in soup.select("div.articleSection[data-anchor] div.ref-list")
             if _REFERENCES_ANCHOR.search(block.find_parent("div", class_="articleSection")["data-anchor"])]
    if named and named[0]:
        return named[0], True
    if not blocks:
        return [], False
    longest = max(blocks, key=len)
    # No heading says where this list starts, and SciELO's markup of older articles leaves out references it could
    # not read: one printed as a plain paragraph right before the list is an entry the list lacks (#2239).
    before = next((text for p in longest[0].find_all_previous("p", limit=8) if (text := squash(p.get_text()))), "")
    return longest, sum(len(items) >= 2 for items in blocks) <= 1 and not _reads_like_entry(before)


_SCIELO_ACK_HEADING = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?(?:acknowledg(?:e)?ments?|agradecimentos?|agradecimientos?)\s*:?$", re.I
)
_SCIELO_FUND_HEADING = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?(?:funding(?:\s+(?:information|statement|sources?))?|financial\s+support|"
    r"fuentes?\s+de\s+financiaci[oó]n|financiaci[oó]n|financiamento|"
    r"fontes?\s+de\s+financiamento|apoio\s+financeiro)\s*:?$",
    re.I,
)
_SCIELO_STOP_LINE = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*\.?\s+)?(?:references?|refer[eê]ncias?|referencies?)|"
    r"submitted|received|accepted|approved|recebido|aceito|aprovado|recibido|aceptado|"
    r"conflict|competing|correspond|author\s+contributions?|"
    r"data\s+availability|errata)\b",
    re.I,
)


def _scielo_notes_sections(soup):
    """Extract acknowledgments and funding_statement from SciELO articleSection blocks or inline bold headings."""
    out = {}
    for sec in soup.select("div.articleSection[data-anchor]"):
        anchor = squash(sec.get("data-anchor") or "")
        if not anchor:
            continue
        if "acknowledgments" not in out and _SCIELO_ACK_HEADING.match(anchor):
            paras = [squash(p.get_text(" ")) for p in sec.find_all("p") if squash(p.get_text(" "))]
            if cleaned := without_coi("\n".join(paras)):
                out["acknowledgments"] = cleaned
        elif "funding_statement" not in out and _SCIELO_FUND_HEADING.match(anchor):
            paras = [squash(p.get_text(" ")) for p in sec.find_all("p") if squash(p.get_text(" "))]
            if cleaned := without_coi("\n".join(paras)):
                out["funding_statement"] = cleaned

    if "acknowledgments" not in out or "funding_statement" not in out:
        text_sec = soup.select_one('div.articleSection[data-anchor="Text"], div.articleSection[data-anchor="Texto"]')
        container = text_sec if text_sec is not None else soup.select_one("div.content, div.index, body")
        if container is not None:
            ps = container.find_all("p")
            for idx, p in enumerate(ps):
                txt = squash(p.get_text(" "))
                if not txt or len(txt) > 60:
                    continue
                # Heading-only paragraph (bold/strong/uppercase heading)
                if not p.find(["b", "strong"]) and not txt.isupper():
                    continue
                target = None
                if "acknowledgments" not in out and _SCIELO_ACK_HEADING.match(txt):
                    target = "acknowledgments"
                elif "funding_statement" not in out and _SCIELO_FUND_HEADING.match(txt):
                    target = "funding_statement"
                if target is None:
                    continue
                collected = []
                for nxt in ps[idx + 1:]:
                    nt = squash(nxt.get_text(" "))
                    if not nt:
                        continue
                    # Stop at next heading-only paragraph or publication date / reference line
                    if len(nt) <= 60 and (nxt.find(["b", "strong"]) and squash(nxt.find(["b", "strong"]).get_text(" ")) == nt):
                        break
                    if _SCIELO_STOP_LINE.match(nt):
                        break
                    collected.append(nt)
                    if len(collected) >= 4:
                        break
                if collected and (cleaned := without_coi("\n".join(collected))):
                    out[target] = cleaned

    # SciELO inline title/section footnotes (<span class="ref footnote"><span class="refCttPadding">...)
    if "funding_statement" not in out or "acknowledgments" not in out:
        for pad in soup.select("span.ref.footnote span.refCttPadding"):
            pad_copy = copy.copy(pad)
            for fn_t in pad_copy.select("strong.fn-title"):
                fn_t.decompose()
            txt = squash(pad_copy.get_text(" "))
            if not txt or len(txt) < 15:
                continue
            if "acknowledgments" not in out and re.match(
                r"^(?:Agradecemos|Agradecimientos|We\s+thank|The\s+authors?\s+thank)\b", txt, re.I
            ):
                out["acknowledgments"] = txt
            if "funding_statement" not in out and re.search(r"\bfinanciad[oa]\s+pel[oa]\b", txt, re.I):
                # Take the funding sentence/clause (splitting on "; " or sentence boundaries)
                matched_clauses = []
                for seg in re.split(r";\s+|(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÀÂÊÔÃÕÇ])", txt):
                    seg = seg.strip()
                    if seg and re.search(r"\bfinanciad[oa]\s+pel[oa]\b", seg, re.I):
                        matched_clauses.append(seg)
                if matched_clauses:
                    out["funding_statement"] = " ".join(matched_clauses)

    # Classic SciELO header asterisk footnote (<a name="as"></a>* Artículo realizado en el marco del Proyecto...)
    if "funding_statement" not in out:
        for a in soup.select('a[name="as"], a[name="fn1"]'):
            parts = []
            for sib in a.next_siblings:
                if getattr(sib, "name", None) in ("br", "hr", "p"):
                    break
                parts.append(sib.get_text(" ") if hasattr(sib, "get_text") else str(sib))
            txt = squash(" ".join(parts)).lstrip("*† ")
            if txt and re.search(r"\b(?:Proyecto|Project|Projeto)\s+[A-Z]{3,}\b|\bfinanciad[oa]\b", txt, re.I):
                out["funding_statement"] = txt
                break
    # SciELO footnote list (<ul class="refList footnote"><li><div>Suporte financeiro: ...</div></li></ul>)
    if "funding_statement" not in out:
        for div in soup.select("ul.refList.footnote > li > div"):
            txt = squash(div.get_text(" "))
            m_sf = re.match(r"^(?:Suporte\s+financeiro|Apoio\s+financeiro)\s*:\s*(.+)$", txt, re.I)
            if m_sf and m_sf.group(1).strip():
                out["funding_statement"] = m_sf.group(1).strip()
                break
    # SciELO opening footnote paragraph inside articleSection[data-anchor="Text"] ("*... Research supported by ...")
    if "funding_statement" not in out:
        for p in soup.select('div.articleSection[data-anchor="Text"] > p'):
            txt = squash(p.get_text(" "))
            m_rs = re.search(r"\bResearch\s+supported\s+by\b.+", txt)
            if m_rs and txt.startswith("*"):
                fund = re.sub(r"\s+Received\s+[A-Z][a-z]+\s+\d{1,2},\s+\d{4}\b.*$", "", m_rs.group(0)).strip()
                if fund:
                    out["funding_statement"] = fund
                break
    return out


def scielo_back_matter(soup, lp_content):
    out = _scielo_notes_sections(soup)
    labels, texts, sure = [], [], True
    if raw_has(lp_content, "refList") and (found := _scielo_reference_list(soup))[0]:
        items, sure = found
        for item in items:
            item = copy.copy(item)  # the parsers still read this soup
            number = item.find("sup", class_="xref")
            if number is not None:
                labels.append(number.extract().get_text(strip=True))
                texts.append(squash(item.get_text(" ")))
            else:
                text = squash(item.get_text(" "))
                m_num = _LEADING_NUMBER.match(text)
                if m_num:
                    labels.append(m_num.group(1))
                    texts.append(squash(text[m_num.end():]))
                else:
                    labels.append(None)
                    texts.append(text)
    elif raw_has(lp_content, "<!-- ref -->"):
        for marker in soup.find_all(string=lambda s: isinstance(s, Comment) and s.strip() == "ref"):
            entry = marker.find_next_sibling()
            text = _LINKS_BUTTON.sub("", squash(entry.get_text(" "))) if entry is not None else ""
            number = _LEADING_NUMBER.match(text)
            labels.append(number.group(1) if number else None)
            texts.append(squash(text[number.end():] if number else text))
    elif raw_has(lp_content, 'class="ref"') and (ref_ps := soup.select("p.ref")):
        for entry in ref_ps:
            text = _LINKS_BUTTON.sub("", squash(entry.get_text(" ")))
            number = _LEADING_NUMBER.match(text)
            labels.append(number.group(1) if number else None)
            texts.append(squash(text[number.end():] if number else text))
    refs = [{"raw": text, "doi": _printed_doi(text)} for text in texts if text]
    if refs:
        out["references"] = refs
        out["references_complete"] = sure and len(refs) == len(texts) and _numbering_whole(labels)
    return out


# Silverchair (OUP, ACS, RSC, AIP, Karger, Portland Press, Duke UP ...): article pages print the reference list in
# div.ref-list.js-splitview-ref-list, one div.ref-content per entry. Pages with split-view or responsive duplicates
# repeat the container, so we read the first list only.
_SILVERCHAIR_NOT_TEXT = ".citation-links, .link-ref-citation, .js-ref-link, span.label"


_PUB_DOI_PATH = re.compile(r"/doi/(?:abs/|full/)?(10\.\d{4,9}/[^\s?#&]+)", re.I)


def _first_doi_href(container, preferred_selector=None):
    """First non-Scholar doi.org/10. link inside container, preferring links matching preferred_selector."""
    if preferred_selector:
        for link in container.select(preferred_selector):
            href = unquote(link.get("href") or "")
            if ("doi.org/10." in href or "doi.org/doi:10." in href) and "scholar" not in href:
                if doi := _clean_doi(href):
                    return doi
    for link in container.find_all("a", href=True):
        href = unquote(link["href"])
        if ("doi.org/10." in href or "doi.org/doi:10." in href) and "scholar" not in href:
            if doi := _clean_doi(href):
                return doi
    for link in container.find_all("a", href=True):
        href = unquote(link["href"])
        hl = href.lower()
        if "/doi/" in hl and "scholar" not in hl and "linkout" not in hl:
            if m := _PUB_DOI_PATH.search(href):
                if (doi := _clean_doi(m.group(1))) and not doi.startswith("10.5555/"):
                    return doi
    return None


def silverchair_back_matter(soup):
    """Reference list, funding statement, and footnote acknowledgments from Silverchair article pages."""
    out = {}
    fund_blocks = soup.select("div.funding-statement")
    if fund_blocks:
        parts = []
        for fb in fund_blocks:
            txt = squash(fb.get_text(" ", strip=True))
            txt = re.sub(r"^funding\s*:\s*", "", txt, flags=re.I).strip()
            if txt and txt not in parts:
                parts.append(txt)
        if parts:
            out["funding_statement"] = "\n".join(parts)

    for lbl in soup.select("div.para > span.tableFootLabel"):
        if _key_for(lbl.get_text()) == "acknowledgments":
            p_copy = copy.copy(lbl.parent)
            for sp in p_copy.select("span.tableFootLabel"):
                sp.decompose()
            txt = squash(p_copy.get_text(" "))
            if txt and len(txt) >= 20:
                out["acknowledgments"] = txt
                break

    if "funding_statement" not in out:
        for p in soup.select("div.footnote-content > p.footnote-compatibility"):
            txt = squash(p.get_text(" "))
            if txt and len(txt) <= 300 and re.search(r"\b(?:Fellowship|Grant|Funding)\b", txt, re.I):
                out["funding_statement"] = txt
                break

    ref_list = soup.select_one("div.ref-list.js-splitview-ref-list")
    if ref_list is None:
        return out
    items = ref_list.select("div.ref-content")
    if not items:
        return out
    refs, labels = [], []
    for item in items:
        lab = item.select_one("span.label")
        labels.append(lab.get_text(strip=True) if lab else None)
        linked_doi = _first_doi_href(item)
        item_copy = copy.copy(item)
        for tag in item_copy.select(_SILVERCHAIR_NOT_TEXT):
            tag.decompose()
        # Keep pub-id blocks that print the entry's DOI text; drop non-DOI link badges such as [PubMed].
        for pub in item_copy.select("div.pub-id"):
            if not pub.select_one('a.link-doi, a[href*="doi.org/10."]') and "10." not in pub.get_text():
                pub.decompose()
        raw = squash(item_copy.get_text())
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if refs:
        out.update(
            references=refs,
            references_complete=len(refs) == len(items) and _numbering_whole(labels),
            references_structured=True,
        )
    return out


# MDPI (both classic and Nuxt templates): section#html-references_list > ol > li, with data-content holding the label
# and [Google Scholar] / [CrossRef] / [PubMed] / [Scilit] link badges appended to each entry.
_MDPI_LINK_CLASSES = {"google-scholar", "cross-ref", "pubmed", "scilit", "green-version"}
_MDPI_LINK_TEXTS = {"google scholar", "crossref", "pubmed", "scilit", "green version"}
_EMPTY_BRACKETS = re.compile(r"\s*\[\s*\]")


def mdpi_back_matter(soup):
    """Reference list from MDPI's html-references_list section."""
    sec = soup.select_one("section#html-references_list")
    if sec is None:
        return {}
    items = sec.select("ol > li") or sec.select("li")
    if not items:
        return {}
    refs, labels = [], []
    for li in items:
        labels.append(li.get("data-content"))
        # Prefer the [CrossRef] button's DOI over inline links in the text (an erratum/corrigendum entry prints
        # the correction's DOI inline while the CrossRef button links the cited work itself).
        linked_doi = _first_doi_href(li, preferred_selector="a.cross-ref[href]")
        li_copy = copy.copy(li)
        for link in li_copy.find_all("a"):
            cls = set(link.get("class") or [])
            txt = squash(link.get_text()).lower()
            if (cls & _MDPI_LINK_CLASSES) or txt in _MDPI_LINK_TEXTS:
                link.decompose()
        raw = _EMPTY_BRACKETS.sub("", squash(li_copy.get_text())).strip()
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels)}


# Frontiers: V4 renders ul.References > li.References__item; the older template wraps each entry in a div.References
# with p.ReferencesCopy1 (text) and an adjacent p.ReferencesCopy2 (Crossref / PubMed / Google Scholar links).
def frontiers_back_matter(soup):
    """Reference list from Frontiers V4 or classic article templates."""
    ul = soup.select_one("ul.References")
    if ul is not None and (items := ul.select("li.References__item")):
        refs, labels = [], []
        for li in items:
            lab = li.select_one(".References__label")
            labels.append(lab.get_text(strip=True) if lab else None)
            linked_doi = _first_doi_href(li, preferred_selector="ul.References__links a[href]")
            content = li.select_one(".References__content")
            p = (content.find("p", recursive=False) or content.find("p")) if content is not None else None
            raw = squash(p.get_text(" ")) if p is not None else ""
            raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
            if raw:
                refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
        if refs:
            return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
                    "references_structured": True}
        return {}
    ps = soup.select("div.References p.ReferencesCopy1")
    if ps:
        refs, labels = [], []
        for p in ps:
            raw = squash(p.get_text())
            match = _LEADING_NUMBER.match(raw)
            labels.append(match.group(1) if match else None)
            if match:
                raw = raw[match.end():].strip()
            sib = p.find_next_sibling("p")
            link_blocks = [p] + ([sib] if sib and "ReferencesCopy2" in (sib.get("class") or []) else [])
            linked_doi = next((d for blk in link_blocks if (d := _first_doi_href(blk))), None)
            if raw:
                refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
        if refs:
            return {"references": refs, "references_complete": len(refs) == len(ps) and _numbering_whole(labels),
                    "references_structured": True}
    return {}


# PLOS: ol.references > li with span.order and ul.reflinks[data-doi].
def plos_back_matter(soup):
    """Reference list from PLOS article pages."""
    ol = soup.select_one("ol.references")
    if ol is None:
        return {}
    items = ol.find_all("li", recursive=False)
    if not items or not items[0].select_one("span.order, ul.reflinks"):
        return {}
    refs, labels = [], []
    for li in items:
        lab = li.select_one("span.order")
        labels.append(lab.get_text(strip=True) if lab else None)
        reflinks = li.select_one("ul.reflinks")
        doi = _clean_doi(reflinks.get("data-doi")) if reflinks and reflinks.get("data-doi") else None
        if not doi:
            doi = _first_doi_href(li)
        li_copy = copy.copy(li)
        for tag in li_copy.select("span.order, ul.reflinks"):
            tag.decompose()
        raw = squash(li_copy.get_text())
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels)}


# PubMed Central: ul.ref-list > li with span.label and <cite> holding the full entry text.
def pmc_back_matter(soup):
    """Reference list from PubMed Central (PMC) article pages."""
    lists = [ul for ul in soup.select("ul.ref-list") if ul.find("cite")]
    if not lists:
        return {}
    items = [li for ul in lists for li in ul.find_all("li", recursive=False)]
    refs, labels = [], []
    for li in items:
        lab = li.select_one("span.label")
        labels.append(lab.get_text(strip=True) if lab else None)
        cite = li.find("cite")
        if cite is None:
            continue
        raw = squash(cite.get_text())
        doi = _first_doi_href(li)
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels)}


# Lippincott Williams & Wilkins (LWW): div.article-references__item with ul.article-references__item-links.
_BULLET_PREFIX = re.compile(r"^[•·▪◦\-–—]\s+")


def lww_back_matter(soup):
    """Reference list and reference-section acknowledgment note from LWW / Ovid journal article pages."""
    out = {}
    if ref_sec := soup.select_one("section#article-references"):
        for p in ref_sec.find_all("p", limit=3):
            txt = squash(p.get_text(" "))
            if m := re.match(r"^Notes?\s*:\s*(.+)", txt, re.I):
                body = m.group(1).strip()
                if re.match(r"^(?:The authors?|We)\s+(?:would like to\s+|wish to\s+)?(?:thank|express|acknowledge|are grateful)\b", body, re.I):
                    out["acknowledgments"] = body
                    break
    items = soup.select("div.article-references__item")
    if not items:
        return out
    refs, labels = [], []
    for item in items:
        doi = _first_doi_href(item)
        item_copy = copy.copy(item)
        for tag in item_copy.select("ul.article-references__item-links"):
            tag.decompose()
        raw = squash(item_copy.get_text())
        match = _LEADING_NUMBER.match(raw)
        if match:
            labels.append(match.group(1))
            raw = raw[match.end():].strip()
        else:
            labels.append(None)
            raw = _BULLET_PREFIX.sub("", raw).strip()
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(doi, _printed_doi(raw))})
    if refs:
        out["references"] = refs
        out["references_complete"] = len(refs) == len(items) and _numbering_whole(labels)
    return out


# HighWire (BMJ, PNAS, JBC, SNM, ...): div.cit.ref-cit with data-doi and div.cit-metadata.
_HIGHWIRE_ACCESS_NUM = re.compile(r"access_num=(10\.\d{4,9}/[^&\s]+)")


def highwire_back_matter(soup):
    """Reference list from HighWire article pages."""
    items = soup.select("div.cit.ref-cit")
    if not items:
        return {}
    refs, labels = [], []
    for item in items:
        meta = item.select_one("div.cit-metadata")
        if meta is None:
            continue
        raw = squash(meta.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        # Prefer DOIs printed or linked inside div.cit-metadata; fall back to HighWire's data-doi / cit-extra links
        # only when metadata itself has no DOI (auto-matched data-doi can disagree with the printed reference).
        doi = _pick_doi(_first_doi_href(meta), _printed_doi(raw))
        if not doi:
            doi = _clean_doi(item.get("data-doi")) if item.get("data-doi") else None
        if not doi:
            doi = _first_doi_href(item)
        if not doi:
            for link in item.find_all("a", href=True):
                href = unquote(link["href"])
                if "link_type=DOI" in href and (match := _HIGHWIRE_ACCESS_NUM.search(href)):
                    if doi := _clean_doi(match.group(1)):
                        break
        lab = item.parent.find("span", class_="ref-label", recursive=False) if item.parent else None
        labels.append(lab.get_text(strip=True) if lab else None)
        if raw:
            refs.append({"raw": raw, "doi": doi})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
            "references_structured": True}


# De Gruyter / Brill: <span class="ref-list"><p class="reference"><span class="reference-label">1.</span>
# <span class="reference-mixed-citation">...</span>...</p></span>
def degruyter_back_matter(soup):
    """Reference list from De Gruyter / Brill JATS-rendered article pages."""
    items = soup.select("span.ref-list p.reference")
    if not items:
        return {}
    refs, labels = [], []
    for item in items:
        lab = item.select_one("span.reference-label")
        labels.append(lab.get_text(strip=True) if lab else None)
        cit = item.select_one("span.reference-mixed-citation")
        if cit is None:
            continue
        raw = squash(cit.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        doi = _pick_doi(_first_doi_href(item), _printed_doi(raw))
        if raw:
            refs.append({"raw": raw, "doi": doi})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
            "references_structured": True}


# Karger classic template: <ol class="select"><li>...<div class="select_sub">...<a href="https://dx.doi.org/...">...</a></div></li></ol>
def karger_back_matter(soup):
    """Reference list from Karger article pages (<ol class="select"> with div.select_sub)."""
    ol = soup.select_one("ol.select")
    if ol is None or ol.select_one("div.select_sub") is None:
        return {}
    items = ol.find_all("li", recursive=False)
    if not items:
        return {}
    refs = []
    for li in items:
        sub = li.select_one("div.select_sub")
        linked_doi = _first_doi_href(sub) if sub is not None else _first_doi_href(li)
        li_copy = copy.copy(li)
        for tag in li_copy.select("div.select_sub"):
            tag.decompose()
        raw = squash(li_copy.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items),
            "references_structured": True}


# Hindawi: <li class="ArticleReferences_articleReference__..."><div class="referenceContent"><p class="referenceText">...</p> View at: <a href="https://doi.org/...">
def hindawi_back_matter(soup):
    """Reference list from Hindawi React article pages."""
    items = soup.select('li[class*="ArticleReferences_articleReference"]')
    if not items:
        return {}
    refs = []
    for li in items:
        p = li.select_one("p.referenceText")
        raw = squash(p.get_text()) if p is not None else ""
        doi = _pick_doi(_first_doi_href(li), _printed_doi(raw))
        if raw:
            refs.append({"raw": raw, "doi": doi})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items),
            "references_structured": True}


# ScienceDirect fulltext: <ol class="references"><li><span class="label">[1]</span><span class="reference">...<div class="ReferenceLinks">...</div></span></li></ol>
def sciencedirect_back_matter(soup):
    """Reference list from ScienceDirect fulltext article pages (ol.references with div.ReferenceLinks)."""
    lists = [ol for ol in soup.select("ol.references") if ol.select_one("span.reference") and ol.select_one("div.ReferenceLinks")]
    if not lists:
        return {}
    items = [li for ol in lists for li in ol.find_all("li", recursive=False)]
    refs, labels = [], []
    for li in items:
        lab = li.select_one("span.label")
        labels.append(lab.get_text(strip=True) if lab else None)
        ref_span = li.select_one("span.reference")
        if ref_span is None:
            continue
        ref_links = ref_span.select_one("div.ReferenceLinks")
        linked_doi = _first_doi_href(ref_links) if ref_links is not None else _first_doi_href(ref_span)
        ref_copy = copy.copy(ref_span)
        for tag in ref_copy.select("div.ReferenceLinks"):
            tag.decompose()
        for blk in ref_copy.find_all(["div", "p"]):
            blk.append(" ")
        raw = squash(ref_copy.get_text())
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
            "references_structured": True}


# Microbiology Society (Ingenta / MetaPress JATS): <div class="citation"><span class="reference-surname">...</span>...<a target="xrefwindow" href="https://doi.org/..."> [View Article]</a></div>
def microbiology_back_matter(soup):
    """Reference list from Microbiology Society / MetaPress div.citation blocks with span.reference-surname."""
    items = [d for d in soup.select("div.citation") if d.select_one("span.reference-surname")]
    if not items:
        return {}
    refs = []
    for item in items:
        linked_doi = _first_doi_href(item)
        item_copy = copy.copy(item)
        for a in item_copy.select('a[target="xrefwindow"]'):
            a.decompose()
        raw = squash(item_copy.get_text())
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items),
            "references_structured": True}


# Cairn.info bibliography fallback (for Cairn pages without structured author markup where CAIRN parser did not win).
def cairn_back_matter(soup):
    """Reference list from Cairn.info <section id="decoupe-bibliographie">."""
    from parseland_lib.publisher.parsers.cairn import CAIRN
    refs, complete = CAIRN(soup)._references()
    if not refs:
        return {}
    return {"references": refs, "references_complete": complete, "references_structured": True}


_OE_HAS_DIGIT_OR_PUNCT = re.compile(r"[\d.,;:()]")


def openedition_back_matter(soup):
    """Reference list and publisher support notes from OpenEdition Journals and Books."""
    out = {}
    for p in soup.select("div.notes_text > p"):
        txt = squash(p.get_text(" "))
        if txt and re.match(r"^Publi[ée]\s+avec\s+le\s+soutien\b", txt, re.I):
            out["funding_statement"] = txt
            break
    items = soup.select(
        "#bibliography p.bibliographie, #bibliography p.bibl, "
        "#anchor-bibliography p.bibliographie, #anchor-bibliography p.bibl"
    )
    if not items:
        return out
    refs = []
    for p in items:
        linked_doi = _first_doi_href(p)
        p_copy = copy.copy(p)
        for bad in p_copy.select("span.off-screen, span.sr-only"):
            bad.decompose()
        # Use get_text() without a space separator so <span class="smallcaps">A</span>glietta stays joined.
        raw = squash(p_copy.get_text())
        if not raw:
            continue
        # Skip short inline sub-headings inside the bibliography (e.g. "Documents officiels", "Sources")
        if len(raw) < 35 and not _OE_HAS_DIGIT_OR_PUNCT.search(raw):
            continue
        refs.append({"raw": raw, "doi": _pick_doi(_printed_doi(raw), linked_doi)})
    if refs:
        out.update(references=refs, references_complete=True, references_structured=True, references_override=True)
    return out


# APA PsycNET FullTextHTML: <div class="refList"><ul class="referenceList"><li><div class="citText">...<ul class="refListItemLinks">...</ul></div></li></ul></div>
def apa_psycnet_back_matter(soup):
    """Reference list from APA PsycNET FullTextHTML pages."""
    items = soup.select("div.refList ul.referenceList > li")
    if not items:
        return {}
    refs = []
    for li in items:
        cit = li.select_one("div.citText") or li
        linked_doi = _first_doi_href(cit)
        cit_copy = copy.copy(cit)
        for ul in cit_copy.select("ul.refListItemLinks"):
            ul.decompose()
        raw = squash(cit_copy.get_text())
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items),
            "references_structured": True}


# Research Square: visible fulltext sections inside div._fulltext-content (References, Declarations, Acknowledgements).
_RS_DECL_SUBHEADING = re.compile(
    r"^(?:acknowledg(?:e)?ments?|funding(?:\s+statement|\s+information)?|financial\s+support|"
    r"ethics\s+approval.*|ethical\s+approval.*|ethics\s+declarations?|consent\s+for\s+publication|"
    r"consent\s+to\s+participate|availability\s+of\s+data.*|data\s+availability.*|"
    r"competing\s+interests?|conflicts?\s+of\s+interest|declaration\s+of\s+competing\s+interest.*|"
    r"authors?(?:['’]s|['’])?\s+contributions?|contributions?|author\s+information|affiliations?|"
    r"corresponding\s+author|abbreviations?|supplementary\s+information|disclosure)\s*:?$",
    re.I,
)
_RS_INLINE_ACK = re.compile(r"^acknowledg(?:e)?ments?\s*:\s*(.+)$", re.I)
_RS_INLINE_FUND = re.compile(r"^(?:funding(?:\s+statement|\s+information)?|financial\s+support)\s*:\s*(.+)$", re.I)
_RS_ACK_HEAD = re.compile(r"^acknowledg(?:e)?ments?\s*:?$", re.I)
_RS_FUND_HEAD = re.compile(r"^(?:funding(?:\s+statement|\s+information)?|financial\s+support)\s*:?$", re.I)


def research_square_back_matter(soup):
    """References, acknowledgments, and funding statement from Research Square's rendered _fulltext-content sections."""
    blocks = soup.select("div._fulltext-content")
    if not blocks:
        return {}
    out = {}
    for block in blocks:
        heading = ""
        cur = block
        for _ in range(3):
            prev = cur.find_previous_sibling() if cur else None
            if prev and (h := prev.find(["h1", "h2", "h3", "h4"])):
                heading = squash(h.get_text(" "))
                break
            cur = cur.parent if cur else None
        hl = heading.lower()
        if hl in ("references", "reference") and "references" not in out:
            ol_lis = block.select("ol > li")
            cits = block.select("div.Citation")
            ps = [p for p in block.find_all("p") if squash(p.get_text())]
            refs, comp = [], False
            if ol_lis:
                for li in ol_lis:
                    txt = squash(li.get_text())
                    if txt:
                        refs.append({"raw": txt, "doi": _pick_doi(_first_doi_href(li), _printed_doi(txt))})
                comp = len(refs) == len(ol_lis)
            elif cits:
                labels = []
                for c in cits:
                    txt = squash(c.get_text())
                    mnum = _LEADING_NUMBER.match(txt)
                    labels.append(mnum.group(1) if mnum else None)
                    if mnum:
                        txt = txt[mnum.end():].strip()
                    if txt:
                        refs.append({"raw": txt, "doi": _pick_doi(_first_doi_href(c), _printed_doi(txt))})
                comp = len(refs) == len(cits) and _numbering_whole(labels)
            elif ps:
                labels = []
                for p in ps:
                    txt = squash(p.get_text())
                    mnum = _LEADING_NUMBER.match(txt)
                    labels.append(mnum.group(1) if mnum else None)
                    if mnum:
                        txt = txt[mnum.end():].strip()
                    if txt:
                        refs.append({"raw": txt, "doi": _pick_doi(_first_doi_href(p), _printed_doi(txt))})
                comp = len(refs) == len(ps) and _numbering_whole(labels)
            if refs:
                out["references"] = refs
                out["references_complete"] = comp
        elif _RS_ACK_HEAD.match(hl) and "acknowledgments" not in out:
            if txt := squash(block.get_text(" ")):
                out["acknowledgments"] = txt
        elif _RS_FUND_HEAD.match(hl) and "funding_statement" not in out:
            if txt := squash(block.get_text(" ")):
                out["funding_statement"] = txt
        elif "declar" in hl:
            inner = block.find("div") or block
            mode = None
            buckets = {"acknowledgments": [], "funding_statement": []}
            for ch in inner.children:
                if not getattr(ch, "name", None):
                    continue
                txt = squash(ch.get_text(" "))
                if not txt:
                    continue
                if ch.name in ("h1", "h2", "h3", "h4"):
                    if _RS_ACK_HEAD.match(txt):
                        mode = "acknowledgments"
                    elif _RS_FUND_HEAD.match(txt):
                        mode = "funding_statement"
                    else:
                        mode = None
                    continue
                if _RS_ACK_HEAD.match(txt):
                    mode = "acknowledgments"
                    continue
                if _RS_FUND_HEAD.match(txt):
                    mode = "funding_statement"
                    continue
                if m := _RS_INLINE_ACK.match(txt):
                    buckets["acknowledgments"].append(m.group(1).strip())
                    mode = None
                    continue
                if m := _RS_INLINE_FUND.match(txt):
                    buckets["funding_statement"].append(m.group(1).strip())
                    mode = None
                    continue
                if _RS_DECL_SUBHEADING.match(txt) or (
                    ch.find("strong") and squash(ch.find("strong").get_text(" ")) == txt and len(txt) < 70
                ):
                    mode = None
                    continue
                if mode:
                    buckets[mode].append(txt)
            for k, vals in buckets.items():
                if vals and k not in out:
                    out[k] = " ".join(vals)
    return out


# Copernicus full-text articles: <div class="sec"> with <div class="h1">Acknowledgements / Financial support</div>
def copernicus_back_matter(soup):
    """Acknowledgments and funding statement from Copernicus journal full-text sections (<div class="sec">)."""
    out = {}
    for sec in soup.select("div.sec"):
        hdr = sec.select_one("div.header-element div.h1")
        if hdr is None:
            continue
        title = squash(hdr.get_text(" ")).lower()
        body = sec.select_one("div.show-no-js") or sec.find("div", class_=re.compile(r"-content\b"))
        if body is None:
            continue
        text = squash(body.get_text(" "))
        if not text:
            continue
        if title in ("acknowledgements", "acknowledgments", "acknowledgement", "acknowledgment") and "acknowledgments" not in out:
            out["acknowledgments"] = text
        elif title in ("financial support", "funding", "funding statement") and "funding_statement" not in out:
            out["funding_statement"] = text
    return out


# AIP Scitation classic template: <ol><li><span class="ref-num">1.</span><span class="ref-text">...</span></li></ol>
_AIP_LINK_TEXTS = frozenset({
    "google scholar", "scitation", "crossref", "pubmed", "medline", "ads", "isi", "cas", "aip", "link", "full text",
})


def aip_back_matter(soup):
    """Reference list from AIP Scitation pages (ol > li with span.ref-text)."""
    items = [li for li in soup.select("ol > li") if li.select_one("span.ref-text")]
    if not items:
        return {}
    refs, labels = [], []
    for li in items:
        num = li.select_one("span.ref-num")
        labels.append(num.get_text(strip=True) if num else None)
        ref_span = li.select_one("span.ref-text")
        if ref_span is None:
            continue
        linked_doi = _linked_doi(ref_span) or _first_doi_href(ref_span)
        span_copy = copy.copy(ref_span)
        for tag in span_copy.select("a.google-scholar, span.sfxlink, span.ref-links, div.ref-links"):
            tag.decompose()
        for a in list(span_copy.find_all("a", href=True)):
            t = squash(a.get_text()).lower()
            if t in _AIP_LINK_TEXTS:
                a.decompose()
        raw = squash(span_copy.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        raw = re.sub(r"(?:,\s*)+$", "", raw).strip()
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
            "references_structured": True}


# JAMA Network visible fulltext reference list: <div class="references"><div class="reference">
# <a class="reference-number">1.</a><div class="reference-content">...</div></div></div>
_JAMA_LINK_TEXTS = frozenset({
    "pubmed", "google scholar", "crossref", "full text", "article", "medline", "scopus",
})
_JAMA_DOI_PARAM = re.compile(r"[?&]doi=(10\.\d{4,9}/[^&\s]+)", re.I)


def jama_back_matter(soup):
    """Visible reference list from JAMA Network fulltext pages (first div.references container only)."""
    container = None
    for div in soup.select("div.references"):
        if div.select_one("div.reference div.reference-content"):
            container = div
            break
    if container is None:
        return {}
    items = container.select("div.reference")
    refs, labels = [], []
    for item in items:
        num = item.select_one("a.reference-number, span.reference-number")
        labels.append(num.get_text(strip=True) if num else None)
        content = item.select_one("div.reference-content")
        if content is None:
            continue
        linked_doi = _first_doi_href(content)
        if not linked_doi:
            for a in content.find_all("a", href=True):
                href = unquote(a["href"])
                if "jamanetwork.com" in href.lower() and (m := _JAMA_DOI_PARAM.search(href)):
                    if doi := _clean_doi(m.group(1)):
                        linked_doi = doi
                        break
        content_copy = copy.copy(content)
        for tag in content_copy.select(".reference-links, .ref-links, .citation-links, span.off-screen, span.sr-only"):
            tag.decompose()
        for a in list(content_copy.find_all("a", href=True)):
            if squash(a.get_text()).lower() in _JAMA_LINK_TEXTS:
                a.decompose()
        raw = squash(content_copy.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
            "references_structured": True}


# APS (Physical Review): <section id="references"><div class="content" data-loaded="yes"><ol class="references"><li>
_APS_LINK_TEXTS = frozenset({
    "crossref", "pubmed", "google scholar", "ads", "arxiv", "show context", "full text", "aps", "scitation",
    "inspire", "export citation", "abstract",
})


def aps_back_matter(soup):
    """Reference list from APS (journals.aps.org) article pages."""
    sec = soup.select_one("section#references")
    if sec is None:
        return {}
    content = sec.select_one("div.content")
    if content is not None and (content.get("data-loaded") or "").lower() == "no":
        return {}
    ol = sec.select_one("ol.references")
    if ol is None:
        return {}
    items = ol.find_all("li", recursive=False)
    if not items:
        return {}
    refs = []
    for li in items:
        linked_doi = _linked_doi(li) or _first_doi_href(li)
        li_copy = copy.copy(li)
        for tag in li_copy.select(".citation-links, .ref-links, .links, ul.links"):
            tag.decompose()
        for a in list(li_copy.find_all("a", href=True)):
            if squash(a.get_text()).lower() in _APS_LINK_TEXTS:
                a.decompose()
        raw = squash(li_copy.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items),
            "references_structured": True}


# Elsevier specialty journals (ClinicalKey / JLR / Gynecologic Oncology / Paediatrics / Chest):
# <li class="ref"><ul class="... ref__authors ...">...</ul><div class="ref__title">...</div>...
def elsevier_ref_back_matter(soup):
    """Reference list from Elsevier specialty journal pages (<li class="ref"> with div.ref__title / ul.ref__authors)."""
    parents = []
    seen_ids = set()
    for li in soup.select("li.ref"):
        if not li.select_one("div.ref__title, ul.ref__authors, span.ref__series"):
            continue
        parent = li.find_parent(["ol", "ul"])
        if parent is not None and id(parent) not in seen_ids:
            seen_ids.add(id(parent))
            parents.append(parent)
    if not parents:
        return {}
    items = [li for parent in parents for li in parent.find_all("li", recursive=False)
             if "ref" in (li.get("class") or [])]
    if not items:
        return {}
    refs = []
    for li in items:
        linked_doi = _linked_doi(li) or _first_doi_href(li) or _fallback_linkout_doi(li)
        li_copy = copy.copy(li)
        for tag in li_copy.select(
            "ul.ref__links, div.ref__links, div.ref__actions, div.ref__controls, "
            'a.google-scholar, a[title="View in Article"], span.off-screen, span.sr-only'
        ):
            tag.decompose()
        for ul in list(li_copy.find_all(["ul", "div"])):
            cls = " ".join(ul.get("class") or []).lower()
            if "link" in cls or "action" in cls or "tool" in cls:
                ul.decompose()
            elif ul.name == "ul" and "ref__authors" not in cls and ul.find("a", href=re.compile(r"linkout|scholar\.google", re.I)):
                ul.decompose()
        for blk in li_copy.find_all(["div", "li", "ul", "a"]):
            blk.append(" ")
        raw = squash(li_copy.get_text())
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items),
            "references_structured": True}


# DovePress: <p class="$reftext" id="cit0001"><a href="#ref-cit0001" name="cit0001">1.</a> ...</p>
def dovepress_back_matter(soup):
    """Reference list from DovePress fulltext pages (<p class="$reftext" id="cit...">)."""
    items = [
        p for p in soup.find_all("p", id=True)
        if (p.get("id") or "").lower().startswith("cit") and "$reftext" in (p.get("class") or [])
    ]
    if not items:
        return {}
    refs, labels = [], []
    for p in items:
        linked_doi = _first_doi_href(p)
        p_copy = copy.copy(p)
        lead_a = p_copy.find("a", attrs={"name": p.get("id")}) or p_copy.find("a", href=re.compile(r"^#ref-cit", re.I))
        if lead_a is not None:
            labels.append(lead_a.get_text(strip=True))
            lead_a.decompose()
        else:
            labels.append(None)
        raw = squash(p_copy.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if labels[-1] is None and (m := _TYPED_NUMBER.match(raw)):
            labels[-1] = m.group(1)
            raw = raw[m.end():].strip()
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
            "references_structured": True}


# SCIRP: table rows with <a id="refN" name="refN"> in the second <td> and [N] in the first <td>.
_SCIRP_REF_ID = re.compile(r"^ref(\d+)$")
_SCIRP_LINK_TEXTS = frozenset({"crossref", "pubmed", "google scholar", "citation", "has been cited by"})


def scirp_back_matter(soup):
    """Reference list from SCIRP article pages (<table><tr><td>[N]</td><td><a id="refN">...</td></tr>)."""
    rows, seen = [], set()
    for a in soup.select('td a[id^="ref"]'):
        if not _SCIRP_REF_ID.match(a.get("id") or ""):
            continue
        tr = a.find_parent("tr")
        if tr is not None and id(tr) not in seen:
            seen.add(id(tr))
            rows.append(tr)
    if not rows:
        return {}
    refs, labels = [], []
    for tr in rows:
        tds = tr.find_all("td", recursive=False)
        if len(tds) < 2:
            continue
        lbl = squash(tds[0].get_text())
        labels.append(lbl)
        body_td = tds[1]
        linked_doi = _first_doi_href(body_td)
        td_copy = copy.copy(body_td)
        for a in list(td_copy.find_all("a")):
            t = squash(a.get_text()).lower().strip("[]()")
            if t in _SCIRP_LINK_TEXTS or t.startswith("has been cited"):
                a.decompose()
        raw = _EMPTY_BRACKETS.sub("", squash(td_copy.get_text(" "))).strip()
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(rows) and _numbering_whole(labels),
            "references_structured": True}


# eLife: <section id="references"> ... <li class="reference-list__item">, plus structured Funding section
def elife_back_matter(soup):
    """Reference list and structured Funding section from eLife article pages."""
    out = {}
    for h3 in soup.select("h3.article-section__header_text"):
        if squash(h3.get_text()).lower() == "funding":
            hdr = h3.find_parent("header")
            body = hdr.find_next_sibling("div", class_="article-section__body") if hdr else None
            if body is not None:
                lines = []
                for sub in body.select("section.article-section"):
                    h4 = sub.select_one("h4.article-section__header_text")
                    if h4 and (t := squash(h4.get_text(" "))):
                        lines.append(t)
                    for li in sub.select("ul.list > li"):
                        if t := squash(li.get_text(" ")):
                            lines.append(t)
                for p in body.find_all("p", recursive=False):
                    if t := squash(p.get_text(" ")):
                        lines.append(t)
                if lines:
                    out["funding_statement"] = "\n".join(lines)
                    break
    sec = soup.select_one("section#references")
    if sec is None:
        return out
    items = sec.select("li.reference-list__item")
    if not items:
        return out
    refs = []
    for li in items:
        linked_doi = _first_doi_href(li)
        li_copy = copy.copy(li)
        for authors_ol in li_copy.select("ol.reference__authors_list"):
            names = [squash(a.get_text()) for a in authors_ol.select("li.reference__author") if squash(a.get_text())]
            authors_ol.replace_with(", ".join(names) + " ")
        for doi_span in li_copy.select("span.reference__doi, ul.reference__abstracts"):
            for a in list(doi_span.find_all("a")):
                t = squash(a.get_text()).lower()
                if t in ("google scholar", "pubmed", "crossref", "pubmed central"):
                    a.decompose()
            if not squash(doi_span.get_text()):
                doi_span.decompose()
        raw = squash(li_copy.get_text(" "))
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if refs:
        out["references"] = refs
        out["references_complete"] = len(refs) == len(items)
        out["references_structured"] = True
    return out


# Korean XML / JATS journals: <div class="ref-item"><span class="ref-data">...</span></div>
# or <div class="ref_layer" name="jats-ref-pub">...</div>
_KR_LINK_TEXTS = frozenset({"pubmed", "crossref", "google scholar", "article", "pmc", "kci", "koreamed", "synapse"})


def korean_jats_ref_back_matter(soup):
    """Reference list from Korean JATS article pages (div.ref-item or div.ref_layer[name=jats-ref-pub])."""
    items = [d for d in soup.select("div.ref-item") if d.select_one("span.ref-data")]
    mode = "ref-item"
    if not items:
        items = soup.select('div.ref_layer[name="jats-ref-pub"]')
        mode = "ref-layer"
    if not items:
        return {}
    refs, labels = [], []
    for item in items:
        linked_doi = _first_doi_href(item)
        src = item.select_one("span.ref-data") if mode == "ref-item" else item
        if src is None:
            continue
        src_copy = copy.copy(src)
        for a in list(src_copy.find_all("a")):
            t = squash(a.get_text()).lower().strip("[]()")
            if t in _KR_LINK_TEXTS:
                a.decompose()
        raw = _EMPTY_BRACKETS.sub("", squash(src_copy.get_text(" "))).strip()
        mnum = _LEADING_NUMBER.match(raw)
        labels.append(mnum.group(1) if mnum else None)
        if mnum:
            raw = raw[mnum.end():].strip()
        raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
        if raw:
            refs.append({"raw": raw, "doi": _pick_doi(linked_doi, _printed_doi(raw))})
    if not refs:
        return {}
    return {"references": refs, "references_complete": len(refs) == len(items) and _numbering_whole(labels),
            "references_structured": True}


# Research Square __NEXT_DATA__ fulltext sections (when rendered _fulltext-content DOM is absent).
def research_square_next_back_matter(lp_content):
    """References, acknowledgments, and funding statement from Research Square's __NEXT_DATA__ JSON fulltext."""
    import json
    from bs4 import BeautifulSoup as _BS
    text = lp_content.decode("utf-8", errors="ignore") if isinstance(lp_content, (bytes, bytearray)) else lp_content
    m = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', text, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except Exception:
        return {}
    ft = ((data.get("props") or {}).get("pageProps") or {}).get("initialData", {}).get("fulltext")
    if not isinstance(ft, list):
        return {}
    out = {}
    for sec in ft:
        if not isinstance(sec, dict):
            continue
        hl = squash(sec.get("header") or "").lower()
        content = sec.get("content") or ""
        if not content:
            continue
        if hl in ("references", "reference") and "references" not in out:
            frag = _BS(content, "lxml")
            ol_lis = frag.select("ol > li")
            ps = [p for p in frag.find_all("p") if squash(p.get_text())]
            refs, comp = [], False
            if ol_lis:
                for li in ol_lis:
                    txt = squash(li.get_text())
                    if txt:
                        refs.append({"raw": txt, "doi": _pick_doi(_first_doi_href(li), _printed_doi(txt))})
                comp = len(refs) == len(ol_lis)
            elif ps:
                labels = []
                for p in ps:
                    txt = squash(p.get_text())
                    mnum = _LEADING_NUMBER.match(txt)
                    labels.append(mnum.group(1) if mnum else None)
                    if mnum:
                        txt = txt[mnum.end():].strip()
                    if txt:
                        refs.append({"raw": txt, "doi": _pick_doi(_first_doi_href(p), _printed_doi(txt))})
                comp = len(refs) == len(ps) and _numbering_whole(labels)
            if refs:
                out["references"] = refs
                out["references_complete"] = comp
                out["references_structured"] = True
        elif _RS_ACK_HEAD.match(hl) and "acknowledgments" not in out:
            frag = _BS(content, "lxml")
            if txt := squash(frag.get_text(" ")):
                out["acknowledgments"] = txt
        elif _RS_FUND_HEAD.match(hl) and "funding_statement" not in out:
            frag = _BS(content, "lxml")
            if txt := squash(frag.get_text(" ")):
                out["funding_statement"] = txt
        elif "declar" in hl:
            frag = _BS(content, "lxml")
            body = frag.body or frag
            mode = None
            buckets = {"acknowledgments": [], "funding_statement": []}
            for ch in body.children:
                if not getattr(ch, "name", None):
                    continue
                txt = squash(ch.get_text(" "))
                if not txt:
                    continue
                if ch.name in ("h1", "h2", "h3", "h4"):
                    if _RS_ACK_HEAD.match(txt):
                        mode = "acknowledgments"
                    elif _RS_FUND_HEAD.match(txt):
                        mode = "funding_statement"
                    else:
                        mode = None
                    continue
                if _RS_ACK_HEAD.match(txt):
                    mode = "acknowledgments"
                    continue
                if _RS_FUND_HEAD.match(txt):
                    mode = "funding_statement"
                    continue
                if m := _RS_INLINE_ACK.match(txt):
                    buckets["acknowledgments"].append(m.group(1).strip())
                    mode = None
                    continue
                if m := _RS_INLINE_FUND.match(txt):
                    buckets["funding_statement"].append(m.group(1).strip())
                    mode = None
                    continue
                if _RS_DECL_SUBHEADING.match(txt) or (
                    ch.find("strong") and squash(ch.find("strong").get_text(" ")) == txt and len(txt) < 70
                ):
                    mode = None
                    continue
                if mode:
                    buckets[mode].append(txt)
            for k, vals in buckets.items():
                if vals and k not in out:
                    out[k] = " ".join(vals)
    return out


# Generic visible reference list reader for independent journals and tail/repository pages where no dedicated
# platform reader matched. Strictly guarded to protect references_safe.
_GENERIC_REF_EXCLUDE_HOSTS = (
    b"cambridge.org", b"openedition.org", b"cairn.info", b"scientific.net", b"sciencedirect.com",
    b"ieee.org", b"jstor.org", b"tandfonline.com", b"wiley.com", b"sagepub.com", b"springer.com",
    b"nature.com", b"biomedcentral.com", b"oup.com", b"iop.org", b"rsc.org", b"acs.org", b"bmj.com",
    b"lww.com", b"thieme-connect", b"karger.com", b"frontiersin.org", b"mdpi.com", b"plos.org",
    b"degruyter", b"brill.com", b"worldscientific.com", b"acm.org", b"jamanetwork.com", b"aip.org",
    b"aps.org", b"arxiv.org", b"biorxiv.org", b"medrxiv.org", b"ssrn.com", b"jstage.jst.go.jp",
    b"figshare.com", b"zenodo.org", b"github.com", b"f1000research.com", b"hrbopenresearch.org",
    b"pubmed.ncbi.nlm.nih.gov", b"ekb.eg",
)
_GENERIC_REF_HEADING = re.compile(
    r"^(?:references(?:\s+cited)?|reference|bibliography|literature\s+cited|works\s+cited|"
    r"refer[êe]ncias(?:\s+bibliogr[áa]ficas)?|bibliograf[íi]a|literatura\s+citada|"
    r"bibliographie|literatur(?:verzeichnis)?|список\s+(?:литературы|источников)|литература|kaynak(?:ça|lar))\s*:?$",
    re.I,
)
_GENERIC_TRUNCATION = re.compile(
    r"\b(?:show\s+more|load\s+more|view\s+all|see\s+all|references\s+are\s+loading|"
    r"log\s+in\s+to\s+view|sign\s+in\s+to\s+view|purchase\s+access|more\s+references|"
    r"selected\s+references|may\s+not\s+be\s+(?:the\s+)?complete)\b",
    re.I,
)
_GENERIC_STOP_HEADING = re.compile(
    r"^(?:cited\s+by|related\s+articles?|recommended|comments?|about\s+the\s+authors?|"
    r"acknowledg|funding|conflict|competing|supplementary|appendix|figure|table|author\s+contrib|"
    r"copyright|license|share|metrics|article\s+info|keywords|download)",
    re.I,
)
_GENERIC_LINK_LABELS = frozenset({
    "crossref", "pubmed", "google scholar", "medline", "scopus", "pmc", "article", "full text", "cas", "isi", "ads",
})


def _clean_generic_ref_item(tag):
    linked_doi = _first_doi_href(tag)
    tag_copy = copy.copy(tag)
    for bad in tag_copy.select("span.off-screen, span.sr-only, span.numbering, span.ref-num, i.fa, a.tt"):
        bad.decompose()
    for a in list(tag_copy.find_all("a")):
        t = squash(a.get_text()).lower().strip("[]()")
        if t in _GENERIC_LINK_LABELS:
            a.decompose()
    raw = _EMPTY_BRACKETS.sub("", squash(tag_copy.get_text(" "))).strip()
    raw = re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", raw))
    return raw, linked_doi


def _page_own_host_bytes(soup, resolved_url=None):
    """Bytes representing only this page's own host/URL metadata (not outbound links inside body citations)."""
    urls = []
    if resolved_url:
        urls.append(str(resolved_url).lower())
    for link in soup.find_all("link", rel=lambda r: r and "canonical" in (r if isinstance(r, list) else [r])):
        if href := link.get("href"):
            urls.append(href.lower())
    for m in soup.find_all("meta", attrs={"property": "og:url"}):
        if c := m.get("content"):
            urls.append(c.lower())
    for name in ("citation_abstract_html_url", "citation_fulltext_html_url", "citation_pdf_url", "citation_public_url"):
        for m in soup.find_all("meta", attrs={"name": name}):
            if c := m.get("content"):
                urls.append(c.lower())
    if urls:
        return " ".join(urls).encode("utf-8", errors="ignore")
    if soup.head:
        return str(soup.head)[:15000].lower().encode("utf-8", errors="ignore")
    return b""


def generic_visible_references(soup, lp_content, resolved_url=None):
    """Visible reference list (<ol> or <ul>) under a clear References heading or reflist class."""
    raw_bytes = lp_content if isinstance(lp_content, (bytes, bytearray)) else lp_content.encode("utf-8", errors="ignore")
    raw_lower = raw_bytes.lower()
    if resolved_url and "#referee-response-" in str(resolved_url).lower():
        return {}
    own_host = _page_own_host_bytes(soup, resolved_url)
    # Allow explicit InvenioRDM #references-panel lists even on excluded repository hosts (e.g. Zenodo).
    invenio_panel = soup.select_one("#references-panel ul, #references-panel ol")
    if invenio_panel is None and any(h in own_host for h in _GENERIC_REF_EXCLUDE_HOSTS):
        return {}
    if b"bepress_citation_" in raw_lower and b"drupal" in raw_lower:
        return {}

    container, items = None, []
    # 1. Explicit list with a clear reference-list class or container
    for lst in soup.select(
        "ol.reflist, ol.references-list, ol.references, ol.ref-list, "
        "ul.references, ul.reflist, ul.references-list, ul.article-references, "
        "div.article-citations ul, div.article-citations ol, "
        "div#ref > ol, #references-panel ul, #references-panel ol"
    ):
        lis = lst.find_all("li", recursive=False)
        if len(lis) >= 2:
            start = (lst.get("start") or "").strip()
            if start and start != "1":
                continue
            container, items = lst, lis
            break

    # 1b. CSL bibliography entries inside an explicit references/citation container (e.g. Scholastica
    # <citation><div class="csl-entry">). Deliberately avoids bare .csl-bib-body, which OJS uses for
    # multi-format "How to Cite" self-citation widgets.
    if not items and raw_has(lp_content, "csl-entry"):
        csl = [
            d for d in soup.select("citation div.csl-entry, .references div.csl-entry, #references div.csl-entry")
            if not _in_navigation(d)
        ]
        if len(csl) >= 2:
            container, items = csl[0].parent, csl

    # 1c. Explicit structured non-list reference blocks (JATS div.ref > div.element-citation,
    # div.ref-list > div.ref, section#references div.c-footnote)
    if not items:
        for sel in ("div.ref > div.element-citation", "div.ref-list > div.ref", "section#references div.c-footnote"):
            found_divs = [d for d in soup.select(sel) if not _in_navigation(d)]
            if len(found_divs) >= 2:
                container, items = found_divs[0].parent, found_divs
                break

    # 2. Clean References heading followed by <ol> or <ul>
    if not items:
        for hdr in soup.find_all(["h1", "h2", "h3", "h4", "h5", "summary", "th", "td", "p", "div"]):
            if hdr.name in ("p", "div"):
                if hdr.find(["p", "div", "ol", "ul", "table"]):
                    continue
                if hdr.name == "p" and not hdr.find(["b", "strong"]):
                    continue
                if hdr.name == "div" and not hdr.find(["b", "strong", "span"]):
                    continue
            htxt = squash(hdr.get_text(" "))
            if not htxt or len(htxt) > 45 or not _GENERIC_REF_HEADING.match(htxt):
                continue
            if hdr.name in ("th", "td"):
                sib = hdr.find_next_sibling("td")
                if sib and (lst := sib.find(["ol", "ul"])):
                    lis = lst.find_all("li", recursive=False)
                    if len(lis) >= 2:
                        container, items = lst, lis
                        break
                continue
            cur = hdr.find_next_sibling()
            if (cur is None or cur.name == "hr") and hdr.parent is not None and squash(hdr.parent.get_text(" ")) == htxt:
                cur = hdr.parent.find_next_sibling()
            # Skip empty separator elements (<p></p>, <br>, <hr>) between heading and list
            while cur is not None and (cur.name in ("br", "hr") or (cur.name == "p" and not squash(cur.get_text(" ")))):
                cur = cur.find_next_sibling()
            # Unwrap a single wrapper div right after heading (e.g. <h2>Reference</h2><div><ol class="reflist">)
            if cur is not None and cur.name == "div" and not cur.find(["h1", "h2", "h3", "h4"]):
                if (inner_lst := cur.find(["ol", "ul"])) and len(inner_lst.find_all("li", recursive=False)) >= 2:
                    start = (inner_lst.get("start") or "").strip()
                    if not start or start == "1":
                        container, items = inner_lst, inner_lst.find_all("li", recursive=False)
                        break
            if cur is not None and cur.name in ("ol", "ul"):
                start = (cur.get("start") or "").strip()
                lis = cur.find_all("li", recursive=False)
                if len(lis) >= 2 and (not start or start == "1"):
                    container, items = cur, lis
                    break

    if not items or len(items) < 2:
        return {}

    # Reject if container, its preceding section header/intro, or its immediate next sibling mentions truncation
    check_text = squash(container.get_text(" "))[:400] if container is not None else ""
    if _GENERIC_TRUNCATION.search(check_text):
        return {}
    if container is not None:
        prev_sib = container.find_previous_sibling()
        if prev_sib is not None and _GENERIC_TRUNCATION.search(squash(prev_sib.get_text(" "))[:200]):
            return {}
        if container.parent is not None and container.parent.name in ("section", "div"):
            p_prev = container.parent.find_previous_sibling(["h1", "h2", "h3", "h4", "p"])
            if p_prev is not None and _GENERIC_TRUNCATION.search(squash(p_prev.get_text(" "))[:200]):
                return {}
        nxt = container.find_next_sibling()
        if nxt is not None and _GENERIC_TRUNCATION.search(squash(nxt.get_text(" "))[:200]):
            return {}

    raw_texts, linked_dois = [], []
    orig_enc = (getattr(soup, "original_encoding", None) or "").lower()
    fix_mojibake = bool(orig_enc and orig_enc not in ("utf-8", "utf8", "ascii"))
    if fix_mojibake:
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            fix_mojibake = False
    for it in items:
        raw, ldoi = _clean_generic_ref_item(it)
        if raw and fix_mojibake:
            try:
                raw = raw.encode(orig_enc).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError, LookupError):
                pass
        if raw:
            raw_texts.append(raw)
            linked_dois.append(ldoi)
    if len(raw_texts) != len(items) or len(raw_texts) < 2:
        return {}

    cleaned_texts, numbered = _without_list_numbers(raw_texts)
    if not numbered:
        return {}
    if _has_broken_entry(cleaned_texts) or _has_mid_title_break(cleaned_texts):
        return {}
    if any(_MERGED_AUTHOR_YEAR.search(t) for t in cleaned_texts):
        return {}
    undated = sum(not _YEAR.search(t) for t in cleaned_texts)
    if undated > 0.35 * len(cleaned_texts) and len(cleaned_texts) >= 4:
        return {}
    if sum(len(t) < 20 for t in cleaned_texts) > 0.2 * len(cleaned_texts):
        return {}

    refs = [{"raw": t, "doi": _pick_doi(ldoi, _printed_doi(t))} for t, ldoi in zip(cleaned_texts, linked_dois)]
    return {"references": refs, "references_complete": True, "references_structured": True}


def doiserbia_back_matter(soup):
    """Reference list from doiSerbia article pages (<div id="RptRef"> with entries separated by <hr>)."""
    box = soup.find(id="RptRef")
    if box is None:
        return {}
    chunks, cur = [], []
    for child in box.children:
        if getattr(child, "name", None) == "hr":
            txt = squash(" ".join(cur))
            if txt:
                chunks.append(txt)
            cur = []
        else:
            t = child.get_text(" ") if hasattr(child, "get_text") else str(child)
            if t:
                cur.append(t)
    tail = squash(" ".join(cur))
    if tail:
        chunks.append(tail)
    if len(chunks) < 2:
        return {}
    cleaned, numbered = _without_list_numbers(chunks)
    if not numbered:
        return {}
    refs = [{"raw": t, "doi": _printed_doi(t)} for t in cleaned]
    return {"references": refs, "references_complete": True, "references_structured": True}


def aerzteblatt_back_matter(soup, lp_content=b""):
    """Reference list from Deutsches Aerzteblatt archive pages (div.literaturMouseOver div.archiveLitLayer div.txt)."""
    nodes = soup.select("div.literaturMouseOver div.archiveLitLayer div.txt")
    if not nodes:
        return {}
    orig_enc = (getattr(soup, "original_encoding", None) or "").lower()
    raw_bytes = lp_content if isinstance(lp_content, (bytes, bytearray)) else lp_content.encode("utf-8", errors="ignore")
    fix_mojibake = bool(orig_enc and orig_enc not in ("utf-8", "utf8", "ascii"))
    if fix_mojibake:
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            fix_mojibake = False
    refs = []
    for node in nodes:
        ldoi = _first_doi_href(node)
        txt = squash(node.get_text(" "))
        if txt and fix_mojibake:
            try:
                txt = txt.encode(orig_enc).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError, LookupError):
                pass
        if txt:
            refs.append({"raw": txt, "doi": _pick_doi(ldoi, _printed_doi(txt))})
    if not refs or len(refs) != len(nodes):
        return {}
    return {"references": refs, "references_complete": True, "references_structured": True}


_CYBER_REF_HEAD = re.compile(r"^(?:литература|список\s+(?:литературы|источников)|references?)\s*:?$", re.I)


def cyberleninka_back_matter(soup):
    """Numbered reference list printed at the end of CyberLeninka's OCR fulltext (<div class="ocr"><p>)."""
    ocr = soup.select_one("div.ocr")
    if ocr is None:
        return {}
    ps = [squash(p.get_text(" ")) for p in ocr.find_all("p")]
    ps = [t for t in ps if t]
    head_idx = None
    for i in range(len(ps) - 1, -1, -1):
        if _CYBER_REF_HEAD.match(ps[i]):
            head_idx = i
            break
    if head_idx is None:
        return {}
    tail = ps[head_idx + 1:]
    if len(tail) < 3:
        return {}
    nums = [m.group(1) if (m := _TYPED_NUMBER.match(t)) else None for t in tail]
    if None in nums or not _numbering_whole(nums):
        return {}
    refs = []
    for t in tail:
        raw = _TYPED_NUMBER.sub("", t, count=1).strip()
        if raw:
            refs.append({"raw": raw, "doi": _printed_doi(raw)})
    if len(refs) != len(tail):
        return {}
    return {"references": refs, "references_complete": True, "references_structured": True}


_PAREN_NUM_SPLIT = re.compile(r"(?:^|(?<=[\s.。]))\((\d{1,3})\)\s+")


def magtech_jauthor_back_matter(soup):
    """Legacy Chinese journal reference table (<td class="J_author">) with numbered rows or (1)...(N) text."""
    td = soup.select_one("td.J_author")
    if td is None:
        return {}
    chunks = []
    for child in td.children:
        t = squash(child.get_text(" ") if hasattr(child, "get_text") else str(child))
        if t:
            chunks.append(t)
    if len(chunks) >= 3:
        nums = [m.group(1) if (m := _TYPED_NUMBER.match(t)) else None for t in chunks]
        if None not in nums and _numbering_whole(nums):
            refs = [{"raw": _TYPED_NUMBER.sub("", t, count=1).strip(), "doi": _printed_doi(t)} for t in chunks]
            return {"references": refs, "references_complete": True, "references_structured": True}
    txt = squash(td.get_text(" "))
    if not txt:
        return {}
    matches = list(_PAREN_NUM_SPLIT.finditer(txt))
    if len(matches) >= 3:
        nums = [m.group(1) for m in matches]
        if _numbering_whole(nums):
            refs = []
            for idx, m in enumerate(matches):
                end = matches[idx + 1].start() if idx + 1 < len(matches) else len(txt)
                raw = txt[m.end():end].strip()
                if raw:
                    refs.append({"raw": raw, "doi": _printed_doi(raw)})
            if len(refs) == len(matches):
                return {"references": refs, "references_complete": True, "references_structured": True}
    return {}


# Funding notes (#2630): where a page prints who funded the work outside any "Funding" heading. Older articles carry it
# as a first-page footnote ("Supported by PHS grant AM 10951-01"), newer ones as a run-in label ("Funding: ...",
# "Financial support and sponsorship: Nil."). Measured on a seeded sample of pages whose work has no funder: ~2.2M
# works name a funder only this way (ScienceDirect, Atypon, Springer, Silverchair, LWW; #2630 EXPLORE § 1).
# Each template's note blocks: ScienceDirect's footnotes; Wiley's header notes; Atypon's core and NLM footnote groups;
# HighWire's footnote list; Springer Nature's "Additional information"; LWW's author notes; Silverchair's footnotes;
# SciELO's footnote lists.
_NOTE_BLOCKS = (
    "div.Footnotes dd, div.footnotes dd, div.header-note-content, div.core-footnotes, div.core-author-notes, "
    "div.core-authors-notes, section.core-authors-notes, div.fn-group, div.fnGroup, ul.foot-notes, div.artice-notes, "
    "div.article-notes, #additional-information-content, div.ejp-article-authors-info-holder, div.footnote, "
    "div.summation-section, ul.articleFootnotes, ul.footnote, div.author-notes, div.authorNotes, "
    "div.article-header__info__body, ul.refList.footnote, section.article-info section")
_NOTE_UNITS = ["p", "li", "dd"]
# A sentence that says who funded the work: a funding verb after an auxiliary ("This work was partly supported by"), or
# a note's usual openings ("Supported in part by", "Partially supported by the NSF", "Aided by grants from", "with
# grants from"), in English, Portuguese and Spanish. Not a funding verb in a relative clause: "continue in the project
# funded by ..." says who funds another project.
_NOTE_FUNDING = re.compile(
    r"\b(?:was|were|is|are|been|being|be)\s+(?:[\w,-]+\s+){0,3}?(?:supported|funded|sponsored|financed|aided|"
    r"subsidi[sz]ed)\b|^(?:[\w.,-]+\s+){0,3}?(?:supported|funded|sponsored|financed|aided)\b|"
    r"\b(?:has|have|had)\s+(?:also\s+)?received\s+(?:research\s+)?funding\s+from\b|"
    r"\breceives\s+(?:financial\s+)?support\s+from\b|"
    r"\bsupported\s+(?:this|the)\s+(?:research|study|work)\b|"
    r"\bfunding\b.{0,60}\b(?:was|were|is|has been) (?:provided|received|obtained)\b|"
    r"\b(?:aided|assisted) by (?:a |the )?(?:[\w.-]+ ){0,3}grants?\b|"
    r"\b(?:with|by|under|through) (?:a |an |the )?(?:[\w.-]+ ){0,3}(?:grants?|fellowships?)(?: [\w./-]+)? (?:from|of)\b|"
    r"\bfinancial(?:ly)? support(?:ed)?\b|\bfinancial assistance (?:from|of)\b|"
    r"\b(?:financiad|subvencionad|patrocinad|subsidiad)[oa]s? (?:por|pel[oa]s?)\b|"
    r"\bapoio (?:financeiro )?(?:d[aoe]s?|pel[oa]s?)\b|\bcon (?:el )?(?:apoyo|financiamiento|financiación)\b", re.I)
# ... and names who paid: a funder's kind of name, a grant or an acronym. An endnote's "This view is supported by Smith
# (1990)" or "no financial aid is provided to flood victims" is not a funding note.
_FUNDER_WORD = re.compile(
    r"\b(?:grants?|funds?|funding|foundations?|councils?|ministry|ministerio|minist[eè]re|agency|agencies|programm?e?s?|"
    r"institutes?|institutions?|national|federal|government|governo|gobierno|departments?|office|universit(?:y|ies|é|à|ad|ade)|"
    r"trust|society|association|academy|award|fellowships?|scholarships?|contracts?|projects?|commission|company|"
    r"corporation|corp|inc|ltd|gmbh|ag|plc|llc|laboratories|service|bureau|hospitals?|clinic|cent(?:er|re)s?|"
    r"fundaç[aã]o|fundaci[oó]n|fondation|fondazione|fonds|stiftung|forschungsgemeinschaft|ministerium|conselho|"
    r"consejo|cnpq|capes|fapesp|fapemig|conacyt|conicet|nih|nsf|nsfc|usphs|phs|dfg|erc|eu)\b|"
    r"(?-i:\b[A-Z][A-Z.]+[A-Z]\b|\b[A-Z]{2,}[A-Z0-9-]*\b)", re.I)
_NO_FUNDING = re.compile(  # in a note, a sentence saying there was none is not a funding note
    r"\bno (?:[\w-]+ ){0,3}(?:funding|financial support|grants?|funds|sponsorship)\b|\bnot (?:[\w-]+ ){0,2}"
    r"(?:funded|supported|sponsored)\b|\bwithout (?:any )?(?:[\w-]+ )?(?:funding|financial support)\b", re.I)
# A paragraph that opens with a funding label, run in ("Funding: ...", "Funding/Support: ...", "Foundation item: ...")
_FUNDING_LABEL = re.compile(
    r"^(?:(?:study |research )?funding(?:/support| information| sources?(?: for the study)?| statements?| and support)?|"
    r"financial support(?: and sponsorship)?|grant support|commercial support|sources? of (?:financial )?(?:funding|support)|support|"
    r"foundation items?|fund(?:ing)? projects?|financiamento|financiaci[oó]n|financiamiento|"
    r"fuentes? de financiaci[oó]n|financement|при\s+поддержке|финансирование|基金项目|institucion[aá]ln[ií]\s+podpora)\s*[:.：]\s*", re.I)
# ... or a note that opens with its label and no colon (BMJ's footnotes: "Funding The R L Gardner Cancer Research Fund")
_NOTE_LABEL = re.compile(r"^(?i:funding|financial support|grant support|sources? of (?:funding|support)|financiamento)\s+(?=[A-Z])")
# A disclosure block lists each author's interests ("Research Funding: Roche (Inst)", ASCO): COI, never the work's funding
_DISCLOSURE_BLOCK = re.compile(r"disclos|conflict|competing|\bcoi\b", re.I)
_LABEL_WORDS = (
    "unding", "UNDING", "upport", "UPPORT", "oundation item", "inanc", "INANC",
    "При поддержке", "при поддержке", "Финансирование", "基金项目", "podpora",
)
_NOTE_WORDS = ("upport", "UPPORT", "unded", "ponsor", "inanc", "ided by", "rant", "apoio", "apoyo", "funding", "Funding")
# a class string every _NOTE_BLOCKS selector needs: no page without one of them has a note block
_NOTE_MARKUP = ("ootnote", "oot-note", "note-content", "uthor-notes", "uthors-notes", "uthorNotes", "fn-group",
                "fnGroup", "rtice-notes", "rticle-notes", "additional-information-content",
                "ejp-article-authors-info-holder", "summation-section", "article-header__info",
                "refList", "article-info")
_TITLE_CLASSES = {"title", "sec-title", "section-title", "author-information-subsection-header", "ipubw-h2", "E-Title1"}

_NOTE_MARK = re.compile(r"^(?:(?:foot)?notes?\b\s*:?\s*)?(?:(?:\d{1,2}|[*†‡§¶#☆✝]+)\s+)?(?=\S)", re.I)
# one word after a label is a glossary or a widget ("Funding: Foundation" on an encyclopedia entry), unless it is an
# acronym ("Funding: JDRF"), a company's run-together name ("GlaxoSmithKline.") or says there was none ("Nil.")
_ONE_WORD_OK = re.compile(r"^(?:[A-Z][A-Z0-9&-]{1,15}|[A-Z][a-z]+(?:[A-Z][a-z]*)+|(?i:nil|none|n/?a|yok))\.?$")
_NUMBER_ABBREVIATION = re.compile(r"\b(?:no|nos|nr|grant)\.$", re.I)  # "project no. B81-21X-4803-6A"
_FUNDERS_ROLE_SENT = re.compile(
    r"\b(?:funders?|sponsors?)\b.{0,40}\b(?:no|any) role\b|"
    r"\bauthors? (?:were|was|are) (?:solely )?responsible for (?:the )?(?:design|conduct|writing|content)",
    re.I,
)
_EXPLICIT_NO_FUNDING_NOTE = re.compile(
    r"^(?:no funding(?: was received| support was received)?\b|"
    r"the authors? (?:received|declared|report(?:ed)?) no (?:specific )?(?:funding|financial support)\b)",
    re.I,
)


def _statement_after_label(text, label):
    rest = text[label.end():].strip()
    if len(rest) < 3 or (" " not in rest and not _ONE_WORD_OK.match(rest)):
        return None
    return rest


def _title_label(tag):
    """A <div>/<span>/<p> a template uses as a section label ("<div class="title">Funding</div>", Silverchair/ACS)."""
    return tag.name in ("div", "span", "p") and any(c in _TITLE_CLASSES for c in tag.get("class") or [])


def _is_note_unit(tag):
    return tag.name in _NOTE_UNITS or (tag.name == "div" and tag.get("role") == "paragraph")


_NO_SPACE_COI_BREAK = re.compile(
    r"(?<=[A-Za-z0-9]\.)(?=(?:The\s+authors?|Authors?|Conflicts?|Competing|Disclosures?)\b)"
)
_EXPLICIT_THANKS_NOTE = re.compile(
    r"^(?:Accepted by [^.]+\.\s+)?(?:The authors?|We|I)\s+(?:would like to\s+|wish to\s+|also\s+|gratefully\s+|sincerely\s+)?"
    r"(?:thank|express (?:our |their )?gratitude to|are grateful to)\b",
    re.I,
)


def _note_units(block):
    """A note block's paragraphs: its <p>, <li>, <dd> or <div role="paragraph"> items, else its own text, without a
    leading "Notes" heading or note mark ("Notes 1 Supported by PHS grant ...", "† This work ...")."""
    units = block.find_all(_is_note_unit)
    units = [u for u in units if not u.find(_is_note_unit)] or [block]
    out = []
    for u in units:
        if text := squash(u.get_text(" ")):
            text = re.sub(r"\s+([,.;:])", r"\1", _NOTE_MARK.sub("", text))
            out.append(text)
    return out


def _note_sentences(paragraph):
    """_sentences, without breaking after a lower-case "no." before a grant number, and splitting run-together COI."""
    paragraph = _NO_SPACE_COI_BREAK.sub(" ", paragraph)
    out = []
    for part in _sentences(paragraph):
        if out and _NUMBER_ABBREVIATION.search(out[-1]):
            out[-1] += " " + part
        else:
            out.append(part)
    return out


# a note that opens with its funding verb and names the payer right after "by" ("Supported by Novartis Pharma AG",
# "Supported in part by an investigator-initiated grant from Wyeth")
_OPENS_BY_NAME = re.compile(
    r"^(?:(?:partially|partly|research|financially|generously|also)\s+)?(?:supported|funded|"
    r"sponsored|financed|aided)\s+(?:in part |partly |partially )?by\s+"
    r"(?:(?:a|an|the)\s+(?:[\w.-]+\s+){0,3}(?:grants?|fellowships?|awards?)\s+(?:from|of)\s+)?"
    r"(?:the\s+)?(?-i:[A-Z])", re.I)


def _says_funding(sentence):
    """A note sentence that says who paid for the work: a funding phrase, then a payer's kind of name or an acronym
    outside that phrase (or a name right after an opening "Supported by"); not COI and not "no funding"."""
    rest, n = _NOTE_FUNDING.subn(" ", sentence)
    return bool(n and (_FUNDER_WORD.search(rest) or _OPENS_BY_NAME.match(sentence))) and not _is_coi(sentence) \
        and not _NO_FUNDING.search(sentence)


def _funding_sentences(paragraph, allow_no_funding=False):
    """A note paragraph's sentences that say who funded the work, verbatim, or None: the whole paragraph when every
    sentence in it is about funding ("... continue in the project funded by X. Part of this work was funded by Y."). A
    paragraph that opens with a funding label is the statement whole, after its label."""
    if label := _FUNDING_LABEL.match(paragraph) or _NOTE_LABEL.match(paragraph):
        return _statement_after_label(paragraph, label)
    if allow_no_funding and _EXPLICIT_NO_FUNDING_NOTE.match(paragraph):
        return paragraph
    sentences = _note_sentences(paragraph)
    kept = [s for s in sentences if _says_funding(s)]
    if kept and all(
        s in kept
        or ((_WORK_FUNDING.search(s) or _FUNDERS_ROLE_SENT.search(s)) and not _is_coi(s) and not _NO_FUNDING.search(s))
        for s in sentences
    ):
        return paragraph
    return " ".join(kept) or None


def _labelled_paragraphs(tags):
    """Paragraphs anywhere outside navigation that open with a funding label in bold, italics or a label span
    ("<p><strong>Funding:</strong> This work ...", JAMA's "Funding/Support:", BMJ's footnote "Funding: ..."), the text
    after the label; PLOS prints its funding this way in the article information. Returns (texts, from_header_note)."""
    out, from_header_note = [], False
    for p in tags:
        if not (p.name in ("p", "li", "td") or (p.name == "div" and "sponsor" in (p.get("class") or []))):
            continue
        first = next((c for c in p.children if not (isinstance(c, str) and not c.strip())), None)
        if first is None or isinstance(first, str) or first.name not in ("strong", "b", "em", "i", "span", "label"):
            continue
        first_txt = squash(first.get_text()).rstrip(":.：")
        if not first_txt or not _FUNDING_LABEL.match(first_txt + ": "):  # the label, with or without its colon
            continue
        text = squash(p.get_text(" "))
        label = _FUNDING_LABEL.match(text) or _NOTE_LABEL.match(text)
        if label and (statement := _statement_after_label(text, label)) and not \
                _in_navigation(p) and not any(_DISCLOSURE_BLOCK.search(" ".join(
                    [a.get("id") or ""] + (a.get("class") or []))) for a in p.parents):
            out.append(statement)
            if any("header-note-content" in (a.get("class") or []) for a in p.parents):
                from_header_note = True
    return out, from_header_note


def _label_headed(tags):
    """A funding section headed by a label that is not a heading tag (Silverchair's <div class="title">Funding</div>,
    AHA's <p><strong>Sources of Funding</strong></p>): the blocks after it, up to the next heading or label, at most
    three."""
    out = []
    for label in tags:
        if label.name == "p":
            text = _bold_label(label) or (
                squash(label.get_text()) if _title_label(label) and label.find(True) is None else None
            )
        elif _title_label(label) and label.find(True) is None:
            text = squash(label.get_text())
        elif label.name in ("strong", "b") and label.parent and label.parent.name in ("section", "div"):
            text = squash(label.get_text())
        else:
            continue
        if not text or _key_for(text) != "funding_statement" or _in_navigation(label):
            continue
        paragraphs = []
        for sibling in label.find_next_siblings(limit=3):
            if sibling.name in _HEADINGS or _bold_label(sibling) or _title_label(sibling):
                break
            paragraphs += _block_text(sibling)
        if (statement := "\n".join(t for t in paragraphs if t)) and not funder_list(paragraphs):
            out.append(statement)
    return out


def funding_notes(soup, lp_content):
    """{"funding_statement": text, "acknowledgments": text} from the page's funding notes or run-in funding labels,
    each key only when found (#2630). A note that thanks someone as well as naming the funding is an acknowledgment
    ("We are grateful to ... This work was supported by ..."), whole, as the gold reads such a paragraph; its funding
    sentences come too ("thanked_funding"), for a page whose acknowledgments another reader already filled. parse.py
    uses each key only where no other reader found one, and a funding note only when the acknowledgments don't hold
    it."""
    texts, thanks, thanked_funding, labelled = [], [], [], False
    if any(raw_has(lp_content, w) for w in _LABEL_WORDS):
        # one name-set scan of the tree for both readers (find_all() with a list of names is ~15x slower)
        tags = [t for t in soup.descendants if t.name in ("div", "p", "span", "li", "td", "strong", "b")]
        if headed_texts := _label_headed(tags):
            texts, labelled = headed_texts, True
        else:
            texts, labelled = _labelled_paragraphs(tags)
        if not texts and (raw_has(lp_content, "Финансирование") or raw_has(lp_content, "podpora")):
            # Inline <br><strong>Финансирование.</strong> ... or <br><strong>Institucionální podpora</strong>: ...
            for tag in tags:
                if tag.name in ("strong", "b") and tag.parent and tag.parent.name in ("p", "div", "td"):
                    lbl_txt = squash(tag.get_text()).rstrip(":.：")
                    if lbl_txt and _FUNDING_LABEL.match(lbl_txt + ": ") and not _in_navigation(tag):
                        parts = []
                        for sib in tag.next_siblings:
                            if getattr(sib, "name", None) in ("br", "strong", "b", "h1", "h2", "h3", "h4"):
                                break
                            parts.append(sib.get_text(" ") if hasattr(sib, "get_text") else str(sib))
                        stmt = squash(" ".join(parts)).lstrip(":.： ")
                        if stmt and len(stmt) >= 3:
                            texts.append(stmt)
                            labelled = True
                            break
    _THANKS_NOTE_CLASSES = {"ejp-article-authors-info-holder", "header-note-content", "core-footnotes"}
    has_note_words = any(raw_has(lp_content, w) for w in _NOTE_WORDS)
    has_thanks_note_block = any(raw_has(lp_content, m) for m in _THANKS_NOTE_CLASSES) and any(
        raw_has(lp_content, w) for w in ("thank", "Thank", "gratitude", "grateful")
    )
    if not texts and (
        (has_note_words and any(raw_has(lp_content, m) for m in _NOTE_MARKUP)) or has_thanks_note_block
    ):
        seen = set()  # ids: a Tag hashes by its serialized markup, which re-serializes the page per ancestor
        # the selectors name article notes, so no navigation check: HighWire nests its footnotes in a "toc" pane
        for block in soup.select(_NOTE_BLOCKS):
            if any(id(parent) in seen for parent in block.parents):
                continue
            if block.name == "section" and "article-info" in (block.parent.get("class") or []):
                h3 = block.find("h3")
                if h3 is None or squash(h3.get_text()).lower() != "footnotes":
                    continue
            seen.add(id(block))
            classes = set(block.get("class") or [])
            allow_no_funding = bool(classes & {"core-footnotes", "core-authors-notes", "core-author-notes"})
            allow_thanks_only = bool(classes & _THANKS_NOTE_CLASSES)
            for paragraph in _note_units(block):
                if has_note_words and (funding := _funding_sentences(paragraph, allow_no_funding=allow_no_funding)):
                    if _THANKS.search(paragraph) and not _FUNDING_LABEL.match(paragraph):
                        thanks.append(paragraph)
                        thanked_funding.append(funding)
                    else:
                        texts.append(funding)
                elif allow_thanks_only and len(paragraph) >= 25 and _EXPLICIT_THANKS_NOTE.match(paragraph):
                    thanks.append(paragraph)
    out = {}
    if texts:
        out["funding_statement"] = "\n".join(dict.fromkeys(texts))
        if labelled:
            out["funding_labelled"] = True
    if thanks:
        out["acknowledgments"] = "\n".join(dict.fromkeys(thanks))
        if thanked_funding:
            out["thanked_funding"] = "\n".join(dict.fromkeys(thanked_funding))
    return out


_SSRN_FUNDING_RE = re.compile(
    r"(?:^|\n)\s*Funding\s+(?:declaration|statement)\s*:\s*(.+?)(?=(?:\n\s*\n|\n\s*(?:Conflict|Declaration|Competing|Ethical|Ethics|Acknowledg|Data\s+Avail|Author\s+Contrib)|\Z))",
    re.I | re.S,
)


def ssrn_back_matter(soup):
    """Extract funding statement from SSRN 'Note:' blocks ('Funding declaration: ...') or trailing
    'Funding Statement:' sections inside div.abstract-text."""
    for p in soup.select("p"):
        strong = p.find("strong")
        if strong and strong.get_text(strip=True).lower().rstrip(":") == "note":
            text = p.get_text("\n")
            m = _SSRN_FUNDING_RE.search(text)
            if m:
                stmt = squash(m.group(1))
                if stmt:
                    return {"funding_statement": stmt}
    box = soup.select_one("div.abstract-text")
    if box is not None:
        text = box.get_text("\n")
        m = _SSRN_FUNDING_RE.search(text)
        if m:
            stmt = squash(m.group(1))
            if stmt:
                return {"funding_statement": stmt}
    return {}
