import os, csv, io, re, json, gzip, base64, hashlib, math, time, uuid, tempfile
from datetime import date, datetime
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
import duckdb

def fetch(url, agent="Investment Analytics Research"):
    attempts = min(4, max(1, int(os.environ.get("EODHD_MAX_ATTEMPTS", "4"))))
    for attempt in range(attempts):
        try:
            with urlopen(Request(url, headers={"User-Agent":agent}), timeout=90) as r:
                return r.read()
        except HTTPError as e:
            if e.code not in (429,500,502,503,504) or attempt==attempts-1:
                raise RuntimeError("HTTP "+str(e.code)) from None
        except (URLError,TimeoutError):
            if attempt==attempts-1: raise RuntimeError("Network failure") from None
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


from datetime import timedelta
ENDPOINT="https://eodhd.com/api/eod/"
def ingest(con,key,symbol,iid):
    rid=start(con,"eodhd",symbol)
    try:
        provider_symbol=symbol+".US"
        safe_url=ENDPOINT+provider_symbol+"?"+urlencode({"from":str(date.today()-timedelta(days=364)),"to":str(date.today()),"period":"d","fmt":"json"})
        body=fetch(safe_url+"&"+urlencode({"api_token":key}))
        payload=json.loads(body)
        if not isinstance(payload,list) or not payload: raise ValueError("Expected nonempty OHLCV list")
        rows=[]
        for x in payload:
            d=date.fromisoformat(x["date"]); o,h,l,c,a,v=[num(x.get(k)) for k in ("open","high","low","close","adjusted_close","volume")]
            if None in (o,h,l,c,a) or min(o,h,l,c,a)<=0 or h<max(o,l,c) or l>min(o,h,c) or (v is not None and v<0) or d>date.today(): raise ValueError("Invalid OHLCV")
            rows.append((d,o,h,l,c,a,v))
        if len({r[0] for r in rows})!=len(rows): raise ValueError("Duplicate dates")
        cols={"trade_date":"DATE","open":"DOUBLE","high":"DOUBLE","low":"DOUBLE","close":"DOUBLE","adjusted_close":"DOUBLE","volume":"DOUBLE"}
        stage(con,"eod_stage",cols,rows)
        con.execute("BEGIN")
        try:
            archive(con,rid,"eodhd",provider_symbol,safe_url,body)
            con.execute("INSERT INTO reference.identifier_map(instrument_id,provider_id,provider_identifier) VALUES (?,'eodhd',?) ON CONFLICT DO NOTHING",[iid,provider_symbol])
            con.execute("""INSERT INTO market.prices_daily(instrument_id,trade_date,source,open,high,low,close,adjusted_close,volume,currency)
              SELECT ?::UUID,trade_date,'eodhd',open,high,low,close,adjusted_close,volume,'USD' FROM eod_stage
              ON CONFLICT DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,adjusted_close=excluded.adjusted_close,volume=excluded.volume,ingested_at=now()""",[iid])
            finish(con,rid,len(rows))
            con.execute("INSERT INTO ops.provider_probes(provider_id,dataset,status,detail) VALUES ('eodhd',?,'success',?)",[provider_symbol,str(len(rows))+" rows"])
            con.execute("COMMIT")
        except Exception: con.execute("ROLLBACK");raise
        print(provider_symbol,len(rows),min(r[0] for r in rows),max(r[0] for r in rows),flush=True);return len(rows)
    except Exception as exc: failure(con,rid,exc);return None
def main():
    key=os.environ["eodhd_credentials_EODHD_API_KEY"]
    con=db(); selected=os.environ["SYMBOLS"].split(",")
    if not 1<=len(selected)<=5 or len(set(selected))!=len(selected): raise SystemExit("Pilot restricted to five distinct symbols")
    universe=con.execute("SELECT symbol,instrument_id FROM reference.instruments WHERE country='US' AND currency='USD'").fetchall()
    matches=[(s,i) for s,i in universe if s in selected]
    if len(matches)!=len(selected): raise SystemExit("Unknown or ambiguous symbol")
    total=0; failed=[]
    print("@flight-run prices running",flush=True)
    for s,i in matches:
        n=ingest(con,key,s,i)
        if n is None: failed.append(s)
        else: total+=n
        time.sleep(.5)
    con.close()
    if failed: print("@flight-run prices failed",flush=True);raise SystemExit("Failed symbols: "+",".join(failed))
    print("@flight-run prices ok rows="+str(total)+" effect=table:terminal.market.prices_daily",flush=True)
if __name__=="__main__": main()
