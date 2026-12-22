import { $, act, api, busy, button, clock, confirmAction, dialog, el, pretty, toast } from "./ui.js";

const form = $("#armSettings"), ports = $("#ports"), ids = $("#calibrations");
const choice = $("#testChoice"), run = $("#runTest");
const tuningJoint = $("#tuningJoint"), newP = $("#newP"), restoreP = $("#restoreP");
let state, lastScan, pending, lastResult, submitted, stop, offlineGains, awaitingRevision;

export function reviewedStart(state) {
  return {
    state_revision:state.state_revision,
    start_encoders:Object.fromEntries(Object.entries(state.joints).map(([name, joint]) => [name,joint.encoder]))
  };
}
export const motorsPowered = arm => arm.engaged || Object.values(arm.joints).some(joint => joint.torque);
export const unitSuffix = unit => unit === "deg" ? "°" : unit ?? "";

function selectDevice(select, input, values, saved, label, added) {
  const current = select.value || saved;
  const other = current === "custom" && input.value;
  const found = values.includes(current) ? current : values.length === 1 ? values[0] : "";
  select.replaceChildren(new Option("Choose " + label + "…", ""));
  for (const value of values) select.add(new Option(value + (added?.includes(value) ? " · New" : ""), value));
  select.add(new Option("Enter manually…", "custom"));
  select.value = other ? "custom" : found;
  if (!other && !found) input.value = saved;
  select.onchange = () => {
    input.disabled = input.hidden = select.value !== "custom";
  };
  select.onchange();
}

export async function armSetup() {
  if (state.simulated || state.connected || state.fault || pending) return;
  offlineGains = null;
  const summary = $("#discovery");
  summary.textContent = "Looking for serial ports and calibrations…";
  pending = "scan";
  renderConnection();
  try {
    const devices = await api("devices");
    const added = devices.ports.filter(p => lastScan && !lastScan.includes(p));
    lastScan = devices.ports;
    selectDevice(ports, form.elements.port, devices.ports, state.settings.port, "a port", added);
    selectDevice(ids, form.elements.robot_id, devices.robot_ids, state.settings.robot_id, "a calibration");
    const n = devices.ports.length, count = devices.robot_ids.length;
    summary.textContent = !n ? "No ports found. Plug in the USB cable, then scan again." :
      !count ? "No saved calibrations found. Check the LeRobot folder." :
      `${n} serial port${n === 1 ? "" : "s"} · ${count} saved calibration${count === 1 ? "" : "s"}`;
  } catch (error) {
    summary.textContent = error.message;
    selectDevice(ports, form.elements.port, [], state.settings.port, "a port");
    selectDevice(ids, form.elements.robot_id, [], state.settings.robot_id, "a calibration");
  } finally {
    pending = null;
    renderConnection();
  }
}

function renderConnection() {
  const {simulated, connected, fault, settings} = state;
  const disconnect = connected || !!fault;
  const badge = $("#armBadge");
  badge.textContent = fault ? "Check arm" : connected ? simulated ? "Simulated" : "Connected" : "Offline";
  badge.className = "tag" + (fault ? " error" : connected ? " on" : "");
  $("#armDesc").textContent = simulated ? "Try the controls and joint tests on a virtual arm. Restart without --simulate to connect a physical arm." :
    connected ? `${settings.port} · ${settings.robot_id}` :
    "Connecting checks the arm and engages all six motors to hold their current positions.";
  $("#deviceFields").hidden = $("#saveArm").hidden = simulated || disconnect;
  ports.disabled = ids.disabled = simulated || disconnect || !!pending;
  $("#scan").disabled = $("#saveArm").disabled = !!pending || state.transitioning;
  busy($("#scan"), pending === "scan");
  busy($("#saveArm"), pending === "arm-settings");
  const waiting = !!pending || awaitingRevision !== undefined || state.transitioning || !$("#offline").hidden;
  const working = state.transitioning || (!!fault && state.moving) || pending === "connect" || pending === "disconnect";
  const label = working ? "Checking arm…" : disconnect ? "Disconnect arm" : simulated ? "Start simulation" : "Connect arm";
  for (const control of [$("#connect"), $("#motors"), $("#recover")]) {
    if (control.textContent !== label) control.textContent = label;
    control.disabled = waiting || state.moving || state.mode === "ai";
    control.classList.toggle("primary", !disconnect);
    busy(control, working);
  }
  renderTuning();
  $("#motorStatus").hidden = !connected;
  $("#motorStatus").textContent = fault ? "Resolve the arm fault above." : state.mode === "ai" ?
    "End the active grant before disconnecting." : "All six motors engaged.";
}

function armSettings() {
  if (!form.reportValidity()) return;
  return {
    port: ports.value === "custom" ? form.elements.port.value : ports.value,
    robot_id: ids.value === "custom" ? form.elements.robot_id.value : ids.value
  };
}

async function armAction(action, data) {
  if (pending || state.transitioning || !$("#offline").hidden) return;
  pending = action;
  renderConnection();
  $("#armError").hidden = true;
  try {
    const result = await api(action, data);
    // The HTTP response can arrive before the next controller snapshot.
    if (["connect","disconnect","tune-motor"].includes(action) && data.state_revision === state.state_revision) {
      awaitingRevision = data.state_revision;
    }
    if (action === "arm-settings") toast("Arm settings saved.");
    if (action === "read-gains" || action === "tune-motor") offlineGains = result;
    if (action === "tune-motor") toast(pretty(data.joint) + " · P verified at " + data.p + ".");
  } catch (error) {
    if (action === "read-gains" || action === "tune-motor") offlineGains = null;
    if (action === "connect") location.hash = "#setup";
    $("#armError").textContent = error.message;
    $("#armError").hidden = false;
    if ($("#setup").hidden) toast(error.message, true);
  } finally {
    pending = null;
    renderConnection();
    if (action === "disconnect" && !$("#setup").hidden && !state.connected && !state.fault) armSetup();
  }
}

function toggleArm(setup) {
  if (pending || state.transitioning || state.moving || state.mode === "ai") return;
  const data = {state_revision:state.state_revision};
  if (state.connected || state.fault) {
    confirmAction("Disconnect arm?", "Support the arm first. Disconnecting releases all six motors. The arm can drop when holding torque is removed.",
      "Release and disconnect", () => armAction("disconnect", data));
    return;
  }
  if (state.simulated) return armAction("connect", data);
  const settings = setup ? armSettings() : state.settings;
  if (!settings?.port || !settings.robot_id) {
    location.hash = "#setup";
    toast("Choose the arm’s serial port and calibration ID to connect.");
    return;
  }
  data.port = settings.port;
  data.robot_id = settings.robot_id;
  confirmAction("Connect and engage motors?",
    "Check the base and workspace. All six motors will hold their measured positions. Keep the power cutoff within reach. Support the arm before disconnecting or quitting.",
    "Connect and engage", () => armAction("connect", data));
}

$("#motors").onclick = () => toggleArm(false);
$("#recover").onclick = () => { if (state.fault) toggleArm(false); };
$("#readGains").onclick = () => {
  const settings = armSettings();
  if (settings) armAction("read-gains", {...settings, state_revision:state.state_revision});
};
form.oninput = () => {
  offlineGains = null;
  renderTuning();
};

function tuningValues() {
  return state.connected || state.simulated ? state.motor_tuning : offlineGains ?? {};
}

function renderTuning() {
  const {connected, fault, simulated} = state;
  const gains = tuningValues();
  const gain = gains[tuningJoint.value];
  const waiting = !!pending || awaitingRevision !== undefined || state.transitioning || !$("#offline").hidden;
  const ready = gain && !connected && !fault && gain.original_p > 0 && gain.original_p < 255;
  const read = $("#readGains");
  read.hidden = simulated || connected || !!fault;
  read.disabled = waiting;
  busy(read, pending === "read-gains");
  const status = $("#tuningStatus");
  status.textContent = ready ? "Editable" : connected || fault ? "Read only" : "Offline";
  status.className = "tag" + (ready ? " on" : "");
  $("#tuningGuide").textContent = fault ? "Disconnect and inspect the arm before tuning." :
    connected ? "Disconnect the arm to edit P. Motor tuning requires all six motors released." :
    !gain ? "Select a port and calibration above, then read the gains with the motors released." :
    !ready ? "The original P is outside the supported restore range. Check the servo settings." :
    simulated ? "Simulated gains reset on server restart and do not affect motion." :
    "P controls how strongly the motor corrects position errors. Changes stay on the servo.";
  newP.disabled = restoreP.disabled = $("#applyP").disabled = waiting || !ready;
  $("#tuningForm").hidden = !gain || !!fault;
  if (!gain || fault) {
    delete newP.dataset.reading;
    return;
  }
  const reading = JSON.stringify([tuningJoint.value,gain]);
  if (newP.dataset.reading !== reading) {
    newP.dataset.reading = reading;
    newP.value = gain.p <= 32 ? gain.p : "";
    $("#currentP").textContent = gain.p;
    $("#currentI").textContent = gain.i;
    $("#currentD").textContent = gain.d;
    $("#originalP").textContent = gain.original_p;
    for (const option of tuningJoint.options) {
      const value = gains[option.value];
      option.text = pretty(option.value) + (value && value.p !== value.original_p ? " · P " + value.p : "");
    }
  }
  tuningJoint.disabled = !!pending;
  $("#applyP").disabled = newP.disabled || !newP.validity.valid || newP.valueAsNumber === gain.p;
  restoreP.disabled = newP.disabled || gain.p === gain.original_p;
}

function confirmGain(restore) {
  const joint = tuningJoint.value;
  const gain = tuningValues()[joint];
  const settings = state.simulated ? {} : armSettings();
  if (!settings || !gain || state.connected || state.fault) return;
  const p = restore ? gain.original_p : newP.valueAsNumber;
  const data = {...settings, joint, p, previous_p:gain.p, state_revision:state.state_revision};
  const note = state.simulated ? "This changes only the simulated reading." :
    "This writes to the servo’s persistent memory. Motors stay released. Higher gains can cause vibration." +
    (joint === "gripper" ? " Check contact calibration after this change." : "");
  const trigger = restore ? restoreP : $("#applyP");
  confirmAction(pretty(joint) + " · P " + gain.p + " → " + p + "?", note, trigger.textContent, async () => {
    busy(trigger, true);
    await armAction("tune-motor", data);
    busy(trigger, false);
  });
}
tuningJoint.onchange = newP.oninput = renderTuning;
$("#tuningForm").onsubmit = event => {
  event.preventDefault();
  if (!$("#applyP").disabled) confirmGain(false);
};
restoreP.onclick = () => confirmGain(true);
$("#scan").onclick = () => {
  $("#armError").hidden = true;
  armSetup();
};
$("#saveArm").onclick = () => {
  const settings = armSettings();
  if (settings) armAction("arm-settings", settings);
};
form.onsubmit = event => {
  event.preventDefault();
  toggleArm(true);
};

function showTests(open) {
  $("#axes").hidden = open;
  $("#jointTests").hidden = !open;
  $("#manualView").setAttribute("aria-pressed", !open);
  $("#testView").setAttribute("aria-pressed", open);
}
$("#manualView").onclick = () => showTests(false);
$("#testView").onclick = () => showTests(true);

function renderTest() {
  const check = state.joint_test;
  const running = check?.status === "running";
  const canRun = state.mode === "manual" && !state.transitioning && !state.moving && !submitted;
  run.disabled = !running && !canRun;
  busy(run, submitted && !running);
  const label = running ? "Stop test" : submitted ? "Starting…" : "Run test";
  if (run.textContent !== label) {
    run.textContent = label;
    run.className = running ? "stop" : "primary";
  }
  choice.disabled = running || !!submitted;
  $("#manualView").disabled = running;
  const signature = JSON.stringify([check, state.mode, state.connected, state.transitioning, choice.value, canRun, submitted]);
  if (signature === lastResult) return;
  lastResult = signature;
  const phases = {outbound:"Moving", hold:"Holding", return:"Returning"};
  const status = $("#testStatus");
  const result = check?.status;
  const count = check?.results.length;
  status.className = "";
  if (running) {
    status.textContent = `${phases[check.phase]} · ${pretty(check.joint)} · ${count + 1} of ${check.selection === "all" ? 6 : 1}`;
    status.className = "active";
  } else if (state.transitioning) {
    status.textContent = "Verifying motor state…";
  } else if (submitted) {
    status.textContent = "Waiting for the arm…";
  } else if (result === "failed" || result === "stopped") {
    const detail = result === "stopped" ? "Check the current pose before moving again." :
      state.fault ? "Test ended. See the arm fault above." : check.error;
    status.textContent = `${pretty(check.joint)} · ${pretty(result)} · ${pretty(check.phase)}. ${detail}`;
    status.className = "warning";
  } else if (state.fault) status.textContent = "Resolve the arm fault before testing.";
  else if (!state.connected) status.textContent = state.simulated ? "Choose Start simulation to test a joint." : "Choose Connect arm to get started.";
  else if (state.team_task_id) status.textContent = "Revoke control before testing.";
  else if (state.inspector_active) status.textContent = "Wait for the inspector move to finish.";
  else if (result === "passed") {
    status.textContent = count === 1 ? "Last test · " + pretty(check.joint) + " passed and returned." : "All six joints passed and returned.";
    status.className = "active";
  } else if (canRun) {
    const scope = choice.value === "all" ? "all six joints" : pretty(choice.value).toLowerCase();
    status.textContent = `Ready to test ${scope}. Clear the workspace and keep the gripper empty.`;
  } else status.textContent = "Waiting for the arm…";

  const rows = Object.keys(state.joints).map(name => {
    const active = name === check?.joint;
    const reading = check?.results.find(row => row.joint === name);
    const data = reading || (active ? check : null);
    const label = reading ? "Passed" : active ? (running ? phases[check.phase] : pretty(result)) : "—";
    const row = el("tr");
    if (active && running) row.className = "testing";
    for (const value of [pretty(name), data?.start, data?.moved, data?.returned]) row.append(el("td", value ?? "—"));
    const cell = el("td");
    cell.append(el("span", label, reading ? "tag success" : active ? "tag " + result : "muted"));
    row.append(cell);
    return row;
  });
  $("#measurements").replaceChildren(...rows);
}

choice.onchange = renderTest;
run.onclick = () => {
  if (state.joint_test?.status === "running") return stop();
  const joint = choice.value, state_revision = state.state_revision;
  const title = joint === "all" ? "Test all six joints?" : `Test ${pretty(joint).toLowerCase()}?`;
  const scope = joint === "all" ? "All six joints will move one at a time." : "Only the selected joint will move.";
  confirmAction(title, scope + " Clear the workspace and empty the gripper. Use Stop test to interrupt the sequence and request a position hold. Motors stay engaged.", "Start test", async () => {
    submitted = true;
    renderTest();
    try {
      await api("test-joints", {joint, state_revision});
    } finally {
      submitted = false;
      if ($("#offline").hidden) renderTest();
    }
  });
};

const calibrationButtons = document.querySelectorAll("[data-calibrate]");
let calibrating = false;

function renderGrip(previous) {
  const {gripper_contact:contact, gripper_history:history, gripper_calibration:phase, simulated} = state;
  const manual = state.mode === "manual" && !state.moving && !state.transitioning && !state.readings_stale;
  const label = phase ? "Stop calibration" : contact.ready ? "Recalibrate contact" : "Calibrate contact";
  for (const button of calibrationButtons) {
    button.hidden = !state.connected || simulated || !contact.protection_verified;
    button.disabled = !phase && (!manual || calibrating || contact.contact_latched);
    busy(button, calibrating && !phase);
    if (button.textContent !== label) {
      button.textContent = label;
      button.className = phase ? "stop" : contact.ready ? "" : "primary";
    }
  }
  if (previous?.connected === state.connected && previous.simulated === simulated &&
      previous.mode === state.mode && previous.gripper_calibration === phase &&
      previous.state_revision === state.state_revision &&
      JSON.stringify(previous.gripper_contact) === JSON.stringify(contact)) return;
  const badge = $("#gripStatus");
  badge.className = !state.connected ? "tag" : contact.contact_latched ? "tag contact" : phase || contact.ready ? "tag ready" : "tag";
  badge.textContent = phase || (!state.connected ? "Offline" : contact.contact_latched ? "Contact recorded" : simulated ? "Simulation" : contact.ready ?
    `Ready · ${contact.min_position}–${contact.max_position}%` :
    contact.protection_verified ? "Not calibrated" : "Check protection");
  $("#gripGuide").textContent = !state.connected ? "Connect the arm to check gripper feedback." :
    contact.contact_latched ? "Contact recorded. Closing is locked until a measured opening confirms release." : simulated ?
    "In Server Inspector → MCP tools, preview a gripper move with preview_joint_move and Detect contact. Use move_joint to try it on a virtual object at 30%." :
    phase ? "Keep the jaws clear. Stopping leaves the saved reference unchanged." :
    !contact.protection_verified ? contact.reason :
    contact.ready ? "Use Detect contact for a closing move inside this range. Recalibrate if the mechanism changes." :
    state.mode !== "manual" ? "Switch to Manual mode to calibrate contact detection." :
    "Measure normal current and load with empty jaws. The gripper runs both passes automatically.";
  const list = $("#gripHistory");
  list.replaceChildren(...history.map(move => {
    const row = el("div", undefined, "between");
    const detail = el("div");
    const status = move.outcome === "interrupted" ? "error" : move.outcome === "contact_detected" ? "waiting" : "";
    detail.append(el("strong", `${move.start_position}% → ${move.position}%`), ` · target ${move.target}%`,
      el("div", `Peak current ${move.peak_current} · Peak load ${move.peak_load} · ${move.samples} samples`, "muted"));
    row.append(detail, el("span",pretty(move.outcome),"tag " + status));
    return row;
  }));
  if (!history.length) list.append(el("div", "No gripper moves yet.", "muted"));
}

function calibrateGripper() {
  if (state.gripper_calibration) return stop();
  const state_revision = state.state_revision;
  confirmAction("Calibrate contact detection?",
    "Empty the jaws and keep hands and objects clear. Only the gripper moves. It runs two passes from 90% to 10% open, then reopens to 85%. Watch both passes and stop if anything interferes. The reference is saved only at the end.",
    "Start calibration", async () => {
      calibrating = true;
      renderGrip(state);
      try {
        await api("calibrate-gripper", {state_revision});
        toast("Contact calibration complete. Empty travel reference saved.");
      } finally {
        calibrating = false;
        if ($("#offline").hidden) renderGrip(state);
      }
    });
}
for (const button of calibrationButtons) button.onclick = calibrateGripper;

const previewButton = $("#openPreview");
const mm = value => (Math.round(value * 10) / 10).toFixed(1);

function renderPosition(previous) {
  const pose = state.gripper_position_mm;
  $("#gripperPose").hidden = !pose;
  previewButton.disabled = !pose || state.moving;
  if (previewButton.disabled || previous?.state_revision !== state.state_revision) {
    if ($("#modal").open && $(".move-preview")) $("#modal").close();
  }
  const joint = $("#modal[open] .move-preview select")?.value;
  if (joint && previous.joints[joint].position !== state.joints[joint].position) {
    $("#currentPosition").textContent = state.joints[joint].position;
  }
  if (joint) checkPreviewPose(reviewedStart(previous).start_encoders);
  if (!pose) return;
  const elevation = state.gripper_orientation.elevation_deg;
  if (elevation === previous?.gripper_orientation?.elevation_deg &&
      JSON.stringify(pose) === JSON.stringify(previous?.gripper_position_mm)) return;
  $("#xyz").replaceChildren(...Object.entries(pose).map(([axis,value]) => {
    const reading = el("span", axis.toUpperCase() + " ");
    reading.append(el("strong", mm(value)), " mm");
    return reading;
  }), el("span", `Tip elevation ${elevation}°`));
}

export function orientationSummary(result) {
  const from = result.gripper_orientation.elevation_deg;
  const to = result.predicted_gripper_orientation.elevation_deg;
  return `Tip elevation ${from}° → ${to}°. Tip direction changes ${result.predicted_approach_change_deg}° · Jaw axis changes ${result.predicted_jaw_opening_change_deg}°`;
}

function checkPreviewPose(start) {
  const coverage = $("#prediction .coverage");
  if (coverage && Object.entries(start).some(([name, value]) => state.joints[name].encoder !== value)) {
    coverage.replaceWith(el("p", "The arm pose changed. Calculate a new preview to check coverage.", "warning"));
  }
}

function prediction(result) {
  if (result.rejection_reason) return el("p", result.rejection_reason, "warning");
  const box = el("div");
  const table = el("table");
  const head = table.createTHead().insertRow();
  for (const label of ["Axis", "From", "Preview", "Change"]) head.append(el("th", label));
  const body = table.createTBody();
  for (const [axis, value] of Object.entries(result.predicted_gripper_displacement_mm)) {
    const row = body.insertRow();
    row.append(el("th", axis.toUpperCase()), el("td", mm(result.gripper_position_mm[axis])),
      el("td", mm(result.predicted_gripper_position_mm[axis])), el("td", (value >= 0.05 ? "+" : "") + mm(value)));
  }
  const unit = unitSuffix(result.unit);
  box.append(el("h3", "Estimated position · mm"),
    el("p", `Preview at ${clock(Date.now())} · From ${result.position}${unit} to ${result.target}${unit}`, "muted"), table,
    el("p", orientationSummary(result)));
  if (result.motion_warning) box.append(el("p", result.motion_warning, "warning"));
  if (result.joint === "gripper") box.append(el("p", "Jaw movement leaves the gripper reference point fixed.", "muted"));
  const links = Object.entries(result.max_link_displacement_mm);
  if (links.length) {
    const details = el("details");
    details.append(el("summary", "Estimated movement by part"));
    for (const [name,offset] of links.reverse()) {
      const label = name === "gripper" ? "Moving jaw" : name === "wrist_roll" ? "Wrist roll and fixed jaw" : pretty(name);
      const row = el("div",undefined,"between");
      row.append(el("span",label),el("strong",mm(offset) + " mm"));
      details.append(row);
    }
    details.append(el("p","Maximum offset from the starting pose in the 3D model. Excludes cables, objects and payload.","muted"));
    for (const [kind, label] of [
      ["new", "Review new 0 mm samples"],
      ["changing_at_start", "Review changing pairs starting at 0 mm"],
      ["fixed_at_start", "Unchanged relative pose at 0 mm"]
    ]) {
      const pairs = (result.model_link_gaps || []).filter(gap => gap.sampled_zero === kind);
      if (pairs.length) {
        const names = pairs.map(gap => gap.links.map(pretty).join(" ↔ ")).join(", ");
        details.append(el("p", label + " · " + names, kind === "fixed_at_start" ? "muted" : "warning"));
      }
    }
    if (result.model_sweep) {
      const {bounds_mm, limiting_pair:pair, covered_pairs:pairs} = result.model_sweep;
      const boxRanges = Object.entries(bounds_mm).map(([axis,range]) => axis.toUpperCase() + " " + range.join(" to "));
      details.append(el("p", "Swept box · Base frame, mm"), el("p", boxRanges.join(" · "), "muted"));
      if (pair && pairs?.length) {
        const limit = pair.lower_bound_mm ? pair.lower_bound_mm + " mm" : "0 mm · inconclusive";
        details.append(el("p", `Lowest modeled bound across ${pairs.length} changing pairs · ${limit}`),
          el("p", `Limiting pair · ${pair.links.map(pretty).join(" ↔ ")} · Start ${pair.start_mm} mm`, "muted"));
      } else details.append(el("p", "Modeled pair coverage unavailable.", "muted"));
      details.append(el("p", "Excluded hinge · " + result.excluded_hinges.map(pretty).join(", ") + ". Physical uncertainty unknown.", "muted"));
    }
    box.append(details);
  }
  return box;
}

previewButton.onclick = () => {
  const panel = $("#previewForm").content.firstElementChild.cloneNode(true);
  dialog("Preview move", panel);
  const {joint, angle} = panel.elements;
  const output = $("#prediction");
  for (const name of Object.keys(state.joints)) joint.add(new Option(pretty(name), name));
  joint.value = "shoulder_lift";
  joint.onchange = () => {
    const {min,max,position,unit} = state.joints[joint.value];
    const suffix = unitSuffix(unit);
    $("#targetUnit").textContent = "Target (" + suffix + ")";
    const current = el("span", position);
    current.id = "currentPosition";
    $("#jointLimits").replaceChildren("Current ", current, `${suffix} · Range ${min}${suffix} to ${max}${suffix}`);
    Object.assign(angle, {min, max, value:position});
    output.replaceChildren();
  };
  joint.onchange();
  angle.select();
  angle.oninput = () => output.replaceChildren();
  panel.onsubmit = async event => {
    event.preventDefault();
    const pending = el("span", "Calculating…", "muted");
    output.replaceChildren(pending);
    try {
      const result = await api("preview", {joint:joint.value, target:angle.valueAsNumber, state_revision:state.state_revision});
      pending.replaceWith(prediction(result));
      checkPreviewPose(result.start_encoders);
    } catch (error) {
      pending.replaceWith(el("p",error.message,"warning"));
    }
  };
};

export function updateFollower(next, stopMotion) {
  const previous = state;
  state = next;
  if (awaitingRevision !== state.state_revision || previous?.arm_context.launch_id !== state.arm_context.launch_id) awaitingRevision = undefined;
  if (state.connected || previous?.connected || previous?.arm_context.launch_id !== state.arm_context.launch_id) offlineGains = null;
  stop = stopMotion;
  if (!previous) {
    for (const name of Object.keys(state.joints)) {
      choice.add(new Option(pretty(name), name));
      tuningJoint.add(new Option(pretty(name), name));
    }
    choice.add(new Option("All six joints", "all"));
  }
  if (state.joint_test?.status === "running" && previous?.joint_test?.status !== "running") {
    choice.value = state.joint_test.selection;
    showTests(true);
  }
  renderConnection();
  renderPosition(previous);
  renderTest();
  renderGrip(previous);
  if ((previous?.connected || previous?.fault) && !state.connected && !state.fault && location.hash === "#setup") armSetup();
}
