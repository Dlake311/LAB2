"""Слой PostgreSQL: параметризованные запросы, транзакции и диагностика."""
from contextlib import contextmanager, closing
from dataclasses import dataclass
from pathlib import Path
import logging
from uuid import uuid4

import psycopg2

LOG = logging.getLogger("lab1")
ATTACKS = ("SYN_FLOOD", "UDP_FLOOD", "HTTP_FLOOD", "MIXED")
STATUSES = ("PLANNED", "COMPLETED", "FAILED")

ERRORS = {
    "23505": "Нарушение UNIQUE: такая запись уже существует.",
    "23502": "Нарушение NOT NULL: обязательное поле не заполнено.",
    "23514": "Нарушение CHECK: значение не удовлетворяет ограничению.",
    "23503": "Нарушение FOREIGN KEY: связанная запись отсутствует или используется.",
    "22P02": "Несоответствие типов данных или недопустимое значение ENUM.",
    "22003": "Число выходит за допустимый диапазон.",
    "22001": "Текст слишком длинный.",
    "42P01": "Таблицы не найдены. Сначала создайте схему и таблицы.",
    "3F000": "Схема не найдена. Сначала создайте схему и таблицы.",
    "42501": "Недостаточно прав на выполнение операции.",
    "28P01": "Неверное имя пользователя или пароль.",
    "3D000": "База данных не существует.",
    "42703": "Столбец отсутствует. Проверьте текущую структуру таблицы.",
    "42701": "Столбец с таким именем уже существует.",
    "42P07": "Таблица или связанный объект с таким именем уже существует.",
    "42710": "Ограничение или другой объект с таким именем уже существует.",
    "42804": "Типы данных несовместимы.",
    "42883": "Оператор или функция не поддерживает выбранный тип данных.",
    "42803": "Ошибка группировки: проверьте SELECT, GROUP BY и HAVING.",
    "2201B": "Некорректное POSIX-регулярное выражение.",
    "2BP01": "Нельзя удалить объект: от него зависят другие объекты.",
    "42830": "Внешний ключ должен ссылаться на первичный или уникальный ключ.",
    "42704": "Указанный объект или ограничение не существует.",
}


def friendly_error(exc):
    code = getattr(exc, "pgcode", None)
    if code in ERRORS:
        return ERRORS[code]
    if isinstance(exc, psycopg2.OperationalError):
        return "Не удалось подключиться к PostgreSQL. Проверьте сервер, порт, БД и учётные данные."
    if isinstance(exc, psycopg2.Error):
        return f"Ошибка PostgreSQL (SQLSTATE {code or 'неизвестен'}). Подробности в журнале."
    return str(exc)


@dataclass(frozen=True)
class Config:
    host: str = "localhost"
    port: int = 5432
    dbname: str = "postgres"
    user: str = "postgres"
    password: str = ""


class Database:
    def __init__(self, config: Config):
        self.config = config

    @contextmanager
    def transaction(self):
        c = self.config
        LOG.info("Подключение: host=%s port=%s db=%s user=%s", c.host, c.port, c.dbname, c.user)
        try:
            conn = psycopg2.connect(host=c.host, port=c.port, dbname=c.dbname,
                                    user=c.user, password=c.password, connect_timeout=5)
        except psycopg2.Error as exc:
            LOG.error("Ошибка подключения: %s (%s)", friendly_error(exc), exc.pgcode)
            raise
        with closing(conn):
            try:
                with conn.cursor() as cur:
                    yield cur
                conn.commit()
                LOG.info("COMMIT")
            except Exception:
                conn.rollback()
                LOG.exception("ROLLBACK: операция не выполнена")
                raise

    def execute(self, cur, sql, params=None):
        LOG.info("SQL: %s", " ".join(sql.split()))
        cur.execute(sql, params)

    def create_schema(self):
        ddl = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        with self.transaction() as cur:
            self.execute(cur, ddl)

    def add_experiment(self, name, attack, dataset, features, start_date, active):
        with self.transaction() as cur:
            self.execute(cur, """INSERT INTO mlops.experiments
                (name, attack, dataset, features, start_date, active)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (name, attack, dataset, features, start_date, active))
            return cur.fetchone()[0]

    def add_run(self, experiment_id, model, number, status, accuracy, f1, latency, note=""):
        with self.transaction() as cur:
            self.execute(cur, """INSERT INTO mlops.runs
                (experiment_id, model_name, run_number, status, accuracy, f1_score, latency_ms)
                VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (experiment_id, model, number, status, accuracy, f1, latency))
            run_id = cur.fetchone()[0]
            if note:
                self.execute(cur, "INSERT INTO mlops.run_notes (run_id, note) VALUES (%s,%s)",
                             (run_id, note))
            return run_id

    def experiments(self):
        with self.transaction() as cur:
            self.execute(cur, "SELECT id, name FROM mlops.experiments ORDER BY id")
            return cur.fetchall()

    def report(self, attack=None, date_from=None, min_f1=None):
        query = """SELECT e.id, e.name, e.attack::text, e.dataset, e.features,
            e.start_date, e.active, r.id, r.model_name, r.run_number, r.status::text,
            r.accuracy, r.f1_score, r.latency_ms, r.recorded_at,
            (SELECT string_agg(n.note, '; ' ORDER BY n.id)
             FROM mlops.run_notes n WHERE n.run_id = r.id)
            FROM mlops.experiments e LEFT JOIN mlops.runs r ON r.experiment_id = e.id
            WHERE TRUE"""
        params = []
        if attack is not None:
            query += " AND e.attack = %s"
            params.append(attack)
        if date_from is not None:
            query += " AND e.start_date >= %s"
            params.append(date_from)
        if min_f1 is not None:
            query += " AND r.f1_score >= %s"
            params.append(min_f1)
        query += " ORDER BY e.id, r.run_number"
        with self.transaction() as cur:
            self.execute(cur, query, tuple(params))
            return cur.fetchall()

    def check_integrity(self):
        """Реальные отрицательные DML-тесты. Все временные записи удаляются откатом."""
        results = []
        with self.transaction() as cur:
            self.execute(cur, "SAVEPOINT demo")
            try:
                name = "integrity-" + uuid4().hex
                insert_exp = """INSERT INTO mlops.experiments
                    (name, attack, dataset, features) VALUES (%s,%s,%s,%s) RETURNING id"""
                self.execute(cur, insert_exp, (name, "SYN_FLOOD", "demo", ["packets"]))
                exp_id = cur.fetchone()[0]
                insert_run = """INSERT INTO mlops.runs
                    (experiment_id,model_name,run_number,status,accuracy,f1_score,latency_ms)
                    VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id"""
                valid = (exp_id, "Demo model", 1, "COMPLETED", 0.9, 0.8, 1)
                self.execute(cur, insert_run, valid)
                run_id = cur.fetchone()[0]
                def expect(label, code, sql, params):
                    self.execute(cur, "SAVEPOINT negative_test")
                    try:
                        self.execute(cur, sql, params)
                    except psycopg2.Error as exc:
                        LOG.error("Ожидаемая проверка %s: SQLSTATE %s", label, exc.pgcode)
                        results.append((label, exc.pgcode == code,
                                        f"SQLSTATE {exc.pgcode}: {friendly_error(exc)}"))
                    else:
                        results.append((label, False, "БД приняла недопустимую операцию"))
                    finally:
                        self.execute(cur, "ROLLBACK TO SAVEPOINT negative_test")
                        self.execute(cur, "RELEASE SAVEPOINT negative_test")
                expect("UNIQUE", "23505", insert_exp, (name, "SYN_FLOOD", "demo", ["a"]))
                expect("NOT NULL", "23502", insert_exp, (None, "SYN_FLOOD", "demo", ["a"]))
                expect("CHECK", "23514", insert_run,
                       (exp_id, "Demo model", 2, "COMPLETED", 1.5, 0.8, 1))
                expect("ENUM / тип", "22P02", insert_exp, (name+"x", "bad", "demo", ["a"]))
                self.execute(cur, "SELECT COALESCE(max(id), 0) + 1 FROM mlops.experiments")
                absent_id = cur.fetchone()[0]
                expect("FOREIGN KEY", "23503", insert_run,
                       (absent_id, *valid[1:]))
                expect("ON DELETE RESTRICT", "23503",
                       "DELETE FROM mlops.experiments WHERE id = %s", (exp_id,))
                self.execute(cur, "UPDATE mlops.experiments SET id = %s WHERE id = %s",
                             (absent_id, exp_id))
                self.execute(cur, "SELECT experiment_id FROM mlops.runs WHERE id = %s", (run_id,))
                results.append(("ON UPDATE CASCADE", cur.fetchone()[0] == absent_id,
                                "Внешний ключ запуска обновлён автоматически"))
                self.execute(cur, "INSERT INTO mlops.run_notes (run_id,note) VALUES (%s,%s)",
                             (run_id, "demo"))
                self.execute(cur, "DELETE FROM mlops.runs WHERE id = %s", (run_id,))
                self.execute(cur, "SELECT count(*) FROM mlops.run_notes WHERE run_id = %s", (run_id,))
                results.append(("ON DELETE CASCADE", cur.fetchone()[0] == 0,
                                "Зависимая заметка удалена автоматически"))
            finally:
                self.execute(cur, "ROLLBACK TO SAVEPOINT demo")
                self.execute(cur, "RELEASE SAVEPOINT demo")
        return results

