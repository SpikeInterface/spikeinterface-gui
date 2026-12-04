import functools
import threading
import time
import weakref
from copy import deepcopy

import numpy as np

import json

from copy import deepcopy

from spikeinterface import compute_sparsity
from spikeinterface.core.base import minimum_spike_dtype
from spikeinterface.core.sorting_tools import spike_vector_to_indices
from spikeinterface.curation import validate_curation_dict, apply_curation
from spikeinterface.curation.curation_model import Curation
from spikeinterface.widgets.utils import make_units_table_from_analyzer
from spikeinterface.widgets.sorting_summary import _default_displayed_unit_properties

from .utils_global import add_new_unit_ids_to_curation_dict

from .curation_tools import add_merge, default_label_definitions, empty_curation_data
from .event_tools import parse_events



_default_main_settings = dict(
    max_visible_units=10,
    color_mode='color_by_unit',
    use_times=False,
    merge_new_id_strategy = 'take_first',
    split_new_id_strategy = 'append',
    num_colors=20,
)
        



_NOT_LOADED = object()


def _lazy_data(name):
    """A Controller attribute holding extension data, read the first time a view uses it.

    Per-spike arrays (amplitudes, depths, scalings) have one value per spike, so reading them at
    start costs seconds on large sortings, while only a few views use them. Noise levels may still be
    computing in the background when the Controller is built; only the trace views need them.
    """
    def getter(self):
        value = self.__dict__.get("_" + name, _NOT_LOADED)
        if value is _NOT_LOADED:
            loader = self.__dict__.setdefault("_data_loaders", {}).pop(name, None)
            value = loader() if loader is not None else None
            self.__dict__["_" + name] = value
        return value

    def setter(self, value):
        self.__dict__.setdefault("_data_loaders", {}).pop(name, None)
        self.__dict__["_" + name] = value

    return property(getter, setter)


_spike_indices_cache = {}  # id(spike vector) -> (weak reference to it, unit_ids, indices)
_spike_indices_lock = threading.Lock()


def spike_indices_by_segment(spikes, unit_ids, num_segments):
    """Absolute spike indices of every unit, per segment: ``{segment_index: {unit_id: indices}}``.

    The result is kept for as long as ``spikes`` (a sorted spike vector) is alive, so every Controller
    built on the same analyzer shares one copy, and a loader can call this ahead of time, while it is
    still reading other files, to take it off the Controller's start-up.
    """
    with _spike_indices_lock:
        cached = _spike_indices_cache.get(id(spikes))
        if cached is not None and cached[0]() is spikes and np.array_equal(cached[1], unit_ids) and len(cached[2]) == num_segments:
            return cached[2]
        limits = np.searchsorted(spikes["segment_index"], np.arange(num_segments + 1))
        segments = [spikes[limits[i]:limits[i + 1]] for i in range(num_segments)]
        indices = spike_vector_to_indices(segments, unit_ids, absolute_index=True)
        try:
            reference = weakref.ref(spikes, lambda _ref, key=id(spikes): _spike_indices_cache.pop(key, None))
        except TypeError:  # not weak-referenceable: don't cache
            return indices
        _spike_indices_cache[id(spikes)] = (reference, np.asarray(unit_ids).copy(), indices)
        return indices


@functools.cache
def _divergent_palette(num_entries):
    """The glasbey palette for unit colors. Its inputs are fixed, so it is computed once per process."""
    import glasbey
    return tuple(glasbey.create_palette(num_entries, lightness_bounds=(30, 100), chroma_bounds=(30, 100), optimize_palette=False))


class Controller():
    spike_amplitudes = _lazy_data("spike_amplitudes")
    amplitude_scalings = _lazy_data("amplitude_scalings")
    spike_depths = _lazy_data("spike_depths")
    noise_levels = _lazy_data("noise_levels")

    def __init__(
        self,
        analyzer=None,
        backend="qt",
        parent=None,
        verbose=False,
        save_on_compute=False,
        curation=False,
        iterative_curation=False,
        curation_data=None,
        label_definitions=None,
        with_traces=True,
        displayed_unit_properties=None,
        extra_unit_properties=None,
        skip_extensions=None,
        disable_save_settings_button=False,
        events=None,
        external_data=None,
        curation_callback=None,
        curation_callback_kwargs=None,
        user_main_settings=None,
    ):
        self.views = []
        skip_extensions = skip_extensions if skip_extensions is not None else []

        self.skip_extensions = skip_extensions
        self.backend = backend
        self.disable_save_settings_button = disable_save_settings_button
        self.current_curation_saved = True
        self.applied_curations = []

        if extra_unit_properties is None:
            self.extra_unit_properties_names = []
        self.external_data = external_data

        if self.backend == "qt":
            from .backend_qt import SignalHandler
            self.signal_handler = SignalHandler(self, parent=parent)

        elif self.backend == "panel":
            from .backend_panel import SignalHandler
            self.signal_handler = SignalHandler(self, parent=parent)

        self.with_traces = with_traces

        self.save_on_compute = save_on_compute

        self.verbose = verbose
        self.original_analyzer = None

        self.main_settings = _default_main_settings.copy()
        if user_main_settings is not None:
            self.main_settings.update(user_main_settings)

        self.set_analyzer_info(analyzer)
        self.units_table = make_units_table_from_analyzer(self.analyzer, extra_properties=extra_unit_properties)
        
        self.set_curation_info(curation, iterative_curation, curation_data, label_definitions, curation_callback, curation_callback_kwargs)
        if curation or iterative_curation:
            self.original_curation_data = deepcopy(self.curation_data)

        # parse events
        self.events = None
        if events is not None:
            self.events = parse_events(events, self, verbose=verbose)
            if len(self.events) == 0:
                self.events = None

        if displayed_unit_properties is None:
            displayed_unit_properties = list(_default_displayed_unit_properties)
        if extra_unit_properties is not None:
            self.extra_unit_properties_names = list(extra_unit_properties.keys())
            displayed_unit_properties += self.extra_unit_properties_names
        displayed_unit_properties = [v for v in displayed_unit_properties if v in self.units_table.columns]
        self.displayed_unit_properties = displayed_unit_properties
    
    def _defer_data(self, name, loader):
        """Read data with ``loader`` the first time ``self.<name>`` is used."""
        self.__dict__.pop("_" + name, None)
        self.__dict__.setdefault("_data_loaders", {})[name] = loader

    def set_analyzer_info(self, analyzer):

        self.analyzer = analyzer
        assert self.analyzer.get_extension("random_spikes") is not None
        
        self.return_in_uV = self.analyzer.return_in_uV
        t0 = time.perf_counter()

        self.num_channels = self.analyzer.get_num_channels()
        # this now private and should be access using function
        self._visible_unit_ids = [self.unit_ids[0]]

        # sparsity
        if self.analyzer.sparsity is None:
            self.external_sparsity = compute_sparsity(self.analyzer, method="radius",radius_um=90.)
            self.analyzer_sparsity = None
        else:
            self.external_sparsity = None
            self.analyzer_sparsity = self.analyzer.sparsity

        # Mandatory extensions: computation forced
        if self.verbose:
            print('\tLoading templates')
        temp_ext = self.analyzer.get_extension("templates")
        if temp_ext is None:
            temp_ext = self.analyzer.compute_one_extension("templates")
        self.nbefore, self.nafter = temp_ext.nbefore, temp_ext.nafter

        self.templates_average = np.asarray(temp_ext.get_templates(operator='average'))
        
        if 'std' in temp_ext.params['operators']:
            self.templates_std = np.asarray(temp_ext.get_templates(operator='std'))
        else:
            self.templates_std = None

        if self.verbose:
            print('\tLoading unit_locations')
        ext = analyzer.get_extension('unit_locations')
        if ext is None:
            print('Force compute "unit_locations" is needed')
            ext = analyzer.compute_one_extension('unit_locations')
        # only 2D
        self.unit_positions = ext.get_data()[:, :2]

        # Optional extensions : can be None or skipped
        if self.verbose:
            print('\tLoading noise_levels')
        ext = analyzer.get_extension('noise_levels')
        if ext is None and self.has_extension('recording'):
            print('Force compute "noise_levels" is needed')
            ext = analyzer.compute_one_extension('noise_levels')
        if ext is not None:
            self._defer_data("noise_levels", lambda ext=ext: np.asarray(ext.get_data()))
        else:
            self.noise_levels = None

        if "quality_metrics" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping quality_metrics')
            self.metrics = None
        else:
            if self.verbose:
                print('\tLoading quality_metrics')
            qm_ext = analyzer.get_extension('quality_metrics')
            if qm_ext is not None:
                self.metrics = qm_ext.get_data()
            else:
                self.metrics = None

        if "spike_amplitudes" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping spike_amplitudes')
            self.spike_amplitudes = None
        else:
            if self.verbose:
                print('\tLoading spike_amplitudes')
            sa_ext = analyzer.get_extension('spike_amplitudes')
            if sa_ext is not None:
                self._defer_data("spike_amplitudes", sa_ext.get_data)
            else:
                self.spike_amplitudes = None

        if "amplitude_scalings" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping amplitude_scalings')
            self.amplitude_scalings = None
        else:
            if self.verbose:
                print('\tLoading amplitude_scalings')
            sa_ext = analyzer.get_extension('amplitude_scalings')
            if sa_ext is not None:
                self._defer_data("amplitude_scalings", sa_ext.get_data)
            else:
                self.amplitude_scalings = None

        if "spike_locations" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping spike_locations')
            self.spike_depths = None
        else:
            if self.verbose:
                print('\tLoading spike_locations')
            sl_ext = analyzer.get_extension('spike_locations')
            if sl_ext is not None:
                self._defer_data("spike_depths", lambda: sl_ext.get_data()["y"])
            else:
                self.spike_depths = None

        if "correlograms" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping correlograms')
            self.correlograms = None
            self.correlograms_bins = None
        else:
            if self.verbose:
                print('\tLoading correlograms')
            ccg_ext = analyzer.get_extension('correlograms')
            if ccg_ext is not None:
                # materialize: views index these per selection, which is slow on lazy (remote) arrays
                self.correlograms, self.correlograms_bins = (np.asarray(d) for d in ccg_ext.get_data())
            else:
                self.correlograms, self.correlograms_bins = None, None

        if "isi_histograms" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping isi_histograms')
            self.isi_histograms = None
            self.isi_bins = None
        else:
            if self.verbose:
                print('\tLoading isi_histograms')
            isi_ext = analyzer.get_extension('isi_histograms')
            if isi_ext is not None:
                self.isi_histograms, self.isi_bins = (np.asarray(d) for d in isi_ext.get_data())
            else:
                self.isi_histograms, self.isi_bins = None, None

        self._similarity_by_method = {}
        if "template_similarity" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping template_similarity')
        else:
            if self.verbose:
                print('\tLoading template_similarity')
            ts_ext = analyzer.get_extension('template_similarity')
            if ts_ext is not None:
                method = ts_ext.params["method"]
                self._similarity_by_method[method] = np.asarray(ts_ext.get_data())
            else:
                if len(self.unit_ids) <= 64 and len(self.channel_ids) <= 64:
                    # precompute similarity when low channel/units count
                    method = 'l1'
                    ts_ext = analyzer.compute_one_extension('template_similarity', method=method, save=self.save_on_compute)
                    self._similarity_by_method[method] = ts_ext.get_data()

        if "waveforms" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping waveforms')
            self.waveforms_ext = None
        else:
            if self.verbose:
                print('\tLoading waveforms')
            wf_ext = analyzer.get_extension('waveforms')
            if wf_ext is not None:
                self.waveforms_ext = wf_ext
            else:
                self.waveforms_ext = None
        self._pc_projections = None
        if "principal_components" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping principal_components')
            self.pc_ext = None
        else:
            if self.verbose:
                print('\tLoading principal_components')
            pc_ext = analyzer.get_extension('principal_components')
            self.pc_ext = pc_ext

        self.valid_periods = None
        if "valid_unit_periods" in self.skip_extensions:
            if self.verbose:
                print('\tSkipping valid_unit_periods')
        elif analyzer.has_extension("valid_unit_periods"):
            if self.verbose:
                print('\tLoading valid unit periods')
            valid_periods_ext = analyzer.get_extension("valid_unit_periods")
            self.valid_periods = valid_periods_ext.get_data(outputs="by_unit")

        self._potential_merges = None
        # some direct attribute
        self.num_segments = self.analyzer.get_num_segments()
        self.sampling_frequency = self.analyzer.sampling_frequency

        t1 = time.perf_counter()
        if self.verbose:
            print('Loading extensions took', t1 - t0)

        t0 = time.perf_counter()

        self._main_channels = self.analyzer.get_main_channels(outputs="index", with_dict=True)
        # spikeinterface handle colors in matplotlib style tuple values in range (0,1)
        self.refresh_colors()

        # at init, we set the visible channels as the sparsity of the first unit
        if self.analyzer_sparsity is not None:
            self.visible_channel_inds = self.analyzer_sparsity.unit_id_to_channel_indices[self.unit_ids[0]].astype("int64")
        else:
            # if no sparsity, then all channels are visible
            assert self.external_sparsity is not None, "No sparsity found"
            self.visible_channel_inds = np.flatnonzero(self.external_sparsity.mask[0])

        t0 = time.perf_counter()
        
        # make internal spike vector
        unit_ids = self.analyzer.unit_ids
        num_seg = self.analyzer.get_num_segments()
        # bincount on the cached spike vector: count_num_spikes_per_unit sorts every spike (np.unique)
        spike_counts = np.bincount(self.analyzer.sorting.to_spike_vector()["unit_index"], minlength=len(unit_ids))
        self.num_spikes = dict(zip(unit_ids, spike_counts.tolist()))

        spike_vector = self.analyzer.sorting.to_spike_vector()
        aligned_dtype = np.dtype(minimum_spike_dtype, align=True)
        if self.analyzer._lazy:
            # If the analyzer is lazy, avoid materializing the full spike vector, which can be very large.
            self.spikes = spike_vector
        elif spike_vector.dtype == aligned_dtype and spike_vector.flags.c_contiguous:
            # The views only read the spikes, and this layout is already aligned: share it, don't copy.
            self.spikes = spike_vector
        else:
            # np.searchsorted (and therefore the trace views) needs an aligned dtype to be fast.
            self.spikes = np.zeros(spike_vector.size, dtype=aligned_dtype)
            self.spikes['sample_index'] = spike_vector['sample_index']
            self.spikes['unit_index'] = spike_vector['unit_index']
            self.spikes['segment_index'] = spike_vector['segment_index']

        # bounded by max_spikes_per_unit * num_units, so safe to materialize even in lazy mode
        self.random_spikes_indices = np.asarray(self.analyzer.get_extension("random_spikes").get_data())
        self._random_spikes_set = set(self.random_spikes_indices.tolist())

        self._ext_channel_inds = np.array([self._main_channels[unit_id] for unit_id in self.unit_ids])

        # self.num_spikes = self.analyzer.sorting.count_num_spikes_per_unit(outputs="dict")
        self._build_spike_indices(num_seg)

        t1 = time.perf_counter()
        if self.verbose:
            print('Gathering all spikes took', t1 - t0)

        self._spike_visible_indices = np.array([], dtype='int64')
        self._spike_selected_indices = np.array([], dtype='int64')
        self.update_visible_spikes()

        self._traces_cached = {}

        # set default time info
        self.update_time_info()


    def set_curation_info(self, curation, iterative_curation, curation_data, label_definitions, curation_callback, curation_callback_kwargs):
        self.iterative_curation = iterative_curation
        if self.iterative_curation:
            curation = True
        self.curation = curation
        self.curation_callback = curation_callback
        self.curation_callback_kwargs = curation_callback_kwargs

        self._potential_merges = None
        # TODO: Reload the dictionary if it already exists
        if self.curation:
            # rules:
            #  * if user sends curation_data, then it is used
            #  * otherwise, if curation_data already exists in folder it is used
            #  * otherwise create an empty one

            if curation_data is not None:
                # validate the curation data
                curation_data = deepcopy(curation_data)
                format_version = curation_data.get("format_version", None)
                # assume version 2 if not present
                if format_version is None:
                    raise ValueError("Curation data format version is missing and is required in the curation data.")
                try:
                    validate_curation_dict(curation_data)
                except Exception as e:
                    raise ValueError(f"Invalid curation data.\nError: {e}")

                if curation_data.get("merges") is None:
                    curation_data["merges"] = []
                else:
                    # here we reset the merges for better formatting (str)
                    existing_merges = curation_data["merges"]
                    new_merges = []
                    for m in existing_merges:
                        if "unit_ids" not in m:
                            continue
                        if len(m["unit_ids"]) < 2:
                            continue
                        new_merges = add_merge(new_merges, m["unit_ids"])
                    curation_data["merges"] = new_merges
                if curation_data.get("splits") is None:
                    curation_data["splits"] = []
                if curation_data.get("removed") is None:
                    curation_data["removed"] = []

            elif self.analyzer.format == "binary_folder":
                json_file = self.analyzer.folder / "spikeinterface_gui" / "curation_data.json"
                if json_file.exists():
                    with open(json_file, "r") as f:
                        curation_data = json.load(f)

            elif self.analyzer.format == "zarr":
                from spikeinterface.core.zarrextractors import super_zarr_open
                zarr_root = super_zarr_open(self.analyzer.folder, mode='r')
                if "spikeinterface_gui" in zarr_root.keys() and "curation_data" in zarr_root["spikeinterface_gui"].attrs.keys():
                    curation_data = zarr_root["spikeinterface_gui"].attrs["curation_data"]

            if curation_data is None:
                curation_data = deepcopy(empty_curation_data)
                curation_data["unit_ids"] = self.unit_ids.tolist()
                curation_data["label_definitions"] = default_label_definitions.copy()

            self.curation_data = curation_data

            if "label_definitions" not in self.curation_data:
                if label_definitions is not None:
                    self.curation_data["label_definitions"] = label_definitions

            self.has_default_quality_labels = False
            if "quality" in self.curation_data["label_definitions"]:
                curation_dict_quality_labels = self.curation_data["label_definitions"]["quality"]["label_options"]
                default_quality_labels = default_label_definitions["quality"]["label_options"]
                if set(curation_dict_quality_labels) == set(default_quality_labels):
                    if self.verbose:
                        print('Curation quality labels are the default ones')
                    self.has_default_quality_labels = True

            curation_data = Curation(**curation_data).model_dump()
            self.curation_data = curation_data

    def _build_spike_indices(self, num_seg):
        """
        Build the per-segment and per-unit spike index bookkeeping from `self.spikes`.

        `self.spikes` must already be filled and sorted by sample_index within each segment.
        Sets `segment_slices`, `final_spike_samples`, `_spike_index_by_units` and
        `_spike_index_by_segment_and_units`. Shared with ControllerComparison.
        """
        seg_limits = np.searchsorted(self.spikes["segment_index"], np.arange(num_seg + 1))
        self.segment_slices = {segment_index: slice(seg_limits[segment_index], seg_limits[segment_index + 1]) for segment_index in range(num_seg)}

        spike_vector2 = []
        for segment_index in range(num_seg):
            seg_slice = self.segment_slices[segment_index]
            spike_vector2.append(self.spikes[seg_slice])
        self.final_spike_samples = [segment_spike_vector[-1][0] for segment_spike_vector in spike_vector2]
        # this is dict of list because per segment spike_indices[segment_index][unit_id]
        spike_indices_abs = spike_indices_by_segment(self.spikes, self.unit_ids, num_seg)
        if num_seg == 1:
            # with one segment, segment-relative and absolute indices are the same
            spike_indices = spike_indices_abs
        else:
            spike_indices = spike_vector_to_indices(spike_vector2, self.unit_ids)
        # this is flatten
        spike_per_seg = [s.size for s in spike_vector2]
        # dict[unit_id] -> all indices for this unit across segments
        self._spike_index_by_units = {}
        # dict[segment_index][unit_id] -> all indices for this unit for one segment
        self._spike_index_by_segment_and_units = spike_indices_abs
        if num_seg == 1:
            self._spike_index_by_units = dict(spike_indices[0])
            return
        for unit_id in self.unit_ids:
            inds = []
            for seg_ind in range(num_seg):
                inds.append(spike_indices[seg_ind][unit_id] + int(np.sum(spike_per_seg[:seg_ind])))
            self._spike_index_by_units[unit_id] = np.concatenate(inds)

    def check_is_view_possible(self, view_name):
        from .viewlist import get_all_possible_views
        possible_class_views = get_all_possible_views()
        view_class = possible_class_views[view_name]
        if view_class._depend_on is not None:
            depencies_ok = all(self.has_extension(k) for k in view_class._depend_on)
            if not depencies_ok:
                if self.verbose:
                    print(view_name, 'does not have all dependencies', view_class._depend_on)                
                return False
        return True

    def declare_a_view(self, new_view):
        assert new_view not in self.views, 'view already declared {}'.format(self)
        self.views.append(new_view)
        self.signal_handler.connect_view(new_view)
        
    @property
    def channel_ids(self):
        return self.analyzer.channel_ids

    @property
    def unit_ids(self):
        return self.analyzer.unit_ids

    @property
    def unit_shapes(self):
        return ["circle"] * len(self.unit_ids)

    def get_unit_shape(self, unit_id):
        return "circle"

    def get_time(self):
        """
        Returns selected time and segment index
        """
        segment_index = self.time_info['segment_index']
        time_by_seg = self.time_info['time_by_seg']
        time = time_by_seg[segment_index]
        return time, segment_index

    def set_time(self, time=None, segment_index=None):
        """
        Set selected time and segment index.
        If time is None, then the current time is used.
        If segment_index is None, then the current segment index is used.
        """
        if segment_index is not None:
            self.time_info['segment_index'] = segment_index
        else:
            segment_index = self.time_info['segment_index']
        if time is not None:
            self.time_info['time_by_seg'][segment_index] = time

    def update_time_info(self):
        # set default time info
        if self.main_settings["use_times"] and self.has_extension("recording"):
            time_by_seg=np.array(
                [
                    self.analyzer.recording.get_start_time(segment_index) for segment_index in range(self.num_segments)
                ],
                dtype="float64"
            )
        else:
            time_by_seg=np.array([0] * self.num_segments, dtype="float64")
        if not hasattr(self, 'time_info'):
            self.time_info = dict(
                time_by_seg=time_by_seg,
                segment_index=0
            )
        else:
            self.time_info['time_by_seg'] = time_by_seg

    def get_t_start_t_stop(self, use_times=None, segment_index=None):
        if segment_index is None:
            segment_index = self.time_info["segment_index"]
        if use_times is None:
            use_times = self.main_settings["use_times"]
        if use_times and self.has_extension("recording"):
            t_start = self.analyzer.recording.get_start_time(segment_index=segment_index)
            t_stop = self.analyzer.recording.get_end_time(segment_index=segment_index)
            return t_start, t_stop
        else:
            return 0, self.get_num_samples(segment_index) / self.sampling_frequency

    def get_times_chunk(self, segment_index, t1, t2):
        ind1, ind2 = self.get_chunk_indices(t1, t2, segment_index)
        if self.main_settings["use_times"]:
            recording = self.analyzer.recording
            # Passing frame bounds slices lazily if the time vector supports it (e.g. zarr).
            # Can save 10s of GB of RAM on long recordings.
            times_chunk = recording.get_times(segment_index=segment_index, start_frame=ind1, end_frame=ind2)
        else:
            times_chunk = np.arange(ind2 - ind1, dtype='float64') / self.sampling_frequency + max(t1, 0)
        return times_chunk

    def get_chunk_indices(self, t1, t2, segment_index):
        if self.main_settings["use_times"]:
            recording = self.analyzer.recording
            ind1, ind2 = recording.time_to_sample_index([t1, t2], segment_index=segment_index)
        else:
            t_start = 0.0
            sr = self.sampling_frequency
            ind1 = int((t1 - t_start) * sr)
            ind2 = int((t2 - t_start) * sr)

        ind1 = max(0, ind1)
        ind2 = min(self.get_num_samples(segment_index), ind2)
        return ind1, ind2

    def sample_index_to_time(self, sample_index):
        segment_index = self.time_info["segment_index"]
        if self.main_settings["use_times"] and self.has_extension("recording"):
            time = self.analyzer.recording.sample_index_to_time(sample_index, segment_index=segment_index)
            return time
        else:
            return sample_index / self.sampling_frequency

    def time_to_sample_index(self, time, segment_index=None, use_times=None):
        if segment_index is None:
            segment_index = self.time_info["segment_index"]
        if use_times is None:
            use_times = self.main_settings["use_times"]
        if use_times and self.has_extension("recording"):
            time = self.analyzer.recording.time_to_sample_index(time, segment_index=segment_index)
            return time
        else:
            return int(time * self.sampling_frequency)

    def get_events(self, event_name, segment_index=None):
        if self.events is None:
            return None
        if event_name not in self.events:
            return None
        if segment_index is None:
            segment_index = self.time_info['segment_index']
        return self.events[event_name][segment_index]

    def get_information_txt(self):
        nseg = self.analyzer.get_num_segments()
        nchan = self.analyzer.get_num_channels()
        nunits = self.analyzer.get_num_units()
        txt = f"{nchan} channels - {nunits} units - {nseg} segments - {self.analyzer.format}\n"
        txt += f"Loaded {len(self.analyzer.extensions)} extensions"

        return txt

    def get_divergent_unit_colors(self, num_entries=20):
        import matplotlib.colors as mcolors

        # self.unit_positions is the 2D unit locations, already stacked for both
        # analyzers in comparison mode
        unit_locations = self.unit_positions
        # lexsort by x and y
        sorted_inds = np.lexsort((unit_locations[:, 0], unit_locations[:, 1]))

        # now assign interleaved colors sequentially to the spatially sorted units
        colors = {}
        color_array = _divergent_palette(num_entries)
        for i, unit_ind in enumerate(sorted_inds):
            unit_id = self.unit_ids[unit_ind]
            colors[unit_id] = mcolors.to_rgba(color_array[i % num_entries])
        return colors
        

    def refresh_colors(self, existing_colors=None):
        if self.backend == "qt":
            self._cached_qcolors = {}
        elif self.backend == "panel":
            pass

        if self.main_settings['color_mode'] == 'color_by_unit':
            unit_colors = self.get_divergent_unit_colors(num_entries=self.main_settings['num_colors'])
            if existing_colors is None:
                self.colors = unit_colors
            else:
                for unit_id, unit_color in unit_colors.items():
                    if unit_id not in self.colors.keys():
                        self.colors[unit_id] = unit_color
        elif  self.main_settings['color_mode'] == 'color_only_visible':
            unit_colors = self.get_divergent_unit_colors(num_entries=self.main_settings['num_colors'])
            self.colors = {unit_id: (0.3, 0.3, 0.3, 1.) for unit_id in self.unit_ids}
            for unit_id in self.get_visible_unit_ids():
                self.colors[unit_id] = unit_colors[unit_id]
        elif self.main_settings['color_mode'] == 'color_by_visibility':
            self.colors = {unit_id: (0.3, 0.3, 0.3, 1.) for unit_id in self.unit_ids}
            import matplotlib.pyplot as plt
            cmap = plt.colormaps['tab10']
            for i, unit_id in enumerate(self.get_visible_unit_ids()):
                self.colors[unit_id] = cmap(i)


    def get_unit_color(self, unit_id):
        # scalar unit_id -> color html or QtColor
        return self.colors[unit_id]
    
    def get_spike_colors(self, unit_indices):
        # array[unit_ind] ->  array[color html or QtColor]
        colors = np.zeros((unit_indices.size, 4), dtype="uint8")
        unit_inds = np.unique(unit_indices)
        for unit_ind in unit_inds:
            unit_id = self.unit_ids[unit_ind]
            mask = unit_indices == unit_ind
            colors[mask] = np.array(self.get_unit_color(unit_id)) * 255
        return colors

    
    def get_main_channel(self, unit_id):
        chan_ind = self._main_channels[unit_id]
        return chan_ind
    
    # unit visibility zone
    def set_visible_unit_ids(self, visible_unit_ids):
        """Make visible some units, all other off"""
        lim = self.main_settings['max_visible_units']
        if len(visible_unit_ids) > lim:
            visible_unit_ids = visible_unit_ids[:lim]
        self._visible_unit_ids = list(visible_unit_ids)

    def get_visible_unit_ids(self):
        """Get list of visible unit_ids"""
        return list(self._visible_unit_ids)

    def get_visible_unit_indices(self):
        """Get list of indices of visible units"""
        unit_ids = list(self.unit_ids)
        visible_unit_indices = [unit_ids.index(u) for u in self._visible_unit_ids]
        return visible_unit_indices

    def set_all_unit_visibility_off(self):
        """As in the name"""
        self._visible_unit_ids = []

    def iter_visible_units(self):
        """For looping over unit_ind and unit_id"""
        visible_unit_indices = self.get_visible_unit_indices()
        visible_unit_ids = self._visible_unit_ids
        return zip(visible_unit_indices, visible_unit_ids)
    
    def set_unit_visibility(self, unit_id, state):
        """Change the visibility of on unit, other are unchanged"""
        if state and not(unit_id in self._visible_unit_ids):
            self._visible_unit_ids.append(unit_id)
        elif not state and unit_id in self._visible_unit_ids:
            self._visible_unit_ids.remove(unit_id)
    
    def get_unit_visibility(self, unit_id):
        """Get thethe visibility of on unit"""
        return unit_id in self._visible_unit_ids

    def get_units_visibility_mask(self):
        """Get bool mask of visibility"""
        mask = np.zeros(self.unit_ids.size, dtype='bool')
        mask[self.get_visible_unit_indices()] = True
        return mask
    
    def get_dict_unit_visible(self):
        """Construct the visibility dict keys are unit_ids, previous behavior"""
        dict_unit_visible = {u:False for u in self.unit_ids}
        for u in self.get_visible_unit_ids():
            dict_unit_visible[u] = True
        return dict_unit_visible
    ## end unit visibility zone

    def update_visible_spikes(self):
        inds = []
        for _, unit_id in self.iter_visible_units():
            for seg_ind in self._spike_index_by_segment_and_units:
                inds.append(self._spike_index_by_segment_and_units[seg_ind][unit_id])

        if len(inds) > 0:
            inds = np.concatenate(inds)
            inds = np.sort(inds)
        else:
            inds = np.array([], dtype='int64')
        self._spike_visible_indices = inds
        
        self._spike_selected_indices = np.array([], dtype='int64')
    
    def get_indices_spike_visible(self):
        return self._spike_visible_indices

    def get_indices_spike_selected(self):
        return self._spike_selected_indices

    def set_indices_spike_selected(self, inds):
        self._spike_selected_indices = np.array(inds)
        # reset active split if needed
        if len(self._spike_selected_indices) == 1:
            # set time info 
            segment_index = self.spikes['segment_index'][self._spike_selected_indices[0]]
            sample_index = self.spikes['sample_index'][self._spike_selected_indices[0]]
            self.set_time(time=self.sample_index_to_time(sample_index), segment_index=segment_index)

    def get_spike_indices(self, unit_id, segment_index=None):
        if segment_index is None:
            return np.concatenate([
                self._spike_index_by_segment_and_units[seg][unit_id]
                for seg in sorted(self._spike_index_by_segment_and_units)
            ])
        else:
            return self._spike_index_by_segment_and_units[segment_index][unit_id]

    def get_num_samples(self, segment_index):
        return self.analyzer.get_num_samples(segment_index=segment_index)
    
    def get_traces(self, trace_source='preprocessed', **kargs):
        # assert trace_source in ['preprocessed', 'raw']
        assert trace_source in ['preprocessed']

        cache_key = (kargs.get("segment_index", None), kargs.get("start_frame", None), kargs.get("end_frame", None))
        if cache_key in self._traces_cached:
            return self._traces_cached[cache_key]
        else:
            # check if start_frame and end_frame are a subset interval of a cached one
            for cached_key in self._traces_cached.keys():
                cached_seg = cached_key[0]
                cached_start = cached_key[1]
                cached_end = cached_key[2]
                req_seg = kargs.get("segment_index", None)
                req_start = kargs.get("start_frame", None)
                req_end = kargs.get("end_frame", None)
                if cached_seg is not None and req_seg is not None:
                    if cached_seg != req_seg:
                        continue
                if cached_start is not None and cached_end is not None and req_start is not None and req_end is not None:
                    if req_start >= cached_start and req_end <= cached_end:
                        # subset found
                        traces = self._traces_cached[cached_key]
                        start_offset = req_start - cached_start
                        end_offset = req_end - cached_start
                        return traces[start_offset:end_offset, :]
        
        if len(self._traces_cached) > 4:
            self._traces_cached.pop(list(self._traces_cached.keys())[0])
        
        if trace_source == 'preprocessed':
            rec = self.analyzer.recording
        elif trace_source == 'raw':
            raise NotImplementedError("Raw traces not implemented yet")
            # TODO get with parent recording the non process recording
        kargs['return_in_uV'] = self.return_in_uV
        traces = rec.get_traces(**kargs)
        # put in cache for next call
        self._traces_cached[cache_key] = traces
        return traces
    
    def get_contact_location(self):
        location = self.analyzer.get_channel_locations()
        # for now, we only use information from the first two dimensions of channel location
        location_2d = location[:,0:2]
        return location_2d

    def get_channel_groups(self):
        if self.has_extension("recording"):
            return self.analyzer.recording.get_channel_groups()
        else:
            return np.zeros(self.analyzer.get_num_channels(), dtype=int)
    
    def get_waveform_sweep(self):
        return self.nbefore, self.nafter
        
    def get_waveforms_range(self):
        return np.nanmin(self.templates_average), np.nanmax(self.templates_average)
    
    def get_waveforms(self, unit_id, force_dense=False):
        wfs = self.waveforms_ext.get_waveforms_one_unit(unit_id, force_dense=force_dense)
        if self.analyzer.sparsity is None or force_dense:
            # dense waveforms
            chan_inds = np.arange(self.analyzer.get_num_channels(), dtype='int64')
        else:
            # sparse waveforms
            chan_inds = self.analyzer.sparsity.unit_id_to_channel_indices[unit_id]
        return wfs, chan_inds
    
    def get_template_upsampling_factor(self):
        template_metrics_ext = self.analyzer.get_extension("template_metrics")
        if template_metrics_ext is None or template_metrics_ext.params.get('upsampling_factor') is None:
            return 1
        else:
            return template_metrics_ext.params['upsampling_factor']
 
    def get_upsampled_templates(self, unit_id):
        template_metrics_ext = self.analyzer.get_extension("template_metrics")
        unit_index = list(self.unit_ids).index(unit_id)
        chan_ind = self.get_main_channel(unit_id)
        template = self.templates_average[unit_index, :, chan_ind]
        if template_metrics_ext is None or "peaks_data" not in template_metrics_ext.data:
            return template, None, None
        else:
            peaks_data = template_metrics_ext.data['peaks_data']
            template_high = template_metrics_ext.data['main_channel_templates'][unit_index]
            return template, template_high, peaks_data.loc[unit_id]


    def get_common_sparse_channels(self, unit_ids):
        sparsity_mask = self.get_sparsity_mask()
        unit_indexes = [list(self.unit_ids).index(u) for u in unit_ids]
        chan_inds, = np.nonzero(sparsity_mask[unit_indexes, :].sum(axis=0))
        return chan_inds
    
    def get_intersect_sparse_channels(self, unit_ids):
        sparsity_mask = self.get_sparsity_mask()
        unit_indexes = [list(self.unit_ids).index(u) for u in unit_ids]
        chan_inds, = np.nonzero(sparsity_mask[unit_indexes, :].sum(axis=0) == len(unit_ids))
        return chan_inds
    
    def get_probegroup(self):
        return self.analyzer.get_probegroup()

    def set_channel_visibility(self, visible_channel_inds):
        self.visible_channel_inds = np.array(visible_channel_inds, copy=True)

    def has_extension(self, extension_name):
        if extension_name == 'recording':
            return self.analyzer.has_recording() or self.analyzer.has_temporary_recording()
        elif extension_name == 'events':
            return self.events is not None
        else:
            # extension needs to be loaded
            if extension_name in self.skip_extensions:
                return False
            else:
                return extension_name in self.analyzer.extensions

    def handle_metrics(self):
        return self.metrics is not None

    def get_units_table(self):
        return self.units_table

    def get_all_pcs(self):
        if self._pc_projections is None and self.pc_ext is not None:
            self._pc_indices, self._pc_projections = self._get_dense_pcs_channel_major()
        if self._pc_projections is None:
            return None, None
        return self._pc_indices, self._pc_projections

    def _get_dense_pcs_channel_major(self):
        """Dense PCs of the random spikes as (num_spikes, num_channels, num_components), C-contiguous.

        Channel-major so that NDScatterView can flatten it with a free reshape
        (column = channel_index * num_components + component) instead of holding a
        second full copy. Built directly from the sparse projections, so the peak is
        one dense array + the sparse one.
        """
        sparsity = self.analyzer.sparsity
        if sparsity is None:
            pcs, unit_indices = self.pc_ext.get_some_projections(
                channel_ids=self.analyzer.channel_ids, unit_ids=self.analyzer.unit_ids
            )
            return unit_indices, np.ascontiguousarray(pcs.swapaxes(1, 2))

        # read all rows at once: per-unit reads on a lazy zarr array re-fetch the same chunks
        sparse_pcs = np.asarray(self.pc_ext.data["pca_projection"])
        num_spikes, num_components, _ = sparse_pcs.shape
        unit_indices = np.asarray(self.analyzer.get_extension("random_spikes").get_random_spikes()["unit_index"])

        dense = np.zeros((num_spikes, self.num_channels, num_components), dtype=sparse_pcs.dtype)
        order = np.argsort(unit_indices, kind="stable")
        bounds = np.searchsorted(unit_indices[order], np.arange(len(self.analyzer.unit_ids) + 1))
        for unit_index, unit_id in enumerate(self.analyzer.unit_ids):
            rows = order[bounds[unit_index]:bounds[unit_index + 1]]
            if rows.size == 0:
                continue
            chan_inds = sparsity.unit_id_to_channel_indices[unit_id]
            dense[rows[:, None], chan_inds[None, :], :] = sparse_pcs[rows, :, : chan_inds.size].swapaxes(1, 2)
        return unit_indices.copy(), dense

    def get_sparsity_mask(self):
        if self.external_sparsity is not None:
            return self.external_sparsity.mask
        else:
            return self.analyzer_sparsity.mask

    def get_similarity(self, method=None):
        if method is None and len(self._similarity_by_method) == 1:
            method = list(self._similarity_by_method.keys())[0]
        similarity = self._similarity_by_method.get(method, None)
        return similarity
    
    def compute_similarity(self, method='l1'):
        # have internal cache
        if method in self._similarity_by_method:
            return self._similarity_by_method[method]
        ext = self.analyzer.compute("template_similarity", method=method, save=self.save_on_compute)
        self._similarity_by_method[method] = ext.get_data()
        return self._similarity_by_method[method]

    def compute_unit_positions(self, method, method_kwargs):
        ext = self.analyzer.compute_one_extension('unit_locations', save=self.save_on_compute, method=method, **method_kwargs)
        # 2D only
        self.unit_positions = ext.get_data()[:, :2]

    def get_correlograms(self):
        return self.correlograms, self.correlograms_bins

    def compute_correlograms(self, window_ms, bin_ms):
        ext = self.analyzer.compute("correlograms", save=self.save_on_compute, window_ms=window_ms, bin_ms=bin_ms)
        self.correlograms, self.correlograms_bins = ext.get_data()
        return self.correlograms, self.correlograms_bins
    
    def get_isi_histograms(self):
        return self.isi_histograms, self.isi_bins

    def compute_isi_histograms(self, window_ms, bin_ms):
        ext = self.analyzer.compute("isi_histograms", save=self.save_on_compute, window_ms=window_ms, bin_ms=bin_ms)
        self.isi_histograms, self.isi_bins = ext.get_data()
        return self.isi_histograms, self.isi_bins

    def compute_auto_merge(self, **params):
        
        from spikeinterface.curation import compute_merge_unit_groups

        merge_unit_groups, extra = compute_merge_unit_groups(
            self.analyzer,
            extra_outputs=True,
            resolve_graph=False,
            **params
        )

        return merge_unit_groups, extra

    def curation_can_be_saved(self):
        return self.analyzer.format != "memory"

    def construct_final_curation(self, with_explicit_new_unit_ids=False):
        d = dict()
        d["format_version"] = "2"
        d["unit_ids"] = self.unit_ids.tolist()
        d.update(self.curation_data.copy())
        if with_explicit_new_unit_ids:
            split_new_id_strategy = self.main_settings.get('split_new_id_strategy')
            merge_new_id_strategy = self.main_settings.get('merge_new_id_strategy')
            d = add_new_unit_ids_to_curation_dict(d, self.analyzer.sorting, split_new_id_strategy=split_new_id_strategy, merge_new_id_strategy=merge_new_id_strategy)
        
        model = Curation(**d)
        return model

    def apply_curation(self, **apply_kwargs):
        if self.original_analyzer is None:
            self.original_analyzer = deepcopy(self.analyzer)
            self.original_analyzer.extensions = {}

        curation = self.construct_final_curation(with_explicit_new_unit_ids=True)
        try:
            curated_analyzer = apply_curation(self.analyzer, curation, **apply_kwargs)
        except Exception as e:
            raise
            return False, str(e)

        self.applied_curations.append(curation)
        self.remove_curation(curated_analyzer)

        self.set_analyzer_info(curated_analyzer)

        # for now, don't show externally provided properties after curation
        self.displayed_unit_properties = [displayed_property for displayed_property in self.displayed_unit_properties if displayed_property not in self.extra_unit_properties_names]
        self.units_table = make_units_table_from_analyzer(self.analyzer)
        # some properties (e.g. is_merged / is_split) only exist for some analyzers
        self.displayed_unit_properties = [p for p in self.displayed_unit_properties if p in self.units_table.columns]
        self.refresh_colors(existing_colors=self.colors)

        for view in self.views:
            view.reinitialize()

        return True, None

    def restore_original_analyzer(self):
        if self.original_analyzer is None or len(self.applied_curations) == 0:
            return
        self.curation_data = deepcopy(self.original_curation_data)
        self.applied_curations = []

        self.set_analyzer_info(self.original_analyzer)

        # for now, don't show externally provided properties after curation
        self.displayed_unit_properties = [displayed_property for displayed_property in self.displayed_unit_properties if displayed_property not in self.extra_unit_properties_names]
        self.units_table = make_units_table_from_analyzer(self.analyzer)
        # drop properties that were only available on the curated analyzer (e.g. is_merged / is_split)
        self.displayed_unit_properties = [p for p in self.displayed_unit_properties if p in self.units_table.columns]
        self.refresh_colors(existing_colors=self.colors)

        for view in self.views:
            view.reinitialize()

    def remove_curation(self, curated_analyzer):
        """Removes curation from the controller, retaining quality labels."""

        curation_data = deepcopy(empty_curation_data)
        # retain label definitions and 'quality' label
        label_definitioins = self.curation_data.get("label_definitions", None)
        curation_data["label_definitions"] = label_definitioins

        if (quality_labels := curated_analyzer.get_sorting_property('quality')) is not None:
            manual_labels = []
            for unit_id, quality_label in zip(curated_analyzer.unit_ids, quality_labels):
                manual_labels.append({'unit_id': unit_id, 'labels': {'quality': [quality_label]}})

            curation_data['manual_labels'] = manual_labels

        self.curation_data = curation_data

    def set_curation_data(self, curation_data):
        print("Setting curation data")
        new_curation_data = empty_curation_data.copy()
        new_curation_data.update(curation_data)

        if "unit_ids" not in curation_data:
            print("Setting unit_ids from controller")
            new_curation_data["unit_ids"] = self.unit_ids.tolist()

        if "label_definitions" not in curation_data:
            print("Setting default label definitions")
            new_curation_data["label_definitions"] = default_label_definitions.copy()

        # validate the curation data
        model = Curation(**new_curation_data)
        self.curation_data = model.model_dump()

    def save_curation_callback(self):
        curation = self.construct_final_curation()
        curation_data = curation.model_dump()
        if self.curation_callback_kwargs is None:
            curation_callback_kwargs = {}
        else:
            curation_callback_kwargs = self.curation_callback_kwargs
        self.curation_callback(curation_data, **curation_callback_kwargs)
        self.current_curation_saved = True

    def get_split_unit_ids(self):
        if not self.curation:
            return []
        return [s["unit_id"] for s in self.curation_data["splits"]]

    def make_manual_delete_if_possible(self, removed_unit_ids):
        """
        Check if a unit_ids can be removed.

        If unit are already deleted or in a merge group then the delete operation is skipped.
        """
        if not self.curation:
            return False

        all_merged_units = sum([m["unit_ids"] for m in self.curation_data["merges"]], [])
        all_split_units = [s["unit_id"] for s in self.curation_data["splits"]]
        for unit_id in removed_unit_ids:
            if unit_id in self.curation_data["removed"]:
                return False
            if unit_id in all_merged_units:
                return False
            if unit_id in all_split_units:
                return False
            self.curation_data["removed"].append(unit_id)
            if self.verbose:
                print(f"Unit {unit_id} is removed from the curation data")
        return True
    
    def make_manual_restore(self, restore_unit_ids):
        """
        pop unit_ids from the removed_units list which is a restore.
        """
        if not self.curation:
            return

        for unit_id in restore_unit_ids:
            if unit_id in self.curation_data["removed"]:
                if self.verbose:
                    print(f"Unit {unit_id} is restored from the curation data")
                self.curation_data["removed"].remove(unit_id)

    def make_manual_merge_if_possible(self, merge_unit_ids):
        """
        Check if the a list of unit_ids can be added as a new merge to the curation_data.

        If some unit_ids are already in the removed list then the merge is skipped.

        If unit_ids are already is some other merge then the connectivity graph is resolved groups can be
        eventually merged.

        """
        if not self.curation:
            return False

        if len(merge_unit_ids) < 2:
            return False

        all_split_units = [s["unit_id"] for s in self.curation_data["splits"]]
        for unit_id in merge_unit_ids:
            if unit_id in self.curation_data["removed"]:
                return False
            if unit_id in all_split_units:
                return False

        new_merges = add_merge(self.curation_data["merges"], merge_unit_ids)
        self.curation_data["merges"] = new_merges
        if self.verbose:
            print(f"Merged unit group: {[str(u) for u in merge_unit_ids]}")
        return True


    def remove_units_from_merge_if_possible(self, merge_unit_ids):
        """
        Check if selected units are in a merge group. If they are, remove them.
        """
        if not self.curation:
            return False

        merges = self.curation_data["merges"]
        for i, merge in enumerate(merges):
            if set(merge_unit_ids).issubset(set(merge['unit_ids'])):
                merge_ids_with_removed_ids = list(set(merge['unit_ids']).difference(set(merge_unit_ids)))
                if len(merge_ids_with_removed_ids) > 1:
                    merges[i]['unit_ids'] = merge_ids_with_removed_ids
                    return True
                else:
                    return False

        return False


    def make_manual_split_if_possible(self, unit_id):
        """
        Check if the a unit_id can be split into a new split in the curation_data.

        If unit_id is already in the removed list then the split is skipped.
        If unit_id is already in some other split then the split is skipped.
        """
        if not self.curation:
            return False

        if unit_id in self.curation_data["removed"]:
            return False

        for merge in self.curation_data["merges"]:
            if unit_id in merge["unit_ids"]:
                return False

        # check if unit_id is already in a split
        for split in self.curation_data["splits"]:
            if split["unit_id"] == unit_id:
                # remove existing split and replace it
                if self.verbose:
                    print(f"Unit {unit_id} is already split, removing existing split and replacing it")
                self.curation_data["splits"].remove(split)
                break

        # check that selected indices are not empty and from unit_id
        visible_unit_ids = self.get_visible_unit_ids()
        if unit_id not in visible_unit_ids:
            return False
        indices = np.asarray(self.get_indices_spike_selected())
        if indices.size == 0:
            return False
        spike_inds = self.get_spike_indices(unit_id, segment_index=None)

        # convert selected indices to indices within the spike train of the unit, 
        # and validate that they all belong to the unit.
        # np.searchsorted does both (because spike_inds is sorted ascending)
        positions = np.searchsorted(spike_inds, indices)
        # positions == spike_inds.size means the index sorts past the end (absent);
        # otherwise the index belongs to the unit iff spike_inds[position] matches.
        if np.any(positions >= spike_inds.size) or not np.array_equal(
            spike_inds[np.minimum(positions, spike_inds.size - 1)], indices
        ):
            return False
        indices = positions.tolist()

        new_split = {
            "unit_id": unit_id,
            "mode": "indices",
            "indices": [indices]
        }
        self.curation_data["splits"].append(new_split)
        if self.verbose:
            print(f"Split unit {unit_id} with {len(indices)} spikes")
        return True
    
    def make_manual_restore_merge(self, merge_indices):
        if not self.curation:
            return
        self.curation_data["merges"] = [m for i, m in enumerate(self.curation_data["merges"]) if i not in merge_indices]

    def make_manual_restore_split(self, split_indices):
        if not self.curation:
            return
        self.curation_data["splits"] = [s for i, s in enumerate(self.curation_data["splits"]) if i not in split_indices]

    def get_curation_label_definitions(self):
        # give only label definition with exclusive
        label_definitions = {}
        for k, lbl_def in self.curation_data["label_definitions"].items():
            if lbl_def['exclusive']:
                label_definitions[k] = lbl_def.copy()
        return label_definitions

    def find_unit_in_manual_labels(self, unit_id):
        for ix, lbl in enumerate(self.curation_data["manual_labels"]):
            if lbl["unit_id"] == unit_id:
                    return ix

    def get_unit_label(self, unit_id, category):
        ix = self.find_unit_in_manual_labels(unit_id)
        if ix is None:
            return
        lbl = self.curation_data["manual_labels"][ix]
        if "labels" in lbl and category in lbl["labels"]:
            # v2 format
            labels = lbl["labels"][category]
            return labels[0]
        elif category in lbl:
            # v1 format
            labels = lbl[category]
            return labels[0]

    def set_label_to_unit(self, unit_id, category, label):
        if label is None:
            self.remove_category_from_unit(unit_id, category)
            return
        
        label_types = self.curation_data['label_definitions'].keys()

        ix = self.find_unit_in_manual_labels(unit_id)
        if ix is not None:
            lbl = self.curation_data["manual_labels"][ix]
            if "labels" in lbl and category in label_types:
                # v2 format
                lbl["labels"][category] = [label]
            elif category in lbl:
                # v1 format
                lbl[category] = [label]

        else:
            manual_label = {"unit_id": unit_id, "labels": {category: [label]}}
            self.curation_data["manual_labels"].append(manual_label)
        if self.verbose:
            print(f"Set label {category} to {label} for unit {unit_id}")

    def remove_category_from_unit(self, unit_id, category):
        ix = self.find_unit_in_manual_labels(unit_id)
        if ix is None:
            return
        lbl = self.curation_data["manual_labels"][ix]

        # curation v1
        if category in lbl:
            lbl.pop(category)
            if len(lbl) == 1:
                # only unit_id in keys then no more labels, then remove then entry
                self.curation_data["manual_labels"].pop(ix)
                if self.verbose:
                    print(f"Remove label {category} for unit {unit_id}")
        # curation v2
        elif lbl.get('labels') is not None and category in lbl.get('labels'):
            lbl['labels'].pop(category)
            self.curation_data["manual_labels"][ix] = lbl


