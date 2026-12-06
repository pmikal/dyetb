import sqlite3
from contextlib import closing

from flask import Flask, g, jsonify, request


def create_app(db_path="todos.db"):
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS todos ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "title TEXT NOT NULL,"
            "done INTEGER NOT NULL DEFAULT 0)"
        )
        conn.commit()

    def get_db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DB_PATH"])
            g.db.row_factory = sqlite3.Row
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def row(r):
        return {"id": r["id"], "title": r["title"], "done": bool(r["done"])}

    def error(msg, code):
        return jsonify(error=msg), code

    def valid_title(v):
        return isinstance(v, str) and v.strip() != ""

    @app.get("/todos")
    def list_todos():
        q = "SELECT * FROM todos"
        args = ()
        done = request.args.get("done")
        if done is not None:
            if done.lower() not in ("true", "false", "1", "0"):
                return error("done must be true or false", 400)
            q += " WHERE done = ?"
            args = (1 if done.lower() in ("true", "1") else 0,)
        rows = get_db().execute(q + " ORDER BY id", args).fetchall()
        return jsonify([row(r) for r in rows])

    @app.post("/todos")
    def create_todo():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not valid_title(data.get("title")):
            return error("title is required and must be a non-empty string", 400)
        db = get_db()
        cur = db.execute("INSERT INTO todos (title) VALUES (?)", (data["title"].strip(),))
        db.commit()
        r = db.execute("SELECT * FROM todos WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(row(r)), 201

    @app.get("/todos/<int:todo_id>")
    def get_todo(todo_id):
        r = get_db().execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        if r is None:
            return error("not found", 404)
        return jsonify(row(r))

    @app.patch("/todos/<int:todo_id>")
    def update_todo(todo_id):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error("JSON object body required", 400)
        db = get_db()
        r = db.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        if r is None:
            return error("not found", 404)
        title, done = r["title"], r["done"]
        if "title" in data:
            if not valid_title(data["title"]):
                return error("title must be a non-empty string", 400)
            title = data["title"].strip()
        if "done" in data:
            if not isinstance(data["done"], bool):
                return error("done must be a boolean", 400)
            done = int(data["done"])
        db.execute("UPDATE todos SET title = ?, done = ? WHERE id = ?", (title, done, todo_id))
        db.commit()
        r = db.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        return jsonify(row(r))

    @app.delete("/todos/<int:todo_id>")
    def delete_todo(todo_id):
        db = get_db()
        cur = db.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
        db.commit()
        if cur.rowcount == 0:
            return error("not found", 404)
        return "", 204

    return app


if __name__ == "__main__":
    create_app().run(debug=False)
