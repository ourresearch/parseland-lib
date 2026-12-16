from parseland_lib import soup_index as _sx
import re

from bs4 import NavigableString

from parseland_lib.elements import Author, Affiliation
from parseland_lib.publisher.parsers.parser import PublisherParser


class SPIE(PublisherParser):
    parser_name = "spie"

    def is_publisher_specific_parser(self):
        link = _sx.find(self.soup, "a", class_="logo")
        return link and "spie.org" in link.get("href")

    def authors_found(self):
        return _sx.find(self.soup, id="affiliations")

    def parse(self):
        authors = self.get_authors()
        affiliations = self.get_affiliations()
        authors_affiliations = self.merge_authors_affiliations(authors, affiliations)
        return {
            "authors": authors_affiliations,
            "abstract": self.parse_abstract_meta_tags(),
        }

    def get_authors(self):
        authors = []
        author_soup = _sx.find(self.soup, id="affiliations")
        # find and remove orcid link
        links = _sx.find_all(author_soup, "a")
        for link in links:
            if "orcid.org" in link.get("href"):
                link.decompose()

        author_soup = _sx.find_all(author_soup.b, "sup")
        # the byline's citation_author tags, in the same order: a name the byline text does not give is read there
        meta_names = [tag.get("content", "").strip()
                      for tag in _sx.find_all(self.soup, "meta", attrs={"name": "citation_author"})]
        for i, author in enumerate(author_soup):
            # An author with an ORCID iD prints "Name<a orcid/>,<sup>": with the link gone the text before the mark is
            # two strings, and the one next to it is only ",". That author was read as "" and then dropped, which moved
            # every later author onto the previous one's affiliations (#2239 round 8c).
            texts = []
            node = author.previous_sibling
            while isinstance(node, NavigableString):
                texts.insert(0, str(node))
                node = node.previous_sibling
            name = re.sub(r"\s+", " ", "".join(texts)).strip(' ,')
            if not name and len(meta_names) == len(author_soup):
                name = meta_names[i]
            aff_ids_raw = author.text
            # The mark is a list of ids ("1,12"). Read it as ids, not characters: one character at a time turned "11"
            # into "1" and "1", giving every author numbered 10 or more the lines of 1-9 (#3545, 10.1117/12.3019090).
            # Any other mark ("*", a dagger) stays its own id, as before.
            aff_ids = re.findall(r"[0-9A-Za-z]+|[^\s,0-9A-Za-z]", aff_ids_raw)
            authors.append(Author(name=name, aff_ids=aff_ids, is_corresponding='*' in aff_ids_raw))
        return authors

    def get_affiliations(self):
        aff_soup = _sx.find(self.soup, id="affiliations")

        results = []
        if aff_soup:
            affiliations = _sx.find(aff_soup, "br").find_next_siblings("sup")
            for affiliation in affiliations:
                # affiliation id
                aff_id = affiliation.text.strip()
                affiliation.clear()

                # affiliation
                aff = affiliation.next_element.strip()
                results.append(Affiliation(organization=aff, aff_id=aff_id))
        return results

    test_cases = [
        {
            "doi": "10.1117/12.2602977",
            "result": {
                "authors": [
                    {
                        "name": "Le Li",
                        "affiliations": [
                            "Naval Univ. of Engineering (China)",
                        ],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Zhi-hao Ye",
                        "affiliations": ["Naval Univ. of Engineering (China)"],
                        "is_corresponding": None,
                    },
                    {
                        "name": "Yi-hui Xia",
                        "affiliations": [
                            "Naval Univ. of Engineering (China)",
                        ],
                        "is_corresponding": None,
                    },
                ],
                "abstract": "In order to suppress the torque ripple of five-phase induction motor after phase fault, based on the idea of order reduction and decoupling, space transformation matrices under different faults are constructed, and new rotation transformation matrices are established. The mathematical model and simulation system of five-phase induction motor under three different phase-missing faults are established. and the effective action time carrier type pwm are adopted at the same time, so that the motor can continue to run smoothly and without disturbance in the event of a fault.",
            },
        },
    ]
