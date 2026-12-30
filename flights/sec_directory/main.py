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
    if type(exc).__name__ in ("BinderException","CatalogException","ParserException","ConversionException"):
        print("SQL diagnostic:",str(exc)[:1200],flush=True)

def num(x):
    if x is None or str(x).strip().upper() in ("","NA","N/A",".","NULL"): return None
    v=float(x)
    if not math.isfinite(v): raise ValueError("Nonfinite numeric")
    return v


def main():
    agent=os.environ["sec_contact_SEC_USER_AGENT"]
    if "@" not in agent: raise SystemExit("SEC contact required")
    con=db(); rid=start(con,"sec","ticker_directory")
    print("@flight-run directory running",flush=True)
    try:
        url="https://www.sec.gov/files/company_tickers.json"
        body=fetch(url,agent); p=json.loads(body)
        rows=[(str(v["cik_str"]).zfill(10),v["ticker"],v["title"]) for v in p.values()]
        if not rows or len({(r[0],r[1]) for r in rows})!=len(rows): raise ValueError("Invalid directory")
        stage(con,"directory_stage",{"cik":"VARCHAR","symbol":"VARCHAR","name":"VARCHAR"},rows)
        con.execute("BEGIN")
        try:
            archive(con,rid,"sec","ticker_directory",url,body)
            con.execute("INSERT INTO reference.sec_ticker_directory(cik,symbol,name,run_id) SELECT *,?::UUID FROM directory_stage ON CONFLICT (cik,symbol) DO UPDATE SET name=excluded.name,run_id=excluded.run_id,updated_at=now()",[rid])
            # Only a bounded representative large-cap expansion; no broad backfill until checked.
            con.execute("""INSERT INTO reference.sec_universe(cik,symbol)
             SELECT cik,symbol FROM directory_stage WHERE symbol IN ('WMT','COST','HD','LOW','UNH','JNJ','MRK','PFE','ABBV','BAC','GS','MS','WFC','CVX','COP','CAT','DE','BA','GE','IBM','ORCL','CSCO','AMD','META','NFLX','V','MA','PG','KO','DIS')
             QUALIFY row_number() OVER(PARTITION BY cik ORDER BY symbol)=1 ON CONFLICT DO NOTHING""")
            finish(con,rid,len(rows));con.execute("COMMIT")
        except Exception: con.execute("ROLLBACK");raise
        print("@flight-run directory ok rows="+str(len(rows)),flush=True)
    except Exception as e:
        failure(con,rid,e);print("@flight-run directory failed",flush=True);raise SystemExit(1)
    con.close()
if __name__=="__main__": main()
