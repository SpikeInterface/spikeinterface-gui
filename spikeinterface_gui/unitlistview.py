from .view_base import ViewBase



class UnitListView(ViewBase):
    id = "unitlist"
    _supported_backend = ['qt', 'panel']
    # _settings = [] # this is a hack to create the settings button
    _settings = None

    def __init__(self, controller=None, parent=None, backend="qt"):
        UnitListView._settings = [
            {'name': col, 'type': 'bool', 'value': col in controller.displayed_unit_properties, 'default': True}
            for col in controller.units_table.columns
        ]
        ViewBase.__init__(self, controller=controller, parent=parent, backend=backend)


    ## common ##
    def get_selected_unit_ids(self):
        if self.backend == 'qt':
            return self._qt_get_selected_unit_ids()
        elif self.backend == 'panel':
            return self._panel_get_selected_unit_ids()

    def on_manual_curation_updated(self):
        return self.update_manual_labels()

    def update_manual_labels(self):
        if self.backend == 'qt':
            self._qt_full_table_refresh()
        elif self.backend == 'panel':
            self._panel_update_labels()

    ## Qt ##
    def _qt_make_layout(self):
        
        from .myqt import QT

        self.menu = None
        self.layout = QT.QVBoxLayout()
        
        tb = self.qt_widget.view_toolbar
        but = QT.QPushButton('columns')
        but.clicked.connect(self._qt_select_columns)
        tb.addWidget(but)

        self._qt_setup_visible_columns()

        # h = QT.QHBoxLayout()
        # self.layout.addLayout(h)
        # h.addStretch()
        
        self.table = QT.QTableWidget()
        self.layout.addWidget(self.table)
        self.table.itemChanged.connect(self._qt_on_item_changed)
        self.table.cellDoubleClicked.connect(self._qt_on_double_clicked)
        self.shortcut_visible = QT.QShortcut(self.qt_widget)
        self.shortcut_visible.setKey(QT.QKeySequence(QT.Key_Space))
        self.shortcut_visible.activated.connect(self._qt_on_visible_shortcut)
        
        # Enable column dragging
        header = self.table.horizontalHeader()
        header.setSectionsMovable(True)
        header.sectionMoved.connect(self._qt_on_column_moved)
        
        # Store original column order
        self.column_order = None
        
        self.menu = QT.QMenu()

        self.shortcut_only_previous = QT.QShortcut(self.qt_widget)
        self.shortcut_only_previous.setKey(QT.QKeySequence(QT.CTRL | QT.Key_Up))
        self.shortcut_only_previous.activated.connect(self._qt_on_only_previous_shortcut)

        self.shortcut_only_next = QT.QShortcut(self.qt_widget)
        self.shortcut_only_next.setKey(QT.QKeySequence(QT.CTRL | QT.Key_Down))
        self.shortcut_only_next.activated.connect(self._qt_on_only_next_shortcut)
        
        if self.controller.curation:
            act = self.menu.addAction('Delete')
            act.triggered.connect(self._qt_delete_unit)
            act = self.menu.addAction('Merge selected')
            act.triggered.connect(self._qt_merge_selected)
            act = self.menu.addAction('Remove from merge')
            act.triggered.connect(self._qt_remove_from_merge)
            self.shortcut_delete = QT.QShortcut(self.qt_widget)
            self.shortcut_delete.setKey(QT.QKeySequence("ctrl+d"))
            self.shortcut_delete.activated.connect(self._qt_on_delete_shortcut)
            self.shortcut_merge = QT.QShortcut(self.qt_widget)
            self.shortcut_merge.setKey(QT.QKeySequence("ctrl+m"))
            self.shortcut_merge.activated.connect(self._qt_on_merge_shortcut)

            self.shortcut_good = None
            self.shortcut_mua = None
            self.shortcut_noise = None
            if self.controller.has_default_quality_labels:
                self.shortcut_clear = QT.QShortcut(self.qt_widget)
                self.shortcut_clear.setKey(QT.QKeySequence('c'))
                self.shortcut_clear.activated.connect(lambda: self._qt_set_default_label(None))

                self.shortcut_good = QT.QShortcut(self.qt_widget)
                self.shortcut_good.setKey(QT.QKeySequence('g'))
                self.shortcut_good.activated.connect(lambda: self._qt_set_default_label('good'))

                self.shortcut_mua = QT.QShortcut(self.qt_widget)
                self.shortcut_mua.setKey(QT.QKeySequence('m'))
                self.shortcut_mua.activated.connect(lambda: self._qt_set_default_label('MUA'))

                self.shortcut_noise = QT.QShortcut(self.qt_widget)
                self.shortcut_noise.setKey(QT.QKeySequence('n'))
                self.shortcut_noise.activated.connect(lambda: self._qt_set_default_label('noise'))

    def _qt_setup_visible_columns(self):

        import pyqtgraph as pg

        # on reinitialize the previous tree must be discarded, otherwise it stays in the
        # layout with stale columns and its signal still connected
        tree_index = 0
        if getattr(self, "tree_visible_columns", None) is not None:
            self.visible_columns.sigTreeStateChanged.disconnect(self._qt_on_visible_columns_changed)
            tree_index = self.layout.indexOf(self.tree_visible_columns)
            self.layout.removeWidget(self.tree_visible_columns)
            self.tree_visible_columns.setParent(None)
            self.tree_visible_columns.deleteLater()
            self.tree_visible_columns = None

        visible_cols = []
        for col in self.controller.units_table.columns:
            visible_cols.append(
                {'name': str(col), 'type': 'bool', 'value': col in self.controller.displayed_unit_properties, 'default': True}
            )
        self.visible_columns = pg.parametertree.Parameter.create( name='visible columns', type='group', children=visible_cols)
        self.tree_visible_columns = pg.parametertree.ParameterTree(parent=self.qt_widget)
        self.tree_visible_columns.header().hide()
        self.tree_visible_columns.setParameters(self.visible_columns, showTop=True)

        self.visible_columns.sigTreeStateChanged.connect(self._qt_on_visible_columns_changed)
        self.layout.insertWidget(tree_index, self.tree_visible_columns)
        self.tree_visible_columns.hide()

    def _qt_reinitialize(self):

        self._qt_setup_visible_columns()
        self._qt_full_table_refresh()
        self._qt_refresh()

    def _qt_on_column_moved(self, logical_index, old_visual_index, new_visual_index):
        # Update stored column order
        self.column_order = [self.table.horizontalHeader().logicalIndex(i) for i in range(self.table.columnCount())]

    def _qt_select_columns(self):
        if not self.tree_visible_columns.isVisible():
            self.tree_visible_columns.show()
        else:
            self.tree_visible_columns.hide()

    def _qt_on_visible_columns_changed(self):
        new_displayed = [col for col in self.controller.units_table.columns if self.visible_columns[col]]
        self.controller.displayed_unit_properties = new_displayed
        self._qt_full_table_refresh()
    
    def _qt_on_unit_visibility_changed(self):
        from .myqt import QT

        self._qt_refresh_visibility_items()

    def _qt_refresh_visibility_items(self):
        from .myqt import QT

        self.table.itemChanged.disconnect(self._qt_on_item_changed)

        visible_unit_ids = self.controller.get_visible_unit_ids()

        view_target_unit_id = visible_unit_ids[0]
        target_item = self.items_visibility[view_target_unit_id]
        self.table.scrollToItem(target_item, QT.QAbstractItemView.PositionAtCenter)

        for unit_id in self.controller.unit_ids:
            item = self.items_visibility[unit_id]
            item.setCheckState(QT.Qt.Unchecked)
        for unit_id in visible_unit_ids:
            item = self.items_visibility[unit_id]
            item.setCheckState(QT.Qt.Checked)

        self.table.clearSelection()
        for unit_id in visible_unit_ids:
            # This accounts for row ordering when table sorted by e.g. a metric value
            row = self.items_visibility[unit_id].row()
            # selectRow would replace the selection in ExtendedSelection mode, keeping only the last unit
            self.table.selectionModel().select(
                self.table.model().index(row, 0), QT.QItemSelectionModel.Select | QT.QItemSelectionModel.Rows
            )

        self._qt_refresh_color_icons()

    def _qt_refresh_color_icons(self):
        from .myqt import QT
        # refresh colors
        for i, unit_id in enumerate(self.controller.unit_ids):
            self.items_icon[unit_id].setIcon(self.get_unit_icon(unit_id))

        self.table.itemChanged.connect(self._qt_on_item_changed)

    def _qt_refresh(self):
        if hasattr(self, 'items_visibility'):
            self._qt_refresh_visibility_items()
        else:
            self._qt_full_table_refresh()
        

    def _qt_set_default_label(self, label):

        selected_unit_ids = self.get_selected_unit_ids()
        for unit_id in selected_unit_ids:
            self.controller.set_label_to_unit(unit_id, "quality", label)

        self.notify_manual_curation_updated()

        selected_rows = self._qt_get_selected_rows()
        for row in selected_rows:
            curation_label = self.table.item(row, self.label_columns[0])
            curation_label.setText(label)
        
        self._qt_on_only_next_shortcut()

    def _qt_full_table_refresh(self):
        # TODO sam make this faster

        from .myqt import QT
        from .utils_qt import OrderableCheckItem, CustomItem, CustomItemUnitID, UnitTableDelegate

        self.table.itemChanged.disconnect(self._qt_on_item_changed)
        
        # Store current column order before clearing
        if self.table.columnCount() > 0:
            self.column_order = [self.table.horizontalHeader().logicalIndex(i) for i in range(self.table.columnCount())]
        
        self.table.clear()

        internal_column_names = ['unit_id', 'visible',  'channel_id']

        # internal labels
        column_labels = list(internal_column_names)

        if self.controller.curation:
            label_definitions = self.controller.get_curation_label_definitions()
            num_labels = len(label_definitions)
            column_labels += [k for k, label_def in label_definitions.items()]
        else:
            label_definitions = None
            num_labels = 0
        
        column_labels += self.controller.displayed_unit_properties
        
        self.table.setColumnCount(len(column_labels))
        self.table.setHorizontalHeaderLabels(column_labels)

        self.table.setContextMenuPolicy(QT.Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._qt_on_open_context_menu)
        self.table.setSelectionMode(QT.QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QT.QAbstractItemView.SelectRows)

        unit_ids = self.controller.unit_ids
        
        self.table.setRowCount(len(unit_ids))
        self.table.setSortingEnabled(False)


        visible_unit_ids = self.controller.get_visible_unit_ids()

        # internal_column_names
        self.items_visibility = {}
        self.items_icon = {}
        for i, unit_id in enumerate(unit_ids):
            icon = self.get_unit_icon(unit_id)
            
            # item = QT.QTableWidgetItem( f'{unit_id}')
            item = CustomItemUnitID(unit_ids, f'{unit_id}')
            item.setFlags(QT.Qt.ItemIsEnabled|QT.Qt.ItemIsSelectable)
            self.table.setItem(i,0, item)
            item.setIcon(icon)
            self.items_icon[unit_id] = item
            
            item = OrderableCheckItem('')
            item.setFlags(QT.Qt.ItemIsEnabled|QT.Qt.ItemIsSelectable|QT.Qt.ItemIsUserCheckable)
            
            item.setCheckState({ False: QT.Qt.Unchecked, True : QT.Qt.Checked}[unit_id in visible_unit_ids])
            self.table.setItem(i,1, item)
            item.unit_id = unit_id
            self.items_visibility[unit_id] = item
            
            channel_index = self.controller.get_main_channel(unit_id)
            channel_id = self.controller.channel_ids[channel_index]
            item = CustomItem(f'{channel_id}')
            item.setFlags(QT.Qt.ItemIsEnabled|QT.Qt.ItemIsSelectable)
            self.table.setItem(i, 2, item)

            n_first = len(internal_column_names)
            self.label_columns = list(range(n_first, n_first + num_labels))
            self.label_definitions_by_cols = {}
            if label_definitions is not None:
                for ix, (category, label_def) in enumerate(label_definitions.items()):
                    col = self.label_columns[ix]
                    self.label_definitions_by_cols[col] = category
                    label = self.controller.get_unit_label(unit_id, category)
                    label = label if label is not None else ''
                    item = QT.QTableWidgetItem( f'{label}')
                    self.table.setItem(i, n_first + ix, item)
                delegate = UnitTableDelegate(parent=self.table, label_definitions=label_definitions, label_columns=self.label_columns)
                self.table.setItemDelegate(delegate)

            for m, col in enumerate(self.controller.displayed_unit_properties):
                v = self.controller.units_table.loc[unit_id, col]
                if isinstance(v, float):
                    item = CustomItem(f'{v:0.2f}')
                else:
                    item = CustomItem(f'{v}')
                self.table.setItem(i, n_first + num_labels + m, item)

        for i in range(5):
            self.table.resizeColumnToContents(i)
        self.table.setSortingEnabled(True)

        # re-select the appropriate unit on a full refresh
        self.table.clearSelection()
        for unit_id in visible_unit_ids:
            item = self.items_visibility[unit_id]
            # this logic is needed when table is sorted by e.g. a metric
            self.table.selectionModel().select(
                self.table.model().index(item.row(), 0),
                QT.QItemSelectionModel.Select | QT.QItemSelectionModel.Rows
            )
        if len(visible_unit_ids) > 0:
            target_item = self.items_visibility[visible_unit_ids[0]]
            self.table.scrollToItem(target_item, QT.QAbstractItemView.PositionAtCenter)

        self.table.itemChanged.connect(self._qt_on_item_changed)
        
        # Restore column order if it exists
        if self.column_order is not None and len(self.column_order) == self.table.columnCount():
            header = self.table.horizontalHeader()
            for visual_index, logical_index in enumerate(self.column_order):
                current_visual = header.visualIndex(logical_index)
                if current_visual != visual_index:
                    header.moveSection(current_visual, visual_index)

    def _qt_on_item_changed(self, item):
        from .myqt import QT

        col = item.column()
        if col == 1:
            is_visible = item.checkState() == QT.Qt.Checked
            # visibility checkbox
            unit_id = item.unit_id
            current_visible_units = self.controller.get_visible_unit_ids()
            self.controller.set_unit_visibility(unit_id, is_visible)
            updated_visibile_units = self.controller.get_visible_unit_ids()
            if set(current_visible_units) != set(updated_visibile_units):
                self.notify_unit_and_channel_visibility_changed()


        elif col in self.label_columns:
            # label combobox
            category = self.label_definitions_by_cols[col]
            row = item.row()
            new_label = self.table.item(row, col).text()
            if new_label == '':
                new_label = None
            unit_id = self.table.item(row, 1).unit_id
            self.controller.set_label_to_unit(unit_id, category, new_label)

    def _qt_on_double_clicked(self, row, col):
        unit_id = self.table.item(row, 1).unit_id
        current_visible_units = self.controller.get_visible_unit_ids()
        self.controller.set_visible_unit_ids([unit_id])
        updated_visibile_units = self.controller.get_visible_unit_ids()
        if set(current_visible_units) != set(updated_visibile_units):
            self.notify_unit_and_channel_visibility_changed()
            self._qt_refresh_visibility_items()
    
    def _qt_on_open_context_menu(self):
        self.menu.popup(self.qt_widget.cursor().pos())
    
    def _qt_get_selected_rows(self):
        rows = []
        for item in self.table.selectedItems():
            if item.column() != 1: continue
            rows.append(item.row())
        return sorted(rows)

    def _qt_get_selected_unit_ids(self):
        unit_ids = []
        for item in self.table.selectedItems():
            if item.column() != 1: continue
            unit_ids.append(item.unit_id)
        return unit_ids

    def _qt_on_visible_shortcut(self):
        rows = self._qt_get_selected_rows()

        current_visible_units = self.controller.get_visible_unit_ids()
        self.controller.set_visible_unit_ids(self.get_selected_unit_ids())
        updated_visibile_units = self.controller.get_visible_unit_ids()
        if set(current_visible_units) != set(updated_visibile_units):
            self.notify_unit_and_channel_visibility_changed()
            self._qt_refresh_visibility_items()

            for row in rows:
                self.table.selectRow(row)

    def _qt_on_only_previous_shortcut(self):
        sel_rows = self._qt_get_selected_rows()
        if len(sel_rows) == 0:
            sel_rows = [self.table.rowCount()]
        new_row = max(sel_rows[0] - 1, 0)
        unit_id = self.table.item(new_row, 1).unit_id
        current_visible_units = self.controller.get_visible_unit_ids()
        self.controller.set_visible_unit_ids([unit_id])
        updated_visibile_units = self.controller.get_visible_unit_ids()
        if set(current_visible_units) != set(updated_visibile_units):
            self.notify_unit_visibility_changed()
            self._qt_refresh_visibility_items()
            self.table.clearSelection()
            self.table.selectRow(new_row)

    def _qt_on_only_next_shortcut(self):
        sel_rows = self._qt_get_selected_rows()
        if len(sel_rows) == 0:
            sel_rows = [-1]
        new_row = min(sel_rows[-1] + 1, self.table.rowCount() - 1)
        unit_id = self.table.item(new_row, 1).unit_id
        current_visible_units = self.controller.get_visible_unit_ids()
        self.controller.set_visible_unit_ids([unit_id])
        updated_visibile_units = self.controller.get_visible_unit_ids()
        if set(current_visible_units) != set(updated_visibile_units):
            self.notify_unit_and_channel_visibility_changed()
            self._qt_refresh_visibility_items()
            self.table.clearSelection()
            self.table.selectRow(new_row)

    def _qt_on_delete_shortcut(self):
        sel_rows = self._qt_get_selected_rows()
        self._qt_delete_unit()
        if len(sel_rows) > 0:
            self.table.clearSelection()
            self.table.setCurrentCell(min(sel_rows[-1] + 1, self.table.rowCount() - 1), 0)


    def _qt_delete_unit(self):
        removed_unit_ids = self.get_selected_unit_ids()
        success = self.controller.make_manual_delete_if_possible(removed_unit_ids)
        if not success:
            self.warning("Delete could not be performed. Ensure unit ids are not removed or merged already.")
            return
        self.notify_manual_curation_updated()

    def _qt_on_merge_shortcut(self):
        sel_rows = self._qt_get_selected_rows()
        self._qt_merge_selected()
        if len(sel_rows) > 0:
            self.table.clearSelection()
            self.table.setCurrentCell(min(sel_rows[-1] + 1, self.table.rowCount() - 1), 0)

    def _qt_merge_selected(self):
        merge_unit_ids = self.get_selected_unit_ids()
        success = self.controller.make_manual_merge_if_possible(merge_unit_ids)
        if not success:
            self.warning(
                "Merge could not be performed. Ensure unit ids are not removed "
                "merged, or split already."
            )
            return
        else:
            self.notify_manual_curation_updated()

    def _qt_remove_from_merge(self):
        merge_unit_ids = self.get_selected_unit_ids()
        success = self.controller.remove_units_from_merge_if_possible(merge_unit_ids)
        if not success:
            self.warning(
                "Could not remove units from a merge. Ensure all selected units are in a merge group, and that you are not leaving zero or one units in the merge group."
            )
            return
        else:
            self.notify_manual_curation_updated()

    ## panel zone ##
    def _panel_create_table(self):
        import pandas as pd
        import matplotlib.colors as mcolors
        from bokeh.models.widgets.tables import BooleanFormatter, SelectEditor
        from .utils_panel import make_unit_formatter, SelectableTabulator

        unit_ids = self.controller.unit_ids

        # set unmutable data
        data = {
            "unit_id": [],
            "visible": list(self.controller.get_units_visibility_mask()),
        }
        frozen_columns = ["unit_id", "visible"]
        if self.label_definitions is not None:
            for label in self.label_definitions:
                data[label] = [""] * len(unit_ids)
                # pre-populate labels with existing curation
                for unit_index, unit_id in enumerate(unit_ids):
                    label_value = self.controller.get_unit_label(unit_id, label)
                    # use "" (not None) so empty cells stay blank instead of showing NaN
                    data[label][unit_index] = label_value if label_value is not None else ""
                if label == "quality":
                    frozen_columns.append(label)
        data["channel_id"] = []

        self.main_cols = list(data.keys())
        for unit_index, unit_id in enumerate(unit_ids):
            data["unit_id"].append(
                {"id": str(unit_id), "color": mcolors.to_hex(self.controller.get_unit_color(unit_id)),
                 "shape": self.controller.get_unit_shape(unit_id)}
            )
            data["channel_id"].append(
                self.controller.channel_ids[self.controller.get_main_channel(unit_id)]
            )
        for col in self.controller.displayed_unit_properties:
            if col in self.controller.units_table.columns:
                data[col] = self.controller.units_table[col]

        df = pd.DataFrame(
            data=data,
            index=unit_ids
        )
        formatters = {
            "unit_id": make_unit_formatter(),
            "visible": BooleanFormatter()
        }
        editors = {}

        for col in df.columns:
            if col != "visible":
                editors[col] = {'type': 'editable', 'value': False}
        if self.label_definitions is not None:
            for label in self.label_definitions:
                editors[label] = SelectEditor(options=[""] + list(self.label_definitions[label]['label_options']))

        # Here we make a copy so we can filter the data
        self.table = SelectableTabulator(
            df,
            formatters=formatters,
            frozen_columns=frozen_columns,
            sizing_mode="stretch_both",
            layout="fit_data",
            show_index=False,
            selectable=True,
            editors=editors,
            pagination=None,
            # SelectableTabulator functions
            skip_sort_columns=["unit_id"],
            parent_view=self,
            conditional_shortcut=self.is_view_active,
            on_only_function=self._panel_on_only_selection,
            column_callbacks={"visible": self._panel_on_visible_checkbox_toggled},
        )
        self.table.tabulator.on_edit(self._panel_on_edit)

    def _panel_make_layout(self):
        import panel as pn
        from .utils_panel import KeyboardShortcut, KeyboardShortcuts

        pn.extension("tabulator")

        if self.controller.curation:
            self.label_definitions = self.controller.get_curation_label_definitions()
        else:
            self.label_definitions = None

        self._panel_create_table()

        self.refresh_button = pn.widgets.Button(name="↻", button_type="default")

        button_list = []

        if self.controller.curation:
            self.delete_button = pn.widgets.Button(name="Delete", button_type="default")
            self.merge_button = pn.widgets.Button(name="Merge", button_type="default")
            self.unmerge_button = pn.widgets.Button(name="Unmerge", button_type="default")
            button_list.extend(
                [
                    self.delete_button,
                    self.merge_button,
                    self.unmerge_button,
                ]
            )

        button_list.append(self.refresh_button)

        self.info_text = pn.pane.HTML("")

        buttons = pn.Row(*button_list, sizing_mode="stretch_width")

        # shortcuts
        shortcuts = [KeyboardShortcut(name="visible", key=" ", ctrlKey=False),]
        if self.controller.curation:
            shortcuts.extend(
                [
                    KeyboardShortcut(name="delete", key="d", ctrlKey=True),
                    KeyboardShortcut(name="merge", key="m", ctrlKey=True),
                ]
            )
            if self.controller.has_default_quality_labels:
                shortcuts.extend(
                    [
                        KeyboardShortcut(name="clear", key="c", ctrlKey=False),
                        KeyboardShortcut(name="good", key="g", ctrlKey=False),
                        KeyboardShortcut(name="mua", key="m", ctrlKey=False),
                        KeyboardShortcut(name="noise", key="n", ctrlKey=False),
                    ]
                )
        shortcuts_component = KeyboardShortcuts(shortcuts=shortcuts)
        shortcuts_component.on_msg(self._panel_handle_shortcut)

        if self.layout is None:
            self.layout = pn.Column(
                pn.Row(
                    self.info_text,
                ),
                buttons,
                sizing_mode="stretch_both",
            )

            self.layout.append(self.table)
            self.layout.append(shortcuts_component)
        else:
            self.layout[0][0] = self.info_text
            self.layout[1] = buttons
            self.layout[2] = self.table
            self.layout[3] = shortcuts_component

        self.refresh_button.on_click(self._panel_refresh_click)

        if self.controller.curation:
            self.delete_button.on_click(self._panel_delete_unit_callback)
            self.merge_button.on_click(self._panel_merge_units_callback)
            self.unmerge_button.on_click(self._panel_remove_from_merge_callback)

    def _panel_on_settings_changed(self):
        # a column checkbox was toggled in the settings: update the displayed
        # properties and rebuild the table so columns are added/removed
        new_displayed = [col for col in self.controller.units_table.columns if self.settings[col]]
        self.controller.displayed_unit_properties = new_displayed

        # rebuild the table in place (keeps its position in the layout even if a
        # warning is currently inserted at index 0)
        # the layout stores the table's rendered panel (its __panel__()), not the
        # SelectableTabulator itself, so match on that to find its position
        old_panel = self.table.__panel__()
        table_index = next(i for i, obj in enumerate(self.layout.objects) if obj is old_panel)
        self._panel_create_table()
        self.layout[table_index] = self.table

        self._panel_refresh_header()

    def _panel_setup_visible_columns(self):
        from .backend_panel import create_settings, listen_setting_changes

        # Preserve existing column visibility preferences set by the user
        existing_values = {}
        if hasattr(self, "settings"):
            for col in self.controller.units_table.columns:
                try:
                    existing_values[col] = self.settings[col]
                except Exception:
                    pass

        # # Any column not in existing_values is new (added by curation).
        # # Add new columns to displayed_unit_properties so they appear by default.
        # for col in self.controller.units_table.columns:
        #     if col not in existing_values:
        #         self.controller.displayed_unit_properties.append(col)

        # Rebuild the class-level _settings list for all current columns
        UnitListView._settings = [
            {
                "name": str(col),
                "type": "bool",
                "value": existing_values.get(col, col in self.controller.displayed_unit_properties),
                "default": True,
            }
            for col in self.controller.units_table.columns
        ]

        # Recreate the settings proxy and re-register watchers on the new proxy
        create_settings(self)
        listen_setting_changes(self)

        # Update the gear-tab pn.Param widget so it reflects the new parameterized object
        if hasattr(self, "_panel_settings_widget"):
            self._panel_settings_widget.object = self.settings._parameterized

    def _panel_refresh_click(self, event):
        self.table.reset()
        self.refresh()
        self.notifier.notify_active_view_updated()

    def _panel_refresh(self):
        df = self.table.value
        dict_unit_visible = self.controller.get_dict_unit_visible()

        # only patch changed visible values
        indices_changed = []
        visible_values_changed = []
        for unit_id in df.index.values:
            if dict_unit_visible[unit_id] != df["visible"].loc[unit_id]:
                indices_changed.append(unit_id)
                visible_values_changed.append(dict_unit_visible[unit_id])

        if self.controller.main_settings['color_mode'] in ('color_by_visibility', 'color_only_visible'):
            # in the mode color change dynamically but without notify to avoid double refresh
            self._panel_refresh_colors()

        # refresh visible column
        self.table.patch_column("visible", visible_values_changed, indices_changed)

        # refresh header
        self._panel_refresh_header()

    def _panel_reinitialize(self):
        self._panel_setup_visible_columns()
        self._panel_make_layout()
        self._panel_refresh()

    def _panel_refresh_header(self):
        unit_ids = self.controller.unit_ids
        n1 = len(unit_ids)
        n2 = len(self.controller.get_visible_unit_ids())
        n3 = len(self.table.selection)
        txt = f"<b>All units</b>: {n1} - <b>visible</b>: {n2} - <b>selected</b>: {n3}"
        self.info_text.object = txt

    def _panel_delete_unit_callback(self, event):
        self._panel_delete_unit()
        self.notifier.notify_active_view_updated()

    def _panel_merge_units_callback(self, event):
        self._panel_merge_units()
        self.notifier.notify_active_view_updated()

    def _panel_remove_from_merge_callback(self, event):
        self._panel_remove_from_merge()
        self.notifier.notify_active_view_updated()

    def _panel_on_visible_checkbox_toggled(self, row):
        unit_ids = self.table.value.index.values
        selected_unit_id = unit_ids[row]
        self.controller.set_unit_visibility(selected_unit_id, not self.controller.get_unit_visibility(selected_unit_id))

        # update the visible column
        self.table.value.loc[self.controller.unit_ids, "visible"] = self.controller.get_units_visibility_mask()
        self.notify_unit_and_channel_visibility_changed()
        self.refresh()

    def _panel_on_unit_visibility_changed(self):
        import panel as pn

        # update selection to match visible units
        visible_units = self.controller.get_visible_unit_ids()
        unit_ids = list(self.table.value.index.values)
        rows_to_select = [unit_ids.index(unit_id) for unit_id in visible_units if unit_id in unit_ids]

        def _do_update():
            self.table.selection = rows_to_select

        pn.state.execute(_do_update, schedule=True)
        self.refresh()

    def _panel_refresh_colors(self):
        import matplotlib.colors as mcolors

        if self.controller.main_settings['color_mode'] in ('color_by_visibility', 'color_only_visible'):
            self.controller.refresh_colors()
            # in this mode the color is dynamic based on visibility, so we need to refresh all colors
            unit_ids_data = []
            for unit_id in self.table.value.index.values:
                unit_ids_data.append(
                    {
                        "id": str(unit_id),
                        "color": mcolors.to_hex(self.controller.get_unit_color(unit_id)),
                        "shape": self.controller.get_unit_shape(unit_id),
                    }
                )
            self.table.value.loc[:, "unit_id"] = unit_ids_data

    def _panel_on_unit_color_changed(self):
        # here we update the unit colors, since they are then fixed in the table
        # during refresh
        self._panel_refresh_colors()
        self.refresh()

    def _panel_on_edit(self, event):
        from .utils_panel import schedule_curation_change

        column = event.column
        if self.label_definitions is not None and column in self.label_definitions:
            row = event.row

            def _apply():
                unit_id = self.table.value.index[row]
                # event.value is filled from the table data on a worker thread and can be stale
                # when events are processed concurrently: read it again here
                new_label = self.table.value[column].iloc[row]
                if new_label == "":
                    new_label = None
                self.controller.set_label_to_unit(unit_id, column, new_label)
                self.notify_manual_curation_updated()
                # like in Qt, move to the next unit and make it visible alone
                self.table.select_next_row(only=False, from_row=row)
                return self._panel_on_only_selection

            schedule_curation_change(_apply)
        self.notifier.notify_active_view_updated()

    def _panel_update_labels(self):
        # this is called after a label change to update the table values
        for col in self.label_definitions:
            for row in range(len(self.table.value)):
                unit_id = self.table.value.index[row]
                label_value = self.controller.get_unit_label(unit_id, col)
                if label_value is None:
                    label_value = ""
                self.table.value.at[unit_id, col] = label_value
        self.refresh()

    def _panel_on_only_selection(self):
        selected_unit = self.table.selection[0]
        unit_id = self.table.value.index.values[selected_unit]
        current_visible_units = self.controller.get_visible_unit_ids()
        self.controller.set_visible_unit_ids([unit_id])
        updated_visibile_units = self.controller.get_visible_unit_ids()
        if set(current_visible_units) != set(updated_visibile_units):
            self._panel_refresh_colors()
            # update the visible column in place (patch_column avoids resetting the
            # table scroll position, which a full `self.table.value = df` would do)
            self.table.patch_column(
                "visible",
                list(self.controller.get_units_visibility_mask()),
                list(self.controller.unit_ids),
            )
            self.notify_unit_and_channel_visibility_changed()

    def _panel_get_selected_unit_ids(self):
        unit_ids = self.table.value.index.values
        return unit_ids[self.table.selection]

    def _panel_delete_unit(self):
        from .utils_panel import schedule_curation_change

        def _apply():
            removed_unit_ids = self.get_selected_unit_ids()
            success = self.controller.make_manual_delete_if_possible(removed_unit_ids)
            if not success:
                self.warning("Delete could not be performed. Ensure unit ids are not removed or merged already.")
                return
            self.notify_manual_curation_updated()
            self.refresh()

        schedule_curation_change(_apply)

    def _panel_merge_units(self):
        from .utils_panel import schedule_curation_change

        def _apply():
            merge_unit_ids = self.get_selected_unit_ids()
            success = self.controller.make_manual_merge_if_possible(merge_unit_ids)
            if not success:
                self.warning(
                    "Merge could not be performed. Ensure unit ids are not removed "
                    "merged, or split already."
                )
                return
            self.notify_manual_curation_updated()
            self.refresh()

        schedule_curation_change(_apply)

    def _panel_remove_from_merge(self):
        from .utils_panel import schedule_curation_change

        def _apply():
            merge_unit_ids = self.get_selected_unit_ids()
            success = self.controller.remove_units_from_merge_if_possible(merge_unit_ids)
            if not success:
                self.warning(
                    "Could not remove units from a merge. Ensure all selected units are in a merge "
                    "group, and that you are not leaving zero or one units in the merge group."
                )
                return
            self.notify_manual_curation_updated()
            self.refresh()

        schedule_curation_change(_apply)

    def _panel_set_default_label(self, label):
        from .utils_panel import schedule_curation_change

        def _apply():
            # the selection is read here (on the event loop), so it reflects the
            # select_next_row of the previous label change
            selected_unit_ids = self._panel_get_selected_unit_ids()
            if len(selected_unit_ids) == 0:
                return
            for unit_id in selected_unit_ids:
                self.controller.set_label_to_unit(unit_id, "quality", label)
            self.table.value.loc[selected_unit_ids, "quality"] = label if label is not None else ""
            self.notify_manual_curation_updated()
            self.refresh()
            # like in Qt, move to the next unit and make it visible alone
            self.table.select_next_row(only=False)
            return self._panel_on_only_selection

        schedule_curation_change(_apply)

    def _panel_handle_shortcut(self, event):
        if self.is_view_active():
            selected_unit_ids = self._panel_get_selected_unit_ids()
            if event.data in ["delete", "merge", "good", "mua", "noise"]:
                if not self.controller.curation:
                    return
            if event.data == "delete":
                self._panel_delete_unit()
            elif event.data == "merge":
                if self.controller.curation:
                    self._panel_merge_units()
            elif event.data == "visible":
                current_visibile_units = self.controller.get_visible_unit_ids()
                self.controller.set_visible_unit_ids(selected_unit_ids)
                updated_visibile_units = self.controller.get_visible_unit_ids()
                if set(current_visibile_units) != set(updated_visibile_units):
                    self.notify_unit_and_channel_visibility_changed()
                    self.refresh()
            elif event.data == "clear":
                self._panel_set_default_label(None)
            elif event.data == "good":
                self._panel_set_default_label("good")
            elif event.data == "mua":
                self._panel_set_default_label("MUA")
            elif event.data == "noise":
                self._panel_set_default_label("noise")


UnitListView._gui_help_txt = """
## Unit List

This view controls the visibility of units.

### Controls
* **check box** : make visible or unvisible
* **double click** : make it visible alone
* **space** : make selected units visible
* **arrow up/down** : select next/previous unit
* **ctrl + arrow up/down** : select next/previous unit and make it visible alone
* **press 'ctrl+d'** : delete selected units (if curation=True)
* **press 'ctrl+m'** : merge selected units (if curation=True)
* **press 'c'** : clear label of selected units (if curation=True)
* **press 'g'** : label selected units as good (if curation=True)
* **press 'm'** : label selected units as mua (if curation=True)
* **press 'n'** : label selected units as noise (if curation=True)
* **drag column headers** : reorder columns (Qt-only)
* **click on column header** : sort by this column (Qt-only)
* **"↻"** : reset the unit table
"""
