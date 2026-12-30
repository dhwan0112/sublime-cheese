from typing import Any, Optional

import sublime
import sublime_plugin

from .cheese import bridge, fim


def plugin_unloaded() -> None:
    fim.unload_all()


class CheeseTriggerFimCommand(sublime_plugin.TextCommand):
    def run(self, edit: Any) -> None:
        _ = edit
        fim.schedule_fim(self.view, manual=True)


class CheeseAcceptFimCommand(sublime_plugin.TextCommand):
    def run(self, edit: Any) -> None:
        fim.accept_fim(self.view, edit)


class CheeseCancelFimCommand(sublime_plugin.TextCommand):
    def run(self, edit: Any) -> None:
        _ = edit
        fim.clear_view_fim(self.view)


class CheeseLookupManualCommand(sublime_plugin.TextCommand):
    def run(self, edit: Any) -> None:
        _ = edit
        bridge.lookup_for_view(self.view)


class CheeseValidateInputCommand(sublime_plugin.TextCommand):
    def run(self, edit: Any) -> None:
        _ = edit
        bridge.validate_view_async(self.view)


class CheeseFimListener(sublime_plugin.EventListener):
    def on_query_context(
        self,
        view: Any,
        key: str,
        operator: int,
        operand: Any,
        match_all: bool,
    ) -> Optional[bool]:
        _ = match_all
        return fim.query_fim_context(view, key, operator, operand)

    def on_modified_async(self, view: Any) -> None:
        fim.handle_modified_async(view)

    def on_selection_modified_async(self, view: Any) -> None:
        fim.handle_selection_modified_async(view)

    def on_deactivated_async(self, view: Any) -> None:
        fim.clear_view_fim(view)

    def on_close(self, view: Any) -> None:
        fim.handle_close(view)


class CheeseBridgeListener(sublime_plugin.EventListener):
    def on_load_async(self, view: Any) -> None:
        bridge.sync_view_syntax(view)

    def on_post_save_async(self, view: Any) -> None:
        settings = bridge.load_settings_dict()
        manual_exts = settings.get("manual_extensions", [".in", ".inp", ".lmp", ".nn"])
        head = view.substr(sublime.Region(0, min(view.size(), 8192)))
        bridge.sync_view_syntax(view, content=head)
        if bridge.is_manual_input_file(view.file_name(), manual_exts, content=head):
            bridge.validate_view_async(view)

    def on_hover(self, view: Any, point: int, hover_zone: int) -> None:
        bridge.handle_hover(view, point, hover_zone)

    def on_close(self, view: Any) -> None:
        bridge.clear_view_validation(view)
