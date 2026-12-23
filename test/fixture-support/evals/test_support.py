"""The eval of the support bot for DeepEval. It runs with the real one too."""
import json
import os
import sys
from pathlib import Path

import pytest
from deepeval import assert_test
from deepeval.metrics import BaseMetric
from deepeval.test_case import LLMTestCase

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from bot import answer  # noqa: E402

CASES = json.loads((HERE/"cases.json").read_text(encoding="utf-8"))


class Contains(BaseMetric):
    """1 when the answer holds the words that the case wants, else 0. With JUDGE_DOWN there is no score, as for a
    metric whose model did not answer."""

    def __init__(self):
        self.threshold = 1
        self.async_mode = False

    def measure(self, test_case, *args, **kwargs):
        if os.environ.get("JUDGE_DOWN"):
            raise ConnectionError("The judge is down.")
        self.score = float(test_case.expected_output in test_case.actual_output)
        self.success = self.score >= self.threshold
        return self.score

    async def a_measure(self, test_case, *args, **kwargs):
        return self.measure(test_case)

    def is_successful(self):
        return self.success

    @property
    def __name__(self):
        return "Contains"


@pytest.mark.parametrize("case", CASES)
def test_answer(case):
    question = case["question"]
    assert_test(LLMTestCase(name=case["id"], input=question, actual_output=answer(question),
                            expected_output=case["wanted"]), [Contains()])
