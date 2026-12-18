/* 커피 테스팅 노트 - 화면 동작 코드
 * 구성: ① 도우미 함수 → ② 데이터 정리 → ③ 화면 그리기 → ④ 상세 창 → ⑤ 이벤트 연결 → ⑥ 데이터 불러오기
 */
"use strict";

/* ① 도우미 함수 ------------------------------------------------------- */
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const numVal = v => {
  if (v === "" || v === null || v === undefined) return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};
const fmtKST = v => {
  if (!v) return "";
  const dt = new Date(v);
  if (isNaN(dt.getTime())) return "";
  const p = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false
  }).formatToParts(dt);
  const m = Object.fromEntries(p.map(x => [x.type, x.value]));
  return `${m.year}.${m.month}.${m.day} ${m.hour === "24" ? "00" : m.hour}:${m.minute}`;
};
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

// 같은 로스터리를 다르게 적은 경우 합치기 (동기화 스크립트에도 같은 규칙이 있음)
const ROASTER_ALIASES = { "유정1995": "유정 1995" };
const normRoaster = r => {
  const name = String(r || "").replace(/\s+/g, " ").trim();
  return ROASTER_ALIASES[name.replace(/ /g, "")] || name;
};

const VIEW_KEY = "coffee-notes:view";
const FAV_BADGE = '<span class="badge fav-badge">★ 인생커피</span>';
const isWebUrl = s => /^https?:\/\//i.test(s || "");
const isShareLink = s => isWebUrl(s) && !/\.(jpe?g|png|webp|gif|avif|svg)(\?.*)?$/i.test(s) && /(photos\.app\.goo\.gl|photos\.google\.com|drive\.google\.com|icloud\.com\/photos)/i.test(s);
const BLEND_COLORS = ["#A45526", "#C88A36", "#5E7B58", "#7A6A5C", "#B06A4B"];

// 인앱 브라우저나 사생활 보호 모드에서도 오류가 나지 않도록 안전하게 저장소 사용
const readStorage = k => { try { return localStorage.getItem(k); } catch { return null; } };
const writeStorage = (k, v) => { try { localStorage.setItem(k, v); } catch { /* 무시 */ } };

/* 화면 상태를 한곳에 모아 관리 */
const state = {
  data: [],
  view: readStorage(VIEW_KEY) === "tbl" ? "tbl" : "card",
  onlyFav: false,
  activeTag: "",
  loadErr: false,
  lastFocus: null
};

/* ② 데이터 정리 ------------------------------------------------------- */
function normalize(x, i) {
  const n = String(x.n || "이름 없는 원두");
  const d = String(x.d || "");
  const rg = normRoaster(x.r);
  const o = String(x.o || "");
  const p = String(x.p || "");
  const rt = String(x.rt || "");
  const b = String(x.b || "");
  const f = Array.isArray(x.f) ? x.f.map(String) : (x.f ? String(x.f).split(",").map(s => s.trim()).filter(Boolean) : []);
  const m = String(x.m || "");
  const cm = Array.isArray(x.cm)
    ? x.cm.map(c => typeof c === "string" ? { t: c, d: "" } : { t: String(c?.t || ""), d: String(c?.d || "") }).filter(c => c.t)
    : [];
  const img = Array.isArray(x.img)
    ? x.img.map(s => String(s || "").trim().replace(/^\/+/, "")).filter(Boolean)
    : [];
  const bl = Array.isArray(x.bl)
    ? x.bl.map(b => ({ l: String(b?.l || ""), v: numVal(b?.v) })).filter(b => b.v !== null && b.v > 0)
    : [];
  const blt = String(x.blt || "");
  return {
    i, n, d, rg, o, p, rt, b, f, m, cm, img, bl, blt,
    ac: numVal(x.ac),
    sw: numVal(x.sw),
    bd: numVal(x.bd),
    sc: numVal(x.sc),
    fav: Boolean(x.fav || x["인생커피"]),
    // 검색할 때마다 문장을 다시 만들지 않도록 미리 합쳐 둔다 (댓글 · 블렌드 포함)
    _search: [n, rg, o, p, rt, b, m, blt, ...f, ...bl.map(x => `${x.l} ${x.v}%`), ...cm.map(c => c.t)].join(" ").toLowerCase()
  };
}

function fillSelect(id, vals) {
  const el = $(id);
  const current = el.value;
  const uniq = [...new Set(vals)].filter(Boolean).sort((a, b) => a.localeCompare(b, "ko"));
  el.innerHTML = el.options[0].outerHTML + uniq.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
  if (uniq.includes(current)) el.value = current;
}

function getFilters() {
  return {
    q: $("q").value.trim().toLowerCase(),
    o: $("fOri").value,
    r: $("fRoa").value,
    p: $("fProc").value,
    b: $("fBrew").value,
    sort: $("fSort").value
  };
}

function filterAndSort(f) {
  return state.data.filter(x =>
    (!state.onlyFav || x.fav) &&
    (!f.o || x.o === f.o) &&
    (!f.r || x.rg === f.r) &&
    (!f.p || x.p === f.p) &&
    (!f.b || x.b === f.b) &&
    (!state.activeTag || x.f.includes(state.activeTag)) &&
    (!f.q || x._search.includes(f.q))
  ).sort((a, b) => {
    if (f.sort === "fav" && a.fav !== b.fav) return a.fav ? -1 : 1;
    if (f.sort === "score") {
      const sa = a.sc ?? -1, sb = b.sc ?? -1;
      if (sa !== sb) return sb - sa;
    }
    return b.d.localeCompare(a.d) || a.n.localeCompare(b.n, "ko");
  });
}

/* ③ 화면 그리기 ------------------------------------------------------- */
const tagBtn = (t, extra = "") =>
  `<button type="button" class="tag${t === state.activeTag ? " selected" : ""}${extra}" data-tag="${esc(t)}" aria-pressed="${t === state.activeTag}">${esc(t)}</button>`;

const blendLabel = x => x.bl.length
  ? x.bl.map(b => `${b.l} ${b.v}%`).join(" · ")
  : x.blt;

const blendBarHTML = (bl, total) => {
  const denom = total > 0 ? total : 100;
  return bl.map((b, idx) =>
    `<span class="blend-seg" style="width:${(b.v / denom) * 100}%;background:${BLEND_COLORS[idx % BLEND_COLORS.length]}"></span>`
  ).join("");
};

function cardHTML(x) {
  const bText = blendLabel(x);
  const bSum = x.bl.reduce((s, b) => s + b.v, 0);
  return `
    <article class="card${x.fav ? " fav" : ""}" data-i="${x.i}" tabindex="0" aria-label="${esc(x.n)} 상세 보기">
      <div class="row">
        <div class="badges">
          ${x.fav ? FAV_BADGE : ""}
          <span class="badge${x.o ? "" : " muted"}">${esc(x.o || "원산지 미입력")}</span>
          ${x.b ? `<span class="badge brew">${esc(x.b)}</span>` : ""}
        </div>
        <span class="date">${esc(x.d || "-")}</span>
      </div>
      <div class="name">${esc(x.n)}</div>
      <div class="roaster">
        <span>${esc(x.rg || "로스터리 미입력")}</span>
        ${x.p ? `<span class="sep">·</span><span>${esc(x.p)}</span>` : ""}
        ${x.rt ? `<span class="sep">·</span><span>${esc(x.rt)}</span>` : ""}
        ${x.sc !== null ? `<span class="score-chip">${esc(x.sc)}점</span>` : ""}
        ${x.cm.length ? `<span class="comment-chip" title="Notion 댓글 ${x.cm.length}개">💬 ${x.cm.length}</span>` : ""}
      </div>
      ${bText ? `
      <div class="card-blend">
        ${x.bl.length ? `<div class="blend-bar">${blendBarHTML(x.bl, bSum)}</div>` : ""}
        <div class="blend-txt">${esc(bText)}</div>
      </div>` : ""}
      <div class="tags">
        ${x.f.length ? x.f.map(t => tagBtn(t)).join("") : '<span class="date">향미 미입력</span>'}
      </div>
      ${x.m ? `<div class="card-footer"><div class="memo">${esc(x.m)}</div></div>` : ""}
    </article>`;
}

function rowHTML(x) {
  let thumb = '<span class="thumb-empty">-</span>';
  if (x.img.length) {
    const first = x.img[0];
    if (isShareLink(first)) {
      thumb = `<a class="thumb-link" href="${esc(first)}" target="_blank" rel="noopener noreferrer" title="외부 사진 링크 열기" aria-label="${esc(x.n)} 외부 사진 링크 열기">🔗${x.img.length > 1 ? `<span class="thumb-more">+${x.img.length - 1}</span>` : ""}</a>`;
    } else {
      thumb = `<button type="button" class="thumb-btn" data-zoom="${esc(first)}" data-alt="${esc(x.n)}" aria-label="${esc(x.n)} 사진 크게 보기"><img src="${esc(first)}" alt="${esc(x.n)}" data-title="${esc(x.n)}" data-src="${esc(first)}" loading="lazy">${x.img.length > 1 ? `<span class="thumb-more">+${x.img.length - 1}</span>` : ""}</button>`;
    }
  }
  const bText = blendLabel(x);
  return `
    <tr class="${x.fav ? "fav" : ""}" data-i="${x.i}" tabindex="0" aria-label="${esc(x.n)} 상세 보기">
      <td class="td-name">${x.fav ? "★ " : ""}${esc(x.n)}</td>
      <td class="td-num">${esc(x.d || "-")}</td>
      <td>${esc(x.rg || "-")}</td>
      <td>${esc(x.o || "-")}${bText ? `<span class="td-sub">${esc(bText)}</span>` : ""}</td>
      <td>${esc(x.p || "-")}</td>
      <td>${esc(x.b || "-")}</td>
      <td class="td-num">${x.sc !== null ? esc(x.sc) : "-"}</td>
      <td>${esc(x.f.join(", ") || "-")}</td>
      <td class="td-img">${thumb}</td>
    </tr>`;
}

function updateResetVisibility(f) {
  const dirty = Boolean(f.q || f.o || f.r || f.p || f.b || state.onlyFav || state.activeTag || f.sort !== "date");
  $("bReset").classList.toggle("hidden", !dirty);
}

function updateViewButtons() {
  const isCard = state.view === "card";
  $("bCard").classList.toggle("active", isCard);
  $("bTbl").classList.toggle("active", !isCard);
  $("bCard").setAttribute("aria-pressed", isCard);
  $("bTbl").setAttribute("aria-pressed", !isCard);
}

function render() {
  updateViewButtons();

  if (state.loadErr) {
    $("stats").textContent = "데이터를 불러오지 못했습니다.";
    $("grid").classList.remove("hidden");
    $("tbl").classList.add("hidden");
    const msg = location.protocol === "file:"
      ? "HTML 파일을 직접 열면 브라우저 보안 때문에 데이터를 읽을 수 없습니다.<br>웹 주소(GitHub Pages)로 열거나 로컬 서버로 실행해 주세요."
      : "data.json 파일을 불러오는데 실패했습니다. 잠시 후 다시 시도해 주세요.";
    $("grid").innerHTML = `<div class="err">${msg}<br><button type="button" class="btn-retry" id="bRetry">다시 불러오기</button></div>`;
    $("bRetry").onclick = loadData;
    return;
  }

  const f = getFilters();
  updateResetVisibility(f);
  const list = filterAndSort(f);

  $("stats").textContent = `표시 중: ${list.length} / ${state.data.length}건`;
  $("tagHint").classList.toggle("hidden", !state.activeTag);
  if (state.activeTag) $("tagHint").textContent = `향미 필터: #${state.activeTag} ×`;

  const isCard = state.view === "card";
  $("grid").classList.toggle("hidden", !isCard);
  $("tbl").classList.toggle("hidden", isCard);

  // 지금 보이는 화면만 그려서 불필요한 작업을 줄인다
  if (isCard) {
    $("grid").innerHTML = list.length
      ? list.map(cardHTML).join("")
      : '<div class="err">조건에 맞는 커피 기록이 없습니다. 필터를 완화하거나 초기화해 보세요.</div>';
  } else {
    $("tbody").innerHTML = list.length
      ? list.map(rowHTML).join("")
      : '<tr><td colspan="9" style="text-align:center;color:var(--muted);padding:28px">조건에 맞는 커피 기록이 없습니다.</td></tr>';
  }
}

function toggleTag(t) {
  state.activeTag = state.activeTag === t ? "" : t;
  render();
}

/* ④ 상세 창 ----------------------------------------------------------- */
function openModal(i) {
  const x = state.data[i];
  if (!x) return;
  state.lastFocus = document.activeElement;

  $("mBadges").innerHTML = [
    x.fav ? FAV_BADGE : "",
    x.o ? `<span class="badge">${esc(x.o)}</span>` : "",
    x.b ? `<span class="badge brew">${esc(x.b)}</span>` : ""
  ].join("");
  $("mName").textContent = x.n;
  $("mRoa").textContent = [x.rg || "로스터리 미입력", x.rt].filter(Boolean).join(" · ");
  $("mMeta").innerHTML = [
    ["시음일", x.d || "미입력"],
    ["원산지", x.o || "미입력"],
    ["가공방식", x.p || "미입력"],
    ["배전도", x.rt || "미입력"],
    ["추출 방식", x.b || "미입력"],
    ["총점", x.sc !== null ? `${x.sc}점` : "미입력"]
  ].map(([k, v]) => `<div><span>${k}</span><b>${esc(v)}</b></div>`).join("");

  const meters = [["산미", x.ac], ["단맛", x.sw], ["바디감", x.bd]].filter(([, v]) => v !== null);
  $("mProfile").classList.toggle("hidden", meters.length === 0);
  $("mProfile").innerHTML = meters.map(([label, v]) => {
    const pct = Math.max(0, Math.min(100, (v / 5) * 100));
    return `<div class="meter"><span>${label}</span><div class="track"><div class="fill" style="width:${pct}%"></div></div><b style="text-align:right">${esc(v)}/5</b></div>`;
  }).join("");

  const hasBlend = x.bl.length > 0 || Boolean(x.blt);
  $("mBlendWrap").classList.toggle("hidden", !hasBlend);
  if (hasBlend) {
    const bSum = Math.round(x.bl.reduce((s, b) => s + b.v, 0) * 100) / 100;
    $("mBlendSum").textContent = x.bl.length ? `합계 ${bSum}%` : "";
    $("mBlendBar").classList.toggle("hidden", x.bl.length === 0);
    $("mBlendBar").innerHTML = x.bl.length ? blendBarHTML(x.bl, bSum) : "";
    $("mBlendLegend").innerHTML = x.bl.length
      ? x.bl.map((b, idx) => `<span class="blend-leg-item"><i class="blend-dot" style="background:${BLEND_COLORS[idx % BLEND_COLORS.length]}"></i><span>${esc(b.l)}</span><b>${esc(b.v)}%</b></span>`).join("")
      : `<span class="blend-txt">${esc(x.blt)}</span>`;
  }

  $("mTags").innerHTML = x.f.length ? x.f.map(t => tagBtn(t)).join("") : '<span class="date">향미 미입력</span>';
  $("mMemo").textContent = x.m || "작성된 메모가 없습니다.";

  const hasPhotos = x.img.length > 0;
  $("mPhotosWrap").classList.toggle("hidden", !hasPhotos);
  if (hasPhotos) {
    $("mPhotosTitle").textContent = `사진 (${x.img.length})`;
    $("mPhotos").innerHTML = x.img.map((src, idx) =>
      isShareLink(src)
        ? `<a class="photo-link-btn" href="${esc(src)}" target="_blank" rel="noopener noreferrer" aria-label="${esc(x.n)} 외부 사진 ${idx + 1} 열기"><span class="photo-link-ico">🔗</span><span>외부 사진 열기</span></a>`
        : `<button type="button" class="photo-btn" data-zoom="${esc(src)}" data-alt="${esc(x.n)} 사진 ${idx + 1}" aria-label="${esc(x.n)} 사진 ${idx + 1} 크게 보기"><img src="${esc(src)}" alt="${esc(x.n)} 사진 ${idx + 1}" data-title="${esc(x.n)}" data-src="${esc(src)}" loading="lazy"></button>`
    ).join("");
  }

  const hasComments = x.cm.length > 0;
  $("mCommentsWrap").classList.toggle("hidden", !hasComments);
  if (hasComments) {
    $("mCommentsTitle").textContent = `댓글 (${x.cm.length})`;
    $("mComments").innerHTML = x.cm.map(c => {
      const when = fmtKST(c.d);
      return `<div class="comment-item">${when ? `<div class="comment-time">${esc(when)}</div>` : ""}<div class="comment-body">${esc(c.t)}</div></div>`;
    }).join("");
  }

  $("modal").classList.remove("hidden");
  document.body.classList.add("modal-open"); // 뒤쪽 화면이 스크롤되지 않게
  $("mClose").focus();
}

function closeModal() {
  if ($("modal").classList.contains("hidden")) return;
  $("modal").classList.add("hidden");
  document.body.classList.remove("modal-open");
  // 창을 열기 전에 보던 카드로 키보드 위치를 되돌린다
  if (state.lastFocus && document.contains(state.lastFocus)) state.lastFocus.focus();
}

function openLightbox(src, alt) {
  $("lbImg").src = src;
  $("lbImg").alt = alt || "커피 사진";
  $("lightbox").classList.remove("hidden");
  document.body.classList.add("modal-open");
  $("lbClose").focus();
}
function closeLightbox() {
  if ($("lightbox").classList.contains("hidden")) return;
  $("lightbox").classList.add("hidden");
  $("lbImg").removeAttribute("src");
  if ($("modal").classList.contains("hidden")) document.body.classList.remove("modal-open");
}

/* ⑤ 이벤트 연결 ------------------------------------------------------- */
function onListClick(e) {
  if (e.target.closest("a")) return;
  const zoomEl = e.target.closest("[data-zoom]");
  if (zoomEl) { openLightbox(zoomEl.dataset.zoom, zoomEl.dataset.alt); return; }
  const tagEl = e.target.closest("[data-tag]");
  if (tagEl) { toggleTag(tagEl.dataset.tag); return; }
  const item = e.target.closest("[data-i]");
  if (item) openModal(+item.dataset.i);
}
function onListKey(e) {
  if (e.key !== "Enter" && e.key !== " ") return;
  const item = e.target.closest("[data-i]");
  if (item && e.target === item) { e.preventDefault(); openModal(+item.dataset.i); }
}

$("grid").addEventListener("click", onListClick);
$("tbody").addEventListener("click", onListClick);
$("grid").addEventListener("keydown", onListKey);
$("tbody").addEventListener("keydown", onListKey);

$("mTags").addEventListener("click", e => {
  const tagEl = e.target.closest("[data-tag]");
  if (!tagEl) return;
  closeModal();
  toggleTag(tagEl.dataset.tag);
});
$("mPhotos").addEventListener("click", e => {
  const zoomEl = e.target.closest("[data-zoom]");
  if (zoomEl) openLightbox(zoomEl.dataset.zoom, zoomEl.dataset.alt);
});
$("lbClose").onclick = closeLightbox;
$("lightbox").onclick = e => { if (e.target.id === "lightbox") closeLightbox(); };

// 이미지 로드 실패 시 깨진 아이콘이 그대로 남지 않게 가리고 콘솔에 원인을 남긴다
document.addEventListener("error", e => {
  const img = e.target;
  if (!(img instanceof HTMLImageElement)) return;
  const src = img.dataset.src || img.getAttribute("src") || "";
  const title = img.dataset.title || img.alt || "(항목 미상)";
  console.warn("[이미지 로드 실패]", title, src);

  if (img.id === "lbImg") { closeLightbox(); return; }
  const thumbBtn = img.closest(".thumb-btn");
  if (thumbBtn) {
    thumbBtn.outerHTML = isWebUrl(src)
      ? `<a class="thumb-link" href="${esc(src)}" target="_blank" rel="noopener noreferrer" title="외부 사진 링크 열기">🔗</a>`
      : '<span class="thumb-empty" title="사진을 불러올 수 없습니다">-</span>';
    return;
  }
  const photoBtn = img.closest(".photo-btn");
  if (photoBtn) {
    if (isWebUrl(src)) {
      photoBtn.outerHTML = `<a class="photo-link-btn" href="${esc(src)}" target="_blank" rel="noopener noreferrer"><span class="photo-link-ico">🔗</span><span>외부 사진 열기</span></a>`;
    } else {
      photoBtn.remove();
      if (!$("mPhotos").children.length) $("mPhotosWrap").classList.add("hidden");
    }
  }
}, true);

$("mClose").onclick = $("mCloseTop").onclick = closeModal;
$("modal").onclick = e => { if (e.target.id === "modal") closeModal(); };
document.addEventListener("keydown", e => {
  if (!$("lightbox").classList.contains("hidden")) {
    if (e.key === "Escape") closeLightbox();
    return;
  }
  if ($("modal").classList.contains("hidden")) return;
  if (e.key === "Escape") closeModal();
  // 상세 창이 열려 있을 때는 Tab 이동이 창 밖으로 나가지 않게
  if (e.key === "Tab") {
    const items = [...$("modal").querySelectorAll("button")];
    const first = items[0], last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
});

$("q").addEventListener("input", debounce(render, 150));
["fOri", "fRoa", "fProc", "fBrew", "fSort"].forEach(id => $(id).addEventListener("change", render));

$("bFav").onclick = () => {
  state.onlyFav = !state.onlyFav;
  $("bFav").classList.toggle("active", state.onlyFav);
  $("bFav").setAttribute("aria-pressed", state.onlyFav);
  render();
};
$("bReset").onclick = () => {
  ["q", "fOri", "fRoa", "fProc", "fBrew"].forEach(id => { $(id).value = ""; });
  $("fSort").value = "date";
  state.onlyFav = false;
  state.activeTag = "";
  $("bFav").classList.remove("active");
  $("bFav").setAttribute("aria-pressed", false);
  render();
};
$("tagHint").onclick = () => { state.activeTag = ""; render(); };
const setView = v => {
  state.view = v;
  writeStorage(VIEW_KEY, v); // 다음 방문 때도 같은 보기 방식 유지
  render();
};
$("bCard").onclick = () => setView("card");
$("bTbl").onclick = () => setView("tbl");

/* ⑥ 데이터 불러오기 --------------------------------------------------- */
async function loadData() {
  state.loadErr = false;
  $("stats").textContent = "데이터를 불러오는 중...";
  try {
    const r = await fetch("data.json?t=" + Date.now(), { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    const raw = Array.isArray(d) ? d : (Array.isArray(d?.notes) ? d.notes : []);
    const upd = fmtKST((!Array.isArray(d) && d?.updated_at) || r.headers.get("Last-Modified"));

    state.data = raw.map(normalize);
    const D = state.data;

    $("subText").innerHTML = `<span>Notion 시음 기록 아카이브</span>` +
      (upd ? `<span class="sync-pill"><i class="sync-dot"></i>최근 업데이트 ${esc(upd)}</span>` : "");
    $("kTotal").textContent = `${D.length}건`;
    $("kFav").textContent = `${D.filter(x => x.fav).length}건`;
    $("kOri").textContent = `${new Set(D.map(x => x.o).filter(Boolean)).size}곳`;
    $("kRoa").textContent = `${new Set(D.map(x => x.rg).filter(Boolean)).size}곳`;

    fillSelect("fOri", D.map(x => x.o));
    fillSelect("fRoa", D.map(x => x.rg));
    fillSelect("fProc", D.map(x => x.p));
    fillSelect("fBrew", D.map(x => x.b));
  } catch (err) {
    console.error("data.json 불러오기 실패:", err);
    state.loadErr = true;
    $("subText").textContent = "Notion 시음 기록 아카이브";
  }
  render();
}

loadData();
