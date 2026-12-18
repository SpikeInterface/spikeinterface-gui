"""The web layout keeps every zone whatever layout the browser sends back."""
import pytest

import spikeinterface.full as si

from spikeinterface_gui import run_mainwindow


def _state(grid, cells):
    return [
        {"id": str(id(obj)), "y0": y0, "x0": x0, "y1": y1, "x1": x1}
        for obj, (y0, x0, y1, x1) in zip(grid.objects.values(), cells)
    ]


def test_web_layout_keeps_every_zone(analyzer_folder):
    """A one-column layout from a narrow browser is ignored; a real move is applied."""
    pytest.importorskip("panel")
    from spikeinterface_gui.utils_panel import SafeGridStack

    analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer", load_extensions=False)
    win = run_mainwindow(analyzer, mode="web", start_app=False, panel_window_servable=False)
    grid = win.main_layout[0]
    assert isinstance(grid, SafeGridStack)
    assert grid.allow_drag and not grid.allow_resize
    zones = list(grid.objects.values())
    assert len(zones) == len(win.all_tabs) > 1
    cells = list(grid.objects)

    # What gridstack.js sends after switching to one column: every zone in column 0.
    grid.state = _state(grid, [(i, 0, i + 1, 1) for i in range(len(zones))])
    assert list(grid.objects) == cells

    # Zones on the same cell would overwrite each other.
    grid.state = _state(grid, [cells[0]] * len(zones))
    assert list(grid.objects) == cells

    # A real move: swap the first two zones.
    moved = [cells[1], cells[0], *cells[2:]]
    grid.state = _state(grid, moved)
    assert dict(zip(moved, zones)) == dict(grid.objects)
