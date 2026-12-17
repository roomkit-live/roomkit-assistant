"""Account-bound group selection. The directory stays in the open Settings view."""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import phone_tools, whatsapp_access, whatsapp_chat, whatsapp_media
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.whatsapp_groups import (
    SETTING,
    UPDATE,
    UPDATE_OWN,
    Grants,
    Profile,
    group_key,
)
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingRow,
    SettingsForm,
    SettingsSection,
    SettingsToggle,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.search import normalized
from roomkit_assistant.widgets.settings.whatsapp_agent import WhatsAppAgentPicker


class WhatsAppGroups(QWidget):
    def __init__(self, settings: dict, slot: Slot = Slot.PRIMARY) -> None:
        super().__init__()
        self.slot = slot
        self._reserved: set[str] = set()
        saved = Grants.read(settings.get(SETTING))
        self._account = saved.account if saved else ""
        self._profiles = saved.profiles.copy() if saved else {}
        self._revision = saved.access_revision if saved else ""
        self._dedicated = False
        self._ready = True
        self._drafts: dict[str, Profile] = {}
        self._titles: dict[str, str] = {}
        self._current = ""
        self._requested_group = ""
        self._loading: asyncio.Future[None] | None = None
        self._reason = ""
        self._supports_own = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        directory = SettingsSection(
            "WhatsApp groups",
            "Choose which groups can talk to an AI while Assistant is open. "
            "Get members’ consent first. Each group has separate memory and no personal tools.",
        )
        block = QWidget()
        fields = QVBoxLayout(block)
        fields.setContentsMargins(20, 16, 20, 16)
        fields.setSpacing(10)
        actions = QHBoxLayout()
        self.load = QPushButton("Load groups")
        self.load.clicked.connect(self._request)
        self.count = label("", "settingsHint")
        self.clear = navigation_link("Disable all groups")
        self.clear.clicked.connect(self._disable_all)
        actions.addWidget(self.load)
        actions.addWidget(self.count, 1)
        actions.addWidget(self.clear)
        fields.addLayout(actions)
        self.status = FeedbackLabel()
        fields.addWidget(self.status)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a group…")
        self.search.setAccessibleName("Find a group")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.hide()
        fields.addWidget(self.search)
        self.choice = QComboBox()
        self.choice.setPlaceholderText("No matching groups")
        self.choice.setAccessibleName("WhatsApp group")
        self.choice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.choice.setMaxVisibleItems(12)
        self.choice.currentIndexChanged.connect(self._select)
        self.choice.hide()
        fields.addWidget(self.choice)
        directory.add_widget(block)
        layout.addWidget(directory)

        self.group = SettingsSection("Group assistant")
        self.enabled = SettingsToggle("Enable replies for this group")
        self.group.add_row(
            "Enable replies for this group",
            "The assistant quotes new messages and signs its replies. "
            "Everyone in the group can see the replies.",
            self.enabled,
        )
        self.enabled.toggled.connect(self._changed)
        self.reservation = FeedbackLabel()
        self.reservation.setContentsMargins(20, 0, 20, 12)
        self.group.add_widget(self.reservation)
        self.details = QWidget()
        rows = QVBoxLayout(self.details)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        self.agent = WhatsAppAgentPicker("group")
        rows.addWidget(self.agent)
        identity = QWidget()
        form = SettingsForm(identity)
        form.setContentsMargins(20, 12, 20, 12)
        self.audience = QComboBox()
        self.audience.setAccessibleName("Who can ask the assistant?")
        self.audience_hint = label("", "settingsHint")
        self.audience_hint.setTextFormat(Qt.PlainText)
        self.audience.currentIndexChanged.connect(self._audience_changed)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Assistant")
        self.name.setMaxLength(40)
        self.instructions = QTextEdit()
        self.instructions.setAcceptRichText(False)
        self.instructions.setFixedHeight(86)
        self.instructions.setPlaceholderText(
            "How should this assistant help the group? Omit private details."
        )
        self.instructions.textChanged.connect(self._limit)
        form.addRow("Who can ask the assistant?", self.audience)
        form.addWidget(self.audience_hint)
        form.addRow("Assistant name", self.name)
        form.addRow("Group instructions (up to 2,000 characters)", self.instructions)
        rows.addWidget(identity)
        self.replies = SettingsToggle("Replies")
        self.by_name = SettingsToggle("Name")
        self.command = SettingsToggle("Command")
        self.contextual = SettingsToggle("Group context")
        self.typing = SettingsToggle("Typing indicator")
        self.reactions = SettingsToggle("Reactions")
        self.photos = SettingsToggle("Photos")
        self.voice_notes = SettingsToggle("Voice notes")
        self._supports_media = False
        self.replies.toggled.connect(self._update_media)
        self.name.textChanged.connect(self._update_hint)
        self.by_name.toggled.connect(self._update_hint)
        self.command.toggled.connect(self._update_hint)

        for title, hint, toggle in (
            (
                "Replies",
                "Respond when someone quotes an assistant reply from this session.",
                self.replies,
            ),
            ("Name", "Respond to messages starting with the assistant’s name.", self.by_name),
            ("Command", "Respond to messages starting with !ia.", self.command),
            (
                "Typing indicator",
                "Show the linked account as typing while the assistant prepares a reply.",
                self.typing,
            ),
            (
                "Reactions",
                "Allow reactions from your account on the message being answered. "
                "After five seconds, show 👀 temporarily until the reply arrives.",
                self.reactions,
            ),
            (
                "Photos",
                "Send addressed photos to this group’s vision model. Mention the assistant "
                "in the caption, use Name or Command, or reply to the assistant with a photo.",
                self.photos,
            ),
            (
                "Voice notes",
                "Requires Replies. Reply to the assistant with a voice note up to two minutes. "
                "Listen · STT receives the audio. The group’s model receives the transcript.",
                self.voice_notes,
            ),
            (
                "Group context",
                "Include up to 20 recent texts from the group. When off, only the last "
                "12 messages exchanged with the AI are included. An agent profile can "
                "limit this further.",
                self.contextual,
            ),
        ):
            rows.addWidget(SettingRow(title, hint, toggle))
        self.media_hint = FeedbackLabel()
        self.media_hint.setContentsMargins(20, 0, 20, 12)
        rows.addWidget(self.media_hint)
        self.group.add_widget(self.details)
        self.group.hide()
        layout.addWidget(self.group)
        self._summary()
        self.set_access(settings.get(whatsapp_access.SETTING, ""))

    def set_access(self, raw: str) -> None:
        access = whatsapp_access.Access.read(raw)
        revision = access.revision if access else ""
        self._dedicated = bool(access and access.role == "assistant")
        self._ready = whatsapp_access.personal_role(raw) or bool(access and access.owner)
        if self._revision != revision or not self._ready:
            self._save_current()
            self._drafts.update(self._profiles)
            self._profiles.clear()
            self._drafts = {
                key: profile.model_copy(
                    update={"audience": "owner", "contextual": False, "agent_id": ""}
                )
                for key, profile in self._drafts.items()
            }
            self._current = ""
            self._revision = revision
        elif self._dedicated:
            self._profiles = {k: v for k, v in self._profiles.items() if v.audience != "others"}
        with QSignalBlocker(self.audience):
            self.audience.clear()
            if not self._dedicated:
                self.audience.addItem("Other members only", "others")
            self.audience.addItem("Everyone, including me", "everyone")
            self.audience.addItem("Only me", "owner")
        if self._titles:
            self._filter()
        self._summary()

    def _update_media(self) -> None:
        self.photos.setEnabled(self._supports_media)
        self.voice_notes.setEnabled(self._supports_media and self.replies.isChecked())
        if not self.replies.isChecked():
            self.voice_notes.setChecked(False)
        self.media_hint.set_status("" if self._supports_media else whatsapp_media.UPDATE)

    def _audience_changed(self) -> None:
        audience = self.audience.currentData()
        self.contextual.setEnabled(audience != "owner")
        if audience == "owner":
            self.contextual.setChecked(False)
        self._update_hint()

    def _update_hint(self) -> None:
        audience = self.audience.currentData()
        if self._dedicated:
            hint = (
                "Only your verified personal account can ask. Everyone can see replies."
                if audience == "owner"
                else "All current and future members can ask. Private access stays off."
            )
        elif audience != "others" and not self._supports_own:
            hint = UPDATE_OWN
        elif audience == "others":
            hint = "Other members can mention the linked account. Your own texts are ignored."
        else:
            hint = (
                "Only your account can ask. Other members’ texts stay out of context. "
                if audience == "owner"
                else "Other members can mention the linked account. "
            )
            if self.by_name.isChecked():
                name = self.name.text().strip() or "Assistant"
                hint += f"Try sending “{name}, are you there?” from your phone."
            elif self.command.isChecked():
                hint += "Try sending “!ia are you there?” from your phone."
            else:
                hint += "To ask from your phone, enable Name or Command below."
        self.audience_hint.setText(hint)

    def _limit(self) -> None:
        text = self.instructions.toPlainText()
        if len(text) > 2000:
            self.instructions.setPlainText(text[:2000])

    def _summary(self) -> None:
        count = len(self._profiles)
        self.count.setText(f"{count} enabled")
        self.clear.setVisible(bool(count))

    def _disable_all(self) -> None:
        self._save_current()
        self._profiles.clear()
        self.enabled.setChecked(False)
        self._summary()
        for i in range(self.choice.count()):
            self.choice.setItemText(i, self._titles[self.choice.itemData(i)])

    def clear_account(self) -> None:
        self._requested_group = ""
        self._account = ""
        self._profiles.clear()
        self._drafts.clear()
        self._reset_list()
        self._summary()

    def refresh(self, device: Any) -> None:
        account = whatsapp_chat.account_key(device)
        factory = whatsapp_chat.source_type()
        self._supports_own = whatsapp_chat.supports_own_groups(factory)
        self._supports_media = whatsapp_chat.supports_group_media(factory)
        self._update_media()
        self._update_hint()
        if account and account != self._account:
            self.clear_account()
            self._account = account
        self._reason = ""
        if not account:
            self._reason = "Link an account in Account & permissions to load groups."
        elif not self._ready:
            self._reason = "Choose an account role and verify the owner in Account & permissions."
        elif not callable(getattr(device, "list_groups", None)) or not callable(
            getattr(whatsapp_chat.source_type(), "reply_text", None)
        ):
            self._reason = UPDATE
        if self._reason:
            self._save_current()
            self._reset_list()
        self.load.setEnabled(not self._reason and not self._loading)
        self._summary()
        if self._loading is None:
            service = whatsapp_chat.chat_service().for_slot(self.slot)
            self.status.set_status(self._reason or service.group_status)

    def _reset_list(self) -> None:
        self._cancel()
        self._current = ""
        self._titles.clear()
        self.search.clear()
        self.search.hide()
        self.choice.clear()
        self.choice.hide()
        self.group.hide()
        self.load.setText("Load groups")

    def _cancel(self) -> None:
        if self._loading:
            self._loading.cancel()
            self._loading = None
            self.load.setEnabled(not self._reason)
            self.status.set_status(self._reason)

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        self._cancel()
        super().hideEvent(event)

    def _request(self) -> None:
        try:
            device = self.slot.device()
        except phone_tools.PhoneSetupError:
            self.refresh(None)
            return
        self.refresh(device)
        if self._reason or self._loading:
            return
        self.load.setEnabled(False)
        self.status.set_status("Loading groups…")
        self._loading = asyncio.ensure_future(self._fetch(device, self._account))

    async def _fetch(self, device: Any, account: str) -> None:
        try:
            groups = await device.list_groups()
            if self._loading is not asyncio.current_task():
                return
            current = self.slot.device()
            if whatsapp_chat.account_key(current) != account:
                self._loading = None
                self.refresh(current)
                return
            titles = {}
            for group in groups:
                key = group_key(group.jid)
                if not key or group.is_community:
                    continue
                name = " ".join((group.name or "").split()) or "Unnamed group"
                size = f" · {group.size} members" if group.size is not None else ""
                titles[key] = f"{name}{size}"
            self._populate(titles)
            self.status.set_status("" if titles else "No groups found for this account.")
        except Exception:
            if self._loading is asyncio.current_task():
                self.status.set_status(
                    "Could not load groups. Check the account and try again.", "error"
                )
        finally:
            if self._loading is asyncio.current_task():
                self._loading = None
                self.load.setEnabled(not self._reason)

    def _populate(self, titles: dict[str, str]) -> None:
        counts = Counter(normalized(title) for title in titles.values())
        self._titles = {
            key: f"{title} · {key[:6]}" if counts[normalized(title)] > 1 else title
            for key, title in titles.items()
        }
        self.search.setVisible(len(titles) > 8)
        with QSignalBlocker(self.search):
            self.search.clear()
        self.load.setText("Refresh groups")
        self._filter()
        if self._requested_group:
            key, self._requested_group = self._requested_group, ""
            if key in self._profiles:
                self.choice.setCurrentIndex(self.choice.findData(key))

    def reveal_approved(self, key: str) -> bool:
        """Respect the explicit Load groups action when names are not loaded."""
        self._requested_group = ""
        if key not in self._profiles:
            return False
        if key not in self._titles:
            self._requested_group = key
            return False
        self.search.clear()
        self.choice.setCurrentIndex(self.choice.findData(key))
        return self._current == key

    def approved_title(self, key: str) -> str:
        """Only show names the user already loaded during this visit."""
        return self._titles.get(key, "") if key in self._profiles else ""

    def set_agent(self, group: str, key: str) -> None:
        self._save_current()
        if group in self._profiles:
            updated = self._profiles[group].model_copy(update={"agent_id": key})
            self._profiles[group] = self._drafts[group] = updated
            if group == self._current:
                self.agent.select(key)

    def _filter(self) -> None:
        self._save_current()
        previous, self._current = self._current, ""
        query = normalized(self.search.text().strip())
        matches = [k for k, title in self._titles.items() if query in normalized(title)]
        matches.sort(key=lambda k: (k not in self._profiles, normalized(self._titles[k])))
        with QSignalBlocker(self.choice):
            self.choice.clear()
            for key in matches:
                self.choice.addItem(self._title(key), key)
            self.choice.setCurrentIndex(max(0, self.choice.findData(previous)))
        self.choice.setVisible(bool(self._titles))
        self.choice.setEnabled(bool(matches))
        self._select()

    def _title(self, key: str) -> str:
        return self._titles[key] + (" · Enabled" if key in self._profiles else "")

    def active_keys(self) -> set[str]:
        self._save_current()
        return set(self._profiles)

    def reserve(self, keys: set[str]) -> None:
        self._reserved = keys
        self._update_reservation()

    def _update_reservation(self) -> None:
        taken = self._current in self._reserved
        self.enabled.setEnabled(not taken or self.enabled.isChecked())
        self.reservation.set_status(
            "The other account has this group. Turn off replies there before moving it here."
            if taken
            else ""
        )

    def _select(self) -> None:
        self._save_current()
        self._current = self.choice.currentData() or ""
        self.group.setVisible(bool(self._current))
        if not self._current:
            return
        profile = (
            self._profiles.get(self._current)
            or self._drafts.get(self._current)
            or Profile(audience="owner" if self._dedicated else "others")
        )
        self.agent.select(profile.agent_id)
        self.name.setText(profile.name)
        self.instructions.setPlainText(profile.instructions)
        self.replies.setChecked(profile.replies)
        self.typing.setChecked(profile.typing)
        self.reactions.setChecked(profile.reactions)
        self.photos.setChecked(profile.photos)
        self.voice_notes.setChecked(profile.voice_notes)
        self._update_media()
        self.by_name.setChecked(profile.by_name)
        self.command.setChecked(profile.command)
        self.contextual.setChecked(profile.include_discussion)
        with QSignalBlocker(self.audience):
            self.audience.setCurrentIndex(self.audience.findData(profile.audience))
        self._audience_changed()
        self.enabled.setChecked(self._current in self._profiles)
        self.details.setVisible(self.enabled.isChecked())
        self._update_reservation()

    def _changed(self, enabled: bool) -> None:
        self.details.setVisible(enabled)
        self._update_reservation()
        self._save_current()
        if self._current:
            self.choice.setItemText(self.choice.currentIndex(), self._title(self._current))
        self._summary()

    def _save_current(self) -> None:
        if not self._current:
            return
        profile = Profile(
            agent_id=self.agent.key or "",
            name=" ".join(self.name.text().split()) or "Assistant",
            instructions=self.instructions.toPlainText(),
            audience=self.audience.currentData(),
            replies=self.replies.isChecked(),
            typing=self.typing.isChecked(),
            reactions=self.reactions.isChecked(),
            photos=self.photos.isChecked(),
            voice_notes=self.voice_notes.isChecked() and self.replies.isChecked(),
            by_name=self.by_name.isChecked(),
            command=self.command.isChecked(),
            contextual=self.contextual.isChecked(),
        )
        self._drafts[self._current] = profile
        if self.enabled.isChecked():
            self._profiles[self._current] = profile
        else:
            self._profiles.pop(self._current, None)

    def serialize(self) -> str:
        self._save_current()
        if not self._profiles:
            return "{}"
        return Grants(
            account=self._account, profiles=self._profiles, access_revision=self._revision
        ).model_dump_json()
