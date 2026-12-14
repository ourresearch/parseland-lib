"""APA PsycNET record pages (psycnet.apa.org, an Angular app): the stored page prints no byline and no meta tags, only
the record's APA citation ("Vanzela, A. S., Silva, A. C., & Vedana, K. G. G. (2025). Title ...") in div.citation and
its abstract in div.abstract (PsycInfo) or, under a "Description" heading, in div.summary (PsycTests). The authors are
the citation's, each "Family, I. I." read as "I. I. Family"."""
import re

from parseland_lib.publisher.parsers.utils import squash

_INITIALS = re.compile(r"^(?:[A-Za-zÀ-ÿ]{1,2}\.(?:\s*-\s*|\s+)?)+$")
_YEAR = re.compile(r"\s*\((?:\d{4}[a-z]?|n\.d\.)(?:,[^)]*)?\)\.")


def is_psycnet_record(soup, lp_content):
    return soup.select_one("div.citation") is not None and soup.select_one("pt-details, doi-landing") is not None


def _citation_names(text):
    m = _YEAR.search(text)
    if not m:
        return []
    part = re.sub(r"\s*&\s*", " ", text[:m.start()]).strip(" ,")
    tokens = [t.strip() for t in re.split(r",\s+", part)]
    if len(tokens) < 2 or len(tokens) % 2:
        return []
    names = []
    for family, initials in zip(tokens[::2], tokens[1::2]):
        if not _INITIALS.match(initials) or not re.search(r"[^\W\d_]{2}", family) or len(family.split()) > 4:
            return []
        names.append(f"{initials} {family}")
    return names


def psycnet_authors(soup):
    citation = soup.select_one("div.citation")
    return _citation_names(squash(citation.get_text(" "))) if citation is not None else []


def psycnet_fulltext_affiliations(soup):
    """(name, [affiliations]) from a PsycNET full-text page's author table (table.articleAuthorAffs: one row per author,
    td.affAuthorName and a list of affiliations), oxjob #3447. The record page has no such table."""
    pairs = []
    for row in soup.select("table.articleAuthorAffs tbody tr"):
        cell = row.select_one("td.affAuthorName")
        name = squash(cell.get_text(" ")) if cell is not None else ""
        if name:
            pairs.append((name, [t for li in row.select("li") if (t := squash(li.get_text(" ")))]))
    return pairs


def psycnet_abstract(soup):
    block = soup.select_one("div.abstract") or soup.select_one("div.summary")
    if block is None:
        return None
    text = "\n".join(t for p in block.find_all("p") if (t := squash(p.get_text(" "))))
    return text if len(text) > 100 else None
