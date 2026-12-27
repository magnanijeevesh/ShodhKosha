"""Start ShodhKosha. Run from the project folder with:  python -m shodhkosha"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import QApplication, QFileDialog, QInputDialog, QLineEdit, QMessageBox

from shodhkosha.app_settings import (
    AppSettings,
    AppSettingsStore,
    default_display_name,
    normalize_display_name,
)
from shodhkosha.library_database import LibraryDatabaseError, ReadOnlyLibraryError
from shodhkosha.library_lock import LockInfo
from shodhkosha.library_mcp_server import SERVE_COMMAND, run_server_command
from shodhkosha.library_session import LibrarySession, open_library_session
from shodhkosha.library_storage import default_library_directory
from shodhkosha.main_window import APPLICATION_NAME, MainWindow
from shodhkosha.markdown_converter import CONVERT_COMMAND, run_conversion_command
from shodhkosha.theme import LIGHT_THEME, apply_theme, normalize_theme_name


def _report_unexpected_error(exception_type, exception, exception_traceback) -> None:
    """Show unexpected errors in a dialog instead of closing the application."""
    if issubclass(exception_type, ReadOnlyLibraryError):
        QMessageBox.information(None, APPLICATION_NAME, str(exception))
        return
    details = "".join(traceback.format_exception(exception_type, exception, exception_traceback))
    if sys.stderr is not None:  # there is no console in the packaged .exe
        sys.stderr.write(details)
    message_box = QMessageBox(QMessageBox.Icon.Critical, APPLICATION_NAME,
                              f"Something went wrong:\n\n{exception}")
    message_box.setDetailedText(details)
    message_box.exec()


# ------------------------------------------------------------------ first run


def ask_display_name(current_name: str = "") -> Optional[str]:
    """Ask for the name other people see while this user edits a shared library."""
    name, accepted = QInputDialog.getText(
        None,
        APPLICATION_NAME,
        "Your name\n\nShown to anyone else who opens a shared library while you are "
        "editing it. No account or password is involved.",
        QLineEdit.EchoMode.Normal,
        current_name or default_display_name(),
    )
    if not accepted:
        return None
    try:
        return normalize_display_name(name)
    except ValueError:
        return default_display_name()


def _choose_folder(title: str, start_directory: str = "") -> Optional[Path]:
    folder = QFileDialog.getExistingDirectory(None, title, start_directory)
    return Path(folder) if folder else None


def _ask_first_library_directory() -> Optional[Path]:
    default_directory = default_library_directory()
    if (default_directory / "library.sqlite3").is_file():
        return default_directory  # an existing library from before this question existed
    message_box = QMessageBox(QMessageBox.Icon.Question, APPLICATION_NAME,
                              "Where should ShodhKosha keep your library?")
    message_box.setInformativeText(
        f"The default is {default_directory}.\n\n"
        "To share the library with a small group, choose a folder inside OneDrive, "
        "Dropbox or a network drive that everyone can reach. One person edits at a "
        "time; the others can read and search."
    )
    default_button = message_box.addButton("Use Default Folder", QMessageBox.ButtonRole.AcceptRole)
    choose_button = message_box.addButton("Choose Folder…", QMessageBox.ButtonRole.ActionRole)
    message_box.addButton(QMessageBox.StandardButton.Cancel)
    message_box.exec()
    clicked_button = message_box.clickedButton()
    if clicked_button is default_button:
        return default_directory
    if clicked_button is choose_button:
        return _choose_folder("Choose Library Folder", str(Path.home()))
    return None


def _resolve_library_directory(settings: AppSettings) -> Optional[Path]:
    """The library to open, asking the user when there is none or it is missing."""
    if not settings.has_library_directory:
        return _ask_first_library_directory()
    directory = Path(settings.library_directory)
    while not directory.is_dir():
        message_box = QMessageBox(QMessageBox.Icon.Warning, APPLICATION_NAME,
                                  "The library folder cannot be found.")
        message_box.setInformativeText(
            f"{directory}\n\nIf it is on OneDrive, Dropbox or a network drive, check "
            "that it is connected and synced, then try again."
        )
        retry_button = message_box.addButton("Try Again", QMessageBox.ButtonRole.AcceptRole)
        choose_button = message_box.addButton(
            "Choose Another Folder…", QMessageBox.ButtonRole.ActionRole
        )
        create_button = message_box.addButton("Create It", QMessageBox.ButtonRole.ActionRole)
        message_box.addButton(QMessageBox.StandardButton.Cancel)
        message_box.exec()
        clicked_button = message_box.clickedButton()
        if clicked_button is retry_button:
            continue
        if clicked_button is choose_button:
            chosen = _choose_folder("Choose Library Folder", str(directory.parent))
            if chosen is not None:
                directory = chosen
            continue
        if clicked_button is create_button:
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                QMessageBox.warning(None, APPLICATION_NAME, f"Could not create it:\n\n{error}")
            continue
        return None
    return directory


def _confirm_take_over(holder: LockInfo) -> bool:
    answer = QMessageBox.question(
        None,
        APPLICATION_NAME,
        f"{holder.description} started editing this library at "
        f"{holder.claimed_at.astimezone():%H:%M on %d %b}, but their copy of ShodhKosha "
        f"has not been heard from since {holder.heartbeat_at.astimezone():%H:%M on %d %b}."
        "\n\nThat usually means it closed unexpectedly or the computer went offline. "
        "Take over editing?\n\nChoose No to open the library read-only.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def _open_session(library_directory: Path, display_name: str) -> Optional[LibrarySession]:
    """Open the library (waiting a moment to confirm the lock), or explain why not."""
    try:
        return open_library_session(
            library_directory, display_name, confirm_take_over=_confirm_take_over
        )
    except (LibraryDatabaseError, OSError) as error:
        QMessageBox.critical(
            None,
            APPLICATION_NAME,
            f"The library could not be opened.\n\n{library_directory}\n\n{error}",
        )
        return None


# ------------------------------------------------------------------------ main


def main() -> int:
    if sys.argv[1:2] == [CONVERT_COMMAND] and len(sys.argv) == 4:
        return run_conversion_command(sys.argv[2], sys.argv[3])  # a helper process, no window
    if sys.argv[1:2] == [SERVE_COMMAND] and len(sys.argv) == 3:
        return run_server_command(sys.argv[2])

    application = QApplication(sys.argv)
    application.setApplicationName(APPLICATION_NAME)
    application.setOrganizationName(APPLICATION_NAME)
    sys.excepthook = _report_unexpected_error

    settings_store = AppSettingsStore()
    settings = settings_store.load()
    apply_theme(application, settings.theme or LIGHT_THEME)

    if not settings.has_display_name:
        display_name = ask_display_name()
        if display_name is None:
            return 0
        settings.display_name = display_name
        settings_store.save(settings)

    exit_code = 0
    while True:
        library_directory = _resolve_library_directory(settings)
        if library_directory is None:
            return exit_code
        if settings.library_directory != str(library_directory):
            settings.library_directory = str(library_directory)
            settings_store.save(settings)

        session = _open_session(library_directory, settings.display_name)
        if session is None:
            # Let the user pick another folder rather than quitting outright.
            chosen = _choose_folder("Choose Library Folder", str(library_directory.parent))
            if chosen is None:
                return 1
            settings.library_directory = str(chosen)
            settings_store.save(settings)
            continue

        if not settings.theme:
            # Libraries made before per-user settings kept the theme inside them.
            settings.theme = normalize_theme_name(session.database.get_setting("theme", LIGHT_THEME))
            settings_store.save(settings)
            apply_theme(application, settings.theme)

        window = MainWindow(session.database, session.storage, session=session,
                            settings_store=settings_store, app_settings=settings)
        window.show()
        exit_code = application.exec()
        request = window.reopen_request
        try:
            session.close(restore_from=request.restore_from if request else None)
        except (OSError, LibraryDatabaseError) as error:
            QMessageBox.warning(None, APPLICATION_NAME, f"The backup could not be restored:\n\n{error}")
        window.deleteLater()
        if request is None:
            return exit_code
        settings = settings_store.load()


if __name__ == "__main__":
    sys.exit(main())
