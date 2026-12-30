import os, csv, io, re, json, gzip, base64, hashlib, math, time, uuid, tempfile
from datetime import date, datetime
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
import duckdb

def fetch(url, agent="Investment Analytics Research"):
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers={"User-Agent":agent}), timeout=90) as r:
                return r.read()
        except HTTPError as e:
            if e.code not in (429,500,502,503,504) or attempt==3:
                raise RuntimeError("HTTP "+str(e.code)) from None
        except (URLError,TimeoutError):
            if attempt==3: raise RuntimeError("Network failure") from None
        time.sleep(2**attempt)
    raise RuntimeError("Fetch failed")

def db():
    con=duckdb.connect(os.environ.get("TERMINAL_DB") or "md:terminal?attach_mode=single")
    con.execute("SET TimeZone='UTC'")
    return con

def stage(con,name,columns,rows):
    # name and columns are fixed developer-controlled identifiers.
    with tempfile.TemporaryDirectory() as tmp:
        path=os.path.join(tmp,"stage.csv")
        with open(path,"w",newline="",encoding="utf-8") as f:
            w=csv.writer(f); w.writerow(list(columns)); w.writerows(rows)
        spec="{"+",".join("'"+k+"':'"+v+"'" for k,v in columns.items())+"}"
        con.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS SELECT * FROM read_csv(?,header=true,columns={spec},nullstr='')",[path])

def archive(con,rid,provider,dataset,url,body):
    digest=hashlib.sha256(body).hexdigest()
    if not con.execute("SELECT count(*) FROM raw.source_blob_chunks WHERE sha256=?",[digest]).fetchone()[0]:
        encoded=base64.b64encode(gzip.compress(body,mtime=0)).decode("ascii")
        chunks=[(digest,i//200000,encoded[i:i+200000]) for i in range(0,len(encoded),200000)]
        stage(con,"blob_stage",{"sha256":"VARCHAR","chunk_number":"INTEGER","gzip_base64":"VARCHAR"},chunks)
        con.execute("INSERT INTO raw.source_blob_chunks SELECT * FROM blob_stage ON CONFLICT DO NOTHING")
    con.execute("INSERT INTO raw.source_manifest(run_id,provider_id,dataset,source_url,sha256,byte_count) VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",[rid,provider,dataset,url,digest,len(body)])

def start(con,provider,dataset):
    rid=str(uuid.uuid4())
    con.execute("INSERT INTO ops.ingestion_runs(run_id,provider_id,dataset,status) VALUES (?,?,?,'running')",[rid,provider,dataset])
    return rid

def finish(con,rid,n):
    con.execute("UPDATE ops.ingestion_runs SET status='success',finished_at=now(),rows_written=? WHERE run_id=?",[n,rid])

def failure(con,rid,exc):
    msg=str(exc) if type(exc) is RuntimeError and str(exc).startswith("HTTP ") else type(exc).__name__
    con.execute("UPDATE ops.ingestion_runs SET status='failed',finished_at=now(),error_message=? WHERE run_id=?",[msg,rid])
    print("Failed",msg,flush=True)

def num(x):
    if x is None or str(x).strip().upper() in ("","NA","N/A",".","NULL"): return None
    v=float(x)
    if not math.isfinite(v): raise ValueError("Nonfinite numeric")
    return v

ENDPOINT="https://api.stlouisfed.org/fred/series/observations"
def ingest(con,key,sid,ticker):
    rid=start(con,"fred","alfred:"+sid); offset=0; total=0
    try:
        while True:
            params=dict(series_id=ticker,file_type="json",realtime_start="1776-07-04",realtime_end="9999-12-31",output_type=1,limit=100000,offset=offset)
            safe_url=ENDPOINT+"?"+urlencode(params)
            body=fetch(safe_url+"&"+urlencode({"api_key":key}))
            p=json.loads(body); obs=p["observations"]
            if not obs and offset==0: raise ValueError("Empty vintage history")
            rows=[]
            for x in obs:
                d=date.fromisoformat(x["date"]); a=date.fromisoformat(x["realtime_start"]); b=date.fromisoformat(x["realtime_end"])
                if b<a: raise ValueError("Bad interval")
                rows.append((sid,d,a,b,num(x["value"])))
            if len({r[:3] for r in rows})!=len(rows): raise ValueError("Duplicate vintage")
            if rows:
                stage(con,"vintage_stage",{"series_id":"VARCHAR","observation_date":"DATE","realtime_start":"DATE","realtime_end":"DATE","value":"DOUBLE"},rows)
                con.execute("BEGIN")
                try:
                    archive(con,rid,"fred","alfred:"+sid,safe_url,body)
                    con.execute("""INSERT INTO market.alfred_observations(series_id,observation_date,realtime_start,realtime_end,value,run_id)
                    SELECT *,?::UUID FROM vintage_stage ON CONFLICT DO UPDATE SET realtime_end=excluded.realtime_end,value=excluded.value,run_id=excluded.run_id,ingested_at=now()""",[rid])
                    con.execute("COMMIT")
                except Exception: con.execute("ROLLBACK"); raise
            total+=len(rows); offset+=len(obs)
            if offset>=int(p["count"]): break
            if not obs: raise ValueError("Incomplete pagination")
            time.sleep(.7)
        finish(con,rid,total); print(sid,total,flush=True); return total
    except Exception as e:
        failure(con,rid,e); return None

def main():
    key=os.environ["fred_credentials_FRED_API_KEY"]
    con=db(); selected=os.environ.get("ONLY_SERIES","")
    series=con.execute("SELECT series_id,provider_series_id FROM reference.series_catalog WHERE provider_id='fred' AND enabled AND vintage_tracking ORDER BY series_id").fetchall()
    if selected: series=[s for s in series if s[0] in selected.split(",")]
    if not series: raise SystemExit("No series")
    fail=[]; total=0
    print("@flight-run vintage running",flush=True)
    for sid,ticker in series:
        n=ingest(con,key,sid,ticker)
        if n is None: fail.append(sid)
        else: total+=n
        time.sleep(.7)
    con.close()
    if fail:
        print("@flight-run vintage failed",flush=True)
        raise SystemExit("Failed: "+",".join(fail))
    print("@flight-run vintage ok rows="+str(total)+" effect=table:terminal.market.alfred_observations",flush=True)
if __name__=="__main__": main()
