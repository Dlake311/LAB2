"""Визуальные конструкторы LAB2. SQL вводить вручную не требуется."""
import psycopg2
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QTabWidget, QSplitter,
)

from advanced_db import AGGREGATES, COMPARE, FILTERS, FK_ACTIONS, JOINS, TYPES
from db import friendly_error


def button(text, fn):
    b = QPushButton(text)
    b.clicked.connect(fn)
    return b


def combo(items=()):
    w = QComboBox()
    w.addItems(list(items))
    return w


def fill_combo(widget, items):
    widget.blockSignals(True)
    widget.clear()
    widget.addItems(list(items))
    widget.blockSignals(False)


def selection(items=()):
    w = QListWidget()
    w.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
    w.addItems(list(items))
    return w


def selected(widget):
    return [widget.item(i).text() for i in range(widget.count()) if widget.item(i).isSelected()]


def value_text(value):
    if value is None:
        return "NULL"
    if isinstance(value, list):
        return ", ".join(map(str, value))
    return str(value)


def error(parent, exc):
    QMessageBox.critical(parent, "Ошибка", friendly_error(exc))


def fill_table(table, headers, rows):
    table.setSortingEnabled(False)
    table.clear()
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            item = QTableWidgetItem(value_text(value))
            table.setItem(i, j, item)
    table.resizeColumnsToContents()


def data_table():
    w = QTableWidget()
    w.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    w.setAlternatingRowColors(True)
    w.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    w.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    return w


class Modal(QDialog):
    def __init__(self, parent, title, size):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.resize(*size)


class AlterDialog(Modal):
    ACTIONS = {
        "Добавить столбец": "add_column", "Удалить столбец": "drop_column",
        "Переименовать столбец": "rename_column", "Переименовать таблицу": "rename_table",
        "Изменить тип данных": "change_type", "Задать NOT NULL": "set_not_null",
        "Убрать NOT NULL": "drop_not_null", "Добавить CHECK": "add_check",
        "Добавить UNIQUE": "add_unique", "Добавить FOREIGN KEY": "add_fk",
        "Удалить CHECK / UNIQUE / FOREIGN KEY": "drop_constraint",
    }

    def __init__(self, parent, db):
        super().__init__(parent, "Изменение структуры — ALTER TABLE", (670, 560))
        self.db = db
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Выберите таблицу, операцию и необходимые параметры."))
        self.form = QFormLayout()
        layout.addLayout(self.form)
        self.table_name = combo()
        self.action = combo(self.ACTIONS)
        self.column = combo()
        self.new_name = QLineEdit()
        self.dtype = combo(TYPES)
        self.constraint = QLineEdit()
        self.existing = combo()
        self.operator = combo(COMPARE)
        self.value = QLineEdit()
        self.ref_table = combo()
        self.ref_column = combo()
        self.on_delete = combo(FK_ACTIONS)
        self.on_update = combo(FK_ACTIONS)
        for label, widget in (
            ("Таблица", self.table_name), ("Операция", self.action),
            ("Столбец", self.column), ("Новое имя", self.new_name),
            ("Тип данных", self.dtype), ("Имя ограничения", self.constraint),
            ("Существующее ограничение", self.existing), ("Оператор CHECK", self.operator),
            ("Значение CHECK", self.value), ("Целевая таблица FK", self.ref_table),
            ("Целевой столбец FK", self.ref_column), ("ON DELETE", self.on_delete),
            ("ON UPDATE", self.on_update),
        ):
            self.form.addRow(label, widget)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Выполненный SQL будет показан здесь")
        self.preview.setMaximumHeight(100)
        layout.addWidget(self.preview)
        layout.addStretch()
        self.apply = button("Выполнить ALTER TABLE", self.apply_change)
        row = QHBoxLayout()
        row.addWidget(button("Обновить структуру", self.reload))
        row.addWidget(self.apply)
        row.addWidget(button("Закрыть", self.accept))
        layout.addLayout(row)
        self.table_name.currentTextChanged.connect(self.load_columns)
        self.ref_table.currentTextChanged.connect(self.load_reference)
        self.action.currentTextChanged.connect(self.update_fields)
        self.reload()

    def reload(self):
        try:
            names = self.db.tables()
            old = self.table_name.currentText()
            fill_combo(self.table_name, names)
            fill_combo(self.ref_table, names)
            if old in names:
                self.table_name.setCurrentText(old)
            self.apply.setEnabled(bool(names))
            self.load_columns()
            self.load_reference()
            self.update_fields()
            if not names:
                self.preview.setPlainText("Нет таблиц. Создайте схему из главного окна.")
        except psycopg2.Error as exc:
            error(self, exc)

    def load_columns(self):
        try:
            name = self.table_name.currentText()
            fill_combo(self.column, [c for c, _ in self.db.columns(name)] if name else [])
            fill_combo(self.existing, [c for c, _ in self.db.constraints(name)] if name else [])
        except psycopg2.Error as exc:
            error(self, exc)

    def load_reference(self):
        try:
            name = self.ref_table.currentText()
            fill_combo(self.ref_column, [c for c, _ in self.db.columns(name)] if name else [])
        except psycopg2.Error as exc:
            error(self, exc)

    def update_fields(self):
        action = self.ACTIONS[self.action.currentText()]
        groups = {
            self.column: action not in ("add_column", "rename_table", "drop_constraint"),
            self.new_name: action in ("add_column", "rename_table", "rename_column"),
            self.dtype: action in ("add_column", "change_type"),
            self.constraint: action in ("add_check", "add_unique", "add_fk"),
            self.existing: action == "drop_constraint",
            self.operator: action == "add_check",
            self.value: action == "add_check",
            self.ref_table: action == "add_fk", self.ref_column: action == "add_fk",
            self.on_delete: action == "add_fk", self.on_update: action == "add_fk",
        }
        for widget, visible in groups.items():
            widget.setVisible(visible)
            self.form.labelForField(widget).setVisible(visible)

    def apply_change(self):
        action = self.ACTIONS[self.action.currentText()]
        if action in ("drop_column", "rename_table", "rename_column", "change_type"):
            result = QMessageBox.question(self, "Подтверждение",
                "Операция изменит существующую структуру. При удалении столбца его данные "
                "будут потеряны. Формы LAB1 используют исходные имена. Продолжить?")
            if result != QMessageBox.StandardButton.Yes:
                return
        try:
            statement = self.db.alter(
                self.table_name.currentText(), action, column=self.column.currentText(),
                new_name=self.new_name.text().strip(), data_type=self.dtype.currentText(),
                constraint=self.existing.currentText() if action == "drop_constraint"
                else self.constraint.text().strip(), operator=self.operator.currentText(),
                value=self.value.text(), ref_table=self.ref_table.currentText(),
                ref_column=self.ref_column.currentText(), on_delete=self.on_delete.currentText(),
                on_update=self.on_update.currentText())
            self.preview.setPlainText(statement)
            self.reload()
            QMessageBox.information(self, "Успешно", "Структура изменена. COMMIT выполнен.")
        except (psycopg2.Error, ValueError) as exc:
            error(self, exc)


class StringDialog(Modal):
    def __init__(self, parent, db):
        super().__init__(parent, "Строковые функции PostgreSQL", (730, 640))
        self.db = db
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.text = QLineEdit("  Experiments AI  ")
        self.other = QLineEdit(" | DDoS")
        self.start = QSpinBox()
        self.start.setRange(1, 1000)
        self.start.setValue(3)
        self.length = QSpinBox()
        self.length.setRange(0, 1000)
        self.length.setValue(11)
        self.width = QSpinBox()
        self.width.setRange(0, 1000)
        self.width.setValue(24)
        self.pad = QLineEdit("*")
        for label, widget in (
            ("Исходная строка", self.text), ("Вторая строка", self.other),
            ("SUBSTRING: позиция", self.start), ("SUBSTRING: длина", self.length),
            ("LPAD / RPAD: длина", self.width), ("Заполнение", self.pad),
        ):
            form.addRow(label, widget)
        layout.addLayout(form)
        layout.addWidget(button("Выполнить строковые функции", self.run))
        self.table = data_table()
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["Функция", "Результат (кавычки показывают пробелы)"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        layout.addWidget(button("Закрыть", self.accept))

    def run(self):
        try:
            names, values = self.db.string_functions(
                self.text.text(), self.other.text(), self.start.value(), self.length.value(),
                self.width.value(), self.pad.text())
            labels = ("Исходная строка", "UPPER", "LOWER", "SUBSTRING", "TRIM",
                      "LPAD", "RPAD", "CONCAT", "||")
            fill_table(self.table, ["Выражение", "Результат"],
                       [(label, '"' + str(value) + '"') for label, value in zip(labels, values)])
        except (psycopg2.Error, ValueError) as exc:
            error(self, exc)


class QueryDialog(Modal):
    """SELECT и мастер JOIN используют одни и те же визуальные условия."""
    def __init__(self, parent, db, join_mode=False):
        super().__init__(parent, "Мастер JOIN" if join_mode else "Конструктор SELECT", (1180, 850))
        self.db = db
        self.join_mode = join_mode
        self.agg_rows, self.filter_rows, self.having_rows = [], [], []
        layout = QVBoxLayout(self)
        sources = QHBoxLayout()
        self.source = combo()
        self.right = combo()
        self.join_type = combo(JOINS)
        self.left_key = combo()
        self.right_key = combo()
        sources.addWidget(QLabel("Таблица a"))
        sources.addWidget(self.source)
        if join_mode:
            for label, widget in (
                ("Тип JOIN", self.join_type), ("Таблица b", self.right),
                ("Поле a", self.left_key), ("Поле b", self.right_key),
            ):
                sources.addWidget(QLabel(label))
                sources.addWidget(widget)
        sources.addStretch()
        sources.addWidget(button("Обновить схему", self.reload))
        layout.addLayout(sources)

        splitter = QSplitter(Qt.Orientation.Vertical)
        tabs = QTabWidget()
        splitter.addWidget(tabs)
        layout.addWidget(splitter, 1)

        # SELECT: обычные столбцы и любое число агрегатных выражений.
        select_page = QWidget()
        select_layout = QHBoxLayout(select_page)
        col_group = QGroupBox("Столбцы SELECT")
        col_layout = QVBoxLayout(col_group)
        self.columns = selection()
        self.columns.itemSelectionChanged.connect(self.refresh_order)
        col_layout.addWidget(self.columns)
        controls = QHBoxLayout()
        controls.addWidget(button("Все", self.select_all))
        controls.addWidget(button("Снять выбор", self.columns.clearSelection))
        col_layout.addLayout(controls)
        select_layout.addWidget(col_group, 1)
        agg_group = QGroupBox("Агрегатные функции")
        agg_layout = QVBoxLayout(agg_group)
        self.agg_fn = combo(AGGREGATES)
        self.agg_col = combo()
        agg_form = QFormLayout()
        agg_form.addRow("Функция", self.agg_fn)
        agg_form.addRow("Поле", self.agg_col)
        agg_layout.addLayout(agg_form)
        self.aggs = QListWidget()
        agg_layout.addWidget(button("Добавить агрегат", self.add_aggregate))
        agg_layout.addWidget(self.aggs)
        agg_layout.addWidget(button("Удалить выбранный", self.remove_aggregate))
        select_layout.addWidget(agg_group, 1)
        tabs.addTab(select_page, "SELECT")

        # WHERE: тип поиска выбирается из выпадающего списка, значения привязываются.
        where_page = QWidget()
        where_layout = QVBoxLayout(where_page)
        where_layout.addWidget(QLabel("Все добавленные условия объединяются через AND. LIKE: % — любое число символов, _ — один символ."))
        where_form = QFormLayout()
        self.filter_col = combo()
        self.filter_op = combo(FILTERS)
        self.filter_value = QLineEdit()
        where_form.addRow("Поле", self.filter_col)
        where_form.addRow("Оператор / текстовый поиск", self.filter_op)
        where_form.addRow("Значение / шаблон", self.filter_value)
        where_layout.addLayout(where_form)
        where_layout.addWidget(button("Добавить WHERE", self.add_filter))
        self.filters = QListWidget()
        where_layout.addWidget(self.filters)
        where_layout.addWidget(button("Удалить выбранное условие", self.remove_filter))
        tabs.addTab(where_page, "WHERE / поиск")

        # GROUP BY и HAVING
        group_page = QWidget()
        group_layout = QHBoxLayout(group_page)
        group_box = QGroupBox("GROUP BY")
        group_box_layout = QVBoxLayout(group_box)
        group_box_layout.addWidget(QLabel("Выберите поля группировки."))
        self.groups = selection()
        group_box_layout.addWidget(self.groups)
        group_layout.addWidget(group_box, 1)
        having_box = QGroupBox("HAVING")
        having_layout = QVBoxLayout(having_box)
        having_form = QFormLayout()
        self.having_agg = combo()
        self.having_op = combo(COMPARE)
        self.having_value = QLineEdit()
        having_form.addRow("Агрегат SELECT", self.having_agg)
        having_form.addRow("Оператор", self.having_op)
        having_form.addRow("Значение", self.having_value)
        having_layout.addLayout(having_form)
        having_layout.addWidget(button("Добавить HAVING", self.add_having))
        self.havings = QListWidget()
        having_layout.addWidget(self.havings)
        having_layout.addWidget(button("Удалить выбранное условие", self.remove_having))
        group_layout.addWidget(having_box, 1)
        tabs.addTab(group_page, "GROUP BY / HAVING")

        result = QWidget()
        result_layout = QVBoxLayout(result)
        order_row = QHBoxLayout()
        self.order_col = combo(("Без сортировки",))
        self.order_dir = combo(("ASC", "DESC"))
        order_row.addWidget(QLabel("ORDER BY"))
        order_row.addWidget(self.order_col, 1)
        order_row.addWidget(self.order_dir)
        order_row.addWidget(button("Выполнить запрос", self.run))
        order_row.addWidget(button("Закрыть", self.accept))
        result_layout.addLayout(order_row)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(90)
        self.preview.setPlaceholderText("SQL-запрос с параметрами")
        result_layout.addWidget(self.preview)
        self.table = data_table()
        result_layout.addWidget(self.table, 1)
        self.summary = QLabel("Строк: —")
        result_layout.addWidget(self.summary)
        splitter.addWidget(result)
        splitter.setSizes([350, 460])
        self.source.currentTextChanged.connect(self.load_fields)
        self.right.currentTextChanged.connect(self.load_fields)
        self.reload()

    def select_all(self):
        for i in range(self.columns.count()):
            self.columns.item(i).setSelected(True)

    def reload(self):
        try:
            names = self.db.tables()
            old_left, old_right = self.source.currentText(), self.right.currentText()
            fill_combo(self.source, names)
            fill_combo(self.right, names)
            if old_left in names:
                self.source.setCurrentText(old_left)
            if old_right in names:
                self.right.setCurrentText(old_right)
            elif len(names) > 1:
                self.right.setCurrentIndex(1)
            self.load_fields()
            if not names:
                self.summary.setText("Нет таблиц: сначала создайте схему.")
        except psycopg2.Error as exc:
            error(self, exc)

    def load_fields(self):
        try:
            name, other = self.source.currentText(), self.right.currentText()
            left = [col for col, _ in self.db.columns(name)] if name else []
            right = [col for col, _ in self.db.columns(other)] if self.join_mode and other else []
            fill_combo(self.left_key, left)
            fill_combo(self.right_key, right)
            if "id" in left and "experiment_id" in right:
                self.left_key.setCurrentText("id")
                self.right_key.setCurrentText("experiment_id")
            keys = [f"a.{c}" for c in left] + [f"b.{c}" for c in right]
            self.columns.clear()
            self.columns.addItems(keys)
            self.groups.clear()
            self.groups.addItems(keys)
            fill_combo(self.filter_col, keys)
            fill_combo(self.agg_col, ("*", *keys))
            self.agg_rows.clear()
            self.aggs.clear()
            self.filter_rows.clear()
            self.filters.clear()
            self.having_rows.clear()
            self.havings.clear()
            self.refresh_aggregate_controls()
            self.select_all()
            self.refresh_order()
        except psycopg2.Error as exc:
            error(self, exc)

    def refresh_order(self):
        # Может вызываться при инициализации списка до создания order_col.
        if not hasattr(self, "order_col"):
            return
        items = ["Без сортировки", *selected(self.columns),
                 *(f"agg_{i+1}: {fn}({key})" for i, (fn, key) in enumerate(self.agg_rows))]
        old = self.order_col.currentText()
        fill_combo(self.order_col, items)
        if old in items:
            self.order_col.setCurrentText(old)

    def refresh_aggregate_controls(self):
        fill_combo(self.having_agg, [
            f"agg_{i+1}: {fn}({key})" for i, (fn, key) in enumerate(self.agg_rows)])
        self.refresh_order()

    def add_aggregate(self):
        fn, key = self.agg_fn.currentText(), self.agg_col.currentText()
        if not key or (key == "*" and fn != "COUNT"):
            error(self, ValueError("Выберите поле; только COUNT поддерживает *."))
            return
        self.agg_rows.append((fn, key))
        self.aggs.addItem(f"agg_{len(self.agg_rows)}: {fn}({key})")
        self.refresh_aggregate_controls()

    def remove_aggregate(self):
        i = self.aggs.currentRow()
        if i < 0:
            return
        self.agg_rows.pop(i)
        self.aggs.clear()
        self.aggs.addItems([f"agg_{j+1}: {fn}({key})"
                            for j, (fn, key) in enumerate(self.agg_rows)])
        self.having_rows.clear()
        self.havings.clear()
        self.refresh_aggregate_controls()

    def add_filter(self):
        key, op, value = self.filter_col.currentText(), self.filter_op.currentText(), self.filter_value.text()
        if not key:
            return
        self.filter_rows.append((key, op, value))
        self.filters.addItem(f"{key} {op}" + ("" if op.startswith("IS ") else f" {value!r}"))

    def remove_filter(self):
        i = self.filters.currentRow()
        if i >= 0:
            self.filters.takeItem(i)
            self.filter_rows.pop(i)

    def add_having(self):
        i = self.having_agg.currentIndex()
        if i < 0:
            error(self, ValueError("Сначала добавьте агрегат на вкладке SELECT."))
            return
        op, value = self.having_op.currentText(), self.having_value.text()
        self.having_rows.append((i, op, value))
        self.havings.addItem(f"{self.having_agg.currentText()} {op} {value!r}")

    def remove_having(self):
        i = self.havings.currentRow()
        if i >= 0:
            self.havings.takeItem(i)
            self.having_rows.pop(i)

    def run(self):
        try:
            join = None
            if self.join_mode:
                if not self.left_key.currentText() or not self.right_key.currentText():
                    raise ValueError("Выберите поля, по которым соединяются таблицы.")
                join = (self.right.currentText(), self.join_type.currentText(),
                        self.left_key.currentText(), self.right_key.currentText())
            order = (self.order_col.currentIndex(), self.order_dir.currentText()) \
                if self.order_col.currentIndex() else None
            headers, rows, statement = self.db.run_select(
                source=self.source.currentText(), columns=selected(self.columns),
                aggregates=self.agg_rows, groups=selected(self.groups),
                filters=self.filter_rows, having=self.having_rows, order=order, join=join)
            self.preview.setPlainText(statement)
            fill_table(self.table, headers, rows)
            self.summary.setText(f"Строк: {len(rows)}")
        except (psycopg2.Error, ValueError) as exc:
            error(self, exc)
