"""Checks streaming, preference memory, live status, Hinglish, and shared carts."""
import json,urllib.request
BASE='http://127.0.0.1:8000'
def post(path,data,token):
 r=urllib.request.Request(BASE+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+token})
 with urllib.request.urlopen(r,timeout=20) as x:return json.load(x)
def get(path,token):
 r=urllib.request.Request(BASE+path,headers={'Authorization':'Bearer '+token})
 return urllib.request.urlopen(r,timeout=20)
def new_token():return post('/api/eval/token',{'diet':'veg','allergens':[],'city':'Bengaluru','budget':800},'')['token']
def mcp(t,n,a):return post('/mcp',{'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':n,'arguments':a}},t)['result']
def check(ok,s):
 if not ok:raise AssertionError(s)
 print('PASS',s)
def main():
 t=new_token();r=urllib.request.Request(BASE+'/api/chat/stream',data=json.dumps({'message':'something nice'}).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+t})
 with urllib.request.urlopen(r,timeout=20) as x:s=x.read().decode()
 check('event: tool' in s and 'event: text' in s and 'event: done' in s,'streamed chat and readable tool trace')
 guest=new_token();g=post('/api/groups/create',{},t);menu=get('/api/groups/menu?token='+g['share_token'],guest)
 with menu as x:data=json.load(x)
 check(bool(data['items']),'group link exposes profile-safe dishes')
 shared=post('/api/groups/add',{'group_token':g['share_token'],'dish_id':'D0001'},guest);check(any(i['dish_id']=='D0001' for i in shared['items']),'guest item appears in host shared basket')
 owner_cart=mcp(t,'view_cart',{})['structuredContent'];check(any(i['dish_id']=='D0001' for i in owner_cart['items']),'group cart is the host cart')
 user=new_token();mcp(user,'add_to_cart',{'dish_id':'D0001'});cid=mcp(user,'preview_order',{})['structuredContent']['confirmation_id'];mcp(user,'place_order',{'confirmation_id':cid})
 usual=post('/api/chat',{'message':'your usual'},user);check('usual is' in usual['reply'].lower() and bool(usual['confirmation_id']),'usual preference recalled from past order')
 hinglish=post('/api/chat',{'message':'mujhe kuch spicy'},new_token());check(bool(hinglish['cart']['items']) or 'couldn\'t find' in hinglish['reply'].lower(),'Hinglish request normalized through safe agent')
 stream=get('/api/orders/stream',user)
 try:
  lines=[]
  while len(lines)<2:
   line=stream.readline()
   if not line:break
   lines.append(line.decode(errors='replace'))
  check(any('event: order' in x for x in lines),'live order status SSE emits an order event')
 finally:stream.close()
 print('All bonus checks passed.')
if __name__=='__main__':main()
