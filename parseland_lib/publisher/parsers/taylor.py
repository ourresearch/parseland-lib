import html
import json
import re

from bs4 import BeautifulSoup, NavigableString

from parseland_lib.elements import AuthorAffiliations
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.publisher.parsers.utils import _fold_name, fill_affiliations_by_name, states_what_the_work_does


class Taylor(PublisherParser):
    parser_name = "taylor"

    def is_publisher_specific_parser(self):
        return (
            self.domain_in_meta_og_url("tandfonline.com")
            or self.domain_in_canonical_link("tandfonline.com")
            or self.domain_in_meta_og_url("taylorfrancis.com")
            or self.domain_in_canonical_link("taylorfrancis.com")
        )

    def authors_found(self):
        return (
            self.soup.find("div", class_="publicationContentAuthors")
            or self._taylorfrancis_jsonld_chapter()
        )

    def parse(self):
        results = []
        author_soup = self.soup.find("div", class_="publicationContentAuthors")
        if author_soup:
            authors = author_soup.findAll("div", class_="entryAuthor")
        else:
            authors = []
        bio_affiliations = self._author_bio_affiliations_by_name()
        for author in authors:
            name = author.a.text

            correspondence_header = author.find("span", class_="heading")
            if (
                correspondence_header
                and correspondence_header.text.lower() == "correspondence"
            ):
                is_corresponding = True
            else:
                is_corresponding = False

            affiliations = []
            affiliation = author.find("span", class_="overlay")
            if affiliation and affiliation.contents:
                first_content = affiliation.contents[0]
                # Only extract affiliation if it's a text node (not an ORCID link or other tag)
                if isinstance(first_content, NavigableString):
                    aff_text = str(first_content).strip()
                    # Skip if it looks like a URL or is empty
                    if (
                        aff_text
                        and not aff_text.startswith('http')
                        and "view further author information" not in aff_text.lower()
                    ):
                        affiliation_trimmed = re.sub('^[a-z0-9] ', '', aff_text)
                        affiliation_trimmed = self._clean_tandf_affiliation(
                            affiliation_trimmed
                        )
                        if affiliation_trimmed:
                            affiliations.append(affiliation_trimmed)
            if not affiliations:
                bio_affiliation = bio_affiliations.get(self._name_key(name))
                if bio_affiliation:
                    affiliations.append(bio_affiliation)
            results.append(
                AuthorAffiliations(
                    name=name,
                    affiliations=affiliations,
                    is_corresponding=is_corresponding,
                )
            )
        # T&F prints "Correspondence <e-mail>" under each author whose e-mail its record holds. Under every one of two or
        # more authors that is an e-mail for every author, which marks no one (#1791 label-v1); one address repeated
        # under all of them is a note about its owner (oxjob #2288).
        if len(results) > 1 and all(a.is_corresponding for a in results):
            owner = self._shared_correspondence_owner(authors, [a.name for a in results])
            for i, a in enumerate(results):
                a.is_corresponding = i == owner
        if not results:
            results = self._parse_taylorfrancis_chapter_authors()
            self._fill_taylorfrancis_contributor_affiliations(results)
        dc_type_meta = self.soup.find('meta', attrs={'name': re.compile(r'^dc\.type$', re.I)})
        is_book_review = bool(
            dc_type_meta and (dc_type_meta.get('content') or '').strip().lower() == 'book-review'
        )
        used_hlfld = False
        abstract_tag = self.soup.find('div', class_='abstractInFull')
        if not abstract_tag:
            # Fallback: hlFld-Abstract container covers the older/legacy
            # Taylor & Francis layout where abstractInFull is absent.
            abstract_tag = self.soup.find(class_='hlFld-Abstract')
            used_hlfld = abstract_tag is not None
        abstract = None
        if abstract_tag and not is_book_review:
            # Free-first-page articles put a scanned page image with zoom
            # controls ("Click to increase image size") inside hlFld-Abstract
            # instead of abstract prose.
            for junk in abstract_tag.select(
                '.firstPage-container, .firstPage, a.fpp, '
                '.imgToggleMsg, .imgToggleMsgClose'
            ):
                junk.decompose()
            abstract = abstract_tag.text
            # Strip duplicated leading "Abstract" / "ABSTRACT" / "RÉSUMÉ" labels
            # (hlFld-Abstract sometimes contains the heading twice).
            abstract = re.sub(r'^\s*(?:abstract|résumé|resumen|zusammenfassung)\s*',
                              '', abstract, flags=re.IGNORECASE)
            abstract = re.sub(r'^\s*(?:abstract|résumé|resumen|zusammenfassung)\s*',
                              '', abstract, flags=re.IGNORECASE)
            abstract = re.sub(r'\s*Click to (?:increase|decrease) image size\s*',
                              ' ', abstract, flags=re.IGNORECASE)
            abstract = abstract.strip() or None
            if (
                used_hlfld
                and abstract
                and len(abstract) < 600
                and re.search(r'\bISBN\b', abstract)
                and re.search(r'\bpp\.?\b', abstract, re.I)
            ):
                abstract = None
        if not abstract and not is_book_review:
            abstract = self._parse_taylorfrancis_chapter_abstract()
            if not abstract:
                abstract = self._parse_tandfonline_dc_description()
        return {"authors": results, "abstract": abstract}

    def _shared_correspondence_owner(self, author_tags, names):
        """Index of the one author whose surname is in the single address every author block repeats
        ("gsnettleton@gmail.com" -> "G. S. Nettleton"), or None (oxjob #2288)."""
        addresses = {
            tuple(a.get("href", "")[len("mailto:"):].strip().lower() for a in tag.select('a[href^="mailto:"]'))
            for tag in author_tags
        }
        if len(addresses) != 1:
            return None
        (address,) = addresses
        if len(address) != 1 or address[0].count("@") != 1:
            return None
        local = re.sub(r"[^a-z]", "", address[0].split("@")[0])
        owners = [
            i for i, name in enumerate(names)
            if name.split() and any(len(t) >= 3 and t in local for t in _fold_name(name.split()[-1]).split())
        ]
        return owners[0] if len(owners) == 1 else None

    def _taylorfrancis_jsonld_chapter(self):
        for script in self.soup.find_all("script", type="application/ld+json"):
            raw = script.string or script.get_text("", strip=False)
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except Exception:
                continue
            objects = payload if isinstance(payload, list) else [payload]
            for obj in objects:
                if not isinstance(obj, dict):
                    continue
                raw_type = obj.get("@type")
                types = raw_type if isinstance(raw_type, list) else [raw_type]
                if "Chapter" not in types:
                    continue
                url = str(obj.get("url") or "")
                publisher = obj.get("publisher") or {}
                publisher_name = ""
                if isinstance(publisher, dict):
                    publisher_name = str(publisher.get("name") or "")
                if "taylorfrancis.com" in url or "Taylor & Francis" in publisher_name:
                    return obj
        return None

    def _parse_taylorfrancis_chapter_authors(self):
        chapter = self._taylorfrancis_jsonld_chapter()
        if not chapter:
            return []
        raw_authors = chapter.get("author") or []
        if isinstance(raw_authors, str):
            product_results = self._parse_taylorfrancis_product_contributor_authors()
            if product_results:
                return product_results
            return [
                AuthorAffiliations(
                    name=name,
                    affiliations=[],
                    is_corresponding=False,
                )
                for name in self._split_taylorfrancis_name_parts(raw_authors)
            ]
        if isinstance(raw_authors, dict):
            raw_authors = [raw_authors]
        # A Person packing several names whose given and family lists don't pair up ("Chandni, Geetanjali" /
        # "Verma, Mishra, Omkar": one author has no given name) can't be split; the product data lists each
        # contributor (oxjob #2162: 4 of 1,463 pilot DOIs collapsed to one garbled name).
        if any(isinstance(a, dict) and self._taylorfrancis_jsonld_names_unpaired(a) for a in raw_authors):
            product_results = self._parse_taylorfrancis_product_contributor_authors()
            if product_results:
                return product_results
        results = []
        for author in raw_authors:
            if not isinstance(author, dict):
                continue
            for name in self._taylorfrancis_jsonld_author_names(author):
                results.append(
                    AuthorAffiliations(
                        name=name,
                        affiliations=[],
                        is_corresponding=False,
                    )
                )
        if not results:
            results = self._parse_taylorfrancis_product_contributor_authors()
        return results

    def _parse_taylorfrancis_product_contributor_authors(self):
        results = []
        seen = set()
        for product in self._taylorfrancis_product_payloads():
            contributors = product.get("contributors") or []
            if not isinstance(contributors, list):
                continue
            contributors = sorted(
                (c for c in contributors if isinstance(c, dict)),
                key=lambda c: c.get("position") or 9999,
            )
            for contributor in contributors:
                roles = contributor.get("roles") or []
                if isinstance(roles, str):
                    roles = [roles]
                if roles and "author" not in {str(r).lower() for r in roles}:
                    continue
                name = self._taylorfrancis_contributor_name(contributor)
                key = self._name_key(name)
                if not name or key in seen:
                    continue
                seen.add(key)
                results.append(
                    AuthorAffiliations(
                        name=name,
                        affiliations=self._taylorfrancis_contributor_affiliations(contributor),
                        is_corresponding=False,
                    )
                )
            if results:
                return results
        return results

    def _fill_taylorfrancis_contributor_affiliations(self, results):
        """Give chapter authors the affiliations T&F keeps for them in the page's product data.

        taylorfrancis.com pages carry the chapter's contributors in Angular TransferState JSON
        (``contributors[].affiliations[].name``). Older stored pages hold them only there; newer ones also print a
        single comma-joined ``citation_author_institution`` tag that can't be split per author. Names that came from
        JSON-LD get each contributor's affiliations by name (authors built from the contributors already have them).
        """
        if not results or all(a.affiliations for a in results):
            return
        for product in self._taylorfrancis_product_payloads():
            contributors = [c for c in (product.get("contributors") or []) if isinstance(c, dict)]
            if contributors:
                fill_affiliations_by_name(results, (
                    (self._taylorfrancis_contributor_name(c), self._taylorfrancis_contributor_affiliations(c))
                    for c in contributors
                ))
                return

    def _taylorfrancis_contributor_name(self, contributor):
        name = str(contributor.get("fullName") or "").strip()
        if not name:
            name = " ".join(
                part
                for part in (
                    str(contributor.get("givenName") or "").strip(),
                    str(contributor.get("familyName") or "").strip(),
                )
                if part
            )
        return re.sub(r"\s+", " ", name).strip()

    def _taylorfrancis_contributor_affiliations(self, contributor):
        affiliations, seen = [], set()
        for affiliation in contributor.get("affiliations") or []:
            if not isinstance(affiliation, dict):
                continue
            # T&F's data sometimes opens with a stray curly quote ("“Department of Political Science, ...")
            name = self._clean_tandf_affiliation(str(affiliation.get("name") or "").strip(" “”\""))
            if name and name.lower() not in seen:
                seen.add(name.lower())
                affiliations.append(name)
        return affiliations

    def _taylorfrancis_jsonld_author_names(self, author):
        """Return one or more names from TaylorFrancis Chapter JSON-LD.

        Some Taylor eBook chapter pages compress several contributors into one
        schema.org Person object, with comma-separated givenName and familyName
        lists. Splitting only when both sides have the same multi-part count
        keeps the fallback conservative for normal single-author metadata.
        """
        name = str(author.get("name") or "").strip()
        given = str(author.get("givenName") or "").strip()
        family = str(author.get("familyName") or "").strip()

        given_parts = self._split_taylorfrancis_name_parts(given)
        family_parts = self._split_taylorfrancis_name_parts(family)
        if len(given_parts) == len(family_parts) and len(given_parts) > 1:
            names = [
                " ".join(part for part in (g, f) if part).strip()
                for g, f in zip(given_parts, family_parts)
            ]
            return [n for n in names if n]

        if not name:
            name = " ".join(part for part in (given, family) if part)
        name = re.sub(r"\s+", " ", name).strip()
        return [name] if name else []

    def _taylorfrancis_jsonld_names_unpaired(self, author):
        given = self._split_taylorfrancis_name_parts(str(author.get("givenName") or ""))
        family = self._split_taylorfrancis_name_parts(str(author.get("familyName") or ""))
        return max(len(given), len(family)) > 1 and len(given) != len(family)

    def _split_taylorfrancis_name_parts(self, value):
        return [
            re.sub(r"\s+", " ", part).strip()
            for part in (value or "").split(",")
            if part.strip()
        ]

    def _author_bio_affiliations_by_name(self):
        affiliations = {}
        for block in self.soup.select("div.author-infos div.addAuthorInfo"):
            data = block.select_one(".AuthorInfoData") or block
            heading = data.find("h4")
            if not heading:
                continue
            name = heading.get_text(" ", strip=True)
            if not name:
                continue
            text = data.get_text(" ", strip=True)
            affiliation = self._extract_affiliation_from_bio(name, text)
            if affiliation:
                affiliations[self._name_key(name)] = affiliation
        return affiliations

    def _extract_affiliation_from_bio(self, name, text):
        text = re.sub(r"\s+", " ", text or "").strip(" •")
        text = re.sub(rf"^{re.escape(name)}\b\s*", "", text).strip(" ,•")
        text = re.sub(rf"^{re.escape(name)}\b\s*", "", text).strip(" ,•")
        if not text:
            return None

        with_match = re.search(r"\bare with the\s+(.+?)(?:\.|$)", text, re.I)
        if with_match:
            return self._clean_bio_affiliation(with_match.group(1))

        is_match = re.search(r"\bis\s+(.+?)(?:\.|$)", text, re.I)
        if not is_match:
            return None
        tail = is_match.group(1).strip(" ,")

        in_match = re.search(r"\bin the\s+(.+)$", tail, re.I)
        if in_match:
            return self._clean_bio_affiliation(in_match.group(1))

        at_match = re.search(r"\bat (?:the\s+)?(.+)$", tail, re.I)
        if at_match and self._looks_like_affiliation(at_match.group(1)):
            return self._clean_bio_affiliation(at_match.group(1))

        parts = [part.strip() for part in tail.split(",") if part.strip()]
        for i, part in enumerate(parts):
            if self._looks_like_affiliation(part):
                return self._clean_bio_affiliation(", ".join(parts[i:]))
        return None

    def _clean_bio_affiliation(self, value):
        value = re.sub(r"\s+", " ", value or "").strip(" .;,")
        value = re.sub(
            r"\s+and\s+(?:editor|author|co-?editor)\b.*$",
            "",
            value,
            flags=re.I,
        )
        value = re.sub(
            r"\bat\s+(?:the\s+)?(?=(?:University|College|School|Institute|"
            r"Center|Centre|Hospital|Clinic)\b)",
            ", ",
            value,
            count=1,
            flags=re.I,
        )
        value = re.sub(r"\s*,\s*", ", ", value)
        value = self._clean_tandf_affiliation(value)
        return value or None

    def _clean_tandf_affiliation(self, value):
        value = re.sub(r"\s+", " ", value or "").strip(" .;,")
        value = re.sub(r"\s*;\s*e-?mail\s*:.*$", "", value, flags=re.I)
        value = re.sub(
            r"\b(Department of [A-Z][A-Za-z&./-]+)(?=[A-Z][a-z])",
            r"\1 ",
            value,
        )
        value = re.sub(r"\s*,\s*", ", ", value)
        return value.strip(" .;,")

    def _looks_like_affiliation(self, value):
        return bool(re.search(
            r"\b(?:University|College|School|Department|Institute|Laborator(?:y|ies)|"
            r"Center|Centre|Hospital|Clinic|Facility|Research|CSIRO|UMKC|UCLA)\b",
            value,
            re.I,
        ))

    def _name_key(self, value):
        return re.sub(r"\W+", "", value or "").lower()

    # T&F's product data labels the text it shows for a chapter: textType "abstract" or "enriched" (written about the
    # chapter) or "first-paragraph" (the chapter's opening, shown when it has no abstract). The JSON-LD and meta
    # descriptions repeat that same opening. An opening is body text, not an abstract (oxjob #2162; landing-pages
    # charter § 6, 24 Oct 2026; gold v1.3 labels 11 of 12 such dev pages "no abstract"), except one that opens by
    # saying what the chapter does (utils.states_what_the_work_does), which the gold counts as the abstract.

    def _taylorfrancis_product_abstract_text_type(self):
        for payload, raw in self._taylorfrancis_product_payload_items():
            item = self._find_product_abstract_item(payload) if payload else None
            if item is not None:
                return str(item.get("textType") or "").strip().lower()
            match = re.search(r"&q;abstracts&q;\s*:\s*\[\s*\{(.*?)\}", raw, flags=re.DOTALL)
            if match:
                text_type = re.search(r"&q;textType&q;\s*:\s*&q;(.*?)&q;", match.group(1))
                return text_type.group(1).strip().lower() if text_type else ""
        return ""

    def marked_opening(self):
        """The chapter opening T&F shows as the chapter's text ("first-paragraph"), unless it opens by saying what
        the chapter does; None otherwise. parse_page drops it whichever parser won (meta tags repeat it)."""
        if self._taylorfrancis_product_abstract_text_type() != "first-paragraph":
            return None
        product_abstract = self._parse_taylorfrancis_product_abstract()
        if not product_abstract or states_what_the_work_does(product_abstract):
            return None
        return product_abstract

    def _parse_taylorfrancis_chapter_abstract(self):
        product_abstract = self._parse_taylorfrancis_product_abstract()
        if (self._taylorfrancis_product_abstract_text_type() == "first-paragraph"
                and not states_what_the_work_does(product_abstract)):
            return None
        if product_abstract:
            return product_abstract
        chapter = self._taylorfrancis_jsonld_chapter()
        if not chapter:
            return None
        description = str(chapter.get("description") or "").strip()
        if not description:
            return None
        abstract = self._clean_taylorfrancis_abstract(description)
        if self._is_taylorfrancis_title_stand_in(abstract, chapter):
            return None
        return abstract

    def _is_taylorfrancis_title_stand_in(self, text, chapter):
        """True when a chapter's JSON-LD description is only its title with T&F's " - <n>" marker.

        T&F writes "<chapter title> - 1" there (and in meta description) when a chapter has no abstract, or
        "<title> - 1 - <subtitle>" for "<title> : <subtitle>" (oxjob #1809: "Masculinity and Femininity: Defining the
        Undefinable - 1"; "Commentary - 1 - Informing Teaching and Learning Policy"). Compared on letters and digits.
        """
        def norm(value):
            return re.sub(r"\W+", "", html.unescape(str(value or ""))).casefold()

        stem = norm(re.sub(r"\s+-\s+\d+(?=\s+-\s+|\s*$)", "", text or ""))
        meta = self.soup.find("meta", attrs={"name": "citation_title"})
        titles = {norm(chapter.get("name")), norm(chapter.get("headline")), norm(meta.get("content") if meta else "")}
        return bool(stem) and stem in titles - {""}

    def _parse_taylorfrancis_product_abstract(self):
        for payload, raw in self._taylorfrancis_product_payload_items():
            value = self._find_product_abstract_value(payload) if payload else None
            if not value:
                match = re.search(
                    r'&q;abstracts&q;\s*:\s*\[.*?&q;value&q;\s*:\s*&q;(.*?)&q;',
                    raw,
                    flags=re.DOTALL,
                )
                if match:
                    value = self._decode_taylorfrancis_jsonish(match.group(1))
            if value:
                cleaned = self._clean_taylorfrancis_abstract(str(value))
                if cleaned:
                    return cleaned
        return None

    def _taylorfrancis_product_payloads(self):
        for payload, _raw in self._taylorfrancis_product_payload_items():
            product = payload.get("product") if isinstance(payload, dict) else None
            if isinstance(product, dict):
                yield product

    def _taylorfrancis_product_payload_items(self):
        for script in self.soup.find_all("script", type="application/json"):
            raw = script.string or script.get_text("", strip=False)
            if not raw or "&q;product&q;" not in raw:
                continue
            normalized = self._decode_taylorfrancis_jsonish(raw)
            try:
                payload = json.loads(normalized)
            except Exception:
                payload = None
            yield payload, raw

    def _parse_tandfonline_dc_description(self):
        if not (
            self.domain_in_meta_og_url("tandfonline.com")
            or self.domain_in_canonical_link("tandfonline.com")
        ):
            return None
        for meta in self.soup.find_all("meta"):
            if (meta.get("name") or "").lower() != "dc.description":
                continue
            content = str(meta.get("content") or "").strip()
            # On an article with no abstract the tag holds the first 200 characters of its text, cut with "...": a
            # preview, not an abstract (#2239 round 8: 6 of 6 such labelled pages, gold none or another text)
            if not content or content.endswith(("...", "…")):
                continue
            cleaned = self._clean_taylorfrancis_abstract(content)
            if self._looks_like_tandfonline_citation_description(cleaned):
                continue
            if len(cleaned.strip(". ")) < 40:
                continue
            return cleaned
        return None

    def _looks_like_tandfonline_citation_description(self, value):
        text = re.sub(r"\s+", " ", value or "").strip()
        return bool(
            re.match(r"^\(\d{4}\)\.\s+", text)
            or re.search(r":\s+Vol\.\s+\d+", text)
            and re.search(r"\bpp\.\s+", text)
        )

    def _find_product_abstract_item(self, payload):
        if isinstance(payload, dict):
            abstracts = payload.get("abstracts")
            if isinstance(abstracts, list):
                for item in abstracts:
                    if isinstance(item, dict) and item.get("value"):
                        return item
            for value in payload.values():
                found = self._find_product_abstract_item(value)
                if found is not None:
                    return found
        elif isinstance(payload, list):
            for item in payload:
                found = self._find_product_abstract_item(item)
                if found is not None:
                    return found
        return None

    def _find_product_abstract_value(self, payload):
        item = self._find_product_abstract_item(payload)
        return item["value"] if item is not None else None

    def _decode_taylorfrancis_jsonish(self, value):
        # Angular TransferState escapes " ' < > & as &q; &s; &l; &g; &a; (&a; last, so "&a;s;" stays a literal "&s;")
        return html.unescape(
            value
            .replace("&q;", '"')
            .replace("&s;", "'")
            .replace("&l;", "<")
            .replace("&g;", ">")
            .replace("&a;", "&")
        )

    def _clean_taylorfrancis_abstract(self, value):
        text = BeautifulSoup(value, "lxml").get_text(" ", strip=True)
        return text.strip() or None

    test_cases = [
        {
            "doi": "10.1080/23311932.2021.1910156",
            "result": [
                {
                    "name": "Joseph Alulu",
                    "affiliations": [
                        "Department of Agricultural Economics, Faculty of Agriculture, University of Nairobi, Nairobi, Kenya"
                    ],
                    "is_corresponding": True,
                },
                {
                    "name": "David Jakinda Otieno",
                    "affiliations": [
                        "Department of Agricultural Economics, Faculty of Agriculture, University of Nairobi, Nairobi, Kenya"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Willis Oluoch-Kosura",
                    "affiliations": [
                        "Department of Agricultural Economics, Faculty of Agriculture, University of Nairobi, Nairobi, Kenya"
                    ],
                    "is_corresponding": False,
                },
                {
                    "name": "Justus Ochieng",
                    "affiliations": ["World Vegetable Center, Arusha, Tanzania"],
                    "is_corresponding": False,
                },
                {
                    "name": "Manuel Tejada Moral",
                    "affiliations": ["University of Seville, Seville, SPAIN"],
                    "is_corresponding": False,
                },
            ],
        },
        {
            # ORCID link in overlay - should not extract URL as affiliation
            "doi": "10.1080/14746700.2023.2294530",
            "result": [
                {
                    "name": "Mois Navon",
                    "affiliations": [],
                    "is_corresponding": False,
                },
            ],
        },
    ]


def taylorfrancis_marked_opening(soup):
    """The chapter opening a taylorfrancis.com page marks as "first-paragraph" (oxjob #2162); None elsewhere."""
    return Taylor(soup).marked_opening()

