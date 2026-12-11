from html.parser import HTMLParser
from pathlib import Path
from collections import Counter
class Scan(HTMLParser):
 def __init__(self):
  super().__init__()
  self.controls=[];self.labels=set();self.ids=Counter();self.headers=Counter();self.refs=[];self.under_label=0
 def handle_starttag(self,tag,attrs):
  a=dict(attrs)
  if a.get('id'): self.ids[a['id']]+=1
  if tag=='label':
   self.under_label+=1
   if a.get('for'): self.labels.add(a['for'])
  if tag in ('input','select','textarea') and a.get('type')!='hidden':
   self.controls.append((a,self.under_label))
  if tag=='th': self.headers[a.get('scope')]+=1
  if a.get('aria-describedby'): self.refs+=a['aria-describedby'].split()
 def handle_endtag(self,tag):
  if tag=='label': self.under_label-=1
n=0
for f in sorted(Path('.codex-out/r5-ux').glob('*.html')):
 s=Scan();s.feed(f.read_text())
 missing=[x.get('name') for x,inside in s.controls if not (inside or x.get('id') in s.labels or x.get('aria-label') or x.get('aria-labelledby'))]
 dup=[x for x,c in s.ids.items() if c>1]
 refs=[x for x in s.refs if not s.ids[x]]
 if missing or dup or refs or s.headers[None]:
  print(f.stem, 'unlabelled',missing,'dup IDs',dup,'unresolved aria-describedby',refs,'headers',s.headers)
 n+=len(s.controls)
print("Rendered labels scanned",n)
