// What a bar stands for, on hover and on keyboard focus. The same figures are in the table.
(() => {
  const root = document.querySelector(".spending");
  const tip = root.querySelector(".spending-tip");
  const [value, name, more] = tip.children;

  function show(mark, x, y) {
    value.textContent = mark.dataset.value;
    name.textContent = mark.dataset.name;
    more.textContent = mark.dataset.more;
    tip.hidden = false;
    const box = tip.getBoundingClientRect();
    tip.style.left = `${Math.max(8, Math.min(x + 12, innerWidth - box.width - 8))}px`;
    tip.style.top = `${Math.max(8, y - box.height - 12)}px`;
  }

  for (const mark of root.querySelectorAll("[data-value]")) {
    mark.addEventListener("pointermove", (event) => show(mark, event.clientX, event.clientY));
    mark.addEventListener("pointerleave", () => { tip.hidden = true; });
    mark.addEventListener("focus", () => {
      const box = mark.getBoundingClientRect();
      show(mark, box.left + box.width / 2, box.top);
    });
    mark.addEventListener("blur", () => { tip.hidden = true; });
  }
})();
