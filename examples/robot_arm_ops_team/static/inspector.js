import { chooseTask } from "./tasks.js";
import { $, act, api, busy, button, confirmAction, el, photoButton, pretty, showAttachment, stamp, toast } from "./ui.js";
import { orientationSummary, unitSuffix } from "./follower.js";

const picker = $("#inspectorTool"), run = $("#runTool"), fields = $("#inspectorArgs");
const {joint, target, detect, state_revision: revision} = fields.elements;
const group = $("#inspectorGroup");
let state, tools, pending, plan, receipt;

function selectGroup(tool) {
  group.hidden = !tool?.inputSchema.properties.targets;
  if (group.hidden || group.children.length) return;
  for (const name of tool.inputSchema.properties.targets.propertyNames.enum) {
    const label = el("label", pretty(name) + (name === "gripper" ? " (%)" : " (°)"));
    const input = el("input");
    Object.assign(input, {name, type:"number", step:"any"});
    label.append(input, el("small"));
    group.append(label);
  }
  group.append(el("p", "", "muted"));
  group.oninput = () => { plan = null; render(); };
}

function groupTargets() {
  return Object.fromEntries([...group.elements].filter(input => input.value).map(input => [input.name, input.valueAsNumber]));
}

function selectTool() {
  detect.checked = false;
  const tool = tools.find(item => item.name === picker.value);
  const props = tool?.inputSchema.properties;
  $("#toolDescription").textContent = tool?.description || "The local tool list is unavailable.";
  $("#toolSchema").hidden = !tool;
  $("#toolSchema pre").textContent = tool ? JSON.stringify({inputSchema:tool.inputSchema, outputSchema:tool.outputSchema}, null, 2) : "";
  selectGroup(picker.value === "move_joint_group" ? tools.find(item => item.name === "preview_joint_group") : tool);
  fields.disabled = fields.hidden = !props?.joint;
  if (!fields.hidden) {
    if (!joint.options.length) joint.replaceChildren(...props.joint.enum.map(name => new Option(pretty(name),name)));
    joint.title = props.joint.description;
    target.title = props.target.description;
    revision.title = props.state_revision.description;
    $("#revisionHint").textContent = "Updated live. Preview again after any pose change.";
  }
  render();
}

function blockedReason(name) {
  if (name === "stop_motion") return "";
  if (!state) return "Reconnect the dashboard first.";
  if (name === "get_robot_state") return "";
  if (name === "get_joint_group") {
    if (!receipt) return "Preview a move in this inspector first.";
    return receipt.launch === state.arm_context.launch_id ? "" : "Server restarted. Previous result unknown. Never replay a lost move.";
  }
  if (state.moving || state.transitioning) return "Wait for the arm to settle.";
  if (name === "capture_view") {
    if (!state.camera.connected) return "Connect a camera on Robot Control first.";
    if (!state.settings.has_owner_key || !state.settings.organization_id || state.organization_disconnected)
      return "Connect a Prompt Functions organization in Setup to upload a photo.";
    return "";
  }
  if (!state.connected || state.fault || state.readings_stale) return "Check the arm connection and readings on Robot Control.";
  if (state.gripper_contact.contact_latched) {
    if (name === "preview_joint_move" && joint.value === "gripper" && target.valueAsNumber < state.joints.gripper.position)
      return "Contact recorded. Further closing is locked.";
    if (!group.hidden && (!state.simulated || "gripper" in groupTargets()))
      return "Contact recorded. This group requires an empty gripper.";
  }
  if (name === "preview_joint_move") return "";
  if (name === "preview_joint_group") return Object.keys(groupTargets()).length < 2 ? "Enter at least two targets." : "";
  if (state.team_task_id) return "Revoke control before requesting a manual move.";
  const preview = name === "move_joint" ? "preview_joint_move" : "preview_joint_group";
  if (!plan?.move_id || !!plan.targets !== (name === "move_joint_group"))
    return "Run " + preview + " at the current pose first.";
  if (plan.state_revision !== state.state_revision)
    return "The arm state changed. Run " + preview + " again.";
  if (state.inspector_active) return "Wait for the inspector move to finish.";
  if (!state.engaged || state.mode !== "manual") return "Connect the arm in Robot Control to enable movement.";
  return "";
}

function renderContact() {
  const shown = picker.value === "preview_joint_move" && joint.value === "gripper";
  $("#contactOption").hidden = !shown;
  if (!shown || !state) return;
  const {ready, reason, contact_latched, min_position, max_position} = state.gripper_contact;
  const start = state.joints.gripper.position;
  const end = target.valueAsNumber;
  const allowed = ready && !contact_latched && start <= max_position && end >= min_position && end < start && (!state.simulated || start > 30);
  detect.disabled = !allowed || !!pending || !!blockedReason("preview_joint_move");
  $("#contactHint").textContent = contact_latched ? "Contact recorded. Verify release by opening before closing again." :
    !ready ? reason + " See Setup → SO-101 follower → Gripper feedback." :
    state.simulated ? "Close from above 30% to below it to meet a virtual object. Use a target of at least 1%." :
    `For closing moves within ${min_position}–${max_position}%. Stops at suspected contact. Verify the object visually.`;
}

function render() {
  const name = picker.value;
  const moving = name === "move_joint" || name === "move_joint_group";
  group.disabled = group.hidden || !!pending;
  fields.disabled = fields.hidden || !!pending;
  if (!group.hidden && state) {
    for (const input of group.elements) {
      const {min, max, position} = state.joints[input.name];
      Object.assign(input, {min, max, readOnly:moving, placeholder:moving || !state.simulated ? "Hold" : position ?? "—"});
      const reading = input.nextElementSibling;
      reading.hidden = state.simulated || position == null;
      reading.textContent = "Current " + position + "°";
    }
    group.lastElementChild.textContent = moving ? "Reviewed targets are locked. Return to preview_joint_group to edit." :
      state.simulated ? "Leave a joint blank to hold its position. Gripper positioning requires empty jaws." :
        "Use absolute angles. Blank joints and the gripper hold position.";
  }
  renderContact();
  $("#refreshTools").hidden = !!tools?.length || !!pending || !state;
  $("#refreshTools").disabled = !state || !!pending;
  picker.disabled = !tools?.length || pending?.method === "tools/list";
  const blocked = name && blockedReason(name);
  const running = pending && (name !== "stop_motion" || pending.params.name === name);
  run.disabled = !name || !!blocked || !!running || (!fields.hidden && detect.checked && detect.disabled);
  busy($("#refreshTools"), pending?.method === "tools/list");
  busy(run, running && pending.method === "tools/call");
  const label = running ? "Running…" : moving ? "Review move" : name === "capture_view" ? "Review upload" :
    name === "stop_motion" ? "Stop motion" : "Run tool";
  if (run.textContent !== label) run.textContent = label;
  const hint = $("#toolHint");
  hint.textContent = blocked || (name === "move_joint" ?
    pretty(plan.joint) + " → " + plan.target + unitSuffix(plan.unit) + (plan.contact_mode === "detect" ? " · Detect contact" : "") + " · Preview locked" :
    moving ? "Review the target before authorizing one move." :
    name === "capture_view" ? "Uploads a real photo, including during simulation." :
    name === "get_joint_group" ? "Read only · Last move " + receipt.move_id.slice(0,8) + ". Checking never authorizes movement." :
    name === "stop_motion" ? "Requests a hold and ends the active motion grant." : "Runs locally without a tunnel or an AI employee.");
  hint.className = blocked ? "warning" : "muted";
  if (fields.hidden || !state) return;
  const info = state.joints[joint.value];
  const unit = unitSuffix(info.unit);
  $("#targetLabel").textContent = "Absolute target (" + unit + ")";
  $("#targetRange").textContent = info.position == null ? "Current position unavailable." :
    `Current ${info.position}${unit} · Range ${info.min}${unit} to ${info.max}${unit}`;
  target.min = moving ? info.min : "";
  target.max = moving ? info.max : "";
  revision.value = state.state_revision;
}

function resultSummary(result, lookup) {
  if (result.tools) return `${result.tools.length} tools available. Select a tool to inspect its arguments and run it.`;
  const content = result.structuredContent;
  const data = lookup && content?.results?.gripper?.contact ? content.results.gripper : content;
  if (data?.move_id && data.status) {
    if (data.status === "previewed" && lookup) return "Preview only · No confirmed movement. A lookup cannot authorize a move.";
    if (data.status === "rejected") return "Rejected · No movement commanded. Review the current pose.";
    if (data.status === "unverified") return "Movement unconfirmed. Check the arm and All events in Server Inspector. Never replay this move.";
    if (data.status === "previewed") return "Simultaneous preview · Review the tip and link estimates below. Select move_joint_group to confirm the same targets.";
    if (data.results) return "Settled · " + Object.entries(data.results).map(([name, info]) =>
      pretty(name) + " " + info.position + unitSuffix(info.unit)).join(" · ");
    return pretty(data.status) + " · Check the current state before planning again.";
  }
  if (data?.rejection_reason) return data.rejection_reason;
  if (data?.predicted_gripper_displacement_mm) {
    const {x, y, z} = data.predicted_gripper_displacement_mm;
    return [`Estimated gripper shift · X ${x} mm · Y ${y} mm · Z ${z} mm.`, orientationSummary(data), data.motion_warning, data.move_id && "Select move_joint to review this target."].filter(Boolean).join(" ");
  }
  if (data?.outcome === "contact_detected") {
    return `Contact detected at ${data.contact.position}% · Position held at ${data.position}%. Verify the object visually. Holding force and retention are unconfirmed.`;
  }
  if (data?.error_counts != null) {
    const unit = unitSuffix(data.unit);
    return `${pretty(data.joint)} · Target ${data.target}${unit} · Measured ${data.position}${unit} · Error ${data.error_counts} counts`;
  }
  if (data?.attachments) return "Uploaded a fresh capture to Prompt Functions. View it on Robot Control.";
  return "";
}

function showExchange(status, message, exchange) {
  const badge = $("#rpcStatus");
  badge.textContent = status;
  badge.className = "tag " + ({Contact:"waiting", Success:"success", Settled:"success", Error:"error", Rejected:"error", Unverified:"waiting", Moving:"waiting"}[status] ?? "");
  $("#rpcTiming").textContent = exchange ? exchange.elapsed_ms + " ms" : "";
  $("#rpcMessage").textContent = message;
  $("#rpcMessage").className = status === "Error" ? "warning" : "muted";
  for (const part of ["Request", "Response"]) {
    const box = $("#rpc" + part);
    box.textContent = exchange ? JSON.stringify(exchange[part.toLowerCase()], null, 2) : "";
    box.scrollTo(0,0);
    $("#copy" + part).disabled = !exchange;
  }
}

async function inspect(command) {
  const name = command.params.name;
  if (["preview_joint_move","preview_joint_group","move_joint","move_joint_group"].includes(name)) plan = null;
  pending = command;
  render();
  $("#rpcMethod").textContent = command.method + (command.params.name ? " · " + command.params.name : "");
  showExchange("Running…", "Waiting for the local server.");
  try {
    const exchange = await api("inspector", command);
    if (pending !== command) return;
    const {result, error} = exchange.response;
    const failure = error?.message || (result?.isError && (result.content[0]?.text || "Tool failed. Check All events in Server Inspector."));
    if (failure) return showExchange("Error", failure, exchange);
    if (result.tools) {
      const previous = picker.value;
      tools = result.tools;
      picker.replaceChildren(...tools.map(tool => new Option(tool.name,tool.name)));
      if (tools.some(tool => tool.name === previous)) picker.value = previous;
      selectTool();
    }
    // A read can recover the result, but only a fresh preview enables a commit
    if (["preview_joint_move","preview_joint_group"].includes(name) && result.structuredContent?.move_id) {
      plan = result.structuredContent;
      receipt = {move_id:plan.move_id, launch:state.arm_context.launch_id};
    }
    const data = result.structuredContent;
    const lookup = name === "get_joint_group";
    const contact = data?.outcome === "contact_detected" || data?.results?.gripper?.contact;
    const status = data?.rejection_reason ? "Rejected" : contact ? "Contact" : lookup ? pretty(data.status) : "Success";
    showExchange(status, resultSummary(result,lookup), exchange);
  } catch (error) {
    if (pending === command) showExchange("Error", error.message);
  } finally {
    if (pending === command) {
      pending = null;
      render();
    }
  }
}

function reviewGroup(targets) {
  const box = el("div", undefined, "move-preview");
  const table = el("table");
  const head = table.createTHead().insertRow();
  for (const title of ["Joint", "Current", "Target"]) head.append(el("th", title));
  const body = table.createTBody();
  for (const [name, angle] of Object.entries(targets)) {
    body.insertRow().append(el("th", pretty(name)), el("td", state.joints[name].position + "°"), el("td", angle + "°"));
  }
  const {max_tip_displacement_mm:tips, max_link_displacement_mm:links} = plan.preview;
  box.append(el("strong", "Physical arm · One coordinated move at reduced speed"), table,
    el("p", `Estimated peak offsets · Fixed tip ${tips.fixed_tip} mm · Moving tip ${tips.moving_tip} mm · Largest link offset ${Math.max(0, ...Object.values(links))} mm`, "muted"),
    el("p", "The gripper holds position. Keep the jaws empty and check the entire path. No collision check. Stay within reach of the power cutoff.", "warning"));
  return box;
}

$("#inspectorForm").onsubmit = event => {
  event.preventDefault();
  if (run.disabled) return;
  const name = picker.value;
  const combined = name === "move_joint_group";
  const move = name === "move_joint" || combined;
  const args = {};
  if (name === "get_joint_group") args.move_id = receipt.move_id;
  if (move) args.move_id = plan.move_id;
  if (name === "preview_joint_group") Object.assign(args, {targets:groupTargets(), state_revision:state.state_revision});
  if (name === "preview_joint_move") {
    Object.assign(args, {joint:joint.value, target:target.valueAsNumber, state_revision:revision.valueAsNumber});
    if (detect.checked) args.contact_mode = "detect";
  }
  const call = {method:"tools/call", params:{name, arguments:args}};
  if (!move && name !== "capture_view") return inspect(call);
  const mode = state.simulated ? "Simulation" : "Physical arm";
  const organization = state.settings.organization_id, source = state.camera.source;
  const info = state.joints[plan?.joint];
  const unit = unitSuffix(info?.unit);
  const contact = plan?.joint !== "gripper" ? "" : plan.contact_mode === "detect" ?
    " Detect contact is on. The jaws may stop early. Verify the result visually." : " Position only. Keep the jaws empty.";
  const summary = combined && Object.entries(plan.targets).map(([name, value]) =>
    pretty(name) + " to " + value + unitSuffix(state.joints[name].unit)).join(" · ");
  confirmAction(combined ? "Move joints together?" : move ? "Move one joint?" : "Upload workspace photo?", combined ?
    (state.simulated ? `Simulation · ${summary}. This confirms one synchronized move. No collision check.` : reviewGroup(plan.targets)) : move ?
    `${mode} · ${pretty(plan.joint)} from ${info.position}${unit} to ${plan.target}${unit}.${contact} This authorizes one move. Keep the path clear and watch the arm.` :
    `${mode} · Capture a fresh photo from the ${source === "phone" ? "phone" : "computer"} camera and upload it to ${state.organization_name || "your connected organization"} in Prompt Functions.`,
    move ? "Move once" : "Capture and upload", () => {
      const changed = move ? plan?.move_id !== args.move_id || state?.state_revision !== plan.state_revision :
        organization !== state.settings.organization_id || source !== state.camera.source;
      if (blockedReason(name) || changed)
        throw new Error("Setup or arm state changed. Review the request again.");
      if (!move) Object.assign(call, {organization_id:organization, camera_source:source});
      detect.checked = false;
      return inspect({...call, confirmed:true});
    });
};

picker.onchange = selectTool;
joint.onchange = () => { plan = null; target.value = ""; detect.checked = false; render(); };
target.oninput = () => { plan = null; detect.checked = false; render(); };
detect.onchange = () => { plan = null; };
function resetContact() {
  if (detect.checked) target.value = "";
  detect.checked = false;
}
window.addEventListener("hashchange", resetContact);
$("#refreshTools").onclick = () => inspect({method:"tools/list", params:{}});
for (const part of ["Request", "Response"]) {
  $("#copy" + part).onclick = () => act(async () => {
    await navigator.clipboard.writeText($("#rpc" + part).textContent);
    toast(part + " copied.");
  });
}

let organization, archiveVersion, archiveRequest, nextPage;
const pages = [null];

function size(bytes) {
  if (bytes < 1024) return bytes + " B";
  return bytes < 1048576 ? Math.ceil(bytes / 1024) + " KB" : (bytes / 1048576).toFixed(1) + " MB";
}

function displayHistory(data) {
  const counts = {Tasks:data.tasks, Events:data.counts.events, "Task messages":data.counts.messages, Captures:data.counts.photos};
  $("#recordCounts").replaceChildren(...Object.entries(counts).map(([name,count]) => {
    const cell = el("div");
    cell.append(el("dt",name), el("dd",count.toLocaleString()));
    return cell;
  }));
  const files = {"history.sqlite3":"Captures, events and messages", "tasks.sqlite3":"Task Board", ".config":"Settings", ".tunnel":"HTTPS tunnel"};
  $("#localFiles").replaceChildren(...Object.entries(data.files).map(([name,bytes]) => {
    const row = el("div"), label = el("dt",files[name]);
    label.append(el("code",name));
    row.append(label,el("dd",size(bytes)));
    return row;
  }));
  const gallery = $("#savedPhotos");
  const images = data.photos.map(photo => ({photo, name:"Workspace capture", key:photo.key, context:photo}));
  gallery.replaceChildren(...images.map(file => {
    const {photo} = file;
    const card = el("div");
    const thumb = photoButton(photo, () => showAttachment(file,images));
    thumb.title = stamp(Date.parse(photo.captured_at)/1000);
    card.append(thumb, el("time",new Date(photo.captured_at).toLocaleDateString([], {month:"short",day:"numeric",year:"numeric"})));
    if (photo.task_id) card.append(button("View task ↗",() => {
      location.hash = "#activity";
      chooseTask(photo.task_id);
    },"flat"));
    return card;
  }));
  if (!images.length) gallery.append(el("p","Use Capture on Robot Control to save a workspace photo.","empty"));
  $("#archiveCount").textContent = data.counts.photos.toLocaleString() + " saved";
  nextPage = data.next;
  $("#archivePages").hidden = !nextPage && pages.length === 1;
  $("#newerPhotos").disabled = pages.length === 1;
  $("#olderPhotos").disabled = !nextPage;
  $("#photoPage").textContent = "Page " + pages.length;
}

async function loadHistory() {
  if (!state || $("#localData").hidden || archiveRequest) return;
  const before = pages.at(-1);
  const version = [before,state.activity_id,state.task_board_version,state.history_revision].join("/");
  if (archiveVersion === version) return;
  archiveVersion = version;
  $("#storageScope").textContent = state.organization_disconnected || !state.settings.organization_id ?
    "Saved without an organization." : "Saved for " + (state.organization_name || "the selected organization") + ".";
  const request = archiveRequest = api("history" + (before ? "?before=" + before : ""));
  try {
    const data = await request;
    if (archiveRequest === request) displayHistory(data);
  } catch (error) {
    if (archiveRequest !== request) return;
    $("#archivePages").hidden = true;
    $("#savedPhotos").replaceChildren(el("p",error.message,"warning"), button("Retry",() => {
      archiveVersion = null;
      loadHistory();
    }));
  } finally {
    if (archiveRequest === request) archiveRequest = null;
  }
}

$("#newerPhotos").onclick = () => { if (!archiveRequest) { pages.pop(); loadHistory(); } };
$("#olderPhotos").onclick = () => { if (!archiveRequest) { pages.push(nextPage); loadHistory(); } };
export function showInspector(current) {
  const links = [...$("#inspectorViews").children];
  const selected = links.find(link => link.hash === location.hash) ?? links[0];
  for (const link of links) {
    document.getElementById(link.getAttribute("aria-controls")).hidden = link !== selected;
    if (link === selected) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  archiveVersion = null;
  updateInspector(current);
}

export function updateInspector(current) {
  const scope = current && [current.settings.organization_id,current.organization_disconnected].join("/");
  if (current && organization !== scope) {
    organization = scope;
    archiveVersion = archiveRequest = receipt = pending = plan = null;
    pages.length = 1;
    for (const id of ["storageScope","savedPhotos","recordCounts","localFiles","archiveCount","rpcMethod"]) $("#" + id).replaceChildren();
    $("#archivePages").hidden = true;
    showExchange("Ready","");
    if (!tools?.length) tools = null;
  }
  if (state?.state_revision !== current?.state_revision) resetContact();
  if (!current || state?.arm_context.launch_id !== current.arm_context.launch_id || state?.group_mode !== current.group_mode) {
    archiveRequest = archiveVersion = tools = pending = plan = null;
    if (current) pages.length = 1;
    group.hidden = true;
    group.replaceChildren();
  }
  state = current;
  if ($("#inspector").hidden) return;
  $("#inspectorMode").textContent = !state ? "Offline" : state.simulated ? "Simulation" : "Physical arm";
  if (!$("#localData").hidden) return loadHistory();
  if ($("#toolPanel").hidden) return;
  if (state && !tools) {
    tools = [];
    inspect({method:"tools/list", params:{}});
  } else render();
}
