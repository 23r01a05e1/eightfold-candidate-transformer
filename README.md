# Multi-Source Candidate Data Transformer

Built for the Eightfold Engineering Intern (Jul–Dec 2026) assignment.

Turns messy candidate data from multiple recruiting sources (CSV exports,
ATS JSON, GitHub profiles, free-text recruiter notes) into one clean,
canonical, confidence-scored profile per candidate — with full provenance
and a configurable output projection.

## Pipeline

```
detect -> extract -> normalize -> merge -> confidence -> project -> validate
```

- **detect/extract** (`src/extractors.py`) — one extractor per source type,
  each mapping that source's idiosyncratic shape into a common `RawCandidate` dict.
- **normalize** (`src/normalizers.py`, `src/normalize_record.py`) — phones to
  E.164, emails lowercased + validated, dates to `YYYY-MM`, locations parsed
  into `{city, region, country}` (ISO-3166-1 alpha-2), skills canonicalized
  against an alias table.
- **merge** (`src/merger.py`) — clusters records into one candidate per person
  using **normalized** identifiers (this matters — see Design Decisions below),
  then resolves field-level conflicts with a source-priority + completeness
  heuristic, and computes a 0–1 `overall_confidence` score.
- **project** (`src/projector.py`) — applies the runtime output config: field
  selection, renaming via `from`, missing-value policy (`null` / `omit` / `error`).
- **validate** (`src/validator.py`) — re-checks the projected output against
  the requested schema before it's returned; flags rather than crashes.

## Setup

```bash
cd src
pip install phonenumbers --break-system-packages   # only external dependency
```

## Run

```bash
cd src
python3 pipeline.py \
  --csv      ../sample_inputs/recruiter.csv \
  --ats      ../sample_inputs/ats.json \
  --github   ../sample_inputs/github_profiles.json \
  --notes    ../sample_inputs/recruiter_notes.txt \
  --config   ../sample_inputs/config_default.json \
  --out      ../output/profiles_default.json
```

Custom projection config (renamed/subset fields, no provenance):

```bash
python3 pipeline.py \
  --csv ../sample_inputs/recruiter.csv --ats ../sample_inputs/ats.json \
  --github ../sample_inputs/github_profiles.json --notes ../sample_inputs/recruiter_notes.txt \
  --config ../sample_inputs/config_custom.json \
  --out ../output/profiles_custom.json
```

Any source flag can be omitted — the pipeline runs fine with just one source,
or skips a flag pointing at a missing/unreadable file (with a `[WARN]`, not a crash).

```bash
python3 pipeline.py --notes ../sample_inputs/recruiter_notes.txt --out ../output/notes_only.json
```

Run without `--config` to use the built-in default schema.

## Tests

```bash
python3 tests/test_pipeline.py
# or, if pytest is installed:
python3 -m pytest tests/test_pipeline.py -v
```

17 tests covering normalizer correctness, identity resolution (including the
normalized-vs-raw matching edge case described below), conflict-resolution
priority, confidence monotonicity, and projection/validation behavior.

## Input/Output surface

CLI only, by design choice — see one-pager. Point it at file paths via flags,
get back schema-valid JSON on disk plus a console summary
(`Total candidates / Schema-valid / Flagged`).

## Design decisions worth calling out

**Identity resolution happens on normalized values, not raw strings.**
`"+1-415-555-0192"` and `"4155550192"` are the same phone number but
different strings — matching on raw text under-merges the same candidate
into two records. I match on the post-normalization phone/email instead.
This was the single trickiest bug in the build (caught by `tests/test_pipeline.py::test_identity_merge_via_normalized_phone`,
which intentionally encodes the regression).

**Name-only matches are never trusted alone.** Two "Bob Smith" records with
no shared email, phone, or GitHub link are kept as separate candidates rather
than risk merging two different people. False merges are worse than
duplicates for a hiring tool — see `test_identity_does_not_merge_different_people_same_name`.

**Source priority for conflict resolution:** ATS JSON > Recruiter CSV >
{GitHub, recruiter notes}. Structured, recruiter-curated sources are trusted
over self-reported (GitHub bio) or loosely-parsed (free-text notes) data.
Ties broken by completeness (longer/more populated value wins).

**Confidence is corroboration-aware, not just source-count.** A skill that
appears in 3 sources gets a higher per-skill confidence than one seen in
just 1; `overall_confidence` blends source count, field coverage, and basic
quality signals (presence of email/phone/experience/education).

**Garbage rows are dropped, not faked.** The "UNKNOWN / Spam entry" block in
`recruiter_notes.txt` and Frank Garcia's empty-everything ATS row are kept
distinct — Frank has a real email so he becomes a (mostly-null) candidate;
the spam block has no name pattern match and is silently skipped at
extraction time, never reaching the merge stage.

## Known limitations / explicitly descoped

- Name-only fuzzy matching (e.g. nickname resolution, "Bob" vs "Robert") is
  out of scope — only normalized-identifier matches are trusted, per above.
- Resume PDF/DOCX parsing is not implemented; the assignment only requires
  one unstructured + one structured source, and recruiter notes + GitHub
  cover the unstructured requirement more cheaply than building a resume
  parser in the time available. The extractor interface
  (`RawCandidate` shape) is designed so a `extract_resume_pdf()` function
  could be dropped in without touching merge/project/validate.
- Country/region inference in `normalize_location` uses a hand-built lookup
  table covering common tech hubs, not a full geocoding service — adequate
  for the sample data, would swap for a proper library (e.g. `pycountry` +
  a city gazetteer) at production scale.
