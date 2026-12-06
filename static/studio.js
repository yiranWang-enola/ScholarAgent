const byId = (id) => document.getElementById(id);
const panel = byId("panel");
const labels = {idle: "待命", running: "进行中", done: "已完成", skip: "未启用", failed: "未完成"};
const phases = {
  idle: "等待任务", running: "研究进行中", review: "等待审核",
  done: "研究已完成", failed: "研究未完成", cancelled: "研究已结束", saved: "历史报告",
};
const titles = {research: "新建研究", review: "审核研究计划", history: "历史研究", activity: "执行记录", report: "科研报告"};
const depthLabels = {Quick: "快速", Standard: "标准", Deep: "深入"};
const state = {
  agents: [], runId: sessionStorage.getItem("scholaragent-run"), run: null, report: null,
  reportId: null, station: null, poll: null, busy: false, loadingHistory: null, reviewKey: "",
};
let noticeTimer;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function announce(text) {
  const notice = byId("notice");
  clearTimeout(noticeTimer);
  notice.textContent = text;
  notice.hidden = !text;
  if (text) noticeTimer = setTimeout(() => { notice.hidden = true; }, 5500);
}

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    const error = new Error(detail.error || "工作台暂不可用，请稍后重试。");
    error.status = response.status;
    throw error;
  }
  return response;
}

async function api(path, payload) {
  const options = payload === undefined ? undefined : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  };
  return (await request(path, options)).json();
}

function showPanel(name) {
  if (name === "research" && ["review", "running"].includes(state.run?.progress.phase)) {
    name = state.run.progress.phase === "review" ? "review" : "activity";
  }
  panel.hidden = false;
  panel.dataset.current = name;
  byId("panel-title").textContent = titles[name];
  for (const section of panel.querySelectorAll("[data-panel]")) section.hidden = section.id !== name;
  if (name === "history") loadHistory();
  if (name === "activity") renderActivity();
  if (name === "report") renderReport();
  panel.scrollTop = 0;
  if (name === "research") byId("query").focus();
}

function closePanel() {
  panel.hidden = true;
}

function showProgress(progress = {}, description = "") {
  const phase = progress.phase || "idle";
  byId("state").dataset.phase = phase;
  byId("phase-label").textContent = phases[phase];
  const tasks = Object.values(progress.tasks || {});
  const current = state.agents
    .filter((agent) => progress.stations?.[agent.id] === "running")
    .map((agent) => agent.name).join("、");
  const round = progress.round ? "第 " + progress.round + " 轮 · 检索 " + tasks.filter((task) => task === "done").length + "/" + tasks.length + " 项" : "";
  byId("phase-description").textContent = [description || current, round].filter(Boolean).join(" · ") ||
    (phase === "idle" ? "从新建研究开始" : phase === "running" ? "正在衔接研究流程" : "");
  byId("review-shortcut").hidden = phase !== "review";
  for (const agent of state.agents) {
    const node = byId("station-" + agent.id);
    const status = progress.stations?.[agent.id] || "idle";
    const counts = agent.id === "researcher" && tasks.length ? " " + tasks.filter((task) => task === "done").length + "/" + tasks.length : "";
    node.dataset.status = status;
    node.querySelector("small").textContent = labels[status] + counts;
    node.setAttribute("aria-label", agent.name + "，" + labels[status] + counts + "，查看工位详情");
  }
}

function createStations(agents) {
  const nodes = agents.map((agent) => {
    const node = element("button", null, "station");
    node.type = "button";
    node.id = "station-" + agent.id;
    node.dataset.agent = agent.id;
    node.style.setProperty("--x", agent.x + "%");
    node.style.setProperty("--y", agent.y + "%");
    const dot = element("i");
    dot.setAttribute("aria-hidden", "true");
    const info = element("span");
    info.append(element("b", agent.name), element("small", "待命"));
    node.append(dot, info);
    node.addEventListener("click", () => { state.station = agent.id; showPanel("activity"); });
    return node;
  });
  byId("agents").replaceChildren(...nodes);
}

function list(id, items, empty) {
  byId(id).replaceChildren(...(items.length ? items : [empty]).map((item) => element("li", item)));
}

function renderActivity() {
  const run = state.run;
  const agents = state.agents;
  const chosen = agents.find((agent) => agent.id === state.station);
  const station = byId("station-detail");
  station.replaceChildren();
  if (chosen) {
    station.append(element("h2", chosen.name), element("p", chosen.job + " · " +
      labels[run?.progress.stations?.[chosen.id] || "idle"], "muted"));
  }
  const tasks = Object.entries(run?.progress.tasks || {});
  list("task-list", tasks.map(([question, status]) => labels[status] + " · " + question), "暂无检索任务");
  list("event-list", run?.events || [], "暂无执行记录");
  const warnings = new Map();
  for (const warning of [...(run?.notices || []), ...(run?.result.errors || [])]) {
    warnings.set(warning, (warnings.get(warning) || 0) + 1);
  }
  byId("error-panel").hidden = !warnings.size;
  byId("error-count").textContent = warnings.size + " 类";
  list("error-list", Array.from(warnings, ([message, count]) =>
    count > 1 ? message + "（共出现 " + count + " 次）" : message), "暂无告警");
  const memory = byId("memory-details");
  memory.replaceChildren();
  if (run?.result.memory_status) {
    memory.append(element("h2", "科研记忆"), element("p", run.result.memory_status));
  }
  for (const hit of run?.result.memory_hits || []) {
    const detail = element("details");
    detail.append(element("summary", hit.title));
    const open = element("button", "查看历史报告");
    open.onclick = () => loadReport(hit.session_id);
    detail.append(element("p", hit.query),
      element("p", [hit.timestamp?.slice(0, 10), typeof hit.distance === "number" ? "余弦距离 " + hit.distance.toFixed(3) : ""].filter(Boolean).join(" · "), "muted"),
      element("p", hit.content || "可打开历史报告查看原文。"), open);
    memory.append(detail);
  }
}

function updatePlanCards() {
  const cards = [...byId("plan-items").children];
  const limit = state.run.review.limit;
  for (const [index, card] of cards.entries()) {
    const name = "任务 " + (index + 1);
    card.querySelector("label").textContent = name;
    card.querySelector("textarea").id = "review-question-" + index;
    card.querySelector("label").htmlFor = "review-question-" + index;
    card.querySelector("button").setAttribute("aria-label", "移除" + name);
    card.querySelector("button").disabled = cards.length === 1;
  }
  byId("add-plan-item").disabled = cards.length >= limit;
  byId("plan-limit").textContent = "本轮共 " + cards.length + " / " + limit + " 项";
}

function addPlanCard(value, focus = false) {
  const card = element("div", null, "plan-card");
  const header = element("div", null, "plan-card-head");
  const remove = element("button", "移除");
  remove.type = "button";
  remove.onclick = () => {
    const next = card.nextElementSibling || card.previousElementSibling;
    card.remove();
    updatePlanCards();
    next?.querySelector("textarea").focus();
  };
  header.append(element("label"), remove);
  const input = element("textarea");
  input.rows = 2;
  input.value = value;
  input.placeholder = "填写一个需要研究的问题";
  card.append(header, input);
  byId("plan-items").append(card);
  updatePlanCards();
  if (focus) input.focus();
}

function fillReview(review) {
  const key = state.runId + ":" + review.phase + ":" + review.round;
  const items = byId("plan-items");
  if (state.reviewKey === key && items.childElementCount) return;
  const gaps = Array.isArray(review.gaps) ? review.gaps : [];
  const suggested = Array.isArray(review.suggested) ? review.suggested : [];
  byId("review-detail").textContent = review.phase === "initial" ? "初始计划" : "第 " + review.round + " 轮补充计划";
  byId("review-gaps").replaceChildren(...gaps.map((value) => element("li", value)));
  byId("review-gap-count").textContent = gaps.length + " 项";
  byId("review-gap-panel").hidden = !gaps.length;
  byId("review-gap-panel").open = false;
  items.replaceChildren();
  (suggested.length ? suggested : [""]).forEach((question) => addPlanCard(question));
  state.reviewKey = key;
  showPanel("review");
}

async function poll() {
  clearTimeout(state.poll);
  const id = state.runId;
  if (!id) return;
  try {
    const run = await api("/api/runs/" + id);
    if (id !== state.runId) return;
    const priorPhase = state.run?.progress.phase;
    state.run = run;
    const phase = run.progress.phase;
    const descriptions = {review: "请确认本轮计划", done: "报告已存入历史", cancelled: "已停止本次任务", failed: run.error};
    showProgress(run.progress, descriptions[phase]);
    if (phase === "review") fillReview(run.review);
    if (!panel.hidden && panel.dataset.current === "activity") renderActivity();
    if (run.result.report_html && !state.loadingHistory) {
      if (!state.reportId || priorPhase === "running" && phase !== "running") {
        state.report = {...run.result, query: run.query};
        state.reportId = run.saved_id;
        if (phase === "done" || (phase === "failed" && run.retryable)) showPanel("report");
        else if (!panel.hidden && panel.dataset.current === "report") renderReport();
      }
    }
    if (phase === "failed" && run.error && priorPhase !== phase) announce(run.error);
    if (phase === "running") state.poll = setTimeout(poll, 480);
    if (phase === "done" && panel.dataset.current === "history") loadHistory();
  } catch (error) {
    announce(error.message);
    if (error.status === 404) {
      state.runId = null;
      sessionStorage.removeItem("scholaragent-run");
    } else {
      state.poll = setTimeout(poll, 2000);
    }
  }
}

async function submit(query, parentId) {
  if (state.busy || ["running", "review"].includes(state.run?.progress.phase)) {
    announce("请先完成当前研究。");
    return;
  }
  state.busy = true;
  byId("submit-research").disabled = true;
  try {
    const file = byId("document").files[0];
    let documentText = "";
    if (!parentId && file) {
      announce("正在读取 PDF");
      const output = await request("/api/documents", {
        method: "POST", headers: {"Content-Type": "application/pdf"}, body: file,
      });
      const doc = await output.json();
      if (!doc.length) announce("文件中未提取到可读文字。");
      documentText = doc.text;
    }
    const result = await api("/api/runs", {
      query, parent_id: parentId, depth: new FormData(byId("research-form")).get("depth"),
      provider: byId("provider").value, document: documentText, review: byId("review-plans").checked,
    });
    state.runId = result.id;
    sessionStorage.setItem("scholaragent-run", result.id);
    state.run = state.report = state.reportId = null;
    state.reviewKey = "";
    closePanel();
    showProgress({phase: "running"});
    await poll();
  } catch (error) {
    announce(error.message);
  } finally {
    state.busy = false;
    byId("submit-research").disabled = false;
  }
}

async function act(action, payload) {
  if (state.busy || !state.runId) return;
  state.busy = true;
  try {
    await api("/api/runs/" + state.runId + "/" + action, payload);
    if (action === "cancel" || action === "review") closePanel();
    if (action === "retry") {
      state.report = state.reportId = null;
      closePanel();
    }
    await poll();
  } catch (error) {
    announce(error.message);
  } finally {
    state.busy = false;
  }
}

async function loadHistory() {
  try {
    const rows = await api("/api/history");
    byId("history-count").textContent = "共 " + rows.length + " 份报告";
    byId("history-list").replaceChildren(...rows.map((row) => {
      const entry = element("div", null, "history-entry");
      const open = element("button", row.query);
      open.type = "button";
      open.onclick = () => loadReport(row.id);
      const remove = element("button", "删除记录");
      remove.type = "button";
      remove.onclick = async () => {
        if (!confirm("删除这份历史报告？")) return;
        try {
          const response = await api("/api/history/" + row.id + "/delete", {});
          if (state.reportId === row.id) state.report = state.reportId = null;
          await loadHistory();
          if (response.warning) announce(response.warning);
        } catch (error) { announce(error.message); }
      };
      const date = row.timestamp ? new Date(row.timestamp).toLocaleString("zh-CN") : "";
      entry.append(open, element("small", [row.parent_session_id ? "追问" : "", depthLabels[row.depth], date].filter(Boolean).join(" · ")), remove);
      return entry;
    }));
  } catch (error) {
    announce(error.message);
  }
}

async function loadReport(id) {
  state.loadingHistory = id;
  state.report = null;
  state.reportId = id;
  showPanel("report");
  try {
    const result = await api("/api/history/" + id);
    if (state.loadingHistory !== id) return;
    state.report = result;
    renderReport();
  } catch (error) {
    if (state.loadingHistory === id) {
      state.report = {load_error: error.message};
      renderReport();
    }
  } finally {
    if (state.loadingHistory === id) state.loadingHistory = null;
  }
}

function sourceLink(label, address) {
  if (!address || !(address.startsWith("https://") || address.startsWith("http://"))) return null;
  const link = element("a", label);
  link.href = address;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function renderReport() {
  const report = state.report;
  byId("report-context").textContent = report?.query || "";
  const warning = byId("report-warning");
  warning.replaceChildren();
  const body = byId("report-body");
  if (report?.report_html) {
    // The API renders Markdown with raw HTML disabled.
    body.innerHTML = report.report_html;
  } else {
    body.replaceChildren(element("p", state.loadingHistory ? "正在读取历史报告…" :
      state.run?.progress.phase === "running" ? "研究正在进行，正文将在写作开始后显示。" : "暂无可显示的报告。"));
  }
  if (report?.load_error) {
    const retry = element("button", "重新加载报告");
    retry.onclick = () => loadReport(state.reportId);
    warning.append(element("p", report.load_error), retry);
  } else if (state.run?.retryable && !state.reportId) {
    const retry = element("button", "用已有证据重新生成报告");
    retry.onclick = () => act("retry", {provider: byId("provider").value});
    warning.append(element("p", state.run.error), retry);
  }
  byId("report-actions").hidden = !report?.final_report;
  byId("followup-form").hidden = !state.reportId || !report?.final_report;
  const scope = {metadata: "论文题录", abstract: "论文摘要", full_text: "论文正文", article_text: "论文正文", uploaded: "上传文档"};
  byId("report-sources").replaceChildren(...(report?.sources || []).map((source) => {
    const details = element("details");
    details.append(element("summary", source.title || "未命名资料"),
      element("p", (scope[source.evidence_scope] || "检索片段") + " · 可信度 " + (source.trust_score ?? "—") + "/10", "muted"));
    if (source.critic_index) {
      details.append(element("p", "评审来源 [" + source.critic_index + "] · 相关性 " + (source.relevance ?? "—") +
        " · 权威性 " + (source.authority ?? "—") + " · 时效性 " + (source.recency ?? "—"), "muted"));
    }
    if (source.summary) details.append(element("p", source.summary));
    if (source.evidence_text || source.snippet) {
      const original = element("details");
      original.append(element("summary", "查看原始摘录"), element("p", source.evidence_text || source.snippet));
      details.append(original);
    }
    if (source.search_query) details.append(element("p", "检索式 · " + source.search_query, "muted"));
    if (source.doi) details.append(element("p", "DOI · " + source.doi, "muted"));
    for (const [label, url] of [["打开来源", source.url], ["打开论文 PDF", source.pdf_url]]) {
      const link = sourceLink(label, url);
      if (link) {
        const line = element("p");
        line.append(link);
        details.append(line);
      }
    }
    return details;
  }));
  const plan = element("ol");
  for (const question of report?.executed_questions || report?.plan || []) plan.append(element("li", question));
  byId("report-plan").replaceChildren(element("p", report?.plan_rationale || ""), plan);
  const critic = report?.critique || {};
  const feedback = byId("report-critique");
  feedback.replaceChildren(element("p", critic.notes || "暂无评审记录。"));
  for (const [label, values] of [["研究缺口", critic.gaps], ["证据分歧", critic.conflicting_info]]) {
    if (!values?.length) continue;
    const items = element("ul");
    values.forEach((text) => items.append(element("li", text)));
    feedback.append(element("h2", label), items);
  }
}

function download(blob, name) {
  const address = URL.createObjectURL(blob);
  const link = element("a");
  link.href = address;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(address), 1000);
}

for (const button of document.querySelectorAll("[data-open]")) {
  button.onclick = () => { state.station = null; showPanel(button.dataset.open); };
}
for (const button of document.querySelectorAll("[data-tab]")) {
  button.onclick = () => {
    for (const other of document.querySelectorAll("[data-tab]")) {
      const selected = other === button;
      other.setAttribute("aria-selected", String(selected));
      byId(other.dataset.tab).hidden = !selected;
    }
  };
}
byId("close-panel").onclick = closePanel;
document.addEventListener("keydown", (event) => { if (event.key === "Escape") closePanel(); });
byId("fullscreen").onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch { announce("当前浏览器未允许全屏。"); }
};
document.addEventListener("fullscreenchange", () => {
  byId("fullscreen").textContent = document.fullscreenElement ? "退出全屏" : "全屏";
});
byId("research-form").onsubmit = (event) => { event.preventDefault(); submit(byId("query").value, null); };
byId("followup-form").onsubmit = (event) => { event.preventDefault(); submit(byId("followup").value, state.reportId); };
byId("review-form").onsubmit = (event) => {
  event.preventDefault();
  const questions = [...byId("plan-items").querySelectorAll("textarea")].map((input) => input.value.trim()).filter(Boolean);
  if (!questions.length) return announce("请至少填写一项研究任务。");
  act("review", {questions});
};
byId("add-plan-item").onclick = () => addPlanCard("", true);
byId("use-plan").onclick = () => act("review", {skip: true});
byId("cancel-run").onclick = () => act("cancel", {});
byId("review-shortcut").onclick = () => {
  if (state.run?.review && !byId("plan-items").childElementCount) fillReview(state.run.review);
  else showPanel("review");
};
byId("pick-file").onclick = () => byId("document").click();
byId("document").onchange = () => {
  const chosen = byId("document").files[0];
  byId("selected-file").hidden = !chosen;
  byId("selected-file").textContent = chosen?.name || "";
};
byId("download-md").onclick = () => {
  if (state.report?.final_report) download(new Blob([state.report.final_report], {type: "text/markdown;charset=utf-8"}), "科研报告.md");
};
byId("download-pdf").onclick = async () => {
  try {
    const response = await request("/api/export/pdf", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({report: state.report.final_report}),
    });
    download(await response.blob(), "科研报告.pdf");
  } catch (error) { announce(error.message); }
};
byId("index-status").onclick = async () => {
  try {
    const status = await api("/api/index");
    byId("index-message").textContent = Object.entries(status).map(([key, value]) => key + " · " + value).join(" / ");
  } catch (error) { announce(error.message); }
};
byId("reindex").onclick = async () => {
  const button = byId("reindex");
  button.disabled = true;
  try {
    const result = await api("/api/index/rebuild", {});
    byId("index-message").textContent = result.message + (result.warning || "");
  } catch (error) {
    announce(error.message);
  } finally {
    button.disabled = false;
  }
};

try {
  const settings = await api("/api/settings");
  state.agents = settings.agents;
  createStations(state.agents);
  byId("provider").replaceChildren(...settings.providers.map(({name, model}) => {
    const option = element("option", name + " · " + model);
    option.value = name;
    return option;
  }));
  if (settings.providers.some((provider) => provider.name === settings.provider)) {
    byId("provider").value = settings.provider;
  }
  byId("summary-model").textContent = "资料摘要 · " + settings.summary;
  byId("submit-research").disabled = !settings.providers.length;
  if (!settings.providers.length) announce("请先配置推理模型。");
  showProgress();
  if (state.runId) poll();
} catch (error) {
  announce(error.message);
}
