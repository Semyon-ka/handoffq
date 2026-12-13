"use strict";

const $ = id => document.getElementById(id);
const token = location.hash.slice(1);
const states = {
  review: "In review", ready: "Ready", blocked: "Blocked", running: "Running",
  accepted: "Accepted", uncertain: "Uncertain", rejected: "Changes requested", unsent: "Unsent"
};
let data, selected, version = 0, busy = false, notification;
const node = (tag, cls, text) => {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (text !== undefined) item.textContent = text;
  return item;
};
const badge = state => node("span", "state " + state, states[state] || state);
const button = (text, fn, cls) => {
  const item = node("button", cls, text);
  item.type = "button";
  item.onclick = fn;
  return item;
};
function error(message) {
  $("error").textContent = message;
  $("error").hidden = !message;
}
function notify(text) {
  clearTimeout(notification);
  $("notice").textContent = text;
  notification = setTimeout(() => { $("notice").textContent = ""; }, 3400);
}
async function request(path, payload) {
  const options = {headers: {Authorization: "Bearer " + token}};
  if (payload) {
    options.headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(payload);
  }
  const response = await fetch("/api/" + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}
function visible() {
  const state = $("filter").value, search = $("search").value.toLowerCase();
  return data.tasks.filter(t => (!state || t.state === state) &&
    [t.id, t.lane, t.spec.prompt].join(" ").toLowerCase().includes(search));
}
function list() {
  const nodes = visible().map(task => {
    const item = button("", () => choose(task), "task");
    item.setAttribute("aria-current", String(task.id === selected));
    const top = node("div", "spread");
    top.append(node("span", "task-name", task.id), badge(task.state));
    const tail = task.waiting.length ? "Waiting for " + task.waiting.join(", ") :
      task.lane + " lane" + (task.spec.needs.length ? " · " + task.spec.needs.length + " inputs" : "");
    item.append(top, node("span", "sub", tail));
    return item;
  });
  $("tasks").replaceChildren(...(nodes.length ? nodes : [node("p", "quiet", "No matching tasks.")]));
}
function history() {
  const rows = [...data.events].reverse().map(event => {
    const row = node("div", "event");
    const timestamp = node("time", "stamp", new Date(event.time).toISOString().slice(11, 19));
    timestamp.title = event.time;
    const note = ["review", "accepted"].includes(event.state) && /^[a-f0-9]{64}$/.test(event.note) ?
      "Receipt " + event.note.slice(0, 12) : event.note || "";
    row.append(timestamp, node("code", "", event.task), badge(event.state), node("span", "quiet", note));
    return row;
  });
  $("events").replaceChildren(...(rows.length ? rows : [node("p", "quiet", "No attempts yet.")]));
}
function promptForChanges(task, row, controls) {
  const form = node("div");
  form.id = "feedback";
  const label = node("label", "", "What should the next worker change?");
  const message = node("textarea");
  message.rows = 3;
  message.maxLength = 2000;
  message.placeholder = "Describe the missing detail…";
  label.append(message);
  const send = button("Send feedback", () => {
    if (!message.value.trim()) { message.focus(); return; }
    change("reject", task.id, row.receipt, message.value.trim());
  }, "primary");
  const actions = node("div", "actions");
  actions.append(send, button("Cancel", () => { form.replaceWith(controls); controls.lastChild.focus(); }));
  form.append(label, actions);
  controls.replaceWith(form);
  message.focus();
}
async function choose(task) {
  const current = ++version;
  selected = task?.id;
  list();
  const panel = $("detail");
  panel.replaceChildren();
  if (!task) { panel.append(node("p", "quiet", "Choose another filter to see tasks.")); return; }
  const top = node("div", "spread");
  top.append(node("h2", "", task.id), badge(task.state));
  panel.append(top);
  const section = (name, value) => panel.append(node("h3", "", name), node("p", "prose", value));
  section("Task", task.spec.prompt);
  section("Acceptance criteria", task.spec.criteria);
  if (task.waiting.length) section("Requires approval", task.waiting.join(", "));
  let row;
  if (task.attempt) {
    try {
      row = await request("task/" + task.id);
      if (version !== current) return;
      if (row.id !== task.attempt || row.receipt !== task.receipt ||
          (row.state !== task.state && !(task.state === "ready" && ["rejected","unsent"].includes(row.state)))) {
        throw new Error("The task changed. Refresh to see the latest attempt.");
      }
    } catch (e) { if (version === current) error(e.message); return; }
    if (row.request.feedback) section("Previous feedback", row.request.feedback);
    for (const [id, input] of Object.entries(row.request.inputs)) {
      const details = node("details");
      details.append(node("summary", "", "Approved input · " + id),
        node("p", "prose", input.result), node("code", "", input.receipt));
      panel.append(details);
    }
    if (row.result) {
      const box = node("div", "result"), head = node("div", "spread");
      head.append(node("h3", "", row.state === "rejected" ? "Previous result" : "Worker result"),
        node("code", "quiet", row.request.worker));
      box.append(head, node("p", "prose", row.result));
      panel.append(box);
    }
    if (row.reason) section(row.state === "rejected" ? "Changes requested" : "Operator note", row.reason);
    const info = node("details");
    info.append(node("summary", "", row.receipt ? "SHA-256 · " + row.receipt.slice(0, 12) : "Attempt details"),
      node("code", "", "Attempt " + row.id));
    if (row.receipt) info.append(node("code", "", row.receipt));
    if (row.request.adapter) info.append(node("code", "", JSON.stringify(row.request.adapter)));
    panel.append(info);
  }
  const actions = node("div", "actions");
  if (task.state === "review") {
    actions.append(button("Approve result", () => change("accept", task.id, row.receipt), "primary"),
      button("Request changes", () => promptForChanges(task, row, actions)));
  } else if (task.state === "ready" && data.demo) {
    actions.append(button("Run offline worker", () => change("run", task.id), "primary"));
  } else if (task.state === "ready") {
    section("Ready for a worker", "Start a trusted worker from the CLI in the " + task.lane + " lane.");
  } else if (["running","uncertain"].includes(task.state)) {
    section("Check the attempt", "Verify the outcome in the CLI before taking recovery actions.");
  }
  panel.append(actions);
}
function guide() {
  if (!data.demo) return;
  const [writer, , editor] = data.tasks;
  let hint = "Review the next result. Only accepted inputs reach the editor.";
  if (writer.state === "review" && !data.events.some(e => e.task === "changes" && e.state === "rejected"))
    hint = "The draft missed UTC. Request changes, mention the timezone, then run the offline worker.";
  else if (data.tasks.some(t => t.state === "ready"))
    hint = "Select a ready task and run the offline worker. No network or API key is needed.";
  else if (editor.state === "accepted") hint = "All tasks accepted. Open the final task to inspect its approved inputs.";
  $("hint").textContent = hint;
}
async function change(action, task, receipt, reason) {
  if (busy) return;
  busy = true;
  try {
    await request("action", {action, task, receipt, reason});
    $("search").value = "";
    $("filter").value = "";
    await load(action === "accept" || action === "reset" ? null : task);
    notify({accept:"Result approved", reject:"Changes requested", run:"Result ready for review", reset:"Demo reset"}[action]);
  } catch (e) { error(e.message); }
  finally { busy = false; }
}
async function load(preferred) {
  error("");
  const current = ++version;
  try {
    const latest = await request("board");
    if (current !== version) return;
    data = latest;
    const tasks = data.tasks, done = tasks.filter(t => t.state === "accepted").length;
    const count = state => tasks.filter(t => t.state === state).length;
    $("name").textContent = data.name;
    $("mode").textContent = data.demo ? "Offline demo" : "Local queue";
    $("coach").hidden = !data.demo;
    $("description").textContent = count("review") + " in review · " + count("ready") +
      " ready · " + count("blocked") + " blocked" + (count("uncertain") ? " · " + count("uncertain") + " uncertain" : "");
    $("meter").max = tasks.length;
    $("meter").value = done;
    $("percent").textContent = Math.round(done / tasks.length * 100) + "%";
    $("complete").textContent = done + " of " + tasks.length + " accepted";
    $("search").hidden = tasks.length <= 6;
    guide();
    history();
    const results = visible();
    await choose(results.find(t => t.id === preferred) || results.find(t => t.state === "review") ||
      results.find(t => t.state === "ready") || results.at(-1));
  } catch (e) { error(e.message); }
}
for (const state of ["review", "ready", "blocked", "accepted", "running", "uncertain"])
  $("filter").add(new Option(states[state], state));
$("refresh").onclick = () => load(selected);
$("reset").onclick = () => change("reset");
$("filter").onchange = $("search").oninput = () => { if (data) choose(visible()[0]); };
load();
