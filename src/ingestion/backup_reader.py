"""A stand-in for the usual PDF reader, for when Windows refuses to load its file.

It is docling's own pypdfium2 reader. By itself it joins numbers printed close together, which
loses them, so it is also given the place of each word, as read by PyMuPDF.
"""

import threading

import pymupdf
from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend, PyPdfiumPageBackend
from docling_core.types.doc import BoundingBox, CoordOrigin
from docling_core.types.doc.page import BoundingRectangle, TextCell

_reading = threading.Lock()  # PyMuPDF must not be used by two threads at once


def _words(page: pymupdf.Page) -> list[TextCell]:
    if page.rotation:
        return []  # the two readers use different coordinates; whole lines are used instead
    return [TextCell(index=n, text=text, orig=text, from_ocr=False,
                     rect=BoundingRectangle.from_bounding_box(BoundingBox(
                         l=left, t=top, r=right, b=bottom, coord_origin=CoordOrigin.TOPLEFT)))
            for n, (left, top, right, bottom, text, *_) in enumerate(page.get_text("words"))]


class _Page(PyPdfiumPageBackend):
    words: list[TextCell] = []

    def get_segmented_page(self):
        page = super().get_segmented_page()
        if page is not None and self.words and not page.has_words:
            page.word_cells, page.has_words = self.words, True
        return page


class BackupReader(PyPdfiumDocumentBackend):
    def load_page(self, page_no: int) -> PyPdfiumPageBackend:
        page = super().load_page(page_no)
        page.__class__ = _Page
        with _reading, pymupdf.open(self.path_or_stream) as document:
            page.words = _words(document[page_no])
        return page
