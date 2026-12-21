# -*- coding: utf-8 -*-
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
data = pg.evaluate(
    """() => {
      const f = document.forms['creatProcessForm'] || document.querySelector('form[name=creatProcessForm]');
      const forms = Array.from(document.forms).map(x=>({name:x.name,id:x.id,action:x.action}));
      let fields = [];
      if (f) {
        fields = Array.from(f.elements).map(e=>({tag:e.tagName,type:e.type,id:e.id,name:e.name,value:(e.value||'').slice(0,60)}));
      }
      return {forms, hasForm: !!f, action: f?f.action:null, method: f?f.method:null, fields};
    }"""
)
import json
print(json.dumps(data, ensure_ascii=False, indent=2))
pw.stop()
