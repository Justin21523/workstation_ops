"""Right-handed Y-up 3D character kinematics with semi-implicit Euler jump & AABB push-out."""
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
        return AABB(
            Vec3(self.pos.x - self.half_extents.x, self.pos.y, self.pos.z - self.half_extents.z),
            Vec3(self.pos.x + self.half_extents.x, self.pos.y + 2.0 * self.half_extents.y, self.pos.z + self.half_extents.z),
        )

    def jump(self) -> bool:
        if not self.on_ground:
            return False
        self.vel = Vec3(self.vel.x, self.jump_speed, self.vel.z)
        self.on_ground = False
        return True

    def step(self, wish_xz: Vec3, move_speed: float, dt: float, obstacles: list[AABB] | None = None, floor_y: float = 0.0) -> None:
        h = Vec3(wish_xz.x, 0.0, wish_xz.z)
        if h.length() > 1.0:
            h = h.normalized()
        vy = self.vel.y - self.gravity * dt
        self.vel = Vec3(h.x * move_speed, vy, h.z * move_speed)
        self.pos = Vec3(self.pos.x + self.vel.x * dt, self.pos.y + self.vel.y * dt, self.pos.z + self.vel.z * dt)
        self.on_ground = False

        if self.pos.y <= floor_y:
            self.pos = Vec3(self.pos.x, floor_y, self.pos.z)
            if self.vel.y < 0.0:
                self.vel = Vec3(self.vel.x, 0.0, self.vel.z)
            self.on_ground = True

        for obs in obstacles or ():
            mtv = self.bounds().minimum_translation_vector(obs)
            if mtv.x == 0.0 and mtv.y == 0.0 and mtv.z == 0.0:
                continue
            self.pos = self.pos + mtv
            if mtv.y > 0.0:
                if self.vel.y < 0.0:
                    self.vel = Vec3(self.vel.x, 0.0, self.vel.z)
                self.on_ground = True
            elif mtv.y < 0.0 and self.vel.y > 0.0:
                self.vel = Vec3(self.vel.x, 0.0, self.vel.z)
            if mtv.x != 0.0:
                self.vel = Vec3(0.0, self.vel.y, self.vel.z)
            if mtv.z != 0.0:
                self.vel = Vec3(self.vel.x, self.vel.y, 0.0)
