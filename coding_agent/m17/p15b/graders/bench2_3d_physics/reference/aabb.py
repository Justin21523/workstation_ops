"""3D Axis-Aligned Bounding Box collision & shortest-axis MTV push-out."""
from dataclasses import dataclass
from vec3 import Vec3


@dataclass(frozen=True)
class AABB:
    min_pt: Vec3
    max_pt: Vec3

    def intersects(self, other: "AABB") -> bool:
        return (
            self.min_pt.x < other.max_pt.x and self.max_pt.x > other.min_pt.x
            and self.min_pt.y < other.max_pt.y and self.max_pt.y > other.min_pt.y
            and self.min_pt.z < other.max_pt.z and self.max_pt.z > other.min_pt.z
        )

    def minimum_translation_vector(self, obstacle: "AABB") -> Vec3:
        """Return smallest displacement vector to push `self` out of `obstacle`."""
        if not self.intersects(obstacle):
            return Vec3(0.0, 0.0, 0.0)
        ox = min(self.max_pt.x, obstacle.max_pt.x) - max(self.min_pt.x, obstacle.min_pt.x)
        oy = min(self.max_pt.y, obstacle.max_pt.y) - max(self.min_pt.y, obstacle.min_pt.y)
        oz = min(self.max_pt.z, obstacle.max_pt.z) - max(self.min_pt.z, obstacle.min_pt.z)

        scx = 0.5 * (self.min_pt.x + self.max_pt.x)
        ocx = 0.5 * (obstacle.min_pt.x + obstacle.max_pt.x)
        scy = 0.5 * (self.min_pt.y + self.max_pt.y)
        ocy = 0.5 * (obstacle.min_pt.y + obstacle.max_pt.y)
        scz = 0.5 * (self.min_pt.z + self.max_pt.z)
        ocz = 0.5 * (obstacle.min_pt.z + obstacle.max_pt.z)

        if ox <= oy and ox <= oz:
            return Vec3(-ox if scx < ocx else ox, 0.0, 0.0)
        if oy <= oz:
            return Vec3(0.0, -oy if scy < ocy else oy, 0.0)
        return Vec3(0.0, 0.0, -oz if scz < ocz else oz)
