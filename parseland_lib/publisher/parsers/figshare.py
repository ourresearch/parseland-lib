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
import json
import re

from bs4 import BeautifulSoup

from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import squash

_CREATOR_TAGS = {"datacite.creator", "datacite.contributor"}
_PLACEHOLDER = re.compile(r"^(?:n/?a|-+|\.)$", re.I)
_APOLLO_RE = re.compile(r"window\.(?:__APOLLO_STATE__|apolloState)\s*=\s*(\{)")
_ROOT_PREFIXES = ("itemVersion", "collectionVersion", "getItem", "getCollection")
_TITLE_META = re.compile(r"^(?:citation_title|dc\.title|datacite\.title|og:title)$", re.I)


def _letters_key(text):
    return "".join(ch for ch in (text or "").lower() if ch.isalpha())


def _resolve_ref(data, obj):
    if isinstance(obj, dict):
        ref = obj.get("__ref") or (obj.get("id") if obj.get("type") == "id" else None)
        if isinstance(ref, str) and ref in data:
            return data[ref]
    return obj


class Figshare(PublisherParser):
    parser_name = "Figshare"

    def is_publisher_specific_parser(self):
        # Every DOI page is offered to this parser, so only the small <head> is looked at, and a page without the
        # mark is turned down before anything walks the whole tree (#2239's per-page CPU rule). Kept: authors_found()
        # and the caller both ask.
        if not hasattr(self, "_claimed"):
            head = self.soup.head
            app = head.find("meta", attrs={"name": "application-name"}) if head is not None else None
            self._claimed = app is not None and squash(app.get("content")).lower() == "figshare"
        return self._claimed

    def _apollo_root(self):
        """Return (apollo_dict, root_item_or_collection_dict) from window.__APOLLO_STATE__/apolloState, or (None, None)."""
        if not hasattr(self, "_apollo_cache"):
            self._apollo_cache = (None, None)
            dec = json.JSONDecoder()
            for script in self.soup.find_all("script"):
                raw = script.string or ""
                if "APOLLO_STATE" not in raw and "apolloState" not in raw:
                    continue
                m = _APOLLO_RE.search(raw)
                if not m:
                    continue
                try:
                    data, _ = dec.raw_decode(raw, m.start(1))
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                rq = data.get("ROOT_QUERY")
                if not isinstance(rq, dict):
                    continue
                for k, v in rq.items():
                    if k.startswith(_ROOT_PREFIXES) and isinstance(v, dict):
                        root = _resolve_ref(data, v)
                        if isinstance(root, dict):
                            self._apollo_cache = (data, root)
                            return self._apollo_cache
        return self._apollo_cache

    def _apollo_authors(self):
        data, root = self._apollo_root()
        if not root:
            return []
        best = []
        for k, v in root.items():
            if not (k == "authors" or k.startswith("authors(")):
                continue
            resolved = _resolve_ref(data, v)
            els = resolved.get("elements") if isinstance(resolved, dict) else resolved
            if isinstance(els, list) and len(els) > len(best):
                best = els
        names = []
        for el in best:
            target = _resolve_ref(data, el)
            if not isinstance(target, dict):
                continue
            name = squash(
                target.get("name")
                or target.get("fullName")
                or f"{target.get('firstName') or ''} {target.get('lastName') or ''}"
            )
            if name and name not in names:
                names.append(name)
        return [{"name": n, "affiliations": [], "is_corresponding": None} for n in names]

    def _apollo_abstract(self):
        from parseland_lib.parse import is_not_abstract
        _, root = self._apollo_root()
        if not root:
            return None
        raw = root.get("description")
        if not isinstance(raw, str) or not raw.strip():
            return None
        # Strip HTML tags while preserving literal '<' comparisons like "p<0.001"
        text = squash(BeautifulSoup(raw, "lxml").get_text(" ")) if "<" in raw and ">" in raw else squash(raw)
        text = re.sub(r"^abstract[:.]?\s*", "", text, flags=re.I).strip()
        if len(text) < 28 or is_not_abstract(text):
            return None
        # Reject descriptions that just repeat the page/item title
        head = self.soup.head
        titles = set()
        if head is not None:
            for meta in head.find_all("meta"):
                mname = meta.get("name") or meta.get("property") or ""
                if _TITLE_META.match(mname):
                    titles.add(_letters_key(meta.get("content")))
            if head.title and head.title.string:
                titles.add(_letters_key(head.title.string))
        key = _letters_key(text)
        if any(len(t) >= 20 and t in key and len(t) >= 0.6 * len(key) for t in titles):
            return None
        return text

    def _generic(self):
        """What the dispatcher returned for this page before this parser: the generic parse when it found something,
        else nothing (parse.py's fill-ins then decide the abstract, as before)."""
        if not hasattr(self, "_generic_result"):
            generic = GenericPublisherParser(self.soup)
            self._generic_result = generic.parse() if generic.authors_found() else {"authors": [], "abstract": None}
        return self._generic_result

    def _creators(self):
        names = []
        head = self.soup.head
        for meta in head.find_all("meta", attrs={"name": True}) if head is not None else []:
            name = squash(meta.get("content"))
            if meta["name"].lower() in _CREATOR_TAGS and name and name not in names:
                names.append(name)
        return [{"name": n, "affiliations": [], "is_corresponding": None} for n in names]

    def _authors(self):
        generic_authors = self._generic().get("authors") or []
        apollo_authors = self._apollo_authors()
        # Collection pages list only the last author in citation_author/DataCite meta tags,
        # while the Apollo GraphQL state carries the full author list.
        if len(apollo_authors) > len(generic_authors):
            return apollo_authors
        return generic_authors or self._creators()

    def authors_found(self):
        return self.is_publisher_specific_parser() and bool(self._authors())

    @staticmethod
    def _funder(block):
        """One funder block's text: its heading (a grant or funder name) and its lines (the funding body), never the
        "Find out more..." link to the grant's record."""
        if block.find(True) is None:
            return squash(block.get_text(" "))
        parts = (squash(child.get_text(" ")) for child in block.find_all(True, recursive=False)
                 if child.name != "a" or child.find(["h3", "h4", "p"]) is not None)
        return ", ".join(part for part in parts if part)

    def _funding(self):
        from parseland_lib.back_matter import funder_list  # here: back_matter imports this package
        for heading in self.soup.find_all("h2"):
            if squash(heading.get_text()).lower() == "funding":
                # "n/a" typed into a grant card is no funding statement; two or more cards that only name funders
                # are the record's funder list, not a statement (#2239 round 8: 8 of 10 such labelled items)
                funders = [f for block in heading.find_next_siblings()
                           if (f := self._funder(block)) and not _PLACEHOLDER.match(f)]
                return None if funder_list(funders) else "\n".join(funders) or None
        return None

    def parse(self):
        from parseland_lib.parse import is_not_abstract
        generic = self._generic()
        abstract = generic.get("abstract")
        if not abstract or is_not_abstract(abstract):
            abstract = self._apollo_abstract() or abstract
        return {**generic, "authors": self._authors(), "abstract": abstract,
                "funding_statement": generic.get("funding_statement") or self._funding()}
