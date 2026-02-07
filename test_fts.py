import sqlite3
try:
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE VIRTUAL TABLE pages USING fts5(title, content)')
    print("FTS5 Supported")
except Exception as e:
    print(f"FTS5 Failed: {e}")
    try:
        conn.execute('CREATE VIRTUAL TABLE pages USING fts4(title, content)')
        print("FTS4 Supported")
    except Exception as e2:
        print(f"FTS4 Failed: {e2}")
