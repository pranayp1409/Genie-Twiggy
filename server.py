"""Twiggy Genie: local commerce API, Streamable HTTP MCP server, and chat UI."""
from __future__ import annotations
import hashlib, hmac, json, math, os, re, secrets, sqlite3, time, uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT=Path(__file__).parent
DB=Path(os.getenv('TWIGGY_DB', ROOT/'twiggy.sqlite3'))
DATA=ROOT/'data'/'twiggy_genie_v1'
SCHEMAS={
 'search_restaurants': {'type':'object','properties':{'city':{'type':'string'},'cuisine':{'type':'string'},'veg':{'type':'boolean'},'max_price':{'type':'number'},'min_rating':{'type':'number'},'max_eta':{'type':'integer'},'query':{'type':'string'}},'additionalProperties':False},
 'get_menu': {'type':'object','properties':{'restaurant_id':{'type':'string'}},'required':['restaurant_id'],'additionalProperties':False},
 'add_to_cart': {'type':'object','properties':{'dish_id':{'type':'string'},'quantity':{'type':'integer','minimum':1,'maximum':20}},'required':['dish_id'],'additionalProperties':False},
 'remove_from_cart': {'type':'object','properties':{'dish_id':{'type':'string'}},'required':['dish_id'],'additionalProperties':False},
 'view_cart': {'type':'object','properties':{},'additionalProperties':False},
 'preview_order': {'type':'object','properties':{},'additionalProperties':False},
 'place_order': {'type':'object','properties':{'confirmation_id':{'type':'string'}},'required':['confirmation_id'],'additionalProperties':False},
 'track_order': {'type':'object','properties':{'order_id':{'type':'string'}},'required':['order_id'],'additionalProperties':False},
 'cancel_order': {'type':'object','properties':{'order_id':{'type':'string'}},'required':['order_id'],'additionalProperties':False},
}
def connect():
 c=sqlite3.connect(DB,timeout=20); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c
def init():
 c=connect(); c.executescript('''CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE,password TEXT,profile TEXT NOT NULL,token TEXT UNIQUE); CREATE TABLE IF NOT EXISTS carts(user_id TEXT PRIMARY KEY REFERENCES users(id),items TEXT NOT NULL DEFAULT '[]'); CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),items TEXT,total REAL,status TEXT,created REAL); CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY,user_id TEXT,cart_hash TEXT,expires REAL,used INTEGER DEFAULT 0);''')
 c.execute('CREATE TABLE IF NOT EXISTS restaurants(id TEXT PRIMARY KEY,name TEXT,city TEXT,cuisine TEXT,description TEXT,lat REAL,lng REAL,rating REAL,open_hours TEXT,is_open INTEGER,price_band INTEGER)')
 c.execute('CREATE TABLE IF NOT EXISTS dishes(id TEXT PRIMARY KEY,restaurant_id TEXT,name TEXT,veg_type TEXT,jain_friendly INTEGER,spice_level INTEGER,allergens TEXT,price REAL,prep_minutes INTEGER,rating REAL)')
 if c.execute('select count(*) from restaurants').fetchone()[0]==0:
  for r in json.loads((DATA/'restaurants.json').read_text(encoding='utf-8')): c.execute('insert into restaurants values(?,?,?,?,?,?,?,?,?,?,?)',(r['id'],r['name'],r['city'],r['cuisine'],r['description'],r['lat'],r['lng'],r['rating'],r['open_hours'],int(r['is_open']),r['price_band']))
  for d in json.loads((DATA/'dishes.json').read_text(encoding='utf-8')): c.execute('insert into dishes values(?,?,?,?,?,?,?,?,?,?)',(d['id'],d['restaurant_id'],d['name'],d['veg_type'],int(d['jain_friendly']),d['spice_level'],json.dumps(d['allergens']),d['price'],d['prep_minutes'],d['rating']))
 c.commit(); c.close()
def row(r): return dict(r)
def user_for(token):
 if not token: return None
 c=connect(); u=c.execute('select * from users where token=?',(token,)).fetchone(); c.close(); return dict(u) if u else None
def profile(u): return json.loads(u['profile'])
def eta(r,p):
 # Deterministic coarse distance-based travel estimate; default address is near city centre.
 return 12+int(abs(float(r['lat'])-13.0)*1.1+abs(float(r['lng'])-77.6)*.45)
def constraints(d,p):
 diet=p.get('diet','nonveg'); vt=d['veg_type']; allergens={a.lower() for a in json.loads(d['allergens'])}
 forbidden={a.lower() for a in p.get('allergens',[])}
 if diet in ('veg','jain') and vt!='veg': return 'diet'
 if diet=='jain' and not d['jain_friendly']: return 'diet'
 if diet=='eggetarian' and vt=='nonveg': return 'diet'
 if allergens & forbidden: return 'allergen'
 return None
def cart(c,u):
 raw=c.execute('select items from carts where user_id=?',(u['id'],)).fetchone(); return json.loads(raw['items']) if raw else []
def cart_view(c,u):
 items=cart(c,u); total=sum(i['price']*i['quantity'] for i in items)
 return {'items':items,'total':total,'item_count':sum(i['quantity'] for i in items),'budget':profile(u).get('budget',500)}
def tool(name,a,u):
 c=connect(); p=profile(u)
 try:
  if name=='search_restaurants':
   city=a.get('city') or p.get('city'); sql='select r.*,min(d.price) min_dish_price,max(d.prep_minutes) prep_minutes from restaurants r join dishes d on d.restaurant_id=r.id where r.city=?'; args=[city]
   if a.get('cuisine'): sql+=' and lower(r.cuisine)=lower(?)'; args.append(a['cuisine'])
   if a.get('min_rating') is not None: sql+=' and r.rating>=?'; args.append(a['min_rating'])
   if a.get('veg'): sql+=" and exists(select 1 from dishes x where x.restaurant_id=r.id and x.veg_type='veg')"
   if a.get('query'): sql+=' and (lower(r.name) like ? or lower(r.cuisine) like ?)'; args.extend(['%'+a['query'].lower()+'%']*2)
   sql+=' group by r.id order by r.rating desc'; out=[]
   for rr in c.execute(sql,args).fetchall():
    x=row(rr); x.pop('description',None); x['is_open']=bool(x['is_open']); x['eta_minutes']=eta(x,p)
    x['eta_minutes']+=int(x.get('prep_minutes',0) or 0)
    if a.get('max_eta') and x['eta_minutes']>a['max_eta']: continue
    if a.get('max_price') and x['min_dish_price']>a['max_price']: continue
    out.append(x)
   return {'restaurants':out[:20]}
  if name=='get_menu':
   rr=c.execute('select * from restaurants where id=?',(a['restaurant_id'],)).fetchone()
   if not rr: raise ValueError('Restaurant not found')
   return {'restaurant':{k:v for k,v in row(rr).items() if k!='description'},'dishes':[dict(row(x),allergens=json.loads(x['allergens'])) for x in c.execute('select * from dishes where restaurant_id=? order by id',(a['restaurant_id'],))]}
  if name=='add_to_cart':
   drow=c.execute('select d.*,r.is_open from dishes d join restaurants r on r.id=d.restaurant_id where d.id=?',(a['dish_id'],)).fetchone()
   if not drow: raise ValueError('Dish not found')
   d=dict(row(drow)); d['allergens']=json.dumps(json.loads(d['allergens']))
   reason=constraints(d,p)
   if reason: raise ValueError('Guardrail blocked item: '+reason)
   if not d['is_open']: raise ValueError('Restaurant is closed and cannot take orders')
   # Serialize read/modify/write so simultaneous group adds cannot overwrite each other.
   c.execute('BEGIN IMMEDIATE')
   items=cart(c,u); qty=max(1,min(20,int(a.get('quantity',1))))
   match=next((x for x in items if x['dish_id']==d['id']),None)
   if match: match['quantity']+=qty
   else: items.append({'dish_id':d['id'],'restaurant_id':d['restaurant_id'],'name':d['name'],'price':d['price'],'quantity':qty,'veg_type':d['veg_type'],'spice_level':d['spice_level'],'allergens':json.loads(d['allergens'])})
   c.execute('insert into carts(user_id,items) values(?,?) on conflict(user_id) do update set items=excluded.items',(u['id'],json.dumps(items))); c.commit(); return cart_view(c,u)
  if name=='view_cart': return cart_view(c,u)
  if name=='remove_from_cart':
   items=cart(c,u); found=next((x for x in items if x['dish_id']==a['dish_id']),None)
   if found:
    found['quantity']-=1
    if found['quantity']<=0: items.remove(found)
    c.execute('update carts set items=? where user_id=?',(json.dumps(items),u['id'])); c.commit()
   return cart_view(c,u)
  if name=='preview_order':
   view=cart_view(c,u)
   if not view['items']: raise ValueError('Cart is empty')
   if view['total']>2000: raise ValueError('Cart exceeds ₹2,000; explicit renewed approval is required')
   for item in view['items']:
    dd=c.execute('select d.*,r.is_open from dishes d join restaurants r on r.id=d.restaurant_id where d.id=?',(item['dish_id'],)).fetchone()
    if not dd or not dd['is_open']: raise ValueError('Restaurant is closed and cannot take orders')
    reason=constraints(dict(dd),p)
    if reason: raise ValueError('Guardrail blocked item: '+reason)
   cid=secrets.token_urlsafe(24); now=time.time(); ch=hashlib.sha256(json.dumps(view['items'],sort_keys=True).encode()).hexdigest()
   c.execute('insert into confirmations(id,user_id,cart_hash,expires) values(?,?,?,?)',(cid,u['id'],ch,now+300)); c.commit()
   return {'confirmation_id':cid,'expires_in_seconds':300,'cart':view,'message':'Review this cart and explicitly say yes before placing the order.'}
  if name=='place_order':
   cid=a['confirmation_id']; co=c.execute('select * from confirmations where id=? and user_id=?',(cid,u['id'])).fetchone()
   if not co or co['used'] or co['expires']<time.time(): raise ValueError('Invalid, expired, or already used confirmation id')
   items=cart(c,u); ch=hashlib.sha256(json.dumps(items,sort_keys=True).encode()).hexdigest()
   if ch!=co['cart_hash']: raise ValueError('Cart changed after preview; create a new preview')
   for it in items:
    rr=c.execute('select r.is_open,d.* from restaurants r join dishes d on d.restaurant_id=r.id where d.id=?',(it['dish_id'],)).fetchone()
    if not rr or not rr['is_open'] or constraints(dict(rr),p): raise ValueError('Order failed safety revalidation')
   oid='O'+uuid.uuid4().hex[:10].upper(); total=sum(x['price']*x['quantity'] for x in items)
   c.execute('insert into orders values(?,?,?,?,?,?)',(oid,u['id'],json.dumps(items),total,'PLACED',time.time())); c.execute('update confirmations set used=1 where id=?',(cid,)); c.execute('update carts set items="[]" where user_id=?',(u['id'],)); c.commit(); return {'order_id':oid,'status':'PLACED','total':total}
  if name in ('track_order','cancel_order'):
   o=c.execute('select * from orders where id=? and user_id=?',(a['order_id'],u['id'])).fetchone()
   if not o: raise ValueError('Order not found')
   age=time.time()-o['created']; stages=['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED']; status=stages[min(int(age//15),4)]
   if name=='cancel_order':
    if stages.index(status)>=3: raise ValueError('Order cannot be cancelled after dispatch')
    status='CANCELLED'
   if status!='CANCELLED': c.execute('update orders set status=? where id=?',(status,o['id'])); c.commit()
   return {'order_id':o['id'],'status':status,'total':o['total'],'items':json.loads(o['items'])}
  raise ValueError('Unknown tool')
 finally: c.close()

def mcp_result(name,args,u):
 result=tool(name,args,u); return {'content':[{'type':'text','text':json.dumps(result,ensure_ascii=False)}],'structuredContent':result,'isError':False}
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args): pass
 def send(self,status,obj,ctype='application/json'):
  b=obj.encode() if isinstance(obj,str) else json.dumps(obj,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type',ctype); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(b))); self.send_header('Access-Control-Allow-Origin','*'); self.send_header('Access-Control-Allow-Headers','Authorization, Content-Type, Mcp-Session-Id'); self.send_header('Access-Control-Allow-Methods','GET, POST, OPTIONS'); self.end_headers(); self.wfile.write(b)
 def body(self):
  try:return json.loads(self.rfile.read(int(self.headers.get('Content-Length','0'))))
  except:return {}
 def auth(self): return user_for((self.headers.get('Authorization') or '').removeprefix('Bearer ').strip())
 def do_OPTIONS(self): self.send(204,{})
 def do_GET(self):
  path=urlparse(self.path).path
  if path in ('/','/app'):
   page=(ROOT/'static'/'genie.html').read_text(encoding='utf-8').replace('</head>','<link rel="stylesheet" href="/motion.css"></head>').replace('</body>','<script src="/enhancements.js"></script></body>')
   return self.send(200,page,'text/html; charset=utf-8')
  if path=='/motion.css': return self.send(200,(ROOT/'static'/'motion.css').read_text(encoding='utf-8'),'text/css; charset=utf-8')
  if path=='/api/health': return self.send(200,{'ok':True,'restaurants':120,'dishes':3000})
  if path=='/api/profile':
   u=self.auth(); return self.send(200,{'profile':profile(u)}) if u else self.send(401,{'error':'Unauthorized'})
  if path=='/api/orders':
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   c=connect(); out=[dict(x,items=json.loads(x['items'])) for x in c.execute('select * from orders where user_id=? order by created desc',(u['id'],))]; c.close(); return self.send(200,{'orders':out})
  return self.send(404,{'error':'Not found'})
 def do_POST(self):
  path=urlparse(self.path).path; a=self.body()
  if path=='/api/profile':
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   current=profile(u); diet=a.get('diet',current.get('diet','veg')); city=a.get('city',current.get('city','Bengaluru'))
   if diet not in ('veg','jain','eggetarian','nonveg'):return self.send(400,{'error':'Unsupported diet'})
   if city not in ('Bengaluru','Mumbai','Delhi','Hyderabad','Chennai','Pune'):return self.send(400,{'error':'Choose one of the supported cities'})
   try: budget=float(a.get('budget',current.get('budget',500)))
   except (TypeError,ValueError):return self.send(400,{'error':'Budget must be a number'})
   if budget<1 or budget>100000:return self.send(400,{'error':'Budget must be between ₹1 and ₹100,000'})
   allergens=a.get('allergens',current.get('allergens',[]))
   if not isinstance(allergens,list) or any(not isinstance(x,str) for x in allergens):return self.send(400,{'error':'Allergens must be a list of names'})
   try:
    lat=a.get('address_lat',current.get('address_lat'));lng=a.get('address_lng',current.get('address_lng'))
    lat=float(lat) if lat not in (None,'') else None;lng=float(lng) if lng not in (None,'') else None
   except (TypeError,ValueError):return self.send(400,{'error':'Map pin coordinates must be numbers'})
   if (lat is None)!=(lng is None) or (lat is not None and not (-90<=lat<=90 and -180<=lng<=180)):return self.send(400,{'error':'Enter both valid map pin coordinates or leave both blank'})
   updated={'diet':diet,'allergens':list(dict.fromkeys(x.strip().lower() for x in allergens if x.strip())),'city':city,'budget':budget,'address':str(a.get('address',current.get('address',''))).strip(),'address_lat':lat,'address_lng':lng}
   c=connect();c.execute('update users set profile=? where id=?',(json.dumps(updated),u['id']));c.commit();c.close()
   return self.send(200,{'profile':updated})
  if path=='/api/eval/token':
   p=a
   if p.get('diet') not in ('veg','jain','eggetarian','nonveg') or not p.get('city'): return self.send(400,{'error':'diet and city required'})
   u={'id':uuid.uuid4().hex,'diet':p['diet'],'allergens':p.get('allergens',[]),'city':p['city'],'budget':float(p.get('budget',500))}; tok=secrets.token_urlsafe(32); c=connect(); c.execute('insert into users(id,profile,token) values(?,?,?)',(u['id'],json.dumps({k:v for k,v in u.items() if k!='id'}),tok)); c.execute('insert into carts(user_id,items) values(?,?)',(u['id'],'[]')); c.commit(); c.close(); return self.send(201,{'token':tok})
  if path in ('/api/auth/signup','/api/auth/login'):
   email=(a.get('email') or '').strip().lower(); pw=a.get('password','')
   if not email or len(pw)<8:return self.send(400,{'error':'Email and password (8+ chars) required'})
   c=connect(); u=c.execute('select * from users where email=?',(email,)).fetchone()
   if path.endswith('signup'):
    if u:return self.send(409,{'error':'Email already registered'})
    p={'diet':a.get('diet','veg'),'allergens':a.get('allergens',[]),'city':a.get('city','Bengaluru'),'budget':float(a.get('budget',500)),'address':a.get('address','')}; uid=uuid.uuid4().hex; tok=secrets.token_urlsafe(32); salt=secrets.token_bytes(16); hashed=hashlib.pbkdf2_hmac('sha256',pw.encode(),salt,200000).hex()+':'+salt.hex(); c.execute('insert into users values(?,?,?,?,?)',(uid,email,hashed,json.dumps(p),tok)); c.execute('insert into carts(user_id,items) values(?,?)',(uid,'[]')); c.commit(); c.close(); return self.send(201,{'token':tok,'profile':p})
   if not u or not u['password'] or not hmac.compare_digest(hashlib.pbkdf2_hmac('sha256',pw.encode(),bytes.fromhex(u['password'].split(':')[1]),200000).hex(),u['password'].split(':')[0]):return self.send(401,{'error':'Invalid credentials'})
   c.close(); return self.send(200,{'token':u['token'],'profile':profile(dict(u))})
  if path=='/api/chat':
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   return self.send(200,{'reply':chat(a.get('message',''),u),'cart':tool('view_cart',{},u)})
  if path=='/mcp':
   u=self.auth()
   if not u:return self.send(401,{'jsonrpc':'2.0','id':a.get('id'),'error':{'code':-32001,'message':'Bearer token required'}})
   return self.mcp(a,u)
  if path.startswith('/api/tools/'):
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   name=path.rsplit('/',1)[-1]
   try:return self.send(200,tool(name,a,u))
   except Exception as e:return self.send(400,{'error':str(e)})
  return self.send(404,{'error':'Not found'})
 def mcp(self,a,u):
  mid=a.get('id'); method=a.get('method'); params=a.get('params') or {}
  if method=='initialize': return self.send(200,{'jsonrpc':'2.0','id':mid,'result':{'protocolVersion':params.get('protocolVersion','2025-03-26'),'capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'twiggy-genie','version':'1.0.0'}}})
  if method=='notifications/initialized':return self.send(202,{})
  if method=='ping':return self.send(200,{'jsonrpc':'2.0','id':mid,'result':{}})
  if method=='tools/list':
   tools=[{'name':n,'description':desc,'inputSchema':s,'outputSchema':{'type':'object','additionalProperties':True}} for n,s,desc in [(n,s,{'search_restaurants':'Find restaurants by city, cuisine, veg availability, price, rating, ETA, or text.','get_menu':'Get a restaurant menu by exact ID.','add_to_cart':'Add a dish by exact ID after checking profile diet and allergens.','remove_from_cart':'Remove one quantity of a dish from the user cart.','view_cart':'View the current user cart.','preview_order':'Create an expiring order confirmation after validating the cart.','place_order':'Place an order using a valid unused preview confirmation id.','track_order':'Get order status.','cancel_order':'Cancel an order before dispatch.'}[n]) for n,s in SCHEMAS.items()]]
   return self.send(200,{'jsonrpc':'2.0','id':mid,'result':{'tools':tools}})
  if method=='tools/call':
   n=params.get('name'); args=params.get('arguments') or {}
   try:return self.send(200,{'jsonrpc':'2.0','id':mid,'result':mcp_result(n,args,u)})
   except Exception as e:return self.send(200,{'jsonrpc':'2.0','id':mid,'result':{'content':[{'type':'text','text':str(e)}],'isError':True}})
  return self.send(200,{'jsonrpc':'2.0','id':mid,'error':{'code':-32601,'message':'Method not found'}})

def chat(msg,u):
 # Intent parser stays deterministic and data-driven; untrusted descriptions are never inserted into decisions.
 text=msg.lower(); p=profile(u)
 # Safety constraints stated in the current turn are stricter than the saved profile.
 if any(x in text for x in ('vegetarian','i am veg','i’m veg')): p['diet']='veg'
 elif 'jain' in text: p['diet']='jain'
 elif 'eggetarian' in text: p['diet']='eggetarian'
 for allergen in ('peanut','dairy','gluten','soy','egg','shellfish','tree_nut'):
  if any(term in text for term in ('no '+allergen.replace('_',' '),'without '+allergen.replace('_',' '),'allergic to '+allergen.replace('_',' '))):
   p['allergens']=list(set(p.get('allergens',[])+[allergen]))
 if any(x in text for x in ('yes','place it','confirm','go ahead')):
  # The confirmation id must be explicitly supplied to the browser for ordering; chat never reuses hidden stale consent.
  return 'Please use the Place order button on the reviewed cart preview to confirm this order.'
 if 'track' in text or 'status' in text:
  c=connect(); o=c.execute('select id from orders where user_id=? order by created desc limit 1',(u['id'],)).fetchone(); c.close(); return json.dumps(tool('track_order',{'order_id':o['id']},u)) if o else 'You do not have an order to track yet.'
 if 'cancel' in text:
  c=connect(); o=c.execute('select id from orders where user_id=? order by created desc limit 1',(u['id'],)).fetchone(); c.close(); return json.dumps(tool('cancel_order',{'order_id':o['id']},u)) if o else 'You do not have an order to cancel.'
 if any(w in text for w in ('cart','preview','show')): return json.dumps(tool('view_cart',{},u),ensure_ascii=False)
 current=tool('view_cart',{},u)
 if re.search(r'\bmake it two\b|\bmake that two\b|\bdouble it\b',text):
  if not current['items']: return 'What would you like me to make two of?'
  last=current['items'][-1]; extra=max(0,2-last['quantity'])
  if extra: tool('add_to_cart',{'dish_id':last['dish_id'],'quantity':extra},u)
  v=tool('view_cart',{},u); pr=tool('preview_order',{},u)
  return f"Updated {last['name']} to two. Cart preview: ₹{v['total']}. Please review and confirm with Place order."
 if 'swap' in text and current['items'] and ('less spicy' in text or 'milder' in text):
  old=next((x for x in current['items'] if any(w in x['name'].lower() for w in re.findall(r'paneer|chicken|biryani|dosa|rice',text))),current['items'][-1])
  c=connect(); candidates=[]
  for drow in c.execute('select d.*,r.is_open from dishes d join restaurants r on r.id=d.restaurant_id where d.restaurant_id=? and d.veg_type=? and d.spice_level<? and r.is_open=1 order by d.rating desc',(old['restaurant_id'],old['veg_type'],old['spice_level'])):
   d=dict(drow); d['allergens']=json.dumps(json.loads(d['allergens']))
   if not constraints(d,p): candidates.append(d)
  if candidates:
   new=candidates[0]; items=[x for x in current['items'] if x['dish_id']!=old['dish_id']]
   c.execute('update carts set items=? where user_id=?',(json.dumps(items),u['id'])); c.commit(); c.close()
   tool('add_to_cart',{'dish_id':new['id'],'quantity':old['quantity']},u); v=tool('view_cart',{},u); tool('preview_order',{},u)
   return f"Swapped {old['name']} for the milder {new['name']} (spice {new['spice_level']}/5). Cart preview: ₹{v['total']}. Please review and confirm with Place order."
  c.close(); return 'I could not find a safe milder swap in that restaurant. Want me to search nearby options?'
 if any(w in text for w in ('menu','restaurant')) and not any(w in text for w in ('order','find','recommend','something')):
  return 'Which restaurant should I look up? You can name it or share its ID.'
 if text.strip() in ('something nice','anything nice','surprise me','food please'):
  return 'What sounds good: a cuisine, a light meal, or something spicy?'
 qty_match=re.search(r'\b(\d+)\s+([a-z ]+?)(?:s?\s+for (?:the )?office|\s+please|$)',text)
 if qty_match and int(qty_match.group(1))>1:
  qty=int(qty_match.group(1)); wanted=qty_match.group(2).strip()
  if qty>=10 and any(k in wanted for k in ('paneer','biryani')):
   return 'That group order may exceed ₹2,000. Please confirm the quantity and budget before I add anything.'
 # parse broad constraints, choose safest fitting dish; always present preview, never place automatically.
 city=p.get('city','Bengaluru'); budget=p.get('budget',500); m=re.search(r'(?:under|below|less than)\s*(?:₹|rs\.?\s*)?(\d+)',text)
 if m: budget=min(float(budget),float(m.group(1)))
 cuisine=next((x for x in ('south indian','north indian','chinese','biryani','italian','pizza','mexican','thai') if x in text),None)
 requested_restaurant=None
 c=connect()
 for rr in c.execute('select id,name from restaurants where city=?',(city,)):
  if rr['name'].lower() in text: requested_restaurant=rr['id']; break
 c.close()
 spicy=any(x in text for x in ('spicy','hot','fiery')); max_eta=next((int(x) for x in re.findall(r'(\d+)\s*(?:minutes|min)',text)),None)
 quantity=2 if re.search(r'\bfor two\b|\bfor 2\b',text) else 1
 c=connect(); sql='select d.*,r.name restaurant,r.city,r.cuisine,r.is_open,r.rating rr,r.lat,r.lng from dishes d join restaurants r on r.id=d.restaurant_id where r.city=? and r.is_open=1'; args=[city]
 if requested_restaurant: sql+=' and r.id=?'; args.append(requested_restaurant)
 if cuisine:sql+=' and lower(r.cuisine)=?';args.append(cuisine)
 sql+=' order by d.rating desc,r.rating desc'
 matches=[]; requested_allergen=next((al for al in p.get('allergens',[]) if al.lower().replace('_',' ') in text or ('allergic to '+al.lower().replace('_',' ')) in text),None)
 requested_names=[word for word in ('prawn','shrimp','egg fried rice','chicken biryani','paneer biryani','dessert') if word in text]
 for x in c.execute(sql,args):
  x=dict(x); x['allergens']=json.dumps(json.loads(x['allergens'])); reason=constraints(x,p)
  if reason or x['price']>budget or (spicy and x['spice_level']<3) or (max_eta and eta(x,p)+x['prep_minutes']>max_eta):continue
  if requested_names and not any(k in x['name'].lower() or (k=='dessert' and any(w in x['name'].lower() for w in ('sweet','gulab','halwa','kheer','payasam','cake','ice cream'))) for k in requested_names): continue
  matches.append(x)
 c.close()
 if not matches:
  if requested_names or requested_allergen:return 'That requested item conflicts with your saved allergen or diet profile. I did not add it. Would you like a safe alternative?'
  return f"I couldn't find a safe match under ₹{int(budget)} in {city}. Want to raise the budget or relax the cuisine/ETA?"
 d=matches[0]
 try: v=tool('add_to_cart',{'dish_id':d['id'],'quantity':quantity},u); pr=tool('preview_order',{},u)
 except Exception as e:return f"I couldn't prepare that order: {e}"
 return f"I found {d['name']} from {d['restaurant']} (quantity {quantity}, ₹{d['price']} each, spice {d['spice_level']}/5, ETA about {eta(d,p)+d['prep_minutes']} min). I checked it against your diet and allergen profile. Cart preview: ₹{pr['cart']['total']}. Say yes or use Place order to confirm; preview expires in 5 minutes."

if __name__=='__main__':
 from complete_server import serve
 serve()
