import pathlib, re
R = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b/overlay/src/h3_studio")


def sub(path, old, new, count=1):
    p = R / path
    s = p.read_text()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    p.write_text(s.replace(old, new))


(R / "planning/h3_prompt_v3/budget.py").write_text('''"""Who owns the dialogue time budget for the request being built.

Default False: the legacy fixed-template budget applies unchanged. For Episodes switched to r5-v3.1 the compiler sizes
the Clip from the words (or reports split_required), so the legacy block must not run first.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

COMPILER_OWNS_TIMING: ContextVar[bool] = ContextVar("h3_v31_owns_timing", default=False)


@contextmanager
def compiler_owns_timing(active: bool) -> Iterator[None]:
    token = COMPILER_OWNS_TIMING.set(active)
    try:
        yield
    finally:
        COMPILER_OWNS_TIMING.reset(token)
''')
sub("planning/quality_gate.py", '        if timing_budget.status == "BLOCK":\n            density_errors.extend(timing_budget.codes)\n',
    '        if timing_budget.status == "BLOCK" and not COMPILER_OWNS_TIMING.get():\n            density_errors.extend(timing_budget.codes)\n')
sub("planning/candidate_adapter.py", "        and not frozen_continuation_segment\n    ):\n        operating_point",
    "        and not frozen_continuation_segment\n        and not COMPILER_OWNS_TIMING.get()\n    ):\n        operating_point")
for path in ("planning/quality_gate.py", "planning/candidate_adapter.py"):
    sub(path, "from h3_studio.production.speech_contract import (\n",
        "from h3_studio.planning.h3_prompt_v3.budget import COMPILER_OWNS_TIMING\nfrom h3_studio.production.speech_contract import (\n")

# apply.py helper: does this clip use r5-v3.1?
p = R / "planning/h3_prompt_v3/apply.py"
s = p.read_text().replace('''def maybe_apply_v31(session: Session, request: Any) -> Any:''', '''def uses_v31(session: Session, clip_id: uuid.UUID) -> bool:
    clip = session.get(Clip, clip_id)
    if clip is None:
        return False
    return _active_revision(session, clip.id) is not None or episode_compiler(session, clip.episode_id) == "v3"


def maybe_apply_v31(session: Session, request: Any) -> Any:''')
p.write_text(s)

# wrap every build call site
for path in ("api/routes/planning.py", "api/routes/overrides.py", "api/routes/review_actions.py"):
    p = R / path
    lines = p.read_text().split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)(\w+) = await build_candidate_generation_request\($", lines[i])
        if not m:
            i += 1
            continue
        indent = m.group(1)
        j = i + 1
        while lines[j] != indent + ")":
            j += 1
        block = ["    " + l if l.strip() else l for l in lines[i:j + 1]]
        # the keyword argument names clip_id; reuse the same expression for the scope
        expr = next(l.strip()[len("clip_id="):].rstrip(",") for l in lines[i:j] if l.strip().startswith("clip_id="))
        lines[i:j + 1] = [f"{indent}with compiler_owns_timing(uses_v31(session, {expr})):"] + block
        i = j + 2
    text = "\n".join(lines)
    text = text.replace("from h3_studio.planning.h3_prompt_v3.apply import maybe_apply_v31\n",
                        "from h3_studio.planning.h3_prompt_v3.apply import maybe_apply_v31, uses_v31\n"
                        "from h3_studio.planning.h3_prompt_v3.budget import compiler_owns_timing\n")
    p.write_text(text)
    print(path, text.count("with compiler_owns_timing("))
