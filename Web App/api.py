from flask import Flask, request, jsonify, render_template
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__, template_folder=str(BASE_DIR / "templates"), static_folder=str(BASE_DIR / "static"))

def write_db(sql, data):
    with closing(sqlite3.connect(BASE_DIR / "Database" / "database.db", timeout=10)) as db:
        with db:
            db.execute(sql, data)

def init_db():
    db = sqlite3.connect(BASE_DIR / "Database" / "database.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""
    CREATE TABLE IF NOT EXISTS positions (
        id INTEGER PRIMARY KEY,
        timestamp TEXT NOT NULL,
        lat REAL,
        lon REAL,
        u REAL,
        v REAL,
        w REAL,
        gps_qual INTEGER,
        num_sats INTEGER,
        hdop REAL,
        alt REAL,
        alt_units TEXT,
        geo_sep REAL,
        geo_sep_units TEXT,
        data_age REAL,
        ref_station_id INTEGER
    );
    """)
    db.commit()


init_db()
gnss_start_res = subprocess.run(["pgrep", "-af", "[R]TCMBridge.py"], capture_output=True, text=True)
if gnss_start_res.returncode == 1:
    process = subprocess.Popen([sys.executable, Path(BASE_DIR.parent, "Positioning", "Rover", "RTCMBridge.py")])
    time.sleep(1)
    if process.poll() is not None:
        raise RuntimeError(f"RTCMBridge.py exited during startup: {process.returncode}")
elif gnss_start_res.returncode != 0:
    gnss_start_res.check_returncode()

@app.route("/test")
def test():
    return jsonify({"message": "Working!"})

@app.route("/api", methods=["GET", "POST"])
def api():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        return jsonify({"success": True, "data": data})
    return jsonify({"message": "API running"})

@app.route("/api/gnss", methods=["GET", "POST"])
def gnss():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        write_db("""
            INSERT INTO positions (
                timestamp, lat, lon, gps_qual, num_sats, hdop,
                alt, alt_units, geo_sep, geo_sep_units, data_age, ref_station_id
            ) VALUES (
                :timestamp, :lat, :lon, :gps_qual, :num_sats, :hdop,
                :alt, :alt_units, :geo_sep, :geo_sep_units, :data_age, :ref_station_id
            )
        """, data)
        return jsonify({"success": True, "data": data})
    elif request.method == "GET":
        after = request.args.get("after", type=int)
        limit = max(1, min(request.args.get("limit", 100, type=int), 500))
        with sqlite3.connect(BASE_DIR / "Database" / "database.db") as conn:
            conn.row_factory = sqlite3.Row
            if after is None:
                rows = conn.execute("SELECT id, timestamp, lat, lon, gps_qual, num_sats, hdop, alt, alt_units, geo_sep, geo_sep_units, data_age, ref_station_id, u, v, w FROM positions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
                rows = rows[::-1]
            else:
                rows = conn.execute("SELECT id, timestamp, lat, lon, gps_qual, num_sats, hdop, alt, alt_units, geo_sep, geo_sep_units, data_age, ref_station_id, u, v, w FROM positions WHERE id > ? ORDER BY id LIMIT ?", (after, limit)).fetchall()
            return jsonify([dict(row) for row in rows])

@app.route("/")
def index():
    return render_template("data-collection.html")

@app.route("/data-collection")
def data_collection():
    return render_template("data-collection.html")

@app.route("/data-review")
def data_review():
    return render_template("data-review.html")

@app.route("/gnss")
def gnss_page():
    return render_template("gnss.html")

if __name__ == "__main__":
    app.run(debug=True, port=5000, host="0.0.0.0")