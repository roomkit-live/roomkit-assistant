"""Installed skills with local filtering and explicit enabled states."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.widgets.settings.catalog_controls import (
    CatalogNotice,
    EmptyState,
    mark_dividers,
)
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, label
from roomkit_assistant.widgets.settings.search import normalized
from roomkit_assistant.widgets.settings.skills.widgets import SkillCard


class MySkillsTab(QWidget):
    def __init__(
        self, *, on_skill_toggled, on_refresh, on_add_source, on_browse_marketplace, parent=None
    ) -> None:
        super().__init__(parent)
        self._cb_skill_toggled = on_skill_toggled
        self._cards: list[SkillCard] = []
        self._has_sources = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        heading = QHBoxLayout()
        heading.addWidget(label("Agent skills", "settingsSectionTitle"), 1)
        self.browse_marketplace = QPushButton("Browse skills.sh")
        self.browse_marketplace.setObjectName("settingsPrimary")
        self.browse_marketplace.setAutoDefault(False)
        self.browse_marketplace.clicked.connect(on_browse_marketplace)
        heading.addWidget(self.browse_marketplace)
        self.add_source = QPushButton("+ Add skill source")
        self.add_source.setAutoDefault(False)
        self.add_source.clicked.connect(on_add_source)
        heading.addWidget(self.add_source)
        layout.addLayout(heading)
        layout.addWidget(
            label("Reusable instructions for tasks your assistant performs.", "settingsHint")
        )
        self._feedback = FeedbackLabel()
        layout.addWidget(self._feedback)
        self._filters = QWidget()
        search_row = QHBoxLayout(self._filters)
        search_row.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find an installed skill…")
        self.search.setAccessibleName("Find an installed skill")
        self.search.setClearButtonEnabled(True)
        search_row.addWidget(self.search, 1)
        self.availability = QComboBox()
        self.availability.setAccessibleName("Skill activation status")
        for title, value in (("All skills", ""), ("Enabled", "enabled"), ("Disabled", "disabled")):
            self.availability.addItem(title, value)
        search_row.addWidget(self.availability)
        layout.addWidget(self._filters)
        self._summary_row = QWidget()
        summary_row = QHBoxLayout(self._summary_row)
        summary_row.setContentsMargins(0, 0, 0, 0)
        self.summary = label("", "settingsHint")
        summary_row.addWidget(self.summary, 1)
        self.refresh_button = QPushButton("Refresh skills")
        self.refresh_button.setAutoDefault(False)
        self.refresh_button.clicked.connect(on_refresh)
        summary_row.addWidget(self.refresh_button)
        layout.addWidget(self._summary_row)
        self.empty = EmptyState(
            "No skills found",
            "Add a local source or a Git repository to discover skills.",
            "+ Add skill source",
            "sparkles",
        )
        self.empty.activated.connect(on_add_source)
        layout.addWidget(self.empty)
        self.no_matches = label(
            "No matching skills. Clear the search or change the filter.", "settingsHint"
        )
        layout.addWidget(self.no_matches)
        self._container = QFrame()
        self._container.setObjectName("settingsCard")
        self._flow = QVBoxLayout(self._container)
        self._flow.setContentsMargins(0, 0, 0, 0)
        self._flow.setSpacing(0)
        layout.addWidget(self._container)
        layout.addWidget(
            CatalogNotice(
                "Skills supply instructions. "
                "Enabling a skill does not grant a connection or install a model. "
                "A custom agent profile also needs the skill selected under its Tools.",
            )
        )
        self.search.textChanged.connect(self._filter)
        self.availability.currentIndexChanged.connect(self._filter)

    def refresh(
        self, sources: list[dict], enabled: set[str], *, added: dict | None = None
    ) -> None:
        self._has_sources = bool(sources)
        while self._flow.count():
            item = self._flow.takeAt(0)
            widget = item.widget() if item else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._cards.clear()
        self._feedback.set_status("")
        try:
            from roomkit_assistant.skill_manager import discover_all_skills

            if added is None:
                skills = discover_all_skills(sources)
            else:
                self.search.clear()
                self.availability.setCurrentIndex(0)
                skills = discover_all_skills([added])
                count = len(skills)
                message = f"Source “{added['label']}” added. "
                if count == 1:
                    name = skills[0][0].name
                    message += (
                        f"{name} is already enabled."
                        if name in enabled
                        else f"Turn on {name} below to use it in new conversations."
                    )
                elif count:
                    message += f"Found {count} skills. Choose which to enable below."
                else:
                    message += "No skills found. Check the SKILL.md files and refresh."
                self._feedback.set_status(message, "success" if count else "warning")
                skills += discover_all_skills([s for s in sources if s is not added])
        except Exception as exc:
            skills = []
            self._feedback.set_status(f"Could not read skills: {exc}", "error")
        for meta, _path, source in skills:
            card = SkillCard(
                name=meta.name,
                description=meta.description,
                source_label=source,
                checked=meta.name in enabled,
            )
            if card.checkbox is not None:
                card.checkbox.toggled.connect(
                    lambda checked, n=meta.name: self._toggled(n, checked)
                )
            self._flow.addWidget(card)
            self._cards.append(card)
        self._filter()
        if added is not None:
            # Wait for the dialog to close and the new rows to get their geometry.
            QTimer.singleShot(0, self._reveal_added)

    def _reveal_added(self) -> None:
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None and self._feedback.isVisible():
            parent.ensureWidgetVisible(self._feedback, 16, 24)

    def _toggled(self, name: str, enabled: bool) -> None:
        self._feedback.set_status("")
        self._cb_skill_toggled(name, enabled)
        self._filter()

    def _filter(self) -> None:
        words = normalized(self.search.text()).split()
        state = self.availability.currentData()
        visible = 0
        enabled = 0
        for card in self._cards:
            checked = card.checkbox is not None and card.checkbox.isChecked()
            matches = all(word in normalized(card.name) for word in words) and (
                not state or checked == (state == "enabled")
            )
            card.setVisible(matches)
            visible += matches
            enabled += checked
        self.summary.setText(
            f"{visible} skill{'s' if visible != 1 else ''} shown · {enabled} enabled"
        )
        populated = bool(self._cards)
        self.empty.description.setText(
            "Check that each skill has a SKILL.md file, then refresh skills."
            if self._has_sources
            else "Add a local source or a Git repository to discover skills."
        )
        self.empty.setVisible(not populated)
        self.no_matches.setVisible(populated and visible == 0)
        self._container.setVisible(visible > 0)
        self._filters.setVisible(populated)
        self._summary_row.setVisible(populated or self._has_sources)
        self.add_source.setVisible(populated)
        mark_dividers(self._cards)
