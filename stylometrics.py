import re
import statistics

MIN_WORD_COUNT = 20
SENTENCE_STDEV_CALIBRATION = 8.0
TTR_WINDOW = 50
TTR_CALIBRATION = 0.90
PUNCT_TYPES = list(".,;:—-!?\"'()…")
PUNCT_VARIETY_CALIBRATION = 6.0

_WORD_RE = re.compile(r"[A-Za-z']+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _words(text):
    return [w.lower() for w in _WORD_RE.findall(text)]


def _sentences(text):
    return [s for s in _SENTENCE_SPLIT_RE.split(text.strip()) if s.strip()]


def _sentence_length_variance_score(text):
    lengths = [len(_words(s)) for s in _sentences(text)]
    lengths = [n for n in lengths if n > 0]
    if len(lengths) < 2:
        return None, None
    stdev = statistics.stdev(lengths)
    score = _clamp(1 - (stdev / SENTENCE_STDEV_CALIBRATION))
    return score, stdev


def _moving_avg_ttr(words, window=TTR_WINDOW):
    if len(words) <= window:
        unique = len(set(words))
        return unique / len(words) if words else 0.0
    ratios = []
    for start in range(0, len(words) - window + 1, window):
        chunk = words[start:start + window]
        ratios.append(len(set(chunk)) / len(chunk))
    return statistics.mean(ratios)


def _ttr_score(text):
    words = _words(text)
    if not words:
        return None, None
    ttr = _moving_avg_ttr(words)
    score = _clamp(1 - (ttr / TTR_CALIBRATION))
    return score, ttr


def _punct_variety_score(text):
    distinct = len({ch for ch in text if ch in PUNCT_TYPES})
    score = _clamp(1 - (distinct / PUNCT_VARIETY_CALIBRATION))
    return score, distinct


def get_stylometric_score(text):
    """Signal 2 (stylometric heuristics). Returns a dict with
    "stylometric_score" (float in [0,1], or None if the text is too short to
    measure meaningfully) plus the individual sub-metrics for audit/debugging.
    Per planning.md edge case #1, texts under MIN_WORD_COUNT words skip this
    signal entirely rather than let degenerate stats drive a verdict.
    """
    word_count = len(_words(text))
    if word_count < MIN_WORD_COUNT:
        return {
            "stylometric_score": None,
            "word_count": word_count,
            "low_sample_size": True,
        }

    variance_score, sentence_stdev = _sentence_length_variance_score(text)
    ttr_score, moving_avg_ttr = _ttr_score(text)
    punct_variety_score, distinct_punct_types = _punct_variety_score(text)

    if variance_score is None:
        # Fewer than 2 sentences even though word_count passed the guard;
        # fall back to the other two sub-metrics only.
        stylometric_score = _clamp(0.6 * ttr_score + 0.4 * punct_variety_score)
    else:
        stylometric_score = _clamp(
            0.4 * variance_score + 0.35 * ttr_score + 0.25 * punct_variety_score
        )

    return {
        "stylometric_score": stylometric_score,
        "word_count": word_count,
        "low_sample_size": False,
        "variance_score": variance_score,
        "sentence_length_stdev": sentence_stdev,
        "ttr_score": ttr_score,
        "moving_avg_ttr": moving_avg_ttr,
        "punct_variety_score": punct_variety_score,
        "distinct_punct_types": distinct_punct_types,
    }
