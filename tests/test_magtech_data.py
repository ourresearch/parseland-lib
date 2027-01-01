"""Magtech's newer template (body#metaVue, the byline in a JSON record) and its oldest one (td.J_author_cn), oxjob #4532.

Markup is cut down from stored pages of 表面技术, 清华大学学报, 地理科学, 控制工程, 中国高教研究, 热带地理, 心理科学 and 预防医学."""
import json
from html import escape

import pytest

from parseland_lib.parse import parse_page
from parseland_lib.publisher.parsers.magtech_data import read_addresses, read_names

URL = "https://www.surface-techj.com/CN/10.16490/j.cnki.issn.1001-3660.2025.1"


def _page(record, lang="zh", script=False, metas=""):
    text = json.dumps(record, ensure_ascii=False)
    data = (f"<script>$(function(){{ window.metaData = {text}; init(); }});</script>" if script else
            f'<input type="hidden" id="article_metaJson" value="{escape(text)}"/>')
    return (f'<html><head><meta name="citation_language" content="{lang}"/>{metas}</head><body id="metaVue">{data}'
            f'<ul><li>{{{{article.zuoZhe_CN}}}}</li></ul></body></html>')


def _table(cn, address):
    return (f'<html><head></head><body><table><tr><td class="J_author_cn">{cn}</td></tr><tr><td>'
            f'<span class="J_author_dizhi">{address}</span></td></tr></table></body></html>')


def _parse(html, namespace="pmh"):
    out = parse_page(html.encode(), namespace, URL)
    return [(a["name"], [x["name"] for x in a["affiliations"]], bool(a["is_corresponding"])) for a in out["authors"]]


BYLINE = {"article": {"zuoZhe_CN": "陈军<sup>1</sup>, 张瑜<sup>1,2</sup>, 李伟<sup>2,&#x0002A;</sup>",
                      "zuoZhe_EN": "CHEN Jun<sup>1</sup>, ZHANG Yu<sup>1,2</sup>, LI Wei<sup>2,*</sup>"},
          "authorList": [{"name_cn": "陈军", "name_en": "CHEN Jun"}, {"name_cn": " 张瑜", "name_en": " ZHANG Yu"},
                         {"name_cn": " 李伟", "name_en": " LI Wei"}],
          "affList_cn": ["1.大连理工大学,辽宁 大连 116024; <br>2.鞍山师范学院,辽宁 鞍山 114007"],
          "affList_en": ["1. Dalian University of Technology, Dalian 116024, China; <br>2. Anshan Normal University, China"]}


@pytest.mark.parametrize("namespace", ["pmh", "doi"])
@pytest.mark.parametrize("script", [False, True])
def test_printed_byline_labels_link_addresses(namespace, script):
    one, two = "大连理工大学,辽宁 大连 116024", "鞍山师范学院,辽宁 鞍山 114007"
    assert _parse(_page(BYLINE, script=script), namespace) == [
        ("陈军", [one], False), ("张瑜", [one, two], False), ("李伟", [two], True)]


def test_english_page_reads_the_english_side():
    assert _parse(_page(BYLINE, lang="en"))[0] == (
        "CHEN Jun", ["Dalian University of Technology, Dalian 116024, China"], False)


def test_labels_in_the_author_list():
    record = {"article": {}, "authorList_cn": [
        {"name_cn": "毕军", "xref": "<sup>1</sup><sup>, </sup><sup>2</sup>"},
        {"name_cn": "王永兴", "xref": "<sup>1</sup><sup>, </sup>&#42;"}],
        "affList_cn": ['<sup class="added-by-sys">1.</sup> 北京交通大学 交通运输学院, 北京 100044', "2. 北京交通大学 实验室, 北京 100044"]}
    assert _parse(_page(record)) == [
        ("毕军", ["北京交通大学 交通运输学院, 北京 100044", "北京交通大学 实验室, 北京 100044"], False),
        ("王永兴", ["北京交通大学 交通运输学院, 北京 100044"], True)]


def test_one_address_is_everybodys():
    record = {"article": {"zuoZhe_CN": "赵剑飞, 吴德亮<sup>*</sup>"}, "affList_cn": ["（上海大学,上海市 宝山区 200444）"]}
    assert _parse(_page(record)) == [("赵剑飞", ["上海大学,上海市 宝山区 200444"], False),
                                     ("吴德亮", ["上海大学,上海市 宝山区 200444"], True)]


@pytest.mark.parametrize("addresses", [
    ["（1. 重庆文理学院，重庆 402160；2. 东华大学，上海 201620）"], ["重庆文理学院，重庆 402160；东华大学，上海 201620"],
    ["重庆文理学院，重庆 402160", "东华大学，上海 201620"]])
def test_several_addresses_and_no_labels_are_nobodys(addresses):
    page = _page({"article": {"zuoZhe_CN": ""}, "affList_cn": addresses}, metas='<meta name="authors" content="谭宇航, 肖天伦"/>')
    assert _parse(page) == [("谭宇航", [], False), ("肖天伦", [], False)]


def test_the_records_own_addresses_when_nothing_is_labelled():
    record = {"article": {}, "authorList": [{"name_cn": "黄晓鹂", "zuoZheDiZhiL_cn": ["华北煤炭医学院图书馆, 唐山 063000"]},
                                            {"name_cn": "郑志军", "zuoZheDiZhiL_cn": ["河北理工学院图书馆, 唐山 063009"]}],
              "affList_cn": ["华北煤炭医学院图书馆, 唐山 063000", "河北理工学院图书馆, 唐山 063009"]}
    assert [a[1] for a in _parse(_page(record))] == [["华北煤炭医学院图书馆, 唐山 063000"], ["河北理工学院图书馆, 唐山 063009"]]


def test_addresses_that_name_their_author():
    record = {"article": {"zuoZhe_CN": "王星曌，邬大光"},
              "affList_cn": ["王星曌，厦门大学教育研究院，福建厦门　361005；邬大光，通讯作者，厦门大学，福建厦门　361005；中国高等教育学会，北京　100191"]}
    assert [a[1] for a in _parse(_page(record))] == [
        ["厦门大学教育研究院，福建厦门 361005"], ["厦门大学，福建厦门 361005；中国高等教育学会，北京 100191"]]


def test_lettered_parts_share_the_institution_and_the_town():
    record = {"article": {"zuoZhe_CN": "宗琳<sup>1a</sup>, 王明<sup>2</sup>, 龙日升<sup>1b</sup>"},
              "affList_cn": ["1.沈阳化工大学 a.机械学院 b.装备研究所,沈阳 110142; <br>2.中建公司,南京 210000"]}
    assert [a[1] for a in _parse(_page(record))] == [
        ["沈阳化工大学 机械学院,沈阳 110142"], ["中建公司,南京 210000"], ["沈阳化工大学 装备研究所,沈阳 110142"]]


def test_oldest_template_table():
    html = _table("白瑞盈<sup>1</sup>, 李亚男<sup>2</sup>", "1.蚌埠医科大学研究生院,安徽 蚌埠 233030;<br>2.第二附属医院,安徽 蚌埠 233000")
    assert _parse(html) == [("白瑞盈", ["蚌埠医科大学研究生院,安徽 蚌埠 233030"], False),
                            ("李亚男", ["第二附属医院,安徽 蚌埠 233000"], False)]


def test_bylines_without_commas():
    assert [(a["name"], a["labels"]) for a in read_names("鞠成婷<sup>1</sup> 李 苑<sup>2</sup> 游旭群<sup>**2</sup>")] == [
        ("鞠成婷", ["1"]), ("李苑", ["2"]), ("游旭群", ["2"])]
    assert [a["name"] for a in read_names("刘灿 胡小平 刘家强")] == ["刘灿", "胡小平", "刘家强"]
    assert [a["name"] for a in read_names("郑昆颖 综述, 陈光弟 审校")] == ["郑昆颖", "陈光弟"]


def test_address_lists_in_every_print():
    assert read_addresses(["<p>（1 长安大学，西安）</p><p>（2 陕西师范大学，西安）</p>"]) == [("1", "长安大学，西安"), ("2", "陕西师范大学，西安")]
    assert read_addresses(["1. 浙江工商大学<br>2. <br>3. 浙江传媒学院"]) == [
        ("1", "浙江工商大学"), ("2", ""), ("3", "浙江传媒学院")]
    assert read_addresses(["1. 厦门大学 思明南路 2 号 361005; 2. 集美大学"]) == [
        ("1", "厦门大学 思明南路 2 号 361005"), ("2", "集美大学")]
    assert read_addresses(["1重庆大学 重庆 4000302重庆材料研究院 重庆 400700"]) == [
        ("1", "重庆大学 重庆 400030"), ("2", "重庆材料研究院 重庆 400700")]
    assert read_addresses(["①南京中医药大学　江苏<br/>②附属医院"]) == [("1", "南京中医药大学 江苏"), ("2", "附属医院")]


def test_labels_printed_as_plain_text():
    assert [(a["name"], a["labels"]) for a in read_names("李牛牛①　赵崧②")] == [("李牛牛", ["1"]), ("赵崧", ["2"])]
    assert [(a["name"], a["labels"]) for a in read_names("杨 蕾1a，徐晟云1、2，赵建2")] == [
        ("杨蕾", ["1a"]), ("徐晟云", ["1", "2"]), ("赵建", ["2"])]


def _bootstrap(names, address):
    return ('<html><head><meta name="GENERATOR" content="Beijing Magtech Co., Ltd"></head><body>'
            f'<p data-toggle="collapse" data-target="#divPanel"><span>{names}</span></p><div id="divPanel">'
            f'<address class="address"><ol><li>{address}</li></ol></address></div></body></html>')


def test_bootstrap_template_is_read_on_repository_records_too():
    address = "1. 中国科学院大学, 北京 100049; 2. 北京建筑大学, 北京 102616"
    assert [a[1] for a in _parse(_bootstrap("张紫涵<sup>1</sup>, 崔慧娟<sup>2</sup>", address))] == [
        ["中国科学院大学, 北京 100049"], ["北京建筑大学, 北京 102616"]]
    assert [a[1] for a in _parse(_bootstrap("张紫涵, 崔慧娟", address))] == [[], []]


def test_a_page_without_a_readable_record_is_not_claimed():
    html = '<html><head></head><body id="metaVue"><input id="article_metaJson" value="{broken"/></body></html>'
    assert _parse(html) == []


@pytest.mark.parametrize("address, listed", [
    # a bracket before the first label, private-use letters before the others (应用生态学报)
    ("（<sup>1</sup>沈阳应用生态研究所， 沈阳 110164； \ue00b\ue008<sup>2</sup>中国科学院大学， 北京 100049）",
     [("1", "沈阳应用生态研究所， 沈阳 110164"), ("2", "中国科学院大学， 北京 100049")]),
    ("1- School of Mathematics, Hainan <br/> 2- School of Engineering, Toowoomba",
     [("1", "School of Mathematics, Hainan"), ("2", "School of Engineering, Toowoomba")]),
    ("$1.$ School of Mathematics, Xidian University\\\\ $2.$ Corresponding author, Email address: a@b.cn",
     [("1", "School of Mathematics, Xidian University"), ("2", "")]),
    ("a Institute of Optics, Hefei;<br>b Institute of Physics, Wuhu",
     [("a", "Institute of Optics, Hefei"), ("b", "Institute of Physics, Wuhu")]),
    ("织里医院(湖州313008)；2荆州市第三人民医院；3荆州市第一人民医院",
     [("1", "织里医院(湖州313008)"), ("2", "荆州市第三人民医院"), ("3", "荆州市第一人民医院")]),
    ("附属医院 1药剂科， 2内分泌科（河南郑州 451191）",
     [("", "附属医院 1药剂科， 2内分泌科（河南郑州 451191）"), ("1", "附属医院 药剂科（河南郑州 451191）"),
      ("2", "附属医院 内分泌科（河南郑州 451191）")]),
    ("西南大学,a.地理科学学院; b.国土资源研究所,重庆 400715",
     [("", "西南大学,a.地理科学学院; b.国土资源研究所,重庆 400715"), ("a", "西南大学 地理科学学院,重庆 400715"),
      ("b", "西南大学 国土资源研究所,重庆 400715")]),
    ("Department of Urology, Argentina<br />*Correspondence: v@gmail.com (Victor)", [("", "Department of Urology, Argentina")]),
    ("1943 年生 , 四川省副省长", []),
])
def test_more_prints_of_an_address_list(address, listed):
    assert read_addresses([address]) == listed


@pytest.mark.parametrize("byline, names", [
    ("Siyuan Chen¹, Mingzhe Zhao²*", [("Siyuan Chen", ["1"]), ("Mingzhe Zhao", ["2"])]),
    ("Nan Lu$^{1, 2}$, Sanyang Liu$^{1}$ and Lixia Liu$^1$",
     [("Nan Lu", ["1", "2"]), ("Sanyang Liu", ["1"]), ("Lixia Liu", ["1"])]),
    ("辛连芳<sup>1</sup>|宋任浩<sup>2#</sup>", [("辛连芳", ["1"]), ("宋任浩", ["2"])]),
    ("Yao Guan-Xin (姚关心)<sup>a b</sup>, Gui Mei-Fang (桂美芳)<sup>c</sup>",
     [("Yao Guan-Xin", ["a", "b"]), ("Gui Mei-Fang", ["c"])]),
    ("郑继刚;李雅轩 ZHENG Ji-Gang;LI Ya-Xuan", [("郑继刚", []), ("李雅轩", [])]),
    ("V. Merin Shobi, MCA, MPhil , ME<sup>a</sup>, F. Ramesh, MSc, MTech<sup>b</sup>",
     [("V. Merin Shobi", ["a"]), ("F. Ramesh", ["b"])]),
])
def test_more_prints_of_a_byline(byline, names):
    assert [(a["name"], a["labels"]) for a in read_names(byline)] == names


def test_addresses_that_end_with_their_authors():
    record = {"article": {"zuoZhe_CN": "刘深圳, 王在斌, 娄金峰"},
              "affList_cn": ["河南科技大学第一附属医院(刘深圳);<br>郑州大学第二附属医院(王在斌、娄金峰)"]}
    assert [a for _, a, _ in _parse(_page(record))] == [
        ["河南科技大学第一附属医院"], ["郑州大学第二附属医院"], ["郑州大学第二附属医院"]]


def test_a_list_left_in_one_string_is_nobodys():
    got = _parse(_bootstrap("李雷;韩梅", "兰州交通大学土木工程学院,兰州,730070;西安铁路局汉中工务段,研究所,723000"))
    assert [a for _, a, _ in got] == [[], []]


def test_an_empty_byline_takes_the_names_of_the_meta_tag():
    metas = ('<meta name="citation_authors" content="刘  超1,2, 李文奇3"/>'
             '<meta name="citation_authors" content="Liu Chao1.2，Li Wenqi3"/>')
    page = _bootstrap("", "1. 邢台钢铁公司； 2. 线材研究中心； 3. 新光凯乐公司").replace("<head>", f"<head>{metas}", 1)
    assert _parse(page) == [("刘超", ["邢台钢铁公司", "线材研究中心"], False), ("李文奇", ["新光凯乐公司"], False)]
    assert [n for n, _, _ in _parse(page.replace("<head>", '<head><meta name="citation_language" content="en"/>', 1))] == ["Liu Chao", "Li Wenqi"]


def test_the_old_tables_other_print():
    page = ('<html><head></head><body><table><tr><td class="J_author_EN">Yu Xiaodan<sup>1</sup>,Xu Xiandong<sup>2</sup></td>'
            '</tr><tr><td>1.Tianjin University China<br/>2.Queen&rsquo;s University Belfast</td></tr></table></body></html>')
    assert _parse(page) == [("Yu Xiaodan", ["Tianjin University China"], False),
                            ("Xu Xiandong", ["Queen’s University Belfast"], False)]


@pytest.mark.parametrize("namespace", ["pmh", "doi"])
def test_the_gallery_template(namespace):
    page = ('<html><head><meta name="citation_language" content="en"/><meta name="citation_author" content="Fei Long"/>'
            '<meta name="citation_author" content="Bo Wu"/></head><body id="gallery"><ul class="main_content_top_btn_ul">'
            '<a href="javascript:;">Fei Long<sup>1,$</sup>, Bo Wu<sup>1,2</sup></a></ul><div class="Author_contribution_content">'
            '<span><sup>1</sup> Nanjing University, China;<br/><sup>2</sup> Anyou Co., Ltd.</span>'
            '<div id="correspAuthorsNoteText">Email a@b.cn</div><div class="Put_it_away">Show less</div></div></body></html>')
    assert _parse(page, namespace) == [("Fei Long", ["Nanjing University, China"], False),
                                       ("Bo Wu", ["Nanjing University, China", "Anyou Co., Ltd."], False)]


def test_notes_that_open_with_an_authors_name():
    record = {"article": {"zuoZhe_CN": "张婧婧, 牛晓杰"}, "affList_cn": None,
              "bioList_cn": [{"content": "<p>牛晓杰，北京师范大学教育技术学院博士研究生（北京 100875）；</p>"}]}
    assert [a for _, a, _ in _parse(_page(record))] == [[], ["北京师范大学教育技术学院博士研究生（北京 100875）"]]


def test_bootstrap_bylines_without_commas_or_with_the_address_inside():
    got = _parse(_bootstrap("陈泽伟<sup>1</sup> 梁诗晴<sup>1 </sup> 岳晓丽<sup>2</sup>", "<sup>1</sup>北京协和医学院；<sup>2</sup>性病控制中心"))
    assert got == [("陈泽伟", ["北京协和医学院"], False), ("梁诗晴", ["北京协和医学院"], False), ("岳晓丽", ["性病控制中心"], False)]
    got = _parse(_bootstrap("D.G.Morris(Institute of Structural Metallurgy, University of Neuchatel, Switzerland)", ""))
    assert [name for name, _, _ in got] == ["D.G.Morris"]
