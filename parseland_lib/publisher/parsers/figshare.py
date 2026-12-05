"""Figshare item pages (oxjob #2289): figshare.com and the portals built on it (aacr.figshare.com, Optica Open,
university repositories). Every page carries <meta name="application-name" content="figshare"> in its <head>.

The generic reader already gets what these pages show from their meta tags: the byline when the item has
citation_author tags, and the item's description. This parser keeps those as they are and adds:
- the funding section: under its own "Funding" heading an item lists each funder as an <h3> in its own block (with,
  for a grant linked to Dimensions, the funding body in a <p> and a "Find out more..." link). The generic heading
  reader stops at the first nested heading, so it read none of them (12 of 31 sampled items, all AACR supplements,
  whose works list no funder). One block a line.
- the byline from the item's DataCite.contributor tags (the people the page prints after "authored by") on items with
  no citation_author tags: without authors or an abstract the dispatcher drops a parse, funding and all.
Items show no affiliations and no corresponding author. The "ARTICLE ABSTRACT" under Related Materials is the
supplemented article's, never the item's (oxjob #1800).
"""
from parseland_lib import soup_index as _sx
import re

from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import squash

_CREATOR_TAGS = {"datacite.creator", "datacite.contributor"}
# a file's label, not a description of the work ("Supplemental Information", "Supplementary Data")
_BARE_LABEL = re.compile(r"^(?:supplement(?:al|ary)?\s+)?(?:information|document|data|material|methods|figures?|tables?|"
                         r"files?)s?\.?$", re.I)
_PLACEHOLDER = re.compile(r"^(?:n/?a|-+|\.)$", re.I)


class Figshare(PublisherParser):
    parser_name = "Figshare"

    def is_publisher_specific_parser(self):
        # Every DOI page is offered to this parser, so only the small <head> is looked at, and a page without the
        # mark is turned down before anything walks the whole tree (#2239's per-page CPU rule). Kept: authors_found()
        # and the caller both ask.
        if not hasattr(self, "_claimed"):
            head = _sx.child(self.soup, "head")
            app = _sx.find(head, "meta", attrs={"name": "application-name"}) if head is not None else None
            self._claimed = app is not None and squash(app.get("content")).lower() == "figshare"
        return self._claimed

    def _generic(self):
        """What the dispatcher returned for this page before this parser: the generic parse when it found something,
        else nothing (parse.py's fill-ins then decide the abstract, as before)."""
        if not hasattr(self, "_generic_result"):
            generic = GenericPublisherParser(self.soup)
            self._generic_result = generic.parse() if generic.authors_found() else {"authors": [], "abstract": None}
        return self._generic_result

    def _creators(self):
        names = []
        head = _sx.child(self.soup, "head")
        for meta in _sx.find_all(head, "meta", attrs={"name": True}) if head is not None else []:
            name = squash(meta.get("content"))
            if meta["name"].lower() in _CREATOR_TAGS and name and name not in names:
                names.append(name)
        return [{"name": n, "affiliations": [], "is_corresponding": None} for n in names]

    def _listed(self):
        """The names under the page's "AUTHORS (n)" heading (a collection's citation_author tags may name only its
        first or corresponding author), when the list holds all n."""
        for heading in self.soup.find_all("h2"):
            m = re.match(r"^\s*authors\s*\((\d+)\)\s*$", heading.get_text(), re.I)
            if not m:
                continue
            box = heading.find_next_sibling()
            names = []
            for tag in box.select("span[title]") if box is not None else []:
                name = squash(tag["title"])
                if name and name not in names:
                    names.append(name)
            return names if len(names) == int(m.group(1)) else []
        return []

    def _authors(self):
        authors = self._generic().get("authors") or self._creators()
        listed = self._listed() if len(authors) <= 1 else []
        if len(listed) > len(authors):
            return [{"name": n, "affiliations": [], "is_corresponding": None} for n in listed]
        return authors

    def authors_found(self):
        return self.is_publisher_specific_parser() and bool(self._authors())

    @staticmethod
    def _funder(block):
        """One funder block's text: its heading (a grant or funder name) and its lines (the funding body), never the
        "Find out more..." link to the grant's record."""
        if _sx.find(block, True) is None:
            return squash(block.get_text(" "))
        parts = (squash(child.get_text(" ")) for child in _sx.find_all(block, True, recursive=False)
                 if child.name != "a" or _sx.find(child, ["h3", "h4", "p"]) is not None)
        return ", ".join(part for part in parts if part)

    def _funding(self):
        from parseland_lib.back_matter import funder_list  # here: back_matter imports this package
        for heading in _sx.find_all(self.soup, "h2"):
            if squash(heading.get_text()).lower() == "funding":
                # "n/a" typed into a grant card is no funding statement; two or more cards that only name funders
                # are the record's funder list, not a statement (#2239 round 8: 8 of 10 such labelled items)
                funders = [f for block in heading.find_next_siblings()
                           if (f := self._funder(block)) and not _PLACEHOLDER.match(f)]
                return None if funder_list(funders) else "\n".join(funders) or None
        return None

    def _head_meta(self, attr, value):
        head = self.soup.head
        tag = head.find("meta", attrs={attr: value}) if head is not None else None
        return squash(tag.get("content")) if tag is not None else ""

    def _json_fields(self, key):
        """The decoded values of the page's Apollo state for `key` ("description"), HTML tags left out."""
        import html
        import json
        out = []
        for script in self.soup.find_all("script"):
            text = script.string or ""
            if f'"{key}":"' not in text:
                continue
            for m in re.finditer(r'"%s":("(?:[^"\\]|\\.)*")' % re.escape(key), text):
                try:
                    value = json.loads(m.group(1))
                except ValueError:
                    continue
                value = squash(html.unescape(re.sub(r"</?[a-zA-Z][^<>]*>", " ", value)))
                if value:
                    out.append(value)
        return out

    def _description(self):
        """The item's own description (meta name="abstract", which figshare cuts at a "<": then the Apollo state's
        whole text); none when it only repeats the item's title or is a bare file label, as on the record of a
        supplement (the page's "ARTICLE ABSTRACT" field is the supplemented article's, oxjob #1800: none then)."""
        desc = self._head_meta("name", "abstract")
        if desc:
            longer = [d for d in self._json_fields("description") if d.startswith(desc[:60]) and len(d) > len(desc)]
            if longer and desc.split()[-1:] != longer[0].split()[-1:]:
                desc = longer[0]
        title = self._head_meta("name", "citation_title") or self._head_meta("property", "og:title")
        key = re.sub(r"\W+", "", desc).lower()
        title_key = re.sub(r"\W+", "", title).lower()
        if desc and not (title_key and (key == title_key or key in title_key)) and not _BARE_LABEL.match(desc):
            return desc
        return None

    def parse(self):
        generic = self._generic()
        result = {**generic, "authors": self._authors(),
                  "funding_statement": generic.get("funding_statement") or self._funding()}
        if not result.get("abstract"):
            result["abstract"] = self._description()
        return result
