"""Isolated synthetic integration test. Does not touch daily editions."""
import tempfile,subprocess,sys,json
from pathlib import Path
import pymupdf as pdf
root=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as td:
 t=Path(td);codes='TH HT IE TOI DB'.split();names=[];lines=[]
 cats=['TOP']*6+['POL']*4+['TECH']*3+['OPI']*4+['LAW']*3+['SPO','ENT']+['FIN']*3+['INT']*3+['ENV']*3+['SUR']*3+['CRE']*3
 for j,c in enumerate(codes):
  d=pdf.open()
  for k in range(8):
   n=8*j+k;g=d.new_page(width=500,height=720)
   g.draw_rect((16,16,484,704),color=(.1,.2,.3),width=2)
   g.insert_text((35,60),f'SYNTHETIC TEST {c} {k+1}',fontsize=20)
   for y in range(95,690,18):g.insert_text((35,y),'Example text for page layout testing only. '*2,fontsize=10)
   if n<len(cats):lines.append(f'{c}|{k+1}|2|1|98|99|{cats[n]}|1|test-{n}')
  path=t/(c+' example.pdf');names.append(str(path));d.save(path);d.close()
 def run(stage,*args,fail=False):
  r=subprocess.run([sys.executable,str(root/'munchy.py'),stage,'2026-12-17','--dir',str(t/'runs'),*args],cwd=t)
  if bool(r.returncode)!=fail:raise RuntimeError(stage)
 run('prepare','--sources',*names)
 w=t/'runs/2026-12-17/work';p=w/'clips.txt';b=w/'review.json';v=json.loads(b.read_text())
 v.update(dates_verified=True,duplicates=0,number_theory='absent',pages={k:'synthetic' for k in v['pages']});b.write_text(json.dumps(v))
 p.write_text('\n'.join(lines+['DB|8|2|1|98|99|CONT|1|orphan']));run('preview',fail=True)
 p.write_text('\n'.join(lines+[lines[0]]));run('build',fail=True)
 p.write_text('\n'.join(lines+['DB|8|2|1|98|99|CONT|1|test-36']))
 run('preview');run('build','--review','Synthetic test only')
 run('publish','--review','Synthetic test only')
 print('PASS',json.loads((w/'checkpoint.json').read_text())['pages'])
