"""Resizable Settings workspace with grouped navigation and save-on-close."""

from __future__ import annotations

import copy
import json
from typing import cast

from PySide6.QtCore import QEvent, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import agent_assignments, agent_whatsapp_permissions, desktop_profiles
from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.settings import awaits_first_save, load_settings, save_settings
from roomkit_assistant.task_model import model_label
from roomkit_assistant.theme_live import apply_theme, bind_theme
from roomkit_assistant.widgets.navigation_brand import NavigationBrand
from roomkit_assistant.widgets.settings.controls import label
from roomkit_assistant.widgets.settings.integrations_page import INTEGRATION_TABS, IntegrationsPage
from roomkit_assistant.widgets.settings.navigation import SettingsNavigation
from roomkit_assistant.widgets.settings.page_registry import PAGE_SPECS
from roomkit_assistant.widgets.settings.search import SearchResult, SearchResults, find_settings
from roomkit_assistant.widgets.settings.style import settings_colors, settings_stylesheet
from roomkit_assistant.widgets.settings.tools_skills_page import TOOL_TABS, ToolsSkillsPage


def _same(saved: object, shown: object) -> bool:
    """Equal, or the same JSON written differently."""
    if saved == shown:
        return True
    if not isinstance(saved, str) or not isinstance(shown, str):
        return False
    try:
        return bool(json.loads(saved) == json.loads(shown))
    except ValueError:
        return False


class SettingsPanel(QDialog):
    """Each page has a stable identity, independent of sidebar group headings."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsPanel")
        self.setWindowTitle("Settings — roomkit assistant")
        self.setModal(True)
        self._restore_size()
        self._settings = load_settings()
        self._opened = dict(self._settings)
        self._shown: dict[str, dict] = {}  # what each page held once built
        self._pending_profiles: dict[str, str] = {}
        self._whatsapp_origin: QWidget | None = None
        bind_theme(self, self._apply_style)
        self._specs = {spec.key: spec for spec in PAGE_SPECS}
        self._current_page_key = "general"
        self._stack = QStackedWidget()
        self._page_widgets: dict[str, QWidget] = {}  # the pages built so far
        self._page_layouts: dict[str, QVBoxLayout] = {}
        self._scrolls: dict[str, QScrollArea] = {}
        self._sidebar = SettingsNavigation(PAGE_SPECS)
        self._breadcrumb = label("", "settingsBreadcrumb", wrap=False)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search settings…")
        self._search.setAccessibleName("Search settings")
        self._search.setClearButtonEnabled(True)
        self._search.setToolTip("Find a setting by name or keyword. Ctrl/Cmd+K or Ctrl/Cmd+F.")
        search_action = self._search.addAction(QIcon(), QLineEdit.LeadingPosition)
        search_action.setText("Search settings")
        search_action.triggered.connect(self._focus_search)
        bind_theme(
            self._search,
            lambda: search_action.setIcon(
                svg_icon("magnifying-glass", settings_colors()["muted"], 18)
            ),
        )
        self._search_results = SearchResults()
        self._search_notice = label("", "settingsSearchNotice")
        self._search_notice.hide()
        self._highlighted: QWidget | None = None
        self._highlight_timer = QTimer(self)
        self._highlight_timer.setSingleShot(True)
        self._highlight_timer.timeout.connect(self._clear_highlight)
        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.timeout.connect(self._focus_search_target)
        self._pending_target: QWidget | None = None
        self._save_hint = label(
            "Theme changes apply immediately. Other changes are saved on close.",
            "settingsSaveHint",
        )
        content = QHBoxLayout(self)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        content.addWidget(self._build_sidebar())
        content.addWidget(self._build_workspace(), 1)
        self._build_page_frames()
        self._sidebar.page_selected.connect(self._on_page_changed)
        self._sidebar.itemClicked.connect(lambda _: self._search.clear())
        self._search.textChanged.connect(self._search_changed)
        self._search_results.activated.connect(self._open_search_result)
        self._search.installEventFilter(self)
        self._search_results.list.installEventFilter(self)
        for sequence in (QKeySequence(QKeySequence.Find), QKeySequence("Ctrl+K")):
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._focus_search)
        self._sidebar.select_page("general")

    def _apply_style(self) -> None:
        self.setStyleSheet(settings_stylesheet(str(QSettings().value("room/theme", "dark"))))

    def _navigate(self, key: str) -> None:
        key, _, section = key.partition(":")
        # Keep links from older permission previews and notifications working.
        if key == "integrations" and section in TOOL_TABS:
            key = "tools_skills"
        self._sidebar.select_page(key)
        page = self.page(key)
        if key == "conversation" and section == "agent":
            self._pending_target = page.agent
            self._focus_timer.start(0)
        if key == "conversation" and section == "personality":
            page.tabs.bar.setCurrentIndex(3)
        if key in ("tools_skills", "integrations"):
            tabs = TOOL_TABS if key == "tools_skills" else INTEGRATION_TABS
            if section in tabs:
                page.tabs.bar.setCurrentIndex(tabs[section])
                page.reveal_search_target()
                self._scrolls[key].verticalScrollBar().setValue(0)
        if key == "tools_skills" and section == "folders":
            page.show_folders()
        if key == "integrations" and section == "calls":
            page.tabs.bar.setCurrentIndex(INTEGRATION_TABS["communications"])
            page.reveal_search_target("communications.calls.profiles.choice")
            self._pending_target = page.communications.calls.profiles.choice
            self._focus_timer.start(0)
        if key == "agent_profiles":
            page.reveal_search_target()
            self._scrolls[key].verticalScrollBar().setValue(0)
        if key == "diagnostics":
            page.tabs.bar.setCurrentIndex(2 if section == "telemetry" else 0)
            page.reveal_search_target()
        if key == "models":
            if section in ("llms", "mirai"):
                page.llms.browse("mirai" if section == "mirai" else "hf")
            page.tabs.bar.setCurrentIndex({"llms": 1, "mirai": 1, "components": 2}.get(section, 0))
            page.models.clear_filters()

    def _restore_size(self) -> None:
        screen = self.screen()
        available = screen.availableGeometry().size() if screen else QSize(1280, 900)
        minimum = QSize(820, 620).boundedTo(available)
        self.setMinimumSize(minimum)
        saved = QSettings().value("ui/settings_size")
        size = saved if isinstance(saved, QSize) and saved.isValid() else QSize(1060, 820)
        self.resize(size.expandedTo(minimum).boundedTo(available))

    def _build_page_frames(self) -> None:
        """An empty scroll area per page, in the dialog before any page (``page``)."""
        for spec in PAGE_SPECS:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.NoFrame)
            self._stack.addWidget(scroll)
            # Keep long legacy provider forms scrollable while the pages migrate.
            container = QWidget()
            layout = QVBoxLayout(container)
            layout.setContentsMargins(32, 28, 32, 28)
            scroll.setWidget(container)
            self._scrolls[spec.key] = scroll
            self._page_layouts[spec.key] = layout

    def page(self, key: str) -> QWidget:
        """The page *key*, built the first time it is asked for.

        Under the app's stylesheet Qt restyles a widget, with all it holds,
        each time it changes parent: building every page made Settings take
        seconds to open on Windows.  It now builds the page it shows, and the
        others when navigation, search or a link reaches them, each straight
        into its frame already in the dialog, so it moves only once.
        """
        page = self._page_widgets.get(key)
        if page is not None:
            return page
        if key == "integrations":
            # Google edits the MCP list, Apple and Communications share built-in controls.
            catalog = cast(ToolsSkillsPage, self.page("tools_skills"))
            page = IntegrationsPage(self._settings, catalog=catalog)
        else:
            page = self._specs[key].create(self._settings)
        self._page_widgets[key] = page
        self._page_layouts[key].addWidget(page)
        if hasattr(page, "get_settings"):
            # Before linking: what another page's pending edits change here is an edit.
            self._shown[key] = copy.deepcopy(page.get_settings())
        if hasattr(page, "navigate_requested"):
            page.navigate_requested.connect(self._navigate)
        self._link_pages(key, page)
        return page

    def _link_pages(self, key: str, page: QWidget) -> None:
        """What a page takes from another's pending edits, whichever is built first."""
        if key == "general":
            page.theme_picker.theme_changed.connect(apply_theme)
        if key == "models":
            # A token typed in Providers & keys serves downloads before Settings saves it.
            page.llms.token = self._huggingface_token
            page.llms.pending = self._pending_models
            page.llms.use_requested.connect(self._use_local_model)
            page.models.token = self._huggingface_token
        if key == "conversation":
            page.voice._local.phonon.token = self._huggingface_token
            page.voice._local.mlx.token = self._huggingface_token
            for field in page.llm_fields().values():
                field.library_link.clicked.connect(
                    lambda checked=False, f=field: self._browse_for(f.role, f.current())
                )
        audio = self._page_widgets.get("audio")
        conversation = self._page_widgets.get("conversation")
        if key in ("audio", "conversation") and audio and conversation:
            voice = conversation.voice

            def sync_vad() -> None:
                audio.processing.set_stt_provider(
                    voice._current_stt_provider(), voice._local.vc_stt_model.currentData() or ""
                )

            voice.vc_stt_provider.currentIndexChanged.connect(sync_vad)
            voice._local.vc_stt_model.currentIndexChanged.connect(sync_vad)
            sync_vad()
        privacy = self._page_widgets.get("privacy")
        integrations = self._page_widgets.get("integrations")
        profiles = self._page_widgets.get("agent_profiles")
        if key == "agent_profiles":
            page.return_chat.clicked.connect(self._return_whatsapp)
            self._scrolls[key].viewport().installEventFilter(self)
            page.editor.permissions.navigate.connect(self._open_permission)
            page.editor.memory.privacy_requested.connect(lambda: self._navigate("privacy"))
            page.assignments.change_requested.connect(self._assign_whatsapp)
            page.assignments.open_requested.connect(
                lambda target: self._open_permission(
                    agent_whatsapp_permissions.CHAT, "agent_id", target
                )
            )
            page.editor.tabs.current_changed.connect(self._profile_tab_changed)
            page.default_requested.connect(self._set_call_default)
            page.chat_requested.connect(self._set_chat_default)
        if key in ("conversation", "agent_profiles") and conversation and profiles:
            profiles.profiles_changed.connect(conversation.set_profiles)
            conversation.profile_selected.connect(profiles.set_chat_default)
            if profiles.profiles:
                conversation.set_profiles(profiles.profiles)
                if conversation.agent.currentData():
                    profiles.set_chat_default(conversation.agent.currentData())
        if key == "integrations":
            for choice in page.communications.agent_pickers:
                choice.manage.clicked.connect(
                    lambda checked=False, picker=choice: self._manage_whatsapp(
                        picker.choice, picker.effective
                    )
                )
            page.communications.calls.profiles.manage.clicked.connect(
                lambda: self._navigate("agent_profiles")
            )
        if key in ("integrations", "agent_profiles") and integrations and profiles:
            picker = integrations.communications.calls.profiles
            for choice in integrations.communications.agent_pickers:
                choice.set_profiles(profiles.profiles)
            profiles.profiles_changed.connect(picker.set_profiles)
            picker.selected.connect(profiles.set_default)
            if profiles.profiles:
                picker.set_profiles(profiles.profiles)
                profiles.set_default(picker.current)
        if key in ("privacy", "integrations") and privacy and integrations:
            privacy.conversation_memory.toggled.connect(integrations.events.set_memory)
            integrations.events.set_memory(privacy.conversation_memory.isChecked())
        diagnostics = self._page_widgets.get("diagnostics")
        if key in ("privacy", "diagnostics") and privacy and diagnostics:
            privacy.recording_directory_changed.connect(diagnostics.set_recording_directory)
            diagnostics.set_recording_directory(privacy.output_dir.text())

    def _profile_tab_changed(self, index: int) -> None:
        if index == 4:
            self._preview_permissions()
        if index == 5:
            self._show_assignments()
            QTimer.singleShot(0, self, self._reveal_profile_tabs)
        if index == 6:
            self._show_memory()
        if index == 1:
            # Wait until SettingsTabs has laid out the list and its toolbar.
            QTimer.singleShot(0, self, self._reveal_agent_tools)

    def _show_memory(self) -> None:
        pending = self._settings.copy()
        if privacy := self._page_widgets.get("privacy"):
            pending.update(privacy.get_settings())
        if integrations := self._page_widgets.get("integrations"):
            pending.update(integrations.communications.agent_assignments())
        self._page_widgets["agent_profiles"].editor.memory.refresh(pending)
        QTimer.singleShot(0, self, self._reveal_profile_tabs)

    def _preview_permissions(self) -> None:
        # Only read existing drafts. Building Communications would inspect linked devices.
        pending = self._settings.copy()
        for key in ("providers", "privacy", "conversation", "tools_skills", "integrations"):
            if page := self._page_widgets.get(key):
                pending.update(page.get_settings())
        self._page_widgets["agent_profiles"].preview_permissions(pending)
        QTimer.singleShot(0, self, self._reveal_profile_tabs)

    def _reveal_profile_tabs(self) -> None:
        page = self._page_widgets["agent_profiles"]
        editor = page.editor
        if (
            editor.permissions.isVisible()
            or editor.assignments.isVisible()
            or editor.memory.isVisible()
        ):
            scroll = self._scrolls["agent_profiles"]
            bar = editor.tabs.bar if editor.permissions.isVisible() else page.back
            scroll.verticalScrollBar().setValue(
                bar.mapTo(scroll.widget(), bar.rect().topLeft()).y() - 6
            )

    def _show_assignments(self, *, reset: bool = True) -> None:
        page = self._page_widgets["agent_profiles"]
        integrations = self._page_widgets.get("integrations")
        comm = integrations.communications if integrations else None
        settings = comm.agent_assignments() if comm else self._settings
        page.update_assignments(settings)
        page.assignments.refresh(settings, comm.group_title if comm else None, reset=reset)

    def _assign_whatsapp(self, binding: agent_assignments.Binding, key: str | None) -> None:
        page = self._page_widgets["agent_profiles"]
        integrations = self._page_widgets.get("integrations")
        comm = integrations.communications if integrations else None
        settings = comm.agent_assignments() if comm else self._settings
        patch = {}
        if not key or (key != CONVERSATION and key in page.profiles):
            patch = agent_assignments.reassign(settings, binding, key)
        if patch:
            if comm:
                comm.set_agent(binding.target, key)
            else:
                # Keep the draft available to a Communications page built later.
                self._pending_profiles.update(patch)
                self._settings.update(patch)
        self._show_assignments(reset=False)
        if not patch:
            page.assignments.problem.set_status(
                "Assignment changed. Review the current WhatsApp settings.", "error"
            )

    def _open_permission(
        self, target: str, key: str, assignment: agent_whatsapp_permissions.Assignment | None
    ) -> None:
        editor = self._page_widgets["agent_profiles"].editor
        focus = None
        if target == "profile:memory":
            editor.tabs.bar.setCurrentIndex(6)
        elif target == "profile:text":
            editor.tabs.bar.setCurrentIndex(0)
            focus = editor.text.provider
        elif target == "profile:tools":
            editor.tabs.bar.setCurrentIndex(1)
            editor.tools.reveal("web_search" if key == "call_search" else key)
            focus = editor.tools.search
        elif target == "profile:whatsapp":
            editor.tabs.bar.setCurrentIndex(3)
            focus = editor.call_text
        elif target == agent_whatsapp_permissions.CHAT:
            self._navigate("integrations:communications")
            focus = self.page("integrations").communications.open_assignment(assignment, key)
        else:
            self._navigate(target)
            page, _, section = target.partition(":")
            if page == "conversation":
                self.page(page).tabs.bar.setCurrentIndex(
                    {"voice": 0, "text": 1, "images": 2}[section]
                )
            elif target == "tools_skills:tools":
                tools = self.page(page).tools
                focus = tools.toggles.get("web_search" if key == "call_search" else key)
                if focus:
                    tools.reveal(focus)
                if focus and not focus.isVisibleTo(tools):
                    focus = None
        if focus is not None:
            self._pending_target = focus
            self._focus_timer.start(0)

    def _reveal_agent_tools(self) -> None:
        editor = self._page_widgets["agent_profiles"].editor
        if editor.tools.isVisible():
            scroll = self._scrolls["agent_profiles"]
            scroll.ensureWidgetVisible(editor.tabs, 0, 8)
            # On short screens keep the search bar and tabs above the scrollable list.
            scroll.ensureWidgetVisible(editor.tabs.bar, 0, 8)

    def _manage_whatsapp(self, origin: QWidget, key: str) -> None:
        self._whatsapp_origin = origin
        self._navigate("agent_profiles")
        self.page("agent_profiles").open_whatsapp(key)

    def _return_whatsapp(self) -> None:
        self._navigate("integrations")
        self._pending_target = self._whatsapp_origin
        self._focus_timer.start(0)

    def _set_call_default(self, key: str) -> None:
        if integrations := self._page_widgets.get("integrations"):
            picker = integrations.communications.calls.profiles
            picker.choice.setCurrentIndex(picker.choice.findData(key))
        else:
            # Avoid constructing or saving unrelated integrations for one assignment.
            self._pending_profiles["phone_profile_id"] = key
            self._settings["phone_profile_id"] = key
            self.page("agent_profiles").set_default(key)

    def _set_chat_default(self, key: str) -> None:
        if conversation := self._page_widgets.get("conversation"):
            conversation.agent.setCurrentIndex(conversation.agent.findData(key))
        else:
            self._pending_profiles[desktop_profiles.SETTING] = key
            self._settings[desktop_profiles.SETTING] = key
            self.page("agent_profiles").set_chat_default(key)

    def _pending_models(self) -> dict:
        pending = self._settings.copy()
        for key in ("conversation", "agent_profiles"):
            if page := self._page_widgets.get(key):
                pending.update(page.get_settings())
        return pending

    def _browse_for(self, role: str, provider: str) -> None:
        self._navigate("models:mirai" if provider == "uzu" else "models:llms")
        self.page("models").llms.destination = role

    def _use_local_model(self, role: str, provider: str, reference: str) -> None:
        page = self.page("conversation")
        voice = page.voice
        switch = role in {"conversation", "background"} and voice.mode_picker.value() == "realtime"
        enable = role == "background" and not voice._agent.background.isChecked()
        if switch or enable:
            changes = []
            if switch:
                changes.append("switch from Realtime to Voice Channel")
            if enable:
                changes.append("enable background work")
            if (
                QMessageBox.question(
                    self,
                    "Change voice settings?",
                    "To use this model, " + " and ".join(changes) + "?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            voice.mode_picker.set_value("voice_channel")
            if enable:
                voice._agent.background.setChecked(True)
        fields = page.llm_fields()[role]
        fields.choose_local(provider, reference)
        self._navigate("conversation")
        page.tabs.bar.setCurrentIndex({"text": 1, "task": 4}.get(role, 0))
        if role in {"conversation", "background"}:
            voice.pipeline_tabs.bar.setCurrentIndex(3 if role == "background" else 1)
        self._pending_target = fields.fields[f"{provider}_model"]
        self._focus_timer.start(0)

    def _huggingface_token(self) -> str:
        providers = self._page_widgets.get("providers")
        if providers is None:
            return str(self._settings.get("huggingface_token", "") or "").strip()
        return str(providers.fields["huggingface_token"].text()).strip()

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("settingsSidebar")
        sidebar.setFixedWidth(228)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        brand = QHBoxLayout()
        brand.setContentsMargins(22, 25, 22, 21)
        brand.addWidget(NavigationBrand())
        layout.addLayout(brand)
        title = label("Settings", "settingsNavTitle", wrap=False)
        title.setContentsMargins(22, 0, 22, 6)
        layout.addWidget(title)
        search_row = QHBoxLayout()
        search_row.setContentsMargins(12, 4, 12, 8)
        search_row.addWidget(self._search)
        layout.addLayout(search_row)
        layout.addWidget(self._sidebar, 1)
        layout.addWidget(label("Your desktop voice assistant", "settingsVersion"))
        return sidebar

    def _build_workspace(self) -> QWidget:
        workspace = QWidget()
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        toolbar = QFrame()
        toolbar.setObjectName("settingsToolbar")
        top = QHBoxLayout(toolbar)
        top.setContentsMargins(32, 18, 32, 18)
        top.addWidget(self._breadcrumb)
        top.addStretch()
        layout.addWidget(toolbar)
        self._search_notice.setContentsMargins(32, 10, 32, 10)
        layout.addWidget(self._search_notice)
        self._content_stack = QStackedWidget()
        self._content_stack.addWidget(self._stack)
        self._content_stack.addWidget(self._search_results)
        layout.addWidget(self._content_stack, 1)
        footer = QFrame()
        footer.setObjectName("settingsFooter")
        bottom = QHBoxLayout(footer)
        bottom.setContentsMargins(32, 12, 24, 12)
        bottom.setSpacing(16)
        bottom.addWidget(self._save_hint, 1)
        self._done_button = QPushButton("Done")
        self._done_button.setAutoDefault(False)
        self._done_button.setCursor(Qt.PointingHandCursor)
        self._done_button.clicked.connect(self.accept)
        bottom.addWidget(self._done_button)
        layout.addWidget(footer)
        return workspace

    def _on_page_changed(self, key: str) -> None:
        self._current_page_key = key
        self._search.clear()
        self._search_notice.hide()
        self._clear_highlight()
        spec = self._specs[key]
        page = self.page(key)
        self._stack.setCurrentWidget(self._scrolls[key])
        if key == "integrations" and (library := self._page_widgets.get("agent_profiles")):
            for choice in page.communications.agent_pickers:
                choice.set_profiles(library.profiles)
        if key == "agent_profiles":
            page.return_chat.hide()
            pending = self._settings.copy()
            for source_key in ("conversation", "providers", "tools_skills"):
                if source_page := self._page_widgets.get(source_key):
                    pending.update(source_page.get_settings())
            if integrations := self._page_widgets.get("integrations"):
                page.update_assignments(integrations.communications.agent_assignments())
                pending.update(integrations.account_settings())
                pending.update(integrations.acp.get_settings())
            page.editor.refresh(pending)
            if page.editor.tabs.bar.currentIndex() == 4:
                self._preview_permissions()
            if page.editor.tabs.bar.currentIndex() == 5:
                self._show_assignments()
            if page.editor.tabs.bar.currentIndex() == 6:
                self._show_memory()
        if key == "integrations" and (conversation := self._page_widgets.get("conversation")):
            page.events.set_task_model(model_label(conversation.get_settings()))
        self._breadcrumb.setText(f"Settings  /  {spec.group}  /  {spec.title}")
        if spec.refresh:
            getattr(page, spec.refresh)()

    def review_whatsapp_requests(self) -> None:
        """Reuse the account-aware navigation and focus the live review list."""
        self._search.clear()
        self._sidebar.select_page("integrations")
        page = self.page("integrations")
        page.tabs.bar.setCurrentIndex(INTEGRATION_TABS["communications"])
        page.reveal_search_target("communications.guests.pending")
        guests = page.communications.guests
        if guests.pending.isVisibleTo(page):
            guests.review_requests()
            self._pending_target = guests.pending
        else:
            self._pending_target = page.communications.whatsapp_fallback
        self._focus_timer.start(0)

    def _focus_search(self) -> None:
        self._search.setFocus(Qt.ShortcutFocusReason)
        self._search.selectAll()

    def _search_changed(self, text: str) -> None:
        self._search_notice.hide()
        self._clear_highlight()
        searching = bool(text.strip())
        self._content_stack.setCurrentIndex(1 if searching else 0)
        if searching:
            self._breadcrumb.setText("Settings  /  Search")
            self._search_results.show_results(find_settings(PAGE_SPECS, text))
        else:
            spec = self._specs[self._current_page_key]
            self._breadcrumb.setText(f"Settings  /  {spec.group}  /  {spec.title}")
            self._search_results.show_results([])

    @staticmethod
    def _resolve(page: QWidget, path: str):
        value = page
        for part in path.split("."):
            value = value[part] if isinstance(value, dict) else getattr(value, part)
        return value

    def _open_search_result(self, result: SearchResult) -> None:
        self._search.clear()
        self._sidebar.select_page(result.page)
        page = self.page(result.page)
        target = result.target
        if result.page == "models" and target.control in ("llms.mirai_search", "llms.search"):
            page.llms.browse("mirai" if target.control == "llms.mirai_search" else "hf")
        for path, index in target.tabs:
            self._resolve(page, path).bar.setCurrentIndex(index)
        if result.page in {"providers", "integrations", "tools_skills"}:
            page.reveal_search_target(target.control)
        elif hasattr(page, "reveal_search_target"):
            page.reveal_search_target()
        if target.disclosure:
            self._resolve(page, target.disclosure).set_expanded(True)
        widget = self._resolve(page, target.control) if target.control else page
        if result.page == "tools_skills" and target.control.startswith("tools."):
            page.tools.reveal(widget)
        if (not widget.isVisibleTo(page) or not widget.isEnabled()) and target.fallback:
            widget = self._resolve(page, target.fallback)
            self._search_notice.setText(target.unavailable)
        else:
            self._search_notice.setText(f"Found: {target.title}")
        self._search_notice.show()
        self._pending_target = widget
        # Wait for tab/disclosure layout before scrolling and placing keyboard focus.
        self._focus_timer.start(0)

    def _focus_search_target(self) -> None:
        widget = self._pending_target
        if widget is None:
            return
        self._pending_target = None
        for scroll in self._scrolls.values():
            if scroll.isAncestorOf(widget):
                scroll.ensureWidgetVisible(widget, 16, 32)
                break
        focus = widget
        if focus.focusPolicy() == Qt.NoFocus:
            focus = next(
                (
                    child
                    for child in widget.findChildren(QWidget)
                    if child.focusPolicy() != Qt.NoFocus
                    and child.isVisibleTo(widget)
                    and child.isEnabled()
                ),
                widget,
            )
        focus.setFocus(Qt.ShortcutFocusReason)
        self._highlighted = widget
        widget.setProperty("settingsSearchHit", True)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
        self._highlight_timer.start(2200)

    def _clear_highlight(self) -> None:
        self._focus_timer.stop()
        self._pending_target = None
        if self._highlighted is not None:
            widget = self._highlighted
            widget.setProperty("settingsSearchHit", False)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
            self._highlighted = None
        self._highlight_timer.stop()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Resize and watched is self._scrolls["agent_profiles"].viewport():
            self._page_widgets["agent_profiles"].editor.permissions.fit_table()
        if event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._search_results.activate_current()
                return True
            if event.key() == Qt.Key_Escape and self._search.text():
                self._search.clear()
                self._focus_search()
                return True
            if (
                watched is self._search
                and event.key() == Qt.Key_Down
                and self._search_results.list.count()
                and self._content_stack.currentIndex() == 1
            ):
                self._search_results.list.setFocus(Qt.TabFocusReason)
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape and self._search.text():
            self._search.clear()
            self._focus_search()
            event.accept()
            return
        super().keyPressEvent(event)

    def done(self, result: int) -> None:
        if profiles := self._page_widgets.get("agent_profiles"):
            profiles.editor.tools.cancel_pending()
        if integrations := self._page_widgets.get("integrations"):
            integrations.accounts.cancel_pending()
            integrations.microsoft.cancel_pending()
            if integrations.apple is not None:
                integrations.apple.cancel_pending()
        # Esc, Done, and the title-bar close all save exactly once.
        self._save()
        QSettings().setValue("ui/settings_size", self.size())
        super().done(result)

    def _save(self) -> None:
        # A picker built after an assignment owns the latest choice.
        settings = dict(self._pending_profiles)
        for key, page in self._page_widgets.items():
            if hasattr(page, "get_settings"):
                shown = self._shown[key]
                settings.update(
                    (name, value)
                    for name, value in page.get_settings().items()
                    if self._to_save(name, value, shown.get(name, self._opened.get(name)))
                )
        save_settings(settings)

    def _to_save(self, name: str, value: object, shown: object) -> bool:
        """Whether closing Settings writes *name*, which its page first showed as *shown*.

        A value left alone is not written back: the assistant, a finished install or
        another window may have changed it since, and an empty one follows its default.
        """
        if value != shown or awaits_first_save(name):
            return True
        # The page could not show what was saved, such as a voice no longer offered.
        # Save what the user saw instead of running something else.
        saved = self._opened.get(name)
        return saved not in ("", None) and not _same(saved, shown)
