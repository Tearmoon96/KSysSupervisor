/* The Markdown viewer's page script - part of KSysSupervisor.
 *
 * The page is loaded once per note; the application then calls
 * kssUpdate(html) with each new rendering, so the preview follows the editor
 * without reloading or losing its place. Math (KaTeX) and diagrams (Mermaid)
 * are loaded the first time a note needs them, from the files beside this
 * one. Rendered diagrams are kept by their source, so re-rendering a note
 * while typing does not redraw - or jump over - the ones that did not change.
 *
 * Everything the page wants from the application (open a link, tick a task)
 * is sent as a console message starting "kss:" - the page has no other way
 * out, and nothing in a note can run script to forge one (see the content
 * security policy in mdpage.py).
 */
(function () {
  "use strict";

  var me = document.currentScript;
  var NONCE = me.nonce || me.getAttribute("nonce");
  var ASSETS = me.dataset.assets;
  var dark = me.dataset.dark === "1";

  var loading = {};
  var diagrams = new Map();
  var diagramCount = 0;
  var generation = 0;

  function send(message) {
    console.info("kss:" + JSON.stringify(message));
  }

  function load(path) {
    if (!loading[path]) {
      loading[path] = new Promise(function (resolve, reject) {
        var el;
        if (/\.css$/.test(path)) {
          el = document.createElement("link");
          el.rel = "stylesheet";
          el.href = ASSETS + "/" + path;
        } else {
          el = document.createElement("script");
          el.nonce = NONCE;
          el.src = ASSETS + "/" + path;
        }
        el.onload = function () { resolve(); };
        el.onerror = function () { reject(new Error("Could not load " + path)); };
        document.head.appendChild(el);
      });
    }
    return loading[path];
  }

  // ---- math ----------------------------------------------------------------

  function renderMath(root) {
    var nodes = root.querySelectorAll(".math:not([data-done])");
    if (!nodes.length) return Promise.resolve();
    return Promise.all([load("katex/katex.min.css"), load("katex/katex.min.js")])
      .then(function () {
        nodes.forEach(function (el) {
          var tex = el.textContent;
          var display = el.classList.contains("math-display");
          try {
            window.katex.render(tex, el, {
              displayMode: display, throwOnError: false, output: "html",
              trust: false, strict: "ignore"
            });
          } catch (err) {
            el.textContent = tex;
            el.classList.add("math-error");
          }
          el.dataset.done = "1";
        });
      })
      .catch(function () {});
  }

  // ---- diagrams --------------------------------------------------------------

  var mermaidReady = null;

  function ensureMermaid() {
    if (!mermaidReady) {
      mermaidReady = load("mermaid/mermaid.min.js").then(function () {
        window.mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: dark ? "dark" : "default",
          suppressErrorRendering: true,
          fontFamily: getComputedStyle(document.body).fontFamily
        });
      });
    }
    return mermaidReady;
  }

  function place(pre, result) {
    var block = pre.parentNode;
    if (!block) return;
    if (result.svg) {
      block.innerHTML = result.svg;
    } else {
      var box = document.createElement("div");
      box.className = "mermaid-error";
      box.textContent = "Diagram error: " + result.error;
      block.appendChild(box);
      pre.dataset.done = "1";
    }
  }

  function renderDiagrams(root) {
    var blocks = Array.prototype.slice.call(
      root.querySelectorAll("pre.mermaid:not([data-done])"));
    var todo = [];
    blocks.forEach(function (pre) {
      var cached = diagrams.get(pre.textContent);
      if (cached) place(pre, cached);
      else todo.push(pre);
    });
    if (!todo.length) return Promise.resolve();
    var mine = generation;
    return ensureMermaid().then(function () {
      var chain = Promise.resolve();
      todo.forEach(function (pre) {
        chain = chain.then(function () {
          if (mine !== generation || !pre.isConnected) return;
          var source = pre.textContent;
          var id = "kss-diagram-" + (++diagramCount);
          return window.mermaid.render(id, source).then(function (out) {
            return { svg: out.svg };
          }, function (err) {
            var stray = document.getElementById("d" + id);
            if (stray) stray.remove();
            return { error: String((err && err.message) || err).split("\n")[0] };
          }).then(function (result) {
            if (diagrams.size > 200) diagrams.clear();
            diagrams.set(source, result);
            if (mine === generation && pre.isConnected) place(pre, result);
          });
        });
      });
      return chain;
    }).catch(function (err) {
      todo.forEach(function (pre) { place(pre, { error: String(err.message || err) }); });
    });
  }

  // ---- the rest --------------------------------------------------------------

  function addCopyButtons(root) {
    root.querySelectorAll(".code-block").forEach(function (block) {
      var button = document.createElement("button");
      button.className = "code-copy";
      button.title = "Copy";
      button.addEventListener("click", function (event) {
        event.preventDefault();
        var text = block.querySelector("pre").innerText;
        send({ type: "copy", text: text });
        button.classList.add("copied");
        setTimeout(function () { button.classList.remove("copied"); }, 1200);
      });
      block.appendChild(button);
    });
  }

  window.kssUpdate = function (html) {
    generation += 1;
    var main = document.getElementById("content");
    main.innerHTML = html;
    addCopyButtons(main);
    var mine = generation;
    Promise.all([renderMath(main), renderDiagrams(main)]).then(function () {
      if (mine === generation) {
        document.body.dataset.rendered = String(mine);
        send({ type: "rendered", generation: mine });
      }
    });
    return mine;
  };

  window.kssScrollToLine = function (line) {
    var best = null, bestLine = -1;
    var next = null, nextLine = Infinity;
    document.querySelectorAll("#content [data-line]").forEach(function (el) {
      var at = +el.dataset.line;
      if (at <= line && at >= bestLine) { best = el; bestLine = at; }
      if (at > line && at < nextLine) { next = el; nextLine = at; }
    });
    if (!best) { window.scrollTo(0, 0); return; }
    var top = best.getBoundingClientRect().top + window.scrollY;
    if (next && nextLine > bestLine) {
      var nextTop = next.getBoundingClientRect().top + window.scrollY;
      top += (nextTop - top) * (line - bestLine) / (nextLine - bestLine);
    }
    window.scrollTo(0, Math.max(0, top - 16));
  };

  window.kssTopLine = function () {
    var found = 0;
    document.querySelectorAll("#content [data-line]").forEach(function (el) {
      if (el.getBoundingClientRect().top <= 24) found = Math.max(found, +el.dataset.line);
    });
    return found;
  };

  function anchorTarget(hash) {
    var id = decodeURIComponent(hash.slice(1));
    return document.getElementById(id) ||
      document.querySelector('[id="' + id.replace(/"/g, "") + '"]');
  }

  window.kssScrollToAnchor = function (name) {
    var target = anchorTarget("#" + name);
    if (target) target.scrollIntoView({ block: "start" });
  };

  function onClick(event) {
    var link = event.target.closest ? event.target.closest("a[href]") : null;
    if (!link) return;
    event.preventDefault();
    var raw = link.getAttribute("href");
    if (raw.charAt(0) === "#") {
      var target = anchorTarget(raw);
      if (target) target.scrollIntoView({ block: "start" });
      return;
    }
    send({ type: "link", href: link.href, raw: raw,
           newWindow: event.button === 1 || event.ctrlKey });
  }

  document.addEventListener("click", onClick);
  document.addEventListener("auxclick", function (event) {
    if (event.button === 1) onClick(event);
  });
  document.addEventListener("DOMContentLoaded", function () {
    send({ type: "ready" });
  });
})();
