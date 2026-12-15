"""SIP account credentials and transport settings, independent of call permissions."""

from __future__ import annotations

from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.phone_tools import PHONE_CODECS, suggested_from_uri, valid_from_uri
from roomkit_assistant.settings import DEFAULT_PHONE_CODEC
from roomkit_assistant.widgets.settings.controls import (
    AdvancedSection,
    FeedbackLabel,
    SettingRow,
    label,
)


class SipAccount(AdvancedSection):
    def __init__(self, settings: dict) -> None:
        content = QWidget()
        super().__init__("SIP account", content)
        sip = QVBoxLayout(content)
        sip.setContentsMargins(0, 0, 0, 0)
        sip.setSpacing(0)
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
            "phone_codec": self.codec.currentText(),
            "phone_auto_from_uri": automatic,
            "phone_from_uri": self._manual if automatic else self.from_uri.text(),
            **{key: field.text() for key, field in self.fields.items()},
        }
