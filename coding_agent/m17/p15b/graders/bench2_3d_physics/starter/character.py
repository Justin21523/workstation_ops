"""Right-handed Y-up 3D character kinematics (starter with inverted jump velocity sign!)."""
from dataclasses import dataclass
from vec3 import Vec3
from aabb import AABB


@dataclass
class CharacterBody3D:
    pos: Vec3 = Vec3(0.0, 0.0, 0.0)
    vel: Vec3 = Vec3(0.0, 0.0, 0.0)
    half_extents: Vec3 = Vec3(0.4, 0.9, 0.4)
    gravity: float = 20.0
    jump_speed: float = 8.0
    on_ground: bool = True

    def bounds(self) -> AABB:
        # Origin at feet (pos.y is floor height)
        return AABB(
            Vec3(self.pos.x - self.half_extents.x, self.pos.y, self.pos.z - self.half_extents.z),
            Vec3(self.pos.x + self.half_extents.x, self.pos.y + 2.0 * self.half_extents.y, self.pos.z + self.half_extents.z),
        )

    def jump(self) -> bool:
        if not self.on_ground:
            return False
        # BUG: Inverted Y-up sign (typical local-model 3D sign bug)!
        self.vel = Vec3(self.vel.x, -self.jump_speed, self.vel.z)
        self.on_ground = False
        return True

    def step(self, wish_xz: Vec3, move_speed: float, dt: float, obstacles: list[AABB] | None = None, floor_y: float = 0.0) -> None:
        # BUG: Wrong gravity sign (+gravity instead of -gravity) and ignores obstacles!
        vy = self.vel.y + self.gravity * dt
        self.vel = Vec3(wish_xz.x * move_speed, vy, wish_xz.z * move_speed)
        self.pos = Vec3(self.pos.x + self.vel.x * dt, self.pos.y + self.vel.y * dt, self.pos.z + self.vel.z * dt)
        if self.pos.y <= floor_y:
            self.pos = Vec3(self.pos.x, floor_y, self.pos.z)
            self.vel = Vec3(self.vel.x, 0.0, self.vel.z)
            self.on_ground = True
