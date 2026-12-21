"""诊断「选择检验机构」弹窗结构（只读 + 可信点击打开弹窗）。"""

import json
import time

from src.config import SiteConfig
from src.rawrunner import RawCDP


def main() -> None:
    site = SiteConfig.load("config/jyxt_preset.json")
    c = RawCDP()
    c.attach_site(site.expected_host)
    print("on_form:", c.ev("document.querySelectorAll('form#djForm').length>0"))
    lab_sel = str(site.selectors.get("lab") or "").strip()
    print("lab selector:", lab_sel)
    c.clear_overlays()
    c.click(lab_sel, "检验机构")
    time.sleep(2.5)

    frames = c.ev(
        "(()=>Array.from(document.querySelectorAll('iframe')).map(f=>({id:f.id,src:(f.getAttribute('src')||f.src||'').slice(0,220)})))()"
    )
    print("IFRAMES:", json.dumps(frames, ensure_ascii=False, indent=1))

    # 找到机构弹窗 iframe
    info = c.ev(
        """(()=>{for(const f of document.querySelectorAll('iframe')){
            const s=(f.getAttribute('src')||f.src||'');
            if(s.indexOf('selectJg')<0 && s.indexOf('jg')<0 && s.indexOf('Jg')<0) continue;
            try{const d=f.contentDocument;if(!d||!d.body)return {src:s,ready:false};
            const inputs=Array.from(d.querySelectorAll('input,select,textarea,button')).map(e=>({
                tag:e.tagName.toLowerCase(),id:e.id,name:e.name||'',type:e.type||'',
                value:(e.value||'').slice(0,40),title:e.title||'',cls:(e.className||'').slice(0,40),
                text:(e.innerText||e.value||'').trim().slice(0,30)}));
            const btns=Array.from(d.querySelectorAll('input[type=button],input[type=submit],button,a')).map(e=>({
                tag:e.tagName.toLowerCase(),id:e.id||'',value:(e.value||e.innerText||'').trim().slice(0,24),
                cls:(e.className||'').slice(0,40)}));
            const ths=Array.from(d.querySelectorAll('th,td')).slice(0,24).map(e=>(e.innerText||'').trim().slice(0,18));
            const rows=Array.from(d.querySelectorAll('tr')).slice(0,8).map(r=>({
                cls:(r.className||'').slice(0,30),
                html:r.innerHTML.replace(/\\s+/g,' ').slice(0,260)}));
            return {src:s,ready:true,bodylen:d.body.innerText.length,inputs:inputs,btns:btns,ths:ths,rows:rows,
                    bodyHead:d.body.innerText.replace(/\\s+/g,' ').slice(0,300)};
            }catch(e){return {src:s,err:String(e).slice(0,80)};}}
        return null;})()"""
    )
    print("DIALOG:", json.dumps(info, ensure_ascii=False, indent=1))
    c.close()


if __name__ == "__main__":
    main()
