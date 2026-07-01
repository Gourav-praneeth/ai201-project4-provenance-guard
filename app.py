import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()

from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from audit_log import get_log, log_entry
from labels import generate_label
from scoring import score_confidence
from signals import get_llm_score
from store import get_submission, mark_under_review, save_submission
from stylometrics import get_stylometric_score

app = Flask(__name__)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute;100 per day")
def submit():
    data = request.get_json(silent=True) or {}
    text = data.get("text")
    creator_id = data.get("creator_id")

    if not text or not creator_id:
        return jsonify({"error": "text and creator_id are required"}), 400

    content_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()

    signal_1 = get_llm_score(text)
    signal_2 = get_stylometric_score(text)
    llm_score = signal_1["llm_score"]
    stylometric_score = signal_2["stylometric_score"]

    result = score_confidence(llm_score, stylometric_score)
    combined_score = result["combined_score"]
    attribution = result["label_zone"]
    agreement = result["agreement"]

    label = generate_label(attribution, combined_score)

    entry = {
        "content_id": content_id,
        "creator_id": creator_id,
        "timestamp": timestamp,
        "attribution": attribution,
        "confidence": combined_score,
        "llm_score": llm_score,
        "stylometric_score": stylometric_score,
        "agreement": agreement,
        "status": "classified",
    }
    log_entry(entry)
    save_submission(content_id, entry)

    return jsonify(
        {
            "content_id": content_id,
            "attribution": attribution,
            "confidence": combined_score,
            "label": label,
            "signals": {"llm": signal_1, "stylometric": signal_2},
            "agreement": agreement,
            "timestamp": timestamp,
        }
    )


@app.route("/appeal", methods=["POST"])
@limiter.limit("5 per minute;20 per day")
def appeal():
    data = request.get_json(silent=True) or {}
    content_id = data.get("content_id")
    creator_reasoning = data.get("creator_reasoning")

    if not content_id or not creator_reasoning:
        return jsonify({"error": "content_id and creator_reasoning are required"}), 400

    original = get_submission(content_id)
    if original is None:
        return jsonify({"error": f"no submission found for content_id {content_id}"}), 404

    mark_under_review(content_id)

    appeal_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()

    entry = {
        "content_id": content_id,
        "appeal_id": appeal_id,
        "creator_id": original.get("creator_id"),
        "timestamp": timestamp,
        "attribution": original.get("attribution"),
        "confidence": original.get("confidence"),
        "llm_score": original.get("llm_score"),
        "stylometric_score": original.get("stylometric_score"),
        "agreement": original.get("agreement"),
        "status": "under_review",
        "appeal_reasoning": creator_reasoning,
    }
    log_entry(entry)

    return jsonify(
        {
            "content_id": content_id,
            "appeal_id": appeal_id,
            "status": "under_review",
            "timestamp": timestamp,
        }
    )


@app.route("/log", methods=["GET"])
def log():
    entries = get_log()
    for entry in entries:
        submission = get_submission(entry.get("content_id"))
        entry["appeal_filed"] = bool(submission and submission.get("status") == "under_review")
    return jsonify({"entries": entries})


if __name__ == "__main__":
    # Port 5000 collides with macOS AirPlay Receiver; use 5001 instead.
    app.run(debug=True, port=5001)
