"""Back matter a platform's template prints the same way on every journal it hosts (oxjob #2239 round 6): reference
lists, acknowledgments and funding statements, for parse.py to fill where the winning parser returned none (#2215's
contract: each key from the parser that won the page, else from here, else nothing).

Every reader takes the page's soup before the parsers run (some parsers change it) and returns only the keys it
found: {"references": [...], "references_complete": bool, "acknowledgments": str, "funding_statement": str}.
"""
from parseland_lib import soup_index as _sx
import copy
import html
import re
import unicodedata
from itertools import islice
from urllib.parse import unquote

from bs4 import Comment, NavigableString

from parseland_lib.publisher.parsers.utils import raw_has, raw_has_any, squash

_DOI = re.compile(r"\b(10\.\d{4,9}/\S+)")
# Where a DOI read from a text or a link stops (#2239): markup printed into the text ("...115117</li"), an encoded line
# break before the next link ("...06.005%0Ahttps://..."), a quote. Not a bare "<": old SICI DOIs carry "<0061:APG>".
# ... or a link's query ("...3760-0&casa_token=...", "...b17601&type=googlepdf", "...47733?scroll=top", #2239 round 8;
# not "&4_10": "10.1207/s15327752jpa5503&4_10" is a DOI).
_DOI_STOP = re.compile(r"</?[A-Za-z]|&lt;|%0[aAdD]|%09|[\"“”]|(?:&(?:amp;)?|\?)[A-Za-z_]\w*=")
# A SICI DOI printed with its brackets escaped twice, so the text reads "&lt;0544:RSFATT&gt;" (AMS, IntechOpen
# citation tags): the brackets belong to the DOI ("10.1175/1520-0450(1965)004<0544:RSFATT>2.0.CO;2") (#2239 round 8).
_SICI_ESCAPED = re.compile(r"&(?:amp;|#x26;|#38;)?lt;(\d+:[\w:.-]*)&(?:amp;|#x26;|#38;)?gt;")  # Hindawi: "&#x26;lt;"
_ENCODED_SPACE_END = re.compile(r"(?:%20)+$")
# a page of the cited work, not part of its DOI: ".../10.1111/j.x/abs/", ".../10.1515/9783110311075-026/html",
# "...3_17#Sec4" (a "#" alone ends SICI DOIs)
_DOI_PAGE = re.compile(r"/(?:full|abstract|abs|pdf|epdf|html)/?$|#[A-Za-z][\w.-]*$")
_GLUED_NAME = re.compile(r"(?<=\d)[A-Z][a-zà-ÿ]{2,}$")  # "...2012.11001Brini": the next reference, printed without a space
# link labels and notes printed against a DOI's last digit: "...00667-4MathSciNetzbMATH", "...108509.Epub 2020 Jun 12"
_GLUED_LABELS = re.compile(r"(?<=\d)(?:\.?(?:Epub|eCollection|MathSciNet|zbMATH|PubMed|Cross[Rr]ef|Google ?Scholar|Scopus|ADS|CAS|WoS))+$")
_CLOSERS = {")": "(", "]": "[", ">": "<"}
_SECOND_DOI = re.compile(r"(?<=.)\.?(?<!\d)10\.\d{4,9}/.*$")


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
    doi = _SECOND_DOI.sub("", doi)  # "10.1029/2006jd007938.10.1029/2006JD007938": the link and its text run together
    if printed:
        doi = _GLUED_NAME.sub("", _GLUED_LABELS.sub("", doi))
    return doi if "/" in doi and not doi.endswith(("/", "-", "_", "(")) else None


_DOI_REST = re.compile(r"(?=\S*\d)[A-Za-z0-9][\w.\-/()]*")  # "907601.", "2014.906716.", "devigilancia.2023.2"
_YEAR_ONLY = re.compile(r"(?:1[5-9]|20)\d{2}[a-z]?[.,;]?")


def _printed_doi(text):
    """The DOI a reference prints in its text, or None when the print breaks it in two ("doi.org/10.1080/13604813.
    2014.906716.", "doi:10.1177/1049909120 907601."): the rest can't be told from a following word, and half a DOI
    is another work's or nobody's (#2239). A DOI closed by a comma, or followed by the year, is whole
    (Copernicus: "https://doi.org/10.1002/qj.2297, 2014.")."""
    if not (m := _DOI.search(text or "")):
        return None
    rest = text[m.end():].strip()
    if rest and not m.group(1).endswith((",", ";")) and _DOI_REST.fullmatch(rest) and not _YEAR_ONLY.fullmatch(rest):
        return None  # one more piece and nothing after it
    return _clean_doi(m.group(1), printed=True)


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


_UNCUT_REST = re.compile(r"-|\d$")


def _paragraphs(block):
    """A section body's text, one line per paragraph (or the whole block when it has no <p>)."""
    paragraphs = [squash(p.get_text()) for p in _sx.find_all(block, "p")] or [squash(block.get_text())]
    return "\n".join(p for p in paragraphs if p) or None


_LIST_NUMBER = re.compile(r"^[\[(]?(\d+)[.)\]]?$")  # "1", "1.", "[1]", "(1)", "1)"


def _numbering_whole(labels):
    """False when the entries carry list numbers that don't run 1..n (endnote lists print only the notes that cite
    something: "2.", "3.", "8." ...). Labels that aren't list numbers ("p70_1)") or none at all say nothing."""
    numbers = [int(m.group(1)) if (m := _LIST_NUMBER.match((c or "").strip())) else None for c in labels]
    return all(n is None for n in numbers) or numbers == list(range(1, len(numbers) + 1))


_ACK_HEADING = re.compile(r"^acknowledge?ments?$", re.I)
_FUNDING_HEADING = re.compile(r"^(?:funding(?: information| sources?| statement|/support| and support)?|"
                              r"financial support(?: and sponsorship)?|grant support|commercial support|sources? of (?:funding|support)|"
                              r"role of (?:the )?funding sources?)$", re.I)  # #2630: LWW's "Financial support and sponsorship", JAMA's "Funding/Support"


def _key_for(title):
    """The back-matter key a section title names: "Acknowledgements" -> acknowledgments, "Funding" -> funding_statement."""
    title = squash(title).rstrip(":.")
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
    link = _sx.find(text, "a", href=_DOI_LINK)
    button = _sx.find(item, "a", attrs={"data-doi": True})
    on_button = _clean_doi(button["data-doi"]) if button is not None else None
    if button is None:  # older pages: the "Article" button is a doi.org link in the entry's link row ("10.1037%2Fh0070013")
        for row in item.select("p.c-article-references__links"):
            for a in row.find_all("a", href=_DOI_LINK):
                if squash(a.get_text()).lower() == "article":
                    on_button = _clean_doi(unquote(a["href"]))
                    break
    on_link = _clean_doi(unquote(link["href"])) if link is not None else None
    if on_button and on_link and _doi_letters(on_button) != _doi_letters(on_link) \
            and not on_button.lower().startswith(on_link.lower()) and not on_link.lower().startswith(on_button.lower()):
        on_button = None
    return _pick_doi(on_button, on_link, _printed_doi(raw))


def _doi_letters(doi):
    return re.sub(r"[^a-z0-9]", "", doi.lower())


_SUB_HEADINGS = ["h3", "h4", "h5"]
_BOLD = ["b", "strong"]


def _bold_label(tag, bold_holders=None):
    """The label a paragraph prints in bold and nothing else ("<p><b>Sources of support</b></p>"), else None: older
    BMC pages head the sub-sections of "Acknowledgments" this way (#2239). A bold sentence is text, and so is a
    label with its text run in after it. bold_holders: the ids of every tag that has a <b> or <strong> in it, when
    the caller knows them."""
    if tag.name != "p" or (bold_holders is not None and id(tag) not in bold_holders) or (
            bold := _sx.find(tag, _BOLD)) is None:
        return None
    label = squash(tag.get_text())
    if not label or len(label) > 60 or label.count(" ") > 5 or label[-1] in ".!?":
        return None
    return label if label == squash(bold.get_text()) else None


def _section_parts(content):
    """(the section's own text, {key: text of a sub-section headed "Funding" or "Acknowledgements"}) (#2239). BMC and
    Adis pages print "Funding", "Author contributions", "Availability of data" ... as sub-headings inside the
    "Acknowledgements" section: the section's own text ends at the first of them."""
    children = _sx.find_all(content, True, recursive=False)
    labels = [_bold_label(child) for child in children]
    if _sx.find(content, _SUB_HEADINGS) is None and not any(labels):
        return _paragraphs(content), {}
    own, parts, key = [], {}, "own"
    for child, label in zip(children, labels):
        if child.name in _SUB_HEADINGS or label:
            key = _key_for(child.get_text())  # None: a sub-section that is neither (its text is dropped)
        elif _sx.find(child, _SUB_HEADINGS) is not None:
            key = None  # a sub-heading wrapped in a block: whatever it heads is not the text read so far
        elif key and (text := _paragraphs(child)):
            (own if key == "own" else parts.setdefault(key, [])).append(text)
    return "\n".join(own) or None, {k: "\n".join(v) for k, v in parts.items()}


# BioMed Central prints its "Pre-publication history" link in the reference list's markup, after the last entry
# (#2239 round 7): a notice, not a cited work, and not an entry the list lacks.
_PREPUB_NOTICE = re.compile(r"^The pre-publication history for this paper can be accessed here", re.I)


_KV_FIELD = re.compile(r"(?:^|;)\s*(citation_doi|citation_id)=(.+?)\s*(?=;\s*citation_\w+=|;?\s*$)")  # SICI DOIs hold ";"


def _tagged_reference_dois(soup):
    """{citation_id: citation_doi} from the page's key=value citation_reference tags."""
    out = {}
    for meta in soup.find_all("meta", attrs={"name": "citation_reference"}):
        fields = dict((k, v.strip()) for k, v in _KV_FIELD.findall(meta.get("content") or ""))
        if fields.get("citation_id") and (doi := _clean_doi(fields.get("citation_doi"))):
            out.setdefault(fields["citation_id"], doi)
    return out


def springer_nature_back_matter(soup, lp_content=None):
    found = {}
    items, refs = [], []
    tagged = None
    for item in soup.select("li.c-article-references__item"):
        text = item.select_one("p.c-article-references__text")
        raw = squash(text.get_text()) if text else ""
        if _PREPUB_NOTICE.match(raw):
            continue
        items.append(item)
        if not raw:
            continue
        doi = _springer_entry_doi(item, text, raw)
        if doi is None and (ref_id := (text.get("id") or "")).startswith("ref-"):
            # the entry's citation_reference tag (citation_id=CR3 for <p id="ref-CR3">) can carry the DOI the entry
            # neither prints nor links
            if tagged is None:
                tagged = _tagged_reference_dois(soup)
            doi = tagged.get(ref_id[4:])
        refs.append({"raw": raw, "doi": doi})
    if refs:
        found["references"] = refs
        found["references_delimited"] = True
        # Every entry kept and, where the list numbers its entries, numbered 1..n: endnote lists ("Notes",
        # "Literatur") print only the notes that cite something, numbered with gaps.
        counters = [item.get("data-counter") for item in items]
        found["references_complete"] = len(refs) == len(items) and _numbering_whole(counters)
        # The text cites "[53]" and the list ends at 52: entries are missing from the page's list (#2239).
        if lp_content is not None and all(_LIST_NUMBER.match((c or "").strip()) for c in counters) \
                and raw_has(lp_content, f"[{len(items) + 1}]"):
            found["references_complete"] = False
    for section in _sx.select(soup, "section[data-title]"):
        key = _key_for(section["data-title"])
        content = _sx.select_one(section, "div.c-article-section__content")
        if key is None or content is None:
            continue
        own, parts = _section_parts(content)
        for part_key, text in [(key, own), *parts.items()]:
            if text and part_key not in found:
                found[part_key] = text
    return found


# Atypon Literatum (Wiley, Taylor & Francis, SAGE, Cell Press, ASM ...): three list shapes, one entry per element.
_LITERATUM_ENTRIES = (  # (raw marker checked first, so a page without the shape skips its whole-page search; selector)
    ("references-Section", "[id^=references-Section] ul.references > li"),  # Taylor & Francis: <li id="CIT0001">
    ("article-section__references", "section.article-section__references li[data-bib-id]"),  # Wiley
    ("citation-content", "section#references div.citation, #bibliography div.citation"),  # core template
    ("refnumber", "table.references tr[id^=bibr], table.references tr[id^=atypb]"),  # SAGE's older template: <tr id="bibr1-..."><td class="refnumber">
    # the Atypon template most society sites run (World Scientific, ACP, ASHA, AUA, SIAM, Hogrefe, Liebert ...): one
    # <li class="references__item"> per entry, the text in span.references__note or div.references__body, the link
    # buttons in span.references__suffix or div.references__footer
    ("references__item", "ul.rlist > li.references__item, ul.references__list > li.references__item, "
                         "ol.rlist > li.references__item"),
    # Elsevier's society journals on Atypon (Cell Press, Gastroenterology, CHEST ...): <ol class="ref__wrapper">
    # <li class="ref">, the buttons in div.ref__controls
    ("ref__wrapper", "ol.ref__wrapper > li.ref"),
)
# link buttons, labels and placeholders printed inside an entry: not its text
_LITERATUM_NOT_TEXT = (".xlinks-container, .googleScholar-container, .refLink-block, ul.getFTR, .external-links, "
                       ".extra-links, .citation-links, .label, .bullet, .ref-google, .ref-xLink, .ref-SFXLink, td.refnumber")
# ... and in the references__item template's entries: the number, the link buttons ("Crossref", "Medline", "Web of
# Science", "Link" to the site's own copy) and the "First citation in article" back link
_ITEM_NOT_TEXT = (".ref__controls, .references__suffix, .references__footer, .references__counter, .ref__number, a[href*=linkout], "
                  "a.tab-link-return, a[href^='#'], a[href^='/doi/']")
_BLOCKS = ["div", "p", "br", "td", "li", "tr"]
_LINKOUT_KEY = re.compile(r"[?&]key=(10\.\d{4,9}/[^&\s]+)")
_REF_DOI_PARAM = re.compile(r"[?&](?:refDoi|doiOfLink)=(10\.\d{4,9}/[^&\s]+)")


def _labelled_crossref_doi(entry):
    """The key= DOI of a linkout labelled "Crossref" that isn't numbered as one (SAGE's dbid=4)."""
    for link in entry.find_all("a", href=True):
        href = unquote(link["href"])
        if "linkout" in href.lower() and squash(link.get_text()).lower() == "crossref" and (
                match := _LINKOUT_KEY.search(href)):
            return match.group(1).rstrip(".,;")
    return None


def _entry_doi(entry, text):
    """The cited work's DOI: the one the entry's links carry, else the one it prints (a labelled Crossref linkout's
    only after the printed one)."""
    linked = _linked_doi(entry)
    if linked is None:
        return _pick_doi(_printed_doi(text), _labelled_crossref_doi(entry), _scholar_query_doi(entry))
    if linked and "?" in linked:  # a hyphen Wiley's hidden data-doi lost: the entry's doi.org link has it (#2239 round 8)
        link = _sx.find(entry, "a", href=_DOI_LINK)
        return _pick_doi(linked, _clean_doi(unquote(link["href"])) if link is not None else None, _printed_doi(text))
    return _pick_doi(linked, _printed_doi(text))


_SCHOLAR_QUERY_DOI = re.compile(r"[?&]q=[^&]*?(10\.\d{4,9}/[^&\s]+)$")
_SCHOLAR_LOOKUP_DOI = re.compile(r"/scholar_lookup\?(?:[^#]*&)?doi=(10\.\d{4,9}/[^&\s]+)")


def _scholar_query_doi(entry):
    """The cited work's DOI in a core-template entry's Google Scholar link: its scholar_lookup doi=, or the DOI that ends
    its query (authors, title, journal, volume, year, pages
    and the cited work's DOI run together: "...Nat.+Mater.17201839440510.1038%2Fs41563-018-0018-4")."""
    link = entry.select_one(".core-xlink-google-scholar a[href]")
    if link is None:
        return None
    href = unquote(link["href"])
    if match := _SCHOLAR_LOOKUP_DOI.search(href):
        return _clean_doi(match.group(1))
    if not (match := _SCHOLAR_QUERY_DOI.search(href.replace("+", " ").strip())):
        return None
    # an article number printed after a DOI that ends with it runs on into the query ("10.1177/2473011423115771924730114
    # 231157719" for 10.1177/24730114231157719, e-locator 24730114231157719)
    prefix, _, suffix = match.group(1).partition("/")
    half = len(suffix) // 2
    if len(suffix) >= 16 and len(suffix) % 2 == 0 and suffix[:half] == suffix[half:] and suffix.isdigit():
        suffix = suffix[:half]
    return _clean_doi(f"{prefix}/{suffix}")


def _linked_doi(entry):
    """The cited work's DOI from the entry's own DOI data (data-doi, Wiley's hidden DOI span, T&F's getFTR target), a
    link parameter naming it (refDoi=, doiOfLink=, a Crossref linkout's key=) or a doi.org link.
    Never a link's bare doi= parameter: linkouts and Google Scholar wrappers put the CITING article's DOI there."""
    for tag in _sx.select(entry, "[data-doi], span.data-doi, ul.getFTR[data-target]"):
        if doi := _clean_doi(tag.get("data-doi") or tag.get("data-target") or tag.get_text()):
            return doi
    for link in _sx.find_all(entry, "a", href=True):
        href = unquote(link["href"])
        if match := _REF_DOI_PARAM.search(href):
            return match.group(1).rstrip(".,;")
        if "linkout" in href.lower():
            if "dbid=16" in href and (match := _LINKOUT_KEY.search(href)):  # dbid=16: the Crossref button
                return match.group(1).rstrip(".,;")
        elif "doi.org/10." in href and "scholar" not in href:
            return _clean_doi(href)
        # ACM's "Digital Library" button: the cited work's own page in the DL (/doi/10.1145/...), the DOI the page
        # gives for the entry (the rubric's), its 10.5555/ catalogue numbers included
        elif href.startswith("/doi/10.") and squash(link.get_text()).lower() == "digital library":
            return _clean_doi(href[5:])
    return None


_SITE_DOI_LINK = re.compile(r"^/doi/(?:abs/|full/|pdf/|book/)?(10\.\d{4,9}/.+)")
_ITEM_LEAD = re.compile(r"^[\s:;,.]+")  # what's left before an entry with no author once its number is gone (": Title")


def _site_link_doi(entry):
    """The DOI of an entry's button to the cited work's page on the same Atypon site ("Link", "Abstract", "ASHAWire":
    /doi/10.x/..., /doi/abs/10.x/...)."""
    for link in entry.find_all("a", href=True):
        if match := _SITE_DOI_LINK.match(unquote(link["href"])):
            return _clean_doi(match.group(1))
    return None


def _linkout_key_doi(entry):
    """A DOI an entry's linkout carries as its key= (the site's own "Abstract" / "Full Text" buttons, dbid=4; PubMed's
    and Scopus's keys are their own ids, never a DOI)."""
    for link in entry.find_all("a", href=True):
        href = unquote(link["href"])
        if "linkout" in href.lower() and (match := _LINKOUT_KEY.search(href)):
            return match.group(1).rstrip(".,;")
    return None


def _entry_text(entry, extra=None, spaced=None):
    """The entry's printed text without its link buttons and labels (and the `extra` ones), a space after each block
    part (and after each `spaced` tag)."""
    text = _entry_text_read(entry) if extra is None and spaced is None else None
    if text is None:
        text = _entry_text_of_copy(entry, extra, spaced)
    return re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:)\]])", r"\1", squash(text)))


_BLOCK_NAMES = frozenset(_BLOCKS)


def _entry_text_read(entry):
    """What get_text() reads from a copy of the entry once the _LITERATUM_NOT_TEXT tags are gone from it and each
    _BLOCKS tag in it has a " " appended, read from the entry as it is (the tags matched in the copy are the copies of
    those matched in it: one compound each, no relation to anything above the entry). None when a tag in it has a
    prefix (its name matches otherwise), or it nests too deep for a plain walk."""
    types = entry.interesting_string_types
    if isinstance(types, type):
        wanted = lambda string: type(string) is types
    elif types is None:
        wanted = lambda string: True
    else:
        wanted = lambda string: type(string) in types
    space = wanted(NavigableString(" "))
    gone = {id(tag) for tag in _sx.select(entry, _LITERATUM_NOT_TEXT)}
    parts = []
    append = parts.append
    stack = [iter(entry.contents)]
    blocks = [None]  # the block tag whose " " closes each open level (None: no block)
    while stack:
        for node in stack[-1]:
            if isinstance(node, NavigableString):
                if wanted(node):
                    append(node)
                continue
            if node.prefix:
                return None
            if id(node) in gone:
                continue
            if len(stack) > 400:
                return None
            stack.append(iter(node.contents))
            blocks.append(node.name in _BLOCK_NAMES)
            break
        else:
            stack.pop()
            if blocks.pop() and space:
                append(" ")
    return "".join(parts)


def _entry_text_of_copy(entry, extra=None, spaced=None):
    entry = copy.copy(entry)  # the parsers still read this soup
    for tag in entry.select(_LITERATUM_NOT_TEXT + (", " + extra if extra else "")):
        tag.decompose()
    for tag in entry.select(spaced) if spaced else []:  # fields printed in elements of their own, no space between
        tag.append(" ")
    for block in entry.find_all(_BLOCKS):  # a space between block parts (the core template: author, title, journal
        block.append(" ")                 # in separate <div>s); inline markup joins as printed ("79-94", "(2016)")
    return entry.get_text()


_DOUBLED_DOI = re.compile(r"(10\.\d{4,9}/\S+)\.\1$")


def plain_citation_tags(soup):
    """citation_reference tags that hold each reference's printed text (Elsevier-hosted Literatum journals), not
    Highwire's key=value form ("citation_title=...; citation_author=..."): one entry per tag, in page order."""
    texts = [squash(m.get("content")) for m in _sx.find_all(soup, "meta", attrs={"name": "citation_reference"})]
    if not texts or any(not t or "citation_" in t for t in texts):
        return {}
    # PubFactory escapes the tag's text twice ("006&lt;0963:ADICVS&gt;2.0.CO;2") and appends the entry's DOI to it
    # again after the printed one ("https://doi.org/10.1029/2006WR005714.10.1029/2006WR005714")
    texts = [_DOUBLED_DOI.sub(r"\1.", html.unescape(t) if re.search(r"&(?:lt|gt|amp);", t) else t) for t in texts]
    texts, numbered = _without_list_numbers(texts)
    refs = [{"raw": t, "doi": _printed_doi(t)} for t in texts]
    # One or two tags show no numbering to prove the list whole; on a page that prints its list on another page (EDP
    # Sciences' "References" tab, /ref/...) they are no proof either (10.1051/epjconf/201715308011: 2 tags) (#2239).
    if len(texts) < 3 and _references_on_another_page(soup):
        numbered = False
    return {"references": refs, "references_complete": numbered and not _has_broken_entry(texts)}


def _references_on_another_page(soup):
    """True when a link named "References" leads to another page, not to a section of this one."""
    for a in _sx.find_all(soup, "a", href=True):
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
    if len(_sx.select(entry, "div.extra-links")) < 2:
        return None
    entry, dois = copy.copy(entry), []  # a copy: the parsers still read this soup
    for block in _sx.select(entry, "div.extra-links"):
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
        if raw_has(lp_content, marker) and (entries := _sx.select(soup, selector)):
            break
    else:
        return plain_citation_tags(soup) if raw_has(lp_content, "citation_reference") else {}
    refs, labels, whole = [], [], True
    for entry in entries:
        label = _sx.select_one(entry, ".label, .bullet")
        labels.append(label.get_text(strip=True) if label else None)
        parts = _compound_entries(entry) if marker == "article-section__references" else None
        if marker in ("references__item", "ref__wrapper"):
            raw = _ITEM_LEAD.sub("", _entry_text(entry, _ITEM_NOT_TEXT, spaced="span, date-in-citation, a"))
            parts = [{"raw": raw, "doi": _pick_doi(_printed_doi(raw), _linked_doi(entry), _site_link_doi(entry),
                                                   _linkout_key_doi(entry))}] \
                if raw else []
            # a link the access date follows with no space between ("...theory</a><date-in-citation>accessed on"): its
            # text is printed run together, and transcribed either way (withholding "whole" only costs recall)
            whole = whole and not entry.select("a + date-in-citation")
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
    found = {"references": refs, "references_complete": whole and _numbering_whole(labels), "references_delimited": True}
    if marker in ("references__item", "ref__wrapper"):  # templates #2849 added: parse.py gates their whole calls
        found["references_via"] = "literatum:" + marker
    return found


# Open Journal Systems: the article page's "References" item prints the journal's reference text one entry per <p>,
# <li> or line break, and the same entries go to citation_reference tags (plain text).
_LINE_BREAK = "\u2028"  # a <br> in the references text, before splitting it into entries
_YEAR = re.compile(r"\b(1[5-9]|20)\d{2}\b|\b[nN]\.\s?d\.")
_DATED = re.compile(r"\b(1[5-9]|20)\d{2}[a-z]?\b|\b[nN]\.\s?d\.")  # ... and "(1990a)", a year's second work


_TYPED_NUMBER = re.compile(r"^[\[(]?(\d{1,3})[.)\]][\s.–-]*(?=\S)")  # a number the author typed: "12. ", "[12] ",
# "12) ", "15.-Tavares"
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
    items = _sx.find_all(value, "li") or _sx.find_all(value, "p")
    if items:
        return [squash(item.get_text()) for item in items]
    value = copy.copy(value)
    for br in _sx.find_all(value, "br"):
        br.replace_with(_LINE_BREAK)
    return [squash(line) for line in value.get_text().split(_LINE_BREAK)]


# OJS 2 lists typed by hand show their breaks: a sub-heading line ("Printed sources (Źródła drukowane)": no digit, no
# stop), two author-year entries run into one paragraph ("... Jakarta: BPS. Ginting, M. S., Ginting, R., & Lubis, S. N.
# (2013). ..."), an entry cut at a line break whose rest opens the next line ("... (2017) Use of CRISPR/Cas Genome
# Editing" / "Technology for Targeted Mutagenesis ...")
_SUBHEADING = re.compile(r"^[^\d.,;:]{1,60}$")
_RUN_IN_ENTRY = re.compile(r"[.)]\s+[A-ZÀ-ÖØ-Þ][\w'’-]+,\s(?:[A-Z]\.\s?){1,3}(?:,|&|\()[^()]{0,120}\(\d{4}[a-z]?\)")
_ENTRY_REST = re.compile(r"^(?:[a-zà-ÿ]|[A-Z][a-z]+ (?:for|of|in|and|on|to|with|from|the|by|at)\s)")


def _ojs2_list_breaks(texts):
    if any(_SUBHEADING.match(t) for t in texts) or any(_RUN_IN_ENTRY.search(t, 10) for t in texts):
        return True
    return any((a[-1] == "," or (a[-1].isalpha() and not _URL_END.search(a))) and _ENTRY_REST.match(b)
               for a, b in zip(texts, texts[1:]))


def ojs_back_matter(soup, themed=False):
    """For an Open Journal Systems page (parse.py checks with is_ojs_page). `themed`: read the list Bootstrap-style
    themes print in <div class="article-references-content"> or <div class="article-details-references-value">
    instead of the default theme's <section class="item references"><div class="value">."""
    value = soup.select_one("div.article-references-content, div.article-details-references-value" if themed else
                            "section.item.references .value, div.item.references .value")
    ojs2 = False
    if value is None and (block := soup.select_one("div#articleCitations")) is not None:
        # OJS 2: <div id="articleCitations"><h4>References</h4><div><p>entry</p>...; the block holds the "Cited By"
        # links instead on some journals
        heading = block.find(["h4", "h3", "h2"])
        if heading is None or not re.match(r"cited\s+by", squash(heading.get_text()), re.I):
            value, ojs2 = block.find("div"), True
    lines = [line for line in _lines(value) if line] if value else []
    if not lines:
        return plain_citation_tags(soup)
    printed = lines
    if ojs2 and (tags := plain_citation_tags(soup)).get("references_complete") is True:
        return tags  # before #2849's OJS 2 reading: the page's citation_reference tags, whole
    if not ojs2 and _printed_lines_whole(printed):
        # the lines as printed already make a whole list: read as before #2849's repairs (on journals they weren't
        # checked on, a repair can turn a right list wrong)
        lines, _ = _without_list_numbers(printed)
        return {"references": [{"raw": line, "doi": _printed_doi(line)} for line in lines], "references_complete": True}
    lines = _numbered_rests_joined(_glued_entries_split(lines))
    lines, numbered = _without_list_numbers(lines)
    whole = _ojs_list_whole(lines, numbered, ojs2, value)
    # a line holding only a link is never an entry of its own (a later check rejects a list with link-first entries)
    linked = any(_LINK_LINE.match(line) and _DOI_IN_LINK.search(line) for line in lines)
    if (not whole or linked) and numbered and (mended := _mended_lines(lines)) != lines and _ojs_list_whole(
            mended, numbered, ojs2, value) and not _ojs2_list_breaks(mended) and not any(
            _LOOSE_PIECE.search(line) for line in mended) and (
            # links set on their own lines: every entry dated (a line cut after the authors holds no year)
            not linked or all(_YEAR.search(line) for line in mended)):
        lines, whole = mended, True
    refs = [{"raw": line, "doi": _printed_doi(line)} for line in lines]
    found = {"references": refs, "references_complete": whole}
    # a whole call only #2849's repairs make (the OJS 2 block, joined or mended lines, a "1990a" year): parse.py gates it
    if whole:
        found["references_via"] = "ojs:repaired"
    return found


def _printed_lines_whole(printed):
    """The whole call on the lines as printed, before #2849's repairs."""
    lines, numbered = _without_list_numbers(printed)
    return numbered and sum(not _YEAR.search(line) for line in lines) <= 0.2 * len(lines) and not _has_broken_entry(lines)


# an author-year entry glued to the one before it with no space: "... London: Penguin.Doe, J. (1990a). ..."
_GLUED_ENTRY = re.compile(r"(?<=[a-zà-ÿ]\.)(?=[A-ZÀ-Þ][\w'’-]+,\s(?:[A-ZÀ-Þ]\.\s?){1,3}(?:[,&][^()]{0,120})?\(\d{4}[a-z]?\))")
_AUTHOR_YEAR_ENTRY = re.compile(r"^[A-ZÀ-Þ][\w'’-]+,\s(?:[A-ZÀ-Þ]\.\s?){1,3}.{0,160}?\((?:\d{4}|\[\d{4})")


def _glued_entries_split(lines):
    """In an author-year list ("Doe, J. (1990). ..."), two entries glued at a full stop with no space between are
    two entries."""
    if len(lines) < 4 or sum(bool(_AUTHOR_YEAR_ENTRY.match(line)) for line in lines) < 0.8 * len(lines):
        return lines
    out = []
    for line in lines:
        out.extend(part.strip() for part in _GLUED_ENTRY.split(line) if part.strip())
    return out


def _numbered_rests_joined(lines):
    """In a list typed "[1] ... [26] ..." whose numbers run 1..n, a line with no number is the rest of the entry
    before it, which its typist broke onto a new line ("[7] ... J Chem, 2010," / "12(3), p. 45."): joined to it."""
    numbers = [m.group(1) if (m := _TYPED_NUMBER.match(t)) else None for t in lines]
    typed = [n for n in numbers if n is not None]
    if (len(lines) < 3 or numbers[0] is None or None not in numbers or len(typed) < 0.8 * len(lines)
            or not _numbering_whole(typed)):
        return lines
    out = []
    for line, number in zip(lines, numbers):
        # (a capitalised line after a closed entry may be an entry that lost its number: it stays, and the list is
        # not called whole)
        if number is None and (_LINK_LINE.match(line) or not re.search(r"[.)\]]$", out[-1])
                               or re.match(r"[\da-zà-ÿ]", line)):
            out[-1] = out[-1] + " " + line
        else:
            out.append(line)
    return out


def _ojs_list_whole(lines, numbered, ojs2, value):
    # A journal whose source text broke references across lines prints fragments ("Silica from Spent Hydrafluoric
    # Acid – How"): a list where many entries carry no year is not one we can call whole.
    undated = sum(not _DATED.search(line) for line in lines)
    whole = undated <= 0.2 * len(lines) and numbered and not _has_broken_entry(lines)
    if ojs2 and whole:  # ... and paragraphs holding several line-broken entries
        whole = not _ojs2_list_breaks(lines) and not any(
            p.find("br") and p.find("br").find_next(string=re.compile(r"\w")) in p.find_all(string=True)
            for p in value.find_all("p"))
    return whole


# the rest of an entry its typist broke onto a new line: it opens in lower case (a word, a link)
_CONTINUATION = re.compile(r"^(?!www\.|https?:)[a-zà-ÿ]")
# a line opening with a web address is an entry as printed, unless the line before ends on the words that lead into
# one ("Diakses pada 3 November 2022 dari" / "https://...")
_OPENS_LINK = re.compile(r"^(?:www\.|https?:)", re.I)
_LINK_INTRO = re.compile(r"(?:\b(?:dari|from|at|di|pada|tersedia|available|online|url|em|en|unter|sur)|:)$", re.I)
# ... and signs of a break the mending can't place: a line that opens with a bracket, punctuation or a page range, or
# one that stops on a hyphen, a colon or an unfinished link ("DO" / "org/10...")
_LOOSE_PIECE = re.compile(r"^(?:[(\[),;:.]|\d+\s*[-–]\s*\d+)|[-:]$|\bDOI?$")


# a line that is only a link (the entry's DOI or web address the typist put on a line of its own); a DOI line joins
# the entry before it when that entry has no link of its own (gold keeps other link lines as entries on some sites)
_LINK_START = r"(?:https?://|www\.|doi:\s*|DOI:?\s*(?:https?://)?)\S+"
# links one after another, whitespace between them (a nested "(...\S+\s*)+" backtracks exponentially on a long run)
_LINK_LINE = re.compile(rf"^{_LINK_START}(?:\s+{_LINK_START})*\s*$")
_DOI_IN_LINK = re.compile(r"(?:doi\.org/|doi:\s*)10\.\d{4,9}/", re.I)


def _mended_lines(lines):
    """The list with each continuation line joined to the open entry before it (one that stops on a comma, an
    ampersand or a bare word, never with a web address), each line holding only a DOI link joined to the entry before
    it that has no link, and a web-address line joined after the words that lead into it. Sub-heading lines
    stay: a list printed with them is not called whole."""
    out = []
    for line in lines:
        if out and ((out[-1][-1] in ",&" or out[-1][-1].isalpha()) and not _URL_END.search(out[-1]) and
                    _CONTINUATION.match(line) or _OPENS_LINK.match(line) and _LINK_INTRO.search(out[-1]) or
                    _LINK_LINE.match(line) and _DOI_IN_LINK.search(line) and
                    not re.search(r"https?://|\bdoi:|\bwww\.", out[-1], re.I)):
            out[-1] = out[-1] + " " + line
            continue
        out.append(line)
    return out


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
    r"(?:unrelated to|outside(?: of)?) (?:this|the submitted|the present|the current) (?:work|study|manuscript|article)",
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
_HEADING_LIST = ["h1", "h2", "h3", "h4", "h5", "h6"]
_LABEL_TAGS = ["div", "p", "span", "li"]
_HEADED_WORDS = ("cknowledg", "CKNOWLEDG", "unding", "UNDING", "inancial", "INANCIAL", "rant support", "RANT SUPPORT")
_CHROME_TAGS = {"nav", "footer"}  # not <aside>: Springer Nature leaves an ad <aside> open around the whole body
_CHROME_TOKENS = ("nav", "menu", "toc", "outline", "sidebar", "footer", "breadcrumb")
_CHROME_PREFIXES = tuple(t + "-" for t in _CHROME_TOKENS if t != "toc")  # not "toc-": PLOS's body is "toc-section"


def _in_navigation(heading):
    """Inside navigation, a table of contents, a sidebar or a footer (PLOS's article body is 'toc-section': not one)."""
    for node in heading.parents:
        if node.name in _CHROME_TAGS and "back" not in (node.get("class") or []):  # JATS <back> as <footer class="back">
            return True
        if node.get("id") == "page":  # the whole page's wrapper (HighWire's "page footer-borders ..." styling tokens)
            continue
        for token in [node.get("id") or ""] + (node.get("class") or []):
            token = token.lower()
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
        _sx.find_all(block, ["ul", "ol"], recursive=False) if _sx.find(block, "p") is None else [])
    if not lists or squash(block.get_text()) != squash(" ".join(squash(l.get_text()) for l in lists)):
        return None
    return [squash(li.get_text(" ")) for l in lists for li in _sx.find_all(l, "li", recursive=False)]


def _block_text(block):
    """A block's paragraphs: its <p>s, or its own text when it has none (ScienceDirect, Atypon and MDPI print
    paragraphs as <div>s). Copy-link buttons and financial-disclosure notes are not acknowledgment text."""
    if block.name in ("script", "style", "button", "form") or _sx.find(block, "button") or block.get("data-type") == \
            "financial-disclosure" or any("copy" in c for c in block.get("class") or []):
        return []
    # A funder widget is metadata, not a statement (#2239): a table of funders and grant numbers after the text (Pure
    # portals), a label/value list of awards (Zenodo, ORA: "Funding agency for: ... Grant: ...").
    if block.name in ("table", "dl") or (_sx.find(block, ["dt", "dd"]) is not None and _sx.find(block, "p") is None):
        return []
    # Atypon's pop-up of a cited reference, hidden inside the text beside its "[24]" (Elsevier's society journals,
    # Cell Press): the reference is not part of the sentence that cites it (#2239).
    if _sx.find(block, class_="dropBlock__holder") is not None:
        block = copy.copy(block)  # the parsers still read this soup
        for pop_up in _sx.find_all(block, class_="dropBlock__holder"):
            pop_up.decompose()
    paragraphs = [] if block.name == "p" else _sx.find_all(block, "p")
    texts = [squash(p.get_text()) for p in paragraphs] or [squash(block.get_text())]
    # a list of links (a funder widget: "+ Simons Foundation More from this funder") is not a statement
    link_chars = sum(len(squash(a.get_text())) for a in _sx.find_all(block, "a"))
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
    paragraphs = [block] if block.name == "p" else _sx.find_all(block, "p")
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


def _section_header(heading):
    """The block that holds a heading and its section tools, when the template wraps them together (ACS:
    div.article_content-header > ... > h2 beside an "ARTICLE SECTIONS / Jump To" menu): the section's text follows
    that block, not the heading (#2239). The heading itself when it stands alone."""
    block, limit = heading, len(squash(heading.get_text())) + 40
    if any(sibling.get_text(strip=True) for sibling in heading.find_next_siblings()):
        return heading  # its text follows it directly
    for parent in islice(heading.parents, 3):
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

    def statement(texts):
        if key == "funding_statement" and funder_list(entries, listed):
            return None  # a funder list (#2239 round 8)
        return "\n".join(p for p in texts if p) or None

    for sibling in siblings:
        if sibling.name in _HEADINGS or any(d.name in _HEADINGS for d in sibling.descendants):
            break
        texts = _block_text(sibling)
        labels = _other_section_labels(sibling) if key == "funding_statement" and texts else ()
        for i, text in enumerate(texts):
            if (_RUN_IN_LABEL[key].match(text) or text in labels) and (paragraphs or i):
                entries += texts[:i]
                return statement(paragraphs + texts[:i])
        paragraphs += texts
        items = _list_items(sibling) if texts else None
        entries += items if items is not None else texts
        listed = listed or items is not None
    return statement(paragraphs)


# a funding section that says there was none ("Financial support and sponsorship" / "Nil.") is the work's statement
_NONE_STATED = re.compile(r"^(?:nil|none)\.?$", re.I)


def headed_back_matter(soup, lp_content):
    if not raw_has_any(lp_content, _HEADED_WORDS):
        return {}
    found = {}
    # a name-set scan of the tree: find_all() with a list of names is ~15x slower on large pages
    for heading in _sx.find_all(soup, _HEADING_LIST):  # (the tags named so, in document order)
        key = _key_for(heading.get_text())
        if key is None or key in found or _in_navigation(heading):
            continue
        if (text := _section_after(heading, key)) and (len(text) >= 20 or (
                key == "funding_statement" and _NONE_STATED.match(text))):
            found[key] = text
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
    return len(text) <= 1000 and bool(_ENTRY_OPENING.match(text)) and bool(_DATED.search(text))


def _scielo_reference_list(soup):
    """(entries, sure): the article's reference list among the page's ref-list blocks (footnotes and table notes use
    the same markup): the one in a section named for references, else the longest, unsure when two real lists compete
    or when a reference is printed outside it."""
    blocks = [items for block in _sx.select(soup, "div.ref-list") if (items := _sx.select(block, "ul.refList > li"))]
    named = [_sx.select(block, "ul.refList > li") for block in _sx.select(soup, "div.articleSection[data-anchor] div.ref-list")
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


# SciELO's classic full text (div.articleSection data-anchor="Text") marks its back-matter headings as bold-only
# paragraphs: <p><b>ACKNOWLEDGEMENTS</b></p><p></p><p>text</p>...
_SCIELO_ACK_TITLE = re.compile(r"^(?:acknowledge?ments?|agradecimentos?|agradecimientos?)$", re.I)
_SCIELO_FUNDING_TITLE = re.compile(r"^(?:funding|financial support|financiamento|financiamiento|apoio financeiro|"
                                   r"fontes? de financiamento|fuentes? de financiamiento)$", re.I)


_SCIELO_HISTORY = re.compile(r"^(?:received|submitted|accepted|revised|recebido|aceito|aprovado|revisado|recibido|"
                             r"aceptado|aprobado)\b[^.]{0,80}\d", re.I)


def _bold_title(p):
    if p.name != "p":
        return None
    kids = [k for k in p.children if not (isinstance(k, str) and not k.strip())]
    if len(kids) != 1 or getattr(kids[0], "name", None) not in ("b", "strong"):
        return None
    return squash(kids[0].get_text(" ")).rstrip(":. ")


def scielo_headed_statements(soup):
    found = {}
    for body in soup.select('div.articleSection[data-anchor="Text"]'):
        for p in body.find_all("p", recursive=False):
            title = _bold_title(p)
            if not title:
                continue
            key = "acknowledgments" if _SCIELO_ACK_TITLE.match(title) else (
                "funding_statement" if _SCIELO_FUNDING_TITLE.match(title) else None)
            if key is None or key in found:
                continue
            texts = []
            for sib in p.find_next_siblings():
                if sib.name != "p" or _bold_title(sib) is not None:
                    break
                text = squash(sib.get_text(" "))
                if _SCIELO_HISTORY.match(text):  # the article's history ends the body
                    break
                if text:
                    texts.append(text)
            if texts:
                found[key] = "\n".join(texts)
    return found


def scielo_back_matter(soup, lp_content):
    found = scielo_headed_statements(soup) if raw_has(lp_content, 'data-anchor="Text"') else {}
    refs = _scielo_references(soup, lp_content)
    return {**found, **refs}


def _scielo_references(soup, lp_content):
    labels, texts, sure = [], [], True
    if raw_has(lp_content, "refList") and (found := _scielo_reference_list(soup))[0]:
        items, sure = found
        for item in items:
            item = copy.copy(item)  # the parsers still read this soup
            number = _sx.find(item, "sup", class_="xref")
            labels.append(number.extract().get_text(strip=True) if number else None)
            texts.append(squash(item.get_text(" ")))
    elif raw_has(lp_content, "<!-- ref -->"):
        for marker in _sx.find_all(soup, string=lambda s: isinstance(s, Comment) and s.strip() == "ref"):
            entry = marker.find_next_sibling()
            text = _LINKS_BUTTON.sub("", squash(entry.get_text(" "))) if entry is not None else ""
            number = _LEADING_NUMBER.match(text)
            labels.append(number.group(1) if number else None)
            texts.append(squash(text[number.end():] if number else text))
    refs = [{"raw": text, "doi": _printed_doi(text)} for text in texts if text]
    if not refs:
        return {}
    return {"references": refs, "references_complete": sure and len(refs) == len(texts) and _numbering_whole(labels)}


# Funding notes (#2630): where a page prints who funded the work outside any "Funding" heading. Older articles carry it
# as a first-page footnote ("Supported by PHS grant AM 10951-01"), newer ones as a run-in label ("Funding: ...",
# "Financial support and sponsorship: Nil."). Measured on a seeded sample of pages whose work has no funder: ~2.2M
# works name a funder only this way (ScienceDirect, Atypon, Springer, Silverchair, LWW; #2630 EXPLORE § 1).
# Each template's note blocks: ScienceDirect's footnotes; Wiley's header notes; Atypon's core and NLM footnote groups;
# HighWire's footnote list; Springer Nature's "Additional information"; LWW's author notes; Silverchair's footnotes;
# SciELO's footnote lists.
_NOTE_BLOCKS = (
    "div.Footnotes dd, div.footnotes dd, div.header-note-content, div.core-footnotes, div.core-author-notes, "
    "section.core-authors-notes, div.core-authors-notes, div.article-header__info__item[title=Footnotes], "
    "section.article-info > section:has(> h3:-soup-contains-own('Footnotes')), div.fn-group, div.fnGroup, ul.foot-notes, div.artice-notes, div.article-notes, "
    "#additional-information-content, div.ejp-article-authors-info-holder, div.footnote, div.summation-section, "
    "ul.articleFootnotes, ul.footnote, div.author-notes, div.authorNotes, span.refCttPadding")
_NOTE_UNITS = ["p", "li", "dd"]
# A sentence that says who funded the work: a funding verb after an auxiliary ("This work was partly supported by"), or
# a note's usual openings ("Supported in part by", "Partially supported by the NSF", "Aided by grants from", "with
# grants from"), in English, Portuguese and Spanish. Not a funding verb in a relative clause: "continue in the project
# funded by ..." says who funds another project.
_NOTE_FUNDING = re.compile(
    r"\b(?:was|were|is|are|been|being|be)\s+(?:[\w,-]+\s+){0,3}?(?:supported|funded|sponsored|financed|aided|"
    r"subsidi[sz]ed)\b|^(?:[\w.,-]+\s+){0,3}?(?:supported|funded|sponsored|financed|aided)\b|"
    r"\bfunding\b.{0,60}\b(?:was|were|is|has been) (?:provided|received|obtained)\b|"
    r"\b(?:aided|assisted) by (?:a |the )?(?:[\w.-]+ ){0,3}grants?\b|"
    r"\b(?:with|by|under|through) (?:a |an |the )?(?:[\w.-]+ ){0,3}(?:grants?|fellowships?)(?: [\w./-]+)? (?:from|of)\b|"
    r"\bfinancial(?:ly)? support(?:ed)?\b|\bfinancial assistance (?:from|of)\b|"
    r"\b(?:financiad|subvencionad|patrocinad|subsidiad)[oa]s? (?:por|pel[oa]s?)\b|"
    r"\bsupported (?:this|the present|our) (?:research|work|study|project)\b|"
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
    r"^(?:(?:study )?funding(?:/support| information| sources?| statements?| and support)?|"
    r"financial support(?: and sponsorship)?|grant support|commercial support|sources? of (?:financial )?(?:funding|support)|support|"
    r"foundation items?|fund(?:ing)? projects?|financiamento|financiaci[oó]n|financiamiento|"
    r"fuentes? de financiaci[oó]n|financement|(?:suporte|apoio) financeiro|fontes? de financiamento)\s*:\s*", re.I)
# ... or a note that opens with its label and no colon (BMJ's footnotes: "Funding The R L Gardner Cancer Research Fund")
_NOTE_LABEL = re.compile(r"^(?i:funding|financial support|grant support|sources? of (?:funding|support)|financiamento|"
                         r"financiamiento|financiaci[oó]n)\s+(?=[A-Z])")
# A disclosure block lists each author's interests ("Research Funding: Roche (Inst)", ASCO): COI, never the work's funding
_DISCLOSURE_BLOCK = re.compile(r"disclos|conflict|competing|\bcoi\b", re.I)
_LABEL_WORDS = ("unding", "UNDING", "upport", "UPPORT", "oundation item", "inanc", "INANC")
_NOTE_WORDS = ("upport", "UPPORT", "unded", "ponsor", "inanc", "ided by", "rant", "apoio", "apoyo", "INANC")
# a class string every _NOTE_BLOCKS selector needs: no page without one of them has a note block
_NOTE_MARKUP = ("ootnote", "oot-note", "note-content", "uthor-notes", "uthors-notes", "uthorNotes", "fn-group",
                "fnGroup", "rtice-notes", "rticle-notes", "additional-information-content",
                "ejp-article-authors-info-holder", "summation-section", "refCttPadding")
_TITLE_CLASSES = {"title", "sec-title", "section-title"}

_NOTE_MARK = re.compile(r"^(?:(?:foot)?notes?\b\s*:?\s*)?(?:(?:\d{1,2}|[*†‡§¶#☆✝]+)\s+)?(?=\S)", re.I)
# one word after a label is a glossary or a widget ("Funding: Foundation" on an encyclopedia entry), unless it is an
# acronym ("Funding: JDRF"), a company's run-together name ("GlaxoSmithKline.") or says there was none ("Nil.")
_ONE_WORD_OK = re.compile(r"^(?:[A-Z][A-Z0-9&-]{1,15}|[A-Z][a-z]+(?:[A-Z][a-z]*)+|(?i:nil|none|n/?a))\.?$")
_NUMBER_ABBREVIATION = re.compile(r"\b(?:no|nos|nr|grant)\.$", re.I)  # "project no. B81-21X-4803-6A"


def _statement_after_label(text, label):
    rest = text[label.end():].strip()
    if len(rest) < 3 or (" " not in rest and not _ONE_WORD_OK.match(rest)):
        return None
    return rest


def _title_label(tag):
    """A <div>/<span> a template uses as a section label ("<div class="title">Funding</div>", Silverchair)."""
    return tag.name in ("div", "span") and any(c in _TITLE_CLASSES for c in tag.get("class") or [])


def _note_units(block):
    """A note block's paragraphs: its <p>, <li> or <dd> items, else its own text, without a leading "Notes" heading
    or note mark ("Notes 1 Supported by PHS grant ...", "† This work ...")."""
    units = block.find_all(_NOTE_UNITS) or block.find_all("div", role="paragraph")
    units = [u for u in units if not u.find(_NOTE_UNITS)] or [block]
    return [_NOTE_MARK.sub("", text) for u in units if (text := squash(u.get_text(" ")))]


def _note_sentences(paragraph):
    """_sentences, without breaking after a lower-case "no." before a grant number."""
    out = []
    # a note run together with the next one ("... in Towson, MD.The authors have disclosed ...")
    parts = [piece for part in _sentences(paragraph) for piece in _RUN_TOGETHER.split(part)]
    for part in parts:
        if out and _NUMBER_ABBREVIATION.search(out[-1]):
            out[-1] += " " + part
        else:
            out.append(part)
    return out


# a note that opens with its funding verb and names the payer right after "by" ("Supported by Novartis Pharma AG")
_OPENS_BY_NAME = re.compile(r"^(?:(?:partially|partly|research|financially|generously|also)\s+)?(?:supported|funded|"
                            r"sponsored|financed|aided)\s+(?:in part |partly |partially )?by (?:the )?(?-i:[A-Z])", re.I)


_RUN_TOGETHER = re.compile(r"(?<=[A-Za-z]{2}\.)(?=(?:The|This|These|All|None|No|Our|We)\s)")
# "by an investigator-initiated grant from Wyeth": the payer named after the grant phrase
_GRANT_FROM_NAME = re.compile(r"\b(?:grants?|fellowships?)(?: [\w./-]+)? (?:from|of) (?:the )?(?-i:[A-Z])", re.I)


def _says_funding(sentence):
    """A note sentence that says who paid for the work: a funding phrase, then a payer's kind of name or an acronym
    outside that phrase (or a name right after an opening "Supported by"); not COI and not "no funding"."""
    rest, n = _NOTE_FUNDING.subn(" ", sentence)
    return bool(n and (_FUNDER_WORD.search(rest) or _OPENS_BY_NAME.match(sentence) or _GRANT_FROM_NAME.search(
        sentence))) and not _is_coi(sentence) \
        and not _NO_FUNDING.search(sentence)


def _funding_sentences(paragraph):
    """A note paragraph's sentences that say who funded the work, verbatim, or None: the whole paragraph when every
    sentence in it is about funding ("... continue in the project funded by X. Part of this work was funded by Y."). A
    paragraph that opens with a funding label is the statement whole, after its label."""
    if label := _FUNDING_LABEL.match(paragraph) or _NOTE_LABEL.match(paragraph):
        return _statement_after_label(paragraph, label)
    sentences = _note_sentences(paragraph)
    kept = [s for s in sentences if _says_funding(s)]
    if kept and all(s in kept or (_WORK_FUNDING.search(s) and not _is_coi(s) and not _NO_FUNDING.search(s))
                    for s in sentences):
        return paragraph
    return " ".join(kept) or None


def _labelled_paragraphs(tags):
    """Paragraphs anywhere outside navigation that open with a funding label in bold, italics or a label span
    ("<p><strong>Funding:</strong> This work ...", JAMA's "Funding/Support:", BMJ's footnote "Funding: ..."), the text
    after the label; PLOS prints its funding this way in the article information."""
    out = []
    for p in tags:
        if p.name not in ("p", "li"):
            continue
        first = next((c for c in p.children if not (isinstance(c, str) and not c.strip())), None)
        if first is None or isinstance(first, str) or first.name not in ("strong", "b", "em", "i", "span", "label"):
            continue
        if not _FUNDING_LABEL.match(squash(first.get_text()) + ":"):  # the label, with or without its colon
            continue
        text = squash(p.get_text(" "))
        if (label := _FUNDING_LABEL.match(text)) and (statement := _statement_after_label(text, label)) and not \
                _in_navigation(p) and not any(_DISCLOSURE_BLOCK.search(" ".join(
                    [a.get("id") or ""] + (a.get("class") or []))) for a in p.parents):
            out.append(statement)
    return out


def _bold_holders(soup):
    """The ids of the tags of the document now that have a <b> or <strong> among their descendants."""
    holders = set()
    for bold in _sx.find_all(soup, _BOLD):
        parent = bold.parent
        while parent is not None and id(parent) not in holders:
            holders.add(id(parent))
            parent = parent.parent
    return holders


def _label_headed(tags, bold_holders=None):
    """A funding section headed by a label that is not a heading tag (Silverchair's <div class="title">Funding</div>,
    AHA's <p><strong>Sources of Funding</strong></p>): the blocks after it, up to the next heading or label, at most
    three."""
    out = []
    for label in tags:
        if label.name == "p":
            text = _bold_label(label, bold_holders)
        elif _title_label(label) and _sx.find(label, True) is None:
            text = squash(label.get_text())
        else:
            continue
        if not text or _key_for(text) != "funding_statement" or _in_navigation(label):
            continue
        paragraphs = []
        for sibling in label.find_next_siblings(limit=3):
            if sibling.name in _HEADINGS or _bold_label(sibling, bold_holders) or _title_label(sibling):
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
    texts, thanks, thanked_funding = [], [], []
    if raw_has_any(lp_content, _LABEL_WORDS):
        # one name-set scan of the tree for both readers (find_all() with a list of names is ~15x slower)
        tags = list(_sx.find_all(soup, _LABEL_TAGS))  # (the tags named so, in document order)
        texts = _label_headed(tags, _bold_holders(soup)) or _labelled_paragraphs(tags)
    if not texts and raw_has_any(lp_content, _NOTE_WORDS) and raw_has_any(lp_content, _NOTE_MARKUP, ("note",)):
        seen = set()  # ids: a Tag hashes by its serialized markup, which re-serializes the page per ancestor
        # the selectors name article notes, so no navigation check: HighWire nests its footnotes in a "toc" pane
        for block in _sx.select(soup, _NOTE_BLOCKS):
            if any(id(parent) in seen for parent in block.parents):
                continue
            seen.add(id(block))
            for paragraph in _note_units(block):
                if not (funding := _funding_sentences(paragraph)):
                    continue
                if _THANKS.search(paragraph) and not _FUNDING_LABEL.match(paragraph):
                    thanks.append(paragraph)
                    thanked_funding.append(funding)
                else:
                    texts.append(funding)
    out = {}
    if texts:
        out["funding_statement"] = "\n".join(dict.fromkeys(texts))
    if thanks:
        out["acknowledgments"] = "\n".join(dict.fromkeys(thanks))
        out["thanked_funding"] = "\n".join(dict.fromkeys(thanked_funding))
    return out
