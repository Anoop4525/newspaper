"""Local, network-free newspaper assembly. See START_HERE.md."""
import sys, subprocess, json, hashlib, datetime, argparse, shutil, csv, re
from pathlib import Path
import pymupdf as pdf
from PIL import Image,ImageDraw
root=Path(__file__).resolve().parent
codes='TH HT IE TOI DB'.split()
cats='TOP POL TECH OPI LAW SPO ENT FIN INT ENV SUR CRE'.split()
def require(ok,msg):
 if not ok: raise SystemExit(msg)
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def save(p,obj):p.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding='utf8')
def read(p):return json.loads(p.read_text(encoding='utf8'))
ap=argparse.ArgumentParser()
ap.add_argument('action',choices=['prepare','preview','build','publish'])
ap.add_argument('date',type=datetime.date.fromisoformat)
ap.add_argument('--dir',type=Path,default=Path('editions'))
ap.add_argument('--sources',nargs=5,metavar='PDF',type=Path)
ap.add_argument('--review',help='Actual visual QA and source checks performed')
a=ap.parse_args();day=a.date;home=a.dir.resolve()/day.isoformat();src=home/'input';w=home/'work'
for p in [src,w]:p.mkdir(parents=True,exist_ok=True)
state=w/'checkpoint.json';clips=w/'clips.txt';book=w/'review.json';meta=w/'sources.json'
def run(name,*args):subprocess.run([sys.executable,'-X','utf8',str(root/'scripts'/(name+'.py')),'--src',str(src),'--work',str(w),*args],check=True)
if a.sources:
 require(a.action=='prepare','Use --sources with prepare only.')
 for c,p in zip(codes,a.sources):
  q=src/(c+'.pdf');require(p.is_file(),str(p))
  if q.exists():require(sha(p)==sha(q),'Source changed. Start with a fresh --dir.')
  else:shutil.copyfile(p,q)
files={c:src/(c+'.pdf') for c in codes}
require(all(p.exists() for p in files.values()),'Need TH HT IE TOI DB in this order. See START_HERE.md.')
finger={c:sha(p) for c,p in files.items()}
require(len(set(finger.values()))==5,'Duplicate input file')
if meta.exists():require(read(meta)['hashes']==finger,'Source changed. Start with a fresh --dir.')
def mark(stage,**kw):
 save(state,dict(date=str(day),stage=stage,sources=finger,clips=sha(clips) if clips.exists() else None,**kw))
 print(stage,home)
if a.action=='prepare':
 if meta.exists():print('Reusing',meta);sys.exit()
 pages={};ledger={};hits=[]
 for c,p in files.items():
  with pdf.open(p) as d:
   require(not d.needs_pass and len(d)>0,c+' locked or empty');pages[c]=len(d)
   for j,g in enumerate(d):
    key=f'{c}-{j+1}';ledger[key]=''
    if j%12==0:sheet=Image.new('RGB',(880,1320),'white')
    z=min(216/g.rect.width,308/g.rect.height);m=g.get_pixmap(matrix=pdf.Matrix(z,z))
    x=j%4*220;y=j%12//4*330
    sheet.paste(Image.frombytes('RGB',(m.width,m.height),m.samples),(x,y+17));ImageDraw.Draw(sheet).text((x+2,y),key,fill='black')
    if j%12==11 or j==len(d)-1:sheet.save(w/f'{c}-{j//12+1:02}.jpg',quality=84)
    txt=g.get_text()
    if c=='HT' and 'numbertheory' in ''.join(txt.lower().split()):hits.append(j+1)
    (w/(key+'.txt')).write_text(txt,encoding='utf8')
 save(meta,dict(hashes=finger,pages=pages,ht_text_hits=hits))
 if not book.exists():save(book,dict(dates_verified=False,number_theory='pending',duplicates=None,pages=ledger,notes=''))
 if not clips.exists():clips.touch()
 print(pages,'HT text hints',hits);mark('prepared');sys.exit()
require(meta.exists(),'Run prepare first.')
data=read(meta);rows=[];seen=set();regions=set();jumps=[]
for line in clips.read_text(encoding='utf-8-sig').splitlines():
 if not line.strip() or line.startswith('#'):continue
 c,n,x,y,r,b,k,priority,h=line.split('|',8);n=int(n);x,y,r,b=map(float,(x,y,r,b))
 require(c in codes and 1<=n<=data['pages'][c] and 0<=x<r<=100 and 0<=y<b<=100 and k in cats+['CONT'] and priority in ['1','2','3'] and h.strip(),'Invalid row '+line)
 box=(c,n,x,y,r,b);require(box not in regions,'Repeated region '+line);regions.add(box)
 if k=='CONT':jumps.append((c,h))
 else:
  require(h.casefold().strip() not in seen,'Duplicate event key '+h);seen.add(h.casefold().strip());rows.append((c,n,k,h))
require(rows and all(any(c==s and h==t for s,_,_,t in rows) for c,h in jumps),'Missing clips or unmatched continuation')
date=day.strftime('%d %B %Y')
if a.action=='preview':
 run('build','--date',date,'--qa',','.join(codes));mark('preview');sys.exit()
v=read(book)
require(v['dates_verified'] is True and type(v['duplicates'])==int and v['duplicates']>=0 and all(v['pages'].get(f'{c}-{n}','').strip() for c in codes for n in range(1,data['pages'][c]+1)),'Finish review.json page ledger, dates and duplicate count.')
nt=v['number_theory']
require(nt in ('absent','ad-only') or (type(nt)==int and any(c=='HT' and n==nt and 'number theory' in h.lower() for c,n,k,h in rows)),'Check Number Theory status and selected HT page.')
if a.action=='build':
 require(a.review,'Supply --review with actual crop review notes.')
 mark('crops_reviewed',review=a.review)
 run('build','--date',date);mark('draft',review=a.review,draft=sha(w/'draft.pdf'),inventory=sha(w/'inventory.json'),ledger=sha(book));sys.exit()
s=read(state)
require(a.review and s['stage']=='draft' and s['clips']==sha(clips) and s['ledger']==sha(book) and s['draft']==sha(w/'draft.pdf') and s['inventory']==sha(w/'inventory.json'),'Need reviewed current draft and --review notes.')
i=read(w/'inventory.json');items=i['inventory'];require(len(items)==len(rows) and not i['removed_space'],'Missing selected clips')
out=home/('Munchy News - '+day.strftime('%d %b %Y')+'.pdf');temp=w/'verified.pdf'
with pdf.open(w/'draft.pdf') as d:
 d.subset_fonts();d.save(temp,garbage=4,deflate=True,deflate_fonts=True)
with pdf.open(temp) as d:
 require(30<=len(d)<=60 and len(d)==i['total'],'Page count')
 starts=list(i['catfirst'].values())
 require([l['page']+1 for l in d[0].get_links()]==starts and [t[2] for t in d.get_toc()]==[1]+starts,'Index or bookmarks')
 for j,g in enumerate(d):
  links=g.get_links();require(all(l['kind']==pdf.LINK_GOTO and 0<=l['page']<len(d) for l in links),'Unexpected link')
  if not j:continue
  require(any(l['page']==0 for l in links),'Missing index return')
  group=[t for t in items if t['out_page']==j+1];require(group,'Empty page')
  rects=[];text=g.get_text()
  for t in group:
   r=pdf.Rect(t['rect']);require(t['id'] in text and g.rect.contains(r) and not any((r&z).get_area()>1 for z in rects),'Placement '+t['id']);rects.append(r)
  g.get_pixmap(matrix=pdf.Matrix(.2,.2))
 for name,limit in [('Entertainment',1),('Sports',2)]:require(len({t['out_page'] for t in items if t['cat']==name})<=limit,'Shorten '+name)
 require('CRE' not in i['catfirst'] or list(i['catfirst'])[-1]=='CRE','Section order')
 if out.exists() and sha(out)!=sha(temp):shutil.copyfile(out,w/('previous-'+sha(out)[:12]+'.pdf'))
 count=len(d)
temp.replace(out)
mark('main_pdf_ready',output=out.name,pages=count,articles=len(items),size=out.stat().st_size,sha256=sha(out),crop_review=s['review'],final_review=a.review)
print(out,count,len(items))
