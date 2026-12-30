"""Synthetic-only research tests. No provider or warehouse credentials."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch

import duckdb
import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from portable_runner import initialize
from research.queries import QUERIES, frame
from research.analytics import common_price_index
import sync_research_snapshot as syncer

class ResearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "synthetic.duckdb"
        cls.end = date.today()
        cls.start = cls.end - timedelta(days=366)
        initialize(str(cls.db))
        with duckdb.connect(str(cls.db)) as c:
            c.execute("""INSERT INTO market.macro_observations(series_id, observation_date,vintage_date,value,source)
                SELECT series_id, current_date-n::INTEGER, current_date, 2+sin(n/10.0), 'fred_snapshot'
                FROM reference.series_catalog CROSS JOIN range(370) t(n) WHERE enabled""")
            c.execute("""INSERT INTO market.curve_points(curve_id,observation_date,tenor_months,yield_pct,compounding,source)
                SELECT 'fed_nominal_zero',current_date-n::INTEGER,tenor,2+tenor/100.0+n/100.0,'continuous_zero','synthetic'
                FROM range(40) t(n) CROSS JOIN (VALUES(12),(24),(60),(120),(360)) v(tenor)""")
            c.execute("""INSERT INTO market.alfred_observations(series_id,observation_date,realtime_start,realtime_end,value)
                SELECT series_id,current_date-30,current_date-20,DATE '9999-12-31',2.5 FROM reference.series_catalog WHERE vintage_tracking""")
            c.execute("""INSERT INTO market.prices_daily(instrument_id,trade_date,source,close,adjusted_close,currency)
                SELECT instrument_id,current_date-n::INTEGER,'eodhd',100+n/10.0+sin(n/4.0),100+n/10.0+sin(n/4.0),'USD'
                FROM reference.instruments CROSS JOIN range(100) t(n) WHERE symbol IN ('SPY','HYG','LQD','TLT','QQQ')""")
            c.execute("INSERT INTO reference.sec_issuers(cik,issuer_id,name) VALUES ('0000000001',uuid(),'Synthetic Issuer')")
            c.execute("INSERT INTO reference.sec_universe(cik,symbol) VALUES ('0000000001','TEST') ON CONFLICT DO NOTHING")
            c.execute("INSERT INTO reference.sec_ticker_directory(cik,symbol,name) VALUES ('0000000001','TEST','Synthetic Issuer')")
            c.execute("""INSERT INTO market.sec_xbrl_facts(cik,taxonomy,tag,unit,period_start_key,period_end,accession,filed_date,form,value,fact_key)
                SELECT '0000000001','us-gaap',tag,'USD',
                CASE WHEN metric_type='instant' THEN 'instant' ELSE cast((current_date-380) AS VARCHAR) END,
                current_date-16,'synthetic-1',current_date-1,'10-K',1000+priority,tag
                FROM reference.sec_metric_map""")
            c.execute("INSERT INTO ops.ingestion_runs(run_id,provider_id,dataset,status,finished_at,rows_written) VALUES (uuid(),'fred','synthetic','success',now(),5)")
    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
    def test_every_query_binds(self):
        a,b=self.start,self.end
        args={"monitor":(["US_10Y"],b),"macro_history":("US_10Y",a,b),
              "vintage_history":(b,"US_CPI",a,b),"inflation":(a,b),
              "credit":(["US_HY_OAS"],a,b),"credit_relative":(a,b),"rates":(a,b),
              "curve":("fed_nominal_zero","synthetic","continuous_zero",b),
              "forward":("fed_nominal_zero",b),"discount":("fed_nominal_zero",b),
              "prices":(["SPY"],a,b),"relative_prices":(["SPY"],a,b),
              "issuer_search":("TEST","TEST","TEST"),
              "issuer_annual":("0000000001",a,b),"issuer_ttm":("0000000001",a,b),
              "issuer_balance":("0000000001",a,b),"issuer_asof":(b,"0000000001",a,b)}
        for name in QUERIES:
            with self.subTest(name=name):
                self.assertIsInstance(frame(self.db,name,args.get(name,())),pd.DataFrame)
    def test_index_uses_shared_dates(self):
        d=pd.DataFrame({"symbol":["A","A","A","B","B"],"trade_date":[1,2,3,2,3],"adjusted_close":[5,10,15,20,10]})
        out=common_price_index(d,["A","B"])
        self.assertEqual(out.index.tolist(),[2,3])
        self.assertEqual(out["A"].tolist(),[100,150])
        self.assertEqual(out["B"].tolist(),[100,50])
    def test_app_pages(self):
        with patch.dict(os.environ,{"RESEARCH_DB":str(self.db)}):
            app=AppTest.from_file(str(ROOT/"research"/"app.py"),default_timeout=45).run()
            for page in ["Market monitor","Credit","Rates & curves","Macro & FX","Cross-asset","Issuer research","Data monitor"]:
                with self.subTest(page=page):
                    app.sidebar.radio[0].set_value(page).run()
                    self.assertFalse(app.exception)
                    self.assertFalse(app.error)
                    self.assertTrue(app.title)
    def test_read_only(self):
        with self.assertRaises(ValueError):
            frame(self.db,"DROP TABLE market.prices_daily")
    def test_snapshot_sync_and_checksum(self):
        import shutil
        from unittest.mock import Mock
        dest=Path(self.tmp.name)/"synced.duckdb"
        s3=Mock()
        metadata={"ContentLength":self.db.stat().st_size,"Metadata":{"sha256":syncer.sha(self.db)},"ETag":"synthetic"}
        s3.head_object.return_value=metadata
        s3.download_file.side_effect=lambda bucket,key,path:shutil.copyfile(self.db,path)
        with patch.object(syncer,"DEST",dest),patch.object(syncer,"client",return_value=s3),patch.object(syncer,"settings"),patch.dict(os.environ,{"R2_BUCKET":"synthetic"}):
            syncer.sync()
            self.assertEqual(syncer.sha(dest),syncer.sha(self.db))
            self.assertFalse(s3.upload_file.called)
            metadata["Metadata"]["sha256"]="0"*64
            with self.assertRaises(RuntimeError):
                syncer.sync()
            self.assertEqual(syncer.sha(dest),syncer.sha(self.db))

if __name__ == "__main__":
    unittest.main()
