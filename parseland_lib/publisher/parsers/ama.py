from parseland_lib import soup_index as _sx
import re
import unicodedata

from parseland_lib.publisher.parsers.generic import GenericPublisherParser
from parseland_lib.publisher.parsers.parser import PublisherParser

# JAMA Network pages before ~2000 carry no citation_author_institution tag: the affiliation is in the article's own
# author note, div.meta-author-notes .authorInfo (oxjob #2816; of 226 such notes on 700 sampled pages with authors and
# no affiliation, 32% named an institution). Two notes are usual: the place ("BOSTON") and the institution ("From the
# Department of Neurology, Harvard Medical School."). With several authors the institution note says who is where by
# surname: "Department of Surgery (Drs Foster and O'Toole), Medford Clinic, Medford, Ore, and ...".
_ORG = re.compile(
    r"universit|hospital|colleg|department|school|institut|clinic|cent(?:er|re)|laborator|division|foundation|service|"
    r"academy|army|navy|usaf|air force|medical|health|infirmary|section|program|unit\b|bureau|board|society|association|"
    r"council|compan|\binc\b|group|office|journal|corps|faculty|dispensary|sanat|sanit|ministry|asylum|\bhome\b", re.I)
_WHOLE_ORG = re.compile(
    r"universit|hospital|clinic\b|college|(?:medical|health|sciences?|cancer) cent(?:er|re)|infirmary|foundation|"
    r"institutes? of health|institute\b|\binc\b|\bcorp", re.I)
# where the affiliation ends and the note goes on: "... Atlanta. Dr Todd is now with ...", "... Reprint requests to ..."
_AFTER = re.compile(
    r"(?<!\bDr)(?<!\bDrs)(?<!\bMr)(?<!\bMs)(?:\.|\)|^)\s*(?=(?:Drs?|Mrs?|Mss?|Miss|Messrs)\.? \w|(?:"
    r"Reprints?|Read (?:before|at|in|by)|Presented|Supported|Aided|Assisted|Submitted|Received|Accepted|"
    r"Address (?:reprint|corr|all)|Corresponding|Correspondence|Financial|Group Information|For a (?:list|complete)|"
    r"This (?:work|study|paper|article|investigation|report|research|project|is)|The (?:opinions|views|work|study|authors?|"
    r"expenses|present|material)|An? (?:modified|abridged|complete|preliminary|bibliograph|portion|abstract|list)|"
    r"These (?:studies|investigations)|Part of|Work done|Published|Portions?|Because of|Owing to|Funding|Dedicated|"
    r"Special Fellow|Sponsored|Abstract of|Abridg\w*|Deceased|Grants?|For the|Established|Former\w*|Currently|Presently|"
    r"Present address|Doctors? \w+|Most of|For further|(?:LC?DR|CDR|Capt|Maj|Lt|Col)\.? \w+ is)\b)")
# the rest of a note is about somebody's later post, or who paid
_NOW = r"(?:(?:is\s+)?now|formerly|presently|present address|currently)\b"
_LATER = re.compile(
    r"[,;(]\s*(?:and\s+)?(?:%s|(?:aided|supported) by\b|with the (?:assistance|aid|support) of\b|"
    r"(?:Drs?|Doctors?)\.? \w[\w.\- ]{1,40} (?:is|are) now\b).*$" % _NOW, re.I | re.S)
# ", Dr. Eugene F. Traub, chairman": who heads the department
_HEAD = re.compile(r"[,;]\s*(?:the\s+)?(?:services? of\s+)?Drs?\.? [^,;()]{3,60}, (?:\w+ in )?"
                   r"(?:director|chief|chairman|head|pathologist)s?\b(?: (?:of|in) (?:staff|chief))?", re.I)
_LEAD = re.compile(r"^\W*(?:author affiliations?:\s*)?(?:(?:contributed\s+)?from\s+)?(?:the\s+(?=[a-z]))?", re.I)
_NOT_PLACE = re.compile(r"lecture|address|prize|read (?:before|at|in|by)|presented|chairman|thesis|"
                        r"editor|fellowship|aided|grant|reprint|e-?mail|@|symposium|meeting|oration|section on|"
                        r"\bM\. ?D\b|translated|deceased|retired|practice|in the chair|trustees|committee|\bnow\b|study|investigat|"
                        r"^\W*MD\b|\bMD, ?[A-Z]{2}|F\. ?A\. ?C|\bsee\b|dr\.? ", re.I)
_TITLES = r"(?:Drs?|Mrs?|Mss?|Miss|Misses|Messrs|Profs?)\b\.?"
_WHO = re.compile(r"\(\s*((?:%s)[^()]*)\)" % _TITLES)
_SHARED_HEAD = re.compile(
    r"^(?:the\s+)?(department|division|section|service|laborator|school|branch)(?:e?s|ies)?\s+of\s+", re.I)
_SENTENCE = re.compile(  # a sentence's end, not "Mass. General Hospital"
    r";|(?<=[a-z]{3})(?<!Mass)(?<!Calif)(?<!Conn)(?<!Minn)(?<!Mich)(?<!Tenn)(?<!Univ)(?<!Wash)\.\s+(?=[A-Z])")
_POSITION = re.compile(
    r"^\W*(?:\w+ ){0,2}(?:professor|director|chief|instructor|assistant|associate|resident|fellow|surgeon|physician|"
    r"intern|lecturer|pathologist|president|superintendent|student|captain|major|lieutenant|colonel|commissioner|chairman|"
    r"secretary|editor|consultant|attending|member)\b", re.I)
# an employer's name, not only a subject ("Associate Commissioner for Health Affairs")
_EMPLOYER = re.compile(
    r"universit|hospital|clinic|college|school|institut|foundation|laborator|department|academy|association|army|navy|"
    r"infirmary|bureau|cent(?:er|re)\b|\binc\b|\bcorp|ministry|society|library|compan|service|office|u\. ?s\.", re.I)


def _fold(text):
    text = "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z ]", "", re.sub(r"[-.]", " ", text)).strip()


def _name_words(name):
    words = _fold(name).split()
    return words[:-1] if len(words) > 1 and words[-1] in ("jr", "sr", "ii", "iii", "iv") else words


def _tidy(text):
    text = re.sub(r"\s+([,;.])", r"\1", re.sub(r"\s+", " ", re.sub(r"\(\s*\)", " ", text or "")))
    text = re.sub(r"^(?:[\s,;.:]|(?:and|from|the)\s+)+", "", text)
    text = re.sub(r"(?:[\s,;:]|\band\b(?=\W*$))+$", "", text)
    return re.sub(r"(?<=[a-z]{4})\.$", "", text).strip()


def ama_cut_opening(soup, abstract):
    """True when a JAMA Network page's "Abstract" is the article's first 150 words, cut mid-sentence: what the site shows
    for older articles without an abstract (oxjob #2816: 214,986 works before ~1998 showed one; the word counts spike at
    145-154). An opening is body text, not an abstract (gold convention, #1791 EXPLORE § 6); the ones that describe their
    work come back through openalex.abstracts.repo_description_fill."""
    text = re.sub(r"<[^<>]{1,300}>", " ", abstract or "").strip()
    # "... Arch Dermatol. 1997;133:331-336" also ends a whole abstract (~70 works)
    if not 130 <= len(text.split()) <= 160 or re.search(r"[.?!)\]\"'”’]$|\d{4} ?[;:] ?\d+ ?[:;(].{0,14}\d$", text):
        return False
    date = _sx.find(soup, "meta", {"name": "citation_publication_date"})
    year = re.match(r"\d{4}", (date.get("content") or "").strip()) if date else None
    return bool(year) and int(year.group()) < 2000 and AMA(soup).is_publisher_specific_parser()


def _affiliation(note):
    return _tidy(_LEAD.sub("", note)) or note


class AMA(PublisherParser):
    parser_name = "american_medical_association"

    def is_publisher_specific_parser(self):
        return self.domain_in_canonical_link('jamanetwork.com')

    def authors_found(self):
        return bool(_sx.select(self.soup, 'span.wi-fullname'))

    def parse(self):
        generic = GenericPublisherParser(self.soup)
        msg = generic.parse()
        if corresponding_tag := _sx.select_one(self.soup, 'p.authorInfoSection'):
            corr_text = corresponding_tag.text
            for author in msg['authors']:
                if author['name'] in corr_text:
                    author['is_corresponding'] = True
        if msg['authors'] and not any(a.get('affiliations') for a in msg['authors']):
            notes = [n.get_text(" ") for n in _sx.select(self.soup, '.meta-author-notes .authorInfo')]
            for author, affiliations in zip(msg['authors'], self.note_affiliations([a['name'] for a in msg['authors']], notes)):
                author['affiliations'] = affiliations
        return msg

    @classmethod
    def note_affiliations(cls, names, notes):
        """The affiliations each author gets from the article's author notes, one list per name; [] when the notes
        don't say whose an affiliation is."""
        none = [[] for _ in names]
        orgs, places, whose = [], [], []
        # an e-mail, or who heads the department ("(Dr. Marion B. Sulzberger, Chairman)"), is nobody's affiliation
        def not_a_head(who):
            head = re.search(r"\b(?:chairman|director|chief|head)\b", who.group(), re.I)
            return " " if head and not cls._named(names, who.group(1)) else who.group()

        notes = [_WHO.sub(not_a_head, re.sub(r"\(\s*\S+@\S+\s*\)|[^\s()]+@[^\s()]+", " ", n)) for n in notes]
        notes = [part for n in notes for part in re.split(r"(?<=\.);", re.sub(r"\s+", " ", n))]  # joined footnotes
        for note in dict.fromkeys(re.sub(r"^\W*\d{1,2}[.)]\s+", "", n).strip() for n in notes):
            if cut := _AFTER.search(note):
                note = note[:cut.start() + 1] if cut.start() or cut.group() else ""
            note = _HEAD.sub("", _LATER.sub("", note)).strip()
            if _POSITION.match(note) and not _EMPLOYER.search(note):
                continue
            if not note or re.match(r"\W*not available\b", note, re.I):
                continue
            if _WHO.search(note):
                if _ORG.search(note):
                    whose.append(note)
            elif _ORG.search(note) or re.search(r"medicine|associates|^\W*from\b", note, re.I):
                if not re.search(r"\blecture\b|\bread (?:before|at|in|by)\b", note, re.I):
                    orgs.append(note)
            elif len(note) <= 60 and re.search(r"[^\W\d]{3}", note) and not _NOT_PLACE.search(note):
                places.append(note)
        # "From the Department ..." is the whole article's; "Fellow in Surgery, Mayo Foundation" one unnamed author's
        paper = [o for o in orgs if re.match(r"\W*(?:contributed )?from\b", o, re.I)]
        if len(names) > 1 and paper:
            orgs = paper
        if whose:
            rest = [_affiliation(orgs[0])] if len(orgs) == 1 and not _POSITION.match(orgs[0]) else []
            return [found or list(rest) for found in cls._by_surname(names, whose)]
        if len(names) > 1:
            # a letter prints each signer's own address under the name, in order; "From ..." notes are the article's
            if len(orgs) == len(names) and not paper:
                return [[_affiliation(o)] for o in orgs]
            if len(orgs) > 1 or (orgs and _POSITION.match(orgs[0])):
                return none
            # one author's place each, in order: "JACKSONVILLE, ILL.; CHICAGO"
            if not orgs:
                places = [p for note in places for p in note.split(";")]
                if len(places) == len(names):
                    return [[t] if (t := _tidy(p)) else [] for p in places]
            elif ";" in orgs[0] and not re.match(r"\W*from\b", orgs[0], re.I):
                parts = orgs[0].split(";")
                each = len(parts) == len(names) and all(map(_WHOLE_ORG.search, parts))
                return [[_tidy(p)] for p in parts] if each else none
        place = _tidy(places[0]) if len(places) == 1 and ";" not in places[0] else ""
        if not orgs:
            return [[place] for _ in names] if place else none
        shared = [_affiliation(o) for o in orgs]
        # the place belongs to the institution's address: "Mount Sinai Hospital" + "NEW YORK"
        # ... unless an author has moved: the place in the byline may be the new one
        if (place and len(shared) == 1 and _ORG.search(shared[0].split(",")[-1])
                and _fold(place.split(",")[0]) not in _fold(shared[0])
                and not re.search(_NOW, " ".join(notes), re.I)):
            shared = [f"{shared[0].rstrip('.')}, {place}"]
        return [list(shared) for _ in names]

    @classmethod
    def _by_surname(cls, names, notes):
        found = [[] for _ in names]
        for note in notes:
            note = _LEAD.sub("", note)
            groups, start, shared_from, prefix = [], 0, 0, None  # groups: [text, who]
            for who in _WHO.finditer(note):
                text = note[start:who.start()]
                if not groups:  # "From the Mayo Clinic. Fellow in Surgery (Dr. Aldrete) ...": the first sentence is everybody's
                    everybody, text = cls._split_first_sentence(text)
                    for affiliations in found if everybody else []:
                        affiliations.append(everybody)
                if groups:
                    trail, text = cls._split_after_names(text)
                    if trail:
                        cls._add_shared(groups[shared_from:], trail)
                        shared_from, prefix = len(groups), None
                text = _tidy(text)
                if head := _SHARED_HEAD.match(text):
                    prefix = head.group(1)
                elif prefix and text and not _ORG.search(text):  # "Departments of Neurology (...) and Hematology (...)"
                    prefix_text = ("Laboratory" if prefix.lower() == "laborator" else prefix.capitalize()) + " of "
                    if groups and (plural := _SHARED_HEAD.match(groups[-1][0])) and " and " not in groups[-1][0]:
                        groups[-1][0] = prefix_text + groups[-1][0][plural.end():]
                    text = prefix_text + text
                groups.append([text, who.group(1)])
                start = who.end()
            cls._add_shared(groups[shared_from:], _tidy(_SENTENCE.split(note[start:])[0]))
            for text, who in groups:
                for i in cls._named(names, who):
                    if text and text not in found[i]:
                        found[i].append(text)
        return found

    @staticmethod
    def _split_first_sentence(text):
        ends = [m for m in _SENTENCE.finditer(text) if m.group() != ";"]
        if not ends or not _WHOLE_ORG.search(text[:ends[-1].start()]):
            return "", text
        return _tidy(text[:ends[-1].start()]), text[ends[-1].end():]

    @staticmethod
    def _split_after_names(text):
        """The text between two "(Drs ...)": what still belongs to the names before it, and the next affiliation."""
        cut = re.search(";", text) or re.search(r",\s+and\s", text) or re.search(r"(?<=\w),\s+(?=the\s)", text)
        if not cut or re.match(r"\s*(?:[,;.]\s*)?(?:and\b|;)", text):
            return "", text
        return _tidy(text[:cut.start()]), text[cut.end():]

    @staticmethod
    def _add_shared(groups, trail):
        """", Mayo Clinic, Rochester, Minn" after the last names completes each of the affiliations before it."""
        if not trail or len(trail) > 200:
            return
        for group in groups:
            if (not _ORG.search(trail) or not _WHOLE_ORG.search(group[0])) and _fold(trail) not in _fold(group[0]):
                group[0] = f"{group[0].rstrip('.')}, {trail}" if group[0] else trail

    @staticmethod
    def _named(names, who):
        """Indexes of the authors a "(Drs D. Abramson, Coleman and Ms Hedlund)" names."""
        folded = [_name_words(n) for n in names]
        out = []
        for person in re.split(r",|&|\band\b|;", re.sub(r"\b" + _TITLES, " ", who)):
            words = _name_words(person)
            initials, surname = [w for w in words if len(w) == 1], [w for w in words if len(w) > 1]
            if not surname:
                continue
            hits = ([i for i, n in enumerate(folded) if n[-len(surname):] == surname]
                    or [i for i, n in enumerate(folded) if n[-1:] == surname[-1:]])  # "Dr John Smith" / John A. Smith
            first = (initials or [surname[0][0]])[0] if initials or len(surname) > 1 else None
            if len(hits) > 1 and first:
                hits = [i for i in hits if folded[i][0][0] == first]
            if len(hits) == 1:
                out.append(hits[0])
        return out
