LABEL_TEMPLATES = {
    "likely_ai": (
        "This content is likely AI-generated (estimated AI likelihood: {pct}%). "
        "Our two independent detection signals agree closely. This is an "
        "automated assessment, not a certainty — you can appeal below if you "
        "believe it's incorrect."
    ),
    "likely_human": (
        "This content is likely human-written (estimated AI likelihood: {pct}%). "
        "Our two independent detection signals agree closely. This is an "
        "automated assessment, not a certainty — you can appeal below if you "
        "believe it's incorrect."
    ),
    "uncertain": (
        "We could not confidently determine whether this content is "
        "AI-generated or human-written (estimated AI likelihood: {pct}%). Our "
        "detection signals disagreed or landed in an ambiguous range. This "
        "result is inconclusive — you can request a human review below."
    ),
}

# label_zone "unknown" (both signals failed) has no confidence score to report;
# reuse the uncertain wording without a percentage rather than invent a fourth
# verbatim variant.
UNKNOWN_LABEL = (
    "We were unable to assess this content — our detection signals did not "
    "return a result. You can request a human review below."
)


def generate_label(label_zone, combined_score):
    """Maps a label_zone + combined_score to the exact verbatim transparency
    label text from planning.md (Milestone 2, section 3). Text must be copied
    character-for-character from that spec, never paraphrased.
    """
    if label_zone not in LABEL_TEMPLATES or combined_score is None:
        return UNKNOWN_LABEL
    pct = round(combined_score * 100)
    return LABEL_TEMPLATES[label_zone].format(pct=pct)
