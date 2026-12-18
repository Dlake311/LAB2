"""Безопасное построение SELECT, JOIN, ALTER TABLE и строковых выражений."""
from psycopg2 import sql
from db import Database, LOG

SCHEMA = "mlops"
TYPES = {
    "TEXT": "text", "VARCHAR(120)": "varchar(120)", "INTEGER": "integer",
    "BIGINT": "bigint", "NUMERIC(12,4)": "numeric(12,4)", "DOUBLE PRECISION": "double precision",
    "BOOLEAN": "boolean", "DATE": "date", "TIMESTAMPTZ": "timestamptz",
    "TEXT[]": "text[]", "ATTACK ENUM": "mlops.attack_type", "STATUS ENUM": "mlops.run_status",
}
COMPARE = ("=", "<>", ">", ">=", "<", "<=")
SEARCH = ("LIKE", "ILIKE", "~", "~*", "!~", "!~*")
FILTERS = (*COMPARE, *SEARCH, "IS NULL", "IS NOT NULL")
AGGREGATES = ("COUNT", "AVG", "SUM", "MIN", "MAX")
JOINS = ("INNER", "LEFT", "RIGHT", "FULL")
FK_ACTIONS = ("NO ACTION", "RESTRICT", "CASCADE", "SET NULL", "SET DEFAULT")


def allowed(value, options):
    if value not in options:
        raise ValueError(f"Недопустимый параметр: {value}")
    return sql.SQL(value)


def table(name):
    if not name or not name.strip():
        raise ValueError("Укажите имя таблицы.")
    return sql.Identifier(SCHEMA, name)


def ident(name):
    if not name or not name.strip() or len(name.encode("utf-8")) > 63:
        raise ValueError("Имя должно содержать от 1 до 63 байт.")
    return sql.Identifier(name)


def field(key):
    parts = key.split(".", 1)
    if len(parts) != 2 or parts[0] not in ("a", "b"):
        raise ValueError("Не выбрано поле.")
    return sql.Identifier(*parts)


def aggregate(function, key):
    fn = allowed(function, AGGREGATES)
    if key == "*":
        if function != "COUNT":
            raise ValueError("Только COUNT поддерживает звёздочку.")
        return sql.SQL("COUNT(*)")
    return sql.SQL("{}({})").format(fn, field(key))


def select_query(source, columns, aggregates=(), groups=(), filters=(), having=(),
                 order=None, join=None):
    """Структурированные параметры, операторы из белых списков, значения отдельно."""
    columns, groups, aggregates = list(columns), list(groups), list(aggregates)
    if not columns and not aggregates:
        raise ValueError("Выберите хотя бы один столбец или агрегат.")
    if (groups or aggregates) and not set(columns).issubset(groups):
        raise ValueError("При группировке все обычные столбцы SELECT должны входить в GROUP BY.")
    if having and not aggregates:
        raise ValueError("Для HAVING добавьте агрегат.")
    outputs = [sql.SQL("{} AS {}").format(field(key), ident(key.replace(".", "_", 1)))
               for key in columns]
    outputs += [sql.SQL("{} AS {}").format(aggregate(fn, key), ident(f"agg_{i+1}"))
                for i, (fn, key) in enumerate(aggregates)]
    query = sql.SQL("SELECT {} FROM {} AS a").format(sql.SQL(", ").join(outputs), table(source))
    if join is not None:
        right, kind, left_key, right_key = join
        query += sql.SQL(" {} JOIN {} AS b ON {} = {}").format(
            allowed(kind, JOINS), table(right), sql.Identifier("a", left_key),
            sql.Identifier("b", right_key))
    params = []
    predicates = []
    for key, operator, value in filters:
        col, op = field(key), allowed(operator, FILTERS)
        if operator in SEARCH:
            predicates.append(sql.SQL("{}::text {} %s").format(col, op))
            params.append(value)
        elif operator in ("IS NULL", "IS NOT NULL"):
            predicates.append(sql.SQL("{} {}").format(col, op))
        else:
            predicates.append(sql.SQL("{} {} %s").format(col, op))
            params.append(value)
    if predicates:
        query += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(predicates)
    if groups:
        query += sql.SQL(" GROUP BY ") + sql.SQL(", ").join(field(key) for key in groups)
    if having:
        expressions = []
        for index, operator, value in having:
            if not 0 <= index < len(aggregates):
                raise ValueError("Выберите существующий агрегат для HAVING.")
            expressions.append(sql.SQL("{} {} %s").format(
                aggregate(*aggregates[index]), allowed(operator, COMPARE)))
            params.append(value)
        query += sql.SQL(" HAVING ") + sql.SQL(" AND ").join(expressions)
    if order:
        position, direction = order
        if not isinstance(position, int) or not 1 <= position <= len(outputs):
            raise ValueError("Столбец сортировки отсутствует в SELECT.")
        query += sql.SQL(" ORDER BY {} {}").format(sql.Literal(position),
                                                  allowed(direction, ("ASC", "DESC")))
    return query, tuple(params)


def alter_query(name, action, *, column="", new_name="", data_type="", constraint="",
                operator="", value="", ref_table="", ref_column="",
                on_delete="NO ACTION", on_update="NO ACTION"):
    base = sql.SQL("ALTER TABLE {} ").format(table(name))
    params = ()
    if action == "add_column":
        allowed(data_type, TYPES)
        suffix = sql.SQL("ADD COLUMN {} {}").format(ident(new_name), sql.SQL(TYPES[data_type]))
    elif action == "drop_column":
        suffix = sql.SQL("DROP COLUMN {}").format(ident(column))
    elif action == "rename_column":
        suffix = sql.SQL("RENAME COLUMN {} TO {}").format(ident(column), ident(new_name))
    elif action == "rename_table":
        suffix = sql.SQL("RENAME TO {}").format(ident(new_name))
    elif action == "change_type":
        allowed(data_type, TYPES)
        dtype = sql.SQL(TYPES[data_type])
        suffix = sql.SQL("ALTER COLUMN {} TYPE {} USING {}::{}").format(
            ident(column), dtype, ident(column), dtype)
    elif action in ("set_not_null", "drop_not_null"):
        clause = sql.SQL("SET NOT NULL" if action == "set_not_null" else "DROP NOT NULL")
        suffix = sql.SQL("ALTER COLUMN {} {}").format(ident(column), clause)
    elif action == "add_check":
        suffix = sql.SQL("ADD CONSTRAINT {} CHECK ({} {} %s)").format(
            ident(constraint), ident(column), allowed(operator, COMPARE))
        params = (value,)
    elif action == "add_unique":
        suffix = sql.SQL("ADD CONSTRAINT {} UNIQUE ({})").format(ident(constraint), ident(column))
    elif action == "add_fk":
        suffix = sql.SQL("ADD CONSTRAINT {} FOREIGN KEY ({}) REFERENCES {} ({}) ON DELETE {} ON UPDATE {}").format(
            ident(constraint), ident(column), table(ref_table), ident(ref_column),
            allowed(on_delete, FK_ACTIONS), allowed(on_update, FK_ACTIONS))
    elif action == "drop_constraint":
        suffix = sql.SQL("DROP CONSTRAINT {}").format(ident(constraint))
    else:
        raise ValueError("Не выбрана операция ALTER TABLE.")
    return base + suffix, params


class AdvancedDatabase(Database):
    def tables(self):
        with self.transaction() as cur:
            self.execute(cur, """SELECT table_name FROM information_schema.tables
                WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name""", (SCHEMA,))
            return [r[0] for r in cur.fetchall()]

    def columns(self, name):
        with self.transaction() as cur:
            self.execute(cur, """SELECT column_name, data_type FROM information_schema.columns
                WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position""", (SCHEMA, name))
            return cur.fetchall()

    def constraints(self, name):
        with self.transaction() as cur:
            self.execute(cur, """SELECT k.conname, CASE k.contype
                WHEN 'c' THEN 'CHECK' WHEN 'u' THEN 'UNIQUE' WHEN 'f' THEN 'FOREIGN KEY' END
                FROM pg_catalog.pg_constraint k
                JOIN pg_catalog.pg_class t ON t.oid = k.conrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
                WHERE n.nspname = %s AND t.relname = %s AND k.contype IN ('c','u','f')
                ORDER BY k.conname""", (SCHEMA, name))
            return cur.fetchall()

    def run_select(self, **kwargs):
        query, params = select_query(**kwargs)
        with self.transaction() as cur:
            statement = query.as_string(cur)
            preview = cur.mogrify(statement, params).decode("utf-8", errors="replace")
            self.execute(cur, statement, params)
            return [c.name for c in cur.description], cur.fetchall(), preview

    def alter(self, name, action, **kwargs):
        query, params = alter_query(name, action, **kwargs)
        with self.transaction() as cur:
            statement = query.as_string(cur)
            preview = cur.mogrify(statement, params).decode("utf-8", errors="replace")
            self.execute(cur, statement, params)
            return preview

    def string_functions(self, text, other, start, length, width, pad):
        if not pad:
            raise ValueError("Символ заполнения не может быть пустым.")
        with self.transaction() as cur:
            self.execute(cur, """SELECT %s::text AS original, UPPER(%s) AS upper,
                LOWER(%s) AS lower, SUBSTRING(%s::text FROM %s FOR %s) AS substring,
                TRIM(%s) AS trim, LPAD(%s, %s, %s) AS lpad, RPAD(%s, %s, %s) AS rpad,
                CONCAT(%s, %s) AS concat, %s::text || %s::text AS pipe_concat""",
                (text, text, text, text, start, length, text, text, width, pad,
                 text, width, pad, text, other, text, other))
            return [c.name for c in cur.description], cur.fetchone()
