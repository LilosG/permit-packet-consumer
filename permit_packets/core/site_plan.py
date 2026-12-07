"""The to-scale site plan page: the aerial with the job drawn on it."""
from __future__ import annotations

import math
from dataclasses import dataclass
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Flowable, Spacer, Table, TableStyle

from permit_packets.core.layout import print_magnification, Sheet, current_sheet
from permit_packets.core.cad import cad_unrecorded
from permit_packets.core.property_plan import PLAN_UNITS, PLAN_WIDTH_IN, Point, PropertyPlan, centroid

INK = colors.HexColor("#15212c")
COPPER = colors.HexColor("#c8682a")
PROPERTY_LINE = colors.HexColor("#b4372b")
LOT_TINT = colors.HexColor("#3f9d5a")
BUILDING_FILL = colors.HexColor("#d3e3f6")
BUILDING_LINE = colors.HexColor("#3c6ea8")
PLAN_PT = PLAN_WIDTH_IN * inch
MAX_LOT_LABELS = 24
MIN_LOT_LABEL_FT = 8
# Where along a lot line its dimension can go, tried in order so markers don't hide it.
LABEL_POSITIONS = (0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9)
AERIAL_WASH = 0.32  # white laid over the photo so the linework reads first, as on a screened survey base
DIMENSION_OFFSET = 9.0  # points between a lot line and its dimension text, on the side away from the lot
TICK = 3.2  # half-length of the 45-degree tick marking each end of a dimensioned lot line
LABEL_SIZE = 7.6


HEADING_ALLOWANCE = 58.0  # page heading, spacers and the credit line, above and below the plan


def plan_print(plan: PropertyPlan, sheet: Sheet | None = None) -> tuple[float, int]:
    """(side in points, feet per printed inch) of the plan square on this sheet.

    The plan covers a fixed ground extent. On letter it prints 7 in square, so the engineer's scale
    the plan was made at is the printed scale. On a tabloid sheet it prints as large as fits, at the
    smallest whole number of feet per inch that keeps it on the page, so the stated scale is still
    exactly what a ruler on the page reads.
    """
    sheet = sheet or current_sheet()
    extent_ft = plan.scale_ft_per_in * PLAN_WIDTH_IN
    if not sheet.landscape:
        return PLAN_PT, plan.scale_ft_per_in
    room_in = (sheet.content_h - HEADING_ALLOWANCE) / inch
    ft_per_in = min(plan.scale_ft_per_in, max(1, math.ceil(extent_ft / room_in)))
    return extent_ft / ft_per_in * inch, ft_per_in


def printed_scale(plan: PropertyPlan) -> int | float:
    """The feet per inch the site plan states on the current sheet, as printed."""
    return _magnified(plan_print(plan)[1])


def _magnified(ft_per_in: int) -> int | float:
    """Feet per inch once a drawing sheet prints larger than drawn (2.5x on a 22 x 34 in set)."""
    value = ft_per_in / print_magnification()
    return int(value) if value == int(value) else round(value, 2)


def scale_text(ft_per_in: int) -> str:
    printed = _magnified(ft_per_in)
    architectural = {8: "1/8 in = 1 ft", 4: "1/4 in = 1 ft", 16: "1/16 in = 1 ft"}.get(printed)
    return f"1 in = {printed} ft" + (f" ({architectural})" if architectural else "")


@dataclass(frozen=True)
class PlanMarker:
    point: Point
    color: colors.Color
    letter: str


class AerialSitePlan(Flowable):
    """The plan's route is drawn between its route markers; `markers` are the dots on it."""

    def __init__(
        self, plan: PropertyPlan, *, markers: list[PlanMarker], underground: bool, width: float,
        side: float | None = None, ft_per_in: int | None = None, outline_over_aerial: bool = False,
    ) -> None:
        super().__init__()
        self.plan = plan
        self.outline_over_aerial = outline_over_aerial
        self.markers = markers
        self.underground = underground
        self.width = width
        self.side = side or PLAN_PT
        self.ft_per_in = ft_per_in or plan.scale_ft_per_in
        self.height = self.side
        self.left = (width - self.side) / 2
        self.placed: list[tuple[float, float, float, float]] = []

    def wrap(self, available_width, available_height):
        return self.width, self.height

    def _xy(self, point: Point) -> tuple[float, float]:
        k = self.side / PLAN_UNITS
        return self.left + point[0] * k, self.side - point[1] * k

    def _polyline(self, points: list[Point], *, close: bool = False) -> None:
        path = self.canv.beginPath()
        path.moveTo(*self._xy(points[0]))
        for point in points[1:]:
            path.lineTo(*self._xy(point))
        if close:
            path.close()
        self.canv.drawPath(path, stroke=1, fill=0)

    def _path(self, points: list[Point], *, close: bool):
        path = self.canv.beginPath()
        path.moveTo(*self._xy(points[0]))
        for point in points[1:]:
            path.lineTo(*self._xy(point))
        if close:
            path.close()
        return path

    def _inside_frame(self, box: tuple[float, float, float, float]) -> bool:
        return box[0] >= self.left + 3 and box[2] <= self.left + self.side - 3 and box[1] >= 3 and box[3] <= self.side - 3

    def _along(self, x: float, y: float, angle: float, text: str, *, bold: bool = False) -> bool:
        """Text centred on (x, y) and turned to `angle` degrees (kept upright), on a white halo. Placed only where
        it is inside the plan and clear of everything already placed."""
        c = self.canv
        font = "Helvetica-Bold" if bold else "Helvetica"
        width, height = stringWidth(text, font, LABEL_SIZE), LABEL_SIZE
        if angle > 90:
            angle -= 180
        elif angle < -90:
            angle += 180
        cos, sin = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
        half_w = (width * cos + height * sin) / 2 + 2
        half_h = (width * sin + height * cos) / 2 + 2
        box = (x - half_w, y - half_h, x + half_w, y + half_h)
        if not self._inside_frame(box) or any(
            box[0] < b[2] and box[2] > b[0] and box[1] < b[3] and box[3] > b[1] for b in self.placed
        ):
            return False
        self.placed.append(box)
        c.saveState()
        c.translate(x, y)
        c.rotate(angle)
        with cad_unrecorded(c):
            c.setFillColor(colors.white)
            c.setFillAlpha(0.88)
            c.rect(-width / 2 - 2, -height / 2 - 1.2, width + 4, height + 2.4, stroke=0, fill=1)
            c.setFillAlpha(1)
        c.setFillColor(INK)
        c.setFont(font, LABEL_SIZE)
        c.drawCentredString(0, -LABEL_SIZE * 0.35, text)
        c.restoreState()
        return True

    def _tick(self, at: Point) -> None:
        """An architect's 45-degree tick at one end of a dimensioned line."""
        x, y = self._xy(at)
        self.canv.line(x - TICK, y - TICK, x + TICK, y + TICK)

    def _label(self, x: float, y: float, text: str, *, bold: bool = False) -> bool:
        c = self.canv
        font = "Helvetica-Bold" if bold else "Helvetica"
        size = 7.4
        width = stringWidth(text, font, size) + 7
        height = 11.5
        box = (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
        if any(box[0] < b[2] and box[2] > b[0] and box[1] < b[3] and box[3] > b[1] for b in self.placed):
            return False
        self.placed.append(box)
        c.setFillColor(colors.white)
        c.setStrokeColor(INK)
        c.setLineWidth(0.4)
        c.roundRect(box[0], box[1], width, height, 2, stroke=1, fill=1)
        c.setFillColor(INK)
        c.setFont(font, size)
        c.drawCentredString(x, y - 2.6, text)
        return True

    def _marker(self, point: Point, color, text: str) -> None:
        from permit_packets.core.cad import cad_symbol

        c = self.canv
        x, y = self._xy(point)
        with cad_unrecorded(c):  # CAD carries the device block below in place of the dot and letter
            c.setFillColor(color)
            c.setStrokeColor(colors.white)
            c.setLineWidth(1.3)
            c.circle(x, y, 8, stroke=1, fill=1)
            c.setFillColor(colors.white)
            c.setFont("Helvetica-Bold", 7.4)
            c.drawCentredString(x, y - 2.6, text)
        cad_symbol(c, text, x, y, 8, label=text)
        self.placed.append((x - 9, y - 9, x + 9, y + 9))

    def _north_and_scale(self) -> None:
        c = self.canv
        # North arrow: a circle with a half-filled arrow and N above it, top left of the plan.
        cx, cy, r = self.left + 22, self.side - 30, 11
        c.setFillColor(colors.white)
        c.setFillAlpha(0.92)
        c.setStrokeColor(INK)
        c.setLineWidth(0.4)
        c.roundRect(cx - 16, cy - 18, 32, 44, 2, stroke=1, fill=1)
        c.setFillAlpha(1)
        c.setLineWidth(0.7)
        c.circle(cx, cy, r, stroke=1, fill=0)
        c.setFillColor(INK)
        east = c.beginPath()
        east.moveTo(cx, cy + r + 2)
        east.lineTo(cx + 5.5, cy - r + 3)
        east.lineTo(cx, cy - r + 7)
        east.close()
        c.drawPath(east, stroke=0, fill=1)
        west = c.beginPath()
        west.moveTo(cx, cy + r + 2)
        west.lineTo(cx - 5.5, cy - r + 3)
        west.lineTo(cx, cy - r + 7)
        west.close()
        c.setFillColor(colors.white)
        c.drawPath(west, stroke=1, fill=1)
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 8)
        c.drawCentredString(cx, cy + r + 5, "N")
        self.placed.append((cx - 16, cy - 18, cx + 16, cy + 26))

        # Graphic scale: four alternating segments over two printed inches, labelled 0, one inch, two inches.
        scale = self.ft_per_in
        printed = _magnified(scale)
        label = f"SCALE: {scale_text(scale)}"
        segment = inch / 2
        bx, by = self.left + 8, 8
        box_w = max(2 * inch + 26, stringWidth(label, "Helvetica-Bold", 7.2) + 16)
        c.setFillColor(colors.white)
        c.setFillAlpha(0.92)
        c.setStrokeColor(INK)
        c.setLineWidth(0.4)
        c.roundRect(bx, by, box_w, 36, 2, stroke=1, fill=1)
        c.setFillAlpha(1)
        x0, y0 = bx + 10, by + 10
        for i in range(4):
            c.setFillColor(INK if i % 2 == 0 else colors.white)
            c.rect(x0 + i * segment, y0, segment, 4.5, stroke=0, fill=1)
        c.setLineWidth(0.5)
        c.rect(x0, y0, 4 * segment, 4.5, stroke=1, fill=0)
        c.setFillColor(INK)
        c.setFont("Helvetica", 6.6)
        c.drawCentredString(x0, y0 + 7, "0")
        c.drawCentredString(x0 + 2 * segment, y0 + 7, f"{printed:g}")
        c.drawCentredString(x0 + 4 * segment, y0 + 7, f"{2 * printed:g} ft")
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(bx + 8, by + 25, label)
        self.placed.append((bx, by, bx + box_w, by + 36))

    def _draw_custom_overlays(self) -> None:
        from permit_packets.core.cad import cad_dimension, cad_layer
        from permit_packets.core.property_plan import polygon_area_sqft

        c = self.canv
        plan = self.plan
        layer_styles = {
            "setback": ("C-PROP-SETB", colors.HexColor("#b45309"), None, 1.1, [6, 3]),
            "paving": ("C-PVMT-PROP", colors.HexColor("#475569"), colors.HexColor("#cbd5e1"), 1.0, None),
            "parking": ("C-PKNG-STRP", colors.HexColor("#1d4ed8"), colors.HexColor("#dbeafe"), 0.9, None),
            "proposed_structure": ("A-BLDG-PROP", colors.HexColor("#0f766e"), colors.HexColor("#99f6e4"), 1.8, None),
            "fence": ("C-SITE-FENC", colors.HexColor("#64748b"), None, 1.1, [4, 2, 1, 2]),
        }

        for overlay in plan.overlays:
            if len(overlay.points) < 2:
                continue
            layer_name, stroke, fill, width, dash = layer_styles.get(
                overlay.kind, ("C-SITE-MISC", INK, None, 1.0, None)
            )
            if overlay.closed and fill is not None and len(overlay.points) >= 3:
                with cad_unrecorded(c):
                    c.setFillColor(fill)
                    c.setFillAlpha(0.32 if overlay.kind == "proposed_structure" else 0.22)
                    c.drawPath(self._path(overlay.points, close=True), stroke=0, fill=1)
                    c.setFillAlpha(1)
            cad_layer(c, layer_name)
            c.setStrokeColor(stroke)
            c.setLineWidth(width)
            if dash:
                c.setDash(dash)
            self._polyline(overlay.points, close=overlay.closed and len(overlay.points) >= 3)
            c.setDash()
            if overlay.label and len(overlay.points) >= 3:
                cx, cy = self._xy(centroid(overlay.points))
                tag = overlay.label
                if overlay.kind == "proposed_structure" and overlay.closed:
                    sqft = polygon_area_sqft(overlay.points, plan.feet_per_unit)
                    if sqft > 0:
                        tag = f"{overlay.label} ({sqft:,} sf)"
                self._along(cx, cy, 0, tag, bold=(overlay.kind == "proposed_structure"))
            cad_layer(c, None)

        for dim in plan.dimensions:
            (sx, sy), (ex, ey) = self._xy(dim.start), self._xy(dim.end)
            if math.dist((sx, sy), (ex, ey)) < 4:
                continue
            feet = round(math.dist(dim.start, dim.end) * plan.feet_per_unit, 1)
            text = dim.label or (f"{int(feet)}'" if feet == int(feet) else f"{feet:.1f}'")
            cad_dimension(c, (sx, sy), (ex, ey), offset=5.0, layer=dim.layer or "C-ANNO-DIMS")
            with cad_unrecorded(c):
                c.setStrokeColor(colors.HexColor("#0f172a"))
                c.setLineWidth(0.9)
                c.line(sx, sy, ex, ey)
                angle = math.degrees(math.atan2(ey - sy, ex - sx))
                self._along((sx + ex) / 2, (sy + ey) / 2 + 5, angle, text, bold=True)

        for note in plan.annotations:
            nx, ny = self._xy(note.point)
            cad_layer(c, "C-ANNO-TEXT")
            c.saveState()
            c.translate(nx, ny)
            if note.angle:
                c.rotate(note.angle)
            c.setFont("Helvetica-Bold", LABEL_SIZE)
            c.setFillColor(INK)
            c.drawCentredString(0, 0, note.text)
            c.restoreState()
            cad_layer(c, None)

    def draw(self) -> None:
        from permit_packets.core.cad import cad_dimension, cad_layer, cad_site, cad_site_end

        c = self.canv
        plan = self.plan
        cad_site(c, self.left, self.side, self.ft_per_in)
        c.saveState()
        clip = c.beginPath()
        clip.rect(self.left, 0, self.side, self.side)
        c.clipPath(clip, stroke=0, fill=0)
        with cad_unrecorded(c):
            if plan.aerial_jpeg:
                c.drawImage(ImageReader(BytesIO(plan.aerial_jpeg)), self.left, 0, self.side, self.side)
                c.setFillColor(colors.white)
                c.setFillAlpha(AERIAL_WASH)
                c.rect(self.left, 0, self.side, self.side, stroke=0, fill=1)
                c.setFillAlpha(1)
            else:
                c.setFillColor(colors.white)
                c.rect(self.left, 0, self.side, self.side, stroke=0, fill=1)
            if len(plan.lot) >= 3:
                c.setFillColor(LOT_TINT)
                c.setFillAlpha(0.10)
                c.drawPath(self._path(plan.lot, close=True), stroke=0, fill=1)
                c.setFillAlpha(1)

        # Footprints are drawn from outline data. Over the photo, which already shows the buildings and where an
        # outline can sit a few feet off, only a house measured to sit on its parcel is outlined.
        outlined = (list(enumerate(plan.buildings)) if not plan.aerial_jpeg
                    else [(plan.primary_building, plan.buildings[plan.primary_building])]
                    if self.outline_over_aerial and plan.primary_building is not None and plan.buildings else [])
        for index, building in outlined:
            primary = index == plan.primary_building
            with cad_unrecorded(c):
                c.setFillColor(BUILDING_FILL)
                c.setFillAlpha(0.9 if not plan.aerial_jpeg else 0.45)
                c.drawPath(self._path(building, close=True), stroke=0, fill=1)
                c.setFillAlpha(1)
            cad_layer(c, "A-BLDG-OTLN")
            c.setStrokeColor(BUILDING_LINE)
            c.setLineWidth(1.4 if primary else 0.7)
            self._polyline(building, close=True)
            cad_layer(c, None)

        if plan.lot:
            with cad_unrecorded(c):
                c.setStrokeColor(colors.white)
                c.setLineWidth(3.4)
                self._polyline(plan.lot, close=True)
            cad_layer(c, "C-PROP-LINE")
            c.setStrokeColor(PROPERTY_LINE)
            c.setLineWidth(1.6)
            c.setDash([11, 2.5, 2, 2.5])
            self._polyline(plan.lot, close=True)
            c.setDash()
            cad_layer(c, None)

        self._draw_custom_overlays()

        points = plan.route_points
        if points:
            cad_layer(c, "E-POWR-WIRE")
            c.setStrokeColor(colors.white)
            c.setLineWidth(4.6)
            c.setLineCap(1)
            self._polyline(points)
            c.setStrokeColor(COPPER)
            c.setLineWidth(2.6)
            if self.underground:
                c.setDash(8, 4)
            self._polyline(points)
            c.setDash()
            cad_layer(c, None)
            for seg_a, seg_b in zip(points, points[1:]):
                if math.dist(self._xy(seg_a), self._xy(seg_b)) >= 12:
                    cad_dimension(c, self._xy(seg_a), self._xy(seg_b), offset=4.0, layer="E-ANNO-DIMS")

        for marker in self.markers:
            self._marker(marker.point, marker.color, marker.letter)

        self._north_and_scale()

        if plan.primary_building is not None and plan.buildings and outlined:
            house = plan.buildings[plan.primary_building]
            hx, hy = self._xy(centroid(house))
            span = max(self._xy(p)[0] for p in house) - min(self._xy(p)[0] for p in house)
            if span > stringWidth("EXISTING HOUSE", "Helvetica-Bold", LABEL_SIZE) + 8:
                cad_layer(c, "A-BLDG-OTLN")
                self._along(hx, hy, 0, "EXISTING HOUSE", bold=True)
                cad_layer(c, None)

        if len(points) > 1:
            a, b = max(zip(points, points[1:]), key=lambda pair: math.dist(*pair))
            (ax, ay), (bx, by) = self._xy(a), self._xy(b)
            angle = math.degrees(math.atan2(by - ay, bx - ax))
            nx, ny = -(by - ay), bx - ax
            norm = math.hypot(nx, ny) or 1
            text = f"{plan.measured_route_ft} ft route"
            for side in (1, -1):
                ox, oy = side * nx / norm * 8, side * ny / norm * 8
                if self._along((ax + bx) / 2 + ox, (ay + by) / 2 + oy, angle, text, bold=True):
                    break

        edges = sorted(
            (edge for edge in plan.lot_edges if edge.length_ft >= MIN_LOT_LABEL_FT),
            key=lambda edge: -edge.length_ft,
        )
        inside = self._xy(centroid(plan.lot)) if len(plan.lot) >= 3 else None
        for edge in edges[:MAX_LOT_LABELS]:
            (sx, sy), (ex, ey) = self._xy(edge.start), self._xy(edge.end)
            angle = math.degrees(math.atan2(ey - sy, ex - sx))
            nx, ny = -(ey - sy), ex - sx
            norm = math.hypot(nx, ny) or 1
            nx, ny = nx / norm, ny / norm
            if inside and (inside[0] - sx) * nx + (inside[1] - sy) * ny > 0:
                nx, ny = -nx, -ny  # dimension text goes outside the lot
            placed = False
            for side in (1, -1):  # outside first; inside only where the outside is off the plan or taken
                for share in LABEL_POSITIONS:
                    x = sx + (ex - sx) * share + side * nx * DIMENSION_OFFSET
                    y = sy + (ey - sy) * share + side * ny * DIMENSION_OFFSET
                    with cad_unrecorded(c):  # CAD carries the real DIMENSION entity below
                        placed = self._along(x, y, angle, f"{edge.length_ft}'")
                    if placed:
                        break
                if placed:
                    break
            if placed:
                cad_dimension(c, (sx, sy), (ex, ey), offset=5.0, layer="C-ANNO-DIMS")
                with cad_unrecorded(c):
                    c.setStrokeColor(PROPERTY_LINE)
                    c.setLineWidth(0.9)
                    self._tick(edge.start)
                    self._tick(edge.end)
        c.restoreState()
        cad_site_end(c)
        c.setStrokeColor(INK)
        c.setLineWidth(0.8)
        c.rect(self.left, 0, self.side, self.side, stroke=1, fill=0)


def site_plan_page(
    *, address: str, plan: PropertyPlan, markers: list[PlanMarker], underground: bool,
    legend: list[str], measures: list[str], outline_over_aerial: bool = False,
) -> list:
    """The whole site plan sheet. On letter the plan sits over its legend; on tabloid it sits
    beside it, printed as large as the sheet allows with its scale stated for that size."""
    from permit_packets.core.pdf_base import CREDIT, H1, SMALL, _p, _table

    sheet = current_sheet()
    side, ft_per_in = plan_print(plan, sheet)
    printed_on = " on the 22 x 34 in sheet" if print_magnification(sheet) != 1 else ""
    if plan.overlays:
        extra_measures: list[str] = []
        if plan.proposed_structure_area_sqft:
            extra_measures.append(f"Proposed structures: {plan.proposed_structure_area_sqft:,} sq ft")
        if plan.proposed_paving_area_sqft:
            extra_measures.append(f"Proposed paving/parking: {plan.proposed_paving_area_sqft:,} sq ft")
        if plan.impervious_coverage_pct is not None:
            extra_measures.append(
                f"Total impervious coverage: {plan.total_impervious_sqft:,} sq ft ({plan.impervious_coverage_pct:.1f}% of lot)"
            )
        measures = [*measures, *extra_measures]
        kinds = {o.kind for o in plan.overlays}
        extra_legend: list[str] = []
        if "proposed_structure" in kinds:
            extra_legend.append("Teal outline: proposed structure (A-BLDG-PROP)")
        if "setback" in kinds:
            extra_legend.append("Amber dashed: setback envelope (C-PROP-SETB)")
        if "paving" in kinds:
            extra_legend.append("Slate fill: proposed paving (C-PVMT-PROP)")
        if "parking" in kinds:
            extra_legend.append("Blue fill: parking layout (C-PKNG-STRP)")
        legend = [*legend, *extra_legend]
    measures = [*measures, f"Scale {scale_text(ft_per_in)}{printed_on} when printed at 100%",
                "Not a survey. Field verify all dimensions."]
    credit = _p(". ".join(credit.rstrip(".") for credit in plan.credits) + ".", CREDIT)
    outlined = outline_over_aerial and plan.aerial_jpeg and plan.primary_building is not None and plan.buildings
    if outlined:
        legend = [*legend, "Blue outline: house footprint"]
    drawing = AerialSitePlan(plan, markers=markers, underground=underground,
                             width=side if sheet.landscape else sheet.content_w, side=side, ft_per_in=ft_per_in,
                             outline_over_aerial=bool(outlined))
    area = (f" Lot area {plan.lot_area_sqft:,} sq ft ({plan.lot_area_sqft / 43560:.2f} ac) from the parcel map."
            if plan.lot_area_sqft else "")
    head = [_p("Site Plan", H1), _p(address + (f". Parcel {plan.parcel_number}." if plan.parcel_number else ".") + area, SMALL),
            Spacer(1, 6)]
    if not sheet.landscape:
        return head + [
            drawing, Spacer(1, 6),
            _table([[_p("\n".join(legend)), _p("\n".join(measures))]],
                   [sheet.content_w / 2, sheet.content_w / 2], head=False),
            Spacer(1, 3), credit,
        ]
    gap = 18
    side_w = sheet.content_w - side - gap
    panel = [_p("Legend", SMALL), _p("\n".join(legend)), Spacer(1, 12), _p("Measurements", SMALL),
             _p("\n".join(measures)), Spacer(1, 12), credit]
    return head + [Table(
        [[drawing, panel]], colWidths=[side + gap, side_w],
        style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                          ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                          ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]),
    )]
