"""Print the newest stored call records (run on the pool host). Verifies what the stats page will be built from."""
import os, sqlite3, sys
db = sqlite3.connect(os.path.join(os.path.dirname(__file__), "..", "data", "melli.db")); db.row_factory = sqlite3.Row
n = int(sys.argv[1]) if len(sys.argv) > 1 else 6
rows = db.execute("select * from calls order by ts desc limit ?", (n,)).fetchall()
print(f"{len(rows)} newest call records ({db.execute('select count(*) from calls').fetchone()[0]} total):")
for r in rows:
    print(f"  ip={r['client_ip']:15} app={r['client_app']:18} tag={r['client_tag']:7} dev={r['device']:12} in={r['prompt_tokens']:4} out={r['completion_tokens']:4} "
          f"dur={r['duration_ms']}ms ttft={r['ttft_ms']} tps={r['tps']} ctx_loaded={r['ctx_loaded']} stream={r['stream']} ok={r['ok']} reason={r['reason']!r}")
