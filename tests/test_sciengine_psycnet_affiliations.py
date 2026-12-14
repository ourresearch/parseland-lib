"""Author addresses on SciEngine and APA PsycNET full-text pages (oxjob #3447).

Markup cut down from pages rendered through Zyte's browser on 14 Dec 2026 (#3447 EXPLORE § 9). SciEngine
(sciengine.com) prints its byline and numbered addresses only after the render; its citation_author tags often repeat
the byline, and carry no addresses. PsycNET's full-text page has an author table and no meta tags.
"""
from parseland_lib.parse import parse_page

SCIENGINE_URL = "https://www.sciengine.com/SSV/doi/10.1360/SSV-2026-0307"
PSYCNET_URL = "https://psycnet.apa.org/fulltext/2024-46712-001.html"


def _sciengine(byline, addresses, tags=("FeiYun QUAN", "Liang WU"), repeat=2):
    metas = "".join(f'<meta name="citation_author" content="{n}">' for n in list(tags) * repeat)
    return ("<html><head><title>A title</title>"
            '<meta name="citation_title" content="A title">'
            f'{metas}<meta name="citation_doi" content="10.1360/SSV-2026-0307"></head><body>'
            '<div class="authors-wrapper"><div class="authors"><div class="authors-content" id="authors-content">'
            f'<div class="authors-inner" id="authors-inner">{byline}</div></div></div>'
            '<div class="authors-address"><div class="address-content" id="address-content"><div id="address-inner">'
            f"<ul>{addresses}</ul></div></div></div></div>"
            "<p>www.sciengine.com</p></body></html>")


def _author(name, sup):
    return f'<a><span class="underline">{name}</span><sup>{sup} </sup> , </a>'


def _authors(html, url):
    return [(a["name"], [x["name"] for x in a["affiliations"]]) for a in parse_page(html.encode(), "doi", url)["authors"]]


def test_sciengine_numbers_point_to_addresses_and_repeated_tags_collapse():
    html = _sciengine(
        _author("FeiYun QUAN", "1,3") + _author("Liang WU", "1,2 *"),
        '<li class="aff-item">1. <sup>1</sup> BGI Research,  Chongqing 401329,  China</li>'
        '<li class="aff-item">2. <sup>2</sup> State Key Laboratory of Genome and Multi-omics Technologies,  BGI Research,'
        "  Shenzhen 518083,  China</li>"
        '<li class="aff-item">3. <sup>3</sup> College of Life Sciences,  University of Chinese Academy of Sciences,'
        "  Beijing 100049,  China</li>")
    assert _authors(html, SCIENGINE_URL) == [
        ("FeiYun QUAN", ["BGI Research, Chongqing 401329, China",
                         "College of Life Sciences, University of Chinese Academy of Sciences, Beijing 100049, China"]),
        ("Liang WU", ["BGI Research, Chongqing 401329, China",
                      "State Key Laboratory of Genome and Multi-omics Technologies, BGI Research, Shenzhen 518083, China"]),
    ]


def test_sciengine_addresses_without_sup_labels_use_the_list_number():
    html = _sciengine(
        _author("刘学山", "1") + _author("吴维江", "2"),
        '<li class="aff-item">1. 南方电网储能股份有限公司, 广东 广州 510635</li>'
        '<li class="aff-item">2.. 中国水利水电科学研究院, 北京 100038</li>',
        tags=("刘学山", "吴维江"), repeat=1)
    assert _authors(html, SCIENGINE_URL) == [("刘学山", ["南方电网储能股份有限公司, 广东 广州 510635"]),
                                             ("吴维江", ["中国水利水电科学研究院, 北京 100038"])]


def test_sciengine_author_without_numbers_gets_the_only_address():
    html = _sciengine(_author("FeiYun QUAN", "") + _author("Liang WU", ""),
                      '<li class="aff-item">1. <sup>1</sup> BGI Research, Chongqing 401329, China</li>', repeat=1)
    assert _authors(html, SCIENGINE_URL) == [("FeiYun QUAN", ["BGI Research, Chongqing 401329, China"]),
                                             ("Liang WU", ["BGI Research, Chongqing 401329, China"])]


def test_sciengine_shell_before_the_render_gives_no_addresses():
    html = ("<html><head><title>A title</title>"
            '<meta name="citation_author" content="FeiYun QUAN"></head><body><div id="app"></div>'
            "<p>www.sciengine.com</p></body></html>")
    assert all(not affs for _, affs in _authors(html, SCIENGINE_URL))


def _psycnet(rows):
    body = "".join(f'<tr><td class="affAuthorName">\n{name}\n{extra}</td><td><ul>'
                   + "".join(f"<li>{a}</li>" for a in affs) + "</ul></td></tr>" for name, extra, affs in rows)
    return ("<html><head><title>APA PsycNet FullTextHTML page</title></head><body>"
            '<div class="articleAuthorAffsContainer ftContainerToggle"><h3 class="authorAffHeader">Author Affiliations'
            '</h3><table class="articleAuthorAffs ftContainerToggleDisplay"><thead><tr class="srOnly"><th>Authors</th>'
            f"<th>Affiliations</th></tr></thead><tbody>{body}</tbody></table></div>"
            "<p>psycnet.apa.org</p></body></html>")


def test_psycnet_fulltext_author_table_is_the_byline_with_affiliations():
    mail = ('<a class="emailLink" href="mailto:s.s.ahmad@example.edu"><img alt="email Salman Shaheen Ahmad" '
            'src="email_button.gif"/></a>')
    html = _psycnet([
        ("Salman Shaheen Ahmad", mail, ["Department of Psychology, University of Miami"]),
        ("Daniel Messinger", "", ["Department of Psychology, University of Miami",
                                  "Department of Pediatrics and Music Engineering, University of Miami"]),
    ])
    assert _authors(html, PSYCNET_URL) == [
        ("Salman Shaheen Ahmad", ["Department of Psychology, University of Miami"]),
        ("Daniel Messinger", ["Department of Psychology, University of Miami",
                              "Department of Pediatrics and Music Engineering, University of Miami"]),
    ]
