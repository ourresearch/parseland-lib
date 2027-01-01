"""The printed reference list on Magtech journal pages (oxjob #4531): site_references.magtech_references, one fixture per
layout and per trap. Markup cut down from stored pages of cjlc.zufe.edu.cn, hgjz.cip.com.cn, www.crjournal.org.cn,
jps.ecnu.edu.cn, hve.epri.sgcc.com.cn, jst.tsinghuajournals.com and www.surface-techj.com (1 Jan 2027)."""
import json
import subprocess
import sys

import pytest

from parseland_lib.parse import parse_page
from tests.test_magtech_fields import _byline

HEAD = ('<META NAME="GENERATOR" CONTENT="Beijing Magtech Co., Ltd">'
        '<script src="http://www.x.cn/js/modelDialog1.js"></script>')
CHECKED, NEW_HOST = "https://hve.epri.sgcc.com.cn/CN/10.1/x", "https://journal.example.cn/CN/10.1/x"
R1 = "黄思明, 解洪涛. 数字经济增值税横向分配估算[J]. 税务研究, 2022, (6): 22-27."
R2 = "Tan F. F., Gong C. Y. Regional integration and CO2 [J]. Energy, 2021, 64(254): 264-289."
R3 = "张守文. 建设全国统一大市场的税制优化路径[J]. 税务研究, 2024, (3): 63-69."
RELATED = ('<a id="relate">相关文章 <span class="badge">15</span></a><div id="collapseFour"><table><tr><td>[1]</td><td>别的文章. '
           '某期刊, 2020, 1(1): 1-2.</td></tr><tr><td>[2]</td><td>又一篇. 某期刊, 2020, 1(2): 3-4.</td></tr></table></div>')


def _read(html, url=CHECKED, ns="doi"):
    out = parse_page(html.encode(), ns, url)
    return [r["raw"] for r in out["references"] or []], out["references_complete"]


def _panel(inner, badge=None, claimed=False):
    byline = _byline("divPanel", "王翠玲, 刘建利", ["西北大学"]) if claimed else ""
    count = f' <span class="badge">{badge}</span>' if badge is not None else ""
    return (f'<html><head>{HEAD}</head><body>{byline}<h4><a id="reference">参考文献{count}</a></h4><div id="collapseThree">'
            f'<div class="panel-body"><table>{inner}</table></div></div>{RELATED}</body></html>')


def _cell(text):
    return f'<tr><td class="J_author"> {text}</td></tr>'


def _rows(*pairs):
    return "".join(f'<tr><td>{n}</td><td><span class="magtech_ref_source">{t}</span></td></tr>' for n, t in pairs)


def _new(body):
    return f'<html><head></head><body id="metaVue"><div class="main_content_center_left_one">{body}</div></body></html>'


def _box(text):
    return f'<div class="main_content_center_left_one_cankaowenxian">{text}</div>'


SLOT = ('<div m-not-empty="{{article.reference}}" class="main_content_center_left_one_cankaowenxian">{{article.reference}}'
        '</div><div id="mag_rich_ref_tab"><template><table class="mag_rich_ref_table" id="mag_rich_ref_{{custom_ref.id}}" '
        'order-1-num="{{custom_index}}"><tr><td>{{custom_ref.label}}</td><td>{{x}}</td></tr></table></template></div>')


# the older panel, on pages magtech.py claims (by their byline) and on pages it doesn't

@pytest.mark.parametrize("claimed", [False, True])
@pytest.mark.parametrize("ns", ["doi", "pmh"])
@pytest.mark.parametrize("cell", [
    f"[1] {R1} <br>[2] {R2} <br/>[3] {R3}",
    f"[1] {R1} [2] {R2} [3] {R3}",
    f"［1］{R1}<br>［2］{R2}<br>［3］{R3}",
])
def test_panel_with_the_list_in_one_cell(cell, ns, claimed):
    assert _read(_panel(_cell(cell), claimed=claimed), ns=ns) == ([R1, R2, R3], True)


@pytest.mark.parametrize("claimed", [False, True])
def test_panel_rows(claimed):
    rows = _rows(("[1]", R1), ("[2]", R2), ("", R3), ("3", R3))
    want = [R1, f"{R2} {R3}", R3]
    assert _read(_panel(rows, 3, claimed), NEW_HOST) == (want, True)  # the stated count is the evidence
    assert _read(_panel(rows, 4, claimed)) == (want, False)
    assert _read(_panel(rows, None, claimed)) == (want, True)
    assert _read(_panel(rows, None, claimed), NEW_HOST) == (want, True)  # the system is trusted, whatever the host
    assert _read(_panel(rows, 4, claimed), NEW_HOST) == (want, False)  # a count that doesn't match is not


@pytest.mark.parametrize("claimed", [False, True])
def test_row_with_the_same_number_again_is_the_translation(claimed):
    assert _read(_panel(_rows(("1", R1), ("1", R2), ("2", R3)), 2, claimed)) == ([f"{R1} {R2}", R3], True)


@pytest.mark.parametrize("claimed", [False, True])
def test_empty_panel_gives_nothing_and_related_articles_are_not_references(claimed):
    assert _read(_panel(_cell(""), claimed=claimed)) == ([], False)


def test_related_articles_nested_in_the_panel_are_cut():
    cell = f"[1] {R1}<br>[2] {R2}<br>相关文章<br>[1] 别的文章. 某期刊, 2020, 1(1): 1-2.<br>[3] 又一篇. 某期刊, 2020."
    assert _read(_panel(_cell(cell)))[0] == [R1, R2]


def test_page_of_another_platform_with_the_same_ids_is_not_read():
    html = _panel(_cell(f"[1] {R1}<br>[2] {R2}")).replace(HEAD, "")
    assert _read(html) == ([], False)


# the newer template

def test_new_template_printed_list():
    assert _read(_new(_box(f"\n[1] {R1}<br>[2] {R2}<br>[3] {R3}"))) == ([R1, R2, R3], True)


def _record(reference):
    return _new(SLOT + '<script>window.metaData = {"article":{"id":1,"reference":' + json.dumps(reference, ensure_ascii=False)
                + ',"qi":"12"}};</script>')


def test_new_template_list_in_the_page_data():
    text = f"[1] {R1}\n[2] {R2.replace('CO2', 'CO<sub>2</sub>')}\n<br/>[3] {R3.replace('张', '&#x5f20;')}"
    assert _read(_record(text)) == ([R1, R2, R3], True)


def test_only_the_articles_own_record_is_read():
    other = [{"label": "1", "citationList": [{"content": R1}]}, {"label": "2", "citationList": [{"content": R2}]}]
    related = f'<script>window.relatedArticle = {json.dumps({"referenceList": other, "reference": f"[1] {R1}"})};</script>'
    assert _read(_new(related + _box(f"[1] {R3}"))) == ([R3], True)
    assert _read(_new(related)) == ([], False)
    # two records of the article that differ: neither can be told to be its own
    html = _record(f"[1] {R1}\n[2] {R2}")
    second = f'<script>window.metaData = {json.dumps({"article": {"reference": f"[1] {R3}"}})};</script></body>'
    assert _read(html.replace("</body>", second)) == ([], False)


def _rich(place, number, *texts):
    parts = "".join(f'<div class="new_full_rich_cankaowenxian_zuozhe">{t}</div><div class="new_full_rich_cankaowenxian_zuozhe '
                    f'new_full_rich_cankaowenxian_lianjie"><a href="https://doi.org/10.1234/r{number}">https://doi.org/10.1234/'
                    f'r{number}</a></div>' for t in texts)
    return (f'<table class="mag_rich_ref_table" id="mag_rich_ref_b{number}" order-1-num="{place}"><tr><td>{number}</td><td>'
            f'{parts}<div class="mag_rich_ref_abstract"><a>本文引用 [1]</a></div></td></tr></table>')


def test_rich_rows_in_the_pages_own_order():
    html = _new(f'<div id="mag_rich_ref_list"><div id="mag_rich_ref_tab">{_rich(1, 2, R2)}{_rich(0, 1, R1, R3)}</div></div>')
    assert _read(html) == ([f"{R1} {R3}", R2], True)
    assert [r["doi"] for r in parse_page(html.encode(), "doi", CHECKED)["references"]] == ["10.1234/r1", "10.1234/r2"]
    assert _read(html.replace('order-1-num="0"', 'order-1-num="1"')) == ([], False)  # the order can't be told


def test_reference_list_in_the_page_metadata():
    rows = [{"id": "b1", "label": "1", "citationList": [{"content": R1, "doi": "10.1234/a"}, {"content": R3}]},
            {"id": "b2", "label": "2", "citationList": [{"content": R2, "url": "https://www.cnki.com.cn/x.htm"}]}]
    html = _new(SLOT + f'<script>window.metaData = {{"referenceList":{json.dumps(rows)},"x":1}};</script>')
    assert _read(html) == ([f"{R1} {R3}", R2], True)
    rows[1]["label"] = "3"
    html = _new(SLOT + f'<script>window.metaData = {{"referenceList":{json.dumps(rows)},"x":1}};</script>')
    assert _read(html)[1] is False


def test_placeholders_and_a_list_in_a_second_file_give_nothing():
    assert _read(_new(SLOT + '<script>$.getJSON("getRichHtmlJson?id=1")</script>')) == ([], False)
    assert _read(_record("")) == ([], False)


# one reference, or a list that isn't whole

@pytest.mark.parametrize("second", [f"<br>{R2}", f"<br>[1] {R2}", f" {R2}"])
def test_chinese_then_english_under_one_number_is_one_reference(second):
    assert _read(_new(_box(f"[1] {R1}{second}<br>[2] {R3}"))) == ([f"{R1} {R2}", R3], True)


@pytest.mark.parametrize("text", [
    f"[1] {R1}<br>[2] {R2}<br>[4] {R3}",  # a gap
    f"[1] {R1}<br>[2] <br>[3] {R3}",  # an entry without text
    f"[1] {R1}<br>[2] {R2}<br>[3] Kralisch S, Fasshauer M.",  # cut after the authors
    f"[1] {R1}<br>[2] {R2}<br>[3] 张守文. 2024 年建设全国统一大市场的税制优",  # cut in the title
    f"[1] {R1}<br>[2] {R2}<br>[1] {R3}<br>[3] {R3}",  # a number out of its turn: two references in one
    f"注释： ① 前人研究. 参考文献： [1] {R1}<br>[2] {R2}",  # notes before the list
    f"{R1}<br>{R2}<br>{R3}",  # no numbers
])
def test_list_without_evidence_is_kept_but_not_whole(text):
    refs, whole = _read(_new(_box(text)))
    assert len(refs) >= 2 and whole is False


def test_a_magtech_host_never_seen_is_called_whole_on_the_same_evidence():
    assert _read(_new(_box(f"[1] {R1}<br>[2] {R2}")), NEW_HOST) == ([R1, R2], True)
    assert _read(_new(_box(f"[1] {R1}<br>[3] {R2}")), NEW_HOST)[1] is False  # a gap in the numbers


def test_volume_and_year_brackets_do_not_split_an_entry():
    odd = "自然资源部. 通知(自然资办发[2023]12号)[EB/OL]. J. Chem. 2014, 12[2]: 5-9."
    assert _read(_new(_box(f"[1] {odd}<br>[2] {R2}"))) == ([odd, R2], True)


# faults two outside reviews found (1 Jan 2027)

def test_buttons_are_stripped_in_linear_time():
    code = ("from parseland_lib.site_references import _magtech_without_buttons as f\n"
            "assert f('Smith. J, 2020. ' + 'CrossRef ' * 100 + 'X').endswith('CrossRef X')\n"
            "assert f('Smith. J, 2020. ' + 'CrossRef ' * 20000).strip() == 'Smith. J, 2020.'\n"
            "assert f('Smith. J, 2020. [CrossRef] [PubMed] 本文引用 [1]') == 'Smith. J, 2020.'")
    subprocess.run([sys.executable, "-c", code], check=True, timeout=20)


@pytest.mark.parametrize("text", [
    f"[1] {R1}<br>[2] {R2} [4] {R3}",  # a gap, the last number inside a line
    f"[1] {R1}<br>[2] {R2} [3] {R3}",  # the next number inside a line: a missing break, or the entry's own words
    f"[1] {R1} [2] {R2} [4] {R3}",
    f"[1] {R1}<br>2. {R2}<br>3. {R3}",  # one bracketed number, then plain ones
    f"[1] {R1}<br>[2] {R2}<br>相关文章分析方法综述[J]. 情报, 2020, 1(1): 1-2.<br>[3] {R3}",  # a title, not a heading
    f"[1] {R1}<br>[2] {R2}<br>Related articles<br>[3] {R3}",  # the list goes on after the words
])
def test_numbers_out_of_turn_and_doubtful_cuts_are_not_whole(text):
    refs, whole = _read(_new(_box(text)))
    assert refs and whole is False


@pytest.mark.parametrize("odd", ["Smith J. Journal of Chemistry, 12[3]: 45-52, 2021.", "Smith J. J. Chem. 12[2], 5-9, 2014."])
def test_issue_in_brackets_does_not_split_the_last_reference(odd):
    assert _read(_new(_box(f"[1] {R1}<br>[2] {odd}"))) == ([R1, odd], True)
    assert _read(_new(_box(f"[1] {R1} [2] {odd}"))) == ([R1, odd], True)


def test_a_missing_break_between_two_numbered_lines():
    assert _read(_new(_box(f"[1] {R1}<br>[2] {R2} [3] {R3}<br>[4] {R1}"))) == ([R1, R2, R3, R1], True)
    assert _read(_new(_box(f"[1] {R1}<br>[2] {R2} [3] {R3}<br>[5] {R1}")))[1] is False


def test_related_articles_heading_after_the_list_ends_it_whole():
    assert _read(_panel(_cell(f"[1] {R1}<br>[2] {R2}<br>相关文章 15<br>[1] 别的文章. 某刊, 2020."))) == ([R1, R2], True)


@pytest.mark.parametrize("claimed", [False, True])
@pytest.mark.parametrize("badge", [None, 1])
def test_related_articles_nested_as_rows_are_not_references(claimed, badge):
    nested = _panel(_rows(("1", R1)), badge, claimed).replace("</table></div>", "</table>" + RELATED + "</div>", 1)
    assert _read(nested)[0] == [R1]
    marked = RELATED.replace("<td>别的文章", '<td><span class="magtech_ref_source">别的</span>').replace(
        "<td>又一篇", '<td><span class="magtech_ref_source">又一篇</span>')  # its rows marked as references' are
    nested = _panel(_rows(("1", R1)), badge, claimed).replace("</table></div>", "</table>" + marked + "</div>", 1)
    assert _read(nested) == ([R1], False)
    same = _rows(("1", R1)) + '<tr><td colspan="2">相关文章</td></tr>' + _rows(("1", R2), ("2", R3))  # one table
    assert _read(_panel(same, badge, claimed)) == ([R1], True)


@pytest.mark.parametrize("claimed", [False, True])
def test_a_stated_count_of_zero_or_nonsense_is_never_whole(claimed):
    for badge in ("0", "9" * 5000, "²"):
        assert _read(_panel(_rows(("1", R1), ("3", R2)), badge, claimed)) == ([R1, R2], False)
    for badge in ("0", "9" * 5000):
        assert _read(_panel(_rows(("1", R1), ("2", R2)), badge, claimed)) == ([R1, R2], False)
        assert _read(_panel(_cell(f"[1] {R1}<br>[2] {R2}"), badge, claimed)) == ([R1, R2], False)


def test_stray_closing_div_does_not_cut_the_list():
    assert _read(_record(f"[1] {R1}</div>[2] {R2}<br>[3] {R3}")) == ([R1, R2, R3], True)
    rows = [{"label": "1", "citationList": [{"content": f"{R1}</div> {R2}"}]}]
    assert _read(_new(f'<script>window.metaData = {json.dumps({"referenceList": rows})};</script>')) == ([f"{R1} {R2}"], True)
    assert _read(_new(_box(f"[1] {R1}</div>[2] {R2}"))) == ([R1], False)  # the page's own markup: the rest is outside


@pytest.mark.parametrize("place", ["²", "٣", "9" * 5000, ""])
def test_odd_digits_do_not_raise(place):
    assert _read(_new(f'<div id="mag_rich_ref_list">{_rich(place, 1, R1)}</div>')) == ([], False)
    assert _read(_panel(_rows((place, R1))))[1] is False


def test_two_representations_that_disagree_are_not_whole():
    rich = f'<div id="mag_rich_ref_list">{_rich(0, 1, R1)}{_rich(1, 2, R2)}</div>'
    assert _read(_new(rich + _box(f"[1] {R1}<br>[2] {R2}<br>[3] {R3}"))) == ([R1, R2], False)
    assert _read(_new(rich + _box(f"[1] {R1}<br>[2] {R2}"))) == ([R1, R2], True)


def test_null_content_is_not_the_word_none():
    def page(*contents):
        rows = [{"label": "1", "citationList": [{"content": c} for c in contents]}]
        return _new(f'<script>window.metaData = {json.dumps({"referenceList": rows})};</script>')
    assert _read(page(None, R1)) == ([R1], True)
    assert _read(page(None)) == ([], False)


@pytest.mark.parametrize("gap", ["", "\n", " \n\t"])
def test_list_that_goes_on_after_the_box_is_not_whole_whatever_white_space_stands_between(gap):
    page = _new(_box(f"[1] {R1}<br>[2] {R2}"))
    assert _read(page) == ([R1, R2], True)
    cut = page.replace("</div></div></body>", f"</div>{gap}<br>[3] {R3}</div></body>")
    assert cut != page and _read(cut) == ([R1, R2], False)
