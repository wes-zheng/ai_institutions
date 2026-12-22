import { button, dialog, el, icon } from "./ui.js";

function expandDiagram(image) {
  const view = el("div",undefined,"diagram-view scroll");
  view.tabIndex = 0;
  const copy = image.cloneNode();
  const ratio = image.naturalWidth / image.naturalHeight;
  copy.style.setProperty("--ratio",ratio);
  view.append(copy);
  const out = button("−",() => zoom(-0.25),"icon");
  const level = el("output");
  level.setAttribute("aria-label","Diagram zoom");
  const fit = button("Fit",() => zoom(0));
  const plus = button("+",() => zoom(0.25),"icon");
  out.setAttribute("aria-label","Zoom out");
  plus.setAttribute("aria-label","Zoom in");
  let scale = 1;
  function zoom(delta) {
    scale = delta ? scale + delta : 1;
    copy.style.setProperty("--zoom",scale);
    level.value = scale * 100 + "%";
    out.disabled = fit.disabled = scale === 1;
    plus.disabled = scale === 3;
    view.scrollLeft = (view.scrollWidth - view.clientWidth) / 2;
  }
  dialog(image.alt,view,[out,level,plus,fit]);
  zoom(view.clientHeight * ratio * 1.5 <= view.clientWidth ? 0.5 : 0);
}

function showDiagram(source, image) {
  const figure = el("figure",undefined,"diagram");
  const toolbar = el("div",undefined,"between");
  const modes = el("div",undefined,"switch");
  const diagram = button("Diagram",() => show(false));
  const code = button("Source",() => show(true));
  const expand = button("Expand",() => expandDiagram(image));
  expand.prepend(icon("expand"));
  expand.setAttribute("aria-label","Expand diagram");
  function show(raw) {
    diagram.setAttribute("aria-pressed",!raw);
    code.setAttribute("aria-pressed",raw);
    image.hidden = expand.hidden = raw;
    source.hidden = !raw;
  }
  modes.append(diagram,code);
  toolbar.append(modes,expand);
  source.replaceWith(figure);
  figure.append(toolbar,image,source);
  show(false);
}

// Run untrusted Markdown off the UI thread. Only display the result as an inert image.
function renderImage(text) {
  return new Promise((resolve,reject) => {
    const worker = new Worker("/diagram-worker.js");
    const timer = setTimeout(() => finish(null),5000);
    function finish(svg) {
      clearTimeout(timer);
      worker.terminate();
      if (svg) resolve("data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg));
      else reject();
    }
    worker.onerror = event => {
      event.preventDefault();
      finish(null);
    };
    worker.onmessage = event => finish(event.data);
    worker.postMessage(text);
  });
}

export async function renderDiagrams(body) {
  let title = "Mermaid diagram";
  for (const item of body.querySelectorAll("h1,h2,h3,h4,h5,h6,pre > code.language-mermaid")) {
    if (!body.isConnected) return;
    if (item.tagName !== "CODE") {
      title = item.textContent;
      continue;
    }
    const source = item.parentElement;
    try {
      const image = new Image();
      image.alt = title;
      image.src = await renderImage(item.textContent);
      await image.decode();
      if (body.isConnected) showDiagram(source,image);
    } catch {
      source.before(el("p","Diagram unavailable. Showing the Mermaid source.","muted"));
    }
  }
}
