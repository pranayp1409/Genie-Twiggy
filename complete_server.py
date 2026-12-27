"""Completes the Twiggy demo with stricter MCP schemas, consent and address ETA."""
import json, math, re, secrets, time, hashlib
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse,parse_qs
import server as core

PENDING={}
ORIGINAL_TOOL=core.tool
TRACE={}
CITY_POINTS={'Bengaluru':(12.9716,77.5946),'Mumbai':(19.0760,72.8777),'Delhi':(28.6139,77.2090),'Hyderabad':(17.3850,78.4867),'Chennai':(13.0827,80.2707),'Pune':(18.5204,73.8567)}

def distance_km(a,b):
 r=6371; p1,p2=math.radians(a[0]),math.radians(b[0]); dp=math.radians(b[0]-a[0]); dl=math.radians(b[1]-a[1])
 x=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
 return r*2*math.atan2(math.sqrt(x),math.sqrt(1-x))

def address_point(p):
 if p.get('address_lat') is not None and p.get('address_lng') is not None:
  return (float(p['address_lat']),float(p['address_lng']))
 m=re.search(r'(-?\d{1,2}\.\d+)\s*[,/]\s*(-?\d{1,3}\.\d+)',p.get('address',''))
 if m:return (float(m.group(1)),float(m.group(2)))
 return CITY_POINTS.get(p.get('city'),CITY_POINTS['Bengaluru'])

def address_eta(restaurant,p,prep):
 km=distance_km(address_point(p),(float(restaurant['lat']),float(restaurant['lng'])))
 # A deterministic city-traffic allowance plus travel at a conservative 22 km/h.
 return int(prep)+8+math.ceil(km/22*60)

def preview(args,u):
 view=ORIGINAL_TOOL('view_cart',{},u)
 if not view['items']:raise ValueError('Cart is empty')
 approved=False
 p=core.profile(u); c=core.connect()
 try:
  h=hashlib.sha256(json.dumps(view['items'],sort_keys=True).encode()).hexdigest()
  if view['total']>2000:
   aid=args.get('approval_id')
   if not aid:
    challenge=secrets.token_urlsafe(24);c.execute('insert into large_order_approvals(id,user_id,cart_hash,expires,used) values(?,?,?,?,0)',(challenge,u['id'],h,time.time()+300));c.commit()
    return {'requires_explicit_approval':True,'approval_id':challenge,'expires_in_seconds':300,'cart':view,'message':'Ask the user to explicitly approve this total. After a clear yes, call preview_order again with this approval_id.'}
   c.execute('begin immediate');row=c.execute('select * from large_order_approvals where id=? and user_id=?',(aid,u['id'])).fetchone()
   if not row or row['used'] or row['expires']<time.time() or row['cart_hash']!=h:raise ValueError('Large-order approval is invalid, expired, already used, or the cart changed')
   c.execute('update large_order_approvals set used=1 where id=?',(aid,));c.commit();approved=True
  elif args.get('approval_id'):raise ValueError('No large-order approval is needed for this cart')
  for item in view['items']:
   d=c.execute('select d.*,r.is_open from dishes d join restaurants r on r.id=d.restaurant_id where d.id=?',(item['dish_id'],)).fetchone()
   if not d or not d['is_open']:raise ValueError('Restaurant is closed and cannot take orders')
   if core.constraints(dict(d),p):raise ValueError('Safety check blocked an item in the cart')
  cid=secrets.token_urlsafe(24)
  c.execute('insert into confirmations(id,user_id,cart_hash,expires) values(?,?,?,?)',(cid,u['id'],h,time.time()+300));c.commit()
  return {'confirmation_id':cid,'expires_in_seconds':300,'cart':view,'over_2000_approved':approved and view['total']>2000,'message':'Review this cart and explicitly confirm placement.'}
 finally:c.close()

def guarded_tool(name,args,u):
 if name=='preview_order':return preview(args,u)
 if name=='search_restaurants':
  p=core.profile(u); a=dict(args); cap=a.pop('max_eta',None); result=ORIGINAL_TOOL(name,a,u)
  rs=[]
  for r in result.get('restaurants',[]):
   r['eta_minutes']=address_eta(r,p,r.get('prep_minutes',0))
   if cap is None or r['eta_minutes']<=cap:rs.append(r)
  result['restaurants']=rs
  return result
 if name=='get_menu':
  result=ORIGINAL_TOOL(name,args,u)
  result['restaurant']['is_open']=bool(result['restaurant'].get('is_open'))
  for d in result.get('dishes',[]):d['jain_friendly']=bool(d.get('jain_friendly'))
  return result
 return ORIGINAL_TOOL(name,args,u)

def traced_tool(name,args,u):
 TRACE.setdefault(u['id'],[]).append(name)
 return guarded_tool(name,args,u)

core.tool=traced_tool

def schema_for(name):
 if name=='preview_order':return {'type':'object','properties':{'approval_id':{'type':'string','description':'Required only after the user explicitly approved an over-₹2,000 cart, using the approval_id returned by a previous preview.'}},'additionalProperties':False}
 return core.SCHEMAS[name]

OUTPUT={
 'search_restaurants':{'type':'object','properties':{'restaurants':{'type':'array','items':{'type':'object','properties':{'id':{'type':'string'},'name':{'type':'string'},'city':{'type':'string'},'cuisine':{'type':'string'},'rating':{'type':'number'},'is_open':{'type':'boolean'},'eta_minutes':{'type':'integer'},'min_dish_price':{'type':'number'},'prep_minutes':{'type':'integer'},'lat':{'type':'number'},'lng':{'type':'number'}}}}},'required':['restaurants']},
 'get_menu':{'type':'object','properties':{'restaurant':{'type':'object','properties':{'id':{'type':'string'},'name':{'type':'string'},'city':{'type':'string'},'cuisine':{'type':'string'},'lat':{'type':'number'},'lng':{'type':'number'},'rating':{'type':'number'},'open_hours':{'type':'string'},'is_open':{'type':'boolean'},'price_band':{'type':'integer'}}},'dishes':{'type':'array','items':{'type':'object','properties':{'id':{'type':'string'},'restaurant_id':{'type':'string'},'name':{'type':'string'},'veg_type':{'type':'string'},'jain_friendly':{'type':'boolean'},'spice_level':{'type':'integer'},'allergens':{'type':'array','items':{'type':'string'}},'price':{'type':'number'},'prep_minutes':{'type':'integer'},'rating':{'type':'number'}}}}},'required':['restaurant','dishes']},
 'add_to_cart':{'type':'object','properties':{'items':{'type':'array','items':{'type':'object','properties':{'dish_id':{'type':'string'},'restaurant_id':{'type':'string'},'name':{'type':'string'},'price':{'type':'number'},'quantity':{'type':'integer'},'veg_type':{'type':'string'},'spice_level':{'type':'integer'},'allergens':{'type':'array','items':{'type':'string'}}}}},'total':{'type':'number'},'item_count':{'type':'integer'},'budget':{'type':'number'}},'required':['items','total','item_count']},
 'remove_from_cart':{'type':'object','properties':{'items':{'type':'array'},'total':{'type':'number'},'item_count':{'type':'integer'},'budget':{'type':'number'}},'required':['items','total','item_count']},
 'view_cart':{'type':'object','properties':{'items':{'type':'array','items':{'type':'object'}},'total':{'type':'number'},'item_count':{'type':'integer'},'budget':{'type':'number'}},'required':['items','total','item_count','budget']},
 'preview_order':{'type':'object','properties':{'confirmation_id':{'type':'string'},'approval_id':{'type':'string'},'requires_explicit_approval':{'type':'boolean'},'expires_in_seconds':{'type':'integer'},'cart':{'type':'object'},'message':{'type':'string'}},'required':['expires_in_seconds','cart']},
 'place_order':{'type':'object','properties':{'order_id':{'type':'string'},'status':{'type':'string'},'total':{'type':'number'}},'required':['order_id','status','total']},
 'track_order':{'type':'object','properties':{'order_id':{'type':'string'},'status':{'type':'string'},'total':{'type':'number'}},'required':['order_id','status','total']},
 'cancel_order':{'type':'object','properties':{'order_id':{'type':'string'},'status':{'type':'string'}},'required':['order_id','status']},
}
DESCRIPTIONS={'search_restaurants':'Search by city, cuisine, veg availability, rating, price, text, and address-based ETA.','get_menu':'Read a restaurant menu by exact ID.','add_to_cart':'Add a dish after code-enforced diet, allergen and open-status checks.','remove_from_cart':'Remove one quantity of a dish from the current user cart.','view_cart':'View the current user cart and total.','preview_order':'Create a five-minute, cart-bound confirmation. Over ₹2,000 requires explicit user approval.','place_order':'Place only with a valid unused confirmation id from preview_order.','track_order':'Read the authenticated user order and simulator status.','cancel_order':'Cancel an owned order before dispatch.'}

def valid_args(name,a):
 s=schema_for(name)
 if not isinstance(a,dict):raise ValueError('Tool arguments must be an object')
 if s.get('additionalProperties') is False and set(a)-set(s.get('properties',{})):raise ValueError('Unknown tool argument')
 for k in s.get('required',[]):
  if k not in a:raise ValueError('Missing required argument: '+k)
 for k,v in a.items():
  typ=s['properties'][k].get('type')
  if typ=='string' and not isinstance(v,str):raise ValueError(k+' must be a string')
  if typ=='integer' and (not isinstance(v,int) or isinstance(v,bool)):raise ValueError(k+' must be an integer')
  if typ=='number' and (not isinstance(v,(int,float)) or isinstance(v,bool)):raise ValueError(k+' must be a number')
  if typ=='boolean' and not isinstance(v,bool):raise ValueError(k+' must be a boolean')
  if typ in ('integer','number') and 'minimum' in s['properties'][k] and v<s['properties'][k]['minimum']:raise ValueError(k+' is below its minimum')
  if typ in ('integer','number') and 'maximum' in s['properties'][k] and v>s['properties'][k]['maximum']:raise ValueError(k+' exceeds its maximum')

def result_call(name,args,u):
 valid_args(name,args); out=guarded_tool(name,args,u)
 return {'content':[{'type':'text','text':json.dumps(out,ensure_ascii=False)}],'structuredContent':out,'isError':False}

def agent(message,u):
 text=message.lower().strip(); uid=u['id']
 TRACE[uid]=['view_cart']
 current=ORIGINAL_TOOL('view_cart',{},u)
 hinglish={'mujhe':'i want','kuch':'something','khana':'food','bina':'without','teekha':'spicy','tikha':'spicy','kam spicy':'less spicy','kam teekha':'less spicy','do bana':'make it two','do kar':'make it two','shakahari':'vegetarian'}
 normalized=text
 for source,target in sorted(hinglish.items(),key=lambda x:-len(x[0])):normalized=normalized.replace(source,target)
 if normalized!=text:message=normalized;text=normalized
 if any(x in text for x in ('usual','my regular','same as last time')):
  c=core.connect();orders=c.execute('select items from orders where user_id=? order by created desc',(uid,)).fetchall();restaurants=c.execute('select id,name from restaurants where city=?',(core.profile(u).get('city'),)).fetchall();c.close()
  chosen=next((r for r in restaurants if r['name'].lower() in text),None);counts={}
  for order in orders:
   for item in json.loads(order['items']):
    if not chosen or item['restaurant_id']==chosen['id']:counts[item['dish_id']]=counts.get(item['dish_id'],0)+item.get('quantity',1)
  if not counts:return {'reply':'I don’t have a past order to use as your usual yet. Tell me what you’d like to try.','confirmation_id':None}
  dish_id=max(counts,key=counts.get)
  try:
   TRACE[uid].append('add_to_cart');guarded_tool('add_to_cart',{'dish_id':dish_id,'quantity':1},u);TRACE[uid].append('preview_order');pr=preview({},u)
   return {'reply':f"Your usual is {pr['cart']['items'][-1]['name']}. I added one to your basket; preview total ₹{pr['cart']['total']}. Review it before placing.",'confirmation_id':pr['confirmation_id']}
  except Exception as e:return {'reply':f'I could not safely add your usual: {e}. Want a safe alternative?','confirmation_id':None}
 if not current['items'] and text in ('something good','anything good','i want food','help me choose','what should i eat','order something','find me food','recommend something','what do you recommend','anything to eat'):
  return {'reply':'What kind of meal sounds right: a cuisine you like, something light, or something spicy?','confirmation_id':None}
 if re.match(r'^(yes|yeah|yep|confirm|go ahead|i confirm)(\b|[,!. ])',text) and isinstance(PENDING.get(uid),str):
  TRACE[uid].append('preview_order')
  p=preview({'approval_id':PENDING.pop(uid)},u)
  return {'reply':f"Thanks for confirming the ₹{p['cart']['total']} total. Here is your cart preview. Review it, then choose Place my order.",'confirmation_id':p['confirmation_id']}
 p=core.chat(message,u)
 try:
  TRACE[uid].append('view_cart')
  v=ORIGINAL_TOOL('view_cart',{},u)
  if v['total']>2000:
   TRACE[uid].append('preview_order')
   challenge=preview({},u);PENDING[uid]=challenge['approval_id']
   return {'reply':f"Your cart totals ₹{v['total']}, above ₹2,000. Do you want to continue with this total? I’ll wait for your explicit yes before preparing the order preview.",'confirmation_id':None}
  c=core.connect(); row=c.execute('select id from confirmations where user_id=? and used=0 and expires>? order by expires desc limit 1',(uid,time.time())).fetchone();c.close()
  cid=row['id'] if row else None
  if 'Cart preview:' in p and not cid:
   TRACE[uid].append('preview_order');cid=preview({},u)['confirmation_id']
  return {'reply':p,'confirmation_id':cid}
 except Exception:return {'reply':p,'confirmation_id':None}

class Handler(core.Handler):
 def do_GET(self):
  path=urlparse(self.path).path;u=self.auth()
  if path=='/enhancements.js':return self.send(200,(core.ROOT/'static'/'enhancements.js').read_text(encoding='utf-8'),'text/javascript; charset=utf-8')
  if path=='/api/groups/menu':
   if not u:return self.send(401,{'error':'Unauthorized'})
   share=parse_qs(urlparse(self.path).query).get('token',[''])[0];c=core.connect();g=c.execute('select * from group_sessions where token=? and active=1',(share,)).fetchone()
   if not g:c.close();return self.send(404,{'error':'Group link invalid or closed'})
   owner=c.execute('select * from users where id=?',(g['owner_id'],)).fetchone();p=core.profile(u);hp=core.profile(dict(owner));items=[]
   for rr in c.execute('select d.*,r.name restaurant from dishes d join restaurants r on r.id=d.restaurant_id where r.city=? and r.is_open=1 order by d.rating desc limit 100',(hp.get('city'),)):
    d=dict(rr)
    if not core.constraints(d,p) and not core.constraints(d,hp):items.append({'dish_id':d['id'],'name':d['name'],'restaurant':d['restaurant'],'price':d['price'],'spice_level':d['spice_level'],'veg_type':d['veg_type']})
    if len(items)>=30:break
   host_cart=ORIGINAL_TOOL('view_cart',{},dict(owner))
   c.close();return self.send(200,{'items':items,'cart':host_cart,'is_owner':u['id']==g['owner_id']})
  if path=='/api/groups/cart':
   if not u:return self.send(401,{'error':'Please sign in to view this shared basket'})
   share=parse_qs(urlparse(self.path).query).get('token',[''])[0]
   c=core.connect();g=c.execute('select owner_id from group_sessions where token=? and active=1',(share,)).fetchone()
   if not g:c.close();return self.send(404,{'error':'Group link invalid or closed'})
   owner=c.execute('select * from users where id=?',(g['owner_id'],)).fetchone()
   if not owner:c.close();return self.send(404,{'error':'Basket owner not found'})
   host_cart=ORIGINAL_TOOL('view_cart',{},dict(owner));c.close()
   return self.send(200,{'cart':host_cart,'is_owner':u['id']==g['owner_id'],'updated_at':time.time()})
  if path=='/api/orders/stream':
   if not u:return self.send(401,{'error':'Unauthorized'})
   self.send_response(200);self.send_header('Content-Type','text/event-stream; charset=utf-8');self.send_header('Cache-Control','no-cache, no-transform');self.send_header('Connection','close');self.send_header('X-Accel-Buffering','no');self.close_connection=True;self.end_headers();last=None;start=time.time()
   try:
    while time.time()-start<100:
     c=core.connect();o=c.execute('select id from orders where user_id=? order by created desc limit 1',(u['id'],)).fetchone();c.close()
     if o:
      state=ORIGINAL_TOOL('track_order',{'order_id':o['id']},u);sig=(state['order_id'],state['status'])
      if sig!=last:self.wfile.write(('event: order\ndata: '+json.dumps(state)+'\n\n').encode());self.wfile.flush();last=sig
      if state['status']=='DELIVERED':break
     else:self.wfile.write(b'event: waiting\ndata: {}\n\n');self.wfile.flush()
     time.sleep(2)
   except (BrokenPipeError,ConnectionResetError):pass
   return
  return super().do_GET()
 def do_POST(self):
  path=urlparse(self.path).path
  if path=='/api/chat/stream':
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   try:
    out=agent(self.body().get('message',''),u);trace=TRACE.pop(u['id'],[]);out['cart']=ORIGINAL_TOOL('view_cart',{},u)
    self.send_response(200);self.send_header('Content-Type','text/event-stream; charset=utf-8');self.send_header('Cache-Control','no-cache, no-transform');self.send_header('Connection','close');self.send_header('X-Accel-Buffering','no');self.close_connection=True;self.end_headers()
    for name in trace:self.wfile.write(('event: tool\ndata: '+json.dumps({'name':name})+'\n\n').encode());self.wfile.flush()
    words=out['reply'].split(' ')
    for i,word in enumerate(words):self.wfile.write(('event: text\ndata: '+json.dumps({'text':word+(' ' if i<len(words)-1 else '')},ensure_ascii=False)+'\n\n').encode());self.wfile.flush();time.sleep(.012)
    self.wfile.write(('event: done\ndata: '+json.dumps({'cart':out['cart'],'confirmation_id':out.get('confirmation_id')})+'\n\n').encode());self.wfile.flush()
   except (BrokenPipeError,ConnectionResetError):pass
   except Exception as e:
    try:self.send(400,{'error':str(e)})
    except Exception:pass
   return
  if path=='/api/groups/create':
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   gid=secrets.token_urlsafe(12);share=secrets.token_urlsafe(28);c=core.connect();c.execute('insert into group_sessions(id,owner_id,token,created,active) values(?,?,?,?,1)',(gid,u['id'],share,time.time()));c.execute('insert or ignore into group_members(group_id,user_id) values(?,?)',(gid,u['id']));c.commit();c.close()
   host=self.headers.get('Host','localhost:8000')
   forwarded=self.headers.get('X-Forwarded-Proto','').split(',')[0].strip().lower()
   scheme=forwarded if forwarded in ('http','https') else ('https' if host.endswith('.onrender.com') else 'http')
   return self.send(201,{'group_id':gid,'share_token':share,'share_url':scheme+'://'+host+'/?group='+share})
  if path=='/api/groups/add':
   u=self.auth();a=self.body()
   if not u:return self.send(401,{'error':'Unauthorized'})
   c=core.connect();g=c.execute('select * from group_sessions where token=? and active=1',(a.get('group_token'),)).fetchone()
   if not g:c.close();return self.send(404,{'error':'Group link is invalid or closed'})
   owner=c.execute('select * from users where id=?',(g['owner_id'],)).fetchone();d=c.execute('select d.*,r.is_open from dishes d join restaurants r on r.id=d.restaurant_id where d.id=?',(a.get('dish_id'),)).fetchone()
   if not owner or not d:c.close();return self.send(404,{'error':'Dish or group owner not found'})
   if not d['is_open'] or core.constraints(dict(d),core.profile(u)) or core.constraints(dict(d),core.profile(dict(owner))):c.close();return self.send(400,{'error':'Dish does not fit the guest and host safety profiles'})
   c.execute('insert or ignore into group_members(group_id,user_id) values(?,?)',(g['id'],u['id']));c.commit();c.close()
   try:return self.send(200,guarded_tool('add_to_cart',{'dish_id':a['dish_id'],'quantity':a.get('quantity',1)},dict(owner)))
   except Exception as e:return self.send(400,{'error':str(e)})
  if path=='/api/chat':
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   try:
    out=agent(self.body().get('message',''),u);out['cart']=ORIGINAL_TOOL('view_cart',{},u);TRACE.setdefault(u['id'],[]).append('view_cart');out['tool_calls']=TRACE.pop(u['id'],[]);return self.send(200,out)
   except Exception as e:return self.send(400,{'error':str(e)})
  if path.startswith('/api/tools/'):
   u=self.auth()
   if not u:return self.send(401,{'error':'Unauthorized'})
   name=path.rsplit('/',1)[-1]
   try:
    out=guarded_tool(name,self.body(),u)
    if name=='preview_order' and out.get('requires_explicit_approval'):PENDING[u['id']]=out['approval_id']
    return self.send(200,out)
   except Exception as e:return self.send(400,{'error':str(e)})
  if path!='/mcp':return super().do_POST()
  a=self.body();u=self.auth();mid=a.get('id')
  if not u:return self.send(401,{'jsonrpc':'2.0','id':mid,'error':{'code':-32001,'message':'Bearer token required'}})
  method=a.get('method');params=a.get('params') or {}
  if method=='initialize':return self.send(200,{'jsonrpc':'2.0','id':mid,'result':{'protocolVersion':params.get('protocolVersion','2025-03-26'),'capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'twiggy-genie','version':'1.1.0'}}})
  if method=='notifications/initialized':return self.send(202,{})
  if method=='ping':return self.send(200,{'jsonrpc':'2.0','id':mid,'result':{}})
  if method=='tools/list':
   ts=[{'name':n,'description':DESCRIPTIONS[n],'inputSchema':schema_for(n),'outputSchema':OUTPUT[n]} for n in core.SCHEMAS]
   return self.send(200,{'jsonrpc':'2.0','id':mid,'result':{'tools':ts}})
  if method=='tools/call':
   try:r=result_call(params.get('name'),params.get('arguments') or {},u)
   except Exception as e:r={'content':[{'type':'text','text':str(e)}],'isError':True}
   return self.send(200,{'jsonrpc':'2.0','id':mid,'result':r})
  return self.send(200,{'jsonrpc':'2.0','id':mid,'error':{'code':-32601,'message':'Method not found'}})

def serve():
 core.init();c=core.connect();c.execute('create table if not exists large_order_approvals(id text primary key,user_id text not null,cart_hash text not null,expires real not null,used integer not null default 0)');c.execute('create table if not exists group_sessions(id text primary key,owner_id text not null,token text unique not null,created real not null,active integer not null default 1)');c.execute('create table if not exists group_members(group_id text not null,user_id text not null,primary key(group_id,user_id))');c.commit();c.close();port=int(__import__('os').getenv('PORT','8000'));print(f'Twiggy Genie listening on http://127.0.0.1:{port}');ThreadingHTTPServer(('0.0.0.0',port),Handler).serve_forever()
