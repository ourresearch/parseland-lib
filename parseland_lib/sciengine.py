"""SciEngine article pages (sciengine.com: Science China Press 10.1360, China Science Publishing 10.3724), oxjob #3447.

A Vue app: the HTML before the render is a shell with no byline. The rendered page lists each author in #authors-inner
(the name in span.underline, its address numbers in a <sup>: "1,3") and the numbered addresses in .address-content
(li.aff-item: "1. <sup>1</sup> BGI Research, Chongqing 401329, China", or "1. 南方电网储能股份有限公司, ..." with no <sup>).
"""
import copy
import re

from parseland_lib.publisher.parsers.utils import squash

_LEAD = re.compile(r"^\s*(\d+)\s*\.+\s*")


def _addresses(soup):
    by_number = {}
    for li in soup.select(".address-content li.aff-item"):
        item = copy.copy(li)
        sup = item.find("sup")
        label = squash(sup.get_text(" ")) if sup is not None else ""
        if sup is not None:
            sup.decompose()
        text = squash(item.get_text(" "))
        lead = _LEAD.match(text)
        number = label if label.isdigit() else (lead.group(1) if lead else None)
        address = squash(text[lead.end():] if lead else text).strip(" ,;")
        if number and address:
            by_number.setdefault(number, address)
    return by_number


def sciengine_affiliations(soup):
    """(name, [addresses]) for each byline author: the addresses its <sup> numbers point to; an author with no numbers
    gets the address only when the page lists exactly one."""
    by_number = _addresses(soup)
    if not by_number:
        return []
    pairs = []
    for link in soup.select("#authors-inner a"):
        name_tag = link.select_one("span.underline")
        name = squash(name_tag.get_text(" ")) if name_tag is not None else ""
        if not name:
            continue
        sup = link.find("sup")
        numbers = re.findall(r"\d+", sup.get_text(" ")) if sup is not None else []
        if numbers:
            affs = [by_number[n] for n in numbers if n in by_number]
        else:
            affs = list(by_number.values()) if len(by_number) == 1 else []
        pairs.append((name, list(dict.fromkeys(affs))))
    return pairs
