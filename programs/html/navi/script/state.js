// ================================================================
// state.js
// 設定値・全スクリプト共有の状態・矢印画像のプリフェッチ。
// 他のスクリプトより先に読み込むこと（ここで宣言した定数・変数を全員が参照する）。
// ================================================================

// ================================================================
// State
// ================================================================
// 経路探索API は shared/api-client.js の ikunaviFetch("/api/...") で呼ぶ（ブラウザでの計算・静的データ・サーバーを振り分ける）

// イベントモード: navi/?event=1 で有効化。
// event.csv に登録されたイベント名（屋台など）を検索候補に加え、イベント名でルート検索できる。
// ?to_event=<id>・?from_event=<id>（event.csv の id で展示を呼び出す。data.js の applyUrlParams）でも有効になる。
const EVENT_MODE = (() => {
  const q = new URLSearchParams(location.search);
  return q.get("event") === "1" || q.has("to_event") || q.has("from_event");
})();
// 経路の線・ドットなど、CSS(var(--accent))を参照できないJS描画箇所で使うアクセントカラー
const ACCENT_COLOR = EVENT_MODE ? "#EA580C" : "#3B82F6";
// 屋外で今歩いている区間（今のステップの線）の色。地図と AR で同じ黄緑にする
const CURRENT_EDGE_COLOR = "#84CC16";
if (EVENT_MODE) {
  document.body.classList.add("event-mode");
  document.getElementById("event-badge").style.display = "inline-flex";
  ["from-input", "to-input", "to-input-gps", "fac-from-input"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.placeholder = "教室名・屋台名";
  });
}

let map;
let mapReady = false;
let mapUnavailable = false;   // Google Maps を読み込めなかった（読み込みの失敗・キーの拒否など）
let _mapWaiters = [];

// 検索が Google Maps の読み込みを待つ上限。これを過ぎたら地図なしで案内を始める
// （屋内の案内は写真とフロアマップだけで動く。地図が後から読み込めたら initMap が経路を描き直す）
const MAP_WAIT_MS = 8000;

/** 屋外の地図（Google Maps）を描ける状態か。地図を使う処理は、これが偽なら何もしない */
function hasMap() {
  return mapReady && !!map;
}

function _resolveMapWaiters() {
  const waiters = _mapWaiters;
  _mapWaiters = [];
  waiters.forEach(fn => fn());
}

// Google Maps 読み込み完了(initMap)まで待つ（教室一覧の表示自体は Maps を待たず即座に行う）。
// 読み込みに失敗したとき・MAP_WAIT_MS を過ぎたときも待つのをやめる。地図を使えるかを true / false で返す
function waitForMapReady() {
  if (mapReady || mapUnavailable) return Promise.resolve(hasMap());
  return new Promise(resolve => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve(hasMap());
    };
    const timer = setTimeout(() => {
      console.warn(`[ikunavi] Google Maps が ${MAP_WAIT_MS / 1000} 秒で読み込めないため、地図なしで案内します`);
      finish();
    }, MAP_WAIT_MS);
    _mapWaiters.push(finish);
  });
}

// initMap が呼ぶ（地図の準備ができた）
function markMapReady() {
  mapReady = true;
  mapUnavailable = false;
  document.getElementById("map-unavailable")?.remove();
  _resolveMapWaiters();
}

// Google Maps を読み込めなかった。待っている検索を先へ進め、地図の場所に案内を出す
function markMapUnavailable(reason) {
  if (mapReady && reason !== "auth") return;
  console.warn("[ikunavi] Google Maps を使えません:", reason);
  mapReady = false;
  mapUnavailable = true;
  // キーの拒否は地図を作ったあとに届くことがある。それまでに描いた線・印を外す
  [...outdoorPolylines, stepMarker, gpsMarker, gpsCircle].forEach(o => o && o.setMap(null));
  outdoorPolylines = [];
  stepMarker = gpsMarker = gpsCircle = null;
  showMapUnavailableNote();
  _resolveMapWaiters();
}

// 地図の場所に「読み込めませんでした」を出す。Google Maps はキーの拒否のとき #map の中身を
// 自分のエラー表示で置き換えることがあるため、地図に切り替えるたび（switchView）にも呼ぶ
function showMapUnavailableNote() {
  const area = document.getElementById("map");
  if (area && !document.getElementById("map-unavailable")) {
    const note = document.createElement("div");
    note.id = "map-unavailable";
    note.setAttribute("role", "status");
    note.style.cssText = "position:absolute;inset:0;display:flex;align-items:center;justify-content:center;"
      + "padding:16px;text-align:center;font-size:13px;line-height:1.7;color:#555;background:#f3f3f3;z-index:5";
    note.textContent = "屋外の地図を読み込めませんでした。写真と矢印で案内を続けられます（屋内の案内はそのまま使えます）。";
    if (getComputedStyle(area).position === "static") area.style.position = "relative";
    area.appendChild(note);
  }
}

let searchMode    = "room";
let facSearchMode = "room";
let gpsCoords     = null;
let facGpsCoords  = null;
let allNodes   = [];
let allRooms   = [];        // [{room, display, building, isEvent?}, ...] roomはAPI用の生の名前、displayは表示名
let roomsByBuilding = {};   // {"10": ["101A", ...], ...}
let buildingNames = {};     // {10: "10号館", ...} data/building_name.csv 由来（未登録は "{id}号館"）

let pathCoords  = [];
let pathEdges   = [];  // path_coords[i]→[i+1] に対応する区間情報（type/length/name）。音声案内に使う
let destSide    = "";  // APIが指定した目的地そのものの左右("right"/"left"/"")。dest_side未対応のレスポンスでは""
let destPosition = null;        // その側の教室のうち、手前から数えて何番目か(1始まり)
let destCount     = null;       // その側にある教室の総数
let destDisplay   = "";         // 目的地そのものの表示名
let destNearestDisplay = "";    // 一番手前(先頭)の教室の表示名
let currentStep = 0;

let outdoorPolylines = [];
let stepMarker       = null;
let gpsMarker        = null;
let gpsCircle        = null;

let svgBuilding    = null;
let svgFloor       = null;
let svgOverlay     = null;
let svgOrigViewBox = null;
let svgViewW       = 1400;
let svgViewH       = 1000;

let edgeImages  = {};
let imgByStep = {};  // step_index → <img> DOM element
let svgCache      = {};  // `${building}_${floor}` → SVG text or null (prefetched)
let arrowBlobUrls = {};  // "straight"|"right"|"left" → blob: URL (prefetched)

// ================================================================
// 方向矢印: 閾値設定（後から変更しやすいように定数で管理）
// ================================================================
// 直進と判定する折れ角の上限（絶対値）: 単位は度
// ±STRAIGHT_THRESHOLD_DEG 以内なら直進、それ以上なら左右折とみなす。
// 人間計測データのブレ（廊下直進でも±10〜15度は発生）を考慮すること。
// 推奨範囲: 30（厳しめ） 〜 60（ゆるめ）
const STRAIGHT_THRESHOLD_DEG = 45;  // ← この値を調整してください
// ================================================================

const ARROW_URL = {
  straight: "https://cdn.iku-navi.net/Straight.png",
  right:    "https://cdn.iku-navi.net/right.png",
  left:     "https://cdn.iku-navi.net/left.png",
};

// 矢印画像をblob URLとして事前取得（オフライン時でも表示できるようにメモリに保持）
async function prefetchArrowImages() {
  await Promise.allSettled(
    Object.entries(ARROW_URL).map(async ([key, url]) => {
      try {
        const res = await fetch(url);
        if (res.ok) arrowBlobUrls[key] = URL.createObjectURL(await res.blob());
      } catch {}
    })
  );
}
