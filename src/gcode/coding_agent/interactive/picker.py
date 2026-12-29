"""A list above the input, where the user picks one thing."""

from collections.abc import Callable, Sequence

from textual.widgets import OptionList

from gcode.coding_agent.interactive.clean_text import clean_text


class Picker(OptionList, can_focus=False):
    """It is always there, but hidden until `open`. The keys come from the input."""

    def __init__(self) -> None:
        # Without markup=False, Textual reads words such as [1m] as formatting
        super().__init__(markup=False, compact=True)
        self.display = False
        self._on_pick: Callable[[int], None] = lambda index: None
        self._on_tab: Callable[[int], None] | None = None

    @property
    def is_open(self) -> bool:
        return self.display

    @property
    def uses_tab(self) -> bool:
        return self.is_open and self._on_tab is not None

    def open(
        self,
        choices: Sequence[str],
        current: int,
        on_pick: Callable[[int], None],
        on_tab: Callable[[int], None] | None = None,
    ) -> None:
        """Show the choices, and call `on_pick` with the number of the picked one. When
        the user takes it with Tab, call `on_tab` instead."""
        self.set_options(clean_text(choice) for choice in choices)
        self.highlighted = current
        self._on_pick = on_pick
        self._on_tab = on_tab
        self.display = True

    def close(self) -> None:
        self.display = False

    def action_select(self) -> None:
        """Pick the highlighted one. Textual also calls this after a click."""
        self.close()
        if self.highlighted is not None:
            self._on_pick(self.highlighted)

    def action_tab(self) -> None:
        self.close()
        if self.highlighted is not None and self._on_tab is not None:
            self._on_tab(self.highlighted)
