"use strict";

const byId = (id) => document.getElementById(id);
const inputs = ["name", "category", "status", "subject", "content"];
const editor = byId("content");
const dialog = byId("confirm");
let data;
let selected;
let baseline;
let formatting;
let previousContent;
const markNames = ["bold", "italic", "underline"];
let pending;
let pdfUrl;
let afterDiscard;
let sequence = 0;
let lastHeight;

function send(type, payload = {}) {
  window.parent.postMessage({ isStreamlitMessage: true, type, ...payload }, "*");
}

function measure() {
  const height = Math.ceil(document.body.getBoundingClientRect().height);
  if (height !== lastHeight) {
    lastHeight = height;
    send("streamlit:setFrameHeight", { height });
  }
}

function values() {
  return Object.fromEntries(inputs.map((key) => [key, byId(key).value]));
}

function dirty() {
  return inputs.some((key) => byId(key).value !== baseline[key])
    || JSON.stringify(styles()) !== JSON.stringify(baseline.formatting);
}

function options(id, items, current) {
  const select = byId(id);
  select.replaceChildren();
  for (const value of new Set([...items, current])) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value === "Other" ? "Custom" : value;
    select.append(option);
  }
  select.value = current;
}

function showMessage(text, error = false) {
  const message = byId("message");
  message.textContent = text;
  message.classList.toggle("error", error);
}

function selectView(view) {
  byId("workspace").dataset.view = view;
  byId("show-editor").setAttribute("aria-pressed", String(view === "editor"));
  byId("show-preview").setAttribute("aria-pressed", String(view === "preview"));
}

function openTemplate(row = null, copy = false) {
  closePdf();
  byId("pdf-status").textContent = "";
  selected = copy ? null : row;
  baseline = {
    name: selected?.name || "",
    category: selected?.category || "Guest Letter",
    status: selected?.status || "Active",
    subject: selected?.subject || "",
    content: selected?.content ?? data.default_body,
    formatting: normalizedStyles(selected?.formatting),
  };
  const draft = copy ? { ...baseline, ...row, name: row.name + " (copy)", status: "Draft" } : baseline;
  options("category", ["Guest Letter", "Other"], draft.category);
  options("status", ["Draft", "Active", "Inactive", "Archived"], draft.status);
  for (const key of ["name", "subject", "content"]) byId(key).value = draft[key] ?? "";
  formatting = normalizedStyles(draft.formatting);
  byId("font").value = formatting.font || "default";
  byId("color").value = formatting.color || "default";
  previousContent = editor.value;
  byId("heading").textContent = selected ? "Edit template" : "New template";
  byId("duplicate").disabled = !selected;
  selectView("editor");
  renderLibrary();
  update();
}

function navigate(action) {
  if (pending) return;
  if (!dirty()) {
    action();
    return;
  }
  afterDiscard = action;
  dialog.returnValue = "";
  dialog.showModal();
}

function renderLibrary() {
  const library = byId("library");
  const query = byId("search").value.trim().toLowerCase();
  const status = byId("filter").value;
  const typeFilter = byId("type-filter");
  const category = typeFilter.value;
  options("type-filter", ["", ...data.templates.map((row) => row.category)], "");
  typeFilter.options[0].textContent = "All types";
  typeFilter.value = [...typeFilter.options].some((option) => option.value === category) ? category : "";
  library.replaceChildren();
  for (const row of data.templates) {
    if (!row.name.toLowerCase().includes(query) || (status && row.status !== status) ||
        (typeFilter.value && row.category !== typeFilter.value)) continue;
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = row.name;
    button.dataset.id = row.id;
    if (selected?.id === row.id) button.setAttribute("aria-current", "true");
    const details = document.createElement("span");
    details.className = "detail";
    details.textContent = [row.category === "Other" ? "Custom" : row.category, row.status].join(" · ");
    button.append(details);
    button.addEventListener("click", () => {
      if (selected?.id !== row.id || selected.version !== row.version) navigate(() => openTemplate(row));
    });
    item.append(button);
    library.append(item);
  }
  if (!library.childElementCount) {
    const empty = document.createElement("li");
    empty.textContent = data.templates.length ? "No matching templates." : "No templates yet.";
    library.append(empty);
  }
}

function normalizedStyles(source = {}) {
  const result = {};
  if (source?.font && source.font !== "default") result.font = source.font;
  if (source?.color && source.color !== "default") result.color = source.color;
  for (const mark of markNames) if (source?.[mark]?.length) result[mark] = source[mark];
  return result;
}

function styles() {
  return normalizedStyles({ ...formatting, font: byId("font").value, color: byId("color").value });
}

function mergeRanges(ranges) {
  const merged = [];
  for (const [start, end] of ranges.sort((a, b) => a[0] - b[0])) {
    if (start >= end) continue;
    const previous = merged.at(-1);
    if (previous && start <= previous[1]) previous[1] = Math.max(previous[1], end);
    else merged.push([start, end]);
  }
  return merged;
}

function rememberContent() {
  const text = editor.value;
  if (text === previousContent) return;
  let start = 0;
  while (start < previousContent.length && start < text.length && previousContent[start] === text[start]) start++;
  let oldEnd = previousContent.length;
  let newEnd = text.length;
  while (oldEnd > start && newEnd > start && previousContent[oldEnd - 1] === text[newEnd - 1]) {
    oldEnd--;
    newEnd--;
  }
  const delta = newEnd - oldEnd;
  for (const mark of markNames) {
    formatting[mark] = mergeRanges((formatting[mark] || []).flatMap(([left, right]) => {
      if (right <= start) return [[left, right]];
      if (left >= oldEnd) return [[left + delta, right + delta]];
      if (left <= start && right >= oldEnd) return [[left, right + delta]];
      return [[left, Math.min(right, start)], [Math.max(left, oldEnd) + delta, right + delta]];
    }));
  }
  previousContent = text;
}

function selection() {
  let start = editor.selectionStart;
  let end = editor.selectionEnd;
  if (start < end) {
    for (const match of editor.value.matchAll(/\{\{\s*(\w+)\s*\}\}/g)) {
      const tokenEnd = match.index + match[0].length;
      if (start < tokenEnd && end > match.index) {
        start = Math.min(start, match.index);
        end = Math.max(end, tokenEnd);
      }
    }
  }
  return [start, end];
}

function updateMarks() {
  const [start, end] = selection();
  for (const button of document.querySelectorAll("[data-mark]")) {
    button.disabled = start === end;
    const active = start !== end && (formatting[button.dataset.mark] || [])
      .some(([left, right]) => left <= start && right >= end);
    button.setAttribute("aria-pressed", String(active));
  }
}

function preview(target, text, sample, marks = {}) {
  target.replaceChildren();
  const append = (value, offset, unresolved = false) => {
    const active = markNames.filter((mark) => (marks[mark] || [])
      .some(([start, end]) => start <= offset && offset < end));
    if (!active.length && !unresolved) {
      target.append(value);
      return;
    }
    const span = document.createElement(unresolved ? "mark" : "span");
    span.classList.add(...active);
    span.textContent = value;
    target.append(span);
  };
  const plain = (start, end) => {
    const boundaries = new Set([start, end]);
    for (const mark of markNames) {
      for (const point of (marks[mark] || []).flat()) {
        if (point > start && point < end) boundaries.add(point);
      }
    }
    const points = [...boundaries].sort((a, b) => a - b);
    for (let index = 0; index < points.length - 1; index++) {
      append(text.slice(points[index], points[index + 1]), points[index]);
    }
  };
  let index = 0;
  for (const match of text.matchAll(/\{\{\s*(\w+)\s*\}\}/g)) {
    plain(index, match.index);
    const found = Object.hasOwn(sample, match[1]);
    append(found ? sample[match[1]] : match[0], match.index, !found);
    index = match.index + match[0].length;
  }
  plain(index, text.length);
}

function fieldIssues(draft) {
  const supported = new Set(data.supported);
  const issues = [];
  for (const [label, text] of [["Title", draft.subject], ["Letter", draft.content]]) {
    const pattern = /\{\{\s*(\w+)\s*\}\}/g;
    const location = (offset) => label === "Title" ? label : "Line " + text.slice(0, offset).split("\n").length;
    for (const match of text.matchAll(pattern)) {
      if (!supported.has(match[1])) issues.push(location(match.index) + " — unsupported field: " + match[1]);
    }
    const remainder = text.replace(pattern, (match) => match.replace(/[^\n]/g, " "));
    const malformed = /\{\{|\}\}/.exec(remainder) || /\{\{\{|\}\}\}/.exec(text);
    if (malformed) issues.push(location(malformed.index) + " — incomplete field");
  }
  return issues;
}

function update() {
  const draft = values();
  const sample = { ...data.sample };
  if (byId("scenario").value === "missing") {
    delete sample.room_number;
    delete sample.room_type;
  }
  byId("proof-title").hidden = !draft.subject;
  preview(byId("proof-title"), draft.subject, sample);
  const proof = byId("proof-content");
  proof.dataset.font = byId("font").value;
  proof.dataset.color = byId("color").value;
  preview(proof, draft.content, sample, formatting);
  updateMarks();
  const issues = fieldIssues(draft);
  byId("issues").textContent = issues.join(" · ");
  byId("save").disabled = !!pending || !dirty() || !draft.name.trim() || !draft.content.trim() || !!issues.length;
  byId("discard").disabled = !!pending || !dirty();
  byId("preview-pdf").disabled = !!pending || !draft.content.trim();
  showMessage(pending?.action === "save" ? "Saving…" : dirty() ? "Unsaved changes" : "");
}

dialog.addEventListener("close", () => {
  if (dialog.returnValue === "discard") afterDiscard?.();
  afterDiscard = null;
});
byId("new").onclick = () => navigate(() => { openTemplate(); byId("name").focus(); });
byId("duplicate").onclick = () => navigate(() => { openTemplate(selected, true); byId("name").focus(); });
byId("discard").onclick = () => navigate(() => openTemplate(data.templates.find((row) => row.id === selected?.id)));
byId("show-editor").onclick = () => selectView("editor");
byId("show-preview").onclick = () => selectView("preview");
byId("type-filter").onchange = renderLibrary;
byId("search").oninput = renderLibrary;
byId("filter").onchange = renderLibrary;
byId("scenario").onchange = update;
for (const key of inputs) byId(key).addEventListener("input", () => { rememberContent(); update(); });
for (const id of ["font", "color"]) byId(id).onchange = update;
for (const event of ["select", "keyup", "pointerup", "focus"]) editor.addEventListener(event, updateMarks);
for (const button of document.querySelectorAll("[data-mark]")) {
  button.onclick = () => {
    const mark = button.dataset.mark;
    const [start, end] = selection();
    if (start === end) return;
    const ranges = formatting[mark] || [];
    formatting[mark] = mergeRanges(button.getAttribute("aria-pressed") === "true"
      ? ranges.flatMap(([left, right]) => [[left, Math.min(start, right)], [Math.max(end, left), right]])
      : [...ranges, [start, end]]);
    editor.focus();
    editor.setSelectionRange(start, end);
    update();
  };
}

function insertText(text) {
  if (!text || editor.value.length + text.length - (editor.selectionEnd - editor.selectionStart) > editor.maxLength) return;
  editor.setRangeText(text, editor.selectionStart, editor.selectionEnd, "end");
  editor.focus();
  rememberContent();
  update();
}

byId("insert").onclick = () => insertText("{{" + byId("field").value + "}}");
byId("insert-text").onclick = () => insertText(data.preloaded_texts.find(([key]) => key === byId("preloaded").value)?.[2]);

function closePdf() {
  if (pdfUrl) URL.revokeObjectURL(pdfUrl);
  pdfUrl = null;
  byId("pdf-pages").replaceChildren();
  byId("pdf-download").removeAttribute("href");
  byId("pdf-panel").hidden = true;
  byId("letter-proof").hidden = false;
}

function showPdf(encoded, pages) {
  const bytes = Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
  pdfUrl = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
  byId("pdf-download").href = pdfUrl;
  const viewer = byId("pdf-pages");
  for (const [index, png] of pages.entries()) {
    const image = document.createElement("img");
    image.alt = "PDF page " + (index + 1) + " of " + pages.length;
    image.src = "data:image/png;base64," + png;
    viewer.append(image);
  }
  byId("pdf-panel").hidden = false;
  byId("letter-proof").hidden = true;
}

byId("close-pdf").onclick = () => {
  closePdf();
  byId("pdf-status").textContent = "";
  byId("preview-pdf").focus();
};

function submit(action) {
  pending = { nonce: Date.now() + "-" + ++sequence, action };
  byId("controls").disabled = true;
  byId("new").disabled = true;
  byId("duplicate").disabled = true;
  byId("scenario").disabled = true;
  update();
  send("streamlit:setComponentValue", {
    dataType: "json",
    value: { ...pending, template_id: selected?.id ?? null, version: selected?.version ?? 0,
      scenario: byId("scenario").value, values: { ...values(), formatting: styles() } },
  });
}

byId("form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!byId("save").disabled) submit("save");
});
byId("preview-pdf").onclick = () => {
  if (pending) return;
  closePdf();
  byId("pdf-status").textContent = "Generating sample PDF…";
  submit("pdf");
};

window.addEventListener("message", (event) => {
  if (event.source !== window.parent || event.data?.type !== "streamlit:render") return;
  const initial = !data;
  data = event.data.args;
  if (initial) {
    const groups = {};
    for (const [key, label] of data.fields) {
      const group = key.startsWith("guest_") ? "Guest" : key === "hotel_name" ? "Hotel" : "Stay";
      if (!groups[group]) {
        groups[group] = document.createElement("optgroup");
        groups[group].label = group;
        byId("field").append(groups[group]);
      }
      groups[group].append(new Option(label, key));
    }
    for (const [key, label] of data.preloaded_texts) byId("preloaded").append(new Option(label, key));
    const property = byId("property");
    property.textContent = data.sample.hotel_name;
    if (data.logo) {
      const logo = byId("letter-logo");
      logo.alt = data.sample.hotel_name;
      logo.addEventListener("load", () => {
        logo.hidden = false;
        property.hidden = true;
      });
      logo.src = data.logo;
    }
    openTemplate(data.templates[0]);
    byId("workspace").hidden = false;
  }
  if (pending && data.result.nonce === pending.nonce) {
    const action = pending.action;
    pending = null;
    byId("controls").disabled = false;
    byId("new").disabled = false;
    byId("duplicate").disabled = !selected;
    byId("scenario").disabled = false;
    if (action === "pdf") {
      update();
      byId("pdf-status").textContent = data.result.error || "Sample PDF ready.";
      if (data.result.pdf) showPdf(data.result.pdf, data.result.pdf_pages || []);
    } else if (data.result.error) {
      renderLibrary();
      update();
      showMessage(data.result.error, true);
    } else {
      const saved = data.templates.find((row) => row.id === data.result.id);
      if (saved) {
        byId("search").value = "";
        byId("filter").value = "";
        byId("type-filter").value = "";
        openTemplate(saved);
        showMessage("Template saved.");
      } else {
        update();
        showMessage("Template saved. Reopen Template Studio to load the latest list.");
      }
    }
  }
  measure();
});

new ResizeObserver(measure).observe(document.body);
send("streamlit:componentReady", { apiVersion: 1 });
