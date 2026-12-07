"""Native AutoCAD R2018 DXF generation recorded directly from the permit packet canvas.

Nothing is recorded or imported unless a CAD sink is active on the current context.
Every generated DXF file puts its drawing geometry in Model Space, opens on a configured
printable paper-space layout ("SHEET") with a viewport onto Model Space and AutoCAD's
empty default "Layout1" removed, carries an editable ATTDEF/ATTRIB title block with
standalone CAD sheet numbering (E-1, E-2, ...), uses reusable electrical device blocks,
and emits rendered associative DIMENSION entities on measured site plan geometry.
"""
from __future__ import annotations

import math
import re
import zipfile
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from io import BytesIO, StringIO

CAD_SINK: ContextVar["CadSink | None"] = ContextVar("cad_sink", default=None)

SHEET_SLUGS: dict[str, str] = {
    "Site Plan": "site-plan",
    "Single-Line Diagram": "single-line",
    "One-Line Diagram": "single-line",
    "Riser Diagram": "riser",
    "Equipment Layout and Working Space": "equipment-layout",
    "Panel Schedule": "panel-schedule",
}

LAYERS: dict[str, int] = {
    "C-PROP-LINE": 3,
    "C-PROP-SETB": 30,
    "A-BLDG-PROP": 2,
    "C-PVMT-PROP": 8,
    "C-PKNG-STRP": 5,
    "C-SITE-FENC": 7,
    "C-SITE-MISC": 7,
    "C-ANNO-DIMS": 3,
    "A-BLDG-OTLN": 8,
    "E-POWR-WIRE": 30,
    "E-POWR-EQPM": 5,
    "E-ANNO-SYMB": 1,
    "E-ANNO-DIMS": 2,
    "E-ANNO-TEXT": 7,
    "E-ANNO-LINE": 7,
    "G-ANNO-NPLT": 7,
    "G-ANNO-BORD": 8,
    "G-TTLB": 8,
    "E-PNLS-GRID": 7,
    "E-PNLS-TEXT": 7,
}

COPPER_RGB = (0xA8, 0x55, 0x1F)
CAD_SHEET_PREFIX = "E"

SYMBOL_BLOCK_NAMES: tuple[str, ...] = (
    "SYM-METER",
    "SYM-PANEL",
    "SYM-BREAKER",
    "SYM-DISCONNECT",
    "SYM-EVSE",
    "SYM-SUBPANEL",
    "SYM-GENERATOR",
    "SYM-TRANSFER",
    "SYM-PV-ESS",
    "SYM-GROUND",
    "SYM-LOAD",
)

LETTER_TO_SYMBOL: dict[str, tuple[str, str]] = {
    "M": ("SYM-METER", "M"),
    "M/P": ("SYM-METER", "M/P"),
    "P": ("SYM-PANEL", "P"),
    "EV": ("SYM-EVSE", "EV"),
    "D": ("SYM-DISCONNECT", "D"),
    "S": ("SYM-SUBPANEL", "S"),
    "SP": ("SYM-SUBPANEL", "SP"),
    "G": ("SYM-GENERATOR", "G"),
    "T": ("SYM-TRANSFER", "T"),
    "PV": ("SYM-PV-ESS", "PV"),
    "GND": ("SYM-GROUND", "G"),
    "A": ("SYM-LOAD", "A"),
}


@dataclass(frozen=True)
class CadDimension:
    p1: tuple[float, float]
    p2: tuple[float, float]
    offset: float = 2.0
    layer: str = "C-ANNO-DIMS"


@dataclass
class CadPage:
    title: str
    ops: list[dict]
    size: tuple[float, float]
    cad_number: int = 1
    site: dict | None = None
    dimensions: list[CadDimension] = field(default_factory=list)
    title_meta: dict[str, str] = field(default_factory=dict)


@dataclass
class PanelData:
    panels: list[tuple[str, list]]
    header: list[tuple[str, str]] | None
    entered: bool
    landscape: bool
    spaces_note: str | None
    title_meta: dict[str, str] = field(default_factory=dict)
    cad_number: int = 1


@dataclass
class CadSink:
    pages: list[CadPage] = field(default_factory=list)
    panel_data: PanelData | None = None
    magnification: float = 1.0


@contextmanager
def collect_cad(magnification: float = 1.0):
    sink = CadSink(magnification=magnification)
    token = CAD_SINK.set(sink)
    try:
        yield sink
    finally:
        CAD_SINK.reset(token)


def cad_layer(canvas, layer: str | None) -> None:
    if getattr(canvas, "_cad_on", False):
        canvas._cad_layer = layer


def cad_site(canvas, left: float, side: float, ft_per_in: float) -> None:
    if getattr(canvas, "_cad_on", False):
        canvas._cad_space = "site"
        canvas._cad_site = {
            "origin": canvas._cad_point(left, 0),
            "side": side * canvas._cad_scale(),
            "ft_per_in": ft_per_in,
        }


def cad_symbol(canvas, kind_or_letter: str, x: float, y: float, radius: float, label: str | None = None) -> None:
    if getattr(canvas, "_cad_on", False):
        canvas._cad_note(
            "symbol",
            at=canvas._cad_point(x, y),
            symbol_key=kind_or_letter,
            label=label,
            radius=radius * canvas._cad_scale(),
        )


def cad_dimension(
    canvas,
    p1: tuple[float, float],
    p2: tuple[float, float],
    *,
    offset: float = 2.0,
    layer: str = "C-ANNO-DIMS",
) -> None:
    if getattr(canvas, "_cad_on", False):
        canvas._cad_dimensions.append(
            CadDimension(
                p1=canvas._cad_point(*p1),
                p2=canvas._cad_point(*p2),
                offset=offset,
                layer=layer,
            )
        )


@contextmanager
def cad_unrecorded(canvas):
    """Draw for the PDF only. Used for what CAD carries as a better entity of its own (DIMENSION text, the
    title block's attributes) or has no use for (an aerial wash, translucent tints, text halos)."""
    on = getattr(canvas, "_cad_on", False)
    canvas._cad_on = False
    try:
        yield
    finally:
        canvas._cad_on = on


def cad_site_end(canvas) -> None:
    if getattr(canvas, "_cad_on", False):
        canvas._cad_space = ""
        canvas._cad_layer = None


def _rgb(color) -> tuple[int, int, int] | None:
    try:
        return round(color.red * 255), round(color.green * 255), round(color.blue * 255)
    except AttributeError:
        return None


def _sanitize_meta(block) -> dict[str, str]:
    if block is None:
        return {}
    address = str(getattr(block, "address", "") or "").strip()
    parcel = str(getattr(block, "parcel", "") or "").strip()
    contractor = str(getattr(block, "contractor", "") or "").strip()
    license_number = str(getattr(block, "license_number", "") or "").strip()
    owner = str(getattr(block, "owner", "") or "").strip()
    owner_builder = bool(getattr(block, "owner_builder", False))
    if owner_builder:
        party = f"Prepared by: {owner or 'Owner-Builder'} (Owner-Builder)"
    elif license_number and license_number.lower() != "owner-builder":
        party = f"{contractor} | Lic. {license_number}".strip(" |")
    else:
        party = contractor
    return {
        "ADDRESS": address,
        "PARCEL": f"Parcel: {parcel}" if parcel else "Parcel: Not on file",
        "PARTY": party,
        "SIGN_ROLE": "OWNER" if owner_builder else "DESIGNER OF RECORD",
        "NOTE": "NOT PE-STAMPED. VERIFY CURRENT LOCAL CODE.",
    }


def _clean_text(value: str) -> str:
    cleaned = re.sub(r"\(?\bPage\s+\d+\s+of\s+\d+\)?", "", value, flags=re.IGNORECASE)
    return " ".join(cleaned.split())


class CadRecording:
    """Mixin for ReportLab Canvas that records vector and text calls when CadSink is active."""

    def _cad_init(self) -> None:
        self._cad_on = CAD_SINK.get() is not None
        self._cad_reset()

    def _cad_reset(self) -> None:
        self._cad_ops: list[dict] = []
        self._cad_dimensions: list[CadDimension] = []
        self._cad_layer: str | None = None
        self._cad_space = ""
        self._cad_site: dict | None = None

    def _cad_point(self, x: float, y: float) -> tuple[float, float]:
        a, b, c, d, e, f = self._currentMatrix
        return a * x + c * y + e, b * x + d * y + f

    def _cad_scale(self) -> float:
        a, b, c, d, *_ = self._currentMatrix
        return math.sqrt(abs(a * d - b * c)) or 1.0

    def _cad_note(self, kind: str, **data) -> None:
        self._cad_ops.append({
            "kind": kind,
            "layer": self._cad_layer,
            "space": self._cad_space,
            "stroke": _rgb(self._strokeColorObj),
            "fill": _rgb(self._fillColorObj),
            "width": self._lineWidth * self._cad_scale(),
            "dash": bool(self._lineDash),
            **data,
        })

    def _cad_shape(self, points, *, closed: bool, stroke, fill) -> None:
        self._cad_note(
            "poly",
            pts=[self._cad_point(x, y) for x, y in points],
            closed=closed,
            stroked=bool(stroke),
            filled=bool(fill),
        )

    def _cad_text(self, x: float, y: float, text: str, align: str) -> None:
        cleaned = _clean_text(str(text))
        if not cleaned:
            return
        a, b, *_ = self._currentMatrix
        self._cad_note(
            "text",
            at=self._cad_point(x, y),
            text=cleaned,
            align=align,
            font=self._fontname,
            size=self._fontsize * self._cad_scale(),
            angle=math.degrees(math.atan2(b, a)),
        )

    def line(self, x1, y1, x2, y2):
        super().line(x1, y1, x2, y2)
        if self._cad_on:
            self._cad_shape([(x1, y1), (x2, y2)], closed=False, stroke=1, fill=0)

    def lines(self, linelist):
        super().lines(linelist)
        if self._cad_on:
            for x1, y1, x2, y2 in linelist:
                self._cad_shape([(x1, y1), (x2, y2)], closed=False, stroke=1, fill=0)

    def rect(self, x, y, width, height, stroke=1, fill=0):
        super().rect(x, y, width, height, stroke=stroke, fill=fill)
        if self._cad_on:
            self._cad_shape(
                [(x, y), (x + width, y), (x + width, y + height), (x, y + height)],
                closed=True,
                stroke=stroke,
                fill=fill,
            )

    def roundRect(self, x, y, width, height, radius, stroke=1, fill=0):
        super().roundRect(x, y, width, height, radius, stroke=stroke, fill=fill)
        if self._cad_on:
            self._cad_shape(
                [(x, y), (x + width, y), (x + width, y + height), (x, y + height)],
                closed=True,
                stroke=stroke,
                fill=fill,
            )

    def circle(self, x_cen, y_cen, r, stroke=1, fill=0):
        super().circle(x_cen, y_cen, r, stroke=stroke, fill=fill)
        if self._cad_on:
            self._cad_note(
                "circle",
                at=self._cad_point(x_cen, y_cen),
                radius=r * self._cad_scale(),
                stroked=bool(stroke),
                filled=bool(fill),
            )

    def drawPath(self, aPath, stroke=1, fill=0, fillMode=None):
        super().drawPath(aPath, stroke=stroke, fill=fill, fillMode=fillMode)
        if not self._cad_on:
            return
        points: list[tuple[float, float]] = []
        closed = False
        for code in aPath._code:
            parts = code.split()
            if not parts:
                continue
            op = parts[-1]
            if op in ("m", "l"):
                points.append((float(parts[0]), float(parts[1])))
            elif op == "c":
                points.append((float(parts[-3]), float(parts[-2])))
            elif op == "h":
                closed = True
        if len(points) > 1:
            self._cad_shape(points, closed=closed, stroke=stroke, fill=fill)

    def drawString(self, x, y, text, *args, **kwargs):
        super().drawString(x, y, text, *args, **kwargs)
        if self._cad_on:
            self._cad_text(x, y, text, "l")

    def drawCentredString(self, x, y, text, *args, **kwargs):
        super().drawCentredString(x, y, text, *args, **kwargs)
        if self._cad_on:
            self._cad_text(x, y, text, "c")

    def drawRightString(self, x, y, text, *args, **kwargs):
        super().drawRightString(x, y, text, *args, **kwargs)
        if self._cad_on:
            self._cad_text(x, y, text, "r")


def _layer_for(op: dict) -> str:
    if op["layer"]:
        return op["layer"]
    if op["kind"] == "text":
        return "E-ANNO-TEXT"
    stroke, fill = op["stroke"], op["fill"]
    if op.get("stroked") and stroke is not None and all(abs(a - b) <= 6 for a, b in zip(stroke, COPPER_RGB)):
        return "E-POWR-WIRE"
    if op.get("filled") and fill is not None and fill != (255, 255, 255):
        return "E-POWR-EQPM"
    if op["kind"] == "poly" and op.get("stroked") and not op["closed"] and op["width"] >= 0.9:
        return "E-POWR-WIRE"
    return "E-ANNO-LINE"


def _lineweight(width_pt: float) -> int:
    from ezdxf.lldxf.const import VALID_DXF_LINEWEIGHTS

    hundredths_mm = width_pt * 0.3528 * 100
    return min((w for w in VALID_DXF_LINEWEIGHTS if w >= 0), key=lambda w: abs(w - hundredths_mm))


def _luminance(color: tuple[int, int, int]) -> float:
    r, g, b = color
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def _color_attrs(color: tuple[int, int, int] | None) -> dict:
    from ezdxf import colors as dxf_colors

    color = color or (0, 0, 0)
    if _luminance(color) < 0.33:
        return {"color": 7}
    return {"true_color": dxf_colors.rgb2int(color)}


def _without_halos(ops: list[dict]) -> list[dict]:
    kept: list[dict] = []
    for index, op in enumerate(ops):
        following = ops[index + 1] if index + 1 < len(ops) else None
        if (
            op["kind"] == "poly"
            and following
            and following["kind"] == "poly"
            and op["pts"] == following["pts"]
            and op["closed"] == following["closed"]
        ):
            continue
        kept.append(op)
    return kept


def _define_symbol_blocks(doc) -> None:
    attrs = {"layer": "E-ANNO-SYMB"}
    for name in SYMBOL_BLOCK_NAMES:
        if name in doc.blocks:
            continue
        block = doc.blocks.new(name)
        if name == "SYM-METER":
            block.add_circle((0, 0), 1.0, dxfattribs=attrs)
            block.add_line((-1.0, 0.0), (1.0, 0.0), dxfattribs=attrs)
        elif name in ("SYM-PANEL", "SYM-SUBPANEL"):
            block.add_lwpolyline([(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)], close=True, dxfattribs=attrs)
            if name == "SYM-PANEL":
                block.add_line((-1.0, -1.0), (1.0, 1.0), dxfattribs=attrs)
                block.add_line((-1.0, 1.0), (1.0, -1.0), dxfattribs=attrs)
            else:
                block.add_line((0.0, -1.0), (0.0, 1.0), dxfattribs=attrs)
        elif name == "SYM-BREAKER":
            block.add_lwpolyline([(-0.8, -0.5), (0.8, -0.5), (0.8, 0.5), (-0.8, 0.5)], close=True, dxfattribs=attrs)
            block.add_line((-0.8, 0.0), (0.8, 0.0), dxfattribs=attrs)
        elif name == "SYM-DISCONNECT":
            block.add_lwpolyline([(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)], close=True, dxfattribs=attrs)
            block.add_line((-0.8, -0.8), (0.8, 0.8), dxfattribs=attrs)
        elif name == "SYM-EVSE":
            block.add_lwpolyline([(-1.0, -0.7), (1.0, -0.7), (1.0, 0.7), (-1.0, 0.7)], close=True, dxfattribs=attrs)
            block.add_lwpolyline([(-0.4, -0.7), (-0.4, -1.1), (0.4, -1.1), (0.4, -0.7)], close=True, dxfattribs=attrs)
        elif name == "SYM-GENERATOR":
            block.add_circle((0, 0), 1.0, dxfattribs=attrs)
            block.add_lwpolyline([(-0.45, 0.0), (0.0, 0.45), (0.45, 0.0), (0.0, -0.45)], close=True, dxfattribs=attrs)
        elif name == "SYM-TRANSFER":
            block.add_lwpolyline([(-1.0, -0.8), (1.0, -0.8), (1.0, 0.8), (-1.0, 0.8)], close=True, dxfattribs=attrs)
            block.add_line((-1.0, -0.8), (0.0, 0.8), dxfattribs=attrs)
            block.add_line((0.0, 0.8), (1.0, -0.8), dxfattribs=attrs)
        elif name == "SYM-PV-ESS":
            block.add_lwpolyline([(-1.0, -0.8), (1.0, -0.8), (1.0, 0.8), (-1.0, 0.8)], close=True, dxfattribs=attrs)
            block.add_line((-1.0, 0.0), (1.0, 0.0), dxfattribs=attrs)
            block.add_line((0.0, -0.8), (0.0, 0.8), dxfattribs=attrs)
        elif name == "SYM-GROUND":
            block.add_line((0.0, 1.0), (0.0, 0.0), dxfattribs=attrs)
            block.add_line((-1.0, 0.0), (1.0, 0.0), dxfattribs=attrs)
            block.add_line((-0.65, -0.4), (0.65, -0.4), dxfattribs=attrs)
            block.add_line((-0.3, -0.8), (0.3, -0.8), dxfattribs=attrs)
        else:
            block.add_lwpolyline([(0.0, -1.0), (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0)], close=True, dxfattribs=attrs)


def _resolve_symbol(key: str, explicit_label: str | None) -> tuple[str, str]:
    normalized = key.strip().upper()
    if normalized in LETTER_TO_SYMBOL:
        block_name, default_label = LETTER_TO_SYMBOL[normalized]
        return block_name, explicit_label or default_label
    if normalized in SYMBOL_BLOCK_NAMES:
        return normalized, explicit_label or normalized.removeprefix("SYM-")
    return "SYM-LOAD", explicit_label or key


def _emit_symbol(target, op: dict, to_xy, length: float) -> None:
    from ezdxf.enums import TextEntityAlignment

    doc = target.doc
    _define_symbol_blocks(doc)
    block_name, label = _resolve_symbol(op["symbol_key"], op.get("label"))
    x, y = to_xy(op["at"])
    radius = max(op["radius"] * length * 1.5, 0.05)
    target.add_blockref(
        block_name,
        (x, y),
        dxfattribs={
            "layer": "E-ANNO-SYMB",
            "xscale": radius,
            "yscale": radius,
            "zscale": radius,
        },
    )
    if label:
        text = target.add_text(
            label,
            height=radius * 0.48,
            dxfattribs={"layer": "E-ANNO-TEXT", "style": "LILOS-BOLD", "color": 7},
        )
        text.set_placement((x, y), align=TextEntityAlignment.MIDDLE_CENTER)


DIMSTYLE = "LILOS-FEET"


def _define_dimstyle(doc, inch: float) -> None:
    """Dimensions in whole feet with a foot mark (113'), sized in plotted inches and scaled to model feet.

    `inch` is the number of model units (feet) one printed inch covers, so text is 3/32 in tall on paper."""
    if DIMSTYLE in doc.dimstyles:
        return
    style = doc.dimstyles.new(DIMSTYLE)
    style.dxf.dimtxsty = "LILOS"
    style.dxf.dimlfac = 1.0  # the measurement is the true length; ezdxf's own default style multiplies by 100
    style.dxf.dimdec = 0
    style.dxf.dimzin = 8
    style.dxf.dimpost = "<>'"
    style.dxf.dimtxt = 0.09375 * inch
    style.dxf.dimasz = 0.08 * inch
    style.dxf.dimexo = 0.04 * inch
    style.dxf.dimexe = 0.06 * inch
    style.dxf.dimgap = 0.03 * inch
    style.dxf.dimtad = 1
    style.dxf.dimtih = 0
    style.dxf.dimtoh = 0
    style.dxf.dimscale = 1.0
    style.dxf.dimtsz = 0.0
    style.dxf.dimblk = "ARCHTICK"


def _emit_dimensions(target, dimensions: list[CadDimension], to_xy, inch: float) -> None:
    if not dimensions:
        return
    _define_dimstyle(target.doc, inch)
    for dim in dimensions:
        p1 = to_xy(dim.p1)
        p2 = to_xy(dim.p2)
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        span = math.hypot(dx, dy)
        if span <= 1e-6:
            continue
        nx, ny = -dy / span, dx / span
        dimline_pos = ((p1[0] + p2[0]) / 2 + nx * dim.offset, (p1[1] + p2[1]) / 2 + ny * dim.offset)
        angle_deg = math.degrees(math.atan2(dy, dx))
        dxfattribs = {"layer": dim.layer or "C-ANNO-DIMS"}
        dim_override = target.add_linear_dim(
            base=dimline_pos,
            p1=p1,
            p2=p2,
            angle=angle_deg,
            dimstyle=DIMSTYLE,
            dxfattribs=dxfattribs,
        )
        dim_override.render()


def _emit_ops(ops: list[dict], target, to_xy, length: float, ltscale: float) -> None:
    from ezdxf.enums import TextEntityAlignment

    aligns = {
        "l": TextEntityAlignment.BOTTOM_LEFT,
        "c": TextEntityAlignment.BOTTOM_CENTER,
        "r": TextEntityAlignment.BOTTOM_RIGHT,
    }
    for op in _without_halos(ops):
        layer = _layer_for(op)
        base = {"layer": layer}
        if op["kind"] == "symbol":
            _emit_symbol(target, op, to_xy, length)
            continue
        if op["kind"] == "text":
            content = _clean_text(op["text"])
            if not content:
                continue
            color = op["fill"] or (0, 0, 0)
            if color == (255, 255, 255):
                continue
            height = max(op["size"] * length * 0.72, 0.02)
            entity = target.add_text(
                content,
                height=height,
                rotation=op["angle"],
                dxfattribs={
                    **base,
                    "style": "LILOS-BOLD" if "Bold" in op["font"] else "LILOS",
                    **_color_attrs(color),
                },
            )
            entity.set_placement(to_xy(op["at"]), align=aligns.get(op["align"], TextEntityAlignment.BOTTOM_LEFT))
            continue
        stroke, fill = op["stroke"], op["fill"]
        outline = {**base, "lineweight": _lineweight(op["width"]), **_color_attrs(stroke)}
        if layer == "C-PROP-LINE":
            outline.update(linetype="DASHDOT", ltscale=ltscale)
        elif op["dash"]:
            outline.update(linetype="DASHED", ltscale=ltscale)
        drawn_stroke = bool(op.get("stroked")) and stroke != (255, 255, 255)
        drawn_fill = bool(op.get("filled")) and fill is not None and _luminance(fill) < 0.85
        if op["kind"] == "circle":
            cx, cy = to_xy(op["at"])
            radius = max(op["radius"] * length * 1.4, 0.02)
            if drawn_fill:
                hatch = target.add_hatch(dxfattribs={**base, **_color_attrs(fill)})
                hatch.paths.add_edge_path().add_arc((cx, cy), radius, 0, 360)
            if drawn_stroke:
                target.add_circle((cx, cy), radius, dxfattribs=outline)
            continue
        points = [to_xy(p) for p in op["pts"]]
        if len(points) < 2:
            continue
        if drawn_fill and op["closed"] and len(points) > 2:
            hatch = target.add_hatch(dxfattribs={**base, **_color_attrs(fill)})
            hatch.paths.add_polyline_path(points, is_closed=True)
        if drawn_stroke:
            target.add_lwpolyline(points, close=op["closed"], dxfattribs=outline)


def _define_title_block(doc) -> None:
    if "TITLE-BLOCK" in doc.blocks:
        return
    block = doc.blocks.new("TITLE-BLOCK")
    box = {"layer": "G-TTLB", "color": 8}
    label_attrs = {"layer": "G-TTLB", "style": "LILOS-BOLD", "color": 30}

    # Block spans 7.8 x 1.05 inches in paper space so it fits cleanly on letter, tabloid, and ANSI D.
    w, h = 7.8, 1.05
    block.add_lwpolyline([(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)], close=True, dxfattribs=box)
    block.add_line((0.0, h * 0.50), (w, h * 0.50), dxfattribs=box)
    for x_split in (2.8, 5.0, 6.7):
        block.add_line((x_split, 0.0), (x_split, h), dxfattribs=box)

    headers = (
        ("PROJECT", 0.07, h - 0.13, 0.075),
        ("SHEET TITLE", 2.87, h - 0.13, 0.075),
        ("PREPARED / CONTRACTOR", 5.07, h - 0.13, 0.075),
        ("SHEET NO.", 6.77, h - 0.13, 0.075),
    )
    for text, ax, ay, th in headers:
        block.add_text(text, height=th, dxfattribs=label_attrs).set_placement((ax, ay))

    attdefs = (
        ("ADDRESS", 0.07, h * 0.56, 0.09),
        ("PARCEL", 0.07, 0.11, 0.08),
        ("SHEET_TITLE", 2.87, h * 0.56, 0.095),
        ("DISCIPLINE_NOTE", 2.87, 0.11, 0.065),
        ("PARTY", 5.07, h * 0.56, 0.08),
        ("SIGN_ROLE", 5.07, 0.11, 0.075),
        ("SHEET_NO", 6.82, 0.22, 0.17),
    )
    for tag, ax, ay, th in attdefs:
        block.add_attdef(
            tag,
            insert=(ax, ay),
            dxfattribs={"layer": "G-TTLB", "style": "LILOS-BOLD", "color": 7, "height": th, "prompt": tag},
        )


def _insert_title_block(layout, width_in: float, title: str, cad_number: int, meta: dict[str, str]) -> None:
    doc = layout.doc
    _define_title_block(doc)
    sheet_code = f"{CAD_SHEET_PREFIX}-{cad_number}"
    insert_x = max(0.35, width_in - 8.15)
    insert_y = 0.30
    blockref = layout.add_blockref("TITLE-BLOCK", (insert_x, insert_y), dxfattribs={"layer": "G-TTLB"})
    values = {
        "ADDRESS": _clean_text(meta.get("ADDRESS", "")),
        "PARCEL": _clean_text(meta.get("PARCEL", "")),
        "SHEET_TITLE": _clean_text(title),
        "DISCIPLINE_NOTE": _clean_text(meta.get("NOTE", "")),
        "PARTY": _clean_text(meta.get("PARTY", "")),
        "SIGN_ROLE": _clean_text(meta.get("SIGN_ROLE", "")),
        "SHEET_NO": sheet_code,
    }
    blockref.add_auto_attribs(values)
    for attrib in blockref.attribs:
        _fit_to_cell(attrib, TITLE_CELL_WIDTHS.get(attrib.dxf.tag))


# Usable width (inches) of each title-block cell, from the column splits at 2.8, 5.0 and 6.7 of the 7.8 in block.
TITLE_CELL_WIDTHS = {"ADDRESS": 2.66, "PARCEL": 2.66, "SHEET_TITLE": 2.06, "DISCIPLINE_NOTE": 2.06,
                     "PARTY": 1.56, "SIGN_ROLE": 1.56, "SHEET_NO": 0.95}
CELL_MARGIN = 0.95  # leave a little air before the next column line


def _fit_to_cell(attrib, width: float | None) -> None:
    """Shrink an attribute so it ends inside its cell instead of running over the next one."""
    if not width or not attrib.dxf.text:
        return
    from reportlab.pdfbase.pdfmetrics import stringWidth

    # Helvetica Bold has Arial Bold's metrics, the font the LILOS-BOLD style names.
    needed = stringWidth(attrib.dxf.text, "Helvetica-Bold", attrib.dxf.height)
    room = width * CELL_MARGIN
    if needed <= room:
        return
    attrib.dxf.height = attrib.dxf.height * room / needed  # height, not width factor: every viewer honours it


def _new_doc(units: int):
    import ezdxf

    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = units  # 1 = inches, 2 = feet
    doc.header["$MEASUREMENT"] = 0
    doc.styles.add("LILOS", font="arial.ttf")
    doc.styles.add("LILOS-BOLD", font="arialbd.ttf")
    for name, color in LAYERS.items():
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    return doc


def _prepare_printable_layout(doc, width_in: float, height_in: float):
    layout = doc.layouts.new("SHEET")
    layout.page_setup(size=(width_in, height_in), margins=(0.25, 0.25, 0.25, 0.25), units="inch")
    doc.layouts.set_active_layout("SHEET")
    for existing in list(doc.layouts):
        if existing.name != "Model" and existing.name.lower() == "layout1":
            doc.layouts.delete(existing.name)
    return layout


def _doc_bytes(doc) -> bytes:
    buffer = StringIO()
    doc.write(buffer)
    return buffer.getvalue().encode("utf-8")


def _sheet_dxf(page: CadPage, mag: float) -> bytes:
    site = page.site
    width_in = max(page.size[0] / 72.0 * mag, 8.5)
    height_in = max(page.size[1] / 72.0 * mag, 11.0)

    if site is None:
        doc = _new_doc(1)
        layout = _prepare_printable_layout(doc, width_in, height_in)
        factor = mag / 72.0
        _emit_ops(page.ops, doc.modelspace(), lambda p: (p[0] * factor, p[1] * factor), factor, 0.25)
        _insert_title_block(layout, width_in, page.title, page.cad_number, page.title_meta)
        vp_h = max(height_in - 1.85, 4.0)
        layout.add_viewport(
            center=(width_in / 2.0, 1.55 + vp_h / 2.0),
            size=(max(width_in - 0.70, 4.0), vp_h),
            view_center_point=(width_in / 2.0, height_in / 2.0),
            view_height=height_in,
        )
        return _doc_bytes(doc)

    doc = _new_doc(2)
    layout = _prepare_printable_layout(doc, width_in, height_in)
    ft_per_in = float(site["ft_per_in"])
    ox, oy = site["origin"]
    side_pt = float(site["side"])
    total_ft = side_pt / 72.0 * ft_per_in

    to_feet = lambda p: ((p[0] - ox) / 72.0 * ft_per_in, (p[1] - oy) / 72.0 * ft_per_in)
    site_ops = [o for o in page.ops if o["space"] == "site"]
    sheet_ops = [o for o in page.ops if o["space"] != "site"]
    _emit_ops(site_ops, doc.modelspace(), to_feet, ft_per_in / 72.0, 0.25 * ft_per_in / max(mag, 0.01))
    _emit_dimensions(doc.modelspace(), page.dimensions, to_feet, ft_per_in / max(mag, 0.01))

    factor = mag / 72.0
    _emit_ops(sheet_ops, layout, lambda p: (p[0] * factor, p[1] * factor), factor, 0.25)
    _insert_title_block(layout, width_in, page.title, page.cad_number, page.title_meta)

    vp_center = ((ox + side_pt / 2.0) / 72.0 * mag, (oy + side_pt / 2.0) / 72.0 * mag)
    vp_size = (side_pt / 72.0 * mag, side_pt / 72.0 * mag)
    layout.add_viewport(
        center=vp_center,
        size=vp_size,
        view_center_point=(total_ft / 2.0, total_ft / 2.0),
        view_height=total_ft,
    )
    return _doc_bytes(doc)


COLUMNS = (("CIRCUIT", 3.6), ("BREAKER", 0.9), ("POLES", 0.7), ("STATUS", 1.1))
ROW_H = 0.26
TEXT_H = 0.10
NUMBER_W = 0.5


def _panel_dxf(data: PanelData) -> bytes:
    from permit_packets.core.panel_schedule import FIELD_VERIFY, GRID_ROWS, ScheduleRow

    doc = _new_doc(1)
    msp = doc.modelspace()
    layout = _prepare_printable_layout(doc, 11.0, 8.5)

    def text(target, x: float, y: float, value: str, *, bold: bool = False, height: float = TEXT_H, layer: str = "E-PNLS-TEXT"):
        cleaned = _clean_text(str(value or ""))
        if not cleaned:
            return
        target.add_text(
            cleaned,
            height=height,
            dxfattribs={"layer": layer, "style": "LILOS-BOLD" if bold else "LILOS"},
        ).set_placement((x, y))

    def line(target, x1: float, y1: float, x2: float, y2: float):
        target.add_line((x1, y1), (x2, y2), dxfattribs={"layer": "E-PNLS-GRID"})

    y = 7.2
    text(msp, 0.6, y, "PANEL SCHEDULE", bold=True, height=0.18)
    y -= 0.35
    if data.header:
        x = 0.6
        for label, value in data.header:
            text(msp, x, y, label.upper(), height=0.07)
            text(msp, x, y - 0.15, value, bold=True, height=0.09)
            x += 1.8
        y -= 0.45
    for heading, rows in data.panels:
        text(msp, 0.6, y, heading, bold=True, height=0.12)
        y -= 0.25
        numbered = not data.entered
        effective_rows = list(rows)
        if numbered:
            blanks = [ScheduleRow("", "", 0, "") for _ in range(GRID_ROWS[data.landscape])]
            blanks[0] = ScheduleRow(FIELD_VERIFY, "", 0, "")
            effective_rows = [*effective_rows, *blanks]
        widths = ([NUMBER_W] if numbered else []) + [w for _, w in COLUMNS]
        heads = (["CKT"] if numbered else []) + [name for name, _ in COLUMNS]
        total_w = sum(widths)
        xs = [0.6 + sum(widths[:i]) for i in range(len(widths) + 1)]
        top = y
        for x_col, head in zip(xs, heads):
            text(msp, x_col + 0.05, y - 0.16, head, bold=True, height=0.08)
        y -= ROW_H
        line(msp, 0.6, y, 0.6 + total_w, y)
        for index, row in enumerate(effective_rows, start=1):
            values = (
                ([str(index)] if numbered else [])
                + [row.label, row.breaker, str(row.poles) if row.poles else "", row.status]
            )
            for x_col, value in zip(xs, values):
                text(msp, x_col + 0.05, y - 0.16, value, bold=row.status == "New", height=0.085)
            y -= ROW_H
            line(msp, 0.6, y, 0.6 + total_w, y)
        for x_col in xs:
            line(msp, x_col, top, x_col, y)
        line(msp, 0.6, top, 0.6 + total_w, top)
        y -= 0.4
    if data.spaces_note:
        text(msp, 0.6, y, data.spaces_note, height=0.09)

    _insert_title_block(layout, 11.0, "Panel Schedule", data.cad_number, data.title_meta)
    layout.add_viewport(
        center=(5.5, 4.75),
        size=(10.0, 6.2),
        view_center_point=(4.0, 4.2),
        view_height=7.5,
    )
    return _doc_bytes(doc)


def dxf_files(sink: CadSink, stem: str) -> dict[str, bytes]:
    """Return a mapping of DXF filename -> UTF-8 DXF bytes for every CAD-eligible sheet in the packet."""
    files: dict[str, bytes] = {}
    cad_index = 1
    first_meta: dict[str, str] = {}
    for page in sink.pages:
        if not first_meta and page.title_meta:
            first_meta = page.title_meta
        kind = SHEET_SLUGS.get(page.title)
        if not kind or kind == "panel-schedule":
            continue
        page.cad_number = cad_index
        cad_index += 1
        name = f"{stem}-{kind}.dxf"
        duplicate = 2
        while name in files:
            name = f"{stem}-{kind}-{duplicate}.dxf"
            duplicate += 1
        files[name] = _sheet_dxf(page, sink.magnification)
    if sink.panel_data is not None:
        if not sink.panel_data.title_meta and first_meta:
            sink.panel_data.title_meta = dict(first_meta)
        sink.panel_data.cad_number = cad_index
        files[f"{stem}-panel-schedule.dxf"] = _panel_dxf(sink.panel_data)
    return files


def zip_files(files: dict[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    return buffer.getvalue()
