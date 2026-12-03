/* The page is alive — flat, 2D, low-res.
   - Pixel art (the early-access message, the logo, the cart bag) is redrawn on a flat grid that breathes: rows and
     columns swell and shrink in uneven waves and every pixel grows and shrinks in its cell. A band of rows sometimes
     slips sideways; the odd pixel blinks out.
   - Loose pixels peel off the message and wander the page in fits and starts (bursts, pauses, sudden turns),
     hopping block to block, then find their way home. A faint dust of the same ink does the same everywhere.
   - A low-res "liquid glass" lens floats over it all: it magnifies and bends what's under it in chunky pixels, wobbles
     like a drop of liquid, stretches when it moves, and nudges nearby pixels out of its way. It follows the mouse or a
     finger; on a phone it also follows the phone's tilt (gyro).
   Reduced-motion: everything is drawn once, still, and there's no lens. */
(function () {
  var RM = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var DPR = Math.min(2, window.devicePixelRatio || 1);
  var INK = [34, 25, 47];
  var T0 = performance.now();
  function now() { return (performance.now() - T0) / 1000; }
  function rnd(a, b) { return a + Math.random() * (b - a); }
  function irand(a, b) { return Math.floor(rnd(a, b + 1)); }
  function heavy(a, b) { var u = Math.random(); return a + (b - a) * u * u * u; }   // mostly short, sometimes long
  function snap(v, q) { return Math.round(v / q) * q; }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  /* ---------- input: mouse / finger / phone tilt ---------- */
  var inp = { tx: innerWidth / 2, ty: innerHeight * .42, last: -99, gyro: null, g0: null, touchT: -99 };
  addEventListener("mousemove", function (e) { inp.tx = e.clientX; inp.ty = e.clientY; inp.last = now(); }, { passive: true });
  function touch(e) { var p = e.touches && e.touches[0]; if (!p) return; inp.tx = p.clientX; inp.ty = p.clientY; inp.last = inp.touchT = now(); }
  addEventListener("touchstart", touch, { passive: true }); addEventListener("touchmove", touch, { passive: true });
  addEventListener("deviceorientation", function (e) {
    if (e.gamma == null || e.beta == null) return;
    if (!inp.g0) inp.g0 = { b: e.beta, g: e.gamma };              // however the phone is held at first = centre
    inp.g0.b += (e.beta - inp.g0.b) * .002; inp.g0.g += (e.gamma - inp.g0.g) * .002;   // and slowly re-centres
    inp.gyro = { x: clamp((e.gamma - inp.g0.g) / 22, -1, 1), y: clamp((e.beta - inp.g0.b) / 22, -1, 1) };
  });
  var asked = false;                                                 // iOS asks permission for motion on the first tap
  function askMotion() {
    if (asked) return; asked = true;
    var D = window.DeviceOrientationEvent;
    if (D && typeof D.requestPermission === "function") D.requestPermission().catch(function () {});
  }
  addEventListener("touchend", askMotion, { passive: true }); addEventListener("click", askMotion);

  /* ---------- the lens ---------- */
  var glass = { x: innerWidth / 2, y: innerHeight * .42, vx: 0, vy: 0 };
  function glassTarget(t) {
    var W = innerWidth, H = innerHeight;
    if (t - inp.touchT < 2.5 || (t - inp.last < 4 && !inp.gyro)) return [inp.tx, inp.ty];
    if (inp.gyro) return [W / 2 + inp.gyro.x * W * .42, H * .45 + inp.gyro.y * H * .38];
    if (t - inp.last < 4) return [inp.tx, inp.ty];
    // nobody touching it: it drifts about on its own, unevenly
    return [W * (.5 + .32 * Math.sin(t * .23) + .08 * Math.sin(t * .71 + 1)), H * (.42 + .22 * Math.sin(t * .17 + 2) + .07 * Math.sin(t * .93))];
  }
  function stepGlass(t, dt) {
    var g = glassTarget(t), K = 55, D = 8.5;                         // a soft spring: lags, overshoots, wobbles
    glass.vx += ((g[0] - glass.x) * K - glass.vx * D) * dt; glass.vy += ((g[1] - glass.y) * K - glass.vy * D) * dt;
    glass.x += glass.vx * dt; glass.y += glass.vy * dt;
  }
  function lensR() { return clamp(Math.min(innerWidth, innerHeight) * .16, 58, 118); }
  function push(x, y, reach, str) {                                       // how far the lens shoves a point at (x, y)
    var R = lensR() * reach, dx = x - glass.x, dy = y - glass.y, d = Math.sqrt(dx * dx + dy * dy);
    if (d >= R || d < .001) return null;
    var k = (1 - d / R); k = k * k * lensR() * (str || .32);
    return [dx / d * k, dy / d * k];
  }

  /* ---------- pixel art on a flat, breathing grid ----------
     The art is cut into a grid of big pixels. The grid's columns and rows swell and shrink in uneven waves (the total
     stays the same, so the art never leaves its spot), and each pixel also grows and shrinks inside its own cell, so the
     whole thing breathes flat on the page, like looking at it through rippled glass blocks. Where the glass lens passes,
     the grid's cells open up under it. Breathing is irregular: a slow swell that never quite repeats, plus the odd gasp. */
  var gasp = 0, nextGasp = 3;
  function stepBreath(t, dt) { if (t > nextGasp) { gasp = rnd(.35, .85); nextGasp = t + heavy(2.5, 14); } gasp *= Math.exp(-dt * 2.6); }
  function breathAmt(t) {
    return clamp(.5 + .3 * Math.sin(t * .83 + 1.7 * Math.sin(t * .29)) + .17 * Math.sin(t * 2.07 + 3 * Math.sin(t * .51)) + gasp, 0, 1.6);
  }
  var breathers = [];
  function Breather(img, o) {
    var cv = document.createElement("canvas"), cs = getComputedStyle(img);
    cv.className = img.className + " ap-breathe"; cv.style.cssText = img.style.cssText;
    cv.setAttribute("role", "img"); cv.setAttribute("aria-label", img.alt || "");
    var r = img.naturalWidth / img.naturalHeight;
    if (!img.style.height || img.style.height === "auto") { cv.style.height = "auto"; cv.style.aspectRatio = String(r); }
    if (cs.display === "inline") cv.style.display = "inline-block";
    var cols = o.cols, rows = Math.max(1, Math.round(cols / r)), sw = img.naturalWidth / cols, sh = img.naturalHeight / rows;
    var probe = document.createElement("canvas"); probe.width = cols; probe.height = rows;
    var pc = probe.getContext("2d"); pc.drawImage(img, 0, 0, cols, rows);
    var data = pc.getImageData(0, 0, cols, rows).data, tiles = [], t = now();
    for (var j = 0; j < rows; j++) for (var i = 0; i < cols; i++) {
      var q = (j * cols + i) * 4;
      if (data[q + 3] > 3) tiles.push({ i: i, j: j, a: data[q + 3], r: data[q], g: data[q + 1], b: data[q + 2],
        f: rnd(.7, 2.4), ph: rnd(0, 6.283), off: 0, next: t + heavy(.5, 9) });
    }
    img.parentNode.insertBefore(cv, img); img.style.display = "none";   // swap in only once the tiles are known
    this.img = img; this.cv = cv; this.ctx = cv.getContext("2d"); this.o = o;
    this.cols = cols; this.rows = rows; this.sw = sw; this.sh = sh; this.tiles = tiles;
    this.ex = new Float32Array(cols + 1); this.ey = new Float32Array(rows + 1);
    this.ph = rnd(0, 6.283); this.glitch = null; this.nextGlitch = t + rnd(1.5, 5);
    this.size();
  }
  Breather.prototype.size = function () {
    var w = this.cv.clientWidth, h = this.cv.clientHeight;
    if (!w || !h) return false;
    if (this.w !== w || this.h !== h) { this.w = w; this.h = h; this.cv.width = Math.round(w * DPR); this.cv.height = Math.round(h * DPR); }
    return true;
  };
  // where the grid lines sit (0..1 across the art): uneven waves, plus cells opening up under the glass
  function gridEdges(out, n, t, ph, wave, b, gAt, gW, gStr) {
    var sum = 0, k;
    for (k = 0; k < n; k++) {
      var w = 1 + wave * b * (.55 * Math.sin(k * .41 + t * 1.13 + ph) + .3 * Math.sin(k * .17 - t * .67 + ph * 2.3) + .15 * Math.sin(k * 1.31 + t * 2.9));
      if (gStr > 0) { var d = (k + .5 - gAt) / gW; w += gStr * Math.exp(-d * d); }
      out[k + 1] = sum += Math.max(.12, w);
    }
    out[0] = 0; for (k = 1; k <= n; k++) out[k] /= sum;
  }
  Breather.prototype.draw = function (t, dt, still) {
    if (!this.size()) return;
    var c = this.ctx, o = this.o, W = this.cv.width, H = this.cv.height, b = still ? 0 : breathAmt(t);
    var rect = this.cv.getBoundingClientRect(), R = lensR();
    // how close the glass is to this piece of art (0 = far, 1 = over it)
    var gx = 0, gy = 0, gs = 0;
    if (!still) {
      var ox = Math.max(rect.left - glass.x, 0, glass.x - rect.right), oy = Math.max(rect.top - glass.y, 0, glass.y - rect.bottom);
      gs = clamp(1 - Math.sqrt(ox * ox + oy * oy) / R, 0, 1) * 2.2;
      gx = (glass.x - rect.left) / rect.width * this.cols; gy = (glass.y - rect.top) / rect.height * this.rows;
    }
    gridEdges(this.ex, this.cols, t, this.ph, o.wave, b, gx, Math.max(1, R / (rect.width / this.cols) * .6), gs);
    gridEdges(this.ey, this.rows, t * .9, this.ph + 2, o.wave, b, gy, Math.max(1, R / (rect.height / this.rows) * .6), gs);
    if (!still && t > this.nextGlitch) {                       // a band of rows slips sideways for a moment
      var j0 = Math.floor(Math.random() * this.rows);
      this.glitch = { j0: j0, j1: j0 + 1 + Math.floor(Math.random() * Math.max(1, this.rows / 6)), dx: (Math.random() < .5 ? -1 : 1) * irand(1, 3) / this.cols, until: t + rnd(.06, .3) };
      this.nextGlitch = t + heavy(.8, 8);
    }
    var g = this.glitch && t < this.glitch.until ? this.glitch : null, ex = this.ex, ey = this.ey;
    c.clearRect(0, 0, W, H); c.imageSmoothingEnabled = false;
    for (var k = 0; k < this.tiles.length; k++) {
      var p = this.tiles[k], s = 1;
      if (!still) {
        if (t > p.next) { p.off = Math.random() < .25 ? t + rnd(.05, .35) : 0; p.next = t + heavy(.5, 12); }   // the odd blink out
        if (p.off && t < p.off) continue;
        // each pixel grows and shrinks in its cell, on its own uneven beat
        s = 1 + o.pulse * (.6 * Math.sin(t * p.f + p.ph) + .4 * Math.sin(t * p.f * .37 + p.ph * 1.7)) * (.35 + .65 * Math.min(1, b));
      }
      var x0 = ex[p.i], x1 = ex[p.i + 1], y0 = ey[p.j], y1 = ey[p.j + 1];
      if (g && p.j >= g.j0 && p.j < g.j1) { x0 += g.dx; x1 += g.dx; }
      var cw = (x1 - x0) * W, ch = (y1 - y0) * H, dw = cw * s, dh = ch * s;
      c.drawImage(this.img, p.i * this.sw, p.j * this.sh, this.sw, this.sh,
        Math.round(x0 * W + (cw - dw) / 2), Math.round(y0 * H + (ch - dh) / 2), Math.max(1, Math.round(dw + .6)), Math.max(1, Math.round(dh + .6)));
    }
  };

  /* ---------- the fixed layer over the page: loose pixels, dust, the lens ---------- */
  var layer, lc, wanderers = [], dust = [], home = null;
  var scene, sc, lensCv, lensCtx, bgImg = null, bgEl = null;
  function makeLayer() {
    layer = document.createElement("canvas"); layer.className = "ap-layer"; layer.setAttribute("aria-hidden", "true");
    document.body.appendChild(layer); lc = layer.getContext("2d");
    scene = document.createElement("canvas"); sc = scene.getContext("2d", { willReadFrequently: true });
    lensCv = document.createElement("canvas"); lensCtx = lensCv.getContext("2d");
    function fit() { layer.width = Math.round(innerWidth * DPR); layer.height = Math.round(innerHeight * DPR); bgEl = null; }
    fit(); addEventListener("resize", fit);
  }
  function walker(o) {                                             // fits and starts: bursts, pauses, sudden turns
    o.dir = rnd(0, 6.283); o.spd = 0; o.turn = 0; return o;
  }
  function stepWalker(w, t, dt, maxSpd) {
    if (t > w.turn) {
      w.dir += Math.random() < .15 ? Math.PI + rnd(-.6, .6) : rnd(-2, 2);
      w.spd = Math.random() < .25 ? 0 : heavy(8, maxSpd);
      w.turn = t + heavy(.08, 2.8);
    }
    return [Math.cos(w.dir) * w.spd * dt, Math.sin(w.dir) * w.spd * dt];
  }
  function seedWanderers(br) {
    home = br;
    var pool = br.tiles.slice().sort(function () { return Math.random() - .5; }), n = Math.min(innerWidth < 700 ? 70 : 140, pool.length);
    for (var k = 0; k < n; k++) {
      var p = pool[k];
      wanderers.push(walker({ p: p, ox: 0, oy: 0, f: rnd(.8, 2.6), ph: rnd(0, 6.283), t0: now() + rnd(0, 12), out: rnd(4, 11), back: rnd(2.5, 5), sz: Math.random() < .7 ? 1 : 2,
        col: "rgba(" + p.r + "," + p.g + "," + p.b + "," }));
    }
    var nd = innerWidth < 700 ? 26 : 55;
    for (var d = 0; d < nd; d++) dust.push(walker({ x: rnd(0, innerWidth), y: rnd(0, innerHeight), s: snap(rnd(4, 16), 2), f: rnd(.5, 2), ph: rnd(0, 6.283), a: rnd(.05, .3), fl: 0 }));
  }
  function drawPixels(t, dt) {
    var W = innerWidth, H = innerHeight;
    for (var k = 0; k < dust.length; k++) {
      var d = dust[k], m = stepWalker(d, t, dt, 70);
      d.x += m[0]; d.y += m[1];
      var sh = push(d.x, d.y, 1.6); if (sh) { d.x += sh[0] * dt * 8; d.y += sh[1] * dt * 8; }
      if (d.x < -20) d.x = W + 10; if (d.x > W + 20) d.x = -10; if (d.y < -20) d.y = H + 10; if (d.y > H + 20) d.y = -10;
      if (t > d.fl) { d.al = d.a * (Math.random() < .2 ? .25 : rnd(.6, 1)); d.fl = t + heavy(.05, 2); }   // flickers unevenly
      lc.fillStyle = "rgba(" + INK[0] + "," + INK[1] + "," + INK[2] + "," + d.al.toFixed(3) + ")";
      var ds = Math.max(2, snap(d.s * (.55 + .7 * Math.abs(Math.sin(t * d.f + d.ph))), 2));   // grows and shrinks
      lc.fillRect(snap(d.x, 2) - ds / 2, snap(d.y, 2) - ds / 2, ds, ds);
    }
    if (!home || !home.w) return;
    var r = home.cv.getBoundingClientRect(), tw = r.width / home.cols, th = r.height / home.rows, q = Math.max(2, Math.round(tw));
    for (var i = 0; i < wanderers.length; i++) {
      var w = wanderers[i], hx = r.left + (w.p.i + .5) * tw, hy = r.top + (w.p.j + .5) * th, k2 = t - w.t0, al, x, y;
      if (k2 < 0) continue;
      if (k2 < w.out) {                                       // wandering off, in fits and starts
        var m2 = stepWalker(w, t, dt, 150); w.ox += m2[0]; w.oy += m2[1];
        var s2 = push(hx + w.ox, hy + w.oy, 1.5); if (s2) { w.ox += s2[0] * dt * 10; w.oy += s2[1] * dt * 10; }
        w.bx = w.ox; w.by = w.oy;
        x = hx + w.ox; y = hy + w.oy; al = Math.min(1, k2 / .3);
      } else if (k2 < w.out + w.back) {                       // pulled home, unevenly
        var e = (k2 - w.out) / w.back; e = Math.min(1, e * e * (3 - 2 * e) + (Math.random() < .1 ? .05 : 0));
        x = hx + w.bx * (1 - e); y = hy + w.by * (1 - e);
        al = 1 - Math.max(0, (e - .85) / .15);
      } else { w.t0 = t + heavy(.5, 9); w.ox = w.oy = 0; w.out = rnd(4, 11); continue; }
      var sz = Math.max(2, Math.round(q * w.sz * (.5 + .9 * Math.abs(Math.sin(t * w.f + w.ph)))));   // grows and shrinks
      lc.fillStyle = w.col + (w.p.a / 255 * al).toFixed(3) + ")";
      lc.fillRect(snap(x, q) - sz / 2, snap(y, q) - sz / 2, sz, sz);
    }
  }

  /* the lens: samples a low-res copy of the page under it and redraws it bent, in chunky cells */
  function bgSource() {
    if (bgEl && bgEl.offsetParent !== null && bgImg) return bgImg;
    bgEl = null;
    var els = document.querySelectorAll(".bg-image");
    for (var k = 0; k < els.length; k++) if (getComputedStyle(els[k]).display !== "none") { bgEl = els[k]; break; }
    if (!bgEl) return null;
    var m = /url\(["']?([^"')]+)["']?\)/.exec(getComputedStyle(bgEl).backgroundImage || "");
    if (!m) return null;
    if (!bgImg || bgImg.dataset.src !== m[1]) { bgImg = new Image(); bgImg.dataset.src = m[1]; bgImg.src = m[1]; }
    return bgImg;
  }
  function drawGlass(t) {
    var W = innerWidth, H = innerHeight, G = W < 700 ? 5 : 6, R = lensR();
    var SW = Math.ceil(W / G), SH = Math.ceil(H / G);
    if (scene.width !== SW || scene.height !== SH) { scene.width = SW; scene.height = SH; }
    // 1. a low-res picture of the page: background + the pixel art + the loose pixels
    sc.imageSmoothingEnabled = true;
    sc.fillStyle = "#eef0ec"; sc.fillRect(0, 0, SW, SH);
    var bg = bgSource();
    if (bg && bg.complete && bg.naturalWidth) {
      var br = bgEl.getBoundingClientRect(), s = Math.max(br.width / bg.naturalWidth, br.height / bg.naturalHeight);
      var dw = bg.naturalWidth * s, dh = bg.naturalHeight * s;
      sc.drawImage(bg, (br.left + (br.width - dw) / 2) / G, (br.top + (br.height - dh) / 2) / G, dw / G, dh / G);
    }
    for (var k = 0; k < breathers.length; k++) {
      var r = breathers[k].cv.getBoundingClientRect();
      if (r.width) sc.drawImage(breathers[k].cv, r.left / G, r.top / G, r.width / G, r.height / G);
    }
    sc.drawImage(layer, 0, 0, SW, SH);
    // 2. the lens cells
    var sp = Math.sqrt(glass.vx * glass.vx + glass.vy * glass.vy), st = Math.min(.42, sp / 1400);
    var ux = sp > 1 ? glass.vx / sp : 1, uy = sp > 1 ? glass.vy / sp : 0, reach = R * (1 + st) * 1.12;
    var bx0 = Math.floor((glass.x - reach) / G), by0 = Math.floor((glass.y - reach) / G);
    var bw = Math.ceil(reach * 2 / G) + 2, bh = bw;
    var sx0 = clamp(bx0 - 2, 0, SW - 1), sy0 = clamp(by0 - 2, 0, SH - 1), sx1 = clamp(bx0 + bw + 2, 1, SW), sy1 = clamp(by0 + bh + 2, 1, SH);
    if (sx1 <= sx0 || sy1 <= sy0) return;
    var src = sc.getImageData(sx0, sy0, sx1 - sx0, sy1 - sy0), sd = src.data, sW = sx1 - sx0, sH = sy1 - sy0;
    if (lensCv.width !== bw || lensCv.height !== bh) { lensCv.width = bw; lensCv.height = bh; }
    var out = lensCtx.createImageData(bw, bh), od = out.data;
    var lx = -.55, ly = -.83;                                   // light from the top left, or from the tilt
    if (inp.gyro) { lx = clamp(-.55 - inp.gyro.x * .6, -1, 1); ly = clamp(-.83 - inp.gyro.y * .5, -1, 1); var ll = Math.sqrt(lx * lx + ly * ly); lx /= ll; ly /= ll; }
    var gx = glass.x, gy = glass.y, hx = gx + lx * R * .5, hy = gy + ly * R * .5;
    for (var cy = 0; cy < bh; cy++) for (var cx = 0; cx < bw; cx++) {
      var x = (bx0 + cx + .5) * G, y = (by0 + cy + .5) * G, dx = x - gx, dy = y - gy;
      var a = dx * ux + dy * uy, pp = -dx * uy + dy * ux;       // stretch along the direction it's moving
      a /= (1 + st); pp /= (1 - st * .45);
      var ang = Math.atan2(pp, a);
      var Rt = R * (1 + .05 * Math.sin(3 * ang + t * 2.3) + .035 * Math.sin(5 * ang - t * 1.7) + .02 * Math.sin(2 * ang + t * 3.1));
      var s = Math.sqrt(a * a + pp * pp) / Rt;
      if (s >= 1) continue;
      var f = .6 + .4 * s * s * s * s;                          // magnified in the middle...
      if (s > .72) f -= (s - .72) / .28 * .3;                   // ...and bent hard just inside the rim
      var qx = Math.floor((gx + dx * f) / G) - sx0, qy = Math.floor((gy + dy * f) / G) - sy0;
      qx = clamp(qx, 0, sW - 1); qy = clamp(qy, 0, sH - 1);
      var si = (qy * sW + qx) * 4, oi = (cy * bw + cx) * 4;
      var R0 = sd[si] * .95 + 8, G0 = sd[si + 1] * .95 + 8, B0 = sd[si + 2] * .95 + 10;   // barely frosted: you see through it
      if (s > .74) {                                            // flat rim: a thin ink line all round, bright toward the light, darker away
        var dd = Math.sqrt(dx * dx + dy * dy) || 1, lit = dx / dd * lx + dy / dd * ly, e = (s - .74) / .26;
        var ink = s > .9 ? .3 + Math.max(0, -lit) * .35 : 0;
        if (lit > .2 && s > .8 && s < .93) ink = 0;
        if (ink) { R0 += (INK[0] - R0) * ink; G0 += (INK[1] - G0) * ink; B0 += (INK[2] - B0) * ink; }
        else if (lit > .2) { var m = Math.min(1, lit) * .8 * e; R0 += (255 - R0) * m; G0 += (255 - G0) * m; B0 += (255 - B0) * m; }
      }
      var hdx = x - hx, hdy = y - hy;                           // a flat glint
      if (hdx * hdx + hdy * hdy < R * R * .012) { R0 += (255 - R0) * .8; G0 += (255 - G0) * .8; B0 += (255 - B0) * .8; }
      od[oi] = R0; od[oi + 1] = G0; od[oi + 2] = B0; od[oi + 3] = 255;
    }
    lensCtx.putImageData(out, 0, 0);
    lc.imageSmoothingEnabled = false;
    lc.drawImage(lensCv, bx0 * G, by0 * G, bw * G, bh * G);
  }

  /* ---------- start ---------- */
  function loaded(img) { return new Promise(function (res) { if (img.complete && img.naturalWidth) res(img); else { img.addEventListener("load", function () { res(img); }); img.addEventListener("error", function () { res(null); }); } }); }
  function start() {
    // Each image joins as soon as it has loaded; nothing waits on the others (the hidden menu's lazy logo never loads).
    function add(img, o, then) {
      if (!img || img.offsetParent === null) return;
      img.loading = "eager";
      loaded(img).then(function (i) {
        if (!i) return;
        try { var b = new Breather(i, o); breathers.push(b); b.draw(now(), 0, RM); if (then) then(b); }
        catch (e) { i.style.display = ""; if (window.console) console.warn("ap:", e); }   // never leave a blank hole
      });
    }
    makeLayer();
    add(document.querySelector('img[alt="Early access only"]'), { cols: 69, wave: .7, pulse: .32 }, function (b) { if (!RM) seedWanderers(b); });
    document.querySelectorAll("img.logo").forEach(function (l) { add(l, { cols: 26, wave: .55, pulse: .28 }); });
    add(document.querySelector('img[alt="Shopping bag"]'), { cols: 11, wave: .45, pulse: .22 });
    var last = now();
    function frame() {
      var t = now(), dt = Math.min(.05, t - last); last = t;
      stepGlass(t, dt); stepBreath(t, dt);
      for (var k = 0; k < breathers.length; k++) breathers[k].draw(t, dt, false);
      lc.setTransform(DPR, 0, 0, DPR, 0, 0); lc.clearRect(0, 0, innerWidth, innerHeight);
      drawPixels(t, dt);
      try { drawGlass(t); } catch (e) { }
      requestAnimationFrame(frame);
    }
    if (!RM) requestAnimationFrame(frame);
    else addEventListener("resize", function () { breathers.forEach(function (b) { b.draw(0, 0, true); }); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
