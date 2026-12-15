"""Optional outbound phone settings in Integrations → Tools."""

from __future__ import annotations

from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLineEdit,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.phone_tools import PHONE_CODECS, suggested_from_uri, valid_from_uri
from roomkit_assistant.settings import (
    DEFAULT_PHONE_CODEC,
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
from roomkit_assistant.widgets.settings.whatsapp import WhatsAppLink


class PhoneSettings:
    def __init__(self, section: SettingsSection, settings: dict) -> None:
        self.enabled = SettingsToggle("Allow phone calls", settings.get("phone_enabled") is True)
        self.enabled.setObjectName("phone_enabled")
        section.add_row(
            "Allow phone calls",
            "Choose a number to approve each call or transfer. The voice follows Conversation.",
            self.enabled,
        )
        self.transport = QComboBox()
        self.transport.setObjectName("phone_transport")
        self.transport.addItem("SIP", "sip")
        self.transport.addItem("WhatsApp Personal", "whatsapp")
        self.transport.setCurrentIndex(
            self.transport.findData(settings.get("phone_transport", "sip"))
        )
        self.transport.setFixedWidth(208)
        section.add_row(
            "Configure service",
            "Choose which settings to edit. You can use both services in one conversation.",
            self.transport,
        )
        services = QWidget()
        layout = QVBoxLayout(services)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.whatsapp = WhatsAppLink()
        layout.addWidget(self.whatsapp)
        self.sip = QWidget()
        layout.addWidget(self.sip)
        self.sip_layout = sip = QVBoxLayout(self.sip)
        sip.setContentsMargins(0, 0, 0, 0)
        sip.setSpacing(0)
        self.service_toggles = {}
        for key, name, container in (
            ("sip", "SIP", sip),
            ("whatsapp", "WhatsApp", self.whatsapp.rows),
        ):
            setting = f"phone_{key}_enabled"
            title = f"Allow {name} calls"
            toggle = SettingsToggle(title, settings.get(setting, True) is True)
            toggle.setObjectName(setting)
            self.service_toggles[setting] = toggle
            container.insertWidget(
                0,
                SettingRow(
                    title,
                    f"Offer {name} in new conversations once configured. "
                    "Choose the service by voice or when confirming each call.",
                    toggle,
                ),
            )
        self.messages = SettingsToggle(
            "Allow WhatsApp messages", settings.get(WHATSAPP_MESSAGES) is True
        )
        self.messages.setObjectName(WHATSAPP_MESSAGES)
        self.whatsapp.rows.insertWidget(
            1,
            SettingRow(
                "Allow WhatsApp messages",
                "Send private texts after your approval. The assistant cannot read replies.",
                self.messages,
            ),
        )
        section.add_widget(services)
        self.fields: dict[str, QLineEdit] = {}
        for key, title, hint in (
            ("phone_host", "SIP server", "Hostname or IPv4 address of your outbound trunk."),
            ("phone_user", "Username", "SIP login. Also used for the suggested caller identity."),
            ("phone_password", "Password", "Optional for a trunk that authenticates by IP."),
        ):
            field = QLineEdit()
            field.setFixedWidth(208)
            field.setObjectName(key)
            if key == "phone_password":
                field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setText(settings.get(key, ""))
            self.fields[key] = field
            sip.addWidget(SettingRow(title, hint, field))

        self.advanced = self._advanced(settings)
        sip.addWidget(self.advanced)
        self.prepare_greeting = SettingsToggle("Prepare the GPT-Live greeting while ringing")
        self.prepare_greeting.setObjectName("phone_prepare_greeting")
        self.prepare_greeting.setChecked(settings.get("phone_prepare_greeting", True))
        section.add_row(
            "Prepare the GPT-Live greeting while ringing",
            "Audio starts at pickup. The provider may charge even when nobody answers.",
            self.prepare_greeting,
        )
        self.duration = QSpinBox()
        self.duration.setObjectName("phone_max_duration")
        self.duration.setRange(MIN_PHONE_DURATION, MAX_PHONE_DURATION)
        self.duration.setSuffix(" s")
        self.duration.setValue(int(settings.get("phone_max_duration", DEFAULT_PHONE_DURATION)))
        self.duration.setFixedWidth(208)
        section.add_row(
            "Maximum call duration",
            "After pickup the call ends at this limit, even if the agent is still connected.",
            self.duration,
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
        section.add_widget(block)
        self.contacts = QTextEdit()
        self.contacts.setAcceptRichText(False)
        self.contacts.setFixedWidth(208)
        self.contacts.setObjectName("phone_contacts")
        self.contacts.setMaximumHeight(95)
        self.contacts.setPlainText(settings.get("phone_contacts", ""))
        section.add_row(
            "Contacts",
            "One name = international number per line. Extensions work with SIP only.",
            self.contacts,
        )
        self.transport.currentIndexChanged.connect(self._show_service)
        self._show_service()
        self.messages.toggled.connect(self._contact_access)
        self.enabled.toggled.connect(self._contact_access)
        self._contact_access()
        for control in (
            self.service_toggles["phone_whatsapp_enabled"],
            self.prepare_greeting,
            self.sip,
            self.advanced,
            self.duration,
            self.profiles,
            self.instructions,
        ):
            control.setEnabled(self.enabled.isChecked())
            self.enabled.toggled.connect(control.setEnabled)

    def _contact_access(self) -> None:
        self.contacts.setEnabled(self.enabled.isChecked() or self.messages.isChecked())

    def _show_service(self) -> None:
        service = self.transport.currentData()
        self.sip.setVisible(service == "sip")
        self.whatsapp.setVisible(service == "whatsapp")
        if service == "whatsapp":
            self.whatsapp.refresh()
        self.contacts.setPlaceholderText("Marie = +15145550123\nReception = 101")

    def _check_instructions(self) -> None:
        over = len(self.instructions.toPlainText().strip()) - PHONE_INSTRUCTION_LIMIT
        self.instruction_warning.set_status(
            f"Remove {over} characters to enable phone calls." if over > 0 else "", "error"
        )

    def _advanced(self, settings: dict) -> AdvancedSection:
        content = QWidget()
        layout = QGridLayout(content)
        layout.setContentsMargins(20, 2, 20, 18)
        layout.setHorizontalSpacing(16)
        layout.setVerticalSpacing(9)
        port = QLineEdit(str(settings.get("phone_port", "5060")))
        port.setObjectName("phone_port")
        port.setValidator(QIntValidator(1, 65535, port))
        self.fields["phone_port"] = port
        self.codec = QComboBox()
        self.codec.setObjectName("phone_codec")
        self.codec.addItems(list(PHONE_CODECS))
        self.codec.setCurrentText(settings.get("phone_codec", DEFAULT_PHONE_CODEC))
        for col, (title, control) in enumerate(
            (("Proxy port", port), ("Default codec", self.codec))
        ):
            caption = label(title, "settingsRowTitle")
            caption.setBuddy(control)
            control.setAccessibleName(title)
            layout.setColumnStretch(col, 1)
            layout.addWidget(caption, 0, col)
            layout.addWidget(control, 1, col)

        self.auto_from = QCheckBox("Suggest an identity from the account and server")
        self.auto_from.setObjectName("phone_auto_from_uri")
        self._manual = settings.get("phone_from_uri", "")
        self.auto_from.setChecked(settings.get("phone_auto_from_uri", not self._manual))
        layout.addWidget(self.auto_from, 2, 0, 1, 2)
        self.from_uri = QLineEdit()
        self.from_uri.setObjectName("phone_from_uri")
        self.from_uri.setPlaceholderText("sip:user@example.org")
        caption = label("SIP identity (From URI)", "settingsRowTitle")
        caption.setBuddy(self.from_uri)
        self.from_uri.setAccessibleName(caption.text())
        layout.addWidget(caption, 3, 0, 1, 2)
        layout.addWidget(self.from_uri, 4, 0, 1, 2)
        layout.addWidget(
            label(
                "Use the identity supplied by your operator if it differs from the suggestion.",
                "settingsHint",
            ),
            5,
            0,
            1,
            2,
        )
        self.warning = FeedbackLabel()
        layout.addWidget(self.warning, 6, 0, 1, 2)
        self.auto_from.toggled.connect(self._show_identity)
        self.fields["phone_host"].textChanged.connect(self._suggest)
        self.fields["phone_user"].textChanged.connect(self._suggest)
        self.from_uri.textChanged.connect(self._validate)
        port.textChanged.connect(self._validate)
        self._show_identity()
        return AdvancedSection("Advanced settings · Port, codec, SIP identity", content)

    def _suggest(self) -> None:
        if self.auto_from.isChecked():
            self.from_uri.setText(
                suggested_from_uri(
                    self.fields["phone_user"].text(), self.fields["phone_host"].text()
                )
            )

    def _show_identity(self) -> None:
        auto = self.auto_from.isChecked()
        if auto and not self.from_uri.isReadOnly():
            self._manual = self.from_uri.text() or self._manual
        self.from_uri.setReadOnly(auto)
        if auto:
            self._suggest()
        elif self._manual:
            self.from_uri.setText(self._manual)
        self._validate()

    def _validate(self) -> None:
        message = ""
        if not self.fields["phone_port"].hasAcceptableInput():
            message = "Enter a proxy port from 1 to 65535."
        elif (self.from_uri.text() or not self.auto_from.isChecked()) and not valid_from_uri(
            self.from_uri.text()
        ):
            message = "Enter a SIP identity such as sip:user@example.org."
        self.warning.set_status(message, "error")

    def get_settings(self) -> dict:
        automatic = self.auto_from.isChecked()
        return {
            "phone_enabled": self.enabled.isChecked(),
            WHATSAPP_MESSAGES: self.messages.isChecked(),
            "phone_transport": self.transport.currentData(),
            **{key: toggle.isChecked() for key, toggle in self.service_toggles.items()},
            "phone_contacts": self.contacts.toPlainText(),
            "phone_codec": self.codec.currentText(),
            "phone_max_duration": str(self.duration.value()),
            **self.profiles.get_settings(),
            "phone_prepare_greeting": self.prepare_greeting.isChecked(),
            "phone_auto_from_uri": automatic,
            "phone_from_uri": self._manual if automatic else self.from_uri.text(),
            **{key: field.text() for key, field in self.fields.items()},
        }
