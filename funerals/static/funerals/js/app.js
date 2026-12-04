// Progressive enhancements: copy buttons, reveal toggles, confirmations, veladoras igniting and
// the landing page example. Everything readable works without JavaScript.
(function () {
  "use strict";

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---------------------------------------------------------------- small helpers
  function copy(button) {
    var text = button.getAttribute("data-copy");
    var original = button.textContent;
    var done = function () {
      button.textContent = "Copiado";
      button.classList.add("is-done");
      window.setTimeout(function () {
        button.textContent = original;
        button.classList.remove("is-done");
      }, 1800);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function () {});
      return;
    }
    var field = document.createElement("textarea");
    field.value = text;
    field.setAttribute("readonly", "");
    field.className = "visually-hidden";
    document.body.appendChild(field);
    field.select();
    try { document.execCommand("copy"); done(); } catch (e) { /* ignore */ }
    document.body.removeChild(field);
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest("[data-copy]");
    if (target) {
      event.preventDefault();
      copy(target);
      return;
    }
    // «Pagar con tarjeta» is a link, not a form: the CSP (form-action 'self') would block a form
    // that redirects to pey's checkout. The link carries the amount typed in the field.
    var withAmount = event.target.closest("[data-with-amount]");
    if (withAmount) {
      var amountField = document.querySelector(withAmount.getAttribute("data-with-amount"));
      var base = withAmount.getAttribute("href").split("?")[0];
      var typed = amountField ? amountField.value.trim() : "";
      withAmount.setAttribute("href", typed ? base + "?monto=" + encodeURIComponent(typed) : base);
      return;
    }
    var reveal = event.target.closest("[data-reveal]");
    if (reveal) {
      var panel = document.getElementById(reveal.getAttribute("data-reveal"));
      if (panel) {
        panel.hidden = !panel.hidden;
        reveal.setAttribute("aria-expanded", String(!panel.hidden));
        var input = panel.querySelector("input");
        if (!panel.hidden && input) input.focus();
      }
    }
  });

  // ---------------------------------------------------------------- wake-room screen
  // A tablet left on the chapel's table must not dim or lock, and full screen hides the browser.
  if (document.body.classList.contains("sala-page")) {
    var keepAwake = function () {
      if (!("wakeLock" in navigator) || document.visibilityState !== "visible") return;
      navigator.wakeLock.request("screen").catch(function () {});
    };
    keepAwake();
    document.addEventListener("visibilitychange", keepAwake);
    var fullButton = document.querySelector("[data-fullscreen]");
    if (fullButton && document.documentElement.requestFullscreen) {
      fullButton.hidden = false;
      fullButton.addEventListener("click", function () {
        document.documentElement.requestFullscreen().catch(function () {});
      });
      document.addEventListener("fullscreenchange", function () {
        fullButton.hidden = Boolean(document.fullscreenElement);
      });
    }
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    var question = form.getAttribute && form.getAttribute("data-confirm");
    if (question && !window.confirm(question)) event.preventDefault();
  });

  // ---------------------------------------------------------------- veladoras
  // Lit candles ignite in sequence the first time they are seen on a page; later refreshes only
  // ignite the ones that just lit (a payment that arrived).
  function storageKey() { return "et-lit:" + location.pathname; }

  function readSeen() {
    try { return JSON.parse(sessionStorage.getItem(storageKey()) || "[]"); } catch (e) { return []; }
  }

  function writeSeen(list) {
    try { sessionStorage.setItem(storageKey(), JSON.stringify(list)); } catch (e) { /* private mode */ }
  }

  function igniteNew(root) {
    var candles = (root || document).querySelectorAll("[data-candle][data-state='lit']");
    if (!candles.length) return;
    var seen = readSeen();
    var now = [];
    var index = 0;
    candles.forEach(function (candle) {
      var key = candle.getAttribute("data-candle");
      now.push(key);
      if (reduceMotion || seen.indexOf(key) !== -1) return;
      candle.style.setProperty("--i", String(index++));
      candle.classList.add("is-igniting");
    });
    writeSeen(seen.concat(now.filter(function (k) { return seen.indexOf(k) === -1; })));
  }

  // ---------------------------------------------------------------- landing example
  function money(cents) {
    return new Intl.NumberFormat("es-MX", { style: "currency", currency: "MXN", maximumFractionDigits: 0 }).format(cents / 100);
  }

  function tween(el, from, to, duration) {
    var start = null;
    function step(ts) {
      if (start === null) start = ts;
      var t = Math.min(1, (ts - start) / duration);
      var eased = 1 - Math.pow(1 - t, 3);
      el.textContent = money(Math.round(from + (to - from) * eased));
      if (t < 1) window.requestAnimationFrame(step);
    }
    window.requestAnimationFrame(step);
  }

  function runStage(stage) {
    var total = Number(stage.getAttribute("data-total"));
    var deposit = Number(stage.getAttribute("data-deposit"));
    var items = Array.prototype.slice.call(stage.querySelectorAll("[data-stage-candle]"));
    var totalEl = stage.querySelector("[data-stage-total]");
    var fill = stage.querySelector("[data-stage-fill]");
    var status = stage.querySelector("[data-stage-status]");
    var toast = stage.querySelector("[data-stage-toast]");
    var timers = [];

    function later(fn, ms) { timers.push(window.setTimeout(fn, ms)); }

    function setCandle(item, state) {
      var candle = item.querySelector(".veladora");
      candle.classList.remove("veladora--lit", "veladora--unlit", "veladora--waiting", "is-igniting");
      candle.classList.add("veladora--" + state);
      if (state === "lit") {
        candle.style.setProperty("--i", "0");
        candle.classList.add("is-igniting");
      }
    }

    function setStatus(kind) {
      status.classList.remove("is-confirmed", "is-settled");
      if (kind !== "waiting") status.classList.add("is-" + kind);
      status.textContent = status.getAttribute("data-" + kind);
    }

    function reset() {
      fill.classList.remove("w-100");
      fill.style.width = "0%";
      totalEl.textContent = money(0);
      items.forEach(function (item) { setCandle(item, "unlit"); });
      setStatus("waiting");
    }

    function cycle() {
      timers.forEach(window.clearTimeout);
      timers = [];
      stage.classList.remove("is-resetting");
      reset();
      var sum = 0;
      var t = 900;
      items.forEach(function (item) {
        var amount = Number(item.getAttribute("data-amount"));
        later(function () { setCandle(item, "waiting"); }, t);
        later(function () {
          var before = sum;
          sum += amount;
          setCandle(item, "lit");
          tween(totalEl, before, sum, 700);
          fill.style.width = Math.round((sum * 100) / total) + "%";
          toast.textContent = item.getAttribute("data-name") + " pagó " + money(amount) + " con CoDi";
          toast.classList.add("is-visible");
          if (sum >= total) setStatus("settled");
          else if (sum >= deposit) setStatus("confirmed");
        }, t + 900);
        later(function () { toast.classList.remove("is-visible"); }, t + 2000);
        t += 1500;
      });
      later(function () { stage.classList.add("is-resetting"); }, t + 3200);
      later(cycle, t + 3800);
    }

    var running = false;
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting && !running) { running = true; cycle(); }
      });
    }, { threshold: 0.35 });
    observer.observe(stage);
  }

  function init() {
    igniteNew(document);
    if (!reduceMotion && "IntersectionObserver" in window) {
      document.querySelectorAll("[data-stage]").forEach(runStage);
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
  document.addEventListener("htmx:load", function (event) { igniteNew(event.target); });
})();
