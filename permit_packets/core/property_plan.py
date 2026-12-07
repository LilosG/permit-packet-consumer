"""A property on a to-scale plan, in plan units of 0 to 1000 with north up."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

PLAN_UNITS = 1000
EARTH_RADIUS_M = 6378137
FEET_PER_METER = 3.28084
# Printed width of the plan. Scales are the engineer's scales a plan checker expects.
PLAN_WIDTH_IN = 7.0
ENGINEER_SCALES_FT_PER_IN = (20, 30, 40, 50, 60, 80, 100)

Point = tuple[float, float]


def plan_scale(extent_ft: float) -> int:
    return next(
        (scale for scale in ENGINEER_SCALES_FT_PER_IN if scale * PLAN_WIDTH_IN >= extent_ft * 1.15),
        ENGINEER_SCALES_FT_PER_IN[-1],
    )


@dataclass(frozen=True)
class PlanView:
    latitude: float
    longitude: float
    scale_ft_per_in: int

    @property
    def size_ft(self) -> float:
        return self.scale_ft_per_in * PLAN_WIDTH_IN

    @property
    def feet_per_unit(self) -> float:
        return self.size_ft / PLAN_UNITS

    @property
    def half_size_mercator(self) -> float:
        return self.size_ft / FEET_PER_METER / 2 / math.cos(math.radians(self.latitude))

    def mercator_center(self) -> Point:
        return mercator(self.latitude, self.longitude)

    def shifted_center(self, shift_ft: Point = (0, 0)) -> Point:
        """Web mercator center moved shift_ft = (east, north) feet on the ground."""
        x, y = self.mercator_center()
        per_foot = 1 / FEET_PER_METER / math.cos(math.radians(self.latitude))
        return x + shift_ft[0] * per_foot, y + shift_ft[1] * per_foot

    def bbox(self, shift_ft: Point = (0, 0)) -> tuple[float, float, float, float]:
        """Web mercator box of the plan. shift_ft asks the aerial server for a box moved that many feet
        east and north, which moves the picture the opposite way on the plan."""
        x, y = self.shifted_center(shift_ft)
        half = self.half_size_mercator
        return x - half, y - half, x + half, y + half

    def to_latlon(self, x: float, y: float) -> Point:
        center_x, center_y = self.mercator_center()
        per_unit = 2 * self.half_size_mercator / PLAN_UNITS
        map_x = center_x + (x - PLAN_UNITS / 2) * per_unit
        map_y = center_y + (PLAN_UNITS / 2 - y) * per_unit
        return (
            math.degrees(2 * math.atan(math.exp(map_y / EARTH_RADIUS_M)) - math.pi / 2),
            math.degrees(map_x / EARTH_RADIUS_M),
        )

    def to_plan(self, latitude: float, longitude: float) -> Point:
        x, y = mercator(latitude, longitude)
        center_x, center_y = self.mercator_center()
        per_unit = 2 * self.half_size_mercator / PLAN_UNITS
        return (
            round(PLAN_UNITS / 2 + (x - center_x) / per_unit, 1),
            round(PLAN_UNITS / 2 - (y - center_y) / per_unit, 1),
        )


def zoomed_scale(scale: int, step: int) -> int:
    """The next engineer's scale. A step of +1 zooms out, -1 zooms in."""
    index = ENGINEER_SCALES_FT_PER_IN.index(scale) if scale in ENGINEER_SCALES_FT_PER_IN else 0
    return ENGINEER_SCALES_FT_PER_IN[max(0, min(index + step, len(ENGINEER_SCALES_FT_PER_IN) - 1))]


def mercator(latitude: float, longitude: float) -> Point:
    return (
        EARTH_RADIUS_M * math.radians(longitude),
        EARTH_RADIUS_M * math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2)),
    )


def ground_distance_ft(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Feet between two (latitude, longitude) points on a lot-sized scale."""
    mid = math.radians((a[0] + b[0]) / 2)
    north = math.radians(b[0] - a[0]) * EARTH_RADIUS_M
    east = math.radians(b[1] - a[1]) * EARTH_RADIUS_M * math.cos(mid)
    return math.hypot(north, east) * FEET_PER_METER


def path_length(points: list[Point]) -> float:
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def distance_to_segment(point: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    span = dx * dx + dy * dy
    t = 0.0 if span == 0 else max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / span))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def simplify(points: list[Point], tolerance: float) -> list[Point]:
    """Douglas-Peucker, so a lot edge with extra survey points reads as one edge."""
    if len(points) < 3:
        return points
    index, far = max(
        ((i, distance_to_segment(points[i], points[0], points[-1])) for i in range(1, len(points) - 1)),
        key=lambda item: item[1],
    )
    if far <= tolerance:
        return [points[0], points[-1]]
    return simplify(points[: index + 1], tolerance)[:-1] + simplify(points[index:], tolerance)


def contains(polygon: list[Point], point: Point) -> bool:
    inside = False
    x, y = point
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def clip_to(outline: list[Point], boundary: list[Point]) -> list[Point]:
    """Sutherland-Hodgman. Building data sometimes merges neighbors across a lot line."""
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(boundary, boundary[1:] + boundary[:1]))
    ring = boundary if area > 0 else boundary[::-1]

    def inside(point: Point, a: Point, b: Point) -> bool:
        return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]) >= 0

    def crossing(p: Point, q: Point, a: Point, b: Point) -> Point:
        dx, dy = q[0] - p[0], q[1] - p[1]
        ex, ey = b[0] - a[0], b[1] - a[1]
        t = ((a[0] - p[0]) * ey - (a[1] - p[1]) * ex) / (dx * ey - dy * ex)
        return (round(p[0] + t * dx, 1), round(p[1] + t * dy, 1))

    clipped = outline
    for a, b in zip(ring, ring[1:] + ring[:1]):
        source, clipped = clipped, []
        for p, q in zip(source, source[1:] + source[:1]):
            if inside(q, a, b):
                if not inside(p, a, b):
                    clipped.append(crossing(p, q, a, b))
                clipped.append(q)
            elif inside(p, a, b):
                clipped.append(crossing(p, q, a, b))
        if not clipped:
            return outline
    return clipped


def centroid(polygon: list[Point]) -> Point:
    return (sum(p[0] for p in polygon) / len(polygon), sum(p[1] for p in polygon) / len(polygon))


@dataclass(frozen=True)
class Edge:
    start: Point
    end: Point
    length_ft: int




@dataclass(frozen=True)
class SiteOverlay:
    """User-drafted vector shape in PlanView units (0..1000)."""
    kind: str  # "proposed_structure" | "paving" | "setback" | "parking" | "fence"
    points: list[Point]
    label: str = ""
    closed: bool = True
    impervious: bool = False


@dataclass(frozen=True)
class SiteDimension:
    """User-placed aligned dimension between two points in PlanView units."""
    start: Point
    end: Point
    label: str = ""
    layer: str = "C-ANNO-DIMS"


@dataclass(frozen=True)
class SiteAnnotation:
    """User-placed text callout in PlanView units."""
    point: Point
    text: str
    angle: float = 0.0


def polygon_area_sqft(points: list[Point], feet_per_unit: float) -> int:
    """Shoelace area of a polygon in PlanView units, returned in square feet."""
    if len(points) < 3:
        return 0
    ring = points + [points[0]]
    units = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2
    return round(units * feet_per_unit ** 2)

@dataclass(frozen=True)
class PropertyPlan:
    scale_ft_per_in: int
    markers: dict[str, Point]
    route: list[Point] = field(default_factory=list)
    route_between: tuple[str, str] | None = None
    buildings: list[list[Point]] = field(default_factory=list)
    primary_building: int | None = None
    lot: list[Point] = field(default_factory=list)
    parcel_number: str = ""
    aerial_jpeg: bytes | None = None
    credits: list[str] = field(default_factory=list)
    overlays: list[SiteOverlay] = field(default_factory=list)
    dimensions: list[SiteDimension] = field(default_factory=list)
    annotations: list[SiteAnnotation] = field(default_factory=list)

    @property
    def feet_per_unit(self) -> float:
        return self.scale_ft_per_in * PLAN_WIDTH_IN / PLAN_UNITS

    @property
    def route_points(self) -> list[Point]:
        """The marked route: its start marker, the bends, then its end marker."""
        if self.route_between is None:
            return []
        start, end = self.route_between
        return [self.markers[start], *self.route, self.markers[end]]

    @property
    def measured_route_ft(self) -> int:
        return round(path_length(self.route_points) * self.feet_per_unit)

    @property
    def lot_edges(self) -> list[Edge]:
        if len(self.lot) < 3:
            return []
        ring = simplify(self.lot + [self.lot[0]], 1.5 / self.feet_per_unit)
        return [
            Edge(a, b, round(math.dist(a, b) * self.feet_per_unit))
            for a, b in zip(ring, ring[1:])
        ]

    @property
    def lot_area_sqft(self) -> int | None:
        """The parcel's area from its mapped outline (shoelace), in square feet."""
        if len(self.lot) < 3:
            return None
        ring = self.lot + [self.lot[0]]
        units = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2
        return round(units * self.feet_per_unit ** 2)

    def distance_to_lot_line_ft(self, point: Point) -> int | None:
        if len(self.lot) < 3:
            return None
        ring = self.lot + [self.lot[0]]
        nearest = min(distance_to_segment(point, a, b) for a, b in zip(ring, ring[1:]))
        return round(nearest * self.feet_per_unit)


    @property
    def existing_building_area_sqft(self) -> int:
        if self.primary_building is not None and 0 <= self.primary_building < len(self.buildings):
            return polygon_area_sqft(self.buildings[self.primary_building], self.feet_per_unit)
        return sum(polygon_area_sqft(b, self.feet_per_unit) for b in self.buildings)

    @property
    def proposed_structure_area_sqft(self) -> int:
        return sum(
            polygon_area_sqft(o.points, self.feet_per_unit)
            for o in self.overlays
            if o.closed and o.kind == "proposed_structure"
        )

    @property
    def proposed_paving_area_sqft(self) -> int:
        return sum(
            polygon_area_sqft(o.points, self.feet_per_unit)
            for o in self.overlays
            if o.closed and o.kind in ("paving", "parking")
        )

    @property
    def total_impervious_sqft(self) -> int:
        overlay_imp = sum(
            polygon_area_sqft(o.points, self.feet_per_unit)
            for o in self.overlays
            if o.closed and (o.impervious or o.kind in ("proposed_structure", "paving", "parking"))
        )
        return self.existing_building_area_sqft + overlay_imp

    @property
    def impervious_coverage_pct(self) -> float | None:
        if not self.lot_area_sqft or self.lot_area_sqft <= 0:
            return None
        return round((self.total_impervious_sqft / self.lot_area_sqft) * 100.0, 1)
