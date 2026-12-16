export default function ({parentElement, data, setTriggerValue}) {
  const root = parentElement.querySelector(".board");
  const scroll = root.querySelector(".scroll")?.scrollLeft || 0;
  root.replaceChildren();
  function add(parent, tag, cls, text = "") {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    parent.appendChild(el);
    return el;
  }
  const legend = add(root, "div", "legend");
  for (const [name, color] of Object.entries(data.colors)) {
    const key = add(legend, "span", "", name);
    key.style.setProperty("--ink", color);
  }
  const viewport = add(root, "div", "scroll");
  const grid = add(viewport, "div", "grid");
  const first = Math.floor(Math.min(360, ...data.trips.map(t => t.start)) / 60);
  const last = Math.ceil(Math.max(1260, ...data.trips.map(t => t.end)) / 60);
  const hours = last - first;
  grid.style.minWidth = (174 + hours * 50) + "px";
  grid.style.setProperty("--step", (100 / hours) + "%");
  const line = add(grid, "div", "row axis");
  add(line, "strong", "name", "NEW YORK  /  ET");
  const ticks = add(line, "div", "ticks");
  for (let i = first; i < last; ++i) {
    add(ticks, "span", "", String(i).padStart(2, "0") + ":00");
  }
  for (const [id, model] of data.lanes) {
    const row = add(grid, "div", "row");
    const name = add(row, "div", "name", model);
    add(name, "small", "", id || "Dispatch queue");
    const lane = add(row, "div", "lane");
    const ends = [];
    for (const trip of data.trips.filter(t => t.car === id)) {
      const x = (trip.start / 60 - first) / hours;
      const span = (trip.end - trip.start) / 60 / hours;
      // Pack labels separately when two adjacent short bookings share a vehicle.
      const width = Math.max(span, 158 / (hours * 50));
      const left = Math.min(1 - width, x);
      let index = ends.findIndex(end => end <= left);
      if (index < 0) index = ends.length;
      ends[index] = left + width;
      const btn = add(lane, "button", "trip");
      btn.style.left = (100 * left) + "%";
      btn.style.width = "calc(" + (100 * width) + "% - 3px)";
      btn.style.top = (4 + index * 65) + "px";
      btn.style.setProperty("--ink", data.colors[trip.mark]);
      btn.title = trip.title;
      add(btn, "strong", "", trip.name);
      add(btn, "span", "", trip.route);
      add(btn, "span", "", trip.status);
      const bar = add(btn, "i", "");
      bar.style.left = (100 * (x - left) / width) + "%";
      bar.style.width = (100 * span / width) + "%";
      btn.onclick = () => setTriggerValue("service", trip.id);
    }
    lane.style.height = (Math.max(1, ends.length) * 65 + 4) + "px";
  }
  viewport.scrollLeft = scroll;
}