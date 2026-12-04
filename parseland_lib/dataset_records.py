"""Dataset record pages: what a data repository's record states about the dataset in its JSON-LD and record table.

A dataset record (ENCODE, PANGAEA ...) often prints no byline the publisher parsers know: the people credited with the
dataset are the schema.org Dataset's "creator" Persons in the page's JSON-LD. ENCODE's record table also prints the
dataset's own one-line description ("Description: TRACE footprint calls with PWM ... in liver"), the only text that
describes the work.
"""
import json
import re

from parseland_lib.publisher.parsers.utils import squash

_LD_SCRIPT = {"type": "application/ld+json"}


def _ld_items(soup):
    for script in soup.find_all("script", attrs=_LD_SCRIPT):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (ValueError, TypeError):
            continue
        items = data if isinstance(data, list) else (data.get("@graph") or [data]) if isinstance(data, dict) else []
        for item in items:
            if isinstance(item, dict):
                yield item


def _is_dataset(item):
    kind = item.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return any(isinstance(k, str) and k.split("/")[-1] == "Dataset" for k in kinds)


def dataset_creators(soup):
    """Names of the Persons a schema.org Dataset names as its creators, in order ([] when none, or any creator isn't
    a Person with a name: an organisation's dataset credits no person)."""
    for item in _ld_items(soup):
        if not _is_dataset(item):
            continue
        creators = item.get("creator")
        creators = creators if isinstance(creators, list) else [creators] if creators else []
        names = []
        for creator in creators:
            if not isinstance(creator, dict) or creator.get("@type") != "Person":
                return []
            name = squash(creator.get("name") or "")
            if not name:
                given, family = squash(creator.get("givenName") or ""), squash(creator.get("familyName") or "")
                name = squash(f"{given} {family}")
            if not re.search(r"[^\W\d_]", name):
                return []
            names.append(name)
        return names
    return []


def encode_description(soup):
    """ENCODE's record table "Description" value: <div data-test="description"><dt>Description</dt><dd>...</dd>.
    A bare biosample label ("brain female fetal") describes nothing."""
    row = soup.select_one('div[data-test="description"]')
    value = row.find("dd") if row is not None else None
    text = squash(value.get_text(" ")) if value is not None else ""
    return text if len(text.split()) >= 4 else None


def ld_affiliation_spellings(soup):
    """{letters-only key: affiliation as the JSON-LD prints it, spaces kept} for the affiliations a schema.org item's
    authors carry. ACS's citation_author_institution tags drop the spaces between the address parts the page prints in
    separate elements ("Institute of TechnologyKanpur, 208016Uttar Pradesh"); its JSON-LD keeps them."""
    out = {}
    for item in _ld_items(soup):
        authors = item.get("author")
        for author in authors if isinstance(authors, list) else [authors] if authors else []:
            if not isinstance(author, dict):
                continue
            affs = author.get("affiliation")
            for aff in affs if isinstance(affs, list) else [affs] if affs else []:
                text = aff.get("name") if isinstance(aff, dict) else aff
                if not isinstance(text, str):
                    continue
                text = re.sub(r"\s+([,;.])", r"\1", squash(text))
                key = re.sub(r"\W+", "", text).lower()
                if key:
                    out.setdefault(key, text)
    return out


_WORK_TYPES = {"ScholarlyArticle", "MedicalScholarlyArticle", "Chapter", "Report", "Thesis"}


def _types(item):
    kind = item.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return {k.split("/")[-1].split(":")[-1] for k in kinds if isinstance(k, str)}


def ld_work_authors(soup, lp_content):
    """Names of the authors a schema.org ScholarlyArticle / Chapter item (not a Book: a chapter DOI often lands on its book) in the page's JSON-LD names, in order,
    when each is a Person with a name the page also prints outside its JSON-LD ([] otherwise). A CMS's own post
    author (Yoast's "#/schema/person/" node) is the site's account, not the work's author."""
    if isinstance(lp_content, bytes):
        lp_content = lp_content.decode("utf-8", "replace")
    visible = re.sub(r"<script\b[^>]*ld\+json.*?</script>", " ", lp_content, flags=re.S | re.I)
    for item in _ld_items(soup):
        if not _types(item) & _WORK_TYPES:
            continue
        authors = item.get("author")
        authors = authors if isinstance(authors, list) else [authors] if authors else []
        names = []
        for author in authors:
            if isinstance(author, str):
                name = squash(author)
                if name.count(",") == 1:
                    family, given = (squash(p) for p in name.split(","))
                    name = squash(f"{given} {family}")
            elif isinstance(author, dict) and author.get("@type") in ("Person", "schema:Person") and \
                    "/schema/person/" not in str(author.get("@id") or ""):
                parts = [author.get(k) for k in ("name", "givenName", "familyName")]
                if not all(isinstance(p, (str, type(None))) for p in parts):
                    return []
                name = squash(parts[0] or "") or squash(f"{parts[1] or ''} {parts[2] or ''}")
            else:
                return []
            if not re.search(r"[^\W\d_]", name) or "," in name or len(name) > 80:
                return []
            last = name.split()[-1]
            if last not in visible:
                return []
            names.append(name)
        if names:
            return names
    return []


_MICRODATA_AUTHOR = re.compile(r"(?:^|\s)(?:author|creator)(?:\s|$)")
# an author of a cited, related or reviewed work is not this work's
_MICRODATA_OTHER_WORK = re.compile(r"citation|review|comment|isPartOf|mentions|relatedLink|hasPart")
_MICRODATA_WORK = re.compile(r"schema\.org/(?:Scholarly|Medical|Medical Scholarly)?(?:Article|Book|Chapter|Report|Thesis)/?$")
_NAME_PARTICLES = {"van", "von", "de", "da", "das", "del", "della", "der", "den", "di", "do", "dos", "du", "la", "le"}


def _reads_as_person(name):
    words = name.split()
    return 2 <= len(words) <= 6 and words[0][0].isupper() and words[-1][0].isupper() and all(
        w[0].isupper() or w in _NAME_PARTICLES for w in words)


def work_microdata_authors(soup):
    """The names in a page's schema.org microdata author / creator properties (itemprop="author" with an
    itemprop="name" inside, or the property's own text), page order; each must read as a person's name (two to six
    capitalised words). For pages no reader found a byline on (Scientific American's archive, small sites)."""
    names = []
    for el in soup.find_all(attrs={"itemprop": _MICRODATA_AUTHOR}):
        if el.find_parent(attrs={"itemprop": _MICRODATA_OTHER_WORK}) is not None:
            continue
        # only a work's own author property: the nearest typed item around it is an article, book, chapter ...
        item = el.find_parent(attrs={"itemtype": True})
        if item is None or not _MICRODATA_WORK.search(item.get("itemtype") or ""):
            continue
        if el.name == "meta":
            name = el.get("content") or ""
        else:
            name_tag = el.find(attrs={"itemprop": "name"})
            if name_tag is not None:
                name = name_tag.get("content") if name_tag.name == "meta" else name_tag.get_text(" ")
            elif el.has_attr("itemscope"):
                continue
            else:
                name = el.get_text(" ")
        name = re.sub(r"\s+", " ", name or "").strip(" ,;")
        if not name or len(name) > 80 or re.search(r"[@\d]|https?:", name) or not _reads_as_person(name):
            continue
        if name not in names:
            names.append(name)
    return names
