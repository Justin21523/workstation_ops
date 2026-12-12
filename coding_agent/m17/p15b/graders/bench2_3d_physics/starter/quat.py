"""Quaternion math (starter with SLERP long-path bug, missing normalize, & conjugate error)."""
import math
from dataclasses import dataclass
from vec3 import Vec3


@dataclass(frozen=True)
class Quat:
    x: float
    y: float
    z: float
    w: float

    @classmethod
    def identity(cls) -> "Quat":
        return cls(0.0, 0.0, 0.0, 1.0)

    @classmethod
    def from_axis_angle(cls, axis: Vec3, radians: float) -> "Quat":
        ax = axis.normalized()
        half = 0.5 * radians
        s = math.sin(half)
        return cls(ax.x * s, ax.y * s, ax.z * s, math.cos(half))

    @classmethod
    def from_euler_yxz(cls, yaw: float, pitch: float, roll: float) -> "Quat":
        """Godot-style YXZ intrinsic Euler angles (yaw=Y, pitch=X, roll=Z)."""
        # BUG 1: Wrong composition order (applies Z*X*Y instead of Y*X*Z)!
        qy = cls.from_axis_angle(Vec3(0.0, 1.0, 0.0), yaw)
        qx = cls.from_axis_angle(Vec3(1.0, 0.0, 0.0), pitch)
        qz = cls.from_axis_angle(Vec3(0.0, 0.0, 1.0), roll)
        return qz * qx * qy

    def __mul__(self, o: "Quat") -> "Quat":
        return Quat(
            self.w * o.x + self.x * o.w + self.y * o.z - self.z * o.y,
            self.w * o.y - self.x * o.z + self.y * o.w + self.z * o.x,
            self.w * o.z + self.x * o.y - self.y * o.x + self.z * o.w,
            self.w * o.w - self.x * o.x - self.y * o.y - self.z * o.z,
        )

    def normalized(self) -> "Quat":
        n = math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z + self.w * self.w)
        if n < 1e-12:
            return Quat.identity()
        return Quat(self.x / n, self.y / n, self.z / n, self.w / n)

    def conjugate(self) -> "Quat":
        return Quat(-self.x, -self.y, -self.z, self.w)

    def rotate_vec(self, v: Vec3) -> Vec3:
        # BUG 2: Uses o * qv instead of normalized q * qv * q.conjugate() (rotates opposite direction if inverted)!
        qv = Quat(v.x, v.y, v.z, 0.0)
        res = self.conjugate() * qv * self
        return Vec3(res.x, res.y, res.z)

    def to_mat3(self) -> tuple[tuple[float, float, float], ...]:
        q = self.normalized()
        xx, yy, zz = q.x * q.x, q.y * q.y, q.z * q.z
        xy, xz, yz = q.x * q.y, q.x * q.z, q.y * q.z
        wx, wy, wz = q.w * q.x, q.w * q.y, q.w * q.z
        return (
            (1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)),
            (2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)),
            (2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)),
        )

    @classmethod
    def slerp(cls, a: "Quat", b: "Quat", t: float) -> "Quat":
        # BUG 3: Fails to flip -b when dot(a, b) < 0 (takes long way around double-cover)!
        a = a.normalized()
        b = b.normalized()
        d = max(-1.0, min(1.0, a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w))
        if d > 0.9995:
            return cls(
                a.x + t * (b.x - a.x),
                a.y + t * (b.y - a.y),
                a.z + t * (b.z - a.z),
                a.w + t * (b.w - a.w),
            ).normalized()
        theta = math.acos(d)
        sin_t = math.sin(theta)
        wa = math.sin((1.0 - t) * theta) / sin_t
        wb = math.sin(t * theta) / sin_t
        return cls(wa * a.x + wb * b.x, wa * a.y + wb * b.y, wa * a.z + wb * b.z, wa * a.w + wb * b.w).normalized()
