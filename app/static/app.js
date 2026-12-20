// Front do agente de incidentes: JavaScript puro, sem build. Fala com a API em /api.
"use strict";

const $ = (id) => document.getElementById(id);
const state = { scenarios: [], sessions: [], current: null, sending: false, analysisMessage: null };

const SEVERITY_LABEL = { "baixa": "baixa", "media": "média", "alta": "alta", "critica": "crítica" };
const RISK = { low: ["baixo", "chip-ok"], medium: ["médio", "chip-medium"], high: ["alto", "chip-error"] };
const CHECK_STATUS = { confirmed: "confirmada", contradicted: "contraditória", unverified: "não verificada" };
const TOOL_LABEL = {
  search_logs: "logs da loja", search_metrics: "métricas", list_deploys: "deploys",
  compare_versions: "diff entre versões", query_database_stats: "estatísticas do banco",
  query_memory: "incidentes anteriores", record_episode: "registro da causa",
  search_documentation: "documentação indexada", query_wiki: "wiki de fatos",
  record_fact: "registro de fato", suggest_action: "runbooks (ações sugeridas)",
  query_sql: "histórico de incidentes (SQL)",
};

// ---------- utilidades de DOM ----------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("aria-hidden", "true");
  const useEl = document.createElementNS("http://www.w3.org/2000/svg", "use");
  useEl.setAttribute("href", `#i-${name}`);
  svg.append(useEl);
  return svg;
}

function chip(text, cls = "") {
  return el("span", { class: `chip ${cls}` }, text);
}

function announce(text) {
  $("announcer").textContent = "";
  setTimeout(() => { $("announcer").textContent = text; }, 50);
}

function formatTime(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}

function formatDateTime(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function formatSeconds(ms) {
  return `${(ms / 1000).toFixed(1).replace(".", ",")} s`;
}

// Markdown mínimo e seguro: escapa o HTML antes de aplicar títulos, listas, negrito e código.
function markdown(text) {
  const escapeHtml = (t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const inline = (t) => escapeHtml(t)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*]+)\*/g, "$1<em>$2</em>");
  const output = [];
  let list = null;
  let block = null;
  const closeList = () => { if (list) { output.push(`</${list}>`); list = null; } };
  for (const line of text.split("\n")) {
    if (line.startsWith("```")) {
      closeList();
      if (block === null) { block = []; } else { output.push(`<pre><code>${escapeHtml(block.join("\n"))}</code></pre>`); block = null; }
      continue;
    }
    if (block !== null) { block.push(line); continue; }
    const title = line.match(/^(#{1,4})\s+(.*)$/);
    const item = line.match(/^\s*[-*]\s+(.*)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (title) { closeList(); output.push(`<h3>${inline(title[2])}</h3>`); }
    else if (item || numbered) {
      const kind = item ? "ul" : "ol";
      if (list !== kind) { closeList(); output.push(`<${kind}>`); list = kind; }
      output.push(`<li>${inline((item || numbered)[1])}</li>`);
    } else if (line.startsWith(">")) { closeList(); output.push(`<blockquote class="evidencia">${inline(line.replace(/^>\s?/, ""))}</blockquote>`); }
    else if (line.trim() === "") { closeList(); }
    else { closeList(); output.push(`<p>${inline(line)}</p>`); }
  }
  closeList();
  if (block !== null) output.push(`<pre><code>${escapeHtml(block.join("\n"))}</code></pre>`);
  const div = el("div", { class: "markdown" });
  div.innerHTML = output.join("");
  return div;
}

// ---------- rolagem: ancorada embaixo, sem pular se a pessoa rolou para cima ----------

const scrollArea = () => $("scroll-area");
function nearEnd() {
  const r = scrollArea();
  return r.scrollHeight - r.scrollTop - r.clientHeight < 80;
}
function scrollToEnd(force = false) {
  const r = scrollArea();
  if (force || state.pinned) r.scrollTop = r.scrollHeight;
}

// ---------- API ----------

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    let detail = `Erro ${response.status}`;
    try {
      const errorBody = await response.json();
      if (typeof errorBody.detail === "string") detail = errorBody.detail;
      else if (Array.isArray(errorBody.detail)) detail = "A mensagem está vazia ou é longa demais.";
    } catch (e) { /* corpo sem JSON */ }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

// Eventos do turno que mostram andamento; "response" e "error" trazem a mensagem final.
const STEP_EVENTS = ["stage", "delegation", "finding", "progress", "pause"];

// Envia a mensagem e lê os eventos por SSE (fetch + leitor; EventSource não aceita POST).
async function sendWithSteps(sessionId, text, onEvent) {
  const response = await fetch(`/api/sessoes/${sessionId}/mensagens/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  if (!response.ok) {
    let detail = `Erro ${response.status}`;
    try { const errorBody = await response.json(); if (typeof errorBody.detail === "string") detail = errorBody.detail; } catch (e) {}
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const fields = {};
      for (const line of block.split("\n")) {
        const i = line.indexOf(": ");
        if (i > 0) fields[line.slice(0, i)] = line.slice(i + 2);
      }
      const eventData = JSON.parse(fields.data || "{}");
      if (STEP_EVENTS.includes(fields.event)) onEvent(fields.event, eventData);
      else return eventData; // "response" ou "error": a mensagem final do agente
    }
  }
  throw new Error("A conexão terminou antes da resposta.");
}

// ---------- barra lateral ----------

function renderSessions() {
  const list = $("sessions");
  list.replaceChildren();
  if (!state.sessions.length) {
    list.append(el("li", { class: "session-meta" }, "Nenhuma conversa ainda."));
    return;
  }
  for (const s of state.sessions) {
    const current = state.current && state.current.id === s.id;
    const turns = s.turns === 1 ? "1 resposta" : `${s.turns} respostas`;
    list.append(el("li", {},
      el("button", { type: "button", "aria-current": current ? "true" : "false", onclick: () => openSession(s.id) },
        el("span", { class: "session-title" }, s.title),
        el("span", { class: "session-meta" }, `${s.service || s.scenario_title} · ${turns} · ${formatTime(s.created_at)}`))));
  }
}

async function refreshSessions() {
  state.sessions = await api("/api/sessoes");
  renderSessions();
}

function closeSidebarOnMobile() {
  $("sidebar").classList.remove("open");
  $("scrim").hidden = true;
  $("open-sidebar").setAttribute("aria-expanded", "false");
}

// ---------- cartão de resposta do agente ----------

function causeBlock(analysis, message) {
  const [topHypothesis, ...others] = analysis.hypotheses;
  const pct = Math.round(topHypothesis.confidence * 100);
  const section = el("section", {},
    el("h3", {}, analysis.cause_status === "inconclusive" ? "Hipótese principal (sem confirmação)" : "Causa provável"),
    el("p", { class: "cause" }, topHypothesis.cause),
    el("div", { class: "confidence" },
      el("span", { class: "bar", role: "img", "aria-label": `Confiança de ${pct}%` }, el("span", { style: `width:${pct}%` })),
      `Confiança ${pct}%`));
  if (topHypothesis.evidence) {
    section.append(el("blockquote", { class: "evidence" }, el("strong", {}, "Evidência: "), topHypothesis.evidence));
  } else {
    section.append(el("p", { class: "source" }, "Sem evidência direta nos dados consultados."));
  }
  const sources = message.sources && message.sources.length ? message.sources.join(", ") : "texto do engenheiro";
  section.append(el("p", { class: "source" }, `Fonte: ${sources} · consultado em ${formatDateTime(message.created_at)}`));
  if (others.length) {
    const details = el("details", {}, el("summary", {}, `Outras hipóteses (${others.length})`));
    const ul = el("ul", {});
    for (const h of others) {
      ul.append(el("li", {}, el("strong", {}, h.cause), ` · confiança ${Math.round(h.confidence * 100)}%. `,
        el("span", { class: "muted" }, `Evidência: ${h.evidence || "sem evidência direta"}`),
        h.missing_item ? el("span", { class: "muted" }, ` Falta: ${h.missing_item}`) : null));
    }
    details.append(ul);
    section.append(details);
  }
  return section;
}

const CAUSE_STATUS_CLASS = { asserted: "chip-ok", probable: "chip-medium", inconclusive: "chip-error" };

function causeStatusChip(status) {
  if (!status) return null;
  return el("span", { class: `chip ${CAUSE_STATUS_CLASS[status.status] || ""}`, title: "Status da causa, decidido pelo sistema a partir do veredito do Testador" },
    `Causa ${status.label}`);
}

// Causa provável: o que foi verificado e o que falta. Inconclusiva: as lacunas.
function verificationBlocks(analysis) {
  const blocks = [];
  const listOf = (title, items) => el("section", {}, el("h3", {}, title), el("ul", {}, items.map((i) => el("li", {}, i))));
  if (analysis.verified && analysis.verified.length) blocks.push(listOf("Verificado", analysis.verified));
  if (analysis.unverified && analysis.unverified.length) blocks.push(listOf("Não verificado", analysis.unverified));
  if (analysis.gaps && analysis.gaps.length) blocks.push(listOf("Lacunas", analysis.gaps));
  return blocks;
}

const TESTER_CLASS = { approved: "chip-ok", rejected: "chip-error", unverifiable: "chip-medium" };
const CHECK_CLASS = { passed: "chip-ok", failed: "chip-error", untestable: "chip-medium" };

// O trabalho do time: delegações do Supervisor, achados, consenso e veredito do Testador.
function teamBlock(message) {
  const findings = message.findings || [];
  const delegations = message.delegations || [];
  if (!findings.length && !message.consensus && !message.tester) return null;
  const details = el("details", { class: "team" }, el("summary", {}, `Como o time chegou aqui (${findings.length} achados)`));
  if (delegations.length) {
    details.append(el("p", { class: "source" }, `O Supervisor chamou: ${delegations.map((d) => WORKER_NAME[d.worker] || d.worker).join(", ")}.`));
  }
  if (findings.length) {
    details.append(el("ul", {}, findings.map((f) => el("li", {},
      el("strong", {}, f.label), f.failed ? " falhou. " : ` · ${f.hypothesis ? f.hypothesis.replaceAll("_", " ") : "sem hipótese"} (${Math.round(f.confidence * 100)}%). `,
      el("span", { class: "muted" }, f.summary)))));
  }
  const consensus = message.consensus;
  if (consensus) {
    const winner = consensus.winner ? consensus.winner.replaceAll("_", " ") : "empate (vai ao Testador)";
    details.append(el("p", {}, el("strong", {}, "Consenso: "), `${winner}, margem ${Number(consensus.margin || 0).toFixed(2)} em ${consensus.rounds} ${consensus.rounds === 1 ? "rodada" : "rodadas"}.`));
  }
  const tester = message.tester;
  if (tester) {
    details.append(el("p", {}, el("strong", {}, "Testador: "), chip(tester.label, TESTER_CLASS[tester.verdict] || "")));
    if (tester.checks.length) {
      details.append(el("ul", { class: "techniques" }, tester.checks.map((c) =>
        el("li", {}, chip(c.label, CHECK_CLASS[c.status] || ""), el("strong", {}, c.text), el("span", { class: "muted" }, c.evidence || "")))));
    }
    if (tester.gap) details.append(el("p", { class: "source" }, `Faltou verificar: ${tester.gap}`));
  }
  return details;
}

// Pausa humana: a pergunta do sistema como mensagem; as opções sem texto viram botões.
const PAUSE_REPLY = { approve: "aprovar", reject: "rejeitar", close: "encerrar", confirm: "confirmar" };
const PAUSE_BUTTON = { approve: "Aprovar", reject: "Rejeitar", close: "Encerrar como inconclusiva", confirm: "Confirmar a causa provável" };
const PAUSE_TEXT_PREFIX = { edit: ["Editar", "editar: "], hint: ["Dar uma pista", "pista: "] };

const PAUSE_TITLE = { record_cause: "Confirme a gravação.", record_fact: "Confirme a gravação." };

// Só a pergunta mais recente da sessão aceita resposta; as antigas já foram respondidas.
function isOpenPause(message) {
  const messages = state.current ? state.current.messages : [];
  return messages[messages.length - 1] === message;
}

function pauseBlock(message) {
  const pause = message.pause;
  const open = isOpenPause(message);
  const buttons = el("div", { class: "chips" });
  for (const option of pause.options) {
    if (PAUSE_REPLY[option]) {
      const button = el("button", { type: "button", class: "button small" }, PAUSE_BUTTON[option]);
      button.disabled = !open;
      button.addEventListener("click", () => { if (!state.sending) sendMessage(PAUSE_REPLY[option]); });
      buttons.append(button);
    } else if (PAUSE_TEXT_PREFIX[option]) {
      const [label, prefix] = PAUSE_TEXT_PREFIX[option];
      const button = el("button", { type: "button", class: "button small" }, label);
      button.disabled = !open;
      button.addEventListener("click", () => { $("input").value = prefix; adjustHeight(); updateSendButton(); $("input").focus(); });
      buttons.append(button);
    }
  }
  return el("div", { class: "alert alert-question", role: "status" },
    el("div", { class: "alert-head" }, icon("question"),
      el("div", {}, el("strong", {}, PAUSE_TITLE[pause.reason] || "Preciso de uma decisão sua."), markdown(message.response.fixed.text), buttons)));
}

function actionsBlock(analysis) {
  if (!analysis.suggested_actions || !analysis.suggested_actions.length) return null;
  const ul = el("ul", { class: "actions-list" });
  for (const a of analysis.suggested_actions) {
    const [risk, cls] = RISK[a.risk] || [a.risk, ""];
    ul.append(el("li", { class: "action" },
      el("div", { class: "action-title" }, chip("Não executada"), chip(`Risco ${risk}`, cls), el("span", {}, a.action)),
      el("p", {}, a.reason, a.runbook ? ` Runbook: ${a.runbook.replace(/^runbook:\s*/i, "")}.` : "")));
  }
  return el("section", {}, el("h3", {}, "Ações sugeridas"), ul);
}

// Pergunta ao engenheiro: a resposta vira mensagem dele na mesma sessão e roda um turno novo.
// "fact" (a wiki não tinha o fato): a resposta é enviada como confirmação e gravada (com trava).
function answered(message, text) {
  const messages = state.current ? state.current.messages : [];
  const after = messages.slice(messages.indexOf(message) + 1);
  return after.find((m) => m.role === "engineer" && m.text.includes(`${text}:`)) || null;
}

function questionsBlock(message) {
  const list = message.questions || (message.missing_data_items || []).map((t) => ({ text: t, kind: "datum" }));
  return list.map(({ text, kind }) => {
    const answeredMsg = answered(message, text);
    const title = kind === "fact" ? "Não achei este fato na wiki nem na documentação: " : "Preciso deste dado para continuar: ";
    const card = el("div", { class: `alert alert-question${answeredMsg ? " answered" : ""}` },
      el("div", { class: "alert-head" }, icon(answeredMsg ? "ok" : "question"), el("p", {}, el("strong", {}, title), text)));
    if (answeredMsg) {
      card.append(el("p", { class: "source" }, `Respondido: ${answeredMsg.text.slice(answeredMsg.text.indexOf(":") + 1).trim()}`));
      return card;
    }
    const field = el("textarea", { rows: "1", "aria-label": `Resposta: ${text}`, placeholder: kind === "fact" ? "Escreva o valor confirmado" : "Escreva o dado aqui" });
    const button = el("button", { type: "submit", class: "button small" }, kind === "fact" ? "Confirmar e registrar" : "Responder");
    const error = el("p", { class: "source send-error", role: "alert", hidden: true });
    const send = async (event) => {
      event.preventDefault();
      const value = field.value.trim();
      if (!value) { field.focus(); return; }
      button.disabled = true; field.disabled = true; error.hidden = true;
      button.replaceChildren(el("span", { class: "dots", "aria-hidden": "true" }, el("span"), el("span"), el("span")), " Enviando");
      const messageText = kind === "fact" ? `Confirmado: ${text}: ${value}` : `${text}: ${value}`;
      const failure = await sendMessage(messageText);
      if (failure === null) {
        card.classList.add("answered");
        card.querySelector(".alert-head").firstChild.replaceWith(icon("ok"));
        form.replaceWith(el("p", { class: "source" }, `Respondido: ${value}`));
      } else {
        button.disabled = false; field.disabled = false;
        button.replaceChildren(kind === "fact" ? "Confirmar e registrar" : "Responder");
        error.textContent = `Não consegui enviar: ${failure}`; error.hidden = false;
      }
    };
    field.addEventListener("input", () => autoResize(field));
    field.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
    });
    const form = el("form", { class: "data-answer", onsubmit: send }, field, button);
    card.append(form, error);
    return card;
  });
}

function gapsBlock(message) {
  const items = message.gaps || [];
  const isNeutral = message.response && message.response.audit && message.response.audit.verdict === "neutral";
  if (!items.length && !isNeutral) return null;
  const investigated = (message.investigated || []).join(", ") || "nenhuma ferramenta";
  return el("div", { class: "alert alert-info" }, icon("analysis"),
    el("div", {},
      el("p", {}, el("strong", {}, "O que investiguei: "), investigated, "."),
      items.length ? el("p", {}, el("strong", {}, "O que faltou: "), items.join("; ")) : null,
      isNeutral ? el("p", {}, "O auditor deu veredito neutra: as evidências encontradas não bastam para confirmar a hipótese principal.") : null));
}

const VERDICT = {
  supports: ["apoia", "chip-ok", "as evidências sustentam a hipótese principal"],
  refutes: ["refuta", "chip-error", "as evidências contradizem a hipótese principal"],
  neutral: ["neutra", "chip-medium", "as evidências não bastam para a hipótese principal"],
};

function verdictLabel(verdict) {
  return (VERDICT[verdict] || [verdict])[0];
}

function verdictChip(verdict) {
  const [label, cls, explanation] = VERDICT[verdict] || [verdict, "", ""];
  return el("span", { class: `chip ${cls}`, title: explanation }, `Veredito: ${label}`);
}

function auditorBadge(response) {
  const a = response.audit;
  if (!a) return chip("Não auditada");
  const badge = a.approved
    ? el("span", { class: "chip chip-ok" }, icon("ok"), "Auditor aprovou")
    : el("span", { class: "chip chip-error" }, icon("alert"), "Auditor reprovou");
  return a.verdict ? el("span", { class: "chips" }, badge, verdictChip(a.verdict)) : badge;
}

const TECHNIQUE_STATUS = { ok: ["ok", "chip-ok"], failure: ["falhou", "chip-error"], not_applicable: ["não se aplica", ""] };

// As quatro técnicas do auditor, uma linha cada (trajetória, fatos, NLI, extração com Pydantic).
function techniquesBlock(techniques, collapsed) {
  const list = el("ul", { class: "techniques" }, techniques.map((t) => {
    const [label, cls] = TECHNIQUE_STATUS[t.status] || [t.status, ""];
    return el("li", {}, chip(label, cls), el("strong", {}, t.technique), el("span", { class: "muted" }, t.detail));
  }));
  if (!collapsed) return list;
  const ok = techniques.filter((t) => t.status === "ok").length;
  return el("details", { class: "auditor-techniques" }, el("summary", {}, `Auditoria em 4 técnicas: ${ok} de ${techniques.length} ok`), list);
}

function copyButton(text) {
  const button = el("button", { type: "button", class: "button small", "aria-label": "Copiar resposta" }, icon("copy"), "Copiar");
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.lastChild.textContent = "Copiado";
      announce("Resposta copiada.");
    } catch (e) {
      button.lastChild.textContent = "Não foi possível copiar";
    }
    setTimeout(() => { button.lastChild.textContent = "Copiar"; }, 2000);
  });
  return button;
}

function downloadButton(text) {
  return el("button", {
    type: "button", class: "button small",
    onclick: () => {
      const url = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
      const link = el("a", { href: url, download: `postmortem-${state.current.id.slice(0, 8)}.md` });
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
  }, icon("download"), "Baixar .md");
}

function agentCard(message) {
  const card = el("article", { class: "card", "aria-label": "Resposta do agente" });
  const r = message.response;
  if (!r) {
    card.append(el("div", { class: "alert alert-error", role: "alert" }, icon("alert"),
      el("div", {}, el("p", {}, el("strong", {}, "A investigação falhou. "), message.error || "Erro sem detalhes."),
        el("button", { type: "button", class: "button small", style: "margin-top:8px", onclick: retry }, "Tentar de novo"))));
    return card;
  }
  if (r.warning) {
    const reasons = (r.audit && r.audit.reasons) || [];
    card.append(el("div", { class: "alert alert-error", role: "alert" }, icon("alert"),
      el("div", {}, el("p", {}, el("strong", {}, "O auditor reprovou esta resposta. "), r.warning),
        reasons.length ? el("ul", {}, reasons.map((m) => el("li", {}, m))) : null)));
  }
  if (r.route === "pause" && message.pause) {
    card.append(pauseBlock(message));
    const team = teamBlock(message);
    if (team) card.append(team);
    card.append(el("footer", { class: "card-footer" }, el("span", {}, `${formatTime(message.created_at)} · ${formatSeconds(message.duration_ms || 0)}`)));
    return card;
  }
  card.append(...questionsBlock(message));
  const gapsNode = gapsBlock(message);
  if (gapsNode) card.append(gapsNode);
  let postmortemText = null;
  if (r.analysis) {
    const a = r.analysis;
    card.append(el("div", { class: "chips" },
      chip(`Severidade ${SEVERITY_LABEL[a.severity] || a.severity}`, a.severity === "alta" || a.severity === "critica" ? "chip-error" : a.severity === "media" ? "chip-medium" : ""),
      chip(a.category),
      causeStatusChip(message.cause_status)));
    card.append(el("p", {}, a.summary));
    card.append(causeBlock(a, message));
    card.append(...verificationBlocks(a));
    const team = teamBlock(message);
    if (team) card.append(team);
    if (a.next_steps && a.next_steps.length) {
      card.append(el("section", {}, el("h3", {}, "Próximos passos"), el("ol", {}, a.next_steps.map((p) => el("li", {}, p)))));
    }
    const actions = actionsBlock(a);
    if (actions) card.append(actions);
  } else if (r.fixed) {
    card.append(markdown(r.fixed.text));
    if (message.cause_to_confirm && !answered(message, "Confirmado")) {
      const button = el("button", { type: "button", class: "button primary" }, icon("ok"), "Confirmar esta causa");
      const error = el("p", { class: "source send-error", role: "alert", hidden: true });
      button.addEventListener("click", async () => {
        button.disabled = true;
        error.hidden = true;
        // O aviso entra no lugar do botão antes da espera, para o engenheiro ver o andamento.
        const notice = el("p", { class: "source", role: "status" }, "Enviando a confirmação…");
        button.replaceWith(notice);
        let finished = false;
        const failure = await sendMessage(`Confirmado: ${message.cause_to_confirm}`, {
          onGenerating: () => { notice.textContent = "Causa confirmada. Gerando o post-mortem…"; },
          onFinish: (category) => {
            finished = true;
            if (category === "generate_report") notice.textContent = "Causa confirmada. Post-mortem gerado.";
            else if (category === "postmortem_without_confirmation") {
              notice.textContent = "Causa confirmada, mas o post-mortem não saiu: faltou confirmação.";
            } else notice.textContent = "Causa confirmada, mas o post-mortem não saiu. Peça de novo.";
          },
        });
        if (failure !== null) {
          notice.replaceWith(button);
          button.disabled = false; error.textContent = `Não consegui enviar: ${failure}`; error.hidden = false;
        } else if (!finished) notice.textContent = "Causa confirmada.";
      });
      card.append(el("div", { class: "chips" }, button), error);
    }
    if (r.fixed.category === "generate_report" && r.fixed.text.includes("\n")) {
      postmortemText = r.fixed.text.replace(/^Post-mortem gerado em [^\n]*\n+/, "");
    }
  } else if (r.error) {
    card.append(el("div", { class: "alert alert-error", role: "alert" }, icon("alert"), el("p", {}, el("strong", {}, "Erro na investigação: "), r.error)));
  }
  const footer = el("footer", { class: "card-footer" }, auditorBadge(r),
    el("span", {}, `${formatTime(message.created_at)} · ${formatSeconds(message.duration_ms || 0)}`),
    el("span", { class: "spacer" }));
  if (postmortemText) footer.append(downloadButton(postmortemText));
  if (r.trajectory && r.trajectory.length) {
    footer.append(el("button", { type: "button", class: "button small", onclick: () => openAnalysis(message.id) }, icon("analysis"), "Ver análise"));
  }
  footer.append(copyButton(message.text || ""));
  if (message.techniques && message.techniques.length) card.append(techniquesBlock(message.techniques, true));
  card.append(footer);
  return card;
}

function messageNode(message) {
  if (message.role === "engineer") {
    return el("div", { class: "msg msg-engineer" }, el("span", { class: "sr-only" }, "Você disse:"), el("div", { class: "bubble" }, message.text));
  }
  return el("div", { class: "msg msg-agent" }, agentCard(message));
}

// ---------- conversa ----------

function renderConversation() {
  const s = state.current;
  $("title").textContent = s ? s.title : "Nova conversa";
  $("subtitle").textContent = s ? `${s.service || "serviço não informado"} · ${s.scenario_title}` : "";
  const messages = s ? s.messages : [];
  $("messages").replaceChildren(...messages.map(messageNode));
  $("empty").hidden = messages.length > 0;
  $("postmortem").disabled = !messages.some((m) => m.response && m.response.analysis);
  if (!messages.length) renderSuggestions();
  state.pinned = true;
  scrollToEnd(true);
}

function renderSuggestions() {
  const service = (state.current && state.current.service) || "o serviço";
  const texts = [
    `O ${service} está com erros desde as 14h. Qual a causa provável?`,
    `Teve deploy do ${service} antes do erro começar?`,
    "Isso já aconteceu antes? Qual foi a causa?",
    `O que eu confirmo antes de mexer no ${service}?`,
  ];
  $("suggestions").replaceChildren(...texts.map((t) =>
    el("button", { type: "button", class: "suggestion", onclick: () => sendMessage(t) }, t)));
}

async function openSession(id) {
  state.current = await api(`/api/sessoes/${id}`);
  const selectEl = $("scenario");
  if (selectEl.value !== state.current.scenario) selectEl.value = state.current.scenario;
  renderSessions();
  renderConversation();
  closeSidebarOnMobile();
  if (!$("analysis").hidden) renderAnalysis();
  $("input").focus();
}

async function newConversation() {
  const scenario = $("scenario").value;
  const created = await api("/api/sessoes", { method: "POST", body: JSON.stringify({ scenario }) });
  state.current = created;
  await refreshSessions();
  renderConversation();
  closeSidebarOnMobile();
  $("input").focus();
}

const WORKER_NAME = { observability: "Observabilidade", data: "Dados", code: "Código" };

// Texto de um passo do turno: etapa, delegação do Supervisor, achado de um especialista ou pausa.
function eventText(name, data) {
  if (name === "stage" || name === "progress") return data.text;
  if (name === "delegation") return `Supervisor chamou o especialista de ${WORKER_NAME[data.worker] || data.worker}`;
  if (name === "finding") {
    const who = WORKER_NAME[data.worker] || data.worker;
    if (data.status === "failure") return `${who} não conseguiu investigar`;
    return `${who}: ${data.hypothesis ? data.hypothesis.replaceAll("_", " ") : "sem hipótese"}${data.confidence ? ` (${Math.round(data.confidence * 100)}%)` : ""}`;
  }
  if (name === "pause") return "Aguardando a sua decisão";
  return null;
}

function typingIndicator() {
  const steps = el("ol", { class: "steps", "aria-label": "Passos da investigação" });
  const node = el("div", { class: "msg msg-agent", "aria-busy": "true" },
    el("div", { class: "card typing" },
      el("div", { class: "confidence" }, el("span", { class: "dots", "aria-hidden": "true" }, el("span"), el("span"), el("span")), "O agente está trabalhando"),
      steps));
  const addStep = (text) => {
    for (const li of steps.querySelectorAll("li.current")) {
      li.classList.remove("current");
      li.firstChild.replaceChildren(icon("ok"));
    }
    steps.append(el("li", { class: "current" }, el("span", { class: "step-mark", "aria-hidden": "true" }, "•"), text));
    scrollToEnd();
  };
  const addEvent = (name, data) => {
    const text = eventText(name, data);
    if (text) addStep(text);
  };
  addStep("Recebendo a mensagem");
  return { node, addStep, addEvent };
}

function lastEngineerText() {
  const messages = state.current ? state.current.messages : [];
  for (let i = messages.length - 1; i >= 0; i--) if (messages[i].role === "engineer") return messages[i].text;
  return null;
}

function retry() {
  const text = lastEngineerText();
  if (text) sendMessage(text);
}

function showKeyWarning(text) {
  const notice = $("key-warning");
  notice.replaceChildren(icon("alert"), el("p", {}, text));
  notice.hidden = false;
}

// O texto confirma exatamente a causa pendente da última mensagem do agente (nunca um fato).
function confirmsPendingCause(text) {
  const messages = state.current ? state.current.messages : [];
  const last = messages[messages.length - 1];
  if (!last || last.role === "engineer" || !last.cause_to_confirm) return false;
  // Ignora caixa, espaços e pontuação final: "Confirmado: O limite ... timeouts." também vale.
  const normalize = (t) => t.trim().replace(/[\s.;!]+$/u, "").replace(/\s+/g, " ").toLocaleLowerCase("pt-BR");
  return normalize(text) === normalize(`Confirmado: ${last.cause_to_confirm}`);
}

// Confirmar a causa pendente (botão ou "Confirmado:" digitado) gera o post-mortem em seguida.
// `requestPostmortem` usa `sendTurn`, então não há recursão. `callbacks.onGenerating()` avisa o início
// e `callbacks.onFinish(category)` entrega a category da resposta do post-mortem.
async function sendMessage(text, callbacks = null) {
  const confirmsCause = confirmsPendingCause(text);
  const id = state.current && state.current.id;
  const result = await sendTurn(text);
  if (result !== null || !confirmsCause || !id || !state.current || state.current.id !== id) return result;
  if (callbacks) callbacks.onGenerating();
  await requestPostmortem();
  if (!state.current || state.current.id !== id) return result;
  const last = state.current.messages[state.current.messages.length - 1];
  const fixedResponse = last && last.response && last.response.fixed;
  if (callbacks) callbacks.onFinish(fixedResponse ? fixedResponse.category : null);
  return result;
}

async function sendTurn(text) {
  text = text.trim();
  if (!text) return "mensagem vazia";
  if (state.sending) return "aguarde a resposta anterior terminar";
  if (!state.current) await newConversation();
  state.sending = true;
  updateSendButton();
  $("empty").hidden = true;
  const sessionId = state.current.id;
  let result = "sem resposta";
  const localMessage = { id: `local-${Date.now()}`, role: "engineer", text, created_at: new Date().toISOString() };
  state.current.messages.push(localMessage);
  $("messages").append(messageNode(localMessage));
  const typing = typingIndicator();
  $("messages").append(typing.node);
  state.pinned = true;
  scrollToEnd(true);
  announce("Mensagem enviada. O agente está investigando.");
  try {
    const response = await sendWithSteps(sessionId, text, (name, data) => typing.addEvent(name, data));
    state.current = await api(`/api/sessoes/${sessionId}`);
    const last = state.current.messages[state.current.messages.length - 1] || response;
    typing.node.replaceWith(messageNode(last));
    announce(last.error ? "A investigação falhou." : "Resposta do agente pronta.");
    result = last.error ? last.error : null;
    $("postmortem").disabled = !state.current.messages.some((m) => m.response && m.response.analysis);
    $("title").textContent = state.current.title;
    await refreshSessions();
    if (!$("analysis").hidden) renderAnalysis();
  } catch (error) {
    state.current.messages.pop();
    result = error.message;
    if (error.status === 503) showKeyWarning(error.message);
    typing.node.replaceWith(el("div", { class: "msg msg-agent" },
      el("div", { class: "card" }, el("div", { class: "alert alert-error", role: "alert" }, icon("alert"),
        el("p", {}, el("strong", {}, "Não consegui enviar a mensagem. "), error.message)))));
  } finally {
    state.sending = false;
    updateSendButton();
    scrollToEnd();
  }
  return result;
}

async function requestPostmortem() {
  if (!state.current || state.sending) return;
  await sendTurn("Gera o post-mortem deste incidente.");
}

// ---------- painel de análise ----------

function openAnalysis(messageId = null) {
  state.analysisMessage = messageId;
  $("analysis").hidden = false;
  $("open-analysis").setAttribute("aria-expanded", "true");
  renderAnalysis();
  $("close-analysis").focus();
}

function closeAnalysis() {
  $("analysis").hidden = true;
  $("open-analysis").setAttribute("aria-expanded", "false");
  $("open-analysis").focus();
}

function trajectoryBlock(steps) {
  if (!steps || !steps.length) return el("p", { class: "muted" }, "Este turno não chamou ferramentas.");
  return el("ol", { class: "trajectory" }, steps.map((p) => el("li", {},
    el("span", {}, TOOL_LABEL[p.tool_name] || p.tool_name, " ", el("code", {}, p.tool_name)),
    el("span", { class: "muted" }, `${p.duration_ms} ms`),
    p.error ? el("span", { class: "note" }, `Falhou: ${p.error}`) : null,
    p.fallback ? el("span", { class: "note" }, `Observação: ${p.fallback_reason || "resposta de reserva"}`) : null)));
}

function auditBlock(audit) {
  if (!audit) return el("p", { class: "muted" }, "Turno sem auditoria (resposta fixa ou sem investigação).");
  const verdict = audit.verdict ? VERDICT[audit.verdict] : null;
  const block = el("div", { class: "verdict-block" },
    verdict ? el("p", { class: `verdict-highlight ${verdict[1]}` },
      el("strong", {}, `Veredito: ${verdict[0]}`), el("span", {}, verdict[2])) : null,
    audit.downgraded_verdict ? el("p", { class: "source" },
      `O juiz disse "${audit.coherence ? verdictLabel(audit.coherence.verdict) : "?"}"; a checagem de fatos rebaixou o veredito.`) : null,
    audit.approved
      ? el("span", { class: "chip chip-ok" }, icon("ok"), "Aprovada")
      : el("span", { class: "chip chip-error" }, icon("alert"), "Reprovada"));
  if (audit.reasons && audit.reasons.length) block.append(el("ul", {}, audit.reasons.map((m) => el("li", {}, m))));
  if (audit.coherence) {
    block.append(el("p", { class: "source" }, `Coerência: ${verdictLabel(audit.coherence.verdict)}. ${audit.coherence.justification}`));
  }
  if (audit.checks && audit.checks.length) {
    const verifiable = audit.checks.filter((c) => c.assertion.key !== "other");
    const confirmedCount = verifiable.filter((c) => c.status === "confirmed").length;
    block.append(el("p", { class: "source" }, `Checagem de fatos: ${confirmedCount} de ${verifiable.length} afirmações verificáveis confirmadas.`));
    block.append(el("table", { class: "checks" },
      el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Afirmação"), el("th", { scope: "col" }, "Situação"))),
      el("tbody", {}, audit.checks.map((c) => el("tr", {},
        el("td", {}, c.assertion.text),
        el("td", {}, CHECK_STATUS[c.status] || c.status))))));
  }
  return block;
}

async function renderAnalysis() {
  const content = $("analysis-content");
  if (!state.current) { content.replaceChildren(el("p", { class: "muted" }, "Abra uma conversa.")); return; }
  const responses = state.current.messages.filter((m) => m.role === "agent" && m.response);
  if (!responses.length) {
    content.replaceChildren(el("p", { class: "muted" }, "Nenhuma resposta nesta conversa ainda."));
    return;
  }
  let turns = [];
  try { turns = await api(`/api/sessoes/${state.current.id}/analise`); } catch (e) { turns = []; }
  const audited = turns.filter((t) => t.audit_approved !== null);
  const approvedCount = audited.filter((t) => t.audit_approved).length;
  const average = turns.length ? turns.reduce((s, t) => s + t.duration_ms, 0) / turns.length : 0;
  const chosen = responses.find((m) => m.id === state.analysisMessage) || responses[responses.length - 1];
  const index = responses.indexOf(chosen);
  const selectEl = el("select", { id: "analysis-turn", onchange: (e) => { state.analysisMessage = e.target.value; renderAnalysis(); } },
    responses.map((m, i) => el("option", { value: m.id, selected: m.id === chosen.id },
      `${i + 1}. ${questionOf(m).slice(0, 60)}`)));
  content.replaceChildren(
    el("div", { class: "metrics" },
      el("div", { class: "metric" }, el("strong", {}, String(turns.length)), el("span", {}, "turnos")),
      el("div", { class: "metric" }, el("strong", {}, `${approvedCount}/${audited.length}`), el("span", {}, "aprovados")),
      el("div", { class: "metric" }, el("strong", {}, formatSeconds(average)), el("span", {}, "duração média"))),
    el("div", {}, el("label", { class: "label", for: "analysis-turn" }, "Turno"), selectEl),
    el("section", { class: "block" }, el("h3", {}, `Trajetória do turno ${index + 1}`), trajectoryBlock(chosen.response.trajectory)),
    el("section", { class: "block" }, el("h3", {}, "As 4 técnicas do auditor"),
      chosen.techniques && chosen.techniques.length ? techniquesBlock(chosen.techniques, false) : el("p", { class: "muted" }, "Turno sem auditoria.")),
    el("section", { class: "block" }, el("h3", {}, "Veredito do auditor"), auditBlock(chosen.response.audit)));
}

function questionOf(agentMessage) {
  const messages = state.current.messages;
  const i = messages.indexOf(agentMessage);
  for (let j = i - 1; j >= 0; j--) if (messages[j].role === "engineer") return messages[j].text;
  return "turno";
}

// ---------- tema ----------

function currentTheme() {
  const saved = document.documentElement.dataset.theme;
  if (saved) return saved;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function toggleTheme() {
  const newTheme = currentTheme() === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = newTheme;
  try { localStorage.setItem("theme", newTheme); } catch (e) { /* armazenamento bloqueado */ }
  $("theme").setAttribute("aria-label", newTheme === "dark" ? "Mudar para o tema claro" : "Mudar para o tema escuro");
}

// ---------- compositor ----------

function updateSendButton() {
  $("send").disabled = state.sending || !$("input").value.trim();
}

function autoResize(t, max = 200) {
  const border = t.offsetHeight - t.clientHeight;
  t.style.height = "auto";
  const total = t.scrollHeight + border;
  t.style.height = `${Math.min(total, max)}px`;
  t.style.overflowY = total > max ? "auto" : "hidden";
}

function adjustHeight() { autoResize($("input")); }

function bindEvents() {
  const input = $("input");
  input.addEventListener("input", () => { adjustHeight(); updateSendButton(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $("form").requestSubmit();
    }
  });
  $("form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value;
    if (!text.trim() || state.sending) return;
    input.value = "";
    adjustHeight();
    sendMessage(text);
  });
  scrollArea().addEventListener("scroll", () => { state.pinned = nearEnd(); }, { passive: true });
  $("new-conversation").addEventListener("click", () => newConversation().catch(showFailure));
  $("scenario").addEventListener("change", () => newConversation().catch(showFailure));
  $("postmortem").addEventListener("click", requestPostmortem);
  $("open-analysis").addEventListener("click", () => ($("analysis").hidden ? openAnalysis() : closeAnalysis()));
  $("close-analysis").addEventListener("click", closeAnalysis);
  $("theme").addEventListener("click", toggleTheme);
  $("open-sidebar").addEventListener("click", () => {
    $("sidebar").classList.add("open");
    $("scrim").hidden = false;
    $("open-sidebar").setAttribute("aria-expanded", "true");
    $("new-conversation").focus();
  });
  $("close-sidebar").addEventListener("click", closeSidebarOnMobile);
  $("scrim").addEventListener("click", closeSidebarOnMobile);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("analysis").hidden) closeAnalysis();
    else if ($("sidebar").classList.contains("open")) closeSidebarOnMobile();
  });
}

function showFailure(error) {
  showKeyWarning(`Falha ao falar com o servidor: ${error.message}`);
}

async function init() {
  bindEvents();
  try {
    const [serverState, scenarios] = await Promise.all([api("/api/estado"), api("/api/cenarios")]);
    if (!serverState.key_configured) {
      showKeyWarning("Chave de API não encontrada. Configure OPENAI_API_KEY no .env e reinicie o servidor.");
    }
    state.scenarios = scenarios;
    $("scenario").replaceChildren(...scenarios.map((c) => el("option", { value: c.id }, c.title)));
    if (serverState.default_scenario) $("scenario").value = serverState.default_scenario;
    await refreshSessions();
    if (state.sessions.length) await openSession(state.sessions[0].id);
    else await newConversation();
  } catch (error) {
    showFailure(error);
  }
}

init();
