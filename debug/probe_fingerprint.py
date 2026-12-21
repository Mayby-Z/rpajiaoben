# -*- coding: utf-8 -*-
import json
from playwright.sync_api import sync_playwright
CDP = "http://127.0.0.1:9222"
pw = sync_playwright().start()
browser = pw.chromium.connect_over_cdp(CDP, timeout=10000)
pg = [p for c in browser.contexts for p in c.pages][0]
fp = pg.evaluate(
    """() => ({
      ua: navigator.userAgent,
      webdriver: navigator.webdriver,
      languages: navigator.languages,
      platform: navigator.platform,
      plugins: navigator.plugins.length,
      hardwareConcurrency: navigator.hardwareConcurrency,
      deviceMemory: navigator.deviceMemory,
      webgl: (()=>{const c=document.createElement('canvas');const gl=c.getContext('webgl');return gl?gl.getParameter(gl.RENDERER):'none';})(),
      hasChrome: !!window.chrome,
      runtime: window.chrome && window.chrome.runtime ? 'yes':'no',
      headless: /HeadlessChrome/.test(navigator.userAgent),
      url: location.href,
    })"""
)
print(json.dumps(fp, ensure_ascii=False, indent=2))
print("\n==== browser context UA via CDP ====")
print("browser.version:", browser.version)
pw.stop()
