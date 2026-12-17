"""One searchable agent library. Editing a profile never selects it for a call."""

from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.agent_profiles import (
    CONVERSATION,
    LIBRARY_ERROR,
    AgentLibrary,
    AgentProfile,
    valid_name,
)
from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT
from roomkit_assistant.widgets.settings.agent_profile_editor import ProfileEditor
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    navigation_link,
    page_layout,
)
from roomkit_assistant.widgets.settings.integration_controls import DetailStack, IntegrationCatalog


class AgentProfilesPage(QWidget):
    navigate_requested = Signal(str)
    profiles_changed = Signal(object)
    default_requested = Signal(str)

    def __init__(self, settings: dict) -> None:
        super().__init__()
        self._default = settings.get("phone_profile_id", CONVERSATION)
        self._active = ""
        self._original: dict[str, AgentProfile] = {}
        self.profiles: dict[str, AgentProfile] = {}
        layout = page_layout(
            self,
            "Agent profiles",
            "Give each agent a name, a voice and instructions for outgoing calls.",
        )
        self.problem = FeedbackLabel()
        layout.addWidget(self.problem)
        self.stack = DetailStack()
        layout.addWidget(self.stack)
        layout.addStretch()

        overview = QWidget()
        home = QVBoxLayout(overview)
        home.setContentsMargins(0, 0, 0, 0)
        home.setSpacing(24)
        self.catalog = IntegrationCatalog(
            "Your profiles",
            "Choose an agent when approving a call or set a default in Call settings.",
            "New profile",
            "No agent profiles",
            "Create a profile for outgoing calls.",
            "user-group",
        )
        self.catalog.add_button.setObjectName("settingsPrimary")
        self.catalog.add_requested.connect(self._add)
        self.catalog.edit_requested.connect(self._edit)
        self.catalog.remove_requested.connect(self._remove)
        home.addWidget(self.catalog)
        self.calls = navigation_link("Call settings →")
        self.calls.clicked.connect(lambda: self.navigate_requested.emit("integrations:calls"))
        home.addWidget(self.calls, 0, Qt.AlignLeft)
        self.stack.addWidget(overview)

        detail = QWidget()
        body = QVBoxLayout(detail)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(20)
        actions = QHBoxLayout()
        self.back = navigation_link("← All profiles")
        self.back.clicked.connect(self._list)
        actions.addWidget(self.back)
        actions.addStretch()
        self.duplicate = QPushButton("Duplicate…")
        self.duplicate.setAutoDefault(False)
        self.duplicate.clicked.connect(self._duplicate)
        actions.addWidget(self.duplicate)
        body.addLayout(actions)
        self.editor = ProfileEditor(settings)
        self.editor.changed.connect(self._update)
        body.addWidget(self.editor)
        usage = SettingsSection("Used in")
        self.make_default = QPushButton()
        self.make_default.setAutoDefault(False)
        self.make_default.clicked.connect(lambda: self.default_requested.emit(self._active))
        usage.add_row(
            "Outgoing calls",
            "The default applies to new conversations. You can still choose another agent "
            "when approving a call.",
            self.make_default,
        )
        body.addWidget(usage)
        self.stack.addWidget(detail)

        try:
            self._original = AgentLibrary.read(settings.get("agent_profiles", "")).by_id()
        except ValueError:
            self.problem.set_status(LIBRARY_ERROR, "error")
            self.stack.hide()
            return
        self.profiles = self._original.copy()
        self._refresh_rows()

    def set_default(self, key: str) -> None:
        self._default = key
        self._refresh_rows()
        self._usage()

    def _usage(self) -> None:
        selected = self._active == self._default
        self.make_default.setText("Call default" if selected else "Make default")
        self.make_default.setEnabled(
            not selected
            and self._active in self.profiles
            and len(self.profiles[self._active].call_instructions.strip())
            <= PHONE_INSTRUCTION_LIMIT
        )

    def _refresh_rows(self) -> None:
        for index, profile in enumerate(self.profiles.values()):
            if index == len(self.catalog.rows):
                self.catalog.append(profile.name, "", "")
            row = self.catalog.rows[index]
            builtin = profile.id == CONVERSATION
            default = profile.id == self._default
            status = "Call default" if default else ("Built-in" if builtin else "Available")
            tone = "active" if default else "neutral"
            if len(profile.call_instructions.strip()) > PHONE_INSTRUCTION_LIMIT:
                status, tone = "Instructions too long", "error"
            row.set_summary(profile.name, profile.voice_summary, status, tone)
            assert row.remove_button is not None
            row.remove_button.setVisible(not builtin)
            row.remove_button.setEnabled(not default)
            if default:
                row.remove_button.setToolTip("Choose a different call default before removing.")
        self.catalog.refresh()

    def _list(self) -> None:
        self._active = ""
        self._refresh_rows()
        self.stack.setCurrentIndex(0)
        self.catalog.search.setFocus()

    def reveal_search_target(self) -> None:
        self._list()
        self.catalog.search.clear()

    def _edit(self, index: int) -> None:
        profile = list(self.profiles.values())[index]
        self._active = profile.id
        self.editor.show_profile(profile)
        self._usage()
        self.stack.setCurrentIndex(1)
        self.back.setFocus()

    def _unique(self, name: str, exclude: str = "") -> bool:
        return valid_name(name) and all(
            p.name.strip().casefold() != name.casefold()
            for p in self.profiles.values()
            if p.id != exclude
        )

    def _add(self) -> None:
        self._create(None)

    def _duplicate(self) -> None:
        self._create(self.profiles[self._active])

    def _create(self, source: AgentProfile | None) -> None:
        heading = "Duplicate profile" if source else "New profile"
        name, accepted = QInputDialog.getText(self, heading, "Profile name")
        if not accepted:
            return
        name = name.strip()
        if not self._unique(name):
            QMessageBox.warning(self, heading, "Use a unique name of 1–60 characters.")
            return
        values = source.model_dump(exclude={"id", "revision", "name"}) if source else {}
        profile = AgentProfile(id=uuid4().hex, name=name, **values)
        self.profiles[profile.id] = profile
        self.catalog.search.clear()
        self.profiles_changed.emit(self.profiles)
        self._edit(len(self.profiles) - 1)
        self.editor.name.setFocus()

    def _update(self) -> None:
        if not self._active:
            return
        current = self.profiles[self._active]
        values = self.editor.values()
        if current.id == CONVERSATION:
            values["name"] = current.name
        elif not self._unique(values["name"], current.id):
            self.editor.name_warning.set_status(
                f"Use a unique name. Keeping “{current.name}” until then.", "error"
            )
            values["name"] = current.name
        else:
            self.editor.name_warning.set_status("")
        original = self._original.get(current.id)
        revision = original.revision if original else 1
        updated = AgentProfile(id=current.id, revision=revision, **values)
        if original and updated != original:
            updated = updated.model_copy(update={"revision": revision + 1})
        if updated != current:
            self.profiles[current.id] = updated
            self._usage()
            # The picker only displays the name, voice and instruction length warning.
            if (
                current.name != updated.name
                or current.voice_summary != updated.voice_summary
                or (len(current.call_instructions.strip()) > PHONE_INSTRUCTION_LIMIT)
                != (len(updated.call_instructions.strip()) > PHONE_INSTRUCTION_LIMIT)
            ):
                self.profiles_changed.emit(self.profiles)

    def _remove(self, index: int) -> None:
        profile = list(self.profiles.values())[index]
        if profile.id in (CONVERSATION, self._default):
            return
        buttons = QMessageBox.StandardButton
        if (
            QMessageBox.question(
                self,
                "Remove profile",
                f"Remove “{profile.name}” and its call instructions?",
                buttons.Yes | buttons.Cancel,
                buttons.Cancel,
            )
            != buttons.Yes
        ):
            return
        del self.profiles[profile.id]
        self.catalog.remove(index)
        self.profiles_changed.emit(self.profiles)

    def get_settings(self) -> dict:
        if not self.profiles:
            return {}
        library = AgentLibrary(profiles=tuple(self.profiles.values()))
        return {"agent_profiles": library.model_dump_json()}
