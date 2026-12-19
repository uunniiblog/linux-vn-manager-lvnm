import re
import config
import shiboken6
from ui.gamepad.hints import hint, METADATA_SEARCHING

# Searches and downloads still running after their page closed; kept so Qt does not destroy a running thread.
running_workers = set()

class MetadataSearchMixin:
    """
    "VNDB / SteamGridDB ID" row for gamepad settings panels. Its text page has Cancel / Search / Save: Search looks the
    text up (a title, or an ID which is used directly) with the provider picked in Name autocomplete.
    """

    def _init_metadata_search(self):
        """Set up the search state."""
        self._search_worker = None
        self.search_term = ""
        self.searching = False

    def _search_source(self):
        """Return the provider picked for name autocomplete (vndb or sgdb), or empty when disabled."""
        source = self.settings.get(config.USER_CONF_NAME_AUTOCOMPLETE, "vndb")
        return source if source in ("vndb", "sgdb") else ""

    def _metadata_title(self):
        """Title shared by the metadata row and its text page."""
        return self.tr("VNDB / SteamGridDB ID")

    def _metadata_row(self):
        """Build the settings row that shows the metadata ID and opens the search page."""
        description = ""
        if self._search_source():
            site = "VNDB" if self._search_source() == "vndb" else "SteamGridDB"
            description = self.tr("Search {0} by title, or type an ID and save it.").format(site)
        return self._row("text", self._metadata_title(), lambda: self.tr("Searching…") if self.searching else self.card.vndb,
                         self._edit_metadata, enabled=lambda: not self.searching, description=description)

    def _search_hints(self):
        """Controller hints shown while a search is running."""
        return hint(METADATA_SEARCHING) if self.searching and self._search_page_open() else ""

    def _search_page_open(self):
        """Whether the metadata text page is the visible view."""
        return self.view_stack.currentWidget() is self.text_page and self.text_title.text() == self._metadata_title()

    def _edit_metadata(self, value=None):
        """Open the text page with Search and Save, or only Save when no provider is set."""
        if value is None:
            value = self.card.vndb or self.search_term or self.card.name
        def save(text):
            self._metadata_chosen("", text)
        if not self._search_source():
            self._edit_text(self._metadata_title(), value, save)
            return
        self._edit_text(self._metadata_title(), value, self._search, confirm_label=self.tr("Search"), keep_open=True, alt_label=self.tr("Save"), alt_apply=save)

    def _is_metadata_id(self, text):
        """Whether the text is already a VNDB or SteamGridDB ID."""
        pattern = r"v\d+" if self._search_source() == "vndb" else r"sgdb:?\d+"
        return re.fullmatch(pattern, text, re.IGNORECASE) is not None

    def _search(self, term):
        """Start a background search for the term, or use it directly if it is already an ID."""
        term = term.strip()
        if self.searching or not term:
            return
        if self._is_metadata_id(term):
            # Already an ID: nothing to look up.
            self._close_overlay()
            self._metadata_chosen("", term)
            return
        self.search_term = term
        source = self._search_source()
        if source == "vndb":
            from vndb_manager import VndbSearchWorker
            worker = VndbSearchWorker(term)
            worker.results_ready.connect(lambda _term, results, _more: self._deliver("vndb", results))
        else:
            from ui.sgdb_autocomplete import SgdbAutocompleteWorker
            worker = SgdbAutocompleteWorker(term)
            worker.results_ready.connect(lambda _term, results: self._deliver("sgdb", results))
        worker.finished.connect(lambda: self._worker_done(worker))
        running_workers.add(worker)
        self._search_worker = worker
        self.searching = True
        self._set_search_busy(True)
        worker.start()

    def _deliver(self, source, results):
        """Show the results if the panel still exists."""
        if shiboken6.isValid(self):
            self._show_results(source, results)

    def _worker_done(self, worker):
        """Release the finished worker and reset the search state."""
        running_workers.discard(worker)
        worker.deleteLater()
        if shiboken6.isValid(self):
            self._search_finished()

    def _set_search_busy(self, busy):
        """Toggle the text page between its loading and editable states."""
        if not self._search_page_open():
            return
        self.text_spinner.set_running(busy)
        button = self.text_confirm_button
        button.setText(self.tr("Searching…") if busy else self.tr("Search"))
        button.setEnabled(not busy)
        self.text_alt_button.setEnabled(not busy)
        self.text_edit.setReadOnly(busy)
        self.hints_changed.emit()

    def _search_finished(self):
        """Stop the loading spinner and reenable the text page."""
        self.searching = False
        self._set_search_busy(False)
        self.text_spinner.stop()
        self.text_confirm_button.setEnabled(True)
        self.text_alt_button.setEnabled(True)
        self.text_edit.setReadOnly(False)
        self._refresh_rows()

    def _show_results(self, source, results):
        """Replace the search page with a list of results, or a no results page."""
        # Results only replace the search page; if it was closed with B meanwhile they are dropped.
        if not self._search_page_open():
            return
        search_again = (self.tr("Search again with another title…"), "\0again")
        if not results:
            title = self.tr("No results for \"{0}\"").format(self.search_term)
            self._show_choice(title, [search_again, (self.tr("Back"), None)], "\0again", self._result_chosen)
            return
        options = []
        for result in results:
            if source == "vndb":
                released = result.get("released") or ""
                label = f"{result.get('title', '')}  ·  {result.get('id', '')}" + (f"  ·  {released}" if released else "")
                options.append((label, (result.get("title", ""), result.get("id", "")), result.get("local_temp_path", "")))
            else:
                label = f"{result.get('name', '')}  ·  sgdb{result.get('id')}"
                options.append((label, (result.get("name", ""), f"sgdb{result.get('id')}"), result.get("local_temp_path", "")))
        options.append(search_again)
        self._show_choice(self.tr("Results for \"{0}\"").format(self.search_term), options, None, self._result_chosen)

    def _result_chosen(self, value):
        """Apply the chosen result, or reopen the search page to try another title."""
        if value == "\0again":
            self._edit_metadata(self.search_term)
        elif value:
            self._metadata_chosen(*value)
