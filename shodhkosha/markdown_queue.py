"""Converts papers to Markdown in the background, one separate process at a time."""

from __future__ import annotations

import os
import tempfile
import uuid
from collections import deque
from pathlib import Path
from typing import Iterable, Optional

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal

from shodhkosha.library_database import LibraryDatabase, RecordNotFoundError
from shodhkosha.markdown_converter import conversion_program, read_conversion_result
from shodhkosha.markdown_library import MarkdownLibrary

_TIME_LIMIT_MILLISECONDS = 15 * 60 * 1000


class MarkdownQueue(QObject):
    paper_converted = pyqtSignal(int)
    indicator_changed = pyqtSignal(str)  # short, persistent text; "" when idle
    message_reported = pyqtSignal(str)

    def __init__(
        self,
        database: LibraryDatabase,
        markdown_library: MarkdownLibrary,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._database = database
        self._markdown_library = markdown_library
        self._pending_paper_ids: deque[int] = deque()
        self._paper_id: Optional[int] = None
        self._pdf_path = ""
        self._output_path: Optional[Path] = None
        self._process: Optional[QProcess] = None
        self._counts = {"ready": 0, "needs_ocr": 0, "failed": 0}
        self._time_limit = QTimer(self)
        self._time_limit.setSingleShot(True)
        self._time_limit.setInterval(_TIME_LIMIT_MILLISECONDS)
        self._time_limit.timeout.connect(self._kill_process)

    @property
    def is_busy(self) -> bool:
        return self._process is not None

    def enqueue(self, paper_ids: Iterable[int]) -> None:
        for paper_id in paper_ids:
            if paper_id != self._paper_id and paper_id not in self._pending_paper_ids:
                self._pending_paper_ids.append(paper_id)
        if self._process is None:
            self._start_next()
        else:
            self._update_indicator()

    def stop(self) -> None:
        """Forget the waiting papers and abandon the current one."""
        self._pending_paper_ids.clear()
        self._discard_process()
        self._counts = dict.fromkeys(self._counts, 0)
        self.indicator_changed.emit("")

    def _update_indicator(self) -> None:
        waiting = len(self._pending_paper_ids)
        self.indicator_changed.emit(
            "Converting to Markdown" + (f" ({waiting} more waiting)" if waiting else "")
        )

    def _start_next(self) -> None:
        while self._pending_paper_ids and not self._database.read_only:
            paper_id = self._pending_paper_ids.popleft()
            try:
                paper = self._database.get_paper(paper_id)
            except RecordNotFoundError:
                continue
            if not paper.has_pdf:
                continue
            self._paper_id = paper_id
            self._pdf_path = paper.file_path
            self._output_path = (
                Path(tempfile.gettempdir()) / f"shodhkosha_markdown_{uuid.uuid4().hex}.json"
            )
            process = QProcess(self)
            # The package must be found whatever folder the application was started from.
            environment = QProcessEnvironment.systemEnvironment()
            package_root = str(Path(__file__).resolve().parents[1])
            inherited = environment.value("PYTHONPATH", "")
            environment.insert(
                "PYTHONPATH", os.pathsep.join(part for part in (package_root, inherited) if part)
            )
            process.setProcessEnvironment(environment)
            process.setStandardOutputFile(QProcess.nullDevice())
            process.setStandardErrorFile(QProcess.nullDevice())
            process.finished.connect(self._on_finished)
            process.errorOccurred.connect(self._on_error)
            self._process = process
            self._update_indicator()
            self._time_limit.start()
            program, arguments = conversion_program(self._pdf_path, str(self._output_path))
            process.start(program, arguments)
            return
        self._pending_paper_ids.clear()
        self.indicator_changed.emit("")
        self._report_counts()

    def _report_counts(self) -> None:
        counts, self._counts = self._counts, dict.fromkeys(self._counts, 0)
        parts = []
        if counts["ready"]:
            noun = "paper" if counts["ready"] == 1 else "papers"
            parts.append(f"{counts['ready']} {noun} converted to Markdown")
        if counts["needs_ocr"]:
            parts.append(f"{counts['needs_ocr']} need OCR first")
        if counts["failed"]:
            parts.append(f"{counts['failed']} could not be converted")
        if parts:
            self.message_reported.emit(" \u00b7 ".join(parts))

    def _on_error(self, error: QProcess.ProcessError) -> None:
        # Any other error is followed by finished(), which handles it.
        if error == QProcess.ProcessError.FailedToStart:
            self._on_finished()

    def _on_finished(self, *_: object) -> None:
        paper_id, output_path = self._paper_id, self._output_path
        if paper_id is None or output_path is None:
            return
        pages, reason = read_conversion_result(output_path)
        self._discard_process()
        if not self._database.read_only:
            self._store(paper_id, pages, reason)
        self._start_next()

    def _store(self, paper_id: int, pages: Optional[list[str]], reason: str) -> None:
        try:
            paper = self._database.get_paper(paper_id)
        except RecordNotFoundError:
            return  # removed while it was being converted
        if pages is None and paper.file_path != self._pdf_path:
            self._pending_paper_ids.append(paper_id)  # renamed just before it was read
            return
        status = "failed"
        if pages is not None:
            try:
                status = self._markdown_library.save(paper, pages).status
            except OSError as error:
                reason = str(error)
        if status == "failed":
            self._markdown_library.record_failure(paper_id, reason)
        self._counts[status] += 1
        self.paper_converted.emit(paper_id)

    def _kill_process(self) -> None:
        if self._process is not None:
            self._process.kill()

    def _discard_process(self) -> None:
        self._time_limit.stop()
        process, self._process = self._process, None
        self._paper_id = None
        if process is not None:
            process.finished.disconnect()
            process.errorOccurred.disconnect()
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(2000)
            process.deleteLater()
        output_path, self._output_path = self._output_path, None
        if output_path is not None:
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass

    def finish_background_work(self) -> None:
        """Call before the window closes."""
        self.stop()
