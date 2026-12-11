"""coordmap (M17 D2): THE one place that converts between image pixels, physical pixels and global logical coordinates.  stdlib only.

One formula, in CONTINUOUS coordinates (the space Qt/Wayland pointers live in: pixel k covers [k, k+1), its centre is k + 0.5, and an
injected integer point k is the top-left corner of cell k):
    logical = origin + pixel * logical_extent / image_extent          (per axis; pixel is continuous, e.g. array index + 0.5 for a centroid)
    pixel   = (logical - origin) * image_extent / logical_extent      (exact inverse)
(kwin-mcp's documented index-space formula (px+0.5)*W/Wi-0.5 is the same thing shifted by 0.5: index = continuous - 0.5.)
Clicks are integers: to_int_click rounds half DOWN, so an image at logical size maps pixel p (continuous p) to p, and a measured centroid is
always within 0.5 logical px of the click point.
physical<->logical on an output is the same formula with extent ratio = scale:
    physical = (logical - output.logical_origin) * scale  (+ output.physical_origin)   [multi-monitor: each output has its own origin/scale]
Nothing else in the system may do its own scale arithmetic; call these functions.
usage as a library: from coordmap import Space, image_to_logical, parse_space_line, Output, logical_to_physical, physical_to_logical"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Space:
    """The logical rectangle an image shows and the image's pixel size (image may be downscaled/upscaled/physical-size)."""
    origin_x: float
    origin_y: float
    width: float          # logical extent
    height: float
    img_w: int
    img_h: int


@dataclass(frozen=True)
class Output:
    """One monitor: logical rectangle (global logical coordinates) and scale; physical size = logical * scale."""
    name: str
    x: float
    y: float
    w: float
    h: float
    scale: float

    def contains(self, lx, ly):
        return self.x <= lx < self.x + self.w and self.y <= ly < self.y + self.h


def image_to_logical(px, py, sp: Space):
    return (sp.origin_x + px * sp.width / sp.img_w, sp.origin_y + py * sp.height / sp.img_h)


def logical_to_image(lx, ly, sp: Space):
    return ((lx - sp.origin_x) * sp.img_w / sp.width, (ly - sp.origin_y) * sp.img_h / sp.height)


def to_int_click(lx, ly):
    """kwin-mcp mouse tools take integer logical pixels: nearest integer (half rounds down), so the error is at most 0.5 per axis."""
    import math
    return math.floor(lx + 0.5 - 1e-9), math.floor(ly + 0.5 - 1e-9)


def output_at(outputs, lx, ly):
    for o in outputs:
        if o.contains(lx, ly): return o
    return None


def logical_to_physical(lx, ly, outputs):
    """-> (output, phys_x, phys_y) with physical pixels inside that output (origin = output's top-left)."""
    o = output_at(outputs, lx, ly)
    if o is None: raise ValueError(f"logical point ({lx},{ly}) is outside every output")
    return o, (lx - o.x) * o.scale, (ly - o.y) * o.scale


def physical_to_logical(output: Output, phys_x, phys_y):
    return output.x + phys_x / output.scale, output.y + phys_y / output.scale


_SPACE_RE = re.compile(r"origin \((-?[\d.]+), (-?[\d.]+)\); size ([\d.]+)x([\d.]+)")
_IMG_RE = re.compile(r"image (\d+)x(\d+) downscaled")


def parse_space_line(text, img_w, img_h):
    """Parse kwin-mcp's 'Coordinate space: logical; origin (ox, oy); size WxH; ... [image IWxIH downscaled]' line -> Space, or None."""
    m = _SPACE_RE.search(text or "")
    if not m: return None
    ox, oy, w, h = (float(v) for v in m.groups())
    return Space(ox, oy, w, h, img_w, img_h)
