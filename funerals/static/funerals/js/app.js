// Small progressive enhancements. Everything works without JavaScript except copy-to-clipboard.
(function () {
  "use strict";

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

  document.addEventListener("submit", function (event) {
    var form = event.target;
    var question = form.getAttribute && form.getAttribute("data-confirm");
    if (question && !window.confirm(question)) {
      event.preventDefault();
    }
  });
})();
