from pathlib import Path

from .view_base import ViewBase

from spikeinterface.curation.curation_model import SequentialCuration

class CurationView(ViewBase):
    id = "curation"
    _supported_backend = ["qt", "panel"]
    _need_compute = False
    _settings = [
        {'name': 'sparsity_overlap', 'type': 'float', 'value' : 0.75 },
        {'name': 'censor_ms', 'type': 'float', 'value' : 0},
        {'name': 'merging_mode', 'type': 'list', 'limits': ['soft', 'hard'], 'value' : 'soft' },
        {'name': 'raise_error_if_overlap_fails', 'type': 'bool', 'value' : True },
    ]

    def __init__(self, controller=None, parent=None, backend="qt"):
        self.active_table = "merge"
        if not controller.iterative_curation:
            self.settings = []
        ViewBase.__init__(self, controller=controller, parent=parent, backend=backend)

    # TODO: Cast unit ids to the correct type here
    def restore_units(self):
        if self.backend == "qt":
            unit_ids = self._qt_get_delete_table_selection()
        else:
            unit_ids = self._panel_get_delete_table_selection()
        if unit_ids is not None:
            unit_ids = [self.controller.unit_ids.dtype.type(unit_id) for unit_id in unit_ids]
            self.controller.make_manual_restore(unit_ids)
            self.notify_manual_curation_updated()
            self.refresh()

    def unmerge(self):
        if self.backend == "qt":
            merge_indices = self._qt_get_merge_table_row()
        else:
            merge_indices = self._panel_get_merge_table_row()
        if merge_indices is not None:
            self.controller.make_manual_restore_merge(merge_indices)
            self.notify_manual_curation_updated()
            self.refresh()

    def unsplit(self):
        if self.backend == "qt":
            split_indices = self._qt_get_split_table_row()
        else:
            split_indices = self._panel_get_split_table_row()
        if split_indices is not None:
            self.controller.make_manual_restore_split(split_indices)
            self.controller.set_indices_spike_selected([])
            self.notify_spike_selection_changed()
            self.notify_manual_curation_updated()
            self.refresh()

    def select_and_notify_split(self, split_unit_id):
        self.controller.set_visible_unit_ids([split_unit_id])
        self.notify_unit_visibility_changed()
        spike_inds = self.controller.get_spike_indices(split_unit_id, segment_index=None)
        active_split = [s for s in self.controller.curation_data["splits"] if s["unit_id"] == split_unit_id][0]
        split_indices = active_split["indices"][0]
        self.controller.set_indices_spike_selected(spike_inds[split_indices])
        self.notify_spike_selection_changed()

    def on_manual_curation_updated(self):
        self.refresh()

    def upload_curation(self, json_text):
        """Validate a curation json (spikeinterface Curation model) and load it."""
        import json

        self.controller.set_curation_data(json.loads(json_text))  # validates with Curation
        self.notify_manual_curation_updated()
        self.controller.current_curation_saved = True
        self.refresh()

    def _on_clear_clicked(self):
        from .utils_panel import schedule_curation_change

        run = schedule_curation_change if self.backend == "panel" else (lambda f: f())
        self.continue_from_user(
            "This will remove all merges, splits, deleted units and labels. Continue?",
            run, self.clear_curation,
        )

    def clear_curation(self):
        """Reset the curation to empty, keeping the label definitions."""
        label_definitions = self.controller.curation_data.get("label_definitions")
        self.controller.set_curation_data({"label_definitions": label_definitions} if label_definitions else {})
        self.notify_manual_curation_updated()
        self.controller.current_curation_saved = False
        self.refresh()

    def apply_curation_to_analyzer(self):
        with self.busy_cursor():
            success, error = self.controller.apply_curation(
                sparsity_overlap=self.settings["sparsity_overlap"],
                censor_ms=self.settings["censor_ms"],
                merging_mode=self.settings["merging_mode"],
                raise_error_if_overlap_fails=self.settings["raise_error_if_overlap_fails"],
            )
        if not success:
            self.warning(
                f"Apply curation failed with error:\n{error}"
            )
            return

    def restore_original_analyzer(self):
        with self.busy_cursor():
            self.controller.restore_original_analyzer()

    ## Qt
    def _qt_make_layout(self):
        from .myqt import QT

        self.merge_info = {}
        self.layout = QT.QVBoxLayout()

        tb = self.qt_widget.view_toolbar
        if self.controller.curation_callback is not None:
            but = QT.QPushButton("Save")
            tb.addWidget(but)
            but.clicked.connect(self.controller.save_curation_callback)

        if self.controller.iterative_curation:
            but_apply = QT.QPushButton("Apply curation")
            tb.addWidget(but_apply)
            but_apply.clicked.connect(self.apply_curation_to_analyzer)
            but_restore = QT.QPushButton("Restore original")
            tb.addWidget(but_restore)
            but_restore.clicked.connect(self.restore_original_analyzer)

        but = QT.QPushButton("Export")
        but.clicked.connect(self._qt_export_json)
        tb.addWidget(but)

        # Upload is only available in "normal" curation
        if not self.controller.iterative_curation:
            but = QT.QPushButton("Upload")
            but.clicked.connect(self._qt_upload_json)
            tb.addWidget(but)

        but = QT.QPushButton("Clear")
        but.clicked.connect(self._on_clear_clicked)
        tb.addWidget(but)

        h = QT.QHBoxLayout()
        self.layout.addLayout(h)

        v = QT.QVBoxLayout()
        h.addLayout(v)
        self.table_delete = QT.QTableWidget(
            selectionMode=QT.QAbstractItemView.SingleSelection, selectionBehavior=QT.QAbstractItemView.SelectRows
        )
        v.addWidget(self.table_delete)
        self.table_delete.setContextMenuPolicy(QT.Qt.CustomContextMenu)
        self.table_delete.customContextMenuRequested.connect(self._qt_open_context_menu_delete)
        self.table_delete.itemSelectionChanged.connect(self._qt_on_item_selection_changed_delete)

        self.delete_menu = QT.QMenu()
        act = self.delete_menu.addAction("Restore")
        act.triggered.connect(self.restore_units)
        shortcut_restore = QT.QShortcut(self.qt_widget)
        shortcut_restore.setKey(QT.QKeySequence("ctrl+r"))
        shortcut_restore.activated.connect(self.restore_units)

        v = QT.QVBoxLayout()
        h.addLayout(v)
        self.table_merge = QT.QTableWidget(
            selectionMode=QT.QAbstractItemView.SingleSelection, selectionBehavior=QT.QAbstractItemView.SelectRows
        )
        # self.table_merge.setContextMenuPolicy(QT.Qt.CustomContextMenu)
        v.addWidget(self.table_merge)

        self.table_merge.setContextMenuPolicy(QT.Qt.CustomContextMenu)
        self.table_merge.customContextMenuRequested.connect(self._qt_open_context_menu_merge)
        self.table_merge.itemSelectionChanged.connect(self._qt_on_item_selection_changed_merge)

        self.merge_menu = QT.QMenu()
        act = self.merge_menu.addAction("Remove merge")
        act.triggered.connect(self.unmerge)
        shortcut_unmerge = QT.QShortcut(self.qt_widget)
        shortcut_unmerge.setKey(QT.QKeySequence("ctrl+u"))
        shortcut_unmerge.activated.connect(self.unmerge)

        v = QT.QVBoxLayout()
        h.addLayout(v)
        self.table_split = QT.QTableWidget(
            selectionMode=QT.QAbstractItemView.SingleSelection, selectionBehavior=QT.QAbstractItemView.SelectRows
        )
        v.addWidget(self.table_split)
        self.table_split.setContextMenuPolicy(QT.Qt.CustomContextMenu)
        self.table_split.customContextMenuRequested.connect(self._qt_open_context_menu_split)
        self.table_split.itemSelectionChanged.connect(self._qt_on_item_selection_changed_split)
        self.split_menu = QT.QMenu()
        act = self.split_menu.addAction("Remove split")
        act.triggered.connect(self.unsplit)
        shortcut_unsplit = QT.QShortcut(self.qt_widget)
        shortcut_unsplit.setKey(QT.QKeySequence("ctrl+x"))
        shortcut_unsplit.activated.connect(self.unsplit)

    def _qt_refresh(self):
        from .myqt import QT

        # Merged
        merged_units = [m["unit_ids"] for m in self.controller.curation_data["merges"]]
        self.table_merge.clear()
        self.table_merge.setRowCount(len(merged_units))
        self.table_merge.setColumnCount(1)
        self.table_merge.setHorizontalHeaderLabels(["merges"])
        self.table_merge.setSortingEnabled(False)
        for ix, group in enumerate(merged_units):
            item = QT.QTableWidgetItem(str(group))
            item.setFlags(QT.Qt.ItemIsEnabled | QT.Qt.ItemIsSelectable)
            self.table_merge.setItem(ix, 0, item)
        for i in range(self.table_merge.columnCount()):
            self.table_merge.resizeColumnToContents(i)

        # Removed
        removed_units = self.controller.curation_data["removed"]
        self.table_delete.clear()
        self.table_delete.setRowCount(len(removed_units))
        self.table_delete.setColumnCount(1)
        self.table_delete.setHorizontalHeaderLabels(["removed"])
        self.table_delete.setSortingEnabled(False)
        for i, unit_id in enumerate(removed_units):
            color = self.get_unit_color(unit_id)
            pix = QT.QPixmap(16, 16)
            pix.fill(color)
            icon = QT.QIcon(pix)
            item = QT.QTableWidgetItem(f"{unit_id}")
            item.setFlags(QT.Qt.ItemIsEnabled | QT.Qt.ItemIsSelectable)
            self.table_delete.setItem(i, 0, item)
            item.setIcon(icon)
            item.unit_id = unit_id
        self.table_delete.resizeColumnToContents(0)

        # Splits
        splits = self.controller.curation_data["splits"]
        self.table_split.clear()
        self.table_split.setRowCount(len(splits))
        self.table_split.setColumnCount(1)
        self.table_split.setHorizontalHeaderLabels(["splits"])
        self.table_split.setSortingEnabled(False)
        for i, split in enumerate(splits):
            unit_id = split["unit_id"]
            num_indices = len(split["indices"][0])
            num_spikes = self.controller.num_spikes[unit_id]
            num_splits = f"({num_indices}-{num_spikes - num_indices})"
            item = QT.QTableWidgetItem(f"{unit_id} {num_splits}")
            item.setFlags(QT.Qt.ItemIsEnabled | QT.Qt.ItemIsSelectable)
            self.table_split.setItem(i, 0, item)
            item.unit_id = unit_id
        self.table_split.resizeColumnToContents(0)

    def _qt_get_delete_table_selection(self):
        selected_items = self.table_delete.selectedItems()
        if len(selected_items) == 0:
            return None
        else:
            return [s.unit_id for s in selected_items]

    def _qt_get_merge_table_row(self):
        selected_items = self.table_merge.selectedItems()
        if len(selected_items) == 0:
            return None
        else:
            return [s.row() for s in selected_items]

    def _qt_get_split_table_row(self):
        selected_items = self.table_split.selectedItems()
        if len(selected_items) == 0:
            return None
        else:
            return [s.row() for s in selected_items]

    def _qt_open_context_menu_delete(self):
        self.delete_menu.popup(self.qt_widget.cursor().pos())

    def _qt_open_context_menu_merge(self):
        self.merge_menu.popup(self.qt_widget.cursor().pos())

    def _qt_open_context_menu_split(self):
        self.split_menu.popup(self.qt_widget.cursor().pos())

    def _qt_on_item_selection_changed_merge(self):
        if len(self.table_merge.selectedIndexes()) == 0:
            return

        self._qt_clear_selection(self.table_merge)

        dtype = self.controller.unit_ids.dtype
        ind = self.table_merge.selectedIndexes()[0].row()
        visible_unit_ids = [m["unit_ids"] for m in self.controller.curation_data["merges"]][ind]
        visible_unit_ids = [dtype.type(unit_id) for unit_id in visible_unit_ids]
        self.controller.set_visible_unit_ids(visible_unit_ids)
        self.notify_unit_visibility_changed()

    def _qt_on_item_selection_changed_split(self):
        if len(self.table_split.selectedIndexes()) == 0:
            return

        self._qt_clear_selection(self.table_split)

        dtype = self.controller.unit_ids.dtype
        ind = self.table_split.selectedIndexes()[0].row()
        split_unit_str = self.table_split.item(ind, 0).text()
        split_unit_id = dtype.type(split_unit_str.split(" ")[0])
        self.select_and_notify_split(split_unit_id)

    def _qt_on_item_selection_changed_delete(self):
        if len(self.table_delete.selectedIndexes()) == 0:
            return

        self._qt_clear_selection(self.table_delete)

        ind = self.table_delete.selectedIndexes()[0].row()
        unit_id = self.controller.curation_data["removed"][ind]
        self.controller.set_all_unit_visibility_off()
        # convert to the correct type
        unit_id = self.controller.unit_ids.dtype.type(unit_id)
        self.controller.set_visible_unit_ids([unit_id])
        self.notify_unit_visibility_changed()

    def _qt_clear_selection(self, active_table=None):
        tables = [self.table_delete, self.table_merge, self.table_split]
        for table in tables:
            if active_table is None:
                table.clearSelection()
            elif table != active_table:
                table.clearSelection()

    def _qt_on_restore_shortcut(self):
        sel_rows = self._qt_get_selected_rows()
        self._qt_delete_unit()
        if len(sel_rows) > 0:
            self.table.clearSelection()
            self.table.setCurrentCell(min(sel_rows[-1] + 1, self.table.rowCount() - 1), 0)

    def _qt_on_unit_visibility_changed(self):
        self._qt_clear_selection()

    def _qt_upload_json(self):
        from .myqt import QT

        fname, _ = QT.QFileDialog.getOpenFileName(self.qt_widget, "Upload curation", "", "JSON (*.json)")
        if not fname:
            return
        try:
            self.upload_curation(Path(fname).read_text())
        except Exception as e:
            self.warning(f"Invalid curation file: {e}")

    def _qt_export_json(self):
        from .myqt import QT

        fd = QT.QFileDialog(fileMode=QT.QFileDialog.AnyFile, acceptMode=QT.QFileDialog.AcceptSave)
        fd.setNameFilters(["JSON (*.json);"])
        fd.setDefaultSuffix("json")
        fd.setViewMode(QT.QFileDialog.Detail)
        if fd.exec_():
            json_file = Path(fd.selectedFiles()[0])
            if len(self.controller.applied_curations) == 0:
                curation_model = self.controller.construct_final_curation()
                with json_file.open("w") as f:
                    f.write(curation_model.model_dump_json(indent=4))
                self.controller.current_curation_saved = True
            else:
                current_curation_model = self.controller.construct_final_curation()
                applied_curations = self.controller.applied_curations
                current_and_applied_curations = applied_curations + [current_curation_model]

                sequential_curation_model = SequentialCuration(curation_steps=current_and_applied_curations)
                with json_file.open("w") as f:
                    f.write(sequential_curation_model.model_dump_json(indent=4))
                self.controller.current_curation_saved = True

    # PANEL
    def _panel_make_layout(self):
        import pandas as pd
        import panel as pn

        from .utils_panel import KeyboardShortcut, KeyboardShortcuts, SelectableTabulator

        pn.extension("tabulator")

        # Create dataframe
        delete_df = pd.DataFrame({"removed": []})
        merge_df = pd.DataFrame({"merges": []})
        split_df = pd.DataFrame({"splits": []})

        # Create tables
        self.table_delete = SelectableTabulator(
            delete_df,
            show_index=False,
            disabled=True,
            sortable=False,
            selectable=True,
            formatters={"removed": "plaintext"},
            sizing_mode="stretch_width",
            # SelectableTabulator functions
            parent_view=self,
            on_selection_changed=self._panel_on_table_selection_changed,
            conditional_shortcut=self._conditional_refresh_delete,
            column_callbacks={"removed": self._panel_on_deleted_col},
        )
        self.table_merge = SelectableTabulator(
            merge_df,
            show_index=False,
            disabled=True,
            sortable=False,
            selectable=1,
            formatters={"merges": "plaintext"},
            sizing_mode="stretch_width",
            # SelectableTabulator functions
            parent_view=self,
            on_selection_changed=self._panel_on_table_selection_changed,
            conditional_shortcut=self._conditional_refresh_merge,
            column_callbacks={"merges": self._panel_on_merged_col},
        )
        self.table_split = SelectableTabulator(
            split_df,
            show_index=False,
            disabled=True,
            sortable=False,
            selectable=1,
            formatters={"splits": "plaintext"},
            sizing_mode="stretch_width",
            # SelectableTabulator functions
            parent_view=self,
            on_selection_changed=self._panel_on_table_selection_changed,
            conditional_shortcut=self._conditional_refresh_split,
            column_callbacks={"splits": self._panel_on_split_col},
        )

        # Create buttons

        save_buttons = []
        button_sizes = dict(height=30, width=100)
        if self.controller.iterative_curation:
            apply_button = pn.widgets.Button(
                name="Apply curation",
                button_type="primary",
                height=30
            )
            apply_button.on_click(self._panel_apply_curation_to_analyzer)
            save_buttons.append(apply_button)
            restore_original = pn.widgets.Button(
                name="Restore original",
                button_type="primary",
                **button_sizes
            )
            restore_original.on_click(self._panel_restore_original_analyzer)
            save_buttons.append(restore_original)

        if self.controller.curation_callback is not None:
            save_button_name = "Save"
            save_button_callback = self._panel_save_curation_callback
            save_button = pn.widgets.Button(
                name=save_button_name,
                button_type="primary",
                **button_sizes
            )
            save_button.on_click(save_button_callback)
            save_buttons.append(save_button)
            

        download_button = pn.widgets.FileDownload(
            label="Download", button_type="primary", filename="curation.json", callback=self._panel_generate_json, **button_sizes
        )
        save_buttons.append(download_button)

        # Upload is only available in "normal" curation
        if not self.controller.iterative_curation:
            # The native file button text can't be changed: overlay an invisible FileInput on a normal button
            upload_label = pn.widgets.Button(name="Upload", button_type="primary", margin=0, **button_sizes)
            upload_button = pn.widgets.FileInput(
                accept=".json",
                styles={"position": "absolute", "top": "0", "left": "0", "opacity": "0", "cursor": "pointer"},
                margin=0,
                **button_sizes,
            )
            upload_button.param.watch(self._panel_upload_curation, "value")
            save_buttons.append(
                pn.Column(upload_label, upload_button, margin=(5, 10), **button_sizes, styles={"position": "relative"})
            )

        clear_button = pn.widgets.Button(name="Clear", button_type="danger", **button_sizes)
        clear_button.on_click(lambda event: self._on_clear_clicked())
        save_buttons.append(clear_button)

        restore_button = pn.widgets.Button(name="Restore", button_type="primary", **button_sizes)
        restore_button.on_click(self._panel_restore_units)

        remove_merge_button = pn.widgets.Button(name="Unmerge", button_type="primary", **button_sizes)
        remove_merge_button.on_click(self._panel_unmerge)

        remove_split_button = pn.widgets.Button(name="Unsplit", button_type="primary", **button_sizes)
        remove_split_button.on_click(self._panel_unsplit)

        # Create layout
        buttons_save_row = pn.Row(
            *save_buttons,
            sizing_mode="stretch_width",
        )

        buttons_curate_row = pn.Row(
            restore_button,
            remove_merge_button,
            remove_split_button,
            sizing_mode="stretch_width",
        )

        # shortcuts
        shortcuts = [
            KeyboardShortcut(name="restore", key="r", ctrlKey=True),
            KeyboardShortcut(name="unmerge", key="u", ctrlKey=True),
            KeyboardShortcut(name="unsplit", key="x", ctrlKey=True),
        ]
        shortcuts_component = KeyboardShortcuts(shortcuts=shortcuts)
        shortcuts_component.on_msg(self._panel_handle_shortcut)

        # Create main layout with proper sizing
        tables = pn.Row(self.table_delete, self.table_merge, self.table_split, sizing_mode="stretch_width")
        self.layout = pn.Column(
            buttons_save_row, buttons_curate_row, tables, shortcuts_component, scroll=True, sizing_mode="stretch_both"
        )

    def _panel_refresh(self):
        import pandas as pd

        ## deleted
        removed_units = self.controller.curation_data["removed"]
        removed_units = [str(unit_id) for unit_id in removed_units]
        df = pd.DataFrame({"removed": removed_units})
        self.table_delete.value = df
        self.table_delete.selection = []

        # Merged
        merged_units = [m["unit_ids"] for m in self.controller.curation_data["merges"]]
        # for visualization, we make all row entries strings
        merged_units_str = []
        for group in merged_units:
            # convert to string
            group = [str(unit_id) for unit_id in group]
            merged_units_str.append(" - ".join(group))
        df = pd.DataFrame({"merges": merged_units_str})
        self.table_merge.value = df
        self.table_merge.selection = []

        # Splits
        split_units_str = []
        num_spikes = self.controller.num_spikes
        for split in self.controller.curation_data["splits"]:
            unit_id = split["unit_id"]
            num_indices = len(split["indices"][0])
            num_splits = f"({num_indices}-{num_spikes[unit_id] - num_indices})"
            split_units_str.append(f"{unit_id} {num_splits}")
        df = pd.DataFrame({"splits": split_units_str})
        self.table_split.value = df
        self.table_split.selection = []

        if not self.controller.current_curation_saved:
            self._panel_ensure_save_warning_message()
        else:
            self._panel_ensure_no_message()

    def _panel_ensure_save_warning_message(self):

        if self.layout[0].name == "curation_save_warning" or self.layout[0].name == "busy...":
            return

        import panel as pn

        alert_markdown = pn.pane.Markdown(
            f"""⚠️ Your curation is not saved!""",
            hard_line_break=True,
            styles={"color": "red", "font-size": "16px"},
            name="curation_save_warning",
        )

        self.layout.insert(0, alert_markdown)

    def _panel_ensure_no_message(self):
        if self.layout[0].name == "curation_save_warning":
            self.layout.pop(0)

    def _panel_update_unit_visibility(self, event):
        unit_dtype = self.controller.unit_ids.dtype
        if self.active_table == "delete":
            visible_unit_ids = self.table_delete.value["removed"].values[self.table_delete.selection].tolist()
            visible_unit_ids = [unit_dtype.type(unit_id) for unit_id in visible_unit_ids]
            self.controller.set_visible_unit_ids(visible_unit_ids)
            self.notify_unit_visibility_changed()
        elif self.active_table == "merge":
            merge_groups = self.table_merge.value["merges"].values[self.table_merge.selection].tolist()
            # self.controller.set_all_unit_visibility_off()
            visible_unit_ids = []
            for merge_group in merge_groups:
                merge_unit_ids = [unit_dtype.type(unit_id) for unit_id in merge_group.split(" - ")]
                visible_unit_ids.extend(merge_unit_ids)
            self.controller.set_visible_unit_ids(visible_unit_ids)
            self.notify_unit_visibility_changed()
        elif self.active_table == "split":
            # this is handled by the table callback to properly set the selected spikes, so we do nothing here
            pass


    def _panel_restore_units(self, event):
        from .utils_panel import schedule_curation_change

        schedule_curation_change(self.restore_units)

    def _panel_unmerge(self, event):
        from .utils_panel import schedule_curation_change

        schedule_curation_change(self.unmerge)

    def _panel_apply_curation_to_analyzer(self, event):
        self.apply_curation_to_analyzer()

    def _panel_restore_original_analyzer(self, event):
        self.restore_original_analyzer()

    def _panel_unsplit(self, event):
        from .utils_panel import schedule_curation_change

        schedule_curation_change(self.unsplit)

    def _panel_save_curation_callback(self, event):
        from .utils_panel import schedule_curation_change

        # scheduled like the other curation changes, so that all the changes
        # received before the click are applied when the curation is saved
        def _apply():
            self.controller.save_curation_callback()
            self.refresh()

        schedule_curation_change(_apply)

    def _panel_upload_curation(self, event):
        from .utils_panel import schedule_curation_change

        if event.new is None:
            return

        def _apply():
            try:
                self.upload_curation(event.new.decode())
            except Exception as e:
                self.warning(f"Invalid curation file: {e}")

        schedule_curation_change(_apply)

    def _panel_generate_json(self):
        # Get the path from the text input
        export_path = Path("curation.json")
        # Save the JSON file
        curation_model = self.controller.construct_final_curation()
        with export_path.open("w") as f:
            f.write(curation_model.model_dump_json(indent=4))

        self.controller.current_curation_saved = True

        self.refresh()

        return export_path

    def _panel_get_delete_table_selection(self):
        selected_items = self.table_delete.selection
        if len(selected_items) == 0:
            return None
        else:
            return self.table_delete.value["removed"].values[selected_items].tolist()

    def _panel_get_merge_table_row(self):
        selected_items = self.table_merge.selection
        if len(selected_items) == 0:
            return None
        else:
            return selected_items

    def _panel_get_split_table_row(self):
        selected_items = self.table_split.selection
        if len(selected_items) == 0:
            return None
        else:
            return selected_items

    def _panel_handle_shortcut(self, event):
        from .utils_panel import schedule_curation_change

        if event.data == "restore":
            schedule_curation_change(self.restore_units)
        elif event.data == "unmerge":
            schedule_curation_change(self.unmerge)
        elif event.data == "unsplit":
            schedule_curation_change(self.unsplit)

    def _panel_on_unit_visibility_changed(self):
        for table in [self.table_delete, self.table_merge, self.table_split]:
            table.selection = []
        self.active_table = None

    def _panel_on_deleted_col(self, row):
        self.active_table = "delete"

    def _panel_on_merged_col(self, row):
        self.active_table = "merge"

    def _panel_on_split_col(self, row):
        self.active_table = "split"

    def _panel_on_table_selection_changed(self):
        """
        Unified handler for all table selection changes.
        Determines which table was changed and updates visibility accordingly.
        """
        import panel as pn

        # Determine which table triggered the change
        if self.active_table == "delete" and len(self.table_delete.selection) > 0:
            self.table_merge.selection = []
            self.table_split.selection = []
            # Defer to avoid nested Bokeh callbacks (especially from ctrl+click)
            pn.state.execute(lambda: self._panel_update_unit_visibility(None), schedule=True)
        elif self.active_table == "merge" and len(self.table_merge.selection) > 0:
            self.table_delete.selection = []
            self.table_split.selection = []
            # Defer to avoid nested Bokeh callbacks (especially from ctrl+click)
            pn.state.execute(lambda: self._panel_update_unit_visibility(None), schedule=True)
        elif self.active_table == "split" and len(self.table_split.selection) > 0:
            self.table_delete.selection = []
            self.table_merge.selection = []
            # Handle split specially (sets selected spikes) - also deferred
            def handle_split():
                split_unit_str = self.table_split.value["splits"].values[self.table_split.selection[0]]
                split_unit_id = self.controller.unit_ids.dtype.type(split_unit_str.split(" ")[0])
                self.select_and_notify_split(split_unit_id)
            # Defer to avoid nested Bokeh callbacks (especially from ctrl+click)
            pn.state.execute(handle_split, schedule=True)
        elif len(self.table_delete.selection) == 0 and len(self.table_merge.selection) == 0 and len(self.table_split.selection) == 0:
            # All tables are cleared
            self.active_table = None


    def _conditional_refresh_merge(self):
        # Check if the view is active before refreshing
        return self.is_view_active() and self.active_table == "merge"

    def _conditional_refresh_delete(self):
        # Check if the view is active before refreshing
        return self.is_view_active() and self.active_table == "delete"

    def _conditional_refresh_split(self):
        # Check if the view is active before refreshing
        return self.is_view_active() and self.active_table == "split"


CurationView._gui_help_txt = """
## Curation View

The curation view shows the current status of the curation process and allows the user to manually visualize,
revert, and export the curation data.

### Controls
- **save in analyzer**/**save data**: Save the current curation state in the analyzer. 
  If a custom save callback is provided, it will be used instead.
- **export/download JSON**: Export the current curation state to a JSON file.
- **restore**: Restore the selected unit from the deleted units table.
- **unmerge**: Unmerge the selected merges from the merged units table.
- **unsplit**: Unsplit the selected split groups from the split units table.
- **press 'ctrl+r'**: Restore the selected units from the deleted units table.
- **press 'ctrl+u'**: Unmerge the selected merges from the merged units table.
- **press 'ctrl+x'**: Unsplit the selected split groups from the split units table.
"""
