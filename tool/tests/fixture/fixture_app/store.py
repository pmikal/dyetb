"""Storage helpers: sqlite (in-process) and socket databases."""
import sqlite3


class Store:
    def __init__(self, database):
        self.db = sqlite3.connect(database)
        self.db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")

    def put(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (k, v))
        self.db.commit()

    def get(self, k):
        row = self.db.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone()
        return row[0] if row else None

    def close(self):
        self.db.close()


def redis_ping(host, port):
    import redis
    client = redis.Redis(host=host, port=port, socket_connect_timeout=3, socket_timeout=3)
    return client.ping()


def pg_connect(host, port):
    import psycopg2
    return psycopg2.connect(host=host, port=port, dbname="x", user="x", connect_timeout=3)
