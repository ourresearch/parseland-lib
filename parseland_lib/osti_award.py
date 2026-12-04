"""OSTI's Award DOI record pages (/award-doi-service/): an award's investigators and its description.

The page lists the Lead Investigator and the Investigators as "Family, Given" names, each with bracketed numbers
pointing into the block's numbered institution list, and prints the award's description under an "Award
Description" heading. No parser claims these pages.
"""
import re

from bs4 import NavigableString, Tag

_ROLE = re.compile(r"^(?:lead\s+|co-?\s*|principal\s+)?investigators?\s*:?$", re.I)


def _name(span):
    parts = [str(t) for t in span.children if isinstance(t, NavigableString)]
    name = re.sub(r"\s+", " ", " ".join(parts)).strip(" ,")
    if "," in name:
        family, given = [p.strip() for p in name.split(",", 1)]
        name = f"{given} {family}".strip()
    return name


def osti_award_record(soup):
    """{"authors": [...], "abstract": str|None} from an award record page, {} when the page has no investigators."""
    authors = []
    abstract = None
    for block in soup.select("div.biblio.content"):
        label = block.find("span", class_="name")
        if label is None:
            continue
        head = label.get_text(" ", strip=True)
        if "abstract" in (block.get("class") or []) and re.match(r"^award description$", head, re.I):
            body = block.select_one("div.wb")
            if body is not None:
                abstract = re.sub(r"\s+", " ", body.get_text(" ")).strip() or None
            continue
        if not _ROLE.match(head):
            continue
        institutions = []
        for ol in block.find_all("ol"):
            institutions += [re.sub(r"\s+", " ", li.get_text(" ")).strip() for li in ol.find_all("li", recursive=False)]
        for span in block.find_all("span", class_="name"):
            if span is label:
                continue
            name = _name(span)
            if not name:
                continue
            affs = []
            for sup in span.find_all("sup"):
                for n in re.findall(r"\d+", sup.get_text(" ")):
                    if 1 <= int(n) <= len(institutions) and institutions[int(n) - 1]:
                        affs.append(institutions[int(n) - 1])
            authors.append({"name": name, "affiliations": list(dict.fromkeys(affs)), "is_corresponding": None})
    if not authors:
        return {}
    return {"authors": authors, "abstract": abstract}
