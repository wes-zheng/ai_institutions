import { $, act, api, busy, button, captureLabel, clock, dialog, el, grantReason, icon, photoButton, pretty, showAttachment, toast } from "./ui.js";
import { startCamera, stopCamera } from "./camera.js";
import { armSetup, motorsPowered, reviewedStart, unitSuffix, updateFollower } from "./follower.js";
import { createArmView } from "./arm.js";
import { selectedTaskId, selectedTicket, showTicket, taskPerson, updateBoard } from "./tasks.js";
import { showInspector, updateInspector } from "./inspector.js";
import { checkProviders, organizationPage, refreshAttachments, refreshBilling, renderSetup, senderName, showTaskMessages, taskLink, updateTeam } from "./team.js";

let state, socket, hoveredJoint, lastPhotos, previewBusy, pairing;
let events = [], eventRequest, eventScope, logTaskId, activityId;
const rows = new Map();
const viewButtons = document.querySelectorAll("[data-view]");
const canvas = $("#arm");
const drawArm = createArmView(canvas);
const source = $("#source");
const cameraActions = $("#cameraActions");
const modal = $("#modal");
const isLive = () => socket?.readyState === WebSocket.OPEN && $("#offline").hidden;

function movingJoints(arm) {
  return arm.readings_stale || arm.fault ? [] : arm.moving_joints;
}

function redraw() {
  if (!state) return;
  const hover = hoveredJoint && !state.moving && !state.fault && !state.readings_stale;
  drawArm(state.joints, !isLive() ? [] : hover ? [hoveredJoint] : movingJoints(state));
}
new ResizeObserver(redraw).observe(canvas);

function showPage() {
  const name = location.hash.slice(1).split("/")[0];
  const page = ["organization","activity","inspector","setup"].includes(name) ? name : "control";
  expandView(null, $(`nav a[href="#${page}"]`));
  for (const element of document.querySelectorAll("main > section")) element.hidden = element.id !== page;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === "#" + page) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  }
  if (page === "organization" && state) organizationPage();
  if (page === "setup") {
    checkProviders();
    refreshBilling();
    if (state) armSetup();
  }
  if (page === "inspector") showInspector(isLive() ? state : null);
  if (page === "activity" || page === "inspector") act(refreshEvents);
  window.scrollTo(0,0);
}
window.addEventListener("hashchange", showPage);
showPage();

function buildRow(name, joint) {
  const box = el("div",undefined,"axis");
  const unit = unitSuffix(joint.unit);
  box.innerHTML = `<div class="between">
    <label for="axis-${name}">${pretty(name)}</label>
    <div class="reading"><span class="goal"></span><input class="number" type="number" step="any" aria-label="${pretty(name)} target"><span class="unit">${unit}</span></div>
    </div>
    <div class="row">
      <button aria-label="Decrease ${pretty(name)}">−</button>
      <span class="bound"></span>
      <div class="track"><input type="range" step="0.1" id="axis-${name}"><i hidden></i></div>
      <span class="bound"></span>
      <button aria-label="Increase ${pretty(name)}">+</button>
    </div>`;
  const slider = box.querySelector("[type=range]");
  const number = box.querySelector(".number");
  const marker = box.querySelector("i");
  const [minus,plus] = box.querySelectorAll("button");
  const [low,high] = box.querySelectorAll(".bound");
  const goal = box.querySelector(".goal");
  let review, editing = false, committing = false;
  const fraction = value => 100 * (value - Number(slider.min)) / (slider.max - slider.min);
  function paint(value) {
    slider.style.setProperty("--fraction", fraction(value) + "%");
  }
  function beginEdit() {
    if (!editing) review = reviewedStart(state);
    editing = true;
  }
  function preview() {
    beginEdit();
    const value = slider.valueAsNumber;
    paint(value);
    goal.textContent = "→ " + value.toFixed(1) + unit;
  }
  async function commit(target) {
    if (committing) return;
    const start = editing ? review : reviewedStart(state);
    editing = false;
    if (!Number.isFinite(target)) return;
    committing = true;
    try {
      await api("move", {joint:name, target, ...start});
    } finally {
      committing = false;
    }
  }
  function step(direction) {
    const info = state.joints[name];
    const target = Math.max(info.min,Math.min(info.max,info.position + direction * 5));
    act(() => commit(Math.round(target * 10) / 10));
  }
  minus.onclick = () => step(-1);
  plus.onclick = () => step(1);
  slider.oninput = preview;
  slider.onchange = () => editing && act(() => commit(slider.valueAsNumber));
  slider.onpointercancel = () => { editing = false; };
  number.oninput = beginEdit;
  number.title = "Press Enter to move. Leaving this field cancels the edit.";
  number.onblur = () => { editing = false; };
  number.onkeydown = event => {
    if (event.key === "Enter" && editing) {
      act(() => commit(number.valueAsNumber));
      number.blur();
    }
  };
  box.onpointerenter = box.onpointerleave = event => {
    if (event.pointerType === "touch") return;
    hoveredJoint = event.type === "pointerenter" ? name : null;
    if (!state.moving) redraw();
  };
  $("#axes").append(box);
  $("#jointFilter").append(new Option(pretty(name),name));
  const sensorRow = el("tr");
  $("#sensors").append(sensorRow);

  return (info, reset) => {
    box.classList.toggle("moving", movingJoints(state).includes(name));
    const disabled = reset || !isLive() || state.mode !== "manual" || state.readings_stale ||
      state.transitioning || state.moving || committing;
    if (disabled) editing = false;
    for (const widget of [slider,number,minus,plus]) widget.disabled = disabled;
    for (const widget of [slider,number]) {
      widget.min = info.min;
      widget.max = info.max;
    }
    low.textContent = parseFloat(info.min.toFixed(1)) + unit;
    high.textContent = parseFloat(info.max.toFixed(1)) + unit;
    if (!editing) {
      slider.value = info.position ?? (info.max + info.min) / 2;
      paint(slider.valueAsNumber);
      number.value = info.position == null ? "" : (Math.abs(info.position) < .05 ? 0 : info.position).toFixed(1);
      number.placeholder = "—";
      const showTarget = info.target != null && Math.abs(info.target - info.position) > .1;
      goal.textContent = showTarget ? "→ " + info.target.toFixed(1) + unit : "";
      marker.hidden = !showTarget;
      marker.style.left = `calc(7px + (100% - 14px) * ${fraction(info.target) / 100})`;
    }
    const cells = [pretty(name),info.encoder,info.speed,info.load,info.current,info.temperature,info.voltage,info.torque ? "On":"Off",info.fault];
    cells.forEach((value, index) => {
      const cell = sensorRow.cells[index] ?? sensorRow.insertCell();
      const text = String(value ?? "—");
      if (cell.textContent !== text) cell.textContent = text;
    });
  };
}

function stop(taskId) {
  if (modal.open) modal.close();
  for (const input of document.querySelectorAll(".axis input")) input.disabled = true;
  act(async () => {
    const {hold} = taskId ? await api("revoke-control",{task_id:taskId}) : await api("stop",{});
    if (!hold?.verified) return toast("Hold unconfirmed. Keep clear and check the arm.", true);
    toast(taskId ? "Control revoked. Check the measured position." : "Motion stopped. Check the measured position before continuing.");
  });
}
$("#stop").onclick = () => stop();
$("#revokeControl").onclick = () => stop(state.team_task_id);
window.addEventListener("keydown", event => {
  if (event.key === "Escape" && !event.repeat) {
    event.preventDefault();
    if (modal.open && !state?.moving && state?.mode !== "ai") modal.close();
    else if ($(".viewer.expanded") && !state?.moving && state?.mode !== "ai") expandView();
    else stop();
  }
});

function badge(selector, label, on) {
  const b = $(selector);
  b.classList.toggle("on",on);
  b.textContent = label;
}

let capturing = false;
function updateCaptureButton() {
  busy($("#capture"), capturing);
  $("#capture").disabled = capturing || !isLive() || !state.camera.connected || state.moving || state.transitioning;
}

function showCamera(current, sourceChanged) {
  const cam = current.camera;
  $("#resume").hidden = false;
  if (!source.disabled) source.value = cam.source || "";
  if (pairing && (cam.connected || !current.tunnel.url)) {
    modal.close();
    if (!current.tunnel.url) toast("Tunnel closed. Start a tunnel and pair your phone again.", true);
    pairing = false;
  }
  const wait = !!cam.source && !cam.connected;
  $("#cameraHint").hidden = !wait;
  $("#cameraHintText").textContent = cam.source === "phone" ? "Waiting for the phone camera. Keep the camera page open." : "Waiting for the computer camera…";
  updateCaptureButton();
  const img = $("#preview");
  const lostFeed = !img.hidden && !cam.connected;
  img.hidden = !cam.connected;
  if (lostFeed || sourceChanged) {
    img.removeAttribute("src");
    previewBusy = false;
  }
  $("#cameraScene").hidden = !cam.source;
  $("#expandCamera").disabled = !cam.source;
  if ((!cam.source || lostFeed) && $("#cameraPanel.expanded")) expandView(null,source);
  $(".gallery").hidden = !current.captures.length && !cam.connected;
  const diagram = current.readings_stale ? "Last known pose" : movingJoints(current).map(pretty).join(" · ") || "Joint diagram";
  $("#viewLabel").textContent = current.connected ? diagram : "Arm diagram · Offline";
  badge("#cameraStatus", cam.connected ? (cam.source === "phone" ? "Phone camera live" : "Computer camera live") : wait ? "Waiting for camera" : "Camera off",cam.connected);
  const signature = cam.connected + ":" + current.captures.map(photo => photo.id + (photo.key ?? "")).join(",");
  if (lastPhotos !== signature) {
    lastPhotos = signature;
    refreshAttachments(current.captures);
    for (const label of document.querySelectorAll("#events [data-photo-key]")) updateCaptureLabel(label);
    showTaskProgress();
    const files = current.captures.map(photo => ({name:"Workspace capture",key:photo.key,photo}));
    $("#photos").replaceChildren(...files.map(file => photoButton(file.photo,() => showAttachment(file,files))));
    $("#count").textContent = current.captures.length ? current.captures.length + " recent" : "Recent";
    if (!current.captures.length) $("#photos").append(el("span","Capture a frame to review or attach it.","muted"));
  }
  if (cam.connected && !previewBusy && !$("#control").hidden) {
    previewBusy = true;
    img.onload = img.onerror = () => { previewBusy = false; };
    img.src = "/images/preview?t=" + Date.now();
  }
}

async function chooseSource(next) {
  if (source.disabled) return;
  if (next === "phone" && (!state.tunnel.url || state.tunnel.stopping)) {
    source.value = state.camera.source || "";
    dialog("Pair a phone",el("p","Go to Setup → HTTPS tunnel and choose Start tunnel. Then choose Phone camera in Operation readiness and scan the QR code."),[
      button("Open setup", () => { modal.close(); location.hash = "#setup"; }, "primary")
    ]);
    return;
  }
  cameraActions.disabled = source.disabled = true;
  try {
    stopCamera();
    if (next !== "phone") await api("camera-off",{});
    if (next === "webcam") {
      await startCamera({onStatus: (message,connected) => {
        if (!connected) toast(message,true);
      }});
    } else if (next === "phone") {
      const session = await api("pair",{});
      const panel = el("div");
      const qr = el("img");
      qr.src = session.qr;
      qr.alt = "Single-use phone camera pairing QR code";
      panel.append(qr, el("p","Scan with your phone, tap Start camera and allow camera access. Keep the page open."));
      const countdown = el("p","","muted");
      panel.append(countdown);
      const expiry = Date.now() + session.expires_in * 1000;
      pairing = true;
      dialog("Pair a phone", panel, [button("New QR code", () => {
        modal.close();
        act(() => chooseSource("phone"));
      })]);
      const timer = setInterval(() => {
        const left = Math.max(0,Math.ceil((expiry - Date.now())/1000));
        countdown.textContent = left ? `Single use · expires in ${left}s` : "Expired. Request a new code.";
        if (!modal.open || !panel.isConnected || !left) clearInterval(timer);
      }, 500);
    }
  } finally {
    cameraActions.disabled = source.disabled = false;
  }
}
modal.addEventListener("close", () => { pairing = false; });
source.onchange = () => act(() => chooseSource(source.value));
for (const choice of cameraActions.elements) choice.onclick = () => act(() => chooseSource(choice.value), choice);
$("#resume").onclick = () => act(() => chooseSource(state.camera.source));
$("#cameraStatus").onclick = () => {
  source.scrollIntoView({block:"center"});
  source.focus();
};
$("#capture").onclick = () => act(async () => {
  capturing = true;
  updateCaptureButton();
  await api("capture",{});
  toast("Workspace captured.");
}).finally(() => {
  capturing = false;
  updateCaptureButton();
});
function expandView(active, returnTo) {
  const previous = $(".viewer.expanded [data-view]");
  for (const panel of document.querySelectorAll("#control > :not(.workspace), .workspace > *, #fault")) {
    panel.inert = !!active && !panel.contains(active);
  }
  for (const button of viewButtons) {
    const expanded = active === button;
    button.closest(".viewer").classList.toggle("expanded", expanded);
    button.title = (expanded ? "Collapse " : "Expand ") + button.dataset.view + " view";
    button.setAttribute("aria-label", button.title);
    icon(expanded ? "collapse" : "expand", button.firstElementChild);
  }
  if (previous && !active) (returnTo || previous).focus();
}
for (const button of viewButtons) {
  button.onclick = () => expandView(button.closest(".expanded") ? null : button);
}
new ResizeObserver(([entry]) => {
  $(".workspace").style.setProperty("--header-height", entry.target.offsetHeight + "px");
}).observe($("header"));

function eventTask(item) {
  const id = item.details.task_id || item.details.active_task_id;
  return /^task_[0-9a-f]{32}$/.test(id) ? id : "";
}

$("#dismissGrant").onclick = () => { $("#grantEnded").hidden = true; };

function field(label, value, detail) {
  const part = el("div");
  const reading = el("dd");
  reading.append(value);
  part.append(el("dt",label,"muted"),reading);
  if (detail) part.append(el("dd",detail,"muted"));
  return part;
}

function duration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "Unknown";
  if (seconds >= 60) {
    const whole = Math.round(seconds);
    return Math.floor(whole / 60) + " min" + (whole % 60 ? " " + whole % 60 + " s" : "");
  }
  return seconds < 1 ? Math.round(seconds * 1000) + " ms" : +seconds.toFixed(1) + " s";
}

let inboxSnapshot;
function showTiming(records) {
  const rows = [];
  const {messages = [], manager, partial, checked} = inboxSnapshot ?? {};
  const owners = new Set(records.filter(e => e.action === "Manager message sent").map(e => e.details.message_id));
  const pending = new Set(), images = new Set(), available = new Set(), latencies = [];
  let mentions = 0;
  for (const {message,employee} of messages) {
    const at = message.created_timestamp;
    const owner = owners.has(message.message_id);
    const photos = message.attachments?.filter(file => /\.(jpe?g|png|webp|gif)$/i.test(file.key)) || [];
    for (const file of photos) {
      images.add(file.key);
      if (file.local_photo || state?.captures.some(photo => photo.key === file.key)) available.add(file.key);
    }
    mentions += photos.length;
    const latency = message.updated_timestamp - at;
    let detail = pretty(message.message_status);
    if (["done","failed"].includes(message.message_status) && Number.isFinite(latency) && latency >= 0) {
      latencies.push(latency);
      detail += " · " + duration(latency);
    }
    if (["sent","delivered"].includes(message.message_status)) pending.add(employee.name);
    const kind = owner ? "Owner request" : photos.length ? "Photo for review" :
      employee.employee_id === manager ? "Manager inbox" : "Message";
    if (photos.length) detail += " · " + photos.length + (photos.length === 1 ? " image" : " images");
    rows.push({at,symbol:"chat",outcome:message.message_status,label:kind + " · " + senderName(message.sender_id) + " → " + employee.name,detail});
  }
  const calls = records.filter(e => e.kind === "mcp" && ["move_joint","move_joint_group","capture_view"].includes(e.action));
  for (const item of calls) {
    const at = Date.parse(item.details.started_at ?? item.at) / 1000;
    const photo = item.action === "capture_view";
    const {targets,result} = item.details;
    const joint = item.details.joint || result?.joint;
    const joints = joint ? [joint] : Object.keys(targets || result?.results || {});
    const label = photo ? "Photo" : joints.map(pretty).join(" + ") || "Movement";
    const time = item.outcome === "pending" ? "In progress" :
      item.details.started_at ? duration(Date.parse(item.at) / 1000 - at) : "Duration unknown";
    rows.push({at,symbol:photo ? "camera" : "arm",outcome:item.outcome,label:label + " · " + pretty(item.outcome),detail:time});
  }
  const timeline = $("#timeline");
  timeline.replaceChildren(...rows.sort((a,b) => b.at-a.at).map(({at,symbol,outcome,label,detail}) => {
    const row = el("div",undefined,outcome);
    row.append(el("time",Number.isFinite(at) ? clock(at*1000) : "Unknown","muted"),icon(symbol),el("span",label),el("span",detail,"muted"));
    return row;
  }));
  if (!rows.length) timeline.append(el("p","No messages, moves or captures recorded yet.","empty"));
  const captures = calls.filter(e => e.action === "capture_view" && e.outcome === "success");
  const matched = captures.filter(e => images.has(e.details.result?.attachments?.[0]?.key)).length;
  const captureNote = !captures.length ? "No local MCP captures" :
    inboxSnapshot ? matched + " of " + captures.length + " MCP captures linked" : captures.length + " local captures";
  latencies.sort((a,b) => a-b);
  const mid = Math.floor(latencies.length / 2);
  const median = latencies.length % 2 ? latencies[mid] : (latencies[mid-1] + latencies[mid]) / 2;
  $("#latestResults").append(field("Awaiting replies", pending.size ? [...pending].join(", ") :
    !inboxSnapshot ? "No inbox snapshot" : partial ? "None in view" : "None",
    inboxSnapshot ? `${partial ? "Partial snapshot" : "Snapshot"} · ${clock(checked)} · ${messages.length} messages` : "See Team messages"));
  $("#messageStats").replaceChildren(
    field("Photos in messages",inboxSnapshot ? `${images.size} distinct · ${mentions} image mentions` : "Image handoff unknown",
      inboxSnapshot ? available.size + " saved locally · " + captureNote : captureNote),
    field("Median message time",duration(median),latencies.length ?
      `${latencies.length} closed message${latencies.length === 1 ? "" : "s"} in view · Creation to last update` :
      "No closed messages with recorded durations in view.")
  );
}

function showMoveTiming(grant, start, end, steps) {
  const panel = $("#moveTiming");
  const elapsed = (from, to) => (Date.parse(to) - Date.parse(from)) / 1000;
  const total = elapsed(start,end);
  panel.replaceChildren(field(total >= 0 ? "Grant duration" : "Motion grant", total >= 0 ? duration(total) : grant,
    start && end ? clock(start) + " – " + clock(end) : start ? "Started " + clock(start) : "Start time unknown"));

  // Results arrive newest first. A gap runs from one result to the next command.
  const first = elapsed(start,steps.at(-1)?.at);
  if (first >= 0) panel.append(field("Time to first move",duration(first),"Grant to measured result"));
  if (steps.length < 2) return;
  let longest = -1, interval;
  for (let i = 1; i < steps.length; i++) {
    const from = steps[i].at, to = steps[i-1].details.started_at;
    const gap = elapsed(from,to);
    if (!Number.isFinite(gap) || gap < 0) return;
    if (gap > longest) {
      longest = gap;
      interval = clock(from) + " – " + clock(to);
    }
  }
  panel.append(field("Longest gap between moves",duration(longest),interval));
}

function showTaskProgress() {
  const id = selectedTaskId;
  if (!id || id !== logTaskId) return;
  // Include observations in the timeline, but only direct task results can establish progress
  const related = events.filter(item => eventTask(item) === id);
  const records = related.filter(item => item.details.task_id === id);
  const robot = action => records.find(item => item.kind === "robot" && item.action === action);
  const start = robot("Motion authorized");
  const stopped = robot("Stopped");
  const fault = robot("Motor fault");
  const ended = state?.last_grant_end?.task_id === id ? state.last_grant_end : null;
  const active = isLive() && state?.team_task_id === id;
  const grant = stopped || fault || ended || selectedTicket?.grant_match === false ? "Ended" : active ? "Active" : "Unconfirmed";
  $("#ticketGrant").textContent = "Grant " + grant.toLowerCase();
  const measuredMoves = records.filter(item => item.kind === "mcp" && (
    (item.action === "move_joint" && ["success","contact"].includes(item.outcome) &&
      (item.details.result ?? item.details).position != null) ||
    (item.action === "move_joint_group" && item.outcome === "success" && item.details.result?.status === "settled")
  ));
  // When the event log is incomplete, use the last reading saved on the ticket.
  const steps = measuredMoves.length < (selectedTicket?.steps ?? 0) ? [] : measuredMoves;
  const step = steps[0];
  const move = step?.details.result ?? step?.details;
  const unit = unitSuffix(move?.unit ?? state?.joints[move?.joint]?.unit);
  const group = move?.results && Object.values(move.results);
  const measured = move?.position != null;
  const closure = ["completed","blocked"].includes(selectedTicket?.status);
  const hold = stopped?.outcome === "success" && stopped.details.hold;
  const stopStatus = hold?.verified === true ? (hold.simulated ? "Simulated hold" : "Hold verified") : "Hold unconfirmed";
  const reason = selectedTicket?.grant_end_reason || fault?.details.error || stopped?.details.reason || ended?.reason;
  const endTime = stopped?.at || fault?.at;
  const recorded = selectedTicket?.last_move;
  const lastStep = group ? group.length + " joints · Settled" : measured ? pretty(move.joint) + " · " + move.position + unit :
    recorded ? "From task history" : "None recorded";
  const measurement = group ? group.map(m => pretty(m.joint) + " " + m.position + unitSuffix(m.unit)).join(" · ") :
    measured ? "Target " + move.target + unit + " · " + clock(step.at) + (step.outcome === "contact" ? " · Check contact" : "") :
    recorded ? pretty(recorded).replaceAll("deg","°") : closure ? "No measured movement on this ticket" : "Outcome unverified";
  showMoveTiming(grant, start?.at, endTime, steps);
  $("#latestResults").replaceChildren(
    field("Last measured step", lastStep, measurement),
    active && selectedTicket?.owner ? field("Next decision",taskPerson(selectedTicket.owner)) :
      field("Controller stop",stopStatus,reason ? grantReason(reason) + (endTime ? " · " + clock(endTime) : "") : "No stop recorded")
  );
  showTiming(related);
}

function groupSummary(item, label) {
  const {targets,results,status,move_id} = item.details.result ?? item.details;
  const phase = status ? pretty(status) : item.outcome === "pending" && item.action === "move_joint_group" ? "Moving" : "Unverified";
  label.push(phase);
  const box = el("div",undefined,"group-summary");
  const goals = targets ?? item.details.targets ?? {};
  const kind = Object.keys(goals).length === 1 ? "Move" : "Group";
  box.append(el("strong",kind + " · " + (move_id || item.details.move_id || "Unknown")));
  for (const [name, target] of Object.entries(goals)) {
    const result = results?.[name];
    const unit = unitSuffix(result?.unit ?? state?.joints[name]?.unit);
    const row = el("div");
    let reading = "Target " + target + unit;
    if (result?.position != null) {
      const delta = +(result.position - result.start_position).toFixed(2);
      reading += " → " + result.position + unit + " · Δ " + (delta > 0 ? "+" : "") + delta + unit;
    }
    row.append(el("span",pretty(name)),el("span",reading),el("span",phase,"muted"));
    box.append(row);
  }
  const reason = item.details.error || item.details.result?.error;
  if (reason) box.append(el("p",reason,"warning"));
  return box;
}

function updateCaptureLabel(label) {
  const photo = state?.captures.find(p => p.key === label.dataset.photoKey);
  label.textContent = photo ? captureLabel(photo) : label.dataset.saved || "No local copy";
}

function filterEvents() {
  showTaskProgress();
  const open = new Set(Array.from(document.querySelectorAll("#events details[open]"),node => node.id));
  const nodes = [];
  for (const item of events) {
    const task = eventTask(item);
    if (logTaskId && logTaskId !== task) continue;
    const joint = item.details.joint || item.details.result?.joint;
    if ($("#kind").value && $("#kind").value !== item.kind) continue;
    const targets = item.details.result?.targets ?? item.details.targets;
    const selectedJoint = $("#jointFilter").value;
    if (selectedJoint && selectedJoint !== joint && targets?.[selectedJoint] == null) continue;
    if ($("#outcome").value && $("#outcome").value !== item.outcome) continue;
    const row = el("details");
    row.id = "event-" + (item.replaces ?? item.id);
    row.open = open.has(row.id);
    const header = el("summary");
    const label = [pretty(item.action.replaceAll("-", " "))];
    if (item.action === "stop_motion") label[0] = "Emergency stop";
    if (item.action === "task_board") label[0] = "Task Board";
    if (item.details.role) label.push(pretty(item.details.role));
    if (item.action === "task_board") label.push(pretty(item.details.action || "read"));
    if (item.action === "Captured workspace") label.push(captureLabel(item.details));
    if (item.action === "Motion authorized" && item.details.group_mode) label.push(item.details.group_mode === "simulation" ? "Simulation" : "AI control");
    if (item.action === "Stopped" && item.details.reason) label.push(grantReason(item.details.reason));
    if (joint) label.push(pretty(joint));
    if (item.action === "Joint check" && item.details.returned == null) {
      if (item.details.phase) label.push(pretty(item.details.phase));
      if (item.details.target != null) label.push("Target " + item.details.target + " counts");
    } else if (item.details.returned != null) {
      const {start, moved, returned} = item.details;
      label.push([start, moved, returned].join(" → ") + " counts");
    } else if (item.action === "preview" || item.action === "preview_joint_move") {
      const preview = item.details.result ?? item.details;
      const delta = preview.predicted_gripper_displacement_mm;
      if (preview.target != null) label.push("Target " + preview.target + unitSuffix(preview.unit));
      if (delta) label.push(`Estimated ΔXYZ (${delta.x}, ${delta.y}, ${delta.z}) mm`);
      if (preview.within_joint_limits === false) label.push("Outside joint limits");
    } else if (item.details.target != null) {
      const measured = item.details.position ?? item.details.result?.position;
      const unit = unitSuffix(state?.joints[joint]?.unit);
      label.push("Target " + item.details.target + unit + (measured == null ? "" : " → " + measured + unit));
    }
    const group = targets ? groupSummary(item,label) : null;
    if (targets && !joint) label.push(Object.keys(targets).map(pretty).join(" + "));
    if (item.outcome === "contact") label.push("Check object and retention");
    if (logTaskId && !item.details.task_id) label.push("During task");
    if (item.details.task_id && item.details.active_task_id && item.details.task_id !== item.details.active_task_id)
      label.push("Different task active");
    const description = el("span",label.join(" · "));
    if (item.action === "capture_view" && item.outcome === "success") {
      const capture = el("span");
      capture.dataset.photoKey = item.details.result?.attachments?.[0]?.key || "";
      if (item.local_photo) capture.dataset.saved = captureLabel(item.local_photo);
      updateCaptureLabel(capture);
      description.append(" · ",capture);
    }
    if (task && !logTaskId) description.append(taskLink(task,!item.details.task_id));
    const when = new Date(item.at);
    const time = el("time",clock(item.at));
    time.title = when.toLocaleString();
    if (when.toDateString() !== new Date().toDateString()) time.prepend(el("small",when.toLocaleDateString([], {month:"short",day:"numeric"})));
    header.append(time,el("span",item.kind === "mcp" ? "MCP" : pretty(item.kind),"eventKind muted"),
      description,el("span",pretty(item.outcome),"tag " + item.outcome));
    row.append(header);
    if (group) row.append(group);
    const photo = item.local_photo || (item.action === "Captured workspace" && item.details.id && item.details);
    if (photo) {
      const file = {photo,context:photo,key:item.details.result?.attachments?.[0]?.key};
      row.append(button("View capture", () => showAttachment(file,[file]), "flat"));
    }
    row.append(el("pre",JSON.stringify({at:item.at,...item.details},null,2)));
    nodes.push(row);
  }
  $("#eventScope").textContent = nodes.length + " of " + events.length + (logTaskId ? " for this task" : " loaded");
  const empty = events.length || logTaskId ? "No matching events." :
    "No events yet. Connections, commands and captures will appear here.";
  $("#events").replaceChildren(...(nodes.length ? nodes : [el("p",empty,"empty")]));
}
async function refreshEvents(older = false) {
  const all = location.hash === "#inspector/events";
  if (!state || (!all && (location.hash !== "#activity" || !selectedTaskId))) return;
  const taskId = all ? "" : selectedTaskId;
  const scope = [state.arm_context.launch_id,state.settings.organization_id,state.organization_disconnected,taskId].join("/");
  if (scope !== eventScope) {
    eventScope = scope;
    logTaskId = taskId;
    const panel = $(all ? "#serverEvents" : "#taskEvents");
    panel.append($("#eventLog"));
    panel.scrollTop = 0;
    for (const filter of panel.querySelectorAll("select")) filter.value = "";
    eventRequest = activityId = undefined;
    events = [];
    $("#olderEvents").hidden = true;
    filterEvents();
  }
  if (eventRequest || (!older && activityId === state.activity_id)) return;
  const query = taskId ? "?task=" + taskId : older ? "?before=" + events.at(-1).id : "";
  const request = eventRequest = api("activity" + query);
  if (!older) activityId = state.activity_id;
  try {
    const results = await request;
    if (request !== eventRequest) return;
    if (older) events.push(...results);
    else if (!taskId && events.length > 250 && results.length) {
      const last = events.findIndex(item => item.id === results.at(-1).id);
      const replaced = new Set(results.map(item => item.replaces));
      events = last < 0 ? results : results.concat(events.slice(last+1).filter(item => !replaced.has(item.id)));
    } else events = results;
    if (older || events.length <= 250) $("#olderEvents").hidden = !!taskId || results.length < 250;
  } finally {
    if (request === eventRequest) eventRequest = null;
  }
  for (const field of ["kind","outcome"]) {
    const select = $("#" + field);
    const values = new Set(events.map(event => event[field]));
    for (const option of [...select.options]) {
      if (option.value && !option.selected && !values.has(option.value)) option.remove();
      values.delete(option.value);
    }
    for (const value of values) {
      const label = value === "mcp" ? "MCP" : pretty(value);
      select.append(new Option(label,value));
    }
  }
  filterEvents();
}
function refreshTask() {
  if (inboxSnapshot) {
    inboxSnapshot = null;
    showTaskProgress();
  }
  return act(() => showTaskMessages(selectedTaskId,snapshot => {
    inboxSnapshot = snapshot;
    showTaskProgress();
  }),$("#refreshTask"));
}
function selectTask() {
  inboxSnapshot = null;
  showTicket();
  act(refreshEvents);
  refreshTask();
}
for (const filter of document.querySelectorAll(".filters select")) filter.onchange = filterEvents;
$("#olderEvents").onclick = () => act(() => refreshEvents(true),$("#olderEvents"));
$("#refreshTask").onclick = refreshTask;
$("#taskFile").addEventListener("taskchange", selectTask);
$("#copyTask").onclick = () => act(async () => {
  await navigator.clipboard.writeText(selectedTaskId);
  toast("Task ID copied.");
});

function render(next) {
  const first = !state;
  const sourceChanged = state?.camera.source !== next.camera.source;
  const resetControls = !first && (!isLive() || JSON.stringify(state.arm_context) !== JSON.stringify(next.arm_context));
  if (resetControls) {
    if (modal.open && ($(".move-preview") || $("#modalActions .primary"))) modal.close();
    updateInspector(null);
  }
  const changed = first || !$("#offline").hidden || next.moving !== state.moving ||
    next.readings_stale !== state.readings_stale || next.fault !== state.fault || next.moving_joints.join() !== state.moving_joints.join() ||
    Object.keys(next.joints).some(k => next.joints[k].position !== state.joints[k].position);
  const faultChanged = next.fault && next.fault !== state?.fault;
  const newFault = faultChanged && (!state?.fault || next.state_revision !== state.state_revision);
  const ended = next.last_grant_end;
  if (ended?.task_id !== state?.last_grant_end?.task_id) {
    $("#grantEnded").hidden = !ended || ended.reason === "Inspector move ended";
    $("#grantTask").replaceChildren(...(ended ? [taskLink(ended.task_id)] : []));
  }
  if (ended?.reason !== state?.last_grant_end?.reason) {
    $("#grantReason").textContent = ended ? grantReason(ended.reason) : "";
  }
  if (!first && !next.fault && next.motion_error && next.motion_error !== state.motion_error) toast(pretty(next.motion_error), true);
  const grantChanged = !$("#offline").hidden || state?.team_task_id !== next.team_task_id;
  state = next;
  $("#offline").hidden = true;
  if (grantChanged) showTaskProgress();
  $("#fault").hidden = !state.fault;
  $("#mode").classList.toggle("fault", !!state.fault);
  if (faultChanged) $("#faultReason").textContent = pretty(state.fault);
  if (newFault) {
    expandView(null,$("#stop"));
    if (modal.open) modal.close();
    window.scrollTo(0,0);
  }
  const ai = state.mode === "ai";
  const control = state.inspector_active ? "Inspector move" : "AI control active";
  $("#mode").textContent = state.transitioning ? "Checking arm…" : state.fault ? "Motion locked" :
    !state.connected ? "Arm offline" : state.joint_test?.status === "running" ? "Joint test running" :
    state.gripper_calibration ? "Calibrating gripper" : ai ? control : "Manual mode";
  $("#mode").classList.toggle("active",ai);
  $("#grantControls").hidden = !state.team_task_id;
  $("#model").textContent = state.simulated ? "Simulation" : "Follower";
  badge("#robotStatus", state.fault ? "Arm fault" : state.connected ? "Arm connected" : "Arm offline",state.connected && !state.fault);
  const tunnel = state.tunnel;
  badge("#tunnelStatus", tunnel.stopping ? "Tunnel closing" : tunnel.starting ? "Tunnel starting" :
    tunnel.url ? "Tunnel active" : tunnel.error ? "Tunnel failed" : "Tunnel off", !!tunnel.url);
  if (state.fault) {
    $("#faultHelp").textContent = motorsPowered(state) ?
      "Motion locked. Motors may still be powered. Once stationary, support the arm before disconnecting." :
      "Motion locked. Support the arm and disconnect. Inspect the arm before reconnecting.";
    $("#stale").hidden = !state.readings_stale;
    if ($("#toast").textContent === state.fault) $("#toast").hidden = true;
  }
  for (const [name, info] of Object.entries(state.joints)) {
    if (!rows.has(name)) rows.set(name,buildRow(name,info));
    rows.get(name)(info, resetControls);
  }
  showCamera(state, sourceChanged);
  updateFollower(state, stop);
  if (first && location.hash === "#setup") armSetup();
  updateTeam(state);
  updateBoard(state).then(changed => { if (changed) showTaskProgress(); });
  if (!$("#inspector").hidden) updateInspector(state);
  // The first pose and connection labels can change the canvas height
  if (changed) redraw();
  if (first && location.hash === "#organization") organizationPage();
  const warning = $("#historyWarning");
  warning.hidden = !state.history_warning;
  if (warning.textContent !== (state.history_warning || "")) warning.textContent = state.history_warning || "";
  if (location.hash === "#activity" || location.hash === "#inspector/events") act(refreshEvents);
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && isLive()) socket.send("state");
});

function connect() {
  const ws = new WebSocket("ws://" + location.host + "/live");
  socket = ws;
  let timer;
  ws.onopen = () => {
    ws.send("state");
    timer = setInterval(() => {
      if (ws.readyState === WebSocket.OPEN) ws.send("state");
    }, 250);
  };
  ws.onmessage = event => render(JSON.parse(event.data));
  ws.onclose = () => {
    clearInterval(timer);
    if (modal.open && ($(".move-preview") || $("#modalActions .primary"))) modal.close();
    $("#offline").hidden = false;
    showTaskProgress();
    updateCaptureButton();
    renderSetup();
    updateInspector(null);
    $("#mode").classList.remove("active", "fault");
    $("#mode").textContent = "Dashboard offline";
    $("#grantControls").hidden = true;
    for (const row of document.querySelectorAll(".axis.moving")) row.classList.remove("moving");
    $("#viewLabel").textContent = "Last known pose";
    badge("#cameraStatus", "Camera offline", false);
    $("#preview").hidden = true;
    $("#preview").removeAttribute("src");
    previewBusy = false;
    $("#cameraHint").hidden = false;
    $("#cameraHintText").textContent = "Preview paused. Reconnecting to the dashboard…";
    $("#resume").hidden = true;
    if ($("#cameraPanel.expanded")) expandView(null,source);
    redraw();
    for (const widget of document.querySelectorAll(".axis input,.axis button,#motors,#recover,#send,#testChoice,#runTest,#connect,#openPreview,[data-calibrate],#motorTuning :is(button,input,select)")) widget.disabled = true;
    setTimeout(connect,1500);
  };
}
connect();
