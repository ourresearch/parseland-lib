"""Inlibra and Beck / Vahlen / Nomos / VDI eLibrary pages.

Handles two related German scholarly book/journal platforms:
1. ``inlibra.com`` detail pages (``div#ueber`` with ``Zusammenfassung`` /
   ``Abstract``) and no-access PDF viewer pages (``div.pdf-viewer__panel``
   whose chapter info panel lists the chapter's own authors, while page-level
   ``citation_*`` meta tags belong to the parent issue or book).
2. Beck / Vahlen / Nomos / VDI eLibrary pages (``div.pl-card--document``):
   authors from ``a.pl-tag[href*="qa="]`` in the document card, and abstracts
   from ``#panel-abstract div.abstract-container`` (preferring English
   ``Abstract`` over ``Zusammenfassung``) or ``#panel-overview`` on standalone
   whole-book pages.
"""
import re

from parseland_lib.publisher.parsers.parser import PublisherParser

_INLIBRA_UUID_RE = re.compile(r"/document/(?:view|download)/pdf/uuid/([0-9a-f-]{8,})", re.I)


def _inlibra_chapter_panel(soup):
    """Return the Kapitelinformationen / Chapter information panel on Inlibra PDF viewer pages."""
    for panel in soup.select("div.pdf-viewer__panel"):
        heading = panel.find(["h1", "h2", "h3", "h4"])
        if heading:
            txt = " ".join(heading.get_text(" ", strip=True).split()).lower()
            if "kapitelinformation" in txt or "chapter information" in txt:
                return panel
    return None


def inlibra_parent_toc_chapter(soup, resolved_url):
    """When resolved_url requests a chapter/article DOI on a parent book/issue eLibrary page.

    Returns a (possibly empty) list of TOC-item authors when the page's ``citation_doi``
    belongs to the parent book/issue (a strict prefix of the requested DOI) and the
    requested DOI appears as a ``li.pl-contents__item[data-doi]`` entry; otherwise None.
    """
    if not resolved_url:
        return None
    m_doi = re.search(r"(10\.\d{4,9}/\S+)", resolved_url)
    if not m_doi:
        return None
    req_doi = m_doi.group(1).rstrip("/").lower()
    cdoi_meta = soup.find("meta", attrs={"name": "citation_doi"})
    cdoi = (cdoi_meta.get("content") or "").strip().lower() if cdoi_meta else ""
    if not cdoi or req_doi == cdoi or not req_doi.startswith(cdoi):
        return None
    for li in soup.select("li.pl-contents__item[data-doi]"):
        if (li.get("data-doi") or "").strip().lower() == req_doi:
            authors = []
            span = li.select_one(".pl-contents__authors")
            if span is not None:
                raw_auth = " ".join((span.get("title") or span.get_text(" ", strip=True)).split())
                parts = [p.strip() for p in re.split(r"\s*,\s*|\s*;\s*", raw_auth) if p.strip()]
                if parts and all(len(p.split()) >= 2 for p in parts):
                    authors = [{"name": p, "affiliations": [], "is_corresponding": None} for p in parts]
            return authors
    return None


def inlibra_pdf_viewer_authors(soup):
    """Return chapter authors on an Inlibra PDF viewer page, or None if not such a page.

    When the page IS an Inlibra chapter PDF viewer, returns a (possibly empty)
    list of author dicts so that parent book/issue ``citation_author`` meta tags
    do not leak onto the chapter.
    """
    panel = _inlibra_chapter_panel(soup)
    if panel is None:
        return None
    authors = []
    for dt in panel.find_all("dt"):
        label = " ".join(dt.get_text(" ", strip=True).split()).lower()
        if "autor" in label or "author" in label:
            dd = dt.find_next_sibling("dd")
            if dd:
                raw = " ".join(dd.get_text(" ", strip=True).split())
                for part in re.split(r"\s*\|\s*", raw):
                    name = part.strip()
                    if name:
                        authors.append({
                            "name": name,
                            "affiliations": [],
                            "is_corresponding": None,
                        })
    return authors


def is_inlibra_issue_page(soup):
    """True on Inlibra journal-issue detail pages whose citation_pdf_url is the whole issue."""
    c_title = soup.find("meta", attrs={"name": "citation_title"})
    c_journal = soup.find("meta", attrs={"name": "citation_journal_title"})
    c_issue = soup.find("meta", attrs={"name": "citation_issue"})
    if not (c_title and c_journal and c_issue):
        return False
    t = (c_title.get("content") or "").strip().lower()
    j = (c_journal.get("content") or "").strip().lower()
    return bool(t and j and t == j)


def inlibra_pdf_mismatch(pdf_url, resolved_url, soup):
    """True when an Inlibra PDF URL belongs to the parent issue/book rather than this item."""
    if not pdf_url or "inlibra.com/document/download/pdf/uuid/" not in pdf_url.lower():
        return False
    if is_inlibra_issue_page(soup):
        return True
    if resolved_url and "/document/view/pdf/uuid/" in resolved_url.lower():
        m_res = _INLIBRA_UUID_RE.search(resolved_url)
        m_pdf = _INLIBRA_UUID_RE.search(pdf_url)
        if m_res and m_pdf and m_res.group(1).lower() != m_pdf.group(1).lower():
            return True
    return False


def _pick_abstract_container(panel):
    """Pick English Abstract over German Zusammenfassung inside a pl-tabs panel."""
    if not panel:
        return None
    candidates = []
    for box in panel.select("div.abstract-container"):
        ps = [" ".join(p.get_text(" ", strip=True).split()) for p in box.find_all("p")]
        ps = [p for p in ps if p]
        if not ps:
            continue
        h = box.find(["h2", "h3", "h4"])
        label = " ".join(h.get_text(" ", strip=True).split()).lower() if h else ""
        candidates.append((label, "\n".join(ps)))
    if not candidates:
        return None
    for label, text in candidates:
        if label == "abstract":
            return text
    return candidates[0][1]


class InlibraAndELibrary(PublisherParser):
    parser_name = "inlibra_elibrary"

    def _is_pl_card(self):
        title = self.soup.title
        if not title or "elibrary" not in title.get_text().lower():
            return False
        return self.soup.find("div", class_="pl-card--document") is not None

    def _is_inlibra_detail(self):
        if not any(
            "inlibra.com" in (m.get("content") or "").lower()
            for m in self.soup.find_all("meta", attrs={"name": "citation_pdf_url"})
        ):
            return False
        return (
            not is_inlibra_issue_page(self.soup)
            and self.soup.find("div", id="ueber") is not None
        )

    def is_publisher_specific_parser(self):
        return self._is_pl_card() or self._is_inlibra_detail()

    def authors_found(self):
        if not self.is_publisher_specific_parser():
            return False
        if self._is_pl_card():
            card = self.soup.select_one("div.pl-card--document")
            if card and card.select('a.pl-tag[href*="qa="]'):
                return True
            if self.soup.select_one("#panel-abstract div.abstract-container p"):
                return True
            if self.soup.select_one("#panel-overview div.abstract-container p"):
                return True
            return False
        if self._is_inlibra_detail():
            box = self.soup.select_one("div#ueber")
            return bool(box and box.find("p"))
        return False

    def _parse_pl_card(self):
        card = self.soup.select_one("div.pl-card--document")
        authors = []
        if card:
            for a in card.select('a.pl-tag[href*="qa="]'):
                spans = a.find_all("span")
                name = ""
                for sp in reversed(spans):
                    if "pl-tag__icon" not in (sp.get("class") or []):
                        name = " ".join(sp.get_text(" ", strip=True).split())
                        if name:
                            break
                if not name:
                    name = (a.get("data-tippy-content") or "").strip()
                if name:
                    authors.append({
                        "name": name,
                        "affiliations": [],
                        "is_corresponding": None,
                    })
        if not authors:
            for m in self.soup.find_all("meta", attrs={"name": "citation_author"}):
                name = (m.get("content") or "").strip()
                if name:
                    authors.append({
                        "name": name,
                        "affiliations": [],
                        "is_corresponding": None,
                    })

        abstract = _pick_abstract_container(self.soup.select_one("#panel-abstract"))
        if not abstract and card:
            topline_el = card.select_one("div.pl-card__topline")
            topline = " ".join(topline_el.get_text(" ", strip=True).split()) if topline_el else ""
            has_journal = self.soup.find("meta", attrs={"name": "citation_journal_title"}) is not None
            # Standalone whole book (no "in:" chapter topline, no journal metadata)
            if not topline and not has_journal:
                abstract = _pick_abstract_container(self.soup.select_one("#panel-overview"))

        return {"authors": authors, "abstract": abstract}

    def _parse_inlibra_detail(self):
        authors = []
        for m in self.soup.find_all("meta", attrs={"name": "citation_author"}):
            name = (m.get("content") or "").strip()
            if name:
                authors.append({
                    "name": name,
                    "affiliations": [],
                    "is_corresponding": None,
                })
        abstract = None
        box = self.soup.select_one("div#ueber")
        if box:
            h = box.find(["h2", "h3", "h4"])
            label = " ".join(h.get_text(" ", strip=True).split()).lower() if h else ""
            if not label or "zusammenfassung" in label or "abstract" in label or "summary" in label:
                ps = [" ".join(p.get_text(" ", strip=True).split()) for p in box.find_all("p")]
                ps = [p for p in ps if p]
                if ps:
                    abstract = "\n".join(ps)
        return {"authors": authors, "abstract": abstract}

    def parse(self):
        if self._is_pl_card():
            return self._parse_pl_card()
        return self._parse_inlibra_detail()
