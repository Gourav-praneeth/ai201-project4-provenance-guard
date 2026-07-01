# Provenance Guard — Planning

## Milestone 1: Design

### 1. Architecture Narrative

A user submits a piece of text through `POST /submit`. The Flask API first checks the
request against the rate limiter (Flask-Limiter) — if the caller has exceeded their
quota, the request is rejected with a 429 before any classification work happens, so
abusive callers can't burn API quota or skew the audit log.

If the request passes, the text moves through two independent detection signals:

1. **LLM signal (Groq).** The raw text is sent to a Groq-hosted model with a prompt
   asking it to judge whether the text reads as human- or AI-written, returning a
   probability plus a short rationale. This captures holistic, semantic/stylistic
   judgment — the kind of thing a careful human reader would notice.
2. **Stylometric signal (pure Python).** The same raw text is run through a local
   heuristics module that computes sentence-length variance, type-token ratio, and
   punctuation density, then combines them into a second AI-likelihood probability.
   This captures structural/statistical uniformity, independent of what the text
   actually says.

Both signals return a normalized score in `[0, 1]` (probability the text is
AI-generated). The **confidence scorer** combines them — not just by averaging, but
by also checking whether the two signals *agree*. Two signals landing in the same
zone raises confidence; two signals pointing in opposite directions forces the result
into the uncertain band regardless of the average, because disagreement between
independent signals is itself evidence of ambiguity.

The combined score and agreement check produce one of three **transparency labels**
(high-confidence AI, high-confidence human, uncertain — see README for verbatim
text). Every submission — inputs, both raw signal scores, the combined score, the
label, and a timestamp — is written to the **audit log** before the response is
returned to the user, so every classification is reconstructable after the fact.

If a creator disputes their label, they call `POST /appeal` with the content ID and
their reasoning. This creates an appeal record in a `pending` state, writes an audit
log entry, and returns an appeal ID. A human reviewer later resolves the appeal via
an admin endpoint, which updates the appeal's status, optionally revises the original
label, and writes a final audit log entry closing the loop.

**Components touched, in order:** client → Flask API → rate limiter → LLM signal
(Groq) → stylometric signal (local) → confidence scorer → label generator → audit
log (write) → response to client. Appeals touch: client → Flask API → rate limiter
→ appeal store (write, `pending`) → audit log (write) → response; later, admin →
appeal store (update) → audit log (write) → notification/response.

### 2. Detection Signals

#### Signal 1 — LLM-based classification (Groq)

- **What it measures:** Holistic semantic and stylistic coherence — does the
  argument flow the way a person's would, are there the small imperfections,
  digressions, or idiosyncratic word choices typical of human writing, or the
  smoothed-over, hedge-everything evenness typical of LLM output.
- **Why it differs between human/AI text:** LLMs are trained to produce broadly
  fluent, well-structured, low-risk prose. Humans digress, contradict themselves
  mid-paragraph, use idiosyncratic idioms, and vary register. A model asked to judge
  "does this sound written-by-a-model" is drawing on exposure to exactly this
  distributional difference.
- **Blind spot:** It's a black box — we don't know *which* features it's actually
  keying on, so it's vulnerable to surface style (e.g., penalizing very polished
  human writers, or a non-native English speaker whose phrasing patterns resemble
  LLM output) rather than genuine provenance. It also can't detect a *human-edited*
  AI draft or an AI output deliberately "roughened up" to sound human — it judges
  the artifact, not the process that produced it.

#### Signal 2 — Stylometric heuristics (pure Python)

- **What it measures:** Measurable statistical uniformity — variance in sentence
  length, type-token ratio (vocabulary diversity relative to text length), and
  punctuation density.
- **Why it differs between human/AI text:** AI text tends toward consistent sentence
  lengths and even pacing because it's generated token-by-token toward a smooth
  distribution; it also tends to reuse a narrower, more "expected" vocabulary.
  Human writing is burstier — short punchy sentences next to long winding ones,
  occasional rare or invented words, irregular punctuation habits.
- **Blind spot:** It's purely structural and has zero understanding of meaning, so
  it can't catch a human who happens to write in a very uniform, controlled register
  (technical documentation, legal writing, non-native speakers taught rigid
  grammar rules) — these produce false positives. It's also easy to game
  deliberately: an AI system explicitly prompted to vary sentence length and
  vocabulary can spoof this signal cheaply, since it never inspects content, only
  surface statistics.

Because one signal is semantic (content-aware) and the other is purely structural
(content-blind), a text that fools one is unlikely to fool both for the same reason —
that's the basis for using signal *agreement* as part of the confidence score, not
just the average.

### 3. False Positive Walkthrough

**Scenario:** A meticulous human writer — say, a non-native English speaker who
learned formal academic writing — submits a tightly structured, evenly-paced essay.

1. **Stylometric signal:** Low sentence-length variance and a fairly narrow, formal
   vocabulary → scores this ~0.6 toward "AI-generated" (structural signal
   mistakes disciplined human writing for machine uniformity).
2. **LLM signal:** The prose is coherent and well-organized but has a couple of
   slightly unusual phrasings a native speaker wouldn't use → scores this ~0.45
   ("could go either way").
3. **Confidence scorer:** Combined average ≈ 0.53, and the two signals disagree by
   only 0.15 (not wildly divergent, but neither signal is confidently human). This
   average falls inside the uncertain band `(0.30, 0.70)` finalized in Milestone 2,
   so the system does **not**
   emit a high-confidence AI label — it emits **"uncertain."**
4. **Label shown to the user:** the uncertain-variant text (see README), which
   explicitly says the system could not confidently determine provenance and
   presents both signal scores rather than a flat accusation. This is the core
   mitigation: the system is designed so that ambiguous evidence *cannot* produce a
   confident false accusation — confidence is earned by agreement, not asserted by
   default.
5. **Appeal:** The writer still feels mislabeled (even "uncertain" can feel
   stigmatizing) and calls `POST /appeal` with `content_id` and a short explanation
   ("I wrote this myself, English is my second language, here's my drafting
   history"). This creates a `pending` appeal and an audit log entry.
6. **Resolution:** A human reviewer looks at the original text, both signal scores,
   and the appeal reason, then resolves the appeal (e.g., overturn to "human," or
   uphold "uncertain" with a note). The resolution is written to the audit log with
   the reviewer's decision and rationale, and the appellant is notified. The original
   classification record is never deleted or silently edited — the audit log
   preserves both the original verdict and the appeal resolution as sequential
   entries, so the full history is auditable.

This scenario is why the label design (Milestone 2) must give "uncertain" real
weight as a first-class, non-punitive outcome, not just a fallback bucket.

### 4. API Surface (sketch)

| Endpoint | Method | Accepts | Returns |
|---|---|---|---|
| `/submit` | POST | `{content_id, submitter_id, text}` | `{content_id, label, combined_score, signals: {llm: {score, rationale}, stylometric: {score, sentence_var, ttr, punct_density}}, timestamp}` |
| `/status/{content_id}` | GET | — (path param) | `{content_id, label, combined_score, signals, timestamp, appeal_status}` |
| `/appeal` | POST | `{content_id, submitter_id, reason}` | `{appeal_id, content_id, status: "pending", submitted_at}` |
| `/appeal/{appeal_id}` | GET | — (path param) | `{appeal_id, content_id, status, reason, resolution?}` |
| `/appeal/{appeal_id}/resolve` | POST (admin) | `{decision, notes, reviewer_id}` | `{appeal_id, status: "resolved", decision, resolved_at}` |
| `/audit-log` | GET (admin) | query: `content_id?`, `limit?`, `cursor?` | `{entries: [...], next_cursor}` |

All endpoints are subject to per-IP (or per-`submitter_id`) rate limiting via
Flask-Limiter; `/submit` and `/appeal` are the write paths that most need
protection since they're the ones an abusive caller would hammer.

## Milestone 2: Detailed Design

### 1. Detection Signals — implementation-ready spec

**Signal 1 — LLM classification (Groq).** Send the raw text to a Groq chat
completion with a system prompt instructing the model to return strict JSON:
`{"ai_probability": <int 0-100>, "rationale": "<one sentence>"}`. The prompt tells
the model explicitly to consider semantic coherence, idiosyncrasy, and register, and
to calibrate — i.e., not to default to extreme values unless it has clear evidence.
`llm_score = ai_probability / 100.0`, a float in `[0, 1]`. If the Groq call fails or
returns unparseable JSON, retry once, then fall back to `llm_score = None` and let
the scorer proceed on the stylometric signal alone (flagged as `degraded` in the
audit log — never silently fabricate a score).

**Signal 2 — Stylometric heuristics (pure Python, deterministic).** Compute three
sub-metrics and combine them:

- `variance_score = clamp(1 - (stdev(sentence_lengths_in_words) / 6.0), 0, 1)`
  — 6.0 words is the calibration constant for "typical human sentence-length stdev";
  lower observed variance pushes the score toward 1 (AI-like).
- `ttr_score = clamp(1 - (moving_avg_ttr(text, window=50) / 0.65), 0, 1)`
  — moving-average TTR over 50-word windows avoids the natural TTR-decay-with-length
  problem of whole-document TTR; 0.65 is the calibration constant for "typical human
  window TTR."
- `punct_variety_score = clamp(1 - (distinct_punct_types_used / 6.0), 0, 1)`
  — counts how many of `. , ; : — ! ? "  ( ) …` appear at least once; humans tend to
  reach for a wider punctuation palette than AI output.

`stylometric_score = 0.4*variance_score + 0.35*ttr_score + 0.25*punct_variety_score`,
a float in `[0, 1]`. All three sub-scores and the composite are stored, not just the
composite, so the audit log and the reviewer queue can show *why* the signal fired.

**Combining into a single confidence score:**

```
if llm_score is None:
    combined_score = stylometric_score
    agreement = None
else:
    combined_score = 0.6*llm_score + 0.4*stylometric_score
    agreement = abs(llm_score - stylometric_score) <= 0.35
```

LLM gets more weight (0.6) because it's semantic and, in practice, the stronger
standalone signal; stylometrics acts as a structural check on it. `agreement`
matters as much as the raw average — see below.

### 2. Uncertainty Representation

`combined_score` is **not** "probability this specific text is AI, ground truth" —
it's "how strongly our two signals, pointed at this text, lean toward AI
authorship." A score of 0.6 means: on balance, mild-to-moderate evidence of AI
involvement, not proof. It is explicitly *not* calibrated against a labeled dataset
in this project (no training data), so we treat it as a **relative** confidence
score, not a statistical probability — this is a stated limitation, not a hidden one.

**Calibration approach:** each raw signal is already bounded to `[0, 1]` by
construction (LLM: model-reported percentage; stylometric: `clamp()`'d weighted sum).
The combining step is the only place true calibration happens, and it happens via
the `agreement` check, not just threshold tuning:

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

- `combined_score >= 0.70` **and** signals agree → **likely AI** (high-confidence AI)
- `combined_score <= 0.30` **and** signals agree → **likely human** (high-confidence human)
- everything else — `0.30 < combined_score < 0.70`, **or** the two signals disagree
  by more than 0.35 even if the average lands in a confident-looking zone — →
  **uncertain**

The disagreement override is deliberate: two independent signals pointing opposite
directions is itself evidence of ambiguity, even if they happen to average into a
"confident" band (e.g., `llm=0.95, stylometric=0.45` averages to `0.75` but a 0.5
gap means the system should not claim confidence).

### 3. Transparency Label Design (verbatim text)

These three strings are final for this project and are what ships to the README and
the API's `label_text` field. `{pct}` is `round(combined_score * 100)`.

| Variant | Text |
|---|---|
| **High-confidence AI** | `"This content is likely AI-generated (estimated AI likelihood: {pct}%). Our two independent detection signals agree closely. This is an automated assessment, not a certainty — you can appeal below if you believe it's incorrect."` |
| **High-confidence human** | `"This content is likely human-written (estimated AI likelihood: {pct}%). Our two independent detection signals agree closely. This is an automated assessment, not a certainty — you can appeal below if you believe it's incorrect."` |
| **Uncertain** | `"We could not confidently determine whether this content is AI-generated or human-written (estimated AI likelihood: {pct}%). Our detection signals disagreed or landed in an ambiguous range. This result is inconclusive — you can request a human review below."` |

Design notes: all three variants (a) state the AI-likelihood percentage using the
same definition so users can compare across labels, (b) explicitly name the result
as an "automated assessment," never a fact, and (c) point to the appeal path in the
same sentence, every time — appealing shouldn't feel like something only available
after an accusation.

### 4. Appeals Workflow

- **Who can appeal:** only the `submitter_id` that originally submitted the
  `content_id` (checked against the stored submission record). This is a simple
  ownership check, not full auth, but it stops arbitrary third parties from
  appealing content they don't own.
- **What they provide:** `content_id`, `submitter_id`, and a free-text `reason`
  (required, minimum 20 characters, so "no" or "wrong" alone is rejected with a 400).
- **What happens on receipt:**
  1. Validate `content_id` exists and `submitter_id` matches the original submitter
     → else 403/404.
  2. Reject if an appeal for this `content_id` is already `pending` (one open appeal
     at a time; prevents spam-appealing the same content) → else 409.
  3. Create an appeal record: `{appeal_id (uuid4), content_id, submitter_id, reason,
     status: "pending", submitted_at}`.
  4. Write an audit log entry: `{action: "appeal_submitted", appeal_id, content_id,
     submitter_id, timestamp}`.
  5. Return `{appeal_id, status: "pending", submitted_at}` to the client.
- **What a human reviewer sees in the appeal queue:** a list of `pending` appeals
  sorted oldest-first, each row showing `content_id`, current `label`,
  `combined_score`, both raw signal scores (`llm_score`, `stylometric_score`, plus
  the stylometric sub-metrics), the submitter's `reason`, and `submitted_at`.
  Opening one shows the full original `text`, the LLM signal's `rationale`, and a
  resolve form: `decision` (`uphold` / `overturn_to_human` / `overturn_to_ai` /
  `still_uncertain`) + `notes` (free text, required). Submitting the form calls
  `/appeal/{id}/resolve`, which sets `status: "resolved"`, optionally updates the
  content's stored `label` (the *original* classification record is never deleted or
  edited in place — a new audit entry supersedes it), writes an audit entry
  `{action: "appeal_resolved", appeal_id, decision, reviewer_id, notes, timestamp}`,
  and returns the resolution to the client.

### 5. Anticipated Edge Cases

1. **Very short submissions (e.g., a 15-word tweet).** Sentence-length variance is
   undefined or zero with only one or two sentences, and moving-average TTR needs a
   50-word window to mean anything — on short text these sub-metrics degenerate to
   arbitrary extremes rather than real signal. **Mitigation:** if `word_count < 50`,
   skip the stylometric signal entirely (`stylometric_score = None`) and fall back to
   the LLM signal alone, with the response flagged `low_sample_size: true` so the
   label generator can add a caveat rather than emit a confident verdict off noise.
2. **Formulaic/repetitive creative writing** — a poem, lullaby, or children's book
   that deliberately repeats short lines and simple vocabulary ("The cat sat. The cat
   ran. The cat sat again."). `variance_score` and `ttr_score` will both read as
   strongly AI-like because repetition *is* structural uniformity, even though it's a
   deliberate human literary device here. The system has no signal for "is this
   repetition intentional" — this is a known, accepted blind spot to disclose, not
   silently patch, since fixing it generically would require genre detection well
   beyond this project's scope.
3. **ESL / templated professional writing** (a non-native speaker following
   prescriptive grammar rules, or legal/contract boilerplate) — uniform sentence
   structure and a narrow, "safe" vocabulary from following a template or a rigid
   rule set mimics the stylometric uniformity of AI output, producing a systematic
   false-positive tendency for these writer populations. This is exactly the scenario
   walked through in Milestone 1's false-positive analysis, and it's the main reason
   the uncertain band is wide (0.30–0.70) rather than a thin sliver around 0.5.
4. **Mixed-provenance documents** (a human essay that quotes a long AI-generated
   passage, or vice versa). Both signals score the document as one blob — there's no
   sub-document attribution — so a short AI-authored quote inside an otherwise human
   essay can drag the whole document's score toward "uncertain" or "likely AI," and
   the label has no way to say "80% of this is human, one paragraph isn't."

## Architecture

A single submission moves left-to-right through the rate limiter, both detection
signals, the confidence scorer, and the label generator, with every hop's output
written to the audit log before the client sees a response. Appeals run a separate,
shorter path — validate ownership, persist a `pending` appeal, log it — that a human
reviewer later closes out through a resolve action, which itself writes a closing
audit entry and can revise (never erase) the original label.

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

Arrows carry: raw text (client → signals), per-signal probability + supporting
detail (signals → scorer), combined score + agreement flag (scorer → label
generator), label text + full score breakdown (label generator → audit log →
client), and appeal reason / decision + notes (appeal flow).

## AI Tool Plan

How I'll use an AI coding tool for each remaining implementation milestone: what
spec sections go into the prompt, what I ask it to generate, and how I verify the
output before trusting it.

### M3 — Submission endpoint + first signal

- **Spec sections provided:** "Milestone 2 → 1. Detection Signals" (Signal 1 spec
  only) + the submission-flow diagram under `## Architecture`.
- **What I'll ask for:** a minimal Flask app skeleton (`/submit` route, request
  validation for `content_id`/`submitter_id`/`text`) plus a standalone
  `get_llm_score(text) -> {"llm_score": float, "rationale": str}` function that
  calls Groq per the exact prompt/JSON-shape spec above.
- **How I'll verify:** call `get_llm_score()` directly (outside the Flask route) on
  3-4 hand-picked inputs — a clearly AI-generated paragraph, a clearly human one
  (e.g., an email I actually wrote), and one short edge case — and manually check
  the returned score and rationale make sense *before* wiring it into `/submit`.
  Only after that passes do I hit the actual endpoint with `curl`/`requests`.

### M4 — Second signal + confidence scoring

- **Spec sections provided:** "Milestone 2 → 1. Detection Signals" (Signal 2 +
  combining formula) and "→ 2. Uncertainty Representation" (thresholds, agreement
  override) + the submission-flow diagram.
- **What I'll ask for:** the `get_stylometric_score(text)` function implementing the
  three sub-metrics and weighted composite exactly as specified, plus the
  `score_confidence(llm_score, stylometric_score)` function implementing the
  agreement-override threshold logic.
- **How I'll check:** run both functions side by side on a small hand-built test
  set — 2 clearly-AI samples, 2 clearly-human samples, 1 short sample, 1 repetitive
  poem — and confirm (a) scores move in the expected direction between the AI and
  human samples, (b) the poem case actually reproduces the anticipated stylometric
  false-positive from edge case #2, and (c) an artificially disagreeing pair of
  scores (e.g. `llm=0.9, stylometric=0.1`) correctly lands in `"uncertain"` rather
  than averaging into a confident zone.

### M5 — Production layer (labels + appeals + safety)

- **Spec sections provided:** "Milestone 2 → 3. Transparency Label Design" (verbatim
  text table) and "→ 4. Appeals Workflow" + the appeal-flow diagram.
- **What I'll ask for:** the label-generation function that maps `label_zone` +
  `pct` to the exact verbatim strings (no paraphrasing — copy-paste the table), the
  `/appeal` and `/appeal/{id}/resolve` endpoints per the workflow spec, rate-limiter
  wiring (Flask-Limiter) on `/submit` and `/appeal`, and the audit-log writer.
- **How I'll verify:** (a) force each of the three `label_zone` values through the
  label function and diff the output against the verbatim table character-for-
  character; (b) submit content, then appeal it, and confirm the appeal starts
  `pending`, shows up in the queue endpoint, and moves to `resolved` with the label
  updated after calling the resolve endpoint; (c) hammer `/submit` past its rate
  limit and confirm a 429, not a 500 or a silent pass-through; (d) tail the audit
  log file after a submit + appeal + resolve cycle and confirm every step wrote a
  distinct, timestamped entry.
