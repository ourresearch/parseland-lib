from parseland_lib import soup_index as _sx
import re

from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import is_h_name, is_h_tag, remove_parents


class Sage(PublisherParser):
    parser_name = "Sage"

    def is_publisher_specific_parser(self):
        return (
            self.domain_in_meta_og_url("journals.sagepub.com")
            or self.domain_in_canonical_link("journals.sagepub.com")
            or self.domain_in_meta_og_url("sk.sagepub.com")
            or self.domain_in_canonical_link("sk.sagepub.com")
        )

    def authors_found(self):
        return any([_sx.find(self.soup, "div", class_="authors"),
                    _sx.select(self.soup, 'section.core-authors'),
                    _sx.select(self.soup, 'div.author.name'),
                    self._parse_sage_knowledge_authors()])

    def parse_abstract(self):
        if abs_header := _sx.find_where(self.soup, is_h_name, lambda tag: tag.text.strip().lower() == 'abstract', lambda tag: is_h_tag(tag) and tag.text.strip().lower() == 'abstract'):
            if abs_tags := abs_header.find_next_siblings(
                    lambda tag: len(tag.text) > 100):
                return '\n'.join([abs_tag.text.strip() for abs_tag in abs_tags])
        selectors = ['section#abstract div', '.abstractInFull']
        for selector in selectors:
            if abs_tag := _sx.select_one(self.soup, selector):
                return abs_tag.text.strip()

        if abs_tag := _sx.select_one(self.soup, 
                'section[property="abstract"], section[role="doc-abstract"], '
                'div[property="abstract"], div[role="doc-abstract"]'):
            paragraphs = [
                tag.get_text(" ", strip=True)
                for tag in _sx.select(abs_tag, '[role="paragraph"], p')
                if tag.get_text(" ", strip=True)
            ]
            if paragraphs:
                return '\n'.join(paragraphs)

            text = abs_tag.get_text(" ", strip=True)
            if text and len(text) > 100:
                return text

        return None

    def _make_affiliations_list(self):
        affs = []
        aff_tags = _sx.select(self.soup, 'div.artice-info-affiliation')
        for i, aff_tag in enumerate(aff_tags):
            if aff_tag.sup:
                aff_tag.sup.decompose()
            name = aff_tag.text.strip()
            affs.append(name)
        return affs

    def _parse_sup_affiliations(self, author_tag):
        affiliations = []
        affs = self._make_affiliations_list()
        aff_sups = _sx.find_all(author_tag, 
            lambda
                tag: tag.name == 'sup' and tag.text.strip().isnumeric())
        # if aff_sups:
        #     if len(author_tags) == 1:
        #         affiliations.extend(affs)
        #     else:
        for aff_sup in aff_sups:
            affiliations.append(
                affs[int(aff_sup.text.strip()) - 1])
        return affiliations

    def parse_authors_1(self):
        author_tags = _sx.select(self.soup, 'div.author.name .contribDegrees')
        authors = []
        for a_tag in author_tags:
            affiliations = []
            is_corresponding = None
            name = _sx.select_one(a_tag, '.entryAuthor').text.strip()
            if a_tag.sup:
                affiliations.extend(self._parse_sup_affiliations(a_tag))
            else:
                if 'no-aff' in a_tag['class']:
                    aff_tags = []
                    for tag in a_tag.find_next_siblings():
                        if 'artice-info-affiliation' not in tag.get('class', ''):
                            break
                        aff_tags.append(tag)
                else:
                    aff_tags = _sx.select(a_tag, '.artice-info-affiliation')

                for aff in aff_tags:
                    affiliations.append(aff.text)

            if not affiliations:
                affiliations = self._parse_sup_affiliations(a_tag)

            authors.append({'name': name, 'affiliations': affiliations,
                            'is_corresponding': is_corresponding})

        found = lambda tag: 'corresponding author' in tag.text.lower()  # noqa: E731
        corresponding_tags = _sx.find_all_where_text(self.soup, 'corresponding author', True, found, found)
        corresponding_tags = remove_parents(corresponding_tags)
        corresponding_text = '\n'.join([tag.text for tag in corresponding_tags])
        if corresponding_text:
            for author in authors:
                if author['name'] in corresponding_text:
                    author['is_corresponding'] = True
                else:
                    author['is_corresponding'] = False
        return authors

    def _parse_affiliations_from_notes(self):
        """Extract author affiliations from the Notes section.

        Some SAGE pages have affiliations in a Notes section like:
        "Nawar N. Chaker is Assistant Professor of Marketing, E.J. Ourso
        College of Business, Louisiana State University, USA (email: ...)"

        Multiple authors may be in one text block, separated by "). "

        Returns dict mapping author names to affiliation strings.
        """
        affs_by_author = {}
        notes_section = _sx.select_one(self.soup, 'section.core-authors-notes')
        if not notes_section:
            return affs_by_author

        text = notes_section.get_text()

        # Split on "). " to separate multiple authors in one block
        # Pattern: "Name is Title, Affiliation (email: xyz). NextName is ..."
        author_blocks = re.split(r'\)\.\s+(?=[A-Z])', text)

        for block in author_blocks:
            # Pattern: "Name is Title, Affiliation (email: ...)"
            if ' is ' in block:
                parts = block.split(' is ', 1)
                if len(parts) == 2:
                    name = parts[0].strip()
                    # Clean up name - remove "Notes" prefix if present
                    if name.startswith('Notes'):
                        name = name[5:].strip()
                    rest = parts[1]
                    # Remove email and everything after
                    if '(email' in rest.lower():
                        rest = re.split(r'\s*\(email', rest, flags=re.I)[0]
                    # The affiliation is what remains
                    affiliation = rest.strip().rstrip('.')
                    if affiliation and name:
                        affs_by_author[name] = affiliation

        return affs_by_author

    @staticmethod
    def _emails_in(tag):
        """Lower-cased addresses in a tag; Cloudflare-protected ones decoded (a key byte in hex, then the address
        XORed with it). The link's fragment holds the whole address; the span only the part that looked like one
        ("decc" + span "les@lsi.fsu.edu")."""
        found = set()
        coded = [cf['data-cfemail'] for cf in _sx.select(tag, '[data-cfemail]')]
        coded += [a['href'].split('#', 1)[1] for a in _sx.select(tag, 'a[href*="email-protection#"]')]
        for value in coded:
            try:
                data = bytes.fromhex(value)
                found.add(''.join(chr(b ^ data[0]) for b in data[1:]).lower())
            except (ValueError, IndexError):
                pass
        found.update(m.lower() for m in re.findall(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', tag.get_text(' ')))
        return found

    def _core_corresponding_flags(self, author_tags, names):
        """Corresponding flags for the core template's author blocks (oxjob #2288).

        An e-mail in an author's block is not a mark when every author shows one: many journals print each author's
        e-mail in the affiliation, AMA journals give every author an "(e-mail: ...)" note, and the template copies
        one author's note e-mail into every co-author's ``div.core-email``. The mark is the correspondence note in
        ``section.core-authors-notes``: the authors it names, else the authors whose own e-mail it gives. Without
        such a note, an e-mail on some authors still marks them. A note on every author marks everyone only when it
        says so ("Corresponding author: ..."); otherwise no one is marked (#1791 label-v1).
        """
        emailed = [bool(_sx.select_one(tag, 'a[property=email]')) for tag in author_tags]
        if len(author_tags) < 2:
            return emailed
        notes = [note for section in _sx.select(self.soup, 'section.core-authors-notes')
                 for note in _sx.find_all(section, recursive=False)
                 if note.name != 'h4' and (note.get('id', '').startswith('corresp')
                                           or 'correspond' in note.get_text().lower()
                                           or self._emails_in(note))]
        notes_text = re.sub(r'\s+', ' ', ' '.join(note.get_text(' ') for note in notes)).lower()
        # shortcut: the byline's full name as written; a note that shortens it ("G. Voulgaris") falls to the e-mails
        names = [re.sub(r'\s+', ' ', name).strip().lower() for name in names]
        named = [bool(name) and name in notes_text for name in names]
        note_emails = set().union(*(self._emails_in(note) for note in notes))
        by_email = [bool(note_emails & self._emails_in(tag)) for tag in author_tags]
        core_email = [bool(_sx.select_one(tag, 'div.core-email')) for tag in author_tags]
        for flags in (named, by_email, core_email, emailed):
            if any(flags) and not all(flags):
                return flags
        if 'correspond' in notes_text and (all(named) or all(by_email)):
            return [True] * len(author_tags)
        return [False] * len(author_tags)

    def parse_authors_2(self):
        author_tags = _sx.select(self.soup, 
            'section.core-authors div[typeof=Person]')
        authors = []
        plain_names = []
        for author_tag in author_tags:
            given_name = _sx.select_one(author_tag, 
                'span[property=givenName]').text
            family_name = _sx.select_one(author_tag, 
                'span[property=familyName]').text
            name = f'{given_name} {family_name}'
            plain_names.append(name)
            if hon_suffix_tag := _sx.select_one(author_tag, 
                    'span[property=honorificSuffix]'):
                hon_suffix = hon_suffix_tag.text
                name += ', ' + hon_suffix
            aff_tags = _sx.select(author_tag, '[property=affiliation]')
            affs = [aff_tag.text for aff_tag in aff_tags]
            authors.append({'name': name, 'affiliations': affs,
                            'is_corresponding': None})
        for author, flag in zip(authors, self._core_corresponding_flags(author_tags, plain_names)):
            author['is_corresponding'] = flag

        # If no affiliations found, try extracting from Notes section
        if authors and not any(a['affiliations'] for a in authors):
            notes_affs = self._parse_affiliations_from_notes()
            if notes_affs:
                for author in authors:
                    # Try to match author name to notes
                    for notes_name, aff in notes_affs.items():
                        # Check if author name matches (may be partial match)
                        if (author['name'] in notes_name or
                                notes_name in author['name'] or
                                author['name'].split()[-1] in notes_name):
                            author['affiliations'] = [aff]
                            break

        return authors

    def parse_authors_3(self):
        results = []
        if author_section := _sx.select_one(self.soup, '.authors'):
            author_soup = _sx.find_all(author_section, "div", class_="authorLayer")
        else:
            return results
        corresponding_text = self.get_corresponding_text()
        for author in author_soup:
            name = _sx.find(author, "a", class_="entryAuthor").text.strip()
            if (
                    corresponding_text
                    and name.lower() in corresponding_text
                    and "corresponding" in corresponding_text
            ):
                is_corresponding = True
            elif corresponding_text:
                is_corresponding = False
            else:
                is_corresponding = None

            affiliations = []

            # method 1
            affiliation_breaks = _sx.find_all(author, "div", class_="aff-newLine")
            for aff_break in affiliation_breaks:
                affiliations.append(aff_break.next_sibling)

            # method 2
            if not affiliations:
                section_div = _sx.find(author, "div", class_="author-section-div")
                if section_div:
                    affiliation = section_div.next_element
                    if isinstance(affiliation, str):
                        affiliations.append(affiliation)

            results.append(
                {
                    "name": name.strip(),
                    "affiliations": affiliations,
                    "is_corresponding": is_corresponding,
                }
            )
        return results

    @staticmethod
    def _split_sage_knowledge_names(text):
        text = re.sub(r"\s+", " ", text or "").strip(" :;,.")
        if not text:
            return []
        parts = re.split(r"\s+(?:&|and)\s+|;", text)
        return [part.strip(" :;,.") for part in parts if part.strip(" :;,.")]

    def _parse_sage_knowledge_authors(self):
        """Extract SAGE Knowledge chapter contributors from metadata rows.

        SAGE Knowledge pages (sk.sagepub.com) expose chapter contributors in
        ``.chapter-info .meta-list`` rows such as ``By: Jane Doe`` or
        ``Edited by: Jane Doe`` rather than the journal byline structures.
        """
        rows_by_label = {}
        for row in _sx.select(self.soup, ".chapter-info .meta-list li"):
            title = _sx.select_one(row, "strong.title")
            if not title:
                continue
            label = title.get_text(" ", strip=True).lower().rstrip(":")
            if label not in {"by", "edited by"}:
                continue

            link_names = [
                tag.get_text(" ", strip=True)
                for tag in _sx.select(row, 
                    ".book-metadata-author a, a.bioIDLink, [class*=author] a"
                )
                if tag.get_text(" ", strip=True)
            ]
            if link_names:
                rows_by_label.setdefault(label, []).extend(link_names)
                continue

            names_text = row.get_text(" ", strip=True)
            names_text = re.sub(
                rf"^{re.escape(title.get_text(' ', strip=True))}\s*",
                "",
                names_text,
            )
            rows_by_label.setdefault(label, []).extend(
                self._split_sage_knowledge_names(names_text)
            )

        names = rows_by_label.get("by") or rows_by_label.get("edited by") or []
        seen = set()
        authors = []
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            authors.append({
                "name": name,
                "affiliations": [],
                "is_corresponding": None,
            })
        return authors

    def parse(self):
        authors = []
        for method in [self._parse_sage_knowledge_authors,
                       self.parse_authors_1,
                       self.parse_authors_2,
                       self.parse_authors_3]:
            result = method.__call__()
            if result and not authors:
                authors = result
            if any([author['affiliations'] for author in result]):
                authors = result
                break
        return {"authors": authors, "abstract": self.parse_abstract()}

    def get_corresponding_text(self):
        article_notes = _sx.find(self.soup, "div", class_="artice-notes")
        if article_notes:
            article_notes_text = article_notes.text.lower()
            return article_notes_text

    test_cases = [
        {
            "doi": "10.1177/1099636221998180",
            "result": [
                {
                    "name": "RS Jayaram",
                    "affiliations": [
                        "Department of Mechanical Engineering, Amrita College of Engineering and Technology, Nagercoil, Tamil Nadu, India"
                    ],
                    "is_corresponding": True,
                },
                {
                    "name": "VA Nagarajan",
                    "affiliations": [
                        "Department of Mechanical Engineering, University College of Engineering, Konam Post, Tamil Nadu, India"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "KP Vinod Kumar",
                    "affiliations": [
                        "Department of Chemistry, University College of Engineering, Konam Post, Tamil Nadu, India"
                    ],
                    "is_corresponding": False,
                },
            ],
        },
        {
            "doi": "10.1177/20514158211000196",
            "result": [
                {
                    "name": "Malik Abdul Rouf",
                    "affiliations": [],
                    "is_corresponding": True,
                },
                {
                    "name": "Venkatesh Kumar",
                    "affiliations": [],
                    "is_corresponding": False,
                },
                {
                    "name": "Anshuman Agarwal",
                    "affiliations": [],
                    "is_corresponding": False,
                },
                {
                    "name": "Suresh Rawat",
                    "affiliations": [],
                    "is_corresponding": False,
                },
            ],
        },
        {
            "doi": "10.1177/0271678X211039593",
            "result": [
                {
                    "name": "Mehdi Taslimifar",
                    "affiliations": [
                        "The Interface Group, Institute of Physiology, University of Zürich, Zürich, Switzerland",
                        "Epithelial Transport Group, Institute of Physiology, University of Zürich, Zürich, Switzerland",
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Martin Faltys",
                    "affiliations": [
                        "Epithelial Transport Group, Institute of Physiology, University of Zürich, Zürich, Switzerland",
                        "Department of Intensive Care Medicine, University Hospital, University of Bern, Bern, Switzerland",
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Vartan Kurtcuoglu",
                    "affiliations": [
                        "The Interface Group, Institute of Physiology, University of Zürich, Zürich, Switzerland",
                        "National Center of Competence in Research, Kidney CH, Switzerland",
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "François Verrey",
                    "affiliations": [
                        "Epithelial Transport Group, Institute of Physiology, University of Zürich, Zürich, Switzerland",
                        "National Center of Competence in Research, Kidney CH, Switzerland",
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Victoria Makrides",
                    "affiliations": [
                        "The Interface Group, Institute of Physiology, University of Zürich, Zürich, Switzerland",
                        "Epithelial Transport Group, Institute of Physiology, University of Zürich, Zürich, Switzerland",
                        "EIC BioMedical Labs, Norwood, MA, USA",
                    ],
                    "is_corresponding": True,
                },
            ],
        },
        {
            "doi": "10.1177/00219096211045098",
            "result": [
                {
                    "name": "Muhammad Abdul Kamal",
                    "affiliations": [
                        "Department of Economics, Abdul Wali Khan University Mardan, KPK, Pakistan"
                    ],
                    "is_corresponding": True,
                },
                {
                    "name": "Unbreen Qayyum",
                    "affiliations": [
                        "Department of Economics, Henan University, Kaifeng, P.R. China"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Saleem Khan",
                    "affiliations": [
                        "Department of Economics, Abdul Wali Khan University Mardan, KPK, Pakistan"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Bosede Ngozi Adeleye",
                    "affiliations": [
                        "Department of Economics and Development Studies, Covenant University, Nigeria"
                    ],
                    "is_corresponding": False,
                },
            ],
        },
        {
            # Affiliations in Notes section format
            "doi": "10.1177/1069031x231224712",
            "result": [
                {
                    "name": "Nawar N. Chaker",
                    "affiliations": [
                        "Assistant Professor of Marketing, E.J. Ourso College of Business, Louisiana State University, USA"
                    ],
                    "is_corresponding": True,
                },
                {
                    "name": "Johannes Habel",
                    "affiliations": [
                        "Associate Professor of Marketing, C.T. Bauer College of Business, University of Houston, USA"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Kelly Hewett",
                    "affiliations": [
                        "Professor of Marketing, Reagan Professor of Business, Haslam College of Business, University of Tennessee, USA, and Editor in Chief of the Journal of International Marketing"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Alex Ricardo Zablah",
                    "affiliations": [
                        "Gerber/Taylor Professor of Marketing, Haslam College of Business, University of Tennessee, USA"
                    ],
                    "is_corresponding": False,
                },
            ],
        },
    ]
