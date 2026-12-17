import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "scripts"))
import sheet_bridge as bridge


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "plan.json"
        self.cfg = {"site":"https://demo.example.org", "daily":1, "keywords":[], "publish_mode":"draft_only"}
        self.save()
        self.key = bridge.intake_id("demo","ＡＢＣ　 傘")
        self.spec = {"site_state":"稼働", "formula_free":True, "intent_checked":True,
                     "token":"a"*32,"readback":"a"*32,"row":["demo","abc傘",True,"受付済",self.key]}

    def save(self):
        self.path.write_text(json.dumps({"sites":{"店舗":self.cfg}}),encoding="utf-8")

    def test_atomic_claim(self):
        a,b = bridge.claim(), bridge.claim()
        self.assertNotEqual(a["token"],b["token"])
        self.assertEqual(a["requests"][0]["addSheet"]["properties"]["title"],"AIO_WRITER")
        self.assertEqual(a["sheetId"],a["requests"][1]["updateCells"]["start"]["sheetId"])

    def test_import_once(self):
        before = list(bridge.report(self.root))[0]
        self.assertEqual(before[1],"未接続")
        self.assertEqual(bridge.enqueue(self.root,self.spec)["status"],"取込済")
        self.assertEqual(bridge.enqueue(self.root,self.spec)["status"],"取込済")
        c=json.loads(self.path.read_bytes())["sites"]["店舗"]
        self.assertEqual(c["keywords"],["abc傘"])
        self.assertEqual(c["publish_mode"],"draft_only")
        self.assertFalse(list(self.root.glob("*/job.json")))

    def test_fail_closed(self):
        orig=self.path.read_bytes()
        for change in [{"readback":"b"*32},{"intent_checked":False},{"site_state":"本人待ち"},{"formula_free":False},
                       {"row":["demo","abc傘",False,"受付済",self.key]},
                       {"row":["demo","別の語",True,"受付済",self.key]}]:
            with self.assertRaises(ValueError):
                bridge.enqueue(self.root,dict(self.spec,**change))
        self.assertEqual(self.path.read_bytes(),orig)
        for word in ["=HYPERLINK(1)","＃\n改行","＠式","実行して"]:
            with self.assertRaises(ValueError):
                bridge.intake_id("demo",word)
        self.cfg["paused"]=True
        self.save()
        with self.assertRaises(ValueError):
            bridge.enqueue(self.root,self.spec)

    def test_dropped_or_published_is_not_recreated(self):
        d=self.root/"sample"
        d.mkdir()
        j={"job_id":d.name,"keyword":"ＡＢＣ  傘","floor_id":"店舗","stage":"research","state":"held","hold_kind":"dropped"}
        for stage,state in [("research","held"),("done","done")]:
            j.update(stage=stage,state=state)
            (d/"job.json").write_text(json.dumps(j),encoding="utf-8")
            self.assertEqual(bridge.enqueue(self.root,self.spec)["status"],"重複")
        self.assertEqual(json.loads(self.path.read_bytes())["sites"]["店舗"],self.cfg)
