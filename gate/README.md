# Parseland test gate

Every push to `main` now runs this gate before the ECS deploy, and the deploy happens only if it passes
(`.github/workflows/aws.yml`, job "Test gate"). Built in oxjob #1791 (landing-pages charter,
`oxjobs/plans/landing-pages.md`). Two parts:

1. **Unit tests, offline.** `pytest tests` with the network off. Besides the hand-written tests, every page of the
   frozen **dev corpus** (~6,000 stored landing pages with gold labels) is a test: each page x field is pinned to
   `gate/known_failures.json`.
2. **The sealed holdout.** ~2,000 other stored pages whose gold no improvement session ever sees. CI parses them with
   this commit and with the commit now running in ECS, scores both against the gold, and refuses the deploy when a
   field gets worse on a publisher beyond noise (rules below). It prints counts per publisher x field only.

**How CI runs it (since 25 Oct 2026).** "Gate plan" finds the commit in ECS and what must be parsed; "Parse" jobs
parse 6 slices of each corpus on separate runners at once (`gate/shard.py`; production's holdout parse only when
its saved scores can't be reused); "Test gate" merges the slices and runs the unit tests, ledger guard and holdout
gate on them. About 6-8 minutes instead of 16-28. **A push to `main` deploys only when a file the image runs on
changed since production**: changes to only `gate/`, `tests/`, `eval/`, `scripts/`, `dashboard/`, `mismatches/`,
`.github/`, `.claude/` or `*.md` still run the gate but restart nothing, so a gold or gate change needs no deploy slot.

## Working on Parseland with the gate

```bash
pip install -r requirements.txt -r gate/requirements.txt
PARSELAND_GATE_AWS_PROFILE=desk python gate/corpus.py fetch dev   # once per corpus version (private S3 bucket)
python -m pytest tests -q --disable-socket                         # what CI runs (plus gate/test_gate.py)
```

- A test failing with **REGRESSION on [...]** means a page x field that was right is now wrong: fix the code.
- A test failing with **now right on [...]** means you improved it: record that with `python gate/ledger.py update`
  and commit `gate/known_failures.json` with your change. Its diff is the record of what got better.
- To see the holdout verdict without deploying, push your branch as `gate-proof/<name>`: the gate runs, nothing
  deploys, and the job summary shows the counts. Then ship to `main` and log it in charter § 7.
- After a ship, check `openalex.monitoring.landing_page_alerts` for `page=true` rows on the hosts you touched; revert
  if one appears (charter rule).

## What "worse beyond noise" means

A page x field is right or wrong by `gate/fields.py` (gold vs `parse_page` on the stored bytes and stored URL, as
production calls it). Parseland is deterministic, so a flip is a real change; the noise is gold errors and one-off
pages. The gate refuses when:

| Rule | Refuse when |
|---|---|
| per cell | in any publisher x field, losses >= 2 and losses > wins, against the commit in production |
| pooled | for any field over all publishers, losses - wins >= 3 |
| cumulative | any publisher x field has >= 2 fewer right pages than the published baseline (`gate/baseline.json`) |
| crashes | any page now crashes `parse_page` |
| ledger | the commit's `known_failures.json` lists a dev page x field as wrong that production's ledger didn't (writing a regression into the ledger doesn't make it pass) |

One lone loss passes and shows in the summary. The gate doesn't require a gain, so non-parser changes deploy.

**Pages of a different paper are don't-care** (charter § 6, 24 Oct 2026). When the gold marks a stored page
`page_kind: different_item` (the page shows another paper, e.g. a DOI one digit off), that is a fetch error the parser
can't see. No rule above counts those pages, on any field, in the holdout gate, the dev ledger, its guard or the
baseline; the unit test for such a dev page skips. Both the gate summary and `ledger.py` print them on a separate line
(how many, and on how many Parseland emits a value per field), so a future DOI-mismatch check is measured by itself.
Only the crash rule still sees them. Lanes never change gate rules: the charter session decides, #1791 implements.
Fields: authors (names, order), affiliations (strings per author, strict), corresponding author, abstract (>= 0.90
similarity), PDF link (canonical URL), licence (Parseland's slugs). A value the gold doesn't have counts as wrong.
**Back matter (since v1.7, #2215's keys):** acknowledgments and funding statement (>= 0.90 similarity after dropping a
leading heading word) and references: right when `references_complete` is what the gold says and, when the gold's
list is whole, the entry count is the same and no entry's DOI conflicts with the gold's. Downstream takes only whole
lists, so a partial list called whole is wrong and two partial lists are right. A page is scored on the fields its
gold row lists (`"fields"`); the back matter is scored on the 1,997 random dev pages (pooled cell `random`) and on
every holdout page, in the holdout's usual publisher cells, under the same rules as the six.

## Rules for sessions

- **Never fetch or decrypt the holdout, and never look for its pages.** Only CI holds the key. The gate's counts
  are the only thing you learn from it, and each look is a deploy logged in charter § 7.
- **Never edit gold.** If you believe a dev gold value is wrong, append one line to `gate/disputes.ndjson`
  (`{"page_id", "field", "gold", "proposed", "evidence"}`) and tell the charter session; #1791 adjudicates and
  releases a new gold version. June's swarm stalled on unchecked "gold is wrong" claims.
- **Emergency override** (Casey or Jason only, never a swarm session): a `Gate-Override: <reason>` line in the
  commit message skips the holdout rules but never the unit tests or new crashes. Log it in charter § 7.

## Files

| File | What |
|---|---|
| `corpus.py` | fetch / pack the bundles; `corpus.lock.json` pins version, bucket, checksums |
| `run_parser.py` | run one checkout's `parse_page` over a bundle (used for both production and candidate) |
| `score.py`, `fields.py` | page x field scoring and the matching rules |
| `compare.py` | the gate's decision and its counts-only summary |
| `ledger.py`, `known_failures.json` | the dev ledger |
| `baseline.json` | holdout counts per cell for the published baseline commit |
| `test_gate.py` | tests of the rules themselves |

## Gold versions

| Version | Change |
|---|---|
| v1.1 (23 Oct) | sealed; the labeller's page views read JSON assigned inside ordinary scripts (IEEE, Springer `pageData`) |
| v1.2 (24 Oct) | a templated stand-in is not an abstract (CABI datasheets; 1 dev row) |
| v1.3 (25 Oct) | **attribute-held data is page data**: the views now carry attributes whose name, or whose element's name, says author, affiliation, corresponding, abstract, licence, ORCID or email (De Gruyter `<contributor-popdown affiliations= email=>`, Emerald `corresp="yes"`, JATS `<corresp>`). The 98 pages whose view changed were re-labelled (selected by page bytes only); 14 values moved. Plus a **current-template stratum**: 50 pages each of ACS and RSC on Silverchair, MDPI's Nuxt front end and Frontiers' V4 template (normal harvest since 1 Sep; none from #1802's pilot or #1805's fixtures), split dev/holdout by the corpus rule; cells `template:<name>`. |
| v1.4 (16 Nov) | **An OJS journal's footer licence is the article's licence** (charter § 6 2026-11-16 09:30): on an Open Journal Systems page, a footer sentence that licenses the journal, "this work" or its articles under a Creative Commons (or other named open) licence counts, unless the page states a different licence for the article. Still none: a badge or bare link alone, a footer naming two different licences, a site-, content- or metadata-only statement, another journal's name. Every OJS page (generator tag or PKP markup: dev 227, holdout 199) was read by #1791 and re-checked by Opus 5.5; 24 licence cells moved (dev 17, holdout 7): 23 from none to the footer's licence, 1 (a footer naming two licences) to none. Non-OJS footers stay excluded (f77943e). |
| v1.5 (16 Nov) | Three disputes ruled, 14 cells (dev 9, holdout 5). **IOP's author e-mail is its corresponding mark** (charter § 6 2026-11-10 20:40, #2146): an e-mail shown for some authors but not all, in an author card or the 'Author e-mails' block, marks that author; one shown for every author still isn't (dev 8, holdout 4). **World Scientific's 'The following sections are included:' list is a stand-in, not an abstract** (charter § 6 2026-10-24 14:17; dev 1). **A whole-site footer licence counts on the ACL Anthology** (the exception for whole-site hosts in charter § 6 2026-11-16 09:30): the paper's year picks the sentence (holdout 1; the gold had its two ACL pages both ways). |
| v1.6 (17 Nov) | Footer licences under charter § 6 2026-11-17 08:20: on OJS a footer line naming one licence counts with or without a subject; off OJS a footer sentence naming the journal counts. Every licence-none page in scope read by page bytes (dev 177, holdout 169); 4 dev cells moved, 0 holdout. |
| v1.7 (23 Nov) | **Back-matter cells** (acknowledgments, funding statement, references; #2215). Dev gains 1,997 random stored pages labelled for them by #2239 (label-v2: this gate's rubric plus #2215's contract, same two-pass method), scored on the back matter only. The holdout's back matter was labelled on its own 1,994 sealed pages with the same labeller, with wider page views (400K / 300K characters) so long reference lists aren't cut; the six fields keep their gold. |
| v1.8 (25 Nov) | **A funding note is the funding statement, label or no label** (charter § 6 2026-11-25 13:30): a title, author or article footnote, a notes list or Springer Nature's "Additional information" that says who funded or supported this work; only its sentences that say so. Still null: who sponsors an institution, conference, supplement or journal; metadata-only funders; funding text in the body, abstract or acknowledgments. 10 cells (dev 8, holdout 2). |
| v2.0 (1 Dec) | **A fresh sealed holdout; the first one is retired into dev.** After 71 gated deploys and seven gold versions the v1 holdout had steered too many decisions (refresh rule: ~50 deploys or a quarter). New holdout: 2,008 stored pages no lane, test or earlier gold had recorded (by page id, DOI, URL or OAI id), drawn from a fresh 5% frame with v1's strata (top 50 hosts of today's frame, current templates, failure classes, walls, unresolved, long tail, repository), labelled by label-v3: the same two-pass method with every dated ruling since v1.1 written into the rubric, checked first against dev gold on the pages those rulings moved. Dev = v1.8 dev + the v1 holdout (6,009 pages). Back matter labelled by the fallback model is unscored in both corpora; one dev gold slip ruled (a headline restating the title is no abstract). Same holdout key. |
| v2.1 (4 Dec) | Two rulings on #2849's disputes (charter § 6 2026-12-04). **A list the page holds in `citation_reference` meta tags is its reference list**: one entry per tag in tag order, repeats included; whole when every tag holds an entry and nothing on the page says entries are missing (a References tab drawn empty or "references are loading" doesn't); an empty tag, or a work the visible text cites that the tags lack, makes it partial. Dev 33 and holdout 7 lists move partial -> whole (mostly IOP; Crossref deposits the same count on each that has one; a list whose deposit is larger stays partial); 14 dev and 4 holdout whole lists get back repeated tags the label views had dropped. **A data record's Description that says what the dataset holds is its abstract** (ENCODE "TRACE ATAC-seq footprint calls with PWM ... in ..."; not "brain female fetal"): 2 dev cells. Same holdout key. |
| v2.2 (1 Jan 2027) | **The record a page carries for its own code to draw is the page's statement, drawn or not** (charter § 6 2027-01-01; #4532's two disputes on resci.cn, both upheld): a hidden form value (Magtech's `article_metaJson`), an attribute (SPIE's `model`), a streamed payload (Next.js), an object handed to a script. An unfilled `{{...}}` slot says only that the browser hasn't drawn it; the template's label over a value counts ("通信作者:"). Extends v1.3; the labeller's views showed none of these before views v1.4. Every page whose record gives an affiliation or corresponding mark the gold lacked was re-labelled, selected by page bytes: dev 13 cells on 9 pages (affiliations 6, corresponding 4, and resci.cn's references, funding and English abstract), holdout 5 cells on 3 pages. A biography filed under "affiliation" still isn't one. Same holdout key. |
| v2.3 (1 Jan 2027) | **A thesis credits its candidate only** (charter § 6 2027-01-01; OpenAlex's policy of 23 Dec 2026; #4270's dispute on a Chula thesis, upheld): its supervisor, advisor, examiner or jury is not an author, wherever the page names them. When the Dublin Core gives the candidate as `DC.creator` and someone else only as `DC.contributor`, that person is the advisor, even if `citation_author` tags or the JSON-LD list both. Theses only: on an article, a conference paper or a dataset, everyone the page lists as an author stays. Every thesis page in both corpora was checked by page bytes: 1 dev byline moved (d6c7f570), 0 holdout. Same holdout key, holdout content unchanged. |

Disputes are ruled in `disputes.ndjson` (`ruling` field) and land in the next gold version.

The corpus, labelling method (Opus 5.5 at xhigh, two independent passes on two renderings, adjudication of
disagreements and of values not found in the page), sampling plan and the checks on the gold are in oxjob #1791's
README and EXPLORE.
