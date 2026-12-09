from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser


# Centre Mersenne's article platform ("ptf"): its own journals (aif, alco, jep, jtnb ...), the Comptes Rendus of the
# Académie des sciences and Peer Community Journal (oxjob #3136). The byline links each author to the printed
# addresses by id (<a class="author_link">Name<span href="#aff_2"></span></a>) and the addresses sit in
# div.affiliation-authors (<span id="aff_2"><sup>2</sup>Department ..., Tilburg, The Netherlands</span>). The page has no
# citation_author_institution metas, so the generic parser read every author with no address.
class CentreMersenne(PublisherParser):
    parser_name = "centre_mersenne"

    def _byline(self):
        for byline in self.soup.select('div.article-author'):
            if self._author_links(byline):
                return byline
        return None

    @staticmethod
    def _author_links(byline):
        # the superscript links back to the address list are author_link anchors too, with href="#affiliation"
        return [a for a in byline.select('a.author_link') if not (a.get('href') or '').startswith('#')]

    def is_publisher_specific_parser(self):
        return self._byline() is not None and bool(
            self.soup.select_one('link[href*="/static/ptf/"], script[src*="/static/ptf/"], img[src*="/static/ptf/"]'))

    def authors_found(self):
        # only on the platform: elsewhere an 'article-author' block is someone else's markup
        return self.is_publisher_specific_parser()

    def _addresses(self, byline):
        block = byline.select_one('div.affiliation-authors') or self.soup.select_one('div.affiliation-authors')
        addresses = {}
        if block is None:
            return addresses
        for span in block.select('span[id^="aff_"]'):
            for sup in span.select('sup'):
                sup.extract()
            text = ' '.join(span.get_text(' ').split())
            if text:
                addresses.setdefault(span['id'], text)
        return addresses

    def parse_authors(self):
        byline = self._byline()
        if byline is None:
            return []
        addresses = self._addresses(byline)
        links = self._author_links(byline)
        authors = []
        for link in links:
            name = ' '.join(''.join(link.find_all(string=True, recursive=False)).split())
            affiliations = []
            for ref in link.select('span[href^="#aff_"]'):
                text = addresses.get(ref['href'][1:])
                if text and text not in affiliations:
                    affiliations.append(text)
            authors.append(AuthorAffiliations(name=name, affiliations=affiliations))
        # the page's own names, when its metas list the same number of people (they print the same strings today)
        metas = [m.get('content', '').strip() for m in self.soup.select('meta[name="citation_author"]')]
        if len(metas) == len(authors) and all(metas):
            for author, meta_name in zip(authors, metas):
                author.name = meta_name
        # the corresponding author: a person icon after the name ('Auteur correspondant'); a page with no icon says
        # nothing about who corresponds, so the flag stays None. The legend under the byline ('<icon> Corresponding
        # author', Peer Community Journal) repeats the icon after the last name: not a mark.
        marks = [i for i in byline.select('i.bi-person-fill') if not i.find_parent(class_='contrib-legend-item')]
        if marks:
            # by identity: bs4 tags compare equal by content, and two co-authors' links can print alike
            position = {id(link): i for i, link in enumerate(links)}
            mark_ids = {id(mark) for mark in marks}
            current = -1
            flags = [False] * len(authors)
            for tag in byline.find_all(['a', 'i']):
                if id(tag) in position:
                    current = position[id(tag)]
                elif id(tag) in mark_ids and current >= 0:
                    flags[current] = True
            for author, flag in zip(authors, flags):
                author.is_corresponding = flag
        return authors

    def parse(self):
        # the abstract exactly as the generic parser reads it, so this parser changes only the authors
        return {"authors": self.parse_authors(),
                "abstract": GenericPublisherParser(self.soup).parse().get("abstract")}
