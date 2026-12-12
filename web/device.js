// Trunk inlines this before engine discovery. Select once so that rotating
// during a download can't put the touch layout and the chosen engine at odds.
(() => {
  const override = new URLSearchParams(location.search).get("touch");
  const phone = matchMedia("(pointer: coarse)").matches ||
    (navigator.maxTouchPoints > 0 && Math.min(innerWidth, innerHeight) <= 1024);
  const touch = override === "1" || (override !== "0" && phone);
  document.documentElement.classList.toggle("touch", touch);
})();
