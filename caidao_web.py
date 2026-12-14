#!/usr/bin/env python3
import json
import os
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from caidao_cli import CaidaoClient, load_dotenv, match_builtin_plan, match_builtin_zrr_plan

load_dotenv()

HOST = os.getenv("CAIDAO_WEB_HOST", "0.0.0.0")
PORT = int(os.getenv("CAIDAO_WEB_PORT", "8098"))

JOBS = {}
JOBS_LOCK = threading.Lock()


def _prune_old_jobs():
    now = time.time()
    with JOBS_LOCK:
        stale = [k for k, v in JOBS.items() if now - v.get("created_at", now) > 7200]
        for k in stale:
            del JOBS[k]


def _job_log(job_id, msg):
    ts = time.strftime("%H:%M:%S")
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id]["logs"].append(f"[{ts}] {msg}")


def _run_job_thread(job_id, creds, params):
    def log(msg):
        _job_log(job_id, msg)

    try:
        cli = CaidaoClient(creds["school"], creds["user"], creds["pwd"])
        log(f"正在登录 {creds['school']} / {creds['user']} ...")
        cli.login()
        log("登录成功")

        mode = params.get("mode", "all")
        clear_first = bool(params.get("clear", False))
        act_id = params.get("activity_id", "")
        company = params.get("company", "")
        case_name = params.get("case_name", "")

        if mode == "account":
            res = cli.run_account_all(clear_first=clear_first, log_cb=log)
        elif mode == "sheet":
            if clear_first:
                cli.clear_activity(act_id)
                log(f"已清除重做: {act_id}")
            res = cli.run_sheet_auto(act_id, "auto")
            log(f"网厅申报完成: {json.dumps(res, ensure_ascii=False)}")
        elif mode == "inv":
            pfile = match_builtin_plan(company, case_name)
            if pfile:
                plan = json.load(open(pfile, encoding="utf-8"))
                log(f"命中内置满分方案: {os.path.basename(pfile)}")
            else:
                cli.enter_invoice_system(act_id)
                pdf_p = cli.download_case_pdf(act_id)
                if not pdf_p:
                    raise RuntimeError("未找到案例 PDF，无法自动生成开票计划")
                log(f"已下载案例 PDF，正在调用 AI 解析...")
                plan = cli.ai_parse_invoice_pdf(pdf_p)
                log("AI 解析完成，开始开具发票...")
            res = cli.execute_invoice_plan(act_id, plan, clear_first=clear_first)
            for lg in res.get("logs", []):
                log(lg)
            log(f"数电开票完成, inv_score={res.get('inv_score')}")
        elif mode == "zrr":
            zp = match_builtin_zrr_plan(company, case_name)
            zplan = json.load(open(zp, encoding="utf-8")) if zp else None
            res = cli.run_personal_tax_auto(act_id, zrr_plan=zplan, clear_first=clear_first, log_cb=log)
        elif mode == "auth":
            res = cli.run_auth_auto(act_id)
            for lg in res.get("logs", []):
                log(lg)
            log(f"发票认证完成, auth_score={res.get('auth_score')}")
        else:
            res = cli.run_all_auto(
                act_id,
                clear_first=clear_first,
                auto_match=True,
                company=company,
                case_name=case_name,
                product_name=params.get("product_name", ""),
                log_cb=log,
            )

        with JOBS_LOCK:
            JOBS[job_id]["status"] = "done"
            JOBS[job_id]["result"] = res
            JOBS[job_id]["finished_at"] = time.time()
    except Exception as e:
        log(f"[ERROR] {e}")
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "error"
            JOBS[job_id]["error"] = str(e)
            JOBS[job_id]["finished_at"] = time.time()


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>财刀网实训自动化控制台 · Caidao8 Auto</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --card2: #0b1222; --border: #334155;
    --text: #e2e8f0; --muted: #94a3b8; --primary: #3b82f6; --primary-h: #2563eb;
    --ok: #10b981; --warn: #f59e0b; --err: #ef4444;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }
  .wrap { max-width: 1120px; margin: 0 auto; padding: 20px 16px 48px; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; }
  h1 { margin: 0; font-size: 20px; font-weight: 700; letter-spacing: .3px; }
  .badge { font-size: 12px; padding: 3px 10px; border-radius: 999px; background: rgba(16,185,129,.15); color: #34d399; border: 1px solid rgba(16,185,129,.35); }
  .notice { background: rgba(59,130,246,.12); border: 1px solid rgba(59,130,246,.35); color: #bfdbfe; padding: 10px 14px; border-radius: 10px; font-size: 13px; margin-bottom: 16px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 16px; }
  .card h2 { margin: 0 0 12px; font-size: 15px; color: #f8fafc; display: flex; align-items: center; justify-content: space-between; }
  .grid-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; align-items: end; }
  label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }
  input[type=text], input[type=password] { width: 100%; padding: 9px 11px; border-radius: 8px; border: 1px solid var(--border); background: var(--card2); color: var(--text); font-size: 14px; outline: none; }
  input:focus { border-color: var(--primary); }
  .btn { cursor: pointer; border: 0; border-radius: 8px; padding: 9px 14px; font-size: 13px; font-weight: 600; color: #fff; background: var(--primary); transition: background .15s; white-space: nowrap; }
  .btn:hover { background: var(--primary-h); }
  .btn:disabled { opacity: .5; cursor: not-allowed; }
  .btn-ok { background: #059669; } .btn-ok:hover { background: #047857; }
  .btn-warn { background: #d97706; } .btn-warn:hover { background: #b45309; }
  .btn-ghost { background: #334155; color: #e2e8f0; } .btn-ghost:hover { background: #475569; }
  .btn-sm { padding: 6px 10px; font-size: 12px; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .chk-wrap { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); cursor: pointer; user-select: none; }
  .act-item { border: 1px solid var(--border); background: var(--card2); border-radius: 10px; padding: 12px 14px; margin-bottom: 10px; display: flex; flex-wrap: wrap; justify-content: space-between; gap: 12px; align-items: center; }
  .act-title { font-weight: 600; font-size: 14px; margin-bottom: 4px; }
  .act-meta { font-size: 12px; color: var(--muted); }
  .tag { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 6px; background: rgba(148,163,184,.14); color: #cbd5e1; margin-right: 6px; margin-top: 4px; }
  .tag-ok { background: rgba(16,185,129,.16); color: #34d399; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; }
  .score-hi { color: #34d399; font-weight: 700; }
  .logbox { background: #020617; border: 1px solid var(--border); border-radius: 10px; padding: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; max-height: 280px; overflow-y: auto; white-space: pre-wrap; color: #cbd5e1; }
  .modal-bg { position: fixed; inset: 0; background: rgba(2,6,23,.75); display: none; align-items: center; justify-content: center; padding: 16px; z-index: 50; }
  .modal { background: var(--card); border: 1px solid var(--border); border-radius: 12px; max-width: 820px; width: 100%; max-height: 85vh; overflow-y: auto; padding: 18px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>财刀网实训自动化控制台</h1>
      <div style="font-size:12px;color:var(--muted);margin-top:2px;">支持电子税务局网厅申报 · 数电发票开具 4.0 · 税务数字账户（发票认证 4.0）</div>
    </div>
    <span class="badge">OP9P 常驻服务 · 仅限普通实训</span>
  </header>

  <div class="notice">
    安全边界说明：本工具仅读取并执行「普通实训任务」（支持清除重做），<strong>绝不触碰竞赛 / AI 赛考评等限次考试入口</strong>；账号密码仅保存在浏览器当前会话与单次请求内存中，不写入服务端日志或磁盘。
  </div>

  <div class="card">
    <h2>1. 账号登录与任务查询</h2>
    <div class="grid-form">
      <div><label>学校代码</label><input id="school" type="text" placeholder="请输入学校代码"></div>
      <div><label>学号 / 账号</label><input id="user" type="text" placeholder="请输入学号"></div>
      <div><label>密码</label><input id="pwd" type="password" placeholder="请输入密码"></div>
      <div class="actions">
        <button class="btn" id="btnInspect" onclick="inspectAccount()">查询任务与成绩</button>
        <button class="btn btn-ok" id="btnRunAcc" onclick="runAccountAll()" disabled>全账号一键满分</button>
      </div>
    </div>
    <div style="margin-top:10px;">
      <label class="chk-wrap"><input type="checkbox" id="chkClear"> 执行前先「清除重做」（默认不清除，以保留综合案例中已满分模块）</label>
    </div>
  </div>

  <div class="card">
    <h2>2. 实训任务列表 <span id="actCount" style="font-size:12px;color:var(--muted);font-weight:400;">未查询</span></h2>
    <div id="actList"><div style="color:var(--muted);font-size:13px;">请输入学校代码、学号与密码后点击「查询任务与成绩」。</div></div>
  </div>

  <div class="card">
    <h2>3. 当前成绩单 <span id="scoreCount" style="font-size:12px;color:var(--muted);font-weight:400;"></span></h2>
    <div style="overflow-x:auto;">
      <table>
        <thead><tr><th>#</th><th>企业名称</th><th>实训案例</th><th>属期</th><th>总分</th><th>日期</th><th>明细</th></tr></thead>
        <tbody id="scoreBody"><tr><td colspan="7" style="color:var(--muted);">暂无数据</td></tr></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>4. 实时执行日志 <span id="jobStatus" style="font-size:12px;color:var(--muted);font-weight:400;">空闲</span></h2>
    <div class="logbox" id="logBox">等待指令...</div>
  </div>
</div>

<div class="modal-bg" id="modalBg" onclick="if(event.target===this)this.style.display='none'">
  <div class="modal">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
      <strong id="modalTitle">得分明细</strong>
      <button class="btn btn-ghost btn-sm" onclick="document.getElementById('modalBg').style.display='none'">关闭</button>
    </div>
    <div id="modalBody" style="font-size:12px;"></div>
  </div>
</div>

<script>
let pollTimer = null;

function creds() {
  return {
    school: document.getElementById('school').value.trim(),
    user: document.getElementById('user').value.trim(),
    pwd: document.getElementById('pwd').value
  };
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function api(path, body) {
  const opts = body ? { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) } : {};
  const r = await fetch(path, opts);
  const data = await r.json();
  if (!r.ok || data.error) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}

async function inspectAccount() {
  const c = creds();
  if (!c.school || !c.user || !c.pwd) return alert('请填写完整的学校代码、学号和密码');
  const btn = document.getElementById('btnInspect');
  btn.disabled = true; btn.textContent = '查询中...';
  try {
    const data = await api('/api/inspect', c);
    renderActivities(data.activities || []);
    renderScores(data.scores || []);
    document.getElementById('btnRunAcc').disabled = !(data.activities && data.activities.length);
  } catch (e) {
    alert('查询失败: ' + e.message);
  } finally {
    btn.disabled = false; btn.textContent = '查询任务与成绩';
  }
}

function renderActivities(list) {
  document.getElementById('actCount').textContent = `共 ${list.length} 项`;
  const box = document.getElementById('actList');
  if (!list.length) { box.innerHTML = '<div style="color:var(--muted);font-size:13px;">未发现实训任务</div>'; return; }
  box.innerHTML = list.map(a => `
    <div class="act-item">
      <div style="flex:1;min-width:260px;">
        <div class="act-title">${esc(a.company)} <span style="font-size:12px;color:var(--muted);font-weight:400;">(${esc(a.period)})</span></div>
        <div class="act-meta">${esc(a.caseName)}</div>
        <div>
          <span class="tag">${esc(a.productCode)}</span>
          <span class="tag">${esc(a.productName)}</span>
          ${a.matched_plan ? `<span class="tag tag-ok">内置满分方案: ${esc(a.matched_plan)}</span>` : ((a.productName || '').includes('电子发票') ? `<span class="tag">新案例将自动 AI 解析 PDF</span>` : `<span class="tag tag-ok">自动适配</span>`)}
        </div>
      </div>
      <div class="actions">
        <button class="btn btn-ok btn-sm" onclick='startJob("all", ${JSON.stringify(a)})'>一键全模块</button>
        <button class="btn btn-ghost btn-sm" onclick='startJob("sheet", ${JSON.stringify(a)})'>网厅申报</button>
        <button class="btn btn-ghost btn-sm" onclick='startJob("zrr", ${JSON.stringify(a)})'>自然人个税</button>
        <button class="btn btn-ghost btn-sm" onclick='startJob("inv", ${JSON.stringify(a)})'>数电开票</button>
        <button class="btn btn-ghost btn-sm" onclick='startJob("auth", ${JSON.stringify(a)})'>发票认证</button>
      </div>
    </div>
  `).join('');
}

function renderScores(list) {
  document.getElementById('scoreCount').textContent = `共 ${list.length} 条记录`;
  const tb = document.getElementById('scoreBody');
  if (!list.length) { tb.innerHTML = '<tr><td colspan="7" style="color:var(--muted);">暂无成绩记录</td></tr>'; return; }
  tb.innerHTML = list.map(s => `
    <tr>
      <td>${esc(s.index)}</td>
      <td>${esc(s.company)}</td>
      <td>${esc(s.caseName)}</td>
      <td>${esc(s.period)}</td>
      <td class="${Number(s.score) >= 100 ? 'score-hi' : ''}">${esc(s.score)}</td>
      <td>${esc(s.date)}</td>
      <td>${s.logid ? `<button class="btn btn-ghost btn-sm" onclick="viewScorelog('${esc(s.logid)}','${esc(s.company)}')">查看明细</button>` : '-'}</td>
    </tr>
  `).join('');
}

async function viewScorelog(logid, company) {
  const c = creds();
  try {
    const d = await api('/api/scorelog', { ...c, logid });
    document.getElementById('modalTitle').textContent = `${company} · 得分明细`;
    const mkTbl = (title, rows) => !rows || !rows.length ? '' : `
      <h4 style="margin:10px 0 6px;">${title}</h4>
      <table><tbody>${rows.map(r => `<tr>${r.map(x => `<td>${esc(x)}</td>`).join('')}</tr>`).join('')}</tbody></table>
    `;
    document.getElementById('modalBody').innerHTML =
      (mkTbl('数电发票开具明细', d.invoice_rows) + mkTbl('税务数字账户（发票认证）明细', d.auth_rows)) ||
      '<div style="color:var(--muted);">该记录暂无数电发票或发票认证明细（例如纯网厅申报案例）。</div>';
    document.getElementById('modalBg').style.display = 'flex';
  } catch (e) {
    alert('获取明细失败: ' + e.message);
  }
}

async function runAccountAll() {
  if (!confirm('确认对当前账号下全部实训任务依次执行自动化？')) return;
  await startJob('account', {});
}

async function startJob(mode, act) {
  const c = creds();
  if (!c.school || !c.user || !c.pwd) return alert('请先填写账号信息');
  const clear = document.getElementById('chkClear').checked;
  const logBox = document.getElementById('logBox');
  const st = document.getElementById('jobStatus');
  logBox.textContent = '任务提交中...\n';
  st.textContent = '运行中';
  try {
    const res = await api('/api/run', {
      ...c,
      mode,
      clear,
      activity_id: act.activityId || '',
      company: act.company || '',
      case_name: act.caseName || '',
      product_name: act.productName || ''
    });
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(() => pollJob(res.job_id), 1000);
    await pollJob(res.job_id);
  } catch (e) {
    st.textContent = '提交失败';
    logBox.textContent += '[ERROR] ' + e.message + '\n';
  }
}

async function pollJob(jobId) {
  try {
    const j = await api('/api/job?id=' + encodeURIComponent(jobId));
    const logBox = document.getElementById('logBox');
    logBox.textContent = (j.logs || []).join('\n') || '执行中...';
    logBox.scrollTop = logBox.scrollHeight;
    document.getElementById('jobStatus').textContent = j.status === 'running' ? '运行中...' : (j.status === 'done' ? '已完成' : '出错');
    if (j.status !== 'running') {
      clearInterval(pollTimer);
      pollTimer = null;
      inspectAccount();
    }
  } catch (e) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}
</script>
</body>
</html>
"""


class CaidaoHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Do not log request bodies or credentials
        return

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        ln = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(ln).decode("utf-8", "ignore") if ln > 0 else "{}"
        return json.loads(raw or "{}")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/healthz":
            return self._send_json({"ok": True, "service": "caidao8-tax-auto"})
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/job":
            qs = urllib.parse.parse_qs(parsed.query)
            jid = (qs.get("id") or [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(jid)
            if not job:
                return self._send_json({"error": "job not found"}, 404)
            return self._send_json({
                "status": job["status"],
                "logs": list(job["logs"]),
                "error": job.get("error"),
            })
        return self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            data = self._read_json()
        except Exception:
            return self._send_json({"error": "invalid json"}, 400)

        school = str(data.get("school", "")).strip()
        user = str(data.get("user", "")).strip()
        pwd = str(data.get("pwd", ""))
        if not (school and user and pwd):
            return self._send_json({"error": "缺少学校代码、学号或密码"}, 400)

        if parsed.path == "/api/inspect":
            try:
                cli = CaidaoClient(school, user, pwd)
                cli.login()
                acts = cli.list_activities_and_cases()
                for a in acts:
                    pfile = match_builtin_plan(a.get("company", ""), a.get("caseName", "")) or match_builtin_zrr_plan(a.get("company", ""), a.get("caseName", ""))
                    a["matched_plan"] = os.path.basename(pfile) if pfile else ""
                scores = cli.get_scores()
                return self._send_json({"activities": acts, "scores": scores})
            except Exception as e:
                return self._send_json({"error": str(e)}, 500)

        if parsed.path == "/api/scorelog":
            try:
                cli = CaidaoClient(school, user, pwd)
                cli.login()
                return self._send_json(cli.get_scorelog(data.get("logid", "")))
            except Exception as e:
                return self._send_json({"error": str(e)}, 500)

        if parsed.path == "/api/run":
            _prune_old_jobs()
            jid = uuid.uuid4().hex[:12]
            with JOBS_LOCK:
                JOBS[jid] = {
                    "status": "running",
                    "logs": [],
                    "result": None,
                    "error": None,
                    "created_at": time.time(),
                }
            t = threading.Thread(
                target=_run_job_thread,
                args=(jid, {"school": school, "user": user, "pwd": pwd}, data),
                daemon=True,
            )
            t.start()
            return self._send_json({"job_id": jid})

        return self._send_json({"error": "not found"}, 404)


def main():
    srv = ThreadingHTTPServer((HOST, PORT), CaidaoHandler)
    print(f"Caidao8 Web Console listening on http://{HOST}:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
