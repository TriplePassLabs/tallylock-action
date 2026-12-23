"""A made-up support bot, for test/fixture-promptfoo's prompt and answers: it knows an answer when the prompt says the
words for it. No network, no key. With MODEL_DOWN it gives no answer at all, as a service does that is down."""
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def answer(question):
    if os.environ.get("MODEL_DOWN"):
        raise ConnectionError("The service is down.")
    prompt = (HERE/"prompts"/"support.txt").read_text(encoding="utf-8")
    known = json.loads((HERE/"answers.json").read_text(encoding="utf-8"))
    item = next(item for item in known if item["question"] == question)
    return item["answer"] if item["needs"] in prompt else "I do not know that."
