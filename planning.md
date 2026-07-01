# Provenance Guard — Planning

## Milestone 1: Design

### 1. Architecture Narrative

A user submits text through `POST /submit`. The Flask API checks the request
against the rate limiter first. If the caller has exceeded their quota, the
request gets rejected with a 429 before any classification work happens, so an
abusive caller can't burn API quota or clutter the audit log.

If the request passes, the text runs through two independent detection signals:

1. **LLM signal (Groq).** The raw text goes to a Groq-hosted model with a prompt
   asking it to judge whether the text reads as human- or AI-written, and it
   returns a probability plus a short rationale. This is a holistic,
   semantic/stylistic read, the kind of thing a careful human reader would notice.
2. **Stylometric signal (pure Python).** The same text runs through a local
   heuristics module that computes sentence-length variance, type-token ratio,
   and punctuation density, then combines them into a second AI-likelihood
   probability. This one is structural: it doesn't care what the text says, only
   how uniform the writing looks.

Both signals return a score in `[0, 1]`. The confidence scorer combines them, but
not by averaging alone; it also checks whether the two signals agree. Two signals
landing in the same zone raises confidence. Two signals pointing in opposite
directions forces the result into the uncertain band regardless of the average,
because disagreement between independent signals is itself a sign something's
ambiguous.

The combined score and agreement check produce one of three transparency labels
(high-confidence AI, high-confidence human, uncertain — see README for the exact
text). Every submission gets written to the audit log before the response goes
back to the user: inputs, both raw signal scores, the combined score, the label,
a timestamp. That way every classification can be reconstructed later.

If a creator disputes their label, they call `POST /appeal` with the content ID
and their reasoning. This creates an appeal record in a `pending` state, writes an
audit log entry, and returns an appeal ID. A human reviewer later resolves the
appeal through an admin endpoint, which updates the appeal's status, optionally
revises the original label, and writes a final audit log entry closing the loop.

Components touched, in order: client → Flask API → rate limiter → LLM signal
(Groq) → stylometric signal (local) → confidence scorer → label generator → audit
log (write) → response to client. Appeals touch: client → Flask API → rate limiter
→ appeal store (write, `pending`) → audit log (write) → response; later, admin →
appeal store (update) → audit log (write) → notification/response.

### 2. Detection Signals

#### Signal 1 — LLM-based classification (Groq)

- **What it measures:** holistic semantic and stylistic coherence. Does the
  argument flow the way a person's would? Are there the small imperfections,
  digressions, or idiosyncratic word choices typical of human writing, versus the
  smoothed-over, hedge-everything evenness typical of LLM output?
- **Why it differs between human/AI text:** LLMs are trained to produce broadly
  fluent, well-structured, low-risk prose. Humans digress, contradict themselves
  mid-paragraph, use idiosyncratic idioms, and vary register. Asking a model to
  judge "does this sound written by a model" draws on exactly that distributional
  difference.
- **Blind spot:** it's a black box. We don't know which features it's actually
  keying on, so it's vulnerable to surface style — it can penalize a very polished
  human writer, or a non-native English speaker whose phrasing happens to resemble
  LLM output, rather than genuine provenance. It also can't detect a human-edited
  AI draft or an AI output deliberately roughened up to sound human, since it
  judges the finished artifact, not the process that produced it.

#### Signal 2 — Stylometric heuristics (pure Python)

- **What it measures:** measurable statistical uniformity — variance in sentence
  length, type-token ratio (vocabulary diversity relative to text length), and
  punctuation density.
- **Why it differs between human/AI text:** AI text tends toward consistent
  sentence lengths and even pacing, because it's generated token-by-token toward a
  smooth distribution, and it tends to reuse a narrower, more predictable
  vocabulary. Human writing is burstier: short punchy sentences next to long
  winding ones, occasional rare or invented words, irregular punctuation habits.
- **Blind spot:** it's purely structural and has no understanding of meaning, so
  it can't tell a human writing in a very uniform, controlled register (technical
  documentation, legal writing, a non-native speaker taught rigid grammar rules)
  from an actual AI — both produce the same false positive. It's also cheap to
  game deliberately: an AI system explicitly prompted to vary sentence length and
  vocabulary can spoof this signal for free, since it never reads the content,
  only its shape.

One signal is semantic and content-aware, the other is purely structural and
content-blind. A text that fools one is unlikely to fool both for the same
reason, which is the whole basis for using signal agreement in the confidence
score rather than just the average.

### 3. False Positive Walkthrough

**Scenario:** a meticulous human writer, say a non-native English speaker who
learned formal academic writing, submits a tightly structured, evenly paced
essay.

1. **Stylometric signal:** low sentence-length variance and a fairly narrow,
   formal vocabulary score this ~0.6 toward "AI-generated." The structural signal
   mistakes disciplined human writing for machine uniformity.
2. **LLM signal:** the prose is coherent and well organized but has a couple of
   slightly unusual phrasings a native speaker wouldn't use, so it scores this
   ~0.45 — could go either way.
3. **Confidence scorer:** combined average lands around 0.53, and the two
   signals disagree by only 0.15 — not wildly divergent, but neither signal is
   confidently human either. That average falls inside the uncertain band
   `(0.30, 0.70)` finalized in Milestone 2, so the system doesn't emit a
   high-confidence AI label. It emits "uncertain."
4. **Label shown to the user:** the uncertain-variant text (see README), which
   says plainly that the system couldn't confidently determine provenance and
   shows both signal scores instead of a flat accusation. This is the core
   mitigation: ambiguous evidence can't produce a confident false accusation,
   because confidence has to be earned by agreement rather than asserted by
   default.
5. **Appeal:** the writer still feels mislabeled (even "uncertain" can feel
   stigmatizing) and calls `POST /appeal` with `content_id` and a short
   explanation — "I wrote this myself, English is my second language, here's my
   drafting history." This creates a `pending` appeal and an audit log entry.
6. **Resolution:** a human reviewer looks at the original text, both signal
   scores, and the appeal reason, then resolves it (overturn to "human," say, or
   uphold "uncertain" with a note). The resolution goes into the audit log with
   the reviewer's decision and rationale, and the appellant gets notified. The
   original classification record is never deleted or edited — the log keeps
   both the original verdict and the appeal resolution as separate, sequential
   entries, so the whole history stays auditable.

This scenario is why the label design in Milestone 2 has to treat "uncertain" as
a real, non-punitive outcome rather than a fallback bucket.

### 4. API Surface (sketch)

| Endpoint | Method | Accepts | Returns |
|---|---|---|---|
| `/submit` | POST | `{content_id, submitter_id, text}` | `{content_id, label, combined_score, signals: {llm: {score, rationale}, stylometric: {score, sentence_var, ttr, punct_density}}, timestamp}` |
| `/status/{content_id}` | GET | — (path param) | `{content_id, label, combined_score, signals, timestamp, appeal_status}` |
| `/appeal` | POST | `{content_id, submitter_id, reason}` | `{appeal_id, content_id, status: "pending", submitted_at}` |
| `/appeal/{appeal_id}` | GET | — (path param) | `{appeal_id, content_id, status, reason, resolution?}` |
| `/appeal/{appeal_id}/resolve` | POST (admin) | `{decision, notes, reviewer_id}` | `{appeal_id, status: "resolved", decision, resolved_at}` |
| `/audit-log` | GET (admin) | query: `content_id?`, `limit?`, `cursor?` | `{entries: [...], next_cursor}` |

All endpoints sit behind per-IP (or per-`submitter_id`) rate limiting via
Flask-Limiter. `/submit` and `/appeal` are the write paths that need it most,
since they're the ones an abusive caller would hammer.

## Milestone 2: Detailed Design

### 1. Detection Signals — implementation-ready spec

**Signal 1 — LLM classification (Groq).** Send the raw text to a Groq chat
completion with a system prompt instructing the model to return strict JSON:
`{"ai_probability": <int 0-100>, "rationale": "<one sentence>"}`. The prompt
tells the model to weigh semantic coherence, idiosyncrasy, and register, and to
calibrate rather than default to extreme values unless the evidence is
clear-cut. `llm_score = ai_probability / 100.0`, a float in `[0, 1]`. If the Groq
call fails or returns unparseable JSON, retry once, then fall back to
`llm_score = None` and let the scorer proceed on the stylometric signal alone,
flagged `degraded` in the audit log rather than silently fabricating a score.

**Signal 2 — Stylometric heuristics (pure Python, deterministic).** Three
sub-metrics, combined:

- `variance_score = clamp(1 - (stdev(sentence_lengths_in_words) / 8.0), 0, 1)` —
  8.0 words is the calibration constant for a "typical human sentence-length
  stdev"; lower observed variance pushes the score toward 1 (AI-like).
- `ttr_score = clamp(1 - (moving_avg_ttr(text, window=50) / 0.90), 0, 1)` —
  moving-average TTR over 50-word windows avoids the natural TTR-decay-with-length
  problem of whole-document TTR, and falls back to whole-text TTR when the
  submission is shorter than one window. 0.90 is the calibration constant for a
  typical short-text TTR ceiling (see the calibration note below).
- `punct_variety_score = clamp(1 - (distinct_punct_types_used / 6.0), 0, 1)` —
  counts how many of `. , ; : — ! ? "  ( ) …` appear at least once. Humans tend to
  reach for a wider punctuation palette than AI output does.
- Skipped entirely (`stylometric_score = None`) under 20 words. Below that,
  sentence-count and TTR statistics are too noisy to mean anything (edge case #1).

**Calibration note, from Milestone 4 testing:** the constants above started as a
guess (6.0 / 0.65) and got revised after running the milestone's own canonical
single-paragraph test samples (roughly 40-90 words, 3-7 sentences) through the
code. At that length, both `variance_score` and `ttr_score` floored near 0 for
every input, AI or human — real single paragraphs almost never have a
sentence-length stdev under 6 words or a whole-text TTR under 0.65, so the
original constants left those two sub-metrics permanently uninformative and
`punct_variety_score` was doing nearly all the actual discriminating. Raising the
constants to 8.0 / 0.90 gave short paragraphs a non-degenerate range to work with.
Both sub-metrics get more reliable as sentence count grows: a 7-sentence sample
moved `variance_score` from ~0.06 to ~0.44 relative to a 4-sentence sample of
similar style, and a genuinely repetitive, templated AI paragraph (identical
sentence structure repeated six times) correctly maxed `variance_score` at 1.0
and dropped the underlying TTR to 0.28. Net conclusion: this signal is weak on
short (under ~100 word) single submissions and gets stronger on longer or more
repetitive ones. That's a real, length-dependent blind spot on top of the more
abstract one described above, and it's why short submissions end up leaning on
Signal 1 in practice even before the explicit `low_sample_size` fallback kicks in.

`stylometric_score = 0.4*variance_score + 0.35*ttr_score + 0.25*punct_variety_score`,
a float in `[0, 1]`. All three sub-scores get stored alongside the composite, not
just the composite, so the audit log and a reviewer can see why the signal fired.

**Combining into a single confidence score:**

```
if llm_score is None:
    combined_score = stylometric_score
    agreement = None
else:
    combined_score = 0.6*llm_score + 0.4*stylometric_score
    agreement = abs(llm_score - stylometric_score) <= 0.35
```

LLM gets the larger weight (0.6) because it's semantic and, in practice, the
stronger standalone signal; stylometrics acts more as a structural check on it.
Agreement matters as much as the raw average, covered next.

### 2. Uncertainty Representation

`combined_score` isn't "the probability this specific text is AI, ground truth."
It's closer to "how strongly our two signals, pointed at this text, lean toward
AI authorship." A score of 0.6 means mild-to-moderate evidence, not proof. It
isn't calibrated against a labeled dataset in this project (there is no training
data here), so it should be read as a relative confidence score rather than a
statistical probability. That's a stated limitation, not a hidden one.

**Calibration approach:** each raw signal is already bounded to `[0, 1]` by
construction — the LLM reports a percentage directly, and the stylometric score
is a clamped weighted sum. The real calibration decision happens at the combining
step, through the agreement check, not just threshold tuning:

```
if agreement is False:
    label_zone = "uncertain"          # signals disagree -> never confident, regardless of average
elif combined_score >= 0.70:
    label_zone = "likely_ai"
elif combined_score <= 0.30:
    label_zone = "likely_human"
else:
    label_zone = "uncertain"
```

- `combined_score >= 0.70` and signals agree → likely AI (high-confidence AI)
- `combined_score <= 0.30` and signals agree → likely human (high-confidence human)
- everything else — `0.30 < combined_score < 0.70`, or the two signals disagreeing
  by more than 0.35 even if the average lands somewhere confident-looking — →
  uncertain

The disagreement override exists because two independent signals pointing in
opposite directions is itself evidence of ambiguity, even when they happen to
average into a "confident" band. `llm=0.95, stylometric=0.45` averages to 0.75,
but a 0.5 gap between them means the system shouldn't be claiming that kind of
confidence.

### 3. Transparency Label Design (verbatim text)

These three strings are final for this project and are what ships to the README
and the API's `label_text` field. `{pct}` is `round(combined_score * 100)`.

| Variant | Text |
|---|---|
| **High-confidence AI** | `"This content is likely AI-generated (estimated AI likelihood: {pct}%). Our two independent detection signals agree closely. This is an automated assessment, not a certainty — you can appeal below if you believe it's incorrect."` |
| **High-confidence human** | `"This content is likely human-written (estimated AI likelihood: {pct}%). Our two independent detection signals agree closely. This is an automated assessment, not a certainty — you can appeal below if you believe it's incorrect."` |
| **Uncertain** | `"We could not confidently determine whether this content is AI-generated or human-written (estimated AI likelihood: {pct}%). Our detection signals disagreed or landed in an ambiguous range. This result is inconclusive — you can request a human review below."` |

All three variants state the AI-likelihood percentage the same way so users can
compare across labels, call the result an "automated assessment" rather than a
fact, and point to the appeal path in the same sentence every time. Appealing
shouldn't feel like something that only unlocks after an accusation.

### 4. Appeals Workflow

- **Who can appeal:** only the `submitter_id` that originally submitted the
  `content_id`, checked against the stored submission record. It's a simple
  ownership check rather than full auth, but it stops arbitrary third parties
  from appealing content they don't own.
- **What they provide:** `content_id`, `submitter_id`, and a free-text `reason`
  of at least 20 characters, so a bare "no" or "wrong" gets rejected with a 400.
- **What happens on receipt:**
  1. Validate `content_id` exists and `submitter_id` matches the original
     submitter, else 403/404.
  2. Reject if an appeal for this `content_id` is already `pending`, else 409 —
     one open appeal at a time, so the same content can't be spam-appealed.
  3. Create an appeal record: `{appeal_id (uuid4), content_id, submitter_id,
     reason, status: "pending", submitted_at}`.
  4. Write an audit log entry: `{action: "appeal_submitted", appeal_id,
     content_id, submitter_id, timestamp}`.
  5. Return `{appeal_id, status: "pending", submitted_at}` to the client.
- **What a human reviewer sees in the appeal queue:** a list of `pending`
  appeals sorted oldest-first, each row showing `content_id`, the current
  `label`, `combined_score`, both raw signal scores (`llm_score`,
  `stylometric_score`, plus the stylometric sub-metrics), the submitter's
  `reason`, and `submitted_at`. Opening one shows the full original `text`, the
  LLM signal's `rationale`, and a resolve form: `decision`
  (`uphold` / `overturn_to_human` / `overturn_to_ai` / `still_uncertain`) plus a
  required `notes` field. Submitting it calls `/appeal/{id}/resolve`, which sets
  `status: "resolved"`, optionally updates the content's stored `label` (the
  original classification record is never edited in place — a new audit entry
  supersedes it), writes an audit entry `{action: "appeal_resolved", appeal_id,
  decision, reviewer_id, notes, timestamp}`, and returns the resolution to the
  client.

### 5. Anticipated Edge Cases

1. **Very short submissions**, like a 15-word tweet. Sentence-length variance is
   undefined or zero with only one or two sentences, and moving-average TTR
   needs a 50-word window to mean anything, so on short text these sub-metrics
   degenerate to arbitrary extremes rather than real signal. Mitigation: if
   `word_count < 20`, skip the stylometric signal entirely
   (`stylometric_score = None`) and fall back to the LLM signal alone, flagging
   the response `low_sample_size: true` so the label generator can add a caveat
   rather than emit a confident verdict off noise. (Even above 20 words,
   Milestone 4 testing found this signal stays noisy up to roughly 100 words —
   see the calibration note in section 1.)
2. **Formulaic or repetitive creative writing** — a poem, lullaby, or children's
   book that deliberately repeats short lines and simple vocabulary ("The cat
   sat. The cat ran. The cat sat again."). `variance_score` and `ttr_score` will
   both read as strongly AI-like, because repetition is structural uniformity,
   even though it's a deliberate human literary device here. The system has no
   way to tell intentional repetition from generated repetition — that's a
   known, accepted blind spot to disclose rather than silently patch, since
   fixing it generically would need genre detection well beyond this project's
   scope.
3. **ESL or templated professional writing** — a non-native speaker following
   prescriptive grammar rules, or legal and contract boilerplate. Uniform
   sentence structure and a narrow, "safe" vocabulary from following a template
   or rule set mimics the stylometric fingerprint of AI output, producing a
   systematic false-positive tendency for these writer populations. This is the
   exact scenario walked through in Milestone 1's false-positive analysis, and
   it's the main reason the uncertain band is wide (0.30–0.70) rather than a thin
   sliver around 0.5.
4. **Mixed-provenance documents** — a human essay that quotes a long
   AI-generated passage, or the reverse. Both signals score the document as one
   blob; there's no sub-document attribution. A short AI-authored quote inside an
   otherwise human essay can drag the whole document's score toward "uncertain"
   or "likely AI," and the label has no way to say "80% of this is human, one
   paragraph isn't."

## Milestone 4: Signal 2 + Confidence Scoring — Test Results

Tested `score_confidence()` end-to-end through `/submit` on the milestone's four
canonical samples, plus one deliberately templated/repetitive AI paragraph added
to check whether the `likely_ai` zone was even reachable (see the calibration
note in Milestone 2 section 1 for how the stylometric constants got tuned):

| Sample | llm_score | stylometric_score | agreement | combined | label |
|---|---|---|---|---|---|
| Clearly AI (buzzword paragraph) | 0.80 | 0.24 | false | 0.58 | **uncertain** |
| Clearly human (ramen review) | 0.20 | 0.21 | true | 0.20 | **likely_human** |
| Borderline: formal human (monetary policy) | 0.60 | 0.23 | false | 0.45 | **uncertain** |
| Borderline: lightly-edited AI (remote work) | 0.40 | 0.22 | true | 0.33 | **uncertain** |
| Templated AI (repeated sentence structure) | 0.95 | 0.85 | true | 0.91 | **likely_ai** |

Takeaways:

- All three label zones are reachable, and the combined score spans a wide range
  (0.20 → 0.91) across clearly different inputs — it isn't collapsing to one
  number regardless of what goes in.
- Both "borderline" samples land in **uncertain**, which is the right outcome by
  construction — that's what "borderline" should produce.
- The "clearly AI" buzzword sample doesn't reach `likely_ai`. Signal 1 is
  confident (0.80), but Signal 2 isn't corroborating (0.24), because a
  4-sentence, 43-word paragraph is too short for the stylometric sub-metrics to
  be reliable. The agreement override forces `uncertain` here. That's a real
  trade-off of the disagreement design from Milestone 1: it protects hard against
  confident-but-wrong single-signal verdicts, at the cost of also softening some
  true positives when the corroborating signal doesn't have enough text to work
  with. This isn't a hard ceiling, though — a longer, more repetitive AI
  paragraph reached `likely_ai` (0.91) once Signal 2 had enough structure to
  agree.

## Milestone 5: Production Layer — Test Results

**Transparency labels.** `labels.py` maps each `label_zone` to the exact
verbatim text from Milestone 2 section 3, character-for-character, with `{pct}`
filled from `round(combined_score * 100)`. Checked directly by calling
`generate_label()` for all three zones and diffing against the spec (all three
matched exactly), and again indirectly through `/submit`: the `label` field
visibly changes wording between a `likely_human` response (~0.20), an
`uncertain` response (~0.46), and a `likely_ai` response (~0.91) from the
Milestone 4 test set, so it's not a fixed string regardless of score.

**Appeals.** `POST /appeal` takes `{content_id, creator_reasoning}`, looks up
the original submission in the in-memory store (404 if unknown), flips that
submission's status to `under_review`, and writes a new audit log entry
carrying the original attribution/confidence/signal scores plus
`appeal_reasoning` and `status: "under_review"` — the original entry is never
edited. Tested with a real submission's `content_id`:

```
POST /appeal {"content_id": "1205a829-...", "creator_reasoning": "I wrote this
myself... I am a non-native English speaker and my writing style may appear more
formal than typical."}
→ {"content_id": "1205a829-...", "appeal_id": "8f0ae77a-...", "status": "under_review", ...}
```

`GET /log` afterward shows two entries for that `content_id`: the original
`status: "classified"` entry and the new `status: "under_review"` entry with
`appeal_reasoning` populated, both annotated `"appeal_filed": true` (the `/log`
route cross-checks the live store, so the append-only file itself never needs
mutating). Also checked the two failure paths: appealing an unknown `content_id`
returns 404, and omitting `creator_reasoning` returns 400.

**Rate limiting.** `10 per minute; 100 per day` on `/submit`, `5 per minute; 20
per day` on `/appeal`, via Flask-Limiter with `storage_uri="memory://"`. A real
writer submitting their own work rarely posts more than a few pieces back to
back, so 10/minute comfortably covers rapid legitimate use (resubmitting a
lightly edited draft, say) while a scripted flood trips the limit almost
immediately; 100/day caps sustained abuse from a single client without blocking
a genuinely prolific user. Appeals are rarer and more deliberate since they
require writing an actual explanation, so a tighter 5/minute and 20/day still
leaves headroom without inviting spam-appealing. Verified with the milestone's
12-request burst against `/submit`:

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

Exactly 10 succeed; the 11th and 12th come back `429`, confirming the limiter is
active and sitting right at the configured threshold.

## Architecture

A single submission moves left to right through the rate limiter, both
detection signals, the confidence scorer, and the label generator, with every
hop's output written to the audit log before the client sees a response.
Appeals run a shorter, separate path — validate ownership, persist a `pending`
appeal, log it — that a human reviewer later closes out through a resolve
action, which writes a closing audit entry and can revise (never erase) the
original label.

### Submission flow

```
Client                Flask API           Rate Limiter        Signal 1 (Groq LLM)     Signal 2 (Stylometric)     Confidence Scorer      Label Generator        Audit Log            Response
  |                       |                     |                     |                        |                        |                      |                      |                    |
  |--POST /submit-------->|                     |                     |                        |                        |                      |                      |                    |
  |   {text, content_id}  |--check quota-------->|                     |                        |                        |                      |                      |                    |
  |                       |<--ok / 429-----------|                     |                        |                        |                      |                      |                    |
  |                       |--raw text----------------------------------->|                        |                      |                      |                      |                    |
  |                       |<--llm_score, rationale-----------------------|                        |                      |                      |                      |                    |
  |                       |--raw text------------------------------------------------------------->|                      |                      |                      |                    |
  |                       |<--style_score, features-----------------------------------------------|                      |                      |                      |                    |
  |                       |--llm_score + style_score------------------------------------------------------------------->|                      |                      |                    |
  |                       |<--combined_score, agreement flag------------------------------------------------------------|                      |                      |                    |
  |                       |--combined_score, agreement flag------------------------------------------------------------------------------------>|                      |                    |
  |                       |<--label (AI / human / uncertain) + text---------------------------------------------------------------------------- |                      |                    |
  |                       |--content_id, scores, label, timestamp------------------------------------------------------------------------------------------------------>|                    |
  |                       |<--ack (log written)---------------------------------------------------------------------------------------------------------------------- |                    |
  |<--label, combined_score, signal breakdown, timestamp---------------------------------------------------------------------------------------------------------------------------------|
```

### Appeal flow

```
Client                 Flask API            Rate Limiter          Appeal Store              Audit Log              Reviewer (admin)          Notification
  |                        |                      |                       |                        |                        |                        |
  |--POST /appeal--------->|                      |                       |                        |                        |                        |
  |  {content_id, reason}  |--check quota--------->|                       |                        |                        |                        |
  |                        |<--ok / 429------------|                       |                        |                        |                        |
  |                        |--content_id, reason, submitter_id----------->|                        |                        |                        |
  |                        |<--appeal_id, status=pending--------------------|                        |                        |                        |
  |                        |--appeal_id, status=pending, timestamp------------------------------->|                        |                        |                        |
  |<--appeal_id, status=pending------------------------------------------------------------------------------------------------------------------------------------------------------------|
  |                        |                      |                       |                        |                        |                        |
  |                        |                POST /appeal/{id}/resolve   {decision, notes}          |                        |                        |
  |                        |<-----------------------------------------------------------------------------------------------------------------------|                        |
  |                        |--appeal_id, decision, notes----------------->|                        |                        |                        |
  |                        |<--status=resolved, decision--------------------|                        |                        |                        |
  |                        |--appeal_id, decision, reviewer_id, timestamp----------------------->|                        |                        |                        |
  |                        |--appeal_id, decision, content_id---------------------------------------------------------------------------------->|                        |
  |                        |                      |                       |                        |                        |         notify submitter------------------------->|
```

Arrows carry: raw text (client → signals), per-signal probability plus
supporting detail (signals → scorer), combined score and agreement flag (scorer
→ label generator), label text and full score breakdown (label generator →
audit log → client), and appeal reason and decision plus notes (appeal flow).

## AI Tool Plan

How I'll use an AI coding tool for each remaining implementation milestone:
which spec sections go into the prompt, what I ask it to generate, and how I
verify the output before trusting it.

### M3 — Submission endpoint + first signal

- **Spec sections provided:** "Milestone 2 → 1. Detection Signals" (Signal 1
  spec only) plus the submission-flow diagram under `## Architecture`.
- **What I'll ask for:** a minimal Flask app skeleton (`/submit` route, request
  validation for `content_id`/`submitter_id`/`text`) plus a standalone
  `get_llm_score(text) -> {"llm_score": float, "rationale": str}` function that
  calls Groq per the exact prompt/JSON-shape spec above.
- **How I'll verify:** call `get_llm_score()` directly, outside the Flask route,
  on 3-4 hand-picked inputs — a clearly AI-generated paragraph, a clearly human
  one (an email I actually wrote), and a short edge case — and check the
  returned score and rationale make sense before wiring it into `/submit`. Only
  after that passes do I hit the actual endpoint with curl.

### M4 — Second signal + confidence scoring

- **Spec sections provided:** "Milestone 2 → 1. Detection Signals" (Signal 2 and
  the combining formula) and "→ 2. Uncertainty Representation" (thresholds,
  agreement override), plus the submission-flow diagram.
- **What I'll ask for:** the `get_stylometric_score(text)` function implementing
  the three sub-metrics and weighted composite exactly as specified, plus
  `score_confidence(llm_score, stylometric_score)` implementing the
  agreement-override threshold logic.
- **How I'll check:** run both functions side by side on a small hand-built test
  set — 2 clearly-AI samples, 2 clearly-human samples, 1 short sample, 1
  repetitive poem — and confirm scores move in the expected direction between
  the AI and human samples, the poem reproduces the anticipated stylometric
  false-positive from edge case #2, and an artificially disagreeing pair (say
  `llm=0.9, stylometric=0.1`) lands in `"uncertain"` instead of averaging into a
  confident zone.

### M5 — Production layer (labels + appeals + safety)

- **Spec sections provided:** "Milestone 2 → 3. Transparency Label Design"
  (verbatim text table) and "→ 4. Appeals Workflow", plus the appeal-flow
  diagram.
- **What I'll ask for:** the label-generation function that maps `label_zone`
  and `pct` to the exact verbatim strings (copy-pasted, not paraphrased), the
  `/appeal` and `/appeal/{id}/resolve` endpoints per the workflow spec,
  rate-limiter wiring on `/submit` and `/appeal`, and the audit-log writer.
- **How I'll verify:** force each of the three `label_zone` values through the
  label function and diff against the verbatim table character-for-character;
  submit content, appeal it, and confirm the appeal starts `pending`, shows up
  in the queue endpoint, and moves to `resolved` with the label updated after
  calling the resolve endpoint; push `/submit` past its rate limit and confirm a
  429, not a 500 or a silent pass-through; tail the audit log after a full
  submit-appeal-resolve cycle and confirm every step wrote a distinct,
  timestamped entry.
