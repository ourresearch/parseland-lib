"""APS pages that print one group of names per institution (oxjob #4185).

Until about 2012 an APS page lists names, their affiliation list, the next names, their list. The parser read only the
page's first list and gave it to every author. Markup is cut down from stored journals.aps.org pages; the DOIs are theirs.
"""
from parseland_lib.parse import parse_page

OG = '<meta content="https://journals.aps.org/prb/abstract/10.1103/PhysRevB.85.214531" property="og:url" />'


def _names(*names):
    return ", ".join(f'<a href="/search/field/author/{n}">{n}</a>{"<sup>" + m + "</sup>" if m else ""}' for n, m in names)


def _list(*lines):
    return '<ul class="no-bullet">' + "".join(f"<li><sup>{i}</sup>{a}</li>" for i, a in lines) + "</ul>"


def _parse(content, notes=""):
    html = (f'<html><head>{OG}</head><body><section class="article authors open"><h4 class="title">Authors</h4>'
            f'<div class="content">{content}{notes}</div></section></body></html>')
    authors = parse_page(html.encode(), "doi", "https://doi.org/10.1103/PhysRevB.85.214531")["authors"]
    return {a["name"]: [f["name"] for f in a["affiliations"]] for a in authors}


def test_each_group_takes_the_list_under_it():  # physrevb.85.214531
    page = (f'<p>{_names(("V. Pardo", ""))}{_list(("", "Universidade Santiago de Compostela, Spain"))}</p>'
            f'<p>{_names(("J. C. Smith", ""), ("W. E. Pickett", ""))}{_list(("", "University of California, Davis"))}</p>')
    assert _parse(page) == {"V. Pardo": ["Universidade Santiago de Compostela, Spain"],
                            "J. C. Smith": ["University of California, Davis"],
                            "W. E. Pickett": ["University of California, Davis"]}


def test_every_line_of_an_unnumbered_list_is_the_groups_and_a_note_mark_is_no_number():  # physrevb.61.r6475
    page = (f'<p>{_names(("N. E. Hussey", "*"), ("Y. Iye", ""))}{_list(("", "University of Tokyo"), ("", "CREST"))}</p>'
            f'<p>{_names(("S. Tajima", ""))}{_list(("", "Superconducting Research Laboratory"))}</p>')
    notes = '<ul class="no-bullet contrib-notes"><li><sup>*</sup>Present address: Loughborough University.</li></ul>'
    assert _parse(page, notes) == {"N. E. Hussey": ["University of Tokyo", "CREST"], "Y. Iye": ["University of Tokyo", "CREST"],
                                   "S. Tajima": ["Superconducting Research Laboratory"]}


def test_numbered_list_in_a_later_group():  # physrevb.83.115101
    page = (f'<p>{_names(("A. One", ""))}{_list(("", "First Institute"))}</p>'
            f'<p>{_names(("B. Two", "1"), ("C. Three", "1,2"))}{_list(("1", "Second Institute"), ("2", "Third Institute"))}</p>')
    assert _parse(page) == {"A. One": ["First Institute"], "B. Two": ["Second Institute"],
                            "C. Three": ["Second Institute", "Third Institute"]}


def test_one_numbered_list_reads_as_before():
    page = f'<p>{_names(("A. One", "1"), ("B. Two", "2,*"))}</p>{_list(("1", "First Institute"), ("2", "Second Institute"))}'
    assert _parse(page) == {"A. One": ["First Institute"], "B. Two": ["Second Institute"]}
