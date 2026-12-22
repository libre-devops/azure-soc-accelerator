// What Jira said when it refused a call: its status, its reason in a line, and the fields it named.
export interface JiraRefusal {
  status: number;
  reason: string;
  fields: string[];
}

// A request this app will not carry out: the HTTP status to answer with, a short code the caller
// can act on, and a sentence a person can read. Anything else thrown is a fault in the app.
export class Refusal extends Error {
  readonly status: number;
  readonly code: string;
  readonly headers: Record<string, string[]>;
  // What is wrong, for the app's log and never for the caller.
  declare detail?: string;
  // What Jira said, when Jira is what refused. A call that never reached Jira has none.
  declare jira?: JiraRefusal;

  constructor(status: number, code: string, message: string, headers: Record<string, string[]> = {}) {
    super(message);
    this.name = 'Refusal';
    this.status = status;
    this.code = code;
    this.headers = headers;
  }
}
