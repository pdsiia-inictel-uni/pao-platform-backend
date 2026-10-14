"""Report PDFs on disk: final, archived and waiting for confirmation.

    {APP_REPORTS_DIRECTORY}/{project}/{uuid}.pdf                    current report
    {APP_REPORTS_DIRECTORY}/{project}/{uuid}.{YYYYMMDD-HHMMSS}.pdf  replaced report
    {APP_REPORTS_DIRECTORY}/_previews/{token}.pdf + .json           unconfirmed preview

The folder is OUTSIDE the backend and the database stores the path relative to
it, so it can be moved without the reports getting lost.

None of these directories is served over HTTP directly: the pages of a preview
are delivered RENDERED as PNG by an endpoint that checks the project and the token.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from uuid import UUID, uuid4

from geoportal.reports.application.outbound_services import Preview, StoredReport
from geoportal.reports.domain.exceptions import ReportRejected
from geoportal.reports.domain.model.value_objects import PDF_MAGIC, is_pdf

log = logging.getLogger(__name__)

_BLOCK = 64 * 1024
_PREVIEWS = "_previews"


def _copy_pdf(content: BinaryIO, target: Path, limit: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    checked = False
    try:
        with target.open("wb") as output:
            while block := content.read(_BLOCK):
                if not checked:
                    if len(block) < len(PDF_MAGIC):
                        raise ReportRejected("report.too-small")
                    if not is_pdf(block):
                        raise ReportRejected("report.not-a-pdf")
                    checked = True
                total += len(block)
                if total > limit:
                    raise ReportRejected("report.too-large")
                digest.update(block)
                output.write(block)
        if total == 0:
            raise ReportRejected("report.empty")
        return digest.hexdigest(), total
    except BaseException:
        target.unlink(missing_ok=True)
        raise


class DiskReportStorage:
    """Implements `ReportStorage`."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()
        (self.directory / _PREVIEWS).mkdir(parents=True, exist_ok=True)
        log.info("Reports directory: %s", self.directory)

    def _folder(self, project_id: int) -> Path:
        folder = self.directory / str(int(project_id))
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def save(self, project_id: int, report_id: UUID, content: BinaryIO,
             limit_bytes: int) -> StoredReport:
        folder = self._folder(project_id)
        partial = folder / f"{report_id}.pdf.partial"
        sha, total = _copy_pdf(content, partial, limit_bytes)
        target = folder / f"{report_id}.pdf"
        partial.replace(target)
        return StoredReport(target, sha, total)

    def relative(self, path: Path) -> str:
        """Path stored in the database: relative to the reports directory
        («4/uuid.pdf»). So the folder can move —to another disk, to another
        server— without the registered reports getting lost."""
        return path.resolve().relative_to(self.directory).as_posix()

    def absolute(self, relative: str) -> Path:
        """Resolves a stored path, confined to the reports directory."""
        path = (self.directory / relative).resolve()
        if not path.is_relative_to(self.directory):
            raise PermissionError(f"report path outside the directory: {relative}")
        return path

    def path_of(self, project_id: int, report_id: UUID) -> Path | None:
        path = self.directory / str(int(project_id)) / f"{report_id}.pdf"
        return path if path.is_file() else None

    def archive(self, project_id: int, report_id: UUID) -> Path | None:
        current = self.path_of(project_id, report_id)
        if current is None:
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        archived = current.with_name(f"{report_id}.{stamp}.pdf")
        current.replace(archived)
        log.info("Previous report archived as %s", archived.name)
        return archived

    def delete(self, project_id: int, report_id: UUID) -> None:
        path = self.path_of(project_id, report_id)
        if path is not None:
            path.unlink(missing_ok=True)

    # --- preview ------------------------------------------------------------------
    def _preview_paths(self, token: UUID) -> tuple[Path, Path]:
        base = self.directory / _PREVIEWS / str(token)
        return base.with_suffix(".pdf"), base.with_suffix(".json")

    def save_preview(self, project_id: int, content: BinaryIO, original_name: str,
                     limit_bytes: int) -> Preview:
        token = uuid4()
        pdf, _ = self._preview_paths(token)
        sha, total = _copy_pdf(content, pdf, limit_bytes)
        preview = Preview(token, project_id, pdf, original_name, sha, total,
                          datetime.now(timezone.utc), {})
        self.annotate_preview(preview)
        return preview

    def annotate_preview(self, preview: Preview) -> None:
        _, meta = self._preview_paths(preview.token)
        meta.write_text(json.dumps({
            "projectId": preview.project_id, "originalName": preview.original_name,
            "sha256": preview.sha256, "sizeBytes": preview.size_bytes,
            "createdAt": preview.created_at.isoformat(), "inspection": preview.inspection,
        }, ensure_ascii=False, default=str), encoding="utf-8")

    def preview(self, project_id: int, token: UUID) -> Preview | None:
        pdf, meta = self._preview_paths(token)
        if not pdf.is_file() or not meta.is_file():
            return None
        data = json.loads(meta.read_text(encoding="utf-8"))
        # A token of ANOTHER project is treated as non-existing.
        if data.get("projectId") != project_id:
            return None
        return Preview(token, project_id, pdf, data["originalName"], data["sha256"],
                       data["sizeBytes"], datetime.fromisoformat(data["createdAt"]),
                       data.get("inspection") or {})

    def promote_preview(self, preview: Preview, report_id: UUID) -> StoredReport:
        target = self._folder(preview.project_id) / f"{report_id}.pdf"
        preview.path.replace(target)
        self._delete_preview(preview.token)
        return StoredReport(target, preview.sha256, preview.size_bytes)

    def discard_preview(self, project_id: int, token: UUID) -> bool:
        if self.preview(project_id, token) is None:
            return False
        self._delete_preview(token)
        return True

    def _delete_preview(self, token: UUID) -> None:
        for path in self._preview_paths(token):
            path.unlink(missing_ok=True)
        for png in (self.directory / _PREVIEWS).glob(f"{token}.p*.png"):
            png.unlink(missing_ok=True)

    def purge_previews(self, older_than_minutes: int) -> int:
        limit = time.time() - older_than_minutes * 60
        purged = 0
        for meta in (self.directory / _PREVIEWS).glob("*.json"):
            try:
                if meta.stat().st_mtime < limit:
                    self._delete_preview(UUID(meta.stem))
                    purged += 1
            except (OSError, ValueError):
                continue
        return purged

    def delete_project(self, project_id: int) -> int:
        folder = self.directory / str(int(project_id))
        deleted = len(list(folder.glob("*.pdf"))) if folder.is_dir() else 0
        shutil.rmtree(folder, ignore_errors=True)
        # Unconfirmed previews of the same project.
        for meta in (self.directory / _PREVIEWS).glob("*.json"):
            try:
                if json.loads(meta.read_text(encoding="utf-8")).get("projectId") == project_id:
                    self._delete_preview(UUID(meta.stem))
                    deleted += 1
            except (OSError, ValueError):
                continue
        return deleted
