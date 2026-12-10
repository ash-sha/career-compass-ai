// Same-origin API client for the existing dashboard. Render all source and user data as text.
const $ = selector => document.querySelector(selector);
const $$ = selector => [...document.querySelectorAll(selector)];
const local = { profile: null, sources: [], job: null, chatJob: null, browseRequest: 0, matchesRequest: 0 };
const personalStates = ['saved', 'planning', 'applied', 'exam_preparation', 'completed', 'not_pursuing'];
const label = value => String(value ?? '').replaceAll('_', ' ');
const pretty = value => value === null || value === undefined ? 'Unrecorded' :
  typeof value === 'object' ? Object.entries(value).map(([key, item]) =>
    Array.isArray(value) ? pretty(item) : `${label(key)}: ${pretty(item)}`).join('; ') : label(value);

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, action, className = 'outline-button') {
  const node = element('button', text, className);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}

function link(text, url) {
  if (!url) return element('span', '');
  try {
    const parsed = new URL(url);
    if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) return element('span', '');
    const node = element('a', text, 'notice-link');
    node.href = parsed.href;
    node.target = '_blank';
    node.rel = 'noopener noreferrer';
    return node;
  } catch { return element('span', ''); }
}

async function api(path, {method = 'GET', data, timeout = 10000} = {}) {
  try {
    const response = await fetch(path, {method, headers: data === undefined ? {} : {'Content-Type': 'application/json'},
      body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(timeout)});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || 'The local service could not complete the request.');
    return payload;
  } catch (error) {
    if (error.name === 'TimeoutError') throw new Error('The request timed out. Try again.');
    if (error instanceof TypeError) throw new Error('The local backend is unavailable.');
    throw error;
  }
}

function openDialog(id) {
  const dialog = $(id);
  if (!dialog.open) dialog.showModal();
}

function switchView(name) {
  $$('.view').forEach(view => view.classList.toggle('active', view.id === name));
  $$('.nav-item').forEach(item => item.classList.toggle('active', item.dataset.view === name));
  $('.sidebar').classList.remove('mobile-open');
  if (name === 'tracker') loadTracker();
  if (name === 'explore') loadJobs();
}

function evidenceList(rows) {
  const list = element('ul', undefined, 'match-evidence');
  const seen = new Set();
  for (const row of rows || []) {
    const url = row.source_url || row.official_url;
    const page = row.page || row.page_number;
    const identity = JSON.stringify([url, page, row.quote]);
    if (!url || seen.has(identity)) continue;
    seen.add(identity);
    const item = element('li');
    item.append(link(`${row.evidence_id ? '[' + row.evidence_id + '] ' : ''}${row.title || label(row.criterion) || 'Official document'}${page ? ' · PDF page ' + page : ''}`, url));
    if (row.quote) item.append(element('blockquote', row.quote));
    list.append(item);
  }
  return list;
}

function jobRow(job) {
  const row = element('article', undefined, 'notice-row');
  const main = element('div');
  main.append(element('h3', job.title), element('p', `${job.organisation} · ${job.post_key} · ${label(job.application_status)}`));
  if (job.deadline) main.append(element('p', `${job.deadline} · ${job.application_timezone}`));
  row.append(main, button('Job details', () => openJob(job.job_id)));
  return row;
}

function chart(title, values) {
  const section = element('article', undefined, 'organisation-card');
  section.append(element('h3', title));
  const max = Math.max(1, ...Object.values(values));
  for (const [key, count] of Object.entries(values)) {
    const row = element('label', `${label(key)} · ${count}`, 'chart-row');
    const bar = element('progress');
    bar.max = max;
    bar.value = count;
    row.append(bar);
    section.append(row);
  }
  return section;
}

async function loadDashboard() {
  try {
    const [data, health] = await Promise.all([api('/api/analytics'), api('/api/health')]);
    local.sources = data.sources;
    $('#sourceCount').textContent = data.sources.length;
    $('#postCount').textContent = data.reviewed_posts;
    $('#openCount').textContent = data.status.open;
    $('#noticeCount').textContent = `${data.reviewed_notices} reviewed notices`;
    $('#indexCoverage').textContent = health.index ? `${health.index.chunks} indexed passages · selected documents` : 'Document index unavailable';
    $('#dataStatusLabel').textContent = data.demo ? `Demo time · ${data.as_of}` : 'Local data connected';
    $('#dataStatus').classList.remove('unavailable');
    const select = $('#organisationSelect');
    const selected = select.value;
    select.replaceChildren(new Option('All organisations', ''), ...data.sources.map(row => new Option(row.publisher_name, row.source_key)));
    select.value = selected;
    $('#organisationCards').replaceChildren(...data.sources.map(row => {
      const panel = element('article', undefined, 'organisation-card');
      panel.append(element('span', row.source_key.toUpperCase(), 'org-code'), element('h3', row.publisher_name),
        button('Browse jobs', () => { select.value = row.source_key; switchView('explore'); }, 'text-button'));
      return panel;
    }));
    const freshness = element('article', undefined, 'organisation-card');
    freshness.append(element('h3', 'Collection freshness'));
    for (const item of data.freshness || []) {
      freshness.append(element('p', `${item.source.toUpperCase()} · ${label(item.schedule)} · last success ${item.last_success || 'unrecorded'} · last attempt ${item.last_attempt || 'unrecorded'}`));
      if (item.recent_errors.length) freshness.append(element('p', `Recent issues: ${item.recent_errors.join(', ')}`));
    }
    if (data.draft_assertions !== undefined) freshness.append(element('p', `${data.draft_assertions} draft assertions · ${data.pending_attachments} attachments awaiting review`));
    const dates = element('article', undefined, 'organisation-card');
    dates.append(element('h3', 'Upcoming deadlines'));
    if (!data.deadlines.length) dates.append(element('p', 'No verified upcoming deadlines.'));
    for (const item of data.deadlines) dates.append(button(`${item.post_key} · ${item.deadline}`, () => openJob(item.job_id), 'text-button'));
    $('#analytics').replaceChildren(chart('Reviewed posts by organisation', data.by_organisation),
      chart('Application status · reviewed posts', data.status), chart('Reviewed posts by government', data.by_government),
      chart('Reviewed posts by department', data.by_department), dates, ...(data.freshness ? [freshness] : []));
  } catch (error) {
    $('#dataStatusLabel').textContent = error.message;
    $('#dataStatus').classList.add('unavailable');
    $('#analytics').textContent = 'Recruitment analytics are unavailable.';
  }
}

async function loadJobs() {
  const request = ++local.browseRequest;
  const filters = {source: $('#organisationSelect').value, q: $('#noticeSearch').value.trim(),
    status: $('#statusSelect').value === 'all' ? '' : $('#statusSelect').value, government: $('#governmentFilter').value,
    state: $('#stateFilter').value.trim(), department: $('#departmentFilter').value.trim(),
    qualification: $('#qualificationFilter').value.trim(), deadline: $('#deadlineFilter').value};
  const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
  $('#opportunityList').textContent = 'Loading reviewed jobs…';
  $('#noticeList').textContent = 'Loading archive…';
  $('#organisationBrief').textContent = 'Reviewed jobs and source documents are listed separately.';
  try {
    const data = await api('/api/jobs?' + params);
    if (request !== local.browseRequest) return;
    $('#opportunityTitle').textContent = `Reviewed opportunities · ${data.count}`;
    $('#opportunityList').replaceChildren(...(data.jobs.length ? data.jobs.map(jobRow) : [element('p', 'No reviewed jobs match these filters.')]));
  } catch (error) { if (request === local.browseRequest) $('#opportunityList').textContent = error.message; }
  try {
    const data = await api('/api/notices?' + new URLSearchParams({source: filters.source, q: filters.q}));
    if (request !== local.browseRequest) return;
    $('#noticeList').replaceChildren(...data.documents.map(item => {
      const row = element('article', undefined, 'notice-row');
      const title = element('div');
      title.append(element('h3', item.title), element('p', `${label(item.document_type)}${item.observed_date ? ' · ' + item.observed_date : ''}`));
      row.append(title, link('Official document', item.source_url));
      return row;
    }));
    if (!data.documents.length) $('#noticeList').textContent = 'No source documents matched the archive search.';
  } catch (error) { if (request === local.browseRequest) $('#noticeList').textContent = error.message; }
}

function checkDetails(assessment) {
  const panel = element('details', undefined, 'detail-panel');
  panel.append(element('summary', 'Eligibility checks and source evidence'));
  for (const check of assessment.checks || []) {
    panel.append(element('h4', `${label(check.requirement_name)} · ${check.status}`), element('p', check.explanation),
      evidenceList(check.evidence));
    for (const warning of check.warnings || []) panel.append(element('small', warning));
  }
  for (const [field, title] of [['missing_profile_information', 'Missing profile information'],
    ['unresolved_requirements', 'Unresolved requirements']]) {
    if (assessment[field]?.length) panel.append(element('p', `${title}: ${assessment[field].map(label).join(', ')}`));
  }
  return panel;
}

async function openJob(id) {
  $('#jobHeading').textContent = 'Job details';
  $('#jobBody').textContent = 'Loading reviewed job…';
  openDialog('#jobDialog');
  const path = '?id=' + encodeURIComponent(id);
  try {
    const job = await api('/api/job' + path);
    if (!$('#jobDialog').open) return;
    local.job = job;
    $('#jobHeading').textContent = job.title;
    const top = element('p', `${job.organisation} · post ${job.post_key} · ${job.source_listing_key} · ${label(job.application_status)}`);
    const actions = element('div', undefined, 'inline-actions');
    actions.append(link('Official notice', job.official_notice_url), link('Official application', job.application_url),
      button('Ask about this job', () => { $('#jobDialog').close(); openChat(job); }),
      button('Save job', async event => {
        if (!local.profile) { $('#jobDialog').close(); openProfile(); return; }
        event.target.disabled = true;
        try {
          await api('/api/tracker', {method: 'PUT', data: {job_id: id, status: 'saved', only_if_new: true}});
          event.target.textContent = 'Saved';
        } catch (error) { event.target.textContent = error.message; }
        finally { event.target.disabled = false; }
      }));
    const facts = element('section');
    const groups = {
      'Application and pay': ['application_opens', 'application_closes', 'vacancies', 'tentative_vacancies', 'salary', 'pay_level', 'standard_fee', 'department'],
      'Eligibility and selection': ['education', 'qualification_cutoff', 'age_requirement', 'age_reference_date', 'age_band', 'maximum_age', 'age_concession', 'experience', 'experience_requirement', 'reservation_category', 'language_requirement', 'required_documents', 'selection_procedure', 'eligibility_condition']
    };
    for (const [title, fields] of Object.entries(groups)) {
      const group = element('details', undefined, 'detail-panel');
      group.append(element('summary', title));
      for (const field of fields) {
        const rows = job.facts.filter(row => row.field_code === field);
        if (!rows.length) group.append(element('p', `${label(field)} · Reviewed value unavailable`));
        for (const row of rows) {
          group.append(element('h4', `${label(field)} · ${row.availability === 'available' ? 'reviewed' : label(row.availability)}`),
            element('p', pretty(row.value)), evidenceList(row.evidence));
        }
      }
      facts.append(group);
    }
    if (job.history?.length) {
      const history = element('details', undefined, 'detail-panel');
      history.append(element('summary', 'Reviewed versions and amendments'));
      for (const row of job.history) {
        history.append(element('p', `${label(row.field_code)} · ${pretty(row.value)} · ${row.effective_at_utc || 'Official effective date unknown'}`),
          evidenceList([{...row, source_url: row.observed_url, page: row.pdf_page, quote: row.excerpt}]));
      }
      facts.append(history);
    }
    $('#jobBody').replaceChildren(top, actions, facts);
    if (local.profile) {
      const eligibility = await api('/api/eligibility' + path);
      if (local.job?.job_id === id && $('#jobDialog').open) $('#jobBody').append(
        element('h3', label(eligibility.eligibility_assessment)), checkDetails(eligibility));
    }
  } catch (error) { $('#jobBody').append(element('p', error.message)); }
}

async function loadMatches() {
  const root = $('#matchCards');
  const request = ++local.matchesRequest;
  if (!local.profile) { root.textContent = 'Save a local profile to see personalised opportunities.'; return; }
  root.textContent = 'Calculating recommendations…';
  try {
    const report = await api('/api/recommendations');
    if (request !== local.matchesRequest) return;
    const groups = {eligible_open: 'Eligible and open', potentially_eligible_open: 'Potentially eligible and open',
      additional_user_information_required: 'More profile information needed',
      recruitment_verification_required: 'Recruitment verification needed', upcoming: 'Upcoming',
      closed_or_historical: 'Closed or historical', not_eligible: 'Not eligible'};
    root.replaceChildren();
    for (const [key, title] of Object.entries(groups)) {
      const cards = report[key];
      if (!cards.length && !['eligible_open', 'potentially_eligible_open'].includes(key)) continue;
      const active = key === 'eligible_open' || key === 'potentially_eligible_open';
      const section = element(active ? 'section' : 'details', undefined, 'match-section detail-panel');
      section.append(element(active ? 'h3' : 'summary', `${title} · ${cards.length}`));
      const grid = element('div', undefined, 'match-grid');
      for (const job of cards) {
        const row = element('article', undefined, 'match-card');
        row.append(element('span', label(job.status), 'status-pill'), element('h3', job.title),
          element('p', `${job.organisation} · ${job.post_key} · ${label(job.application_status)}`),
          element('p', `Preference score ${job.preference_score}${job.deadline ? ' · ' + job.deadline + ' ' + job.application_timezone : ''}`));
        if (job.reasons.length) {
          const reasons = element('ul', undefined, 'match-reasons');
          reasons.append(...job.reasons.map(reason => element('li', reason)));
          row.append(reasons);
        }
        row.append(checkDetails(job), button('Job details', () => openJob(job.job_id)));
        grid.append(row);
      }
      section.append(cards.length ? grid : element('p', 'None in the reviewed dataset for this profile.'));
      root.append(section);
    }
  } catch (error) { if (request === local.matchesRequest) root.textContent = error.message; }
}

const qualificationFields = [
  ['level', 'Level', ['school','diploma','undergraduate','postgraduate','doctoral','professional']],
  ['name','Qualification name'],['degree_type','Degree type (e.g. B.E.)'],['specialisation','Specialisation'],
  ['institution','Institution'],['subjects','Subjects (comma separated)','list'],
  ['status','Qualification status',['completed','in_progress','pending_results']],
  ['completion_date','Completion date','date'],['percentage','Percentage','number'],
  ['cgpa','CGPA','number'],['grading_scale','Grading scale','number'],
  ['certifications','Certifications (comma separated)','list'],['institution_recognised','Institution recognition declared','flag']
];
const experienceFields = [
  ['title','Role title'],['organisation','Organisation'],['industry','Industry'],['domain','Work domain'],
  ['start_date','Start date','date'],['end_date','End date','date'],['status','Experience status',['ongoing','ended']],
  ['type','Experience type'],['skills','Skills (comma separated)','list']
];
const profileExtras = [
  ['nationality','Nationality'],['domicile','Domicile'],['category_jurisdiction','Category jurisdiction',['central','tamil_nadu']],
  ['category_label','Category label'],['category_certified','Category certification','flag'],
  ['disability_provision','Disability provision','flag'],['ex_serviceman','Ex-serviceman provision','flag'],
  ['destitute_widow','Destitute widow provision','flag'],['languages','Languages (comma separated)','list'],
  ['registrations','Registrations (comma separated)','list'],['qualifications_complete','Education history complete','flag'],
  ['experience_complete','Work history complete','flag'],['locations','Preferred locations','list'],['departments','Preferred departments','list'],
  ['job_categories','Preferred job categories','list'],['role_types','Preferred role types','list'],['employment_types','Preferred employment types','list'],
  ['minimum_salary','Minimum monthly INR','number'],['maximum_salary','Maximum monthly INR','number']
];

function fieldControl([name, title, kind], value) {
  const wrapper = element('label', title);
  const select = Array.isArray(kind) || kind === 'flag';
  const input = element(select ? 'select' : 'input');
  input.name = name;
  input.dataset.kind = typeof kind === 'string' ? kind : 'text';
  if (select) {
    input.append(new Option('Unspecified', ''));
    const options = kind === 'flag' ? ['true', 'false'] : kind;
    input.append(...options.map(option => new Option(label(option), option)));
  } else {
    input.type = ['number','date'].includes(kind) ? kind : 'text';
    input.maxLength = 160;
    if (kind === 'number') { input.min = '0'; input.step = 'any'; }
  }
  input.value = Array.isArray(value) ? value.join(', ') : value ?? '';
  wrapper.append(input);
  return wrapper;
}

function record(container, fields, data = {}) {
  const row = element('fieldset', undefined, 'profile-record');
  const grid = element('div', undefined, 'form-grid');
  grid.append(...fields.map(field => fieldControl(field, data[field[0]])));
  row.append(grid, button('Remove record', () => row.remove(), 'text-button'));
  $(container).append(row);
}

function readFields(container) {
  const payload = {};
  for (const input of container.querySelectorAll('[data-kind]')) {
    const value = input.value.trim();
    if (!value) continue;
    payload[input.name] = input.dataset.kind === 'number' ? Number(value) :
      input.dataset.kind === 'flag' ? value === 'true' :
      input.dataset.kind === 'list' ? value.split(',').map(item => item.trim()).filter(Boolean) : value;
  }
  return payload;
}

function openProfile() {
  const p = local.profile || {};
  for (const [id, value] of Object.entries({fullName: p.display_name, dateOfBirth: p.date_of_birth, location: p.state,
    preferredGovernment: p.preferences?.government_types?.[0], preferredState: p.preferences?.states?.join(', ')})) {
    $('#' + id).value = value || '';
  }
  const extras = {...p, ...p.preferences, category_jurisdiction: p.category?.jurisdiction,
    category_label: p.category?.label, category_certified: p.category?.certified};
  $('#profileExtras').replaceChildren(...profileExtras.map(field => fieldControl(field, extras[field[0]])));
  $('#educationRows').replaceChildren();
  $('#experienceRows').replaceChildren();
  for (const row of p.qualifications || []) record('#educationRows', qualificationFields, row);
  for (const row of p.experience || []) record('#experienceRows', experienceFields, row);
  $('#profileFeedback').textContent = '';
  openDialog('#profileDialog');
}

function renderProfile() {
  const p = local.profile;
  $('#profileName').textContent = p?.display_name || 'Your profile';
  $('#avatarInitial').textContent = p?.display_name?.[0]?.toUpperCase() || 'A';
  $('#openProfileTop').textContent = p ? 'Edit profile' : 'Complete profile';
  const panel = $('#profileSummary');
  panel.replaceChildren(element('h2', p?.display_name || 'Your local profile'));
  panel.append(element('p', p ? `${p.qualifications.length} qualifications · ${p.experience.length} experience records` : 'No profile is saved in this browser session.'),
    button(p ? 'Edit profile' : 'Create profile', openProfile));
  if (p) panel.append(button('Delete profile', async event => {
    if (!window.confirm('Delete this local profile, its alerts and tracked applications?')) return;
    event.target.disabled = true;
    try {
      await api('/api/profile', {method: 'DELETE'});
      local.profile = null;
      renderProfile(); loadMatches(); loadAlerts();
    } catch (error) { panel.append(element('p', error.message)); }
    finally { event.target.disabled = false; }
  }));
}

async function loadAlerts(refresh = false) {
  const root = $('#notificationList');
  try {
    const data = await (refresh && local.profile ? api('/api/notifications/refresh', {method:'POST', data:{}}) : api('/api/notifications'));
    $('#unreadCount').textContent = data.unread;
    $('#unreadCount').hidden = !data.unread;
    root.replaceChildren();
    if (!data.notifications.length) root.textContent = local.profile ? 'No active notifications.' : 'Save a profile to receive local reminders.';
    for (const item of data.notifications) {
      const row = element('article', undefined, 'notice-row');
      const text = element('div');
      text.append(element('h3', item.message), element('p', `${item.title}${item.assessment ? ' · ' + label(item.assessment) : ''}`));
      if (item.deadline) text.append(element('p', `${item.deadline} · ${item.timezone}`));
      text.append(link('Official source', item.source_url), button('Job details', () => {
        $('#notificationsDialog').close(); openJob(item.job_id);
      }, 'text-button'));
      row.append(text);
      if (!item.read) row.append(button('Mark as read', async event => {
        event.target.disabled = true;
        try {
          await api('/api/notifications/' + item.id, {method: 'PUT', data: {}});
          await loadAlerts();
        } catch (error) { row.append(element('p', error.message)); event.target.disabled = false; }
      }));
      root.append(row);
    }
  } catch (error) { root.textContent = error.message; }
}

async function loadTracker() {
  const panel = $('#trackerList');
  panel.textContent = 'Loading saved applications…';
  try {
    const report = await api('/api/tracker');
    panel.replaceChildren();
    if (!report.items.length) panel.append(element('p', 'No saved applications yet.'), button('Explore opportunities', () => switchView('explore')));
    for (const item of report.items) {
      const row = element('article', undefined, 'notice-row tracker-row');
      const fields = element('div', undefined, 'form-grid');
      const status = fieldControl(['status','Personal application status',personalStates], item.status);
      status.querySelector('select').remove(0);
      fields.append(status, fieldControl(['notes','Notes'], item.notes), fieldControl(['date','Personal date','date'], item.date));
      fields.querySelector('[name="notes"]').maxLength = 1000;
      const identity = element('div');
      identity.append(element('h3', item.job?.title || 'Previously saved post'),
        element('p', `Official application status: ${label(item.job?.application_status || 'unknown')}`));
      if (item.job) identity.append(button('Job details', () => openJob(item.job_id), 'text-button'));
      row.append(identity, fields, button('Save tracking', async event => {
        event.target.disabled = true;
        try {
          await api('/api/tracker', {method:'PUT', data:{job_id: item.job_id, ...readFields(fields),
            notes: fields.querySelector('[name="notes"]').value, date: fields.querySelector('[name="date"]').value || null}});
          event.target.textContent = 'Tracking saved';
        } catch (error) { row.append(element('p', error.message)); }
        finally { event.target.disabled = false; }
      }));
      panel.append(row);
    }
  } catch (error) { panel.textContent = error.message; }
}

function openChat(job = null) {
  if (job) local.job = job;
  local.chatJob = job;
  $('#chatMode').value = job ? 'job' : 'universal';
  $('#chatContext').textContent = job ? `Post ${job.post_key}` : '';
  openDialog('#assistantDialog');
  $('#assistantQuestion').focus();
}

async function loadProfile() {
  try { local.profile = (await api('/api/profile')).profile; }
  catch (error) { $('#profileSummary').textContent = error.message; return; }
  renderProfile();
  loadMatches();
  loadAlerts(Boolean(local.profile));
}

$$('[data-view], [data-view-target]').forEach(item => item.addEventListener('click', () => switchView(item.dataset.view || item.dataset.viewTarget)));
$('.mobile-menu').addEventListener('click', () => $('.sidebar').classList.toggle('mobile-open'));
for (const id of ['#openProfile','#openProfileTop','#buildProfile']) $(id).addEventListener('click', openProfile);
$('#closeProfile').addEventListener('click', () => $('#profileDialog').close());
$('#closeJob').addEventListener('click', () => $('#jobDialog').close());
$('#closeNotifications').addEventListener('click', () => $('#notificationsDialog').close());
$('#openNotifications').addEventListener('click', () => { openDialog('#notificationsDialog'); loadAlerts(Boolean(local.profile)); });
$('#refreshNotifications').addEventListener('click', async event => {
  event.target.disabled = true;
  try { await loadAlerts(true); } finally { event.target.disabled = false; }
});
$('#openAssistant').addEventListener('click', () => openChat());
$('#closeAssistant').addEventListener('click', () => $('#assistantDialog').close());
$('#chatMode').addEventListener('change', () => {
  const mode = $('#chatMode').value;
  const selected = mode === 'job' ? local.job : mode === 'personalised' ? local.chatJob : null;
  $('#chatContext').textContent = selected ? `Post ${selected.post_key}` : mode === 'job' ? 'Select a job first.' : '';
});
for (const id of ['#organisationSelect','#statusSelect']) $(id).addEventListener('change', loadJobs);
$('#noticeSearch').maxLength = 120;
$('#noticeSearchButton').addEventListener('click', loadJobs);
$('#noticeSearch').addEventListener('keydown', event => { if (event.key === 'Enter') loadJobs(); });
$('#addEducation').addEventListener('click', () => record('#educationRows', qualificationFields));
$('#addExperience').addEventListener('click', () => record('#experienceRows', experienceFields));

$('#profileForm').addEventListener('submit', async event => {
  event.preventDefault();
  const submit = event.submitter;
  if (submit.disabled) return;
  submit.disabled = true;
  $('#profileFeedback').textContent = 'Saving profile…';
  const extra = readFields($('#profileExtras'));
  const preferences = {government_types: [$('#preferredGovernment').value].filter(Boolean),
    states: $('#preferredState').value.split(',').map(item => item.trim()).filter(Boolean)};
  for (const key of ['locations','departments','job_categories','role_types','employment_types','minimum_salary','maximum_salary']) {
    if (key in extra) { preferences[key] = extra[key]; delete extra[key]; }
  }
  const category = {label: extra.category_label, jurisdiction: extra.category_jurisdiction, certified: extra.category_certified};
  for (const key of ['category_label','category_jurisdiction','category_certified']) delete extra[key];
  const payload = {...extra, display_name: $('#fullName').value.trim() || null, date_of_birth: $('#dateOfBirth').value || null,
    state: $('#location').value.trim() || null, preferences,
    qualifications: $$('#educationRows fieldset').map(readFields).filter(row => Object.keys(row).length),
    experience: $$('#experienceRows fieldset').map(readFields).filter(row => Object.keys(row).length)};
  if (category.label || category.jurisdiction) payload.category = category;
  try {
    local.profile = (await api('/api/profile', {method:'PUT', data:payload})).profile;
    $('#profileDialog').close();
    renderProfile(); loadMatches(); loadAlerts(true);
  } catch (error) { $('#profileFeedback').textContent = error.message; }
  finally { submit.disabled = false; }
});

$('#assistantForm').addEventListener('submit', async event => {
  event.preventDefault();
  const submit = event.submitter;
  const question = $('#assistantQuestion').value.trim();
  if (!question || submit.disabled) return;
  const mode = $('#chatMode').value;
  const engine = $('#engineSelect').value;
  const messages = $('#assistantMessages');
  if (mode === 'job' && !local.job) { messages.append(element('p', 'Open a job to select its context.', 'bot-message')); return; }
  submit.disabled = true;
  $('#assistantQuestion').value = '';
  const waiting = element('div', engine === 'agent' ? 'Running bounded agent tools…' : 'Checking recruitment evidence…', 'bot-message');
  messages.append(element('div', question, 'user-message'), waiting);
  messages.scrollTop = messages.scrollHeight;
  try {
    const result = await api('/api/chat', {method:'POST', data:{question, mode, engine,
      job_id: mode === 'job' ? local.job.job_id : mode === 'personalised' ? local.chatJob?.job_id || null : null}, timeout: 70000});
    waiting.textContent = result.answer;
    const modeText = result.execution_mode ? label(result.execution_mode) : 'Standard assistant';
    const trace = (result.tool_trace || []).map(step => label(step.tool));
    messages.append(element('p', [modeText, ...trace].join(' · '), 'agent-trace'), evidenceList(result.citations));
    for (const warning of result.warnings || []) messages.append(element('p', warning, 'bot-message'));
    if (result.missing_information?.length) messages.append(element('p', 'Missing: ' + result.missing_information.map(label).join(', '), 'bot-message'));
    if (result.coverage) messages.append(element('small', result.coverage));
  } catch (error) { waiting.textContent = error.message; }
  finally { submit.disabled = false; messages.scrollTop = messages.scrollHeight; }
});

$('#assistantQuestion').maxLength = 1200;
loadDashboard();
loadProfile();
