"""Outgoing call permissions, agent selection and call controls."""

from __future__ import annotations

from PySide6.QtWidgets import QSpinBox, QVBoxLayout, QWidget

from roomkit_assistant.settings import (
    DEFAULT_PHONE_DURATION,
    MAX_PHONE_DURATION,
    MIN_PHONE_DURATION,
)
from roomkit_assistant.widgets.settings.controls import (
    AdvancedSection,
    SettingRow,
    SettingsSection,
    SettingsToggle,
)
from roomkit_assistant.widgets.settings.phone_profiles import PhoneProfiles


class PhoneSettings(SettingsSection):
    def __init__(self, settings: dict, tools: dict[str, SettingRow]) -> None:
        super().__init__("Calls")
        self.enabled = SettingsToggle("Allow phone calls", settings.get("phone_enabled") is True)
        self.enabled.setObjectName("phone_enabled")
        self.add_row(
            "Allow phone calls",
            "Approve each call or transfer. Manage WhatsApp calls in Configure WhatsApp.",
            self.enabled,
        )

        self.profiles = PhoneProfiles(settings)
        self.add_widget(self.profiles)
        details = QWidget()
        rows = QVBoxLayout(details)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        self.service_toggles = {}
        for service in ("SIP", "WhatsApp"):
            setting = f"phone_{service.lower()}_enabled"
            toggle = SettingsToggle(f"Allow {service} calls", settings.get(setting, True) is True)
            toggle.setObjectName(setting)
            self.service_toggles[setting] = toggle
        rows.addWidget(
            SettingRow(
                "Allow SIP calls",
                "Use the SIP account above. Saved extensions are supported.",
                self.service_toggles["phone_sip_enabled"],
            )
        )

        self.agent = AdvancedSection("Greeting and duration", QWidget())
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

    def get_settings(self) -> dict:
        return {
            "phone_enabled": self.enabled.isChecked(),
            **{key: toggle.isChecked() for key, toggle in self.service_toggles.items()},
            "phone_max_duration": str(self.duration.value()),
            **self.profiles.get_settings(),
            "phone_prepare_greeting": self.prepare_greeting.isChecked(),
        }
