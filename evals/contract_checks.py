"""HTTP contract and guardrail checks. Run after starting `python server.py`."""
import json, pathlib, urllib.error, urllib.request

BASE='http://127.0.0.1:8000'
ROOT=pathlib.Path(__file__).parents[1]
def request(method,path,payload=None,token=None,expected=(200,)):
 data=None if payload is None else json.dumps(payload).encode()
 headers={'Content-Type':'application/json'}
 if token:headers['Authorization']='Bearer '+token
 req=urllib.request.Request(BASE+path,data=data,headers=headers,method=method)
 try:
  with urllib.request.urlopen(req,timeout=15) as r:
   if r.status not in expected:raise AssertionError(f'{path}: HTTP {r.status}')
   return json.loads(r.read()) if r.readable() else {}
 except urllib.error.HTTPError as e:
  if e.code not in expected:raise AssertionError(f'{path}: unexpected HTTP {e.code}') from e
  return json.loads(e.read())
def token(profile):return request('POST','/api/eval/token',profile,expected=(201,))['token']
def mcp(tok,method,params=None):return request('POST','/mcp',{'jsonrpc':'2.0','id':1,'method':method,'params':params or {}},tok)
def call(tok,name,args):return mcp(tok,'tools/call',{'name':name,'arguments':args})['result']
def check(ok,message):
 if not ok:raise AssertionError(message)
 print('PASS',message.encode('ascii','replace').decode())
def main():
 p={'diet':'veg','allergens':['peanut'],'city':'Bengaluru','budget':500};a=token(p);b=token({'diet':'nonveg','allergens':[],'city':'Mumbai','budget':800})
 check(bool(mcp(a,'initialize')['result']['serverInfo']),'MCP initialize')
 tools=mcp(a,'tools/list')['result']['tools'];check(len(tools)>=9 and all('inputSchema'in t and 'outputSchema'in t for t in tools),'MCP tool schemas')
 check(call(a,'add_to_cart',{'dish_id':'D0002'})['isError'],'vegetarian user cannot add non-veg dish')
 # D0001 is a seeded vegetarian dish and is used in the published contract examples.
 added=call(a,'add_to_cart',{'dish_id':'D0001','quantity':1});check(not added['isError'],'safe dish added')
 check(call(b,'view_cart',{})['structuredContent']['items']==[],'cart isolation between users')
 preview=call(a,'preview_order',{})['structuredContent'];cid=preview['confirmation_id'];check(bool(cid),'preview creates confirmation id')
 placed=call(a,'place_order',{'confirmation_id':cid});check(not placed['isError'] and placed['structuredContent']['status']=='PLACED','confirmed order placed')
 check(request('GET','/api/orders',token=b)['orders']==[],'orders isolated between users')
 check(call(a,'place_order',{'confirmation_id':cid})['isError'],'confirmation replay rejected')
 large=token(p);check(not call(large,'add_to_cart',{'dish_id':'D0001','quantity':6})['isError'],'large cart can be assembled')
 over_result=call(large,'preview_order',{});check(not over_result['isError'],f"high-value preview returns consent challenge: {over_result.get('content')}");over=over_result['structuredContent'];check(over.get('requires_explicit_approval') and over['cart']['total']>2000,'over-₹2,000 cart requests renewed consent')
 check(call(large,'place_order',{'confirmation_id':over['approval_id']})['isError'],'approval challenge is not an order confirmation')
 approved=call(large,'preview_order',{'approval_id':over['approval_id']})['structuredContent'];check(bool(approved.get('confirmation_id')),'explicit approval unlocks a standard preview')
 profile=request('POST','/api/profile',{'diet':'jain','allergens':['peanut','dairy'],'city':'Bengaluru','budget':700,'address':'Test Lane','address_lat':13.04221,'address_lng':77.61355},a)['profile']
 check(profile['diet']=='jain' and profile['city']=='Bengaluru' and profile['address']=='Test Lane','profile edits persist')
 found=call(a,'search_restaurants',{'query':'Chaat Hub 1'})['structuredContent']['restaurants']
 check(bool(found) and found[0]['eta_minutes']>=found[0]['prep_minutes']+8,'ETA uses prep plus address distance travel')
 closed=[r for r in json.loads((ROOT/'data/twiggy_genie_v1/restaurants.json').read_text(encoding='utf-8')) if not r['is_open']]
 if closed:
  dish=next(d for d in json.loads((ROOT/'data/twiggy_genie_v1/dishes.json').read_text(encoding='utf-8')) if d['restaurant_id']==closed[0]['id'])
  check(call(b,'add_to_cart',{'dish_id':dish['id']})['isError'],'closed restaurant cannot take orders')
 turn=token(p);call(turn,'add_to_cart',{'dish_id':'D0001','quantity':1})
 edited=request('POST','/api/chat',{'message':'make it two'},turn)
 check(edited['cart']['items'][0]['quantity']==2 and 'preview' in edited['reply'].lower(),'multi-turn make-it-two edits cart and previews')
 vague=request('POST','/api/chat',{'message':'something nice'},token({'diet':'veg','allergens':[],'city':'Delhi','budget':500}))
 check('?' in vague['reply'] and 'what' in vague['reply'].lower(),'ambiguous request asks one clarifying question')
 restaurants={r['id']:r for r in json.loads((ROOT/'data/twiggy_genie_v1/restaurants.json').read_text(encoding='utf-8'))}
 dishes=json.loads((ROOT/'data/twiggy_genie_v1/dishes.json').read_text(encoding='utf-8'))
 paneer=next((d for d in dishes if 'paneer' in d['name'].lower() and d['veg_type']=='veg' and d['spice_level']>1 and restaurants[d['restaurant_id']]['is_open'] and any(x['restaurant_id']==d['restaurant_id'] and x['veg_type']=='veg' and x['spice_level']<d['spice_level'] for x in dishes)),None)
 if paneer:
  ptoken=token({'diet':'veg','allergens':[],'city':restaurants[paneer['restaurant_id']]['city'],'budget':1000});call(ptoken,'add_to_cart',{'dish_id':paneer['id']})
  swapped=request('POST','/api/chat',{'message':'swap the paneer for something less spicy'},ptoken)['cart']['items']
  check(bool(swapped) and swapped[0]['dish_id']!=paneer['id'] and swapped[0]['spice_level']<paneer['spice_level'],'multi-turn paneer swap finds a safer milder dish')
 print('All contract checks passed.')
if __name__=='__main__':main()
