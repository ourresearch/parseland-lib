from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


class NationalAcademyOfScience(PublisherParser):
    parser_name = "national_academy_of_science"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('pnas.org')

    def authors_found(self):
        return bool(_sx.select(self.soup, 
            'div[id*=author-popups] > div[class*=author-tooltip-]'))

    def parse_affiliations(self):
        affs = {}
        aff_tags = _sx.select(self.soup, '.affiliation-list address')
        for aff_tag in aff_tags:
            sup = _sx.find(aff_tag, 'sup').text.strip()
            _sx.find(aff_tag, 'sup').decompose()
            aff = aff_tag.text.strip()
            affs[sup] = aff
        return affs

    def parse_authors(self):
        author_tags = _sx.select(self.soup, 
            'div[id*=author-popups] > div[class*=author-tooltip-]')
        authors = []
        for author_tag in author_tags:
            name = _sx.select_one(author_tag, '.author-tooltip-name').text
            aff_tags = _sx.select(author_tag, '.author-affiliation')
            affs = []
            for aff_tag in aff_tags:
                _sx.select_one(aff_tag, '[class*=sup]').decompose()
                affs.append(aff_tag.text)
            is_corresponding = bool(
                _sx.select_one(author_tag, '.author-corresp-email-link'))
            author = {'name': name, 'affiliations': affs,
                      'is_corresponding': is_corresponding}
            authors.append(author)

        return authors

    def parse_abstract(self):
        if abs_tag := _sx.select_one(self.soup, 'div.abstract p'):
            return abs_tag.text
        return None

    def parse(self):
        return {'authors': self.parse_authors(),
                'abstract': self.parse_abstract()}
