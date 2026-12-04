"""Volume, issue and pages from a landing page's citation meta tags (oxjob #1098 step 2a).

Open Journal Systems repositories lose the volume and issue on the way in: OJS 3's oai_dc repeats dc:source (the
citation "Journal; Vol. 1 No. 1 (2025): ..." and then the ISSN) and walden keeps only the last value, so 3.46M works
from repository records have no volume. The article page itself states them in its Highwire tags (citation_volume,
citation_issue, citation_firstpage, citation_lastpage); PRISM tags are the fallback. This module reads them so walden
can store them beside the parsed page and fill an empty volume/issue (walden decides what to trust; this only reports
what the page says).
"""

# key -> meta names in order of preference (compared lower-case; "prism:" is read as "prism.")
_TAGS = {
    "volume": ("citation_volume", "prism.volume"),
    "issue": ("citation_issue", "prism.number", "prism.issueidentifier"),
    "first_page": ("citation_firstpage", "prism.startingpage"),
    "last_page": ("citation_lastpage", "prism.endingpage"),
}
_ALL_TAG_NAMES = frozenset(n for names in _TAGS.values() for n in names)
_MAX_LEN = 50  # longer is a sentence or a whole citation, not a volume, issue or page


def _usable(value):
    if not value:
        return None
    value = " ".join(value.split())
    if not value or len(value) > _MAX_LEN or not any(ch.isalnum() for ch in value):
        return None
    return value


def meta_biblio(soup):
    """{volume, issue, first_page, last_page} from the page's meta tags, or None when the page states none of them.

    The first usable value of the most preferred tag wins for each key. Only <meta> attributes are read; the soup is
    not changed.
    """
    from parseland_lib.fast_soup import IndexedSoup

    seen = {}
    all_names = _ALL_TAG_NAMES
    if type(soup) is IndexedSoup:
        idx = soup._get_index()
        c_by_tag = getattr(idx, "_c_by_tag", None)
        if c_by_tag is not None:
            for meta in c_by_tag.get("meta", ()):
                name = meta.get("name") or meta.get("property")
                if not name:
                    continue
                if name not in all_names:
                    name = name.strip().lower().replace("prism:", "prism.")
                    if name not in all_names:
                        continue
                if name in seen:
                    continue
                content = meta.get("content")
                if content is None:
                    continue
                value = _usable(content)
                if value is not None:
                    seen[name] = value
            if not seen:
                return None
            biblio = {key: next((seen[n] for n in names if n in seen), None) for key, names in _TAGS.items()}
            return biblio if any(biblio.values()) else None
        metas = idx.by_tag.get("meta", ())
    else:
        metas = soup.find_all("meta")
    for meta in metas:
        attrs = meta.attrs
        name = attrs.get("name") or attrs.get("property")
        if type(name) is not str:
            if not isinstance(name, str):
                continue
        if name not in all_names:
            name = name.strip().lower().replace("prism:", "prism.")
            if name not in all_names:
                continue
        if name in seen:
            continue
        content = attrs.get("content")
        if not isinstance(content, str):
            continue
        value = _usable(content)
        if value is not None:
            seen[name] = value
    if not seen:
        return None
    biblio = {key: next((seen[n] for n in names if n in seen), None) for key, names in _TAGS.items()}
    return biblio if any(biblio.values()) else None
