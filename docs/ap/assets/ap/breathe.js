/* The page breathes.
   - Pixel art (the early-access message, the logo, the cart bag) is redrawn as a grid of tiles that swell and ripple
     on a slow ~5.5s breath, with the odd digital stutter where a band of rows slips sideways.
   - Loose pixels peel off the message, wander across the page on a drifting flow field, and find their way home.
   - A faint dust of the same ink floats everywhere, blinking and hopping a block at a time.
   Reduced-motion: everything is drawn once, still. */
(function () {
  var RM = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var DPR = Math.min(2, window.devicePixelRatio || 1);
  var INK = [34, 25, 47];
  var T0 = performance.now();
  function now() { return (performance.now() - T0) / 1000; }
  function F(x, y, t) {            // smooth, cheap pseudo-noise in [-1, 1]
    return Math.sin(x * 1.7 + t * .9 + Math.sin(y * 1.3 - t * .5) * 1.4) * .6 + Math.sin(y * 2.3 - t * .7 + Math.sin(x * .9 + t * .3) * 1.1) * .4;
  }
  function breath(t) { return .5 - .5 * Math.cos(t * 2 * Math.PI / 5.5); }   // 0 = exhaled, 1 = full breath
  function rnd(a, b) { return a + Math.random() * (b - a); }

  /* ---------- pixel art that breathes in place ---------- */
  var breathers = [];
  function Breather(img, o) {
    var cv = document.createElement("canvas"), cs = getComputedStyle(img);
    cv.className = img.className + " ap-breathe"; cv.style.cssText = img.style.cssText;
    cv.setAttribute("role", "img"); cv.setAttribute("aria-label", img.alt || "");
    var r = img.naturalWidth / img.naturalHeight;
    if (!img.style.height || img.style.height === "auto") { cv.style.height = "auto"; cv.style.aspectRatio = String(r); }
    if (cs.display === "inline") cv.style.display = "inline-block";
    var cols = o.cols, rows = Math.max(1, Math.round(cols / r)), sw = img.naturalWidth / cols, sh = img.naturalHeight / rows;
    // which tiles have any ink (skip the empty ones every frame)
    var probe = document.createElement("canvas"); probe.width = cols; probe.height = rows;
    var pc = probe.getContext("2d"); pc.drawImage(img, 0, 0, cols, rows);
    var data = pc.getImageData(0, 0, cols, rows).data, tiles = [];
    for (var j = 0; j < rows; j++) for (var i = 0; i < cols; i++) {
      var a = data[(j * cols + i) * 4 + 3];
      if (a > 3) tiles.push({ i: i, j: j, a: a, r: data[(j * cols + i) * 4], g: data[(j * cols + i) * 4 + 1], b: data[(j * cols + i) * 4 + 2] });
    }
    img.parentNode.insertBefore(cv, img); img.style.display = "none";   // swap in only once the tiles are known
    this.img = img; this.cv = cv; this.ctx = cv.getContext("2d"); this.o = o;
    this.cols = cols; this.rows = rows; this.sw = sw; this.sh = sh; this.tiles = tiles;
    this.glitch = null; this.nextGlitch = now() + rnd(2, 5);
    this.size();
  }
  Breather.prototype.size = function () {
    var w = this.cv.clientWidth, h = this.cv.clientHeight;
    if (!w || !h) return false;
    if (this.w !== w || this.h !== h) {
      this.w = w; this.h = h;
      this.cv.width = Math.round(w * DPR); this.cv.height = Math.round(h * DPR);
    }
    return true;
  };
  Breather.prototype.draw = function (t) {
    if (!this.size()) return;
    var c = this.ctx, o = this.o, W = this.cv.width, H = this.cv.height, tw = W / this.cols, th = H / this.rows;
    var b = breath(t + o.phase), A = o.amp * (.3 + .7 * b), S = o.swell * b;
    if (!RM && t > this.nextGlitch) {                       // a band of rows slips sideways for a moment
      var j0 = Math.floor(Math.random() * this.rows);
      this.glitch = { j0: j0, j1: j0 + 1 + Math.floor(Math.random() * Math.max(1, this.rows / 6)), dx: (Math.random() < .5 ? -1 : 1) * (1 + Math.floor(Math.random() * 3)), until: t + rnd(.08, .26) };
      this.nextGlitch = t + rnd(1.8, 6);
    }
    var g = this.glitch && t < this.glitch.until ? this.glitch : null;
    c.clearRect(0, 0, W, H); c.imageSmoothingEnabled = false;
    for (var k = 0; k < this.tiles.length; k++) {
      var p = this.tiles[k], u = p.i / this.cols, v = p.j / this.rows;
      var dx = F(u * 3, v * 3, t) * A * tw, dy = F(v * 3 + 5, u * 3 + 2, t * 1.1) * A * th;
      var s = 1 + S * (.6 + .4 * F(u * 2 + 9, v * 2, t * .6));
      if (g && p.j >= g.j0 && p.j < g.j1) dx += g.dx * tw;
      var w = tw * s + .8, h = th * s + .8;
      c.drawImage(this.img, p.i * this.sw, p.j * this.sh, this.sw, this.sh,
        Math.round(p.i * tw + tw / 2 + dx - w / 2), Math.round(p.j * th + th / 2 + dy - h / 2), Math.ceil(w), Math.ceil(h));
    }
  };

  /* ---------- the loose pixels: one fixed layer over the whole page ---------- */
  var layer, lc, wanderers = [], dust = [], home = null;
  function makeLayer() {
    layer = document.createElement("canvas"); layer.className = "ap-layer"; layer.setAttribute("aria-hidden", "true");
    document.body.appendChild(layer); lc = layer.getContext("2d");
    function fit() { layer.width = Math.round(innerWidth * DPR); layer.height = Math.round(innerHeight * DPR); }
    fit(); addEventListener("resize", fit);
  }
  function seedWanderers(br) {                 // copies of the message's own blocks, haze and ink
    home = br;
    var pool = br.tiles.slice().sort(function () { return Math.random() - .5; }), n = Math.min(innerWidth < 700 ? 70 : 140, pool.length);
    for (var k = 0; k < n; k++) {
      var p = pool[k];
      wanderers.push({ p: p, x: 0, y: 0, ox: 0, oy: 0, state: 0, t0: now() + rnd(0, 14), out: rnd(5, 12), back: rnd(3, 6), sz: rnd(1, p.a > 170 ? 1.6 : 2.6),
        sp: rnd(18, 48), seed: rnd(0, 100), col: "rgba(" + p.r + "," + p.g + "," + p.b + "," }); // alpha appended per frame
    }
    var nd = innerWidth < 700 ? 26 : 55;
    for (var d = 0; d < nd; d++) dust.push({ x: rnd(0, innerWidth), y: rnd(0, innerHeight), s: Math.round(rnd(3, 16)), a: rnd(.05, .3), seed: rnd(0, 100), hop: now() + rnd(1, 8) });
  }
  function snap(v, q) { return Math.round(v / q) * q; }
  function drawLayer(t) {
    var W = innerWidth, H = innerHeight;
    lc.setTransform(DPR, 0, 0, DPR, 0, 0); lc.clearRect(0, 0, W, H);
    var b = breath(t), dt = Math.min(.05, t - (drawLayer.last || t)); drawLayer.last = t;
    // dust: slow drift on the flow field, breathing alpha, the odd one-block hop
    for (var k = 0; k < dust.length; k++) {
      var d = dust[k], ang = F(d.x * .004, d.y * .004 + d.seed, t * .15) * Math.PI;
      d.x += Math.cos(ang) * 9 * dt; d.y += Math.sin(ang) * 9 * dt - 2 * dt;
      if (t > d.hop) { d.x += (Math.random() < .5 ? -1 : 1) * d.s; d.y += (Math.random() < .5 ? -1 : 1) * d.s; d.hop = t + rnd(1.5, 9); }
      if (d.x < -20) d.x = W + 10; if (d.x > W + 20) d.x = -10; if (d.y < -20) d.y = H + 10; if (d.y > H + 20) d.y = -10;
      var al = d.a * (.45 + .55 * (.5 + .5 * Math.sin(t * 1.1 + d.seed)));
      var s = d.s * (.85 + .3 * b);
      lc.fillStyle = "rgba(" + INK[0] + "," + INK[1] + "," + INK[2] + "," + al.toFixed(3) + ")";
      lc.fillRect(snap(d.x, 2), snap(d.y, 2), Math.round(s), Math.round(s));
    }
    if (!home || !home.w) return;
    var r = home.cv.getBoundingClientRect(), tw = r.width / home.cols, th = r.height / home.rows;
    for (var i = 0; i < wanderers.length; i++) {
      var w = wanderers[i], hx = r.left + (w.p.i + .5) * tw, hy = r.top + (w.p.j + .5) * th, k2 = t - w.t0, al, x, y;
      if (k2 < 0) continue;
      if (k2 < w.out) {                                       // drifting away on the current
        var ang2 = F(w.ox * .006 + w.seed, w.oy * .006, t * .2) * Math.PI * 1.2 + (w.seed % 6.28);
        w.ox += Math.cos(ang2) * w.sp * dt; w.oy += Math.sin(ang2) * w.sp * dt;
        w.bx = w.ox; w.by = w.oy;
        x = hx + w.ox; y = hy + w.oy; al = Math.min(1, k2 / .6);
      } else if (k2 < w.out + w.back) {                       // pulled back home
        var e = (k2 - w.out) / w.back; e = e * e * (3 - 2 * e);
        x = hx + w.bx * (1 - e) + F(e * 4, w.seed, t) * 6 * (1 - e); y = hy + w.by * (1 - e);
        al = 1 - Math.max(0, (e - .85) / .15);
      } else { w.t0 = t + rnd(1, 10); w.ox = w.oy = 0; w.out = rnd(5, 12); continue; }
      var sz = Math.max(2, tw * w.sz * (.8 + .4 * b));
      lc.fillStyle = w.col + (w.p.a / 255 * al).toFixed(3) + ")";
      lc.fillRect(snap(x - sz / 2, 2), snap(y - sz / 2, 2), Math.round(sz), Math.round(sz));
    }
  }

  /* ---------- start ---------- */
  function loaded(img) { return new Promise(function (res) { if (img.complete && img.naturalWidth) res(img); else { img.addEventListener("load", function () { res(img); }); img.addEventListener("error", function () { res(null); }); } }); }
  function start() {
    // Each image joins as soon as it has loaded; nothing waits on the others (the hidden menu's lazy logo never loads).
    function add(img, o, then) {
      if (!img || img.offsetParent === null) return;              // hidden copies (e.g. the side menu's logo) stay as they are
      img.loading = "eager";
      loaded(img).then(function (i) {
        if (!i) return;
        try { var b = new Breather(i, o); breathers.push(b); b.draw(RM ? 0 : now()); if (then) then(b); }
        catch (e) { i.style.display = ""; if (window.console) console.warn("breathe:", e); }   // never leave a blank hole
      });
    }
    makeLayer();
    add(document.querySelector('img[alt="Early access only"]'), { cols: 69, amp: .55, swell: .35, phase: 0 }, function (b) { if (!RM) seedWanderers(b); });
    document.querySelectorAll("img.logo").forEach(function (l) { add(l, { cols: 26, amp: .3, swell: .2, phase: .8 }); });
    add(document.querySelector('img[alt="Shopping bag"]'), { cols: 11, amp: .22, swell: .25, phase: 1.6 });
    function frame() {
      var t = now();
      for (var k = 0; k < breathers.length; k++) breathers[k].draw(t);
      drawLayer(t); requestAnimationFrame(frame);
    }
    if (!RM) requestAnimationFrame(frame);
    else addEventListener("resize", function () { breathers.forEach(function (b) { b.draw(0); }); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
