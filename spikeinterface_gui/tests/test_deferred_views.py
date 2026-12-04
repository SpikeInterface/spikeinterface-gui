"""The Panel window builds each zone's visible view at start and the others when they are first shown."""
import pytest

import spikeinterface.full as si

from spikeinterface_gui import run_mainwindow


def test_hidden_tab_views_are_built_on_demand(analyzer_folder):
    """Only each zone's visible view is built at start; the others are built when first asked for."""
    pytest.importorskip("panel")
    analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer", load_extensions=False)
    win = run_mainwindow(analyzer, mode="web", start_app=False, panel_window_servable=False)
    assert win._deferred_views, "the default layout has views in background tabs"
    name = next(iter(win._deferred_views))
    assert name not in win.views
    built = []
    win.view_created_callbacks.append(lambda view_name, view: built.append(view_name))
    view = win.get_view(name)
    assert view is win.views[name] and built == [name]
    assert name not in win._deferred_views
    assert win.get_view(name) is view  # built once


def test_every_view_can_still_be_built(analyzer_folder):
    """Every deferred view builds without error, and then the window has all of them."""
    pytest.importorskip("panel")
    analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer", load_extensions=False)
    win = run_mainwindow(analyzer, mode="web", start_app=False, panel_window_servable=False)
    expected = set(win.views) | set(win._deferred_views)
    for name in list(win._deferred_views):
        win.get_view(name)
    assert not win._deferred_views
    assert set(win.views) == expected
