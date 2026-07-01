_content_store = {}


def save_submission(content_id, record):
    _content_store[content_id] = dict(record)


def get_submission(content_id):
    return _content_store.get(content_id)


def mark_under_review(content_id):
    record = _content_store.get(content_id)
    if record is not None:
        record["status"] = "under_review"
