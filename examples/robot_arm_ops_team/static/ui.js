export const $ = selector => document.querySelector(selector);
export const pretty = s => s.replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
export const grantReason = reason => reason === "MCP stop" ? "Emergency stop requested through robot MCP." : pretty(reason);
export const clock = value => new Date(value).toLocaleTimeString([], {hour12:false});
export const stamp = seconds => new Date(seconds * 1000).toLocaleString([], {dateStyle:"medium", timeStyle:"short"});

export function el(tag, text, className) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (className) e.className = className;
  return e;
}

export function markdown(html) {
  const body = el("div", undefined, "markdown");
  body.innerHTML = html;
  for (const link of body.querySelectorAll("a")) {
    if (!/^https?:\/\//i.test(link.getAttribute("href"))) {
      link.replaceWith(...link.childNodes);
      continue;
    }
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  for (const table of body.querySelectorAll("table")) {
    const wrapper = el("div", undefined, "scroll");
    table.replaceWith(wrapper);
    wrapper.append(table);
  }
  return body;
}

export function button(label, listener, style) {
  const b = el("button", label, style);
  b.type = "button";
  b.onclick = listener;
  return b;
}

const icons = {
  terminal: "M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM6 9l3 3-3 3m6 0h5",
  database: "M4 6a8 3 0 1 0 16 0a8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
  person: "M20 21v-2a5 5 0 0 0-5-5H9a5 5 0 0 0-5 5v2M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0",
  arm: "M3 21h14M5 21v-3h10v3M9 18l-5-8M12 18l-5-9M7 5l8-2 3 3-10 3M18 6l1 4m-3 4-1-3 4-1 3 2-1 3M8 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  team: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75",
  network: "M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20M2 12h20M12 2c-6 5-6 15 0 20 6-5 6-15 0-20",
  camera: "M3 7h4l2-3h6l2 3h4a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1 M16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
  stop: "M5 5h14v14H5Z",
  collapse: "M4 9h5V4M15 4v5h5M20 15h-5v5M9 20v-5H4",
  expand: "M9 4H4v5M15 4h5v5M20 15v5h-5M4 15v5h5",
  pulse: "M2 12h5l4-9 4 18 3-9h4",
  chat: "M5 4h14q2 0 2 2v10q0 2-2 2H9l-6 4V6q0-2 2-2ZM8 9h8M8 13h5",
  reply: "M10 5 3 12l7 7M3 12h11a7 7 0 0 1 7 7",
  file: "M5 3h9l5 5v13H5ZM14 3v6h5M9 13h6M9 17h4",
  next: "m9 6 6 6-6 6",
  clip: "M8 13l7-7a2.9 2.9 0 1 1 4 4l-9 9a5 5 0 1 1-7-7L13 2M6 14l9-9",
  close: "M6 6l12 12M18 6 6 18",
  check: "M4 12l5 5L20 6",
  refresh: "M3 10a9 9 0 0 1 15-5l3 3M21 3v5h-5M21 14a9 9 0 0 1-15 5l-3-3M3 21v-5h5",
  copy: "M9 9h12v12H9ZM15 5V3H3v12h2",
  wait: "M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 8v4l3 2"
};
export function icon(name, target = el("span")) {
  target.dataset.icon = name;
  target.setAttribute("aria-hidden", "true");
  target.innerHTML = `<svg viewBox="0 0 24 24"><path d="${icons[name]}" fill="${name === "stop" ? "currentColor" : "none"}"/></svg>`;
  return target;
}
document.querySelectorAll("[data-icon]").forEach(e => icon(e.dataset.icon,e));

let toastTimer;
export function toast(message, error = false) {
  const box = $("#toast");
  clearTimeout(toastTimer);
  box.textContent = message;
  box.className = error ? "error" : "";
  box.hidden = false;
  toastTimer = setTimeout(() => { box.hidden = true; }, error ? 8000 : 4200);
}

export function busy(button, active) {
  if (active) button.setAttribute("aria-busy", "true");
  else button.removeAttribute("aria-busy");
}

export async function act(action, trigger) {
  if (trigger) {
    trigger.disabled = true;
    busy(trigger, true);
  }
  try {
    await action();
  } catch (error) {
    toast(error.message, true);
  } finally {
    if (trigger) {
      busy(trigger, false);
      trigger.disabled = false;
    }
  }
}
export async function api(action, data) {
  const response = await fetch("/api/" + action, data === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Request failed.", {cause:result});
  return result;
}
// A native modal makes the header stop button inert. Block only the rest of the dashboard.
function lockDashboard(locked) {
  for (const node of document.querySelectorAll("main, header nav, #grantEnded")) {
    node.inert = locked;
  }
}

export function dialog(title, content, actions = []) {
  const modal = $("#modal");
  $("#modalTitle").textContent = title;
  $("#modalBody").replaceChildren(content);
  $("#modalActions").replaceChildren(...actions);
  if (!modal.open) {
    const opener = document.activeElement;
    modal.show();
    lockDashboard(true);
    modal.addEventListener("close", () => {
      if (modal.open) return;
      lockDashboard(false);
      if (document.activeElement !== $("#stop")) opener?.focus({preventScroll:true});
    }, {once:true});
  }
  return modal;
}
$("#dismiss").onclick = () => $("#modal").close();

export function confirmAction(title, description, label, action) {
  const cancel = button("Cancel", () => modal.close());
  const confirm = button(label, () => { modal.close(); act(action); }, "primary");
  const modal = dialog(title, typeof description === "string" ? el("p", description) : description, [cancel, confirm]);
  cancel.focus();
  return confirm;
}

export function captureLabel(photo, format = "inline") {
  const time = format === "full" ? new Date(photo.captured_at).toLocaleString() : clock(photo.captured_at);
  return [`#${photo.id.slice(0,8)} · Rev ${photo.state_revision}`,`${pretty(photo.source)} · ${time}`]
    .join(format === "card" ? "\n" : " · ");
}

export function missingCapture(file) {
  return !file.photo && (file.name === "workspace" || file.context?.captured_at != null || file.context?.state_revision != null);
}

export function photoButton(photo, select) {
  const thumb = button("", () => select(photo), "thumb");
  const img = el("img");
  img.src = "/images/" + photo.id;
  img.alt = pretty(photo.source) + " capture";
  thumb.append(img, el("span",captureLabel(photo,"card")));
  return thumb;
}

window.addEventListener("keydown", event => {
  if (event.altKey || event.ctrlKey || event.metaKey || !["ArrowLeft","ArrowRight"].includes(event.key)) return;
  const target = $(`#modal[open] .image-nav [aria-keyshortcuts="${event.key}"]`);
  if (target) {
    event.preventDefault();
    target.click();
  }
});

export function showAttachment(file, group) {
  if (!file.photo) {
    const details = el("div");
    setFileDetails(details,file);
    if (!missingCapture(file)) details.prepend(el("p","No local preview is available.","muted"));
    dialog(file.name || "Attachment details",details);
    return;
  }
  const images = group.filter(item => item.photo);
  const frame = el("div",undefined,"full");
  const view = el("div",undefined,"image-view");
  const info = el("div",undefined,"between image-info");
  const caption = el("p");
  const position = el("span");
  position.setAttribute("role","status");
  const controls = el("div",undefined,"row image-nav");
  const previous = button("", () => show(index - 1),"icon");
  const next = button("", () => show(index + 1),"icon");
  for (const [control,label,key] of [[previous,"Previous image","ArrowLeft"],[next,"Next image","ArrowRight"]]) {
    control.append(icon("next"));
    control.setAttribute("aria-label",label);
    control.setAttribute("aria-keyshortcuts",key);
    control.title = label + (control === previous ? " (←)" : " (→)");
  }
  controls.append(previous,position,next);
  info.append(caption);
  if (images.length > 1) info.append(controls);
  const details = el("div");
  frame.append(view,info,details);
  let index = images.indexOf(file);

  function show(i) {
    index = i;
    const item = images[index], photo = item.photo;
    const img = el("img");
    img.alt = item.name || "Captured workspace";
    img.onerror = () => img.replaceWith(el("p","This capture is no longer available.","muted"));
    img.src = "/images/" + photo.id;
    view.replaceChildren(img);
    caption.textContent = captureLabel(photo,"full");
    setFileDetails(details,item);
    position.textContent = `${index + 1} of ${images.length}`;
    const focused = document.activeElement;
    previous.disabled = index === 0;
    next.disabled = index === images.length - 1;
    if (focused === previous && previous.disabled) next.focus();
    if (focused === next && next.disabled) previous.focus();
    $("#modalTitle").textContent = item.name || "Workspace capture";
  }
  dialog(file.name || "Workspace capture",frame);
  show(index);
}

function setFileDetails(frame,file) {
  frame.replaceChildren();
  if (file.photo && file.original_context) {
    frame.append(el("p","Capture context differs. The message does not match the original frame.","warning"));
  } else if (missingCapture(file)) {
    frame.append(el("p","No local copy. These details came from the message.","muted"));
  }
  const original = file.original_context || file.context;
  if (file.photo && original) {
    const tips = original.arm_landmarks_mm;
    const xyz = point => `(${point.x}, ${point.y}, ${point.z})`;
    const pose = tips?.fixed_tip && tips?.moving_tip ?
      `Fixed tip ${xyz(tips.fixed_tip)} · Moving tip ${xyz(tips.moving_tip)} mm` : "Unknown";
    frame.append(el("p","Modeled XYZ at capture · " + pose,"muted"));
  }
  if (file.key) {
    const key = el("div", undefined, "file-key");
    const copy = button("Copy key", () => act(async () => {
      await navigator.clipboard.writeText(file.key);
      copy.textContent = "Copied";
    }, copy));
    key.append(el("code",file.key),copy);
    frame.append(key);
  }
  if (file.context && Object.keys(file.context).length) {
    const context = el("details");
    context.append(el("summary",file.original_context ? "Forwarded context" : "Attachment context"),el("pre",JSON.stringify(file.context,null,2)));
    frame.append(context);
  }
}
