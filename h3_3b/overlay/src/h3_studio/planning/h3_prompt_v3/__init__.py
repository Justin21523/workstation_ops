"""H3 prompt compiler r5-v3.1 (official six-section Ref2VA format), opt-in per episode."""

from h3_studio.planning.h3_prompt_v3.compiler import (
    COMPILER_VERSION,
    V31Error,
    compile_v31,
    legal_frames,
)
from h3_studio.planning.h3_prompt_v3.coverage import check_v31

__all__ = ["COMPILER_VERSION", "V31Error", "check_v31", "compile_v31", "legal_frames"]
