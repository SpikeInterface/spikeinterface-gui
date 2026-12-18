"""The Panel probe view draws its contacts and channel labels as single Bokeh models."""
import pytest

import spikeinterface.full as si

from spikeinterface_gui import run_mainwindow


def _probe_view(analyzer_folder):
    pytest.importorskip("panel")
    from bokeh.models import LabelSet, Patch, Patches

    analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer", load_extensions=False)
    win = run_mainwindow(analyzer, mode="web", start_app=False, panel_window_servable=False)
    view = win.get_view("probe") if hasattr(win, "get_view") else win.views["probe"]
    return analyzer, view, LabelSet, Patch, Patches


def test_contacts_and_labels_are_batched(analyzer_folder):
    analyzer, view, LabelSet, Patch, Patches = _probe_view(analyzer_folder)
    num_channels = analyzer.get_num_channels()
    glyphs = [getattr(r, "glyph", None) for r in view.figure.renderers]
    contacts = [r for r in view.figure.renderers
                if isinstance(r.glyph, Patches) and len(r.data_source.data["xs"]) == num_channels]
    assert len(contacts) == 1, "all contacts in one patches glyph"
    assert sum(isinstance(g, Patch) for g in glyphs) < num_channels, "no longer one patch per contact"
    labels = [m for m in view.figure.center if isinstance(m, LabelSet)]
    assert labels == [view.channel_labels]
    assert list(view.channel_labels.source.data["text"]) == [str(c) for c in analyzer.channel_ids]


def test_channel_labels_follow_the_setting(analyzer_folder):
    _, view, _, _, _ = _probe_view(analyzer_folder)
    for show in (True, False):
        view.settings["show_channel_id"] = show
        view.refresh()
        assert view.channel_labels.visible is show
