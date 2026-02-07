
import sqlite3
import os

DB_NAME = "krypton_v3.db"

if not os.path.exists(DB_NAME):
    print("Database not found.")
else:
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        
        # Check tables
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = cursor.fetchall()
        print(f"Tables: {[t[0] for t in tables]}")
        
        # Check if meta_stats exists and has data
        if any(t[0] == 'meta_stats' for t in tables):
            cursor.execute("SELECT * FROM meta_stats")
            print("meta_stats content:", cursor.fetchall())
        else:
            print("meta_stats table does NOT exist.")

        # Check pages count
        start = os.times().elapsed
        cursor.execute("SELECT Count(*) FROM pages")
        count = cursor.fetchone()[0]
        end = os.times().elapsed
        print(f"Page count: {count}")
        print(f"Count time: {end - start:.4f}s")
        
        # Test Search Performance
        print("\nTesting Search Performance...")
        search_query = "python" # Common term
        start = os.times().elapsed
        try:
            cursor.execute(
                """
                SELECT url, title, snippet(pages, 2, '<b>', '</b>', '...', 64) as snippet, score, image_url, domain
                FROM pages 
                WHERE pages MATCH ? 
                ORDER BY rank 
                LIMIT 20
                """,
                (search_query,)
            )
            results = cursor.fetchall()
            end = os.times().elapsed
            print(f"Search for '{search_query}': {len(results)} results in {end - start:.4f}s")
        except sqlite3.OperationalError as e:
            print(f"Search failed: {e}")

        conn.close()
    except Exception as e:
        print(f"Error: {e}")
