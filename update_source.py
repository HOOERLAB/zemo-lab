import urllib.request,json,re
def get(u):
 req=urllib.request.Request(u,headers={'User-Agent':'HOOERLAB'})
 return json.load(urllib.request.urlopen(req,timeout=30))
cur=json.load(open('source.json'));apps=[];seen=set();sources=[]
for u in ['https://raw.githubusercontent.com/vaeann/AltSource/main/apps-all.json','https://kb01111.github.io/Sideload-Sources/source.json']:
 try: sources+=get(u).get('apps',[])
 except Exception as e: print(u,e)
for a in cur['apps'][:3]+sources:
 bid=a.get('bundleIdentifier')
 if bid and bid not in seen:
  seen.add(bid);apps.append(a)
cur['apps']=apps;cur['subtitle']=f"自己的软件源 · {len(apps)} 个精选 App"
open('source.json','w').write(json.dumps(cur,ensure_ascii=False,indent=2))
h=open('index.html').read();h=re.sub(r'\d+ 个精选 App',f'{len(apps)} 个精选 App',h);open('index.html','w').write(h)
print(len(apps))
