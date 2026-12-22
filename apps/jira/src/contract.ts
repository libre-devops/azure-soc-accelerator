// The request the ticket-jira Logic App sends: the contract every ticket Logic App is called with
// (an operation, a correlation id, and a ticket, a ticket id, a note or a resolution, and whether a
// closed ticket is to be carried on), plus a "jira" object with the deployment's settings for the
// project. What identifies something is held
// to a strict form and refused otherwise. What is only shown to a person is taken as it comes and
// trimmed to a sensible size, so an odd title never costs an incident its ticket.

import { PROJECT_KEY } from './config';
import type { Config } from './config';
import { Refusal } from './errors';

export type Operation = 'open' | 'note' | 'close' | 'reopen';

// The deployment's settings for the project, as the request carries them.
export interface JiraSettings {
  project: string;
  issueType: string;
  priorityMap: Map<string, string>;
  labels: string[];
  closeStatus: string;
  reopenStatus: string;
  closeResolution: string;
}

export interface Fact {
  name: string;
  value: string;
}

export interface Section {
  heading: string;
  lines: string[];
}

// A ticket in the form no ticket system owns.
export interface Ticket {
  title: string;
  severity: string;
  summary: string;
  sourceUrl: string;
  facts: Fact[];
  sections: Section[];
}

// One checked request.
export interface Ask {
  operation: Operation;
  correlationId: string;
  jira: JiraSettings;
  ticket: Ticket;
  ticketId: string;
  note: string;
  resolution: string;
  carryOnIfClosed: boolean;
}

const OPERATIONS: readonly Operation[] = ['open', 'note', 'close', 'reopen'];
// The correlation id goes into a JQL search, so it is held to characters that mean nothing there.
const CORRELATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
// An issue id, or an issue key.
const ISSUE = /^(?:[0-9]{1,19}|[A-Z][A-Z0-9_]{1,19}-[0-9]{1,12})$/;

function bad(message: string): Refusal {
  return new Refusal(400, 'InvalidRequest', message);
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isOperation(value: unknown): value is Operation {
  return OPERATIONS.includes(value as Operation);
}

// Something to show a person, as text, however it arrived.
function words(value: unknown, limit: number): string {
  if (typeof value === 'string') return value.slice(0, limit);
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return '';
}

function rows(value: unknown, limit: number): unknown[] {
  return Array.isArray(value) ? value.slice(0, limit) : [];
}

function settings(given: unknown, config: Config): JiraSettings {
  const from = isObject(given) ? given : {};
  const project = words(from.project, 40).toUpperCase();
  if (!PROJECT_KEY.test(project)) throw bad('jira.project must be a Jira project key.');
  if (config.allowedProjects.length > 0 && !config.allowedProjects.includes(project)) {
    throw new Refusal(403, 'ProjectNotAllowed', `This app has not been told to work in the project ${project}.`);
  }

  // Kept in a Map, so a severity named after something every object has (constructor, __proto__)
  // is only ever a key.
  const priorityMap = new Map<string, string>();
  for (const [severity, priority] of Object.entries(isObject(from.priorityMap) ? from.priorityMap : {})) {
    if (typeof priority === 'string' && priority !== '') priorityMap.set(severity, priority.slice(0, 100));
  }
  // A Jira label cannot hold a space.
  const labels = rows(from.labels, 20).filter((label): label is string => typeof label === 'string' && /^\S{1,255}$/.test(label));

  return {
    project,
    issueType: words(from.issueType, 100) || 'Task',
    priorityMap,
    labels,
    closeStatus: words(from.closeStatus, 100),
    reopenStatus: words(from.reopenStatus, 100),
    closeResolution: words(from.closeResolution, 100),
  };
}

function ticket(given: unknown): Ticket {
  const from = isObject(given) ? given : {};
  return {
    title: words(from.title, 2000),
    severity: words(from.severity, 100),
    summary: words(from.summary, 20000),
    sourceUrl: words(from.sourceUrl, 2000),
    facts: rows(from.facts, 100)
      .filter(isObject)
      .map((fact) => ({ name: words(fact.name, 200), value: words(fact.value, 2000) })),
    sections: rows(from.sections, 50)
      .filter(isObject)
      .map((section) => ({
        heading: words(section.heading, 200),
        lines: rows(section.lines, 200).map((line) => words(line, 2000)),
      })),
  };
}

// Reads and checks the request body. Throws a Refusal when it is not one this app answers.
export function parseRequest(body: unknown, config: Config): Ask {
  let given: unknown;
  try {
    // The body goes to the parser as it arrived: whatever is not JSON text is refused here.
    given = JSON.parse(body as string);
  } catch {
    throw bad('The body is not JSON.');
  }
  if (!isObject(given)) throw bad('The body is not a JSON object.');
  if (!isOperation(given.operation)) throw bad('operation must be one of open, note, close and reopen.');
  if (typeof given.correlationId !== 'string' || !CORRELATION_ID.test(given.correlationId)) {
    throw bad('correlationId must be 1 to 128 letters, digits, dots, colons, underscores and hyphens.');
  }
  // It decides whether a note may reopen an issue or create one, so it is true, false or left out,
  // and nothing that only looks like one of them.
  if (given.carryOnIfClosed !== undefined && typeof given.carryOnIfClosed !== 'boolean') {
    throw bad('carryOnIfClosed must be true or false.');
  }

  const ask: Ask = {
    operation: given.operation,
    correlationId: given.correlationId,
    jira: settings(given.jira, config),
    ticket: ticket(given.ticket),
    ticketId: words(given.ticketId, 40),
    note: words(given.note, 20000),
    resolution: words(given.resolution, 20000),
    carryOnIfClosed: given.carryOnIfClosed === true,
  };
  if (ask.operation !== 'open' && !ISSUE.test(ask.ticketId)) {
    throw bad(`ticketId must be the issue's id or key for a ${ask.operation}.`);
  }
  return ask;
}
