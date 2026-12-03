/* The page is alive, gently, and flat.
   - The pixel art (the early-access message, the logo) is the site's original low-res picture, split 1:1: the
     original's loose pixels around it stay put as a still wall behind, and the art itself sits on top of that wall.
   - The art stays put and turns on the spot with the phone's tilt (gyro), on a computer gently with the mouse, like an
     object twisted in your hand: it tilts in perspective and slowly shows its pixel-stepped side. The edge pixels float
     just in front of it.
   - A faint dust of ink drifts slowly about. The cart drawer gets the same pixel look.
   Reduced-motion: everything is drawn once, still. */
(function () {
  var RM = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var DPR = Math.min(2, window.devicePixelRatio || 1);
  var INK = [34, 25, 47];
  var T0 = performance.now();
  function now() { return (performance.now() - T0) / 1000; }
  function rnd(a, b) { return a + Math.random() * (b - a); }
  function irand(a, b) { return Math.floor(rnd(a, b + 1)); }
  function heavy(a, b) { var u = Math.random(); return a + (b - a) * u * u * u; }   // mostly short, sometimes long
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  /* ---------- tilt / mouse -> a gentle drift ---------- */
  var tilt = { x: 0, y: 0, src: null, g0: null }, drift = { ry: 0, rx: 0 };
  addEventListener("deviceorientation", function (e) {
    if (e.gamma == null || e.beta == null) return;
    if (!tilt.g0) tilt.g0 = { b: e.beta, g: e.gamma };              // however the phone is held at first = centre
    tilt.g0.b += (e.beta - tilt.g0.b) * .002; tilt.g0.g += (e.gamma - tilt.g0.g) * .002;   // and slowly re-centres
    tilt.x = clamp((e.gamma - tilt.g0.g) / 20, -1, 1); tilt.y = clamp((e.beta - tilt.g0.b) / 20, -1, 1); tilt.src = "gyro";
  });
  addEventListener("mousemove", function (e) {
    if (tilt.src === "gyro") return;
    tilt.x = clamp(e.clientX / innerWidth * 2 - 1, -1, 1); tilt.y = clamp(e.clientY / innerHeight * 2 - 1, -1, 1); tilt.src = "mouse";
  }, { passive: true });
  var asked = false;                                                 // iOS asks permission for motion on the first tap
  function askMotion() {
    if (asked) return; asked = true;
    var D = window.DeviceOrientationEvent;
    if (D && typeof D.requestPermission === "function") D.requestPermission().catch(function () {});
  }
  addEventListener("touchend", askMotion, { passive: true }); addEventListener("click", askMotion);
  function stepDrift(dt) {
    // the pictures stay where they are and turn on the spot, like an object twisted in your hand
    var max = innerWidth < 700 ? 28 : 20, k = 1 - Math.exp(-dt * 4);     // degrees; quick but smooth ease
    drift.ry += (tilt.x * max - drift.ry) * k; drift.rx += (-tilt.y * max - drift.rx) * k;
  }
  // one slow, uneven breath shared by everything
  function breath(t) { return .5 + .32 * Math.sin(t * .9 + 1.3 * Math.sin(t * .23)) + .18 * Math.sin(t * 1.7 + 2 * Math.sin(t * .41)); }

  /* ---------- a piece of pixel art: still core + breathing edge pixels ---------- */
  var pieces = [];
  function gridData(src, cols, rows) {
    var c = document.createElement("canvas"); c.width = cols; c.height = rows;
    var x = c.getContext("2d"); x.drawImage(src, 0, 0, cols, rows);
    return x.getImageData(0, 0, cols, rows);
  }
  function Piece(img, o, coreSrc, haloSrc) {
    var cv = document.createElement("canvas"), cs = getComputedStyle(img);
    cv.className = img.className + " ap-breathe"; cv.style.cssText = img.style.cssText;
    cv.setAttribute("role", "img"); cv.setAttribute("aria-label", img.alt || "");
    var r = img.naturalWidth / img.naturalHeight;
    if (!img.style.height || img.style.height === "auto") { cv.style.height = "auto"; cv.style.aspectRatio = String(r); }
    if (cs.display === "inline") cv.style.display = "inline-block";
    var core, halo, hc, hr, B = 1, extra = null;
    if (coreSrc) {                                                    // the original picture, split 1:1: still art + its loose pixels
      core = coreSrc; extra = haloSrc;
    } else {                                                          // split the image itself: solid = core, faint = edge
      var cols = o.cols, rows = Math.max(1, Math.round(cols / r)), d = gridData(img, cols, rows), cd = new ImageData(cols, rows);
      halo = new ImageData(cols, rows); hc = cols; hr = rows;
      for (var q = 0; q < d.data.length; q += 4) {
        var dst = d.data[q + 3] >= 150 ? cd : halo;
        dst.data[q] = d.data[q]; dst.data[q + 1] = d.data[q + 1]; dst.data[q + 2] = d.data[q + 2]; dst.data[q + 3] = d.data[q + 3];
      }
      core = document.createElement("canvas"); core.width = cols; core.height = rows; core.getContext("2d").putImageData(cd, 0, 0);
    }
    var cells = [];
    if (extra) [].forEach(function (q) {            // each one a whole block of the original, cut on its own edges
      cells.push({ x: q[0], y: q[1], w: q[2], h: q[3], a: 1, f: rnd(.45, 1.4), ph: rnd(0, 6.283), f2: rnd(.2, .6), ph2: rnd(0, 6.283), ph3: rnd(0, 6.283), amp: rnd(.06, .2) });
    });
    else for (var j = 0; j < hr; j++) for (var i = 0; i < hc; i++) {
      var p = (j * hc + i) * 4, a = halo.data[p + 3];
      if (a > (extra ? 1 : 3)) cells.push({ i: i, j: j, a: a / 255, col: "rgba(" + halo.data[p] + "," + halo.data[p + 1] + "," + halo.data[p + 2] + ",",
        f: rnd(.45, 1.4), ph: rnd(0, 6.283), f2: rnd(.2, .6), ph2: rnd(0, 6.283), ph3: rnd(0, 6.283), amp: rnd(.25, .9) });
    }
    // the picture's side (its "thickness"): the same shape in a paler ink, seen when it turns
    var side = document.createElement("canvas"); side.width = core.width || core.naturalWidth; side.height = core.height || core.naturalHeight;
    var sx = side.getContext("2d"); sx.drawImage(core, 0, 0); sx.globalCompositeOperation = "source-in"; sx.fillStyle = "rgb(128,122,140)"; sx.fillRect(0, 0, side.width, side.height);
    img.parentNode.insertBefore(cv, img); img.style.display = "none";
    if (extra) {                                                      // the original's surrounding pixels: a still wall behind it
      var bg = document.createElement("canvas"); bg.className = "ap-wall"; bg.setAttribute("aria-hidden", "true");
      bg.style.cssText = "position:absolute;pointer-events:none;margin:0;image-rendering:auto;";
      cv.parentNode.insertBefore(bg, cv); this.bg = bg; this.bgc = bg.getContext("2d");
      if (getComputedStyle(cv).position === "static") cv.style.position = "relative";   // keeps the art painted above the wall
    }
    this.img = img; this.cv = cv; this.ctx = cv.getContext("2d"); this.o = o; this.side = side;
    this.core = core; this.cells = cells; this.hc = hc || 1; this.hr = hr || 1; this.extra = extra;
    this.size();
  }
  Piece.prototype.size = function () {
    var w = this.cv.clientWidth, h = this.cv.clientHeight;
    if (!w || !h) return false;
    if (this.w !== w || this.h !== h) { this.w = w; this.h = h; this.cv.width = Math.round(w * DPR); this.cv.height = Math.round(h * DPR); this.wallDone = false; }
    if (this.bg) {                                                    // keep the wall exactly where the art sits, untouched by the turn
      var L = this.cv.offsetLeft + "px", T = this.cv.offsetTop + "px";
      if (this.bg.style.left !== L || this.bg.style.top !== T) { this.bg.style.left = L; this.bg.style.top = T; }
      if (!this.wallDone) {
        this.bg.style.width = w + "px"; this.bg.style.height = h + "px";
        this.bg.width = this.cv.width; this.bg.height = this.cv.height;
        this.bgc.imageSmoothingEnabled = true; this.bgc.imageSmoothingQuality = "high";
        this.bgc.clearRect(0, 0, this.bg.width, this.bg.height); this.bgc.drawImage(this.extra, 0, 0, this.bg.width, this.bg.height);
        this.wallDone = true;
      }
    }
    return true;
  };
  Piece.prototype.draw = function (t, still) {
    if (!this.size()) return;
    var c = this.ctx, W = this.cv.width, H = this.cv.height, b = still ? .5 : breath(t);
    var cw = W / this.hc, ch = H / this.hr, kx = this.extra ? W / this.extra.naturalWidth : 0, ky = this.extra ? H / this.extra.naturalHeight : 0;
    var moves = this.o.drift !== false && !still, ry = moves ? drift.ry : 0, rx = moves ? drift.rx : 0;
    if (moves) this.cv.style.transform = "perspective(" + Math.round(Math.max(this.w, this.h) * 3) + "px) rotateY(" + ry.toFixed(2) + "deg) rotateX(" + rx.toFixed(2) + "deg)";
    var sy = Math.sin(ry * Math.PI / 180), sxn = Math.sin(rx * Math.PI / 180);
    // the edge pixels float a little in front of the picture, so they slide slightly against it as it turns
    var lx = sy * (this.o.float || 10) * DPR, ly = -sxn * (this.o.float || 10) * DPR;
    c.clearRect(0, 0, W, H);
    var smooth = !!this.extra; c.imageSmoothingEnabled = smooth; if (smooth) c.imageSmoothingQuality = "high";
    // 1. edge pixels: slowly grow and shrink (the breathing), drift a little, never touch the art itself
    for (var k = 0; k < this.cells.length; k++) {
      var p = this.cells[k], s = 1, dx = 0, dy = 0, al = p.a;
      if (!still) {
        var n = .6 * Math.sin(t * p.f + p.ph) + .4 * Math.sin(t * p.f * .43 + p.ph2);
        s = clamp(1 + .5 * (b - .5) * 2 + .35 * n, .25, 1.7);   // breathes around its true size, so at rest it's 1:1
        dx = p.amp * Math.sin(t * p.f2 + p.ph3); dy = p.amp * Math.sin(t * p.f2 * .77 + p.ph2);
        al = p.a * clamp(.75 + .35 * n, .3, 1.1);
      }
      if (this.extra) continue;
      if (false) {
        if (!still) s = clamp(1 + .22 * (b - .5) * 2 + .2 * n, .6, 1.4);   // gentler: these are big blocks
        var bw = p.w * kx, bh = p.h * ky, tw = bw * s, th = bh * s;
        c.globalAlpha = still ? 1 : clamp(.9 + .18 * n, .6, 1);
        c.drawImage(this.extra, p.x, p.y, p.w, p.h, (p.x + p.w / 2) * kx + dx * bw - tw / 2 + lx, (p.y + p.h / 2) * ky + dy * bh - th / 2 + ly, tw, th);
        c.globalAlpha = 1;
        continue;
      }
      var sw = Math.max(1, Math.round(cw * s)), sh = Math.max(1, Math.round(ch * s));
      var X = Math.round((p.i + .5 + dx) * cw - sw / 2 + lx), Y = Math.round((p.j + .5 + dy) * ch - sh / 2 + ly);
      { c.fillStyle = p.col + Math.min(1, al).toFixed(3) + ")"; c.fillRect(X, Y, sw, sh); }
    }
    // 2. its side, revealed as it turns: the shape stepped back in chunky pixel steps
    if (moves) {
      var depth = (this.o.depth || 22) * DPR, cell = Math.max(1, W * (this.o.block || 1) / (this.core.width || this.core.naturalWidth));
      var ox = -sy * depth, oy = sxn * depth, steps = Math.ceil(Math.max(Math.abs(ox), Math.abs(oy)) / cell);
      for (var st = steps; st >= 1; st--) {
        var f = st / steps;
        c.drawImage(this.side, Math.round(ox * f / cell) * cell, Math.round(oy * f / cell) * cell, W, H);
      }
    }
    // 2. the art: still, crisp, on top
    c.drawImage(this.core, 0, 0, W, H);
  };

  /* ---------- dust: a few faint ink pixels drifting slowly about ---------- */
  var layer, lc, dust = [];
  function makeLayer() {
    layer = document.createElement("canvas"); layer.className = "ap-layer"; layer.setAttribute("aria-hidden", "true");
    document.body.appendChild(layer); lc = layer.getContext("2d");
    function fit() { layer.width = Math.round(innerWidth * DPR); layer.height = Math.round(innerHeight * DPR); }
    fit(); addEventListener("resize", fit);
    var nd = innerWidth < 700 ? 60 : 120;
    for (var d = 0; d < nd; d++) dust.push({ x: rnd(0, innerWidth), y: rnd(0, innerHeight), s: 2 * irand(1, 7), a: rnd(.05, .28),
      f: rnd(.3, 1), ph: rnd(0, 6.283), dir: rnd(0, 6.283), spd: rnd(5, 20), turn: rnd(.05, .25) * (Math.random() < .5 ? -1 : 1) });
  }
  function drawDust(t, dt) {
    var W = innerWidth, H = innerHeight;
    lc.setTransform(DPR, 0, 0, DPR, 0, 0); lc.clearRect(0, 0, W, H);
    for (var k = 0; k < dust.length; k++) {
      var d = dust[k];
      d.dir += d.turn * dt * Math.sin(t * .3 + d.ph);                 // slow, wandering curves
      d.x += Math.cos(d.dir) * d.spd * dt; d.y += Math.sin(d.dir) * d.spd * dt;
      if (d.x < -20) d.x = W + 10; if (d.x > W + 20) d.x = -10; if (d.y < -20) d.y = H + 10; if (d.y > H + 20) d.y = -10;
      var s = Math.max(2, Math.round(d.s * (.45 + .55 * breath(t + d.ph)) / 2) * 2);   // breathes too
      var al = d.a * (.6 + .4 * Math.sin(t * d.f + d.ph));
      lc.fillStyle = "rgba(" + INK[0] + "," + INK[1] + "," + INK[2] + "," + al.toFixed(3) + ")";
      lc.fillRect(Math.round(d.x + drift.ry * .6 - s / 2), Math.round(d.y - drift.rx * .6 - s / 2), s, s);
    }
  }

  /* ---------- the cart drawer: same low-res ink look ---------- */
  function pixCanvas(cols, rows, paint, rgb) {
    var c = document.createElement("canvas"); c.width = cols; c.height = rows;
    var x = c.getContext("2d"); paint(x);
    var im = x.getImageData(0, 0, cols, rows), d = im.data, solid = new Uint8Array(cols * rows), k;
    for (k = 0; k < cols * rows; k++) solid[k] = d[k * 4 + 3] > 90 ? 1 : 0;
    for (var j = 0; j < rows; j++) for (var i = 0; i < cols; i++) {
      k = j * cols + i; var q = k * 4;
      d[q] = rgb[0]; d[q + 1] = rgb[1]; d[q + 2] = rgb[2];
      if (solid[k]) { d[q + 3] = 255; continue; }
      var near = (i > 0 && solid[k - 1]) || (i < cols - 1 && solid[k + 1]) || (j > 0 && solid[k - cols]) || (j < rows - 1 && solid[k + cols]);
      d[q + 3] = near && Math.random() < .4 ? irand(40, 120) : Math.random() < .012 ? irand(25, 70) : 0;
    }
    x.putImageData(im, 0, 0); return c;
  }
  function pixImg(c, w, h, label) {
    var img = new Image(); img.src = c.toDataURL(); img.alt = label || "";
    img.style.cssText = "width:" + w + "px;height:" + h + "px;display:inline-block;vertical-align:middle;image-rendering:pixelated;";
    return img;
  }
  function pixText(el, cell) {                                     // swap an element's text for a pixel-art picture of it
    if (!el || el.dataset.apPix) return null;
    var txt = el.textContent.trim(); if (!txt) return null;
    el.dataset.apPix = 1;
    var cs = getComputedStyle(el), fs = parseFloat(cs.fontSize) || 16;
    var font = cs.fontStyle + " " + cs.fontWeight + " " + (fs / cell).toFixed(2) + "px " + cs.fontFamily;
    var m = document.createElement("canvas").getContext("2d"); m.font = font;
    var cols = Math.ceil(m.measureText(txt).width) + 2, rows = Math.ceil(fs * 1.3 / cell);
    var rgb = (cs.color.match(/\d+/g) || [0, 0, 0]).slice(0, 3).map(Number);
    var c = pixCanvas(cols, rows, function (x) { x.font = font; x.textBaseline = "middle"; x.fillStyle = "#000"; x.fillText(txt, 1, rows / 2 + .5); }, rgb);
    var img = pixImg(c, cols * cell, rows * cell, txt);
    el.textContent = ""; el.appendChild(img);
    return [img, cols];
  }
  function pixClose(a) {
    var svg = a && a.querySelector("svg");
    if (!svg || a.dataset.apPix) return null; a.dataset.apPix = 1;
    var n = 9, c = pixCanvas(n, n, function (x) { x.fillStyle = "#000"; for (var k = 1; k < n - 1; k++) { x.fillRect(k, k, 1, 1); x.fillRect(n - 1 - k, k, 1, 1); } }, [0, 0, 0]);
    var img = pixImg(c, 18, 18, ""); svg.parentNode.replaceChild(img, svg); return [img, n];
  }
  var add = function () {};
  var cart = { done: false, wrap: null, line: null, edge: null, cells: [], jag: [], next: 0 };
  function cartTick(t) {
    var wrap = cart.wrap || (cart.wrap = document.querySelector(".w-commerce-commercecartcontainerwrapper"));
    if (!wrap || !wrap.getClientRects().length) return;
    if (!cart.done) {
      cart.done = true;

      [pixText(wrap.querySelector(".w-commerce-commercecartheading"), 2), pixText(wrap.querySelector(".w-commerce-commercecartemptystate > div"), 2),
       pixClose(wrap.querySelector(".w-commerce-commercecartcloselink"))].forEach(function (r) {
        if (r) add(r[0], { cols: r[1], drift: false });
      });
      var head = wrap.querySelector(".w-commerce-commercecartheader"), cont = wrap.querySelector(".w-commerce-commercecartcontainer");
      if (head) { cart.line = document.createElement("canvas"); cart.line.className = "ap-pixline"; cart.line.setAttribute("aria-hidden", "true"); head.appendChild(cart.line); }
      if (cont) { cart.edge = document.createElement("canvas"); cart.edge.className = "ap-pixedge"; cart.edge.setAttribute("aria-hidden", "true"); cont.appendChild(cart.edge); }
    }
    if (t < cart.next) return;
    cart.next = t + (RM ? 1e9 : heavy(.04, .6));                    // flickers on an uneven beat
    var L = cart.line;
    if (L && L.clientWidth) {
      var n = Math.ceil(L.clientWidth / 3);
      if (L.width !== n) { L.width = n; L.height = 1; cart.cells = []; }
      var lx = L.getContext("2d"); lx.clearRect(0, 0, n, 1);
      for (var i = 0; i < n; i++) {
        if (cart.cells[i] == null || Math.random() < .06) cart.cells[i] = Math.random() < .12 ? rnd(.05, .35) : rnd(.75, 1);
        lx.fillStyle = "rgba(" + INK + "," + cart.cells[i].toFixed(2) + ")"; lx.fillRect(i, 0, 1, 1);
      }
    }
    var E = cart.edge;
    if (E && E.clientHeight) {
      var rows = Math.ceil(E.clientHeight / 3), w = 5;
      if (E.height !== rows) { E.width = w; E.height = rows; cart.jag = []; }
      var ex = E.getContext("2d"); ex.clearRect(0, 0, w, rows); ex.fillStyle = "#fff";
      for (var j = 0; j < rows; j++) {
        var jg = cart.jag[j]; if (jg == null) jg = rnd(0, 3);
        if (Math.random() < .15) jg = clamp(jg + (Math.random() < .5 ? -1 : 1), 0, w);   // the edge creeps in and out
        cart.jag[j] = jg;
        var full = Math.round(jg);
        if (full) ex.fillRect(w - full, j, full, 1);
        if (full < w && Math.random() < .25) { ex.globalAlpha = rnd(.3, .8); ex.fillRect(w - full - 1 - irand(0, 1), j, 1, 1); ex.globalAlpha = 1; }
      }
    }
  }

  /* ---------- start ---------- */
  function loadImg(src) { return new Promise(function (res) { var i = new Image(); i.onload = function () { res(i); }; i.onerror = function () { res(null); }; i.src = src; }); }
  function loaded(img) { return new Promise(function (res) { if (img.complete && img.naturalWidth) res(img); else { img.addEventListener("load", function () { res(img); }); img.addEventListener("error", function () { res(null); }); } }); }
  function start() {
    // Each picture joins once it has loaded AND is actually on screen. If it isn't yet (the page can load inside a window
    // that's still opening), keep checking instead of giving up, so it never stays blank.
    add = function (img, o) {
      if (!img || img.dataset.apOn) return;
      img.loading = "eager";
      if (!img.getClientRects().length || !img.clientWidth) { setTimeout(function () { add(img, o); }, 250); return; }
      img.dataset.apOn = 1;
      var tj = o.tiles ? fetch(o.tiles).then(function (x) { return x.json(); }).catch(function () { return []; }) : null;
      Promise.all([loaded(img), o.core ? loadImg(o.core) : null, o.halo ? loadImg(o.halo) : null, tj]).then(function (r) {
        if (r[3]) o.tilesData = r[3];
        if (!r[0]) { delete img.dataset.apOn; return; }
        try { var p = new Piece(r[0], o, r[1], r[2]); pieces.push(p); p.draw(now(), RM); }
        catch (e) { r[0].style.display = ""; if (window.console) console.warn("ap:", e); }   // never leave a blank hole
      });
    };
    makeLayer();
    var base = "assets/ap/";
    add(document.querySelector('img[alt="Early access only"]'), { core: base + "msg_core.png?v=3", halo: base + "msg_extra.png?v=3", tiles: base + "msg_extra.json?v=1", block: 9, depth: 22 });
    document.querySelectorAll("img.logo").forEach(function (l) { add(l, { core: base + "logo_core.png?v=3", halo: base + "logo_extra.png?v=3", tiles: base + "logo_extra.json?v=1", block: 21, depth: 18 }); });
    add(document.querySelector('img[alt="Shopping bag"]'), { cols: 11, drift: false });
    var last = now();
    function frame() {
      var t = now(), dt = Math.min(.05, t - last); last = t;
      stepDrift(dt);
      for (var k = 0; k < pieces.length; k++) pieces[k].draw(t, false);
      drawDust(t, dt); cartTick(t);
      requestAnimationFrame(frame);
    }
    addEventListener("click", function () { setTimeout(function () { cartTick(now()); }, 60); setTimeout(function () { cartTick(now()); }, 400); });
    if (!RM) requestAnimationFrame(frame);
    else addEventListener("resize", function () { pieces.forEach(function (p) { p.draw(0, true); }); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
