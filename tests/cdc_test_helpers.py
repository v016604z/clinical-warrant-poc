"""Small source-faithful CDC HTML snapshots used by offline pipeline tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "tools" / "crawl_cdc_hiv_qa.py"
SPEC = importlib.util.spec_from_file_location("cdc_hiv_qa_test_crawler", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
crawler = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = crawler
SPEC.loader.exec_module(crawler)


class FixtureHttpClient:
    def get(self, url: str):
        if url == crawler.ROBOTS_URL:
            return 200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /*\nDisallow: /File/\nDisallow: /Uploads/\n"
        if url in crawler.POLICY_URLS:
            return 200, {"Content-Type": "text/html; charset=utf-8"}, b"<html><title>Policy fixture</title></html>"
        route = next(route for route in crawler.ROUTES if route.url == url)
        if route.kind == "category":
            body = b'<html><div class="con-title">Fixture category</div></html>'
        else:
            question = route.label
            special = route == crawler.ROUTES[2]
            answer = '''<p>一般資料說明。</p><ul><li>第一項</li><li>第二項</li></ul>'''
            if special:
                answer += '''<table><tr><th>方式</th><th>說明</th></tr><tr><td>例子</td><td>保留表格內容</td></tr></table>
                    <a href="/File/guide.pdf">PDF</a>'''
            body = f'''<!doctype html><html lang="zh-Hant-TW"><div id="accordion">
              <div class="card card-default"><div class="card-heading" id="heading1"><h3 class="card-title"><span class="word">{question}</span></h3></div>
              <div class="card-collapse" id="collapse1"><div class="card-body">
                {answer}
              </div></div></div></div></html>'''.encode("utf-8")
        return 200, {"Content-Type": "text/html; charset=utf-8", "ETag": '"fixture"'}, body


def build_snapshot(output_dir: Path) -> dict:
    return crawler.collect(output_dir, client=FixtureHttpClient())
