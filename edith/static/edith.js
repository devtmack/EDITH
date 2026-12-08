// Click or press Enter on a graph node to show it in the inspector.
(function () {
  var nodes = document.querySelectorAll("[data-obj]");
  function pick(id) {
    document.querySelectorAll(".obj").forEach(function (o) { o.hidden = o.id !== "obj-" + id; });
    nodes.forEach(function (n) { n.classList.toggle("sel", n.dataset.obj === id); });
    document.querySelectorAll(".edge").forEach(function (e) {
      e.classList.toggle("sel", e.dataset.a === id || e.dataset.b === id);
    });
    if (window.matchMedia("(max-width: 760px)").matches) {
      var o = document.getElementById("obj-" + id);
      if (o) o.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }
  nodes.forEach(function (n) {
    n.addEventListener("click", function () { pick(n.dataset.obj); });
    n.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(n.dataset.obj); }
    });
  });
  pick("n0");
})();
