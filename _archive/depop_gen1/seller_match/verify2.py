import asyncio, base64, json, sys
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

def dec(cur):
    try:
        s=base64.b64decode(cur+"==").decode(); pid,ts,idx=s.split("|"); return int(pid),ts
    except: return None,None

# small/early-page targets, fast
TARGETS=[
 ("hapacoreana",       255979189,"2021-08-21","2021-08-31","ONSALE"),
 ("nolansellsstuff",   113121103,"2020-09-19","2020-09-20","ONSALE"),
 ("illgarments",       310322411,"2023-01-31","2023-01-31","ONSALE"),
]
F="""async([sid,off,lim])=>{for(let a=0;a<5;a++){try{
 const r=await fetch(`https://webapi.depop.com/api/v2/shop/${sid}/filteredProducts/sold/?lang=en&offset_id=${off}&limit=${lim}`,{headers:{accept:'application/json'}});
 return {ok:true,body:await r.json()};}catch(e){await new Promise(r=>setTimeout(r,600));}}return{ok:false};}"""

async def fetch(page,sid,off,lim):
    for _ in range(10):
        res=await page.evaluate(F,[sid,off,lim])
        if res["ok"]: return res["body"]
        await page.wait_for_timeout(1000)
    raise RuntimeError("fetch failed after retries")  # never silently 'end'

async def shop_id(page,uname):
    for _ in range(8):
        try:
            s=await page.evaluate("async(u)=>(await fetch(`https://webapi.depop.com/api/v1/shop/${u}/`,{headers:{accept:'application/json'}})).json()",uname)
            return s["id"]
        except Exception:
            await page.wait_for_timeout(1200)
    raise RuntimeError("shop fetch failed")

async def main():
    async with Stealth().use_async(async_playwright()) as p:
        b=await p.chromium.launch(headless=True)
        ctx=await b.new_context(viewport={"width":1440,"height":900},locale="en-US")
        await ctx.route("**/transcend-cdn.com/**", lambda r:r.abort())
        page=await ctx.new_page()
        await page.goto("https://www.depop.com/",wait_until="domcontentloaded",timeout=45000)
        await page.wait_for_timeout(2500)
        for uname,pid,ld,cap,stat in TARGETS:
          try:
            sid=await shop_id(page,uname)
            # coarse locate page (limit=100), keep prev offset
            offset=""; prev="" ; page_off=None
            for pg in range(30):
                d=await fetch(page,sid,offset,100)
                pr=d.get("products",[]); meta=d.get("meta",{})
                if not pr: break
                if any(x["id"]==pid for x in pr): page_off=prev; break
                prev=meta.get("last_offset_id",""); offset=prev
                if meta.get("end"): break
                await page.wait_for_timeout(250)
            if page_off is None:
                print(f"{uname}: NOT FOUND", flush=True); continue
            # fine walk
            offset=page_off; sold=None
            for _ in range(110):
                d=await fetch(page,sid,offset,1)
                pr=d.get("products",[]); meta=d.get("meta",{})
                if not pr: break
                cpid,cts=dec(meta.get("last_offset_id",""))
                if pr[0]["id"]==pid: sold=(cts,pr[0].get("status")); break
                offset=meta.get("last_offset_id","")
                if meta.get("end"): break
                await page.wait_for_timeout(250)
            if not sold:
                print(f"{uname}: page located, exact not found", flush=True); continue
            sd=sold[0][:10]
            line=f"{uname} prod={pid} | wayback listed={ld} capture={cap} status@cap={stat} | LIVE sold={sold[0]} status_now={sold[1]}"
            print(line, flush=True)
            print(f"   [1] sold>=post: {sd}>={ld} -> {'PASS' if sd>=ld else 'FAIL'}", flush=True)
            if stat=="ONSALE":
                print(f"   [2] sold>capture: {sd}>{cap} -> {'PASS' if sd>cap else 'FAIL'}", flush=True)
            else:
                print(f"   [2] post<=sold<=capture: {ld}<={sd}<={cap} -> {'PASS' if ld<=sd<=cap else 'FAIL'}", flush=True)
          except Exception as e:
            print(f"{uname}: ERROR {str(e)[:100]}", flush=True)
        await b.close()

asyncio.run(main())
