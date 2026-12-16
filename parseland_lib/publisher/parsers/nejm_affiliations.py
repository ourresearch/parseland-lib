"""NEJM's affiliations statement, per author (oxjob #3466).

NEJM prints one statement for the whole byline: "From the Department of Neuroradiology, Hôpital Gui de Chauliac,
Montpellier (V.C.), the Departments of Neurology (J.F. Albucher) and Neuroradiology (C. Cognard), Hôpital Pierre Paul
Riquet, ... Toulouse, ... — all in France; ...". Each place carries the initials of its authors. Older articles print
one place for everyone and no initials ("From the Department of Pediatrics, University of California, San Francisco");
Perspectives print a line per author ("Dr. Peacock is the director of ..., CDC, Atlanta"); letters on the current
template number their affiliations and mark each author with the number.
"""
import re
import unicodedata

from nameparser import HumanName

# initials always carry a period: (V.C.), (J.F. Albucher), (A.D., J.L.); acronyms such as (CHU) or (AP-HP) don't
_MARKER = re.compile(r'\(([^()]*\.[^()]*)\)')
_INST = re.compile(
    r'(?i)\b(h[oô]pita|hospi|univ|department|institut|centre|center|chu\b|chru\b|inserm|cnrs|clinic|clinique|school|'
    r'college|laborator|foundation|unit[eé]?\b|program|division|service|groupe|assistance|research|faculty|hospices|'
    r'medical|council|agency|ministry|company|inc\b|ltd\b|corporation|museum|academy|society|section|branch|'
    r'[eé]tablissement|network|health|trust|consortium)')
# a part that names a department, division or unit inside an organization, not the organization
_SUBUNIT = re.compile(r'(?i)^(?:departments?|divisions?|sections?|units?|programs?|programmes?|services?|'
                      r'laborator(?:y|ies)|branch)\b|^(?:centers?|centres?)\s+(?:of|for)\b'
                      r'|\b(?:units?|programs?|programmes?|sections?|divisions?|laborator(?:y|ies)|services?)$')
# text after the affiliation statement in the same note: reprint and correspondence addresses, support, presentations
_TAIL = re.compile(
    r'(?:\s*\(\s*address\s+(?:all\s+)?(?:reprint\s+requests|correspondence)[^()]*(?:\([^()]*\)[^()]*)*\)'
    r'|,\s*where\s+(?:reprint\s+requests|correspondence)\b.*'
    r'|[.;]\s+(?=(?:Address|Supported|Presented|Reprint|Requests? for reprints|Correspondence|Received|Accepted|'
    r'Funded|This (?:work|study|article|investigation|research)|The (?:views|opinions)|Copyright|Portions?|Parts?|'
    r'Preliminary|Data|Results|Read|Reported|Aided|Financial|An? (?:abstract|preliminary))\b).*)',
    re.S | re.I)
_BIO = re.compile(r'(?:^|[.;]\s+)(?:and\s+)?(?:Drs?|Mr|Ms|Mrs|Prof)\.\s+(.+?)\s+(?:is|are)\s+(.+?)'
                  r'(?=(?:[.;]\s+(?:and\s+)?(?:Drs?|Mr|Ms|Mrs|Prof)\.\s)|[.;]?\s*$)', re.S)
_PARTICLES = {'de', 'van', 'der', 'den', 'von', 'da', 'del', 'della', 'di', 'du', 'le', 'la', 'dos', 'das', 'ter', 'ten',
              'y', 'e', 'al', 'el', 'bin', 'ben'}


def _fold(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))


def clean_statement(text):
    """The affiliation statement alone: no note marks, no 'From the', no reprint address or support sentence."""
    t = re.sub(r'\s+', ' ', text or '').strip()
    t = re.sub(r'^[*†‡§¶#\s]+', '', t)
    t = _TAIL.sub('', t).strip()
    t = re.sub(r'^From\s+(?:the\s+)?', '', t).strip().rstrip(' .;,')
    return t[:1].upper() + t[1:]


def _top_level_split(text, sep):
    out, depth, cur, i = [], 0, '', 0
    while i < len(text):
        ch = text[i]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(depth - 1, 0)
        if depth == 0 and text.startswith(sep, i):
            out.append(cur)
            cur = ''
            i += len(sep)
            continue
        cur += ch
        i += 1
    out.append(cur)
    return [c.strip() for c in out if c.strip()]


def _is_city(chunk):
    c = chunk.strip()
    if re.fullmatch(r'[A-Z]{2}', c):  # a U.S. state or Canadian province code: "Camden, NJ"
        return True
    if _INST.search(c) or not re.search(r'[a-zà-ÿ]', c) or _MARKER.search(c):
        return False
    return len(c.split()) <= 4


def _strip_lead(c):
    return re.sub(r'^(?:and\s+)?(?:the\s+)?', '', c.strip())


def _named(text):
    return bool(re.match(r'^(?:and\s+)?the\s+', text.strip()))


def _names_institution(parts):
    return any(_INST.search(p) and not _SUBUNIT.search(p) for p in parts)


def _split_group(group):
    """The places of one ';' group, as dicts with parts, initials and whether a city closed them."""
    units, building, trailing = [], [], []
    state = {'since': 0, 'plural': False}

    def flush(backward):
        nonlocal trailing
        if not trailing:
            return
        ctx, trailing = trailing, []
        # the text between two places: the organization the departments before it share, then the city that closes
        # every place still open; anything after the city (or with no place waiting for it) begins the next place
        targets = [u for u in units if not u['closed'] and not u['has_inst']]
        if not targets and backward:
            targets = [u for u in units[state['since']:] if not u['closed']]
        forward = False
        for chunk in ctx:
            if forward:
                building.append(chunk)
            elif _is_city(chunk) and any(not u['closed'] for u in units):
                for u in units:
                    if not u['closed']:
                        u['parts'].append(chunk)
                        u['closed'] = True
                forward = True
            elif targets:
                for u in targets:
                    u['parts'].append(chunk)
                    u['has_inst'] = True
            else:
                building.append(chunk)
                forward = True
        state['since'] = len(units)
        state['plural'] = False

    for chunk in _top_level_split(group, ','):
        has_marker = bool(_MARKER.search(chunk))
        starts_new = bool(re.match(r'^(?:and\s+|the\s+)', chunk))
        if has_marker:
            flush(backward=starts_new)
            pieces = _MARKER.split(chunk)  # text, initials, text, initials, ..., tail
            for k in range(0, len(pieces) - 1, 2):
                raw, ini = pieces[k].strip(), pieces[k + 1]
                named = _named(raw)
                txt = _strip_lead(raw)
                if k == 0 and building:
                    parts = [_strip_lead(c) for c in building] + ([txt] if txt.strip(' ,') else [])
                    named = True
                else:
                    parts = [txt] if txt.strip(' ,') else []
                building = []
                if named:
                    state['plural'] = False
                if parts and parts[0].startswith('Departments of '):
                    state['plural'] = True
                    parts[0] = 'Department of ' + parts[0][len('Departments of '):]
                elif parts and state['plural'] and not named and not re.match(
                        r'(?i)(department|division|unit|service|section|program)', parts[0]):
                    parts[0] = 'Department of ' + parts[0]  # "the Departments of Urology (A), Medicine (B)"
                parts = [p for p in parts if p]
                units.append({'parts': parts, 'initials': ini,
                              'closed': len(parts) >= 2 and _is_city(parts[-1]),
                              'has_inst': _names_institution(parts)})
            tail = pieces[-1].strip(' ,')
            if tail and (_named(tail) or re.match(r'^and\s+', tail)):
                building.append(tail)  # "(A.P., M.K.) the Division of Pediatric Surgery" (no comma in the source)
            elif tail:
                trailing.append(_strip_lead(tail))
        elif starts_new:
            flush(backward=True)
            building.append(chunk)
        elif building:
            building.append(chunk)
        else:
            trailing.append(_strip_lead(chunk))
    flush(backward=True)
    return [u for u in units if u['parts']]


def split_statement(text):
    """[(affiliation, initials)] from a statement with initials, in page order. "— all in France" / "— both in
    Boston" ends a run of places: it goes to that ';' group and to the groups before it that name no city."""
    groups = []
    for group in _top_level_split(clean_statement(text), ';'):
        group = re.sub(r'^and\s+', '', group.strip())
        suffix = None
        m = re.search(r'\s+(?:—|–|--|-)\s*(?:all|both)\s+in\s+(?:the\s+)?([^()]+?)\s*(\([^()]*\.[^()]*\))?$', group)
        if m:
            suffix = m.group(1).strip()
            group = group[:m.start()] + (' ' + m.group(2) if m.group(2) else '')  # "— both in Boston (M.K., C.R.)"
        units = _split_group(group)
        groups.append({'units': units, 'suffix': [suffix] if suffix else [], 'own': bool(suffix),
                       'placed': any(u['closed'] for u in units)})
    for i, g in enumerate(groups):
        if g['own']:
            j = i - 1
            while j >= 0 and not groups[j]['own'] and not groups[j]['placed'] and groups[j]['units']:
                groups[j]['suffix'] = g['suffix']
                j -= 1
    return [(', '.join(u['parts'] + g['suffix']), u['initials']) for g in groups for u in g['units']]


def _letters(text):
    return re.sub(r'[^a-z]', '', _fold(text).lower())


_TOKEN = r"[^\W\d_]+(?:['’][^\W\d_]+)*"  # O'Brien, N'Faly: one name


_SUFFIX = re.compile(r'(?i)^(?:jr|sr|ii|iii|iv|m\.?d|ph\.?d)\.?$')


def _surname_given(name):
    """(surname, given names) as the byline writes them; nameparser alone reads "Suzy D.C." as Suzy plus a suffix."""
    name = re.sub(r'\s+', ' ', name).strip()
    last = HumanName(name).last
    parts = [p.strip() for p in name.split(',')]
    if len(parts) >= 2 and not _SUFFIX.match(parts[1]):  # "Bianco, Suzy D.C." (citation_author tags)
        return parts[0], parts[1]
    head = parts[0]
    if last and head.endswith(last):
        return last, head[:-len(last)]
    return last, ' '.join(head.split()[:-1])


def _name_keys(name):
    """The ways NEJM writes this author in its initials ("V.C.", "J.F. Albucher", "T.-H.C.", "H.M.B.-R."), as letters:
    the strict forms, then the loose one (first initial only, for "C.L." = Chang-gong Liu)."""
    last, given = _surname_given(name)
    given = _fold(given)
    surname = re.findall(_TOKEN, _fold(last))
    if not surname or not re.search(_TOKEN, given):
        return set(), set()
    core = [p for p in surname if p.lower() not in _PARTICLES] or surname
    strict, loose = set(), set()
    gi = ''.join(g[0] for g in re.findall(_TOKEN, given))  # "Tae-Hee" is T.-H.
    joined = ''.join(g[0] for g in re.findall(_TOKEN, re.sub(r'(?<=\w)-(?=\w)', '', given)))  # or one initial
    for parts in (surname, core):
        strict |= {gi + ''.join(p[0] for p in parts), gi + ''.join(parts), gi[0] + ''.join(parts)}
        loose |= {joined + ''.join(p[0] for p in parts), gi[0] + ''.join(p[0] for p in parts)}
    strict = {_letters(k) for k in strict}
    return strict, {_letters(k) for k in loose} - strict


def _assign(names, units):
    keys = {name: _name_keys(name) for name in names}
    out = {}
    for aff, ini in units:
        for entry in re.split(r',|\band\b', ini):
            entry_key = _letters(entry)
            if not entry_key:
                continue
            hits = [n for n in names if entry_key in keys[n][0]] or [n for n in names if entry_key in keys[n][1]]
            if len(hits) == 1:  # initials two authors share go to neither
                out.setdefault(hits[0], [])
                if aff not in out[hits[0]]:
                    out[hits[0]].append(aff)
    return out


def _bio_affiliations(names, statement):
    """Perspectives: "Dr. Peacock is the director of the Division of ..., CDC, Atlanta; Dr. Iezzoni is ... — both in
    Boston; and Mr. Harkin is a former U.S. senator from Iowa." Each author gets their own line, when it names an
    organization."""
    surnames = {name: _letters(_surname_given(name)[0]) for name in names}
    out, previous = {}, None
    for m in _BIO.finditer(statement):
        who, text = m.group(1), m.group(2)
        text = re.sub(r'\(\s*\[?email[^)]*\)|\(\s*[^()]*@[^()]*\)', '', text)
        text = re.sub(r'\s+(?:—|–|--)\s*(?:all|both)\s+in\s+', ', ', text).strip(' .;,')
        text = re.sub(r'^(?:also\s+)?(?:(?:an?|the)\s+)?[^,]*?\b(?:at|with|in|of|for)\s+(?:the\s+)?(?=[A-Z])', '', text)
        if not (_INST.search(text) or re.search(r'\b[A-Z]{3,}\b', text)):
            continue  # "a national correspondent for the Journal", "a former U.S. senator from Iowa"
        if re.search(r'(?i)\bsame institution', text):
            if not previous:
                continue
            text = previous  # "Dr. Blakemore is a senior lecturer at the same institution"
        previous = text
        who_keys = {_letters(w) for w in re.split(r',|\band\b', re.sub(r'\([^)]*\)', '', who)) if _letters(w)}
        who_keys |= {_letters(w) for w in re.findall(r'(?:Drs?|Mr|Ms|Mrs|Prof)\.\s+(' + _TOKEN + ')', text)}
        for name, sk in surnames.items():
            if sk and sk in who_keys:
                out.setdefault(name, []).append(text[:1].upper() + text[1:])
    return out


def affiliations_for(names, statement):
    """{name: [affiliations]} for the byline names from one NEJM statement: by initials, by a Perspective's
    "Dr. X is ..." lines, or, when the statement names no one, the statement for everyone."""
    t = clean_statement(statement)
    if not t or re.search(r'(?i)affiliations are (?:listed|given)', t):
        return {}
    if _MARKER.search(t):
        return _assign(names, split_statement(statement))
    if _BIO.search(re.sub(r'\s+', ' ', statement or '')):
        return _bio_affiliations(names, re.sub(r'\s+', ' ', statement))
    if not _INST.search(t) and not re.match(r'^[*†‡§¶#\s]*From\b', statement or '') and not _is_place_line(t):
        return {}  # "Secretary", "Treasurer", "USAF, MC", a heading such as "Genetics"
    return {name: [t] for name in names}


_RANK = re.compile(r'\b(?:USAF|USN|USNR|USAR|USPHS|MC|ANC|RAMC|MSC)\b')


def _is_place_line(text):
    """An old page's place line: "LONDON, ENGLAND", "BOSTON", "Washington, DC 20015" (it gives the author a country)."""
    if _RANK.search(text):
        return False
    letters = re.sub(r'[^A-Za-z]', '', text)
    return bool(len(letters) >= 4 and letters.isupper() or re.search(r'\b[A-Z]{2}\s+\d{5}\b', text)
                or re.fullmatch(r"[A-Z][\w.'’ -]+,\s*[A-Z][\w.'’ -]+", text))


def _person_name(tag):
    return ' '.join(t.get_text(' ', strip=True) for t in tag.select('[property=givenName], [property=familyName]'))


def nejm_affiliation_pairs(soup):
    """(name, [affiliations]) for each author on NEJM's current template: numbered affiliations keyed by each author's
    superscript (letters), or the one statement. Pages whose authors carry their own affiliation lines are left to the
    parser that reads them (this runs only when no author got an affiliation)."""
    section = soup.select_one('section.core-affiliations')
    if section is None:
        return []
    names, labels = [], {}
    for person in soup.select('[property=author]'):  # the header and the Authors tab each list the byline
        name = _person_name(person)
        if not name:
            continue
        if name not in names:
            names.append(name)
        for s in person.select('sup.xref [property=affiliation]'):
            if (label := s.get_text(strip=True)) not in labels.setdefault(name, []):
                labels[name].append(label)
    blocks = section.select('div[property=affiliation]')
    if not names or not blocks:
        return []
    numbered = {}
    for b in blocks:
        label = b.select_one('sup.label')
        place = b.select_one('[property=name]') or b
        for junk in place.select('a[href*="email-protection"], .__cf_email__'):
            junk.decompose()
        text = re.sub(r'\s+', ' ', place.get_text(' ', strip=True)).strip(' ,;')
        if label is not None and text:
            numbered[label.get_text(strip=True)] = text
    if numbered and any(labels.values()):
        return [(n, [numbered[l] for l in labels[n] if l in numbered]) for n in names
                if any(l in numbered for l in labels[n])]
    if len(blocks) != 1:
        return []
    statement = (blocks[0].select_one('[property=name]') or blocks[0]).get_text(' ', strip=True)
    return list(affiliations_for(names, statement).items())
