import copy
import re

from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser


# Centre Mersenne's article platform ("ptf"): its own journals (aif, alco, jep, jtnb ...), the Comptes Rendus of the
# Académie des sciences and Peer Community Journal (oxjob #3136). The byline links each author to the printed
# addresses by id (<a class="author_link">Name<span href="#aff_2"></span></a>) and the addresses sit in the byline's own
# div.affiliation-authors (<span id="aff_2"><sup>2</sup>Department ..., Tilburg, The Netherlands</span>). The page has no
# citation_author_institution metas, so the generic parser read every author with no address.
# Claims only an article page: one byline with author links, a citation_doi meta and the platform's /static/ptf/ assets.
class CentreMersenne(PublisherParser):
    parser_name = "centre_mersenne"

    @staticmethod
    def _author_links(byline):
        # the superscript links back to the address list are author_link anchors too, with href="#affiliation"
        return [a for a in byline.select('a.author_link')
                if not re.match(r'(#|mailto:|https?://(www\.)?orcid\.org)', (a.get('href') or '').strip())]

    def _byline(self):
        bylines = [b for b in self.soup.select('div.article-author') if self._author_links(b)]
        # one article: a listing (an issue's table of contents) has a byline per article
        return bylines[0] if len(bylines) == 1 else None

    def is_publisher_specific_parser(self):
        return (self._byline() is not None
                and bool(self.soup.select_one('meta[name="citation_doi"]'))
                and bool(self.soup.select_one(
                    'link[href*="/static/ptf/"], script[src*="/static/ptf/"], img[src*="/static/ptf/"]')))

    def authors_found(self):
        # only on the platform: elsewhere an 'article-author' block is someone else's markup
        return self.is_publisher_specific_parser()

    @staticmethod
    def _addresses(byline):
        # the byline's own address list only: ids like aff_1 mean nothing outside it
        block = byline.select_one('div.affiliation-authors')
        addresses = {}
        if block is None:
            return addresses
        for span in block.select('span[id^="aff_"]'):
            span = copy.copy(span)  # a detached copy: the page the other readers see stays as it is
            first = next((c for c in span.children if not (isinstance(c, str) and not c.strip())), None)
            if getattr(first, 'name', None) == 'sup' and re.fullmatch(r'\W*\d+\W*', first.get_text()):
                first.extract()  # the leading number only: 'Paris 5<sup>e</sup>' keeps its ordinal
            for br in span.select('br'):
                br.replace_with(' ')
            text = ' '.join(span.get_text('').split())
            if not text:
                continue
            if span['id'] in addresses and addresses[span['id']] != text:
                return {}  # one id, two addresses: no way to tell which one an author means
            addresses[span['id']] = text
        return addresses

    @staticmethod
    def _is_mark(tag):
        # the corresponding author's icon, titled 'Corresponding author' in every template seen: <i class="bi-person-fill">
        # on current pages, <span class="glyphicon-user"> or <i class="bi-envelope-fill"> on pages stored before the
        # template changed (older Peer Community Journal pages: main's generic reader flagged that author from the page's
        # 'Corresponding author(s):' line, so a parser that missed the icon lost them). The byline's other icons (home,
        # caret, hash) carry no title. An icon never holds a link: a titled span around an author's link is no mark.
        if tag.find('a') is not None:
            return False
        title = ' '.join((tag.get('title') or '').split()).lower()
        return (tag.name == 'i' and 'bi-person-fill' in (tag.get('class') or [])) or (
            tag.name in ('i', 'span') and title in ('corresponding author', 'auteur correspondant'))

    @staticmethod
    def _name(link):
        link = copy.copy(link)
        for tag in link.select('span[href^="#aff_"], sup'):
            tag.decompose()
        return ' '.join(link.get_text(' ').split())

    def parse_authors(self):
        byline = self._byline()
        if byline is None:
            return []
        addresses = self._addresses(byline)
        links = self._author_links(byline)
        authors = []
        for link in links:
            affiliations = []
            for ref in link.select('span[href^="#aff_"]'):
                text = addresses.get(ref['href'][1:])
                if text and text not in affiliations:
                    affiliations.append(text)
            authors.append(AuthorAffiliations(name=self._name(link), affiliations=affiliations))
        if any(not a.name for a in authors):
            return []  # a seat with no name can't be paired with the record's author: the generic parser reads the page
        # the corresponding author: a person icon after the name ('Auteur correspondant'), in the name list itself. The
        # address list and the legend under it ('<icon> Corresponding author', Peer Community Journal) hold icons too:
        # not marks. A page with no mark says nothing about who corresponds, so the flags stay None.
        position = {id(link): i for i, link in enumerate(links)}  # by identity: bs4 tags compare equal by content
        current = -1
        flags = [False] * len(authors)
        not_byline = ['affiliation-authors', 'collapse', 'contrib-legend-item']
        for tag in byline.find_all(['a', 'i', 'span']):
            if tag.find_parent('p') or tag.find_parent(class_=not_byline) or set(tag.get('class') or []) & set(not_byline):
                continue
            if id(tag) in position:
                current = position[id(tag)]
            elif self._is_mark(tag) and current >= 0:
                flags[current] = True
        if any(flags):
            for author, flag in zip(authors, flags):
                author.is_corresponding = flag
        return authors

    def parse(self):
        # the abstract exactly as the generic parser reads it, so this parser changes only the authors
        return {"authors": self.parse_authors(),
                "abstract": GenericPublisherParser(self.soup).parse().get("abstract")}
