"""Thesis advisors on Chula DigiVerse pages (oxjob #4270): Chulalongkorn University's thesis pages as stored in 2025-26
(10.58837/chula.the.*, .is.*, .sp.*) print each advisor as a citation_author after the candidate, while the same page's
Dublin Core names the candidate DC.creator and the advisors DC.contributor, and its visible byline shows the candidate
alone. About 66,000 works served the advisors as co-authors. The byline drops a name the page lists only as
DC.contributor, when a DC.creator stays. Markup cut from the stored-era page of 10.58837/chula.the.2007.1037 (item
dc:38681, Wayback 2025-04-29); the URLs are stand-ins."""
from parseland_lib.parse import parse_page


def chula_head(dc_type="Thesis", creators=("Pratoomrat Tongkate",), contributors=("Warinthorn Chavasiri",),
               citation_authors=("Pratoomrat Tongkate", "Warinthorn Chavasiri"), doi="10.58837/CHULA.THE.2007.1037"):
    head = '<meta name="DC.identifier" content="%s" xml:lang="th" />' % doi if doi else ""
    head += '<meta name="DC.type" content="%s" xml:lang="th" />' % dc_type if dc_type else ""
    head += "".join('<meta name="DC.creator" content="%s" xml:lang="th" />' % n for n in creators)
    head += ('<meta name="DC.title" content="Development of brominating agents for syntheses of alkyl bromides and '
             'acid bromides" xml:lang="th" /><meta name="DC.publisher" content="Chulalongkorn University" xml:lang="th" />')
    head += "".join('<meta name="DC.contributor" content="%s" xml:lang="th" />' % n for n in contributors)
    head += ('<meta content="2007" name="citation_publication_date" /><meta content="Development of brominating agents '
             'for syntheses of alkyl bromides and acid bromides" name="citation_title" />')
    head += "".join('<meta content="%s" name="citation_author" />' % n for n in citation_authors)
    return head


def authors(head, url="https://example.org/Info/item/dc:38681"):
    html = f'<html><head><meta charset="utf-8"/>{head}</head><body></body></html>'
    return [a["name"] for a in parse_page(html.encode(), "doi", url)["authors"] or []]


def test_chula_thesis_page_names_the_candidate_alone():
    assert authors(chula_head()) == ["Pratoomrat Tongkate"]
    assert authors(chula_head(), url="https://doi.org/10.58837/chula.the.2007.1037") == ["Pratoomrat Tongkate"]


def test_two_advisors_go_in_thai_script_too():
    head = chula_head(creators=("สีวลี ศิลป์วรศาสตร์",), contributors=("อำไพ ตีรณสาร", "อินทิรา พรมพันธุ์"),
                      citation_authors=("สีวลี ศิลป์วรศาสตร์", "อำไพ ตีรณสาร", "อินทิรา พรมพันธุ์"),
                      doi="10.58837/CHULA.THE.2011.217")
    assert authors(head) == ["สีวลี ศิลป์วรศาสตร์"]


def test_senior_project_and_independent_study_are_theses_here():
    for dc_type in ("Senior Project", "Independent Study", "Dissertation"):
        assert authors(chula_head(dc_type=dc_type)) == ["Pratoomrat Tongkate"], dc_type


def test_co_authored_project_keeps_every_creator():
    head = chula_head(dc_type="Senior Project", creators=("Ann Author", "Bob Author"), contributors=("Carl Advisor",),
                      citation_authors=("Ann Author", "Bob Author", "Carl Advisor"))
    assert authors(head) == ["Ann Author", "Bob Author"]


def test_a_name_listed_as_creator_and_contributor_stays():
    head = chula_head(creators=("Pratoomrat Tongkate", "Warinthorn Chavasiri"))
    assert authors(head) == ["Pratoomrat Tongkate", "Warinthorn Chavasiri"]


def test_unchanged_when_no_creator_would_stay():
    # the byline doesn't hold the DC.creator (another spelling or script): nothing is dropped
    head = chula_head(creators=("ประทุมรัตน์ ทองเกตุ",))
    assert authors(head) == ["Pratoomrat Tongkate", "Warinthorn Chavasiri"]


def test_not_a_thesis_is_unchanged():
    assert authors(chula_head(dc_type="Article")) == ["Pratoomrat Tongkate", "Warinthorn Chavasiri"]
    assert authors(chula_head(dc_type=None)) == ["Pratoomrat Tongkate", "Warinthorn Chavasiri"]


def test_other_sites_are_unchanged():
    # other repositories use DC.contributor for co-authors, editors or departments: the rule is Chula DigiVerse's only
    assert authors(chula_head(doi="10.1234/thesis.2007.1037")) == ["Pratoomrat Tongkate", "Warinthorn Chavasiri"]
    assert authors(chula_head(doi=None)) == ["Pratoomrat Tongkate", "Warinthorn Chavasiri"]
