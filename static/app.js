"use strict";
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const main = $("#main"), dlg = $("#dlg");
let me = {}, query = "", carPick = "", showAll = false, zoom = 100, dirty = false, seq = 0;

async function api(url, method = "GET", data) {
  const o = { method };
  if (data) {
    // 파일을 그대로 넘기면 프로그램 창이 읽다가 멈춘다. 여기서 모두 읽어 내용과 정확한 크기를 넘긴다 (run.py의 read_body 참고)
    let m;
    try { m = new Response(data instanceof FormData ? data : JSON.stringify(data)); o.body = await m.arrayBuffer(); }
    catch { throw Error("파일을 읽지 못했습니다. 파일이 열리는지 확인하고 다시 선택하세요."); }
    if (o.body.byteLength > 60 * 1024 * 1024) throw Error("파일이 너무 큽니다. 60MB까지 등록할 수 있습니다.");
    o.headers = { "Content-Type": data instanceof FormData ? m.headers.get("Content-Type") : "application/json", "X-Body-Size": o.body.byteLength };
  }
  let r;
  try { r = await fetch(url, { ...o, signal: AbortSignal.timeout(url.startsWith("/native/") ? 1800000 : method === "GET" ? 25000 : 120000) }); } catch { throw Error("응답이 없습니다. 네트워크 폴더에 연결되는지 확인하세요."); }
  const j = await r.json().catch(() => ({ error: "응답을 읽지 못했습니다." }));
  if (j.error) { if (j.status === 401 && url !== "/api/login") setTimeout(start); throw Error(j.error); }
  return j;
}
function toast(t) { const e = $("#toast"); e.textContent = t; e.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => e.classList.remove("show"), 2600); }
const opt = (list, v) => list.map(x => { const [k, t] = Array.isArray(x) ? x : [x, x]; return `<option value="${esc(k)}" ${String(k) === String(v ?? "") ? "selected" : ""}>${esc(t)}</option>`; }).join("");
const inp = (l, n, v = "", a = "") => `<label>${l}<input name="${n}" value="${esc(v)}" ${a}></label>`;

// 저장 실패 시 입력값을 유지한 채 창 안에 이유를 보여준다
function form(title, html, save, { wide, submit = "저장" } = {}) {
  dlg.className = wide ? "wide" : "";
  dlg.innerHTML = `<form><h2>${esc(title)}</h2>${html}<p class="err" role="alert"></p><div class="acts"><button class="main">${submit}</button><button type="button" data-x>취소</button></div></form>`;
  const f = $("form", dlg);
  $("[data-x]", f).onclick = () => dlg.close();
  f.onsubmit = async e => {
    e.preventDefault(); const b = $("button.main", f); b.disabled = true; b.textContent = "처리 중…"; $(".err", f).textContent = "";
    try { await save(f); dlg.close(); } catch (x) { $(".err", f).textContent = x.message; } finally { b.disabled = false; b.textContent = submit; }
  };
  dlg.showModal(); return f;
}
const vals = f => Object.fromEntries(new FormData(f));

const ROLE = { viewer: "보기", editor: "등록·개정", admin: "관리자" };
const logoImg = c => me.logo ? `<img class="${c}" src="/logo/${me.logo}.png" alt="회사 로고">` : "";
// 로고가 없으면 관리자에게만 로고 자리를 보여준다
function paintLogo() { const b = $("#logo"); b.hidden = !me.logo && !me.boss; b.disabled = !me.boss; b.className = me.logo ? "" : "vacant"; b.title = me.boss ? "회사 로고 바꾸기" : ""; b.innerHTML = logoImg("") || "회사 로고 넣기"; }
function editLogo() {
  const f = form("회사 로고", `<div class="logobox">${logoImg("") || `<span class="sub">아직 로고가 없습니다</span>`}</div>
    <label>로고 파일 (PNG, JPG)<input type="file" name="file" accept=".png,.jpg,.jpeg" required></label>
    <p class="sub" style="margin:0">화면 위쪽, 로그인 화면, 검사기준서 인쇄물, 넘버링 도면 PDF에 나옵니다. 배경이 투명하거나 흰색인 가로형 로고가 잘 맞습니다.</p>${me.logo ? `<div><button type="button" class="danger" id="nologo">로고 빼기</button></div>` : ""}`,
    async f => { await api("/api/logo", "PUT", new FormData(f)); toast("로고를 저장했습니다"); await start(); });
  if (me.logo) $("#nologo", f).onclick = async () => { if (!confirm("회사 로고를 뺄까요?")) return; try { await api("/api/logo", "DELETE"); dlg.close(); await start(); } catch (e) { $(".err", f).textContent = e.message; } };
}
$("#logo").onclick = editLogo;
function paintTop() {
  const u = me.user, ready = !!u && !u.must_change;
  me.edit = ready && u.role !== "viewer"; me.boss = ready && u.role === "admin";
  $("nav").hidden = !ready; $("[data-nav=users]").hidden = !me.boss; $("[data-nav=settings]").hidden = !me.edit;
  $("#who").innerHTML = u ? `${esc(u.name)} <small>${ROLE[u.role]}</small>` : "";
  $("#logout").hidden = !u; $("#mypw").hidden = !me.edit; $("#demo").hidden = !me.demo;
  paintLogo(); $("#ver").textContent = me.app;
}
$("#logout").onclick = async () => { if (!leave()) return; try { await api("/api/logout", "POST"); await start(); } catch (e) { toast(e.message); } };
const pwInputs = first => `<label>${first ? "비밀번호" : "새 비밀번호"} (8자 이상)<input type="password" name="new" required minlength="8" autocomplete="new-password"></label><label>한 번 더<input type="password" name="again" required autocomplete="new-password"></label>`;
const same = v => { if (v.new !== v.again) throw Error("두 비밀번호가 다릅니다."); };
$("#mypw").onclick = () => form("비밀번호 변경", `<label>지금 비밀번호<input type="password" name="old" required autocomplete="current-password"></label>${pwInputs()}`,
  async f => { const v = vals(f); same(v); await api("/api/me/password", "PUT", { old: v.old, new: v.new }); toast("비밀번호를 바꿨습니다"); });

// 로그인 전 화면 하나를 그린다
function gate(title, text, html, submit, go, extra = "") {
  main.innerHTML = `<div class="page"><div class="card gate">${logoImg("gatelogo")}<h1>${title}</h1><p class="sub">${text}</p><form>${html}<p class="err" role="alert"></p><button class="main">${submit}</button></form>${extra}</div></div>`;
  const f = $("form", main); $("input", f).focus();
  f.onsubmit = async e => { e.preventDefault(); const b = $("button.main", f); b.disabled = true; $(".err", f).textContent = "";
    try { await go(vals(f)); } catch (x) { $(".err", f).textContent = x.message; } finally { b.disabled = false; } };
}
function connectGate() {
  gate("데이터 폴더 연결", "검사기준서를 함께 볼 네트워크 폴더의 경로를 입력하세요.",
    `<label>폴더 경로<input name="path" required value="${esc(me.path)}" placeholder="${navigator.platform.startsWith("Mac") ? "/Volumes/공유폴더/검사기준서" : "\\\\서버\\공유폴더\\검사기준서"}"></label><div><button type="button" id="pick">폴더 찾아보기</button></div>`, "연결", async v => {
      let r = await api("/api/connect", "POST", v);
      if (r.need_create) {
        if (!confirm("이 폴더에는 검사기준서 데이터가 없습니다. '검사기준서_데이터' 폴더를 새로 만들까요?\n\n이미 다른 사람이 쓰고 있다면 취소하고 경로를 확인하세요.")) return;
        r = await api("/api/connect", "POST", { ...v, create: true });
      }
      await start(); }, me.path ? `<p class="warn" style="margin:16px 0 0">연결하지 못했습니다: ${esc(me.path)}</p>` : "");
  $("#pick").onclick = async () => { const r = await api("/native/folder", "POST", {}).catch(e => toast(e.message)); if (r?.path) $("[name=path]").value = r.path; };
}
function showGate() {
  dirty = false; if (dlg.open) dlg.close();
  const other = !me.demo ? `<p class="sub" style="margin:18px 0 0">데이터 폴더: ${esc(me.path)}<br><button class="link" id="other">다른 폴더에 연결</button></p>` : "";
  if (!me.connected) return connectGate();
  if (me.needs_setup) gate("관리자 계정 만들기", "처음 사용하는 데이터입니다. 관리자가 다른 사람의 계정을 만들고 권한을 정합니다.",
    `${inp("아이디", "login", "", 'required autocomplete="username"')}${inp("이름", "name", "", "required")}${pwInputs(true)}`, "만들기",
    async v => { same(v); await api("/api/setup", "POST", { login: v.login, name: v.name, password: v.new }); await start(); }, other);
  else if (!me.user) gate("로그인", "계정이 없으면 관리자에게 요청하세요.",
    `${inp("아이디", "login", "", 'required autocomplete="username"')}<label>비밀번호<input type="password" name="password" required autocomplete="current-password"></label>`, "로그인",
    async v => { await api("/api/login", "POST", v); await start(); }, other);
  else gate("비밀번호 바꾸기", "관리자가 정해 준 비밀번호를 본인만 아는 것으로 바꾸세요.",
    `<label>받은 비밀번호<input type="password" name="old" required autocomplete="current-password"></label>${pwInputs()}`, "바꾸고 시작",
    async v => { same(v); await api("/api/me/password", "PUT", { old: v.old, new: v.new }); await start(); });
  if ($("#other")) $("#other").onclick = connectGate;
}

function leave() { if (dirty && !confirm("저장하지 않은 번호 위치가 있습니다. 저장하지 않고 나갈까요?")) return false; dirty = false; return true; }
let here = location.hash;
addEventListener("hashchange", () => { if (location.hash === here) return; if (!leave()) { location.hash = here; return; } here = location.hash; route(); });
async function start() { $("#paper").innerHTML = ""; me = await api("/api/state"); paintTop(); $("#lost").hidden = true; await route(); }
// 다른 PC에서 저장한 내용을 반영한다. 입력 중인 화면은 건드리지 않는다
async function poll() {
  try {
    if (!me.connected) return;
    const s = await api("/api/state");
    $("#lost").hidden = s.connected;
    if (!s.connected) return;
    if (JSON.stringify(s.user) !== JSON.stringify(me.user)) { if (!dirty && !dlg.open) await start(); return; }
    if (s.version === me.version || !me.user || dlg.open || location.hash.startsWith("#/balloons")) return;
    me.version = s.version;
    if (s.logo !== me.logo) { me.logo = s.logo; paintLogo(); }
    const f = $("#df"), q = f?.value, car = $("#dc")?.value, box = $(".page"), top = box?.scrollTop;
    if ($(".split")) { await list(); const id = +location.hash.split("/")[2]; if (id && !dlg.open) { const p = await api(`/api/parts/${id}`); if (JSON.stringify(p) !== painted && +location.hash.split("/")[2] === id) { paintPart(p); toast("다른 사람이 수정한 내용을 반영했습니다"); } } }
    else { await route(); if (f) { const n = $("#df"); n.value = q; $("#dc").value = car; if ($("#dc").selectedIndex < 0) $("#dc").value = ""; n.oninput(); } if ($(".page")) $(".page").scrollTop = top; }
  } catch { $("#lost").hidden = false; }
}
setInterval(poll, 20000); document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
let painted = "";
async function route() {
  if (!me.connected || !me.user || me.user.must_change) return showGate();
  const [, page = "", id] = location.hash.split("/"), my = ++seq;
  const nav = ["drawings", "balloons", "numbered"].includes(page) ? "drawings" : ["users", "settings", "materials"].includes(page) ? page : "view";
  $$("[data-nav]").forEach(a => a.classList.toggle("on", a.dataset.nav === nav));
  try {
    if (page === "drawings") await drawingsPage(my); else if (page === "numbered") await numberedPage(+id, +location.hash.split("/")[3], my); else if (page === "users") await usersPage(my); else if (page === "settings") await settingsPage(my); else if (page === "materials") await materialsPage(my);
    else if (page === "balloons") await balloonPage(+id, my); else await viewPage(+id || 0, my);
  } catch (e) { if (my === seq) main.innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
}

const norm = v => String(v ?? "").normalize("NFC").toLowerCase().replace(/[-\s._]/g, "");
const carsOf = v => String(v ?? "").split(",").map(c => c.trim()).filter(Boolean);
// 품번·품명이 같으면 차종을 한 줄에 모아 보여준다
function applied(parts, link) {
  const m = new Map(); parts.forEach(p => { const k = p.part_no + "\n" + p.name; m.set(k, [...(m.get(k) || []), p]); });
  return `<table class="apply"><thead><tr><th>품번</th><th>품명</th><th>적용 차종</th></tr></thead><tbody>${[...m.values()].map(g => `<tr><td><b>${esc(g[0].part_no)}</b></td><td>${esc(g[0].name)}</td><td>${g.map(p => { const t = esc(carsOf(p.car_model).join(" · ") || "공용/미지정"); return link ? `<a class="car" href="#/part/${p.id}">${t}</a>` : `<span class="car">${t}</span>`; }).join("")}</td></tr>`).join("") || `<tr><td colspan="3" class="miss">적용 품번이 없습니다. '적용 품번 추가'로 등록하세요.</td></tr>`}</tbody></table>`;
}
const two = n => String(n).padStart(2, "0");

// ── 기준서 찾기 ──
async function viewPage(id, my) {
  if (!$(".split")) {
    main.innerHTML = `<div class="split"><aside class="side"><div class="find">
      <input type="search" aria-label="검색" placeholder="품번, 품명, 차종 검색" value="${esc(query)}">
      <select id="car" aria-label="차종"></select>
      <label class="check"><input type="checkbox" ${showAll ? "checked" : ""}>폐지된 기준서도 보기</label>
      <div class="acts" id="tools"><button id="add">새 기준서</button><button id="merge">차종 합치기</button><button id="exp">내보내기</button></div></div><div class="list"></div></aside><section class="doc"></section></div>`;
    const s = $("input[type=search]"); let t;
    s.oninput = () => { query = s.value; folds.clear(); clearTimeout(t); t = setTimeout(list, 150); };
    $(".find input[type=checkbox]").onchange = e => { showAll = e.target.checked; list(); };
    $("#car").onchange = e => { carPick = e.target.value; folds.clear(); list(); };
    $("#merge").onclick = mergeCars; $("#exp").onclick = exportAll; $("#add").onclick = () => editPart(); if (innerWidth > 800) s.focus();
  }
  $("#tools").hidden = !me.edit;
  await list();
  if (my !== seq) return;
  if (!id) { $(".doc").innerHTML = `<p class="empty">왼쪽에서 검사기준서를 선택하세요.</p>`; return; }
  const p = await api(`/api/parts/${id}`);
  if (my === seq) paintPart(p);
}
let lseq = 0, listed = []; // listed: 지금 목록에 보이는 기준서
const folds = new Map(); // 사용자가 직접 펴거나 접은 품명
async function list() {
  const my = ++lseq, box = $(".list");
  try {
    const r = await api(`/api/parts?q=${encodeURIComponent(query)}${showAll ? "&all=1" : ""}`);
    if (my !== lseq || !box.isConnected) return;
    const cur = location.hash.split("/")[2];
    const cars = [...new Set([...r.flatMap(p => carsOf(p.car_model)), carPick])].filter(Boolean).sort();
    $("#car").innerHTML = opt([["", "모든 차종"], ...cars], carPick);
    const shown = r.filter(p => !carPick || carsOf(p.car_model).includes(carPick)), names = new Map();
    shown.forEach(p => { const k = norm(p.name); names.set(k, [...(names.get(k) || []), p]); });
    listed = shown;
    // 찾는 중이거나 수가 적으면 펴서, 많으면 접어서 보여준다
    const wide = !!query.trim() || !!carPick || shown.length <= 30;
    box.innerHTML = [...names].map(([k, ps]) => `<details data-k="${esc(k)}" ${folds.get(k) ?? (wide || ps.some(p => String(p.id) === cur)) ? "open" : ""}><summary>${esc(ps[0].name)} <span class="sub">${ps.length}</span></summary>${ps.map(p => `<a href="#/part/${p.id}" class="${String(p.id) === cur ? "on" : ""}"><b><span>${esc(p.part_no)}</span><small>Rev ${esc(p.rev || "-")}${p.status !== "사용" ? " · " + esc(p.status) : ""}</small></b><small>${esc(carsOf(p.car_model).join(" · ") || "차종 미지정")}</small></a>`).join("")}</details>`).join("")
      || `<p class="empty">${query || carPick ? "검색 결과가 없습니다." : "등록된 검사기준서가 없습니다."}</p>`;
    $$("summary", box).forEach(s => s.onclick = () => folds.set(s.parentNode.dataset.k, !s.parentNode.open));
  } catch (e) { if (my === lseq) box.innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
}
const sheets = (rev, bals) => Array.from({ length: rev.pages }, (_, i) => `<div class="pg" data-page="${i + 1}"><img src="/pages/${rev.folder}/${i + 1}.png" alt="도면 ${i + 1}쪽" draggable="false">${bals.filter(b => b.page === i + 1).map(bal).join("")}</div>`).join("");
const bal = b => `<button class="bal" data-no="${b.no}" style="left:${b.x * 100}%;top:${b.y * 100}%" aria-label="${b.no}번 치수">${b.no}</button>`;
const zoomTools = `<button data-z="-1" aria-label="축소">−</button><button data-z="0">화면 맞춤</button><button data-z="1" aria-label="확대">＋</button>`;
function setupZoom(root) {
  const st = $(".stage", root), sh = $(".sheets", st);
  const set = (z, cx = st.clientWidth / 2, cy = st.clientHeight / 2) => {
    const old = zoom, fx = (st.scrollLeft + cx), fy = (st.scrollTop + cy); zoom = Math.min(600, Math.max(30, z)); sh.style.width = zoom + "%";
    const k = zoom / old; st.scrollLeft = fx * k - cx; st.scrollTop = fy * k - cy; };
  sh.style.width = zoom + "%";
  const img = $("img", sh);
  // 첫 쪽이 한 화면에 다 들어오는 배율
  const fit = () => { if (img.naturalWidth) set(Math.min(100, 100 * (st.clientHeight - 10) * img.naturalWidth / img.naturalHeight / st.clientWidth)); };
  let fitted = true;
  if (img.complete) fit(); else img.onload = fit;
  new ResizeObserver(() => { if (fitted && st.isConnected && !matchMedia("print").matches) fit(); }).observe(st);
  $$("[data-z]", root).forEach(b => b.onclick = () => { fitted = !+b.dataset.z; fitted ? fit() : set(zoom * (b.dataset.z > 0 ? 1.3 : 1 / 1.3)); });
  st.addEventListener("wheel", e => { if (!e.ctrlKey && !e.metaKey) return; e.preventDefault(); fitted = false; const r = st.getBoundingClientRect(); set(zoom * Math.exp(-e.deltaY / 200), e.clientX - r.left, e.clientY - r.top); }, { passive: false });
  if (!st.classList.contains("edit")) st.onpointerdown = e => {
    if (e.pointerType !== "mouse" || e.button || e.target.closest(".bal")) return;
    const x = e.clientX + st.scrollLeft, y = e.clientY + st.scrollTop; st.setPointerCapture(e.pointerId);
    st.onpointermove = m => { st.scrollLeft = x - m.clientX; st.scrollTop = y - m.clientY; };
    st.onpointerup = st.onpointercancel = () => st.onpointermove = null; };
}
const COLS = [["name", "항목"], ["kind", "구분"], ["spec", "규격"], ["lower", "하한"], ["upper", "상한"], ["method", "측정방법"], ["gauge", "측정기"], ["sample", "샘플수"], ["criteria", "판정기준"]];

const DIMS = "DIM'S", DAILY = [["supplier", "협력사"], ["own", "당사"]];
// 규격표. 대분류별로 묶고 DIM'S만 도면 번호를 따라간다. on: 도면에 찍힌 번호(화면에서만 쓴다)
function specTable(p, cls, on) {
  const all = [...p.items, ...p.checks], minor = all.some(i => i.minor), daily = all.some(i => i.supplier || i.own);
  const used = COLS.filter(([k]) => ["name", "spec", "lower", "upper", "gauge"].includes(k) || all.some(i => i[k])), span = used.length + 1 + minor + daily * 2;
  const row = i => `<tr ${i.no ? `data-no="${i.no}" tabindex="0"` : ""}><td>${i.no ? `<span class="no">${i.no}</span>` : `<span class="label">${esc(i.label)}</span>`}${on && i.no && !on.has(i.no) ? `<br><span class="miss">도면에 번호 없음</span>` : ""}</td>${minor ? `<td>${esc(i.minor)}</td>` : ""}${used.map(([k]) => `<td class="${k === "lower" || k === "upper" ? "n" : ""}">${esc(i[k])}</td>`).join("")}${daily ? DAILY.map(([k]) => `<td class="yes">${i[k] ? "○" : ""}</td>`).join("") : ""}</tr>`;
  const groups = [[DIMS, p.items], ...p.majors.map(m => [m, p.checks.filter(c => c.major === m)])].filter(g => g[1].length);
  return `<table class="${cls}"><thead><tr><th>No</th>${minor ? "<th>소분류</th>" : ""}${used.map(c => `<th>${c[1]}</th>`).join("")}${daily ? DAILY.map(d => `<th class="yes">${d[1]}<br>일상점검</th>`).join("") : ""}</tr></thead><tbody>${groups.map(([m, list]) => `<tr class="major"><th colspan="${span}">${esc(m)}</th></tr>${list.map(row).join("")}`).join("") || `<tr><td colspan="${span}" class="empty">등록된 검사 항목이 없습니다.</td></tr>`}</tbody></table>`;
}
const materialTable = m => { const note = m.rows.some(r => r.note);
  return `<table class="mat"><thead><tr><th>분류</th><th>항목</th><th>단위</th><th>하한</th><th>상한</th>${note ? "<th>기준</th>" : ""}</tr></thead><tbody>${m.rows.map((r, i) => `<tr><td>${i && m.rows[i - 1].grp === r.grp ? "" : esc(r.grp)}</td><td><b>${esc(r.name)}</b></td><td>${esc(r.unit)}</td><td class="n">${esc(r.lower)}</td><td class="n">${esc(r.upper)}</td>${note ? `<td>${esc(r.note)}</td>` : ""}</tr>`).join("")}</tbody></table>`; };
const materialTitle = m => `밀시트 기준: ${esc(m.name)}${m.spec_no ? ` (${esc(m.spec_no)})` : ""} <span class="sub">개정 ${esc(m.rev)}</span>`;

function paintPart(p, revId) {
  painted = JSON.stringify(p);
  const doc = $(".doc"), d = p.drawing, rev = d && (d.revs.find(r => r.id === revId) || d.revs[0]);
  const on = new Set(rev ? rev.balloons.map(b => b.no) : []), have = new Set(p.items.map(i => i.no));
  const extra = [...on].filter(n => !have.has(n)), warns = [];
  if (p.status === "폐지") warns.push(["old", "폐지된 검사기준서입니다. 검사에 사용하지 마세요."]);
  if (rev && !rev.is_current) warns.push(["old", `구버전 도면(Rev ${rev.rev})을 보고 있습니다. 현재 적용 도면은 Rev ${d.revs[0].rev}입니다. 아래 규격표는 구버전 당시의 값이 아니라 지금 값입니다.`]);
  if (!p.spec_checked) warns.push(["", `규격표가 현재 도면(Rev ${d.revs[0].rev})을 기준으로 확인되지 않았습니다. 담당자가 '규격 수정'에서 확인하고 저장해야 합니다.`]);
  if (rev && !rev.balloons_ok) warns.push(["", "도면 번호가 이전 리비전에서 복사된 상태입니다. 위치를 확인해야 합니다."]);
  if (extra.length && (p.items.length || p.checks.length)) warns.push(["", `도면에는 있지만 규격표에 없는 번호: ${extra.join(", ")}`]);
  doc.innerHTML = `
  <div class="card"><div class="head"><h1>${esc(p.name)} <span class="sub">${esc(p.car_model)}</span></h1><div class="acts">
    ${me.edit ? `<button id="ep">기본정보 수정</button><button id="ei">규격 수정</button>${carsOf(p.car_model).length > 1 ? `<button id="sp">차종 나누기</button>` : ""}` : ""}<button id="pr" class="main">출력</button></div></div>
   <dl class="meta"><div><dt>품번</dt><dd>${esc(p.part_no)}</dd></div><div><dt>도면번호</dt><dd>${esc(d?.drawing_no || "-")}</dd></div>
    <div><dt>도면 리비전</dt><dd>${rev ? `${esc(rev.rev)}${rev.is_current ? "" : " (구버전)"} ${esc(rev.rev_date)}` : "-"}</dd></div><div><dt>넘버링 도면</dt><dd>${rev?.numberings.length ? `${esc(rev.rev)}-${two(rev.numberings[0].num)}` : "-"}</dd></div><div><dt>기준서 개정</dt><dd>${esc(p.std_rev || "-")}</dd></div>
    <div><dt>안전특성</dt><dd>${esc(p.safety)}</dd></div>
    <div><dt>작성 / 승인</dt><dd>${esc(p.author || "-")} / ${esc(p.approver || "-")}</dd></div>${p.note ? `<div><dt>비고</dt><dd>${esc(p.note)}</dd></div>` : ""}</dl>
   ${p.variants.length > 1 ? `<div class="cars"><span class="sub">같은 도면을 쓰는 기준서</span>${p.variants.map(v => `<a href="#/part/${v.id}" class="${v.id === p.id ? "on" : ""}">${esc(v.part_no)} ${esc(v.car_model)}</a>`).join("")}</div>` : ""}</div>
  ${warns.map(([c, t]) => `<div class="warn ${c}">${esc(t)}</div>`).join("")}
  <div class="card">${rev ? `<div class="tools"><select aria-label="도면 리비전">${d.revs.map(r => `<option value="${r.id}" ${r === rev ? "selected" : ""}>Rev ${esc(r.rev)}${r.is_current ? " (현재)" : " (구버전)"}</option>`).join("")}</select>
     ${zoomTools}<span class="gap"></span>${me.edit ? `<button id="eb">번호 넣기</button>` : ""}${rev.numberings.length ? `<a href="/numbered/${rev.id}/${rev.numberings[0].num}.pdf">넘버링 도면 PDF</a>` : ""}</div>
     <div class="stage"><div class="sheets">${sheets(rev, rev.balloons)}</div></div>` : `<p class="empty">연결된 도면이 없습니다.${me.edit ? " '기본정보 수정'에서 도면을 선택하세요." : ""}</p>`}</div>
  <div class="card"><div class="tw">${specTable(p, "spec", rev && on)}</div></div>
  ${p.material ? `<div class="card"><h2>${materialTitle(p.material)}</h2>${p.material.note ? `<p class="sub">${esc(p.material.note)}</p>` : ""}<div class="tw">${materialTable(p.material)}</div></div>` : ""}
  ${p.approvals.length && (!rev || rev.is_current) ? `<div class="card"><h2>결재</h2>${approvals(p, true)}<p class="sub" style="margin:8px 0 0">규격, 기본정보, 도면, 번호, 밀시트 기준이 바뀌면 이전 결재는 빠지고 다시 받아야 합니다.</p></div>` : ""}
  <div class="card hist"><h2>개정 이력</h2><div class="tw"><table><thead><tr><th>개정</th><th>일시</th><th>변경 내용</th><th>사유</th><th>작성 / 승인</th></tr></thead><tbody>
   ${p.history.map(h => `<tr><td>${esc(h.std_rev)}</td><td>${esc(h.at)}</td><td class="pre">${esc(h.change)}</td><td>${esc(h.reason)}</td><td>${esc(h.author || "-")} / ${esc(h.approver || "-")}</td></tr>`).join("") || `<tr><td colspan="5" class="sub">이력이 없습니다.</td></tr>`}</tbody></table></div></div>`;
  doc.scrollTop = 0;
  const pick = (no, from) => {
    $$("[data-no]", doc).forEach(e => e.classList.toggle("on", e.dataset.no === String(no)));
    const t = $(from === "row" ? `.bal[data-no="${no}"]` : `tr[data-no="${no}"]`, doc);
    if (!t) return;
    if (from === "row") { const st = $(".stage"), a = t.getBoundingClientRect(), b = st.getBoundingClientRect(); st.scrollBy({ left: a.left - b.left - b.width / 2, top: a.top - b.top - b.height / 2, behavior: "smooth" }); st.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    else t.scrollIntoView({ block: "nearest", behavior: "smooth" }); };
  $$(".bal", doc).forEach(b => b.onclick = () => pick(b.dataset.no, "bal"));
  $$(".spec tr[data-no]", doc).forEach(r => { r.onclick = () => pick(r.dataset.no, "row"); r.onkeydown = e => { if (e.key === "Enter") pick(r.dataset.no, "row"); }; });
  $("#pr").onclick = () => output(p, rev);
  $$("[data-sign]", doc).forEach(b => b.onclick = async () => {
    const on = b.dataset.on === "1";
    if (!confirm(on ? `'${b.dataset.sign}' 칸에 내 서명을 넣을까요?\n\n지금 화면의 내용에 결재한 것으로 기록됩니다.` : `'${b.dataset.sign}' 결재를 취소할까요?`)) return;
    b.disabled = true;
    try { await api(`/api/parts/${p.id}/sign`, "PUT", { slot: b.dataset.sign, on, stamp: p.stamp }); toast(on ? "결재했습니다" : "결재를 취소했습니다"); } catch (e) { toast(e.message); }
    await route(); });
  if (rev) { setupZoom(doc); $(".tools select", doc).onchange = e => paintPart(p, +e.target.value); }
  if (me.edit) { $("#ep").onclick = () => editPart(p); if ($("#sp")) $("#sp").onclick = () => splitCars(p); $("#ei").onclick = () => editItems(p, rev); if (rev) $("#eb").onclick = () => location.hash = `#/balloons/${rev.id}`; }
}

// ── 결재란·출력 ──
const approvals = (p, act) => `<div class="signs">${p.approvals.map(a => `<div><b>${esc(a.slot)}</b><span class="ink">${a.folder ? `<img src="/sign/${a.folder}.png" alt="${esc(a.name)} 서명">` : ""}</span><small>${a.name ? `${esc(a.name)}<br>${esc(a.at.slice(0, 10))}` : "&nbsp;<br>&nbsp;"}</small>${act && me.edit ? a.name ? a.login === me.user.login || me.boss ? `<button data-sign="${esc(a.slot)}">취소</button>` : "" : `<button data-sign="${esc(a.slot)}" data-on="1">서명</button>` : ""}</div>`).join("")}</div>`;
const PAPERS = [["A4-portrait", "A4 세로"], ["A4-landscape", "A4 가로"], ["A3-portrait", "A3 세로"], ["A3-landscape", "A3 가로 (도면 옆에 규격표)"]];
const cssText = s => `"${String(s).replace(/["\\]/g, "\\$&").replace(/\s+/g, " ")}"`;

// 출력용 문서를 화면과 따로 만든다. 화면에는 보이지 않고 인쇄와 PDF에만 나온다
async function buildPaper(p, rev, paper, orient, hist) {
  const d = p.drawing, wide = paper === "A3" && orient === "landscape", now = new Date().toLocaleString("ko-KR");
  const old = rev && !rev.is_current, warns = [];
  if (p.status !== "사용") warns.push(p.status === "폐지" ? "폐지된 검사기준서입니다. 검사에 사용하지 마세요." : "작성 중인 검사기준서입니다.");
  if (old) warns.push(`구버전 도면(Rev ${rev.rev})입니다. 현재 적용 도면은 Rev ${d.revs[0].rev}이며, 규격표는 지금 값입니다.`);
  if (!p.spec_checked) warns.push(`규격표가 현재 도면(Rev ${d.revs[0].rev})을 기준으로 확인되지 않았습니다.`);
  if (rev && !rev.balloons_ok) warns.push("도면 번호의 위치가 확인되지 않았습니다.");
  const cell = (k, v) => `<th>${k}</th><td>${esc(v || "-")}</td>`;
  const box = $("#paper"); box.className = `${paper} ${orient}${wide ? " wide" : ""}`;
  box.innerHTML = `<style>@page{size:${paper} ${orient};margin:10mm 10mm 12mm;@bottom-left{content:${cssText(`${p.part_no} ${p.name} · 출력 ${now} · 출력 이후 개정될 수 있으니 최신 개정을 확인하세요.`)};font:8pt "Malgun Gothic","Apple SD Gothic Neo",sans-serif;color:#444}@bottom-right{content:counter(page) " / " counter(pages);font:8pt "Malgun Gothic","Apple SD Gothic Neo",sans-serif;color:#444}}</style>
   <div class="ptop"><div>${logoImg("printlogo")}<h1>수입검사기준서</h1></div>${p.approvals.length ? approvals(old ? { approvals: p.approvals.map(a => ({ slot: a.slot })) } : p) : ""}</div>
   <table class="pmeta"><tbody><tr>${cell("품번", p.part_no)}${cell("품명", p.name)}${cell("차종", p.car_model)}</tr>
    <tr>${cell("도면번호", d?.drawing_no)}${cell("도면 리비전", rev && `${rev.rev}${old ? " (구버전)" : ""} ${rev.rev_date}`)}${cell("넘버링 도면", rev?.numberings.length && `${rev.rev}-${two(rev.numberings[0].num)}`)}</tr>
    <tr>${cell("기준서 개정", p.std_rev)}${cell("안전특성", p.safety)}${cell("비고", p.note)}</tr></tbody></table>
   ${warns.map(t => `<div class="pwarn">${esc(t)}</div>`).join("")}
   <div class="pbody">${rev ? `<div class="pdraw">${sheets(rev, rev.balloons)}</div>` : ""}
    <div>${specTable(p, "pspec")}${p.material ? `<h2>${materialTitle(p.material)}</h2>${p.material.note ? `<p>${esc(p.material.note)}</p>` : ""}${materialTable(p.material)}` : ""}</div></div>
   ${hist && p.history.length ? `<h2>개정 이력</h2><table><thead><tr><th>개정</th><th>일시</th><th>변경 내용</th><th>사유</th><th>작성</th></tr></thead><tbody>${p.history.map(h => `<tr><td>${esc(h.std_rev)}</td><td>${esc(h.at)}</td><td class="pre">${esc(h.change)}</td><td>${esc(h.reason)}</td><td>${esc(h.author || "-")}</td></tr>`).join("")}</tbody></table>` : ""}`;
  // 도면이 다 불려오기 전에 출력하면 빈 종이가 나온다
  await Promise.all($$("img", box).map(i => i.decode())).catch(() => { throw Error("도면을 불러오지 못했습니다. 네트워크 연결을 확인하세요."); });
}
const fileName = p => { const c = carsOf(p.car_model); return ["수입검사기준서", p.part_no, c.length > 1 ? `${c[0]} 외 ${c.length - 1}` : p.car_model, p.std_rev && `개정${p.std_rev}`, p.status !== "사용" && p.status].filter(Boolean).join("_"); };
// 지금 목록에 보이는 기준서를 엑셀 하나와 품명별 PDF로 저장한다
async function exportAll() {
  const ps = [...listed], picked = [query.trim() && `검색어 '${query.trim()}'`, carPick && `차종 ${carPick}`, showAll && "폐지 포함"].filter(Boolean).join(", ");
  if (!ps.length) return toast("목록에 내보낼 기준서가 없습니다");
  const s = await api("/api/settings").catch(e => toast(e.message)); if (!s) return;
  let stop = false;
  const f = form("한꺼번에 내보내기", `<p style="margin:0">지금 왼쪽 목록에 있는 <b>기준서 ${ps.length}개</b>를 내보냅니다.<br><span class="sub">${picked ? esc(picked) : "일부만 내보내려면 먼저 목록에서 차종을 고르거나 검색하세요."}</span></p>
    <label class="check"><input type="checkbox" name="excel" checked>엑셀 (목록, 검사 항목, 밀시트 기준, 개정 이력)</label>
    <label class="check"><input type="checkbox" name="pdf" checked>PDF (품명별 폴더에 기준서마다 하나씩)</label>
    <label>PDF 용지<select name="page">${opt(PAPERS, `${s.paper}-${s.orient}`)}</select></label>
    <label class="check"><input type="checkbox" name="hist">PDF에 개정 이력도 넣기</label><p id="prog" role="status" style="margin:0"></p>`, async f => {
      const el = f.elements, excel = el.excel.checked, pdf = el.pdf.checked, hist = el.hist.checked, [paper, orient] = el.page.value.split("-");
      if (!excel && !pdf) throw Error("엑셀과 PDF 중 하나는 선택하세요.");
      const { path } = await api("/native/export/folder", "POST");
      if (!path) throw Error("내보낼 위치를 선택하지 않았습니다.");
      const prog = $("#prog", f), x = $("[data-x]", f), bad = []; let done = 0;
      stop = false; x.textContent = "중지"; x.onclick = () => { stop = true; prog.textContent = "중지하는 중…"; }; dlg.oncancel = e => { e.preventDefault(); x.onclick(); };
      try {
        if (excel) { prog.textContent = "엑셀을 만드는 중…"; await api("/native/export/excel", "POST", { ids: ps.map(p => p.id) }); }
        for (const [i, { id, part_no, name }] of (pdf ? ps : []).entries()) {
          if (stop) break;
          prog.textContent = `PDF ${i + 1} / ${ps.length}: ${part_no} ${name}`;
          try {
            const p = await api(`/api/parts/${id}`);
            await buildPaper(p, p.drawing && p.drawing.revs[0], paper, orient, hist);
            await api(`/native/export/pdf?${new URLSearchParams({ paper, orient, folder: p.name, name: fileName(p) })}`, "POST"); done++;
          } catch (e) { bad.push(`${part_no} ${name}: ${e.message}`); }
        }
      } finally { dlg.oncancel = null; x.textContent = "취소"; x.onclick = () => dlg.close(); prog.textContent = ""; $("#paper").innerHTML = ""; }
      setTimeout(() => {
        dlg.className = ""; dlg.innerHTML = `<h2>${stop ? "내보내기를 중지했습니다" : bad.length ? "일부를 내보내지 못했습니다" : "내보내기를 마쳤습니다"}</h2><p>${[excel && "엑셀 1개", pdf && `PDF ${done}개 (전체 ${ps.length}개)`].filter(Boolean).join(", ")}를 저장했습니다.</p><p class="sub" style="overflow-wrap:anywhere">${esc(path)}</p>
          ${bad.length ? `<p class="err">저장하지 못한 PDF ${bad.length}개</p><ul>${bad.map(b => `<li>${esc(b)}</li>`).join("")}</ul>` : ""}<div class="acts"><button class="main" id="opendir">폴더 열기</button><button data-x>닫기</button></div>`;
        $("#opendir").onclick = () => api("/native/export/open", "POST").catch(e => toast(e.message)); $("[data-x]", dlg).onclick = () => dlg.close(); dlg.showModal(); });
    }, { submit: "위치를 고르고 내보내기" });
}
function output(shown, rev) {
  let to = "pdf";
  const f = form("수입검사기준서 출력", `<label>용지<select name="page">${opt(PAPERS, `${shown.print.paper}-${shown.print.orient}`)}</select></label>
    <label class="check"><input type="checkbox" name="hist" value="1">개정 이력도 넣기</label>`, async f => {
      const v = vals(f), [paper, orient] = v.page.split("-"), kind = to; to = "pdf";
      const p = await api(`/api/parts/${shown.id}`), r = p.drawing && (p.drawing.revs.find(x => x.id === rev?.id) || p.drawing.revs[0]);
      if (JSON.stringify(p) !== painted) { paintPart(p, r?.id); throw Error("그 사이 내용이 바뀌어 화면을 새로 고쳤습니다. 확인한 뒤 다시 출력하세요."); }
      await buildPaper(p, r, paper, orient, v.hist);
      await api(`/native/print?${new URLSearchParams({ to: kind, paper, orient, name: fileName(p) })}`);
    }, { submit: "PDF로 저장" });
  $("button.main", f).insertAdjacentHTML("afterend", `<button type="button" id="toprinter">프린터로 인쇄</button>`);
  $("#toprinter").onclick = () => { to = "printer"; f.requestSubmit(); };
}

// ── 설정 ──
async function settingsPage(my) {
  if (!me.edit) { main.innerHTML = `<p class="empty">설정을 바꿀 권한이 없습니다.</p>`; return; }
  const s = await api("/api/settings"); if (my !== seq) return;
  main.innerHTML = `<div class="page"><div class="card"><div class="head"><h2 style="margin-right:auto">내 서명</h2><button id="ss" class="main">${s.signature ? "서명 바꾸기" : "서명 등록"}</button>${s.signature ? `<button id="sx" class="danger">지우기</button>` : ""}</div>
    <div class="logobox">${s.signature ? `<img src="/sign/${s.signature}.png" alt="내 서명">` : `<span class="sub">아직 등록한 서명이 없습니다</span>`}</div>
    <p class="sub">기준서 화면의 '결재'에서 <b>서명</b>을 누르면 이 그림이 결재란에 들어갑니다. 서명은 로그인한 본인만 넣을 수 있습니다.</p></div>
   ${me.boss ? `<div class="card"><h2>결재란, 대분류, 출력 용지</h2><form id="pf"><div class="slots">${[0, 1, 2, 3, 4, 5].map(i => `<label>${i + 1}번째 칸<input name="slot" maxlength="10" value="${esc(s.slots[i])}"></label>`).join("")}</div>
     <p class="sub" style="margin:0">쓰지 않는 칸은 비워 두세요. 모두 비우면 결재란이 나오지 않습니다. 칸 이름을 바꾸면 그 칸에 받은 결재는 보이지 않습니다.</p>
     <h2 style="margin:8px 0 0">검사 항목 대분류</h2><div class="slots"><label>항상 있음<input value="DIM'S" disabled></label>${[0, 1, 2, 3, 4, 5, 6, 7].map(i => `<label>대분류<input name="major" maxlength="10" value="${esc(s.majors[i])}"></label>`).join("")}</div>
     <p class="sub" style="margin:0">DIM'S만 도면 번호를 따라갑니다. 소분류는 '규격 수정'에서 자유롭게 적습니다.</p>
     <label style="max-width:320px">기본 출력 용지<select name="page">${opt(PAPERS, `${s.paper}-${s.orient}`)}</select></label><p class="err" role="alert"></p><div><button class="main">저장</button></div></form></div>
    <div class="card"><div class="head"><h2 style="margin-right:auto">회사 로고</h2><button id="el">${me.logo ? "로고 바꾸기" : "로고 넣기"}</button></div><div class="logobox">${logoImg("") || `<span class="sub">아직 로고가 없습니다</span>`}</div></div>` : ""}</div>`;
  $("#ss").onclick = editSignature;
  if (s.signature) $("#sx").onclick = async () => { if (!confirm("등록한 서명을 지울까요? 이미 결재한 문서의 서명은 그대로 남습니다.")) return; try { await api("/api/me/signature", "DELETE"); await route(); } catch (e) { toast(e.message); } };
  if (!me.boss) return;
  $("#el").onclick = editLogo;
  $("#pf").onsubmit = async e => { e.preventDefault(); const f = e.target, [paper, orient] = f.elements.page.value.split("-"); $(".err", f).textContent = "";
    try { await api("/api/settings", "PUT", { slots: $$("[name=slot]", f).map(x => x.value), majors: $$("[name=major]", f).map(x => x.value), paper, orient }); toast("저장했습니다"); await route(); } catch (x) { $(".err", f).textContent = x.message; } };
}
function editSignature() {
  let drawn = false, last = null;
  const f = form("내 서명", `<p class="sub" style="margin:0">아래 칸에 마우스나 펜으로 서명하거나, 서명 그림 파일을 선택하세요.</p><canvas id="pad" width="1000" height="400"></canvas><div><button type="button" id="padx">다시 쓰기</button></div>
    <label>또는 서명 그림 파일 (PNG, JPG)<input type="file" name="file" accept=".png,.jpg,.jpeg"></label>`, async f => {
      const d = new FormData(), file = f.elements.file.files[0];
      if (!file && !drawn) throw Error("서명을 쓰거나 파일을 선택하세요.");
      d.append("file", file || await new Promise(r => c.toBlob(r)), file ? file.name : "sign.png");
      await api("/api/me/signature", "PUT", d); toast("서명을 저장했습니다"); await route(); });
  const c = $("#pad", f), x = c.getContext("2d"); Object.assign(x, { lineWidth: 9, lineCap: "round", lineJoin: "round", strokeStyle: "#111" });
  const at = e => { const r = c.getBoundingClientRect(); return [(e.clientX - r.left) * c.width / r.width, (e.clientY - r.top) * c.height / r.height]; };
  const line = p => { x.beginPath(); x.moveTo(...last); x.lineTo(...p); x.stroke(); last = p; };
  c.onpointerdown = e => { c.setPointerCapture(e.pointerId); last = at(e); drawn = true; line(last); };
  c.onpointermove = e => { if (last) line(at(e)); };
  c.onpointerup = c.onpointercancel = () => last = null;
  $("#padx", f).onclick = () => { x.clearRect(0, 0, c.width, c.height); drawn = false; };
}

async function editPart(p = {}) {
  const got = await Promise.all([api("/api/drawings"), api("/api/materials")]).catch(e => toast(e.message));
  if (!got) return;
  const [ds, ms] = got;
  form(p.id ? "기본정보 수정" : "새 수입검사기준서", `<div class="two">${inp("품번", "part_no", p.part_no, "required")}${inp("적용 차종 (여러 개는 쉼표로)", "car_model", p.car_model, 'placeholder="예: QL, CK"')}</div>${inp("품명", "name", p.name, "required")}
   <label>도면<select name="drawing_id">${opt([["", "선택 안 함"], ...ds.map(d => [d.id, `${d.drawing_no} ${d.title}`])], p.drawing_id)}</select></label>
   <label>밀시트 기준 (재질)<select name="material_id">${opt([["", "선택 안 함"], ...ms.map(m => [m.id, `${m.name} ${m.spec_no}`])], p.material_id)}</select></label>
   <div class="two"><label>안전특성<select name="safety">${opt(["해당없음", "안전-S", "법규-R", "중요-C"], p.safety)}</select></label><label>상태<select name="status">${opt(["사용", "작성중", "폐지"], p.status)}</select></label></div>${inp("비고", "note", p.note)}`,
    async f => { const r = await api(p.id ? `/api/parts/${p.id}` : "/api/parts", p.id ? "PUT" : "POST", { ...vals(f), version: p.version }); toast("저장했습니다"); const h = `#/part/${p.id || r.id}`; if (location.hash === h) await route(); else location.hash = h; });
}

// 같은 품번을 차종별로 따로 등록한 기준서 중 내용이 같은 것만 골라 합친다
async function mergeCars() {
  const d = await api("/api/parts/duplicates").catch(e => toast(e.message));
  if (!d) return;
  const no = d.different.map(x => `<li><b>${esc(x.part_no)}</b> ${esc(x.name)}: ${x.cars.map(esc).join(" / ")} <span class="sub">다른 부분: ${x.diff.map(esc).join(", ")}</span></li>`).join("");
  const f = form("차종 합치기", `<p class="sub" style="margin:0">같은 품번을 차종별로 따로 등록한 기준서 중 <b>내용이 완전히 같은 것</b>입니다. 고른 것만 기준서 하나로 합칩니다.</p>
   ${d.same.map((s, i) => `<label class="check"><input type="checkbox" name="pick" value="${i}"><span><b>${esc(s.part_no)}</b> ${esc(s.name)}<br><small>${s.parts.map(p => esc(p.car_model)).join(" + ")}</small></span></label>`).join("") || `<p class="empty">합칠 수 있는 기준서가 없습니다.</p>`}
   ${d.same.length ? `<p class="sub" style="margin:0">합친 기준서는 결재를 다시 받아야 합니다. 합쳐진 나머지는 지워지지 않고 '폐지'로 남습니다.</p>` : ""}
   ${no ? `<details><summary>내용이 달라 합칠 수 없는 품번 ${d.different.length}개</summary><ul>${no}</ul></details>` : ""}`,
    async f => {
      const groups = $$("[name=pick]:checked", f).map(e => d.same[e.value].parts);
      if (!groups.length) throw Error("합칠 기준서를 선택하세요.");
      await api("/api/parts/merge", "POST", { groups }); toast(`${groups.length}개 품번을 합쳤습니다`); await route(); }, { wide: true, submit: "고른 것 합치기" });
  $("button.main", f).hidden = !d.same.length;
}
const splitCars = p => form("차종 나누기", `<p class="sub" style="margin:0">고른 차종을 지금 규격 그대로 <b>새 기준서</b>로 나눕니다. 나눈 뒤에는 따로 고칠 수 있고, 두 기준서 모두 결재를 다시 받아야 합니다.</p>${carsOf(p.car_model).map(c => `<label class="check"><input type="checkbox" name="pick" value="${esc(c)}">${esc(c)}</label>`).join("")}`,
  async f => { const r = await api(`/api/parts/${p.id}/split`, "POST", { cars: $$("[name=pick]:checked", f).map(e => e.value), version: p.version }); toast("새 기준서로 나눴습니다"); location.hash = `#/part/${r.id}`; }, { submit: "나누기" });

const MINORS = { [DIMS]: ["길이", "외경", "내경", "두께", "각도", "하중", "경도"], 외관: ["표면", "색상", "표시", "포장"], 재질: ["밀시트", "경도", "조직", "도금"] };
function editItems(p, rev) {
  const first = !p.items.length && !p.checks.length, majors = [DIMS, ...p.majors];
  const start = m => m !== DIMS ? p.checks.filter(c => c.major === m) : p.items.length ? p.items : (rev?.balloons || []).map(b => ({ no: b.no }));
  const row = (m, i = {}) => `<tr><td>${m === DIMS ? `<input name="no" value="${esc(i.no)}" inputmode="numeric" aria-label="번호" style="min-width:50px">` : `<span class="sub">자동</span>`}</td><td><input name="minor" value="${esc(i.minor)}" list="mn${majors.indexOf(m)}" aria-label="소분류"></td>${COLS.map(([k, t]) => `<td>${k === "kind" ? `<select name="kind" aria-label="구분">${opt(["", "S", "C", "일반"], i.kind)}</select>` : `<input name="${k}" aria-label="${t}" value="${esc(i[k])}">`}</td>`).join("")}${DAILY.map(([k, t]) => `<td class="yes"><input type="checkbox" name="${k}" aria-label="${t} 일상점검" ${i[k] ? "checked" : ""}></td>`).join("")}<td><button type="button" class="danger" data-del>삭제</button></td></tr>`;
  const f = form(`규격 수정: ${p.name} ${p.car_model}`, `${carsOf(p.car_model).length > 1 ? `<p class="warn">여기서 고치면 적용 차종 ${carsOf(p.car_model).length}개에 모두 적용됩니다. 한 차종만 다르면 먼저 <b>차종 나누기</b>를 하세요.</p>` : ""}${p.spec_checked ? "" : `<p class="warn">현재 도면과 규격을 비교하세요. 바뀐 값이 없으면 그대로 저장해도 확인한 것으로 기록됩니다.</p>`}
   <p class="sub" style="margin:0">DIM'S는 도면 번호와 연결됩니다. 나머지는 번호가 자동으로 붙습니다 (예: 외관-1).</p>
   <div class="tw"><table class="edit"><thead><tr><th>No</th><th>소분류</th>${COLS.map(c => `<th>${c[1]}</th>`).join("")}${DAILY.map(d => `<th class="yes">${d[1]}<br>일상점검</th>`).join("")}<th></th></tr></thead>${majors.map((m, n) => `<tbody data-major="${n}"><tr class="major"><th colspan="${COLS.length + 5}">${esc(m)} <button type="button" data-more="${n}">항목 추가</button></th></tr>${start(m).map(i => row(m, i)).join("")}</tbody>`).join("")}</table></div>
   ${majors.map((m, n) => `<datalist id="mn${n}">${(MINORS[m] || []).map(x => `<option value="${x}">`).join("")}</datalist>`).join("")}
   <div class="two">${inp("기준서 개정번호", "std_rev", p.std_rev || "00")}${inp("변경 사유", "reason", "", first ? 'placeholder="제정"' : 'placeholder="예: 도면 개정, 고객 요청"')}${inp("승인자", "approver", p.approver)}</div>`,
    async f => {
      const read = n => $$(`tbody[data-major="${n}"] tr:not(.major)`, f).map(tr => Object.fromEntries($$("input,select", tr).map(e => [e.name, e.type === "checkbox" ? e.checked : e.value.trim()])));
      const v = n => f.elements[n].value;
      const items = read(0).filter(i => Object.values(i).some(Boolean));
      const checks = p.majors.flatMap((major, n) => read(n + 1).filter(i => Object.values(i).some(Boolean)).map(i => ({ ...i, major })));
      await api(`/api/parts/${p.id}/items`, "PUT", { items, checks, version: p.version, std_rev: v("std_rev"), reason: v("reason") || (first ? "제정" : ""), approver: v("approver") });
      toast("저장했습니다"); await route(); }, { wide: true });
  $("table.edit", f).onclick = e => {
    if (e.target.matches("[data-del]")) e.target.closest("tr").remove();
    if (!e.target.matches("[data-more]")) return;
    const n = +e.target.dataset.more, body = e.target.closest("tbody"), no = Math.max(0, ...$$("[name=no]", f).map(x => +x.value || 0)) + 1;
    body.insertAdjacentHTML("beforeend", row(majors[n], n ? {} : { no })); $("tr:last-child [name=minor]", body).focus(); };
}

// ── 밀시트 기준 ──
async function materialsPage(my) {
  const ms = await api("/api/materials"); if (my !== seq) return;
  main.innerHTML = `<div class="page"><div class="tools"><input type="search" id="mf" placeholder="재질, 규격, 품번 검색" aria-label="밀시트 기준 검색" style="max-width:320px"><span class="gap"></span>${me.edit ? `<button id="nm" class="main">밀시트 기준 등록</button>` : ""}</div>
   ${ms.map(m => `<div class="card" data-s="${esc([m.name, m.spec_no, ...m.parts.flatMap(p => [p.part_no, p.name, p.car_model])].map(norm).join("|"))}"><div class="head"><h2 style="margin-right:auto">${esc(m.name)} <span class="tag">개정 ${esc(m.rev)}</span> <span class="sub">${esc(m.spec_no)}</span></h2>${me.edit ? `<button data-m="${m.id}">수정</button>` : ""}</div>
     ${m.note ? `<p class="sub">${esc(m.note)}</p>` : ""}<div class="tw">${materialTable(m)}</div>
     <p class="sub" style="margin:10px 0 4px">적용 품번: ${m.parts.map(p => `<a class="car" href="#/part/${p.id}">${esc(p.part_no)} ${esc(p.car_model)}</a>`).join("") || "없음 (기준서의 '기본정보 수정'에서 이 재질을 선택하세요)"}</p>
     <details><summary>개정 이력 ${m.history.length}건</summary><div class="tw"><table><thead><tr><th>개정</th><th>일시</th><th>변경 내용</th><th>사유</th><th>작성</th></tr></thead><tbody>${m.history.map(h => `<tr><td>${esc(h.rev)}</td><td>${esc(h.at)}</td><td class="pre">${esc(h.change)}</td><td>${esc(h.reason)}</td><td>${esc(h.author)}</td></tr>`).join("")}</tbody></table></div></details></div>`).join("") || `<p class="empty">등록된 밀시트 기준이 없습니다.</p>`}</div>`;
  $("#mf").oninput = e => { const q = norm(e.target.value); $$("[data-s]").forEach(c => c.hidden = !c.dataset.s.includes(q)); };
  if (!me.edit) return;
  $("#nm").onclick = () => editMaterial(); $$("[data-m]").forEach(b => b.onclick = () => editMaterial(ms.find(m => m.id === +b.dataset.m)));
}
function editMaterial(m = {}) {
  const row = (r = {}) => `<tr><td><select name="grp" aria-label="분류">${opt([...new Set(["화학성분", "기계적 성질", "기타", ...(r.grp ? [r.grp] : [])])], r.grp || "화학성분")}</select></td>${[["name", "항목"], ["unit", "단위"], ["lower", "하한"], ["upper", "상한"], ["note", "기준"]].map(([k, t]) => `<td><input name="${k}" aria-label="${t}" value="${esc(r[k] ?? (k === "unit" && !r.grp ? "%" : ""))}"></td>`).join("")}<td><button type="button" class="danger" data-del>삭제</button></td></tr>`;
  const f = form(m.id ? `밀시트 기준 수정: ${m.name}` : "밀시트 기준 등록", `<div class="two">${inp("재질", "mname", m.name, 'required placeholder="예: 재질 기호"')}${inp("적용 규격", "spec_no", m.spec_no, 'placeholder="예: KS, JIS, 고객 규격 번호"')}${inp("개정", "rev", m.rev || "00")}${inp("비고", "mnote", m.note)}</div>
    <div class="tw"><table class="edit"><thead><tr><th>분류</th><th>항목</th><th>단위</th><th>하한</th><th>상한</th><th>기준 (숫자가 아닐 때)</th><th></th></tr></thead><tbody>${(m.rows || [{}]).map(row).join("")}</tbody></table></div><div><button type="button" id="more">항목 추가</button></div>
    ${m.id ? inp("변경 사유", "reason", "", "required") + (m.parts.length ? `<p class="warn">이 기준을 쓰는 품번 ${m.parts.length}건에 바로 적용되고, 그 기준서들은 결재를 다시 받아야 합니다.</p>` : "") : ""}`, async f => {
      const rows = $$("tbody tr", f).map(tr => Object.fromEntries($$("input,select", tr).map(e => [e.name, e.value.trim()]))).filter(r => r.name || r.lower || r.upper || r.note), v = n => f.elements[n].value;
      await api(m.id ? `/api/materials/${m.id}` : "/api/materials", m.id ? "PUT" : "POST", { name: v("mname"), spec_no: v("spec_no"), rev: v("rev"), note: v("mnote"), rows, version: m.version, reason: m.id ? v("reason") : "" });
      toast("저장했습니다"); await route(); }, { wide: true });
  $("#more", f).onclick = () => { const last = $$("[name=grp]", f).at(-1)?.value, unit = last === "화학성분" ? "%" : ""; $("tbody", f).insertAdjacentHTML("beforeend", row({ grp: last || "화학성분", unit })); $("tbody tr:last-child [name=name]", f).focus(); };
  $("tbody", f).onclick = e => { if (e.target.matches("[data-del]")) e.target.closest("tr").remove(); };
}

// ── 번호 넣기 ──
async function balloonPage(rid, my) {
  if (!me.edit) { main.innerHTML = `<p class="empty">번호를 넣을 권한이 없습니다.</p>`; return; }
  const ds = await api("/api/drawings"); if (my !== seq) return;
  const d = ds.find(d => d.revs.some(r => r.id === rid)), rev = d?.revs.find(r => r.id === rid);
  if (!d) throw Error("도면을 찾을 수 없습니다.");
  const label = () => rev.numberings.length ? `넘버링 ${rev.rev}-${two(rev.numberings[0].num)}` : "넘버링 도면 없음";
  let bs = rev.balloons.map(b => ({ ...b })), sel = null;
  main.innerHTML = `<div class="page" style="max-width:none"><div class="tools"><b>${esc(d.drawing_no)} Rev ${esc(rev.rev)}</b> <span id="nrev">${esc(label())}</span><span class="sub">치수 옆을 누르면 번호가 붙습니다. 끌어서 옮길 수 있습니다.</span></div>
   <div class="tools">${zoomTools}<label style="display:flex;align-items:center">선택한 번호 <input id="num" inputmode="numeric" style="width:70px" disabled></label><button id="del" class="danger" disabled>번호 삭제</button>
   <span class="gap"></span><button id="back">닫기</button><button id="save" class="main">저장</button></div><div class="stage edit"><div class="sheets">${sheets(rev, [])}</div></div></div>`;
  const draw = () => { $$(".bal").forEach(e => e.remove()); bs.forEach(b => $(`.pg[data-page="${b.page}"]`).insertAdjacentHTML("beforeend", bal(b)));
    if (sel) $(`.bal[data-no="${sel.no}"]`).classList.add("on"); $("#num").disabled = $("#del").disabled = !sel; $("#num").value = sel ? sel.no : ""; };
  const pos = (e, pg) => { const r = pg.getBoundingClientRect(), c = v => Math.min(1, Math.max(0, v)); return { x: c((e.clientX - r.left) / r.width), y: c((e.clientY - r.top) / r.height) }; };
  const st = $(".stage"); let drag = null, wasDrag = false, from = null;
  st.onpointerdown = e => { const t = e.target.closest(".bal"); wasDrag = false; if (!t) return; sel = drag = bs.find(b => b.no === +t.dataset.no); draw(); from = [e.clientX, e.clientY]; st.setPointerCapture(e.pointerId); };
  st.onpointermove = e => { if (!drag || (from && Math.hypot(e.clientX - from[0], e.clientY - from[1]) < 4)) return; from = null; const pg = $(`.pg[data-page="${drag.page}"]`); Object.assign(drag, pos(e, pg)); dirty = true; const el = $(`.bal[data-no="${drag.no}"]`); el.style.left = drag.x * 100 + "%"; el.style.top = drag.y * 100 + "%"; };
  st.onpointerup = st.onpointercancel = () => { wasDrag = !!drag; drag = null; };
  st.onclick = e => { if (wasDrag) { wasDrag = false; return; } const pg = e.target.closest(".pg"); if (!pg || e.target.closest(".bal")) return;
    let no = 1; while (bs.some(b => b.no === no)) no++; sel = { no, page: +pg.dataset.page, ...pos(e, pg) }; bs.push(sel); dirty = true; draw(); };
  $("#num").onchange = e => { const n = +e.target.value; if (!Number.isInteger(n) || n < 1 || n > 999) toast("1~999 사이의 숫자를 입력하세요"); else if (bs.some(b => b !== sel && b.no === n)) toast(`${n}번은 이미 있습니다`); else { sel.no = n; dirty = true; } draw(); };
  $("#del").onclick = () => { bs = bs.filter(b => b !== sel); sel = null; dirty = true; draw(); };
  const send = async reason => { await api(`/api/revs/${rid}/balloons`, "PUT", { balloons: bs, version: rev.version, reason }); rev.version++; dirty = false;
    rev.numberings.unshift({ num: rev.numberings.length }); $("#nrev").textContent = label(); toast(`넘버링 도면 ${rev.rev}-${two(rev.numberings[0].num)}(으)로 저장했습니다`); };
  $("#save").onclick = () => rev.numberings.length
    ? form(`넘버링 도면 개정: ${rev.rev}-${two(rev.numberings[0].num + 1)}`, inp("변경 사유", "reason", "", 'required placeholder="예: 검사 치수 추가"'), f => send(vals(f).reason))
    : send("").catch(e => toast(e.message));
  $("#back").onclick = () => history.length > 1 ? history.back() : location.hash = "#/drawings";
  setupZoom(main); draw();
}

// ── 도면 ──
const revFields = `<div class="two">${inp("리비전", "rev", "", "required")}${inp("개정일", "rev_date", "", 'type="date"')}</div>${inp("개정 내용", "note")}<label>도면 파일 (PDF, TIF, PNG, JPG)<input type="file" name="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" required></label>`;
async function drawingsPage(my) {
  const ds = await api("/api/drawings"); if (my !== seq) return;
  main.innerHTML = `<div class="page"><div class="tools"><input type="search" id="df" placeholder="도면번호, 품번, 품명 검색" aria-label="도면 검색" style="max-width:320px"><select id="dc" aria-label="차종">${opt([["", "모든 차종"], ...[...new Set(ds.flatMap(d => d.parts.flatMap(p => carsOf(p.car_model))))].sort()])}</select><span class="gap"></span>${me.edit ? `<button id="nd" class="main">도면 등록</button>` : ""}</div>
  ${ds.map(d => `<div class="card" data-s="${esc([d.drawing_no, d.title, ...d.parts.flatMap(p => [p.part_no, p.name, p.car_model])].map(norm).join("|"))}" data-c="${esc(JSON.stringify(d.parts.flatMap(p => carsOf(p.car_model))))}"><div class="head"><h2 style="margin-right:auto">${esc(d.drawing_no)} <span class="tag">Rev ${esc(d.revs[0].rev)}</span></h2>${me.edit ? `<button data-add="${d.id}">적용 품번 추가</button><button data-rev="${d.id}">새 리비전</button>` : ""}</div>
   ${applied(d.parts, true)}
   ${d.revs.map(r => { const n = r.numberings[0]; return `<div class="rev ${r.is_current ? "" : "past"}"><h3>Rev ${esc(r.rev)} <span class="sub">${r.is_current ? "현재 적용" : "구버전"} ${esc(r.rev_date)} ${esc(r.note)}</span>${me.edit && !r.is_current ? `<button data-cur="${r.id}" data-name="${esc(r.rev)}">현재 적용으로</button>` : ""}</h3>
    ${me.edit ? `<div class="doc-row"><b>원본 도면</b><span>${esc(r.filename)} <span class="sub">${r.pages}쪽</span></span><div class="acts"><a class="btn" href="/files/${r.id}">원본 저장</a></div></div>` : ""}
    <div class="doc-row"><b>넘버링 도면</b><span>${n ? `<b>${esc(r.rev)}-${two(n.num)}</b> · 번호 ${n.count}개 <span class="sub">${esc(n.at)} ${esc(n.author)}</span>` : `<span class="miss">${r.balloons_ok ? "아직 없음" : "이전 리비전에서 복사한 번호의 위치를 확인하고 저장해야 만들어집니다"}</span>`}</span>
     <div class="acts">${n ? `<a class="btn" href="#/numbered/${r.id}/${n.num}">보기</a><a class="btn" href="/numbered/${r.id}/${n.num}.pdf">PDF 저장</a><button data-h="${r.id}">이력</button>` : ""}${me.edit ? `<button data-b="${r.id}">${n ? "번호 수정" : "번호 넣기"}</button>` : ""}</div></div></div>`; }).join("")}
   </div>`).join("") || `<p class="empty">등록된 도면이 없습니다.</p>`}<p class="empty" id="none" hidden>조건에 맞는 도면이 없습니다.</p></div>`;
  const filter = () => { const q = $("#df").value.trim().split(/\s+/).map(norm), car = $("#dc").value; let shown = 0;
    $$("[data-s]").forEach(c => { c.hidden = !q.every(w => c.dataset.s.includes(w)) || !!car && !JSON.parse(c.dataset.c).includes(car); shown += !c.hidden; }); $("#none").hidden = shown || !ds.length; };
  $("#df").oninput = $("#dc").onchange = filter;
  $$("[data-h]").forEach(b => b.onclick = () => {
    const r = ds.flatMap(d => d.revs).find(r => r.id === +b.dataset.h);
    dlg.className = "wide"; dlg.innerHTML = `<h2>넘버링 도면 이력: Rev ${esc(r.rev)}</h2><div class="tw"><table><thead><tr><th>개정</th><th>일시</th><th>작성자</th><th>변경 내용</th><th>사유</th><th>번호</th><th></th></tr></thead><tbody>${r.numberings.map((n, i) => `<tr><td><b>${esc(r.rev)}-${two(n.num)}</b>${i ? "" : " 최신"}</td><td>${esc(n.at)}</td><td>${esc(n.author)}</td><td>${esc(n.change)}</td><td>${esc(n.reason)}</td><td>${n.count}개</td><td><div class="acts"><a class="btn" data-go href="#/numbered/${r.id}/${n.num}">보기</a><a class="btn" href="/numbered/${r.id}/${n.num}.pdf">PDF 저장</a></div></td></tr>`).join("")}</tbody></table></div><div class="acts" style="margin-top:14px"><button data-x>닫기</button></div>`;
    $("[data-x]", dlg).onclick = () => dlg.close(); $$("[data-go]", dlg).forEach(a => a.onclick = () => dlg.close()); dlg.showModal(); });
  if (!me.edit) return;
  $("#nd").onclick = () => {
    const row = `<tr><td><input data-k="part_no" aria-label="품번" placeholder="품번"></td><td><input data-k="name" aria-label="품명" placeholder="품명"></td><td><input data-k="car_model" aria-label="적용 차종" placeholder="예: QL, CK"></td><td><button type="button" class="danger" data-del>삭제</button></td></tr>`;
    const f = form("도면 등록", `${inp("도면번호", "drawing_no", "", "required")}
      <div><h2 style="margin:0 0 6px">적용 품번</h2><table class="edit"><thead><tr><th>품번</th><th>품명</th><th>적용 차종 (여러 개는 쉼표로)</th><th></th></tr></thead><tbody>${row}</tbody></table><p class="sub" style="margin:6px 0">한 줄에 기준서가 하나씩 만들어집니다. 규격이 같은 차종은 한 줄에 함께 적고, 규격이 다른 차종은 줄을 나누어 적으세요.</p><button type="button" id="more">품번 추가</button></div>${revFields}`,
      async f => {
        const fd = new FormData(f), parts = $$("tbody tr", f).map(tr => Object.fromEntries($$("input", tr).map(i => [i.dataset.k, i.value.trim()]))).filter(p => Object.values(p).some(Boolean));
        if (!parts.length) throw Error("적용 품번과 품명을 입력하세요.");
        fd.set("parts", JSON.stringify(parts)); const r = await api("/api/drawings", "POST", fd); location.hash = `#/balloons/${r.rev_id}`; }, { wide: true, submit: "등록하고 번호 넣기" });
    $("#more").onclick = () => $("tbody", f).insertAdjacentHTML("beforeend", row);
    $("tbody", f).onclick = e => { if (e.target.matches("[data-del]")) e.target.closest("tr").remove(); }; };
  $$("[data-add]").forEach(b => b.onclick = () => { const d = ds.find(d => d.id === +b.dataset.add); editPart({ drawing_id: d.id, name: d.parts[0]?.name, part_no: d.parts[0]?.part_no }); });
  $$("[data-rev]").forEach(b => b.onclick = () => form("새 리비전", `${revFields}<label class="check"><input type="checkbox" name="current" value="1" checked>현재 적용 도면으로 사용</label><label class="check"><input type="checkbox" name="copy" value="1" checked>지금 도면의 번호를 복사</label>`, async f => { const r = await api(`/api/drawings/${b.dataset.rev}/revs`, "POST", new FormData(f)); location.hash = `#/balloons/${r.rev_id}`; }, { submit: "등록하고 번호 확인" }));
  $$("[data-b]").forEach(b => b.onclick = () => location.hash = `#/balloons/${b.dataset.b}`);
  $$("[data-cur]").forEach(b => b.onclick = async () => { if (!confirm(`Rev ${b.dataset.name}을(를) 현재 적용 도면으로 바꿀까요?`)) return; try { await api(`/api/revs/${b.dataset.cur}/current`, "PUT", {}); await route(); } catch (e) { toast(e.message); } });
}

// ── 넘버링 도면 보기 ──
async function numberedPage(rid, num, my) {
  const n = await api(`/api/numbered/${rid}/${num}`); if (my !== seq) return;
  main.innerHTML = `<div class="page" style="max-width:none">${n.is_current && n.latest ? "" : `<div class="warn old">구버전 넘버링 도면입니다. 검사에 사용하지 마세요.</div>`}
   <div class="tools"><b>${esc(n.drawing_no)} 넘버링 도면 ${esc(n.rev)}-${two(n.num)}</b><span class="sub">번호 ${n.balloons.length}개 · ${esc(n.at)} ${esc(n.author)}</span><span class="gap"></span>${zoomTools}<a class="btn" href="/numbered/${rid}/${num}.pdf">PDF 저장</a><button id="back">닫기</button></div>${applied(n.parts)}
   <div class="stage tall"><div class="sheets">${sheets(n, n.balloons)}</div></div></div>`;
  $("#back").onclick = () => location.hash = "#/drawings"; setupZoom(main);
}

// ── 계정 (관리자) ──
async function usersPage(my) {
  if (!me.boss) { main.innerHTML = `<p class="empty">관리자만 볼 수 있습니다.</p>`; return; }
  const us = await api("/api/users"); if (my !== seq) return;
  main.innerHTML = `<div class="page"><div class="tools"><span class="sub">보기: 조회·인쇄만 · 등록·개정: 기준서·도면 수정 · 관리자: 계정 관리까지</span><span class="gap"></span><button id="nu" class="main">계정 만들기</button></div>
   <div class="card tw"><table><thead><tr><th>이름</th><th>아이디</th><th>권한</th><th>상태</th><th></th></tr></thead><tbody>${us.map(u => `<tr><td><b>${esc(u.name)}</b></td><td>${esc(u.login)}</td><td>${ROLE[u.role]}</td><td>${u.active ? u.must_change ? "첫 로그인 전" : "사용" : `<span class="sub">중지</span>`}</td><td><button data-u="${u.id}">수정</button></td></tr>`).join("")}</tbody></table></div></div>`;
  const edit = (u = {}) => form(u.id ? `계정 수정: ${u.login}` : "계정 만들기", `${u.id ? "" : inp("아이디", "login", "", 'required autocomplete="off"')}${inp("이름", "name", u.name, "required")}
    <label>권한<select name="role">${opt(Object.entries(ROLE), u.role || "viewer")}</select></label>
    <label>${u.id ? "새 비밀번호 (바꿀 때만 입력)" : "첫 비밀번호"} (8자 이상)<input type="password" name="password" minlength="8" ${u.id ? "" : "required"} autocomplete="new-password"></label>
    <p class="sub" style="margin:0">등록·개정과 관리자 계정은 첫 로그인 때 본인이 비밀번호를 바꿉니다. 보기 계정은 여러 명이 함께 쓸 수 있습니다.</p>
    ${u.id ? `<label class="check"><input type="checkbox" name="active" value="1" ${u.active ? "checked" : ""}>사용 (끄면 바로 로그아웃됩니다)</label>` : ""}`,
    async f => { await api(u.id ? `/api/users/${u.id}` : "/api/users", u.id ? "PUT" : "POST", { ...vals(f), version: u.version }); toast("저장했습니다"); await start(); });
  $("#nu").onclick = () => edit(); $$("[data-u]").forEach(b => b.onclick = () => edit(us.find(u => u.id === +b.dataset.u)));
}
start().catch(e => main.innerHTML = `<p class="empty">${esc(e.message)}</p>`);
