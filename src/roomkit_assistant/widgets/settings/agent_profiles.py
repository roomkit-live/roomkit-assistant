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

from roomkit_assistant import agent_presets, desktop_profiles, whatsapp_permissions
from roomkit_assistant.agent_presets import ToolSets
from roomkit_assistant.agent_profiles import (
    CONVERSATION,
    LIBRARY_ERROR,
    AgentLibrary,
    AgentProfile,
    valid_name,
)
from roomkit_assistant.native_realtime import check_fish_voice
from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT
from roomkit_assistant.task_model import provider_model_label
from roomkit_assistant.widgets.settings.agent_presets import NewProfileDialog, ToolSetsDialog
from roomkit_assistant.widgets.settings.agent_profile_editor import ProfileEditor
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    label,
    navigation_link,
    page_layout,
)
from roomkit_assistant.widgets.settings.integration_controls import DetailStack, IntegrationCatalog


class AgentProfilesPage(QWidget):
    navigate_requested = Signal(str)
    profiles_changed = Signal(object)
    default_requested = Signal(str)
    chat_requested = Signal(str)

    def __init__(self, settings: dict) -> None:
        super().__init__()
        self._default = settings.get("phone_profile_id", CONVERSATION)
        self._chat = settings.get(desktop_profiles.SETTING, CONVERSATION)
        self._active = ""
        self._whatsapp = whatsapp_permissions.usage(settings)
        self._original: dict[str, AgentProfile] = {}
        try:
            self.tool_sets: ToolSets | None = ToolSets.read(
                settings.get(agent_presets.SETTING, "")
            )
        except ValueError:
            self.tool_sets = None
        self._original_sets = self.tool_sets
        self.profiles: dict[str, AgentProfile] = {}
        layout = page_layout(
            self,
            "Agent profiles",
            "Manage how each agent responds in chat, Live, WhatsApp and outgoing calls.",
        )
        self.return_chat = navigation_link("← Back to WhatsApp")
        self.return_chat.hide()
        layout.addWidget(self.return_chat, 0, Qt.AlignmentFlag.AlignLeft)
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
            "Start from a template or a blank profile. Set defaults for chat and calls.",
            "New profile",
            "No agent profiles",
            "Create a profile for chat, Live or outgoing calls.",
            "user-group",
        )
        self.catalog.add_button.setObjectName("settingsPrimary")
        self.catalog.add_requested.connect(self._add)
        self.catalog.edit_requested.connect(self._edit)
        self.catalog.remove_requested.connect(self._remove)
        home.addWidget(self.catalog)
        self.calls = navigation_link("Call settings →")
        self.calls.clicked.connect(lambda: self.navigate_requested.emit("integrations:calls"))
        links = QHBoxLayout()
        self.conversations = navigation_link("Conversation settings →")
        self.conversations.clicked.connect(
            lambda: self.navigate_requested.emit("conversation:agent")
        )
        links.addWidget(self.conversations)
        links.addWidget(self.calls)
        links.addStretch()
        home.addLayout(links)
        self.stack.addWidget(overview)

        detail = QWidget()
        body = QVBoxLayout(detail)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(20)
        actions = QHBoxLayout()
        self.back = navigation_link("← All profiles")
        self.back.clicked.connect(self._list)
        actions.addWidget(self.back)
        self.current_name = label("", "settingsSectionTitle")
        self.current_name.setTextFormat(Qt.TextFormat.PlainText)
        self.current_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        actions.addWidget(self.current_name, 1)
        self.duplicate = QPushButton("Duplicate…")
        self.duplicate.setAutoDefault(False)
        self.duplicate.clicked.connect(self._duplicate)
        actions.addWidget(self.duplicate)
        body.addLayout(actions)
        self.editor = ProfileEditor(settings)
        self.editor.changed.connect(self._update)
        self.editor.tools.configure_requested.connect(self.navigate_requested)
        self.editor.tools.sets_button.clicked.connect(self._sets)
        body.addWidget(self.editor)
        usage = SettingsSection("Used in")
        self.chat_default = QPushButton()
        self.chat_default.setAutoDefault(False)
        self.chat_default.clicked.connect(lambda: self.chat_requested.emit(self._active))
        usage.add_row(
            "Chat and Live",
            "New conversations use this default. Existing conversations keep their agent.",
            self.chat_default,
        )
        self.make_default = QPushButton()
        self.make_default.setAutoDefault(False)
        self.make_default.clicked.connect(lambda: self.default_requested.emit(self._active))
        usage.add_row(
            "Outgoing calls",
            "You can choose another agent when approving a call.",
            self.make_default,
        )
        self.wa_usage = label("", "settingsHint")
        self.wa_usage.setContentsMargins(16, 14, 16, 14)
        usage.add_widget(self.wa_usage)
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

    def update_assignments(self, settings: dict) -> None:
        self._whatsapp = whatsapp_permissions.usage(settings)
        self._refresh_rows()
        self._usage()

    def preview_permissions(self, settings: dict) -> None:
        if self.editor.tabs.bar.currentIndex() == 4 and self._active in self.profiles:
            self.editor.permissions.refresh(
                settings, self.profiles[self._active], self.editor.tools.choices()
            )

    def open_whatsapp(self, key: str) -> None:
        self.return_chat.show()
        if key and key in self.profiles:
            self._edit(list(self.profiles).index(key))
            self.editor.tabs.bar.setCurrentIndex(3)

    def set_default(self, key: str) -> None:
        self._default = key
        self._refresh_rows()
        self._usage()

    def set_chat_default(self, key: str) -> None:
        self._chat = key
        self._refresh_rows()
        self._usage()

    def _usage(self) -> None:
        if current := self.profiles.get(self._active):
            self.current_name.setText(current.name)
        count = self._whatsapp[self._active]
        self.wa_usage.setVisible(bool(count))
        self.wa_usage.setText(
            f"WhatsApp · {count} assignment{'s' if count != 1 else ''}. "
            "Reassign in WhatsApp before removing this agent."
        )
        self.chat_default.setText("Chat default" if self._active == self._chat else "Make default")
        self.chat_default.setEnabled(self._active in self.profiles and self._active != self._chat)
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
            if profile.id == self._chat:
                status = "Chat & calls" if default else "Chat default"
            if profile.id in self._whatsapp and status == "Available":
                status = "WhatsApp"
            tone = (
                "active"
                if default or profile.id == self._chat or profile.id in self._whatsapp
                else "neutral"
            )
            if len(profile.call_instructions.strip()) > PHONE_INSTRUCTION_LIMIT:
                status, tone = "Instructions too long", "error"
            detail = profile.voice_summary
            if profile.text_provider:
                text = provider_model_label(profile.text_provider, profile.text_model)
                detail = f"{text}  ·  {detail}"
            row.set_summary(profile.name, detail, status, tone)
            assert row.remove_button is not None
            row.remove_button.setVisible(not builtin)
            assigned = default or profile.id == self._chat or profile.id in self._whatsapp
            row.remove_button.setEnabled(not assigned)
            row.remove_button.setToolTip(
                "Reassign this profile in WhatsApp before removing it."
                if profile.id in self._whatsapp
                else "Choose another default before removing this profile."
                if assigned
                else "Remove profile"
            )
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

    def _sets(self) -> None:
        tools = self.editor.tools
        dialog = ToolSetsDialog(self, tools.choices(), tools.values(), self.tool_sets)
        if dialog.exec():
            self.tool_sets = dialog.library
            tools.add_reviewed(dialog.additions)
        dialog.deleteLater()

    def _add(self) -> None:
        dialog = NewProfileDialog(
            self, self.editor.tools.choices(), self.tool_sets or ToolSets(), self._unique
        )
        if dialog.exec():
            self._create(AgentProfile(id=uuid4().hex, **dialog.values()))
        dialog.deleteLater()

    def _duplicate(self) -> None:
        name, accepted = QInputDialog.getText(self, "Duplicate profile", "Profile name")
        if not accepted:
            return
        name = name.strip()
        if not self._unique(name):
            QMessageBox.warning(self, "Duplicate profile", "Use a unique name of 1–60 characters.")
            return
        source = self.profiles[self._active]
        values = source.model_dump(exclude={"id", "revision", "name"})
        self._create(AgentProfile(id=uuid4().hex, name=name, **values))

    def _create(self, profile: AgentProfile) -> None:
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
        if values["provider"] == "fish_audio":
            try:
                check_fish_voice(values["voice"])
            except ValueError as error:
                # Keep the last valid voice while editing a partial ID.
                self.editor.name_warning.set_status(str(error), "error")
                values.update(provider=current.provider, model=current.model, voice=current.voice)
        original = self._original.get(current.id)
        # Undo must also restore the stored order. A new revision restarts live chats.
        if original and set(values["tools"]) == set(original.tools):
            values["tools"] = original.tools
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
        if profile.id in (CONVERSATION, self._default, self._chat) or profile.id in self._whatsapp:
            return
        buttons = QMessageBox.StandardButton
        if (
            QMessageBox.question(
                self,
                "Remove profile",
                f"Remove “{profile.name}”? Existing conversations with this agent "
                "will remain readable but cannot continue.",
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
        result = {"agent_profiles": library.model_dump_json()}
        if self.tool_sets is not None and self.tool_sets != self._original_sets:
            result[agent_presets.SETTING] = self.tool_sets.model_dump_json()
        return result
