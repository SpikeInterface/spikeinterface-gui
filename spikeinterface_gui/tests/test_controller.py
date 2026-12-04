import spikeinterface.full as si

from spikeinterface_gui.controller import Controller


def test_controller(analyzer_folder):
    sorting_analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer")
    controller = Controller(sorting_analyzer, backend=None)

    # unit_ids mirror the analyzer
    assert list(controller.unit_ids) == list(controller.analyzer.unit_ids)

    # isi histograms were computed and are shaped consistently with the units
    isi_histograms, isi_bins = controller.get_isi_histograms()
    assert isi_histograms.shape[0] == controller.unit_ids.size
    assert isi_bins.shape[0] == isi_histograms.shape[1] + 1



def test_extension_data_is_read_on_first_use(analyzer_folder):
    """Per-spike data and noise levels are read when a view first asks, not when the Controller starts."""
    import numpy as np

    sorting_analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer")
    controller = Controller(sorting_analyzer, backend=None)
    for name in ("spike_amplitudes", "noise_levels"):
        if not sorting_analyzer.has_extension(name):
            continue
        assert "_" + name not in controller.__dict__
        expected = np.asarray(sorting_analyzer.get_extension(name).get_data())
        np.testing.assert_array_equal(getattr(controller, name), expected)
        assert "_" + name in controller.__dict__
    controller.noise_levels = None  # views and comparisons may still assign them
    assert controller.noise_levels is None


def test_num_spikes_and_spikes_match_the_sorting(analyzer_folder):
    """num_spikes (now a bincount) and the shared or copied spike vector agree with the sorting."""
    import numpy as np

    sorting_analyzer = si.load_sorting_analyzer(analyzer_folder / "sorting_analyzer")
    controller = Controller(sorting_analyzer, backend=None)
    assert controller.num_spikes == sorting_analyzer.sorting.count_num_spikes_per_unit(outputs="dict")
    spikes = sorting_analyzer.sorting.to_spike_vector()
    for field in ("sample_index", "unit_index", "segment_index"):
        np.testing.assert_array_equal(controller.spikes[field], spikes[field])
