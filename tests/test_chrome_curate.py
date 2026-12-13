"""Chromeの静的分析を合成入力で検証する。ブラウザや実プロファイルには接続しない。"""
import json,subprocess,sys,tempfile,unittest
from pathlib import Path

SCRIPT=Path(__file__).resolve().parents[1]/'skills/chrome-curate/scripts/analyze.py'

class ChromeAnalysisTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
 def call(self,*args):return subprocess.run([sys.executable,'-B',str(SCRIPT),*map(str,args)],capture_output=True,text=True)
 def file(self,name,value):
  p=self.root/name;p.write_text(json.dumps(value));return p
 def tabs(self):return [{'id':i,'url':'https://example.test/item','windowId':1,'index':i-1,'groupId':-1,'pinned':False,'active':False,'status':'complete'} for i in (1,2)]
 def test_functionally_distinct_urls_are_not_collapsed(self):
  r=self.call('normalize','https://example.test/?view=one','https://example.test/?view=two');self.assertEqual(r.returncode,0,r.stderr)
  rows=json.loads(r.stdout)['result'];self.assertNotEqual(rows[0]['exact_key'],rows[1]['exact_key'])
 def test_unknown_safety_and_duplicate_tabs_never_authorize_closure(self):
  p=self.file('tabs.json',{'tabs':self.tabs()});r=self.call('tabs','--input',p,'--output-dir',self.root/'out');self.assertEqual(r.returncode,0,r.stdout)
  rows=json.loads((self.root/'out/analysis.json').read_text())['tabs'];self.assertTrue(all(x['decision']=='retain_for_review' and len(x['exact_duplicate_ids'])==2 for x in rows))
 def test_checked_safe_tab_is_only_a_review_candidate(self):
  rows=self.tabs();rows[0]['safety']={'checked':True,**{k:False for k in ('unsaved','editing','running','other_agent')}}
  p=self.file('tabs.json',{'tabs':rows});r=self.call('tabs','--input',p,'--output-dir',self.root/'out');self.assertEqual(r.returncode,0)
  out=json.loads((self.root/'out/analysis.json').read_text())['tabs'];self.assertEqual(out[0]['decision'],'review_eligible_not_authorized');self.assertEqual(out[1]['decision'],'retain_for_review')
 def test_unrequested_removal_and_empty_collection_fail(self):
  before=self.file('before.json',{'tabs':self.tabs()});after=self.file('after.json',{'tabs':self.tabs()[:1]});r=self.call('compare-tabs','--before',before,'--after',after);self.assertEqual(r.returncode,1);self.assertEqual(json.loads(r.stdout)['result']['unrequested_removed_ids'],['2'])
  empty=self.file('empty.json',{'tabs':[]});r=self.call('tabs','--input',empty,'--output-dir',self.root/'out');self.assertEqual(r.returncode,2)
 def test_malformed_safety_returns_structured_failure(self):
  for index,safety in enumerate([None,[],"not-an-object"]):
   with self.subTest(safety=safety):
    rows=self.tabs();rows[0]['safety']=safety;p=self.file('tabs.json',{'tabs':rows});r=self.call('tabs','--input',p,'--output-dir',self.root/('out'+str(index)))
    self.assertEqual(r.returncode,2);self.assertEqual(json.loads(r.stdout)['status'],'failed');self.assertFalse(r.stderr)
 def test_bookmarks_roundtrip_and_original_input_preserved(self):
  p=self.file('bookmarks.json',{'roots':{'bookmark_bar':{'name':'Bar','children':[{'name':'Item','url':'https://example.test/?view=one'}]},'other':{'name':'Other','children':[]}}});before=p.read_bytes();r=self.call('export-bookmarks','--input',p,'--output-dir',self.root/'out');self.assertEqual(r.returncode,0,r.stdout);self.assertEqual(p.read_bytes(),before)
  self.assertTrue(list((self.root/'out').glob('*.html')))

if __name__=='__main__':unittest.main()
