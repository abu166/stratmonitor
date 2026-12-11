import math,re
from pathlib import Path
css=Path("static/dist/app.css").read_text()
def rgb(name):
 value = name if name.startswith('#') else re.search(r'--color-'+name+r':([^;}]+)',css)[1]
 if value.startswith("#"):
  components=[int(value[i:i+2],16)/255 for i in (1,3,5)]
  return [x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in components]
 L,C,H=(float(x) for x in re.findall(r"[0-9.]+",value))
 L/=100
 a,b=C*math.cos(math.radians(H)),C*math.sin(math.radians(H))
 l=(L+.3963377774*a+.2158037573*b)**3
 m=(L-.1055613458*a-.0638541728*b)**3
 s=(L-.0894841775*a-1.291485548*b)**3
 return [max(0,min(1,x)) for x in [4.0767416621*l-3.3077115913*m+.2309699292*s,-1.2684380046*l+2.6097574011*m-.3413193965*s,-.0041960863*l-.7034186147*m+1.707614701*s]]
def srgb(x):
 return 12.92*x if x<=.0031308 else 1.055*x**(1/2.4)-.055
def linear(x):
 return x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4
def lum(a):
 return sum(x*y for x,y in zip(a,[.2126,.7152,.0722]))
def ratio(f,b):
 lo,hi=sorted((lum(f),lum(b)))
 return (hi+.05)/(lo+.05)
pairs=[('navy','#ffffff'),('navy','slate-50'),('slate-100','navy'),('accent','#ffffff'),('accent','slate-50'),('accent','navy'),('emerald-800','emerald-100'),('amber-900','amber-100'),('sky-800','sky-100'),('rose-800','rose-100'),('slate-700','slate-100'),('slate-800','slate-100'),('slate-300','#ffffff'),('slate-400','#ffffff'),('#059669','#d97706'),('#059669','#ffffff'),('#d97706','#ffffff'),('#0284c7','#ffffff'),('#e11d48','#ffffff'),('#64748b','#ffffff')]
for f,b in pairs:
 print(f,b,f'{ratio(rgb(f),rgb(b)):.2f}:1')
composited=[linear(.55*srgb(x)+.45) for x in rgb('slate-400')]
print('slate-400/55 on white',ratio(composited,rgb('#ffffff')))
