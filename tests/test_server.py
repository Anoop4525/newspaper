import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as pdf

import editor
import server


def message(**more):
    return dict(chat={"type":"private","id":42}, date=1797480000, **{"from":{"id":42}}, **more)


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "2026-12-17"
        self.calls = []
        def api(method,**kw):
            self.calls.append(method)
            if method == "getFile":
                return {"file_path":str(self.root / (kw["file_id"]+".pdf"))}
            if method == "sendDocument":
                self.assertTrue(kw["files"]["document"][1].read(4)==b"%PDF")
        for p in (patch.dict(os.environ,OWNER_ID="42"),patch.object(server,"ROOT",self.root),
                  patch.object(server,"TELEGRAM",self.root),patch.object(server,"api",api)):
            p.start()
            self.addCleanup(p.stop)
        server.handle(message(text="/date 2026-12-17"))

    def test_owner(self):
        m=message(text="/status")
        m["from"]["id"]=999
        server.handle(m)
        m["chat"]["type"]="group"
        m["from"]["id"]=42
        server.handle(m)
        self.assertEqual(self.calls,["sendMessage"])

    def test_names(self):
        for name,code in zip(["The Hindu","Hindustan Times","IE Delhi","Delhi_TOI_17","Dainik Bhaskar"],server.CODES):
            self.assertEqual(server.paper(name+".pdf",""),code)
        with self.assertRaises(server.Problem):
            server.paper("unknown.pdf","")

    def test_vision_cache(self):
        with patch.dict(os.environ,VISION_MODEL="mock",VISION_URL="http://localhost/test",MAX_EDITION_CALLS="1"),patch("editor.requests.post") as post:
            post.return_value.json.return_value={"choices":[{"message":{"content":'{"ok":true}'}}]}
            ask=editor.Vision(self.root/"cache")
            for _ in range(2):
                self.assertTrue(ask("test",[],lambda r:r["ok"])["ok"])
            self.assertEqual(post.call_count,1)
            with self.assertRaises(editor.Review):
                ask("other",[],lambda r:True)

    def test_delivery_failure(self):
        with patch("editor.produce"),patch("server.send",side_effect=OSError):
            server.work(self.home)
        self.assertEqual(server.status(self.home),"delivery_failed")

    def test_full_pipeline(self):
        for code in server.CODES:
            d=pdf.open()
            for i in range(7):
                g=d.new_page(width=500,height=710)
                g.draw_rect((15,15,485,695),color=(0,0,0))
                g.insert_text((30,55),f"{code} News {i}    17 December 2026",fontsize=18)
                for y in range(90,670,22):
                    g.insert_text((30,y),"Synthetic article text for regression testing. "*2,fontsize=9)
            d.save(self.root/(code+".pdf"))
            d.close()
            server.handle(message(document={"file_name":"upload.pdf","file_id":code},caption=code))
            self.assertEqual(server.status(self.home),"queued" if code=="DB" else "waiting")
        def mock(prompt,images,validator):
            if prompt.startswith("Examine"):
                key=prompt.split()[1]
                nt=key=="HT-2"
                obj=dict(date="2026-12-17",edition="Delhi",nt="column" if nt else "absent",
                         stories=[dict(kind="number" if nt else "single",cat="POL",title=key,box=[1,1,99,99])])
            elif prompt.startswith("Choose"):
                cats=["TOP","POL","TECH","OPI","LAW","SPO","ENT","FIN","SUR","INT","ENV","CRE"]+["POL"]*23
                obj=dict(items=[[j+1,c] for j,c in enumerate(cats)],duplicates=0)
            else:
                obj={"ok":True}
            self.assertTrue(validator(obj))
            return obj
        real=editor.produce
        def exercise(home):
            try:
                real(home,mock)
            except Exception:
                import traceback
                traceback.print_exc()
                for f in home.rglob("error.log"):
                    print(f.read_text())
                raise
        with patch("editor.produce",side_effect=exercise):
            server.work(self.home)
        self.assertEqual(server.status(self.home),"done")
        server.handle(message(text="/pdf"))
        self.assertEqual(self.calls.count("sendDocument"),2)
        with pdf.open(next(self.home.glob("Munchy*.pdf"))) as d:
            self.assertTrue(30<=len(d)<=60)
            self.assertEqual(len(d[0].get_links()),12)
            print("Synthetic delivery:",len(d),"pages")
