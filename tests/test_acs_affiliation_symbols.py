"""An ACS block with several departments carries several symbols ("† ‡"); each author gets their own block (oxjob #4185).

Markup shortened from the stored pages of 10.1021/jm301769u, 10.1021/ml200239k and 10.1021/ja2112228.
"""
from bs4 import BeautifulSoup

from parseland_lib.publisher.parsers.acs import ACS

GEORGIA = "† School of Chemistry, ‡ Petit Institute, Georgia Institute of Technology"
NORTHWESTERN = "Department of Chemistry, Northwestern University"


def _affiliations(authors, blocks):
    loa = "".join(
        f'<li><span class="hlFld-ContribAuthor">{name}</span>'
        + "".join(f'<span class="author-xref-symbol author-aff-symbol"><sup>{s}</sup></span>' for s in symbols)
        + "</li>" for name, symbols in authors)
    info = "".join(
        f'<div class="aff-info"><span class="aff-symbol">{label}</span> <span class="aff-text">{text}</span></div>'
        for label, text in blocks)
    page = ('<html><head><meta property="og:url" content="https://pubs.acs.org/doi/10.1021/x" /></head>'
            f'<body><ul class="loa">{loa}</ul>{info}</body></html>')
    return {a.name: a.affiliations for a in ACS(BeautifulSoup(page, "lxml")).parse()["authors"]}


def test_block_with_two_symbols():
    out = _affiliations(
        [("Vishal Patil", "†"), ("James R. Kornacki", "§"), ("Adegboyega K. Oyelere", "†‡")],
        [("† ‡", "<sup>†</sup>School of Chemistry, <sup>‡</sup>Petit Institute, Georgia Institute of Technology"),
         ("§", NORTHWESTERN)])
    assert out == {"Vishal Patil": [GEORGIA], "James R. Kornacki": [NORTHWESTERN], "Adegboyega K. Oyelere": [GEORGIA]}


def test_symbol_printed_only_inside_the_text():
    out = _affiliations(
        [("Debra Hunter", "‡"), ("Susan Sather", "⊥")],
        [("†", "<sup>†</sup>Center A, <sup>‡</sup>Cancer Center, University of North Carolina"),
         ("⊥", "University of Colorado Denver")])
    assert out == {"Debra Hunter": ["† Center A, ‡ Cancer Center, University of North Carolina"],
                   "Susan Sather": ["University of Colorado Denver"]}


def test_block_labelled_with_the_symbol_alone_wins():
    out = _affiliations(
        [("Todd W. Geders", "⊥")],
        [("† ⊥", "Life Sciences Institute, University of Michigan"), ("⊥", "Purdue University")])
    assert out == {"Todd W. Geders": ["Purdue University"]}
