"""Indexing of a report for the semantic search."""

from __future__ import annotations

import logging
import time

from geoportal.knowledge.application.outbound_services import Embeddings, ReportSource, VectorIndex
from geoportal.knowledge.domain.services import Wording, build_fragments
from geoportal.shared.domain.figures import SPANISH

log = logging.getLogger(__name__)

_BATCH = 32

#: The reports are written in Spanish: so are their fragments.
REPORT_LANGUAGE = SPANISH


class IndexingProgress:
    """How far each running indexing is, by flight. In memory: it only matters while it runs."""

    def __init__(self) -> None:
        self._percent: dict[int, int] = {}

    def update(self, flight_id: int, done: int, total: int) -> None:
        # 100 is said by the READY state, once the fragments are stored.
        self._percent[flight_id] = min(99, done * 100 // max(total, 1))

    def finish(self, flight_id: int) -> None:
        self._percent.pop(flight_id, None)

    def percent(self, flight_id: int) -> int | None:
        return self._percent.get(flight_id)


class ReportIndexer:
    def __init__(self, source: ReportSource, embeddings: Embeddings, index: VectorIndex,
                 wording: Wording, progress: IndexingProgress) -> None:
        self._source = source
        self._progress = progress
        self._embeddings = embeddings
        self._index = index
        self._wording = wording

    def __call__(self, report_id: int, flight_id: int, project_id: int) -> None:
        """It does not propagate: it runs in the background."""
        start = time.monotonic()
        try:
            self._source.mark_index(report_id, "INDEXING")
            fragments = build_fragments(self._source.load(report_id), self._wording)
            vectors: list[list[float]] = []
            for i in range(0, len(fragments), _BATCH):
                self._progress.update(flight_id, i, len(fragments))
                vectors += self._embeddings.of_documents(fragments[i:i + _BATCH])
            self._progress.update(flight_id, len(fragments), len(fragments))
            self._index.replace(report_id, flight_id, project_id, fragments, vectors)
            self._source.mark_index(report_id, "READY", fragments=len(fragments))
            log.info("Report %s indexed: %d fragments in %.1f s", report_id, len(fragments),
                     time.monotonic() - start)
        except Exception as exc:  # noqa: BLE001
            log.exception("Report %s could not be indexed", report_id)
            try:
                self._source.mark_index(report_id, "FAILED", f"{type(exc).__name__}: {exc}"[:1000])
            except Exception:  # noqa: BLE001
                log.exception("Besides, the indexing failure could not be recorded")
        finally:
            self._progress.finish(flight_id)
