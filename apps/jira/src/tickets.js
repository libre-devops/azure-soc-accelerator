'use strict';

// The four operations of the ticket contract, in Jira's terms. `jira` is the small client in
// client.js, so everything here runs in a test with a stand-in and no Jira.

const adf = require('./adf');
const { Refusal } = require('./errors');

// The issue property that carries the correlation id. The manifest asks Jira to index it, which is
// what makes the search below find it.
const PROPERTY = 'socIncident';
const SUMMARY_LIMIT = 255;

function stateOf(status) {
  return status?.statusCategory?.key === 'done' ? 'closed' : 'open';
}

// The answer every ticket Logic App gives, whatever the ticket system.
function answer(siteUrl, issue, state, created) {
  return {
    ticketSystem: 'jira',
    ticketId: String(issue.id),
    ticketNumber: issue.key,
    ticketUrl: `${siteUrl}/browse/${issue.key}`,
    state,
    created,
  };
}

// A summary is one line of at most 255 characters.
function summary(title) {
  const line = title.replace(/\s+/g, ' ').trim();
  return (line || 'Microsoft Sentinel incident').slice(0, SUMMARY_LIMIT);
}

// Looks for an issue that already carries the correlation id, the oldest first, so asking twice
// for the same incident gives the same issue. Jira's search trails a change by a moment, so an
// issue made seconds ago may not be found yet: the Logic App never asks again at once for that
// reason, and by the time an incident is tried again the search has caught up.
async function find(jira, ask) {
  const jql = `project = "${ask.jira.project}" AND issue.property['${PROPERTY}'].correlationId = "${ask.correlationId}" ORDER BY created ASC`;
  const found = await jira.search({ jql, fields: ['status'], maxResults: 1 });
  return found?.issues?.[0] ?? null;
}

async function open(jira, ask, siteUrl) {
  const existing = await find(jira, ask);
  if (existing) return answer(siteUrl, existing, stateOf(existing.fields?.status), false);

  const fields = {
    project: { key: ask.jira.project },
    issuetype: { name: ask.jira.issueType },
    summary: summary(ask.ticket.title),
    description: adf.description(ask.ticket),
  };
  // A severity with no priority named for it sets none, and Jira gives the issue its default.
  const priority = ask.jira.priorityMap.get(ask.ticket.severity);
  if (priority) fields.priority = { name: priority };
  if (ask.jira.labels.length > 0) fields.labels = ask.jira.labels;

  // The correlation id is set in the same request that creates the issue, so there is never an
  // issue of ours without it.
  const created = await jira.createIssue({ fields, properties: [{ key: PROPERTY, value: { correlationId: ask.correlationId } }] });
  return answer(siteUrl, created, 'open', true);
}

// The issue a note, a close or a reopen is for, and only if it is one this app opened for this
// incident: an issue that does not carry the correlation id is never touched, whatever id is sent.
async function owned(jira, ask, config) {
  const issue = await jira.issue(ask.ticketId, { fields: ['status', 'project'], properties: [PROPERTY] });
  if (issue === null) throw new Refusal(404, 'TicketNotFound', `Jira has no issue ${ask.ticketId}, or this app may not see it.`);
  if (issue.properties?.[PROPERTY]?.correlationId !== ask.correlationId) {
    throw new Refusal(409, 'TicketMismatch', `The issue ${issue.key} does not carry this correlation id, so it is left alone.`);
  }
  // An issue can be moved to another project after it is opened. It is still ours, unless the app
  // has been told which projects it works in and this is not one of them.
  const project = issue.fields?.project?.key;
  if (config.allowedProjects.length > 0 && !config.allowedProjects.includes(project)) {
    throw new Refusal(403, 'ProjectNotAllowed', `The issue ${issue.key} is in a project this app has not been told to work in.`);
  }
  return issue;
}

// What Jira answers when it will not make a move and asking again cannot help until someone changes
// something: a validator or a field the transition's screen requires said no (400), the app may not
// make the move (403), or the workflow is set up in a way that stops it (422). A 409 from Jira is
// another change to the issue at the same moment and a 404 an issue that has gone, so those stay
// failures, which the Logic App tries again.
const MOVE_REFUSED = [400, 403, 422];

function sameName(one, other) {
  return String(one ?? '').trim().toLowerCase() === String(other ?? '').trim().toLowerCase();
}

// Moves an issue to a closed or an open status with one workflow transition. The status is the
// one the deployment names, or else the first the workflow offers in the right category: done to
// close, in progress (or failing that, to do) to reopen. A workflow that offers no such transition
// from where the issue stands is a refusal that says what it does offer, and so is a transition
// Jira will not carry out: both are answered 409, which no caller asks again at once.
async function move(jira, issue, wanted, settings) {
  const offered = (await jira.transitions(issue.id)).filter((transition) => transition?.isAvailable !== false);
  const named = wanted === 'close' ? settings.closeStatus : settings.reopenStatus;
  const categories = wanted === 'close' ? ['done'] : ['indeterminate', 'new'];

  let chosen = null;
  if (named) {
    chosen = offered.find((transition) => sameName(transition.to?.name, named)) ?? null;
  } else {
    for (const category of categories) {
      chosen = offered.find((transition) => transition.to?.statusCategory?.key === category) ?? null;
      if (chosen) break;
    }
  }
  if (chosen === null) {
    const names = offered.map((transition) => transition.to?.name).filter(Boolean).join(', ') || 'none';
    const target = named ? `the status ${named}` : `${wanted === 'close' ? 'a closed' : 'an open'} status`;
    throw new Refusal(409, 'NoTransition', `The workflow has no transition from where ${issue.key} stands to ${target}. It offers: ${names}.`);
  }

  const change = { transition: { id: chosen.id } };
  if (wanted === 'close' && settings.closeResolution) change.fields = { resolution: { name: settings.closeResolution } };
  try {
    await jira.transition(issue.id, change);
  } catch (error) {
    if (error instanceof Refusal && MOVE_REFUSED.includes(error.jira?.status)) {
      const code = wanted === 'close' ? 'TicketNotClosed' : 'TicketNotReopened';
      throw new Refusal(409, code, `Jira refused to ${wanted} ${issue.key} (${error.jira.status}): ${error.jira.reason}`);
    }
    throw error;
  }
}

async function note(jira, ask, config, siteUrl) {
  const issue = await owned(jira, ask, config);
  await jira.comment(issue.id, adf.comment(ask.note || 'The incident changed.'));
  return answer(siteUrl, issue, stateOf(issue.fields?.status), false);
}

// Closing an issue that is already closed changes nothing and says nothing, so asking twice is
// safe. The issue is moved first and told why second: if the move is refused, the issue is not
// left with a note saying it was closed.
async function close(jira, ask, config, siteUrl) {
  const issue = await owned(jira, ask, config);
  if (stateOf(issue.fields?.status) !== 'closed') {
    await move(jira, issue, 'close', ask.jira);
    await jira.comment(issue.id, adf.comment(ask.resolution || 'The incident was closed.'));
  }
  return answer(siteUrl, issue, 'closed', false);
}

async function reopen(jira, ask, config, siteUrl) {
  const issue = await owned(jira, ask, config);
  if (stateOf(issue.fields?.status) === 'closed') {
    await move(jira, issue, 'reopen', ask.jira);
    await jira.comment(issue.id, adf.comment(ask.note || 'The incident was reopened.'));
  }
  return answer(siteUrl, issue, 'open', false);
}

// The site's address with no slash on the end, taken off by position and not with a pattern.
function withoutTrailingSlashes(value) {
  let end = value.length;
  while (end > 0 && value[end - 1] === '/') end -= 1;
  return value.slice(0, end);
}

// Carries out one checked request.
async function run(jira, ask, config) {
  const siteUrl = withoutTrailingSlashes(String(await jira.siteUrl()));
  if (ask.operation === 'open') return open(jira, ask, siteUrl);
  if (ask.operation === 'note') return note(jira, ask, config, siteUrl);
  if (ask.operation === 'close') return close(jira, ask, config, siteUrl);
  return reopen(jira, ask, config, siteUrl);
}

module.exports = { run, PROPERTY };
