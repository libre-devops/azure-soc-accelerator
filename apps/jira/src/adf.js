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

// Whether an address is one a browser may follow.
function followable(address) {
  try {
    return ['https:', 'http:'].includes(new URL(address).protocol);
  } catch {
    // Not an address at all.
    return false;
  }
}

// Words that link to an address, only when the address is one a browser may follow; anything else
// is shown as text. With no words, the address itself is what is shown.
function linked(writer, address, words = address) {
  return writer.text(words, followable(address) ? [{ type: 'link', attrs: { href: address } }] : undefined);
}

function finish(writer, content) {
  if (writer.cut) {
    content.push(paragraph([{ type: 'text', text: 'The rest was left out: Jira holds 32,767 characters here.', marks: [{ type: 'em' }] }]));
  }
  if (content.length === 0) content.push(paragraph([{ type: 'text', text: 'No detail was given.' }]));
  return { type: 'doc', version: 1, content };
}

// The issue's description: the summary, the facts that have a value, each section under its
// heading, and a link to where the ticket came from: an incident, an alert, or whatever a caller
// of intake gave.
function description(ticket) {
  const writer = new Writer();
  // The link is written first so that it is never the part that is cut, and placed last.
  const link = ticket.sourceUrl ? linked(writer, ticket.sourceUrl) : null;
  const label = link ? writer.text('Source: ') : null;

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

// A comment of one sentence that names another issue and links to it: the words before the issue,
// the issue's key as the link, and a full stop.
function pointer(words, key, address) {
  const writer = new Writer();
  return finish(writer, [paragraph([writer.text(words), linked(writer, address, key), writer.text('.')].filter(Boolean))]);
}

// How text may be marked in a copy. A mark that is left out only loses emphasis, and Jira takes any
// subset of the marks it gave.
const COPIED_MARKS = ['strong', 'em', 'code', 'strike', 'underline'];
// How far into a document a copy looks. Jira's own documents are a few levels deep.
const COPY_DEPTH = 12;

function copiedMarks(marks) {
  const kept = [];
  for (const mark of Array.isArray(marks) ? marks : []) {
    if (COPIED_MARKS.includes(mark?.type)) kept.push({ type: mark.type });
    else if (mark?.type === 'link' && typeof mark.attrs?.href === 'string' && followable(mark.attrs.href)) {
      kept.push({ type: 'link', attrs: { href: mark.attrs.href } });
    }
  }
  return kept.length > 0 ? kept : undefined;
}

// The text of a line, copied: text with its marks, and a line break between two pieces of text. A
// mention, an emoji, a status or a smart link is copied as the words it shows, when it has any.
function copiedInline(writer, given) {
  const found = [];
  for (const node of Array.isArray(given) ? given : []) {
    if (node === null || typeof node !== 'object') continue;
    if (node.type === 'hardBreak') {
      if (found.length > 0 && found[found.length - 1].type !== 'hardBreak') found.push({ type: 'hardBreak' });
      continue;
    }
    const shown = node.type === 'text' ? node.text : (node.attrs?.text ?? node.attrs?.url ?? '');
    const text = typeof shown === 'string' ? writer.text(shown, node.type === 'text' ? copiedMarks(node.marks) : undefined) : null;
    if (text) found.push(text);
  }
  while (found.length > 0 && found[found.length - 1].type === 'hardBreak') found.pop();
  return found;
}

// The blocks of a document, copied. Paragraphs, headings and lists are kept, a list as one flat
// list of lines. Of anything else (a table, a panel, a quote, a picture) only the paragraphs and
// lists inside it are kept, and of a block that holds text directly (a code block, a task) its
// text as a paragraph.
function copiedBlocks(writer, given, depth = 0) {
  const found = [];
  if (depth > COPY_DEPTH) return found;
  for (const node of Array.isArray(given) ? given : []) {
    if (node === null || typeof node !== 'object') continue;
    const children = Array.isArray(node.content) ? node.content : [];

    if (node.type === 'bulletList' || node.type === 'orderedList') {
      const items = [];
      for (const item of children) {
        for (const block of copiedBlocks(writer, item?.content, depth + 1)) {
          if (block.type === 'bulletList' || block.type === 'orderedList') {
            for (const inner of block.content) items.push(inner.content[0].content);
          } else if (Array.isArray(block.content) && block.content.length > 0) {
            items.push(block.content);
          }
        }
      }
      if (items.length > 0) found.push({ ...bulletList(items), type: node.type });
    } else if (node.type === 'heading') {
      const inline = copiedInline(writer, children);
      const level = Number.isInteger(node.attrs?.level) && node.attrs.level >= 1 && node.attrs.level <= 6 ? node.attrs.level : 3;
      if (inline.length > 0) found.push({ type: 'heading', attrs: { level }, content: inline });
    } else if (node.type === 'paragraph' || children.some((child) => child?.type === 'text')) {
      const inline = copiedInline(writer, children);
      if (inline.length > 0) found.push(paragraph(inline));
    } else {
      found.push(...copiedBlocks(writer, children, depth + 1));
    }
  }
  return found;
}

// The description of an issue that carries an incident on from a closed one: a first paragraph that
// names the closed issue, links to it and says why it was not reopened, Jira's own reason, and then
// what the closed issue said. That is copied and not passed on as it stands: a description people
// have edited can hold pictures, tables and mentions that belong to the issue they were added to,
// and Jira refuses a new issue that repeats them. Only the kinds of node this app writes itself are
// kept, and of everything else its text. The opening is written first, so it is never the part cut.
//
//   key      The closed issue's key.
//   address  The closed issue's address.
//   why      The rest of the opening sentence, after the key.
//   refused  Why Jira would not reopen the closed issue, in a sentence.
//   said     The closed issue's description, as Jira gave it.
function continuation({ key, address, why, refused, said }) {
  const writer = new Writer();
  const content = [paragraph([writer.text('Continues '), linked(writer, address, key), writer.text(why)].filter(Boolean))];
  const reason = writer.text(refused);
  if (reason) content.push(paragraph([reason]));
  if (said !== null && typeof said === 'object' && said.type === 'doc') content.push(...copiedBlocks(writer, said.content));
  return finish(writer, content);
}

module.exports = { description, comment, pointer, continuation, TEXT_BUDGET };
