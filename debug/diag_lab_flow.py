"""重现 _select_lab 流程并在关键点 dump 弹窗状态。"""

import json
import time

from src.config import SiteConfig
from src.excel_loader import load_tasks
from src.rawrunner import RawCDP, RawFlow


def dump(c: RawCDP, tag: str) -> None:
    r = c.ev(
        """(function(){const f=document.getElementById('winbox_frame')||
          Array.from(document.querySelectorAll('iframe')).find(x=>(x.getAttribute('src')||x.src||'').indexOf('selectJg')>=0);
          if(!f)return {noframe:1};
          try{const d=f.contentDocument;if(!d)return {nodoc:1,src:(f.getAttribute('src')||'').slice(0,90)};
            return {org:(d.querySelector('#org_name')||{}).value||'',
              boxes:d.querySelectorAll("input[name='jyjgId']").length,
              txt:(d.body?d.body.innerText:'').replace(/\\s+/g,' ').slice(0,260)};}
          catch(e){return {err:String(e).slice(0,70)};}})()"""
    )
    print(f"[{tag}]", json.dumps(r, ensure_ascii=False))


def main() -> None:
    site = SiteConfig.load("config/jyxt_preset.json")
    tasks = load_tasks("data/药监委托单.xls")
    flow = RawFlow(site, tasks[0].bill, __import__("pathlib").Path("debug/diag_out"),
                   __import__("pathlib").Path("debug/diag_shots"))
    c = flow.cdp
    c.clear_overlays()
    time.sleep(0.5)
    try:
        flow._select_lab("广东优捷检测科技有限公司")
        print("SELECT_LAB OK")
    except Exception as exc:
        print("SELECT_LAB FAIL:", exc)
    dump(c, "final")
    print("main lab value:", c.ev(
        "(function(){const e=document.querySelector('#checkJYJG_00000001');return e?e.value:null})()"))


if __name__ == "__main__":
    main()
