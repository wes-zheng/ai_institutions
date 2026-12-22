import { $, act, api, busy, button, captureLabel, confirmAction, dialog, el, icon, markdown, missingCapture, photoButton, pretty, showAttachment, stamp, toast } from "./ui.js";
import { chooseTask, selectedTicket, setTaskTeam } from "./tasks.js";
import { renderDiagrams } from "./diagrams.js";

let state, team, lastChecks, lastLive, selection, attached, verifying, checkedEndpoint, controlInbox, employeeInbox;
const recipient = $("#recipient");
const messagePlaceholder = $("#request").placeholder;
const allowMotion = $("#allowMotion");
let draftContext;
const drafts = new Map();
const tracked = new Map();
let employeeNames, loadingNames;
let specialist = "";
const managerId = () => team?.manager_id || state?.manager_id;
const recipientId = () => specialist || managerId();
let connectionRevision = 0;
let credits, checkingBalance, nextBalanceRefresh = 0;
const form = $("#settings");
const pending = new Set(["sent", "delivered"]);
let repairing = false;
const composerBusy = (id = managerId()) => pending.has(tracked.get(id)?.message_status) || !!verifying || sending || !!repairing;
const requestsMotion = () => !specialist && allowMotion.checked;
const access = () => state?.settings.has_owner_key && state.settings.organization_id && !state.organization_disconnected;

function setView(name) {
  employeeInbox = null;
  $("#orgName").textContent = name || "AI Organization";
  $("#roster").replaceChildren();
  $("#books").replaceChildren();
  $("#reader").replaceChildren(el("p", access() ? "Verify the connection in Setup to load your team." : "Connect your organization in Setup to view its employees and playbooks.","muted"));
}

function resetTeam() {
  team = null;
  renderRecipients();
  selection = null;
  lastChecks = null;
  setView();
}

function changeOrganization(config, previousId) {
  const managerText = specialist ? drafts.get("")?.text : $("#request").value;
  const managerPhoto = specialist ? drafts.get("")?.attached : attached;
  const keepDraft = !sending && config.has_owner_key && config.organization_id === previousId && managerText;
  connectionRevision++;
  credits = undefined;
  nextBalanceRefresh = 0;
  setFields(config);
  specialist = "";
  drafts.clear();
  draftContext = keepDraft ? "changed" : undefined;
  if (!keepDraft) allowMotion.checked = true;
  tracked.clear();
  resetTeam();
  verifying = checkedEndpoint = null;
  nextInboxRefresh = 0;
  controlInbox = null;
  employeeNames = loadingNames = null;
  $("#controlInbox").replaceChildren();
  busy($("#refreshInbox"),false);
  $("#refreshInbox").disabled = false;
  $("#refreshInbox span:last-child").textContent = "Load inbox";
  $("#refreshInbox").hidden = false;
  $("#trackingError").hidden = true;
  $("#progress").textContent = "";
  $("#request").value = keepDraft ? managerText : "";
  attach(keepDraft ? managerPhoto : null);
  if ($("#modal").open) $("#modal").close();
}

function check(ok, title, detail, label, action, available = true) {
  const row = el("div", undefined, "check");
  const desc = el("div");
  desc.append(el("h3", title), el("p", detail, "muted"));
  const marker = icon(ok ? "check" : "wait");
  marker.removeAttribute("aria-hidden");
  marker.setAttribute("role", "img");
  marker.setAttribute("aria-label", ok ? "Ready" : "Pending");
  if (ok) marker.classList.add("on");
  row.append(marker, desc);
  if (team && !ok && action) {
    const b = button(label, () => reviewSetup(action, label));
    b.disabled = !available;
    busy(b, repairing === action);
    row.append(b);
  }
  return row;
}

const providers = [...document.querySelectorAll("#providers input")];
const selected = () => $("#providers :checked")?.value;
let installed;

export function checkProviders() {
  return act(async () => {
    const {available, install} = await api("tunnel-providers");
    installed = available;
    for (const [name, selector] of [["cloudflare","#installCloudflare"], ["hostc","#installHostc"]]) {
      const item = $(selector);
      item.hidden = installed[name];
      item.querySelector("a").href = install[name].url;
      item.querySelector(".row").hidden = !install[name].command;
      item.querySelector("code").textContent = install[name].command;
    }
    $("#checkProviders").hidden = $("#installs").hidden = installed.cloudflare && installed.hostc;
    renderTunnel();
  }, $("#checkProviders"));
}

function renderTunnel() {
  if (!state) return;
  const {url, starting, stopping, provider, error, diagnostics} = state.tunnel;
  const running = !!url || starting || stopping;
  const choice = running ? provider :
    [selected(), provider, ...providers.map(input => input.value)].find(name => installed?.[name]);
  for (const input of providers) {
    const available = installed?.[input.value];
    input.checked = input.value === choice;
    input.disabled = running || !available;
    const status = input.nextElementSibling;
    if (url && input.checked) status.textContent = available === false ? "Active · install for new tunnels" : "Active";
    else status.textContent = available === undefined ? "Checking…" : available ? "Available" :
      input.value === "hostc" ? "Needs Node 22.1+ and npx" : "Needs cloudflared";
    status.classList.toggle("missing", available === false);
  }
  $("#tunnel").disabled = stopping || (!running && !choice);
  $("#tunnel").classList.toggle("primary", !running);
  $("#tunnel").textContent = stopping ? "Stopping…" : url ? "Stop tunnel" : starting ? "Cancel connection" : "Start tunnel";
  $("#hostname").hidden = !url;
  $("#hostname code").textContent = url;
  const current = !choice || choice === provider;
  const issue = current && error;
  const badge = $("#tunnelBadge");
  badge.textContent = stopping ? "Stopping" : starting ? "Starting" : url ? "Connected" : issue ? "Check link" : "Off";
  badge.className = "tag" + (issue ? " error" : url ? " on" : "");
  $("#tunnelHint").className = issue ? "warning" : "muted";
  $("#tunnelHint").textContent = issue || (stopping ? "Closing the connection…" : starting ? "Requesting a temporary address…" :
    url ? "This link reconnects automatically on restart." :
    choice === "hostc" ? "Starting downloads and runs hostc via npx. No hostc account needed." :
    choice ? "No Cloudflare account needed." : "");
  $("#network").textContent = current && diagnostics.join("\n") || "No connection warnings.";
}

$("#providers").onchange = renderTunnel;
$("#checkProviders").onclick = checkProviders;
$("#tunnel").onclick = event => act(() => state.tunnel.url || state.tunnel.starting ?
  api("stop-tunnel", {}) : api("start-tunnel", {provider:selected()}), event.currentTarget);
for (const row of document.querySelectorAll("#hostname, #installs .row")) {
  row.querySelector("button").onclick = () => act(async () => {
    await navigator.clipboard.writeText(row.querySelector("code").textContent);
    toast(row.id === "hostname" ? "Hostname copied." : "Install command copied.");
  });
}

function employeeCheck(canRepair, canStaff) {
  const title = "Specialist roles and tools";
  if (!team) return check(false, title, "Check the manipulation, spatial perception and learning assignments.");
  const gaps = [
    team.missing_roles.length && "Missing · " + team.missing_roles.map(pretty).join(", "),
    team.duplicate_roles.length && "Duplicates · " + team.duplicate_roles.map(pretty).join(", ")
  ].filter(Boolean);
  const extra = team.unassigned_robot.length && "Robot access outside the team · " + team.unassigned_robot.join(", ");
  if (gaps.length) {
    if (extra) gaps.push(extra);
    if (!canStaff) gaps.push("Connect the manager’s tools and check the robotics playbooks before staffing.");
    return check(false, title, gaps.join("\n"), "Ask manager to staff", "staff", canRepair && canStaff);
  }
  const specialists = team.employees.filter(e => e.specialty);
  const list = match => specialists.filter(match).map(e => pretty(e.specialty)).join(", ");
  const missing = list(e => e.robot === "missing");
  const stale = list(e => e.robot === "stale");
  const python = list(e => e.python === "missing");
  const custom = list(e => e.python === "custom");
  const differences = [missing && "Robot MCP missing · " + missing,
    stale && "Review robot access · " + stale, extra, python && "Python missing · " + python].filter(Boolean);
  if (custom) {
    differences.push("Custom Python setup · " + custom,
      "In Prompt Functions, set one code interpreter with an automatic container for each affected specialist. Then verify setup again.");
    return check(false, title, differences.join("\n"));
  }
  if (!differences.length) {
    const row = check(true, title, "Three specialists assigned with the required tools.");
    const roster = el("dl",undefined,"assignments");
    for (const person of specialists) {
      roster.append(el("dt",pretty(person.specialty)),el("dd",person.name));
    }
    row.querySelector("div").append(roster);
    return row;
  }
  return check(false, title, differences.join("\n"),
    stale || extra ? "Reconnect organization" : "Connect specialist tools", stale || extra ? "reconnect" : "configure", canRepair);
}

function renderLiveChecks(online, url) {
  const {connected, simulated, fault, engaged, transitioning, readings_stale, camera, tunnel} = state;
  const {gripper_contact:contact, gripper_calibration:phase, mode} = state;
  const paused = state.organization_disconnected;
  const signature = JSON.stringify([online, url, paused, tunnel.starting, tunnel.stopping, camera,
    connected, simulated, fault, engaged, transitioning, readings_stale, mode, contact, phase]);
  if (lastLive === signature) return;
  lastLive = signature;
  const offline = "Waiting for the dashboard to reconnect.";
  const follower = online && connected && !fault && !readings_stale;
  const motors = follower && engaged && !transitioning;
  const gripper = check(follower && contact.ready && !contact.contact_latched && !phase, "Gripper contact",
    !online ? offline : !follower ? "Waiting for fresh follower readings." :
    contact.contact_latched ? "Contact recorded. Further closing is locked until a measured opening." :
    phase ? phase + " · Keep the jaws clear." : simulated ? "Simulation uses a virtual object at 30%." :
    !contact.protection_verified ? contact.reason :
    contact.ready ? `Calibrated range · ${contact.min_position}–${contact.max_position}%` :
    mode !== "manual" ? "Switch to Manual mode to calibrate." :
    "Calibrate with empty jaws to detect resistance when closing.");
  gripper.append($("#liveChecks [data-calibrate]"));
  const live = online && camera.connected && (camera.source !== "phone" || !!url);
  const source = camera.source === "phone" ? "Phone camera" : "Computer camera";
  const feed = check(live, "Camera feed", !online ? offline : live ? source + " live." :
    !url ? "Use this computer or start a tunnel to connect a phone." :
    camera.source ? source + " waiting for frames. Select a camera to reconnect." : "Choose a camera for visual tasks.");
  const actions = $("#cameraActions");
  actions.hidden = !online;
  for (const choice of actions.elements) choice.hidden = choice.value ? live : !live;
  actions.querySelector('[value="phone"]').disabled = !url;
  feed.append(actions);
  $("#liveChecks").replaceChildren(
    check(follower, "Follower connection", !online ? offline : fault ? "Motion locked. Resolve the arm fault above." :
      !connected ? (simulated ? "Choose Start simulation." : "Choose Connect arm in SO-101 follower.") : readings_stale ? "Waiting for fresh motor readings." :
      simulated ? "Simulated SO-101 connected." : "SO-101 connected with fresh motor readings."),
    check(motors, "Motor engagement", !online ? offline : fault ? "Check motor status in SO-101 follower." :
      transitioning ? "Checking motors…" : !follower ? "Waiting for the follower connection." :
      engaged ? "All six motors engaged." : "Connect the arm in Setup."),
    gripper,
    check(!!url && !paused, "HTTPS tunnel", !online ? offline : url ?
      "Robot MCP" + (paused ? " (paused)" : "") + " · " + url + "/mcp\nPhone camera · " + url + "/camera" :
      tunnel.starting ? "Starting tunnel…" : tunnel.stopping ? "Stopping tunnel…" :
      "Choose Start tunnel to connect AI employees and the phone camera."),
    feed
  );
}

function playbookCheck(canRepair) {
  const title = "Robotics playbooks";
  if (!team) return check(false, title, "Check that each required guide is available.");
  if (team.missing_playbooks.length) return check(false, title, team.missing_playbooks.join("\n"), "Install missing", "install", canRepair);
  if (!team.policy_issues.length) return check(true, title, "All required guides are available.");
  const issues = team.policy_issues.map(i => i.name + " · " + pretty(i.status));
  issues.push("Resolve duplicate titles or check access in Prompt Functions, then verify again.");
  return check(false, title, issues.join("\n"));
}

function reviewTemplates() {
  const panel = el("div", undefined, "template-review");
  panel.append(el("p", "Choose which organization versions to replace. Expand a row to compare your text (−) with the example (+). Unchecked items and tools stay unchanged."));
  const changes = team.template_changes;
  if (changes.some(item => item.kind === "playbook")) {
    panel.append(el("p", "Playbooks keep the “## Local findings” section and everything below it.", "muted"));
  }
  for (const item of changes) {
    const row = el("div", undefined, "template-row");
    const select = el("input");
    select.type = "checkbox";
    select.value = item.id;
    select.setAttribute("aria-label", "Replace " + item.name);
    select.disabled = !item.changes?.length;
    const details = el("details");
    const summary = el("summary");
    summary.append(el("span", pretty(item.kind), "tag"), el("strong", item.name));
    details.append(summary, item.changes ? versionDiff(item.changes) : el("p", item.error, "warning"));
    details.open = changes.length === 1;
    row.append(select, details);
    panel.append(row);
  }
  return panel;
}

$("#compareTemplates").onclick = () => reviewSetup("update-templates", "Compare templates");

function renderTeamChecks(name, url, canRepair) {
  const manager = team?.employees.find(e => e.employee_id === team.manager_id);
  const managerReady = manager?.robot === "ready";
  const managerDetail = manager ? manager.name + " · " + (managerReady ? "Tools connected" : "Robot MCP " + manager.robot) :
    "Check the manager’s robot access.";
  const haveBooks = team && !team.missing_playbooks.length && !team.policy_issues.length;
  $("#teamChecks").replaceChildren(
    check(!!name, "Organization", name || (access() ? "Choose Verify setup to check team access." : "Connect an organization in Prompt Functions.")),
    playbookCheck(canRepair),
    check(managerReady, "Manager role and tools", managerDetail, "Connect manager tools", "bind", canRepair && !!manager && !!url),
    employeeCheck(canRepair && !!url, managerReady && haveBooks)
  );
  const custom = team?.employees.filter(e => e.functions.length) || [];
  $("#functionWarning").hidden = !custom.length;
  $("#functionWarning ul").replaceChildren(...custom.map(employee => {
    const item = el("li");
    item.append(el("strong",employee.name)," · ",el("code",employee.functions.join(", ")));
    return item;
  }));
  const changes = team?.template_changes || [];
  $("#templates").hidden = !changes.length;
  if (changes.length) {
    const summary = ["role","playbook"].map(kind => {
      const count = changes.filter(item => item.kind === kind).length;
      return count && count + " " + kind + (count === 1 ? "" : "s");
    }).filter(Boolean).join(" and ");
    $("#templateSummary").textContent = summary + (changes.length === 1 ? " differs." : " differ.") +
      (state.team_task_id ? " Compare after the active task ends." : " Keep your versions or choose replacements.");
    $("#compareTemplates").disabled = !canRepair || !team.review_id;
    busy($("#compareTemplates"), repairing === "update-templates");
  }
}

// Retain draft text, but never silently transfer motion consent to a different arm or task.
function motionContext() {
  return JSON.stringify([state.arm_context, state.settings.organization_id, state.team_task_id, state.last_grant_end?.task_id]);
}
$("#request").oninput = event => {
  if (specialist) return;
  if (!event.target.value) draftContext = undefined;
  else draftContext ??= motionContext();
  renderSetup();
};
allowMotion.onchange = () => {
  draftContext = $("#request").value ? motionContext() : undefined;
  renderSetup();
};

function renderComposer(online, ready) {
  const waiting = composerBusy(recipientId());
  const motion = requestsMotion();
  const missing = attached && !state.captures.some(p => p.id === attached.id);
  const stale = draftContext !== undefined && draftContext !== motionContext();
  if (stale) draftContext = "changed";
  $("#motionScope").textContent = !online ? "Access unknown" : motion ? "Grants AI control" : "";
  recipient.disabled = !online || sending || !!verifying;
  allowMotion.disabled = sending;
  $("#send").disabled = !online || !access() || waiting || missing || (motion && (!ready || stale));
  $("#attach").disabled = sending || (!attached && !state.captures.length);
  $("#attach").classList.toggle("warning", !!missing);
  const hint = $("#messageHint");
  let text;
  if (!online) text = "Waiting for the dashboard to reconnect.";
  else if (waiting) text = sending ? "Sending…" : verifying ? "Checking team…" : "Awaiting reply…";
  else if (missing) text = "Attached photo unavailable. Remove it or attach a new capture before sending.";
  else if (!motion) text = state.team_task_id ? "Message only. The current grant stays active." : "Message only. No motion authorized.";
  else if (stale) text = "Task changed or connection replaced. Review this draft. Uncheck Allow motion for text only, or recheck it to authorize.";
  else if (!ready) {
    const action = !state.connected ? (state.simulated ? "Start simulation" : "Connect the arm") : state.fault || state.readings_stale ? "Check arm readings" :
      state.moving || state.transitioning ? "Wait for the arm to stop" :
      team?.policy_issues.length ? "Review playbooks in Setup" : "Check Operation readiness in Setup";
    text = action + " or uncheck Allow motion to send text.";
  } else if (state.team_task_id) {
    text = "Follow-up for task " + state.team_task_id.slice(5,13) + ". Returns the next decision to the manager. Revoke control before a new task.";
  } else if (state.simulated) {
    text = "Simulation only. Sending starts a task and allows Manipulation to move the virtual arm.";
  } else {
    text = "Sending starts a task and allows Manipulation to move the arm.";
  }
  if (hint.textContent !== text) hint.textContent = text;
}

export function renderSetup() {
  if (!state) return;
  const {tunnel, camera, connected, engaged, mode, fault, moving, transitioning, readings_stale} = state;
  const online = $("#offline").hidden;
  const url = online && !tunnel.stopping && tunnel.url;
  const waiting = composerBusy();
  const hasAccess = access();
  const name = hasAccess && (team?.name || state.organization_name);
  const teamActive = !!state.team_task_id;
  const motorsReady = connected && engaged && !fault && !transitioning && !readings_stale;
  const localReady = !hasAccess && motorsReady && mode === "manual";
  const armReady = hasAccess && url && motorsReady && (mode === "manual" || teamActive);
  const ready = armReady && team?.ready && !moving && !waiting;
  renderComposer(online,ready);
  $("#verify").disabled = !online || !hasAccess || !!verifying || !!repairing || sending;
  busy($("#verify"), verifying);
  busy($("#refreshOrg"), verifying);
  $("#refreshOrg").disabled = !!verifying || !!repairing || sending;
  const status = !online ? "Offline" : mode === "ai" ? "Task active" : verifying ? "Checking…" : repairing ? "Updating…" : sending ? "Sending…" :
    waiting ? "Awaiting reply" : moving || transitioning ? "Arm busy" :
    (ready || localReady) && state.gripper_contact.contact_latched ? "Contact recorded" :
    localReady ? "Local controls ready" :
    !hasAccess && !fault && (!connected || !readings_stale) ? "Local setup" :
    team?.policy_issues.length ? "Review playbooks" :
    ready ? (camera.connected && state.gripper_contact.ready ? "Ready" : "Motion ready") : hasAccess && !team ? "Unchecked" : "Needs attention";
  const badge = $("#verification");
  if (badge.textContent !== status) badge.textContent = status;
  badge.classList.toggle("on", (ready || (teamActive && armReady) || localReady) && !state.gripper_contact.contact_latched);
  badge.classList.toggle("contact", status === "Contact recorded");
  renderLiveChecks(online, url);
  const canRepair = online && hasAccess && !waiting && mode !== "ai" && !moving && !transitioning;
  const signature = JSON.stringify([tunnel, canRepair, repairing, name, !!team, state.settings, state.model_providers, hasAccess, online]);
  if (lastChecks === signature) return;
  lastChecks = signature;
  $(".chat").hidden = !hasAccess;
  $("#billing").hidden = !name;
  $("#manageKeys").disabled = !canRepair;
  if (name) {
    renderBilling();
    if (credits === undefined) refreshBilling();
  } else $("#messageCost").textContent = "Employee messages may use credits.";
  $("#orgBadge").textContent = name ? "Connected" : hasAccess ? "Not verified" : "Not connected";
  $("#orgBadge").classList.toggle("on", !!name);
  $("#activeTeam").hidden = !name;
  $("#activeTeam").textContent = name ? "Connected to " + name : "";
  if (name && orgStep !== "connected" && !ownerKey.value && orgStep !== "create") {
    showSavedOrganization(name);
  }
  $("#refreshOrg [data-icon]").hidden = !hasAccess;
  $("#refreshOrg span:last-child").textContent = hasAccess ? "Refresh team" : "Connect organization";
  renderTunnel();
  renderTeamChecks(name, url, canRepair);
}

function renderBilling() {
  const active = state.model_providers;
  const exhausted = credits != null && credits <= 0;
  const amount = credits === undefined ? "Checking balance…" : credits === null ? "Balance unavailable" :
    credits.toLocaleString() + (credits === 1 ? " credit" : " credits") + (credits < 0 ? "" : " left");
  const balance = $("#balance");
  balance.parentElement.hidden = active.length > 0;
  balance.textContent = amount;
  $("#refreshCredits").hidden = credits !== null;
  balance.classList.toggle("warning", exhausted);
  $("#billingHint").textContent = active.length ?
    "Provider billing · " + active.join(" + ") :
    exhausted ? "Add an OpenAI or Anthropic key to keep messaging. Local controls are free." :
      "Messages use account credits. Add your own OpenAI or Anthropic key to track usage and costs directly.";
  $("#messageCost").textContent = active.length ? "Messages use your organization’s provider key." :
    amount + (exhausted ? " · Add a provider key in Setup." : " · Messages and follow-ups use credits.");
  const preview = $("#providerEditor .credit-preview");
  if (preview) preview.textContent = amount;
}

export async function refreshBilling() {
  if ($("#billing").hidden || checkingBalance === connectionRevision) return;
  const current = connectionRevision;
  checkingBalance = current;
  nextBalanceRefresh = performance.now() + 30_000;
  const refresh = $("#refreshCredits");
  refresh.disabled = true;
  busy(refresh, true);
  const result = await api("credits").catch(() => null);
  if (checkingBalance !== current) return;
  checkingBalance = null;
  refresh.disabled = false;
  busy(refresh, false);
  if (current !== connectionRevision) return;
  credits = result?.credits ?? null;
  renderBilling();
}

$("#refreshCredits").onclick = refreshBilling;

$("#manageKeys").onclick = () => {
  const {organization_id} = state.settings;
  const configured = state.model_providers;
  const panel = $("#providerForm").content.firstElementChild.cloneNode(true);
  panel.querySelector("strong").textContent = team?.name || state.organization_name;
  const preview = panel.querySelector(".billing-preview");
  const error = panel.querySelector(".warning");
  const fields = ["OpenAI", "Anthropic"].map(provider => {
    const row = $("#providerRow").content.firstElementChild.cloneNode(true);
    const label = row.querySelector("label");
    const key = row.querySelector('[type="password"]');
    const remove = row.querySelector('[type="checkbox"]');
    const saved = configured.includes(provider);
    key.id = label.htmlFor = provider.toLowerCase() + "_key";
    label.textContent = provider + " API key";
    remove.parentElement.hidden = !saved;
    remove.setAttribute("aria-label", "Remove " + provider + " key");
    panel.querySelector(".provider-fields").append(row);
    return {provider, key, remove, saved};
  });
  const save = button("Save changes", null, "primary");
  save.type = "submit";
  save.setAttribute("form", panel.id);
  const modal = dialog("Bring your own key (BYOK)", panel, [button("Cancel", () => modal.close()), save]);
  modal.addEventListener("close", () => panel.reset(), {once:true});
  panel.oninput = () => {
    error.hidden = true;
    const active = [];
    let changed = false;
    for (const {provider, key, remove, saved} of fields) {
      key.disabled = remove.checked;
      key.placeholder = remove.checked ? "Remove on save" : saved ? "Saved · Paste a new key to replace" : "Paste a key";
      if (remove.checked) key.value = "";
      if (remove.checked || key.value.trim()) changed = true;
      if (!remove.checked && (saved || key.value.trim())) active.push(provider);
    }
    save.disabled = !changed;
    preview.replaceChildren(el("strong", active.length ? "Provider billing · " + active.join(" + ") : "Prompt Functions"),
      active.length ? "Your provider bills you directly. Monitor usage and costs in your provider dashboard." :
        "Staffing, messages and follow-ups use account credits.");
    if (!active.length) preview.firstChild.append(" · ", el("span", $("#balance").textContent, "credit-preview"));
  };
  panel.onsubmit = async event => {
    event.preventDefault();
    if (save.disabled) return;
    if (organization_id !== state.settings.organization_id || configured.join() !== state.model_providers.join()) {
      modal.close();
      return toast("Provider settings changed. Reopen the editor to review them.", true);
    }
    const changes = {organization_id};
    for (const {key, remove} of fields) {
      if (remove.checked) changes["remove_" + key.id] = true;
      else if (key.value.trim()) changes[key.id] = key.value.trim();
    }
    save.disabled = panel.inert = true;
    busy(save, true);
    error.hidden = true;
    try {
      const updated = await api("provider-keys", changes);
      if (organization_id !== state.settings.organization_id || !access()) return;
      if (state.model_providers.join() !== updated.join()) {
        state.model_providers = updated;
        renderSetup();
      }
      if (modal.open && panel.isConnected) modal.close();
      toast("Provider settings saved.");
    } catch (e) {
      error.textContent = e.message;
      error.hidden = false;
      save.disabled = panel.inert = false;
      busy(save, false);
    }
  };
  panel.oninput();
  fields[0].key.focus();
};

async function verify() {
  if (verifying) return verifying;
  const endpoint = state.tunnel.url;
  checkedEndpoint = endpoint;
  const loading = "Checking employees, roles, playbooks and tool assignments…";
  $("#progress").textContent = loading;
  if (!team) $("#reader").replaceChildren(el("p",loading,"muted"));
  const check = api("verify",{}).then(result => {
    if (verifying !== check) return;
    if (endpoint !== state.tunnel.url) throw new Error("Tunnel address changed. Verify setup again.");
    team = result;
    state.model_providers = result.model_providers;
    refreshBilling();
    setEmployeeNames(team.employees.map(e => [e.employee_id,e.name]));
    renderRecipients();
    const latest = tracked.get(team.manager_id);
    lastChecks = null;
    $("#progress").textContent = latest?.setup && latest.message_status === "failed" && (team.missing_roles.length || team.duplicate_roles.length) ?
      "The staffing request failed. Review the remaining checks and the manager’s inbox before retrying." :
      "Team checked at " + new Date().toLocaleTimeString();
    renderDirectory();
    return team;
  }).catch(error => {
    if (verifying !== check) return;
    resetTeam();
    $("#progress").textContent = error.message;
    throw error;
  }).finally(() => {
    if (verifying !== check) return;
    verifying = null;
    renderSetup();
  });
  verifying = check;
  renderSetup();
  return check;
}

function robotAccess(employee) {
  if (employee.employee_id === team.manager_id) return "Observe & stop";
  if (employee.specialty === "manipulation") return "Motion control";
  if (employee.specialty === "learning") return "Task Board · Review";
  return employee.specialty === "perception" ? "Observation only" : "No robot access";
}

function reviewTools(action) {
  const scope = {bind: "the manager", configure: "all three specialists", reconnect: "the manager and all three specialists"};
  const panel = el("div", undefined, "role-review");
  panel.append(el("p", `Update robot access for ${scope[action]}. Roles, playbooks, job titles and unrelated tools stay unchanged.`));
  const python = team.employees.filter(e => e.python === "missing").map(e => e.name);
  if (action !== "bind" && python.length) {
    panel.append(el("p", "Enable Python with an automatic container for " + python.join(", ") + " to measure attached photos."));
  }
  for (const employee of team.employees) {
    const manager = employee.employee_id === team.manager_id;
    if (manager ? action === "configure" : action === "bind" || !employee.specialty) continue;
    const row = el("div", undefined, "between");
    const assignment = manager ? "Manager" : pretty(employee.specialty);
    row.append(el("span", employee.name + " · " + assignment), el("span", robotAccess(employee), "tag"));
    panel.append(row);
  }
  if (action === "reconnect" && team.unassigned_robot.length) {
    panel.append(el("p", team.unassigned_robot.join(", ") + " will lose robot access. All inboxes stay intact.", "alert"));
  }
  return panel;
}

function reviewSetup(action, label) {
  if (action === "install") return act(() => repair(action));
  const reviewed = team, endpoint = state.tunnel.url;
  let detail;
  const templates = action === "update-templates";
  if (templates) detail = reviewTemplates();
  else if (action === "staff") {
    detail = (state.model_providers.length ? "This message runs a model using your organization’s provider key. " : "This message runs a model and uses account credits. ") +
      "Ask the manager to fill missing roles and resolve duplicate assignments. Review the new roles before connecting their tools.";
  } else detail = reviewTools(action);
  const selectedTemplates = () => Array.from(detail.querySelectorAll("input:checked"), input => input.value);
  const confirm = confirmAction(templates ? label : label + "?", detail, templates ? "Apply selected" : label, () => {
    if (team !== reviewed || endpoint !== state.tunnel.url || state.tunnel.stopping || !$("#offline").hidden || composerBusy())
      throw new Error("Setup changed. Verify setup and review again.");
    return repair(action, templates ? selectedTemplates() : undefined);
  });
  if (templates) {
    confirm.disabled = true;
    detail.onchange = () => {
      const count = selectedTemplates().length;
      confirm.disabled = !count;
      confirm.textContent = count ? "Apply selected (" + count + ")" : "Apply selected";
    };
  }
}

async function repair(action, templateIds) {
  const revision = connectionRevision;
  repairing = action;
  renderSetup();
  $("#progress").textContent = "Applying the selected setup action…";
  let result;
  try {
    const request = {organization_id:state.settings.organization_id};
    if (action !== "install" && action !== "staff") {
      if (!team.review_id) throw new Error("Verify setup again before applying changes.");
      request.review_id = team.review_id;
    }
    if (templateIds) request.template_ids = templateIds;
    result = await api(action, request);
    if (revision !== connectionRevision) return;
    if (action === "staff") {
      track(result, true);
      $("#progress").textContent = "Staffing requested. The manager’s reply will trigger another setup check.";
      toast("Request sent to the manager.");
      return;
    }
    await verify();
    if (revision !== connectionRevision) return;
    toast(action === "install" ? "Missing playbooks installed." : action === "update-templates" ? "Selected templates applied." :
      !result.updated ? "No updates needed." : result.updated === 1 ? "Updated 1 employee." : `Updated ${result.updated} employees.`);
  } catch (error) {
    if (revision !== connectionRevision) return;
    // Earlier writes may have succeeded before a later update failed
    if (!result && action !== "staff") await verify();
    if (revision !== connectionRevision) return;
    $("#progress").textContent = error.message + (result ? " Verify setup again." : " Review the remaining checks before retrying.");
    throw error;
  } finally {
    repairing = false;
    renderSetup();
  }
}

function attachmentButton(file, index, files) {
  const photo = file.photo;
  const type = file.key.split(".").pop().toUpperCase();
  const name = file.name || (photo ? "Workspace capture" : `Attachment ${index + 1}`);
  const item = button("", () => showAttachment(file,files), "attachment");
  if (photo) {
    const preview = el("img");
    preview.loading = "lazy";
    preview.src = "/images/" + photo.id;
    preview.alt = "";
    item.append(preview);
  } else item.append(icon("file"));
  const label = el("span",name);
  const detail = photo ? captureLabel(photo,"card") : missingCapture(file) ? "No local copy" : type + " · File details";
  label.append(el("small",detail));
  if (photo && file.original_context) label.append(el("small","Capture context differs","warning"));
  item.append(label,icon(photo ? "expand" : "next"));
  return item;
}

// Uploads and evictions change preview availability even when the message stays the same
const attachments = new WeakMap();
export function refreshAttachments(captures, groups = document.querySelectorAll(".attachments")) {
  for (const group of groups) {
    const files = attachments.get(group);
    const items = files.map(file => ({...file,photo:captures.find(p => p.key === file.key) ?? file.local_photo}));
    if (group.childElementCount && items.every((item,i) => item.photo?.id === files[i].photo?.id)) continue;
    attachments.set(group,items);
    group.replaceChildren(...items.map(attachmentButton));
  }
}

function messageTasks(message) {
  return new Set([message.text,message.response].join("\n").match(/\btask_[0-9a-f]{32}\b/g));
}

export function taskLink(id, context = false) {
  const link = button((context ? "During task " : "View task ") + id.slice(5,13), event => {
    event.preventDefault();
    location.hash = "#activity";
    chooseTask(id);
    window.scrollTo(0,0);
    $("#taskFile").focus({preventScroll:true});
  },"flat task-link");
  link.title = id;
  link.append(icon("next"));
  return link;
}

function avatar(name) {
  const initials = name.trim().split(/\s+/).slice(0,2).map(part => [...part][0]).join("");
  const badge = el("span",initials,"avatar");
  badge.setAttribute("aria-hidden","true");
  return badge;
}

export function senderName(id) {
  return id ? employeeNames?.get(id) || "Unknown employee" : "You";
}

function messageAuthor(id) {
  const name = senderName(id);
  const author = el("span",undefined,"author");
  if (id) {
    author.dataset.sender = id;
    const known = employeeNames?.has(id);
    author.append(avatar(known ? name : "?"));
    author.title = known ? name : "Employee ID: " + id;
  } else author.append(icon("person",el("span",undefined,"avatar")));
  author.append(el("bdi",name));
  return author;
}

function setEmployeeNames(entries) {
  loadingNames = null;
  employeeNames = new Map(entries);
  for (const author of document.querySelectorAll(".author[data-sender]")) {
    author.replaceWith(messageAuthor(author.dataset.sender));
  }
}

// Inboxes and the task board can open before a team check
async function loadEmployeeNames() {
  const request = loadingNames ??= api("employee-names");
  try {
    const names = await request;
    if (loadingNames === request) setEmployeeNames(Object.entries(names));
  } finally {
    if (loadingNames === request) loadingNames = null;
  }
}

function messageNode(message, recipient) {
  const card = el(recipient ? "article" : "details",undefined,"message");
  const request = el("div",undefined,"incoming");
  const text = markdown(message.text_html);
  const reply = message.response_html && markdown(message.response_html);
  const time = el("time",stamp(message.created_timestamp));
  const status = el("span",pretty(message.message_status),"tag " + message.message_status);
  const author = messageAuthor(message.sender_id);
  if (recipient) {
    const heading = el("div",undefined,"message-head");
    const route = el("div",undefined,"handoff");
    route.append(author,el("span","→","muted"),el("bdi",recipient));
    heading.append(route,time,status);
    request.append(heading);
  } else {
    const summary = el("summary");
    const preview = el("span",undefined,"excerpt");
    preview.append(el("strong",text.textContent.trim() || "Message"));
    if (message.failure_reason) preview.append(el("span",message.failure_reason,"muted"));
    else if (reply) {
      const response = el("span",reply.textContent.trim(),"muted");
      response.prepend(icon("reply"));
      preview.append(response);
    }
    const meta = el("span",undefined,"row");
    if (message.attachments?.length) {
      const count = message.attachments.length;
      const files = el("span",count,"file-count");
      files.prepend(icon("clip"));
      files.setAttribute("aria-label",count + (count === 1 ? " attachment" : " attachments"));
      meta.append(files);
    }
    meta.append(time,status);
    summary.append(author,preview,meta);
    card.append(summary);
  }
  request.append(text);
  if (message.attachments?.length) {
    const files = el("div",undefined,"attachments");
    files.setAttribute("role","group");
    files.setAttribute("aria-label","Attachments");
    attachments.set(files,message.attachments);
    refreshAttachments(state.captures,[files]);
    request.append(files);
  }
  card.append(request);
  if (reply) {
    const response = el("div",undefined,"reply");
    const label = el("div",undefined,"message-head");
    label.append(icon("reply"),el("strong",recipient ? "Response from " + recipient : "Response"));
    if (message.updated_timestamp) label.append(el("time", stamp(message.updated_timestamp)));
    response.append(label,reply);
    card.append(response);
  }
  if (message.failure_reason) card.append(el("p",message.failure_reason,"message-failure"));
  if (!recipient) {
    const tasks = messageTasks(message);
    if (tasks.size) {
      const links = el("div",undefined,"task-links");
      for (const id of tasks) links.append(taskLink(id));
      card.append(links);
    }
  }
  return card;
}

function createInbox(id, container, refresh) {
  const rows = el("div",undefined,"turns");
  const notice = el("p","Loading messages…","empty");
  const messages = new Map();
  const expanded = new Set();
  const pages = [{cursor:null}];
  let index = 0, loading, newest = 0;
  const pager = el("div",undefined,"inbox-pages row");
  pager.setAttribute("role","group");
  pager.setAttribute("aria-label","Inbox pages");
  const number = el("span",undefined,"muted");
  number.setAttribute("role","status");
  const first = button("Latest", () => load(0,first), "flat");
  const newer = button("Newer", () => load(index-1,newer),"newer");
  const older = button("Older", () => load(index+1,older));
  newer.prepend(icon("next"));
  older.append(icon("next"));
  newer.setAttribute("aria-label","Newer messages");
  older.setAttribute("aria-label","Older messages");
  pager.append(first,newer,number,older);
  pager.hidden = true;
  container.replaceChildren(notice,rows,pager);

  function put(message) {
    const previous = messages.get(message.message_id);
    if (previous) {
      const old = previous.message;
      // The original sender stays the same even if a refresh omits it
      if (old.sender_id && !message.sender_id) message = {...message,sender_id:old.sender_id};
      // The employee index can lag behind the direct message read
      if ((old.updated_timestamp || 0) > (message.updated_timestamp || 0) ||
          (old.message_status === "done" && pending.has(message.message_status)) ||
          (old.message_status === "delivered" && message.message_status === "sent") ||
          (old.message_status === message.message_status && old.updated_timestamp === message.updated_timestamp &&
            old.sender_id === message.sender_id)) return;
    }
    const node = messageNode(message);
    node.dataset.created = message.created_timestamp;
    if (previous) {
      const focused = previous.node.firstChild === document.activeElement;
      node.open = previous.node.open;
      previous.node.replaceWith(node);
      if (focused) node.firstChild.focus({preventScroll:true});
    } else {
      node.open = expanded.delete(message.message_id);
      const before = [...rows.children].find(row => Number(row.dataset.created) < message.created_timestamp);
      rows.insertBefore(node,before || null);
    }
    messages.set(message.message_id,{message,node});
    if (notice.className === "empty") notice.hidden = true;
  }

  function update(message) {
    if (!index || messages.has(message.message_id)) put(message);
    else if (message.created_timestamp > newest) first.textContent = "New messages";
  }

  async function load(target, trigger) {
    if (refresh.disabled || (loading && !trigger)) return;
    if (trigger) {
      refresh.disabled = first.disabled = newer.disabled = older.disabled = true;
      busy(trigger,true);
    }
    const request = loading = inboxPage(id,pages[target].cursor);
    try {
      const page = await request;
      if (!rows.isConnected || request !== loading) return;
      if (!employeeNames && !loadingNames && !verifying && page.result.some(m => m.sender_id)) {
        // Keep the inbox readable with unknown senders if the directory is offline
        loadEmployeeNames().catch(() => {});
      }
      const records = new Map(page.result.map(m => [m.message_id,m]));
      // An inbox refresh can finish a turn before the status poll, or after a failed poll
      const latest = tracked.get(id);
      const reply = records.get(latest?.message_id);
      if (reply && pending.has(latest.message_status) && !pending.has(reply.message_status)) track(reply,latest.setup,id);
      // Keep a page of history stable while polling for new messages
      if (!trigger && index) {
        if (page.result.some(m => m.created_timestamp > newest)) first.textContent = "New messages";
        return;
      }
      if (!target) {
        newest = Math.max(0,...page.result.map(m => m.created_timestamp));
        first.textContent = "Latest";
        if (latest && !reply &&
            (!records.size || page.result.some(m => m.created_timestamp <= latest.created_timestamp))) {
          records.set(latest.message_id,latest);
        }
      }
      const changed = index !== target;
      index = target;
      pages.length = index + 1;
      for (const prior of pages.slice(0,index)) for (const key of prior.ids) records.delete(key);
      pages[index].ids = new Set(records.keys());
      if (page.pagination_token && !pages.some(p => p.cursor === page.pagination_token)) {
        pages.push({cursor:page.pagination_token});
      }
      for (const [key,{node}] of messages) {
        if (records.has(key)) continue;
        if (node.open) expanded.add(key);
        node.remove();
        messages.delete(key);
      }
      for (const message of records.values()) {
        if (message.message_id === latest?.message_id) put(latest);
        put(message);
      }
      refresh.hidden = !index;
      refresh.lastElementChild.textContent = "Check this page";
      pager.hidden = pages.length === 1;
      first.hidden = !index;
      number.textContent = "Page " + (index + 1);
      notice.hidden = !!messages.size;
      notice.className = "empty";
      notice.textContent = pager.hidden ? "No messages yet." : "No messages on this page.";
      if (changed) {
        if (container.getBoundingClientRect().top < $("header").offsetHeight) container.scrollIntoView();
        rows.querySelector("summary")?.focus({preventScroll:true});
      }
    } catch (error) {
      if (request !== loading) return;
      notice.hidden = false;
      notice.className = "warning";
      notice.textContent = error.message;
      refresh.lastElementChild.textContent = "Retry";
      refresh.hidden = false;
    } finally {
      if (request === loading && rows.isConnected) {
        loading = null;
        if (trigger) busy(trigger,false);
        refresh.disabled = first.disabled = false;
        newer.disabled = !index;
        older.disabled = index === pages.length - 1;
      }
    }
  }
  return {id,put:update,refresh:() => load(index,refresh),poll:() => load(0)};
}

function renderRecipients() {
  setTaskTeam(team);
  const options = [new Option("General Manager","")];
  if (team) {
    for (const employee of team.employees) {
      const {name,title,employee_id} = employee;
      const label = name + " · " + title;
      if (employee_id === team.manager_id) options[0].text = label;
      else options.push(new Option(label,employee_id));
    }
  } else options.push(new Option("Load team…","load"));
  recipient.replaceChildren(...options);
  recipient.value = specialist;
  if (specialist && !recipient.value) {
    recipient.value = "";
    changeRecipient();
  }
  renderRecipient();
}

function renderRecipient() {
  const label = recipient.selectedOptions[0].text;
  $("#request").setAttribute("aria-label","Message to " + label);
  $("#request").placeholder = specialist ? "Ask about a joint, a capture or a movement…" : messagePlaceholder;
  allowMotion.closest(".motion-choice").hidden = !!specialist;
  $("#controlInbox").setAttribute("aria-label",label + " inbox");
}

function changeRecipient() {
  if (recipient.value === "load") {
    recipient.value = "";
    return act(verify);
  }
  const input = $("#request");
  drafts.set(specialist,{text:input.value,attached});
  specialist = recipient.value;
  const draft = drafts.get(specialist);
  input.value = draft?.text || "";
  attach(draft?.attached);
  renderRecipient();
  nextInboxRefresh = 0;
  updateTeam(state);
}

recipient.onchange = changeRecipient;

$("#taskFile").addEventListener("draftreview", () => {
  const ticket = selectedTicket;
  const input = $("#request");
  function openDraft() {
    if (ticket !== selectedTicket || !access() || sending) return toast("Check the ticket and try again.", true);
    if (specialist) {
      recipient.value = "";
      changeRecipient();
    }
    input.value = "Review " + ticket.task_id + " using the recorded evidence. " +
      (ticket.hold_verified === false ? "The hold was unconfirmed. Record a blocked verdict if still pending. " :
        "Record the verdict if still pending. ") +
      "Request the retrospective once. No movement. Leave other tasks and grants unchanged.";
    allowMotion.checked = false;
    draftContext = motionContext();
    attach(null);
    window.addEventListener("hashchange", () => {
      input.focus({preventScroll:true});
      input.scrollIntoView({block:"center"});
    }, {once:true});
    location.hash = "#control";
  }
  const draft = specialist ? drafts.get("") : {text:input.value,attached};
  if (draft?.text || draft?.attached) {
    confirmAction("Replace manager draft?", "This replaces the unsent message and removes any attached photo. You can edit the review request before sending.", "Replace draft", openDraft);
  } else openDraft();
});

function controlView() {
  const id = recipientId();
  if (!id || !access()) return;
  if (controlInbox?.id !== id) {
    const refresh = $("#refreshInbox");
    busy(refresh,false);
    refresh.disabled = false;
    refresh.lastElementChild.textContent = "Retry";
    refresh.hidden = true;
    controlInbox = createInbox(id,$("#controlInbox"),refresh);
    if (tracked.has(id)) controlInbox.put(tracked.get(id));
    showTrackingError();
  }
  return controlInbox;
}

$("#refreshInbox").onclick = () => act(async () => {
  if (!controlView()) await verify();
  if (!$("#control").hidden) {
    nextInboxRefresh = performance.now() + 5000;
    await controlView()?.refresh();
  }
});

function showTrackingError() {
  const error = tracked.get(recipientId())?.error;
  const bar = $("#trackingError");
  bar.hidden = !error;
  if (error) bar.replaceChildren(el("span",error.message),button("Check status",error.retry));
}

function track(message, setup = false, employeeId = message.employee_id || managerId()) {
  const id = message.message_id;
  const waiting = () => {
    const latest = tracked.get(employeeId);
    return latest?.message_id === id && pending.has(latest.message_status);
  };
  function update(current) {
    tracked.set(employeeId,{...current, setup});
    if (!setup && !pending.has(current.message_status) && !state.model_providers.length) refreshBilling();
    showTrackingError();
    if (recipientId() === employeeId) controlView()?.put(current);
    if (employeeInbox?.id === employeeId) employeeInbox.put(current);
  }
  update(message);
  async function poll() {
    if (!waiting()) return;
    if (tracked.get(employeeId).error) {
      delete tracked.get(employeeId).error;
      showTrackingError();
    }
    try {
      const current = await api("message?id=" + encodeURIComponent(id));
      if (!waiting()) return;
      update(current);
      if (pending.has(current.message_status)) {
        setTimeout(poll, 2400);
        return;
      }
      if (setup) await verify();
      if (!$("#control").hidden && recipientId() === employeeId) await controlInbox?.refresh();
      if (!$("#organization").hidden && selection === employeeId) await employeeInbox?.refresh();
    } catch (error) {
      if (!waiting()) return;
      if (setup) $("#progress").textContent = "Could not check the manager’s reply. Open Robot Control and choose Check status.";
      tracked.get(employeeId).error = {message:error.message,retry:poll};
      showTrackingError();
    }
  }
  if (pending.has(message.message_status)) setTimeout(poll, 1500);
  else if (setup) act(verify);
}

function renderDirectory() {
  if (!team) return;
  setView(team.name);
  for (const employee of team.employees) {
    const b = button("", () => {
      act(() => openEmployee(employee.employee_id));
      if (matchMedia("(max-width:640px)").matches) $("#reader").scrollIntoView();
    });
    b.dataset.id = employee.employee_id;
    const name = el("div",employee.name);
    name.append(el("span",employee.title,"muted"));
    b.append(avatar(employee.name),name);
    $("#roster").append(b);
  }
  for (const book of team.playbooks) {
    const b = button("", () => act(() => openBook(book)));
    b.dataset.id = book.playbook_id;
    b.append(el("span","v" + book.content_version,"tag"),el("span",book.name));
    $("#books").append(b);
  }
  if (location.hash === "#organization") act(openSelected);
}

function select(id) {
  employeeInbox = null;
  selection = id;
  for (const b of document.querySelectorAll(".directory button")) b.setAttribute("aria-pressed", b.dataset.id === id);
  const loading = el("p","Loading…","muted");
  $("#reader").replaceChildren(loading);
  return loading;
}

function versionDiff(groups) {
  if (!groups.length) return el("p","No visible line changes between these versions.","empty");
  const diff = el("div",undefined,"diff");
  let added = 0, removed = 0;
  for (const group of groups) {
    const block = el("div",undefined,"diff-block");
    for (const [from,to,text] of group) {
      const row = el("div",undefined,"diff-line");
      if (!from) added++;
      if (!to) removed++;
      if (!from || !to) row.classList.add(from ? "deletion" : "addition");
      const content = el("div");
      if (Array.isArray(text)) {
        for (const [part,changed] of text) content.append(changed ? el("mark",part) : part);
      } else content.textContent = text;
      row.append(el("span",from ?? ""),el("span",to ?? ""),el("b",!from ? "+" : !to ? "−" : ""),content);
      block.append(row);
    }
    diff.append(block);
  }
  const counts = el("div",undefined,"row");
  counts.append(el("strong","+" + added,"plus"),el("strong","−" + removed,"minus"),
    el("span","Lines changed · Markdown source","muted"));
  diff.prepend(counts);
  return diff;
}

function documentMarkdown(html) {
  const body = markdown(html);
  queueMicrotask(() => renderDiagrams(body));
  return body;
}

function historyReader(kind,id,latest,html) {
  const panel = el("section",undefined,"history");
  const body = el("div");
  panel.append(body);
  if (latest < 2) {
    body.append(documentMarkdown(html));
    return panel;
  }

  const bar = el("div",undefined,"history-bar");
  let comparing = false, request = 0;
  const modes = el("div",undefined,"switch");
  const read = button("Read",() => comparing && show(false));
  const compare = button("Compare",() => !comparing && show(true));
  modes.append(read,compare);
  const versions = el("div",undefined,"row");
  const from = el("select"), to = el("select"), arrow = icon("next");
  from.setAttribute("aria-label","Compare from version");
  to.setAttribute("aria-label","Version");
  for (let n = latest; n >= 1; n--) {
    to.add(new Option("Version " + n + (n === latest ? " · Latest" : ""),n));
    if (n < latest) from.add(new Option("Version " + n,n));
  }
  versions.append(from,arrow,to);
  bar.append(versions,modes);
  panel.prepend(bar);
  to.onchange = () => show(comparing);
  from.onchange = () => show(true);
  async function show(diff) {
    const current = ++request;
    if (diff && !comparing) {
      if (to.value === "1") {
        from.value = "1";
        to.value = latest;
      } else from.value = Number(to.value) - 1;
    }
    comparing = diff;
    read.setAttribute("aria-pressed",!diff);
    compare.setAttribute("aria-pressed",diff);
    from.hidden = arrow.hidden = !diff;
    to.options[to.length-1].disabled = diff;
    const version = Number(to.value);
    if (!diff && version === latest) {
      body.replaceChildren(documentMarkdown(html));
      return;
    }
    const params = new URLSearchParams({id,version});
    if (diff) {
      if (Number(from.value) >= version) from.value = version - 1;
      for (const option of from.options) option.disabled = Number(option.value) >= version;
      params.set("compare_to",from.value);
    }
    const progress = el("p",diff ? "Comparing versions…" : "Loading version…","empty");
    progress.setAttribute("role","status");
    body.replaceChildren(progress);
    try {
      const item = await api(kind + "?" + params);
      if (current !== request || !panel.isConnected) return;
      body.replaceChildren(diff ? versionDiff(item.changes) : documentMarkdown(item.role_html ?? item.content_html));
    } catch (error) {
      if (current !== request || !panel.isConnected) return;
      const warning = el("div",undefined,"row warning");
      warning.append(el("span",error.message),button("Try again",() => show(diff)));
      body.replaceChildren(warning);
    }
  }
  show(false);
  return panel;
}

async function openBook(book) {
  const loading = select(book.playbook_id);
  let item;
  try {
    item = await api("playbook?id=" + encodeURIComponent(book.playbook_id));
  } catch (error) {
    if (!loading.isConnected) return;
    loading.replaceChildren(error.message + " ", button("Try again", () => act(() => openBook(book))));
    return;
  }
  if (!loading.isConnected) return;
  const body = historyReader("playbook",book.playbook_id,item.content_version,item.content_html);
  body.classList.add("playbook");
  const reader = $("#reader");
  reader.replaceChildren(el("h2",item.name));
  if (item.content_version === 1) reader.append(el("span","Version 1","tag"));
  reader.append(body);
  if (matchMedia("(max-width:640px)").matches) reader.scrollIntoView();
}

function inboxPage(id, cursor) {
  const query = new URLSearchParams({id});
  if (cursor) query.set("cursor",cursor);
  return api("inbox?" + query);
}

export async function showTaskMessages(id, onLoad) {
  const inbox = el("div",undefined,"inbox");
  $("#taskInbox").replaceChildren(inbox);
  if (!id) return;
  if (!access()) {
    inbox.append(el("p","Connect your organization in Setup to read team messages.","empty"));
    return;
  }
  const status = el("p","Loading team messages…","muted");
  inbox.append(status);
  const [saved, names] = await Promise.allSettled([api("task-messages?id=" + id),team || loadEmployeeNames()]);
  if (!inbox.isConnected) return;
  const manager = managerId();
  const employees = [...(employeeNames || [])].map(([employee_id, name]) => ({employee_id, name}));
  // A newly created manager may not appear in the employee list yet
  if (manager && !employeeNames?.has(manager)) employees.unshift({employee_id:manager, name:"General Manager"});
  const checked = Date.now();
  const cursors = new Map(employees.map(employee => [employee,null]));
  const messages = new Map();
  function include(message,employee) {
    const previous = messages.get(message.message_id);
    if ((previous?.message.updated_timestamp || 0) > (message.updated_timestamp || 0)) return;
    messages.set(message.message_id,{message,employee});
  }
  for (const message of saved.value || []) {
    const employee = employees.find(e => e.employee_id === message.employee_id);
    include(message,employee || {employee_id:message.employee_id,name:"Unknown recipient"});
  }
  const more = button("Search older messages", () => act(load,more));
  async function load() {
    inbox.append(status);
    const pages = [...cursors];
    const missing = new Set();
    for (let i = 0; i < pages.length; i += 3) {
      if (!inbox.isConnected) return;
      if (location.hash !== "#activity") break;
      status.textContent = `Checking inboxes · ${i} of ${pages.length} checked…`;
      await Promise.all(pages.slice(i,i+3).map(async ([employee,cursor]) => {
        try {
          const page = await inboxPage(employee.employee_id,cursor);
          for (const message of page.result) {
            if (messageTasks(message).has(id)) include(message,employee);
          }
          if (page.pagination_token) cursors.set(employee,page.pagination_token);
          else cursors.delete(employee);
        } catch {
          missing.add(employee);
        }
      }));
    }
    const sorted = [...messages.values()].sort((a,b) => b.message.created_timestamp - a.message.created_timestamp);
    if (!inbox.isConnected) return;
    onLoad({messages:sorted,manager,partial:cursors.size > 0 || names.status === "rejected",checked});
    inbox.replaceChildren(...sorted.map(({message,employee}) => messageNode(message,employee.name)));
    if (!sorted.length) inbox.append(el("p","No matching messages in the pages loaded.","empty"));
    if (names.status === "rejected") inbox.append(el("p","Showing saved messages. Check inboxes again to reach the team.","warning"));
    if (missing.size) inbox.append(el("p","Could not load " + [...missing].map(e => e.name).join(", ") + ". Check inboxes to try again.","warning"));
    const remaining = [...cursors.keys()].filter(e => !missing.has(e));
    if (remaining.length) inbox.append(el("p","Pages still to check · " + remaining.map(e => e.name).join(", "),"muted"),more);
  }
  await load();
}

async function openEmployee(id) {
  const employee = team?.employees.find(e => e.employee_id === id);
  if (!employee) return;
  if (employeeInbox?.id === id) return employeeInbox.refresh();
  select(id);
  const reader = $("#reader");
  const profile = el("details",undefined,"role");
  const summary = el("summary");
  const version = "Current · Version " + employee.role_version + (employee.role_aligned === false ? " · Role differs from template" : "");
  summary.append(icon("file"),el("strong","Employee role"),el("span",version,"muted"),
    el("span","View role","view-role"),el("span","Hide role","hide-role"));
  profile.append(summary,historyReader("role",id,employee.role_version,employee.role_html));
  const tools = el("p","Tools · " + (employee.tools.join(", ") || "Organization tools only"),"muted");
  const headline = el("div",undefined,"between");
  const scope = employee.robot === "ready" ? robotAccess(employee) : "Robot MCP · " + pretty(employee.robot);
  headline.append(el("h2",employee.name),el("span",scope,"tag " + employee.robot));
  const inbox = el("div",undefined,"inbox");
  const refresh = button("", () => employeeInbox.refresh(), "flat");
  refresh.append(icon("refresh"),el("span","Retry"));
  refresh.hidden = true;
  const bar = el("div",undefined,"between inbox-bar");
  bar.append(el("h3","Inbox and responses"),refresh);
  reader.replaceChildren(headline,el("p",employee.title),tools,profile,bar,
    el("p","Done applies to the message. Check the measured result to confirm the task outcome.","muted"),inbox);
  nextInboxRefresh = performance.now() + 5000;
  employeeInbox = createInbox(id,inbox,refresh);
  await employeeInbox.refresh();
}

async function openSelected() {
  const book = team.playbooks.find(b => b.playbook_id === selection);
  if (book) return openBook(book);
  const employee = team.employees.find(e => e.employee_id === selection);
  await openEmployee(employee?.employee_id || team.manager_id);
}

export function organizationPage() {
  if (!access()) return setView();
  if (team) return act(openSelected);
  act(verify);
}

function attach(photo) {
  attached = photo;
  renderSetup();
  $("#attach").replaceChildren(icon(photo ? "close" : "clip"), photo ? "Remove " + pretty(photo.source) + " photo" : "Attach capture");
}

$("#attach").onclick = () => {
  if (attached) return attach(null);
  const photos = el("div",undefined,"row");
  photos.style.flexWrap = "wrap";
  for (const photo of state.captures) photos.append(photoButton(photo, p => { attach(p); $("#modal").close(); }));
  dialog("Attach a capture", photos);
};

async function send(request) {
  const {text, photo} = request;
  const revision = connectionRevision;
  let result;
  try {
    result = await api("send", request);
  } catch (error) {
    if (request.motion && error.cause?.team_changed && revision === connectionRevision) await verify();
    throw error;
  }
  if (revision !== connectionRevision) return;
  if ($("#request").value === text) {
    $("#request").value = "";
    if (!request.employee_id) {
      draftContext = undefined;
      allowMotion.checked = true;
    }
  }
  if (photo === attached?.id) attach(null);
  track(result, false, request.employee_id);
}

let sending = false;
$("#composer").onsubmit = event => {
  event.preventDefault();
  if (sending || !event.submitter || event.submitter.disabled) return;
  const request = {
    text:$("#request").value, photo:attached?.id, organization_id:state.settings.organization_id,
    motion:requestsMotion()
  };
  if (specialist) request.employee_id = specialist;
  if (request.motion) {
    if (draftContext !== motionContext()) return renderSetup();
    request.arm_context = state.arm_context;
    request.state_revision = state.state_revision;
    if (state.team_task_id) request.task_id = state.team_task_id;
  }
  sending = true;
  recipient.disabled = true;
  allowMotion.disabled = $("#send").disabled = true;
  busy(event.submitter, true);
  act(() => send(request)).finally(() => {
    busy(event.submitter, false);
    sending = false;
    renderSetup();
  });
};

const {owner_key: ownerKey, organization_id: picker, organization_name: orgName} = form.elements;
const defaultKeyHint = $("#orgHint").textContent;
const submit = $("#connectOrg");
const fields = $("#orgFields");
const labels = {list:"List organizations", pick:"Connect organization", create:"Create and connect", connected:"Disconnect organization"};
let orgStep = "list";

function showChoice(step) {
  orgStep = step;
  $("#orgPicker").hidden = picker.disabled = step !== "pick";
  $("#orgCreate").hidden = orgName.disabled = step !== "create";
  const connected = step === "connected";
  $("#getKey").hidden = connected;
  ownerKey.readOnly = connected;
  $("#orgOptions").hidden = step === "list" || connected;
  submit.classList.toggle("primary", !connected);
  if (connected) $("#orgHint").textContent = "Using your saved key. Disconnect to switch accounts or organizations.";
  $("#newOrg").hidden = !picker.options.length;
  $("#newOrg").textContent = step === "pick" ? "Create organization" : "Choose existing";
  submit.textContent = labels[step];
  $("#orgError").hidden = true;
}

function organizationOption({name, organization_id}) {
  return new Option(name + " · " + organization_id.slice(-8), organization_id);
}

function showSavedOrganization(name) {
  const {organization_id} = state.settings;
  if (picker.value !== organization_id) {
    picker.replaceChildren(organizationOption({name:name || "Saved organization", organization_id}));
  }
  showChoice(name ? "connected" : "pick");
}

async function connectOrganization(refresh = false) {
  if (fields.disabled || !ownerKey.reportValidity()) return;
  const owner_key = ownerKey.value.trim();
  fields.disabled = true;
  const trigger = refresh ? $("#reloadOrgs") : submit;
  busy(trigger, true);
  $("#orgError").hidden = true;
  try {
    if (orgStep === "connected") {
      submit.textContent = "Disconnecting…";
      await api("disconnect-organization", {organization_id:state.settings.organization_id});
      updateTeam({...state, organization_disconnected:true, organization_name:null});
      toast("Organization disconnected. Your key and selection are saved.");
      return;
    }
    if (refresh || orgStep === "list") {
      submit.textContent = "Loading organizations…";
      const choices = await api("organizations", {owner_key});
      picker.replaceChildren(...choices.map(organizationOption));
      if (choices.length > 1) picker.prepend(new Option("Choose an organization", ""));
      if (choices.some(item => item.organization_id === state.settings.organization_id)) {
        picker.value = state.settings.organization_id;
      }
      showChoice(choices.length ? "pick" : "create");
      $("#orgHint").textContent = choices.length ? "Select an organization or create a new one." : "No organizations yet. Create your first one below.";
      return;
    }
    if (orgStep === "create") {
      submit.textContent = "Creating organization…";
      const created = await api("create-organization", {owner_key, name:orgName.value});
      picker.append(organizationOption(created));
      picker.value = created.organization_id;
      orgName.value = orgName.defaultValue;
      showChoice("pick");
      $("#orgHint").textContent = "Organization created. You can reconnect it without creating another.";
    }
    submit.textContent = "Checking organization…";
    const settings = await api("settings", {owner_key, organization_id:picker.value});
    ownerKey.value = "";
    const previousId = state.settings.organization_id;
    state.settings = settings;
    state.organization_disconnected = false;
    changeOrganization(settings, previousId);
    showChoice("connected");
    renderSetup();
    $("#progress").textContent = "Choose Verify setup to check roles, playbooks, tools and billing. Verification is free.";
    toast("Organization connected.");
  } catch (error) {
    $("#orgError").textContent = orgStep === "create" && !refresh ?
      error.message + " Refresh the list before trying to create it again." : error.message;
    $("#orgError").hidden = false;
  } finally {
    fields.disabled = false;
    busy(trigger, false);
    submit.textContent = labels[orgStep];
    if (!$("#setup").hidden && !$("#modal").open) {
      if (orgStep === "pick") picker.focus();
      if (orgStep === "create") orgName.focus();
    }
  }
}

ownerKey.oninput = () => {
  picker.replaceChildren();
  orgName.value = orgName.defaultValue;
  showChoice("list");
  if (ownerKey.value.trim()) $("#orgHint").textContent = defaultKeyHint;
  else setFields(state.settings);
};
$("#newOrg").onclick = () => {
  showChoice(picker.disabled ? "pick" : "create");
  (picker.disabled ? orgName : picker).focus();
};
$("#reloadOrgs").onclick = () => connectOrganization(true);
$("#forgetOrg").onclick = () => {
  const organization_id = state.settings.organization_id;
  confirmAction("Clear saved connection?",
    "This removes your saved API key and organization selection and replaces the local signing key. Local history stays on this computer. Your hosted organization stays intact.",
    "Clear saved connection", async () => {
      await api("forget-organization", {organization_id});
      toast("Saved connection cleared. The local signing key has been replaced.");
    });
};
form.onsubmit = event => {
  event.preventDefault();
  connectOrganization();
};
$("#viewProfile").onclick = () => { selection = recipientId(); };
$("#verify").onclick = () => act(verify);
$("#refreshOrg").onclick = () => {
  if (access()) return act(verify);
  location.hash = "#setup";
};

function setFields(config) {
  $("#forgetOrg").hidden = !config.has_owner_key && !config.organization_id;
  ownerKey.required = !config.has_owner_key;
  ownerKey.placeholder = config.has_owner_key ? "••••••••" : "Paste your Prompt Functions key";
  if (state.organization_disconnected) showSavedOrganization();
  $("#orgHint").textContent = !config.has_owner_key ? defaultKeyHint : orgStep === "list" ?
    "Using your saved key. You can list organizations without re-entering it." :
    "Using your saved key. Switching organizations replaces the local signing key.";
}

let nextInboxRefresh = 0, inboxVisible = false;
new IntersectionObserver(([entry]) => {
  inboxVisible = entry.isIntersecting;
}).observe($(".chat"));

export function updateTeam(current) {
  const previous = state;
  state = current;
  if (!previous) setFields(state.settings);
  else if (previous.organization_disconnected !== state.organization_disconnected ||
    previous.settings.organization_id !== state.settings.organization_id ||
    previous.settings.has_owner_key !== state.settings.has_owner_key) {
    if (!state.settings.has_owner_key || picker.value !== state.settings.organization_id) {
      ownerKey.value = "";
      orgName.value = orgName.defaultValue;
      picker.replaceChildren();
      showChoice("list");
    }
    changeOrganization(state.settings, previous.settings.organization_id);
  }
  if (previous && JSON.stringify(previous.arm_context) !== JSON.stringify(state.arm_context)) {
    const recheck = !!team && access();
    checkedEndpoint = verifying = null;
    resetTeam();
    if (recheck) act(verify);
  }
  if (previous && previous.tunnel.url !== state.tunnel.url && team) {
    checkedEndpoint = null;
    for (const e of team.employees) if (e.robot === "ready" && e.tools.includes("robot_arm")) e.robot = "stale";
    team.ready = false;
    lastChecks = null;
    renderDirectory();
  }
  const control = access() && !$("#control").hidden && !document.hidden;
  const checkMotion = control && (state.mode === "manual" || state.team_task_id) && state.manager_id;
  const refreshTeam = team && access() && !document.hidden;
  if ((checkMotion || refreshTeam) && !composerBusy() && state.tunnel.url && state.tunnel.url !== checkedEndpoint) act(verify);
  renderSetup();
  if (!$("#billing").hidden && performance.now() >= nextBalanceRefresh) refreshBilling();
  const reading = !$("#organization").hidden && !document.hidden && employeeInbox;
  if (control || reading) {
    const inbox = control ? controlView() : employeeInbox;
    if (inbox && (!nextInboxRefresh || ((reading || inboxVisible) && performance.now() >= nextInboxRefresh))) {
      nextInboxRefresh = performance.now() + 5000;
      inbox.poll();
    }
  } else nextInboxRefresh = 0;
}
