"""Centre Mersenne article pages: its own journals, the Comptes Rendus, Peer Community Journal (oxjob #3136).

Markup is cut down from Mersenne article pages (9 Dec 2026, alco.197 and crgeos.86 templates). The byline links each
author to the printed addresses by id (`<span href="#aff_2">` inside the author's link) and the addresses sit in
`div.affiliation-authors` with a leading `<sup>` number; the page has citation_author metas but no
citation_author_institution, so the generic parser gave every author no address. A person icon titled 'Auteur
correspondant' follows the corresponding author's name on Comptes Rendus pages.
"""
from bs4 import BeautifulSoup

from parseland_lib.parse import parse_page
from parseland_lib.publisher.parsers.centre_mersenne import CentreMersenne

HEAD = ('<html><head><meta name="citation_doi" content="10.5802/alco.197">{metas}'
        '<link rel="stylesheet" href="/static/ptf/css/ptf.css"></head><body><div class="col-12">')
TAIL = '</div></body></html>'
AFF_BLOCK = ('<div class="collapse" id="affiliation"><div class="card card-body"><div class="affiliation-authors">'
             '<span id="aff_1"><sup>1</sup>Department of Computing and Mathematics University of West Georgia '
             'Carrollton, GA 30118, USA</span><br/>'
             '<span id="aff_2"><sup>2</sup>Department of Econometrics and Operations Research Tilburg University '
             'Tilburg, The Netherlands</span><br/></div></div></div>')


def _author(name, aff_ids, corresponding=False):
    refs = ''.join(f'<span href="#aff_{i}"></span>' for i in aff_ids)
    sups = ''.join(f'<a class="author_link" data-bs-toggle="collapse" href="#affiliation"><sup><span href="#aff_{i}">'
                   f'{i}</span></sup></a>' for i in aff_ids)
    icon = ' <sup><i class="bi bi-person-fill text-muted" title="Auteur correspondant"></i></sup>' if corresponding else ''
    return f'<a class="author_link" href=\'/search?"{name}"-c\'>{name}{refs}</a>{sups}{icon}'


def _page(authors, metas=None, aff_block=AFF_BLOCK, ptf=True):
    meta_tags = ''.join(f'<meta name="citation_author" content="{m}">' for m in (metas or []))
    head = HEAD.format(metas=meta_tags)
    if not ptf:
        head = head.replace('/static/ptf/', '/static/other/')
    byline = ' ; '.join(_author(*a) for a in authors)
    return (f'{head}<div class="article-author" style="display:inline-block"><div>{byline}'
            f'{aff_block}</div></div>{TAIL}')


def _parse(html):
    return CentreMersenne(BeautifulSoup(html, "lxml")).parse()


def _affs(author):
    return [aff["name"] for aff in author["affiliations"]]


def test_each_author_takes_the_addresses_its_link_names():
    html = _page([("Gu, Xiaofeng", [1]), ("Haemers, Willem H.", [2])], metas=["Gu, Xiaofeng", "Haemers, Willem H."])
    parsed = parse_page(html.encode(), "doi", "https://alco.centre-mersenne.org/articles/10.5802/alco.197/")
    authors = parsed["authors"]
    assert [a["name"] for a in authors] == ["Gu, Xiaofeng", "Haemers, Willem H."]
    assert _affs(authors[0]) == ["Department of Computing and Mathematics University of West Georgia Carrollton, "
                                 "GA 30118, USA"]
    assert _affs(authors[1]) == ["Department of Econometrics and Operations Research Tilburg University Tilburg, "
                                 "The Netherlands"]
    assert [a["is_corresponding"] for a in authors] == [None, None]  # no icon on the page: nothing said


def test_two_addresses_and_the_corresponding_icon():
    parsed = _parse(_page([("A. One", [1, 2], True), ("B. Two", [2])]))
    one, two = parsed["authors"]
    assert len(one.affiliations) == 2 and len(two.affiliations) == 1
    assert two.affiliations[0].startswith("Department of Econometrics")
    assert (one.is_corresponding, two.is_corresponding) == (True, False)


def test_the_older_templates_glyphicon_marks_the_corresponding_author():
    # Peer Community Journal pages stored before the Bootstrap 5 template: an ORCID link, then the Bootstrap 3 icon
    old = ' <sup><span class="glyphicon glyphicon-user" title="Corresponding author" style="color:#999999"></span></sup>'
    html = _page([("A. One", [1]), ("B. Two", [2], True)]).replace(
        ' <sup><i class="bi bi-person-fill text-muted" title="Auteur correspondant"></i></sup>',
        ' <sup><a href="https://orcid.org/0000-0003-1552-4088"><img src="/static/ptf/img/orcid.svg"/></a></sup>' + old)
    parsed = _parse(html)
    assert [a.is_corresponding for a in parsed["authors"]] == [False, True]
    assert [len(a.affiliations) for a in parsed["authors"]] == [1, 1]


def test_the_envelope_titled_corresponding_author_marks_them_and_untitled_icons_do_not():
    envelope = ' <sup><i class="bi bi-envelope-fill text-muted" title="Corresponding author"></i></sup>'
    home = ' <span class="fa fa-home"></span><span class="glyphicon glyphicon-home"></span>'
    html = _page([("A. One", [1], True), ("B. Two", [2])]).replace(
        ' <sup><i class="bi bi-person-fill text-muted" title="Auteur correspondant"></i></sup>', envelope + home)
    assert [a.is_corresponding for a in _parse(html)["authors"]] == [True, False]
    html = _page([("A. One", [1]), ("B. Two", [2])]).replace('</a> ; ', '</a>' + home + ' ; ')
    assert [a.is_corresponding for a in _parse(html)["authors"]] == [None, None]


def test_untitled_or_other_titles_and_spans_around_links_mark_no_one():
    page = _page([("A. One", [1]), ("B. Two", [2])])
    for mark in (' <span class="glyphicon glyphicon-user"></span>',
                 ' <span class="glyphicon glyphicon-user" title="Not a corresponding author"></span>',
                 ' <sup class="contrib-legend-item" title="Corresponding author"></sup>'):
        html = page.replace('</a> ; ', '</a>' + mark + ' ; ')
        assert [a.is_corresponding for a in _parse(html)["authors"]] == [None, None]
    # a titled wrapper around the next author's link would credit the author before it
    html = page.replace(' ; <a class="author_link" href=\'/search?"B. Two"-c\'>B. Two',
                        ' ; <span title="Corresponding author"><a class="author_link" href=\'/search?"B. Two"-c\'>B. Two')
    html = html.replace('<span href="#aff_2"></span></a>', '<span href="#aff_2"></span></a></span>', 1)
    assert [a.is_corresponding for a in _parse(html)["authors"]] == [None, None]


def test_the_icon_legend_under_the_byline_marks_no_one():
    legend = ('<p class="mt-3 mb-0"><sup class="contrib-legend-item"><i class="bi bi-person-fill text-muted"></i>'
              '</sup>Corresponding author<br/></p>')
    parsed = _parse(_page([("A. One", [1], True), ("B. Two", [2])], aff_block=AFF_BLOCK + legend))
    assert [a.is_corresponding for a in parsed["authors"]] == [True, False]


def test_the_affiliation_superscript_links_are_not_authors():
    parsed = _parse(_page([("A. One", [1]), ("B. Two", [2])]))
    assert [a.name for a in parsed["authors"]] == ["A. One", "B. Two"]


def test_an_author_with_no_address_keeps_no_address():
    parsed = _parse(_page([("A. One", [])], aff_block=""))
    assert parsed["authors"][0].affiliations == []


def test_only_on_the_mersenne_platform():
    soup = BeautifulSoup(_page([("A. One", [1])], ptf=False), "lxml")
    assert not CentreMersenne(soup).is_publisher_specific_parser()
    soup = BeautifulSoup(_page([("A. One", [1])]), "lxml")
    assert CentreMersenne(soup).is_publisher_specific_parser()


def test_names_come_from_the_byline_not_the_metas_order():
    # metas in another order must not move one author's address to the other
    parsed = _parse(_page([("A. One", [1]), ("B. Two", [2])], metas=["B. Two", "A. One"]))
    one, two = parsed["authors"]
    assert (one.name, two.name) == ("A. One", "B. Two")
    assert one.affiliations[0].startswith("Department of Computing")
    assert two.affiliations[0].startswith("Department of Econometrics")


def test_a_name_inside_a_tag_and_the_ordinal_in_an_address_are_kept():
    block = ('<div class="affiliation-authors"><span id="aff_1"><sup>1</sup>Université Paris 5<sup>e</sup>, '
             'n<sup>o</sup> 12, France</span><br/></div>')
    html = _page([("<span>A. One</span>", [1])], aff_block=block)
    soup = BeautifulSoup(html, "lxml")
    before = str(soup)
    author = CentreMersenne(soup).parse()["authors"][0]
    assert author.name == "A. One"
    assert author.affiliations == ["Université Paris 5e, no 12, France"]
    assert str(soup) == before  # the page itself is left as it was


def test_an_address_list_outside_the_byline_is_not_used():
    html = _page([("A. One", [1])], aff_block="").replace(TAIL, f'<div class="sidebar">{AFF_BLOCK}</div>{TAIL}')
    assert _parse(html)["authors"][0].affiliations == []


def test_a_listing_of_several_articles_is_not_claimed():
    one = _page([("A. One", [1])])
    two = one.replace('<div class="article-author"', '<div class="article-author"><div>'
                      + _author("C. Three", [2]) + '</div></div><div class="article-author"', 1)
    assert not CentreMersenne(BeautifulSoup(two, "lxml")).is_publisher_specific_parser()


def test_a_page_with_no_doi_meta_is_not_claimed():
    html = _page([("A. One", [1])]).replace('<meta name="citation_doi" content="10.5802/alco.197">', '')
    assert not CentreMersenne(BeautifulSoup(html, "lxml")).is_publisher_specific_parser()


def test_icons_in_the_address_list_mark_no_one():
    block = AFF_BLOCK.replace('</span><br/></div>', '<i class="bi bi-person-fill"></i></span><br/></div>', 1)
    parsed = _parse(_page([("A. One", [1]), ("B. Two", [2])], aff_block=block))
    assert [a.is_corresponding for a in parsed["authors"]] == [None, None]


# Abstracts (oxjob #3136). Current templates print each language version in a tab and have no abstract meta, so no
# generic reader found them; a fresh copy of a Comptes Rendus page lost the abstract its older stored copy gave.
EN = ("In this Note we give a counter example to a conjecture of Malle which predicts the asymptotic behavior of the "
      "counting functions for field extensions with given Galois group and bounded discriminant.")
FR = ("Dans cette Note, nous donnons un contre-exemple à une conjecture de Malle, qui prédit le comportement "
      "asymptotique du nombre de corps de clôture galoisienne fixée et discriminant borné.")


def _tabs(*panes, wrapper='<div class="mt-4 mb-4">{}</div>', content_class="tab-content mt-2"):
    nav = '<ul class="nav nav-tabs article-tab">' + ''.join(
        f'<li class="nav-item"><a class="nav-link" data-bs-toggle="tab" href="#abstract-{lang}" lang="{lang}">'
        f'<span>{lang}</span></a></li>' for lang, _ in panes) + '</ul>'
    body = ''.join(f'<div class="tab-pane fade{" show active" if i == 0 else ""}" id="abstract-{lang}" lang="{lang}">'
                   f'<p>{text}</p></div>' for i, (lang, text) in enumerate(panes))
    return wrapper.format(f'{nav}<div class="{content_class}">{body}</div>')


def _with_abstract(block, metas=""):
    return _page([("A. One", [1])]).replace(TAIL, block + TAIL).replace('</head>', metas + '</head>')


def test_the_english_tab_is_the_abstract_whatever_tab_comes_first():
    for panes in ((("fr", FR), ("en", EN)), (("en", EN), ("fr", FR))):
        assert _parse(_with_abstract(_tabs(*panes)))["abstract"] == EN


def test_the_comptes_rendus_resumes_block_with_tabs():
    # div#abstract-html titled 'Résumés' around the tabs; the English version opens with its title in bold
    html = _with_abstract(_tabs(("fr", FR), ("en", "<strong>A title.</strong> " + EN), wrapper=(
        '<div class="acollapse in" id="abstract-html"><p class="panel-title">Résumés</p>{}</div>'),
        content_class="tab-content"))
    assert _parse(html)["abstract"] == "A title. " + EN
    parsed = parse_page(html.encode(), "doi", "https://comptes-rendus.academie-sciences.fr/mathematique/articles/x/")
    assert parsed["abstract"] == "A title. " + EN


def test_one_version_in_another_language_is_the_abstract():
    assert _parse(_with_abstract(_tabs(("fr", FR))))["abstract"] == FR


def test_one_language_twice_gives_no_abstract():
    assert _parse(_with_abstract(_tabs(("en", EN), ("fr", FR)) + _tabs(("en", EN + " Other."))))["abstract"] is None


def test_the_single_resume_block_stops_at_the_supplementary_materials():
    block = ('<div class="acollapse in" id="abstract-html"><p class="panel-title">Résumé</p>'
             f'<p>{EN}</p><p><strong>Supplementary Materials:</strong><br/>Supplementary material for this article is '
             'supplied as a separate file:</p><ul class="list-inline"><li><a href="/x/mmc1.doc">mmc1.doc</a></li></ul>'
             '</div>')
    assert _parse(_with_abstract(block))["abstract"] == EN


def test_a_name_in_the_abstract_field_is_no_abstract():
    assert _parse(_with_abstract(_tabs(("en", "D. Beltita"))))["abstract"] is None


def test_an_abstract_meta_still_wins_over_the_tabs():
    meta = f'<meta name="citation_abstract" content="{FR} {FR}">'
    assert _parse(_with_abstract(_tabs(("en", EN)), metas=meta))["abstract"] == f"{FR} {FR}"


def test_an_unusable_english_tab_gives_way_to_the_french_one():
    assert _parse(_with_abstract(_tabs(("en", "D. Beltita"), ("fr", FR))))["abstract"] == FR
    # a translated title alone, in bold, is no abstract either
    assert _parse(_with_abstract(_tabs(("en", "<strong>" + EN + "</strong>"), ("fr", FR))))["abstract"] == FR


def test_the_supplementary_files_note_inside_a_tab_is_cut():
    note = ('</p><p>Compléments : Des compléments sont fournis pour cet article dans le fichier séparé :</p>'
            '<ul class="list-inline"><li><a href="/x/suppl.pdf">suppl.pdf</a></li></ul><p>')
    html = _with_abstract(_tabs(("fr", FR + note)))
    assert _parse(html)["abstract"] == FR


def test_tabs_in_two_places_give_no_abstract():
    assert _parse(_with_abstract(_tabs(("fr", FR)) + _tabs(("en", EN))))["abstract"] is None


def test_one_language_twice_in_one_place():
    # two different English texts in the same tabs: none; the same text twice: that text
    assert _parse(_with_abstract(_tabs(("en", EN), ("fr", FR), ("en", EN + " Other."))))["abstract"] is None
    assert _parse(_with_abstract(_tabs(("en", EN), ("en", EN))))["abstract"] == EN


def test_a_bold_title_with_punctuation_after_it_or_nested_bold_is_no_abstract():
    for title in ("<strong>" + EN + "</strong>.", "<strong><b>" + EN + "</b></strong>"):
        assert _parse(_with_abstract(_tabs(("en", title), ("fr", FR))))["abstract"] == FR


def test_bare_text_after_the_supplementary_note_is_cut_too():
    html = _with_abstract(_tabs(("fr", FR + '</p><p>Compléments :</p>suppl.pdf, 2 Mo<p>')))
    assert _parse(html)["abstract"] == FR


def test_a_block_titled_with_the_supplementary_note_gives_no_abstract_and_no_error():
    block = ('<div class="acollapse in" id="abstract-html"><p class="panel-title">Compléments :</p>'
             f'<p>{EN}</p></div>')
    parsed = _parse(_with_abstract(block))
    assert parsed["abstract"] is None and [a.name for a in parsed["authors"]] == ["A. One"]
