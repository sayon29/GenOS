from PySide6.QtCore import Qt, QDate, Signal
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QFormLayout, QLabel, QScrollArea,
    QLineEdit, QPlainTextEdit, QCheckBox, QComboBox, QDateEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QAbstractItemView, QMessageBox, QDialog,
    QDialogButtonBox, QGroupBox, QHBoxLayout,
)


class RecordForm(QWidget):
    def __init__(self, fields, payload=None):
        super().__init__()
        self.fields = fields
        self.inputs = {}
        self.included = {}
        layout = QFormLayout(self)
        for f in fields:
            if f.type == 'multiline_text':
                widget = QPlainTextEdit()
                widget.setMaximumHeight(100)
            elif f.type == 'boolean':
                widget = QCheckBox()
            elif f.type == 'enum':
                widget = QComboBox()
                widget.addItems(f.options)
            elif f.type == 'date':
                widget = QDateEdit(QDate.currentDate())
                # Match Python's validated ISO-date range rather than Qt's
                # default lower bound (which clamps older saved dates).
                widget.setDateRange(QDate(1, 1, 1), QDate(9999, 12, 31))
                widget.setDisplayFormat('yyyy-MM-dd')
                widget.setCalendarPopup(True)
            else:
                widget = QLineEdit()
                if f.type in ('integer', 'number'):
                    widget.setPlaceholderText('Integer' if f.type == 'integer' else 'Number')
            widget.setObjectName(f.id)
            self.inputs[f.id] = widget
            container = QWidget()
            row = QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(widget)
            if not f.required:
                enabled = QCheckBox('Include')
                enabled.setChecked(payload is not None and payload.get(f.id) is not None)
                widget.setEnabled(enabled.isChecked())
                enabled.toggled.connect(widget.setEnabled)
                self.included[f.id] = enabled
                row.addWidget(enabled)
            label = QLabel(f.label + (' *' if f.required else ''))
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addRow(label, container)
            if payload is not None and payload.get(f.id) is not None:
                value = payload[f.id]
                if f.type == 'boolean':
                    widget.setChecked(value)
                elif f.type == 'enum':
                    widget.setCurrentText(value)
                elif f.type == 'date':
                    widget.setDate(QDate.fromString(value, 'yyyy-MM-dd'))
                elif f.type == 'multiline_text':
                    widget.setPlainText(str(value))
                else:
                    widget.setText(str(value))

    def values(self):
        result = {}
        for f in self.fields:
            w = self.inputs[f.id]
            if f.id in self.included and not self.included[f.id].isChecked():
                value = None
            elif f.type == 'boolean':
                value = w.isChecked()
            elif f.type == 'enum':
                value = w.currentText()
            elif f.type == 'date':
                value = w.date().toString('yyyy-MM-dd')
            elif f.type == 'multiline_text':
                value = w.toPlainText()
            else:
                value = w.text()
                try:
                    if value.strip() and f.type == 'integer':
                        value = int(value)
                    elif value.strip() and f.type == 'number':
                        value = float(value)
                except ValueError:
                    raise ValueError(f'{f.label} must be a valid {f.type}.') from None
            result[f.id] = value
        return result


class RuntimeWindow(QMainWindow):
    modify_requested = Signal()
    history_requested = Signal()
    records_changed = Signal()

    def __init__(self, spec, store, *, managed=False):
        super().__init__()
        self.managed = managed
        self.resize(850, 700)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.reload_definition(spec, store)

    def reload_definition(self, spec, store):
        self.spec, self.store = spec, store
        self.tables, self.metrics, self.forms, self.charts = {}, {}, {}, {}
        self.setWindowTitle(f'{spec.name} — GenOS')
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        self.setCentralWidget(scroll)
        scroll.setWidget(content)
        if self.managed:
            controls = QHBoxLayout()
            self.modify_button = QPushButton('Modify with AI')
            self.modify_button.clicked.connect(self.modify_requested.emit)
            controls.addWidget(self.modify_button)
            self.history_button = QPushButton('View version history')
            self.history_button.clicked.connect(self.history_requested.emit)
            controls.addWidget(self.history_button)
            layout.addLayout(controls)
        collections = {c.id: c for c in spec.collections}
        for component in spec.components:
            c = component
            if c.type in ('heading', 'paragraph'):
                label = QLabel(c.label)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                if c.type == 'heading':
                    font = label.font()
                    font.setPointSize(20)
                    font.setBold(True)
                    label.setFont(font)
                layout.addWidget(label)
                continue
            box = QGroupBox(c.label)
            body = QVBoxLayout(box)
            layout.addWidget(box)
            collection_fields = collections[c.collection].fields
            by_id = {f.id: f for f in collection_fields}
            fields = [by_id[field_id] for field_id in c.fields] if c.fields else collection_fields
            if c.type == 'form':
                form = RecordForm(fields)
                self.forms[c.id] = form
                body.addWidget(form)
                button = QPushButton('Add record')
                button.clicked.connect(lambda _=False, c=c, form=form: self.create(c, form))
                body.addWidget(button)
            elif c.type == 'table':
                table = QTableWidget(0, len(fields))
                table.setHorizontalHeaderLabels([f.label for f in fields])
                table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
                table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
                table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
                table.setMinimumHeight(180)
                body.addWidget(table)
                self.tables[c.id] = (c, table, fields)
                for action in c.actions:
                    button = QPushButton(action.title() + ' selected record')
                    button.clicked.connect(lambda _=False, c=c, table=table, action=action: self.record_action(c, table, action))
                    body.addWidget(button)
            elif c.type == 'chart':
                from .charts import ChartCanvas
                canvas = ChartCanvas(c)
                self.charts[c.id] = (c, canvas)
                body.addWidget(canvas)
            else:
                label = QLabel()
                self.metrics[c.id] = (c, label)
                body.addWidget(label)
        layout.addStretch()
        self.refresh()

    def show_error(self, error):
        # Input validation messages are safe; do not expose raw database errors.
        message = str(error) if isinstance(error, ValueError) else 'Local storage operation failed. Check the data directory.'
        dialog = QMessageBox(QMessageBox.Icon.Warning, 'GenOS', message,
                             QMessageBox.StandardButton.Ok, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.exec()

    def refresh(self):
        for c, table, fields in self.tables.values():
            rows = self.store.list(c.collection)
            table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, f in enumerate(fields):
                    value = row['payload'].get(f.id)
                    item = QTableWidgetItem('' if value is None else str(value))
                    item.setData(Qt.ItemDataRole.UserRole, row['id'])
                    table.setItem(i, j, item)
            table.resizeColumnsToContents()
        for c, label in self.metrics.values():
            value = self.store.aggregate(c.collection, c.operation, c.fields[0] if c.fields else None)
            label.setText(str(value))
        if self.charts:
            from .aggregation import grouped_values
            for c, canvas in self.charts.values():
                canvas.render(grouped_values(self.store, c))

    def create(self, component, form):
        try:
            self.store.create(component.collection, form.values())
            self.refresh()
            self.records_changed.emit()
        except Exception as exc:
            self.show_error(exc)

    def record_action(self, c, table, action):
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, 'GenOS', 'Select a record first.')
            return
        record_id = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        try:
            if action == 'delete':
                if QMessageBox.question(self, 'Delete record', 'Permanently delete the selected record?') != QMessageBox.StandardButton.Yes:
                    return
                self.store.delete(c.collection, record_id)
            else:
                record = next((r for r in self.store.list(c.collection) if r['id'] == record_id), None)
                if record is None:
                    raise ValueError('Record no longer exists.')
                dialog = QDialog(self)
                dialog.setWindowTitle('Edit record — GenOS')
                layout = QVBoxLayout(dialog)
                form = RecordForm(self.store.collections[c.collection].fields, record['payload'])
                layout.addWidget(form)
                buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
                layout.addWidget(buttons)
                def save():
                    try:
                        self.store.update(c.collection, record_id, form.values())
                        dialog.accept()
                    except Exception as exc:
                        self.show_error(exc)
                buttons.accepted.connect(save)
                buttons.rejected.connect(dialog.reject)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
            self.refresh()
            self.records_changed.emit()
        except Exception as exc:
            self.show_error(exc)
