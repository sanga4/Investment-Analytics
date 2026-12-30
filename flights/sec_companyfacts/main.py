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

ENDPOINT="https://data.sec.gov/api/xbrl/companyfacts/CIK"
def ingest(con,agent,cik):
    rid=start(con,"sec",cik)
    try:
        url=ENDPOINT+cik+".json"; body=fetch(url,agent)
        p=json.loads(body)
        if str(p["cik"]).zfill(10)!=cik: raise ValueError("CIK mismatch")
        rows={}
        for taxonomy,concepts in p["facts"].items():
            for tag,concept in concepts.items():
                for unit,items in concept["units"].items():
                    for x in items:
                        if not all(x.get(k) for k in ("end","filed","accn")): continue
                        v=num(x.get("val"))
                        if v is None: continue
                        r=(cik,taxonomy,tag,unit,x.get("start") or "instant",date.fromisoformat(x["end"]),x["accn"],date.fromisoformat(x["filed"]),x.get("form"),x.get("fy"),x.get("fp"),x.get("frame"),v)
                        fk=hashlib.sha256(json.dumps(r,default=str,separators=(",",":")).encode()).hexdigest()
                        rows[fk]=r+(fk,)
        if not rows: raise ValueError("Empty facts")
        cols={"cik":"VARCHAR","taxonomy":"VARCHAR","tag":"VARCHAR","unit":"VARCHAR","period_start_key":"VARCHAR","period_end":"DATE","accession":"VARCHAR","filed_date":"DATE","form":"VARCHAR","fiscal_year":"INTEGER","fiscal_period":"VARCHAR","frame":"VARCHAR","value":"DOUBLE","fact_key":"VARCHAR"}
        stage(con,"sec_stage",cols,rows.values())
        con.execute("BEGIN")
        try:
            archive(con,rid,"sec",cik,url,body)
            con.execute("INSERT INTO reference.sec_issuers(cik,issuer_id,name) VALUES (?,md5(?)::UUID,?) ON CONFLICT (cik) DO UPDATE SET name=excluded.name,updated_at=now()",[cik,"sec:cik:"+cik,p["entityName"]])
            con.execute("INSERT INTO market.sec_xbrl_facts("+",".join(cols)+",run_id) SELECT *,?::UUID FROM sec_stage ON CONFLICT DO NOTHING",[rid])
            finish(con,rid,len(rows));con.execute("COMMIT")
        except Exception: con.execute("ROLLBACK");raise
        print(cik,len(rows),flush=True);return len(rows)
    except Exception as e: failure(con,rid,e);return None
def main():
    agent=os.environ.get("sec_contact_SEC_USER_AGENT","")
    if not agent or "@" not in agent: raise SystemExit("Set SEC user agent with organization/name and contact email in sec_contact secret")
    con=db(); selected=os.environ.get("ONLY_CIK","")
    universe=con.execute("SELECT cik FROM reference.sec_universe WHERE enabled ORDER BY cik").fetchall()
    if selected: universe=[r for r in universe if r[0] in selected.split(",")]
    if not universe: raise SystemExit("No CIKs")
    total=0; failed=[]
    print("@flight-run facts running",flush=True)
    for (cik,) in universe:
        n=ingest(con,agent,cik)
        if n is None: failed.append(cik)
        else: total+=n
        time.sleep(.5)
    con.close()
    if failed:
        print("@flight-run facts failed",flush=True);raise SystemExit("Failed CIKs: "+",".join(failed))
    print("@flight-run facts ok rows="+str(total)+" effect=table:terminal.market.sec_xbrl_facts",flush=True)
if __name__=="__main__": main()
