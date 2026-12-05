from parseland_lib import soup_index as _sx
import re
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser

_SITE_MARKS = ("eurekaselect.com", "benthamscience.com")
_NAME_SEPARATORS = re.compile(r",|\band\b")
_LETTER = re.compile(r"[^\W\d_]")
_DOI_LINK = re.compile(r"doi\.org/(10\.[^\s?#]+)")
_REF_NUMBER = re.compile(r"^\[?(\d+)[\].]?$")
_MORE = re.compile(r"\b(?:show|load|view|see) (?:more|all)\b", re.I)
_SITE_LINKS = re.compile(r"\s*\[\s*(?:PMID:\s*)?\x00[^\x01]*\x01\s*\]")
_LINK_OUT = re.compile(r"doi\.org/|ncbi\.nlm\.nih\.gov/|pubmed|crossref\.org", re.I)


def _entry_text(contact):
    """A reference entry's text without the site's bracketed [DOI] / [PMID: n] link-outs (a bracketed link to a DOI,
    PubMed, PMC or Crossref page); any other link's text stays, bracketed or not."""
    parts = []
    for node in contact.children:
        if isinstance(node, Comment):
            continue
        if isinstance(node, Tag):
            if node.name == "br":
                parts.append(" ")
            elif node.name == "a" and _LINK_OUT.search(node.get("href") or ""):
                parts.append("\x00" + node.get_text(" ") + "\x01")
            else:
                parts.append(node.get_text(" "))
        else:
            parts.append(str(node))
    text = _SITE_LINKS.sub("", "".join(parts)).replace("\x00", "").replace("\x01", "")
    return " ".join(text.split()).strip(" ;")


def _on_bentham_site(soup):
    """Bentham Science's own site (eurekaselect.com, formerly benthamscience.com) names itself in <head>: og:site_name,
    og:url and its stylesheets. Every DOI page asks this parser (#2239: under 0.5 ms a page it does not claim), so only
    <head>'s direct children are read, never the whole tree (oxjob #2289)."""
    if _sx.values_absent(soup, *[(key, mark) for mark in _SITE_MARKS for key in ("content", "href")]):
        return False  # (no value it reads can hold a mark)
    html = _sx.find(soup, "html", recursive=False)
    head = (html or soup).find("head", recursive=False)
    if head is None:
        return False
    for tag in _sx.find_all(head, ("meta", "link"), recursive=False):
        if tag.name == "meta":
            value = tag.get("content") if tag.get("property") in ("og:site_name", "og:url") else None
        else:
            value = tag.get("href") if "stylesheet" in (tag.get("rel") or ()) else None
        if value and any(mark in value for mark in _SITE_MARKS):
            return True
    return False


def _name(text):
    name = " ".join(text.replace("*", " ").split()).strip(" ,;.")
    return name if _LETTER.search(name) else None


class BenthamScience(PublisherParser):
    parser_name = "bentham_science"
    # the byline names every author; an author without a pop-up has no affiliation, never a reason to prefer the
    # generic parser's meta tags (oxjob #2289)
    prefer_publisher_authors_over_generic = True

    def __init__(self, soup):
        super().__init__(soup)
        self._site = None
        self._byline_tag = False  # not looked for yet

    def is_publisher_specific_parser(self):
        if self._site is None:
            self._site = _on_bentham_site(self.soup)
        return self._site

    def authors_found(self):
        return self.is_publisher_specific_parser() and self._byline() is not None

    def _byline(self):
        """Article pages: <span class="l-h-3"><strong>Author(s):</strong> ...</span>. Chapter pages print the same
        byline in a <p> under #side-b (oxjob #2289: no parser read chapter bylines)."""
        if self._byline_tag is False:
            found = lambda t: t.name == 'span' and 'l-h-3' in t.get('class', '') and _sx.find(t,   # noqa: E731
                'strong') and 'author' in _sx.find(t, 'strong').text.lower()
            tag = _sx.find_where(self.soup, {'span'}.__contains__, found, found)
            if tag is None and (side := _sx.find(self.soup, id="side-b")) is not None:
                tag = next((s.parent for s in _sx.find_all(side, "strong") if s.parent.name == "p"
                            and s.get_text(strip=True).lower().startswith("author")), None)
            self._byline_tag = tag
        return self._byline_tag

    def _is_chapter(self):
        return self._byline() is not None and self._byline().name == "p"

    def parse_authors(self):
        """Every name in the byline, in order: a pop-up link (data-content lists the author's affiliations) or plain
        text between commas and "and" (an author without affiliations). Until oxjob #2289 only the links were read,
        so plain-text authors were dropped."""
        authors = []
        for node in self._byline().children:
            if isinstance(node, Comment):
                continue
            if isinstance(node, NavigableString):
                for piece in _NAME_SEPARATORS.split(str(node)):
                    if name := _name(piece):
                        authors.append({'name': name, 'affiliations': [], 'is_corresponding': False})
            elif isinstance(node, Tag) and node.name == 'a' and 'green-orcid' not in (node.get('class') or ()):
                name = _name(node.text)
                if not name:
                    continue
                affs_soup = BeautifulSoup(node.get('data-content') or '', 'lxml')
                authors.append({
                    'name': name,
                    # the site's pop-up for an author it has no affiliation for holds a ",0" placeholder; an entry
                    # with no letter is never an affiliation (oxjob #2289)
                    'affiliations': [aff for aff in (tag.text.strip() for tag in _sx.find_all(affs_soup, 'li'))
                                     if _LETTER.search(aff)],
                    # Article bylines star an author with no note saying what the star means; read as corresponding
                    # since this parser was written, and left so (oxjob #2289). Chapter bylines are new: a star the page
                    # never explains is not a corresponding mark (label-v1), so it is not read there.
                    'is_corresponding': '*' in node.text and not self._is_chapter(),
                })
        return authors

    def parse_abstract(self):
        if self._is_chapter():
            # the abstract the generic parser read on chapter pages before this parser claimed them
            return GenericPublisherParser(self.soup).parse().get('abstract')
        abs_tags = _sx.select(self.soup, '#abstract p')
        return '\n'.join([tag.text.strip() for tag in abs_tags])

    def parse_references(self):
        """Newer article pages print the whole list in #reference-box: one div.line per entry, its number "[n]" in
        .list-count and its text in .list-contact, each citation followed after a <br> by the site's [DOI] and [PMID]
        links. An entry can hold several citations ("a) ...; <br>b) ..."), so the entry is the whole .list-contact
        text with only those bracketed site links taken out (oxjob #2215: cutting at the first <br> kept part a) only)."""
        box = _sx.find(self.soup, id="reference-box")
        if box is None:
            return [], False
        refs, numbers = [], []
        for line in _sx.select(box, "div.line"):
            contact = _sx.find(line, class_="list-contact")
            if contact is None:
                continue
            raw = _entry_text(contact)
            if not raw:
                continue
            count = _sx.find(line, class_="list-count")
            number = _REF_NUMBER.match(count.get_text(strip=True)) if count else None
            numbers.append(int(number.group(1)) if number else None)
            link = _sx.find(contact, "a", href=_DOI_LINK)
            refs.append({"position": len(refs) + 1, "raw": raw,
                         "doi": unquote(_DOI_LINK.search(link["href"]).group(1)) if link else None})
        complete = bool(refs) and numbers == list(range(1, len(refs) + 1)) and not _MORE.search(box.get_text(" "))
        return refs, complete

    def parse(self):
        out = {'authors': self.parse_authors(),
               'abstract': self.parse_abstract()}
        refs, complete = self.parse_references()
        if refs:
            out['references'] = refs
            out['references_complete'] = complete
        return out
