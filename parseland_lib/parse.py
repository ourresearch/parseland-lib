from parseland_lib import soup_index as _sx
import copy
import unicodedata
from collections import Counter
import html
import re
from urllib.parse import urlparse, urljoin, unquote_plus

from bs4 import BeautifulSoup, Comment

from parseland_lib.site_references import keyed_citation_tags, site_references
from parseland_lib.back_matter import _YEAR, _DATED, _numbering_whole, headed_back_matter, literatum_back_matter, \
    ojs_back_matter, plain_citation_tags, scielo_back_matter, springer_nature_back_matter, without_coi, \
    before_other_section, tex_letters, funding_notes, _printed_doi
from parseland_lib.legacy_parse_utils.fulltext import parse_publisher_fulltext_location
from parseland_lib.legacy_parse_utils.pdf import is_not_pdf_file
from parseland_lib.legacy_parse_utils.fulltext import parse_repo_fulltext_location
from parseland_lib.abstract_language import english_part, is_english, is_other_language
from parseland_lib.biblio_meta import meta_biblio
from parseland_lib.pdf_viewer import pdf_viewer_abstract, pdf_viewer_authors
from parseland_lib.publisher.parsers.utils import squash
from parseland_lib.publisher.parsers.parser import _translation_length
from parseland_lib.psycnet import is_psycnet_record, psycnet_abstract, psycnet_authors, psycnet_fulltext_affiliations
from parseland_lib.sciengine import sciengine_affiliations
from parseland_lib.osti_award import osti_award_record
from parseland_lib.byline_pairs import anchor_pairs, iated_pairs, muse_pairs, pubfactory_pairs, sup_block_pairs
from parseland_lib.dataset_records import dataset_creators, encode_description, ld_work_authors, work_microdata_authors
from parseland_lib.digibib import digibib_creator_values, digibib_pdf, is_digibib_record
from parseland_lib.repository.parsers.zenodo import zenodo_affiliations
from parseland_lib.not_abstract import clean_abstract, is_not_abstract
from parseland_lib.parse_publisher_authors_abstract import get_authors_and_abstract
from parseland_lib.publisher.parsers.ama import ama_cut_opening
from parseland_lib.publisher.parsers.aps import aps_abstract, aps_corresponding_names, aps_notes_mark_no_one
from parseland_lib.publisher.parsers.copernicus import copernicus_corresponding_names
from parseland_lib.publisher.parsers.cairn import cairn_abstracts
from parseland_lib.publisher.parsers.cup import cambridge_marked_openings, is_cambridge_core_page
from parseland_lib.publisher.parsers.frontiers import Frontiers, frontiers_corresponding_names
from parseland_lib.publisher.parsers.ieee import IEEE
from parseland_lib.publisher.parsers.highwire import highwire_corresponding_marks, is_highwire_page, \
    pick_highwire_corresponding
from parseland_lib.publisher.parsers.jci import jci_affiliations
from parseland_lib.publisher.parsers.nejm_affiliations import nejm_affiliation_pairs
from parseland_lib.publisher.parsers.lippincott import lww_corresponding_names
from parseland_lib.publisher.parsers.literatum import is_literatum_page, literatum_corresponding_marks, \
    pick_literatum_corresponding
from parseland_lib.publisher.parsers.ojs import is_ojs_page, ojs_abstract, ojs_abstract_blocks, \
    ojs_corresponding_marks, pick_ojs_corresponding
from parseland_lib.publisher.parsers.pmc import pmc_corresponding_names
from parseland_lib.publisher.parsers.dergipark import corresponding_names as dergipark_corresponding_names
from parseland_lib.publisher.parsers.research_square import research_square_corresponding_names, \
    research_square_record
from parseland_lib.publisher.parsers.springer import springer_corresponding_names
from parseland_lib.publisher.parsers.taylor import taylorfrancis_marked_opening
from parseland_lib.publisher.parsers.scielo import is_scielo_br_page, pick_scielo_corresponding, \
    scielo_abstract_versions, scielo_corresponding_marks, scielo_modal_affiliations
from parseland_lib.publisher.parsers.parser import _ABSTRACT_HEADING, _CUT_ENDS, _in_other_works_block, \
    frontmatter_abstract, literatum_abstract, silverchair_abstract, silverchair_corresponding_names, world_scientific_abstract, \
    world_scientific_corresponding_names
from parseland_lib.publisher.parsers.utils import _letters_key, raw_has as _has, same_opening_text, same_person
from parseland_lib.publisher.parsers.utils import _name_tokens
from parseland_lib.utils import normalize_doi
from parseland_lib.publisher.parsers.generic import GenericPublisherParser

_BLOCK_LABELS = ("h1", "h2", "h3", "h4", "h5", "h6", "a")

# Namespaces whose pages get the generic abstract reader when the winning parser left them without one (#2239).
_GENERIC_ABSTRACT_FILL = ("pmh",)


# A peer-review report's own DOI or page: PLOS '10.1371/journal.pgph.0000105.r005' and '/peerReview?id=...', eLife's
# decision letters and author responses '10.7554/eLife.12345.sa1'. Its page carries the reviewed article's meta tags.
# Not "peer-reviewed" (repository paths: ".../peer-reviewed-articles/...").
# Also a report's own anchor on the reviewed work's page (eLife ".../articles/81573#sa2", SciPost
# ".../submissions/2106.05354v1/#report_2", NB Publish "...?id=79459#review_35150") and Publons' report pages
# ("publons.com/publon/51945721/": the "Abstract" they print is the reviewed article's) (#2239 phase 2).
_REVIEW_REPORT_URL = re.compile(
    r"peer-?review(?![a-z])|10\.1371/journal\.[a-z]+\.\d+\.r\d{3}\b|10\.7554/elife\.\d+\.sa\d\b"
    r"|#(?:sa\d+|(?:report|review)_\d+)$|//(?:www\.)?publons\.com/(?:wos-op/)?publon/\d", re.I)
# Publons: a DOI that resolves there is a peer review or an editor's decision ("10.1111/odi.14200/v2/decision1"); the
# abstract its page prints, and its description ("View 3 peer reviews of <title> on Publons"), are the reviewed
# article's or the site's (#2239 round 8: 3 of 3 on check1, gold none)
_PUBLONS_PAGE = re.compile(r"//(?:www\.)?publons\.com/(?:wos-op/)?publon/\d", re.I)


def _is_review_report_url(*urls):
    """A peer-review report's own page: its meta tags and printed abstract are the reviewed article's."""
    return any(url and _REVIEW_REPORT_URL.search(url) for url in urls)


# A part's own page (#2239 phase 2, round 3). A figure's, table's or supplement's DOI resolves to a view of that part
# (PLOS ".../article/figure?id=10.1371/journal.pone.0264292.g001", Pensoft ".../article/15061/element/2/120/") or to
# the article scrolled to it (PeerJ ".../articles/1234/#fig-1"): the page's meta tags and abstract are the whole
# article's, and a part has no abstract (78 of 33,557 sampled pages; the gold: none on both labelled ones).
_PART_PAGE_URL = re.compile(
    r"/article/figure\?id=|10\.1371/journal\.[a-z]+\.\d+\.[gts]\d{3}\b"
    r"|//[a-z0-9.-]+/article/\d+/element/\d+/\d+"
    r"|//peerj\.com/articles/(?:cs-)?\d+/?#(?:fig|table|supp)-\d+$", re.I)
# A PLOS figure or table view prints the part's own DOI under it, beside the article's in citation_doi.
_PLOS_PART_DOI = re.compile(
    r'class="article-id">\s*doi:\s*<a\s+href="https?://doi\.org/10\.1371/journal\.[a-z]+\.\d+\.[gts]\d{3}"', re.I)


_ABSTRACT_LABEL = re.compile(r"^\s*(?:abstract|abstrak|resumen|resumo|sažetak|absztrakt|zusammenfassung|summary|аннотация|"
                             r"анотація|annotation|özet|streszczenie|riassunto)\s*[:.]?\s*$", re.I)
_LABEL_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "strong", "b", "p", "div", "span", "dt", "td", "th", "label", "legend"]


def _headed_abstract(soup):
    """A page's one abstract label ("Abstract", "ABSTRACT:", "Resumen", "Sažetak", ...: an element holding only that
    word) and the text of the element right after it, when no reader found the abstract. Bespoke templates print
    nothing else around it."""
    labels = [el for el in soup.find_all(_LABEL_TAGS) if len(el.get_text()) < 40 and _ABSTRACT_LABEL.match(el.get_text(" "))
              and el.get_text(strip=True)]
    labels = [el for el in labels if not any(_ABSTRACT_LABEL.match(c.get_text(" ")) for c in el.find_all(_LABEL_TAGS))]
    if len(labels) != 1:
        return None
    label = labels[0]
    if label.find_parent(["nav", "footer", "header", "aside", "a", "button", "select", "li", "script", "noscript"]) \
            is not None or label.find_parent(attrs={"role": "complementary"}) is not None \
            or label.find_parent(class_=re.compile("sidebar")) is not None:
        return None  # (a site's side column, menus)
    from parseland_lib.publisher.parsers.parser import _in_other_works_block, _in_page_chrome
    if _in_page_chrome(label) or _in_other_works_block(label):
        return None
    word = squash(label.get_text(" "))
    holder = label
    while holder.parent is not None and holder.parent.name not in ("body", "html") \
            and squash(holder.parent.get_text(" ")) == word and len(holder.parent.find_all(True, recursive=False)) == 1:
        holder = holder.parent
    following = holder.find_next_sibling()
    if following is None or following.name in ("script", "style", "nav", "ul", "ol", "table", "form", "dl"):
        return None  # (a key-value panel: a record's "Summary" fields)
    if following.find(["h1", "h2", "h3", "h4", "h5", "h6"]) is not None:
        return None  # a block with a heading of its own (the authors' biographies) when the abstract's value is missing
    text = squash(following.get_text(" "))
    if len(text.split()) < 30 or text.startswith("ChemInform is ") or is_not_abstract(text) or re.match(
            r"(?:references|referanslar|bibliography|literatur|références)\b", text, re.I):
        return None
    return text


def _abstract_section_text(soup):
    for section in soup.find_all("section", class_="abstract"):
        if section.find_parent("section", class_="abstract") is not None or section.find("section") is not None:
            continue  # (parts with their own headings: a lay summary, the abstract proper; a reader's business)
        if section.find_parent(class_="book-info__abstract") is not None:
            continue  # a chapter page's side panel: the book's blurb
        parts = []
        for child in section.children:
            if isinstance(child, Comment) or getattr(child, "name", None) in ("script", "style"):
                continue
            if getattr(child, "name", None) in ("h1", "h2", "h3", "h4", "h5", "h6") and re.match(
                    r"^\s*abstracts?\s*$", child.get_text(), re.I):
                continue
            text = " ".join((child.get_text(" ") if getattr(child, "name", None) else str(child)).split())
            if text and getattr(child, "name", None) in ("div", "p", "section", "ul", "ol"):
                parts.append(text)
            elif text and parts and not parts[-1].endswith("\n"):
                parts[-1] += " " + text
            elif text:
                parts.append(text)
        text = "\n".join(parts)
        if len(text) >= 100:
            return text
    return None


def _has_no_abstract_of_its_own(soup, lp_content, *urls):
    """True when the page presents something that has no abstract, while its tags or text carry another item's: a
    review report (the reviewed article's), a part of an article (the article's), a person's profile (DSpace-CRIS
    researcher pages put the biography in citation_abstract and say og:type "profile")."""
    if any(url and (_REPORT_PAGE.search(url) or _PART_PAGE_URL.search(url) or _PUBLONS_PAGE.search(url))
           for url in urls):
        return True
    if _has(lp_content, 'class="article-id"') and _has(lp_content, "10.1371/journal.") and _PLOS_PART_DOI.search(
            lp_content if isinstance(lp_content, str) else lp_content.decode("utf-8", "replace")):
        return True
    if _has(lp_content, "link.springer.com/") and _is_springer_entry_without_abstract(soup):
        return True
    if _has(lp_content, "books.openedition.org/") and _is_openedition_book_part_without_abstract(soup):
        return True
    if _has(lp_content, "ArticleDetailsV4") and _is_frontiers_article_without_abstract(soup):
        return True
    if _has(lp_content, "og:type"):
        kind = _sx.find(soup, "meta", attrs={"property": "og:type"})
        return kind is not None and (kind.get("content") or "").strip().lower() == "profile"
    return False


# Frontiers' current article template heads an abstract "Abstract". An article without one (an editorial, opinion,
# commentary, data report or correction) still fills citation_abstract, with its whole body (10.3389/fmed.2025.1692433:
# 9,032 characters) or its opening lines (oxjob #3498).
def _is_frontiers_article_without_abstract(soup):
    page = _sx.find(soup, "meta", attrs={"property": "og:url"})
    if page is None or "frontiersin.org/" not in (page.get("content") or ""):
        return False
    article = _sx.find(soup, "div", class_="ArticleContent")
    if article is None or _sx.find(article, "p") is None:
        return False
    return not any(re.match(r"\s*abstract\b", h2.get_text(" "), re.I) for h2 in _sx.find_all(article, "h2"))


# An OpenEdition Books page (a chapter, a book) prints its résumé in div.resume_text / #resume (div.resumeContent per
# language); a page without one fills citation_abstract and the descriptions with the opening of its body text (shown
# as an "Extrait"), which is not an abstract.
def _is_openedition_book_part_without_abstract(soup):
    page = soup.find("meta", attrs={"property": "og:url"}) or soup.find("link", attrs={"rel": "canonical"})
    if page is None or "//books.openedition.org/" not in (page.get("content") or page.get("href") or ""):
        return False
    return soup.select_one('#resume, div.resume_text, div.resumeContent, [id^="abstract-"]') is None


# A SpringerLink reference-work entry (an encyclopedia or dictionary entry): when it prints no Abstract section, what
# the readers find (the meta description, the Introduction's or Definition's first paragraph) is the entry's opening,
# a preview of its body, not an abstract (#2239 round 8b: 6 of 6 labelled such pages, gold none; the 13 labelled
# entries with an Abstract section keep theirs).
_SPRINGER_ENTRY_URL = re.compile(r"//link\.springer\.com/(?:referenceworkentry|rwe)/10\.", re.I)


# The entry's abstract section, as SpringerLink titles it in the entry's language ("Zusammenfassung" in the German
# Kindler entries)
_SPRINGER_ABSTRACT_TITLES = {"abstract", "summary", "zusammenfassung", "résumé", "resume", "resumen", "resumo",
                             "riassunto", "samenvatting", "sammanfattning", "streszczenie", "abstrakt", "аннотация",
                             "резюме", "摘要", "要旨", "초록"}


def _is_springer_entry_without_abstract(soup):
    page = _sx.find(soup, "meta", attrs={"property": "og:url"})
    if page is None or not _SPRINGER_ENTRY_URL.search(page.get("content") or ""):
        return False
    if _sx.find(soup, "section", class_="Abstract"):
        return False
    titles = [section.get("data-title") or "" for section in _sx.find_all(soup, "section", attrs={"data-title": True})]
    titles += [h2.get_text(" ", strip=True) for h2 in _sx.select(soup, "section > h2")]
    return not any(title.strip().lower() in _SPRINGER_ABSTRACT_TITLES for title in titles)


_STRUCTURED_PARTS = re.compile(r"\b(Methods?|Results?|Conclusions?)\s*:")
# A structured abstract's opening part, as the text's first word (#2239 round 8: a meeting abstract printed under
# "Extract" is cut after "Background: ... Purpose: ... Methods: ...", before its Results)
_STRUCTURED_OPENING = re.compile(r"(?:Background|Introduction|Purpose|Objectives?|Aims?|Rationale)\s*:\s")
_STRUCTURED_LATER = re.compile(r"(?<=[.!?)])\s+(?:Purpose|Objectives?|Aims?|Methods?|Results?|Conclusions?)\s*:\s")


def _is_structured_abstract(text):
    """True when a text has a structured abstract's parts: two of "Methods:", "Results:", "Conclusions:", or it opens
    with a part's label ("Background:") and a later sentence opens another."""
    if len({p.lower()[:5] for p in _STRUCTURED_PARTS.findall(text)}) >= 2:
        return True
    return bool(_STRUCTURED_OPENING.match(text) and _STRUCTURED_LATER.search(text))


_SHORT_ABSTRACT_TAGS = [re.compile(rf"^{re.escape(n)}$", re.I)
                        for n in ("citation_abstract", "dcterms.abstract", "dc.description.abstract")]
_TITLE_TAG = re.compile(r"^(?:citation_title|dc\.title|og:title)$", re.I)


def short_named_abstract(soup):
    """An abstract of 40-200 characters from a meta tag named for one (#2239).

    The meta-tag readers keep only texts over 200 characters (shorter ones were mostly notes and placeholders), so a
    one- or two-sentence abstract (HAL, Figshare items, OJS) was lost. Only tags whose name says abstract, not
    dc.description (on repositories a note: "Thesis (M.A.)..."); at least six words, not cut ("..."), not a link, not
    a known non-abstract, and not the page's own title repeated.
    """
    metas = _sx.find_all(soup, "meta", attrs={"name": True})  # one scan of the page
    titles = None
    for name in _SHORT_ABSTRACT_TAGS:  # in this order: the first tag name that holds one wins
        for tag in metas:
            if not name.search(tag["name"]):
                continue
            text = re.sub(r"^abstract[:.]?\s*", "", (tag.get("content") or "").strip(), flags=re.I)
            if not 40 <= len(text) <= 200 or text.endswith(_CUT_ENDS) or text.startswith("http"):
                continue
            if len(text.split()) < 6 or is_not_abstract(text):
                continue
            if titles is None:
                titles = _page_titles(soup, metas)
            # ... nor the title with a label or the author's name around it ("Titolo: <title>", IRIS)
            key = _letters_key(text)
            if not any(len(t) >= 20 and t in key and len(t) >= 0.6 * len(key) for t in titles):
                return text
    return None


def _page_titles(soup, named_metas):
    titles = {_letters_key(m.get("content")) for m in named_metas if _TITLE_TAG.search(m["name"])}
    titles |= {_letters_key(m.get("content")) for m in _sx.find_all(soup, "meta", attrs={"property": "og:title"})}
    if _sx.child(soup, "title") and soup.title.string:
        titles.add(_letters_key(soup.title.string))
    return titles


def _unmangled(text):
    """UTF-8 that was read as Latin-1 and stored that way (the two characters 'Ã©' for 'é'), put right (#2239); any
    other text as it is. Only a text that is such bytes from end to end changes. For reading a value, not for what
    we return: a page stored that way is labelled as it reads (Figshare names keep their 'Ã©')."""
    if not re.search("[\u00c2-\u00f4][\u0080-\u00bf]", text):
        return text
    for codec in ("latin-1", "cp1252"):
        try:
            return text.encode(codec).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


# The tags a record page gives its item's title in. A page with creator tags and none of these describes itself.
_ITEM_TITLE_TAG = re.compile(r"^(?:(?:dc|dcterms|eprints|datacite)\.title|citation_title)$")
# "Pendurti, S (reprint author), Florida Int Univ, Dept Engn Mech, ... Miami, FL 33199 USA.": Web of Science's
# reprint address, which the Chinese Academy of Sciences repositories list as one more DC.creator
_ADDRESS_ENTRY = re.compile(r"\((?:reprint|corresponding) author\)", re.I)
_OUTSIDE_PARENTHESES_SEMICOLON = re.compile(r"[;；](?![^()]*\))")
_PARTICLE = r"(?:van|von|de|da|das|del|della|der|den|di|do|dos|du|la|le|ten|ter)"
_CAPITAL_WORD = r"[A-ZÀ-ÖØ-Þ][^\s,;()&\d]*"
# "Spindler N" (round 8): a family name and one to four capitals with no dots, the Vancouver style
_VANCOUVER_NAME = re.compile(rf"(?:{_PARTICLE}\s+)*{_CAPITAL_WORD}(?:\s+{_CAPITAL_WORD}){{0,2}}\s+[A-Z]{{1,4}}")
# "Nicolau Maués Serra-Freire": two to five capitalised words, particles between them
_GIVEN_FAMILY = re.compile(rf"{_CAPITAL_WORD}(?:\s+(?:{_PARTICLE}\s+)*{_CAPITAL_WORD}){{1,4}}")
_ET_AL = re.compile(r"et\.?\s*al\.?[,;.]?", re.I)


def _creator_names(values, repeats=False):
    """One name per person from creator tag values, in page order (#2239).

    A tag may hold several people: 'WANG, I-JONG;CHEN, PEI-JER' (NTU's repository) and Bioline's
    'Rao, C. B.; Nadiger, R. K. & Guttal, S. S.', whose '&' joins two "Family, Given" names (never split without a
    comma on both sides: "Johnson & Johnson"). A ';' inside parentheses belongs to one name (the French National
    Library's 'Roux, Antoine (19..-.... ; pédagogue)'). `repeats` keeps a name that comes twice (two people who
    share initials: 'Wang Y').

    Round 8 (check1: wrong on 6 record pages): a Vancouver list in one tag ('Spindler N, Kaatz F, Feja C', German
    Medical Science's DC.Creator; Bioline's 'Nicol BM, Prasad SB') is one person per part; in a ';' list the '&'
    before the last of two "Given Family" names joins two people ('Marinete Amorim & Nicolau Maués Serra-Freire', not
    one creator alone: that may be a body); a Web of Science reprint address is dropped whole, before its own '&'
    splits it ('Coll Chem & Chem Engn'); "et al." is not a name.
    """
    names = []
    for value in values:
        if _ADDRESS_ENTRY.search(value):
            continue
        parts = _OUTSIDE_PARENTHESES_SEMICOLON.split(value)
        listed = len([part for part in parts if part.strip()]) > 1
        for part in parts:
            pieces = re.split(r"\s+&\s+", part)
            if not (all("," in piece for piece in pieces) or (listed and all(
                    _GIVEN_FAMILY.fullmatch(piece.strip()) and not _INSTITUTION_WORD.search(piece)
                    for piece in pieces))):
                pieces = [part]
            if len(pieces) == 1 and len(vancouver := part.split(",")) > 1 and all(
                    _VANCOUVER_NAME.fullmatch(piece.strip()) for piece in vancouver):
                pieces = vancouver
            for piece in pieces:
                name = piece.strip()
                # ', ' (EPrints prints an empty creator row that way) holds no letter: not a name
                if re.search(r"[^\W\d_]", name) and not _ET_AL.fullmatch(name) and (repeats or name not in names):
                    names.append(name)
    return names


def _comma_list(value, always=False):
    """The names of a citation_authors value that lists people with commas: 'A. Coccoli, A. Bondavalli, L. Simoncini'
    (#2239). `always`: the site writes its lists that way (CiteSeerX). Anywhere else only a value that can't be one
    "Family, Given" name: no ';', three or more parts, each of two or more words."""
    parts = [part for part in value.split(",") if part.strip()]
    if always and "(" in value:  # CiteSeerX glues an unclosed '(' into its list: only a closed pair holds a comma
        parts = [part for part in re.split(r",(?![^()]*\))", value) if part.strip()]
    elif "(" in value:
        return [value]
    if ";" in value or "；" in value or len(parts) < 2:
        return [value]
    if always or (len(parts) >= 3 and all(len(part.split()) >= 2 for part in parts)):
        return parts
    return [value]


# placeholder values templates put in an author tag when the item credits no one (OpenEdition: "no author")
_NO_AUTHOR = re.compile(r"(?i)(no|without) authors?|none|n/a")


def dublin_core_authors(soup, keys=("eprints.creators_name", "dc.creator", "dcterms.creator", "dc.creator.personalname")):
    """Creators from Dublin Core / EPrints tags, in page order (#2239). Creators only: dc.contributor holds advisors
    and editors. The first tag family a page uses wins, so a page that lists its creators twice (DC and EPrints)
    keeps one list.

    Phase 2 (the first fill was wrong on 37 of 404 sampled pages): the tags must describe the item, and each value
    must be one person.
    """
    tags = {}  # tag name, lower case -> its values in page order (one scan of the page)
    for meta in _sx.find_all(soup, "meta", attrs={"name": True}):
        if value := (meta.get("content") or "").strip():
            tags.setdefault(meta["name"].lower(), []).append(value)
    # Creator tags with no title tag describe the site, not an item (the German National Library's URN resolver
    # credits its developer on every page). So do a LibGuides page's (the plural DC.Publishers is Springshare's own
    # tag): its DC.Creator is the librarian who keeps the guide a retired repository now redirects to.
    if not any(_ITEM_TITLE_TAG.match(name) for name in tags) or "dc.publishers" in tags:
        return []
    # A Dublin Core block whose identifier is the site's home page describes the site (round 8: Galiciana and the other
    # DIGIBIB portals print the portal's DC block, the government body behind it as DC.creator, on every record).
    site_ids = [v for key in ("dc.identifier", "dcterms.identifier") for v in tags.get(key, []) if v.startswith("http")]
    site_block = bool(site_ids) and all(urlparse(v).path in ("", "/") and not urlparse(v).query for v in site_ids)
    names = []
    for key in keys:
        if site_block and key.startswith(("dc.", "dcterms.")):
            continue
        if names := _creator_names(tags.get(key, [])):
            break
    citeseerx = (soup.title.get_text() if _sx.child(soup, "title") else "").lstrip().startswith("CiteSeerX")
    listed = _creator_names([name for value in tags.get("citation_authors", [])
                             for name in _comma_list(value, always=citeseerx)], repeats=True)
    # citation_authors is the page's one list for Google Scholar. When the creator tags hold all of it and more, the
    # rest is the same people again in another script ('Fouskas, Vasilios' beside 'Φούσκας, Βασίλειος'; four names
    # in Chinese, then the four in English), and the page prints the citation_authors ones.
    if not names or (listed and len(listed) < len(names) and len(names) % len(listed) == 0
                     and all(n in names for n in listed)):
        names = listed
    # A creator that repeats a title tag is the site naming itself (the Chinese Academy of Sciences repositories:
    # DCTERMS.creator = DCTERMS.title = the repository's name, on log-in walls too).
    titles = {_letters_key(v) for name, values in tags.items() if name.endswith("title") for v in values}
    # Digitised-heritage portals (Biblioteca Digital de Andalucía, Hispana) put the holding or publishing body in
    # DC.creator ("Junta de Andalucía", "Ministerio de Cultura"); the page credits no author. People only here.
    names = [n for n in names if _letters_key(n) not in titles and not _INSTITUTION_WORD.search(_unmangled(n))
             and not _ADDRESS_ENTRY.search(n) and not _NO_AUTHOR.fullmatch(n.strip())]
    # One Latin word alone is the platform's name ("Artstor" on every Artstor record), not a person's.
    if len(names) == 1 and re.fullmatch(r"[A-Za-z]+", names[0]):
        return []
    return _as_authors(names)


def _as_authors(names):
    return [{"name": n, "affiliations": [], "is_corresponding": None} for n in names]


_INSTITUTION_WORD = re.compile(
    r"\b(?:junta|ministerio|ministry|minist[eè]re|gobierno|government|gouvernement|biblioteca|library|"
    r"biblioth[eè]que|bibliothek|archivo|archives?|museo|museum|universi(?:ty|dad|dade|té|tät|tà)|institut[eo]?|"
    r"instituto|department|departamento|council|conseil|consejo|consejer[ií]a|ayuntamiento|diputaci[oó]n|"
    r"academ(?:y|ia)|society|sociedad|centro|cent(?:er|re)|lexi[ck]on)\b",
    re.I)


def pubmed_byline(soup):
    """PubMed's printed byline: full names, and a group author as its last entry (#2239). The page's
    citation_authors tag has surnames with initials and leaves the group out."""
    block = _sx.select_one(soup, "div.inline-authors div.authors-list")
    if not block:
        return []
    return [name for a in _sx.select(block, "span.authors-list-item a.full-name")
            if (name := re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip())]


def lexicon_signature(soup):
    """The signature that ends an entry of the Österreichisches Biographisches Lexikon: '(H. P. Hye)' in
    <div id="autor"> (#2239). Its DC.Creator is the lexicon's editorial body on every entry."""
    tag = _sx.select_one(soup, "div#autor.autor")
    text = re.sub(r"\s+", " ", _unmangled(tag.get_text())).strip() if tag else ""
    if not (signed := re.fullmatch(r"\((.+)\)", text)):
        return []
    return [name for part in re.split(r"\s+[–-]\s+|/|;", signed.group(1)) if (name := part.strip())]


def microdata_authors(soup):
    """The schema.org Person items a record page marks as its item's authors (#2239): the NRC Publications Archive,
    whose only creator tag names the Government of Canada, and RWTH Publications. All under one item: a listing
    marks the authors of each of its works, and those are not one byline.

    Round 8: not the items of related posts (hypotheses.org's WordPress theme marks every post's byline, none under an
    item), not a person the item labels with another role (RWTH: '(Thesis advisor)'), and a SLiMS catalogue's item
    gives its linked names without the name-type label ('AFRENI - Nama Orang')."""
    people = [person for person in _sx.select(soup, '[itemprop="author"][itemscope][itemtype*="schema.org/Person"]')
              if not _OTHER_ROLE.search(person.get_text(" ", strip=True))]
    # (RWTH serves a record as a one-hit search result: when every item sits in such a block, the item check decides)
    people = [person for person in people if not _in_other_works_block(person)] or people
    if len({id(person.find_parent(attrs={"itemscope": True})) for person in people}) != 1:
        return []
    names = []
    for person in people:
        tag = _sx.select_one(person, '[itemprop="name"]')
        links = _sx.select(person, 'a[href*="author="]') if tag is None else []
        for tag in links or [tag or person]:
            name = re.sub(r"\s+", " ", tag.get("content") or tag.get_text(" ", strip=True)).strip()
            if name and name not in names and not _INSTITUTION_WORD.search(name):
                names.append(name)
    return names


# A role label after a person's name that is not the author's (RWTH Publications: '(Thesis advisor)')
_OTHER_ROLE = re.compile(r"\((?:[^()]*\W)?(?:advis[oe]r|supervisor|editor|referee|reviewer|translator|examiner|"
                         r"contributor|betreuer|gutachter|herausgeber|hrsg)\b[^()]*\)", re.I)


def gms_byline(soup):
    """German Medical Science's byline (round 8): <ul class="metaListOfAuthors">, each full name in a <span>, its
    affiliations after ' - ', a 'corresponding author' bullet image. Its DC.Creator gives the same people as one
    'Spindler N, Kaatz F' string. The pages are UTF-8 declaring ISO-8859-1 and are labelled as UTF-8 ('Wolfram
    Lamadé'), so the text reads through _unmangled."""
    authors = []
    for item in _sx.select(soup, "ul.metaListOfAuthors > li"):
        span = _sx.find(item, "span")
        name = re.sub(r"\s+", " ", _unmangled(span.get_text(" ", strip=True))).strip() if span else ""
        if not name:
            continue
        affiliations = [re.sub(r"\s+", " ", _unmangled(text)).strip().lstrip("-").strip()
                        for text in _sx.find_all(item, string=True, recursive=False)]
        authors.append({"name": name, "affiliations": [a for a in affiliations if a],
                        "is_corresponding": _sx.find(item, "img", alt=re.compile("corresponding", re.I)) is not None})
    if not any(a["is_corresponding"] for a in authors):
        for a in authors:
            a["is_corresponding"] = None
    return authors


def record_page_authors(soup, lp_content):
    """Authors for a record page no parser found any on (#2239): the site's own byline where its tags can't give
    it, else the page's Dublin Core / EPrints creators (EPrints' eprints.creators_name, DSpace's DC.creator in any
    case, citation_authors lists), else its schema.org author items."""
    if _has(lp_content, "pubmed.ncbi.nlm.nih.gov") and (names := pubmed_byline(soup)):
        return _as_authors(names)
    if _has(lp_content, "Biographisches Lexikon") and _sx.find(soup, "meta", attrs={
            "name": re.compile(r"^dc\.creator$", re.I), "content": re.compile("Biographisches Lexikon")}):
        return _as_authors(lexicon_signature(soup))
    if _has(lp_content, "metaListOfAuthors") and (authors := gms_byline(soup)):
        return authors
    # DIGIBIB portals (Americanae, Hispana): the meta tags describe the portal; the record's own authors are its
    # "Autor/Productor" rows (#2239 round 8b)
    if _has(lp_content, "panel_ficha_dc") and is_digibib_record(soup):
        names = _creator_names(digibib_creator_values(soup))
        return _as_authors([n for n in names if not _INSTITUTION_WORD.search(n)])
    authors = dublin_core_authors(soup)
    # Figshare (and the institutional portals built on it) lists an item's creators as DataCite.contributor
    if not authors and _has(lp_content, "figshare"):
        authors = dublin_core_authors(soup, keys=("datacite.creator", "datacite.contributor"))
    if not authors and _has(lp_content, 'itemprop="author"'):
        authors = _as_authors(microdata_authors(soup))
    return authors


def _same_byline_name(parsed, tag):
    """A parsed byline name and a citation_author tag for one person: same_person, or the tag's name with a degree
    after it ('Ronald R. Grunstein FRACP, PhD' for 'Grunstein, Ronald R.')."""
    if same_person(parsed, tag):
        return True
    tag_tokens = _name_tokens(tag)
    return len(tag_tokens) >= 2 and set(tag_tokens) <= set(_name_tokens(parsed))


def _in_tag_order(authors, tag_names):
    """The parsed authors in the order of the page's citation_author tags, when the tags name the same people, each
    once (#2239). For a byline read from Springer Nature's "Authors and Affiliations" list, which groups the
    authors by affiliation (Springer, Nature, BMC: 73 of 2,199 sampled publisher pages, every one in the tags'
    order by the gold). Not a rule for every site: Juniper Publishers' tags are in another order than its byline."""
    if len(tag_names) != len(authors):
        return authors
    free = {}  # a tag's name tokens -> the places of the tags still unmatched, in page order
    for place, tag in enumerate(tag_names):
        free.setdefault(tuple(_name_tokens(tag)), []).append(place)
    # The same name first ('Wei Li' is not 'Wei Min Li'): one dict look-up each, so a 3,000-author byline costs little.
    places = []
    for author in authors:
        same = free.get(tuple(_name_tokens(author["name"])))
        places.append(same.pop(0) if same else None)
    left = sorted(place for unmatched in free.values() for place in unmatched)
    if len(left) > 100:  # shortcut: the looser match below compares every pair; past 100 leftovers, keep the order
        return authors
    for n, author in enumerate(authors):
        if places[n] is None:
            places[n] = next((place for place in left if _same_byline_name(author["name"], tag_names[place])), None)
            if places[n] is None:
                return authors
            left.remove(places[n])
    if places == sorted(places):
        return authors
    return [author for _, author in sorted(zip(places, authors), key=lambda pair: pair[0])]


def _add_byline_groups(authors, soup, tag_names):
    """Silverchair prints a group author in the byline with no info card (<span class="al-author-by">WARCEF
    Investigators</span>), so a parser that reads the cards leaves it out (#2239). Added at its place among the
    page's citation_author tags; only a name the byline itself prints."""
    for span in _sx.select(soup, ".al-authors-list span.al-author-by"):
        printed = _letters_key(span.get_text(" ", strip=True))
        for i, tag in enumerate(tag_names):
            if len(key := _letters_key(tag)) < 6 or key not in printed:
                continue
            if any(same_person(a["name"], tag) or _letters_key(a["name"]) == key for a in authors):
                continue
            place = sum(1 for earlier in tag_names[:i] if any(same_person(a["name"], earlier) for a in authors))
            marked = any(a["is_corresponding"] is not None for a in authors)
            authors.insert(place, {"name": tag, "affiliations": [], "is_corresponding": False if marked else None})
    return authors


def _ojs_english_description(soup, chosen):
    """The English DC.Description of an OJS article page, when it is English prose and the abstract chosen is another
    language's version: the start of another language's DC.Description (a tag that holds the printed text says the
    tags are its versions)."""
    versions = {}
    for tag in soup.find_all("meta", attrs={"name": re.compile(r"^dc\.description$", re.I)}):
        text = squash(html.unescape(tag.get("content") or "")).replace("\xa0", " ").strip()
        if text:
            versions.setdefault((tag.get("xml:lang") or "").lower(), []).append(text)
    english = versions.get("en") or []
    if len(english) != 1 or len(english[0].split()) < 8 or is_other_language(english[0]):
        return None
    key = _letters_key(chosen)[:60]
    if (len(key) >= 30 and any(
            _letters_key(text)[:60] == key for lang, texts in versions.items() if lang != "en" for text in texts)):
        # a translation: about as long, and carrying no numbers the chosen text lacks (not a citation note)
        if _letters_key(english[0])[:60] == key or not _translation_length(english[0], chosen) or len(re.findall(
                r"\d+", english[0])) > len(re.findall(r"\d+", chosen)) + 1:
            return None
        return english[0]
    return None


def _netloc(url):
    """The link's host, lowercased; "" for one urlparse refuses (an unclosed "[" host)."""
    try:
        return urlparse(url.strip()).netloc.lower()
    except ValueError:
        return ""


def _is_doi_router_url(url):
    """True for bare DOI router URLs (doi.org / dx.doi.org)."""
    if not url:
        return False
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return False
    return host in ("doi.org", "dx.doi.org", "www.doi.org")


def _sniff_publisher_url(soup):
    """Try to recover the actual publisher landing-page URL from the HTML.

    Looks at <link rel="canonical">, then <meta property="og:url">. Returns
    None if neither is present or both still point at doi.org (some publishers
    set canonical to the DOI link).
    """
    try:
        canonical = _sx.find(soup, "link", attrs={"rel": "canonical"})
        if canonical and canonical.get("href"):
            href = canonical.get("href").strip()
            # a relative canonical ("/doi/10.xxxx/...") takes its host from an absolute og:url
            og = soup.find("meta", attrs={"property": "og:url"})
            og = (og.get("content") or "").strip() if og is not None else ""
            if href.startswith("/") and not href.startswith("//") and re.match(r"https?://[^/\s]+\.", og) \
                    and not _is_doi_router_url(og):
                href = urljoin(og, href)
            if href and re.match(r"(?:https?:)?//", href) and not _is_doi_router_url(href):
                return href
    except Exception:
        pass
    try:
        og = _sx.find(soup, "meta", attrs={"property": "og:url"})
        if og and og.get("content"):
            href = og.get("content").strip()
            if href and not _is_doi_router_url(href):
                return href
    except Exception:
        pass
    # the Highwire tags' landing-page address (a page with neither tag still names its own abstract / full-text page)
    for name in ("citation_abstract_html_url", "citation_fulltext_html_url"):
        tag = soup.find("meta", attrs={"name": name})
        href = (tag.get("content") or "").strip() if tag is not None else ""
        if re.match(r"https?://[^/\s]+\.[^/\s]+/\S", href) and not _is_doi_router_url(href):
            return href
    # a page that names no address of its own still links its own site throughout (menus, issue links): the host
    # most of its absolute links go to, when that is a clear majority
    hosts = Counter(_netloc(a["href"]) for a in soup.find_all("a", href=True)
                    if re.match(r"https?://[^/\s]+\.[a-z]{2,}(?:[/?#]|$)", a["href"].strip(), re.I))
    hosts.pop("", None)
    total = sum(hosts.values())
    if hosts:
        host, n = hosts.most_common(1)[0]
        if n >= 10 and n >= 0.6 * total and not _is_doi_router_url("https://" + host + "/"):
            return "https://" + host + "/"
    # an Atypon (Literatum) page's own site paths (/toc/, /loi/, /action/) in its absolute links, all on one host
    own = {_netloc(a["href"]) for a in soup.find_all("a", href=True)
           if re.match(r"https?://[^/\s]+\.[a-z]{2,}/(?:toc|loi|action)/", a["href"].strip(), re.I)}
    if len(own) == 1 and soup.find("a", href=re.compile(r"^/doi/(?:abs|full|pdf|epdf|reader)/10\.")) is not None:
        host = own.pop()
        if not _is_doi_router_url("https://" + host + "/"):
            return "https://" + host + "/"
    return None


def atypon_envelope_names(soup):
    """Names whose byline link (a.author-name) carries Atypon's envelope icon (i.icon-Email), in byline order."""
    names = []
    for link in soup.select("a.author-name"):
        if link.select_one("i.icon-Email") is None:
            continue
        name = re.sub(r"\s+", " ", link.get("title") or link.get_text(" ")).strip(" *,;")
        if name and name not in names:
            names.append(name)
    return names


def _fill_affiliations_by_name(authors, pairs):
    """Give each (byline name, affiliations) pair to the one parsed author with that name, when the winning parser gave
    no author an affiliation (jci.org's byline pop-ups, #2252). A name spelled the same matches by lookup, the rest by
    same_person (N x N, but only for names spelled differently)."""
    def has_affiliation(author):  # an empty string from a template's blank slot is none
        return any((aff.get("name") if isinstance(aff, dict) else aff) for aff in author["affiliations"])
    if not pairs or any(has_affiliation(a) for a in authors):
        return
    by_key = {}
    for a in authors:
        by_key.setdefault(_letters_key(a["name"]), []).append(a)
    for name, affs in pairs:
        matches = by_key.get(_letters_key(name)) or [a for a in authors if same_person(a["name"], name)]
        if name and len(matches) == 1 and not has_affiliation(matches[0]):
            matches[0]["affiliations"] = [{"name": aff} for aff in affs]


_CORRESPONDENCE_NOTE = re.compile(
    r"(?:\baddress(?:ed)?\s+(?:all\s+)?correspondence\s+(?:and\s+reprint\s+requests\s+)?to|"
    r"\bcorrespondence\s+(?:should\s+be\s+)?(?:addressed\s+)?to|\bcorresponding\s+author|\breprint\s+requests?\s+to|"
    r"\baddress\s+for\s+correspondence\s*[:：]|\bcorrespondence\s*[:：])\s*[:：\-–—]?\s*(?:(?:Dr|Prof|Professor|Mr|Mrs|Ms)\.?\s+)?([^\n,;(<]{4,60})", re.I)


def _correspondence_note_names(soup):
    """The names the page's correspondence notes open with, in page order (the note's name runs to its first comma,
    semicolon, bracket or line end)."""
    text = "\n".join(s for s in soup.find_all(string=True)
                     if s.parent is not None and s.parent.name not in ("script", "style", "noscript", "title"))
    return [m.group(1).strip() for m in _CORRESPONDENCE_NOTE.finditer(text) if m.group(1).strip()]


def _chooser_authors(soup):
    """The names in the "Authors" row of Crossref's chooser page (div.page-explanation, "A | B")."""
    box = soup.select_one("div.page-explanation")
    for row in box.select("div.row") if box is not None else []:
        cells = row.find_all("div", class_="column", recursive=False)
        if len(cells) == 2 and cells[0].get_text(" ", strip=True).lower() in ("author", "authors"):
            return [n for n in (squash(part) for part in cells[1].get_text(" ").split("|")) if n]
    return []


def _canonical_or_og(soup):
    tag = soup.find("link", rel="canonical", href=True)
    if tag is not None:
        return tag["href"]
    tag = soup.find("meta", property="og:url", content=True)
    return tag["content"] if tag is not None else None


def _as_byline_names(authors, names):
    """Note names in their byline form: an initialled name ("Dr H. Doe" in "Please address all correspondence to")
    becomes the one byline author with that surname and first initial ("Hans Doe"); other names stay as they are."""
    out = []
    for name in names:
        tokens = re.findall(r"[^\W\d_]+", name)
        if len(tokens) >= 2 and all(len(t) == 1 for t in tokens[:-1]) and len(tokens[-1]) >= 2 and not any(
                same_person(a["name"], name) for a in authors):
            matches = [a["name"] for a in authors
                       if (parts := re.findall(r"[^\W\d_]+", a["name"])) and len(parts) >= 2
                       and parts[-1].casefold() == tokens[-1].casefold()
                       and parts[0][0].casefold() == tokens[0].casefold()]
            if len(matches) == 1:
                out.append(matches[0])
                continue
        out.append(name)
    return out


def _mark_corresponding_by_name(authors, names, add=False):
    """Fill the corresponding flag from a byline's marks when the winning parser marked no one (#1805).

    For bylines the winning parser can't read marks from: Silverchair (ACS and RSC moved there and no publisher
    parser claims the pages, so the meta-tag parser wins) and old-template Frontiers (the '*' sits outside <sup>).
    Each marked name sets the flag on the one parsed author with that name; a name that matches no author, or more
    than one, is skipped.
    """
    if not authors or (any(a["is_corresponding"] for a in authors) and not add):
        return
    for name in names:
        matches = [a for a in authors if same_person(a["name"], name)]
        if len(matches) == 1:
            matches[0]["is_corresponding"] = True
    if any(a["is_corresponding"] for a in authors):
        for a in authors:
            if a["is_corresponding"] is None:
                a["is_corresponding"] = False




# Four keys every parser may return from parse() beside authors and abstract (oxjob #2215; contract in the job's
# README). A parser that doesn't read them returns none of them, and the response carries None and False.
MAX_SECTION_CHARS = 65535  # longer than any real acknowledgments or funding section: a parser that caught the page body
MAX_REFERENCES = 5000  # the most citations a work serves; a longer list is kept to this length and never called whole


# A review report's page: eLife's "#sa2" (author response) and ".sa2" DOIs, Copernicus's "#RC1" / "#AC2" and its
# "-discussion.html" page of comments, PLOS's "/peerReview?id=" and ".r001" DOIs. Narrower than _REVIEW_REPORT_URL
# (any "peer-review" in the address): this one takes values away from site parsers too.
_REPORT_PAGE = re.compile(r"#(?:sa\d+|(?:AC|RC|CC|EC|CEC)\d+|referee-response-\d+)$|-discussion\.html(?:[?#]|$)|"
                          r"/peerReview\?id=|//elifesciences\.org/articles/[^/]+/peer-reviews/?$|"
                          r"10\.1371/journal\.[a-z]+\.\d+\.r\d{3}\b|10\.7554/elife\.\d+\.sa\d\b|"
                          r"10\.5194/[^\s#?]+-(?:AC|RC|CC|EC|CEC)\d+$", re.I)
_UNLICENSED_REPORT = re.compile(r"#(?:AC|RC|CC|EC|CEC)\d+$|/peerReview\?id=|10\.1371/journal\.[a-z]+\.\d+\.r\d{3}\b|"
                                r"10\.5194/[^\s#?]+-(?:AC|RC|CC|EC|CEC)\d+$", re.I)
# A Copernicus discussion comment's id: the "#AC1" fragment of its link or the "-rc2" ending of its DOI
_COPERNICUS_COMMENT_ID = re.compile(r"(?:#|10\.5194/[^\s#?]+-)((?:AC|RC|CC|EC|CEC)\d+)$", re.I)


def _copernicus_comment_authors(soup, authors, *urls):
    """A Copernicus discussion comment's author, as its line in the discussion list prints it ("RC2: 'Comment on
    x', Jane Doe, 1 Jan 2020"); one of the discussed work's authors keeps the byline's affiliations.
    None when the page is not such a comment or the line isn't there."""
    ids = [m.group(1).upper() for url in urls if url and (m := _COPERNICUS_COMMENT_ID.search(url))]
    if not ids:
        return None
    item = soup.find("li", id=ids[0])
    part = item.find("span", class_="part-content") if item is not None else None
    link = part.find("a", href="#" + ids[0]) if part is not None else None
    if link is None:
        return None
    line = ""
    for node in link.next_siblings:
        if getattr(node, "name", None):
            break
        line += str(node)
    parts = [p.strip() for p in re.sub(r"\s+", " ", line).strip(" ,").split(",")]
    if len(parts) < 2 or not re.search(r"\b(?:19|20)\d\d$", parts[-1]):
        return None
    name = ", ".join(parts[:-1]).strip()
    if not name or len(name) > 80:
        return None
    key = _name_key(name)
    same = [a for a in authors or [] if isinstance(a, dict) and _name_key(a.get("name")) == key]
    affiliations = list(same[0].get("affiliations") or []) if same else []
    return [{"name": name, "affiliations": affiliations, "is_corresponding": False}]
_TEMPLATE_SLOT = re.compile(r"\{\{[^{}]*\}\}")  # "{{article.fundingStatement}}": a page template nobody filled in


_SPONSOR_WORK = re.compile(r"\b(?:stud(?:y|ies)|research|article|paper|work)\b", re.I)
_SPONSOR_FUNDING = re.compile(r"\b(?:fund(?:s|ed|ing)?|financ\w*|support(?:ed)?|grants?|sponsor\w*)\b", re.I)


def _ojs_sponsor_statement(soup):
    tags = [((tag.get("xml:lang") or "").lower()[:2], " ".join((tag.get("content") or "").split()))
            for tag in soup.find_all("meta", attrs={"name": "DC.Contributor.Sponsor"})]
    tags = [(lang, text) for lang, text in tags if text]
    english = [text for lang, text in tags if lang == "en"]
    if not english or not (_SPONSOR_WORK.search(english[0]) and _SPONSOR_FUNDING.search(english[0])
                           and len(english[0].split()) >= 5):
        return None
    language = soup.find("meta", attrs={"name": "DC.Language"})
    language = (language.get("content") or "").lower()[:2] if language is not None else ""
    own = [text for lang, text in tags if lang == language]
    return (own or english)[0]


_CJK_FUNDING_LABEL = re.compile(r"^\s*基金项目\s*[:：]?\s*$")


def _cjk_funding_statement(soup):
    """A Chinese journal's labelled funding line ("<b>基金项目:</b> ..."): the funding in the article's language."""
    for label in soup.find_all(["b", "strong", "span", "td", "th", "dt", "label"], string=_CJK_FUNDING_LABEL):
        parent = label.parent
        if parent is None or label.find_parent(["option", "select", "script"]) is not None:
            continue
        text = " ".join(parent.get_text(" ").split())
        rest = re.sub(r"^基金项目\s*[:：]?\s*", "", text)
        if rest != text and 2 <= len(rest) <= 1000:
            return rest
    return None


def _section_text(value):
    """A section's text as the parser read it, or None when there is none or it can't be one."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_SECTION_CHARS:
        return None
    return tex_letters(text)  # LaTeX accents a page's MathJax source left in (#2239 round 8d)


def _statement(value, funding=False):
    """An acknowledgments or funding text, or None: a template slot nobody filled in is not one (#2239), and neither
    is conflict-of-interest text, whichever parser read it (#2239 round 8). A funding text ends where another
    declaration section's label line starts (#2239 round 8d)."""
    text = _section_text(value)
    if text and _TEMPLATE_SLOT.search(text):
        return None
    return without_coi(before_other_section(text) if funding else text)


def _references(parsed, delimited=False):
    """(references, references_complete) in page order. Every value is type-checked, so a malformed one can't raise.

    `references_complete` stays True only when the parser said True and every entry it returned is kept: an entry
    with no text, or a list cut at MAX_REFERENCES, makes the list one we can't call whole.
    """
    refs = parsed.get("references")
    if not isinstance(refs, list):
        return None, False
    kept = []
    for ref in refs[:MAX_REFERENCES]:
        raw = _section_text(ref.get("raw")) if isinstance(ref, dict) else None
        if raw is None or not any(map(str.isalpha, raw)):
            continue  # no text, or no letter: "-", ".", "***" typed where the form wanted a reference (#2239)
        kept.append({"position": len(kept) + 1, "raw": raw, "doi": normalize_doi(ref.get("doi"))})
    if not kept:
        return None, False
    return kept, (parsed.get("references_complete") is True and len(kept) == len(refs)
                  and _entries_look_whole([ref["raw"] for ref in kept], delimited))


# Entries a whole list doesn't have, whichever parser read it (oxjob #2215, 15 Nov: 7 of 223 lists called whole on
# #2239's gold were broken in these ways; downstream uses a list only when it is whole).
_FRAGMENT_START = re.compile(r"^(?:[,;%)\]}]|[-–—]\s?\d|\.{2}|…)")  # "-197, 2016. Disponível em: ...", ",n.1,2023.",
# "....citação referencia 1....." (a template's placeholder; one leading dot is a list number's, and fine)
_CONTINUATION = re.compile(r"^(?:dispon[íi]vel|available (?:at|from|online)|retrieved (?:from|on)|acess(?:o|ado) em|"
                           r"accessed|https?:|www\.|doi:)", re.I)
# "...Gdynia.2. Cwilewicz, R., ...": a numbered entry starting inside another (not "Vol.42. No.253. P. 349")
_MERGED_ENTRY = re.compile(r"[^\d\s]\.\s?\d{1,3}\.\s+[A-ZÀ-ÖØ-Þ][\w'’-]+,\s")
_HAS_DIGIT_OR_STOP = re.compile(r"[\d.,;:()]")
_LIST_HEADING = re.compile(r"referen|bibliogr|literatur|sources?\b|fuentes|kaynak|pustaka|литератур|источник", re.I)
_GLUED_ENTRY = re.compile(r"10\.\d{4,9}/\S*\d[A-ZÀ-ÖØ-Þ][a-zà-ÿ]{2,},\s")
_LEADING_NUMBER = re.compile(r"^[\[(]?(\d{1,3})[.)\]]?\s+\S")  # "1 Whitehead ...", "[12] Smith ..."
_MARKUP = re.compile(r"<[a-z][a-z0-9]*[\s>/]", re.I)  # "<strong>2024</strong>, <em>13</em>(7), 921;": a page's own
# citation in a tag, not a reference


_KEY_VALUE_START = re.compile(r"^[a-z_]+=")  # "citation_author=...": a tag's fields, not a printed entry


def _entries_look_whole(texts, delimited=False):
    """False for a list with a sign that it isn't the page's whole reference list, one entry per reference.
    `delimited`: the template marks each entry up as its own element (Springer Nature's c-article-references__item),
    so a line that starts with a link or in lower case is an entry ("http://...", "clinicaltrials.gov. A phase ..."),
    not the rest of the one before it."""
    for text in texts:
        if delimited and not _FRAGMENT_START.match(text) and not _KEY_VALUE_START.match(text):
            pass
        elif _FRAGMENT_START.match(text) or _CONTINUATION.match(text):
            return False  # the rest of the entry before it, on its own line
        if text[0].islower() and not _DATED.search(text) and not (delimited and not _KEY_VALUE_START.match(text)):
            return False  # "de Derecho y Sociedad."; a dated "de Souza, A. (2019)" is an entry
        if text.endswith(":") and len(text) < 40:
            return False  # a sub-heading inside the list ("Jurnal :", "Artikel in Press :")
        if len(_MERGED_ENTRY.findall(text)) >= 2 or _MARKUP.search(text):
            return False  # several numbered entries read as one, or markup that no printed reference carries
        if _GLUED_ENTRY.search(text):
            return False  # two entries on one line: "...https://doi.org/10.4236/ajcc.2012.11001Brini, R. (2021). ..."
    # Sub-headings printed inside the list ("Список источников" ... "Список литературы"; "Fuentes" ... "Referencias
    # bibliográficas") read as entries (#2239): two bare short lines, or one that names a list. One alone can be a
    # reference ("Summa Theologiae"), and so is "Solidworks; n.d.".
    bare = [text for text in texts if len(text) < 40 and not _HAS_DIGIT_OR_STOP.search(text)]
    if len(bare) >= 2 or any(_LIST_HEADING.search(text) for text in bare):
        return False
    numbers = [m.group(1) for text in texts if (m := _LEADING_NUMBER.match(text))]
    # every entry printed with its number: they must run 1..n (footnotes cited by a page carry gaps)
    return len(numbers) < len(texts) or _numbering_whole(numbers)


_DECLARED_CHARSET = re.compile(rb"""charset\s*=\s*["']?([\w-]+)""", re.I)
_UTF8_MULTIBYTE = re.compile(rb"[\xc2-\xf4][\x80-\xbf]")


def _soup_markup(lp_content):
    """The page as BeautifulSoup should read it. A page whose bytes are UTF-8 (every multi-byte sequence valid) while
    its meta tag declares a single-byte charset (iso-8859-2, windows-1252: the archive stored the server's UTF-8
    response with the template's old declaration) is read as UTF-8: decoded by the declaration, every accented letter
    turns into two ("Chrpová" -> "ChrpovĂĄ")."""
    if not isinstance(lp_content, bytes):
        return lp_content
    declared = _DECLARED_CHARSET.search(lp_content[:20_000])
    if declared is None or declared.group(1).lower().replace(b"_", b"-") in (b"utf-8", b"utf8"):
        return lp_content
    if not _UTF8_MULTIBYTE.search(lp_content):
        return lp_content
    # A page the declared code page can't decode at all (a byte it lacks) is left as lxml reads it: lxml stops there,
    # and no parser reads the half page (the JournalAgent case in tests/test_journalagent_fields.py).
    try:
        lp_content.decode(declared.group(1).decode("ascii"))
    except (UnicodeDecodeError, LookupError):
        return lp_content
    try:
        return lp_content.decode("utf-8")
    except UnicodeDecodeError:
        return lp_content


# oxjob #2849 (fix round 2): the reading paths the accuracy climb added call a list whole only on the hosts where their
# whole lists were checked against gold labels (dev gold v2.1, and label-v3 labels of stored pages beyond dev: at least
# 3 pages on the host, none of them a list called whole that isn't the page's whole list). On any other site the same
# template can truncate, lazy-load or nest its list (the gate's long tail of small hosts showed it: 4 such pages in
# ~40), so the list is kept but not called whole. A host is added here when labelled pages show it safe.
_ANY_HOST = object()
_CHECKED_WHOLE_HOSTS = {
    "keyed_citation_tags": ("acs.org", "aip.org", "bmj.com", "emerald.com", "iop.org", "jamanetwork.com", "muse.jhu.edu",
                            "oup.com", "redalyc.org", "rsc.org"),
    "literatum:ref__wrapper": ("cell.com",),
    "literatum:references__item": ("auajournals.org", "worldscientific.com"),
    "ojs:repaired": (),
    "ojs_themed": (),
    "research_square": (),  # 1 list in 52 not the page's whole list
    "site:degruyter": ("degruyter.com",),
    "site:dove": ("dovepress.com",),
    "site:frontiers": ("frontiersin.org",),
    "site:highwire": ("bmj.com", "jneurosci.org"),
    "site:hindawi": (),  # 1 in 30
    "site:jama": ("jamanetwork.com",),
    "site:jats_ref_layer": (),
    "site:lww": ("lww.com",),
    # Magtech is one system behind hundreds of Chinese journals, each on a host of its own, so it is trusted as a system:
    # on a fresh draw of 1,470 pages from 62 hosts, 583 lists called whole, 115 of 115 equal the count their page states,
    # and 62 read by eye (19 of them on hosts never looked at before) are the page's whole list (oxjob #4531, 1 Jan 2027)
    "site:magtech": _ANY_HOST,
    "site:mdpi": ("mdpi.com",),
    "site:plos": ("plos.org",),
    "site:pmc": (),  # 1 in 36
    "site:pubfactory": ("ajtmh.org", "ametsoc.org", "ashs.org", "thejns.org"),
    "site:sciencedirect": ("sciencedirect.com",),
    "site:scirp": ("scirp.org",),
    "site:scitation": ("scitation.org",),
    "site:silverchair": ("aacrjournals.org", "acs.org", "aip.org", "asme.org", "biologists.com", "karger.com", "oup.com",
                         "rsc.org"),
}


def _page_host(*urls):
    """The host the page was fetched from (the resolved URL first), lowercased, without "www." or a port."""
    for u in urls:
        if u and u.strip().lower().startswith(("http://", "https://")) and not _is_doi_router_url(u):
            try:
                host = (urlparse(u.strip()).hostname or "").rstrip(".").removeprefix("www.")
            except ValueError:
                continue
            if host:
                return host
    return None


def _whole_call_checked(via, *urls):
    hosts = _CHECKED_WHOLE_HOSTS.get(via, ())
    if hosts is _ANY_HOST:
        return True
    host = _page_host(*urls)
    return bool(host) and any(host == h or host.endswith("." + h) for h in hosts)


def parse_page(lp_content, namespace, resolved_url=None):
    try:
        return _parse_page(lp_content, namespace, resolved_url)
    finally:
        _sx.forget_all()  # the page's index and the one-page caches go with the page (each holds its whole tree)


def _parse_page(lp_content, namespace, resolved_url=None):
    soup = BeautifulSoup(_soup_markup(lp_content), parser='lxml', features='lxml')
    given_url = resolved_url  # before the doi.org sniff below: a review report's DOI is only in this one
    # volume, issue and pages as the page's citation meta tags state them (oxjob #1098); read before any parser runs
    biblio = meta_biblio(soup)

    # If the caller passed a bare doi.org link, the relative-PDF-URL joiner
    # downstream produces broken hosts like https://doi.org/doi/pdf/... .
    # Sniff the HTML's canonical / og:url meta to recover the actual landing
    # URL. Falls through to the original resolved_url if neither is present.
    if namespace == "doi" and _is_doi_router_url(resolved_url):
        sniffed = _sniff_publisher_url(soup)
        if sniffed:
            resolved_url = sniffed

    # read before the parsers run: Lippincott.get_authors removes the byline's <sup> marks from this soup (#2128)
    lww_names = lww_corresponding_names(soup) if namespace == "doi" and _has(
        lp_content, "ejp-article-authors-info-holder") else []
    # read before the parsers run: APS._group_affiliations removes <sup> marks from this soup (#2146)
    aps_names = aps_corresponding_names(soup) if namespace == "doi" and _has(lp_content, "contrib-notes") else []
    aps_no_one = namespace == "doi" and _has(lp_content, "contrib-notes") and not aps_names and aps_notes_mark_no_one(soup)
    aps_abs = aps_abstract(soup) if namespace == "doi" and _has(lp_content, "journals.aps.org") else None
    # scielo.br marks the corresponding author in the byline dropdown, a footnote or a correspondence note (#2149)
    scielo_marks = scielo_corresponding_marks(soup) if namespace == "doi" and _has(lp_content, "scielo.br") \
        and is_scielo_br_page(soup, resolved_url) else None
    # World Scientific marks it "Corresponding author." in the author's info card (#2211); read before the parsers
    # run (the World Scientific parser removes parts of the cards from this soup)
    ws_names = world_scientific_corresponding_names(soup) if namespace == "doi" and _has(
        lp_content, "loa-wrapper") and _has(lp_content, "wspc-site") else []
    # Copernicus marks it "CORRESPONDING AUTHOR" in the author's pop-up, or in a "Correspondence:" statement (#2218);
    # the current template's pages go to the meta-tag parser, which marks no one. A referee or author comment's DOI
    # resolves to the discussed preprint's page (".../egusphere-2025-3710/#AC1"): those marks are the preprint's.
    copernicus_comment = bool(namespace == "doi" and resolved_url and re.search(
        r"#(AC|RC|CC|EC|CEC)\d+$", resolved_url) and _has(lp_content, "copernicus.org"))
    cop_names = copernicus_corresponding_names(soup) if namespace == "doi" and _has(lp_content, "copernicus.org") and (
        _has(lp_content, "CORRESPONDING AUTHOR") or _has(lp_content, "correspondence-statement")) and not (
        copernicus_comment) else []
    # Open Journal Systems sites mark the primary contact, a lone e-mail, a starred byline or "Author for correspondence"
    # (#2166); read before the parsers run, used only when the winning parser marked no one
    ojs_page = is_ojs_page(soup, lp_content)
    ojs_marks = ojs_corresponding_marks(soup, lp_content, ojs_page) if namespace == "doi" else []
    # and print the abstract in the theme's own block (#2267). On a page that has that block the OJS reader alone
    # decides what is printed in it: the generic heading reader is kept off it below (#2239 round 4)
    ojs_blocks = ojs_abstract_blocks(soup, lp_content) if namespace == "doi" and ojs_page else []
    ojs_abs = ojs_abstract(soup, lp_content, ojs_blocks) if namespace == "doi" and ojs_page else None
    # Atypon Literatum sites name the corresponding author in a correspondence note or the author's own block (#2220);
    # read before the parsers run, used only when the winning parser marked no one
    literatum = namespace == "doi" and is_literatum_page(lp_content)
    literatum_marks = literatum_corresponding_marks(soup) if literatum and _has(lp_content, "orrespond") else None

    # Springer Link marks it on the byline link (data-corresp-id) (#2247); used only when the winning parser marked no one
    springer_names = springer_corresponding_names(soup) if namespace == "doi" and _has(
        lp_content, "data-corresp-id") else []
    # HighWire marks it by a byline link to a correspondence footnote, a "Correspondence to" note, or an e-mail tag on
    # that author only (#2252); used only when the winning parser marked no one
    highwire_marks = highwire_corresponding_marks(soup, lp_content) if namespace == "doi" and is_highwire_page(
        lp_content) else None
    # jci.org shows each author's affiliations in a byline pop-up and writes no institution tags (#2252); read before
    # the parsers run (the JCI parser removes the byline's <sup> labels), used only when no author got an affiliation
    jci_pairs = jci_affiliations(soup) if namespace == "doi" and _has(
        lp_content, 'data-dropdown="author-affiliation-') and _has(lp_content, "jci.org") else []
    # NEJM's current template prints one affiliations statement keyed by initials, or numbered affiliations for letters
    # (#3466); read before the parsers run, used only when no author got an affiliation
    nejm_host = _page_host(resolved_url, given_url) or ""
    nejm_pairs = nejm_affiliation_pairs(soup) if namespace == "doi" and _has(lp_content, "core-affiliations") and (
        nejm_host == "nejm.org" or nejm_host.endswith(".nejm.org")) else []
    # PubMed Central marks the corresponding author by a byline symbol (✉, *) keyed to its correspondence footnote, or
    # names them in that footnote (#2239 round 8); the meta-tag parser that wins its pages read neither
    pmc_names = pmc_corresponding_names(soup) if _has(lp_content, 'name="ncbi_db"') else []
    # DergiPark marks it in its own author list (#2239 round 8b): its record pages and its 2025 template go to parsers
    # that keep no mark or guess one from a '*'. Read before the parsers run (the repository parser removes the labels)
    dp_names = dergipark_corresponding_names(soup) if _has(lp_content, "/pub/@") and _has(
        lp_content, "dergipark") else None
    # A Zenodo record reached by its DOI goes to the publisher parsers, which read its citation_author tags and no
    # affiliation; the record's JSON-LD creators carry them (#2239 round 8b). Used only when no author got one.
    zenodo_pairs = zenodo_affiliations(soup) if namespace == "doi" and _has(lp_content, "zenodo.org") and _has(
        lp_content, '"affiliation"') else []
    # scielo.br's 2024 template keeps each author's institutions in its authorship modal's cards, not the byline;
    # used only when no author got an affiliation
    scielo_pairs = scielo_modal_affiliations(soup) if _has(lp_content, 'id="ModalTutors"') and (_has(
        lp_content, "author-card") or _has(lp_content, 'class="tutors"')) else []
    # SciEngine's rendered byline and numbered addresses, and PsycNET's full-text author table (#3447); used only when
    # no author got an affiliation (PsycNET's table is also the byline when no parser read one)
    sciengine_pairs = sciengine_affiliations(soup) if _has(lp_content, "address-content") and _has(
        lp_content, "sciengine") else []
    psycnet_ft_pairs = psycnet_fulltext_affiliations(soup) if _has(lp_content, "articleAuthorAffs") else []
    # PubFactory's byline pop-ups and Project MUSE's affiliation block (used only when no author got an affiliation)
    popup_pairs = pubfactory_pairs(soup) if _has(lp_content, "contributor-details-pop-up-affiliation") else []
    if not popup_pairs and _has(lp_content, "author-name") and _has(lp_content, "affiliations--list"):
        popup_pairs = anchor_pairs(soup)
    if _has(lp_content, "aff-block") and _has(lp_content, "aff-name"):
        popup_pairs += muse_pairs(soup)
    if _has(lp_content, 'id="instituciones"'):
        popup_pairs += iated_pairs(soup)
    # Research Square draws its abstract, author cards and reference list from the page's Next.js data
    rs_record = research_square_record(lp_content) if namespace == "doi" and _has(lp_content, "__NEXT_DATA__") and _has(
        lp_content, "10.21203/") else {}
    # A dataset record's people are its JSON-LD Dataset creators; ENCODE's record table prints the dataset's
    # description. Used only when no parser found authors / an abstract.
    dataset_names = dataset_creators(soup) if namespace == "doi" and _has(lp_content, "ld+json") and _has(
        lp_content, "Dataset") else []
    # any work's JSON-LD authors, when no parser found a byline (the names must be printed on the page too)
    ld_names = ld_work_authors(soup, lp_content) if _has(lp_content, "ld+json") and _has(lp_content, '"author"') else []
    encode_abstract = encode_description(soup) if namespace == "doi" and _has(lp_content, "encodeproject.org") and _has(
        lp_content, 'data-test="description"') else None

    # Springer Nature's reference list, acknowledgments and funding sections (#2239 round 6): read before the parsers
    # run, used for each key the winning parser left empty
    back_matter = springer_nature_back_matter(soup, lp_content) if _has(lp_content, "c-article-references__item") \
        or _has(lp_content, "c-article-section__content") else {}
    if not back_matter and literatum:
        back_matter = literatum_back_matter(soup, lp_content)
    if not back_matter and (ojs_page or _has(lp_content, 'id="articleCitations"')):
        back_matter = ojs_back_matter(soup)
    # OJS's Bootstrap-style themes print the list in div.article-references-content (or ...-references-value)
    if not back_matter and (_has(lp_content, "article-references-content") or _has(
            lp_content, "article-details-references-value")):
        back_matter = ojs_back_matter(soup, themed=True)
        if back_matter.get("references_complete") is not True:
            back_matter = {}  # the readers below may find the whole list
        elif back_matter.get("references"):
            back_matter["references_via"] = "ojs_themed"
    if not back_matter and _has(lp_content, "scielo"):
        back_matter = scielo_back_matter(soup, lp_content)
    for key in ("acknowledgments", "funding_statement"):
        if key not in back_matter and rs_record.get(key):
            back_matter = {**back_matter, key: rs_record[key]}
    if "references" not in back_matter and rs_record.get("references"):
        back_matter = {**back_matter, "references": [
            {"raw": text, "doi": _printed_doi(text)} for text in rs_record["references"]], "references_complete": True,
            "references_via": "research_square"}
    # a publisher template's own printed reference list, for the publishers whose parsers read none
    if "references" not in back_matter and (site_refs := site_references(soup, lp_content)):
        back_matter = {**back_matter, **site_refs}
    # any other page whose citation_reference tags print each reference's text (plain, not Highwire key=value);
    # never Cambridge Core's: its tags hold the article's footnotes, or only the entries the site resolved, never the
    # whole list, and cup.py reads the page's own list (#2222)
    if "references" not in back_matter and _has(lp_content, "citation_reference") and not (
            _has(lp_content, "cambridge.org") and is_cambridge_core_page(soup)):
        back_matter = {**plain_citation_tags(soup), **back_matter}
    # else the page's key=value citation_reference tags, its only statement of the list
    # (not on a purchase page: IUCr's "Buy article online" page carries the tags of the article it sells)
    if "references" not in back_matter and _has(lp_content, "citation_reference") and not literatum and not (
            _has(lp_content, "cambridge.org") and is_cambridge_core_page(soup)) and not _has(
            lp_content, "single-article purchase is required"):
        if (keyed := keyed_citation_tags(soup)).get("references"):
            keyed["references_via"] = "keyed_citation_tags"
        back_matter = {**back_matter, **keyed}
    # a #2849 reading path's whole call on a site it wasn't checked on: the list is kept, not called whole, unless what
    # production read in its place (SciELO's list after OJS's themed path, else the page's plain citation_reference
    # tags) is whole: then that, as before (reviews of round 2, 4 Dec)
    if back_matter.get("references_via") and back_matter.get("references_complete") is True and not _whole_call_checked(
            back_matter["references_via"], resolved_url, given_url):
        fallback = scielo_back_matter(soup, lp_content) if back_matter["references_via"] == "ojs_themed" and _has(
            lp_content, "scielo") else {}
        if fallback.get("references_complete") is not True and _has(lp_content, "citation_reference") and not (
                _has(lp_content, "cambridge.org") and is_cambridge_core_page(soup)):
            fallback = plain_citation_tags(soup)
        if fallback.get("references_complete") is True and fallback.get("references"):
            back_matter = {**back_matter, "references": fallback["references"], "references_complete": True,
                           "references_delimited": fallback.get("references_delimited") is True}
        else:
            back_matter = {**back_matter, "references_complete": False}
        back_matter.pop("references_via")
    # then any page's own "Acknowledgments" / "Funding" sections, for the keys still empty
    if not ("acknowledgments" in back_matter and "funding_statement" in back_matter):
        back_matter = {**headed_back_matter(soup, lp_content), **back_matter}
    # Atypon's funding metadata block (ACS, Emerald, T&F) prints the article's own statement in div.funding-statement,
    # beside the registered funders and award ids
    if "funding_statement" not in back_matter and _has(lp_content, 'class="funding-statement"'):
        texts = []
        for tag in soup.select("div.funding-statement"):
            text = re.sub(r"^\s*funding\s*:\s*", "", " ".join(tag.get_text().split()), flags=re.I)
            if text and text not in texts:
                texts.append(text)
        if texts:
            back_matter = {**back_matter, "funding_statement": "\n".join(texts)}
    # ACS's 2025 template: the author-information list's "Funding" item (a span header, then the statement), and the
    # acknowledgments in div.ack after a header block of their own (the heading, a copy-link button)
    if "funding_statement" not in back_matter and _has(lp_content, "author-information-subsection-header"):
        for header in soup.select("span.author-information-subsection-header"):
            statement = header.find_next_sibling("p")
            if re.match(r"^\s*funding\s*$", header.get_text(), re.I) and statement is not None:
                text = " ".join(statement.get_text(" ").split())
                if text:
                    back_matter = {**back_matter, "funding_statement": text}
                break
    if "acknowledgments" not in back_matter and _has(lp_content, 'class="ack" id="ack'):
        block = soup.select_one('div.ack[id^="ack"]')
        heading = block.find(["h2", "h3"]) if block is not None else None
        if heading is not None and re.match(r"^\s*acknowledge?ments?\s*$", heading.get_text(), re.I):
            texts = [" ".join(p.get_text(" ").split()) for p in block.find_all("p", recursive=False)]
            texts = [t for t in texts if t]
            if texts:
                back_matter = {**back_matter, "acknowledgments": "\n".join(texts)}
    # SSRN prints the declarations as <br>-separated lines in the abstract or its "Note:" paragraph ("Funding
    # Statement: ...", "Funding declaration: ...", then "Declaration of Interests: ...")
    if "funding_statement" not in back_matter and _has(lp_content, 'class="abstract-text"') and _has(
            lp_content, "ssrn") and (_has(lp_content, "Funding Statement:") or _has(lp_content, "Funding declaration:")):
        for paragraph in soup.select("div.abstract-text p, div.abstract-text ~ p"):
            lines = [""]
            for node in paragraph.descendants:
                if getattr(node, "name", None) == "br":
                    lines.append("")
                elif isinstance(node, str) and not isinstance(node, Comment):
                    lines[-1] += node
            found = [m.group(1) for line in lines if (m := re.match(
                r"^\s*Funding (?:Statement|declaration)\s*:\s*(.+)$", " ".join(line.split()), re.I))]
            if found:
                back_matter = {**back_matter, "funding_statement": found[0].strip()}
                break
    # an Experimental Biology meeting abstract (The FASEB Journal) ends with a bold "Support or Funding Information"
    # paragraph and the statement in the next one
    if "funding_statement" not in back_matter and _has(lp_content, "Support or Funding Information"):
        for label in soup.find_all(["b", "strong"], string=re.compile(r"^\s*Support or Funding Information\s*:?\s*$")):
            holder = label.parent if label.parent is not None and label.parent.name == "p" else None
            statement = holder.find_next_sibling("p") if holder is not None else None
            text = " ".join(statement.get_text(" ").split()) if statement is not None else ""
            if text and not text.startswith("This abstract is from"):
                back_matter = {**back_matter, "funding_statement": text}
                break
    # bioRxiv / medRxiv: the page's description tag runs on past the abstract into the "### Competing Interest
    # Statement" and then the funding lines ("Funder, https://ror.org/..., GRANT1, GRANT2"), which the
    # citation_funding_source tags also register
    if "funding_statement" not in back_matter and _has(lp_content, "citation_funding_source") and _has(
            lp_content, "### Competing Interest Statement"):
        tag = soup.find("meta", attrs={"name": "DC.Description"})
        tail = (tag.get("content") or "").split("### Competing Interest Statement", 1) if tag is not None else []
        if len(tail) == 2:
            paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", tail[1]) if p.strip()][1:]
            lines = []
            for paragraph in paragraphs:
                if paragraph.startswith(("#", "[", "*")):
                    break
                lines.append(paragraph)
            if lines and all(len(line) <= 400 for line in lines):
                back_matter = {**back_matter, "funding_statement": "\n".join(lines)}
    # then a funding footnote or a run-in "Funding:" label, for a funding statement no section gave (#2630)
    notes = funding_notes(soup, lp_content) if "funding_statement" not in back_matter else {}

    # read before the parsers run (the fulltext step changes this soup): openings the page marks as such (#2162)
    openings = []
    if namespace == "doi" and _has(lp_content, "taylorfrancis.com") and _has(lp_content, "first-paragraph"):
        openings.append(taylorfrancis_marked_opening(soup))
    if namespace == "doi" and _has(lp_content, "cambridge.org") and (
            _has(lp_content, 'data-abstract-type="extract"') or _has(lp_content, "Extract</h2>")):
        openings.extend(cambridge_marked_openings(soup))
    # Oxford Academic prints the opening of a work that has no abstract (a book review, a poem) under "Extract"
    # (#2239 phase 2: 2 of 2 such pages, gold none); its meta description repeats it
    # ... unless it is a structured abstract: a meeting abstract is printed under "Extract" too ("Introduction: ...
    # Methods: ... Results: ..."; European Heart Journal's congress supplements). Not the opening rule's wider
    # "says what the work does" exception: a book review's opening says what the reviewed book does (round 3: of 11
    # labelled "Extract" pages the gold has an abstract on this one kind only).
    if namespace == "doi" and _has(lp_content, "at-Extract-Title"):
        openings.extend(text for tag in _sx.select(soup, "section.abstract.extract")
                        if not _is_structured_abstract(text := tag.get_text(" ", strip=True)))
    openings = [o for o in openings if o]

    digibib_record = namespace == "pmh" and _has(lp_content, "panel_ficha_dc") and is_digibib_record(soup)
    raw_authors_and_abstract = get_authors_and_abstract(soup, namespace)
    # ojs_page: an OJS journal's footer may state the journal's own licence (#2239, round 5)
    if namespace == "doi":
        fulltext_location = parse_publisher_fulltext_location(soup, resolved_url, ojs_page)
    elif namespace == "pmh":
        fulltext_location = parse_repo_fulltext_location(soup, resolved_url, ojs_page)
    else:
        fulltext_location = None

    if raw_authors_and_abstract is None:
        authors_and_abstract = {'authors': [], 'abstract': None}
    elif isinstance(raw_authors_and_abstract, list):
        authors_and_abstract = {'authors': raw_authors_and_abstract, 'abstract': None}
    else:
        authors_and_abstract = raw_authors_and_abstract

    # Atypon's front-matter block holds the publisher's full abstract; whichever parser won the page may only
    # have its cut meta tag (RSNA, Neurology: first 200 characters or first section), so a clearly longer
    # front-matter abstract wins (#1800). "Clearly": the block's get_text adds spaces inside inline markup, so a
    # parser's own, equally complete text is a few characters shorter and must stay.
    if (front := frontmatter_abstract(soup)) and not is_not_abstract(front):
        chosen = authors_and_abstract.get('abstract')
        # ... but never another language's version over the English one ("If several language versions are shown,
        # give the English one": SAGE prints a French "Résumé" in the block beside the English "Abstract") (round 8)
        if chosen and is_english(chosen) and is_other_language(front):
            pass
        elif not chosen or is_not_abstract(chosen) or len(chosen) < 0.8 * len(front):
            authors_and_abstract['abstract'] = front

    # Frontiers' V4 article page prints its abstract first in the body; a meta tag holding another wording (an earlier
    # version's) gives way to it, whichever reader won (repository records of Frontiers articles too)
    if _has(lp_content, "ArticleDetailsV4") and (printed := Frontiers(soup)._v4_printed_abstract()) and re.sub(
            r"\W+", "", printed).lower() != re.sub(r"\W+", "", authors_and_abstract.get('abstract') or "").lower():
        authors_and_abstract['abstract'] = printed
    # ... and so does the older full-text template's (div.JournalAbstract), over a meta abstract worded otherwise
    elif _has(lp_content, 'class="JournalAbstract"') and (chosen := authors_and_abstract.get('abstract')) and (
            printed := Frontiers(soup)._journal_abstract_text()) and re.sub(
            r"\W+", "", printed).lower() != re.sub(r"\W+", "", chosen).lower():
        authors_and_abstract['abstract'] = printed

    # Silverchair's abstract section fills a page the winning parser left without one (pubs.aip.org) (#1800).
    if not authors_and_abstract.get('abstract') or is_not_abstract(authors_and_abstract['abstract']):
        if (silver := silverchair_abstract(soup)) and not is_not_abstract(silver):
            authors_and_abstract['abstract'] = silver

    # World Scientific's own abstract block fills a page the winning parser left without one (#2145).
    if not authors_and_abstract.get('abstract') or is_not_abstract(authors_and_abstract['abstract']):
        if (ws := world_scientific_abstract(soup)) and not is_not_abstract(ws):
            authors_and_abstract['abstract'] = ws

    # APS's description meta tag (its abstract) fills a page the winning generic parser left without one (#2146).
    if not authors_and_abstract.get('abstract') or is_not_abstract(authors_and_abstract['abstract']):
        if aps_abs and not is_not_abstract(aps_abs):
            authors_and_abstract['abstract'] = aps_abs

    # ... and so does an older Literatum template's printed abstract section (its tags are cut at ~200 characters)
    if not authors_and_abstract.get('abstract') or is_not_abstract(authors_and_abstract['abstract']):
        if _has(lp_content, "hlFld-Abstract") and (lit := literatum_abstract(soup)) and not is_not_abstract(lit):
            authors_and_abstract['abstract'] = lit

    # IEEE Xplore's abstract (its og:description, when the page's own record says it has one) fills a page whose
    # record lists no authors, so that the IEEE parser never ran: proceedings volumes, discussions (#2239 phase 2).
    if not authors_and_abstract.get('abstract') and namespace == "doi" and _has(
            lp_content, "xplGlobal.document.metadata") and _has(lp_content, '"sections":{"abstract":"true"'):
        if (ieee := IEEE(soup).get_abstract()) and not is_not_abstract(ieee):
            authors_and_abstract['abstract'] = ieee

    # Fills after every site's own reader (#2239), each only while the page still has no abstract. Never on a
    # peer-review report's page (it carries the reviewed article's tags and abstract) nor on World Scientific pages,
    # whose own reader above decides there (it turns down chapter previews printed under "Abstract:").
    def needs_abstract():
        chosen = authors_and_abstract.get('abstract')
        return not chosen or is_not_abstract(chosen)

    if needs_abstract():
        other_reader_decides = _is_review_report_url(given_url, resolved_url) or _has(lp_content, "wspc-site")
        generic = GenericPublisherParser(soup)
        if namespace in _GENERIC_ABSTRACT_FILL:
            # A record page whose winning parser reads no abstract (the DOAJ, HAL, DergiPark ... repository parsers
            # return authors only) gets the generic reader's: an article-level meta tag, a structured abstract
            # section, or a description tag the page prints (DOAJ record pages printed their abstract and lost it).
            if needs_abstract():
                filled = (generic.parse_abstract_meta_tags(include_seo_tags=False)
                          or generic.parse_structured_abstract_section() or generic.parse_printed_seo_description())
                if filled and not is_not_abstract(filled):
                    authors_and_abstract['abstract'] = filled
            # Then the text the page prints under its own "Abstract" heading (DOAJ, PMC, Pure portals, Redalyc ...
            # whose meta tags hold a cut snippet or nothing).
            if needs_abstract() and (headed := generic.parse_headed_abstract_section()):
                authors_and_abstract['abstract'] = headed
        elif namespace == "doi" and not other_reader_decides:
            # A publisher page whose winning parser reads authors only (PLOS returns its byline and nothing else) gets
            # the page's article-level abstract tag: citation_abstract, dcterms.abstract, dc.description. Not the
            # structured-section or printed-description readers: on publisher pages those also find related-article
            # panels and openings.
            if needs_abstract():
                filled = generic.parse_abstract_meta_tags(include_seo_tags=False)
                if filled and not is_not_abstract(filled):
                    authors_and_abstract['abstract'] = filled
            # Then the "Abstract" heading, with a main-article guard: not inside a block of other works (related
            # articles, recommendations, listings, peer-review reports), not when the page shows two different
            # abstracts. Not on an OJS page that prints the theme's abstract block: the OJS reader below decides
            # that block (it tells a book review's reference or a citation line in the abstract field from an
            # abstract, and picks among language versions). Until round 4 the heading reader never saw these blocks:
            # OJS 3's `has_sidebar` column read as chrome (#2239 phase 2).
            if needs_abstract() and not ojs_blocks and (
                    headed := generic.parse_headed_abstract_section(main_article=True)):
                authors_and_abstract['abstract'] = headed
        # Last of all, a short abstract in a tag named for one (HAL, Figshare: one or two sentences): the meta-tag
        # readers keep only texts over 200 characters, so these were lost (14 of 1,000 sampled records).
        if not other_reader_decides and needs_abstract() and (short := short_named_abstract(soup)):
            authors_and_abstract['abstract'] = short
        # And after every other reader, the description tag when it is about this item: pages that render their
        # abstract with JavaScript (DSpace 7, Redalyc, Cureus, IEEE Xplore) hold it nowhere else (#2215).
        if not other_reader_decides and needs_abstract() and (titled := generic.parse_titled_seo_description()):
            authors_and_abstract['abstract'] = titled

    # Last of all, the abstract an Open Journal Systems theme prints in its own block, on pages where no reader above
    # found one: the generic heading reader leaves that block to this one (#2267)
    if ojs_abs and needs_abstract() and not _is_review_report_url(given_url, resolved_url):
        authors_and_abstract['abstract'] = ojs_abs
    # An OJS page prints the abstract in the interface's language; its DC.Description tags hold every version, and the
    # English one is the one to give (rubric: several language versions -> English)
    if ojs_page and authors_and_abstract.get('abstract') and (english := _ojs_english_description(
            soup, authors_and_abstract['abstract'])):
        authors_and_abstract['abstract'] = english

    # A meta tag may hold one part of the abstract the page prints whole in its abstract block (PubMed's description:
    # the last part of a structured abstract; RAND's citation_abstract: two sentences of three) (#2239 phase 2, round 3)
    reader = None
    chosen = authors_and_abstract.get('abstract')
    not_its_own = bool(chosen) and _has_no_abstract_of_its_own(soup, lp_content, given_url, resolved_url)
    if chosen and isinstance(chosen, str) and not not_its_own:
        reader = GenericPublisherParser(soup)
        if whole := reader.whole_printed_abstract(chosen):
            authors_and_abstract['abstract'] = whole

    # "If several language versions are shown, give the English one": when the abstract chosen so far is in another
    # language and the page marks an abstract block as English (HAL: <div class="abstract-content en" lang="en">
    # beside its lang="fr" twin; the meta tags hold the French one only), that block is the abstract (#2239 phase 2).
    # Springer's German journals mark it <section data-title="Abstract" lang="en"> after the "Zusammenfassung".
    other_language = bool(chosen := authors_and_abstract.get('abstract')) and is_other_language(chosen)
    if other_language and _has(lp_content, 'lang="en"'):
        for block in _sx.select(soup, '[class*="abstract"][lang^="en"], section[data-title="Abstract"][lang^="en"]'):
            if _in_other_works_block(block):
                continue
            block = copy.copy(block)  # never edit the page: the block's own "Abstract" heading and its language
            for tag in _sx.find_all(block, _BLOCK_LABELS):  # switch ("en") are labels, not abstract text
                if _ABSTRACT_HEADING.match(tag.get_text()) or (tag.name == "a" and tag.get("hreflang")):
                    tag.decompose()
            text = " ".join(block.get_text(" ", strip=True).split())
            if len(text) > 200 and is_english(text):
                authors_and_abstract['abstract'] = text
                other_language = False
                break
    # scielo.br prints each version in its own section; citation_abstract holds the first
    if other_language and scielo_marks is not None:
        english = [text for text in scielo_abstract_versions(soup) if len(text) > 200 and is_english(text)]
        if english:
            authors_and_abstract['abstract'] = english[0]
            other_language = False
    # Cairn prints each version in div#article-resume; its citation_abstract tag holds the French one, or nothing
    if namespace == "doi" and (_has(lp_content, 'id="article-resume"') or _has(lp_content, "shadow-frame")):
        if _has(lp_content, "cairn.info"):
            english, first = cairn_abstracts(soup)
            if english and (other_language or not chosen) and is_english(english):
                authors_and_abstract['abstract'] = english
                other_language = False
            elif first and not chosen and not is_not_abstract(first):
                authors_and_abstract['abstract'] = first
    # ... or prints the versions as values of one field, each in its own element (DSpace 7: the tags hold the first)
    if other_language and reader is not None and (twin := reader.english_sibling_version(chosen)):
        authors_and_abstract['abstract'] = twin

    # A record page no parser found authors on gets its Dublin Core / EPrints creators (EPrints'
    # eprints.creators_name, DSpace's DC.creator in any case, citation_authors lists) (#2239). Record pages only:
    # on publisher pages the creator tags would change which publisher parser wins.
    if namespace == "pmh" and not authors_and_abstract.get('authors'):
        authors_and_abstract['authors'] = record_page_authors(soup, lp_content)
    # ... and a publisher page no parser found a byline on gets the people its citation_authors tag names (small
    # publishers' templates: Horizon Research, OJS forks). Not its Dublin Core creators: those stay unclaimed there.
    elif namespace == "doi" and not authors_and_abstract.get('authors') and _has(lp_content, "citation_authors"):
        authors_and_abstract['authors'] = dublin_core_authors(soup, keys=())
    if rs_record.get("abstract"):
        authors_and_abstract['abstract'] = rs_record["abstract"]
    if not authors_and_abstract.get('authors') and dataset_names:
        authors_and_abstract['authors'] = [{"name": name, "affiliations": [], "is_corresponding": None}
                                           for name in dataset_names]
    if not authors_and_abstract.get('authors') and ld_names:
        authors_and_abstract['authors'] = [{"name": name, "affiliations": [], "is_corresponding": None}
                                           for name in ld_names]
    if not authors_and_abstract.get('abstract') and encode_abstract:
        authors_and_abstract['abstract'] = encode_abstract
    # Copernicus Meetings (EGU and other conference abstracts) write no abstract tag: the abstract is the page's
    # COMO HTML content block
    if not authors_and_abstract.get('abstract') and _has(lp_content, "co_mto_htmlabstract-content"):
        block = soup.select_one("div.co_mto_htmlabstract-content")
        parts = [" ".join(t.get_text(" ").split()) for t in block.find_all(recursive=False)] if block else []
        text = "\n".join(p for p in parts if p)
        if len(text) > 100:
            authors_and_abstract['abstract'] = text
    # A Zenodo record prints its description, however short, in div.record-description (the meta-tag readers keep
    # only longer texts)
    if not authors_and_abstract.get('abstract') and _has(lp_content, 'class="record-description"') and _has(
            lp_content, "zenodo") and (box := soup.select_one("div.record-description")) is not None:
        authors_and_abstract['abstract'] = squash(box.get_text(" ")) or None
    # DIN Media's standard page describes the document under its "Einführungsbeitrag" (introduction) heading
    if not authors_and_abstract.get('abstract') and _has(lp_content, 'id="einfuehrungsbeitrag"') and (
            heading := soup.find(id="einfuehrungsbeitrag")) is not None and (
            body := heading.find_next_sibling("div", class_="rte-text")) is not None:
        paras = [squash(p.get_text(" ")) for p in body.find_all("p")] or [squash(body.get_text(" "))]
        authors_and_abstract['abstract'] = " ".join(p for p in paras if p) or None
    # An OSTI Award DOI record: the award's investigators (with their numbered institutions) and its description
    if not authors_and_abstract.get('authors') and _has(lp_content, "award-doi-service") and (
            award := osti_award_record(soup)):
        authors_and_abstract['authors'] = award["authors"]
        if not authors_and_abstract.get('abstract'):
            authors_and_abstract['abstract'] = award["abstract"]
    # An APA PsycNET record: the APA citation's authors and the record's abstract, where no reader found them
    if _has(lp_content, "psycnet") and _has(lp_content, 'class="citation"') and is_psycnet_record(soup, lp_content):
        if not authors_and_abstract.get('authors'):
            authors_and_abstract['authors'] = [{"name": n, "affiliations": [], "is_corresponding": None}
                                               for n in psycnet_authors(soup)]
        if not authors_and_abstract.get('abstract'):
            authors_and_abstract['abstract'] = psycnet_abstract(soup)
    if not authors_and_abstract.get('authors') and psycnet_ft_pairs:
        authors_and_abstract['authors'] = [{"name": n, "affiliations": affs, "is_corresponding": None}
                                           for n, affs in psycnet_ft_pairs]
    # A Nomos / Beck eLibrary page (pl-* template): the document card's ghost tags (each a search link "qa=<name>")
    # are the work's authors (a chapter's card shows the book's)
    if not authors_and_abstract.get('authors') and _has(lp_content, "pl-card--document"):
        card = soup.select_one(".pl-card--document .pl-card__tags")
        names = [squash(a.get("data-tippy-content") or a.get_text(" ")) for a in card.select("a.pl-tag--ghost")
                 if "qa=" in (a.get("href") or "")] if card is not None else []
        authors_and_abstract['authors'] = [{"name": n, "affiliations": [], "is_corresponding": None}
                                           for n in dict.fromkeys(n for n in names if n)]
    # Erich Schmidt Verlag's NAWS platform (meta naws_abk): no citation tags; the byline is ul.authors under the h1,
    # each name a search link (q="Given Family", without the printed titles), and the teaser text p.detail after it
    if _has(lp_content, 'name="naws_abk"') and (byline := soup.select_one("h1 ~ ul.authors")) is not None:
        if not authors_and_abstract.get('authors'):
            names = []
            for link in byline.select("li.author a[href]"):
                q = re.search(r"/q/%22(.+?)%22/", link["href"])
                name = squash(unquote_plus(q.group(1))) if q else squash(link.get_text(" "))
                if name and name not in names:
                    names.append(name)
            authors_and_abstract['authors'] = [{"name": n, "affiliations": [], "is_corresponding": None} for n in names]
        teaser = byline.find_next_sibling("p", class_="detail")
        text = squash(teaser.get_text(" ")) if teaser is not None else ""
        if not authors_and_abstract.get('abstract') and len(text.split()) >= 20:
            authors_and_abstract['abstract'] = text
    # An Atypon core-template page whose reader found no abstract (an e-reader page's Details panel, a book's
    # landing page) prints it in <section class="abstract"> under its heading
    if not authors_and_abstract.get('abstract') and _has(lp_content, '<section class="abstract"'):
        authors_and_abstract['abstract'] = _abstract_section_text(soup)
    # A bespoke page's one "Abstract" label and the block after it, where no reader found the abstract (not a Taylor &
    # Francis, Cambridge or World Scientific book page: their labelled chapter openings and summaries are parked; not
    # another item's page)
    if not authors_and_abstract.get('abstract') and not _has(lp_content, "taylorfrancis.com") \
            and not _has(lp_content, "cambridge.org/core") and not _has(lp_content, "wspc-site") and (headed := _headed_abstract(soup)) \
            and not _has_no_abstract_of_its_own(soup, lp_content, given_url, resolved_url) \
            and not _is_review_report_url(given_url, resolved_url):
        authors_and_abstract['abstract'] = headed
    # A stored PDF.js viewer (arXiv's /pdf/ links): its text layer is the page's only text. Its first page's byline
    # and "Abstract" fill what no reader found.
    if _has(lp_content, 'class="textLayer"'):
        if not authors_and_abstract.get('authors'):
            authors_and_abstract['authors'] = pdf_viewer_authors(soup)
        if not authors_and_abstract.get('abstract'):
            authors_and_abstract['abstract'] = pdf_viewer_abstract(soup)

    # schema.org microdata authors, when nothing else named one
    if not authors_and_abstract.get('authors') and namespace == "doi" and _has(lp_content, 'itemprop="author"'):
        authors_and_abstract['authors'] = [{"name": name, "affiliations": [], "is_corresponding": None}
                                           for name in work_microdata_authors(soup)]
    # Crossref's multiple-resolution chooser page lists the work's details in label / value rows ("Authors": "Jane
    # Doe | John Roe")
    if not authors_and_abstract.get('authors') and _has(lp_content, "page-explanation") and _has(lp_content, "crossref"):
        authors_and_abstract['authors'] = [{"name": name, "affiliations": [], "is_corresponding": None}
                                           for name in _chooser_authors(soup)]

    # a versioned deposit's note before the text ("[Version 2 of original DOI 10.x/y — see: <url>] ...") is not the
    # abstract's
    if isinstance(chosen := authors_and_abstract.get('abstract'), str) and chosen.startswith("[Version "):
        authors_and_abstract['abstract'] = re.sub(r"^\[Version \d+ of original DOI [^\]]{0,300}\]\s*", "", chosen) or None
    # ... nor the citation line a description meta tag runs on into ("... How to Cite: (2001) “Title”, Journal 12(4)")
    if isinstance(chosen := authors_and_abstract.get('abstract'), str) and (
            cite := re.search(r"\s+How to [Cc]ite:\s.{0,400}$", chosen)) and cite.start() >= 20:
        authors_and_abstract['abstract'] = chosen[:cite.start()]

    # A text the publisher marks on its page as the work's opening is body text, not its abstract, whichever parser
    # won the page: the generic parser reads the same opening from the meta tags (#2162). T&F books mark it
    # "first-paragraph" in their product data, Cambridge Core as an "extract".
    if (chosen := authors_and_abstract.get('abstract')) and any(same_opening_text(chosen, o) for o in openings):
        authors_and_abstract['abstract'] = None
    if namespace == "doi" and _has(lp_content, "jamanetwork.com") and ama_cut_opening(
            soup, authors_and_abstract.get('abstract')):
        authors_and_abstract['abstract'] = None
    # Nor is another item's abstract this page's, whichever reader found it: a review report's page carries the
    # reviewed article's, a figure's or table's page the whole article's, a person's profile a biography (round 3).
    if not_its_own:
        authors_and_abstract['abstract'] = None

    # An F1000 (Research, Wellcome Open Research, Gates Open Research) referee report's DOI resolves to the reviewed
    # article's page at "#referee-response-<id>": the report's authors are its reviewers, named with their
    # affiliations in the report's own block (the one holding #report-metadata-<id>)
    if report_id := next((m.group(1) for url in (given_url, resolved_url)
                          if url and (m := _F1000_REPORT_URL.search(url))), None):
        reviewers = f1000_reviewers(soup, report_id)
        if reviewers is not None:
            authors_and_abstract['authors'] = reviewers

    if authors_and_abstract and authors_and_abstract.get('authors'):
        authors = []
        for author in authors_and_abstract['authors']:
            # handle both dict and object formats
            name = author.get("name", "") if isinstance(author, dict) else getattr(author, "name", "")
            if not re.search(r"[^\W\d_]", name or ""):  # a blank or tab-only name is no author (round 8)
                continue
            affiliations = (
                [{"name": aff} for aff in author.get("affiliations", [])]
                if isinstance(author, dict)
                else [{"name": aff} for aff in getattr(author, "affiliations", [])]
            )
            is_corresponding = (
                author.get("is_corresponding", None)
                if isinstance(author, dict)
                else getattr(author, "is_corresponding", None)
            )
            authors.append({
                "name": name,
                "affiliations": affiliations,
                "is_corresponding": is_corresponding,
            })
        # Two bylines the page's citation_author tags put right (#2239): Springer Nature's affiliation list gives
        # the authors grouped by affiliation, and Silverchair prints a group author no info card holds.
        grouped = len(authors) > 1 and _has(lp_content, "c-article-author-affiliation__list")
        byline_group = _has(lp_content, "al-author-by")
        if namespace == "doi" and (grouped or byline_group) and _has(lp_content, "citation_author"):
            tag_names = [name for meta in _sx.find_all(soup, "meta", attrs={"name": "citation_author"})
                         if (name := (meta.get("content") or "").strip())]
            if byline_group:
                authors = _add_byline_groups(authors, soup, tag_names)
            if grouped:
                authors = _in_tag_order(authors, tag_names)
        authors_and_abstract['authors'] = authors
        _fill_affiliations_by_name(authors, jci_pairs)
        _fill_affiliations_by_name(authors, nejm_pairs)
        _fill_affiliations_by_name(authors, zenodo_pairs)
        _fill_affiliations_by_name(authors, scielo_pairs)
        _fill_affiliations_by_name(authors, popup_pairs)
        if sciengine_pairs:
            # SciEngine pages often print their citation_author tags twice (#3447): one copy, so each name pairs once
            half = len(authors) // 2
            if half and len(authors) % 2 == 0 and [a["name"] for a in authors[:half]] == [
                    a["name"] for a in authors[half:]]:
                del authors[half:]
            _fill_affiliations_by_name(authors, sciengine_pairs)
        _fill_affiliations_by_name(authors, psycnet_ft_pairs)
        _fill_affiliations_by_name(authors, rs_record.get("affiliations"))
        # a plain byline block: names with <sup> numbers, then one <br>-line per number (small journal templates);
        # its "*" marks the corresponding author when no one is marked
        if authors and not any(aff for a in authors for aff in a["affiliations"]) and _has(lp_content, "<sup") and (
                block_pairs := sup_block_pairs(soup)):
            _fill_affiliations_by_name(authors, [(name, affs) for name, affs, _ in block_pairs])
            if not any(a.get("is_corresponding") for a in authors) and any(star for _, _, star in block_pairs):
                _mark_corresponding_by_name(authors, [name for name, _, star in block_pairs if star])
        # Copernicus pages mark the corresponding authors themselves (#2218): those marks replace any the winning
        # parser guessed (the meta-tag parser marks only the authors its e-mail tags pair with, often one of two)
        if cop_names and any(same_person(a["name"], n) for a in authors for n in cop_names):
            for a in authors:
                a["is_corresponding"] = None
            _mark_corresponding_by_name(authors, cop_names)
        # ... and so do PubMed Central's (#2239 round 8): its template's marks replace the meta-tag parser's guesses
        if pmc_names and any(same_person(a["name"], n) for a in authors for n in pmc_names):
            for a in authors:
                a["is_corresponding"] = None
            _mark_corresponding_by_name(authors, pmc_names)
        # ... and DergiPark's (#2239 round 8b); [] = only English "Primary Author" labels, which mark no one (#2268)
        if dp_names is not None and (not dp_names or any(same_person(a["name"], n) for a in authors for n in dp_names)):
            for a in authors:
                a["is_corresponding"] = None
            _mark_corresponding_by_name(authors, dp_names)
        if aps_no_one:
            for a in authors:
                a["is_corresponding"] = False
        # APS's notes name every corresponding author; a winner that marked some of them (its e-mail tag pairs with
        # one) gets the rest
        if aps_names and any(a["is_corresponding"] for a in authors) and all(
                any(same_person(a["name"], n) for n in aps_names) for a in authors if a["is_corresponding"]):
            _mark_corresponding_by_name(authors, aps_names, add=True)
        if authors and not any(a["is_corresponding"] for a in authors):
            if _has(lp_content, "al-author-name"):
                _mark_corresponding_by_name(authors, silverchair_corresponding_names(soup))
            elif _has(lp_content, '<div class="authors"') and _has(lp_content, "/10.3389/"):
                _mark_corresponding_by_name(authors, frontiers_corresponding_names(soup))
            elif lww_names:
                _mark_corresponding_by_name(authors, lww_names)
            elif aps_names:
                _mark_corresponding_by_name(authors, aps_names)
            elif scielo_marks:
                _mark_corresponding_by_name(
                    authors, pick_scielo_corresponding([a["name"] for a in authors], scielo_marks))
            elif namespace == "doi" and _has(lp_content, '"correspondingAuthor"'):
                # Research Square flags it in the page's embedded Next.js data, not in the byline HTML (#2153)
                _mark_corresponding_by_name(authors, research_square_corresponding_names(lp_content))
            elif ws_names:
                _mark_corresponding_by_name(authors, ws_names)
            elif literatum_marks:
                _mark_corresponding_by_name(
                    authors, pick_literatum_corresponding([a["name"] for a in authors], literatum_marks))
            elif springer_names:
                _mark_corresponding_by_name(authors, springer_names)
            elif ojs_marks:
                _mark_corresponding_by_name(authors, pick_ojs_corresponding([a["name"] for a in authors], ojs_marks))
            elif highwire_marks:
                _mark_corresponding_by_name(
                    authors, pick_highwire_corresponding([a["name"] for a in authors], highwire_marks))
        # Emerald's article footnote names its contact author: "Hai Jiang can be contacted at: [e-mail]"
        if authors and not any(a["is_corresponding"] for a in authors) and _has(lp_content, "can be contacted at"):
            _mark_corresponding_by_name(authors, [m.group(1) for tag in soup.select("div.article-footnote") if (
                m := re.match(r"\s*(.{3,80}?)\s+can be contacted at\b", tag.get_text(" ")))])
        # Atypon's byline accordion marks the corresponding author with an envelope icon in the name link
        if authors and not any(a["is_corresponding"] for a in authors) and _has(lp_content, "icon-Email"):
            _mark_corresponding_by_name(authors, atypon_envelope_names(soup))
        # A correspondence note that names one of the byline's authors marks that author, where nothing else did
        # ("Address correspondence to Jane A. Doe, MD, ...", "Correspondence: Jane Doe, Department of ...")
        if authors and not any(a["is_corresponding"] for a in authors) and (
                _has(lp_content, "orrespond") or _has(lp_content, "eprint request")):
            _mark_corresponding_by_name(authors, _as_byline_names(authors, _correspondence_note_names(soup)))
        # On a Copernicus comment's page every mark is the discussed preprint's, whichever reader found it: the
        # meta-tag parser reads the same pop-up as the Copernicus reader that is switched off above (#2239)
        if copernicus_comment and any(a["is_corresponding"] for a in authors):
            for a in authors:
                a["is_corresponding"] = None

    # Merge into a single response
    response = authors_and_abstract
    response.update(fulltext_location or {})
    # A DIGIBIB record's PDF is in its harvested metadata, not in a link the PDF finder reads (#2239 round 8b)
    if namespace == "pmh" and not response.get("pdf_url") and digibib_record:
        response["pdf_url"] = digibib_pdf(soup)
    # Figshare's "Download" link serves whatever the item's file is (a TIFF figure, a spreadsheet): it is a PDF link
    # only when the item lists a PDF file (#2239: 15 of 1,000 sampled records were figures and datasets).
    if ("/ndownloader/files/" in (response.get("pdf_url") or "")
            and not _has(lp_content, "application\\u002Fpdf") and not _has(lp_content, "application/pdf")):
        response["pdf_url"] = None

    # A Lippincott journal's home page (canonical ".../pages/default.aspx") lists featured articles: their PDF links
    # and licences are other works'
    if _has(lp_content, "journals.lww.com") and _has(lp_content, "/pages/default.aspx"):
        canonical = soup.find("link", attrs={"rel": "canonical"})
        if canonical is not None and re.search(r"//journals\.lww\.com/[^/]+/pages/default\.aspx$",
                                                canonical.get("href") or "", re.I):
            response["pdf_url"] = None
            response["license"] = None

    # A Nomos / Beck eLibrary issue page (its contents listed as search-result cards, each a "Kapitelvorschau" button):
    # the download link is the whole issue's, not a work's
    if response.get("pdf_url") and "/document/download/pdf/" in response["pdf_url"] and _has(
            lp_content, "search-result-main-link") and len(soup.select("button.search-result-main-link")) >= 2:
        response["pdf_url"] = None

    # A review report's page (a referee report, an author comment) offers the reviewed work's PDF, not the report's
    # (a Copernicus comment's "Supplement" file is an attachment, not the comment's full text)
    if response.get("pdf_url") and any(url and _REPORT_PAGE.search(url) for url in (given_url, resolved_url)):
        response["pdf_url"] = None

    # A "PDF" link to a site's root, or back to the landing page itself (eurekaselect's citation_pdf_url is the
    # article page; a "Recommend" mailto's site link), is not a PDF
    if response.get("pdf_url") and _is_page_itself(response["pdf_url"], soup, given_url):
        response["pdf_url"] = None

    # A Copernicus Meetings abstract's PDF is its "Abstract PDF download" (?pdf) link; the other file links there are
    # the presentation material's (a QR code image, slides, a poster)
    if _has(lp_content, "co_mto_htmlabstract-content"):
        link = soup.select_one('a.abstractPDF[href], a[title="Abstract PDF download"][href]')
        response["pdf_url"] = link["href"] if link is not None and link["href"].startswith("http") else None

    # A link to an image, archive, data or media file is never the PDF, whichever reader found it (#2239 round 6:
    # Zenodo figure records offered their .jpg download, InvenioRDM records a zip of every file).
    # (the PDF finder already skips such links; this guards the other paths: doc links, BHL views)
    if is_not_pdf_file(response.get("pdf_url")):
        response["pdf_url"] = None
    # ... nor a download button whose file name says it is one ('<a download="88_133c.jpg" href=".../download/...">')
    if response.get("pdf_url") and _has(lp_content, "download=") and (button := soup.find(
            "a", href=response["pdf_url"], download=True)) is not None and is_not_pdf_file(
            "https://x/" + (button.get("download") or "")):
        response["pdf_url"] = None

    # Research Square's citation_pdf_url names the "latest.pdf" alias; the page's download button links the version
    # the page shows (".../v2.pdf?c=..."), which is the work's file
    if (latest := re.match(r"(https?://(?:www\.)?researchsquare\.com/article/[^/]+/)latest\.pdf$",
                           response.get("pdf_url") or "")):
        shown = soup.find("a", href=re.compile("^" + re.escape(latest.group(1)) + r"v\d+\.pdf(?:\?c=\d+)?$"))
        if shown is not None:
            response["pdf_url"] = shown["href"]

    # Baishideng's journals (F6Publishing) serve every file through DownLoadFile.aspx; the article itself is TypeId=1
    # ("Full Article with Cover (PDF)", "全文 (PDF)"), the others are the Word file, review reports and forms
    if not response.get("pdf_url") and _has(lp_content, "DownLoadFile.aspx"):
        for link in soup.find_all("a", href=re.compile(r"/DownLoadFile\.aspx\?Type=Digital&TypeId=1&", re.I)):
            if "(PDF)" in link.get_text(" ") and link["href"].startswith("http"):
                response["pdf_url"] = link["href"]
                break

    # A PDF file linked only by a PDF icon (no text) is the work's file when it is the one such link and no other PDF
    # was found; a site's manual, guide, policy or form is not, nor a file on another site or in the site's menus
    own_host = next((_netloc(u).removeprefix("www.") for u in (resolved_url, _canonical_or_og(soup))
                     if u and u.startswith("http") and not _is_doi_router_url(u)), None) \
        if not response.get("pdf_url") and namespace == "doi" and _has(lp_content, ".pdf") else None
    if own_host:
        icon_links = set()
        for link in soup.find_all("a", href=re.compile(r"^https?://[^?#]+\.pdf$", re.I)):
            img = link.find("img")
            if link.get_text(strip=True) or img is None or not re.search(
                    "pdf", (img.get("src") or "") + (img.get("alt") or ""), re.I):
                continue
            if _netloc(link["href"]).removeprefix("www.") != own_host or link.find_parent(
                    ["nav", "header", "footer", "aside"]) is not None:
                continue
            if re.search(r"manual|guide|polic|template|form|instruction|terms|catalog|brochure",
                         link["href"].rsplit("/", 1)[-1], re.I):
                continue
            icon_links.add(link["href"])
        if len(icon_links) == 1:
            response["pdf_url"] = icon_links.pop()

    # A chapter page's "Download Book PDF" (the whole book's file, named for its ISBN) is not the chapter's PDF
    if re.search(r"/deliver/fulltext/97[89]\d{10}\.pdf$", response.get("pdf_url") or "") and soup.find(
            "meta", attrs={"name": "citation_inbook_title"}) is not None:
        response["pdf_url"] = None
    urls = []
    if response.get("pdf_url"):
        urls.append({"url": response["pdf_url"], "content_type": "pdf"})
    if response.get("resolved_url"):
        urls.append({"url": response["resolved_url"], "content_type": "html"})

    # A peer-review report's own page (an eLife author response, a Copernicus referee comment, a PLOS review) prints
    # the reviewed article's reference list, acknowledgments and funding, not the report's: none of them is the
    # report's, whichever reader found them (#2239).
    if any(url and _REPORT_PAGE.search(url) for url in (given_url, resolved_url)):
        back_matter, notes = {}, {}
        response.update(acknowledgments=None, funding_statement=None, references=None, references_complete=False)
    # the page template's back matter fills each key the winning parser left empty (#2239 round 6)
    for key in ("acknowledgments", "funding_statement"):
        if not response.get(key) and back_matter.get(key):
            response[key] = back_matter[key]
    # then the page's funding notes (#2630); a funding note the acknowledgments already print is theirs: a combined
    # section leaves funding_statement empty
    note = notes.get("funding_statement")
    if not response.get("acknowledgments") and notes.get("acknowledgments"):
        response["acknowledgments"] = notes["acknowledgments"]
    elif notes.get("thanked_funding"):  # the acknowledgments came from elsewhere: a thanking note's funding sentences
        note = "\n".join(filter(None, (note, notes["thanked_funding"])))
    acknowledgments = response.get("acknowledgments") if isinstance(response.get("acknowledgments"), str) else ""
    if not response.get("funding_statement") and note and _letters_key(note[:80]) not in _letters_key(acknowledgments):
        response["funding_statement"] = note
    # Open Journal Systems' "Supporting agencies" field (DC.Contributor.Sponsor), where it holds a sentence about the
    # work's funding ("The study was carried out with the financial support of ..."), not a list of agencies: in the
    # article's language
    if not response.get("funding_statement") and _has(lp_content, "DC.Contributor.Sponsor"):
        response["funding_statement"] = _ojs_sponsor_statement(soup)
    # a Chinese journal's labelled funding line wins over the parallel English version
    if "基金项目".encode() in lp_content[:2_000_000] if isinstance(lp_content, bytes) else False:
        response["funding_statement"] = _cjk_funding_statement(soup) or response.get("funding_statement")
    if not response.get("references") and back_matter.get("references"):
        response["references"] = back_matter["references"]
        response["references_complete"] = back_matter["references_complete"]
        delimited = back_matter.get("references_delimited") is True
    else:
        delimited = False

    references, references_complete = _references(response, delimited)

    # OpenEdition Books names its licence in the copyright meta tag ("© Presses universitaires de Rennes, 2011 Licence
    # OpenEdition Books", or the licence page's address https://www.openedition.org/12554): a publisher's own licence
    if not response.get("license") and _has(lp_content, "OpenEdition") and (
            copyright_tag := soup.find("meta", attrs={"name": "copyright"})) is not None and re.search(
            r"Licence OpenEdition Books|openedition\.org/12554\b", copyright_tag.get("content") or ""):
        response["license"] = "publisher-specific-oa"

    # A Copernicus discussion comment's or a PLOS review's page states the discussed article's licence ("This work is
    # distributed under ..."), which the gold doesn't give the comment (F1000 and eLife reports carry their own)
    if response.get("license") and any(url and _UNLICENSED_REPORT.search(url) for url in (given_url, resolved_url)):
        response["license"] = None

    # A Copernicus discussion comment's page carries the discussed work's byline; the comment is its writer's
    if (comment_authors := _copernicus_comment_authors(soup, response.get("authors"), given_url, resolved_url)):
        response["authors"] = comment_authors

    # reorder the response
    ordered_response = {
        "authors": _without_chula_thesis_advisors(soup, lp_content, _without_placeholder_names(_without_degrees(
            _tidy_names(_without_repeated_list(_one_language_byline(soup, response.get("authors", [])))))),
            given_url, resolved_url),
        "urls": urls,
        "license": response.get("license"),
        "version": response.get("version"),
        # one check for every parser: placeholders, site blurbs and SEO templates are not abstracts (#1800)
        # ... and of several language versions run together, the English one (#2239 phase 2)
        "abstract": clean_abstract(english_part(response.get("abstract"))),
        # acknowledgments, funding statement and reference list from the same winning parse (#2215)
        "acknowledgments": _statement(response.get("acknowledgments")),
        "funding_statement": _statement(response.get("funding_statement"), funding=True),
        "references": references,
        "references_complete": references_complete,
        # {volume, issue, first_page, last_page} from citation_* / PRISM meta tags, or None (oxjob #1098)
        "biblio": biblio,
    }

    # A "summary" that only repeats the page's own title (a SpringerLink chapter whose Abstract section holds the
    # chapter heading again) describes nothing: no abstract
    if (abstract := ordered_response["abstract"]) and len(abstract) <= 300 and len(
            key := _letters_key(abstract)) >= 10 and key in _page_titles(soup, soup.find_all("meta", attrs={"name": True})):
        ordered_response["abstract"] = None

    # A supplementary file's own DOI (Frontiers' "10.3389/<article>.s002", PeerJ's ".../supp-2") resolves to
    # the parent article's page: the authors, abstract, PDF, licence and back matter printed there are the article's,
    # and the file has none of its own.
    if namespace == "doi" and given_url and _SUPPLEMENT_DOI.search(given_url):
        ordered_response.update(authors=[], abstract=None, license=None, acknowledgments=None, funding_statement=None,
                                references=None, references_complete=False,
                                urls=[u for u in urls if u.get("content_type") != "pdf"])
    return ordered_response


# academic degrees and post-nominal fellowships a byline prints after a name, dots dropped, upper-cased ("Jane A.
# Doe, M.D.", "John Q Public, MD, MPH"): not part of the name (#2239)
_DEGREES = frozenset("""MD PHD MPH MS MSC MA BA BS BSC MBA RN BSN MSN DNP DO DDS DMD DPT PT MBBS MBCHB FRCS FRCPC FRCP
    FACS FACP FCCP FRS FRACP FAAN FAHA FACC FESC CPN NP APRN PHARMD DRPH MPHIL DPHIL BPHARM MPHARM MCH DM MSSW MSW
    LCSW CNM CRNA MED EDD PSYD OD MHS MHA MMED FRCSC FRCSI FRCSE FRCA FRCR FRCPATH FMEDSCI MRCP MRCS DSC MSPH
    BDS MDS MS MPHARM CCRN NEBC NPDBC NEABC DCH DIPED BAPPSCI MSCPH FAAP FAAD FACOG FACEP FACG FASN FCAP RD LD
    MBBCH BCH MB CHB""".split())


# what a template leaves glued to the front of an affiliation string: its linking mark ("1Department of ...",
# "† Key Laboratory ..."), or the organisation's ROR / GRID id from a hidden link ("https://ror.org/00za53h95Johns
# Hopkins University", "grid.410427.40000000419370183Georgia ...")
_AFFILIATION_LEAD = re.compile(r"^(?:\d{1,2}(?=(?:[A-Z][\w'’&.-]*,? ){0,3}(?:Department|Dept|Division|School|Institut|"
                               r"Laborator|Center|Centre|Universi|Facult|College|Hospital|Clinic|Unit\b|Program|"
                               r"Graduate|Academy|Ministry|Service|Section|Key Lab|National|State))|[†‡§¶]+\s*|https?://ror\.org/0[a-z0-9]{8}(?=[A-Z])|"
                               r"grid\.\d+\.[0-9a-f]+(?=[A-Z]))")


def _aff_text(affiliation):
    return (affiliation.get("name") if isinstance(affiliation, dict) else affiliation) or ""


# once a page's affiliations show glued marks, every affiliation's leading number is one ("3Jane Doe Consulting, LLC")
_GLUED_NUMBER = re.compile(r"^\d{1,2}(?=[A-Z][a-z])")


def _without_lead(affiliation, loose=False):
    def bare(text):
        text = _AFFILIATION_LEAD.sub("", text)
        return _GLUED_NUMBER.sub("", text) if loose else text
    if isinstance(affiliation, dict) and isinstance(affiliation.get("name"), str):
        return dict(affiliation, name=bare(affiliation["name"]))
    return bare(affiliation) if isinstance(affiliation, str) else affiliation


_EMAIL_ONLY = re.compile(r"^\s*(?:e-?mail\s*:?\s*)?[\w.+-]+@[\w-]+(?:\.[\w-]+)+\s*[.;,]?\s*$", re.I)
# a news story's credit line in the affiliation slot ("Jane Doe is a writer in Paris.", "With reporting by John Roe
# in Boston."): no affiliation
_CREDIT_LINE = re.compile(r"^\W*(?:with (?:additional )?reporting by\b|[^,;]{0,60}\bis an? (?:freelance |science |staff |"
                          r"contributing )?(?:writer|journalist|reporter|correspondent)\b)", re.I)
_DOTTED_POSTNOMINAL = re.compile(r"^(?:[A-Z][a-zA-Z]{0,2}\.\s?){2,}(?:\s*\([A-Z][A-Z ]+\))?$|^[A-Z][a-z]{0,2}\.\s?[A-Z][a-z]{0,2}\.$")


def _degree_part(part):
    token = re.sub(r"[.\s-]", "", part).upper()
    return bool(token) and token in _DEGREES


def _name_key(name):
    """A name's tokens, folded and order-free: "Doe, Jane A." and "Jane A. Doe" give the same key."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return frozenset(re.findall(r"\w+", text))


def _without_repeated_list(authors):
    """A byline the page printed twice (a visible list and a hidden copy for another layout, or a "Family, Given"
    metadata list beside the "Given Family" byline) is one list: the whole list repeated keeps one copy (the copy whose
    entries carry more affiliations). Each author twice in a row stays (Spandidos' meta tags: unit test)."""
    if not authors or len(authors) < 2 or not all(isinstance(a, dict) for a in authors):
        return authors
    keys = [_name_key(a.get("name")) for a in authors]
    if not all(keys):
        return authors
    n = len(authors)

    def richer(a, b):
        return b if len(b.get("affiliations") or []) > len(a.get("affiliations") or []) else a
    if n % 2 == 0 and keys[:n // 2] == keys[n // 2:]:
        half = n // 2
        return [richer(a, b) for a, b in zip(authors[:half], authors[half:])]
    # ... also when the copy drops or adds a middle initial ("Jane A. Doe" / "Jane Doe"): two or more authors each
    # named again in the same order with a name holding the other's words; the first copy's names stay
    half = n // 2
    if n % 2 == 0 and half >= 2 and len(set(keys[:half])) == half and all(
            (a <= b or b <= a) and len(a & b) >= 2 for a, b in zip(keys[:half], keys[half:])):
        return [richer(a, b) | {"name": a["name"]} for a, b in zip(authors[:half], authors[half:])]
    return authors


def _one_language_byline(soup, authors):
    """OJS pages that tag each author once per language (citation_author xml:lang="en" and again xml:lang="ru",
    a Cyrillic copy of each name) are one byline: the other language's names go (the page's own language, else English, stays)."""
    if not authors or len(authors) < 2:
        return authors
    tags = [((tag.get("xml:lang") or "").lower(), (tag.get("content") or "").strip())
            for tag in soup.find_all("meta", attrs={"name": "citation_author"})]
    langs = {lang for lang, _ in tags if lang}
    if len(langs) < 2 or any(not lang for lang, _ in tags):
        return authors
    root = soup.find("html")
    page_lang = ((root.get("lang") or "") if root is not None else "").lower()[:2]
    keep = page_lang if page_lang in langs else "en" if "en" in langs else None
    if not keep:
        return authors
    other = {name for lang, name in tags if lang != keep} - {name for lang, name in tags if lang == keep}
    kept = [a for a in authors if not (isinstance(a, dict) and (a.get("name") or "").strip() in other)]
    return kept if kept and len(kept) < len(authors) else authors


# Chula DigiVerse, Chulalongkorn University's repository (DOIs 10.58837/chula.the.*, .is.*, .sp.*): its thesis pages as
# stored in 2025-26 print each advisor as a citation_author after the candidate, while the same page's Dublin Core names
# the candidate DC.creator and the advisors DC.contributor (10.58837/chula.the.2007.1037, item dc:38681; its JSON-LD
# names the candidate alone, though some pages' JSON-LD joins the advisor on: chula.the.2006.1697). A thesis names its
# candidate only (oxjob #4270). Only this site: other repositories use DC.contributor for co-authors, editors or
# departments.
_CHULA_DOI = r"(?i)^(?:https?://(?:dx\.)?doi\.org/)?10\.58837/chula\."
_CHULA_THESIS_TYPE = r"(?i)\b(?:thesis|theses|dissertation|senior project|independent study)\b"


def _meta_values(soup, name):
    """The non-empty contents of the page's <meta name=...> tags with this name (case-insensitive), in page order."""
    out = []
    for tag in soup.find_all("meta", attrs={"name": True}):
        if str(tag.get("name")).strip().lower() == name and (value := (tag.get("content") or "").strip()):
            out.append(value)
    return out


def _is_chula_digiverse_page(soup, *urls):
    if _page_host(*urls) == "digiverse.chula.ac.th":
        return True
    return any(re.search(_CHULA_DOI, value) for value in _meta_values(soup, "dc.identifier"))


def _without_chula_thesis_advisors(soup, lp_content, authors, *urls):
    """On a Chula DigiVerse thesis page (above), the byline without the names its Dublin Core lists only as
    DC.contributor: the advisors go, the candidate (DC.creator) stays. Unchanged unless a DC.creator stays."""
    if not authors or len(authors) < 2 or not _has(lp_content, "DC.contributor"):
        return authors
    if not _is_chula_digiverse_page(soup, *urls):
        return authors
    if not any(re.search(_CHULA_THESIS_TYPE, value) for value in _meta_values(soup, "dc.type")):
        return authors
    creators = {_name_key(value) for value in _meta_values(soup, "dc.creator")} - {frozenset()}
    advisors = {_name_key(value) for value in _meta_values(soup, "dc.contributor")} - creators - {frozenset()}
    if not creators or not advisors:
        return authors

    def key(author):
        return _name_key(author.get("name") if isinstance(author, dict) else None)
    kept = [a for a in authors if key(a) not in advisors]
    if kept and len(kept) < len(authors) and any(key(a) in creators for a in kept):
        return kept
    return authors


_MARK_TAIL = re.compile(r"(?<=[^\W\d_])\d{1,2}(?:,\d{1,2})*[*†]?$")
_JOINED_NAMES = re.compile(r"^(?:[Bb]y\s+)?(\S.*?)\s+and\s+(\S.*?)$")
_NAME_PART = re.compile(r"^(?:(?:[A-Z\u00C0-\u024F][\w\u00C0-\u024F'’´.-]*|de|da|van|von|der|del|la|le|di|dos|du)\s+){1,4}"
                        r"[A-Z\u00C0-\u024F][\w\u00C0-\u024F'’´.-]*$")
_NOT_PERSON = re.compile(r"\b(?:Group|Committee|Council|Society|Association|Collection|Catalog|Survey|Bureau|"
                         r"Universit|Institut|Department|Press|Company|Inc|Ltd|Foundation|Nursery|Trade|Team|Office|"
                         r"Board|Academ|Agency|Ministry|Center|Centre|Consortium|Network|Project|Program)", re.I)


# A name made only of a program's empty-value words is no name: TU Delft's record pages print every citation_author as
# "None, None" (Python's None for given and family), while its OAI feed carries the real names (oxjob #4430, ZD 31802).
# Every word must be one: "None, John" or "Null, Ana" is a person. "nan"/"NaN" only as a program writes it, never "Nan"
# (a given name and a surname).
_EMPTY_VALUE_WORDS = {"none", "null", "undefined"}


def _is_placeholder_name(name):
    words = [w for w in re.split(r"[\s,.;]+", name or "") if w]
    return bool(words) and all(w.lower() in _EMPTY_VALUE_WORDS or w in ("nan", "NaN") for w in words)


def _without_placeholder_names(authors):
    """The byline without its placeholder entries (above); a byline of placeholders only is no byline."""
    return [a for a in authors or [] if not (isinstance(a, dict) and isinstance(a.get("name"), str)
                                             and _is_placeholder_name(a["name"]))]


def _tidy_names(authors):
    """Names as bylines glue them: an affiliation number glued to the name's end ("DOE Jane1"), two
    people in one entry ("by Jane Doe and John Roe"), a Korean "Family, Given" pair (Hangul family, comma, given name: written together)."""
    out = []
    for author in authors or []:
        name = author.get("name") if isinstance(author, dict) else None
        if not isinstance(name, str):
            out.append(author)
            continue
        name = re.sub(r"\s+(?:and|&)$", "", name.strip())
        if _MARK_TAIL.search(name) and len(name.split()) >= 2:
            name = _MARK_TAIL.sub("", name).strip()
        if re.fullmatch(r"[\uac00-\ud7a3]{1,3},\s*[\uac00-\ud7a3]{1,4}", name):
            name = re.sub(r",\s*", "", name)
        # several full names in one entry, comma-separated ("Jane Ann Doe, John Paul Roe"): a "Family, Given" name
        # has a shorter side; here each side is three or more capitalised words
        parts = [part.strip() for part in name.split(",")]
        if len(parts) >= 2 and len(authors) == 1 and not _NOT_PERSON.search(name) and all(
                len(part.split()) >= 3 and all(re.match(r"[A-ZÀ-Þ][^\W\d_]*['’]?[^\W\d_]*\.?$", w) and len(w) > 2
                                               for w in part.split()) for part in parts):
            out.extend(dict(author, name=part) for part in parts)
            continue
        pair = _JOINED_NAMES.match(name)
        if pair and not _NOT_PERSON.search(name) and all(_NAME_PART.match(p) for p in pair.groups()):
            out.extend(dict(author, name=_MARK_TAIL.sub("", p).strip()) for p in pair.groups())
            continue
        out.append(dict(author, name=name) if name != author.get("name") else author)
    return out


def _without_degrees(authors):
    """Each author's name without the degrees printed after it, comma-separated (only when every part after the
    name's first comma is a degree: "Smith, John" stays)."""
    out = []
    glued = any(re.match(r"\d", _aff_text(a)) and _AFFILIATION_LEAD.match(_aff_text(a))
                for author in authors or [] if isinstance(author, dict) for a in author.get("affiliations") or [])
    for author in authors or []:
        name = author.get("name") if isinstance(author, dict) else None
        affiliations = author.get("affiliations") if isinstance(author, dict) else None
        if affiliations and (glued or any(_AFFILIATION_LEAD.match(_aff_text(a)) for a in affiliations)):
            author = dict(author, affiliations=[_without_lead(a, glued) for a in affiliations])
        # an e-mail address alone in the affiliation slot is no affiliation
        if affiliations and any(_EMAIL_ONLY.match(_aff_text(a)) or _CREDIT_LINE.match(_aff_text(a))
                                for a in author["affiliations"]):
            author = dict(author, affiliations=[a for a in author["affiliations"] if not (
                _EMAIL_ONLY.match(_aff_text(a)) or _CREDIT_LINE.match(_aff_text(a)))])
        # a stray separator before the text (". Dartmouth College, Hanover, NH")
        if affiliations and any(re.match(r"[.,;:]\s+\w", _aff_text(a)) for a in author["affiliations"]):
            author = dict(author, affiliations=[
                re.sub(r"^[.,;:]\s+", "", a) if isinstance(a, str) else dict(a, name=re.sub(r"^[.,;:]\s+", "", a["name"]))
                if isinstance(a, dict) and isinstance(a.get("name"), str) else a for a in author["affiliations"]])
        if name and "," in name:
            parts = [part.strip() for part in name.split(",")]
            keep = len(parts)
            initialled = re.search(r"(?:^|\s)[A-Z]\.?(?:\s|$)|(?:^|\s)(?:[A-Z]\.){2,}(?:\s|$)", parts[0])
            # "J. Doe, M.A., C.Eng., A.M.I.C.E.": dotted post-nominals count after a name with initials
            while keep > 1 and (_degree_part(parts[keep - 1]) or (initialled and _DOTTED_POSTNOMINAL.match(
                    parts[keep - 1]))):
                keep -= 1
            degrees = [re.sub(r"[.\s-]", "", part) for part in parts[1:]]
            # "van Noorden, M.B.": a family name and initials that read as a degree. Short degrees count only after
            # a name that has its given name (an initial: "Jane A. Doe, M.D.") or beside a longer degree ("MD, MPH")
            sure = any(len(d) > 3 for d in degrees) or initialled
            if keep == 1 and len(parts[0].split()) >= 2 and sure:
                author = dict(author, name=parts[0])
        out.append(author)
    return out


_SUPPLEMENT_DOI = re.compile(r"(?:doi\.org/|^)10\.\d{4,9}/\S+(?:\.s\d{3}|/supp-\d+)$", re.I)


_F1000_REPORT_URL = re.compile(r"#referee-response-(\d+)$")


def f1000_reviewers(soup, report_id):
    """The reviewers named in an F1000 report block: "<span class=bold>Name</span>, Affiliation; Affiliation"."""
    meta = soup.find(id=f"report-metadata-{report_id}")
    block = meta.find_parent("div", class_="referee-response-container") if meta is not None else None
    if block is None:
        return None
    reviewers = []
    for line in block.select("span.info-separation > div"):
        name_tag = line.find("span", class_="bold")
        if name_tag is None:
            continue
        name = " ".join(name_tag.get_text(" ").split())
        rest = " ".join(line.get_text(" ").split())
        rest = rest[rest.find(name) + len(name):] if name in rest else ""
        affs = [a for part in rest.lstrip(" ,").split(";") if (a := part.strip(" ,\xa0"))]
        if name:
            reviewers.append({"name": name, "affiliations": affs, "is_corresponding": None})
    return reviewers or None


def _url_key(url):
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    netloc = parsed.netloc.lower()
    netloc = netloc[4:] if netloc.startswith("www.") else netloc
    return netloc, parsed.path.rstrip("/"), parsed.query


def _is_page_itself(pdf_url, soup, *page_urls):
    """True when a PDF link is a site's root page, or the landing page's own address (its canonical, og:url or the
    URL it was fetched at) and does not name a PDF."""
    try:
        parsed = urlparse(pdf_url.strip())
    except ValueError:
        return False
    if parsed.scheme in ("http", "https") and parsed.path.strip("/") == "" and not parsed.query:
        return True
    if "pdf" in pdf_url.lower():
        return False
    urls = list(page_urls)
    canonical = soup.find("link", attrs={"rel": "canonical"})
    og_url = soup.find("meta", attrs={"property": "og:url"}) or soup.find("meta", attrs={"name": "og:url"})
    urls += [canonical.get("href") if canonical is not None else None, og_url.get("content") if og_url else None]
    key = _url_key(pdf_url)
    return key is not None and any(url and _url_key(url) == key for url in urls)


def find_pdf_link(lp_content, namespace, resolved_url):
    soup = BeautifulSoup(lp_content, parser='lxml', features='lxml')
    if namespace == "doi":
        fulltext_location = parse_publisher_fulltext_location(soup, resolved_url)
    elif namespace == "pmh":
        fulltext_location = parse_repo_fulltext_location(soup, resolved_url)
    else:
        fulltext_location = None
    return fulltext_location.get("pdf_url") if fulltext_location else None
