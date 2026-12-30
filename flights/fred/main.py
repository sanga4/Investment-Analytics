"""Private warehouse ingestion. No credentials or data in this public source."""
import csv
import hashlib
import json
import math
import os
import tempfile
import time
import uuid
from datetime import date, timedelta
from urllib.parse import urlencode
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

import duckdb

URL = "https://api.stlouisfed.org/fred/series/observations"
SOURCE = "fred_snapshot"


def request_page(key, ticker, start, offset):
    params = dict(api_key=key, series_id=ticker, file_type="json",
                  observation_start=start, limit=100000, offset=offset)
    for attempt in range(4):
        try:
            with urlopen(URL + "?" + urlencode(params), timeout=60) as response:
                return json.load(response)
        except HTTPError as exc:
            status = exc.code
            if status not in (429, 500, 502, 503, 504) or attempt == 3:
                raise RuntimeError("FRED HTTP " + str(status)) from None
        except (URLError, TimeoutError):
            if attempt == 3:
                raise RuntimeError("FRED network error") from None
        time.sleep(2 ** attempt)
    raise RuntimeError("FRED unavailable")


def fetch(key, ticker, start):
    offset = 0
    while True:
        payload = request_page(key, ticker, start, offset)
        observations = payload["observations"]
        yield payload
        offset += len(observations)
        if offset >= int(payload["count"]):
            return
        if not observations:
            raise ValueError("Unexpected empty page")
        time.sleep(0.6)


def normalize(pages):
    rows = []
    for page in pages:
        for obs in page["observations"]:
            day = date.fromisoformat(obs["date"])
            vintage = date.fromisoformat(obs["realtime_start"])
            end = date.fromisoformat(obs["realtime_end"])
            value = None if obs["value"] == "." else float(obs["value"])
            if end < vintage or (value is not None and not math.isfinite(value)):
                raise ValueError("Invalid observation")
            rows.append((day, vintage, end, value))
    if not rows or not any(r[3] is not None for r in rows):
        raise ValueError("No usable observations")
    if len({(r[0], r[1]) for r in rows}) != len(rows):
        raise ValueError("Duplicate observation keys")
    return rows


def ingest_one(con, key, sid, ticker, frequency, force_full):
    rid = str(uuid.uuid4())
    con.execute("INSERT INTO ops.ingestion_runs(run_id,provider_id,dataset,status) VALUES (?, 'fred', ?, 'running')", [rid,sid])
    try:
        last = con.execute("SELECT observation_through FROM ops.dataset_watermarks WHERE provider_id='fred' AND dataset='macro' AND partition_key=?", [sid]).fetchone()
        today = date.today()
        full = force_full or last is None or today.day == 1
        start = "1900-01-01" if full else str(today - timedelta(days=120 if frequency == "daily" else 1827))
        pages = list(fetch(key, ticker, start))
        rows = normalize(pages)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "observations.csv")
            with open(path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["observation_date","vintage_date","vintage_end","value"])
                w.writerows(rows)
            con.execute("CREATE OR REPLACE TEMP TABLE fred_stage AS SELECT * FROM read_csv(?, header=true, columns={'observation_date':'DATE','vintage_date':'DATE','vintage_end':'DATE','value':'DOUBLE'}, nullstr='')", [path])
            con.execute("BEGIN TRANSACTION")
            try:
                for page in pages:
                    data = json.dumps(page, sort_keys=True, separators=(",",":"))
                    con.execute("INSERT INTO raw.response_archive(run_id,provider_id,dataset,payload,sha256) VALUES (?,'fred',?,?::JSON,?)", [rid,sid,data,hashlib.sha256(data.encode()).hexdigest()])
                con.execute("""INSERT INTO market.macro_observations(series_id,observation_date,vintage_date,vintage_end,value,source,run_id)
                  SELECT ?,s.observation_date,s.vintage_date,s.vintage_end,s.value,'fred_snapshot',?::UUID
                  FROM fred_stage s LEFT JOIN market.macro_latest l
                    ON l.series_id=? AND l.source='fred_snapshot' AND l.observation_date=s.observation_date
                  WHERE l.observation_date IS NULL OR s.value IS DISTINCT FROM l.value
                  ON CONFLICT (series_id,observation_date,vintage_date,source) DO UPDATE SET value=excluded.value,vintage_end=excluded.vintage_end,run_id=excluded.run_id,ingested_at=now()""", [sid,rid,sid])
                last_date = max(r[0] for r in rows if r[3] is not None)
                con.execute("INSERT INTO ops.dataset_watermarks VALUES ('fred','macro',?,?,now()) ON CONFLICT DO UPDATE SET observation_through=excluded.observation_through,last_success_at=excluded.last_success_at", [sid,last_date])
                con.execute("INSERT INTO ops.data_quality_checks(run_id,dataset,check_name,status,detail) VALUES (?,?,'nonempty_unique_finite','pass',?)", [rid,sid,str(len(rows))+" fetched rows"])
                con.execute("UPDATE ops.ingestion_runs SET status='success',finished_at=now(),rows_written=? WHERE run_id=?", [len(rows),rid])
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
        print(sid, "processed", len(rows), "through", last_date, flush=True)
        return len(rows)
    except Exception as exc:
        # Never print arbitrary exception strings: URLs can include API keys.
        safe = str(exc) if type(exc) is RuntimeError and str(exc).startswith("FRED HTTP ") else type(exc).__name__
        con.execute("UPDATE ops.ingestion_runs SET status='failed',finished_at=now(),error_message=? WHERE run_id=?", [safe,rid])
        print(sid, "failed", safe, flush=True)
        return None


def main():
    print("@flight-run connect running", flush=True)
    key = os.environ.get("fred_credentials_FRED_API_KEY") or os.environ.get("FRED_API_KEY")
    if not key:
        print('@flight-run connect failed error="Missing FRED secret"', flush=True)
        raise SystemExit(1)
    con = duckdb.connect(os.environ.get("TERMINAL_DB") or "md:terminal?attach_mode=single")
    con.execute("SET TimeZone='UTC'")
    series = con.execute("SELECT series_id,provider_series_id,frequency FROM reference.series_catalog WHERE provider_id='fred' AND enabled ORDER BY series_id").fetchall()
    selected = os.environ.get("ONLY_SERIES", "")
    if selected:
        series = [s for s in series if s[0] in selected.split(",")]
    if not series:
        raise SystemExit("No configured series")
    print("@flight-run connect ok", flush=True)
    print("@flight-run ingest running", flush=True)
    failures, total = [], 0
    for sid,ticker,frequency in series:
        count = ingest_one(con,key,sid,ticker,frequency,os.environ.get("FULL_BACKFILL")=="1")
        if count is None:
            failures.append(sid)
        else:
            total += count
        time.sleep(0.6)
    con.close()
    if failures:
        print('@flight-run ingest failed error="One or more series failed" rows='+str(total),flush=True)
        raise SystemExit("Failed series: "+",".join(failures))
    print("@flight-run ingest ok rows="+str(total)+" effect=table:terminal.market.macro_observations", flush=True)


if __name__ == "__main__":
    main()
