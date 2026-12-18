"""Графический интерфейс LAB1 на PySide6."""
import logging
import os
import sys
from pathlib import Path

import psycopg2
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QDoubleSpinBox,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QHeaderView, QAbstractItemView,
)

from db import ATTACKS, STATUSES, Config, Database, friendly_error
from advanced_db import AdvancedDatabase
from advanced_gui import AlterDialog, QueryDialog, StringDialog


def combo(values):
    box = QComboBox()
    box.addItems(values)
    return box


def date_edit():
    widget = QDateEdit(QDate.currentDate())
    widget.setCalendarPopup(True)
    widget.setDisplayFormat("dd.MM.yyyy")
    return widget


def number_field(maximum, decimals, initial=0):
    field = QDoubleSpinBox()
    field.setRange(0, maximum)
    field.setDecimals(decimals)
    field.setValue(initial)
    return field


def handle_error(parent, exc):
    logging.getLogger("lab1").error("GUI: %s", friendly_error(exc))
    QMessageBox.critical(parent, "Ошибка", friendly_error(exc))


class Form(QDialog):
    def __init__(self, parent, title, db):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumWidth(440)
        self.layout = QVBoxLayout(self)
        self.fields = QFormLayout()
        self.layout.addLayout(self.fields)

    def actions(self, callback):
        row = QHBoxLayout()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        submit = QPushButton("Сохранить")
        submit.setObjectName("primary")
        submit.clicked.connect(callback)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(submit)
        self.layout.addLayout(row)

    def saved(self, record_id):
        QMessageBox.information(self, "Успешно", f"Запись сохранена. ID: {record_id}")
        self.accept()


class ExperimentDialog(Form):
    def __init__(self, parent, db):
        super().__init__(parent, "Добавить эксперимент", db)
        self.name = QLineEdit()
        self.attack = combo(ATTACKS)
        self.dataset = QLineEdit()
        self.features = QLineEdit()
        self.features.setPlaceholderText("packets, bytes, duration")
        self.date = date_edit()
        self.active = QCheckBox("Активен")
        self.active.setChecked(True)
        for label, field in (
            ("Название", self.name), ("Тип атаки", self.attack),
            ("Набор данных", self.dataset), ("Признаки (через запятую)", self.features),
            ("Дата начала", self.date), ("Статус", self.active),
        ):
            self.fields.addRow(label, field)
        self.actions(self.save)

    def save(self):
        try:
            features = [f.strip() for f in self.features.text().split(",") if f.strip()]
            record_id = self.db.add_experiment(
                self.name.text().strip() or None, self.attack.currentText(),
                self.dataset.text().strip() or None, features,
                self.date.date().toPython(), self.active.isChecked())
            self.saved(record_id)
        except (psycopg2.Error, ValueError) as exc:
            handle_error(self, exc)


class RunDialog(Form):
    def __init__(self, parent, db, experiments):
        super().__init__(parent, "Добавить запуск модели", db)
        self.experiment = QComboBox()
        for exp_id, name in experiments:
            self.experiment.addItem(f"{exp_id} — {name}", exp_id)
        self.model = QLineEdit()
        self.model.setPlaceholderText("Random Forest")
        self.number = QSpinBox()
        self.number.setRange(1, 1000000)
        self.status = combo(STATUSES)
        self.status.setCurrentText("COMPLETED")
        self.accuracy = number_field(1, 4, 0.95)
        self.f1 = number_field(1, 4, 0.92)
        self.latency = number_field(1000000000, 3, 12.5)
        self.note = QLineEdit()
        for label, field in (
            ("Эксперимент", self.experiment), ("Модель", self.model),
            ("Номер запуска", self.number), ("Статус", self.status),
            ("Accuracy (0–1)", self.accuracy), ("F1 (0–1)", self.f1),
            ("Задержка, мс", self.latency), ("Заметка (необязательно)", self.note),
        ):
            self.fields.addRow(label, field)
        self.actions(self.save)

    def save(self):
        try:
            record_id = self.db.add_run(
                self.experiment.currentData(), self.model.text().strip() or None,
                self.number.value(), self.status.currentText(), self.accuracy.value(),
                self.f1.value(), self.latency.value(), self.note.text().strip())
            self.saved(record_id)
        except (psycopg2.Error, ValueError) as exc:
            handle_error(self, exc)


class AddDialog(QDialog):
    def __init__(self, parent, db):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Внести данные")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Выберите, какую запись добавить:"))
        for title, action in (
            ("Добавить эксперимент", self.add_experiment),
            ("Добавить запуск модели", self.add_run),
            ("Закрыть", self.accept),
        ):
            button = QPushButton(title)
            button.clicked.connect(action)
            layout.addWidget(button)

    def add_experiment(self):
        ExperimentDialog(self, self.db).exec()

    def add_run(self):
        try:
            experiments = self.db.experiments()
            if not experiments:
                QMessageBox.warning(self, "Нет экспериментов", "Сначала добавьте эксперимент.")
                return
            RunDialog(self, self.db, experiments).exec()
        except psycopg2.Error as exc:
            handle_error(self, exc)


def format_cell(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, list):
        return ", ".join(value)
    return str(value)


class ReportDialog(QDialog):
    HEADERS = ("ID опыта", "Эксперимент", "Атака", "Датасет", "Признаки",
               "Дата начала", "Активен", "ID запуска", "Модель", "№ запуска",
               "Статус", "Accuracy", "F1", "Задержка, мс", "Время запуска", "Заметки")

    def __init__(self, parent, db):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Вывести данные — сводная таблица")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.resize(1150, 620)
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.attack = combo(("Все типы", *ATTACKS))
        self.use_date = QCheckBox("Дата от")
        self.date = date_edit()
        self.date.setEnabled(False)
        self.use_date.toggled.connect(self.date.setEnabled)
        self.use_f1 = QCheckBox("F1 не ниже")
        self.f1 = number_field(1, 4, 0.8)
        self.f1.setEnabled(False)
        self.use_f1.toggled.connect(self.f1.setEnabled)
        apply = QPushButton("Применить")
        apply.setObjectName("primary")
        apply.clicked.connect(self.refresh)
        reset = QPushButton("Сбросить")
        reset.clicked.connect(self.reset)
        for widget in (QLabel("Тип атаки"), self.attack, self.use_date, self.date,
                       self.use_f1, self.f1, apply, reset):
            filters.addWidget(widget)
        layout.addLayout(filters)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table)
        self.summary = QLabel()
        layout.addWidget(self.summary)
        tools_row = QHBoxLayout()
        for text, action in (
            ("Конструктор SELECT", lambda: QueryDialog(self, self.db).exec()),
            ("Мастер JOIN", lambda: QueryDialog(self, self.db, join_mode=True).exec()),
            ("Строковые функции", lambda: StringDialog(self, self.db).exec()),
        ):
            tool = QPushButton(text)
            tool.clicked.connect(action)
            tools_row.addWidget(tool)
        layout.addLayout(tools_row)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        self.refresh()

    def reset(self):
        self.attack.setCurrentIndex(0)
        self.use_date.setChecked(False)
        self.use_f1.setChecked(False)
        self.refresh()

    def refresh(self):
        try:
            rows = self.db.report(
                self.attack.currentText() if self.attack.currentIndex() else None,
                self.date.date().toPython() if self.use_date.isChecked() else None,
                self.f1.value() if self.use_f1.isChecked() else None)
            self.table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    self.table.setItem(i, j, QTableWidgetItem(format_cell(value)))
            self.summary.setText(f"Строк: {len(rows)}")
        except psycopg2.Error as exc:
            self.table.setRowCount(0)
            self.summary.setText("Ошибка загрузки")
            handle_error(self, exc)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LAB2 — мониторинг экспериментов ИИ")
        self.setMinimumSize(640, 500)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(12)
        title = QLabel("Мониторинг экспериментов ИИ")
        title.setObjectName("title")
        layout.addWidget(title)
        layout.addWidget(QLabel("Обнаружение DDoS-атак · PostgreSQL"))
        settings = QFormLayout()
        self.host = QLineEdit(os.getenv("PGHOST", "localhost"))
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(os.getenv("PGPORT", "5432")))
        self.dbname = QLineEdit(os.getenv("PGDATABASE", "postgres"))
        self.user = QLineEdit(os.getenv("PGUSER", "postgres"))
        self.password = QLineEdit(os.getenv("PGPASSWORD", ""))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        for label, widget in (("Хост", self.host), ("Порт", self.port),
                              ("База данных", self.dbname), ("Пользователь", self.user),
                              ("Пароль", self.password)):
            settings.addRow(label, widget)
        layout.addLayout(settings)
        for text, action in (
            ("Создать схему и таблицы", self.create_schema),
            ("Внести данные", self.add_data),
            ("Показать данные", self.report),
            ("Изменить структуру — ALTER TABLE", self.alter_table),
            ("Проверить ссылочную целостность и ограничения", self.integrity),
        ):
            button = QPushButton(text)
            button.clicked.connect(action)
            button.setMinimumHeight(40)
            layout.addWidget(button)
        layout.addStretch()
        self.setCentralWidget(central)
        self.statusBar().showMessage("Укажите параметры подключения к PostgreSQL")

    def db(self):
        return AdvancedDatabase(Config(self.host.text().strip(), self.port.value(),
                               self.dbname.text().strip(), self.user.text().strip(),
                               self.password.text()))

    def create_schema(self):
        try:
            self.db().create_schema()
            self.statusBar().showMessage("Схема mlops готова")
            QMessageBox.information(self, "Успешно", "Схема, типы ENUM и таблицы созданы.")
        except (psycopg2.Error, OSError) as exc:
            handle_error(self, exc)

    def add_data(self):
        AddDialog(self, self.db()).exec()

    def report(self):
        ReportDialog(self, self.db()).exec()

    def alter_table(self):
        AlterDialog(self, self.db()).exec()

    def integrity(self):
        try:
            rows = self.db().check_integrity()
            text = "\n\n".join(f"{'OK' if ok else 'ОШИБКА'} — {name}\n{detail}"
                                for name, ok, detail in rows)
            text += "\n\nДемонстрационные записи отменены (ROLLBACK TO SAVEPOINT)."
            if all(row[1] for row in rows):
                QMessageBox.information(self, "Проверка ограничений", text)
            else:
                QMessageBox.warning(self, "Проверка ограничений", text)
        except psycopg2.Error as exc:
            handle_error(self, exc)


def main():
    log_path = Path(__file__).with_name("app.log")
    logging.basicConfig(filename=log_path, encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s | %(levelname)s | %(message)s")
    logging.getLogger("lab1").info("Запуск приложения")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QMainWindow, QDialog { background: #f4f6fa; }
        QLabel#title { font-size: 24px; font-weight: bold; color: #17243b; }
        QPushButton { background: white; color: #17243b; border: 1px solid #c7d0de;
                      border-radius: 6px; padding: 8px 14px; }
        QPushButton:hover { background: #e8eefb; }
        QPushButton#primary { background: #2154a4; color: white; }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {
            background: white; color: #17243b; border: 1px solid #c7d0de;
            border-radius: 4px; padding: 5px; }
        QTableWidget { background: white; alternate-background-color: #edf2fa;
                       color: #17243b; gridline-color: #dce3ee; }
        QHeaderView::section { color: #17243b; background: #dce6f7; padding: 5px; }
        QLabel, QCheckBox { color: #17243b; }
    """)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

