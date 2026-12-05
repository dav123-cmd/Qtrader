(function () {
  const body = document.body;
  const menuBtn = document.getElementById("menuBtn");
  const backdrop = document.getElementById("backdrop");

  menuBtn.addEventListener("click", () => body.classList.toggle("menu-open"));
  backdrop.addEventListener("click", () => body.classList.remove("menu-open"));

  const clock = document.getElementById("utcClock");
  function tick() {
    clock.textContent = new Date().toISOString().substring(11, 19) + " UTC";
  }
  tick();
  setInterval(tick, 1000);
})();