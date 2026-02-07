"""
KRYPTON SPIDER V3 (Production Grade)
Google-quality crawling on a small scale.
Features: robots.txt, URL normalization, spam detection, language filter, sitemaps.
"""

import sqlite3
import requests
from bs4 import BeautifulSoup
import time
import queue
import threading
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser
import os
import re
import hashlib
from collections import defaultdict

# =============================================================================
# CONFIGURATION
# =============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "krypton_v3.db")
MAX_DB_SIZE_MB = 1024
NUM_THREADS = 10
USER_AGENT = "KryptonBot/3.0 (+https://kryptonsearch.local/bot)"
DOMAIN_DELAY = 1.5  # Seconds between requests to same domain

# =============================================================================
# GLOBAL STATE
# =============================================================================
domain_last_access = defaultdict(float)
domain_robots = {}  # Cache of RobotFileParser per domain
domain_lock = threading.Lock()
content_hashes = set()

# =============================================================================
# HIGH-QUALITY SEED URLs
# =============================================================================
SEEDS = [
    "https://en.wikipedia.org/wiki/Main_Page",
    "https://news.ycombinator.com/",
    "https://www.theverge.com/",
    "https://arstechnica.com/",
    "https://www.wired.com/",
    "https://github.com/explore",
    "https://stackoverflow.com/questions?tab=votes",
    "https://www.reddit.com/r/technology/",
    "https://www.bbc.com/news/technology",
    "https://techcrunch.com/",
    "https://www.nature.com/",
    "https://arxiv.org/",
]

class KryptonCrawlerV3:
    def __init__(self):
        self.q = queue.PriorityQueue()
        self.visited = set()
        self.lock = threading.Lock()
        self.running = True
        self.pages_indexed = 0
        
        self.init_db()
        
        for url in SEEDS:
            self.q.put((1, url))

    def init_db(self):
        self.conn = sqlite3.connect(DB_NAME, check_same_thread=False)
        try:
            self.conn.execute("PRAGMA journal_mode=WAL;")
        except:
            pass
        self.cursor = self.conn.cursor()
        
        # Main content index (FTS5)
        self.cursor.execute('''
            CREATE VIRTUAL TABLE IF NOT EXISTS pages 
            USING fts5(url, title, content, score, image_url, domain)
        ''')
        
        # Fast lookups for duplicates + Stats
        self.cursor.execute('CREATE TABLE IF NOT EXISTS crawled_urls (url TEXT PRIMARY KEY)')
        self.cursor.execute('CREATE TABLE IF NOT EXISTS meta_stats (key TEXT PRIMARY KEY, value INTEGER)')
        
        self.conn.commit()
        print("[DB] Krypton V3 Index initialized (WAL Enabled).")
        self.sync_state()

    def sync_state(self):
        """Recover state from DB to prevent duplicates on restart."""
        print("[*] Syncing state from database...")
        
        # 1. Populate crawled_urls if empty but pages exist (Migration)
        c_count = self.cursor.execute("SELECT Count(*) FROM crawled_urls").fetchone()[0]
        p_count_raw = self.cursor.execute("SELECT Count(*) FROM pages").fetchone()[0]
        
        if c_count == 0 and p_count_raw > 0:
            print(f"[*] Migrating {p_count_raw} URLs to crawled_urls table...")
            self.cursor.execute("INSERT OR IGNORE INTO crawled_urls (url) SELECT url FROM pages")
            self.conn.commit()
            c_count = p_count_raw

        # 2. Load visited set (Memory optimization: only load if < 5M)
        # For 'trillions', we'd use a Bloom Filter, but for now a set is fine.
        if c_count < 5000000:
            self.visited = set(r[0] for r in self.cursor.execute("SELECT url FROM crawled_urls"))
            print(f"[*] Loaded {len(self.visited)} URLs into visited set.")
        
        self.pages_indexed = c_count
        # Push initial stat
        self.update_stats()

    def update_stats(self):
        self.cursor.execute("INSERT OR REPLACE INTO meta_stats (key, value) VALUES ('page_count', ?)", (self.pages_indexed,))
        self.conn.commit()


    def get_db_size(self):
        if os.path.exists(DB_NAME):
            return os.path.getsize(DB_NAME) / (1024 * 1024)
        return 0

    # =========================================================================
    # URL NORMALIZATION (Critical for deduplication)
    # =========================================================================
    def normalize_url(self, url):
        """Canonicalize URL to prevent duplicates."""
        try:
            parsed = urlparse(url)
            # Lowercase scheme and host
            scheme = parsed.scheme.lower()
            netloc = parsed.netloc.lower()
            # Remove default ports
            if netloc.endswith(':80') and scheme == 'http':
                netloc = netloc[:-3]
            if netloc.endswith(':443') and scheme == 'https':
                netloc = netloc[:-4]
            # Remove trailing slash from path
            path = parsed.path.rstrip('/') or '/'
            # Remove fragment
            # Keep query for now
            return urlunparse((scheme, netloc, path, '', parsed.query, ''))
        except:
            return url

    # =========================================================================
    # ROBOTS.TXT COMPLIANCE
    # =========================================================================
    def can_fetch(self, url):
        """Check if we are allowed to crawl this URL per robots.txt."""
        try:
            parsed = urlparse(url)
            domain = f"{parsed.scheme}://{parsed.netloc}"
            
            with domain_lock:
                if domain not in domain_robots:
                    rp = RobotFileParser()
                    rp.set_url(f"{domain}/robots.txt")
                    try:
                        rp.read()
                    except:
                        pass  # If robots.txt fails, assume allowed
                    domain_robots[domain] = rp
                
                return domain_robots[domain].can_fetch(USER_AGENT, url)
        except:
            return True  # Default allow

    # =========================================================================
    # POLITENESS (Per-Domain Throttling)
    # =========================================================================
    def check_politeness(self, url):
        domain = urlparse(url).netloc
        with domain_lock:
            last = domain_last_access[domain]
            if time.time() - last < DOMAIN_DELAY:
                return False
            domain_last_access[domain] = time.time()
            return True

    # =========================================================================
    # CONTENT QUALITY ANALYSIS
    # =========================================================================
    def get_content_hash(self, text):
        return hashlib.md5(text.encode('utf-8', errors='ignore')).hexdigest()

    def is_english(self, text):
        """Simple heuristic: Check for common English words."""
        sample = text[:2000].lower()
        english_words = ['the', 'is', 'and', 'of', 'to', 'in', 'for', 'that', 'with']
        count = sum(1 for w in english_words if f' {w} ' in sample)
        return count >= 3

    def calculate_spam_score(self, soup, text):
        """
        Returns (is_spam: bool, reason: str)
        Based on link density, text-to-markup ratio, and patterns.
        """
        # 1. Too short
        if len(text) < 300:
            return True, "Content too short"
        
        # 2. Link density (spam pages have many links, little text)
        links = soup.find_all('a')
        words = len(text.split())
        if words > 0:
            link_density = len(links) / words
            if link_density > 0.5:  # More than 1 link per 2 words
                return True, "High link density"
        
        # 3. Bad patterns
        title = soup.title.string.lower() if soup.title else ""
        bad_patterns = ['login', 'sign up', 'sign in', 'register', 'subscribe', 
                        'cookie policy', 'terms of service', 'privacy policy',
                        '404', 'not found', 'error', 'access denied']
        if any(p in title for p in bad_patterns):
            return True, "Utility/login page"
        
        return False, ""

    def calculate_quality_score(self, url, title, text, soup):
        """
        Calculate a quality score (higher is better).
        Inspired by Google's signals but simplified.
        """
        score = 1.0
        
        # 1. URL Length (shorter = usually better)
        if len(url) < 60:
            score += 1.0
        elif len(url) > 150:
            score -= 0.5
        
        # 2. Domain Authority (simulated)
        domain = urlparse(url).netloc
        trusted_domains = ['wikipedia.org', 'github.com', 'stackoverflow.com', 
                          'bbc.com', 'nature.com', 'arxiv.org', '.edu', '.gov']
        if any(td in domain for td in trusted_domains):
            score += 3.0
        
        # 3. Content Depth
        if len(text) > 2000:
            score += 1.0
        if len(text) > 5000:
            score += 0.5
        
        # 4. Structured Content (has headings = well-organized)
        headings = soup.find_all(['h1', 'h2', 'h3'])
        if len(headings) >= 3:
            score += 0.5
        
        # 5. Has meta description (sign of quality page)
        meta_desc = soup.find('meta', attrs={'name': 'description'})
        if meta_desc:
            score += 0.5
        
        return round(score, 2)

    # =========================================================================
    # MAIN CRAWL LOOP
    # =========================================================================
    def crawl(self):
        while self.running:
            try:
                try:
                    priority, url = self.q.get(timeout=2)
                except queue.Empty:
                    time.sleep(0.5)
                    continue

                # Normalize URL
                url = self.normalize_url(url)

                if url in self.visited:
                    self.q.task_done()
                    continue

                # Storage limit check
                if self.get_db_size() > MAX_DB_SIZE_MB:
                    print(f"\n[LIMIT] 1GB reached. Stopping crawler.")
                    self.running = False
                    break

                # Robots.txt check
                if not self.can_fetch(url):
                    self.visited.add(url)
                    self.q.task_done()
                    continue

                # Politeness check
                if not self.check_politeness(url):
                    self.q.put((priority + 1, url))  # Re-queue with lower priority
                    self.q.task_done()
                    time.sleep(0.1)
                    continue

                # Fetch
                try:
                    resp = requests.get(
                        url, 
                        headers={"User-Agent": USER_AGENT},
                        timeout=8,
                        allow_redirects=True
                    )
                    
                    if resp.status_code != 200:
                        continue
                    
                    content_type = resp.headers.get('Content-Type', '')
                    if 'text/html' not in content_type:
                        continue

                    # Parse
                    soup = BeautifulSoup(resp.content, 'html.parser')
                    
                    # Remove noise elements
                    for tag in soup(['script', 'style', 'nav', 'footer', 'header', 
                                    'aside', 'iframe', 'form', 'noscript']):
                        tag.decompose()
                    
                    title = soup.title.string.strip() if soup.title and soup.title.string else url
                    text = re.sub(r'\s+', ' ', soup.get_text()).strip()

                    # Quality Checks
                    # 1. Deduplication
                    content_hash = self.get_content_hash(text)
                    if content_hash in content_hashes:
                        continue
                    
                    # 2. Language Filter
                    if not self.is_english(text):
                        continue
                    
                    # 3. Spam Filter
                    is_spam, reason = self.calculate_spam_score(soup, text)
                    if is_spam:
                        continue

                    # 4. Quality Score
                    score = self.calculate_quality_score(url, title, text, soup)

                    # Extract thumbnail
                    image_url = ""
                    og_img = soup.find('meta', property='og:image')
                    if og_img:
                        image_url = og_img.get('content', '')

                    # Domain
                    domain = urlparse(url).netloc

                    # Index
                    with self.lock:
                        if url not in self.visited:
                            self.cursor.execute(
                                "INSERT INTO pages (url, title, content, score, image_url, domain) VALUES (?, ?, ?, ?, ?, ?)",
                                (url, title, text, score, image_url, domain)
                            )
                            self.cursor.execute("INSERT OR IGNORE INTO crawled_urls (url) VALUES (?)", (url,))
                            
                            self.visited.add(url)
                            content_hashes.add(content_hash)
                            self.pages_indexed += 1
                            
                            # Clean output
                            print(f"[+] {self.pages_indexed:>5} | Score {score:.1f} | {title[:50]}...")

                            # BATCH COMMIT (Critical for performance)
                            if self.pages_indexed % 50 == 0:
                                self.update_stats()


                    # Extract Links
                    for a in soup.find_all('a', href=True):
                        href = a['href']
                        full_url = self.normalize_url(urljoin(url, href))
                        parsed = urlparse(full_url)
                        
                        if parsed.scheme not in ['http', 'https']:
                            continue
                        
                        # Skip assets
                        if any(ext in full_url.lower() for ext in ['.jpg', '.png', '.gif', '.pdf', '.zip', '.mp4']):
                            continue
                        
                        if full_url not in self.visited:
                            # Prioritize article-like paths over index pages
                            new_priority = 2 if len(parsed.path) > 5 else 3
                            self.q.put((new_priority, full_url))

                except requests.RequestException:
                    pass
                except Exception as e:
                    pass
                
                finally:
                    self.q.task_done()

            except Exception as e:
                print(f"[ERROR] Worker exception: {e}")

    def start(self):
        print("=" * 60)
        print("KRYPTON SPIDER V3 (Production Grade)")
        print("=" * 60)
        print(f"Threads: {NUM_THREADS}")
        print(f"Politeness: {DOMAIN_DELAY}s per domain")
        print(f"Storage Limit: {MAX_DB_SIZE_MB} MB")
        print("Filters: robots.txt, dedup, spam, English-only, quality scoring")
        print("=" * 60)
        print("")
        
        threads = []
        for i in range(NUM_THREADS):
            t = threading.Thread(target=self.crawl, name=f"Spider-{i}")
            t.daemon = True
            t.start()
            threads.append(t)
        
        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[STOP] Shutting down...")
            self.running = False

if __name__ == "__main__":
    spider = KryptonCrawlerV3()
    spider.start()
