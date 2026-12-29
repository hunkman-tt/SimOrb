"""Geometry in X root coordinates. Keep saved anchors across temporary VNC layouts."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Screen:
    key: str
    x: int
    y: int
    width: int
    height: int

    def work_area(self, rect):
        if not rect:
            return self
        x, y, w, h = rect
        left, top = max(x, self.x), max(y, self.y)
        width = min(x + w, self.x + self.width) - left
        height = min(y + h, self.y + self.height) - top
        if width < 100 or height < 100:
            return self
        return Screen(self.key, left, top, width, height)

    def clamp(self, pos, size, snap=0):
        def axis(value, origin, span, length):
            end = origin + max(0, span - length)
            if snap and value <= origin + snap:
                value = origin + 2
            elif snap and value >= end - snap:
                value = end - 2
            return max(origin, min(value, end))

        return (axis(pos[0], self.x, self.width, size[0]),
                axis(pos[1], self.y, self.height, size[1]))

    def default(self, size):
        return self.clamp((self.x + self.width - size[0] - 11, self.y + 101), size)


def nearest(screens, pos, size):
    cx, cy = pos[0] + size[0] // 2, pos[1] + size[1] // 2

    def distance(screen):
        x, y = screen.clamp((cx, cy), (1, 1))
        return (cx - x) ** 2 + (cy - y) ** 2

    return min(screens, key=distance)


def remember(cfg, screen, pos, size):
    # Each axis follows its nearer edge when resolution changes.
    def offset(value, start, span, length):
        left, right = value - start, start + span - length - value
        return left if left <= right else -right - 1

    cfg.pos_x, cfg.pos_y = pos
    cfg.linux_anchor = [
        screen.key,
        offset(pos[0], screen.x, screen.width, size[0]),
        offset(pos[1], screen.y, screen.height, size[1]),
    ]


def restore(cfg, screens, size):
    if cfg.linux_anchor:
        key, dx, dy = cfg.linux_anchor
        screen = next((s for s in screens if s.key == key), screens[0])
        x = screen.x + dx + (screen.width - size[0] + 1 if dx < 0 else 0)
        y = screen.y + dy + (screen.height - size[1] + 1 if dy < 0 else 0)
        return screen.clamp((x, y), size)
    pos = cfg.pos_x, cfg.pos_y
    if all(type(v) is int for v in pos):
        return nearest(screens, pos, size).clamp(pos, size)
    return screens[0].default(size)


def card_position(screen, orb, orb_size, size):
    """Prefer below/above like Windows, then either side for short desktops."""
    x, y = orb
    w, h = size
    ow, oh = orb_size
    left = x if x + ow // 2 < screen.x + screen.width // 2 else x + ow - w
    # The two images already include shadow padding.
    options = [(left, y + oh - 10), (left, y - h + 10),
               (x + ow - 10, y), (x - w + 10, y)]
    candidates = [screen.clamp(point, size) for point in options]

    def overlap(point):
        a, b = point
        dx = min(a + w, x + ow) - max(a, x) - 10
        dy = min(b + h, y + oh) - max(b, y) - 10
        return max(0, dx) * max(0, dy)

    return min(candidates, key=overlap)
