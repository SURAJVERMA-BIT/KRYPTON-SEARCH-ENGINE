
import sqlite3
import os

DB_NAME = "krypton_v3.db"

def patch_db():
    try:
        conn = sqlite3.connect(DB_NAME)
        conn.execute("PRAGMA journal_mode=WAL;")
        cursor = conn.cursor()
        
        # Create meta_stats
        cursor.execute('CREATE TABLE IF NOT EXISTS meta_stats (key TEXT PRIMARY KEY, value INTEGER)')
        
        # Check if populated
        cursor.execute("SELECT value FROM meta_stats WHERE key='page_count'")
        if not cursor.fetchone():
            print("Populating meta_stats...")
            cursor.execute("SELECT Count(*) FROM pages")
            count = cursor.fetchone()[0]
            cursor.execute("INSERT OR REPLACE INTO meta_stats (key, value) VALUES ('page_count', ?)", (count,))
            conn.commit()
            print(f"Done. Page count: {count}")
        else:
            print("meta_stats already populated.")
            
        conn.close()
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    patch_db()
