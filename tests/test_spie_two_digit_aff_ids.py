"""SPIE: an author's affiliation mark of two digits names one affiliation (oxjob #3545, ZD 30110).

get_authors read the mark one character at a time, so on a page with ten or more affiliations "11" became the ids
"1" and "1", and "66" became "6" and "6": every author numbered 10 or more got the lines of affiliations 1-9 instead of
their own (10.1117/12.3019090, 150 authors: 'Edward Schwieterman', mark 66 = UC Riverside, was given KU Leuven, 6).
"""
from bs4 import BeautifulSoup

from parseland_lib.publisher.parsers.spie import SPIE

AFFS = [f"Institute {n} (Country {n})" for n in range(1, 13)]


def _spie(byline):
    affs = "".join(f" <sup>{n}</sup>{name} <br/>" for n, name in enumerate(AFFS, 1))
    html = (f'<html><head></head><body><a class="logo" href="http://spie.org">SPIE</a>'
            f'<div id="affiliations"><b>{byline}</b><br/><br/>{affs}</div></body></html>')
    return [(a.name, a.affiliations) for a in SPIE(BeautifulSoup(html, "lxml")).parse()["authors"]]


def test_two_digit_mark_is_one_affiliation():
    out = _spie(" A. One,<sup>1</sup> B. Ten,<sup>10</sup> C. Eleven,<sup>11</sup> D. Twelve,<sup>12</sup>")
    assert out == [
        ("A. One", ["Institute 1 (Country 1)"]),
        ("B. Ten", ["Institute 10 (Country 10)"]),
        ("C. Eleven", ["Institute 11 (Country 11)"]),
        ("D. Twelve", ["Institute 12 (Country 12)"]),
    ]


def test_list_of_marks_with_two_digit_ids():
    out = _spie(" A. One,<sup>1,12</sup> B. Two,<sup>2, 11</sup>")
    assert out == [
        ("A. One", ["Institute 1 (Country 1)", "Institute 12 (Country 12)"]),
        ("B. Two", ["Institute 2 (Country 2)", "Institute 11 (Country 11)"]),
    ]


def test_corresponding_star_is_not_an_affiliation_id():
    html_out = _spie(" A. One,<sup>11*</sup> B. Two,<sup>3</sup>")
    assert html_out == [("A. One", ["Institute 11 (Country 11)"]), ("B. Two", ["Institute 3 (Country 3)"])]
