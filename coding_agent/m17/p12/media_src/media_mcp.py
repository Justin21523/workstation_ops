#!/mnt/c/ai_tools/mcp-gateway/venv/bin/python
"""media-mcp (M17 P1-3): stdio MCP server exposing one tool, media_prepare.  Started by the client (opencode web) with the project as cwd.
Reads/writes only inside the project dir (media_prepare.inside() check); output under <project>/.media/ (self-ignoring)."""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import media_prepare as MP  # noqa: E402
from fastmcp import FastMCP  # noqa: E402
from fastmcp.utilities.types import Image  # noqa: E402

mcp = FastMCP("media")
INLINE_IMAGES = int(os.environ.get("MEDIA_INLINE_IMAGES", "4"))


@mcp.tool
def media_prepare(path: str, ocr: str = "auto", max_frames: int = 12, pdf_pages: int = 10) -> list:
    """Prepare an uploaded image, video, audio file or PDF that lives inside the current project (for example .media/inbox/<file>).
    image: thumbnail + EXIF summary (+ OCR text if the engine cannot see images).  video: up to 12 scene-change keyframes + speech transcript.
    audio: speech transcript.  pdf: text of every page + page images of the first 10 pages.
    Results are written to <project>/.media/<name>_<sha8>/ with manifest.json; the reply holds a compact manifest and, when the engine can see
    images, a few inline pictures.  Full text/frames stay on disk at the paths shown.  path: absolute or relative to the project dir."""
    project = os.environ.get("MEDIA_PROJECT_DIR") or os.getcwd()
    try:
        man = MP.prepare(path, project, ocr, max_frames, pdf_pages)
    except (MP.MediaError, Exception) as ex:
        return [f"media_prepare failed: {type(ex).__name__}: {ex}"]
    out = [json.dumps(MP.brief(man), ensure_ascii=False, indent=1)]
    if man["engine_vision"]["can_see_images"]:
        pics = [o["path"] for o in man["outputs"] if o["type"] in ("image", "page_image", "keyframe")]
        if len(pics) > INLINE_IMAGES:   # spread evenly
            idx = sorted({round(i * (len(pics) - 1) / (INLINE_IMAGES - 1)) for i in range(INLINE_IMAGES)}) if INLINE_IMAGES > 1 else [0]
            pics = [pics[i] for i in idx]
        out += [Image(path=p) for p in pics[:INLINE_IMAGES]]
        out[0] += f"\n(inline pictures attached: {len(pics[:INLINE_IMAGES])}; the other files are at the paths above — open them with the read tool if needed)"
    return out


if __name__ == "__main__":
    mcp.run()
