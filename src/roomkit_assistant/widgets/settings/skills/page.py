"""Skill activation, marketplace and sources inside Settings integrations."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget
from shiboken6 import isValid

from roomkit_assistant.skills_sh_client import SkillsShClient, SkillsShSkill
from roomkit_assistant.widgets.dialogs import open_dialog
from roomkit_assistant.widgets.settings.controls import navigation_link
from roomkit_assistant.widgets.settings.integration_controls import (
    DetailStack,
    IntegrationCatalog,
)
from roomkit_assistant.widgets.settings.skills.marketplace import MarketplaceTab
from roomkit_assistant.widgets.settings.skills.my_skills import MySkillsTab
from roomkit_assistant.widgets.settings.skills.source_dialog import SourceDialog


class _SkillsPage(QWidget):
    def __init__(self, settings: dict, parent=None) -> None:
        super().__init__(parent)
        try:
            raw = json.loads(settings.get("skill_sources", "[]"))
        except (json.JSONDecodeError, TypeError):
            raw = []
        self._sources = (
            [s for s in raw if isinstance(s, dict) and s.get("type") in {"git", "local"}]
            if isinstance(raw, list)
            else []
        )
        try:
            raw_enabled = json.loads(settings.get("enabled_skills", "[]"))
        except (json.JSONDecodeError, TypeError):
            raw_enabled = []
        self._enabled = (
            {name for name in raw_enabled if isinstance(name, str)}
            if isinstance(raw_enabled, list)
            else set()
        )
        self._downloads: set[str] = set()
        self.editor: SourceDialog | None = None
        self._my_skills_tab = MySkillsTab(
            on_skill_toggled=self._on_skill_toggled,
            on_refresh=self._refresh_skills,
            on_add_source=self._add_source,
            on_browse_marketplace=self._browse_marketplace,
        )
        self._marketplace_tab = MarketplaceTab(
            on_install_source=self._install_marketplace_source,
            is_source_installed=self._is_marketplace_source_installed,
        )
        self.sources = IntegrationCatalog(
            "Skill sources",
            "Read skills from a Git repository or a local folder. "
            "Removing a source here keeps its files on disk.",
            "+ Add source",
            "No skill sources yet",
            "Add a local folder or a Git repository to discover skills.",
            "sparkles",
        )
        self.sources.add_requested.connect(self._add_source)
        self.sources.edit_requested.connect(self._show_edit)
        self.sources.remove_requested.connect(self._remove_source)
        overview_layout = QVBoxLayout(self)
        overview_layout.setContentsMargins(0, 0, 0, 0)
        overview_layout.setSpacing(20)
        self.overview_back = navigation_link("← Back to skills")
        self.overview_back.clicked.connect(lambda: self.show_view(0))
        self.overview_back.hide()
        overview_layout.addWidget(self.overview_back, 0, Qt.AlignLeft)
        self.views = DetailStack()
        for view in (self._my_skills_tab, self._marketplace_tab, self.sources):
            self.views.addWidget(view)
        overview_layout.addWidget(self.views)
        self.sources_link = navigation_link("Manage sources →")
        self.sources_link.clicked.connect(lambda: self.show_view(2))
        overview_layout.addWidget(self.sources_link, 0, Qt.AlignLeft)
        for source in self._sources:
            self._append_source(source)
        self._refresh_skills()

    def show_view(self, index: int, *, added: dict | None = None) -> None:
        self.views.setCurrentIndex(index)
        self.overview_back.setVisible(index != 0)
        self.sources_link.setVisible(index == 0)
        if index == 1 and not self._marketplace_tab.loaded:
            self._marketplace_tab.load()
        if index == 0:
            self._my_skills_tab.refresh(self._sources, self._enabled, added=added)
            self._refresh_source_entries()

    def _browse_marketplace(self) -> None:
        self.show_view(1)
        self._marketplace_tab._search_input.setFocus()

    def _source_entry(self, source: dict) -> tuple[str, str, str, str]:
        name = source.get("label") or "Unnamed source"
        if source.get("type") == "local":
            exists = bool(source.get("path")) and Path(source["path"]).is_dir()
            return (
                name,
                "Local folder",
                "Available" if exists else "Folder missing",
                "success" if exists else "error",
            )
        from roomkit_assistant.skill_manager import get_repos_dir, repo_dir_name

        url = source.get("url", "")
        exists = bool(url) and (get_repos_dir() / repo_dir_name(url)).is_dir()
        return (
            name,
            "Git repository",
            "Downloaded" if exists else "Download needed",
            "success" if exists else "neutral",
        )

    def _append_source(self, source: dict) -> None:
        self.sources.append(*self._source_entry(source))

    def _refresh_source_entries(self) -> None:
        for i, source in enumerate(self._sources):
            self.sources.update_entry(i, *self._source_entry(source))

    # -- source management ---------------------------------------------------

    def _add_source(self) -> None:
        self._open_editor(None)

    def _show_edit(self, row: int) -> None:
        if 0 <= row < len(self._sources):
            self._open_editor(row)

    def _open_editor(self, row: int | None) -> None:
        def duplicate(source: dict) -> bool:
            other = (
                self._matching_git_source_index(source["url"])
                if source["type"] == "git"
                else self._matching_local_source_index(source["path"])
            )
            return other >= 0 and other != row

        original = self._sources[row] if row is not None else None
        dialog = SourceDialog(self, original, duplicate, self._downloads)
        self.editor = dialog

        def commit() -> None:
            source = dialog.result_source
            if row is None:
                self._sources.append(source)
                self._append_source(source)
                self.show_view(0, added=source)
            else:
                self._sources[row] = source
                self.sources.search.clear()
                self._refresh_skills()

        dialog.accepted.connect(commit)
        dialog.finished.connect(self._editor_closed)
        open_dialog(dialog)

    def _editor_closed(self) -> None:
        self.editor = None
        self._refresh_source_entries()

    def _remove_source(self, row: int) -> None:
        if row < 0 or row >= len(self._sources):
            return
        self._sources.pop(row)
        self.sources.remove(row)
        self._refresh_skills()

    def _matching_git_source_index(self, url: str) -> int:
        from roomkit_assistant.skill_manager import repo_dir_name

        target = repo_dir_name(url)
        for idx, src in enumerate(self._sources):
            if src.get("type") != "git":
                continue
            src_url = src.get("url", "")
            if src_url and repo_dir_name(src_url) == target:
                return idx
        return -1

    def _matching_local_source_index(self, path: str) -> int:
        for idx, src in enumerate(self._sources):
            if src.get("type") != "local" or not src.get("path"):
                continue
            try:
                if Path(src["path"]).samefile(path):
                    return idx
            except OSError:
                if src["path"] == path:
                    return idx
        return -1

    def _is_marketplace_source_installed(self, skill: SkillsShSkill) -> bool:
        from roomkit_assistant.skill_manager import (
            get_repos_dir,
            repo_dir_name,
            well_known_skill_dir,
        )

        github_url = skill.github_url
        if github_url:
            return (
                self._matching_git_source_index(github_url) >= 0
                and (get_repos_dir() / repo_dir_name(github_url)).is_dir()
            )

        if skill.is_well_known_source:
            dest = well_known_skill_dir(skill.source, skill.skill_id)
            return self._matching_local_source_index(str(dest)) >= 0 and dest.is_dir()
        return False

    async def _install_marketplace_source(self, skill: SkillsShSkill) -> None:
        github_url = skill.github_url
        if github_url:
            await self._install_git_marketplace_source(skill, github_url)
        elif skill.is_well_known_source:
            await self._install_well_known_marketplace_source(skill)
        else:
            raise ValueError("Unsupported skills.sh source type")
        if isValid(self):  # the Settings dialog may have closed meanwhile
            self._refresh_skills()

    async def _install_git_marketplace_source(
        self,
        skill: SkillsShSkill,
        github_url: str,
    ) -> None:
        from roomkit_assistant.skill_git import clone_repo, pull_repo
        from roomkit_assistant.skill_manager import get_repos_dir, repo_dir_name

        dest = get_repos_dir() / repo_dir_name(github_url)
        if dest.exists():
            ok = await pull_repo(dest)
            if not ok:
                raise RuntimeError("Git update failed")
        else:
            await clone_repo(github_url)
        # Only now: a failed download left a source with nothing behind it.
        src: dict = {
            "type": "git",
            "url": github_url,
            "path": "",
            "label": f"skills.sh · {skill.source}",
        }
        if not isValid(self):
            _save_source_after_close(src)
        elif self._matching_git_source_index(github_url) < 0:
            self._sources.append(src)
            self._append_source(src)

    async def _install_well_known_marketplace_source(self, skill: SkillsShSkill) -> None:
        resolved = await SkillsShClient().with_install_url(skill)
        install_url = resolved.install_url
        if not install_url:
            raise ValueError("skills.sh page does not expose a well-known install URL")

        from roomkit_assistant.skill_well_known import install_well_known_skill

        dest = await install_well_known_skill(
            install_url,
            skill_name=skill.skill_id,
            source=skill.source,
        )
        src: dict = {
            "type": "local",
            "url": "",
            "path": str(dest),
            "label": f"skills.sh · {skill.source}/{skill.skill_id}",
        }
        if not isValid(self):
            # Settings closed during the download and already saved its
            # sources: record this one directly, or the skill sits on disk
            # unused.
            _save_source_after_close(src)
            return
        if self._matching_local_source_index(src["path"]) < 0:
            self._sources.append(src)
            self._append_source(src)

    # -- My Skills: discovery & cards ----------------------------------------

    def _on_skill_toggled(self, name: str, checked: bool) -> None:
        if checked:
            self._enabled.add(name)
        else:
            self._enabled.discard(name)

    def _refresh_skills(self) -> None:
        """Re-scan sources and rebuild the skill card grid."""
        self._my_skills_tab.refresh(self._sources, self._enabled)
        self._refresh_source_entries()

    # -- serialization -------------------------------------------------------

    def get_sources_json(self) -> str:
        """Return source configs as a JSON string for saving, without one
        added and never filled in."""
        filled = [s for s in self._sources if s.get("url") or s.get("path") or s.get("label")]
        return json.dumps(filled)

    def get_enabled_json(self) -> str:
        """Return enabled skill names as a JSON string for saving."""
        return json.dumps(sorted(self._enabled))

    def get_settings(self) -> dict:
        """Return this page's settings slice."""
        return {
            "skill_sources": self.get_sources_json(),
            "enabled_skills": self.get_enabled_json(),
        }


def _save_source_after_close(src: dict) -> None:
    """Add *src* to the saved skill sources, unless it is one of them."""
    from roomkit_assistant.settings import load_setting, save_settings

    try:
        sources = json.loads(load_setting("skill_sources") or "[]")
    except (TypeError, ValueError):
        sources = []
    place = "url" if src["type"] == "git" else "path"
    if any(s.get("type") == src["type"] and s.get(place) == src[place] for s in sources):
        return
    sources.append(src)
    save_settings({"skill_sources": json.dumps(sources)})
