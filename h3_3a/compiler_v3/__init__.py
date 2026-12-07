"""compiler_v3: pure-function H3 Ref2VA prompt compiler (prototype, lives outside H3).

compile_clip(spec, roster, mode, planned_frames) -> dict(prompt, frames, ...). No I/O, no H3 import.
"""
from .compiler import COMPILER_VERSION, Character, compile_clip, legal_frames, spoken_seconds

__all__ = ["COMPILER_VERSION", "Character", "compile_clip", "legal_frames", "spoken_seconds"]
