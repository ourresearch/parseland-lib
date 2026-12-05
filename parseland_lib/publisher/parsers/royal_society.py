from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


class RoyalSociety(PublisherParser):
    parser_name = "royal_society_publishing"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('royalsocietypublishing.org')

    def authors_found(self):
        return bool(_sx.select(self.soup, '[title="list of authors"] > div'))

    def parse_authors(self):
        author_tags = _sx.select(self.soup, '[title="list of authors"] > div')
        authors = []
        for author_tag in author_tags:
            name = _sx.select_one(author_tag, 'a span').text
            aff = None
            author_info_tag = _sx.select_one(author_tag, '.author-info')
            if aff_tag := _sx.find(author_info_tag, 
                lambda tag: tag.name == 'p' and ',' in tag.text):
                aff = aff_tag.text
            author = {'name': name,
                      'affiliations': [aff] if aff else [],
                      'is_corresponding': bool(_sx.select(author_tag, 'a[href*=email-protection]'))}
            authors.append(author)
        return authors

    def parse(self):
        return {'authors': self.parse_authors(),
                'abstract': self.parse_abstract()}

    def parse_abstract(self):
        return _sx.select_one(self.soup, '.abstractInFull').text
