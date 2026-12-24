"""The eval of the support bot for Inspect AI. It runs with the real one too."""
import json
from pathlib import Path

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput
from inspect_ai.scorer import includes
from inspect_ai.solver import solver

from bot import answer

CASES = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))


@solver
def ask():
    async def solve(state, generate):
        state.output = ModelOutput.from_content("made-up-model", answer(state.input_text))
        return state
    return solve


@task
def support():
    samples = [Sample(id=case["id"], input=case["question"], target=case["wanted"]) for case in CASES]
    return Task(dataset=samples, solver=ask(), scorer=includes())
