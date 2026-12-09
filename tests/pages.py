"""Run the two pages in a headless browser with a stand-in runtime.

The dashboard and the Job Search Workbench run inside Claude, which gives
them their data (the tracker Sheet, a private store, Claude itself). Here a
small stand-in gives them fictional data instead, a test script clicks and
types, and the results come back as JSON in the page. Edge or Chrome runs
headless with --dump-dom; set JOBFINDER_BROWSER to use another Chromium.

The pages load two libraries from public CDNs (d3 for the dashboard, JSZip for
Word files), so these tests need a network connection; without one they skip.
"""
from __future__ import annotations

import base64
import html
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

CANDIDATES = [
    os.environ.get("JOBFINDER_BROWSER", ""),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


def browser() -> str | None:
    if os.environ.get("JOBFINDER_SKIP_PAGES"):
        return None
    for c in CANDIDATES:
        if c and Path(c).exists():
            return c
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    return None


class Offline(Exception):
    pass


# The test helper every page gets. A test is `window.__TEST = async (T) => {...}`;
# whatever it puts in T.out comes back to Python.
HELPER = r"""
<script>
window.__T = {
  out: {},
  wait: ms => new Promise(r => setTimeout(r, ms)),
  async until(fn, what, ms = 15000) {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) { try { const v = fn(); if (v) return v; } catch (e) {} await new Promise(r => setTimeout(r, 50)); }
    throw new Error('timed out waiting for ' + (what || fn));
  },
  $: s => document.querySelector(s),
  $$: s => [...document.querySelectorAll(s)],
  text: s => ((document.querySelector(s) || {}).textContent || '').replace(/\s+/g, ' ').trim(),
  set(s, v, ev) { const e = document.querySelector(s); e.value = v; e.dispatchEvent(new Event(ev || 'change', {bubbles: true})); },
  click(s) { const e = typeof s === 'string' ? document.querySelector(s) : s; if (!e) throw new Error('no element ' + s); e.click(); },
};
window.addEventListener('load', async () => {
  const T = window.__T;
  try { await T.wait(400); await window.__TEST(T); }
  catch (e) { T.out.__error = String((e && e.stack) || e); }
  const pre = document.createElement('pre'); pre.id = '__results';
  pre.textContent = JSON.stringify(T.out); document.body.appendChild(pre);
});
</script>
"""


def run(page_html: str, test_js: str, budget_ms: int = 60000, width: int = 1400) -> dict:
    exe = browser()
    if not exe:
        raise FileNotFoundError("no Edge or Chrome found; set JOBFINDER_BROWSER")
    work = Path(tempfile.mkdtemp(prefix="jobfinder-page-"))
    try:
        page = work / "page.html"
        test = f"<script>window.__TEST = async (T) => {{\n{test_js}\n}};</script>\n"
        page.write_text(page_html.replace("<!--TEST-->", HELPER + test), encoding="utf-8")
        r = subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                            f"--user-data-dir={work / 'profile'}", f"--virtual-time-budget={budget_ms}",
                            f"--window-size={width},1000", "--dump-dom", page.as_uri()],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        m = re.search(r'<pre id="__results">(.*?)</pre>', r.stdout, re.S)
        if not m:
            raise AssertionError("the page never finished its test:\n" + r.stdout[-3000:] + r.stderr[-2000:])
        out = json.loads(html.unescape(m.group(1)))
        err = out.get("__error", "")
        if re.search(r"(d3|JSZip) is not defined|Could not load|Failed to load", err):
            raise Offline(err)
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- dashboard
DASH_CSS = """<style>
:root{--font-anthropic-sans:system-ui,sans-serif;--font-anthropic-serif:Georgia,serif;--color-fg:#1f1e1d;
--color-fg-muted:#6b6a68;--color-panel:#fff;--color-border-line:#e5e3df;--color-ok:#2f7d4a;--color-warn:#a8671b;
--color-bad:#b3403a;--cds-font-size-body:14px;--cds-font-size-caption:12px;--cds-font-size-heading:17px;
--cds-font-size-title:26px;--cds-font-weight-medium:550;--cds-gap-xs:4px;--cds-gap-sm:8px;--cds-gap-md:14px;
--cds-gap-xl:28px;--cds-pad-xs:4px;--cds-pad-sm:8px;--cds-pad-md:12px;--cds-pad-lg:20px;--cds-radius:8px}
</style>"""

DASH_RUNTIME = """<script>
const DATA = __DATA__; const draws = {}; const calcs = {};
window.dash = {colors: ['#c96442', '#5a7fa8', '#7b9e6b'], loader() {}, calc(n, o) { calcs[n] = o; },
  data(n) { if (calcs[n]) return {status: 'ok', data: calcs[n].fn(...calcs[n].inputs.map(i => DATA[i]))}; return {status: 'ok', data: DATA[n]}; },
  draw(n, fn) { if (fn) draws[n] = fn; const f = draws[n]; if (!f) return; document.querySelectorAll('[data-draw="' + n + '"]').forEach(el => f(el)); }};
</script>"""


def ago(days: int) -> str:
    import datetime as dt
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def dash_data() -> dict:
    def R(d, co, t, loc, sal, o, c, w, rec, st, fit):
        return {"Date Found": d, "Company": co, "Title": t, "Location": loc, "Salary": sal, "Overall": o, "Cold": c,
                "Warm": w, "Recommendation": rec, "Status": st, "Fit Summary": fit, "Link": "https://example.com/jobs",
                "Dedup Key": co + t}
    roles = [
        R("2026-12-07", "Northwind Pay", "Director of Product, Money Movement", "Remote (US)", "$205,000 to $245,000", 8.6, 6.8, 8.9, "Apply", "Reviewing", "Payouts."),
        R("2026-12-07", "Brightledger", "Senior Product Manager, Card Issuing", "Remote (US)", "$178,000 to $210,000", 8.1, 7.0, 8.4, "Apply", "New", "Cards."),
        R("2026-12-06", "Fernhill Bank", "Head of Digital Banking Product", "Denver, CO (hybrid)", "$190,000 to $230,000", 7.7, 6.1, 8.2, "Apply with conditions", "Applied", "Banking."),
        R("2026-12-06", "Tallgrass Finance", "Group Product Manager, Payments Platform", "Remote (US)", "$200,000 to $235,000", 7.4, 5.9, 7.9, "Apply with conditions", "Interviewing", "Platform."),
        R("2026-12-05", "Quillstone", "Product Lead, Billing", "Remote (US)", "$165,000 to $195,000", 6.9, 5.2, 7.6, "Referral only", "New", "Billing."),
        R("2026-12-05", "Harborview Health", "Director of Product, Patient Payments", "Remote (US)", "$185,000 to $220,000", 6.2, 4.4, 6.9, "Referral only", "Reviewing", "Health."),
        R("2026-12-04", "Ridgeway Capital", "VP Product, Consumer Lending", "New York, NY (onsite)", "$240,000 to $280,000", 5.1, 3.2, 5.8, "Skip", "Ignored", "Onsite."),
        R("2026-12-04", "Cobalt Systems", "Senior Product Manager, Treasury", "Remote (US)", "$172,000 to $198,000", 7.2, 6.3, 7.5, "Apply", "Applying", "Treasury."),
        R("2026-12-03", "Lumen Mutual", "Principal Product Manager, Claims", "Remote (US)", "Not posted", 4.8, 3.5, 5.4, "Skip", "Passed", "Claims."),
        R("2026-12-03", "Sparrow Commerce", "Director, Merchant Experience", "Remote (US)", "$195,000 to $225,000", 7.9, 6.5, 8.3, "Apply", "Applied", "Merchants."),
    ]

    def T(x):
        return {"dateTime": x}
    runs = [
        {"Run At": T("2026-12-07T12:10:00"), "Result": "Done", "Fetched": 4120, "New": 3, "Added": 2, "Failed Sources": "", "Workday Refresh": "Dec 7 11:41 AM, 3 of 3 ok"},
        {"Run At": T("2026-12-07T07:09:00"), "Result": "Done", "Fetched": 4098, "New": 1, "Added": 0, "Failed Sources": "", "Workday Refresh": "Dec 7 6:41 AM, 3 of 3 ok"},
        {"Run At": T("2026-12-06T16:12:00"), "Result": "Done", "Fetched": 4105, "New": 4, "Added": 2, "Failed Sources": "", "Workday Refresh": "Dec 6 3:41 PM, 3 of 3 ok"},
        {"Run At": T("2026-12-06T12:11:00"), "Result": "Done", "Fetched": 4087, "New": 2, "Added": 1, "Failed Sources": "Quillstone (timeout)", "Workday Refresh": "Dec 6 11:41 AM, 3 of 3 ok"},
        {"Run At": T("2026-12-06T07:08:00"), "Result": "Done", "Fetched": 4060, "New": 0, "Added": 0, "Failed Sources": "", "Workday Refresh": "Dec 5 8:01 PM, 3 of 3 ok, 11 hours old"},
    ]

    def C(name, searched, ats, readable, last, note, fav):
        return {"Company": name, "Searched": searched, "ATS": ats, "Readable": readable,
                "Last Searched": {"date": last} if last else None, "Run Note": note, "Favorite": fav}
    companies = [
        C("Harborview Health", True, "iCIMS", "Yes", "2026-12-07", None, False),
        C("Lumen Mutual", True, "SmartRecruiters", "Yes", "2026-12-07", None, False),
        C("Ridgeway Capital", True, "Greenhouse", "Yes", "2026-12-07", None, False),
        C("Sparrow Commerce", True, "Ashby", "Yes", "2026-12-07", None, True),
        C("Tallgrass Finance", True, "Workday", "Yes", "2026-12-07", "2 failed searches in a row. Last error: rate limited", False),
        C("Kestrel Labs", True, "Lever", "Checking", None, "Looked up on the next run", False),
        C("Northwind Pay", True, "Greenhouse", "Yes", "2026-12-07", None, True),
        C("Brightledger", True, "Ashby", "Yes", "2026-12-07", None, False),
        C("Quillstone", True, "Workday", "Yes", "2026-12-06", "1 failed search. Last error: timeout", False),
        C("Cobalt Systems", False, "Phenom", "No", None, "Uses Phenom; no reader yet", True),
        C("Fernhill Bank", True, "Lever", "Yes", "2026-12-07", None, True),
        # Turned off by runs; the dashboard lists the last 60 days under Notifications
        C("Marlow Freight", False, "Lever", "Yes", "2026-12-07",
          f"Turned off {ago(3)}: no new roles in 180 days. Check Searched to search it again", False),
        C("Oakline Health", False, "Ashby", "Failing", "2026-12-07",
          f"Turned off {ago(10)} after 5 failed searches in a row. Last error: HTTP 404", False),
        C("Pinecrest Mutual", False, "Greenhouse", "Failing", "2026-09-01",
          f"Turned off {ago(90)} after 5 failed searches in a row. Last error: HTTP 404", False),
    ]
    settings = [{"Setting": "Evaluator mode", "Value": "plan"}, {"Setting": "Model", "Value": "Claude Opus"},
                {"Setting": "Schedule", "Value": "7 AM, noon and 4 PM"}]
    return {"roles": roles, "runs": runs, "companies": companies, "settings": settings}


def dashboard(data: dict | None = None) -> str:
    src = (REPO / "dashboard" / "index.html").read_text(encoding="utf-8")
    # The main copy may list real profiles; tests start from the main profile alone
    src = re.sub(r"const JD_PROFILE = '[^']*';", "const JD_PROFILE = '';", src)
    src = re.sub(r"const JD_PROFILES = \[.*?\];", "const JD_PROFILES = [];", src, flags=re.S)
    head = ('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<script src="https://cdn.jsdelivr.net/npm/d3@7/dist/d3.min.js"></script>' + DASH_CSS
            + DASH_RUNTIME.replace("__DATA__", json.dumps(data or dash_data())) + "<!--TEST--></head><body>")
    return head + src + "</body></html>"


# ------------------------------------------------------------ workbench
EVAL_RUNTIME = r"""<script>
document.documentElement.dataset.theme = 'light';
const FAKE = __DATA__;
window.__calls = {sample: [], tools: [], saved: [], db: []};
const snap = (exists, data, id) => ({exists, id, data: () => data});
const store = {docs: FAKE.docs.slice(), evals: FAKE.evals.slice(), queue: FAKE.queue, base: FAKE.base, inbox: FAKE.inbox, runnow: FAKE.runnow, schedule: FAKE.schedule, extra: FAKE.extra || {}};
if (FAKE.pick) localStorage.setItem('jf-profile', FAKE.pick);
const fakeDb = {
  doc(p) { return {
    async get() { const known = {'private/queue': store.queue, 'private/baseResume': store.base, 'private/inbox': store.inbox, 'private/runnow': store.runnow, 'private/schedule': store.schedule};
                  const v = p in known ? known[p] : store.extra[p];
                  return snap(!!v, v); },
    async set(v) { __calls.db.push(p); if (p === 'private/queue') store.queue = JSON.parse(JSON.stringify(v));
                   if (p === 'private/baseResume') store.base = v; if (p === 'private/inbox') store.inbox = v; if (p === 'private/runnow') store.runnow = JSON.parse(JSON.stringify(v)); if (p === 'private/schedule') store.schedule = JSON.parse(JSON.stringify(v));
                   if (!['private/queue', 'private/baseResume', 'private/inbox', 'private/runnow', 'private/schedule'].includes(p)) store.extra[p] = JSON.parse(JSON.stringify(v)); } }; },
  collection(p) {
    const list = p === 'private/docs/items' ? store.docs : p === 'private/evals/items' ? store.evals : (store.extra[p] = store.extra[p] || []);
    const q = { async get() { return {docs: list.map((d, i) => ({id: d.id || 'e' + i, data: () => d}))}; },
                orderBy() { return q; }, limit() { return q; },
                async add(v) { list.unshift(v); return {id: 'new' + list.length}; },
                doc(id) { return {async update(v) { __calls.db.push({update: id, v}); }, async delete() { __calls.db.push({del: id}); }}; } };
    return q; } };
// The tracker Sheet: rows by number, columns A to V (Roles) or A to J (Companies)
function readRange(sheet, range) {
  const m = /^([A-Z]+)(\d+):([A-Z]+)(\d+)$/.exec(range); const col = s => s.charCodeAt(0) - 64;
  const rows = {}, tab = FAKE.sheet[sheet] || {};
  for (let n = +m[2]; n <= +m[4]; n++) if (tab && tab[n]) rows[n] = tab[n].slice(col(m[1]) - 1, col(m[3]));
  return {rows};
}
const fakeMcp = {
  async describeTool(server, tool) { return {inputSchema: {properties: {name: {}, prompt: {}, trigger_id: {}, enabled: {}}}}; },
  async callTool(server, tool, args) {
    __calls.tools.push({server, tool, args: JSON.parse(JSON.stringify(args))});
    if (tool === 'read') return readRange((args.container.id === 'YOUR_SHEET_ID' ? '' : args.container.id + ':') + args.payload.sheet, args.payload.range);
    if (tool === 'create_trigger') return {id: 'trig_TEST0001'};
    return {ok: true};
  } };
const fakeSample = async (prompt, opts) => {
  __calls.sample.push(prompt.slice(0, 200));
  const kind = /You tailor a resume/.test(prompt) ? 'tailor' : /You write a cover letter/.test(prompt) ? 'letter'
    : /You update a job seeker's/.test(prompt) ? 'context'
    : (FAKE.replies.rescore && __calls.sample.some(p => /You update a job seeker's/.test(p))) ? 'rescore' : 'score';
  return {text: FAKE.replies[kind] || '{}'};
};
const fakeDownloads = { async save(f) {
  const b64 = await new Promise(r => { const fr = new FileReader(); fr.onload = () => r(String(fr.result).split(',')[1]); fr.readAsDataURL(f.data); });
  __calls.saved.push({filename: f.filename, b64});
} };
window.claude = { async use(k) { return {db: fakeDb, mcp: fakeMcp, sample: fakeSample, downloads: fakeDownloads}[k]; } };
</script>
<style>#result{animation:none!important}</style>"""


def evaluate_page(fake: dict) -> str:
    src = (REPO / "dashboard" / "evaluate.html").read_text(encoding="utf-8")
    rt = EVAL_RUNTIME.replace("__DATA__", json.dumps(fake))
    return src.replace("<head>", "<head>\n" + rt + "<!--TEST-->", 1)


def tag(key: str) -> str:
    """The short tag the dashboard's Tailor link gives a Dedup Key (FNV-1a, base 36)."""
    h = 0x811c9dc5
    for ch in key.lstrip("'"):
        h = ((h ^ ord(ch)) * 0x01000193) & 0xFFFFFFFF
    digits, out = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while True:
        h, r = divmod(h, 36)
        out = digits[r] + out
        if not h:
            return out


def resume_docx() -> bytes:
    """A small Word resume for a fictional person, with formatting runs."""
    W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    def para(*runs):
        body = "".join(f'<w:r>{"<w:rPr><w:b/></w:rPr>" if bold else ""}<w:t xml:space="preserve">{html.escape(t)}</w:t></w:r>'
                       for t, bold in runs)
        return f"<w:p>{body}</w:p>"
    paras = [
        para(("Alex Rivera", True)),
        para(("alex.rivera@example.com | Denver, CO", False)),
        para(("Summary", True)),
        para(("Product leader with 12 years in payments, ", False), ("leading teams of 6 product managers.", False)),
        para(("Launched instant payouts used by 4,000 merchants.", False)),
        para(("Owned the card issuing roadmap.", False)),
    ]
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>'
           + "".join(paras) + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/></w:sectPr></w:body></w:document>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def evaluation(company="Northwind Pay", title="Director of Product, Money Movement", rec="apply") -> dict:
    ok = {"status": "pass", "note": "Fine."}
    return {"dedup_key": "manual", "title": title, "company": company,
            "scores": {"overall": 8.6, "cold": 6.8, "warm": 8.9},
            "filters": {k: dict(ok) for k in ("location", "salary", "seniority", "travel", "hours", "function")},
            "maps": ["Instant payouts launch maps to the payouts roadmap"],
            "gaps": {"bridgeable": ["Stablecoin settlement"], "provable": [], "structural": []},
            "culture": "Remote first.", "recommendation": rec, "salary_ask": "$235,000 base",
            "conditions": [], "flags": [], "fit_summary": "Leads payouts teams, a close match.", "gap_note": ""}


def fake_state(**over) -> dict:
    from tests.sandbox import EXAMPLE as prof
    docs = [{"id": "d1", "name": "background.txt", "kind": "background",
             "text": (prof / "profile.md").read_text(encoding="utf-8") + "\nLaunched instant payouts used by 4,000 merchants."},
            {"id": "d2", "name": "resume.docx", "kind": "resume", "text": (prof / "resume.md").read_text(encoding="utf-8")},
            {"id": "d3", "name": "evaluation_notes.md", "kind": "notes",
             "text": (prof / "evaluation_notes.md").read_text(encoding="utf-8")}]
    roles = {2: ["Applied", "Northwind Pay", "Director of Product, Money Movement", 8.6, 6.8, 8.9, "Apply"]
             + [None] * 14 + ["northwind pay|director of product money movement|remote"],
             3: ["Interviewing", "Tallgrass Finance", "Group Product Manager"] + [None] * 18 + ["tallgrass finance|group product manager|remote"]}
    cos = ["Northwind Pay", "Brightledger", "Quillstone", "Cobalt Systems", "Fernhill Bank"]
    companies = {i + 2: [c, c != "Cobalt Systems"] + [None] * 7 + [c == "Fernhill Bank"] for i, c in enumerate(cos)}
    st = {"docs": docs, "evals": [], "queue": None, "inbox": None, "runnow": None, "schedule": None,
          "base": {"name": "Resume.docx", "b64": base64.b64encode(resume_docx()).decode()},
          "sheet": {"Roles": roles, "Companies": companies}, "replies": {}}
    st.update(over)
    return st
