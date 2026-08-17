import asyncio, base64, json
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

def dec(cur):
    try:
        s=base64.b64decode(cur+"==").decode(); pid,ts,idx=s.split("|"); return int(pid),ts
    except: return None,None

TARGETS=[
 ("stillprettyvintage", 70603999, "2018-04-27","2020-05-23","MARKED_AS_SOLD"),
 ("illgarments",       310322411,"2023-01-31","2023-01-31","ONSALE"),
 ("hapacoreana",       255979189,"2021-08-21","2021-08-31","ONSALE"),
 ("nolansellsstuff",   113121103,"2020-09-19","2020-09-20","ONSALE"),
 ("abbieknight",       281418066,"2022-02-05","2022-03-19","PURCHASED"),
]
F="""async([sid,off,lim])=>{for(let a=0;a<5;a++){try{
 const r=await fetch(`https://webapi.depop.com/api/v2/shop/${sid}/filteredProducts/sold/?lang=en&offset_id=${off}&limit=${lim}`,{headers:{accept:'application/json'}});
 return {ok:true,body:await r.json()};}catch(e){await new Promise(r=>setTimeout(r,700));}}return{ok:false};}"""

async def fetch(page,sid,off,lim):
    while True:
        res=await page.evaluate(F,[sid,off,lim])
        if res["ok"]: return res["body"]
        await page.wait_for_timeout(1200)

async def main():
    out=[]
    async with Stealth().use_async(async_playwright()) as p:
        b=await p.chromium.launch(headless=True)
        ctx=await b.new_context(viewport={"width":1440,"height":900},locale="en-US")
        await ctx.route("**/transcend-cdn.com/**", lambda r:r.abort())
        page=await ctx.new_page()
        await page.goto("https://www.depop.com/",wait_until="domcontentloaded",timeout=45000)
        await page.wait_for_timeout(2500)
        for uname,pid,ld,cap,stat in TARGETS:
            rec={"username":uname,"product_id":pid,"listed":ld,"capture":cap,"status_at_capture":stat}
            try:
                shop=await fetch(page,uname if False else uname,"",1) if False else None
                shop=await page.evaluate("async(u)=>(await fetch(`https://webapi.depop.com/api/v1/shop/${u}/`,{headers:{accept:'application/json'}})).json()",uname)
                sid=shop["id"]
                # phase 1: coarse locate (limit=100), remember previous page offset
                offset=""; prev_off=""; found_page=None
                for pg in range(60):
                    d=await fetch(page,sid,offset,100)
                    prods=d.get("products",[]); meta=d.get("meta",{})
                    if not prods: break
                    if any(x["id"]==pid for x in prods):
                        found_page=(prev_off, offset); break
                    prev_off=meta.get("last_offset_id",""); offset=prev_off
                    if meta.get("end"): break
                    await page.wait_for_timeout(350)
                if not found_page:
                    rec["result"]="not_in_sold_list"; out.append(rec)
                    print(json.dumps(rec)); continue
                # phase 2: fine walk from start of that page
                offset=found_page[0]; sold=None
                for _ in range(120):
                    d=await fetch(page,sid,offset,1)
                    prods=d.get("products",[]); meta=d.get("meta",{})
                    if not prods: break
                    cpid,cts=dec(meta.get("last_offset_id",""))
                    if prods[0]["id"]==pid: sold=(cts,prods[0].get("status")); break
                    offset=meta.get("last_offset_id","")
                    if meta.get("end"): break
                    await page.wait_for_timeout(300)
                if not sold:
                    rec["result"]="located_page_but_no_exact"; out.append(rec); print(json.dumps(rec)); continue
                sd=sold[0][:10]
                rec["sold_date"]=sold[0]; rec["status_now"]=sold[1]
                rec["chk_sold_ge_post"]= sd>=ld
                if stat=="ONSALE": rec["chk_sold_gt_capture"]= sd>cap
                else: rec["chk_post_le_sold_le_capture"]= (ld<=sd<=cap)
                rec["result"]="ok"
                out.append(rec); print(json.dumps(rec))
            except Exception as e:
                rec["result"]=f"error:{str(e)[:80]}"; out.append(rec); print(json.dumps(rec))
        await b.close()
    json.dump(out, open("verify_wayback_results.json","w"), indent=1)
    print("DONE")

asyncio.run(main())
