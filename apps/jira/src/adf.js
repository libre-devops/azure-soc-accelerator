'use strict';

// Jira takes a description and a comment in Atlassian Document Format: a tree of nodes, not text.
// These build that tree from a ticket in the form no ticket system owns, and from a plain note.

// Jira refuses a description or a comment over 32,767 characters. The text is cut short of that,
// and the document says so when it was.
const TEXT_BUDGET = 30000;

class Writer {
  constructor(budget = TEXT_BUDGET) {
    this.left = budget;
    this.cut = false;
  }

  // A text node, or null when there is nothing to say or no room left. Control characters are
  // dropped: Jira refuses a document that holds them.
  text(value, marks) {
    // eslint-disable-next-line no-control-regex
    const whole = String(value ?? '').replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, '');
    if (whole.length === 0) return null;
    if (this.left <= 0) {
      this.cut = true;
      return null;
    }
    const kept = whole.slice(0, this.left);
    if (kept.length < whole.length) this.cut = true;
    this.left -= kept.length;
    return marks ? { type: 'text', text: kept, marks } : { type: 'text', text: kept };
  }
}

function paragraph(content) {
  return { type: 'paragraph', content };
}

function bulletList(items) {
  return { type: 'bulletList', content: items.map((content) => ({ type: 'listItem', content: [paragraph(content)] })) };
}

// Plain text as blocks: a blank line ends a paragraph, a line break inside one is kept, and a run
// of lines that start with a hyphen becomes a list.
function blocks(writer, value) {
  const found = [];
  let inline = [];
  let items = [];
  const endParagraph = () => {
    if (inline.length > 0) found.push(paragraph(inline));
    inline = [];
  };
  const endList = () => {
    if (items.length > 0) found.push(bulletList(items));
    items = [];
  };

  for (const raw of String(value ?? '').split(/\r?\n/)) {
    const line = raw.trim();
    if (line === '') {
      endParagraph();
      endList();
      continue;
    }
    // A list item is a hyphen or an asterisk and then a space. It is read by position, not with
    // a pattern: a pattern that takes the space and the rest of the line can be made to run for
    // seconds by a line built for it, and this text comes from an incident.
    if ((line[0] === '-' || line[0] === '*') && line.length > 1 && line[1].trim() === '') {
      endParagraph();
      const node = writer.text(line.slice(1).trimStart());
      if (node) items.push([node]);
      continue;
    }
    endList();
    const node = writer.text(line);
    if (node) {
      if (inline.length > 0) inline.push({ type: 'hardBreak' });
      inline.push(node);
    }
  }
  endParagraph();
  endList();
  return found;
}

// A link only when the address is one a browser may follow; anything else is shown as text.
function linked(writer, address) {
  let followable = false;
  try {
    followable = ['https:', 'http:'].includes(new URL(address).protocol);
  } catch {
    // Not an address at all, so it is shown as text.
  }
  return writer.text(address, followable ? [{ type: 'link', attrs: { href: address } }] : undefined);
}

function finish(writer, content) {
  if (writer.cut) {
    content.push(paragraph([{ type: 'text', text: 'The rest was left out: Jira holds 32,767 characters here.', marks: [{ type: 'em' }] }]));
  }
  if (content.length === 0) content.push(paragraph([{ type: 'text', text: 'No detail was given.' }]));
  return { type: 'doc', version: 1, content };
}

// The issue's description: the summary, the facts that have a value, each section under its
// heading, and a link back to the incident.
function description(ticket) {
  const writer = new Writer();
  // The link is written first so that it is never the part that is cut, and placed last.
  const link = ticket.sourceUrl ? linked(writer, ticket.sourceUrl) : null;
  const label = link ? writer.text('Incident: ') : null;

  const content = blocks(writer, ticket.summary);

  const facts = [];
  for (const fact of ticket.facts) {
    if (fact.value === '') continue;
    const name = fact.name === '' ? null : writer.text(`${fact.name}: `, [{ type: 'strong' }]);
    const value = writer.text(fact.value);
    if (value) facts.push(name ? [name, value] : [value]);
  }
  if (facts.length > 0) content.push(bulletList(facts));

  for (const section of ticket.sections) {
    const heading = writer.text(section.heading);
    if (heading) content.push({ type: 'heading', attrs: { level: 3 }, content: [heading] });
    const lines = section.lines.map((line) => writer.text(line)).filter(Boolean);
    if (lines.length > 0) content.push(bulletList(lines.map((line) => [line])));
  }

  if (link) content.push(paragraph(label ? [label, link] : [link]));
  return finish(writer, content);
}

// A comment from a plain note.
function comment(note) {
  const writer = new Writer();
  return finish(writer, blocks(writer, note));
}

module.exports = { description, comment, TEXT_BUDGET };
