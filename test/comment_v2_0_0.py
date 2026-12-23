"""How v2.0.0 reads and writes the hidden lines of the comment, word for word from its own script:

    git show v2.0.0:scripts/tallylock_action.py

Pull requests can have both versions answer in turn, for example while one of them brings the update. So each has to
read what the other wrote (both_versions in tc_comment.py). Never mend anything here.
"""
import os
import re

STATE_RE = re.compile(r"<!-- tallylock-action answers: dropped=([0-9]{1,9})\.([0-9]{1,9}) edited=([01])(.*) -->")
ANSWER_RE = re.compile(r"([0-9]{1,20})\.([0-9]{1,4}) ([0-9a-f]{40}|[0-9a-f]{64}) (pass|blocked|error) ([a-z-]{1,24})")
ANSWERS_KEPT = 100


def env(key, default=""):
    return os.environ.get(key, default)


def marker(name):
    return f"<!-- tallylock-action comment: {name} -->"


def read_answers(body):
    """The hidden second line of our own comment: how many answers were dropped and how many of those had blocked,
    whether somebody else ever edited the comment, and the answers, oldest first. A line that cannot be read counts as
    edited."""
    second = (body or "").replace("\r", "").split("\n")[1:2]
    match = STATE_RE.fullmatch(second[0]) if second else None
    if not match:
        return {"dropped": (0, 0), "edited": body is not None, "answers": []}
    found = [ANSWER_RE.fullmatch(item) for item in match.group(4).split("; ")[1:]]
    return {"dropped": (int(match.group(1)), int(match.group(2))), "edited": match.group(3) == "1" or None in found,
            "answers": [(int(item.group(1)), int(item.group(2)), *item.group(3, 4, 5)) for item in found if item]}


def earlier_checks(body, commit):
    """[[run, attempt, verdict], ...]: the earlier checks of this commit, as tallylock gate takes them, at most 100.
    An attempt of this run that left nothing in our comment is one without an answer too."""
    run, attempt = int(env("GITHUB_RUN_ID")), int(env("GITHUB_RUN_ATTEMPT"))
    found = {item[:2]: "no_answer" if item[3] == "error" else item[3] for item in read_answers(body)["answers"]
             if item[2] == commit and item[:2] != (run, attempt)}
    for number in range(max(1, attempt - ANSWERS_KEPT + len(found)), attempt):
        found.setdefault((run, number), "no_answer")
    return [[*key, verdict] for key, verdict in sorted(found.items())]


def compose(name, text, answer, body, edited, by_gate):
    """The whole comment. body is our comment as it stands, or None. by_gate says that the text is the gate's own and
    lists the earlier checks of this commit already."""
    state = read_answers(body)
    dropped, edited = state["dropped"], edited or state["edited"]
    answers = [item for item in state["answers"] if item[:2] != answer[:2]]
    while len(answers) >= ANSWERS_KEPT:
        gone = next((item for item in answers if item[3] == "pass"), answers[0])
        answers.remove(gone)
        dropped = (dropped[0] + 1, dropped[1] + (gone[3] == "blocked"))
    listed = "".join(f"; {run}.{attempt} {commit} {verdict} {word}"
                     for run, attempt, commit, verdict, word in [*answers, answer])
    head = (f"{marker(name)}\n<!-- tallylock-action answers: dropped={dropped[0]}.{dropped[1]} edited={int(edited)}"
            f"{listed} -->\n")
    before = [item for item in answers if item[2] != answer[2]]
    return head + text + other_answers([] if by_gate else earlier_checks(head, answer[2]), before, dropped, edited)


def counted(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def other_answers(same, before, dropped, edited):
    """What tallylock gate cannot know: the earlier commits of the pull request, so that a new commit hides no red
    answer. same is the earlier checks of this commit, when the gate did not write the text."""
    parts = []
    if same:
        verdicts = [verdict for _, _, verdict in same]
        parts.append(f"Earlier checks of this commit: {len(same)}, {verdicts.count('blocked')} blocked, "
                     f"{verdicts.count('no_answer')} without an answer.")
    if before:
        parts.append(f"Earlier commits of this pull request: {counted(len(before), 'answer')} for "
                     f"{counted(len({item[2] for item in before}), 'commit')}, {blocked(before)} blocked.")
    if dropped[0]:
        parts.append(f"Older answers on this pull request that are no longer kept: {dropped[0]}, {dropped[1]} "
                     "blocked.")
    if edited:
        parts.append("Somebody else edited this comment, so earlier answers may be missing or changed.")
    return "".join(f"\n{part}\n" for part in parts)


def blocked(answers):
    return sum(item[3] == "blocked" for item in answers)
