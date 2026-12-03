/* The hidden poem, as on the original site: a nearly invisible 40px square in the middle of the cart drawer.
   Clicking it starts the track (streamed from the shop, like the original) and swaps the page for the hidden poem.
   On the original it only appears once something is in the cart; this copy has no real cart, so it's always there. */
(function () {
  var poemURL = "pages/hidden-poem/";
  var trackURL = "https://cdn.shopify.com/s/files/1/0606/7938/9373/files/Danny_Elfman_Dream_2_Revised.mp3?v=1796294598";

  function open(e) {
    e.preventDefault();
    var music = new Audio(trackURL);
    music.loop = true;
    music.play().catch(function () {});
    fetch(poemURL).then(function (r) {
      if (!r.ok) throw new Error("Page unavailable");
      return r.text();
    }).then(function (html) {
      var page = new DOMParser().parseFromString(html, "text/html");
      var m = page.querySelector("#poem-music"); if (m) m.remove();
      history.pushState({}, "", poemURL);            // first, so the poem page's own links and images resolve from its address
      document.body.replaceChildren.apply(document.body, Array.prototype.slice.call(page.body.childNodes));
      document.body.appendChild(music);
      document.title = page.title;
      // keep the poem readable: dark text on a transparent image, so never let a dark theme show through
      var light = document.createElement("style");
      light.textContent = ":root{color-scheme:only light}html,body{background:#fff !important}" +
        ".content-container,.rich-text-block,.rich-text-block img{background:#fff !important}";
      document.head.appendChild(light);
      var cs = document.createElement("meta"); cs.name = "color-scheme"; cs.content = "only light";
      document.head.appendChild(cs);
      window.scrollTo(0, 0);
      window.addEventListener("popstate", function () { window.location.reload(); }, { once: true });
    }).catch(function () { music.pause(); window.location.href = poemURL; });
  }

  function place() {
    document.querySelectorAll(".w-commerce-commercecartcontainer").forEach(function (drawer) {
      if (drawer.querySelector(".ap-secret-poem")) return;
      var b = document.createElement("a");
      b.href = poemURL; b.className = "ap-secret-poem"; b.setAttribute("aria-label", "Hidden poem");
      b.style.cssText = "position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);width:40px;height:40px;" +
        "background:black;border:none;opacity:0.02;z-index:20;cursor:default;";
      if (getComputedStyle(drawer).position === "static") drawer.style.position = "relative";
      b.addEventListener("click", open);
      drawer.appendChild(b);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", place); else place();
  setInterval(place, 1500);
})();
