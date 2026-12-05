from parseland_lib import soup_index as _sx
from bs4 import NavigableString

from parseland_lib.publisher.parsers.parser import PublisherParser


class CSJ(PublisherParser):
    parser_name = "chemical_society_of_japan"

    def is_publisher_specific_parser(self):
        return self.domain_in_meta_og_url('journal.csj.jp')

    def authors_found(self):
        return bool(_sx.select(self.soup, '[class*=ContribAuthor]'))

    def parse_affs(self):
        affs_tag = _sx.select_one(self.soup, 'div.affiliationsGroup')
        if not _sx.find(affs_tag, 'sup'):
            return affs_tag.text.strip()
        affs = {}
        current_num = None
        for tag in affs_tag.children:
            if tag.name == 'sup' and tag.text.strip().isdigit():
                current_num = tag.text.strip()
            elif isinstance(tag, NavigableString):
                affs[current_num] = tag.text.strip()
        return affs

    def parse_authors(self):
        authors_tag = _sx.select_one(self.soup, '[class*=ContribAuthor]')
        authors = []
        affs = self.parse_affs()
        for author_tag in _sx.select(authors_tag, '.contribDegrees'):
            name = _sx.select_one(author_tag, '.entryAuthor').text
            aff_nums = [tag.text.strip() for tag in _sx.select(author_tag, 'sup')]
            author_affs = [affs[num] for num in aff_nums if
                           num.isdigit()] if isinstance(affs, dict) else [affs]
            authors.append({'name': name,
                            'affiliations': author_affs,
                            'is_corresponding': '*' in aff_nums})
        return authors

    def parse_abstract(self):
        abs_tags = _sx.select(self.soup, '.abstractInFull')
        return '\n'.join([tag.text.strip() for tag in abs_tags])

    def parse(self):
        return {'authors': self.parse_authors(),
                'abstract': self.parse_abstract()}
