"""明示入力と未対応時の失敗を合成資料で検証する。実モデルは呼び出さない。"""
import importlib.util,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/'skills/cross-check/scripts'
sys.path.insert(0,str(SCRIPTS))
import collect_meta

class ExplicitInputTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
  for n,b in [('out','answer'),('err','session id: synthetic-session\n'),('prompt','synthetic')]:
   (self.root/n).write_text(b)
  self.args=collect_meta.parse(['--side','codex','--effort','medium','--exit-code','0','--timeout','5','--started-at','s','--ended-at','e','--elapsed','1','--prompt-file',str(self.root/'prompt'),'--cwd',str(self.root),'--out',str(self.root/'out'),'--err',str(self.root/'err'),'--raw',str(self.root/'raw'),'--meta',str(self.root/'meta')])
 def record(self,sid='synthetic-session',model='synthetic-model'):
  p=self.root/'record.jsonl';p.write_text('\n'.join(json.dumps(x) for x in [{'type':'session_meta','payload':{'id':sid}},{'type':'turn_context','payload':{'model':model,'effort':'medium'}}]));return p
 def test_default_never_discovers_matching_home_record(self):
  path=self.root/'home/.codex/sessions/2026/12/12/rollout-synthetic-session.jsonl';path.parent.mkdir(parents=True);path.write_bytes(self.record().read_bytes())
  with mock.patch.dict(os.environ,HOME=str(self.root/'home')):
   meta,code=collect_meta.collect(self.args)
  self.assertEqual((code,meta['status']),(4,'model_unverified'));self.assertNotIn('rollout_file',meta)
 def test_explicit_matching_record_and_exact_snapshot(self):
  self.args.codex_record=str(self.record());meta,code=collect_meta.collect(self.args)
  self.assertEqual((code,meta['model_observed'],meta['effort']),(0,'synthetic-model','medium'));self.assertEqual(len(meta['record_sha256']),64)
 def test_record_errors_fail_with_metadata(self):
  p=self.record()
  for mode in ['missing','wrong-session','malformed','wrong-shape','link']:
   with self.subTest(mode=mode):
    if mode=='missing':self.args.codex_record=str(self.root/'absent')
    elif mode=='wrong-session':self.args.codex_record=str(self.record('other'))
    elif mode=='malformed':p.write_text('not json');self.args.codex_record=str(p)
    elif mode=='wrong-shape':self.args.codex_record=str(self.record(model=True))
    else:
     link=self.root/'link';link.symlink_to(p);self.args.codex_record=str(link)
    meta,code=collect_meta.collect(self.args);self.assertEqual((code,meta['status']),(2,'record_unverified'))
 def test_validated_record_is_not_reopened(self):
  p=self.record();native=Path.read_bytes;reads=[]
  def read(path):
   raw=native(path)
   if path==p:
    reads.append(1);path.write_text('changed after capture')
   return raw
  self.args.codex_record=str(p)
  with mock.patch.object(Path,'read_bytes',read):meta,code=collect_meta.collect(self.args)
  self.assertEqual((code,meta['model_observed'],len(reads)),(0,'synthetic-model',1))
 def test_malformed_response_cli_keeps_meta_and_original_output(self):
  for content in [None,[{'type':'output_text','text':None}],[{'type':'output_text','text':7}]]:
   with self.subTest(content=content):
    record=self.record();record.write_text(record.read_text()+'\n'+json.dumps({'type':'response_item','payload':{'type':'message','role':'assistant','channel':'final','content':content}}))
    argv=[]
    for key in ['side','effort','exit_code','timeout','started_at','ended_at','elapsed','prompt_file','cwd','out','err','raw','meta']:
     argv += ['--'+key.replace('_','-'),str(getattr(self.args,key))]
    result=subprocess.run([sys.executable,'-B',str(SCRIPTS/'collect_meta.py'),*argv,'--codex-record',str(record)],capture_output=True,text=True)
    self.assertEqual(result.returncode,2,result.stderr);self.assertEqual(json.loads(Path(self.args.meta).read_text())['status'],'record_unverified');self.assertEqual(Path(self.args.out).read_text(),'answer')
 def test_record_failure_never_hides_cli_failure_or_timeout(self):
  self.args.codex_record=str(self.root/'absent')
  for code,timed,expected in [(9,False,9),(124,True,124)]:
   self.args.exit_code=code;self.args.timed_out=timed;meta,result=collect_meta.collect(self.args);self.assertEqual(result,expected)
 def test_no_auto_retry_for_requested_model_failure(self):
  binary=self.root/'bin';binary.mkdir();marker=self.root/'calls';cli=binary/'claude'
  env=dict(os.environ,HOME=str(self.root/'home'),PATH=str(binary)+os.pathsep+os.environ['PATH']);env.pop('CROSS_CHECK_HOOK_REPLY',None)
  quota={'type':'assistant','api_error':'usage_limit_reached','api_error_status':429,'api_error_origin':'first_party','is_api_error_message':True,'api_error_params':{'rate_limit_info':{'status':'rejected','rateLimitType':'seven_day','isUsingOverage':False}}}
  terminal={'type':'result','session_id':'synthetic-session','is_error':True,'result':'native failure','modelUsage':{}}
  cases=[('quota',quota),('credits',dict(quota,api_error='model_requires_usage_credits',api_error_params={})),('auth',dict(quota,api_error='authentication_failed')),('unknown-429',dict(quota,api_error='unknown')),('alias-conflict',dict(quota,api_error_kind='authentication_failed')),('missing-attestation',dict(quota,is_api_error_message=False)),('credits-unknown-param',dict(quota,api_error='model_requires_usage_credits',api_error_params={'unknown':True})),('spend-cap',dict(quota,api_error_params={'spend_cap':'reached'})),('consent',dict(quota,api_error_params={'consent_required':True})),('extra-usage',dict(quota,api_error_params={'rate_limit_info':{'status':'rejected','rateLimitType':'seven_day','isUsingOverage':True}})),('malformed-type',dict(quota,api_error_status='429')),('after-tool',quota),('missing-session',dict(quota,api_error='model_requires_usage_credits',api_error_params={})),('blank-session',dict(quota,api_error='model_requires_usage_credits',api_error_params={})),('session-conflict',quota),('unknown-rate-fields',quota),('empty-result-body',dict(quota,api_error='model_requires_usage_credits',api_error_params={})),('explicit-secondary',quota),('prompt-mutation',quota)]
  for index,(name,error) in enumerate(cases):
   with self.subTest(condition=name):
    if marker.exists():marker.unlink()
    (self.root/'prompt').write_text('synthetic')
    original_input=(self.root/'prompt').read_bytes()
    events=[error]
    final=dict(terminal)
    if name=='missing-session':final.pop('session_id')
    if name=='blank-session':final['session_id']=''
    if name=='empty-result-body':final.pop('result')
    if name=='session-conflict':events.insert(0,{'type':'system','session_id':'other-synthetic-session'})
    if name=='unknown-rate-fields':events.insert(0,{'type':'rate_limit_event','session_id':'synthetic-session','rate_limit_info':{'unknown':'synthetic'}})
    if name=='after-tool':events.insert(0,{'type':'assistant','message':{'content':[{'type':'tool_use','id':'synthetic','name':'Bash','input':{'command':'synthetic only'}}]}})
    raw='\n'.join(json.dumps(x) for x in [*events,final])+'\n'
    requested='synthetic-secondary' if name=='explicit-secondary' else 'synthetic-primary'
    mutation=f'Path({str(self.root/"prompt")!r}).write_text("later synthetic input")\n' if name=='prompt-mutation' else ''
    cli.write_text(f'#!{sys.executable}\nfrom pathlib import Path\nimport sys\np=Path({str(marker)!r});p.write_text(p.read_text()+"x" if p.exists() else "x")\nquestion=sys.stdin.read()\nPath({str(self.root/"received-input")!r}).write_text(question)\n{mutation}sys.stdout.write({raw!r})\nsys.stderr.write({("synthetic failure "+name)!r})\nsys.exit(1)\n');cli.chmod(0o755)
    folder=self.root/('evidence'+str(index));result=subprocess.run(['bash',str(SCRIPTS/'ask.sh'),'claude','--prompt-file',str(self.root/'prompt'),'--out-dir',str(folder),'--model',requested],env=env,capture_output=True,text=True)
    self.assertEqual(result.returncode,1,result.stderr);self.assertEqual(marker.read_text(),'x')
    meta=json.loads(Path(result.stdout.strip()).read_text());self.assertFalse(meta['approved_fallback']);self.assertEqual(meta['model_attempted'],requested);self.assertFalse(list(folder.glob('*.attempt-*')))
    self.assertEqual(Path(meta['raw']).read_bytes(),raw.encode());self.assertIn('synthetic failure '+name,Path(meta['err']).read_text());self.assertEqual(meta['cli_returncode'],1)
    import hashlib
    self.assertEqual((self.root/'received-input').read_bytes(),original_input)
    self.assertEqual(json.loads(meta['runner_result_raw'])['prompt_sha256'],hashlib.sha256(original_input).hexdigest())
    if not meta['claude_error']['valid']:
     self.assertFalse(meta['claude_error']['valid']);self.assertTrue(meta['claude_error']['schema_errors'])
    else:self.assertTrue(meta['claude_error']['is_error'])
 def test_single_runner_does_not_replace_failure_states_with_retry(self):
  from types import SimpleNamespace
  import run_cli
  states=[{'exit_code':1,'timeout':False,'launch_error':'synthetic'}, {'exit_code':124,'timeout':True}, {'exit_code':143,'timeout':False,'cancel_signal':15}, {'exit_code':1,'timeout':False,'cleanup_errors':['synthetic']}]
  args=SimpleNamespace(primary_model='synthetic-primary',fallback_model='synthetic-secondary')
  for state in states:
   with self.subTest(state=state),mock.patch.object(run_cli,'run_once',return_value=state) as once:
    self.assertIs(run_cli.run(args),state);once.assert_called_once_with(args)

if __name__=='__main__':unittest.main()
