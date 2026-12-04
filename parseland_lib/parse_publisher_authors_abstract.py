import re

from bs4 import Tag

from parseland_lib.fast_soup import IndexedSoup
from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser
from parseland_lib.repository.parsers.parser import RepositoryParser


def _authors_of(parsed):
    return parsed if isinstance(parsed, list) else parsed.get('authors')


def _one_clean_name(author):
    name = author.get('name') if isinstance(author, dict) else getattr(author, 'name', None)
    return bool(name) and not re.search(r"[\d*]", name) and name.count(",") <= 1


_SKIP_TABLES = None
_DISPATCH_PLAN_KEY = None
_DISPATCH_PLAN = None
_DEFERRED_GENERIC = object()
_DEFERRED_NONSPEC = object()
_SPRINGER_MUT_HEADINGS = frozenset((
    "zusammenfassung", "samenvatting", "résumé", "resume", "resumen", "riassunto",
    "background", "objective", "objectives", "case presentation",
    "methods", "method", "results", "conclusion", "conclusions",
))
_TOK_RE = re.compile(r"[a-z0-9]+")
_SKIP_META_NAMES = frozenset((
    "citation_reference", "citation_abstract", "abstract", "dc.description",
    "og:description", "twitter:description", "citation_keywords", "citation_title",
    "dc.title", "citation_author", "citation_author_institution", "citation_authors",
))

# Sound over-approximation triggers for each PublisherParser subclass's authors_found().
# Derived strictly from each parser's own authors_found() / is_publisher_specific_parser() source.
# Any unknown subclass (e.g. test doubles) defaults to ("always", None).
_TRIGGER_RULES = {
    ("aaas", "AAAS"): ("av", ("property", "author")),
    ("abepro", "Abepro"): ("id", "resultado"),
    ("academicjournals", "AcademicJournals"): ("tok", "academicjournals"),
    ("acg_papers", "ACGPapers"): ("cls", "refline"),
    ("acm", "AssociationForComputingMachinery"): ("tok", "acm"),
    ("acs", "ACS"): ("cls", "loa"),
    ("actahort", "ActaHorticulturae"): ("tag", "b"),
    ("actapress", "ActaPress"): ("id", "lblAbstract"),
    ("aeph", "AEPH"): ("cls", "s4_8"),
    ("aera", "AERA"): ("tok", "aera"),
    ("aip_publishing", "AIPPublishing"): ("cls", "publicationContentAuthors"),
    ("ama", "AMA"): ("cls", "wi-fullname"),
    ("ame", "AMEPublishing"): ("cls", "authors"),
    ("americaspg", "AmericasPG"): ("msub", "american scientific publishing group"),
    ("ams", "AmericanMathematicalSociety"): ("meta_authors", None),
    ("anmaichuban", "Anmaichuban"): ("lsub", "anmaichuban.com"),
    ("aom", "AOM"): ("cls", "loa-wrapper"),
    ("apa", "AOM"): ("cls", "loa-wrapper"),
    ("apa_supplemental", "APASupplementalMaterial"): ("cls", "disclaimer"),
    ("aps", "APS"): ("multi", [("av", ("title", "list of authors")), ("cls", "article")]),
    ("aps_physics", "APSPhysics"): ("cls", "author"),
    ("asa", "AcousticalSocietyOfAmerica"): ("cls", "entryAuthor"),
    ("asce", "AmericanSocietyOfCivilEngineers"): ("multi", [("cls", "author-block"), ("av", ("property", "author"))]),
    ("ash", "AmericanSocietyOfHematology"): ("cls", "al-author-name"),
    ("asj", "TheAstronomicalJournal"): ("cls", "author"),
    ("asm", "ASM"): ("av", ("property", "author")),
    ("asm_international", "ASMInternational"): ("tok", ("astm", "asme")),
    ("atlantis_press", "AtlantisPress"): ("tok", "atlantis"),
    ("auctoresonline", "Auctores"): ("tok", "auctoresonline"),
    ("austinpublishinggroup", "AustinPublishingGroup"): ("cls", "subline"),
    ("authorea", "Authorea"): ("cls", "author-popover"),
    ("begellhouse", "BegellHouse"): ("tok", ("begell", "begel")),
    ("benjamins", "Benjamins"): ("tok", "benjamins"),
    ("bentham", "BenthamScience"): ("multi", [("tok", ("eurekaselect", "benthamscience")), ("lsub", ("eurekaselect.com", "benthamscience.com"))]),
    ("biblioscout", "BiblioScout"): ("cls", "block--product"),
    ("bibliovault", "BiblioVault"): ("lsub", "bibliovault.org"),
    ("bloomsbury_collections", "BloomsburyCollections"): ("cls", "book-author"),
    ("bmj", "BMJ"): ("multi", [("cls", "contributor-list"), ("av", ("name", "citation_author")), ("tok", "bmj")]),
    ("bmstu", "Bmstu"): ("msub", ("баумана", "bauman", "bmstu", "инженерный журнал: наука и инновации", "engineering journal: science", "известия высших учебных заведений. машиностроение")),
    ("brill", "Brill"): ("cls", "contributor-line"),
    ("cadmus", "CadmusPress"): ("cls_sub", "affiliationlist"),
    ("cairn", "CAIRN"): ("multi", [("cls", "auteur"), ("id", "decoupe-bibliographie")]),
    ("chemical_society_japan", "CSJ"): ("cls_sub", "contribauthor"),
    ("chicago", "Chicago"): ("multi", [("cls", "author-name"), ("id", "authornames")]),
    ("chinese_journal_derm", "ChineseJournalOfDermatology"): ("av", ("name", "citation_authors")),
    ("classiques_uqac", "ClassiquesUQAC"): ("cls", "titrecollection"),
    ("clinicaltrials", "ClinicalTrialsGov"): ("tok", "clinicaltrials"),
    ("cnki", "Cnki"): ("lsub", "cnki.net/"),
    ("confex", "Confex"): ("cls", "paperauthors"),
    ("copernicus", "Copernicus"): ("cls", "authors-full"),
    ("csiro", "CSIRO"): ("tok", "csiro"),
    ("cuni_cz", "CuniMedicalJournals"): ("cls", "abstract-authors"),
    ("cup", "CUP"): ("multi", [("cls", "author"), ("tok", "cambridge")]),
    ("dbpia", "DBpia"): ("cls", ("thesisDetail__author", "thesisDetail__authorList", "thesisInfoArea")),
    ("dbpia", "Earticle"): ("cls", "art-detail"),
    ("de_gruyter", "DeGruyter"): ("multi", [("meta_authors", None), ("cls", ("contributor", "contributor-dgb"))]),
    ("de_gruyter_open", "DeGruyterOpen"): ("msub", "sciendo-parsed"),
    ("dergipark", "DergiPark"): ("tok", "uds"),
    ("digital_commons", "DigitalCommons"): ("bepress", None),
    ("dove", "Dove"): ("cls", "article-inner_html"),
    ("duke", "Duke"): ("never", None),
    ("duncker_humblot", "DunckerHumblot"): ("tok", "humblot"),
    ("ecologica", "Ecologica"): ("msub", "生态学报"),
    ("editoraomnisscientia", "EditoraOmnisScientia"): ("cls", "ebook_topo"),
    ("editorial_system", "EditorialSystem"): ("id", "articleDetailsId"),
    ("editorum", "Editorum"): ("cls", "author-list-item"),
    ("edizioni_minerva_medica", "EMM"): ("tag", "h4"),
    ("edp_sciences", "EDPSciences"): ("cls", "article-authors"),
    ("egyptian_knowledge_bank", "EgyptianKnowledgeBank"): ("av", ("name", "citation_author")),
    ("elibrary_ru", "ELibraryRu"): ("cls", "bigtext"),
    ("elife", "ELifeReviewedPreprint"): ("cls", "author-list__author"),
    ("elsevier_bv", "ElsevierBV"): ("multi", [("cls", ("author", "author-group", "author-name")), ("av", ("name", "citation_author")), ("id", "article_auteurs")]),
    ("emerald", "Emerald"): ("cls", "m:contributor-display"),
    ("emh_swiss_medical", "EMHSwissMedical"): ("tok", ("emh", "bullmed")),
    ("eprints", "EPrints"): ("tok", "eprints"),
    ("escholarship", "EScholarship"): ("tok", "escholarship"),
    ("eudl", "EUDL"): ("cls", "author-list"),
    ("extrica", "Extrica"): ("tok", ("extrica", "jvejournals", "jve")),
    ("f1000", "F1000"): ("cls", "asset-authors"),
    ("figshare", "Figshare"): ("tok", "figshare"),
    ("fortunejournals", "FortuneJournals"): ("msub", "fortune journals"),
    ("founder", "Founder"): ("founder", None),
    ("frontiers", "Frontiers"): ("multi", [("tok", ("frontiersin", "3389")), ("cls", "JournalAbstract")]),
    ("galenos", "Galenos"): ("multi", [("tok", "d2v96fxpocvxx"), ("lsub", "d2v96fxpocvxx.cloudfront.net")]),
    ("gavin_publishers", "GavinPublishers"): ("msub", "gavin publishers"),
    ("geoscan", "Geoscan"): ("msub", "geoscan"),
    ("gramota", "Gramota"): ("multi", [("tok", "gramota"), ("lsub", "/gramota.css")]),
    ("hans", "HansPublishers"): ("msub", ("hans publishers", "汉斯出版社")),
    ("hindawi", "Hindawi"): ("cls", ("article_authors", "articleHeader__authors")),
    ("iafor", "IAFOR"): ("tok", "iafor"),
    ("ieee", "IEEE"): ("tag", "script"),
    ("igi_global", "IGIGlobal"): ("id_sub", "lblaffiliates"),
    ("ijisrt", "IJISRT"): ("id", "authors"),
    ("ijpr_online", "IJPROnline"): ("tok", ("viewarticledetail", "viewspecialarticledetail")),
    ("inderscience", "InderScience"): ("cls_sub", "tab-mobile"),
    ("indianjournals", "IndianJournals"): ("lsub", "ijor_css/"),
    ("ingenta_connect", "IngentaConnect"): ("multi", [("av", ("name", "IC.identifier")), ("lsub", "labs.ingenta.com/")]),
    ("intechopen", "IntechOpen"): ("id", "section-chapter-and-author"),
    ("iop", "IOP"): ("multi", [("av", ("name", "citation_author")), ("msub", "dc.creator"), ("cls", ("author-list__name", "wd-jnl-art-abstract"))]),
    ("ios", "IOSPress"): ("msub", "ios press"),
    ("isca_archive", "ISCAArchive"): ("cls", "w3-card"),
    ("iucn_red_list", "IUCNRedList"): ("tok", "iucnredlist"),
    ("iupac_gold_book", "IupacGoldBook"): ("tok", "goldbook"),
    ("jaypee_digital", "JaypeeDigital"): ("msub", "jaypeedigital"),
    ("jci", "JCI"): ("tok", "jci"),
    ("jle", "JLE"): ("cls", "tab_content"),
    ("jmir", "JMIR"): ("cls", "authors-list"),
    ("journalagent", "JournalAgent"): ("cls", "JAgAuthors"),
    ("jove", "JoVE"): ("tok", "jove"),
    ("jsme", "JSME"): ("cls", "global-authors-name-tags"),
    ("jstor", "JSTOR"): ("tok", "jstor"),
    ("juniperpublishers", "JuniperPublishers"): ("cls", "authors"),
    ("jurpc", "JurPC"): ("tok", "jurpc"),
    ("karger", "Karger"): ("cls", ("al-author-name", "autoren")),
    ("kci_portal", "KCIPortal"): ("lsub", "/kciportal/resources/landing/"),
    ("kiss", "KISS"): ("tok", "kstudy"),
    ("koreamed_xmlink", "KoreaMedXMLink"): ("cls", ("capture-id", "author_layer", "ref_layer")),
    ("korean_article_php", "KoreanArticlePhp"): ("cls", "fulltext-wrap"),
    ("korean_jats", "KoreanJatsPreview"): ("id", "article-front"),
    ("korean_jats", "NurimediaXmlViewer"): ("cls", "NURIMEDIAXML"),
    ("koreascience", "KoreaScience"): ("msub", "| korea science"),
    ("lexxion", "Lexxion"): ("msub", "lexxion"),
    ("lippincott", "Lippincott"): ("multi", [("cls", "al-author-name"), ("id", "ejp-article-authors")]),
    ("magtech", "Magtech"): ("multi", [("msub", ("magtech", "玛格泰克")), ("lsub", "js/modeldialog1.js")]),
    ("mary_ann_liebert", "MaryAnnLiebert"): ("cls_sub", "tab-mobile"),
    ("mdpi", "MDPI"): ("multi", [("cls", "art-authors"), ("av", ("data-testid", "article-author"))]),
    ("mecs_press", "MECSPress"): ("msub", "mecs press"),
    ("medcrave", "MedCrave"): ("msub", "medcrave"),
    ("mediasphera", "MediaSphera"): ("cls", "author__list-item"),
    ("medigraphic", "Medigraphic"): ("tok", "medigraphic"),
    ("medknow", "MedKnow"): ("cls", "articleAuthor"),
    ("medvestnik", "Medvestnik"): ("multi", [("cls", ("authors", "quote")), ("id", "page-archive-article")]),
    ("morressier", "Morressier"): ("tok", "morressier"),
    ("nanoge", "NanoGe"): ("tok", "nanoge"),
    ("nas", "NationalAcademyOfScience"): ("id_sub", "author-popups"),
    ("naturalspublishing", "NaturalSciencesPublishing"): ("msub", "natural sciences publishing"),
    ("nayka", "Nayka"): ("tok", ("nayka", "economy", "agrosvit", "investplan")),
    ("nbpublish", "NBPublish"): ("tok", "nbpublish"),
    ("nbuv_irbis", "NbuvIrbis"): ("tok", "i21dbn"),
    ("nejm", "NewEnglandJournalOfMedicine"): ("cls", "m-article-header__authors"),
    ("oatext", "OAText"): ("cls", "custom-tootip-head"),
    ("omp", "OpenMonographPress"): ("msub", "open monograph press"),
    ("openedition", "OpenEdition"): ("multi", [("id", ("authors", "anchor-persons")), ("tok", "openedition")]),
    ("optica", "Optica"): ("id", "authorAffiliations"),
    ("opticsjournal", "OpticsJournal"): ("cls", "ArticleContent"),
    ("osti", "OSTIBiblio"): ("cls", "biblio-page"),
    ("oxford", "Oxford"): ("always", None),
    ("pensoft", "PensoftArpha"): ("cls", "AOF-Single-Author-Preview"),
    ("permagon", "PermagonPress"): ("cls", "al-author-name"),
    ("plos", "PLOS"): ("cls", "title-authors"),
    ("psychopharmacologyinstitute", "PsychopharmacologyInstitute"): ("tok", "psychopharmacologyinstitute"),
    ("psyjournals", "PsyJournals"): ("tok", "psyjournals"),
    ("puc_rio_maxwell", "PucRioMaxwell"): ("cls", "txtformNormal"),
    ("qeios", "Qeios"): ("tok", "qeios"),
    ("qikanby", "Qikanby"): ("tok", "qikanby"),
    ("ras", "RussianAcademyOfSciences"): ("cls", "clearfix"),
    ("rcin", "RCIN"): ("tok", "rcin"),
    ("rcn", "RoyalCollegeOfNursing"): ("tok", "rcni"),
    ("research_square", "ResearchSquare"): ("cls", "authors-expanded"),
    ("rfppl", "RedFlower"): ("cls", "articleTitle"),
    ("rhhz", "Rhhz"): ("cls", "authorTag"),
    ("rjptonline", "RJPTOnline"): ("id", "ContentPlaceHolder1_AuthorAddress"),
    ("royal_society", "RoyalSociety"): ("av", ("title", "list of authors")),
    ("rsc", "RSC"): ("multi", [("cls", ("article__author-link", "article-abstract__heading")), ("av", ("name", "citation_abstract")), ("cls_sub", "abstract")]),
    ("rsis", "RSISInternational"): ("tok", "rsisinternational"),
    ("rsna", "Radiology"): ("tag", "meta"),
    ("rxiv", "RXIV"): ("multi", [("cls", "author-tooltip-0"), ("av", ("name", "citation_author"))]),
    ("s_citation", "SCitation"): ("cls", "contrib-author"),
    ("sage", "Sage"): ("cls", ("authors", "core-authors", "name", "meta-list")),
    ("schweizerbart", "Schweizerbart"): ("cls", "paper_abstract"),
    ("scialert", "ScienceAlert"): ("tok", "scialert"),
    ("scielo", "SciELO"): ("cls", "contribGroup"),
    ("scielo", "SciELOClassic"): ("tok", "scielo"),
    ("scielo_preprints", "ScieloPreprints"): ("cls", "authors"),
    ("science_gate", "ScienceGate"): ("msub", "science-gate.com"),
    ("sciencedirect", "ScienceDirect"): ("multi", [("cls", "author"), ("id", "author-group")]),
    ("scindeks", "SCIndeks"): ("cls", "cl_aut"),
    ("scirp", "SciRP"): ("id", "JournalInfor_div_paper"),
    ("sciscanpub", "SciScanPub"): ("cls", "Main_articlescontents"),
    ("scitepress", "SciTePress"): ("id", "ContentPlaceHolder1_LinkPaperPage_LinkPaperContent_AuthorsRepeater_LabelAuthor_0"),
    ("silverchair_books", "SilverchairBooks"): ("cls", ("widget-ChapterTopInfo", "widget-BookToc")),
    ("sinaweb", "Sinaweb"): ("av", ("name", "citation_id")),
    ("sissa_pos", "SissaPoS"): ("tok", "sissa"),
    ("socialscienceregistry", "AEARCTRegistry"): ("cls", "tagline"),
    ("spandidos", "Spandidos"): ("id", "authorshipNames"),
    ("spie", "SPIE"): ("id", "affiliations"),
    ("springer", "Springer"): ("always", None),
    ("springer_material", "SpringerMaterial"): ("id", "authors"),
    ("ssrn", "SSRN"): ("cls", "authors"),
    ("taylor", "Taylor"): ("multi", [("cls", "publicationContentAuthors"), ("av", ("type", "application/ld+json"))]),
    ("techscience", "TechSciencePress"): ("cls", "bq2"),
    ("texilajournal", "TexilaJournal"): ("tag", "h3"),
    ("the_conversation", "TheConversation"): ("cls", "content-authors-group"),
    ("thieme", "Thieme"): ("multi", [("cls", "authors"), ("av", ("name", "citation_author")), ("id", "abstract")]),
    ("trans_tech", "TransTechPub"): ("msub", "trans tech"),
    ("tren", "TREN"): ("tok", "tren"),
    ("tsu_ru", "TsuVital"): ("tok", "tsu"),
    ("ubiquity", "Ubiquity"): ("ubiquity", None),
    ("ucal_press", "UniversityOfCalifornia"): ("cls", "al-author-name"),
    ("universum7", "Universum7"): ("tok", "7universum"),
    ("usz_edu_pl", "UniversityOfSzczecinPress"): ("tok", "wnus"),
    ("utp", "UniversityOfTorontoPress"): ("cls", "contribDegrees"),
    ("wiley", "Wiley"): ("multi", [("cls", "loa-authors"), ("tok", "wiley")]),
    ("wjgnet", "Wjgnet"): ("msub", "baishideng"),
    ("wolfram_demonstrations", "WolframDemonstrations"): ("tok", "wolfram"),
    ("world_scientific", "WorldScientific"): ("cls", "loa-wrapper"),
    ("yektaweb", "Yektaweb"): ("msub", "yektaweb"),
}

# Sound O(1) spec_gates: checked ONLY when has_nonspec_affs is True and is_ro is True.
# If False, is_publisher_specific_parser() is guaranteed False (and cannot raise).
# Tuple of lowercase substrings to check in mstr (OR) or special callable (bc, bi, bt, mstr, lsstr).
_SPEC_MSTR_ANY = {
    ("aaas", "AAAS"): ("science.org",),
    ("aip_publishing", "AIPPublishing"): ("aip.scitation.org", "aip publishing"),
    ("ama", "AMA"): ("jamanetwork.com",),
    ("ams", "AmericanMathematicalSociety"): ("american mathematical society",),
    ("aom", "AOM"): ("aom.org",),
    ("apa", "AOM"): ("aom.org",),
    ("aps", "APS"): ("journals.aps.org", "journals.physiology.org"),
    ("aps_physics", "APSPhysics"): ("physics.aps.org",),
    ("asa", "AcousticalSocietyOfAmerica"): ("asa.scitation",),
    ("asce", "AmericanSocietyOfCivilEngineers"): ("ascelibrary.org",),
    ("ash", "AmericanSocietyOfHematology"): ("ashpublications.org",),
    ("asj", "TheAstronomicalJournal"): ("astronomical journal",),
    ("asm", "ASM"): ("journals.asm.org",),
    ("bmj", "BMJ"): ("bmj.com",),
    ("brill", "Brill"): ("brill.com",),
    ("cadmus", "CadmusPress"): ("the association for research in vision and ophthalmology",),
    ("cairn", "CAIRN"): ("cairn.info",),
    ("chemical_society_japan", "CSJ"): ("journal.csj.jp",),
    ("chicago", "Chicago"): ("journals.uchicago.edu", "theory of computing"),
    ("chinese_journal_derm", "ChineseJournalOfDermatology"): ("中华皮肤科杂志",),
    ("cup", "CUP"): ("cambridge.org",),
    ("de_gruyter", "DeGruyter"): ("degruyter.com", "degruyterbrill.com"),
    ("dove", "Dove"): ("dovepress.com",),
    ("edizioni_minerva_medica", "EMM"): ("minervamedica.it",),
    ("egyptian_knowledge_bank", "EgyptianKnowledgeBank"): ("journals.ekb.eg",),
    ("elsevier_bv", "ElsevierBV"): ("sciencedirect", "elsevier", "cell.com", "thelancet.com"),
    ("emerald", "Emerald"): ("emerald.com",),
    ("f1000", "F1000"): ("f1000",),
    ("hindawi", "Hindawi"): ("hindawi.com",),
    ("ieee", "IEEE"): ("ieee.org",),
    ("igi_global", "IGIGlobal"): ("igi-global.com",),
    ("inderscience", "InderScience"): ("inderscienceonline.com",),
    ("jle", "JLE"): ("jle.com",),
    ("jmir", "JMIR"): ("jmir.org",),
    ("jsme", "JSME"): ("www.jstage",),
    ("karger", "Karger"): ("karger.com",),
    ("mary_ann_liebert", "MaryAnnLiebert"): ("liebertpub.com",),
    ("mdpi", "MDPI"): ("mdpi.com",),
    ("nas", "NationalAcademyOfScience"): ("pnas.org",),
    ("nejm", "NewEnglandJournalOfMedicine"): ("nejm.org",),
    ("openedition", "OpenEdition"): ("openedition.org",),
    ("optica", "Optica"): ("optica.org",),
    ("permagon", "PermagonPress"): ("iwa publishing", "iwaponline.com"),
    ("plos", "PLOS"): ("plos.org",),
    ("research_square", "ResearchSquare"): ("researchsquare.com",),
    ("royal_society", "RoyalSociety"): ("royalsocietypublishing.org",),
    ("rsc", "RSC"): ("pubs.rsc.org", "books.rsc.org"),
    ("rsna", "Radiology"): ("rsna.org",),
    ("rxiv", "RXIV"): ("medrxiv.org", "biorxiv.org"),
    ("s_citation", "SCitation"): ("scitation.org",),
    ("sage", "Sage"): ("journals.sagepub.com", "sk.sagepub.com"),
    ("scielo", "SciELO"): ("www.scielo.br",),
    ("sciencedirect", "ScienceDirect"): ("sciencedirect.com",),
    ("springer", "Springer"): (
        "link.springer.com", "springeropen.com", "springermedizin.de",
        "springerpflege.de", "mijn.bsl.nl", "nature.com",
        "biomedcentral.com", "springermaterials",
    ),
    ("springer_material", "SpringerMaterial"): ("springermaterials",),
    ("ssrn", "SSRN"): ("papers.ssrn.com",),
    ("taylor", "Taylor"): ("tandfonline.com", "taylorfrancis.com"),
    ("thieme", "Thieme"): ("thieme",),
    ("ucal_press", "UniversityOfCalifornia"): ("university of california press",),
    ("utp", "UniversityOfTorontoPress"): ("utpjournals.press",),
    ("wiley", "Wiley"): ("onlinelibrary.wiley.com", "wiley online library"),
    ("world_scientific", "WorldScientific"): ("world scientific",),
}


def _check_founder_trigger(bt, c_by_tag=None):
    if c_by_tag is not None:
        htmls = c_by_tag.get("html")
        if htmls and "data-n-head-ssr" in htmls[0].attrib:
            return True
        bodies = c_by_tag.get("body")
        if bodies:
            for c in bodies[0]:
                if c.tag == "script" and len(c) == 0:
                    t = c.text
                    if t and t.lstrip().startswith("window.__NUXT__"):
                        return True
        return False
    htmls = bt.get("html")
    if htmls and "data-n-head-ssr" in htmls[0].attrs:
        return True
    bodies = bt.get("body")
    if bodies:
        ch = bodies[0]._ch
        if ch is None:
            ch = bodies[0].contents
        for c in ch:
            if type(c) is Tag and c.name == "script":
                sch = c._ch
                if sch is not None:
                    if len(sch) == 1 and isinstance(sch[0], str) and sch[0].lstrip().startswith("window.__NUXT__"):
                        return True
                elif (c.string or "").lstrip().startswith("window.__NUXT__"):
                    return True
    return False


def _check_ubiquity_trigger(bi, bt, lsstr, c_by_tag=None):
    if "__NEXT_DATA__" in bi or "journal-assets.ubiquity.press" in lsstr:
        return True
    if c_by_tag is not None:
        for tname in ("head", "body"):
            tags = c_by_tag.get(tname)
            if not tags:
                continue
            for c in tags[0]:
                if c.tag == "script" and len(c) == 0:
                    t = c.text
                    if t:
                        s = t.lstrip()
                        if s.startswith("self.__next_f") or s.startswith("(self.__next_f"):
                            return True
        return False
    for tname in ("head", "body"):
        tags = bt.get(tname)
        if not tags:
            continue
        ch = tags[0]._ch
        if ch is None:
            ch = tags[0].contents
        for c in ch:
            if type(c) is Tag and c.name == "script":
                sch = c._ch
                if sch is not None:
                    if len(sch) == 1 and isinstance(sch[0], str):
                        s = sch[0].lstrip()
                        if s.startswith("self.__next_f") or s.startswith("(self.__next_f"):
                            return True
                else:
                    s = (c.string or "").lstrip()
                    if s.startswith("self.__next_f") or s.startswith("(self.__next_f"):
                        return True
    return False


def _get_skip_tables():
    global _SKIP_TABLES
    if _SKIP_TABLES is None:
        from parseland_lib.publisher.parsers.aaas import AAAS
        from parseland_lib.publisher.parsers.acs import ACS
        from parseland_lib.publisher.parsers.ame import AMEPublishing
        from parseland_lib.publisher.parsers.ams import AmericanMathematicalSociety
        from parseland_lib.publisher.parsers.aom import AOM as AOM1
        from parseland_lib.publisher.parsers.apa import AOM as AOM2
        from parseland_lib.publisher.parsers.aps import APS
        from parseland_lib.publisher.parsers.aps_physics import APSPhysics
        from parseland_lib.publisher.parsers.asa import AcousticalSocietyOfAmerica
        from parseland_lib.publisher.parsers.asce import AmericanSocietyOfCivilEngineers
        from parseland_lib.publisher.parsers.ash import AmericanSocietyOfHematology
        from parseland_lib.publisher.parsers.bmj import BMJ
        from parseland_lib.publisher.parsers.brill import Brill
        from parseland_lib.publisher.parsers.chicago import Chicago
        from parseland_lib.publisher.parsers.copernicus import Copernicus
        from parseland_lib.publisher.parsers.csiro import CSIRO
        from parseland_lib.publisher.parsers.cup import CUP
        from parseland_lib.publisher.parsers.de_gruyter import DeGruyter
        from parseland_lib.publisher.parsers.edizioni_minerva_medica import EMM
        from parseland_lib.publisher.parsers.egyptian_knowledge_bank import EgyptianKnowledgeBank
        from parseland_lib.publisher.parsers.elsevier_bv import ElsevierBV
        from parseland_lib.publisher.parsers.emerald import Emerald
        from parseland_lib.publisher.parsers.ieee import IEEE
        from parseland_lib.publisher.parsers.inderscience import InderScience
        from parseland_lib.publisher.parsers.iop import IOP
        from parseland_lib.publisher.parsers.jci import JCI
        from parseland_lib.publisher.parsers.karger import Karger
        from parseland_lib.publisher.parsers.lippincott import Lippincott
        from parseland_lib.publisher.parsers.mary_ann_liebert import MaryAnnLiebert
        from parseland_lib.publisher.parsers.mdpi import MDPI
        from parseland_lib.publisher.parsers.nas import NationalAcademyOfScience
        from parseland_lib.publisher.parsers.oxford import Oxford
        from parseland_lib.publisher.parsers.permagon import PermagonPress
        from parseland_lib.publisher.parsers.plos import PLOS
        from parseland_lib.publisher.parsers.rsc import RSC
        from parseland_lib.publisher.parsers.rsna import Radiology
        from parseland_lib.publisher.parsers.rxiv import RXIV
        from parseland_lib.publisher.parsers.sage import Sage
        from parseland_lib.publisher.parsers.silverchair_books import SilverchairBooks
        from parseland_lib.publisher.parsers.spie import SPIE
        from parseland_lib.publisher.parsers.springer import Springer
        from parseland_lib.publisher.parsers.taylor import Taylor
        from parseland_lib.publisher.parsers.thieme import Thieme
        from parseland_lib.publisher.parsers.ucal_press import UniversityOfCalifornia
        from parseland_lib.publisher.parsers.wiley import Wiley
        from parseland_lib.publisher.parsers.world_scientific import WorldScientific

        skip_before_af = frozenset((
            AAAS, APSPhysics, Brill, Chicago, CUP, DeGruyter, EMM,
            EgyptianKnowledgeBank, Emerald, IEEE, MaryAnnLiebert, MDPI,
            Oxford, PermagonPress, Radiology, Thieme,
            UniversityOfCalifornia, Wiley,
        ))

        always_mut = frozenset((
            AMEPublishing, AcousticalSocietyOfAmerica,
            AmericanSocietyOfCivilEngineers, Copernicus, CSIRO, InderScience,
            JCI, NationalAcademyOfScience, PLOS,
            SilverchairBooks, SPIE, WorldScientific,
        ))

        cond_mut = frozenset((
            ElsevierBV, BMJ, RSC, Sage, Springer,
            AmericanMathematicalSociety, AOM1, AOM2,
            AmericanSocietyOfHematology, Karger, Taylor,
            APS, Lippincott,
        ))

        _SKIP_TABLES = (
            skip_before_af, always_mut, cond_mut,
            ElsevierBV, BMJ, RSC, Sage, Springer,
            AmericanMathematicalSociety, AOM1, AOM2,
            AmericanSocietyOfHematology, Karger, Taylor,
            APS, Lippincott, Oxford, IOP, DeGruyter,
            PermagonPress, EgyptianKnowledgeBank, Radiology, RXIV,
        )
    return _SKIP_TABLES


def _get_dispatch_plan(subs):
    global _DISPATCH_PLAN_KEY, _DISPATCH_PLAN
    key = tuple(subs)
    if _DISPATCH_PLAN_KEY == key:
        return _DISPATCH_PLAN

    cls_map = {}
    id_map = {}
    av_map = {}
    tok_map = {}
    tag_map = {}
    msub_list = []
    lsub_list = []
    cls_sub_list = []
    id_sub_list = []
    bepress_idxs = []
    meta_auth_idxs = []
    founder_idxs = []
    ubiquity_idxs = []
    always_idxs = []
    spec_mstr_by_cls = {}

    def add_rule(i, kind, arg):
        if kind == "always":
            always_idxs.append(i)
        elif kind == "never":
            pass
        elif kind == "cls":
            for c in (arg if isinstance(arg, tuple) else (arg,)):
                cls_map.setdefault(c, []).append(i)
        elif kind == "id":
            for x in (arg if isinstance(arg, tuple) else (arg,)):
                id_map.setdefault(x, []).append(i)
        elif kind == "av":
            items = arg if (isinstance(arg, tuple) and arg and isinstance(arg[0], tuple)) else (arg,)
            for av in items:
                av_map.setdefault(av, []).append(i)
        elif kind == "tok":
            for t in (arg if isinstance(arg, tuple) else (arg,)):
                tok_map.setdefault(t, []).append(i)
        elif kind == "tag":
            for t in (arg if isinstance(arg, tuple) else (arg,)):
                tag_map.setdefault(t, []).append(i)
        elif kind == "msub":
            for s in (arg if isinstance(arg, tuple) else (arg,)):
                msub_list.append((s, i))
        elif kind == "lsub":
            for s in (arg if isinstance(arg, tuple) else (arg,)):
                lsub_list.append((s, i))
        elif kind == "cls_sub":
            cls_sub_list.append((arg, i))
        elif kind == "id_sub":
            id_sub_list.append((arg, i))
        elif kind == "bepress":
            bepress_idxs.append(i)
        elif kind == "meta_authors":
            meta_auth_idxs.append(i)
        elif kind == "founder":
            founder_idxs.append(i)
        elif kind == "ubiquity":
            ubiquity_idxs.append(i)
        elif kind == "multi":
            for sk, sa in arg:
                add_rule(i, sk, sa)

    for i, cls in enumerate(subs):
        if cls is GenericPublisherParser:
            always_idxs.append(i)
            continue
        ck = (cls.__module__.rsplit(".", 1)[-1], cls.__name__)
        rule = _TRIGGER_RULES.get(ck)
        if rule is None:
            always_idxs.append(i)
        else:
            add_rule(i, rule[0], rule[1])
        sm = _SPEC_MSTR_ANY.get(ck)
        if sm is not None:
            spec_mstr_by_cls[cls] = sm

    _DISPATCH_PLAN = (
        cls_map, frozenset(cls_map),
        id_map, frozenset(id_map),
        av_map, frozenset(av_map),
        tok_map, frozenset(tok_map),
        tag_map, frozenset(tag_map),
        tuple(msub_list), tuple(lsub_list),
        tuple(cls_sub_list), tuple(id_sub_list),
        tuple(bepress_idxs), tuple(meta_auth_idxs),
        tuple(founder_idxs), tuple(ubiquity_idxs),
        tuple(always_idxs), spec_mstr_by_cls,
    )
    _DISPATCH_PLAN_KEY = key
    return _DISPATCH_PLAN


def _collect_candidates(soup, idx, has_meta_authors, plan):
    (
        cls_map, cls_keys,
        id_map, id_keys,
        av_map, av_keys,
        tok_map, tok_keys,
        tag_map, tag_keys,
        msub_list, lsub_list,
        cls_sub_list, id_sub_list,
        bepress_idxs, meta_auth_idxs,
        founder_idxs, ubiquity_idxs,
        always_idxs, _spec_mstr_by_cls,
    ) = plan

    bc = idx.by_class
    bi = idx.by_id
    bt = idx.by_tag
    bav = idx.by_attr_val

    cands = set(always_idxs)
    if has_meta_authors:
        cands.update(meta_auth_idxs)
    for k in bc.keys() & cls_keys:
        cands.update(cls_map[k])
    for k in bi.keys() & id_keys:
        cands.update(id_map[k])
    for k in bav.keys() & av_keys:
        cands.update(av_map[k])
    for k in bt.keys() & tag_keys:
        cands.update(tag_map[k])

    mparts = []
    lparts = []
    has_bepress = False
    c_by_tag = getattr(idx, "_c_by_tag", None)
    if c_by_tag is not None:
        from parseland_lib.c_soup import _c_el_get_text
        for m in c_by_tag.get("meta", ()):
            n = m.get("name")
            if n is not None:
                nl = n.lower()
                if nl in _SKIP_META_NAMES:
                    continue
                if nl.startswith("bepress_citation_"):
                    has_bepress = True
                elif nl == "dc.creator":
                    mparts.append(nl)
            c = m.get("content")
            if c and len(c) < 1024:
                mparts.append(c)
        for ti in c_by_tag.get("title", ()):
            t = _c_el_get_text(ti)
            if t:
                mparts.append(t)
        for lk in c_by_tag.get("link", ()):
            h = lk.get("href")
            if h and not h.startswith("data:"):
                r = lk.get("rel")
                if r == "canonical" or (r is not None and "canonical" in r.split()):
                    mparts.append(h)
                else:
                    lparts.append(h)
        for sc in c_by_tag.get("script", ()):
            s = sc.get("src")
            if s:
                lparts.append(s)
    else:
        for m in bt.get("meta", ()):
            a = m.attrs
            n = a.get("name")
            if type(n) is str:
                nl = n.lower()
                if nl in _SKIP_META_NAMES:
                    continue
                if nl.startswith("bepress_citation_"):
                    has_bepress = True
                elif nl == "dc.creator":
                    mparts.append(nl)
            c = a.get("content")
            if type(c) is str and c and len(c) < 1024:
                mparts.append(c)
        for ti in bt.get("title", ()):
            t = ti.get_text()
            if t:
                mparts.append(t)

        for lk in bt.get("link", ()):
            a = lk.attrs
            h = a.get("href")
            if type(h) is str and h and not h.startswith("data:"):
                r = a.get("rel")
                if r == "canonical" or (type(r) is list and "canonical" in r):
                    mparts.append(h)
                else:
                    lparts.append(h)
        for sc in bt.get("script", ()):
            s = sc.attrs.get("src")
            if type(s) is str and s:
                lparts.append(s)

    if has_bepress:
        cands.update(bepress_idxs)

    mstr = "\x00".join(mparts).lower() if mparts else ""
    lsstr = "\x00".join(lparts).lower() if lparts else ""

    if mstr:
        mtoks = set(_TOK_RE.findall(mstr))
        for k in mtoks & tok_keys:
            cands.update(tok_map[k])
        for sub, ci in msub_list:
            if sub in mstr:
                cands.add(ci)
    if lsstr:
        for sub, ci in lsub_list:
            if sub in lsstr:
                cands.add(ci)

    cls_low = idx.class_names_lower
    if cls_low:
        for sub, ci in cls_sub_list:
            if sub in cls_low:
                cands.add(ci)
    id_low = idx.id_names_lower
    if id_low:
        for sub, ci in id_sub_list:
            if sub in id_low:
                cands.add(ci)

    if founder_idxs and _check_founder_trigger(bt, c_by_tag=c_by_tag):
        cands.update(founder_idxs)
    if ubiquity_idxs and _check_ubiquity_trigger(bi, bt, lsstr, c_by_tag=c_by_tag):
        cands.update(ubiquity_idxs)

    return sorted(cands), mstr, lsstr


def get_authors_and_abstract(soup, namespace):
    both_conditions_parsers = []
    authors_found_parsers = []

    def has_affs(parsed):
        def author_affiliations(author):
            if isinstance(author, dict):
                return author.get('affiliations')
            return getattr(author, 'affiliations', None)

        if isinstance(parsed, list):
            if not parsed:
                return False
            return any(author_affiliations(author) for author in parsed)
        elif isinstance(parsed, dict):
            if not parsed.get('authors'):
                return False
            return any(author_affiliations(author) for author in parsed['authors'])
        return False

    def has_content(parsed):
        if isinstance(parsed, list):
            return bool(parsed)
        if isinstance(parsed, dict):
            return bool(parsed.get('authors') or parsed.get('abstract'))
        return False

    def has_authors(parsed):
        if isinstance(parsed, list):
            return bool(parsed)
        if isinstance(parsed, dict):
            return bool(parsed.get('authors'))
        return False

    is_indexed = type(soup) is IndexedSoup
    cached_generic = None
    cached_generic_gen = None
    has_nonspec_affs = False
    has_deferred = False

    # Populated for indexed DOI pages; used to skip impossible Step-3 non-specific parses.
    step3_meta_no_affs = False
    _ElsevierBV = _BMJ = _RSC = _Springer = _AMS = _ASH = None
    _IOP = _DeGruyter = _Permagon = _EKB = _Radiology = _RXIV = None
    _mstr = ""

    def _can_nonspec_have_affs(p):
        """Sound O(1) guard for Step 3 (_DEFERRED_NONSPEC), where only has_affs(parsed) matters
        and GenericPublisherParser.parse_author_meta_tags() is known to have no affiliations."""
        if not step3_meta_no_affs:
            return True
        c = type(p)
        if c is _Permagon or c is _EKB or c is _AMS:
            return False
        idx_cur = soup._get_index()
        bc_c = idx_cur.by_class
        if c is _BMJ:
            return "contributor-list" in bc_c
        if c is _RSC:
            return "article__author-link" in bc_c
        if c is _IOP:
            return "wd-jnl-art-author-affiliations" in bc_c
        if c is _DeGruyter:
            return "contributor" in bc_c or "contributor-dgb" in bc_c
        if c is _ASH:
            return "info-card-affilitation" in bc_c and "aff" in bc_c
        if c is _Radiology:
            return "affList" in bc_c
        if c is _RXIV:
            return "author-tooltip-0" in bc_c
        if c is _ElsevierBV:
            return (
                "loa__item__name" in bc_c
                or "author-group" in bc_c
                or "author-name" in bc_c
                or "core-author-affiliations" in bc_c
                or "affiliation" in bc_c
                or "article_auteurs" in idx_cur.by_id
            )
        if c is _Springer:
            return (
                "c-article-authors-listing__item" in bc_c
                or "c-article-author-affiliation__list" in bc_c
                or "authorsandaffiliations" in idx_cur.by_id
                or "editorsandaffiliations" in idx_cur.by_id
                or ("type", "application/ld+json") in idx_cur.by_attr_val
                or "springermaterials" in _mstr
            )
        return True

    def _flush_deferred():
        nonlocal has_nonspec_affs, has_deferred, cached_generic, cached_generic_gen
        if not has_deferred:
            return
        for i in range(len(authors_found_parsers)):
            p, val = authors_found_parsers[i]
            if val is _DEFERRED_NONSPEC:
                if type(p) is GenericPublisherParser:
                    gb = soup._gen
                    try:
                        if p.authors_found():
                            parsed_g = p.parse()
                            cached_generic = (p, True, parsed_g)
                            cached_generic_gen = gb
                            authors_found_parsers[i] = (p, parsed_g)
                            if has_affs(parsed_g):
                                has_nonspec_affs = True
                                del authors_found_parsers[i + 1:]
                                break
                        else:
                            cached_generic = (p, False, None)
                            cached_generic_gen = gb
                            authors_found_parsers[i] = (p, None)
                    except Exception:
                        authors_found_parsers[i] = (p, None)
                else:
                    if not _can_nonspec_have_affs(p):
                        authors_found_parsers[i] = (p, None)
                        continue
                    try:
                        parsed_d = p.parse()
                        authors_found_parsers[i] = (p, parsed_d)
                        if has_affs(parsed_d):
                            has_nonspec_affs = True
                            del authors_found_parsers[i + 1:]
                            break
                    except Exception:
                        authors_found_parsers[i] = (p, None)
            elif val is _DEFERRED_GENERIC:
                try:
                    parsed_g = p.parse()
                    authors_found_parsers[i] = (p, parsed_g)
                    if has_affs(parsed_g):
                        has_nonspec_affs = True
                        del authors_found_parsers[i + 1:]
                        break
                except Exception:
                    authors_found_parsers[i] = (p, None)
        has_deferred = False

    if namespace == "doi":
        (
            skip_before_af, always_mut, cond_mut,
            ElsevierBV, BMJ, RSC, Sage, Springer,
            AmericanMathematicalSociety, AOM1, AOM2,
            AmericanSocietyOfHematology, Karger, Taylor,
            APS, Lippincott, Oxford, IOP, DeGruyter,
            PermagonPress, EgyptianKnowledgeBank, Radiology, RXIV,
        ) = _get_skip_tables()

        _ElsevierBV = ElsevierBV
        _BMJ = BMJ
        _RSC = RSC
        _Springer = Springer
        _AMS = AmericanMathematicalSociety
        _ASH = AmericanSocietyOfHematology
        _IOP = IOP
        _DeGruyter = DeGruyter
        _Permagon = PermagonPress
        _EKB = EgyptianKnowledgeBank
        _Radiology = Radiology
        _RXIV = RXIV

        subs = PublisherParser.__subclasses__()

        if is_indexed:
            idx = soup._get_index()
            bc = idx.by_class
            bt = idx.by_tag
            bi = idx.by_id
            snap_gen = soup._gen

            # Precompute cached meta authors once (same call GenericPublisherParser makes at index 2).
            generic_inst = GenericPublisherParser(soup)
            try:
                meta_authors_pre = generic_inst.parse_author_meta_tags()
            except Exception:
                meta_authors_pre = []
            has_meta_authors = bool(meta_authors_pre)
            meta_has_affs = has_meta_authors and any(a.get("affiliations") for a in meta_authors_pre)
            step3_meta_no_affs = not meta_has_affs

            plan = _get_dispatch_plan(subs)
            spec_mstr_by_cls = plan[-1]
            cand_idxs, _mstr, _lsstr = _collect_candidates(soup, idx, has_meta_authors, plan)

            for ci in cand_idxs:
                cls = subs[ci]
                if cls is GenericPublisherParser:
                    if has_nonspec_affs:
                        continue
                    if meta_has_affs:
                        authors_found_parsers.append((generic_inst, _DEFERRED_GENERIC))
                        has_nonspec_affs = True
                    continue

                if soup._gen != snap_gen:
                    idx = soup._get_index()
                    bc = idx.by_class
                    bt = idx.by_tag
                    bi = idx.by_id
                    snap_gen = soup._gen

                if cls in always_mut:
                    is_ro = False
                elif cls in cond_mut:
                    if cls is ElsevierBV:
                        is_ro = "section-paragraph" not in bc and "article-header__info__group" not in bc
                    elif cls is BMJ:
                        is_ro = "contributor-list" not in bc and "corresp" not in bc
                    elif cls is RSC:
                        is_ro = "article__author-affiliation" not in bc
                    elif cls is Sage:
                        is_ro = "artice-info-affiliation" not in bc
                    elif cls is Springer:
                        is_ro = "Abstract" not in bc and (
                            "section" not in bt
                            or not any(
                                Springer._section_heading(s) in _SPRINGER_MUT_HEADINGS
                                for s in bt["section"][:12]
                            )
                        )
                    elif cls is AmericanMathematicalSociety:
                        is_ro = "Abstract" not in bi
                    elif cls is AOM1 or cls is AOM2:
                        is_ro = "bottom-info" not in bc or "author-info" not in bc
                    elif cls is AmericanSocietyOfHematology or cls is Karger:
                        is_ro = "info-card-affilitation" not in bc or "aff" not in bc
                    elif cls is Taylor:
                        is_ro = (
                            "firstPage-container" not in bc
                            and "firstPage" not in bc
                            and "fpp" not in bc
                            and "imgToggleMsg" not in bc
                            and "imgToggleMsgClose" not in bc
                        )
                    elif cls is APS:
                        is_ro = "bottom-info" not in bc and ("article" not in bc or "authors" not in bc)
                    elif cls is Lippincott:
                        is_ro = "al-author-name" in bc and "article-footnote" not in bc
                    else:
                        is_ro = False
                else:
                    is_ro = True

                if is_ro:
                    if has_nonspec_affs:
                        sm = spec_mstr_by_cls.get(cls)
                        if sm is not None:
                            if not any(s in _mstr for s in sm):
                                continue
                        elif cls is Oxford:
                            if (
                                "explanation-message" not in bc
                                and "oup.com" not in _mstr
                                and "oxford" not in _mstr
                                and "universitypressscholarship.com" not in _mstr
                            ):
                                continue

                    parser = cls(soup)
                    try:
                        if has_nonspec_affs and (cls in skip_before_af or cls in cond_mut):
                            if not parser.is_publisher_specific_parser():
                                continue
                            if not parser.authors_found():
                                continue
                            parsed = parser.parse()
                            both_conditions_parsers.append((parser, parsed))
                            if has_affs(parsed):
                                break
                            continue
                        if parser.authors_found():
                            if parser.is_publisher_specific_parser():
                                parsed = parser.parse()
                                both_conditions_parsers.append((parser, parsed))
                                if has_affs(parsed):
                                    break
                            elif not has_nonspec_affs:
                                authors_found_parsers.append((parser, _DEFERRED_NONSPEC))
                                has_deferred = True
                    except Exception:
                        continue
                    continue

                parser = cls(soup)
                try:
                    if parser.authors_found():
                        if has_deferred:
                            _flush_deferred()
                        parsed = parser.parse()
                        if parser.is_publisher_specific_parser():
                            both_conditions_parsers.append((parser, parsed))
                            if has_affs(parsed):
                                break
                        else:
                            authors_found_parsers.append((parser, parsed))
                            if not has_nonspec_affs and has_affs(parsed):
                                has_nonspec_affs = True
                except Exception:
                    continue
        else:
            for cls in subs:
                parser = cls(soup)
                try:
                    if parser.authors_found():
                        parsed = parser.parse()
                        if parser.is_publisher_specific_parser():
                            both_conditions_parsers.append((parser, parsed))
                            if has_affs(parsed):
                                break
                        else:
                            authors_found_parsers.append((parser, parsed))
                except Exception:
                    continue
    elif namespace == "pmh":
        for cls in RepositoryParser.__subclasses__():
            parser = cls(soup)
            try:
                if parser.is_correct_parser() and parser.authors_found():
                    parsed = parser.parse()
                    authors_found_parsers.append((parser, parsed))
            except Exception:
                continue


    for parser, parsed in both_conditions_parsers:
        if has_affs(parsed):
            return parsed

    for parser, parsed in both_conditions_parsers:
        if (
            getattr(parser, "prefer_publisher_authors_over_generic", False)
            and has_authors(parsed)
        ):
            return parsed

    for parser, parsed in authors_found_parsers:
        if parsed is _DEFERRED_GENERIC:
            return parser.parse()
        if parsed is _DEFERRED_NONSPEC:
            if type(parser) is GenericPublisherParser:
                gb = soup._gen
                try:
                    if parser.authors_found():
                        parsed = parser.parse()
                        cached_generic = (parser, True, parsed)
                        cached_generic_gen = gb
                        if has_affs(parsed):
                            return parsed
                    else:
                        cached_generic = (parser, False, None)
                        cached_generic_gen = gb
                except Exception:
                    continue
                continue
            if not _can_nonspec_have_affs(parser):
                continue
            try:
                parsed = parser.parse()
            except Exception:
                continue
            if has_affs(parsed):
                return parsed
            continue
        if has_affs(parsed):
            return parsed

    for parser, parsed in both_conditions_parsers:
        if has_content(parsed):
            return parsed

    # A record page's own repository parser that found authors but no affiliations (Zenodo's JSON-LD creators) was
    # passed over above for the generic parser, and when that found no one the page lost its authors (#2239 round 8b)
    # Only names that read as one person each: "V.Viswanath1*, T.Niranjan Reddy1" (marks, several people in one
    # creator field) is no author list.
    repository = next((parsed for _, parsed in authors_found_parsers if has_authors(parsed) and all(
        _one_clean_name(author) for author in _authors_of(parsed))), None) if namespace == "pmh" else None

    if cached_generic is not None and is_indexed and soup._gen == cached_generic_gen:
        _, found, parsed = cached_generic
        if found:
            print(f"Authors found for generic parser")
            if repository is not None and not has_authors(parsed):
                if isinstance(parsed, dict):
                    return {**parsed, "authors": _authors_of(repository)}
                return repository
            return parsed
        return repository

    generic_parser = GenericPublisherParser(soup)
    if generic_parser.authors_found():
        print(f"Authors found for generic parser")
        parsed = generic_parser.parse()
        if repository is not None and not has_authors(parsed):
            if isinstance(parsed, dict):
                return {**parsed, "authors": _authors_of(repository)}
            return repository
        return parsed

    return repository
