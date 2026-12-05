from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


class ASM(PublisherParser):
    parser_name = "american_science_for_microbiology"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('journals.asm.org')

    def authors_found(self):
        return bool(_sx.select(self.soup, "[property=author]"))

    def parse_authors(self):
        authors = {}
        author_tags = _sx.select(self.soup, "[property=author]")
        for author_tag in author_tags:
            given_name = _sx.select_one(author_tag, '[property=givenName]').text
            family_name = _sx.select_one(author_tag, '[property=familyName]').text
            name = f'{given_name} {family_name}'
            affs = [tag.text for tag in (_sx.select(author_tag, '[property=organization]') or _sx.select(author_tag, '[property=affiliation]'))]
            author = {'name': name, 'affiliations': affs, 'is_corresponding': bool(_sx.select(author_tag, 'a[href*=email-protection]'))}
            if name not in authors or (not authors[name]['affiliations'] and author['affiliations']):
                authors[name] = author
        return list(authors.values())

    def parse_abstract(self):
        return _sx.select_one(self.soup, 'section#abstract [role=paragraph]').text

    def parse(self):
        return {'authors': self.parse_authors(), 'abstract': self.parse_abstract()}