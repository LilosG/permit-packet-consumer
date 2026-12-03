"""Site photo sheets: the buyer's photos, four to a sheet, printed just before the Pre-Submittal Review.

The photos for the packet being built are set per request in SITE_PHOTOS (the app resolves them from storage).
build_document adds the sheets, and build_on_sheet adds the matching entries to the result's documents list,
so the pages and the downloadable files stay one-to-one.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from io import BytesIO

from reportlab.lib.utils import ImageReader
from reportlab.platypus import Flowable, Spacer, Table, TableStyle

REVIEW_TITLE = "Pre-Submittal Review"
REVIEW_STEM_SUFFIX = "-pre-submittal-review"
SHEET_TITLE = "Site Photos"
CONTINUED_SHEET_TITLE = "Site Photos (continued)"
DOC_STEM = "site-photos"
PER_SHEET = 4
GUTTER = 12.0
CAPTION_H = 40.0  # room under each photo for its label and a caption of up to two lines
SAFETY = 2.0  # points kept free so the grid never quite fills the frame


@dataclass(frozen=True)
class SitePhoto:
    """A finished photo (permit_packets/photos.py): a clean sRGB JPEG and the words printed under it."""

    jpeg: bytes
    width: int
    height: int
    label: str
    caption: str = ""


SITE_PHOTOS: ContextVar[tuple[SitePhoto, ...]] = ContextVar("site_photos", default=())


@contextmanager
def use_site_photos(photos: tuple[SitePhoto, ...]):
    token = SITE_PHOTOS.set(photos)
    try:
        yield photos
    finally:
        SITE_PHOTOS.reset(token)


def sheet_count(photo_count: int) -> int:
    return -(-photo_count // PER_SHEET)


def sheet_titles(photo_count: int) -> list[str]:
    return [SHEET_TITLE if index == 0 else CONTINUED_SHEET_TITLE for index in range(sheet_count(photo_count))]


DOC_TITLE = "Site photos"
CONTINUED_DOC_TITLE = "Site photos (continued)"


def documents(photo_count: int) -> list[dict[str, str]]:
    """The documents-list entries for the photo sheets, in packet order."""
    return [{"file_stem": DOC_STEM if index == 0 else f"{DOC_STEM}-{index + 1}",
             "title": DOC_TITLE if index == 0 else CONTINUED_DOC_TITLE}
            for index in range(sheet_count(photo_count))]


def insert_at(titles: list[str]) -> int | None:
    """Where the photo sheets go: just before the Pre-Submittal Review. None when the document has none."""
    return titles.index(REVIEW_TITLE) if REVIEW_TITLE in titles else None


def with_photo_documents(documents_list: list[dict[str, str]], photo_count: int) -> list[dict[str, str]]:
    """The packet's documents list with the photo sheets placed before the review, as build_document places them."""
    if not photo_count:
        return documents_list
    at = next((index for index, document in enumerate(documents_list)
               if document["file_stem"].endswith(REVIEW_STEM_SUFFIX)), None)
    if at is None:
        return documents_list
    return [*documents_list[:at], *documents(photo_count), *documents_list[at:]]


class _Photo(Flowable):
    """One photo scaled to fit its box without cropping, centred, with a hairline frame."""

    def __init__(self, photo: SitePhoto, width: float, height: float) -> None:
        super().__init__()
        self.photo = photo
        self.box_w = width
        self.box_h = height

    def wrap(self, available_width, available_height):
        return self.box_w, self.box_h

    def draw(self) -> None:
        from permit_packets.core.pdf_base import RULE

        scale = min(self.box_w / self.photo.width, self.box_h / self.photo.height)
        w, h = self.photo.width * scale, self.photo.height * scale
        x, y = (self.box_w - w) / 2, 0.0  # on the bottom edge, so the label sits right under the photo
        self.canv.drawImage(ImageReader(BytesIO(self.photo.jpeg)), x, y, w, h)
        self.canv.setStrokeColor(RULE)
        self.canv.setLineWidth(0.5)
        self.canv.rect(x, y, w, h)


def sections(photos: tuple[SitePhoto, ...], content_w: float, content_h: float) -> list[list]:
    """One section (sheet) per four photos, in a 2 x 2 grid that fills the sheet's content area."""
    from permit_packets.core.pdf_base import CELL, CELL_BOLD, H1, SMALL, _p

    head_h = 46.0
    cell_w = (content_w - GUTTER) / 2
    cell_h = (content_h - head_h - GUTTER - SAFETY) / 2
    photo_h = cell_h - CAPTION_H
    out: list[list] = []
    for start in range(0, len(photos), PER_SHEET):
        chunk = photos[start:start + PER_SHEET]
        cells = []
        for offset, photo in enumerate(chunk, start=start + 1):
            words = [_p(f"Photo {offset}: {photo.label}", CELL_BOLD)]
            if photo.caption:
                words.append(_p(photo.caption, CELL))
            cells.append([_Photo(photo, cell_w, photo_h), *words])
        cells += [""] * (PER_SHEET - len(cells))
        grid = Table([cells[0:2], cells[2:4]], colWidths=[cell_w + GUTTER, cell_w],
                     rowHeights=[cell_h + GUTTER, cell_h],
                     style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                       ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                       ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        heading = SHEET_TITLE if start == 0 else CONTINUED_SHEET_TITLE
        out.append([_p(heading, H1), _p("Photos of the existing conditions at the property, provided by the applicant.",
                                        SMALL), Spacer(1, head_h - 34), grid])
    return out
