# Provenance Guard

**What this is, in plain terms:** you submit a piece of writing, and the system
tells you whether it looks AI-generated, human-written, or whether it honestly
can't tell, along with a percentage and a plain-language explanation instead of a
flat yes/no verdict. If you think the system got it wrong, you can appeal, and
every decision it makes gets written to a permanent, structured log so it can be
checked later.

Under the hood it's a Flask API that runs submitted text through two independent
detection methods, combines their opinions into one confidence score, and turns
that score into one of three human-readable labels. It also rate-limits itself so
the API can't be flooded, and logs every classification and appeal.

Full design rationale, calibration testing, and the architecture diagram live in
[planning.md](planning.md). This README covers the setup, the API, the reasoning
behind the signals and scoring, the transparency labels, rate limits, known
limitations, and how AI tools were used to build this.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
echo "GROQ_API_KEY=your-key-here" > .env
python3 app.py
```

The app runs on port 5001 (port 5000 collides with macOS's AirPlay Receiver).

## API

| Endpoint | Method | Body | Returns |
|---|---|---|---|
| `/submit` | POST | `{text, creator_id}` | `content_id, attribution, confidence, label, signals, agreement, timestamp` |
| `/appeal` | POST | `{content_id, creator_reasoning}` | `content_id, appeal_id, status: "under_review", timestamp` |
| `/log` | GET | — | `{entries: [...]}`, the most recent audit log entries, each annotated `appeal_filed` |

Example:

```bash
curl -s -X POST http://localhost:5001/submit \
  -H "Content-Type: application/json" \
  -d '{"text": "The sun dipped below the horizon...", "creator_id": "test-user-1"}' | python3 -m json.tool
```

Actual response from a real run:

```json
{
    "agreement": true,
    "attribution": "uncertain",
    "confidence": 0.46378889885902763,
    "content_id": "1205a829-1d7c-4ed6-b1c3-88dd0efa56c1",
    "label": "We could not confidently determine whether this content is AI-generated or human-written (estimated AI likelihood: 46%). Our detection signals disagreed or landed in an ambiguous range. This result is inconclusive — you can request a human review below.",
    "signals": {
        "llm": {
            "llm_score": 0.4,
            "rationale": "The text exhibits a serene and descriptive style, but its simplicity and lack of distinct idiosyncrasies make it difficult to attribute to a human or AI with certainty."
        },
        "stylometric": {
            "stylometric_score": 0.5594722471475692,
            "word_count": 29,
            "variance_score": 0.9116116523516815,
            "ttr_score": 0.08045977011494254,
            "punct_variety_score": 0.6666666666666667
        }
    },
    "timestamp": "2026-07-01T01:11:15.282061+00:00"
}
```

`attribution` is the category, `confidence` is the combined score, and `label`
is the full transparency-label text — all in one JSON body, with both
individual signal scores sitting under `signals` so the combined score is never
the only thing shown.

## Detection signals — what and why

Two signals, chosen to be different *kinds* of evidence rather than two
variations on the same idea. If both agree, that's stronger evidence than either
alone; if they disagree, the disagreement itself is informative.

1. **LLM classification (Groq).** The model reads the text and judges whether it
   sounds like something a person would write: is the tone consistent, are there
   small human imperfections or digressions, does it hedge the way LLMs are
   trained to? It's a semantic, holistic read, understanding meaning rather than
   just counting words.

   Why this signal: it's the closest thing to "would a careful human reader
   notice something off," and it catches things a formula can't, like an essay
   that's grammatically fine but weirdly generic. Its blind spot is that it's a
   black box — we don't know exactly what it's keying on, so it can penalize
   writing styles that are merely unusual (a non-native English speaker, a very
   polished technical writer) instead of genuinely AI-generated text. It also
   judges the finished product, not how it was made, so it can't distinguish
   "wrote it themselves" from "wrote it themselves after heavily editing an AI
   draft."

2. **Stylometric heuristics (pure Python).** Three purely statistical
   properties: how much sentence length varies, how repetitive the vocabulary is
   (type-token ratio), and how many distinct punctuation marks show up. No
   understanding of meaning, just counting.

   Why this signal: AI text tends to be structurally even — similar sentence
   lengths, moderate vocabulary reuse, restrained punctuation, because it's
   generated to be broadly fluent and safe. Humans are burstier, mixing short
   sentences with long winding ones and reaching for idiosyncratic punctuation.
   That's a genuinely different axis of evidence from "does it sound human"; this
   one asks "does it *look* structurally human," measurable without reading a
   word for meaning. Its blind spot is that it has no idea what the text is
   about, so a human writing in a deliberately uniform style (technical
   documentation, poetry with repetition, someone following strict grammar
   rules) gets penalized the same way an actual AI would. It's also easy to spoof
   on purpose: an AI told to vary its sentence length can pass this check for
   free, since it only ever reads the shape of the text, never the content.

**Why combine them this way, and what I'd change for real deployment.** The two
signals fail in different, mostly unrelated ways, so requiring them to agree
before declaring high confidence (see Confidence Scoring below) is a cheap way to
catch cases where one signal is being fooled. If this were a real deployed
system rather than a class project, the biggest change would be calibrating both
signals against an actual labeled dataset of known-human and known-AI text — the
thresholds and weights here are hand-tuned against a handful of test paragraphs,
which is a reasonable starting point but not a substitute for real data. I'd also
want a third, differently shaped signal, something like perplexity/burstiness
scoring from an open-source detector, or metadata like edit history and typing
cadence if the platform can capture it, so that two signals being wrong in the
same direction doesn't quietly produce false confidence.

## Confidence scoring — what and why

Both signals output a 0–1 "AI-likelihood." They combine as:

```
combined_score = 0.6 * llm_score + 0.4 * stylometric_score
agreement = abs(llm_score - stylometric_score) <= 0.35
```

The LLM signal gets more weight (0.6) because it's generally the stronger
standalone signal. But the weighted average alone doesn't decide the label — if
the two signals disagree by more than 0.35, the result is forced to `uncertain`
regardless of what the average says:

```
if agreement is False:      → "uncertain"
elif combined_score >= 0.70: → "likely_ai"
elif combined_score <= 0.30: → "likely_human"
else:                         → "uncertain"
```

The core risk this project is designed against is a confident false accusation:
telling a real human writer, with an authoritative-sounding percentage, that
their work is AI-generated. Averaging alone can produce a "confident" number even
when the underlying evidence is shaky — one signal at 0.95 and the other at 0.55
averages to 0.75, a "confident AI" score built on real disagreement. The
agreement check exists to catch that: confidence has to be earned by two
different kinds of evidence pointing the same way, not just computed.

Two real examples from Milestone 4 testing, same pipeline, very different
outcomes:

| Input | llm_score | stylometric_score | agreement | combined | label |
|---|---|---|---|---|---|
| A deliberately templated AI paragraph (same sentence structure repeated 6 times: *"The implementation of artificial intelligence in healthcare offers many benefits..."*) | 0.95 | 0.85 | true | **0.91** | **likely_ai** |
| A casual, personal restaurant review (*"ok so i finally tried that new ramen place downtown and honestly? underwhelming..."*) | 0.20 | 0.21 | true | **0.20** | **likely_human** |

Same code, same formula, a 0.71 spread between them, which is the point: the
scoring produces meaningful variation instead of converging on one number
regardless of input. (Milestone 4 also uncovered a real calibration bug in the
stylometric sub-metrics — see Spec Reflection below for the full story.)

What I'd change for real deployment: the 0.70/0.30 thresholds and the 0.35
agreement gap are round numbers chosen for this project, not derived from a
precision/recall curve against labeled data. In production I'd track
false-positive and false-negative rates from actual appeal outcomes over time
and adjust the thresholds from that feedback loop instead of leaving them as
static, hand-picked cutoffs — probably per domain too, since academic writing
and casual social posts likely need different lines drawn.

## Transparency labels

The three label variants, verbatim, with `{pct}` filled in from the rounded
`combined_score * 100`:

| Variant | Text |
|---|---|
| **High-confidence AI** | `"This content is likely AI-generated (estimated AI likelihood: {pct}%). Our two independent detection signals agree closely. This is an automated assessment, not a certainty — you can appeal below if you believe it's incorrect."` |
| **High-confidence human** | `"This content is likely human-written (estimated AI likelihood: {pct}%). Our two independent detection signals agree closely. This is an automated assessment, not a certainty — you can appeal below if you believe it's incorrect."` |
| **Uncertain** | `"We could not confidently determine whether this content is AI-generated or human-written (estimated AI likelihood: {pct}%). Our detection signals disagreed or landed in an ambiguous range. This result is inconclusive — you can request a human review below."` |

All three report the AI-likelihood percentage the same way, call the result an
"automated assessment" rather than a fact, and mention the appeal path in the
same sentence, so appealing isn't gated behind an accusation.

All three are reachable, and the text actually changes with the score rather
than staying fixed: a casual personal anecdote comes back `likely_human`
(~20%), a repetitive templated paragraph comes back `likely_ai` (~91%), and a
formal-but-short paragraph comes back `uncertain` (~46%).

## Appeals workflow

`POST /appeal` accepts `{content_id, creator_reasoning}`. On receipt it:

1. Looks up the original submission by `content_id` (404 if it doesn't exist,
   400 if `creator_reasoning` is missing).
2. Flips that submission's status to `under_review` in the in-memory store.
3. Writes a new audit log entry, carrying the original attribution, confidence,
   and both signal scores plus `status: "under_review"` and
   `appeal_reasoning` — the original classification entry is never edited.
4. Returns `{content_id, appeal_id, status: "under_review", timestamp}`.

There's no automated re-classification; resolving an appeal is a human step
that's out of scope here. Tested end to end with a real submission's
`content_id`:

```bash
curl -s -X POST http://localhost:5001/appeal \
  -H "Content-Type: application/json" \
  -d '{"content_id": "1205a829-1d7c-4ed6-b1c3-88dd0efa56c1", "creator_reasoning": "I wrote this myself from personal experience. I am a non-native English speaker and my writing style may appear more formal than typical."}' | python3 -m json.tool
```

```json
{
    "appeal_id": "8f0ae77a-9a69-4c4b-86c9-37a5f57e22a2",
    "content_id": "1205a829-1d7c-4ed6-b1c3-88dd0efa56c1",
    "status": "under_review",
    "timestamp": "2026-07-01T01:12:13.117792+00:00"
}
```

`/log` afterward shows two entries for this `content_id`: the original
`classified` entry, and this new `under_review` entry with `appeal_reasoning`
populated (see the sample below).

## Rate limiting

Via Flask-Limiter, `storage_uri="memory://"`:

- **`/submit`: 10 per minute, 100 per day.** A writer submitting their own work
  rarely posts more than a handful of pieces in a burst, so 10/minute covers
  legitimate rapid use like resubmitting a lightly edited draft, while a
  scripted flood trips the limit almost immediately. 100/day caps sustained
  abuse from one client without blocking a genuinely prolific user.
- **`/appeal`: 5 per minute, 20 per day.** Appeals require writing an actual
  explanation, so legitimate traffic is naturally slower; this still leaves
  headroom for someone appealing several pieces without inviting
  spam-appealing.

Verified with a 12-request burst against `/submit`, sent as fast as possible:

```bash
for i in $(seq 1 12); do
  curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:5001/submit \
    -H "Content-Type: application/json" \
    -d '{"text": "This is a test submission for rate limit testing purposes only.", "creator_id": "ratelimit-test"}'
done
```

Output:

```
200
200
200
200
200
200
200
200
200
200
429
429
```

The first 10 succeed; the 11th and 12th come back `429`, right at the configured
threshold.

## Audit log

Structured JSON Lines at `data/audit_log.jsonl`, never `print()`, one entry per
submission and one per appeal. `GET /log` returns the most recent entries,
annotated with a live `appeal_filed` flag. Sample entries from the actual log,
one of each attribution outcome plus an appeal pair on the same `content_id`:

```json
{"content_id": "9c7d0173-fcce-40d5-9e55-911a08063673", "creator_id": "test-user-3", "timestamp": "2026-07-01T00:38:31.511627+00:00", "attribution": "likely_ai", "confidence": 0.8, "llm_score": 0.8, "status": "classified"}
{"content_id": "14ef5e53-4670-4dac-a1f0-9a7a2a78750b", "creator_id": "tester", "timestamp": "2026-07-01T00:54:55.226424+00:00", "attribution": "likely_human", "confidence": 0.2026, "llm_score": 0.2, "stylometric_score": 0.2064, "agreement": true, "status": "classified"}
{"content_id": "3624731e-a9b2-476c-bfec-9cdecf60fb3c", "creator_id": "tester", "timestamp": "2026-07-01T00:54:56.428816+00:00", "attribution": "likely_ai", "confidence": 0.9098, "llm_score": 0.95, "stylometric_score": 0.8494, "agreement": true, "status": "classified"}
{"content_id": "1205a829-1d7c-4ed6-b1c3-88dd0efa56c1", "creator_id": "test-user-1", "timestamp": "2026-07-01T01:11:15.282061+00:00", "attribution": "uncertain", "confidence": 0.4638, "llm_score": 0.4, "stylometric_score": 0.5595, "agreement": true, "status": "classified"}
{"content_id": "1205a829-1d7c-4ed6-b1c3-88dd0efa56c1", "appeal_id": "8f0ae77a-9a69-4c4b-86c9-37a5f57e22a2", "creator_id": "test-user-1", "timestamp": "2026-07-01T01:12:13.117792+00:00", "attribution": "uncertain", "confidence": 0.4638, "llm_score": 0.4, "stylometric_score": 0.5595, "agreement": true, "status": "under_review", "appeal_reasoning": "I wrote this myself from personal experience. I am a non-native English speaker and my writing style may appear more formal than typical."}
```

Every entry captures timestamp, content ID, attribution result, combined
confidence score, both individual signal scores, and current status. `GET /log`
cross-references the live store to also expose whether an appeal has been filed.

## Known limitations

At least two specific things this system gets wrong, tied to how the signals
actually work rather than a generic "detection is imperfect" disclaimer:

1. **Repetitive or formulaic creative writing** — poems, lullabies, children's
   books — gets mislabeled as AI-generated. `variance_score` rewards low
   sentence-length variance and `ttr_score` rewards low vocabulary diversity,
   both treated as AI-like structural uniformity. But repetition is a deliberate
   literary device in genuinely human writing ("The cat sat. The cat ran. The
   cat sat again."). The heuristic can't tell "uniform because generated" from
   "uniform because the writer chose a repeating structure on purpose" — it only
   measures the shape of the text, never why the shape is that way.
2. **Non-native English writers and people using rigid templates** — legal
   boilerplate, form emails, ESL academic writing — trend toward false
   positives, for the same underlying reason. Following prescriptive grammar
   rules or a fixed template produces the same statistically uniform sentence
   lengths and constrained vocabulary the stylometric signal reads as AI-like,
   for reasons that have nothing to do with how the text was actually written.
   This is the scenario worked through in `planning.md`'s Milestone 1
   false-positive analysis, and it's the main reason the uncertain band is wide
   (0.30–0.70) rather than a thin sliver around 0.5 — though that only keeps the
   system from being *confidently* wrong about it, it doesn't remove the risk.
3. **Very short submissions get little real benefit from the stylometric
   signal.** It's skipped entirely under 20 words, and testing showed it stays
   noisy up to roughly 100 words (see Spec Reflection), so a tweet-length
   submission is effectively being judged by the LLM signal alone, even though
   the response looks like two signals agreeing.

## Spec reflection

**How the spec helped.** Writing out the exact combining formula and the
`likely_ai` / `likely_human` / `uncertain` thresholds in `planning.md` before
touching code made Milestone 4's implementation almost mechanical — no
ambiguity to resolve while coding, and every test result could be checked
against a written number instead of a gut feeling.

**Where the implementation diverged, and why.** The spec's original stylometric
calibration constants (`SENTENCE_STDEV_CALIBRATION = 6.0`, `TTR_CALIBRATION =
0.65`, a 50-word minimum) were guesses, written down before any real text had
run through the code. Milestone 4 testing showed they were wrong in a specific
way: on the milestone's own canonical test paragraphs, both sub-metrics floored
at 0 for every single input regardless of whether it was AI or human, because
real single paragraphs almost never have a sentence-length stdev under 6 words
or a whole-text vocabulary diversity under 0.65. The constants only made sense
for much longer documents than the ones actually being tested. I recalibrated
them to 8.0 / 0.90 and lowered the minimum word count to 20, based on the
numbers actually observed, and updated `planning.md` to match rather than let
the spec and the code quietly disagree. A spec written before you have real data
is a hypothesis; testing is what turns it into a calibration.

## AI usage

This project was built working directly with Claude Code across all six
milestones. Two specific instances:

1. **Stylometric signal implementation and calibration (Milestone 4).** I asked
   the AI to implement the stylometric heuristics exactly as specified in
   `planning.md`: sentence-length variance, moving-average type-token ratio, and
   punctuation variety, combined with the 0.4/0.35/0.25 weights. It produced
   working code on the first pass, using the calibration constants as written in
   the spec at the time. Running it against the milestone's own canonical test
   paragraphs showed those constants were badly miscalibrated: two of the three
   sub-metrics returned 0 for every single test case, meaning punctuation
   variety was quietly doing all the actual work. I had the AI print the
   intermediate values, we traced the cause together (the constants assumed
   much longer documents than the ones being tested), and I directed a
   recalibration to new constants pulled from the observed data, plus a lower
   word-count gate. The AI didn't catch this on its own — it took running the
   numbers and comparing them to what I expected to surface it.
2. **Appeals endpoint and rate limiting (Milestone 5).** I gave the AI the
   appeals-workflow section of the spec and asked it to generate the `/appeal`
   route and wire in Flask-Limiter. The generated code worked correctly on the
   first real test, verified with an actual `content_id` from a prior
   submission and confirming the audit log picked up both the original entry
   and the new `under_review` entry. The one override had nothing to do with
   the appeals logic: the server failed to start, and it turned out port 5000
   was claimed by macOS's built-in AirPlay Receiver, a known quirk rather than a
   bug in the generated code. I had the AI move the app to port 5001 and
   re-verify every prior endpoint test still passed on the new port.

In both cases the generated code got tested against real inputs before being
trusted, either by calling the function directly and inspecting the output, or
by hitting the live endpoint with curl and checking the response and audit log,
rather than assuming a plausible-looking implementation was a correct one.
