import re

from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser, _WS_CORRESPONDING, world_scientific_abstract

_WS_SKIP_AFF = re.compile(
    r"^(?:e-?mail(?:\s+address)?\s*:|correspond(?:ing|ence)\b|author\s+for\s+correspondence|"
    r"on\s+behalf\s+of\b|search\s+for\s+more\s+papers|https?://orcid\.org/|"
    r"present\s+address\s*:|current\s+address\s*:)",
    re.I,
)
_WS_CORR_TEXT = re.compile(
    r"^(?:correspond(?:ing|ence)\s+author\b|author\s+for\s+correspondence\b|correspondence\s+to\b)",
    re.I,
)


class WorldScientific(PublisherParser):
    parser_name = "world_scientific"
    prefer_publisher_authors_over_generic = True

    def is_publisher_specific_parser(self):
        if pub_name_tag := self.soup.select_one("meta[name='dc.Publisher']"):
            if 'World Scientific' in (pub_name_tag.get('content') or ''):
                return True
        if ctx := self.soup.select_one("meta[name='pbContext']"):
            if 'wspc-site' in (ctx.get('content') or ''):
                return True
        return False

    def authors_found(self):
        return self.soup.find("div", class_="loa-wrapper")

    def parse_authors(self):
        result_authors = []
        author_soup = self.soup.find("div", class_="loa-wrapper")
        authors = author_soup.findAll("div", class_="accordion-tabbed__tab-mobile")
        has_text_corr = False
        icon_flags = []
        for author in authors:
            name_tag = author.select_one("a.author-name") or author.find("a")
            name = (name_tag.get("title") or name_tag.get_text(" ", strip=True)) if name_tag else ""
            name = re.sub(r"\s+", " ", name).strip(" *†‡§,;")

            affiliations = []
            is_corr = False
            affiliation_soup = author.find("div", class_="author-info")
            if affiliation_soup:
                for p in affiliation_soup.find_all("p"):
                    if p.find_parent("div", class_="bottom-info"):
                        continue
                    classes = set(p.get("class") or [])
                    if classes & {"author-type", "orcid-account"}:
                        continue
                    txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
                    if not txt or len(txt) <= 3:
                        continue
                    if _WS_CORRESPONDING.match(txt) or _WS_CORR_TEXT.match(txt):
                        is_corr = True
                        has_text_corr = True
                        continue
                    if _WS_SKIP_AFF.match(txt) or "orcid.org/" in txt.lower():
                        continue
                    affiliations.append(txt)

            icon_flags.append(bool(author.select_one("i.icon-Email, .icon-Email")))
            result_authors.append(
                AuthorAffiliations(
                    name=name,
                    affiliations=affiliations,
                    is_corresponding=True if is_corr else None,
                )
            )
        # Fall back to envelope icon (.icon-Email) when no card prints a correspondence note,
        # unless every author of >= 2 carries the icon.
        if not has_text_corr and any(icon_flags) and not (len(icon_flags) >= 2 and all(icon_flags)):
            for a, flag in zip(result_authors, icon_flags):
                if flag:
                    a.is_corresponding = True
        if any(a.is_corresponding for a in result_authors):
            for a in result_authors:
                if not a.is_corresponding:
                    a.is_corresponding = False
        return result_authors

    def parse_abstract(self):
        if ws_abs := world_scientific_abstract(self.soup):
            return ws_abs
        if self.soup.select_one("meta[name='pbContext'][content*='wspc-site']"):
            return None
        if abs_tag := self.soup.select_one('.abstractInFull'):
            return abs_tag.text
        return None

    def parse(self):

        return {"authors": self.parse_authors(),
                "abstract": self.parse_abstract()}

    test_cases = [
        {
            "doi": "10.5465/AMBPP.2021.16285abstract",
            "result": {
                "authors": [
                    {
                        "name": "Paula Maria Infantes Sanchez",
                        "affiliations": [
                            "ESADE Business School",
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Bartolome Pascual-Fuster",
                        "affiliations": ["U. de les Illes Balears"],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "This study explores the cascading effect of board gender diversity within business groups. In particular, we empirically test whether board gender diversity in headquarters is positively associated with board gender diversity in lower layers of hierarchical business groups. We, moreover, analyze the empowerment of women directors in the boardroom, and we moderate by some business groups characteristics that may impact the influence of headquarters. We find a positive relationship between board gender diversity in headquarters and affiliates. This suggests that the existence of women at the top stimulates gender diversity in affiliates, and that this finding is influenced by several business group characteristics. However, the presence of women in board executive positions is not associated with an increase in gender diversity across business groups’ affiliates.",
            },
        },
    ]
