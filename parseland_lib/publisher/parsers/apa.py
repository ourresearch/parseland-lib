from parseland_lib import soup_index as _sx
from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser


class AOM(PublisherParser):
    parser_name = "academy_of_management"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url("aom.org")

    def authors_found(self):
        return _sx.find(self.soup, "div", class_="loa-wrapper")

    def parse(self):
        result_authors = []
        author_soup = _sx.find(self.soup, "div", class_="loa-wrapper")
        authors = _sx.find_all(author_soup, "div", class_="accordion-tabbed__tab-mobile")
        for author in authors:
            name = author.a.text.strip()

            affiliations = []
            affiliation_soup = _sx.find(author, "div", class_="author-info")
            if affiliation_soup:
                bottom_info = _sx.find(author, "div", class_="bottom-info")
                bottom_info.clear()
                affiliations.append(affiliation_soup.text.strip())

            result_authors.append(
                AuthorAffiliations(name=name, affiliations=affiliations)
            )

        return {"authors": result_authors, "abstract": self.parse_abstract_meta_tags()}
