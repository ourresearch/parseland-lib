import copy
import re

from bs4 import BeautifulSoup, NavigableString, Tag

from parseland_lib.abstract_language import is_english
from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser, frontmatter_abstract
from parseland_lib.publisher.parsers.utils import _letters_key, cross_ref_footnotes, is_h_tag


# EM-Consulte, Elsevier Masson's French platform (oxjob #2339). Its article pages carry Elsevier meta values (an
# "Elsevier Masson" author tag, the Elsevier TDM policy), so this parser claims them, but none of the ScienceDirect
# readers below finds their byline. The byline is div#article_auteurs: "Name <sup><a href=#AFF0005>a</a></sup>
# <a href=#COR0005>*</a> : <span>role</span>, Name ...", then each affiliation as <a name=AFF0005></a><div><sup>a</sup>
# text</div>, then the note <a name=COR0005></a><div>... Auteur correspondant.</div>.
_EMC_NOTE_IS_CORRESPONDING = re.compile(r"correspond", re.I)


def _emc_squash(text):
    return " ".join((text or "").replace("\xa0", " ").split())


def _emc_div_after(anchor):
    """The <div> an <a name=...> anchor stands before (an affiliation or a note), else None."""
    div = anchor.find_next_sibling()
    return div if isinstance(div, Tag) and div.name == "div" else None


def _emc_affiliation(div):
    """An affiliation's text without its leading <sup> label ("a", or empty); a later <sup> is text ("1<sup>er</sup>
    étage")."""
    parts, leading = [], True
    for child in div.children:
        if leading and isinstance(child, Tag) and child.name == "sup":
            leading = False
            continue
        text = child.get_text() if isinstance(child, Tag) else str(child)
        leading = leading and not text.strip()
        parts.append(text)
    return _emc_squash("".join(parts))


def emc_read_byline(byline):
    """Authors from div#article_auteurs: [{"name", "affiliations": [str], "is_corresponding"}]."""
    names_block = byline.select_one("div.textenormalSmallLeft > b > div.textenormalSmallLeft > b") or \
        byline.select_one("div > b")
    if names_block is None:
        return []
    affiliations = {}  # AFF anchor name -> text, in page order
    for anchor in names_block.find_all("a", attrs={"name": re.compile(r"^AFF")}):
        if (div := _emc_div_after(anchor)) is not None and (text := _emc_affiliation(div)):
            affiliations[anchor["name"]] = text
    corresponding_notes = {anchor["name"] for anchor in byline.find_all("a", attrs={"name": re.compile(r"^COR")})
                           if (div := _emc_div_after(anchor)) is not None
                           and _EMC_NOTE_IS_CORRESPONDING.search(div.get_text())}

    entries = []  # per author: name parts, AFF links, COR links, mail icon
    current = None
    in_role = False  # after "Name :" comes the role label, up to the next comma

    def marks():
        # a mark after a comma but before the next name (", <sup>b</sup>") is the previous author's
        return current if current is not None and current["name"] else (entries[-1] if entries else None)

    for child in names_block.children:
        if isinstance(child, Tag):
            if child.name in ("br", "div") or (child.name == "a" and child.get("name")):
                break
            if child.name == "span":
                continue  # the role label
            if child.name == "sup":
                if (owner := marks()) is not None:
                    owner["affs"] += [a["href"][1:] for a in child.find_all("a", href=re.compile(r"^#AFF"))]
                continue
            if child.name == "a":
                href = child.get("href") or ""
                if (owner := marks()) is not None:
                    if href.startswith("#COR"):
                        owner["cor"].append(href[1:])
                    elif href.startswith("mailto:"):
                        owner["mail"] = True
                continue
            text = child.get_text()
        elif isinstance(child, NavigableString):
            text = str(child)
        else:
            continue
        for i, piece in enumerate(text.split(",")):
            if i > 0:
                if current is not None and current["name"]:
                    entries.append(current)
                current, in_role = None, False
            if in_role:
                continue
            if ":" in piece:
                piece, in_role = piece.split(":", 1)[0], True
            if _emc_squash(piece):
                if current is None:
                    current = {"name": "", "affs": [], "cor": [], "mail": False}
                current["name"] = _emc_squash(current["name"] + " " + piece)
    if current is not None and current["name"]:
        entries.append(current)

    linked = any(e["affs"] for e in entries)
    starred = any(set(e["cor"]) & corresponding_notes for e in entries)
    mailed = [e for e in entries if e["mail"]]
    authors = []
    for e in entries:
        if linked:
            affs = [affiliations[a] for a in dict.fromkeys(e["affs"]) if a in affiliations]
        else:  # no linking labels: the page lists the affiliations for the whole byline
            affs = list(affiliations.values())
        if starred:
            corresponding = bool(set(e["cor"]) & corresponding_notes)
        else:  # no explained star: a mail icon on one author only is that author's mark
            corresponding = len(mailed) == 1 and e is mailed[0]
        authors.append({"name": e["name"], "affiliations": affs, "is_corresponding": corresponding})
    return authors


def emc_abstract(pane):
    """The abstract pane's versions are its <span class="textenormal"> children, French first, then the English
    one under the English title; give the English one (label-v1), else the first."""
    versions = []
    for span in pane.find_all("span", class_="textenormal", recursive=False):
        paragraphs = [_emc_squash(p.get_text(" ")) for p in span.find_all("p")] or [_emc_squash(span.get_text(" "))]
        if text := "\n".join(p for p in paragraphs if p):
            versions.append(text)
    return next((v for v in versions if is_english(v)), versions[0] if versions else None)


# oxjob #1052 step 7 (ZD 8297): citation markers on Elsevier's journal portals (thelancet.com, cell.com and the other
# els-jbs sites). Older template: <div class="dropBlock reference-citations"><sup><a href="#bib1"
# class="reference-citations__ctrl">1</a></sup><div class="dropBlock__holder">(the whole reference, hidden)</div></div>;
# newer: <a href="#bib1" role="doc-biblioref"><sup>1</sup></a>. The page's og:description (the abstract of a Comment or
# Correspondence, which has no Summary) is its first paragraph with each marker flattened into the text ("gridlock.1
# Confidence", "colleagues2 did"). Only a superscript LINKED to a bibliography entry is a marker: an unlinked one is
# text (10<sup>5</sup> cells, m<sup>2</sup>, Ca<sup>2+</sup>), and so is a number the page itself prints inline.
_CITATION_HREF = r"(?i)^#(?:bib|bbib|cebib|ref|b)\d"
_CITATION_LABEL = r"^[\d\s,\u2013\u2014-]+$"
_MARK_OPEN, _MARK_CLOSE = "\ue000", "\ue001"
_MARKED = "\ue000[^\ue001]*\ue001"
_ADJACENT_MARKERS = "\ue001(\\s*[,\u2013\u2014-]?\\s*)\ue000"
# what a flattened marker looks like in meta text: a letter or its closing punctuation, a citation number, then a space
_GLUED_MARKER = r"[^\W\d_][.,;:)\]'\u2019\"\u201d]?\d{1,3}(?:[,\u2013-]\d{1,3})*(?=\s|$)"


def _is_citation_link(a):
    return (re.match(_CITATION_HREF, a.get("href") or "") is not None
            or a.get("role") == "doc-biblioref"
            or "reference-citations__ctrl" in (a.get("class") or []))


def _citation_marker_units(root):
    """root's citation markers: a <sup> whose links all point at bibliography entries, or a bibliography link wrapping a
    <sup>; the label is numbers only ("1", "1,2", "3-5")."""
    units = []
    for sup in root.find_all("sup"):
        if not re.match(_CITATION_LABEL, sup.get_text()):
            continue
        parent = sup.parent
        if (isinstance(parent, Tag) and parent.name == "a" and _is_citation_link(parent)
                and re.match(_CITATION_LABEL, parent.get_text())):
            units.append(parent)
        elif (links := sup.find_all("a")) and all(_is_citation_link(a) for a in links):
            units.append(sup)
    return units


def _marked_text(tag):
    """tag's text (the strings tag.get_text() joins) with each citation marker wrapped in _MARK_OPEN/_MARK_CLOSE, the
    hidden reference pop-ups (div.dropBlock__holder) left out, and markers with only a separator between them ("1, 2")
    merged into one. Reads the page without changing it (copying a tag can fail in bs4 on these pages)."""
    skip, opens = set(), {}
    for holder in tag.select("div.dropBlock__holder"):
        skip.update(id(s) for s in holder._all_strings())
    for unit in _citation_marker_units(tag):
        strings = list(unit._all_strings())
        if strings and id(strings[0]) not in skip:  # not one inside a pop-up or another marker
            skip.update(id(s) for s in strings)
            opens[id(strings[0])] = _MARK_OPEN + "".join(strings) + _MARK_CLOSE
    parts = []
    for string in tag._all_strings():
        if id(string) in opens:
            parts.append(opens[id(string)])
        elif id(string) not in skip:
            parts.append(string)
    return re.sub(_ADJACENT_MARKERS, r"\1", "".join(parts))


def citation_free_text(tag):
    """tag's text without its citation markers and reference pop-ups (``tag.text`` keeps both)."""
    return re.sub(_MARKED, "", _marked_text(tag))


_FLAT_CITATION_CHARS = "0123456789,\u2013\u2014-"


def _paragraph_tokens(paragraph):
    """paragraph's visible text without whitespace, one token per character, None for each citation marker."""
    tokens = []
    for piece in re.split(f"({_MARKED})", _marked_text(paragraph)):
        if piece.startswith(_MARK_OPEN):
            tokens.append(None)
        else:
            tokens.extend(ch for ch in piece if not ch.isspace())
    return tokens


def _first_number(text):
    found = re.search(r"\d+", text)
    return found.group(0) if found else None


def _flattened_spans(meta, tokens, labels, start):
    """Where meta (no whitespace) reads as the paragraph from tokens[start] on, the spans of meta its citation markers
    were flattened into ("1\u20133" in the meta for markers "1", "2", "3"); None when it does not read so. labels: each
    marker's text, in order of the Nones in tokens."""
    spans, i, j = [], 0, start
    marker = sum(1 for t in tokens[:start] if t is None)
    while i < len(meta):
        if j >= len(tokens):
            return None
        if tokens[j] is not None:
            if meta[i] != tokens[j]:
                return None
            i, j = i + 1, j + 1
            continue
        # a marker: the meta holds its flattened numbers here, or nothing. Take the longest run that lets the
        # paragraph's next characters (up to the next marker, at most 8) follow it.
        end = i
        while end < len(meta) and meta[end] in _FLAT_CITATION_CHARS:
            end += 1
        after = []
        for t in tokens[j + 1:]:
            if t is None or len(after) == 8:
                break
            after.append(t)
        after = "".join(after)
        for k in range(end, i - 1, -1):
            rest = meta[k:k + len(after)]
            if after.startswith(rest) and (k == i or _first_number(meta[i:k]) == _first_number(labels[marker])):
                break
        else:
            return None
        if k > i:
            spans.append((i, k))
        i, j, marker = k, j + 1, marker + 1
    return spans


def without_flattened_citations(text, soup):
    """text (a meta abstract) without the citation numbers flattened into it, when text is a stretch of one of the
    page's paragraphs and those numbers are that paragraph's linked citation markers. Otherwise text unchanged.
    Whitespace is not compared: the older template breaks the line before each marker ("children.\n <div
    class="dropBlock ..."><sup>1</sup>"), and a run of markers ("1", "2", "3") may read "1\u20133" in the meta."""
    if not text or not re.search(_GLUED_MARKER, text):
        return text
    want = re.sub(r"\s+", " ", text).strip()
    tail = ""
    for ellipsis in ("...", "\u2026"):
        if want.endswith(ellipsis):
            want, tail = want[:-len(ellipsis)].rstrip(), ellipsis
            break
    visible = [i for i, ch in enumerate(want) if not ch.isspace()]
    meta = "".join(want[i] for i in visible)
    if not meta:
        return text
    for paragraph in soup.select("div.section-paragraph, div[role=paragraph]"):
        marked = _marked_text(paragraph)
        if _MARK_OPEN not in marked:
            continue
        tokens = _paragraph_tokens(paragraph)
        labels = [m[1:-1] for m in re.findall(_MARKED, marked)]
        for start, token in enumerate(tokens):
            if token != meta[0]:
                continue
            spans = _flattened_spans(meta, tokens, labels, start)
            if spans is None:
                continue
            if not spans:
                return text
            drop = {visible[k] for a, b in spans for k in range(a, b)}
            kept = "".join(ch for i, ch in enumerate(want) if i not in drop)
            return re.sub(r"\s+", " ", kept).strip() + tail
    return text


class ElsevierBV(PublisherParser):
    parser_name = "Elsevier BV"

    def is_publisher_specific_parser(self):
        # OneTrust is used by several publishers, so it cannot identify
        # Elsevier by itself. Require an explicit ScienceDirect/Elsevier signal
        # from canonical/og/meta content.
        if self.domain_in_canonical_link("papers.ssrn.com"):
            return False
        return self._has_elsevier_signal()

    @staticmethod
    def _is_elsevier_value(value):
        value = (value or "").lower()
        return any(
            token in value
            for token in (
                "sciencedirect",
                "elsevier",
                "cell.com",
                "thelancet.com",
            )
        )

    @staticmethod
    def _is_reference_tag(tag):
        """A tag describing a work the page cites, not the page: citation_reference, dc.relation, dcterms.references."""
        name = (tag.get("name") or tag.get("property") or "").lower()
        return "reference" in name or name.startswith(("dc.relation", "dcterms.relation"))

    def _has_elsevier_signal(self):
        if self.domain_in_canonical_link("sciencedirect.com"):
            return True
        if self.domain_in_meta_og_url("sciencedirect.com"):
            return True

        for selector in (
            'meta[name="citation_publisher"]',
            'meta[name="dc.publisher"]',
            'meta[property="og:site_name"]',
            'meta[name="og:site_name"]',
            'meta[property="og:url"]',
            'meta[name="og:url"]',
            'link[rel="canonical"]',
        ):
            for tag in self.soup.select(selector):
                if self._is_elsevier_value(tag.get("content") or tag.get("href")):
                    return True

        # Some Elsevier Health / EM-Consulte migrated pages expose no canonical
        # or publisher meta, but do carry Elsevier-specific app metadata. Only
        # on such pages, and never from a reference tag: a Springer, ACS or IOP
        # page citing an Elsevier work went to this parser (oxjob #2352).
        if self.soup.find("link", rel="canonical") or self.soup.find("meta", property="og:url"):
            return False
        for tag in self.soup.find_all("meta"):
            if not self._is_reference_tag(tag) and self._is_elsevier_value(tag.get("content")):
                return True

        return False

    def _em_consulte_byline(self):
        """div#article_auteurs on an EM-Consulte page, else None (oxjob #2339). Every parser's authors_found() runs on
        every DOI page (#2239: under 0.5 ms a page it does not claim), so the cheap test comes first: og:site_name in
        <head>, reached through direct children; nothing walks the whole tree until it says EM-Consulte."""
        if "_emc_byline" not in self.__dict__:
            self._emc_byline = None
            html = self.soup.find("html", recursive=False)
            head = (html or self.soup).find("head", recursive=False)
            site = head.find("meta", attrs={"property": "og:site_name"}) if head is not None else None
            if site is not None and _emc_squash(site.get("content")).lower() == "em-consulte":
                self._emc_byline = self.soup.find("div", id="article_auteurs")
        return self._emc_byline

    def _em_consulte_authors(self):
        if "_emc_authors" not in self.__dict__:
            byline = self._em_consulte_byline()
            self._emc_authors = emc_read_byline(byline) if byline is not None else []
        return self._emc_authors

    def authors_found(self):
        if self._em_consulte_authors():
            return True
        # Legacy ScienceDirect template uses <li class="author">.
        # Modern React-based ScienceDirect (post-2019 redesign) uses
        # <div class="author-group">. Older / supplement / legacy pages
        # (pre-2000s reprints, conference abstracts, journal supplements)
        # have neither but DO carry the Highwire/Google Scholar
        # <meta name="citation_author"> tags — fall back to those so the
        # dispatcher routes the page through ElsevierBV instead of the
        # generic fallback (which loses Elsevier-specific abstract /
        # affiliation handling). Match any of the four signals.
        return bool(
            self.soup.findAll("li", class_="author")
            or self.soup.find("div", class_="author-group")
            or self.soup.find("meta", attrs={"name": "citation_author"})
            or self.soup.find("a", class_="author-name")
        )

    def _parse_modern_author_group(self):
        """Extract authors from the modern <div class="author-group"> layout.

        Markup shape (modern ScienceDirect, post-2019 React template):

            <div class="author-group" id="author-group">
              <button data-xocs-content-type="author">    (or <a class="anchor">)
                <span class="given-name">First</span>
                <span class="text surname">Last</span>
                <span class="author-ref"><sup>a</sup></span>
                <svg class="icon icon-person ..." title="Correspondence author icon">
                <svg class="icon icon-envelope ..." title="Author email ...">
              </button>
              ...
            </div>

        Affiliations live in <dl class="affiliation"> blocks elsewhere on the
        page; the <sup> letter in author-ref maps to the matching <sup> in
        <dl><dt><sup>a</sup></dt><dd>institution</dd></dl>.
        """
        results = []
        # Some ScienceDirect pages (older Phys Lett B reprints, book chapters
        # from the Reference Module series, etc.) wrap EACH author in a
        # separate <div class="author-group"> sibling rather than collecting
        # them all in a single container. find() returned only the first
        # author in those cases — collect them all.
        author_groups = self.soup.find_all("div", class_="author-group")
        if not author_groups:
            return results

        # Affiliations live in <dl class="affiliation"> blocks. Two layouts:
        #   (1) Labeled: <dt>a</dt><dd>institution</dd>. Authors point at the
        #       letter via <span class="author-ref"><sup>a</sup></span>.
        #   (2) Unlabeled: <dt></dt><dd>institution</dd>. There's typically one
        #       affiliation shared by every author (e.g. clpl.2024.100067).
        aff_map = {}             # letter -> text (labeled case)
        unlabeled_affs = []      # texts that apply to all authors (unlabeled)
        for dl in self.soup.find_all("dl", class_="affiliation"):
            dt = dl.find("dt")
            dd = dl.find("dd")
            if not dd:
                continue
            text = dd.get_text(" ", strip=True)
            label = dt.get_text(strip=True) if dt else ""
            if label:
                aff_map[label] = text
            else:
                unlabeled_affs.append(text)

        # Most author blocks contain a span.surname. Collaboration/group
        # authors can be text-only (e.g. "TASSO Collaboration" or "Groupe de
        # travail") inside the same author group and still have
        # data-xocs-content-type="author". Collect both shapes, but ignore
        # icon-only sibling buttons by requiring a parseable author name.
        seen = set()
        author_tags = []
        for ag in author_groups:
            for t in ag.find_all(["button", "a"]):
                if id(t) in seen:
                    continue
                if self._modern_author_tag_name(t):
                    seen.add(id(t))
                    author_tags.append(t)

        sibling_corresponding_tag_ids = self._modern_sibling_corresponding_tag_ids(
            author_groups
        )

        for tag in author_tags:
            name = self._modern_author_tag_name(tag)
            if not name:
                continue

            # Corresponding-author detection: the "Correspondence author icon"
            # is an SVG with class containing "icon-person" (in this template,
            # the person icon means corresponding, not just "author"). The
            # envelope icon also appears for corresponding-only on most pages.
            is_corresponding = False
            if id(tag) in sibling_corresponding_tag_ids:
                is_corresponding = True
            elif self._has_corresponding_author_icon(tag):
                is_corresponding = True

            # Affiliation letter refs (e.g. <sup>a</sup>, <sup>b</sup>). When
            # the page has labeled <dl> blocks, each author cross-references
            # one or more letters. When labels are absent (single shared
            # affiliation case), the author has no author-ref spans — fall
            # back to all unlabeled affiliations.
            affiliations = []
            for ref in tag.find_all("span", class_="author-ref"):
                letter = ref.get_text(strip=True)
                if letter and letter in aff_map and aff_map[letter] not in affiliations:
                    affiliations.append(aff_map[letter])
            if not affiliations and unlabeled_affs:
                for u in unlabeled_affs:
                    if u not in affiliations:
                        affiliations.append(u)

            results.append(
                AuthorAffiliations(
                    name=name,
                    affiliations=affiliations,
                    is_corresponding=is_corresponding,
                )
            )

        # JSON enrichment from window.__PRELOADED_STATE__. ScienceDirect
        # embeds the full structured author + affiliation + correspondence
        # data as JSON in a <script> tag. We use it as a fallback when the
        # DOM signal is missing — corresponding flags and affiliations both
        # frequently live only in the JSON on older or simpler page layouts.
        json_data = self._authors_data_from_preloaded_state()
        if json_data:
            by_surname = json_data.get("by_surname", {})
            # A surname two authors share is not a key for the flag: by_surname holds the last of them, so
            # "Sangyup Lee" took "Dongwook Lee"'s mark (10.1016/j.cej.2025.160537). Those authors match on their
            # full name only, as in _author_json_corresponding_map (#2246, #2239).
            shared_surnames = json_data.get("shared_surnames", ())
            corresponding_names = json_data.get("corresponding_names", ())
            unlinked = [r for r in results if not r.affiliations]  # before the fill below (#2239)
            for r in results:
                surname_tail = (r.name or "").rstrip().rsplit(" ", 1)[-1]
                info = by_surname.get(surname_tail)
                if not info:
                    continue
                if surname_tail in shared_surnames:
                    flagged = " ".join((r.name or "").split()).lower() in corresponding_names
                else:
                    flagged = info.get("is_corresponding")
                if flagged and not r.is_corresponding:
                    r.is_corresponding = True
                if not r.affiliations and info.get("affiliations"):
                    r.affiliations = list(info["affiliations"])
            self._link_affiliations_from_page_state(results, unlinked, json_data.get("state"))

        # citation_author_email meta enrichment. On many modern ScienceDirect
        # pages the icon-person SVG marker is shown next to only ONE
        # corresponding author even when gold flags multiple — but the page's
        # <meta name="citation_author_email"> tags always sit adjacent to
        # every CA's citation_author meta. Use those as an additive signal
        # (only ever turns CA on, never off) so we don't regress the icon
        # path.
        email_ca_map = self._citation_author_email_map()
        if email_ca_map:
            for r in results:
                if r.is_corresponding or not r.name:
                    continue
                surname = r.name.rsplit(" ", 1)[-1]
                if email_ca_map.get(r.name) or email_ca_map.get(surname):
                    r.is_corresponding = True

        self._enrich_corresponding_from_author_json(results)

        return results

    @staticmethod
    def _modern_author_tag_name(tag) -> str:
        surname_el = tag.find("span", class_="surname")
        if surname_el:
            given_el = tag.find("span", class_="given-name")
            name_parts = []
            if given_el:
                name_parts.append(given_el.get_text(strip=True))
            name_parts.append(surname_el.get_text(strip=True))
            return " ".join(p for p in name_parts if p).strip()

        # Collaboration/group authors have no given-name/surname spans, but
        # the visible text still lives in the author link/button. Work on a
        # copy so removing refs/icons does not mutate the source soup used by
        # affiliation and corresponding-author logic.
        clone = BeautifulSoup(str(tag), "lxml")
        root = clone.find(["button", "a"]) or clone
        for noisy in root.select(".sr-only, .author-ref, sup, svg"):
            noisy.decompose()
        text = root.get_text(" ", strip=True)
        text = re.sub(r"\s+", " ", text).strip(" ,")
        if not text:
            return ""
        if text.lower() in {
            "author links open overlay panel",
            "person",
            "envelope",
            "person envelope",
        }:
            return ""
        return text

    def _modern_sibling_corresponding_tag_ids(self, author_groups):
        """Map modern Elsevier icon-only sibling buttons to the preceding author.

        ScienceDirect often renders the author name as one ``button``/``a`` and
        puts the explicit "Correspondence author icon" in a separate icon-only
        sibling immediately after that name. The existing in-tag SVG check
        misses those. Keep this conservative: only explicit correspondence
        person icons count, and the signal attaches only to the closest
        preceding author before the next surname-bearing author tag.
        """
        corresponding_ids = set()
        for ag in author_groups:
            previous_author_tag = None
            for child in ag.children:
                if not isinstance(child, Tag):
                    continue
                if child.find("span", class_="surname"):
                    previous_author_tag = child
                    continue
                if previous_author_tag is not None and self._has_corresponding_author_icon(child):
                    corresponding_ids.add(id(previous_author_tag))
        return corresponding_ids

    @staticmethod
    def _has_corresponding_author_icon(tag) -> bool:
        for svg in tag.find_all("svg"):
            cls = svg.get("class", []) or []
            title = (svg.get("title") or "") + " " + (svg.get("aria-label") or "")
            if any("icon-person" in c for c in cls):
                return True
            if "correspond" in title.lower():
                return True
        return False

    def _authors_data_from_preloaded_state(self):
        """Pull structured author data from window.__PRELOADED_STATE__.

        Returns ``{"by_surname": {surname: {"is_corresponding": bool,
        "affiliations": list[str]}}}`` or None if the JSON blob is missing
        or shaped unexpectedly. Defensive — never raises.

        ScienceDirect's application/json and __PRELOADED_STATE__ shapes both
        expose this relevant slice:

            authors:
              content: [{$$: [{#name: "author", $$: [
                {#name: "given-name", _: "..."},
                {#name: "surname", _: "..."},
                {#name: "cross-ref", $: {refid: "aff1"}},
                {#name: "cross-ref", $: {refid: "cor1"}},
              ]}]}]
              affiliations: {aff1: {$$: [{#name: "textfn", _: "..."}]}, ...}
              correspondences: {cor1: {...}, ...}
        """
        try:
            import json
            import re
            data = None

            # Keep the legacy ScienceDirect preloaded-state blob as the only
            # structured author-affiliation source for now. A broad
            # script[type=application/json] fallback improved one focused
            # slice, but regressed the full 10K current-Goldie gate because
            # those payloads can carry mismatched affiliation/correspondence
            # refs. Re-enable only behind DOI-grounded evidence.
            for script in self.soup.find_all("script"):
                text = script.string or script.text or ""
                if "__PRELOADED_STATE__" not in text:
                    continue
                m = re.search(r"__PRELOADED_STATE__\s*=\s*(\{.*?\})\s*;?\s*$", text, re.DOTALL)
                if not m:
                    continue
                data = json.loads(m.group(1))
                break
            if not isinstance(data, dict):
                return None

            authors_node = data.get("authors") or {}
            content = authors_node.get("content")
            if not isinstance(content, list):
                return None

            # Build affiliation refid -> text map first
            aff_lookup = {}
            for refid, blob in (authors_node.get("affiliations") or {}).items():
                if not isinstance(blob, dict):
                    continue
                # textfn child has the human-readable text
                textfn = None
                for child in blob.get("$$") or []:
                    if isinstance(child, dict) and child.get("#name") == "textfn":
                        textfn = (child.get("_") or "").strip()
                        break
                if textfn:
                    aff_lookup[refid] = textfn

            by_surname = {}
            surname_counts = {}
            corresponding_names = set()  # "given surname", lower case, of the authors with a cor* cross-ref
            for author_group in content:
                if not isinstance(author_group, dict):
                    continue
                for entry in author_group.get("$$") or []:
                    if not isinstance(entry, dict) or entry.get("#name") != "author":
                        continue
                    surname = None
                    given = ""
                    is_corresp = False
                    refids = []
                    for child in entry.get("$$") or []:
                        if not isinstance(child, dict):
                            continue
                        name = child.get("#name")
                        if name == "surname":
                            surname = (child.get("_") or "").strip()
                        elif name == "given-name":
                            given = (child.get("_") or "").strip()
                        elif name == "cross-ref":
                            refid = (child.get("$") or {}).get("refid", "")
                            # Some pages (e.g. 0021-9673(93)80418-8) emit
                            # refid="COR1" in uppercase. Match case-insensitively.
                            if refid.lower().startswith("cor"):
                                is_corresp = True
                            else:
                                refids.append(refid)
                    if not surname:
                        continue
                    affs = []
                    for rid in refids:
                        if rid in aff_lookup and aff_lookup[rid] not in affs:
                            affs.append(aff_lookup[rid])
                    # Single-shared-affiliation fallback: if the author has no
                    # explicit refs and there's exactly one affiliation in the
                    # JSON, attribute it to every author (mirrors how the page
                    # actually renders these single-aff layouts).
                    if not affs and len(aff_lookup) == 1:
                        affs = list(aff_lookup.values())
                    by_surname[surname] = {
                        "is_corresponding": is_corresp,
                        "affiliations": affs,
                    }
                    surname_counts[surname] = surname_counts.get(surname, 0) + 1
                    if is_corresp:
                        corresponding_names.add(" ".join(f"{given} {surname}".split()).lower())
            return {"by_surname": by_surname,
                    "shared_surnames": {s for s, n in surname_counts.items() if n > 1},
                    "corresponding_names": corresponding_names,
                    "state": data}
        except Exception:
            return None

    def _link_affiliations_from_page_state(self, results, unlinked, state):
        """Who has which affiliation, for the authors the byline markup linked to none: as the page state links them,
        read by the ScienceDirect parser's reader and matched on the full name (#2239).

        The fill before this one matches the state's authors on the last word of the name, keys them by surname,
        reads plain affiliation text only and looks across author groups. So "Rodrigo M. de Carvalho" (surname
        "de Carvalho") matched nobody and got nothing; of two authors named Ahmed the first got the second's
        affiliation; and when an affiliation's text was nested (CO<inf>2</inf>) the one affiliation left went to
        authors the page links elsewhere: 14 of the 175 ScienceDirect pages with affiliations in #2239's dev
        sample lost or swapped one this way. The ScienceDirect parser's reader of the same state has none of these
        faults, so for every author it names in full its answer replaces that fill's.

        Only on a page where this parser has found an affiliation already. Where it has found none, the page is
        returned from the ScienceDirect parser as before (the first publisher parser with affiliations wins the
        page: authors, abstract and corresponding marks together), and filling here would move the whole page to
        this parser. For the same reason the change is never applied when it would leave no affiliation at all.
        An author the state doesn't name in full (it lists the first authors only on long bylines), or names
        twice, stays as the earlier fill left it.
        """
        if not unlinked or not isinstance(state, dict) or not any(r.affiliations for r in results):
            return
        # Imported here, not at module level: see _json_author_entry_has_cor_ref.
        from parseland_lib.publisher.parsers.sciencedirect import ScienceDirect
        try:
            state_authors = ScienceDirect.page_state_authors(state)
        except Exception:
            return
        by_name = {}
        for author in state_authors:
            by_name.setdefault(_letters_key(author["name"]), []).append(author)
        linked = {}
        for r in unlinked:
            named = by_name.get(_letters_key(r.name), [])
            if r.name and len(named) == 1:
                linked[id(r)] = list(named[0]["affiliations"])
        if not any(linked.get(id(r), r.affiliations) for r in results):
            return
        for r in unlinked:
            if id(r) in linked:
                r.affiliations = linked[id(r)]

    def parse_abstract(self, citation_free=True):
        # oxjob #1052: citation_free=False reads paragraphs as tag.text (markers' numbers and hidden references kept), so
        # parse() can test the body for noise exactly as before the markers were dropped.
        paragraph_text = citation_free_text if citation_free else (lambda tag: tag.text)

        if abs_header := self.soup.find(lambda tag: is_h_tag(tag) and tag.text.lower().strip() == 'abstract'):
            paras = []
            for sib in abs_header.next_siblings:
                if getattr(sib, 'name', None) is None:
                    continue
                if is_h_tag(sib):
                    break
                if sib.name == 'div' and 'section-paragraph' in (sib.get('class') or []):
                    txt = paragraph_text(sib).strip()
                    if txt:
                        paras.append(txt)
            if paras:
                return '\n'.join(paras)
        if abs_tag := self.soup.select_one('h2[data-left-hand-nav="Summary"] + div.section-paragraph'):
            return paragraph_text(abs_tag)

        abs_text = ''
        for i, tag in enumerate(self.soup.select('div[class*=article__sections] div.section-paragraph')):
            if tag.figure:
                tag.figure.decompose()
            if i != 0:
                abs_text += '\n'
            prev_sibling = tag.find_previous_sibling()
            if prev_sibling and is_h_tag(prev_sibling) and 'introduction' in prev_sibling.text.lower():
                break
            abs_text += paragraph_text(tag)
            if prev_sibling and is_h_tag(prev_sibling) and any([word in prev_sibling.text.lower() for word in {'funding', 'conclusion'}]):
                break
            # if prev_sibling and is_h_tag(prev_sibling) and 'funding' in prev_sibling.text.lower():
            #     break
            # abs_text += tag.text
            # if prev_sibling and is_h_tag(prev_sibling) and 'conclusion' in prev_sibling.text.lower():
            #     break

        if abs_text:
            return abs_text

        # Modern ScienceDirect template fallback: the abstract lives in
        # <div class="abstract author">. Pages also often emit sibling
        # blocks the gold abstract is NOT — Highlights and Graphical
        # abstracts. The shape is:
        #
        #   <div class="abstracts">
        #     <div class="abstract author-highlights">
        #       <h2>Highlights</h2>
        #       <div class="abstract author"> bullets </div>  ← naive select_one wins here
        #     </div>
        #     <div class="abstract author"> <h2>Abstract</h2> body </div>  ← the one we want
        #     <div class="abstract graphical"> Graphical abstract... </div>
        #   </div>
        #
        # `select_one("div.abstract.author")` matches the FIRST occurrence
        # in document order, which is the nested div inside the highlights
        # wrapper — yielding the bullet list instead of the abstract body.
        # Filter to top-level `div.abstract.author` blocks (no
        # `author-highlights` or `graphical` ancestor) and prefer one whose
        # leading <h2> reads "Abstract" or "Summary".
        #
        # Older Elsevier pages (e.g. j.vetpar.2003) and modern ones
        # (e.g. j.buildenv.2024, j.yofte.2019) share this markup, so the
        # selector covers both. We strip a leading "Abstract" header word
        # that the publisher template prepends to the text node.
        candidates = []
        # Prefer walking the .abstracts container's direct-child layout
        # when present: that's where ScienceDirect lays out the disjoint
        # blocks (Highlights, Abstract, Graphical abstract). When the
        # container is absent (older pages), fall back to a global scan
        # with the same filters applied.
        abstracts_root = self.soup.select_one(".abstracts")
        if abstracts_root is not None:
            scope = abstracts_root.find_all(
                "div",
                class_=lambda c: c and "abstract" in c,
                recursive=True,
            )
        else:
            scope = self.soup.select("div.abstract.author")

        for div in scope:
            cls = set(div.get("class") or [])
            # The selector must require both "abstract" and "author" classes
            # (graphical / author-highlights are the rejects).
            if "abstract" not in cls or "author" not in cls:
                continue
            # Skip the highlights wrapper itself when scoping the whole
            # .abstracts container.
            if "author-highlights" in cls or "graphical" in cls:
                continue
            # Skip nested div inside the Highlights wrapper. The wrapper has
            # the `author-highlights` class; its nested abstract.author child
            # carries the bullets.
            bad_ancestor = div.find_parent(
                "div",
                class_=lambda c: c
                and any(token in c for token in ("author-highlights", "graphical")),
            )
            if bad_ancestor is not None:
                continue
            candidates.append(div)

        # Take the first surviving block. Don't preference English "Abstract"
        # h2 over other languages — bilingual pages (e.g.
        # 10.1016/s0294-1260(02)00149-8) emit the primary-language
        # block first (Résumé) and the translated block second; gold
        # captures the primary block. Skipping highlights/graphical and
        # taking the first match preserves that ordering.
        chosen = candidates[0] if candidates else None

        if chosen is not None:
            text = chosen.get_text(" ", strip=True)
            if text:
                # Strip the leading "Abstract" / "Summary" header word
                # that the template injects in front of the body text.
                for prefix in ("Abstract", "Summary"):
                    if text.startswith(prefix):
                        text = text[len(prefix):].lstrip()
                        break
                return text

        if frontmatter_text := frontmatter_abstract(self.soup):
            # Only when it beats the meta fallback parse() would use instead: on most society sites that is a
            # cut og:description, but on theclinics.com the frontmatter is a one-line key point and the meta
            # description is the full synopsis.
            meta_text = re.sub(r"\s+", " ", self.parse_abstract_meta_tags() or "").strip()
            if len(frontmatter_text) > len(meta_text):
                return frontmatter_text

        # Elsevier JBS meeting-abstract pages (e.g. Annals of Oncology /abstract) render the structured abstract as
        # top-level <section id="sec-1"> (Background/Objectives/Purpose, Methods, Results, Conclusions) with no
        # #abstracts wrapper, followed by Legal entity / Funding / Disclosure sections.
        og_url_meta = self.soup.find("meta", attrs={"property": "og:url"})
        if og_url_meta and (og_url_meta.get("content") or "").lower().rstrip("/").endswith("/abstract"):
            sec_tags = self.soup.select('section[id^="sec-"]')
            if sec_tags:
                _struct_ok = re.compile(
                    r"^(?:background|objectives?|aims?|purpose|introduction|methods?|materials?\s+and\s+methods?|"
                    r"patients?\s+and\s+methods?|results?|findings?|conclusions?|discussion|summary|clinical\s+trial)",
                    re.I,
                )
                _struct_stop = re.compile(
                    r"^(?:legal\s+entity|funding|disclosure|conflicts?\s+of\s+interest|acknowledge?ments?|references?)",
                    re.I,
                )
                sec_parts = []
                matched_headings = 0
                for sec in sec_tags:
                    h = sec.find(["h2", "h3", "h4"])
                    h_txt = " ".join(h.get_text(" ", strip=True).split()) if h else ""
                    if _struct_stop.match(h_txt):
                        break
                    if not _struct_ok.match(h_txt):
                        continue
                    matched_headings += 1
                    sec_copy = copy.copy(sec)
                    for tbl in sec_copy.select("table, figure, .table-wrap"):
                        tbl.decompose()
                    p_texts = [
                        " ".join(paragraph_text(p).split())
                        for p in sec_copy.find_all(["p", "div"], class_=lambda c: not c or "section-paragraph" in c or "paragraph" in c)
                        if p.name == "p" or (p.name == "div" and not p.find("p"))
                    ]
                    p_texts = [t for t in p_texts if t and t != h_txt]
                    if p_texts:
                        sec_parts.append(f"{h_txt}: " + " ".join(p_texts))
                if matched_headings >= 2 and sec_parts:
                    joined = "\n".join(sec_parts)
                    if 150 <= len(joined) <= 5000:
                        return joined

        return abs_text

    def parse_short_citation_abstract_meta(self):
        """Elsevier-only fallback for short Highwire citation abstracts.

        The generic meta fallback intentionally requires >200 characters to
        avoid accepting page descriptions. Some legacy ScienceDirect pages
        carry the true abstract only in ``citation_abstract`` and the value can
        be much shorter, sometimes with a small HTML fragment embedded in the
        meta content.
        """
        for meta_property_name in ("name", "property"):
            meta_tag = self.soup.find(
                "meta",
                {meta_property_name: re.compile("^citation_abstract$", re.I)},
            )
            if meta_tag is None:
                continue
            text = meta_tag.get("content", "").strip()
            if not text:
                continue
            if "<" in text and ">" in text:
                text = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
            text = re.sub(r"\s+", " ", text).strip()
            text = re.sub(r"^(abstract|summary)[:.]?\s*", "", text, flags=re.I).strip()
            if (
                len(text) >= 40
                and not text.endswith("...")
                and not text.endswith("…")
                and not text.startswith("http")
            ):
                return text
        return None

    def parse_description_abstract_meta(self):
        """Return a clean Elsevier description meta abstract candidate.

        Some ScienceDirect journal-portal pages expose the exact current-gold
        abstract in og:description / description, while the visible article
        section extractor continues into references, key messages, or related
        body text. Keep this narrower than the generic meta fallback: it is
        only used when the body extractor has already proven noisy.
        """
        for meta_tag_name in ("og:description", "dc.description", "description"):
            for meta_property_name in ("property", "name"):
                meta_tag = self.soup.find(
                    "meta",
                    {meta_property_name: re.compile(f"^{meta_tag_name}$", re.I)},
                )
                if meta_tag is None:
                    continue
                text = meta_tag.get("content", "").strip()
                if not text:
                    continue
                if "<" in text and ">" in text:
                    text = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
                text = re.sub(r"\s+", " ", text).strip()
                text = re.sub(r"^(abstract|summary)[:.]?\s*", "", text, flags=re.I).strip()
                if (
                    len(text) >= 200
                    and not text.endswith("...")
                    and not text.endswith("…")
                    and not text.lower().startswith("http")
                ):
                    return text
        return None

    @staticmethod
    def _compact_abstract_text(text):
        return re.sub(r"\s+", " ", text or "").strip()

    def prefer_description_meta_over_noisy_body(self, body_text, description_text):
        if not body_text or not description_text:
            return None

        body = self._compact_abstract_text(body_text)
        description = self._compact_abstract_text(description_text)
        if (
            len(description) < 200
            or len(body) < 1000
            or len(body) < len(description) * 5.0
        ):
            return None

        # Do not discard a clean structured meeting abstract (Objectives/Background, Methods, Results, Conclusions)
        # just because og:description only holds its first short section.
        if len(body) <= 3500:
            sec_heads = [
                h.get_text(" ", strip=True).lower()
                for h in self.soup.select("div[class*=article__sections] h2, div[class*=article__sections] h3")
            ]
            if sum(
                1 for h in sec_heads
                if re.match(r"^(?:background|objectives?|purpose|methods?|results?|conclusions?)$", h)
            ) >= 3:
                return None

        # The safe residual cluster has the description text duplicated near
        # the beginning of the article-section body, followed by unrelated
        # sections/references. Do not use generic SEO text that does not appear
        # in the parsed body.
        probe = description[: min(100, len(description))]
        if probe and probe in body[:2000]:
            return description
        return None

    def parse(self):
        if authors := self._em_consulte_authors():
            pane = self.soup.find("div", id="pane_resume")
            return {"authors": authors, "abstract": emc_abstract(pane) if pane is not None else None}
        author_results = []
        labelled = []  # per author: the card says "Correspondence" or carries the person icon
        author_soup = self.soup.findAll("li", class_="author")
        for author in author_soup:
            name_soup = author.find("a", class_="loa__item__name")
            if name_soup:
                name = name_soup.text
            else:
                continue
            is_corresponding = False
            if correspondence := author.find(
                "span", class_="article-header__info__group__label"):
                if correspondence.text.lower().strip() == 'correspondence':
                    is_corresponding = True
            if author.select_one('.icon-gizmo-person'):
                is_corresponding = True
            labelled.append(is_corresponding)
            if not is_corresponding and author.select_one('.article-header__info__email'):
                is_corresponding = True

            affiliations = []
            # method 1
            info_groups = author.findAll("div", class_="article-header__info__group")
            for group in info_groups:
                header = group.find("span", class_="article-header__info__group__label")
                for sup in group.find_all("sup"):
                    sup.unwrap()  # remove sup tags
                    group.smooth()  # join navigable strings
                if header.text == "Affiliations":
                    affiliation_soup = group.find(
                        "div", class_="article-header__info__group__body"
                    )

                    if affiliation_soup:
                        for aff in affiliation_soup.stripped_strings:
                            affiliations.append(aff.strip())

            # method 2
            affiliation_soup = author.find(
                "div", class_="article-header__info__group__body"
            )
            if affiliation_soup and not info_groups:
                for aff in affiliation_soup.stripped_strings:
                    affiliations.append(aff.strip())
            if not affiliations:
                affiliation_soup = author.select('div.affiliation')
                affiliations = [aff.text.strip() for aff in affiliation_soup]
            author_results.append(
                AuthorAffiliations(
                    name=name.strip(),
                    affiliations=affiliations,
                    is_corresponding=is_corresponding,
                )
            )

        # The portal's "Contact" link sits in the card of every author who gave an address. Where the page labels
        # its corresponding author, a link alone is not a mark (#2239: 10.1016/j.fsigen.2016.11.007 marked all six
        # authors for the one labelled "Correspondence").
        if any(labelled):
            for result, has_label in zip(author_results, labelled):
                result.is_corresponding = has_label

        # If the legacy <li class="author"> path found nothing, try the modern
        # <div class="author-group"> layout. This catches the React-based
        # ScienceDirect template that all 13 Elsevier gold rows use.
        if not author_results:
            author_results = self._parse_modern_author_group()

        # Final fallback for older / supplement / legacy pages where neither
        # <li class="author"> nor <div class="author-group"> exists but the
        # Highwire/Google Scholar <meta name="citation_author"> tags do.
        # Affiliations come from <meta name="citation_author_institution">
        # which immediately follow each author meta in document order.
        # is_corresponding is unknowable from meta tags alone (the spec
        # has no field for it); defaults to False.
        if not author_results:
            author_results = self._parse_citation_author_meta()
            # Cell Press / Elsevier journal portals (cell.com, ajconline.org,
            # ajo.com, americanjournalofsurgery.com, bjoms.com,
            # annalsthoracicsurgery.org, onlinejcf.com, ...) emit the author
            # names via <meta name="citation_author"> but omit
            # citation_author_institution. Per-author affiliations and the
            # corresponding-author flag live in the rendered DOM instead —
            # enrich the meta-based results from those nodes when shapes line
            # up. Skipped when the meta path already produced affiliations
            # (institution metas are authoritative when present).
            self._enrich_from_core_author_blocks(author_results)
            self._enrich_corresponding_from_author_json(author_results)

        citation_abstract = self.parse_short_citation_abstract_meta()
        abstract = citation_abstract
        if not abstract:
            body_abstract = self.parse_abstract()
            description_abstract = self.parse_description_abstract_meta()
            # oxjob #1052: the noise test reads the body as it did before citation markers were dropped from it
            noisy_body = self.parse_abstract(citation_free=False) if body_abstract and description_abstract else None
            abstract = (
                self.prefer_description_meta_over_noisy_body(
                    noisy_body,
                    description_abstract,
                )
                or body_abstract
                or self.parse_abstract_meta_tags()
            )
        # oxjob #1052 step 7 (ZD 8297): a meta abstract keeps the page's citation numbers glued to its words
        abstract = without_flattened_citations(abstract, self.soup)

        return {
            "authors": author_results,
            "abstract": abstract,
        }

    def _enrich_from_core_author_blocks(self, results):
        """Cell Press / Elsevier journal portal enrichment.

        Pages on hosts like cell.com, ajconline.org, ajo.com,
        americanjournalofsurgery.com, bjoms.com, annalsthoracicsurgery.org,
        and onlinejcf.com render under a shared portal template that emits:

            <div class="core-author-affiliations">
              Affiliations &lt;institution text&gt;
            </div>

        — one per author, in the same document order as the
        <meta name="citation_author"> tags. The same template wraps the
        corresponding author in <span class="corresponding-author">. None of
        this surfaces through <meta name="citation_author_institution">, so
        the meta-only fallback leaves affiliations empty on these pages.

        Mutates ``results`` in place. The affiliation step is skipped when the
        meta path already produced affiliations (institution metas remain
        authoritative) or when the count of core-author-affiliations blocks
        does not match the author count (defensive — never misalign). The
        corresponding-author step runs either way: portal pages that carry
        citation_author_institution metas still mark their corresponding author
        only with the span (oxjob #2288: 10.1016/j.ymthe.2025.08.054 and ~6 in
        60 portal pages that flagged no one).

        Never raises. Used by ``parse()`` only on the meta-fallback path.
        """
        if not results:
            return

        aff_blocks = self.soup.find_all(
            "div", class_=lambda c: c and "core-author-affiliations" in c
        )
        # Don't overwrite affiliations the meta path already populated.
        if (
            not any(r.affiliations for r in results)
            and aff_blocks
            and len(aff_blocks) == len(results)
        ):
            for r, block in zip(results, aff_blocks):
                text = block.get_text(" ", strip=True)
                # Template prepends a literal "Affiliations" header word in
                # front of the body text — strip it. Whitespace collapse via
                # get_text(" ", strip=True) means we don't need to handle
                # newlines or nested children explicitly.
                if text.lower().startswith("affiliations"):
                    text = text[len("affiliations"):].lstrip()
                if text:
                    r.affiliations = [text]

        # Corresponding-author signal. The portal wraps the CA author block in
        # <span class="corresponding-author">; surname/given-name inside it
        # match one of the parsed names. Augments the email-meta CA signal
        # without ever clearing it (additive only). A span names one author:
        # the one whose whole name it holds, else the only author with that
        # surname. Co-authors who share a surname are never guessed between
        # (oxjob #2288: a span for Gi-Hwan Kim flagged Jongbeom Kim).
        def words(text):
            return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower()).split())

        for span in self.soup.find_all(
            "span", class_=lambda c: c and "corresponding-author" in c
        ):
            ca_text = words(span.get_text(" ", strip=True))
            if not ca_text:
                continue
            padded = f" {ca_text} "
            named = [r for r in results if r.name and words(r.name)
                     and f" {words(r.name)} " in padded]
            if not named:
                named = [r for r in results if r.name
                         and words(r.name.rsplit(" ", 1)[-1])
                         and f" {words(r.name.rsplit(' ', 1)[-1])} " in padded]
            if len(named) == 1:
                named[0].is_corresponding = True

    @staticmethod
    def _json_author_entry_has_cor_ref(entry) -> bool:
        for child in entry.get("$$") or []:
            if not isinstance(child, dict) or child.get("#name") != "cross-ref":
                continue
            refid = ((child.get("$") or {}).get("refid") or "").lower()
            if refid.startswith("cor"):
                return True
        # A correspondence footnote nested in the author's cross-ref (utils.cross_ref_footnotes, oxjob #2246).
        # Imported here, not at module level: parsers register in import order, and that order decides which
        # parser wins a page, so a module-level import of sciencedirect would reorder them.
        from parseland_lib.publisher.parsers.sciencedirect import ScienceDirect
        return any(
            "correspond" in ScienceDirect.affiliation_text(para).lower()
            for footnote in cross_ref_footnotes(entry)
            for para in footnote.get("$$") or []
            if isinstance(para, dict) and para.get("#name") == "note-para"
        )

    @staticmethod
    def _json_author_entry_has_email(entry) -> bool:
        return any(
            isinstance(child, dict)
            and child.get("#name") in {"e-address", "encoded-e-address"}
            for child in entry.get("$$") or []
        )

    def _enrich_corresponding_from_author_json(self, results):
        """Add CA flags from ScienceDirect author JSON only.

        This intentionally does not touch affiliations. A previous broad
        application/json author-data fallback could regress full-10K
        affiliation scoring. The remaining safe signal is narrower: top-level
        ScienceDirect author JSON marks corresponding authors through explicit
        ``cor*`` cross-refs, or through author email fields when no explicit
        correspondence cross-ref exists in that author group. Apply this only
        when the parser found no CA at all; using it to add extra CAs to an
        already-marked row produced false positives in the full gate.
        """
        if not results:
            return
        if any(r.is_corresponding for r in results):
            return
        mapping = self._author_json_corresponding_map()
        if not mapping:
            return
        for r in results:
            if r.is_corresponding or not r.name:
                continue
            surname = r.name.rsplit(" ", 1)[-1]
            if mapping.get(r.name) or mapping.get(surname):
                r.is_corresponding = True

    def _author_json_corresponding_map(self):
        mapping = {}
        for data in self._science_direct_author_json_payloads():
            authors_node = data.get("authors") or {}
            content = authors_node.get("content")
            if not isinstance(content, list):
                continue
            # A surname two authors share is not a key: matching on it would flag both (jmla.2001.2825: Jenn-Yeu
            # and Train-Min Chen; oxjob #2246). Those authors match on their full name only.
            surname_counts = {}
            for author_group in content:
                for entry in (author_group.get("$$") or []) if isinstance(author_group, dict) else []:
                    if isinstance(entry, dict) and entry.get("#name") == "author":
                        sn = self._json_author_surname(entry)
                        surname_counts[sn] = surname_counts.get(sn, 0) + 1
            for author_group in content:
                if not isinstance(author_group, dict):
                    continue
                author_entries = [
                    entry
                    for entry in author_group.get("$$") or []
                    if isinstance(entry, dict) and entry.get("#name") == "author"
                ]
                group_has_cor_ref = any(
                    self._json_author_entry_has_cor_ref(entry)
                    for entry in author_entries
                )
                # An address on every author of the group (a sole author's too) singles no one out: the gold
                # marks no one on such pages (#2239: 10.1016/j.infsof.2011.01.010, an editorial's two authors).
                emails_single_out = not all(
                    self._json_author_entry_has_email(entry)
                    for entry in author_entries
                )
                for entry in author_entries:
                    if not (
                        self._json_author_entry_has_cor_ref(entry)
                        or (
                            self._json_author_entry_has_email(entry)
                            and not group_has_cor_ref
                            and emails_single_out
                        )
                    ):
                        continue
                    given = None
                    surname = None
                    for child in entry.get("$$") or []:
                        if not isinstance(child, dict):
                            continue
                        if child.get("#name") == "given-name":
                            given = (child.get("_") or "").strip()
                        elif child.get("#name") == "surname":
                            surname = (child.get("_") or "").strip()
                    if not surname:
                        continue
                    full_name = " ".join(
                        part for part in (given, surname) if part
                    ).strip()
                    if full_name:
                        mapping[full_name] = True
                    if surname_counts.get(surname, 0) < 2:
                        mapping[surname] = True
        return mapping

    @staticmethod
    def _json_author_surname(entry):
        for child in entry.get("$$") or []:
            if isinstance(child, dict) and child.get("#name") == "surname":
                return (child.get("_") or "").strip()
        return ""

    def _science_direct_author_json_payloads(self):
        try:
            import json
            import re

            application_json_payloads = []
            for script in self.soup.find_all("script"):
                text = script.string or script.text or ""
                if "__PRELOADED_STATE__" in text:
                    m = re.search(
                        r"__PRELOADED_STATE__\s*=\s*(\{.*?\})\s*;?\s*$",
                        text,
                        re.DOTALL,
                    )
                    if not m:
                        continue
                    yield json.loads(m.group(1))
                    return
                script_type = (script.get("type") or "").lower()
                if script_type != "application/json":
                    continue
                stripped = text.strip()
                if not stripped:
                    continue
                data = json.loads(stripped)
                if isinstance(data, dict):
                    application_json_payloads.append(data)
            for data in application_json_payloads:
                yield data
        except Exception:
            return

    def _parse_citation_author_meta(self):
        """Read <meta name="citation_author"> and follow with any
        <meta name="citation_author_institution"> tags that appear before
        the next author meta. Also detect corresponding-author flags from
        adjacent <meta name="citation_author_email"> tags — Highwire's
        convention is that an author with an email meta is a corresponding
        author (the email meta sits immediately after that author's
        citation_author meta in document order).

        Most academic publishers (including Elsevier on legacy and
        supplement pages) include these Google Scholar / Highwire metadata
        tags for indexing-service compatibility. When the structured DOM
        author markup is missing, the meta-tag list is still complete.

        We honor document order so that institution and email metas attach
        to the preceding author. If an institution/email meta appears
        before any author meta, it's dropped.
        """
        results = []
        metas = self.soup.find_all(
            "meta",
            attrs={
                "name": [
                    "citation_author",
                    "citation_author_institution",
                    "citation_author_email",
                ],
            },
        )
        current_name = None
        current_affs: list = []
        current_corresponding = False
        for m in metas:
            name = m.get("name")
            content = (m.get("content") or "").strip()
            if not content:
                continue
            if name == "citation_author":
                if current_name:
                    results.append(
                        AuthorAffiliations(
                            name=current_name,
                            affiliations=current_affs,
                            is_corresponding=current_corresponding,
                        )
                    )
                current_name = content
                current_affs = []
                current_corresponding = False
            elif name == "citation_author_institution":
                if current_name and content not in current_affs:
                    current_affs.append(content)
            elif name == "citation_author_email":
                if current_name:
                    current_corresponding = True
        if current_name:
            results.append(
                AuthorAffiliations(
                    name=current_name,
                    affiliations=current_affs,
                    is_corresponding=current_corresponding,
                )
            )
        # An e-mail tag on every one of two or more authors singles no one out (Springer writes one per author:
        # 10.1007/s11356-020-09679-z marked all 14 for the one the byline marks). The page's own marks decide
        # after this: the author JSON below, parse_page's byline readers (#2239).
        if len(results) > 1 and all(r.is_corresponding for r in results):
            for r in results:
                r.is_corresponding = False
        return results

    def _citation_author_email_map(self):
        """Build a name→is_corresponding map from <meta name='citation_author'>
        + adjacent <meta name='citation_author_email'> tags.

        Returned dict maps both the full author name and its surname-tail
        to True when an email meta follows that author's name meta in
        document order. Used by ``_parse_modern_author_group`` to augment
        corresponding-author detection on modern pages whose DOM doesn't
        carry the icon-person SVG for every CA but whose meta tags do.
        """
        mapping: dict = {}
        metas = self.soup.find_all(
            "meta",
            attrs={"name": ["citation_author", "citation_author_email"]},
        )
        current_name = None
        for m in metas:
            name = m.get("name")
            content = (m.get("content") or "").strip()
            if not content:
                continue
            if name == "citation_author":
                current_name = content
            elif name == "citation_author_email" and current_name:
                mapping[current_name] = True
                surname = current_name.rsplit(" ", 1)[-1]
                if surname:
                    mapping[surname] = True
        return mapping

    # Per-DOI test cases. The single `jvs.2021.03.049` entry is the existing
    # canonical Elsevier test. Iter 1 of oxjob #202 (parseland-elsevier-iter1,
    # 2026-05-20) attempted to extend this with 11 snapshots from the human-goldie
    # gold standard but discovered that ElsevierBV.parse() directly returns 0
    # authors on many real Elsevier pages (e.g. 0021-9673, mee.2007.12.032,
    # 0021-9673(93)80418-8) because `authors_found()` returns False on those
    # markup variants — the live POST /parseland path routes those pages through
    # a generic citation_author-meta fallback parser instead. Encoding the
    # generic-parser output as ElsevierBV test_cases would be wrong.
    #
    # Snapshot fragment for the 13 gold rows is preserved at
    # `tests/fixtures/elsevier-test-cases-snapshot.py.fragment` for iter 2's
    # work on either expanding ElsevierBV's markup coverage or routing per-DOI
    # tests through the dispatcher.
    test_cases = [
        {
            "doi": "10.1016/j.jvs.2021.03.049",
            "result": {
                "authors": [
                    {
                        "name": "Jessica Rouan, MD",
                        "affiliations": [
                            "Department of Surgery, University of North Carolina at Chapel Hill, Chapel Hill, NC"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Gabriela Velazquez, MD",
                        "affiliations": [
                            "Department of Vascular and Endovascular Surgery, Wake Forest School of Medicine, Wake Forest, NC"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Julie Freischlag, MD",
                        "affiliations": [
                            "Department of Vascular and Endovascular Surgery, Wake Forest School of Medicine, Wake Forest, NC"
                        ],
                        "is_corresponding": False,
                    },
                    {
                        "name": "Melina R. Kibbe, MD",
                        "affiliations": [
                            "Department of Surgery, University of North Carolina at Chapel Hill, Chapel Hill, NC",
                            "Department of Biomedical Engineering, University of North Carolina at Chapel Hill, Chapel Hill, NC",
                        ],
                        "is_corresponding": True,
                    },
                ],
                "abstract": "<h2>Abstract</h2><p>Publication bias has been shown to exist in research across medical and surgical specialties. Bias can occur at any stage of the publication process and can be related to race, ethnicity, age, religion, sex, gender, or sexual orientation. Although some improvements have been made toward addressing this issue, bias still spans the publication process from authors and peer reviewers, to editorial board members and editors, with poor inclusion of women and underrepresented minorities throughout. The result of bias remaining unchecked is the publication of research that leaves out certain groups, is not applicable to all people, and can result in harm to some populations. We have highlighted the current landscape of publication bias and strived to demonstrate the importance of addressing it. We have also provided solutions for reducing bias at multiple stages throughout the publication process. Increasing diversity, equity, and inclusion throughout all aspects of the publication process, requiring diversity, equity, and inclusion statements in reports, and providing specific education and guidelines will ensure the identification and eradication of publication bias. By following these measures, we hope that publication bias will be eliminated, which will reduce further harm to certain populations and promote better, more effective research pertinent to all people.</p>",
            },
        },
    ]
