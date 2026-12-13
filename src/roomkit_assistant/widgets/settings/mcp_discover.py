"""A local selection and explicit searches of the public MCP Registry."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from threading import Event

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant.mcp_bundle import BundleError
from roomkit_assistant.mcp_bundle_install import Preview
from roomkit_assistant.mcp_picks import PICKS
from roomkit_assistant.mcp_registry import Listing, RegistryClient, RegistryError, Results, Source
from roomkit_assistant.widgets.settings.catalog_controls import CatalogRow, mark_dividers
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.search import normalized


def _button(text: str, *, primary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setAutoDefault(False)
    if primary:
        button.setObjectName("settingsPrimary")
    return button


def _prefer_pick(entry: Listing) -> Listing:
    """Prefer a known endpoint, e.g. Linear read-only, only on an exact match."""
    for pick in PICKS:
        preferred = pick.sources[0]
        if entry.name == pick.name:
            for source in entry.sources:
                if (source.transport, source.url) == (preferred.transport, preferred.url):
                    rest = tuple(s for s in entry.sources if s != source)
                    return replace(entry, sources=(replace(source, auth=preferred.auth), *rest))
    return entry


class DiscoverServers(QWidget):
    manage = Signal(int)
    remote_added = Signal(object)
    bundle_ready = Signal(object, str)
    _finished = Signal(object, object)

    def __init__(self, servers: list[dict]) -> None:
        super().__init__()
        self.client = RegistryClient()
        self.servers = servers
        self._pending: Event | None = None
        self._selected: Listing | None = None
        self._results: dict[str, Listing] = {}
        self._cursor = ""
        self._skipped = 0
        self._finished.connect(self._completed, Qt.QueuedConnection)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.browser = QWidget()
        layout.addWidget(self.browser)
        body = QVBoxLayout(self.browser)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        tools = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setAccessibleName("Find an MCP server")
        self.search.setPlaceholderText("Find an app or use case…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(100)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._search)
        tools.addWidget(self.search, 1)
        self.lookup = _button("Search registry")
        self.lookup.clicked.connect(lambda: self._search())
        tools.addWidget(self.lookup)
        body.addLayout(tools)
        body.addWidget(
            label(
                "Typing filters RoomKit picks on this device. Search registry sends your search "
                "to the official MCP Registry to find more servers by name.",
                "settingsHint",
            )
        )
        self.feedback = FeedbackLabel()
        body.addWidget(self.feedback)
        self.container = QVBoxLayout()
        self.container.setSpacing(14)
        body.addLayout(self.container)
        self.more = _button("Load more")
        self.more.clicked.connect(lambda: self._search(self._cursor))
        body.addWidget(self.more, 0, Qt.AlignHCenter)

        self.details = QWidget()
        layout.addWidget(self.details)
        review = QVBoxLayout(self.details)
        review.setContentsMargins(0, 0, 0, 0)
        review.setSpacing(16)
        back = navigation_link("← Back to Discover")
        back.clicked.connect(self.browse)
        review.addWidget(back, 0, Qt.AlignLeft)
        card = SettingsSection("Review server")
        card.content.setContentsMargins(18, 16, 18, 16)
        card.content.setSpacing(10)
        self.title = label("", "settingsRowTitle")
        self.origin = label("", "settingsHint")
        self.description = label("", "settingsDescription")
        self.options = QComboBox()
        self.options.setAccessibleName("Connection or download")
        self.options.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.options.currentIndexChanged.connect(self._source_changed)
        # Long release names and endpoints must remain visible and copyable, even
        # when an individual path segment is wider than the Settings panel.
        self.destination = QPlainTextEdit()
        self.destination.setAccessibleName("Server or bundle URL")
        self.destination.setReadOnly(True)
        self.destination.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.destination.setFixedHeight(self.destination.fontMetrics().lineSpacing() * 3 + 14)
        self.notice = label("", "settingsHint")
        for widget in (self.title, self.origin, self.description, self.notice):
            widget.setTextFormat(Qt.PlainText)
            widget.setTextInteractionFlags(Qt.TextSelectableByMouse)
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        for field in (
            self.title,
            self.origin,
            self.description,
            self.options,
            self.destination,
            self.notice,
        ):
            card.content.addWidget(field)
        review.addWidget(card)
        self.status = FeedbackLabel()
        review.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = _button("Cancel")
        cancel.clicked.connect(self.browse)
        self.confirm = _button("Add server", primary=True)
        self.confirm.clicked.connect(self._prepare)
        for button in (cancel, self.confirm):
            button.setMinimumWidth(134)
            actions.addWidget(button)
        review.addLayout(actions)
        self.details.hide()
        self.more.hide()
        self.lookup.setEnabled(False)

    def cancel(self) -> None:
        if self._pending:
            self._pending.set()
            self._pending = None
            if self._selected:
                self._source_changed()
            else:
                self.feedback.setText("")
                self.lookup.setEnabled(len(self.search.text().strip()) >= 2)
                self.more.setVisible(bool(self._cursor))

    def hideEvent(self, event) -> None:  # noqa: N802
        self.cancel()
        super().hideEvent(event)

    def browse(self) -> None:
        self.cancel()
        self._selected = None
        self.details.hide()
        self.browser.show()
        self.lookup.setEnabled(len(self.search.text().strip()) >= 2)
        self.more.setVisible(bool(self._cursor))
        self._render()

    def _filter(self) -> None:
        self._results.clear()
        self._cursor = ""
        self._skipped = 0
        self.feedback.setText("")
        self.browse()

    def _search(self, cursor: str = "") -> None:
        query = self.search.text().strip()
        if len(query) < 2 or self._pending:
            return
        if not cursor:
            self._results.clear()
            self._cursor = ""
            self._skipped = 0
        self.feedback.set_status("Searching the MCP Registry…")
        if not cursor:
            self._render()
        self.lookup.setEnabled(False)
        self.more.hide()
        self._run(lambda stop: self.client.search(query, cursor, stop))

    def _run(self, action: Callable[[Event], object]) -> None:
        self.cancel()
        stop = Event()
        self._pending = stop

        def work() -> None:
            try:
                result = action(stop)
            except (RegistryError, BundleError) as exc:
                result = str(exc)
            except Exception:
                result = "Cannot process this registry response. Try again."
            if not stop.is_set() and isValid(self):
                self._finished.emit(stop, result)

        QThreadPool.globalInstance().start(work)

    def _completed(self, stop: Event, result: object) -> None:
        if stop is not self._pending or stop.is_set() or not self.isVisible():
            return
        self._pending = None
        self.lookup.setEnabled(True)
        self.options.setEnabled(True)
        self.confirm.setEnabled(True)
        if isinstance(result, Results):
            for entry in result.listings:
                self._results[entry.name] = _prefer_pick(entry)
            self._skipped += result.skipped
            self._cursor = result.cursor
            self.more.setVisible(bool(self._cursor))
            message = (
                "Showing HTTPS servers and compatible bundles only."
                if self._results
                else "No supported servers found on this page."
            )
            if self._skipped:
                message += f" {self._skipped} entries filtered out."
            self.feedback.set_status(message)
            self._render()
        elif isinstance(result, Preview) and self._selected:
            self.bundle_ready.emit(result, self._selected.name)
        elif isinstance(result, dict):
            self.remote_added.emit(result)
        elif self._selected:
            self.status.set_status(str(result), "error")
        else:
            self.feedback.set_status(str(result), "error")
            self.more.setVisible(bool(self._cursor))

    def _render(self) -> None:
        while item := self.container.takeAt(0):
            child = item.widget()
            if child:
                child.hide()
                child.deleteLater()
        words = normalized(self.search.text()).split()
        picks = [
            p
            for p in PICKS
            if p.name not in self._results
            and all(
                word in normalized(f"{p.title} {p.name} {p.example} {p.keywords}")
                for word in words
            )
        ]
        self._section("RoomKit picks", picks)
        self._section("MCP Registry", list(self._results.values()))
        if not picks and not self._results and not self.feedback.text():
            self.container.addWidget(
                label("No matching picks. Search the registry by server name.", "settingsHint")
            )

    def _section(self, heading: str, items: list[Listing]) -> None:
        if not items:
            return
        self.container.addWidget(label(heading, "settingsSectionTitle"))
        card = QFrame()
        card.setObjectName("settingsCard")
        rows = QVBoxLayout(card)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        widgets = []
        for item in items:
            row = CatalogRow(icon="plug")
            existing = item.existing(self.servers)
            local = item.sources[0].local
            status = "Added" if existing >= 0 else ("Local" if local else "Online")
            detail = f"“{item.example}”" if item.example else item.name
            row.set_summary(item.title, detail, status, "active" if existing >= 0 else "neutral")
            action = "Manage" if existing >= 0 else ("Install…" if local else "Connect…")
            row.manage.setText(action)
            row.manage.setAccessibleName(f"{action} {item.title}")
            row.manage.clicked.connect(lambda _checked=False, entry=item: self._open(entry))
            rows.addWidget(row)
            widgets.append(row)
        mark_dividers(widgets)
        self.container.addWidget(card)

    def _open(self, entry: Listing) -> None:
        self.cancel()
        existing = entry.existing(self.servers)
        if existing >= 0:
            self.manage.emit(existing)
            return
        self._selected = entry
        self.browser.hide()
        self.details.show()
        self.title.setText(entry.title + (f" · {entry.version}" if entry.version else ""))
        self.origin.setText(
            ("RoomKit pick" if entry.example else "MCP Registry") + " · " + entry.name
        )
        self.description.setText(" ".join(filter(None, [entry.example, entry.description])))
        self.options.clear()
        self.options.addItems([s.label for s in entry.sources])
        self.options.setVisible(len(entry.sources) > 1)
        self._source_changed()

    def _source(self) -> Source:
        assert self._selected is not None
        return self._selected.sources[self.options.currentIndex()]

    def _source_changed(self) -> None:
        if not self._selected or self.options.currentIndex() < 0:
            return
        source = self._source()
        self.destination.setPlainText(source.url)
        self.options.setEnabled(True)
        self.confirm.setEnabled(True)
        self.status.setText("")
        if source.local:
            self.confirm.setText("Download && review")
            self.notice.setText(
                "RoomKit will check the download against its published SHA-256 before "
                "showing the installation preview. Only install code you trust."
            )
        else:
            self.confirm.setText("Add server")
            mode = {"bearer": "API token", "oauth2": "OAuth 2.0"}.get(
                source.auth, "Choose authentication in Settings if needed"
            )
            self.notice.setText(
                f"{mode}. Check the provider address before sharing credentials. "
                "The server will be added disabled. You can configure access and enable it next."
            )

    def _prepare(self) -> None:
        if self._selected is None or self._pending:
            return
        listing, source = self._selected, self._source()
        self.options.setEnabled(False)
        self.confirm.setEnabled(False)
        self.status.set_status(
            "Downloading and checking bundle…" if source.local else "Checking server address…"
        )
        self._run(lambda stop: self.client.prepare(listing, source, stop))
