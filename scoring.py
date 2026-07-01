LLM_WEIGHT = 0.6
STYLOMETRIC_WEIGHT = 0.4
AGREEMENT_MAX_GAP = 0.35
LIKELY_AI_THRESHOLD = 0.70
LIKELY_HUMAN_THRESHOLD = 0.30


def score_confidence(llm_score, stylometric_score):
    """Combines Signal 1 and Signal 2 per planning.md Milestone 2 section 2.

    Returns {"combined_score": float, "agreement": bool or None,
    "label_zone": "likely_ai" | "likely_human" | "uncertain"}.
    """
    if llm_score is None and stylometric_score is None:
        return {"combined_score": None, "agreement": None, "label_zone": "unknown"}

    if stylometric_score is None:
        combined_score = llm_score
        agreement = None
    elif llm_score is None:
        combined_score = stylometric_score
        agreement = None
    else:
        combined_score = LLM_WEIGHT * llm_score + STYLOMETRIC_WEIGHT * stylometric_score
        agreement = abs(llm_score - stylometric_score) <= AGREEMENT_MAX_GAP

    if agreement is False:
        label_zone = "uncertain"
    elif combined_score >= LIKELY_AI_THRESHOLD:
        label_zone = "likely_ai"
    elif combined_score <= LIKELY_HUMAN_THRESHOLD:
        label_zone = "likely_human"
    else:
        label_zone = "uncertain"

    return {"combined_score": combined_score, "agreement": agreement, "label_zone": label_zone}
