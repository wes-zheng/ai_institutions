import { $, api, button, el, grantReason, icon, markdown, pretty } from "./ui.js";

export let selectedTaskId = "";
const titles = {manager:"General Manager", manipulation:"Manipulation Specialist", perception:"Spatial Perception Specialist", owner:"You", learning:"Learning Specialist", system:"Controller"};
const labels = {active:"In progress", review:"In review", completed:"Completed", blocked:"Blocked", revoked:"Motion ended"};
let tickets = [], scope, version, request;
export let selectedTicket;

function badge(status) {
  return el("span",labels[status],"tag ticket-" + status);
}

function taskTime(at) {
  return new Date(at).toLocaleString([], {dateStyle:"medium", timeStyle:"medium"});
}

export function chooseTask(id) {
  if (id && id === selectedTaskId && selectedTicket) showPanel("taskHistory");
  selectedTaskId = id;
  $("#taskFile").dispatchEvent(new Event("taskchange"));
}

function listTickets() {
  const query = $("#taskSearch").value.trim().toLowerCase();
  const matches = tickets.filter(t => !query || t.task_id.includes(query) || t.objective.toLowerCase().includes(query));
  const focus = document.activeElement?.dataset.task;
  const rows = matches.map(task => {
    const row = button("", () => {
      chooseTask(task.task_id);
      if (matchMedia("(max-width:640px)").matches) $("#taskFile").scrollIntoView();
    });
    row.dataset.task = task.task_id;
    row.setAttribute("aria-pressed",selectedTaskId === task.task_id);
    const meta = el("span",undefined,"between");
    meta.append(badge(task.status),el("code",task.task_id.slice(5,13)));
    row.append(meta,el("strong",task.objective),el("time",taskTime(task.created_at),"muted"));
    return row;
  });
  $("#taskCount").textContent = matches.length;
  $("#tickets").replaceChildren(...(rows.length ? rows : [el("p","No matching tasks.","empty")]));
  if (focus) rows.find(row => row.dataset.task === focus)?.focus({preventScroll:true});
}
$("#taskSearch").oninput = listTickets;

let currentTeam;

export function setTaskTeam(team) {
  currentTeam = team;
  for (const label of document.querySelectorAll("#taskFile [data-task-role]")) {
    label.replaceWith(taskPerson(label.dataset.taskRole));
  }
}

export function taskPerson(role) {
  const label = el("strong",titles[role],"task-person");
  const recorded = selectedTicket?.participants?.[role];
  const employee = recorded || currentTeam?.employees.find(e => role === "manager" ?
    e.employee_id === currentTeam.manager_id : e.specialty === role && !currentTeam.duplicate_roles.includes(role));
  if (!recorded && role !== "owner" && role !== "system") label.dataset.taskRole = role;
  if (employee) {
    label.replaceChildren(el("bdi",employee.name),el("span"," (" + (employee.title || titles[role]) + ")","muted"));
    if (!recorded) label.title = "Current team assignment. This entry recorded only the role.";
  }
  return label;
}

function historyEntry(entry, previous) {
  const row = el("li");
  const head = el("div",undefined,"row");
  head.append(taskPerson(entry.role));
  if (previous && entry.owner && entry.owner !== previous.owner && entry.role !== entry.owner) {
    head.append(icon("next"),taskPerson(entry.owner));
  }
  head.append(el("time",taskTime(entry.at),"muted"));
  row.append(head);
  if (entry.note) row.append(el("p",entry.note));
  if (previous && entry.next_action && entry.next_action !== previous.next_action) {
    row.append(el("p","Next · " + entry.next_action,"muted"));
  }
  for (const key of ["criteria","limits"]) {
    if (entry[key] && entry[key] !== previous?.[key]) row.append(el("p",pretty(key) + " · " + entry[key],"muted"));
  }
  if (entry.stamps_html) {
    const details = el("details");
    details.append(el("summary","Planning and execution stamps"),markdown(entry.stamps_html));
    row.append(details);
  }
  const revision = entry.state_revision == null ? "" : " · Arm revision " + entry.state_revision;
  row.append(el("small","Version " + entry.version + revision + " · " + labels[entry.status]));
  return row;
}

async function loadHistory(task) {
  const rows = $("#taskHistory");
  const sameTask = rows.dataset.task === task.task_id;
  if (!sameTask) rows.replaceChildren();
  rows.dataset.task = task.task_id;
  const loading = el("li","Loading updates…","muted");
  rows.querySelector(".history-load")?.remove();
  loading.classList.add("history-load");
  rows.prepend(loading);
  try {
    const detail = await api("task?id=" + encodeURIComponent(task.task_id));
    if (!loading.isConnected) return;
    loading.remove();
    const entries = detail.entries;
    const shown = rows.childElementCount;
    const fresh = entries.slice(shown).map((entry,i) => historyEntry(entry,entries[shown + i - 1]));
    rows.prepend(...fresh.reverse());
  } catch (error) {
    loading.replaceChildren(error.message + " ",button("Retry",() => loadHistory(task)));
  }
}

const views = $("#taskViews");
function showPanel(id) {
  for (const button of views.children) {
    const panel = document.getElementById(button.getAttribute("aria-controls"));
    panel.hidden = panel.id !== id;
    button.setAttribute("aria-pressed", !panel.hidden);
  }
}
for (const button of views.children) button.onclick = () => showPanel(button.getAttribute("aria-controls"));

function taskDetails(task, expanded) {
  const facts = el("dl");
  if (task.criteria) facts.append(el("dt","Success criteria"),el("dd",task.criteria));
  if (task.limits) facts.append(el("dt","Limits"),el("dd",task.limits));
  if (task.steps) {
    const travel = el("dd",undefined,"travel");
    for (const [joint,value] of Object.entries(task.travel)) {
      const item = el("div");
      const reading = el("strong",joint === "gripper" ? value : value + "°");
      if (joint === "gripper") reading.append(el("small"," percentage points"));
      item.append(el("span",pretty(joint)),reading);
      travel.append(item);
    }
    facts.append(el("dt","Total travel"),travel);
  }
  const details = el("details");
  details.open = expanded;
  const heading = el("summary");
  heading.append(icon("file"),"Task details");
  details.append(heading,facts);
  return details;
}

export function showTicket() {
  const id = selectedTaskId;
  const task = tickets.find(t => t.task_id === id);
  const switched = id !== $("#taskId").textContent || !!task !== !!selectedTicket;
  const historyChanged = switched || task?.version !== selectedTicket?.version;
  selectedTicket = task;
  for (const row of document.querySelectorAll("#tickets button")) row.setAttribute("aria-pressed",row.dataset.task === id);
  $("#board").hidden = !tickets.length && !id;
  $("#boardIntro").hidden = !$("#board").hidden;
  $("#taskIndex").hidden = !tickets.length;
  $("#taskFile").hidden = !id;
  views.querySelector('[aria-controls="taskHistory"]').hidden = !task;
  if (switched) showPanel(task ? "taskHistory" : "taskEvents");
  $("#taskId").textContent = id;
  $("#taskStatus").replaceChildren();
  const brief = $("#taskBrief");
  if (!task) {
    $("#taskHistory").replaceChildren();
    brief.replaceChildren(el("p","No local ticket found. Review the available events and messages below.","empty"));
    return;
  }
  const expanded = switched || brief.querySelector("details")?.open !== false;
  const moves = task.steps + (task.steps === 1 ? " move" : " moves");
  $("#taskStatus").append(badge(task.status),el("span",(task.simulated ? "Simulation" : "Physical arm") + " · " + moves,"muted"));
  brief.replaceChildren(el("h2",task.objective));
  if (task.latest_direction) brief.append(el("p","Latest direction · " + task.latest_direction,"direction"));
  const summary = el("div",undefined,"task-summary");
  const decision = el("div",undefined,"decision " + task.status);
  const pending = task.status === "review" && !task.grant_match && task.grant_end_reason;
  const title = el("h3",task.status === "blocked" ? "Blocker" : "Outcome");
  if (task.owner) title.replaceChildren(pending ? "Review pending · " : "Next decision · ",taskPerson(task.owner));
  decision.append(title);
  if (pending) {
    decision.append(el("p","A stop alone sends no message. Check Team messages for a reply before sending."),
      button("Draft review request", () => $("#taskFile").dispatchEvent(new Event("draftreview"))));
  } else decision.append(el("p",task.owner ? task.next_action : task.summary));
  summary.append(decision);
  if (task.grant_end_reason) {
    const stop = el("div",undefined,"stop-reason");
    stop.append(el("h3","Why the grant ended"),el("p",grantReason(task.grant_end_reason)));
    if (pending && task.hold_verified === false) stop.append(el("p","Hold unconfirmed. Only a blocked verdict is available."));
    summary.append(stop);
  }
  brief.append(summary);
  if (task.criteria || task.limits || task.steps) brief.append(taskDetails(task,expanded));
  if (historyChanged) loadHistory(task);
}

// Never carry the selected ticket across accounts or server restarts.
export async function updateBoard(state) {
  const key = JSON.stringify([state.settings.organization_id,state.organization_disconnected,state.settings.has_owner_key,state.arm_context.launch_id]);
  if (scope !== key) {
    if (scope && selectedTaskId) chooseTask("");
    request = null;
    scope = key;
    version = undefined;
    tickets = [];
    $("#taskSearch").value = "";
    $("#tickets").replaceChildren();
    showTicket();
  }
  // A grant can end even if recording its final entry failed.
  const revision = JSON.stringify([state.task_board_version,state.team_task_id]);
  if ($("#activity").hidden || version === revision) return;
  version = revision;
  const current = request = api("tasks");
  $("#boardWarning").hidden = true;
  try {
    const result = await current;
    if (request !== current) return;
    if ($("#activity").hidden) {
      version = undefined;
      return;
    }
    tickets = result;
    listTickets();
    if (tickets.length && !selectedTaskId) chooseTask(tickets[0].task_id);
    else showTicket();
    return true;
  } catch (error) {
    if (request !== current) return;
    tickets = [];
    listTickets();
    showTicket();
    $("#boardIntro").hidden = true;
    const warning = $("#boardWarning");
    warning.hidden = false;
    warning.replaceChildren(error.message + " ",button("Retry",() => { version = undefined; }));
  }
}
