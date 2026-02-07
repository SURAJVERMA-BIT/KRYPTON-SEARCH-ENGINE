"""
KRYPTON SEARCH ENGINE
The Server Logic.
Serves the search UI and queries the local proprietary index.
"""

from flask import Flask, render_template, request, jsonify
import sqlite3
import time
import os

# Ensure we can find templates no matter where the script is run from
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(BASE_DIR, 'templates')

app = Flask(__name__, template_folder=TEMPLATE_DIR)
DB_NAME = os.path.join(BASE_DIR, "krypton_v3.db")

# Enable WAL mode for high-concurrency (Search while Crawling)
try:
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        
        # Optimize: Ensure meta_stats exists for instant page counts
        conn.execute('CREATE TABLE IF NOT EXISTS meta_stats (key TEXT PRIMARY KEY, value INTEGER)')
        
        # Check if we have a cached count
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM meta_stats WHERE key='page_count'")
        if not cursor.fetchone():
            print(" [...] indexing statistics (one-time)...")
            cursor.execute("SELECT Count(*) FROM pages")
            count = cursor.fetchone()[0]
            cursor.execute("INSERT OR REPLACE INTO meta_stats (key, value) VALUES ('page_count', ?)", (count,))
            conn.commit()
            print(f" [OK] Index stats cached. Pages: {count}")
            
except Exception as e:
    print(f"DB Init Warning: {e}")

def search_index(query, limit=20):
    """Query the local FTS5 database"""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    start_time = time.time()
    
    # FTS5 Match Query (Google-like logic)
    # Uses text matching + simple ranking
    try:
        cursor.execute(
            """
            SELECT url, title, snippet(pages, 2, '<b>', '</b>', '...', 64) as snippet, score, image_url, domain
            FROM pages 
            WHERE pages MATCH ? 
            ORDER BY rank 
            LIMIT ?
            """,
            (query, limit)
        )
        results = [dict(row) for row in cursor.fetchall()]
    except sqlite3.OperationalError:
        # Fallback for simple LIKE query if FTS syntax fails
        cursor.execute(
            "SELECT url, title, content as snippet, score, image_url, domain FROM pages WHERE title LIKE ? LIMIT ?",
            (f"%{query}%", limit)
        )
        results = []
        for row in cursor.fetchall():
            d = dict(row)
            d['snippet'] = d['snippet'][:300] + "..."
            results.append(d)

    duration = time.time() - start_time
    
    conn.close()
    return results, duration, len(results)

@app.route('/')
def home():
    return render_template('krypton.html')

@app.route('/read')
def read_content():
    """Reader Mode: Fetch raw content from DB by URL"""
    url = request.args.get('url')
    if not url: return "No URL provided", 400
    
    try:
        conn = sqlite3.connect(DB_NAME)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT title, content FROM pages WHERE url = ?", (url,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return jsonify({
                "title": row['title'],
                "content": row['content']
            })
        return "Page not in index", 404
    except Exception as e:
        return str(e), 500

@app.route('/search')
def search():
    query = request.args.get('q', '')
    if not query:
        return jsonify([])
    
    results, time_taken, count = search_index(query)
    
    return jsonify({
        "results": results,
        "meta": {
            "time": round(time_taken, 4),
            "count": count,
            "query": query
        }
    })

@app.route('/stats')
def stats():
    """Return index stats (Optimized)"""
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        
        # 1. Try fast read from meta_stats
        try:
            cursor.execute("SELECT value FROM meta_stats WHERE key='page_count'")
            row = cursor.fetchone()
            if row:
                conn.close()
                return jsonify({"pages_indexed": row[0]})
        except sqlite3.OperationalError:
            pass # Table might not exist yet
            
        # 2. Fallback to slow count (only if meta_stats invalid)
        cursor.execute("SELECT Count(*) FROM pages")
        count = cursor.fetchone()[0]
        conn.close()
        return jsonify({"pages_indexed": count})
    except:
        return jsonify({"pages_indexed": 0})

if __name__ == "__main__":
    print("=== KRYPTON SERVER ONLINE ===")
    print("Access at http://localhost:5000")
    app.run(debug=True, port=5000)
