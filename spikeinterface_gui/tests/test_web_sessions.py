"""Web mode serves many browser sessions from one process: each must be released and laid out alike."""
import gc

import pytest

import spikeinterface.full as si

from spikeinterface_gui import run_mainwindow
from spikeinterface_gui.controller import Controller
from spikeinterface_gui.tests.testingtools import make_curation_dict


def _live_controllers():
    gc.collect()
    # type(), not isinstance(): isinstance() on a dead weakref proxy raises ReferenceError
    return sum(issubclass(type(obj), Controller) for obj in gc.get_objects())


def test_closed_web_windows_are_released(analyzer_folder):
    """A window that is no longer referenced must not keep its Controller alive.

    Shared module-level table formatters used to hold every Tabulator ever built, so a server that
    builds one window per browser session leaked a whole window (and its data) per session.
    """
    pytest.importorskip("panel")
    analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer", load_extensions=False)
    before = _live_controllers()
    for _ in range(3):
        # curation=True also builds the merge view's table
        win = run_mainwindow(
            analyzer, mode="web", start_app=False, panel_window_servable=False,
            curation=True, curation_dict=make_curation_dict(analyzer),
        )
        # if views in hidden tabs are built on demand, build them all, so every table exists
        for name in list(getattr(win, "_deferred_views", ())):
            win.get_view(name)
        assert "unitlist" in win.views and "spikelist" in win.views
        del win
    assert _live_controllers() == before

