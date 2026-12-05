from parseland_lib import soup_index as _sx
from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser


# American Association for the Advancement of Science
class AAAS(PublisherParser):
    def authors_found(self):
        return bool(_sx.select(self.soup, 'div[property=author]'))

    parser_name = "aaas"

    def is_publisher_specific_parser(self):
        return self.domain_in_canonical_link('science.org')

    def parse_authors(self):
        author_tags = self.soup.select('div[property=author]:has(span)')
        # the byline's notes: "*" links the corresponding-author note (#cor1), "†" an equal-contribution note
        # (#afn1); a page whose marks link a #cor note marks by that link alone
        by_note = any(tag.select_one('sup a[href^="#cor"]') for tag in author_tags)
        authors = []
        for tag in author_tags:
            given_name = _sx.select_one(tag, 'span[property=givenName]').text
            family_name = _sx.select_one(tag, 'span[property=familyName]').text
            name = f'{given_name} {family_name}'
            is_corresponding = bool(tag.select_one('sup a[href^="#cor"]')) if by_note else bool(tag.sup)
            affiliations_tags = tag.select('div[property=affiliation]')
            affiliations = [aff_tag.text for aff_tag in affiliations_tags]
            authors.append(
                AuthorAffiliations(name=name, is_corresponding=is_corresponding,
                                   affiliations=affiliations))
        # no mark: the authors whose cards print an e-mail address, when some do and others don't
        if authors and not any(a.is_corresponding for a in authors):
            emailed = [bool(tag.select_one('a[property="email"]')) for tag in author_tags]
            if any(emailed) and not all(emailed):
                for author, has_email in zip(authors, emailed):
                    author.is_corresponding = has_email
        return authors

    def parse_abstract(self):
        abstract_tag = _sx.select_one(self.soup, 'section#abstract div')
        return abstract_tag.text if abstract_tag else None

    def parse(self):
        return {"authors": self.parse_authors(),
                "abstract": self.parse_abstract()}
