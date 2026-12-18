// Front do agente de incidentes: JavaScript puro, sem build. Fala com a API em /api.
"use strict";

const $ = (id) => document.getElementById(id);
const estado = { cenarios: [], sessoes: [], atual: null, enviando: false, mensagemAnalise: null };

const SEVERIDADE = { baixa: "baixa", media: "média", alta: "alta", critica: "crítica" };
const RISCO = { low: ["baixo", "chip-ok"], medium: ["médio", "chip-medio"], high: ["alto", "chip-erro"] };
const STATUS_CHECAGEM = { confirmed: "confirmada", contradicted: "contraditória", unverified: "não verificada" };
const NOME_FERRAMENTA = {
  search_logs: "logs da loja", search_metrics: "métricas", list_deploys: "deploys",
  compare_versions: "diff entre versões", query_database_stats: "estatísticas do banco",
  query_memory: "incidentes anteriores", record_episode: "registro da causa",
  search_documentation: "documentação indexada", query_wiki: "wiki de fatos",
  record_fact: "registro de fato", suggest_action: "runbooks (ações sugeridas)",
  query_sql: "histórico de incidentes (SQL)",
};

// ---------- utilidades de DOM ----------

function el(tag, atributos = {}, ...filhos) {
  const no = document.createElement(tag);
  for (const [chave, valor] of Object.entries(atributos)) {
    if (valor === null || valor === undefined || valor === false) continue;
    if (chave === "classe") no.className = valor;
    else if (chave.startsWith("on")) no.addEventListener(chave.slice(2), valor);
    else no.setAttribute(chave, valor === true ? "" : valor);
  }
  for (const filho of filhos.flat()) {
    if (filho === null || filho === undefined || filho === false) continue;
    no.append(filho instanceof Node ? filho : document.createTextNode(String(filho)));
  }
  return no;
}

function icone(nome) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("aria-hidden", "true");
  const uso = document.createElementNS("http://www.w3.org/2000/svg", "use");
  uso.setAttribute("href", `#i-${nome}`);
  svg.append(uso);
  return svg;
}

function chip(texto, classe = "") {
  return el("span", { classe: `chip ${classe}` }, texto);
}

function anunciar(texto) {
  $("anuncio").textContent = "";
  setTimeout(() => { $("anuncio").textContent = texto; }, 50);
}

function hora(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}

function dataHora(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function segundos(ms) {
  return `${(ms / 1000).toFixed(1).replace(".", ",")} s`;
}

// Markdown mínimo e seguro: escapa o HTML antes de aplicar títulos, listas, negrito e código.
function markdown(texto) {
  const escapar = (t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const inline = (t) => escapar(t)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*]+)\*/g, "$1<em>$2</em>");
  const saida = [];
  let lista = null;
  let bloco = null;
  const fecharLista = () => { if (lista) { saida.push(`</${lista}>`); lista = null; } };
  for (const linha of texto.split("\n")) {
    if (linha.startsWith("```")) {
      fecharLista();
      if (bloco === null) { bloco = []; } else { saida.push(`<pre><code>${escapar(bloco.join("\n"))}</code></pre>`); bloco = null; }
      continue;
    }
    if (bloco !== null) { bloco.push(linha); continue; }
    const titulo = linha.match(/^(#{1,4})\s+(.*)$/);
    const item = linha.match(/^\s*[-*]\s+(.*)$/);
    const numerado = linha.match(/^\s*\d+[.)]\s+(.*)$/);
    if (titulo) { fecharLista(); saida.push(`<h3>${inline(titulo[2])}</h3>`); }
    else if (item || numerado) {
      const tipo = item ? "ul" : "ol";
      if (lista !== tipo) { fecharLista(); saida.push(`<${tipo}>`); lista = tipo; }
      saida.push(`<li>${inline((item || numerado)[1])}</li>`);
    } else if (linha.startsWith(">")) { fecharLista(); saida.push(`<blockquote class="evidencia">${inline(linha.replace(/^>\s?/, ""))}</blockquote>`); }
    else if (linha.trim() === "") { fecharLista(); }
    else { fecharLista(); saida.push(`<p>${inline(linha)}</p>`); }
  }
  fecharLista();
  if (bloco !== null) saida.push(`<pre><code>${escapar(bloco.join("\n"))}</code></pre>`);
  const div = el("div", { classe: "markdown" });
  div.innerHTML = saida.join("");
  return div;
}

// ---------- rolagem: ancorada embaixo, sem pular se a pessoa rolou para cima ----------

const rolagem = () => $("rolagem");
function pertoDoFim() {
  const r = rolagem();
  return r.scrollHeight - r.scrollTop - r.clientHeight < 80;
}
function irParaOFim(forcar = false) {
  const r = rolagem();
  if (forcar || estado.colado) r.scrollTop = r.scrollHeight;
}

// ---------- API ----------

async function api(caminho, opcoes = {}) {
  const resposta = await fetch(caminho, {
    headers: { "Content-Type": "application/json" },
    ...opcoes,
  });
  if (!resposta.ok) {
    let detalhe = `Erro ${resposta.status}`;
    try {
      const corpo = await resposta.json();
      if (typeof corpo.detail === "string") detalhe = corpo.detail;
      else if (Array.isArray(corpo.detail)) detalhe = "A mensagem está vazia ou é longa demais.";
    } catch (e) { /* corpo sem JSON */ }
    const erro = new Error(detalhe);
    erro.status = resposta.status;
    throw erro;
  }
  return resposta.json();
}

// Envia a mensagem e lê os passos por SSE (fetch + leitor; EventSource não aceita POST).
async function enviarComPassos(sessaoId, texto, aoPasso) {
  const resposta = await fetch(`/api/sessoes/${sessaoId}/mensagens/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: texto }),
  });
  if (!resposta.ok) {
    let detalhe = `Erro ${resposta.status}`;
    try { const corpo = await resposta.json(); if (typeof corpo.detail === "string") detalhe = corpo.detail; } catch (e) {}
    const erro = new Error(detalhe);
    erro.status = resposta.status;
    throw erro;
  }
  const leitor = resposta.body.getReader();
  const decodificador = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await leitor.read();
    if (done) break;
    buffer += decodificador.decode(value, { stream: true });
    let fim;
    while ((fim = buffer.indexOf("\n\n")) >= 0) {
      const bloco = buffer.slice(0, fim);
      buffer = buffer.slice(fim + 2);
      const campos = {};
      for (const linha of bloco.split("\n")) {
        const i = linha.indexOf(": ");
        if (i > 0) campos[linha.slice(0, i)] = linha.slice(i + 2);
      }
      const dados = JSON.parse(campos.data || "{}");
      if (campos.event === "step") aoPasso(dados);
      else return dados; // "response" ou "error": a mensagem final do agente
    }
  }
  throw new Error("A conexão terminou antes da resposta.");
}

// ---------- barra lateral ----------

function desenharSessoes() {
  const lista = $("sessoes");
  lista.replaceChildren();
  if (!estado.sessoes.length) {
    lista.append(el("li", { classe: "sessao-meta" }, "Nenhuma conversa ainda."));
    return;
  }
  for (const s of estado.sessoes) {
    const atual = estado.atual && estado.atual.id === s.id;
    const turnos = s.turns === 1 ? "1 resposta" : `${s.turns} respostas`;
    lista.append(el("li", {},
      el("button", { type: "button", "aria-current": atual ? "true" : "false", onclick: () => abrirSessao(s.id) },
        el("span", { classe: "sessao-titulo" }, s.title),
        el("span", { classe: "sessao-meta" }, `${s.service || s.scenario_title} · ${turnos} · ${hora(s.created_at)}`))));
  }
}

async function atualizarSessoes() {
  estado.sessoes = await api("/api/sessoes");
  desenharSessoes();
}

function fecharLateralNoCelular() {
  $("lateral").classList.remove("aberta");
  $("cortina").hidden = true;
  $("abrir-lateral").setAttribute("aria-expanded", "false");
}

// ---------- cartão de resposta do agente ----------

function blocoCausa(analise, mensagem) {
  const [principal, ...outras] = analise.hypotheses;
  const pct = Math.round(principal.confidence * 100);
  const secao = el("section", {},
    el("h3", {}, "Causa provável"),
    el("p", { classe: "causa" }, principal.cause),
    el("div", { classe: "confianca" },
      el("span", { classe: "barra", role: "img", "aria-label": `Confiança de ${pct}%` }, el("span", { style: `width:${pct}%` })),
      `Confiança ${pct}%`));
  if (principal.evidence) {
    secao.append(el("blockquote", { classe: "evidencia" }, el("strong", {}, "Evidência: "), principal.evidence));
  } else {
    secao.append(el("p", { classe: "fonte" }, "Sem evidência direta nos dados consultados."));
  }
  const fontes = mensagem.sources && mensagem.sources.length ? mensagem.sources.join(", ") : "texto do engenheiro";
  secao.append(el("p", { classe: "fonte" }, `Fonte: ${fontes} · consultado em ${dataHora(mensagem.created_at)}`));
  if (outras.length) {
    const detalhes = el("details", {}, el("summary", {}, `Outras hipóteses (${outras.length})`));
    const ul = el("ul", {});
    for (const h of outras) {
      ul.append(el("li", {}, el("strong", {}, h.cause), ` · confiança ${Math.round(h.confidence * 100)}%. `,
        el("span", { classe: "sutil" }, `Evidência: ${h.evidence || "sem evidência direta"}`),
        h.missing_item ? el("span", { classe: "sutil" }, ` Falta: ${h.missing_item}`) : null));
    }
    detalhes.append(ul);
    secao.append(detalhes);
  }
  return secao;
}

function blocoAcoes(analise) {
  if (!analise.suggested_actions || !analise.suggested_actions.length) return null;
  const ul = el("ul", { classe: "acoes-lista" });
  for (const a of analise.suggested_actions) {
    const [risco, classe] = RISCO[a.risk] || [a.risk, ""];
    ul.append(el("li", { classe: "acao" },
      el("div", { classe: "acao-titulo" }, chip("Não executada"), chip(`Risco ${risco}`, classe), el("span", {}, a.action)),
      el("p", {}, a.reason, a.runbook ? ` Runbook: ${a.runbook.replace(/^runbook:\s*/i, "")}.` : "")));
  }
  return el("section", {}, el("h3", {}, "Ações sugeridas"), ul);
}

// Pergunta ao engenheiro: a resposta vira mensagem dele na mesma sessão e roda um turno novo.
// "fact" (a wiki não tinha o fato): a resposta é enviada como confirmação e gravada (com trava).
function respondida(mensagem, texto) {
  const mensagens = estado.atual ? estado.atual.messages : [];
  const depois = mensagens.slice(mensagens.indexOf(mensagem) + 1);
  return depois.find((m) => m.role === "engineer" && m.text.includes(`${texto}:`)) || null;
}

function blocoPerguntas(mensagem) {
  const lista = mensagem.questions || (mensagem.missing_data_items || []).map((t) => ({ text: t, kind: "datum" }));
  return lista.map(({ text: texto, kind: tipo }) => {
    const ja = respondida(mensagem, texto);
    const titulo = tipo === "fact" ? "Não achei este fato na wiki nem na documentação: " : "Preciso deste dado para continuar: ";
    const cartao = el("div", { classe: `alerta alerta-pergunta${ja ? " respondida" : ""}` },
      el("div", { classe: "alerta-cabeca" }, icone(ja ? "ok" : "pergunta"), el("p", {}, el("strong", {}, titulo), texto)));
    if (ja) {
      cartao.append(el("p", { classe: "fonte" }, `Respondido: ${ja.text.slice(ja.text.indexOf(":") + 1).trim()}`));
      return cartao;
    }
    const campo = el("textarea", { rows: "1", "aria-label": `Resposta: ${texto}`, placeholder: tipo === "fact" ? "Escreva o valor confirmado" : "Escreva o dado aqui" });
    const botao = el("button", { type: "submit", classe: "botao pequeno" }, tipo === "fact" ? "Confirmar e registrar" : "Responder");
    const erro = el("p", { classe: "fonte erro-envio", role: "alert", hidden: true });
    const enviar = async (evento) => {
      evento.preventDefault();
      const valor = campo.value.trim();
      if (!valor) { campo.focus(); return; }
      botao.disabled = true; campo.disabled = true; erro.hidden = true;
      botao.replaceChildren(el("span", { classe: "pontos", "aria-hidden": "true" }, el("span"), el("span"), el("span")), " Enviando");
      const texto_msg = tipo === "fact" ? `Confirmado: ${texto}: ${valor}` : `${texto}: ${valor}`;
      const falha = await enviarMensagem(texto_msg);
      if (falha === null) {
        cartao.classList.add("respondida");
        cartao.querySelector(".alerta-cabeca").firstChild.replaceWith(icone("ok"));
        formulario.replaceWith(el("p", { classe: "fonte" }, `Respondido: ${valor}`));
      } else {
        botao.disabled = false; campo.disabled = false;
        botao.replaceChildren(tipo === "fact" ? "Confirmar e registrar" : "Responder");
        erro.textContent = `Não consegui enviar: ${falha}`; erro.hidden = false;
      }
    };
    campo.addEventListener("input", () => autoajustar(campo));
    campo.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); formulario.requestSubmit(); }
    });
    const formulario = el("form", { classe: "resposta-dado", onsubmit: enviar }, campo, botao);
    cartao.append(formulario, erro);
    return cartao;
  });
}

function blocoLacunas(mensagem) {
  const itens = mensagem.gaps || [];
  const neutra = mensagem.response && mensagem.response.audit && mensagem.response.audit.verdict === "neutral";
  if (!itens.length && !neutra) return null;
  const investigado = (mensagem.investigated || []).join(", ") || "nenhuma ferramenta";
  return el("div", { classe: "alerta alerta-info" }, icone("analise"),
    el("div", {},
      el("p", {}, el("strong", {}, "O que investiguei: "), investigado, "."),
      itens.length ? el("p", {}, el("strong", {}, "O que faltou: "), itens.join("; ")) : null,
      neutra ? el("p", {}, "O auditor deu veredito neutra: as evidências encontradas não bastam para confirmar a hipótese principal.") : null));
}

const VEREDITO = {
  supports: ["apoia", "chip-ok", "as evidências sustentam a hipótese principal"],
  refutes: ["refuta", "chip-erro", "as evidências contradizem a hipótese principal"],
  neutral: ["neutra", "chip-medio", "as evidências não bastam para a hipótese principal"],
};

function rotuloVeredito(veredito) {
  return (VEREDITO[veredito] || [veredito])[0];
}

function chipVeredito(veredito) {
  const [rotulo, classe, explicacao] = VEREDITO[veredito] || [veredito, "", ""];
  return el("span", { classe: `chip ${classe}`, title: explicacao }, `Veredito: ${rotulo}`);
}

function seloAuditor(resposta) {
  const a = resposta.audit;
  if (!a) return chip("Não auditada");
  const selo = a.approved
    ? el("span", { classe: "chip chip-ok" }, icone("ok"), "Auditor aprovou")
    : el("span", { classe: "chip chip-erro" }, icone("alerta"), "Auditor reprovou");
  return a.verdict ? el("span", { classe: "chips" }, selo, chipVeredito(a.verdict)) : selo;
}

const STATUS_TECNICA = { ok: ["ok", "chip-ok"], failure: ["falhou", "chip-erro"], not_applicable: ["não se aplica", ""] };

// As quatro técnicas do auditor, uma linha cada (trajetória, fatos, NLI, extração com Pydantic).
function blocoTecnicas(tecnicas, recolhido) {
  const lista = el("ul", { classe: "tecnicas" }, tecnicas.map((t) => {
    const [rotulo, classe] = STATUS_TECNICA[t.status] || [t.status, ""];
    return el("li", {}, chip(rotulo, classe), el("strong", {}, t.technique), el("span", { classe: "sutil" }, t.detail));
  }));
  if (!recolhido) return lista;
  const ok = tecnicas.filter((t) => t.status === "ok").length;
  return el("details", { classe: "tecnicas-auditor" }, el("summary", {}, `Auditoria em 4 técnicas: ${ok} de ${tecnicas.length} ok`), lista);
}

function botaoCopiar(texto) {
  const botao = el("button", { type: "button", classe: "botao pequeno", "aria-label": "Copiar resposta" }, icone("copiar"), "Copiar");
  botao.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(texto);
      botao.lastChild.textContent = "Copiado";
      anunciar("Resposta copiada.");
    } catch (e) {
      botao.lastChild.textContent = "Não foi possível copiar";
    }
    setTimeout(() => { botao.lastChild.textContent = "Copiar"; }, 2000);
  });
  return botao;
}

function botaoBaixar(texto) {
  return el("button", {
    type: "button", classe: "botao pequeno",
    onclick: () => {
      const url = URL.createObjectURL(new Blob([texto], { type: "text/markdown" }));
      const link = el("a", { href: url, download: `postmortem-${estado.atual.id.slice(0, 8)}.md` });
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
  }, icone("baixar"), "Baixar .md");
}

function cartaoAgente(mensagem) {
  const cartao = el("article", { classe: "cartao", "aria-label": "Resposta do agente" });
  const r = mensagem.response;
  if (!r) {
    cartao.append(el("div", { classe: "alerta alerta-erro", role: "alert" }, icone("alerta"),
      el("div", {}, el("p", {}, el("strong", {}, "A investigação falhou. "), mensagem.error || "Erro sem detalhes."),
        el("button", { type: "button", classe: "botao pequeno", style: "margin-top:8px", onclick: tentarDeNovo }, "Tentar de novo"))));
    return cartao;
  }
  if (r.warning) {
    const motivos = (r.audit && r.audit.reasons) || [];
    cartao.append(el("div", { classe: "alerta alerta-erro", role: "alert" }, icone("alerta"),
      el("div", {}, el("p", {}, el("strong", {}, "O auditor reprovou esta resposta. "), r.warning),
        motivos.length ? el("ul", {}, motivos.map((m) => el("li", {}, m))) : null)));
  }
  cartao.append(...blocoPerguntas(mensagem));
  const lacunasNo = blocoLacunas(mensagem);
  if (lacunasNo) cartao.append(lacunasNo);
  let textoPostmortem = null;
  if (r.analysis) {
    const a = r.analysis;
    cartao.append(el("div", { classe: "chips" },
      chip(`Severidade ${SEVERIDADE[a.severity] || a.severity}`, a.severity === "alta" || a.severity === "critica" ? "chip-erro" : a.severity === "media" ? "chip-medio" : ""),
      chip(a.category)));
    cartao.append(el("p", {}, a.summary));
    cartao.append(blocoCausa(a, mensagem));
    if (a.next_steps && a.next_steps.length) {
      cartao.append(el("section", {}, el("h3", {}, "Próximos passos"), el("ol", {}, a.next_steps.map((p) => el("li", {}, p)))));
    }
    const acoes = blocoAcoes(a);
    if (acoes) cartao.append(acoes);
  } else if (r.fixed) {
    cartao.append(markdown(r.fixed.text));
    if (mensagem.cause_to_confirm && !respondida(mensagem, "Confirmado")) {
      const botao = el("button", { type: "button", classe: "botao primario" }, icone("ok"), "Confirmar esta causa");
      const erro = el("p", { classe: "fonte erro-envio", role: "alert", hidden: true });
      botao.addEventListener("click", async () => {
        botao.disabled = true;
        erro.hidden = true;
        // O aviso entra no lugar do botão antes da espera, para o engenheiro ver o andamento.
        const aviso = el("p", { classe: "fonte", role: "status" }, "Enviando a confirmação…");
        botao.replaceWith(aviso);
        let terminou = false;
        const falha = await enviarMensagem(`Confirmado: ${mensagem.cause_to_confirm}`, {
          gerando: () => { aviso.textContent = "Causa confirmada. Gerando o post-mortem…"; },
          fim: (category) => {
            terminou = true;
            if (category === "generate_report") aviso.textContent = "Causa confirmada. Post-mortem gerado.";
            else if (category === "postmortem_without_confirmation") {
              aviso.textContent = "Causa confirmada, mas o post-mortem não saiu: faltou confirmação.";
            } else aviso.textContent = "Causa confirmada, mas o post-mortem não saiu. Peça de novo.";
          },
        });
        if (falha !== null) {
          aviso.replaceWith(botao);
          botao.disabled = false; erro.textContent = `Não consegui enviar: ${falha}`; erro.hidden = false;
        } else if (!terminou) aviso.textContent = "Causa confirmada.";
      });
      cartao.append(el("div", { classe: "chips" }, botao), erro);
    }
    if (r.fixed.category === "generate_report" && r.fixed.text.includes("\n")) {
      textoPostmortem = r.fixed.text.replace(/^Post-mortem gerado em [^\n]*\n+/, "");
    }
  } else if (r.error) {
    cartao.append(el("div", { classe: "alerta alerta-erro", role: "alert" }, icone("alerta"), el("p", {}, el("strong", {}, "Erro na investigação: "), r.error)));
  }
  const rodape = el("footer", { classe: "cartao-rodape" }, seloAuditor(r),
    el("span", {}, `${hora(mensagem.created_at)} · ${segundos(mensagem.duration_ms || 0)}`),
    el("span", { classe: "espaco" }));
  if (textoPostmortem) rodape.append(botaoBaixar(textoPostmortem));
  if (r.trajectory && r.trajectory.length) {
    rodape.append(el("button", { type: "button", classe: "botao pequeno", onclick: () => abrirAnalise(mensagem.id) }, icone("analise"), "Ver análise"));
  }
  rodape.append(botaoCopiar(mensagem.text || ""));
  if (mensagem.techniques && mensagem.techniques.length) cartao.append(blocoTecnicas(mensagem.techniques, true));
  cartao.append(rodape);
  return cartao;
}

function noMensagem(mensagem) {
  if (mensagem.role === "engineer") {
    return el("div", { classe: "msg msg-eng" }, el("span", { classe: "sr-only" }, "Você disse:"), el("div", { classe: "bolha" }, mensagem.text));
  }
  return el("div", { classe: "msg msg-agente" }, cartaoAgente(mensagem));
}

// ---------- conversa ----------

function desenharConversa() {
  const s = estado.atual;
  $("titulo").textContent = s ? s.title : "Nova conversa";
  $("subtitulo").textContent = s ? `${s.service || "serviço não informado"} · ${s.scenario_title}` : "";
  const mensagens = s ? s.messages : [];
  $("mensagens").replaceChildren(...mensagens.map(noMensagem));
  $("vazio").hidden = mensagens.length > 0;
  $("postmortem").disabled = !mensagens.some((m) => m.response && m.response.analysis);
  if (!mensagens.length) desenharSugestoes();
  estado.colado = true;
  irParaOFim(true);
}

function desenharSugestoes() {
  const servico = (estado.atual && estado.atual.service) || "o serviço";
  const textos = [
    `O ${servico} está com erros desde as 14h. Qual a causa provável?`,
    `Teve deploy do ${servico} antes do erro começar?`,
    "Isso já aconteceu antes? Qual foi a causa?",
    `O que eu confirmo antes de mexer no ${servico}?`,
  ];
  $("sugestoes").replaceChildren(...textos.map((t) =>
    el("button", { type: "button", classe: "sugestao", onclick: () => enviarMensagem(t) }, t)));
}

async function abrirSessao(id) {
  estado.atual = await api(`/api/sessoes/${id}`);
  const seletor = $("cenario");
  if (seletor.value !== estado.atual.scenario) seletor.value = estado.atual.scenario;
  desenharSessoes();
  desenharConversa();
  fecharLateralNoCelular();
  if (!$("analise").hidden) desenharAnalise();
  $("entrada").focus();
}

async function novaConversa() {
  const cenario = $("cenario").value;
  const criada = await api("/api/sessoes", { method: "POST", body: JSON.stringify({ scenario: cenario }) });
  estado.atual = criada;
  await atualizarSessoes();
  desenharConversa();
  fecharLateralNoCelular();
  $("entrada").focus();
}

function indicadorDigitando() {
  const passos = el("ol", { classe: "passos", "aria-label": "Passos da investigação" });
  const no = el("div", { classe: "msg msg-agente", "aria-busy": "true" },
    el("div", { classe: "cartao digitando" },
      el("div", { classe: "confianca" }, el("span", { classe: "pontos", "aria-hidden": "true" }, el("span"), el("span"), el("span")), "O agente está trabalhando"),
      passos));
  const adicionar = (texto) => {
    for (const li of passos.querySelectorAll("li.atual")) {
      li.classList.remove("atual");
      li.firstChild.replaceChildren(icone("ok"));
    }
    passos.append(el("li", { classe: "atual" }, el("span", { classe: "passo-marca", "aria-hidden": "true" }, "•"), texto));
    irParaOFim();
  };
  adicionar("Recebendo a mensagem");
  return { no, adicionar };
}

function ultimaPerguntaSemResposta() {
  const mensagens = estado.atual ? estado.atual.messages : [];
  for (let i = mensagens.length - 1; i >= 0; i--) if (mensagens[i].role === "engineer") return mensagens[i].text;
  return null;
}

function tentarDeNovo() {
  const texto = ultimaPerguntaSemResposta();
  if (texto) enviarMensagem(texto);
}

function mostrarAvisoChave(texto) {
  const aviso = $("aviso-chave");
  aviso.replaceChildren(icone("alerta"), el("p", {}, texto));
  aviso.hidden = false;
}

// O texto confirma exatamente a causa pendente da última mensagem do agente (nunca um fato).
function confirmaCausaPendente(texto) {
  const mensagens = estado.atual ? estado.atual.messages : [];
  const ultima = mensagens[mensagens.length - 1];
  if (!ultima || ultima.role === "engineer" || !ultima.cause_to_confirm) return false;
  // Ignora caixa, espaços e pontuação final: "Confirmado: O limite ... timeouts." também vale.
  const normaliza = (t) => t.trim().replace(/[\s.;!]+$/u, "").replace(/\s+/g, " ").toLocaleLowerCase("pt-BR");
  return normaliza(texto) === normaliza(`Confirmado: ${ultima.cause_to_confirm}`);
}

// Confirmar a causa pendente (botão ou "Confirmado:" digitado) gera o post-mortem em seguida.
// `pedirPostmortem` usa `enviarTurno`, então não há recursão. `avisos.gerando()` avisa o início
// e `avisos.fim(category)` entrega a category da resposta do post-mortem.
async function enviarMensagem(texto, avisos = null) {
  const confirmaCausa = confirmaCausaPendente(texto);
  const id = estado.atual && estado.atual.id;
  const resultado = await enviarTurno(texto);
  if (resultado !== null || !confirmaCausa || !id || !estado.atual || estado.atual.id !== id) return resultado;
  if (avisos) avisos.gerando();
  await pedirPostmortem();
  if (!estado.atual || estado.atual.id !== id) return resultado;
  const ultima = estado.atual.messages[estado.atual.messages.length - 1];
  const fixa = ultima && ultima.response && ultima.response.fixed;
  if (avisos) avisos.fim(fixa ? fixa.category : null);
  return resultado;
}

async function enviarTurno(texto) {
  texto = texto.trim();
  if (!texto) return "mensagem vazia";
  if (estado.enviando) return "aguarde a resposta anterior terminar";
  if (!estado.atual) await novaConversa();
  estado.enviando = true;
  atualizarBotaoEnviar();
  $("vazio").hidden = true;
  const sessaoId = estado.atual.id;
  let resultado = "sem resposta";
  const local = { id: `local-${Date.now()}`, role: "engineer", text: texto, created_at: new Date().toISOString() };
  estado.atual.messages.push(local);
  $("mensagens").append(noMensagem(local));
  const digitando = indicadorDigitando();
  $("mensagens").append(digitando.no);
  estado.colado = true;
  irParaOFim(true);
  anunciar("Mensagem enviada. O agente está investigando.");
  try {
    const resposta = await enviarComPassos(sessaoId, texto, (passo) => digitando.adicionar(passo.text));
    estado.atual = await api(`/api/sessoes/${sessaoId}`);
    const ultima = estado.atual.messages[estado.atual.messages.length - 1] || resposta;
    digitando.no.replaceWith(noMensagem(ultima));
    anunciar(ultima.error ? "A investigação falhou." : "Resposta do agente pronta.");
    resultado = ultima.error ? ultima.error : null;
    $("postmortem").disabled = !estado.atual.messages.some((m) => m.response && m.response.analysis);
    $("titulo").textContent = estado.atual.title;
    await atualizarSessoes();
    if (!$("analise").hidden) desenharAnalise();
  } catch (erro) {
    estado.atual.messages.pop();
    resultado = erro.message;
    if (erro.status === 503) mostrarAvisoChave(erro.message);
    digitando.no.replaceWith(el("div", { classe: "msg msg-agente" },
      el("div", { classe: "cartao" }, el("div", { classe: "alerta alerta-erro", role: "alert" }, icone("alerta"),
        el("p", {}, el("strong", {}, "Não consegui enviar a mensagem. "), erro.message)))));
  } finally {
    estado.enviando = false;
    atualizarBotaoEnviar();
    irParaOFim();
  }
  return resultado;
}

async function pedirPostmortem() {
  if (!estado.atual || estado.enviando) return;
  await enviarTurno("Gera o post-mortem deste incidente.");
}

// ---------- painel de análise ----------

function abrirAnalise(mensagemId = null) {
  estado.mensagemAnalise = mensagemId;
  $("analise").hidden = false;
  $("abrir-analise").setAttribute("aria-expanded", "true");
  desenharAnalise();
  $("fechar-analise").focus();
}

function fecharAnalise() {
  $("analise").hidden = true;
  $("abrir-analise").setAttribute("aria-expanded", "false");
  $("abrir-analise").focus();
}

function blocoTrajetoria(passos) {
  if (!passos || !passos.length) return el("p", { classe: "sutil" }, "Este turno não chamou ferramentas.");
  return el("ol", { classe: "trajetoria" }, passos.map((p) => el("li", {},
    el("span", {}, NOME_FERRAMENTA[p.tool_name] || p.tool_name, " ", el("code", {}, p.tool_name)),
    el("span", { classe: "sutil" }, `${p.duration_ms} ms`),
    p.error ? el("span", { classe: "nota" }, `Falhou: ${p.error}`) : null,
    p.fallback ? el("span", { classe: "nota" }, `Observação: ${p.fallback_reason || "resposta de reserva"}`) : null)));
}

function blocoAuditoria(auditoria) {
  if (!auditoria) return el("p", { classe: "sutil" }, "Turno sem auditoria (resposta fixa ou sem investigação).");
  const veredito = auditoria.verdict ? VEREDITO[auditoria.verdict] : null;
  const bloco = el("div", { classe: "veredito-bloco" },
    veredito ? el("p", { classe: `veredito-destaque ${veredito[1]}` },
      el("strong", {}, `Veredito: ${veredito[0]}`), el("span", {}, veredito[2])) : null,
    auditoria.downgraded_verdict ? el("p", { classe: "fonte" },
      `O juiz disse "${auditoria.coherence ? rotuloVeredito(auditoria.coherence.verdict) : "?"}"; a checagem de fatos rebaixou o veredito.`) : null,
    auditoria.approved
      ? el("span", { classe: "chip chip-ok" }, icone("ok"), "Aprovada")
      : el("span", { classe: "chip chip-erro" }, icone("alerta"), "Reprovada"));
  if (auditoria.reasons && auditoria.reasons.length) bloco.append(el("ul", {}, auditoria.reasons.map((m) => el("li", {}, m))));
  if (auditoria.coherence) {
    bloco.append(el("p", { classe: "fonte" }, `Coerência: ${rotuloVeredito(auditoria.coherence.verdict)}. ${auditoria.coherence.justification}`));
  }
  if (auditoria.checks && auditoria.checks.length) {
    const verificaveis = auditoria.checks.filter((c) => c.assertion.key !== "other");
    const confirmadas = verificaveis.filter((c) => c.status === "confirmed").length;
    bloco.append(el("p", { classe: "fonte" }, `Checagem de fatos: ${confirmadas} de ${verificaveis.length} afirmações verificáveis confirmadas.`));
    bloco.append(el("table", { classe: "checagens" },
      el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Afirmação"), el("th", { scope: "col" }, "Situação"))),
      el("tbody", {}, auditoria.checks.map((c) => el("tr", {},
        el("td", {}, c.assertion.text),
        el("td", {}, STATUS_CHECAGEM[c.status] || c.status))))));
  }
  return bloco;
}

async function desenharAnalise() {
  const conteudo = $("analise-conteudo");
  if (!estado.atual) { conteudo.replaceChildren(el("p", { classe: "sutil" }, "Abra uma conversa.")); return; }
  const respostas = estado.atual.messages.filter((m) => m.role === "agent" && m.response);
  if (!respostas.length) {
    conteudo.replaceChildren(el("p", { classe: "sutil" }, "Nenhuma resposta nesta conversa ainda."));
    return;
  }
  let turnos = [];
  try { turnos = await api(`/api/sessoes/${estado.atual.id}/analise`); } catch (e) { turnos = []; }
  const auditados = turnos.filter((t) => t.audit_approved !== null);
  const aprovados = auditados.filter((t) => t.audit_approved).length;
  const media = turnos.length ? turnos.reduce((s, t) => s + t.duration_ms, 0) / turnos.length : 0;
  const escolhida = respostas.find((m) => m.id === estado.mensagemAnalise) || respostas[respostas.length - 1];
  const indice = respostas.indexOf(escolhida);
  const seletor = el("select", { id: "turno-analise", onchange: (e) => { estado.mensagemAnalise = e.target.value; desenharAnalise(); } },
    respostas.map((m, i) => el("option", { value: m.id, selected: m.id === escolhida.id },
      `${i + 1}. ${perguntaDe(m).slice(0, 60)}`)));
  conteudo.replaceChildren(
    el("div", { classe: "metricas" },
      el("div", { classe: "metrica" }, el("strong", {}, String(turnos.length)), el("span", {}, "turnos")),
      el("div", { classe: "metrica" }, el("strong", {}, `${aprovados}/${auditados.length}`), el("span", {}, "aprovados")),
      el("div", { classe: "metrica" }, el("strong", {}, segundos(media)), el("span", {}, "duração média"))),
    el("div", {}, el("label", { classe: "rotulo", for: "turno-analise" }, "Turno"), seletor),
    el("section", { classe: "bloco" }, el("h3", {}, `Trajetória do turno ${indice + 1}`), blocoTrajetoria(escolhida.response.trajectory)),
    el("section", { classe: "bloco" }, el("h3", {}, "As 4 técnicas do auditor"),
      escolhida.techniques && escolhida.techniques.length ? blocoTecnicas(escolhida.techniques, false) : el("p", { classe: "sutil" }, "Turno sem auditoria.")),
    el("section", { classe: "bloco" }, el("h3", {}, "Veredito do auditor"), blocoAuditoria(escolhida.response.audit)));
}

function perguntaDe(mensagemAgente) {
  const mensagens = estado.atual.messages;
  const i = mensagens.indexOf(mensagemAgente);
  for (let j = i - 1; j >= 0; j--) if (mensagens[j].role === "engineer") return mensagens[j].text;
  return "turno";
}

// ---------- tema ----------

function temaAtual() {
  const salvo = document.documentElement.dataset.tema;
  if (salvo) return salvo;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "escuro" : "claro";
}

function alternarTema() {
  const novo = temaAtual() === "escuro" ? "claro" : "escuro";
  document.documentElement.dataset.tema = novo;
  try { localStorage.setItem("tema", novo); } catch (e) { /* armazenamento bloqueado */ }
  $("tema").setAttribute("aria-label", novo === "escuro" ? "Mudar para o tema claro" : "Mudar para o tema escuro");
}

// ---------- compositor ----------

function atualizarBotaoEnviar() {
  $("enviar").disabled = estado.enviando || !$("entrada").value.trim();
}

function autoajustar(t, max = 200) {
  const borda = t.offsetHeight - t.clientHeight;
  t.style.height = "auto";
  const total = t.scrollHeight + borda;
  t.style.height = `${Math.min(total, max)}px`;
  t.style.overflowY = total > max ? "auto" : "hidden";
}

function ajustarAltura() { autoajustar($("entrada")); }

function ligarEventos() {
  const entrada = $("entrada");
  entrada.addEventListener("input", () => { ajustarAltura(); atualizarBotaoEnviar(); });
  entrada.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $("formulario").requestSubmit();
    }
  });
  $("formulario").addEventListener("submit", (e) => {
    e.preventDefault();
    const texto = entrada.value;
    if (!texto.trim() || estado.enviando) return;
    entrada.value = "";
    ajustarAltura();
    enviarMensagem(texto);
  });
  rolagem().addEventListener("scroll", () => { estado.colado = pertoDoFim(); }, { passive: true });
  $("nova").addEventListener("click", () => novaConversa().catch(mostrarFalha));
  $("cenario").addEventListener("change", () => novaConversa().catch(mostrarFalha));
  $("postmortem").addEventListener("click", pedirPostmortem);
  $("abrir-analise").addEventListener("click", () => ($("analise").hidden ? abrirAnalise() : fecharAnalise()));
  $("fechar-analise").addEventListener("click", fecharAnalise);
  $("tema").addEventListener("click", alternarTema);
  $("abrir-lateral").addEventListener("click", () => {
    $("lateral").classList.add("aberta");
    $("cortina").hidden = false;
    $("abrir-lateral").setAttribute("aria-expanded", "true");
    $("nova").focus();
  });
  $("fechar-lateral").addEventListener("click", fecharLateralNoCelular);
  $("cortina").addEventListener("click", fecharLateralNoCelular);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("analise").hidden) fecharAnalise();
    else if ($("lateral").classList.contains("aberta")) fecharLateralNoCelular();
  });
}

function mostrarFalha(erro) {
  mostrarAvisoChave(`Falha ao falar com o servidor: ${erro.message}`);
}

async function iniciar() {
  ligarEventos();
  try {
    const [situacao, cenarios] = await Promise.all([api("/api/estado"), api("/api/cenarios")]);
    if (!situacao.key_configured) {
      mostrarAvisoChave("Chave de API não encontrada. Configure OPENAI_API_KEY no .env e reinicie o servidor.");
    }
    estado.cenarios = cenarios;
    $("cenario").replaceChildren(...cenarios.map((c) => el("option", { value: c.id }, c.title)));
    if (situacao.default_scenario) $("cenario").value = situacao.default_scenario;
    await atualizarSessoes();
    if (estado.sessoes.length) await abrirSessao(estado.sessoes[0].id);
    else await novaConversa();
  } catch (erro) {
    mostrarFalha(erro);
  }
}

iniciar();
