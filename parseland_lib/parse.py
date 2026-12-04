import copy
import json
import re
import unicodedata
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from parseland_lib.back_matter import _YEAR, _numbering_whole, aerzteblatt_back_matter, aip_back_matter, \
    apa_psycnet_back_matter, aps_back_matter, cairn_back_matter, copernicus_back_matter, cyberleninka_back_matter, \
    degruyter_back_matter, doiserbia_back_matter, dovepress_back_matter, elife_back_matter, \
    elsevier_ref_back_matter, frontiers_back_matter, generic_visible_references, \
    headed_back_matter, highwire_back_matter, highwire_citation_tags, hindawi_back_matter, jama_back_matter, karger_back_matter, \
    korean_jats_ref_back_matter, literatum_back_matter, lww_back_matter, magtech_jauthor_back_matter, mdpi_back_matter, \
    microbiology_back_matter, ojs_back_matter, openedition_back_matter, plain_citation_tags, plos_back_matter, pmc_back_matter, \
    research_square_back_matter, research_square_next_back_matter, sciencedirect_back_matter, scielo_back_matter, \
    scirp_back_matter, silverchair_back_matter, springer_nature_back_matter, ssrn_back_matter, without_coi, \
    before_other_section, tex_letters, funding_notes
from parseland_lib.legacy_parse_utils.fulltext import parse_publisher_fulltext_location
from parseland_lib.legacy_parse_utils.pdf import is_not_pdf_file
from parseland_lib.legacy_parse_utils.fulltext import parse_repo_fulltext_location
from parseland_lib.abstract_language import english_part, is_english, is_other_language
from parseland_lib.biblio_meta import meta_biblio
from parseland_lib.digibib import digibib_creator_values, digibib_pdf, is_digibib_record
from parseland_lib.repository.parsers.zenodo import zenodo_affiliations
from parseland_lib.not_abstract import clean_abstract, is_not_abstract
from parseland_lib.parse_publisher_authors_abstract import get_authors_and_abstract
from parseland_lib.publisher.parsers.ama import ama_cut_opening
from parseland_lib.publisher.parsers.aps import aps_abstract, aps_corresponding_names
from parseland_lib.publisher.parsers.copernicus import copernicus_comment_data, copernicus_corresponding_names, \
    copernicus_mto_abstract, copernicus_mto_pdf, strip_trailing_paren_email
from parseland_lib.publisher.parsers.cup import cambridge_marked_openings, is_cambridge_core_page
from parseland_lib.publisher.parsers.frontiers import frontiers_corresponding_names
from parseland_lib.publisher.parsers.ieee import IEEE
from parseland_lib.publisher.parsers.inlibra import (
    inlibra_parent_toc_chapter,
    inlibra_pdf_mismatch,
    inlibra_pdf_viewer_authors,
)
from parseland_lib.publisher.parsers.highwire import highwire_corresponding_marks, is_highwire_page, \
    pick_highwire_corresponding
from parseland_lib.publisher.parsers.jci import jci_affiliations
from parseland_lib.publisher.parsers.lippincott import lww_corresponding_names
from parseland_lib.publisher.parsers.literatum import generic_corresponding_names, is_literatum_page, \
    literatum_corresponding_marks, pick_literatum_corresponding
from parseland_lib.publisher.parsers.ojs import (
    _NOT_ABSTRACT_LEAD as _OJS_NOT_ABSTRACT_LEAD,
    _REFERENCE_ONLY as _OJS_REFERENCE_ONLY,
    is_ojs_page, ojs_abstract, ojs_abstract_blocks,
    ojs_corresponding_marks, pick_ojs_corresponding,
)
from parseland_lib.publisher.parsers.pmc import pmc_corresponding_names
from parseland_lib.publisher.parsers.dergipark import corresponding_names as dergipark_corresponding_names
from parseland_lib.publisher.parsers.research_square import research_square_abstract, research_square_affiliations, \
    research_square_corresponding_names, research_square_pdf
from parseland_lib.publisher.parsers.springer import springer_corresponding_names
from parseland_lib.publisher.parsers.taylor import taylorfrancis_marked_opening
from parseland_lib.publisher.parsers.scielo import is_scielo_br_page, pick_scielo_corresponding, \
    scielo_corresponding_marks
from parseland_lib.publisher.parsers.parser import _ABSTRACT_HEADING, _CUT_ENDS, _in_other_works_block, \
    frontmatter_abstract, silverchair_abstract, silverchair_corresponding_names, world_scientific_abstract, \
    world_scientific_corresponding_names
from parseland_lib.generic_affiliations import enrich_template_affiliations, fallback_template_authors
from parseland_lib.publisher.parsers.utils import _letters_key, raw_has as _has, same_opening_text, same_person, strip_author_degrees
from parseland_lib.publisher.parsers.utils import _name_tokens
from parseland_lib.utils import normalize_doi
from parseland_lib.publisher.parsers.generic import GenericPublisherParser

_JSONLD_AUTHOR_TYPES = frozenset({
    "scholarlyarticle", "article", "dataset", "preprint", "medicalscholarlyarticle", "softwaresourcecode",
    "videoobject",
})
_JSONLD_TYPE_PREFIX_RE = re.compile(r"^(?:https?://schema\.org/|schema:)", re.I)
_PLACEHOLDER_AUTHOR_RE = re.compile(
    r"^\W*(?:no\s+author|anonymous|unknown|none|n/?a|&\w+;|demselben|derselbe)\W*$",
    re.I,
)
_HONORIFIC_PREFIX_RE = re.compile(
    r"^(?:(?:Prof(?:essor)?|Assoc\.?\s*Prof|Assist\.?\s*Prof|Dr|Mr|Mrs|Ms|Miss|Sir|Rev|Eng)\.?\s+)+",
    re.I,
)
_ROR_AFF_PREFIX_RE = re.compile(r"^https?://ror\.org/[a-z0-9]+\s*(?=[A-Za-z])", re.I)
_ROR_AFF_INLINE_RE = re.compile(r"\s*https?://ror\.org/[a-z0-9]+(?=\s*[,;.)]|$)", re.I)
_NEWS_WRITER_AFF_RE = re.compile(
    r"^(?:With\s+(?:additional\s+)?reporting\s+by\b|.{2,60}\s+is\s+a\s+(?:staff\s+|contributing\s+|freelance\s+)?(?:writer|journalist|reporter|correspondent)\s+(?:in|at|for|based)\b)",
    re.I,
)
_GLUED_NUM_AFF_RE = re.compile(r"^(\d{1,2})(?=[A-Z][a-z])")
_JSONLD_SCRIPT_RE = re.compile(
    rb'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.S | re.I,
)


def _jsonld_affs(val):
    if not val:
        return []
    items = val if isinstance(val, list) else [val]
    out = []
    for it in items:
        s = it.get("name") if isinstance(it, dict) else (it if isinstance(it, str) else "")
        s = " ".join((s or "").split())
        if s and s not in out:
            out.append(s)
    return out


def _jsonld_authors(lp_content):
    """Fallback authors from schema.org JSON-LD author/creator on article/dataset pages when no parser found authors."""
    if isinstance(lp_content, str):
        lp_content = lp_content.encode("utf-8", "replace")
    for m in _JSONLD_SCRIPT_RE.finditer(lp_content):
        raw = m.group(1)
        if b"author" not in raw and b"creator" not in raw:
            continue
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            continue
        nodes = []
        queue = [(x, False) for x in (data if isinstance(data, list) else [data])]
        while queue:
            cur, in_product = queue.pop(0)
            if isinstance(cur, list):
                queue.extend((x, in_product) for x in cur)
            elif isinstance(cur, dict):
                nodes.append((cur, in_product))
                typ0 = cur.get("@type")
                is_prod = in_product or any(
                    _JSONLD_TYPE_PREFIX_RE.sub("", str(t).strip().lower()) == "product"
                    for t in (typ0 if isinstance(typ0, list) else [typ0]) if t
                )
                if isinstance(cur.get("@graph"), list):
                    queue.extend((x, is_prod) for x in cur["@graph"])
                for subk in ("mainEntity", "itemOffered", "isSimilarTo", "about"):
                    if isinstance(cur.get(subk), (dict, list)):
                        queue.append((cur[subk], is_prod))
        for node, in_product in nodes:
            typ = node.get("@type")
            raw_types = [str(t).strip().lower() for t in (typ if isinstance(typ, list) else [typ]) if t]
            types_l = {_JSONLD_TYPE_PREFIX_RE.sub("", t) for t in raw_types}
            allow_book = in_product or ("schema:book" in raw_types and "schema:author" in node)
            if not (types_l & (_JSONLD_AUTHOR_TYPES | ({"book"} if allow_book else set()))):
                continue
            raw_auth = node.get("author") or node.get("creator") or node.get("schema:author")
            if isinstance(raw_auth, (dict, str)):
                raw_auth = [raw_auth]
            if not isinstance(raw_auth, list):
                continue
            out = []
            for a in raw_auth:
                if isinstance(a, str) and a.strip():
                    parts = [p.strip() for p in re.split(r"\s*;\s*|\s*,\s*", a.strip()) if p.strip()] if (
                        "," in a and all(len(p.strip().split()) >= 2 for p in a.split(",") if p.strip())
                    ) else [a.strip()]
                    for nm in parts:
                        nm = " ".join(nm.split())
                        if nm and not _PLACEHOLDER_AUTHOR_RE.match(nm) and not re.search(r"\d", nm):
                            out.append({"name": nm, "affiliations": [], "is_corresponding": False})
                elif isinstance(a, dict):
                    name = " ".join((a.get("name") or "").split())
                    if not name:
                        name = " ".join(f"{(a.get('givenName') or '').strip()} {(a.get('familyName') or '').strip()}".split())
                    if name and not _PLACEHOLDER_AUTHOR_RE.match(name) and not re.search(r"\d", name):
                        out.append({
                            "name": name,
                            "affiliations": _jsonld_affs(a.get("affiliation")),
                            "is_corresponding": False,
                        })
            if out:
                return out
    return []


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
    r"|//peerj\.com/(?:articles|preprints)/(?:cs-)?\d+/?#(?:fig|table|supp)-\d+$", re.I)
# A PLOS figure or table view prints the part's own DOI under it, beside the article's in citation_doi.
_PLOS_PART_DOI = re.compile(
    r'class="article-id">\s*doi:\s*<a\s+href="https?://doi\.org/10\.1371/journal\.[a-z]+\.\d+\.[gts]\d{3}"', re.I)


_FRONTIERS_SUPP_DOI = re.compile(r"10\.3389/[a-z0-9._-]+\.s\d{3}\b", re.I)
_PEERJ_COMPONENT_DOI = re.compile(
    r"(?:10\.(?:7717|7287)/peerj[\w.-]*|//peerj\.com/(?:articles|preprints)/(?:cs-)?\d+)(?:/#|[#/])(?:fig|table|supp)-\d+\b",
    re.I,
)
_PLOS_REVIEW_DOI = re.compile(r"10\.1371/journal\.([a-z]+\.\d+\.r\d{3})\b", re.I)
_PLOS_REVIEW_ROLE = re.compile(r",\s*(?:Academic\s+)?(?:Editor|Reviewer)\b", re.I)


def _plos_peer_review_authors(soup, *urls):
    """When a PLOS peer-review DOI (10.1371/journal.XXXX.NNNNNNN.rNNN) resolves to the Peer Review History tab,
    extract the decision-letter/review authors from the matching accordion row."""
    suffix = None
    for u in urls:
        if u and (m := _PLOS_REVIEW_DOI.search(u)):
            suffix = m.group(1).lower()
            break
    if not suffix:
        return None
    for tr in soup.select("tr.peer-review-accordion-item[data-doi]"):
        if (tr.get("data-doi") or "").strip().lower().endswith(suffix):
            span = tr.select_one("span.letter__author")
            if span is None:
                return None
            raw = re.sub(r"\s+", " ", span.get_text(" ", strip=True)).strip()
            if not raw:
                return None
            parts = [p.strip(" ,;") for p in _PLOS_REVIEW_ROLE.split(raw) if p.strip(" ,;")]
            if parts:
                return [{"name": p, "affiliations": [], "is_corresponding": False} for p in parts]
    return None


def _page_citation_doi(soup):
    tag = soup.find("meta", attrs={"name": "citation_doi"})
    return (tag.get("content") or "").strip().lower() if tag is not None else ""


def _is_parent_page_for_frontiers_supp(soup, *urls):
    """True when the requested URL is a Frontiers supplementary-material component DOI (10.3389/...sNNN) whose page
    resolves to the parent article rather than a dedicated supplementary-file page."""
    if not any(url and _FRONTIERS_SUPP_DOI.search(url) for url in urls):
        return False
    cdoi = _page_citation_doi(soup)
    return not cdoi or not _FRONTIERS_SUPP_DOI.search(cdoi)


def _is_parent_page_for_peerj_component(soup, *urls):
    """True when the requested URL is a PeerJ figure/table/supplement component DOI (10.7717/peerj.../fig-N) whose
    page resolves to the parent article."""
    if not any(url and _PEERJ_COMPONENT_DOI.search(url) for url in urls):
        return False
    cdoi = _page_citation_doi(soup)
    return not cdoi or not _PEERJ_COMPONENT_DOI.search(cdoi)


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
    if _has(lp_content, "og:type"):
        kind = soup.find("meta", attrs={"property": "og:type"})
        return kind is not None and (kind.get("content") or "").strip().lower() == "profile"
    return False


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
    page = soup.find("meta", attrs={"property": "og:url"})
    if page is None or not _SPRINGER_ENTRY_URL.search(page.get("content") or ""):
        return False
    if soup.find("section", class_="Abstract"):
        return False
    titles = [section.get("data-title") or "" for section in soup.find_all("section", attrs={"data-title": True})]
    titles += [h2.get_text(" ", strip=True) for h2 in soup.select("section > h2")]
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
    metas = soup.find_all("meta", attrs={"name": True})  # one scan of the page
    titles = None
    for name in _SHORT_ABSTRACT_TAGS:  # in this order: the first tag name that holds one wins
        for tag in metas:
            if not name.search(tag["name"]):
                continue
            text = re.sub(r"^abstract[:.]?\s*", "", (tag.get("content") or "").strip(), flags=re.I)
            if not 40 <= len(text) <= 200 or text.endswith(_CUT_ENDS) or text.startswith("http"):
                continue
            if len(text.split()) < 6 and not re.search(r"[\u3040-\u9fff\uac00-\ud7af]", text):
                continue
            if is_not_abstract(text):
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
    titles |= {_letters_key(m.get("content")) for m in soup.find_all("meta", attrs={"property": "og:title"})}
    if soup.title and soup.title.string:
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


def dublin_core_authors(soup, keys=("eprints.creators_name", "dc.creator", "dcterms.creator", "dc.creator.personalname")):
    """Creators from Dublin Core / EPrints tags, in page order (#2239). Creators only: dc.contributor holds advisors
    and editors. The first tag family a page uses wins, so a page that lists its creators twice (DC and EPrints)
    keeps one list.

    Phase 2 (the first fill was wrong on 37 of 404 sampled pages): the tags must describe the item, and each value
    must be one person.
    """
    tags = {}  # tag name, lower case -> its values in page order (one scan of the page)
    for meta in soup.find_all("meta", attrs={"name": True}):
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
    citeseerx = (soup.title.get_text() if soup.title else "").lstrip().startswith("CiteSeerX")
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
             and not _ADDRESS_ENTRY.search(n) and not _PLACEHOLDER_AUTHOR_RE.match(n.strip())]
    cleaned = []
    for n in names:
        stripped = _HONORIFIC_PREFIX_RE.sub("", n.strip()).strip()
        cleaned.append(stripped if len(stripped.split()) >= 2 else n)
    names = cleaned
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
    block = soup.select_one("div.inline-authors div.authors-list")
    if not block:
        return []
    return [name for a in block.select("span.authors-list-item a.full-name")
            if (name := re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip())]


def lexicon_signature(soup):
    """The signature that ends an entry of the Österreichisches Biographisches Lexikon: '(H. P. Hye)' in
    <div id="autor"> (#2239). Its DC.Creator is the lexicon's editorial body on every entry."""
    tag = soup.select_one("div#autor.autor")
    text = re.sub(r"\s+", " ", _unmangled(tag.get_text())).strip() if tag else ""
    if not (signed := re.fullmatch(r"\((.+)\)", text)):
        return []
    return [name for part in re.split(r"\s+[–-]\s+|/|;", signed.group(1)) if (name := part.strip())]


def microdata_authors(soup, skip_aside=False):
    """The schema.org Person items a record page marks as its item's authors (#2239): the NRC Publications Archive,
    whose only creator tag names the Government of Canada, and RWTH Publications. All under one item: a listing
    marks the authors of each of its works, and those are not one byline.

    Round 8: not the items of related posts (hypotheses.org's WordPress theme marks every post's byline, none under an
    item), not a person the item labels with another role (RWTH: '(Thesis advisor)'), and a SLiMS catalogue's item
    gives its linked names without the name-type label ('AFRENI - Nama Orang')."""
    people = [person for person in soup.select('[itemprop="author"][itemscope][itemtype*="schema.org/Person"]')
              if not _OTHER_ROLE.search(person.get_text(" ", strip=True))
              and not (skip_aside and person.find_parent("aside") is not None)]
    # (RWTH serves a record as a one-hit search result: when every item sits in such a block, the item check decides)
    people = [person for person in people if not _in_other_works_block(person)] or people
    if len({id(person.find_parent(attrs={"itemscope": True})) for person in people}) != 1:
        return []
    names = []
    for person in people:
        tag = person.select_one('[itemprop="name"]')
        links = person.select('a[href*="author="]') if tag is None else []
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
    for item in soup.select("ul.metaListOfAuthors > li"):
        span = item.find("span")
        name = re.sub(r"\s+", " ", _unmangled(span.get_text(" ", strip=True))).strip() if span else ""
        if not name:
            continue
        affiliations = [re.sub(r"\s+", " ", _unmangled(text)).strip().lstrip("-").strip()
                        for text in item.find_all(string=True, recursive=False)]
        authors.append({"name": name, "affiliations": [a for a in affiliations if a],
                        "is_corresponding": item.find("img", alt=re.compile("corresponding", re.I)) is not None})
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
    if _has(lp_content, "Biographisches Lexikon") and soup.find("meta", attrs={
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
    for span in soup.select(".al-authors-list span.al-author-by"):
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


def _is_doi_router_url(url):
    """True for bare DOI router URLs (doi.org / dx.doi.org)."""
    if not url:
        return False
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return False
    return host in ("doi.org", "dx.doi.org", "www.doi.org")


_SNIFF_BAD_HOSTS = frozenset(("doi.org", "dx.doi.org", "www.doi.org", "hdl.handle.net", "localhost", "127.0.0.1"))


def _is_valid_sniffed_url(href):
    if not href:
        return False
    h = href.strip()
    if not h.startswith(("http://", "https://")):
        return False
    try:
        host = (urlparse(h).hostname or "").lower()
    except Exception:
        return False
    return bool(host) and host not in _SNIFF_BAD_HOSTS


def _sniff_publisher_url(soup):
    """Try to recover the actual publisher landing-page URL from the HTML.

    Looks at <link rel="canonical">, <meta property="og:url">, article HTML URL
    meta tags, and <base href>. Requires an absolute http(s) URL pointing off
    DOI/handle routers so relative canonicals do not overwrite resolved_url.
    """
    candidates = [
        ("link", {"rel": "canonical"}, "href"),
        ("meta", {"property": "og:url"}, "content"),
        ("meta", {"name": "citation_abstract_html_url"}, "content"),
        ("meta", {"name": "citation_fulltext_html_url"}, "content"),
        ("meta", {"name": "citation_public_url"}, "content"),
        ("base", {"href": True}, "href"),
    ]
    for tag_name, attrs, field in candidates:
        try:
            tag = soup.find(tag_name, attrs=attrs)
            if tag and tag.get(field):
                href = tag.get(field).strip()
                if _is_valid_sniffed_url(href):
                    return href
        except Exception:
            pass
    return None


_F1000_REFEREE_FRAG_RE = re.compile(r"#referee-response-(\d+)(?:$|[?#&])", re.I)


def _f1000_referee_response_authors(soup, *urls):
    """Extract reviewer author(s) and affiliation(s) for an F1000-platform #referee-response-<id> URL."""
    report_id = None
    for u in urls:
        if u and (m := _F1000_REFEREE_FRAG_RE.search(u)):
            report_id = m.group(1)
            break
    if not report_id:
        return None
    box = soup.find("div", attrs={"data-reportid": report_id})
    if box is None:
        return None
    info = box.find("div", class_="referee-report-info-box")
    sep = info.find_next_sibling("span", class_="info-separation") if info else box.find("span", class_="info-separation")
    if sep is None:
        return None
    authors = []
    for entry in sep.find_all("div", recursive=False) or [sep]:
        name_el = entry.find("span", class_="bold")
        if name_el is None:
            continue
        name = " ".join(name_el.get_text(" ", strip=True).split())
        if not name:
            continue
        full_txt = " ".join(entry.get_text(" ", strip=True).split())
        aff = full_txt[len(name):].strip(" ,;") if full_txt.startswith(name) else ""
        authors.append({
            "name": name,
            "affiliations": [{"name": aff}] if aff else [],
            "is_corresponding": False,
        })
    return authors if authors else None


def _silverchair_aff_spacing_map(soup):
    """Map whitespace-stripped NFC lowercase affiliation text -> properly spaced visible text from Silverchair
    div.info-card-affilitation div.aff (captured before parsers mutate the soup)."""
    card_map = {}
    for aff_div in soup.select("div.info-card-affilitation div.aff"):
        text = re.sub(r"\s+", " ", aff_div.get_text(" ", strip=True)).strip()
        text = re.sub(r"\s+([,;:.])", r"\1", text)
        text = re.sub(r"([(\[])\s+", r"\1", text)
        text = re.sub(r"\s+([)\]])", r"\1", text)
        if not text:
            continue
        key = re.sub(r"\s+", "", unicodedata.normalize("NFC", text)).lower()
        prev = card_map.get(key)
        if prev is None or text.count(" ") > prev.count(" "):
            card_map[key] = text
    return card_map


def _repair_silverchair_affiliations(card_map, authors):
    """Replace jammed Silverchair citation_author_institution strings (e.g. 'Shenzhen518107', 'TechnologyKanpur')
    with the properly spaced visible text when they are identical ignoring whitespace."""
    if not card_map or not authors:
        return
    for author in authors:
        for aff in author.get("affiliations") or []:
            if not isinstance(aff, dict) or not aff.get("name"):
                continue
            cur = aff["name"]
            key = re.sub(r"\s+", "", unicodedata.normalize("NFC", cur)).lower()
            fixed = card_map.get(key)
            if fixed and fixed.count(" ") > cur.count(" "):
                aff["name"] = fixed


def _fill_affiliations_by_name(authors, pairs):
    """Give each (byline name, affiliations) pair to the one parsed author with that name, when the winning parser gave
    no author an affiliation (jci.org's byline pop-ups, #2252). A name spelled the same matches by lookup, the rest by
    same_person (N x N, but only for names spelled differently)."""
    if not pairs or any(a["affiliations"] for a in authors):
        return
    by_key = {}
    for a in authors:
        by_key.setdefault(_letters_key(a["name"]), []).append(a)
    for name, affs in pairs:
        matches = by_key.get(_letters_key(name)) or [a for a in authors if same_person(a["name"], name)]
        if name and len(matches) == 1 and not matches[0]["affiliations"]:
            matches[0]["affiliations"] = [{"name": aff} for aff in affs]


def _mark_corresponding_by_name(authors, names):
    """Fill the corresponding flag from a byline's marks when the winning parser marked no one (#1805).

    For bylines the winning parser can't read marks from: Silverchair (ACS and RSC moved there and no publisher
    parser claims the pages, so the meta-tag parser wins) and old-template Frontiers (the '*' sits outside <sup>).
    Each marked name sets the flag on the one parsed author with that name; a name that matches no author, or more
    than one, is skipped.
    """
    if not authors or any(a["is_corresponding"] for a in authors):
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
_REPORT_PAGE = re.compile(r"#(?:sa\d+|(?:AC|RC|CC|EC|CEC)\d+)$|-discussion\.html(?:[?#]|$)|/peerReview\?id=|"
                          r"10\.1371/journal\.[a-z]+\.\d+\.r\d{3}\b|10\.7554/elife\.\d+\.sa\d\b", re.I)
_TEMPLATE_SLOT = re.compile(r"\{\{[^{}]*\}\}")  # "{{article.fundingStatement}}": a page template nobody filled in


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


def _references(parsed):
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
                  and _entries_look_whole([ref["raw"] for ref in kept],
                                          structured=bool(parsed.get("references_structured"))))


# Entries a whole list doesn't have, whichever parser read it (oxjob #2215, 15 Nov: 7 of 223 lists called whole on
# #2239's gold were broken in these ways; downstream uses a list only when it is whole).
_FRAGMENT_START = re.compile(r"^(?:[,;%)\]}]|[-–—]\s?\d|\.{2}|…)")  # "-197, 2016. Disponível em: ...", ",n.1,2023.",
# "....citação referencia 1....." (a template's placeholder; one leading dot is a list number's, and fine)
_CONTINUATION = re.compile(r"^(?:dispon[íi]vel|available (?:at|from|online)|retrieved (?:from|on)|acess(?:o|ado) em|"
                           r"accessed|https?:|www\.|doi:)", re.I)
# "...Gdynia.2. Cwilewicz, R., ...": a numbered entry starting inside another (not "Vol.42. No.253. P. 349")
_MERGED_ENTRY = re.compile(r"[^\d\s]\.\s?\d{1,3}\.\s+[A-ZÀ-ÖØ-Þ][\w'’-]+,\s")
_HAS_DIGIT_OR_STOP = re.compile(r"[\d.,;:()]")
_HAS_DIGIT_OR_STOP_PLAIN = re.compile(r"[\d.,;:]")
_LIST_HEADING = re.compile(r"referen|bibliogr|literatur|sources?\b|fuentes|kaynak|pustaka|литератур|источник", re.I)
_GLUED_ENTRY = re.compile(r"10\.\d{4,9}/\S*\d[A-ZÀ-ÖØ-Þ][a-zà-ÿ]{2,},\s")
_LEADING_NUMBER = re.compile(r"^[\[(]?(\d{1,3})[.)\]]?\s+\S")  # "1 Whitehead ...", "[12] Smith ..."
_MARKUP = re.compile(
    r"</?(?:a|b|br|cite|div|em|font|h[1-6]|i|img|li|ol|p|section|span|strong|sub|sup|table|tbody|td|th|tr|u|ul)(?:[\s>/]|$)",
    re.I,
)  # "<strong>2024</strong>, <em>13</em>(7), 921;": a page's own citation in a tag, not a reference


_LOWER_SURNAME_PREFIX = re.compile(r"^(?:al-|el-)[A-Z]")


def _entries_look_whole(texts, structured=False):
    """False for a list with a sign that it isn't the page's whole reference list, one entry per reference."""
    for idx, text in enumerate(texts):
        if not structured:
            if _FRAGMENT_START.match(text):
                return False  # the rest of the entry before it, on its own line
            if _CONTINUATION.match(text) and not (idx == 0 and len(texts) == 1):
                return False  # a continuation URL/line from the previous entry (never when it's the sole entry)
            if text[0].islower() and not _YEAR.search(text) and not _LOWER_SURNAME_PREFIX.match(text):
                return False  # "de Derecho y Sociedad."; a dated "de Souza, A. (2019)" or "al-Bayhaqi" is an entry
            if _MARKUP.search(text):
                return False  # raw HTML markup in plain-text meta tags
        if text.endswith(":") and len(text) < 40:
            return False  # a sub-heading inside the list ("Jurnal :", "Artikel in Press :")
        if len(_MERGED_ENTRY.findall(text)) >= 2:
            return False  # several numbered entries read as one
        if _GLUED_ENTRY.search(text):
            return False  # two entries on one line: "...https://doi.org/10.4236/ajcc.2012.11001Brini, R. (2021). ..."
    # Sub-headings printed inside the list ("Список источников" ... "Список литературы"; "Fuentes" ... "Referencias
    # bibliográficas") read as entries (#2239): two bare short lines, or one that names a list. One alone can be a
    # reference ("Summa Theologiae"), and so is "Solidworks; n.d.".
    bare_re = _HAS_DIGIT_OR_STOP if structured else _HAS_DIGIT_OR_STOP_PLAIN
    bare = [text for text in texts if len(text) < 40 and not bare_re.search(text)]
    if len(bare) >= 2 or any(_LIST_HEADING.search(text) for text in bare):
        return False
    numbers = [m.group(1) for text in texts if (m := _LEADING_NUMBER.match(text))]
    # every entry printed with its number: they must run 1..n (footnotes cited by a page carry gaps)
    return len(numbers) < len(texts) or _numbering_whole(numbers)


_ABS_LEAD_LABEL = re.compile(
    r"^\s*(?:abstract|summary|synopsis|résumé|resumen|resumo|zusammenfassung|sažetak|الملخص)\s*[:.]?\s*",
    re.I,
)


def _clean_container_abstract(el, strip_leading=True):
    """Extract clean prose paragraphs from a dedicated abstract container element."""
    if el is None:
        return None
    el_copy = copy.copy(el)
    for junk in el_copy.select(
        "figure, .firstPage-container, .firstPage, a.fpp, .imgToggleMsg, .imgToggleMsgClose, "
        ".article-section-header, .dropdown, script, style, nav"
    ):
        junk.decompose()
    # Collect paragraphs and structured sub-headings inside the container
    parts = []
    for node in el_copy.find_all(["h3", "h4", "p"]):
        if node.find_parent("p") is not None:
            continue
        txt = " ".join(node.get_text(" ", strip=True).split())
        if not txt:
            continue
        if node.name in ("h3", "h4") and _ABSTRACT_HEADING.match(txt):
            continue
        parts.append(txt)
    if parts:
        text = "\n".join(parts)
    else:
        text = " ".join(el_copy.get_text(" ", strip=True).split())
    if strip_leading:
        text = _ABS_LEAD_LABEL.sub("", text).strip()
    return text or None


def _extract_template_abstract(soup, lp_content, chosen):
    """Byte-gated abstract extraction for explicit platform/template containers.

    Returns a replacement abstract string when either `chosen` is missing/invalid, OR an explicit
    full-abstract container holds a substantially fuller/English version than `chosen`.
    """
    needs = not chosen or is_not_abstract(chosen)

    # 1. Atypon / Literatum visible abstract blocks (skip World Scientific & T&F which have dedicated handlers).
    if (
        (_has(lp_content, "abstractSection") or _has(lp_content, "hlFld-Abstract"))
        and not _has(lp_content, "wspc-site")
        and not _has(lp_content, "tandfonline.com")
    ):
        block = (
            soup.select_one("div.abstractSection.abstractInFull")
            or soup.select_one("div.hlFld-Abstract div.abstractSection")
            or soup.select_one("div.hlFld-Abstract")
            or soup.select_one("div.abstractSection")
        )
        if block is not None and not _in_other_works_block(block):
            heading_el = block.find(["h2", "h3", "h4"])
            heading_txt = " ".join(heading_el.get_text(" ", strip=True).split()).lower() if heading_el else ""
            non_link = " ".join(
                t.strip() for t in block.strings if t.strip() and not t.find_parent(["a", "h2", "h3", "h4"])
            )
            if heading_txt not in ("excerpt", "extract", "first page", "preview", "citation") and len(non_link) >= 20:
                cand = _clean_container_abstract(block)
                if (
                    cand
                    and len(cand) >= 40
                    and not cand.endswith(_CUT_ENDS)
                    and not re.search(r",\s*pp\.?$", cand, re.I)
                    and not is_not_abstract(cand)
                ):
                    if needs or (
                        len(chosen) < 0.8 * len(cand)
                        and not (is_english(chosen) and is_other_language(cand))
                    ):
                        return cand

    # 2. Cairn modern template: #article-resume (preferring English div.corps) or book Présentation box.
    if _has(lp_content, "cairn.info"):
        resume = soup.select_one("div#article-resume")
        if resume is not None:
            versions = []
            for corps in resume.select("div.corps"):
                txt = _clean_container_abstract(corps, strip_leading=False)
                if txt and len(txt) >= 40 and not is_not_abstract(txt):
                    versions.append(txt)
            if versions:
                eng = next((v for v in versions if is_english(v)), None)
                if eng and (needs or not is_english(chosen)):
                    return eng
                if needs:
                    return versions[0]
        if needs:
            for h in soup.find_all(["h2", "h3", "h4"]):
                if " ".join(h.get_text(" ", strip=True).split()).lower() == "présentation":
                    sib = h.find_next_sibling("div", class_="shadow-frame")
                    if sib is not None:
                        txt = _clean_container_abstract(sib, strip_leading=False)
                        if txt and len(txt) >= 100 and not is_not_abstract(txt):
                            return txt

    # 3. Explicit multi-section abstract containers that sometimes got truncated to their first <p>.
    for marker, selector in (
        ("article-abstract", "div.article-abstract"),
        ("divbody Abstract", "div.divbody.Abstract"),
        ("text-justify", "div#abstract div.text-justify"),
    ):
        if _has(lp_content, marker):
            box = soup.select_one(selector)
            if box is not None and not _in_other_works_block(box):
                cand = _clean_container_abstract(box)
                if cand and 100 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                    if needs or (
                        len(chosen) < 0.5 * len(cand)
                        and not (is_english(chosen) and is_other_language(cand))
                    ):
                        return cand

    # 4. Czech Solen journals: English abstract sits in div.engdescr > p.annotation beside Czech p.annotation.
    if _has(lp_content, "engdescr") and (needs or not is_english(chosen)):
        eng_p = soup.select_one("div.engdescr p.annotation")
        if eng_p is not None:
            cand = " ".join(eng_p.get_text(" ", strip=True).split())
            if cand and len(cand) >= 100 and is_english(cand) and not is_not_abstract(cand):
                return cand

    if not needs:
        return None

    # 5. Fill-only platform & explicit-container readers (only when abstract is still missing).
    if _has(lp_content, "record-description") and _has(lp_content, "zenodo"):
        rd = soup.select_one("div.record-description")
        if rd is not None:
            cand = _clean_container_abstract(rd, strip_leading=False)
            if cand and len(cand) <= 10_000 and not is_not_abstract(cand):
                return cand

    if _has(lp_content, "card_summary"):
        cs = soup.select_one("div.card_summary_wrap div.card_summary")
        if cs is not None:
            cand = _clean_container_abstract(cs, strip_leading=False)
            if cand and 100 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                return cand

    if _has(lp_content, "scientific.net"):
        desc = soup.find("meta", attrs={"name": "description"})
        if desc is not None:
            cand = " ".join((desc.get("content") or "").split())
            if 150 <= len(cand) <= 10_000 and not cand.endswith(_CUT_ENDS) and not is_not_abstract(cand):
                return cand

    if _has(lp_content, 'class="detail"'):
        det = soup.select_one("div.left.content p.detail")
        if det is not None:
            cand = " ".join(det.get_text(" ", strip=True).split())
            if 100 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                return cand

    if _has(lp_content, "biblio content abstract"):
        wb = soup.select_one("div.biblio.content.abstract div.wb")
        if wb is not None:
            cand = " ".join(wb.get_text(" ", strip=True).split())
            if 100 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                return cand

    if _has(lp_content, "panel-article-body"):
        at = soup.select_one("div.panel-article-body div.article-text.words-wrap")
        if at is not None:
            cand = _clean_container_abstract(at)
            if cand and 100 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                return cand

    for marker, selector, min_len in (
        ("tabcontent", "div#abstract.tabcontent", 100),
        ("magArticleAbstract", "div.magArticleAbstract", 100),
        ("abstract pr-3", "div.abstract.pr-3", 100),
        ("item abstract", "div.item.abstract div.value", 100),
        ("item abstract", "section.item.abstract", 40),
        ("bwr-contents", "div.bwr-contents > div.rte-text", 60),
        ("product-detail-description-text", "div.product-detail-description-text", 60),
        ("synopsis content", "div.synopsis.content", 60),
        ("book-description", "div.book-description", 60),
        ("product--description", "div.product--description", 60),
        ("book_details", "div#book_details div.description", 60),
    ):
        if _has(lp_content, marker):
            if selector == "div.item.abstract div.value" and _has(lp_content, "Open Monograph Press"):
                continue
            box = soup.select_one(selector)
            if box is not None and not _in_other_works_block(box):
                cand = _clean_container_abstract(box)
                if (
                    cand
                    and min_len <= len(cand) <= 10_000
                    and not re.match(r"^(?:doi\s*[:=]\s*10\.|https?://)", cand, re.I)
                    and not (
                        selector == "section.item.abstract"
                        and (_OJS_NOT_ABSTRACT_LEAD.match(cand) or (len(cand) < 300 and _OJS_REFERENCE_ONLY.search(cand)))
                    )
                    and not is_not_abstract(cand)
                ):
                    return cand

    # JATS XML <abstract> element embedded directly in an XML document.
    xml_prefix = b"<?xml" if isinstance(lp_content, bytes) else "<?xml"
    if lp_content.lstrip()[:200].startswith(xml_prefix) and _has(lp_content, "<abstract"):
        jats_abs = soup.find("abstract")
        if jats_abs is not None and not _in_other_works_block(jats_abs):
            cand = _clean_container_abstract(jats_abs)
            if cand and 40 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                return cand

    # Digital Commons short abstract inside div.element#abstract.
    if _has(lp_content, "bepress_citation_abstract_html_url"):
        dc_abs = soup.select_one("div.element#abstract")
        if dc_abs is not None and not _in_other_works_block(dc_abs):
            cand = _clean_container_abstract(dc_abs)
            if cand and 25 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                return cand

    # Event/proceedings portals using <section class="detalhe-processo"> dt/dd pairs.
    if _has(lp_content, "detalhe-processo"):
        for dt in soup.select("section.detalhe-processo dt"):
            if _ABSTRACT_HEADING.match(dt.get_text(" ", strip=True)):
                dd = dt.find_next_sibling("dd")
                if dd is not None:
                    cand = _clean_container_abstract(dd, strip_leading=False)
                    if cand and 40 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                        return cand

    # JSON-LD embedded inside <meta name="application/ld+json" content="..."> description.
    if _has(lp_content, 'name="application/ld+json"'):
        meta_ld = soup.find("meta", attrs={"name": "application/ld+json"})
        if meta_ld and meta_ld.get("content"):
            try:
                payload = json.loads(meta_ld["content"])
                if isinstance(payload, dict):
                    desc = payload.get("description")
                    if isinstance(desc, str):
                        cand = " ".join(desc.split()).strip()
                        if 60 <= len(cand) <= 10_000 and not is_not_abstract(cand):
                            return cand
            except Exception:
                pass

    return None


def _dedup_doubled_abstract(text):
    """Collapse an abstract whose text was concatenated with an exact copy of itself."""
    if not text or len(text) < 240:
        return text
    s = text.strip()
    n = len(s)
    # Check exact half match with optional 1-2 char whitespace separator between copies
    for gap in (0, 1, 2):
        if (n - gap) % 2 != 0:
            continue
        half = (n - gap) // 2
        left, right = s[:half].strip(), s[half + gap:].strip()
        if (
            left
            and left == right
            and len({sent.strip() for sent in re.split(r"[.!?]+", left) if sent.strip()}) >= 2
        ):
            return left
    return text


def parse_page(lp_content, namespace, resolved_url=None):
    soup = BeautifulSoup(lp_content, parser='lxml', features='lxml')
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
    # read before the parsers run: APS.parse_affs_2 removes <sup> marks from this soup (#2146)
    aps_has_notes, aps_names = (
        aps_corresponding_names(soup, return_has_notes=True)
        if namespace == "doi" and _has(lp_content, "contrib-notes")
        else (False, [])
    )
    aps_abs = aps_abstract(soup) if namespace == "doi" and _has(lp_content, "journals.aps.org") else None
    sc_aff_map = _silverchair_aff_spacing_map(soup) if _has(lp_content, "info-card-affilitation") else {}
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
    cop_comment_data = (
        copernicus_comment_data(soup, given_url) or copernicus_comment_data(soup, resolved_url)
    ) if (namespace == "doi" and _has(lp_content, "copernicus.org")) else None
    f1000_ref_authors = (
        _f1000_referee_response_authors(soup, given_url, resolved_url)
        if namespace == "doi" and _has(lp_content, "referee-response-container")
        else None
    )
    copernicus_comment = bool(cop_comment_data is not None or (
        namespace == "doi" and any(u and re.search(r"#(AC|RC|CC|EC|CEC)\d+$", u) for u in (given_url, resolved_url))
        and _has(lp_content, "copernicus.org")
    ))
    cop_names = copernicus_corresponding_names(soup) if namespace == "doi" and _has(lp_content, "copernicus.org") and (
        _has(lp_content, "CORRESPONDING AUTHOR") or _has(lp_content, "correspondence-statement")) and not (
        copernicus_comment) else []
    cop_mto = _has(lp_content, "co_mto_htmlabstract")
    cop_mto_abs = copernicus_mto_abstract(soup) if cop_mto else None
    cop_mto_pdf = copernicus_mto_pdf(soup) if cop_mto else None
    # Open Journal Systems sites mark the primary contact, a lone e-mail, a starred byline or "Author for correspondence"
    # (#2166); read before the parsers run, used only when the winning parser marked no one
    ojs_page = is_ojs_page(soup, lp_content)
    ojs_marks = ojs_corresponding_marks(soup, lp_content, ojs_page)
    # and print the abstract in the theme's own block (#2267). On a page that has that block the OJS reader alone
    # decides what is printed in it: the generic heading reader is kept off it below (#2239 round 4)
    ojs_blocks = ojs_abstract_blocks(soup, lp_content) if namespace == "doi" and ojs_page else []
    ojs_abs = ojs_abstract(soup, lp_content, ojs_blocks) if namespace == "doi" and ojs_page else None
    # Atypon Literatum sites name the corresponding author in a correspondence note or the author's own block (#2220);
    # read before the parsers run, used only when the winning parser marked no one
    literatum = namespace == "doi" and is_literatum_page(lp_content)
    literatum_marks = (
        literatum_corresponding_marks(soup)
        if literatum and (_has(lp_content, "orrespond") or _has(lp_content, "icon-mail") or _has(lp_content, "icon-Email"))
        else None
    )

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
    # Research Square Next.js pages store author affiliations and abstract in __NEXT_DATA__ and the versioned PDF link
    # in the DOM (citation_pdf_url points to latest.pdf, which can be a newer version than this page's DOI).
    rs_page = _has(lp_content, "researchsquare.com") and _has(lp_content, "__NEXT_DATA__")
    rs_pairs = research_square_affiliations(lp_content) if rs_page else []
    rs_abs, rs_withdrawn = research_square_abstract(lp_content) if rs_page else (None, False)
    rs_pdf = research_square_pdf(soup) if rs_page else None

    # Springer Nature's reference list, acknowledgments and funding sections (#2239 round 6): read before the parsers
    # run, used for each key the winning parser left empty
    back_matter = springer_nature_back_matter(soup, lp_content) if _has(lp_content, "c-article-references__item") \
        or _has(lp_content, "c-article-section__content") else {}
    if not back_matter and literatum:
        back_matter = literatum_back_matter(soup, lp_content)
    if not back_matter and (ojs_page or _has(lp_content, "articleCitations") or _has(lp_content, "acc_panel")):
        back_matter = ojs_back_matter(soup)
    if not back_matter and _has(lp_content, "scielo"):
        back_matter = scielo_back_matter(soup, lp_content)
    if not back_matter and (_has(lp_content, "js-splitview-ref-list") or _has(lp_content, "funding-statement") or _has(lp_content, "tableFootLabel") or _has(lp_content, "footnote-compatibility")):
        back_matter = silverchair_back_matter(soup)
    if not back_matter and _has(lp_content, "reference-content") and _has(lp_content, "jamanetwork"):
        back_matter = jama_back_matter(soup)
    if not back_matter.get("references_complete") and _has(lp_content, "ref-text") and _has(lp_content, "ref-num"):
        aip_bm = aip_back_matter(soup)
        if aip_bm.get("references"):
            back_matter = {**back_matter, **aip_bm}
    if not back_matter and _has(lp_content, 'id="references"') and _has(lp_content, 'class="references"'):
        back_matter = aps_back_matter(soup)
    if not back_matter and (_has(lp_content, "ref__title") or _has(lp_content, "ref__authors")):
        back_matter = elsevier_ref_back_matter(soup)
    if not back_matter and _has(lp_content, "$reftext"):
        back_matter = dovepress_back_matter(soup)
    if not back_matter and _has(lp_content, 'id="ref1"') and _has(lp_content, "scirp.org"):
        back_matter = scirp_back_matter(soup)
    if not back_matter and (
        (_has(lp_content, "reference-list__item") and _has(lp_content, 'id="references"'))
        or (_has(lp_content, "elifesciences.org") and _has(lp_content, "article-section__header_text"))
    ):
        back_matter = elife_back_matter(soup)
    if not back_matter and (_has(lp_content, "ref-data") or _has(lp_content, "jats-ref-pub")):
        back_matter = korean_jats_ref_back_matter(soup)
    if not back_matter and _has(lp_content, "html-references_list"):
        back_matter = mdpi_back_matter(soup)
    if not back_matter and (_has(lp_content, "References__item") or _has(lp_content, "ReferencesCopy1")):
        back_matter = frontiers_back_matter(soup)
    if not back_matter and _has(lp_content, 'class="references"') and _has(lp_content, "reflinks"):
        back_matter = plos_back_matter(soup)
    if not back_matter and _has(lp_content, 'name="ncbi_db"') and _has(lp_content, "ref-list"):
        back_matter = pmc_back_matter(soup)
    if not back_matter and (_has(lp_content, "article-references__item") or _has(lp_content, 'id="article-references"')):
        back_matter = lww_back_matter(soup)
    if not back_matter and _has(lp_content, "ref-cit"):
        back_matter = highwire_back_matter(soup)
    if not back_matter and _has(lp_content, "reference-mixed-citation"):
        back_matter = degruyter_back_matter(soup)
    if not back_matter and _has(lp_content, 'class="select_sub"'):
        back_matter = karger_back_matter(soup)
    if not back_matter and _has(lp_content, "ArticleReferences_articleReference"):
        back_matter = hindawi_back_matter(soup)
    if not back_matter and _has(lp_content, "ReferenceLinks") and _has(lp_content, 'class="references"'):
        back_matter = sciencedirect_back_matter(soup)
    if not back_matter and _has(lp_content, "reference-surname"):
        back_matter = microbiology_back_matter(soup)
    if not back_matter and _has(lp_content, "decoupe-bibliographie"):
        back_matter = cairn_back_matter(soup)
    if not back_matter and _has(lp_content, "openedition.org") and (_has(lp_content, "bibliograph") or _has(lp_content, "notes_text")):
        back_matter = openedition_back_matter(soup)
    if not back_matter and _has(lp_content, "referenceList") and _has(lp_content, "refList"):
        back_matter = apa_psycnet_back_matter(soup)
    if not back_matter and rs_page and _has(lp_content, "_fulltext-content"):
        back_matter = research_square_back_matter(soup)
    if not back_matter and _has(lp_content, "copernicus.org") and _has(lp_content, "header-element"):
        back_matter = copernicus_back_matter(soup)
    if "funding_statement" not in back_matter and _has(lp_content, "papers.ssrn.com"):
        back_matter = {**ssrn_back_matter(soup), **back_matter}
    # any other page whose citation_reference tags print each reference's text (plain, not Highwire key=value);
    # never Cambridge Core's: its tags hold the article's footnotes, or only the entries the site resolved, never the
    # whole list, and cup.py reads the page's own list (#2222)
    if "references" not in back_matter and _has(lp_content, "citation_reference") and not (
            _has(lp_content, "cambridge.org") and is_cambridge_core_page(soup)):
        back_matter = {**plain_citation_tags(soup), **back_matter}
    if "references" not in back_matter and _has(lp_content, "RptRef"):
        back_matter = {**doiserbia_back_matter(soup), **back_matter}
    if "references" not in back_matter and _has(lp_content, "archiveLitLayer"):
        back_matter = {**aerzteblatt_back_matter(soup, lp_content), **back_matter}
    if "references" not in back_matter and _has(lp_content, "cyberleninka.ru") and _has(lp_content, 'class="ocr"'):
        back_matter = {**cyberleninka_back_matter(soup), **back_matter}
    if "references" not in back_matter and _has(lp_content, "J_author"):
        back_matter = {**magtech_jauthor_back_matter(soup), **back_matter}
    if "references" not in back_matter and any(
            _has(lp_content, kw) for kw in ("eferenc", "EFERENC", "ibliogr", "IBLIOGR", "iteratur", "ITERATUR",
                                            "eflist", "aynak", "литератур", "Литератур", "ЛИТЕРАТУР",
                                            "источник", "ИСТОЧНИК")):
        back_matter = {**generic_visible_references(soup, lp_content, resolved_url), **back_matter}
    if "references" not in back_matter and _has(lp_content, "citation_reference") and not (
            _has(lp_content, "cambridge.org") and soup.select_one("#references-list") is not None and is_cambridge_core_page(soup)):
        back_matter = {**highwire_citation_tags(soup, lp_content), **back_matter}
    # then any page's own "Acknowledgments" / "Funding" sections, for the keys still empty
    if not ("acknowledgments" in back_matter and "funding_statement" in back_matter):
        back_matter = {**headed_back_matter(soup, lp_content), **back_matter}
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
        openings.extend(text for tag in soup.select("section.abstract.extract")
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

    # IEEE Xplore's abstract (its og:description, when the page's own record says it has one) fills a page whose
    # record lists no authors, so that the IEEE parser never ran: proceedings volumes, discussions (#2239 phase 2).
    if not authors_and_abstract.get('abstract') and namespace == "doi" and _has(
            lp_content, "xplGlobal.document.metadata") and _has(lp_content, '"sections":{"abstract":"true"'):
        if (ieee := IEEE(soup).get_abstract()) and not is_not_abstract(ieee):
            authors_and_abstract['abstract'] = ieee

    # Research Square's abstract from __NEXT_DATA__ (or clear withdrawal notices on withdrawn preprints).
    if rs_withdrawn:
        authors_and_abstract['abstract'] = None
    elif rs_abs and (not authors_and_abstract.get('abstract') or is_not_abstract(authors_and_abstract['abstract'])):
        authors_and_abstract['abstract'] = rs_abs

    # Copernicus Meeting Organizer abstract from div.co_mto_htmlabstract-content (empty when withdrawn).
    if cop_mto:
        authors_and_abstract['abstract'] = cop_mto_abs

    # OpenEdition Books 2025 chapter pages render full text under #anchor-fulltext and stuff the opening
    # paragraph into meta description / citation_abstract when no abstract section exists.
    oe_chapter_no_abs = (
        _has(lp_content, "anchor-fulltext")
        and soup.find(id="anchor-fulltext") is not None
        and soup.select_one("#resume, .resume_text, #abstract, #resumes, .abstract") is None
    )
    if oe_chapter_no_abs:
        authors_and_abstract['abstract'] = None

    # Inlibra PDF viewer chapter pages carry parent book/issue metadata in citation_author; use only the chapter panel.
    if _has(lp_content, "pdf-viewer__panel"):
        inlibra_ch_authors = inlibra_pdf_viewer_authors(soup)
        if inlibra_ch_authors is not None:
            authors_and_abstract['authors'] = inlibra_ch_authors

    # Beck / Vahlen / Nomos eLibrary parent book/issue pages resolved from a chapter/article DOI:
    # the book-level authors and Zusammenfassung belong to the parent volume, not the TOC chapter entry.
    inlibra_parent_toc = False
    if _has(lp_content, "pl-contents__item") and resolved_url:
        toc_ch_authors = inlibra_parent_toc_chapter(soup, resolved_url)
        if toc_ch_authors is not None:
            inlibra_parent_toc = True
            authors_and_abstract['authors'] = toc_ch_authors
            authors_and_abstract['abstract'] = None

    # Fills after every site's own reader (#2239), each only while the page still has no abstract. Never on a
    # peer-review report's page (it carries the reviewed article's tags and abstract) nor on World Scientific pages,
    # whose own reader above decides there (it turns down chapter previews printed under "Abstract:").
    def needs_abstract():
        chosen = authors_and_abstract.get('abstract')
        return not chosen or is_not_abstract(chosen)

    if needs_abstract() and not rs_withdrawn and not cop_mto and not oe_chapter_no_abs and not inlibra_parent_toc:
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

    # Byte-gated template & explicit-container abstract recovery (Atypon/Literatum, Cairn, Zenodo, MUSE books, etc.)
    if not rs_withdrawn and not cop_mto and not oe_chapter_no_abs and not inlibra_parent_toc and not _is_review_report_url(given_url, resolved_url):
        if tpl_abs := _extract_template_abstract(soup, lp_content, authors_and_abstract.get('abstract')):
            authors_and_abstract['abstract'] = tpl_abs

    # A meta tag may hold one part of the abstract the page prints whole in its abstract block (PubMed's description:
    # the last part of a structured abstract; RAND's citation_abstract: two sentences of three) (#2239 phase 2, round 3)
    reader = None
    chosen = authors_and_abstract.get('abstract')
    not_its_own = bool(chosen) and _has_no_abstract_of_its_own(soup, lp_content, given_url, resolved_url)
    if chosen and isinstance(chosen, str) and not not_its_own:
        chosen = _dedup_doubled_abstract(chosen)
        authors_and_abstract['abstract'] = chosen
        reader = GenericPublisherParser(soup)
        if whole := reader.whole_printed_abstract(chosen):
            authors_and_abstract['abstract'] = whole

    # "If several language versions are shown, give the English one": when the abstract chosen so far is in another
    # language and the page marks an abstract block as English (HAL: <div class="abstract-content en" lang="en">
    # beside its lang="fr" twin; the meta tags hold the French one only), that block is the abstract (#2239 phase 2).
    # Springer's German journals mark it <section data-title="Abstract" lang="en"> after the "Zusammenfassung".
    other_language = bool(chosen := authors_and_abstract.get('abstract')) and is_other_language(chosen)
    if other_language and _has(lp_content, 'lang="en"'):
        for block in soup.select('[class*="abstract"][lang^="en"], section[data-title="Abstract"][lang^="en"]'):
            if _in_other_works_block(block):
                continue
            block = copy.copy(block)  # never edit the page: the block's own "Abstract" heading and its language
            for tag in block.find_all(_BLOCK_LABELS):  # switch ("en") are labels, not abstract text
                if _ABSTRACT_HEADING.match(tag.get_text()) or (tag.name == "a" and tag.get("hreflang")):
                    tag.decompose()
            text = " ".join(block.get_text(" ", strip=True).split())
            if len(text) > 200 and is_english(text):
                authors_and_abstract['abstract'] = text
                other_language = False
                break
    # ... or prints the versions as values of one field, each in its own element (DSpace 7: the tags hold the first)
    if other_language and reader is not None and (twin := reader.english_sibling_version(chosen)):
        authors_and_abstract['abstract'] = twin

    # A record page no parser found authors on gets its Dublin Core / EPrints creators (EPrints'
    # eprints.creators_name, DSpace's DC.creator in any case, citation_authors lists) (#2239). Record pages only:
    # on publisher pages the creator tags would change which publisher parser wins.
    if namespace == "pmh" and not authors_and_abstract.get('authors'):
        authors_and_abstract['authors'] = record_page_authors(soup, lp_content)
    if not authors_and_abstract.get('authors') and _has(lp_content, "ld+json"):
        authors_and_abstract['authors'] = _jsonld_authors(lp_content)
    if not authors_and_abstract.get('authors') and _has(lp_content, 'itemprop="author"'):
        authors_and_abstract['authors'] = _as_authors(microdata_authors(soup, skip_aside=True))
    if not authors_and_abstract.get('authors') and _has(lp_content, "details-panel") and _has(lp_content, 'property="author"'):
        from parseland_lib.publisher.parsers.pdfjs import parse_epdf_details_panel
        epdf_data = parse_epdf_details_panel(soup)
        if epdf_data.get('authors'):
            authors_and_abstract['authors'] = epdf_data['authors']
        if not authors_and_abstract.get('abstract') and epdf_data.get('abstract'):
            authors_and_abstract['abstract'] = epdf_data['abstract']
    if not authors_and_abstract.get('authors') and not _has(lp_content, "block--product") and not _has(lp_content, "eprints.creators_name") and (
        _has(lp_content, "citation_authors")
        or _has(lp_content, "dc.creator")
        or _has(lp_content, "DC.creator")
        or _has(lp_content, "DC.Creator")
        or _has(lp_content, "dcterms.creator")
    ):
        authors_and_abstract['authors'] = dublin_core_authors(
            soup, keys=("dc.creator", "dcterms.creator", "dc.creator.personalname")
        )
    if not authors_and_abstract.get('authors') and _has(lp_content, "schema.org/author"):
        schema_names = [
            " ".join((m.get("content") or "").split())
            for m in soup.find_all("meta", attrs={"property": re.compile(r"^https?://schema\.org/author$", re.I)})
            if (m.get("content") or "").strip()
        ]
        if schema_names:
            authors_and_abstract['authors'] = _as_authors(schema_names)
    if not authors_and_abstract.get('authors') and _has(lp_content, "og:book:author") and not _has(lp_content, "inlibra.com"):
        book_auths = [
            " ".join((m.get("content") or "").split())
            for m in soup.find_all("meta", attrs={"property": "og:book:author"})
            if (m.get("content") or "").strip()
        ]
        if book_auths:
            authors_and_abstract['authors'] = _as_authors(book_auths)
    if not authors_and_abstract.get('authors'):
        authors_and_abstract['authors'] = fallback_template_authors(soup, lp_content, resolved_url)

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

    if authors_and_abstract and authors_and_abstract.get('authors'):
        authors = []
        for author in authors_and_abstract['authors']:
            # handle both dict and object formats
            name = author.get("name", "") if isinstance(author, dict) else getattr(author, "name", "")
            if _has(lp_content, "loa__item__name"):
                name = strip_author_degrees(name)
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
        # Split a lone comma-separated list of full 3-to-5-word person names (e.g. Surname Given Patronymic, ...)
        # that a repository/deposit page put in a single author field, never touching "Surname, Given" or org strings.
        if len(authors) == 1 and not authors[0]["affiliations"] and "," in authors[0]["name"]:
            _raw_parts = [p.strip() for p in authors[0]["name"].split(",") if p.strip()]
            _org_tokens = {
                "university", "department", "institute", "college", "school", "hospital", "center", "centre",
                "faculty", "laboratory", "academy", "ministry", "national", "international", "research",
                "corporation", "company", "inc", "ltd", "llc", "gmbh", "press", "association", "society",
                "foundation", "council", "committee", "group", "project", "consortium", "editorial", "board",
                "phd", "md", "dr", "prof", "jr", "sr", "ii", "iii", "iv",
            }
            if len(_raw_parts) >= 2 and all(
                "(" not in p and ")" not in p and "[" not in p and "]" not in p
                and not any(ch.isdigit() for ch in p)
                and 3 <= len(re.findall(r"[^\W\d_]+(?:['’`-][^\W\d_]+)*", p)) <= 5
                and not any(
                    w.lower().strip(".'`’") in _org_tokens
                    for w in re.findall(r"[^\W\d_]+", p)
                )
                for p in _raw_parts
            ):
                _corr_flag = authors[0]["is_corresponding"]
                authors = [
                    {"name": p, "affiliations": [], "is_corresponding": _corr_flag}
                    for p in _raw_parts
                ]
        # Popup-byline author list (span.popupWindowFrom + #popupWindow affiliation) when the winning parser
        # collapsed pipe-separated authors into a single name string.
        if _has(lp_content, "popupWindowFrom") and any("|" in (a.get("name") or "") for a in authors):
            popup_spans = soup.select("span.popupWindowFrom")
            if len(popup_spans) >= 2:
                popup_aff_el = soup.find(id="popupWindow")
                popup_aff = " ".join(popup_aff_el.get_text(" ", strip=True).split()) if popup_aff_el else ""
                parsed_popup = []
                for sp in popup_spans:
                    has_star = any("*" in sup.get_text() for sup in sp.find_all("sup"))
                    name_parts = [
                        t.strip() for t in sp.find_all(string=True, recursive=False) if t.strip()
                    ]
                    nm = " ".join(name_parts).strip(" ,;*†‡|")
                    if nm and len(nm) <= 80:
                        parsed_popup.append({
                            "name": nm,
                            "affiliations": [{"name": popup_aff}] if popup_aff else [],
                            "is_corresponding": has_star,
                        })
                if len(parsed_popup) >= 2:
                    n_star = sum(1 for a in parsed_popup if a["is_corresponding"])
                    if n_star == 0 or n_star == len(parsed_popup):
                        for a in parsed_popup:
                            a["is_corresponding"] = None
                    authors = parsed_popup
        # Clean glued ROR URLs (e.g. "https://ror.org/00za53h95Johns Hopkins...") and HighWire glued
        # sequential superscript digits ("1Department of...", "2Faculty of...") on affiliation strings.
        all_aff_strs = [a["name"] for auth in authors for a in auth["affiliations"] if a.get("name")]
        if all_aff_strs:
            if any("ror.org/" in s.lower() for s in all_aff_strs):
                for auth in authors:
                    for a in auth["affiliations"]:
                        if a.get("name"):
                            s = _ROR_AFF_PREFIX_RE.sub("", a["name"])
                            s = _ROR_AFF_INLINE_RE.sub("", s)
                            a["name"] = s.strip()
            if any("|" in s for s in all_aff_strs):
                for auth in authors:
                    for a in auth["affiliations"]:
                        val = (a.get("name") or "").strip()
                        if "|" in val:
                            parts = [p.strip() for p in val.split("|") if p.strip()]
                            if len(parts) >= 2 and len({p.lower() for p in parts}) == 1:
                                a["name"] = parts[0]
            if _has(lp_content, "core-authors") or _has(lp_content, "science.org"):
                for auth in authors:
                    auth["affiliations"] = [
                        a for a in auth["affiliations"]
                        if not _NEWS_WRITER_AFF_RE.match((a.get("name") or "").strip())
                    ]
            if _has(lp_content, "citation_author_institution") and not _has(lp_content, "ascelibrary.org"):
                glued_nums = set()
                glued_count = 0
                for s in all_aff_strs:
                    m = _GLUED_NUM_AFF_RE.match(s)
                    if m:
                        glued_nums.add(m.group(1))
                        glued_count += 1
                if "1" in glued_nums and glued_count >= max(2, len(all_aff_strs) // 2):
                    for auth in authors:
                        for a in auth["affiliations"]:
                            if a.get("name") and _GLUED_NUM_AFF_RE.match(a["name"]):
                                a["name"] = _GLUED_NUM_AFF_RE.sub("", a["name"]).strip()
        # Two bylines the page's citation_author tags put right (#2239): Springer Nature's affiliation list gives
        # the authors grouped by affiliation, and Silverchair prints a group author no info card holds.
        grouped = len(authors) > 1 and _has(lp_content, "c-article-author-affiliation__list")
        byline_group = _has(lp_content, "al-author-by")
        if namespace == "doi" and (grouped or byline_group) and _has(lp_content, "citation_author"):
            tag_names = [name for meta in soup.find_all("meta", attrs={"name": "citation_author"})
                         if (name := (meta.get("content") or "").strip())]
            if byline_group:
                authors = _add_byline_groups(authors, soup, tag_names)
            if grouped:
                authors = _in_tag_order(authors, tag_names)
        authors_and_abstract['authors'] = authors
        _fill_affiliations_by_name(authors, jci_pairs)
        _fill_affiliations_by_name(authors, zenodo_pairs)
        _fill_affiliations_by_name(authors, rs_pairs)
        enrich_template_affiliations(soup, lp_content, authors)
        if sc_aff_map:
            _repair_silverchair_affiliations(sc_aff_map, authors)
        if cop_mto:
            for a in authors:
                for aff in a.get("affiliations") or []:
                    if isinstance(aff, dict) and aff.get("name"):
                        aff["name"] = strip_trailing_paren_email(aff["name"])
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
        # APS's contrib-notes are authoritative when present: every-author email notes mark no one, while
        # Contact author notes mark all listed symbols (*, †, ‡, ∥), not just '*'.
        if aps_has_notes and (not aps_names or any(same_person(a["name"], n) for a in authors for n in aps_names)):
            for a in authors:
                a["is_corresponding"] = False
            _mark_corresponding_by_name(authors, aps_names)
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
        if authors and not any(a["is_corresponding"] for a in authors) and not aps_has_notes and dp_names is None:
            if _has(lp_content, "corrAuthPopupClick"):
                jstage_corr = []
                for link in soup.select("a[onclick*='corrAuthPopupClick']"):
                    li = link.find_parent("li")
                    if li is not None:
                        sp = li.find("span")
                        if sp is not None:
                            nm = " ".join(sp.get_text(" ", strip=True).split()).strip(" ,;*†‡")
                            if nm and len(nm) <= 80 and nm not in jstage_corr:
                                jstage_corr.append(nm)
                if jstage_corr:
                    _mark_corresponding_by_name(authors, jstage_corr)
            elif len(authors) >= 2 and _has(lp_content, "<sup>*</sup>") and _has(lp_content, "search.php"):
                yekta_corr = []
                for sup in soup.find_all("sup"):
                    if sup.get_text(strip=True) != "*":
                        continue
                    nxt = sup.find_next_sibling("sup")
                    if nxt is None or not nxt.get_text(strip=True).isdigit():
                        continue
                    prev = sup.find_previous_sibling("a")
                    if prev is not None and "author=" in (prev.get("href") or ""):
                        nm = " ".join(prev.get_text(" ", strip=True).split()).strip(" ,;*†‡")
                        if nm and len(nm) <= 80 and nm not in yekta_corr:
                            yekta_corr.append(nm)
                if 0 < len(yekta_corr) < len(authors):
                    _mark_corresponding_by_name(authors, yekta_corr)
        if (
            authors
            and not any(a["is_corresponding"] for a in authors)
            and not aps_has_notes
            and dp_names is None
            and not copernicus_comment
            and not ojs_page
            and not _is_review_report_url(given_url, resolved_url)
            and not (_has(lp_content, "cambridge.org") and is_cambridge_core_page(soup))
        ):
            gen_corr = generic_corresponding_names(soup, [a["name"] for a in authors], lp_content)
            if gen_corr:
                _mark_corresponding_by_name(authors, gen_corr)
        # On a Copernicus comment's page every mark is the discussed preprint's, whichever reader found it: the
        # meta-tag parser reads the same pop-up as the Copernicus reader that is switched off above (#2239)
        if copernicus_comment and any(a["is_corresponding"] for a in authors):
            for a in authors:
                a["is_corresponding"] = None

    # Merge into a single response
    response = authors_and_abstract
    response.update(fulltext_location or {})
    if rs_pdf and (not response.get("pdf_url") or response["pdf_url"].endswith("/latest.pdf")):
        response["pdf_url"] = rs_pdf
    if cop_mto:
        response["pdf_url"] = cop_mto_pdf
    if cop_comment_data is not None:
        preprint_authors = response.get("authors") or []
        comment_authors = []
        for ca in cop_comment_data["authors"]:
            matched_affs = []
            for pa in preprint_authors:
                if same_person(pa.get("name") or "", ca["name"]):
                    matched_affs = pa.get("affiliations") or []
                    break
            comment_authors.append({
                "name": ca["name"],
                "affiliations": matched_affs,
                "is_corresponding": False,
            })
        response["authors"] = comment_authors
        response["abstract"] = None
        response["pdf_url"] = cop_comment_data["pdf_url"]
        response["license"] = None
        back_matter, notes = {}, {}
        response.update(acknowledgments=None, funding_statement=None, references=None, references_complete=False)
    if f1000_ref_authors is not None:
        response["authors"] = f1000_ref_authors
        response["abstract"] = None
        response["pdf_url"] = None
        back_matter, notes = {}, {}
        response.update(acknowledgments=None, funding_statement=None, references=None, references_complete=False)
    # eLife /peer-reviews and PeerJ /articles/.../reviews/ pages show the reviewed article's PDF/submission, not the review's.
    if any(u and re.search(r"/peer-reviews(?:[/?#]|$)|peerj\.com/articles/[^/]+/reviews/", u, re.I) for u in (given_url, resolved_url)):
        response["pdf_url"] = None
    # PLOS peer-review DOIs (.r001..r999) redirect to the reviewed article page; its PDF and license belong to the article.
    if any(u and _PLOS_REVIEW_DOI.search(u) for u in (given_url, resolved_url)):
        response["pdf_url"] = None
        response["license"] = None
        if _has(lp_content, "peer-review-accordion-item") and (
            rev_authors := _plos_peer_review_authors(soup, given_url, resolved_url)
        ):
            response["authors"] = rev_authors
    # A DIGIBIB record's PDF is in its harvested metadata, not in a link the PDF finder reads (#2239 round 8b)
    if namespace == "pmh" and not response.get("pdf_url") and digibib_record:
        response["pdf_url"] = digibib_pdf(soup)
    # Figshare's "Download" link serves whatever the item's file is (a TIFF figure, a spreadsheet): it is a PDF link
    # only when the item lists a PDF file (#2239: 15 of 1,000 sampled records were figures and datasets).
    if ("/ndownloader/files/" in (response.get("pdf_url") or "")
            and not _has(lp_content, "application\\u002Fpdf") and not _has(lp_content, "application/pdf")):
        response["pdf_url"] = None

    # LWW journal homepages (/pages/default.aspx) list featured articles with their own PDF/license badges,
    # none of which belong to the requested work.
    if (resolved_url and "journals.lww.com" in resolved_url.lower()
            and "/pages/default.aspx" in resolved_url.lower()
            and not _has(lp_content, "ej-article-view")
            and not _has(lp_content, "wkhealth_title")):
        response["pdf_url"] = None
        response["license"] = None

    # Inlibra issue pages and chapter PDF viewers expose parent issue/book PDFs in citation_pdf_url.
    if _has(lp_content, "inlibra.com") and inlibra_pdf_mismatch(response.get("pdf_url"), resolved_url, soup):
        response["pdf_url"] = None

    # Thieme issue/e-book TOC pages (no #abstract and no citation_pdf_url) list per-chapter/per-article PDFs inside
    # div.articleDetails, none of which is the whole-issue or whole-book PDF.
    if (response.get("pdf_url")
            and _has(lp_content, "articleDetails")
            and (_has(lp_content, "thieme-connect") or _has(lp_content, "Thieme E-Books"))
            and soup.find(id="abstract") is None
            and soup.find("meta", attrs={"name": "citation_pdf_url"}) is None
            and soup.find("div", class_="articleDetails") is not None):
        response["pdf_url"] = None

    # A link to an image, archive, data or media file is never the PDF, whichever reader found it (#2239 round 6:
    # Zenodo figure records offered their .jpg download, InvenioRDM records a zip of every file).
    # (the PDF finder already skips such links; this guards the other paths: doc links, BHL views)
    if is_not_pdf_file(response.get("pdf_url")):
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
    if not response.get("funding_statement") and note and (
        notes.get("funding_labelled") or _letters_key(note[:80]) not in _letters_key(acknowledgments)
    ):
        response["funding_statement"] = note
    if (not response.get("references") or back_matter.get("references_override")) and back_matter.get("references"):
        response["references"] = back_matter["references"]
        response["references_complete"] = back_matter["references_complete"]
        if back_matter.get("references_structured"):
            response["references_structured"] = True

    if _is_parent_page_for_frontiers_supp(soup, given_url, resolved_url):
        response.update(authors=[], abstract=None, license=None, version=None,
                        acknowledgments=None, funding_statement=None, references=None, references_complete=False)
        urls = [u for u in urls if u.get("content_type") != "pdf"]
        biblio = None
    elif _is_parent_page_for_peerj_component(soup, given_url, resolved_url):
        response.update(authors=[], abstract=None, acknowledgments=None, funding_statement=None,
                        references=None, references_complete=False)
        urls = [u for u in urls if u.get("content_type") != "pdf"]

    references, references_complete = _references(response)

    # reorder the response
    ordered_response = {
        "authors": response.get("authors", []),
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

    return ordered_response

def find_pdf_link(lp_content, namespace, resolved_url):
    soup = BeautifulSoup(lp_content, parser='lxml', features='lxml')
    if namespace == "doi":
        fulltext_location = parse_publisher_fulltext_location(soup, resolved_url)
    elif namespace == "pmh":
        fulltext_location = parse_repo_fulltext_location(soup, resolved_url)
    else:
        fulltext_location = None
    return fulltext_location.get("pdf_url") if fulltext_location else None
