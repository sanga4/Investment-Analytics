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

import xml.etree.ElementTree as ET

FED_BASE="https://www.federalreserve.gov/data/yield-curve-tables/"
TREAS_BASE="https://home.treasury.gov"
def parsed_date(s):
    s=s.strip()
    for fmt in ("%Y-%m-%d","%m/%d/%Y","%d-%m-%Y","%m/%d/%y"):
        try: return datetime.strptime(s,fmt).date()
        except ValueError: pass
    raise ValueError("Unknown date format")

def csv_rows(body):
    lines=body.decode("utf-8-sig").splitlines()
    for i,line in enumerate(lines):
        if line.split(",")[0].strip().strip('"').lower()=="date":
            return csv.DictReader(lines[i:])
    raise ValueError("Missing CSV Date header")

def fed_rows(body,kind):
    prefixes=({"SVENY":("fed_nominal_zero","continuous_zero"),"SVENPY":("fed_nominal_par","coupon_equivalent"),"SVENF":("fed_nominal_instant_forward","continuous_forward")} if kind=="nominal" else {"TIPSY":("fed_real_zero","continuous_zero"),"TIPSPY":("fed_real_par","coupon_equivalent"),"TIPSF":("fed_real_instant_forward","continuous_forward"),"BKEVEN":("fed_inflation_compensation_zero","continuous_difference")})
    out=[]
    for row in csv_rows(body):
        d=parsed_date(row["Date"])
        for col,val in row.items():
            if not col: continue
            m=re.fullmatch(r"([A-Z]+)([0-9]{2})",col.strip())
            if m and m[1] in prefixes:
                curve,comp=prefixes[m[1]]; v=num(val)
                if v is not None: out.append((curve,d,int(m[2])*12,v,comp,"fed"))
    return out

def treasury_csv(body,kind):
    out=[]
    for row in csv_rows(body):
        d=parsed_date(row["Date"])
        for col,val in row.items():
            if not col: continue
            m=re.fullmatch(r"([0-9.]+)\s*(Mo|Yr)",col.strip(),re.I)
            if m:
                v=num(val)
                if v is not None: out.append(("treasury_"+kind+"_par",d,float(m[1])*(12 if m[2].lower()=="yr" else 1),v,"published_par","treasury"))
    return out

def treasury_xml(body,kind):
    root=ET.fromstring(body); out=[]
    for p in root.iter():
        if p.tag.split("}")[-1]!="properties": continue
        row={c.tag.split("}")[-1]:c.text for c in p}
        d=parsed_date(row["NEW_DATE"][:10])
        for k,v in row.items():
            m=re.fullmatch(r"(?:BC|TC)_([0-9]+(?:_[0-9]+)?)(MONTH|YEAR)",k)
            if m:
                value=num(v)
                if value is not None: out.append(("treasury_"+kind+"_par",d,float(m[1].replace("_","."))*(12 if m[2]=="YEAR" else 1),value,"published_par","treasury"))
    return out

def load(con,provider,dataset,url,parser):
    rid=start(con,provider,dataset)
    try:
        body=fetch(url); rows=parser(body)
        if not rows or len({(r[0],r[1],r[2],r[5]) for r in rows})!=len(rows): raise ValueError("Empty or duplicate curve keys")
        stage(con,"curve_stage",{"curve_id":"VARCHAR","observation_date":"DATE","tenor_months":"DECIMAL(6,2)","yield_pct":"DOUBLE","compounding":"VARCHAR","source":"VARCHAR"},rows)
        con.execute("BEGIN")
        try:
            archive(con,rid,provider,dataset,url,body)
            con.execute("""INSERT INTO market.curve_points(curve_id,observation_date,tenor_months,yield_pct,compounding,source,run_id) SELECT *,?::UUID FROM curve_stage
            ON CONFLICT DO UPDATE SET yield_pct=excluded.yield_pct,compounding=excluded.compounding,run_id=excluded.run_id,ingested_at=now()""",[rid])
            finish(con,rid,len(rows)); con.execute("COMMIT")
        except Exception: con.execute("ROLLBACK"); raise
        print(dataset,len(rows),min(r[1] for r in rows),max(r[1] for r in rows),flush=True)
        return len(rows)
    except Exception as exc:
        failure(con,rid,exc); return None

def main():
    con=db(); failed=[]
    mode=os.environ.get("MODE","all")
    jobs=[]
    if mode in ("all","fed"):
        jobs += [("fed","nominal",FED_BASE+"feds200628.csv",lambda b:fed_rows(b,"nominal")),("fed","real",FED_BASE+"feds200805.csv",lambda b:fed_rows(b,"real"))]
    if mode in ("all","treasury"):
        for kind,filename in [("nominal","yield-curve-rates-1990-2024.csv"),("real","par-real-yield-curve-rates-2003-2024.csv")]:
            jobs.append(("treasury",kind+"_archive",TREAS_BASE+"/system/files/276/"+filename,lambda b,k=kind:treasury_csv(b,k)))
            for year in range(2025,date.today().year+1):
                typ="daily_treasury_yield_curve" if kind=="nominal" else "daily_treasury_real_yield_curve"
                url=TREAS_BASE+"/resource-center/data-chart-center/interest-rates/pages/xml?"+urlencode({"data":typ,"field_tdr_date_value":year})
                jobs.append(("treasury",kind+"_"+str(year),url,lambda b,k=kind:treasury_xml(b,k)))
    for provider,dataset,url,parser in jobs:
        print("@flight-run "+provider+" running key="+dataset,flush=True)
        n=load(con,provider,dataset,url,parser)
        print("@flight-run "+provider+(" failed" if n is None else " ok rows="+str(n))+" key="+dataset,flush=True)
        if n is None: failed.append(dataset)
    con.close()
    if failed: raise SystemExit("Failed datasets: "+",".join(failed))
if __name__=="__main__": main()
