import json
import re

from bs4 import BeautifulSoup

from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import squash

_NEXT_DATA_RE = re.compile(rb'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_WITHDRAWN_NOTICE_RE = re.compile(
    r"(?:this\s+preprint\s+(?:has\s+been|was|be)\s+withdrawn|withdrawn\s+this\s+preprint)",
    re.I,
)
_AFF_PREFIX_RE = re.compile(r"^\d+:\s*")
_VERSIONED_PDF_RE = re.compile(r"(?:https?://(?:www\.)?researchsquare\.com)?/article/[^/]+/v\d+\.pdf(?:\?|$)", re.I)


def _research_square_initial_data(lp_content):
    """Return props.pageProps.initialData dict from Research Square's embedded Next.js data, or None."""
    if isinstance(lp_content, str):
        lp_content = lp_content.encode("utf-8", "replace")
    m = _NEXT_DATA_RE.search(lp_content)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
        article = data["props"]["pageProps"]["initialData"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(article, dict):
        return None
    return article


def research_square_corresponding_names(lp_content):
    """Names Research Square flags as corresponding authors in the page's embedded Next.js data (oxjob #2153).

    Research Square's byline shows "A, B, and 4 more" until clicked; the expanded list and its "Corresponding author"
    label are drawn from `__NEXT_DATA__` -> props.pageProps.initialData.authors[], where each author carries
    `correspondingAuthor`. The old server-rendered `div.authors-expanded` block (ResearchSquare.parse) is on ~5% of
    stored pages (0 of 200 sampled pages whose work had no corresponding author), so the meta-tag parser wins and no
    one was marked. A list that flags every one of >= 2 authors
    is no mark. Returns [] unless the data is a 10.21203 Research Square article.
    """
    article = _research_square_initial_data(lp_content)
    if not article:
        return []
    authors = article.get("authors")
    if not isinstance(authors, list) or not str(article.get("doi") or "").lower().startswith("10.21203/"):
        return []
    names = [(a.get("name") or "").strip() for a in authors
             if isinstance(a, dict) and a.get("correspondingAuthor") is True]
    names = [n for n in names if n]
    if len(authors) >= 2 and len(names) == len(authors):
        return []
    return names


def research_square_affiliations(lp_content):
    """(name, [institution]) pairs from Research Square's __NEXT_DATA__ initialData.authors[]."""
    article = _research_square_initial_data(lp_content)
    if not article:
        return []
    authors = article.get("authors")
    if not isinstance(authors, list):
        return []
    pairs = []
    for a in authors:
        if not isinstance(a, dict):
            continue
        name = squash(a.get("name") or "")
        inst = _AFF_PREFIX_RE.sub("", squash(a.get("institution") or "")).strip()
        if name and inst:
            pairs.append((name, [inst]))
    return pairs


def research_square_abstract(lp_content):
    """Return (abstract_text, is_withdrawn) from Research Square's __NEXT_DATA__ initialData."""
    article = _research_square_initial_data(lp_content)
    if not article:
        return None, False
    raw_abs = article.get("manuscriptAbstract") or ""
    text = squash(BeautifulSoup(raw_abs, "lxml").get_text(" ")) if raw_abs else ""
    if article.get("isWithdrawnOrRetracted") is True or (text and _WITHDRAWN_NOTICE_RE.search(text)):
        return None, True
    fulltext = article.get("fulltext")
    if isinstance(fulltext, list) and len(fulltext) == 1 and isinstance(fulltext[0], dict):
        if _WITHDRAWN_NOTICE_RE.search(str(fulltext[0].get("content") or "")):
            return None, True
    return (text or None), False


def research_square_pdf(soup):
    """Versioned Download PDF link (/article/.../vN.pdf) on a Research Square page (preferred over latest.pdf)."""
    link = soup.find("a", href=_VERSIONED_PDF_RE)
    if link is None:
        return None
    href = (link.get("href") or "").strip()
    if href.startswith("/"):
        return "https://www.researchsquare.com" + href
    return href or None


class ResearchSquare(PublisherParser):
    parser_name = "research square"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url("researchsquare.com")

    def authors_found(self):
        return bool(self.soup.select('div.authors-expanded div.author'))

    def parse(self):
        results = []
        authors = []
        if author_section := self.soup.find("div", class_="authors-expanded"):
            authors = author_section.findAll("div", class_="author")
        for author in authors:
            name = author.find("h5").text.strip()

            is_corresponding = (
                True if "corresponding author" in author.text.lower() else False
            )

            affiliations = []
            affiliations_soup = author.findAll("h6")
            for aff in affiliations_soup:
                if "corresponding" in aff.text.lower():
                    break
                affiliations.append(aff.text)

            results.append(
                AuthorAffiliations(
                    name=name,
                    affiliations=affiliations,
                    is_corresponding=is_corresponding,
                )
            )
        return results

    test_cases = [
        {
            "doi": "10.21203/rs.3.rs-725749/v1",
            "result": [
                {
                    "name": "Bo WenBo",
                    "affiliations": [
                        "College of Electrical and Mechanical Engineering"
                    ],
                    "is_corresponding": True,
                },
                {
                    "name": "Chao-Qing Dai",
                    "affiliations": [
                        "College of Optical,Mechanical and Electrical Engineering,Zhejiang A&F University"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Yue-Yue Wang",
                    "affiliations": [
                        "College of Optical,Mechanical and Engineering,Zhejiang A&F University,Lin'an 311300,China"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Peng-Fei Li",
                    "affiliations": [
                        "Department of Physics, Taiyuan Normal University"
                    ],
                    "is_corresponding": False,
                },
            ],
        },
    ]
