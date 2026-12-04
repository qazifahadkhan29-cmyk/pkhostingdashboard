// Live refresh: pages with data-refresh="N" re-fetch themselves every N seconds and swap <main>.
(function () {
  var s = parseInt(document.body.dataset.refresh || "0", 10);
  if (!s) return;
  setInterval(async function () {
    var a = document.activeElement;
    if (a && /INPUT|SELECT|TEXTAREA/.test(a.tagName)) return;
    try {
      var r = await fetch(location.href, { headers: { "X-Requested-With": "refresh" } });
      if (!r.ok) return;
      var doc = new DOMParser().parseFromString(await r.text(), "text/html");
      var fresh = doc.querySelector("main");
      if (fresh) document.querySelector("main").innerHTML = fresh.innerHTML;
    } catch (e) {}
  }, s * 1000);
})();
