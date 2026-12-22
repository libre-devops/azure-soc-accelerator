// The four operations of the ticket contract, in Jira's terms. `jira` is the small client in
// client.ts, so everything here runs in a test with a stand-in and no Jira.
//
// Two things Jira may decline are answers here and not faults, because nothing the caller could do
// differently would change them. A close the workflow will not make leaves the issue open and says
// why (refused). A closed issue the workflow will not reopen is carried on in a new issue, which
// names the one it continues (continues).

import * as adf from './adf';
import type { Document } from './adf';
import type { Issue, JiraClient, Status, Transition } from './client';
import type { Config } from './config';
import type { Ask, JiraSettings } from './contract';
import { Refusal } from './errors';
import type { JiraRefusal } from './errors';

// The issue property that carries the correlation id. The manifest asks Jira to index it, which is
// what makes the search below find it.
export const PROPERTY = 'socIncident';
const SUMMARY_LIMIT = 255;

// Where a line about a request goes: the console when the app runs, a list in a test.
export interface Log {
  info(line: string): void;
  warn(line: string): void;
  error(line: string): void;
}

export type State = 'open' | 'closed';

// The answer every ticket Logic App gives, whatever the ticket system.
export interface Answer {
  ticketSystem: 'jira';
  ticketId: string;
  ticketNumber: string;
  ticketUrl: string;
  state: State;
  created: boolean;
  // Why Jira would not close the issue, when it would not.
  refused?: string;
  // Set when a closed issue was reopened.
  reopened?: true;
  // The key of the closed issue this one carries on.
  continues?: string;
}

// The fields of an issue the app creates.
interface NewIssueFields {
  project: { key: string };
  issuetype: { name: string };
  summary: string;
  description: Document;
  priority?: { name: string } | { id: string };
  labels?: string[];
}

// A refusal that carries what Jira said.
type RefusedByJira = Refusal & { jira: JiraRefusal };

function stateOf(status: Status | undefined): State {
  return status?.statusCategory?.key === 'done' ? 'closed' : 'open';
}

function answer(siteUrl: string, issue: Issue, state: State, created: boolean): Answer {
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
function summary(title: string): string {
  const line = title.replace(/\s+/g, ' ').trim();
  return (line || 'Microsoft Sentinel incident').slice(0, SUMMARY_LIMIT);
}

// The most issues one incident is ever looked for across. It has one, and one more each time a
// closed issue could not be reopened.
const CARRIED_LIMIT = 50;

// Every issue that already carries the correlation id, the oldest first. There is one, until a
// closed issue Jira would not reopen is carried on in another. Jira's search trails a change by a
// moment, so an issue made seconds ago may not be found yet: the Logic App never asks again at once
// for anything that may create an issue, and by the time an incident is tried again the search has
// caught up.
async function carrying(jira: JiraClient, ask: Ask): Promise<Issue[]> {
  const jql = `project = "${ask.jira.project}" AND issue.property['${PROPERTY}'].correlationId = "${ask.correlationId}" ORDER BY created ASC`;
  const found = await jira.search({ jql, fields: ['status'], maxResults: CARRIED_LIMIT });
  const issues = found?.issues;
  return Array.isArray(issues) ? issues : [];
}

function isOpen(issue: Issue | null | undefined): boolean {
  return stateOf(issue?.fields?.status) !== 'closed';
}

// Asking twice for the same incident gives the same issue: the oldest that is still open, or with
// none open the oldest, which the caller is told is closed.
async function open(jira: JiraClient, ask: Ask, siteUrl: string, log: Log): Promise<Answer> {
  const carried = await carrying(jira, ask);
  const existing = carried.find(isOpen) ?? carried[0] ?? null;
  if (existing) return answer(siteUrl, existing, stateOf(existing.fields?.status), false);

  const fields: NewIssueFields = {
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
  const properties = [{ key: PROPERTY, value: { correlationId: ask.correlationId } }];
  let created: Issue;
  try {
    created = await jira.createIssue({ fields, properties });
  } catch (error) {
    // A project can leave Priority off an issue type, as a team-managed project does until someone
    // adds the field, and a priority scheme can lack the name a severity is mapped to. Jira then
    // refuses the whole issue (400) and names the field. A ticket with no priority is worth more
    // than no ticket, so it is asked for once more without one, and Jira gives the issue its
    // default. The request that was refused created nothing, so this makes one issue and not two.
    if (!priorityRefused(error, fields)) throw error;
    log.warn(`Jira would not set the priority ${priority} on an issue in ${ask.jira.project} (400), so the issue is raised without one: ${error.jira.reason}`);
    const without = { ...fields };
    delete without.priority;
    created = await jira.createIssue({ fields: without, properties });
  }
  return answer(siteUrl, created, 'open', true);
}

// Whether Jira refused a new issue because of the priority it was asked to give it, and nothing else.
function priorityRefused(error: unknown, fields: NewIssueFields): error is RefusedByJira {
  if (!(error instanceof Refusal) || error.jira?.status !== 400 || !('priority' in fields)) return false;
  const named = Array.isArray(error.jira.fields) ? error.jira.fields : [];
  return named.length === 1 && named[0] === 'priority';
}

// The issue a note, a close or a reopen is for, and only if it is one this app opened for this
// incident: an issue that does not carry the correlation id is never touched, whatever id is sent.
async function owned(jira: JiraClient, ask: Ask, config: Config): Promise<Issue> {
  const issue = await jira.issue(ask.ticketId, { fields: ['status', 'project'], properties: [PROPERTY] });
  if (issue === null) throw new Refusal(404, 'TicketNotFound', `Jira has no issue ${ask.ticketId}, or this app may not see it.`);
  if (issue.properties?.[PROPERTY]?.correlationId !== ask.correlationId) {
    throw new Refusal(409, 'TicketMismatch', `The issue ${issue.key} does not carry this correlation id, so it is left alone.`);
  }
  // An issue can be moved to another project after it is opened. It is still ours, unless the app
  // has been told which projects it works in and this is not one of them.
  const project = issue.fields?.project?.key;
  if (config.allowedProjects.length > 0 && (project === undefined || !config.allowedProjects.includes(project))) {
    throw new Refusal(403, 'ProjectNotAllowed', `The issue ${issue.key} is in a project this app has not been told to work in.`);
  }
  return issue;
}

// What Jira answers when it will not make a move and asking again cannot help until someone changes
// something: a validator or a field the transition's screen requires said no (400), the app may not
// make the move (403), or the Jira workflow is set up in a way that stops it (422). A 409 from Jira
// is another change to the issue at the same moment and a 404 an issue that has gone, so those stay
// failures, which the caller asks again.
const MOVE_REFUSED = [400, 403, 422];

function moveRefused(error: unknown): error is RefusedByJira {
  const status = error instanceof Refusal ? error.jira?.status : undefined;
  return status !== undefined && MOVE_REFUSED.includes(status);
}

function sameName(one: unknown, other: unknown): boolean {
  return String(one ?? '').trim().toLowerCase() === String(other ?? '').trim().toLowerCase();
}

// Moves an issue to a closed or an open status with one workflow transition. The status is the
// one the deployment names, or else the first the workflow offers in the right category: done to
// close, in progress (or failing that, to do) to reopen. It gives nothing back when the issue
// moved. When the workflow offers no such transition from where the issue stands, or Jira will not
// carry the transition out, it gives back a sentence saying why, and each caller below decides what
// that means. Anything else that goes wrong is thrown, as a failure is everywhere.
async function move(jira: JiraClient, issue: Issue, wanted: 'close' | 'reopen', settings: JiraSettings): Promise<string | null> {
  const offered = (await jira.transitions(issue.id)).filter((transition) => transition?.isAvailable !== false);
  const named = wanted === 'close' ? settings.closeStatus : settings.reopenStatus;
  const categories = wanted === 'close' ? ['done'] : ['indeterminate', 'new'];

  let chosen: Transition | null = null;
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
    return `The workflow has no transition from where ${issue.key} stands to ${target}. It offers: ${names}.`;
  }

  const change: { transition: { id: string }; fields?: { resolution: { name: string } } } = { transition: { id: chosen.id } };
  if (wanted === 'close' && settings.closeResolution) change.fields = { resolution: { name: settings.closeResolution } };
  try {
    await jira.transition(issue.id, change);
  } catch (error) {
    if (moveRefused(error)) {
      return `Jira refused to ${wanted} ${issue.key} (${error.jira.status}): ${error.jira.reason}`;
    }
    throw error;
  }
  return null;
}

// A note is added to the issue whatever state it is in. One thing changes that: a caller that
// knows the incident is still open says so (carryOnIfClosed), and an issue someone closed in Jira
// meanwhile is then brought back with the note, because an open incident is never left with no open
// issue.
async function note(jira: JiraClient, ask: Ask, config: Config, siteUrl: string, log: Log): Promise<Answer> {
  const issue = await owned(jira, ask, config);
  if (!isOpen(issue) && ask.carryOnIfClosed) return bringBack(jira, ask, issue, siteUrl, log);
  await jira.comment(issue.id, adf.comment(ask.note || 'The incident changed.'));
  return answer(siteUrl, issue, stateOf(issue.fields?.status), false);
}

// Closing an issue that is already closed changes nothing and says nothing, so asking twice is
// safe. The issue is moved first and told why second: if the move is refused, the issue is not
// left with a note saying it was closed. A close Jira will not make is answered and not thrown: the
// issue is still open, and the answer says so and says why (refused), in words the caller can put
// in front of the people who work the issue. Asking again later is safe, and goes through once
// nothing holds the issue open.
async function close(jira: JiraClient, ask: Ask, config: Config, siteUrl: string): Promise<Answer> {
  const issue = await owned(jira, ask, config);
  if (isOpen(issue)) {
    const refused = await move(jira, issue, 'close', ask.jira);
    if (refused) return { ...answer(siteUrl, issue, 'open', false), refused };
    await jira.comment(issue.id, adf.comment(ask.resolution || 'The incident was closed.'));
  }
  return answer(siteUrl, issue, 'closed', false);
}

async function reopen(jira: JiraClient, ask: Ask, config: Config, siteUrl: string, log: Log): Promise<Answer> {
  const issue = await owned(jira, ask, config);
  if (isOpen(issue)) return answer(siteUrl, issue, 'open', false);
  return bringBack(jira, ask, issue, siteUrl, log);
}

// Brings a closed issue back for an incident that needs it: because the incident was reopened (a
// reopen), or because the incident was open all along and someone closed the issue in Jira (a note
// that asked to be carried on). The issue is moved first and told why second, as a close is. Where
// the workflow will not move it, the incident is carried on in a new issue.
async function bringBack(jira: JiraClient, ask: Ask, issue: Issue, siteUrl: string, log: Log): Promise<Answer> {
  const stillOpen = ask.operation === 'note';
  const refused = await move(jira, issue, 'reopen', ask.jira);
  if (refused) return carryOn(jira, ask, issue, siteUrl, { stillOpen, refused, log });

  const why = stillOpen
    ? ['The incident is still open in Microsoft Sentinel, so this issue was reopened.', ask.note].filter(Boolean).join('\n\n')
    : ask.note || 'The incident was reopened.';
  await jira.comment(issue.id, adf.comment(why));
  return { ...answer(siteUrl, issue, 'open', false), reopened: true };
}

// Why an incident is carried on in a new issue.
interface Carried {
  // The incident was open all along, and the issue was closed in Jira.
  stillOpen: boolean;
  // Why Jira would not reopen the closed issue, in a sentence.
  refused: string;
}

// The fields of the issue that carries an incident on. Like any new issue it goes to the project
// and the issue type the deployment names and takes its labels, then takes the closed issue's
// summary and priority, and a description that names the closed issue and repeats what it said.
function continuationFields(ask: Ask, issue: Issue, closed: Issue | null, siteUrl: string, { stillOpen, refused }: Carried, copy: boolean): NewIssueFields {
  const fields: NewIssueFields = {
    project: { key: ask.jira.project },
    issuetype: { name: ask.jira.issueType },
    summary: summary(String(closed?.fields?.summary ?? '')),
    description: adf.continuation({
      key: issue.key,
      address: `${siteUrl}/browse/${issue.key}`,
      why: stillOpen
        ? ', which was closed in Jira while the incident was still open in Microsoft Sentinel, and which Jira would not reopen.'
        : ', which Jira would not reopen when the incident was reopened in Microsoft Sentinel.',
      refused,
      said: copy ? closed?.fields?.description : null,
    }),
  };
  const priority = closed?.fields?.priority?.id;
  if (copy && priority) fields.priority = { id: String(priority) };
  if (ask.jira.labels.length > 0) fields.labels = ask.jira.labels;
  return fields;
}

// Carries an incident on in a new issue, because its own is closed and Jira will not reopen it.
//
// Asking twice gives the same issue. An open issue that carries the correlation id and is not the
// closed one is the issue that already carries the incident on, from an earlier request whose
// answer never reached the caller, and it is used and nothing is created. The note is added to it
// either way, so a request that failed after the issue was made still leaves its note the next time
// it is asked.
//
// The closed issue is told where the incident went, and that is the one step here that may fail
// without failing the request: a workflow can refuse a comment on a closed issue, and the new issue
// names the closed one whatever happens to the comment.
async function carryOn(jira: JiraClient, ask: Ask, issue: Issue, siteUrl: string, { stillOpen, refused, log }: Carried & { log: Log }): Promise<Answer> {
  const others = (await carrying(jira, ask)).filter((other) => String(other.id) !== String(issue.id) && isOpen(other));
  let next: Issue | null = others[0] ?? null;
  const created = next === null;

  if (next === null) {
    const closed = await jira.issue(issue.id, { fields: ['summary', 'description', 'priority'], properties: [PROPERTY] });
    const properties = [{ key: PROPERTY, value: { correlationId: ask.correlationId } }];
    try {
      next = await jira.createIssue({ fields: continuationFields(ask, issue, closed, siteUrl, { stillOpen, refused }, true), properties });
    } catch (error) {
      // What was copied from the closed issue is the only part of the new one Jira has not already
      // accepted for this project, so a create Jira refuses (400) is asked once more without it: no
      // priority, and a description that only names the closed issue. Nothing was created by a
      // request that was refused, so asking again makes one issue and not two.
      if (!(error instanceof Refusal) || error.jira?.status !== 400) throw error;
      log.warn(`Jira refused a copy of ${issue.key} (400), so the issue that carries it on is made without the copy: ${error.jira.reason}`);
      next = await jira.createIssue({ fields: continuationFields(ask, issue, closed, siteUrl, { stillOpen, refused }, false), properties });
    }

    const moved = stillOpen
      ? 'The incident is still open in Microsoft Sentinel and this issue could not be reopened, so it is carried on in '
      : 'The incident was reopened in Microsoft Sentinel and this issue could not be reopened, so it is carried on in ';
    try {
      await jira.comment(issue.id, adf.pointer(moved, next.key, `${siteUrl}/browse/${next.key}`));
    } catch (error) {
      if (!(error instanceof Refusal)) throw error;
      log.warn(`${issue.key} could not be told that ${next.key} carries its incident on: ${error.message}`);
    }
  }

  await jira.comment(next.id, adf.comment(ask.note || (stillOpen ? 'The incident is still open in Microsoft Sentinel.' : 'The incident was reopened.')));
  return { ...answer(siteUrl, next, 'open', created), continues: issue.key };
}

// The site's address with no slash on the end, taken off by position and not with a pattern.
function withoutTrailingSlashes(value: string): string {
  let end = value.length;
  while (end > 0 && value[end - 1] === '/') end -= 1;
  return value.slice(0, end);
}

// Carries out one checked request. `log` takes a line about a step that failed without failing the
// request.
export async function run(jira: JiraClient, ask: Ask, config: Config, log: Log = console): Promise<Answer> {
  const siteUrl = withoutTrailingSlashes(String(await jira.siteUrl()));
  if (ask.operation === 'open') return open(jira, ask, siteUrl, log);
  if (ask.operation === 'note') return note(jira, ask, config, siteUrl, log);
  if (ask.operation === 'close') return close(jira, ask, config, siteUrl);
  return reopen(jira, ask, config, siteUrl, log);
}
