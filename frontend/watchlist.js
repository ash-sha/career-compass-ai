/* Same-origin UI. Render every remote value as text and validate links again in the browser. */
const base = "/api/watchlist";
const find = (id) => document.getElementById(id);
let workspace = { watchlists: [], organisations: [], sources: [] };
let active = null;
let resultRequest = 0;
let currentVacancies = [];

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(label, address) {
  if (!address) return element("span");
  try {
    const url = new URL(address);
    if (url.protocol !== "https:" || url.username || url.password) return element("span");
    const anchor = element("a", label);
    anchor.href = url.href;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    return anchor;
  } catch {
    return element("span");
  }
}

async function api(path, method = "GET", payload = {}) {
  const options = method === "GET" ? {} : {
    method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
  };
  const url = path.startsWith("/admin/") ? "/api" + path : base + path;
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.detail || "The local request failed.");
  }
  return response.json();
}

async function perform(control, operation) {
  control.disabled = true;
  find("watch-status").textContent = "Working…";
  try {
    const message = await operation();
    find("watch-status").textContent = message || "Saved.";
  } catch (error) {
    find("watch-status").textContent = error.message;
  } finally {
    control.disabled = false;
  }
}

function button(label, operation) {
  const control = element("button", label, "outline-button");
  control.type = "button";
  control.addEventListener("click", () => perform(control, operation));
  return control;
}

function dialog(title, nodes) {
  find("watch-dialog-title").textContent = title;
  find("watch-dialog-body").replaceChildren(...nodes);
  if (!find("watch-dialog").open) find("watch-dialog").showModal();
}

function readable(value) {
  return String(value || "unknown").replaceAll("_", " ");
}

function evidencePanel(job) {
  const details = element("details");
  details.append(element("summary", "Career relevance explanation"),
    element("p", `${job.category} · ${job.score}/100 relevance · ${job.coverage}% weighted evidence coverage`));
  for (const [name, factor] of Object.entries(job.factors)) {
    const value = factor.value === null ? readable(factor.state) : `${Math.round(factor.value * 100)}% alignment`;
    details.append(element("h4", `${readable(name)} · ${value} · weight ${factor.weight}`));
    if (factor.evidence?.excerpt) {
      details.append(element("p", factor.evidence.excerpt), link("Supporting excerpt", factor.evidence.url));
    }
  }
  if (job.unverified_skills.length) details.append(element("p", "Skills not evidenced in this listing: " + job.unverified_skills.join(", ")));
  if (job.missing_profile.length) details.append(element("p", "Preferences not supplied: " + job.missing_profile.join(", ")));
  if (job.missing_vacancy.length) details.append(element("p", "Vacancy information unavailable: " + job.missing_vacancy.join(", ")));
  return details;
}

function immigrationPanel(evidence) {
  const details = element("details");
  details.append(element("summary", "UKRI, sponsorship and research evidence"),
    element("p", `UKRI host-list match: ${readable(evidence.host.status)}${evidence.host.name ? " · " + evidence.host.name : ""}`),
    element("p", `Vacancy sponsorship: ${readable(evidence.sponsorship)}`),
    element("p", `Global Talent research pathway: ${readable(evidence.global_talent)}`));
  if (evidence.host.url) details.append(link("Official host snapshot" + (evidence.host.updated ? " · " + evidence.host.updated : ""), evidence.host.url));
  if (evidence.host.alias_source) details.append(link("Verified name evidence", evidence.host.alias_source));
  if (evidence.host.candidates?.length) details.append(element("p", "Names to review: " + evidence.host.candidates.join(", ")));
  if (evidence.guidance) details.append(link("Official pathway guidance", evidence.guidance.url));
  for (const funder of evidence.endorsed_funders) details.append(link("Endorsed funder · " + funder.name, funder.source_url));
  const groups = [
    ["Sponsorship", evidence.visa_evidence], ["Funding", evidence.funding_evidence],
    ["KTP", evidence.ktp_evidence], ["Doctoral", evidence.doctoral_evidence],
    ...Object.entries(evidence.details).map(([name, item]) => [readable(name), [item]])
  ];
  for (const [name, items] of groups) {
    if (!items.length) continue;
    details.append(element("h4", name));
    for (const item of items) {
      details.append(element("p", item.excerpt), link(`Source · ${item.scope}${item.observed_at ? " · " + item.observed_at.slice(0, 10) : ""}`, item.url));
    }
  }
  details.append(element("p", "Pathway information still needed: " + evidence.missing_pathway_evidence.join(" · ")));
  return details;
}

function vacancyDetails(job) {
  const nodes = [
    element("p", `Status: ${job.status}. Deadline: ${job.deadline || "unknown"}.`),
    element("p", `Sponsorship: ${job.career_evidence ? readable(job.career_evidence.sponsorship) : job.sponsorship || "unknown"}.`),
    element("p", `First seen: ${job.first_seen || "preview only"}`),
    element("p", `Last seen: ${job.last_seen || "preview only"}`),
    link("Official vacancy", job.detail_url),
  ];
  if (job.application_url) nodes.push(link("Official application", job.application_url));
  const raw = element("details");
  raw.append(element("summary", "Original vacancy excerpts"));
  raw.open = !job.career_evidence;
  for (const [field, evidence] of Object.entries(job.evidence.fields)) {
    raw.append(element("h4", field.replaceAll("_", " ")), element("p", evidence.excerpt));
    if (evidence.url && evidence.url !== job.evidence.url) raw.append(link("Detail-page evidence", evidence.url));
  }
  raw.append(link("Collection evidence", job.evidence.url));
  if (job.career_evidence) nodes.push(evidencePanel(job), immigrationPanel(job.career_evidence));
  nodes.push(raw);
  return nodes;
}

function showRun(title, result) {
  const summary = [
    element("p", `${result.fixture ? "Saved fixture · " : ""}${result.status} · ${result.message}`),
  ];
  if (result.inspection) {
    const info = result.inspection;
    summary.push(element("p", [info.category, info.http_status && `HTTP ${info.http_status}`,
      info.content_type, info.platform, info.suggested_adapter && `${info.suggested_adapter.replaceAll("_", " ")} suggested`, info.redirects !== undefined && `${info.redirects} redirects`,
      info.structured_jobposting && "JobPosting detected", info.pagination && "Pagination detected"
    ].filter(Boolean).join(" · ")));
    for (const portal of info.linked_platforms || []) {
      const row = element("p", `${portal.platform} linked by this page. Separate approval required. `);
      row.append(link(portal.label || portal.url, portal.url));
      summary.push(row);
    }
    if (info.pagination_transport) summary.push(element("p", `Pagination: ${info.pagination_transport.replaceAll("_", " ")}`));
    for (const item of info.links || []) {
      const row = element("p");
      row.append(link(item.title || item.url, item.url));
      summary.push(row);
    }
  }
  if (result.pages !== undefined) {
    summary.push(element("p", `${result.listings_observed} listings · ${result.pages} of ${result.pages_requested ?? result.pages} pages processed · ${result.details} detail pages · ${result.detail_reuses} reused`));
    if (result.unique_vacancies !== undefined) summary.push(element("p",
      `${result.unique_vacancies} unique vacancies · ${result.duplicate_listings} repeated listings · ${result.pagination_remaining ? "more pages indicated" : "no further page indicated"}`));
    if (result.confirmed_empty) summary.push(element("p", "Verified empty result"));
  }
  if (result.ready_for_approval !== undefined) summary.push(element("p", result.ready_for_approval
    ? "Preview available for administrator review" : "Preview requires configuration review"));
  if (result.counts) {
    const counts = Object.entries(result.counts).map(([name, count]) => `${count} ${name}`).join(" · ");
    summary.push(element("p", counts));
  }
  for (const job of result.vacancies) {
    const section = element("details");
    section.append(element("summary", job.title), ...vacancyDetails(job));
    summary.push(section);
  }
  dialog(title, summary);
}

function configForm(source) {
  const form = element("form", undefined, "form-grid");
  const saved = source.selectors || source.inspection?.suggestion ||
    {adapter_type: source.inspection?.suggested_adapter || "static_html"};
  const {rows, title, detail, fields, ...advanced} = saved;
  const adapterLabel = element("label", "Adapter");
  const adapterChoice = element("select");
  adapterChoice.name = "adapter_type";
  for (const [value, label] of [["static_html", "Static HTML"], ["jobposting", "JobPosting JSON-LD"]]) {
    const option = element("option", label);
    option.value = value;
    adapterChoice.append(option);
  }
  adapterChoice.value = advanced.adapter_type || "static_html";
  delete advanced.adapter_type;
  adapterLabel.append(adapterChoice);
  form.append(adapterLabel);
  for (const [name, description] of [
    ["rows", "Listing row selector"], ["title", "Title selector"], ["detail", "Detail link selector"],
    ["fields", "Optional field selectors (JSON)"], ["advanced", "Detail fields and limits (JSON)"]
  ]) {
    const label = element("label", description);
    const input = document.createElement(["fields", "advanced"].includes(name) ? "textarea" : "input");
    input.name = name;
    input.required = ["fields", "advanced"].includes(name);
    input.value = name === "fields" ? JSON.stringify(fields || {}, null, 2) :
      name === "advanced" ? JSON.stringify(advanced, null, 2) : {rows, title, detail}[name] || "";
    label.append(input);
    form.append(label);
  }
  const submit = element("button", "Save selector revision", "primary-button");
  submit.type = "submit";
  const dryRun = element("button", "Preview candidate", "outline-button");
  dryRun.type = "submit";
  form.append(submit, dryRun);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    perform(event.submitter, async () => {
      const values = Object.fromEntries(new FormData(form));
      values.fields = JSON.parse(values.fields);
      const options = JSON.parse(values.advanced);
      delete values.advanced;
      const candidate = {...options, ...values};
      if (event.submitter === dryRun) {
        const result = await api(`/sources/${source.id}/preview-candidate`, "POST", candidate);
        await refresh();
        showRun("Candidate preview", result);
        return result.message;
      }
      await api(`/sources/${source.id}/config`, "PUT", candidate);
      await refresh();
      return "Configuration saved. Run a preview to inspect its vacancies.";
    });
  });
  return form;
}

function sourceCard(source) {
  const card = element("article", undefined, "watch-card");
  const path = `/sources/${source.id}`;
  const actions = element("div", undefined, "watch-actions");
  card.append(link(source.url, source.url), element("p", `${source.state.replaceAll("_", " ")} · every ${source.interval_hours} h`),
    element("p", `Last successful scan: ${source.last_success || "never"}`), actions);
  if (source.inspection?.platform) card.append(element("p", `Detected platform: ${source.inspection.platform}`));
  for (const portal of source.inspection?.linked_platforms || []) {
    const note = element("p", `Linked ${portal.platform} portal · approval required `);
    note.append(link("View portal", portal.url));
    card.append(note);
  }
  if (source.inspection && !source.inspection.suggested_adapter) {
    card.append(element("p", `Inspection: ${source.inspection.category.replaceAll("_", " ")}`));
  }
  if (source.adapter_key) card.append(element("p", `${source.adapter_key === "jobposting" ? "JobPosting JSON-LD" : "Static HTML"} · revision ${source.revision}`));
  const lastCollection = source.runs.find((run) => run.mode === "collection");
  if (lastCollection) card.append(element("p",
    `Last collection attempt: ${lastCollection.finished_at} · ${lastCollection.status} · ${lastCollection.listings_observed ?? lastCollection.vacancy_count} observed · ${lastCollection.detail_pages ?? 0} details`));
  const coverageRun = source.runs.find((run) => run.coverage);
  const latestCoverage = coverageRun?.coverage;
  if (latestCoverage && latestCoverage.pages_requested !== undefined) card.append(element("p",
    `${coverageRun.listing_pages} of ${latestCoverage.pages_requested} pages processed · ${latestCoverage.unique_vacancies} unique · ${latestCoverage.duplicate_listings} repeated · ${latestCoverage.pagination_remaining ? "further pages indicated" : "no further page indicated"}`));
  if (latestCoverage?.confirmed_empty) card.append(element("p", "Verified empty result"));
  if (!lastCollection && !latestCoverage?.confirmed_empty && !latestCoverage?.unique_vacancies) {
    card.append(element("p", "Vacancy count unknown"));
  }
  if (source.runs[0]) {
    const run = source.runs[0];
    card.append(element("p", `Latest ${run.mode} · ${run.status} · ${run.message}`));
    const history = element("details");
    history.append(element("summary", "Recent runs"));
    for (const attempt of source.runs) {
      history.append(element("p", `${attempt.finished_at} · ${attempt.mode} · ${attempt.status} · ${attempt.message}`));
    }
    card.append(history);
  }
  const inspectionLabel = element("label", "I verified this official source and that inspection is permitted ");
  const confirmed = document.createElement("input");
  confirmed.type = "checkbox";
  confirmed.checked = Boolean(source.rights_confirmed);
  inspectionLabel.append(confirmed);
  card.append(inspectionLabel);
  actions.append(button("Inspect source", async () => {
    const result = await api(path + "/inspect", "POST", {confirmed: confirmed.checked});
    await refresh();
    showRun("Source inspection", result);
    return result.message;
  }));
  if (source.inspection && source.inspection.category !== "restricted") {
    const options = element("details");
    options.append(element("summary", "Configure adapter"), configForm(source));
    card.append(options);
  }
  const addRun = (label, mode) => actions.append(button(label, async () => {
    const result = await api(path + "/run/" + mode, "POST");
    await refresh();
    showRun(label, result);
    return result.message;
  }));
  const addState = (label, transition) => actions.append(button(label, async () => {
    const result = await api(path + "/state/" + transition, "POST");
    await refresh();
    return `Source ${result.state}.`;
  }));
  if (["configured", "tested", "needs_review"].includes(source.state) && source.revision) addRun("Preview vacancies", "preview");
  if (source.state === "tested") addState("Approve configuration", "approve");
  if (source.can_restore && ["configured", "tested", "needs_review"].includes(source.state)) {
    addState("Restore approved revision", "restore");
  }
  if (["approved", "paused"].includes(source.state)) addState("Enable source", "enable");
  if (["enabled", "approved"].includes(source.state)) addState("Pause source", "pause");
  if (source.state === "enabled") addRun("Collect now", "collection");
  return card;
}

function renderEmployers() {
  const sourcePanel = find("watch-sources");
  const memberships = find("watch-members");
  sourcePanel.replaceChildren();
  memberships.replaceChildren();
  if (!workspace.organisations.length) sourcePanel.append(element("p", "No employers registered."));
  const list = workspace.watchlists.find((item) => item.id === active);
  for (const organisation of workspace.organisations) {
    const group = element("section", undefined, "watch-employer");
    group.append(element("h3", organisation.name),
      element("p", `${organisation.kind.replaceAll("_", " ")} · ${organisation.country}`));
    if (organisation.ukri?.url) {
      group.append(element("p", `UKRI host-list identity: ${readable(organisation.ukri.status)}`),
        link("Official UKRI reference", organisation.ukri.url));
      if (organisation.ukri.alias_source) group.append(link("Verified alias evidence", organisation.ukri.alias_source));
    }
    for (const source of workspace.sources.filter((item) => item.organisation_id === organisation.id)) group.append(sourceCard(source));
    sourcePanel.append(group);
    if (list) {
      const member = list.members.includes(organisation.id);
      const item = element("div", undefined, "watch-actions");
      item.append(element("span", organisation.name), button(member ? "Unsubscribe" : "Subscribe", async () => {
        await api(`/lists/${list.id}/employers/${organisation.id}`, "PUT", {subscribed: !member});
        await refresh();
      }));
      memberships.append(item);
    }
  }
}

function renderLists() {
  const select = find("watchlist-select");
  const selected = workspace.watchlists.find((item) => item.id === active);
  select.replaceChildren(element("option", "Select a watchlist"));
  select.options[0].value = "0";
  for (const list of workspace.watchlists) {
    const option = element("option", list.name);
    option.value = list.id;
    select.append(option);
  }
  select.value = selected ? selected.id : 0;
  const form = find("watchlist-form");
  form.elements.name.value = selected?.name || "";
  form.elements.title_aliases.value = JSON.stringify(selected?.preferences.title_aliases || {}, null, 2);
  form.elements.interest_description.value = selected?.preferences.interest_description || "";
  form.elements.weights.value = JSON.stringify(selected?.preferences.weights || workspace.default_weights || {}, null, 2);
  for (const input of form.querySelectorAll("input:not([name=name])")) {
    input.value = selected?.preferences[input.name]?.join(", ") || "";
  }
}

const FILTERS = [
  ["employer", "Organisation", item => item.employer],
  ["family", "Job family", item => item.family],
  ["location", "Location", item => item.location || "Unknown"],
  ["country", "Country", item => item.country || item.employer_country || "Unknown"],
  ["category", "Relevance category", item => item.category],
  ["description", "Description", item => item.description ? "Available" : "Missing"],
  ["host", "UKRI host evidence", item => readable(item.career_evidence.host.status)],
  ["funding", "Research funding", item => item.career_evidence.funding_evidence.length ? "Stated" : "Unknown"],
  ["sponsorship", "Sponsorship", item => readable(item.career_evidence.sponsorship)],
  ["ktp", "KTP", item => item.career_evidence.ktp ? "Identified" : "Not identified"],
  ["doctoral", "Doctoral", item => readable(item.career_evidence.doctoral)],
  ["status", "Vacancy status", item => item.status],
  ["deadline", "Application deadline", item => item.deadline || "Unknown"],
];

function renderFilters() {
  const target = find("career-filter-controls");
  const previous = Object.fromEntries([...target.querySelectorAll("select")].map(select => [select.name, select.value]));
  target.replaceChildren();
  for (const [key, title, getter] of FILTERS) {
    const label = element("label", title);
    const select = element("select");
    select.name = key;
    const all = element("option", "All");
    all.value = "";
    select.append(all);
    for (const value of [...new Set(currentVacancies.map(getter))].sort()) {
      const option = element("option", value);
      option.value = value;
      select.append(option);
    }
    if ([...select.options].some(option => option.value === previous[key])) select.value = previous[key];
    select.addEventListener("change", renderCards);
    label.append(select);
    target.append(label);
  }
}

function renderCards() {
  const panel = find("watch-results");
  panel.replaceChildren();
  const selected = Object.fromEntries([...find("career-filter-controls").querySelectorAll("select")].map(x => [x.name, x.value]));
  const vacancies = currentVacancies.filter(item => FILTERS.every(([key, , getter]) => !selected[key] || selected[key] === getter(item)));
  find("career-result-count").textContent = active ? `${vacancies.length} of ${currentVacancies.length} stored vacancies` : "";
  if (!vacancies.length) panel.append(element("p", active
    ? (currentVacancies.length ? "No vacancies match the selected filters." : "No collected vacancies for the subscribed employers.")
    : "Create or select a watchlist to view matches."));
  for (const vacancy of vacancies) {
    const card = element("article", undefined, "watch-card");
    const status = [vacancy.employer, vacancy.location, vacancy.status, vacancy.new && "New", `${vacancy.category} · ${vacancy.score}/100`];
    if (vacancy.change === "changed") status.push("Changed");
    card.append(element("h3", vacancy.title), element("p", status.filter(Boolean).join(" · ")),
      element("p", `${vacancy.match_support} · ${vacancy.coverage}% evidence coverage`),
      element("p", vacancy.reasons.join(" · ") || "No matching preferences found in the collected fields."),
      element("p", `Sponsorship: ${readable(vacancy.career_evidence.sponsorship)}`),
      button("Vacancy details", () => dialog(vacancy.title, vacancyDetails(vacancy))));
    panel.append(card);
  }
}

async function renderResults() {
  const request = ++resultRequest;
  find("watch-embed").hidden = !active || workspace.authenticated_mode;
  const data = active ? await api(`/lists/${active}/results`) : {vacancies: []};
  if (request !== resultRequest) return;
  currentVacancies = data.vacancies;
  renderFilters();
  renderCards();
}

function showDate(value) {
  return value ? new Date(value).toLocaleString() : "—";
}

function monitoringForm(item) {
  const form = element("form", undefined, "form-grid");
  const saved = item.settings || {};
  const fields = [
    ["interval_hours", "Collection interval (hours)", saved.interval_hours || (item.kind === "reference" ? 168 : 24)],
    ["retry_hours", "Retry interval (hours)", saved.retry_hours || 6],
    ["max_failures", "Pause after consecutive failures", saved.max_failures || 3],
    ["allow_partial", "Allow partial coverage", Boolean(saved.allow_partial)],
    ["initial_check", "Check on first opt-in after one-hour cooldown", Boolean(saved.initial_check)],
    ["confirm_terms", "I reviewed permission for periodic collection", false],
  ];
  for (const [name, title, value] of fields) {
    const label = element("label", title);
    const control = element("input");
    control.name = name;
    control.type = typeof value === "boolean" ? "checkbox" : "number";
    if (control.type === "checkbox") control.checked = value;
    else {
      control.value = value;
      control.min = "1";
      control.required = true;
    }
    label.append(control);
    form.append(label);
  }
  const save = element("button", item.opted_in ? "Update monitoring" : "Enable monitoring", "primary-button");
  save.type = "submit";
  form.append(save);
  form.addEventListener("submit", event => {
    event.preventDefault();
    perform(save, async () => {
      const payload = {active: true};
      for (const [name, , value] of fields) payload[name] = typeof value === "boolean"
        ? form.elements[name].checked : Number(form.elements[name].value);
      await api(`/monitoring/${item.kind}/${item.key}`, "PUT", payload);
      await renderMonitoring();
      return "Monitoring preference saved. Run the foreground scheduler to poll automatically.";
    });
  });
  return form;
}

async function renderMonitoring() {
  if (workspace.authenticated_mode) {
    find("source-monitor-panel").hidden = !workspace.admin;
    find("monitor-run").hidden = true;
    find("monitor-plan").hidden = true;
    if (!workspace.admin) return;
    const data = await api("/admin/sources");
    const panel = find("watch-monitor-sources");
    panel.replaceChildren();
    for (const source of data.sources) {
      const card = element("article", undefined, "watch-card");
      card.append(element("h3", source.name), link(source.url, source.url),
        element("p", `${readable(source.state)} · revision ${source.revision || "pending"}`));
      const action = source.state === "paused" ? "resume" : ["enabled", "approved"].includes(source.state) ? "pause" : null;
      if (action) card.append(button(action === "pause" ? "Pause source" : "Resume source", async () => {
        await api(`/admin/sources/${source.id}/state/${action}`, "POST");
        await renderMonitoring();
      }));
      panel.append(card);
    }
    return "Administrator sources loaded.";
  }
  const {sources} = await api("/monitoring");
  const panel = find("watch-monitor-sources");
  panel.replaceChildren();
  for (const item of sources) {
    const card = element("article", undefined, "watch-card");
    card.append(element("h3", item.name), element("p", `${readable(item.kind)} · ${readable(item.reason)} · ${readable(item.status)}`),
      element("p", `Last attempt ${showDate(item.last_attempt_at_utc)} · Last complete ${showDate(item.last_success_at_utc)}`),
      element("p", `Next due or retry ${showDate(item.next_eligible_at_utc)}`),
      element("p", `${item.attempts} attempts · ${item.complete_count} complete · ${item.partial_count} partial · ${item.consecutive_failures} consecutive failures`));
    if (item.last_error) card.append(element("p", item.last_error));
    if (item.opted_in) card.append(button("Disable monitoring", async () => {
      await api(`/monitoring/${item.kind}/${item.key}`, "PUT", {active: false, interval_hours: item.settings.interval_hours});
      await renderMonitoring();
      return "Monitoring disabled. History kept.";
    }));
    if (item.approved && item.supported) {
      const settings = element("details");
      settings.append(element("summary", "Monitoring settings"), monitoringForm(item));
      card.append(settings);
    }
    if (item.kind === "employer") {
      const source = workspace.sources.find(source => String(source.id) === item.key);
      if (source?.state === "enabled") card.append(button("Pause source", async () => {
        await api(`/sources/${item.key}/state/pause`, "POST");
        await refresh();
      }));
      if (source?.state === "paused") card.append(button("Resume source", async () => {
        await api(`/sources/${item.key}/state/enable`, "POST");
        await refresh();
      }));
    }
    panel.append(card);
  }
  return `${sources.filter(item => item.due).length} source(s) due.`;
}

function renderDigest(item, label) {
  const box = element("section", undefined, "watch-card");
  box.append(element("h3", label), element("p", `${item.day} · ${item.timezone}`),
    element("p", `${item.scheduled} opted in · ${item.checked_sources} sources checked · ${item.succeeded} complete · ${item.partial} partial · ${item.failed} failed`),
    element("p", item.checked_sources ? `${item.changes.new || 0} new vacancies · ${item.changes.changed || 0} updated`
      : "No scheduled source has returned results today."),
    element("p", Object.entries(item.categories || {}).map(([key, value]) => `${value} ${key.toLowerCase()}`).join(" · ")));
  const tally = Object.entries(item.signal_counts || {}).map(([key, value]) => `${value} ${readable(key)}`);
  if (tally.length) box.append(element("p", tally.join(" · ")));
  for (const event of item.signals.slice(0, 6)) {
    const row = element("p", event.message + " ");
    if (event.source_url) row.append(link(event.title || "Official source", event.source_url));
    box.append(row);
  }
  if (item.upcoming?.length) box.append(element("h4", "Upcoming closing dates"));
  for (const deadline of item.upcoming || []) {
    const row = element("p", `${deadline.deadline} · `);
    row.append(link(deadline.title, deadline.source_url));
    box.append(row);
  }
  return box;
}

async function renderDaily() {
  const key = active;
  const panel = find("watch-daily");
  const messages = find("watch-notifications");
  if (!key) {
    panel.replaceChildren(element("p", "Select a watchlist to view notifications."));
    messages.replaceChildren();
    return;
  }
  if (workspace.authenticated_mode) {
    find("monitor-refresh").hidden = true;
    find("monitor-preferences").closest("details").hidden = true;
    const inbox = await api(`/lists/${key}/notifications`);
    if (active !== key) return;
    const unread = inbox.items.filter(item => item.active && !item.is_read).length;
    panel.replaceChildren(element("p", `${unread} unread notifications`));
    messages.replaceChildren(...inbox.items.map(item => element("p", item.message)));
    return;
  }
  const report = await api(`/lists/${key}/monitoring`);
  if (key !== active) return;
  find("daily-monitor").querySelector("summary").textContent = `Daily monitoring and notifications (${report.unread} unread)`;
  panel.replaceChildren(renderDigest(report.today, "Today"));
  if (report.digest) {
    const saved = element("details");
    saved.append(element("summary", "Latest saved daily digest"), renderDigest(report.digest, "Saved digest"));
    panel.append(saved);
  }
  const form = find("monitor-preferences");
  for (const [name, value] of Object.entries(report.preferences)) {
    if (typeof value === "boolean") form.elements[name].checked = value;
    else form.elements[name].value = Array.isArray(value) ? value.join(", ") : value;
  }
  messages.replaceChildren(element("h3", "Notifications"));
  if (!report.items.length) messages.append(element("p", "No notifications recorded."));
  for (const notice of report.items) {
    const row = element("article", undefined, "watch-card");
    row.append(element("p", `${notice.active ? notice.is_read ? "Read" : "Unread" : "History"} · ${notice.message}`));
    if (notice.source_url) row.append(link(notice.title || "Official source", notice.source_url));
    if (!notice.is_read) row.append(button("Mark as read", async () => {
      await api(`/lists/${key}/notifications/${notice.id}`, "PUT");
      await renderDaily();
    }));
    messages.append(row);
  }
}

async function refresh() {
  workspace = await api("");
  if (workspace.authenticated_mode) {
    find("add-employer").hidden = !workspace.admin;
    find("import-employer").hidden = true;
  }
  if (active === null) active = workspace.watchlists[0]?.id || 0;
  find("fixture-banner").hidden = !workspace.fixture;
  renderLists();
  renderEmployers();
  await Promise.all([renderResults(), renderDaily(), renderMonitoring()]);
}

find("watch-close").addEventListener("click", () => find("watch-dialog").close());
find("watchlist-select").addEventListener("change", (event) => {
  active = Number(event.target.value);
  renderLists();
  renderEmployers();
  Promise.all([renderResults(), renderDaily()]).catch((error) => { find("watch-status").textContent = error.message; });
});
find("watch-role-presets").addEventListener("click", () => {
  const input = find("watchlist-form").elements.titles;
  const existing = input.value.split(",").map(value => value.trim()).filter(Boolean);
  input.value = [...new Set([...existing, ...Object.values(workspace.role_families || {}).flat()])].slice(0, 40).join(", ");
});
find("watch-embed").addEventListener("click", (event) => {
  perform(event.currentTarget, async () => {
    const report = await api(`/lists/${active}/embeddings`, "POST");
    await renderResults();
    return `Local EmbeddingGemma: ${report.embedded} refreshed, ${report.reused} reused.`;
  });
});
find("new-watchlist").addEventListener("click", () => {
  active = 0;
  renderLists();
  renderEmployers();
  renderResults();
  find("preferences-panel").open = true;
  find("watchlist-form").elements.name.focus();
});
find("watchlist-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  perform(event.submitter, async () => {
    const {name, title_aliases, interest_description, weights, ...values} = Object.fromEntries(new FormData(form));
    const preferences = Object.fromEntries(Object.entries(values).map(([key, value]) =>
      [key, value.split(",").map((item) => item.trim()).filter(Boolean)]));
    active = (await api(`/lists/${active}`, "PUT", {name, preferences, interest_description, weights: JSON.parse(weights || "{}"), title_aliases: JSON.parse(title_aliases || "{}")})).id;
    await refresh();
    return "Watchlist saved.";
  });
});
find("employer-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  perform(event.submitter, async () => {
    const {subscribe, ...values} = Object.fromEntries(new FormData(form));
    values.interval_hours = Number(values.interval_hours);
    if (subscribe && active && !workspace.authenticated_mode) values.watchlist_id = active;
    if (workspace.authenticated_mode) {
      const response = await fetch("/api/admin/sources", {method:"POST", headers:{"Content-Type":"application/json"},body:JSON.stringify(values)});
      if (!response.ok) throw new Error((await response.json()).detail);
    } else {
      await api("/employers", "POST", values);
    }
    form.reset();
    await refresh();
    return "Source registered. Verify its access rules before inspecting.";
  });
});
find("import-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  if (file.size > 100000) {
    find("watch-status").textContent = "Choose an import file under 100 KB.";
    return;
  }
  const form = find("import-form");
  form.elements.format.value = file.name.toLowerCase().endsWith(".json") ? "json" : "csv";
  form.elements.text.value = await file.text();
});
find("import-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  perform(event.submitter, async () => {
    const results = await api("/import", "POST", Object.fromEntries(new FormData(form)));
    form.reset();
    await refresh();
    return `Registered ${results.registered.length} source(s).`;
  });
});
find("monitor-plan").addEventListener("click", (event) => perform(event.currentTarget, renderMonitoring));
find("monitor-run").addEventListener("click", (event) => perform(event.currentTarget, async () => {
  const run = await api("/monitoring/run", "POST");
  await refresh();
  return run.status === "busy" ? "A foreground scheduler is already running." : `${run.runs.length} scheduled source attempt(s).`;
}));
find("monitor-refresh").addEventListener("click", (event) => perform(event.currentTarget, async () => {
  if (!active) return "Select a watchlist.";
  await api(`/lists/${active}/monitor-refresh`, "POST");
  await renderDaily();
  return "Daily overview refreshed.";
}));
find("monitor-read-all").addEventListener("click", (event) => perform(event.currentTarget, async () => {
  if (!active) return "Select a watchlist.";
  await api(`/lists/${active}/notifications/all`, "PUT");
  await renderDaily();
}));
find("monitor-preferences").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(event.submitter, async () => {
    if (!active) return "Select a watchlist.";
    const form = event.currentTarget.elements;
    const values = {minimum_score: Number(form.minimum_score.value), review_titles: form.review_titles.checked,
      reminders: form.reminders.value.split(",").map(v => v.trim()).filter(Boolean).map(Number),
      timezone: form.timezone.value, digest_time: form.digest_time.value, digest_enabled: form.digest_enabled.checked};
    await api(`/lists/${active}/monitor-preferences`, "PUT", values);
    await renderDaily();
    return "Monitoring preferences saved.";
  });
});
refresh().catch((error) => { find("watch-status").textContent = error.message; });
