// ================================================================
// maps-loader.js
// Google Maps JavaScript API を読み込む。読み込めないとき（スクリプトの取得に失敗・キーが無い・
// キーが拒否された）は markMapUnavailable() で検索の待ちを解き、地図なしで案内できるようにする。
// ================================================================
(function () {
  // キーの拒否（使えるドメインの制限・無効なキーなど）のとき Google Maps が呼ぶ
  window.gm_authFailure = () => markMapUnavailable("auth");

  const key = typeof CONFIG !== "undefined" ? CONFIG.GOOGLE_MAPS_API_KEY : "";
  if (!key) {
    markMapUnavailable("no-key");   // config.js が無い（ビルドで作られていない）
    return;
  }
  const _ms = document.createElement("script");
  _ms.src   = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(key)}&callback=initMap`;
  _ms.async = true;
  _ms.defer = true;
  _ms.onerror = () => markMapUnavailable("load-error");
  document.body.appendChild(_ms);
})();
