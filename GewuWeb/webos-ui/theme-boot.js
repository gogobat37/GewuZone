(function () {
  try {
    var t = localStorage.getItem("gewu:theme");
    if (t === "dark") document.documentElement.classList.add("dark");
  } catch (_) {}
})();
