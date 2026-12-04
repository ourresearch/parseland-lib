"""APA PsycNET landing and full-text HTML pages (psycnet.apa.org).

Handles two Angular-rendered PsycNET page types identified by their
``<meta name="description">`` tag:
- ``APA PsycNet DoiLanding page``: authors from the APA-style citation line in
  ``div.citation``, and abstract from ``div.abstract`` (or PsycTests
  ``div.summary`` under the Description heading).
- ``APA PsycNet FullTextHTML page``: authors, affiliations, and correspondence
  from ``table.articleAuthorAffs`` (falling back to ``div.authorGroup``).
"""
import re

from parseland_lib.publisher.parsers.parser import PublisherParser

_APA_YEAR_RE = re.compile(r"\s*\(\d{4}[a-z]?(?:,\s*[^)]+)?\)\.")
_APA_AUTHOR_SPLIT_RE = re.compile(r"(?<=\.)\s*(?:,\s*(?:&\s*)?|&\s+)")
_SUFFIX_RE = re.compile(r"^(?:Jr\.?|Sr\.?|II|III|IV)$", re.I)
_PSYCINFO_TAIL_RE = re.compile(
    r"\s*\(PsycInfo Database Record\s*\(c\)\s*\d{4}\s*APA,\s*all rights reserved\)\.?\s*$",
    re.I,
)
_CORR_RE = re.compile(
    r"Correspondence concerning this article should be addressed to\s+([^,\n]+)",
    re.I,
)
_DESC_MARKERS = {"apa psycnet doilanding page", "apa psycnet fulltexthtml page"}


def _parse_apa_citation_authors(citation_text):
    """Parse ``Surname, I. M., & Surname2, I. (YYYY).`` into Given Surname names."""
    m = _APA_YEAR_RE.search(citation_text)
    if not m:
        return []
    head = citation_text[:m.start()].strip()
    if not head:
        return []
    parts = [p.strip(" ,&") for p in _APA_AUTHOR_SPLIT_RE.split(head) if p.strip(" ,&")]
    names = []
    for part in parts:
        if names and _SUFFIX_RE.match(part):
            names[-1] = f"{names[-1]} {part}"
            continue
        if "," not in part:
            continue
        surname, initials = [x.strip() for x in part.split(",", 1)]
        if not surname or not initials:
            continue
        # Initials in APA citations contain at least one period (e.g. "W. A.", "I. d. S.")
        if "." not in initials:
            continue
        names.append(f"{initials} {surname}")
    return names


class APAPsycNet(PublisherParser):
    parser_name = "apa_psycnet"

    def _meta_desc(self):
        meta = self.soup.find("meta", attrs={"name": "description"})
        if not meta:
            return ""
        return (meta.get("content") or "").strip().lower()

    def is_publisher_specific_parser(self):
        return self._meta_desc() in _DESC_MARKERS

    def authors_found(self):
        if not self.is_publisher_specific_parser():
            return False
        desc = self._meta_desc()
        if desc == "apa psycnet fulltexthtml page":
            return bool(self.soup.select_one("table.articleAuthorAffs, div.authorGroup"))
        return bool(self.soup.select_one("div.citation, div.abstract, div.summary"))

    def _parse_fulltext(self):
        authors = []
        table = self.soup.select_one("table.articleAuthorAffs")
        if table:
            for tr in table.select("tbody > tr, tr"):
                name_td = tr.select_one("td.affAuthorName")
                if not name_td:
                    continue
                is_corr = bool(name_td.select_one("a.emailLink"))
                name_parts = []
                for node in name_td.children:
                    if getattr(node, "name", None) in ("a", "img", "div", "script"):
                        continue
                    txt = str(node).strip() if isinstance(node, str) else node.get_text(" ", strip=True)
                    if txt:
                        name_parts.append(txt)
                name = " ".join(" ".join(name_parts).split())
                if not name:
                    continue
                affs = []
                tds = tr.find_all("td")
                if len(tds) >= 2:
                    for li in tds[1].find_all("li"):
                        t = " ".join(li.get_text(" ", strip=True).split())
                        if t:
                            affs.append(t)
                authors.append({
                    "name": name,
                    "affiliations": affs,
                    "is_corresponding": True if is_corr else None,
                })
        elif group := self.soup.select_one("div.authorGroup"):
            for a in group.select('a[href*="latSearchType=a"]'):
                name = " ".join(a.get_text(" ", strip=True).split())
                if not name:
                    continue
                sib = a.find_next_sibling()
                is_corr = bool(sib and "emailLink" in (sib.get("class") or []))
                authors.append({
                    "name": name,
                    "affiliations": [],
                    "is_corresponding": True if is_corr else None,
                })

        if authors and not any(a["is_corresponding"] for a in authors):
            note = self.soup.select_one("div.corrAcknBios")
            if note:
                m = _CORR_RE.search(" ".join(note.get_text(" ", strip=True).split()))
                if m:
                    target = m.group(1).strip().lower()
                    for a in authors:
                        if a["name"].lower() == target:
                            a["is_corresponding"] = True
                            break
        return {"authors": authors, "abstract": None}

    def _parse_doilanding(self):
        authors = []
        cit = self.soup.select_one("div.citation")
        if cit:
            cit_text = " ".join(cit.get_text(" ", strip=True).split())
            for name in _parse_apa_citation_authors(cit_text):
                authors.append({
                    "name": name,
                    "affiliations": [],
                    "is_corresponding": None,
                })

        abstract = None
        box = self.soup.select_one("div.abstract")
        if not box:
            summ = self.soup.select_one("div.summary")
            if summ:
                h = summ.find(["h2", "h3", "h4"])
                if h and "description" in h.get_text(" ", strip=True).lower():
                    box = summ
        if box:
            ps = [" ".join(p.get_text(" ", strip=True).split()) for p in box.find_all("p")]
            ps = [p for p in ps if p]
            if ps:
                abstract = "\n".join(ps)
                abstract = _PSYCINFO_TAIL_RE.sub("", abstract).strip() or None

        return {"authors": authors, "abstract": abstract}

    def parse(self):
        if self._meta_desc() == "apa psycnet fulltexthtml page":
            return self._parse_fulltext()
        return self._parse_doilanding()
