from parseland_lib import soup_index as _sx
from parseland_lib.publisher.parsers.parser import PublisherParser


_P_ABSTRACT = lambda tag: tag.name == 'p' and 'abstract' in tag.text.lower()  # noqa: E731


class Chicago(PublisherParser):
    parser_name = "university_of_chicago"

    def is_publisher_specific_parser(self):
        if self.domain_in_meta_og_url('journals.uchicago.edu'):
            return True
        if meta_tag := _sx.select_one(self.soup, 'meta[name=citation_publisher]'):
            return 'Theory of Computing' in meta_tag['content']

    def authors_found(self):
        return bool(_sx.select(self.soup, '.author-name') or _sx.select(self.soup, 'span#authornames'))

    def parse_authors_method_1(self):
        author_tags = _sx.select(self.soup, '.author-name')
        authors = []
        for tag in author_tags:
            name = tag.text
            affiliations = _sx.find_all(tag.next_sibling, lambda t: t.name == 'p' and bool(t.text) and not _sx.find(t, 'a'))
            authors.append({'name': name, 'affiliations': [aff.text for aff in affiliations],
                            'is_corresponding': None})
        return authors

    # Theory of Computing journal
    def parse_authors_method_2(self):
        authors = []
        author_tags = _sx.select(self.soup, 'span#authornames')
        for tag in author_tags:
            name = tag.text
            authors.append({'name': name, 'affiliations': [], 'is_corresponding': None})
        return authors

    def parse_abstract(self):
        if abs_tag := _sx.select_one(self.soup, '.abstractInFull'):
            return abs_tag.text

        elif abs_heading := _sx.find_where(self.soup, {'p'}.__contains__, _P_ABSTRACT, _P_ABSTRACT):
            if abs_heading.next_sibling.text.strip('\n '):
                return abs_heading.next_sibling.text.strip('\n ')
            else:
                return abs_heading.next_sibling.next_sibling.text.strip('\n ')
        return None

    def parse(self):
        authors = self.parse_authors_method_1()
        if not authors:
            authors = self.parse_authors_method_2()
        return {'authors': authors,
                'abstract': self.parse_abstract()}
