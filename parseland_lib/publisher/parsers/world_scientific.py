import re

from parseland_lib import soup_index as _sx
from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser


_LABEL = re.compile(r"\W*(?:correspond(?:ing|ence) authors?|authors? for correspondence|correspond(?:ence|ing) to)\b",
                    re.I)
_NOT_AFF = re.compile(r"\W*(?:e-?mail|search for more papers|tel\b|fax\b)", re.I)


class WorldScientific(PublisherParser):
    parser_name = "world_scientific"
    # its cards are the byline: an author whose card names no institution has none (not the ORCID line the generic
    # Atypon readers take for one)
    prefer_publisher_authors_over_generic = True

    def is_publisher_specific_parser(self):
        if pub_name_tag := self.soup.select_one("meta[name='dc.Publisher']"):
            if 'World Scientific' in pub_name_tag.get('content', ''):
                return True
        # pages with no dc.Publisher tag: the site's own Atypon context
        context = self.soup.select_one('meta[name="pbContext"]')
        return context is not None and "wspc-site" in (context.get("content") or "")

    def authors_found(self):
        return _sx.find(self.soup, "div", class_="loa-wrapper")

    def parse_authors(self):
        """One author per byline accordion tab: the name from its link, the affiliations from the info card's plain
        paragraphs (not the author-type line, the ORCID line, the e-mail link, the "Corresponding author." /
        "Correspondence author" label or the "Search for more papers" footer). The corresponding author is the one
        whose name link carries the envelope icon (icon-Email), or whose card has the label. Reads without changing
        the soup: other readers use the same cards."""
        result_authors = []
        author_soup = self.soup.find("div", class_="loa-wrapper")
        for author in author_soup.find_all("div", class_="accordion-tabbed__tab-mobile"):
            name_tag = author.select_one("a.author-name") or author.a
            if name_tag is None:
                continue
            name = re.sub(r"\s+", " ", name_tag.get_text(" ")).strip()
            affiliations, corresponding = [], name_tag.select_one("i.icon-Email") is not None
            info = author.find("div", class_="author-info")
            for para in info.find_all("p") if info else []:
                if set(para.get("class") or []) & {"author-type", "orcid-account"} or para.find_parent(
                        "div", class_="bottom-info"):
                    continue
                text = re.sub(r"\s+", " ", para.get_text(" ")).strip()
                if _LABEL.match(text):
                    corresponding = True
                    continue
                if len(text) <= 3 or para.select_one('a[href*="email-protection"], a[href^="mailto:"]') or \
                        _NOT_AFF.match(text):
                    continue
                affiliations.append(text)
            result_authors.append(AuthorAffiliations(name=name, affiliations=affiliations,
                                                     is_corresponding=corresponding))
        return result_authors

    def parse_abstract(self):
        if abs_tag := _sx.select_one(self.soup, '.abstractInFull'):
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
