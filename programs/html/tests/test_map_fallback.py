"""Google Maps を読み込めないときも案内を続けられること（navi/script/state.js・map.js・maps-loader.js）。

検索（fetchRouteAndNavigate）は、屋外の経路を地図に描くため Google Maps の準備（initMap）を待つ。
読み込みに失敗した・キーが拒否された・時間内に来なかったときは、待つのをやめて地図なしで進め、
地図を使う処理（経路の線・現在地の印）は何もしないこと、後から読み込めたら描き直すことを確かめる。

ブラウザで読み込むスクリプトを Node の vm でそのまま読み、document・google.maps・setTimeout の
代わりを置いて動かす。Node が無い環境ではスキップする。
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "navi" / "script"
FILES = ["state.js", "map.js", "page.js", "gps.js", "maps-loader.js"]

RUNNER = r"""
const vm = require("vm");
const fs = require("fs");
const [dir, files, scenario] = [process.argv[1], JSON.parse(process.argv[2]), process.argv[3]];

// ---- document の代わり（getElementById で取れる要素を id ごとに持つ） ----
const registry = {};
function makeEl(id = "") {
  const el = {
    id, style: {}, children: [], textContent: "",
    setAttribute() {}, addEventListener() {},
    appendChild(c) { this.children.push(c); if (c.id) registry[c.id] = c; return c; },
    remove() { delete registry[this.id]; },
  };
  return el;
}
const appended = [];   // body に足された <script>
const document = {
  body: { classList: { add() {} }, appendChild(s) { appended.push(s); } },
  addEventListener() {},
  createElement() { return makeEl(); },
  getElementById(id) {
    if (id === "map-unavailable") return registry[id] || null;
    return registry[id] || (registry[id] = makeEl(id));
  },
};

// ---- setTimeout の代わり（時間を進めずに、後から発火させる） ----
let timers = [];
const fireTimers = () => { const t = timers; timers = []; t.forEach(x => x.fn()); };

// ---- google.maps の代わり（作った線・印を数える） ----
const made = { Polyline: 0, Marker: 0, Circle: 0, Map: 0 };
function fakeGoogle({ throwOnMap = false } = {}) {
  class Overlay { constructor() {} setMap() {} setPosition() {} }
  return { maps: {
    Map: class { constructor() { if (throwOnMap) throw new Error("boom"); made.Map++; }
                 setHeading() {} setCenter() {} setZoom() {} panTo() {} },
    Polyline: class extends Overlay { constructor() { super(); made.Polyline++; } },
    Marker:   class extends Overlay { constructor() { super(); made.Marker++; } },
    Circle:   class extends Overlay { constructor() { super(); made.Circle++; } },
    SymbolPath: { CIRCLE: 0 },
    event: { trigger() {} },
  } };
}

const warns = [];
const ctx = {
  console: { ...console, warn: (...a) => warns.push(a.join(" ")) },
  document, location: { search: "" }, URLSearchParams, Promise, Math, JSON,
  getComputedStyle: () => ({ position: "static" }),
  setTimeout: (fn, ms) => { const t = { fn, ms }; timers.push(t); return t; },
  clearTimeout: t => { timers = timers.filter(x => x !== t); },
  CONFIG: { GOOGLE_MAPS_API_KEY: scenario === "no-key" ? "" : "TESTKEY" },
};
ctx.window = ctx;
vm.createContext(ctx);
for (const f of files) {
  // ブラウザでは全スクリプトが同じ場所に宣言を置く。vm でも共有できるよう、let/const を var として読む
  const src = fs.readFileSync(`${dir}/${f}`, "utf8").replace(/^(let|const) /gm, "var ");
  vm.runInContext(src, ctx, { filename: f });
}
vm.runInContext("function calcRouteHeading() { return null; }", ctx);

const run = code => vm.runInContext(code, ctx);
// 屋外2地点→屋内1地点の経路
const ROUTE = `pathCoords = [
  { building: 0, lat: 35.61, lng: 139.55 }, { building: 0, lat: 35.611, lng: 139.551 },
  { building: 10, floor: 3 } ]; currentStep = 0;`;
const tryDraw = () => run(`drawFullOutdoorRoute(); moveMapTo(pathCoords[0], 0); renderGpsOnMap(35.61, 139.55, 10);`);
const settled = async p => { let v = "pending"; p.then(x => { v = x; }); await new Promise(r => setImmediate(r)); return v; };

(async () => {
  const out = { scriptTags: appended.length, src: appended[0] && appended[0].src };
  if (scenario === "load-error") {
    const p = run("waitForMapReady()");
    appended[0].onerror();
    out.wait = await settled(p);
    tryDraw();
  } else if (scenario === "no-key") {
    out.wait = await settled(run("waitForMapReady()"));
  } else if (scenario === "timeout-then-late") {
    const p = run("waitForMapReady()");
    out.beforeTimeout = await settled(p);
    out.timerMs = timers.map(t => t.ms);
    fireTimers();
    out.wait = await settled(p);
    run(ROUTE); tryDraw();
    out.drawnBeforeLoad = { ...made };
    ctx.google = fakeGoogle();
    run("initMap()");
    out.hasMapAfterLoad = run("hasMap()");
  } else if (scenario === "ok") {
    const p = run("waitForMapReady()");
    ctx.google = fakeGoogle();
    run("initMap()");
    out.wait = await settled(p);
    out.timersLeft = timers.length;
    run(ROUTE); tryDraw();
  } else if (scenario === "auth-after-ready") {
    ctx.google = fakeGoogle();
    run("initMap()");
    run(ROUTE); tryDraw();                 // 拒否が届く前に、経路の線・印を描いていた
    out.drawnBeforeAuth = { ...made };
    run("gm_authFailure()");
    out.leftAfterAuth = run("outdoorPolylines.length + [stepMarker, gpsMarker, gpsCircle].filter(Boolean).length");
    out.wait = await settled(run("waitForMapReady()"));
    tryDraw();
  } else if (scenario === "map-throws") {
    const p = run("waitForMapReady()");
    ctx.google = fakeGoogle({ throwOnMap: true });
    run("initMap()");
    out.wait = await settled(p);
  }
  out.made = made;
  out.note = registry["map-unavailable"] ? registry["map-unavailable"].textContent : null;
  out.hasMap = run("hasMap()");
  out.warns = warns.length;
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e.stack)); process.exit(1); });
"""


def run(scenario: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node が無い環境では実行しない")
    result = subprocess.run(
        [node, "-e", RUNNER, str(SCRIPT_DIR), json.dumps(FILES), scenario],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_読み込めれば地図を待って経路を描く():
    out = run("ok")
    assert out["src"].startswith("https://maps.googleapis.com/maps/api/js?key=TESTKEY&callback=initMap")
    assert out["wait"] is True
    assert out["timersLeft"] == 0          # 読み込めたら待ちの上限のタイマーは止める
    assert out["made"]["Polyline"] > 0 and out["made"]["Marker"] == 2 and out["made"]["Circle"] == 1
    assert out["note"] is None and out["hasMap"] is True


def test_スクリプトを読み込めなければすぐ地図なしで進む():
    out = run("load-error")
    assert out["wait"] is False            # 待ちが解ける（以前はここで止まり、検索が終わらなかった）
    assert out["made"] == {"Polyline": 0, "Marker": 0, "Circle": 0, "Map": 0}   # 地図の処理は何もしない
    assert "地図を読み込めませんでした" in out["note"]


def test_キーが無ければ読み込まずに地図なしで進む():
    out = run("no-key")
    assert out["scriptTags"] == 0
    assert out["wait"] is False
    assert out["note"]


def test_時間内に来なければ地図なしで進み_後から来たら描き直す():
    out = run("timeout-then-late")
    assert out["beforeTimeout"] == "pending"
    assert out["timerMs"] == [8000]
    assert out["wait"] is False
    assert out["drawnBeforeLoad"]["Polyline"] == 0
    # 後から initMap が呼ばれたら、案内中の屋外の経路を描き、今の地点に印を置く
    assert out["hasMapAfterLoad"] is True
    assert out["made"]["Polyline"] > 0 and out["made"]["Marker"] >= 1
    assert out["note"] is None


def test_キーを拒否されたら地図の処理をやめる():
    # 上限超過・使えるドメインの制限などで、Google Maps が gm_authFailure を呼ぶ場合
    out = run("auth-after-ready")
    assert out["drawnBeforeAuth"]["Polyline"] > 0
    assert out["leftAfterAuth"] == 0       # 描いてあった線・印を外す
    assert out["wait"] is False and out["hasMap"] is False
    assert out["made"] == out["drawnBeforeAuth"]   # 拒否のあとは新しく描かない
    assert out["note"]


def test_地図を作れなくても止まらない():
    out = run("map-throws")
    assert out["wait"] is False and out["note"]
