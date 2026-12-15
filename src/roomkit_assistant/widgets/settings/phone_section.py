"""Outgoing call permissions, agent profiles and call controls."""

from __future__ import annotations

from PySide6.QtWidgets import QSpinBox, QTextEdit, QVBoxLayout, QWidget

from roomkit_assistant.settings import (
    DEFAULT_PHONE_DURATION,
    MAX_PHONE_DURATION,
    MIN_PHONE_DURATION,
    PHONE_INSTRUCTION_LIMIT,
)
from roomkit_assistant.widgets.settings.controls import (
    AdvancedSection,
    FeedbackLabel,
    SettingRow,
    SettingsSection,
    SettingsToggle,
    label,
)
from roomkit_assistant.widgets.settings.phone_profiles import PhoneProfiles


class PhoneSettings(SettingsSection):
    def __init__(self, settings: dict, tools: dict[str, SettingRow]) -> None:
        super().__init__("Calls")
        self.enabled = SettingsToggle("Allow phone calls", settings.get("phone_enabled") is True)
        self.enabled.setObjectName("phone_enabled")
        self.add_row(
            "Allow phone calls",
            "Choose the service and number to approve each call or transfer.",
            self.enabled,
        )

        details = QWidget()
        rows = QVBoxLayout(details)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        self.service_toggles = {}
        for key, name, hint in (
            ("sip", "SIP", "Use the SIP account in Accounts. Saved extensions are supported."),
            ("whatsapp", "WhatsApp", "Make individual voice calls from the linked account."),
        ):
            setting = f"phone_{key}_enabled"
            title = f"Allow {name} calls"
            toggle = SettingsToggle(title, settings.get(setting, True) is True)
            toggle.setObjectName(setting)
            self.service_toggles[setting] = toggle
            rows.addWidget(SettingRow(title, hint, toggle))

        self.agent = AdvancedSection("Call agent and duration", QWidget())
        agent = QVBoxLayout(self.agent.content)
        agent.setContentsMargins(0, 0, 0, 0)
        agent.setSpacing(0)
        self.prepare_greeting = SettingsToggle("Prepare the GPT-Live greeting while ringing")
        self.prepare_greeting.setObjectName("phone_prepare_greeting")
        self.prepare_greeting.setChecked(settings.get("phone_prepare_greeting", True))
        agent.addWidget(
            SettingRow(
                "Prepare the GPT-Live greeting while ringing",
                "Audio starts at pickup. The provider may charge even when nobody answers.",
                self.prepare_greeting,
            )
        )
        self.duration = QSpinBox()
        self.duration.setObjectName("phone_max_duration")
        self.duration.setRange(MIN_PHONE_DURATION, MAX_PHONE_DURATION)
        self.duration.setSuffix(" s")
        self.duration.setValue(int(settings.get("phone_max_duration", DEFAULT_PHONE_DURATION)))
        self.duration.setFixedWidth(208)
        agent.addWidget(
            SettingRow(
                "Maximum call duration",
                "After pickup the call ends at this limit, even if the agent is still connected.",
                self.duration,
            )
        )
        self.instructions = QTextEdit()
        self.instructions.setObjectName("phone_instructions")
        self.instructions.setAcceptRichText(False)
        self.instructions.setFixedHeight(112)
        self.instructions.setPlaceholderText(
            "Introduce yourself as my AI voice assistant. Offer to pass on callback requests."
        )
        self.instruction_warning = FeedbackLabel()
        self.instructions.textChanged.connect(self._check_instructions)
        self._check_instructions()
        block = QWidget()
        form = QVBoxLayout(block)
        form.setContentsMargins(20, 16, 20, 16)
        self.profiles = PhoneProfiles(settings, self.instructions)
        form.addWidget(self.profiles)
        caption = label("Phone agent instructions", "settingsRowTitle")
        caption.setBuddy(self.instructions)
        self.instructions.setAccessibleName(caption.text())
        form.addWidget(caption)
        form.addWidget(
            label(
                "Set the introduction and callback policy for this agent. Omit private details.",
                "settingsHint",
            )
        )
        form.addWidget(self.instructions)
        form.addWidget(self.instruction_warning)
        agent.addWidget(block)
        rows.addWidget(self.agent)

        self.controls = AdvancedSection("Call tools", QWidget())
        controls = QVBoxLayout(self.controls.content)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(0)
        sip = self.service_toggles["phone_sip_enabled"]
        for name, row in tools.items():
            if name in ("telephony_send_dtmf", "telephony_blind_transfer"):
                row.setEnabled(sip.isChecked())
                sip.toggled.connect(row.setEnabled)
            controls.addWidget(row)
        rows.addWidget(self.controls)
        self.add_widget(details)
        details.setEnabled(self.enabled.isChecked())
        details.setVisible(self.enabled.isChecked())
        self.enabled.toggled.connect(details.setEnabled)
        self.enabled.toggled.connect(details.setVisible)

    def _check_instructions(self) -> None:
        over = len(self.instructions.toPlainText().strip()) - PHONE_INSTRUCTION_LIMIT
        self.instruction_warning.set_status(
            f"Remove {over} characters to enable phone calls." if over > 0 else "", "error"
        )

    def get_settings(self) -> dict:
        return {
            "phone_enabled": self.enabled.isChecked(),
            **{key: toggle.isChecked() for key, toggle in self.service_toggles.items()},
            "phone_max_duration": str(self.duration.value()),
            **self.profiles.get_settings(),
            "phone_prepare_greeting": self.prepare_greeting.isChecked(),
        }
