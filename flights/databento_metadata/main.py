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


BASE="https://hist.databento.com/v0/"
def metadata(key,method,params=None):
    # Only allow free metadata endpoints, never timeseries or batch.
    if method not in ("list_datasets","list_schemas","get_dataset_range","get_cost"): raise ValueError("Metadata only")
    token=base64.b64encode((key+":").encode()).decode()
    req=Request(BASE+"metadata."+method+("?" + urlencode(params) if params else ""),headers={"Authorization":"Basic "+token,"User-Agent":"Investment Analytics Research"})
    try:
        with urlopen(req,timeout=60) as response: return json.load(response)
    except HTTPError as exc: raise RuntimeError("HTTP "+str(exc.code)) from None
    except (URLError,TimeoutError): raise RuntimeError("Network error") from None
def main():
    key=os.environ["databento_credentials_DATABENTO_API_KEY"]
    con=db()
    print("@flight-run meta running",flush=True)
    try:
        datasets=metadata(key,"list_datasets")
        if "GLBX.MDP3" not in datasets: raise ValueError("CME dataset not listed")
        schemas=metadata(key,"list_schemas",{"dataset":"GLBX.MDP3"})
        bounds=metadata(key,"get_dataset_range",{"dataset":"GLBX.MDP3"})
        con.execute("INSERT INTO ops.provider_probes(provider_id,dataset,status,detail) VALUES ('databento','GLBX.MDP3','success',?)",[json.dumps({"dataset_count":len(datasets),"schemas":schemas,"range":bounds},default=str)])
        print("Authenticated; GLBX.MDP3 schemas:",schemas,flush=True)
        print("@flight-run meta ok",flush=True)
    except Exception as exc:
        print("@flight-run meta failed",flush=True)
        raise SystemExit(str(exc) if type(exc) is RuntimeError else type(exc).__name__) from None
    print("@flight-run quote running",flush=True)
    failed=[]
    roots="ZT.FUT,ZF.FUT,ZN.FUT,TN.FUT,ZB.FUT,UB.FUT,SR3.FUT,ES.FUT,NQ.FUT,RTY.FUT,CL.FUT,NG.FUT,GC.FUT,SI.FUT,HG.FUT,6E.FUT,6J.FUT,6B.FUT"
    for schema in ("ohlcv-1d","statistics","definition"):
        try:
            params={"dataset":"GLBX.MDP3","symbols":roots,"stype_in":"parent","schema":schema,"start":"2017-01-01","end":"2026-12-29"}
            cost=float(metadata(key,"get_cost",params))
            if not math.isfinite(cost) or cost<0: raise ValueError("Invalid quote")
            con.execute("INSERT INTO ops.futures_cost_estimates(dataset,symbols,schema_name,start_date,end_date,estimated_usd) VALUES (?,?,?,?,?,?)",["GLBX.MDP3",roots,schema,"2017-01-01","2026-12-29",cost])
            print(schema,"estimated USD",cost,flush=True)
        except Exception as exc:
            failed.append(schema)
            print(schema,str(exc) if type(exc) is RuntimeError else type(exc).__name__,flush=True)
    con.close()
    if failed:
        print("@flight-run quote failed",flush=True);raise SystemExit("Failed estimates: "+",".join(failed))
    print("@flight-run quote ok rows=3",flush=True)
if __name__=="__main__": main()
