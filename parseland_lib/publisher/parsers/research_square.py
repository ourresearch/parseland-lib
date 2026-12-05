from parseland_lib import soup_index as _sx
import json
import re

from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser

_NEXT_DATA_RE = re.compile(rb'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def research_square_corresponding_names(lp_content):
    """Names Research Square flags as corresponding authors in the page's embedded Next.js data (oxjob #2153).

    Research Square's byline shows "A, B, and 4 more" until clicked; the expanded list and its "Corresponding author"
    label are drawn from `__NEXT_DATA__` -> props.pageProps.initialData.authors[], where each author carries
    `correspondingAuthor`. The old server-rendered `div.authors-expanded` block (ResearchSquare.parse) is on ~5% of
    stored pages (0 of 200 sampled pages whose work had no corresponding author), so the meta-tag parser wins and no
    one was marked. A list that flags every one of >= 2 authors
    is no mark. Returns [] unless the data is a 10.21203 Research Square article.
    """
    if isinstance(lp_content, str):
        lp_content = lp_content.encode("utf-8", "replace")
    m = _NEXT_DATA_RE.search(lp_content)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
        article = data["props"]["pageProps"]["initialData"]
        authors = article["authors"]
    except (ValueError, KeyError, TypeError):
        return []
    if not isinstance(authors, list) or not str(article.get("doi") or "").lower().startswith("10.21203/"):
        return []
    names = [(a.get("name") or "").strip() for a in authors
             if isinstance(a, dict) and a.get("correspondingAuthor") is True]
    names = [n for n in names if n]
    if len(authors) >= 2 and len(names) == len(authors):
        return []
    return names


class ResearchSquare(PublisherParser):
    parser_name = "research square"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url("researchsquare.com")

    def authors_found(self):
        return bool(_sx.select(self.soup, 'div.authors-expanded div.author'))

    def parse(self):
        results = []
        authors = []
        if author_section := _sx.find(self.soup, "div", class_="authors-expanded"):
            authors = _sx.find_all(author_section, "div", class_="author")
        for author in authors:
            name = _sx.find(author, "h5").text.strip()

            is_corresponding = (
                True if "corresponding author" in author.text.lower() else False
            )

            affiliations = []
            affiliations_soup = _sx.find_all(author, "h6")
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


def _research_square_article(lp_content):
    """props.pageProps.initialData of a 10.21203 Research Square article page, else None."""
    if isinstance(lp_content, str):
        lp_content = lp_content.encode("utf-8", "replace")
    m = _NEXT_DATA_RE.search(lp_content)
    if not m:
        return None
    try:
        article = json.loads(m.group(1))["props"]["pageProps"]["initialData"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(article, dict) or not str(article.get("doi") or "").lower().startswith("10.21203/"):
        return None
    return article


def _html_text(html):
    from bs4 import BeautifulSoup
    from parseland_lib.publisher.parsers.utils import squash
    return squash(BeautifulSoup(html, "lxml").get_text(" ")) if html else ""


def _abstract_from_html(html):
    """The record's abstract HTML as text: one line per paragraph, a structured abstract's <h2> heading run in
    ("Background: ...")."""
    from bs4 import BeautifulSoup
    from parseland_lib.publisher.parsers.utils import squash
    soup = BeautifulSoup(html, "lxml")
    lines, heading = [], None
    for block in soup.find_all(["h1", "h2", "h3", "h4", "p"]):
        if block.find_parent("p") is not None:
            continue
        text = re.sub(r"\s+([,.;:)])", r"\1", squash(block.get_text(" ")))
        if not text:
            continue
        if block.name != "p":
            heading = text.rstrip(":")
            continue
        lines.append(f"{heading}: {text}" if heading else text)
        heading = None
    if not lines:
        text = _html_text(html)
        return text or None
    return "\n".join(lines)


def _printed_on_page(lp_content, text):
    import html
    if isinstance(lp_content, bytes):
        lp_content = lp_content.decode("utf-8", "replace")
    page = _NEXT_DATA_RE.pattern.decode()
    page = re.sub(page, " ", lp_content, flags=re.S)
    page = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))
    return re.sub(r"\s+", " ", text)[:30] in page


def research_square_record(lp_content):
    """What a Research Square article's embedded Next.js data states (#2153 reads its corresponding marks): the
    abstract (manuscriptAbstract), each author's institution, and the reference list (the full text's "References"
    section, one <li> per entry). The page draws its abstract, author cards and references from this data; its meta
    description is cut."""
    article = _research_square_article(lp_content)
    if article is None:
        return {}
    record = {}
    if isinstance(article.get("manuscriptAbstract"), str) and (abstract := _abstract_from_html(
            article["manuscriptAbstract"])):
        record["abstract"] = abstract
    authors = article.get("authors")
    if isinstance(authors, list):
        record["affiliations"] = [
            ((a.get("name") or "").strip(), [a["institution"].strip()])
            for a in authors if isinstance(a, dict) and isinstance(a.get("institution"), str)
            and a["institution"].strip()]
    sections = article.get("fulltext")
    references = [s for s in sections if isinstance(s, dict) and str(s.get("header")).strip().lower() == "references"] \
        if isinstance(sections, list) else []
    if len(references) == 1 and isinstance(references[0].get("content"), str):
        from bs4 import BeautifulSoup
        content = BeautifulSoup(references[0]["content"], "lxml")
        lists = content.find_all(["ol", "ul"])
        texts = []
        if len(lists) == 1:
            texts = [re.sub(r"\s+([,.;:)])", r"\1", _html_text(str(li))) for li in lists[0].find_all("li")]
        elif not lists:
            # one numbered paragraph per entry ("<p>1 Doe, J. (2008). Title ...</p><p>2 ..."): the numbers run 1..n
            paragraphs = [re.sub(r"\s+([,.;:)])", r"\1", _html_text(str(p))) for p in content.find_all("p")]
            numbers = [re.match(r"^(\d{1,3})\.?\s+(?=\S)", t) for t in paragraphs]
            if len(paragraphs) >= 2 and all(numbers) and [int(m.group(1)) for m in numbers] == list(
                    range(1, len(paragraphs) + 1)):
                texts = [t[m.end():] for t, m in zip(paragraphs, numbers)]
        if texts:
            # only a list the page prints: on a page whose full text was cut, the data holds a list the page doesn't
            if texts and all(texts) and _printed_on_page(lp_content, texts[0]):
                record["references"] = texts
    declarations = [s for s in sections if isinstance(s, dict) and str(s.get("header")).strip().lower() == "declarations"] \
        if isinstance(sections, list) else []
    if len(declarations) == 1 and isinstance(declarations[0].get("content"), str):
        for key, text in _declared_statements(declarations[0]["content"]).items():
            if _printed_on_page(lp_content, text):
                record[key] = text
    return record


def _declared_statements(html):
    """{"acknowledgments": ..., "funding_statement": ...} from the Declarations section: each statement under its
    bold label paragraph ("<p><strong>Funding</strong></p><p>...</p>"), or run in after it ("<p><strong>Funding:
    </strong> ...</p>"), up to the next label."""
    from bs4 import BeautifulSoup
    from parseland_lib.back_matter import _key_for
    from parseland_lib.publisher.parsers.utils import squash
    out, key, parts = {}, None, []

    def close():
        if key and parts and key not in out:
            out[key] = "\n".join(parts)

    for block in BeautifulSoup(html, "lxml").find_all(["p", "h2", "h3", "h4"]):
        if block.find_parent(["p", "h2", "h3", "h4"]) is not None:
            continue
        text = squash(block.get_text(" "))
        first = next((c for c in block.children if not (isinstance(c, str) and not c.strip())), None)
        label = None
        if block.name != "p":
            label = text
        elif first is not None and not isinstance(first, str) and first.name in ("strong", "b"):
            label = squash(first.get_text(" "))
        if label is not None:
            close()
            key, parts = _key_for(label.rstrip(" :")), []
            rest = text[len(label):].lstrip(" :").strip() if text.startswith(label) else ""
            if key and rest:
                parts.append(rest)
            continue
        if key and text:
            parts.append(text)
    close()
    return out
