"use strict";

/* ------------------------------------------------------------------ utilidades */

const estado = {
  config: null,
  usuario: null,
  tela: "escala",
  labId: null,
  semana: null, // ISO da segunda-feira exibida
  pendentes: 0,
  prefill: null,
};

const raiz = document.getElementById("principal");
const menu = document.getElementById("menu");
const caixaAviso = document.getElementById("aviso");

function h(tag, attrs = {}, ...filhos) {
  const el = document.createElement(tag);
  for (const [chave, valor] of Object.entries(attrs)) {
    if (valor === false || valor == null) continue;
    if (chave === "class") el.className = valor;
    else if (chave.startsWith("on")) el.addEventListener(chave.slice(2), valor);
    else el.setAttribute(chave, valor === true ? "" : valor);
  }
  for (const filho of filhos.flat(Infinity)) {
    if (filho == null || filho === false) continue;
    el.append(filho instanceof Node ? filho : document.createTextNode(String(filho)));
  }
  return el;
}

async function api(caminho, { metodo = "GET", corpo } = {}) {
  const resp = await fetch("/api" + caminho, {
    method: metodo,
    headers: corpo ? { "Content-Type": "application/json" } : {},
    body: corpo ? JSON.stringify(corpo) : undefined,
    credentials: "same-origin",
  });
  let dados = {};
  try { dados = await resp.json(); } catch (_) { /* resposta sem corpo */ }
  if (!resp.ok) {
    const erro = new Error(dados.erro || "Não foi possível concluir a operação.");
    erro.status = resp.status;
    erro.dados = dados;
    throw erro;
  }
  return dados;
}

let temporizadorAviso = null;
function aviso(mensagem, tipo = "ok") {
  clearTimeout(temporizadorAviso);
  caixaAviso.textContent = mensagem;
  caixaAviso.className = "aviso " + tipo;
  caixaAviso.hidden = false;
  if (tipo === "ok") temporizadorAviso = setTimeout(() => { caixaAviso.hidden = true; }, 6000);
}
function limparAviso() { caixaAviso.hidden = true; }

function isoLocal(d) {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const dia = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${dia}`;
}
function dataDeIso(iso) {
  const [a, m, d] = iso.split("-").map(Number);
  return new Date(a, m - 1, d);
}
function somarDias(iso, n) {
  const d = dataDeIso(iso);
  d.setDate(d.getDate() + n);
  return isoLocal(d);
}
function segundaDe(iso) {
  const d = dataDeIso(iso);
  const dif = (d.getDay() + 6) % 7;
  d.setDate(d.getDate() - dif);
  return isoLocal(d);
}
const NOMES_DIA = ["Domingo", "Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado"];
function dataBr(iso) {
  const [a, m, d] = iso.split("-");
  return `${d}/${m}/${a}`;
}
function diaCurto(iso) {
  const d = dataDeIso(iso);
  return `${NOMES_DIA[d.getDay()]} ${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}`;
}
function dataExtensa(iso) {
  return `${NOMES_DIA[dataDeIso(iso).getDay()]}, ${dataBr(iso)}`;
}
function horarioDaAula(n) {
  const g = estado.config.grade.find((x) => x.aula === n);
  return g ? `${g.nome} (${g.inicio} às ${g.fim})` : `${n}ª aula`;
}
function rotuloAulas(aulas) {
  return aulas.map(horarioDaAula).join("; ");
}

/* ------------------------------------------------------------------ navegação */

function montarMenu() {
  const itens = [["escala", "Escala"], ["feriados", "Feriados"]];
  if (estado.usuario) {
    const mod = estado.usuario.papel === "moderador";
    itens.push(["nova", mod ? "Nova reserva" : "Nova solicitação"], ["minhas", mod ? "Minhas reservas" : "Minhas solicitações"]);
    if (estado.usuario.papel === "moderador") {
      itens.push(["moderacao", "Moderação"], ["admin", "Laboratórios"]);
    }
  }
  menu.replaceChildren(
    ...itens.map(([chave, rotulo]) => {
      const botao = h("button", {
        type: "button",
        "aria-current": estado.tela === chave ? "page" : false,
        onclick: () => ir(chave),
      }, rotulo);
      if (chave === "moderacao" && estado.pendentes > 0) {
        botao.append(h("span", { class: "distintivo", "aria-label": `${estado.pendentes} pendentes` }, estado.pendentes));
      }
      return botao;
    }),
  );
  if (estado.usuario) {
    menu.append(
      h("button", { type: "button", onclick: sair }, `Sair (${primeiroNome(estado.usuario.nome)})`),
    );
  } else {
    menu.append(h("button", {
      type: "button",
      "aria-current": estado.tela === "entrar" ? "page" : false,
      onclick: () => ir("entrar"),
    }, "Entrar ou cadastrar"));
  }
}

function primeiroNome(nome) { return nome.split(" ")[0]; }

async function ir(tela, opcoes = {}) {
  limparAviso();
  if (opcoes.prefill) estado.prefill = opcoes.prefill;
  if (tela !== "nova") estado.editar = null;
  const exigeLogin = ["nova", "minhas", "moderacao", "admin"];
  if (exigeLogin.includes(tela) && !estado.usuario) tela = "entrar";
  if ((tela === "moderacao" || tela === "admin") && estado.usuario?.papel !== "moderador") tela = "escala";
  estado.tela = tela;
  await atualizarPendentes();
  montarMenu();
  raiz.replaceChildren(h("p", { class: "carregando" }, "Carregando..."));
  try {
    const telas = { escala: telaEscala, feriados: telaFeriados, entrar: telaEntrar, nova: telaNova, minhas: telaMinhas, moderacao: telaModeracao, admin: telaAdmin };
    await telas[tela]();
  } catch (erro) {
    raiz.replaceChildren(h("div", { class: "vazio" }, erro.message));
  }
  if (opcoes.foco !== false) raiz.focus({ preventScroll: true });
}

async function atualizarPendentes() {
  if (estado.usuario?.papel !== "moderador") { estado.pendentes = 0; return; }
  try {
    const r = await api("/moderacao?status=pendente");
    estado.pendentes = r.pendentes;
  } catch (_) { estado.pendentes = 0; }
}

async function sair() {
  await api("/logout", { metodo: "POST", corpo: {} });
  estado.usuario = null;
  await ir("escala");
  aviso("Você saiu do sistema.");
}

/* ------------------------------------------------------------------ escala (consulta online) */

async function telaEscala() {
  const cfg = estado.config;
  if (!cfg.laboratorios.length) {
    raiz.replaceChildren(h("div", { class: "vazio" }, "Nenhum laboratório cadastrado."));
    return;
  }
  if (!estado.labId || !cfg.laboratorios.some((l) => l.id === estado.labId)) estado.labId = cfg.laboratorios[0].id;
  if (!estado.semana) estado.semana = segundaDe(cfg.hoje);

  const seletor = h("select", { id: "lab", onchange: (e) => { estado.labId = Number(e.target.value); desenhar(); } },
    cfg.laboratorios.map((l) => h("option", { value: l.id, selected: l.id === estado.labId }, l.nome)));
  const rotuloSemana = h("strong", { "aria-live": "polite" });
  const area = h("div");

  const barra = h("div", { class: "barra" },
    h("div", {}, h("label", { for: "lab" }, "Laboratório"), seletor),
    h("button", { class: "botao claro", type: "button", onclick: () => { estado.semana = somarDias(estado.semana, -7); desenhar(); } }, "Semana anterior"),
    h("button", { class: "botao claro", type: "button", onclick: () => { estado.semana = segundaDe(cfg.hoje); desenhar(); } }, "Esta semana"),
    h("button", { class: "botao claro", type: "button", onclick: () => { estado.semana = somarDias(estado.semana, 7); desenhar(); } }, "Próxima semana"),
    rotuloSemana,
  );

  raiz.replaceChildren(
    h("h1", {}, "Escala dos laboratórios"),
    h("p", { class: "sub" }, "Consulta pública das reservas aprovadas pela moderação. Entre no sistema para solicitar um horário."),
    barra, area,
    h("div", { class: "legenda" },
      h("span", { class: "l-livre" }, "Livre"),
      h("span", { class: "l-ocupada" }, "Reservado"),
      h("span", { class: "l-pendente" }, "Sua solicitação aguardando moderação"),
      h("span", { class: "l-feriado" }, "Feriado ou dia sem aula")),
  );

  async function desenhar() {
    try {
      const dados = await api(`/escala?lab=${estado.labId}&inicio=${estado.semana}`);
      rotuloSemana.textContent = `${dataBr(dados.dias[0])} a ${dataBr(dados.dias[4])}`;
      area.replaceChildren(tabelaEscala(dados));
    } catch (erro) {
      area.replaceChildren(h("div", { class: "vazio" }, erro.message));
    }
  }
  await desenhar();
}

function tabelaEscala(dados) {
  const cfg = estado.config;
  const mapa = new Map();
  for (const r of dados.reservas) mapa.set(`${r.data}|${r.aula}`, r);
  const fer = dados.feriados || {};

  const cab = h("tr", {}, h("th", { scope: "col" }, "Horário"),
    dados.dias.map((d) => h("th", { scope: "col", class: d === cfg.hoje ? "hoje" : false },
      diaCurto(d), fer[d] ? h("small", { class: "nome-feriado" }, fer[d].nome) : null)));

  const linhas = cfg.grade.map((g) => {
    const rotuloHora = h("th", { scope: "row", class: "hora" }, g.nome, h("small", {}, `${g.inicio} às ${g.fim}`));
    if (g.tipo === "intervalo") {
      return h("tr", { class: "intervalo" }, rotuloHora, h("td", { colspan: 5 }, "Intervalo"));
    }
    return h("tr", {}, rotuloHora, dados.dias.map((dia) => {
      const r = mapa.get(`${dia}|${g.aula}`);
      const passado = dia < cfg.hoje;
      if (r) {
        const pend = r.estado === "pendente_minha";
        return h("td", { class: `celula ${pend ? "pendente" : "ocupada"}${passado ? " passado" : ""}` },
          h("span", { class: "prof" }, r.professor),
          h("span", { class: "comp" }, r.componente),
          h("span", { class: "meta" }, [r.turma, r.tipo, r.semanal ? "Semanal" : null].filter(Boolean).join(" · ")),
          pend ? h("span", { class: "selo" }, "Aguardando moderação") : null);
      }
      if (fer[dia]) return h("td", { class: "celula feriado", title: fer[dia].nome }, "Sem aula");
      if (passado) return h("td", { class: "celula passado" });
      const podeSolicitar = estado.usuario != null;
      return h("td", { class: "celula" }, podeSolicitar
        ? h("button", {
            type: "button", class: "livre-botao",
            "aria-label": `Solicitar ${g.nome} em ${dataExtensa(dia)}`,
            onclick: () => ir("nova", { prefill: { data: dia, aula: g.aula, lab: dados.laboratorio.id } }),
          }, "Livre, solicitar")
        : h("span", { class: "livre" }, "Livre"));
    }));
  });

  return h("div", { class: "rolagem" },
    h("table", { class: "escala" },
      h("caption", { class: "sr" }, `Escala semanal de ${dados.laboratorio.nome}`),
      h("thead", {}, cab), h("tbody", {}, linhas)));
}

/* ------------------------------------------------------------------ feriados */

const ROTULO_TIPO_DIA = { feriado: "Feriado", facultativo: "Ponto facultativo", sem_aula: "Dia sem aula" };

async function telaFeriados() {
  const anoAtual = Number(estado.config.hoje.slice(0, 4));
  const corpoTabela = h("tbody");
  const seletor = h("select", { id: "ano", onchange: () => carregar() },
    [anoAtual - 1, anoAtual, anoAtual + 1].map((a) => h("option", { value: a, selected: a === anoAtual }, a)));

  async function carregar() {
    const r = await api(`/feriados?ano=${seletor.value}`);
    corpoTabela.replaceChildren(...r.feriados.map((f) => h("tr", {},
      h("td", {}, dataBr(f.data)),
      h("td", {}, dataExtensa(f.data).split(",")[0]),
      h("td", {}, f.nome),
      h("td", {}, ROTULO_TIPO_DIA[f.tipo] || f.tipo))));
  }

  raiz.replaceChildren(
    h("h1", {}, "Feriados e dias sem aula"),
    h("p", { class: "sub" }, "Nestes dias o laboratório não recebe reservas. Em reservas semanais, essas datas são ignoradas automaticamente. A moderação pode cadastrar outros dias, como feriados municipais e recessos."),
    h("div", { class: "barra" }, h("div", {}, h("label", { for: "ano" }, "Ano"), seletor)),
    h("div", { class: "rolagem" },
      h("table", { class: "escala tabela-simples" },
        h("thead", {}, h("tr", {}, ["Data", "Dia", "Descrição", "Tipo"].map((t) => h("th", { scope: "col" }, t)))),
        corpoTabela)),
  );
  await carregar();
}

/* ------------------------------------------------------------------ entrar e cadastrar */

async function telaEntrar() {
  let modo = "entrar";
  const caixa = h("div", { class: "cartao auth" });

  function desenhar() {
    const entrando = modo === "entrar";
    const form = h("form", { novalidate: true, onsubmit: enviar },
      h("div", { class: "abas" },
        h("button", { type: "button", class: `botao ${entrando ? "" : "claro"}`, onclick: () => { modo = "entrar"; desenhar(); } }, "Entrar"),
        h("button", { type: "button", class: `botao ${entrando ? "claro" : ""}`, onclick: () => { modo = "cadastro"; desenhar(); } }, "Criar usuário")),
      entrando ? null : h("div", {}, h("label", { for: "nome" }, "Nome completo"), h("input", { id: "nome", name: "nome", autocomplete: "name", required: true, maxlength: 80 })),
      h("div", {}, h("label", { for: "email" }, "E-mail"), h("input", { id: "email", name: "email", type: "email", autocomplete: "email", required: true })),
      h("div", {}, h("label", { for: "senha" }, "Senha ", entrando ? null : h("span", { class: "dica" }, "(mínimo de 8 caracteres)")),
        h("input", { id: "senha", name: "senha", type: "password", autocomplete: entrando ? "current-password" : "new-password", required: true })),
      h("p", {}, h("button", { class: "botao", type: "submit" }, entrando ? "Entrar" : "Criar usuário e entrar")),
    );
    caixa.replaceChildren(h("h1", {}, entrando ? "Entrar" : "Criar usuário"),
      h("p", { class: "sub" }, entrando ? "Use o e-mail e a senha cadastrados." : "Professores criam o próprio usuário para solicitar o laboratório."),
      form);
  }

  async function enviar(ev) {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const botao = ev.target.querySelector("button[type=submit]");
    botao.disabled = true;
    try {
      const corpo = { email: f.get("email"), senha: f.get("senha") };
      if (modo === "cadastro") corpo.nome = f.get("nome");
      const r = await api(modo === "cadastro" ? "/cadastro" : "/login", { metodo: "POST", corpo });
      estado.usuario = r.usuario;
      await ir(estado.usuario.papel === "moderador" ? "moderacao" : "nova");
      aviso(`Bem-vindo(a), ${primeiroNome(r.usuario.nome)}.`);
    } catch (erro) {
      aviso(erro.message, "erro");
      botao.disabled = false;
    }
  }

  desenhar();
  raiz.replaceChildren(caixa);
}

/* ------------------------------------------------------------------ nova solicitação */

function diasEntre(a, b) {
  return Math.round((dataDeIso(b) - dataDeIso(a)) / 86400000);
}
function nomeDiaSemana(iso) {
  const i = dataDeIso(iso).getDay();
  return i >= 1 && i <= 5 ? `${NOMES_DIA[i].toLowerCase()}-feira` : NOMES_DIA[i].toLowerCase();
}
function descreverConflitos(lista, total) {
  const mostra = lista.slice(0, 5).map((c) => `${dataBr(c.data)}, ${c.aula}ª aula (${c.professor}, ${c.componente})`);
  const resto = (total || lista.length) - mostra.length;
  return mostra.join("; ") + (resto > 0 ? ` e mais ${resto}` : "") + ".";
}

async function telaNova() {
  const cfg = estado.config;
  const edit = estado.editar || null;
  estado.editar = null;
  const mod = estado.usuario.papel === "moderador";
  const pre = edit
    ? { lab: edit.laboratorio_id, data: edit.datas[0] || edit.data, aulas: edit.aulas }
    : (estado.prefill || {});
  estado.prefill = null;

  const campoLab = h("select", { id: "lab", name: "laboratorio_id", required: true },
    cfg.laboratorios.map((l) => h("option", { value: l.id, selected: l.id === (pre.lab || estado.labId) }, l.nome)));
  const maxData = somarDias(cfg.hoje, cfg.dias_antecedencia_max);
  const campoData = h("input", { id: "data", name: "data", type: "date", required: true, min: edit ? false : cfg.hoje, max: edit ? false : maxData, value: pre.data || "" });
  const blocoAulas = h("div", { class: "aulas-opcoes", role: "group", "aria-labelledby": "rot-aulas" });
  const avisoData = h("p", { class: "dica", "aria-live": "polite" });

  const chkRepetir = h("input", { type: "checkbox", id: "repetir" });
  const campoAte = h("input", { id: "ate", type: "date" });
  const resumoRepeticao = h("p", { class: "dica", "aria-live": "polite" });
  const blocoAte = h("div", { class: "repetir-ate", hidden: true },
    h("label", { for: "ate" }, "Repetir até"), campoAte, resumoRepeticao);

  const campos = {
    professor: h("input", { id: "professor", name: "professor", required: true, maxlength: 80, value: edit ? edit.professor : (mod ? "" : estado.usuario.nome), placeholder: mod ? "Nome do professor responsável" : "" }),
    componente: h("input", { id: "componente", name: "componente", required: true, maxlength: 80, placeholder: "Ex.: Programação Web", value: edit ? edit.componente : "" }),
    turma: h("input", { id: "turma", name: "turma", maxlength: 30, placeholder: "Ex.: 3º ano A", value: edit ? edit.turma : "" }),
    tipo: h("select", { id: "tipo", name: "tipo_id", required: true },
      h("option", { value: "" }, "Selecione"),
      cfg.tipos.map((t) => h("option", { value: t.id, selected: !!edit && t.nome === edit.tipo }, t.nome))),
    obs: h("textarea", { id: "obs", name: "observacao", maxlength: 300, placeholder: "Quantidade de alunos, softwares necessários etc." }, edit ? edit.observacao : ""),
  };

  let ocupadas = new Set();
  let diaFechado = null;

  function pintarAulas(marcadas = []) {
    blocoAulas.replaceChildren(...cfg.grade.filter((g) => g.tipo === "aula").map((g) => {
      const reservada = ocupadas.has(g.aula);
      const bloqueada = diaFechado != null || reservada;
      const cx = h("input", { type: "checkbox", name: "aula", value: g.aula, disabled: bloqueada, checked: !bloqueada && marcadas.includes(g.aula) });
      const nota = diaFechado != null ? " (sem aula)" : reservada ? " (já reservada)" : "";
      const rotulo = h("label", { class: `aula-opcao${bloqueada ? " ocupada" : ""}${cx.checked ? " marcada" : ""}` },
        cx, h("span", {}, `${g.nome}, ${g.inicio} às ${g.fim}`, nota));
      cx.addEventListener("change", () => rotulo.classList.toggle("marcada", cx.checked));
      return rotulo;
    }));
  }

  function atualizarRepeticao() {
    blocoAte.hidden = !chkRepetir.checked;
    if (!chkRepetir.checked) return;
    if (!campoData.value) { resumoRepeticao.textContent = "Escolha primeiro a data inicial."; return; }
    campoAte.min = somarDias(campoData.value, 7);
    campoAte.max = somarDias(campoData.value, cfg.max_repeticao_dias);
    if (!campoAte.value || campoAte.value < campoAte.min || campoAte.value > campoAte.max) {
      campoAte.value = somarDias(campoData.value, 175);
    }
    const n = Math.floor(diasEntre(campoData.value, campoAte.value) / 7) + 1;
    resumoRepeticao.textContent =
      `Serão reservadas até ${n} datas, sempre às ${nomeDiaSemana(campoData.value)}s. Feriados e dias sem aula são ignorados automaticamente. A repetição pode durar até 1 ano.`;
  }

  async function consultarOcupacao() {
    const marcadas = [...blocoAulas.querySelectorAll("input:checked")].map((i) => Number(i.value));
    ocupadas = new Set();
    diaFechado = null;
    avisoData.textContent = "";
    if (campoData.value) {
      const d = dataDeIso(campoData.value);
      if (d.getDay() === 0 || d.getDay() === 6) {
        diaFechado = "fim de semana";
        avisoData.textContent = "O laboratório funciona de segunda a sexta-feira.";
      } else {
        try {
          const r = await api(`/escala?lab=${campoLab.value}&inicio=${campoData.value}`);
          const feriado = r.feriados[campoData.value];
          if (feriado) {
            diaFechado = feriado.nome;
            avisoData.textContent = `${feriado.nome}. O laboratório não funciona neste dia.`;
          } else {
            if (!edit) r.reservas.filter((x) => x.data === campoData.value && x.estado === "aprovada").forEach((x) => ocupadas.add(x.aula));
            if (ocupadas.size) avisoData.textContent = `Aulas já reservadas neste dia: ${[...ocupadas].sort().map((a) => a + "ª").join(", ")}.`;
          }
        } catch (_) { /* a validação final ocorre no servidor */ }
      }
    }
    pintarAulas(marcadas);
    atualizarRepeticao();
  }

  campoLab.addEventListener("change", consultarOcupacao);
  campoData.addEventListener("change", consultarOcupacao);
  if (edit && edit.recorrente) { chkRepetir.checked = true; campoAte.value = edit.repetir_ate || ""; }
  chkRepetir.addEventListener("change", atualizarRepeticao);
  campoAte.addEventListener("change", atualizarRepeticao);

  const form = h("form", { novalidate: true, onsubmit: enviar },
    h("div", { class: "grade-form" },
      h("div", {}, h("label", { for: "lab" }, "Laboratório"), campoLab,
        mod ? h("p", { class: "dica" }, "Falta um laboratório? ", h("a", { href: "#", onclick: (e) => { e.preventDefault(); ir("admin"); } }, "Cadastrar novo laboratório")) : null),
      h("div", {}, h("label", { for: "data" }, "Data"), campoData, avisoData),
      h("div", { class: "largo" }, h("label", { id: "rot-aulas" }, "Aulas ", h("span", { class: "dica" }, "(marque uma ou mais)")), blocoAulas),
      h("div", { class: "largo caixa-repetir" },
        h("label", { class: "aula-opcao", for: "repetir" }, chkRepetir,
          h("span", {}, "Repetir toda semana, no mesmo dia da semana e nas mesmas aulas")),
        blocoAte),
      h("div", {}, h("label", { for: "professor" }, "Nome do professor"), campos.professor),
      h("div", {}, h("label", { for: "componente" }, "Componente curricular"), campos.componente),
      h("div", {}, h("label", { for: "turma" }, "Turma ", h("span", { class: "dica" }, "(opcional)")), campos.turma),
      h("div", {}, h("label", { for: "tipo" }, "Tipo de atividade"), campos.tipo),
      h("div", { class: "largo" }, h("label", { for: "obs" }, "Observações ", h("span", { class: "dica" }, "(opcional)")), campos.obs),
    ),
    h("p", {}, h("button", { class: "botao", type: "submit" }, edit ? "Salvar alterações" : mod ? "Publicar na escala" : "Enviar para moderação")),
  );

  async function enviar(ev) {
    ev.preventDefault();
    const aulas = [...blocoAulas.querySelectorAll("input:checked")].map((i) => Number(i.value));
    if (!campoData.value) { aviso("Informe a data.", "erro"); campoData.focus(); return; }
    if (diaFechado) { aviso("Escolha um dia útil que não seja feriado nem dia sem aula.", "erro"); campoData.focus(); return; }
    if (!aulas.length) { aviso("Marque ao menos uma aula.", "erro"); return; }
    if (!campos.tipo.value) { aviso("Escolha o tipo de atividade.", "erro"); campos.tipo.focus(); return; }
    if (chkRepetir.checked && !campoAte.value) { aviso("Informe até quando a reserva se repete.", "erro"); campoAte.focus(); return; }
    const botao = form.querySelector("button[type=submit]");
    botao.disabled = true;
    try {
      const corpo = {
        laboratorio_id: Number(campoLab.value), aulas,
        professor: campos.professor.value, componente: campos.componente.value, turma: campos.turma.value,
        tipo_id: Number(campos.tipo.value), observacao: campos.obs.value,
      };
      if (edit) {
        const mudouData = campoData.value !== (edit.datas[0] || edit.data);
        const mudouSerie = chkRepetir.checked !== edit.recorrente || (chkRepetir.checked && campoAte.value !== edit.repetir_ate);
        if (mudouData || mudouSerie) {
          corpo.data = campoData.value;
          corpo.repetir = chkRepetir.checked;
          if (chkRepetir.checked) corpo.repetir_ate = campoAte.value;
        }
        const re = await api(`/solicitacoes/${edit.id}/editar`, { metodo: "POST", corpo });
        await ir("moderacao");
        aviso(re.ignoradas.length ? "Reserva atualizada. Ignoradas por feriado: " + re.ignoradas.map((i) => `${dataBr(i.data).slice(0, 5)} (${i.nome})`).join(", ") + "." : "Reserva atualizada.");
        return;
      }
      corpo.data = campoData.value;
      corpo.repetir = chkRepetir.checked;
      if (chkRepetir.checked) corpo.repetir_ate = campoAte.value;
      const r = await api("/solicitacoes", { metodo: "POST", corpo });
      estado.labId = Number(campoLab.value);
      let msg = r.total_datas > 1 ? `Solicitação enviada para ${r.total_datas} datas.` : "Solicitação enviada.";
      if (r.ignoradas.length) {
        msg += " Ignoradas por feriado ou dia sem aula: " +
          r.ignoradas.map((i) => `${dataBr(i.data).slice(0, 5)} (${i.nome})`).join(", ") + ".";
      }
      msg += r.status === "aprovada" ? " Já está publicada na escala." : " Ela aparecerá na escala depois que a moderação aprovar.";
      await ir(r.status === "aprovada" ? "escala" : "minhas");
      aviso(msg);
    } catch (erro) {
      const detalhe = erro.dados?.conflitos?.length
        ? " Conflitos: " + descreverConflitos(erro.dados.conflitos, erro.dados.total_conflitos)
        : "";
      aviso(erro.message + detalhe, "erro");
      botao.disabled = false;
    }
  }

  raiz.replaceChildren(
    h("h1", {}, edit ? `Editar reserva nº ${edit.id}` : mod ? "Nova reserva de laboratório" : "Nova solicitação de laboratório"),
    h("p", { class: "sub" }, edit
      ? "Altere laboratório, aulas, professor, componente ou datas. Se mudar a data ou a repetição, as datas da reserva são refeitas."
      : mod ? "Como moderador, a reserva é publicada na escala imediatamente, sem precisar de aprovação."
      : "Depois do envio, a moderação analisa o pedido. Quando aprovado, o horário aparece na escala pública, inclusive nas semanas seguintes se você marcar a repetição."),
    h("div", { class: "cartao" }, form),
  );
  pintarAulas(pre.aulas || (pre.aula ? [pre.aula] : []));
  if (pre.data) await consultarOcupacao();
  if (edit) atualizarRepeticao();
  if (pre.aula) {
    const alvo = blocoAulas.querySelector(`input[value="${pre.aula}"]`);
    if (alvo && !alvo.disabled) { alvo.checked = true; alvo.closest("label").classList.add("marcada"); }
  }
}

/* ------------------------------------------------------------------ minhas solicitações */

function cartaoSolicitacao(s, { acoes = null, mostrarSolicitante = false } = {}) {
  const quando = s.recorrente && s.datas.length > 1
    ? ["Repetição", `Toda ${nomeDiaSemana(s.datas[0])}, de ${dataBr(s.datas[0])} a ${dataBr(s.datas[s.datas.length - 1])} (${s.datas.length} datas)`]
    : ["Data", dataExtensa(s.data)];
  const linhas = [
    ["Laboratório", s.laboratorio],
    quando,
    ["Aulas", rotuloAulas(s.aulas)],
    ["Professor", s.professor],
    ["Componente", s.componente],
    s.turma ? ["Turma", s.turma] : null,
    ["Tipo de atividade", s.tipo],
    s.observacao ? ["Observações", s.observacao] : null,
    mostrarSolicitante ? ["Solicitante", `${s.solicitante} (${s.solicitante_email})`] : null,
    s.motivo ? [s.status === "recusada" ? "Motivo da recusa" : "Observação da moderação", s.motivo] : null,
  ].filter(Boolean);

  return h("article", { class: "item" },
    h("div", { class: "item-topo" },
      h("span", { class: "item-titulo" }, `Solicitação nº ${s.id}`),
      h("span", { class: `selo-status ${s.status}` }, s.status_rotulo)),
    h("dl", {}, linhas.map(([t, v]) => [h("dt", {}, t), h("dd", {}, v)])),
    s.conflitos?.length
      ? h("div", { class: "alerta-conflito", role: "alert" },
          "Conflito com reserva já aprovada: ", descreverConflitos(s.conflitos, s.total_conflitos))
      : null,
    acoes,
  );
}

function botoesCancelar(s, futuras, depois) {
  const botoes = [];
  if (s.recorrente && futuras.length > 1) {
    const seletor = h("select", { "aria-label": `Data a cancelar na reserva ${s.id}` },
      futuras.map((d) => h("option", { value: d }, dataExtensa(d))));
    botoes.push(seletor, h("button", {
      class: "botao claro pequeno", type: "button",
      onclick: async () => {
        if (!confirm(`Cancelar somente ${dataBr(seletor.value)}? As demais datas continuam reservadas.`)) return;
        try {
          await api(`/solicitacoes/${s.id}/cancelar-data`, { metodo: "POST", corpo: { data: seletor.value } });
          await depois();
          aviso("Data cancelada. As demais continuam reservadas.");
        } catch (erro) { aviso(erro.message, "erro"); }
      },
    }, "Cancelar só esta data"));
  }
  botoes.push(h("button", {
    class: "botao perigo pequeno", type: "button",
    onclick: async () => {
      const texto = s.recorrente && s.datas.length > 1
        ? "Cancelar TODAS as datas desta reserva semanal? Os horários serão liberados."
        : "Cancelar esta reserva? Se já estiver aprovada, o horário será liberado.";
      if (!confirm(texto)) return;
      try {
        await api(`/solicitacoes/${s.id}/cancelar`, { metodo: "POST", corpo: {} });
        await depois();
        aviso("Reserva cancelada.");
      } catch (erro) { aviso(erro.message, "erro"); }
    },
  }, s.recorrente && s.datas.length > 1 ? "Cancelar toda a série" : "Cancelar reserva"));
  return botoes;
}

async function telaMinhas() {
  const r = await api("/solicitacoes/minhas");
  const hoje = estado.config.hoje;
  const itens = r.solicitacoes.map((s) => {
    const futuras = s.datas.filter((d) => d >= hoje);
    const ativa = s.status === "pendente" || s.status === "aprovada";
    const botoes = ativa && futuras.length ? botoesCancelar(s, futuras, () => ir("minhas", { foco: false })) : null;
    const acoes = botoes ? h("div", { class: "acoes" }, botoes) : null;
    return cartaoSolicitacao(s, { acoes });
  });
  raiz.replaceChildren(
    h("h1", {}, "Minhas solicitações"),
    h("p", { class: "sub" }, "Acompanhe o andamento dos seus pedidos."),
    h("p", {}, h("button", { class: "botao", type: "button", onclick: () => ir("nova") }, "Nova solicitação")),
    itens.length ? itens : h("div", { class: "vazio" }, "Você ainda não fez nenhuma solicitação."),
  );
}

/* ------------------------------------------------------------------ moderação */

async function telaModeracao() {
  let filtro = "pendente";
  const lista = h("div");
  const seletor = h("select", { id: "filtro", onchange: (e) => { filtro = e.target.value; carregar(); } },
    [["pendente", "Aguardando moderação"], ["aprovada", "Aprovadas"], ["recusada", "Recusadas"], ["cancelada", "Canceladas"], ["todas", "Todas"]]
      .map(([v, t]) => h("option", { value: v }, t)));

  async function carregar() {
    const r = await api(`/moderacao?status=${filtro}`);
    estado.pendentes = r.pendentes;
    montarMenu();
    lista.replaceChildren(...(r.solicitacoes.length
      ? r.solicitacoes.map(cartaoModeracao)
      : [h("div", { class: "vazio" }, "Nenhuma solicitação nesta lista.")]));
  }

  function cartaoModeracao(s) {
    let acoes = null;
    if (s.status === "pendente") {
      const motivo = h("input", { type: "text", maxlength: 300, placeholder: "Motivo (obrigatório para recusar)", "aria-label": `Motivo da moderação da solicitação ${s.id}` });
      const decidir = async (acao) => {
        try {
          await api(`/moderacao/${s.id}`, { metodo: "POST", corpo: { acao, motivo: motivo.value } });
          aviso(acao === "aprovar" ? "Solicitação aprovada e publicada na escala." : "Solicitação recusada.");
          await carregar();
        } catch (erro) {
          const det = erro.dados?.conflitos?.length ? " " + erro.dados.conflitos.map((c) => `${c.aula}ª aula (${c.professor})`).join("; ") + "." : "";
          aviso(erro.message + det, "erro");
        }
      };
      acoes = h("div", { class: "acoes" },
        motivo,
        h("button", { class: "botao verde pequeno", type: "button", disabled: s.conflitos.length > 0, onclick: () => decidir("aprovar") }, "Aprovar"),
        h("button", { class: "botao perigo pequeno", type: "button", onclick: () => decidir("recusar") }, "Recusar"));
    }
    if (s.status === "aprovada" || s.status === "pendente") {
      const futuras = s.datas.filter((d) => d >= estado.config.hoje);
      const extras = [h("button", { class: "botao claro pequeno", type: "button", onclick: () => { estado.editar = s; ir("nova"); } }, "Editar")];
      if (futuras.length) extras.push(...botoesCancelar(s, futuras, carregar));
      acoes = h("div", { class: "acoes" }, acoes ? [...acoes.childNodes] : [], extras);
    }
    return cartaoSolicitacao(s, { acoes, mostrarSolicitante: true });
  }

  raiz.replaceChildren(
    h("h1", {}, "Moderação das solicitações"),
    h("p", { class: "sub" }, "Aprove ou recuse, e também edite ou cancele qualquer reserva. Apenas as aprovadas aparecem na escala pública."),
    h("div", { class: "barra" }, h("div", {}, h("label", { for: "filtro" }, "Mostrar"), seletor),
      h("div", {}, h("button", { class: "botao", type: "button", onclick: () => ir("nova") }, "Nova reserva"))),
    lista,
  );
  await carregar();
}

/* ------------------------------------------------------------------ administração */

async function telaAdmin() {
  const r = await api("/laboratorios");
  const refazer = async () => { estado.config = await api("/config"); await ir("admin", { foco: false }); };

  function itemLab(l) {
    const li = h("li", { class: l.ativo ? "" : "inativo" });
    const mostrar = () => {
      li.replaceChildren(
        h("span", {}, `${l.nome}, ${l.capacidade} lugares${l.ativo ? "" : " (desativado)"}`),
        h("span", { class: "acoes" },
          h("button", { class: "botao claro pequeno", type: "button", onclick: editar }, "Editar"),
          h("button", { class: "botao claro pequeno", type: "button", onclick: async () => {
            try { await api(`/laboratorios/${l.id}/ativo`, { metodo: "POST", corpo: { ativo: !l.ativo } }); await refazer(); }
            catch (erro) { aviso(erro.message, "erro"); }
          } }, l.ativo ? "Desativar" : "Ativar")));
    };
    const editar = () => {
      const nome = h("input", { value: l.nome, maxlength: 80, "aria-label": "Nome do laboratório" });
      const cap = h("input", { type: "number", min: 1, max: 200, value: l.capacidade, "aria-label": "Capacidade" });
      li.replaceChildren(h("span", { class: "acoes" }, nome, cap,
        h("button", { class: "botao pequeno", type: "button", onclick: async () => {
          try {
            await api(`/laboratorios/${l.id}/editar`, { metodo: "POST", corpo: { nome: nome.value, capacidade: Number(cap.value) } });
            await refazer(); aviso("Laboratório atualizado.");
          } catch (erro) { aviso(erro.message, "erro"); }
        } }, "Salvar"),
        h("button", { class: "botao claro pequeno", type: "button", onclick: mostrar }, "Cancelar")));
    };
    mostrar();
    return li;
  }

  const formLab = h("form", { novalidate: true, onsubmit: async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    try {
      await api("/laboratorios", { metodo: "POST", corpo: { nome: f.get("nome"), capacidade: Number(f.get("capacidade")) } });
      await refazer(); aviso("Laboratório adicionado.");
    } catch (erro) { aviso(erro.message, "erro"); }
  } },
    h("label", { for: "lab-nome" }, "Cadastrar novo laboratório"),
    h("input", { id: "lab-nome", name: "nome", required: true, maxlength: 80, placeholder: "Ex.: Laboratório de Ciências" }),
    h("label", { for: "lab-cap" }, "Capacidade (alunos)"),
    h("input", { id: "lab-cap", name: "capacidade", type: "number", min: 1, max: 200, value: 30 }),
    h("p", {}, h("button", { class: "botao", type: "submit" }, "Adicionar laboratório")));

  const formTipo = h("form", { novalidate: true, onsubmit: async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    try {
      await api("/tipos", { metodo: "POST", corpo: { nome: f.get("nome") } });
      await refazer(); aviso("Tipo de atividade adicionado.");
    } catch (erro) { aviso(erro.message, "erro"); }
  } },
    h("label", { for: "tipo-nome" }, "Novo tipo de atividade"),
    h("input", { id: "tipo-nome", name: "nome", required: true, maxlength: 80 }),
    h("p", {}, h("button", { class: "botao", type: "submit" }, "Adicionar tipo")));

  const formDia = h("form", { novalidate: true, onsubmit: async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    try {
      await api("/dias-sem-aula", { metodo: "POST", corpo: { data: f.get("data"), descricao: f.get("descricao") } });
      await refazer(); aviso("Dia sem aula cadastrado. Novas reservas nesta data serão bloqueadas.");
    } catch (erro) { aviso(erro.message, "erro"); }
  } },
    h("label", { for: "dia-data" }, "Data"),
    h("input", { id: "dia-data", name: "data", type: "date", required: true }),
    h("label", { for: "dia-desc" }, "Descrição"),
    h("input", { id: "dia-desc", name: "descricao", required: true, maxlength: 80, placeholder: "Ex.: Feriado municipal, conselho de classe" }),
    h("p", {}, h("button", { class: "botao", type: "submit" }, "Cadastrar dia sem aula")));

  raiz.replaceChildren(
    h("h1", {}, "Laboratórios, tipos de atividade e dias sem aula"),
    h("p", { class: "sub" }, "Cadastre os espaços disponíveis, os tipos de atividade oferecidos aos professores e os dias em que não há aula. Os feriados nacionais e pontos facultativos móveis já são calculados automaticamente."),
    h("div", { class: "duas-colunas" },
      h("section", { class: "cartao" }, h("h2", {}, "Laboratórios"),
        h("ul", { class: "lista-simples" }, r.laboratorios.map(itemLab)),
        formLab),
      h("section", { class: "cartao" }, h("h2", {}, "Tipos de atividade"),
        h("ul", { class: "lista-simples" }, r.tipos.map((t) => h("li", {}, h("span", {}, t.nome)))),
        formTipo),
      h("section", { class: "cartao" }, h("h2", {}, "Dias sem aula"),
        h("ul", { class: "lista-simples lista-rolagem" }, r.dias_sem_aula.map((d) => h("li", {},
          h("span", {}, `${dataBr(d.data)}: ${d.descricao}`),
          h("button", { class: "botao claro pequeno", type: "button", "aria-label": `Remover ${dataBr(d.data)}`, onclick: async () => {
            if (!confirm(`Remover ${dataBr(d.data)} da lista de dias sem aula?`)) return;
            try { await api(`/dias-sem-aula/${d.id}/remover`, { metodo: "POST", corpo: {} }); await refazer(); }
            catch (erro) { aviso(erro.message, "erro"); }
          } }, "Remover")))),
        formDia)),
  );
}

/* ------------------------------------------------------------------ início */

async function iniciar() {
  try {
    estado.config = await api("/config");
    const me = await api("/me");
    estado.usuario = me.usuario;
    document.getElementById("escola").textContent = estado.config.escola;
    await ir("escala", { foco: false });
  } catch (erro) {
    raiz.replaceChildren(h("div", { class: "vazio" }, "Não foi possível carregar o sistema: " + erro.message));
  }
}

iniciar();
