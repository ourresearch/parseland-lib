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
